// Package integrations defines the token-free integration read contract.
package integrations

import (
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
func CalendarOnboarding(connected, skipped, reauth, hasToken bool, reason *string) Onboarding {
	result := Onboarding{Connected: connected, Completed: connected || skipped,
		NeedsReconnect: reauth || connected && !hasToken, State: "not_started"}
	if reauth {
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
	CancellationPending  bool    `json:"cancellation_pending"`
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

// Window contains optional inclusive time bounds.
type Window struct {
	Start, End *time.Time
}
