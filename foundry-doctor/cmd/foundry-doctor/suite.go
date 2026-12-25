package main

import (
	"context"
	"os"
	"strings"

	"github.com/spf13/cobra"

	"github.com/ruairispain/copilot-web/foundry-doctor/internal/app"
)

// Suite commands (Foundry Doctor Suite PRD 10.1, 10.3). Handlers parse flags
// and call internal/app only.

func lintCmd(ctx context.Context, svc app.Services, exit *int) *cobra.Command {
	var (
		req            app.LintRequest
		minSev, failOn string
		packs, rules   []string
	)
	cmd := &cobra.Command{
		Use:   "lint [path]",
		Short: "Check code, agents, prompts and pipelines (repository only, no network, no credentials)",
		Long: "Foundry Lint reads only your repository (data-access level L0). It never signs in and never\n" +
			"calls the network. Exit codes match doctor: 0 clean, 1 findings at or above --fail-on, 2 could\n" +
			"not run, 3 a skip hid a check with --strict, 4 internal error.",
		Example: "  foundry-doctor lint\n  foundry-doctor lint --changed --format sarif --out lint.sarif\n" +
			"  foundry-doctor lint --packs lint-preview --profile prod\n  foundry-doctor lint --rules FND-SEC-*,FND-APP-004",
		Args: cobra.MaximumNArgs(1),
		RunE: func(cmd *cobra.Command, args []string) error {
			if len(args) == 1 {
				req.Dir = args[0]
			}
			req.Packs, req.Rules = packs, rules
			var err error
			if req.MinSeverity, err = optSeverity("--min-severity", minSev); err != nil {
				return finish(exit, app.ExitCodeForError(err), err)
			}
			if req.FailOn, err = optSeverity("--fail-on", failOn); err != nil {
				return finish(exit, app.ExitCodeForError(err), err)
			}
			code, err := app.Lint(cmd.Context(), svc, req, cmd.OutOrStdout())
			return finish(exit, code, err)
		},
	}
	f := cmd.Flags()
	f.StringSliceVar(&packs, "packs", nil, "lint packs to run (default: rules.packs, else the default-on packs)")
	f.StringSliceVar(&rules, "rules", nil, "rule IDs, globs (FND-SEC-*) or groups")
	f.StringVar(&req.Profile, "profile", "", "dev, test or prod")
	f.BoolVar(&req.Changed, "changed", false, "only files changed against --base (repository-level checks still run)")
	f.StringVar(&req.Base, "base", "", "git ref for --changed (default: merge base with origin/HEAD)")
	f.StringVar(&req.Format, "format", "console", "console, json, markdown or sarif")
	f.StringVar(&req.Out, "out", "", "write the report to this file")
	f.StringVar(&failOn, "fail-on", "", "lowest severity that fails the run (default error)")
	f.StringVar(&minSev, "min-severity", "", "lowest severity to report (default info)")
	f.StringVar(&req.Baseline, "baseline", "", "baseline file")
	f.StringVar(&req.Suppress, "suppressions", "", "suppressions file")
	f.BoolVar(&req.Strict, "strict", false, "exit 3 when a skip hid a check")
	return cmd
}

func fixCmd(ctx context.Context, svc app.Services, exit *int) *cobra.Command {
	var (
		req          app.FixRequest
		rules, packs []string
	)
	cmd := &cobra.Command{
		Use:     "fix",
		Short:   "Write a patch for mechanical Lint fixes (edits files only with --apply; never changes Azure)",
		Example: "  foundry-doctor fix --out fix.patch\n  foundry-doctor fix --rules FND-HOST-010 --apply",
		Args:    cobra.NoArgs,
		RunE: func(cmd *cobra.Command, _ []string) error {
			req.Rules, req.Packs = rules, packs
			req.Stdin = cmd.InOrStdin()
			code, err := app.Fix(cmd.Context(), svc, req, cmd.OutOrStdout())
			return finish(exit, code, err)
		},
	}
	f := cmd.Flags()
	f.StringSliceVar(&rules, "rules", nil, "rule IDs, globs or groups to fix")
	f.StringSliceVar(&packs, "packs", nil, "lint packs to run")
	f.StringVar(&req.Dir, "dir", ".", "repository directory")
	f.StringVar(&req.Profile, "profile", "", "dev, test or prod")
	f.StringVar(&req.Out, "out", "", "write the patch to this file (default stdout)")
	f.BoolVar(&req.Apply, "apply", false, "apply the patch to local files after showing it")
	f.BoolVar(&req.Yes, "yes", false, "with --apply: do not prompt (refused when CI=true unless --allow-ci-apply)")
	f.BoolVar(&req.AllowCIApply, "allow-ci-apply", false, "allow --apply --yes in CI")
	f.BoolVar(&req.Force, "force", false, "edit files that have uncommitted changes")
	f.StringSliceVar(&req.Classes, "classes", nil, "fix classes to apply: safe, suggested (default both)")
	return cmd
}

