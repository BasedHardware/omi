// Package integrations defines the token-free integration read contract.
package integrations

import (
	"encoding/json"
	"slices"
	"strings"
	"time"
)

// Google integration metadata shared by the status and onboarding routes.
const (
	GoogleCalendar = "google_calendar"
	GoogleMail     = "gmail"
	GmailReadScope = "https://www.googleapis.com/auth/gmail.readonly"
)

// Status is the public connection status for one integration.
type Status struct {
	Connected               bool   `json:"connected"`
	AppKey                  string `json:"app_key"`
	ReadSelectionConfigured *bool  `json:"read_selection_configured,omitempty"`
	Available               *bool  `json:"available,omitempty"`
	NeedsReconnect          *bool  `json:"needs_reconnect,omitempty"`
}

// Onboarding is the public Google Calendar onboarding state.
type Onboarding struct {
	Connected      bool    `json:"connected"`
	Completed      bool    `json:"onboarding_completed"`
	NeedsReconnect bool    `json:"needs_reconnect"`
	ReauthReason   *string `json:"reauth_reason"`
	State          string  `json:"state"`
}

// CalendarOnboarding derives the prompt from grant metadata and token presence.
// Signing in again can leave the old reauth flag behind, so a held token wins.
func CalendarOnboarding(connected, skipped, reauth, hasToken bool, reason *string) Onboarding {
	result := Onboarding{Connected: connected, Completed: connected || skipped,
		NeedsReconnect: (reauth || connected) && (!connected || !hasToken), State: "not_started"}
	if reauth && result.NeedsReconnect {
		result.ReauthReason = reason
	}
	switch {
	case result.NeedsReconnect:
		result.State = "needs_reconnect"
	case connected:
		result.State = "connected"
	case skipped:
		result.State = "skipped"
	}
	return result
}

// XStatus is the public sync summary for X.
type XStatus struct {
	Success        bool    `json:"success"`
	Connected      bool    `json:"connected"`
	Handle         *string `json:"handle"`
	PostCount      int64   `json:"post_count"`
	MemoryCount    int64   `json:"memory_count"`
	Syncing        bool    `json:"syncing"`
	LastSyncedAt   *string `json:"last_synced_at"`
	LastSyncSource *string `json:"last_sync_source"`
}

// ImportJob is the released progress response, including nulls for absent legacy fields.
type ImportJob struct {
	ID                   string  `json:"job_id"`
	Status               string  `json:"status"`
	SourceType           *string `json:"source_type"`
	TotalFiles           *int64  `json:"total_files"`
	ProcessedFiles       *int64  `json:"processed_files"`
	ConversationsCreated *int64  `json:"conversations_created"`
	ConversationsSkipped *int64  `json:"conversations_skipped"`
	CreatedAt            *string `json:"created_at"`
	Error                *string `json:"error"`
}

// JobStatus reports whether a persisted status belongs to the released enum.
func JobStatus(status string) bool {
	switch status {
	case "pending", "processing", "completed", "failed", "cancelled":
		return true
	default:
		return false
	}
}

// Window contains optional inclusive time bounds.
type Window struct {
	Start, End *time.Time
}

// Page is offset pagination for the developer API.
type Page struct {
	Limit, Offset int
}

// ConversationQuery is the integration list's filters and pagination.
type ConversationQuery struct {
	Page
	Window
	IncludeDiscarded bool
	Statuses         []string
}

// SearchQuery is the integration search window after parsing and clamping.
type SearchQuery struct {
	Query            string
	Page, PerPage    int
	IncludeDiscarded bool
	Start, End       *int64
}

// SearchResult carries the owner's hydrated, ordered integration projection.
type SearchResult struct {
	Conversations                    []Conversation
	TotalPages, CurrentPage, PerPage int
}

// TaskQuery is the task list's creation, due-date and identity filters.
type TaskQuery struct {
	Page
	Window
	Due            Window
	Completed      *bool
	ConversationID *string
}

// Preview applies the released 70-code-point preview to locked text.
func Preview(value string) string {
	runes := []rune(value)
	if len(runes) <= 70 {
		return value
	}
	return string(runes[:70]) + "..."
}

