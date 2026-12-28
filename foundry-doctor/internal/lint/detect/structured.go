package detect

import (
	"bytes"
	"context"
	"errors"
	"io"
	"path"
	"regexp"
	"slices"
	"strconv"
	"strings"

	"go.yaml.in/yaml/v3"

	"github.com/ruairispain/copilot-web/foundry-doctor/internal/catalog"
	"github.com/ruairispain/copilot-web/foundry-doctor/internal/source"
)

// structured evaluates a dotted query on YAML or JSON documents.
//
// Query segments are map keys; "*" matches any key or any sequence item;
// "[]" matches any sequence item. Match is applied to scalar values; with
// Absent, a document where the query matches nothing (or nothing matching
// Match) is reported once at line 1. Languages default to yaml and json.
func (e *Evaluator) structured(ctx context.Context, d *catalog.Detector, title string) (Result, error) {
	langs := d.Languages
	if len(langs) == 0 {
		langs = []string{"yaml", "json"}
	}
	files := e.files(langs, d.Paths, d.ExcludePaths)
	if len(files) == 0 {
		return Result{NotApplicable: true}, nil
	}
	segs := strings.Split(d.Query, ".")
	var res Result
	for _, f := range files {
		if err := ctx.Err(); err != nil {
			return Result{}, err
		}
		b, err := e.Repo.Read(f.Path)
		if err != nil {
			res.Skips = append(res.Skips, f.Path+": unreadable")
			continue
		}
		dec := yaml.NewDecoder(bytes.NewReader(b))
		for docIdx := 0; ; docIdx++ {
			var doc yaml.Node
			if err := dec.Decode(&doc); err != nil {
				if !errors.Is(err, io.EOF) {
					res.Skips = append(res.Skips, f.Path+": not valid YAML/JSON")
				}
				break
			}
			root := &doc
			if root.Kind == yaml.DocumentNode && len(root.Content) == 1 {
				root = root.Content[0]
			}
			var nodes []*yaml.Node
			if d.Scope != "" {
				var scopes []*yaml.Node
				walkQuery(root, strings.Split(d.Scope, "."), &scopes)
				for _, sc := range scopes {
					if d.ScopeMatch != "" {
						txt, _ := yaml.Marshal(sc)
						if !e.rx(d.ScopeMatch).Match(txt) {
							continue
						}
					}
					walkQuery(sc, segs, &nodes)
				}
			} else {
				walkQuery(root, segs, &nodes)
			}
			if d.MaxItems > 0 || d.MissingKey != "" || slices.Contains(d.Checks, "unnamed-duplicate-type") {
				if len(d.Negative) > 0 && anyMatch(e, d.Negative, string(b)) {
					continue
				}
				for _, h := range e.itemChecks(d, nodes) {
					res.Hits = append(res.Hits, Hit{File: f.Path, Line: h.line, Column: h.col,
						Evidence: render(d.Message, title, []string{h.text, h.text}, f.Path), Norm: Normalise(d.Query + ":" + h.text)})
				}
				continue
			}
			matched := false
			for _, n := range nodes {
				if n.Kind != yaml.ScalarNode {
					if d.Match == "" {
						matched = true
					}
					continue
				}
				if d.Match != "" && !e.rx(d.Match).MatchString(n.Value) {
					continue
				}
				matched = true
				if d.Absent {
					continue
				}
				if len(d.Negative) > 0 && anyMatch(e, d.Negative, string(b)) {
					continue
				}
				groups := e.rx(orDot(d.Match)).FindStringSubmatch(n.Value)
				res.Hits = append(res.Hits, Hit{File: f.Path, Line: n.Line, Column: n.Column,
					Evidence: render(d.Message, title, groups, f.Path), Norm: Normalise(d.Query + "=" + n.Value)})
			}
			if d.Absent && !matched {
				if len(d.Negative) > 0 && anyMatch(e, d.Negative, string(b)) {
					continue
				}
				res.Hits = append(res.Hits, Hit{File: f.Path, Line: 1, Column: 1,
					Evidence: render(d.Message, title, nil, f.Path), Norm: Normalise("absent:" + d.Query + ":" + itoa(docIdx))})
			}
		}
	}
	return res, nil
}

type itemHit struct {
	line, col int
	text      string
}

