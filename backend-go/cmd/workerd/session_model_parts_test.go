package main

import (
	"crypto/sha256"
	"encoding/json"
	"errors"
	"fmt"
	"math"
	"math/rand/v2"
	"slices"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/transcriptparts"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestRecordingModelParts(t *testing.T) {
	t.Run("23", func(t *testing.T) {
		b := openPartsBench(t, true)
		row := b.start(t, "standard", "standard", sequence(0, 10))
		before := b.read(t, row)
		err := b.flush(t, &row, sequence(0, 3*longSession))
		if err == nil || transcriptparts.Is(b.doc(t, row)["transcript_segments"]) || len(b.children(t, row)) != 0 {
			t.Fatal("standard size refusal changed storage")
		}
		sameSegments(t, b.read(t, row), before)
	})
	t.Run("24", func(t *testing.T) {
		f := openRecordFixture(t, nil)
		f.removeConversation("recording")
		ctx := t.Context()
		if _, err := f.db.Raw.Collection("users").Doc(f.uid).Set(ctx, map[string]any{"data_protection_level": "enhanced"}); err != nil {
			t.Fatal(err)
		}
		f.runtime.writer.PartsEnabled = func(string) bool { return true }
		b := partsBench{db: f.db, writer: f.runtime.writer}
		late := 1 + rand.New(rand.NewPCG(24, 1)).IntN(8)
		t.Logf("seed=24 late=%d", late)
		var seconds float64
		for _, keys := range [][]int{sequence(0, longSession, late), {late}} {
			seconds += settleLong(f, keys)
			f.publishTwice()
			row := session.Session{UID: f.uid, ConversationID: f.sid}
			if !transcriptparts.Is(b.doc(t, row)["transcript_segments"]) {
				t.Fatal("expected multipart recording")
			}
			if len(keys) == 1 {
				keys = sequence(0, longSession)
			}
			checkLongWords(t, b.read(t, row), keys)
			var billed float64
			if err := f.pool.QueryRow(ctx, "SELECT speech_seconds FROM owner_usage WHERE uid=$1", f.uid).Scan(&billed); err != nil || math.Abs(seconds-billed) > 1e-6 {
				t.Fatalf("multipart usage %f want %f: %v", billed, seconds, err)
			}
		}
	})
}

func settleLong(f *recordFixture, keys []int) float64 {
	t, ctx := f.t, f.t.Context()
	var seconds float64
	f.scope(func(a queue.Admitting) error {
		for _, i := range keys {
			at := partsStart + float64(i)*partsChunkSecs
			ch := session.Chunk{UID: f.uid, Key: session.Key(f.uid, at, sha256.Sum256([]byte{byte(i)})), State: session.Pending, Route: session.GPU, CaptureStart: at, CaptureEnd: at + partsChunkSecs,
				Object: session.ObjectRef{URI: fmt.Sprintf("gs://fixture/%d", i), Generation: 1}, Metadata: []byte(`{"client_device_id":"ios_01234567","source":"omi"}`)}
			if _, _, err := f.store.Admit(ctx, a, ch); err != nil {
				return err
			}
		}
		return nil
	})
	leases, err := f.store.Claim(ctx, session.GPU, len(keys), 7200, time.Minute)
	if err != nil || len(leases) != len(keys) {
		t.Fatalf("claimed %d/%d: %v", len(leases), len(keys), err)
	}
	f.scope(func(a queue.Admitting) error {
		for _, held := range leases {
			ch := held.Chunk
			f.sid = ch.SessionID
			token := held.Reservation()
			if ok, grantErr := f.store.Authorize(ctx, a, ch.Key, token); grantErr != nil || !ok {
				return errors.Join(errors.New("multipart grant failed"), grantErr)
			}
			result := partsSpeech(int((ch.CaptureStart - partsStart) / partsChunkSecs))
			seconds += result.speech
			for _, first := range []bool{true, false} {
				if ok, settleErr := f.store.Settle(ctx, a, ch.Key, token, session.Result{Payload: result.body, SpeechSeconds: result.speech, Paid: true}); settleErr != nil || ok != first {
					return errors.Join(errors.New("multipart settlement replay"), settleErr)
				}
			}
		}
		return nil
	})
	return seconds
}

func checkLongWords(t *testing.T, rows []any, keys []int) {
	t.Helper()
	var want, got []string
	for _, i := range keys {
		var payload struct {
			Words []struct {
				Word string `json:"word"`
			} `json:"words"`
		}
		if err := json.Unmarshal(partsSpeech(i).body, &payload); err != nil {
			t.Fatal(err)
		}
		for _, word := range payload.Words {
			want = append(want, word.Word)
		}
	}
	for _, row := range rows {
		text := as[string](t, as[map[string]any](t, row)["text"])
		got = append(got, strings.Fields(strings.ToLower(text))...)
	}
	if !slices.Equal(got, want) {
		t.Fatalf("multipart words differ: %d want %d", len(got), len(want))
	}
}
