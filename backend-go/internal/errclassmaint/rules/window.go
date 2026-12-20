// Package rules evaluates a bounded error-class window against hourly history.
package rules

import (
	"maps"
	"slices"
	"strconv"
	"time"
)

const (
	// ViewLag excludes the unmaterialized tail of Cloud Logging.
	ViewLag = 20 * time.Minute
	// Window is the interval evaluated each tick.
	Window = time.Hour
	// KeepBuckets is the maximum age and number of hourly observations per class.
	KeepBuckets = 168
)

// WindowBounds returns the inclusive Cloud Logging time bounds.
func WindowBounds(now time.Time) (start, end time.Time) {
	end = now.UTC().Add(-ViewLag)
	return end.Add(-Window), end
}

// Observation is one stitched entry with its sanitized class and source.
type Observation struct {
	Fingerprint string
	Label       string
	Level       string
	Service     string
	Timestamp   string
}

// Record has the same JSON fields as the Python Redis hash value.
type Record struct {
	FirstSeen int64         `json:"first_seen"`
	Label     string        `json:"label"`
	Level     string        `json:"level"`
	Buckets   map[int64]int `json:"buckets"`
}

// Baseline is the existing history and live dedupe flags for this window's classes.
type Baseline struct {
	Records map[string]Record
	Alerted map[string]bool
}

// Alert is the sanitized firing record emitted by the evaluator.
type Alert struct {
	Fingerprint string   `json:"fingerprint"`
	Label       string   `json:"label"`
	Count       int      `json:"count"`
	Mean        *float64 `json:"baseline_mean"`
	Disposition string   `json:"disposition"`
	Service     string   `json:"service"`
	FirstSeen   int64    `json:"first_seen"`
}

// Result contains the replacement records for observed classes and the fresh firings.
type Result struct {
	Records map[string]Record `json:"records"`
	Fired   []Alert           `json:"fired"`
}

type counted struct {
	Observation
	count   int
	buckets map[int64]int
}

func epochHour(t time.Time) int64 { return t.Truncate(time.Hour).Unix() / 3600 }

func bucketOf(timestamp string, fallback int64) int64 {
	for _, layout := range []string{time.RFC3339Nano, "2006-01-02T15:04:05.999999999", "2006-01-02 15:04:05.999999999", "2006-01-02"} {
		if t, err := time.Parse(layout, timestamp); err == nil {
			// Python truncates fractional seconds before dividing by the hour.
			if t.Unix() < 0 && t.Nanosecond() != 0 {
				t = t.Add(time.Second)
			}
			return epochHour(t)
		}
	}
	return fallback
}

// Evaluate mirrors evaluate_window after traceback stitching and fingerprinting.
// Unobserved records are left untouched. Inputs are never mutated.
func Evaluate(entries []Observation, baseline Baseline, now time.Time) Result {
	known := make(map[string]*counted)
	var ordered []*counted
	bucket := epochHour(now)
	for _, entry := range entries {
		c := known[entry.Fingerprint]
		if c == nil {
			c = &counted{Observation: entry, buckets: make(map[int64]int)}
			known[entry.Fingerprint] = c
			ordered = append(ordered, c)
		}
		c.Label, c.Level = entry.Label, entry.Level
		c.count++
		c.buckets[bucketOf(entry.Timestamp, bucket)]++
	}
	slices.SortStableFunc(ordered, func(a, b *counted) int { return b.count - a.count })

	start, _ := WindowBounds(now)
	result := Result{Records: make(map[string]Record, len(known)), Fired: []Alert{}}
	for _, c := range ordered {
		record, exists := baseline.Records[c.Fingerprint]
		record = merge(record, exists, c, now)
		result.Records[c.Fingerprint] = record
		mean, prior := baselineMean(record.Buckets, epochHour(start))
		if alert, ok := c.alert(record, now.Unix(), mean, prior); ok && !baseline.Alerted[c.Fingerprint] {
			result.Fired = append(result.Fired, alert)
		}
	}
	return result
}

func merge(record Record, exists bool, c *counted, now time.Time) Record {
	if !exists {
		record.FirstSeen = now.Unix()
	}
	record.Label, record.Level = c.Label, c.Level
	buckets := make(map[int64]int)
	for bucket, count := range record.Buckets {
		if bucket > epochHour(now)-KeepBuckets {
			buckets[bucket] = count
		}
	}
	for bucket, count := range c.buckets {
		buckets[bucket] = max(buckets[bucket], count)
	}
	if excess := len(buckets) - KeepBuckets; excess > 0 {
		oldest := slices.Sorted(maps.Keys(buckets))
		for _, bucket := range oldest[:excess] {
			delete(buckets, bucket)
		}
	}
	record.Buckets = buckets
	return record
}

func baselineMean(buckets map[int64]int, before int64) (float64, bool) {
	first := before
	var total int
	for bucket, count := range buckets {
		if bucket < before {
			first = min(first, bucket)
			total += count
		}
	}
	if first == before {
		return 0, false
	}
	return float64(total) / float64(min(before-first, KeepBuckets)), true
}

func (c *counted) alert(record Record, now int64, mean float64, prior bool) (Alert, bool) {
	newThreshold, surgeThreshold := 20, 50
	switch c.Level {
	case "WARNING":
		newThreshold, surgeThreshold = 40, 100
	case "INFO", "DEBUG":
		return Alert{}, false
	}
	var disposition string
	switch {
	case !prior && c.count >= newThreshold:
		disposition = "new"
	case prior && c.count >= surgeThreshold && float64(c.count) >= 5*mean:
		disposition = "surge"
	default:
		return Alert{}, false
	}
	alert := Alert{
		Fingerprint: c.Fingerprint, Label: c.Label, Count: c.count, Disposition: disposition,
		Service: c.Service, FirstSeen: record.FirstSeen,
	}
	if alert.FirstSeen == 0 {
		alert.FirstSeen = now
	}
	if prior {
		// Fixed-point formatting rounds the original float like Python round(mean, 2).
		if rounded, err := strconv.ParseFloat(strconv.FormatFloat(mean, 'f', 2, 64), 64); err == nil {
			mean = rounded
		}
		alert.Mean = &mean
	}
	return alert, true
}
