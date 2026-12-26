package syncstore

import (
	"errors"
	"math"
	"strconv"
	"strings"
	"time"
)

// End returns the conversation only when the session write requires ledger measurement.
func (s Store[R, T]) End(tx T, owner, id string, marker map[string]any) (bool, string, error) {
	ref, err := s.doc("users", owner, "recording_sessions", id)
	if err != nil {
		return false, "", err
	}
	var session struct {
		UID          string         `firestore:"uid"`
		Conversation string         `firestore:"conversation_id"`
		End          map[string]any `firestore:"capture_end"`
	}
	ok, err := tx.Get(ref, &session)
	if err != nil || !ok || session.UID != owner {
		return false, "", err
	}
	next, err := newer(session.End, marker)
	if err != nil || len(next) == 0 {
		return true, "", err
	}
	return true, session.Conversation, tx.Update(ref, map[string]any{"capture_end": next})
}

func previousNumber(raw any) (float64, error) {
	switch v := raw.(type) {
	case nil:
		return 0, nil
	case bool:
		if v {
			return 1, nil
		}
		return 0, nil
	case int64:
		return float64(v), nil
	case float64:
		return v, nil
	case string:
		if v == "" {
			return 0, nil
		}
		return strconv.ParseFloat(strings.TrimSpace(v), 64)
	default:
		return 0, errors.New("invalid capture marker")
	}
}

func newer(old, marker map[string]any) (map[string]any, error) {
	before, err := previousNumber(old["end_decided_at"])
	if err != nil {
		return nil, err
	}
	after, ok := marker["end_decided_at"].(float64)
	if !ok || after < before {
		return map[string]any{}, nil
	}
	if after != before {
		return marker, nil
	}
	previous, err := previousNumber(old["pending_wals"])
	pending, valid := marker["pending_wals"].(int64)
	if err != nil || !valid || int64(previous) <= pending {
		return nil, err
	}
	old["pending_wals"] = pending
	return old, nil
}

func epoch(raw any) (float64, bool) {
	switch v := raw.(type) {
	case time.Time:
		return float64(v.UnixMicro()) / 1e6, true
	case float64:
		return v, !math.IsNaN(v) && !math.IsInf(v, 0)
	case int64:
		return float64(v), true
	default:
		return 0, false
	}
}

// RecordEnd updates an admitted capture without advancing its pipeline stage.
func (s Store[R, T]) RecordEnd(tx T, owner, id string, marker map[string]any, now float64) error {
	ref, err := s.doc("users", owner, "pipeline_ledger", id)
	if err != nil {
		return err
	}
	var row map[string]any
	ok, err := tx.Get(ref, &row)
	if err != nil || !ok || len(row) == 0 {
		return err
	}
	at, ok := epoch(marker["end_at"])
	if !ok {
		return nil
	}
	kind, kindOK := marker["end_type"].(string)
	if !kindOK {
		return errors.New("invalid end type")
	}
	current, hasType := row["end_type"].(string)
	if !hasType || current == "" {
		current = "unknown"
	}
	if before, valid := epoch(row["end_at"]); valid {
		rank := map[string]int{"silence_backstop": 1, "jev_initiated": 2, "user_initiated": 3}
		if rank[kind] < rank[current] && at <= before+1 || kind == current && math.Abs(at-before) < 1 {
			return nil
		}
	}
	row["end_type"] = kind
	row["end_at"] = at
	row["end_observed_at"] = marker["end_observed_at"]
	row["updated_at"] = now
	if speech, valid := epoch(marker["last_speech_at"]); valid {
		row["last_speech_at"] = speech
	}
	return tx.Set(ref, row)
}
