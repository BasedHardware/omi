package playbackworker

import (
	"context"
	"strconv"
	"time"

	"github.com/prometheus/client_golang/prometheus"
	gcs "google.golang.org/api/storage/v1"
)

// One LIST only pays for itself when it replaces more metadata GETs than this.
// Python's utils/other/raw_live_source.py uses the same bound.
const listJoinMinReceipts = 12

// A stalled LIST gives up here and leaves the rest of the job's time to the per-object reads.
const listBudget = 5 * time.Second

// Lookups counts how regional custody metadata was found.
type Lookups struct{ total *prometheus.CounterVec }

// NewLookups registers the regional lookup counter.
func NewLookups(reg prometheus.Registerer) (*Lookups, error) {
	total := prometheus.NewCounterVec(prometheus.CounterOpts{
		Name: "omi_audio_merge_regional_lookup_total",
		Help: "Regional custody lookups by object kind and result: list (one listing), matched (GET skipped), unmatched or stale (GET kept), failed (listing discarded).",
	}, []string{"object", "result"})
	return &Lookups{total}, reg.Register(total)
}

// listing holds current object metadata for paths that published receipts
// already name. It is no proof that a pack is published, and a path it cannot
// answer for exactly is not missing: the caller reads that object itself.
type listing struct {
	kind    string
	budget  time.Duration
	lookups *Lookups
	list    func(context.Context) ([]*gcs.Object, error)
	rows    map[string]*gcs.Object
}

func (l *listing) count(result string) {
	if l.lookups != nil {
		l.lookups.total.WithLabelValues(l.kind, result).Inc()
	}
}

func (l *listing) match(ctx context.Context, path, generation, sha string) *gcs.Object {
	if l == nil {
		return nil
	}
	if l.rows == nil {
		l.load(ctx)
	}
	o := l.rows[path]
	if o == nil || strconv.FormatInt(o.Generation, 10) != generation || o.Metageneration <= 0 || sha == "" || o.Metadata["sha256"] != sha {
		l.count("unmatched")
		return nil
	}
	l.count("matched")
	return o
}

func (l *listing) load(ctx context.Context) {
	l.rows = map[string]*gcs.Object{}
	l.count("list")
	short, cancel := context.WithTimeout(ctx, l.budget)
	defer cancel()
	rows, err := l.list(short)
	if err != nil {
		// The receipts are still the whole inventory. Read each object instead.
		l.count("failed")
		return
	}
	for _, o := range rows {
		l.rows[o.Name] = o
	}
}

func (s Chunks) regionalListing(kind, prefix string) *listing {
	s.streaming = false // Keep list's row and page bounds: an oversized listing is discarded, never used.
	return &listing{kind: kind, budget: listBudget, lookups: s.Lookups, list: func(ctx context.Context) ([]*gcs.Object, error) {
		return s.list(ctx, s.Regional, prefix)
	}}
}

// regionalPacks appends every routed pack in route order. Each route is resolved or fails the inventory.
func (s Chunks) regionalPacks(ctx context.Context, uid, rid string, routes []receipt, packs []chunk) ([]chunk, error) {
	var media, manifests *listing
	if s.ListRegional && len(routes) > listJoinMinReceipts {
		media = s.regionalListing("media", "raw-live/"+uid+"/"+rid+"/")
		manifests = s.regionalListing("manifest", "audio-outbox/"+uid+"/"+rid+"/")
	}
	for _, r := range routes {
		entries, err := s.regionalPack(ctx, uid, rid, r, media, manifests)
		if err != nil {
			return nil, err
		}
		packs = append(packs, entries...)
		if !s.streaming && len(packs) > 10000 {
			return nil, errRetry
		}
	}
	return packs, nil
}
