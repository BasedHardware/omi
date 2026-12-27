// Package readmodel holds the data shapes the conversation read components share
// (SCA-9191). Rows stay Python-shaped maps from the stored document to the served dict,
// so each component compares dict to dict with the Python goldens. The package imports
// only the standard library; components import it and internal/platform, never each other.
package readmodel

import (
	"encoding/json"
	"errors"
	"strings"
	"time"
)

// Stored is a conversation document as docstore decodes it: time.Time (ns), int64, float64,
// string, bool, []byte, map[string]any, []any, nil.
type Stored struct {
	ID         string
	Fields     map[string]any
	UpdateTime time.Time
}

// MarkerIDs is what a deletion marker can name the row by: its document id, and a stored id
// that differs (database/conversations.py:_checked_list_rows). A stored id no document can have
// names no marker, and asking for it would fail the read of every row in its batch.
func (s Stored) MarkerIDs() []string {
	if id, ok := s.Fields["id"].(string); ok && id != s.ID && documentID(id) {
		return []string{s.ID, id}
	}
	return []string{s.ID}
}

// documentID is Firestore's rule for a document id.
func documentID(id string) bool {
	reserved := len(id) >= 4 && strings.HasPrefix(id, "__") && strings.HasSuffix(id, "__")
	return id != "" && id != "." && id != ".." && len(id) <= 1500 && !strings.Contains(id, "/") && !reserved
}

// Quarantined matches Python's is_pre_pairing_quarantined on stored conversation rows.
func Quarantined(fields map[string]any) bool {
	return fields["pre_pairing_quarantined"] == true || fields["home_hidden_reason"] == "pre_account_untrusted_capture"
}

// TranscriptForm is how transcript_segments is stored.
type TranscriptForm string // "absent" | "inline" ([]any) | "compressed" ([]byte zlib JSON)
//                           | "encrypted" (string: Seal(hex(zlib JSON)) or Seal(JSON); enhanced)
//                           | "multipart" (map: omi_transcript_parts_v1) | "lake" (map: object-lake ref)

// TranscriptOutcome is what Python's read path does with that form.
type TranscriptOutcome string // "ok" | "empty" (Python writes []) | "dropped" (Python pops the key)
//                              | "row_absent" (TranscriptBlobAbsent: the row reads as None)
//                              | "unavailable" (pointer failure or a non-list left for validation)
//                              | "unprovable" (Go cannot reproduce Python's decode; ErrUnprovable, a counted 503)

// Transcript is a decoded transcript_segments value and what the read path does with it.
type Transcript struct {
	Form     TranscriptForm
	Outcome  TranscriptOutcome
	Segments []any
	// NonList is the non-list value Python retains until redaction and validation.
	// Only a non-pointer "unavailable" result sets it.
	NonList any
	// PartEnds is Python's MultipartSegments.part_ends: the cumulative, exclusive end index
	// in Segments of each stored part, in manifest order. Only the multipart form sets it;
	// speaker_grouping_storage.reveal_segments applies its sidecar limits per part.
	PartEnds []int
}

// Row is the dict prepare_conversation_for_read returns.
type Row map[string]any

// Served is the dict a handler returns, before Pydantic Conversation serialization.
type Served map[string]any

// OwnerFacts are the per-owner reads row preparation may need. Each is read lazily and at most
// once per request, because Python reads each only on the branch that needs it.
type OwnerFacts struct {
	TimeZone          func() (*string, error)                    // only when a title is neutralized
	SuggestableVoices func() (map[string]bool, error)            // only when a segment has recurring_voice_id
	Overlay           func(id string, inline any) ([]any, error) // only when has_transcript_corrections
}

// Visibility is the option set is_visible_conversation reads.
type Visibility struct {
	IncludeDiscarded, Presentation, IncludeRecordings, HideHome, CaptureOnly, ShowHeld bool
	Now                                                                                time.Time
}

// ListRequest is a list request after Python's parameter handling.
type ListRequest struct {
	Owner                  string
	Limit, Offset          int
	Statuses, Sources      []string // after Python's defaulting and splitting
	SourcesSent            bool     // raw sources parameter non-empty: Python's reveal reads the raw string, so "," is not the default Home
	IncludeDiscarded       bool
	Start, End             *time.Time
	StartNaive, EndNaive   bool // str(datetime) in the scope differs for naive input
	FolderID               *string
	Starred                *bool
	Cursor, HomeModeHeader *string
	Now                    time.Time
}

// HomeMode is the negotiated Home read (routers/conversations.py read_page).
type HomeMode struct {
	DefaultHome, V3Home, ShowHeld bool
	Arm                           string     // "legacy" | "indexed": the X-Omi-Home-Page-Mode echo
	Echo                          bool       // request sent auto, legacy or indexed
	Cutoff                        *time.Time // indexed only: the stored, fenced cutoff
	Restart                       bool       // offset and cursor reset to page one
}

// Position is a decoded cursor or a bookmark anchor: (created_at DESC, __name__ DESC).
type Position struct {
	CreatedAt time.Time
	ID        string
}

// ScopeDict is the dict Python hashes: json.dumps(sort_keys=True, default=str), then sha256.
// Values: nil, bool, int, string, []string, time.Time (rendered by str(datetime)).
type ScopeDict map[string]any

