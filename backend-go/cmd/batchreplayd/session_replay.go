package main

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"math"
	"os"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchconv"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/conformance/batchstub"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

type sessionReplay struct {
	batchstub.SessionCorpus
	base                *replayDatabase
	store               *sessionstore.Store
	privacy             sessionprivacy.Store
	attempts            int
	lastElapsed         time.Duration
	retries             map[session.IdempotencyKey]replayRetry
	intake              session.Intake
	objects             sessionObjects
	uploads             map[string]sessionUpload
	chunks              map[session.IdempotencyKey]batchstub.SessionInput
	erased              map[string]bool
	name, sha           string
	claims              map[string]replayClaim
	paused              map[string]bool
	completions         []replayCompletion
	crash, publishFault string
}

type sessionUpload struct {
	input batchstub.SessionInput
	keys  []session.IdempotencyKey
}

func openSessionReplay(ctx context.Context, k *replayDatabase, corpus batchstub.SessionCorpus, name, sha string) (*sessionReplay, error) {
	r := &sessionReplay{
		SessionCorpus: corpus, base: k, name: name, sha: sha,
		store: sessionstore.New(k.pool, k.queue), privacy: sessionprivacy.New(k.pool), objects: make(sessionObjects),
		retries: make(map[session.IdempotencyKey]replayRetry),
		uploads: make(map[string]sessionUpload), chunks: make(map[session.IdempotencyKey]batchstub.SessionInput),
		erased: make(map[string]bool),
		claims: make(map[string]replayClaim), paused: make(map[string]bool),
	}
	r.store.Policy = r.objects
	r.privacy.DiscardProvisional = batchconv.SessionWriter{Docs: k.docs}.ProvisionalCleanup(k.queue)
	r.attempts = r.SessionMaxAttempts()
	if r.attempts <= 0 {
		r.attempts = sessionstore.DefaultMaxAttempts
	}
	if err := r.store.Migrate(ctx); err != nil {
		return nil, err
	}
	if err := r.privacy.Migrate(ctx); err != nil {
		return nil, err
	}
	r.intake = session.Intake{Queue: k.queue, Store: r.store, Objects: r.objects}
	for _, uid := range r.Owners() {
		if err := r.seed(ctx, uid); err != nil {
			return nil, err
		}
	}
	for ref := range r.SessionTargets() {
		in, err := r.SessionInput(ref)
		if err != nil {
			return nil, err
		}
		if err := r.seedTarget(ctx, in); err != nil {
			return nil, err
		}
	}
	return r, nil
}

func (r *sessionReplay) seed(ctx context.Context, uid string) error {
	ref, err := docstore.Doc("users", uid)
	if err != nil {
		return err
	}
	return r.base.queue.Tenant(ctx, uid, func(scope *queue.Scope) error {
		fact := r.Funding(uid)
		if fact.Generation > 0 {
			if err := scope.ObserveEntitlement(ctx, queue.EntitlementSnapshot{Generation: fact.Generation, Exhausted: fact.Exhausted}); err != nil {
				return err
			}
		}
		return r.base.observer.Fenced(ctx, scope.Admitting(), uid, func(tx *docstore.Tx) error {
			return tx.Set(ref, map[string]any{"data_protection_level": "standard", "private_cloud_sync_enabled": true})
		})
	})
}

