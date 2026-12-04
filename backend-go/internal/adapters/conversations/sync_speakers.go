package conversations

import (
	"bytes"
	"crypto/sha256"
	"encoding/binary"
	"encoding/json"
	"math"
	"slices"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

const syncResolverField = "owner_recognition_diagnostics"

// SyncResolverExit records the summary and the clock readings from an actual
// capture-only resolver attempt. The observer must not affect settlement.
type SyncResolverExit struct {
	Summary map[string]any
	Begin   time.Time
	End     time.Time
}

type captureSegment struct {
	SpeakerID *int    `json:"speaker_id"`
	Speaker   string  `json:"speaker"`
	Scope     string  `json:"speaker_id_scope"`
	IsUser    bool    `json:"is_user"`
	Source    string  `json:"speaker_match_source"`
	Label     string  `json:"speaker_label_source"`
	Start     float64 `json:"start"`
	End       float64 `json:"end"`
	Provider  struct {
		Scope string `json:"scope"`
	} `json:"provider_speaker"`
}

func (s Store) stageSyncSpeakers(ref Ref, fields, row map[string]any) error {
	if s.Clock == nil || field[bool](row, "private_cloud_sync_enabled") ||
		row["manual_speaker_assignments"] != nil || field[bool](row, "manual_speaker_assignments_compressed") {
		return nil
	}
	stored := row["transcript_segments"]
	if _, offloaded := stored.(map[string]any); offloaded {
		return nil // Keep the existing object-lake authority and representation.
	}
	compressed := field[bool](row, "transcript_segments_compressed")
	if staged, ok := fields["transcript_segments"]; ok {
		stored, compressed = staged, true
	}

	began := s.Clock.Now()
	raw, err := s.decodeTranscript(ref.Owner, stored, compressed)
	if err != nil {
		return err
	}
	segments, scopes, err := captureSegments(raw)
	if err != nil {
		return err
	}

	reason, status := "empty_transcript", "absent"
	if len(segments) > 0 {
		reason = "private_cloud_disabled"
		resolution, err := captureSyncSpeakers(raw, segments)
		if err != nil {
			return err
		}
		if resolution.Status == "" {
			return nil
		}
		status = resolution.Status
		fields["speaker_resolution"] = map[string]any{
			"status": status, "version": 2, "participant_speaker_ids": resolution.Participants,
		}
		if resolution.Changed {
			if err := s.stageCaptureTranscript(ref, fields, row, raw); err != nil {
				return err
			}
		}
	} else if old := field[map[string]any](row, "speaker_resolution"); old != nil {
		status = field[string](old, "status")
	}
	ended := s.Clock.Now()
	stageSyncResolver(ref, fields, row, reason, status, len(segments), scopes, began, ended, s.ObserveSyncResolver)
	return nil
}

func captureSegments(raw []json.RawMessage) ([]captureSegment, []string, error) {
	segments := make([]captureSegment, len(raw))
	scopes := make([]string, 0, 8)
	for i, item := range raw {
		seg := &segments[i]
		if err := json.Unmarshal(item, seg); err != nil {
			return nil, nil, ErrUndecodable
		}
		if scope := resolverIdentifier(seg.Scope); scope != "" && len(scopes) < 8 && !slices.Contains(scopes, scope) {
			scopes = append(scopes, scope)
		}
	}
	return segments, scopes, nil
}

func (s Store) stageCaptureTranscript(ref Ref, fields, row map[string]any, raw []json.RawMessage) error {
	encoded, err := json.Marshal(raw)
	if err != nil {
		return err
	}
	blob, err := s.Codec.ProtectJSON(ref.Owner, encoded, row["data_protection_level"] != "standard")
	if err != nil {
		return err
	}
	fields["transcript_segments"] = blob
	fields["transcript_segments_compressed"] = true
	return nil
}

type captureResolution struct {
	Status       string
	Participants []int
	Changed      bool
}

func captureSyncSpeakers(raw []json.RawMessage, segments []captureSegment) (captureResolution, error) {
	type voice struct {
		scope string
		id    int
	}
	ownerVoices := make(map[voice]struct{})
	scopes := make(map[string]struct{})
	speech := make(map[int]float64)
	batch := false
	for _, seg := range segments {
		batch = batch || seg.batchAuthoritative()
		id := seg.id()
		if seg.IsUser && strings.HasPrefix(seg.Scope, "sync:") {
			ownerVoices[voice{seg.Scope, id}] = struct{}{}
		}
		if id != 99 { // Python's reserved Omi speaker is not a participant.
			scopes[seg.Scope] = struct{}{}
			speech[id] += max(0, seg.End-seg.Start)
		}
	}
	conflicting := len(ownerVoices) > 1
	if batch && !conflicting {
		// The stored batch resolution owns this transcript. Only a legacy
		// sync owner conflict needs capture-only abstention here.
		return captureResolution{}, nil
	}
	result := captureResolution{Status: "capture", Participants: []int{}}
	if len(scopes) > 1 {
		result.Status = "unavailable"
	} else {
		for id, seconds := range speech {
			if id >= 0 && seconds >= 10 {
				result.Participants = append(result.Participants, id)
			}
		}
		slices.Sort(result.Participants)
	}

	changed, err := updateCaptureIdentities(raw, segments, conflicting)
	result.Changed = changed
	return result, err
}

func updateCaptureIdentities(raw []json.RawMessage, segments []captureSegment, conflicting bool) (bool, error) {
	changed := false
	for i, seg := range segments {
		if seg.batchAuthoritative() {
			continue
		}
		var doc map[string]json.RawMessage
		if err := json.Unmarshal(raw[i], &doc); err != nil || doc == nil {
			return false, ErrUndecodable
		}
		if !applyCaptureIdentity(doc, seg, conflicting) {
			continue
		}
		updated, err := json.Marshal(doc)
		if err != nil {
			return false, err
		}
		raw[i], changed = updated, true
	}
	return changed, nil
}

func (s captureSegment) batchAuthoritative() bool {
	return strings.HasPrefix(s.Scope, "final:batch:") || strings.HasPrefix(s.Provider.Scope, "final:batch:")
}

func (s captureSegment) id() int {
	if s.SpeakerID != nil {
		return *s.SpeakerID
	}
	_, suffix, _ := strings.Cut(s.Speaker, "_")
	id, err := strconv.Atoi(strings.TrimSpace(suffix))
	if err != nil {
		return 0
	}
	return id
}

func applyCaptureIdentity(doc map[string]json.RawMessage, seg captureSegment, conflicting bool) bool {
	if conflicting && seg.IsUser && seg.Source == "sync_embedding" &&
		seg.Label != "manual" && seg.Label != "carried" &&
		seg.Start >= 0 && seg.End > seg.Start && !math.IsInf(seg.End, 0) {
		doc["is_user"] = json.RawMessage("false")
		doc["person_id"] = json.RawMessage("null")
		doc["speaker_identity_status"] = json.RawMessage(`"ambiguous"`)
		doc["speaker_match_source"] = json.RawMessage(`"conversation_voice"`)
		doc["speaker_label_source"] = json.RawMessage("null")
		return true
	}
	if _, exists := doc["speaker_identity_status"]; exists {
		return false
	}
	status := json.RawMessage(`"unknown"`)
	if seg.IsUser {
		status = json.RawMessage(`"user"`)
	}
	doc["speaker_identity_status"] = status
	return true
}

func stageSyncResolver(ref Ref, fields, row map[string]any, reason, status string, count int, scopes []string,
	began, ended time.Time, observe func(SyncResolverExit),
) {
	previous := field[map[string]any](row, syncResolverField)
	live := field[[]any](previous, "live")
	if len(live) > 4 {
		live = live[len(live)-4:]
	}
	if live == nil {
		live = []any{}
	}
	scope, socket := "", ""
	if len(scopes) > 0 {
		scope = scopes[0]
	}
	if len(live) > 0 {
		if last, ok := live[len(live)-1].(map[string]any); ok {
			socket = resolverIdentifier(field[string](last, "socket"))
		}
	}
	scores := field[map[string]any](row, "speaker_match_scores")
	current := map[string]any{
		"uid": resolverIdentifier(ref.Owner), "conversation": resolverIdentifier(ref.ID),
		"scope": scope, "scopes": scopes, "socket": socket, "pass": "first",
		"reason": reason, "status": status, "segments": count,
		"scores_present": 0, "elapsed_seconds": math.RoundToEven(ended.Sub(began).Seconds()*1000) / 1000,
	}
	if len(scores) > 0 {
		current["scores_present"] = 1
	}
	first := field[map[string]any](previous, "first_resolver")
	if len(first) == 0 {
		first = current
	}
	diagnostics := map[string]any{"version": 1, "live": live, "first_resolver": first, "current_resolver": current}
	// Never replace the immutable first receipt with an oversized payload.
	if encoded, err := json.Marshal(diagnostics); err == nil && len(encoded) <= 8192 {
		fields[syncResolverField] = diagnostics
	}
	if observe != nil {
		observe(SyncResolverExit{Summary: current, Begin: began, End: ended})
	}
}

func resolverIdentifier(value string) string {
	var out bytes.Buffer
	for i, r := range value {
		if i >= 128 {
			break
		}
		if (r >= 'a' && r <= 'z') || (r >= 'A' && r <= 'Z') || (r >= '0' && r <= '9') || strings.ContainsRune("_.:@/-", r) {
			out.WriteRune(r)
		} else {
			out.WriteByte('_')
		}
	}
	return out.String()
}

const ownerIdentityObservationField = "owner_identity_observation_sha256"

// StageOwnerIdentity records the observation of the revision being committed.
// The caller must already have read the conversation and its deletion fences
// inside tx, and must commit fields in the same transaction as the shard write.
func (s Store) StageOwnerIdentity(tx *docstore.Tx, ref Ref, fields, row map[string]any, stage string) error {
	if len(fields) == 0 {
		return nil
	}
	switch stage {
	case "prod", "dev", "local", "offline":
	default:
		return nil
	}
	current := func(name string) any {
		if value, staged := fields[name]; staged {
			return value
		}
		return row[name]
	}
	if current("status") != string(Completed) || current("sync_merged_into") != nil && current("sync_merged_into") != "" {
		return nil
	}
	for _, flag := range []string{"deleted", "is_deleted", "discarded", "is_locked"} {
		if value := current(flag); value != nil && value != false {
			return nil
		}
	}
	compressed, _ := current("transcript_segments_compressed").(bool)
	segments, err := s.ownerIdentitySegments(ref.Owner, current("transcript_segments"), compressed)
	if err != nil {
		return nil // An unavailable transcript cannot certify an observation.
	}
	previous := field[string](row, ownerIdentityObservationField)
	digest, amounts := ownerIdentitySnapshot(segments, previous)
	if digest == "" || digest == previous {
		return nil
	}
	key := sha256.Sum256([]byte(ref.Owner + "\x00" + ref.ID))
	shardID := binary.BigEndian.Uint32(key[:4]) % 16
	shard, err := docstore.Doc("owner_identity_availability_"+stage, strconv.Itoa(int(shardID)))
	if err != nil {
		return err
	}
	if err := tx.IncrementCounters(shard, amounts); err != nil {
		return err
	}
	fields[ownerIdentityObservationField] = digest
	return nil
}

func (s Store) ownerIdentitySegments(owner string, stored any, compressed bool) ([]map[string]any, error) {
	// Firestore lists retain the integer/double distinction needed to recognize
	// a legacy digest. The general transcript decoder round-trips through JSON.
	if list, ok := stored.([]any); ok {
		segments := make([]map[string]any, len(list))
		for i, item := range list {
			segment, ok := item.(map[string]any)
			if !ok || segment == nil {
				return nil, ErrUndecodable
			}
			segments[i] = segment
		}
		return segments, nil
	}
	raw, err := s.decodeTranscript(owner, stored, compressed)
	if err != nil {
		return nil, err
	}
	segments := make([]map[string]any, len(raw))
	for i, item := range raw {
		decoder := json.NewDecoder(bytes.NewReader(item))
		decoder.UseNumber()
		if err := decoder.Decode(&segments[i]); err != nil || segments[i] == nil {
			return nil, ErrUndecodable
		}
	}
	return segments, nil
}
