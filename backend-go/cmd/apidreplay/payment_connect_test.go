package apidreplay

import (
	"context"
	"encoding/json"
	"maps"
	"net/http/httptest"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/paymentstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/stripewebhook"
	"github.com/BasedHardware/omi/backend-go/internal/api/payments"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

type connectDelivery struct {
	Name      string            `json:"name"`
	Signature string            `json:"signature"`
	Payload   string            `json:"payload"`
	Before    map[string]any    `json:"before"`
	After     map[string]any    `json:"after"`
	Status    int               `json:"status"`
	Headers   map[string]string `json:"headers"`
	Body      map[string]string `json:"body"`
}

func TestPythonConnect(t *testing.T) {
	data, err := os.ReadFile("testdata/payment-connect/connect.json")
	if err != nil {
		t.Fatal(err)
	}
	var cases []connectDelivery
	if err := json.Unmarshal(data, &cases); err != nil || len(cases) != 13 {
		t.Fatalf("deliveries %d: %v", len(cases), err)
	}
	bench := docstoretest.Open(t)
	const uid = "uid-test-connect"
	ref := bench.Raw.Doc("users/" + uid)
	store := paymentstore.New(bench.Store, clock.Fixed{T: time.Unix(1800000000, 0)}, paymentstore.Config{})
	unit := payments.Connect(store, stripewebhook.Connect("test-only-connect"))
	h := apitest.Open(t, unit, apitest.Deps{Gate: connectGate{bench.Store}, Limiter: apitest.Unlimited{}, Clock: clock.Fixed{T: time.Unix(1800000000, 0)}}).Handler()
	send := func(c connectDelivery) *httptest.ResponseRecorder {
		req := httptest.NewRequestWithContext(t.Context(), "POST", "/v1/stripe/connect/webhook", strings.NewReader(c.Payload))
		if c.Signature != "" {
			req.Header.Set("Stripe-Signature", c.Signature)
		}
		w := httptest.NewRecorder()
		h.ServeHTTP(w, req)
		return w
	}
	for _, c := range cases {
		t.Run(c.Name, func(t *testing.T) {
			before, err := ref.Set(t.Context(), c.Before)
			if err != nil {
				t.Fatal(err)
			}
			w := send(c)
			checkConnectResponse(t, w, c)
			after, err := ref.Get(t.Context())
			if err != nil {
				t.Fatal(err)
			}
			if !maps.Equal(after.Data(), c.After) {
				t.Errorf("stored %v want %v", after.Data(), c.After)
			}
			if maps.Equal(c.Before, c.After) && !before.UpdateTime.Equal(after.UpdateTime) {
				t.Error("unexpected write")
			}
		})
	}
	t.Run("deleting", func(t *testing.T) {
		before, err := ref.Set(t.Context(), cases[0].Before)
		if err != nil {
			t.Fatal(err)
		}
		bench.Mark(t, uid, map[string]any{"wipe_status": "pending"})
		if w := send(cases[0]); w.Code < 400 {
			t.Fatalf("deleting status %d", w.Code)
		}
		if writeErr := store.DefaultStripe(t.Context(), apitest.CallForTest(t, uid)); writeErr == nil {
			t.Fatal("marker ignored")
		}
		after, err := ref.Get(t.Context())
		if err != nil || !before.UpdateTime.Equal(after.UpdateTime) {
			t.Fatalf("changed while deleting: %v", err)
		}
	})
}

func checkConnectResponse(t *testing.T, w *httptest.ResponseRecorder, c connectDelivery) {
	t.Helper()
	var got map[string]string
	if err := json.Unmarshal(w.Body.Bytes(), &got); err != nil {
		t.Fatal(err)
	}
	if w.Code != c.Status || !maps.Equal(got, c.Body) {
		t.Errorf("got %d %v want %d %v", w.Code, got, c.Status, c.Body)
	}
	for k, v := range c.Headers {
		if w.Header().Get(k) != v {
			t.Errorf("%s got %q want %q", k, w.Header().Get(k), v)
		}
	}
}

type connectGate struct{ docs *docstore.Store }

func (g connectGate) Status(ctx context.Context, tenant string) (apix.Marker, error) {
	fields, err := g.docs.ReadDeletionMarker(ctx, tenant)
	return apix.Marker{Exists: fields != nil, Status: fields["wipe_status"]}, err
}
