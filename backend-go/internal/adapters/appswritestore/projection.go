package appswritestore

import "encoding/json"

// The projection is a cache for Python readers only. Never authorize a
// mutation using potentially stale ownership or approval from Redis.
func (s Store) warm(id string, app record) error {
	raw, err := json.Marshal(app)
	if err != nil {
		return err
	}
	_, _, err = s.Command("SET", "apps:projection:v2:"+id, string(raw), "EX", "600", "NX")
	return err
}

// The transaction decodes a new map per read. Strip credentials before
// exposing it to the service or serializing it to a shared cache.
func redact(app record) {
	for k := range app {
		switch k {
		case "mcp_oauth_tokens", "oauth_tokens", "client_secret", "oauth_client_secret", "mcp_oauth_client_secret", "access_token", "oauth_access_token", "refresh_token", "oauth_refresh_token", "code_verifier", "pkce_verifier", "pkce_code_verifier":
			delete(app, k)
		}
	}
}

func redactNested(v any) {
	switch item := v.(type) {
	case record:
		redact(item)
		for _, child := range item {
			redactNested(child)
		}
	case []any:
		for _, child := range item {
			redactNested(child)
		}
	}
}
