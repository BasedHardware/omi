package pushd

import (
	"encoding/binary"
	"fmt"
	"strconv"
	"strings"
	"unicode/utf16"
)

// WebSocket close codes pushd sends.
const (
	CloseNormal         = 1000
	CloseGoingAway      = 1001
	CloseUnsupported    = 1003
	CloseAbnormal       = 1006
	ClosePolicy         = 1008
	CloseInternal       = 1011
	CloseServiceRestart = 1012
	CloseTryAgainLater  = 1013
)

// pyField is one key of a frame encoded the way Python's json.dumps does by default:
// ", " and ": " separators and ASCII-only strings.
type pyField struct {
	key   string
	str   string
	num   int64
	isNum bool
}

func pyObject(fields ...pyField) string {
	var b strings.Builder
	b.WriteByte('{')
	for i, f := range fields {
		if i > 0 {
			b.WriteString(", ")
		}
		b.WriteString(pyString(f.key))
		b.WriteString(": ")
		if f.isNum {
			b.WriteString(strconv.FormatInt(f.num, 10))
		} else {
			b.WriteString(pyString(f.str))
		}
	}
	b.WriteByte('}')
	return b.String()
}

// pyString matches json.dumps(ensure_ascii=True) for one string.
func pyString(s string) string {
	var b strings.Builder
	b.WriteByte('"')
	for _, r := range s {
		switch {
		case r == '"':
			b.WriteString(`\"`)
		case r == '\\':
			b.WriteString(`\\`)
		case r == '\n':
			b.WriteString(`\n`)
		case r == '\r':
			b.WriteString(`\r`)
		case r == '\t':
			b.WriteString(`\t`)
		case r == '\b':
			b.WriteString(`\b`)
		case r == '\f':
			b.WriteString(`\f`)
		case r < 0x20 || (r >= 0x7f && r <= 0xffff):
			fmt.Fprintf(&b, `\u%04x`, r)
		case r > 0xffff:
			hi, lo := utf16.EncodeRune(r)
			fmt.Fprintf(&b, `\u%04x\u%04x`, hi, lo)
		default:
			b.WriteRune(r)
		}
	}
	b.WriteByte('"')
	return b.String()
}

func frame(op Opcode, body string) []byte {
	out := make([]byte, 4, 4+len(body))
	binary.LittleEndian.PutUint32(out, uint32(op))
	return append(out, body...)
}

// AudioTimelineAckFrame is audio_timeline_ack_frame(): opcode 202 and its JSON.
func AudioTimelineAckFrame() []byte {
	return frame(OpAudioTimelineAck, pyObject(
		pyField{key: "type", str: "audio_timeline_ack"},
		pyField{key: "version", num: AudioTimelineProtocol, isNum: true},
	))
}

// RecordCloseVersion is utils/pusher_record_close.VERSION.
const RecordCloseVersion = 3

// RecordCloseResultFrame is result_frame(): opcode 206 answering a close-v2 control.
func RecordCloseResultFrame(conversationID, requestID string, phase ClosePhase, status string, watermark int64) []byte {
	return frame(OpRecordCloseResult, pyObject(
		pyField{key: "type", str: "record_close_result"},
		pyField{key: "version", num: RecordCloseVersion, isNum: true},
		pyField{key: "conversation_id", str: conversationID},
		pyField{key: "request_id", str: requestID},
		pyField{key: "phase", str: string(phase)},
		pyField{key: "status", str: status},
		pyField{key: "watermark", num: watermark, isNum: true},
	))
}

// FinalizationResultFrame wraps a finalizer's JSON result as opcode 201. Python packs the
// opcode with native order ("I"), which is little-endian on every serving architecture.
func FinalizationResultFrame(resultJSON []byte) []byte {
	return frame(OpFinalizationResult, string(resultJSON))
}

// SessionOutcome is pusher_session_outcome: normal closes succeed, an application failure
// or 1011 fails, and anything else was cancelled by the peer or the process.
func SessionOutcome(closeCode int, applicationFailed bool) string {
	switch {
	case applicationFailed || closeCode == CloseInternal:
		return "failure"
	case closeCode == CloseNormal || closeCode == CloseGoingAway:
		return "success"
	default:
		return "cancelled"
	}
}
