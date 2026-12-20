package rules

import "strings"

// Feedback kinds, surfaces and target kinds (backend/models/feedback.py).
const (
	FeedbackSummary   = "summary_helpfulness"
	FeedbackRecording = "recording_quality"

	SurfaceConversationSummary = "conversation_summary"
	SurfaceRecordingQuality    = "recording_quality"

	TargetConversation = "conversation"
	TargetRecording    = "recording"

	// FeedbackCommentMax is MAX_COMMENT_LENGTH.
	FeedbackCommentMax = 1000
)

// InFeedbackKinds reports membership of MobileFeedbackKind.
func InFeedbackKinds(v string) bool { return v == FeedbackSummary || v == FeedbackRecording }

// InFeedbackReasons reports membership of MobileFeedbackReason.
func InFeedbackReasons(v string) bool { return summaryReason(v) || recordingReason(v) }

func summaryReason(v string) bool {
	switch v {
	case "summary_inaccurate", "summary_incomplete", "summary_irrelevant", "summary_wrong_context", "summary_other":
		return true
	}
	return false
}

func recordingReason(v string) bool {
	switch v {
	case "recording_missing_audio", "recording_poor_transcription", "recording_wrong_speaker",
		"recording_delayed_or_stuck", "recording_fragmented_or_duplicated", "recording_other":
		return true
	}
	return false
}

// FeedbackRequest is a field-valid mobile feedback body. Optional text is "" when absent.
type FeedbackRequest struct {
	FeedbackID         string
	Kind               string
	TargetKind         string // "", conversation or recording
	TargetID           string
	Value              int
	Reason             string
	Comment            string
	AppVersion         string
	AppBuild           string
	Platform           string
	ClientAppNamespace string
	ClientAppProfile   string
	CorrelationID      string
}

// FeedbackSurfaceCheck is the model validator _validate_reason_surface: summary feedback
// targets a conversation, and a reason belongs to its kind. It returns the Python message
// of the failure, or "".
func FeedbackSurfaceCheck(r FeedbackRequest) string {
	if r.Kind == FeedbackSummary && r.TargetKind != "" && r.TargetKind != TargetConversation {
		return "summary feedback must target a conversation"
	}
	if r.Reason == "" {
		return ""
	}
	allowed := recordingReason
	if r.Kind == FeedbackSummary {
		allowed = summaryReason
	}
	if !allowed(r.Reason) {
		return "reason '" + r.Reason + "' does not belong to " + r.Kind
	}
	return ""
}

// ConversationFacts is what the feedback route needs to know about a conversation.
type ConversationFacts struct {
	Found      bool
	Recording  bool // a recording-phase row is not a product conversation
	Deleted    bool // soft-deleted tombstone
	Provenance Provenance
}

// usable is read_product followed by the is_soft_deleted check.
func (c ConversationFacts) usable() bool { return c.Found && !c.Recording && !c.Deleted }

// BindingFacts is a recording-session binding read for the caller.
type BindingFacts struct {
	Found          bool
	ConversationID string
	// Mismatch means the document's uid or session id is not the one addressed, which
	// Python refuses to interpret.
	Mismatch bool
}

// Provenance is the model and prompt provenance copied from a conversation the backend
// already owns. Unknown fields stay empty; nothing is guessed.
type Provenance struct {
	BackendRelease string
	ModelName      string
	ModelVersion   string
	PromptName     string
	PromptCommit   string
	TraceID        string
}

// ProvenanceOf is _provenance_from_conversation: for each output the first non-empty
// candidate field of the conversation document.
func ProvenanceOf(doc map[string]any) Provenance {
	first := func(candidates ...string) string {
		for _, name := range candidates {
			if text, ok := doc[name].(string); ok && text != "" {
				return text
			}
		}
		return ""
	}
	return Provenance{
		BackendRelease: first("backend_release", "processing_backend_release"),
		ModelName:      first("model_name", "summary_model", "transcription_model"),
		ModelVersion:   first("model_version", "summary_model_version", "transcription_model_version"),
		PromptName:     first("prompt_name", "summary_prompt_name"),
		PromptCommit:   first("prompt_commit", "summary_prompt_commit"),
		TraceID:        first("trace_id", "summary_trace_id"),
	}
}

// FeedbackUsesBinding reports whether the target is first looked up as a recording
// session: every case except summary feedback and an explicit conversation target.
func FeedbackUsesBinding(r FeedbackRequest) bool {
	return r.Kind != FeedbackSummary && r.TargetKind != TargetConversation
}

// FeedbackConversationID returns the conversation to read, or an empty id when the
// recording request must be refused based on its binding alone.
func FeedbackConversationID(r FeedbackRequest, binding BindingFacts) string {
	if !FeedbackUsesBinding(r) {
		return r.TargetID
	}
	switch {
	case binding.Mismatch:
		return ""
	case binding.Found:
		return binding.ConversationID
	case r.TargetKind == "":
		return r.TargetID
	default:
		return ""
	}
}

// FeedbackTarget is the resolved target of a feedback event.
type FeedbackTarget struct {
	Kind                  string
	RelatedConversationID string
	Provenance            Provenance
}

// FeedbackRefusal is a known refusal of the feedback route: status and detail string.
type FeedbackRefusal struct {
	Status int
	Detail string
}

