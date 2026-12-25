package app

import (
	"bytes"
	"context"
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"text/tabwriter"

	"github.com/ruairispain/copilot-web/foundry-doctor/internal/azure"
	"github.com/ruairispain/copilot-web/foundry-doctor/internal/catalog"
	"github.com/ruairispain/copilot-web/foundry-doctor/internal/config"
	"github.com/ruairispain/copilot-web/foundry-doctor/internal/findings"
	"github.com/ruairispain/copilot-web/foundry-doctor/internal/insights"
	"github.com/ruairispain/copilot-web/foundry-doctor/internal/insights/kql"
	"github.com/ruairispain/copilot-web/foundry-doctor/pkg/sdk"
)

// InsightsRequest carries the flags of every `insights` subcommand
// (Suite PRD 10.4).
type InsightsRequest struct {
	Action   string // probe, query, check, render, report, advise
	Dir      string
	Recorded string // replay recorded results instead of querying
	QueryID  string
	List     bool
	Format   string
	Out      string
	Packs    []string
	Profile  string
	Audience string
	Target   string
	Advisor  string
	Agent    string
	// Inputs the telemetry cannot supply.
	IdleTimeout     float64
	VCPU, MemoryGiB float64
	FailOn          sdk.Severity
	Strict          bool
	// Getenv is injected for tests (salt lookup).
	Getenv func(string) string
}

type liveQuerier struct{ a *azure.Adapter }

func (l liveQuerier) QueryInsightsTable(ctx context.Context, ws, q, span string) (insights.Table, error) {
	cols, rows, err := l.a.InsightsTable(ctx, ws, q, span)
	return insights.Table{Columns: cols, Rows: rows}, err
}

func (r *InsightsRequest) runner(ctx context.Context, cfg *config.Config) (insights.Runner, *config.Insights, error) {
	in := &config.Insights{}
	if cfg != nil && cfg.Insights != nil {
		in = cfg.Insights
	}
	getenv := r.Getenv
	if getenv == nil {
		getenv = os.Getenv
	}
	tr := in.TimeRange
	if tr == "" {
		tr = "P7D"
	}
	window, err := kql.Timespan(tr)
	if err != nil {
		return insights.Runner{}, nil, Usagef("insights.timeRange: %s", err)
	}
	var attrs kql.AttributeMap
	name := "default"
	if in.Attributes != "" && in.Attributes != "default" {
		b, err := os.ReadFile(filepath.Join(r.Dir, in.Attributes))
		if err != nil {
			return insights.Runner{}, nil, fmt.Errorf("%w: insights.attributes: %w", ErrUnavailable, err)
		}
		if attrs, err = kql.ParseAttributes(b); err != nil {
			return insights.Runner{}, nil, Usagef("%s", err)
		}
		name = in.Attributes
	} else if attrs, err = kql.DefaultAttributes(); err != nil {
		return insights.Runner{}, nil, err
	}
	k := in.KAnonymity
	if k == 0 {
		k = 5
	}
	maxRows := in.MaxRows
	if maxRows == 0 {
		maxRows = kql.DefaultMaxRows
	}
	saltEnv := in.UserHash.SaltEnv
	if saltEnv == "" {
		saltEnv = "FOUNDRY_INSIGHTS_SALT"
	}
	salt := getenv(saltEnv)
	var rid [8]byte
	_, _ = rand.Read(rid[:])
	run := insights.Runner{Attrs: attrs, AttrsName: name, TimeRange: tr, Workspace: in.WorkspaceID, Salt: salt,
		Params: kql.Params{Window: window, MaxRows: maxRows, KAnonymity: k, RunKey: insights.RunKey(salt, in.WorkspaceID, tr, hex.EncodeToString(rid[:]))}}
	switch {
	case r.Recorded != "":
		run.Source = insights.Recorded{Dir: r.Recorded}
		if run.Params.RunKey == "" {
			run.Params.RunKey = strings.Repeat("0", 64)
		}
	case r.Action == "render":
		// render never queries.
	case in.WorkspaceID == "":
		return insights.Runner{}, nil, fmt.Errorf("%w: insights.workspaceId is not set in %s (or pass --recorded <dir>)", ErrUnavailable, RepoConfigPath)
	default:
		a, err := azure.New(azure.Options{})
		if err != nil {
			return insights.Runner{}, nil, err
		}
		run.Source = insights.Live{Workspace: in.WorkspaceID, Client: liveQuerier{a}}
	}
	return run, in, nil
}

