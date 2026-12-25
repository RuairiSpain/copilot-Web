// Package lint is the Foundry Lint engine (Suite PRD 10.3). It reads the
// repository only (data-access level L0): no network client is reachable from
// this package (TestNoNetworkImports). It shares the catalogue, severity,
// fingerprint, baseline, suppression and report packages with Doctor.
package lint

import (
	"context"
	"errors"
	"fmt"
	"io/fs"
	"path"
	"slices"
	"strings"
	"sync"
	"time"

	"github.com/ruairispain/copilot-web/foundry-doctor/internal/catalog"
	"github.com/ruairispain/copilot-web/foundry-doctor/internal/findings"
	"github.com/ruairispain/copilot-web/foundry-doctor/internal/lint/detect"
	"github.com/ruairispain/copilot-web/foundry-doctor/internal/lint/inline"
	"github.com/ruairispain/copilot-web/foundry-doctor/internal/rules"
	"github.com/ruairispain/copilot-web/foundry-doctor/internal/source"
	"github.com/ruairispain/copilot-web/foundry-doctor/pkg/sdk"
)

// MissingCapabilityDoctorLive marks a Lint rule that needs Azure evidence
// (Suite PRD 7.3). Lint never guesses a pass.
const MissingCapabilityDoctorLive = "doctor-live"

// Options configures one Lint run.
type Options struct {
	// Profile is dev, test or prod.
	Profile string
	// Packs are the configured packs; empty means the default-enabled Lint packs.
	Packs []string
	// Selectors are rule IDs, globs (FND-SEC-*) or group names. Empty means all.
	Selectors []string
	// Exclude removes rule IDs, globs or groups.
	Exclude []string
	// Paths, Exclude globs and size limit for the walk.
	Paths        []string
	ExcludePaths []string
	MaxFileBytes int64
	Prompts      []string
	Datasets     []string
	// Only limits file-level rules to these files (--changed). Repository-level
	// presence rules still run against the whole tree (L-07).
	Only []string
	// InlineSuppressions enables `foundry-doctor: ignore` comments.
	InlineSuppressions bool
	// Now is injected for suppression expiry and dataset staleness.
	Now time.Time
	// Parallelism bounds concurrent rule evaluation (default 4).
	Parallelism int
}

// Report is a Lint run outcome, sorted deterministically.
type Report struct {
	Findings  []sdk.Finding
	Skipped   []sdk.Skip
	Evaluated []string
	Packs     []string
	// RuleCount is the number of selected rules.
	RuleCount int
	// FileCount is the number of scannable files.
	FileCount int
	// FileSkips lists files not scanned, with the reason (L-08).
	FileSkips []string
	Notes     []string
}

// Run evaluates the selected Lint rules against the repository in fsys.
func Run(ctx context.Context, fsys fs.FS, cat []catalog.Rule, defs []catalog.PackDef, opt Options) (*Report, error) {
	key := rules.ProfileKey(opt.Profile)
	if key == "" {
		return nil, fmt.Errorf("lint: unknown profile %q", opt.Profile)
	}
	enabled, err := catalog.EnabledPacks(defs, opt.Packs, catalog.ProductLint)
	if err != nil {
		return nil, err
	}
	selected := Select(catalog.SelectPacks(cat, enabled, catalog.ProductLint), opt.Selectors, opt.Exclude)

	full, err := source.Walk(ctx, fsys, source.Options{Paths: opt.Paths, Exclude: opt.ExcludePaths, MaxFileBytes: opt.MaxFileBytes})
	if err != nil {
		return nil, err
	}
	scoped := full
	if opt.Only != nil {
		if scoped, err = source.Walk(ctx, fsys, source.Options{Paths: opt.Paths, Exclude: opt.ExcludePaths, MaxFileBytes: opt.MaxFileBytes, Only: opt.Only}); err != nil {
			return nil, err
		}
	}
	cfg := detect.Config{Prompts: opt.Prompts, Datasets: opt.Datasets, Now: opt.Now}
	evFull, evScoped := detect.New(full, cfg), detect.New(scoped, cfg)

	rep := &Report{Packs: enabled, RuleCount: len(selected), FileCount: len(scoped.Scannable())}
	for _, f := range scoped.Files {
		if f.Skipped != "" {
			rep.FileSkips = append(rep.FileSkips, f.Path+": "+f.Skipped)
		}
	}
	results := make([]ruleOut, len(selected))
	par := opt.Parallelism
	if par <= 0 {
		par = 4
	}
	sem := make(chan struct{}, par)
	var wg sync.WaitGroup
	var firstErr error
	var errOnce sync.Once
	for i, cr := range selected {
		wg.Add(1)
		sem <- struct{}{}
		go func() {
			defer wg.Done()
			defer func() { <-sem }()
			ev := evScoped
			if cr.Detector != nil && cr.Detector.Kind == catalog.DetectPresence {
				ev = evFull
			}
			o, err := evalRule(ctx, ev, cr, key, opt.Profile)
			if err != nil {
				errOnce.Do(func() { firstErr = err })
				return
			}
			results[i] = o
		}()
	}
	wg.Wait()
	if firstErr != nil {
		return nil, firstErr
	}
	for i, cr := range selected {
		o := results[i]
		rep.Findings = append(rep.Findings, o.findings...)
		rep.Skipped = append(rep.Skipped, o.skips...)
		if o.ran {
			rep.Evaluated = append(rep.Evaluated, cr.ID)
		}
	}
	if opt.InlineSuppressions {
		rep.Findings = append(rep.Findings, inline.Apply(inline.Scan(full), rep.Findings, opt.Now)...)
	}
	for i := range rep.Findings {
		rep.Findings[i] = findings.RedactFinding(rep.Findings[i])
	}
	findings.Sort(rep.Findings)
	slices.SortFunc(rep.Skipped, func(a, b sdk.Skip) int {
		if c := strings.Compare(a.RuleID, b.RuleID); c != 0 {
			return c
		}
		return strings.Compare(a.Reason, b.Reason)
	})
	if len(selected) == 0 {
		rep.Notes = append(rep.Notes, "no Lint rules selected: enable a lint-* pack in rules.packs or pass --packs")
	}
	return rep, nil
}

