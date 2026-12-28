// Package rowfacts reads the per-owner facts row preparation may need (SCA-9191): the
// owner's stored time zone and a conversation's transcript correction overlay. Each is read
// lazily, at most once per request, and charged to the request's budget as Python's
// budgeted_document_get charges it. A read that runs out of budget returns
// readmodel.ErrBudgetExhausted; every other error is one Python's callers swallow.
// Recurring voices live in voicefacts.
package rowfacts

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"io"
	"strconv"
	"sync"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// ErrOverlay is a correction that was read but is missing or invalid, never a failed read: any failure Python raises inside the overlay read (ReviewNotFound,
// ReviewConflict, a bad decrypt, bad JSON). transcripts.project swallows all of them alike.
var ErrOverlay = errors.New("rowfacts: transcript correction overlay unavailable")

// zoneTTL is get_cached_user_time_zone's ttl=600; an entry expires once now - stamp > ttl.
const zoneTTL = 600 * time.Second

// minRPC is LIST_READ_MIN_RPC_SECONDS: no RPC starts with this little time left.
const minRPC = 50 * time.Millisecond

// maxOverlayRows is load_entries' bound on a stored overlay's source rows.
const maxOverlayRows = 10000

// ZoneCache is the per-process time-zone cache Python keeps in its memory cache under
// home_time_zone:{uid}. It holds zone names only, never content. "" is a cached absent zone.
type ZoneCache struct {
	mu      sync.Mutex
	max     int
	tick    uint64 // last use order: the smallest used is the least recently used
	byOwner map[string]zoneEntry
}

type zoneEntry struct {
	zone  string
	stamp time.Time
	used  uint64
}

// NewZoneCache returns an empty cache bounded to max owners, evicting the least recently used.
func NewZoneCache(maxOwners int) *ZoneCache {
	return &ZoneCache{max: maxOwners, byOwner: map[string]zoneEntry{}}
}

// get is InMemoryCacheManager.get: an expired entry is deleted, a hit becomes most recent.
func (z *ZoneCache) get(owner string, now time.Time) (string, bool) {
	z.mu.Lock()
	defer z.mu.Unlock()
	entry, ok := z.byOwner[owner]
	if !ok {
		return "", false
	}
	if now.Sub(entry.stamp) > zoneTTL {
		delete(z.byOwner, owner)
		return "", false
	}
	z.tick++
	entry.used = z.tick
	z.byOwner[owner] = entry
	return entry.zone, true
}

// set is InMemoryCacheManager.set: replace, evict from the least recent end, insert.
func (z *ZoneCache) set(owner, zone string, now time.Time) {
	z.mu.Lock()
	defer z.mu.Unlock()
	delete(z.byOwner, owner)
	for len(z.byOwner) > 0 && len(z.byOwner) >= z.max {
		oldest, first := "", true
		for key, entry := range z.byOwner {
			if first || entry.used < z.byOwner[oldest].used {
				oldest, first = key, false
			}
		}
		delete(z.byOwner, oldest)
	}
	z.tick++
	z.byOwner[owner] = zoneEntry{zone: zone, stamp: now, used: z.tick}
}

// getter is TenantReadTx.Get: a path below users/{owner}, empty for the owner document.
type getter func(path []string, dst any) (bool, error)

type facts struct {
	get   getter
	owner string
	codec crypt.Codec
	clk   clock.Clock
	zones *ZoneCache
	b     *readmodel.Budget

	zoneDone bool
	zone     *string
	zoneErr  error
	overlays map[string]overlayRead
}

type overlayRead struct {
	fields map[string]any
	found  bool
	err    error
}

// New returns the owner's facts over one request's read transaction. SuggestableVoices is
// left nil: the integration fills it from voicefacts. A nil budget charges nothing, as
// Python's unbudgeted reads do.
func New(tx docstore.TenantReadTx, owner string, c crypt.Codec, clk clock.Clock, zones *ZoneCache,
	b *readmodel.Budget,
) readmodel.OwnerFacts {
	return newFacts(tx.Get, owner, c, clk, zones, b)
}

