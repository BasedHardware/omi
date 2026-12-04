package rules

import (
	"math"
	"strings"
	"unicode"
	"unicode/utf8"
)

func optionalID(id string) bool { return id == "" || documentID(id) }

func documentID(id string) bool {
	return utf8.RuneCountInString(id) <= 128 && opaqueID(id, 128*utf8.UTFMax)
}

func opaqueID(id string, maxLength int) bool {
	return id != "" && id != "." && id != ".." && boundedText(id, maxLength) && !strings.Contains(id, "/")
}

func boundedText(s string, limit int) bool {
	return len(s) <= limit && utf8.ValidString(s) && strings.IndexFunc(s, unicode.IsControl) < 0
}

func finite(v float64) bool { return !math.IsInf(v, 0) && !math.IsNaN(v) }
