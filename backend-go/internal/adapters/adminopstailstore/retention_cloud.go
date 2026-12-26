package adminopstailstore

import (
	"context"
	"encoding/json"
	"errors"
	"strconv"
	"strings"
	"time"

	"google.golang.org/api/googleapi"
	"google.golang.org/api/storage/v1"
)

func cloudError(err error) string {
	if e, ok := errors.AsType[*googleapi.Error](err); ok {
		switch e.Code {
		case 400:
			return "BadRequest"
		case 401:
			return "Unauthorized"
		case 403:
			return "Forbidden"
		case 404:
			return "NotFound"
		case 429:
			return "TooManyRequests"
		case 503:
			return "ServiceUnavailable"
		}
	}
	return "GoogleAPICallError"
}

func (r Retention) listAudio(ctx context.Context, uid, id string) ([]object, int, error) {
	type source struct{ bucket, prefix string }
	suffix := "/" + uid + "/" + id + "/"
	prefixes := []source{{r.Archive, "chunks" + suffix}, {r.Archive, "raw-live" + suffix}}
	if r.Regional != "" && r.Regional != r.Archive && r.Regional != r.Derived {
		prefixes = append(prefixes, source{r.Regional, "raw-live" + suffix}, source{r.Regional, "audio-outbox" + suffix})
	}
	prefixes = append(prefixes, source{r.Archive, "playback" + suffix}, source{r.Recordings, uid + "/" + id + ".wav"})
	if r.Derived != "" {
		for _, name := range []string{"chunks", "audio", "merged", "playback"} {
			prefixes = append(prefixes, source{r.Derived, name + suffix})
		}
	}
	reports := make([]object, 0, len(prefixes))
	total := 0
	for _, s := range prefixes {
		row, n, err := r.listPrefix(ctx, s.bucket, s.prefix)
		if err != nil {
			return nil, 0, err
		}
		reports = append(reports, row)
		total += n
	}
	return reports, total, nil
}

func iso(v string) any {
	if v == "" {
		return nil
	}
	t, err := time.Parse(time.RFC3339Nano, v)
	if err != nil {
		return v
	}
	if t.Nanosecond() != 0 {
		return t.UTC().Format("2006-01-02T15:04:05.000000+00:00")
	}
	return t.UTC().Format("2006-01-02T15:04:05+00:00")
}

func extreme(prev, current string, earliest bool) string {
	if current == "" {
		return prev
	}
	if prev == "" {
		return current
	}
	a, errA := time.Parse(time.RFC3339Nano, prev)
	b, errB := time.Parse(time.RFC3339Nano, current)
	if errA == nil && errB == nil && b.Before(a) == earliest {
		return current
	}
	return prev
}

func (r Retention) listPrefix(ctx context.Context, bucket, prefix string) (object, int, error) {
	var first, last, deleted, expiry string
	var size uint64
	var live, old, soft int
	status := "listed"
	for _, hidden := range []bool{false, true} {
		query := r.Objects.Objects.List(bucket).Prefix(prefix)
		if hidden {
			query.SoftDeleted(true)
		} else {
			query.Versions(true)
		}
		err := query.Pages(ctx, func(page *storage.Objects) error {
			for _, o := range page.Items {
				first, last = extreme(first, o.TimeCreated, true), extreme(last, o.TimeCreated, false)
				size += o.Size
				switch {
				case hidden:
					soft++
					deleted, expiry = extreme(deleted, o.SoftDeleteTime, true), extreme(expiry, o.HardDeleteTime, false)
				case o.TimeDeleted != "":
					old++
				default:
					live++
				}
			}
			return nil
		})
		if err != nil {
			if !hidden {
				return nil, 0, err
			}
			status = "unavailable: " + cloudError(err)
		}
	}
	n := live + old + soft
	row := object{"bucket": bucket, "prefix": prefix, "objects": n, "bytes": size, "earliest_created": iso(first), "latest_created": iso(last), "live": live, "noncurrent": old, "soft_deleted": soft, "soft_delete": status, "soft_deleted_status": nil, "earliest_soft_deleted": iso(deleted), "latest_hard_delete": iso(expiry)}
	if soft > 0 {
		row["soft_deleted_status"] = "pending soft-delete expiry"
	}
	return row, n, nil
}

func durationSeconds(s string) any {
	d, err := time.ParseDuration(s)
	if err != nil {
		return nil
	}
	n := strconv.FormatFloat(d.Seconds(), 'f', -1, 64)
	if !strings.Contains(n, ".") {
		n += ".0"
	}
	return json.Number(n)
}

func (r Retention) backups(ctx context.Context) object {
	failed := func(err error) object {
		return object{"coverage": "unknown", "database": r.Database, "error_type": cloudError(err)}
	}
	dbs := r.Backups.Projects.Databases
	db, err := dbs.Get(r.Database).Context(ctx).Do()
	if err != nil {
		return failed(err)
	}
	schedules, err := dbs.BackupSchedules.List(r.Database).Context(ctx).Do()
	if err != nil {
		return failed(err)
	}
	rows := []object{}
	for _, schedule := range schedules.BackupSchedules {
		recurrence := "daily"
		if schedule.WeeklyRecurrence != nil {
			recurrence = "weekly"
		}
		rows = append(rows, object{"name": schedule.Name, "retention_seconds": durationSeconds(schedule.Retention), "recurrence": recurrence})
	}
	return object{"coverage": "known", "database": r.Database, "pitr_enablement": db.PointInTimeRecoveryEnablement, "version_retention_seconds": durationSeconds(db.VersionRetentionPeriod), "earliest_version_time": iso(db.EarliestVersionTime), "backup_schedules": rows}
}
