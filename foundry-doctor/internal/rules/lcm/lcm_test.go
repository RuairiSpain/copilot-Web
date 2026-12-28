package lcm

import (
	"context"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/ruairispain/copilot-web/foundry-doctor/pkg/sdk"
)

type model []sdk.ARMResource

func (m model) Resources() []sdk.ARMResource { return m }

func dep(name, sku string, props map[string]any) sdk.ARMResource {
	return sdk.ARMResource{Type: typeDeployment, Name: "acct/" + name, SKUName: sku, SKU: map[string]any{"name": sku}, Properties: props}
}

func modelProps(version string, extra map[string]any) map[string]any {
	p := map[string]any{"model": map[string]any{"format": "OpenAI", "name": "gpt-x", "version": version}}
	for k, v := range extra {
		p[k] = v
	}
	return p
}

func repo(t *testing.T, files map[string]string) string {
	t.Helper()
	dir := t.TempDir()
	for k, v := range files {
		p := filepath.Join(dir, filepath.FromSlash(k))
		if err := os.MkdirAll(filepath.Dir(p), 0o755); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(p, []byte(v), 0o644); err != nil {
			t.Fatal(err)
		}
	}
	return dir
}

func run(t *testing.T, id string, p Providers, in *sdk.Input) sdk.Result {
	t.Helper()
	for _, r := range RegisterWith(p) {
		if r.ID() == id {
			out, err := r.Evaluate(context.Background(), in)
			if err != nil {
				t.Fatal(err)
			}
			return out
		}
	}
	t.Fatalf("rule %s not registered", id)
	return sdk.Result{}
}

// want: >0 findings count, 0 pass, -1 skip whose reason contains skip.
func check(t *testing.T, out sdk.Result, want int, skip string) {
	t.Helper()
	switch {
	case want < 0:
		if out.Skipped == nil || !strings.Contains(out.Skipped.Reason, skip) {
			t.Fatalf("want skip containing %q, got %+v", skip, out)
		}
	case out.Skipped != nil:
		t.Fatalf("want %d findings, got skip %q", want, out.Skipped.Reason)
	case len(out.Findings) != want:
		t.Fatalf("want %d findings, got %d: %+v", want, len(out.Findings), out.Findings)
	}
}

func TestLCM004PreviewVersion(t *testing.T) {
	cases := []struct {
		name string
		m    model
		want int
		skip string
	}{
		{"preview version", model{dep("chat", "GlobalStandard", modelProps("2025-01-01-preview", nil))}, 1, ""},
		{"GA version", model{dep("chat", "GlobalStandard", modelProps("2025-04-14", nil))}, 0, ""},
		{"expression version", model{dep("chat", "GlobalStandard", modelProps("[parameters('v')]", nil))}, -1, "uncertain"},
		{"no deployments", model{{Type: "Microsoft.Storage/storageAccounts", Name: "st"}}, -1, sdk.SkipNotApplicable},
		{"not deployed", model{func() sdk.ARMResource {
			r := dep("chat", "GlobalStandard", modelProps("1-preview", nil))
			r.Conditional, r.Condition = true, "false"
			return r
		}()}, -1, sdk.SkipNotApplicable},
	}
	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			check(t, run(t, "FND-LCM-004", Providers{}, &sdk.Input{ARM: c.m}), c.want, c.skip)
		})
	}
}

func TestLCM004Evidence(t *testing.T) {
	out := run(t, "FND-LCM-004", Providers{}, &sdk.Input{ARM: model{dep("chat", "GlobalStandard", modelProps("2025-01-01-preview", nil))}})
	f := out.Findings[0]
	if f.Resource.Name != "acct/chat" || f.Key != "model-version" || !strings.Contains(f.Evidence, "2025-01-01-preview") {
		t.Fatalf("unexpected finding %+v", f)
	}
}

