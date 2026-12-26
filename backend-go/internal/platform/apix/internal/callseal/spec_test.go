package callseal

import "testing"

func TestTokenRequiresIssue(t *testing.T) {
	var zero Token
	if zero.Valid() || !Issue().Valid() {
		t.Fatal("only issued tokens may authorize synthetic calls")
	}
}
