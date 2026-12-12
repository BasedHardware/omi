package developer

import (
	"slices"
	"strings"
	"unicode"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// checkQueryNames mirrors external_read_contract. Compatibility routes still
// reject search terms in noSearch, even without a name enumerator.
func checkQueryNames(path string, names []string) (int, *apix.Error) {
	var allowed []string
	strict := false
	switch path {
	case userPath + "profile", userPath + "people":
		strict = true
	case userPath + "screen-activity":
		strict = true
		allowed = []string{"start_date", "end_date", "app", "limit", "cursor"}
	case userPath + "memories":
		allowed = []string{"limit", "offset", "categories"}
	case userPath + "conversations":
		allowed = []string{"start_date", "end_date", "categories", "limit", "offset", "include_transcript", "folder_id", "starred", "cursor"}
	case userPath + "conversations/{conversation_id}":
		allowed = []string{"include_transcript"}
	default:
		return 0, nil
	}
	ignored := make(map[string]struct{})
	for _, name := range names {
		if slices.Contains(allowed, name) || cacheBuster(name) {
			continue
		}
		if strict {
			return 0, badRequest("Unknown query parameter. Check the documented parameters.")
		}
		ignored[name] = struct{}{}
	}
	return len(ignored), nil
}

func cacheBuster(name string) bool {
	if name == "_" {
		return true
	}
	normalized := strings.Map(func(r rune) rune {
		if unicode.IsLetter(r) || unicode.IsNumber(r) {
			return unicode.ToLower(r)
		}
		return -1
	}, name)
	switch normalized {
	case "t", "ts", "timestamp", "cb", "cachebust", "cachebuster":
		return true
	}
	return false
}
