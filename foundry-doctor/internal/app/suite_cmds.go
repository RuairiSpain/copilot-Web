package app

import (
	"bufio"
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"io/fs"
	"os"
	"path/filepath"
	"regexp"
	"slices"
	"strings"
	"text/tabwriter"

	"go.yaml.in/yaml/v3"

	"github.com/ruairispain/copilot-web/foundry-doctor/internal/catalog"
	"github.com/ruairispain/copilot-web/foundry-doctor/internal/config"
	"github.com/ruairispain/copilot-web/foundry-doctor/internal/source"
)

// --- packs -------------------------------------------------------------------

// PacksRequest is `packs list|show|enable|disable`.
type PacksRequest struct {
	Dir    string
	Action string // list, show, enable, disable
	Pack   string
	Format string // console or json (list only)
}

// Packs implements the packs command (Suite PRD 10.3).
func Packs(ctx context.Context, svc Services, req PacksRequest, stdout io.Writer) (int, error) {
	if req.Dir == "" {
		req.Dir = "."
	}
	rs, defs, err := svc.suite(ctx)
	if err != nil {
		return ExitCodeForError(err), err
	}
	cfg, err := repoConfig(req.Dir)
	if err != nil {
		return ExitCodeForError(err), err
	}
	var configured []string
	if cfg != nil {
		configured = cfg.Rules.Packs
	}
	enabled := map[string]bool{}
	for _, p := range []string{catalog.ProductDoctor, catalog.ProductLint, catalog.ProductInsights, catalog.ProductRetrievalLab} {
		ids, err := catalog.EnabledPacks(defs, configured, p)
		if err != nil {
			return ExitUnavailable, Usagef("%s", err)
		}
		for _, id := range ids {
			enabled[id] = true
		}
	}
	members := catalog.PackRules(rs)
	find := func(id string) (catalog.PackDef, error) {
		for _, d := range defs {
			if d.ID == id {
				return d, nil
			}
		}
		return catalog.PackDef{}, Usagef("unknown pack %q (run: foundry-doctor packs list)", id)
	}
	switch req.Action {
	case "list":
		if req.Format == "json" {
			type row struct {
				catalog.PackDef
				Enabled bool `json:"enabled"`
				Rules   int  `json:"rules"`
			}
			var rows []row
			for _, d := range defs {
				rows = append(rows, row{d, enabled[d.ID], len(members[d.ID])})
			}
			b, _ := json.MarshalIndent(rows, "", "  ")
			_, err := fmt.Fprintf(stdout, "%s\n", b)
			return ExitOK, err
		}
		tw := tabwriter.NewWriter(stdout, 0, 4, 2, ' ', 0)
		fmt.Fprintln(tw, "PACK\tPRODUCT\tENABLED\tDEFAULT\tRULES\tDESCRIPTION")
		for _, d := range defs {
			fmt.Fprintf(tw, "%s\t%s\t%s\t%s\t%d\t%s\n", d.ID, d.Product, yesNo(enabled[d.ID]), onOff(d.DefaultEnabled), len(members[d.ID]), short(d.Description, 70))
		}
		if err := tw.Flush(); err != nil {
			return ExitInternal, err
		}
		_, err := fmt.Fprintf(stdout, "\nEnabled packs come from rules.packs in %s; when it is empty, the default packs run.\n", RepoConfigPath)
		return ExitOK, err
	case "show":
		d, err := find(req.Pack)
		if err != nil {
			return ExitUnavailable, err
		}
		fmt.Fprintf(stdout, "%s (%s pack, default %s, %s)\n%s\n\nAuto-suggested when init detects: %s\n\nRules:\n", d.ID, d.Product, onOff(d.DefaultEnabled),
			map[bool]string{true: "enabled here", false: "not enabled here"}[enabled[d.ID]], d.Description, strings.Join(d.Detects, "; "))
		byID := map[string]catalog.Rule{}
		for _, r := range rs {
			byID[r.ID] = r
		}
		for _, id := range members[d.ID] {
			r := byID[id]
			fmt.Fprintf(stdout, "  %-13s %-28s %s\n", id, r.Severity.Dev+"/"+r.Severity.Test+"/"+r.Severity.Prod, r.Title)
		}
		return ExitOK, nil
	case "enable", "disable":
		if _, err := find(req.Pack); err != nil {
			return ExitUnavailable, err
		}
		cur := configured
		if len(cur) == 0 {
			for id, on := range enabled {
				if on {
					cur = append(cur, id)
				}
			}
		}
		next := slices.DeleteFunc(slices.Clone(cur), func(s string) bool { return s == req.Pack })
		if req.Action == "enable" {
			next = append(next, req.Pack)
		}
		slices.Sort(next)
		if err := setConfigPacks(req.Dir, next); err != nil {
			return ExitCodeForError(err), err
		}
		_, err := fmt.Fprintf(stdout, "%sd %s. rules.packs in %s: %s\n", req.Action, req.Pack, RepoConfigPath, strings.Join(next, ", "))
		return ExitOK, err
	}
	return ExitUnavailable, Usagef("packs: unknown action %q (want list, show, enable or disable)", req.Action)
}

