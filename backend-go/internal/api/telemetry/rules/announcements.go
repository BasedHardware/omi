package rules

import (
	"sort"
	"strings"
	"time"
)

// Announcement types and triggers (backend/models/announcement.py).
const (
	AnnouncementChangelog = "changelog"
	AnnouncementFeature   = "feature"
	AnnouncementGeneral   = "announcement"

	TriggerImmediate       = "immediate"
	TriggerVersionUpgrade  = "version_upgrade"
	TriggerFirmwareUpgrade = "firmware_upgrade"
)

// InAnnouncementTypes reports membership of AnnouncementType.
func InAnnouncementTypes(v string) bool {
	return v == AnnouncementChangelog || v == AnnouncementFeature || v == AnnouncementGeneral
}

// InTriggerTypes reports membership of TriggerType.
func InTriggerTypes(v string) bool {
	return v == TriggerImmediate || v == TriggerVersionUpgrade || v == TriggerFirmwareUpgrade
}

// Targeting says who sees an announcement. A nil pointer or slice is a Python None.
type Targeting struct {
	AppVersionMin      *string
	AppVersionMax      *string
	FirmwareVersionMin *string
	FirmwareVersionMax *string
	DeviceModels       []string
	Platforms          []string
	Trigger            string
	TestUIDs           []string
}

// Display says when and how an announcement is shown.
type Display struct {
	Priority    int64
	StartAt     *time.Time
	ExpiresAt   *time.Time
	Dismissible bool
	ShowOnce    bool
}

// Announcement is one announcement document. A nil pointer or slice is a Python None.
type Announcement struct {
	ID              string
	Type            string
	CreatedAt       time.Time
	Active          bool
	AppVersion      *string
	FirmwareVersion *string
	DeviceModels    []string
	ExpiresAt       *time.Time
	Targeting       *Targeting
	Display         *Display
	Content         map[string]any
}

func text(p *string) string {
	if p == nil {
		return ""
	}
	return *p
}

// effectiveTargeting is get_effective_targeting: the new targeting, or one derived from
// the legacy exact-version fields.
func (a Announcement) effectiveTargeting() Targeting {
	if a.Targeting != nil {
		return *a.Targeting
	}
	return Targeting{
		AppVersionMin: a.AppVersion, AppVersionMax: a.AppVersion,
		FirmwareVersionMin: a.FirmwareVersion, FirmwareVersionMax: a.FirmwareVersion,
		DeviceModels: a.DeviceModels, Trigger: TriggerVersionUpgrade,
	}
}

// effectiveDisplay is get_effective_display.
func (a Announcement) effectiveDisplay() Display {
	if a.Display != nil {
		return *a.Display
	}
	return Display{ExpiresAt: a.ExpiresAt, Dismissible: true, ShowOnce: true}
}

// ChangelogsBetween is get_app_changelogs: changelogs with from < app_version <= to,
// newest version first. all is the active changelogs in query order.
func ChangelogsBetween(all []Announcement, from, to string) []Announcement {
	out := []Announcement{}
	for _, a := range all {
		v := text(a.AppVersion)
		if v != "" && CompareVersions(from, v) < 0 && CompareVersions(v, to) <= 0 {
			out = append(out, a)
		}
	}
	sortNewestVersionFirst(out)
	return out
}

// RecentChangelogs is get_recent_changelogs: the newest limit changelogs, optionally only
// those at or below maxVersion.
func RecentChangelogs(all []Announcement, limit int, maxVersion string) []Announcement {
	out := []Announcement{}
	if limit <= 0 {
		return out
	}
	for _, a := range all {
		v := text(a.AppVersion)
		if v == "" || (maxVersion != "" && CompareVersions(v, maxVersion) > 0) {
			continue
		}
		out = append(out, a)
	}
	sortNewestVersionFirst(out)
	if len(out) > limit {
		out = out[:limit]
	}
	return out
}

func sortNewestVersionFirst(items []Announcement) {
	sort.SliceStable(items, func(i, j int) bool {
		return versionAfter(orZero(text(items[i].AppVersion)), orZero(text(items[j].AppVersion)))
	})
}

func orZero(v string) string {
	if v == "" {
		return "0"
	}
	return v
}

// FirmwareFeatures is the in-memory half of get_firmware_features: a feature that names
// device models is kept only for one of them, when the caller names a model.
func FirmwareFeatures(all []Announcement, deviceModel string) []Announcement {
	out := []Announcement{}
	for _, a := range all {
		if deviceModel != "" && len(a.DeviceModels) > 0 && !contains(a.DeviceModels, deviceModel) {
			continue
		}
		out = append(out, a)
	}
	return out
}

// CheckedAt is the general route's parse of last_checked_at: an ISO instant (UTC when it
// carries no offset), or nothing when the text does not parse.
func CheckedAt(text string) (time.Time, bool) {
	if text == "" {
		return time.Time{}, false
	}
	at, _, ok := ParseISO(text)
	return at, ok
}

