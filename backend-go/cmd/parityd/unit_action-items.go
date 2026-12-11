package main

import (
	"context"
	"errors"
	"math/big"
	"net"
	"net/url"
	"os"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/actionitemstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/apigate"
	"github.com/BasedHardware/omi/backend-go/internal/api/actionitems"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

func mountActionItems(k *Kit) (Mount, error) {
	gate, err := apigate.New(k.Docs, time.Second)
	if err != nil {
		return Mount{}, err
	}
	// Python consumes three UUIDs before the request's first Firestore ID.
	for range 3 {
		k.IDs.UUID()
	}
	tenants := actionItemParityQueue{url: os.Getenv("TEST_DATABASE_URL"), clock: k.Clock}
	store := actionitemstore.New(k.Docs, k.Redis, tenants, k.Clock, actionitemstore.Config{
		SourceLinks: true, CacheTTL: 30 * time.Second,
		NewID: func() (string, error) { return actionItemFirestoreID(k.IDs.UUID()), nil },
	})
	fixture := actionItemParityPorts{}
	unit, err := actionitems.Unit(actionitems.Ports{
		Reader: store, Conversations: store, Writer: store, Cache: store, Shares: store,
		Search: fixture, Directory: fixture, Throttle: fixture, Links: fixture,
	}, actionitems.Config{
		Clock: k.Clock, ShareBaseURL: actionitems.DefaultShareBaseURL,
		ListBudget: actionitems.DefaultListBudget, ListMaxDocuments: actionitems.DefaultListMaxDocuments,
	})
	if err != nil {
		return Mount{}, err
	}
	return k.Serve(unit, apitest.Deps{Gate: gate, Limiter: apitest.Unlimited{}}), nil
}

// Match the recorder's seeded Firestore automatic document IDs.
func actionItemFirestoreID(uuid string) string {
	const alphabet = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
	number, _ := new(big.Int).SetString(strings.ReplaceAll(uuid, "-", ""), 16)
	modulus := big.NewInt(int64(len(alphabet)))
	remainder := new(big.Int)
	var id [20]byte
	for i := range id {
		id[i] = alphabet[remainder.Mod(number, modulus).Int64()]
		number.Rsh(number, 6)
	}
	return string(id[:])
}

// The case kit has no queue lifecycle. Open and close the real queue around each admission.
type actionItemParityQueue struct {
	url   string
	clock clock.Clock
}

func (q actionItemParityQueue) Tenant(ctx context.Context, tenant string, fn func(*queue.Scope) error) error {
	target, err := url.Parse(q.url)
	if err != nil || target.Scheme != "postgres" || target.RawQuery != "sslmode=disable" {
		return errors.New("action-items parity writes require a local TEST_DATABASE_URL from with-postgres.sh")
	}
	host := net.ParseIP(target.Hostname())
	if host == nil || !host.IsLoopback() {
		return errors.New("action-items parity queue requires a loopback database")
	}
	store, err := queue.Open(ctx, q.url, queuetest.Policy(), []queue.Kind{actionitemstore.EffectsDeclaration()}, nil, q.clock)
	if err != nil {
		return err
	}
	defer store.Close()
	if err := store.Migrate(ctx); err != nil {
		return err
	}
	return store.Tenant(ctx, tenant, fn)
}

type actionItemParityPorts struct{}

func (actionItemParityPorts) Search(context.Context, apix.Call, string, int) ([]string, error) {
	return nil, nil
}

func (actionItemParityPorts) DisplayName(context.Context, apix.Call) (string, error) {
	return "Someone", nil
}

func (actionItemParityPorts) HotClient(context.Context, apix.Call) (bool, int, int) {
	return true, 0, 0
}

func (actionItemParityPorts) Check(context.Context, apix.Call, *string, *string) error {
	return actionitems.ErrLinksUnavailable
}