// ruleOut is one rule's contribution.
type ruleOut struct {
	findings []sdk.Finding
	skips    []sdk.Skip
	ran      bool
}

func evalRule(ctx context.Context, ev *detect.Evaluator, cr catalog.Rule, key, profile string) (ruleOut, error) {
	var o ruleOut
	sev, reason := rules.SeverityFor(cr, key)
	if reason != "" {
		o.skips = append(o.skips, sdk.Skip{RuleID: cr.ID, Reason: reason})
		return o, nil
	}
	if cr.Detector == nil {
		o.skips = append(o.skips, sdk.Skip{RuleID: cr.ID, Reason: sdk.SkipNotImplemented})
		return o, nil
	}
	res, err := ev.Evaluate(ctx, cr.Detector, cr.Title)
	if err != nil {
		if errors.Is(err, context.Canceled) || errors.Is(err, context.DeadlineExceeded) {
			return o, err
		}
		o.skips = append(o.skips, sdk.Skip{RuleID: cr.ID, Reason: rules.SkipRuleError})
		return o, nil
	}
	if res.NotApplicable {
		o.skips = append(o.skips, sdk.Skip{RuleID: cr.ID, Reason: sdk.SkipNotApplicable})
		return o, nil
	}
	o.ran = true
	for _, s := range res.Skips {
		o.skips = append(o.skips, sdk.Skip{RuleID: cr.ID, Reason: sdk.SkipInputUnavailable + ": " + s, MissingCapability: "readable file"})
	}
	occ := map[string]int{}
	for _, h := range res.Hits {
		nh := detect.NormHash(h.Norm)
		idx := occ[h.File+"\x00"+nh]
		occ[h.File+"\x00"+nh]++
		f := sdk.Finding{
			Location: sdk.Location{File: h.File, Line: h.Line, Column: h.Column},
			Evidence: h.Evidence,
			// L-04: rule + file + normalised match hash + occurrence index.
			Key: fmt.Sprintf("lint:%s:%d", nh, idx),
		}
		if h.File == "" {
			f.Resource = sdk.ResourceRef{Type: "repository", Name: "."}
		}
		o.findings = append(o.findings, rules.Enrich(f, cr, profileName(profile), sev))
	}
	return o, nil
}

func profileName(p string) string {
	if strings.HasPrefix(p, "foundry-") {
		return p
	}
	return "foundry-" + p
}

// Select filters rules by selectors (IDs, ID globs such as FND-SEC-*, or
// group names) and exclusions. Empty selectors select everything.
func Select(rs []catalog.Rule, include, exclude []string) []catalog.Rule {
	match := func(tok string, r catalog.Rule) bool {
		tok = strings.TrimSpace(tok)
		if strings.EqualFold(tok, r.ID) || strings.EqualFold(tok, r.Group) {
			return true
		}
		ok, _ := path.Match(strings.ToUpper(tok), r.ID)
		return ok
	}
	var out []catalog.Rule
	for _, r := range rs {
		if len(include) > 0 && !slices.ContainsFunc(include, func(t string) bool { return match(t, r) }) {
			continue
		}
		if slices.ContainsFunc(exclude, func(t string) bool { return match(t, r) }) {
			continue
		}
		out = append(out, r)
	}
	return out
}