func packsCmd(ctx context.Context, svc app.Services, exit *int) *cobra.Command {
	var dir, format string
	cmd := &cobra.Command{
		Use:     "packs list | show <pack> | enable <pack> | disable <pack>",
		Short:   "List, inspect, enable or disable rule packs",
		Example: "  foundry-doctor packs list\n  foundry-doctor packs show lint-agents\n  foundry-doctor packs enable lint-agents",
		Args:    cobra.RangeArgs(1, 2),
		RunE: func(cmd *cobra.Command, args []string) error {
			req := app.PacksRequest{Dir: dir, Action: args[0], Format: format}
			if len(args) == 2 {
				req.Pack = args[1]
			} else if req.Action != "list" {
				err := app.Usagef("packs %s needs a pack name", req.Action)
				return finish(exit, app.ExitUnavailable, err)
			}
			code, err := app.Packs(cmd.Context(), svc, req, cmd.OutOrStdout())
			return finish(exit, code, err)
		},
	}
	cmd.Flags().StringVar(&dir, "dir", ".", "repository directory")
	cmd.Flags().StringVar(&format, "format", "console", "list format: console or json")
	return cmd
}

func initCmd(ctx context.Context, svc app.Services, exit *int) *cobra.Command {
	var req app.InitRequest
	cmd := &cobra.Command{
		Use:     "init",
		Short:   "Detect the project shape, propose packs and write .foundry-doctor/config.yaml",
		Example: "  foundry-doctor init\n  foundry-doctor init --non-interactive --products lint,doctor --workflow",
		Args:    cobra.NoArgs,
		RunE: func(cmd *cobra.Command, _ []string) error {
			req.Stdin = cmd.InOrStdin()
			if fi, err := os.Stdin.Stat(); err == nil && fi.Mode()&os.ModeCharDevice != 0 {
				req.Interactive = true
			}
			code, err := app.Init(cmd.Context(), svc, req, cmd.OutOrStdout())
			return finish(exit, code, err)
		},
	}
	f := cmd.Flags()
	f.StringVar(&req.Dir, "dir", ".", "repository directory")
	f.BoolVar(&req.NonInteractive, "non-interactive", false, "do not prompt")
	f.StringSliceVar(&req.Products, "products", nil, "products: lint, doctor, insights, retrieval-lab (default lint,doctor)")
	f.StringSliceVar(&req.Packs, "packs", nil, "packs to enable instead of the detected ones")
	f.StringVar(&req.Profile, "profile", "test", "profile to write: dev, test or prod")
	f.BoolVar(&req.Workflow, "workflow", false, "also write .github/workflows/foundry-doctor.yml")
	f.BoolVar(&req.PreCommit, "pre-commit", false, "also write .githooks/pre-commit")
	f.BoolVar(&req.Force, "force", false, "replace existing files")
	return cmd
}

func rulesCmd(ctx context.Context, svc app.Services, exit *int) *cobra.Command {
	var req app.RulesRequest
	cmd := &cobra.Command{
		Use:     "rules list | show <rule-id>",
		Short:   "Print the rule catalogue",
		Example: "  foundry-doctor rules list --product lint\n  foundry-doctor rules list --pack foundry-iq --format json\n  foundry-doctor rules show FND-ISO-002",
		Args:    cobra.RangeArgs(1, 2),
		RunE: func(cmd *cobra.Command, args []string) error {
			req.Action = args[0]
			switch {
			case req.Action == "show" && len(args) == 2:
				req.ID = strings.ToUpper(args[1])
			case req.Action == "list" && len(args) == 1:
			default:
				err := app.Usagef("usage: rules list | rules show <rule-id>")
				return finish(exit, app.ExitUnavailable, err)
			}
			code, err := app.Rules(cmd.Context(), svc, req, cmd.OutOrStdout())
			return finish(exit, code, err)
		},
	}
	f := cmd.Flags()
	f.StringVar(&req.Product, "product", "", "doctor, lint, insights or retrieval-lab")
	f.StringVar(&req.Pack, "pack", "", "pack ID")
	f.StringVar(&req.Group, "group", "", "rule group, for example SEC")
	f.StringVar(&req.Format, "format", "table", "table, json or markdown")
	return cmd
}
