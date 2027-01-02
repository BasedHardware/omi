package apidreplay

import (
	"io"
	"net/http"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/appsstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/safehttp"
)

func TestAppInstallsPython(t *testing.T) {
	t.Parallel()
	replay(t, unpackCases(t, "app-installs"), func(t *testing.T, e env) apix.Unit {
		t.Helper()
		return appscatalog.InstallUnit(appsstore.New(e.Docs, e.Redis, e.Clock), appscatalog.Config{}, appsstore.SetupTransport(installStub{t}))
	})
}

type installStub struct{ t *testing.T }

func (s installStub) RoundTrip(r *http.Request) (*http.Response, error) {
	if r.URL.Host != "setup.example.test" || !strings.HasPrefix(r.URL.RawQuery, "keep=1&uid="+caseUID) || strings.Count(r.URL.RawQuery, "uid=") != 1 {
		s.t.Errorf("unexpected setup URL: %s", r.URL)
	}
	status := 200
	body := `{"is_setup_completed":false}`
	switch r.URL.Path {
	case "/ok":
		body = `{"is_setup_completed":true}`
	case "/outage":
		status = 503
	case "/garbage":
		body = "invalid"
	case "/unsafe":
		return nil, safehttp.ErrUnsafeAddress
	}
	return &http.Response{StatusCode: status, Body: io.NopCloser(strings.NewReader(body))}, nil
}