// Anchor is a proven bookmark position for an offset page. Only the bookmark component
// (C8, cut for now) produces one; until it returns, page fill always receives nil.
type Anchor struct {
	Position
	Offset int
	Proven bool // count() through Position equals Offset in the page's snapshot
}

// Filter is one Firestore where clause.
type Filter struct {
	Field, Op string
	Value     any
}

// Query is one Firestore window in Python's order: created_at DESC, then __name__ DESC.
type Query struct {
	Filters       []Filter
	Fields        []string // nil = full document; else a lean scout or hydrate select
	Limit, Offset int
	After         *Position  // start_after
	At            *time.Time // start_at created_at (Home tail branch)
}

// Source is the read-only snapshot a request reads through. convstore implements it.
type Source interface {
	// Window streams q's rows in order to each and stops the query at the first row each
	// stops at or fails on, as Python's streamed query does: rows past it are never read.
	Window(q Query, each func(Stored) (stop bool, err error)) error
	Hydrate(ids []string, fields []string) (map[string]Stored, error)
	Get(id string) (Stored, bool, error)
	// Tombstoned reports whether the owner's deleted_conversations/{id} marker exists: the row
	// is then not served, nor its sync bridge followed. A failed read is ErrMarkerUnread.
	Tombstoned(id string) (bool, error)
	Photos(id string) ([]any, error)
	// Subscription reports the owner's subscription at now: a paid plan whose
	// current_period_end is missing or before now reads as free, as Python's does.
	Subscription(now time.Time) (active, paid bool, err error)
}

// ErrBudgetExhausted means a read stopped because the request's Budget ran out: its
// documents or its ReadDeadline. Python truncates the page on it, unlike any other read
// error. rowfacts, pagefill, convstore and voicefacts return it, wrapped or bare, so callers
// test it with errors.Is without importing each other.
var ErrBudgetExhausted = errors.New("list read budget exhausted")

// ErrMarkerUnread means a conversation's deletion marker could not be read, so nobody knows
// whether the owner deleted it: the row is not served and the request answers a retryable 503.
var ErrMarkerUnread = errors.New("conversation deletion marker unread")

// ErrUnprovable means Python's result for a stored value cannot be reproduced exactly: Python
// may decode it, or raise, where Go would decode it differently. No component may serve the row
// or swallow the error as a decode failure; the request answers a typed error with a counted
// reason. storedcodec returns it; rowprep and the integration test it with errors.Is.
var ErrUnprovable = errors.New("stored value outside what Go reproduces exactly")

// Budget is a request's read budget. One *Budget is shared by every read of a request,
// as Python shares one ListReadBudget.
//
// Charged counts the documents charged so far (Python's docs_scanned); MaxDocuments minus
// Charged remains. Who charges:
//   - pagefill alone charges what Source.Window and Source.Hydrate return, row by row as
//     budgeted_stream_iter does, and caps each Window limit at remaining + 1;
//   - convstore does not charge in Window or Hydrate; it charges Get, Photos and
//     Subscription +1 when the document exists, as budgeted_document_get does;
//   - rowfacts and voicefacts charge their own single-document reads the same way.
type Budget struct {
	MaxDocuments                 int       // 25,000 or OMI_LIST_READ_MAX_DOCUMENTS
	ReadDeadline, FinishDeadline time.Time // request start + 24 s, + 2 s
	Charged                      int       // see the type comment for who charges
}

// Checkpoint is the page state after a row, or the page totals.
type Checkpoint struct {
	StorageRows, HiddenRows int
	HasMore                 bool
	NextCursor, Branch      string
}

// PageResult carries the rows and the page headers' inputs.
type PageResult struct {
	Rows        []Row
	Checkpoints []Checkpoint // one per row: a budget cut keeps a prefix
	Checkpoint               // page totals: X-Omi-Conversation-Page-Size, Has-More, Next-Cursor
	Truncated   bool         // X-Omi-List-Truncated
	Unreadable               // what the page goes on without
}

// Unreadable counts what a list goes on without because the stored value does not decode, as
// Python's prepare_listed_conversation does: one bad row must not fail the page.
type Unreadable struct {
	Transcripts int // rows left out: their multipart manifest or a part is missing or invalid
	Notes       int // rows served without the owner's notes for the summary (user_corrections)
}

// Admission is a transcribing-hold admission state.
type Admission string // "allowance_held" | "processing"

// ListRowInputs are the inputs to one served list row's projection.
type ListRowInputs struct {
	ShowHeld  bool
	Admission *Admission
	Now       time.Time
	Config    HomeConfig // env read once per process by the integration
}

// HomeConfig is the Home projection's environment, read once per process.
type HomeConfig map[string]string

// DetailQuery is a detail request's parameters.
type DetailQuery struct {
	ID               string
	Source           *string
	IncludeDiscarded *bool // nil = omitted
	StatusPoll       bool
}

// Tap is one recorded oracle call. Values use the Firestore REST Value encoding.
type Tap struct {
	Case, Component, Oracle string
	Input, Output           json.RawMessage
	Error                   string
}
