package rules

import (
	"testing"
	"time"
)

func TestBatchPolicyIsNarrowerThanARequestHint(t *testing.T) {
	p := BatchPolicy{Platform: "android", Source: "phone", Language: "en", Primary: "en", Expected: []string{"en"}, PrivateSync: true, Outbox: true, Pusher: true, Reconnect: true, QuietCheck: true}
	if !p.Eligible() {
		t.Fatal("supported batch profile refused")
	}
	for _, flag := range []*bool{&p.PrivateSync, &p.Outbox, &p.Pusher, &p.Reconnect, &p.QuietCheck, &p.CustomSTT, &p.BYOK, &p.Onboarding, &p.MultiChannel, &p.FirstRun, &p.LocalPreview} {
		*flag = !*flag
		if p.Eligible() {
			t.Fatal("unsupported policy admitted")
		}
		*flag = !*flag
	}
	p.Expected = []string{"en", "fr"}
	if p.Eligible() {
		t.Fatal("admitted unsupported profile")
	}
}

func TestBatchDisconnectBounds(t *testing.T) {
	now := time.Unix(10000, 0)
	for _, tc := range []struct {
		drop, quiet, boundary int
		terminal, audio       bool
		want                  int
	}{
		{0, 120, 240, false, true, 60}, {-10, 120, 240, false, true, 50}, {0, 25, 30, false, true, 25}, {0, 25, 15, false, true, 15},
		{0, 25, 30, true, true, 0}, {0, 25, 30, false, false, 0}, {-70, 25, 30, false, true, 0},
	} {
		at := func(n int) time.Time { return now.Add(time.Duration(n) * time.Second) }
		if got := DisconnectDeadline(now, at(tc.drop), at(tc.quiet), at(tc.boundary), time.Minute, tc.terminal, tc.audio); !got.Equal(at(tc.want)) {
			t.Errorf("%+v: %v", tc, got)
		}
	}
}
