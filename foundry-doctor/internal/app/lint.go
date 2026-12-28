package app

import (
	"bufio"
	"bytes"
	"context"
	"errors"
	"fmt"
	"io"
	"io/fs"
	"os"
	"os/exec"
	"path/filepath"
	"slices"
	"strings"
	"time"

	"github.com/ruairispain/copilot-web/foundry-doctor/internal/catalog"
	"github.com/ruairispain/copilot-web/foundry-doctor/internal/config"
	"github.com/ruairispain/copilot-web/foundry-doctor/internal/findings"
	"github.com/ruairispain/copilot-web/foundry-doctor/internal/fix"
	"github.com/ruairispain/copilot-web/foundry-doctor/internal/lint"
	"github.com/ruairispain/copilot-web/foundry-doctor/internal/source"
	"github.com/ruairispain/copilot-web/foundry-doctor/pkg/sdk"
	ruledata "github.com/ruairispain/copilot-web/foundry-doctor/rules"
)

// SuiteCatalog returns the rule catalogue and the pack definitions.
type SuiteCatalog interface {
	Suite(ctx context.Context) ([]catalog.Rule, []catalog.PackDef, error)
}

type embeddedSuite struct{}

func (embeddedSuite) Suite(ctx context.Context) ([]catalog.Rule, []catalog.PackDef, error) {
	rs, err := catalog.Load(ctx, ruledata.FS, ruledata.Root)
	if err != nil {
		return nil, nil, err
	}
	defs, err := catalog.LoadPackDefs(ruledata.FS, ruledata.PackDefinitions)
	return rs, defs, err
}

func (s Services) suite(ctx context.Context) ([]catalog.Rule, []catalog.PackDef, error) {
	sc := s.Suite
	if sc == nil {
		sc = embeddedSuite{}
	}
	rs, defs, err := sc.Suite(ctx)
	if err != nil {
		return nil, nil, fmt.Errorf("load rule catalogue: %w", err)
	}
	return rs, defs, nil
}

// LintRequest mirrors the lint flags (Suite PRD 10.3).
type LintRequest struct {
	Dir         string
	Packs       []string
	Rules       []string
	Profile     string
	Changed     bool
	Base        string
	Format      string
	Out         string
	FailOn      sdk.Severity
	MinSeverity sdk.Severity
	Baseline    string
	Suppress    string
	Strict      bool
	// Now is injected for tests; zero means the current time.
	Now time.Time
}

// repoConfig reads .foundry-doctor/config.yaml under dir; nil when absent.
func repoConfig(dir string) (*config.Config, error) {
	b, err := os.ReadFile(filepath.Join(dir, RepoConfigPath))
	if errors.Is(err, fs.ErrNotExist) {
		return nil, nil
	}
	if err != nil {
		return nil, fmt.Errorf("read %s: %w", RepoConfigPath, err)
	}
	c, err := config.Load(b)
	if err != nil {
		return nil, configError(RepoConfigPath, err)
	}
	return c, nil
}

func (r *LintRequest) defaults() error {
	if r.Dir == "" {
		r.Dir = "."
	}
	if r.Format == "" {
		r.Format = "console"
	}
	if !slices.Contains(Formats, r.Format) {
		return Usagef("invalid --format %q (want %v)", r.Format, Formats)
	}
	if r.Profile != "" && !slices.Contains([]string{"dev", "test", "prod"}, r.Profile) {
		return Usagef("invalid --profile %q (want dev, test or prod)", r.Profile)
	}
	if r.MinSeverity == "" {
		r.MinSeverity = sdk.SeverityInfo
	}
	if r.FailOn == "" {
		r.FailOn = sdk.SeverityError
	}
	if r.FailOn.Rank() < r.MinSeverity.Rank() {
		return Usagef("--fail-on %s is below --min-severity %s", r.FailOn, r.MinSeverity)
	}
	if r.Base != "" && !r.Changed {
		return Usagef("--base needs --changed")
	}
	return nil
}

