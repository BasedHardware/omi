package apix

// pyDecodeError is the JSONDecodeError CPython 3.11's json.loads raises for text (the C
// scanner, strict): its msg and its character position. FastAPI sends both in a
// json_invalid issue, as loc ["body", pos] and ctx {"error": msg}. ok is false when Python
// would decode the text (NaN and Infinity, which Go's decoder refuses).
func pyDecodeError(text []rune) (msg string, pos int, ok bool) {
	s := pyScanner{s: text}
	end, e := s.value(s.ws(0))
	if e == nil {
		if end = s.ws(end); end != len(text) {
			e = &pyScanError{"Extra data", end}
		}
	}
	if e == nil {
		return "", 0, false
	}
	return e.msg, e.pos, true
}

type pyScanError struct {
	msg string
	pos int
}

type pyScanner struct {
	s     []rune
	depth int
	field *pyNumberField
}

func (p pyScanner) ws(i int) int {
	for i < len(p.s) && (p.s[i] == ' ' || p.s[i] == '\t' || p.s[i] == '\n' || p.s[i] == '\r') {
		i++
	}
	return i
}

func (p pyScanner) at(i int) rune {
	if i < len(p.s) {
		return p.s[i]
	}
	return -1
}

func (p pyScanner) literal(i int, word string) bool {
	w := []rune(word)
	return i+len(w) <= len(p.s) && string(p.s[i:i+len(w)]) == word
}

// value is scan_once: a StopIteration there is "Expecting value" at the value's start.
func (p pyScanner) value(i int) (int, *pyScanError) {
	p.depth++
	if p.field != nil && p.depth > 1000 {
		p.field.limit = true
		return 0, &pyScanError{ErrPythonJSONLimit.Error(), i}
	}
	switch c := p.at(i); {
	case c == '"':
		return p.str(i + 1)
	case c == '{':
		return p.object(i + 1)
	case c == '[':
		return p.array(i + 1)
	case c == 'n' && p.literal(i, "null"):
		return i + 4, nil
	case c == 't' && p.literal(i, "true"):
		return i + 4, nil
	case c == 'f' && p.literal(i, "false"):
		return i + 5, nil
	case c == 'N' && p.literal(i, "NaN"):
		return i + 3, nil
	case c == 'I' && p.literal(i, "Infinity"):
		return i + 8, nil
	case c == '-' && p.literal(i+1, "Infinity"):
		return i + 9, nil
	}
	return p.number(i)
}

func digit(c rune) bool { return c >= '0' && c <= '9' }

// digits is the index past the run of digits starting at i.
func (p pyScanner) digits(i int) int {
	for digit(p.at(i)) {
		i++
	}
	return i
}

func (p pyScanner) number(start int) (int, *pyScanError) {
	i := start
	if p.at(i) == '-' {
		i++
	}
	digitsStart := i
	switch c := p.at(i); {
	case c >= '1' && c <= '9':
		i = p.digits(i + 1)
	case c == '0':
		i++
	default:
		return 0, &pyScanError{"Expecting value", start}
	}
	integerEnd := i
	if p.at(i) == '.' && digit(p.at(i+1)) {
		i = p.digits(i + 2)
	}
	if c := p.at(i); c == 'e' || c == 'E' {
		j := i + 1
		if c := p.at(j); c == '+' || c == '-' {
			j++
		}
		if digit(p.at(j)) {
			i = p.digits(j + 1)
		}
	}
	// CPython 3.11 limits decimal integers, but not the mantissa of a float.
	if p.field != nil && i == integerEnd && i-digitsStart > 4300 {
		p.field.limit = true
		return 0, &pyScanError{ErrPythonJSONLimit.Error(), start}
	}
	return i, nil
}

// str is scanstring: i is just past the opening quote.
func (p pyScanner) str(i int) (int, *pyScanError) {
	begin := i - 1
	for {
		c := p.at(i)
		switch {
		case c == -1:
			return 0, &pyScanError{"Unterminated string starting at", begin}
		case c == '"':
			return i + 1, nil
		case c < 0x20:
			return 0, &pyScanError{"Invalid control character at", i}
		case c != '\\':
			i++
			continue
		}
		switch esc := p.at(i + 1); esc {
		case -1:
			return 0, &pyScanError{"Unterminated string starting at", begin}
		case '"', '\\', '/', 'b', 'f', 'n', 'r', 't':
			i += 2
		case 'u':
			next, e := p.hex4(i + 2)
			if e != nil {
				return 0, e
			}
			i = next
		default:
			return 0, &pyScanError{"Invalid \\escape", i}
		}
	}
}

// hex4 reads the four digits after "\u" at i; a high surrogate takes a following \uXXXX.
func (p pyScanner) hex4(i int) (int, *pyScanError) {
	if i+4 >= len(p.s) {
		return 0, &pyScanError{"Invalid \\uXXXX escape", i - 1}
	}
	value, good := p.hexAt(i)
	if !good {
		return 0, &pyScanError{"Invalid \\uXXXX escape", i - 1}
	}
	end := i + 4
	if value >= 0xd800 && value <= 0xdbff && end+6 < len(p.s) && p.s[end] == '\\' && p.s[end+1] == 'u' {
		if _, good := p.hexAt(end + 2); !good {
			return 0, &pyScanError{"Invalid \\uXXXX escape", end + 1}
		}
		end += 6
	}
	return end, nil
}

func (p pyScanner) hexAt(i int) (int, bool) {
	value := 0
	for _, c := range p.s[i : i+4] {
		var d int
		switch {
		case digit(c):
			d = int(c - '0')
		case c >= 'a' && c <= 'f':
			d = int(c-'a') + 10
		case c >= 'A' && c <= 'F':
			d = int(c-'A') + 10
		default:
			return 0, false
		}
		value = value<<4 | d
	}
	return value, true
}

// object is _parse_object: i is just past "{".
func (p pyScanner) object(i int) (int, *pyScanError) {
	const name = "Expecting property name enclosed in double quotes"
	i = p.ws(i)
	if p.at(i) == '}' {
		return i + 1, nil
	}
	for {
		if p.at(i) != '"' {
			return 0, &pyScanError{name, i}
		}
		keyStart := i
		next, e := p.str(i + 1)
		if e != nil {
			return 0, e
		}
		if i = p.ws(next); p.at(i) != ':' {
			return 0, &pyScanError{"Expecting ':' delimiter", i}
		}
		keyEnd, valueStart := next, p.ws(i+1)
		if next, e = p.value(valueStart); e != nil {
			return 0, e
		}
		if p.depth == 1 && p.field != nil {
			p.field.capture(p.s[keyStart:keyEnd], p.s[valueStart:next])
		}
		switch i = p.ws(next); p.at(i) {
		case '}':
			return i + 1, nil
		case ',':
			i = p.ws(i + 1)
		default:
			return 0, &pyScanError{"Expecting ',' delimiter", i}
		}
	}
}

// array is _parse_array: i is just past "[".
func (p pyScanner) array(i int) (int, *pyScanError) {
	i = p.ws(i)
	if p.at(i) == ']' {
		return i + 1, nil
	}
	for {
		next, e := p.value(i)
		if e != nil {
			return 0, e
		}
		switch i = p.ws(next); p.at(i) {
		case ']':
			return i + 1, nil
		case ',':
			i = p.ws(i + 1)
		default:
			return 0, &pyScanError{"Expecting ',' delimiter", i}
		}
	}
}
