package convwritestore

import "strings"

// projectStarred blanks a placeholder title on the wire copy only.
func projectStarred(out, m row) {
	if strings.TrimSpace(str(m["user_title"])) != "" {
		return
	}
	notes := obj(out["structured"])
	title := strings.Join(strings.Fields(strings.ToLower(str(notes["title"]))), " ")
	if suffix, ok := strings.CutPrefix(title, "discussion "); ok && (suffix == "notes" || strings.Trim(suffix, "0123456789") == "") && emptyNotes(notes) {
		notes["title"] = ""
	}
}

func emptyNotes(notes row) bool {
	for _, k := range []string{"gist", "overview"} {
		if strings.TrimSpace(str(notes[k])) != "" {
			return false
		}
	}
	for _, item := range list(notes["sections"]) {
		if strings.TrimSpace(str(obj(item)["body_markdown"])) != "" {
			return false
		}
	}
	return len(list(notes["events"])) == 0 && len(list(notes["action_items"])) == 0
}
