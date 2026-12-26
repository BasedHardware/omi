// Package pushd is the listen→pusher session engine: it parses the /v1/trigger/listen binary
// protocol and decides, frame by frame, what one session buffers, dispatches or refuses.
//
// It does no I/O. The binary in cmd/pushd owns the WebSocket, the clock and every adapter;
// this package holds the wire contract of backend/routers/pusher.py and its bounded queues.
package pushd

import (
	"bytes"
	"encoding/binary"
	"encoding/json"
	"errors"
	"math"
	"unicode/utf8"
)

const maxTranscriptSegments = 256
const maxTranscriptFrameBytes = 4 << 20

// Opcode is the little-endian uint32 that starts every frame. The inbound set is closed.
type Opcode uint32

// Inbound opcodes accepted from listen. Anything else is a protocol error.
const (
	OpHeartbeat      Opcode = 100
	OpAudio          Opcode = 101
	OpTranscript     Opcode = 102
	OpConversationID Opcode = 103
	OpProcess        Opcode = 104
	OpSpeakerSample  Opcode = 105
)

// Outbound opcodes sent to listen.
const (
	OpFinalizationResult Opcode = 201
	OpAudioTimelineAck   Opcode = 202
	OpAudioCustodyAck    Opcode = 203
	OpRecordCloseResult  Opcode = 206
)

// ErrProtocol marks a frame that Python rejects with ValueError, struct.error or
// UnicodeDecodeError. The session closes with 1003.
var ErrProtocol = errors.New("pushd: invalid frame")

func protocolError(reason string) error {
	return &frameError{reason: reason}
}

type frameError struct{ reason string }

func (e *frameError) Error() string        { return "pushd: invalid frame: " + e.reason }
func (e *frameError) Is(target error) bool { return target == ErrProtocol }

// Frame is one parsed inbound frame. Exactly one payload field matches Op.
type Frame struct {
	Op             Opcode
	Audio          Audio
	Transcript     Transcript
	ConversationID string
	Process        Process
	SpeakerSample  SpeakerSample
}

// Audio is opcode 101: header(4) | float64 LE start timestamp(8) | PCM16.
type Audio struct {
	Start float64
	PCM   []byte
}

// Transcript is opcode 102. Segments stay raw JSON objects: pushd forwards them, it never
// interprets them. MemoryID is empty when the frame carried null or no memory_id.
type Transcript struct {
	Segments []json.RawMessage
	MemoryID string
}

// SpeakerSample is opcode 105. Queued is false when Python's truthiness check skips it.
type SpeakerSample struct {
	PersonID       string
	ConversationID string
	SegmentIDs     []string
	Queued         bool
}

// ParseFrame validates a frame exactly as frame_header, json_object and the opcode handlers
// in backend/routers/pusher.py do. The returned slices alias data.
func ParseFrame(data []byte) (Frame, error) {
	if len(data) < 4 {
		return Frame{}, protocolError("frame header is incomplete")
	}
	op := Opcode(binary.LittleEndian.Uint32(data[:4]))
	body := data[4:]
	switch op {
	case OpHeartbeat:
		return Frame{Op: op}, nil
	case OpAudio:
		if len(data) < 12 {
			return Frame{}, protocolError("audio frame is incomplete")
		}
		start := math.Float64frombits(binary.LittleEndian.Uint64(data[4:12]))
		return Frame{Op: op, Audio: Audio{Start: start, PCM: data[12:]}}, nil
	case OpConversationID:
		if !utf8.Valid(body) {
			return Frame{}, protocolError("conversation id is not UTF-8")
		}
		return Frame{Op: op, ConversationID: string(body)}, nil
	case OpTranscript:
		t, err := parseTranscript(body)
		return Frame{Op: op, Transcript: t}, err
	case OpProcess:
		p, err := parseProcess(body)
		return Frame{Op: op, Process: p}, err
	case OpSpeakerSample:
		s, err := parseSpeakerSample(body)
		return Frame{Op: op, SpeakerSample: s}, err
	case OpFinalizationResult, OpAudioTimelineAck, OpAudioCustodyAck, OpRecordCloseResult:
		// Outbound opcodes are never valid from listen.
	}
	return Frame{}, protocolError("unknown frame type")
}

