package main

import (
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/apigate"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews"
	"github.com/BasedHardware/omi/backend-go/internal/api/conversations"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

func init() {
	registered["conversations-read"] = mountConversationsRead
}

func mountConversationsRead(k *Kit) (Mount, error) {
	gate, err := apigate.New(k.Docs, time.Second)
	if err != nil {
		return Mount{}, err
	}
	var shares conversationviews.ShareIndex
	if k.Redis != nil {
		shares = k.Redis
	}
	unit := conversations.Unit(conversationviews.New(k.Docs, crypt.New("")).WithMedia(shares, nil), k.Clock)
	return k.Serve(unit, apitest.Deps{Gate: gate, Limiter: apitest.Unlimited{}}), nil
}
