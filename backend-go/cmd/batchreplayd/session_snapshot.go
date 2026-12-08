package main

import (
	"context"
	"encoding/json"
	"errors"
	"math"
	"slices"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batchcompare"
	"github.com/BasedHardware/omi/backend-go/internal/conformance/batchstub"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

type settledChunk struct {
	key            session.IdempotencyKey
	owner, session string
	conversation   string
	state          session.State
	route          session.Route
	speech         float64
	paid, deleted  bool
}

func (r *sessionReplay) settled(ctx context.Context) ([]settledChunk, error) {
	rows, err := r.base.pool.Query(ctx, `/* replay-observe */ SELECT c.chunk_key,c.uid,
		COALESCE(c.session_id,''),COALESCE(s.conversation_id,''),c.state,COALESCE(c.route,''),c.speech_seconds,c.paid,s.deleted_at IS NOT NULL
		FROM session_chunks c LEFT JOIN sessions s ON s.uid=c.uid AND s.session_id=c.session_id
		ORDER BY c.capture_start_s,c.chunk_key`)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	var chunks []settledChunk
	for rows.Next() {
		var chunk settledChunk
		if err := rows.Scan(&chunk.key, &chunk.owner, &chunk.session, &chunk.conversation, &chunk.state, &chunk.route, &chunk.speech, &chunk.paid, &chunk.deleted); err != nil {
			return nil, err
		}
		chunks = append(chunks, chunk)
	}
	return chunks, rows.Err()
}

type publishedSegment struct {
	Text  string  `json:"text"`
	Start float64 `json:"start"`
	Scope string  `json:"speaker_id_scope"`
}

func (r *sessionReplay) snapshot(ctx context.Context) (batchcompare.FinalState, int, int, error) {
	state := batchcompare.FinalState{Schema: batchcompare.FinalSchema, Case: r.name, ImplSHA: r.sha, PolicyDigest: r.PolicyDigest(),
		Uploads: []batchcompare.FinalUpload{}, Conversations: []batchcompare.FinalConversation{}}
	rows, err := r.settled(ctx)
	if err != nil {
		return state, 0, 0, err
	}
	chunks := make(map[session.IdempotencyKey]settledChunk)
	documents := make(map[[2]string][]settledChunk)
	committed := 0
	for _, chunk := range rows {
		chunks[chunk.key] = chunk
		if chunk.state == session.Complete {
			committed++
		}
		if chunk.conversation != "" && !chunk.deleted {
			key := [2]string{chunk.owner, chunk.conversation}
			documents[key] = append(documents[key], chunk)
		}
	}
	uploadText := make(map[session.IdempotencyKey][]string)
	for key, members := range documents {
		conversation, err := r.finalConversation(ctx, key, members, uploadText)
		if err != nil {
			return state, 0, 0, err
		}
		if len(conversation.Captures) > 0 {
			state.Conversations = append(state.Conversations, conversation)
		}
	}
	units := 0
	for ref, upload := range r.uploads {
		units += len(upload.input.Captures)
		var text []string
		var speech float64
		metrics := batchcompare.FinalMetrics{}
		for _, key := range upload.keys {
			text = append(text, uploadText[key]...)
			if chunk, found := chunks[key]; found {
				speech += chunk.speech
				addPaid(&metrics, chunk)
			}
		}
		metrics.Text = batchcompare.FinalText([]byte(batchstub.SessionDigestSeed), upload.input.Owner, text)
		metrics.SpeechMS = speechMillis(speech)
		state.Uploads = append(state.Uploads, batchcompare.FinalUpload{Owner: upload.input.Owner, ID: ref, FinalMetrics: metrics})
	}
	return state, committed, units, nil
}

func speechMillis(speech float64) int64 { return int64(math.RoundToEven(speech * 1000)) }

func addPaid(metrics *batchcompare.FinalMetrics, chunk settledChunk) {
	if chunk.paid && chunk.route != session.GPU {
		if metrics.Paid == nil {
			metrics.Paid = make(map[string]int64)
		}
		metrics.Paid[string(chunk.route)]++
	}
}

func (r *sessionReplay) finalConversation(ctx context.Context, id [2]string, members []settledChunk, uploadText map[session.IdempotencyKey][]string) (batchcompare.FinalConversation, error) {
	conversation := batchcompare.FinalConversation{Owner: id[0]}
	fields, found, err := r.readConversation(ctx, id[0], id[1])
	if err != nil || !found {
		return conversation, err
	}
	segments, err := decodePublished(id[0], fields)
	if err != nil {
		return conversation, err
	}
	var transcript []string
	visible := make(map[session.IdempotencyKey]bool)
	var start time.Time
	if startedAt, ok := fields["started_at"].(time.Time); ok {
		start = startedAt
	}
	for _, segment := range segments {
		key := session.IdempotencyKey(strings.TrimPrefix(segment.Scope, "final:batch:"))
		if !slices.ContainsFunc(members, func(chunk settledChunk) bool { return chunk.key == key }) {
			key, err = r.captureOwner(members, float64(start.UnixMicro())/1e6+segment.Start)
			if err != nil {
				return conversation, err
			}
		}
		visible[key] = true
		uploadText[key] = append(uploadText[key], segment.Text)
		transcript = append(transcript, segment.Text)
	}
	var speech float64
	for _, chunk := range members {
		if visible[chunk.key] || len(segments) == 0 {
			captures := r.SpeechCaptures(r.chunks[chunk.key])
			if len(captures) == 0 {
				captures = r.chunks[chunk.key].Captures
			}
			conversation.Captures = append(conversation.Captures, captures...)
			speech += chunk.speech
			addPaid(&conversation.FinalMetrics, chunk)
		}
	}
	conversation.SpeechMS = speechMillis(speech)
	conversation.Text = batchcompare.FinalText([]byte(batchstub.SessionDigestSeed), id[0], transcript)
	return conversation, nil
}

func (r *sessionReplay) captureOwner(members []settledChunk, at float64) (session.IdempotencyKey, error) {
	if len(members) == 1 {
		return members[0].key, nil
	}
	var key session.IdempotencyKey
	for _, member := range members {
		input := r.chunks[member.key]
		if input.Start <= at && at < input.End {
			if key != "" {
				return "", errors.New("ambiguous source for published segment")
			}
			key = member.key
		}
	}
	if key == "" {
		return "", errors.New("published segment has no capture source")
	}
	return key, nil
}

func (r *sessionReplay) readConversation(ctx context.Context, uid, id string) (map[string]any, bool, error) {
	ref, err := docstore.Doc("users", uid, "conversations", id)
	if err != nil {
		return nil, false, err
	}
	var fields map[string]any
	err = r.base.queue.Tenant(ctx, uid, func(scope *queue.Scope) error {
		return r.base.observer.Fenced(ctx, scope.Admitting(), uid, func(tx *docstore.Tx) error {
			_, readErr := tx.Get(ref, &fields)
			return readErr
		})
	})
	if errors.Is(err, queue.ErrErased) || errors.Is(err, docstore.ErrOwnerDeleting) {
		return nil, false, nil
	}
	return fields, fields != nil, err
}

func decodePublished(uid string, fields map[string]any) ([]publishedSegment, error) {
	stored := fields["transcript_segments"]
	if stored == nil {
		return nil, nil
	}
	compressed := fields["transcript_segments_compressed"] == true
	if data, ok := stored.([]byte); ok && compressed {
		stored = map[string][]byte{"base64": data}
	}
	raw, err := json.Marshal(stored)
	if err != nil {
		return nil, err
	}
	transcript, err := (crypt.Codec{}).Decode(uid, crypt.Transcript{Compressed: compressed, Segments: raw})
	if err != nil {
		return nil, err
	}
	segments := make([]publishedSegment, len(transcript))
	for i, segment := range transcript {
		if decodeErr := json.Unmarshal(segment, &segments[i]); decodeErr != nil {
			return nil, decodeErr
		}
	}
	return segments, nil
}
