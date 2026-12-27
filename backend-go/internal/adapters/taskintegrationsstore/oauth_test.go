package taskintegrationsstore

import "testing"

func TestStateOwnerMatchesPythonJSON(t *testing.T) {
	got, err := ownerJSON("a<&>é🌙\x7f\\\"")
	if err != nil || got != `"a<&>\u00e9\ud83c\udf19\u007f\\\""` {
		t.Fatalf("owner JSON %q, %v", got, err)
	}
}
