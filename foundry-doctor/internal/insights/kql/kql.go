// Package kql is the embedded Insights KQL catalogue (Suite PRD 11.2). Every
// query aggregates; attribute and table names come from an attribute map
// (11.3), never from literals in the query. Render produces the text sent to
// Log Analytics, and Verify confirms that a text is an exact rendering of a
// shipped template: the Azure transport sends nothing else (ADR-006).
//
// This package is a leaf: it imports no network or Azure package.
package kql

import (
	"embed"
	"encoding/json"
	"fmt"
	"io/fs"
	"path"
	"regexp"
	"slices"
	"strconv"
	"strings"
	"sync"
)

//go:embed queries/*.kql attributes/default.json
var embedded embed.FS

// DefaultMaxRows bounds every query result (Suite PRD 7.5).
const DefaultMaxRows = 5000

// Query is one catalogue entry.
type Query struct {
	ID           string
	Title        string
	Audience     []string
	Attributes   []string
	Params       []string
	Aggregates   bool
	LastVerified string
	// Body is the template after the header.
	Body string
}

// AttributeMap maps logical names to telemetry names.
type AttributeMap struct {
	Schema     string            `json:"schema"`
	Note       string            `json:"note,omitempty"`
	Tables     map[string]string `json:"tables"`
	Columns    map[string]string `json:"columns"`
	Attributes map[string]string `json:"attributes"`
}

// Params are the run parameters substituted into templates.
type Params struct {
	// Window is a KQL timespan literal such as 7d or 12h.
	Window     string
	MaxRows    int
	RunKey     string
	KAnonymity int
}

var (
	reHeader      = regexp.MustCompile(`^// ([a-zA-Z]+): (.*)$`)
	rePlaceholder = regexp.MustCompile(`\{\{(param|attr|col|table):([A-Za-z]+)\}\}`)
	// reEscapedPlaceholder matches a placeholder after regexp.QuoteMeta.
	reEscapedPlaceholder = regexp.MustCompile(`\\\{\\\{(param|attr|col|table):([A-Za-z]+)\\\}\\\}`)
	reIdent              = regexp.MustCompile(`^[A-Za-z_][A-Za-z0-9_]{0,63}$`)
	reAttrName           = regexp.MustCompile(`^[A-Za-z0-9_.\-]{1,128}$`)
	reWindow             = regexp.MustCompile(`^[1-9][0-9]{0,3}[dh]$`)
	reRunKey             = regexp.MustCompile(`^[0-9a-f]{64}$`)
	// contentAttributes are message-content attributes no map may point at
	// (Suite PRD 7.5: no prompt or completion content leaves the workspace).
	contentAttributes = []string{"gen_ai.prompt", "gen_ai.completion", "gen_ai.input.messages", "gen_ai.output.messages",
		"gen_ai.system_instructions", "gen_ai.tool.call.arguments", "gen_ai.tool.call.result", "gen_ai.content.prompt",
		"gen_ai.content.completion", "message", "body"}
	knownParams = []string{"window", "maxRows", "runKey", "kAnonymity"}
)

var (
	loadOnce sync.Once
	loaded   []Query
	loadErr  error
)

// Catalogue returns the embedded queries sorted by ID.
func Catalogue() ([]Query, error) {
	loadOnce.Do(func() { loaded, loadErr = parseAll(embedded) })
	return slices.Clone(loaded), loadErr
}

func parseAll(fsys fs.FS) ([]Query, error) {
	names, err := fs.Glob(fsys, "queries/*.kql")
	if err != nil {
		return nil, err
	}
	var out []Query
	for _, n := range names {
		b, err := fs.ReadFile(fsys, n)
		if err != nil {
			return nil, err
		}
		q, err := Parse(string(b))
		if err != nil {
			return nil, fmt.Errorf("%s: %w", n, err)
		}
		if q.ID+".kql" != path.Base(n) {
			return nil, fmt.Errorf("%s: id %q does not match the file name", n, q.ID)
		}
		out = append(out, q)
	}
	slices.SortFunc(out, func(a, b Query) int { return strings.Compare(a.ID, b.ID) })
	return out, nil
}