// Insights dispatches the insights subcommands. Insights reads aggregates
// only and deploys nothing.
func Insights(ctx context.Context, svc Services, req InsightsRequest, stdout io.Writer) (int, error) {
	if req.Dir == "" {
		req.Dir = "."
	}
	if req.Format == "" {
		req.Format = "console"
	}
	cfg, err := repoConfig(req.Dir)
	if err != nil {
		return ExitCodeForError(err), err
	}
	if req.Action == "query" && req.List {
		qs, err := kql.Catalogue()
		if err != nil {
			return ExitInternal, err
		}
		tw := tabwriter.NewWriter(stdout, 0, 4, 2, ' ', 0)
		fmt.Fprintln(tw, "QUERY\tAUDIENCE\tTITLE")
		for _, q := range qs {
			fmt.Fprintf(tw, "%s\t%s\t%s\n", q.ID, strings.Join(q.Audience, ","), q.Title)
		}
		return ExitOK, tw.Flush()
	}
	run, in, err := req.runner(ctx, cfg)
	if err != nil {
		return ExitCodeForError(err), err
	}
	out := func(b []byte) (int, error) {
		if err := svc.emit(req.Out, b, stdout); err != nil {
			return ExitInternal, err
		}
		return ExitOK, nil
	}
	switch req.Action {
	case "probe":
		res, err := run.Run(ctx, "KQL-PROBE-001")
		if err != nil {
			return ExitCodeForError(err), wrapUnavailable(err)
		}
		var b bytes.Buffer
		fmt.Fprintf(&b, "Attribute map %q against recent spans (%s):\n", run.AttrsName, run.TimeRange)
		if len(res.Rows) == 0 {
			b.WriteString("  no spans found\n")
			return out(b.Bytes())
		}
		row := res.Rows[0]
		total, _ := insights.Num(row, "spans")
		keys := make([]string, 0, len(run.Attrs.Attributes))
		for k := range run.Attrs.Attributes {
			keys = append(keys, k)
		}
		slices.Sort(keys)
		var missing []string
		for _, k := range keys {
			n, _ := insights.Num(row, k)
			state := "seen"
			if n == 0 {
				state, missing = "NOT SEEN", append(missing, k)
			}
			fmt.Fprintf(&b, "  %-18s %-36s %-8s %.0f of %.0f spans\n", k, run.Attrs.Attributes[k], state, n, total)
		}
		if len(missing) > 0 {
			fmt.Fprintf(&b, "\n%d attributes were not seen. Copy internal/insights/kql/attributes/default.json, map %s to the names your telemetry uses, and set insights.attributes to the file.\n",
				len(missing), strings.Join(missing, ", "))
		}
		return out(b.Bytes())
	case "query":
		if req.QueryID == "" {
			return ExitUnavailable, Usagef("insights query needs a query ID (see --list)")
		}
		res, err := run.Run(ctx, strings.ToUpper(req.QueryID))
		if err != nil {
			return ExitCodeForError(err), wrapUnavailable(err)
		}
		switch req.Format {
		case "json":
			b, _ := json.MarshalIndent(res, "", "  ")
			return out(append(b, '\n'))
		case "csv":
			return out(csvTable(res.Rows))
		default:
			return out(textTable(res))
		}
	case "check":
		rs, defs, err := svc.suite(ctx)
		if err != nil {
			return ExitCodeForError(err), err
		}
		packs := req.Packs
		if len(packs) == 0 && cfg != nil {
			packs = cfg.Rules.Packs
		}
		if len(packs) == 0 {
			packs = []string{"insights-core", "insights-hosted", "insights-traces", "insights-hygiene"}
		}
		enabled, err := catalog.EnabledPacks(defs, packs, catalog.ProductInsights)
		if err != nil {
			return ExitUnavailable, Usagef("%s", err)
		}
		profile := profileName(req.Profile, cfg)
		rep, err := insights.Check(ctx, run, catalog.SelectPacks(rs, enabled, catalog.ProductInsights), profile,
			insights.CheckInput{IdleTimeoutMinutes: req.IdleTimeout, VCPU: req.VCPU, MemoryGiB: req.MemoryGiB})
		if err != nil {
			return ExitCodeForError(err), err
		}
		failOn := req.FailOn
		if failOn == "" {
			failOn = sdk.SeverityError
		}
		code := ExitCode(Outcome{Findings: rep.Findings, Skips: rep.Skipped, FailOn: failOn, Strict: req.Strict})
		var b bytes.Buffer
		notes := []string{fmt.Sprintf("Foundry Doctor %s · insights check · %s · packs %s · aggregates only", ToolVersion, run.TimeRange, strings.Join(enabled, ", "))}
		if err := svc.Reporter.Render(&b, req.Format, Report{Profile: profile, Findings: rep.Findings, Skipped: rep.Skipped, ExitCode: code, Notes: notes}); err != nil {
			return ExitCodeForError(err), err
		}
		if _, err := out(b.Bytes()); err != nil {
			return ExitInternal, err
		}
		return code, nil
	case "render":
		target := req.Target
		if target == "" {
			target = "workbook"
		}
		files, cmds, err := insights.Render(target, kql.Params{Window: run.Params.Window, MaxRows: run.Params.MaxRows, KAnonymity: run.Params.KAnonymity}, run.Attrs)
		if err != nil {
			return ExitUnavailable, Usagef("%s", err)
		}
		dir := req.Out
		if dir == "" {
			dir = filepath.Join(req.Dir, "infra", "dashboards")
		}
		for _, f := range files {
			p := filepath.Join(dir, filepath.FromSlash(f.Path))
			if err := os.MkdirAll(filepath.Dir(p), 0o755); err != nil {
				return ExitInternal, err
			}
			if err := os.WriteFile(p, f.Data, 0o644); err != nil {
				return ExitInternal, err
			}
		}
		fmt.Fprintf(stdout, "Wrote %d files to %s. Nothing was deployed.\nTo deploy:\n", len(files), dir)
		for _, c := range cmds {
			fmt.Fprintf(stdout, "  %s\n", c)
		}
		fmt.Fprintln(stdout, "Queries that hash users contain a zero run key; dashboards show hashed groups only, never identities.")
		return ExitOK, nil
	case "report":
		ids, err := insights.ReportQueries(req.Audience)
		if err != nil {
			return ExitUnavailable, Usagef("%s", err)
		}
		results := map[string]insights.Result{}
		for _, id := range ids {
			res, err := run.Run(ctx, id)
			if err != nil {
				fmt.Fprintf(svc.stderrOr(), "warning: %s: %s\n", id, findings.Redact(err.Error()))
				continue
			}
			results[id] = res
		}
		prices, err := insights.LoadPrices(pathIn(req.Dir, in.Prices))
		if err != nil {
			return ExitUnavailable, Usagef("insights.prices: %s", err)
		}
		d := insights.ReportData{Audience: req.Audience, TimeRange: run.TimeRange, K: run.Params.KAnonymity, Results: results,
			Sources: []string{map[bool]string{true: "recorded results " + req.Recorded, false: "Log Analytics workspace"}[req.Recorded != ""]}}
		if prices != nil {
			d.PriceDate = prices.LastVerified
		}
		if strings.HasSuffix(req.Out, ".md") || req.Format == "markdown" {
			return out(insights.MarkdownReport(d))
		}
		html, err := insights.HTMLReport(d)
		if err != nil {
			return ExitInternal, err
		}
		return out(html)
	case "advise":
		prices, err := insights.LoadPrices(pathIn(req.Dir, in.Prices))
		if err != nil {
			return ExitUnavailable, Usagef("insights.prices: %s", err)
		}
		a, err := advise(ctx, run, req, cfg, prices)
		if err != nil {
			return ExitCodeForError(err), wrapUnavailable(err)
		}
		if req.Format == "json" {
			b, _ := json.MarshalIndent(a, "", "  ")
			return out(append(b, '\n'))
		}
		var b bytes.Buffer
		fmt.Fprintf(&b, "Advisor: %s %s\n\nRecommendation: %s\n\nEvidence:\n", a.Advisor, a.Target, a.Recommendation)
		for _, e := range a.Evidence {
			fmt.Fprintf(&b, "  - %s\n", e)
		}
		b.WriteString("Assumptions:\n")
		for _, x := range a.Assumptions {
			fmt.Fprintf(&b, "  - %s\n", x)
		}
		for _, row := range a.Table {
			fmt.Fprintf(&b, "  %s\n", strings.Join(row, " | "))
		}
		fmt.Fprintf(&b, "Monthly cost effect: %s\nConfidence: %s\nAdvisors never change configuration.\n", a.MonthlyEffect, a.Confidence)
		return out(b.Bytes())
	}
	return ExitUnavailable, Usagef("insights: unknown action %q", req.Action)
}

