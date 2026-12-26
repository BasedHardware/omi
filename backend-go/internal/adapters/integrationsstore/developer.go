package integrationsstore

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"net/http"
	"slices"
	"strings"

	integrationapi "github.com/BasedHardware/omi/backend-go/internal/api/integrations"
	"github.com/BasedHardware/omi/backend-go/internal/integrations"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// MemoryViews supplies the memories owner's validated integration projection.
type MemoryViews interface {
	Memories(context.Context, apix.Call, integrations.Page) ([]integrations.Memory, error)
}

// ConversationViews supplies the conversations owner's integration projection and search.
// The owner filters and hydrates within the tenant fence and redacts locked and private fields.
type ConversationViews interface {
	Conversations(context.Context, apix.Call, integrations.ConversationQuery) ([]integrations.Conversation, error)
	Search(context.Context, apix.Call, integrations.SearchQuery) (integrations.SearchResult, error)
}

// TaskViews supplies the action-items owner's integration projection.
type TaskViews interface {
	Tasks(context.Context, apix.Call, integrations.TaskQuery) ([]integrations.Task, error)
}

// Views names the projections supplied by other units for production composition.
type Views struct {
	Memories      MemoryViews
	Conversations ConversationViews
	Tasks         TaskViews
}

const (
	memoryCapability       = "read_memories"
	conversationCapability = "read_conversations"
	taskCapability         = "read_tasks"
)

// Authenticate verifies a developer-app key before the HTTP shell admits the
// uid. The app's grants for this owner are checked after the deletion gate.
func (s *Store) Authenticate(ctx context.Context, _ apix.AuthClass, in apix.Input) (apix.Principal, *apix.Error) {
	owner, e := requireOwner(in)
	if e != nil {
		return apix.Principal{}, e
	}
	auth := in.Header("Authorization")
	if !strings.HasPrefix(auth, "Bearer ") {
		return apix.Principal{}, responseError(http.StatusUnauthorized, apix.ReasonUnauthenticated,
			"Missing or invalid Authorization header. Must be 'Bearer API_KEY'")
	}
	appID := in.Path("app_id")
	if integrations.DocumentID(appID) {
		ok, err := s.verifyKey(ctx, appID, strings.ReplaceAll(auth, "Bearer ", ""))
		if err != nil {
			return apix.Principal{}, responseError(http.StatusInternalServerError, apix.ReasonAuthUnavailable, "Internal Server Error")
		}
		if ok {
			return apix.Principal{Tenant: owner}, nil
		}
	}
	return apix.Principal{}, responseError(http.StatusForbidden, apix.ReasonForbidden, "Invalid API key")
}

func (s *Store) verifyKey(ctx context.Context, appID, key string) (bool, error) {
	ref, err := docstore.Doc("plugins_data", appID)
	if err != nil {
		return false, err
	}
	hash := sha256.Sum256([]byte(strings.TrimPrefix(key, "sk_")))
	keys, err := s.docs.ScanGlobalChildren(ctx, ref, docstore.GroupScan{
		Collection: "api_keys", Fields: []string{"hashed"}, Limit: 1,
		Filters: []docstore.Filter{{Field: "hashed", Operator: "==", Value: hex.EncodeToString(hash[:])}},
	})
	return len(keys) != 0, err
}

func (s *Store) allowApp(ctx context.Context, call apix.Call, appID, capability string) error {
	if err := call.Err(); err != nil {
		return err
	}
	ref, err := docstore.Doc("plugins_data", appID)
	if err != nil {
		return failedRead(err)
	}
	// The shell has checked deletion. App metadata is global and the owner
	// projection still checks the marker in the transaction that reads its data.
	var app map[string]any
	if _, err = s.docs.ReadGlobal(ctx, ref, &app); err != nil {
		return failedRead(err)
	}
	if len(app) == 0 {
		return responseError(http.StatusNotFound, apix.ReasonInvalidRequest, "App not found")
	}
	if s.redis == nil {
		return internalReadError()
	}
	enabled, err := s.redis.SMembers(ctx, "users:"+call.Tenant()+":enabled_plugins")
	if err != nil {
		return failedRead(err)
	}
	if !slices.Contains(enabled, appID) {
		return responseError(http.StatusForbidden, apix.ReasonForbidden, "App is not enabled for this user")
	}
	if !canRead(app, capability) {
		return responseError(http.StatusForbidden, apix.ReasonForbidden,
			"App does not have the capability to read "+strings.TrimPrefix(capability, "read_"))
	}
	return nil
}

func canRead(app map[string]any, capability string) bool {
	ext, ok := app["external_integration"].(map[string]any)
	if !ok {
		return false
	}
	actions, ok := ext["actions"].([]any)
	if !ok {
		return false
	}
	for _, raw := range actions {
		action, ok := raw.(map[string]any)
		if ok && (action["action"] == capability || capability == memoryCapability && action["action"] == "read_facts") {
			return true
		}
	}
	return false
}

type appRequest[Q any] struct {
	appID string
	query Q
}

type memoryList struct {
	Memories []map[string]json.RawMessage `json:"memories"`
}

