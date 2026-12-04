package main

import (
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"os"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/conformance/batchstub"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

func TestSessionReplayPublishesQuietTranscript(t *testing.T) {
	ctx := t.Context()
	timeline := readReplayFixture(t, "fixtures/public-libri-v1.json")
	raw := readReplayFixture(t, "corpus/S/s01-three-units.json")
	pcm := make([]byte, 105*16000*2)
	digest := sha256.Sum256(pcm)
	pin := hex.EncodeToString(digest[:])
	raw = bytes.ReplaceAll(raw, []byte("1bb47081d027873a8680fd3a49d1aa8251d802b40e1617465cf3e5bf489c2b81"), []byte(pin))
	var c batchstub.Case
	replayOK(t, json.Unmarshal(raw, &c))
	t.Chdir(t.TempDir())
	replayOK(t, os.WriteFile("audio-"+pin, pcm, 0o600))
	sha := strings.Repeat("a", 40)
	corpus, err := batchstub.OpenKernelCorpus(c, timeline, sha)
	replayOK(t, err)
	h := queuetest.Open(t, queuetest.Policy(), append(batch.Declarations(), batch.AdmissionRecoveryDeclaration(), batch.FollowupDeclaration())...)
	emulator := os.Getenv("FIRESTORE_EMULATOR_HOST")
	if emulator == "" {
		docstoretest.Open(t) // Enforces TEST_FIRESTORE_REQUIRED.
	}
	base, err := openKernel(ctx, h.URL, emulator, emulator)
	replayOK(t, err)
	t.Cleanup(func() { replayOK(t, base.close()) })
	base.KernelCorpus = corpus
	replay, err := openSessionReplay(ctx, base, c.Name, sha)
	replayOK(t, err)
	for _, step := range []batchstub.Step{{Do: "upload", Upload: "u1"}, {Do: "upload", Upload: "u1"}, {Do: "drain"}} {
		replayOK(t, replay.step(ctx, step))
	}
	replayOK(t, replay.finish(ctx))
	state, settled, input, err := replay.snapshot(ctx)
	replayOK(t, err)
	if settled != 3 || input != 3 || len(state.Uploads) != 1 || len(state.Conversations) != 1 {
		t.Fatalf("settled=%d input=%d uploads=%d conversations=%d", settled, input, len(state.Uploads), len(state.Conversations))
	}
	u, conv := state.Uploads[0], state.Conversations[0]
	if len(u.Text) == 0 || len(conv.Captures) != 3 || u.SpeechMS <= 0 || u.SpeechMS != conv.SpeechMS {
		t.Fatalf("no final transcript: words=%d captures=%d upload_ms=%d conversation_ms=%d", len(u.Text), len(conv.Captures), u.SpeechMS, conv.SpeechMS)
	}
}
