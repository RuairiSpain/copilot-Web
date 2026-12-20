package lint

import (
	"context"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"slices"
	"strings"
	"testing"
	"testing/fstest"
	"time"

	"github.com/ruairispain/copilot-web/foundry-doctor/internal/catalog"
	"github.com/ruairispain/copilot-web/foundry-doctor/pkg/sdk"
	ruledata "github.com/ruairispain/copilot-web/foundry-doctor/rules"
)

var now = time.Date(2026, 12, 20, 0, 0, 0, 0, time.UTC)

func load(t *testing.T) ([]catalog.Rule, []catalog.PackDef) {
	t.Helper()
	rs, err := catalog.Load(context.Background(), ruledata.FS, ruledata.Root)
	if err != nil {
		t.Fatal(err)
	}
	defs, err := catalog.LoadPackDefs(ruledata.FS, ruledata.PackDefinitions)
	if err != nil {
		t.Fatal(err)
	}
	return rs, defs
}

func run(t *testing.T, dir string, cat []catalog.Rule, defs []catalog.PackDef, r catalog.Rule) *Report {
	t.Helper()
	rep, err := Run(context.Background(), os.DirFS(dir), cat, defs, Options{
		Profile: "prod", Packs: r.Packs, Selectors: []string{r.ID}, Now: now, InlineSuppressions: true,
	})
	if err != nil {
		t.Fatalf("%s: %v", r.ID, err)
	}
	return rep
}

func count(rep *Report, id string) int {
	n := 0
	for _, f := range rep.Findings {
		if f.RuleID == id && f.Suppressed == nil {
			n++
		}
	}
	return n
}

// TestLintRuleFixtures runs every Lint rule against its positive, negative
// and empty (skipped) scenarios (catalogue tests.positive/negative/skipped).
func TestLintRuleFixtures(t *testing.T) {
	cat, defs := load(t)
	root := filepath.Join("..", "..")
	n := 0
	for _, r := range cat {
		if r.Product != catalog.ProductLint {
			continue
		}
		n++
		t.Run(r.ID, func(t *testing.T) {
			pos := filepath.Join(root, "samples", "lint", r.ID, "positive")
			neg := filepath.Join(root, "samples", "lint", r.ID, "negative")
			for _, d := range []string{pos, neg} {
				if _, err := os.Stat(d); err != nil {
					t.Fatalf("missing fixture %s", d)
				}
			}
			if rep := run(t, pos, cat, defs, r); count(rep, r.ID) == 0 {
				t.Errorf("positive fixture produced no finding; skips=%v", rep.Skipped)
			}
			rep := run(t, neg, cat, defs, r)
			if c := count(rep, r.ID); c != 0 {
				t.Errorf("negative fixture produced %d findings: %v", c, rep.Findings)
			}
			if !slices.Contains(rep.Evaluated, r.ID) {
				t.Errorf("negative fixture did not evaluate the rule (skips %v); the fixture must satisfy the when condition", rep.Skipped)
			}
			empty := run(t, t.TempDir(), cat, defs, r)
			if len(empty.Findings) != 0 {
				t.Errorf("empty repository produced findings: %v", empty.Findings)
			}
			if !slices.ContainsFunc(empty.Skipped, func(s sdk.Skip) bool { return s.RuleID == r.ID && s.Reason == sdk.SkipNotApplicable }) {
				t.Errorf("empty repository: want a not-applicable skip, got %v", empty.Skipped)
			}
		})
	}
	if n < 80 {
		t.Fatalf("only %d lint rules found", n)
	}
}

// TestNoNetworkImports enforces Suite PRD L-01: no package of the Lint path can
// reach a network client.
func TestNoNetworkImports(t *testing.T) {
	if testing.Short() {
		t.Skip("needs the go tool")
	}
	pkgs := []string{"./internal/lint/...", "./internal/source", "./internal/fix", "./internal/config", "./internal/catalog",
		"./internal/rules", "./internal/findings", "./internal/baseline", "./internal/suppress", "./internal/report"}
	cmd := exec.Command("go", append([]string{"list", "-deps"}, pkgs...)...)
	cmd.Dir = filepath.Join("..", "..")
	out, err := cmd.CombinedOutput()
	if err != nil {
		t.Fatalf("go list: %v\n%s", err, out)
	}
	forbidden := []string{"net", "net/http", "crypto/tls", "net/rpc", "net/smtp"}
	for _, dep := range strings.Fields(string(out)) {
		if slices.Contains(forbidden, dep) || strings.Contains(dep, "azure-sdk-for-go") {
			t.Errorf("network package %s is reachable from the Lint path", dep)
		}
	}
}

// TestSecretValuesNeverPrinted plants secrets and checks no output field
// carries them (Suite PRD L-05).
func TestSecretValuesNeverPrinted(t *testing.T) {
	cat, defs := load(t)
	secret := "Q2xhc3NpZmllZEtleVZhbHVlMTIzNDU2Nzg5MA"
	fsys := fstest.MapFS{
		"src/settings.py": {Data: []byte(fmt.Sprintf("SEARCH_API_KEY = %q\nconn = \"AccountKey=%s==\"\n", secret, secret))},
	}
	rep, err := Run(context.Background(), fsys, cat, defs, Options{Profile: "prod", Packs: []string{"lint-security"}, Now: now})
	if err != nil {
		t.Fatal(err)
	}
	if count(rep, "FND-SEC-015") == 0 {
		t.Fatal("secret not detected")
	}
	for _, f := range rep.Findings {
		blob := fmt.Sprintf("%+v", f)
		if strings.Contains(blob, secret) {
			t.Fatalf("secret leaked in finding: %s", blob)
		}
	}
}

