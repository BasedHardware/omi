package taskspacestail

import (
	"bytes"
	"context"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"strconv"
	"strings"
	"time"
	"unicode/utf16"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Address is a cell keyset position.
type Address struct{ Entity, ID string }

// SnapshotQuery describes one validated request for a snapshot page.
type SnapshotQuery struct {
	SID     string
	Since   int64
	Limit   int
	After   *Address
	invalid *apix.Error
}

// SnapshotPage keeps internal keysets separate from signed HTTP tokens.
type SnapshotPage struct {
	Rows, Entries []Document
	Next          *Address
	Head, Epoch   int64
}

// Match Python's compact ensure_ascii=True payload, including surrogate pairs.
func asciiJSON(v any) ([]byte, error) {
	var buf bytes.Buffer
	enc := json.NewEncoder(&buf)
	enc.SetEscapeHTML(false)
	if err := enc.Encode(v); err != nil {
		return nil, err
	}
	var out bytes.Buffer
	for _, r := range strings.TrimSuffix(buf.String(), "\n") {
		if r < 127 {
			out.WriteRune(r)
			continue
		}
		for _, unit := range utf16.Encode([]rune{r}) {
			fmt.Fprintf(&out, `\u%04x`, unit)
		}
	}
	return out.Bytes(), nil
}

func (s Spaces) signature(q SnapshotQuery, a Address) (string, *apix.Error) {
	if len(s.Secret) < 32 {
		return "", unavailable("snapshot_signing_unavailable", false)
	}
	data, err := asciiJSON([]any{"spaces:snapshot:v1", q.SID, q.Since, a.Entity, a.ID})
	if err != nil {
		return "", unavailable("snapshot_signing_unavailable", false)
	}
	mac := hmac.New(sha256.New, s.Secret)
	mac.Write(data)
	return hex.EncodeToString(mac.Sum(nil)), nil
}

func (s Spaces) verify(q SnapshotQuery, token string) (*Address, *apix.Error) {
	bad := refuse(422, "Invalid page token")
	if len(token) > 8192 || strings.ContainsAny(token, "\r\n") {
		return nil, bad
	}
	data, err := base64.StdEncoding.DecodeString(token)
	var parts []string
	if err != nil || json.Unmarshal(data, &parts) != nil || len(parts) != 3 || !validAddress(parts[0], parts[1]) {
		return nil, bad
	}
	a := Address{parts[0], parts[1]}
	sig, problem := s.signature(q, a)
	if problem != nil {
		return nil, problem
	}
	if !hmac.Equal([]byte(sig), []byte(parts[2])) {
		return nil, bad
	}
	return &a, nil
}

func (s Spaces) query(in apix.Input) (SnapshotQuery, *apix.Error) {
	q := SnapshotQuery{SID: in.Path("sid"), Limit: 200}
	if !s.Enabled {
		return q, unavailable("spaces_sync_api_disabled", false)
	}
	var err error
	if len(in.Query("since")) > 0 {
		q.Since, err = strconv.ParseInt(last(in, "since"), 10, 64)
		if err != nil || q.Since < 0 {
			return q, invalid("query", "since")
		}
	}
	if len(in.Query("limit")) > 0 {
		q.Limit, err = strconv.Atoi(last(in, "limit"))
		if err != nil || q.Limit < 1 || q.Limit > 500 {
			return q, invalid("query", "limit")
		}
	}
	if len(in.Query("page_token")) > 0 {
		q.After, q.invalid = s.verify(q, last(in, "page_token"))
	}
	return q, nil
}

func (s Spaces) budget(ctx context.Context, c apix.Call, page bool) error {
	l := limit("spaces:snapshot", 30, time.Hour)
	if page {
		l = limit("spaces:snapshot_page", 600, time.Minute)
	}
	if s.Limits == nil {
		return unavailable("limiter_unavailable", true)
	}
	count, err := s.Limits.SnapshotLimit(ctx, c, l)
	if err != nil || count.Shadow || count.Current <= count.Max {
		return c.Err()
	}
	seconds := strconv.FormatInt(max(0, count.TTLSeconds), 10)
	return &apix.Error{Status: 429, Reason: apix.ReasonRateLimited, Detail: "Rate limit exceeded. Try again in " + seconds + "s.", Header: map[string]string{"Retry-After": seconds, "X-RateLimit-Limit": strconv.FormatInt(count.Max, 10), "X-RateLimit-Remaining": "0"}}
}

func (s Spaces) snapshot(ctx context.Context, c apix.Call, q SnapshotQuery) (apix.Output, error) {
	if err := s.budget(ctx, c, q.After != nil); err != nil {
		return apix.Output{}, err
	}
	if q.invalid != nil {
		return apix.Output{}, q.invalid
	}
	if err := s.admit(ctx, c, q.SID); err != nil {
		return apix.Output{}, err
	}
	page, err := s.Cell.Snapshot(ctx, c, q)
	if err != nil {
		return apix.Output{}, cellError(err)
	}
	var token *string
	if a := page.Next; a != nil {
		sig, problem := s.signature(q, *a)
		if problem != nil {
			return apix.Output{}, problem
		}
		data, err := json.Marshal([]string{a.Entity, a.ID, sig})
		if err != nil {
			return apix.Output{}, err
		}
		text := base64.StdEncoding.EncodeToString(data)
		token = &text
	}
	rows := make([]any, len(page.Rows))
	for i, row := range page.Rows {
		rows[i], _ = documentValue(row, true)
	}
	if page.Entries == nil {
		page.Entries = []Document{}
	}
	return body(Document{"rows": rows, "entries": page.Entries, "head": page.Head, "epoch": page.Epoch, "next_page_token": token}), nil
}