func (r *sessionReplay) admit(ctx context.Context, ref string) error {
	input, err := r.SessionInput(ref)
	if err != nil {
		return err
	}
	if _, found := r.uploads[ref]; !found {
		r.uploads[ref] = sessionUpload{input: input}
	}
	if !input.Valid || input.OwnKey || r.erased[input.Owner] ||
		(input.Exhausted && r.Funding(input.Owner).Generation <= 0) {
		return nil
	}
	if r.crash == "before_admission_commit" {
		r.crash = ""
		return nil
	}
	if r.crash == "after_admission_commit" {
		r.crash = ""
	}
	expected, err := hex.DecodeString(input.ContentDigest)
	if err != nil || len(expected) != sha256.Size || hex.EncodeToString(expected) != input.ContentDigest {
		return errors.New("invalid fixture digest")
	}
	// The corpus permits at most two hours of mono PCM16 at 16 kHz.
	file, err := os.Open("audio-" + input.ContentDigest)
	if err != nil {
		return err
	}
	pcm, err := readFixture(file, 7200*16000*2)
	if err != nil {
		return err
	}
	digest := sha256.Sum256(pcm)
	if digest != [sha256.Size]byte(expected) {
		return errors.New("fixture audio digest mismatch")
	}
	metadata, err := json.Marshal(session.Metadata{
		EngineEpoch: 1, PrivacyGeneration: input.PrivacyGeneration, Source: "omi",
		ClientDeviceID: input.Device, ConversationID: input.Target, Fresh: true, UntrustedCapture: input.Untrusted,
	})
	if err != nil {
		return err
	}
	audio, inputs, err := r.preparedAudio(input, pcm, metadata)
	if err != nil {
		return err
	}
	receipt, err := r.intake.AdmitUpload(ctx, input.Owner, audio, session.UploadDetails{Files: 1, Lane: "fresh"})
	if err != nil {
		return err
	}
	known := sessionUpload{input: input}
	if len(receipt.Chunks) != len(inputs) {
		return errors.New("session upload lost a prepared chunk")
	}
	for i, chunk := range receipt.Chunks {
		known.keys = append(known.keys, chunk.Key)
		if _, found := r.chunks[chunk.Key]; !found {
			r.chunks[chunk.Key] = inputs[i]
		}
	}
	r.uploads[ref] = known
	return nil
}

func (r *sessionReplay) preparedAudio(input batchstub.SessionInput, pcm []byte, metadata []byte) ([]session.Audio, []batchstub.SessionInput, error) {
	audio := make([]session.Audio, 0, len(input.Captures))
	inputs := make([]batchstub.SessionInput, 0, len(input.Captures))
	const sampleRate, bytesPerSample = 16000, 2
	origin := input.Captures[0].StartUS
	for i, capture := range input.Captures {
		chunk := input
		chunk.Captures = input.Captures[i : i+1]
		chunk.Start, chunk.End = float64(capture.StartUS)/1e6, float64(capture.EndUS)/1e6
		left := int(math.Round(float64(capture.StartUS-origin)*sampleRate/1e6)) * bytesPerSample
		right := int(math.Round(float64(capture.EndUS-origin)*sampleRate/1e6)) * bytesPerSample
		if left < 0 || right > len(pcm) || left >= right {
			return nil, nil, errors.New("prepared chunk exceeds recorded PCM")
		}
		audio = append(audio, session.Audio{
			Bytes: pcm[left:right], CaptureStart: chunk.Start, Duration: chunk.End - chunk.Start,
			Route: session.GPU, Silent: !r.SessionSpeech(chunk), Metadata: metadata,
		})
		inputs = append(inputs, chunk)
	}
	return audio, inputs, nil
}

func (r *sessionReplay) seedTarget(ctx context.Context, in batchstub.SessionInput) error {
	if len(in.Captures) == 0 {
		return errors.New("missing replay target captures")
	}
	ref, err := docstore.Doc("users", in.Owner, "conversations", in.Target)
	if err != nil {
		return err
	}
	return r.base.queue.Tenant(ctx, in.Owner, func(scope *queue.Scope) error {
		return r.base.observer.Fenced(ctx, scope.Admitting(), in.Owner, func(tx *docstore.Tx) error {
			return tx.Set(ref, map[string]any{"data_protection_level": "standard", "recording": true,
				"started_at": time.UnixMicro(in.Captures[0].StartUS), "finished_at": time.UnixMicro(in.Captures[len(in.Captures)-1].EndUS)})
		})
	})
}
