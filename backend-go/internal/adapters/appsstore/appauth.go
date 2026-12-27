package appsstore

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"net/http"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// AppAuth authenticates the credential of the app named in the path.
type AppAuth struct {
	Store     *Store
	Developer apix.Authenticator
}

// Authenticate selects app-key verification only for the exact integration route.
func (a AppAuth) Authenticate(ctx context.Context, class apix.AuthClass, in apix.Input) (apix.Principal, *apix.Error) {
	app := in.Path("app_id")
	base := "/v2/integrations/" + app + "/"
	notice := in.Method == http.MethodPost && in.URLPath == base+"notification"
	if app == "" || (!notice && (in.Method != http.MethodGet || in.URLPath != base+"tasks")) {
		if a.Developer != nil {
			return a.Developer.Authenticate(ctx, class, in)
		}
		return apix.Principal{}, invalidAppKey()
	}
	var opts appscatalog.TaskQuery
	if notice {
		if invalid := missingNotificationFields(in); invalid != nil {
			return apix.Principal{}, invalid
		}
	} else {
		var invalid *apix.Error
		opts, invalid = appscatalog.TaskParams(in)
		if invalid != nil {
			return apix.Principal{}, invalid
		}
	}
	header := in.Header("Authorization")
	if !strings.HasPrefix(header, "Bearer ") {
		return apix.Principal{}, &apix.Error{Status: 401, Reason: apix.ReasonUnauthenticated, Detail: "Missing or invalid Authorization header. Must be 'Bearer API_KEY'"}
	}
	values := in.Query("uid")
	uid := values[len(values)-1]
	key := strings.TrimPrefix(strings.ReplaceAll(header, "Bearer ", ""), "sk_")
	state, ok := ctx.Value(appKey{}).(*appAdmission)
	if !ok {
		return apix.Principal{}, invalidAppKey()
	}
	*state = appAdmission{notice: notice, query: opts}
	if !notice {
		state.dateErr = appscatalog.TaskDates(in, &state.query)
	}
	if denied := a.Store.checkAppKey(ctx, app, key, uid, state); denied != nil {
		if notice && denied.Detail == "App is not enabled for this user" {
			denied.Detail = "User does not have this app installed"
		}
		return apix.Principal{}, denied
	}
	return apix.Principal{Class: apix.AuthDevAPIKey, Tenant: uid, RateKey: app + ":" + uid}, nil
}

func invalidAppKey() *apix.Error {
	return &apix.Error{Status: 403, Reason: apix.ReasonForbidden, Detail: "Invalid API key"}
}

func (s *Store) checkAppKey(ctx context.Context, app, key, uid string, state *appAdmission) *apix.Error {
	parent, err := docstore.Doc(appsCollection, app)
	if err != nil {
		return invalidAppKey()
	}
	digest := sha256.Sum256([]byte(key))
	matches, err := s.docs.ScanGlobalChildren(ctx, parent, docstore.GroupScan{Collection: "api_keys", Fields: []string{"hashed"}, Filters: []docstore.Filter{{Field: "hashed", Operator: "==", Value: hex.EncodeToString(digest[:])}}, Limit: 1})
	unavailable := &apix.Error{Status: 503, Reason: apix.ReasonGateUnavailable, Detail: "Temporarily unable to verify app status"}
	if err != nil {
		return unavailable
	}
	if len(matches) == 0 {
		return invalidAppKey()
	}

	var cached map[string]any
	if raw, hit, cacheErr := s.redis.Get(ctx, "apps:projection:v2:"+app); cacheErr == nil && hit {
		if json.Unmarshal([]byte(raw), &cached) != nil {
			cached = nil
		}
	}
	creator := storedString(cached["uid"])
	if len(cached) > 0 {
		if denied := s.verifyCreator(ctx, creator); denied != nil {
			return denied
		}
	}
	var row map[string]any
	found, err := s.docs.ReadGlobal(ctx, parent, &row)
	if err != nil {
		return unavailable
	}
	if len(cached) == 0 {
		if len(row) == 0 {
			return invalidAppKey()
		}
		creator = storedString(row["uid"])
		if denied := s.verifyCreator(ctx, creator); denied != nil {
			return denied
		}
	}
	if !found || len(row) == 0 {
		return missingApp()
	}
	if uid == "" {
		return notEnabled()
	}
	return s.checkInstall(ctx, uid, app, creator, row, state)
}

func missingApp() *apix.Error {
	return &apix.Error{Status: 404, Reason: appscatalog.ReasonAppNotFound, Detail: "App not found"}
}

type appViewer struct {
	err func() error
	uid string
}

func (v appViewer) Err() error     { return v.err() }
func (v appViewer) Tenant() string { return v.uid }

