package telemetrystore

import (
	"errors"
	"strconv"
	"sync"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/api/telemetry"
	"github.com/BasedHardware/omi/backend-go/internal/api/telemetry/rules"
)

// maxPeakKeys is MAX_KEYS in backend/utils/home_rows_metric.py.
const maxPeakKeys = 50_000

// buckets is one client histogram as Python exposes it: a counter per cumulative bucket
// and a counter of observations. The sum is not known and not exposed.
type buckets struct {
	bucket *prometheus.CounterVec
	count  *prometheus.CounterVec
	edges  []rules.FleetEdge
}

type peakKey struct{ owner, day string }

// Metrics holds the unit's process-local series. Every label value comes from the fleet
// registry or a closed set of this unit; nothing a client sends becomes a label unchecked.
type Metrics struct {
	ingest, rejected, events, snapshots, passes, product *prometheus.CounterVec
	fileReports, files, filePhones                       *prometheus.CounterVec
	servedEmpty, homeSum, homeCount                      prometheus.Counter
	histograms, backlog, ring                            map[string]buckets
	bound                                                int

	mu    sync.Mutex
	peaks map[peakKey]int
}

func counter(reg prometheus.Registerer, name, help string, labels ...string) (*prometheus.CounterVec, error) {
	vec := prometheus.NewCounterVec(prometheus.CounterOpts{Name: name, Help: help}, labels)
	return vec, reg.Register(vec)
}

func bucketFamilies(reg prometheus.Registerer, prefix string, edges map[string][]rules.FleetEdge, dimensions ...string) (map[string]buckets, error) {
	out := make(map[string]buckets, len(edges))
	for name, list := range edges {
		bucket, errBucket := counter(reg, "omi_client_"+prefix+name+"_bucket",
			"Client cumulative bucket deltas; exact sum unavailable.", append(append([]string{}, dimensions...), "le")...)
		count, errCount := counter(reg, "omi_client_"+prefix+name+"_count", "Client histogram observation deltas.", dimensions...)
		if err := errors.Join(errBucket, errCount); err != nil {
			return nil, err
		}
		out[name] = buckets{bucket: bucket, count: count, edges: list}
	}
	return out, nil
}

// NewMetrics registers the unit's series. The fleet families are built from the registry,
// so their names and label sets are fixed before the first request.
func NewMetrics(reg prometheus.Registerer, registry rules.FleetRegistry) (*Metrics, error) {
	m := &Metrics{peaks: map[peakKey]int{}, bound: seriesBound(registry)}
	base := []string{"platform", "build_channel"}
	ringDims := []string{"platform", "build_channel", "drain_cohort", "fw_band"}
	var errs [12]error
	m.ingest, errs[0] = counter(reg, "omi_client_telemetry_ingest_events_total",
		"Complementary client-telemetry ingest outcomes. Accepted counters live in Firestore, not here.", "result")
	m.rejected, errs[1] = counter(reg, "omi_client_telemetry_rejected_total", "Rejected fleet beacon requests.", "reason")
	m.events, errs[2] = counter(reg, "omi_client_events_total", "Client aggregated event deltas.",
		"event", "outcome", "platform", "build_channel")
	m.snapshots, errs[3] = counter(reg, "omi_client_sync_backlog_snapshots_total",
		"Accepted client sync backlog snapshots.", "platform", "build_channel", "build_band")
	m.passes, errs[4] = counter(reg, "omi_client_pendant_ring_transfer_pass_total",
		"Ring transfer passes reported by clients.", append(append([]string{}, ringDims...), "outcome")...)
	m.product, errs[5] = counter(reg, "omi_telemetry_product_event_total",
		"Product events after a feedback creation, by delivery result.", "result")
	m.histograms, errs[6] = bucketFamilies(reg, "", registry.Histograms, base...)
	m.backlog, errs[7] = bucketFamilies(reg, "sync_backlog_", registry.Backlog.Amounts, "platform", "build_channel", "build_band")
	m.ring, errs[8] = bucketFamilies(reg, "pendant_ring_", registry.Backlog.Observations, ringDims...)
	m.fileReports, errs[9] = counter(reg, "omi_client_upload_files_reports_total",
		"Phones that reported their refused recording files.", base...)
	m.files, errs[10] = counter(reg, "omi_client_upload_files_total",
		"Recording files reported by phones, by state.", "platform", "build_channel", "state")
	m.filePhones, errs[11] = counter(reg, "omi_client_upload_files_phones_total",
		"Phones that reported at least one recording file in a state.", "platform", "build_channel", "state")
	m.servedEmpty = prometheus.NewCounter(prometheus.CounterOpts{
		Name: "omi_announcements_store_fault_served_empty_total",
		Help: "Announcement lists answered empty because the store could not be read.",
	})
	m.homeSum = prometheus.NewCounter(prometheus.CounterOpts{
		Name: "omi_home_rows_user_day_sum_total",
		Help: "Sum of per-user daily peak visible Home row counts. Never labeled by uid.",
	})
	m.homeCount = prometheus.NewCounter(prometheus.CounterOpts{
		Name: "omi_home_rows_user_day_count_total",
		Help: "User-days that reported a Home row count. Never labeled by uid.",
	})
	err := errors.Join(append(errs[:], reg.Register(m.servedEmpty), reg.Register(m.homeSum), reg.Register(m.homeCount))...)
	return m, err
}

