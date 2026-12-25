package chatstream

import (
	"regexp"
	"strings"
	"unicode/utf8"
)

// Only the first line after the marker can supply a question.
func (a *answer) capture(delta string) {
	if a.lineDone {
		return
	}
	line, _, done := strings.Cut(delta, "\n")
	a.lineDone = done
	_, _ = a.tail.WriteString(line)
}

// Match the single-question and generic prompt filters in chat_followup.py.
var internalTerminator = regexp.MustCompile(`[?!]|\. ["'(\[]*[A-Z0-9]`)
var genericQuestion = regexp.MustCompile(`^(anything else|is there anything else|` +
	`(do you )?want (more|any more|additional|further) (details?|info|information|context)|` +
	`want me to (go on|continue|keep going|elaborate|explain more)|` +
	`(would you like|do you want) (me )?to (know more|hear more|continue|elaborate)|` +
	`(does|did) that (help|make sense|answer)|(any|got any) (other )?questions|let me know|` +
	`(can|could) i help|sounds? good|shall i (continue|go on)|(need|want) anything else|how can i help)\b|^what else$`)

func (a *answer) question() string {
	visible := strings.TrimSpace(a.String())
	if visible == "" || strings.HasSuffix(visible, "?") {
		return ""
	}
	words := strings.Fields(a.tail.String())
	q := strings.Join(words, " ")
	body, ok := strings.CutSuffix(q, "?")
	if !ok || len(words) > 18 || utf8.RuneCountInString(q) > 160 || internalTerminator.MatchString(body) {
		return ""
	}
	probe := strings.TrimRight(strings.ToLower(body), "!. ")
	if probe == "" || genericQuestion.MatchString(probe) {
		return ""
	}
	return q
}

// ContentBlocks derives the chip ID from the final reply ID, including on save fallback.
func (r Reply) ContentBlocks() []map[string]string {
	if r.FollowUp == "" {
		return []map[string]string{}
	}
	return []map[string]string{{"type": "followUp", "id": r.ID + ":followup", "text": r.FollowUp}}
}
