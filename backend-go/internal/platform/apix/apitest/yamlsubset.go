package apitest

import (
	"errors"
	"fmt"
	"strings"
)

// parseYAMLSubset reads the YAML that backend/route_policy_manifest.yaml is written in and
// nothing more: block mappings and sequences by indentation, one-line flow mappings and
// sequences, plain and quoted scalars, full-line comments, an anchor on a mapping value, an
// alias, and the merge key. Every scalar is returned as its text. Anything else (tabs,
// block scalars, tags, documents, trailing comments, escapes) is an error naming the line,
// so a manifest that grows a new construct fails loudly instead of being half read.
//
// backend-go has no YAML dependency; TestManifestParsesLikePyYAML checks this reader
// against PyYAML's reading of the same file.
func parseYAMLSubset(src []byte) (any, error) {
	p := &yamlParser{anchors: map[string]any{}}
	for i, raw := range strings.Split(string(src), "\n") {
		text := strings.TrimRight(raw, " \r")
		trimmed := strings.TrimLeft(text, " ")
		if trimmed == "" || strings.HasPrefix(trimmed, "#") {
			continue
		}
		if strings.Contains(text, "\t") {
			return nil, fmt.Errorf("line %d: tabs are outside the supported YAML subset", i+1)
		}
		p.lines = append(p.lines, yamlLine{indent: len(text) - len(trimmed), text: trimmed, number: i + 1})
	}
	if len(p.lines) == 0 {
		return nil, errors.New("empty document")
	}
	value, err := p.block(p.lines[0].indent)
	if err != nil {
		return nil, err
	}
	if p.pos != len(p.lines) {
		return nil, fmt.Errorf("line %d: unexpected indentation", p.lines[p.pos].number)
	}
	return value, nil
}

type yamlLine struct {
	indent int
	text   string
	number int
}

type yamlParser struct {
	lines   []yamlLine
	pos     int
	anchors map[string]any
}

func dash(text string) bool { return text == "-" || strings.HasPrefix(text, "- ") }

func (p *yamlParser) block(indent int) (any, error) {
	if dash(p.lines[p.pos].text) {
		return p.sequence(indent)
	}
	return p.mapping(indent)
}

func (p *yamlParser) sequence(indent int) (any, error) {
	items := []any{}
	for p.pos < len(p.lines) && p.lines[p.pos].indent == indent && dash(p.lines[p.pos].text) {
		line := p.lines[p.pos]
		rest := strings.TrimLeft(line.text[1:], " ")
		var item any
		var err error
		switch {
		case rest == "":
			p.pos++
			if p.pos >= len(p.lines) || p.lines[p.pos].indent <= indent {
				return nil, fmt.Errorf("line %d: an empty sequence item is outside the supported YAML subset", line.number)
			}
			item, err = p.block(p.lines[p.pos].indent)
		case inlineMapping(rest):
			// "- key: value" starts a block mapping whose keys align with this one.
			inner := indent + len(line.text) - len(rest)
			p.lines[p.pos] = yamlLine{indent: inner, text: rest, number: line.number}
			item, err = p.mapping(inner)
		default:
			p.pos++
			item, err = p.value(rest, line.number)
		}
		if err != nil {
			return nil, err
		}
		items = append(items, item)
	}
	return items, nil
}

// inlineMapping reports whether a sequence item's text is "key: value" and not a scalar or
// a flow collection.
func inlineMapping(rest string) bool {
	if strings.HasPrefix(rest, "{") || strings.HasPrefix(rest, "[") || strings.HasPrefix(rest, `"`) || strings.HasPrefix(rest, "'") {
		return false
	}
	return strings.HasSuffix(rest, ":") || strings.Contains(rest, ": ")
}

func (p *yamlParser) mapping(indent int) (any, error) {
	out := map[string]any{}
	var merges []map[string]any
	for p.pos < len(p.lines) && p.lines[p.pos].indent == indent && !dash(p.lines[p.pos].text) {
		line := p.lines[p.pos]
		key, value, err := p.entry(indent, line)
		if err != nil {
			return nil, err
		}
		if key == "<<" {
			merged, isMap := value.(map[string]any)
			if !isMap {
				return nil, fmt.Errorf("line %d: the merge key needs a mapping", line.number)
			}
			merges = append(merges, merged)
			continue
		}
		if _, dup := out[key]; dup {
			return nil, fmt.Errorf("line %d: key %q is repeated", line.number, key)
		}
		out[key] = value
	}
	// A merged mapping fills in only the keys the mapping does not state itself.
	for _, merged := range merges {
		for key, value := range merged {
			if _, explicit := out[key]; !explicit {
				out[key] = value
			}
		}
	}
	return out, nil
}

// entry reads one "key: value" line and the nested block below it, and records the value
// under its anchor when it has one.
func (p *yamlParser) entry(indent int, line yamlLine) (key string, value any, err error) {
	key, text, ok := splitKey(line.text)
	if !ok {
		return "", nil, fmt.Errorf("line %d: expected \"key: value\"", line.number)
	}
	p.pos++
	anchor := ""
	if strings.HasPrefix(text, "&") {
		name, rest, _ := strings.Cut(text, " ")
		anchor, text = name[1:], strings.TrimLeft(rest, " ")
	}
	value, err = p.entryValue(indent, text, line.number)
	if err != nil {
		return "", nil, err
	}
	if anchor != "" {
		p.anchors[anchor] = value
	}
	return key, value, nil
}

