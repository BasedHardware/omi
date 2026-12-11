package edgestore

import (
	"context"
	"errors"
	"time"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/api/edge/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

const (
	trendsCollection = "trends"
	topicsCollection = "topics"
)

// ChildScanner reads one bounded, projected page of a collection under a document that
// belongs to no account. docstore.Store has no such read yet: this is the signature
// docs/ports/edge/requests/docstore-global-reads.md asks for.
type ChildScanner interface {
	ScanGlobalChildren(ctx context.Context, parent docstore.Ref, scan docstore.GroupScan) ([]docstore.ScanRow, error)
}

// ErrNoChildScan is returned by Topics while no ChildScanner exists.
var ErrNoChildScan = errors.New("edgestore: no reader for a non-tenant child collection")

// Trends reads the trends collection (database/trends.py:14-60): one document per category
// and kind, each with a topics collection under it. The collection holds no account's
// documents; a topic's memory_ids are only counted, never returned.
type Trends struct {
	docs     GlobalScanner
	children ChildScanner
}

// NewTrends returns the store. children may be nil until docstore can read a non-tenant
// child collection; Topics then fails and the route answers 500.
func NewTrends(docs GlobalScanner, children ChildScanner) *Trends {
	return &Trends{docs: docs, children: children}
}

// Categories returns every trends document, in document order.
func (t *Trends) Categories(ctx context.Context, call apix.Call) ([]rules.TrendCategory, error) {
	if err := call.Err(); err != nil {
		return nil, err
	}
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
				category.CreatedAt = rules.PyISOTime(at, "+00:00")
			}
			out = append(out, category)
		}
		if len(rows) < scanPage {
			return out, nil
		}
		scan.AfterPath = rows[len(rows)-1].Path
	}
}

// Topics returns the topics stored under one category, in document order, each with the
// number of memories that mention it.
func (t *Trends) Topics(ctx context.Context, call apix.Call, categoryID string) ([]rules.TrendTopic, error) {
	if err := call.Err(); err != nil {
		return nil, err
	}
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
