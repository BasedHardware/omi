package docstore_test

import (
	"errors"
	"maps"
	"strings"
	"testing"
	"time"

	"google.golang.org/grpc/codes"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

const withheldSource = "hidden restricted"

// A capture with an untrusted clock counts only from 15 minutes before its device was paired.
func TestSourceStatesWithholdUntrustedCapturesFromBeforePairing(t *testing.T) {
	paired := time.Date(2026, 12, 1, 12, 0, 0, 0, time.UTC)
	early, late := paired.Add(-time.Hour), paired.Add(-10*time.Minute)
	capture := func(start any, extra map[string]any) map[string]any {
		row := map[string]any{"capture_time_trust": "untrusted", "started_at": start}
		maps.Copy(row, extra)
		return row
	}
	rows := map[string]map[string]any{
		"early": capture(early, nil), "late": capture(late, nil), "text": capture("2026-12-01T11:00:00Z", nil),
		"late-text": capture("2026-12-01 12:50:00.5+01:00", nil), "no-time": capture("noon", nil),
		"epoch": capture(paired.Unix(), nil), "undated": capture(nil, nil),
		"trusted":     {"capture_time_trust": "trusted", "started_at": early},
		"manual":      capture(early, map[string]any{"manual_end": true}),
		"opened":      capture(early, map[string]any{"early_recording_opened": true}),
		"not-opened":  capture(early, map[string]any{"early_recording_opened": "yes"}),
		"old-device":  capture(early, map[string]any{"client_device_id": "OLD"}),
		"bad-device":  capture(late, map[string]any{"device_key": int64(1)}),
		"into-early":  {"deleted": true, "sync_merged_into": "early"},
		"into-opened": {"deleted": true, "sync_merged_into": "opened"},
	}
	want := map[string]string{"late": "", "late-text": "", "epoch": "", "trusted": "", "manual": "", "opened": "", "old-device": "", "into-opened": ""}
	for _, id := range []string{"early", "text", "no-time", "undated", "not-opened", "bad-device", "into-early"} {
		want[id] = withheldSource
	}
	b := open(t)
	documents := map[string]map[string]any{"users/owner": {
		"paired_pendants": map[string]any{"old": map[string]any{"first_paired_at": paired.AddDate(0, -1, 0)}},
	}}
	for id, row := range rows {
		documents["users/owner/conversations/"+id] = row
	}
	b.SetAll(t, documents)
	// The earliest pairing of any device holds for a capture that names none.
	checkStates(t, b.Store, map[string]string{"early": "", "old-device": "", "undated": withheldSource})

	// Without a paired device of its own, a capture is measured against the account.
	documents["users/owner"] = map[string]any{"created_at": paired}
	want["old-device"] = withheldSource
	b.SetAll(t, documents)
	checkStates(t, b.Store, want)
	// An account without any date cannot clear a capture.
	documents["users/owner"] = map[string]any{"name": "x"}
	b.SetAll(t, documents)
	checkStates(t, b.Store, map[string]string{"late": withheldSource, "trusted": "", "opened": ""})
}

// A card is made from recordings. Each must be there, name the card, and have lost no time inside it.
func TestSourceStatesFollowTheRecordingsBehindACard(t *testing.T) {
	at := func(minute int) time.Time { return time.Date(2026, 12, 1, 12, minute, 0, 0, time.UTC) }
	span := func(from, to int) map[string]any { return map[string]any{"start": at(from), "end": at(to)} }
	claim := func(id string, from, to int) map[string]any {
		c := span(from, to)
		c["conversation_id"] = id
		return c
	}
	documents := map[string]map[string]any{
		"users/owner/deleted_conversations/marked":                 {},
		"users/owner/deleted_conversations/audio-marked-recording": {},
	}
	conversation := func(id string, row map[string]any) { documents["users/owner/conversations/"+id] = row }
	conversation("live", map[string]any{"title": "x"})
	conversation("held", map[string]any{"held": true})
	conversation("flagged", map[string]any{"deleted": true})
	conversation("moved", map[string]any{"deleted": true, "sync_merged_into": "live"})
	conversation("moved-held", map[string]any{"deleted": true, "sync_merged_into": "held"})
	want := map[string]string{}
	// card stores a card of minutes 0 to 10 made from one recording, which claims all of it.
	card := func(name, state string, recording map[string]any) {
		row := map[string]any{"recording": true, "claims": []any{claim(name, 0, 10)}, "started_at": at(0), "finished_at": at(30)}
		maps.Copy(row, recording)
		conversation("audio-"+name, row)
		conversation(name, map[string]any{"v3_recording_ids": []any{"audio-" + name}, "started_at": at(0), "finished_at": at(10)})
		want[name] = state
	}
	both := func(name string, other map[string]any) map[string]any {
		return map[string]any{"claims": []any{claim(name, 0, 10), other}}
	}
	card("whole", "", nil)
	card("marked-recording", withheldSource, nil)
	card("erased", withheldSource, map[string]any{"held": true})
	card("deleted-recording", withheldSource, map[string]any{"deleted": true})
	card("locked-recording", withheldSource, map[string]any{"is_locked": true})
	card("foreign-recording", withheldSource, map[string]any{"owner_uid": "other"})
	card("unclaimed", withheldSource, map[string]any{"claims": []any{}})
	card("bad-claims", withheldSource, map[string]any{"claims": "x"})
	card("bad-clock", withheldSource, map[string]any{"claims": []any{map[string]any{"conversation_id": "bad-clock"}}})
	card("early-recording", withheldSource, map[string]any{"capture_time_trust": "untrusted"})
	card("live-neighbour", "", both("live-neighbour", claim("live", 5, 20)))
	card("gone-neighbour", withheldSource, both("gone-neighbour", claim("marked", 5, 20)))
	card("gone-later", "", both("gone-later", claim("marked", 10, 20)))
	card("cut", withheldSource, map[string]any{"deleted_spans": []any{span(2, 3)}})
	card("cut-later", "", map[string]any{"deleted_spans": []any{span(12, 13)}})
	card("cut-waiting", "", map[string]any{"send_blocked_spans": []any{span(8, 13)}})
	card("cut-unreadable", withheldSource, map[string]any{"deleted_spans": []any{map[string]any{}}})
	// The survivor of a merged recording must name it.
	merged := map[string]any{"deleted": true, "claims": nil, "sync_merged_into": "survivor"}
	card("merged-recording", "", merged)
	card("unnamed-merge", withheldSource, merged)
	card("half-merge", withheldSource, map[string]any{"sync_merged_into": "survivor"})
	conversation("survivor", map[string]any{"recording": true, "sync_merged_from": []any{"audio-merged-recording", "audio-half-merge"},
		"claims": []any{claim("merged-recording", 0, 10), claim("unnamed-merge", 0, 10), claim("half-merge", 0, 10)}})

	plain := func(name, state string, row map[string]any) {
		conversation(name, row)
		want[name] = state
	}
	plain("no-recordings", "", map[string]any{"v3_recording_ids": []any{}})
	plain("absent-recording", withheldSource, map[string]any{"v3_recording_ids": []any{"nowhere"}})
	plain("self", withheldSource, map[string]any{"v3_recording_ids": []any{"self"}})
	plain("bad-recording", withheldSource, map[string]any{"v3_recording_ids": []any{"a/b"}})
	plain("no-list", withheldSource, map[string]any{"v3_recording_ids": "whole"})
	for source, state := range map[string]string{
		"live": "", "absent": "", "moved": "", "marked": withheldSource, "held": withheldSource,
		"flagged": withheldSource, "moved-held": withheldSource, "a/b": withheldSource,
	} {
		plain("claims-"+strings.ReplaceAll(source, "/", "-"), state, map[string]any{"claims": []any{claim(source, 0, 10)}})
	}
	plain("claims-text", withheldSource, map[string]any{"claims": "live"})
	plain("into-erased", withheldSource, map[string]any{"deleted": true, "sync_merged_into": "erased"})
	plain("into-whole", "", map[string]any{"deleted": true, "sync_merged_into": "whole"})

	b := open(t)
	b.SetAll(t, documents)
	checkStates(t, b.Store, want)
	for name, path := range map[string]string{
		"recording": "/conversations/audio-whole", "recording marker": "/deleted_conversations/audio-whole",
		"neighbour marker": "/deleted_conversations/live",
	} {
		id := "whole"
		if name == "neighbour marker" {
			id = "live-neighbour"
		}
		err := b.Refusing(t, codes.PermissionDenied, path).ReadTenant(t.Context(), &alive{tenant: "owner"}, func(tx docstore.TenantReadTx) error {
			_, err := tx.SourceStates([]string{id}, sourceRule())
			return err
		})
		if !errors.Is(err, docstore.ErrDeletionsUnread) {
			t.Errorf("%s unread: %v", name, err)
		}
	}
}