func yesNo(b bool) string {
	if b {
		return "yes"
	}
	return "no"
}

func onOff(b bool) string {
	if b {
		return "on"
	}
	return "off"
}

func short(s string, n int) string {
	if len(s) <= n {
		return s
	}
	return s[:n-1] + "…"
}

// setConfigPacks writes rules.packs into the repository config, creating a
// version 2 file when none exists. Comments elsewhere in the file are kept.
func setConfigPacks(dir string, packs []string) error {
	p := filepath.Join(dir, RepoConfigPath)
	b, err := os.ReadFile(p)
	if errors.Is(err, fs.ErrNotExist) {
		b = []byte("version: 2\n")
	} else if err != nil {
		return err
	}
	var doc yaml.Node
	if err := yaml.Unmarshal(b, &doc); err != nil || len(doc.Content) == 0 || doc.Content[0].Kind != yaml.MappingNode {
		return Usagef("%s is not a YAML mapping", RepoConfigPath)
	}
	root := doc.Content[0]
	rules := mapChild(root, "rules", yaml.MappingNode)
	seq := &yaml.Node{Kind: yaml.SequenceNode, Style: yaml.FlowStyle}
	for _, x := range packs {
		seq.Content = append(seq.Content, &yaml.Node{Kind: yaml.ScalarNode, Value: x})
	}
	setChild(rules, "packs", seq)
	var out bytes.Buffer
	enc := yaml.NewEncoder(&out)
	enc.SetIndent(2)
	if err := enc.Encode(&doc); err != nil {
		return err
	}
	if _, err := config.Load(out.Bytes()); err != nil {
		return configError(RepoConfigPath, err)
	}
	if err := os.MkdirAll(filepath.Dir(p), 0o755); err != nil {
		return err
	}
	return os.WriteFile(p, out.Bytes(), 0o644)
}

func mapChild(m *yaml.Node, key string, kind yaml.Kind) *yaml.Node {
	for i := 0; i+1 < len(m.Content); i += 2 {
		if m.Content[i].Value == key {
			return m.Content[i+1]
		}
	}
	n := &yaml.Node{Kind: kind}
	m.Content = append(m.Content, &yaml.Node{Kind: yaml.ScalarNode, Value: key}, n)
	return n
}

func setChild(m *yaml.Node, key string, v *yaml.Node) {
	for i := 0; i+1 < len(m.Content); i += 2 {
		if m.Content[i].Value == key {
			m.Content[i+1] = v
			return
		}
	}
	m.Content = append(m.Content, &yaml.Node{Kind: yaml.ScalarNode, Value: key}, v)
}

// --- init --------------------------------------------------------------------

// InitRequest mirrors `init` (Suite PRD L-09).
type InitRequest struct {
	Dir            string
	NonInteractive bool
	Products       []string
	Packs          []string
	Profile        string
	Workflow       bool
	PreCommit      bool
	Force          bool
	Stdin          io.Reader
	// Interactive is set by the CLI when stdin is a terminal.
	Interactive bool
}

