package main

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"os"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/conformance/batchstub"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

type sessionReplay struct {
	batchstub.KernelCorpus
	base             *kernel
	store            *sessionstore.Store
	intake           session.Intake
	objects          sessionObjects
	uploads          map[string]sessionUpload
	chunks           map[session.IdempotencyKey]batchstub.SessionInput
	erased           map[string]bool
	name, sha        string
	claims           map[string]replayClaim
	paused, reported map[string]bool
	completions      []replayCompletion
	crash            string
}

type sessionUpload struct {
	input batchstub.SessionInput
	key   session.IdempotencyKey
}

func openSessionReplay(ctx context.Context, k *kernel, name, sha string) (*sessionReplay, error) {
	r := &sessionReplay{
		KernelCorpus: k.KernelCorpus, base: k, name: name, sha: sha,
		store: sessionstore.New(k.pool), objects: make(sessionObjects),
		uploads: make(map[string]sessionUpload), chunks: make(map[session.IdempotencyKey]batchstub.SessionInput),
		erased: make(map[string]bool),
		claims: make(map[string]replayClaim), paused: make(map[string]bool), reported: make(map[string]bool),
	}
	if err := r.store.Migrate(ctx); err != nil {
		return nil, err
	}
	r.intake = session.Intake{Queue: k.queue, Store: r.store, Objects: r.objects}
	for _, uid := range r.Owners() {
		if err := r.seed(ctx, uid); err != nil {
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
	if !input.Valid || input.OwnKey || input.Exhausted || r.erased[input.Owner] {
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
	pcm, err := os.ReadFile("audio-" + input.ContentDigest)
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
	chunk, _, err := r.intake.Admit(ctx, input.Owner, session.Audio{
		Bytes: pcm, CaptureStart: input.Start, Duration: input.End - input.Start,
		Route: session.GPU, Silent: !r.SessionSpeech(input), Metadata: metadata,
	})
	if err != nil {
		return err
	}
	r.uploads[ref] = sessionUpload{input: input, key: chunk.Key}
	if _, found := r.chunks[chunk.Key]; !found {
		r.chunks[chunk.Key] = input
	}
	return nil
}
