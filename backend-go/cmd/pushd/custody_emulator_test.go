package main

import (
	"context"
	"crypto/rand"
	"crypto/sha256"
	"encoding/hex"
	"fmt"
	"io"
	"log/slog"
	"os"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdcustody"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdowner"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdprojection"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdrecord"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

// The L2 interruption and D4 cases on the integrated adapters against the Firestore
// emulator: the real C1 window buffer, the C2 token store (pushdrecord), the owner fence
// (pushdowner), the GCS writer (pushdcustody) on fake GCS and the L3 debt marker
// (pushdprojection).

type emulatorCustody struct {
	m     *metrics
	raw   *docstore.Store
	ports custodyPorts
	log   *slog.Logger
}

// openEmulatorCustody points fresh stores at the emulator, one project per test.
func openEmulatorCustody(t *testing.T, leases pushdrecord.LeaseSettings) emulatorCustody {
	t.Helper()
	docstoretest.Open(t) // skips without the emulator, or fails where it is required
	host := os.Getenv(docstoretest.HostEnv)
	t.Setenv(docstoretest.HostEnv, "")
	suffix := make([]byte, 6)
	if _, err := rand.Read(suffix); err != nil {
		t.Fatal(err)
	}
	project := "demo-" + hex.EncodeToString(suffix)
	m := newMetrics()
	fenceDocs := openHarnessStore(t, project, host, custodyAccounting(m))
	tokenDocs := openHarnessStore(t, project, host, custodyTokenAccounting(m))
	raw := openHarnessStore(t, project, host, docstore.Accounting{Enabled: func(context.Context) bool { return false }})
	objects, _ := acceptingStorage(t)
	writer := newCustodian(objects, adapterConfig{
		privateBucket: "private", encryptionSecret: "0123456789abcdef0123456789abcdef",
	}, pushdowner.Store{Docs: fenceDocs, Clock: clock.System{}})
	config := pushdrecord.Config{Stage: "prod", RefusedStamp: true, NativeWake: true, RecoveryPolicy: refuseRecovery(m)}
	tokens := recordStore{pushdrecord.Store{
		Docs: tokenDocs, Clock: clock.System{}, Leases: leases, Config: config,
		Producer: pushdrecord.Producer{Pod: "pushd-emulator", StartedAt: float64(time.Now().Add(-time.Minute).Unix())},
	}}
	debt := pushdprojection.Debt{Docs: openHarnessStore(t, project, host, prefixedAccounting(m, "custody_debt_")), Clock: clock.System{}}
	return emulatorCustody{
		m: m, raw: raw, log: slog.New(slog.NewTextHandler(io.Discard, nil)),
		ports: custodyPorts{writer: writer, windows: newC1Windows, tokens: tokens, debt: debt},
	}
}

func (e emulatorCustody) set(t *testing.T, ref docstore.Ref, fields map[string]any) {
	t.Helper()
	if err := e.raw.Fenced(t.Context(), harnessOwner("u"), "u", func(tx *docstore.Tx) error {
		return tx.Set(ref, fields)
	}); err != nil {
		t.Fatal(err)
	}
}

func (e emulatorCustody) socket(t *testing.T, cid string) *custodySession {
	t.Helper()
	c := newCustodySession("u", false, e.ports, newC1Windows(16000, newCustodyRoot(), false), e.m, e.log)
	if err := c.switchConversation(t.Context(), pushd.ConversationSwitch{To: cid}); err != nil {
		t.Fatal(err)
	}
	if err := c.audio(t.Context(), pushd.CustodyRun{ConversationID: cid, PCM: seconds(1)}); err != nil {
		t.Fatal(err)
	}
	return c
}

// Reconnect mid-conversation, on the real token store: the reconnect mints its own token
// while the first socket still holds one. The first socket's release clears exactly its own
// token and its seal finds the reconnect pending, so the record is not sealed under a live
// producer. The reconnect's release then clears its token and seals the record.
func TestEmulatorReconnectMidConversationReleasesEachExactToken(t *testing.T) {
	e := openEmulatorCustody(t, pushdrecord.LeaseSettings{})
	e.set(t, conversationRef(t, "r"), map[string]any{"record_lane_owner": "batch_live_v1"})
	ctx := t.Context()
	first := e.socket(t, "r")
	second := e.socket(t, "r")
	tokenFirst, tokenSecond := first.minted["r"], second.minted["r"]
	if tokenFirst == "" || tokenSecond == "" || tokenFirst == tokenSecond {
		t.Fatalf("each socket mints its own token: %q %q", tokenFirst, tokenSecond)
	}
	if sessions := mapField(rowOf(t, e.raw, "r"), "record_upload_sessions"); sessions[tokenFirst] == nil || sessions[tokenSecond] == nil {
		t.Fatalf("both tokens are held while both sockets live: %v", sessions)
	}
	first.tail(ctx)
	if first.finish(ctx, "r") {
		t.Fatal("the first release must not settle while the reconnect still produces")
	}
	sessions := mapField(rowOf(t, e.raw, "r"), "record_upload_sessions")
	if sessions[tokenFirst] != nil || sessions[tokenSecond] == nil ||
		value(e.m.custodySeals.WithLabelValues(string(sealProducerPending))) != 1 {
		t.Fatalf("the first socket clears only its own token and its seal finds the reconnect pending: %v", sessions)
	}
	second.tail(ctx)
	second.drain(ctx)
	released := rowOf(t, e.raw, "r")
	if len(mapField(released, "record_upload_sessions")) != 0 || released["record_pushd_tokens_held"] != nil ||
		value(e.m.custodySeals.WithLabelValues("sealed")) != 1 {
		t.Fatalf("the reconnect's release clears its token and seals: %v", released)
	}
	marker := e.marker(t, "r")
	if marker["kind"] != "record_projection_rebuild_due" || marker["conversation_id"] != "r" ||
		value(e.m.custodyDebt.WithLabelValues("marked")) != 2 || value(e.m.custodyWindows.WithLabelValues("committed")) != 2 {
		t.Fatalf("each socket's committed window marks the conversation's debt: %v", marker)
	}
}

// D4: a late frame on a finished pre-policy record needs Python's admission_fallback policy,
// which has no Go port. With the lease serving, the begin transaction refuses before any
// write: no token, no recovery job. The refusal is counted, and the recording is marked
// failed so repair takes over.
func TestEmulatorRecoveryRefusedFailsClosedBeforeAnyCustodyWrite(t *testing.T) {
	sum := sha256.Sum256([]byte("u"))
	e := openEmulatorCustody(t, pushdrecord.LeaseSettings{Mode: "serve", ServeUIDSHA256s: hex.EncodeToString(sum[:])})
	profile, err := docstore.Doc("users", "u")
	if err != nil {
		t.Fatal(err)
	}
	e.set(t, profile, map[string]any{"private_cloud_sync_enabled": true})
	e.set(t, conversationRef(t, "late"), map[string]any{
		"record_lane_owner": "batch_live_v1", "private_cloud_sync_enabled": true,
		"finished_at": time.Now().Add(-time.Hour).UTC(), "record_audio_closed": true,
	})
	c := e.socket(t, "late")
	if got := value(e.m.custodyRecoveryRefused); got != 1 {
		t.Fatalf("omi_pushd_custody_recovery_refused_total = %v, want 1", got)
	}
	row := rowOf(t, e.raw, "late")
	if len(mapField(row, "record_upload_sessions")) != 0 || row["record_pushd_tokens_held"] != nil {
		t.Fatalf("no token may be written for a refused recovery: %v", row)
	}
	if row["record_upload_failed"] != true || !c.failed["late"] {
		t.Fatalf("the refused recording is marked failed for repair: %v", row)
	}
	for _, id := range []string{hex.EncodeToString(digestOf("record-lease-recovery-v1:u:late"))} {
		ref, refErr := docstore.Doc("batch_pipeline_prod_jobs", id)
		if refErr != nil {
			t.Fatal(refErr)
		}
		var job map[string]any
		if readErr := e.raw.FencedRead(t.Context(), harnessOwner("u"), "u", func(tx *docstore.Tx) error {
			_, getErr := tx.Get(ref, &job)
			return getErr
		}); readErr != nil {
			t.Fatal(readErr)
		}
		if job != nil {
			t.Fatalf("no recovery job may be written: %v", job)
		}
	}
	// The held recording settles locally without a clear: repair releases it on proof.
	c.tail(t.Context())
	if !c.finish(t.Context(), "late") || value(e.m.custodyTokens.WithLabelValues("clear", "ok")) != 0 {
		t.Fatal("a failed recording settles without its socket clearing it")
	}
}

// marker reads record_projection_rebuild_jobs/{sha256(json([uid, cid]))}.
func (e emulatorCustody) marker(t *testing.T, cid string) map[string]any {
	t.Helper()
	ref, err := docstore.Doc("record_projection_rebuild_jobs", hex.EncodeToString(digestOf(`["u","`+cid+`"]`)))
	if err != nil {
		t.Fatal(err)
	}
	var fields map[string]any
	if err := e.raw.FencedRead(t.Context(), harnessOwner("u"), "u", func(tx *docstore.Tx) error {
		_, getErr := tx.Get(ref, &fields)
		return getErr
	}); err != nil {
		t.Fatal(err)
	}
	return fields
}

func digestOf(s string) []byte {
	sum := sha256.Sum256([]byte(s))
	return sum[:]
}

func TestCustodyMatchedReplay(t *testing.T) {
	for _, regional := range []bool{false, true} {
		for _, n := range []int{1, 2} {
			for _, fold := range []bool{false, true} {
				t.Run(fmt.Sprintf("regional-%t/records-%d/fold-%t", regional, n, fold), func(t *testing.T) {
					e := openEmulatorCustody(t, pushdrecord.LeaseSettings{})
					tokens, ok := e.ports.tokens.(recordStore)
					if !ok {
						t.Fatal("missing record store")
					}
					tokens.Config.LedgerTTL = 24 * time.Hour
					e.ports.tokens = tokens
					w, ok := e.ports.writer.(pushdcustody.Writer)
					if !ok {
						t.Fatal("missing custody writer")
					}
					if regional {
						w.RegionalBucket = "regional"
						w.RegionalPercent = 100
					}
					if fold {
						w.FoldPublish = eraseRefusedManifest
					}
					e.ports.writer = w
					user, refErr := docstore.Doc("users", "u")
					if refErr != nil {
						t.Fatal(refErr)
					}
					e.set(t, user, map[string]any{"private_cloud_sync_enabled": true})
					ctx, cancel := context.WithTimeout(t.Context(), 15*time.Second)
					defer cancel()
					c := newCustodySession("u", false, e.ports, newC1Windows(16000, newCustodyRoot(), false), e.m, e.log)
					c.foldDrain = fold
					for i := range n {
						cid := fmt.Sprintf("rec%d", i)
						e.set(t, conversationRef(t, cid), map[string]any{"record_lane_owner": "batch_live_v1"})
						duration := 1
						if i == 1 {
							duration = 60
						}
						if err := c.audio(ctx, pushd.CustodyRun{ConversationID: cid, Start: float64(i), PCM: seconds(float64(duration))}); err != nil {
							t.Fatal(err)
						}
						c.requestClose(cid)
					}
					c.tail(ctx)
					c.drain(ctx)
					if ctx.Err() != nil || value(e.m.custodySeals.WithLabelValues("sealed")) != float64(n) || value(e.m.custodyWindows.WithLabelValues("committed")) != float64(n) {
						t.Fatal("incomplete custody")
					}
					fence, token, debt := custodyReads(t, e.m)
					families, err := e.m.registry.Gather()
					if err != nil {
						t.Fatal(err)
					}
					var writes float64
					for _, family := range families {
						if family.GetName() == "omi_pushd_firestore_writes_total" {
							for _, metric := range family.GetMetric() {
								writes += metric.GetCounter().GetValue()
							}
						}
					}
					reads := fence + token + debt
					t.Logf("recordings=%d regional=%t fold=%t reads=%.0f writes=%.0f fence=%.0f token+ledger=%.0f debt=%.0f", n, regional, fold, reads, writes, fence, token, debt)
					r, wantWrites := 26, 5
					if regional {
						r += 8
						wantWrites += 2
					}
					if fold {
						r -= 3
						wantWrites--
						if regional {
							r -= 3
						}
					}
					if reads != float64(n*r+1) || writes != float64(n*wantWrites) {
						t.Fatalf("want %d/%d", n*r+1, n*wantWrites)
					}
				})
			}
		}
	}
}
