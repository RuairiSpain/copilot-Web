package insights

import (
	"fmt"
	"math"
	"os"
	"strings"

	"go.yaml.in/yaml/v3"
)

// Prices is the optional insights.prices table (Suite PRD I-07). No default
// prices ship: list prices change, so costs are only estimated when the team
// supplies a dated table.
type Prices struct {
	LastVerified string `yaml:"lastVerified"`
	Currency     string `yaml:"currency"`
	// Models: price per 1M tokens.
	Models map[string]struct {
		Input       float64 `yaml:"input"`
		Output      float64 `yaml:"output"`
		CachedInput float64 `yaml:"cachedInput"`
	} `yaml:"models"`
	Hosted struct {
		VCPUHour float64 `yaml:"vcpuHour"`
		GiBHour  float64 `yaml:"gibHour"`
	} `yaml:"hosted"`
}

// LoadPrices reads a price table; an empty path returns nil.
func LoadPrices(path string) (*Prices, error) {
	if path == "" {
		return nil, nil
	}
	b, err := os.ReadFile(path)
	if err != nil {
		return nil, err
	}
	var p Prices
	dec := yaml.NewDecoder(strings.NewReader(string(b)))
	dec.KnownFields(true)
	if err := dec.Decode(&p); err != nil {
		return nil, fmt.Errorf("prices: %w", err)
	}
	if p.LastVerified == "" || p.Currency == "" {
		return nil, fmt.Errorf("prices: lastVerified and currency are required")
	}
	return &p, nil
}

// Advice is an advisor result (Suite PRD I-06). Advisors never change
// configuration.
type Advice struct {
	Advisor        string     `json:"advisor"`
	Target         string     `json:"target,omitempty"`
	Recommendation string     `json:"recommendation"`
	Evidence       []string   `json:"evidence"`
	Assumptions    []string   `json:"assumptions"`
	MonthlyEffect  string     `json:"monthlyCostEffect"`
	PriceDate      string     `json:"priceDate,omitempty"`
	Confidence     string     `json:"confidence"`
	Table          [][]string `json:"table,omitempty"`
}

const hoursPerMonth = 730

// SizingInput is the sizing advisor input.
type SizingInput struct {
	Agent           string
	VCPU, MemoryGiB float64
	// CPUP95 is the p95 CPU utilisation fraction; MemPeakMiB the 7-day peak.
	// Zero with HaveMetrics false means the metrics are not exported.
	CPUP95, MemPeakMiB float64
	HaveMetrics        bool
	ActiveHours        float64
}

// Sizing recommends memory at peak x 1.3 and CPU at p95 x 1.5, rounded up to
// 0.25 vCPU and 0.5 GiB steps. Supported sizes are [VERIFY]: confirm the
// rounded size is offered before applying it.
func Sizing(in SizingInput, p *Prices) Advice {
	a := Advice{Advisor: "sizing", Target: in.Agent, Confidence: "medium",
		Assumptions: []string{"memory = 7-day peak x 1.3; CPU = p95 x 1.5", "rounded up to 0.25 vCPU and 0.5 GiB; supported sizes not verified", fmt.Sprintf("%.0f allocated hours per month", hours(in.ActiveHours))}}
	if !in.HaveMetrics {
		a.Recommendation = "No hosted-agent CPU or memory metrics were found in the workspace; review the configured size by hand."
		a.Evidence = []string{fmt.Sprintf("allocated %.2f vCPU, %.2f GiB", in.VCPU, in.MemoryGiB), "KQL-HOST-001 returned no rows"}
		a.MonthlyEffect = "unknown"
		a.Confidence = "low"
		return a
	}
	cpu := math.Max(0.25, math.Ceil(in.CPUP95*in.VCPU*1.5/0.25)*0.25)
	mem := math.Max(0.5, math.Ceil(in.MemPeakMiB/1024*1.3/0.5)*0.5)
	a.Recommendation = fmt.Sprintf("Size %s at %.2f vCPU and %.1f GiB (now %.2f vCPU, %.1f GiB).", orAll(in.Agent), cpu, mem, in.VCPU, in.MemoryGiB)
	a.Evidence = []string{fmt.Sprintf("CPU p95 %.0f%% of %.2f vCPU", in.CPUP95*100, in.VCPU), fmt.Sprintf("memory peak %.0f MiB", in.MemPeakMiB)}
	a.MonthlyEffect, a.PriceDate = hostedDelta(in.VCPU-cpu, in.MemoryGiB-mem, hours(in.ActiveHours), p)
	return a
}

// SessionsInput is the sessions advisor input.
type SessionsInput struct {
	Agent            string
	TimeoutMinutes   float64
	P50, P90         float64
	SessionsPerMonth float64
	VCPU, MemoryGiB  float64
}

