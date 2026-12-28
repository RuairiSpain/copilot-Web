package prices

import (
	"errors"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

// The cache normally lives in the scanned project, so LoadCache reads it once through one handle and refuses
// anything but a regular file within MaxCacheBytes.
func TestLoadCacheRefusesUnsafeFiles(t *testing.T) {
	dir := t.TempDir()
	good := filepath.Join(dir, "good.json")
	if err := os.WriteFile(good, []byte(`{"version":1}`), 0o600); err != nil {
		t.Fatal(err)
	}
	if _, err := LoadCache(good); err != nil {
		t.Fatalf("a regular cache must load: %v", err)
	}
	if _, err := LoadCache(filepath.Join(dir, "absent.json")); !errors.Is(err, os.ErrNotExist) {
		t.Fatalf("a missing cache must be ErrNotExist, got %v", err)
	}
	if _, err := LoadCache(dir); err == nil || !strings.Contains(err.Error(), "not a regular file") {
		t.Fatalf("a directory must be refused, got %v", err)
	}
	link := filepath.Join(dir, "link.json")
	if err := os.Symlink(good, link); err == nil {
		if _, err := LoadCache(link); err == nil || !strings.Contains(err.Error(), "not a regular file") {
			t.Fatalf("a symbolic link must be refused, got %v", err)
		}
	}
	big := filepath.Join(dir, "big.json")
	f, err := os.Create(big)
	if err != nil {
		t.Fatal(err)
	}
	if err := f.Truncate(MaxCacheBytes + 1); err != nil {
		t.Fatal(err)
	}
	_ = f.Close()
	if _, err := LoadCache(big); err == nil || !strings.Contains(err.Error(), "larger than") {
		t.Fatalf("an oversize cache must be refused while reading, got %v", err)
	}
}
