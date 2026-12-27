package memorystore

import (
	"context"
	"crypto/sha256"
	"encoding/binary"
	"encoding/json"
	"errors"
	"path"
	"slices"
	"strconv"
	"strings"
	"sync"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/memories"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// Product reads the three universal memory streams in a single tenant snapshot.
type Product struct {
	History
	Codec                                 crypt.Codec
	SearchScanRows                        int
	IndexedListReads, DisableOwnSensitive bool

	indexPercent  int
	mu            sync.Mutex
	burst, active int
	tokens        float64
	updated       time.Time
}

// NewProduct binds the process allowance shared by cursor and offset reads.
func NewProduct(history History, codec crypt.Codec, burst, levers string) *Product {
	capacity, err := strconv.Atoi(strings.TrimSpace(burst))
	if err != nil {
		capacity = 8
	}
	s := &Product{History: history, Codec: codec, burst: max(0, min(capacity, 64))}
	var cfg map[string]json.RawMessage
	if json.Unmarshal([]byte(levers), &cfg) == nil {
		if pct, err := strconv.Atoi(string(cfg["memory_list_index_window"])); err == nil && pct > 0 && pct <= 100 {
			s.indexPercent = pct
		}
	}
	return s
}

func (s *Product) take() bool {
	s.mu.Lock()
	defer s.mu.Unlock()
	now := s.Clock.Now()
	if s.updated.IsZero() {
		s.tokens = float64(s.burst)
	} else {
		s.tokens = min(float64(s.burst), s.tokens+max(0, now.Sub(s.updated).Seconds()))
	}
	s.updated = now
	if s.tokens < 1 || s.active >= s.burst {
		return false
	}
	s.tokens--
	s.active++
	return true
}

func (s *Product) release() {
	s.mu.Lock()
	s.active--
	s.mu.Unlock()
}

type listStream struct {
	after               memoryPoint
	done, tail, fetched bool
	pending             []listSlot
}
type listSlot struct {
	legacy bool
	at     memoryPoint
	row    productRow
	links  []string
}
type listWalk struct {
	uid                  string
	q                    memories.ListQuery
	streams              [3]listStream
	emitted              [2]memoryPoint
	remaining, documents int
	cursorMode           bool
	indexWindow          bool
	deadline             time.Time
}

func listBad(detail string) error {
	return &apix.Error{Status: 400, Reason: apix.ReasonInvalidRequest, Detail: detail}
}

func (s *Product) admitList(w *listWalk) error {
	q := w.q
	if q.Cursor != "" && q.Offset > 0 && !w.indexWindow {
		return listBad("Memory cursor pagination cannot be combined with offset")
	}
	if !s.take() {
		return &apix.Error{Status: 503, Reason: memories.HistoryFailure, Detail: "Memory read admission exhausted", Header: map[string]string{"Retry-After": "1"}}
	}
	var fallback error
	if q.Cursor != "" {
		if err := s.openList(w); err != nil {
			if !w.indexWindow || err.Status != 400 {
				s.release()
				return err
			}
			fallback = err
			w.streams = [3]listStream{}
			w.emitted = [2]memoryPoint{}
		} else if q.Offset > 0 {
			s.release()
			return listBad("Memory cursor pagination cannot be combined with offset")
		}
	} else if q.Offset == 0 && s.Cursors.Key == "" {
		fallback = historyUnavailable("Memory cursor unavailable")
	}
	// Each fallback competes for another token. On exhaustion Python retains
	// the original operation error in its request-scoped attempt state.
	if fallback != nil {
		s.release()
		if !s.take() {
			return fallback
		}
	}
	if q.Offset > 5000-q.Limit {
		s.release()
		return &apix.Error{Status: 413, Reason: apix.ReasonInvalidRequest, Detail: "Memory pagination window exceeded"}
	}
	return nil
}

// List reserves cursor lookahead before applying the conversation deletion filter.
func (s *Product) List(ctx context.Context, c apix.Call, q memories.ListQuery) (memories.HistoryPage, error) {
	var page memories.HistoryPage
	q.OwnSensitive = q.OwnSensitive && !s.DisableOwnSensitive && c.Principal().Class == apix.AuthFirebaseUser && c.Principal().Tenant == c.Tenant() && c.Tenant() != ""
	walk := listWalk{uid: c.Tenant(), q: q, remaining: 4000, documents: s.MaxDocuments, cursorMode: q.Offset == 0 && s.Cursors.Key != "", deadline: s.Clock.Now().Add(min(6*time.Second, s.ReadBudget))}
	cohort := sha256.Sum256([]byte("memory_list_index_window:" + walk.uid))
	walk.indexWindow = int(binary.BigEndian.Uint64(cohort[:8])%100) < s.indexPercent
	if err := s.admitList(&walk); err != nil {
		return page, err
	}
	defer s.release()
	err := s.Docs.ReadTenant(ctx, c, func(tx docstore.TenantReadTx) error {
		w := walk
		var err error
		page, err = s.readList(tx, &w)
		return err
	})
	if err != nil && !errors.Is(err, docstore.ErrOwnerDeleting) && !errors.Is(err, context.Canceled) {
		if e, ok := errors.AsType[*apix.Error](err); ok {
			return page, e
		}
		return page, historyUnavailable("Canonical memory unavailable")
	}
	return page, err
}

func (s *Product) readList(tx docstore.TenantReadTx, w *listWalk) (memories.HistoryPage, error) {
	page := memories.HistoryPage{Rows: []productRow{}}
	offset := w.q.Offset
	cursorMode := w.cursorMode
	page.Truncated = offset == 0 && !cursorMode
	var batch []listSlot
	var cursorErr error
	for {
		i, err := s.nextList(tx, w)
		if err != nil {
			return page, err
		}
		if i == windowEnd || (i >= 0 && cursorMode && len(batch) == w.q.Limit) {
			page.Cursor, cursorErr = s.listCursor(w)
			break
		}
		if i < 0 {
			page.Truncated = page.Truncated || w.exhausted()
			break
		}
		stream := &w.streams[i]
		slot := stream.pop()
		w.emitted[min(i, 1)] = slot.at
		batch = append(batch, slot)
		if cursorMode || len(batch) < w.q.Limit-len(page.Rows)+offset {
			continue
		}
		if err = w.appendList(tx, &page, batch, &offset); err != nil {
			return page, err
		}
		batch = nil
		if len(page.Rows) >= w.q.Limit {
			page.Truncated = page.Truncated || w.documents < 0
			return page, nil
		}
	}
	if cursorErr != nil {
		return page, cursorErr
	}
	err := w.appendList(tx, &page, batch, &offset)
	return page, err
}

// When a source check no longer fits, only the prefix before that
// conversation is safe to send. The cursor would advance over unchecked rows.
func (w *listWalk) appendList(tx docstore.TenantReadTx, page *memories.HistoryPage, batch []listSlot, skip *int) error {
	// Python hydrates only emitted historical stubs. A batch that crosses
	// the cap still returns its fetched rows, flagged as incomplete.
	if !w.cursorMode {
		for _, slot := range batch {
			if slot.legacy {
				w.documents--
			}
		}
		page.Truncated = page.Truncated || w.documents < 0
	}
	seen := make(map[string]bool)
	for i, slot := range batch {
		for _, id := range slot.links {
			seen[id] = true
		}
		if len(seen) > 0 && len(seen) > w.documents {
			page.Truncated = true
			page.Cursor = ""
			batch = batch[:i]
			break
		}
	}
	w.documents -= len(seen)
	return appendVisible(tx, page, batch, skip)
}

func appendVisible(tx docstore.TenantReadTx, page *memories.HistoryPage, batch []listSlot, skip *int) error {
	var ids []string
	for _, v := range batch {
		ids = append(ids, v.links...)
	}
	deleted, err := tx.DeletedConversations(ids)
	if err != nil {
		return err
	}
	for _, v := range batch {
		if slices.ContainsFunc(v.links, func(id string) bool { return deleted[id] }) {
			continue
		}
		if *skip > 0 {
			*skip--
			continue
		}
		page.Rows = append(page.Rows, v.row)
	}
	return nil
}

func (st *listStream) pop() listSlot {
	slot := st.pending[0]
	st.pending = st.pending[1:]
	st.after = slot.at
	st.done = st.tail && len(st.pending) == 0
	return slot
}

func (w *listWalk) exhausted() bool { return w.remaining < 0 || w.documents < 0 }

// The offset reader can retain canonical rows already accepted before
// the historical index or hydration ran out of budget.
func (w *listWalk) partial() int {
	if w.cursorMode {
		return -1
	}
	st := &w.streams[0]
	for len(st.pending) > 0 {
		if st.pending[0].row != nil {
			return 0
		}
		st.pop()
	}
	return -1
}

const windowEnd = -2

func (s *Product) nextList(tx docstore.TenantReadTx, w *listWalk) (int, error) {
	best := -1
	var bound memoryPoint
	for i := range w.streams {
		if err := s.peekList(tx, w, i); err != nil {
			return -1, err
		}
		if w.exhausted() {
			return w.partial(), nil
		}
		st := &w.streams[i]
		if st.done {
			continue
		}
		// A cursor request owns one raw window per historical ordering.
		// Rows from other streams are safe only up to its last scanned key.
		if len(st.pending) == 0 {
			if bound.ID == "" || st.after.compare(bound) < 0 {
				bound = st.after
			}
			continue
		}
		if best < 0 || st.pending[0].at.compare(w.streams[best].pending[0].at) < 0 {
			best = i
		}
	}
	if bound.ID != "" && (best < 0 || w.streams[best].pending[0].at.compare(bound) > 0) {
		return windowEnd, nil
	}
	return best, nil
}

func (s *Product) peekList(tx docstore.TenantReadTx, w *listWalk, i int) error {
	st := &w.streams[i]
	for !st.done {
		if w.remaining < 0 || w.documents < 0 || !s.Clock.Now().Before(w.deadline) {
			w.remaining = -1
			return nil
		}
		if len(st.pending) == 0 {
			if st.fetched && s.windowed(w, i) {
				return nil
			}
			if err := s.refillList(tx, w, i); err != nil {
				return err
			}
			continue
		}
		if st.pending[0].row != nil {
			return nil
		}
		st.pop()
		if w.cursorMode {
			w.remaining--
			w.documents--
		}
	}
	return nil
}

func (s *Product) windowed(w *listWalk, i int) bool {
	return i > 0 && w.indexWindow && w.q.Offset == 0 && s.Cursors.Key != ""
}

func (s *Product) refillList(tx docstore.TenantReadTx, w *listWalk, i int) error {
	st := &w.streams[i]
	field := memorySources()[i].order
	scan := docstore.GroupScan{Collection: "memories", FullDocument: true, Limit: 50, Orders: []docstore.ScanOrder{{Field: field, Descending: true}}}
	if i == 0 {
		scan.Collection = "memory_items"
		if st.after.ID == "" {
			scan.Limit = min(50, w.q.Limit+1)
		}
	}
	if s.windowed(w, i) {
		scan.Limit = w.q.Limit
	}
	st.fetched = true
	rows, err := s.scanList(tx, w, memoryAfter(scan, w.uid, st.after))
	if err != nil {
		return err
	}
	if w.documents < 0 {
		return nil
	}
	st.tail = len(rows) < scan.Limit
	st.done = len(rows) == 0
	return s.projectList(tx, w, i, field, rows)
}

func (s *Product) projectList(tx docstore.TenantReadTx, w *listWalk, i int, field string, rows []docstore.ScanRow) error {
	st := &w.streams[i]
	var err error
	var ids []string
	for _, r := range rows {
		stamp, ok := date(r.Fields[field])
		if !ok {
			stamp = time.Unix(0, 0).UTC()
		}
		slot := listSlot{at: memoryPoint{ID: path.Base(r.Path), Stamp: stamp}}
		if i == 0 {
			slot.row, slot.links, err = s.listCanonical(tx, w, slot.at.ID, r.Fields)
			if err != nil {
				return err
			}
		} else if i != 2 || r.Fields["updated_at"] == nil {
			slot.legacy = true
			slot.row, slot.links = s.listLegacy(w, slot.at, r.Fields)
			if slot.row != nil {
				ids = append(ids, slot.at.ID)
			}
		}
		st.pending = append(st.pending, slot)
	}
	if err := excludeLegacy(tx, ids, st.pending, &w.documents); err != nil {
		return err
	}
	return nil
}

func chargeStatus(remaining *int, n int) bool {
	if remaining == nil {
		return true
	}
	*remaining -= n
	return *remaining >= 0
}

func excludeLegacy(tx docstore.TenantReadTx, ids []string, rows []listSlot, documents *int) error {
	excluded := make(map[string]bool)
	for _, collection := range []string{"memory_items", "memory_historical_overrides"} {
		if len(ids) == 0 {
			break
		}
		if !chargeStatus(documents, len(ids)) {
			return nil
		}
		docs, err := tx.GetMany(collection, ids)
		if err != nil {
			return err
		}
		missing := ids[:0]
		for i, d := range docs {
			if !d.Exists {
				missing = append(missing, ids[i])
				continue
			}
			if !validStatus(d.Fields) {
				return historyUnavailable("Canonical memory unavailable")
			}
			excluded[ids[i]] = true
		}
		ids = missing
	}
	for n, slot := range rows {
		if excluded[slot.at.ID] {
			rows[n].row = nil
		}
	}
	return nil
}

func validStatus(row fields) bool {
	if row["status"] == nil || row["status"] == "" {
		return row.enum("suppression", "active superseded hidden tombstoned")
	}
	return row.enum("status", "active superseded hidden tombstoned")
}

func matchesDevice(f fields, q memories.ListQuery, legacy bool) bool {
	if q.Scope == "all" {
		return true
	}
	id := strings.TrimSpace(*q.Device)
	known := false
	if v := f.text("primary_capture_device"); v != "" {
		if v == id {
			return true
		}
		known = true
	}
	devices, ok := f["capture_device_ids"].([]any)
	if !ok && f["capture_device_ids"] != nil {
		return false
	}
	if slices.Contains(devices, any(id)) {
		return true
	}
	evidence, ok := f["evidence"].([]any)
	if !ok && f["evidence"] != nil {
		return false
	}
	for _, entry := range evidence {
		e, ok := entry.(productRow)
		if !ok {
			return false
		}
		if e["client_device_id"] != nil {
			known = true
			if e["client_device_id"] == id {
				return true
			}
		}
	}
	return legacy && !known && len(devices) == 0
}
