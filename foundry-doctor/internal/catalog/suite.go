package catalog

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"io/fs"
	"regexp"
	"slices"
	"strings"

	"go.yaml.in/yaml/v3"
)

// Products (Suite PRD section 1).
const (
	ProductDoctor       = "doctor"
	ProductLint         = "lint"
	ProductInsights     = "insights"
	ProductRetrievalLab = "retrieval-lab"
)

// Data-access levels (Suite PRD section 4.1).
const (
	AccessSource             = "source"
	AccessControlPlane       = "control-plane"
	AccessDataPlaneMetadata  = "data-plane-metadata"
	AccessTelemetryAggregate = "telemetry-aggregate"
	AccessContent            = "content"
)

// Fix classes (Suite PRD section 7.4).
const (
	FixSafe      = "safe"
	FixSuggested = "suggested"
	FixNone      = "none"
)

// AllowedAccess is the product contract of Suite PRD section 4.2: the levels a
// product may read. A rule's dataAccess must be one of its product's levels.
var AllowedAccess = map[string][]string{
	ProductDoctor:       {AccessSource, AccessControlPlane, AccessDataPlaneMetadata},
	ProductLint:         {AccessSource},
	ProductInsights:     {AccessSource, AccessControlPlane, AccessTelemetryAggregate},
	ProductRetrievalLab: {AccessSource, AccessDataPlaneMetadata, AccessContent},
}

var fixClasses = set(FixSafe, FixSuggested, FixNone)

// Detector kinds (Suite PRD section 7.2).
const (
	DetectRegex      = "regex"
	DetectCall       = "call"
	DetectStructured = "structured"
	DetectManifest   = "manifest"
	DetectPrompt     = "prompt"
	DetectDataset    = "dataset"
	DetectPresence   = "presence"
)

var detectorKinds = set(DetectRegex, DetectCall, DetectStructured, DetectManifest, DetectPrompt, DetectDataset, DetectPresence)

// Languages a detector may name. "any" matches every text file.
var detectorLanguages = set("python", "csharp", "typescript", "javascript", "java", "go", "yaml", "json",
	"bicep", "terraform", "dockerfile", "markdown", "shell", "powershell", "text", "any")

