package shadow

import "testing"

func TestKeyKeepsShadowJobsInTheirOwnNamespace(t *testing.T) {
	if got := Key("u1", "seg-9"); got != "bshadow:u1/seg-9" {
		t.Fatalf("Key = %q", got)
	}
}
