package speakerstailstore

import (
	"bytes"
	"compress/zlib"
	"context"
	"encoding/json"
	"errors"
	"net/url"
	"os"
	"strings"
	"testing"
	"time"

	api "github.com/BasedHardware/omi/backend-go/internal/api/speakerstail"
	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

type services struct {
	docs                   *docstore.Store
	clips, deleted, played int
	selected               int
	fail                   bool
}

func (f *services) Matches(ctx context.Context, c apix.Call, id string) ([]api.Match, error) {
	uid := c.Tenant()
	err := f.docs.FencedRead(ctx, c, uid, func(tx *docstore.Tx) error {
		_, person, e := get(tx, uid, "people", id)
		if e != nil {
			return e
		}
		if len(person) == 0 {
			return api.ErrMissing
		}
		return nil
	})
	if err != nil {
		return nil, err
	}
	return []api.Match{{ConversationID: "c", MatchLevel: "strong"}}, nil
}

func (f *services) Select(_ context.Context, _ apix.Call, excerpt bool, rows []api.Conversation, _ State) ([]api.Prompt, error) {
	f.selected++
	if !excerpt || len(rows) != 1 {
		return nil, api.ErrStale
	}
	return []api.Prompt{{ID: "issued", ConversationID: "c", Kind: "identify"}}, nil
}

func (f *services) OwnerAnswer(context.Context, apix.Call, api.Answer) (api.AnswerResult, error) {
	return api.AnswerResult{}, api.ErrStale
}

func (f *services) VerifiedPCM(_ context.Context, _ apix.Call, src ClipSource) ([]byte, error) {
	f.clips++
	if src.Window.Start != 0 || len(src.Files) == 0 {
		return nil, api.ErrNoAudio
	}
	return make([]byte, 32000), nil
}

func (f *services) Played(context.Context, apix.Call, ClipSource, [32]byte) error {
	f.played++
	return nil
}

func (f *services) DeleteProfile(context.Context, apix.Call, string) error { f.deleted++; return nil }

func (f *services) Assignment(_ *docstore.Tx, _ string, d Decision) (Retraction, error) {
	if f.fail {
		return Retraction{}, api.ErrBusy
	}
	return Retraction{Removed: []string{"obsolete"}, Queued: d.Train}, nil
}

func (f *services) RetractRecurring(*docstore.Tx, string, row) error { return nil }

type bench struct {
	docstoretest.Bench
	store *Store
	svc   *services
	uid   string
}

func open(t *testing.T) bench {
	t.Helper()
	r := redistest.Open(t, os.Getenv)
	db := docstoretest.Open(t)
	f := &services{docs: db.Store}
	s := &Store{StageConversation: func(tx *docstore.Tx, _ finalization.Ref, ref docstore.Ref, m map[string]any, _ time.Time) error {
		return tx.Update(ref, m)
	}, Reveal: decodeFixture, Docs: db.Store, Redis: r, Clock: clock.Fixed{T: time.Unix(1800000000, 0).UTC()}, History: f.Matches, Evidence: f, Audio: f, Effects: f}
	s.PickerRows = func(docstore.TenantReadTx, string, api.PickerQuery, string) PickerRows {
		return PickerRows{Prepare: func(_ string, m row) (row, error) { return m, nil }, Hidden: func(row) bool { return false }}
	}
	return bench{db, s, f, redistest.Unique(t, "voice")}
}

func (b bench) put(t *testing.T, path string, m row) {
	t.Helper()
	if _, err := b.Raw.Doc(path).Set(t.Context(), m); err != nil {
		t.Fatal(err)
	}
}

func (b bench) read(t *testing.T, path string) row {
	t.Helper()
	v, err := b.Raw.Doc(path).Get(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	return v.Data()
}

func (b bench) seed(t *testing.T) {
	t.Helper()
	root := "users/" + b.uid
	b.put(t, root, row{"speaker_auto_enroll_people": []string{"p"}, "private_cloud_sync_enabled": true, "store_recording_permission": true, "data_protection_level": "standard", "subscription": row{"plan": "plus", "status": "active", "current_period_end": 1900000000}})
	b.put(t, root+"/people/p", row{"id": "p", "name": "P", "speaker_auto_enroll_pool": "sensitive", "speaker_embedding": []float64{1}})
	b.put(t, root+"/conversations/c", row{"id": "c", "created_at": b.store.Clock.Now(), "private": "secret", "audio_files": []row{{"duration": 12}}, "transcript_segments": []row{{"id": "s", "speaker": "SPEAKER_02", "speaker_id": 2, "text": "hello", "start": 0, "end": 1}}})
}

func (b bench) request(t *testing.T, index int, body, query string, want int, contains string) apix.Output {
	t.Helper()
	r := api.Unit(api.Ports{Speakers: b.store}).Routes[index]
	q, err := url.ParseQuery(query)
	if err != nil {
		t.Fatal(err)
	}
	c := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Tenant: b.uid}, Unit: "speakerstail", Method: r.Method, Pattern: r.Pattern})
	in := apix.Input{Body: []byte(body), Path: func(k string) string {
		return map[string]string{"conversation_id": "c", "speaker_id": "2", "person_id": "p"}[k]
	}, Query: func(k string) []string { return q[k] }}
	out, err := r.Handle(t.Context(), c, in)
	if e, ok := errors.AsType[*apix.Error](err); ok {
		out.Status = e.Status
		out.Body = e.Detail
		out.Header = e.Header
	} else if err != nil {
		t.Fatal(err)
	}
	if out.Status == 0 {
		out.Status = 200
	}
	raw, e := json.Marshal(out.Body)
	if e != nil {
		t.Fatal(e)
	}
	if out.Status != want || !strings.Contains(string(raw), contains) || strings.Contains(string(raw), "secret") {
		t.Fatalf("%s %s: %d %.300s, want %d %q", r.Method, r.Pattern, out.Status, raw, want, contains)
	}
	return out
}

func decodeFixture(_ crypt.Codec, _ string, value any, compressed bool) (any, error) {
	if !compressed {
		return value, nil
	}
	raw, ok := value.([]byte)
	if !ok {
		return nil, errors.New("expected compressed receipt")
	}
	zr, err := zlib.NewReader(bytes.NewReader(raw))
	if err != nil {
		return nil, err
	}

	var receipt row
	err = json.NewDecoder(zr).Decode(&receipt)
	return receipt, errors.Join(err, zr.Close())
}
