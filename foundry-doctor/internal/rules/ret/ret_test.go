package ret

import (
	"context"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func setup(t *testing.T, files map[string]string) string {
	dir := t.TempDir()
	for k, v := range files {
		p := filepath.Join(dir, k)
		os.MkdirAll(filepath.Dir(p), 0o755)
		os.WriteFile(p, []byte(v), 0o644)
	}
	return dir
}

const th = "k: 5\nminimum:\n  recall: 0.8\n  ndcg: 0.7\n"

func res(recall string) string {
	return `{"schemaVersion":"retrieval-results-v1","index":"docs","generatedAt":"2026-12-20T00:00:00Z","metrics":{"5":{"precision":0.5,"recall":` + recall + `,"f1":0.6,"mrr":0.7,"ndcg":0.75,"hitRate":0.9}}}`
}

func eval(t *testing.T, files map[string]string) (int, string) {
	r := RegisterWith(Providers{Root: setup(t, files)})[0]
	out, err := r.Evaluate(context.Background(), nil)
	if err != nil {
		t.Fatal(err)
	}
	if out.Skipped != nil {
		return -1, out.Skipped.Reason
	}
	ev := ""
	if len(out.Findings) > 0 {
		ev = out.Findings[0].Evidence
	}
	return len(out.Findings), ev
}

func TestRET006(t *testing.T) {
	if n, ev := eval(t, map[string]string{DefaultThresholds: th, DefaultResults: res("0.6")}); n != 1 || !strings.Contains(ev, "recall@5 0.600 < 0.800") {
		t.Fatalf("positive: n=%d %q", n, ev)
	}
	if n, _ := eval(t, map[string]string{DefaultThresholds: th, DefaultResults: res("0.9")}); n != 0 {
		t.Fatalf("negative: n=%d", n)
	}
	if n, r := eval(t, map[string]string{DefaultThresholds: th}); n != -1 || !strings.Contains(r, "input-unavailable") {
		t.Fatalf("missing results must skip as input-unavailable: %d %q", n, r)
	}
	if n, r := eval(t, map[string]string{}); n != -1 || !strings.HasPrefix(r, "not-applicable") {
		t.Fatalf("no thresholds must be not-applicable: %d %q", n, r)
	}
	if n, r := eval(t, map[string]string{DefaultThresholds: "k: 3\n", DefaultResults: res("0.9")}); n != -1 || !strings.Contains(r, "k=3") {
		t.Fatalf("missing k must skip: %d %q", n, r)
	}
}
