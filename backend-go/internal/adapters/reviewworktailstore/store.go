// Package reviewworktailstore implements owner-fenced review and workflow operations.
package reviewworktailstore

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"path"
	"strings"
	"time"

	api "github.com/BasedHardware/omi/backend-go/internal/api/reviewworktail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/graphrefs"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
	"github.com/BasedHardware/omi/backend-go/internal/playback"
)

type doc = api.Document
type request = api.Request

// Decision is an offered, versioned speaker, identity, spelling or agent decision.
type Decision struct {
	Item, Source, Answer doc
	Version, OperationID string
}

// RetryJob uniquely identifies the claimed generation and attempt.
type RetryJob struct{ ConversationID, Generation, OperationID string }

// Sources provides authorized memory and speaker data plus the canonical journal writer.
type Sources interface {
	ReverseJournal(context.Context, apix.Call, Reversal) (api.Document, error)
	Speakers(context.Context, apix.Call) ([]Offer, error)
	Facts(context.Context, apix.Call, string) (Facts, error)
}

// Facts groups the memory projection for an entity.
type Facts struct {
	Facts, Decisions []doc
}

// Offer binds the public item to a private evidence snapshot.
type Offer struct {
	Item, Source doc
	Version      string
}

// Effects are invoked only outside retryable Firestore callbacks. Implementations
// must fence tenant access and deduplicate by operation or resource identity.
type Effects interface {
	Resolve(context.Context, apix.Call, Decision) (bool, error)
	Correct(context.Context, apix.Call, string, string, string) error
	Reprocess(context.Context, apix.Call, RetryJob) (bool, error)
	Schedule(context.Context, apix.Call, string, int64) error
	CompleteTask(context.Context, apix.Call, string) error
	RefreshIndex(context.Context, apix.Call, string) error
}

// Store contains only injected dependencies.
type Store struct {
	db      *docstore.Store
	cache   *redisx.Client
	clock   clock.Clock
	codec   crypt.Codec
	effects Effects
	sources Sources
	// CacheFailure records failed version rotations without recording tenant keys.
	CacheFailure func()
	// Dream enables agent proposals for an enrolled deployment.
	Dream bool
	// Ownership enables sync job deduplication.
	Ownership bool
	// HomeToday enables the Home processing projection.
	HomeToday bool
}

// New requires the same deployment secret used for Python review content.
func New(db *docstore.Store, cache *redisx.Client, clk clock.Clock, secret string, effects Effects, sources Sources) (*Store, error) {
	if db == nil || cache == nil || clk == nil || effects == nil || sources == nil {
		return nil, errors.New("reviewworktailstore: missing dependency")
	}
	if err := crypt.Check(secret); err != nil {
		return nil, err
	}
	return &Store{db: db, cache: cache, clock: clk, codec: crypt.New(secret), effects: effects, sources: sources}, nil
}

// Buffer writes until every read has succeeded. Firestore may retry the whole
// callback, so neither accumulated results nor notifications cross attempts.
type transaction struct {
	graphReads int
	graph      graphrefs.Batch
	tx         *docstore.Tx
	owner      string
	now        time.Time
	generation int64
	codec      crypt.Codec
	writes     map[docstore.Ref]doc
	err        error
}

func (s *Store) run(ctx context.Context, c apix.Call, fn func(*transaction) (doc, error)) (doc, error) {
	var result doc
	now := s.clock.Now().UTC()
	owner := c.Tenant()
	err := s.db.Fenced(ctx, c, owner, func(tx *docstore.Tx) error {
		t := &transaction{tx: tx, owner: owner, now: now, codec: s.codec, writes: make(map[docstore.Ref]doc)}
		out, err := fn(t)
		if t.err != nil {
			return t.err
		}
		if err != nil {
			return err
		}
		for ref, value := range t.writes {
			if value == nil {
				err = tx.Delete(ref)
			} else {
				err = tx.Set(ref, value)
			}
			if err != nil {
				return err
			}
		}
		result = out
		return nil
	})
	if errors.Is(err, docstore.ErrOwnerDeleting) {
		return nil, &apix.Error{Status: 503, Reason: "tail_busy", Detail: "Account operation in progress"}
	}
	if err != nil {
		return nil, err
	}
	return result, nil
}