// Detector is the declarative Lint detector stored in the catalogue so its
// patterns are reviewable and exportable (Suite PRD 8.1). Every pattern is a
// Go RE2 regular expression. The semantics per kind are documented in
// docs/lint.md; the evaluator is internal/lint/detect.
type Detector struct {
	Kind      string   `yaml:"kind"`
	Languages []string `yaml:"languages"`
	// Paths and ExcludePaths are slash-separated globs (** allowed) relative
	// to the repository root.
	Paths        []string `yaml:"paths"`
	ExcludePaths []string `yaml:"excludePaths"`
	// When is a repository-level precondition. When it matches no file the
	// rule reports a not-applicable skip.
	When *Condition `yaml:"when"`
	// Patterns: regex and call (call names) kinds; manifest package names.
	Patterns []string `yaml:"patterns"`
	// Near requires a context pattern within Lines lines of the match.
	Near *Near `yaml:"near"`
	// Negative patterns suppress a candidate. NegativeScope is line, near
	// (the Near window, or 5 lines) or file (default).
	Negative      []string `yaml:"negative"`
	NegativeScope string   `yaml:"negativeScope"`
	// Args (call kind): the argument text must match ArgsMatch (when set)
	// and must not match ArgsMissing... semantics: a finding is reported when
	// ArgsMatch matches, or when ArgsAbsent is set and does not match.
	ArgsMatch  string `yaml:"argsMatch"`
	ArgsAbsent string `yaml:"argsAbsent"`
	// Query (structured kind): a dotted path with * wildcards, evaluated on
	// YAML or JSON documents. Match is a regex applied to the scalar value;
	// Absent reports documents where the query has no match.
	Query string `yaml:"query"`
	// Scope and ScopeMatch (structured): evaluate Query relative to each node
	// matched by the Scope query whose YAML text matches ScopeMatch, for
	// example scope services.* with scopeMatch "host: azure.ai.toolbox".
	Scope      string `yaml:"scope"`
	ScopeMatch string `yaml:"scopeMatch"`
	Match      string `yaml:"match"`
	Absent     bool   `yaml:"absent"`
	// MaxItems (structured): report sequence nodes with more items.
	MaxItems int `yaml:"maxItems"`
	// MissingKey (structured): report mapping items that lack this key; with
	// ItemContains, only items whose YAML text matches it.
	MissingKey   string `yaml:"missingKey"`
	ItemContains string `yaml:"itemContains"`
	// MinPerFile (regex and call): report a file's hits only when it has at
	// least this many distinct matches.
	MinPerFile int `yaml:"minPerFile"`
	// Prerelease (manifest kind) reports only pre-release versions.
	Prerelease bool `yaml:"prerelease"`
	// Files and Content (presence kind): the rule is satisfied when a file
	// matching Files exists (and, if Content is set, contains Content).
	// Mode absent (default) reports a missing file; present reports one.
	Files   []string `yaml:"files"`
	Content string   `yaml:"content"`
	Mode    string   `yaml:"mode"`
	// Checks (prompt and dataset kinds).
	Checks []string `yaml:"checks"`
	// MaxTokens (prompt kind): approximate token budget (characters / 4).
	MaxTokens int `yaml:"maxTokens"`
	// Sections (prompt kind): regexes that must each match the prompt.
	Sections []string `yaml:"sections"`
	// MinPerGroup (dataset kind): minimum rows per value of GroupBy.
	MinPerGroup int    `yaml:"minPerGroup"`
	GroupBy     string `yaml:"groupBy"`
	// Message is the evidence template. $1..$9 are capture groups of the
	// first pattern. Evidence is always redacted; never print secret values.
	Message string `yaml:"message"`
	// Fix (safe or suggested fix class): a regex replacement applied to the
	// matched line by `fix`. Replace may use $1..$9.
	Fix *FixSpec `yaml:"fix"`
}

// Condition is a repository-level precondition.
type Condition struct {
	Patterns  []string `yaml:"patterns"`
	Paths     []string `yaml:"paths"`
	Languages []string `yaml:"languages"`
	Files     []string `yaml:"files"`
}

// Near is a context requirement.
type Near struct {
	Patterns []string `yaml:"patterns"`
	Lines    int      `yaml:"lines"`
	// Before limits the window to lines before the match (and the match line).
	Before bool `yaml:"before"`
}

// FixSpec is a line-level regex replacement.
type FixSpec struct {
	Find    string `yaml:"find"`
	Replace string `yaml:"replace"`
}

var detectorChecks = set("duplicates", "schema", "adversarial", "staleness", "min-per-group",
	"length", "dynamic-start", "sections", "frontmatter", "skill-name", "description-length", "line-count",
	"unnamed-duplicate-type")