func TestInlineSuppressions(t *testing.T) {
	cat, defs := load(t)
	src := "client = AzureOpenAI(azure_endpoint=ep)  # foundry-doctor: ignore FND-APP-004 reason=\"sdk default ok\" owner=\"team\" expires=2027-01-31\n" +
		"# foundry-doctor: ignore FND-APP-004 reason=\"x\" owner=\"t\" expires=2026-01-01\nc2 = AzureOpenAI(azure_endpoint=ep)\n" +
		"# foundry-doctor: ignore FND-APP-004\nc3 = AzureOpenAI(azure_endpoint=ep)\n"
	fsys := fstest.MapFS{"a.py": {Data: []byte(src)}}
	rep, err := Run(context.Background(), fsys, cat, defs, Options{Profile: "prod", Packs: []string{"lint-app"}, Selectors: []string{"FND-APP-004"}, Now: now, InlineSuppressions: true})
	if err != nil {
		t.Fatal(err)
	}
	var suppressed, active, expired, invalid int
	for _, f := range rep.Findings {
		switch {
		case f.RuleID == "FND-APP-004" && f.Suppressed != nil:
			suppressed++
		case f.RuleID == "FND-APP-004":
			active++
		case strings.Contains(f.RuleID, "EXPIRED"):
			expired++
		case strings.Contains(f.RuleID, "INVALID"):
			invalid++
		}
	}
	if suppressed != 1 || active != 2 || expired != 1 || invalid != 1 {
		t.Fatalf("suppressed=%d active=%d expired=%d invalid=%d; want 1,2,1,1", suppressed, active, expired, invalid)
	}
}

// TestFingerprintStableWhenLinesMove covers Suite PRD L-04.
func TestFingerprintStableWhenLinesMove(t *testing.T) {
	cat, defs := load(t)
	a := fstest.MapFS{"a.py": {Data: []byte("x = 1\nclient = AzureOpenAI(azure_endpoint=ep)\n")}}
	b := fstest.MapFS{"a.py": {Data: []byte("x = 1\n\n\n\nclient = AzureOpenAI(azure_endpoint=ep)\n")}}
	fp := func(fsys fstest.MapFS) []string {
		rep, err := Run(context.Background(), fsys, cat, defs, Options{Profile: "prod", Packs: []string{"lint-app"}, Selectors: []string{"FND-APP-004"}, Now: now})
		if err != nil {
			t.Fatal(err)
		}
		var out []string
		for _, f := range rep.Findings {
			out = append(out, f.Fingerprint)
		}
		return out
	}
	if x, y := fp(a), fp(b); len(x) != 1 || !slices.Equal(x, y) {
		t.Fatalf("fingerprints changed when the line moved: %v vs %v", x, y)
	}
	two := fstest.MapFS{"a.py": {Data: []byte("c = AzureOpenAI(azure_endpoint=ep)\nc = AzureOpenAI(azure_endpoint=ep)\n")}}
	if got := fp(two); len(got) != 2 || got[0] == got[1] {
		t.Fatalf("identical matches must have distinct fingerprints (occurrence index): %v", got)
	}
}

func TestUnknownPackAndDefaults(t *testing.T) {
	cat, defs := load(t)
	if _, err := Run(context.Background(), fstest.MapFS{}, cat, defs, Options{Profile: "prod", Packs: []string{"lint-nope"}}); err == nil {
		t.Fatal("unknown pack must fail")
	}
	rep, err := Run(context.Background(), fstest.MapFS{}, cat, defs, Options{Profile: "dev"})
	if err != nil {
		t.Fatal(err)
	}
	want := []string{"lint-app", "lint-preview", "lint-security"}
	if !slices.Equal(rep.Packs, want) {
		t.Fatalf("default lint packs = %v, want %v", rep.Packs, want)
	}
}

// BenchmarkLint5000 measures Suite PRD L-08 (5,000 files under 10 s).
func BenchmarkLint5000(b *testing.B) {
	rs, _ := catalog.Load(context.Background(), ruledata.FS, ruledata.Root)
	defs, _ := catalog.LoadPackDefs(ruledata.FS, ruledata.PackDefinitions)
	fsys := fstest.MapFS{}
	for i := range 5000 {
		fsys[fmt.Sprintf("src/pkg%d/mod%d.py", i%50, i)] = &fstest.MapFile{Data: []byte(strings.Repeat("import os\nx = compute(1, 2)\n", 40) +
			"client = AzureOpenAI(azure_endpoint=ep, timeout=30)\nresp = client.chat.completions.create(model=d, messages=m, max_tokens=10)\n")}
	}
	var packs []string
	for _, d := range defs {
		if d.Product == catalog.ProductLint {
			packs = append(packs, d.ID)
		}
	}
	b.ResetTimer()
	for range b.N {
		if _, err := Run(context.Background(), fsys, rs, defs, Options{Profile: "prod", Packs: packs, Now: now}); err != nil {
			b.Fatal(err)
		}
	}
}
