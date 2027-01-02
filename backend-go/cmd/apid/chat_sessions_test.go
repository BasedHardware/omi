package main

import (
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"slices"
	"strings"
	"testing"
	"time"

	"github.com/google/uuid"

	"github.com/BasedHardware/omi/backend-go/internal/api/chatsessions"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

const sessionOwner = "chat-session-fixture"

func chatRequest(t *testing.T, b docstoretest.Bench, method, query string) []byte {
	t.Helper()
	unit, err := (&batch{docs: b.Store}).chats()
	if err != nil {
		t.Fatal(err)
	}
	handler := apitest.Open(t, unit, apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}}).Handler()
	req := httptest.NewRequestWithContext(t.Context(), method, "/v2/chat-sessions"+query, strings.NewReader("{}"))
	req.Header.Set("Authorization", apitest.Bearer(sessionOwner))
	response := httptest.NewRecorder()
	handler.ServeHTTP(response, req)
	if response.Code != http.StatusOK {
		t.Fatalf("sessions = %d %s", response.Code, response.Body)
	}
	return response.Body.Bytes()
}

func TestCreateSessionUUID(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	var session chatsessions.Session
	if err := json.Unmarshal(chatRequest(t, b, http.MethodPost, ""), &session); err != nil {
		t.Fatal(err)
	}
	id, err := uuid.Parse(session.ID)
	if err != nil || id.Version() != 4 || id.String() != session.ID || !b.Exists(t, "users/"+sessionOwner+"/chat_sessions/"+session.ID) {
		t.Fatalf("session ID = %q, %v", session.ID, err)
	}
}

func TestChatSessionsMessagingRollout(t *testing.T) {
	b := docstoretest.Open(t)
	now := time.Date(2026, 1, 1, 12, 0, 0, 0, time.UTC)
	put := func(doc string, fields map[string]any) {
		t.Helper()
		if _, err := b.Raw.Doc(doc).Set(t.Context(), fields); err != nil {
			t.Fatal(err)
		}
	}
	const root = "users/" + sessionOwner + "/"
	const sessions = root + "chat_sessions/"
	put(root+"channel_links/visible", map[string]any{"visible_in_app": true})
	put(root+"channel_links/hidden", map[string]any{"visible_in_app": false})
	put("users/other/channel_links/foreign", map[string]any{"visible_in_app": true})
	put(sessions+"main", map[string]any{"plugin_id": nil, "updated_at": now, "starred": true})
	put(sessions+"old", map[string]any{"plugin_id": nil, "updated_at": now.Add(-time.Hour), "starred": false})
	put(sessions+"app", map[string]any{"plugin_id": "app", "updated_at": now})
	for _, link := range []string{"visible", "hidden", "foreign"} {
		put(sessions+link, map[string]any{"plugin_id": "channel", "channel_link_id": link, "updated_at": now.Add(time.Hour), "starred": true})
	}
	put(sessions+"legacy", map[string]any{"channel_link_id": "visible", "created_at": now})
	check := func(query string, want ...string) {
		t.Helper()
		var rows []chatsessions.Session
		if err := json.Unmarshal(chatRequest(t, b, http.MethodGet, query), &rows); err != nil {
			t.Fatal(err)
		}
		var ids []string
		for _, row := range rows {
			ids = append(ids, row.ID)
		}
		if !slices.Equal(ids, want) {
			t.Fatalf("%s sessions = %v, want %v", query, ids, want)
		}
	}
	t.Setenv("OMI_ENV_STAGE", "dev")
	t.Setenv("OMI_MESSAGING_CHANNEL_POLICY", `{"telegram":{"enabled":true,"cohort":[]}}`)
	check("", "main", "old")
	put("rollout_cohorts/"+sessionOwner, map[string]any{"cohorts": map[string]any{"dev": map[string]bool{"messaging-telegram": true}}})
	check("", "visible", "main", "legacy", "old")
	check("?limit=2&offset=1", "main", "legacy")
	check("?starred=true", "visible", "main")
	check("?starred=false", "legacy", "old")
	check("?app_id=app", "app")
	t.Setenv("OMI_MESSAGING_CHANNEL_POLICY", `{"telegram":{"enabled":true,"cohort":["chat-session-fixture"]}}`)
	put("rollout_cohorts/"+sessionOwner, map[string]any{"cohorts": map[string]any{"dev": map[string]bool{"messaging-telegram": false}}})
	check("", "main", "old")
	t.Setenv("OMI_MESSAGING_CHANNEL_POLICY", `{"whatsapp":{"enabled":true,"cohort":"*"}}`)
	check("?offset=3", "old")
	t.Setenv("OMI_MESSAGING_CHANNEL_POLICY", `{"telegram":{"enabled":true,"cohort":123}}`)
	check("", "main", "old")
}
