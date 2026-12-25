package rules

import "strings"

// splitURL is a small reading of an absolute URL: scheme, authority, path, and whether a
// non-empty query or fragment follows. It exists because rules may not import net/url; it
// covers what the release contracts check and nothing more.
type splitURL struct {
	scheme    string
	authority string
	path      string
	params    string
	query     string
	fragment  string
}

func parseURL(raw string) (splitURL, bool) {
	scheme, rest, ok := strings.Cut(raw, "://")
	if !ok || scheme == "" {
		return splitURL{}, false
	}
	u := splitURL{scheme: strings.ToLower(scheme)}
	rest, u.fragment, _ = strings.Cut(rest, "#")
	rest, u.query, _ = strings.Cut(rest, "?")
	slash := strings.IndexByte(rest, '/')
	if slash < 0 {
		u.authority = rest
		return u, true
	}
	u.authority, u.path = rest[:slash], rest[slash:]
	// Parameters of the last path segment (";x") are split off, as urllib.parse.urlparse does.
	if last := strings.LastIndexByte(u.path, '/'); strings.IndexByte(u.path[last:], ';') >= 0 {
		semi := last + strings.IndexByte(u.path[last:], ';')
		u.path, u.params = u.path[:semi], u.path[semi+1:]
	}
	return u, true
}

// unquote decodes %XX escapes; a malformed escape is left as it is.
func unquote(s string) string {
	if !strings.Contains(s, "%") {
		return s
	}
	var b strings.Builder
	for i := 0; i < len(s); i++ {
		if s[i] == '%' && i+2 < len(s) && isHex(s[i+1]) && isHex(s[i+2]) {
			b.WriteByte(unhex(s[i+1])<<4 | unhex(s[i+2]))
			i += 2
			continue
		}
		b.WriteByte(s[i])
	}
	return strings.ToValidUTF8(b.String(), "�")
}

func isHex(c byte) bool {
	return (c >= '0' && c <= '9') || (c >= 'a' && c <= 'f') || (c >= 'A' && c <= 'F')
}

func unhex(c byte) byte {
	switch {
	case c >= 'a':
		return c - 'a' + 10
	case c >= 'A':
		return c - 'A' + 10
	}
	return c - '0'
}

const releaseDownloadPrefix = "/BasedHardware/omi/releases/download/"

// requireAssetURL checks that a manifest URL is the named asset of the manifest's own
// release on github.com, with no credentials, query or fragment.
func requireAssetURL(d map[string]any, key, releaseID, asset string) *RefusalError {
	value, err := requireString(d, key)
	if err != nil {
		return err
	}
	u, ok := parseURL(value)
	if !ok || u.scheme != "https" || u.authority != "github.com" || u.query != "" || u.fragment != "" {
		return refuse(RefusalParameter, key+"_not_clean_github_url")
	}
	suffix, ok := strings.CutPrefix(u.path, releaseDownloadPrefix)
	if !ok {
		return refuse(RefusalState, key+"_other_repository")
	}
	tag, name, found := strings.CutLast(suffix, "/")
	if !found {
		return refuse(RefusalState, key+"_no_tag_and_asset")
	}
	if unquote(tag) != releaseID || name != asset {
		return refuse(RefusalState, key+"_other_release_or_asset")
	}
	return nil
}

// isoDateTime reports whether s is a calendar date and a time of day, "YYYY-MM-DD" then any
// one separator then "HH:MM", "HH:MM:SS" or "HH:MM:SS.fraction", with no zone.
func isoDateTime(s string) bool {
	if len(s) < 16 || !isoDate(s[:10]) {
		return false
	}
	clock := s[11:]
	if len(clock) < 5 || clock[2] != ':' || !twoDigitsBelow(clock[:2], 24) || !twoDigitsBelow(clock[3:5], 60) {
		return false
	}
	clock = clock[5:]
	if clock == "" {
		return true
	}
	if len(clock) < 3 || clock[0] != ':' || !twoDigitsBelow(clock[1:3], 60) {
		return false
	}
	clock = clock[3:]
	if clock == "" {
		return true
	}
	fraction := clock[1:]
	return (clock[0] == '.' || clock[0] == ',') && fraction != "" && asciiDigits(fraction) == len(fraction)
}

func isoDate(s string) bool {
	if len(s) != 10 || s[4] != '-' || s[7] != '-' || asciiDigits(s[:4]) != 4 {
		return false
	}
	if !twoDigitsBelow(s[5:7], 13) || !twoDigitsBelow(s[8:10], 32) {
		return false
	}
	year := int(s[0]-'0')*1000 + int(s[1]-'0')*100 + int(s[2]-'0')*10 + int(s[3]-'0')
	month := int(s[5]-'0')*10 + int(s[6]-'0')
	day := int(s[8]-'0')*10 + int(s[9]-'0')
	if year == 0 || month == 0 || day == 0 {
		return false
	}
	days := [...]int{31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31}
	limit := days[month-1]
	if month == 2 && year%4 == 0 && (year%100 != 0 || year%400 == 0) {
		limit = 29
	}
	return day <= limit
}

func twoDigitsBelow(s string, limit int) bool {
	return len(s) == 2 && asciiDigits(s) == 2 && int(s[0]-'0')*10+int(s[1]-'0') < limit
}
