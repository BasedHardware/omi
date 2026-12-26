package voiceproxystore

import (
	"context"
	"errors"
	"math"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/voiceproxy"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/httpx"
)

const (
	modelTTL    = 24 * time.Hour
	gemini      = "geminiFlashLive"
	gpt         = "gptRealtime2"
	noKey       = "no ARTIFICIALANALYSIS_API_KEY; default to Gemini"
	fetchFailed = "model scoring fetch failed; default to Gemini"
	// ArtificialAnalysisOrigin is the fixed upstream for the serving binary.
	ArtificialAnalysisOrigin = "https://artificialanalysis.ai"
	// ArtificialAnalysisTimeout is the vendor call timeout.
	ArtificialAnalysisTimeout = 20 * time.Second
)

// HTTPClient is the JSON-over-HTTP transport used by the vendor adapter.
type HTTPClient interface {
	Do(context.Context, httpx.Request) *httpx.Fault
}

type modelKey struct{ value string }

// ArtificialAnalysis makes the one catalogue request allowed by the daily model cache.
type ArtificialAnalysis struct {
	client HTTPClient
	key    modelKey
}

// String redacts the adapter's credential.
func (*ArtificialAnalysis) String() string { return "ArtificialAnalysis([redacted])" }

// GoString redacts the adapter's credential in Go-syntax formatting too.
func (a *ArtificialAnalysis) GoString() string { return a.String() }

// NewArtificialAnalysis requires Approval A, an injected key, and a client bound
// to ArtificialAnalysisOrigin (or the loopback provider stub in parity).
func NewArtificialAnalysis(approved bool, key string, client HTTPClient) (*ArtificialAnalysis, error) {
	if !approved || key == "" || client == nil {
		return nil, errors.New("voiceproxystore: model upstream requires Approval A, its key, and a transport")
	}
	return &ArtificialAnalysis{client: client, key: modelKey{value: key}}, nil
}

func (a *ArtificialAnalysis) pick(ctx context.Context) (string, voiceproxy.PickDetail, error) {
	var response any
	if fault := a.client.Do(ctx, httpx.Request{
		Method: "GET", Path: "/api/v2/data/llms/models",
		Header: map[string]string{"x-api-key": a.key.value}, Out: &response,
	}); fault != nil {
		return "", voiceproxy.PickDetail{}, errors.New("voiceproxystore: model scoring fetch failed")
	}
	return scoreModels(response)
}

// ModelPick shares the success or fallback across requests in a process.
type ModelPick struct {
	clock   clock.Clock
	source  *ArtificialAnalysis
	lock    chan struct{}
	last    voiceproxy.Pick
	updated time.Time
	retryAt time.Time
}

// NewModelPick takes an approved upstream, or nil to exercise Python's no-key path
// in parity and tests.
func NewModelPick(c clock.Clock, source *ArtificialAnalysis) (*ModelPick, error) {
	if c == nil {
		return nil, errors.New("voiceproxystore: model picker requires a clock")
	}
	return &ModelPick{clock: c, source: source, lock: make(chan struct{}, 1)}, nil
}

// Current returns the daily pick. A cold failure caches Gemini; a warm failure
// keeps the previous pick and its timestamp. A failed refresh of a stale pick backs off for one minute.
func (m *ModelPick) Current(ctx context.Context, call apix.Call) (voiceproxy.Pick, error) {
	select {
	case <-ctx.Done():
		return voiceproxy.Pick{}, ctx.Err()
	case m.lock <- struct{}{}:
	}
	defer func() { <-m.lock }()
	if err := ctx.Err(); err != nil {
		return voiceproxy.Pick{}, err
	}
	if err := call.Err(); err != nil {
		return voiceproxy.Pick{}, err
	}
	now := m.clock.Now()
	updatedAt := float64(now.Unix()) + float64(now.Nanosecond())/float64(time.Second)
	// Python uses the start of the attempt and a strict > TTL comparison.
	if m.last.Provider != "" && (now.Sub(m.updated) <= modelTTL || now.Before(m.retryAt)) {
		return m.last, nil
	}
	if m.source == nil {
		m.updated = now
		m.last = defaultPick(updatedAt, noKey)
		return m.last, nil
	}
	provider, detail, err := m.source.pick(ctx)
	if ctx.Err() != nil {
		return voiceproxy.Pick{}, ctx.Err()
	}
	if err == nil {
		m.updated = now
		m.retryAt = time.Time{}
		m.last = voiceproxy.Pick{Provider: provider, UpdatedAt: updatedAt, Detail: detail}
	} else {
		m.retryAt = m.clock.Now().Add(time.Minute)
		if m.last.Provider == "" {
			m.updated = now
			m.last = defaultPick(updatedAt, fetchFailed)
		}
	}
	return m.last, nil
}

