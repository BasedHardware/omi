// Package docstore writes a tenant's documents in Firestore so that a write for an account
// being deleted is refused by Firestore itself.
//
// The queue's guard keeps an erase and a worker's call apart while the worker's database
// session lives. If that session dies mid-call, the guard's locks are gone and the erase can
// finish while the write is still in flight. So the write must also be refused at the
// receiver: every write here runs in a transaction that first reads the owner's deletion
// marker. Firestore aborts the transaction if the marker changes before it commits, which
// makes "not being deleted" and "written" one atomic step.
package docstore

import (
	"context"
	"errors"
	"fmt"
	"net"
	"strings"
	"time"

	"cloud.google.com/go/firestore"
	"google.golang.org/api/option"
	"google.golang.org/grpc"
	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/credentials/insecure"
	"google.golang.org/grpc/status"
)

// ServerTimestamp is a field value resolved by Firestore at commit time.
const ServerTimestamp = firestore.ServerTimestamp

// Errors a caller can match with errors.Is.
var (
	// ErrOwnerDeleting means the owner's deletion marker forbids the write.
	ErrOwnerDeleting = errors.New("docstore: owner is being deleted")
	// ErrOwnerPendingDeletion is the cancellable grace period. It remains
	// an ErrOwnerDeleting for every caller enforcing the deletion fence.
	ErrOwnerPendingDeletion = fmt.Errorf("%w: pending deletion", ErrOwnerDeleting)
	// ErrExists means Create found a document already there.
	ErrExists = errors.New("docstore: document exists")
	// ErrMissing means Update found no document to update.
	ErrMissing = errors.New("docstore: document missing")
	// ErrOwnerMismatch means the caller's guard is for a different tenant than the owner.
	ErrOwnerMismatch = errors.New("docstore: guard is for another tenant")
	// ErrPath means a document path is malformed.
	ErrPath = errors.New("docstore: invalid document path")
)

// ErrorKind says what a caller can do about a failed call. The set is closed.
type ErrorKind uint8

// The error kinds.
const (
	// KindTransient means the same call may succeed later.
	KindTransient ErrorKind = iota + 1
	// KindRejected means repeating the same call will fail the same way.
	KindRejected
)

// CallError is a failed Firestore call. It carries the status code's name and nothing from the
// server's message, which can quote document contents.
type CallError struct {
	Kind ErrorKind
	// Code is the gRPC status code name, for example "Unavailable".
	Code string
	// cause lets errors.Is see a context sentinel when the SDK surfaces cancel
	// as codes.Canceled, or ErrFieldSize. Error() never includes it.
	cause error
}

func (f *CallError) Error() string { return "docstore: " + f.Code }

// Unwrap returns the context sentinel for a canceled or deadline status, ErrFieldSize, or nil.
func (f *CallError) Unwrap() error {
	if f == nil {
		return nil
	}
	return f.cause
}

// Config says which database to open.
type Config struct {
	// Project is the Google Cloud project.
	Project string
	// Database is the Firestore database id; empty means the default database.
	Database string
	// Emulator, when set, is the host:port of a Firestore emulator. The connection is then
	// unauthenticated and unencrypted, so it must never be set in a deployed service.
	Emulator string
}

// Live is the caller's claim that it still holds the right to act for one tenant: a
// queue.Guarded or a queue.Admitting. A write is refused once Err is non-nil, and refused
// for any owner other than Tenant.
//
// Live is an early exit, not the protection. Anything can implement it; what stops a write
// for an account being deleted is the marker read inside the transaction, which holds
// whatever Live says.
type Live interface {
	Err() error
	Tenant() string
}

// Store is a Firestore database handle. It is safe for concurrent use.
type Store struct {
	client         *firestore.Client
	privacyCommits PrivacyCommits
}

// PrivacyCommits is told, after a fenced transaction commits, the ids of the
// batch_pipeline_privacy documents whose memo token it rotated (sha256 of each owner, in
// hex) and the commit time. Python's writers then invalidate the batch privacy decision
// cache (backend/database/batch_privacy_write_cache.py invalidate_tokenless).
type PrivacyCommits func(ctx context.Context, tokens []string, commit time.Time)

// OnPrivacyCommits installs the commit observer. Call it before the store is shared.
func (s *Store) OnPrivacyCommits(fn PrivacyCommits) { s.privacyCommits = fn }

// Open connects to the database.
func Open(ctx context.Context, cfg Config, accounting ...Accounting) (*Store, error) {
	database := cfg.Database
	if database == "" {
		database = firestore.DefaultDatabaseID
	}
	opts, err := cfg.options(accounting)
	if err != nil {
		return nil, err
	}
	client, err := firestore.NewClientWithDatabase(ctx, cfg.Project, database, opts...)
	if err != nil {
		return nil, classify(err)
	}
	return &Store{client: client}, nil
}

