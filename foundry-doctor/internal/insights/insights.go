// Package insights is Foundry Insights (Suite PRD 10.4, 11): aggregate-only
// telemetry queries (data-access level L3), per-run user hashing,
// k-anonymity, telemetry checks, advisors, dashboards and reports.
//
// Queries come only from the embedded KQL catalogue (package kql). A Source
// executes them: Live calls Log Analytics through the allow-listed Azure
// transport; Recorded replays JSON results for tests and offline use.
package insights

import (
	"context"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"regexp"
	"slices"
	"strconv"
	"strings"

	"github.com/ruairispain/copilot-web/foundry-doctor/internal/insights/kql"
)

// Table is a query result.
type Table struct {
	Columns []string `json:"columns"`
	Rows    [][]any  `json:"rows"`
}

// Records returns rows as column-name maps.
func (t Table) Records() []map[string]any {
	out := make([]map[string]any, 0, len(t.Rows))
	for _, r := range t.Rows {
		m := map[string]any{}
		for i, c := range t.Columns {
			if i < len(r) {
				m[c] = r[i]
			}
		}
		out = append(out, m)
	}
	return out
}

// Num reads a numeric field (JSON numbers or numeric strings).
func Num(m map[string]any, k string) (float64, bool) {
	switch v := m[k].(type) {
	case float64:
		return v, true
	case int:
		return float64(v), true
	case int64:
		return float64(v), true
	case json.Number:
		f, err := v.Float64()
		return f, err == nil
	case string:
		f, err := strconv.ParseFloat(v, 64)
		return f, err == nil
	}
	return 0, false
}

// Str reads a string field.
func Str(m map[string]any, k string) string {
	if v, ok := m[k].(string); ok {
		return v
	}
	if v, ok := m[k]; ok && v != nil {
		return fmt.Sprint(v)
	}
	return ""
}

// Source executes one rendered catalogue query.
type Source interface {
	Query(ctx context.Context, q kql.Query, text, timespan string) (Table, error)
}

// LogQuerier is the Azure transport method Live needs (azure.Adapter).
type LogQuerier interface {
	QueryInsightsTable(ctx context.Context, workspaceGUID, query, timespan string) (Table, error)
}

// Live runs queries against a Log Analytics workspace.
type Live struct {
	Workspace string
	Client    LogQuerier
}

// Query implements Source.
func (l Live) Query(ctx context.Context, _ kql.Query, text, timespan string) (Table, error) {
	return l.Client.QueryInsightsTable(ctx, l.Workspace, text, timespan)
}

// Recorded replays results from <Dir>/<query-id>.json. It never runs a query;
// a missing file is ErrNoRecording.
type Recorded struct{ Dir string }

// ErrNoRecording marks a query without a recorded result.
var ErrNoRecording = errors.New("no recorded result for query")

var safeID = regexp.MustCompile(`^KQL-[A-Z]+-[0-9]{3}$`)

// Query implements Source.
func (r Recorded) Query(_ context.Context, q kql.Query, _, _ string) (Table, error) {
	if !safeID.MatchString(q.ID) {
		return Table{}, fmt.Errorf("invalid query id %q", q.ID)
	}
	b, err := os.ReadFile(filepath.Join(r.Dir, q.ID+".json"))
	if errors.Is(err, os.ErrNotExist) {
		return Table{}, fmt.Errorf("%w %s", ErrNoRecording, q.ID)
	}
	if err != nil {
		return Table{}, err
	}
	var t Table
	if err := json.Unmarshal(b, &t); err != nil {
		return Table{}, fmt.Errorf("recorded %s: %w", q.ID, err)
	}
	return t, nil
}

