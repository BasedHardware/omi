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
	var user struct {
		Name *struct {
			First *string `json:"firstName"`
			Last  *string `json:"lastName"`
		} `json:"name"`
	}
	if err := json.Unmarshal([]byte(userJSON), &user); err != nil || user.Name == nil {
		return "", false
	}
	parts := make([]string, 0, 2)
	for _, p := range []*string{user.Name.First, user.Name.Last} {
		if p == nil {
			continue
		}
		if trimmed := strings.TrimSpace(*p); trimmed != "" {
			parts = append(parts, trimmed)
		}
	}
	if len(parts) == 0 {
		return "", false
	}
	return strings.Join(parts, " "), true
}
