package sessionstore

import (
	"context"
	"errors"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// askedToDelete is a chunk of an upload that its owner asked to delete, whatever came of it, or of an upload that nobody
// can be asked about. A request that stopped the upload leaves owner_cancelled, and another upload of the same sound moves
// that to owner_cancelled_before.
const askedToDelete = `(cardinality(c.upload_ids)=0
	OR COALESCE(c.metadata ?| ARRAY['owner_delete_asked','owner_cancelled','owner_cancelled_before'],false))`

// RowReader is a pool or a transaction.
type RowReader interface {
	QueryRow(context.Context, string, ...any) pgx.Row
}

// DeletionRequests says whether the owner asked to delete any of these uploads, from what is kept of each request by owner
// and upload handle. A chunk without a mark proves nothing: the request can have come before the chunk, or while it was
// locked. The answer has to be read anew each time, on the connection given.
type DeletionRequests interface {
	Asked(ctx context.Context, db RowReader, uid string, handles []string) (bool, error)
}

var errNoDeletionRequests = errors.New("deletion requests of uploads required")

// refuseAskedAway answers session.ErrAbsent when the owner asked to delete an upload with any chunk of this session in it,
// a silent one and one that other uploads brought too included. Playable audio of such a session is neither handed out
// nor recorded. Without a reader of the requests no save is handed out, and only the marks speak against recording what a
// phone sent again.
func (s *Store) refuseAskedAway(ctx context.Context, db RowReader, uid, id string) error {
	var asked bool
	var handles []string
	err := db.QueryRow(ctx, `SELECT COALESCE(bool_or(`+askedToDelete+`),false),
			ARRAY(SELECT DISTINCT unnest(u.upload_ids) FROM session_chunks u WHERE u.uid=$1 AND u.session_id=$2)
		FROM session_chunks c WHERE c.uid=$1 AND c.session_id=$2`, uid, id).Scan(&asked, &handles)
	if err == nil && !asked && s.DeletionRequests != nil {
		asked, err = s.DeletionRequests.Asked(ctx, db, uid, handles)
	}
	if err == nil && asked {
		return session.ErrAbsent
	}
	return err
}

// lockDeletionRequests keeps this owner's requests out until the transaction ends. What is read after it is final: a
// request that had the lock first is seen, and one that comes later finds the audio recorded.
func lockDeletionRequests(ctx context.Context, tx pgx.Tx, uid string) error {
	_, err := tx.Exec(ctx, "SELECT pg_advisory_xact_lock_shared("+pg.SessionPrivacyLockKey+")", uid)
	return err
}
