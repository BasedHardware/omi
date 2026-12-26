package telemetry

import (
	"context"
	"errors"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/api/telemetry/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// adminFault maps a store fault of an admin route to a declared 503. Python reports the
// same fault as "not found" or an unhandled 500 (DESIGN.md, T12).
func adminFault(err error) error {
	if errors.Is(err, ErrUnavailable) {
		return announcementUnavailable()
	}
	return err
}

func announcementMissing() *apix.Error {
	return &apix.Error{Status: 404, Reason: ReasonAnnouncementMissing, Detail: announcementNotFound}
}

type listRequest struct {
	kind       string
	activeOnly bool
}

func decodeAdminList(in apix.Input) (listRequest, *apix.Error) {
	q := newQuery(in)
	var req listRequest
	if kind, ok := q.text("announcement_type", false); ok {
		if !rules.InAnnouncementTypes(kind) {
			q.add("enum", "announcement_type", kind)
		}
		req.kind = kind
	}
	req.activeOnly = q.boolean("active_only", false)
	return req, q.refusal()
}

func (u *unit) adminList(ctx context.Context, call apix.Call, req listRequest) ([]rules.Announcement, error) {
	all, err := u.ports.AnnouncementAdmin.List(ctx, call, req.kind, req.activeOnly)
	if err != nil {
		return nil, u.servedEmpty(err)
	}
	rules.SortNewestFirst(all)
	return all, nil
}

func decodeID(in apix.Input) (string, *apix.Error) {
	return strings.TrimSpace(in.Path("announcement_id")), nil
}

func (u *unit) adminGet(ctx context.Context, call apix.Call, id string) (rules.Announcement, error) {
	if id == "" {
		return rules.Announcement{}, announcementMissing()
	}
	found, ok, err := u.ports.AnnouncementAdmin.Get(ctx, call, id)
	if err != nil {
		return rules.Announcement{}, adminFault(err)
	}
	if !ok {
		return rules.Announcement{}, announcementMissing()
	}
	return found, nil
}

// targeting is the Targeting model as a request field.
func (m model) targeting(name string) *rules.Targeting {
	sub, ok := m.sub(name)
	if !ok {
		return nil
	}
	out := rules.Targeting{Trigger: rules.TriggerVersionUpgrade}
	out.AppVersionMin, out.AppVersionMax = sub.optional("app_version_min"), sub.optional("app_version_max")
	out.FirmwareVersionMin, out.FirmwareVersionMax = sub.optional("firmware_version_min"), sub.optional("firmware_version_max")
	out.DeviceModels, out.Platforms = sub.texts("device_models"), sub.texts("platforms")
	if trigger, set := sub.oneOf("trigger", defaulted, rules.InTriggerTypes, "enum"); set {
		out.Trigger = trigger
	}
	out.TestUIDs = sub.texts("test_uids")
	return &out
}

// display is the Display model as a request field.
func (m model) display(name string) *rules.Display {
	sub, ok := m.sub(name)
	if !ok {
		return nil
	}
	out := rules.Display{}
	out.Priority = sub.integer("priority", defaulted, 0)
	out.StartAt, out.ExpiresAt = sub.instant("start_at"), sub.instant("expires_at")
	out.Dismissible = sub.boolean("dismissible", defaulted, true)
	out.ShowOnce = sub.boolean("show_once", defaulted, true)
	return &out
}

func (m model) optional(name string) *string {
	text, ok := m.text(name, nullable, 0, 0)
	if !ok {
		return nil
	}
	return &text
}

type createRequest struct {
	announcement rules.Announcement
}

// decodeCreate is CreateAnnouncementRequest. The creation time is the server's.
func (u *unit) decodeCreate(in apix.Input) (createRequest, *apix.Error) {
	m, fail := bodyModel(in)
	if fail != nil {
		return createRequest{}, fail
	}
	a := rules.Announcement{CreatedAt: u.clock.Now().UTC()}
	a.ID, _ = m.text("id", required, 0, 0)
	a.Type, _ = m.oneOf("type", required, rules.InAnnouncementTypes, "enum")
	a.Active = m.boolean("active", defaulted, true)
	a.AppVersion, a.FirmwareVersion = m.optional("app_version"), m.optional("firmware_version")
	a.DeviceModels = m.texts("device_models")
	a.ExpiresAt = m.instant("expires_at")
	a.Targeting, a.Display = m.targeting("targeting"), m.display("display")
	a.Content = m.object("content", required)
	if fail := m.refusal(); fail != nil {
		return createRequest{}, fail
	}
	if a.ID == "" {
		return createRequest{}, &apix.Error{Status: 500, Reason: ReasonAnnouncementInvalid, Raw: []byte("Internal Server Error"), Header: map[string]string{"Content-Type": "text/plain; charset=utf-8"}}
	}
	if strings.TrimSpace(a.ID) == "" {
		// A blank id names no document. Python accepts the body and then fails in the store.
		return createRequest{}, apix.Invalid(apix.Issue{
			Type: "value_error", Loc: []any{"body", "id"}, Msg: "Value error, id must not be blank", Input: a.ID,
		})
	}
	return createRequest{announcement: a}, nil
}

func (u *unit) adminCreate(ctx context.Context, call apix.Call, req createRequest) (rules.Announcement, error) {
	err := u.ports.AnnouncementAdmin.Create(ctx, call, req.announcement)
	if errors.Is(err, ErrExists) {
		return rules.Announcement{}, &apix.Error{
			Status: 409, Reason: ReasonAnnouncementExists,
			Detail: "Announcement with ID '" + req.announcement.ID + "' already exists",
		}
	}
	if err != nil {
		return rules.Announcement{}, adminFault(err)
	}
	return req.announcement, nil
}

type updateRequest struct {
	id     string
	fields map[string]any
}

// decodeUpdate is UpdateAnnouncementRequest reduced to the fields that were sent.
func decodeUpdate(in apix.Input) (updateRequest, *apix.Error) {
	m, fail := bodyModel(in)
	if fail != nil {
		return updateRequest{}, fail
	}
	var update rules.AnnouncementUpdate
	if _, sent := m.field("active", nullable); sent {
		active := m.boolean("active", nullable, false)
		update.Active = &active
	}
	update.AppVersion, update.FirmwareVersion = m.optional("app_version"), m.optional("firmware_version")
	update.DeviceModels = m.texts("device_models")
	update.ExpiresAt = m.instant("expires_at")
	update.Targeting, update.Display = m.targeting("targeting"), m.display("display")
	update.Content = m.object("content", nullable)
	if fail := m.refusal(); fail != nil {
		return updateRequest{}, fail
	}
	return updateRequest{id: strings.TrimSpace(in.Path("announcement_id")), fields: update.Fields()}, nil
}

// adminUpdate answers in Python's order: a missing announcement is 404 before an empty
// update is 400.
func (u *unit) adminUpdate(ctx context.Context, call apix.Call, req updateRequest) (rules.Announcement, error) {
	if req.id == "" {
		return rules.Announcement{}, announcementMissing()
	}
	if len(req.fields) == 0 {
		if _, err := u.adminGet(ctx, call, req.id); err != nil {
			return rules.Announcement{}, err
		}
		return rules.Announcement{}, &apix.Error{Status: 400, Reason: ReasonAnnouncementInvalid, Detail: "No fields to update"}
	}
	updated, found, err := u.ports.AnnouncementAdmin.Update(ctx, call, req.id, req.fields)
	if err != nil {
		return rules.Announcement{}, adminFault(err)
	}
	if !found {
		return rules.Announcement{}, announcementMissing()
	}
	return updated, nil
}

type deleteRequest struct {
	id   string
	soft bool
}

func decodeDelete(in apix.Input) (deleteRequest, *apix.Error) {
	q := newQuery(in)
	soft := q.boolean("soft_delete", true)
	if fail := q.refusal(); fail != nil {
		return deleteRequest{}, fail
	}
	return deleteRequest{id: strings.TrimSpace(in.Path("announcement_id")), soft: soft}, nil
}

func (u *unit) adminDelete(ctx context.Context, call apix.Call, req deleteRequest) (actionBody, error) {
	if req.id == "" {
		return actionBody{}, announcementMissing()
	}
	found, err := u.ports.AnnouncementAdmin.Delete(ctx, call, req.id, req.soft)
	if err != nil {
		return actionBody{}, adminFault(err)
	}
	if !found {
		return actionBody{}, announcementMissing()
	}
	if req.soft {
		return actionBody{Success: true, Message: "Announcement deactivated"}, nil
	}
	return actionBody{Success: true, Message: "Announcement permanently deleted"}, nil
}