// Detection is what init found in the repository.
type Detection struct {
	Lines []string
	// Suggest maps a pack to the reason it is suggested.
	Suggest map[string]string
}

var (
	reHostedAgent = regexp.MustCompile(`(?m)host:\s*azure\.ai\.agent`)
	reToolbox     = regexp.MustCompile(`(?m)host:\s*azure\.ai\.toolbox`)
	reFoundryAny  = regexp.MustCompile(`(?m)host:\s*azure\.ai\.`)
	reSDK         = regexp.MustCompile(`azure[-_.]ai[-_.](projects|agents|inference|evaluation)|AIProjectClient|services\.ai\.azure\.com`)
	reModelCall   = regexp.MustCompile(`chat\.completions\.create|responses\.create|AzureOpenAI|GetChatCompletions|CompleteChat`)
	reSearch      = regexp.MustCompile(`azure[-_.]search[-_.]documents|SearchClient|@azure/search-documents`)
	reMemory      = regexp.MustCompile(`(?i)memory_stores?|MemorySearchTool|MemoryStore`)
	reSession     = regexp.MustCompile(`agent_session_id|sessions\.create|UploadFile|/mnt/data`)
	reTeams       = regexp.MustCompile(`"(bots|copilotAgents|declarativeAgents)"\s*:`)
	reModelName   = regexp.MustCompile(`["'](gpt-|o[1-9]|text-embedding-)`)
	reAPIM        = regexp.MustCompile(`Microsoft\.ApiManagement/`)
	reDeployment  = regexp.MustCompile(`Microsoft\.CognitiveServices/accounts/deployments|(?m)^\s+deployments:`)
)

// Detect inspects the repository (L0 only).
func Detect(ctx context.Context, dir string) (*Detection, error) {
	repo, err := source.Walk(ctx, os.DirFS(dir), source.Options{})
	if err != nil {
		return nil, err
	}
	has := map[string]int{}
	var langs = map[string]bool{}
	for _, f := range repo.Scannable() {
		b, err := repo.Read(f.Path)
		if err != nil {
			continue
		}
		base := filepath.Base(f.Path)
		switch {
		case base == "azure.yaml":
			has["azure.yaml"]++
			has["hosted"] += len(reHostedAgent.FindAll(b, -1))
			has["toolbox"] += len(reToolbox.FindAll(b, -1))
			if reFoundryAny.Match(b) {
				has["foundry-host"]++
			}
		case strings.HasPrefix(f.Path, ".github/workflows/") || strings.HasPrefix(base, "azure-pipelines"):
			has["workflow"]++
		case f.Language == "dockerfile":
			has["dockerfile"]++
		}
		for k, re := range map[string]*regexp.Regexp{"sdk": reSDK, "model": reModelCall, "search": reSearch, "memory": reMemory,
			"session": reSession, "teams": reTeams, "modelname": reModelName, "apim": reAPIM, "deployment": reDeployment} {
			if re.Match(b) {
				has[k]++
			}
		}
		if slices.Contains(config.LintLanguages, f.Language) {
			langs[f.Language] = true
		}
		if strings.HasSuffix(f.Path, "SKILL.md") || strings.HasSuffix(f.Path, ".prompty") {
			has["prompts"]++
		}
	}
	d := &Detection{Suggest: map[string]string{}}
	if has["azure.yaml"] > 0 {
		d.Lines = append(d.Lines, fmt.Sprintf("azure.yaml with %d hosted agents and %d toolboxes", has["hosted"], has["toolbox"]))
	}
	if len(langs) > 0 {
		l := make([]string, 0, len(langs))
		for k := range langs {
			l = append(l, k)
		}
		slices.Sort(l)
		d.Lines = append(d.Lines, "code in "+strings.Join(l, ", "))
	}
	if has["workflow"] > 0 {
		d.Lines = append(d.Lines, fmt.Sprintf("CI workflows (%d)", has["workflow"]))
	}
	if has["dockerfile"] > 0 {
		d.Lines = append(d.Lines, fmt.Sprintf("Dockerfiles (%d)", has["dockerfile"]))
	}
	sug := func(pack, reason string, cond bool) {
		if cond {
			d.Suggest[pack] = reason
		}
	}
	sug("foundry-core", "azure.yaml with azure.ai.* hosts found", has["foundry-host"] > 0)
	sug("lint-preview", "Foundry SDK or REST use found", has["sdk"] > 0)
	sug("lint-security", "always recommended", true)
	sug("lint-app", "model or agent SDK calls found", has["model"] > 0 || has["sdk"] > 0)
	sug("lint-agents", "prompt agents, toolboxes or skills found", has["toolbox"] > 0 || has["hosted"] > 0 || has["prompts"] > 0)
	sug("lint-memory", "memory SDK calls found", has["memory"] > 0)
	sug("lint-isolation", "hosted agents, session or file APIs found", has["hosted"] > 0 || has["session"] > 0)
	sug("lint-lifecycle", "model names found in code", has["modelname"] > 0)
	sug("lint-fit", "chat or responses calls found", has["model"] > 0)
	sug("lint-publish", "Teams/M365 publishing config found", has["teams"] > 0)
	sug("lint-pipeline", "CI workflows found", has["workflow"] > 0)
	sug("lint-observability", "application code found", has["model"] > 0 || has["sdk"] > 0)
	sug("lint-retrieval", "Search or knowledge base clients found", has["search"] > 0)
	sug("foundry-iq", "Search clients found (needs --iq-metadata for full checks)", has["search"] > 0)
	sug("foundry-gateway", "API Management resources found", has["apim"] > 0)
	sug("foundry-lifecycle", "model deployments found", has["deployment"] > 0)
	sug("foundry-isolation-live", "hosted agents or memory stores found", has["hosted"] > 0 || has["memory"] > 0)
	return d, nil
}

