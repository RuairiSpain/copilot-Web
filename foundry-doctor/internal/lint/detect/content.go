package detect

import (
	"context"
	"encoding/csv"
	"encoding/json"
	"fmt"
	"path"
	"regexp"
	"strings"
	"time"

	"go.yaml.in/yaml/v3"

	"github.com/ruairispain/copilot-web/foundry-doctor/internal/catalog"
	"github.com/ruairispain/copilot-web/foundry-doctor/internal/source"
)

// reDynamic matches template placeholders that change per request.
var reDynamic = regexp.MustCompile(`\{\{[^}]*\}\}|\$\{[^}]*\}|\{\$[A-Za-z_]|\{(?:user|date|time|now|today|timestamp|session|request|query|input|name|context)[A-Za-z_]*\}|\{\{\$`)

// reSkillName is the documented skill name pattern (lowercase, hyphenated).
var reSkillName = regexp.MustCompile(`^[a-z0-9]+(-[a-z0-9]+)*$`)

func (e *Evaluator) promptFiles(d *catalog.Detector) []source.File {
	globs := d.Paths
	if len(globs) == 0 {
		globs = e.Cfg.Prompts
	}
	if len(globs) == 0 {
		globs = []string{"**/*.prompty", "prompts/**", "**/SKILL.md", "agents/**/*.md"}
	}
	return e.files(nil, globs, d.ExcludePaths)
}

// prompt evaluates prompt, instruction and SKILL.md heuristics. Evidence never
// quotes prompt text: it states sizes, line numbers and missing sections.
func (e *Evaluator) prompt(ctx context.Context, d *catalog.Detector, title string) (Result, error) {
	files := e.promptFiles(d)
	if len(files) == 0 {
		return Result{NotApplicable: true}, nil
	}
	var res Result
	hit := func(f string, line int, msg, norm string) {
		ev := msg
		if d.Message != "" {
			ev = render(d.Message, title, []string{msg, msg}, f)
		}
		res.Hits = append(res.Hits, Hit{File: f, Line: line, Column: 1, Evidence: ev, Norm: norm})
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
		text := string(b)
		lines := source.Lines(b)
		fm, body, fmLine := frontmatter(lines)
		for _, c := range d.Checks {
			switch c {
			case "length":
				if t := approxTokens(body); d.MaxTokens > 0 && t > d.MaxTokens {
					hit(f.Path, 1, fmt.Sprintf("about %d tokens (characters / 4), over the budget of %d", t, d.MaxTokens), "length")
				}
			case "dynamic-start":
				start := fmLine
				for i := start; i < len(lines) && i < start+3; i++ {
					if reDynamic.MatchString(lines[i]) {
						hit(f.Path, i+1, fmt.Sprintf("dynamic content on line %d, within the first 3 lines of the prompt", i+1), "dynamic-start")
						break
					}
				}
			case "sections":
				var missing []string
				for _, s := range d.Sections {
					if !e.rx(s).MatchString(text) {
						missing = append(missing, sectionLabel(s))
					}
				}
				if len(missing) > 0 {
					hit(f.Path, 1, "missing: "+strings.Join(missing, ", "), "sections")
				}
			case "frontmatter":
				if fm == nil {
					hit(f.Path, 1, "no YAML front matter with name and description", "frontmatter")
				} else if fm["name"] == "" || fm["description"] == "" {
					hit(f.Path, 1, "front matter needs name and description", "frontmatter-fields")
				}
			case "skill-name":
				if fm != nil && fm["name"] != "" {
					n := fm["name"]
					folder := path.Base(path.Dir(f.Path))
					if !reSkillName.MatchString(n) || len(n) > 64 {
						hit(f.Path, 1, fmt.Sprintf("name %q must be lowercase letters, digits and single hyphens, at most 64 characters", n), "skill-name")
					} else if folder != "." && folder != n {
						hit(f.Path, 1, fmt.Sprintf("name %q differs from its folder name %q", n, folder), "skill-folder")
					}
				}
			case "description-length":
				if fm != nil && len(fm["description"]) > 1024 {
					hit(f.Path, 1, fmt.Sprintf("description is %d characters, over 1,024", len(fm["description"])), "description-length")
				}
			case "line-count":
				refs := path.Join(path.Dir(f.Path), "references") + "/**"
				if len(lines) > 500 && !e.Repo.Exists([]string{refs}) {
					hit(f.Path, 1, fmt.Sprintf("%d lines and no references/ folder", len(lines)), "line-count")
				}
			}
		}
	}
	return res, nil
}

