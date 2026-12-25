// Package integrationsstore provides projected Firestore reads and shared developer views.
package integrationsstore

import (
	"context"
	"errors"
	"net/http"
	"strconv"
	"strings"
	"time"

	integrationapi "github.com/BasedHardware/omi/backend-go/internal/api/integrations"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

// Store owns integration-specific reads.
type Store struct {
	docs  *docstore.Store
	redis *redisx.Client
}

// New builds an integration store over Firestore and Redis.
func New(docs *docstore.Store, redis *redisx.Client) (*Store, error) {
	if docs == nil {
		return nil, errors.New("integrationsstore: a Firestore store is required")
	}
	return &Store{docs: docs, redis: redis}, nil
}

func responseError(status int, reason apix.Reason, detail any) *apix.Error {
	return &apix.Error{Status: status, Reason: reason, Detail: detail}
}

func internalReadError() *apix.Error {
	return &apix.Error{Status: http.StatusInternalServerError, Reason: integrationapi.ReadFailed,
		Raw: []byte("Internal Server Error"), Header: map[string]string{"Content-Type": "text/plain; charset=utf-8"}}
}

func unavailableFence() *apix.Error {
	return responseError(http.StatusServiceUnavailable, apix.ReasonGateUnavailable,
		map[string]any{"code": "account_deletion_state_unavailable", "retryable": true})
}

func failedRead(err error) error {
	if err == nil {
		return nil
	}
	if response, ok := errors.AsType[*apix.Error](err); ok {
		return response
	}
	if errors.Is(err, docstore.ErrOwnerDeleting) {
		return responseError(http.StatusForbidden, apix.ReasonAccountDeleting,
			map[string]any{"code": "account_deletion_in_progress", "status": "in_progress", "retryable": false})
	}
	return internalReadError()
}

func (s *Store) fenced(ctx context.Context, call apix.Call, fn func(*docstore.Tx) error) error {
	return s.transactRead(ctx, call, s.docs.FencedRead, fn)
}

type readTransaction func(context.Context, docstore.Live, string, func(*docstore.Tx) error) error

func (s *Store) transactRead(ctx context.Context, call apix.Call, transaction readTransaction, fn func(*docstore.Tx) error) error {
	allowed := false
	err := transaction(ctx, call, call.Tenant(), func(tx *docstore.Tx) error {
		allowed = true
		return fn(tx)
	})
	return s.readResult(ctx, call, allowed, err)
}

func (s *Store) readTenant(ctx context.Context, call apix.Call, fn func(docstore.TenantReadTx) error) error {
	allowed := false
	err := s.docs.ReadTenant(ctx, call, func(tx docstore.TenantReadTx) error {
		allowed = true
		return fn(tx)
	})
	return s.readResult(ctx, call, allowed, err)
}

func (s *Store) readResult(ctx context.Context, call apix.Call, allowed bool, err error) error {
	if errors.Is(err, docstore.ErrOwnerDeleting) {
		return s.deletionRefusal(ctx, call.Tenant(), err)
	}
	if err != nil && !allowed && call.Err() == nil {
		return unavailableFence()
	}
	return failedRead(err)
}

// The marker was allowed by the shell and changed before the transactional gate.
func (s *Store) deletionRefusal(ctx context.Context, owner string, err error) error {
	ctx, cancel := context.WithTimeout(ctx, time.Second)
	defer cancel()
	marker, readErr := s.docs.ReadDeletionMarker(ctx, owner)
	if readErr != nil {
		return unavailableFence()
	}
	if state := rules.Gate(marker != nil, marker["wipe_status"]); state.Blocked {
		return responseError(http.StatusForbidden, apix.ReasonAccountDeleting,
			map[string]any{"code": state.Code, "status": state.Status, "retryable": false})
	}
	return failedRead(err)
}

func get(tx *docstore.Tx, collection, id string, more ...string) (map[string]any, error) {
	ref, err := docstore.Doc(collection, id, more...)
	if err != nil {
		return nil, err
	}
	var fields map[string]any
	exists, err := tx.Get(ref, &fields)
	if exists && fields == nil {
		fields = make(map[string]any)
	}
	return fields, err
}

func grant(tx docstore.TenantReadTx, key string, dst any) error {
	_, err := tx.Get([]string{"integrations", key}, dst)
	return err
}

func scanChildren(tx docstore.TenantReadTx, scan docstore.GroupScan, limit int) ([]docstore.ScanRow, error) {
	return pages(scan, limit, func(page docstore.GroupScan) ([]docstore.ScanRow, error) {
		return tx.ScanChildren(nil, page)
	})
}

// A negative limit reads the whole equality scan, as the X kind query does in Python.
func pages(scan docstore.GroupScan, limit int, query func(docstore.GroupScan) ([]docstore.ScanRow, error)) ([]docstore.ScanRow, error) {
	rows := make([]docstore.ScanRow, 0)
	for limit != 0 {
		scan.Limit = 500
		if limit > 0 {
			scan.Limit = min(limit, scan.Limit)
			limit -= scan.Limit
		}
		batch, err := query(scan)
		if err != nil {
			return nil, err
		}
		rows = append(rows, batch...)
		if len(batch) < scan.Limit || limit == 0 {
			break
		}
		scan, err = scan.AfterRow(batch[len(batch)-1])
		if err != nil {
			return nil, err
		}
	}
	return rows, nil
}

func truth(value any) bool {
	switch v := value.(type) {
	case nil:
		return false
	case bool:
		return v
	case string:
		return v != ""
	case int64:
		return v != 0
	case float64:
		return v != 0
	case []any:
		return len(v) != 0
	case map[string]any:
		return len(v) != 0
	default:
		return true
	}
}

func text(value any) *string {
	if v, ok := value.(string); ok {
		return &v
	}
	return nil
}

func integer(value any) *int64 {
	switch v := value.(type) {
	case int64:
		return &v
	case float64:
		if n := int64(v); float64(n) == v {
			return &n
		}
	case string:
		if n, err := strconv.ParseInt(strings.TrimSpace(v), 10, 64); err == nil {
			return &n
		}
	case bool:
		var n int64
		if v {
			n = 1
		}
		return &n
	}
	return nil
}

func timestamp(t time.Time) string {
	t = t.Truncate(time.Microsecond)
	if t.Nanosecond() == 0 {
		return t.Format(time.RFC3339)
	}
	return t.Format("2006-01-02T15:04:05.000000Z07:00")
}
