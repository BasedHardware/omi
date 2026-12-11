package main

import (
	"context"
	"crypto/rand"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"math/big"
	"net"
	"net/http"
	"net/url"
	"os"
	"slices"
	"strings"
	"sync"
	"time"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/actionitemstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/apigate"
	"github.com/BasedHardware/omi/backend-go/internal/api/actionitems"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

func mountActionItems(k *Kit) (Mount, error) {
	gate, err := apigate.New(k.Docs, time.Second)
	if err != nil {
		return Mount{}, err
	}
	// Python consumes three UUIDs before the request's first Firestore ID.
	for range 3 {
		k.IDs.UUID()
	}
	tenants := actionItemParityQueue{url: os.Getenv("TEST_DATABASE_URL")}
	store := actionitemstore.New(k.Docs, k.Redis, tenants, k.Clock, actionitemstore.Config{
		SourceLinks: true, CacheTTL: 30 * time.Second,
		NewID: func() (string, error) { return actionItemFirestoreID(k.IDs.UUID()), nil },
	})
	fixture := actionItemParityPorts{}
	unit, err := actionitems.Unit(actionitems.Ports{
		Reader: store, Conversations: store, Writer: store, Cache: store, Shares: store,
		Search: fixture, Directory: fixture, Throttle: fixture, Links: fixture,
	}, actionitems.Config{
		Clock: k.Clock, ShareBaseURL: actionitems.DefaultShareBaseURL,
		ListBudget: actionitems.DefaultListBudget, ListMaxDocuments: actionitems.DefaultListMaxDocuments,
	})
	if err != nil {
		return Mount{}, err
	}
	mount := k.Serve(unit, apitest.Deps{Gate: gate, Limiter: apitest.Unlimited{}})
	vectorIndex := &actionItemVectorFixture{
		docs: k.Docs, lsns: make(map[string]int64), vectors: make(map[string]string),
		receipts: make(map[string]int64),
	}
	worker := actionItemParityWorker{actionitemstore.VectorEffects{Docs: k.Docs, Clock: k.Clock, Index: vectorIndex}}
	mount.Handler = actionItemEffectsMiddleware(k, worker, mount.Handler)
	return mount, nil
}

func actionItemEffectsMiddleware(k *Kit, worker queue.Handler, next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		requestQueue := new(actionItemQueueRun)
		ctx := context.WithValue(r.Context(), actionItemQueueKey{}, requestQueue)
		k.Background.Add(1)
		defer func() {
			if requestQueue.admin == nil {
				k.Background.Done()
				return
			}
			go func() {
				defer k.Background.Done()
				background := context.WithoutCancel(ctx)
				drainCtx, cancel := context.WithTimeout(background, 10*time.Second)
				defer cancel()
				defer requestQueue.close(background, k)
				if err := requestQueue.drain(drainCtx, worker); err != nil {
					k.Log.Error("action-items parity effects did not settle", "error", err)
				}
			}()
		}()
		next.ServeHTTP(w, r.WithContext(ctx))
	})
}

// Match the recorder's seeded Firestore automatic document IDs.
func actionItemFirestoreID(uuid string) string {
	const alphabet = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
	number, _ := new(big.Int).SetString(strings.ReplaceAll(uuid, "-", ""), 16)
	modulus := big.NewInt(int64(len(alphabet)))
	remainder := new(big.Int)
	var id [20]byte
	for i := range id {
		id[i] = alphabet[remainder.Mod(number, modulus).Int64()]
		number.Rsh(number, 6)
	}
	return string(id[:])
}

// Isolate each request's queue from prior cases and mutant replays using the same Postgres.
type actionItemParityQueue struct{ url string }

// The recorder stubs the other outbound effects. Run only vector reconciliation here.
type actionItemParityWorker struct{ actionitemstore.VectorEffects }

func (actionItemParityWorker) Exhausted(context.Context, *queue.Reconcile) queue.Resolution {
	return queue.Park()
}

type actionItemQueueKey struct{}

type actionItemQueueRun struct {
	admin  *pgx.Conn
	schema string
	store  *queue.Store
}

func (q actionItemParityQueue) Tenant(ctx context.Context, tenant string, fn func(*queue.Scope) error) error {
	run, ok := ctx.Value(actionItemQueueKey{}).(*actionItemQueueRun)
	if !ok {
		return errors.New("action-items parity queue used outside the mounted request")
	}
	if run.store == nil {
		if err := run.open(ctx, q.url); err != nil {
			return err
		}
	}
	return run.store.Tenant(ctx, tenant, fn)
}