func (e *Evaluator) itemChecks(d *catalog.Detector, nodes []*yaml.Node) []itemHit {
	var out []itemHit
	items := func(n *yaml.Node) []*yaml.Node {
		if n.Kind == yaml.SequenceNode {
			return n.Content
		}
		return []*yaml.Node{n}
	}
	for _, n := range nodes {
		if d.MaxItems > 0 && n.Kind == yaml.SequenceNode && len(n.Content) > d.MaxItems {
			out = append(out, itemHit{n.Line, n.Column, strconv.Itoa(len(n.Content)) + " items"})
		}
		if d.MissingKey != "" {
			for _, it := range items(n) {
				if it.Kind != yaml.MappingNode || mapGet(it, d.MissingKey) != nil {
					continue
				}
				if d.ItemContains != "" {
					txt, _ := yaml.Marshal(it)
					if !e.rx(d.ItemContains).Match(txt) {
						continue
					}
				}
				label := ""
				if v := mapGet(it, "name"); v != nil {
					label = v.Value
				} else if v := mapGet(it, "type"); v != nil {
					label = v.Value
				}
				out = append(out, itemHit{it.Line, it.Column, label})
			}
		}
		if slices.Contains(d.Checks, "unnamed-duplicate-type") && n.Kind == yaml.SequenceNode {
			seen := map[string]bool{}
			for _, it := range n.Content {
				if it.Kind != yaml.MappingNode || mapGet(it, "name") != nil {
					continue
				}
				t := mapGet(it, "type")
				if t == nil {
					continue
				}
				if seen[t.Value] {
					out = append(out, itemHit{it.Line, it.Column, t.Value})
				}
				seen[t.Value] = true
			}
		}
	}
	return out
}

func mapGet(n *yaml.Node, key string) *yaml.Node {
	if n.Kind != yaml.MappingNode {
		return nil
	}
	for i := 0; i+1 < len(n.Content); i += 2 {
		if n.Content[i].Value == key {
			return n.Content[i+1]
		}
	}
	return nil
}

func orDot(p string) string {
	if p == "" {
		return "."
	}
	return p
}

func itoa(i int) string { return strconv.Itoa(i) }

func walkQuery(n *yaml.Node, segs []string, out *[]*yaml.Node) {
	if n == nil {
		return
	}
	if n.Kind == yaml.AliasNode {
		n = n.Alias
	}
	if len(segs) == 0 {
		*out = append(*out, n)
		return
	}
	seg, rest := segs[0], segs[1:]
	switch n.Kind {
	case yaml.MappingNode:
		for i := 0; i+1 < len(n.Content); i += 2 {
			k := n.Content[i].Value
			if seg == "*" || k == seg || segMatch(seg, k) {
				walkQuery(n.Content[i+1], rest, out)
			}
		}
	case yaml.SequenceNode:
		if seg == "*" || seg == "[]" {
			for _, c := range n.Content {
				walkQuery(c, rest, out)
			}
		}
	}
}

// segMatch allows glob segments such as "deploy*".
func segMatch(seg, key string) bool {
	if !strings.ContainsAny(seg, "*?[") {
		return false
	}
	ok, _ := path.Match(seg, key)
	return ok
}

// manifest evaluates dependency manifests.
var (
	reReq        = regexp.MustCompile(`^\s*([A-Za-z0-9_.\-\[\]]+)\s*(?:[=~!<>]=?|===)\s*([^\s;#,]+)`)
	rePyproject  = regexp.MustCompile(`^\s*"([A-Za-z0-9_.\-\[\]]+)\s*(?:[=~!<>]=?)\s*([^",;\s]+)`)
	rePkgJSON    = regexp.MustCompile(`^\s*"(@?[A-Za-z0-9_.\-/]+)"\s*:\s*"([^"]+)"`)
	reCsproj     = regexp.MustCompile(`(?i)<PackageReference\s+Include="([^"]+)"\s+Version="([^"]+)"`)
	rePomArtifac = regexp.MustCompile(`<artifactId>([^<]+)</artifactId>`)
	rePomVersion = regexp.MustCompile(`<version>([^<]+)</version>`)
	reGoMod      = regexp.MustCompile(`^\s*(?:require\s+)?([a-z0-9.\-]+\.[a-z]+/[^\s]+)\s+(v[^\s]+)`)
	reMavenPre   = regexp.MustCompile(`(?i)-(snapshot|alpha|beta|rc|preview|m\d)`)
	rePyPre      = regexp.MustCompile(`(?i)\d(a|b|rc|dev|alpha|beta|preview)\d*`)
)

