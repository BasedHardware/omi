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
	opt := options{mode: ModeFull, names: []string{"user-content"}}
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

// Wave 2B has the public shared recap, without an owner encryption key.
func TestSharedRecapWithoutOwnerCodec(t *testing.T) {
	t.Setenv("ENCRYPTION_SECRET", "")
	opt := options{names: []string{"user-content"}, mode: ModeReadOnly}
	selected, err := registeredUnits().resolve(opt.mode, opt.names)
	if err != nil {
		t.Fatal(err)
	}
	var b batch
	if err = b.configure(opt); err != nil {
		t.Fatal(err)
	}
	unit, err := selected[0].bind(&b)
	if err != nil {
		t.Fatal(err)
	}
	if len(unit.Routes) != 1 || unit.Routes[0].Pattern != "/v1/daily-summaries/{summary_id}/shared" {
		t.Fatal("unexpected read-only user-content routes")
	}
}

func TestSpeakerUnitsRequireCodecForWrites(t *testing.T) {
	const key = "test-encryption-secret-for-e2e-testing-32chars!"
	for _, unit := range []string{"speakers", "speakerstail"} {
		opt := options{mode: ModeFull, names: []string{unit}}
		var b batch
		t.Setenv("ENCRYPTION_SECRET", "")
		if b.configure(opt) == nil {
			t.Errorf("%s accepted missing speech encryption key", unit)
		}
		t.Setenv("ENCRYPTION_SECRET", key)
		if err := b.configure(opt); err != nil || b.secret != key {
			t.Errorf("%s codec not configured", unit)
		}
	}
	t.Setenv("ENCRYPTION_SECRET", "")
	if err := (&batch{}).configure(options{mode: ModeReadOnly, names: []string{"speakers"}}); err != nil {
		t.Fatal(err)
	}
}
