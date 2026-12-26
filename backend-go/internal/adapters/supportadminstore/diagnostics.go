package supportadminstore

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"io"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/supportadmin"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// PrivateObjects opens objects in the bound private device diagnostics bucket.
// An absent object must return ErrNotFound.
type PrivateObjects interface {
	Open(context.Context, apix.Call, string) (io.ReadCloser, error)
}

// DiagnosticsStore resolves a private ticket and reads its owner-bound object.
type DiagnosticsStore struct{ objects PrivateObjects }

// NewDiagnostics requires a private bucket reader.
func NewDiagnostics(objects PrivateObjects) (*DiagnosticsStore, error) {
	if objects == nil {
		return nil, errors.New("supportadmin: private diagnostics bucket is required")
	}
	return &DiagnosticsStore{objects: objects}, nil
}

func indexPath(ticket string) string { return "diagnostics/tickets/" + ticket + ".json" }

// TicketOwner reads the index without retaining its object path.
func (s *DiagnosticsStore) TicketOwner(ctx context.Context, call apix.Call, ticket string) (string, error) {
	var owner struct {
		UID string `json:"uid"`
	}
	err := s.readJSON(ctx, call, indexPath(ticket), 4096, &owner)
	return owner.UID, err
}

// Bundle checks the owner/path binding again before opening the bounded object.
func (s *DiagnosticsStore) Bundle(ctx context.Context, call apix.Call, uid supportadmin.TargetUID, ticket string) (map[string]any, error) {
	var index struct {
		UID  string `json:"uid"`
		Path string `json:"path"`
	}
	if err := s.readJSON(ctx, call, indexPath(ticket), 4096, &index); err != nil {
		return nil, err
	}
	return s.readBundle(ctx, call, uid, ticket, index.UID, index.Path)
}

func (s *DiagnosticsStore) readBundle(ctx context.Context, call apix.Call, uid supportadmin.TargetUID, ticket, owner, object string) (map[string]any, error) {
	path := "diagnostics/" + uid.String() + "/" + ticket + ".json"
	if owner != uid.String() || object != path {
		return nil, supportadmin.ErrNotFound
	}
	var bundle map[string]any
	if err := s.readJSON(ctx, call, path, 4*1024*1024, &bundle); err != nil {
		return nil, err
	}
	if bundle == nil {
		return nil, errors.New("supportadmin: invalid diagnostics object")
	}
	return bundle, nil
}

func (s *DiagnosticsStore) readJSON(ctx context.Context, call apix.Call, path string, limit int64, dst any) error {
	if err := call.Err(); err != nil {
		return err
	}
	reader, err := s.objects.Open(ctx, call, path)
	if err != nil {
		return err
	}
	body, err := io.ReadAll(io.LimitReader(reader, limit+1))
	if err = errors.Join(err, reader.Close()); err != nil {
		return err
	}
	if int64(len(body)) > limit {
		return errors.New("supportadmin: diagnostics object too large")
	}
	decoder := json.NewDecoder(bytes.NewReader(body))
	decoder.UseNumber()
	if err := decoder.Decode(dst); err != nil {
		return err
	}
	if err := decoder.Decode(new(any)); !errors.Is(err, io.EOF) {
		return errors.New("supportadmin: trailing data in diagnostics object")
	}
	return nil
}

const chunkCollection = "mobile_chunk_diagnostics"

// ChunkPage checks expiry before decoding one stored page. It never reads or
// retries sync jobs. Ledger enrichment runs separately behind the target fence.
func (s *Store) ChunkPage(ctx context.Context, call apix.Call, uid supportadmin.TargetUID, query supportadmin.ChunkQuery, now time.Time) (supportadmin.ChunkPage, error) {
	plane, err := s.targetPlane(ctx, call, uid)
	if err != nil {
		return supportadmin.ChunkPage{}, err
	}
	prefix := strconv.Itoa(int(query.Window)) + "_"
	path := "users/" + uid.String() + "/" + chunkCollection + "/" + prefix
	scan := docstore.GroupScan{Collection: chunkCollection, Fields: []string{"expires_at", "payload"}, StartPath: path + "0", Limit: 2}
	if query.After != "" {
		scan.StartPath, scan.AfterPath = "", path+string(query.After)
	}
	rows, err := plane.Owners.ScanChildren(ctx, call, uid, scan)
	if err != nil {
		return supportadmin.ChunkPage{}, err
	}
	return decodePage(rows, path, now)
}

func decodePage(rows []docstore.ScanRow, path string, now time.Time) (supportadmin.ChunkPage, error) {
	var page supportadmin.ChunkPage
	if len(rows) == 0 || !strings.HasPrefix(rows[0].Path, path) {
		return page, nil
	}
	cursor, valid := supportadmin.ParseChunkCursor(strings.TrimPrefix(rows[0].Path, path))
	if !valid {
		return page, errors.New("supportadmin: invalid chunk page id")
	}
	if len(rows) > 1 && strings.HasPrefix(rows[1].Path, path) {
		if _, ok := supportadmin.ParseChunkCursor(strings.TrimPrefix(rows[1].Path, path)); ok {
			page.Next = &cursor
		}
	}
	if expires, ok := rows[0].Fields["expires_at"].(time.Time); !ok || !expires.After(now) {
		return page, nil
	}
	payload, ok := rows[0].Fields["payload"].([]byte)
	if !ok || len(payload) > 128*1024 {
		return supportadmin.ChunkPage{}, errors.New("supportadmin: invalid chunk report payload")
	}
	decoder := json.NewDecoder(bytes.NewReader(payload))
	decoder.UseNumber()
	if err := decoder.Decode(&page.Report); err != nil {
		return supportadmin.ChunkPage{}, err
	}
	if err := decoder.Decode(new(any)); !errors.Is(err, io.EOF) {
		return supportadmin.ChunkPage{}, errors.New("supportadmin: trailing chunk report data")
	}
	return page, nil
}
