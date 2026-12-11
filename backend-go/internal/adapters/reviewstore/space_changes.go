package reviewstore

import (
	"cmp"
	"context"
	"errors"
	"math/big"
	"slices"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgconn"
	"github.com/jackc/pgx/v5/pgxpool"

	"github.com/BasedHardware/omi/backend-go/internal/api/review"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
)

// SpaceStore reads the directory and cell through independently supplied pools.
type SpaceStore struct {
	directory *pgxpool.Pool
	cell      *pgxpool.Pool
	clock     clock.Clock
}

// NewSpaces binds the staging feed. A nil directory represents inactive routing.
func NewSpaces(directory, cell *pgxpool.Pool, clk clock.Clock) *SpaceStore {
	return &SpaceStore{directory: directory, cell: cell, clock: clk}
}

// SpaceRoute reads the space and active owner before entering the cell transaction.
func (s *SpaceStore) SpaceRoute(ctx context.Context, call apix.Call) (string, bool, error) {
	if err := call.Err(); err != nil {
		return "", false, err
	}
	if s.directory == nil {
		return "", false, errors.New("spaces: directory inactive")
	}
	sid := call.Tenant()
	var cell string
	err := s.directory.QueryRow(ctx, "SELECT cell FROM spaces WHERE space_id=$1", sid).Scan(&cell)
	if errors.Is(err, pgx.ErrNoRows) {
		return "", false, nil
	}
	if err != nil {
		return "", false, err
	}
	var active bool
	err = s.directory.QueryRow(ctx, `SELECT EXISTS (SELECT 1 FROM memberships
		WHERE space_id=$1 AND uid=$2 AND state='active' AND role='owner')`, sid, sid).Scan(&active)
	return cell, active, err
}

// SpaceChanges reads both head fences, the floor and the page in one snapshot.
func (s *SpaceStore) SpaceChanges(ctx context.Context, call apix.Call, cursor *big.Int, limit int) (review.SpaceChangesPage, error) {
	if err := call.Err(); err != nil {
		return review.SpaceChangesPage{}, err
	}
	if s.cell == nil {
		return review.SpaceChangesPage{}, errors.New("spaces: cell inactive")
	}
	sid := call.Tenant()
	page := review.SpaceChangesPage{}
	err := pg.InTx(ctx, s.cell, func(tx pgx.Tx) error {
		if _, err := tx.Exec(ctx, "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"); err != nil {
			return err
		}
		var err error
		page, err = pullSpaceChanges(ctx, tx, sid, cursor, limit, s.clock.Now())
		return err
	})
	if dbErr, ok := errors.AsType[*pgconn.PgError](err); ok && (dbErr.Code == "40001" || dbErr.Code == "40P01") {
		return review.SpaceChangesPage{}, review.ErrCellContention
	}
	return page, err
}

func pullSpaceChanges(ctx context.Context, tx pgx.Tx, sid string, cursor *big.Int, limit int, now time.Time) (review.SpaceChangesPage, error) {
	page := review.SpaceChangesPage{Entries: []review.SpaceChangeEntry{}, Rows: []review.SpaceRow{}}
	if _, _, err := cellHead(ctx, tx, sid); err != nil {
		return page, err
	}
	floor, head, epoch, err := cellFloor(ctx, tx, sid, now)
	if err != nil {
		return page, err
	}
	if cursor.Cmp(big.NewInt(head)) > 0 {
		return page, &review.CursorResyncError{Ahead: true, Bound: head, Epoch: epoch}
	}
	if cursor.Cmp(big.NewInt(floor)) < 0 {
		return page, &review.CursorResyncError{Bound: floor, Epoch: epoch}
	}
	raw, err := readFeed(ctx, tx, sid, cursor.Int64(), limit)
	if err != nil {
		return page, err
	}
	if len(raw) != 0 {
		page.Entries, page.Rows, err = currentFeedRows(ctx, tx, sid, raw)
		if err != nil {
			return page, err
		}
	}
	page.Head, page.Epoch, err = cellHead(ctx, tx, sid)
	page.NextCursor = page.Head
	if len(raw) == limit {
		page.NextCursor = raw[len(raw)-1].Seq
	}
	return page, err
}

