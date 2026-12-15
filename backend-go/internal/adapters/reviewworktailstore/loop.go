package reviewworktailstore

import (
	"bytes"
	"compress/zlib"
	"context"
	"encoding/hex"
	"encoding/json"
	"io"
	"regexp"
	"slices"
	"strings"
	"time"

	api "github.com/BasedHardware/omi/backend-go/internal/api/reviewworktail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func (t *transaction) unpack(v any) any {
	text, ok := v.(string)
	if !ok {
		return v
	}
	data, err := t.codec.Open(t.owner, text)
	t.fail(err)
	compressed, err := hex.DecodeString(string(data))
	t.fail(err)
	reader, err := zlib.NewReader(bytes.NewReader(compressed))
	if err != nil {
		t.fail(err)
		return nil
	}
	raw, err := io.ReadAll(io.LimitReader(reader, 8<<20))
	t.fail(err)
	t.fail(reader.Close())
	var decoded any
	t.fail(json.Unmarshal(raw, &decoded))
	return decoded
}

func (t *transaction) pack(v any) string {
	raw, err := json.Marshal(v)
	t.fail(err)
	var buf bytes.Buffer
	writer := zlib.NewWriter(&buf)
	_, err = writer.Write(raw)
	t.fail(err)
	t.fail(writer.Close())
	sealed, err := t.codec.Seal(t.owner, []byte(hex.EncodeToString(buf.Bytes())))
	t.fail(err)
	return sealed
}

func (s *Store) loop(ctx context.Context, c apix.Call, q request) (doc, error) {
	var taskID string
	result, err := s.run(ctx, c, func(t *transaction) (doc, error) {
		taskID = ""
		day := t.get("open_loop_cards", q.Day)
		cards := array(t.unpack(day["data"]))
		for _, v := range cards {
			card := obj(v)
			if card["id"] != q.ID {
				continue
			}
			if card["state"] != "pending" {
				return nil, api.Conflict("open_loop_card_already_answered")
			}
			state := str(q.Body["action"])
			if state == "drop" {
				state = "dropped"
			}
			card["state"], card["answered_at"] = state, t.now.Format(time.RFC3339Nano)
			day["data"], day["data_compressed"] = t.pack(cards), true
			t.put(day, "open_loop_cards", q.Day)
			taskID = t.updateLoop(card, state)
			return doc{"date": q.Day, "card_id": q.ID, "state": state}, nil
		}
		return nil, api.Missing("open_loop_card_not_found")
	})
	if err == nil && taskID != "" {
		// A reminder failure cannot undo an owner's committed answer.
		completeBestEffort(ctx, c, s.effects, taskID)
	}
	return result, err
}

func (t *transaction) updateLoop(card doc, state string) string {
	id := str(card["loop_id"])
	if id == "" {
		return ""
	}
	d := t.get("open_loops", id)
	loop := obj(t.unpack(d["data"]))
	if loop == nil || slices.Contains([]string{"resolved", "dropped", "expired"}, str(loop["status"])) {
		return ""
	}
	day := t.now.Format(time.DateOnly)
	var taskID string
	if state == "remind" {
		loop["snoozed_until"] = t.now.AddDate(0, 0, 2).Format(time.DateOnly)
	} else {
		evidence := "owner dropped the card"
		if state == "done" {
			state, evidence = "resolved", "owner answered done"
			if loop["task_link"] == "model" && namesTask(str(card["question"]), str(loop["linked_task_title"])) {
				taskID = str(loop["linked_task_id"])
			}
		} else {
			neg := append(array(loop["negative_examples"]), doc{"date": day, "question": card["question"], "value": card["value"]})
			loop["negative_examples"] = neg[max(0, len(neg)-3):]
		}
		history := append(array(loop["history"]), doc{"date": day, "status": state, "evidence": evidence})
		loop["history"], loop["status"], loop["last_activity_at"] = history[max(0, len(history)-10):], state, t.now.Format(time.RFC3339Nano)
	}
	d["data"], d["data_compressed"], d["status"], d["last_activity_at"] = t.pack(loop), true, loop["status"], loop["last_activity_at"]
	t.put(d, "open_loops", id)
	return taskID
}

func tokens(s string) map[string]bool {
	out := map[string]bool{}
	for _, word := range regexp.MustCompile("[a-z0-9]+").FindAllString(strings.ToLower(s), -1) {
		if len(word) > 2 && !slices.Contains([]string{"the", "and", "for", "with", "are", "this", "that"}, word) {
			out[word] = true
		}
	}
	return out
}

func namesTask(question, title string) bool {
	name, words := tokens(title), tokens(question)
	n := 0
	for w := range name {
		if words[w] {
			n++
		}
	}
	return len(name) > 0 && n*5 >= len(name)*4
}

func completeBestEffort(ctx context.Context, c apix.Call, e Effects, id string) {
	if err := e.CompleteTask(ctx, c, id); err != nil {
		return
	}
}
