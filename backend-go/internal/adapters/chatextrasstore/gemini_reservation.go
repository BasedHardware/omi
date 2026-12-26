package chatextrasstore

import (
	"context"
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"maps"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/chatextras"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

type evidence struct {
	Success float64 `json:"success_at"`
	Start   float64 `json:"failure_start"`
	Failure float64 `json:"failure_at"`
	Count   int     `json:"failure_count"`
}

func (e evidence) state(now float64, other evidence) string {
	sustained := e.Count >= 4 && e.Start > e.Success && e.Failure-e.Start >= 1800 && now >= e.Failure && now-e.Failure <= 900
	if sustained && other.Success > e.Start && now >= other.Success && now-other.Success <= 900 {
		return "inactive"
	}
	if e.Success != 0 && now >= e.Success && now-e.Success <= 86400 {
		return "active"
	}
	return "unknown"
}

type orders struct {
	Evidence map[string]evidence `json:"evidence"`
	States   map[string]string   `json:"states"`
	Leases   map[string]float64  `json:"leases"`
	Requests map[string]float64  `json:"probe_requests"`
	Since    map[string]float64  `json:"unknown_shared_since"`
}

func (o orders) advance(now float64) orders {
	a, b := chatextras.Flash, chatextras.Flash38
	next := orders{Evidence: map[string]evidence{a: o.Evidence[a], b: o.Evidence[b]}, States: map[string]string{a: o.Evidence[a].state(now, o.Evidence[b]), b: o.Evidence[b].state(now, o.Evidence[a])}, Leases: map[string]float64{}, Requests: map[string]float64{}, Since: map[string]float64{}}
	for _, m := range []string{a, b} {
		if at, ok := o.Leases[m]; ok {
			next.Leases[m] = at
		}
		if at := o.Requests[m]; at > now && (next.Evidence[m].Success <= 0 || next.Evidence[m].Success > now || now-next.Evidence[m].Success > 900) {
			next.Requests[m] = at
		}
	}
	if start, ok := o.Since[b]; ok && start >= 0 && start <= now && next.States[b] == "unknown" {
		next.Since[b] = start
	}
	return next
}

func (s GeminiStore) orderKey() string {
	location := s.TargetLocation
	if location == "" {
		location = "us"
	}
	addresses := `[["gemini-2.5-flash", "flash-5-gsu", "us-central1"], ["gemini-3.8-flash", "flash-5-gsu", ` + strconv.Quote(location) + `]]`
	digest := sha256.Sum256([]byte(addresses))
	return fmt.Sprintf("vertex-reservations:v1:%s:%x", s.Project, digest[:8])
}

// OrderMoved refreshes shared observations. The operator pin suppresses discovery probes.
func (s GeminiStore) OrderMoved(ctx context.Context, c apix.Call) bool {
	key := s.orderKey()
	deadline, cancel := context.WithTimeout(ctx, 300*time.Millisecond)
	defer cancel()
	for range 3 {
		if c.Err() != nil {
			return false
		}
		raw, _, err := s.Redis.Get(deadline, key)
		if err != nil {
			return false
		}
		var before orders
		if raw != "" && json.Unmarshal([]byte(raw), &before) != nil {
			return false
		}
		now, err := s.Redis.Do(deadline, "TIME")
		if err != nil || len(now.Items) != 2 {
			return false
		}
		sec, e1 := strconv.ParseFloat(now.Items[0].Str, 64)
		micro, e2 := strconv.ParseFloat(now.Items[1].Str, 64)
		if e1 != nil || e2 != nil {
			return false
		}
		next := before.advance(sec + micro/1e6)
		if !before.equal(next) && !s.saveOrders(deadline, key, raw, next) {
			continue
		}
		current := next.States[chatextras.Flash]
		return current == "inactive" || current != "active" && next.States[chatextras.Flash38] == "active"
	}
	return false
}

func (s GeminiStore) saveOrders(ctx context.Context, key, raw string, next orders) bool {
	encoded, err := json.Marshal(next)
	if err != nil {
		return false
	}
	wire := strings.NewReplacer(",", ", ", ":", ": ").Replace(string(encoded))
	const script = `if (redis.call("GET",KEYS[1]) or "") ~= ARGV[1] then return 0 end
 redis.call("SET",KEYS[1],ARGV[2],"EX",172800)
 return 1`
	value, err := s.Redis.Do(ctx, "EVAL", script, "1", key, raw, wire)
	return err == nil && value.Int == 1
}

func (o orders) equal(n orders) bool {
	return maps.Equal(o.Evidence, n.Evidence) && maps.Equal(o.States, n.States) && maps.Equal(o.Leases, n.Leases) && maps.Equal(o.Requests, n.Requests) && maps.Equal(o.Since, n.Since)
}
