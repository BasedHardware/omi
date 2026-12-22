package main

import (
	"crypto/sha256"
	"encoding/json"
	"slices"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchconv"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// failAsOldWorker leaves the row a worker without resends wrote for a failed vendor send.
func (f *handoverFixture) failAsOldWorker(route session.Route) {
	f.t.Helper()
	f.admitVendor(route)
	f.loseVendor(route)
	f.exec("UPDATE session_chunks SET state='failed',lease_until=NULL,settled_at=now(),paid=true WHERE state='reserved'")
}

func (f *handoverFixture) reopen(limit int) {
	f.t.Helper()
	if err := f.gpu.store.ReopenFailedVendor(f.t.Context(), limit); err != nil {
		f.t.Fatal(err)
	}
}

func TestVendorRecoverySendsOnceMore(t *testing.T) {
	for first, second := range map[session.Route]session.Route{session.Modulate: session.Soniox, session.Soniox: session.Modulate} {
		t.Run(string(first), func(t *testing.T) {
			f := newHandoverFixture(t)
			f.failAsOldWorker(first)
			f.reopen(0)
			f.want(session.Failed, first)
			f.reopen(1)
			f.want(session.Pending, second)
			f.fail(second, refusingVendor{})
			f.reopen(1)
			f.wantExhausted(second, "unresolved")
		})
	}
}

func TestVendorRecoveryRespectsEveryFence(t *testing.T) {
	for name, fence := range map[string]string{
		"deleted":            "UPDATE sessions SET deleted_at=now()",
		"queued deletion":    "INSERT INTO session_privacy_purges(uid,conversation_id) SELECT uid,session_id FROM sessions",
		"privacy changed":    "INSERT INTO session_owner_privacy(uid,revision,generation,memo_token,refused,deleting) VALUES ('owner',now(),1,'',false,false)",
		"handed back":        "INSERT INTO session_engine_seals(uid,sealed_through) VALUES ('owner',1)",
		"allowance hold":     "UPDATE queue_tenants SET entitlement_check_at=now()+interval '1 hour'",
		"audio expiring":     "UPDATE session_chunks SET received_at=now()-interval '7 days'",
		"audio removed":      "UPDATE session_chunks SET object_uri=NULL,object_generation=NULL",
		"never sent":         "UPDATE session_chunks SET authorized_at=NULL",
		"journal":            `UPDATE session_chunks SET metadata=metadata||'{"journal_content":"x"}'`,
		"recording":          "UPDATE session_chunks SET kind='native_record'",
		"already sent twice": `UPDATE session_chunks SET metadata=metadata||'{"vendor_resend":"refused"}'`,
	} {
		t.Run(name, func(t *testing.T) {
			f := newHandoverFixture(t)
			f.failAsOldWorker(session.Modulate)
			f.exec(fence)
			f.reopen(10)
			f.want(session.Failed, session.Modulate)
		})
	}
	t.Run("refused", func(t *testing.T) {
		f := newHandoverFixture(t)
		f.failAsOldWorker(session.Modulate)
		if err := f.privacy.Apply(t.Context(), sessionprivacy.Notice{UID: "owner", Revision: time.Unix(1234, 0), Refused: true}); err != nil {
			t.Fatal(err)
		}
		f.reopen(10)
		f.want(session.Failed, session.Modulate)
	})
}

// The recovered words reach the conversation as any late result does, whether it
// was already published from its other audio or discarded as empty.
func TestRecoveredVendorChunkReachesItsConversation(t *testing.T) {
	for name, sibling := range map[string]bool{"published conversation": true, "discarded conversation": false} {
		t.Run(name, func(t *testing.T) {
			f := newHandoverFixture(t)
			db := docstoretest.Open(t)
			ctx := t.Context()
			owner := db.Raw.Collection("users").Doc("owner")
			if _, err := owner.Set(ctx, map[string]any{"data_protection_level": "standard"}); err != nil {
				t.Fatal(err)
			}
			now := time.Now()
			codec := crypt.New("0123456789abcdef0123456789abcdef")
			writer := batchconv.SessionWriter{Docs: db.Store, Codec: codec, Clock: clock.Fixed{T: now}, Count: func(string, string, int) {}}
			f.failAsOldWorker(session.Modulate)
			sid := f.want(session.Failed, session.Modulate).SessionID
			publish := func() {
				t.Helper()
				// One pass creates the conversation and the next flushes it.
				for range 2 {
					f.tenant(func(a queue.Admitting) error {
						return f.gpu.store.Publish(ctx, a, sid, now.Add(5*time.Minute), writer)
					})
				}
			}
			if sibling {
				f.tenant(func(a queue.Admitting) error {
					key := session.Key("owner", handoverKeyStart+10, sha256.Sum256([]byte("clip")))
					row, _, err := f.gpu.store.Admit(ctx, a, session.Chunk{UID: "owner", Key: key,
						CaptureStart: handoverKeyStart + 10, CaptureEnd: handoverKeyStart + 20, State: session.Pending, Route: session.Soniox,
						Object:   session.ObjectRef{URI: handoverURI("owner", key), Generation: 7},
						Metadata: json.RawMessage(`{"engine_epoch":1,"vendor_spans":[{"start":0,"end":6}]}`)})
					if row.SessionID != sid {
						t.Fatalf("sibling joined %q, want %q", row.SessionID, sid)
					}
					return err
				})
				f.vendor(session.Soniox, &countingVendor{words: heardWords()})
			}
			publish()
			f.reopen(10)
			f.want(session.Pending, session.Soniox)
			late := heardWords()
			late[0].Text = "recovered"
			f.vendor(session.Soniox, &countingVendor{words: late})
			publish()

			var conversation string
			if err := f.pool.QueryRow(ctx, "SELECT conversation_id FROM sessions WHERE revision=flushed AND revision>0").Scan(&conversation); err != nil {
				t.Fatal(err)
			}
			snapshot, err := owner.Collection("conversations").Doc(conversation).Get(ctx)
			if err != nil {
				t.Fatal(err)
			}
			raw, err := json.Marshal(map[string]any{"base64": snapshot.Data()["transcript_segments"]})
			if err != nil {
				t.Fatal(err)
			}
			segments, err := codec.Decode("owner", crypt.Transcript{Segments: raw, Compressed: true})
			if err != nil {
				t.Fatal(err)
			}
			encoded, err := json.Marshal(segments)
			if err != nil {
				t.Fatal(err)
			}
			var transcript []struct {
				Text string `json:"text"`
			}
			if err := json.Unmarshal(encoded, &transcript); err != nil {
				t.Fatal(err)
			}
			if !slices.ContainsFunc(transcript, func(line struct {
				Text string `json:"text"`
			}) bool {
				return line.Text == "Recovered" || line.Text == "Recovered word"
			}) {
				t.Fatalf("recovered words missing: %+v", transcript)
			}
		})
	}
}