// Parse reads a query file: a header of "// key: value" lines, then the body.
func Parse(text string) (Query, error) {
	var q Query
	lines := strings.Split(strings.TrimRight(text, "\n"), "\n")
	i := 0
	for ; i < len(lines); i++ {
		m := reHeader.FindStringSubmatch(lines[i])
		if m == nil {
			break
		}
		v := strings.TrimSpace(m[2])
		list := func() []string {
			var o []string
			for _, x := range strings.Split(v, ",") {
				if x = strings.TrimSpace(x); x != "" {
					o = append(o, x)
				}
			}
			return o
		}
		switch m[1] {
		case "id":
			q.ID = v
		case "title":
			q.Title = v
		case "audience":
			q.Audience = list()
		case "tables":
		case "attributes":
			q.Attributes = list()
		case "params":
			q.Params = list()
		case "aggregates":
			q.Aggregates = v == "true"
		case "lastVerified":
			q.LastVerified = v
		default:
			return q, fmt.Errorf("unknown header %q", m[1])
		}
	}
	q.Body = strings.Join(lines[i:], "\n")
	return q, q.Check()
}

// Check is the static check of Suite PRD 7.5 and section 15: the header is
// complete, the query aggregates, Properties is only read by key, the row
// count is capped, and every placeholder is declared.
func (q Query) Check() error {
	var probs []string
	if !strings.HasPrefix(q.ID, "KQL-") || q.Title == "" || q.LastVerified == "" || len(q.Audience) == 0 {
		probs = append(probs, "header needs id, title, audience and lastVerified")
	}
	if !q.Aggregates {
		probs = append(probs, "header must declare aggregates: true")
	}
	if !strings.Contains(q.Body, "| summarize ") {
		probs = append(probs, "query must summarize")
	}
	if strings.Count(q.Body, "{{col:properties}}") != strings.Count(q.Body, "{{col:properties}}[") {
		probs = append(probs, "Properties may only be read by key, never projected whole")
	}
	last := strings.TrimSpace(q.Body[strings.LastIndex(q.Body, "\n")+1:])
	if last != "| take {{param:maxRows}}" && !regexp.MustCompile(`^\| top ([1-9][0-9]{0,2}) by `).MatchString(last) {
		probs = append(probs, "query must end with | take {{param:maxRows}} or a small | top N by")
	}
	for _, m := range rePlaceholder.FindAllStringSubmatch(q.Body, -1) {
		switch m[1] {
		case "param":
			if !slices.Contains(knownParams, m[2]) || !slices.Contains(q.Params, m[2]) {
				probs = append(probs, "undeclared or unknown param "+m[2])
			}
		case "attr":
			if !slices.Contains(q.Attributes, m[2]) {
				probs = append(probs, "undeclared attribute "+m[2])
			}
		}
	}
	for _, bad := range []string{"externaldata", "evaluate ", "invoke ", "| project-reorder", "message"} {
		if strings.Contains(strings.ToLower(q.Body), bad) {
			probs = append(probs, "forbidden token "+strings.TrimSpace(bad))
		}
	}
	if len(probs) > 0 {
		return fmt.Errorf("%s: %s", q.ID, strings.Join(slices.Compact(slices.Sorted(slices.Values(probs))), "; "))
	}
	return nil
}

// DefaultAttributes returns the embedded attribute map.
func DefaultAttributes() (AttributeMap, error) {
	b, err := embedded.ReadFile("attributes/default.json")
	if err != nil {
		return AttributeMap{}, err
	}
	return ParseAttributes(b)
}

// ParseAttributes decodes and validates an attribute map. Names are checked
// against a strict charset, and content attributes are refused.
func ParseAttributes(b []byte) (AttributeMap, error) {
	var m AttributeMap
	dec := json.NewDecoder(strings.NewReader(string(b)))
	dec.DisallowUnknownFields()
	if err := dec.Decode(&m); err != nil {
		return m, fmt.Errorf("attribute map: %w", err)
	}
	if m.Schema != "insights-attributes-v1" {
		return m, fmt.Errorf("attribute map: schema must be insights-attributes-v1")
	}
	for k, v := range m.Tables {
		if !reIdent.MatchString(v) {
			return m, fmt.Errorf("attribute map: table %s=%q is not a valid table name", k, v)
		}
	}
	for k, v := range m.Columns {
		if !reIdent.MatchString(v) {
			return m, fmt.Errorf("attribute map: column %s=%q is not a valid column name", k, v)
		}
	}
	for k, v := range m.Attributes {
		if !reAttrName.MatchString(v) {
			return m, fmt.Errorf("attribute map: attribute %s=%q has characters outside [A-Za-z0-9_.-]", k, v)
		}
		if slices.Contains(contentAttributes, strings.ToLower(v)) {
			return m, fmt.Errorf("attribute map: %s=%q reads message content, which Insights never queries", k, v)
		}
	}
	return m, nil
}

