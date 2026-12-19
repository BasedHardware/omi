package rules

import (
	"slices"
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

// relevance_rules.py applies deterministic discard rules before calling
// downstream relevance. Unrecognized scripts and protective words abstain.
func assignFragmentRule(segments []AssignmentRow) string {
	var tokens []string
	onlyFiller := true
	for _, segment := range segments {
		words := assignFragmentTokens(assignText(segment, "text"))
		for _, word := range words {
			onlyFiller = onlyFiller && assignFiller(word)
		}
		tokens = append(tokens, words...)
	}
	switch {
	case assignRepeatedOutros(segments):
		return "repeated_asr_outro"
	case len(tokens) == 0:
		return "empty_transcript"
	case onlyFiller:
		return "filler_only"
	case assignFragmentName(segments):
		return ""
	case assignMicCheck(tokens):
		return "mic_check"
	case len(tokens) <= 25 && assignAllFunctionWords(tokens):
		return "no_content_words"
	default:
		return ""
	}
}

func assignFragmentTokens(text string) []string {
	text = strings.NewReplacer("’", "'", "‘", "'", "`", "'").Replace(text)
	return assignLexicalTokens(text)
}

func assignRepeatedOutros(rows []AssignmentRow) bool {
	count := 0
	for _, row := range rows {
		text := assignText(row, "text")
		if strings.ContainsAny(text, `"'`+"`"+`“”‘’«»‹›「」『』`) {
			return false
		}
		phrase := strings.Map(func(r rune) rune {
			if assignWordRune(r) || unicode.IsSpace(r) {
				return unicode.ToLower(r)
			}
			return -1
		}, text)
		switch strings.Join(strings.Fields(phrase), " ") {
		case "thank you for watching", "thanks for watching", "terima kasih telah menonton":
			count++
		case "":
		default:
			return false
		}
	}
	return count >= 3
}

func assignFragmentName(rows []AssignmentRow) bool {
	for _, row := range rows {
		sentences := strings.FieldsFunc(assignText(row, "text"), func(r rune) bool { return strings.ContainsRune(".!?。！？…", r) })
		if slices.ContainsFunc(sentences, assignSentenceName) {
			return true
		}
	}
	return false
}

func assignSentenceName(sentence string) bool {
	for i, word := range strings.FieldsFunc(sentence, func(r rune) bool { return !unicode.IsLetter(r) && r != '\'' }) {
		switch word {
		case "May", "Will", "Bill", "Mark", "Sue", "Pat":
			return true
		case "I", "I'm", "I've", "I'll", "I'd", "OK", "Okay":
			continue
		}
		if i == 0 {
			continue
		}
		if word[0] >= 'A' && word[0] <= 'Z' && !strings.ContainsFunc(word, func(r rune) bool { return r > 127 }) {
			return true
		}
	}
	return false
}

func assignMicCheck(tokens []string) bool {
	if len(tokens) == 0 || len(tokens) > 20 {
		return false
	}
	const mic = " test testing tested check checking mic microphone hear me can you one two three four five 1 2 3 4 5 hello is this a it working works on "
	marked, hearMe, counting := false, false, 0
	for i, word := range tokens {
		if !strings.Contains(mic, " "+word+" ") && !assignFiller(word) && !assignFunctionWord(word) {
			return false
		}
		switch word {
		case "test", "testing", "mic", "microphone":
			marked = true
		case "one", "two", "three", "1", "2", "3":
			counting++
		case "me":
			hearMe = hearMe || i > 0 && tokens[i-1] == "hear"
		}
	}
	return marked && (hearMe || counting >= 2)
}

func assignAllFunctionWords(tokens []string) bool {
	for _, token := range tokens {
		if !assignFiller(token) && !assignFunctionWord(token) {
			return false
		}
	}
	return true
}

func assignFunctionWord(word string) bool {
	const functionWords = " i me my mine myself you your yours yourself he him his she her hers it its itself we us" +
		" our ours they them their theirs this that these those there here someone something anything everything nothing anyone everyone somebody" +
		" anybody everybody nobody somewhere anywhere i'm i've i'll i'd you're you've you'll you'd he's she's it's it'll we're we've we'll" +
		" they're they've they'll that's there's here's what's who's where's how's let's don't doesn't didn't can't cannot won't wouldn't couldn't shouldn't" +
		" isn't aren't wasn't weren't haven't hasn't hadn't ain't gonna wanna gotta kinda sorta dunno lemme gimme y'all 're 's 'm" +
		" 've 'll 'd a an the is am are was were be been being do does did doing done have" +
		" has had having will would can could shall may might not and or but so if then because cause cuz" +
		" than as though although while of to in on at for with about from by into onto over under up" +
		" down out off after back through around away along just like really actually basically literally honestly seriously well also too" +
		" very only even still again already maybe probably perhaps kind sort quite pretty rather anyway anyways whatever whenever however somehow" +
		" what why how where who whom whose which when all some any more most much many few little lot lots" +
		" bit both each every other another same different else such own enough get gets got gotten getting go goes going" +
		" went gone come comes coming came know knew known think thinking thought mean means meant guess say says saying said" +
		" tell told see sees seeing saw seen look looking looked want wants wanted let make makes made take takes took" +
		" taken give gave put feel felt try trying tried keep kept stay wait hold stop mind gives giving given talk" +
		" talks talking talked agree agreed one ones thing things stuff way time times bad wrong crazy weird fun funny interesting" +
		" easy hard better best worse worst big small real sad happy boring now yet ever never always sometimes often oh" +
		" god gosh jeez geez "
	return strings.Contains(functionWords, " "+word+" ")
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
		assignAny(row, "deleted", "discarded", "terminal_no_derived_effects", "deferred", "pre_pairing_quarantined", "summary_completed_at", "summary_output_present") ||
		assignText(row, "home_hidden_reason") == "pre_account_untrusted_capture" ||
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
