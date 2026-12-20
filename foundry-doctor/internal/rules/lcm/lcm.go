// Package lcm implements the model lifecycle rules that need only the compiled
// ARM model and repository files (data-access level L0):
//
//   - FND-LCM-002: a deployment pinned with versionUpgradeOption NoAutoUpgrade
//     and no model-upgrade runbook (docs/runbooks/model-upgrade*.md);
//   - FND-LCM-003: a provisioned-throughput deployment with no replacement in
//     .foundry-doctor/lifecycle.yaml;
//   - FND-LCM-004: a deployment whose model version is a preview version.
//
// A deployment whose relevant property is an unresolved ARM expression is
// uncertain, never a pass or a failure. Resources with a literal false
// condition are not deployed and are ignored.
package lcm

import (
	"context"
	"errors"
	"fmt"
	"io"
	"io/fs"
	"os"
	"path"
	"path/filepath"
	"slices"
	"strings"

	"go.yaml.in/yaml/v3"

	"github.com/ruairispain/copilot-web/foundry-doctor/internal/armexpr"
	"github.com/ruairispain/copilot-web/foundry-doctor/pkg/sdk"
)

const (
	typeDeployment = "Microsoft.CognitiveServices/accounts/deployments"
	// RunbookDir and RunbookPrefix locate the model-upgrade runbook (FND-LCM-002).
	RunbookDir    = "docs/runbooks"
	RunbookPrefix = "model-upgrade"
	// LifecycleFile is the lifecycle tracking file (Suite PRD 13.6).
	LifecycleFile = ".foundry-doctor/lifecycle.yaml"
	maxBytes      = 1 << 20
)

// provisionedSKUs are the reserved-throughput deployment SKU names
// (learn.microsoft.com, Foundry deployment types, "SKU name in code").
var provisionedSKUs = []string{"ProvisionedManaged", "GlobalProvisionedManaged", "DataZoneProvisionedManaged"}

// Providers locate repository files. Root is the repository (or project)
// directory; empty means the files cannot be read.
type Providers struct {
	Root string
}

// RegisterWith returns the three rules.
func RegisterWith(p Providers) []sdk.Rule {
	return []sdk.Rule{
		rule{id: "FND-LCM-002", fn: func(in *sdk.Input) sdk.Result { return eval002(in, p) }},
		rule{id: "FND-LCM-003", fn: func(in *sdk.Input) sdk.Result { return eval003(in, p) }},
		rule{id: "FND-LCM-004", fn: eval004},
	}
}

type rule struct {
	id string
	fn func(*sdk.Input) sdk.Result
}

func (r rule) ID() string { return r.id }

func (r rule) Evaluate(ctx context.Context, in *sdk.Input) (sdk.Result, error) {
	if err := ctx.Err(); err != nil {
		return sdk.Result{}, fmt.Errorf("%s: %w", r.id, err)
	}
	if in == nil || in.ARM == nil {
		return sdk.Result{Skipped: &sdk.Skip{Reason: sdk.SkipInputUnavailable + ": compiled ARM model unavailable"}}, nil
	}
	return r.fn(in), nil
}

// deployments returns the deployed model deployments in model order.
func deployments(in *sdk.Input) []sdk.ARMResource {
	var out []sdk.ARMResource
	for _, r := range in.ARM.Resources() {
		if !strings.EqualFold(r.Type, typeDeployment) {
			continue
		}
		if r.Conditional && strings.EqualFold(strings.TrimSpace(r.Condition), "false") {
			continue
		}
		out = append(out, r)
	}
	return out
}

type outcome struct {
	findings []sdk.Finding
	notes    []string
}

func (o *outcome) add(r sdk.ARMResource, key, evidence string) {
	o.findings = append(o.findings, sdk.Finding{
		Resource: sdk.ResourceRef{Type: typeDeployment, Name: armexpr.StripScope(r.Name)},
		Key:      key,
		Location: r.Location,
		Evidence: evidence,
	})
}

func (o *outcome) result(seen bool) sdk.Result {
	if len(o.findings) > 0 {
		return sdk.Result{Findings: o.findings}
	}
	if len(o.notes) > 0 {
		slices.Sort(o.notes)
		return sdk.Result{Skipped: &sdk.Skip{Reason: "uncertain: " + strings.Join(slices.Compact(o.notes), "; ")}}
	}
	if !seen {
		return sdk.Result{Skipped: &sdk.Skip{Reason: sdk.SkipNotApplicable + ": no model deployment in the compiled template"}}
	}
	return sdk.Result{}
}

// str reads a string at path from props. ok is false when the value is absent;
// expr is true when it is an unresolved ARM expression.
func str(props map[string]any, keys ...string) (v string, ok, expr bool) {
	var cur any = props
	for _, k := range keys {
		m, isMap := cur.(map[string]any)
		if !isMap {
			return "", false, false
		}
		cur, ok = m[k]
		if !ok {
			return "", false, false
		}
	}
	s, isStr := cur.(string)
	if !isStr {
		return "", false, false
	}
	if armexpr.IsExpression(s) {
		if lit, folded := armexpr.Fold(s); folded {
			return lit, true, false
		}
		return s, true, true
	}
	return s, true, false
}

func deploymentName(r sdk.ARMResource) string {
	n := armexpr.StripScope(r.Name)
	if i := strings.LastIndex(n, "/"); i >= 0 {
		return n[i+1:]
	}
	return n
}

