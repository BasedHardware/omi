package main

import (
	"bytes"
	"encoding/json"
	"os"
	"os/exec"
	"slices"
	"testing"
	"time"

	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdowner"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdrecord"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

func TestPythonRepairsGoCapture(t *testing.T) {
	python := os.Getenv("PUSHDPROJECTION_TEST_PYTHON")
	if python == "" {
		t.Skip("set PUSHDPROJECTION_TEST_PYTHON to the backend interpreter")
	}
	host := os.Getenv(docstoretest.HostEnv)
	e := openEmulatorCustody(t, pushdrecord.LeaseSettings{})
	profile, err := docstore.Doc("users", "u")
	if err != nil {
		t.Fatal(err)
	}
	e.set(t, profile, map[string]any{"private_cloud_sync_enabled": true, "data_protection_level": "enhanced"})
	var uploads []map[string]any
	ctx := t.Context()
	for _, cid := range []string{"private-empty", "private-framed-gap", "private-framed-regional"} {
		objects, _ := storageStub(t, false, func(obj gcs.Object, raw []byte) {
			uploads = append(uploads, map[string]any{"object": obj, "data": raw})
		})
		cfg := adapterConfig{privateBucket: "private", encryptionSecret: "0123456789abcdef0123456789abcdef"}
		if cid == "private-framed-regional" {
			cfg.regionalBucket, cfg.regionalPercent = "regional", 100
		}
		e.ports.writer = newCustodian(objects, cfg, pushdowner.Store{Docs: e.raw, Clock: clock.System{}}, e.m)
		e.captureForRepair(t, cid)
	}
	input, err := json.Marshal(uploads)
	if err != nil {
		t.Fatal(err)
	}
	cmd := exec.CommandContext(ctx, python, "cmd/pushd/testdata/repair.py", e.project)
	cmd.Dir = "../.."
	cmd.Env = append(os.Environ(), "FIRESTORE_EMULATOR_HOST="+host, "PYTHONPATH=.:../backend")
	cmd.Stdin = bytes.NewReader(input)
	if out, runErr := cmd.CombinedOutput(); runErr != nil {
		t.Fatalf("Python repair: %v\n%s", runErr, out)
	}
	e.verifyRepairedWake(t)
}

func (e emulatorCustody) captureForRepair(t *testing.T, cid string) {
	t.Helper()
	ctx := t.Context()
	e.set(t, conversationRef(t, cid), map[string]any{"record_lane_owner": "batch_live_v1", "private_cloud_sync_enabled": true})
	c := newCustodySession("u", true, e.ports, newC1Windows(16000, "00000000000000000000000000000001", true, true), e.m, e.log)
	if err := c.switchConversation(ctx, pushd.ConversationSwitch{To: cid}); err != nil {
		t.Fatal(err)
	}
	if cid != "private-empty" {
		if err := c.audio(ctx, pushd.CustodyRun{ConversationID: cid, Start: 12.5, PCM: bytes.Repeat([]byte("AB"), 800)}); err != nil {
			t.Fatal(err)
		}
	}
	if cid == "private-framed-gap" {
		run := pushd.CustodyRun{ConversationID: cid, Start: 14.5, PCM: bytes.Repeat([]byte("xy"), 80), GapBefore: true, Discontinuity: true}
		if err := c.audio(ctx, run); err != nil {
			t.Fatal(err)
		}
	}
	c.requestClose(cid)
	c.tail(ctx)
	c.drain(ctx)
	if rowOf(t, e.raw, cid)["record_audio_closed"] != true {
		t.Fatal("not sealed")
	}
}

func (e emulatorCustody) verifyRepairedWake(t *testing.T) {
	t.Helper()
	tokens, ok := e.ports.tokens.(recordStore)
	if !ok {
		t.Fatal("need record store")
	}
	check := make(chan time.Time)
	close(check)
	tokens.Clock = projectionClock{Clock: tokens.Clock, check: check}
	drains := newDrainRegistry(e.m, e.log)
	learning := &observedLearning{}
	for _, cid := range []string{"private-empty", "private-framed-gap", "private-framed-regional"} {
		seal, valid := rowOf(t, e.raw, cid)["record_sealed_at"].(float64)
		if !valid {
			t.Fatal("no seal time")
		}
		drains.awaitAudio(t.Context(), tokens, learning, "u", cid, seal)
		if !waitGroup(t.Context(), &drains.drainWork) {
			t.Fatal("retry observation did not finish")
		}
	}
	if !slices.Equal(learning.wakes, []string{"u/private-framed-gap", "u/private-framed-regional"}) {
		t.Fatalf("wakes %v", learning.wakes)
	}
}
