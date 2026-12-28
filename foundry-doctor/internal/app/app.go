// Package app composes the Foundry Doctor pipeline (PRD section 5):
//
//	discovery -> config -> azure.yaml -> optional Bicep/ARM -> rules ->
//	baseline/suppress -> report -> exit code
//
// Every stage is an interface defined here, at the consumer, so the CLI and
// the tests can inject fakes and no stage needs Azure credentials. The
// production wiring lives in wire.go.
package app

import (
	"bytes"
	"context"
	"errors"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"time"

	"github.com/ruairispain/copilot-web/foundry-doctor/internal/azureyaml"
	"github.com/ruairispain/copilot-web/foundry-doctor/internal/baseline"
	"github.com/ruairispain/copilot-web/foundry-doctor/internal/cost"
	costreport "github.com/ruairispain/copilot-web/foundry-doctor/internal/cost/report"
	"github.com/ruairispain/copilot-web/foundry-doctor/internal/findings"
	"github.com/ruairispain/copilot-web/foundry-doctor/internal/report"
	"github.com/ruairispain/copilot-web/foundry-doctor/internal/rules"
	"github.com/ruairispain/copilot-web/foundry-doctor/pkg/sdk"
)

// Exit codes (PRD section 7). They alias internal/report so there is one
// definition and one classifier (report.ClassifyExit).
const (
	ExitOK          = report.ExitOK            // no unsuppressed finding at or above --fail-on
	ExitFindings    = report.ExitFindings      // findings meet or exceed the threshold
	ExitUnavailable = report.ExitCannotRun     // the requested validation could not run
	ExitStrictSkip  = report.ExitStrictSkipped // a check was skipped and --strict was given
	ExitInternal    = report.ExitInternal      // internal error or adapter protocol failure
)

// ErrUnavailable marks an input, dependency, authentication or permission
// that is required but unavailable. It maps to exit code 2.
var ErrUnavailable = errors.New("required input unavailable")

// UsageError marks invalid flags or configuration. It maps to exit code 2.
type UsageError struct{ Msg string }

func (e *UsageError) Error() string { return e.Msg }

// Usagef builds a UsageError.
func Usagef(format string, args ...any) error {
	return &UsageError{Msg: fmt.Sprintf(format, args...)}
}

// ExitCodeForError maps a pipeline error to an exit code. Unavailable inputs
// and usage/config errors are 2; everything else is an internal error (4).
func ExitCodeForError(err error) int {
	if err == nil {
		return ExitOK
	}
	var ue *UsageError
	if errors.Is(err, ErrUnavailable) || errors.As(err, &ue) {
		return ExitUnavailable
	}
	return ExitInternal
}

// Outcome is the input to exit-code selection.
type Outcome struct {
	// Findings are the post-baseline, post-suppression findings.
	Findings []sdk.Finding
	// Skips are every check that did not run.
	Skips []sdk.Skip
	// FailOn is the failure threshold.
	FailOn sdk.Severity
	// Strict turns a skip that hid a check into exit 3. By-design skips do not
	// (rules.ClassifySkip, ADR-010 decision 9).
	Strict bool
}

// ExitCode applies PRD section 7 by calling report.ClassifyExit, the single
// classifier. Precedence: 4, 2, 3, 1, 0 (ADR-010 decision 2 as amended).
// Internal errors (4) are decided by ExitCodeForError before an Outcome
// exists. This function only maps the app Outcome: --strict counts only a skip
// that hid a check (rules.AnyHiddenCheck); every skip is still reported.
func ExitCode(o Outcome) int {
	return report.ClassifyExit(report.Outcome{
		Findings: o.Findings, FailOn: o.FailOn, Skipped: o.Skips,
		Strict: o.Strict && rules.AnyHiddenCheck(o.Skips),
	})
}

// Inputs are the effective project input locations from configuration.
type Inputs struct {
	AzureYAML   string // path relative to the project directory
	InfraPath   string // path relative to the project directory
	Environment string // azd environment name, may be empty
}

// Source is the discovered project input (read by ProjectLoader).
type Source struct {
	AzureYAML   []byte // contents of azure.yaml
	AzureYAMLAt string // repo-relative, slash-separated path of azure.yaml
	InfraPath   string // repo-relative infra directory, may be empty
	Environment string // azd environment name, may be empty
	// DefaultEnvironment is defaultEnvironment from .azure/config.json, if any.
	DefaultEnvironment string
	Warnings           []string
	// Dir is the project directory the paths above are relative to.
	Dir string
	// Environments lists the azd environments found under .azure.
	Environments []string
}