func (t *transaction) fail(err error) {
	if t.err == nil {
		t.err = err
	}
}

func (t *transaction) ref(parts ...string) docstore.Ref {
	ref, err := docstore.Doc("users", t.owner, parts...)
	t.fail(err)
	return ref
}

func (t *transaction) get(parts ...string) doc {
	ref := t.ref(parts...)
	if t.err != nil {
		return nil
	}
	if d, ok := t.writes[ref]; ok {
		return d
	}
	var d doc
	ok, err := t.tx.Get(ref, &d)
	t.fail(err)
	if !ok {
		return nil
	}
	return d
}

func (t *transaction) put(d doc, parts ...string) { ref := t.ref(parts...); t.writes[ref] = d }

func (t *transaction) scan(collection string, parent ...string) []docstore.ScanRow {
	return t.rows(t.ref(parent...), docstore.GroupScan{Collection: collection, Limit: 500, FullDocument: true}, 0)
}

func (t *transaction) matching(collection, field string, value any, limit int) []docstore.ScanRow {
	scan := docstore.GroupScan{Collection: collection, Limit: 500, FullDocument: true, Filters: []docstore.Filter{{Field: field, Operator: "==", Value: value}}}
	return t.rows(t.ref(), scan, limit)
}

func (t *transaction) rows(p docstore.Ref, scan docstore.GroupScan, limit int) []docstore.ScanRow {
	var rows []docstore.ScanRow
	for t.err == nil {
		if limit > 0 {
			if len(rows) >= limit {
				break
			}
			scan.Limit = min(scan.Limit, limit-len(rows))
		}
		batch, err := t.tx.ScanChildren(p, scan)
		t.fail(err)
		rows = append(rows, batch...)
		if len(batch) < scan.Limit {
			break
		}
		scan.AfterPath = batch[len(batch)-1].Path
	}
	return rows
}

func (t *transaction) control(q request) error {
	d := t.get("task_intelligence_control", "state")
	if d != nil {
		if mode, exists := d["workflow_mode"]; exists && mode != "off" && mode != "write" && mode != "read" && mode != "shadow" {
			return api.Conflict("Malformed task control")
		}
		n, ok := d["account_generation"].(int64)
		if !ok && d["account_generation"] != nil || n < 0 {
			return api.Conflict("Malformed task control")
		}
		t.generation = n
	}
	if (q.Op >= api.Create && q.Op <= api.Accept || q.Op == api.Intent || q.Op == api.Import) && q.Generation != t.generation {
		return api.Conflict("Account generation mismatch")
	}
	return t.err
}

func (t *transaction) stable(prefix, key string) string {
	return prefix + "_" + hash(fmt.Sprintf("%s\x1f%d\x1f%s", t.owner, t.generation, key))[:32]
}

func hash(s string) string { h := sha256.Sum256([]byte(s)); return hex.EncodeToString(h[:]) }

func digest(v any) string { return hash(canonicalJSON(v)) }

func canonicalJSON(v any) string {
	b, err := json.Marshal(v)
	if err != nil {
		return ""
	}
	return string(b)
}

func str(v any) string {
	s, ok := v.(string)
	if !ok {
		return ""
	}
	return s
}

func obj(v any) doc {
	d, ok := v.(doc)
	if !ok {
		return nil
	}
	return d
}

func array(v any) []any {
	a, ok := v.([]any)
	if !ok {
		return nil
	}
	return a
}

func num(v any) int64 {
	switch n := v.(type) {
	case int64:
		return n
	case int:
		return int64(n)
	case float64:
		return int64(n)
	}
	return 0
}

func stamp(v any) time.Time {
	if x, ok := v.(time.Time); ok {
		return x
	}
	x, err := time.Parse(time.RFC3339Nano, str(v))
	if err != nil {
		return time.Time{}
	}
	return x
}

func pick(d doc, keys string) doc {
	r := doc{}
	for k := range strings.FieldsSeq(keys) {
		if v, ok := d[k]; ok {
			r[k] = v
		}
	}
	return r
}

func rowID(r docstore.ScanRow) string { return path.Base(r.Path) }

func hidden(d doc) bool {
	return d == nil || d["deleted"] == true || d["is_deleted"] == true || d["discarded"] == true || playback.Quarantined(d)
}
