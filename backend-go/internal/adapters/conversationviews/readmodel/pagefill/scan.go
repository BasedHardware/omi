package pagefill

import (
	"maps"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
)

// data is document_data_with_revision: the stored fields plus the revision as updated_at.
func data(s readmodel.Stored) map[string]any {
	out := make(map[string]any, len(s.Fields)+1)
	maps.Copy(out, s.Fields)
	if !s.UpdateTime.IsZero() {
		out["updated_at"] = s.UpdateTime
	}
	return out
}

// position is a row's ordering key, or false when created_at is not a timestamp
// (encode_cursor then fails and Python omits the cursor).
func position(s readmodel.Stored) (readmodel.Position, bool) {
	stamp, ok := s.Fields["created_at"].(time.Time)
	return readmodel.Position{CreatedAt: stamp, ID: s.ID}, ok
}

func (f *filler) cursor(s *readmodel.Stored, branch string) string {
	if s == nil {
		return ""
	}
	if p, ok := position(*s); ok {
		return f.mint(p, branch)
	}
	return ""
}

// read is _collect_visible_conversation_page for offset 0 or a cursor: the page totals Python
// reports in cursor_page, and how many visible rows the page holds.
func (f *filler) read(branch string, limit int, cur *readmodel.Position, cutoff *time.Time, before int) (readmodel.Checkpoint, int, error) {
	q := base(f.r, branch, cutoff)
	q.Limit = limit
	p := &pageFill{f: f, base: q, limit: limit, branch: branch, before: before}
	switch {
	case cur != nil:
		q.After = cur
	case f.r.IncludeDiscarded:
		a := &archiveScan{f: f, base: q, limit: limit, branch: branch, before: before}
		return a.page()
	case branch == branchTail:
		q.At = cutoff
	}
	if err := p.run(q); err != nil {
		return readmodel.Checkpoint{}, 0, err
	}
	return readmodel.Checkpoint{
		StorageRows: p.consumed,
		HasMore:     p.hasMore,
		HiddenRows:  p.skipped,
		NextCursor:  f.cursor(p.last, branch),
	}, p.rows, nil
}

// consume is the on_prepared callback path: check, prepare, check, record the checkpoint. It
// reports false for a row prepare leaves out; the page is filled past it.
func (f *filler) consume(s readmodel.Stored, storageRows, hidden int, branch string, before int) (bool, error) {
	if err := f.check(); err != nil {
		return false, err
	}
	row, ok, err := f.prepare(s)
	if err != nil {
		// A fact read inside preparation (C3, C13) returns readmodel.ErrBudgetExhausted when it
		// overspends this budget, where Python raises ListReadBudgetExhausted.
		return false, f.raised(err)
	}
	if err := f.check(); err != nil {
		return false, err
	}
	checkpoint := readmodel.Checkpoint{
		StorageRows: storageRows + before,
		HasMore:     true,
		HiddenRows:  hidden,
		NextCursor:  f.cursor(&s, branch),
		Branch:      branch,
	}
	f.scanned = &checkpoint
	if ok {
		f.rows = append(f.rows, row)
		f.checkpoints = append(f.checkpoints, checkpoint)
	}
	return ok, nil
}

// after is a start_after position at a row, which must have a timestamp created_at. Python can
// resume after any ordering value; such a row is not served here.
func after(s *readmodel.Stored) (*readmodel.Position, error) {
	p, ok := position(*s)
	if !ok {
		return nil, ErrRefillNotTimestamp
	}
	return &p, nil
}

// archiveScan is the include_discarded scan without a cursor: it counts visible rows only, has
// no hidden cap, and Python streams it with no limit. Here each window asks for the rows the page
// still needs, so no window reads past the row where Python's scan stops.
type archiveScan struct {
	f      *filler
	base   readmodel.Query
	limit  int
	branch string
	before int

	count, leftOut   int
	last             *readmodel.Stored
	hasMore, pending bool
}

func (a *archiveScan) page() (readmodel.Checkpoint, int, error) {
	if err := a.scan(); err != nil {
		if !isExhausted(err) {
			return readmodel.Checkpoint{}, 0, err
		}
		a.hasMore = a.count > 0 || a.leftOut > 0 || a.pending
	}
	return readmodel.Checkpoint{StorageRows: a.count + a.leftOut, HasMore: a.hasMore, NextCursor: a.f.cursor(a.last, a.branch)}, a.count, nil
}

