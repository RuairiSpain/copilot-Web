package insights

import (
	"context"
	"errors"
	"fmt"
	"slices"
	"sort"
	"strings"

	"github.com/ruairispain/copilot-web/foundry-doctor/internal/catalog"
	"github.com/ruairispain/copilot-web/foundry-doctor/internal/findings"
	"github.com/ruairispain/copilot-web/foundry-doctor/internal/rules"
	"github.com/ruairispain/copilot-web/foundry-doctor/pkg/sdk"
)

// CheckInput carries settings the telemetry rules need besides query results.
type CheckInput struct {
	// IdleTimeoutMinutes is the configured hosted-agent idle timeout
	// (HOST-001/002); zero means unknown.
	IdleTimeoutMinutes float64
	// Allocation (HOST-004/005, COST-005); zero means unknown.
	VCPU, MemoryGiB float64
}

// checkFn evaluates one rule from the results it needs.
type checkFn struct {
	queries []string
	// needs names an input that must be known; empty means none.
	needs string
	eval  func(res map[string]Result, in CheckInput) []hit
	// unavailable explains a rule Insights cannot evaluate from telemetry alone.
	unavailable string
}

type hit struct {
	resource string
	evidence string
	// severity, when set, lowers the catalogue severity for this finding.
	severity sdk.Severity
}

func rowsOf(res map[string]Result, id string) []map[string]any { return res[id].Rows }

