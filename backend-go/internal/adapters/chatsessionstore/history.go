package chatsessionstore

import (
	"context"
	"encoding/json"
	"errors"
	"math"
	"slices"
	"strings"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/api/chatsessions"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pyvalue"
)

func messageFilter(scope chatsessions.MessageScope) docstore.Filter {
	if scope.SessionID != "" {
		return equal("chat_session_id", scope.SessionID)
	}
	if scope.AppID == nil {
		return equal("plugin_id", nil)
	}
	return equal("plugin_id", *scope.AppID)
}

func historyScan(scope chatsessions.MessageScope) docstore.GroupScan {
	return docstore.GroupScan{
		Collection: messages, Filters: []docstore.Filter{messageFilter(scope)},
		Orders: []docstore.ScanOrder{{Field: "created_at", Descending: true}}, DocumentIDDescending: true,
		Fields: []string{
			"id", "text", "created_at", "sender", "type", "app_id", "plugin_id", "from_external_integration",
			"memories_id", "memories", "reported", "report_reason", "files_id", "files", "chat_session_id",
			"session_id", "data_protection_level", "langsmith_run_id", "prompt_name", "prompt_commit",
			"rating", "metadata", "content_blocks", "evidence", "client_message_id", "message_source",
			"journal_revision", "chart_data", "routed_to_agent_key_id", "routed_to_agent_name", "delivery_status", "delivered_at",
		},
	}
}

// Messages returns a page with offsets over visible rows.
func (s *Store) Messages(ctx context.Context, call apix.Call, req chatsessions.MessageQuery) ([]chatsessions.Message, error) {
	page, err := s.history(ctx, call, req, false)
	if err == nil && page.HasMore {
		// Desktop has no continuation field. Exhausted slack cannot establish EOF.
		return nil, gatedHistory()
	}
	return page.Messages, err
}

// Reconcile returns a stable keyset page for the desktop journal.
func (s *Store) Reconcile(ctx context.Context, call apix.Call, req chatsessions.MessageQuery) (chatsessions.ReconcilePage, error) {
	return s.history(ctx, call, req, true)
}

func (s *Store) history(ctx context.Context, call apix.Call, req chatsessions.MessageQuery,
	reconcile bool) (chatsessions.ReconcilePage, error) {
	owner := call.Tenant()
	var rows []docstore.ScanRow
	var page chatsessions.ReconcilePage
	err := s.docs.ReadTenant(ctx, call, func(tx docstore.TenantReadTx) error {
		scan := historyScan(req.MessageScope)
		if cursorErr := setCursor(tx, owner, &scan, req.Cursor); cursorErr != nil {
			return cursorErr
		}
		var scanErr error
		rows, page.NextCursor, page.HasMore, scanErr = scanHistory(tx, scan, req, reconcile)
		return scanErr
	})
	if err != nil {
		return page, storageError(err)
	}
	// Python signs the stored rows' thumbnails after the read and before the model check
	// (sign_message_chat_thumbnails, then Message.deserialize_many_safe).
	page.Messages = make([]chatsessions.Message, 0, len(rows))
	for _, row := range rows {
		if signErr := s.thumbs.signMessage(ctx, owner, row.Fields); signErr != nil {
			return chatsessions.ReconcilePage{}, signErr
		}
		msg, projectErr := s.projectMessage(owner, row.Fields)
		if errors.Is(projectErr, errMalformedMessage) {
			continue
		}
		if projectErr != nil {
			return chatsessions.ReconcilePage{}, storageError(projectErr)
		}
		page.Messages = append(page.Messages, msg)
	}
	return page, nil
}

func setCursor(tx docstore.TenantReadTx, owner string, scan *docstore.GroupScan, cursor string) error {
	if cursor == "" {
		return nil
	}
	invalid := &apix.Error{Status: 400, Reason: chatsessions.InvalidCursor, Detail: "invalid message reconciliation cursor"}
	_, err := docstore.Doc("users", owner, messages, cursor)
	if err != nil {
		return invalid
	}
	var fields map[string]any
	found, err := tx.Get([]string{messages, cursor}, &fields)
	if err != nil {
		return err
	}
	filter := scan.Filters[0]
	if !found || fields[filter.Field] != filter.Value || fields["created_at"] == nil {
		return invalid
	}
	scan.AfterPath = "users/" + owner + "/" + messages + "/" + cursor
	scan.After = []any{fields["created_at"]}
	return nil
}

type historyWindow struct {
	rows       []docstore.ScanRow
	limit      int
	offset     int
	budget     int
	reconcile  bool
	hidden     bool
	nextCursor *string
}

