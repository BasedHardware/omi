package conversationviews

import (
	"errors"
	"maps"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/disclosure"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func TestClaimedSourceDetailAndShare(t *testing.T) {
	f := newListFixture(t, clock.Fixed{T: listNow}, nil)
	f.store.WithMedia(shareIndexStub(ownerID), nil)
	at := listNow.Add(-time.Hour)
	claim := map[string]any{"conversation_id": "note", "start": at, "end": at.Add(7 * time.Second)}
	line := func(text string, start float64) map[string]any {
		return map[string]any{"text": text, "start": start, "end": start + 1, "speaker": "SPEAKER_00", "is_user": true}
	}
	card := map[string]any{
		"started_at": at, "finished_at": at.Add(7 * time.Second),
		"id": "note", "status": "completed", "source": "omi", "visibility": "public", "v3_derived": true,
		"v3_recording_ids": []any{"rec"}, "transcript_segments": []any{line("first line", 0), line("last line", 4)},
	}
	rec := map[string]any{
		"recording": false, "claims": []any{claim}, "transcript_segments": []any{line("source-only words", 8)},
		"structured": map[string]any{"title": "source-only title"}, "audio_files": []any{map[string]any{"id": "source-only audio"}},
	}
	check := func(owner, public int, cut bool) {
		t.Helper()
		f.capture("note", at, card)
		f.capture("rec", at, rec)
		link := httptest.NewRecorder()
		f.kit.Handler().ServeHTTP(link, httptest.NewRequestWithContext(t.Context(), http.MethodGet, "/v1/conversations/note/shared", nil))
		for res, status := range map[*httptest.ResponseRecorder]int{f.detail("note", ""): owner, link: public} {
			body := res.Body.String()
			if res.Code != status || strings.Contains(body, "source-only") || status == 200 && (!strings.Contains(body, "last line") || strings.Contains(body, "first line") == cut) {
				t.Fatalf("want %d cut=%t, got %d %s", status, cut, res.Code, body)
			}
		}
	}
	check(200, 200, false)
	err := f.bench.Store.ReadTenant(t.Context(), apitest.CallForTest(t, ownerID), func(tx docstore.TenantReadTx) error {
		strict := disclosure.New(tx, ownerID)
		detail := strict.WithClaimedSources()
		if _, _, err := detail.Project(card); err != nil {
			return errors.New("expected an authorized card in the shared cache")
		}
		other := maps.Clone(card)
		other["id"] = "other"
		if _, _, err := detail.Project(other); !errors.Is(err, disclosure.ErrHidden) {
			return errors.New("a cached source authorized a different card")
		}
		_, _, err := strict.Project(card)
		return err
	})
	if !errors.Is(err, disclosure.ErrHidden) {
		t.Fatal("strict projection", err)
	}
	card["visibility"] = "private"
	check(200, 404, false)
	card["visibility"] = "public"
	card["deleted"] = true
	check(404, 404, false)
	delete(card, "deleted")
	claim["conversation_id"] = "another"
	check(404, 404, false)
	claim["conversation_id"] = "note"
	delete(rec, "claims")
	check(404, 404, false)
	for _, invalid := range []any{[]any{}, "bad", []any{map[string]any{"conversation_id": "note"}}} {
		rec["claims"] = invalid
		check(404, 404, false)
	}
	rec["claims"] = []any{claim}
	rec["owner_uid"] = "another"
	check(404, 404, false)
	delete(rec, "owner_uid")
	for _, key := range []string{"deleted", "v3_audio_erased", "v3_audio_purge_pending", "is_locked", "pre_pairing_quarantined", "v3_claims_transferred_to"} {
		rec[key] = true
		check(404, 404, false)
		delete(rec, key)
	}
	f.capture("donor", at, map[string]any{"recording": true, "deleted": true, "sync_merged_into": "rec", "claims": []any{claim}})
	card["v3_recording_ids"] = []any{"donor"}
	check(404, 404, false)
	rec["sync_merged_from"] = []any{"donor"}
	check(200, 200, false)
	delete(rec, "claims")
	check(404, 404, false)
	rec["claims"] = []any{claim}
	card["v3_recording_ids"] = []any{"rec"}
	delete(rec, "sync_merged_from")
	rec["deleted_spans"] = []any{map[string]any{"start": at, "end": at.Add(2 * time.Second)}}
	check(200, 200, true)
	rec["recording"] = true
	check(200, 200, true)
	delete(rec, "recording")
	check(200, 200, true)
	f.mark("rec")
	check(404, 404, false)
}
