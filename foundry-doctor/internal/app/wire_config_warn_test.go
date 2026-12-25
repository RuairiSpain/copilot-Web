package app

import (
	"bytes"
	"context"
	"slices"
	"strings"
	"testing"
)

func resolveWarnings(t *testing.T, cfg string) string {
	t.Helper()
	dir := t.TempDir()
	if cfg != "" {
		writeFile(t, dir, RepoConfigPath, cfg)
	}
	var buf bytes.Buffer
	c := configAdapter{getenv: func(string) string { return "" }, stderr: &buf}
	if _, err := c.Resolve(context.Background(), ConfigRequest{Dir: dir}); err != nil {
		t.Fatalf("resolve: %v", err)
	}
	return buf.String()
}

func TestConfigWarnings(t *testing.T) {
	t.Parallel()
	tests := []struct {
		name string
		cfg  string
		want []string
		not  []string
	}{
		{"no config", "", nil, []string{"psrule", "rules.packs"}},
		{"psrule auto is silent", "version: 1\nadvanced:\n  psrule:\n    enabled: auto\n", nil, []string{"psrule"}},
		{"psrule false is silent", "version: 1\nadvanced:\n  psrule:\n    enabled: false\n", nil, []string{"psrule"}},
		{"psrule true warns", "version: 1\nadvanced:\n  psrule:\n    enabled: true\n", []string{"advanced.psrule.enabled is true", "not available"}, []string{"rules.packs"}},
		{"default pack is silent", "version: 1\nrules:\n  packs: [foundry-core]\n", nil, []string{"rules.packs"}},
		{"packs are applied, not warned about", "version: 1\nrules:\n  packs: [foundry-core, foundry-iq]\n", nil, []string{"rules.packs", "psrule"}},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			t.Parallel()
			got := resolveWarnings(t, tt.cfg)
			for _, w := range tt.want {
				if !strings.Contains(got, w) {
					t.Errorf("missing %q in %q", w, got)
				}
			}
			for _, n := range tt.not {
				if strings.Contains(got, n) {
					t.Errorf("unexpected %q in %q", n, got)
				}
			}
		})
	}
}

func TestDoctorPacks(t *testing.T) {
	t.Parallel()
	cat := &lazyCatalog{}
	ctx := t.Context()
	def, err := cat.doctor(ctx, nil)
	if err != nil {
		t.Fatal(err)
	}
	all, _ := cat.get(ctx)
	v1 := 0
	for _, r := range all {
		if slices.Contains(r.Packs, "foundry-core") {
			v1++
		}
	}
	if len(def) != v1 {
		t.Fatalf("default packs select %d rules, want every foundry-core rule (%d)", len(def), v1)
	}
	for _, r := range def {
		if r.Product != "doctor" {
			t.Fatalf("%s: non-doctor rule selected", r.ID)
		}
	}
	if _, err := cat.doctor(ctx, []string{"foundry-core", "no-such-pack"}); err == nil || ExitCodeForError(err) != ExitUnavailable {
		t.Fatalf("unknown pack: err = %v, want usage error", err)
	}
	iq, err := cat.doctor(ctx, []string{"foundry-iq", "lint-preview"})
	if err != nil {
		t.Fatal(err)
	}
	for _, r := range iq {
		if !slices.Contains(r.Packs, "foundry-iq") {
			t.Fatalf("%s selected without foundry-iq", r.ID)
		}
	}
}
