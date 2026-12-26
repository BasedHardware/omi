package adminopstailstore

import "testing"

func TestTicketIndexString(t *testing.T) {
	if got, err := indexString("A&<🥾è"); err != nil || got != `"A&<\ud83e\udd7e\u00e8"` {
		t.Errorf("ticket owner encoded as %s", got)
	}
}