func cellHead(ctx context.Context, tx pgx.Tx, sid string) (int64, int64, error) {
	var head, epoch int64
	var tombstoned bool
	err := tx.QueryRow(ctx, "SELECT next_seq, epoch, tombstoned FROM space_heads WHERE space_id=$1", sid).
		Scan(&head, &epoch, &tombstoned)
	if err == nil && tombstoned {
		err = errors.New("spaces: cell tombstoned")
	}
	return head, epoch, err
}

func cellFloor(ctx context.Context, tx pgx.Tx, sid string, now time.Time) (floor, head, epoch int64, err error) {
	var device, firstRecent *int64
	seconds := float64(now.Unix()) + float64(now.Nanosecond())/float64(time.Second)
	const daySeconds = 24 * 3600
	err = tx.QueryRow(ctx, `SELECT h.next_seq, h.epoch,
		(SELECT min(last_seq) FROM sync_cursors WHERE space_id=h.space_id AND last_seen_at>$1),
		(SELECT min(seq) FROM change_log WHERE space_id=h.space_id AND ts>$2)
		FROM space_heads h WHERE h.space_id=$3`, seconds-90*daySeconds, seconds-30*daySeconds, sid).
		Scan(&head, &epoch, &device, &firstRecent)
	floor = head
	if firstRecent != nil {
		floor = max(0, *firstRecent-1)
	}
	if device != nil {
		floor = min(*device, floor)
	}
	return floor, head, epoch, err
}

func readFeed(ctx context.Context, tx pgx.Tx, sid string, cursor int64, limit int) ([]review.SpaceChangeEntry, error) {
	rows, err := tx.Query(ctx, `SELECT seq, entity, entity_id, op, rev, actor_uid, client_mutation_id, ts
		FROM change_log WHERE space_id=$1 AND seq>$2 AND feed ORDER BY seq LIMIT $3`, sid, cursor, limit)
	if err != nil {
		return nil, err
	}
	return pgx.CollectRows(rows, func(row pgx.CollectableRow) (review.SpaceChangeEntry, error) {
		var entry review.SpaceChangeEntry
		err := row.Scan(&entry.Seq, &entry.Entity, &entry.EntityID, &entry.Op, &entry.Rev, &entry.ActorUID, &entry.ClientMutationID, &entry.TS)
		return entry, err
	})
}

type address struct{ entity, id string }

func currentFeedRows(ctx context.Context, tx pgx.Tx, sid string, raw []review.SpaceChangeEntry) ([]review.SpaceChangeEntry, []review.SpaceRow, error) {
	firstSeen := make([]address, 0, len(raw))
	latest := make(map[address]review.SpaceChangeEntry, len(raw))
	for _, entry := range raw {
		key := address{entry.Entity, entry.EntityID}
		if _, exists := latest[key]; !exists {
			firstSeen = append(firstSeen, key)
		}
		latest[key] = entry
	}
	entities, ids := make([]string, 0, len(latest)), make([]string, 0, len(latest))
	entries := make([]review.SpaceChangeEntry, 0, len(latest))
	for _, key := range firstSeen {
		entities, ids = append(entities, key.entity), append(ids, key.id)
		entries = append(entries, latest[key])
	}
	slices.SortFunc(entries, func(a, b review.SpaceChangeEntry) int {
		return cmp.Compare(a.Seq, b.Seq)
	})
	found, err := readCellDocs(ctx, tx, sid, entities, ids)
	if err != nil {
		return nil, nil, err
	}
	docs := make([]review.SpaceRow, 0, len(found))
	for _, key := range firstSeen {
		if row, exists := found[key]; exists {
			docs = append(docs, row)
		}
	}
	return entries, docs, nil
}

func readCellDocs(ctx context.Context, tx pgx.Tx, sid string, entities, ids []string) (map[address]review.SpaceRow, error) {
	rows, err := tx.Query(ctx, `SELECT entity, entity_id, author_id, rev, doc, updated_at FROM cell_docs
		WHERE space_id=$1 AND (entity, entity_id) IN (SELECT e, id FROM unnest($2::text[], $3::text[]) AS keys(e, id))`, sid, entities, ids)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	found := make(map[address]review.SpaceRow, len(ids))
	for rows.Next() {
		var row review.SpaceRow
		if err := rows.Scan(&row.Entity, &row.EntityID, &row.AuthorID, &row.Rev, &row.Doc, &row.UpdatedAt); err != nil {
			return nil, err
		}
		found[address{row.Entity, row.EntityID}] = row
	}
	return found, rows.Err()
}
