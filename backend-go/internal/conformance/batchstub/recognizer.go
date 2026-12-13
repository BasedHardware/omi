package batchstub

import (
	"encoding/json"
	"slices"
	"strconv"
	"strings"
)

type recognizerSpec struct {
	Timeline string            `json:"timeline"`
	Faults   map[string]string `json:"faults"`
}

type span struct {
	Start   float64 `json:"start"`
	End     float64 `json:"end"`
	Text    string  `json:"text"`
	Speaker string  `json:"speaker"`
}

type timeline struct {
	Version  int     `json:"version"`
	Language string  `json:"language"`
	Repeat   float64 `json:"repeat_seconds"`
	Words    []span  `json:"words"`
	VAD      []span  `json:"vad"`
	Turns    []span  `json:"turns"`
}

type recognition struct {
	words, vad, turns []span
	language, fault   string
}

type fault struct {
	ref, kind string
	interval
	fired bool
}

type recognizer struct {
	timeline timeline
	faults   []fault
}

func newRecognizer(spec recognizerSpec, raw []byte) (recognizer, error) {
	var r recognizer
	if json.Unmarshal(raw, &r.timeline) != nil || r.timeline.Version != 1 || r.timeline.Language == "" {
		return r, errInput
	}
	keys := make([]string, 0, len(spec.Faults))
	for key := range spec.Faults {
		keys = append(keys, key)
	}
	slices.Sort(keys)
	for _, key := range keys {
		f, err := parseFault(key, spec.Faults[key])
		if err != nil {
			return r, err
		}
		r.faults = append(r.faults, f)
	}
	return r, nil
}

func parseFault(key, kind string) (fault, error) {
	switch kind {
	case "delay_once", "fail_retryable_once", "lose_response_once", "empty_once", "empty":
	default:
		return fault{}, errInput
	}
	ref, suffix, ok := strings.Cut(key, "@")
	left, right, ranged := strings.Cut(strings.TrimSuffix(suffix, "s"), "-")
	start, startErr := strconv.ParseFloat(left, 64)
	end, endErr := strconv.ParseFloat(right, 64)
	if !ok || ref == "" || !ranged || !strings.HasSuffix(suffix, "s") ||
		startErr != nil || endErr != nil || !(0 <= start && start < end && end <= 7200) {
		return fault{}, errInput
	}
	return fault{ref: ref, kind: kind, interval: interval{start, end}}, nil
}

func (r *recognizer) takeFault(p piece) string {
	for i := range r.faults {
		f := &r.faults[i]
		if p.upload == f.ref && p.start() < f.end && f.start < p.end() && !f.fired {
			f.fired = f.kind != "empty"
			return f.kind
		}
	}
	return ""
}

func (p piece) start() float64 { return p.interval.start }
func (p piece) end() float64   { return p.interval.end }

func (r *recognizer) read(p piece) recognition {
	t := r.timeline
	repeat := t.Repeat
	if repeat <= 0 {
		repeat = float64(int(p.source.Seconds) + 1)
	}
	offset := float64(p.source.Seed) / 16000
	result := recognition{language: t.Language, fault: r.takeFault(p)}
	for i := int(p.start() / repeat); i <= int(p.end()/repeat); i++ {
		if slices.Contains(p.source.Muted, i) {
			continue
		}
		origin := float64(i)*repeat - offset
		if result.fault != "empty" && result.fault != "empty_once" {
			result.words = appendWords(result.words, t.Words, p, offset, origin)
		}
		result.vad = appendSpans(result.vad, t.VAD, p, origin)
		result.turns = appendSpans(result.turns, t.Turns, p, origin)
	}
	return result
}

func appendWords(out, words []span, p piece, offset, origin float64) []span {
	end := p.end()
	if end == p.source.Seconds {
		end += 0.01 // Match the recorded provider's EOF tolerance.
	}
	for _, word := range words {
		left, right := word.Start+origin, word.End+origin
		if word.Start >= offset && p.start() <= left && left <= right && right <= end {
			word.Start, word.End = left-p.start(), right-p.start()
			out = append(out, word)
		}
	}
	return out
}

func appendSpans(out, spans []span, p piece, origin float64) []span {
	for _, span := range spans {
		left, right := max(p.start(), span.Start+origin), min(p.end(), span.End+origin)
		if left < right {
			span.Start, span.End = left-p.start(), right-p.start()
			out = append(out, span)
		}
	}
	return out
}
