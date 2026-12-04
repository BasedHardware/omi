package batchcompare

import (
	"bytes"
	"encoding/hex"
	"encoding/json"
	"errors"
	"slices"
	"strconv"
	"strings"
	"time"
)

// ErrInvalidRecord identifies a malformed or unsupported decision record.
var ErrInvalidRecord = errors.New("invalid batch-decision/v1 record")

type boundarySpec struct {
	subject, dispositions, issued, durations string
	shared                                   string
}

func boundary(name string) boundarySpec {
	switch name {
	case "intake":
		return boundarySpec{"upload", "accepted cache_hit busy unavailable refused_422 retry_503", "job", "", "sibling_count:n ledger_outcome:s"}
	case "admission":
		return boundarySpec{"unit", "enqueued alias held_unfunded dropped_silent refused prepared pinned activated", "job", "",
			"kind:s priority:s privacy_generation:n route:s own_key:b duration:d order_key:s"}
	case "lease":
		return boundarySpec{"unit", "leased claimed renewed refused busy expired observed", "lease", "lease_s", "attempt:n priority:s"}
	case "complete":
		return boundarySpec{"unit", "result_ready replay_same refused_stale", "lease result", "", "outcome:s language_receipt_present:b"}
	case "retry":
		return boundarySpec{"unit", "retry_scheduled requeued refused_stale expired observed", "lease", "retry_delay_s", "cause:s attempt:n held:b"}
	case "quarantine", "dead_letter":
		return boundarySpec{"unit", "held quarantined dead_lettered requeued refused_stale observed", "lease", "retry_delay_s", "cause:s attempt:n held:b"}
	case "recovery":
		return boundarySpec{"unit", "prepared started running recovered failed_held refused_stale requeued observed", "intent lease", "",
			"intent_state:s service:s"}
	case "merge_commit":
		return boundarySpec{"unit", "committed observed", "", "head_wait_s", "log_sequence:n predecessor:? watermark:s late:b"}
	case "projection_assign", "projection_part", "projection_hold":
		return boundarySpec{"unit", "assigned appended complete held replay_same refused observed", "outbox", "due_delay_s",
			"part_ids:a hold_reason:s"}
	case "followup_ready", "upload_complete", "usage_commit":
		return boundarySpec{"upload", "ready completed committed held replay_same refused observed", "", "",
			"completion_state:s charged_s:d erased_siblings:n"}
	case "status_view":
		return boundarySpec{"upload", "accepted pending processing held failed completed erased unavailable not_found retry_503 observed",
			"job", "poll_after_s", "status:s poll_class:s"}
	case "privacy_refusal":
		return boundarySpec{"owner unit", "refused observed", "", "", "generation:n scope:s"}
	case "purge":
		return boundarySpec{"owner unit", "purged erased observed", "outbox", "", "generation:n scope:s part_ids:a"}
	case "retention_delete":
		return boundarySpec{"unit", "deleted skipped refused observed", "", "after_s", "object_class:s generation_relation:s"}
	case "allowance_hold", "allowance_release", "expire":
		return boundarySpec{"unit", "held_unfunded released expired_unfunded refused observed", "allowance", "", "generation:n release_index:n"}
	case "record_seal", "wal_handoff":
		return boundarySpec{"upload", "sealed handed_off refused busy replay_same observed", "run_lease", "",
			"cause:s file_count:n bounds_verdict:s partition:s"}
	default:
		return boundarySpec{}
	}
}

// These reasons describe contract outcomes or the narrowly named internal
// behaviors that the registry may propose. Arbitrary product text lives outside
// the wire contract.
func reasonNames() string {
	return "retryable expired stale privacy revoked erased unfunded exhausted empty silence invalid busy unavailable " +
		"conflict retention wrong_generation record_barrier outbox_rearm scheduler_reseed scheduler_repair " +
		"lease_expiry_sweep recovery_discovery ready_scan merge_scan parked_sweep " +
		"projection_discovery projection_repair chain_repair admission_prepare admission_pin " +
		"purge_rescan contention_retry privacy_cache route_split_allowance unit_sizing proven_silence"
}

func oneOf(list, value string) bool {
	return value != "" && strings.Contains(" "+list+" ", " "+value+" ") && !strings.Contains(value, " ")
}

func validHex(value string, size int) bool {
	if len(value) != size || strings.ToLower(value) != value {
		return false
	}
	_, err := hex.DecodeString(value)
	return err == nil
}

func validInstant(value string) bool {
	_, err := time.Parse(time.RFC3339Nano, value)
	return err == nil
}