// entryValue reads a mapping entry's value: on the same line, or the nested block below.
// An entry with neither is YAML's null, returned as the empty text like every other scalar.
func (p *yamlParser) entryValue(indent int, text string, number int) (any, error) {
	if text != "" {
		return p.value(text, number)
	}
	if p.pos >= len(p.lines) {
		return "", nil
	}
	next := p.lines[p.pos]
	switch {
	case next.indent > indent:
		return p.block(next.indent)
	case next.indent == indent && dash(next.text):
		return p.sequence(indent)
	}
	return "", nil
}

func splitKey(text string) (key, value string, ok bool) {
	if strings.HasSuffix(text, ":") && !strings.Contains(text, ": ") {
		return text[:len(text)-1], "", plainKey(text[:len(text)-1])
	}
	key, value, found := strings.Cut(text, ": ")
	return key, strings.TrimLeft(value, " "), found && plainKey(key)
}

func plainKey(key string) bool {
	return key != "" && !strings.ContainsAny(key, " \"'{}[],&*#?|>!%@`")
}

// value reads a scalar, an alias or a flow collection that is the whole of text.
func (p *yamlParser) value(text string, number int) (any, error) {
	if strings.HasPrefix(text, "{") || strings.HasPrefix(text, "[") {
		f := &flowParser{text: text, anchors: p.anchors}
		value, err := f.node()
		if err == nil {
			f.spaces()
			if f.pos != len(f.text) {
				err = errors.New("text after the flow collection")
			}
		}
		if err != nil {
			return nil, fmt.Errorf("line %d: %w", number, err)
		}
		return value, nil
	}
	value, err := scalar(text, p.anchors)
	if err != nil {
		return nil, fmt.Errorf("line %d: %w", number, err)
	}
	return value, nil
}

func scalar(text string, anchors map[string]any) (any, error) {
	switch {
	case strings.HasPrefix(text, "*"):
		value, known := anchors[text[1:]]
		if !known {
			return nil, fmt.Errorf("alias %s names no anchor", text)
		}
		return value, nil
	case strings.HasPrefix(text, `"`), strings.HasPrefix(text, "'"):
		quote := text[:1]
		if len(text) < 2 || !strings.HasSuffix(text, quote) || strings.ContainsAny(text[1:len(text)-1], quote+`\`) {
			return nil, errors.New("a quoted scalar with an escape or a stray quote is outside the supported YAML subset")
		}
		return text[1 : len(text)-1], nil
	case strings.ContainsAny(text[:1], "&!|>%@`?"), strings.Contains(text, ": "), strings.Contains(text, " #"), strings.HasSuffix(text, ":"):
		return nil, fmt.Errorf("scalar %q is outside the supported YAML subset", text)
	}
	return text, nil
}

// flowParser reads one-line {…} and […] collections.
type flowParser struct {
	text    string
	pos     int
	anchors map[string]any
}

func (f *flowParser) spaces() {
	for f.pos < len(f.text) && f.text[f.pos] == ' ' {
		f.pos++
	}
}

func (f *flowParser) node() (any, error) {
	f.spaces()
	if f.pos >= len(f.text) {
		return nil, errors.New("unfinished flow collection")
	}
	switch f.text[f.pos] {
	case '{':
		return f.mapping()
	case '[':
		return f.sequence()
	}
	return f.scalar(",}]")
}

// scalar reads a quoted scalar, or a plain one up to any of the stop bytes.
func (f *flowParser) scalar(stops string) (any, error) {
	start := f.pos
	if quote := f.text[f.pos]; quote == '"' || quote == '\'' {
		end := strings.IndexByte(f.text[f.pos+1:], quote)
		if end < 0 {
			return nil, errors.New("unterminated quoted scalar")
		}
		f.pos += end + 2
		return scalar(f.text[start:f.pos], f.anchors)
	}
	for f.pos < len(f.text) && !strings.ContainsRune(stops, rune(f.text[f.pos])) {
		f.pos++
	}
	text := strings.TrimSpace(f.text[start:f.pos])
	if text == "" {
		return nil, errors.New("empty scalar in a flow collection")
	}
	return scalar(text, f.anchors)
}

func (f *flowParser) mapping() (any, error) {
	out := map[string]any{}
	f.pos++
	for {
		f.spaces()
		if f.pos < len(f.text) && f.text[f.pos] == '}' {
			f.pos++
			return out, nil
		}
		if f.pos >= len(f.text) {
			return nil, errors.New("unterminated flow mapping")
		}
		key, err := f.scalar(":")
		if err != nil {
			return nil, err
		}
		name, isText := key.(string)
		if !isText || f.pos >= len(f.text) || f.text[f.pos] != ':' {
			return nil, errors.New("a flow mapping entry needs \"key: value\"")
		}
		f.pos++
		value, err := f.node()
		if err != nil {
			return nil, err
		}
		if _, dup := out[name]; dup {
			return nil, fmt.Errorf("key %q is repeated", name)
		}
		out[name] = value
		if err := f.separator('}'); err != nil {
			return nil, err
		}
	}
}

func (f *flowParser) sequence() (any, error) {
	out := []any{}
	f.pos++
	for {
		f.spaces()
		if f.pos < len(f.text) && f.text[f.pos] == ']' {
			f.pos++
			return out, nil
		}
		value, err := f.node()
		if err != nil {
			return nil, err
		}
		out = append(out, value)
		if err := f.separator(']'); err != nil {
			return nil, err
		}
	}
}

// separator consumes a comma, or leaves the closing bracket for the caller.
func (f *flowParser) separator(closing byte) error {
	f.spaces()
	switch {
	case f.pos < len(f.text) && f.text[f.pos] == ',':
		f.pos++
		return nil
	case f.pos < len(f.text) && f.text[f.pos] == closing:
		return nil
	}
	return errors.New("expected a comma or the end of the flow collection")
}
