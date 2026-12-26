package rules

import (
	"strconv"
	"strings"
)

// The sentences the TwiML answer speaks for each refusal.
const (
	SayNoDestination      = "No destination number provided. Goodbye."
	SayNoCallerID         = "No verified caller ID found. Please verify a phone number first."
	SayBadDestination     = "Invalid destination number format. Goodbye."
	SayLimitReached       = "Monthly phone call limit reached. Goodbye."
	SayDestinationBlocked = "This destination is not available on your plan. Goodbye."
	SayCallerUnverified   = "Your caller ID is not verified. Please re-verify your phone number."
)

const twimlHead = `<?xml version="1.0" encoding="UTF-8"?><Response>`

// Say is the TwiML document that speaks one sentence and hangs up, byte for byte what the
// Twilio SDK writes.
func Say(sentence string) string {
	return twimlHead + "<Say>" + escapeText(sentence) + "</Say></Response>"
}

// Dial is the TwiML document that dials to, showing caller as the caller id. limitSeconds
// of 0 means no time limit.
func Dial(caller, to string, limitSeconds int64) string {
	var b strings.Builder
	b.WriteString(twimlHead + `<Dial callerId="` + escapeAttribute(caller) + `"`)
	if limitSeconds > 0 {
		b.WriteString(` timeLimit="` + strconv.FormatInt(limitSeconds, 10) + `"`)
	}
	b.WriteString("><Number>" + escapeText(to) + "</Number></Dial></Response>")
	return b.String()
}

func escapeText(s string) string {
	return strings.NewReplacer("&", "&amp;", "<", "&lt;", ">", "&gt;").Replace(s)
}

func escapeAttribute(s string) string {
	return strings.NewReplacer("&", "&amp;", "<", "&lt;", ">", "&gt;", `"`, "&quot;",
		"\r", "&#13;", "\n", "&#10;", "\t", "&#09;").Replace(s)
}
