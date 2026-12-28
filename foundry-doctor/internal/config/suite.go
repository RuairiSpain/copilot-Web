package config

import (
	"fmt"
	"path"
	"regexp"
	"slices"
	"strings"
)

// Lint configures Foundry Lint (Suite PRD 6.2, 10.3).
type Lint struct {
	Paths              []string `yaml:"paths,omitempty"`
	Exclude            []string `yaml:"exclude,omitempty"`
	Languages          []string `yaml:"languages,omitempty"`
	Prompts            []string `yaml:"prompts,omitempty"`
	Datasets           []string `yaml:"datasets,omitempty"`
	MaxFileBytes       int64    `yaml:"maxFileBytes,omitempty"`
	InlineSuppressions *bool    `yaml:"inlineSuppressions,omitempty"`
}

// UserHash configures the per-run user hashing of Insights (Suite PRD 7.5).
type UserHash struct {
	// SaltEnv names the environment variable holding the salt. The salt is
	// never stored and never sent in a query.
	SaltEnv string `yaml:"saltEnv,omitempty"`
}

// Insights configures Foundry Insights (Suite PRD 6.2, 10.4).
type Insights struct {
	WorkspaceID string   `yaml:"workspaceId,omitempty"`
	AppInsights []string `yaml:"appInsights,omitempty"`
	CostExport  *string  `yaml:"costExport,omitempty"`
	TimeRange   string   `yaml:"timeRange,omitempty"`
	UserHash    UserHash `yaml:"userHash,omitempty"`
	KAnonymity  int      `yaml:"kAnonymity,omitempty"`
	Prices      string   `yaml:"prices,omitempty"`
	Attributes  string   `yaml:"attributes,omitempty"`
	MaxRows     int      `yaml:"maxRows,omitempty"`
}

// Retrieval locates Retrieval Lab files (Suite PRD 6.2, 10.5).
type Retrieval struct {
	GoldenSet   string   `yaml:"goldenSet,omitempty"`
	Thresholds  string   `yaml:"thresholds,omitempty"`
	Results     string   `yaml:"results,omitempty"`
	DevServices []string `yaml:"devServices,omitempty"`
}

// Capacity declares expected load (Suite PRD 6.2).
type Capacity struct {
	ExpectedUsers          int    `yaml:"expectedUsers,omitempty"`
	PeakConcurrentSessions int    `yaml:"peakConcurrentSessions,omitempty"`
	Channel                string `yaml:"channel,omitempty"`
}

// LintLanguages are the languages Lint understands.
var LintLanguages = []string{"python", "csharp", "typescript", "javascript", "java", "go"}

// Channels are the allowed capacity.channel values.
var Channels = []string{"web", "teams", "m365", "api", "isv-gateway"}

var (
	envVarRe    = regexp.MustCompile(`^[A-Z_][A-Z0-9_]{0,127}$`)
	isoPeriodRe = regexp.MustCompile(`^P(?:[0-9]+D|T[0-9]+H|[0-9]+DT[0-9]+H)$`)
	armIDRe     = regexp.MustCompile(`(?i)^/subscriptions/[^/]+/resourceGroups/[^/]+/providers/[^/]+/[^/]+/[^/]+`)
)

func (c *Config) validateSuite() []error {
	var probs []error
	add := func(format string, a ...any) { probs = append(probs, fmt.Errorf(format, a...)) }
	if c.Version < 2 {
		for _, s := range []struct {
			name string
			set  bool
		}{{"lint", c.Lint != nil}, {"insights", c.Insights != nil}, {"retrieval", c.Retrieval != nil}, {"capacity", c.Capacity != nil}} {
			if s.set {
				add("%s needs version 2", s.name)
			}
		}
	}
	relPath := func(k, v string) {
		if v == "" {
			return
		}
		if strings.ContainsRune(v, 0) || path.IsAbs(v) || strings.HasPrefix(v, "/") || strings.Contains(v, `\`) ||
			slices.Contains(strings.Split(v, "/"), "..") {
			add("%s %q must be a repository-relative, slash-separated path without ..", k, v)
		}
	}
	globs := func(k string, list []string) {
		for _, g := range list {
			if strings.TrimSpace(g) == "" {
				add("%s entries must not be empty", k)
				continue
			}
			relPath(k, strings.TrimPrefix(g, "!"))
		}
	}
	if l := c.Lint; l != nil {
		globs("lint.paths", l.Paths)
		globs("lint.exclude", l.Exclude)
		globs("lint.prompts", l.Prompts)
		globs("lint.datasets", l.Datasets)
		for _, lang := range l.Languages {
			if !slices.Contains(LintLanguages, lang) {
				add("lint.languages %q must be one of %s", lang, strings.Join(LintLanguages, ", "))
			}
		}
		if l.MaxFileBytes < 0 || l.MaxFileBytes > 64<<20 {
			add("lint.maxFileBytes must be between 0 and 67108864")
		}
	}
	if in := c.Insights; in != nil {
		if in.WorkspaceID != "" && !guidRe.MatchString(in.WorkspaceID) {
			add("insights.workspaceId must be a Log Analytics workspace GUID")
		}
		for _, id := range in.AppInsights {
			if !armIDRe.MatchString(id) {
				add("insights.appInsights %q must be an Azure resource ID", id)
			}
		}
		if in.TimeRange != "" && !isoPeriodRe.MatchString(in.TimeRange) {
			add("insights.timeRange %q must be an ISO 8601 duration such as P7D or PT12H", in.TimeRange)
		}
		if in.UserHash.SaltEnv != "" && !envVarRe.MatchString(in.UserHash.SaltEnv) {
			add("insights.userHash.saltEnv must name an environment variable")
		}
		if in.KAnonymity < 0 || in.KAnonymity == 1 || in.KAnonymity > 1000 {
			add("insights.kAnonymity must be 0 (default 5) or between 2 and 1000")
		}
		if in.MaxRows < 0 || in.MaxRows > 50000 {
			add("insights.maxRows must be between 0 (default 5000) and 50000")
		}
		relPath("insights.prices", in.Prices)
		if in.Attributes != "default" {
			relPath("insights.attributes", in.Attributes)
		}
		if in.CostExport != nil {
			relPath("insights.costExport", *in.CostExport)
		}
	}
	if r := c.Retrieval; r != nil {
		relPath("retrieval.goldenSet", r.GoldenSet)
		relPath("retrieval.thresholds", r.Thresholds)
		relPath("retrieval.results", r.Results)
		for _, s := range r.DevServices {
			if strings.TrimSpace(s) == "" {
				add("retrieval.devServices entries must not be empty")
			}
		}
	}
	if cp := c.Capacity; cp != nil {
		if cp.ExpectedUsers < 0 || cp.PeakConcurrentSessions < 0 {
			add("capacity values must not be negative")
		}
		if cp.Channel != "" && !slices.Contains(Channels, cp.Channel) {
			add("capacity.channel %q must be one of %s", cp.Channel, strings.Join(Channels, ", "))
		}
	}
	return probs
}
