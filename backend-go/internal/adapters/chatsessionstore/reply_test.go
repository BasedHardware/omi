package chatsessionstore

import (
	"context"
	"encoding/base64"
	"encoding/json"
	"errors"
	"maps"
	"net/http"
	"strings"

	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/chatsessions"
	"github.com/BasedHardware/omi/backend-go/internal/api/chatstream"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

func TestStreamReplyHistory(t *testing.T) {
	b := docstoretest.Open(t)
	ctx := t.Context()
	c := apixtest.NewCall(ctx, t, apixtest.Spec{Principal: apix.Principal{Tenant: owner}})
	codec := crypt.New("test-secret-for-chat-stream-only")
	now := time.Date(2026, 1, 1, 0, 0, 0, 0, time.UTC)
	s := New(b.Store, clock.Fixed{T: now}, func() string { return "doc-key" }, &codec)
	put(t, b, owner, "", map[string]any{"data_protection_level": "enhanced"})
	put(t, b, owner, "/chat_sessions/room", map[string]any{"plugin_id": "app", "message_ids": []string{"prior"}})
	u, err := chatstream.Unit(chatstream.Ports{Gateway: replyModel{}, Tools: replyModel{}, Messages: s, Clock: clock.Fixed{T: now}, ID: func() string { return "logical" }, ToolTimeout: time.Second})
	if err != nil {
		t.Fatal(err)
	}
	h := apitest.Open(t, u, apitest.Deps{Gate: emulatorGate{b.Store}, Limiter: apitest.Unlimited{}}).Handler()
	body := request(t, h, http.MethodPost, "/v2/messages?chat_session_id=room&app_id=wrong", `{"text":"question"}`, http.StatusOK)
	_, encoded, ok := strings.Cut(string(body), "done: ")
	if !ok {
		t.Fatalf("missing done %s", body)
	}
	payload, err := base64.StdEncoding.DecodeString(strings.TrimSpace(encoded))
	if err != nil {
		t.Fatal(err)
	}
	var r struct {
		ID     string `json:"id"`
		Text   string `json:"text"`
		Blocks []any  `json:"content_blocks"`
		App    string `json:"app_id"`
	}
	if err = json.Unmarshal(payload, &r); err != nil || r.ID != "logical" || r.Text != "private answer" || r.App != "app" {
		t.Fatalf("reply %s %v", payload, err)
	}
	row := get(t, b, "/messages/doc-key")
	want := map[string]any{"type": "followUp", "id": "logical:followup", "text": "Who joined next?"}
	for _, value := range []any{r.Blocks, row["content_blocks"]} {
		blocks, valid := value.([]any)
		if !valid || len(blocks) != 1 {
			t.Fatalf("unexpected blocks %v", value)
		}
		block, valid := blocks[0].(map[string]any)
		if !valid || !maps.Equal(block, want) {
			t.Fatalf("unexpected block %v", blocks[0])
		}
	}
	if row["text"] == r.Text || row["id"] != r.ID || row["plugin_id"] != "app" || row["data_protection_level"] != "enhanced" {
		t.Fatal("invalid stored reply")
	}
	ids, ok := get(t, b, "/chat_sessions/room")["message_ids"].([]any)
	if !ok || len(ids) != 2 || ids[0] != "prior" || ids[1] != r.ID {
		t.Fatalf("links %v", ids)
	}
	rows, err := s.Messages(ctx, c, chatsessions.MessageQuery{SessionID: "room", Limit: 10})
	if err != nil || len(rows) != 1 || rows[0]["text"] != r.Text || rows[0]["id"] != r.ID {
		t.Fatalf("history %v %v", rows, err)
	}
}

type replyModel struct{}

func (replyModel) Stream(_ context.Context, _ apix.Call, _ chatstream.Turn, emit func(chatstream.Delta) error) (chatstream.Completion, error) {
	return chatstream.Completion{}, emit(chatstream.Delta{Text: "private answer<<<FOLLOWUP>>> Who joined next?"})
}
func (replyModel) Execute(context.Context, apix.Call, chatstream.ToolCall, chatstream.DeviceDispatch) (string, error) {
	return "", errors.New("unexpected tool")
}