func validSeconds(value string) bool {
	whole, fraction, ok := strings.Cut(value, ".")
	if !ok || len(fraction) != 3 || len(whole) == 0 || (len(whole) > 1 && whole[0] == '0') {
		return false
	}
	for _, digit := range whole + fraction {
		if digit < '0' || digit > '9' {
			return false
		}
	}
	_, err := strconv.ParseInt(whole+fraction, 10, 64)
	return err == nil
}

func validEnvelope(envelope Envelope) bool {
	switch envelope.Side {
	case "python":
		if !oneOf("py-store-tap py-observer", envelope.Emitter) || !oneOf("py-firestore py-postgres", envelope.Route) {
			return false
		}
	case "go":
		if !oneOf("go-batchunit go-batch "+GoReplayEmitter, envelope.Emitter) || !oneOf("go-all go-sched-py-workers", envelope.Route) {
			return false
		}
	default:
		return false
	}
	return envelope.Case != "" && validHex(envelope.ImplSHA, 40) && validHex(envelope.PolicyDigest, 64) && validInstant(envelope.EmittedAt)
}

// Decode validates one complete record and preserves arbitrary-size integer
// leaves for comparison. JSON object keys are case-sensitive and unique.
func Decode(raw []byte) (Record, error) {
	node, err := parseJSON(raw)
	if err != nil {
		return Record{}, ErrInvalidRecord
	}
	object, ok := node.(map[string]any)
	if !ok || !validShape(object) {
		return Record{}, ErrInvalidRecord
	}
	var record Record
	decoder := json.NewDecoder(bytes.NewReader(raw))
	decoder.UseNumber()
	decoder.DisallowUnknownFields()
	if err := decoder.Decode(&record); err != nil || !validRecord(record, object) {
		return Record{}, ErrInvalidRecord
	}
	return record, nil
}

func recordJSON(record Record) ([]byte, error) {
	data, err := json.Marshal(record)
	if err != nil {
		return nil, ErrInvalidRecord
	}
	if _, err := Decode(data); err != nil {
		return nil, err
	}
	return data, nil
}

func shape(node any, fields string) bool {
	object, ok := node.(map[string]any)
	keys := strings.Fields(fields)
	if !ok || len(object) != len(keys) {
		return false
	}
	for _, key := range keys {
		if _, ok := object[key]; !ok {
			return false
		}
	}
	return true
}

func validShape(object map[string]any) bool {
	if !shape(object, "schema envelope key disposition reason shared issued duration instant digest edit external evidence") ||
		!shape(object["envelope"], "side emitter route impl_sha policy_digest case emitted_at") ||
		!shape(object["key"], "owner subject boundary seq") {
		return false
	}
	key, ok := object["key"].(map[string]any)
	if !ok || !shape(key["subject"], "kind id") {
		return false
	}
	if object["edit"] != nil && !validEditShape(object["edit"]) {
		return false
	}
	external, ok := object["external"].([]any)
	if !ok {
		return false
	}
	return slices.IndexFunc(external, func(value any) bool {
		return !validExternalShape(value)
	}) < 0
}

func validEditShape(node any) bool {
	if !shape(node, "conversation op units parts fields_set status_values transcript speech_s") {
		return false
	}
	object, ok := node.(map[string]any)
	return ok && validLeaf("a", object["units"]) && validLeaf("a", object["parts"]) &&
		validLeaf("a", object["fields_set"]) && validLeaf("a", object["status_values"]) && isString(object["transcript"])
}

func isString(value any) bool {
	_, ok := value.(string)
	return ok
}

func validExternalShape(node any) bool {
	if !shape(node, "op service identity audio_s interval target") {
		return false
	}
	object, ok := node.(map[string]any)
	return ok && isString(object["target"]) && (object["interval"] == nil || validLeaf("a", object["interval"]))
}

func validRecord(record Record, object map[string]any) bool {
	spec := boundary(record.Key.Boundary)
	if record.Schema != Schema || !validEnvelope(record.Envelope) || record.Key.Owner == "" ||
		record.Key.Subject.ID == "" || !oneOf(spec.subject, record.Key.Subject.Kind) ||
		!oneOf(spec.dispositions, record.Disposition) || record.Key.Seq > 1<<53-1 {
		return false
	}
	if record.Reason != nil && !oneOf(reasonNames(), *record.Reason) {
		return false
	}
	return validShared(record.Shared, spec) && validBags(record, object, spec) &&
		validEdit(record.Edit) && validExternalList(record.External) && validEvidence(record.Evidence)
}

