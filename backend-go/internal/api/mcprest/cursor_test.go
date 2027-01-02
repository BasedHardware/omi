package mcprest

import (
	"encoding/base64"
	"fmt"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/mcprest/rules"
)

func TestPythonListCursorVectors(t *testing.T) {
	t.Parallel()
	yes, no := true, false
	for _, tc := range []struct {
		completed  *bool
		start, end string
		fp, token  string
	}{
		{&yes, "2026-01-01T00:00:00Z", "", "5fee4c4604418afb", "eyJ2IjoxLCJrIjoicmVzdF9nZXRfYWN0aW9uX2l0ZW1zIiwidSI6InVpZC0xIiwicCI6eyJvZmZzZXQiOjEwMH0sImYiOiI1ZmVlNGM0NjA0NDE4YWZiIn0"},
		{nil, "", "", "787e45f3b5a4c06f", "eyJ2IjoxLCJrIjoicmVzdF9nZXRfYWN0aW9uX2l0ZW1zIiwidSI6InVpZC0xIiwicCI6eyJvZmZzZXQiOjEwMH0sImYiOiI3ODdlNDVmM2I1YTRjMDZmIn0"},
		{&no, "", "2026-03-31T23:59:59.5-07:00", "e621922232fa7d19", "eyJ2IjoxLCJrIjoicmVzdF9nZXRfYWN0aW9uX2l0ZW1zIiwidSI6InVpZC0xIiwicCI6eyJvZmZzZXQiOjEwMH0sImYiOiJlNjIxOTIyMjMyZmE3ZDE5In0"},
	} {
		fp := ListFingerprint(tc.completed, listDate(t, tc.start), listDate(t, tc.end))
		if fp != tc.fp {
			t.Fatalf("fingerprint %q, want %q", fp, tc.fp)
		}
		if token := EncodeOffset("uid-1", fp, 100); token != tc.token {
			t.Fatalf("Go minted %q, Python minted %q", token, tc.token)
		}
		if offset, err := DecodeOffset(tc.token, "uid-1", fp); err != nil || offset != 100 {
			t.Fatalf("Go decoded Python cursor as %d, %v", offset, err)
		}
	}
}

func listDate(t *testing.T, raw string) *string {
	t.Helper()
	if raw == "" {
		return nil
	}
	d, ok := rules.ParseDateTime(raw)
	if !ok {
		t.Fatal(raw)
	}
	s := d.ISOFormat()
	return &s
}

func TestCursorPositionValidation(t *testing.T) {
	t.Parallel()
	fp := ListFingerprint(nil, nil, nil)
	for _, fragment := range []string{`{"offset":true}`, `{"offset":1.0}`, `{"offset":null}`, `{"offset":-1}`, `{"offset":100001}`, `{"Offset":1}`, "null"} {
		if _, err := DecodeOffset(encodeCursor("uid", fp, fragment), "uid", fp); err == nil {
			t.Errorf("accepted %s", fragment)
		}
	}
	for _, token := range []string{
		"", "!", strings.Repeat("a", 4097), "abc\ndef",
		EncodeOffset("another-owner", fp, 10), EncodeOffset("uid", "wrong-fingerprint", 10),
		base64.RawURLEncoding.EncodeToString([]byte(fmt.Sprintf(`{"v":true,"k":"%s","u":"uid","f":"%s","p":{"offset":10}}`, cursorKind, fp))),
	} {
		if _, err := DecodeOffset(token, "uid", fp); err == nil {
			t.Errorf("accepted %q", token)
		}
	}
	for _, id := range []string{"", " ", "a/b"} {
		if _, err := DecodeKeyset(EncodeKeyset("uid", fp, Keyset{At: time.Unix(10, 123).UTC(), ID: id}), "uid", fp); err == nil {
			t.Errorf("accepted keyset ID %q", id)
		}
	}
}

func TestNanoKeysetAndASCII(t *testing.T) {
	t.Parallel()
	position := Keyset{At: time.Unix(10, 123456789).UTC(), ID: "<雪🙂>"}
	token := EncodeKeyset("é", "fp", position)
	body, err := base64.RawURLEncoding.DecodeString(token)
	if err != nil || string(body) != `{"v":1,"k":"rest_get_action_items","u":"\u00e9","p":{"ts":"1970-01-01T00:00:10.123456789Z","id":"<\u96ea\ud83d\ude42>"},"f":"fp"}` {
		t.Fatalf("%s %v", body, err)
	}
	got, err := DecodeKeyset(token, "é", "fp")
	if err != nil || !got.At.Equal(position.At) || got.ID != position.ID {
		t.Fatalf("%+v %v", got, err)
	}
}

func TestPythonCursorEdges(t *testing.T) {
	t.Parallel()
	for _, n := range []int{0, 100000} {
		if got, err := DecodeOffset(EncodeOffset("u", "fp", n), "u", "fp"); err != nil || got != n {
			t.Errorf("offset %d: %d %v", n, got, err)
		}
	}
	const stamp = "2026-01-02T12:00:00.000000Z"
	if got := EncodeKeyset("u", "fp", Keyset{At: time.Date(2026, 1, 2, 12, 0, 0, 0, time.UTC), ID: "a"}); got != encodeCursor("u", "fp", `{"ts":"`+stamp+`","id":"a"}`) {
		t.Error("whole second must include six zeros")
	}
	for _, p := range []string{`{"ts":"0000-01-01T00:00:00Z","id":"a"}`, `{"ts":"2026-01-01T00:00:00Z","id":"\u001c"}`, `{"ts":"2026-01-01T00:00:00Z","id":"` + "\xff" + `"}`} {
		if _, err := DecodeKeyset(encodeCursor("u", "fp", p), "u", "fp"); err == nil {
			t.Errorf("accepted %q", p)
		}
	}
}

func TestCursorLengthBoundary(t *testing.T) {
	t.Parallel()
	raw := `{"v":1,"k":"rest_get_action_items","u":"u","f":"fp","p":{"offset":7}}`
	raw += strings.Repeat(" ", 3072-len(raw))
	token := base64.RawURLEncoding.EncodeToString([]byte(raw))
	if n, err := DecodeOffset(token, "u", "fp"); len(token) != 4096 || err != nil || n != 7 {
		t.Fatalf("4096-char token: %d %v", n, err)
	}
	if _, err := DecodeOffset(base64.RawURLEncoding.EncodeToString([]byte(raw+" ")), "u", "fp"); err == nil {
		t.Error("accepted oversized token")
	}
}

func TestPythonSyncCursorVector(t *testing.T) {
	t.Parallel()
	const token = "eyJ2IjoxLCJrIjoicmVzdF9nZXRfYWN0aW9uX2l0ZW1zIiwidSI6InVpZC0xIiwicCI6eyJ0cyI6IjIwMjYtMDEtMDJUMTI6MDA6MDAuMDAwMDAwWiIsImlkIjoiYSJ9LCJmIjoiNzQwY2EyZjliZDIyOGRiNSJ9"
	fp := SyncFingerprint("2026-01-01T00:00:00+00:00")
	pos := Keyset{At: time.Date(2026, 1, 2, 12, 0, 0, 0, time.UTC), ID: "a"}
	if EncodeKeyset("uid-1", fp, pos) != token {
		t.Fatal("sync cursor differs from Python")
	}
	got, err := DecodeKeyset(token, "uid-1", fp)
	if err != nil || got.ID != pos.ID || !got.At.Equal(pos.At) {
		t.Fatalf("decoded Python sync cursor: %+v %v", got, err)
	}
}