func (r *actionItemQueueRun) open(ctx context.Context, databaseURL string) error {
	target, err := url.Parse(databaseURL)
	if err != nil || target.Scheme != "postgres" || target.RawQuery != "sslmode=disable" {
		return errors.New("action-items parity writes require a local TEST_DATABASE_URL from with-postgres.sh")
	}
	host := net.ParseIP(target.Hostname())
	if host == nil || !host.IsLoopback() {
		return errors.New("action-items parity queue requires a loopback database")
	}
	r.admin, err = pgx.Connect(ctx, target.String())
	if err != nil {
		return err
	}
	name := "action_items_parity_" + strings.ToLower(rand.Text())
	schema := pgx.Identifier{name}.Sanitize()
	if _, createErr := r.admin.Exec(ctx, "CREATE SCHEMA "+schema); createErr != nil {
		return createErr
	}
	r.schema = schema
	options := target.Query()
	options.Set("search_path", name)
	target.RawQuery = options.Encode()
	policy := queuetest.Policy()
	policy.Workers = 1
	kinds := []queue.Kind{actionitemstore.EffectsDeclaration(
		actionitemstore.VectorEffectFailed, actionitemstore.VectorEffectErasing, actionitemstore.VectorEffectUnsealed,
	)}
	store, err := queue.Open(ctx, target.String(), policy, kinds, nil, clock.System{})
	if err != nil {
		return err
	}
	if err := store.Migrate(ctx); err != nil {
		store.Close()
		return err
	}
	r.store = store
	return nil
}

func (r *actionItemQueueRun) close(ctx context.Context, k *Kit) {
	if r.store != nil {
		r.store.Close()
	}
	ctx, cancel := context.WithTimeout(ctx, 5*time.Second)
	defer cancel()
	if r.schema != "" {
		if _, err := r.admin.Exec(ctx, "DROP SCHEMA "+r.schema+" CASCADE"); err != nil {
			k.Log.Error("drop action-items parity schema", "error", err)
		}
	}
	if err := r.admin.Close(ctx); err != nil {
		k.Log.Error("close action-items parity database", "error", err)
	}
}

func (r *actionItemQueueRun) drain(ctx context.Context, worker queue.Handler) error {
	if r.store == nil {
		return nil
	}
	reports := make(chan error, 1)
	workers, err := queue.Start(ctx, r.store, map[string]queue.Handler{actionitemstore.EffectsKind: worker}, func(err error) {
		select {
		case reports <- err:
		default:
		}
	})
	if err != nil {
		return err
	}
	defer workers.Stop()
	ticker := time.NewTicker(10 * time.Millisecond)
	defer ticker.Stop()
	// An admission left initializing by a refused write may still be recovered
	// later. It is not part of the completed request's effects at this clock.
	query := "SELECT count(*) FILTER (WHERE outcome IS NULL), count(*) FILTER (WHERE outcome <> 'success') FROM " +
		r.schema + ".queue_jobs WHERE NOT initializing"
	for {
		var unsettled, failed int
		if err := r.admin.QueryRow(ctx, query).Scan(&unsettled, &failed); err != nil {
			return err
		}
		if failed != 0 {
			return fmt.Errorf("%d action-item effects jobs failed", failed)
		}
		if unsettled == 0 {
			return workers.Drain(ctx)
		}
		select {
		case err := <-reports:
			return err
		case <-ctx.Done():
			return ctx.Err()
		case <-ticker.C:
		}
	}
}

const (
	actionItemVectorIndex  = "hermetic-e2e-index"
	actionItemVectorFamily = "ns4"
)

// The recorder uses a local vector index with a per-namespace write LSN.
// The Firestore journal below is real and metered in each case's project.
type actionItemVectorFixture struct {
	mu       sync.Mutex
	docs     *docstore.Store
	lsns     map[string]int64
	vectors  map[string]string
	receipts map[string]int64
}

type actionItemVectorRoute struct {
	SchemaVersion    int64                                `firestore:"schema_version"`
	IndexName        string                               `firestore:"index_name"`
	Family           string                               `firestore:"family"`
	UID              string                               `firestore:"uid"`
	Mode             string                               `firestore:"mode"`
	PrimaryNamespace string                               `firestore:"primary_namespace"`
	Revision         int64                                `firestore:"revision"`
	Pending          map[string]actionItemVectorAdmission `firestore:"pending"`
	LatestWriteLSN   int64                                `firestore:"latest_write_lsn"`
	UnknownFreshness bool                                 `firestore:"unknown_freshness"`
	UncertainCount   int64                                `firestore:"uncertain_count"`
}