func (cfg Config) options(accounting []Accounting) ([]option.ClientOption, error) {
	if cfg.Project == "" {
		return nil, errors.New("docstore: a project is required")
	}
	var opts []option.ClientOption
	if cfg.Emulator != "" {
		if !emulatorLoopback(cfg.Emulator) {
			return nil, errors.New("docstore: emulator host must be a literal loopback IP")
		}
		opts = append(opts, option.WithEndpoint(cfg.Emulator), option.WithoutAuthentication(),
			option.WithGRPCDialOption(grpc.WithTransportCredentials(insecure.NewCredentials())),
			option.WithGRPCDialOption(grpc.WithPerRPCCredentials(emulatorCredentials{})))
	}
	for _, probe := range accounting {
		opts = append(opts,
			option.WithGRPCDialOption(grpc.WithChainUnaryInterceptor(probe.unary)),
			option.WithGRPCDialOption(grpc.WithChainStreamInterceptor(probe.stream)))
	}
	return opts, nil
}

// Close releases the connection.
func (s *Store) Close() error {
	if err := s.client.Close(); err != nil {
		return classify(err)
	}
	return nil
}

// Ref names one document.
type Ref struct{ path string }

func validSegment(segment string) bool {
	return segment != "" && segment != "." && segment != ".." && !strings.Contains(segment, "/")
}

// Doc builds a document reference from alternating collection and document ids, for example
// Doc("users", uid, "conversations", id). It rejects an empty segment and one containing a
// slash, so an id can never address a different document than intended.
func Doc(collection, id string, more ...string) (Ref, error) {
	segments := append([]string{collection, id}, more...)
	if len(segments)%2 != 0 {
		return Ref{}, fmt.Errorf("%w: a document path has an even number of segments", ErrPath)
	}
	for _, segment := range segments {
		if !validSegment(segment) {
			return Ref{}, fmt.Errorf("%w: empty, dotted or slashed segment", ErrPath)
		}
	}
	return Ref{path: strings.Join(segments, "/")}, nil
}

// ReadDeletionMarker reads account_deletions/{tenant} from this store's database,
// including while deletion is in progress. An absent document returns a nil map. A missing
// database or failed read returns an error so callers cannot mistake an unavailable
// authority for no marker.
func (s *Store) ReadDeletionMarker(ctx context.Context, tenant string) (map[string]any, error) {
	ref, err := Doc(MarkerCollection, tenant)
	if err != nil {
		return nil, err
	}
	// GetAll represents a missing document as a snapshot, keeping absence
	// distinct from an RPC failure such as a missing database.
	snapshots, err := s.client.GetAll(ctx, []*firestore.DocumentRef{s.client.Doc(ref.path)})
	if err != nil {
		return nil, classifyMarkerRead(err)
	}
	if len(snapshots) != 1 {
		return nil, &CallError{Kind: KindRejected, Code: "UnexpectedSnapshotCount"}
	}
	var fields map[string]any
	if snapshot := snapshots[0]; snapshot.Exists() {
		if err := snapshot.DataTo(&fields); err != nil {
			return nil, &CallError{Kind: KindRejected, Code: "Undecodable"}
		}
	}
	return fields, nil
}

func classifyMarkerRead(err error) error {
	if status.Code(err) == codes.NotFound {
		return &CallError{Kind: KindRejected, Code: codes.NotFound.String()}
	}
	return classify(err)
}

// ReadGuarded reads one document for an active tenant guard. It does not check
// deletion authority and must never authorize a write or an external effect.
func (s *Store) ReadGuarded(ctx context.Context, live Live, owner, collection, id string, dst any) (bool, error) {
	if live.Tenant() != owner {
		return false, ErrOwnerMismatch
	}
	if err := live.Err(); err != nil {
		return false, err
	}
	ref, err := Doc("users", owner, collection, id)
	if err != nil {
		return false, err
	}
	snapshots, err := s.client.GetAll(ctx, []*firestore.DocumentRef{s.client.Doc(ref.path)})
	if err != nil {
		return false, classifyMarkerRead(err)
	}
	if err := live.Err(); err != nil {
		return false, err
	}
	if len(snapshots) != 1 || snapshots[0] == nil {
		return false, &CallError{Kind: KindRejected, Code: "UnexpectedSnapshotCount"}
	}
	if !snapshots[0].Exists() {
		return false, nil
	}
	if err := snapshots[0].DataTo(dst); err != nil {
		return false, &CallError{Kind: KindRejected, Code: "Undecodable"}
	}
	return true, nil
}