// seriesBound is the most fleet series the registry allows: Python's max_series
// (backend/config/fleet_telemetry.py:53) without the _created series and the server-observed
// upload series, neither of which this unit emits. A backlog snapshot is accepted only from
// the registry's backlog platforms and channels, which the beacon schema enforces.
func seriesBound(r rules.FleetRegistry) int {
	base := len(r.Platforms) * len(r.BuildChannels)
	mobile := len(r.Backlog.Platforms) * len(r.Backlog.BuildChannels)
	pairs := 0
	for _, outcomes := range r.Events {
		pairs += len(outcomes)
	}
	perEdge := func(edges map[string][]rules.FleetEdge) int {
		total := 0
		for _, list := range edges {
			total += len(list) + 1
		}
		return total
	}
	bands := len(r.Backlog.Builds) + 2
	ring := mobile * len(r.Backlog.DrainCohorts) * len(r.Backlog.FirmwareBands)
	return pairs*base + perEdge(r.Histograms)*base + (perEdge(r.Backlog.Amounts)+1)*mobile*bands +
		(perEdge(r.Backlog.Observations)+len(r.Backlog.PassOutcomes))*ring + len(rules.FleetReasons()) +
		(2*len(r.Backlog.UploadFiles)+1)*mobile
}

// SeriesBound is the most fleet series this process can expose.
func (m *Metrics) SeriesBound() int { return m.bound }

// Ingest counts one client-telemetry outcome.
func (m *Metrics) Ingest(result telemetry.IngestResult) {
	m.ingest.WithLabelValues(string(result)).Inc()
}

// FleetRejected counts one refused fleet beacon.
func (m *Metrics) FleetRejected(reason rules.FleetReason) {
	m.rejected.WithLabelValues(string(reason)).Inc()
}

// ServedEmpty counts one announcement list answered empty on a store fault.
func (m *Metrics) ServedEmpty() { m.servedEmpty.Inc() }

func edgeLabel(edge rules.FleetEdge) string {
	if edge.Inf {
		return "+Inf"
	}
	return strconv.FormatFloat(edge.Le, 'g', -1, 64)
}

// add adds one delta per bucket; the last bucket is +Inf, whose count is the observations.
func (b buckets) add(counts []int64, labels ...string) {
	for index, count := range counts {
		if index < len(b.edges) {
			b.bucket.WithLabelValues(append(append([]string{}, labels...), edgeLabel(b.edges[index]))...).Add(float64(count))
		}
	}
	if len(counts) > 0 {
		b.count.WithLabelValues(labels...).Add(float64(counts[len(counts)-1]))
	}
}

// FleetAccepted is record_summary: a validated beacon's deltas, under registry labels only.
func (m *Metrics) FleetAccepted(summary rules.FleetSummary, buildBand string) {
	platform, channel := summary.Platform, summary.BuildChannel
	for _, item := range summary.Counters {
		m.events.WithLabelValues(item.Event, item.Outcome, platform, channel).Add(float64(item.Count))
	}
	for _, item := range summary.Histograms {
		if series, ok := m.histograms[item.Name]; ok {
			series.add(item.Counts, platform, channel)
		}
	}
	if summary.Backlog == nil {
		return
	}
	for name, value := range summary.Backlog.Amounts {
		if series, ok := m.backlog[name]; ok {
			series.add(rules.FleetBucketHits(series.edges, value), platform, channel, buildBand)
		}
	}
	if ring := summary.Backlog.Ring; ring != nil {
		for name, value := range ring.Observations {
			if series, ok := m.ring[name]; ok {
				series.add(rules.FleetBucketHits(series.edges, value), platform, channel, ring.DrainCohort, ring.FwBand)
			}
		}
		for outcome, count := range ring.Passes {
			m.passes.WithLabelValues(platform, channel, ring.DrainCohort, ring.FwBand, outcome).Add(count)
		}
	}
	m.uploadFiles(summary.Backlog.UploadFiles, platform, channel)
	m.snapshots.WithLabelValues(platform, channel, buildBand).Inc()
}

// uploadFiles counts one phone's refused recording files; nil means the phone did not report.
func (m *Metrics) uploadFiles(files map[string]float64, platform, channel string) {
	if files == nil {
		return
	}
	m.fileReports.WithLabelValues(platform, channel).Inc()
	for state, count := range files {
		if count > 0 {
			m.files.WithLabelValues(platform, channel, state).Add(count)
			m.filePhones.WithLabelValues(platform, channel, state).Inc()
		}
	}
}

// HomeRows is observe_home_rows: the owner's peak for the UTC day of now, pod-local and at
// most once per report. When the table is full the oldest day's entries are dropped.
func (m *Metrics) HomeRows(owner string, rowCount int, now time.Time) {
	if owner == "" || rowCount < 0 || rowCount > rules.HomeRowsMax {
		return
	}
	key := peakKey{owner: owner, day: rules.DayOf(now)}
	m.mu.Lock()
	previous, had := m.peaks[key]
	if !had && len(m.peaks) >= maxPeakKeys {
		m.evictOldestDay(key.day)
	}
	newDay, delta := rules.HomeRowsPeak(previous, had, rowCount)
	if newDay || delta > 0 {
		m.peaks[key] = rowCount
	}
	m.mu.Unlock()
	if newDay {
		m.homeCount.Inc()
	}
	if delta > 0 {
		m.homeSum.Add(float64(delta))
	}
}

func (m *Metrics) evictOldestDay(today string) {
	oldest := today
	for key := range m.peaks {
		if key.day < oldest {
			oldest = key.day
		}
	}
	for key := range m.peaks {
		if key.day <= oldest {
			delete(m.peaks, key)
		}
	}
}
