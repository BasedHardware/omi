package pagefill

import (
	"fmt"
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

// consume is the on_prepared callback path: check, prepare, check, record the checkpoint.
func (f *filler) consume(s readmodel.Stored, storageRows, hidden int, branch string, before int) error {
	if err := f.check(); err != nil {
		return err
	}
	row, ok, err := f.prepare(s)
	if err != nil {
		// A fact read inside preparation (C3, C13) charges this budget, and Python raises
		// ListReadBudgetExhausted at the read that overspends it. Past the read deadline the route
		// serves the prefix whatever the read raised. Every other error propagates.
		if f.b.Charged > f.b.MaxDocuments {
			return f.exhaust("documents")
		}
		if !f.clk.Now().Before(f.b.ReadDeadline) {
			return f.exhaust("deadline")
		}
		return err
	}
	if err := f.check(); err != nil {
		return err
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
	return nil
}

// after is a start_after position at a row, which must have a timestamp created_at. Python can
// resume after any ordering value; such a row is not served here.
func after(s *readmodel.Stored) (*readmodel.Position, error) {
	p, ok := position(*s)
	if !ok {
		return nil, fmt.Errorf("pagefill: resume after a row whose created_at is not a timestamp")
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

	count            int
	last             *readmodel.Stored
	hasMore, pending bool
}

func (a *archiveScan) page() (readmodel.Checkpoint, int, error) {
	if err := a.scan(); err != nil {
		if !isExhausted(err) {
			return readmodel.Checkpoint{}, 0, err
		}
		a.hasMore = a.count > 0 || a.pending
	}
	return readmodel.Checkpoint{StorageRows: a.count, HasMore: a.hasMore, NextCursor: a.f.cursor(a.last, a.branch)}, a.count, nil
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
		rows, err := a.f.window(q, first)
		if err != nil {
			return err
		}
		for i := range rows {
			done, stepErr := a.row(&rows[i])
			if stepErr != nil {
				return stepErr
			}
			if done {
				a.hasMore = true
				return nil
			}
		}
		if len(rows) < q.Limit {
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
	shown := f.visible(data(*s))
	if err := f.check(); err != nil {
		a.pending = true
		return false, err
	}
	if !shown {
		a.last = s
		return false, nil
	}
	if err := f.consume(*s, a.count+1, 0, a.branch, a.before); err != nil {
		a.pending = a.pending || isExhausted(err)
		return false, err
	}
	a.last = s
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
		rows, err := p.f.window(q, true)
		if err != nil {
			return err
		}
		for i := range rows {
			done, stepErr := p.row(&rows[i])
			if stepErr != nil {
				return stepErr
			}
			if done {
				p.hasMore = true
				return nil
			}
		}
		if len(rows) < batch || p.last == nil {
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
	shown := f.visible(fields)
	if err := f.check(); err != nil {
		p.pending = true
		return false, err
	}
	if shown {
		if err := f.consume(*s, p.consumed+1, p.skipped, p.branch, p.before); err != nil {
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
	rows, err := p.f.window(q, true)
	if err != nil {
		return nil, false, 0, err
	}
	for i := range rows {
		s := &rows[i]
		hidden, stepErr := p.scoutRow(s)
		if stepErr != nil {
			if isExhausted(stepErr) && len(pending) > 0 {
				p.rewind(pending[0])
			}
			return nil, false, 0, stepErr
		}
		if hidden {
			p.advance(s)
			p.skipped++
			if p.skipped >= hiddenCap {
				return pending, true, i + 1, nil
			}
			continue
		}
		pending = append(pending, candidate{doc: s, count: p.consumed, lastBefore: p.last})
		p.advance(s)
		if p.rows+len(pending) >= p.limit {
			return pending, true, i + 1, nil
		}
	}
	return pending, false, len(rows), nil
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
	shown := found && f.visible(data(s))
	if err := f.check(); err != nil {
		return err
	}
	if !shown {
		p.skipped++
		return nil
	}
	if err := f.consume(s, c.count+1, p.skipped, p.branch, p.before); err != nil {
		return err
	}
	p.rows++
	return nil
}