func sectionLabel(re string) string {
	s := strings.TrimPrefix(re, "(?i)")
	s = strings.NewReplacer(`\b`, "", `\s*`, " ", `\s+`, " ", "(?:", "", ")", "", "^", "", "$", "", "#", "").Replace(s)
	if i := strings.Index(s, "|"); i > 0 {
		s = s[:i]
	}
	return strings.TrimSpace(s)
}

func approxTokens(s string) int { return len(s) / 4 }

// frontmatter parses a leading --- YAML block. It returns string fields, the
// body after the block, and the 0-based index of the first body line.
func frontmatter(lines []string) (map[string]string, string, int) {
	if len(lines) == 0 || strings.TrimSpace(lines[0]) != "---" {
		return nil, strings.Join(lines, "\n"), 0
	}
	for i := 1; i < len(lines) && i < 200; i++ {
		if strings.TrimSpace(lines[i]) == "---" {
			var m map[string]any
			if err := yaml.Unmarshal([]byte(strings.Join(lines[1:i], "\n")), &m); err != nil {
				return map[string]string{}, strings.Join(lines[i+1:], "\n"), i + 1
			}
			out := map[string]string{}
			for k, v := range m {
				if s, ok := v.(string); ok {
					out[k] = s
				}
			}
			return out, strings.Join(lines[i+1:], "\n"), i + 1
		}
	}
	return nil, strings.Join(lines, "\n"), 0
}

// reAdversarial marks rows that test refusals or attacks.
var reAdversarial = regexp.MustCompile(`(?i)adversarial|should[_ -]?refuse|refusal|jailbreak|red[_ -]?team|prompt[_ -]?injection|out[_ -]?of[_ -]?scope|harmful`)

var dateFields = []string{"lastReviewed", "last_reviewed", "labeledAt", "labelled_at", "labeled_at", "updated", "updatedAt", "created", "createdAt", "date"}

