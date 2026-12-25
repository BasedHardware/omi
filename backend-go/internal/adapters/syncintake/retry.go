package syncintake

import (
	"context"
	"crypto/sha256"
	"encoding/base64"
	"encoding/binary"
	"encoding/json"
	"errors"
	"strconv"
	"strings"
	"time"

	api "github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

// WaitPolicy mirrors the switches of the backend-sync service being replaced.
type WaitPolicy struct {
	redis                          *redisx.Client
	precheck, recovery             float64
	packet                         int
	seconds                        int
	conversation, coverage, settle bool
	ttl                            time.Duration
}

// NewWaitPolicy snapshots the Python rollout settings at startup.
func NewWaitPolicy(redis *redisx.Client, lookup func(string) (string, bool)) WaitPolicy {
	value := func(key string) string {
		v, _ := lookup(key)
		return strings.ToLower(strings.TrimSpace(v))
	}
	percent := func(key string) float64 {
		v, err := strconv.ParseFloat(value(key), 64)
		if err != nil {
			return 0
		}
		return v
	}
	w := WaitPolicy{redis: redis, recovery: percent("SYNC_RECORD_COVERAGE_RECOVERY_PERCENT"), seconds: 1800}
	switch value("SYNC_RECORD_COVERAGE_WAIT_MEMO") {
	case "false", "0", "off":
	default:
		w.coverage = true
		w.precheck = percent("SYNC_RECORD_COVERAGE_PRECHECK_PERCENT")
	}
	if n, err := strconv.Atoi(value("SYNC_RECORD_COVERAGE_WAIT_RETRY_AFTER_SECONDS")); err == nil {
		w.seconds = min(1800, max(30, n))
	}
	w.ttl = 6 * time.Hour
	if n, err := strconv.Atoi(value("SYNC_RECORD_COVERAGE_WAIT_TTL_SECONDS")); err == nil {
		w.ttl = time.Duration(max(30, min(n, 21600))) * time.Second
	}
	switch value("RECORD_WAL_HANDOFF_SETTLE_ENABLED") {
	case "false", "0", "off", "no":
	default:
		w.settle = true
	}
	switch value("RECORD_WAL_HANDOFF_ENABLED") {
	case "false", "0", "off", "no":
		w.conversation = true
	}
	if value("RECORD_WAL_PACKET_DIFF_MODE") == "enforce" {
		raw, ok := lookup("RECORD_WAL_PACKET_DIFF_PERCENT")
		if !ok {
			raw = "10"
		}
		if n, err := strconv.Atoi(strings.TrimSpace(raw)); err == nil && n > 0 && n <= 100 {
			w.packet = n
		}
	}
	return w
}

func inWaitCohort(uid, salt string, percent float64) bool {
	h := sha256.Sum256([]byte(salt + ":" + uid))
	return percent > 0 && percent <= 100 && float64(binary.BigEndian.Uint32(h[:4]))/4294967296*100 < percent
}

// PacketEnforced selects the ticket signature of this owner's packet cohort.
func (s *Store) PacketEnforced(uid string) bool {
	h := sha256.Sum256([]byte("record-wal-packet-diff:" + uid))
	return int(binary.BigEndian.Uint64(h[:8])%100) < s.Waits.packet
}

func (w WaitPolicy) get(ctx context.Context, key string) string {
	if w.redis == nil {
		return ""
	}
	ctx, cancel := context.WithTimeout(ctx, 500*time.Millisecond)
	defer cancel()
	v, ok, err := w.redis.Get(ctx, key)
	if err != nil || !ok {
		return ""
	}
	return v
}

// Retry reads only after the API has verified a device-bound proof. A cache
// error or unknown handoff state always sends the client to durable admission.
func (s *Store) Retry(ctx context.Context, c apix.Call, q api.Probe) (int, error) {
	uid := c.Tenant()
	if q.Ticket != "" {
		fields := strings.Split(q.Ticket, ".")
		if len(fields) == 5 && inWaitCohort(uid, "sync-record-coverage-precheck", s.Waits.precheck) &&
			s.Waits.get(ctx, "sync:record_coverage_wait:v2:"+fields[2]) == "1" {
			return s.Waits.seconds, nil
		}
		return 0, nil
	}
	a, err := s.RecordMemo(ctx, c, q.Conversation)
	if a.Wait != "" {
		return 30, nil
	}
	return 0, err
}

func conversationKey(uid, cid string) string {
	return "cache:" + base64.StdEncoding.EncodeToString([]byte("sync:record_wait:v1:"+uid+":"+cid))
}

// RecordMemo never repeats a conversation hint across an accepted handoff.
func (s *Store) RecordMemo(ctx context.Context, c apix.Call, cid string) (api.RecordAnswer, error) {
	var answer api.RecordAnswer
	if !s.Waits.conversation || cid == "" {
		return answer, nil
	}
	raw := s.Waits.get(ctx, conversationKey(c.Tenant(), cid))
	var memo struct {
		Reason string `json:"reason"`
	}
	valid := json.Unmarshal([]byte(raw), &memo) == nil
	// Older writers cached missing jobs across files. A job may already exist.
	if !valid || memo.Reason != "reservation_pending" {
		return answer, nil
	}
	uid := c.Tenant()
	err := s.Docs.FencedRead(ctx, c, uid, func(tx *docstore.Tx) error {
		answer = api.RecordAnswer{}
		doc, err := read(tx, "users", uid, "conversations", cid)
		if err == nil && !denied(doc, "record_wal_handoff_present") {
			answer = api.RecordAnswer{Wait: memo.Reason, Path: "conversation", Memo: "hit"}
		}
		return err
	})
	if errors.Is(err, docstore.ErrOwnerDeleting) {
		return api.RecordAnswer{}, probeError(err)
	}
	if err != nil {
		answer = api.RecordAnswer{}
	}
	return answer, nil
}

// Recovery resolves the recording session only when there is no explicit
// target. Reading the first observation must never advance the recovery clock.
func (s *Store) Recovery(ctx context.Context, c apix.Call, q api.Probe) (string, int64, error) {
	uid := c.Tenant()
	if !inWaitCohort(uid, "sync-record-coverage-recovery", s.Waits.recovery) {
		return "", 0, nil
	}
	target := q.Conversation
	if target == "-" {
		session := strings.TrimSpace(q.Session)
		if session == "" {
			return "", 0, nil
		}
		err := s.Docs.FencedRead(ctx, c, uid, func(tx *docstore.Tx) error {
			doc, err := read(tx, "users", uid, "recording_sessions", session)
			target = field[string](doc, "conversation_id")
			return err
		})
		if err != nil || target == "" || target == "-" {
			return "", 0, probeError(err)
		}
	}
	key, err := q.RecoveryKey(target)
	if err != nil {
		return "", 0, err
	}
	raw := s.Waits.get(ctx, key)
	first, err := strconv.ParseInt(raw, 10, 64)
	return target, first, err
}

// Preserve both the API signal and the store error so apix re-reads the
// marker and applies its normal account-deletion response.
func probeError(err error) error {
	if errors.Is(err, docstore.ErrOwnerDeleting) {
		return errors.Join(api.ErrDeleting, err)
	}
	return err
}
