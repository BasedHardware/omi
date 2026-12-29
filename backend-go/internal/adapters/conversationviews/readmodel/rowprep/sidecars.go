package rowprep

import (
	"strconv"
	"strings"
	"time"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

// Speaker-grouping sidecars: utils/conversations/speaker_grouping_storage.py reveal_segments.
// Each segment may carry speaker_grouping_internal, a sealed JSON record of its grouping
// evidence. The read strips every plaintext grouping field, then restores only what a sealed,
// bound, in-budget record holds. A rejected record simply leaves the fields stripped.
const (
	sidecarField               = "speaker_grouping_internal"
	maxSidecarSegments         = 256
	maxSidecarBytes            = 64 * 1024
	maxSidecarEncodedBytes     = 96 * 1024
	maxTimingBytes             = 1024
	maxTimingUnits             = 1024
	maxTimingTotalBytes        = 256 * 1024
	maxTimingTotalEncodedBytes = 384 * 1024
	predictionTTLSeconds       = 30 * 24 * 60 * 60
)

// groupingFields are models.transcript_segment.GROUPING_INTERNAL_FIELDS.
func groupingFields() []string {
	return []string{"provider_speaker", "speaker_grouping_shadow", "speaker_grouping_shadow_expires_at", sidecarField}
}

// sidecarReveal is reveal_segments' running state over one list of segments.
type sidecarReveal struct {
	owner                      string
	codec                      crypt.Codec
	now                        float64
	total, decoded             int
	units                      []map[string]any // timing markers in the order they were accepted
	scopes                     map[string]bool
	timingBytes, timingEncoded int
}

// revealSegments is reveal_segments(segments, uid). A multipart transcript (partEnds set) is
// revealed one part at a time, each with its own limits, as Python reveals MultipartSegments;
// a segment past the last part end is left as stored.
func revealSegments(segments []any, partEnds []int, owner string, c crypt.Codec, now time.Time) {
	if len(partEnds) == 0 {
		revealPart(segments, owner, c, now)
		return
	}
	start := 0
	for _, end := range partEnds {
		end = min(max(end, start), len(segments))
		revealPart(segments[start:end], owner, c, now)
		start = end
	}
}

// revealPart is reveal_segments over one plain list of segments.
func revealPart(segments []any, owner string, c crypt.Codec, now time.Time) {
	r := sidecarReveal{owner: owner, codec: c, now: float64(now.UnixNano()) / 1e9, scopes: map[string]bool{}}
	for index, item := range segments {
		segment, ok := item.(map[string]any)
		if !ok {
			continue
		}
		sealed := segment[sidecarField]
		for _, field := range groupingFields() {
			delete(segment, field)
		}
		if sealed != nil {
			r.reveal(index, segment, sealed)
		}
	}
	members := map[string]map[string]any{}
	for _, marker := range r.units {
		parts := asMap(marker["segments"])
		for sid, label := range parts {
			fields := asMap(label) // timingUnit admitted only maps
			member := copyMap(fields)
			member["scope"] = marker["scope"]
			member["timing_store"] = marker["timing_store"]
			members[sid] = member
		}
	}
	for _, item := range segments {
		segment, ok := item.(map[string]any)
		if !ok {
			continue
		}
		if id, ok := segment["id"].(string); ok && members[id] != nil {
			segment["provider_speaker"] = copyMap(members[id])
		}
	}
}

// reveal accepts or rejects one sealed record; a rejection leaves the segment stripped.
func (r *sidecarReveal) reveal(index int, segment map[string]any, sealed any) {
	envelope, ok := sealed.(string)
	if !ok || utf8.RuneCountInString(envelope) > maxSidecarEncodedBytes {
		return
	}
	plain, err := r.codec.Open(r.owner, envelope)
	if err != nil || envelope == "" || !utf8.Valid(plain) || string(plain) == envelope {
		return // encryption.decrypt hands the ciphertext back: an "authentication" rejection
	}
	decoded, err := decodeJSON(plain)
	if err != nil {
		return
	}
	record, ok := decoded.(map[string]any)
	if !ok {
		return
	}
	if id, present := record["id"]; !present || !equal(id, segment["id"]) {
		return
	}
	if _, timed := record["timing_unit"]; timed {
		r.acceptTiming(record, len(plain), utf8.RuneCountInString(envelope))
		return
	}
	values, ok := record["values"].(map[string]any)
	if !ok {
		return
	}
	r.total += utf8.RuneCountInString(envelope)
	r.decoded += len(plain)
	if index >= maxSidecarSegments || r.total > maxSidecarEncodedBytes || r.decoded > maxSidecarBytes {
		return
	}
	expires, present := values["speaker_grouping_shadow_expires_at"]
	if !present {
		expires = int64(0)
	}
	if at, ok := number(expires); !ok || !(r.now < at && at <= r.now+predictionTTLSeconds) {
		delete(values, "speaker_grouping_shadow")
		delete(values, "speaker_grouping_shadow_expires_at")
	}
	for _, field := range groupingFields()[:3] {
		if v, present := values[field]; present {
			segment[field] = v
		}
	}
}

func (r *sidecarReveal) acceptTiming(record map[string]any, size, encoded int) {
	marker := timingUnit(record)
	if marker == nil {
		return
	}
	scope := asString(marker["scope"])
	if r.scopes[scope] || len(r.units) >= maxTimingUnits ||
		r.timingBytes+size > maxTimingTotalBytes || r.timingEncoded+encoded > maxTimingTotalEncodedBytes {
		return
	}
	r.scopes[scope] = true
	r.units = append(r.units, marker)
	r.timingBytes += size
	r.timingEncoded += encoded
}

// timingUnit is _timing_unit: the record's batch timing marker when every member is valid.
func timingUnit(record map[string]any) map[string]any {
	marker, ok := record["timing_unit"].(map[string]any)
	if !ok {
		return nil
	}
	members, ok := marker["segments"].(map[string]any)
	if !ok || len(members) == 0 {
		return nil
	}
	for sid, label := range members {
		fields, isMap := label.(map[string]any)
		if !isMap || len(fields) != 2 {
			return nil
		}
		_, hasID := fields["id"]
		_, hasProvider := fields["provider"]
		if !hasID || !hasProvider {
			return nil
		}
		provider := copyMap(fields)
		provider["scope"] = marker["scope"]
		provider["timing_store"] = marker["timing_store"]
		if !timingRecord(sid, provider) {
			return nil
		}
	}
	id, ok := record["id"].(string)
	if _, present := members[id]; !ok || !present {
		return nil
	}
	return marker
}

// timingRecord is _timing_record(...) is not None for one member's provider stamp.
func timingRecord(id string, provider map[string]any) bool {
	store := asString(provider["timing_store"])
	scope, isScope := provider["scope"].(string)
	stamp, isInt := integer(provider["id"])
	name, isName := provider["provider"].(string)
	if (store != "batch" && store != "sync") || !isScope || !strings.HasPrefix(scope, "final:batch:") ||
		scope == "final:batch:" || strings.HasPrefix(scope, "final:batch:conversation:") || !isInt ||
		(!isName && provider["provider"] != nil) {
		return false
	}
	providerJSON := "null"
	if isName {
		providerJSON = jsonString(name)
	}
	dumped := `{"id": ` + jsonString(id) + `, "values": {"provider_speaker": {"id": ` + strconv.FormatInt(stamp, 10) +
		`, "scope": ` + jsonString(scope) + `, "provider": ` + providerJSON +
		`, "timing_store": ` + jsonString(store) + `}}}`
	return len(dumped) <= maxTimingBytes
}
