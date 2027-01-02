package folderstore_test

import (
	"encoding/json"
	"errors"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/folderstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/folders"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// request calls one of the unit's routes over the real adapter and returns the response
// body as JSON text.
func (b bench) request(t *testing.T, method, pattern string, path map[string]string, query, body string) (int, string, error) {
	t.Helper()
	unit := folders.Unit(folders.Ports{Folders: b.store, Membership: b.store, Views: folderstore.UnportedViews{},
		Clock: clock.Fixed{T: at()}})
	in := apix.Input{Body: []byte(body), Header: func(string) string { return "" }, Path: func(name string) string { return path[name] },
		Query: func(name string) []string {
			if value, ok := strings.CutPrefix(query, name+"="); ok {
				return []string{value}
			}
			return nil
		}}
	for _, route := range unit.Routes {
		if route.Method != method || route.Pattern != pattern {
			continue
		}
		out, err := route.Handle(t.Context(), b.call, in)
		raw, marshalErr := json.Marshal(out.Body)
		if marshalErr != nil {
			t.Fatal(marshalErr)
		}
		return out.Status, string(raw), err
	}
	t.Fatalf("no route %s %s", method, pattern)
	return 0, "", nil
}

func TestTheFirstListOfANewAccountCreatesAndReturnsTheSystemFolders(t *testing.T) {
	t.Parallel()
	b := open(t)
	_, body, err := b.request(t, "GET", "/v1/folders", nil, "", "")
	want := `[{"id":"fb291cfb-a755-4dc0-9ae2-3eca5fae2b50","name":"Work","description":"Work, business, professional, and career-related conversations",` +
		`"color":"#3B82F6","icon":"💼","created_at":"2026-12-10T21:38:49.123456Z","updated_at":"2026-12-10T21:38:49.123456Z","order":0,` +
		`"is_default":false,"is_system":true,"category_mapping":"work","conversation_count":0},`
	if err != nil || !strings.HasPrefix(body, want) || strings.Count(body, `"is_system":true`) != 3 {
		t.Fatalf("body = %s, %v", body, err)
	}
	_, again, err := b.request(t, "GET", "/v1/folders", nil, "", "")
	if err != nil || again != body || b.folderCount(t) != 3 {
		t.Fatalf("a second list returns the same folders and creates none: %v", err)
	}
}

func TestAFolderLivesThroughTheRoutes(t *testing.T) {
	t.Parallel()
	b := open(t)
	b.folder(t, "home", 0, nil)
	b.conversation(t, "c1", map[string]any{"folder_id": "home"})
	b.conversation(t, "c2", map[string]any{"folder_id": nil})
	_, created, err := b.request(t, "POST", "/v1/folders", nil, "", `{"name":"Trips","color":"#fff"}`)
	if err != nil || !strings.Contains(created, `"id":"folder-new-1","name":"Trips","description":null,"color":"#fff","icon":"📁"`) ||
		!strings.Contains(created, `"order":1,"is_default":false,"is_system":false,"category_mapping":null,"conversation_count":0}`) {
		t.Fatalf("created = %s, %v", created, err)
	}
	id := map[string]string{"folder_id": "folder-new-1"}
	_, updated, err := b.request(t, "PATCH", "/v1/folders/{folder_id}", id, "", `{"name":null,"description":"Travel","order":5}`)
	if err != nil || !strings.Contains(updated, `"name":"Trips","description":"Travel"`) || !strings.Contains(updated, `"order":5`) {
		t.Fatalf("a null name is not sent, the description and order are written: %s, %v", updated, err)
	}
	if _, got, getErr := b.request(t, "GET", "/v1/folders/{folder_id}", id, "", ""); getErr != nil || got != updated {
		t.Fatalf("the update returns the folder as stored: %s, %v", got, getErr)
	}
	_, _, err = b.request(t, "POST", "/v1/folders/reorder", nil, "", `{"folder_ids":["folder-new-1","ghost"]}`)
	var refusal *apix.Error
	detail, marshalErr := json.Marshal(refusalDetail(err, &refusal))
	if marshalErr != nil || refusal == nil || refusal.Status != 422 ||
		string(detail) != `{"folder_ids":["ghost"],"message":"Unknown folder IDs"}` {
		t.Fatalf("reorder refusal = %s, %v", detail, err)
	}
	_, moved, err := b.request(t, "POST", "/v1/folders/{folder_id}/conversations/bulk-move", id, "", `{"conversation_ids":["c1","c2"]}`)
	if err != nil || moved != `{"status":"ok","moved_count":2}` || b.count(t, "folder-new-1") != int64(2) || b.count(t, "home") != int64(0) {
		t.Fatalf("bulk move = %s, %v", moved, err)
	}
	status, body, err := b.request(t, "DELETE", "/v1/folders/{folder_id}", id, "move_to_folder_id=home", "")
	if err != nil || status != 204 || body != "null" || b.members(t, "home") != 2 || b.count(t, "home") != int64(2) {
		t.Fatalf("delete = %d %s, %v", status, body, err)
	}
	if _, _, err := b.request(t, "GET", "/v1/folders/{folder_id}", id, "", ""); refusalDetail(err, &refusal) != "Folder not found" {
		t.Fatalf("the deleted folder is gone: %v", err)
	}
}

func refusalDetail(err error, into **apix.Error) any {
	*into = nil
	if !errors.As(err, into) {
		return nil
	}
	return (*into).Detail
}

func TestTheConversationRoutesFailClosedUntilTheirViewIsPorted(t *testing.T) {
	t.Parallel()
	b := open(t)
	b.folder(t, "a", 0, nil)
	b.conversation(t, "c1", map[string]any{"folder_id": nil})
	var refusal *apix.Error
	_, _, err := b.request(t, "PATCH", "/v1/conversations/{conversation_id}/folder", map[string]string{"conversation_id": "c1"}, "", `{"folder_id":"a"}`)
	if refusalDetail(err, &refusal); refusal == nil || refusal.Status != 500 || refusal.Reason != folders.ReasonViewsUnported {
		t.Fatalf("want the declared views_unported refusal, got %v", err)
	}
	row := b.read(t, conversationPath("c1"))
	if _, marked := row["folder_user_set"]; marked || row["folder_id"] != nil {
		t.Fatalf("a move whose response cannot be rendered writes nothing: %v", row)
	}
	_, _, err = b.request(t, "GET", "/v1/folders/{folder_id}/conversations", map[string]string{"folder_id": "a"}, "", "")
	if refusalDetail(err, &refusal); refusal == nil || refusal.Reason != folders.ReasonViewsUnported {
		t.Fatalf("want views_unported, got %v", err)
	}
	_, _, err = b.request(t, "GET", "/v1/folders/{folder_id}/conversations", map[string]string{"folder_id": "ghost"}, "", "")
	if refusalDetail(err, &refusal) != "Folder not found" {
		t.Fatalf("a missing folder is still a 404: %v", err)
	}
}