func validateSuiteFields(r Rule, add func(Rule, string, ...any)) {
	allowed, ok := AllowedAccess[r.Product]
	if !ok {
		add(r, "product must be doctor|lint|insights|retrieval-lab, got %q", r.Product)
	} else if !slices.Contains(allowed, r.DataAccess) {
		add(r, "dataAccess %q is not allowed for product %s (allowed: %s)", r.DataAccess, r.Product, strings.Join(allowed, ", "))
	}
	if len(r.Packs) == 0 && r.Status != StatusDeprecated && r.Status != StatusDropped {
		add(r, "packs is required (a rule must belong to at least one pack)")
	}
	if len(slices.Compact(slices.Sorted(slices.Values(r.Packs)))) != len(r.Packs) {
		add(r, "packs contains duplicate entries")
	}
	if !fixClasses[r.FixClass] {
		add(r, "fixClass must be safe|suggested|none, got %q", r.FixClass)
	}
	if r.PreviewSubject && !contains(r.Basis, "platform") {
		for _, sv := range []string{r.Severity.Dev, r.Severity.Test, r.Severity.Prod} {
			if sv == "error" {
				add(r, "previewSubject rules are capped at warning unless platform-basis (Suite PRD 8.1)")
				break
			}
		}
	}
	for _, id := range r.RelatedRules {
		if _, ok := parseID(id); !ok || id == r.ID {
			add(r, "relatedRules entry %q must be another FND-<GROUP>-<NNN> id", id)
		}
	}
	if r.Product == ProductLint {
		if r.Detector == nil {
			add(r, "lint rules need a detector")
		}
	}
	if r.Detector != nil {
		if r.Product != ProductLint && r.Product != ProductDoctor {
			add(r, "detector is only valid for lint (or source-level doctor) rules")
		}
		for _, p := range validateDetector(r.Detector, r.FixClass) {
			add(r, "detector: %s", p)
		}
	}
}

func validateDetector(d *Detector, fixClass string) []string {
	var out []string
	bad := func(f string, a ...any) { out = append(out, fmt.Sprintf(f, a...)) }
	if !detectorKinds[d.Kind] {
		bad("kind must be regex|call|structured|manifest|prompt|dataset|presence, got %q", d.Kind)
	}
	for _, l := range d.Languages {
		if !detectorLanguages[l] {
			bad("unknown language %q", l)
		}
	}
	re := func(field, p string) {
		if _, err := regexp.Compile(p); err != nil {
			bad("%s: invalid regex %q: %v", field, p, err)
		}
	}
	for _, p := range d.Patterns {
		re("patterns", p)
	}
	for _, p := range d.Negative {
		re("negative", p)
	}
	if d.Near != nil {
		if len(d.Near.Patterns) == 0 || d.Near.Lines < 0 || d.Near.Lines > 200 {
			bad("near needs patterns and 0..200 lines")
		}
		for _, p := range d.Near.Patterns {
			re("near.patterns", p)
		}
	}
	if d.When != nil {
		for _, p := range d.When.Patterns {
			re("when.patterns", p)
		}
		for _, l := range d.When.Languages {
			if !detectorLanguages[l] {
				bad("when: unknown language %q", l)
			}
		}
	}
	for _, f := range []struct{ name, v string }{{"argsMatch", d.ArgsMatch}, {"argsAbsent", d.ArgsAbsent}, {"match", d.Match}, {"content", d.Content}, {"itemContains", d.ItemContains}, {"scopeMatch", d.ScopeMatch}} {
		if f.v != "" {
			re(f.name, f.v)
		}
	}
	for _, s := range d.Sections {
		_, rx := SplitSection(s)
		re("sections", rx)
	}
	switch d.NegativeScope {
	case "", "line", "near", "file":
	default:
		bad("negativeScope must be line|near|file")
	}
	switch d.Kind {
	case DetectRegex, DetectCall:
		if len(d.Patterns) == 0 {
			bad("%s detector needs patterns", d.Kind)
		}
	case DetectStructured:
		if d.Query == "" {
			bad("structured detector needs query")
		}
		if d.Match == "" && !d.Absent && d.MissingKey == "" && d.MaxItems == 0 && len(d.Checks) == 0 {
			bad("structured detector needs match, absent, missingKey, maxItems or checks")
		}
	case DetectManifest:
		if len(d.Patterns) == 0 {
			bad("manifest detector needs package name patterns")
		}
	case DetectPresence:
		if len(d.Files) == 0 && d.Content == "" {
			bad("presence detector needs files or content")
		}
		if d.When == nil && d.Mode != "present" {
			bad("an absent-mode presence detector needs a when condition, so an empty repository is not-applicable")
		}
		switch d.Mode {
		case "", "absent", "present":
		default:
			bad("presence mode must be absent|present")
		}
	case DetectPrompt, DetectDataset:
		if len(d.Checks) == 0 {
			bad("%s detector needs checks", d.Kind)
		}
	}
	for _, c := range d.Checks {
		if !detectorChecks[c] {
			bad("unknown check %q", c)
		}
	}
	if d.Fix != nil {
		if fixClass == FixNone {
			bad("fix is set but fixClass is none")
		}
		re("fix.find", d.Fix.Find)
	}
	return out
}

