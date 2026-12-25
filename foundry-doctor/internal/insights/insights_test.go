package insights

import (
	"context"
	"encoding/json"
	"path/filepath"
	"strings"
	"testing"

	"github.com/ruairispain/copilot-web/foundry-doctor/internal/catalog"
	"github.com/ruairispain/copilot-web/foundry-doctor/internal/insights/kql"
	ruledata "github.com/ruairispain/copilot-web/foundry-doctor/rules"
)

func runner(t *testing.T, set string) Runner {
	t.Helper()
	m, err := kql.DefaultAttributes()
	if err != nil {
		t.Fatal(err)
	}
	return Runner{Source: Recorded{Dir: filepath.Join("..", "..", "samples", "insights", "recorded", set)}, Attrs: m, AttrsName: "default",
		Params: kql.Params{Window: "7d", MaxRows: 5000, RunKey: RunKey("salt-value", "ws", "P7D", "r1"), KAnonymity: 5}, TimeRange: "P7D", Workspace: "ws", Salt: "salt-value"}
}

func insightsRules(t *testing.T) []catalog.Rule {
	rs, err := catalog.Load(context.Background(), ruledata.FS, ruledata.Root)
	if err != nil {
		t.Fatal(err)
	}
	return catalog.ForProduct(rs, catalog.ProductInsights)
}

func TestCheckRecorded(t *testing.T) {
	sel := insightsRules(t)
	in := CheckInput{IdleTimeoutMinutes: 60, VCPU: 1, MemoryGiB: 2}
	bad, err := Check(context.Background(), runner(t, "unhealthy"), sel, "foundry-prod", in)
	if err != nil {
		t.Fatal(err)
	}
	fired := map[string]bool{}
	for _, f := range bad.Findings {
		fired[f.RuleID] = true
	}
	for _, id := range []string{"FND-TRC-001", "FND-TRC-002", "FND-TRC-003", "FND-TRC-004", "FND-TRC-005", "FND-TRC-006", "FND-TRC-007", "FND-TRC-008",
		"FND-IQ-020", "FND-HOST-001", "FND-HOST-004", "FND-HOST-005", "FND-HOST-008", "FND-COST-005"} {
		if !fired[id] {
			t.Errorf("%s did not fire on the unhealthy recording", id)
		}
	}
	for _, id := range []string{"FND-FIT-007", "FND-ORP-001"} {
		found := false
		for _, s := range bad.Skipped {
			if s.RuleID == id && s.MissingCapability != "" {
				found = true
			}
		}
		if !found {
			t.Errorf("%s must be skipped with a missing capability", id)
		}
	}
	good, err := Check(context.Background(), runner(t, "healthy"), sel, "foundry-prod", in)
	if err != nil {
		t.Fatal(err)
	}
	for _, f := range good.Findings {
		if f.RuleID != "FND-COST-005" { // informational estimate always reports
			t.Errorf("healthy recording fired %s: %s", f.RuleID, f.Evidence)
		}
	}
	none, err := Check(context.Background(), runner(t, "healthy"), sel, "foundry-prod", CheckInput{})
	if err != nil {
		t.Fatal(err)
	}
	for _, s := range none.Skipped {
		if s.RuleID == "FND-HOST-001" && !strings.Contains(s.MissingCapability, "idle timeout") {
			t.Errorf("HOST-001 skip should name the missing idle timeout, got %+v", s)
		}
	}
	dev, _ := Check(context.Background(), runner(t, "unhealthy"), sel, "foundry-dev", in)
	for _, f := range dev.Findings {
		if f.Severity == "error" {
			t.Errorf("%s is error in dev; telemetry rules are capped at warning", f.RuleID)
		}
	}
}

func TestResultsCarryNoSaltOrRunKey(t *testing.T) {
	r := runner(t, "unhealthy")
	res, err := r.Run(context.Background(), "KQL-TOK-002")
	if err != nil {
		t.Fatal(err)
	}
	b, _ := json.Marshal(res)
	if strings.Contains(string(b), r.Params.RunKey) || strings.Contains(string(b), "salt-value") {
		t.Fatal("result leaks the run key or salt")
	}
	if res.SuppressedGroups != 1 {
		t.Fatalf("k-anonymity: suppressed %d groups, want 1", res.SuppressedGroups)
	}
	for _, row := range res.Rows {
		if Str(row, "user") != "other" {
			if u, _ := Num(row, "users"); u < 5 {
				t.Fatalf("group below k kept: %v", row)
			}
		}
	}
}

