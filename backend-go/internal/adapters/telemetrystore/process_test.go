package telemetrystore_test

import (
	"context"
	"errors"
	"maps"
	"os"
	"slices"
	"strings"
	"testing"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/telemetrystore"
	"github.com/BasedHardware/omi/backend-go/internal/api/telemetry"
	"github.com/BasedHardware/omi/backend-go/internal/api/telemetry/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

// The adapter fills every port of the unit.
var (
	_ telemetry.Batches           = (*telemetrystore.Store)(nil)
	_ telemetry.Aggregates        = (*telemetrystore.Store)(nil)
	_ telemetry.Operations        = (*telemetrystore.Store)(nil)
	_ telemetry.Feedback          = (*telemetrystore.Store)(nil)
	_ telemetry.CSAT              = (*telemetrystore.Store)(nil)
	_ telemetry.Preferences       = (*telemetrystore.Store)(nil)
	_ telemetry.Announcements     = (*telemetrystore.Store)(nil)
	_ telemetry.AnnouncementAdmin = (*telemetrystore.Store)(nil)
	_ telemetry.FleetLimiter      = (*telemetrystore.Limiter)(nil)
	_ telemetry.Metrics           = (*telemetrystore.Metrics)(nil)
	_ telemetry.ProductEvents     = (*telemetrystore.ProductEvents)(nil)
	_ telemetry.Notices           = telemetrystore.NoNotices{}
)

// pythonMaxSeries is max_series() for the registry copied from Python, asserted there by
// backend/tests/unit/test_fleet_telemetry.py:55.
const pythonMaxSeries = 9330

func metricsFor(t *testing.T) (*telemetrystore.Metrics, *prometheus.Registry, rules.FleetRegistry) {
	t.Helper()
	registry, _, err := telemetry.FleetContract()
	if err != nil {
		t.Fatalf("fleet contract: %v", err)
	}
	reg := prometheus.NewRegistry()
	metrics, err := telemetrystore.NewMetrics(reg, registry)
	if err != nil {
		t.Fatalf("new metrics: %v", err)
	}
	return metrics, reg, registry
}

// series returns the value of every exposed series whose family name has the prefix, keyed
// by family name and label values.
func series(t *testing.T, reg *prometheus.Registry, prefix string) map[string]float64 {
	t.Helper()
	families, err := reg.Gather()
	if err != nil {
		t.Fatalf("gather: %v", err)
	}
	out := map[string]float64{}
	for _, family := range families {
		if !strings.HasPrefix(family.GetName(), prefix) {
			continue
		}
		for _, metric := range family.GetMetric() {
			key := family.GetName()
			for _, label := range metric.GetLabel() {
				key += "," + label.GetName() + "=" + label.GetValue()
			}
			out[key] = metric.GetCounter().GetValue()
		}
	}
	return out
}

func edgeCounts(edges []rules.FleetEdge) []int64 {
	out := make([]int64, len(edges))
	for index := range out {
		out[index] = int64(index + 1)
	}
	return out
}

// everySummary is one beacon per label set the validator can admit: every platform and
// channel with every registered counter and histogram, and for the backlog platforms and
// channels every build band, drain cohort and firmware band.
func everySummary(r rules.FleetRegistry, record func(rules.FleetSummary, string)) {
	bands := append([]string{"older", "unknown"}, r.Backlog.Builds...)
	for _, platform := range r.Platforms {
		for _, channel := range r.BuildChannels {
			summary := rules.FleetSummary{Platform: platform, BuildChannel: channel}
			for event, outcomes := range r.Events {
				for _, outcome := range outcomes {
					summary.Counters = append(summary.Counters, rules.FleetCounter{Event: event, Outcome: outcome, Count: 1})
				}
			}
			for name, edges := range r.Histograms {
				summary.Histograms = append(summary.Histograms, rules.FleetHistogram{Name: name, Counts: edgeCounts(edges)})
			}
			if !contains(r.Backlog.Platforms, platform) || !contains(r.Backlog.BuildChannels, channel) {
				record(summary, "unknown")
				continue
			}
			for _, band := range bands {
				for _, cohort := range r.Backlog.DrainCohorts {
					for _, firmware := range r.Backlog.FirmwareBands {
						backlog := &rules.FleetBacklog{Amounts: map[string]float64{}, Ring: &rules.FleetRing{
							DrainCohort: cohort, FwBand: firmware, Observations: map[string]float64{}, Passes: map[string]float64{},
						}}
						for name := range r.Backlog.Amounts {
							backlog.Amounts[name] = 1
						}
						backlog.UploadFiles = map[string]float64{}
						for _, state := range r.Backlog.UploadFiles {
							backlog.UploadFiles[state] = 1
						}
						for name := range r.Backlog.Observations {
							backlog.Ring.Observations[name] = 1
						}
						for _, outcome := range r.Backlog.PassOutcomes {
							backlog.Ring.Passes[outcome] = 1
						}
						summary.Backlog = backlog
						record(summary, band)
					}
				}
			}
		}
	}
}

func contains(items []string, wanted string) bool {
	return slices.Contains(items, wanted)
}

// TestFleetSeriesStayWithinTheRegistryBound records every beacon the validator can admit
// and every refusal reason, then counts what the process exposes: exactly the bound the
// registry gives, which is under Python's max_series. A label a client could vary freely
// would break the equality.
func TestFleetSeriesStayWithinTheRegistryBound(t *testing.T) {
	t.Parallel()
	metrics, reg, registry := metricsFor(t)
	everySummary(registry, metrics.FleetAccepted)
	for _, reason := range rules.FleetReasons() {
		metrics.FleetRejected(reason)
	}
	exposed := series(t, reg, "omi_client_")
	for key := range exposed {
		if strings.HasPrefix(key, "omi_client_telemetry_ingest_events_total") {
			delete(exposed, key)
		}
	}
	if len(exposed) != metrics.SeriesBound() || metrics.SeriesBound() > pythonMaxSeries {
		t.Fatalf("exposed %d fleet series, bound %d, Python's bound %d", len(exposed), metrics.SeriesBound(), pythonMaxSeries)
	}
}

// TestFleetBeaconAddsItsDeltasUnderRegistryLabels checks record_summary's arithmetic: a
// counter adds its count, a histogram adds each bucket delta and its +Inf count as the
// observations, and a snapshot counts once under its build band.
func TestFleetBeaconAddsItsDeltasUnderRegistryLabels(t *testing.T) {
	t.Parallel()
	metrics, reg, registry := metricsFor(t)
	var event, name string
	for event = range registry.Events {
		break
	}
	for name = range registry.Histograms {
		break
	}
	outcome := registry.Events[event][0]
	counts := edgeCounts(registry.Histograms[name])
	summary := rules.FleetSummary{
		Platform: "ios", BuildChannel: "beta",
		Counters:   []rules.FleetCounter{{Event: event, Outcome: outcome, Count: 7}},
		Histograms: []rules.FleetHistogram{{Name: name, Counts: counts}},
		Backlog:    &rules.FleetBacklog{Amounts: map[string]float64{}},
	}
	metrics.FleetAccepted(summary, "older")
	metrics.FleetAccepted(summary, "older")
	got := series(t, reg, "omi_client_")
	last := float64(2 * counts[len(counts)-1])
	for key, want := range map[string]float64{
		"omi_client_events_total,build_channel=beta,event=" + event + ",outcome=" + outcome + ",platform=ios": 14,
		"omi_client_" + name + "_count,build_channel=beta,platform=ios":                                       last,
		"omi_client_" + name + "_bucket,build_channel=beta,le=+Inf,platform=ios":                              last,
		"omi_client_sync_backlog_snapshots_total,build_band=older,build_channel=beta,platform=ios":            2,
	} {
		if value, ok := got[key]; !ok || value != want {
			t.Errorf("%s = %v (present %v), want %v", key, value, ok, want)
		}
	}
}

// TestUploadFilesCountFilesPhonesAndReports: one report adds its file counts, one phone per
// nonzero state and one report; an empty report still counts, and an absent one does not.
func TestUploadFilesCountFilesPhonesAndReports(t *testing.T) {
	t.Parallel()
	metrics, reg, _ := metricsFor(t)
	for _, files := range []map[string]float64{{"stopped_unknown": 7, "daily_retry": 0}, {"stopped_unknown": 2}, {}, nil} {
		metrics.FleetAccepted(rules.FleetSummary{
			Platform: "ios", BuildChannel: "stable",
			Backlog: &rules.FleetBacklog{Amounts: map[string]float64{}, UploadFiles: files},
		}, "older")
	}
	want := map[string]float64{
		"omi_client_upload_files_reports_total,build_channel=stable,platform=ios":                      3,
		"omi_client_upload_files_total,build_channel=stable,platform=ios,state=stopped_unknown":        9,
		"omi_client_upload_files_phones_total,build_channel=stable,platform=ios,state=stopped_unknown": 2,
	}
	if got := series(t, reg, "omi_client_upload_files"); !maps.Equal(got, want) {
		t.Fatalf("got %v, want %v", got, want)
	}
}

// TestHomeRowsCountEachOwnersDailyPeakOnce is observe_home_rows: one user-day per owner
// and day, the sum grows only by what exceeds the owner's peak, and a count outside the
// allowed range or without an owner is ignored.
func TestHomeRowsCountEachOwnersDailyPeakOnce(t *testing.T) {
	t.Parallel()
	metrics, reg, _ := metricsFor(t)
	day := testNow()
	for _, rows := range []int{3, 5, 4} {
		metrics.HomeRows("uid-test-a", rows, day)
	}
	metrics.HomeRows("uid-test-b", 2, day)
	metrics.HomeRows("uid-test-a", 1, day.Add(24*time.Hour))
	metrics.HomeRows("uid-test-a", -1, day)
	metrics.HomeRows("uid-test-a", rules.HomeRowsMax+1, day)
	metrics.HomeRows("", 4, day)
	got := series(t, reg, "omi_home_rows_")
	if got["omi_home_rows_user_day_count_total"] != 3 || got["omi_home_rows_user_day_sum_total"] != 8 {
		t.Fatalf("home rows: %v, want 3 user-days summing to 8", got)
	}
}

// TestProductEventsCountEveryDeliveryOutcome covers the best-effort product event: no
// sender, a failing sender and a working one each count once, the request never fails, and
// the sender receives an operation id that is the same for a retried request.
func TestProductEventsCountEveryDeliveryOutcome(t *testing.T) {
	t.Parallel()
	metrics, reg, _ := metricsFor(t)
	metrics.Ingest(telemetry.IngestResults()[0])
	metrics.ServedEmpty()
	call := func() apix.Call {
		return apixtest.NewCall(t.Context(), t, apixtest.Spec{
			Principal: apix.Principal{Class: apix.AuthFirebaseUser, Tenant: owner}, IdempotencyKey: "key-1",
			Unit: "telemetry", Method: "POST", Pattern: "/v1/feedback",
		})
	}
	var operations []string
	var fail error
	send := func(_ context.Context, operation string, _ telemetry.FeedbackReceipt) error {
		operations = append(operations, operation)
		return fail
	}
	for index, sender := range []telemetrystore.ProductSender{nil, send, send} {
		events, err := telemetrystore.NewProductEvents(sender, metrics)
		if err != nil {
			t.Fatalf("new product events: %v", err)
		}
		if index == 2 {
			fail = errors.New("vendor down")
		}
		events.FeedbackSubmitted(t.Context(), call(), telemetry.FeedbackReceipt{EventID: "e-1", Created: true})
	}
	got := series(t, reg, "omi_telemetry_product_event_total")
	for _, result := range []string{"not_configured", "sent", "failed"} {
		if got["omi_telemetry_product_event_total,result="+result] != 1 {
			t.Errorf("result %s: %v", result, got)
		}
	}
	if len(operations) != 2 || operations[0] == "" || operations[0] != operations[1] {
		t.Errorf("operation ids for one retried request: %q", operations)
	}
	if _, err := telemetrystore.NewProductEvents(send, nil); err == nil {
		t.Error("product events were built without metrics")
	}
	if rule, err := (telemetrystore.NoNotices{}).Rule(t.Context(), call()); err != nil || rule.Admits {
		t.Errorf("the notice rule is on without a flags unit: %+v, %v", rule, err)
	}
}

// TestFleetLimiterAdmitsTwelveBeaconsAnHour runs the reservation script on Redis: twelve
// reservations for one owner are admitted, the thirteenth is refused with the time left in
// the window and does not count, another owner is unaffected, and the counter is the key
// Python reads.
func TestFleetLimiterAdmitsTwelveBeaconsAnHour(t *testing.T) {
	t.Parallel()
	client := redistest.Open(t, os.Getenv)
	limiter := telemetrystore.NewLimiter(client)
	uid := redistest.Unique(t, "uid-test-")
	for attempt := 1; attempt <= 12; attempt++ {
		admission, err := limiter.Reserve(t.Context(), callFor(t, uid))
		if err != nil || !admission.Allowed {
			t.Fatalf("reservation %d: %+v, %v", attempt, admission, err)
		}
	}
	for range 2 {
		admission, err := limiter.Reserve(t.Context(), callFor(t, uid))
		if err != nil || admission.Allowed || admission.RetryAfter < 1 || admission.RetryAfter > 3600 {
			t.Fatalf("reservation over the limit: %+v, %v", admission, err)
		}
	}
	if count, err := client.Do(t.Context(), "GET", "rl:telemetry:fleet:"+uid); err != nil || count.Str != "12" {
		t.Fatalf("counter: %+v, %v, want 12", count, err)
	}
	if other, err := limiter.Reserve(t.Context(), callFor(t, redistest.Unique(t, "uid-test-"))); err != nil || !other.Allowed {
		t.Fatalf("another owner: %+v, %v", other, err)
	}
	if _, err := client.Do(t.Context(), "DEL", "rl:telemetry:fleet:"+uid); err != nil {
		t.Errorf("clean up: %v", err)
	}
}

// TestFleetLimiterReportsRedisDownAsUnavailable is the fail-closed half: with no server, or
// built without a client, the reservation is an unavailable-store error, which the handler
// answers 503. It never admits.
func TestFleetLimiterReportsRedisDownAsUnavailable(t *testing.T) {
	t.Parallel()
	client, err := redisx.New(redisx.Config{Addr: "127.0.0.1:1", DialTimeout: 200 * time.Millisecond, CallTimeout: time.Second})
	if err != nil {
		t.Fatalf("client: %v", err)
	}
	t.Cleanup(func() {
		if err := client.Close(); err != nil {
			t.Error(err)
		}
	})
	for name, limiter := range map[string]*telemetrystore.Limiter{
		"server down": telemetrystore.NewLimiter(client), "no client": telemetrystore.NewLimiter(nil),
	} {
		if admission, err := limiter.Reserve(t.Context(), callFor(t, owner)); !errors.Is(err, telemetry.ErrUnavailable) || admission.Allowed {
			t.Errorf("%s: got %+v, %v, want the unavailable error", name, admission, err)
		}
	}
}