// ProjectLoader discovers azure.yaml and the infra path under dir. A missing
// azure.yaml must wrap ErrUnavailable.
type ProjectLoader interface {
	Load(ctx context.Context, dir string, in Inputs) (Source, error)
}

// ConfigRequest carries the flag layer of the config precedence chain.
type ConfigRequest struct {
	Dir         string // project directory holding the repo config
	Profile     string // flag value, empty when unset
	Environment string // environment to resolve policy for
	Rules       []string
	Baseline    string
	Suppress    string
	// AzdVersion is the --azd-version flag value, empty when unset.
	AzdVersion string
}

// Settings is the effective, merged configuration.
type Settings struct {
	Profile     string // curated profile name, for example foundry-prod
	Environment string
	Inputs      Inputs
	// Exclude holds selectors removed from Rules.
	Exclude []string
	// Policy is the effective policy flattened to dotted keys (ADR-007).
	Policy map[string]any
	// BicepRequired is true when validation.bicep is "required" for the
	// profile: a missing Bicep CLI or a compile failure then exits 2.
	BicepRequired bool
	Rules         []string // selectors after merging flags over config
	// Packs are the configured rule packs; empty means the default-enabled
	// packs of each product (Suite PRD 6.1).
	Packs        []string
	Baseline     string
	Suppressions string
	AzdVersion   string
}

// ConfigResolver resolves flags > environment > repo config > profile.
// Invalid or unknown keys must return a *UsageError.
type ConfigResolver interface {
	Resolve(ctx context.Context, req ConfigRequest) (Settings, error)
}

// ErrBicepFailed marks an ARM model that could not be produced although the
// project has Bicep or ARM input: the Bicep CLI is missing or unsupported, the
// compile failed, or the compiled template could not be read. It always
// accompanies ErrARMUnavailable. When validation.bicep is required it maps to
// exit 2; otherwise it is a warning.
var ErrBicepFailed = errors.New("bicep validation failed")

// ErrNoInfrastructure marks a project with no Bicep or ARM entry on disk
// (synthetic infrastructure, ADR-004). It accompanies ErrARMUnavailable. It is
// not a failure: ARM-only rules are skipped with synthetic-infrastructure.
var ErrNoInfrastructure = errors.New("no on-disk infrastructure")

// ErrARMUnavailable marks an ARM model that could not be produced (Bicep CLI
// missing or unsupported, compile errors, no entry file). The pipeline warns on
// stderr and continues with no model, so ARM-dependent rules are skipped as
// input-unavailable and never reported as passed.
var ErrARMUnavailable = errors.New("bicep/ARM model unavailable")

// ARMLoader optionally compiles Bicep to an ARM model. It is nil when the
// Bicep stage is not wired; a nil model means rules skip ARM-dependent checks.
// Implementations return an error wrapping ErrARMUnavailable (never a typed
// nil model) when the stage cannot run.
type ARMLoader interface {
	Load(ctx context.Context, src Source) (sdk.ARMModel, error)
}

// RunInput is the rule engine input.
type RunInput struct {
	Profile     string
	Environment string
	AzdVersion  string
	Selectors   []string
	Exclude     []string
	// Packs are the configured rule packs (Settings.Packs).
	Packs []string
	Local bool
	// Synthetic is true when the project has no on-disk infrastructure.
	Synthetic bool
	// Source is the discovered project, for providers that need the layout
	// and azd environments.
	Source    Source
	AzureYAML sdk.AzureYAMLView
	ARM       sdk.ARMModel
	Policy    sdk.Policy
	// IQMetadataProbe opts in to the Phase 8 Foundry IQ / AI Search
	// data-plane metadata reads (ADR-028). It has no effect with Local.
	IQMetadataProbe bool
}

// RunOutput is the rule engine output. Skips are never converted to passes.
type RunOutput struct {
	Findings []sdk.Finding
	Skipped  []sdk.Skip
	// Evaluated lists the rule IDs that ran. Optional; the preflight
	// readiness summary falls back to every FND-DEP rule when it is empty.
	Evaluated []string
	// Notes are run-level statements for the report header, for example
	// "versions not detected: azd".
	Notes []string
	// Diagnostics are engine-level problems (fingerprint collisions).
	Diagnostics []string
}