type actionItemVectorAdmission struct {
	Revision         int64   `firestore:"revision"`
	PrimaryNamespace string  `firestore:"primary_namespace"`
	MigrationToken   *string `firestore:"migration_token"`
}

func (v *actionItemVectorFixture) Reconcile(ctx context.Context, guard queue.Guarded, changes []actionitemstore.VectorChange) error {
	v.mu.Lock()
	defer v.mu.Unlock()
	var upserts, deletes []actionitemstore.VectorChange
	for _, change := range changes {
		if change.Delete {
			deletes = append(deletes, change)
		} else {
			upserts = append(upserts, change)
		}
	}
	if len(upserts) > 0 {
		if err := v.mutate(ctx, guard, "upsert", upserts); err != nil {
			return err
		}
	}
	if len(deletes) > 0 {
		return v.mutate(ctx, guard, "delete", deletes)
	}
	return nil
}

type actionItemVectorMutation struct {
	ref, journal               docstore.Ref
	operation, kind, partition string
	affectedIDs                []string
}

func (v *actionItemVectorFixture) mutate(ctx context.Context, guard queue.Guarded, kind string, changes []actionitemstore.VectorChange) error {
	mutation, err := newActionItemVectorMutation(guard, kind, changes)
	if err != nil {
		return err
	}
	primary, err := v.reserve(ctx, guard, mutation)
	if err != nil {
		return err
	}
	lsn, acknowledged := v.receipts[mutation.operation]
	if !acknowledged {
		if err := v.checkAdmission(ctx, guard, mutation, primary); err != nil {
			return err
		}
		lsn = v.apply(primary, guard.Tenant(), changes)
		if kind == "delete" {
			v.apply(mutation.partition, guard.Tenant(), changes)
		}
		v.receipts[mutation.operation] = lsn
	}
	return v.settle(ctx, guard, mutation, lsn)
}

func newActionItemVectorMutation(guard queue.Guarded, kind string, changes []actionitemstore.VectorChange) (actionItemVectorMutation, error) {
	owner := guard.Tenant()
	// Python's PartitionKey hashes a JSON array with its default separator spaces.
	key := fmt.Sprintf("[%q, %q, %q]", actionItemVectorIndex, actionItemVectorFamily, owner)
	hash := sha256.Sum256([]byte(key))
	routeID := hex.EncodeToString(hash[:])
	operation := guard.Operation("vector:" + kind)
	ref, err := docstore.Doc("pinecone_partition_routes", routeID)
	if err != nil {
		return actionItemVectorMutation{}, err
	}
	journal, err := docstore.Doc("pinecone_partition_routes", routeID, "operations", operation)
	if err != nil {
		return actionItemVectorMutation{}, err
	}
	bucket := sha256.Sum256([]byte(owner))
	partition := fmt.Sprintf("%s-p1-%02x", actionItemVectorFamily, bucket[3])
	ids := make([]string, 0, len(changes))
	for _, change := range changes {
		ids = append(ids, owner+"-ai-"+change.ID)
	}
	slices.Sort(ids)
	return actionItemVectorMutation{ref: ref, journal: journal, operation: operation,
		kind: kind, partition: partition, affectedIDs: ids}, nil
}

func (v *actionItemVectorFixture) reserve(ctx context.Context, guard queue.Guarded, mutation actionItemVectorMutation) (string, error) {
	scope := struct {
		IDs          []string `json:"affected_ids"`
		FilterDigest *string  `json:"filter_digest"`
		FullOwner    bool     `json:"full_owner"`
	}{IDs: mutation.affectedIDs}
	encoded, encodeErr := json.Marshal(scope)
	if encodeErr != nil {
		return "", encodeErr
	}
	scopeDigest := sha256.Sum256(encoded)

	var primary string
	owner := guard.Tenant()
	err := v.docs.Fenced(ctx, guard, owner, func(tx *docstore.Tx) error {
		route, readErr := readActionItemVectorRoute(tx, mutation.ref, owner)
		if readErr != nil {
			return readErr
		}
		primary = route.PrimaryNamespace
		if _, exists := route.Pending[mutation.operation]; exists {
			return nil
		}
		if _, acknowledged := v.receipts[mutation.operation]; acknowledged {
			return nil
		}
		route.Revision++
		route.Pending[mutation.operation] = actionItemVectorAdmission{Revision: route.Revision, PrimaryNamespace: primary}
		namespaces := []string{primary}
		if mutation.kind == "delete" {
			namespaces = append(namespaces, mutation.partition)
		}
		if err := tx.Set(mutation.ref, route); err != nil {
			return err
		}
		return tx.Create(mutation.journal, map[string]any{
			"revision": route.Revision, "primary_namespace": primary, "migration_token": nil,
			"status": "pending", "operation_kind": mutation.kind, "attempted_namespaces": namespaces,
			"scope_digest": hex.EncodeToString(scopeDigest[:]), "affected_ids": mutation.affectedIDs,
			"full_owner": false, "filter_digest": nil,
		})
	})
	return primary, err
}

