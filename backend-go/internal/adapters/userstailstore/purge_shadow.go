package userstailstore

import (
	"context"
	"encoding/base64"
	"errors"
	"fmt"
	"slices"
	"strings"
	"time"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
)

type shadowKey struct{ table, id string }

func (r *purgeRun) reconcile(ctx context.Context, ns string) error {
	for pass := range 2 {
		if pass == 1 {
			if err := r.wait(ctx, 2*time.Second); err != nil {
				return err
			}
		}
		keys, err := r.shadowKeys(ctx, ns)
		if err != nil {
			return err
		}
		for chunk := range slices.Chunk(keys, 200) {
			if err = r.copyShadow(ctx, ns, chunk); err != nil {
				return err
			}
		}
	}
	return nil
}

func (r *purgeRun) shadowKeys(ctx context.Context, ns string) ([]shadowKey, error) {
	const query = `SELECT 'jobs',key FROM jobs WHERE namespace=$1 AND (doc->>'owner_key'=$2 OR doc->>'owner_id'=$3)
 UNION SELECT 'results',key FROM results WHERE namespace=$1 AND (doc->>'owner_key'=$2 OR doc->>'owner_id'=$3)
 UNION SELECT tbl,key FROM docs WHERE namespace=$1 AND (tbl='gpus' OR
 (tbl IN ('queues','owners','intakes','artifacts','allowance_holds','pull_claims','merge_holds')
 AND (doc->>'owner_key'=$2 OR doc->>'owner_id'=$3)))`
	keys := map[shadowKey]bool{{"control", r.shard()}: true, {"pull_claims", r.shard()}: true, {"owners", r.key}: true, {"merge_holds", r.key}: true, {"allowance_holds", r.key}: true}
	for i := range 4 {
		keys[shadowKey{"queues", fmt.Sprintf("%d_%s", i, r.key)}] = true
	}
	err := pg.InTx(ctx, r.Shadow, func(tx pgx.Tx) error {
		if _, e := tx.Exec(ctx, "SELECT pg_advisory_xact_lock(hashtextextended($1,0))", ns+"/__purge_barrier__"); e != nil {
			return e
		}
		rows, e := tx.Query(ctx, query, ns, r.key, r.owner.uid)
		if e != nil {
			return e
		}
		defer rows.Close()
		for rows.Next() {
			var k shadowKey
			if e = rows.Scan(&k.table, &k.id); e != nil {
				return e
			}
			keys[k] = true
		}
		return rows.Err()
	})
	if err != nil {
		return nil, err
	}
	out := make([]shadowKey, 0, len(keys))
	for k := range keys {
		out = append(out, k)
	}
	slices.SortFunc(out, func(a, b shadowKey) int {
		if a.table == b.table {
			return strings.Compare(a.id, b.id)
		}
		return strings.Compare(a.table, b.table)
	})
	return out, nil
}

// Hold the mirror's advisory locks across the Firestore read without keeping
// a SQL transaction open. SendBatch applies the writes in one implicit transaction.
func (r *purgeRun) copyShadow(ctx context.Context, ns string, keys []shadowKey) (err error) {
	conn, err := r.Shadow.Acquire(ctx)
	if err != nil {
		return err
	}
	defer func() {
		cleanup, cancel := pg.Cleanup(ctx, time.Second)
		defer cancel()
		if _, e := conn.Exec(cleanup, "SELECT pg_advisory_unlock_all()"); e != nil {
			err = errors.Join(err, e, conn.Hijack().Close(cleanup))
		} else {
			conn.Release()
		}
	}()
	if _, err = conn.Exec(ctx, "SELECT pg_advisory_lock_shared(hashtextextended($1,0))", ns+"/__purge_barrier__"); err != nil {
		return err
	}
	refs := make([]docstore.Ref, len(keys))
	for i, k := range keys {
		if _, err = conn.Exec(ctx, "SELECT pg_advisory_lock(hashtextextended($1,0))", ns+"/"+k.table+"/"+k.id); err != nil {
			return err
		}
		refs[i], err = docstore.Doc(ns+"_"+k.table, k.id)
		if err != nil {
			return err
		}
	}
	rows, err := r.lookup(ctx, refs)
	if err != nil {
		return err
	}
	var batch pgx.Batch
	for i, k := range keys {
		d := rows[i].Fields
		if len(d) == 0 || k.table == "gpus" || ns == "batch_pipeline_prod" && (k.table == "pull_claims" || k.table == "control") {
			d = nil
		}
		if ns == "batch_pipeline_prod" && len(d) > 0 {
			return errUnsupported
		}
		delete(d, "repair_lineage")
		k.write(&batch, ns, d)
	}
	return conn.SendBatch(ctx, &batch).Close()
}

func (k shadowKey) write(batch *pgx.Batch, ns string, d doc) {
	switch k.table {
	case "jobs", "results", "control":
		table := pgx.Identifier{k.table}.Sanitize()
		if d == nil {
			batch.Queue("DELETE FROM "+table+" WHERE namespace=$1 AND key=$2", ns, k.id)
			return
		}
		batch.Queue("INSERT INTO "+table+" (namespace,key,doc) VALUES ($1,$2,$3) ON CONFLICT(namespace,key) DO UPDATE SET doc=excluded.doc", ns, k.id, shadowValue(d))
	default:
		if d == nil {
			batch.Queue("DELETE FROM docs WHERE namespace=$1 AND tbl=$2 AND key=$3", ns, k.table, k.id)
			return
		}
		batch.Queue("INSERT INTO docs (namespace,tbl,key,doc) VALUES ($1,$2,$3,$4) ON CONFLICT(namespace,tbl,key) DO UPDATE SET doc=excluded.doc", ns, k.table, k.id, shadowValue(d))
	}
}

func shadowValue(value any) any {
	switch v := value.(type) {
	case time.Time:
		layout := "2006-01-02T15:04:05"
		if v.Nanosecond() != 0 {
			layout += ".000000"
		}
		return doc{"$datetime": v.UTC().Format(layout + "-07:00")}
	case []byte:
		return doc{"$bytes": base64.StdEncoding.EncodeToString(v)}
	case doc:
		for key, item := range v {
			v[key] = shadowValue(item)
		}
	case []any:
		for i, item := range v {
			v[i] = shadowValue(item)
		}
	}
	return value
}
