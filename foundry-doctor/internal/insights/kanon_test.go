package insights

import "testing"

func TestEnforceKAnonymityBlanksSmallCohorts(t *testing.T) {
	rows := []map[string]any{
		{"team": "support", "user": "9f86d081884c7d65", "tokens": 500000.0, "users": 7.0},
		{"team": "legal", "user": "1a2b3c", "tokens": 20000.0, "users": 1.0},
		{"agent": "x", "tokens": 5.0}, // no users column: not a per-person row
	}
	if n := enforceKAnonymity(rows, 5); n != 1 {
		t.Fatalf("want 1 suppressed row, got %d", n)
	}
	if rows[0]["user"] != "9f86d081884c7d65" || rows[0]["tokens"] != 500000.0 {
		t.Fatalf("cohort at or above k changed: %v", rows[0])
	}
	small := rows[1]
	if small["team"] != "other" || small["user"] != "other" || small["tokens"] != nil || small["users"] != nil {
		t.Fatalf("cohort below k must be blanked, got %v", small)
	}
	if rows[2]["tokens"] != 5.0 {
		t.Fatalf("row without users changed: %v", rows[2])
	}
}