func TestRunKeyNeverEqualsSaltAndChangesPerRun(t *testing.T) {
	a, b := RunKey("s", "ws", "P7D", "r1"), RunKey("s", "ws", "P7D", "r2")
	if a == b || a == "s" || len(a) != 64 {
		t.Fatalf("run keys %q %q", a, b)
	}
	if RunKey("", "ws", "P7D", "r1") != "" {
		t.Fatal("no salt must give no key")
	}
}

func TestAdvisors(t *testing.T) {
	s := Sizing(SizingInput{VCPU: 2, MemoryGiB: 4, CPUP95: 0.1, MemPeakMiB: 600, HaveMetrics: true}, nil)
	if !strings.Contains(s.Recommendation, "0.50 vCPU") || !strings.Contains(s.Recommendation, "1.0 GiB") {
		t.Fatalf("sizing: %s", s.Recommendation)
	}
	if !strings.Contains(s.MonthlyEffect, "no price table") {
		t.Fatalf("sizing without prices must say so: %s", s.MonthlyEffect)
	}
	if n := Sizing(SizingInput{VCPU: 2, MemoryGiB: 4}, nil); n.Confidence != "low" {
		t.Fatal("sizing without metrics must fall back to low confidence")
	}
	ss := Sessions(SessionsInput{TimeoutMinutes: 60, P50: 6, P90: 20}, nil)
	if !strings.Contains(ss.Recommendation, "13 minutes") {
		t.Fatalf("sessions: %s", ss.Recommendation)
	}
	if Sessions(SessionsInput{TimeoutMinutes: 60, P50: 600, P90: 900}, nil).Recommendation == "" ||
		!strings.Contains(Sessions(SessionsInput{P50: 600, P90: 900}, nil).Recommendation, "240 minutes") {
		t.Fatal("sessions must clamp to 240")
	}
	m := Multiplexing(MultiplexingInput{PeakConcurrentTurns: 30, ActiveUsers: 300})
	if !strings.Contains(m.Recommendation, "36 sessions") {
		t.Fatalf("multiplexing: %s", m.Recommendation)
	}
	if !strings.HasPrefix(Multiplexing(MultiplexingInput{PeakConcurrentTurns: 30, ActiveUsers: 40}).Recommendation, "No") {
		t.Fatal("multiplexing at ratio 0.75 should be no")
	}
	if b := BFF(BFFInput{ExpectedUsers: 2000, Channel: "teams"}); !strings.Contains(b.Recommendation, "backend-for-frontend") || len(b.Evidence) != 2 {
		t.Fatalf("bff: %+v", b)
	}
	if b := BFF(BFFInput{ExpectedUsers: 10, Channel: "web"}); !strings.HasPrefix(b.Recommendation, "No") {
		t.Fatal("bff for a small web app should be no")
	}
}

func TestRenderAndReport(t *testing.T) {
	m, _ := kql.DefaultAttributes()
	p := kql.Params{Window: "7d", MaxRows: 5000, KAnonymity: 5}
	for _, target := range []string{"workbook", "grafana", "kql"} {
		files, cmds, err := Render(target, p, m)
		if err != nil || len(files) == 0 || len(cmds) == 0 {
			t.Fatalf("%s: %v files=%d cmds=%d", target, err, len(files), len(cmds))
		}
		for _, f := range files {
			if strings.HasSuffix(f.Path, ".json") && !json.Valid(f.Data) {
				t.Fatalf("%s: invalid JSON", f.Path)
			}
		}
	}
	r := runner(t, "unhealthy")
	res := map[string]Result{}
	ids, _ := ReportQueries("manager")
	for _, id := range ids {
		x, err := r.Run(context.Background(), id)
		if err != nil {
			t.Fatal(err)
		}
		res[id] = x
	}
	html, err := HTMLReport(ReportData{Audience: "manager", TimeRange: "P7D", Sources: []string{"recorded"}, K: 5, Results: res})
	if err != nil {
		t.Fatal(err)
	}
	for _, want := range []string{"<th scope=\"col\">", "estimates", "k-anonymity 5", "KQL-COST-001"} {
		if !strings.Contains(string(html), want) {
			t.Errorf("report lacks %q", want)
		}
	}
	if md := MarkdownReport(ReportData{Audience: "manager", Results: res}); !strings.Contains(string(md), "| conversations |") && !strings.Contains(string(md), "conversations") {
		t.Error("markdown report lacks table")
	}
}
