// Package developer declares the Developer API's staged read routes.
package developer

import (
	"context"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Document holds a named read projection.
type Document = map[string]any

// PageQuery is the validated window requested by a client. A reader can return headers
// for its pagination, cache and read budget alongside the rows.
type PageQuery struct {
	Limit, Offset int
	Start, End    *time.Time
	Categories    []string
	IncludeText   bool
	FolderID      string
	Starred       *bool
	Cursor        *string
	Conversation  *string
	Completed     *bool
}

// Page is a bounded read result.
type Page struct {
	Rows    []Document
	Headers map[string]string
	// Progress is nil when the conversation reader cannot establish continuation.
	Progress  *PageProgress
	Truncated bool
}

// PageProgress describes the scan before filtering locked or malformed rows.
// Consumed excludes the lookahead row. A card cursor takes precedence over offset.
type PageProgress struct {
	Consumed   int
	HasMore    bool
	NextCursor string
}

// SummaryQuery is the inclusive date window of a stored recap list.
type SummaryQuery struct {
	Limit, Offset int
	Start, End    string
}

// ScreenQuery is the keyset window for a screen activity list.
type ScreenQuery struct {
	Start, End *time.Time
	App        *string
	Cursor     *string
	Limit      int
}

// Keys reads safe credential metadata.
type Keys interface {
	ConnectorDefaults() []string
	CallingKey(context.Context, apix.Call) (Document, error)
	ListKeys(context.Context, apix.Call, bool) ([]Document, error)
}

// Content reads projections owned by this unit.
type Content interface {
	Summaries(context.Context, apix.Call, SummaryQuery) ([]Document, error)
	Summary(context.Context, apix.Call, string) (Document, error)
	People(context.Context, apix.Call) ([]Document, error)
	Profile(context.Context, apix.Call) (Document, error)
	Screen(context.Context, apix.Call, ScreenQuery) ([]Document, *string, error)
	MemoryGrant(context.Context, apix.Call) (string, error)
}

// ConversationReads connects the gp-21 card, presentation and detail authorities.
type ConversationReads interface {
	ConversationPage(context.Context, apix.Call, PageQuery) (Page, error)
	Conversation(context.Context, apix.Call, string, bool) (Document, error)
}

// MemoryReads connects the gp-23 default-visible memory list. Limit includes
// the bounded lookahead. Return validated category matches in order and set
// Truncated when the read budget expires, even on an empty page.
type MemoryReads interface {
	MemoryPage(context.Context, apix.Call, PageQuery) (Page, error)
}

// ActionItemReads connects the gp-16 Developer list, including its budget and cache.
type ActionItemReads interface {
	ActionItemPage(context.Context, apix.Call, PageQuery) (Page, error)
}

// FolderReads connects the gp-19 read-only folder projection.
type FolderReads interface {
	Folders(context.Context, apix.Call) ([]Document, error)
}

// GoalReads connects the gp-25 legacy goal reads.
type GoalReads interface {
	Goals(context.Context, apix.Call, int, bool) ([]Document, error)
	Goal(context.Context, apix.Call, string) (Document, error)
	GoalHistory(context.Context, apix.Call, string, int) ([]Document, error)
}

// Fence runs one post-deletion admission check and returns any response headers.
type Fence func(context.Context, apix.Call, apix.Input) (map[string]string, *apix.Error)

// Fences is the staging seam for the shared apix admission hooks.
type Fences struct {
	Cutover, Directory, DailyCap Fence
}

// RateBucket wraps the shared counter with the staged request capability.
type RateBucket func(context.Context, apix.Call, apix.RateLimit, string) (apix.Count, error)

// Ports is the complete read-only set of dependencies for the staged unit.
type Ports struct {
	// QueryNames enumerates decoded names for the staged unit. Mounted cards use apix directly.
	QueryNames    func(apix.Input) []string
	Keys          Keys
	Content       Content
	Conversations ConversationReads
	Memories      MemoryReads
	ActionItems   ActionItemReads
	Folders       FolderReads
	Goals         GoalReads
	Fences        Fences
	Limits        RateBucket
	// Audit writes Python's audit lines; nil writes none.
	Audit Audit
}

const (
	// ReasonMissing labels an absent content document.
	ReasonMissing apix.Reason = "developer_read_missing"
	// ReasonUnavailable labels a temporarily unavailable content read.
	ReasonUnavailable apix.Reason = "developer_read_unavailable"
)

// Reasons declares the content read refusals owned by this unit.
func Reasons() []apix.Reason { return []apix.Reason{ReasonMissing, ReasonUnavailable} }

// KeyID extracts the stable key ID from the authenticated subject.
func KeyID(p apix.Principal) string {
	const app = ":developer_api:"
	prefix := "dev:" + p.Tenant + app
	id, found := strings.CutPrefix(p.RateKey, prefix)
	if !found {
		id, found = strings.CutPrefix(p.RateKey, "app:developer_api:key:")
	}
	if p.Class != apix.AuthDevAPIKey || !found {
		return ""
	}
	return id
}