// GeneralAnnouncements is get_general_announcements: unexpired announcements created after
// checkedAt (when given), newest first.
func GeneralAnnouncements(all []Announcement, checkedAt time.Time, hasCheckedAt bool, now time.Time) []Announcement {
	out := []Announcement{}
	for _, a := range all {
		if hasCheckedAt && !a.CreatedAt.After(checkedAt) {
			continue
		}
		if a.ExpiresAt != nil && a.ExpiresAt.Before(now) {
			continue
		}
		out = append(out, a)
	}
	SortNewestFirst(out)
	return out
}

// SortNewestFirst orders by creation time, newest first, keeping query order for ties.
func SortNewestFirst(items []Announcement) {
	sort.SliceStable(items, func(i, j int) bool { return items[i].CreatedAt.After(items[j].CreatedAt) })
}

// PendingQuery is the caller of the pending route.
type PendingQuery struct {
	UID             string
	AppVersion      string
	Platform        string
	Trigger         string // app_launch, version_upgrade or firmware_upgrade
	FirmwareVersion string
	DeviceModel     string
}

// PendingQueryCheck is the route's validation: the 400 detail of the first failure, or "".
func PendingQueryCheck(q PendingQuery) string {
	if q.Platform != "ios" && q.Platform != "android" {
		return "Platform must be 'ios' or 'android'"
	}
	switch q.Trigger {
	case "app_launch", "version_upgrade", "firmware_upgrade":
		return ""
	}
	return "Trigger must be 'app_launch', 'version_upgrade', or 'firmware_upgrade'"
}

func requestedTrigger(trigger string) string {
	switch trigger {
	case "version_upgrade":
		return TriggerVersionUpgrade
	case "firmware_upgrade":
		return TriggerFirmwareUpgrade
	default:
		return TriggerImmediate
	}
}

// PendingAnnouncements is get_pending_announcements: the active announcements this caller
// should see now, highest priority first. dismissed is the caller's dismissed ids.
func PendingAnnouncements(active []Announcement, dismissed map[string]bool, q PendingQuery, now time.Time) []Announcement {
	out := []Announcement{}
	uid := strings.TrimSpace(q.UID)
	if uid == "" {
		return out
	}
	for _, a := range active {
		if pendingFor(a, dismissed, q, uid, now) {
			out = append(out, a)
		}
	}
	sort.SliceStable(out, func(i, j int) bool {
		return out[i].effectiveDisplay().Priority > out[j].effectiveDisplay().Priority
	})
	return out
}

func pendingFor(a Announcement, dismissed map[string]bool, q PendingQuery, uid string, now time.Time) bool {
	targeting := a.effectiveTargeting()
	if !showable(a, dismissed, now) {
		return false
	}
	// An immediate announcement shows on every trigger; any other shows only on its own.
	if targeting.Trigger != requestedTrigger(q.Trigger) && targeting.Trigger != TriggerImmediate {
		return false
	}
	if len(targeting.Platforms) > 0 && !contains(targeting.Platforms, q.Platform) {
		return false
	}
	if !withinVersions(q.AppVersion, text(targeting.AppVersionMin), text(targeting.AppVersionMax)) {
		return false
	}
	if !firmwareWithin(q.FirmwareVersion, text(targeting.FirmwareVersionMin), text(targeting.FirmwareVersionMax)) {
		return false
	}
	if len(targeting.DeviceModels) > 0 && (q.DeviceModel == "" || !contains(targeting.DeviceModels, q.DeviceModel)) {
		return false
	}
	return len(targeting.TestUIDs) == 0 || containsTrimmed(targeting.TestUIDs, uid)
}

// showable reports whether the announcement's display rules allow it now: not already
// dismissed when it shows once, started, and not expired by its display or its own expiry.
func showable(a Announcement, dismissed map[string]bool, now time.Time) bool {
	display := a.effectiveDisplay()
	if display.ShowOnce && dismissed[a.ID] {
		return false
	}
	expires := display.ExpiresAt
	if expires == nil {
		expires = a.ExpiresAt
	}
	return (display.StartAt == nil || !now.Before(*display.StartAt)) && (expires == nil || !now.After(*expires))
}

// firmwareWithin is the firmware half of the targeting: with no bound it admits everyone;
// with one, the caller must report a firmware version inside it.
func firmwareWithin(have, low, high string) bool {
	if low == "" && high == "" {
		return true
	}
	return have != "" && withinVersions(have, low, high)
}

func withinVersions(have, low, high string) bool {
	if low != "" && CompareVersions(have, low) < 0 {
		return false
	}
	return high == "" || CompareVersions(have, high) <= 0
}

func containsTrimmed(items []string, wanted string) bool {
	for _, item := range items {
		if strings.TrimSpace(item) == wanted {
			return true
		}
	}
	return false
}
