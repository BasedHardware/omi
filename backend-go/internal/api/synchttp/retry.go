package synchttp

import (
	"bytes"
	"context"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"fmt"
	"strconv"
	"strings"
	"time"
	"unicode/utf16"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// ProofJSON reproduces Python compact JSON with ensure_ascii=True and no HTML escaping.
func ProofJSON(values any) (string, error) {
	var buf bytes.Buffer
	enc := json.NewEncoder(&buf)
	enc.SetEscapeHTML(false)
	if err := enc.Encode(values); err != nil {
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

// RecoveryKey binds the first observation to this device and exact WAL.
func (q Probe) RecoveryKey(target string) (string, error) {
	data, err := ProofJSON([]string{q.Device, target, q.ContentID})
	if err != nil {
		return "", err
	}
	return fmt.Sprintf("sync:record_recovery_wait:v1:%x", sha256.Sum256([]byte(data))), nil
}

func (p Ports) signed(sig string, values ...any) bool {
	data, err := ProofJSON(values)
	return err == nil && hmac.Equal([]byte(sig), []byte(sign(p.Secret, data)))
}

func (p Ports) validHandle(uid string, q Probe) bool {
	expiry, sig, ok := strings.Cut(q.Handle, ".")
	exp, err := strconv.ParseInt(expiry, 10, 64)
	now := p.Clock.Now().Unix()
	return ok && len(q.Handle) <= 80 && q.Device != "" && err == nil && exp > now && exp <= now+120 &&
		p.signed(sig, "wal-conversation-wait-v1", uid, q.Device, q.Conversation, q.Files, exp)
}

func (p Ports) ticketExpiry(uid string, q Probe) int64 {
	if q.Device == "" || len(q.Ticket) > 216 || !matches(`^[0-9]{10}\.[a-f0-9]{64}\.[a-f0-9]{64}\.[0-9]{1,10}\.[a-f0-9]{64}$`, q.Ticket) {
		return 0
	}
	parts := strings.Split(q.Ticket, ".")
	expiry := int64(number(parts[0]))
	ttl := expiry - p.Clock.Now().Unix()
	if ttl <= 0 || ttl > 5400 {
		return 0
	}
	for i, f := range q.Files {
		if strings.ContainsAny(f.Name, "\n/") || i > 0 && f.Name == q.Files[i-1].Name {
			return 0
		}
	}
	version := "wal-coverage-wait-v1"
	if p.PacketDiff {
		version = "wal-coverage-wait-packet-v1"
	}
	if !p.signed(parts[4], version, uid, q.Device, q.Conversation, p.identity(uid, q.Files), strings.Join(parts[:4], ".")) {
		return 0
	}
	return expiry
}

type retrySource interface {
	Retry(context.Context, apix.Call, Probe) (int, error)
	Recovery(context.Context, apix.Call, Probe) (string, int64, error)
}

func (p Ports) checkRetry(ctx context.Context, c apix.Call, q Probe) output {
	out, err := p.retryProbe(ctx, c, q, p.Aux)
	if err != nil {
		return workerError(ErrUnavailable)
	}
	return out
}

// A failed memo read means upload. A deletion fence goes back to apix.
func probeMiss(err error) (output, error) {
	if errors.Is(err, ErrDeleting) {
		return output{}, err
	}
	return reply(204, nil), nil
}

func (p Ports) retryProbe(ctx context.Context, c apix.Call, q Probe, source retrySource) (output, error) {
	for _, f := range q.Files {
		if f.Name == "." || strings.Contains(f.Name, "/") {
			return reply(204, nil), nil
		}
	}
	if q.Recovery == "prepare" {
		return p.prepare(ctx, c, q, source)
	}
	if q.Ticket != "" {
		expiry := p.ticketExpiry(c.Tenant(), q)
		if expiry == 0 {
			return reply(204, nil), nil
		}
		n, err := source.Retry(ctx, c, q)
		if err != nil || n <= 0 {
			return probeMiss(err)
		}
		// Never defer past the signed deadline, including time spent in Redis.
		ttl := int(time.Unix(expiry, 0).Sub(p.Clock.Now()) / time.Second)
		if ttl <= 0 {
			return reply(204, nil), nil
		}
		o := pending(min(n, ttl))
		o.Header = headers{"X-Omi-Wal-Coverage": "wait", "Retry-After": strconv.Itoa(min(n, ttl))}
		return o, nil
	}
	if p.validHandle(c.Tenant(), q) {
		n, err := source.Retry(ctx, c, q)
		if err != nil || n <= 0 || !p.validHandle(c.Tenant(), q) {
			return probeMiss(err)
		}
		o := reply(503, fields{"code": "record_capture_pending", "detail": "Retain local audio until the registered record is complete", "retry_after_seconds": n})
		o.Header = headers{"Retry-After": p.Clock.Now().UTC().Add(time.Duration(n) * time.Second).Format("Mon, 02 Jan 2006 15:04:05 GMT")}
		return o, nil
	}
	return reply(204, nil), nil
}

func pending(seconds int) output {
	return reply(503, fields{"code": "record_capture_pending", "retry_after_seconds": seconds})
}

func (p Ports) prepare(ctx context.Context, c apix.Call, q Probe, source retrySource) (output, error) {
	o := reply(204, nil)
	if len(q.Files) != 1 || q.Device == "" {
		return o, nil
	}
	stamp, ok := timestamp(q.Files[0].Name)
	if !ok || stamp < 1704067200 {
		return o, nil
	}
	q.ContentID = p.identity(c.Tenant(), q.Files)
	target, first, err := source.Recovery(ctx, c, q)
	if err != nil {
		return probeMiss(err)
	}
	current := p.Clock.Now()
	now := current.Unix()
	if target == "" || target == "-" || first <= 0 || first > now || float64(current.UnixMicro())/1e6 < min(float64(first+86400), stamp+28*86400) {
		return o, nil
	}
	expiry := strconv.FormatInt(now+120, 10)
	data, err := ProofJSON([]string{"wal-coverage-recovery-v1", c.Tenant(), q.Device, target, q.ContentID, expiry})
	if err == nil {
		o.Header = headers{"X-Omi-Wal-Coverage-Recovery": expiry + "." + sign(p.Secret, data)}
	}
	return o, nil
}

// WALBinding hashes the compact, ASCII JSON tuple stored by record_wal_handoff.identity.
func WALBinding(fields []any) (string, error) {
	data, err := ProofJSON(fields)
	if err != nil {
		return "", err
	}
	return digest([]byte(data)), nil
}
