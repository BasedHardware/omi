package oauth

import (
	"net/url"
	"testing"
)

func TestExchangePreservesOpaqueValues(t *testing.T) {
	const code = "a+b&x=1%20"
	const secret = "#/ +="
	s := Callbacks{BaseURL: "https://example.test/", GoogleID: "id", GoogleSecret: secret, ClickUpID: "id", ClickUpSecret: secret}
	for _, key := range []string{"google_tasks", "clickup"} {
		endpoint, form, ok := s.exchangeRequest(key, code)
		if !ok {
			t.Fatalf("%s configuration rejected", key)
		}
		u, err := url.Parse(endpoint)
		if err != nil {
			t.Fatal(err)
		}
		if key == "clickup" {
			if form != "" || u.Host != "api.clickup.com" {
				t.Fatal("unexpected ClickUp exchange")
			}
			form = u.RawQuery
		} else if u.RawQuery != "" || u.Host != "oauth2.googleapis.com" {
			t.Fatal("unexpected Google exchange")
		}
		values, err := url.ParseQuery(form)
		if err != nil || values.Get("code") != code || values.Get("client_secret") != secret || values.Get("x") != "" {
			t.Fatalf("%s exchange lost opaque values", key)
		}
		if key == "google_tasks" && values.Get("redirect_uri") != "https://example.test/v2/integrations/google-tasks/callback" {
			t.Fatal("unexpected redirect")
		}
	}
}
