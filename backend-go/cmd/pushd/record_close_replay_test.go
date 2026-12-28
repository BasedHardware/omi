package main

import (
	"bytes"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdrecord"
	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

func TestEmulatorPrepareReplayAfterSeal(t *testing.T) {
	e := openEmulatorCustody(t, pushdrecord.LeaseSettings{})
	e.set(t, conversationRef(t, "r"), map[string]any{"record_lane_owner": "batch_live_v1"})
	cfg := testConfig()
	cfg.adapters.closeNotify = func(string) bool { return true }
	ports := newRecorder(pushd.Settings{PrivateCloudSync: true}).sinks()
	ports.custody = e.ports
	h := harnessWithMetrics(t, cfg, ports, e.m)
	ws := h.dial(t, "uid=u&sample_rate=16000&record_close_protocol=3")
	defer hangUp(t, ws)
	if !bytes.Equal(readOne(t, ws), pushd.RecordCloseAckFrame()) {
		t.Fatal("close negotiation failed")
	}
	send(t, ws, frameOf(pushd.OpConversationID, "r"))
	send(t, ws, audioFrame(1, []byte{1, 0, 2, 0}))
	send(t, ws, frameOf(pushd.OpConversationID, "next"))
	control := func(phase pushd.ClosePhase, status string) {
		t.Helper()
		send(t, ws, frameOf(pushd.OpProcess, `{"conversation_id":"r","record_close_only":true,"request_id":"q","phase":"`+string(phase)+`","watermark":4}`))
		if got := readOne(t, ws); !bytes.Equal(got, pushd.RecordCloseResultFrame("r", "q", phase, status, 4)) {
			t.Fatalf("unexpected reply %q", got)
		}
	}
	control(pushd.ClosePrepare, "prepared")
	control(pushd.CloseCommit, "accepted")
	eventually(t, "seal", func() bool { return value(e.m.custodySeals.WithLabelValues("sealed")) == 1 })
	control(pushd.ClosePrepare, "prepared")
	row := rowOf(t, e.raw, "r")
	if row["record_audio_closed"] != true || len(mapField(row, "record_upload_sessions")) != 0 {
		t.Fatal("replayed prepare reopened sealed recording")
	}
}
