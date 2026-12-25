package main

import (
	"context"

	"github.com/spf13/cobra"

	"github.com/ruairispain/copilot-web/foundry-doctor/internal/app"
)

func insightsCmd(ctx context.Context, svc app.Services, exit *int) *cobra.Command {
	root := &cobra.Command{
		Use:   "insights",
		Short: "Cost, latency and usage from telemetry (aggregates only; deploys nothing)",
		Long: "Foundry Insights reads aggregated Log Analytics results (data-access level L3). Users are\n" +
			"hashed with a per-run key derived from insights.userHash.saltEnv; groups below\n" +
			"insights.kAnonymity distinct users are hidden. Pass --recorded <dir> to replay recorded results.",
	}
	add := func(use, short string, args cobra.PositionalArgs, setup func(*cobra.Command, *app.InsightsRequest, *string)) {
		var req app.InsightsRequest
		var failOn string
		c := &cobra.Command{Use: use, Short: short, Args: args}
		c.RunE = func(cmd *cobra.Command, a []string) error {
			if len(a) > 0 {
				switch req.Action {
				case "query":
					req.QueryID = a[0]
				case "advise":
					req.Advisor = a[0]
				}
			}
			var err error
			if req.FailOn, err = optSeverity("--fail-on", failOn); err != nil {
				return finish(exit, app.ExitCodeForError(err), err)
			}
			code, err := app.Insights(cmd.Context(), svc, req, cmd.OutOrStdout())
			return finish(exit, code, err)
		}
		f := c.Flags()
		f.StringVar(&req.Dir, "dir", ".", "repository directory (for .foundry-doctor/config.yaml)")
		f.StringVar(&req.Recorded, "recorded", "", "replay recorded results from this directory instead of querying")
		f.StringVar(&req.Out, "out", "", "write output to this path")
		setup(c, &req, &failOn)
		root.AddCommand(c)
	}
	add("probe", "Report which mapped telemetry attributes appear in recent spans", cobra.NoArgs, func(c *cobra.Command, r *app.InsightsRequest, _ *string) {
		r.Action = "probe"
	})
	add("query <KQL-ID>", "Run one catalogue query", cobra.MaximumNArgs(1), func(c *cobra.Command, r *app.InsightsRequest, _ *string) {
		r.Action = "query"
		c.Flags().BoolVar(&r.List, "list", false, "list the catalogue")
		c.Flags().StringVar(&r.Format, "format", "table", "table, json or csv")
	})
	add("check", "Turn telemetry rules (TRC, HOST, IQ-020, FIT-007, ORP) into findings", cobra.NoArgs, func(c *cobra.Command, r *app.InsightsRequest, failOn *string) {
		r.Action = "check"
		f := c.Flags()
		f.StringSliceVar(&r.Packs, "packs", nil, "insights packs (default all insights packs)")
		f.StringVar(&r.Profile, "profile", "", "dev, test or prod")
		f.StringVar(&r.Format, "format", "console", "console, json, markdown or sarif")
		f.StringVar(failOn, "fail-on", "", "lowest severity that fails the run (default error)")
		f.BoolVar(&r.Strict, "strict", false, "exit 3 when a skip hid a check")
		f.Float64Var(&r.IdleTimeout, "idle-timeout", 0, "configured hosted-agent idle timeout in minutes (HOST-001/002)")
		f.Float64Var(&r.VCPU, "vcpu", 0, "allocated vCPU per session (COST-005)")
		f.Float64Var(&r.MemoryGiB, "memory-gib", 0, "allocated memory per session in GiB (HOST-004, COST-005)")
	})
	add("render", "Write dashboards (workbook, grafana or kql) as files; never deploys", cobra.NoArgs, func(c *cobra.Command, r *app.InsightsRequest, _ *string) {
		r.Action = "render"
		c.Flags().StringVar(&r.Target, "target", "workbook", "workbook, grafana or kql")
	})
	add("report", "Write a one-page report for an audience", cobra.NoArgs, func(c *cobra.Command, r *app.InsightsRequest, _ *string) {
		r.Action = "report"
		c.Flags().StringVar(&r.Audience, "audience", "manager", "manager, finops, sre or developer")
		c.Flags().StringVar(&r.Format, "format", "html", "html or markdown")
	})
	add("advise <sizing|sessions|multiplexing|bff>", "Recommend sizing, idle timeout, session pooling or a BFF", cobra.ExactArgs(1), func(c *cobra.Command, r *app.InsightsRequest, _ *string) {
		r.Action = "advise"
		f := c.Flags()
		f.StringVar(&r.Agent, "agent", "", "agent name")
		f.StringVar(&r.Format, "format", "console", "console or json")
		f.Float64Var(&r.IdleTimeout, "idle-timeout", 0, "current idle timeout in minutes (sessions)")
		f.Float64Var(&r.VCPU, "vcpu", 0, "allocated vCPU (sizing, sessions)")
		f.Float64Var(&r.MemoryGiB, "memory-gib", 0, "allocated memory in GiB (sizing, sessions)")
	})
	return root
}
