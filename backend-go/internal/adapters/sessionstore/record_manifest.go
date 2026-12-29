package sessionstore

import (
	"slices"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/session"
	"github.com/BasedHardware/omi/backend-go/internal/session/rules"
)

// Record chunks must be covered by a seal. Finish must name such a seal.
func validateRecord(kind session.Kind, details session.UploadDetails, chunks []session.Chunk) error {
	if kind == session.ExternalUpload {
		if len(details.RecordRanges) != 0 || details.Finish != nil {
			return session.ErrRecordExternal
		}
		return nil
	}
	if _, ok := rules.MergeRanges(nil, details.RecordRanges); !ok || len(details.RecordRanges) == 0 {
		return session.ErrRecordRanges
	}
	if f := details.Finish; f != nil && (kind != session.NativeRecord || !f.Valid() ||
		!slices.ContainsFunc(details.RecordRanges, func(r session.RecordRange) bool { return r.Revision == f.UploadRevision })) {
		return session.ErrRecordFinish
	}
	if kind == session.NativeRecord && len(details.Keys) > 0 && !completeKeys(details.Keys, chunks) {
		return session.ErrRecordManifestKey
	}
	for _, c := range chunks {
		if len(details.RecordRanges) > 0 && !rules.Covered(details.RecordRanges, c.CaptureStart, c.CaptureEnd) {
			return session.ErrRecordCoverage
		}
	}
	return nil
}

// publishDue applies the debounce, except that a finished recording whose
// compute drained publishes at once.
func publishDue(now time.Time, row session.Session) bool {
	// Quiet time is not evidence of a complete native manifest.
	if row.IncompleteRecord {
		return false
	}
	return rules.Publish(now, row.DirtySince, row.LastResultAt, row.Finish != nil, row.Drained).Due
}

// Preserve legacy incremental publication. A direct multi-piece recording
// cannot flush until every bound part has a successful settlement.
const incompleteRecord = `CASE WHEN s.kind='native_record' AND jsonb_array_length(s.record_ranges)>1
 THEN EXISTS (SELECT FROM session_chunks part WHERE part.uid=s.uid AND part.session_id=s.session_id
 AND part.metadata ? 'retained_record') AND NOT (` + allReplaced + `) ELSE false END`

// Once a retained upload has exhausted compute with a failed part, none of
// its dirty siblings can publish. Return the whole handle for the existing
// failed-record handback rather than waiting for an impossible flush.
const failedRecord = `EXISTS (SELECT FROM c part WHERE part.uid=$1 AND part.kind='native_record'
 AND part.metadata ? 'retained_record' AND part.state='failed')
 AND NOT EXISTS (SELECT FROM c part WHERE part.uid=$1 AND part.state IN ('pending','reserved'))`

func completeKeys(keys []session.IdempotencyKey, chunks []session.Chunk) bool {
	if len(keys) != len(chunks) {
		return false
	}
	seen := make(map[session.IdempotencyKey]bool, len(keys))
	for _, c := range chunks {
		seen[c.Key] = true
	}
	for _, key := range keys {
		if !seen[key] {
			return false
		}
		delete(seen, key)
	}
	return true
}
