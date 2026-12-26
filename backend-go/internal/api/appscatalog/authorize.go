package appscatalog

import (
	"bytes"
	"context"
	"crypto/rand"
	_ "embed"
	"encoding/base64"
	"slices"
	"strings"
	"text/template"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

//go:embed authorize.html
var consentHTML string

// FirebaseWeb is the browser configuration rendered in the consent page.
type FirebaseWeb struct{ APIKey, Domain, Project string }

type consentPage struct {
	FirebaseWeb
	ID, Name, Initial, Image, State, Token string
	Permissions                            []string
}

// AuthorizeUnit serves the initial page. Token exchange remains a separate endpoint.
func AuthorizeUnit(catalog Catalog, creators Creators, web FirebaseWeb) apix.Unit {
	consent := template.Must(template.New("authorize").Parse(strings.TrimSuffix(consentHTML, "\n")))

	p := policy(false, apix.EffectPureRead)
	p.Surface, p.DataDomain = apix.SurfaceOAuth, apix.DomainAuth
	h := func(ctx context.Context, call apix.Call, in apix.Input) (apix.Output, error) {
		q := query{in: in}
		id, ok := q.last("app_id")
		if !ok {
			return apix.Output{}, apix.Invalid(apix.Issue{Type: "missing", Loc: []any{"query", "app_id"}, Msg: "Field required"})
		}
		app, found, err := catalog.ByID(ctx, call, id)
		if err != nil {
			return apix.Output{}, err
		}
		if !found {
			return apix.Output{}, notFound()
		}
		if owner := app.owner(); owner != "" {
			blocked, readErr := creators.Deleting(ctx, call, []string{owner})
			if readErr != nil {
				return apix.Output{}, readErr
			}
			if blocked[owner] {
				return apix.Output{}, notFound()
			}
		}
		if app.Integration == nil {
			return apix.Output{}, refusal(400, apix.ReasonInvalidRequest, "App does not support external integration")
		}
		if text(app.Integration.AppHomeURL) == "" {
			return apix.Output{}, refusal(400, apix.ReasonInvalidRequest, "App home URL not configured for this app.")
		}
		state, ok := q.last("state")
		if !ok {
			state = "None"
		}
		return renderConsent(consent, web, app, id, state)
	}
	return apix.Unit{Name: "app-oauth", Reasons: []apix.Reason{ReasonAppNotFound}, Routes: []apix.Route{{Method: "GET", Pattern: "/v1/oauth/authorize", Policy: p, Handle: h}}}
}

func renderConsent(consent *template.Template, web FirebaseWeb, app App, id, state string) (apix.Output, error) {
	var data [32]byte
	rand.Read(data[:])
	token := base64.RawURLEncoding.EncodeToString(data[:])
	initial := ""
	for _, r := range app.Name {
		initial = string(r)
		break
	}
	page := consentPage{web, id, app.Name, initial, app.Image, state, token, permissions(app)}
	var buf bytes.Buffer
	if err := consent.Execute(&buf, page); err != nil {
		return apix.Output{}, err
	}
	return apix.Output{Raw: buf.Bytes(), Header: map[string]string{"Content-Type": "text/html; charset=utf-8", "Set-Cookie": "omi_oauth_csrf=" + token + "; HttpOnly; Max-Age=600; Path=/; SameSite=strict; Secure"}}, nil
}

func permissions(a App) []string {
	var result []string
	add := func(s string) {
		if s != "" && !slices.Contains(result, s) {
			result = append(result, s)
		}
	}
	if a.has("chat") {
		add("Engage in chat conversations with Omi.")
	}
	if a.has("memories") {
		add("Access and manage your conversations.")
	}
	if a.has("external_integration") {
		add(map[string]string{"audio_bytes": "Process audio data in real-time.", "memory_creation": "Trigger actions when new conversations are created.", "transcript_processed": "Trigger actions when live transcripts are processed."}[text(a.Integration.TriggersOn)])
		actions := map[string]string{"create_conversation": "Create new conversations on your behalf.", "create_facts": "Create new memories for you.", "read_conversations": "Access and read your conversation history.", "read_memories": "Access and read your stored memories.", "read_tasks": "Access and read your stored tasks."}
		for _, action := range a.Integration.Actions {
			add(actions[action])
		}
	}
	if a.has("proactive_notification") && a.Notification != nil {
		for _, scope := range []struct{ key, description string }{{"user_name", "Access your user name for notifications."}, {"user_facts", "Access your facts for notifications."}, {"user_context", "Access your conversation context for notifications."}, {"user_chat", "Access your chat history for notifications."}} {
			if slices.Contains(a.Notification.Scopes, scope.key) {
				add(scope.description)
			}
		}
	}
	if len(result) == 0 {
		add("Access your basic Omi profile information.")
	}
	return result
}
