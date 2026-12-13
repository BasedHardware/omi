package rules

import (
	"errors"
	"strings"
	"testing"
)

func TestSSEFrameBoundIndependentOfChunks(t *testing.T) {
	frame := strings.Repeat("x", MaxSSEFrameBytes)
	for _, split := range []int{0, 1, len(frame)} {
		var d SSEDecoder
		if _, err := d.Feed([]byte(frame[:split])); err != nil {
			t.Fatal(err)
		}
		events, err := d.Feed([]byte(frame[split:] + "x\n\n"))
		if !errors.Is(err, ErrSSEFrame) || len(events) != 0 || cap(d.buffer) != 0 {
			t.Fatalf("split %d err=%v", split, err)
		}
		if _, err = d.Feed([]byte(frame + "\r\n")); err != nil {
			t.Fatal(err)
		}
		events, err = d.Feed([]byte("\r\n"))
		if err != nil || len(events) != 1 {
			t.Fatal("exact limit refused")
		}
	}
}

func TestChatReceiptRejectsOverflowingCounts(t *testing.T) {
	for _, raw := range []string{
		`{"usage":{"prompt_tokens":1,"completion_tokens":1,"prompt_tokens_details":{"cached_tokens":9223372036854775807,"cache_write_tokens":1}}}`,
		`{"usage":{"prompt_tokens":9223372036854775807,"completion_tokens":1}}`,
	} {
		receipt := ChatReceipt(mustParse(t, raw), false)
		if receipt.Complete || receipt.Usage.TotalTokens < 0 {
			t.Fatalf("%+v", receipt)
		}
	}
}

func TestIntegerDigitLimitExcludesSign(t *testing.T) {
	raw := "-" + strings.Repeat("9", maxIntDigits)
	if _, err := ParseJSON([]byte(raw)); err != nil {
		t.Fatal(err)
	}
	if _, err := ParseJSON([]byte(raw + "9")); err == nil {
		t.Fatal("accepted overlong integer")
	}
}
