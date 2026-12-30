package main

import (
	"context"
	"errors"
	"net"
	"os"
	"strings"

	"github.com/BasedHardware/omi/backend-go/cmd/apid/livepoll"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/historygate"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/syncreceipts"
	"github.com/BasedHardware/omi/backend-go/internal/api/convwrite"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

func (b *batch) convwrite() (apix.Unit, error) {
	if b.docs == nil {
		return convwrite.Actions(nil), nil
	}
	s := livepoll.New(b.docs, b.redis, clock.System{}, crypt.New(b.secret), os.LookupEnv, b.observeDamage)
	// A read-only process serves only the preview, which never checks a plan.
	if b.mode != ModeReadOnly && s.SubscriptionLaunch.IsZero() {
		return apix.Unit{}, errors.New("convwrite requires a valid SUBSCRIPTION_LAUNCH_DATE")
	}
	s.SetUsagePlane(b.primary.Project, b.primary.Database)
	if err := b.initConversationReads(); err != nil {
		return apix.Unit{}, err
	}
	s.RefusePaidLock = b.conversationReads.RefuseActionRecovery
	if b.mode != ModeReadOnly && os.Getenv("FIRESTORE_EMULATOR_HOST") == "" {
		s.WithOwnerLookup(b.primary.Project, "")
	}
	if host := os.Getenv("TYPESENSE_HOST"); b.mode != ModeReadOnly && host != "" && !strings.ContainsAny(host, "/:?#@") {
		if port := os.Getenv("TYPESENSE_HOST_PORT"); port != "" {
			host = net.JoinHostPort(host, port)
		}
		scheme := os.Getenv("TYPESENSE_PROTOCOL")
		if scheme == "" {
			scheme = "https"
		}
		s.WithIndex(scheme+"://"+host, os.Getenv("TYPESENSE_API_KEY"), os.Getenv("TYPESENSE_CONVERSATION_INDEX_WRITES"), os.Getenv("TYPESENSE_CONNECTION_TIMEOUT_SECONDS"))
	}
	overrides := map[string]bool{}
	for key := range strings.SplitSeq(os.Getenv("OMI_RELIABILITY_EXPERIMENTS"), ",") {
		overrides[strings.TrimSpace(key)] = true
	}
	var gate syncreceipts.Gate
	if b.flags != nil {
		gate.Snapshot = b.flags.Snapshot
	}
	s.History = func(ctx context.Context, c apix.Call) (string, bool) {
		return gate.FreshPayload(ctx, c, historygate.Key, historygate.MaxFlagAge)
	}
	s.Experiment = func(ctx context.Context, c apix.Call, key string) bool {
		return overrides["all"] || overrides[key] || gate.Enabled(ctx, c, key)
	}
	return convwrite.Actions(s), nil
}
