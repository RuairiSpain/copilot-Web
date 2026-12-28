package app

import (
	"bytes"
	"io"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

// fixRepo is a repository with one FND-HOST-010 finding that has a safe fix.
func fixRepo(t *testing.T, extra map[string]string) string {
	t.Helper()
	dir := t.TempDir()
	files := map[string]string{"Dockerfile": "FROM python:3.12-slim\nCOPY . /app\n"}
	for k, v := range extra {
		files[k] = v
	}
	for name, body := range files {
		p := filepath.Join(dir, filepath.FromSlash(name))
		if err := os.MkdirAll(filepath.Dir(p), 0o755); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(p, []byte(body), 0o644); err != nil {
			t.Fatal(err)
		}
	}
	return dir
}

func runFix(t *testing.T, req FixRequest) (int, string, error) {
	t.Helper()
	var out bytes.Buffer
	req.Packs = []string{"lint-isolation"}
	req.Rules = []string{"FND-HOST-010"}
	req.Now = time.Date(2026, 12, 28, 0, 0, 0, 0, time.UTC)
	if req.Getenv == nil {
		req.Getenv = func(string) string { return "" }
	}
	code, err := Fix(t.Context(), NewServices(io.Discard, Options{}), req, &out)
	return code, out.String(), err
}

func TestFixHonoursSuppressionsFile(t *testing.T) {
	dir := fixRepo(t, nil)
	code, out, err := runFix(t, FixRequest{LintRequest: LintRequest{Dir: dir}})
	if err != nil || code != ExitOK || !strings.Contains(out, "PYTHONNOUSERSITE") {
		t.Fatalf("without suppression want a patch, got code %d err %v:\n%s", code, err, out)
	}

	sup := "version: 1\nentries:\n  - ruleId: FND-HOST-010\n    path: Dockerfile\n    reason: accepted for the base image\n    owner: platform\n    expires: \"2027-03-01\"\n"
	dir = fixRepo(t, map[string]string{".foundry-doctor/suppressions.yaml": sup})
	code, out, err = runFix(t, FixRequest{LintRequest: LintRequest{Dir: dir, Suppress: filepath.Join(dir, ".foundry-doctor", "suppressions.yaml")}})
	if err != nil || code != ExitOK || strings.Contains(out, "PYTHONNOUSERSITE") {
		t.Fatalf("a suppressed finding must not be fixed, got code %d err %v:\n%s", code, err, out)
	}
}

func TestFixApplyRefusals(t *testing.T) {
	ci := map[string]string{"CI": "true", "TF_BUILD": "True", "GITHUB_ACTIONS": "true", "BUILD_BUILDID": "42"}
	for k, v := range ci {
		t.Run("ci "+k, func(t *testing.T) {
			code, _, err := runFix(t, FixRequest{LintRequest: LintRequest{Dir: fixRepo(t, nil)}, Apply: true, Yes: true,
				Getenv: func(n string) string {
					if n == k {
						return v
					}
					return ""
				}})
			if err == nil || code != ExitUnavailable {
				t.Fatalf("want refusal under %s, got code %d err %v", k, code, err)
			}
		})
	}
	t.Run("no git", func(t *testing.T) {
		dir := fixRepo(t, nil) // a temporary directory, not a git repository
		code, _, err := runFix(t, FixRequest{LintRequest: LintRequest{Dir: dir}, Apply: true, Yes: true})
		if err == nil || code != ExitUnavailable || !strings.Contains(err.Error(), "cannot check for uncommitted changes") {
			t.Fatalf("want refusal without git, got code %d err %v", code, err)
		}
		if b, _ := os.ReadFile(filepath.Join(dir, "Dockerfile")); strings.Contains(string(b), "PYTHONNOUSERSITE") {
			t.Fatal("file was edited despite the refusal")
		}
	})
}
