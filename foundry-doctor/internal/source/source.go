// Package source walks a repository for Foundry Lint (Suite PRD 7.1). It
// honours .gitignore files, lint.paths and lint.exclude globs, a per-file size
// limit and binary detection, and assigns a language by extension or shebang.
//
// The package reads local files only. It has no network client (Suite PRD
// L-01); the import-boundary test in internal/lint enforces this.
package source

import (
	"bufio"
	"bytes"
	"context"
	"errors"
	"fmt"
	"io"
	"io/fs"
	"path"
	"slices"
	"strings"
	"sync"
)

// DefaultMaxFileBytes is the per-file size limit when none is configured.
const DefaultMaxFileBytes = 1 << 20

// DefaultExclude are always-excluded directories and generated files.
var DefaultExclude = []string{"**/.git/**", "**/node_modules/**", "**/.venv/**", "**/venv/**", "**/dist/**",
	"**/vendor/**", "**/__pycache__/**", "**/*.min.js", "**/bin/**", "**/obj/**", "**/.foundry-doctor/out/**"}

// Skip reasons for files that were not scanned.
const (
	SkipTooLarge = "file-too-large"
	SkipBinary   = "binary-file"
)

// File is one scanned or skipped repository file.
type File struct {
	// Path is repository-relative and slash-separated.
	Path     string
	Language string
	Size     int64
	// Skipped is a skip reason; empty means the file is scannable.
	Skipped string
}

// Options controls the walk.
type Options struct {
	// Paths are include globs; empty means the whole repository.
	Paths []string
	// Exclude globs are added to DefaultExclude.
	Exclude      []string
	MaxFileBytes int64
	// Only, when non-nil, limits the walk to these repository paths (--changed).
	Only []string
}

// Repo is a scanned repository. File contents are read on demand and cached.
type Repo struct {
	mu    sync.Mutex
	fsys  fs.FS
	Files []File
	cache map[string][]byte
	max   int64
}

// Walk scans fsys (the repository root).
func Walk(ctx context.Context, fsys fs.FS, opt Options) (*Repo, error) {
	max := opt.MaxFileBytes
	if max <= 0 {
		max = DefaultMaxFileBytes
	}
	r := &Repo{fsys: fsys, cache: map[string][]byte{}, max: max}
	excl := append(slices.Clone(DefaultExclude), opt.Exclude...)
	ign := newIgnore()
	var only map[string]bool
	if opt.Only != nil {
		only = map[string]bool{}
		for _, p := range opt.Only {
			only[path.Clean(p)] = true
		}
	}
	err := fs.WalkDir(fsys, ".", func(p string, d fs.DirEntry, err error) error {
		if err != nil {
			if p == "." {
				return err
			}
			return nil // unreadable entry: not scanned
		}
		if err := ctx.Err(); err != nil {
			return err
		}
		if d.IsDir() {
			if p != "." && (MatchAny(excl, p+"/") || ign.ignored(p, true)) {
				return fs.SkipDir
			}
			if b, err := fs.ReadFile(fsys, path.Join(p, ".gitignore")); err == nil {
				ign.add(p, b)
			}
			return nil
		}
		if d.Type()&fs.ModeSymlink != 0 || !d.Type().IsRegular() {
			return nil
		}
		if MatchAny(excl, p) || ign.ignored(p, false) {
			return nil
		}
		if len(opt.Paths) > 0 && !MatchAny(opt.Paths, p) && !underAny(opt.Paths, p) {
			return nil
		}
		if only != nil && !only[p] {
			return nil
		}
		info, err := d.Info()
		if err != nil {
			return nil
		}
		f := File{Path: p, Size: info.Size()}
		f.Language = LanguageOf(p, nil)
		if info.Size() > max {
			f.Skipped = SkipTooLarge
		}
		r.Files = append(r.Files, f)
		return nil
	})
	if err != nil {
		return nil, fmt.Errorf("walk repository: %w", err)
	}
	// Shebang and binary detection need the first bytes.
	for i := range r.Files {
		f := &r.Files[i]
		if f.Skipped != "" {
			continue
		}
		head, err := r.head(f.Path)
		if err != nil {
			f.Skipped = "unreadable"
			continue
		}
		if bytes.IndexByte(head, 0) >= 0 {
			f.Skipped = SkipBinary
			continue
		}
		if f.Language == "text" || f.Language == "" {
			f.Language = LanguageOf(f.Path, head)
		}
	}
	slices.SortFunc(r.Files, func(a, b File) int { return strings.Compare(a.Path, b.Path) })
	return r, nil
}

