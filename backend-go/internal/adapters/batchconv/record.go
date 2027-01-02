package batchconv

import (
	"context"
	"errors"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// ErrRecordRollover reports a record replacement whose plan needs more than
// the single target update: a size rollover or an extra row. The record
// mode publishes nothing and the caller keeps the unit on the Python path.
var ErrRecordRollover = errors.New("batchconv: record replacement needs a rollover")

// maxRecordReadRounds bounds witness rounds. Speech reads the incoming anchor
// and the target with their tombstones in one round; a redirect adds one.
const maxRecordReadRounds = 4

// clientProcessingField is PROJECTION_FAMILY_FIELDS (models/client_processing.py:48),
// cleared by every transcript-changing projection (conversations.py:4883-4894).
const clientProcessingField = "client_processing"

// RecordBinding is the frozen binding of a provisional-record unit
// (projection.py:1176-1183). External-upload callers never construct one.
type RecordBinding struct {
	TargetID        string
	SegmentIDs      []string
	Native, Partial bool
}

// RecordUnit is one sealed unit that replaces part of a provisional record.
// TerminalEmptyOutcome is the validated empty-result outcome of a unit that
// has no speech; leave it empty when any speech was masked (projection.py:1001-1004).
type RecordUnit struct {
	CaptureAt, Duration  float64
	TerminalEmptyOutcome string
}

// RecordSpan derives the replacement interval and its flags from the binding.
// Only a single-unit, non-partial native record may honor a manual End, and
// only a partial record preserves existing text.
func RecordSpan(b RecordBinding, u RecordUnit) rules.AssignmentReplacement {
	span := rules.AssignmentReplacement{Start: u.CaptureAt, End: u.CaptureAt + u.Duration}
	if u.TerminalEmptyOutcome != "" {
		span.TerminalEmptyOutcome = u.TerminalEmptyOutcome
		return span
	}
	span.PreserveExisting = b.Partial
	span.WholeNativeRecord = b.Native && !b.Partial && len(b.SegmentIDs) == 1
	return span
}

// RecordSilenceIncoming is the empty incoming row of a terminal-empty unit
// (projection.py:989-996). It targets the record by ID.
func RecordSilenceIncoming(b RecordBinding, u RecordUnit, protection string) rules.AssignmentRow {
	return rules.AssignmentRow{
		"id": b.TargetID, "started_at": partTime(u.CaptureAt), "finished_at": partTime(u.CaptureAt + u.Duration),
		"transcript_segments": []any{}, "data_protection_level": protection,
	}
}

// RecordPlanInput is one decoded part of a record unit. Incoming is the
// record-origin row from rules.BuildAssignmentIncoming, or RecordSilenceIncoming.
type RecordPlanInput struct {
	OwnerID        string
	Binding        RecordBinding
	Span           rules.AssignmentReplacement
	Incoming       rules.AssignmentRow
	Now, ArrivalAt time.Time
	Policy         rules.AssignmentPolicy
	// Redrive rechecks the target lifecycle in this transaction (assignment.py:346-360).
	Redrive bool
	FullIDs []string
	// StoredBytes estimates the protected stored size, as in rules.AssignmentInput.
	StoredBytes func(path string, current rules.AssignmentRow, write rules.AssignmentWrite) int
}

// recordReader supplies decoded owner-relative documents (nil for a witnessed
// absence) and the restore obligation reread.
type recordReader struct {
	target     map[string]any
	parts      *storedParts
	document   func(path string) (rules.AssignmentRow, error)
	obligation func() (bool, error)
}

// planRecord runs the assignment rules in record-replacement mode, reading
// exactly the documents the rules witness. The obligation is read only when
// the target is discarded, matching assignment.py:366.
func planRecord(in RecordPlanInput, read recordReader) (rules.AssignmentPlan, error) {
	if in.Binding.TargetID == "" {
		return rules.AssignmentPlan{}, rules.AssignmentError("record_target_missing")
	}
	policy := in.Policy
	// A record-origin unit with a target must find that persisted row (projection.py:1184-1185).
	policy.RequireLiveTarget, policy.RedriveTarget = true, in.Redrive
	span := in.Span
	rows := map[string]rules.AssignmentRow{}
	consulted := false
	for round := 0; ; round++ {
		target := rows["conversations/"+in.Binding.TargetID]
		if !consulted && truthy(target["discarded"]) {
			consulted = true
			if read.obligation == nil {
				return rules.AssignmentPlan{}, rules.AssignmentError("record_obligation_missing")
			}
			restore, err := read.obligation()
			if err != nil {
				return rules.AssignmentPlan{}, err
			}
			span.RestorePending = restore
		}
		replacement := span
		plan, err := rules.PlanAssignment(rules.AssignmentInput{
			OwnerID: in.OwnerID, Incoming: in.Incoming, Rows: rows, TargetID: in.Binding.TargetID,
			Now: in.Now, ArrivalAt: in.ArrivalAt, Policy: policy, Replacement: &replacement, FullIDs: in.FullIDs,
			StoredBytes: in.StoredBytes, RequireReadWitnesses: true, UUIDv5URL: urlUUID,
		})
		if len(plan.PointReads) == 0 {
			return plan, err
		}
		if round == maxRecordReadRounds {
			return rules.AssignmentPlan{}, ErrPlan
		}
		for _, path := range plan.PointReads {
			row, readErr := read.document(path)
			if readErr != nil {
				return rules.AssignmentPlan{}, readErr
			}
			rows[path] = row
		}
	}
}

// RecordRequest replaces one part of a provisional record in one transaction.
type RecordRequest struct {
	Plan            RecordPlanInput
	sessionRevision int64
	completion      *recordCompletion
	// Obligation is the registration job document (collection, ID) reread when
	// the target is discarded (conversations.py:6208-6212). Required whenever
	// the target is discarded; an omitted obligation fails closed.
	Obligation []string
}

// ReplaceRecord applies live_projection.py:27-175 through the common
// assignment body under the owner's deletion fence. It reads what Python
// reads (the incoming anchor, the target, their tombstones and, for a
// discarded target only, the obligation) and writes one target update.
func (s SessionWriter) ReplaceRecord(ctx context.Context, a queue.Admitting, req RecordRequest) (rules.AssignmentPlan, error) {
	if err := a.Err(); err != nil {
		return rules.AssignmentPlan{}, err
	}
	owner := a.Tenant()
	if owner != req.Plan.OwnerID {
		return rules.AssignmentPlan{}, docstore.ErrOwnerMismatch
	}
	const path = "record"
	var plan rules.AssignmentPlan
	err := s.tx(ctx, a, path, func(tx *docstore.Tx) error {
		if req.completion != nil {
			req.completion.promoted = false
		}
		reader := s.newRecordReader(tx, path, owner, req.Obligation, req.Plan.Binding)
		var planErr error
		plan, planErr = planRecord(req.Plan, *reader)
		if planErr != nil || plan.RepeatOnly || len(plan.Changes) == 0 {
			return planErr
		}
		target := req.Plan.Binding.TargetID
		write, err := req.targetWrite(&plan, reader.target, *reader)
		if err != nil || plan.RepeatOnly {
			return err
		}
		fields, err := s.recordFields(owner, reader.target, write.Fields, reader.parts != nil)
		if err != nil {
			return err
		}
		ref, err := docstore.Doc("users", owner, "conversations", target)
		if err != nil {
			return err
		}
		stage, err := s.partition(owner, target, reader.target, reader.parts, fields)
		if err != nil {
			return err
		}
		s.count(path, "write", 1)
		if err = tx.Update(ref, fields); err != nil {
			return err
		}
		return stage(tx)
	})
	if errors.Is(err, docstore.ErrMissing) {
		return rules.AssignmentPlan{}, rules.AssignmentError("record_target_missing")
	}
	return plan, err
}

func (s SessionWriter) newRecordReader(tx *docstore.Tx, path, owner string, obligation []string, binding RecordBinding) *recordReader {
	reader := &recordReader{}
	reader.document = func(relative string) (rules.AssignmentRow, error) {
		parts, err := recordDocument(relative)
		if err != nil {
			return nil, err
		}
		ref, err := docstore.Doc("users", owner, parts...)
		if err != nil {
			return nil, err
		}
		var row map[string]any
		found, err := s.read(tx, path, ref, &row)
		if err != nil || !found {
			return nil, err
		}
		if parts[0] != "conversations" {
			return row, nil
		}
		if parts[1] != binding.TargetID {
			return decode(s.Codec, owner, row)
		}
		reader.target, reader.parts, err = s.readRecordTarget(tx, owner, binding, row)
		if err != nil {
			return nil, err
		}
		return decode(s.Codec, owner, reader.target)
	}
	if len(obligation) == 2 {
		reader.obligation = func() (bool, error) {
			ref, err := docstore.Doc(obligation[0], obligation[1])
			if err != nil {
				return false, err
			}
			var job map[string]any
			if _, err := s.read(tx, path, ref, &job); err != nil {
				return false, err
			}
			// config/record_audio.py:17-19: only a restore registration fences revival.
			return value[string](job, "registration_origin") == "restore", nil
		}
	}
	return reader
}

// Check the target before opening its transcript. A retired row needs only
// its lifecycle fields, even if its parts are already gone.
func (s SessionWriter) readRecordTarget(tx *docstore.Tx, owner string, binding RecordBinding, row map[string]any) (map[string]any, *storedParts, error) {
	if binding.Native && session.RetainedCapture(row) {
		return nil, nil, session.ErrRetained
	}
	if truthy(row["deleted"]) {
		return row, nil, nil
	}
	return s.readParts(tx, owner, binding.TargetID, row)
}

// recordDocument splits a witnessed owner-relative path. Only a size rollover
// reads the assignment index, and record mode refuses a rollover.
func recordDocument(relative string) ([]string, error) {
	parts := strings.Split(relative, "/")
	switch {
	case len(parts) == 2 && parts[0] == "sync_assignment":
		return nil, ErrRecordRollover
	case len(parts) != 2 || (parts[0] != "conversations" && parts[0] != "deleted_conversations"):
		return nil, ErrPlan
	}
	return parts, nil
}

// recordFields encodes the changed top-level fields of the planned row with
// the storage protection policy and clears the client projection. Like the
// Python update, unchanged and absent fields are left as stored.
func (s SessionWriter) recordFields(owner string, stored, planned map[string]any, inParts bool) (map[string]any, error) {
	logical, err := decode(s.Codec, owner, stored)
	if err != nil {
		return nil, err
	}
	fields := map[string]any{}
	for key, next := range planned {
		normalized := wireValue(next)
		if previous, ok := logical[key]; !ok || !wireValuesEqual(previous, normalized) {
			fields[key] = normalized
		}
	}
	fields["data_protection_level"] = value[string](logical, "data_protection_level")
	_, transcriptChanged := fields[transcriptField]
	if transcriptChanged { // Before the words are encrypted below.
		announceNewWords(fields, stored, value[[]any](logical, transcriptField), value[[]any](fields, transcriptField))
	}
	r := encoder{codec: s.Codec, owner: owner, now: s.Clock.Now(), summaryLane: "batch", sidecarsPerPart: inParts}
	remove, err := r.protect(fields, stored)
	if err != nil {
		return nil, err
	}
	for _, field := range remove {
		fields[field] = nil
	}
	if transcriptChanged {
		fields["home_list_transcript"] = nil
		fields["home_list_transcript_source_version"] = nil
	}
	fields[clientProcessingField] = docstore.DeleteField
	omitUnchangedAuthority(fields, stored)
	return fields, nil
}

// wireValue converts typed rule slices (such as []rules.AssignmentRow) into
// the []any / map[string]any shapes that decode() and protect() expect.
func wireValue(value any) any {
	switch v := value.(type) {
	case []map[string]any:
		out := make([]any, len(v))
		for i, item := range v {
			out[i] = wireValue(item)
		}
		return out
	case map[string]any:
		out := make(map[string]any, len(v))
		for key, item := range v {
			out[key] = wireValue(item)
		}
		return out
	case []any:
		out := make([]any, len(v))
		for i, item := range v {
			out[i] = wireValue(item)
		}
		return out
	default:
		return value
	}
}

func wireValuesEqual(a, b any) bool {
	if a == nil || b == nil {
		return a == nil && b == nil
	}
	switch x := a.(type) {
	case bool:
		y, ok := b.(bool)
		return ok && x == y
	case string:
		y, ok := b.(string)
		return ok && x == y
	case int:
		y, ok := b.(int)
		return ok && x == y
	case int64:
		y, ok := b.(int64)
		return ok && x == y
	case float64:
		y, ok := b.(float64)
		return ok && x == y
	case time.Time:
		y, ok := b.(time.Time)
		return ok && x.Equal(y)
	case []any:
		y, ok := b.([]any)
		return ok && wireSlicesEqual(x, y)
	case map[string]any:
		y, ok := b.(map[string]any)
		return ok && wireMapsEqual(x, y)
	default:
		return false
	}
}

func wireSlicesEqual(a, b []any) bool {
	if len(a) != len(b) {
		return false
	}
	for i := range a {
		if !wireValuesEqual(a[i], b[i]) {
			return false
		}
	}
	return true
}

func wireMapsEqual(a, b map[string]any) bool {
	if len(a) != len(b) {
		return false
	}
	for key, av := range a {
		bv, exists := b[key]
		if !exists || !wireValuesEqual(av, bv) {
			return false
		}
	}
	return true
}