// The provider only accepts an operation with a matching durable admission.
func (v *actionItemVectorFixture) checkAdmission(ctx context.Context, guard queue.Guarded, mutation actionItemVectorMutation, primary string) error {
	return v.docs.FencedRead(ctx, guard, guard.Tenant(), func(tx *docstore.Tx) error {
		var journal struct {
			Namespace string   `firestore:"primary_namespace"`
			Kind      string   `firestore:"operation_kind"`
			IDs       []string `firestore:"affected_ids"`
		}
		found, err := tx.Get(mutation.journal, &journal)
		if err != nil {
			return err
		}
		if !found || journal.Namespace != primary || journal.Kind != mutation.kind || !slices.Equal(journal.IDs, mutation.affectedIDs) {
			return errors.New("action-items parity vector admission is missing or mismatched")
		}
		return nil
	})
}

func (v *actionItemVectorFixture) settle(ctx context.Context, guard queue.Guarded, mutation actionItemVectorMutation, lsn int64) error {
	owner := guard.Tenant()
	return v.docs.Fenced(ctx, guard, owner, func(tx *docstore.Tx) error {
		route, err := readActionItemVectorRoute(tx, mutation.ref, owner)
		if err != nil {
			return err
		}
		if _, pending := route.Pending[mutation.operation]; !pending {
			return nil
		}
		delete(route.Pending, mutation.operation)
		route.Revision++
		route.LatestWriteLSN = max(route.LatestWriteLSN, lsn)
		if err := tx.Set(mutation.ref, route); err != nil {
			return err
		}
		return tx.Delete(mutation.journal)
	})
}

func readActionItemVectorRoute(tx *docstore.Tx, ref docstore.Ref, owner string) (actionItemVectorRoute, error) {
	var route actionItemVectorRoute
	found, err := tx.Get(ref, &route)
	if err != nil {
		return route, err
	}
	if !found {
		return actionItemVectorRoute{
			SchemaVersion: 1, IndexName: actionItemVectorIndex, Family: actionItemVectorFamily, UID: owner,
			Mode: "legacy", PrimaryNamespace: actionItemVectorFamily, UnknownFreshness: true,
			Pending: make(map[string]actionItemVectorAdmission),
		}, nil
	}
	if route.Mode != "legacy" || route.PrimaryNamespace != actionItemVectorFamily || route.SchemaVersion != 1 ||
		route.UID != owner || route.IndexName != actionItemVectorIndex || route.Family != actionItemVectorFamily || route.Pending == nil {
		return route, errors.New("unsupported action-item parity vector route")
	}
	return route, nil
}

func (v *actionItemVectorFixture) apply(namespace, owner string, changes []actionitemstore.VectorChange) int64 {
	for _, change := range changes {
		id := namespace + ":" + owner + "-ai-" + change.ID
		if change.Delete {
			delete(v.vectors, id)
		} else {
			v.vectors[id] = change.Description
		}
	}
	v.lsns[namespace]++
	return v.lsns[namespace]
}

type actionItemParityPorts struct{}

func (actionItemParityPorts) Search(context.Context, apix.Call, string, int) ([]string, error) {
	return nil, nil
}

func (actionItemParityPorts) DisplayName(context.Context, apix.Call) (string, error) {
	return "Someone", nil
}

func (actionItemParityPorts) HotClient(context.Context, apix.Call) (bool, int, int) {
	return true, 0, 0
}

func (actionItemParityPorts) Check(context.Context, apix.Call, *string, *string) error {
	return actionitems.ErrLinksUnavailable
}