// Init detects the project shape, proposes packs and writes the config, an
// optional GitHub Actions workflow and an optional pre-commit hook.
func Init(ctx context.Context, svc Services, req InitRequest, stdout io.Writer) (int, error) {
	if req.Dir == "" {
		req.Dir = "."
	}
	if req.Profile == "" {
		req.Profile = "test"
	}
	if !slices.Contains([]string{"dev", "test", "prod"}, req.Profile) {
		return ExitUnavailable, Usagef("invalid --profile %q", req.Profile)
	}
	products := req.Products
	if len(products) == 0 {
		products = []string{"lint", "doctor"}
	}
	for _, p := range products {
		if _, ok := catalog.AllowedAccess[p]; !ok {
			return ExitUnavailable, Usagef("unknown product %q (want lint, doctor, insights, retrieval-lab)", p)
		}
	}
	_, defs, err := svc.suite(ctx)
	if err != nil {
		return ExitCodeForError(err), err
	}
	det, err := Detect(ctx, req.Dir)
	if err != nil {
		return ExitCodeForError(err), err
	}
	cfgPath := filepath.Join(req.Dir, RepoConfigPath)
	if _, err := os.Stat(cfgPath); err == nil && !req.Force {
		return ExitUnavailable, Usagef("%s exists; pass --force to replace it, or use foundry-doctor packs enable", RepoConfigPath)
	}
	packs := req.Packs
	if len(packs) == 0 {
		for _, d := range defs {
			if _, ok := det.Suggest[d.ID]; ok && slices.Contains(products, d.Product) {
				packs = append(packs, d.ID)
			}
		}
		if slices.Contains(products, "doctor") && !slices.Contains(packs, "foundry-core") {
			packs = append(packs, "foundry-core")
		}
	}
	known := map[string]bool{}
	for _, d := range defs {
		known[d.ID] = true
	}
	for _, p := range packs {
		if !known[p] {
			return ExitUnavailable, Usagef("unknown pack %q", p)
		}
	}
	slices.Sort(packs)

	fmt.Fprintln(stdout, "Foundry Doctor init\n\nDetected")
	if len(det.Lines) == 0 {
		fmt.Fprintln(stdout, "  nothing Foundry-specific yet")
	}
	for _, l := range det.Lines {
		fmt.Fprintf(stdout, "  %s\n", l)
	}
	fmt.Fprintf(stdout, "\nProducts: %s\n\nPacks\n", strings.Join(products, ", "))
	for _, d := range defs {
		if !slices.Contains(products, d.Product) {
			continue
		}
		mark := "[ ]"
		if slices.Contains(packs, d.ID) {
			mark = "[x]"
		}
		reason := det.Suggest[d.ID]
		if reason == "" {
			reason = "not detected"
		}
		fmt.Fprintf(stdout, "  %s %-24s %s\n", mark, d.ID, reason)
	}
	fmt.Fprintf(stdout, "\nProfile for this branch: %s\n", req.Profile)
	if req.Interactive && !req.NonInteractive {
		in := req.Stdin
		if in == nil {
			in = os.Stdin
		}
		fmt.Fprint(stdout, "Write these files? [Y/n] ")
		line, _ := bufio.NewReader(in).ReadString('\n')
		if a := strings.ToLower(strings.TrimSpace(line)); a == "n" || a == "no" {
			_, err := fmt.Fprintln(stdout, "Nothing written.")
			return ExitOK, err
		}
	}
	var written []string
	cfg := renderInitConfig(req.Profile, packs, products)
	if _, err := config.Load([]byte(cfg)); err != nil {
		return ExitInternal, fmt.Errorf("init produced an invalid config: %w", err)
	}
	if err := writeNew(cfgPath, cfg, true); err != nil {
		return ExitInternal, err
	}
	written = append(written, RepoConfigPath)
	if req.Workflow {
		p := ".github/workflows/foundry-doctor.yml"
		if err := writeNew(filepath.Join(req.Dir, p), initWorkflow, req.Force); err != nil {
			return ExitUnavailable, Usagef("%s: %s", p, err)
		}
		written = append(written, p)
	}
	if req.PreCommit {
		p := ".githooks/pre-commit"
		if err := writeNew(filepath.Join(req.Dir, p), initHook, req.Force); err != nil {
			return ExitUnavailable, Usagef("%s: %s", p, err)
		}
		_ = os.Chmod(filepath.Join(req.Dir, p), 0o755)
		written = append(written, p+" (enable with: git config core.hooksPath .githooks)")
	}
	_, err = fmt.Fprintf(stdout, "\nWrote %s\nNext: foundry-doctor lint\n", strings.Join(written, ", "))
	return ExitOK, err
}

