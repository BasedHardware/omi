package reviewstore

import (
	"bytes"
	"compress/zlib"
	"context"
	"encoding/hex"
	"encoding/json"
	"io"
	"strconv"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/review"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// OpenLoops reads the day the daily pass completed, falling back only when its
// document is absent (backend/utils/open_loops/service.py:106-135).
func (s *Store) OpenLoops(ctx context.Context, call apix.Call, zone *time.Location) ([]review.Card, error) {
	uid := call.Tenant()
	now := s.clock.Now()
	results := []review.Card{}
	err := s.docs.FencedRead(ctx, call, uid, func(tx *docstore.Tx) error {
		location, zoneErr := ownerZone(tx, uid, zone)
		if zoneErr != nil {
			return zoneErr
		}
		day := now.In(location)
		if day.Hour() < 12 || (s.completedDay != nil && s.completedDay(uid)) {
			day = day.AddDate(0, 0, -1)
		}
		for offset := 0; offset <= 1; offset++ {
			key := day.AddDate(0, 0, -offset).Format(time.DateOnly)
			ref, err := docstore.Doc("users", uid, "open_loop_cards", key)
			if err != nil {
				return err
			}
			var stored map[string]any
			if _, getErr := tx.Get(ref, &stored); getErr != nil {
				return getErr
			}
			if len(stored) != 0 {
				results, err = pendingCards(s.decodeCards(uid, stored["data"]), key)
				return err
			}
		}
		return nil
	})
	return results, err
}

func ownerZone(tx *docstore.Tx, uid string, zone *time.Location) (*time.Location, error) {
	if zone != nil {
		return zone, nil
	}
	root, err := docstore.Doc("users", uid)
	if err != nil {
		return nil, err
	}
	var profile map[string]any
	if _, readErr := tx.Get(root, &profile); readErr != nil {
		return nil, readErr
	}
	if parsed := review.ParseZone(cardString(profile["time_zone"])); parsed != nil {
		return parsed, nil
	}
	return time.UTC, nil
}

func (s *Store) decodeCards(uid string, value any) []any {
	switch raw := value.(type) {
	case []any:
		return raw
	case string:
		plain, err := s.codec.Open(uid, raw)
		if err != nil {
			return nil
		}
		compressed, err := hex.DecodeString(string(plain))
		if err != nil {
			return nil
		}
		reader, err := zlib.NewReader(bytes.NewReader(compressed))
		if err != nil {
			return nil
		}
		const maxDecoded = 8 << 20
		jsonBytes, err := io.ReadAll(io.LimitReader(reader, maxDecoded+1))
		if closeErr := reader.Close(); err != nil || closeErr != nil || len(jsonBytes) > maxDecoded {
			return nil
		}
		var rows []any
		decoder := json.NewDecoder(bytes.NewReader(jsonBytes))
		decoder.UseNumber()
		if decoder.Decode(&rows) != nil || decoder.Decode(new(any)) != io.EOF {
			return nil
		}
		return rows
	default:
		return nil
	}
}

func pendingCards(rows []any, day string) ([]review.Card, error) {
	cards := []review.Card{}
	pending := 0
	for _, value := range rows {
		row, ok := value.(map[string]any)
		if !ok {
			return nil, review.MalformedProjection()
		}
		if row["state"] != "pending" || pending >= 3 {
			continue
		}
		pending++
		id := cardString(row["id"])
		question := cardString(row["question"])
		if id != "" && question != "" {
			cards = append(cards, review.Card{ID: id, Date: day, Question: question, ContextLine: cardString(row["context_line"])})
		}
	}
	return cards, nil
}

func cardString(value any) string {
	switch v := value.(type) {
	case string:
		return v
	case bool:
		if v {
			return "True"
		}
	case int64:
		if v != 0 {
			return strconv.FormatInt(v, 10)
		}
	case json.Number:
		if n, err := v.Float64(); err == nil && n != 0 {
			return string(v)
		}
	}
	return ""
}