// Conversation is the developer-facing projection supplied by the conversations owner.
type Conversation struct {
	ID           string          `json:"id"`
	CreatedAt    string          `json:"created_at"`
	StartedAt    *string         `json:"started_at,omitempty"`
	FinishedAt   *string         `json:"finished_at,omitempty"`
	Source       string          `json:"source"`
	Structured   *Summary        `json:"structured,omitempty"`
	Segments     *[]Segment      `json:"transcript_segments,omitempty"`
	Discarded    *bool           `json:"discarded,omitempty"`
	AppID        *string         `json:"app_id,omitempty"`
	Language     *string         `json:"language,omitempty"`
	ExternalData *map[string]any `json:"external_data,omitempty"`
	Status       *string         `json:"status,omitempty"`
}

// Summary carries the released conversation summary fields.
type Summary struct {
	Title       string          `json:"title"`
	Overview    string          `json:"overview"`
	Emoji       string          `json:"emoji"`
	Category    string          `json:"category"`
	ActionItems []SummaryAction `json:"action_items"`
	Events      []SummaryEvent  `json:"events"`
}

// SummaryAction is an action embedded in a conversation summary.
type SummaryAction struct {
	Description    string  `json:"description"`
	Completed      bool    `json:"completed"`
	Exported       bool    `json:"exported"`
	ExportDate     *string `json:"export_date,omitempty"`
	ExportPlatform *string `json:"export_platform,omitempty"`
}

// SummaryEvent is an event embedded in a conversation summary.
type SummaryEvent struct {
	Title       string `json:"title"`
	Description string `json:"description"`
	Start       string `json:"start"`
	Duration    int    `json:"duration"`
	Created     bool   `json:"created"`
}

// Segment contains transcript fields exposed to developer apps.
type Segment struct {
	Text     string  `json:"text"`
	Speaker  *string `json:"speaker,omitempty"`
	IsUser   bool    `json:"is_user"`
	PersonID *string `json:"person_id,omitempty"`
	Start    float64 `json:"start"`
	End      float64 `json:"end"`
}

// LimitTranscript returns the conversation projection with its requested segment cap.
func LimitTranscript(c Conversation, maxSegments int) Conversation {
	if maxSegments >= 0 && c.Segments != nil && len(*c.Segments) > maxSegments {
		segments := (*c.Segments)[:maxSegments]
		c.Segments = &segments
	}
	return c
}

// Memory is an owner's validated developer-view payload with its lock state.
type Memory struct {
	Fields map[string]json.RawMessage
	Locked bool
}

// Task is the released action-item projection.
type Task struct {
	ID             string  `json:"id"`
	Description    string  `json:"description"`
	Completed      bool    `json:"completed"`
	CreatedAt      *string `json:"created_at,omitempty"`
	UpdatedAt      *string `json:"updated_at,omitempty"`
	DueAt          *string `json:"due_at,omitempty"`
	CompletedAt    *string `json:"completed_at,omitempty"`
	ConversationID *string `json:"conversation_id,omitempty"`
	Locked         bool    `json:"-"`
}

// ChannelPolicy is the read-only rollout and seat policy of a messaging channel.
type ChannelPolicy struct {
	Enabled   bool
	AllOwners bool
	Owners    []string
	Plans     *[]string
	SeatCap   *int64
}

// AllowsOwner applies the resolved rollout cohort.
func (p ChannelPolicy) AllowsOwner(owner string) bool {
	return p.Enabled && (p.AllOwners || slices.Contains(p.Owners, owner))
}

// Availability is one messaging channel's link admission display state.
type Availability struct {
	Available  bool    `json:"available"`
	Reason     *string `json:"reason"`
	Waitlisted bool    `json:"waitlisted"`
}

// Plan is the non-provisioning entitlement result needed by messaging.
type Plan struct {
	ID   string
	Paid bool
}

// DocumentID accepts one ordinary Firestore document id.
func DocumentID(id string) bool {
	return len(id) > 0 && len(id) <= 1500 && id != "." && id != ".." &&
		!strings.Contains(id, "/") && (!strings.HasPrefix(id, "__") || !strings.HasSuffix(id, "__"))
}

// ConnectionKey validates the public integration status path key.
func ConnectionKey(key string) bool {
	if len(key) > 64 || !DocumentID(key) {
		return false
	}
	for _, r := range key {
		if (r < 'a' || r > 'z') && (r < '0' || r > '9') && r != '-' && r != '_' {
			return false
		}
	}
	return true
}
