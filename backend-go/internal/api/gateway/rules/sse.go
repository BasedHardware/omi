package rules

import (
	"bytes"
	"errors"
	"strings"
)

// MaxSSEFrameBytes bounds one undelivered frame. A provider that never ends a frame is a
// fault, not a reason to buffer without limit.
const MaxSSEFrameBytes = 1024 * 1024

// ErrSSEFrame means a frame outgrew MaxSSEFrameBytes.
var ErrSSEFrame = errors.New("rules: SSE frame exceeds the decoder buffer")

// SSEEvent is one complete server-sent event.
type SSEEvent struct {
	Name string
	Data string
}

// SSEDecoder splits a byte stream into complete events. It never looks inside a payload: a
// frame ends at a blank line, whatever the data contains.
type SSEDecoder struct{ buffer []byte }

// Feed adds a chunk and returns the events it completed. A carriage return at the very end
// of a chunk is held back, because it may be the first half of a CRLF split across chunks.
func (d *SSEDecoder) Feed(chunk []byte) ([]SSEEvent, error) {
	if len(chunk) == 0 {
		return nil, nil
	}
	combined := make([]byte, 0, len(d.buffer)+len(chunk))
	combined = append(append(combined, d.buffer...), chunk...)
	held := bytes.HasSuffix(combined, []byte("\r"))
	if held {
		combined = combined[:len(combined)-1]
	}
	combined = bytes.ReplaceAll(bytes.ReplaceAll(combined, []byte("\r\n"), []byte("\n")), []byte("\r"), []byte("\n"))
	if held {
		combined = append(combined, '\r')
	}
	var events []SSEEvent
	for {
		frame, rest, found := bytes.Cut(combined, []byte("\n\n"))
		if !found {
			break
		}
		events = append(events, parseFrame(frame))
		combined = rest
	}
	d.buffer = append(d.buffer[:0:0], combined...)
	if len(d.buffer) > MaxSSEFrameBytes {
		return events, ErrSSEFrame
	}
	return events, nil
}

// asciiSpace is what Python's bytes.strip removes.
const asciiSpace = " \t\n\r\x0b\f"

func parseFrame(frame []byte) SSEEvent {
	event := SSEEvent{Name: "message"}
	var data []string
	for line := range bytes.SplitSeq(frame, []byte("\n")) {
		if rest, ok := bytes.CutPrefix(line, []byte("event:")); ok {
			event.Name = strings.ToValidUTF8(string(bytes.Trim(rest, asciiSpace)), "\ufffd")
		} else if rest, ok := bytes.CutPrefix(line, []byte("data:")); ok {
			data = append(data, strings.ToValidUTF8(string(bytes.TrimLeft(rest, asciiSpace)), "\ufffd"))
		}
	}
	if event.Name == "" {
		event.Name = "message"
	}
	event.Data = strings.Join(data, "\n")
	return event
}

// StreamEnd is how a proxied stream finished, as the handler observed it.
type StreamEnd uint8

// The stream endings.
const (
	// EndDone means the provider's terminal marker was seen.
	EndDone StreamEnd = iota + 1
	// EndEOF means the provider closed the stream without a terminal marker.
	EndEOF
	// EndProviderFault means the provider failed after output had started.
	EndProviderFault
	// EndClientGone means the caller disconnected.
	EndClientGone
	// EndEmpty means the provider stream ended before any output.
	EndEmpty
	// EndBadFrame means a frame outgrew the decoder.
	EndBadFrame
)

// StreamTerminal is the single ledger verdict for a stream. Only a stream that reached its
// terminal marker is a success, and only one that also reported usage is confirmed. Every
// other ending leaves usage indeterminate: the provider may have charged for what it sent.
func StreamTerminal(end StreamEnd, sawUsage bool, class FailureClass) (Outcome, string, UsageStatus) {
	switch end {
	case EndDone:
		if sawUsage {
			return OutcomeSuccess, "none", UsageConfirmed
		}
		return OutcomeSuccess, "none", UsageNotReported
	case EndEOF:
		return OutcomeError, "eof_before_terminal_marker", UsageIndeterminate
	case EndProviderFault:
		return OutcomeError, string(class) + "_midstream", UsageIndeterminate
	case EndClientGone:
		return OutcomeCancelled, "client_cancelled", UsageIndeterminate
	case EndEmpty:
		return OutcomeError, "empty_stream_before_output", UsageIndeterminate
	case EndBadFrame:
		return OutcomeError, "invalid_sse_frame", UsageIndeterminate
	}
	return OutcomeError, "transport_midstream", UsageIndeterminate
}
