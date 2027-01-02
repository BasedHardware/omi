package sessionstore

import (
	"cmp"
	"context"
	"encoding/json"
	"errors"
	"strings"
)

// AudioPlanCheck exposes only known index names and the bounded output estimate.
type AudioPlanCheck struct {
	Step  string `json:"step"`
	Index string `json:"index"`
	Rows  int64  `json:"estimated_rows"`
	OK    bool   `json:"ok"`
}

type audioNode struct {
	Type  string      `json:"Node Type"`
	Index string      `json:"Index Name"`
	Cond  string      `json:"Index Cond"`
	Rows  int64       `json:"Plan Rows"`
	Plans []audioNode `json:"Plans"`
}

// session_audio_age_cover replaces session_audio_age. Until a later migration drops the old one,
// PostgreSQL may choose either: the query's predicate implies both.
func isAudioAge(index string) bool {
	return index == "session_audio_age_cover" || index == "session_audio_age"
}

func (p audioNode) check(index string) (found string, safe bool) {
	if p.Index == index || isAudioAge(p.Index) && isAudioAge(index) {
		found = p.Index
	}
	safe = p.Type != "Sort" && p.Type != "Seq Scan" && p.Type != "Bitmap Heap Scan" &&
		(p.Index == "" || isAudioAge(p.Index) || p.Index == "sessions_pkey" || p.Index == "session_chunks_pkey" || p.Index == "session_audio_retry" ||
			p.Index == "session_owner_privacy_pkey" || p.Index == "session_privacy_purges_pkey" || p.Index == "session_record_retention_pkey")
	if isAudioAge(p.Index) {
		safe = safe && strings.Contains(p.Cond, ">= $1") && strings.Contains(p.Cond, "< $2")
	}
	for _, child := range p.Plans {
		hit, ok := child.check(index)
		found = cmp.Or(found, hit)
		safe = safe && ok
	}
	return found, safe
}

// CheckPlans runs before any data access, using the same session settings
// and generic parameter plans as the walk and writes.
func (a *AudioRepair) CheckPlans(ctx context.Context, apply, undo bool, emit func(AudioPlanCheck) error) error {
	type query struct {
		step, index, sql string
	}
	checks := []query{{"inventory", "session_audio_age_cover", audioWindowSQL}}
	if apply {
		checks = append(checks, query{"lock", "sessions_pkey", audioLockSQL}, query{"mark", "session_chunks_pkey", audioMarkSQL})
	}
	if undo {
		checks = []query{{"undo", "session_audio_retry", audioUndoSQL}}
	}
	for _, q := range checks {
		// Leave the parameter types to PostgreSQL, just as in the prepared statement.
		result, err := a.Conn.PgConn().Exec(ctx, "EXPLAIN (GENERIC_PLAN, FORMAT JSON) "+q.sql).ReadAll()
		if err != nil || len(result) != 1 || len(result[0].Rows) != 1 {
			return errors.New("audio plan unavailable")
		}
		raw := result[0].Rows[0][0]
		var plan []struct {
			Plan audioNode `json:"Plan"`
		}
		if err := json.Unmarshal(raw, &plan); err != nil || len(plan) != 1 {
			return errors.New("missing audio plan")
		}
		root := plan[0].Plan
		found, safe := root.check(q.index)
		check := AudioPlanCheck{Step: q.step, Rows: root.Rows, Index: found, OK: found != "" && safe && root.Rows < 100000}
		if err := emit(check); err != nil {
			return err
		}
		if !check.OK {
			return errors.New("unsafe audio plan")
		}
	}
	return nil
}