// lintRun is the shared part of lint and fix.
func lintRun(ctx context.Context, svc Services, req *LintRequest) (*lint.Report, Settings, []catalog.Rule, error) {
	if err := req.defaults(); err != nil {
		return nil, Settings{}, nil, err
	}
	set, err := svc.Config.Resolve(ctx, ConfigRequest{Dir: req.Dir, Profile: req.Profile, Baseline: req.Baseline, Suppress: req.Suppress})
	if err != nil {
		return nil, Settings{}, nil, fmt.Errorf("resolve config: %w", err)
	}
	cfg, err := repoConfig(req.Dir)
	if err != nil {
		return nil, Settings{}, nil, err
	}
	rs, defs, err := svc.suite(ctx)
	if err != nil {
		return nil, Settings{}, nil, err
	}
	opt := lint.Options{Profile: set.Profile, Packs: set.Packs, Selectors: req.Rules, Exclude: set.Exclude,
		Now: req.Now, InlineSuppressions: true}
	if len(req.Packs) > 0 {
		opt.Packs = req.Packs
	}
	if opt.Now.IsZero() {
		opt.Now = svc.now()
	}
	if cfg != nil && cfg.Lint != nil {
		l := cfg.Lint
		opt.Paths, opt.ExcludePaths, opt.MaxFileBytes, opt.Prompts, opt.Datasets = l.Paths, l.Exclude, l.MaxFileBytes, l.Prompts, l.Datasets
		if l.InlineSuppressions != nil {
			opt.InlineSuppressions = *l.InlineSuppressions
		}
	}
	// Exclusions of categories are Doctor selectors; Lint takes rule IDs and globs.
	opt.Exclude = slices.DeleteFunc(slices.Clone(opt.Exclude), func(s string) bool { return s == "must-have" || s == "nice-to-have" })
	if req.Changed {
		files, err := source.Changed(ctx, req.Dir, req.Base)
		if err != nil {
			return nil, Settings{}, nil, fmt.Errorf("%w: --changed: %w", ErrUnavailable, err)
		}
		if files == nil {
			files = []string{}
		}
		opt.Only = files
	}
	rep, err := lint.Run(ctx, os.DirFS(req.Dir), rs, defs, opt)
	if err != nil {
		var up *catalog.UnknownPackError
		if errors.As(err, &up) {
			return nil, Settings{}, nil, Usagef("%s", err)
		}
		return nil, Settings{}, nil, err
	}
	return rep, set, rs, nil
}

// Lint runs Foundry Lint and renders the report. Exit codes are those of doctor.
func Lint(ctx context.Context, svc Services, req LintRequest, stdout io.Writer) (int, error) {
	start := time.Now()
	rep, set, _, err := lintRun(ctx, svc, &req)
	if err != nil {
		return ExitCodeForError(err), err
	}
	fs, err := applyFileFilters(ctx, svc, set, rep.Findings)
	if err != nil {
		return ExitCodeForError(err), err
	}
	shown := make([]sdk.Finding, 0, len(fs))
	hidden := 0
	for _, f := range fs {
		f = findings.RedactFinding(f)
		if f.Severity.Rank() >= req.MinSeverity.Rank() {
			shown = append(shown, f)
		} else {
			hidden++
		}
	}
	findings.Sort(shown)
	code := ExitCode(Outcome{Findings: shown, Skips: rep.Skipped, FailOn: req.FailOn, Strict: req.Strict})
	header := fmt.Sprintf("Foundry Doctor %s · lint · profile %s · %d files · %d packs · %d rules · %.1fs",
		ToolVersion, strings.TrimPrefix(set.Profile, "foundry-"), rep.FileCount, len(rep.Packs), rep.RuleCount, time.Since(start).Seconds())
	notes := []string{header}
	if len(rep.FileSkips) > 0 {
		notes = append(notes, fmt.Sprintf("%d files not scanned (size limit or binary): %s", len(rep.FileSkips), strings.Join(first(rep.FileSkips, 5), "; ")))
	}
	notes = append(notes, rep.Notes...)
	var buf bytes.Buffer
	r := Report{Profile: set.Profile, Findings: shown, Skipped: rep.Skipped, ExitCode: code, Notes: notes, Hidden: hidden}
	if err := svc.Reporter.Render(&buf, req.Format, r); err != nil {
		return ExitCodeForError(err), fmt.Errorf("render %s report: %w", req.Format, err)
	}
	if err := svc.emit(req.Out, buf.Bytes(), stdout); err != nil {
		return ExitInternal, err
	}
	return code, nil
}

// applyFileFilters applies the configured baseline and suppressions file. Lint
// and Fix share it, so fix never edits a finding that lint hides.
func applyFileFilters(ctx context.Context, svc Services, set Settings, fs []sdk.Finding) ([]sdk.Finding, error) {
	var err error
	if set.Baseline != "" && svc.Baseline != nil {
		if fs, err = svc.Baseline.Apply(ctx, set.Baseline, fs, svc.now()); err != nil {
			return nil, fmt.Errorf("apply baseline: %w", err)
		}
	}
	if set.Suppressions != "" && svc.Suppress != nil {
		if fs, err = svc.Suppress.Apply(ctx, set.Suppressions, fs, svc.now()); err != nil {
			return nil, fmt.Errorf("apply suppressions: %w", err)
		}
	}
	return fs, nil
}

// inCI reports whether a CI system is running the command. GitHub Actions and
// most systems set CI=true; Azure Pipelines sets TF_BUILD.
func inCI(getenv func(string) string) bool {
	return strings.EqualFold(getenv("CI"), "true") || strings.EqualFold(getenv("TF_BUILD"), "true") ||
		strings.EqualFold(getenv("GITHUB_ACTIONS"), "true") || getenv("BUILD_BUILDID") != ""
}

