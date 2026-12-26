package actionitemstore

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"slices"
	"strconv"

	"github.com/BasedHardware/omi/backend-go/internal/api/actionitems"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

// PageKey is the unit's address of one cacheable list page.
type PageKey = actionitems.PageKey

// fingerprint is Python's query fingerprint: the first 16 hex digits of the SHA-256 of the
// parameters as compact JSON with sorted keys.
func fingerprint(k PageKey) string {
	completed := "null"
	if k.Completed != nil {
		completed = strconv.FormatBool(*k.Completed)
	}
	text := `{"completed":` + completed + `,"limit":` + strconv.Itoa(k.Limit) + `,"offset":` + strconv.Itoa(k.Offset) + `}`
	sum := sha256.Sum256([]byte(text))
	return hex.EncodeToString(sum[:])[:16]
}

func pageEntryKey(uid string, version int64, key PageKey) string {
	return "ail:" + uid + ":" + strconv.FormatInt(version, 10) + ":" + fingerprint(key)
}

// ListVersion reads the owner's list-cache version. ok is false when Redis cannot answer or
// the cache is disabled: the caller then reads Firestore and stores nothing. A missing
// counter is version zero, a legitimate never-written owner.
func (s *Store) ListVersion(ctx context.Context, call apix.Call) (version int64, ok bool) {
	if s.cfg.CacheTTL <= 0 {
		return 0, false
	}
	bounded, cancel := s.bounded(ctx)
	defer cancel()
	raw, found, err := s.redis.Get(bounded, ListVersionKey(call.Tenant()))
	if err != nil {
		return 0, false
	}
	if !found {
		return 0, true
	}
	version, err = strconv.ParseInt(raw, 10, 64)
	if err != nil {
		return 0, true
	}
	return version, true
}

// pageEntry is the stored form of one cached page; Python reads and writes the same shape.
type pageEntry struct {
	ETag string          `json:"etag"`
	Body json.RawMessage `json:"body"`
}

// LoadPage returns the cached page for key at version, if there is one.
func (s *Store) LoadPage(ctx context.Context, call apix.Call, version int64, key PageKey) (etag string, body []byte, ok bool) {
	bounded, cancel := s.bounded(ctx)
	defer cancel()
	raw, found, err := s.redis.Get(bounded, pageEntryKey(call.Tenant(), version, key))
	if err != nil || !found {
		return "", nil, false
	}
	var entry pageEntry
	if json.Unmarshal([]byte(raw), &entry) != nil || entry.ETag == "" || len(entry.Body) == 0 {
		return "", nil, false
	}
	// A marker may precede the version bump. Recheck before honoring an ETag.
	var page struct {
		Items     []json.RawMessage `json:"action_items"`
		More      bool              `json:"has_more"`
		Truncated bool              `json:"truncated"`
	}
	if json.Unmarshal(entry.Body, &page) != nil {
		return "", nil, false
	}
	var ids []string
	sources := make([]string, len(page.Items))
	for i, item := range page.Items {
		var row struct {
			Source string `json:"conversation_id"`
		}
		if json.Unmarshal(item, &row) == nil && row.Source != "" {
			sources[i] = row.Source
			ids = append(ids, row.Source)
		}
	}
	if len(ids) > 0 {
		var gone docstore.DeletedSet
		err = s.docs.ReadTenant(ctx, call, func(tx docstore.TenantReadTx) error {
			var e error
			gone, e = tx.PageDeletions(ids)
			return e
		})
		if err != nil {
			return "", nil, false
		}
		if slices.ContainsFunc(ids, func(id string) bool { return gone[id] }) {
			kept := page.Items[:0]
			for i, item := range page.Items {
				if !gone[sources[i]] {
					kept = append(kept, item)
				}
			}
			page.Items = kept
			body, err = json.Marshal(page)
			if err != nil {
				return "", nil, false
			}
			etag, err = actionitems.ETag(body)
			return etag, body, err == nil
		}
	}
	return entry.ETag, entry.Body, true
}

// StorePage caches a complete page under the version the caller pinned before its read, and
// only if that is still the current version: a page computed before a concurrent write is
// never stored under the version that write created. A failure only means a later miss.
func (s *Store) StorePage(ctx context.Context, call apix.Call, pinned int64, key PageKey, etag string, body []byte) {
	current, ok := s.ListVersion(ctx, call)
	if !ok || current != pinned {
		return
	}
	entry, err := json.Marshal(pageEntry{ETag: etag, Body: body})
	if err != nil {
		return
	}
	bounded, cancel := s.bounded(ctx)
	defer cancel()
	seconds := redisx.Itoa(int64(s.cfg.CacheTTL.Seconds()))
	// The reply is not inspected: a refused or lost write is a later cache miss.
	if _, err := s.redis.Do(bounded, "SET", pageEntryKey(call.Tenant(), pinned, key), string(entry), "EX", seconds); err != nil {
		return
	}
}