// dataset checks JSONL and CSV datasets. Evidence holds counts and row numbers
// only, never row content (Suite PRD L-06).
func (e *Evaluator) dataset(ctx context.Context, d *catalog.Detector, title string) (Result, error) {
	globs := d.Paths
	if len(globs) == 0 {
		globs = e.Cfg.Datasets
	}
	if len(globs) == 0 {
		globs = []string{"eval/**/*.jsonl", "evals/**/*.jsonl", "golden/**/*.jsonl", "**/*eval*.jsonl", "**/*eval*.csv"}
	}
	files := e.files(nil, globs, d.ExcludePaths)
	if len(files) == 0 {
		return Result{NotApplicable: true}, nil
	}
	var res Result
	hit := func(f, msg, norm string, line int) {
		ev := msg
		if d.Message != "" {
			ev = render(d.Message, title, []string{msg, msg}, f)
		}
		res.Hits = append(res.Hits, Hit{File: f, Line: line, Column: 1, Evidence: ev, Norm: norm})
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
		rows, bad := parseRows(f.Path, b)
		for _, c := range d.Checks {
			switch c {
			case "schema":
				if len(bad) > 0 {
					hit(f.Path, fmt.Sprintf("%d of %d rows are not valid objects (rows %s)", len(bad), len(rows)+len(bad), rowList(bad)), "schema", bad[0])
				}
			case "duplicates":
				seen := map[string]int{}
				var dups []int
				for _, r := range rows {
					key := r.canonical
					for _, k := range []string{"query", "question", "input", "prompt"} {
						if v := strings.ToLower(strings.Join(strings.Fields(r.fields[k]), " ")); v != "" {
							key = k + ":" + v
							break
						}
					}
					if _, ok := seen[key]; ok {
						dups = append(dups, r.line)
					} else {
						seen[key] = r.line
					}
				}
				if len(dups) > 0 {
					hit(f.Path, fmt.Sprintf("%d duplicate rows (rows %s)", len(dups), rowList(dups)), "duplicates", dups[0])
				}
			case "min-per-group":
				if d.GroupBy == "" || d.MinPerGroup <= 0 {
					continue
				}
				counts := map[string]int{}
				for _, r := range rows {
					counts[r.fields[d.GroupBy]]++
				}
				small := 0
				for _, n := range counts {
					if n < d.MinPerGroup {
						small++
					}
				}
				if small > 0 {
					hit(f.Path, fmt.Sprintf("%d of %d %s groups have fewer than %d rows", small, len(counts), d.GroupBy, d.MinPerGroup), "min-per-group", 1)
				}
			case "adversarial":
				found := false
				for _, r := range rows {
					if reAdversarial.MatchString(r.labels) {
						found = true
						break
					}
				}
				if !found && len(rows) > 0 {
					hit(f.Path, fmt.Sprintf("no adversarial or should-refuse rows among %d rows", len(rows)), "adversarial", 1)
				}
			case "staleness":
				now := e.Cfg.Now
				if now.IsZero() {
					continue
				}
				var stale []int
				for _, r := range rows {
					for _, k := range dateFields {
						v := r.fields[k]
						if v == "" {
							continue
						}
						if t, err := time.Parse("2006-01-02", v[:min(10, len(v))]); err == nil && now.Sub(t) > 180*24*time.Hour {
							stale = append(stale, r.line)
						}
						break
					}
				}
				if len(stale) > 0 {
					hit(f.Path, fmt.Sprintf("%d rows have ground truth older than 180 days (rows %s)", len(stale), rowList(stale)), "staleness", stale[0])
				}
			}
		}
	}
	return res, nil
}

type row struct {
	line      int
	canonical string
	fields    map[string]string
	// labels joins keys and short scalar values, used only for marker checks.
	labels string
}

func parseRows(p string, b []byte) ([]row, []int) {
	var rows []row
	var bad []int
	if strings.HasSuffix(strings.ToLower(p), ".csv") {
		r := csv.NewReader(strings.NewReader(string(b)))
		r.FieldsPerRecord = -1
		recs, err := r.ReadAll()
		if err != nil || len(recs) == 0 {
			return nil, []int{1}
		}
		head := recs[0]
		for i, rec := range recs[1:] {
			fields := map[string]string{}
			for j, v := range rec {
				if j < len(head) {
					fields[head[j]] = v
				}
			}
			rows = append(rows, row{line: i + 2, canonical: strings.Join(rec, "\x00"), fields: fields, labels: labelText(fields)})
		}
		return rows, bad
	}
	for i, l := range source.Lines(b) {
		if strings.TrimSpace(l) == "" {
			continue
		}
		var m map[string]any
		if err := json.Unmarshal([]byte(l), &m); err != nil {
			bad = append(bad, i+1)
			continue
		}
		canon, _ := json.Marshal(m)
		fields := map[string]string{}
		for k, v := range m {
			switch x := v.(type) {
			case string:
				fields[k] = x
			case float64, bool:
				fields[k] = fmt.Sprint(x)
			}
		}
		rows = append(rows, row{line: i + 1, canonical: string(canon), fields: fields, labels: labelText(fields)})
	}
	return rows, bad
}

func labelText(fields map[string]string) string {
	var b strings.Builder
	for k, v := range fields {
		b.WriteString(k)
		b.WriteByte(' ')
		if len(v) <= 40 {
			b.WriteString(v)
		}
		b.WriteByte(' ')
	}
	return b.String()
}

func rowList(rows []int) string {
	var s []string
	for i, r := range rows {
		if i == 10 {
			s = append(s, fmt.Sprintf("and %d more", len(rows)-10))
			break
		}
		s = append(s, fmt.Sprint(r))
	}
	return strings.Join(s, ", ")
}
