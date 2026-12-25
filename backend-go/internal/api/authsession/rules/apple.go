package rules

import (
	"encoding/json"
	"strings"
)

// DefaultMobileRedirect is the mobile app's redirect URI, the only one for which a browser
// request without PKCE gets the expired-link page (routers/auth.py:44, 376).
const DefaultMobileRedirect = "omi://auth/callback"

// AppleUserName reads the display name from the "user" form field Apple posts on a first
// authorization: {"name": {"firstName": ..., "lastName": ...}}. Anything else is no name
// (Python's _parse_apple_user_name, routers/auth.py:508). Only string name parts count.
func AppleUserName(userJSON string) (string, bool) {
	if userJSON == "" {
		return "", false
	}
	// Python's json.loads uses case-sensitive keys and keeps the last duplicate
	// object. Decoding into a struct would fold case and merge duplicate objects.
	var user, name map[string]json.RawMessage
	if json.Unmarshal([]byte(userJSON), &user) != nil || json.Unmarshal(user["name"], &name) != nil {
		return "", false
	}
	parts := make([]string, 0, 2)
	for _, key := range []string{"firstName", "lastName"} {
		var part string
		if raw, ok := name[key]; ok && json.Unmarshal(raw, &part) != nil {
			return "", false
		}
		if trimmed := strings.TrimSpace(part); trimmed != "" {
			parts = append(parts, trimmed)
		}
	}
	if len(parts) == 0 {
		return "", false
	}
	return strings.Join(parts, " "), true
}
