package main

import (
	"context"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/speakerstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/usercontentstore"
)

func TestPeopleProfileRetriesTransientFailure(t *testing.T) {
	attempts := 0
	get := lazyProfile(func() (*speakerstore.Profile, error) {
		attempts++
		if attempts == 1 {
			return nil, context.DeadlineExceeded
		}
		return speakerstore.NewProfile(nil, nil), nil
	})
	if _, err := get(); err == nil {
		t.Fatal("first initialization should fail")
	}
	p, err := get()
	if err != nil || p == nil {
		t.Fatal("initialization failure persisted")
	}
	again, err := get()
	if err != nil || again != p || attempts != 2 {
		t.Fatal("successful profile not reused")
	}
}

func TestUserContentRequiresCodec(t *testing.T) {
	var b batch
	opt := options{names: []string{"user-content"}}
	t.Setenv("ENCRYPTION_SECRET", "")
	if b.configure(opt) == nil {
		t.Fatal("accepted missing people encryption key")
	}
	const key = "test-encryption-secret-for-e2e-testing-32chars!"
	t.Setenv("ENCRYPTION_SECRET", key)
	if err := b.configure(opt); err != nil || b.secret != key {
		t.Fatal("people codec not configured")
	}
}

func TestRecapListBudget(t *testing.T) {
	t.Setenv("OMI_LIST_READ_MAX_DOCUMENTS", "31")
	t.Setenv("OMI_LIST_READ_BUDGET_SECONDS", "32")
	var b batch
	var store usercontentstore.Store
	b.bindPeople(&store)
	if store.RecapMaxDocuments != 31 || store.RecapReadBudget != 32*time.Second {
		t.Fatalf("recap list budget = %d documents, %v", store.RecapMaxDocuments, store.RecapReadBudget)
	}
}
