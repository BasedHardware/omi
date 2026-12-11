package rules

import (
	"bytes"
	"encoding/json"
)

const claimType = "capture_evidence_frame"

// ClientText is what a text message from the client is to the edge.
type ClientText uint8

const (
	// ClientBarrier flushes the pending batch, then forwards the text unchanged.
	ClientBarrier ClientText = iota
	// ClientClaim is a capture_evidence_frame. Hold it, replacing any unpaired claim, and attach
	// it to the next binary message, whatever that message turns out to be.
	ClientClaim
)

// ClientTexts lists every ClientText.
func ClientTexts() []ClientText { return []ClientText{ClientBarrier, ClientClaim} }

// ClassifyClientText follows receiver.py:_handle_text: a JSON object whose "type" is the
// string "capture_evidence_frame" is a claim on the next frame. A claim too long for its
// LEP1 field is a barrier instead, and Python pairs it as it does today. So is text that
// Go's JSON parser refuses but Python's accepts (NaN, Infinity): Python then sees it as text.
func ClassifyClientText(text []byte) ClientText {
	if len(text) <= MaxFrameBytes && bytes.Contains(text, []byte(claimType)) && IsCaptureClaim(text) {
		return ClientClaim
	}
	return ClientBarrier
}

// IsCaptureClaim also recognizes long claims Python has to receive as text.
func IsCaptureClaim(text []byte) bool {
	if !bytes.Contains(text, []byte(claimType)) && !bytes.ContainsRune(text, '\\') {
		return false
	}
	var fields map[string]json.RawMessage
	if json.Unmarshal(text, &fields) != nil {
		return false
	}
	var kind string
	if raw, ok := fields["type"]; !ok || json.Unmarshal(raw, &kind) != nil || kind != claimType {
		return false
	}
	return true
}
