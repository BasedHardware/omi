package apidreplay

import (
	"bytes"
	"io"
	"net/http"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/appsstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func TestAppReauthorizePython(t *testing.T) {
	t.Parallel()
	replay(t, unpackCases(t, "app-reauthorize"), func(_ *testing.T, e env) apix.Unit {
		var entropy [96]byte
		for i := range entropy {
			if i < 32 {
				entropy[i] = byte(i)
			} else {
				entropy[i] = byte(i - 32)
			}
		}
		return appscatalog.ReauthorizeUnit(appsstore.New(e.Docs, e.Redis, e.Clock), appsstore.MetadataClient{Transport: metadataStub{}}, bytes.NewReader(entropy[:]).Read)
	})
}

type metadataStub struct{}

func (metadataStub) RoundTrip(req *http.Request) (*http.Response, error) {
	res := &http.Response{Request: req, Header: make(http.Header), StatusCode: http.StatusNotFound}
	body := "{}"
	switch req.URL.Host {
	case "challenge.example.test":
		if req.Method == http.MethodPost {
			res.Header.Add("WWW-Authenticate", `Basic realm="example"`)
			res.Header.Add("WWW-Authenticate", `Bearer resource_metadata="https://fallback.example.test/oauth-protected-resource"`)
			res.StatusCode = http.StatusUnauthorized
		}
	case "redirect.example.test":
		res.Header.Set("Location", "https://login.example.test/meta")
		res.StatusCode = http.StatusFound
	case "fallback.example.test":
		if strings.Contains(req.URL.Path, "oauth-protected-resource") {
			body = `{"authorization_servers":["https://login.example.test"]}`
			res.StatusCode = http.StatusOK
		}
	case "optional.example.test":
		res.StatusCode = http.StatusOK
		body = `{"authorization_endpoint":"https://login.example.test/authorize","token_endpoint":"https://login.example.test/token","scopes_supported":"ab"}`
	case "login.example.test":
		res.StatusCode = http.StatusOK
		body = `{"authorization_endpoint":"https://login.example.test/authorize","token_endpoint":"https://login.example.test/token","scopes_supported":["openid","profile"]}`
	}
	res.Body = io.NopCloser(strings.NewReader(body))
	return res, nil
}
