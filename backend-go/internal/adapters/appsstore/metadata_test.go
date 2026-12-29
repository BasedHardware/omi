package appsstore_test

import (
	"io"
	"net/http"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/appsstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

type discoveryResponses map[string]string

func (responses discoveryResponses) RoundTrip(req *http.Request) (*http.Response, error) {
	body, ok := responses[req.Method+" "+req.URL.String()]
	status := http.StatusOK
	if !ok {
		status = http.StatusNotFound
	}
	return &http.Response{StatusCode: status, Body: io.NopCloser(strings.NewReader(body)), Request: req}, nil
}

func TestDiscoveryUsesOnlyTheRelevantFieldsOfEachDocument(t *testing.T) {
	t.Parallel()
	const origin = "https://app.example.test"
	const issuer = "https://login.example.test"
	const resource = "GET " + origin + "/.well-known/oauth-protected-resource/mcp"
	const authorization = "/.well-known/oauth-authorization-server"
	const valid = `{"authorization_endpoint":"https://login.example.test/auth","token_endpoint":"https://login.example.test/token","authorization_servers":"ignored"}`
	for name, test := range map[string]struct {
		responses discoveryResponses
		want      string
	}{
		"mixed issuers": {discoveryResponses{
			resource:                        `{"authorization_servers":["https://login.example.test",42],"token_endpoint":false}`,
			"GET " + issuer + authorization: valid,
		}, issuer + "/auth"},
		"first issuer invalid": {discoveryResponses{
			resource:                        `{"authorization_servers":[42,"https://login.example.test"]}`,
			"GET " + issuer + authorization: valid,
		}, ""},
		"byte order mark":  {discoveryResponses{"GET " + origin + authorization: "\xef\xbb\xbf" + valid}, issuer + "/auth"},
		"wrong field case": {discoveryResponses{"GET " + origin + authorization: strings.Replace(valid, "token_endpoint", "TOKEN_ENDPOINT", 1)}, ""},
	} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			client := appsstore.MetadataClient{Transport: test.responses}
			got := client.Discover(t.Context(), apitest.CallForTest(t, "viewer"), origin+"/mcp")
			if got.Endpoint != test.want {
				t.Errorf("endpoint = %q, want %q", got.Endpoint, test.want)
			}
		})
	}
}