// Validate checks run parameters.
func (p Params) Validate() error {
	if !reWindow.MatchString(p.Window) {
		return fmt.Errorf("window %q must be a KQL timespan such as 7d or 12h", p.Window)
	}
	if p.MaxRows < 1 || p.MaxRows > 50000 {
		return fmt.Errorf("maxRows must be 1..50000")
	}
	if p.RunKey != "" && !reRunKey.MatchString(p.RunKey) {
		return fmt.Errorf("run key must be 64 lowercase hex characters")
	}
	if p.KAnonymity < 2 || p.KAnonymity > 1000 {
		return fmt.Errorf("kAnonymity must be 2..1000")
	}
	return nil
}

// Render substitutes parameters and attribute names into q.
func Render(q Query, p Params, m AttributeMap) (string, error) {
	if err := p.Validate(); err != nil {
		return "", err
	}
	if slices.Contains(q.Params, "runKey") && p.RunKey == "" {
		return "", fmt.Errorf("%s needs a per-run hashing key (set insights.userHash.saltEnv)", q.ID)
	}
	var errs []string
	out := rePlaceholder.ReplaceAllStringFunc(q.Body, func(ph string) string {
		g := rePlaceholder.FindStringSubmatch(ph)
		var v string
		var ok bool
		switch g[1] {
		case "param":
			switch g[2] {
			case "window":
				v, ok = p.Window, true
			case "maxRows":
				v, ok = strconv.Itoa(p.MaxRows), true
			case "runKey":
				v, ok = p.RunKey, true
			case "kAnonymity":
				v, ok = strconv.Itoa(p.KAnonymity), true
			}
		case "attr":
			v, ok = m.Attributes[g[2]]
		case "col":
			v, ok = m.Columns[g[2]]
		case "table":
			v, ok = m.Tables[g[2]]
		}
		if !ok {
			errs = append(errs, g[1]+":"+g[2])
		}
		return v
	})
	if len(errs) > 0 {
		return "", fmt.Errorf("%s: attribute map lacks %s", q.ID, strings.Join(errs, ", "))
	}
	return out, nil
}

var (
	verifyOnce sync.Once
	verifyRes  []*regexp.Regexp
)

// Verify reports whether text is a rendering of a shipped query with valid
// parameters and attribute names. The Azure transport calls it before
// sending any Insights query.
func Verify(text string) error {
	verifyOnce.Do(func() {
		qs, err := Catalogue()
		if err != nil {
			return
		}
		for _, q := range qs {
			pat := regexp.QuoteMeta(q.Body)
			pat = reEscapedPlaceholder.ReplaceAllStringFunc(pat, func(ph string) string {
				g := rePlaceholder.FindStringSubmatch(strings.ReplaceAll(ph, `\`, ""))
				switch g[1] + ":" + g[2] {
				case "param:window":
					return `[1-9][0-9]{0,3}[dh]`
				case "param:maxRows":
					return `[1-9][0-9]{0,4}`
				case "param:runKey":
					return `[0-9a-f]{64}`
				case "param:kAnonymity":
					return `[0-9]{1,4}`
				case "table:" + g[2], "col:" + g[2]:
					return `[A-Za-z_][A-Za-z0-9_]{0,63}`
				}
				return `[A-Za-z0-9_.\-]{1,128}`
			})
			verifyRes = append(verifyRes, regexp.MustCompile(`^`+pat+`$`))
		}
	})
	for _, re := range verifyRes {
		if re.MatchString(text) {
			return nil
		}
	}
	return fmt.Errorf("query is not a rendering of a shipped Insights query")
}

// Timespan converts an ISO 8601 duration (P7D, PT12H) to a KQL timespan.
func Timespan(iso string) (string, error) {
	m := regexp.MustCompile(`^P(?:([0-9]+)D)?(?:T([0-9]+)H)?$`).FindStringSubmatch(iso)
	if m == nil || m[1] == "" && m[2] == "" {
		return "", fmt.Errorf("time range %q must be PnD or PTnH", iso)
	}
	if m[1] != "" && m[2] == "" {
		return m[1] + "d", nil
	}
	h, _ := strconv.Atoi(m[2])
	if m[1] != "" {
		d, _ := strconv.Atoi(m[1])
		h += 24 * d
	}
	return strconv.Itoa(h) + "h", nil
}