// Tx is one fenced transaction. Its methods are valid only inside the callback.
type Tx struct {
	store        *Store
	tx           *firestore.Transaction
	owner        string
	privacyPaths map[string]struct{}
}

// Fenced runs fn in one transaction that has first read owner's deletion marker. It
// returns ErrOwnerDeleting, and writes nothing, when the marker forbids the write. If the
// marker changes before the commit, Firestore aborts the transaction and fn runs again
// against the new marker, so fn must be safe to repeat.
//
// live is checked before the transaction starts and again after fn returns, immediately
// before the commit: a caller whose guard ended while fn ran commits nothing.
func (s *Store) Fenced(ctx context.Context, live Live, owner string, fn func(*Tx) error) error {
	_, err := s.fenced(ctx, live, owner, fn)
	return err
}

// FencedCommitTime runs a fenced transaction and returns its successful server commit time.
func (s *Store) FencedCommitTime(ctx context.Context, live Live, owner string, fn func(*Tx) error) (time.Time, error) {
	var response firestore.CommitResponse
	if _, err := s.fencedTo(ctx, live, owner, fn, &response); err != nil {
		return time.Time{}, err
	}
	return response.CommitTime(), nil
}

// FencedLimited preserves both live checks and the deletion fence and caps
// transaction attempts, including the initial attempt.
func (s *Store) FencedLimited(ctx context.Context, live Live, owner string, attempts int, fn func(*Tx) error) (int, error) {
	return s.fenced(ctx, live, owner, fn, firestore.MaxAttempts(attempts))
}

func (s *Store) fenced(ctx context.Context, live Live, owner string, fn func(*Tx) error, options ...firestore.TransactionOption) (int, error) {
	return s.fencedTo(ctx, live, owner, fn, nil, options...)
}

// fencedTo records the commit response in response, when given or when an observer needs it.
func (s *Store) fencedTo(ctx context.Context, live Live, owner string, fn func(*Tx) error, response *firestore.CommitResponse, options ...firestore.TransactionOption) (int, error) {
	if response == nil && s.privacyCommits != nil {
		response = new(firestore.CommitResponse)
	}
	if response != nil {
		options = append(options, firestore.WithCommitResponseTo(response))
	}
	if err := live.Err(); err != nil {
		return 0, err
	}
	if live.Tenant() != owner {
		return 0, ErrOwnerMismatch
	}
	marker, err := Doc(MarkerCollection, owner)
	if err != nil {
		return 0, err
	}
	attempts := 0
	var rotated map[string]struct{}
	err = s.client.RunTransaction(ctx, func(_ context.Context, tx *firestore.Transaction) error {
		attempts++
		fenced := &Tx{store: s, tx: tx, owner: owner}
		rotated = nil
		if checkErr := fenced.checkOwner(marker); checkErr != nil {
			return checkErr
		}
		if fnErr := fn(fenced); fnErr != nil {
			return fnErr
		}
		if rotateErr := fenced.rotatePrivacyTokens(); rotateErr != nil {
			return rotateErr
		}
		rotated = fenced.privacyPaths
		return live.Err()
	}, options...)
	if err == nil {
		s.notifyPrivacyCommits(ctx, rotated, response)
	}
	return attempts, classify(err)
}

func (t *Tx) checkOwner(marker Ref) error {
	var fields map[string]any
	exists, err := t.Get(marker, &fields)
	if err != nil {
		return err
	}
	if Blocks(exists, fields[markerStatusField]) {
		if status, _ := fields[markerStatusField].(string); strings.TrimSpace(status) == "pending_deletion" {
			return ErrOwnerPendingDeletion
		}
		return ErrOwnerDeleting
	}
	return nil
}

func (s *Store) notifyPrivacyCommits(ctx context.Context, rotated map[string]struct{}, response *firestore.CommitResponse) {
	if len(rotated) > 0 && s.privacyCommits != nil {
		tokens := make([]string, 0, len(rotated))
		for path := range rotated {
			tokens = append(tokens, strings.TrimPrefix(path, privacyCollection+"/"))
		}
		s.privacyCommits(ctx, tokens, response.CommitTime())
	}
}

// Get reads a document into dst, a pointer to a struct or map. It reports false when the
// document does not exist.
func (t *Tx) Get(ref Ref, dst any) (bool, error) {
	version, err := t.GetVersion(ref, dst)
	return !version.IsZero(), err
}

