// Package detect evaluates the declarative Lint detectors stored in the rule
// catalogue (Suite PRD 7.2). Detectors read repository files only (L0).
//
// A detector returns Hits. The lint engine turns hits into findings, applies
// severity, fingerprints and suppressions. Detectors never print secret
// values or dataset rows: evidence uses the rule's message template, the
// file and line, and redaction is applied again by the engine.
package detect

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"fmt"
	"regexp"
	"slices"
	"strings"
	"sync"
	"time"

	"github.com/ruairispain/copilot-web/foundry-doctor/internal/catalog"
	"github.com/ruairispain/copilot-web/foundry-doctor/internal/source"
)

// Hit is one detector match.
type Hit struct {
	File   string
	Line   int
	Column int
	// Evidence is the rendered message (before redaction).
	Evidence string
	// Norm is the normalised matched text used for fingerprinting (L-04).
	// It never contains secret literals: string literals are replaced by
	// their length class.
	Norm string
}

// Result is a detector outcome.
type Result struct {
	Hits []Hit
	// NotApplicable is true when the repository has nothing the rule applies
	// to (no file of its languages, or its `when` condition is not met).
	NotApplicable bool
	// Skips are per-file reasons the detector could not read a file.
	Skips []string
}

// Config carries the lint configuration a detector may need.
type Config struct {
	Prompts  []string
	Datasets []string
	// Now is injected for staleness checks (determinism).
	Now time.Time
}

// Evaluator evaluates detectors against one repository. It caches compiled
// expressions; it is safe for concurrent use.
type Evaluator struct {
	Repo  *source.Repo
	Cfg   Config
	mu    sync.Mutex
	re    map[string]*regexp.Regexp
	split map[string][]string
	whens map[*catalog.Condition]bool
}

// New returns an evaluator for repo.
func New(repo *source.Repo, cfg Config) *Evaluator {
	return &Evaluator{Repo: repo, Cfg: cfg, re: map[string]*regexp.Regexp{}, split: map[string][]string{}, whens: map[*catalog.Condition]bool{}}
}

// lines returns the cached line split of a file.
func (e *Evaluator) lines(p string, b []byte) []string {
	e.mu.Lock()
	defer e.mu.Unlock()
	if l, ok := e.split[p]; ok {
		return l
	}
	l := source.Lines(b)
	e.split[p] = l
	return l
}

func (e *Evaluator) rx(p string) *regexp.Regexp {
	e.mu.Lock()
	defer e.mu.Unlock()
	if r, ok := e.re[p]; ok {
		return r
	}
	r := regexp.MustCompile(p) // validated by the catalogue
	e.re[p] = r
	return r
}

// Evaluate runs one detector.
func (e *Evaluator) Evaluate(ctx context.Context, d *catalog.Detector, title string) (Result, error) {
	if d == nil {
		return Result{}, fmt.Errorf("rule has no detector")
	}
	if d.When != nil && !e.when(d.When) {
		return Result{NotApplicable: true}, nil
	}
	switch d.Kind {
	case catalog.DetectRegex:
		return e.lineRule(ctx, d, title, false)
	case catalog.DetectCall:
		return e.lineRule(ctx, d, title, true)
	case catalog.DetectStructured:
		return e.structured(ctx, d, title)
	case catalog.DetectManifest:
		return e.manifest(ctx, d, title)
	case catalog.DetectPresence:
		return e.presence(ctx, d, title)
	case catalog.DetectPrompt:
		return e.prompt(ctx, d, title)
	case catalog.DetectDataset:
		return e.dataset(ctx, d, title)
	}
	return Result{}, fmt.Errorf("unknown detector kind %q", d.Kind)
}

// files returns scannable files in scope of languages and path globs.
func (e *Evaluator) files(langs, paths, exclude []string) []source.File {
	var out []source.File
	for _, f := range e.Repo.Scannable() {
		if len(langs) > 0 && !slices.Contains(langs, "any") && !slices.Contains(langs, f.Language) {
			continue
		}
		if len(paths) > 0 && !source.MatchAny(paths, f.Path) {
			continue
		}
		if len(exclude) > 0 && source.MatchAny(exclude, f.Path) {
			continue
		}
		out = append(out, f)
	}
	return out
}