func validBags(record Record, object map[string]any, spec boundarySpec) bool {
	for _, name := range []string{"shared", "issued", "duration", "instant", "digest", "evidence"} {
		if _, ok := object[name].(map[string]any); !ok {
			return false
		}
	}
	for key, value := range record.Issued {
		if _, ok := tokenValue(value); !oneOf(spec.issued, key) || !ok {
			return false
		}
	}
	return validateStrings(object["duration"], spec.durations, validSeconds) &&
		validateStrings(object["instant"], "capture_at issued_at expires_at due_at started_at finished_at", validInstant) &&
		validateStrings(object["digest"], "result transcript input audio speech content receipt policy", func(value string) bool {
			return validHex(value, 64)
		})
}

func validateStrings(node any, allowed string, valid func(string) bool) bool {
	object, ok := node.(map[string]any)
	if !ok {
		return false
	}
	for key, value := range object {
		value, ok := value.(string)
		if !ok || !oneOf(allowed, key) || !valid(value) {
			return false
		}
	}
	return true
}

func sharedType(spec boundarySpec, key string) string {
	for field := range strings.FieldsSeq(spec.shared + " measured_s:d checkpoint:s") {
		if name, kind, _ := strings.Cut(field, ":"); key == name {
			return kind
		}
	}
	return ""
}

func validShared(shared map[string]any, spec boundarySpec) bool {
	for key, value := range shared {
		if !validLeaf(sharedType(spec, key), value) {
			return false
		}
	}
	return true
}

func validLeaf(kind string, value any) bool {
	switch kind {
	case "b":
		_, ok := value.(bool)
		return ok
	case "n":
		num, ok := value.(json.Number)
		return ok && decimalInteger(num.String())
	case "?":
		return value == nil || validLeaf("s", value)
	case "a":
		values, ok := value.([]any)
		return ok && slices.IndexFunc(values, func(value any) bool { return !validLeaf("s", value) }) < 0
	case "s", "d":
		text, ok := value.(string)
		return ok && text != "" && (kind == "s" || validSeconds(text))
	default:
		return false
	}
}

func decimalInteger(value string) bool {
	return value != "" && (len(value) == 1 || value[0] != '0') && strings.IndexFunc(value, func(r rune) bool {
		return r < '0' || r > '9'
	}) < 0
}

func tokenValue(value any) (string, bool) {
	switch value := value.(type) {
	case string:
		return "s:" + value, value != ""
	case json.Number:
		return "n:" + value.String(), decimalInteger(value.String())
	default:
		return "", false
	}
}

func validEdit(edit *Edit) bool {
	if edit == nil {
		return true
	}
	return edit.Conversation != "" && oneOf("assign append_parts complete hold", edit.Op) &&
		edit.Units != nil && edit.Parts != nil && edit.FieldsSet != nil && edit.StatusValues != nil &&
		(edit.Transcript == "" || validHex(edit.Transcript, 64)) && validSeconds(edit.SpeechS)
}

func validExternalList(external []External) bool {
	for _, call := range external {
		if !validExternal(call) {
			return false
		}
	}
	return true
}

func validExternal(call External) bool {
	if !oneOf("stt_submit stt_recover llm_call gpu_admit recovery_task object_write object_delete usage_ledger enrichment_wake notify", call.Op) ||
		call.Service == "" || !validSeconds(call.AudioS) {
		return false
	}
	if _, ok := tokenValue(call.Identity); !ok {
		return false
	}
	if call.Interval == nil {
		return true
	}
	return len(call.Interval) == 2 && validSeconds(call.Interval[0]) && validSeconds(call.Interval[1]) &&
		secondMillis(call.Interval[0]) <= secondMillis(call.Interval[1])
}

func secondMillis(seconds string) int64 {
	value, err := strconv.ParseInt(strings.ReplaceAll(seconds, ".", ""), 10, 64)
	if err != nil {
		return 0
	}
	return value
}

func validEvidence(evidence map[string]any) bool {
	for name, value := range evidence {
		if !validEvidenceLeaf(name, value) {
			return false
		}
	}
	return true
}

func validEvidenceLeaf(name string, value any) bool {
	switch name {
	case "python", "go":
		_, ok := value.(map[string]any)
		return ok
	case "clock_mode":
		text, ok := value.(string)
		return ok && oneOf("virtual relational", text)
	case "unattributed_writes":
		number, ok := value.(json.Number)
		_, err := strconv.Atoi(number.String())
		return ok && err == nil && decimalInteger(number.String())
	case "provenance":
		return shape(value, "engine handoff complete") && validProvenance(value)
	default:
		return false
	}
}

func validProvenance(value any) bool {
	bag, ok := value.(map[string]any)
	if !ok {
		return false
	}
	return (bag["engine"] == "go" || bag["engine"] == "python") &&
		validLeaf("s", bag["handoff"]) && validLeaf("b", bag["complete"])
}