var checks = map[string]checkFn{
	"FND-TRC-001": {queries: []string{"KQL-TRC-001"}, eval: func(res map[string]Result, _ CheckInput) []hit {
		return over(rowsOf(res, "KQL-TRC-001"), "tool", "loopingRuns", 0, "%s: %.0f runs called it more than 5 times (max %.0f)", "maxCalls")
	}},
	"FND-TRC-002": {queries: []string{"KQL-TRC-002"}, eval: func(res map[string]Result, _ CheckInput) []hit {
		return over(rowsOf(res, "KQL-TRC-002"), "", "swallowed", 0, "%s%.0f runs succeeded although a tool span failed (of %.0f)", "runs")
	}},
	"FND-TRC-003": {queries: []string{"KQL-TRC-003"}, eval: func(res map[string]Result, _ CheckInput) []hit {
		return over(rowsOf(res, "KQL-TRC-003"), "tool", "avgOutputTokens", 20000, "%s: average tool output %.0f tokens (max %.0f)", "maxOutputTokens")
	}},
	"FND-TRC-004": {queries: []string{"KQL-TRC-004"}, eval: func(res map[string]Result, _ CheckInput) []hit {
		var hs []hit
		for _, r := range rowsOf(res, "KQL-TRC-004") {
			p95, _ := Num(r, "p95")
			share, _ := Num(r, "share")
			if p95 > 10000 || share > 50 {
				hs = append(hs, hit{resource: Str(r, "agent") + "/" + Str(r, "spanType"),
					evidence: fmt.Sprintf("agent %s span type %s: p95 %.0f ms, %.1f%% of run time", Str(r, "agent"), Str(r, "spanType"), p95, share)})
			}
		}
		return hs
	}},
	"FND-TRC-005": {queries: []string{"KQL-TRC-005"}, eval: func(res map[string]Result, _ CheckInput) []hit {
		return under(rowsOf(res, "KQL-TRC-005"), "agent", "successRate", 95, "%s: run success %.2f%% (below 95%%)")
	}},
	"FND-TRC-006": {queries: []string{"KQL-TRC-006"}, eval: func(res map[string]Result, _ CheckInput) []hit {
		return under(rowsOf(res, "KQL-TRC-006"), "model", "cacheHitRate", 20, "%s: cached input %.1f%% on prompts over 1,024 tokens (below 20%%)")
	}},
	"FND-TRC-007": {queries: []string{"KQL-TRC-007"}, eval: func(res map[string]Result, _ CheckInput) []hit {
		var hs []hit
		prev := map[string]map[string]any{}
		for _, r := range rowsOf(res, "KQL-TRC-007") {
			a := Str(r, "agent")
			if p, ok := prev[a]; ok {
				before, _ := Num(p, "tokensPerTurn")
				after, _ := Num(r, "tokensPerTurn")
				if before > 0 && after > before*1.3 {
					hs = append(hs, hit{resource: a, evidence: fmt.Sprintf("agent %s: tokens per turn %.0f -> %.0f (+%.0f%%) from version %s to %s",
						a, before, after, 100*(after/before-1), Str(p, "version"), Str(r, "version"))})
				}
			}
			prev[a] = r
		}
		return hs
	}},
	"FND-TRC-008": {queries: []string{"KQL-TRC-008"}, eval: func(res map[string]Result, _ CheckInput) []hit {
		return over(rowsOf(res, "KQL-TRC-008"), "", "noMatchRate", 10, "%stool search no-match rate %.1f%% of %.0f searches", "searches")
	}},
	"FND-IQ-020": {queries: []string{"KQL-LAT-001"}, eval: func(res map[string]Result, _ CheckInput) []hit {
		var hs []hit
		for _, r := range rowsOf(res, "KQL-LAT-001") {
			st := strings.ToLower(Str(r, "spanType"))
			if !strings.Contains(st, "search") && !strings.Contains(st, "retriev") {
				continue
			}
			if p95, _ := Num(r, "p95"); p95 > 1000 {
				hs = append(hs, hit{resource: Str(r, "spanType"), evidence: fmt.Sprintf("search spans (%s) p95 %.0f ms; review HNSW parameters with Retrieval Lab experiments", Str(r, "spanType"), p95)})
			}
		}
		return hs
	}},
	"FND-HOST-001": {queries: []string{"KQL-SES-002"}, needs: "idle timeout (pass --idle-timeout minutes)", eval: func(res map[string]Result, in CheckInput) []hit {
		var hs []hit
		for _, r := range rowsOf(res, "KQL-SES-002") {
			if p90, ok := Num(r, "p90"); ok && in.IdleTimeoutMinutes > 1.5*p90 {
				hs = append(hs, hit{resource: Str(r, "agent"), evidence: fmt.Sprintf("agent %s: idle timeout %.0f min is above 1.5 x p90 return gap (%.1f min)", Str(r, "agent"), in.IdleTimeoutMinutes, p90)})
			}
		}
		return hs
	}},
	"FND-HOST-002": {queries: []string{"KQL-SES-002"}, needs: "idle timeout (pass --idle-timeout minutes)", eval: func(res map[string]Result, in CheckInput) []hit {
		var hs []hit
		for _, r := range rowsOf(res, "KQL-SES-002") {
			if p50, ok := Num(r, "p50"); ok && in.IdleTimeoutMinutes < p50 {
				hs = append(hs, hit{resource: Str(r, "agent"), evidence: fmt.Sprintf("agent %s: idle timeout %.0f min is below the p50 return gap (%.1f min); most returning users cold-start", Str(r, "agent"), in.IdleTimeoutMinutes, p50)})
			}
		}
		return hs
	}},
	"FND-HOST-004": {queries: []string{"KQL-HOST-001"}, needs: "allocated memory (pass --memory-gib)", eval: func(res map[string]Result, in CheckInput) []hit {
		var hs []hit
		for _, r := range rowsOf(res, "KQL-HOST-001") {
			if peak, ok := Num(r, "memPeakMiB"); ok && peak > 0 && in.MemoryGiB*1024 > 2*peak {
				hs = append(hs, hit{resource: Str(r, "agent"), evidence: fmt.Sprintf("agent %s: %.1f GiB allocated, peak %.0f MiB", Str(r, "agent"), in.MemoryGiB, peak)})
			}
		}
		return hs
	}},
	"FND-HOST-005": {queries: []string{"KQL-HOST-001"}, eval: func(res map[string]Result, _ CheckInput) []hit {
		return under(rowsOf(res, "KQL-HOST-001"), "agent", "cpuP95", 0.2, "%s: CPU p95 %.2f (below 0.20 of the allocation)")
	}},
	"FND-HOST-008": {queries: []string{"KQL-SES-004"}, eval: func(res map[string]Result, _ CheckInput) []hit {
		var hs []hit
		for _, r := range rowsOf(res, "KQL-SES-004") {
			ratio, ok := Num(r, "ratio")
			users, _ := Num(r, "activeUsers")
			if ok && users > 1 && ratio < 0.2 {
				hs = append(hs, hit{resource: Str(r, "agent"), evidence: fmt.Sprintf("agent %s: peak concurrent turns / active users = %.3f (below 0.2); a session pool would serve them with fewer sessions", Str(r, "agent"), ratio)})
			}
		}
		return hs
	}},
	"FND-COST-005": {queries: []string{"KQL-SES-001"}, needs: "allocation (pass --vcpu and --memory-gib)", eval: func(res map[string]Result, in CheckInput) []hit {
		var peak float64
		for _, r := range rowsOf(res, "KQL-SES-001") {
			if v, _ := Num(r, "activeSessions"); v > peak {
				peak = v
			}
		}
		return []hit{{resource: "hosted-compute", evidence: fmt.Sprintf("estimate: up to %.0f concurrent sessions x %.2f vCPU and %.2f GiB; multiply session-hours by the price table (insights advise sizing)", peak, in.VCPU, in.MemoryGiB)}}
	}},
	"FND-FIT-007": {unavailable: "gateway request logs with prompt hashes (no shipped query reads gateway logs yet)"},
	"FND-ORP-001": {unavailable: "resource inventory (L1) to list deployments with no telemetry at all"},
	"FND-ORP-002": {unavailable: "resource inventory (L1)"},
	"FND-ORP-003": {unavailable: "session lists (L2 metadata)"},
	"FND-ORP-004": {unavailable: "resource inventory (L1)"},
}

