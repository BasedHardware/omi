package telemetry

import (
	"strconv"

	"github.com/BasedHardware/omi/backend-go/internal/api/telemetry/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// The structs in this file are the unit's JSON. Domain types carry no tags.

// telemetryDetail is the detail of every client-telemetry refusal.
type telemetryDetail struct {
	Code    string `json:"code"`
	Message string `json:"message"`
}

// fleetDetail is the detail of every fleet refusal: the reason and nothing else.
type fleetDetail struct {
	Code string `json:"code"`
}

type batchReceipt struct {
	SchemaVersion  int    `json:"schema_version"`
	BatchID        string `json:"batch_id"`
	AcceptedCount  int    `json:"accepted_count"`
	DuplicateCount int    `json:"duplicate_count"`
}

type okBody struct {
	OK bool `json:"ok"`
}

type purgeBody struct {
	Purged map[string]int `json:"purged"`
}

type enrollBody struct {
	Owner     string `json:"owner"`
	Channel   string `json:"channel"`
	UpdatedAt string `json:"updated_at"`
}

type fleetReceipt struct {
	SchemaVersion int  `json:"schema_version"`
	Accepted      bool `json:"accepted"`
	Clamped       bool `json:"clamped"`
}

type feedbackBody struct {
	SchemaVersion string `json:"schema_version"`
	FeedbackID    string `json:"feedback_id"`
	EventID       string `json:"event_id"`
	Created       bool   `json:"created"`
	Persisted     bool   `json:"persisted"`
}

type csatConfigBody struct {
	Enabled           bool   `json:"enabled"`
	Title             string `json:"title"`
	Body              string `json:"body"`
	ThankYouText      string `json:"thank_you_text"`
	ReferCTAText      string `json:"refer_cta_text"`
	QuestionThreshold int64  `json:"question_threshold"`
	CommentMaxScore   int64  `json:"comment_max_score"`
	Revision          int64  `json:"revision"`
}

type csatReceipt struct {
	ID      string `json:"id"`
	Created bool   `json:"created"`
}

type actionBody struct {
	Success bool   `json:"success"`
	Message string `json:"message"`
}

// telemetryError is the HTTP form of a contract refusal, without counting it.
func telemetryError(fail *rules.ContractError) *apix.Error {
	_, reason := classify(fail)
	out := &apix.Error{
		Status: fail.Status, Reason: reason, Detail: telemetryDetail{Code: fail.Code, Message: fail.Message},
	}
	if fail.RetryAfter > 0 {
		out.Header = map[string]string{"Retry-After": strconv.Itoa(fail.RetryAfter)}
	}
	return out
}

// classify is _metric_for with the request reason beside it.
func classify(fail *rules.ContractError) (IngestResult, apix.Reason) {
	switch {
	case fail.Status == 429:
		return IngestRateLimited, ReasonTelemetryRateLimited
	case fail.Status == 409:
		return IngestConflict, ReasonTelemetryConflict
	case fail.Status == 413:
		return IngestTooLarge, ReasonTelemetryTooLarge
	case fail.Code == "telemetry_query_truncated":
		return IngestTruncated, ReasonTelemetryTruncated
	case fail.Status == 503:
		return IngestUnavailable, ReasonTelemetryUnavailable
	case fail.Status == 401:
		return IngestInvalid, ReasonTelemetryOwnerRequired
	}
	return IngestInvalid, ReasonTelemetryInvalid
}

func invalidTelemetry(message string) *rules.ContractError {
	return &rules.ContractError{Status: 422, Code: "telemetry_invalid", Message: message}
}

// announcementsForApp encodes the routes an app calls. announcementList and announcementOne are for administrators.
func announcementsForApp(items []rules.Announcement) apix.Output {
	out := make([]map[string]any, 0, len(items))
	for _, item := range items {
		out = append(out, rules.AnnouncementForApp(item))
	}
	return apix.Output{Body: out}
}

func announcementList(items []rules.Announcement) apix.Output {
	out := make([]map[string]any, 0, len(items))
	for _, item := range items {
		out = append(out, rules.AnnouncementWire(item))
	}
	return apix.Output{Body: out}
}

func announcementOne(item rules.Announcement) apix.Output {
	return apix.Output{Body: rules.AnnouncementWire(item)}
}
