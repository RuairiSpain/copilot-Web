// Package fix generates and applies local file patches for Foundry Lint
// findings (Suite PRD 7.4). It never touches Azure and never writes outside the
// repository. A patch is generated only for rules whose fixClass is safe or
// suggested and whose detector declares a fix (a line-level regex
// replacement).
package fix

import (
	"bytes"
	"errors"
	"fmt"
	"io/fs"
	"path"
	"regexp"
	"slices"
	"strings"

	"github.com/ruairispain/copilot-web/foundry-doctor/internal/catalog"
	"github.com/ruairispain/copilot-web/foundry-doctor/pkg/sdk"
)

// Edit is the change to one file.
type Edit struct {
	Path   string
	Before []byte
	After  []byte
	// Rules lists the rule IDs and fix classes applied, for example
	// "FND-HOST-010 (safe)".
	Rules []string
}

// Plan is the set of edits for a run.
type Plan struct {
	Edits []Edit
	// Skipped explains findings that have no mechanical fix.
	Skipped []string
}

// ErrUnsafePath is returned for paths outside the repository or generated files.
var ErrUnsafePath = errors.New("unsafe fix target")

// Build computes edits for findings. Only unsuppressed, non-baselined
// findings with a file location are fixed. classes limits the fix classes
// used (default safe and suggested).
func Build(fsys fs.FS, found []sdk.Finding, rules []catalog.Rule, classes []string) (*Plan, error) {
	if len(classes) == 0 {
		classes = []string{catalog.FixSafe, catalog.FixSuggested}
	}
	byID := map[string]catalog.Rule{}
	for _, r := range rules {
		byID[r.ID] = r
	}
	type lineFix struct {
		line int
		re   *regexp.Regexp
		repl string
		tag  string
	}
	perFile := map[string][]lineFix{}
	plan := &Plan{}
	for _, f := range found {
		if f.Suppressed != nil || f.Baselined || f.Location.File == "" || f.Location.Line < 1 {
			continue
		}
		r, ok := byID[f.RuleID]
		if !ok || r.Detector == nil || r.Detector.Fix == nil || !slices.Contains(classes, r.FixClass) {
			plan.Skipped = append(plan.Skipped, fmt.Sprintf("%s %s:%d: no mechanical fix", f.RuleID, f.Location.File, f.Location.Line))
			continue
		}
		if err := safePath(f.Location.File); err != nil {
			return nil, err
		}
		re, err := regexp.Compile(r.Detector.Fix.Find)
		if err != nil {
			return nil, fmt.Errorf("%s: fix.find: %w", r.ID, err)
		}
		perFile[f.Location.File] = append(perFile[f.Location.File], lineFix{f.Location.Line, re, r.Detector.Fix.Replace, fmt.Sprintf("%s (%s)", r.ID, r.FixClass)})
	}
	files := make([]string, 0, len(perFile))
	for p := range perFile {
		files = append(files, p)
	}
	slices.Sort(files)
	for _, p := range files {
		before, err := fs.ReadFile(fsys, p)
		if err != nil {
			return nil, fmt.Errorf("read %s: %w", p, err)
		}
		if generated(before) {
			plan.Skipped = append(plan.Skipped, p+": generated file, not edited")
			continue
		}
		lines := strings.SplitAfter(string(before), "\n")
		var tags []string
		for _, lf := range perFile[p] {
			i := lf.line - 1
			if i >= len(lines) {
				continue
			}
			body := strings.TrimRight(lines[i], "\r\n")
			eol := lines[i][len(body):]
			if !lf.re.MatchString(body) {
				continue
			}
			lines[i] = lf.re.ReplaceAllString(body, lf.repl) + eol
			if !slices.Contains(tags, lf.tag) {
				tags = append(tags, lf.tag)
			}
		}
		after := []byte(strings.Join(lines, ""))
		if bytes.Equal(before, after) {
			continue
		}
		slices.Sort(tags)
		plan.Edits = append(plan.Edits, Edit{Path: p, Before: before, After: after, Rules: tags})
	}
	return plan, nil
}

