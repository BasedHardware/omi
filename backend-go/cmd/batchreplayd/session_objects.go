package main

import (
	"bytes"
	"context"
	"errors"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// Recorded PCM is staged into an owner-scoped, create-only offline object port.
type sessionObjects map[string][]byte

func fixtureObject(a queue.Admitting, key session.IdempotencyKey) session.ObjectRef {
	return session.ObjectRef{URI: "replay://" + a.Tenant() + "/" + string(key), Generation: 1}
}

func (objects sessionObjects) Stage(_ context.Context, a queue.Admitting, key session.IdempotencyKey, pcm []byte) (session.ObjectRef, error) {
	if err := a.Err(); err != nil {
		return session.ObjectRef{}, err
	}
	ref := fixtureObject(a, key)
	if prior, found := objects[ref.URI]; found && !bytes.Equal(prior, pcm) {
		return session.ObjectRef{}, errors.New("fixture object already has different content")
	}
	objects[ref.URI] = pcm
	return ref, nil
}

func (objects sessionObjects) Restage(ctx context.Context, a queue.Admitting, key session.IdempotencyKey, _ session.ObjectRef, pcm []byte) (session.ObjectRef, bool, error) {
	ref, err := objects.Stage(ctx, a, key, pcm)
	return ref, false, err
}

func (objects sessionObjects) Open(_ context.Context, a queue.Admitting, key session.IdempotencyKey, ref session.ObjectRef) ([]byte, error) {
	if err := a.Err(); err != nil {
		return nil, err
	}
	if ref != fixtureObject(a, key) || objects[ref.URI] == nil {
		return nil, session.ErrAbsent
	}
	return objects[ref.URI], nil
}

func (objects sessionObjects) Delete(_ context.Context, a queue.Admitting, key session.IdempotencyKey, ref session.ObjectRef) error {
	if err := a.Err(); err != nil {
		return err
	}
	if ref != fixtureObject(a, key) {
		return session.ErrAbsent
	}
	delete(objects, ref.URI)
	return nil
}

func (objects sessionObjects) Processable(ctx context.Context, a queue.Admitting, chunks []session.Chunk) ([]bool, error) {
	out := make([]bool, len(chunks))
	for i, c := range chunks {
		_, err := objects.Open(ctx, a, c.Key, c.Object)
		if err != nil && !errors.Is(err, session.ErrAbsent) {
			return nil, err
		}
		out[i] = err == nil
	}
	return out, nil
}