func (w *historyWindow) batchLimit() int {
	if w.reconcile || w.hidden {
		return min(100, w.budget)
	}
	return min(100, min(100, w.offset)+w.limit-len(w.rows))
}

// take visits rows before model projection. The continuation stays usable even
// if the projected page skips a malformed row.
func (w *historyWindow) take(row docstore.ScanRow) bool {
	if w.reconcile {
		id := rowID(row)
		w.nextCursor = &id
	}
	automatic := automaticMessage(row.Fields)
	if w.reconcile || !automatic {
		w.budget--
	}
	if automatic || row.Fields["reported"] == true {
		w.hidden = true
		return false
	}
	if w.offset > 0 {
		w.offset--
		return false
	}
	w.rows = append(w.rows, row)
	return len(w.rows) == w.limit
}

func scanHistory(tx docstore.TenantReadTx, scan docstore.GroupScan, req chatsessions.MessageQuery,
	reconcile bool) ([]docstore.ScanRow, *string, bool, error) {
	// Only reported rows spend the extra 1,000 reads. Saturate the sum for
	// unbounded offsets without limiting the visible page or automatic prefix.
	window := historyWindow{rows: make([]docstore.ScanRow, 0, req.Limit), limit: req.Limit, offset: req.Offset,
		budget: min(req.Offset, math.MaxInt-req.Limit-1000) + req.Limit + 1000, reconcile: reconcile}
	if reconcile {
		window.budget = max(100, req.Limit*4)
	}
	for {
		scan.Limit = window.batchLimit()
		rows, err := tx.ScanChildren(nil, scan)
		if err != nil {
			return nil, nil, false, err
		}
		if slices.ContainsFunc(rows, window.take) {
			return window.rows, window.nextCursor, reconcile, nil
		}
		if window.budget == 0 {
			return window.rows, window.nextCursor, true, nil
		}
		if len(rows) < scan.Limit {
			return window.rows, window.nextCursor, false, nil
		}
		scan, err = scan.AfterRow(rows[len(rows)-1])
		if err != nil {
			return nil, nil, false, err
		}
	}
}

func metadataObject(value any) map[string]any {
	switch value := value.(type) {
	case map[string]any:
		return value
	case string:
		var fields map[string]any
		d := json.NewDecoder(strings.NewReader(value))
		d.UseNumber()
		if json.Valid([]byte(value)) && d.Decode(&fields) == nil {
			return fields
		}
	}
	return nil
}

func automaticMessage(fields map[string]any) bool {
	meta := metadataObject(fields["metadata"])
	if pyvalue.WithNumber(meta["chatFirstIntentId"]) || pyvalue.WithNumber(meta["chatFirstIntentSource"]) ||
		meta["origin"] == "proactive_notification" || fields["message_source"] == "proactive_notification" {
		return true
	}
	if continuity, ok := meta["continuityKey"].(string); ok && fields["sender"] == "ai" &&
		strings.HasPrefix(continuity, "notification:") {
		return true
	}
	switch fields["type"] {
	case "task", "goal", "question", "day_summary":
		return true
	}
	blocks, present := fields["content_blocks"]
	if !present {
		blocks = meta["content_blocks"]
	}
	list, ok := blocks.([]any)
	if !ok {
		return false
	}
	for _, item := range list {
		block, ok := item.(map[string]any)
		if ok && (pyvalue.WithNumber(block["coldStartSequence"]) || pyvalue.WithNumber(block["cold_start_sequence"])) {
			return true
		}
	}
	return false
}

func gatedHistory() error {
	return &apix.Error{Status: 503, Reason: chatsessions.HistoryGated, Detail: "Chat history unavailable"}
}

var errMalformedMessage = errors.New("chat message has an invalid wire shape")

func (s *Store) projectMessage(owner string, fields map[string]any) (chatsessions.Message, error) {
	msg, err := storedMessage(fields)
	if err != nil {
		return nil, err
	}
	msg["text"], err = s.messageText(owner, textOr(fields["text"], ""), fields["data_protection_level"])
	return msg, err
}