func newFacts(get getter, owner string, c crypt.Codec, clk clock.Clock, zones *ZoneCache,
	b *readmodel.Budget,
) readmodel.OwnerFacts {
	if zones == nil {
		zones = NewZoneCache(1) // No shared cache configured: retain only this request's owner.
	}
	f := &facts{get: get, owner: owner, codec: c, clk: clk, zones: zones, b: b, overlays: map[string]overlayRead{}}
	return readmodel.OwnerFacts{TimeZone: f.timeZone, Overlay: f.overlay}
}

// read is budgeted_document_get on a non-strict budget: refuse to start inside the last
// 50 ms, then charge one document only when it exists and check the budget.
func (f *facts) read(path []string) (map[string]any, bool, error) {
	if f.b != nil && f.b.ReadDeadline.Sub(f.clk.Now()) <= minRPC {
		return nil, false, readmodel.ErrBudgetExhausted
	}
	var fields map[string]any
	found, err := f.get(path, &fields)
	if err != nil {
		// Python maps the budget-derived RPC timeout to exhaustion. Here the request's
		// context carries that deadline, so a failure at or past it is the same outcome.
		if f.b != nil && (errors.Is(err, context.DeadlineExceeded) || !f.clk.Now().Before(f.b.ReadDeadline)) {
			return nil, false, readmodel.ErrBudgetExhausted
		}
		return nil, false, err
	}
	if f.b != nil && found {
		f.b.Charged++
		if f.b.Charged > f.b.MaxDocuments || !f.clk.Now().Before(f.b.ReadDeadline) {
			return nil, false, readmodel.ErrBudgetExhausted
		}
	}
	return fields, found, nil
}

// timeZone is get_cached_user_time_zone with a read budget: the process cache first, then
// one read of users/{uid}. A failed read is not cached, and this request answers it again
// without a second read (Python re-reads per row; the answer, UTC, is the same).
func (f *facts) timeZone() (*string, error) {
	if !f.zoneDone {
		f.zoneDone = true
		f.zone, f.zoneErr = f.readZone()
	}
	return f.zone, f.zoneErr
}

func (f *facts) readZone() (*string, error) {
	zone, ok := f.zones.get(f.owner, f.clk.Now())
	if !ok {
		fields, found, err := f.read(nil)
		if err != nil {
			return nil, err
		}
		zone = ""
		if found {
			zone = storedZone(fields["time_zone"])
		}
		f.zones.set(f.owner, zone, f.clk.Now())
	}
	return optional(zone), nil
}

// optional is `value or None`: an empty zone is Python's None, which callers read as UTC.
func optional(zone string) *string {
	if zone == "" {
		return nil
	}
	return &zone
}

// storedZone is the zone a stored time_zone leaves the title with. Python stores str(tz)
// (notifications.py get_cached_user_time_zone) and resolves it with ZoneInfo, falling back
// to UTC when that raises (deterministic_minimum.py _resolve_zone). No IANA key is the str()
// of a number, bool, map or list, so every non-string value ends in UTC, the same title as
// no zone: testdata/zone_vectors.json records that from Python's fallback_title.
func storedZone(v any) string {
	if zone, ok := v.(string); ok {
		return zone
	}
	return ""
}

// overlay is the read half of transcripts.project: the inline overlay's source, or
// load_entries over users/{uid}/transcript_corrections/{id}. Python reads the stored overlay
// once per prepared row; this request reads it once per id.
func (f *facts) overlay(id string, inline any) ([]any, error) {
	if inline != nil {
		doc, ok := inline.(map[string]any)
		if !ok {
			return nil, ErrOverlay // decode_doc calls .items()
		}
		decoded, err := f.decodeDoc(doc)
		if err != nil {
			return nil, err
		}
		source, ok := decoded["source"]
		if !ok {
			return nil, ErrOverlay // ['source'] raises KeyError
		}
		return iterable(source)
	}
	read, ok := f.overlays[id]
	if !ok {
		read.fields, read.found, read.err = f.read([]string{"transcript_corrections", id})
		f.overlays[id] = read
	}
	if read.err != nil {
		return nil, read.err
	}
	if !read.found {
		return nil, ErrOverlay // ReviewConflict: overlay unavailable
	}
	decoded, err := f.decodeDoc(read.fields)
	if err != nil {
		return nil, err
	}
	rows, ok := decoded["source"].([]any)
	if !ok || len(rows) > maxOverlayRows {
		return nil, ErrOverlay // ReviewConflict: overlay invalid
	}
	return rows, nil
}