// object decodes a JSON object payload. Python decodes UTF-8 strictly first, so invalid
// UTF-8 is a protocol error here too, not a silent replacement.
func object(body []byte) (map[string]json.RawMessage, error) {
	if !utf8.Valid(body) {
		return nil, protocolError("payload is not UTF-8")
	}
	trimmed := bytes.Trim(body, " \t\r\n")
	if len(trimmed) == 0 || trimmed[0] != '{' {
		return nil, protocolError("frame payload must be an object")
	}
	var fields map[string]json.RawMessage
	if err := json.Unmarshal(trimmed, &fields); err != nil {
		return nil, protocolError("payload is not JSON")
	}
	return fields, nil
}

func parseTranscript(body []byte) (Transcript, error) {
	if len(body)+4 > maxTranscriptFrameBytes {
		return Transcript{}, protocolError("transcript frame is too large")
	}
	fields, err := object(body)
	if err != nil {
		return Transcript{}, err
	}
	var segments []json.RawMessage
	if !isArray(fields["segments"]) || json.Unmarshal(fields["segments"], &segments) != nil {
		return Transcript{}, protocolError("segments must be a list of objects")
	}
	if len(segments) > maxTranscriptSegments {
		return Transcript{}, protocolError("too many transcript segments")
	}
	for _, segment := range segments {
		if !isObject(segment) {
			return Transcript{}, protocolError("segments must be a list of objects")
		}
	}
	memoryID, ok := optionalString(fields["memory_id"])
	if !ok {
		return Transcript{}, protocolError("memory_id must be a string")
	}
	return Transcript{Segments: segments, MemoryID: memoryID}, nil
}

func parseSpeakerSample(body []byte) (SpeakerSample, error) {
	fields, err := object(body)
	if err != nil {
		return SpeakerSample{}, err
	}
	personID, ok := optionalString(fields["person_id"])
	if !ok {
		return SpeakerSample{}, protocolError("person_id must be a string")
	}
	conversationID, ok := optionalString(fields["conversation_id"])
	if !ok {
		return SpeakerSample{}, protocolError("conversation_id must be a string")
	}
	var segmentIDs []string
	if raw, present := fields["segment_ids"]; present {
		if !isArray(raw) || json.Unmarshal(raw, &segmentIDs) != nil || hasNull(raw) {
			return SpeakerSample{}, protocolError("segment_ids must be a list of strings")
		}
	}
	queued := personID != "" && conversationID != "" && len(segmentIDs) > 0
	return SpeakerSample{
		PersonID: personID, ConversationID: conversationID, SegmentIDs: segmentIDs, Queued: queued,
	}, nil
}

// optionalString accepts a missing key, null or a JSON string, like Python's
// `x is not None and not isinstance(x, str)` check.
func optionalString(raw json.RawMessage) (string, bool) {
	if raw == nil || isNull(raw) {
		return "", true
	}
	var s string
	if json.Unmarshal(raw, &s) != nil {
		return "", false
	}
	return s, true
}

func isNull(raw json.RawMessage) bool   { return bytes.Equal(bytes.TrimSpace(raw), []byte("null")) }
func isArray(raw json.RawMessage) bool  { return firstByte(raw) == '[' }
func isObject(raw json.RawMessage) bool { return firstByte(raw) == '{' }

func firstByte(raw json.RawMessage) byte {
	trimmed := bytes.TrimSpace(raw)
	if len(trimmed) == 0 {
		return 0
	}
	return trimmed[0]
}

// hasNull reports a null element: encoding/json decodes null into "" for a []string, but
// Python's isinstance(x, str) rejects None.
func hasNull(raw json.RawMessage) bool {
	var items []json.RawMessage
	if json.Unmarshal(raw, &items) != nil {
		return true
	}
	for _, item := range items {
		if isNull(item) || firstByte(item) != '"' {
			return true
		}
	}
	return false
}