func (e *Evaluator) when(c *catalog.Condition) bool {
	e.mu.Lock()
	v, ok := e.whens[c]
	e.mu.Unlock()
	if ok {
		return v
	}
	v = e.evalWhen(c)
	e.mu.Lock()
	e.whens[c] = v
	e.mu.Unlock()
	return v
}

func (e *Evaluator) evalWhen(c *catalog.Condition) bool {
	if len(c.Files) > 0 && e.Repo.Exists(c.Files) {
		return true
	}
	if len(c.Patterns) == 0 {
		return len(c.Files) == 0 && len(e.files(c.Languages, c.Paths, nil)) > 0
	}
	for _, f := range e.files(c.Languages, c.Paths, nil) {
		b, err := e.Repo.Read(f.Path)
		if err != nil {
			continue
		}
		if anyMatch(e, c.Patterns, string(b)) {
			return true
		}
	}
	return false
}

func (e *Evaluator) lineRule(ctx context.Context, d *catalog.Detector, title string, call bool) (Result, error) {
	files := e.files(d.Languages, d.Paths, d.ExcludePaths)
	if len(files) == 0 {
		return Result{NotApplicable: true}, nil
	}
	var res Result
	pats := d.Patterns
	if call {
		pats = make([]string, len(d.Patterns))
		for i, p := range d.Patterns {
			pats[i] = `(?:^|[^\w])(` + p + `)\s*\(`
		}
	}
	for _, f := range files {
		if err := ctx.Err(); err != nil {
			return Result{}, err
		}
		b, err := e.Repo.Read(f.Path)
		if err != nil {
			res.Skips = append(res.Skips, f.Path+": unreadable")
			continue
		}
		before := len(res.Hits)
		text := string(b)
		// Prefilter: most files match no pattern at all.
		if !anyMatch(e, pats, text) {
			continue
		}
		lines := e.lines(f.Path, b)
		if d.NegativeScope == "file" || d.NegativeScope == "" && len(d.Negative) > 0 {
			if anyMatch(e, d.Negative, text) {
				continue
			}
		}
		for i, line := range lines {
			for _, p := range pats {
				loc := e.rx(p).FindStringSubmatchIndex(line)
				if loc == nil {
					continue
				}
				groups := submatches(line, loc)
				if d.Near != nil && !nearMatchDir(e, d.Near.Patterns, lines, i, d.Near.Lines, d.Near.Before) {
					break
				}
				if d.NegativeScope == "line" && anyMatch(e, d.Negative, line) {
					break
				}
				if d.NegativeScope == "near" {
					n := 5
					if d.Near != nil {
						n = d.Near.Lines
					}
					if nearMatch(e, d.Negative, lines, i, n) {
						break
					}
				}
				col := loc[0] + 1
				if call {
					args := callArgs(lines, i, loc[3])
					switch {
					case d.ArgsMatch != "" && !e.rx(d.ArgsMatch).MatchString(args):
						goto next
					case d.ArgsAbsent != "" && e.rx(d.ArgsAbsent).MatchString(args):
						goto next
					}
					col = loc[2] + 1
				}
				res.Hits = append(res.Hits, Hit{File: f.Path, Line: i + 1, Column: col,
					Evidence: render(d.Message, title, groups, f.Path), Norm: Normalise(line[loc[0]:loc[1]])})
			next:
				break
			}
		}
		if d.MinPerFile > 1 {
			distinct := map[string]bool{}
			for _, h := range res.Hits[before:] {
				distinct[h.Norm] = true
			}
			if len(distinct) < d.MinPerFile {
				res.Hits = res.Hits[:before]
			}
		}
	}
	return res, nil
}

