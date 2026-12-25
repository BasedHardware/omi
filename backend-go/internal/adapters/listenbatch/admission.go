package listenbatch

import (
	"context"
	"crypto/sha256"
	"encoding/binary"
	"encoding/hex"
	"encoding/json"
	"net/url"
	"regexp"
	"time"

	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
	"github.com/BasedHardware/omi/backend-go/internal/stream/listen"
	"github.com/BasedHardware/omi/backend-go/internal/stream/listen/rules"
)

// Service shares only process-lifetime clients. Each Prepare creates one socket owner.
type Service struct {
	Fresh            *FreshPolicy
	Docs             *docstore.Store
	Redis            *redisx.Client
	Objects          *gcs.ObjectsService
	Codec            crypt.Codec
	Bucket, Regional string
	RegionalPercent  float64
	Pusher           url.URL
	Secret           string
	Grace            time.Duration
	Clock            clock.Clock
	Missed           func()
	CheckCommitted   func(context.Context, string, string) (bool, error)
}

// Request contains the verified subject and the supported mobile handshake.
type Request struct {
	UID, Origin, Platform, DeviceHash, Source, AppVersion string
	Timeout                                               time.Duration
	Shared                                                bool
}

type proof struct {
	fresh             *initial
	previous          string
	encrypted         bool
	version, sequence int64
}

var ownerID = regexp.MustCompile("^[a-zA-Z0-9_-]{1,128}$")
var uuid = regexp.MustCompile("^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$")

func cohort(uid, salt string, percent float64) bool {
	sum := sha256.Sum256([]byte(salt + ":" + uid))
	return float64(binary.BigEndian.Uint64(sum[:8]))/(1<<64)*100 < percent
}

// ValidHandshake checks only wire fields. It grants no authority to read
// or create a recording and is also used for the passive relay census.
func (req Request) ValidHandshake() bool {
	hash, err := hex.DecodeString(req.DeviceHash)
	return err == nil && len(hash) == 4 && uuid.MatchString(req.Origin) && req.Shared && ownerID.MatchString(req.UID) &&
		(req.Platform == "ios" || req.Platform == "android") && (req.Source == "omi" || req.Source == "phone")
}

// Prepare has no writes, allocations in remote services or network sessions to undo.
// The write transaction revalidates either the missing root or the prior appointment.
func (svc *Service) Prepare(ctx context.Context, req Request) (listen.Batch, bool) {
	if svc.CheckCommitted == nil || !req.ValidHandshake() {
		return listen.Batch{}, false
	}
	b := Binding{Owner: req.UID, Origin: req.Origin, Device: req.Platform + "_" + req.DeviceHash, Timeout: req.Timeout, Grace: svc.Grace,
		Policy: rules.BatchPolicy{Platform: req.Platform, Source: req.Source, Language: "en", Primary: "en", Expected: []string{"en"}, PrivateSync: true, Outbox: true, Pusher: true, Reconnect: true, QuietCheck: true}}
	if !b.Policy.Eligible() {
		return listen.Batch{}, false
	}
	err := svc.Docs.FencedRead(ctx, owner(req.UID), req.UID, func(tx *docstore.Tx) error {
		ref, readErr := docstore.Doc("users", req.UID, "recording_sessions", req.Origin)
		if readErr != nil {
			return readErr
		}
		var root row
		exists, readErr := tx.Get(ref, &root)
		if readErr != nil {
			return readErr
		}
		if !exists {
			return svc.prepareFresh(ctx, tx, &b, req.AppVersion)
		}
		return svc.prepareReconnect(tx, &b, root)
	})
	if err != nil {
		return listen.Batch{}, false
	}
	producer, err := New(b, svc.Docs, svc.Redis, svc.Clock, svc.Missed)
	if err != nil {
		return listen.Batch{}, false
	}
	opening, err := json.Marshal(row{"type": "conversation_session", "conversation_id": b.Conversation, "status": "in_progress",
		"recording_session_id": b.Recording, "lifecycle_version": b.proof.version, "lifecycle_sequence": b.proof.sequence, "lifecycle_phase": "in_progress"})
	if err != nil {
		return listen.Batch{}, false
	}
	sink := &archive{svc: svc, p: producer, root: randomID(), shared: req.Shared}
	return listen.Batch{Producer: producer, Sink: sink, Opening: opening}, true
}

func (svc *Service) prepareReconnect(tx *docstore.Tx, b *Binding, root row) error {
	chosen := get[row](root, "live_continuation")
	if chosen == nil && root["live_continuation"] == nil {
		chosen = root
	}
	b.Conversation, b.Recording = get[string](chosen, "conversation_id"), get[string](chosen, "recording_session_id")
	if !uuid.MatchString(b.Conversation) || !uuid.MatchString(b.Recording) || !matches(root, *b) {
		return listen.ErrBatchFenced
	}
	b.Generation, b.proof = -1, nil // discovery only, New requires a concrete generation
	var s snapshot
	if readErr := s.read(tx, *b, svc.Clock.Now()); readErr != nil {
		return readErr
	}
	b.Generation = s.generation
	b.proof = &proof{previous: get[string](s.producer, "token"), encrypted: s.user["data_protection_level"] != "standard",
		version: get[int64](s.session, "lifecycle_version"), sequence: get[int64](s.session, "lifecycle_sequence")}
	if !s.policyMatches(*b, svc.Clock.Now()) || !s.claimable(*b, svc.Clock.Now()) {
		return listen.ErrBatchFenced
	}
	return nil
}

func matches(root row, b Binding) bool {
	if root["uid"] != b.Owner || root["recording_session_id"] != b.Origin {
		return false
	}
	current := root
	if root["live_continuation"] != nil {
		current = get[row](root, "live_continuation")
	}
	return current["conversation_id"] == b.Conversation && current["recording_session_id"] == b.Recording
}

func (s *snapshot) revalidate(tx *docstore.Tx, b Binding, now time.Time) error {
	root := s.session
	if b.Origin != b.Recording {
		_, original, err := load(tx, true, "users", b.Owner, "recording_sessions", b.Origin)
		if err != nil {
			return err
		}
		root = original
	}
	if !matches(root, b) || !s.policyMatches(b, now) {
		return listen.ErrBatchFenced
	}
	return nil
}

// Never expand a learned multilingual profile, change protection mode, or
// adjust the quiet policy negotiated by the existing recording.
func (s *snapshot) policyMatches(b Binding, now time.Time) bool {
	proof := b.proof
	if first := proof.fresh; first != nil && (!freshProfile(s.user, b.Policy.Platform, first.appVersion, now) || (s.capture["recording"] == true) != first.recording) {
		return false
	}
	seconds := b.Timeout.Seconds()
	return proof.version == 1 && proof.sequence >= 0 && s.session["lifecycle_sequence"] == proof.sequence &&
		s.session["lifecycle_version"] == proof.version && (s.user["data_protection_level"] != "standard") == proof.encrypted &&
		(s.capture["data_protection_level"] != "standard") == proof.encrypted &&
		s.wake["quiet_timeout_seconds"] == seconds && s.capture["listen_quiet_timeout_seconds"] == seconds &&
		englishOnly(s.user["live_stt_language_sessions_v2"])
}

func englishOnly(value any) bool {
	if value == nil {
		return true
	}
	sessions, ok := value.([]any)
	if !ok {
		return false
	}
	for _, v := range sessions {
		counts, valid := v.(row)
		if !valid {
			return false
		}
		for code := range counts {
			if code != "en" {
				return false
			}
		}
	}
	return true
}
