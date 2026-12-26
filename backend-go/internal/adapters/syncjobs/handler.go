// Package syncjobs dispatches authenticated deliveries from the shared sync queue.
package syncjobs

import (
	"context"
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"strconv"
	"strings"
	"unicode/utf8"
)

// Path is the internal Cloud Tasks POST target.
const Path = "/v2/sync-jobs/run"

// Wake carries only the identity of a durable outbox entry.
type Wake struct{ Key, Token string }

// Labels identifies one transcript version for a labels-only rerun.
type Labels struct {
	UID, Conversation, Membership string
	QueuedAt                      int64 // zero when omitted
}

// Enrichment is the disposition of an outbox wake. A retry retains Cloud Tasks custody.
type Enrichment struct {
	Status, Reason string
	Retry          bool
}

// Consumers own leases, deletion checks and durable settlement. A nil port
// has no authority to consume work. Only a settled delivery may return success.
type Consumers struct {
	FinalPass func(context.Context, Wake) (string, error)
	Rerun     func(context.Context, Labels) (string, error)
	Reprocess func(context.Context, Wake) (Enrichment, error)
}

// Config sets the shared ledger fence and per-process limits.
type Config struct {
	Standby                  bool
	MaxAttempts, Concurrency int
}

type handler struct {
	cfg       Config
	ports     Consumers
	authorize func(context.Context, string) bool
	slots     chan struct{}
}

// New builds an authenticated handler without registering a route.
func New(cfg Config, authorize func(context.Context, string) bool, ports Consumers) (http.Handler, error) {
	if authorize == nil || cfg.MaxAttempts < 1 || cfg.Concurrency < 1 {
		return nil, errors.New("invalid sync job configuration")
	}
	return &handler{cfg: cfg, authorize: authorize, ports: ports, slots: make(chan struct{}, cfg.Concurrency)}, nil
}

type response struct {
	Status  string `json:"status,omitempty"`
	Outcome string `json:"outcome,omitempty"`
	Reason  string `json:"reason,omitempty"`
}

func status(code int, value string) (int, response) { return code, response{Status: value} }

func (h *handler) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	if len(r.Header.Values("Authorization")) != 1 || !h.authorize(r.Context(), r.Header.Get("Authorization")) {
		w.WriteHeader(http.StatusForbidden)
		return
	}
	body, err := io.ReadAll(http.MaxBytesReader(w, r.Body, 1<<20))
	code, result := status(409, "locked")
	if err == nil && r.Context().Err() == nil {
		retries, parseErr := strconv.Atoi(strings.TrimSpace(r.Header.Get("X-CloudTasks-TaskRetryCount")))
		if parseErr != nil {
			retries = 0
		}
		code, result = h.dispatch(r.Context(), body, retries)
	}
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(code)
	if err := json.NewEncoder(w).Encode(result); err != nil {
		return
	}
}

type payload map[string]json.RawMessage

func (p payload) text(name string) string {
	var s string
	if json.Unmarshal(p[name], &s) != nil {
		return ""
	}
	return s
}

func (h *handler) dispatch(ctx context.Context, body []byte, retries int) (int, response) {
	var p payload
	if json.Unmarshal(body, &p) != nil {
		p = nil
	}
	kind := p.text("kind")
	switch kind {
	case "batch_final_pass", "speaker_label_rerun", "sync_reprocess":
		if h.cfg.Standby {
			return status(503, "cutover_standby")
		}
	default:
		// Python retired legacy transcription, including non-object deliveries.
		return 200, response{Status: "dropped", Reason: "legacy_retired"}
	}
	if kind == "speaker_label_rerun" {
		return h.labels(ctx, p, retries)
	}
	wake := Wake{Key: p.text("key"), Token: p.text("task_token")}
	if kind == "sync_reprocess" {
		return h.reprocess(ctx, p, wake)
	}
	if len(p) != 3 || !lowerHex(wake.Key, 64) || !lowerHex(wake.Token, 32) {
		return status(400, "invalid_speaker_task")
	}
	if h.ports.FinalPass == nil {
		return status(409, "locked")
	}
	outcome, err := h.ports.FinalPass(ctx, wake)
	return settled(ctx, outcome, err)
}

func lowerHex(s string, n int) bool {
	return len(s) == n && strings.Trim(s, "0123456789abcdef") == ""
}

func (h *handler) labels(ctx context.Context, p payload, retries int) (int, response) {
	task := Labels{UID: p.text("uid"), Conversation: p.text("conversation_id"), Membership: p.text("membership")}
	valid := func(s string) bool { return s != "" && utf8.RuneCountInString(s) <= 128 }
	if !valid(task.UID) || !valid(task.Conversation) || !lowerHex(task.Membership, 64) {
		return status(400, "invalid_speaker_task")
	}
	if raw := p["queued_at"]; raw != nil && string(raw) != "null" && (json.Unmarshal(raw, &task.QueuedAt) != nil || task.QueuedAt <= 0) {
		return status(400, "invalid_speaker_task")
	}
	if h.ports.Rerun == nil {
		return status(409, "locked")
	}
	select {
	case h.slots <- struct{}{}:
		defer func() { <-h.slots }()
	default:
		if retries >= h.cfg.MaxAttempts-1 {
			return status(200, "dropped_busy")
		}
		return status(409, "retry")
	}
	outcome, err := h.ports.Rerun(ctx, task)
	return settled(ctx, outcome, err)
}

func settled(ctx context.Context, outcome string, err error) (int, response) {
	if err != nil {
		return status(500, "retry")
	}
	if outcome == "" || outcome == "retry" || ctx.Err() != nil {
		return status(409, "locked")
	}
	return 200, response{Outcome: outcome}
}

func (h *handler) reprocess(ctx context.Context, p payload, wake Wake) (int, response) {
	if len(p) != 3 || wake.Key == "" || wake.Token == "" {
		return status(400, "invalid_enrichment_task")
	}
	if h.ports.Reprocess == nil {
		return status(409, "locked")
	}
	result, err := h.ports.Reprocess(ctx, wake)
	if err != nil {
		return status(500, "retry")
	}
	if result.Retry {
		return 409, response{Status: "retry", Reason: result.Reason}
	}
	if result.Status == "" || result.Status == "retry" || ctx.Err() != nil {
		return status(409, "locked")
	}
	return 200, response{Status: result.Status, Reason: result.Reason}
}