func writeNew(p, content string, force bool) error {
	if _, err := os.Stat(p); err == nil && !force {
		return fmt.Errorf("exists; pass --force to replace it")
	}
	if err := os.MkdirAll(filepath.Dir(p), 0o755); err != nil {
		return err
	}
	return os.WriteFile(p, []byte(content), 0o644)
}

func renderInitConfig(profile string, packs, products []string) string {
	var b strings.Builder
	b.WriteString("# Foundry Doctor configuration (Suite PRD 6.2). Written by `foundry-doctor init`.\n")
	fmt.Fprintf(&b, "version: 2\nprofile: foundry-%s\n\nrules:\n  packs: [%s]\n", profile, strings.Join(packs, ", "))
	if slices.Contains(products, "lint") {
		b.WriteString(`
lint:
  exclude: ["**/node_modules/**", "**/.venv/**", "**/dist/**", "**/*.min.js"]
  prompts: ["agents/**/*.md", "**/*.prompty", "prompts/**"]
  datasets: ["eval/**/*.jsonl", "golden/**/*.jsonl"]
  maxFileBytes: 1048576
  inlineSuppressions: true
`)
	}
	if slices.Contains(products, "insights") {
		b.WriteString(`
insights:
  # workspaceId: <log-analytics-workspace-guid>
  timeRange: P7D
  userHash:
    saltEnv: FOUNDRY_INSIGHTS_SALT
  kAnonymity: 5
`)
	}
	if slices.Contains(products, "retrieval-lab") {
		b.WriteString(`
retrieval:
  goldenSet: golden/qrels.jsonl
  thresholds: golden/thresholds.yaml
  results: .foundry-doctor/retrieval/latest.json
`)
	}
	return b.String()
}

