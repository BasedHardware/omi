package sessionstore

import (
	"crypto/sha256"
	"errors"
	"strings"
	"testing"

	"github.com/jackc/pgx/v5/pgconn"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestBackfillCloseOrdersAdmission(t *testing.T) {
	s, q := testStore(t)
	ctx := t.Context()
	for _, order := range []string{"close-first", "admit-first", "race", "staged"} {
		t.Run(order, func(t *testing.T) {
			uid := order
			key := session.Key(uid, 100, sha256.Sum256([]byte("part")))
			keys := []session.IdempotencyKey{key}
			if order == "staged" {
				keys = append(keys, session.Key(uid, 101, sha256.Sum256([]byte("tail"))))
			}
			handle := session.UploadHandle(keys)
			content := strings.Repeat("c", 64)
			admit := func(id string, epoch int64, parts []session.IdempotencyKey) error {
				return q.Tenant(ctx, uid, func(sc *queue.Scope) error {
					d := session.UploadDetails{Files: 1, Lane: "backfill", EngineEpoch: epoch, ContentID: id, Keys: keys}
					var chunks []session.Chunk
					for i, k := range parts {
						chunks = append(chunks, session.Chunk{UID: uid, Key: k, CaptureStart: 100 + float64(i), CaptureEnd: 101 + float64(i), State: session.Silent})
					}
					_, _, err := s.AdmitUpload(ctx, sc.Admitting(), handle, chunks, d)
					return err
				})
			}
			closeAttempt := func() bool {
				var closed bool
				if err := q.Tenant(ctx, uid, func(sc *queue.Scope) error {
					var err error
					closed, err = s.CloseBackfill(ctx, sc.Admitting(), content, handle)
					return err
				}); err != nil {
					t.Fatal(err)
				}
				return closed
			}
			if order == "staged" {
				if err := admit(content, 1, keys[:1]); err != nil {
					t.Fatal(err)
				}
			}
			first := make(chan error, 1)
			var closed bool
			switch order {
			case "admit-first":
				first <- admit(content, 1, keys)
				closed = closeAttempt()
			case "race":
				go func() { first <- admit(content, 1, keys) }()
				closed = closeAttempt()
			default:
				closed = closeAttempt()
				first <- admit(content, 1, keys)
			}
			err := <-first
			if (order == "admit-first" && closed) || ((order == "close-first" || order == "staged") && !closed) ||
				(closed && !isClosedAttempt(err)) || (!closed && err != nil) || closed != closeAttempt() {
				t.Fatalf("closed=%v admission=%v", closed, err)
			}
			if closed {
				if err := admit(content, 2, keys); !isClosedAttempt(err) {
					t.Fatalf("late admission: %v", err)
				}
				var n int
				if err := s.pool.QueryRow(ctx, "SELECT count(*) FROM session_chunks WHERE uid=$1", uid).Scan(&n); err != nil || n != 0 {
					t.Fatalf("unexpected chunks %d: %v", n, err)
				}
				if err := admit(strings.Repeat("d", 64), 1, keys); err != nil {
					t.Fatal(err)
				}
			}
		})
	}
}

func isClosedAttempt(err error) bool {
	var e *pgconn.PgError
	return errors.As(err, &e) && e.Code == "23514" && e.ConstraintName == "session_backfill_not_closed"
}
