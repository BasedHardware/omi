package pushd

import (
	"bytes"
	"encoding/json"
	"strconv"
	"unicode/utf8"
)

// LegacyResultProtocol is FINALIZATION_RESULT_PROTOCOL_LEGACY.
const LegacyResultProtocol = 1

// ClosePhase is the record-close v2 control phase. The set is closed.
type ClosePhase string

// Record-close phases.
const (
	ClosePrepare ClosePhase = "prepare"
	CloseCommit  ClosePhase = "commit"
	CloseAbort   ClosePhase = "abort"
)

// Process is opcode 104. With an empty ConversationID the frame is validated and ignored.
// A CloseOnly frame never starts finalization; it only answers with a 206 result.
type Process struct {
	ConversationID     string
	Language           string
	BYOKKeys           map[string]string
	FinalizationJobID  string
	DispatchGeneration *int64
	ResultProtocol     int64
	CloseOnly          bool
	RequestID          string
	Phase              ClosePhase
	Watermark          int64
}

func parseProcess(body []byte) (Process, error) {
	fields, err := object(body)
	if err != nil {
		return Process{}, err
	}
	p := Process{Language: "en", ResultProtocol: LegacyResultProtocol}
	var ok bool
	if p.ConversationID, ok = optionalString(fields["conversation_id"]); !ok {
		return Process{}, protocolError("conversation_id must be a string")
	}
	if raw, present := fields["language"]; present {
		if json.Unmarshal(raw, &p.Language) != nil || firstByte(raw) != '"' {
			return Process{}, protocolError("language must be a string")
		}
	}
	if raw := fields["byok_keys"]; !falsy(raw) {
		if p.BYOKKeys, err = parseBYOK(raw); err != nil {
			return Process{}, err
		}
	}
	if err := parseFinalizationFields(&p, fields); err != nil {
		return Process{}, err
	}
	if p.ConversationID == "" || !bytes.Equal(bytes.TrimSpace(fields["record_close_only"]), []byte("true")) {
		return p, nil
	}
	return parseCloseControl(p, fields)
}

// parseFinalizationFields reads the durable job id, dispatch generation and result
// protocol, which every opcode-104 frame validates before its conversation id is checked.
func parseFinalizationFields(p *Process, fields map[string]json.RawMessage) error {
	var ok bool
	if p.FinalizationJobID, ok = optionalString(fields["finalization_job_id"]); !ok {
		return protocolError("finalization_job_id must be a string")
	}
	if raw := fields["dispatch_generation"]; raw != nil && !isNull(raw) {
		generation, isInt := pyInt(raw)
		if !isInt {
			return protocolError("dispatch_generation must be an integer")
		}
		p.DispatchGeneration = &generation
	}
	if raw := fields["finalization_result_protocol"]; raw != nil && !isNull(raw) {
		version, isInt := pyInt(raw)
		if !isInt || version < LegacyResultProtocol {
			return protocolError("finalization_result_protocol must be a positive integer")
		}
		p.ResultProtocol = version
	}
	return nil
}

func parseCloseControl(p Process, fields map[string]json.RawMessage) (Process, error) {
	p.CloseOnly = true
	invalid := protocolError("invalid close-v2 control")
	if firstByte(fields["request_id"]) != '"' || json.Unmarshal(fields["request_id"], &p.RequestID) != nil {
		return Process{}, invalid
	}
	if n := utf8.RuneCountInString(p.RequestID); n == 0 || n > 64 {
		return Process{}, invalid
	}
	var phase string
	if firstByte(fields["phase"]) != '"' || json.Unmarshal(fields["phase"], &phase) != nil {
		return Process{}, invalid
	}
	switch ClosePhase(phase) {
	case ClosePrepare, CloseCommit, CloseAbort:
		p.Phase = ClosePhase(phase)
	default:
		return Process{}, invalid
	}
	watermark, isInt := pyInt(fields["watermark"])
	if !isInt || watermark < 0 {
		return Process{}, invalid
	}
	p.Watermark = watermark
	return p, nil
}

// parseBYOK mirrors `res.get('byok_keys') or None` for a truthy value: it must be an object
// of strings. The caller treats every falsy JSON value as no keys.
func parseBYOK(raw json.RawMessage) (map[string]string, error) {
	invalid := protocolError("byok_keys must be an object")
	if !isObject(raw) {
		return nil, invalid
	}
	var values map[string]json.RawMessage
	if json.Unmarshal(raw, &values) != nil {
		return nil, invalid
	}
	keys := make(map[string]string, len(values))
	for name, value := range values {
		var s string
		if firstByte(value) != '"' || json.Unmarshal(value, &s) != nil {
			return nil, invalid
		}
		keys[name] = s
	}
	return keys, nil
}

func falsy(raw json.RawMessage) bool {
	switch string(bytes.TrimSpace(raw)) {
	case "", "null", "false", `""`, "[]", "{}":
		return true
	}
	trimmed := bytes.TrimSpace(raw)
	if c := firstByte(trimmed); c == '-' || (c >= '0' && c <= '9') {
		f, err := strconv.ParseFloat(string(trimmed), 64)
		return err == nil && f == 0
	}
	if c := firstByte(trimmed); c == '[' || c == '{' {
		var items []json.RawMessage
		var object map[string]json.RawMessage
		return (json.Unmarshal(trimmed, &items) == nil && len(items) == 0) ||
			(json.Unmarshal(trimmed, &object) == nil && len(object) == 0)
	}
	return false
}

// pyInt accepts a JSON number that Python's json module decodes to int (no fraction or
// exponent) and that fits int64. Booleans and floats are refused, as `type(x) is int` does.
func pyInt(raw json.RawMessage) (int64, bool) {
	trimmed := bytes.TrimSpace(raw)
	if len(trimmed) == 0 || bytes.ContainsAny(trimmed, ".eE") {
		return 0, false
	}
	if c := trimmed[0]; c != '-' && (c < '0' || c > '9') {
		return 0, false
	}
	value, err := strconv.ParseInt(string(trimmed), 10, 64)
	return value, err == nil
}
