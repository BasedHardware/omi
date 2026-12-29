package paymentstailstore_test

import (
	"context"
	"encoding/json"
	"errors"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/paymentstailstore"
	tail "github.com/BasedHardware/omi/backend-go/internal/api/paymentstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

func TestConcurrentEffects(t *testing.T) {
	s := setup(t)
	s.seed(t, true)
	for _, i := range []int{stripeEventCase, retentionCase, promoCase, rtdnCase} {
		x := examples()[i]
		auth := apitest.Bearer(uid)
		if i == rtdnCase {
			auth = "Bearer " + apitest.TestOIDCIdentity
			x.body = pushBody(t)
		}
		start := make(chan struct{})
		codes := make(chan int, 4)
		for range 4 {
			go func() {
				<-start
				codes <- s.request(t, x, auth, "fixture").Code
			}()
		}
		close(start)
		var served bool
		for range 4 {
			status := <-codes
			if status == 200 {
				served = true
			} else if status != 409 && status != 503 {
				t.Errorf("%s status %d", x.path, status)
			}
		}
		if !served {
			t.Errorf("no completed request for %s", x.path)
		}
		s.check(t, x, 200)
	}
	f := s.f
	if f.webhook.Load() != 1 || f.promo.Load() != 1 || f.retain.Load() != 1 || f.notice.Load() != 1 {
		t.Fatal("duplicate concurrent effect")
	}
}

func TestMonthlyLock(t *testing.T) {
	s := setup(t)
	s.seed(t, true)
	ctx := t.Context()
	key := "users:" + uid + ":monthly_switch_lock"
	if err := s.store.Redis.SetEX(ctx, key, "other", time.Minute); err != nil {
		t.Fatal(err)
	}
	x := examples()[monthlyCase]
	x.want = "progress"
	s.check(t, x, 409)
	value, _, err := s.store.Redis.Get(ctx, key)
	if err != nil || value != "other" || s.f.monthly.Load() != 0 {
		t.Fatal("lost lock or billed")
	}
	if _, err = s.store.Redis.Del(ctx, key); err != nil {
		t.Fatal(err)
	}
	s.check(t, examples()[monthlyCase], 200)
}

func TestMarkerDuringAttempt(t *testing.T) {
	s := setup(t)
	c := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Tenant: uid}})
	r, err := s.store.Begin(t.Context(), c, "midflight", false)
	if err != nil {
		t.Fatal(err)
	}
	s.b.Mark(t, uid, map[string]any{"wipe_status": "wipe_in_progress"})
	if err = s.store.Finish(t.Context(), c, r, []byte("done")); !errors.Is(err, docstore.ErrOwnerDeleting) || errors.Is(err, apix.ErrAccountErased) {
		t.Fatalf("receipt write %v", err)
	}
}

func TestPushRelease(t *testing.T) {
	s := setup(t)
	ctx := t.Context()
	c := apixtest.NewCall(ctx, t, apixtest.Spec{Principal: apix.Principal{Class: apix.AuthInternalOIDC}})
	key := redistest.Unique(t, "push")
	r, err := s.store.ClaimPush(ctx, c, key)
	if err != nil {
		t.Fatal(err)
	}
	if err = s.store.FinishPush(ctx, c, r, ""); err != nil {
		t.Fatal(err)
	}
	next, err := s.store.ClaimPush(ctx, c, key)
	if err != nil || len(next.Result) != 0 {
		t.Fatal("released claim became success")
	}
	if e := s.store.FinishPush(ctx, c, r, "wrong"); e == nil {
		t.Fatal("stale completion accepted")
	}
	if err = s.store.FinishPush(ctx, c, next, "done"); err != nil {
		t.Fatal(err)
	}
}

func TestMoneyRefusals(t *testing.T) {
	s := setup(t)
	s.seed(t, true)
	s.check(t, example{"POST", "/v1/payments/checkout-session", `{"price_id":"price_1","currency":"CAD"}`, "Prices have changed"}, 400)
	s.check(t, example{"POST", "/v1/payments/checkout-session", `{"price_id":"hidden"}`, "Unknown price_id"}, 400)
	s.check(t, example{"POST", "/v1/payments/prepaid-code/redeem", `{"code":"paid"}`, "has_plan"}, 409)
	s.seed(t, false)
	s.check(t, example{"POST", "/v1/payments/retention-offer", "", "No active Stripe"}, 400)
	s.check(t, example{"POST", "/v1/payments/redeem-code", `{"code":"A"}`, "Start your plan"}, 400)
	s.check(t, example{"POST", "/v1/payments/customer-portal", "", "No Stripe customer"}, 400)
	s.check(t, example{"POST", "/v1/users/me/referral/claim", `{"code":"bad"}`, "Referral link not found"}, 404)
	if s.f.prepay.Load()+s.f.promo.Load()+s.f.retain.Load() != 0 {
		t.Fatal("billed on refusal")
	}
}

