package kql

import (
	"strings"
	"testing"
)

func params() Params {
	return Params{Window: "7d", MaxRows: 5000, RunKey: strings.Repeat("ab", 32), KAnonymity: 5}
}

func TestCatalogueStaticCheckAndRender(t *testing.T) {
	qs, err := Catalogue()
	if err != nil {
		t.Fatal(err)
	}
	if len(qs) < 25 {
		t.Fatalf("catalogue has %d queries", len(qs))
	}
	m, err := DefaultAttributes()
	if err != nil {
		t.Fatal(err)
	}
	for _, q := range qs {
		text, err := Render(q, params(), m)
		if err != nil {
			t.Fatalf("%s: %v", q.ID, err)
		}
		if strings.Contains(text, "{{") {
			t.Fatalf("%s: unrendered placeholder", q.ID)
		}
		if err := Verify(text); err != nil {
			t.Fatalf("%s: rendering does not verify: %v", q.ID, err)
		}
	}
}

func TestVerifyRejectsTamperedQueries(t *testing.T) {
	qs, _ := Catalogue()
	m, _ := DefaultAttributes()
	text, _ := Render(qs[0], params(), m)
	for _, bad := range []string{
		text + "\n| union AppTraces",
		strings.Replace(text, "| summarize", "| project Properties | summarize", 1),
		"AppTraces | take 10",
		strings.Replace(text, "ago(7d)", "ago(7d) or true", 1),
	} {
		if Verify(bad) == nil {
			t.Fatalf("tampered query verified:\n%s", bad)
		}
	}
}

func TestStaticCheckRejects(t *testing.T) {
	base := "// id: KQL-X-001\n// title: t\n// audience: sre\n// attributes: model\n// params: window, maxRows\n// aggregates: true\n// lastVerified: 2026-12-20\n"
	for name, body := range map[string]string{
		"no summarize":     "{{table:spans}}\n| take {{param:maxRows}}",
		"whole properties": "{{table:spans}}\n| extend p = {{col:properties}}\n| summarize count() by tostring(p)\n| take {{param:maxRows}}",
		"no row cap":       "{{table:spans}}\n| summarize count()",
		"undeclared param": "{{table:spans}}\n| where x == \"{{param:runKey}}\"\n| summarize count()\n| take {{param:maxRows}}",
		"undeclared attr":  "{{table:spans}}\n| extend a = {{col:properties}}[\"{{attr:userId}}\"]\n| summarize count() by tostring(a)\n| take {{param:maxRows}}",
	} {
		if _, err := Parse(base + body); err == nil {
			t.Errorf("%s: static check passed", name)
		}
	}
	if _, err := Parse(strings.Replace(base, "aggregates: true", "aggregates: false", 1) + "{{table:spans}}\n| summarize count()\n| take {{param:maxRows}}"); err == nil {
		t.Error("aggregates: false passed")
	}
}

func TestAttributeMapRefusesContent(t *testing.T) {
	_, err := ParseAttributes([]byte(`{"schema":"insights-attributes-v1","tables":{"spans":"AppDependencies"},"columns":{},"attributes":{"x":"gen_ai.input.messages"}}`))
	if err == nil {
		t.Fatal("content attribute accepted")
	}
	_, err = ParseAttributes([]byte(`{"schema":"insights-attributes-v1","tables":{"spans":"AppDependencies | union X"},"columns":{},"attributes":{}}`))
	if err == nil {
		t.Fatal("injection in table name accepted")
	}
}

func TestTimespan(t *testing.T) {
	for in, want := range map[string]string{"P7D": "7d", "PT12H": "12h", "P1DT6H": "30h"} {
		if got, err := Timespan(in); err != nil || got != want {
			t.Errorf("Timespan(%s) = %s, %v", in, got, err)
		}
	}
	if _, err := Timespan("P1M"); err == nil {
		t.Error("P1M accepted")
	}
}
