package memorystore

import (
	"strings"
	"testing"
	"time"
)

func TestMCPMixedCursorAuthority(t *testing.T) {
	now := time.Date(2026, 8, 10, 0, 0, 0, 0, time.UTC)
	c := MCPCursors{Key: strings.Repeat("a", 32), TTL: time.Hour}
	state := memoryResume{
		After: [3]memoryPoint{{now, "c"}, {now.Add(-time.Hour), "u"}, {now.Add(-2 * time.Hour), "h"}},
		Done:  [3]bool{false, true, false},
	}
	token, err := c.seal("owner", state, now)
	if err != nil {
		t.Fatal(err)
	}
	var next memoryResume
	if err = c.open("owner", token, &next, now); err != nil || next != state {
		t.Fatalf("lost independent stream positions: %+v %v", next, err)
	}
	for _, tc := range []struct {
		owner, token, key string
		at                time.Time
	}{
		{"other", token, c.Key, now},
		{"owner", token + "a", c.Key, now},
		{"owner", token, "", now},
		{"owner", token, "different", now},
		{"owner", token, c.Key, now.Add(2 * time.Hour)},
	} {
		verifier := MCPCursors{Key: tc.key, TTL: c.TTL}
		if verifier.open(tc.owner, tc.token, &next, tc.at) == nil {
			t.Fatal("invalid continuation accepted")
		}
	}
	if _, err = (MCPCursors{}).seal("owner", state, now); err == nil {
		t.Fatal("missing key signed a continuation")
	}
}

func TestMCPIndexBookmarkBinding(t *testing.T) {
	now := time.Date(2026, 8, 10, 0, 0, 0, 123456000, time.UTC)
	c := MCPCursors{Key: strings.Repeat("a", 32), TTL: time.Hour}
	token, err := c.bookmark("owner", "created_at", memoryPoint{now, "a"}, now)
	if err != nil {
		t.Fatal(err)
	}
	p := streamPosition{Stamp: now.UnixMicro(), ID: "a", Index: token}
	if _, err = c.openBookmark("owner", "updated_at", p, now); err == nil {
		t.Fatal("cross-stream position accepted")
	}
	p.Stamp++
	if _, err = c.openBookmark("owner", "created_at", p, now); err == nil {
		t.Fatal("inconsistent timestamp accepted")
	}
}
