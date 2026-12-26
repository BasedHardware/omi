package userdatawritestore

import (
	"errors"
	"maps"
	"strconv"
	"strings"
	"sync"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/api/telemetry/rules"
)

type ownerDay struct {
	uid, day string
}

// ImportMetrics counts submitted evidence after the run commits. Only
// the bounded client and build labels leave the process.
type ImportMetrics struct {
	events, crossings *prometheus.CounterVec
	mu                sync.Mutex
	builds            map[string]bool
	counts            map[ownerDay]int
}

func dailyThresholds() [7]int { return [7]int{5, 10, 20, 50, 100, 200, 500} }

// NewImportMetrics registers the two product counters emitted by batch imports.
func NewImportMetrics(reg prometheus.Registerer) (*ImportMetrics, error) {
	m := &ImportMetrics{
		events:    prometheus.NewCounterVec(prometheus.CounterOpts{Name: "omi_product_event_total", Help: "Product events by bounded event, client kind, and app build. Counters are per-pod; alert queries must sum() across job=backend-listen-metrics. Never labeled by uid or raw version strings."}, []string{"event", "client_kind", "app_build", "outcome", "source", "op"}),
		crossings: prometheus.NewCounterVec(prometheus.CounterOpts{Name: "omi_product_event_user_daily_over_total", Help: "Pod-local daily product event threshold crossings."}, []string{"event", "threshold"}),
		counts:    map[ownerDay]int{}, builds: map[string]bool{},
	}
	for _, counter := range []**prometheus.CounterVec{&m.events, &m.crossings} {
		if err := reg.Register(*counter); err != nil {
			duplicate, ok := errors.AsType[prometheus.AlreadyRegisteredError](err)
			if !ok {
				return nil, err
			}
			existing, ok := duplicate.ExistingCollector.(*prometheus.CounterVec)
			if !ok {
				return nil, err
			}
			*counter = existing
		}
	}
	for _, n := range dailyThresholds() {
		m.crossings.WithLabelValues("memory_created", strconv.Itoa(n))
	}
	return m, nil
}

func (m *ImportMetrics) record(uid string, now time.Time, c command) {
	count := len(c.Items)
	if m == nil || count == 0 {
		return
	}
	build := rules.AppBuild(c.Build, c.Version)
	m.mu.Lock()
	defer m.mu.Unlock()
	if build != "unknown" && !m.builds[build] {
		if len(m.builds) < 128 {
			m.builds[build] = true
		} else {
			build = "unknown"
		}
	}
	m.events.WithLabelValues("memory_created", importKind(c.Platform, c.Agent), build, "none", "import", "none").Add(float64(count))
	key := ownerDay{uid, now.UTC().Format(time.DateOnly)}
	previous := m.counts[key]
	if previous == 0 && len(m.counts) >= 20000 {
		oldest := key.day
		for k := range m.counts {
			oldest = min(oldest, k.day)
		}
		maps.DeleteFunc(m.counts, func(k ownerDay, _ int) bool { return k.day <= oldest })
	}
	m.counts[key] += count
	for _, n := range dailyThresholds() {
		if previous < n && m.counts[key] >= n {
			m.crossings.WithLabelValues("memory_created", strconv.Itoa(n)).Inc()
		}
	}
}

func importKind(platform, agent string) string {
	p := strings.ToLower(strings.TrimSpace(platform))
	switch p {
	case "android", "ios":
		return "mobile_" + p
	case "macos", "windows", "linux":
		return "desktop_" + p
	case "desktop":
		return "desktop_unknown_os"
	case "mobile":
		return "dart_mobile_unknown_os"
	case "web":
		return "web"
	case "":
		ua := []rune(strings.ToLower(strings.TrimSpace(agent)))
		s := string(ua[:min(256, len(ua))])
		switch {
		case strings.Contains(s, "openai/js"):
			return "pi_mono_unknown_os"
		case strings.Contains(s, "cfnetwork/") || strings.Contains(s, "darwin/"):
			return "desktop_macos"
		case strings.Contains(s, "electron/") && strings.Contains(s, "windows"):
			return "desktop_windows"
		case strings.HasPrefix(s, "dart/") || strings.Contains(s, "dart:io"):
			return "dart_mobile_unknown_os"
		}
	}
	return "unknown"
}