func defaultPick(updatedAt float64, reason string) voiceproxy.Pick {
	return voiceproxy.Pick{Provider: gemini, UpdatedAt: updatedAt, Detail: voiceproxy.PickDetail{Reason: reason}}
}

func scoreModels(payload any) (string, voiceproxy.PickDetail, error) {
	body, ok := payload.(map[string]any)
	if !ok {
		body = nil
	}
	rows, ok := body["data"].([]any)
	if data, exists := body["data"]; exists && !ok {
		switch data.(type) {
		case string, map[string]any:
			// Python iterates these, but none of their elements are model rows.
		default:
			return "", voiceproxy.PickDetail{}, errors.New("voiceproxystore: model catalogue is not iterable")
		}
	}
	scores := voiceproxy.PickScores{
		Gemini: bestScore(rows, "gemini-3-5-flash"),
		GPT:    bestScore(rows, "gpt-5"),
	}
	detail := voiceproxy.PickDetail{Scores: &scores}
	if scores.Gemini == nil && scores.GPT == nil {
		detail.Reason = "no matching AA models"
	}
	if scores.GPT != nil && (scores.Gemini == nil || *scores.GPT > *scores.Gemini) {
		return gpt, detail, nil
	}
	return gemini, detail, nil
}

func bestScore(rows []any, substring string) *float64 {
	best := -1.0
	for _, row := range rows {
		model, ok := row.(map[string]any)
		if !ok {
			continue
		}
		slug, ok := modelSlug(model).(string)
		if !ok || !strings.Contains(strings.ToLower(slug), substring) {
			continue
		}
		evals, ok := model["evaluations"].(map[string]any)
		if !ok {
			continue
		}
		quality, qualityOK := modelNumber(evals["artificial_analysis_intelligence_index"])
		speed, speedOK := modelNumber(model["median_output_tokens_per_second"])
		if qualityOK && speedOK {
			score := 0.65*(min(max(quality, 0), 100)/100) + 0.35*(min(max(speed, 0), 250)/250)
			best = max(best, score)
		}
	}
	if best < 0 {
		return nil
	}
	rounded, err := strconv.ParseFloat(strconv.FormatFloat(best, 'f', 4, 64), 64)
	if err != nil {
		return nil
	}
	return &rounded
}

func modelSlug(model map[string]any) any {
	for _, key := range []string{"slug", "id", "name"} {
		v := model[key]
		switch x := v.(type) {
		case []any:
			if len(x) == 0 {
				continue
			}
		case map[string]any:
			if len(x) == 0 {
				continue
			}
		}
		if v != nil && v != "" && v != false && v != float64(0) {
			return v
		}
	}
	return ""
}

func modelNumber(value any) (float64, bool) {
	switch v := value.(type) {
	case float64:
		return v, !math.IsNaN(v)
	case string:
		v = strings.TrimSpace(v)
		if strings.ContainsAny(v, "xX") {
			return 0, false
		}
		number, err := strconv.ParseFloat(v, 64)
		return number, err == nil && !math.IsNaN(number)
	case bool:
		if v {
			return 1, true
		}
		return 0, true
	default:
		return 0, false
	}
}
