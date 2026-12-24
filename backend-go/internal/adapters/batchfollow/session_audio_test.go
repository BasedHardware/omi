package batchfollow

import (
	"encoding/base64"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"google.golang.org/api/cloudtasks/v2"
	"google.golang.org/api/option"

	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

func TestSendAudioNamesOneTaskPerRevisionAndRetry(t *testing.T) {
	var names, bodies []string
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		var request cloudtasks.CreateTaskRequest
		if err := json.NewDecoder(r.Body).Decode(&request); err != nil {
			t.Error(err)
			return
		}
		body, err := base64.StdEncoding.DecodeString(request.Task.HttpRequest.Body)
		if err != nil || request.Task.ScheduleTime != "" || request.Task.HttpRequest.OidcToken.Audience != "https://example.org/v2/enrichment/run" {
			t.Errorf("task = %+v %v", request.Task, err)
		}
		_, name, _ := strings.Cut(request.Task.Name, "/tasks/")
		names, bodies = append(names, name), append(bodies, string(body))
		w.WriteHeader(http.StatusConflict) // The name was already used: the request stands.
	}))
	defer server.Close()
	client, err := cloudtasks.NewService(t.Context(), option.WithEndpoint(server.URL+"/"), option.WithoutAuthentication())
	if err != nil {
		t.Fatal(err)
	}
	out := SessionOutbox{Tasks: &NamedTasks{Client: client, Project: "test", Location: "region"}}
	out.Policy.Default = Dispatch{Queue: "queue", Handler: "https://example.org/v2/enrichment/run", Audience: "https://example.org/v2/enrichment/run", InvokerSA: "tasks@example.org"}
	a := queuetest.Admitting(t, "owner")
	for _, retry := range []time.Time{{}, {}, time.Unix(900, 0)} {
		if err := out.SendAudio(t.Context(), a, "owner", "bss_a", 3, retry); err != nil {
			t.Fatal(err)
		}
	}
	if names[0] != names[1] || names[2] != names[0]+"-900" || !strings.HasSuffix(names[0], "-3") || strings.Contains(names[0], "owner") {
		t.Fatalf("names = %v", names)
	}
	// backend/routers/enrichment.py accepts exactly this shape.
	if bodies[0] != `{"kind":"go_session_audio","uid":"owner","session":"bss_a"}` {
		t.Fatalf("body = %s", bodies[0])
	}
}