func TestLCM002Runbook(t *testing.T) {
	pinned := model{dep("chat", "GlobalStandard", modelProps("1", map[string]any{"versionUpgradeOption": "NoAutoUpgrade"}))}
	auto := model{dep("chat", "GlobalStandard", modelProps("1", map[string]any{"versionUpgradeOption": "OnceNewDefaultVersionAvailable"}))}
	cases := []struct {
		name  string
		m     model
		files map[string]string
		root  bool
		want  int
		skip  string
	}{
		{"pinned without runbook", pinned, map[string]string{"README.md": "x"}, true, 1, ""},
		{"pinned with runbook", pinned, map[string]string{"docs/runbooks/model-upgrade-gpt.md": "# plan"}, true, 0, ""},
		{"runbook directory, other file", pinned, map[string]string{"docs/runbooks/incident.md": "x"}, true, 1, ""},
		{"auto upgrade", auto, nil, true, 0, ""},
		{"option absent", model{dep("chat", "GlobalStandard", modelProps("1", nil))}, nil, true, 0, ""},
		{"expression option", model{dep("chat", "GlobalStandard", modelProps("1", map[string]any{"versionUpgradeOption": "[parameters('o')]"}))}, nil, true, -1, "uncertain"},
		{"repository unknown", pinned, nil, false, -1, sdk.SkipInputUnavailable},
	}
	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			p := Providers{}
			if c.root {
				p.Root = repo(t, c.files)
			}
			check(t, run(t, "FND-LCM-002", p, &sdk.Input{ARM: c.m}), c.want, c.skip)
		})
	}
}

func TestLCM003Replacement(t *testing.T) {
	ptu := model{dep("chat-ptu", "GlobalProvisionedManaged", modelProps("1", nil)), dep("chat", "GlobalStandard", modelProps("1", nil))}
	cases := []struct {
		name  string
		m     model
		files map[string]string
		root  bool
		want  int
		skip  string
	}{
		{"no lifecycle file", ptu, nil, true, 1, ""},
		{"replacement recorded", ptu, map[string]string{LifecycleFile: "models:\n  - deployment: chat-ptu\n    replacement: gpt-y\n"}, true, 0, ""},
		{"entry without replacement", ptu, map[string]string{LifecycleFile: "models:\n  - deployment: chat-ptu\n    retirement: 2027-01-01\n"}, true, 1, ""},
		{"other deployment recorded", ptu, map[string]string{LifecycleFile: "models:\n  - deployment: other\n    replacement: gpt-y\n"}, true, 1, ""},
		{"regional and data zone PTU", model{dep("a", "ProvisionedManaged", nil), dep("b", "DataZoneProvisionedManaged", nil)}, nil, true, 2, ""},
		{"standard only", model{dep("chat", "GlobalStandard", nil)}, nil, true, 0, ""},
		{"invalid YAML", ptu, map[string]string{LifecycleFile: "models: [\n"}, true, -1, "not valid YAML"},
		{"repository unknown", ptu, nil, false, -1, sdk.SkipInputUnavailable},
		{"sku expression", model{{Type: typeDeployment, Name: "acct/x", SKU: map[string]any{"name": "[parameters('sku')]"}}}, nil, true, -1, "uncertain"},
	}
	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			p := Providers{}
			if c.root {
				p.Root = repo(t, c.files)
			}
			check(t, run(t, "FND-LCM-003", p, &sdk.Input{ARM: c.m}), c.want, c.skip)
		})
	}
}

func TestNoARM(t *testing.T) {
	for _, r := range RegisterWith(Providers{}) {
		out, err := r.Evaluate(context.Background(), &sdk.Input{})
		if err != nil || out.Skipped == nil || !strings.Contains(out.Skipped.Reason, sdk.SkipInputUnavailable) {
			t.Fatalf("%s: want input-unavailable skip, got %+v %v", r.ID(), out, err)
		}
	}
}

func TestCancelled(t *testing.T) {
	ctx, cancel := context.WithCancel(context.Background())
	cancel()
	for _, r := range RegisterWith(Providers{}) {
		if _, err := r.Evaluate(ctx, &sdk.Input{}); err == nil {
			t.Fatalf("%s: want error on cancelled context", r.ID())
		}
	}
}