func safePath(p string) error {
	clean := path.Clean(p)
	if path.IsAbs(clean) || clean == ".." || strings.HasPrefix(clean, "../") || strings.Contains(p, `\`) {
		return fmt.Errorf("%w: %s", ErrUnsafePath, p)
	}
	return nil
}

// generated reports compiled ARM templates and files that say they are generated.
func generated(b []byte) bool {
	head := b
	if len(head) > 2048 {
		head = head[:2048]
	}
	s := string(head)
	return strings.Contains(s, "deploymentTemplate.json#") || strings.Contains(s, "Code generated") ||
		strings.Contains(s, "DO NOT EDIT") || strings.Contains(s, "# GENERATED")
}

// Diff renders the plan as a unified diff (git-apply compatible).
func (p *Plan) Diff() []byte {
	var b bytes.Buffer
	for _, e := range p.Edits {
		fmt.Fprintf(&b, "diff --git a/%s b/%s\n--- a/%s\n+++ b/%s\n", e.Path, e.Path, e.Path, e.Path)
		writeHunks(&b, splitLines(e.Before), splitLines(e.After))
	}
	return b.Bytes()
}

func splitLines(b []byte) []string {
	if len(b) == 0 {
		return nil
	}
	s := strings.SplitAfter(string(b), "\n")
	if s[len(s)-1] == "" {
		s = s[:len(s)-1]
	}
	return s
}

// writeHunks writes hunks for line-aligned edits plus inserted lines. Edits
// replace one line with one or more lines, so a simple LCS is sufficient.
func writeHunks(b *bytes.Buffer, a, c []string) {
	ops := lcsOps(a, c)
	const ctx = 3
	i := 0
	for i < len(ops) {
		if ops[i].kind == ' ' {
			i++
			continue
		}
		start := max(0, i-ctx)
		end := i
		for end < len(ops) {
			if ops[end].kind != ' ' {
				end++
				continue
			}
			run := end
			for run < len(ops) && ops[run].kind == ' ' {
				run++
			}
			if run-end > 2*ctx || run == len(ops) {
				end = min(len(ops), end+ctx)
				break
			}
			end = run
		}
		aStart, cStart, aN, cN := 0, 0, 0, 0
		for k := 0; k < start; k++ {
			if ops[k].kind != '+' {
				aStart++
			}
			if ops[k].kind != '-' {
				cStart++
			}
		}
		for k := start; k < end; k++ {
			if ops[k].kind != '+' {
				aN++
			}
			if ops[k].kind != '-' {
				cN++
			}
		}
		fmt.Fprintf(b, "@@ -%d,%d +%d,%d @@\n", aStart+1, aN, cStart+1, cN)
		for k := start; k < end; k++ {
			line := ops[k].text
			b.WriteByte(ops[k].kind)
			b.WriteString(line)
			if !strings.HasSuffix(line, "\n") {
				b.WriteString("\n\\ No newline at end of file\n")
			}
		}
		i = end
	}
}

type op struct {
	kind byte
	text string
}

func lcsOps(a, c []string) []op {
	n, m := len(a), len(c)
	t := make([][]int, n+1)
	for i := range t {
		t[i] = make([]int, m+1)
	}
	for i := n - 1; i >= 0; i-- {
		for j := m - 1; j >= 0; j-- {
			if a[i] == c[j] {
				t[i][j] = t[i+1][j+1] + 1
			} else {
				t[i][j] = max(t[i+1][j], t[i][j+1])
			}
		}
	}
	var out []op
	i, j := 0, 0
	for i < n && j < m {
		switch {
		case a[i] == c[j]:
			out = append(out, op{' ', a[i]})
			i++
			j++
		case t[i+1][j] >= t[i][j+1]:
			out = append(out, op{'-', a[i]})
			i++
		default:
			out = append(out, op{'+', c[j]})
			j++
		}
	}
	for ; i < n; i++ {
		out = append(out, op{'-', a[i]})
	}
	for ; j < m; j++ {
		out = append(out, op{'+', c[j]})
	}
	return out
}
