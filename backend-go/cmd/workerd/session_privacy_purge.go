package main

import (
	"context"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchobjects"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

type sessionPurger struct {
	store   sessionprivacy.Store
	objects batchobjects.SessionObjects
	queue   *queue.Store
	docs    *docstore.Store
	age     prometheus.Gauge
}

func (p sessionPurger) pass(ctx context.Context) error {
	pass, cancel := context.WithTimeout(ctx, 45*time.Second)
	defer cancel()
	age, err := p.store.OldestPendingAge(pass)
	if err != nil {
		return err
	}
	p.age.Set(age.Seconds())
	for range 32 {
		worked, err := p.store.Purge(pass, p.objects.RemoveStaged, p.verifyDeleted)
		if err != nil || !worked {
			return err
		}
	}
	return nil
}

func (p sessionPurger) verifyDeleted(ctx context.Context, uid, conversation string) (bool, error) {
	ref, err := docstore.Doc("users", uid, "conversations", conversation)
	if err != nil {
		return false, err
	}
	var deleted bool
	err = p.queue.Tenant(ctx, uid, func(scope *queue.Scope) error {
		return p.docs.Fenced(ctx, scope.Admitting(), uid, func(tx *docstore.Tx) error {
			var data struct {
				Deleted bool `firestore:"deleted"`
			}
			exists, readErr := tx.Get(ref, &data)
			deleted = readErr == nil && (!exists || data.Deleted)
			return readErr
		})
	})
	return deleted, err
}
