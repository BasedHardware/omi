package memorystore

import (
	"encoding/base64"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

func TestListAllowance(t *testing.T) {
	now := &clock.Fixed{T: time.Unix(1, 0)}
	s := NewProduct(History{Clock: now}, crypt.Codec{}, "2", "")
	for range 2 {
		if !s.take() {
			t.Fatal("initial token missing")
		}
	}
	if s.take() {
		t.Fatal("initial allowance")
	}
	now.T = now.T.Add(time.Second)
	if s.take() {
		t.Fatal("in-flight limit exceeded")
	}
	s.release()
	if !s.take() {
		t.Fatal("refilled token unavailable")
	}
	s.release()
	s.release()
	now.T = now.T.Add(999 * time.Millisecond)
	if s.take() {
		t.Fatal("early refill")
	}
	now.T = now.T.Add(time.Millisecond)
	if !s.take() || s.take() {
		t.Fatal("expected one token")
	}
	s.release()
}

// Recorded with utils.memory.index_window_cursor.encode_cursor. The emulator
// rounds writes to microseconds before a route replay sees the snapshot.
func TestListBookmarkPython(t *testing.T) {
	const want = "elVhOMtDX2n8392jFg0FniA4ZlkzeAfCAehjtpTq1bp7ImlkIjoiYyIsImlzc3VlZCI6MTc2NzMyMzA0NSwic2NvcGUiOiIwZDE5N2QxZjhkMjY1OTIxNDkyMjRlMTlhNzQwMmJlYTQ0ZjI0YWI3N2IzMTk1M2U1Yzg2MmE2ODA3YTMxZGNjIiwidHMiOiIyMDI2LTAxLTAyVDAxOjAwOjAwLjEyMzQwMDc4OVoiLCJ2IjoxfQ"
	s := Product{Clock: &clock.Fixed{T: time.Unix(1767323045, 0)}, Cursors: MCPCursors{Key: "synthetic-cursor-key"}}
	w := listWalk{uid: "uid-test-w1", indexWindow: true}
	w.streams[1].after = memoryPoint{time.Date(2026, 1, 2, 1, 0, 0, 123400789, time.UTC), "c"}
	token, err := s.listCursor(&w)
	if err != nil {
		t.Fatal(err)
	}
	raw, err := base64.RawURLEncoding.DecodeString(strings.Split(token, ".")[1])
	if err != nil || !strings.Contains(string(raw), want) {
		t.Fatalf("Python bookmark missing: %s, %v", raw, err)
	}
}