func first(s []string, n int) []string {
	if len(s) <= n {
		return s
	}
	return append(slices.Clone(s[:n]), fmt.Sprintf("and %d more", len(s)-n))
}

// FixRequest mirrors the fix flags (Suite PRD 7.4).
type FixRequest struct {
	LintRequest
	Apply        bool
	Yes          bool
	AllowCIApply bool
	Force        bool
	// Classes limits fix classes (default safe and suggested).
	Classes []string
	// Getenv and Stdin are injected for tests.
	Getenv func(string) string
	Stdin  io.Reader
}

// Fix writes a patch (default) or applies it to local files with --apply.
// It never changes Azure.
func Fix(ctx context.Context, svc Services, req FixRequest, stdout io.Writer) (int, error) {
	getenv := req.Getenv
	if getenv == nil {
		getenv = os.Getenv
	}
	if req.Yes && !req.Apply {
		return ExitUnavailable, Usagef("--yes needs --apply")
	}
	if req.Apply && req.Yes && inCI(getenv) && !req.AllowCIApply {
		return ExitUnavailable, Usagef("fix --apply --yes is refused in CI (CI, TF_BUILD, GITHUB_ACTIONS or BUILD_BUILDID is set); add --allow-ci-apply to allow it")
	}
	req.Format = "console"
	rep, set, rs, err := lintRun(ctx, svc, &req.LintRequest)
	if err != nil {
		return ExitCodeForError(err), err
	}
	fs, err := applyFileFilters(ctx, svc, set, rep.Findings)
	if err != nil {
		return ExitCodeForError(err), err
	}
	plan, err := fix.Build(os.DirFS(req.Dir), fs, rs, req.Classes)
	if err != nil {
		return ExitCodeForError(err), err
	}
	diff := plan.Diff()
	if !req.Apply {
		if req.Out != "" {
			if err := svc.emit(req.Out, diff, stdout); err != nil {
				return ExitInternal, err
			}
			_, err = fmt.Fprintf(stdout, "Wrote %s with %d file edits. Review it, then run: git apply %s\n", req.Out, len(plan.Edits), req.Out)
			return ExitOK, err
		}
		if len(plan.Edits) == 0 {
			_, err = fmt.Fprintln(stdout, "No mechanical fixes for the current findings.")
			return ExitOK, err
		}
		_, err = stdout.Write(diff)
		return ExitOK, err
	}
	if len(plan.Edits) == 0 {
		_, err = fmt.Fprintln(stdout, "No mechanical fixes for the current findings.")
		return ExitOK, err
	}
	if !req.Force {
		var paths []string
		for _, e := range plan.Edits {
			paths = append(paths, e.Path)
		}
		dirty, err := dirtyFiles(ctx, req.Dir, paths)
		if err != nil {
			return ExitUnavailable, Usagef("cannot check for uncommitted changes (%v); run inside a git repository, or pass --force", err)
		}
		if len(dirty) > 0 {
			return ExitUnavailable, Usagef("refusing to edit files with uncommitted changes (%s); commit or stash them, or pass --force", strings.Join(dirty, ", "))
		}
	}
	if _, err := stdout.Write(diff); err != nil {
		return ExitInternal, err
	}
	if !req.Yes {
		in := req.Stdin
		if in == nil {
			in = os.Stdin
		}
		fmt.Fprintf(stdout, "Apply these %d edits? [y/N] ", len(plan.Edits))
		line, _ := bufio.NewReader(in).ReadString('\n')
		if a := strings.ToLower(strings.TrimSpace(line)); a != "y" && a != "yes" {
			_, err := fmt.Fprintln(stdout, "Not applied.")
			return ExitOK, err
		}
	}
	root, err := os.OpenRoot(req.Dir)
	if err != nil {
		return ExitUnavailable, fmt.Errorf("%w: %w", ErrUnavailable, err)
	}
	defer root.Close()
	for _, e := range plan.Edits {
		info, err := root.Stat(e.Path)
		if err != nil {
			return ExitInternal, err
		}
		if err := root.WriteFile(e.Path, e.After, info.Mode().Perm()); err != nil {
			return ExitInternal, fmt.Errorf("write %s: %w", e.Path, err)
		}
	}
	_, err = fmt.Fprintf(stdout, "Applied %d file edits. Review with git diff.\n", len(plan.Edits))
	return ExitOK, err
}

func dirtyFiles(ctx context.Context, dir string, paths []string) ([]string, error) {
	args := append([]string{"-C", dir, "status", "--porcelain", "--"}, paths...)
	out, err := exec.CommandContext(ctx, "git", args...).Output()
	if err != nil {
		return nil, err
	}
	var dirty []string
	for _, l := range strings.Split(string(out), "\n") {
		if len(l) > 3 {
			dirty = append(dirty, strings.TrimSpace(l[3:]))
		}
	}
	return dirty, nil
}
