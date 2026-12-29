package chatextras

import (
	"regexp"
	"slices"
	"strings"
	"unicode"
)

func flat(content any) string {
	if text, ok := content.(string); ok {
		return text
	}
	var b strings.Builder
	for _, v := range list(content) {
		block := asObject(v)
		if block["type"] == "text" {
			b.WriteString(stringOf(block["text"]))
		}
	}
	return b.String()
}

func searchRequested(body object, messages []any) bool {
	if len(messages) == 0 {
		return false
	}
	last := asObject(messages[len(messages)-1])
	choice := body["tool_choice"]
	if last["role"] != "user" || choice == "none" {
		return false
	}
	if choice == "required" || asObject(choice)["type"] == "function" {
		for _, v := range list(body["tools"]) {
			tool := asObject(v)
			if _, ok := asObject(tool["function"])["name"].(string); ok && tool["type"] == "function" {
				return false
			}
		}
	}
	return body["omi_web_search"] == true || strings.HasPrefix(strings.TrimLeftFunc(flat(last["content"]), unicode.IsSpace), searchPolicy)
}

func privateOutput(messages []any) bool {
	tools := map[string]string{}
	for _, m := range messages {
		for _, v := range list(asObject(m)["tool_calls"]) {
			call := asObject(v)
			id, ok := call["id"].(string)
			if f := asObject(call["function"]); ok && f != nil {
				tools[id] = stringOf(f["name"])
			}
		}
	}
	for _, v := range messages {
		m := asObject(v)
		switch m["role"] {
		case "tool":
			id, ok := m["tool_call_id"].(string)
			if !ok || !slices.Contains(publicTools(), tools[id]) {
				return true
			}
		case "user":
			if strings.Contains(flat(m["content"]), toolDelimiter) {
				return true
			}
		}
	}
	return false
}

func instruction(text string) string {
	trimmed := strings.TrimLeftFunc(text, unicode.IsSpace)
	if strings.HasPrefix(trimmed, "<omi_retrieval_policy>") {
		if _, tail, ok := strings.Cut(trimmed, "</omi_retrieval_policy>"); ok {
			text = strings.TrimLeftFunc(tail, unicode.IsSpace)
		}
	}
	if strings.HasPrefix(text, kernelPrefix) || strings.HasPrefix(text, legacyPrefix) {
		if _, tail, ok := strings.Cut(text, userDelimiter); ok {
			text = tail
		}
	}
	text, _, _ = strings.Cut(text, userDelimiter)
	text, _, _ = strings.Cut(text, toolDelimiter)
	return strings.ToLower(strings.NewReplacer("‘", "'", "’", "'").Replace(strings.Trim(strings.TrimSpace(text), ".,:;!?")))
}

var resultReport = regexp.MustCompile(`\b(?:got\s+)?no\s+(?:the\s+)?(?:web|internet)\s+search(?:es)?\s+results?\b`)
var reportPrefix = regexp.MustCompile("^" + resultReport.String())
var negated = regexp.MustCompile(`\b(?:don't|do not|never)\s+(?:[\pL\pN_'-]+\s+){0,4}$`)

func prohibits(text string) bool {
	plain := resultReport.ReplaceAllString(text, " ")
	requested := slices.ContainsFunc(webRequests(), func(v string) bool { return strings.Contains(plain, v) })
	if !requested && slices.ContainsFunc(privateContext(), func(v string) bool { return strings.Contains(text, v) }) {
		return true
	}
	for _, phrase := range webProhibitions() {
		for offset := 0; offset < len(text); {
			n := strings.Index(text[offset:], phrase)
			if n < 0 {
				break
			}
			pos := offset + n
			offset = pos + 1
			if requested && strings.HasPrefix(phrase, "no ") && reportPrefix.MatchString(text[pos:]) {
				continue
			}
			if !strings.HasPrefix(phrase, "without ") || !negated.MatchString(text[:pos]) {
				return true
			}
		}
	}
	return forbidsCalling(text)
}

func forbidsCalling(text string) bool {
	for _, word := range []string{"web search tool", "internet search tool"} {
		rest := text
		for {
			_, tail, ok := strings.Cut(rest, word)
			if !ok {
				break
			}
			rest = tail
			runes := []rune(tail[:min(len(tail), 640)])
			next := string(runes[:min(len(runes), 160)])
			for _, p := range []string{"don't call it because", "do not call it because", "don't call it again", "do not call it again"} {
				if strings.Contains(next, p) {
					return true
				}
			}
		}
	}
	return false
}

func searchMessages(messages []object) []object {
	last := messages[len(messages)-1]
	switch content := last["content"].(type) {
	case string:
		if !strings.Contains(content, searchAppendix) {
			last["content"] = content + searchAppendix
		}
	case []any:
		if !slices.ContainsFunc(content, func(block any) bool { return asObject(block)["text"] == searchAppendix }) {
			last["content"] = append(content, object{"type": "text", "text": searchAppendix})
		}
	}
	if strings.HasPrefix(strings.TrimLeftFunc(flat(last["content"]), unicode.IsSpace), searchPolicy) {
		return messages
	}
	for _, m := range messages {
		if m["role"] != "system" && m["role"] != "developer" {
			continue
		}
		prior := strings.TrimRightFunc(flat(m["content"]), unicode.IsSpace)
		if prior != "" {
			prior += "\n\n"
		}
		m["content"] = prior + searchPolicy
		return messages
	}
	return append([]object{{"role": "system", "content": searchPolicy}}, messages...)
}
