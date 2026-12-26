package main

import (
	"context"
	"encoding/json"
	"errors"
	"slices"
	"strconv"
	"strings"
	"time"

	"github.com/google/uuid"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/listenlive"
	"github.com/BasedHardware/omi/backend-go/internal/stream/listen/soniox"
)

func (r *liveRun) clientFrame(ctx context.Context, frame soniox.Frame, responses <-chan soniox.Frame) error {
	if frame.Binary {
		if r.service == "custom" {
			return listenlive.ErrFenced
		}
		if r.cut {
			if err := r.rollover(ctx); err != nil {
				return err
			}
		}
		return r.audio(ctx, frame.Data)
	}
	var msg map[string]any
	if json.Unmarshal(frame.Data, &msg) != nil {
		// ListenReceiver ignores malformed text and continues reading audio.
		msg = nil
	}
	switch msg["type"] {
	case "suggested_transcript":
		if r.service == "custom" {
			return r.suggested(ctx, frame.Data)
		}
	case "capture_evidence_frame":
		r.claim = frame.Data
	case "image_chunk":
		return r.imageChunk(msg)
	case "client_state":
		if r.browser != nil && msg["mobile_batch_capability_v1"] == true {
			return r.WriteJSON(map[string]any{"type": "service_status", "status": "mobile_batch_admission", "mobile_standard_batch": false, "end_silence_seconds": 120})
		}
	case "finalization_reason":
		if reason, ok := msg["reason"].(string); ok {
			switch reason {
			case "user_stop", "finish_and_continue", "meeting_started", "meeting_ended", "max_duration_rotation", "crash_recovery", "retry":
				r.reason = reason
			}
		}
	case "end_checkpoint":
		return r.endControl(ctx, msg, responses)
	}
	return nil
}

func (r *liveRun) rollover(ctx context.Context) error {
	if r.browser == nil || r.idle || r.replaced || r.service != "soniox" {
		return listenlive.ErrFenced
	}
	bounded, cancel := context.WithTimeout(ctx, 5*time.Second)
	defer cancel()
	b, err := r.writer.Rollover(bounded, r.receipts, r.arm)
	if err != nil {
		return err
	}
	if err = sendSession(r.client, b); err != nil {
		return err
	}
	r.cut = false
	return nil
}

func (r *liveRun) endControl(ctx context.Context, msg map[string]any, responses <-chan soniox.Frame) error {
	id, ok := msg["end_id"].(string)
	if !ok || len(id) != 36 || msg["version"] != float64(1) && msg["version"] != true {
		return nil
	}
	parsed, valid := checkpointID(id)
	if !valid {
		return nil
	}
	r.cut = true
	r.retire = nil
	status, err := r.writer.Checkpoint(ctx, r.receipts, parsed, func(bounded context.Context) (int, error) {
		return r.checkpoint(bounded, responses)
	})
	if err != nil {
		return err
	}
	return r.WriteJSON(map[string]any{"type": "end_checkpoint_ack", "end_id": parsed, "status": status})
}

// Hold subsequent client frames until all final callbacks preceding <fin>
// have committed. A second End with the same ID reads the receipt.
func (r *liveRun) checkpoint(ctx context.Context, responses <-chan soniox.Frame) (int, error) {
	if r.service == "modulate" || r.service == "custom" {
		return 0, errors.ErrUnsupported
	}
	frame, err := r.flushFrame()
	if err != nil {
		return 0, err
	}
	if err = writeProvider(r.provider, frame); err != nil {
		return 0, err
	}
	count := 0
	for {
		select {
		case <-ctx.Done():
			return count, ctx.Err()
		case data, ok := <-responses:
			if !ok {
				return count, soniox.ErrProvider
			}
			out, err := r.response(data.Data)
			if err != nil || out.Finished {
				return count, soniox.ErrProvider
			}
			if err = r.persist(ctx, out); err != nil {
				return count, err
			}
			count += wordCount(out)
			if out.Checkpoint {
				return count, nil
			}
		}
	}
}

var errImage = errors.New("invalid image chunk")

type partialImage struct {
	id        string
	created   time.Time
	seen      []bool
	remaining int
}

func chunkIndex(v any) int {
	switch x := v.(type) {
	case float64:
		if float64(int(x)) == x {
			return int(x)
		}
	case string:
		if n, err := strconv.Atoi(strings.TrimSpace(x)); err == nil {
			return n
		}
	case bool:
		if x {
			return 1
		}
		return 0
	}
	return -1
}

// Replay tracks membership only. A completed upload requires the photo service.
func (r *liveRun) imageChunk(msg map[string]any) error {
	id, idOK := msg["id"].(string)
	data, dataOK := msg["data"].(string)
	index, total := chunkIndex(msg["index"]), chunkIndex(msg["total"])
	if !idOK || id == "" || !dataOK || data == "" || index < 0 || index >= total || total > 4096 {
		return errImage
	}
	now := r.wall.Now()
	if now.Sub(r.lastCleanup) >= 2*time.Second {
		r.lastCleanup = now
		r.images = slices.DeleteFunc(r.images, func(img partialImage) bool { return now.Sub(img.created) > time.Minute })
	}
	i := slices.IndexFunc(r.images, func(img partialImage) bool { return img.id == id })
	if i < 0 {
		if len(r.images) == 50 {
			r.images = slices.Delete(r.images, 0, 1)
		}
		i = len(r.images)
		r.images = append(r.images, partialImage{id, now, make([]bool, total), total})
	}
	img := &r.images[i]
	if len(img.seen) != total {
		return errImage
	}
	if !img.seen[index] {
		img.seen[index] = true
		img.remaining--
	}
	if img.remaining == 0 {
		return listenlive.ErrFenced
	}
	return nil
}

func wordCount(out soniox.Result) int {
	n := 0
	for _, batch := range out.Batches {
		n += len(batch)
	}
	return n
}

func checkpointID(id string) (string, bool) {
	hex := strings.ReplaceAll(id, "-", "")
	if len(hex) != 32 {
		return "", false
	}
	parsed, err := uuid.Parse(hex)
	return parsed.String(), err == nil && parsed.Version() == 4 && parsed.Variant() == uuid.RFC4122
}

func (r *liveRun) suggested(ctx context.Context, frame []byte) error {
	var msg struct {
		Provider string           `json:"stt_provider"`
		Segments []soniox.Segment `json:"segments"`
	}
	if json.Unmarshal(frame, &msg) != nil {
		return listenlive.ErrFenced
	}
	if len(msg.Segments) == 0 {
		return nil
	}
	if r.cut || len(msg.Segments) > 1 {
		return listenlive.ErrFenced
	}
	if msg.Provider == "" {
		msg.Provider = "custom"
	}
	msg.Segments[0].Provider = msg.Provider
	return r.persist(ctx, soniox.Result{Batches: [][]soniox.Segment{msg.Segments}})
}
