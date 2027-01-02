package apidreplay

import (
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"testing"

	"google.golang.org/api/identitytoolkit/v1"
	"google.golang.org/api/option"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/chatsessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews"
	"github.com/BasedHardware/omi/backend-go/internal/api/chatsessions"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

// parity_id(7, 4) is the first UUID drawn by the share handler after app startup.
const chatToken = "9e25de38cfad471e92bee68708bbe876"

func chatFixtureKey(key string) bool {
	return key == "chat_share:token" || key == "chat_share:"+chatToken || key == "device_tool_inflight:uid-test-other:test"
}

func TestChatData(t *testing.T) {
	t.Parallel()
	records := pythonRecords(t)
	replay(t, unpackCases(t, "chat-data"), func(t *testing.T, e env) apix.Unit {
		t.Helper()
		codec := crypt.New("test-encryption-secret-for-e2e-testing-32chars!")
		s := chatsessionstore.New(e.Docs, e.Clock, func() string { return "9e25de38-cfad-471e-92be-e68708bbe876" }, &codec).WithDeviceResults(e.Redis)
		s.HistoryPayload = func(context.Context, apix.Call) string { return e.historyPayload }
		s.HistoryHidden = conversationviews.ChatHistoryHidden
		s.WithThumbnails(&chatsessionstore.Thumbnails{Bucket: "chat-files", Cache: chatsessionstore.RedisURLCache{Redis: e.Redis}, Sign: func(_ context.Context, bucket, path string) (string, error) {
			return "https://fake-gcs.local/" + bucket + "/" + path + "?signed=1", nil
		}})
		s.WithSharing("", "demo-chat", chatDirectory(t, e.firebaseName))
		return chatsessions.Mobile(s, s, s)
	}, func(deps *apitest.Deps) {
		deps.RecordsActivity = records
		deps.Auth = make(apix.Authenticators)
		deps.Auth[apix.AuthFirebaseUser] = memoryIdentity{}
	})
}

func chatDirectory(t *testing.T, name string) *identitytoolkit.Service {
	t.Helper()
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		var body struct {
			LocalID []string `json:"localId"`
		}
		if r.Method != http.MethodPost || r.URL.Path != "/v1/projects/demo-chat/accounts:lookup" || json.NewDecoder(r.Body).Decode(&body) != nil || len(body.LocalID) != 1 || body.LocalID[0] != caseUID {
			t.Error("unexpected directory request")
			w.WriteHeader(http.StatusBadRequest)
			return
		}
		if err := json.NewEncoder(w).Encode(map[string]any{"users": []map[string]string{{"localId": caseUID, "displayName": name}}}); err != nil {
			t.Error(err)
		}
	}))
	t.Cleanup(server.Close)
	service, err := identitytoolkit.NewService(t.Context(), option.WithEndpoint(server.URL+"/"), option.WithoutAuthentication())
	if err != nil {
		t.Fatal(err)
	}
	return service
}

func TestChatDesktopHistory(t *testing.T) {
	t.Parallel()
	records := pythonRecords(t)
	replay(t, unpackCases(t, "chat-desktop"), chatSessionsUnit, func(deps *apitest.Deps) { deps.RecordsActivity = records })
}

func chatSessionsUnit(_ *testing.T, e env) apix.Unit {
	s := chatsessionstore.New(e.Docs, e.Clock, nil, nil)
	return chatsessions.Unit(s, s)
}
