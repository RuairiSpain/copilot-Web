// Package inline reads inline suppression comments for Foundry Lint
// (Suite PRD L-03):
//
//	foundry-doctor: ignore FND-ISO-002 reason="..." owner="..." expires=YYYY-MM-DD
//
// in the comment syntax of the file. A comment suppresses the named rules on
// its own line and on the next line. Several rule IDs may be separated by
// commas. A comment without reason, owner or expiry is itself a warning
// finding and suppresses nothing; an expired comment suppresses nothing and is
// an error finding, as in the suppression file model.
package inline

import (
	"fmt"
	"regexp"
	"strings"
	"time"

	"github.com/ruairispain/copilot-web/foundry-doctor/internal/findings"
	"github.com/ruairispain/copilot-web/foundry-doctor/internal/source"
	"github.com/ruairispain/copilot-web/foundry-doctor/internal/suppress"
	"github.com/ruairispain/copilot-web/foundry-doctor/pkg/sdk"
)

// InvalidRuleID is the engine diagnostic for an incomplete inline suppression.
const InvalidRuleID = "FND-SYS-INLINE-SUPPRESSION-INVALID"

var (
	reMarker = regexp.MustCompile(`foundry-doctor:\s*ignore\s+((?:FND-[A-Z]+-[0-9]{3})(?:\s*,\s*FND-[A-Z]+-[0-9]{3})*)(.*)$`)
	reAttr   = regexp.MustCompile(`(reason|owner|expires)=(?:"([^"]*)"|(\S+))`)
	reDate   = regexp.MustCompile(`^\d{4}-\d{2}-\d{2}$`)
)

// Entry is one inline suppression comment.
type Entry struct {
	File    string
	Line    int
	Rules   []string
	Reason  string
	Owner   string
	Expires string
}

// Problem reports why an entry is unusable; empty means valid.
func (e Entry) Problem() string {
	var missing []string
	if strings.TrimSpace(e.Reason) == "" {
		missing = append(missing, "reason")
	}
	if strings.TrimSpace(e.Owner) == "" {
		missing = append(missing, "owner")
	}
	if !reDate.MatchString(e.Expires) {
		missing = append(missing, "expires=YYYY-MM-DD")
	} else if _, err := time.Parse(suppress.DateLayout, e.Expires); err != nil {
		missing = append(missing, "a valid expires date")
	}
	if len(missing) == 0 {
		return ""
	}
	return "missing " + strings.Join(missing, ", ")
}

// Scan reads suppression comments from every scannable file.
func Scan(repo *source.Repo) []Entry {
	var out []Entry
	for _, f := range repo.Scannable() {
		b, err := repo.Read(f.Path)
		if err != nil || !strings.Contains(string(b), "foundry-doctor:") {
			continue
		}
		for i, l := range source.Lines(b) {
			m := reMarker.FindStringSubmatch(l)
			if m == nil {
				continue
			}
			e := Entry{File: f.Path, Line: i + 1}
			for _, id := range strings.Split(m[1], ",") {
				e.Rules = append(e.Rules, strings.TrimSpace(id))
			}
			for _, a := range reAttr.FindAllStringSubmatch(m[2], -1) {
				v := a[2]
				if v == "" {
					v = a[3]
				}
				switch a[1] {
				case "reason":
					e.Reason = v
				case "owner":
					e.Owner = v
				case "expires":
					e.Expires = v
				}
			}
			out = append(out, e)
		}
	}
	return out
}

// Apply marks suppressed findings in place and returns diagnostic findings
// for invalid and expired comments.
func Apply(entries []Entry, fs []sdk.Finding, now time.Time) []sdk.Finding {
	var extra []sdk.Finding
	for _, e := range entries {
		if p := e.Problem(); p != "" {
			f := sdk.Finding{RuleID: InvalidRuleID, RuleVersion: 1, Severity: sdk.SeverityWarning,
				Resource:       sdk.ResourceRef{Type: "inline-suppression", Name: strings.Join(e.Rules, ",")},
				Location:       sdk.Location{File: e.File, Line: e.Line},
				Evidence:       fmt.Sprintf("inline suppression for %s is %s; it suppresses nothing", strings.Join(e.Rules, ", "), p),
				Recommendation: `Write foundry-doctor: ignore <rule> reason="why" owner="who" expires=YYYY-MM-DD.`,
				Confidence:     sdk.ConfidenceHigh, Key: fmt.Sprintf("inline:%d", e.Line)}
			f.Fingerprint = findings.Fingerprint(f)
			extra = append(extra, f)
			continue
		}
		se := suppress.Entry{Expires: e.Expires}
		if se.Expired(now) {
			f := sdk.Finding{RuleID: suppress.ExpiredRuleID, RuleVersion: suppress.ExpiredRuleVersion, Severity: sdk.SeverityError,
				Resource:       sdk.ResourceRef{Type: "inline-suppression", Name: strings.Join(e.Rules, ",")},
				Location:       sdk.Location{File: e.File, Line: e.Line},
				Evidence:       fmt.Sprintf("inline suppression for %s owned by %s expired on %s", strings.Join(e.Rules, ", "), e.Owner, e.Expires),
				Recommendation: "Fix the underlying finding, or renew the suppression with a new expiry and a current reason.",
				Confidence:     sdk.ConfidenceHigh, Key: fmt.Sprintf("inline:%d", e.Line)}
			f.Fingerprint = findings.Fingerprint(f)
			extra = append(extra, f)
			continue
		}
		for i := range fs {
			f := &fs[i]
			if f.Suppressed != nil || f.Location.File != e.File || (f.Location.Line != e.Line && f.Location.Line != e.Line+1) {
				continue
			}
			for _, id := range e.Rules {
				if id == f.RuleID {
					f.Suppressed = &sdk.Suppression{Reason: e.Reason, Owner: e.Owner, Expires: e.Expires}
					break
				}
			}
		}
	}
	findings.Sort(extra)
	return extra
}
