package main

import (
	"context"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"fmt"
	"math"
	"sync"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// no_owned_words means ASR produced word candidates before the GPU filtered
// them to the capture window. It does not prove they belong to that window.
func gpuSawWords(ev rules.ComputeEvidence) bool {
	if ev.WorkerFailure == nil || !rules.ValidFailureEvidence(ev) {
		return false
	}
	var failure struct {
		Reason string `json:"reason"`
	}
	return json.Unmarshal(ev.WorkerFailure, &failure) == nil && failure.Reason == "no_owned_words"
}

// These indexes match the three disjoint groups in readWordLoss.
const (
	lossBoth    = 1
	lossSingle  = 2
	lossUnknown = 3
)

// Count final no_words outcomes, including the empty GPU fallback which
// settles complete. A refusal rules out a paid first recognition. A lost
// lease or a transport error cannot establish what the first vendor saw.
func wordLossClass(c session.Chunk) (int, bool) {
	var m session.Metadata
	if string(c.Metadata) == "null" || json.Unmarshal(c.Metadata, &m) != nil || (c.Route != session.Modulate && c.Route != session.Soniox) {
		return lossUnknown, false
	}
	gpu := m.GPUHandover != nil
	words := gpu && m.GPUWordsSeen
	switch {
	case m.VendorResend == "no_words":
		return lossBoth, words
	case m.VendorResend == "refused":
		return lossSingle, words
	case m.VendorResend != "":
		return lossUnknown, words
	case gpu && c.Route == session.Soniox:
		// HandoverSoniox follows an empty Modulate reply without a resend marker.
		return lossBoth, words
	default:
		return lossSingle, words
	}
}

// Both replicas use the Redis clock. Keep a bounded set for one hour, with
// no raw keys. NX makes a duplicate observation leave the original age intact.
const addWordLoss = `
local now = tonumber(redis.call('TIME')[1])
redis.call('ZREMRANGEBYSCORE', KEYS[1], '-inf', now-3600)
if redis.call('ZCARD', KEYS[1]) >= 4096 then return -1 end
redis.call('ZADD', KEYS[1], 'NX', now, ARGV[1])
return redis.call('EXPIRE', KEYS[1], 3600)`

// Only numbers leave Redis. The last group overlaps the three vendor
// classes. Use the same snapshot for distinct recordings and piece counts.
const readWordLoss = `
local now = tonumber(redis.call('TIME')[1])
local counts = {0,0,0, 0,0,0, 0,0,0, 0,0,0}
local seen = {{},{},{},{}}
local function add(group, ms, recording)
    local i = (group-1)*3+1
    counts[i] = counts[i]+1
    counts[i+1] = counts[i+1]+ms
    if not seen[group][recording] then
        seen[group][recording] = true
        counts[i+2] = counts[i+2]+1
    end
end
for _, member in ipairs(redis.call('ZRANGEBYSCORE', KEYS[1], '('..(now-3600), now, 'LIMIT', 0, 4096)) do
    local class, words, ms, recording = string.match(member, '^([123]) ([01]) (%d+) (%x+) %x+$')
    add(tonumber(class), tonumber(ms), recording)
    if words == '1' then add(4, tonumber(ms), recording) end
end
return counts`

type wordLossWindow struct {
	client  *redisx.Client
	key     string
	secret  []byte
	lead    *leader
	dropped prometheus.Counter
	desc    [13]*prometheus.Desc

	mu       sync.Mutex
	last     [13]float64
	observed time.Time
}

const wordLossMetricPrefix = "omi_go_batch_no_words_"

func newWordLossWindow(client *redisx.Client, stage string, secret []byte, reg *prometheus.Registry, lead *leader) *wordLossWindow {
	w := &wordLossWindow{client: client, key: "omi:" + stage + ":no-words:v1", secret: secret, lead: lead,
		dropped: prometheus.NewCounter(prometheus.CounterOpts{Name: wordLossMetricPrefix + "unconfirmed_total", Help: "Terminal observations not confirmed by Redis, including capacity errors."})}
	for i, group := range []string{"both", "single", "unknown", "gpu_words"} {
		for j, unit := range []string{"pieces", "source_seconds", "recordings"} {
			w.desc[3*i+j] = prometheus.NewDesc(wordLossMetricPrefix+group+"_"+unit+"_last_hour", "Terminal no-words "+unit+" in the last hour for "+group+". GPU words overlap vendor classes.", nil, nil)
		}
	}
	w.desc[12] = prometheus.NewDesc(wordLossMetricPrefix+"urgent_last_hour", "One when the last hour meets a no-words escalation threshold.", nil, nil)
	reg.MustRegister(w, w.dropped)
	return w
}

func (w *wordLossWindow) record(ctx context.Context, c session.Chunk) {
	if c.UID == "" || c.SessionID == "" || c.Key == "" {
		w.dropped.Inc()
		return
	}
	tag := func(domain, value string) []byte {
		mac := hmac.New(sha256.New, w.secret)
		mac.Write(fmt.Appendf(nil, "no-words-window:%s:%d:%s:%s", domain, len(c.UID), c.UID, value))
		return mac.Sum(nil)[:16]
	}
	class, words := wordLossClass(c)
	flag := 0
	if words {
		flag = 1
	}
	ms := int64(math.Round((c.CaptureEnd - c.CaptureStart) * 1000))
	member := fmt.Sprintf("%d %d %d %x %x", class, flag, ms, tag("recording", c.SessionID), tag("piece", string(c.Key)))
	pass, cancel := context.WithTimeout(ctx, 100*time.Millisecond)
	defer cancel()
	reply, err := w.client.Do(pass, "EVAL", addWordLoss, "1", w.key, member)
	if err != nil || reply.Int != 1 {
		w.dropped.Inc()
	}
}

func (w *wordLossWindow) refresh(ctx context.Context, now time.Time) error {
	pass, cancel := context.WithTimeout(ctx, time.Second)
	defer cancel()
	reply, err := w.client.Do(pass, "EVAL", readWordLoss, "1", w.key)
	w.mu.Lock()
	defer w.mu.Unlock()
	if err != nil || len(reply.Items) != 12 {
		w.observed = time.Time{}
		return errors.New("no-words window unavailable")
	}
	for i, item := range reply.Items {
		w.last[i] = float64(item.Int)
		if i%3 == 1 {
			w.last[i] /= 1000
		}
	}
	w.last[12] = 0
	both, recordings, single, gpuWords := w.last[0], w.last[2], w.last[3], w.last[9]
	if both >= 9 && recordings >= 2 || single > 0 || gpuWords > 0 {
		w.last[12] = 1
	}
	w.observed = now
	return nil
}

func (w *wordLossWindow) Describe(ch chan<- *prometheus.Desc) {
	for _, d := range w.desc {
		ch <- d
	}
}

func (w *wordLossWindow) Collect(ch chan<- prometheus.Metric) {
	w.mu.Lock()
	last, observed := w.last, w.observed
	w.mu.Unlock()
	if !w.lead.Leading() || observed.IsZero() || time.Since(observed) > ageFresh {
		return
	}
	for i, value := range last {
		ch <- prometheus.MustNewConstMetric(w.desc[i], prometheus.GaugeValue, value)
	}
}
