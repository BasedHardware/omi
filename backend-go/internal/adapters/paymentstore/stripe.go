package paymentstore

import (
	"context"
	"encoding/base64"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/url"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/payments"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
	"github.com/BasedHardware/omi/backend-go/internal/platform/safehttp"
)

const (
	// StripeOrigin is the public API origin. Only fixtures override it, with loopback.
	StripeOrigin    = "https://api.stripe.com"
	stripeVersion   = "2024-11-20.acacia"
	stripeBodyLimit = 2 << 20
)

var (
	errStripe      = errors.New("payments: Stripe read unavailable")
	errRetryStripe = errors.New("payments: Stripe requested a retryable read")
)

// Stripe is a deliberately read-only transport using the Python SDK's API version.
type Stripe struct {
	origin, key string
	client      *http.Client
	cache       *redisx.Client
	clock       clock.Clock
}

// NewStripe binds the Stripe read surface. Redirects are never followed.
func NewStripe(origin, key string, cache *redisx.Client, clk clock.Clock) (*Stripe, error) {
	if origin != "" && !validStripeOrigin(origin) {
		return nil, errors.New("payments: Stripe origin must be the Stripe API or a loopback fixture")
	}
	client := &http.Client{
		Transport: &http.Transport{
			DialContext:       (&net.Dialer{Timeout: 5 * time.Second}).DialContext,
			ForceAttemptHTTP2: true, MaxIdleConns: 20, IdleConnTimeout: 90 * time.Second, TLSHandshakeTimeout: 5 * time.Second,
		},
		Timeout:       10 * time.Second,
		CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse },
	}
	return &Stripe{origin: strings.TrimRight(origin, "/"), key: key, client: client, cache: cache, clock: clk}, nil
}

func validStripeOrigin(raw string) bool {
	u, err := url.Parse(raw)
	if err != nil || u.Host == "" || u.User != nil || u.RawQuery != "" || u.Fragment != "" || (u.Path != "" && u.Path != "/") {
		return false
	}
	if strings.TrimRight(raw, "/") == StripeOrigin {
		return true
	}
	ip := net.ParseIP(u.Hostname())
	return u.Scheme == "http" && ip != nil && ip.IsLoopback()
}

var (
	_ payments.Stripe        = (*Stripe)(nil)
	_ payments.YearlyPricing = (*Stripe)(nil)
)

// Subscription reads a subscription with only the requested expansions.
func (s *Stripe) Subscription(ctx context.Context, call apix.Call, id string, retry bool, expand ...string) (payments.Subscription, error) {
	query := make(url.Values, len(expand))
	for i, field := range expand {
		query.Set(fmt.Sprintf("expand[%d]", i), field)
	}
	sub, err := stripeGet[payments.Subscription](ctx, call, s, "subscriptions", id, query)
	// The offer routes use Stripe's default two retries. The catalog's shared budget uses one attempt.
	for delay := 500 * time.Millisecond; retry && errors.Is(err, errRetryStripe) && delay <= time.Second; delay *= 2 {
		select {
		case <-ctx.Done():
			return payments.Subscription{}, ctx.Err()
		case <-s.clock.After(delay):
		}
		sub, err = stripeGet[payments.Subscription](ctx, call, s, "subscriptions", id, query)
	}
	return sub, err
}

// Price reads a Stripe Price.
func (s *Stripe) Price(ctx context.Context, call apix.Call, id string) (payments.Price, error) {
	return stripeGet[payments.Price](ctx, call, s, "prices", id, nil)
}

// PriceOptions reads expanded currency options. A shared cache hit is optional.
// The route never fills the cache when it misses.
func (s *Stripe) PriceOptions(ctx context.Context, call apix.Call, id string, cached bool) (payments.Price, error) {
	if cached && s.cache != nil {
		key := "cache:" + base64.StdEncoding.EncodeToString([]byte("stripe_price_currency_options:"+id))
		if raw, found, err := s.cache.Get(ctx, key); err == nil && found {
			var price payments.Price
			if json.Unmarshal([]byte(raw), &price) == nil && price.ID == id {
				return price, nil
			}
		}
	}
	return stripeGet[payments.Price](ctx, call, s, "prices", id, url.Values{"expand[0]": {"currency_options"}})
}

// Customer reads a Stripe customer's currency and metadata.
func (s *Stripe) Customer(ctx context.Context, call apix.Call, id string) (payments.Customer, error) {
	return stripeGet[payments.Customer](ctx, call, s, "customers", id, nil)
}