// SplitSection splits a prompt section entry "label::regex". Without a label
// the regex itself is the label.
func SplitSection(s string) (label, re string) {
	if i := strings.Index(s, "::"); i > 0 {
		return s[:i], s[i+2:]
	}
	return s, s
}

// PackDef is one entry of rules/pack-definitions.yaml, the hand-written source
// for pack metadata. The rule lists are generated from the catalogue.
type PackDef struct {
	ID             string   `yaml:"id" json:"id"`
	Version        int      `yaml:"version" json:"version"`
	Product        string   `yaml:"product" json:"product"`
	Description    string   `yaml:"description" json:"description"`
	DefaultEnabled bool     `yaml:"defaultEnabled" json:"defaultEnabled"`
	Detects        []string `yaml:"detects" json:"detects"`
}

// PackDefs is the pack-definitions document.
type PackDefs struct {
	Schema string    `yaml:"schema"`
	Packs  []PackDef `yaml:"packs"`
}

var packIDPattern = regexp.MustCompile(`^[a-z][a-z0-9-]*$`)

// LoadPackDefs reads and strictly decodes the pack definitions.
func LoadPackDefs(fsys fs.FS, name string) ([]PackDef, error) {
	f, err := fsys.Open(name)
	if err != nil {
		return nil, err
	}
	defer f.Close()
	b, err := io.ReadAll(io.LimitReader(f, maxRuleFileBytes+1))
	if err != nil {
		return nil, err
	}
	var doc PackDefs
	dec := yaml.NewDecoder(bytes.NewReader(b))
	dec.KnownFields(true)
	if err := dec.Decode(&doc); err != nil {
		return nil, &InvalidError{Problems: []error{fmt.Errorf("%s: %w", name, err)}}
	}
	var problems []error
	if doc.Schema != "pack-definitions-v1" {
		problems = append(problems, fmt.Errorf("%s: schema must be pack-definitions-v1", name))
	}
	seen := map[string]bool{}
	for _, p := range doc.Packs {
		if !packIDPattern.MatchString(p.ID) {
			problems = append(problems, fmt.Errorf("pack %q: invalid id", p.ID))
		}
		if seen[p.ID] {
			problems = append(problems, fmt.Errorf("pack %q: duplicate", p.ID))
		}
		seen[p.ID] = true
		if _, ok := AllowedAccess[p.Product]; !ok {
			problems = append(problems, fmt.Errorf("pack %q: unknown product %q", p.ID, p.Product))
		}
		if p.Version < 1 {
			problems = append(problems, fmt.Errorf("pack %q: version must be >= 1", p.ID))
		}
		if strings.TrimSpace(p.Description) == "" {
			problems = append(problems, fmt.Errorf("pack %q: description is required", p.ID))
		}
	}
	if len(problems) > 0 {
		return nil, &InvalidError{Problems: problems}
	}
	slices.SortFunc(doc.Packs, func(a, b PackDef) int { return strings.Compare(a.ID, b.ID) })
	return doc.Packs, nil
}