// ResolveFeedbackTarget decides what a feedback event points at, as the route does:
// a conversation target must be a live product conversation; a recording target is the
// caller's session binding, with the legacy fallback to a conversation id when the client
// named no target kind.
func ResolveFeedbackTarget(r FeedbackRequest, binding BindingFacts, conversation ConversationFacts) (FeedbackTarget, *FeedbackRefusal) {
	if !FeedbackUsesBinding(r) {
		if !conversation.usable() {
			return FeedbackTarget{}, &FeedbackRefusal{Status: 404, Detail: "Conversation not found"}
		}
		return FeedbackTarget{Kind: TargetConversation, RelatedConversationID: r.TargetID, Provenance: conversation.Provenance}, nil
	}
	switch {
	case binding.Mismatch:
		return FeedbackTarget{}, &FeedbackRefusal{Status: 503, Detail: "Recording ownership is temporarily unavailable"}
	case binding.Found:
		target := FeedbackTarget{Kind: TargetRecording, RelatedConversationID: binding.ConversationID}
		if conversation.usable() {
			target.Provenance = conversation.Provenance
		}
		return target, nil
	case r.TargetKind == "" && conversation.usable():
		return FeedbackTarget{Kind: TargetConversation, RelatedConversationID: r.TargetID, Provenance: conversation.Provenance}, nil
	default:
		return FeedbackTarget{}, &FeedbackRefusal{Status: 404, Detail: "Recording not found"}
	}
}

// HeaderOrPayload is _header_or_payload: the body value, else the header, trimmed and cut
// to max code points; "" when neither carries text.
func HeaderOrPayload(header, payload string, limit int) string {
	value := payload
	if value == "" {
		value = header
	}
	return PythonTruncate(strings.TrimSpace(value), limit)
}

// FeedbackRecord is one stored feedback event without its id and creation time. Empty
// optional fields are not stored.
type FeedbackRecord struct {
	UID                   string
	Surface               string
	TargetKind            string
	TargetID              string
	Value                 int
	Reason                string
	Comment               string
	Platform              string
	AppVersion            string
	FeedbackID            string
	FeedbackKind          string
	AppBuild              string
	ClientAppNamespace    string
	ClientAppProfile      string
	CorrelationID         string
	RelatedConversationID string
	Provenance            Provenance
}

// FeedbackClientHeaders are the app headers the route reads.
type FeedbackClientHeaders struct {
	Platform string
	Version  string
	Build    string
}

// BuildFeedbackRecord assembles the event the route stores. ProductAppBuild is the build
// label for the product event, which keeps "unknown" where the stored field is left out.
func BuildFeedbackRecord(uid string, r FeedbackRequest, h FeedbackClientHeaders, target FeedbackTarget) (record FeedbackRecord, productAppBuild string) {
	surface := SurfaceRecordingQuality
	if r.Kind == FeedbackSummary {
		surface = SurfaceConversationSummary
	}
	build := AppBuild(r.AppBuild, h.Build, r.AppVersion, h.Version)
	stored := build
	if stored == "unknown" {
		stored = ""
	}
	reason := r.Reason
	if !InFeedbackReasons(reason) {
		reason = ""
	}
	return FeedbackRecord{
		UID: uid, Surface: surface, TargetKind: target.Kind, TargetID: r.TargetID, Value: r.Value,
		Reason:     reason,
		Comment:    PythonTruncate(strings.TrimSpace(r.Comment), FeedbackCommentMax),
		Platform:   strings.ToLower(HeaderOrPayload(h.Platform, r.Platform, 32)),
		AppVersion: HeaderOrPayload(h.Version, r.AppVersion, 64),
		FeedbackID: r.FeedbackID, FeedbackKind: r.Kind, AppBuild: stored,
		ClientAppNamespace: r.ClientAppNamespace, ClientAppProfile: r.ClientAppProfile,
		CorrelationID: r.CorrelationID, RelatedConversationID: target.RelatedConversationID,
		Provenance: target.Provenance,
	}, build
}

// SameFeedback is the idempotency comparison: a repeat of a feedback id is the same event
// only when every immutable field matches the stored row. Provenance, correlation and the
// related conversation are not part of the identity.
func SameFeedback(stored, wanted FeedbackRecord) bool {
	return stored.UID == wanted.UID && stored.Surface == wanted.Surface && stored.TargetKind == wanted.TargetKind &&
		stored.TargetID == wanted.TargetID && stored.Value == wanted.Value && stored.FeedbackID == wanted.FeedbackID &&
		stored.Reason == wanted.Reason && stored.Comment == wanted.Comment && stored.Platform == wanted.Platform &&
		stored.AppVersion == wanted.AppVersion && stored.AppBuild == wanted.AppBuild &&
		stored.ClientAppNamespace == wanted.ClientAppNamespace && stored.ClientAppProfile == wanted.ClientAppProfile &&
		stored.FeedbackKind == wanted.FeedbackKind
}

// FeedbackEventID is _idempotent_event_id: the document id of a caller's feedback id.
func FeedbackEventID(uid, feedbackID string, digest Digest) string {
	return "mobile-feedback-" + digest([]byte(uid+":"+feedbackID))
}
