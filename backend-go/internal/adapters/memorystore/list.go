package memorystore

import (
	"context"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"fmt"
	"path"
	"slices"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

// ListReader reads canonical memory pages after the caller checks the grant.
type ListReader struct {
	docs  *docstore.Store
	redis *redisx.Client
	codec crypt.Codec
}

// NewList uses the canonical head's commit time to invalidate encrypted pages.
func NewList(docs *docstore.Store, redis *redisx.Client, codec crypt.Codec) *ListReader {
	return &ListReader{docs, redis, codec}
}

// ListPage includes any requested lookahead.
type ListPage struct {
	Rows      []map[string]any `json:"rows"`
	Truncated bool             `json:"truncated"`
}

// DefaultVisible applies the category selection before the logical offset.
func (s *ListReader) DefaultVisible(ctx context.Context, call apix.Call, offset, limit int, categories []string) (ListPage, error) {
	if offset < 0 || limit < 1 || offset > 5000-limit {
		return ListPage{}, errors.New("invalid memory window")
	}
	owner := call.Tenant()
	parent, err := docstore.Doc("users", owner)
	if err != nil {
		return ListPage{}, err
	}
	head, err := docstore.Doc("users", owner, "memory_state", "head")
	if err != nil {
		return ListPage{}, err
	}
	var page ListPage
	var fill string
	err = s.docs.FencedRead(ctx, call, owner, func(tx *docstore.Tx) error {
		fill = ""
		// Empty collections need neither a cache lookup nor a revision read.
		page = ListPage{}
		present, e := tx.HasChildren(parent, "memory_items")
		if e != nil || !present {
			return e
		}
		state, version, e := memoryRevision(tx, head, owner)
		if e != nil {
			return e
		}
		if !version.IsZero() && s.redis != nil {
			key := listKey(owner, version, offset, limit, categories)
			if cached, ok := s.cached(ctx, key); ok {
				page = cached
				return nil
			}
			fill = key
		}
		page, e = scanVisible(tx, parent, owner, state, offset, limit, categories)
		return e
	})
	if err != nil {
		return ListPage{}, err
	}
	if fill != "" && !page.Truncated {
		s.save(ctx, fill, page)
	}
	return page, nil
}

func listKey(owner string, version time.Time, offset, limit int, categories []string) string {
	return fmt.Sprintf("memory:list:v1:%x", sha256.Sum256(fmt.Appendf(nil, "%q/%s/%d/%d/%q", owner, version.UTC(), offset, limit, categories)))
}

func (s *ListReader) cached(ctx context.Context, key string) (ListPage, bool) {
	raw, ok, err := s.redis.Get(ctx, key)
	if err != nil || !ok {
		return ListPage{}, false
	}
	body, err := s.codec.Open(key, raw)
	var page ListPage
	if err != nil || json.Unmarshal(body, &page) != nil {
		return ListPage{}, false
	}
	return page, true
}

func (s *ListReader) save(ctx context.Context, key string, page ListPage) {
	body, err := json.Marshal(page)
	if err != nil {
		return
	}
	raw, err := s.codec.Seal(key, body)
	if err == nil {
		// A cache failure cannot invalidate the committed snapshot.
		if _, setErr := s.redis.Do(ctx, "SET", key, raw, "EX", "30"); setErr != nil {
			return
		}
	}
}

func scanVisible(tx *docstore.Tx, parent docstore.Ref, owner string, state fields, skip, limit int, categories []string) (ListPage, error) {
	scan := docstore.GroupScan{Collection: "memory_items", FullDocument: true, Orders: []docstore.ScanOrder{{Field: "updated_at", Descending: true}}}
	if generation, ok := state["account_generation"].(int64); ok {
		scan.Filters = []docstore.Filter{{Field: "account_generation", Operator: "==", Value: generation}}
	}
	var page ListPage
	for remaining := 5000; remaining > 0; {
		scan.Limit = min(500, remaining, max(32, skip+limit-len(page.Rows)))
		batch, err := tx.ScanChildren(parent, scan)
		if err != nil {
			return ListPage{}, err
		}
		for _, item := range batch {
			row := visibleMemory(owner, path.Base(item.Path), item.Fields)
			if row == nil || len(categories) > 0 && !slices.Contains(categories, fields(row).text("category")) {
				continue
			}
			if skip > 0 {
				skip--
				continue
			}
			page.Rows = append(page.Rows, row)
			if len(page.Rows) == limit {
				return page, nil
			}
		}
		if len(batch) < scan.Limit {
			return page, nil
		}
		remaining -= len(batch)
		last := batch[len(batch)-1]
		scan.AfterPath = last.Path
		scan.After = []any{last.Fields["updated_at"]}
	}
	page.Truncated = true
	return page, nil
}

func visibleMemory(owner, id string, f fields) map[string]any {
	source, ok := decodeReviewSource(f)
	p := f.object("promotion")
	if !ok || !source.active || source.owner != owner || source.id != id || f["tier"] == "archive" || f["processing_state"] == "blocked" ||
		f["source_state"] == "tombstoned" || f["source_state"] == "purged" || !f.enum("visibility", "private public shared") ||
		p["user_review"] == false || p.flag("chat_deleted") || p.flag("is_locked") || f.flag("is_locked") ||
		!p.check("tags", true, stringList) || !p.check("reviewed user_review is_locked chat_deleted", true, isBoolean) || restricted(f["sensitivity_labels"]) {
		return nil
	}
	category := p.text("category")
	if !p.enum("category", "interesting system manual workflow core hobbies lifestyle interests habits work skills learnings other auto") {
		category = "interesting"
	}
	row := map[string]any{
		"id": id, "content": f["content"], "category": category, "visibility": f["visibility"],
		"created_at": f["captured_at"], "updated_at": f["updated_at"],
		"manually_added": f.flag("user_asserted"), "reviewed": p.flag("reviewed"), "user_review": p["user_review"],
	}
	if p["tags"] != nil {
		row["tags"] = p["tags"]
	}
	return row
}

func restricted(value any) bool {
	labels, ok := value.([]any)
	if !ok {
		return true
	}
	for _, label := range labels {
		switch label {
		case "credential", "secret", "financial", "health", "intimate", "minor", "minors", "workplace_confidential", "identity_authentication":
			return true
		}
	}
	return false
}

func memoryRevision(tx *docstore.Tx, head docstore.Ref, owner string) (fields, time.Time, error) {
	var state fields
	version, err := tx.GetVersion(head, &state)
	if err != nil || version.IsZero() {
		return nil, version, err
	}
	generation, ok := state["account_generation"].(int64)
	if !ok || generation < 0 || state["uid"] != nil && state["uid"] != owner {
		return nil, time.Time{}, errors.New("invalid memory head")
	}
	return state, version, nil
}