// ValidatePacks checks the catalogue against the pack definitions: every pack
// a rule names exists and has the rule's product (packs are single-product,
// Suite PRD 6.1), and every pack has at least one rule.
func ValidatePacks(rules []Rule, defs []PackDef) error {
	byID := map[string]PackDef{}
	for _, d := range defs {
		byID[d.ID] = d
	}
	used := map[string]int{}
	var errs []error
	for _, r := range rules {
		for _, p := range r.Packs {
			d, ok := byID[p]
			if !ok {
				errs = append(errs, fmt.Errorf("%s: unknown pack %q", r.ID, p))
				continue
			}
			if d.Product != r.Product {
				errs = append(errs, fmt.Errorf("%s: product %s rule cannot be in %s pack %q", r.ID, r.Product, d.Product, p))
			}
			if r.Status != StatusDeprecated && r.Status != StatusDropped {
				used[p]++
			}
		}
	}
	ids := map[string]bool{}
	for _, r := range rules {
		ids[r.ID] = true
	}
	for _, r := range rules {
		for _, rel := range r.RelatedRules {
			if !ids[rel] {
				errs = append(errs, fmt.Errorf("%s: relatedRules names unknown rule %s", r.ID, rel))
			}
		}
	}
	for _, d := range defs {
		if used[d.ID] == 0 {
			errs = append(errs, fmt.Errorf("pack %q has no rules", d.ID))
		}
	}
	return errors.Join(errs...)
}

// PackRules returns the active rule IDs of every pack, sorted.
func PackRules(rules []Rule) map[string][]string {
	out := map[string][]string{}
	for _, r := range rules {
		if r.Status == StatusDeprecated || r.Status == StatusDropped {
			continue
		}
		for _, p := range r.Packs {
			out[p] = append(out[p], r.ID)
		}
	}
	for k := range out {
		slices.Sort(out[k])
	}
	return out
}

// GeneratePacks renders one pack-v2 file per definition (path -> content).
func GeneratePacks(rules []Rule, defs []PackDef) map[string][]byte {
	members := PackRules(rules)
	out := map[string][]byte{}
	for _, d := range defs {
		var b bytes.Buffer
		b.WriteString("# GENERATED from rules/catalog and rules/pack-definitions.yaml by `go run ./cmd/rulecatalog generate-packs`. Do not edit by hand.\n")
		fmt.Fprintf(&b, "schema: pack-v2\nid: %s\nversion: %d\nproduct: %s\n", d.ID, d.Version, d.Product)
		fmt.Fprintf(&b, "defaultEnabled: %t\n", d.DefaultEnabled)
		b.WriteString("description: >-\n")
		for _, line := range wrap(d.Description, 100) {
			fmt.Fprintf(&b, "  %s\n", line)
		}
		if len(d.Detects) > 0 {
			b.WriteString("detects:\n")
			for _, x := range d.Detects {
				fmt.Fprintf(&b, "  - %s\n", yamlScalar(x))
			}
		}
		b.WriteString("rules:\n")
		for _, id := range members[d.ID] {
			fmt.Fprintf(&b, "  - %s\n", id)
		}
		out["rules/packs/"+d.ID+".yaml"] = b.Bytes()
	}
	return out
}

func yamlScalar(s string) string {
	b, _ := yaml.Marshal(s)
	return strings.TrimSuffix(string(b), "\n")
}

func wrap(s string, width int) []string {
	words := strings.Fields(s)
	var lines []string
	var cur strings.Builder
	for _, w := range words {
		if cur.Len() > 0 && cur.Len()+1+len(w) > width {
			lines = append(lines, cur.String())
			cur.Reset()
		}
		if cur.Len() > 0 {
			cur.WriteByte(' ')
		}
		cur.WriteString(w)
	}
	if cur.Len() > 0 {
		lines = append(lines, cur.String())
	}
	return lines
}

