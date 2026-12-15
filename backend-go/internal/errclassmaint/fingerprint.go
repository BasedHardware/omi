package errclassmaint

import (
	"cmp"
	"fmt"
	"regexp"
	"strconv"
	"strings"
	"time"
	"unicode"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/errclassmaint/rules"
)

// Entry holds the Cloud Logging fields the oracle uses. Entries stay in memory for one run.
type Entry struct {
	Text      string         `json:"textPayload"`
	JSON      map[string]any `json:"jsonPayload"`
	Proto     map[string]any `json:"protoPayload"`
	LogName   string         `json:"logName"`
	Timestamp string         `json:"timestamp"`
	Resource  struct {
		Labels map[string]string `json:"labels"`
	} `json:"resource"`
}

const (
	word               = `[\p{L}\p{N}_]`
	space              = `[\p{Z}\t\r\n\f\v\x1c-\x1f\x85]`
	exceptionSuffix    = `(?:Error|Exception|Conflict|Interrupt|Exit|Failure|Cancelled|Timeout|Refused|Denied|Expired|Reset)`
	exceptionName      = `([A-Za-z_][\p{L}\p{N}_.]*` + exceptionSuffix + `)`
	framePattern       = `File "([^"]+)", line (\p{Nd}+), in (` + word + `+)`
	tracebackStart     = "Traceback (most recent call last):"
	fingerprintMax     = 120
	labelTemplateMax   = 60
	messageTemplateMax = 100
)

var (
	levelLogger = regexp.MustCompile(`^(DEBUG|INFO|WARNING|ERROR|CRITICAL)(?::|` + space + `)` + space +
		`*([A-Za-z_][\p{L}\p{N}_.]*)?(?::|` + space + `)` + space + `*(.*)`)
	exception  = regexp.MustCompile(`(?m)^` + exceptionName + space + `*(?::|$)`)
	excLine    = regexp.MustCompile(`^` + exceptionName + space + `*:`)
	frame      = regexp.MustCompile(framePattern)
	frameLine  = regexp.MustCompile(`^` + space + `+` + framePattern)
	siteField  = regexp.MustCompile(`site=([\p{L}\p{N}_./:-]+)`)
	pyLocation = regexp.MustCompile(`([\p{L}\p{N}_./-]+\.py):(\p{Nd}+)`)
	uuid       = regexp.MustCompile(`[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}`)
	email      = regexp.MustCompile(`[\p{L}\p{N}_.+-]+@[\p{L}\p{N}_-]+\.[\p{L}\p{N}_.-]+`)
	fuid       = regexp.MustCompile(`[A-Za-z0-9]{28}`)
	base62     = regexp.MustCompile(`[A-Za-z0-9]{20,}`)
	ip         = regexp.MustCompile(`\p{Nd}{1,3}(?:\.\p{Nd}{1,3}){3}`)
	hexBlob    = regexp.MustCompile(`[0-9a-fA-F]{12,}`)
	slug       = regexp.MustCompile(`[A-Za-z0-9_-]*\p{Nd}{4,}[A-Za-z0-9_-]*`)
	quoted     = regexp.MustCompile(`'[^']*'|"[^"]*"`)
	number     = regexp.MustCompile(`\p{Nd}+(?:\.\p{Nd}+)?`)
)

func entryText(e Entry) string {
	if e.Text != "" {
		return e.Text
	}
	if message, ok := e.JSON["message"]; ok {
		return logText(message)
	}
	var parts []string
	if status := logField(e.Proto, "statusMessage"); status != "" {
		parts = append(parts, status)
	}
	if url := logField(e.Proto, "requestUrl"); url != "" {
		parts = append(parts, "url "+urlPath(url))
	}
	return strings.Join(parts, "\n")
}

func logField(payload map[string]any, name string) string {
	value := payload[name]
	switch value {
	case nil, false, "", float64(0):
		return ""
	default:
		return logText(value)
	}
}

