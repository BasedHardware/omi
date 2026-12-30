package sessionstore

import (
	"context"
	"errors"
	"time"
)

// AudioCounts counts distinct sessions and owners within a bucket.
type AudioCounts struct {
	Sessions int `json:"sessions"`
	Pieces   int `json:"pieces"`
	People   int `json:"people"`
}

// AudioReport separates missing obligations from already marked pieces.
type AudioReport struct {
	Total   AudioCounts             `json:"total"`
	Publish map[string]*AudioCounts `json:"publish_day"`
	Expiry  map[string]*AudioCounts `json:"expiry_day"`
	Marked  map[string]int          `json:"marked_pieces_by_expiry_day"`
	Skipped map[string]int          `json:"skipped_pieces"`
	Next    time.Time               `json:"next"`
	Pieces  int                     `json:"pieces_read"`
	Rows    int64                   `json:"rows_read"`
	Changed int                     `json:"changed"`
}

func audioCutover() time.Time { return time.Date(2027, 1, 11, 18, 0, 0, 0, time.UTC) }

func oldestAudio(at time.Time) time.Time {
	if at.Before(audioCutover()) {
		return at.Add(-14 * 24 * time.Hour)
	}
	return at.Add(-7 * 24 * time.Hour)
}

func audioExpiry(written time.Time) time.Time {
	expiry := written.Add(14 * 24 * time.Hour)
	if expiry.Before(audioCutover()) {
		return expiry
	}
	if seven := written.Add(7 * 24 * time.Hour); seven.After(audioCutover()) {
		return seven
	}
	return audioCutover()
}

// Start initializes the counts at the first requested in-range timestamp.
func (a *AudioRepair) Start(now, from time.Time) {
	a.sessions = make(map[[2]string]uint32)
	a.owners = make(map[string]uint32)
	a.Report = AudioReport{Next: oldestAudio(now), Publish: make(map[string]*AudioCounts), Expiry: make(map[string]*AudioCounts), Marked: make(map[string]int), Skipped: make(map[string]int)}
	if from.After(a.Report.Next) {
		a.Report.Next = from.UTC()
	}
	for i := range 14 {
		a.Report.Publish[now.AddDate(0, 0, -i).Format(time.DateOnly)] = &AudioCounts{}
	}
}

// Read inspects one half-open window. A split does not advance the
// checkpoint or count its prefix twice. Never drop an unsplittable tie.
func (a *AudioRepair) Read(ctx context.Context, now, before time.Time, width time.Duration, apply bool) error {
	lo := a.Report.Next
	a.end = lo.Add(width)
	if n := len(a.splits); n > 0 {
		a.end, a.splits = a.splits[n-1], a.splits[:n-1]
	} else if a.end.After(now) {
		a.end = now
	}
	pieces, err := a.window(ctx, lo, a.end)
	if err != nil {
		return err
	}
	a.Report.Pieces += len(pieces)
	if len(pieces) > 50000 {
		if pieces[0].written.Equal(pieces[len(pieces)-1].written) {
			return errors.New("too many simultaneous copies")
		}
		mid := lo.Add(a.end.Sub(lo) / 2).Truncate(time.Microsecond)
		a.splits = append(a.splits, a.end, mid)
		return nil
	}
	for _, p := range pieces {
		a.count(p, now, before, apply)
	}
	if len(a.pending) == 0 {
		a.Report.Next = a.end
	}
	return nil
}

// One bit per bucket per exact key: total, 14 publish days and up to 15
// expiry days. No per-piece key survives the current write window.
func (a *AudioRepair) count(p audioPiece, now, before time.Time, apply bool) {
	r := &a.Report
	expiry := audioExpiry(p.written.UTC())
	day := expiry.Format(time.DateOnly)
	if p.skip == "" || p.skip == "marked" {
		switch {
		case !expiry.After(now):
			p.skip = "expired"
		case !before.IsZero() && !expiry.Before(before):
			p.skip = "after_cutoff"
		case p.skip == "marked":
			r.Marked[day]++
		}
	}
	if p.skip != "" {
		r.Skipped[p.skip]++
		return
	}
	if r.Expiry[day] == nil {
		r.Expiry[day] = &AudioCounts{}
	}
	key := [2]string{p.uid, p.id}
	sessions, owners := a.sessions[key], a.owners[p.uid]
	if apply && sessions == 0 {
		a.pending = append(a.pending, p)
	}
	add := func(bucket *AudioCounts, bit uint32) {
		if sessions&bit == 0 {
			bucket.Sessions++
		}
		if owners&bit == 0 {
			bucket.People++
		}
		bucket.Pieces++
		sessions |= bit
		owners |= bit
	}
	add(&r.Total, 1)
	today := now.Truncate(24 * time.Hour)
	if pub := r.Publish[p.published.UTC().Format(time.DateOnly)]; pub != nil {
		add(pub, 2<<(today.Sub(p.published.Truncate(24*time.Hour))/(24*time.Hour)))
	}
	add(r.Expiry[day], 1<<(15+expiry.Sub(today)/(24*time.Hour)))
	a.sessions[key], a.owners[p.uid] = sessions, owners
}

// Remaining is the number of candidates yet to recheck in this window.
func (a *AudioRepair) Remaining() int { return len(a.pending) }