// ExportRule is one rule in the public JSON export (Suite PRD R-05).
type ExportRule struct {
	ID             string   `json:"id"`
	Version        int      `json:"version"`
	Group          string   `json:"group"`
	Title          string   `json:"title"`
	Status         string   `json:"status"`
	Product        string   `json:"product"`
	DataAccess     string   `json:"dataAccess"`
	Packs          []string `json:"packs"`
	Severity       Severity `json:"severity"`
	Basis          []string `json:"basis"`
	Category       string   `json:"category"`
	Pillar         string   `json:"pillar,omitempty"`
	FixClass       string   `json:"fixClass"`
	PreviewSubject bool     `json:"previewSubject"`
	RelatedRules   []string `json:"relatedRules,omitempty"`
	Recommendation string   `json:"recommendation"`
	DocsURL        string   `json:"docsUrl,omitempty"`
	LastVerified   string   `json:"lastVerified,omitempty"`
}

// ExportJSON renders rules/export/catalog.json deterministically.
func ExportJSON(rules []Rule, defs []PackDef) ([]byte, error) {
	doc := struct {
		Schema string       `json:"schema"`
		Packs  []PackDef    `json:"packs"`
		Rules  []ExportRule `json:"rules"`
	}{Schema: "catalog-export-v1", Packs: defs}
	for _, r := range rules {
		e := ExportRule{ID: r.ID, Version: r.Version, Group: r.Group, Title: r.Title, Status: string(r.Status),
			Product: r.Product, DataAccess: r.DataAccess, Packs: r.Packs, Severity: r.Severity, Basis: r.Basis,
			Category: r.Category, Pillar: r.Pillar, FixClass: r.FixClass, PreviewSubject: r.PreviewSubject,
			RelatedRules: r.RelatedRules, Recommendation: strings.Join(strings.Fields(r.Recommendation), " ")}
		if len(r.Sources) > 0 {
			e.DocsURL, e.LastVerified = r.Sources[0].URL, r.Sources[0].LastVerified
		}
		doc.Rules = append(doc.Rules, e)
	}
	var b bytes.Buffer
	enc := json.NewEncoder(&b)
	enc.SetIndent("", "  ")
	enc.SetEscapeHTML(false)
	if err := enc.Encode(doc); err != nil {
		return nil, err
	}
	return b.Bytes(), nil
}

// ForProduct returns the rules evaluated by product.
func ForProduct(rules []Rule, product string) []Rule {
	out := make([]Rule, 0, len(rules))
	for _, r := range rules {
		if r.Product == product {
			out = append(out, r)
		}
	}
	return out
}

// UnknownPackError names packs that are not defined.
type UnknownPackError struct{ Packs []string }

func (e *UnknownPackError) Error() string {
	return "unknown rule pack(s): " + strings.Join(e.Packs, ", ") + " (run `foundry-doctor packs list`)"
}

// EnabledPacks resolves the configured pack list for one product. An empty
// list means every defaultEnabled pack of the product. Packs of other products
// are ignored here (the other product evaluates them); unknown packs are an
// *UnknownPackError.
func EnabledPacks(defs []PackDef, configured []string, product string) ([]string, error) {
	byID := map[string]PackDef{}
	for _, d := range defs {
		byID[d.ID] = d
	}
	var out, unknown []string
	if len(configured) == 0 {
		for _, d := range defs {
			if d.Product == product && d.DefaultEnabled {
				out = append(out, d.ID)
			}
		}
		return out, nil
	}
	for _, p := range configured {
		d, ok := byID[p]
		switch {
		case !ok:
			unknown = append(unknown, p)
		case d.Product == product && !slices.Contains(out, p):
			out = append(out, p)
		}
	}
	if len(unknown) > 0 {
		slices.Sort(unknown)
		return nil, &UnknownPackError{Packs: unknown}
	}
	slices.Sort(out)
	return out, nil
}

// SelectPacks returns the rules of product that belong to at least one
// enabled pack.
func SelectPacks(rules []Rule, enabled []string, product string) []Rule {
	out := make([]Rule, 0, len(rules))
	for _, r := range rules {
		if r.Product != product {
			continue
		}
		for _, p := range r.Packs {
			if slices.Contains(enabled, p) {
				out = append(out, r)
				break
			}
		}
	}
	return out
}
