package soniox

import (
	"encoding/json"
	jsonv2 "encoding/json/v2"
	"fmt"
	"strconv"
	"strings"
	"unicode"
	"unicode/utf8"
)

// Segment matches the unprojected provider callback, including its private
// evidence. Never serialize it directly as a client or Firestore segment.
type Segment struct {
	Provider string       `json:"-"`
	Speaker  string       `json:"speaker"`
	Start    float64      `json:"start"`
	End      float64      `json:"end"`
	Text     string       `json:"text"`
	IsUser   bool         `json:"is_user"`
	PersonID *string      `json:"person_id"`
	Language string       `json:"_provider_language,omitempty"`
	Ranges   [][2]float64 `json:"_provider_word_ranges"`
	Abstain  bool         `json:"_provider_words_abstain,omitempty"`
}

type response struct {
	Tokens    []token `json:"tokens"`
	Processed any     `json:"total_audio_proc_ms"`
	Finished  bool    `json:"finished"`
	Error     any     `json:"error_code"`
}

type token struct {
	Text        string `json:"text"`
	Final       bool   `json:"is_final"`
	Translation string `json:"translation_status"`
	Start       *int64 `json:"start_ms"`
	End         *int64 `json:"end_ms"`
	Language    string `json:"language"`
	Speaker     any    `json:"speaker"`
}

// The receiver skips non-dictionaries even among valid final tokens.
func (t *token) UnmarshalJSON(data []byte) error {
	if data[0] != '{' {
		return nil
	}
	type fields token
	return jsonv2.Unmarshal(data, (*fields)(t))
}

func parse(data []byte) (response, error) {
	var msg *response
	if len(data) > 256<<10 {
		return response{}, ErrProtocol
	}
	if err := jsonv2.Unmarshal(data, &msg); err != nil {
		// SafeSonioxSocket skips JSONDecodeError without flushing a partial word.
		if !json.Valid(data) {
			return response{}, nil
		}
		return response{}, ErrProtocol
	}
	if msg == nil || len(msg.Tokens) > 2048 {
		return response{}, ErrProtocol
	}
	if msg.Error != nil && msg.Error != float64(0) && msg.Error != "" {
		return response{}, ErrProvider
	}
	for _, t := range msg.Tokens {
		if utf8.RuneCountInString(t.Text) > 4096 || len(t.Language) > 64 {
			return response{}, ErrProtocol
		}
	}
	return *msg, nil
}

func pythonSpace(r rune) bool {
	return unicode.IsSpace(r) || (r >= 0x1c && r <= 0x1f)
}

func speakerLabel(value any) string {
	var n int
	switch v := value.(type) {
	case float64:
		n = int(v)
	case string:
		if id, err := strconv.Atoi(strings.TrimSpace(v)); err == nil {
			n = id
		}
	}
	if n < 1 {
		n = 1
	}
	return fmt.Sprintf("SPEAKER_%02d", n-1)
}

// assembler retains only the current word. A final token can be a word
// fragment, and the next response can finish it without a space.
type assembler struct {
	pending *Segment
}

func (a *assembler) flush(ready []Segment) []Segment {
	if a.pending != nil {
		a.pending.Text = strings.TrimFunc(a.pending.Text, pythonSpace)
		ready = append(ready, *a.pending)
		a.pending = nil
	}
	return ready
}

func (a *assembler) tail(batches [][]Segment) [][]Segment {
	if a.pending != nil {
		batches = append(batches, a.flush(nil))
	}
	return batches
}

func (a *assembler) apply(msg response) [][]Segment {
	var ready []Segment
	for _, t := range msg.Tokens {
		if !t.Final {
			continue
		}
		if t.Text == "<end>" || t.Text == "<fin>" {
			ready = a.flush(ready)
			continue
		}
		if t.Translation == "translation" {
			continue
		}
		first, _ := utf8.DecodeRuneInString(t.Text)
		if pythonSpace(first) {
			ready = a.flush(ready)
		}
		if strings.TrimFunc(t.Text, pythonSpace) == "" || t.Start == nil || t.End == nil {
			continue
		}
		ready = a.add(t, ready)
	}
	var batches [][]Segment
	if len(ready) > 0 {
		batches = append(batches, ready)
	}
	if a.pending != nil && a.settled(msg) {
		return a.tail(batches)
	}
	return batches
}

func (a *assembler) settled(msg response) bool {
	for _, t := range msg.Tokens {
		if t.Final || t.Translation == "translation" || strings.TrimFunc(t.Text, pythonSpace) == "" {
			continue
		}
		first, _ := utf8.DecodeRuneInString(t.Text)
		return pythonSpace(first)
	}
	processed, ok := msg.Processed.(float64)
	return ok && processed/1000-a.pending.End >= 1
}

func (a *assembler) add(t token, ready []Segment) []Segment {
	start := float64(*t.Start) / 1000
	end := max(start, float64(*t.End)/1000)
	speaker := speakerLabel(t.Speaker)
	if p := a.pending; p != nil && (speaker != p.Speaker || start-p.End >= 3 ||
		utf8.RuneCountInString(p.Text)+utf8.RuneCountInString(t.Text) > 4096) {
		ready = a.flush(ready)
	}
	if a.pending == nil {
		a.pending = &Segment{Start: start, End: end, Speaker: speaker, Language: t.Language}
	}
	p := a.pending
	p.Text += t.Text
	p.End = max(p.End, end)
	if p.Language != t.Language {
		p.Language = ""
	}
	// committed_words.remember_provider_word abstains for the whole word
	// after an invalid interval or overflow. Never bridge an unobserved gap.
	if !p.Abstain {
		if start < 0 || end <= start || end-start > 2 || len(p.Ranges) >= 256 {
			p.Ranges = [][2]float64{}
			p.Abstain = true
		} else {
			p.Ranges = append(p.Ranges, [2]float64{start, end})
		}
	}
	last, _ := utf8.DecodeLastRuneInString(t.Text)
	if pythonSpace(last) {
		return a.flush(ready)
	}
	return ready
}
