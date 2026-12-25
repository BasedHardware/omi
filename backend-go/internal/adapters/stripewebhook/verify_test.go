package stripewebhook

import (
	"context"
	"errors"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/cloudhttp"
)

func TestStripeBytes(t *testing.T) {
	ctx := t.Context()
	call := apixtest.NewCall(ctx, t, apixtest.Spec{Principal: apix.Principal{Tenant: "owner"}})
	// Independent Python hmac.digest fixture over the original JSON, including spaces.
	const sig = "71dcadc5a7713fd7abd2a025a6fd3ae84971c222a485ca99eee7273f4c5a9588"
	const header = "t=1000,v1=old,v1=" + sig
	body := []byte(`{ "id": "evt" }`)
	v, err := New("whsec_fixture", clock.Fixed{T: time.Unix(1300, 0)}, 0)
	if err != nil {
		t.Fatal(err)
	}
	if err = v.VerifyStripe(ctx, call, body, header); err != nil {
		t.Fatal(err)
	}
	if err = v.VerifyStripe(ctx, call, []byte(`{"id":"evt"}`), header); !errors.Is(err, ErrSignature) {
		t.Fatal(err)
	}
	if err = v.VerifyStripe(ctx, call, body, "t=1000,v0="+sig); !errors.Is(err, ErrSignature) {
		t.Fatal(err)
	}
	if err = v.VerifyStripe(ctx, call, make([]byte, 1<<20+1), header); !errors.Is(err, cloudhttp.ErrLimit) {
		t.Fatal(err)
	}
	stopped, cancel := context.WithCancel(ctx)
	cancel()
	if err = v.VerifyStripe(stopped, call, body, header); !errors.Is(err, context.Canceled) {
		t.Fatal(err)
	}
	late, err := New("whsec_fixture", clock.Fixed{T: time.Unix(1301, 0)}, 0)
	if err != nil {
		t.Fatal(err)
	}
	if err = late.VerifyStripe(ctx, call, body, header); !errors.Is(err, ErrExpired) {
		t.Fatal(err)
	}
}