// Engine runs the selected rules.
type Engine interface {
	Run(ctx context.Context, in RunInput) (RunOutput, error)
}

// FindingFilter applies baseline or suppressions to findings. Matching
// findings are marked (Baselined / Suppressed) and expired suppressions add
// an error finding.
type FindingFilter interface {
	Apply(ctx context.Context, path string, in []sdk.Finding, now time.Time) ([]sdk.Finding, error)
}

// Report is the data handed to a Reporter.
type Report struct {
	Profile     string
	Environment string
	Policy      map[string]any
	Findings    []sdk.Finding
	Skipped     []sdk.Skip
	ExitCode    int
	// Notes are printed in the console and Markdown report header.
	Notes []string
	// Hidden counts findings removed by --min-severity (ADR-010 decision 1).
	Hidden int
	// Readiness is set by the preflight command only.
	Readiness *report.Readiness
}

// Reporter renders a report in console, json, markdown or sarif.
type Reporter interface {
	Render(w io.Writer, format string, r Report) error
}

// CostEngine produces advisory fixed-capacity cost reports.
type CostEngine interface {
	Estimate(ctx context.Context, in CostInput) (costreport.Document, error)
}

// Explainer renders documentation for one rule.
type Explainer interface {
	Explain(ctx context.Context, ruleID, format string, w io.Writer) error
}

// Services bundles the injected pipeline stages.
type Services struct {
	Project   ProjectLoader
	Config    ConfigResolver
	ARM       ARMLoader // optional
	Engine    Engine
	Baseline  FindingFilter
	Suppress  FindingFilter
	Reporter  Reporter
	Explainer Explainer
	Narrator  Narrator
	Preflight PreflightEngine // optional; preflight reports unavailable when nil
	Runtime   RuntimeEngine   // optional; runtime reports unavailable when nil
	Cost      CostEngine      // optional; nil when cost estimation is unavailable
	// Suite gives Lint, packs, init and rules commands the catalogue and pack
	// definitions. Nil means the embedded catalogue.
	Suite       SuiteCatalog
	Now         func() time.Time
	Stderr      io.Writer
	WriteOutput func(path string, data []byte) error // defaults to os.WriteFile
}

// Formats lists the supported report formats.
var Formats = []string{"console", "json", "markdown", "sarif"}

// DoctorRequest mirrors the doctor flags (PRD section 4).
type DoctorRequest struct {
	Dir         string
	Profile     string
	Local       bool
	Rules       []string
	MinSeverity sdk.Severity
	FailOn      sdk.Severity
	Baseline    string
	Suppress    string
	Strict      bool
	Format      string
	Out         string
	// AzdVersion supplies the azd version when azd is not on PATH.
	AzdVersion string
	// WriteBaseline, when set, writes a baseline of the current findings to
	// this path (relative to Dir) instead of rendering a report (ADR-010
	// amendment 4). It cannot be combined with Baseline.
	WriteBaseline string
	// Force allows WriteBaseline to replace an existing file.
	Force bool
	// IQMetadata opts in to the Foundry IQ data-plane metadata probe
	// (doctor --iq-metadata, ADR-028).
	IQMetadata bool
}

// CostInput is the advisory estimator input.
type CostInput struct {
	Dir           string
	Profile       string
	Environment   string
	Compare       []string
	Currency      string
	HoursPerMonth float64
	Offline       bool
	PriceCache    string
	loaded        []cost.Environment
}

// Validate checks flag values and applies defaults.
func (r *DoctorRequest) Validate() error {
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
	if !r.MinSeverity.Valid() {
		return Usagef("invalid --min-severity %q", r.MinSeverity)
	}
	if !r.FailOn.Valid() {
		return Usagef("invalid --fail-on %q", r.FailOn)
	}
	if r.FailOn.Rank() < r.MinSeverity.Rank() {
		return Usagef("--fail-on %s is below --min-severity %s", r.FailOn, r.MinSeverity)
	}
	if r.Dir == "" {
		r.Dir = "."
	}
	if r.WriteBaseline != "" && r.Baseline != "" {
		return Usagef("--write-baseline cannot be combined with --baseline: a baseline records every current finding")
	}
	if r.Force && r.WriteBaseline == "" {
		return Usagef("--force only applies to --write-baseline")
	}
	return nil
}

