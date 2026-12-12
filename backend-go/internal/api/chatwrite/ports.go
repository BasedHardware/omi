// Package chatwrite declares the unmounted gp-chat-write unit.
package chatwrite

import (
	"context"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// Fields is a projected metadata record.
type Fields = map[string]any

// Messages operates on the authenticated owner's public message IDs.
type Messages interface {
	Report(context.Context, apix.Call, string) (string, error)
	Rate(context.Context, apix.Call, string, Fields) (string, error)
	Missing(context.Context, apix.Call, []string) (int, error)
	Saved(context.Context, apix.Call, string) (Fields, bool, error)
	Initial(context.Context, apix.Call, string, string, Fields) (Fields, bool, error)
}

// Sessions resolves implicit and explicit targets and pages history deletes.
type Sessions interface {
	Session(context.Context, apix.Call, string, Fields, bool, time.Time) (Fields, bool, error)
	Target(context.Context, apix.Call, string, any) (string, any, bool, error)
	Delete(context.Context, apix.Call, string, any, bool) (int, error)
	Attachments(context.Context, apix.Call, string) ([]Fields, error)
	Cleanup(context.Context, apix.Call, string, []Fields, bool) error
	SaveFiles(context.Context, apix.Call, []Fields) ([]Fields, error)
}

// Delivery publishes only owner-validated shares and expected device results.
type Delivery interface {
	Share(context.Context, apix.Call, []string) (string, error)
	Submit(context.Context, apix.Call, string, string) (bool, error)
}

// Upload contains one bounded multipart part, with a basename only.
type Upload struct {
	Name, MIME string
	Data       []byte
}

// Attachment separates durable metadata from a temporary client thumbnail.
type Attachment struct {
	Name, MIME, ProviderID, Thumbnail string
	// Video may contain only protected storage-form transcript data.
	Video Fields
}

// Blobs owns provider validation, video processing, object lifecycle and signing.
type Blobs interface {
	Upload(context.Context, apix.Call, string, Upload, bool) (Attachment, error)
	Sign(context.Context, apix.Call, string) (string, error)
	Remove(context.Context, apix.Call, string, []Fields) error
}

// Services isolates all paid calls. Initial returns protected text for persistence
// and Reveal handles both fresh and replayed greetings.
type Services interface {
	Initial(context.Context, apix.Call, InitialRequest) (Greeting, error)
	Reveal(context.Context, apix.Call, Fields) (string, error)
	Transcribe(context.Context, apix.Call, AudioRequest) (Transcript, error)
	Feedback(context.Context, apix.Call, string, float64)
}

// Greeting never sends storage ciphertext over the wire.
type Greeting struct{ StoredText, Protection string }

// InitialRequest scopes the last-five history and persona lookup.
type InitialRequest struct {
	Operation, SessionID string
	AppID                any
	Explicit             bool
}

// Ports are supplied by the composition root.
type Ports struct {
	Messages  Messages
	Sessions  Sessions
	Delivery  Delivery
	Blobs     Blobs
	Services  Services
	Clock     clock.Clock
	ShareBase string
}

// PageContext scopes retrieval to a page and optional timezone-aware interval.
type PageContext struct {
	Type  string  `json:"type"`
	ID    *string `json:"id"`
	Title *string `json:"title"`
	Start *string `json:"start_date"`
	End   *string `json:"end_date"`
}

// SendMessageRequest is the mobile JSON body.
type SendMessageRequest struct {
	Text        string       `json:"text"`
	FileIDs     []string     `json:"file_ids"`
	Context     *PageContext `json:"context"`
	TimeZone    *string      `json:"time_zone"`
	DeviceTools []string     `json:"device_tools"`
}

// Turn includes transport options outside the JSON body.
type Turn struct {
	Operation, SessionID, AppID, PluginID, Platform string
	Message                                         SendMessageRequest
}

// AudioRequest carries either a PCM body or ordered uploads.
type AudioRequest struct {
	Operation, Language, Encoding, Platform string
	SampleRate, Channels                    int
	Keywords                                []string
	PCM                                     []byte
	Files                                   []Upload
}

// Transcript is the released non-streaming transcription response.
type Transcript struct {
	Text     string  `json:"transcript"`
	Language *string `json:"language"`
	Provider *string `json:"stt_provider"`
	Model    *string `json:"stt_model"`
	Outcome  *string `json:"outcome"`
}

// ResponseMessage is the terminal mobile turn.
type ResponseMessage struct {
	ID              string    `json:"id"`
	Text            string    `json:"text"`
	Created         time.Time `json:"created_at"`
	Sender          string    `json:"sender"`
	Type            string    `json:"type"`
	SessionID       *string   `json:"chat_session_id"`
	AppID           *string   `json:"app_id"`
	PluginID        *string   `json:"plugin_id"`
	FileIDs         []string  `json:"files_id"`
	Files           []Fields  `json:"files"`
	Memories        []Fields  `json:"memories"`
	Blocks          []Fields  `json:"content_blocks"`
	Evidence        Fields    `json:"evidence"`
	External        bool      `json:"from_external_integration"`
	MemoryIDs       []string  `json:"memories_id"`
	Reported        bool      `json:"reported"`
	ReportReason    *string   `json:"report_reason"`
	LegacySessionID *string   `json:"session_id"`
	Protection      *string   `json:"data_protection_level"`
	RunID           *string   `json:"langsmith_run_id"`
	PromptName      *string   `json:"prompt_name"`
	PromptCommit    *string   `json:"prompt_commit"`
	Rating          *int      `json:"rating"`
	Metadata        *string   `json:"metadata"`
	ClientMessageID *string   `json:"client_message_id"`
	Source          *string   `json:"message_source"`
	Revision        *int64    `json:"journal_revision"`
	Chart           Fields    `json:"chart_data"`
	AskForNPS       bool      `json:"ask_for_nps"`
}

// Segment is one live WebSocket transcript segment.
type Segment struct {
	Text    string  `json:"text"`
	Speaker string  `json:"speaker"`
	Start   float64 `json:"start"`
	End     float64 `json:"end"`
}

// Event is one ordered chunk. The transport owns SSE or WebSocket framing.
type Event struct {
	Kind, Text, CallID string
	Segments           []Segment
	Payload            Fields
	Final              *ResponseMessage
	Transcript         *Transcript
}

// ChatGenerator is synchronous with backpressure. Stop on context cancellation
// or any emit error. Never retain the call or callbacks beyond return.
type ChatGenerator interface {
	Generate(context.Context, apix.Call, Turn, func(Event) error) error
	Voice(context.Context, apix.Call, AudioRequest, func(Event) error) error
	Live(context.Context, apix.Call, AudioRequest, func() ([]byte, error), func(Event) error) error
}
