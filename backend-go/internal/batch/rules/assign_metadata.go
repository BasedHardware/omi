package rules

import (
	"strings"
	"time"
	"unicode"
)

func assignAlreadyProcessed(row AssignmentRow) bool {
	structured := assignObject(row["structured"])
	if assignAny(row, "summary_completed_at", "summary_output_present", "notes_llm_input_hash", "notes_llm_output_hash") ||
		assignAny(structured, "action_items", "events") {
		return true
	}
	provenance := assignText(structured, "title_provenance")
	if assignTruthy(structured["title"]) && provenance != "server_minimum" && provenance != "historical_minimum" &&
		assignText(row, "summary_title_provenance") != "server_minimum" {
		return true
	}
	return row["summary_output_present"] != false && assignAny(structured, "overview", "sections")
}

// assignment.py:1017-1052 keeps the recoverable visibility verdict together
// with its rule and version. Unknown fragments remain eligible for assessment.
func assignVisibility(row AssignmentRow, created, landed, occasion bool) {
	segments := assignList(row["transcript_segments"])
	curated := assignCurated(row)
	rule := assignFragmentRule(segments)
	discard := rule != "" && !curated && !occasion && assignText(row, "status") == "completed"
	review := !curated && (len(segments) == 0 || rule != "" && rule != "empty_transcript")
	row["has_content"], row["discarded"], row["sync_relevance"] = len(segments) > 0, discard, "keep"
	if review {
		row["sync_relevance"] = "review"
	}
	switch {
	case discard:
		row["relevance_decision"] = AssignmentRow{"verdict": "discard", "decided_by": "rule", "reason": rule, "trigger": "sync_intake", "rules_version": 5}
	case assignClearDiscard(assignObject(row["relevance_decision"]), landed && !review):
		row["relevance_decision"] = nil
	case created && !assignTruthy(row["relevance_decision"]):
		row["relevance_decision"] = AssignmentRow{"verdict": "keep", "decided_by": "policy", "reason": "sync_intake_default", "trigger": "sync_intake", "rules_version": 5}
	}
}

func assignClearDiscard(decision AssignmentRow, newContent bool) bool {
	if assignText(decision, "verdict") != "discard" {
		return false
	}
	switch assignText(decision, "decided_by") {
	case "rule":
		switch assignText(decision, "reason") {
		case "no_content_words", "filler_only", "mic_check", "empty_transcript":
			return true
		}
	case "model", "jev", "deterministic":
		return newContent
	}
	return false
}

func assignFragmentRule(segments []AssignmentRow) string {
	var tokens []string
	onlyFiller := true
	for _, segment := range segments {
		words := assignTokens(assignText(segment, "text"), false)
		for _, word := range words {
			onlyFiller = onlyFiller && assignFiller(word)
		}
		tokens = append(tokens, words...)
	}
	if len(tokens) == 0 {
		return "empty_transcript"
	}
	if onlyFiller {
		return "filler_only"
	}
	return ""
}

func assignFiller(word string) bool {
	const filler = " mm mmm mhm mmhm hmm hm hmmm hmmh mmh hmmmh hmmmmm uh uhh um umm huh ah ahh oh ohh ooh eh er erm ha haha hahaha heh hehe lol aha whoa wow ugh oops ow yeah yea ya yah yep yup yeh okay ok k kay alright allright aight right sure cool nice great good fine hey hi hello yo bye goodbye thanks thank ty sorry pardon please bro dude man guys exactly totally absolutely definitely indeed perfect awesome amazing true correct ừ ờ ừm ừa dạ vâng ja jo ne nee oui ouais si sí vale bueno da ага угу да нет ну ок окей "
	if strings.Contains(filler, " "+word+" ") {
		return true
	}
	const cjk = "嗯啊哦噢喔呃额恩唉哎诶欸嘿喂哈呵呀吧嘛呢啦了的对好是行はいええうんあそうねハイ"
	return strings.IndexFunc(word, func(r rune) bool { return !strings.ContainsRune(cjk, r) && !unicode.IsSpace(r) }) < 0
}

// summary_delivery.py:296-383 stamps the bounded first-summary obligation
// on an untitled record after speech lands.
func assignSummaryDebt(row AssignmentRow, now time.Time, policy AssignmentPolicy) {
	if policy.SuppressSummaryDebt || assignText(row, "status") != "completed" ||
		assignAny(row, "deleted", "discarded", "terminal_no_derived_effects", "deferred", "summary_completed_at", "summary_output_present") ||
		assignText(row, "processing_state") == "local_pending" || row["user_title"] != nil || row["user_overview"] != nil ||
		row["summary_due_at"] != nil || row["summary_blocked_reason"] != nil {
		return
	}
	if level := assignProtection(row); level != "standard" && level != "enhanced" {
		return
	}
	structured := assignObject(row["structured"])
	if row["structured"] != nil && structured == nil || assignAny(structured, "title", "overview", "sections") ||
		assignFragmentRule(assignList(row["transcript_segments"])) != "" {
		return
	}
	row["summary_title_provenance"] = "server_minimum"
	if policy.SummaryMaxAgeSeconds <= 0 || now.Sub(assignTime(row, "created_at")).Seconds() > policy.SummaryMaxAgeSeconds {
		return
	}
	current := assignmentTimestamp(now)
	accepted := assignNumber(row, "summary_first_pending_at")
	if accepted <= 0 || accepted > current {
		accepted = current
	}
	if current-accepted > policy.SummaryMaxAgeSeconds {
		return
	}
	row["summary_first_pending_at"], row["summary_due_at"] = accepted, accepted+policy.SummaryDeadlineSeconds
	if _, ok := row["summary_lane"]; !ok {
		row["summary_lane"] = "batch"
	}
}
