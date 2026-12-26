package main

import (
	"crypto/rand"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/disclosure"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/goalstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/screenframestore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/workstreamstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/screenframes"
	"github.com/BasedHardware/omi/backend-go/internal/api/workstreams"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

func (b *batch) frames() (apix.Unit, error) {
	s := screenframestore.Store{History: b.historyConfig().History, SharedCard: disclosure.SharedCard, Docs: b.docs, Redis: b.redis, Clock: clock.System{}, Codec: crypt.New(b.secret)}
	bucket, images, err := b.ownerImages(s)
	if err != nil {
		return apix.Unit{}, err
	}
	s.Approved = images
	p := screenframes.Ports{Activity: s, Requests: s, Promotions: s, Screenshots: s, NewID: rand.Text}
	if images == nil {
		return screenframes.Unit(p), nil
	}
	return screenframes.WithOwnerStorage(p, bucket, images), nil
}

func (b *batch) workIntents() (apix.Unit, error) {
	return workstreams.IntentUnit(workstreamstore.Intents{Store: workstreamstore.New(b.docs, clock.System{}, nil), Items: b.itemStore().Invalidator()}), nil
}

func (b *batch) workstreamDetail() (apix.Unit, error) {
	c := clock.System{}
	return workstreams.DetailUnit(workstreamstore.New(b.docs, c, nil), goalstore.New(b.docs, c, nil, nil).WorkstreamTasks), nil
}
