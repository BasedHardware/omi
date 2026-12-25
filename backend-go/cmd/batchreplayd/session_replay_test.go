package main

import (
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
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
	corpus, err := batchstub.OpenSessionCorpus(c, timeline, sha)
	replayOK(t, err)
	h := queuetest.Open(t, queuetest.Policy())
	emulator := os.Getenv("FIRESTORE_EMULATOR_HOST")
	if emulator == "" {
		docstoretest.Open(t) // Enforces TEST_FIRESTORE_REQUIRED.
	}
	base, err := openReplayDatabase(ctx, h.URL, emulator, emulator)
	replayOK(t, err)
	t.Cleanup(func() { replayOK(t, base.close()) })
	replay, err := openSessionReplay(ctx, base, corpus, c.Name, sha)
	replayOK(t, err)
	for _, step := range []batchstub.Step{{Do: "upload", Upload: "u1"}, {Do: "upload", Upload: "u1"},
		{Do: "lease", Who: "worker"},
		{Do: "complete", Who: "worker"}, {Do: "complete", Who: "worker"},
		{Do: "lease", Who: "worker"}, {Do: "complete", Who: "worker"}, {Do: "drain"}} {
		replayOK(t, replay.step(ctx, step))
		if step.Do == "lease" {
			for _, override := range []string{"token", "uri", "outcome"} {
				reportErr := replay.reportClaim(ctx, batchstub.Step{Do: "complete", Who: step.Who, Override: override})
				if reportErr == nil || replay.claims[step.Who].reported {
					t.Fatalf("accepted %q override before first report", override)
				}
			}
		}
	}
	// Refusal can arrive after selection but before the publication scope opens.
	now := time.Now().Add(time.Minute).Truncate(time.Microsecond)
	targets, err := replay.privacy.PublicationTargets(ctx, now, 100)
	replayOK(t, err)
	if len(targets) != 1 {
		t.Fatalf("expected one pending publication, got %d", len(targets))
	}
	notice := sessionprivacy.Notice{UID: targets[0].UID, Revision: now, Refused: true}
	replayOK(t, replay.privacy.Apply(ctx, notice))
	fault := "flush"
	replayOK(t, replay.publishTarget(ctx, targets[0], now, replaySessionWriter{fault: &fault}))
	if fault == "" {
		t.Fatal("refused publication reached the writer")
	}
	notice.Revision, notice.Refused = now.Add(time.Second), false
	replayOK(t, replay.privacy.Apply(ctx, notice))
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

func readReplayFixture(t *testing.T, name string) []byte {
	t.Helper()
	data, err := os.ReadFile(filepath.Join("../../../backend/testing/batch_replay", name))
	replayOK(t, err)
	return data
}

func replayOK(t *testing.T, err error) {
	t.Helper()
	if err != nil {
		t.Fatal(err)
	}
}
