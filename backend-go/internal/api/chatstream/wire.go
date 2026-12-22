package chatstream

import (
	"bytes"

	"encoding/json"
	"io"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

type stream struct {
	check func() error
	w     apix.StreamWriter
	err   error
}

func (s *stream) frame(prefix, payload string) error {
	if s.err != nil {
		return s.err
	}
	if s.check() != nil {
		return s.check()
	}
	data := []byte(prefix + ": " + strings.ReplaceAll(payload, "\n", "__CRLF__") + "\n\n")
	n, err := s.w.Write(data)
	if err == nil && n != len(data) {
		err = io.ErrShortWrite
	}
	if err == nil {
		err = s.w.Flush()
	}
	s.err = err
	return err
}

func compact(v any) ([]byte, error) {
	var b bytes.Buffer
	e := json.NewEncoder(&b)
	e.SetEscapeHTML(false)
	if err := e.Encode(v); err != nil {
		return nil, err
	}
	return bytes.TrimSuffix(b.Bytes(), []byte("\n")), nil
}

// Field order and nulls are part of ResponseMessage.model_dump_json().
type responseMessage struct {
	ID          string              `json:"id"`
	Text        string              `json:"text"`
	Created     string              `json:"created_at"`
	Sender      string              `json:"sender"`
	App         *string             `json:"app_id"`
	Plugin      *string             `json:"plugin_id"`
	External    bool                `json:"from_external_integration"`
	Type        string              `json:"type"`
	MemoryIDs   []string            `json:"memories_id"`
	Memories    []any               `json:"memories"`
	Reported    bool                `json:"reported"`
	Reason      *string             `json:"report_reason"`
	FileIDs     []string            `json:"files_id"`
	Files       []any               `json:"files"`
	ChatSession *string             `json:"chat_session_id"`
	Session     *string             `json:"session_id"`
	Protection  *string             `json:"data_protection_level"`
	Run         *string             `json:"langsmith_run_id"`
	Prompt      *string             `json:"prompt_name"`
	Commit      *string             `json:"prompt_commit"`
	Rating      *int                `json:"rating"`
	Metadata    *string             `json:"metadata"`
	Blocks      []map[string]string `json:"content_blocks"`
	Evidence    any                 `json:"evidence"`
	ClientID    *string             `json:"client_message_id"`
	Source      *string             `json:"message_source"`
	Revision    *int                `json:"journal_revision"`
	Chart       any                 `json:"chart_data"`
	NPS         bool                `json:"ask_for_nps"`
}

func message(r Reply, nps bool) responseMessage {
	layout := "2006-01-02T15:04:05Z"
	if r.CreatedAt.Nanosecond() != 0 {
		layout = "2006-01-02T15:04:05.000000Z"
	}
	return responseMessage{
		ID: r.ID, Text: r.Text, Created: r.CreatedAt.Format(layout), Sender: "ai",
		App: r.AppID, Plugin: r.AppID, Type: "text",
		MemoryIDs: []string{}, Memories: []any{}, FileIDs: []string{}, Files: []any{},
		ChatSession: optional(r.SessionID), Blocks: r.ContentBlocks(), NPS: nps}
}
