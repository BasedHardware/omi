package screenframestore

import (
	"context"
	"fmt"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/screenframes"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

const requestCollection = "frame_requests"

func request(tx *docstore.Tx, owner, id string) (docstore.Ref, screenframes.FrameRequest, error) {
	row := screenframes.FrameRequest{ID: id, State: screenframes.Requested, Cleanup: "not_required"}
	ref, err := ownerRef(owner, requestCollection, id)
	if err != nil {
		return ref, row, err
	}
	found, err := tx.Get(ref, &row)
	if err == nil && (!found || row.ID != id || row.Owner != owner) {
		err = screenframes.ErrMissing
	}
	return ref, row, err
}

func activeFilter(includeAttached bool) docstore.Filter {
	states := []string{string(screenframes.Requested), string(screenframes.Claimed), string(screenframes.Uploaded)}
	if includeAttached {
		states = append(states, string(screenframes.Attached))
	}
	return filter("state", "in", states)
}

func deviceFilter(device screenframes.Device) []docstore.Filter {
	return []docstore.Filter{filter("device_id", "==", device.ID), filter("account_generation", "==", device.Generation)}
}

func scanQueue(tx *docstore.Tx, owner string, scan docstore.GroupScan) ([]docstore.ScanRow, error) {
	user, err := ownerRef(owner)
	if err != nil {
		return nil, err
	}
	scan.Collection = requestCollection
	return tx.ScanChildren(user, scan)
}

func stamp(fields map[string]any, key string) time.Time {
	return field[time.Time](fields, key)
}

func stringValue(v *string) string {
	if v == nil {
		return ""
	}
	return *v
}

// Create preserves the Python request hash, retry window and device quota.
func (s Store) Create(ctx context.Context, call apix.Call, req screenframes.CreateRequest) (screenframes.Envelope, error) {
	var result screenframes.Envelope
	now := s.now()
	err := s.write(ctx, call, func(tx *docstore.Tx, owner string) error {
		var err error
		result, err = create(tx, owner, req, now)
		return err
	})
	return result, err
}

func create(tx *docstore.Tx, owner string, req screenframes.CreateRequest, now time.Time) (screenframes.Envelope, error) {
	if err := generation(tx, owner, req.Generation); err != nil {
		return screenframes.Envelope{}, err
	}
	if req.ID == "" || req.Dedupe == "" {
		return screenframes.Envelope{}, screenframes.ErrConflict
	}
	dedupe := digest(strings.Join([]string{req.Dedupe, stringValue(req.Conversation), stringValue(req.Screenshot)}, "\x00"))
	attempts, err := scanQueue(tx, owner, docstore.GroupScan{
		Fields: []string{"attempt_number", "state", "expires_at"}, Limit: screenframes.BatchLimit,
		Orders: []docstore.ScanOrder{{Field: "attempt_number", Descending: true}}, DocumentIDDescending: true,
		Filters: append(deviceFilter(req.Device), filter("dedupe_key", "==", dedupe)),
	})
	if err != nil {
		return screenframes.Envelope{}, err
	}
	for _, row := range attempts {
		if screenframes.State(text(row.Fields, "state")).Active() && now.Before(stamp(row.Fields, "expires_at")) {
			_, existing, err := request(tx, owner, documentID(row))
			return screenframes.Envelope{Request: existing, Deduplicated: true}, err
		}
	}
	attempt := int64(0)
	if len(attempts) != 0 {
		attempt = integer(attempts[0].Fields, "attempt_number") + 1
	}
	return enqueue(tx, owner, req, now, dedupe, attempt)
}

// Python hashes the original target values before FrameRequest normalizes them.
func normalizedTarget(value *string) *string {
	target := strings.TrimSpace(stringValue(value))
	if target == "" {
		return nil
	}
	return &target
}

func enqueue(tx *docstore.Tx, owner string, req screenframes.CreateRequest, now time.Time, dedupe string, attempt int64) (screenframes.Envelope, error) {
	if stringValue(req.Conversation) != "" {
		conflicts, err := scanQueue(tx, owner, docstore.GroupScan{
			Fields: []string{"state"}, Limit: 1,
			Filters: []docstore.Filter{filter("conversation_id", "==", *req.Conversation), activeFilter(true)},
		})
		if err != nil {
			return screenframes.Envelope{}, err
		}
		if len(conflicts) != 0 {
			return screenframes.Envelope{}, screenframes.ErrConflict
		}
	}
	count, total, err := quota(tx, owner, req.Device, now)
	if err != nil {
		return screenframes.Envelope{}, err
	}
	if count >= 8 || total > 50<<20 {
		return screenframes.Envelope{}, screenframes.ErrConflict
	}
	ttl := int64(screenframes.MaxTTLSeconds)
	if req.TTL != nil {
		ttl = *req.TTL
	}
	window := now.Unix() / 60
	id := "frame-" + digest(fmt.Sprintf("%s:%d:%d:%d", dedupe, req.Generation, window, attempt))
	ref, err := ownerRef(owner, requestCollection, id)
	if err != nil {
		return screenframes.Envelope{}, err
	}
	row := screenframes.FrameRequest{
		ID: id, Owner: owner, DeviceID: req.ID, Generation: req.Generation, Dedupe: dedupe, Window: window, Attempt: attempt,
		Conversation: normalizedTarget(req.Conversation), Screenshot: normalizedTarget(req.Screenshot), State: screenframes.Requested,
		Created: now, Expires: now.Add(time.Duration(ttl) * time.Second), Cleanup: "not_required",
	}
	return screenframes.Envelope{Request: row}, tx.Create(ref, row)
}

func quota(tx *docstore.Tx, owner string, device screenframes.Device, now time.Time) (int, int64, error) {
	rows, err := scanQueue(tx, owner, docstore.GroupScan{
		Fields: []string{"uid", "expires_at", "byte_count"}, Limit: screenframes.BatchLimit,
		Filters: append(deviceFilter(device), activeFilter(false)),
	})
	if err != nil {
		return 0, 0, err
	}
	var count int
	var total int64
	for _, row := range rows {
		if text(row.Fields, "uid") == owner && now.Before(stamp(row.Fields, "expires_at")) {
			count++
			total += integer(row.Fields, "byte_count")
		}
	}
	return count, total, nil
}

// Status reads a request for the owner and the current generation.
func (s Store) Status(ctx context.Context, call apix.Call, id string, expected int64) (screenframes.FrameRequest, error) {
	var row screenframes.FrameRequest
	owner := call.Tenant()
	err := s.Docs.ReadTenant(ctx, call, func(tx docstore.TenantReadTx) error {
		if err := readGeneration(tx, owner, expected); err != nil {
			return err
		}
		// Python supplies the snapshot ID when request_id is absent.
		row = screenframes.FrameRequest{ID: id, State: screenframes.Requested, Cleanup: "not_required"}
		found, err := tx.Get([]string{requestCollection, id}, &row)
		if err == nil && (!found || row.ID != id || row.Owner != owner || row.Generation != expected) {
			return screenframes.ErrMissing
		}
		return err
	})
	return row, err
}

// Pending lists requested rows or all recoverable active rows, depending on the caller.
func (s Store) Pending(ctx context.Context, call apix.Call, device screenframes.Device, limit int, recoverable bool) ([]screenframes.FrameRequest, error) {
	now := s.now()
	var result []screenframes.FrameRequest
	err := s.write(ctx, call, func(tx *docstore.Tx, owner string) error {
		if err := generation(tx, owner, device.Generation); err != nil {
			return err
		}
		expired, err := expiredRequests(tx, owner, device.Generation, now)
		if err != nil {
			return err
		}
		result, err = pending(tx, owner, device, limit, recoverable, now, expired)
		if err != nil {
			return err
		}
		return pruneRequests(tx, owner, expired, now)
	})
	return result, err
}

func expiredRequests(tx *docstore.Tx, owner string, gen int64, now time.Time) ([]docstore.ScanRow, error) {
	return scanQueue(tx, owner, docstore.GroupScan{
		Fields: []string{"storage_id"}, Limit: screenframes.BatchLimit,
		Filters: []docstore.Filter{filter("account_generation", "==", gen), activeFilter(false), filter("expires_at", "<=", now)},
		Orders:  []docstore.ScanOrder{{Field: "expires_at"}},
	})
}

func pruneRequests(tx *docstore.Tx, owner string, expired []docstore.ScanRow, now time.Time) error {
	for _, row := range expired {
		ref, err := ownerRef(owner, requestCollection, documentID(row))
		if err != nil {
			return err
		}
		state := "not_required"
		if text(row.Fields, "storage_id") != "" {
			state = "pending"
		}
		if err := tx.Update(ref, map[string]any{"state": string(screenframes.Pruned), "terminal_reason": "retention_expired",
			"cleanup_state": state, "cleanup_next_attempt_at": now}); err != nil {
			return err
		}
	}
	return nil
}

func pending(tx *docstore.Tx, owner string, device screenframes.Device, limit int, recoverable bool, now time.Time, expired []docstore.ScanRow) ([]screenframes.FrameRequest, error) {
	state := filter("state", "==", string(screenframes.Requested))
	if recoverable {
		state = activeFilter(false)
	}
	found, err := scanQueue(tx, owner, docstore.GroupScan{
		Fields: []string{"expires_at"}, Limit: limit + len(expired),
		Filters: append(deviceFilter(device), state),
		Orders:  []docstore.ScanOrder{{Field: "created_at"}},
	})
	if err != nil {
		return nil, err
	}
	pruned := make(map[string]bool, len(expired))
	for _, item := range expired {
		pruned[item.Path] = true
	}
	result := make([]screenframes.FrameRequest, 0, limit)
	for _, item := range found {
		if pruned[item.Path] {
			continue
		}
		if limit == 0 {
			break
		}
		limit--
		if !now.Before(stamp(item.Fields, "expires_at")) {
			continue
		}
		_, row, err := request(tx, owner, documentID(item))
		if err != nil {
			return nil, err
		}
		result = append(result, row)
	}
	return result, nil
}
