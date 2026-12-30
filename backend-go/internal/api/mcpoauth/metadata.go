package mcpoauth

import (
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/api/mcpoauth/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// MetadataConfig is the discovery documents' whole input. Python reads the same two
// values from env at import (backend/utils/mcp_server/metadata.py,
// backend/database/mcp_oauth.py); no document field derives from the request's host
// or scheme.
type MetadataConfig struct {
	// Issuer is MCP_AUTHORIZATION_SERVER_URL; empty means https://api.omi.me.
	Issuer string
	// Resource is MCP_RESOURCE_URL; empty means https://api.omi.me/v1/mcp.
	Resource string
}

// MetadataDeclaration is the mcp-metadata unit's route list, with no configuration.
func MetadataDeclaration() apix.Unit { return metadataUnit(MetadataConfig{}) }

// MetadataUnit serves only the RFC 8414 and RFC 9728 discovery documents (GET and the
// HEAD routes Python declares). Token issuance and authorization remain on Python.
func MetadataUnit(cfg MetadataConfig) (apix.Unit, error) { return metadataUnit(cfg), nil }

func metadataUnit(cfg MetadataConfig) apix.Unit {
	var r routes
	r.wellKnown(cfg.Issuer, cfg.Resource)
	return apix.Unit{Name: "mcp-metadata", Reasons: Reasons(), Routes: r}
}

const (
	defaultIssuer   = "https://api.omi.me"
	defaultResource = "https://api.omi.me/v1/mcp"
)

// canonicalResource is backend/config/mcp_resource_urls.py canonical_mcp_resource_url:
// drop one trailing slash, then a /sse suffix.
func canonicalResource(resource string) string {
	if len(resource) > 1 && strings.HasSuffix(resource, "/") {
		resource = resource[:len(resource)-1]
	}
	return strings.TrimSuffix(resource, "/sse")
}

// The documents are structs so they encode in Python's key order, byte for byte.
type protectedResourceDocument struct {
	Resource               string   `json:"resource"`
	AuthorizationServers   []string `json:"authorization_servers"`
	ScopesSupported        []string `json:"scopes_supported"`
	BearerMethodsSupported []string `json:"bearer_methods_supported"`
	ResourceDocumentation  string   `json:"resource_documentation"`
}

type authorizationServerDocument struct {
	Issuer                                     string   `json:"issuer"`
	AuthorizationEndpoint                      string   `json:"authorization_endpoint"`
	TokenEndpoint                              string   `json:"token_endpoint"`
	ResponseTypesSupported                     []string `json:"response_types_supported"`
	GrantTypesSupported                        []string `json:"grant_types_supported"`
	CodeChallengeMethodsSupported              []string `json:"code_challenge_methods_supported"`
	TokenEndpointAuthMethodsSupported          []string `json:"token_endpoint_auth_methods_supported"`
	ScopesSupported                            []string `json:"scopes_supported"`
	AuthorizationResponseIssParameterSupported bool     `json:"authorization_response_iss_parameter_supported"`
	ClientIDMetadataDocumentSupported          bool     `json:"client_id_metadata_document_supported"`
}

// wellKnown adds GET and HEAD for each discovery path, in Python's order
// (backend/routers/mcp_sse.py oauth_protected_resource_metadata and
// oauth_authorization_server_metadata). The unqualified root describes the legacy
// /sse resource, as Python's does.
func (r *routes) wellKnown(issuer, resource string) {
	if issuer == "" {
		issuer = defaultIssuer
	}
	if resource == "" {
		resource = defaultResource
	}
	resource = canonicalResource(resource)
	const root = "/.well-known/oauth-protected-resource"
	type document struct {
		path string
		body any
	}
	var docs []document
	for _, path := range []string{root, root + "/v1/mcp", root + "/v1/mcp/sse"} {
		described := resource + "/sse"
		if path == root+"/v1/mcp" {
			described = resource
		}
		docs = append(docs, document{path, protectedResourceDocument{described, []string{issuer}, rules.SupportedScopes(), []string{"header"}, "https://docs.omi.me/doc/developer/mcp/setup"}})
	}
	docs = append(docs, document{"/.well-known/oauth-authorization-server", authorizationServerDocument{
		issuer, issuer + "/authorize", issuer + "/token", []string{"code"}, []string{"authorization_code", "refresh_token"},
		[]string{"S256"}, []string{"client_secret_post", "none"}, rules.SupportedScopes(), true, true,
	}})
	for _, d := range docs {
		r.add("GET", d.path, public(), apix.SurfaceWellKnown, apix.DomainAuth, read, constant(output{Body: d.body}))
		// Starlette's Response(status_code=200): Content-Length 0, no Content-Type.
		r.add("HEAD", d.path, public(), apix.SurfaceWellKnown, apix.DomainAuth, read, constant(output{Status: 200, Raw: []byte{}}))
	}
}