func TestExplicitDefault(t *testing.T) {
	s := setup(t)
	s.seed(t, true)
	s.check(t, examples()[setMethodCase], 200)
	s.check(t, examples()[paypalSaveCase], 200)
	body := s.check(t, examples()[methodsCase], 200)
	if !strings.Contains(body, `"default":"stripe"`) {
		t.Fatal("explicit default overwritten")
	}
	c := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Tenant: uid}})
	a, err := s.store.Account(t.Context(), c)
	if err != nil || a.PayPal == nil || *a.PayPal != (tail.PayPal{Email: "foo@example.com", URL: "https://paypal.me/foo"}) {
		t.Fatal("paypal details not normalized")
	}
}

func TestStorefrontRollout(t *testing.T) {
	s := setup(t)
	s.f.flags.Storefront = false
	s.check(t, example{"GET", "/v2/payments/plans", "", "Storefront is not enabled"}, 404)
	s.f.flags.Storefront = true
	s.f.flags.HideUI = true
	s.check(t, example{"GET", "/v2/payments/plans", "", `"show_subscription_ui":false`}, 200)
	if s.b.Exists(t, "users/"+uid) {
		t.Fatal("provisioned subscription on read")
	}
}

type markBeforeRead struct {
	*paymentstailstore.Store
	mark func()
}

func (s markBeforeRead) Account(ctx context.Context, c apix.Call) (tail.Account, error) {
	s.mark()
	return s.Store.Account(ctx, c)
}

func TestDeletionAfterGate(t *testing.T) {
	s := setup(t)
	store := markBeforeRead{s.store, func() {
		s.b.Mark(t, uid, map[string]any{"wipe_status": "pending_deletion"})
	}}
	s.h = apitest.Open(t, tail.Unit(tail.Ports{Store: store}), apitest.Deps{Gate: gate{s.b.Store}, Limiter: apitest.Unlimited{}}).Handler()
	s.check(t, example{"POST", "/v1/payments/customer-portal", "", "account_pending_deletion"}, 403)
}

func TestMonthlyRejectsUnknownPrice(t *testing.T) {
	s := setup(t)
	s.seed(t, true)
	x := examples()[monthlyCase]
	x.body = `{"price_id":"price_other","expected_amount":100}`
	x.want = "Unknown price_id"
	s.check(t, x, 400)
	if s.f.monthly.Load() != 0 {
		t.Fatal("forwarded unknown price to Stripe")
	}
}

func TestPlayPortalUsesConfiguredURL(t *testing.T) {
	s := setup(t)
	if _, err := s.b.Raw.Doc("users/"+uid).Set(t.Context(), map[string]any{"subscription": map[string]any{"provider": "play"}}); err != nil {
		t.Fatal(err)
	}
	body := s.check(t, example{"POST", "/v1/payments/customer-portal", "", ""}, 200)
	var response struct {
		URL string `json:"url"`
	}
	if err := json.Unmarshal([]byte(body), &response); err != nil {
		t.Fatal(err)
	}
	if response.URL != "https://play.google.com/store/account/subscriptions?sku=custom_plan&package=org.example.app" {
		t.Fatalf("unexpected management URL %q", response.URL)
	}
}

func TestHiddenStorefrontUsesCatalogRevision(t *testing.T) {
	s := setup(t)
	s.f.flags.HideUI = true
	s.check(t, example{"GET", "/v2/payments/plans", "", `"catalog_revision":42`}, 200)
}

// Either half of a monthly switch may lose its reply: the receipt's commit or the shared lock.
func TestAMonthlySwitchSurvivesALostReply(t *testing.T) {
	uid := redistest.Unique(t, "switch")
	c := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Class: apix.AuthFirebaseUser, Tenant: uid}})
	docs, lostCommit := docstoretest.OpenLossy(t, "until")
	redis, lostLock := redistest.Lossy(t, os.Getenv, uid)
	store := &paymentstailstore.Store{Docs: docs.Store, Redis: redis, Clock: clock.Fixed{T: time.Unix(1800000000, 0)}}
	receipt, err := store.Begin(t.Context(), c, "switch", true)
	if err != nil || !receipt.Monthly || lostCommit() != 1 || lostLock() != 1 {
		t.Fatalf("begin = %+v, %v after %d and %d lost replies", receipt, err, lostCommit(), lostLock())
	}
	if _, err := store.Begin(t.Context(), c, "switch", true); err == nil {
		t.Fatal("a second switch started")
	}
	if err := store.Finish(t.Context(), c, receipt, []byte(`{}`)); err != nil {
		t.Fatal(err)
	}
}
