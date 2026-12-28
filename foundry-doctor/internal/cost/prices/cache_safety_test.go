package prices

import (
	"context"
	"errors"
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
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

// A file under MaxCacheBytes can hold millions of empty records. The count is bounded while decoding.
func TestLoadCacheBoundsRecordCountWhileDecoding(t *testing.T) {
	dir := t.TempDir()
	path := filepath.Join(dir, "many.json")
	var b strings.Builder
	b.WriteString(`{"version":1,"records":[`)
	for i := 0; i <= MaxCacheRecords; i++ {
		if i > 0 {
			b.WriteByte(',')
		}
		b.WriteString(`{}`)
	}
	b.WriteString(`]}`)
	if b.Len() >= MaxCacheBytes {
		t.Fatalf("the fixture must stay under the byte limit, got %d bytes", b.Len())
	}
	if err := os.WriteFile(path, []byte(b.String()), 0o600); err != nil {
		t.Fatal(err)
	}
	if _, err := LoadCache(path); !errors.Is(err, ErrCacheTooLarge) {
		t.Fatalf("a cache with more than %d records must be refused, got %v", MaxCacheRecords, err)
	}
}

func TestLoadCacheDecodesDocumentShapes(t *testing.T) {
	dir := t.TempDir()
	write := func(name, body string) string {
		p := filepath.Join(dir, name)
		if err := os.WriteFile(p, []byte(body), 0o600); err != nil {
			t.Fatal(err)
		}
		return p
	}
	ok := write("ok.json", fmt.Sprintf(`{"version":%d,"unknown":{"a":[1,2]},"records":[{"query":{"serviceName":"s","region":"r","meterName":"m"},"unitPrice":2.5}]}`, cacheVersion))
	c, err := LoadCache(ok)
	if err != nil || len(c.Records) != 1 || c.Records[0].UnitPrice != 2.5 {
		t.Fatalf("a valid cache must decode with unknown keys skipped: %+v %v", c, err)
	}
	if c, err := LoadCache(write("null.json", `{"version":1,"records":null}`)); err != nil || len(c.Records) != 0 {
		t.Fatalf("null records is an empty cache: %+v %v", c, err)
	}
	if c, err := LoadCache(write("old.json", `{"version":0,"records":[{}]}`)); err != nil || len(c.Records) != 0 {
		t.Fatalf("another version is an empty cache: %+v %v", c, err)
	}
	for name, body := range map[string]string{
		"array":     `[1]`,
		"truncated": `{"version":1,"records":[{}`,
		"trailing":  `{"version":1} {}`,
		"records":   `{"version":1,"records":{}}`,
		"empty":     ``,
	} {
		if _, err := LoadCache(write(name+".json", body)); err == nil {
			t.Errorf("%s: a malformed cache must be refused", name)
		}
	}
}

// SaveCache refuses a file LoadCache would refuse, and an online refresh does not replace an oversized cache with
// a cache of a single record.
func TestOversizedCacheIsPreservedByOnlineRefresh(t *testing.T) {
	dir := t.TempDir()
	path := filepath.Join(dir, "prices.json")
	f, err := os.Create(path)
	if err != nil {
		t.Fatal(err)
	}
	if err := f.Truncate(MaxCacheBytes + 1); err != nil {
		t.Fatal(err)
	}
	_ = f.Close()
	if err := SaveCache(filepath.Join(dir, "huge.json"), Cache{Records: make([]Record, MaxCacheRecords+1)}); !errors.Is(err, ErrCacheTooLarge) {
		t.Fatalf("SaveCache must refuse a cache LoadCache would refuse, got %v", err)
	}
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		_, _ = w.Write([]byte(`{"Items":[{"currencyCode":"USD","unitPrice":1,"armRegionName":"eastus","productName":"Azure AI Search","skuName":"Standard S1","meterName":"Standard S1 Unit","serviceName":"Azure Cognitive Search","unitOfMeasure":"1 Hour","effectiveStartDate":"2025-10-01T00:00:00Z","type":"Consumption"}]}`))
	}))
	defer srv.Close()
	c := Client{BaseURL: srv.URL, HTTP: srv.Client(), Now: func() time.Time { return time.Date(2026, 10, 4, 0, 0, 0, 0, time.UTC) }}
	q := Query{ServiceName: "Azure Cognitive Search", ProductName: "Azure AI Search", Region: "eastus", MeterName: "Standard S1 Unit", RequireHourly: true}
	rec, usedCache, err := Resolve(context.Background(), c, path, false, q)
	if err != nil || usedCache {
		t.Fatalf("the live lookup must still work: %v used=%v", err, usedCache)
	}
	if !strings.Contains(rec.Notice, "price cache not written") {
		t.Fatalf("the notice must say the cache was not written: %q", rec.Notice)
	}
	if fi, err := os.Stat(path); err != nil || fi.Size() != MaxCacheBytes+1 {
		t.Fatalf("the oversized cache must be left as it was: %v %v", fi, err)
	}
}