func advise(ctx context.Context, run insights.Runner, req InsightsRequest, cfg *config.Config, prices *insights.Prices) (insights.Advice, error) {
	pick := func(rows []map[string]any) map[string]any {
		for _, r := range rows {
			if req.Agent == "" || insights.Str(r, "agent") == req.Agent {
				return r
			}
		}
		return nil
	}
	switch req.Advisor {
	case "sizing":
		res, err := run.Run(ctx, "KQL-HOST-001")
		if err != nil {
			return insights.Advice{}, err
		}
		in := insights.SizingInput{Agent: req.Agent, VCPU: req.VCPU, MemoryGiB: req.MemoryGiB}
		if r := pick(res.Rows); r != nil {
			in.CPUP95, _ = insights.Num(r, "cpuP95")
			in.MemPeakMiB, _ = insights.Num(r, "memPeakMiB")
			in.HaveMetrics = true
		}
		return insights.Sizing(in, prices), nil
	case "sessions":
		res, err := run.Run(ctx, "KQL-SES-002")
		if err != nil {
			return insights.Advice{}, err
		}
		r := pick(res.Rows)
		if r == nil {
			return insights.Advice{}, fmt.Errorf("%w: no session gap telemetry for %q", ErrUnavailable, req.Agent)
		}
		p50, _ := insights.Num(r, "p50")
		p90, _ := insights.Num(r, "p90")
		return insights.Sessions(insights.SessionsInput{Agent: insights.Str(r, "agent"), TimeoutMinutes: req.IdleTimeout, P50: p50, P90: p90, VCPU: req.VCPU, MemoryGiB: req.MemoryGiB}, prices), nil
	case "multiplexing":
		res, err := run.Run(ctx, "KQL-SES-004")
		if err != nil {
			return insights.Advice{}, err
		}
		r := pick(res.Rows)
		if r == nil {
			return insights.Advice{}, fmt.Errorf("%w: no concurrency telemetry for %q", ErrUnavailable, req.Agent)
		}
		peak, _ := insights.Num(r, "peakConcurrentTurns")
		users, _ := insights.Num(r, "activeUsers")
		return insights.Multiplexing(insights.MultiplexingInput{Agent: insights.Str(r, "agent"), PeakConcurrentTurns: peak, ActiveUsers: users}), nil
	case "bff":
		in := insights.BFFInput{}
		if cfg != nil && cfg.Capacity != nil {
			in.ExpectedUsers, in.Channel = cfg.Capacity.ExpectedUsers, cfg.Capacity.Channel
		}
		return insights.BFF(in), nil
	}
	return insights.Advice{}, Usagef("advise needs sizing, sessions, multiplexing or bff")
}

