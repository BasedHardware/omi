package livepoll

import (
	"context"
	"encoding/json"
	"net/http"
	"strconv"
	"strings"
	"time"

	"golang.org/x/oauth2/google"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/cloudtasks"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/convwire"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/rowprep"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/storedcodec"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/convwritestore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/cloudhttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func bindFinish(s *convwritestore.Store) {
	s.CorrectedTranscript = func(tx *docstore.Tx, uid, id string, segments []any) ([]any, bool) {
		return corrected(tx, s, uid, id, segments)
	}
	s.FinalBody = func(row map[string]any) (json.RawMessage, error) { return convwire.Encode(readmodel.Served(row)) }
	s.FinalTranscript = func(tx *docstore.Tx, uid, id string, row map[string]any) ([]any, bool) {
		t := storedcodec.Transcript(s.Codec, uid, row, func(m map[string]any) ([]any, error) {
			keys, ok := m["parts"].([]any)
			if !ok {
				return nil, storedcodec.ErrUndecodable
			}
			parts := make([]any, 0, len(keys))
			for _, k := range keys {
				name, valid := k.(string)
				if !valid {
					return nil, storedcodec.ErrUndecodable
				}
				ref, err := docstore.Doc("users", uid, "conversations", id, "transcript_parts", name)
				if err != nil {
					return nil, err
				}
				var part map[string]any
				if _, err = tx.Get(ref, &part); err != nil {
					return nil, err
				}
				parts = append(parts, part["blob"])
			}
			return parts, nil
		})
		return t.Segments, t.Outcome == "ok"
	}
}

func taskToken(ctx context.Context) (string, error) {
	ts, err := google.DefaultTokenSource(ctx, "https://www.googleapis.com/auth/cloud-platform")
	if err != nil {
		return "", err
	}
	token, err := ts.Token()
	if err != nil {
		return "", err
	}
	return token.AccessToken, nil
}

// BindDispatch uses an explicit loopback endpoint for parity sessions.
func BindDispatch(s *convwritestore.Store, get func(string) string, local string) {
	mode := func(k string) string { return strings.ToLower(strings.TrimSpace(get(k))) }
	off := func(k string) bool {
		switch mode(k) {
		case "false", "off", "0", "no":
			return true
		}
		return false
	}
	s.ProjectionOff = mode("CLIENT_SUMMARIES_AT_CAP_ENABLED") == "false"
	s.LedgerOff = off("PIPELINE_LEDGER")
	s.NotesV2 = off("CONVERSATION_NOTES_AGENT_ENABLED") && mode("LISTEN_FINALIZATION_NOTES_V2_ADMISSION") == "on"
	s.EarlyFinish = mode("CONVERSATIONS_V3_FAST_FINISH")
	if off("CONVERSATIONS_V3_BATCH_MANUAL_END") {
		s.EarlyFinish = "off"
	}
	if get("LISTEN_FINALIZATION_DISPATCH_MODE") != "cloud_tasks" {
		return
	}
	stale, err := strconv.Atoi(get("LISTEN_FINALIZATION_RECONCILE_STALE_SECONDS"))
	if err != nil {
		stale = 300
	}
	s.ReconcileAfter = time.Duration(max(30, stale)) * time.Second
	sa := get("LISTEN_FINALIZATION_TASKS_INVOKER_SA")
	if sa == "" {
		sa = get("SYNC_TASKS_INVOKER_SA")
	}
	origin := "https://cloudtasks.googleapis.com"
	token := taskToken
	if local != "" {
		origin = local
		token = func(context.Context) (string, error) { return "local-parity", nil }
	}
	dispatcher, err := cloudtasks.New(cloudtasks.Config{
		Endpoint: cloudhttp.Config{HTTP: &http.Client{}, BaseURL: origin, Timeout: 5 * time.Second}, Token: token,
		Project: get("SYNC_TASKS_PROJECT"), Location: get("SYNC_TASKS_LOCATION"), Queue: get("LISTEN_FINALIZATION_TASKS_QUEUE"),
		Target: get("LISTEN_FINALIZATION_TASKS_HANDLER_URL"), ServiceAccount: sa, Audience: get("LISTEN_FINALIZATION_TASKS_OIDC_AUDIENCE"),
	})
	if err == nil {
		s.Dispatch = dispatcher.Dispatch
	}
}

// The bind must use the correction document in the same transaction as the source.
func corrected(tx *docstore.Tx, s *convwritestore.Store, uid, id string, segments []any) ([]any, bool) {
	ref, err := docstore.Doc("users", uid, "transcript_corrections", id)
	if err != nil {
		return nil, false
	}
	var doc map[string]any
	if found, e := tx.Get(ref, &doc); e != nil || !found {
		return nil, false
	}
	entries, valid := doc["source"].([]any)
	if envelope, ok := doc["source"].(map[string]any); ok {
		ciphertext, isText := envelope["review_encrypted_v1"].(string)
		if !isText {
			return nil, false
		}
		raw, e := s.Codec.Open(uid, ciphertext)
		valid = e == nil && json.Unmarshal(raw, &entries) == nil && entries != nil
	}
	if !valid || len(entries) > 10000 {
		return nil, false
	}
	facts := readmodel.OwnerFacts{Overlay: func(string, any) ([]any, error) { return entries, nil }}
	transcript := readmodel.Transcript{Outcome: "ok", Segments: segments}
	source := readmodel.Stored{ID: id, Fields: map[string]any{"id": id, "has_transcript_corrections": true}}
	reveal := func(raw any, compressed bool) (any, error) {
		return storedcodec.RevealJSON(s.Codec, uid, raw, compressed)
	}
	row, present, e := rowprep.Prepare(source, transcript, uid, s.Codec, reveal, facts, s.Clock.Now())
	if e != nil || !present {
		return nil, false
	}
	projected, ok := row["transcript_segments"].([]any)
	if !ok || len(projected) != len(segments) {
		return nil, false
	}
	// A successful projection marks every line. The read fallback strips this marker.
	for _, raw := range projected {
		segment, ok := raw.(map[string]any)
		if !ok || segment["original_text"] == nil {
			return nil, false
		}
	}
	return projected, true
}
