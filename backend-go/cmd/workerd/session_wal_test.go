package main

import (
	"bytes"
	"crypto/rand"
	"crypto/sha256"
	"encoding/base64"
	"encoding/json"
	"math"
	"net/http"
	"net/http/httptest"
	"slices"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
	"github.com/BasedHardware/omi/backend-go/internal/session/rules"
)

const walStart = 1750000000

type walBench struct {
	recordBench
	docs     docstoretest.Bench
	objects  *memoryObjects
	platform string
	skipWAL  bool
	meta     session.Metadata
	minutes  float64
	pcm      []byte
}

func openWAL(t *testing.T, platform string) *walBench {
	t.Helper()
	b := &walBench{recordBench: openRecordBench(t, false), docs: docstoretest.Open(t), objects: &memoryObjects{}, platform: platform,
		meta: session.Metadata{EngineEpoch: 1, Source: "omi", ClientDeviceID: "phone"}, pcm: make([]byte, 4*32000)}
	rand.Read(b.pcm)
	b.edge.intake.Objects = b.objects
	b.edge.intake.WAL = b.store
	b.store.NativeDocs = b.docs.Store
	b.store.ObserveTrimmedMinutes = func(n float64) { b.minutes += n }
	return b
}

func (b *walBench) upload(at float64, pcm []byte, want string) string {
	b.t.Helper()
	wav := speechSessionWAV(len(pcm) / 32000)
	copy(wav[44:], pcm)
	key := session.Key("owner", at, sha256.Sum256(wav))
	wire := sessionAdmissionWire{Version: 1, Files: 2, Lane: "fresh", ContentID: string(key), Keys: []session.IdempotencyKey{key},
		Chunks: []sessionAudioWire{{Bytes: wav, Capture: at, Route: session.GPU, Meta: b.meta}}}
	body, err := json.Marshal(wire)
	if err != nil {
		b.t.Fatal(err)
	}
	req := httptest.NewRequestWithContext(b.t.Context(), http.MethodPost, sessionAdmissionPath, bytes.NewReader(body))
	if b.skipWAL {
		req.Header.Set("X-Omi-Session-WAL-Overlap", "off")
	}
	req.Header.Set(sessionCaptureHeader, base64.RawURLEncoding.EncodeToString([]byte(`{"client_platform":"`+b.platform+`"}`)))
	resp := httptest.NewRecorder()
	b.edge.admit(resp, req, sessionOwnerProof{uid: "owner"})
	if want == "privacy" && resp.Code == http.StatusGone && resp.Header().Get("X-Omi-Session-Rejection") == "privacy" {
		return ""
	}
	if resp.Code != http.StatusOK {
		b.t.Fatalf("admission: %d %s", resp.Code, resp.Body)
	}
	var result struct {
		Handle      string `json:"upload_id"`
		Disposition string `json:"disposition"`
	}
	if json.Unmarshal(resp.Body.Bytes(), &result) != nil || result.Handle != key.UploadID() || result.Disposition != want {
		b.t.Fatalf("admission %s, want %s", resp.Body, want)
	}
	return result.Handle
}

func (b *walBench) bind(deleted bool) {
	b.t.Helper()
	var sid string
	if err := b.pool.QueryRow(b.t.Context(), `UPDATE sessions SET conversation_id='bound' RETURNING session_id`).Scan(&sid); err != nil {
		b.t.Fatal(err)
	}
	if _, err := b.docs.Raw.Doc("users/owner/conversations/bound").Set(b.t.Context(), map[string]any{"deleted": deleted, "sync_batch_session_id": sid}); err != nil {
		b.t.Fatal(err)
	}
}

func (b *walBench) status(handle string) sessionstore.UploadStatus {
	b.t.Helper()
	var status sessionstore.UploadStatus
	err := b.queue.Tenant(b.t.Context(), "owner", func(sc *queue.Scope) error {
		var err error
		status, err = b.store.Status(b.t.Context(), sc.Admitting(), handle)
		return err
	})
	if err != nil {
		b.t.Fatal(err)
	}
	return status
}

func TestPhoneWALRegrouped(t *testing.T) {
	for _, platform := range []string{"ios", "android"} {
		t.Run(platform, func(t *testing.T) {
			b := openWAL(t, platform)
			b.upload(walStart, b.pcm[:64000], "accepted")
			b.bind(false)
			partial := b.upload(walStart+1, b.pcm[32000:96000], "accepted")
			if status := b.status(partial); status.Total != 2 || status.Files != 2 {
				t.Fatalf("partial: %+v", status)
			}
			full := b.upload(walStart+0.5, b.pcm[16000:80000], "cache_hit")
			if status := b.status(full); status.Total != 2 || status.Processed != 0 || status.PollAfter == 0 {
				t.Fatalf("premature release: %+v", status)
			}
			b.skipWAL = true
			b.upload(walStart+1, b.pcm[32000:96000], "cache_hit")
			b.upload(walStart+0.5, b.pcm[16000:80000], "cache_hit")
			if b.objects.creates != 2 || math.Abs(b.minutes*60-3) > 1e-8 {
				t.Fatalf("staged %d, removed %v minutes", b.objects.creates, b.minutes)
			}
			b.settle()
			b.skipWAL = false
			// A new grouping also finds settled pieces. After retention, only
			// an exact replay can use the already committed receipt.
			settled := b.upload(walStart+1.5, b.pcm[48000:80000], "cache_hit")
			if b.status(settled).Successful != 2 {
				t.Fatal("settled pieces not linked")
			}
			clear(b.objects.objects)
			if _, err := b.pool.Exec(t.Context(), "UPDATE session_chunks SET object_uri=NULL,object_generation=NULL"); err != nil {
				t.Fatal(err)
			}
			b.upload(walStart+1.5, b.pcm[48000:80000], "cache_hit")
			if b.objects.creates != 2 || math.Abs(b.minutes*60-4) > 1e-8 {
				t.Fatal("retention changed a committed receipt")
			}
			b.upload(walStart+0.25, b.pcm[8000:40000], "accepted")
			if status := b.status(full); status.Status != "completed" || status.Successful != 2 {
				t.Fatalf("final: %+v", status)
			}
		})
	}
}