// underAny reports whether p is inside a directory named by a plain path entry
// (lint.paths: [src] means src/**).
func underAny(globs []string, p string) bool {
	for _, g := range globs {
		if strings.ContainsAny(g, "*?[") {
			continue
		}
		g = strings.TrimSuffix(g, "/")
		if p == g || strings.HasPrefix(p, g+"/") {
			return true
		}
	}
	return false
}

func (r *Repo) head(p string) ([]byte, error) {
	f, err := r.fsys.Open(p)
	if err != nil {
		return nil, err
	}
	defer f.Close()
	buf := make([]byte, 8192)
	n, err := io.ReadFull(f, buf)
	if err != nil && !errors.Is(err, io.ErrUnexpectedEOF) && !errors.Is(err, io.EOF) {
		return nil, err
	}
	return buf[:n], nil
}

// Read returns the content of a scannable file.
func (r *Repo) Read(p string) ([]byte, error) {
	r.mu.Lock()
	defer r.mu.Unlock()
	if b, ok := r.cache[p]; ok {
		return b, nil
	}
	f, err := r.fsys.Open(p)
	if err != nil {
		return nil, err
	}
	defer f.Close()
	b, err := io.ReadAll(io.LimitReader(f, r.max+1))
	if err != nil {
		return nil, err
	}
	if int64(len(b)) > r.max {
		return nil, fmt.Errorf("%s: exceeds %d bytes", p, r.max)
	}
	r.cache[p] = b
	return b, nil
}

// Lines splits content into lines without line terminators.
func Lines(b []byte) []string {
	var out []string
	sc := bufio.NewScanner(bytes.NewReader(b))
	sc.Buffer(make([]byte, 64*1024), 4*1024*1024)
	for sc.Scan() {
		out = append(out, strings.TrimSuffix(sc.Text(), "\r"))
	}
	return out
}

// Scannable returns files that were not skipped.
func (r *Repo) Scannable() []File {
	out := make([]File, 0, len(r.Files))
	for _, f := range r.Files {
		if f.Skipped == "" {
			out = append(out, f)
		}
	}
	return out
}

// Exists reports whether any walked file (scannable or not) matches a glob.
func (r *Repo) Exists(globs []string) bool {
	for _, f := range r.Files {
		if MatchAny(globs, f.Path) {
			return true
		}
	}
	return false
}

var extLang = map[string]string{
	".py": "python", ".pyi": "python", ".cs": "csharp", ".csx": "csharp", ".ts": "typescript", ".tsx": "typescript",
	".mts": "typescript", ".cts": "typescript", ".js": "javascript", ".jsx": "javascript", ".mjs": "javascript",
	".cjs": "javascript", ".java": "java", ".go": "go", ".yaml": "yaml", ".yml": "yaml", ".json": "json",
	".jsonc": "json", ".bicep": "bicep", ".bicepparam": "bicep", ".tf": "terraform", ".md": "markdown",
	".prompty": "markdown", ".sh": "shell", ".bash": "shell", ".ps1": "powershell", ".psm1": "powershell",
	".jsonl": "text", ".csv": "text", ".txt": "text", ".toml": "text", ".xml": "text", ".csproj": "text",
	".env": "text", ".ini": "text", ".cfg": "text", ".properties": "text",
}

// LanguageOf assigns a language by file name, extension or shebang.
func LanguageOf(p string, head []byte) string {
	base := path.Base(p)
	switch {
	case base == "Dockerfile" || strings.HasPrefix(base, "Dockerfile.") || strings.HasSuffix(base, ".dockerfile"):
		return "dockerfile"
	case base == "requirements.txt" || strings.HasSuffix(base, "requirements.txt"):
		return "text"
	}
	if l, ok := extLang[strings.ToLower(path.Ext(base))]; ok {
		return l
	}
	if len(head) > 2 && head[0] == '#' && head[1] == '!' {
		line := string(head)
		if i := strings.IndexByte(line, '\n'); i >= 0 {
			line = line[:i]
		}
		switch {
		case strings.Contains(line, "python"):
			return "python"
		case strings.Contains(line, "node"):
			return "javascript"
		case strings.Contains(line, "pwsh"):
			return "powershell"
		case strings.Contains(line, "sh"):
			return "shell"
		}
	}
	return "text"
}
