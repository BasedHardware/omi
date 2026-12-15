// Package voicefacts reads which recurring voice ids an owner may see on a transcript
// (SCA-9191). It ports database/recurring_voices.py:suggestable_ids on its read_budget path
// on origin/main: the owner document, at most 25 sealed profiles, each opened as open_profile
// does, kept by policy.active and kept only while pools.vector stays far from the owner's own
// voice. The answer reaches the wire as recurring_voice_id, so it follows Python exactly,
// including where Python's numpy arithmetic sits on the 0.5 owner-distance boundary.
//
// Nothing here logs, and no error carries an embedding, key material or a profile field.
package voicefacts

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"fmt"
	"maps"
	"slices"
	"sync"
	"time"
	"unicode/utf16"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// Python's constants: database/recurring_voices.py, utils/speakers/auto_enroll.py and
// utils/speakers/recurring_voices.py.
const (
	indexField    = "speaker_recurring_voices" // the owner's index field and the subcollection
	maxProfiles   = 25
	maxBlob       = 128 * 1024
	model         = "wespeaker-voxceleb-resnet34-LM:v2"
	dim           = 256
	maxEntries    = 5
	maxAge        = 90 * 86400
	halfLife      = 30 * 86400
	ownerDistance = 0.50
	minRPC        = 50 * time.Millisecond // LIST_READ_MIN_RPC_SECONDS
)

// ErrBudgetExhausted is Python's ListReadBudgetExhausted: the request's document or time
// budget ran out during these reads. filter_segments re-raises it, so the row is cut and the
// page is truncated; every other error is one Python's filter_segments answers with set().
var ErrBudgetExhausted = errors.New("voicefacts: list read budget exhausted")

var (
	errIndex     = errors.New("voicefacts: invalid recurring profile index")
	errTimestamp = errors.New("voicefacts: profile timestamp out of range")
)

// getter is TenantReadTx.Get: a path below users/{owner}, empty for the owner document.
type getter func(path []string, dst any) (bool, error)

// New returns the value for readmodel.OwnerFacts.SuggestableVoices. It reads nothing until
// called, then reads once and returns the same answer to every later call. Python repeats the
// reads for every row that carries a recurring_voice_id, so the reads billed here are at or
// below Python's. A nil b reads without a budget, as Python does when read_budget is None.
func New(tx docstore.TenantReadTx, owner string, c crypt.Codec, clk clock.Clock, b *readmodel.Budget) func() (map[string]bool, error) {
	return memo(func() (map[string]bool, error) { return suggestable(tx.Get, owner, c, clk, b) })
}

func memo(f func() (map[string]bool, error)) func() (map[string]bool, error) {
	var (
		once    sync.Once
		allowed map[string]bool
		err     error
	)
	return func() (map[string]bool, error) {
		once.Do(func() { allowed, err = f() })
		return allowed, err
	}
}

// suggestable is active_ids(None, user, read_budget=b).
func suggestable(get getter, uid string, c crypt.Codec, clk clock.Clock, b *readmodel.Budget) (map[string]bool, error) {
	r := reader{get: get, clk: clk, b: b}
	owner, err := r.doc(nil)
	if err != nil {
		return nil, err
	}
	allowed := map[string]bool{}
	if !retained(owner) {
		return allowed, nil
	}
	index, err := profileIndex(owner)
	if err != nil {
		return nil, err
	}
	// read_profiles. Python walks the index in map order; sorting changes no answer, only
	// which read an exhausted budget stops at.
	opened := map[string]profile{}
	for _, vid := range slices.Sorted(maps.Keys(index)) {
		var row map[string]any
		if row, err = r.doc([]string{indexField, vid}); err != nil {
			return nil, err
		}
		blob, isBlob := row["sealed"].(string)
		token, isToken := index[vid].(string)
		if !isBlob || !isToken || !poolToken(blob, token) {
			continue
		}
		if p, ok := openProfile(c, uid, vid, blob); ok {
			opened[vid] = p
		}
	}
	now := float64(clk.Now().UnixMicro()) / 1e6 // datetime.now(timezone.utc).timestamp()
	reference := unit(owner["speaker_embedding"])
	for vid, p := range opened {
		var entries []entry
		if entries, err = active(p.entries, now); err != nil {
			return nil, err
		}
		// policy.active demotes a profile backed by fewer than two conversations to candidate
		// unless it is rejected; active_ids keeps only recurring and bound. A candidate past
		// CANDIDATE_AGE answers None there, which this skip already covers.
		if (p.state != "recurring" && p.state != "bound") || len(entries) < 2 {
			continue
		}
		if ownerSafe(vector(entries, now), reference) {
			allowed[vid] = true
		}
	}
	return allowed, nil
}

// reader is budgeted_document_get on a non-strict ListReadBudget. Python bounds each get by
// the budget's remaining time; here the read transaction's context carries that bound (the
// integration opens ReadTenant with a context that ends at Budget.ReadDeadline), and a read
// that hits it is budget exhaustion, as Python maps DeadlineExceeded.
type reader struct {
	get getter
	clk clock.Clock
	b   *readmodel.Budget
}

