package edgestore

import (
	"context"
	"errors"
	"sync"
	"time"
	"unicode/utf8"

	"golang.org/x/sync/singleflight"

	"github.com/BasedHardware/omi/backend-go/internal/api/edge/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

const (
	trendsCollection = "trends"
	topicsCollection = "topics"
	// trendsTTL is how long one copy serves every caller (backend/routers/trends.py:16).
	trendsTTL = 60 * time.Second
	// trendsReadTimeout bounds the shared read, which no single request's deadline bounds.
	trendsReadTimeout = 15 * time.Second
)

// ChildScanner reads one bounded, projected page of a collection under a document that
// belongs to no account.
type ChildScanner interface {
	ScanGlobalChildren(ctx context.Context, parent docstore.Ref, scan docstore.GroupScan) ([]docstore.ScanRow, error)
}

// ErrNoChildScan is returned by a trends read while no ChildScanner exists.
var ErrNoChildScan = errors.New("edgestore: no reader for a non-tenant child collection")

// Trends reads the trends collection (database/trends.py:14-60): one document per category
// and kind, each with a topics collection under it. The collection holds no account's
// documents; a topic's memory_ids are only counted, never returned. It keeps one copy of the
// answer for every caller.
type Trends struct {
	docs     GlobalScanner
	children ChildScanner
	clock    clock.Clock

	reading singleflight.Group
	mu      sync.Mutex
	held    []rules.Trend
	until   time.Time
}

// NewTrends returns the store. A nil child scanner makes every read fail closed.
func NewTrends(docs GlobalScanner, children ChildScanner, c clock.Clock) *Trends {
	return &Trends{docs: docs, children: children, clock: c}
}

func (t *Trends) recent() ([]rules.Trend, bool) {
	t.mu.Lock()
	defer t.mu.Unlock()
	return t.held, t.clock.Now().Before(t.until)
}

// Trends returns the held copy, or the result of the one read that replaces it. That read
// belongs to no caller: a request that ends stops waiting and the read goes on for the
// others. A failed read is not kept.
func (t *Trends) Trends(ctx context.Context, call apix.Call) ([]rules.Trend, error) {
	if err := call.Err(); err != nil {
		return nil, err
	}
	if held, fresh := t.recent(); fresh {
		return held, nil
	}
	done := t.reading.DoChan(trendsCollection, func() (any, error) {
		// Another read may have finished between the check above and this one starting.
		if _, fresh := t.recent(); fresh {
			return struct{}{}, nil
		}
		return struct{}{}, t.refresh(context.WithoutCancel(ctx))
	})
	select {
	case <-ctx.Done():
		return nil, ctx.Err()
	case read := <-done:
		if read.Err != nil {
			return nil, read.Err
		}
		held, _ := t.recent()
		return held, nil
	}
}

func (t *Trends) refresh(ctx context.Context) error {
	ctx, cancel := context.WithTimeout(ctx, trendsReadTimeout)
	defer cancel()
	categories, err := t.categories(ctx)
	if err != nil {
		return err
	}
	trends := make([]rules.Trend, 0, len(categories))
	for _, category := range categories {
		if !rules.KeepCategory(category) {
			continue
		}
		topics, err := t.topics(ctx, category.ID)
		if err != nil {
			return err
		}
		trends = append(trends, rules.Trend{Category: category, Topics: rules.ShapeTopics(topics)})
	}
	t.mu.Lock()
	defer t.mu.Unlock()
	t.held, t.until = trends, t.clock.Now().Add(trendsTTL)
	return nil
}

// categories returns every trends document, in document order.
func (t *Trends) categories(ctx context.Context) ([]rules.TrendCategory, error) {
	var out []rules.TrendCategory
	scan := docstore.GroupScan{
		Collection: trendsCollection, Fields: []string{"id", "category", "type", "created_at"}, Limit: scanPage,
	}
	for {
		rows, err := t.docs.ScanGlobal(ctx, scan)
		if err != nil {
			return nil, err
		}
		for _, row := range rows {
			category := rules.TrendCategory{}
			category.ID = text(row.Fields["id"])
			category.Category = text(row.Fields["category"])
			category.Type = text(row.Fields["type"])
			if at, isTime := row.Fields["created_at"].(time.Time); isTime {
				category.CreatedAt = rules.PyISOTime(at, "Z")
			}
			out = append(out, category)
		}
		if len(rows) < scanPage {
			return out, nil
		}
		scan.AfterPath = rows[len(rows)-1].Path
	}
}

// topics returns the topics stored under one category, in document order, each with the
// number of memories that mention it.
func (t *Trends) topics(ctx context.Context, categoryID string) ([]rules.TrendTopic, error) {
	if t.children == nil {
		return nil, ErrNoChildScan
	}
	parent, err := docstore.Doc(trendsCollection, categoryID)
	if err != nil {
		return nil, err
	}
	var out []rules.TrendTopic
	scan := docstore.GroupScan{
		Collection: topicsCollection, Fields: []string{"id", "topic", "memory_ids"}, Limit: scanPage,
	}
	for {
		rows, err := t.children.ScanGlobalChildren(ctx, parent, scan)
		if err != nil {
			return nil, err
		}
		for _, row := range rows {
			topic := rules.TrendTopic{Memories: mentions(row.Fields["memory_ids"])}
			topic.ID = text(row.Fields["id"])
			topic.Topic = text(row.Fields["topic"])
			out = append(out, topic)
		}
		if len(rows) < scanPage {
			return out, nil
		}
		scan.AfterPath = rows[len(rows)-1].Path
	}
}

// mentions is len(memory_ids or []): a missing field, written by an interrupted save, is
// zero (database/trends.py:38-43).
// text is a stored string field, or "" when the field is absent or another type.
func text(value any) string {
	if s, isString := value.(string); isString {
		return s
	}
	return ""
}

func mentions(value any) int {
	switch v := value.(type) {
	case []any:
		return len(v)
	case string:
		return utf8.RuneCountInString(v)
	case map[string]any:
		return len(v)
	}
	return 0
}
