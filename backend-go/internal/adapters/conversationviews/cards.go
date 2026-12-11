package conversationviews

import (
	"context"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/base64"
	"encoding/json"
	"path"
	"slices"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/conversations"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// Cards tracks the raw window independently of the visible projections.
type Cards struct {
	Rows               []Detail
	Consumed           int
	HasMore, Truncated bool
	NextCursor         string
}

type cardPosition struct {
	Created time.Time `json:"ts"`
	ID      string    `json:"id"`
}

func cardMAC(key, scope, body []byte) []byte {
	mac := hmac.New(sha256.New, key)
	mac.Write(scope)
	mac.Write(body)
	return mac.Sum(nil)
}

func resumeCard(token string, key, scope []byte) (cardPosition, error) {
	var pos cardPosition
	if len(token) > 4096 {
		return pos, &apix.Error{Status: 400, Reason: apix.ReasonInvalidRequest, Detail: "Invalid cursor"}
	}
	raw, err := base64.RawURLEncoding.DecodeString(token)
	if err != nil || len(raw) <= sha256.Size || !hmac.Equal(raw[:sha256.Size], cardMAC(key, scope, raw[sha256.Size:])) ||
		json.Unmarshal(raw[sha256.Size:], &pos) != nil || pos.Created.IsZero() || path.Base(pos.ID) != pos.ID || pos.ID == "" {
		return pos, &apix.Error{Status: 400, Reason: apix.ReasonInvalidRequest, Detail: "Invalid cursor"}
	}
	return pos, nil
}

// CardPage probes one extra candidate in the same snapshot as the visibility checks.
func (s *Store) CardPage(ctx context.Context, call apix.Call, f conversations.Filter, categories []string, cursor *string, keyset bool, key []byte) (Cards, error) {
	owner := call.Tenant()
	parent, err := docstore.Doc("users", owner)
	if err != nil {
		return Cards{}, err
	}
	if f.Limit < 1 || f.Limit > 200 || f.Offset < 0 || keyset && len(key) == 0 {
		return Cards{}, ErrUnsupported
	}
	cats := slices.Sorted(slices.Values(categories))
	scope, err := json.Marshal([]any{"developer_conversations", owner, f.Start, f.End, cats})
	if err != nil {
		return Cards{}, err
	}
	scan := pageScan(filterScan(f, f.Limit+1, 0))
	if len(cats) > 0 {
		scan.Filters = append(scan.Filters, docstore.Filter{Field: "structured.category", Operator: "in", Value: slices.Compact(cats)})
	}
	if err = applyCursor(&scan, owner, f.Offset, cursor, keyset, key, scope); err != nil {
		return Cards{}, err
	}
	var result Cards
	err = s.docs.FencedRead(ctx, call, owner, func(tx *docstore.Tx) error {
		rows, truncated, e := cardWindow(tx, parent, scan, f.Offset, 5000)
		if e != nil {
			return e
		}
		n := min(f.Limit, len(rows))
		result = Cards{Consumed: n, HasMore: len(rows) > n, Truncated: truncated}
		if keyset && n > 0 && (result.HasMore || truncated) {
			last := rows[n-1]
			result.NextCursor, e = signCard(last, key, scope)
			if e != nil {
				return e
			}
		}
		var page conversations.Page
		if e = s.projectPage(tx, owner, parent, rows[:n], false, false, false, &page); e != nil {
			return e
		}
		result.Rows = page.Rows
		return nil
	})
	return result, err
}

func cardWindow(tx *docstore.Tx, parent docstore.Ref, scan docstore.GroupScan, skip, remaining int) ([]docstore.ScanRow, bool, error) {
	target := scan.Limit
	for remaining > 0 {
		scan.Limit = min(remaining, target)
		if skip > 0 {
			scan.Limit = min(skip, 500, remaining)
		}
		rows, err := tx.ScanChildren(parent, scan)
		if err != nil {
			return nil, false, err
		}
		if skip == 0 {
			return rows, len(rows) == remaining && remaining < target, nil
		}
		if len(rows) < scan.Limit {
			return nil, false, nil
		}
		last := rows[len(rows)-1]
		scan.AfterPath = last.Path
		scan.After = []any{last.Fields["created_at"]}
		remaining -= len(rows)
		skip -= len(rows)
	}
	return nil, true, nil
}

func signCard(last docstore.ScanRow, key, scope []byte) (string, error) {
	stamp, ok := last.Fields["created_at"].(time.Time)
	if !ok {
		return "", ErrUnsupported
	}
	body, encodeErr := json.Marshal(cardPosition{stamp, path.Base(last.Path)})
	if encodeErr != nil {
		return "", encodeErr
	}
	return base64.RawURLEncoding.EncodeToString(append(cardMAC(key, scope, body), body...)), nil
}

func applyCursor(scan *docstore.GroupScan, owner string, offset int, cursor *string, keyset bool, key, scope []byte) error {
	if cursor != nil && (*cursor != "" || keyset) {
		if offset != 0 || !keyset {
			return &apix.Error{Status: 400, Reason: apix.ReasonInvalidRequest, Detail: "cursor and offset are mutually exclusive."}
		}
		pos, e := resumeCard(*cursor, key, scope)
		if e != nil {
			return e
		}
		scan.AfterPath = "users/" + owner + "/conversations/" + pos.ID
		scan.After = []any{pos.Created}
	}
	return nil
}