func logText(value any) string {
	switch value {
	case nil:
		return "None"
	case true:
		return "True"
	case false:
		return "False"
	default:
		return fmt.Sprint(value)
	}
}

func urlPath(value string) string {
	value, _, _ = strings.Cut(value, "#")
	value, _, _ = strings.Cut(value, "?")
	scheme, rest, found := strings.Cut(value, ":")
	if found && scheme != "" && !strings.Contains(scheme, "/") {
		value = rest
	}
	if strings.HasPrefix(value, "//") {
		_, after, hasPath := strings.Cut(value[2:], "/")
		value = ""
		if hasPath {
			value = "/" + after
		}
	}
	switch strings.ToLower(scheme) {
	case "", "http", "https", "ftp", "rtsp", "sips", "sip", "sftp":
		lastSlash := strings.LastIndexByte(value, '/')
		if param := strings.IndexByte(value[lastSlash+1:], ';'); param >= 0 {
			value = value[:lastSlash+1+param]
		}
	}
	return value
}

func loggerFor(e Entry) string {
	if logger := logField(e.JSON, "logger"); logger != "" {
		return logger
	}
	var decoded strings.Builder
	for i := 0; i < len(e.LogName); i++ {
		if e.LogName[i] == '%' && i+2 < len(e.LogName) {
			if n, err := strconv.ParseUint(e.LogName[i+1:i+3], 16, 8); err == nil {
				decoded.WriteByte(byte(n))
				i += 2
				continue
			}
		}
		decoded.WriteByte(e.LogName[i])
	}
	name := strings.ToValidUTF8(decoded.String(), "�")
	if name == "" {
		return "-"
	}
	return afterLast(name, "/")
}

func afterLast(value, separator string) string { return value[strings.LastIndex(value, separator)+1:] }

func location(text string, payload map[string]any) string {
	if matches := frame.FindAllStringSubmatch(text, -1); len(matches) != 0 {
		m := matches[len(matches)-1]
		return stripIDs(afterLast(afterLast(m[1], "/"), "\\")) + ":" + m[2]
	}
	if m := firstAtBoundary(text, siteField); m != nil {
		return stripIDs(m[1])
	}
	for _, key := range []string{"site", "location", "where"} {
		if site := logField(payload, key); site != "" {
			return stripIDs(site)
		}
	}
	if m := firstAtBoundary(text, pyLocation); m != nil {
		return stripIDs(afterLast(m[1], "/")) + ":" + m[2]
	}
	return ""
}

func pythonSpace(r rune) bool { return unicode.IsSpace(r) || r >= 0x1c && r <= 0x1f }

func firstLine(text string) string {
	for line := range strings.FieldsFuncSeq(text, func(r rune) bool {
		return strings.ContainsRune("\n\r\v\f\x1c\x1d\x1e\x85\u2028\u2029", r)
	}) {
		if line = strings.TrimFunc(line, pythonSpace); line != "" {
			return line
		}
	}
	return ""
}

func feature(e Entry) rules.Observation {
	text := entryText(e)
	first := firstLine(text)
	level, source, message := "?", loggerFor(e), text
	if m := levelLogger.FindStringSubmatch(first); m != nil {
		level, source, message = m[1], cmp.Or(m[2], source), m[3]
	}
	source = stripIDs(source)
	o := rules.Observation{
		Level: level, Timestamp: e.Timestamp,
		Service: cmp.Or(e.Resource.Labels["service_name"], e.Resource.Labels["container_name"], "?"),
	}
	if matches := exception.FindAllStringSubmatch(text, -1); len(matches) != 0 {
		name := afterLast(matches[len(matches)-1][1], ".")
		site := stripIDs(location(text, e.JSON))
		o.Fingerprint = prefix(name+"|"+cmp.Or(site, "-")+"|"+source, fingerprintMax)
		o.Label = name + " at " + cmp.Or(site, "?") + " [" + source + "]"
		return o
	}
	template := cmp.Or(prefix(normalize(cmp.Or(message, first)), messageTemplateMax), "<empty>")
	o.Fingerprint = prefix(stripIDs(level+"|"+template+"|"+source), fingerprintMax)
	o.Label = stripIDs(level + " " + source + ": " + prefix(template, labelTemplateMax))
	return o
}