func storedMessage(fields map[string]any) (chatsessions.Message, error) {
	id, hasID := fields["id"].(string)
	text, hasText := fields["text"].(string)
	created, hasCreated := pyDatetime(fields["created_at"])
	sender, kind := fields["sender"], fields["type"]
	if !hasID || !hasText || !hasCreated || (sender != "human" && sender != "ai") || (kind != "text" && kind != "day_summary") {
		return nil, errMalformedMessage
	}
	// Python mirrors the first non-null alias before validating its type.
	app := fields["app_id"]
	if app == nil {
		app = fields["plugin_id"]
	}
	if _, ok := app.(string); app != nil && !ok {
		return nil, errMalformedMessage
	}
	meta := metadataObject(fields["metadata"])
	files, filesOK := projectFiles(fields)
	memories, memoriesOK := projectMemories(fields)
	evidence, evidenceOK := projectEvidence(fields["evidence"])
	chart, chartOK := projectChart(fields["chart_data"])
	if !filesOK || !memoriesOK || !evidenceOK || !chartOK {
		return nil, errMalformedMessage
	}
	msg := chatsessions.Message{
		"id": id, "text": text, "created_at": created, "sender": sender, "type": kind,
		"app_id": app, "plugin_id": app, "memories": memories, "files": files, "evidence": evidence, "chart_data": chart,
	}
	if !routingFields(msg, fields) || !scalarFields(msg, fields) || !arrayFields(msg, fields, meta) {
		return nil, errMalformedMessage
	}
	return msg, nil
}

func (s *Store) messageText(owner, text string, protection any) (string, error) {
	switch protection {
	case nil, "", "standard":
		return text, nil
	case "enhanced":
		// A server version that stores this text plain keeps the row's level when it edits the text.
		if !crypt.IsEnvelope(text) {
			return text, nil
		}
		if s.codec == nil {
			return "", gatedHistory()
		}
		raw, err := s.codec.Open(owner, text)
		if err != nil || !utf8.Valid(raw) {
			return "", gatedHistory()
		}
		return string(raw), nil
	default:
		return "", gatedHistory()
	}
}

func scalarFields(msg chatsessions.Message, fields map[string]any) bool {
	for _, key := range []string{"report_reason", "chat_session_id", "session_id", "data_protection_level",
		"langsmith_run_id", "prompt_name", "prompt_commit", "metadata", "client_message_id", "message_source"} {
		value := optionalText(fields[key])
		if fields[key] != nil && value == nil {
			return false
		}
		msg[key] = value
	}
	for _, key := range []string{"rating", "journal_revision"} {
		msg[key] = fields[key]
		if fields[key] != nil {
			n, ok := laxInt(fields[key])
			if b, isBool := fields[key].(bool); isBool {
				n, ok = 0, true
				if b {
					n = 1
				}
			}
			if !ok {
				return false
			}
			msg[key] = n
		}
	}
	return boolFields(msg, fields)
}

func boolFields(msg chatsessions.Message, fields map[string]any) bool {
	for _, key := range []string{"reported", "from_external_integration"} {
		raw, present := fields[key]
		if !present {
			msg[key] = false
			continue
		}
		value, ok := messageBool(raw)
		if !ok {
			return false
		}
		msg[key] = value
	}
	return true
}

func arrayFields(msg chatsessions.Message, fields, meta map[string]any) bool {
	for _, key := range []string{"memories_id", "files_id"} {
		items, present := fields[key]
		if !present {
			msg[key] = []any{}
			continue
		}
		ids, ok := items.([]any)
		if !ok || !validItems[string](ids) {
			return false
		}
		msg[key] = ids
	}
	blocks, present := fields["content_blocks"]
	if !present {
		blocks = meta["content_blocks"]
		if _, ok := blocks.([]any); !ok {
			blocks = []any{}
		}
	}
	list, ok := blocks.([]any)
	if !ok || !validItems[map[string]any](list) {
		return false
	}
	msg["content_blocks"] = list
	return true
}

func validItems[T any](items []any) bool {
	for _, item := range items {
		if _, ok := item.(T); !ok {
			return false
		}
	}
	return true
}

func routingFields(msg chatsessions.Message, fields map[string]any) bool {
	routed := fields["routed_to_agent_key_id"] != nil
	for _, key := range []string{"routed_to_agent_key_id", "routed_to_agent_name", "delivery_status"} {
		if _, ok := fields[key].(string); !ok && fields[key] != nil {
			return false
		}
		if routed {
			msg[key] = fields[key]
		}
	}
	if routed {
		msg["delivered_at"] = nil
	}
	if value := fields["delivered_at"]; value != nil {
		at, ok := pyDatetime(value)
		if !ok {
			return false
		}
		if routed {
			msg["delivered_at"] = at
		}
	}
	return true
}

func messageBool(raw any) (bool, bool) {
	switch v := raw.(type) {
	case bool:
		return v, true
	case string:
		switch strings.ToLower(v) {
		case "true", "t", "y", "yes", "on", "1":
			return true, true
		case "false", "f", "n", "no", "off", "0":
			return false, true
		}
	case int64, float64:
		n, ok := laxInt(v)
		return n == 1, ok && (n == 0 || n == 1)
	}
	return false, false
}
