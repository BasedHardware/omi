package chatsessionstore

import (
	"errors"
	"slices"
	"strconv"
	"strings"
	"sync"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/api/chatsessions"
	"github.com/BasedHardware/omi/backend-go/internal/api/telemetry/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func thresholds() []int { return []int{5, 10, 20, 50, 100, 200, 500} }

type chatMetrics struct {
	events *prometheus.CounterVec
	builds map[string]bool
	daily  *prometheus.CounterVec
	mu     sync.Mutex
	day    string
	tally  map[string]int
}

// RegisterChatMetrics tracks the two product counters emitted by save_message.
func (s *Store) RegisterChatMetrics(reg prometheus.Registerer) error {
	m := &chatMetrics{
		builds: map[string]bool{},
		events: prometheus.NewCounterVec(prometheus.CounterOpts{Name: "omi_product_event_total", Help: "Product events by bounded event, client kind and app build."}, []string{"event", "client_kind", "app_build", "outcome", "source", "op"}),
		daily:  prometheus.NewCounterVec(prometheus.CounterOpts{Name: "omi_product_event_user_daily_over_total", Help: "Pod-local daily product event threshold crossings."}, []string{"event", "threshold"}),
	}
	if err := reg.Register(m.events); err != nil {
		return err
	}
	if err := reg.Register(m.daily); err != nil {
		return err
	}
	for _, n := range thresholds() {
		m.daily.WithLabelValues("chat_message_sent", strconv.Itoa(n))
	}
	s.metrics = m
	return nil
}

func (m *chatMetrics) record(r chatsessions.SaveRequest, owner string, now time.Time, err error) {
	if m == nil {
		return
	}
	outcome := "ok"
	if err != nil {
		if apiErr, ok := errors.AsType[*apix.Error](err); !ok || apiErr.Status != 409 {
			return
		}
		outcome = "error"
	}
	build := rules.AppBuild(r.Build, r.Version)
	day := now.Format(time.DateOnly)

	m.mu.Lock()
	defer m.mu.Unlock()
	if build != "unknown" && !m.builds[build] {
		if len(m.builds) >= 128 {
			build = "unknown"
		} else {
			m.builds[build] = true
		}
	}
	m.events.WithLabelValues("chat_message_sent", clientKind(r.Platform, r.Agent), build, outcome, "none", "none").Inc()
	if m.day != day || len(m.tally) >= 20000 && m.tally[owner] == 0 {
		m.day = day
		m.tally = map[string]int{}
	}
	m.tally[owner]++
	if n := m.tally[owner]; slices.Contains(thresholds(), n) {
		m.daily.WithLabelValues("chat_message_sent", strconv.Itoa(n)).Inc()
	}
}

func clientKind(platform, agent string) string {
	if platform = strings.ToLower(strings.TrimSpace(platform)); platform != "" {
		kind := map[string]string{
			"android": "mobile_android", "ios": "mobile_ios", "macos": "desktop_macos",
			"windows": "desktop_windows", "linux": "desktop_linux", "desktop": "desktop_unknown_os",
			"mobile": "dart_mobile_unknown_os", "web": "web",
		}[platform]
		if kind != "" {
			return kind
		}
		return "unknown"
	}
	normalized := []rune(strings.ToLower(strings.TrimSpace(agent)))
	ua := string(normalized[:min(len(normalized), 256)])
	switch {
	case strings.Contains(ua, "openai/js"):
		return "pi_mono_unknown_os"
	case strings.Contains(ua, "cfnetwork/") || strings.Contains(ua, "darwin/"):
		return "desktop_macos"
	case strings.Contains(ua, "electron/") && strings.Contains(ua, "windows"):
		return "desktop_windows"
	case strings.HasPrefix(ua, "dart/") || strings.Contains(ua, "dart:io"):
		return "dart_mobile_unknown_os"
	default:
		return "unknown"
	}
}