func (s *Store) checkInstall(ctx context.Context, uid, app, creator string, row map[string]any, state *appAdmission) *apix.Error {
	owner := storedString(row["uid"])
	if owner != creator && strings.TrimSpace(owner) != "" {
		marker, err := s.docs.ReadDeletionMarker(ctx, owner)
		if err != nil || docstore.Blocks(marker != nil, marker[markerStatusField]) {
			return missingApp()
		}
	}
	restricted := row["approved"] != true || appscatalog.Present(row["private"]) || appscatalog.Present(row["has_draft"])
	if !restricted {
		if denied := s.enabled(ctx, uid, app, row, state); denied != nil {
			return denied
		}
	}
	// Authorize the installed app and read its page in the very same viewer
	// snapshot. The transaction checks deletion before any viewer data is read.
	fence := s.docs.FencedRead
	if state.notice {
		// The hourly reservation uses this write fence once admission succeeds.
		// No Redis mutation runs inside a Firestore retry.
		fence = s.docs.Fenced
	}
	err := fence(ctx, appViewer{ctx.Err, uid}, uid, func(tx *docstore.Tx) error {
		if restricted {
			if denied := s.checkPreview(ctx, tx, uid, app, row, state); denied != nil {
				return denied
			}
		}
		return state.authorize(ctx, tx, uid, row)
	})
	if errors.Is(err, docstore.ErrOwnerDeleting) {
		return notEnabled()
	}
	if denied, ok := errors.AsType[*apix.Error](err); ok {
		return denied
	}
	if err != nil {
		return &apix.Error{Status: 503, Reason: apix.ReasonGateUnavailable, Detail: "Temporarily unavailable. Try again shortly.", Header: map[string]string{"Retry-After": "1"}}
	}
	state.uid = uid
	return nil
}

func (a *appAdmission) authorize(ctx context.Context, tx *docstore.Tx, uid string, row map[string]any) error {
	if a.notice {
		return nil
	}
	if denied := taskPermission(row); denied != nil {
		return denied
	}
	if a.dateErr != nil {
		return a.dateErr
	}
	rows, err := readTasks(ctx, tx, uid, a.query)
	a.rows = rows
	return err
}

func (s *Store) enabled(ctx context.Context, uid, app string, row map[string]any, state *appAdmission) *apix.Error {
	if state.notice {
		registration, valid := appscatalog.BuildApp(appscatalog.Redact(row))
		if !valid {
			return malformedRegistration()
		}
		state.app = &registration
	}
	enabled, readErr := s.redis.Do(ctx, "SISMEMBER", "users:"+uid+":enabled_plugins", app)
	if readErr != nil {
		return &apix.Error{Status: 500, Reason: appscatalog.ReasonCountersUnavailable, Raw: []byte("Internal Server Error"), Header: map[string]string{"Content-Type": "text/plain; charset=utf-8"}}
	}
	if enabled.Int == 0 {
		return notEnabled()
	}
	return nil
}

func taskPermission(row map[string]any) *apix.Error {
	if ext, ok := row["external_integration"].(map[string]any); ok {
		actions, valid := ext["actions"].([]any)
		if !valid {
			actions = nil
		}
		for _, item := range actions {
			action, ok := item.(map[string]any)
			if !ok {
				return malformedRegistration()
			}
			if action["action"] == "read_tasks" {
				return nil
			}
		}
	}
	return &apix.Error{Status: 403, Reason: apix.ReasonForbidden, Detail: "App does not have the capability to read tasks"}
}

func notEnabled() *apix.Error {
	return &apix.Error{Status: 403, Reason: apix.ReasonForbidden, Detail: "App is not enabled for this user"}
}

type appKey struct{}
type appAdmission struct {
	uid     string
	notice  bool
	dateErr error
	query   appscatalog.TaskQuery
	rows    []map[string]any
	app     *appscatalog.App
}

// AppContext shares the viewer check with the shell gate for this request only.
// No request can reuse another request's grant.
func AppContext(ctx context.Context) context.Context {
	return context.WithValue(ctx, appKey{}, &appAdmission{})
}

// AppGate uses the result of the same request's successful Firestore fence.
type AppGate struct{ apix.Gate }

// Status reuses only a successful check of the same owner.
func (g AppGate) Status(ctx context.Context, uid string) (apix.Marker, error) {
	if a, ok := ctx.Value(appKey{}).(*appAdmission); ok && uid != "" && a.uid == uid {
		return apix.Marker{}, nil
	}
	return g.Gate.Status(ctx, uid)
}

func (s *Store) verifyCreator(ctx context.Context, creator string) *apix.Error {
	if strings.TrimSpace(creator) == "" {
		return nil
	}
	marker, err := s.docs.ReadDeletionMarker(ctx, creator)
	if err != nil {
		return &apix.Error{Status: 503, Reason: apix.ReasonGateUnavailable, Detail: "Temporarily unable to verify app status"}
	}
	if docstore.Blocks(marker != nil, marker[markerStatusField]) {
		return invalidAppKey()
	}
	return nil
}

func malformedRegistration() *apix.Error {
	return &apix.Error{Status: 500, Reason: apix.ReasonInvalidRequest, Raw: []byte("Internal Server Error"), Header: map[string]string{"Content-Type": "text/plain; charset=utf-8"}}
}

func (s *Store) checkPreview(ctx context.Context, tx *docstore.Tx, uid, app string, row map[string]any, state *appAdmission) *apix.Error {
	if row["uid"] == uid {
		if err := draftApproval(tx, row); err != nil {
			return missingApp()
		}
	} else if err := previewApp(tx, row, uid); err != nil {
		return missingApp()
	}
	return s.enabled(ctx, uid, app, row, state)
}