// iterable is what apply_entries can loop over without raising: a list, or an empty
// str/bytes/dict, which loops zero times. Any other source raises a TypeError there.
func iterable(source any) ([]any, error) {
	switch value := source.(type) {
	case []any:
		return value, nil
	case string:
		if value == "" {
			return []any{}, nil
		}
	case []byte:
		if len(value) == 0 {
			return []any{}, nil
		}
	case map[string]any:
		if len(value) == 0 {
			return []any{}, nil
		}
	}
	return nil, ErrOverlay
}

// contentFields is review_store._CONTENT_FIELDS.
func contentField(key string) bool {
	switch key {
	case "item", "source", "change", "edits", "before", "memory_edit", "memory_hygiene", "summary", "transcript_overlay":
		return true
	}
	return false
}

// decodeDoc is review_store.decode_doc: every content field sealed as
// {'review_encrypted_v1': ...} is opened and parsed; one failure fails the document.
func (f *facts) decodeDoc(doc map[string]any) (map[string]any, error) {
	decoded := make(map[string]any, len(doc))
	for key, value := range doc {
		decoded[key] = value
		sealed, ok := value.(map[string]any)
		if !contentField(key) || !ok {
			continue
		}
		envelope, ok := sealed["review_encrypted_v1"]
		if !ok {
			continue
		}
		text, ok := envelope.(string)
		if !ok {
			return nil, ErrOverlay
		}
		plain, err := f.codec.Open(f.owner, text)
		if err != nil {
			return nil, ErrOverlay
		}
		parsed, err := parseReviewJSON(plain)
		if err != nil {
			return nil, ErrOverlay
		}
		decoded[key] = parsed
	}
	return decoded, nil
}

// parseReviewJSON is json.loads with review_store._json_hook: integers stay int64, and an
// object whose only key is __review_datetime__ becomes a time.Time.
func parseReviewJSON(plain []byte) (any, error) {
	decoder := json.NewDecoder(bytes.NewReader(plain))
	decoder.UseNumber()
	var value any
	if err := decoder.Decode(&value); err != nil {
		return nil, err
	}
	// json.loads rejects anything after the value, including a stray ] or }.
	if _, err := decoder.Token(); !errors.Is(err, io.EOF) {
		return nil, ErrOverlay
	}
	return hook(value)
}

func hook(value any) (any, error) {
	switch v := value.(type) {
	case json.Number:
		if i, err := strconv.ParseInt(v.String(), 10, 64); err == nil {
			return i, nil
		}
		return v.Float64()
	case []any:
		for i, item := range v {
			converted, err := hook(item)
			if err != nil {
				return nil, err
			}
			v[i] = converted
		}
		return v, nil
	case map[string]any:
		for key, item := range v {
			converted, err := hook(item)
			if err != nil {
				return nil, err
			}
			v[key] = converted
		}
		if stamp, ok := v["__review_datetime__"]; ok && len(v) == 1 {
			text, ok := stamp.(string)
			if !ok {
				return nil, ErrOverlay
			}
			return fromISOFormat(text)
		}
		return v, nil
	}
	return value, nil
}

// fromISOFormat covers what writers store: Python's isoformat() (aware with an offset, or
// naive) and Go's RFC 3339 with Z (convwritestore reviewTime), which fromisoformat accepts. The instant is kept in UTC, as docstore decodes timestamps;
// a naive stamp is read as UTC.
func fromISOFormat(text string) (time.Time, error) {
	for _, layout := range []string{time.RFC3339Nano, "2006-01-02T15:04:05.999999999"} {
		if stamp, err := time.Parse(layout, text); err == nil {
			return stamp.UTC(), nil
		}
	}
	return time.Time{}, ErrOverlay
}