func over(rows []map[string]any, key, field string, limit float64, format, extra string) []hit {
	var hs []hit
	for _, r := range rows {
		v, ok := Num(r, field)
		if !ok || v <= limit {
			continue
		}
		e, _ := Num(r, extra)
		name := Str(r, key)
		label := name
		if key == "" {
			label = ""
		}
		hs = append(hs, hit{resource: name, evidence: fmt.Sprintf(format, label, v, e)})
	}
	return hs
}

func under(rows []map[string]any, key, field string, limit float64, format string) []hit {
	var hs []hit
	for _, r := range rows {
		v, ok := Num(r, field)
		if !ok || v >= limit {
			continue
		}
		hs = append(hs, hit{resource: Str(r, key), evidence: fmt.Sprintf(format, Str(r, key), v)})
	}
	return hs
}

// CheckReport is the outcome of `insights check`.
type CheckReport struct {
	Findings []sdk.Finding
	Skipped  []sdk.Skip
	Results  map[string]Result
}

// Check runs the telemetry rules of the selected Insights rules (Suite PRD
// I-02). Telemetry rules are capped at warning in dev. A rule whose query has
// no result, or whose input is unknown, is skipped, never passed.
func Check(ctx context.Context, r Runner, selected []catalog.Rule, profile string, in CheckInput) (*CheckReport, error) {
	key := rules.ProfileKey(profile)
	rep := &CheckReport{Results: map[string]Result{}}
	need := map[string]bool{}
	for _, cr := range selected {
		for _, q := range checks[cr.ID].queries {
			need[q] = true
		}
	}
	ids := make([]string, 0, len(need))
	for q := range need {
		ids = append(ids, q)
	}
	sort.Strings(ids)
	failed := map[string]string{}
	for _, q := range ids {
		res, err := r.Run(ctx, q)
		if err != nil {
			if errors.Is(err, context.Canceled) {
				return nil, err
			}
			failed[q] = findings.Redact(err.Error())
			continue
		}
		rep.Results[q] = res
	}
	for _, cr := range selected {
		c, ok := checks[cr.ID]
		skip := func(reason, capability string) {
			rep.Skipped = append(rep.Skipped, sdk.Skip{RuleID: cr.ID, Reason: reason, MissingCapability: capability})
		}
		switch {
		case !ok:
			skip(sdk.SkipNotImplemented, "")
			continue
		case c.unavailable != "":
			skip(sdk.SkipInputUnavailable, c.unavailable)
			continue
		case c.needs != "" && !hasInput(cr.ID, in):
			skip(sdk.SkipInputUnavailable, c.needs)
			continue
		}
		missing := ""
		for _, q := range c.queries {
			if msg, bad := failed[q]; bad {
				missing = q + ": " + msg
			}
		}
		if missing != "" {
			skip(sdk.SkipInputUnavailable, missing)
			continue
		}
		if slices.ContainsFunc(c.queries, func(q string) bool { return len(rep.Results[q].Rows) == 0 }) {
			skip(sdk.SkipNotApplicable, "no telemetry rows for "+strings.Join(c.queries, ", "))
			continue
		}
		sev, reason := rules.SeverityFor(cr, key)
		if reason != "" {
			skip(reason, "")
			continue
		}
		if key == "dev" && sev.Rank() > sdk.SeverityWarning.Rank() {
			sev = sdk.SeverityWarning
		}
		for _, h := range c.eval(rep.Results, in) {
			f := sdk.Finding{Resource: sdk.ResourceRef{Type: "telemetry", Name: h.resource}, Evidence: h.evidence,
				Key: "insights:" + h.resource, Confidence: sdk.ConfidenceMedium}
			rep.Findings = append(rep.Findings, rules.Enrich(f, cr, profile, sev))
		}
	}
	findings.Sort(rep.Findings)
	return rep, nil
}

func hasInput(id string, in CheckInput) bool {
	switch id {
	case "FND-HOST-001", "FND-HOST-002":
		return in.IdleTimeoutMinutes > 0
	case "FND-HOST-004":
		return in.MemoryGiB > 0
	case "FND-COST-005":
		return in.VCPU > 0 && in.MemoryGiB > 0
	}
	return true
}

// Implemented lists rule IDs Check knows.
func Implemented() []string {
	out := make([]string, 0, len(checks))
	for k := range checks {
		out = append(out, k)
	}
	sort.Strings(out)
	return out
}