func (b *walBench) settle() {
	b.t.Helper()
	ctx := b.t.Context()
	leases, err := b.store.Claim(ctx, session.GPU, 8, 100, time.Minute)
	if err != nil || len(leases) != 2 {
		b.t.Fatalf("claims %d: %v", len(leases), err)
	}
	for _, lease := range leases {
		c := lease.Chunk
		if c.CaptureStart != walStart && (c.CaptureStart != walStart+2 || !bytes.Equal(session.WALPCM(b.objects.objects[c.Key]), b.pcm[64000:96000])) {
			b.t.Fatal("wrong new audio or placement")
		}
		err = b.queue.Tenant(ctx, "owner", func(sc *queue.Scope) error {
			a := sc.Admitting()
			if _, e := b.store.Authorize(ctx, a, c.Key, lease.Reservation()); e != nil {
				return e
			}
			_, e := b.store.Settle(ctx, a, c.Key, lease.Reservation(), session.Result{SpeechSeconds: c.CaptureEnd - c.CaptureStart, Paid: true, Payload: []byte(`{"speech_seconds":1}`)})
			return e
		})
		if err != nil {
			b.t.Fatal(err)
		}
	}
	if _, err = b.pool.Exec(ctx, "UPDATE sessions SET flushed=revision,dirty_since=NULL"); err != nil {
		b.t.Fatal(err)
	}
	if b.count("SELECT speech_seconds::int FROM owner_usage") != 3 {
		b.t.Fatal("duplicate usage")
	}
}

func TestPhoneWALKeepsUnprovenAudio(t *testing.T) {
	for _, reason := range []string{"device", "source", "locked", "privacy", "unknown clock", "missing conversation", "deleted", "deleted in SQL", "unbound", "missing audio", "different audio", "off"} {
		t.Run(reason, func(t *testing.T) {
			b := openWAL(t, "android")
			b.upload(walStart, b.pcm[:64000], "accepted")
			if reason != "missing conversation" {
				b.bind(reason == "deleted")
			}
			incoming := b.pcm[32000:64000]
			switch reason {
			case "device":
				b.meta.ClientDeviceID = "other"
			case "source":
				b.meta.Source = "other"
			case "locked":
				b.meta.Locked = true
			case "privacy":
				b.meta.PrivacyGeneration++
			case "unknown clock":
				b.meta.UntrustedCapture = true
			case "deleted in SQL":
				if _, err := b.pool.Exec(t.Context(), "UPDATE sessions SET deleted_at=clock_timestamp()"); err != nil {
					t.Fatal(err)
				}
			case "unbound":
				if _, err := b.docs.Raw.Doc("users/owner/conversations/bound").Delete(t.Context()); err != nil {
					t.Fatal(err)
				}
			case "missing audio":
				clear(b.objects.objects)
			case "different audio":
				incoming = b.pcm[96000:]
			case "off":
				b.skipWAL = true
			}
			if reason == "deleted in SQL" {
				// The privacy tombstone still vetoes admission, even on a PCM match.
				b.upload(walStart+1, incoming, "privacy")
				if b.minutes != 0 || b.count("SELECT count(*) FROM session_external_receipts") != 1 {
					t.Fatal("receipt bypassed privacy")
				}
				return
			}
			b.upload(walStart+1, incoming, "accepted")
			if b.minutes != 0 || b.objects.creates != 2 {
				t.Fatalf("unexpected cut: %v", b.minutes)
			}
		})
	}
}

func TestPhoneWALVendorSlice(t *testing.T) {
	in := session.Audio{Bytes: speechSessionWAV(3), CaptureStart: walStart, Duration: 3, Route: session.Soniox}
	m := session.Metadata{VendorSpans: []session.SpeechSpan{{Start: 0.25, End: 1.25}, {Start: 1.5, End: 2.25}}}
	part, err := session.SliceWAL(in, m, rules.WALRange{Start: 16000, End: 32000})
	if err != nil {
		t.Fatal(err)
	}
	var got session.Metadata
	if err = json.Unmarshal(part.Metadata, &got); err != nil {
		t.Fatal(err)
	}
	if part.CaptureStart != walStart+1 || part.Duration != 1 || len(session.WALPCM(part.Bytes)) != 32000 || part.Silent ||
		!slices.Equal(got.VendorSpans, []session.SpeechSpan{{Start: 0, End: 0.25}, {Start: 0.5, End: 1}}) {
		t.Fatal("speech spans did not follow retained samples")
	}
}