// Create writes a new document. The transaction fails with ErrExists if one is there.
func (t *Tx) Create(ref Ref, value any) error {
	if err := t.notePrivacyWrite(ref, true, false, value); err != nil {
		return err
	}
	return t.tx.Create(t.store.client.Doc(ref.path), value)
}

// Set writes a document, replacing any that is there.
func (t *Tx) Set(ref Ref, value any) error {
	if err := t.notePrivacyWrite(ref, true, false, value); err != nil {
		return err
	}
	return t.tx.Set(t.store.client.Doc(ref.path), value)
}

// Merge writes the supplied fields, creating the document if absent.
func (t *Tx) Merge(ref Ref, fields map[string]any) error {
	if err := t.notePrivacyWrite(ref, true, true, fields); err != nil {
		return err
	}
	return t.tx.Set(t.store.client.Doc(ref.path), fields, firestore.MergeAll)
}

// DeleteField removes the named field when passed as a value to Update.
const DeleteField = firestore.Delete

// Update changes the named fields of an existing document. The transaction fails with
// ErrMissing if there is none, so an update can never bring back a deleted document.
func (t *Tx) Update(ref Ref, fields map[string]any) error {
	return t.UpdateAtVersion(ref, fields, time.Time{})
}

// UpdateAtVersion additionally requires the server version observed by the caller.
// A zero version uses the ordinary existence precondition.
func (t *Tx) UpdateAtVersion(ref Ref, fields map[string]any, version time.Time) error {
	if len(fields) != 0 {
		if err := t.notePrivacyWrite(ref, false, true, fields); err != nil {
			return err
		}
	}
	updates := make([]firestore.Update, 0, len(fields))
	for path, value := range fields {
		updates = append(updates, firestore.Update{Path: path, Value: value})
	}
	if version.IsZero() {
		return t.tx.Update(t.store.client.Doc(ref.path), updates)
	}
	return t.tx.Update(t.store.client.Doc(ref.path), updates, firestore.LastUpdateTime(version))
}

// classify turns an SDK error into one of this package's errors. An error that fn returned
// itself, including this package's sentinels, passes through unchanged.
func classify(err error) error {
	if err == nil {
		return nil
	}
	// queue.FromError Aborts only on errors.Is(..., context.Canceled). Wrapping
	// these in CallError makes a deploy or a deadline look like a store retry.
	if errors.Is(err, context.Canceled) || errors.Is(err, context.DeadlineExceeded) {
		return err
	}
	state, ok := status.FromError(err)
	if !ok {
		return err
	}
	switch state.Code() {
	case codes.AlreadyExists:
		return ErrExists
	case codes.NotFound:
		return ErrMissing
	case codes.Canceled:
		return &CallError{Kind: KindTransient, Code: state.Code().String(), cause: context.Canceled}
	case codes.DeadlineExceeded:
		return &CallError{Kind: KindTransient, Code: state.Code().String(), cause: context.DeadlineExceeded}
	case codes.Unavailable, codes.Aborted, codes.ResourceExhausted, codes.Internal, codes.Unknown:
		return &CallError{Kind: KindTransient, Code: state.Code().String()}
	case codes.InvalidArgument:
		if limit := sizeRejection(state.Message()); limit != nil {
			return limit
		}
		if fieldSizeRejection(state.Message()) {
			return &CallError{Kind: KindRejected, Code: state.Code().String(), cause: ErrFieldSize}
		}
		return &CallError{Kind: KindRejected, Code: state.Code().String()}
	case codes.OK, codes.PermissionDenied, codes.FailedPrecondition, codes.OutOfRange,
		codes.Unimplemented, codes.DataLoss, codes.Unauthenticated:
		return &CallError{Kind: KindRejected, Code: state.Code().String()}
	}
	return &CallError{Kind: KindRejected, Code: state.Code().String()}
}

// emulatorLoopback accepts only a literal loopback IP, optionally with a port.
// A name such as localhost is refused so an emulator setting cannot dial in the clear.
func emulatorLoopback(addr string) bool {
	host := addr
	if split, _, err := net.SplitHostPort(addr); err == nil {
		host = split
	}
	ip := net.ParseIP(host)
	return ip != nil && ip.IsLoopback()
}

// Match the Firestore SDK's emulator client when the caller supplies a
// loopback endpoint explicitly. Listing child collections needs this marker.
type emulatorCredentials struct{}

func (emulatorCredentials) GetRequestMetadata(context.Context, ...string) (map[string]string, error) {
	return map[string]string{"authorization": "Bearer owner"}, nil
}

func (emulatorCredentials) RequireTransportSecurity() bool { return false }
