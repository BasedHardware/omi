// Package pushdprojection leaves the playback projection debt that Python's rebuild job
// repairs: one content-free marker per committed conversation, as
// backend/database/record_projection_rebuild.py mark_many writes it.
package pushdprojection

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"fmt"
	"strings"
	"unicode/utf16"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

const (
	collection = "record_projection_rebuild_jobs"
	kind       = "record_projection_rebuild_due"
	maxMarkers = 256 // MAX_MARKERS_PER_BATCH
	maxIDBytes = 256
)

// ErrBounds means the owner, a conversation or the batch is outside Python's bounds.
// Mark returns it before any Firestore call.
var ErrBounds = errors.New("pushdprojection: bounded projection owner and batch required")

// Debt writes record_projection_rebuild_jobs markers. It satisfies cmd/pushd's projectionDebt.
type Debt struct {
	Docs  *docstore.Store
	Clock clock.Clock
}

type owner string

func (o owner) Tenant() string { return string(o) }
func (owner) Err() error       { return nil }

// Mark sets one marker {kind, owner_id, conversation_id, requested_at} per distinct cid,
// all with one clock timestamp, in one commit. A set always replaces the marker, so its
// update_time advances and a rebuild that observed the older version cannot retire it
// (retire_observed, retire_stale). The commit runs in one fenced transaction attempt: one
// owner deletion read and one conversation read per distinct ID. Retained
// conversations are returned to the caller and never receive a marker. An ABORTED commit is not retried, as
// mark_many's batch.commit(retry=None) is one RPC (record_projection_rebuild.py:100).
func (d Debt) Mark(ctx context.Context, uid string, cids []string) ([]string, error) {
	owners := distinct(cids)
	if !bounded(uid) || len(owners) == 0 || len(owners) > maxMarkers {
		return nil, ErrBounds
	}
	refs := make([]docstore.Ref, len(owners))
	for i, cid := range owners {
		if !bounded(cid) {
			return nil, ErrBounds
		}
		ref, err := docstore.Doc(collection, markerID(uid, cid))
		if err != nil {
			return nil, err
		}
		refs[i] = ref
	}
	var retained []string
	requestedAt := d.Clock.Now().UTC()
	_, err := d.Docs.FencedLimited(ctx, owner(uid), uid, 1, func(tx *docstore.Tx) error {
		rows, err := tx.GetTenantMany("conversations", owners)
		if err != nil {
			return err
		}
		for i, ref := range refs {
			if _, marked := rows[i].Fields["retained_without_transcription_at"]; marked {
				retained = append(retained, owners[i])
				continue
			}
			err := tx.Set(ref, map[string]any{
				"kind": kind, "owner_id": uid, "conversation_id": owners[i], "requested_at": requestedAt,
			})
			if err != nil {
				return err
			}
		}
		return nil
	})
	return retained, err
}

func distinct(cids []string) []string {
	seen := make(map[string]struct{}, len(cids))
	out := make([]string, 0, len(cids))
	for _, cid := range cids {
		if _, dup := seen[cid]; !dup {
			seen[cid] = struct{}{}
			out = append(out, cid)
		}
	}
	return out
}

// bounded is marker_id's check. Python's str is always valid Unicode, so invalid UTF-8,
// which no Python caller can send, is refused too.
func bounded(value string) bool {
	return value != "" && !strings.Contains(value, "/") && len(value) <= maxIDBytes && utf8.ValidString(value)
}

// markerID is sha256(json.dumps([uid, cid], separators=(',', ':'))) as hex.
func markerID(uid, cid string) string {
	var b strings.Builder
	b.WriteByte('[')
	pythonJSONString(&b, uid)
	b.WriteByte(',')
	pythonJSONString(&b, cid)
	b.WriteByte(']')
	sum := sha256.Sum256([]byte(b.String()))
	return hex.EncodeToString(sum[:])
}

// pythonJSONString writes s as json.dumps does with ensure_ascii=True: the short escapes,
// printable ASCII as is, and every other code point as lowercase \uXXXX UTF-16 units.
func pythonJSONString(b *strings.Builder, s string) {
	b.WriteByte('"')
	for _, r := range s {
		switch r {
		case '"':
			b.WriteString(`\"`)
		case '\\':
			b.WriteString(`\\`)
		case '\n':
			b.WriteString(`\n`)
		case '\r':
			b.WriteString(`\r`)
		case '\t':
			b.WriteString(`\t`)
		case '\b':
			b.WriteString(`\b`)
		case '\f':
			b.WriteString(`\f`)
		default:
			if r >= ' ' && r <= '~' {
				b.WriteRune(r)
				continue
			}
			for _, unit := range utf16.Encode([]rune{r}) {
				fmt.Fprintf(b, `\u%04x`, unit)
			}
		}
	}
	b.WriteByte('"')
}