func (r reader) doc(path []string) (map[string]any, error) {
	if r.b != nil && r.b.ReadDeadline.Sub(r.clk.Now()) <= minRPC { // rpc_timeout
		return nil, ErrBudgetExhausted
	}
	var fields map[string]any
	found, err := r.get(path, &fields)
	if err != nil {
		if r.b != nil && errors.Is(err, context.DeadlineExceeded) {
			return nil, ErrBudgetExhausted
		}
		return nil, fmt.Errorf("voicefacts: read: %w", err)
	}
	if found && r.b != nil { // charge(1), then check()
		r.b.Charged++
		if r.b.Charged > r.b.MaxDocuments || !r.clk.Now().Before(r.b.ReadDeadline) {
			return nil, ErrBudgetExhausted
		}
	}
	return fields, nil
}

// retained is auto_enroll.retained: a non-empty owner whose two consents are absent or True.
func retained(owner map[string]any) bool {
	consent := func(field string) bool {
		v, ok := owner[field]
		return !ok || v == true
	}
	return len(owner) > 0 && consent("private_cloud_sync_enabled") && consent("save_other_voice_profiles")
}

// profileIndex is _index: `owner.get(INDEX) or {}`, a map of at most 25 entries.
func profileIndex(owner map[string]any) (map[string]any, error) {
	raw := owner[indexField]
	if !truthy(raw) {
		return map[string]any{}, nil
	}
	index, ok := raw.(map[string]any)
	if !ok || len(index) > maxProfiles {
		return nil, errIndex
	}
	return index, nil
}

// poolToken is `pools.pool_token(blob) == token` for a string blob. A blob that is not
// ASCII never opens (Python's base64 refuses it), so byte and code-point lengths agree
// wherever the answer depends on them.
func poolToken(blob, token string) bool {
	if blob == "" || len(blob) > maxBlob {
		return false
	}
	sum := sha256.Sum256([]byte(blob))
	return hex.EncodeToString(sum[:]) == token
}

// aad is _aad: json.dumps(['speaker-recurring-voice', 1, uid, voice_id],
// separators=(',', ':')).encode(), with json.dumps's default ensure_ascii escaping.
func aad(uid, vid string) []byte {
	b := []byte(`["speaker-recurring-voice",1,`)
	b = appendASCIIString(b, uid)
	b = append(b, ',')
	b = appendASCIIString(b, vid)
	return append(b, ']')
}

func appendASCIIString(b []byte, s string) []byte {
	b = append(b, '"')
	for _, r := range s {
		switch {
		case r == '"':
			b = append(b, `\"`...)
		case r == '\\':
			b = append(b, `\\`...)
		case r == '\n':
			b = append(b, `\n`...)
		case r == '\r':
			b = append(b, `\r`...)
		case r == '\t':
			b = append(b, `\t`...)
		case r == '\b':
			b = append(b, `\b`...)
		case r == '\f':
			b = append(b, `\f`...)
		case r >= ' ' && r <= '~':
			b = append(b, byte(r))
		case r > 0xFFFF:
			hi, lo := utf16.EncodeRune(r)
			b = fmt.Appendf(b, `\u%04x\u%04x`, hi, lo)
		default:
			b = fmt.Appendf(b, `\u%04x`, r)
		}
	}
	return append(b, '"')
}

// profile is an opened profile: its state and its validated entries.
type profile struct {
	state   string
	entries []entry
}

// entry is one contribution. unit is the normalized vector (never nil once opened).
type entry struct {
	unit []float64
	at   float64
	big  bool // at is an integer beyond float range: Python raises when it subtracts it
}

// openProfile is open_profile: any failure is None, and None carries no detail.
func openProfile(c crypt.Codec, uid, vid, blob string) (profile, bool) {
	plain, err := c.OpenAAD(uid, blob, aad(uid, vid))
	if err != nil {
		return profile{}, false
	}
	value, ok := loadJSON(plain)
	if !ok {
		return profile{}, false
	}
	m, ok := value.(map[string]any)
	if !ok || !isOne(m["v"]) || m["model"] != model {
		return profile{}, false
	}
	state, ok := m["state"].(string)
	if !ok {
		return profile{}, false
	}
	switch state {
	case "candidate", "recurring", "bound", "rejected":
	default:
		return profile{}, false
	}
	raw, ok := m["entries"].([]any)
	if !ok || len(raw) < 1 || len(raw) > maxEntries {
		return profile{}, false
	}
	p := profile{state: state}
	seen := map[string]bool{}
	for _, item := range raw {
		e, ok := item.(map[string]any)
		if !ok {
			return profile{}, false
		}
		u := unit(e["vector"])
		conv, isString := e["conversation_id"].(string)
		at, big, isNumber := number(e["at"])
		if u == nil || !isString || !isNumber {
			return profile{}, false
		}
		seen[conv] = true
		p.entries = append(p.entries, entry{unit: u, at: at, big: big})
	}
	if len(seen) != len(p.entries) {
		return profile{}, false
	}
	return p, true
}

// active is pools.active on opened entries: 0 <= now - at <= MAX_AGE_SECONDS.
func active(entries []entry, now float64) ([]entry, error) {
	var kept []entry
	for _, e := range entries {
		if e.big {
			return nil, errTimestamp
		}
		if age := now - e.at; age >= 0 && age <= maxAge {
			kept = append(kept, e)
		}
	}
	return kept, nil
}
