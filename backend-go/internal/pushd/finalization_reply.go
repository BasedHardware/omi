package pushd

import (
	"bytes"
	"encoding/json"
	"fmt"
	"unicode/utf16"
)

// legacyFinalizationReply leaves the durable job with Python. A missing job ID
// or generation uses the same rejection as Python's inline finalizer.
func legacyFinalizationReply(p Process) []byte {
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
	if p.FinalizationJobID == "" || p.DispatchGeneration == nil {
		body.WriteString(`, "error": "durable_job_required"}`)
	} else {
		body.WriteString(`, "error": "job_queued", "terminal": false}`)
	}
	return FinalizationResultFrame(body.Bytes())
}
