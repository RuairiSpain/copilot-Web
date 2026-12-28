package source

import (
	"bytes"
	"context"
	"fmt"
	"os/exec"
	"path/filepath"
	"regexp"
	"strings"
)

var safeRef = regexp.MustCompile(`^[A-Za-z0-9][A-Za-z0-9._/@^~{}-]{0,200}$`)

// Changed lists repository paths changed against base (Suite PRD L-07). An
// empty base means the merge base with origin/HEAD (or HEAD when there is no
// remote default branch). It runs the local git binary only; it never fetches.
func Changed(ctx context.Context, dir, base string) ([]string, error) {
	if base == "" {
		mb, err := git(ctx, dir, "merge-base", "HEAD", "origin/HEAD")
		if err != nil {
			mb = "HEAD"
		}
		base = strings.TrimSpace(mb)
	}
	if !safeRef.MatchString(base) || strings.HasPrefix(base, "-") {
		return nil, fmt.Errorf("invalid --base %q", base)
	}
	out, err := git(ctx, dir, "diff", "--name-only", "--diff-filter=ACMRT", base, "--")
	if err != nil {
		return nil, err
	}
	untracked, err := git(ctx, dir, "ls-files", "--others", "--exclude-standard")
	if err != nil {
		return nil, err
	}
	var files []string
	for _, l := range strings.Split(out+"\n"+untracked, "\n") {
		if l = strings.TrimSpace(l); l != "" {
			files = append(files, filepath.ToSlash(l))
		}
	}
	return files, nil
}

func git(ctx context.Context, dir string, args ...string) (string, error) {
	cmd := exec.CommandContext(ctx, "git", append([]string{"-C", dir, "-c", "core.quotepath=off"}, args...)...)
	var out, errb bytes.Buffer
	cmd.Stdout, cmd.Stderr = &out, &errb
	if err := cmd.Run(); err != nil {
		return "", fmt.Errorf("git %s: %w: %s", args[0], err, strings.TrimSpace(errb.String()))
	}
	return out.String(), nil
}
