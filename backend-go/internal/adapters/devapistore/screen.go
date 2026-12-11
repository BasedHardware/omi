package devapistore

import (
	"context"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/base64"
	"encoding/json"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/api/developer"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

const screenCollection = "screen_activity"

type screenPosition struct {
	Time string `json:"ts"`
	ID   string `json:"id"`
}

// Screen reads a bounded screen activity page and binds its continuation to the same owner and filters.
func (s *Store) Screen(ctx context.Context, call apix.Call, q developer.ScreenQuery) ([]developer.Document, *string, error) {
	if len(s.cursorKey) < 32 {
		return nil, nil, &apix.Error{Status: 503, Reason: developer.ReasonUnavailable, Detail: "Screen activity is temporarily unavailable"}
	}
	const stampLayout = "2006-01-02 15:04:05.000"
	var start, end string
	if q.Start != nil {
		start = q.Start.Format(stampLayout)
	}
	if q.End != nil {
		end = q.End.Format(stampLayout)
	}
	scan := docstore.GroupScan{
		Collection: screenCollection, Orders: []docstore.ScanOrder{{Field: "timestamp"}},
		Fields: []string{"timestamp", "appName", "windowTitle", "ocrText"},
	}
	scan.Filters = dateFilters("timestamp", start, end)
	if q.App != nil && *q.App != "" {
		scan.Filters = append(scan.Filters, docstore.Filter{Field: "appName", Operator: "==", Value: *q.App})
	}
	binding, err := json.Marshal([]any{"developer_screen_activity", call.Tenant(), start, end, q.App})
	if err != nil {
		return nil, nil, err
	}
	if q.Cursor != nil {
		position, valid := s.decodeScreenCursor(*q.Cursor, binding)
		if !valid {
			return nil, nil, &apix.Error{Status: 400, Reason: apix.ReasonInvalidRequest, Detail: "Invalid cursor"}
		}
		scan.After = []any{position.Time}
		scan.AfterPath = "users/" + call.Tenant() + "/" + screenCollection + "/" + position.ID
	}
	rows, err := s.screenRows(ctx, call, scan, q.Limit+1)
	if err != nil {
		return nil, nil, err
	}
	var next *string
	if len(rows) > q.Limit {
		rows = rows[:q.Limit]
		last := rows[len(rows)-1]
		cursor, err := s.encodeScreenCursor(screenPosition{Time: textField(last.Fields, "timestamp"), ID: rowID(last.Path)}, binding)
		if err != nil {
			return nil, nil, err
		}
		next = &cursor
	}
	return screenProjection(rows), next, nil
}

func (s *Store) screenRows(ctx context.Context, call apix.Call, scan docstore.GroupScan, limit int) ([]docstore.ScanRow, error) {
	var result []docstore.ScanRow
	err := s.ownerRead(ctx, call, func(tx *docstore.Tx, owner docstore.Ref) error {
		result = make([]docstore.ScanRow, 0, limit)
		page := scan
		for len(result) < limit {
			page.Limit = min(500, limit-len(result))
			rows, err := tx.ScanChildren(owner, page)
			if err != nil {
				return err
			}
			result = append(result, rows...)
			if len(rows) < page.Limit {
				break
			}
			last := rows[len(rows)-1]
			page.After, page.AfterPath = []any{last.Fields["timestamp"]}, last.Path
		}
		return nil
	})
	return result, err
}

func screenProjection(rows []docstore.ScanRow) []developer.Document {
	result := make([]developer.Document, 0, len(rows))
	for _, row := range rows {
		result = append(result, developer.Document{
			"id": rowID(row.Path), "timestamp": row.Fields["timestamp"], "app_name": row.Fields["appName"],
			"window_title": row.Fields["windowTitle"], "ocr_text": row.Fields["ocrText"],
		})
	}
	return result
}

func (s *Store) encodeScreenCursor(position screenPosition, binding []byte) (string, error) {
	payload, err := json.Marshal(position)
	if err != nil {
		return "", err
	}
	encoding := base64.RawURLEncoding
	return encoding.EncodeToString(payload) + "." + encoding.EncodeToString(s.signCursor(payload, binding)), nil
}

func (s *Store) decodeScreenCursor(cursor string, binding []byte) (screenPosition, bool) {
	var position screenPosition
	payload, signature, ok := strings.Cut(cursor, ".")
	if !ok || len(cursor) > 4096 {
		return position, false
	}
	encoding := base64.RawURLEncoding.Strict()
	body, bodyErr := encoding.DecodeString(payload)
	mac, macErr := encoding.DecodeString(signature)
	if bodyErr != nil || macErr != nil || !hmac.Equal(mac, s.signCursor(body, binding)) || json.Unmarshal(body, &position) != nil {
		return position, false
	}
	_, err := docstore.Doc(screenCollection, position.ID)
	return position, err == nil && position.Time != ""
}

func (s *Store) signCursor(payload, binding []byte) []byte {
	mac := hmac.New(sha256.New, s.cursorKey)
	_, _ = mac.Write(binding)
	_, _ = mac.Write([]byte{0})
	_, _ = mac.Write(payload)
	return mac.Sum(nil)
}