// Doctor runs the pipeline, writes the report to stdout (or --out) and
// returns the exit code. A non-nil error accompanies exit codes 2 and 4 and
// has already been mapped by ExitCodeForError.
func Doctor(ctx context.Context, svc Services, req DoctorRequest, stdout io.Writer) (int, error) {
	if err := req.Validate(); err != nil {
		return ExitCodeForError(err), err
	}
	code, err := doctor(ctx, svc, req, stdout)
	if err != nil {
		return ExitCodeForError(err), err
	}
	return code, nil
}

func doctor(ctx context.Context, svc Services, req DoctorRequest, stdout io.Writer) (int, error) {
	set, err := svc.Config.Resolve(ctx, ConfigRequest{
		Dir: req.Dir, Profile: req.Profile,
		Rules: req.Rules, Baseline: req.Baseline, Suppress: req.Suppress, AzdVersion: req.AzdVersion,
	})
	if err != nil {
		return 0, fmt.Errorf("resolve config: %w", err)
	}
	src, err := svc.Project.Load(ctx, req.Dir, set.Inputs)
	if err != nil {
		return 0, fmt.Errorf("discover project: %w", err)
	}
	if svc.Stderr != nil {
		for _, w := range src.Warnings {
			_, _ = fmt.Fprintf(svc.Stderr, "warning: %s\n", findings.Redact(w))
		}
	}

	doc, err := azureyaml.Parse(src.AzureYAML, src.AzureYAMLAt)
	if err != nil {
		return 0, fmt.Errorf("%w: parse azure.yaml: %w", ErrUnavailable, err)
	}
	for _, d := range doc.Diagnostics() {
		if svc.Stderr != nil {
			_, _ = fmt.Fprintf(svc.Stderr, "warning: %s:%d:%d: %s\n",
				d.Location.File, d.Location.Line, d.Location.Column, findings.Redact(d.Message))
		}
	}

	var arm sdk.ARMModel
	synthetic := false
	if svc.ARM != nil {
		arm, err = svc.ARM.Load(ctx, src)
		switch {
		case err == nil:
		case errors.Is(err, ErrARMUnavailable) && ctx.Err() == nil:
			arm = nil
			if set.BicepRequired && errors.Is(err, ErrBicepFailed) {
				return 0, fmt.Errorf("%w: validation.bicep is required for profile %s: %w", ErrUnavailable, set.Profile, err)
			}
			synthetic = errors.Is(err, ErrNoInfrastructure)
			if svc.Stderr != nil {
				_, _ = fmt.Fprintf(svc.Stderr, "warning: %s; Bicep-dependent rules are skipped\n", findings.Redact(err.Error()))
			}
		default:
			return 0, fmt.Errorf("load bicep/arm model: %w", err)
		}
	}

	out, err := svc.Engine.Run(ctx, RunInput{
		Profile: set.Profile, Environment: set.Environment, AzdVersion: set.AzdVersion,
		Selectors: set.Rules, Exclude: set.Exclude, Packs: set.Packs, Local: req.Local, Source: src, Synthetic: synthetic,
		AzureYAML: doc, ARM: arm, Policy: MapPolicy(set.Policy),
		IQMetadataProbe: req.IQMetadata,
	})
	if err != nil {
		return 0, fmt.Errorf("run rules: %w", err)
	}
	if req.WriteBaseline != "" {
		return svc.writeBaseline(req, out.Findings, stdout)
	}
	fs := out.Findings
	if set.Baseline != "" && svc.Baseline != nil {
		if fs, err = svc.Baseline.Apply(ctx, set.Baseline, fs, svc.now()); err != nil {
			return 0, fmt.Errorf("apply baseline: %w", err)
		}
	}
	if set.Suppressions != "" && svc.Suppress != nil {
		if fs, err = svc.Suppress.Apply(ctx, set.Suppressions, fs, svc.now()); err != nil {
			return 0, fmt.Errorf("apply suppressions: %w", err)
		}
	}
	for i := range fs {
		fs[i] = findings.RedactFinding(fs[i])
	}
	// The fail-on decision is made on the displayed findings, so a threshold
	// below --min-severity could never trigger and is rejected up front.
	shown := make([]sdk.Finding, 0, len(fs))
	hidden := 0
	for _, f := range fs {
		if f.Severity.Rank() >= req.MinSeverity.Rank() {
			shown = append(shown, f)
		} else {
			hidden++
		}
	}
	findings.Sort(shown)
	skips := slices.Clone(out.Skipped)
	slices.SortFunc(skips, func(a, b sdk.Skip) int {
		if a.RuleID != b.RuleID {
			if a.RuleID < b.RuleID {
				return -1
			}
			return 1
		}
		if a.Reason < b.Reason {
			return -1
		} else if a.Reason > b.Reason {
			return 1
		}
		return 0
	})

	// The exit code is part of the report, so classify before rendering.
	code := ExitCode(Outcome{Findings: shown, Skips: skips, FailOn: req.FailOn, Strict: req.Strict})
	var buf bytes.Buffer
	notes := slices.Concat(out.Notes, SkipSummaryNotes(skips))
	if slices.ContainsFunc(set.Packs, func(p string) bool { return strings.HasPrefix(p, "lint-") }) {
		// Suite PRD D-07: Lint packs are enabled; Lint runs as its own command.
		notes = append(notes, "Lint packs are enabled: run `foundry-doctor lint` for code checks")
	}
	if svc.Stderr != nil {
		for _, d := range out.Diagnostics {
			_, _ = fmt.Fprintf(svc.Stderr, "warning: %s\n", findings.Redact(d))
		}
		for _, n := range out.Notes {
			_, _ = fmt.Fprintf(svc.Stderr, "warning: %s\n", findings.Redact(n))
		}
	}
	rep := Report{Profile: set.Profile, Environment: set.Environment, Policy: set.Policy, Findings: shown, Skipped: skips, ExitCode: code, Notes: notes, Hidden: hidden}
	if err := svc.Reporter.Render(&buf, req.Format, rep); err != nil {
		return 0, fmt.Errorf("render %s report: %w", req.Format, err)
	}
	if err := svc.emit(req.Out, buf.Bytes(), stdout); err != nil {
		return 0, err
	}
	return code, nil
}

