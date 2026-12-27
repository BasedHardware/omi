package stagedtaskstore

import (
	"testing"
)

func TestCandidateWriterTicketsOverlap(t *testing.T) {
	h := openResolutionHarness(t)
	ctx := t.Context()
	key := promoteVersionKey(h.uid)
	compat := compatibilityVersionKey(h.uid)
	first := h.store.beginCandidateWrite(ctx, h.uid)
	second := h.store.beginCandidateWrite(ctx, h.uid)
	h.expectRedisValue(key, "!busy")

	first()
	h.expectRedisValue(key, "!busy")
	firstVersion, found, err := h.store.redis.Get(ctx, compat)
	if err != nil || !found {
		t.Fatalf("first writer did not invalidate compatibility cache: %q, %t, %v", firstVersion, found, err)
	}
	second()
	h.assertPublishedVersion()
	lastVersion, _, err := h.store.redis.Get(ctx, compat)
	if err != nil || lastVersion == firstVersion {
		t.Fatalf("second writer failed to rotate compatibility: %q, %v", lastVersion, err)
	}
	for _, versionKey := range []string{key, compat} {
		reply, err := h.store.redis.Do(ctx, "TTL", versionKey)
		if err != nil || reply.Int > 604800 || reply.Int < 604790 {
			t.Fatalf("version TTL = %d, %v", reply.Int, err)
		}
	}
}

func TestCandidateWriterWithUnconfirmedBeginPoisonsTicket(t *testing.T) {
	h := openResolutionHarness(t)
	key := promoteVersionKey(h.uid)
	if _, err := h.store.redis.Do(t.Context(), "SET", key+":writers", "wrong Redis type"); err != nil {
		t.Fatal(err)
	}
	finish := h.store.beginCandidateWrite(t.Context(), h.uid)
	if _, err := h.store.redis.Do(t.Context(), "DEL", key+":writers"); err != nil {
		t.Fatal(err)
	}
	finish()
	h.expectRedisValue(key, "!busy")
	reply, err := h.store.redis.Do(t.Context(), "HGET", key+":writers", "poison")
	if err != nil || reply.Str != "1" {
		t.Fatalf("poison field = %q, %v", reply.Str, err)
	}
}

func (h *resolutionHarness) expectRedisValue(key, want string) {
	h.t.Helper()
	got, found, err := h.store.redis.Get(h.t.Context(), key)
	if err != nil || !found || got != want {
		h.t.Fatalf("version = %q, %t, %v; want %q", got, found, err, want)
	}
}
