package app

import (
	"context"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	costengine "github.com/ruairispain/copilot-web/foundry-doctor/internal/cost"
	"github.com/ruairispain/copilot-web/foundry-doctor/pkg/sdk"
)

type priceARM []sdk.ARMResource

func (m priceARM) Resources() []sdk.ARMResource { return m }

// The COST-004 estimate must read the cache the `cost` command writes for the same project directory,
// not a cache relative to the process working directory.
func TestPriceCachePathFollowsProjectDir(t *testing.T) {
	dir := filepath.Join("some", "project")
	want := filepath.Join(dir, ".foundry-doctor", "cache", "prices.json")
	if got := priceCachePath(dir); got != want {
		t.Fatalf("priceCachePath(%q) = %q, want %q", dir, got, want)
	}
	req := CostRequest{Dir: dir}
	if err := req.Validate(); err != nil {
		t.Fatal(err)
	}
	if req.PriceCache != priceCachePath(dir) {
		t.Fatalf("cost command cache %q differs from the COST-004 cache %q", req.PriceCache, priceCachePath(dir))
	}
}

// End to end through the registration in builtinRules: only the project cache is populated, the process
// working directory has none, and COST-004 must still report the estimate.
func TestCost004UsesProjectCacheFromAnotherWorkingDirectory(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		_, _ = w.Write([]byte(`{"Items":[{"currencyCode":"USD","tierMinimumUnits":0,"unitPrice":0.336,"armRegionName":"eastus","productName":"Azure AI Search","meterName":"Standard S1 Unit","serviceName":"Azure Cognitive Search","unitOfMeasure":"1 Hour","effectiveStartDate":"2025-10-01T00:00:00Z","type":"Consumption","isPrimaryMeterRegion":true}]}`))
	}))
	defer srv.Close()
	project := t.TempDir()
	arm := priceARM{
		{Type: "Microsoft.CognitiveServices/accounts/projects", Name: "acct/p"},
		{Type: "Microsoft.Search/searchServices", Name: "search", Region: "eastus", SKUName: "standard",
			Properties: map[string]any{"replicaCount": float64(2), "partitionCount": float64(1)}},
	}
	cache := priceCachePath(project)
	if err := os.MkdirAll(filepath.Dir(cache), 0o755); err != nil {
		t.Fatal(err)
	}
	if _, err := (costengine.Engine{}).Estimate(context.Background(), costengine.Request{
		Environments:   []costengine.Environment{{Name: "plan", Profile: "foundry-prod", ARM: arm}},
		PriceCachePath: cache, BaseURL: srv.URL, HTTPClient: srv.Client(),
		Now: func() time.Time { return time.Date(2026, 10, 4, 0, 0, 0, 0, time.UTC) },
	}); err != nil {
		t.Fatal(err)
	}
	srv.Close()

	cwd := t.TempDir() // a working directory with no cache of its own
	t.Chdir(cwd)
	rs, cleanup := builtinRules(RunInput{Source: Source{Dir: project}})
	defer cleanup()
	for _, r := range rs {
		if r.ID() != "FND-COST-004" {
			continue
		}
		got, err := r.Evaluate(context.Background(), &sdk.Input{Profile: "foundry-prod", ARM: arm})
		if err != nil {
			t.Fatal(err)
		}
		if got.Skipped != nil || len(got.Findings) == 0 || !strings.Contains(got.Findings[0].Evidence, "490.56 USD per month") {
			t.Fatalf("COST-004 did not use the project cache: %+v", got)
		}
		return
	}
	t.Fatal("FND-COST-004 is not registered")
}