// writeBaseline records every current finding (before any baseline or
// suppression is applied, so the result does not depend on an earlier
// baseline) in req.WriteBaseline under the project directory. It stores
// fingerprints and rule IDs only. The write never follows a symbolic link and
// never replaces a file without req.Force. Unsafe paths and an existing file
// are usage errors (exit 2).
func (s Services) writeBaseline(req DoctorRequest, fs []sdk.Finding, stdout io.Writer) (int, error) {
	b := baseline.FromFindings(fs)
	if err := baseline.WriteFile(req.Dir, req.WriteBaseline, b, req.Force); err != nil {
		if errors.Is(err, baseline.ErrExists) || errors.Is(err, baseline.ErrUnsafePath) {
			return 0, Usagef("--write-baseline: %s", findings.Redact(err.Error()))
		}
		return 0, fmt.Errorf("write baseline: %w", err)
	}
	if _, err := fmt.Fprintf(stdout, "Wrote baseline with %d entries to %s\n", len(b.Entries), filepath.ToSlash(filepath.Clean(req.WriteBaseline))); err != nil {
		return 0, fmt.Errorf("write report: %w", err)
	}
	return ExitOK, nil
}

func (s Services) now() time.Time {
	if s.Now != nil {
		return s.Now()
	}
	return time.Now()
}

func (s Services) emit(path string, data []byte, stdout io.Writer) error {
	if path == "" {
		_, err := stdout.Write(data)
		if err != nil {
			return fmt.Errorf("write report: %w", err)
		}
		return nil
	}
	write := s.WriteOutput
	if write == nil {
		write = func(p string, b []byte) error {
			if dir := filepath.Dir(p); dir != "." {
				if err := os.MkdirAll(dir, 0o755); err != nil {
					return err
				}
			}
			return os.WriteFile(p, b, 0o644)
		}
	}
	if err := write(path, data); err != nil {
		return fmt.Errorf("write --out %q: %w", path, err)
	}
	return nil
}

// Explain renders rule documentation. Unknown rules are a usage error (2).
func Explain(ctx context.Context, svc Services, ruleID, format string, stdout io.Writer) (int, error) {
	return ExplainRule(ctx, svc, ExplainRequest{RuleID: ruleID, Format: format}, stdout)
}
