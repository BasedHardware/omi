package chatsessionstore

import (
	"encoding/json"
	"slices"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/chatsessions"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pyvalue"
)

type channelPolicy struct {
	all     bool
	stage   string
	members map[string][]string
}

// WithChannels reads the same channel policies as config.messaging at startup.
func (s *Store) WithChannels(lookup func(string) (string, bool)) *Store {
	stage, set := lookup("OMI_ENV_STAGE")
	if !set {
		stage = "local"
	}
	p := channelPolicy{stage: strings.ToLower(strings.TrimSpace(stage)), members: map[string][]string{}}
	s.channels = &p
	raw, present := lookup("OMI_MESSAGING_CHANNEL_POLICY")
	if !present {
		enabled, _ := lookup("OMI_MESSAGING_CHANNELS")
		if strings.EqualFold(enabled, "on") {
			uids, _ := lookup("OMI_MESSAGING_CHANNELS_UIDS")
			names := strings.Split(uids, ",")
			for i, uid := range names {
				names[i] = strings.TrimSpace(uid)
			}
			p.members["messaging-telegram"] = names
			p.members["messaging-imessage"] = names
		}
		return s
	}
	var policies map[string]any
	decoder := json.NewDecoder(strings.NewReader(raw))
	decoder.UseNumber()
	if !json.Valid([]byte(raw)) || decoder.Decode(&policies) != nil {
		return s
	}
	for _, name := range []string{"telegram", "imessage", "whatsapp"} {
		row, valid := policies[name].(map[string]any)
		if !valid || !validChannel(name, row) {
			continue
		}
		if row["cohort"] == "*" {
			p.all = true
			break
		}
		// Only the first two channels have membership resolvers in config.rollout_cohorts.
		if names, ok := channelNames(row["cohort"]); ok && name != "whatsapp" {
			p.members["messaging-"+name] = names
		}
	}
	return s
}

func channelNames(v any) ([]string, bool) {
	if v == nil {
		return nil, true
	}
	list, ok := v.([]any)
	var names []string
	for _, item := range list {
		name, valid := item.(string)
		if !valid {
			return nil, false
		}
		names = append(names, name)
	}
	return names, ok
}

func validChannel(name string, row map[string]any) bool {
	if row["enabled"] != true {
		return false
	}
	if v, set := row["cohort"]; set && v == nil {
		return false
	}
	plans, explicit := row["plans"]
	if _, ok := channelNames(plans); !ok || name == "imessage" && explicit && plans == nil {
		return false
	}
	capValue, set := row["seat_cap"]
	if !set || capValue == "off" || capValue == nil && name != "imessage" {
		return true
	}
	n, ok := capValue.(json.Number)
	i, err := n.Int64()
	return ok && err == nil && i >= 0
}

func (p *channelPolicy) enabled(tx docstore.TenantReadTx, uid string) bool {
	if p == nil {
		return false
	}
	if p.all {
		return true
	}
	if len(p.members) == 0 || len(uid) > 256 || strings.HasPrefix(uid, "_ramp") || strings.TrimSpace(uid) != uid || !slices.Contains([]string{"local", "prod", "dev", "offline"}, p.stage) {
		return false
	}
	var doc struct {
		Cohorts map[string]map[string]bool `firestore:"cohorts"`
	}
	found, err := tx.RolloutCohorts(&doc)
	if err != nil || found && doc.Cohorts == nil {
		return false
	}
	for name, names := range p.members {
		value, set := doc.Cohorts[p.stage][name]
		if value || !set && slices.Contains(names, uid) {
			return true
		}
	}
	return false
}

func channelRows(tx docstore.TenantReadTx, scan docstore.GroupScan) ([]docstore.ScanRow, error) {
	scan.Limit = 500
	var result []docstore.ScanRow
	for {
		rows, err := tx.ScanChildren(nil, scan)
		if err != nil {
			return nil, err
		}
		result = append(result, rows...)
		if len(rows) < scan.Limit {
			return result, nil
		}
		scan.AfterPath = rows[len(rows)-1].Path
	}
}

func visibleChannels(tx docstore.TenantReadTx, fields []string) ([]docstore.ScanRow, error) {
	links, err := channelRows(tx, docstore.GroupScan{Collection: "channel_links", Fields: []string{"visible_in_app"}})
	if err != nil {
		return nil, err
	}
	visible := map[string]bool{}
	for _, link := range links {
		if pyvalue.WithNumber(link.Fields["visible_in_app"]) {
			visible[rowID(link)] = true
		}
	}
	if len(visible) == 0 {
		return nil, nil
	}
	rows, err := channelRows(tx, docstore.GroupScan{Collection: sessions, Fields: fields})
	return slices.DeleteFunc(rows, func(row docstore.ScanRow) bool { return !visible[textOr(row.Fields["channel_link_id"], "")] }), err
}

func (s *Store) mergeChannels(tx docstore.TenantReadTx, owner string, scan docstore.GroupScan, req chatsessions.SessionList, now time.Time, extra []docstore.ScanRow) ([]chatsessions.Session, error) {
	if len(extra) == 0 {
		return s.listSessions(tx, owner, scan, req, now)
	}
	if req.Offset > maxScanRows-req.Limit {
		return nil, gatedHistory()
	}
	page := req
	page.Offset = 0
	page.Limit += req.Offset
	result, err := s.listSessions(tx, owner, scan, page, now)
	if err != nil {
		return nil, err
	}
	for _, row := range extra {
		if req.Starred != nil && (row.Fields["starred"] == true) != *req.Starred {
			continue
		}
		if row.Fields["created_at"] == nil || row.Fields["updated_at"] == nil {
			return nil, invalidSession()
		}
		session, err := s.sessionResponse(owner, rowID(row), row.Fields, now, nil)
		if err != nil {
			return nil, err
		}
		result = append(result, session)
	}
	slices.SortStableFunc(result, func(a, b chatsessions.Session) int { return b.UpdatedAt.Compare(a.UpdatedAt.Time) })
	return result[min(req.Offset, len(result)):min(page.Limit, len(result))], nil
}