// Sessions recommends an idle timeout between the p50 and p90 return gap,
// within the allowed 2-240 minutes, with a trade-off table.
func Sessions(in SessionsInput, p *Prices) Advice {
	rec := math.Min(240, math.Max(2, math.Round((in.P50+in.P90)/2)))
	a := Advice{Advisor: "sessions", Target: in.Agent, Confidence: "medium",
		Recommendation: fmt.Sprintf("Set the idle timeout of %s to %.0f minutes (now %.0f).", orAll(in.Agent), rec, in.TimeoutMinutes),
		Evidence:       []string{fmt.Sprintf("return gap p50 %.1f min, p90 %.1f min (KQL-SES-002)", in.P50, in.P90)},
		Assumptions:    []string{"allowed range 2-240 minutes", "a returning user within the timeout reuses the session; later users cold-start", "idle cost = idle minutes x allocated size"},
		Table:          [][]string{{"timeout (min)", "approx. cold starts", "idle minutes per session"}}}
	for _, t := range []float64{in.TimeoutMinutes, rec} {
		cold := "below p50"
		switch {
		case t >= in.P90:
			cold = "under 10% of returns"
		case t >= in.P50:
			cold = "10-50% of returns"
		}
		a.Table = append(a.Table, []string{fmt.Sprintf("%.0f", t), cold, fmt.Sprintf("up to %.0f", t)})
	}
	saved := (in.TimeoutMinutes - rec) / 60 * in.SessionsPerMonth
	a.MonthlyEffect, a.PriceDate = hostedDelta(in.VCPU, in.MemoryGiB, saved, p)
	if in.SessionsPerMonth == 0 {
		a.MonthlyEffect = "unknown (sessions per month not measured)"
	}
	return a
}

// MultiplexingInput is the multiplexing advisor input.
type MultiplexingInput struct {
	Agent               string
	PeakConcurrentTurns float64
	ActiveUsers         float64
	QuotaErrors         float64
	Factor              float64
}

// Multiplexing recommends a session pool when peak concurrent turns / active
// users < 0.2 or quota errors occur; pool size = peak x factor (1.2).
func Multiplexing(in MultiplexingInput) Advice {
	if in.Factor == 0 {
		in.Factor = 1.2
	}
	ratio := 0.0
	if in.ActiveUsers > 0 {
		ratio = in.PeakConcurrentTurns / in.ActiveUsers
	}
	a := Advice{Advisor: "multiplexing", Target: in.Agent, Confidence: "medium", MonthlyEffect: "fewer sessions; see the sessions advisor for idle cost",
		Evidence:    []string{fmt.Sprintf("peak concurrent turns %.0f, active users %.0f, ratio %.3f (KQL-SES-004)", in.PeakConcurrentTurns, in.ActiveUsers, ratio), fmt.Sprintf("session_quota_exceeded: %.0f", in.QuotaErrors)},
		Assumptions: []string{"pool strategy: sticky per conversation, least loaded otherwise", fmt.Sprintf("pool size = peak concurrent turns x %.1f", in.Factor)}}
	if ratio < 0.2 && in.ActiveUsers > 1 || in.QuotaErrors > 0 {
		a.Recommendation = fmt.Sprintf("Yes: use a session pool of %d sessions for %s. Risks: partition per-user data in shared sessions (FND-ISO-004) and keep file ownership checks (FND-ISO-006).",
			int(math.Ceil(in.PeakConcurrentTurns*in.Factor)), orAll(in.Agent))
	} else {
		a.Recommendation = "No: one session per user is reasonable at this ratio."
	}
	return a
}

// BFFInput is the backend-for-frontend advisor input.
type BFFInput struct {
	ExpectedUsers     int
	Channel           string
	Chargeback        bool
	Multiplexing      bool
	PerUserRateLimits bool
	// LintFindings are rule IDs reported by Lint (HOST-009, ISO-002, ISO-006).
	LintFindings []string
}

// BFF recommends a backend-for-frontend when any trigger holds (Suite PRD 11.5).
func BFF(in BFFInput) Advice {
	var why []string
	if in.ExpectedUsers > 50 {
		why = append(why, fmt.Sprintf("expected users %d > 50", in.ExpectedUsers))
	}
	switch in.Channel {
	case "teams", "m365", "isv-gateway":
		why = append(why, "channel "+in.Channel)
	}
	if in.Chargeback {
		why = append(why, "per-user chargeback needed")
	}
	if in.Multiplexing {
		why = append(why, "session multiplexing planned")
	}
	if in.PerUserRateLimits {
		why = append(why, "per-user rate limiting needed")
	}
	for _, id := range in.LintFindings {
		why = append(why, "Lint finding "+id)
	}
	a := Advice{Advisor: "bff", Confidence: "high", MonthlyEffect: "n/a (design note)", Evidence: why,
		Assumptions: []string{"capacity.* and channel from .foundry-doctor/config.yaml", "Lint findings from --include <lint-report.json>"}}
	if len(why) == 0 {
		a.Recommendation = "No backend-for-frontend is needed for the declared capacity and channel."
		return a
	}
	a.Recommendation = "Add a backend-for-frontend. It owns: user authentication; the user-to-session map; the session pool; per-user rate limits; telemetry tags (agent, version, team, hashed user); file ownership checks on downloads. " +
		"End users then need no data role on the project; only the BFF identity does (see FND-ISO-001)."
	return a
}

func orAll(s string) string {
	if s == "" {
		return "the agent"
	}
	return s
}

func hours(h float64) float64 {
	if h <= 0 {
		return hoursPerMonth
	}
	return h
}

func hostedDelta(vcpu, gib, hrs float64, p *Prices) (string, string) {
	if p == nil || p.Hosted.VCPUHour == 0 {
		return fmt.Sprintf("%.0f vCPU-hours and %.0f GiB-hours per month (no price table: set insights.prices)", vcpu*hrs, gib*hrs), ""
	}
	v := (vcpu*p.Hosted.VCPUHour + gib*p.Hosted.GiBHour) * hrs
	return fmt.Sprintf("estimate %s %.2f per month saved", p.Currency, v), p.LastVerified
}