// RunKey derives the per-run hashing key of Suite PRD 7.5 (v2.1):
// HMAC-SHA256(salt, workspace + timeRange + reportID). The long-term salt is
// never sent; a leaked run key links hashes inside one run only.
func RunKey(salt, workspace, timeRange, reportID string) string {
	if salt == "" {
		return ""
	}
	mac := hmac.New(sha256.New, []byte(salt))
	mac.Write([]byte(workspace + "\x00" + timeRange + "\x00" + reportID))
	return hex.EncodeToString(mac.Sum(nil))
}

// Runner renders and runs catalogue queries.
type Runner struct {
	Source    Source
	Attrs     kql.AttributeMap
	AttrsName string
	Params    kql.Params
	// TimeRange is the ISO 8601 duration (P7D) sent as the API timespan.
	TimeRange string
	Workspace string
	// Salt is held only to refuse a query that would contain it.
	Salt string
}

// Result is one query result in the insights-result-v1 shape
// (schemas/insights-result.schema.json). It has no user identifiers except
// per-run hashes, and never the run key or salt.
type Result struct {
	SchemaVersion    string           `json:"schemaVersion"`
	Tool             string           `json:"tool"`
	QueryID          string           `json:"queryId"`
	Parameters       map[string]any   `json:"parameters"`
	TimeRange        string           `json:"timeRange"`
	WorkspaceHash    string           `json:"workspaceHash"`
	Rows             []map[string]any `json:"rows"`
	SuppressedGroups int              `json:"suppressedGroups"`
	AttributesMap    string           `json:"attributesMap"`
	GeneratedAt      string           `json:"generatedAt,omitempty"`
	Truncated        bool             `json:"truncated,omitempty"`
}

// Run executes the catalogue query id.
func (r Runner) Run(ctx context.Context, id string) (Result, error) {
	qs, err := kql.Catalogue()
	if err != nil {
		return Result{}, err
	}
	i := slices.IndexFunc(qs, func(q kql.Query) bool { return q.ID == id })
	if i < 0 {
		return Result{}, fmt.Errorf("unknown query %q (run: foundry-doctor insights query --list)", id)
	}
	q := qs[i]
	text, err := kql.Render(q, r.Params, r.Attrs)
	if err != nil {
		return Result{}, err
	}
	if r.Salt != "" && strings.Contains(text, r.Salt) {
		return Result{}, errors.New("refusing to send a query that contains the hashing salt")
	}
	t, err := r.Source.Query(ctx, q, text, r.TimeRange)
	if err != nil {
		return Result{}, err
	}
	res := Result{SchemaVersion: "insights-result-v1", Tool: "foundry-doctor", QueryID: q.ID, TimeRange: r.TimeRange,
		Parameters:    map[string]any{"window": r.Params.Window, "maxRows": r.Params.MaxRows, "kAnonymity": r.Params.KAnonymity},
		WorkspaceHash: hashShort(r.Workspace), AttributesMap: r.AttrsName, Rows: t.Records()}
	if len(res.Rows) > r.Params.MaxRows {
		res.Rows, res.Truncated = res.Rows[:r.Params.MaxRows], true
	}
	res.SuppressedGroups = enforceKAnonymity(res.Rows, r.Params.KAnonymity)
	return res, nil
}

// enforceKAnonymity is a second line behind the KQL: any row with a "users"
// count below k has its user-level fields replaced by "other" and its count
// cleared. It returns the number of suppressed groups.
func enforceKAnonymity(rows []map[string]any, k int) int {
	n := 0
	for _, r := range rows {
		u, ok := Num(r, "users")
		if !ok || u >= float64(k) {
			continue
		}
		n++
		// Blank every value, measures included: a row below k must not reveal
		// the usage of an identifiable group.
		for key := range r {
			r[key] = nil
		}
		for _, key := range []string{"user", "team"} {
			if _, has := r[key]; has {
				r[key] = "other"
			}
		}
	}
	return n
}

func hashShort(s string) string {
	if s == "" {
		return ""
	}
	sum := sha256.Sum256([]byte(s))
	return hex.EncodeToString(sum[:])[:16]
}
