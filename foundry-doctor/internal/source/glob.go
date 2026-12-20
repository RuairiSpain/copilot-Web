package source

import (
	"path"
	"strings"
)

// Match reports whether a slash-separated path matches a glob. "**" matches
// any number of path segments (including none); other wildcards follow
// path.Match within one segment. A trailing "/" on name marks a directory, so
// "dir/**" matches "dir/". A glob without "/" matches the base name anywhere
// ("*.py" matches "src/a.py").
func Match(glob, name string) bool {
	glob = strings.TrimPrefix(glob, "./")
	if !strings.Contains(glob, "/") {
		base := path.Base(strings.TrimSuffix(name, "/"))
		ok, _ := path.Match(glob, base)
		return ok
	}
	return matchSegs(strings.Split(glob, "/"), strings.Split(strings.TrimSuffix(name, "/"), "/"), strings.HasSuffix(name, "/"))
}

func matchSegs(g, n []string, isDir bool) bool {
	for len(g) > 0 {
		if g[0] == "**" {
			if len(g) == 1 {
				return true
			}
			for i := 0; i <= len(n); i++ {
				if matchSegs(g[1:], n[i:], isDir) {
					return true
				}
			}
			return false
		}
		if len(n) == 0 {
			return false
		}
		if ok, _ := path.Match(g[0], n[0]); !ok {
			return false
		}
		g, n = g[1:], n[1:]
	}
	return len(n) == 0
}

// MatchAny reports whether name matches any glob. Globs starting with "!" are
// negations evaluated after the positive globs.
func MatchAny(globs []string, name string) bool {
	matched := false
	for _, g := range globs {
		if strings.HasPrefix(g, "!") {
			continue
		}
		if Match(g, name) || strings.HasSuffix(name, "/") && Match(g, strings.TrimSuffix(name, "/")) {
			matched = true
			break
		}
	}
	if !matched {
		return false
	}
	for _, g := range globs {
		if strings.HasPrefix(g, "!") && Match(g[1:], name) {
			return false
		}
	}
	return true
}

// ignore is a minimal .gitignore evaluator: blank lines and comments are
// skipped; "!" negates; a leading "/" anchors to the .gitignore directory; a
// trailing "/" matches directories only; patterns without "/" match at any
// depth. Later patterns win, as in git.
type ignore struct {
	rules []ignoreRule
}

type ignoreRule struct {
	base    string // directory of the .gitignore, "" for the root
	pattern string
	negate  bool
	dirOnly bool
	anchor  bool
}

func newIgnore() *ignore { return &ignore{} }

func (ig *ignore) add(dir string, data []byte) {
	if dir == "." {
		dir = ""
	}
	for _, line := range Lines(data) {
		line = strings.TrimSpace(line)
		if line == "" || strings.HasPrefix(line, "#") {
			continue
		}
		r := ignoreRule{base: dir}
		if strings.HasPrefix(line, "!") {
			r.negate = true
			line = line[1:]
		}
		if strings.HasSuffix(line, "/") {
			r.dirOnly = true
			line = strings.TrimSuffix(line, "/")
		}
		if strings.HasPrefix(line, "/") {
			r.anchor = true
			line = strings.TrimPrefix(line, "/")
		} else if strings.Contains(line, "/") {
			r.anchor = true
		}
		r.pattern = line
		ig.rules = append(ig.rules, r)
	}
}

func (ig *ignore) ignored(p string, isDir bool) bool {
	out := false
	for _, r := range ig.rules {
		if r.dirOnly && !isDir {
			continue
		}
		rel := p
		if r.base != "" {
			if !strings.HasPrefix(p, r.base+"/") {
				continue
			}
			rel = strings.TrimPrefix(p, r.base+"/")
		}
		var ok bool
		if r.anchor {
			ok = Match(r.pattern, rel) || Match(r.pattern+"/**", rel)
		} else {
			ok = Match(r.pattern, path.Base(rel))
		}
		if ok {
			out = !r.negate
		}
	}
	return out
}
