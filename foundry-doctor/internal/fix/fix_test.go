package fix

import (
	"context"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"testing"
	"testing/fstest"
	"time"

	"github.com/ruairispain/copilot-web/foundry-doctor/internal/catalog"
	"github.com/ruairispain/copilot-web/foundry-doctor/internal/lint"
	ruledata "github.com/ruairispain/copilot-web/foundry-doctor/rules"
)

func TestSafeFixesProduceAGitApplicablePatch(t *testing.T) {
	rs, _ := catalog.Load(context.Background(), ruledata.FS, ruledata.Root)
	defs, _ := catalog.LoadPackDefs(ruledata.FS, ruledata.PackDefinitions)
	files := map[string]string{
		"Dockerfile":      "FROM python:3.12-slim\nCOPY . /app\n",
		".env.production": "A=1\nOTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT=true\n",
		"app.py":          "client = AzureOpenAI(azure_endpoint=ep)\n",
	}
	fsys := fstest.MapFS{}
	dir := t.TempDir()
	for k, v := range files {
		fsys[k] = &fstest.MapFile{Data: []byte(v)}
		if err := os.WriteFile(filepath.Join(dir, k), []byte(v), 0o644); err != nil {
			t.Fatal(err)
		}
	}
	rep, err := lint.Run(context.Background(), fsys, rs, defs, lint.Options{Profile: "prod",
		Packs: []string{"lint-isolation", "lint-observability", "lint-app"}, Now: time.Now()})
	if err != nil {
		t.Fatal(err)
	}
	plan, err := Build(fsys, rep.Findings, rs, nil)
	if err != nil {
		t.Fatal(err)
	}
	if len(plan.Edits) != 2 {
		t.Fatalf("edits = %d, want 2 (Dockerfile, .env.production); skipped %v", len(plan.Edits), plan.Skipped)
	}
	diff := string(plan.Diff())
	for _, want := range []string{"+ENV PYTHONNOUSERSITE=1", "+OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT=false", "-OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT=true"} {
		if !strings.Contains(diff, want) {
			t.Errorf("diff lacks %q:\n%s", want, diff)
		}
	}
	if strings.Contains(diff, "app.py") {
		t.Error("APP-004 has no mechanical fix and must not be edited")
	}
	if _, err := exec.LookPath("git"); err == nil {
		if err := os.WriteFile(filepath.Join(dir, "fix.patch"), plan.Diff(), 0o644); err != nil {
			t.Fatal(err)
		}
		cmd := exec.Command("git", "apply", "--check", "fix.patch")
		cmd.Dir = dir
		if out, err := cmd.CombinedOutput(); err != nil {
			t.Fatalf("git apply --check: %v\n%s\n%s", err, out, diff)
		}
	}
}

func TestUnsafePathsAndGeneratedFiles(t *testing.T) {
	if err := safePath("../x"); err == nil {
		t.Fatal("parent path must be refused")
	}
	if !generated([]byte(`{"$schema": "https://schema.management.azure.com/schemas/2019-04-01/deploymentTemplate.json#"}`)) {
		t.Fatal("compiled ARM must count as generated")
	}
}
