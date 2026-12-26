package gpufeed

import (
	"encoding/json"
	"time"
)

// Reply carries runner measurements and the structured output, never audio.
type Reply struct {
	Busy   time.Duration   `json:"busy_ns"`
	Wait   time.Duration   `json:"wait_ns"`
	Result json.RawMessage `json:"result"`
}

// Dispatch contains only inference hints. Credentials and object locators stay in Go.
type Dispatch struct {
	Language        string `json:"language"`
	LanguageReceipt bool   `json:"language_receipt_enabled"`
}
