package synchttp

import (
	"context"
	"crypto/hmac"
	"encoding/json"
	"strconv"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func (p Ports) signed(sig string, values ...any) bool {
	data, err := json.Marshal(values)
	return err == nil && hmac.Equal([]byte(sig), []byte(sign(p.Secret, string(data))))
}

func (p Ports) validHandle(uid string, q Probe) bool {
	expiry, sig, ok := strings.Cut(q.Handle, ".")
	exp, err := strconv.ParseInt(expiry, 10, 64)
	now := p.Clock.Now().Unix()
	return ok && len(q.Handle) <= 80 && q.Device != "" && err == nil && exp > now && exp <= now+120 &&
		p.signed(sig, "wal-conversation-wait-v1", uid, q.Device, q.Conversation, q.Files, exp)
}

func (p Ports) ticketTTL(uid string, q Probe) int {
	if q.Device == "" || len(q.Ticket) > 216 || !matches(`^[0-9]{10}\.[a-f0-9]{64}\.[a-f0-9]{64}\.[0-9]{1,10}\.[a-f0-9]{64}$`, q.Ticket) {
		return 0
	}
	parts := strings.Split(q.Ticket, ".")
	ttl := number(parts[0]) - int(p.Clock.Now().Unix())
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
	return ttl
}

func (p Ports) checkRetry(ctx context.Context, c apix.Call, q Probe) output {
	if q.Recovery == "prepare" {
		return p.prepare(ctx, c, q)
	}
	if q.Ticket != "" {
		ttl := p.ticketTTL(c.Tenant(), q)
		if ttl == 0 {
			return reply(204, nil)
		}
		n, err := p.Aux.Retry(ctx, c, q)
		if err != nil || n <= 0 {
			return reply(204, nil)
		}
		o := pending(min(n, ttl))
		o.Header = headers{"X-Omi-Wal-Coverage": "wait"}
		return o
	}
	if p.validHandle(c.Tenant(), q) {
		n, err := p.Aux.Retry(ctx, c, q)
		if err == nil && n > 0 && p.validHandle(c.Tenant(), q) {
			return pending(n)
		}
	}
	return reply(204, nil)
}

func pending(seconds int) output {
	return reply(503, fields{"code": "record_capture_pending", "retry_after_seconds": seconds})
}

func (p Ports) prepare(ctx context.Context, c apix.Call, q Probe) output {
	o := reply(204, nil)
	if len(q.Files) != 1 || q.Device == "" {
		return o
	}
	stamp, ok := timestamp(q.Files[0].Name)
	if !ok || stamp < 1704067200 {
		return o
	}
	target, first, err := p.Aux.Recovery(ctx, c, q)
	now := p.Clock.Now().Unix()
	if err != nil || target == "" || target == "-" || first <= 0 || first > now || now < min(first+86400, int64(stamp)+28*86400) {
		return o
	}
	expiry := strconv.FormatInt(now+120, 10)
	data, err := json.Marshal([]string{"wal-coverage-recovery-v1", c.Tenant(), q.Device, target, p.identity(c.Tenant(), q.Files), expiry})
	if err == nil {
		o.Header = headers{"X-Omi-Wal-Coverage-Recovery": expiry + "." + sign(p.Secret, string(data))}
	}
	return o
}
