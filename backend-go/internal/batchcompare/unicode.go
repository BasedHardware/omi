package batchcompare

import "strconv"

// encoding/json replaces lone surrogate escapes with U+FFFD. Check those escapes
// before decoding so malformed input cannot become a different valid record.
func validSurrogates(raw []byte) bool {
	for i := 0; i+1 < len(raw); i++ {
		if raw[i] != '\\' {
			continue
		}
		i++
		value, ok := surrogateAt(raw, i)
		if !ok {
			continue
		}
		if value >= 0xdc00 || i+10 >= len(raw) || raw[i+5] != '\\' {
			return false
		}
		low, ok := surrogateAt(raw, i+6)
		if !ok || low < 0xdc00 {
			return false
		}
		i += 10
	}
	return true
}

func surrogateAt(raw []byte, offset int) (uint64, bool) {
	if offset+4 >= len(raw) || raw[offset] != 'u' {
		return 0, false
	}
	value, err := strconv.ParseUint(string(raw[offset+1:offset+5]), 16, 16)
	return value, err == nil && value >= 0xd800 && value <= 0xdfff
}
