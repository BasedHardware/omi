package rules

import (
	"strconv"
	"strings"
)

// PythonInt is int(text) for a decimal string: surrounding whitespace, one sign and single
// underscores between digits are allowed. It reports false where Python raises ValueError
// and for a value outside int64.
func PythonInt(text string) (int64, bool) {
	text = strings.TrimSpace(text)
	negative := strings.HasPrefix(text, "-")
	if negative || strings.HasPrefix(text, "+") {
		text = text[1:]
	}
	if text == "" || text[0] == '_' || text[len(text)-1] == '_' || strings.Contains(text, "__") {
		return 0, false
	}
	text = strings.ReplaceAll(text, "_", "")
	for index := 0; index < len(text); index++ {
		if text[index] < '0' || text[index] > '9' {
			return 0, false
		}
	}
	value, err := strconv.ParseInt(text, 10, 64)
	if err != nil {
		return 0, false
	}
	if negative {
		value = -value
	}
	return value, true
}

// ParseClientBuild is parse_client_build (backend/utils/account_cutover/control.py): the
// numeric build of an X-App-Build value or of a "version+build" X-App-Version value, as
// its canonical decimal text. A negative or non-numeric build is no build.
func ParseClientBuild(raw string) (string, bool) {
	text := strings.TrimSpace(raw)
	if text == "" {
		return "", false
	}
	if index := strings.LastIndex(text, "+"); index >= 0 {
		text = text[index+1:]
	}
	value, ok := PythonInt(text)
	if !ok || value < 0 {
		return "", false
	}
	return strconv.FormatInt(value, 10), true
}

// maxLabelLength is MAX_LABEL_LENGTH in backend/utils/product_metrics.py.
const maxLabelLength = 32

// safeLabel is sanitize_label: a short ASCII token, or "unknown".
func safeLabel(value string) string {
	if value == "" || PythonLen(value) > maxLabelLength {
		return "unknown"
	}
	for index := 0; index < len(value); index++ {
		c := value[index]
		letter := (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9')
		if !letter && c != '_' && c != '.' && c != '+' && c != '-' {
			return "unknown"
		}
	}
	return value
}

// isReleaseVersion matches _VERSION: three dotted digit runs of 1-3, 1-3 and 1-5 digits,
// optionally followed by a plus sign and a build of 1-10 digits.
func isReleaseVersion(label string) bool {
	version, build, hasBuild := strings.Cut(label, "+")
	if hasBuild && !digitRun(build, 10) {
		return false
	}
	parts := strings.Split(version, ".")
	return len(parts) == 3 && digitRun(parts[0], 3) && digitRun(parts[1], 3) && digitRun(parts[2], 5)
}

// digitRun reports whether text is one to high decimal digits.
func digitRun(text string, high int) bool {
	if text == "" || len(text) > high {
		return false
	}
	for index := range len(text) {
		if text[index] < '0' || text[index] > '9' {
			return false
		}
	}
	return true
}

// AppBuild is sanitize_app_build without its process-lifetime cap: the first value that
// carries a numeric build wins; otherwise the first value that is a dotted release version;
// otherwise "unknown". Values are tried in the order given.
func AppBuild(values ...string) string {
	fallback := ""
	for _, raw := range values {
		if raw == "" {
			continue
		}
		if build, ok := ParseClientBuild(raw); ok {
			return build
		}
		if label := safeLabel(raw); fallback == "" && isReleaseVersion(label) {
			fallback = label
		}
	}
	if fallback != "" {
		return fallback
	}
	return "unknown"
}
