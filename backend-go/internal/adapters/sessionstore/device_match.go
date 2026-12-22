package sessionstore

import (
	"context"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// DeviceMatcher finds the live recording of a device upload before its first write.
type DeviceMatcher interface {
	MatchDevice(context.Context, queue.Admitting, session.Session) (string, error)
}

// deviceTarget keeps a saved match, so a later recording cannot replace one the
// owner deleted.
func deviceTarget(ctx context.Context, a queue.Admitting, row session.Session, writer session.ConversationWriter) (*string, error) {
	if !row.MatchesDevice() || (row.DeviceTarget != nil && *row.DeviceTarget != "") {
		return row.DeviceTarget, nil
	}
	matcher, ok := writer.(DeviceMatcher)
	if !ok {
		return nil, session.ErrInvalid
	}
	id, err := matcher.MatchDevice(ctx, a, row)
	return &id, err
}

// markInitialization saves the attempt with the recording it matched.
func (s *Store) markInitialization(ctx context.Context, a queue.Admitting, row session.Session, writer session.ConversationWriter) (*string, bool, error) {
	target, err := deviceTarget(ctx, a, row, writer)
	if err != nil {
		return nil, false, err
	}
	var marked bool
	err = pg.InTx(ctx, s.pool, func(tx pgx.Tx) error {
		if target != nil {
			if _, saveErr := tx.Exec(ctx, `UPDATE session_chunks SET metadata=COALESCE(metadata,'{}'::jsonb)||jsonb_build_object('device_target',$3::text)
				WHERE uid=$1 AND chunk_key=(SELECT chunk_key FROM session_chunks WHERE uid=$1 AND session_id=$2
					ORDER BY received_at,chunk_key LIMIT 1)`, row.UID, row.ID, *target); saveErr != nil {
				return saveErr
			}
		}
		tag, markErr := tx.Exec(ctx, `UPDATE sessions SET initialize_started_at=clock_timestamp()
            WHERE uid=$1 AND session_id=$2 AND initialize_started_at IS NULL AND deleted_at IS NULL`, row.UID, row.ID)
		marked = tag.RowsAffected() == 1
		return markErr
	})
	return target, marked, err
}