func isManifest(p string) string {
	base := path.Base(p)
	switch {
	case strings.HasSuffix(base, "requirements.txt") || strings.HasSuffix(base, "requirements-dev.txt"):
		return "req"
	case base == "pyproject.toml":
		return "pyproject"
	case base == "package.json":
		return "npm"
	case strings.HasSuffix(base, ".csproj") || base == "Directory.Packages.props":
		return "nuget"
	case base == "pom.xml":
		return "maven"
	case base == "go.mod":
		return "go"
	}
	return ""
}

func prerelease(kind, v string) bool {
	v = strings.Trim(v, `"'^~>=< `)
	switch kind {
	case "req", "pyproject":
		return rePyPre.MatchString(v)
	case "maven":
		return reMavenPre.MatchString(v)
	default:
		return strings.Contains(v, "-")
	}
}

func (e *Evaluator) manifest(ctx context.Context, d *catalog.Detector, title string) (Result, error) {
	var res Result
	any := false
	for _, f := range e.Repo.Scannable() {
		kind := isManifest(f.Path)
		if kind == "" || len(d.Paths) > 0 && !source.MatchAny(d.Paths, f.Path) {
			continue
		}
		any = true
		if err := ctx.Err(); err != nil {
			return Result{}, err
		}
		b, err := e.Repo.Read(f.Path)
		if err != nil {
			res.Skips = append(res.Skips, f.Path+": unreadable")
			continue
		}
		lines := source.Lines(b)
		pendingArtifact := ""
		for i, l := range lines {
			var name, ver string
			switch kind {
			case "req":
				if m := reReq.FindStringSubmatch(l); m != nil {
					name, ver = m[1], m[2]
				}
			case "pyproject":
				if m := rePyproject.FindStringSubmatch(l); m != nil {
					name, ver = m[1], m[2]
				}
			case "npm":
				if m := rePkgJSON.FindStringSubmatch(l); m != nil {
					name, ver = m[1], m[2]
				}
			case "nuget":
				if m := reCsproj.FindStringSubmatch(l); m != nil {
					name, ver = m[1], m[2]
				}
			case "maven":
				if m := rePomArtifac.FindStringSubmatch(l); m != nil {
					pendingArtifact = m[1]
				}
				if m := rePomVersion.FindStringSubmatch(l); m != nil && pendingArtifact != "" {
					name, ver, pendingArtifact = pendingArtifact, m[1], ""
				}
			case "go":
				if m := reGoMod.FindStringSubmatch(l); m != nil {
					name, ver = m[1], m[2]
				}
			}
			if name == "" {
				continue
			}
			for _, p := range d.Patterns {
				if !e.rx(p).MatchString(name) {
					continue
				}
				if d.Prerelease && !prerelease(kind, ver) {
					break
				}
				res.Hits = append(res.Hits, Hit{File: f.Path, Line: i + 1, Column: 1,
					Evidence: render(d.Message, title, []string{name + " " + ver, name, ver}, f.Path),
					Norm:     Normalise(name + "@" + ver)})
				break
			}
		}
	}
	if !any {
		res.NotApplicable = true
	}
	return res, nil
}

// presence reports a missing (or present) file or content.
func (e *Evaluator) presence(ctx context.Context, d *catalog.Detector, title string) (Result, error) {
	var found []string
	candidates := e.Repo.Files
	for _, f := range candidates {
		if err := ctx.Err(); err != nil {
			return Result{}, err
		}
		if len(d.Files) > 0 && !source.MatchAny(d.Files, f.Path) {
			continue
		}
		if d.Content != "" {
			if f.Skipped != "" {
				continue
			}
			if len(d.Languages) > 0 && !containsLang(d.Languages, f.Language) {
				continue
			}
			if len(d.ExcludePaths) > 0 && source.MatchAny(d.ExcludePaths, f.Path) {
				continue
			}
			b, err := e.Repo.Read(f.Path)
			if err != nil || !e.rx(d.Content).Match(b) {
				continue
			}
		}
		found = append(found, f.Path)
	}
	var res Result
	if d.Mode == "present" {
		for _, p := range found {
			res.Hits = append(res.Hits, Hit{File: p, Line: 1, Column: 1, Evidence: render(d.Message, title, []string{p}, p), Norm: "present:" + p})
		}
		return res, nil
	}
	if len(found) == 0 {
		res.Hits = append(res.Hits, Hit{Evidence: render(d.Message, title, nil, ""), Norm: "absent"})
	}
	return res, nil
}

func containsLang(langs []string, l string) bool {
	for _, x := range langs {
		if x == "any" || x == l {
			return true
		}
	}
	return false
}