const initWorkflow = `# Written by foundry-doctor init (Suite PRD 12.4).
name: foundry-doctor
on:
  pull_request:
  push:
    branches: [main]
permissions:
  contents: read
  security-events: write
jobs:
  lint:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
        with:
          fetch-depth: 0
      # Pin the release you have verified (signed archives, Sigstore); see scripts/install.sh.
      - name: Install Foundry Doctor
        run: curl -fsSL https://raw.githubusercontent.com/RuairiSpain/copilot-Web/main/foundry-doctor/scripts/install.sh | bash -s -- v0.2.0
      - name: Foundry Lint (changed files)
        run: foundry-doctor lint --changed --format sarif --out foundry-lint.sarif
      - name: Foundry Doctor (offline)
        if: always()
        run: foundry-doctor doctor --local --format sarif --out foundry-doctor.sarif
      - uses: github/codeql-action/upload-sarif@v3
        if: always()
        with:
          sarif_file: .
`

const initHook = `#!/usr/bin/env sh
# Written by foundry-doctor init. Runs Foundry Lint on staged changes.
exec foundry-doctor lint --changed --base HEAD --fail-on error
`

// --- rules list/show -----------------------------------------------------------

// RulesRequest is `rules list|show`.
type RulesRequest struct {
	Action  string
	ID      string
	Product string
	Pack    string
	Group   string
	Format  string // table, json or markdown
}

// Rules lists the catalogue (Suite PRD R-06).
func Rules(ctx context.Context, svc Services, req RulesRequest, stdout io.Writer) (int, error) {
	if req.Action == "show" {
		f := "console"
		if req.Format == "markdown" {
			f = "markdown"
		}
		return Explain(ctx, svc, req.ID, f, stdout)
	}
	rs, _, err := svc.suite(ctx)
	if err != nil {
		return ExitCodeForError(err), err
	}
	var out []catalog.Rule
	for _, r := range rs {
		if req.Product != "" && r.Product != req.Product || req.Group != "" && !strings.EqualFold(r.Group, req.Group) ||
			req.Pack != "" && !slices.Contains(r.Packs, req.Pack) {
			continue
		}
		out = append(out, r)
	}
	switch req.Format {
	case "json":
		b, err := catalog.ExportJSON(out, nil)
		if err != nil {
			return ExitInternal, err
		}
		_, err = stdout.Write(b)
		return ExitOK, err
	case "markdown":
		fmt.Fprintln(stdout, "| Rule | Product | Packs | Data access | dev/test/prod | Title |\n|---|---|---|---|---|---|")
		for _, r := range out {
			fmt.Fprintf(stdout, "| %s | %s | %s | %s | %s/%s/%s | %s |\n", r.ID, r.Product, strings.Join(r.Packs, ", "), r.DataAccess,
				r.Severity.Dev, r.Severity.Test, r.Severity.Prod, strings.ReplaceAll(r.Title, "|", "\\|"))
		}
		return ExitOK, nil
	case "", "table", "console":
		tw := tabwriter.NewWriter(stdout, 0, 4, 2, ' ', 0)
		fmt.Fprintln(tw, "RULE\tPRODUCT\tPACKS\tSEVERITY\tTITLE")
		for _, r := range out {
			fmt.Fprintf(tw, "%s\t%s\t%s\t%s/%s/%s\t%s\n", r.ID, r.Product, strings.Join(r.Packs, ","), r.Severity.Dev, r.Severity.Test, r.Severity.Prod, r.Title)
		}
		if err := tw.Flush(); err != nil {
			return ExitInternal, err
		}
		_, err := fmt.Fprintf(stdout, "\n%d rules\n", len(out))
		return ExitOK, err
	}
	return ExitUnavailable, Usagef("invalid --format %q (want table, json or markdown)", req.Format)
}
