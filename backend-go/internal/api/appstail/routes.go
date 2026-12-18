package appstail

import "github.com/BasedHardware/omi/backend-go/internal/platform/apix"

// Unit declares the dark routes without performing any I/O.
func Unit(p Ports) apix.Unit {
	return apix.Unit{Name: "appstail", Reasons: Reasons(), Routes: []apix.Route{
		p.route("GET", "/v1/personas", "mine", user),
		p.route("GET", "/v1/apps/{app_id}/backup-audio/{conversation_id}", "audio", plugin),
		p.route("HEAD", "/v1/apps/{app_id}/backup-audio/{conversation_id}", "head", plugin),
		p.route("POST", "/v1/apps/{app_id}/zapier-connection", "zapier", plugin),
		p.route("GET", "/v1/personas/twitter/profile", "profile", user),
		p.route("GET", "/v1/personas/twitter/verify-ownership", "verify", user),
		p.route("POST", "/v1/apps/migrate-owner", "migrate", user),
		p.route("POST", "/v1/apps/mcp", "add", user),
		p.route("GET", "/v1/apps/mcp/callback", "callback", public),
		p.route("POST", "/v1/apps/{app_id}/mcp/authorize", "authorize", user),
		p.route("POST", "/v1/apps/{app_id}/mcp/refresh", "refresh", user),
		p.route("POST", "/v1/apps/tester", "tester", admin),
		p.route("POST", "/v1/apps/tester/access", "grant", admin),
		p.route("DELETE", "/v1/apps/tester/access", "revoke", admin),
		p.route("GET", "/v1/apps/public/unapproved", "pending", admin),
		p.route("PATCH", "/v1/apps/{app_id}/popular", "popular", admin),
		p.route("POST", "/v1/apps/{app_id}/approve", "approve", admin),
		p.route("POST", "/v1/apps/{app_id}/reject", "reject", admin),
		p.route("POST", "/v1/app/thumbnails", "thumbnail", user),
		p.route("DELETE", "/v1/personas/{persona_id}", "deletePersona", admin),
		p.route("GET", "/v1/personas/{persona_id}", "personas", admin),
		p.route("GET", "/v1/apps/{app_id}/keys", "keys", user),
		p.route("GET", "/v1/summary-app-ids", "summaries", admin),
		p.route("POST", "/v1/summary-app-ids/{app_id}", "include", admin),
		p.route("DELETE", "/v1/summary-app-ids/{app_id}", "exclude", admin),
	}}
}
