package main

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// B+C covers B, which a closed conversation holds, and brings C, which fails. Deleting the first conversation
// must not refuse the phone's retry of C, unless it sends the deleted B again. After deleting C's own conversation the
// retry only confirms B, which its owner still has.
func TestDeletingACoveredRecordingKeepsTheRetryOfTheNewAudio(t *testing.T) {
	t.Parallel()
	for name, tc := range map[string]struct {
		deleted string
		resend  bool
		code    int
		pending int
	}{
		"the covered recording":             {"conv-1000", false, http.StatusOK, 1},
		"the covered recording, sent again": {"conv-1000", true, http.StatusGone, 0},
		"its own recording":                 {"conv-1010", false, http.StatusOK, 0},
	} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			ctx := t.Context()
			store, privacy, pool, q := openSessionHTTPTestStores(t)
			store.SecondTranscriber = true
			store.ReadDeletion = func(context.Context, docstore.Live, []docstore.DeletionBinding) (bool, error) { return false, nil }
			edge := sessionHTTP{queue: q, store: store, admitUpload: privacy.AdmitPrepared,
				intake: session.Intake{Queue: q, Store: store, Objects: &memoryObjects{}}}
			speech := func(last byte) []byte {
				wav := silentSessionWAV()
				wav[len(wav)-1] = last
				return wav
			}
			piece := func(at float64, last byte) sessionAudioWire {
				return sessionAudioWire{Bytes: speech(last), Capture: at, Route: session.GPU,
					Meta: session.Metadata{EngineEpoch: 1, Source: "omi", ClientDeviceID: "phone"}}
			}
			admit := func(content string, chunks []sessionAudioWire, covered ...session.IdempotencyKey) *httptest.ResponseRecorder {
				t.Helper()
				wire := sessionAdmissionWire{Version: 1, Files: 1, Lane: "fresh", Covered: covered, Chunks: chunks,
					ContentID: string(session.Key("owner", 0, sha256.Sum256([]byte(content))))}
				for _, chunk := range chunks {
					wire.Keys = append(wire.Keys, session.Key("owner", chunk.Capture, sha256.Sum256(chunk.Bytes)))
				}
				wire.Keys = append(wire.Keys, covered...)
				if len(covered) > 0 {
					wire.Epoch = 1
				}
				raw, err := json.Marshal(wire)
				if err != nil {
					t.Fatal(err)
				}
				response := httptest.NewRecorder()
				edge.admit(response, httptest.NewRequestWithContext(ctx, http.MethodPost, sessionAdmissionPath, bytes.NewReader(raw)),
					sessionOwnerProof{uid: "owner", funding: session.PlatformFunded})
				return response
			}
			exec := func(sql string) {
				t.Helper()
				if _, err := pool.Exec(ctx, sql); err != nil {
					t.Fatal(err)
				}
			}
			b, c := piece(1000, 0x7f), piece(1010, 0x3f)
			held := session.Key("owner", b.Capture, sha256.Sum256(b.Bytes))
			if first := admit("A+B", []sessionAudioWire{b}); first.Code != http.StatusOK {
				t.Fatalf("A+B = %d %s", first.Code, first.Body)
			}
			exec(`UPDATE session_chunks SET state='complete',settled_at=clock_timestamp()`)
			exec(`UPDATE sessions SET conversation_id='conv-1000',flushed=revision,dirty_since=NULL`)
			if closed, err := privacy.CloseConversation(ctx, "owner", "conv-1000"); err != nil || !closed {
				t.Fatalf("close = %t %v", closed, err)
			}
			if second := admit("B+C", []sessionAudioWire{c}, held); second.Code != http.StatusOK {
				t.Fatalf("B+C = %d %s", second.Code, second.Body)
			}
			exec(`UPDATE session_chunks SET state='failed' WHERE state='pending'`)
			exec(`UPDATE sessions SET conversation_id='conv-1010' WHERE conversation_id IS NULL`)

			if err := privacy.EnqueueConversation(ctx, "owner", tc.deleted); err != nil {
				t.Fatal(err)
			}
			remove := func(context.Context, string, string) error { return nil }
			for range 3 {
				if err := privacy.PurgeDue(ctx, sessionprivacy.Eraser{Begin: noHold, Remove: remove}); err != nil {
					t.Fatal(err)
				}
			}
			chunks, covered := []sessionAudioWire{c}, []session.IdempotencyKey{held}
			if tc.resend {
				chunks, covered = []sessionAudioWire{c, b}, nil
			}
			if retry := admit("B+C", chunks, covered...); retry.Code != tc.code {
				t.Fatalf("retry after deleting %s = %d %s", tc.deleted, retry.Code, retry.Body)
			}
			var pending, stored, total int
			if err := pool.QueryRow(ctx, `SELECT count(*) FILTER (WHERE state='pending'),count(*) FILTER (WHERE chunk_key=$1),count(*)
				FROM session_chunks`, held).Scan(&pending, &stored, &total); err != nil {
				t.Fatal(err)
			}
			if total != 1 || (tc.deleted == "conv-1000") != (stored == 0) {
				t.Fatal("deleted audio was stored again")
			}
			if pending != tc.pending {
				t.Fatalf("%d pieces to transcribe, want %d", pending, tc.pending)
			}
		})
	}
}
