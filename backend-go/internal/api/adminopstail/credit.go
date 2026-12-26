package adminopstail

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"fmt"
	"maps"
	"slices"
	"strings"
	"time"
	"unicode/utf16"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func (q *request) digest(body []byte) string {
	switch q.name {
	case "retention":
		args := Object{"uid": q.UID, "conversation": nil, "month": nil}
		if q.monthPresent {
			args["month"] = q.month
		}
		if q.conversationPresent {
			args["conversation"] = q.Conversation
		}
		return Digest(args)
	case "credits":
		return Digest(Object{"uid": q.UID, "namespace": q.credit.Namespace})
	case "listHolds":
		return Digest(Object{"all": q.all})
	case "uploads", "dossier":
		return Digest(Object{"uid": q.UID})
	case "resolveAccount":
		return Digest(Object{"email": q.email})
	case "trace":
		return Digest(Object{"uid": q.UID, "window_from": actionStamp(q.from), "window_to": actionStamp(q.to)})
	case "grant":
		return q.grantDigest()
	case "revoke":
		return Digest(Object{"uid": q.UID, "grant": q.credit.GrantID})
	}
	return Digest([]string{q.Command, q.UID, q.email, q.Conversation, q.month, q.from.String(), q.to.String(), q.credit.Namespace, fmt.Sprint(q.all), string(body)})
}

// Digest matches support_actions.digest for JSON arguments and stored credit maps.
func Digest(v any) string {
	var buf bytes.Buffer
	enc := json.NewEncoder(&buf)
	enc.SetEscapeHTML(false)
	if enc.Encode(v) != nil {
		return ""
	}
	var ascii strings.Builder
	for _, ch := range strings.TrimSuffix(buf.String(), "\n") {
		if ch < 127 {
			ascii.WriteRune(ch)
			continue
		}
		for _, code := range utf16.Encode([]rune{ch}) {
			if _, err := fmt.Fprintf(&ascii, "\\u%04x", code); err != nil {
				return ""
			}
		}
	}
	return fmt.Sprintf("%x", sha256.Sum256([]byte(ascii.String())))
}

// ErrCreditChanged tells the operator to review the new state before repeating a revoke.
var ErrCreditChanged = errors.New("the credit changed since it was read; rerun")

func (p Ports) revoke(ctx context.Context, c apix.Call, q request, record *Outcome) (Object, error) {
	now := p.Clock.Now()
	conflict := func(msg string) (Object, error) { record.ErrorType = "CreditCommandError"; return nil, fault(409, msg) }
	raw, found, err := p.Balance.Credit(ctx, c, q.UID)
	if err != nil {
		return nil, err
	}
	if !found {
		return conflict("account not found")
	}
	grants := object(raw)
	key := q.credit.GrantID
	entry, ok := grants[key]
	if !ok {
		return conflict("no such grant on this account")
	}
	before := Digest(grants)
	if before == "" {
		return nil, errors.New("credit unreadable")
	}
	record.Before = &before
	record.Summary["revoked_seconds"] = object(entry)["seconds"]
	if !q.Apply {
		return Object{"uid": q.UID, "dry_run": true, "would_revoke": Object{key: entry}}, nil
	}
	err = p.Balance.Revoke(ctx, c, q.UID, key, before)
	if errors.Is(err, ErrCreditChanged) {
		return conflict(ErrCreditChanged.Error())
	}
	if err != nil {
		return nil, err
	}
	raw, _, err = p.Balance.Credit(ctx, c, q.UID)
	if err != nil {
		return nil, err
	}
	if _, exists := object(raw)[key]; exists {
		return conflict("the revoke did not read back")
	}
	after := Digest(raw)
	record.After = &after
	record.Summary["revoked"] = true
	return Object{"uid": q.UID, "revoked": key, "grants": creditView(raw, now)}, nil
}

func creditView(raw any, now time.Time) []Object {
	grants := object(raw)
	keys := slices.Sorted(maps.Keys(grants))
	if keys == nil {
		keys = []string{}
	}
	malformed := func(msg string) []Object {
		return []Object{{"malformed": msg, "stored_keys": keys, "repair": "revoke the bad key"}}
	}
	if raw != nil && grants == nil {
		return malformed("credit is not a map")
	}
	rows := []Object{}
	for _, id := range keys {
		row, reason := creditRow(id, object(grants[id]), now)
		if reason != "" {
			return malformed(reason)
		}
		rows = append(rows, row)
	}
	slices.SortStableFunc(rows, func(a, b Object) int {
		x := grantNumber(a, "granted_at")
		y := grantNumber(b, "granted_at")
		if x < y {
			return -1
		}
		if x > y {
			return 1
		}
		return 0
	})
	return rows
}

func creditRow(id string, entry Object, now time.Time) (Object, string) {
	if id == "" || entry == nil {
		return nil, "credit entry is malformed"
	}
	row := Object{"action_id": id}
	for _, name := range []string{"seconds", "granted_at", "expires_at", "baseline_seconds", "allowance_seconds"} {
		minimum := int64(1)
		if name == "baseline_seconds" || name == "allowance_seconds" {
			minimum = 0
		}
		raw, exists := entry[name]
		if !exists && minimum == 0 {
			raw = int64(0)
		}
		n, ok := raw.(int64)
		if !ok || n < minimum {
			return nil, fmt.Sprintf("%s must be an integer >= %d", name, minimum)
		}
		row[name] = n
	}
	start := grantNumber(row, "granted_at")
	end := grantNumber(row, "expires_at")
	if end <= start || end-start > 90*86400 {
		return nil, "credit window is invalid"
	}
	row["expired"] = end <= now.Unix()
	row["expires"] = time.Unix(end, 0).UTC().Format("2006-01-02T15:04:05+00:00")
	return row, ""
}

func grantNumber(row Object, name string) int64 {
	if value, ok := row[name].(int64); ok {
		return value
	}
	return 0
}
