package pushd

import (
	"bytes"
	"encoding/json"
	"fmt"
	"unicode/utf16"
)

// FinalizationReply leaves the durable job with Python. A missing job ID
// or generation uses the same rejection as Python's inline finalizer.
func FinalizationReply(p Process, status string) []byte {
	var buf bytes.Buffer
	encoder := json.NewEncoder(&buf)
	encoder.SetEscapeHTML(false)
	if err := encoder.Encode(p.ConversationID); err != nil {
		return nil
	}

	var body bytes.Buffer
	body.WriteString(`{"conversation_id": `)
	// Python json.dumps defaults to ensure_ascii=True and uses surrogate pairs
	// for non-BMP code points. Keep the original opcode-201 wire encoding.
	for _, r := range string(bytes.TrimSuffix(buf.Bytes(), []byte("\n"))) {
		switch {
		case r < 0x7f:
			body.WriteRune(r)
		case r <= 0xffff:
			fmt.Fprintf(&body, `\u%04x`, r)
		default:
			hi, lo := utf16.EncodeRune(r)
			fmt.Fprintf(&body, `\u%04x\u%04x`, hi, lo)
		}
	}
	switch {
	case p.FinalizationJobID == "" || p.DispatchGeneration == nil:
		body.WriteString(`, "error": "durable_job_required"}`)
	case status == "completed":
		body.WriteString(`, "success": true}`)
	case status == "fenced":
		body.WriteString(`, "fenced": true}`)
	default:
		terminal := status == "finalization_owned_elsewhere" || status == "dead_letter"
		fmt.Fprintf(&body, `, "error": %q, "terminal": %t`, "job_"+status, terminal)
		if status == "stale_generation" && p.ResultProtocol >= 2 {
			fmt.Fprintf(&body, `, "dispatch_generation": %d`, *p.DispatchGeneration)
		}
		body.WriteByte('}')
	}
	return FinalizationResultFrame(body.Bytes())
}
