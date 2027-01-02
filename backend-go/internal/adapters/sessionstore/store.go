// Package sessionstore persists the tenant-scoped batch session log in Postgres.
package sessionstore

import (
	"context"
	"crypto/sha256"
	"embed"
	"errors"
	"fmt"
	"sync"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

//go:embed migrations/*.sql
var migrations embed.FS

// MigrationFiles returns the same immutable SQL used by Ready and Migrate.
func MigrationFiles() embed.FS { return migrations }

// CopyLookup reports, for each chunk, what the bucket has of its staged audio at
// exactly the generation its row names.
type CopyLookup interface {
	Stored(context.Context, queue.Admitting, []session.Chunk) ([]session.StagedCopy, error)
}

// Store persists session and chunk state in Postgres.
type Store struct {
	RecordingReads   bool
	HeldCopies       HeldCopier
	RecordingFailure func() // non-nil enables shadow publication
	ObserveDeletion  func(stage, outcome string)
	ReadDeletion     func(context.Context, docstore.Live, []docstore.DeletionBinding) (bool, error)
	// ReadServerTextOff reports an owner whose sound no recogniser may get. Nil asks nobody.
	ReadServerTextOff func(context.Context, docstore.Live) (bool, error)
	// ObserveServerText counts those checks by recogniser and outcome.
	ObserveServerText func(recogniser, outcome string)
	NativeDocs        *docstore.Store
	pool              *pgxpool.Pool
	queue             *queue.Store
	Plans             *PlanReader
	// Copies answers ReleasePaid whether expired chunks still have their audio.
	Copies CopyLookup
	locked session.LockedUploads
	// SummaryRevision is the serving image revision. Empty disables cohort measurement.
	SummaryRevision string
	// DisableAmbientIdleOnly restores the legacy lane-only claim order.
	DisableAmbientIdleOnly bool
	// SecondTranscriber sends audio the GPU cannot transcribe to a vendor and
	// lets a new upload reopen such a chunk, or one whose allowance hold ran
	// out. apid leaves it off: its login may not write what reopening changes.
	SecondTranscriber bool
	// KeepStagedAudio leaves a settled chunk's source audio in staging. Off
	// deletes it at settlement.
	KeepStagedAudio bool
	// ObserveCompleted receives newly committed successful units.
	ObserveCompleted func(outcome string, count int)
	observeRoute     func(session.Route, string)
	observeHandover  func(string)
	// ObserveNoWords runs only after a no_words transition commits. The boolean means a retry was queued.
	ObserveNoWords func(session.Chunk, bool)
	// observeInterrupted counts granted chunks that ended without a transcript.
	observeInterrupted func(route session.Route, cause VendorFailure, outcome string, count int)
	// observeAudioEvent counts audio seconds per committed transition (RegisterAudioEvents).
	observeAudioEvent func(AudioEvent)
	// ObserveDamage counts invalid packed audio reads, including retries.
	ObserveDamage func()
	// observeReleaseFailed counts failed automatic releases and failed comparisons on request.
	observeReleaseFailed func()
	// DisableRepeatCheck counts new files immediately. Pending files still resolve.
	DisableRepeatCheck bool
	// SecondError permits a final vendor send after two transient errors.
	SecondError   bool
	observeFinal  func(string, int)
	observeRepeat func(outcome string, seconds float64)
	speechAfter   string // where the next ResolveOverdueSpeech pass starts
	// crowded is when ResolveOverdueSpeech last read an owner past recordedReads.
	crowded map[string]time.Time
	// ReceiptCandidates runs after commit. A chunk can belong to several uploads,
	// each of which may still have outstanding work in other sessions.
	ReceiptCandidates func(context.Context, string, []string)
	// Audio is told after a published revision commits, while its owner and
	// session are still held. A lost call is offered again by OverdueAudio. Nil
	// leaves the audio unsaved and the session owed.
	Audio AudioRequester
	// AudioPull leaves every save to the saver, which claims it. Audio is then asked only for what it hands back.
	AudioPull bool
	audioWalk audioWalk
	// AfterFence is a staging-only fault hook (SCA-9064): it runs after an upload
	// admission passes its acceptance fence and before COMMIT. workerd sets it only
	// from GO_BATCH_FAULT_POST_FENCE_STALL, which it refuses outside the dev
	// project; nil everywhere else.
	AfterFence func(ctx context.Context, handle string)
	// claimTurns counts claims with backfill slots per route for aged turns.
	turnMu             sync.Mutex
	claimTurns         map[session.Route]uint64
	observeCohereLeft  func(CohereFallback, session.Route, int)
	observeCohereAudio func(outcome string, seconds float64)
}

var _ session.Store = (*Store)(nil)

// New constructs a session store using the supplied pool and queue.
func New(pool *pgxpool.Pool, q *queue.Store) *Store {
	return &Store{pool: pool, queue: q, locked: session.LockedInDecember()}
}

// MigrationLock serializes manual and install-time migrations.
const MigrationLock = 6617271580795099304

// Migrate applies the session log migrations.
func (s *Store) Migrate(ctx context.Context) error {
	return pg.InTx(ctx, s.pool, func(tx pgx.Tx) error {
		if _, err := tx.Exec(ctx, "SELECT pg_advisory_xact_lock($1)", int64(MigrationLock)); err != nil {
			return err
		}
		if _, err := tx.Exec(ctx, "CREATE TABLE IF NOT EXISTS schema_sessionstore (name text PRIMARY KEY, checksum text NOT NULL)"); err != nil {
			return err
		}
		return s.checkSchema(ctx, tx, tx)
	})
}

type database interface {
	QueryRow(context.Context, string, ...any) pgx.Row
}

// Ready checks that the session log schema is current.
func (s *Store) Ready(ctx context.Context) error {
	if err := s.checkSchema(ctx, s.pool, nil); err != nil {
		return err
	}
	if _, err := s.pool.Exec(ctx, "SELECT uid, session_id FROM session_publication_targets(clock_timestamp(), 0) LIMIT 0"); err != nil {
		return fmt.Errorf("session_publication_targets unavailable (run sessionprivacy.Migrate): %w", err)
	}
	return nil
}

func (s *Store) checkSchema(ctx context.Context, db database, apply pgx.Tx) error {
	files, err := migrations.ReadDir("migrations")
	if err != nil {
		return err
	}
	for _, file := range files {
		raw, err := migrations.ReadFile("migrations/" + file.Name())
		if err != nil {
			return err
		}
		checksum := fmt.Sprintf("%x", sha256.Sum256(raw))
		var got string
		err = db.QueryRow(ctx, "SELECT checksum FROM schema_sessionstore WHERE name=$1", file.Name()).Scan(&got)
		switch {
		case errors.Is(err, pgx.ErrNoRows) && apply != nil:
			if writeErr := pg.ApplyMigration(ctx, apply, string(raw)); writeErr != nil {
				return fmt.Errorf("session migration %s: %w", file.Name(), writeErr)
			}
			if _, writeErr := apply.Exec(ctx, "INSERT INTO schema_sessionstore VALUES ($1,$2)", file.Name(), checksum); writeErr != nil {
				return writeErr
			}
		case errors.Is(err, pgx.ErrNoRows) && (file.Name() == "028_recording.sql" || file.Name() == "029_owner_retry.sql" || file.Name() == "030_audio_age_cover.sql" || file.Name() == "031_cohere_route.sql"):
			// Readiness of the live session log does not depend on the optional
			// projection, retry budget or Cohere lane. Manual installation and checksum validation remain strict.
			continue
		case err != nil:
			return fmt.Errorf("session schema %s: %w", file.Name(), err)
		case got != checksum:
			return fmt.Errorf("session schema %s checksum mismatch", file.Name())
		}
	}
	return nil
}

func rollbackSession(ctx context.Context, tx pgx.Tx, result *error) {
	cleanup, cancel := pg.Cleanup(ctx, 3*time.Second)
	defer cancel()
	if err := tx.Rollback(cleanup); err != nil && !errors.Is(err, pgx.ErrTxClosed) {
		*result = errors.Join(*result, err)
	}
}