// Coupon reads the existing experiment coupon.
func (s *Stripe) Coupon(ctx context.Context, call apix.Call, id string) (payments.Coupon, error) {
	return stripeGet[payments.Coupon](ctx, call, s, "coupons", id, nil)
}

// ScheduledPrice reads the first eligible schedule's second-phase price.
func (s *Stripe) ScheduledPrice(ctx context.Context, call apix.Call, customer string) (string, error) {
	var list struct {
		Data []struct {
			Status string `json:"status"`
			Phases []struct {
				Items []struct {
					Price string `json:"price"`
				} `json:"items"`
			} `json:"phases"`
		} `json:"data"`
	}
	query := url.Values{"customer": {customer}, "limit": {"2"}}
	err := s.request(ctx, call, http.MethodGet, "/v1/subscription_schedules?"+query.Encode(), "", &list)
	if err != nil {
		return "", err
	}
	for _, schedule := range list.Data {
		if (schedule.Status == "active" || schedule.Status == "not_started") && len(schedule.Phases) > 1 && len(schedule.Phases[1].Items) > 0 {
			return schedule.Phases[1].Items[0].Price, nil
		}
	}
	return "", nil
}

// Preview posts only to Stripe's ephemeral invoice-preview endpoint.
func (s *Stripe) Preview(ctx context.Context, call apix.Call, args payments.PreviewRequest) (payments.Invoice, error) {
	form := []safehttp.QueryParam{
		{Name: "customer", Value: args.Customer},
		{Name: "subscription", Value: args.Subscription},
		{Name: "subscription_details[items][0][id]", Value: args.Item},
		{Name: "subscription_details[items][0][price]", Value: args.Price},
		{Name: "subscription_details[proration_behavior]", Value: "always_invoice"},
		{Name: "subscription_details[proration_date]", Value: strconv.FormatInt(args.Proration, 10)},
	}
	if args.Coupon != "" {
		form = append(form, safehttp.QueryParam{Name: "discounts[0][coupon]", Value: args.Coupon})
	}
	var result payments.Invoice
	// Stripe's SDK serializes nested form keys with literal brackets.
	encoded := strings.NewReplacer("%5B", "[", "%5D", "]").Replace(safehttp.AppendQueryParams("", form...))
	err := s.request(ctx, call, http.MethodPost, "/v1/invoices/create_preview", encoded, &result)
	return result, err
}

func stripeGet[T any](ctx context.Context, call apix.Call, s *Stripe, collection, id string, query url.Values) (T, error) {
	var result T
	if id == "" || id == "." || id == ".." || strings.Contains(id, "/") {
		return result, errStripe
	}
	path := "/v1/" + collection + "/" + url.PathEscape(id)
	if len(query) > 0 {
		path += "?" + query.Encode()
	}
	err := s.request(ctx, call, http.MethodGet, path, "", &result)
	return result, err
}

func (s *Stripe) request(ctx context.Context, call apix.Call, method, path, form string, dst any) error {
	if err := call.Err(); err != nil {
		return err
	}
	if s.origin == "" || s.key == "" {
		return errStripe
	}
	var body io.Reader
	if form != "" {
		body = strings.NewReader(form)
	}
	req, err := http.NewRequestWithContext(ctx, method, s.origin+path, body)
	if err != nil {
		return errStripe
	}
	req.SetBasicAuth(s.key, "")
	req.Header.Set("Stripe-Version", stripeVersion)
	if form != "" {
		req.Header.Set("Content-Type", "application/x-www-form-urlencoded")
		req.GetBody = nil
	}
	resp, err := s.client.Do(req)
	if err != nil {
		return errStripe
	}
	raw, readErr := io.ReadAll(io.LimitReader(resp.Body, stripeBodyLimit+1))
	closeErr := resp.Body.Close()
	if readErr != nil || closeErr != nil || len(raw) > stripeBodyLimit {
		return errStripe
	}
	if resp.StatusCode < 200 || resp.StatusCode >= 300 {
		err := fmt.Errorf("%w (status %d)", errStripe, resp.StatusCode)
		retry := resp.Header.Get("Stripe-Should-Retry")
		if retry == "true" || (retry != "false" && (resp.StatusCode == http.StatusConflict || resp.StatusCode >= 500)) {
			return errors.Join(err, errRetryStripe)
		}
		return err
	}
	if json.Unmarshal(raw, dst) != nil {
		return errStripe
	}
	return nil
}
