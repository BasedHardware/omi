package convwritestore

import (
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// BYOKRecovery admits only enrolled, validated provider names. The raw key
// never crosses the authentication fence into the allowance reader.
func (b Budget) byok(u row, now time.Time) bool {
	state := obj(u["byok"])
	seen, ok := state["last_seen_at"].(time.Time)
	return b.DeepgramStreaming && state["active"] == true && ok && now.Sub(seen) <= 7*24*time.Hour
}

func pendantBy(tx docstore.TenantReadTx, cutoff time.Time) (bool, error) {
	rows, err := tx.ScanChildren(nil, docstore.GroupScan{Collection: "conversations", Limit: 5, Fields: []string{"created_at", "pre_pairing_quarantined", "home_hidden_reason"},
		Filters: []docstore.Filter{{Field: "source", Operator: "in", Value: []string{"omi", "friend"}}, {Field: "created_at", Operator: "<=", Value: cutoff}},
		Orders:  []docstore.ScanOrder{{Field: "created_at", Descending: true}}, DocumentIDDescending: true})
	if err != nil {
		return false, err
	}
	for _, r := range rows {
		d := r.Fields
		t, ok := d["created_at"].(time.Time)
		_, hidden := d["home_hidden_reason"].(string)
		q, exists := d["pre_pairing_quarantined"]
		if ok && t.After(time.Unix(0, 0)) && (!exists || q == false) && (hidden || d["home_hidden_reason"] == nil) && d["home_hidden_reason"] != "pre_account_untrusted_capture" {
			return true, nil
		}
	}
	return false, nil
}

func (r fundingRead) pairing() (bool, error) {
	cutoff := r.now.Add(-7 * 24 * time.Hour)
	stamp, ok := r.user["first_device_paired_at"].(time.Time)
	if ok && stamp.Unix() <= cutoff.Unix() {
		return false, nil
	}
	if old, err := pendantBy(r.tx, cutoff); err != nil || old {
		return false, err
	}
	if ok && stamp.Unix() <= r.now.Unix() {
		return true, nil
	}
	return pendantBy(r.tx, r.now)
}

func (r fundingRead) grace() (live, valid bool) {
	raw := r.user["cloud_admission_grace"]
	if raw == nil {
		return false, true
	}
	d := obj(raw)
	id, hasID := d["invoice_id"].(string)
	start, s := d["started_at"].(int64)
	end, e := d["expires_at"].(int64)
	_, consumed := d["consumed_at"]
	if !hasID || !s || !e || !consumed || strings.TrimSpace(id) == "" || end-start != 172800 {
		return false, false
	}
	return d["consumed_at"] == nil && start <= r.now.Unix() && r.now.Unix() < end, true
}
