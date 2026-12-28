// Package ret implements FND-RET-006: the latest Retrieval Lab result is below
// the thresholds. It reads two repository files (data-access level L0): the
// Retrieval Lab result (metrics and query IDs only, Suite PRD RL-04) and the
// thresholds file. It never reads query text or document content.
package ret

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"io/fs"
	"os"
	"path/filepath"
	"slices"
	"sort"
	"strconv"
	"strings"

	"go.yaml.in/yaml/v3"

	"github.com/ruairispain/copilot-web/foundry-doctor/pkg/sdk"
)

// Default repository paths (Suite PRD 6.2).
const (
	DefaultResults    = ".foundry-doctor/retrieval/latest.json"
	DefaultThresholds = "golden/thresholds.yaml"
	maxBytes          = 4 << 20
)

// Providers locate the files.
type Providers struct {
	Root       string
	Results    string
	Thresholds string
}

// RegisterWith returns the rule.
func RegisterWith(p Providers) []sdk.Rule {
	if p.Results == "" {
		p.Results = DefaultResults
	}
	if p.Thresholds == "" {
		p.Thresholds = DefaultThresholds
	}
	return []sdk.Rule{rule006{p}}
}

type rule006 struct{ p Providers }

func (rule006) ID() string { return "FND-RET-006" }

var metricNames = []string{"precision", "recall", "f1", "mrr", "ndcg", "hitRate"}

type result struct {
	SchemaVersion string                        `json:"schemaVersion"`
	Metrics       map[string]map[string]float64 `json:"metrics"`
	GeneratedAt   string                        `json:"generatedAt"`
	Index         *string                       `json:"index"`
}

type thresholds struct {
	K             int                `yaml:"k"`
	Minimum       map[string]float64 `yaml:"minimum"`
	MaxRegression float64            `yaml:"maxRegression"`
}

func read(root, rel string) ([]byte, error) {
	if root == "" {
		root = "."
	}
	r, err := os.OpenRoot(root)
	if err != nil {
		return nil, err
	}
	defer r.Close()
	f, err := r.Open(filepath.FromSlash(rel))
	if err != nil {
		return nil, err
	}
	defer f.Close()
	b, err := io.ReadAll(io.LimitReader(f, maxBytes+1))
	if err != nil {
		return nil, err
	}
	if len(b) > maxBytes {
		return nil, fmt.Errorf("%s exceeds %d bytes", rel, maxBytes)
	}
	return b, nil
}

func (r rule006) Evaluate(_ context.Context, _ *sdk.Input) (sdk.Result, error) {
	skip := func(reason, capability string) (sdk.Result, error) {
		return sdk.Result{Skipped: &sdk.Skip{Reason: reason, MissingCapability: capability}}, nil
	}
	tb, err := read(r.p.Root, r.p.Thresholds)
	if errors.Is(err, fs.ErrNotExist) {
		return skip(sdk.SkipNotApplicable+": no thresholds file "+r.p.Thresholds, "")
	}
	if err != nil {
		return skip(sdk.SkipInputUnavailable+": "+r.p.Thresholds, "retrieval thresholds")
	}
	var th thresholds
	dec := yaml.NewDecoder(strings.NewReader(string(tb)))
	dec.KnownFields(true)
	if err := dec.Decode(&th); err != nil {
		return skip(sdk.SkipInputUnavailable+": "+r.p.Thresholds+" is not a thresholds file", "retrieval thresholds")
	}
	if th.K == 0 {
		th.K = 5
	}
	rb, err := read(r.p.Root, r.p.Results)
	if errors.Is(err, fs.ErrNotExist) {
		return skip(sdk.SkipInputUnavailable+": no Retrieval Lab result at "+r.p.Results+" (run retrieval-lab run)", "retrieval-results")
	}
	if err != nil {
		return skip(sdk.SkipInputUnavailable+": "+r.p.Results, "retrieval-results")
	}
	var res result
	if err := json.Unmarshal(rb, &res); err != nil || res.SchemaVersion != "retrieval-results-v1" {
		return skip(sdk.SkipInputUnavailable+": "+r.p.Results+" is not a retrieval-results-v1 file", "retrieval-results")
	}
	k := strconv.Itoa(th.K)
	got, ok := res.Metrics[k]
	if !ok {
		return skip(sdk.SkipInputUnavailable+": the result has no metrics at k="+k, "retrieval-results at k="+k)
	}
	names := make([]string, 0, len(th.Minimum))
	for n := range th.Minimum {
		names = append(names, n)
	}
	sort.Strings(names)
	var fails []string
	for _, n := range names {
		if !slices.Contains(metricNames, n) {
			continue
		}
		if v := got[n]; v < th.Minimum[n] {
			fails = append(fails, fmt.Sprintf("%s@%s %.3f < %.3f", n, k, v, th.Minimum[n]))
		}
	}
	if len(fails) == 0 {
		return sdk.Result{}, nil
	}
	name := "retrieval"
	if res.Index != nil && *res.Index != "" {
		name = *res.Index
	}
	return sdk.Result{Findings: []sdk.Finding{{
		Resource: sdk.ResourceRef{Type: "retrieval-results", Name: name},
		Location: sdk.Location{File: filepath.ToSlash(r.p.Results)},
		Key:      "k" + k,
		Evidence: fmt.Sprintf("Retrieval Lab result (%s) below thresholds: %s", res.GeneratedAt, strings.Join(fails, "; ")),
	}}}, nil
}
