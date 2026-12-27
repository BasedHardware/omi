package adminopstailstore

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"strings"
	"time"
	"unicode/utf16"

	"google.golang.org/api/googleapi"
	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pyvalue"
)

// DeviceStorage writes the owner bundle before making it discoverable by ticket.
type DeviceStorage struct {
	Docs    *docstore.Store
	Objects *gcs.ObjectsService
	Bucket  string
	Clock   clock.Clock
	Ticket  func() string
}

// Upload checks the external write fence once for the pair.
func (s DeviceStorage) Upload(ctx context.Context, c apix.Call, data []byte) (string, error) {
	uid, ticket := c.Tenant(), s.Ticket()
	path := "diagnostics/" + uid + "/" + ticket + ".json"
	// Keep external writes outside the retryable Firestore callback.
	err := s.Docs.Fenced(ctx, c, uid, func(tx *docstore.Tx) error { return checkStorage(tx, uid, s.Clock.Now()) })
	if errors.Is(err, docstore.ErrOwnerDeleting) {
		return "", accountGateBusy()
	}
	if err != nil {
		return "", err
	}
	if err = s.put(ctx, c, path, data); err != nil {
		return "", err
	}
	owner, err := indexString(uid)
	if err != nil {
		return "", err
	}
	target, err := indexString(path)
	if err != nil {
		return "", err
	}
	index := []byte(`{"uid": ` + owner + `, "path": ` + target + `}`)
	return ticket, s.put(ctx, c, "diagnostics/tickets/"+ticket+".json", index)
}

// Python json.dumps writes ASCII, including a surrogate pair for non-BMP characters.
func indexString(value string) (string, error) {
	var buf bytes.Buffer
	enc := json.NewEncoder(&buf)
	enc.SetEscapeHTML(false)
	if err := enc.Encode(value); err != nil {
		return "", err
	}
	var out strings.Builder
	for _, r := range strings.TrimSuffix(buf.String(), "\n") {
		if r < 127 {
			out.WriteRune(r)
			continue
		}
		for _, part := range utf16.Encode([]rune{r}) {
			fmt.Fprintf(&out, "\\u%04x", part)
		}
	}
	return out.String(), nil
}

func (s DeviceStorage) put(ctx context.Context, c apix.Call, name string, body []byte) error {
	if e := c.Err(); e != nil {
		return e
	}
	_, e := s.Objects.Insert(s.Bucket, &gcs.Object{Name: name}).Media(bytes.NewReader(body), googleapi.ChunkSize(0), googleapi.ContentType("application/json")).Context(ctx).Do()
	return e
}

func checkStorage(tx *docstore.Tx, uid string, now time.Time) error {
	gate, err := docstore.Doc("legal_hold_deletion_gates", uid)
	if err != nil {
		return err
	}
	var row map[string]any
	exists, err := tx.Get(gate, &row)
	if err != nil || !exists {
		return err
	}
	if !storageAllowed(row, now) {
		return accountGateBusy()
	}
	return nil
}

func accountGateBusy() *apix.Error {
	return &apix.Error{Status: 503, Reason: "ops_unavailable", Detail: "account_gate_busy", Header: map[string]string{"Retry-After": "2"}}
}

func storageAllowed(row map[string]any, now time.Time) bool {
	uid, hasUID := row["uid"].(string)
	kind, hasKind := row["kind"].(string)
	token, hasToken := row["token"].(string)
	start, ok := row["started_at"].(time.Time)
	expiry, bounded := row["expires_at"].(time.Time)
	if row["schema_version"] != "legal_hold_deletion_gate.v1" || !hasUID || strings.TrimSpace(uid) == "" || !hasKind || !hasToken || strings.TrimSpace(kind) == "" || strings.TrimSpace(token) == "" || !ok || row["expires_at"] != nil && !bounded {
		return false
	}
	switch row["state"] {
	case "completed", "failed":
		return true
	case "running":
		if kind == "external_data_write" {
			return true
		}
		if pyvalue.Truthy(row["remote_inflight"]) {
			return false
		}
		return bounded && !now.Before(expiry) || now.Sub(start) >= 6*time.Hour
	}
	return false
}