func prefix(value string, limit int) string {
	for i := range value {
		if limit == 0 {
			return value[:i]
		}
		limit--
	}
	return value
}

func wordRune(r rune) bool { return unicode.IsLetter(r) || unicode.IsNumber(r) || r == '_' }

func wordBoundary(text string, at int) bool {
	before, _ := utf8.DecodeLastRuneInString(text[:at])
	after, _ := utf8.DecodeRuneInString(text[at:])
	return wordRune(before) != wordRune(after)
}

func firstAtBoundary(text string, re *regexp.Regexp) []string {
	for at := 0; at < len(text); {
		m := re.FindStringSubmatchIndex(text[at:])
		if m == nil {
			break
		}
		if wordBoundary(text, at+m[0]) {
			return re.FindStringSubmatch(text[at+m[0] : at+m[1]])
		}
		at = nextBoundary(text, at+m[0])
	}
	return nil
}

func replaceWords(text string, re *regexp.Regexp, replacement string) string {
	var out strings.Builder
	written := 0
	for at := 0; at < len(text); {
		match := re.FindStringIndex(text[at:])
		if match == nil {
			break
		}
		start, end := at+match[0], at+match[1]
		if wordBoundary(text, start) && wordBoundary(text, end) {
			out.WriteString(text[written:start])
			out.WriteString(replacement)
			written, at = end, end
			continue
		}
		at = nextBoundary(text, start)
	}
	out.WriteString(text[written:])
	return out.String()
}

func nextBoundary(text string, at int) int {
	for at < len(text) {
		_, size := utf8.DecodeRuneInString(text[at:])
		at += size
		if wordBoundary(text, at) {
			break
		}
	}
	return at
}

func stripIDs(text string) string {
	text = uuid.ReplaceAllString(text, "<uid>")
	text = email.ReplaceAllString(text, "<email>")
	text = replaceWords(text, fuid, "<fuid>")
	text = replaceWords(text, base62, "<id>")
	text = replaceWords(text, ip, "<ip>")
	return replaceWords(text, hexBlob, "<hex>")
}

// Python's SLUG_RE backtracks over dashes only when needed to reach a
// word boundary. A dash beside a Unicode letter can itself be at the boundary.
func replaceSlugs(text string) string {
	var out strings.Builder
	written := 0
	for _, match := range slug.FindAllStringIndex(text, -1) {
		start, end := match[0], match[1]
		if !wordBoundary(text, start) {
			start = end - len(strings.TrimLeft(text[start:end], "-"))
		}
		if !wordBoundary(text, end) {
			end = start + len(strings.TrimRight(text[start:end], "-"))
		}
		if !wordBoundary(text, start) || !wordBoundary(text, end) ||
			!strings.ContainsFunc(text[start:end], func(r rune) bool { return r >= 'A' && r <= 'Z' || r >= 'a' && r <= 'z' }) {
			continue
		}
		out.WriteString(text[written:start])
		out.WriteString("<id>")
		written = end
	}
	out.WriteString(text[written:])
	return out.String()
}

func normalize(text string) string {
	text = replaceSlugs(stripIDs(text))
	text = quoted.ReplaceAllString(text, "<q>")
	text = replaceWords(text, number, "<n>")
	return strings.Join(strings.FieldsFunc(text, pythonSpace), " ")
}

// EvaluateWindow is the pure Python evaluate_window port over Cloud Logging entries.
// Entries are in stream order. Use the reader to merge the two logging passes.
func EvaluateWindow(entries []Entry, baseline rules.Baseline, now time.Time) rules.Result {
	return rules.Evaluate(observations(entries), baseline, now)
}
