package batchfollow

import (
	"net/url"
	"strings"
	"time"
)

const outboxCollection = "sync_reprocess_outbox"

// Dispatch is the Python outbox's durable queue and OIDC routing binding.
type Dispatch struct {
	Queue     string
	Handler   string
	Audience  string
	InvokerSA string
}

func (d Dispatch) valid() bool {
	for _, v := range []string{d.Queue, d.Handler, d.Audience, d.InvokerSA} {
		if v == "" || strings.TrimSpace(v) != v {
			return false
		}
	}
	u, err := url.Parse(d.Handler)
	return err == nil && u.Scheme == "https" && u.Host != "" && u.RawQuery == "" && u.Fragment == "" &&
		(strings.HasSuffix(u.Path, "/v2/sync-jobs/run") || strings.HasSuffix(u.Path, "/v2/enrichment/run")) && d.Audience == d.Handler
}

func (d Dispatch) fields() document {
	return document{"queue": d.Queue, "handler": d.Handler, "audience": d.Audience, "invoker_sa": d.InvokerSA}
}

func dispatchOf(row document) Dispatch {
	d := field[document](row, "dispatch")
	return Dispatch{field[string](d, "queue"), field[string](d, "handler"), field[string](d, "audience"), field[string](d, "invoker_sa")}
}

// EnrichmentPolicy is the dispatch and summary policy frozen by the runtime.
// An unbound default queue leaves a pullable Python obligation.
type EnrichmentPolicy struct {
	Default              Dispatch
	Backfill             Dispatch
	BackfillRouting      bool
	Settle               time.Duration
	FirstSummary         document
	FirstSummaryDeadline time.Duration
	DemandProcessing     bool
}

// EnrichmentTask is the Python consumer's named wake, with no paid work in Go.
type EnrichmentTask struct {
	Dispatch Dispatch
	Name     string
	RowID    string
	Token    string
	DueAt    time.Time
}