func (u unit) memories(ctx context.Context, call apix.Call, req appRequest[integrations.Page]) (memoryList, error) {
	var out memoryList
	if err := u.store.allowApp(ctx, call, req.appID, memoryCapability); err != nil {
		return out, err
	}
	if u.views.Memories == nil {
		return out, viewMissing()
	}
	rows, err := u.views.Memories.Memories(ctx, call, req.query)
	if err != nil {
		return out, failedRead(err)
	}
	out.Memories = make([]map[string]json.RawMessage, 0, len(rows))
	for _, row := range rows {
		var content *string
		if err := json.Unmarshal(row.Fields["content"], &content); err != nil || content == nil {
			continue
		}
		fields := make(map[string]json.RawMessage, len(row.Fields))
		for name, value := range row.Fields {
			if string(value) != "null" {
				fields[name] = value
			}
		}
		if row.Locked {
			preview, err := json.Marshal(integrations.Preview(*content))
			if err != nil {
				return out, failedRead(err)
			}
			fields["content"] = preview
		}
		out.Memories = append(out.Memories, fields)
	}
	return out, nil
}

type conversationRequest struct {
	integrations.ConversationQuery
	start, end  string
	maxSegments int
}

type conversationList struct {
	Conversations []integrations.Conversation `json:"conversations"`
}

func (u unit) conversations(ctx context.Context, call apix.Call, req appRequest[conversationRequest]) (conversationList, error) {
	var out conversationList
	if err := u.store.allowApp(ctx, call, req.appID, conversationCapability); err != nil {
		return out, err
	}
	q := req.query
	if len(q.Statuses) > 20 {
		return out, responseError(http.StatusBadRequest, apix.ReasonInvalidRequest, "statuses accepts at most 20 values")
	}
	window, e := dateWindow(q.start, q.end, "start_date", "end_date")
	if e != nil {
		return out, e
	}
	if u.views.Conversations == nil {
		return out, viewMissing()
	}
	q.Window = window
	rows, err := u.views.Conversations.Conversations(ctx, call, q.ConversationQuery)
	return conversationList{Conversations: limitTranscripts(rows, q.maxSegments)}, failedRead(err)
}

type searchRequest struct {
	integrations.SearchQuery
	start, end  string
	maxSegments int
}

type searchPage struct {
	Conversations []integrations.Conversation `json:"conversations"`
	TotalPages    int                         `json:"total_pages"`
	CurrentPage   int                         `json:"current_page"`
	PerPage       int                         `json:"per_page"`
}

func (u unit) search(ctx context.Context, call apix.Call, req appRequest[searchRequest]) (searchPage, error) {
	var out searchPage
	if err := u.store.allowApp(ctx, call, req.appID, conversationCapability); err != nil {
		return out, err
	}
	q := req.query
	window, e := dateWindow(q.start, q.end, "start_date", "end_date")
	if e != nil {
		return out, e
	}
	if window.Start != nil {
		q.Start = new(window.Start.Unix())
	}
	if window.End != nil {
		q.End = new(window.End.Unix())
	}
	if q.Query == "" && q.Start == nil && q.End == nil {
		return searchPage{Conversations: []integrations.Conversation{}, TotalPages: q.Page, CurrentPage: q.Page, PerPage: q.PerPage}, nil
	}
	if u.views.Conversations == nil {
		return out, viewMissing()
	}
	page, err := u.views.Conversations.Search(ctx, call, q.SearchQuery)
	return searchPage{Conversations: limitTranscripts(page.Conversations, q.maxSegments),
		TotalPages: page.TotalPages, CurrentPage: page.CurrentPage, PerPage: page.PerPage}, failedRead(err)
}

func limitTranscripts(rows []integrations.Conversation, maxSegments int) []integrations.Conversation {
	out := make([]integrations.Conversation, 0, len(rows))
	for _, row := range rows {
		out = append(out, integrations.LimitTranscript(row, maxSegments))
	}
	return out
}

type taskRequest struct {
	integrations.TaskQuery
	start, end, dueStart, dueEnd string
}

type taskList struct {
	Tasks []integrations.Task `json:"tasks"`
}

func (u unit) tasks(ctx context.Context, call apix.Call, req appRequest[taskRequest]) (taskList, error) {
	var out taskList
	if err := u.store.allowApp(ctx, call, req.appID, taskCapability); err != nil {
		return out, err
	}
	q := req.query
	window, e := dateWindow(q.start, q.end, "start_date", "end_date")
	if e != nil {
		return out, e
	}
	due, e := dateWindow(q.dueStart, q.dueEnd, "due_start_date", "due_end_date")
	if e != nil {
		return out, e
	}
	q.Window, q.Due = window, due
	if u.views.Tasks == nil {
		return out, viewMissing()
	}
	rows, err := u.views.Tasks.Tasks(ctx, call, q.TaskQuery)
	if err != nil {
		return out, failedRead(err)
	}
	out.Tasks = make([]integrations.Task, 0, len(rows))
	for _, row := range rows {
		if row.Locked {
			row.Description = integrations.Preview(row.Description)
		}
		out.Tasks = append(out.Tasks, row)
	}
	return out, nil
}

func viewMissing() *apix.Error {
	return responseError(http.StatusInternalServerError, integrationapi.ViewUnported, "Internal Server Error")
}
