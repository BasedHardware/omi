package integrationsstore

import (
	"context"
	"crypto/rand"
	"encoding/json"
	"errors"
	"math/big"
	"slices"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pyvalue"
)

type phoneLine struct {
	address      string
	users, daily int64
}

func lineLimit(row map[string]any, key string, fallback int64) int64 {
	raw, exists := row[key]
	if !exists {
		return fallback
	}
	n, ok := raw.(json.Number)
	if !ok {
		return -1
	}
	value, err := n.Int64()
	if err != nil {
		return -1
	}
	return value
}

func parseLines(raw any, now time.Time) []phoneLine {
	rows, ok := raw.([]any)
	if !ok {
		return nil
	}
	seen := map[string]bool{}
	lines := make([]phoneLine, 0, len(rows))
	for _, item := range rows {
		row, valid := item.(map[string]any)
		if !valid {
			return nil
		}
		if row["enabled"] == false {
			continue
		}
		line, valid := parseLine(row, now)
		if !valid || seen[line.address] {
			return nil
		}
		seen[line.address] = true
		lines = append(lines, line)
	}
	return lines
}

func parseLine(row map[string]any, now time.Time) (phoneLine, bool) {
	if enabled, exists := row["enabled"]; exists && enabled != true {
		return phoneLine{}, false
	}
	address, ok := row["address"].(string)
	address = strings.TrimSpace(address)
	if !ok || address == "" || strings.Contains(address, "/") {
		return phoneLine{}, false
	}
	line := phoneLine{address, lineLimit(row, "max_users", 400), lineLimit(row, "new_per_day", 40)}
	if line.users < 0 || line.daily < 0 {
		return phoneLine{}, false
	}
	if date, exists := row["started"]; exists {
		value, isString := date.(string)
		start, err := time.Parse(time.DateOnly, value)
		if !isString || err != nil {
			return phoneLine{}, false
		}
		if now.Before(start) {
			line.daily = 0
		} else {
			line.daily = min(line.daily, 10*(int64(now.Sub(start)/(7*24*time.Hour))+1))
		}
	}
	return line, true
}

type candidate struct {
	line        phoneLine
	ref         docstore.Ref
	row, starts map[string]any
	room        float64
}

func (l phoneLine) evaluate(tx *docstore.Tx, ch, who string, now time.Time) (candidate, error) {
	ref, err := docstore.Doc("channel_capacity", ch, "lines", l.address)
	if err != nil {
		return candidate{}, err
	}
	c := candidate{line: l, ref: ref, row: map[string]any{}, starts: map[string]any{}}
	if _, err = tx.Get(ref, &c.row); err != nil {
		return c, err
	}
	pending, others, startErr := c.liveStarts(who, now)
	if startErr != nil {
		return c, startErr
	}
	if l.daily > 0 && l.users > 0 {
		var users int64
		if v, exists := c.row["users"]; exists {
			count := integer(v)
			if count == nil {
				return c, errors.New("invalid messaging line count")
			}
			users = *count
		}
		c.room = min(float64(l.daily-others)/float64(l.daily), float64(l.users-users-pending)/float64(l.users))
	}
	return c, nil
}

func (s *Store) assign(ctx context.Context, call apix.Call, ch string, lines []phoneLine, now time.Time) (string, error) {
	owner := call.Tenant()
	placement, err := docstore.Doc("users", owner, "channel_lines", ch)
	if err != nil {
		return "", err
	}
	who := messagingKey(owner)
	for i := len(lines) - 1; i > 0; i-- {
		j, randErr := rand.Int(rand.Reader, big.NewInt(int64(i+1)))
		if randErr != nil {
			return "", randErr
		}
		lines[i], lines[j.Int64()] = lines[j.Int64()], lines[i]
	}
	for sample := range slices.Chunk(lines, 8) {
		var address string
		err = s.docs.Fenced(ctx, call, owner, func(tx *docstore.Tx) error {
			var assignErr error
			address, assignErr = assignSample(tx, placement, lines, sample, ch, who, now)
			return assignErr
		})
		if err != nil || address != "" {
			return address, err
		}
	}
	return "", nil
}

func chooseLine(tx *docstore.Tx, lines []phoneLine, ch, who, current string, now time.Time) (candidate, error) {
	var chosen candidate
	for _, line := range lines {
		c, err := line.evaluate(tx, ch, who, now)
		if err != nil {
			return candidate{}, err
		}
		if c.line.address == current && c.starts[who] != nil {
			c.room = 2
		}
		if c.room > chosen.room {
			chosen = c
		}
	}
	return chosen, nil
}

func (c candidate) liveStarts(who string, now time.Time) (int64, int64, error) {
	starts, ok := c.row["starts"].(map[string]any)
	if !ok && pyvalue.Truthy(c.row["starts"]) {
		return 0, 0, errors.New("invalid messaging line starts")
	}
	pending, others := int64(0), int64(0)
	for id, raw := range starts {
		entry, isMap := raw.(map[string]any)
		at, valid := entry["at"].(time.Time)
		if !isMap || !valid {
			return 0, 0, errors.New("invalid messaging start time")
		}
		linked := pyvalue.Truthy(entry["linked"])
		hold := proofLife
		if linked {
			hold = 24 * time.Hour
		}
		if now.Sub(at) >= hold {
			continue
		}
		c.starts[id] = entry
		if id != who {
			others++
			if !linked {
				pending++
			}
		}
	}

	return pending, others, nil
}

func assignSample(tx *docstore.Tx, placement docstore.Ref, lines, sample []phoneLine, ch, who string, now time.Time) (string, error) {

	var placed map[string]any
	if _, readErr := tx.Get(placement, &placed); readErr != nil {
		return "", readErr
	}
	current, hasAddress := placed["address"].(string)
	options := sample
	if hasAddress {
		lineIndex := slices.IndexFunc(lines, func(l phoneLine) bool { return l.address == current })
		if lineIndex >= 0 {
			if pyvalue.Truthy(placed["linked"]) {
				return current, nil
			}
			if !slices.Contains(sample, lines[lineIndex]) {
				options = append(options, lines[lineIndex])
			}
		}
	}
	chosen, selectionErr := chooseLine(tx, options, ch, who, current, now)
	if selectionErr != nil || chosen.line.address == "" {
		return "", selectionErr
	}
	address := chosen.line.address
	chosen.starts[who] = map[string]any{"at": now, "linked": false}
	chosen.row["starts"] = chosen.starts
	if setErr := tx.Set(chosen.ref, chosen.row); setErr != nil {
		return "", setErr
	}
	return address, tx.Set(placement, map[string]any{"address": address, "linked": false, "updated_at": now})
}