func (a *archiveScan) scan() error {
	for first := true; ; first = false {
		q := a.base
		q.Limit = a.limit - a.count
		if a.last != nil {
			var err error
			if q.After, err = after(a.last); err != nil {
				return err
			}
		}
		done := false
		fetched, err := a.f.window(q, first, func(s *readmodel.Stored) (bool, error) {
			var stepErr error
			done, stepErr = a.row(s)
			return done, stepErr
		})
		if err != nil {
			return err
		}
		if done {
			a.hasMore = true
			return nil
		}
		if fetched < q.Limit {
			return nil
		}
	}
}

// row is one row of the archive scan; it reports whether the page is full.
func (a *archiveScan) row(s *readmodel.Stored) (bool, error) {
	f := a.f
	if err := f.charge(1); err != nil {
		return false, err
	}
	shown, err := f.shown(data(*s))
	if err != nil {
		a.pending = a.pending || isExhausted(err)
		return false, err
	}
	if err = f.check(); err != nil {
		a.pending = true
		return false, err
	}
	if !shown {
		a.last = s
		return false, nil
	}
	kept, err := f.consume(*s, a.count+a.leftOut+1, 0, a.branch, a.before)
	if err != nil {
		a.pending = a.pending || isExhausted(err)
		return false, err
	}
	a.last = s
	if !kept {
		a.leftOut++
		return false, nil
	}
	a.count++
	return a.count >= a.limit, nil
}

// pageFill is _PageFill with a consume callback, under a request budget.
type pageFill struct {
	f      *filler
	base   readmodel.Query
	limit  int
	branch string
	before int // storage rows an earlier branch consumed (hybrid tail after recent)

	rows, consumed, skipped, scoutHits int
	last                               *readmodel.Stored
	hasMore, pending                   bool
}

func (p *pageFill) advance(s *readmodel.Stored) {
	p.consumed++
	p.last = s
}

// next is the refill window: start_after the last consumed row.
func (p *pageFill) next(batch int, fields []string) (readmodel.Query, error) {
	q := p.base
	pos, err := after(p.last)
	if err != nil {
		return q, err
	}
	q.Fields, q.After, q.Limit = fields, pos, batch
	return q, nil
}

// run is _PageFill.run: a spent budget ends the page with the honest prefix.
func (p *pageFill) run(q readmodel.Query) error {
	if err := p.fill(q); err != nil {
		if !isExhausted(err) {
			return err
		}
		p.hasMore = p.consumed > 0 || p.pending
	}
	return nil
}

// fill is _PageFill._run.
func (p *pageFill) fill(q readmodel.Query) error {
	batch := q.Limit
	for refill := 1; ; refill++ {
		done := false
		fetched, err := p.f.window(q, true, func(s *readmodel.Stored) (bool, error) {
			var stepErr error
			done, stepErr = p.row(s)
			return done, stepErr
		})
		if err != nil {
			return err
		}
		if done {
			p.hasMore = true
			return nil
		}
		if fetched < batch || p.last == nil {
			return nil
		}
		batch = p.refill(batch, refill == 1)
		if p.f.scout != nil && p.scoutHits*2 >= p.skipped {
			return p.lean(batch)
		}
		if q, err = p.next(batch, nil); err != nil {
			return err
		}
	}
}

// refill sizes the next window: only the missing slots at first, then doubling through a
// hidden run, never past the hidden cap.
func (p *pageFill) refill(batch int, first bool) int {
	missing := p.limit - p.rows
	next := missing
	if !first {
		next = max(missing, 2*batch)
	}
	return min(missing+hiddenCap-p.skipped, next)
}

// row is one row of a full-document window; it reports whether the page is done (full, or
// the hidden cap reached).
func (p *pageFill) row(s *readmodel.Stored) (bool, error) {
	f := p.f
	if err := f.charge(1); err != nil {
		return false, err
	}
	fields := data(*s)
	shown, err := f.shown(fields)
	if err != nil {
		return false, err
	}
	if err = f.check(); err != nil {
		p.pending = true
		return false, err
	}
	if shown {
		if shown, err = f.consume(*s, p.consumed+1, p.skipped, p.branch, p.before); err != nil {
			p.pending = p.pending || isExhausted(err)
			return false, err
		}
	}
	p.advance(s)
	if !shown {
		p.skipped++
		if f.scout != nil && f.scout(fields) {
			p.scoutHits++
		}
		return p.skipped >= hiddenCap, nil
	}
	p.rows++
	return p.rows >= p.limit, nil
}

