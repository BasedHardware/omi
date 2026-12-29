package main

import (
	"context"
	"encoding/json"
	"errors"
	"regexp"
	"strings"

	identity "google.golang.org/api/identitytoolkit/v1"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchconv"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/finalizationdocs"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/syncfinalization"
	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// No production binding. The caller must resolve the serving policy for this
// owner. An unset mode must not silently select a prompt or a default app.
type batchAuthorities struct {
	identity                                      *identity.Service
	project                                       string
	preferences                                   *redisx.Client
	shapedMode, packetMode, openLoops, ownerGuard string
}

var errBatchLookup = errors.New("batch authority unavailable")

// resolve uses the same per-conversation meeting mapping, preferred app and
// Firebase display-name precedence as Python. Failure is not an empty result.
// A missing display name needs the profile/AI fallback and remains on Python.
func (a batchAuthorities) resolve(ctx context.Context, g queue.Guarded, ref finalization.Ref) (string, error) {
	if a.identity == nil || a.preferences == nil || a.project == "" || ref.Owner == "" || ref.Owner != g.Tenant() || ref.ID == "" ||
		a.shapedMode != "on" || a.packetMode != "off" || a.openLoops != "true" || a.ownerGuard != "true" {
		return "", finalizationdocs.ErrUnsupported
	}
	if err := g.Err(); err != nil {
		return "", err
	}
	for _, key := range []string{"user:" + ref.Owner + ":preferred_app", "conversation:" + ref.ID + ":meeting_id"} {
		_, ok, err := a.preferences.Get(ctx, key)
		if err != nil {
			return "", errBatchLookup
		}
		if ok {
			return "", finalizationdocs.ErrUnsupported
		}
	}
	result, err := a.identity.Projects.Accounts_.Lookup(a.project, &identity.GoogleCloudIdentitytoolkitV1GetAccountInfoRequest{
		LocalId: []string{ref.Owner},
	}).Fields("users(localId,disabled,displayName)").Context(ctx).Do()
	if err != nil {
		return "", errBatchLookup
	}
	if result == nil || len(result.Users) != 1 || result.Users[0] == nil {
		return "", finalizationdocs.ErrUnsupported
	}
	user := result.Users[0]
	name, _, _ := strings.Cut(user.DisplayName, " ")
	if user.LocalId != ref.Owner || user.Disabled || name == "" || name == "AnonymousUser" || strings.TrimSpace(name) != name {
		return "", finalizationdocs.ErrUnsupported
	}
	return name, nil
}

// quality_text.notes_owner_rule for an unbound speaker. The oracle compares
// the complete serving messages, including this instruction, byte for byte.
const noOwnerRules = `SPEAKER GROUNDING: no transcript segment is attributed to the account owner. In the title, overview, gist and sections never write second person ("you", "your"), "the owner", "The User" or the account owner's name. Use neutral third-person or topic-led phrasing.`

func mobileNotes(user, source map[string]any, owner string, segments []json.RawMessage) (syncfinalization.TextNotes, error) {
	var notes syncfinalization.TextNotes
	if user["language"] != "en" || user["time_zone"] != "UTC" || source["language"] != "en" ||
		source["source"] != "omi" || (source["client_platform"] != "ios" && source["client_platform"] != "android") ||
		source["private_cloud_sync_enabled"] != true || source["data_protection_level"] != "standard" ||
		source["has_photos"] != nil && source["has_photos"] != false || !batchconv.NoUserCorrections(source) || len(segments) != 1 {
		return notes, finalizationdocs.ErrUnsupported
	}
	for _, k := range []string{"calendar_meeting_context", "calendar_event", "calendar_event_id", "external_data", "meeting_id", "manual_speaker_assignments", "summary_app_id", "capture_group", "smart_merge", "processing_deferred", "v3_derived", "sync_bridge_pending", "sync_merged_into", "user_kept", "manual_end", "ended_by_user", "kind", "content_kind", "audio_files", "audio_url", "photos", "app_id", "apps_results", "app_results", "screen_frames", "sync_merged_from", "transcript_corrections"} {
		if !emptyBatchField(source[k]) {
			return notes, finalizationdocs.ErrUnsupported
		}
	}
	// Keep ambiguous relevance, personal speaker evidence, custom contexts
	// and manual self-notes on Python.
	var turn struct {
		Text   string   `json:"text"`
		Start  *float64 `json:"start"`
		End    *float64 `json:"end"`
		IsUser *bool    `json:"is_user"`
	}
	var fields map[string]any
	if json.Unmarshal(segments[0], &turn) != nil || json.Unmarshal(segments[0], &fields) != nil ||
		turn.Start == nil || turn.End == nil || *turn.Start < 0 || *turn.End-*turn.Start <= 4 || *turn.End-*turn.Start >= 300 ||
		turn.IsUser == nil || *turn.IsUser || !certainKeep(turn.Text) {
		return notes, finalizationdocs.ErrUnsupported
	}
	if !unboundTurn(fields) {
		return notes, finalizationdocs.ErrUnsupported
	}
	// _proposes_task_candidates is desktop-only. On mobile neither the
	// candidate instructions nor explicit-reminder claims are admissible.
	return syncfinalization.TextNotes{Profile: syncfinalization.TextProfile, Language: "en", ResponseLanguage: "en", Timezone: "UTC",
		ProfileName: owner, WriterRules: noOwnerRules}, nil
}

func emptyBatchField(v any) bool {
	switch value := v.(type) {
	case []any:
		return len(value) == 0
	case map[string]any:
		return len(value) == 0
	default:
		return v == nil || v == false
	}
}

// Accept only unbound TranscriptSegment.model_dump defaults and the
// corresponding batch assignment metadata. Never drop an attribution.
func unboundTurn(fields map[string]any) bool {
	for key, value := range fields {
		if !unboundField(key, value, fields["speaker_identity_status"]) {
			return false
		}
	}
	return true
}

func unboundField(key string, value, status any) bool {
	switch key {
	case "text", "start", "end", "is_user", "id", "speaker_id", "speaker_id_scope", "stt_provider", "speaker":
		return true
	case "person_id", "original_text", "speaker_label_source":
		return value == nil
	case "translations":
		return emptyBatchField(value)
	case "speech_profile_processed":
		return value == true
	case "speaker_identity_status":
		return value == "unknown" || value == "no_match"
	case "speaker_match_source":
		return value == nil || status == "no_match" && (value == "batch_pyannote" || value == "batch_vendor")
	default:
		return false
	}
}

// A conservative subset of relevance_rules.deterministic_relevance. Explicit
// reminders are retained, as are >100 Latin tokens with a number (therefore
// neither filler-only nor a repeated ASR outro). Stop before the 150-word
// follow-ups rule and the agentic/meeting thresholds.
var latinToken = regexp.MustCompile(`[a-zA-Z0-9]+(?:'[a-zA-Z0-9]+)*`)

func certainKeep(text string) bool {
	words := len(strings.Fields(text))
	if words < 12 || words >= 150 || len(text) > 2000 || strings.TrimSpace(text) != text || strings.Contains(strings.ToLower(text), "omi") {
		return false
	}
	for _, c := range text {
		if c < ' ' || c > '~' {
			return false
		}
	}
	return strings.HasPrefix(strings.ToLower(text), "remind me to ") ||
		(strings.ContainsAny(text, "0123456789") && len(latinToken.FindAllStringIndex(text, 101)) > 100)
}
