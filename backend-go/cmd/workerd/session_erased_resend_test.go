package main

import (
	"context"
	"crypto/sha256"
	"errors"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/speech"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// notice tells the store the owner's settings, each with a later revision.
func (f *resendFixture) notice(n sessionprivacy.Notice) {
	f.t.Helper()
	f.notices++
	n.UID, n.Generation, n.Revision = "owner", f.notices, time.Unix(1000+f.notices, 0)
	if err := f.privacy.Apply(f.t.Context(), n); err != nil {
		f.t.Fatal(err)
	}
}

// eraseWaiting ends waiting audio as cloud sync off did before accepted audio was still transcribed.
func (f *resendFixture) eraseWaiting() {
	f.t.Helper()
	f.notice(sessionprivacy.Notice{Refused: true, PurgeStaging: true})
	if f.cleanUp(); len(f.objects.staged) != 0 || f.one("SELECT count(*) FROM session_chunks WHERE state='failed' AND object_uri IS NULL") == 0 {
		f.t.Fatalf("%d copies left", len(f.objects.staged))
	}
}

// cleanUp runs the real cleanup until it is idle.
func (f *resendFixture) cleanUp() {
	f.t.Helper()
	f.exec("UPDATE session_privacy_purges SET retry_at=now()")
	for worked := true; worked; {
		var err error
		if worked, err = f.privacy.Purge(f.t.Context(), sessionprivacy.Eraser{Begin: noHold, Remove: func(_ context.Context, _, key string) error {
			delete(f.objects.staged, session.IdempotencyKey(key))
			return nil
		}}); err != nil {
			f.t.Fatal(err)
		}
	}
}

// staysClosed uploads the clip again with minutes left. It must change nothing.
func (f *resendFixture) staysClosed(handle string) {
	f.t.Helper()
	const state = "SELECT state||' '||route||' '||COALESCE(object_generation,0)||' '||attempts||' '||paid FROM session_chunks"
	read := func() (row string) {
		if err := f.pool.QueryRow(f.t.Context(), state).Scan(&row); err != nil {
			f.t.Fatal(err)
		}
		return row
	}
	before, staged, reserved := read(), len(f.objects.staged), f.reserved()
	receipt := f.mustSend(600, clipAt(handoverKeyStart))
	if after := read(); receipt.Inserted || after != before || len(f.objects.staged) != staged || f.objects.replaced != 0 || f.reserved() != reserved {
		f.t.Fatalf("resend: %+v, %q became %q, %d copies, reserved %v", receipt, before, after, len(f.objects.staged), f.reserved())
	}
	if _, withheld := f.status(handle); withheld || f.transcribe() != 0 {
		f.t.Fatalf("withheld %t", withheld)
	}
}

func (f *resendFixture) cloudSyncOn() { f.t.Helper(); f.notice(sessionprivacy.Notice{}) }

func TestAudioErasedByCloudSyncOffIsTranscribedWhenSentAgain(t *testing.T) {
	for name, tc := range map[string]struct {
		left    int64 // minutes at the first upload
		expired bool  // the hold ran out before the switch
	}{
		"it waited for minutes":            {},
		"its hold had run out":             {expired: true},
		"it had minutes and waited to run": {left: 600},
	} {
		t.Run(name, func(t *testing.T) {
			f := newResendFixture(t)
			handle := f.mustSend(tc.left, clipAt(handoverKeyStart)).Handle
			if tc.expired {
				f.expireHolds()
			}
			f.eraseWaiting()
			if _, err := f.send(600, clipAt(handoverKeyStart)); !errors.Is(err, queue.ErrErased) {
				t.Fatalf("taken while cloud sync is off: %v", err)
			}
			f.want(session.Failed, session.GPU)
			f.cloudSyncOn()
			// The receipt lets the phone's retry through.
			if status, withheld := f.status(handle); status.Status != "failed" || !withheld {
				t.Fatalf("cloud sync on: %+v withheld %t", status, withheld)
			}
			receipt := f.mustSend(600, clipAt(handoverKeyStart))
			row := f.want(session.Pending, session.GPU)
			if !receipt.Inserted || receipt.Handle != handle || row.Object.URI == "" || row.Object.Generation != f.objects.staged[row.Key] || f.reserved() != 10 {
				t.Fatalf("resend: %+v object %+v reserved %v", receipt, row.Object, f.reserved())
			}
			if n := f.transcribe(); n != 1 {
				t.Fatalf("claimed %d", n)
			}
			f.want(session.Complete, session.GPU)
			if f.mustSend(600, clipAt(handoverKeyStart)).Inserted || f.transcribe() != 0 {
				t.Fatal("completed audio reopened")
			}
			if calls, reserved := f.one("SELECT paid_calls FROM owner_usage"), f.reserved(); calls != 1 || reserved != 4 {
				t.Fatalf("charged %v calls, %v seconds reserved", calls, reserved)
			}
		})
	}
}

// An upload that partly repeats transcribed audio sends only its own piece, also when that piece was erased.
// sendPage sends one clip of an upload that also has the other clip. The server may know that one already.
func (f *resendFixture) sendPage(clip, other session.Audio, known bool) session.UploadReceipt {
	f.t.Helper()
	key := func(clip session.Audio) session.IdempotencyKey {
		return session.Key("owner", clip.CaptureStart, sha256.Sum256(clip.Bytes))
	}
	now := time.Now().UTC()
	details := session.UploadDetails{
		Files: 1, Lane: "backfill", EngineEpoch: 1, ContentID: string(session.Key("owner", 0, sha256.Sum256([]byte("both")))),
		Keys: []session.IdempotencyKey{key(clip), key(other)}, Plan: &session.PlanObservation{Plan: "basic", Now: now},
		Allowance: &session.AllowanceClaim{Seconds: 600, Period: now.Format("2006-01")}}
	if known {
		details.Covered = []session.IdempotencyKey{key(other)}
	}
	receipt, err := session.Intake{Queue: f.gpu.queue, Store: f.gpu.store, Objects: f.objects}.AdmitUpload(
		f.t.Context(), "owner", []session.Audio{clip}, details)
	if err != nil {
		f.t.Fatal(err)
	}
	return receipt
}

func TestErasedPieceOfAPartlyRepeatedUploadStartsAgain(t *testing.T) {
	f := newResendFixture(t)
	known, own := clipAt(5000), clipAt(handoverKeyStart)
	f.mustSend(600, known)
	f.transcribe()
	handle := f.sendPage(own, known, true).Handle
	f.notice(sessionprivacy.Notice{Refused: true, PurgeStaging: true})
	f.cleanUp()
	f.cloudSyncOn()
	if status, again := f.status(handle); status.Status != "partial_failure" || !again {
		t.Fatalf("erased: %+v again %t", status, again)
	}
	if receipt := f.sendPage(own, known, true); !receipt.Inserted || receipt.Handle != handle || f.transcribe() != 1 {
		t.Fatalf("resend: %+v", receipt)
	}
	if status, again := f.status(handle); status.Failed != 0 || again {
		t.Fatalf("transcribed: %+v again %t", status, again)
	}
}

// The first page of an upload names a copy that is erased before the last page arrives.
func TestErasedAudioDoesNotStartAgainWithTheCopyOfAnEarlierPage(t *testing.T) {
	f := newResendFixture(t)
	first, last := clipAt(handoverKeyStart), clipAt(5000)
	f.mustSend(600, first)
	f.sendPage(first, last, false)
	f.notice(sessionprivacy.Notice{Refused: true, PurgeStaging: true})
	f.exec("UPDATE session_external_parts SET retry_at=now()+interval '1 hour'") // the cleanup has not come to the page yet
	f.cleanUp()
	f.cloudSyncOn()
	handle := f.sendPage(last, first, false).Handle
	if n := f.one("SELECT count(*) FROM session_chunks WHERE state='failed' AND object_uri IS NULL"); n != 1 || f.transcribe() != 1 {
		t.Fatalf("%v erased pieces stayed closed", n)
	}
	if status, again := f.status(handle); status.Failed != 1 || !again {
		t.Fatalf("last page: %+v again %t", status, again)
	}
	if receipt := f.sendPage(first, last, false); !receipt.Inserted || f.reserved() != 14 || f.transcribe() != 1 || f.reserved() != 8 {
		t.Fatalf("resend: %+v reserved %v", receipt, f.reserved())
	}
	if status, again := f.status(handle); status.Failed != 0 || again {
		t.Fatalf("transcribed: %+v again %t", status, again)
	}
}

// Another upload may have given the erased chunk's minutes back first. They are returned once.
func TestErasedAudioReturnsItsMinutesOnce(t *testing.T) {
	f := newResendFixture(t)
	f.mustSend(600, clipAt(handoverKeyStart))
	f.eraseWaiting()
	f.cloudSyncOn()
	f.mustSend(600, clipAt(5000))
	if f.reserved() != 10 {
		t.Fatalf("reserved %v beside the erased chunk", f.reserved())
	}
	f.mustSend(600, clipAt(handoverKeyStart))
	if f.reserved() != 20 {
		t.Fatalf("reserved %v for two clips", f.reserved())
	}
}

func TestAudioErasedByCloudSyncOffIsHeldWhenSentAgainWithoutMinutes(t *testing.T) {
	f := newResendFixture(t)
	handle := f.mustSend(0, clipAt(handoverKeyStart)).Handle
	f.eraseWaiting()
	f.cloudSyncOn()
	f.mustSend(0, clipAt(handoverKeyStart))
	if status, withheld := f.status(handle); status.Reason != "allowance_held" || status.Failed != 0 || withheld || f.transcribe() != 0 || f.reserved() != 0 {
		t.Fatalf("resend without minutes: %+v withheld %t reserved %v", status, withheld, f.reserved())
	}
	left := f.one("SELECT extract(epoch FROM allowance_deadline-now())::float8 FROM session_chunks WHERE ready_at='infinity' AND settled_at IS NULL")
	if left < 5.9*86400 || left > 6*86400+60 {
		t.Fatalf("held for %v s, want the ordinary six days", left)
	}
}

// Cloud sync off now only refuses new uploads. A hold that ran out meanwhile starts again from the copy it kept.
func TestHoldThatRanOutWhileCloudSyncWasOffStartsAgain(t *testing.T) {
	f := newResendFixture(t)
	f.mustSend(0, clipAt(handoverKeyStart))
	f.notice(sessionprivacy.Notice{PurgeStaging: true})
	f.cleanUp()
	f.expireHolds()
	if f.cleanUp(); len(f.objects.staged) != 1 {
		t.Fatal("audio the server had accepted was erased")
	}
	f.cloudSyncOn()
	if !f.mustSend(600, clipAt(handoverKeyStart)).Inserted || f.transcribe() != 1 {
		t.Fatal("not transcribed")
	}
}

func TestErasedAudioStaysClosed(t *testing.T) {
	set := func(columns string) func(*resendFixture) {
		return func(f *resendFixture) { f.exec("UPDATE session_chunks SET " + columns) }
	}
	for name, change := range map[string]func(*resendFixture){
		"its conversation was deleted": func(f *resendFixture) { f.exec("UPDATE sessions SET deleted_at=now()") },
		"a deletion of it is queued": func(f *resendFixture) {
			f.exec("INSERT INTO session_privacy_purges(uid,conversation_id) SELECT uid,session_id FROM sessions")
		},
		"it had been authorized":        set("reservation='1',reserved_at=now(),authorized_at=now()"),
		"it had been paid for":          set("paid=true"),
		"it had been tried":             set("attempts=3"),
		"a transcriber still has a job": set(`metadata=metadata||'{"vendor_job":"x"}'`),
		"it has a result":               set(`result='{"words":[]}'`),
		"it has not been settled":       set("route='modulate',settled_at=NULL"),
		"a cleanup is due":              set("staging_purge_at=now()+interval '1 hour'"),
		"a cleanup would be due":        set("staging_purge_if_refused_at=now()+interval '1 hour'"),
		"it is journal audio":           set(`metadata=metadata||'{"journal_content":"x"}'`),
		"a conversation already has it": set(`metadata=metadata||'{"already_recorded":9}'`),
		"the server still names a copy": set("object_uri='gs://test/copy',object_generation=1,allowance_deadline=now()+interval '1 day'"),
	} {
		t.Run(name, func(t *testing.T) {
			f := newResendFixture(t)
			handle := f.mustSend(0, clipAt(handoverKeyStart)).Handle
			f.eraseWaiting()
			f.cloudSyncOn()
			change(f)
			f.staysClosed(handle)
		})
	}
}

func TestErasedAudioIsRefusedWhileTheAccountIs(t *testing.T) {
	for name, notice := range map[string]sessionprivacy.Notice{
		"the account waits for deletion": {Refused: true},
		"the account is being deleted":   {Refused: true, Deleting: true},
	} {
		t.Run(name, func(t *testing.T) {
			f := newResendFixture(t)
			f.mustSend(0, clipAt(handoverKeyStart))
			f.eraseWaiting()
			f.cloudSyncOn()
			f.notice(notice)
			if _, err := f.send(600, clipAt(handoverKeyStart)); !errors.Is(err, queue.ErrErased) || len(f.objects.staged) != 0 {
				t.Fatalf("resend: %v, %d copies", err, len(f.objects.staged))
			}
		})
	}
}

type failingVendor struct{ err error }

// refuse makes one vendor send that the privacy rules stop after its grant.
func (f *resendFixture) refuse(route session.Route, vendor sessionVendor) {
	f.t.Helper()
	leases, err := f.gpu.claimVendor(f.t.Context(), route)
	if err != nil || len(leases) != 1 {
		f.t.Fatalf("claim on %s: %v %v", route, leases, err)
	}
	if err := f.gpu.executeVendor(f.t.Context(), f.t.Context(), f.t.Context(), leases[0], vendor); err != nil {
		f.t.Fatal(err)
	}
	f.want(session.Pending, route)
}

func (v failingVendor) SendReserved(context.Context, queue.Admitting, speech.Request) (speech.Transcript, error) {
	return speech.Transcript{}, v.err
}

// Audio that was sent once waits like new while it is on its way to the next transcriber.
func TestErasedAudioThatHadBeenSentStaysClosed(t *testing.T) {
	toVendor := func(f *resendFixture) {
		f.exec(`UPDATE session_chunks SET route='modulate',metadata=metadata||'{"vendor_spans":[{"start":0,"end":6}]}'`)
	}
	// The next worker finds the stored copy gone, and the phone sends the audio again.
	copyGone := func(f *resendFixture, route session.Route) {
		leases, err := f.gpu.claimVendor(f.t.Context(), route)
		if err != nil || len(leases) != 1 {
			f.t.Fatalf("claim: %v %v", leases, err)
		}
		clear(f.objects.staged)
		f.tenant(func(a queue.Admitting) error {
			closed, err := f.gpu.store.CloseCopyGone(f.t.Context(), a, leases[0])
			if !closed {
				f.t.Error("not closed")
			}
			return err
		})
		if !f.mustSend(600, clipAt(handoverKeyStart)).Inserted {
			f.t.Fatal("not taken again")
		}
	}
	for name, sent := range map[string]func(*resendFixture){
		"the GPU failed": func(f *resendFixture) { f.failGPU(new(6.0)) },
		"a vendor failed": func(f *resendFixture) {
			toVendor(f)
			f.fail(session.Modulate, failingVendor{errors.New("lost")})
		},
		"a vendor answered and the reply was dropped": func(f *resendFixture) {
			toVendor(f)
			read, reads := f.gpu.store.ReadDeletion, 0
			f.gpu.store.ReadDeletion = func(ctx context.Context, a docstore.Live, ids []docstore.DeletionBinding) (bool, error) {
				if reads++; reads > 1 {
					return false, context.DeadlineExceeded
				}
				return read(ctx, a, ids)
			}
			leases, err := f.gpu.claimVendor(f.t.Context(), session.Modulate)
			if err != nil || len(leases) != 1 {
				f.t.Fatalf("claim: %v %v", leases, err)
			}
			ctx, cancel := context.WithTimeout(f.t.Context(), time.Second)
			defer cancel()
			if err = f.gpu.executeVendor(ctx, ctx, ctx, leases[0], &countingVendor{words: heardWords()}); err != nil {
				f.t.Fatal(err)
			}
			f.gpu.store.ReadDeletion = read
			f.exec("UPDATE session_chunks SET metadata=metadata-'vendor_sent'") // older chunks have no such mark
		},
		"a vendor send was refused after its grant": func(f *resendFixture) {
			f.exec(`UPDATE session_chunks SET route='soniox',metadata=metadata||'{"vendor_spans":[{"start":0,"end":6}]}'`)
			f.refuse(session.Soniox, failingVendor{session.ErrPrivacyPending})
		},
		"it was sent again since, because its copy was gone": func(f *resendFixture) {
			f.failGPU(new(6.0))
			copyGone(f, session.Modulate)
		},
		"its saved job was dropped before the next grant, and then its copy was gone": func(f *resendFixture) {
			f.exec(`UPDATE session_chunks SET route='soniox',attempts=1,
 metadata=metadata||'{"vendor_spans":[{"start":0,"end":6}],"vendor_job":"/transcriptions/x"}'`)
			read := f.gpu.store.ReadDeletion
			f.gpu.store.ReadDeletion = func(context.Context, docstore.Live, []docstore.DeletionBinding) (bool, error) {
				return false, context.DeadlineExceeded
			}
			f.refuse(session.Soniox, &countingVendor{})
			f.gpu.store.ReadDeletion = read
			if f.one("SELECT count(*) FROM session_chunks WHERE metadata ? 'vendor_job'") != 0 {
				f.t.Fatal("the job is still there")
			}
			f.exec("UPDATE session_chunks SET ready_at=now()")
			copyGone(f, session.Soniox)
		},
	} {
		t.Run(name, func(t *testing.T) {
			f := newResendFixture(t)
			handle := f.mustSend(600, clipAt(handoverKeyStart)).Handle
			sent(f)
			if f.one("SELECT count(*) FROM session_chunks WHERE state='pending' AND attempts=0 AND authorized_at IS NULL") != 1 {
				t.Fatal("does not wait to be sent again")
			}
			f.eraseWaiting()
			f.cloudSyncOn()
			f.staysClosed(handle)
		})
	}
}

// A GPU that gave its grant back transcribed nothing, so the audio is not lost.
func TestErasedAudioTheGPUGaveBackIsTranscribedWhenSentAgain(t *testing.T) {
	f := newResendFixture(t)
	f.mustSend(600, clipAt(handoverKeyStart))
	leases, err := f.gpu.store.ClaimGPU(t.Context(), 1, 1, 10, time.Minute, 1)
	if err != nil || len(leases) != 1 {
		t.Fatalf("claim: %v %v", leases, err)
	}
	f.tenant(func(a queue.Admitting) error {
		key, token := leases[0].Chunk.Key, leases[0].Reservation()
		if granted, err := f.gpu.store.Authorize(t.Context(), a, key, token); err != nil || !granted {
			t.Fatalf("grant = %t, %v", granted, err)
		}
		changed, err := f.gpu.store.DeferAuthorizedGPU(t.Context(), a, key, token, 0)
		if !changed {
			t.Fatal("not given back")
		}
		return err
	})
	f.eraseWaiting()
	f.cloudSyncOn()
	if !f.mustSend(600, clipAt(handoverKeyStart)).Inserted || f.transcribe() != 1 {
		t.Fatal("not transcribed")
	}
	if calls, reserved := f.one("SELECT paid_calls FROM owner_usage"), f.reserved(); calls != 1 || reserved != 4 {
		t.Fatalf("charged %v calls, %v seconds reserved", calls, reserved)
	}
}

// A deletion after the audio ended may leave its mark only on the card.
func TestEndedAudioOfADeletedConversationStaysClosed(t *testing.T) {
	doc := func(f *resendFixture, path string, fields map[string]any) {
		if _, err := f.db.Raw.Doc("users/owner/"+path).Set(f.t.Context(), fields); err != nil {
			f.t.Fatal(err)
		}
	}
	bind := func(f *resendFixture) { f.exec("UPDATE sessions SET conversation_id='shown'") }
	matched := func(f *resendFixture) {
		f.mustSend(0, clipAt(handoverKeyStart+11)) // the match is kept on another chunk of the session
		f.exec(`UPDATE session_chunks SET metadata=metadata||'{"device_target":"recording"}' WHERE capture_start_s>100`)
	}
	cut := func(from, to int64) map[string]any {
		return map[string]any{"deleted_spans": []any{map[string]any{"start": time.Unix(from, 0), "end": time.Unix(to, 0)}}}
	}
	for ending, end := range map[string]func(*resendFixture){
		"erased":   func(f *resendFixture) { f.eraseWaiting(); f.cloudSyncOn() },
		"hold out": func(f *resendFixture) { f.expireHolds() },
	} {
		for name, tc := range map[string]struct {
			mark  func(*resendFixture)
			again bool
		}{
			"nothing was deleted": {again: true, mark: func(f *resendFixture) {
				bind(f)
				doc(f, "conversations/shown", cut(50, 100))
			}},
			"it was merged into one that is there": {again: true, mark: func(f *resendFixture) {
				bind(f)
				doc(f, "conversations/shown", map[string]any{"deleted": true, "sync_merged_into": "survivor"})
				doc(f, "conversations/survivor", map[string]any{"deleted": false})
			}},
			"the session itself": {mark: func(f *resendFixture) { f.tombstoneSession() }},
			"its conversation": {mark: func(f *resendFixture) {
				bind(f)
				doc(f, "deleted_conversations/shown", map[string]any{"deleted": true})
			}},
			"the one it was aimed at": {mark: func(f *resendFixture) {
				f.exec("UPDATE sessions SET target_conversation_id='aim'")
				doc(f, "conversations/aim", map[string]any{"deleted": true})
			}},
			"the one it named": {mark: func(f *resendFixture) {
				f.exec(`UPDATE session_chunks SET metadata=metadata||'{"conversation_id":"named"}'`)
				doc(f, "deleted_conversations/named", map[string]any{"deleted": true})
			}},
			"the one it was merged into": {mark: func(f *resendFixture) {
				bind(f)
				doc(f, "conversations/shown", map[string]any{"deleted": true, "sync_merged_into": "survivor"})
				doc(f, "deleted_conversations/survivor", map[string]any{"deleted": true})
			}},
			"the recording it was matched to": {mark: func(f *resendFixture) {
				matched(f)
				doc(f, "deleted_conversations/recording", map[string]any{"deleted": true})
			}},
			"the recording it was matched to, not marked yet": {mark: func(f *resendFixture) {
				matched(f)
				f.exec("INSERT INTO session_privacy_purges(uid,conversation_id) VALUES ('owner','recording')")
			}},
			"a part of it": {mark: func(f *resendFixture) { bind(f); doc(f, "conversations/shown", cut(104, 106)) }},
		} {
			t.Run(ending+"/"+name, func(t *testing.T) {
				f := newResendFixture(t)
				handle := f.mustSend(0, clipAt(handoverKeyStart)).Handle
				tc.mark(f)
				end(f)
				if tc.again {
					if _, withheld := f.status(handle); !withheld || !f.mustSend(600, clipAt(handoverKeyStart)).Inserted {
						t.Fatalf("closed: withheld %t", withheld)
					}
					return
				}
				staged, reserved := len(f.objects.staged), f.reserved()
				if receipt := f.mustSend(600, clipAt(handoverKeyStart)); receipt.Inserted || len(f.objects.staged) != staged || f.objects.replaced != 0 || f.reserved() != reserved {
					t.Fatalf("resend: %+v, %d copies, reserved %v", receipt, len(f.objects.staged), f.reserved())
				}
				if _, withheld := f.status(handle); withheld || f.transcribe() != 0 {
					t.Fatalf("withheld %t", withheld)
				}
				f.want(session.Failed, session.GPU)
			})
		}
	}
}

func (f *resendFixture) tombstoneSession() {
	f.t.Helper()
	var id string
	if err := f.pool.QueryRow(f.t.Context(), "SELECT session_id FROM sessions").Scan(&id); err != nil {
		f.t.Fatal(err)
	}
	if _, err := f.db.Raw.Doc("users/owner/deleted_conversations/"+id).Set(f.t.Context(), map[string]any{"deleted": true}); err != nil {
		f.t.Fatal(err)
	}
}

// While the marks cannot be read, the phone is asked to send again later.
func TestErasedAudioWaitsUntilDeletionsCanBeRead(t *testing.T) {
	f := newResendFixture(t)
	handle := f.mustSend(0, clipAt(handoverKeyStart)).Handle
	f.eraseWaiting()
	f.cloudSyncOn()
	read := f.gpu.store.ReadDeletion
	for name, broken := range map[string]func(context.Context, docstore.Live, []docstore.DeletionBinding) (bool, error){
		"unread": func(context.Context, docstore.Live, []docstore.DeletionBinding) (bool, error) {
			return false, context.DeadlineExceeded
		},
		"no reader": nil,
	} {
		f.gpu.store.ReadDeletion = broken
		if _, err := f.send(600, clipAt(handoverKeyStart)); err == nil || errors.Is(err, session.ErrDeleted) {
			t.Fatalf("%s: %v", name, err)
		}
		if f.want(session.Failed, session.GPU); len(f.objects.staged) != 0 || f.reserved() != 0 {
			t.Fatalf("%s: %d copies, reserved %v", name, len(f.objects.staged), f.reserved())
		}
		// A phone that only asks for its result still gets it.
		poll := httptest.NewRequestWithContext(t.Context(), http.MethodGet, sessionStatusPath+handle, http.NoBody)
		poll.SetPathValue("handle", handle)
		answer := httptest.NewRecorder()
		sessionHTTP{store: f.gpu.store, queue: f.gpu.queue}.status(answer, poll, "owner")
		if answer.Code != http.StatusOK || !strings.Contains(answer.Body.String(), `"status":"failed"`) {
			t.Fatalf("%s: poll %d", name, answer.Code)
		}
	}
	f.gpu.store.ReadDeletion = read
	if !f.mustSend(600, clipAt(handoverKeyStart)).Inserted {
		t.Fatal("closed")
	}
}