// candidate is a row the scout could not hide, with the page position just before it.
type candidate struct {
	doc        *readmodel.Stored
	count      int
	lastBefore *readmodel.Stored
}

func (p *pageFill) rewind(c candidate) { p.consumed, p.last = c.count, c.lastBefore }

// lean is _PageFill._run_lean: scan the visibility fields, then read only candidates in full.
func (p *pageFill) lean(batch int) error {
	for {
		q, err := p.next(batch, scoutFields())
		if err != nil {
			return err
		}
		pending, stop, fetched, err := p.scoutWindow(q)
		if err != nil {
			return err
		}
		if err = p.hydrate(pending); err != nil {
			return err
		}
		if p.rows >= p.limit || p.skipped >= hiddenCap {
			p.hasMore = true
			return nil
		}
		if !stop && fetched < batch {
			return nil
		}
		batch = p.refill(batch, false)
	}
}

// scoutWindow streams one lean window: hidden rows are consumed, the rest become candidates.
// A spent budget rewinds to just before the first candidate, which was never read in full.
func (p *pageFill) scoutWindow(q readmodel.Query) (pending []candidate, stop bool, fetched int, err error) {
	fetched, err = p.f.window(q, true, func(s *readmodel.Stored) (bool, error) {
		hidden, stepErr := p.scoutRow(s)
		if stepErr != nil {
			if isExhausted(stepErr) && len(pending) > 0 {
				p.rewind(pending[0])
			}
			return true, stepErr
		}
		if hidden {
			p.advance(s)
			p.skipped++
			stop = p.skipped >= hiddenCap
			return stop, nil
		}
		pending = append(pending, candidate{doc: s, count: p.consumed, lastBefore: p.last})
		p.advance(s)
		stop = p.rows+len(pending) >= p.limit
		return stop, nil
	})
	if err != nil {
		return nil, false, 0, err
	}
	return pending, stop, fetched, nil
}

func (p *pageFill) scoutRow(s *readmodel.Stored) (bool, error) {
	if err := p.f.charge(1); err != nil {
		return false, err
	}
	hidden := p.f.scout(s.Fields)
	return hidden, p.f.check()
}

// hydrate is _PageFill._hydrate: one batch read of the candidates, then the full predicate.
func (p *pageFill) hydrate(pending []candidate) error {
	if len(pending) == 0 {
		return nil
	}
	docs, err := p.hydrateRead(pending)
	if err != nil {
		return err
	}
	for _, c := range pending {
		if err := p.hydrated(c, docs); err != nil {
			if isExhausted(err) {
				p.rewind(c)
			}
			return err
		}
	}
	return nil
}

// hydrateRead is budgeted_get_all: get_all returns one snapshot per reference, found or not,
// and all of them are charged after the read.
func (p *pageFill) hydrateRead(pending []candidate) (map[string]readmodel.Stored, error) {
	if err := p.f.guard(); err != nil {
		p.rewind(pending[0])
		return nil, err
	}
	ids := make([]string, len(pending))
	for i, c := range pending {
		ids[i] = c.doc.ID
	}
	docs, err := p.f.src.Hydrate(ids, nil)
	if err != nil {
		return nil, err
	}
	if err := p.f.charge(len(ids)); err != nil {
		p.rewind(pending[0])
		return nil, err
	}
	return docs, nil
}

func (p *pageFill) hydrated(c candidate, docs map[string]readmodel.Stored) error {
	f := p.f
	if err := f.check(); err != nil {
		return err
	}
	s, found := docs[c.doc.ID]
	shown := false
	if found {
		var err error
		if shown, err = f.shown(data(s)); err != nil {
			return err
		}
	}
	if err := f.check(); err != nil {
		return err
	}
	if shown {
		var err error
		if shown, err = f.consume(s, c.count+1, p.skipped, p.branch, p.before); err != nil {
			return err
		}
	}
	if !shown {
		p.skipped++
		return nil
	}
	p.rows++
	return nil
}
