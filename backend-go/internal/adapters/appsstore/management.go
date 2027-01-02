package appsstore

import (
	"slices"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// ownedApp checks the current parent inside the same fence as the change.
// A draft can replace reviewed fields and approval, never the owner's UID.
func ownedApp(tx *docstore.Tx, ref docstore.Ref, uid, verb string) (map[string]any, error) {
	app, err := viewerApp(tx, ref, uid)
	if err != nil {
		return nil, err
	}
	if app["uid"] != uid {
		detail := "You are not authorized to " + verb + " API keys for this app"
		if verb == "remove" {
			if _, ok := app["uid"]; !ok {
				return nil, appscatalog.ErrAppMalformed
			}
			detail = "You are not authorized to perform this action"
		}
		return nil, &apix.Error{Status: 403, Reason: apix.ReasonForbidden, Detail: detail}
	}
	return app, nil
}

func storedString(v any) string {
	if s, ok := v.(string); ok {
		return s
	}
	return ""
}

func viewerApp(tx *docstore.Tx, ref docstore.Ref, uid string) (map[string]any, error) {
	var app map[string]any
	found, err := tx.Get(ref, &app)
	if err != nil {
		return nil, err
	}
	if !found || len(app) == 0 {
		return nil, appscatalog.ErrAppMissing
	}
	owner := storedString(app["uid"])
	if owner != uid {
		if err := checkCreator(tx, owner); err != nil {
			return nil, err
		}
		if err := previewApp(tx, app, uid); err != nil {
			return nil, err
		}
	} else if err := draftApproval(tx, app); err != nil {
		return nil, err
	}
	return app, nil
}

func checkCreator(tx *docstore.Tx, owner string) error {
	if strings.TrimSpace(owner) != "" {
		marker, err := docstore.Doc(docstore.MarkerCollection, owner)
		if err != nil {
			return appscatalog.ErrAppMissing
		}
		var fields map[string]any
		found, err := tx.Get(marker, &fields)
		if err != nil || docstore.Blocks(found, fields[markerStatusField]) {
			return appscatalog.ErrAppMissing
		}
	}
	return nil
}

func previewApp(tx *docstore.Tx, app map[string]any, uid string) error {
	public := app["approved"] == true && !appscatalog.Present(app["private"])
	if public && !appscatalog.Present(app["has_draft"]) {
		return nil
	}
	id, ok := app["id"].(string)
	if !ok {
		id = ""
	}
	allowed, err := testerAllowed(tx, uid, id)
	if err != nil {
		return err
	}
	if allowed {
		return draftApproval(tx, app)
	}
	if !public {
		return appscatalog.ErrAppMissing
	}
	return nil
}

// testerAllowed reports whether testers/{uid}.apps lists this app.
func testerAllowed(tx *docstore.Tx, uid, appID string) (bool, error) {
	ref, err := docstore.Doc(testersCollection, uid)
	if err != nil {
		return false, err
	}
	var fields map[string]any
	if _, err = tx.Get(ref, &fields); err != nil {
		return false, err
	}
	apps, ok := fields["apps"].([]any)
	if !ok {
		return false, nil
	}
	return appID != "" && slices.Contains(apps, any(appID)), nil
}

func draftApproval(tx *docstore.Tx, app map[string]any) error {
	if !appscatalog.Present(app["has_draft"]) {
		return nil
	}
	id, ok := app["id"].(string)
	if !ok {
		return appscatalog.ErrAppMalformed
	}
	ref, err := docstore.Doc("marketplace_drafts", id)
	if err != nil {
		return appscatalog.ErrAppMalformed
	}
	var draft map[string]any
	found, err := tx.Get(ref, &draft)
	if err != nil {
		return err
	}
	owner, ok := app["uid"].(string)
	if !ok || !found || len(draft) == 0 || draft["app_id"] != id || draft["uid"] != owner {
		return appscatalog.ErrAppMissing
	}
	rev, ok := app["draft_revision"]
	if !ok {
		return appscatalog.ErrAppMalformed
	}
	if !sameRevision(rev, draft["revision"]) {
		return appscatalog.ErrAppMissing
	}
	fields, ok := draft["fields"].(map[string]any)
	if !ok {
		return appscatalog.ErrAppMalformed
	}
	if _, ok := draft["status"]; !ok {
		return appscatalog.ErrAppMalformed
	}
	for _, k := range []string{"name", "description", "category", "image", "thumbnails", "chat_prompt", "memory_prompt", "persona_prompt", "chat_tools", "capabilities", "proactive_notification", "external_integration"} {
		if value, ok := fields[k]; ok {
			app[k] = value
		}
	}
	app["status"] = draft["status"]
	app["approved"] = false
	return nil
}

func sameRevision(a, b any) bool {
	switch v := a.(type) {
	case int64:
		return b == v
	case string:
		return b == v
	case nil:
		return b == nil
	default:
		return false
	}
}
