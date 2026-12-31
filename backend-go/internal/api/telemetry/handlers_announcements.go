package telemetry

import (
	"context"
	"errors"
	"slices"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/telemetry/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

const announcementNotFound = "Announcement not found"

// servedEmpty is what the list routes do with a store fault: released apps receive an empty
// list, as from Python, and the fault is counted (DESIGN.md, T8). Any other error, an owner
// being deleted among them, is returned.
func (u *unit) servedEmpty(err error) error {
	if errors.Is(err, ErrUnavailable) {
		u.ports.Metrics.ServedEmpty()
		return nil
	}
	return err
}

func announcementUnavailable() *apix.Error {
	return &apix.Error{Status: 503, Reason: ReasonAnnouncementUnavailable, Detail: "Announcements are temporarily unavailable"}
}

type changelogsRequest struct {
	from, to, maxVersion string
	limit                int
}

func decodeChangelogs(in apix.Input) (changelogsRequest, *apix.Error) {
	q := newQuery(in)
	var req changelogsRequest
	req.from, _ = q.text("from_version", false)
	req.to, _ = q.text("to_version", false)
	req.maxVersion, _ = q.text("max_version", false)
	limit, _ := q.integer("limit", false, 5)
	if fail := q.refusal(); fail != nil {
		return changelogsRequest{}, fail
	}
	if limit < 1 {
		return changelogsRequest{}, &apix.Error{Status: 422, Reason: ReasonAnnouncementInvalid, Detail: "limit must be at least 1"}
	}
	req.limit = int(min(limit, 1<<30))
	return req, nil
}

func (u *unit) changelogs(ctx context.Context, call apix.Call, req changelogsRequest) ([]rules.Announcement, error) {
	all, err := u.ports.Announcements.Changelogs(ctx, call)
	if err != nil {
		return nil, u.servedEmpty(err)
	}
	if req.from != "" && req.to != "" {
		return rules.ChangelogsBetween(all, req.from, req.to), nil
	}
	return rules.RecentChangelogs(all, req.limit, req.maxVersion), nil
}

type featuresRequest struct {
	version, versionType, deviceModel string
}

func decodeFeatures(in apix.Input) (featuresRequest, *apix.Error) {
	q := newQuery(in)
	var req featuresRequest
	req.version, _ = q.text("version", true)
	req.versionType, _ = q.text("version_type", true)
	req.deviceModel, _ = q.text("device_model", false)
	return req, q.refusal()
}

func (u *unit) features(ctx context.Context, call apix.Call, req featuresRequest) ([]rules.Announcement, error) {
	if req.versionType != "firmware" {
		all, err := u.ports.Announcements.Features(ctx, call, "app_version", req.version)
		if err != nil {
			return nil, u.servedEmpty(err)
		}
		return all, nil
	}
	all, err := u.ports.Announcements.Features(ctx, call, "firmware_version", req.version)
	if err != nil {
		return nil, u.servedEmpty(err)
	}
	return rules.FirmwareFeatures(all, req.deviceModel), nil
}

func decodeGeneral(in apix.Input) (string, *apix.Error) {
	text, _ := newQuery(in).text("last_checked_at", false)
	return text, nil
}

func (u *unit) general(ctx context.Context, call apix.Call, lastCheckedAt string) ([]rules.Announcement, error) {
	all, err := u.ports.Announcements.General(ctx, call)
	if err != nil {
		return nil, u.servedEmpty(err)
	}
	checkedAt, has := rules.CheckedAt(lastCheckedAt)
	return rules.GeneralAnnouncements(all, checkedAt, has, u.clock.Now()), nil
}

func decodePending(in apix.Input) (rules.PendingQuery, *apix.Error) {
	q := newQuery(in)
	var req rules.PendingQuery
	req.AppVersion, _ = q.text("app_version", true)
	req.Platform, _ = q.text("platform", true)
	req.Trigger, _ = q.text("trigger", true)
	req.FirmwareVersion, _ = q.text("firmware_version", false)
	req.DeviceModel, _ = q.text("device_model", false)
	if fail := q.refusal(); fail != nil {
		return rules.PendingQuery{}, fail
	}
	if detail := rules.PendingQueryCheck(req); detail != "" {
		return rules.PendingQuery{}, &apix.Error{Status: 400, Reason: ReasonAnnouncementInvalid, Detail: detail}
	}
	return req, nil
}

// noticeRule is the maintenance-notice rule for the caller. An unreadable rule is no rule,
// as in Python: the notice is an addition to the list, never a reason to fail the request.
func (u *unit) noticeRule(ctx context.Context, call apix.Call) NoticeRule {
	rule, err := u.ports.Notices.Rule(ctx, call)
	if err != nil {
		return NoticeRule{}
	}
	return rule
}

// pending lists what the caller should see now, with the maintenance notice first when the
// flag rule admits the caller, the notice is before its stop and the caller has not
// dismissed it.
func (u *unit) pending(ctx context.Context, call apix.Call, req rules.PendingQuery) ([]rules.Announcement, error) {
	now := u.clock.Now()
	req.UID = call.Tenant()
	active, dismissed, err := u.ports.Announcements.Pending(ctx, call)
	if err != nil {
		if err = u.servedEmpty(err); err != nil {
			return nil, err
		}
		active, dismissed = nil, nil
	}
	out := rules.PendingAnnouncements(active, dismissed, req, now)
	rule := u.noticeRule(ctx, call)
	if !rule.Admits {
		return out, nil
	}
	notice, ok := rules.ActiveNotice(rule.Payload, now)
	if !ok || dismissed[strings.TrimSpace(notice.ID)] {
		return out, nil
	}
	return append([]rules.Announcement{rules.NoticeAnnouncement(notice)}, out...), nil
}

type dismissRequest struct {
	id         string
	ctaClicked bool
	now        time.Time
}

func (u *unit) decodeDismiss(in apix.Input) (dismissRequest, *apix.Error) {
	m, fail := bodyModel(in)
	if fail != nil {
		return dismissRequest{}, fail
	}
	clicked := m.boolean("cta_clicked", defaulted, false)
	if fail := m.refusal(); fail != nil {
		return dismissRequest{}, fail
	}
	return dismissRequest{id: strings.TrimSpace(in.Path("announcement_id")), ctaClicked: clicked, now: u.clock.Now()}, nil
}

// dismiss records a dismissal. The id must name an announcement, or be a maintenance-notice
// id, which has no document.
func (u *unit) dismiss(ctx context.Context, call apix.Call, req dismissRequest) (actionBody, error) {
	missing := &apix.Error{Status: 404, Reason: ReasonAnnouncementMissing, Detail: announcementNotFound}
	if req.id == "" {
		return actionBody{}, missing
	}
	// The dark mount has no free-history rule. Its reserved notice never
	// creates a regular dismissal, even if a document uses the same ID.
	if req.id == "free-history-notice-v1" {
		return actionBody{Success: false, Message: "Announcement dismissed"}, nil
	}
	// An unreadable rule leaves only the default notice id acceptable, as in Python.
	rule := u.noticeRule(ctx, call)
	allowMissing := slices.Contains(rules.NoticeIDs(rule.RulePayload), req.id)
	found, err := u.ports.Announcements.Dismiss(ctx, call, req.id, req.ctaClicked, allowMissing, req.now)
	switch {
	case errors.Is(err, ErrUnavailable):
		return actionBody{}, announcementUnavailable()
	case err != nil:
		return actionBody{}, err
	case !found:
		return actionBody{}, missing
	}
	return actionBody{Success: true, Message: "Announcement dismissed"}, nil
}