func eval004(in *sdk.Input) sdk.Result {
	o := &outcome{}
	deps := deployments(in)
	for _, r := range deps {
		v, ok, expr := str(r.Properties, "model", "version")
		switch {
		case !ok:
			continue
		case expr:
			o.notes = append(o.notes, "model version of "+deploymentName(r)+" is an unresolved expression")
		case strings.Contains(strings.ToLower(v), "preview"):
			name, _, _ := str(r.Properties, "model", "name")
			o.add(r, "model-version", fmt.Sprintf("deployment %s uses preview model version %s of %s [ARM %s properties.model.version]", deploymentName(r), v, orUnknown(name), typeDeployment))
		}
	}
	return o.result(len(deps) > 0)
}

func eval002(in *sdk.Input, p Providers) sdk.Result {
	o := &outcome{}
	deps := deployments(in)
	var pinned []sdk.ARMResource
	for _, r := range deps {
		v, ok, expr := str(r.Properties, "versionUpgradeOption")
		switch {
		case !ok:
			continue
		case expr:
			o.notes = append(o.notes, "versionUpgradeOption of "+deploymentName(r)+" is an unresolved expression")
		case strings.EqualFold(v, "NoAutoUpgrade"):
			pinned = append(pinned, r)
		}
	}
	if len(pinned) > 0 {
		if p.Root == "" {
			return sdk.Result{Skipped: &sdk.Skip{Reason: sdk.SkipInputUnavailable + ": repository directory unknown; cannot look for " + RunbookDir + "/" + RunbookPrefix + "*.md"}}
		}
		found, err := hasRunbook(p.Root)
		if err != nil {
			return sdk.Result{Skipped: &sdk.Skip{Reason: sdk.SkipInputUnavailable + ": " + err.Error()}}
		}
		if !found {
			for _, r := range pinned {
				o.add(r, "versionUpgradeOption", fmt.Sprintf("deployment %s sets versionUpgradeOption NoAutoUpgrade and the repository has no %s/%s*.md", deploymentName(r), RunbookDir, RunbookPrefix))
			}
		}
	}
	return o.result(len(deps) > 0)
}

func hasRunbook(root string) (bool, error) {
	entries, err := os.ReadDir(filepath.Join(root, filepath.FromSlash(RunbookDir)))
	if errors.Is(err, fs.ErrNotExist) {
		return false, nil
	}
	if err != nil {
		return false, fmt.Errorf("read %s: %w", RunbookDir, err)
	}
	for _, e := range entries {
		n := strings.ToLower(e.Name())
		if e.Type().IsRegular() && strings.HasPrefix(n, RunbookPrefix) && path.Ext(n) == ".md" {
			return true, nil
		}
	}
	return false, nil
}

type lifecycle struct {
	Models []struct {
		Deployment  string `yaml:"deployment"`
		Replacement string `yaml:"replacement"`
	} `yaml:"models"`
}

func eval003(in *sdk.Input, p Providers) sdk.Result {
	o := &outcome{}
	deps := deployments(in)
	var ptu []sdk.ARMResource
	for _, r := range deps {
		sku := r.SKUName
		if sku == "" {
			if raw, ok := r.SKU["name"].(string); ok && armexpr.IsExpression(raw) {
				o.notes = append(o.notes, "sku.name of "+deploymentName(r)+" is an unresolved expression")
			}
			continue
		}
		if slices.ContainsFunc(provisionedSKUs, func(s string) bool { return strings.EqualFold(s, sku) }) {
			ptu = append(ptu, r)
		}
	}
	if len(ptu) > 0 {
		if p.Root == "" {
			return sdk.Result{Skipped: &sdk.Skip{Reason: sdk.SkipInputUnavailable + ": repository directory unknown; cannot read " + LifecycleFile}}
		}
		planned, err := replacements(p.Root)
		if err != nil {
			return sdk.Result{Skipped: &sdk.Skip{Reason: sdk.SkipInputUnavailable + ": " + err.Error()}}
		}
		for _, r := range ptu {
			if !planned[strings.ToLower(deploymentName(r))] {
				o.add(r, "replacement", fmt.Sprintf("provisioned deployment %s (sku %s) has no replacement recorded in %s", deploymentName(r), r.SKUName, LifecycleFile))
			}
		}
	}
	return o.result(len(deps) > 0)
}

// replacements returns the deployments (lower case) that have a non-empty
// replacement. A missing file means none.
func replacements(root string) (map[string]bool, error) {
	rt, err := os.OpenRoot(root)
	if err != nil {
		return nil, fmt.Errorf("open repository: %w", err)
	}
	defer rt.Close()
	f, err := rt.Open(filepath.FromSlash(LifecycleFile))
	if errors.Is(err, fs.ErrNotExist) {
		return map[string]bool{}, nil
	}
	if err != nil {
		return nil, fmt.Errorf("read %s: %w", LifecycleFile, err)
	}
	defer f.Close()
	b, err := io.ReadAll(io.LimitReader(f, maxBytes+1))
	if err != nil {
		return nil, fmt.Errorf("read %s: %w", LifecycleFile, err)
	}
	if len(b) > maxBytes {
		return nil, fmt.Errorf("%s is larger than %d bytes", LifecycleFile, maxBytes)
	}
	var lc lifecycle
	if err := yaml.Unmarshal(b, &lc); err != nil {
		return nil, fmt.Errorf("%s is not valid YAML: %w", LifecycleFile, err)
	}
	out := map[string]bool{}
	for _, m := range lc.Models {
		if strings.TrimSpace(m.Deployment) != "" && strings.TrimSpace(m.Replacement) != "" {
			out[strings.ToLower(strings.TrimSpace(m.Deployment))] = true
		}
	}
	return out, nil
}

func orUnknown(s string) string {
	if s == "" {
		return "an unnamed model"
	}
	return s
}
