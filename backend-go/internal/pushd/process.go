package pushd

import (
	"bytes"
	"encoding/json"
	"errors"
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
	HasBYOK            bool
	External           bool
	FinalizationJobID  string
	DispatchGeneration *int64
	ResultProtocol     int64
	CloseOnly          bool
	RequestID          string
	Phase              ClosePhase
	Watermark          int64
	SourceTailDurable  bool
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
	// The sender may hold credentials. Only their presence is relevant to pushd.
	p.HasBYOK = !falsy(fields["byok_keys"])
	if p.HasBYOK {
		keys, err := object(fields["byok_keys"])
		if err != nil {
			return Process{}, protocolError("byok_keys must be an object")
		}
		for _, value := range keys {
			if firstByte(value) != '"' {
				return Process{}, protocolError("byok_keys must be an object")
			}
		}
	}
	route, _ := optionalString(fields["finalization_route"])
	p.External = route == "external"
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

// ErrUnhashablePhase mirrors the TypeError from testing a Python list or dict for set membership.
var ErrUnhashablePhase = errors.New("pushd: unhashable close phase")

func parseCloseControl(p Process, fields map[string]json.RawMessage) (Process, error) {
	p.CloseOnly = true
	invalid := protocolError("invalid close-v2 control")
	if firstByte(fields["request_id"]) != '"' || json.Unmarshal(fields["request_id"], &p.RequestID) != nil {
		return Process{}, invalid
	}
	if n := utf8.RuneCountInString(p.RequestID); n == 0 || n > 64 {
		return Process{}, invalid
	}
	if kind := firstByte(fields["phase"]); kind == '[' || kind == '{' {
		return Process{}, ErrUnhashablePhase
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
	p.SourceTailDurable = bytes.Equal(bytes.TrimSpace(fields["source_tail_durable"]), []byte("true"))
	return p, nil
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
		return len(bytes.TrimSpace(trimmed[1:len(trimmed)-1])) == 0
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
