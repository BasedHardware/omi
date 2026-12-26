package userstailstore

import (
	"context"
	"encoding/json"
	"fmt"
	"io/fs"
	"os"
	"path"
	"path/filepath"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/userstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

const (
	fixtureIntents   = "chat_first_proactive_intents"
	fixtureDeferrals = "chat_first_deferrals"
)

func (s Store) harnessAccount(uid, scenario string) bool {
	if uid == "" || s.Stage != "local" && s.Stage != "offline" || strings.TrimSpace(s.HarnessRoot) == "" {
		return false
	}
	root := s.HarnessRoot
	if strings.HasPrefix(root, "~/") {
		home, err := os.UserHomeDir()
		if err != nil {
			return false
		}
		root = filepath.Join(home, root[2:])
	}
	data, err := fs.ReadFile(os.DirFS(root), "manifests/canonical-auth-uids.json")
	var manifest struct {
		Users doc `json:"users"`
	}
	if err != nil || json.Unmarshal(data, &manifest) != nil {
		return false
	}
	enabled := strings.TrimSpace(field[string](manifest.Users, "omi-local-emulator-chat-first-enabled-v1"))
	disabled := strings.TrimSpace(field[string](manifest.Users, "omi-local-emulator-chat-first-disabled-v1"))
	return uid == enabled && scenario != "disabled_control" || uid == disabled && (scenario == "" || scenario == "disabled_control")
}

// ChatFixture commits the requested changes before reading outcomes. A malformed
// prior intent can fail an advance response after the deferrals have moved.
func (s Store) ChatFixture(ctx context.Context, c apix.Call, scenario string, seconds int64, now time.Time) (map[string]any, error) {
	uid := c.Tenant()
	if !s.harnessAccount(uid, scenario) {
		return nil, userstail.Refuse(404, "Not found")
	}
	ref, err := docstore.Doc("users", uid, "chat_first_e2e_harness", "state")
	if err != nil {
		return nil, err
	}
	var state doc
	if scenario != "" || seconds != 0 {
		err = s.user(ctx, c, func(tx *docstore.Tx, user docstore.Ref) error {
			var changeErr error
			state, changeErr = changeChat(tx, user, ref, uid, scenario, seconds, now)
			return changeErr
		})
		if err != nil {
			return nil, err
		}
	}
	user, err := docstore.Doc("users", uid)
	if err != nil {
		return nil, err
	}
	var result doc
	err = s.Docs.FencedRead(ctx, c, uid, func(tx *docstore.Tx) error {
		snapshot := state
		if snapshot == nil {
			if _, readErr := tx.Get(ref, &snapshot); readErr != nil {
				return readErr
			}
		}
		var readErr error
		result, readErr = fixtureOutcome(tx, user, snapshot)
		return readErr
	})
	return result, err
}

func fixtureNumber(state doc, key string) (int64, bool) {
	v, exists := state[key]
	if !exists {
		return 0, true
	}
	switch n := v.(type) {
	case float64:
		return int64(n), true
	case bool:
		if n {
			return 1, true
		}
		return 0, true
	}
	i, err := strconv.ParseInt(strings.TrimSpace(fmt.Sprint(v)), 10, 64)
	return i, err == nil
}

func unprepared() error { return userstail.Refuse(409, "Fixture is not prepared") }
func fixtureFailure() error {
	return &apix.Error{Status: 500, Reason: "tail_refusal", Raw: []byte("Internal Server Error"), Header: map[string]string{"Content-Type": "text/plain; charset=utf-8"}}
}

func fixtureRows(tx *docstore.Tx, user docstore.Ref, collection string, fields ...string) ([]docstore.ScanRow, error) {
	scan := docstore.GroupScan{Collection: collection, Fields: fields, Limit: 500}
	var rows []docstore.ScanRow
	for {
		page, err := tx.ScanChildren(user, scan)
		if err != nil {
			return nil, err
		}
		rows = append(rows, page...)
		if len(page) < scan.Limit {
			return rows, nil
		}
		scan.AfterPath = page[len(page)-1].Path
	}
}

func pending(d doc) bool { return d["account_generation"] == int64(1) && d["state"] == "pending" }

func advanceChat(tx *docstore.Tx, user docstore.Ref, uid string, now time.Time) error {
	rows, err := fixtureRows(tx, user, fixtureDeferrals, "account_generation", "state")
	if err != nil {
		return err
	}
	for _, row := range rows {
		if !pending(row.Fields) {
			continue
		}
		ref, err := docstore.Doc("users", uid, fixtureDeferrals, path.Base(row.Path))
		if err != nil {
			return err
		}
		if err = tx.Update(ref, doc{"due_at": now.Add(-time.Second)}); err != nil {
			return err
		}
	}
	return nil
}

func fixtureOutcome(tx *docstore.Tx, user docstore.Ref, state doc) (doc, error) {
	out, err := snapshotState(state)
	if err != nil {
		return nil, err
	}
	intents, err := fixtureRows(tx, user, fixtureIntents, "account_generation", "intent_id", "continuity_key", "source", "blocks", "delivery_state", "created_at")
	if err != nil {
		return nil, err
	}
	var total, ready, delivered, deferred int
	for _, row := range intents {
		d := row.Fields
		if d["account_generation"] != int64(1) {
			continue
		}
		blocks := field[[]any](d, "blocks")
		if field[string](d, "intent_id") == "" || field[string](d, "continuity_key") == "" || field[string](d, "source") == "" || d["created_at"] == nil || len(blocks) < 1 || len(blocks) > 8 {
			return nil, fixtureFailure()
		}
		total++
		delivery, exists := d["delivery_state"]
		if !exists {
			delivery = "ready"
		}
		switch delivery {
		case "ready", "pending_kernel_receipt":
			ready++
		case "delivered":
			delivered++
		case "dead_letter":
		default:
			return nil, fixtureFailure()
		}
	}
	rows, err := fixtureRows(tx, user, fixtureDeferrals, "account_generation", "state")
	if err != nil {
		return nil, err
	}
	for _, row := range rows {
		if pending(row.Fields) {
			deferred++
		}
	}
	out["materialized_intent_count"], out["ready_intent_count"] = delivered, ready
	out["proactive_intent_count"], out["pending_deferral_count"] = total, deferred
	return out, nil
}

func changeChat(tx *docstore.Tx, user, ref docstore.Ref, uid, scenario string, seconds int64, now time.Time) (doc, error) {
	var state doc
	found, err := tx.Get(ref, &state)
	if err != nil {
		return nil, err
	}
	if scenario != "" {
		revision, valid := fixtureNumber(state, "fixture_revision")
		if !valid {
			return nil, fixtureFailure()
		}
		if err = prepareChat(tx, user, uid, scenario, now); err != nil {
			return nil, err
		}
		state = doc{"fixture_case": scenario, "fixture_revision": revision + 1, "advanced_seconds": int64(0), "prepared_at": now}
	} else {
		if !found {
			return nil, unprepared()
		}
		advanced, valid := fixtureNumber(state, "advanced_seconds")
		if !valid {
			return nil, fixtureFailure()
		}
		if err = advanceChat(tx, user, uid, now); err != nil {
			return nil, err
		}
		state["advanced_seconds"] = advanced + seconds
	}
	return state, tx.Set(ref, state)
}

func snapshotState(state doc) (doc, error) {
	scenario := field[string](state, "fixture_case")
	shell, mode := "chat_first", "reachable"
	switch scenario {
	case "enabled", "question", "cold_start":
	case "disabled_control":
		shell = "legacy"
	case "unreachable_control":
		shell, mode = "legacy", "unreachable"
	default:
		return nil, unprepared()
	}
	revision, valid := fixtureNumber(state, "fixture_revision")
	if !valid || state["fixture_revision"] == nil {
		return nil, unprepared()
	}
	advanced, valid := fixtureNumber(state, "advanced_seconds")
	if !valid {
		return nil, unprepared()
	}
	if revision < 1 || advanced < 0 {
		return nil, fixtureFailure()
	}
	return doc{"fixture_case": scenario, "fixture_revision": revision, "expected_shell": shell, "control_endpoint_mode": mode, "advanced_seconds": advanced}, nil
}
