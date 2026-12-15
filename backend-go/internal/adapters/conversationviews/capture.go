package conversationviews

import (
	"context"
	"errors"
	"maps"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/convstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/convwire"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/homeproject"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/pagecursor"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/pagefill"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/rowfacts"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/rowprep"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/rowvisible"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/storedcodec"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/voicefacts"
	"github.com/BasedHardware/omi/backend-go/internal/api/conversations"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// ListConfig is the list read's process configuration, read once by cmd/apid.
type ListConfig struct {
	// Cursor mints X-Omi-Next-Cursor; CursorEnabled is the conversation_list_cursor lever at 100.
	Cursor        pagecursor.Codec
	CursorEnabled bool
	// CursorPartial is that lever between 1 and 99: Python mints cursors for a uid cohort Go
	// does not compute, so the list stays on Python.
	CursorPartial bool
	// MaxDocuments and ReadBudget are the request's ListReadBudget (25,000 and 24 s by default).
	MaxDocuments int
	ReadBudget   time.Duration
	Home         readmodel.HomeConfig
	Zones        *rowfacts.ZoneCache
	// LiveRecapCohort is CONVERSATIONS_V3_LIVE_RECAP_COHORT, read by the detail route only.
	// LiveRecapSet is false when apid's environment does not carry it: the detail route then
	// serves a row only where the cohort cannot change the answer.
	LiveRecapCohort string
	LiveRecapSet    bool
}

// listRead is the list composition's process state.
type listRead struct {
	cfg     ListConfig
	clk     clock.Clock
	metrics *ReadMetrics
	// source wraps each request's Source; nil in production, a read tally in the parity test.
	source func(readmodel.Source) readmodel.Source
	// blobAbsent replaces storedcodec.BlobAbsent in tests: with the lake bucket unset no
	// production row is blob-absent.
	blobAbsent func(readmodel.Stored) bool
}

// WithList wires the list read components and the counters they report to.
func (s *Store) WithList(cfg ListConfig, clk clock.Clock, m *ReadMetrics) *Store {
	s.list = &listRead{cfg: cfg, clk: clk, metrics: m}
	return s
}

// Refusal reasons: fixed strings, one counter series each.
const (
	reasonUnprovable         = "unprovable"
	reasonWireUnproven       = "wire_unproven"
	reasonTranscript         = "transcript_unavailable"
	reasonRefillNonTimestamp = "refill_nontimestamp"
	reasonAdmissionUnread    = "admission_unread"
	reasonUnsupported        = "unsupported_shape"
	reasonCursorPartial      = "cursor_lever_partial"
	reasonWireInvalid        = "wire_invalid"
	reasonVisibleRaises      = "visible_raises"
	reasonRowprepRaises      = "rowprep_raises"
	routeList                = "list"
)

// refusal is a reason the request answers a typed error, never a row.
type refusal struct {
	reason string
	err    error // conversations.ErrRefused or conversations.ErrPythonRaises
}

func (r refusal) Error() string { return "conversation read: " + r.reason }
func (r refusal) Unwrap() error { return r.err }

func refuse(reason string) error { return refusal{reason, conversations.ErrRefused} }
func raise(reason string) error  { return refusal{reason, conversations.ErrPythonRaises} }

// classify maps a component error to the unit's typed errors, or returns it unchanged.
func classify(err error) error {
	var known refusal
	var home *homeproject.RaiseError
	switch {
	case err == nil || errors.As(err, &known):
		return err
	case errors.Is(err, pagefill.ErrUnsupported):
		return refusal{reasonUnsupported, conversations.ErrUnsupported}
	case errors.Is(err, readmodel.ErrUnprovable):
		return refuse(reasonUnprovable)
	case errors.Is(err, convwire.ErrUnproven):
		return refuse(reasonWireUnproven)
	case errors.Is(err, convwire.ErrInvalid):
		return raise(reasonWireInvalid)
	case errors.Is(err, rowvisible.ErrPythonRaises):
		return raise(reasonVisibleRaises)
	case errors.As(err, &home):
		return raise("home_" + home.Reason)
	case errors.Is(err, pagefill.ErrRefillNotTimestamp):
		return refuse(reasonRefillNonTimestamp)
	}
	return err
}

// CapturePage serves the capture poll (statuses=in_progress, limit=1, offset 0, no cursor)
// through the read components, as routers/conversations.py get_conversations does.
func (s *Store) CapturePage(ctx context.Context, call apix.Call, f conversations.Filter) (conversations.ListPage, error) {
	page, cause, err := s.capturePage(ctx, call, f)
	err = classify(err)
	var r refusal
	switch {
	case errors.As(err, &r):
		s.list.metrics.refused(routeList, r.reason)
	case err == nil && page.Truncated:
		s.list.metrics.truncated(routeList, cause)
	}
	return page, err
}

func (s *Store) capturePage(ctx context.Context, call apix.Call, f conversations.Filter) (conversations.ListPage, string, error) {
	l := s.list
	if l.cfg.CursorPartial {
		return conversations.ListPage{}, "", refusal{reasonCursorPartial, conversations.ErrUnsupported}
	}
	owner, now := call.Tenant(), l.clk.Now()
	req := readmodel.ListRequest{
		Owner: owner, Limit: f.Limit, Offset: f.Offset, Statuses: f.Statuses, Sources: f.Sources,
		IncludeDiscarded: f.IncludeDiscarded, Start: f.Start, End: f.End, Starred: f.Starred, Now: now,
	}
	if f.Folder != "" {
		req.FolderID = &f.Folder
	}
	fresh := readmodel.Budget{MaxDocuments: l.cfg.MaxDocuments, ReadDeadline: now.Add(l.cfg.ReadBudget)}
	// Every read of the request, the deletion fence included, ends at the read deadline.
	ctx, cancel := context.WithTimeout(ctx, l.cfg.ReadBudget)
	defer cancel()
	var b readmodel.Budget
	var result readmodel.PageResult
	var loader, filled bool
	err := s.docs.ReadTenant(ctx, call, func(tx docstore.TenantReadTx) error {
		b, loader = fresh, false
		var err error
		result, err = s.fill(ctx, tx, req, &b, &loader)
		filled = err == nil
		return err
	})
	if err != nil && pastDeadline(ctx, err, l.clk, &b) {
		// A read the deadline stops serves Python's prefix: the filled page, or none.
		if !filled {
			result = readmodel.PageResult{HasMore: true}
		}
		result.Truncated, err = true, nil
	}
	if err != nil {
		return conversations.ListPage{}, "", err
	}
	served := make([]readmodel.Served, 0, len(result.Rows))
	for _, row := range result.Rows {
		if row["status"] == "completed" {
			// read_admissions reads batch jobs only for completed captures; the capture poll
			// filters status in_progress, so a completed row here is a row Go has not proven.
			return conversations.ListPage{}, "", refuse(reasonAdmissionUnread)
		}
		out, rowErr := homeproject.ListRow(row, readmodel.ListRowInputs{Now: now, Config: l.cfg.Home})
		if rowErr != nil {
			return conversations.ListPage{}, "", rowErr
		}
		served = append(served, out)
	}
	body, err := convwire.EncodeList(served)
	if err != nil {
		return conversations.ListPage{}, "", err
	}
	cause := "deadline"
	switch {
	case loader:
		cause = "loader"
	case b.Charged > b.MaxDocuments:
		cause = "documents"
	}
	return conversations.ListPage{
		Body: body, PageSize: result.StorageRows, HasMore: result.HasMore,
		NextCursor: result.NextCursor, Truncated: result.Truncated,
	}, cause, nil
}

// fill is get_conversations_without_photos on the capture shape: the page fill over one read
// snapshot, each row prepared as prepare_conversation_for_read does.
func (s *Store) fill(ctx context.Context, tx docstore.TenantReadTx, req readmodel.ListRequest, b *readmodel.Budget, loader *bool) (readmodel.PageResult, error) {
	l, owner, now := s.list, req.Owner, req.Now
	src := convstore.New(tx, owner, b)
	if l.source != nil {
		src = l.source(src)
	}
	facts := rowfacts.New(tx, owner, s.codec, l.clk, l.cfg.Zones, b)
	facts.SuggestableVoices = voicefacts.New(tx, owner, s.codec, l.clk, b)
	reveal := func(raw any, compressed bool) (any, error) {
		return storedcodec.RevealJSON(s.codec, owner, raw, compressed)
	}
	opts := readmodel.Visibility{Presentation: true, IncludeRecordings: true, CaptureOnly: true, Now: now}
	visible := func(fields map[string]any) (bool, error) { return rowvisible.Visible(fields, opts) }
	prepare := func(st readmodel.Stored) (readmodel.Row, bool, error) {
		var spent error
		t := storedcodec.Transcript(s.codec, owner, st.Fields, s.parts(ctx, tx, st.ID, b, &spent))
		if spent != nil {
			*loader = true
			return nil, false, spent
		}
		if t.Outcome == "unavailable" {
			// Python raises here (a multipart part missing or corrupt, a lake pointer): 500.
			return nil, false, raise(reasonTranscript)
		}
		// document_data_with_revision: the stored fields plus the revision as updated_at.
		st.Fields = maps.Clone(st.Fields)
		if !st.UpdateTime.IsZero() {
			st.Fields["updated_at"] = st.UpdateTime
		}
		row, ok, err := rowprep.Prepare(st, t, owner, s.codec, reveal, facts, now)
		if err != nil && !errors.Is(err, readmodel.ErrBudgetExhausted) && !errors.Is(err, readmodel.ErrUnprovable) {
			err = raise(reasonRowprepRaises)
		}
		return row, ok, err
	}
	scope := pagecursor.Scope(pagecursor.ListScope(req, false, "", nil))
	mint := func(p readmodel.Position, _ string) string {
		if !l.cfg.CursorEnabled {
			return ""
		}
		token, err := l.cfg.Cursor.Encode(p, scope, now)
		if err != nil {
			return "" // encode_cursor failed: Python omits the cursor
		}
		return token
	}
	mode := readmodel.HomeMode{Arm: "legacy"}
	return pagefill.Fill(src, req, mode, nil, nil, visible, nil, prepare, mint, b, l.clk)
}

// parts is the multipart pointer loader (transcript_multipart.Manifest.load_parts): each part's
// stored blob in manifest order, nil for a part that does not exist. Like Python it refuses
// before any read when the manifest holds more parts than the budget has left, then charges
// every part, misses included; an exhaustion is recorded in spent so the page is cut there.
func (s *Store) parts(ctx context.Context, tx docstore.TenantReadTx, id string, b *readmodel.Budget, spent *error) func(map[string]any) ([]any, error) {
	return func(manifest map[string]any) ([]any, error) {
		var keys []any
		if list, isList := manifest["parts"].([]any); isList {
			keys = list
		}
		if len(keys) > b.MaxDocuments-b.Charged {
			*spent = readmodel.ErrBudgetExhausted
			return nil, *spent
		}
		b.Charged += len(keys)
		blobs := make([]any, 0, len(keys))
		for _, raw := range keys {
			key, ok := raw.(string)
			if !ok {
				return nil, storedcodec.ErrUndecodable
			}
			var part map[string]any
			found, err := tx.Get([]string{"conversations", id, "transcript_parts", key}, &part)
			if err != nil {
				if pastDeadline(ctx, err, s.list.clk, b) {
					*spent = readmodel.ErrBudgetExhausted
				}
				return nil, err
			}
			if !found {
				blobs = append(blobs, nil)
				continue
			}
			blobs = append(blobs, part["blob"])
		}
		return blobs, nil
	}
}

// pastDeadline is a failed read that counts as budget exhaustion: one at or past the read
// deadline, or one the deadline cancelled.
func pastDeadline(ctx context.Context, err error, clk clock.Clock, b *readmodel.Budget) bool {
	return errors.Is(err, context.DeadlineExceeded) || errors.Is(ctx.Err(), context.DeadlineExceeded) ||
		!b.ReadDeadline.IsZero() && !clk.Now().Before(b.ReadDeadline)
}
