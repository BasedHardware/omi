package conversations

import (
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Reasons a GET /v1/conversations request leaves Go without reading anything, decided by
// ListRefusal from the request and the process levers. ReasonQueryInvalid and ReasonDateOffset
// are decodeList's.
const (
	// ReasonCursorPartial is conversation_list_cursor between 1 and 99: Python mints cursors
	// for a uid cohort Go does not compute, so every list request stays on Python.
	ReasonCursorPartial = "cursor_lever_partial"
	// ReasonCompactRows is X-Omi-Home-List-Transcript: 1 while OMI_INDEXED_LIST_READS_ENABLED
	// is on, on any list but the capture poll's: a certified owner's completed rows carry
	// home_list_transcript_evidence, which is not ported.
	ReasonCompactRows = "compact_rows"
)

// Reasons ShapeReason adds for what the store decides further on. ReasonUnsupportedShape is
// pagefill's refusal of an offset page, and decodeDetail's of a detail read other than the
// status poll or the plain read. The other two depend on the owner's stored state as well, so on
// shape alone they are what Go may answer 503 for: ReasonCutoffMissing on a negotiated Home
// read whose owner has no stored cutoff, ReasonPendingAudioCard on the phone app's first v3
// Home page and on the pending-audio card's id.
const (
	ReasonUnsupportedShape = "unsupported_shape"
	ReasonCutoffMissing    = "cutoff_missing"
	ReasonPendingAudioCard = "pending_audio_card"
	// ReasonNotRead is a path or method these two routes do not serve.
	ReasonNotRead = "not_conversation_read"
)

// ShapeLevers are the process settings the shape decision reads, as cmd/apid derives them:
// CursorPartial from FIRESTORE_READ_LEVERS conversation_list_cursor (above 0 and below 100),
// IndexedListReads from OMI_INDEXED_LIST_READS_ENABLED.
type ShapeLevers struct {
	CursorPartial    bool
	IndexedListReads bool
}

// ListRefusal is the list store's first decision on a decoded request: the reason it refuses
// before any read, or "".
func ListRefusal(f Filter, levers ShapeLevers) string {
	switch {
	case f.Unsupported != "":
		return f.Unsupported
	case levers.CursorPartial:
		return ReasonCursorPartial
	case Compacted(f, levers) && !CapturePoll(f):
		return ReasonCompactRows
	}
	return ""
}

// Compacted is get_conversations' preserve_unknown: the request sent
// X-Omi-Home-List-Transcript: 1 and OMI_INDEXED_LIST_READS_ENABLED is on, so Python writes the
// page as ConversationListRow dumps.
func Compacted(f Filter, levers ShapeLevers) bool {
	return f.Compact && levers.IndexedListReads
}

// CapturePoll is status_filter == ['in_progress']. home_list_transcript_evidence needs a
// completed row, so Python's certified-owner read re-reads every row of this list in full and
// attaches none: only the wire differs from the plain list.
func CapturePoll(f Filter) bool {
	return len(f.Statuses) == 1 && f.Statuses[0] == "in_progress"
}

// ShapeReason is why apid may answer a GET of path with a 503 instead of Python's answer,
// decided from the request alone through the same decodeList, decodeDetail and ListRefusal
// the routes run. "" means Go answers it as Python does on shape: a page, a detail row, or
// the 400 or 422 Python gives too; only the owner's stored rows can still refuse it.
//
// The reasons: query_invalid, date_offset, cursor_lever_partial, compact_rows and, on the
// detail route, unsupported_shape (a translation parameter, status_poll other than absent or
// 1 once, or X-Omi-Recording-Detail: 1 on a read without status_poll) always answer 503. unsupported_shape on the list (offset above 0) answers 503
// except where Python restarts a negotiated Home continuation at page one. cutoff_missing and
// pending_audio_card answer 503 only for an owner whose stored state calls for them. Not
// decidable here: the detail read of the owner's pending-audio card id (a UUIDv5 of the uid)
// every refusal of a stored row, and a process without Redis, which refuses every default
// Home read (redis_unset) as a deploy fault, not a shape. Query values are read as apix reads them (url.Values,
// last value wins): a url.Values passes as query, and http.Header.Get as header.
func ShapeReason(path string, query map[string][]string, header func(name string) string, levers ShapeLevers) string {
	in := apix.Input{
		Query:  func(name string) []string { return query[name] },
		Header: header,
	}
	if path == "/v1/conversations" {
		return listShape(in, levers)
	}
	id, ok := strings.CutPrefix(path, "/v1/conversations/")
	if !ok || id == "" || strings.Contains(id, "/") || id == "count" || id == "hidden-noise-counts" || id == "live" {
		return ReasonNotRead
	}
	in.Path = func(string) string { return id }
	if _, issue := decodeDetail(in); issue != nil && issue.Status == 503 {
		return ReasonUnsupportedShape
	}
	return ""
}

func listShape(in apix.Input, levers ShapeLevers) string {
	f, issue := decodeList(in)
	if issue != nil {
		return "" // Python's 400, answered by Go as well
	}
	if reason := ListRefusal(f, levers); reason != "" {
		return reason
	}
	if f.Offset > 0 {
		return ReasonUnsupportedShape
	}
	if !f.HideHome || f.Start != nil || f.End != nil {
		return "" // not the default Home: no negotiation
	}
	// homemode reads the cutoff for a negotiated first page or an indexed cursor page
	// (routers/conversations.py:1536-1544); only the Flutter app sends the header.
	if mode := f.HomeMode; (mode == "auto" && f.Cursor == nil) || mode == "indexed" {
		return ReasonCutoffMissing
	}
	if platform := strings.ToLower(strings.TrimSpace(f.Platform)); f.Cursor == nil && (platform == "ios" || platform == "android") {
		return ReasonPendingAudioCard
	}
	return ""
}
