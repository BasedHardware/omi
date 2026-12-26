package main

import (
	"context"
	"log/slog"
	"regexp"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/api/developer"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// developerAudit writes Python's two Developer API audit lines as structured records with
// the same event names and no more fields. They name the key by its record id only: no uid,
// key, prefix or hash, no resource_id, and the route pattern for the path, since a URL's ids
// are caller text. The socket peer's host and the sanitized User-Agent are Python's. A nil
// field is Python's None.
type developerAudit struct{ log *slog.Logger }

func (d developerAudit) identity(p apix.Principal) []slog.Attr {
	key := developer.KeyID(p)
	if key == "" {
		key = "unknown_key"
	}
	return []slog.Attr{slog.String("app_id", "developer_api"), slog.String("key_id", key)}
}

// Read is _audit_developer_read (backend/routers/developer.py:224-254), at info.
func (d developerAudit) Read(ctx context.Context, call apix.Call, r developer.ReadRecord) {
	p, a := call.Principal(), call.Attribution()
	attrs := []slog.Attr{
		slog.String("operation", r.Operation), slog.String("path", a.Route), slog.Int("status", r.Status),
	}
	attrs = append(attrs, d.identity(p)...)
	attrs = append(attrs, peer(a.PeerHost), slog.String("user_agent", sanitizeLog(a.UserAgent, a.UserAgent != "")),
		optionalInt("limit", r.Limit), optionalInt("offset", r.Offset), slog.Any("include_transcript", nil),
		slog.Int("returned_count", r.ReturnedCount))
	d.log.LogAttrs(context.WithoutCancel(ctx), slog.LevelInfo, "developer_api_read", attrs...)
}

// LimitRefused audits a budget a handler refused.
func (d developerAudit) LimitRefused(ctx context.Context, call apix.Call, r developer.LimitRecord) {
	d.limitLine(ctx, call.Principal(), r)
}

// limitLine is _log_dev_api_rate_limit_failure (backend/dependencies.py:375-395), at warning.
func (d developerAudit) limitLine(ctx context.Context, p apix.Principal, r developer.LimitRecord) {
	path, ip, agent := slog.String("path", "unknown_path"), slog.Any("remote_ip", nil), slog.Any("user_agent", nil)
	if a := r.Attribution; a != nil {
		path, ip, agent = slog.String("path", a.Route), peer(a.PeerHost), slog.String("user_agent", sanitizeLog(a.UserAgent, a.UserAgent != ""))
	}
	attrs := append([]slog.Attr{slog.String("policy", r.Policy), slog.Int("status", r.Status), path}, d.identity(p)...)
	attrs = append(attrs, ip, agent)
	d.log.LogAttrs(context.WithoutCancel(ctx), slog.LevelWarn, "developer_api_rate_limit_failure", attrs...)
}

// shellLimit audits a refusal by the route's own policy, which the shell spends.
func (d developerAudit) shellLimit(ctx context.Context, p apix.Principal, a apix.Attribution, limit apix.RateLimit, status int) {
	if p.Class == apix.AuthDevAPIKey && developer.AuditedPolicy(limit.Name) {
		d.limitLine(ctx, p, developer.LimitRecord{Policy: limit.Name, Status: status, Attribution: &a})
	}
}

// auditedFence writes the line for the aggregate budget MetadataFence refuses.
type auditedFence struct {
	developer.MetadataFence
	audit developerAudit
}

func (f auditedFence) For(method, path string, policy apix.Policy) (apix.Admit, error) {
	admit, err := f.MetadataFence.For(method, path, policy)
	budget, spends := developer.FenceBudget(path)
	if admit == nil || err != nil || !spends {
		return admit, err
	}
	return func(ctx context.Context, p apix.Principal, in apix.Input) (apix.Principal, *apix.Error) {
		next, refused := admit(ctx, p, in)
		if refused != nil && (refused.Reason == apix.ReasonRateLimited || refused.Reason == apix.ReasonLimiterUnavailable) {
			a := apix.InputAttribution(in, path)
			f.audit.limitLine(ctx, p, developer.LimitRecord{Policy: budget, Status: refused.Status, Attribution: &a})
		}
		return next, refused
	}, nil
}

func peer(host string) slog.Attr {
	if host == "" {
		return slog.Any("remote_ip", nil)
	}
	return slog.String("remote_ip", host)
}

func optionalInt(key string, v *int) slog.Attr {
	if v == nil {
		return slog.Any(key, nil)
	}
	return slog.Int(key, *v)
}

var (
	logTokenRun = regexp.MustCompile(`[A-Za-z0-9+/_\-]{8,}`)
	logEmail    = regexp.MustCompile(`^[A-Za-z0-9._%+\-]+@(?:[A-Za-z0-9\-]+\.)+[A-Za-z]{2,}$`)
)

// sanitizeLog is sanitize (backend/utils/log_sanitizer.py:48-69): a missing value is
// "None"; text past 2,000 characters is cut; email local parts and token-like runs with a
// digit, "+" or "/" are masked.
func sanitizeLog(value string, present bool) string {
	if !present {
		return "None"
	}
	if runes := []rune(value); len(runes) > 2000 {
		value = string(runes[:2000]) + "...[truncated]"
	}
	return logTokenRun.ReplaceAllStringFunc(maskEmails(value), func(token string) string {
		if !strings.ContainsAny(token, "0123456789+/") {
			return token
		}
		if len(token) <= 12 {
			return token[:3] + "***" + token[len(token)-3:]
		}
		return token[:4] + "***" + token[len(token)-4:]
	})
}

// maskEmails is _EMAIL_PATTERN with _mask_email. RE2 has no lookaround, so each candidate
// local part starts after a non-local character and the longest match whose next character
// cannot continue a domain label wins, as Python's backtracking does.
func maskEmails(text string) string {
	local := func(c byte) bool {
		return c >= 'a' && c <= 'z' || c >= 'A' && c <= 'Z' || c >= '0' && c <= '9' || strings.IndexByte("._%+-", c) >= 0
	}
	label := func(c byte) bool {
		return c >= 'a' && c <= 'z' || c >= 'A' && c <= 'Z' || c >= '0' && c <= '9' || c == '-'
	}
	var out strings.Builder
	i := 0
	for i < len(text) {
		at := strings.IndexByte(text[i:], '@')
		if at < 0 {
			break
		}
		at += i
		start := at
		for start > i && local(text[start-1]) {
			start--
		}
		end := -1
		if start < at && (start == 0 || !local(text[start-1])) {
			for e := len(text); e > at+1; e-- {
				if (e == len(text) || !label(text[e])) && logEmail.MatchString(text[start:e]) {
					end = e
					break
				}
			}
		}
		if end < 0 {
			out.WriteString(text[i : at+1])
			i = at + 1
			continue
		}
		name, domain, _ := strings.Cut(text[start:end], "@")
		out.WriteString(text[i:start])
		if len(name) <= 2 {
			out.WriteString("***@" + domain)
		} else {
			out.WriteString(name[:1] + "***" + name[len(name)-1:] + "@" + domain)
		}
		i = end
	}
	out.WriteString(text[i:])
	return out.String()
}