func profileName(flag string, cfg *config.Config) string {
	switch {
	case flag != "":
		return "foundry-" + flag
	case cfg != nil && cfg.Profile != "":
		return cfg.Profile
	}
	return "foundry-" + "prod"
}

func pathIn(dir, p string) string {
	if p == "" {
		return ""
	}
	return filepath.Join(dir, p)
}

func wrapUnavailable(err error) error {
	if strings.Contains(err.Error(), "no recorded result") {
		return fmt.Errorf("%w: %w", ErrUnavailable, err)
	}
	return err
}

func (s Services) stderrOr() io.Writer {
	if s.Stderr != nil {
		return s.Stderr
	}
	return io.Discard
}

func textTable(res insights.Result) []byte {
	var b bytes.Buffer
	fmt.Fprintf(&b, "%s · %s · %d rows (aggregates; %d groups hidden by k-anonymity)\n", res.QueryID, res.TimeRange, len(res.Rows), res.SuppressedGroups)
	if len(res.Rows) == 0 {
		return b.Bytes()
	}
	var cols []string
	for k := range res.Rows[0] {
		cols = append(cols, k)
	}
	slices.Sort(cols)
	tw := tabwriter.NewWriter(&b, 0, 4, 2, ' ', 0)
	fmt.Fprintln(tw, strings.Join(cols, "\t"))
	for _, r := range res.Rows {
		var cells []string
		for _, c := range cols {
			cells = append(cells, fmt.Sprint(r[c]))
		}
		fmt.Fprintln(tw, strings.Join(cells, "\t"))
	}
	_ = tw.Flush()
	return b.Bytes()
}

func csvTable(rows []map[string]any) []byte {
	if len(rows) == 0 {
		return nil
	}
	var cols []string
	for k := range rows[0] {
		cols = append(cols, k)
	}
	slices.Sort(cols)
	var b bytes.Buffer
	b.WriteString(strings.Join(cols, ",") + "\n")
	for _, r := range rows {
		var cells []string
		for _, c := range cols {
			v := strings.ReplaceAll(fmt.Sprint(r[c]), `"`, `""`)
			if strings.ContainsAny(v, ",\"\n") || strings.HasPrefix(v, "=") || strings.HasPrefix(v, "+") || strings.HasPrefix(v, "-") || strings.HasPrefix(v, "@") {
				v = `"` + v + `"`
			}
			cells = append(cells, v)
		}
		b.WriteString(strings.Join(cells, ",") + "\n")
	}
	return b.Bytes()
}
