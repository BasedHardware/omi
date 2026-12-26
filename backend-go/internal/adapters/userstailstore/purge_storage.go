package userstailstore

import (
	"context"
	"errors"
	"fmt"
	"slices"
	"strconv"
	"strings"
	"time"

	"google.golang.org/api/googleapi"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func (r *purgeRun) listArchive(ctx context.Context, cid string) ([]string, error) {
	prefix := "record-wal/" + r.owner.uid + "/" + cid + "/"
	var uris []string
	for _, bucket := range r.Archives {
		cursor := ""
		for len(uris) < 10 {
			page, err := r.Objects.List(bucket).Prefix(prefix).Versions(true).MaxResults(int64(10 - len(uris))).PageToken(cursor).Context(ctx).Do()
			if err != nil {
				return nil, err
			}
			for _, item := range page.Items {
				if item.Generation <= 0 || !strings.HasPrefix(item.Name, prefix) || strings.ContainsAny(item.Name, "?#") {
					return nil, errUnsupported
				}
				uris = append(uris, fmt.Sprintf("gs://%s/%s#%d", bucket, item.Name, item.Generation))
			}
			if page.NextPageToken == "" {
				break
			}
			cursor = page.NextPageToken
		}
	}
	return uris, nil
}

func (r *purgeRun) archive(ctx context.Context, cid string) error {
	for !r.expired() {
		uris, err := r.listArchive(ctx, cid)
		if err != nil || len(uris) == 0 {
			return err
		}
		if err = r.archivePage(ctx, uris); err != nil {
			return err
		}
		if len(r.members) > 1 {
			if err = r.mark(ctx, r.position, nil); err != nil {
				return err
			}
		}
	}
	return errCheckpoint
}

func (r *purgeRun) allowedObject(bucket, name string) bool {
	if bucket == "" || strings.ContainsAny(name, "?\\\x00\r\n") {
		return false
	}
	for part := range strings.SplitSeq(name, "/") {
		if part == "." || part == ".." {
			return false
		}
	}
	if strings.HasPrefix(name, "record-wal/"+r.owner.uid+"/") {
		return slices.Contains(r.Archives, bucket)
	}
	return slices.Contains(r.Buckets, bucket) && (strings.HasPrefix(name, "syncing/"+r.owner.uid+"/") ||
		strings.HasPrefix(name, "batch-pipeline/batch_pipeline_dev/owners/"+r.key+"/") ||
		strings.HasPrefix(name, "batch-pipeline/batch_pipeline_prod/owners/"+r.key+"/"))
}

func (r *purgeRun) deleteObject(ctx context.Context, uri string) error {
	raw, ok := strings.CutPrefix(uri, "gs://")
	if !ok {
		return errUnsupported
	}
	bucket, ref, _ := strings.Cut(raw, "/")
	name, fragment, _ := strings.Cut(ref, "#")
	name = strings.TrimLeft(name, "/")
	if !r.allowedObject(bucket, name) {
		return errUnsupported
	}
	req := r.Objects.Delete(bucket, name)
	if fragment != "" {
		generation, err := strconv.ParseInt(fragment, 10, 64)
		if err != nil || generation <= 0 {
			return errUnsupported
		}
		req = req.Generation(generation).IfGenerationMatch(generation)
	}
	err := req.Context(ctx).Do()
	if e, ok := errors.AsType[*googleapi.Error](err); ok && e.Code == 404 {
		return nil
	}
	return err
}

func (r *purgeRun) resolved(ctx context.Context, target string) bool {
	err := r.deleteObject(ctx, target)
	e, ok := errors.AsType[*googleapi.Error](err)
	return err == nil || ok && e.Code == 412
}

func (r *purgeRun) settle(ctx context.Context) error {
	rows, err := r.lookup(ctx, []docstore.Ref{r.gate})
	if err != nil {
		return err
	}
	d := rows[0].Fields
	if d["remote_inflight"] != true || d["kind"] != purgeKind || d["state"] != "running" || d["remote_unit"] != nil {
		return nil
	}
	since := field[time.Time](d, "remote_inflight_at")
	target := field[string](d, "remote_target")
	token := field[string](d, "token")
	if since.IsZero() || r.Clock.Now().Sub(since) < time.Minute || target == "" || token == "" || d["uid"] != r.owner.uid || d["schema_version"] != "legal_hold_deletion_gate.v1" {
		return errUnsupported
	}
	if !r.resolved(ctx, target) {
		return errUnsupported
	}
	return r.fenced(ctx, func(tx *docstore.Tx) error {
		var current doc
		if _, e := tx.Get(r.gate, &current); e != nil {
			return e
		}
		if current["token"] != token || current["remote_target"] != target || current["remote_unit"] != nil || current["remote_inflight"] != true {
			return errSuperseded
		}
		return tx.Update(r.gate, doc{"remote_inflight": false, "remote_target": nil, "state": "failed", "finished_at": r.Clock.Now()})
	})
}

func (r *purgeRun) remoteDelete(ctx context.Context, token, uri string) error {
	if err := r.erase(ctx, token, func(tx *docstore.Tx) error {
		var gate doc
		if _, e := tx.Get(r.gate, &gate); e != nil {
			return e
		}
		if gate["remote_inflight"] == true || !field[time.Time](gate, "expires_at").After(r.Clock.Now()) {
			return errSuperseded
		}
		return tx.Update(r.gate, doc{"remote_inflight": true, "remote_inflight_at": r.Clock.Now(), "remote_target": uri})
	}); err != nil {
		return err
	}
	err := r.deleteObject(ctx, uri)
	if _, known := errors.AsType[*googleapi.Error](err); err != nil && !known && !errors.Is(err, errUnsupported) {
		if !r.resolveUnknown(ctx, uri) {
			return err
		}
	}
	clearErr := r.fenced(ctx, func(tx *docstore.Tx) error {
		if _, e := r.gateOwner(tx, token); e != nil {
			return e
		}
		return tx.Update(r.gate, doc{"remote_inflight": false, "remote_inflight_at": nil, "remote_target": nil})
	})
	return errors.Join(err, clearErr)
}

func (r *purgeRun) resolveUnknown(ctx context.Context, uri string) bool {
	for range 2 {
		attempt, cancel := context.WithTimeout(ctx, 3*time.Second)
		done := r.resolved(attempt, uri)
		cancel()
		if done {
			return true
		}
	}
	return false
}

func (r *purgeRun) eraseReferences(ctx context.Context, token string, rows ...doc) error {
	seen := map[string]bool{}
	for _, row := range rows {
		for _, v := range []any{row["audio_uri"], field[doc](row, "result")["result_uri"], row["uri"]} {
			if !populated(v) {
				continue
			}
			uri, ok := v.(string)
			if !ok {
				return errUnsupported
			}
			if !seen[uri] {
				if err := r.remoteDelete(ctx, token, uri); err != nil {
					return err
				}
				seen[uri] = true
			}
		}
	}
	return nil
}

func (r *purgeRun) archivePage(ctx context.Context, uris []string) error {
	for len(uris) > 0 {
		if err := r.unit(ctx, func(body context.Context, token string) error {
			start := r.Clock.Now()
			for i := range min(10, len(uris)) {
				if i > 0 && r.unitDone(start) {
					break
				}
				if e := r.remoteDelete(body, token, uris[0]); e != nil {
					return e
				}
				uris = uris[1:]
			}
			return nil
		}); err != nil {
			return err
		}
	}
	return nil
}
