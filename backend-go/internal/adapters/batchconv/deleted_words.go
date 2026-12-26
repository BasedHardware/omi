package batchconv

import (
	"cmp"
	"context"
	"encoding/json"
	"math"
	"slices"

	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// DeletedWords takes apart each chunk that has words its owner deleted: what its session may show, and what waits
// to be asked for (Store.hideWords). Another chunk is absent from the answer.
//
// A chunk that was taken apart before is not looked at again: what its owner deletes later takes no words from a
// conversation that already shows them. Words that an operator brings back are looked at once more, because another
// deletion may cover them too.
func (s SessionWriter) DeletedWords(ctx context.Context, a queue.Admitting, row session.Session, chunks []session.Chunk) (map[session.IdempotencyKey]session.DeletedWords, error) {
	r, err := s.deletedWhile(ctx, a, row, chunks)
	if err != nil || r == nil || len(r.marks) == 0 {
		return nil, err
	}
	found := map[session.IdempotencyKey]session.DeletedWords{}
	for _, c := range chunks {
		var meta session.Metadata
		if len(c.Metadata) > 0 && json.Unmarshal(c.Metadata, &meta) != nil {
			return nil, session.ErrInvalid
		}
		media, decodeErr := decodeSpeech(c, meta, "")
		if decodeErr != nil || meta.TakenApart {
			continue // Publication leaves an unreadable chunk out.
		}
		gone, deleted, sure := s.deletedIn(r, media, meta.ClientDeviceID)
		if !slices.Contains(gone, true) {
			continue
		}
		part, partErr := takeApart(c, meta, media, gone)
		if partErr != nil {
			return nil, partErr
		}
		part.At, part.By, part.Sure = deleted.at, deleted.by, sure
		found[c.Key] = part
	}
	return found, nil
}

// deletedIn tells which words lie in deleted time, or in time that may have been deleted. It is certain when all of
// them lie in time that was surely deleted, without the clock margin.
func (s SessionWriter) deletedIn(r *deletedReader, media rules.AssignmentMedia, device string) (gone []bool, deleted deletedTime, certain bool) {
	first, last := math.Inf(1), math.Inf(-1)
	for _, word := range media.Words {
		first, last = min(first, media.CaptureAt+word.Start), max(last, media.CaptureAt+word.End)
	}
	if first > last {
		return nil, deletedTime{}, false
	}
	deleted = r.at(device, first, last)
	sure := within(media, deleted.known)
	gone = within(media, slices.Concat(deleted.known, deleted.possible))
	switch left := count(gone); {
	case left == 0:
	case left > count(sure):
		s.count("deleted_speech", "held", 1)
	case left < len(media.Words):
		s.count("deleted_speech", "partly_deleted", 1)
	default:
		s.count("deleted_speech", "deleted", 1)
	}
	return gone, deleted, count(within(media, deleted.exact)) == count(gone)
}

// within tells for each word whether its middle lies in one of the spans.
func within(media rules.AssignmentMedia, spans []timeSpan) []bool {
	found := make([]bool, len(media.Words))
	for i, word := range media.Words {
		middle := media.CaptureAt + (word.Start+word.End)/2
		found[i] = slices.ContainsFunc(spans, func(span timeSpan) bool { return span.start <= middle && middle < span.end })
	}
	return found
}

func count(gone []bool) (n int) {
	for _, out := range gone {
		if out {
			n++
		}
	}
	return n
}

// takeApart makes two chunks of one. Each has its own words and the time of the other ones, whose sound is not
// saved with it.
func takeApart(c session.Chunk, meta session.Metadata, media rules.AssignmentMedia, gone []bool) (session.DeletedWords, error) {
	kept := make([]bool, len(gone))
	for i := range gone {
		kept[i] = !gone[i]
	}
	var part session.DeletedWords
	var err error
	if part.Hidden, err = onlyWords(c.Result, gone); err != nil {
		return part, err
	}
	if slices.Contains(kept, true) {
		if part.Shown, err = onlyWords(c.Result, kept); err != nil {
			return part, err
		}
	}
	part.ShownWithout = append(slices.Clone(meta.DeletedTime), between(media, gone)...)
	// What the hidden words need to become a conversation of their own. They keep no tie to the upload, to its
	// allowance or to the recording it belonged to.
	part.Metadata, err = json.Marshal(session.Metadata{
		Returned: true, DeletedTime: append(slices.Clone(meta.DeletedTime), between(media, kept)...),
		Language: meta.Language, Source: meta.Source, ClientDeviceID: meta.ClientDeviceID, ClientPlatform: meta.ClientPlatform,
		Geolocation: meta.Geolocation, Locked: meta.Locked, V3: meta.V3, Funding: meta.Funding,
		EngineEpoch: meta.EngineEpoch, PrivacyGeneration: meta.PrivacyGeneration,
	})
	return part, err
}

// onlyWords is a result with some of its words.
func onlyWords(result json.RawMessage, want []bool) (json.RawMessage, error) {
	var fields map[string]json.RawMessage
	var words []json.RawMessage
	if err := json.Unmarshal(result, &fields); err != nil {
		return nil, err
	}
	if err := json.Unmarshal(fields["words"], &words); err != nil {
		return nil, err
	}
	if len(words) != len(want) {
		return nil, session.ErrInvalid
	}
	some := make([]json.RawMessage, 0, len(words))
	for i, word := range words {
		if want[i] {
			some = append(some, word)
		}
	}
	raw, err := json.Marshal(some)
	if err != nil {
		return nil, err
	}
	fields["words"] = raw
	return json.Marshal(fields)
}

// between is the time around the words that are gone, from the last word that stays to the next one, so that no
// sound in between is left either.
func between(media rules.AssignmentMedia, gone []bool) [][2]float64 {
	order := make([]int, len(media.Words))
	for i := range order {
		order[i] = i
	}
	slices.SortStableFunc(order, func(a, b int) int {
		return cmp.Compare(media.Words[a].Start+media.Words[a].End, media.Words[b].Start+media.Words[b].End)
	})
	var spans [][2]float64
	start, open := 0.0, false
	for _, i := range order {
		word := media.Words[i]
		if gone[i] {
			open = true
			continue
		}
		if open {
			spans = append(spans, [2]float64{start, max(start, word.Start)})
		}
		start, open = max(start, word.End), false
	}
	if open {
		spans = append(spans, [2]float64{start, max(start, media.AudioSeconds, media.Words[order[len(order)-1]].End)})
	}
	return spans
}

// DeletedSound returns the time of a published chunk, in seconds from its start, whose sound is not saved, because its
// words are not in this conversation.
func DeletedSound(c session.Chunk) [][2]float64 {
	var meta session.Metadata
	if len(c.Metadata) > 0 && json.Unmarshal(c.Metadata, &meta) != nil {
		return nil
	}
	return meta.DeletedTime
}