func submatches(s string, loc []int) []string {
	var g []string
	for i := 0; i+1 < len(loc); i += 2 {
		if loc[i] < 0 {
			g = append(g, "")
			continue
		}
		g = append(g, s[loc[i]:loc[i+1]])
	}
	return g
}

// anyMatch tests all patterns in one pass by compiling their alternation.
// Flags such as (?i) are scoped to each pattern's group.
// Line-oriented patterns are matched per line by the caller.
func anyMatch(e *Evaluator, pats []string, s string) bool {
	if len(pats) == 0 {
		return false
	}
	// (?m): line anchors keep their per-line meaning on multi-line text.
	return e.rx("(?m)" + alternation(pats)).MatchString(s)
}

func alternation(pats []string) string {
	var b strings.Builder
	for i, p := range pats {
		if i > 0 {
			b.WriteByte('|')
		}
		b.WriteString("(?:")
		b.WriteString(p)
		b.WriteByte(')')
	}
	return b.String()
}

func nearMatch(e *Evaluator, pats []string, lines []string, i, n int) bool {
	return nearMatchDir(e, pats, lines, i, n, false)
}

func nearMatchDir(e *Evaluator, pats []string, lines []string, i, n int, before bool) bool {
	lo, hi := max(0, i-n), min(len(lines)-1, i+n)
	if before {
		hi = i
	}
	return anyMatch(e, pats, strings.Join(lines[lo:hi+1], "\n"))
}

// callArgs returns the text between the call's opening parenthesis (at
// column start on line i, just after the name) and its matching closing
// parenthesis, across at most 60 lines and 8 KiB. Quoted strings are skipped
// when counting parentheses.
func callArgs(lines []string, i, start int) string {
	var b strings.Builder
	depth := 0
	var quote byte
	started := false
	for li := i; li < len(lines) && li < i+60 && b.Len() < 8192; li++ {
		s := lines[li]
		from := 0
		if li == i {
			from = start
		}
		for j := from; j < len(s); j++ {
			c := s[j]
			if quote != 0 {
				if c == '\\' {
					j++
					continue
				}
				if c == quote {
					quote = 0
				}
				b.WriteByte(c)
				continue
			}
			switch c {
			case '"', '\'', '`':
				quote = c
			case '(':
				depth++
				started = true
				if depth == 1 {
					continue
				}
			case ')':
				depth--
				if started && depth == 0 {
					return b.String()
				}
			}
			if started {
				b.WriteByte(c)
			}
		}
		b.WriteByte('\n')
		if quote == '"' || quote == '\'' {
			quote = 0 // unterminated single-line string
		}
	}
	return b.String()
}

var (
	reStringLit = regexp.MustCompile(`"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*'|` + "`[^`]*`")
	reSpace     = regexp.MustCompile(`\s+`)
)

// Normalise collapses whitespace and replaces string literals that look like
// secrets (16+ characters without spaces) by a length class, so a moved line
// keeps its fingerprint and no secret enters the fingerprint input (L-04).
func Normalise(s string) string {
	s = reStringLit.ReplaceAllStringFunc(s, func(m string) string {
		inner := m[1 : len(m)-1]
		if len(inner) >= 16 && !strings.ContainsAny(inner, " \t") {
			return fmt.Sprintf("<str:%d>", len(inner)/16*16)
		}
		return m
	})
	return strings.TrimSpace(reSpace.ReplaceAllString(s, " "))
}

// NormHash is the fingerprint discriminator of a normalised match.
func NormHash(norm string) string {
	sum := sha256.Sum256([]byte(norm))
	return hex.EncodeToString(sum[:])[:16]
}

var reGroupRef = regexp.MustCompile(`\$([1-9])`)

func render(msg, title string, groups []string, file string) string {
	if msg == "" {
		return title
	}
	out := reGroupRef.ReplaceAllStringFunc(msg, func(m string) string {
		i := int(m[1] - '0')
		if i < len(groups) {
			return strings.TrimSpace(groups[i])
		}
		return ""
	})
	return strings.ReplaceAll(out, "${file}", file)
}
