package speakerstail

import (
	"context"
	"encoding/binary"
	"errors"
	"math"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func (p Ports) reject(ctx context.Context, c apix.Call, r Rejection) (Conversation, error) {
	v, err := p.Speakers.Reject(ctx, c, r)
	if errors.Is(err, ErrStale) {
		return nil, refusal(409, "The speaker cannot be updated right now.")
	}
	if e := mapped(err, "Conversation or speaker not found"); e != nil {
		if _, ok := errors.AsType[*apix.Error](e); ok {
			return nil, e
		}
		return nil, refusal(500, "Failed to update the speaker")
	}
	return v, nil
}

func (p Ports) matches(ctx context.Context, c apix.Call, id string) (Matches, error) {
	v, err := p.Speakers.Matches(ctx, c, id)
	if errors.Is(err, ErrMarkers) {
		e := refusal(503, "Conversation temporarily unavailable")
		e.Header = map[string]string{"Retry-After": "2"}
		return Matches{}, e
	}
	if err != nil && !errors.Is(err, ErrMissing) && !errors.Is(err, ErrBusy) {
		return Matches{}, refusal(500, "Failed to load voice matches")
	}
	if v == nil {
		v = []Match{}
	}
	return Matches{v}, mapped(err, "Person not found")
}

func (p Ports) prompts(ctx context.Context, c apix.Call, excerpt bool) (PromptSet, error) {
	v, err := p.Speakers.Prompts(ctx, c, excerpt)
	for i := range v.Prompts {
		if v.Prompts[i].Candidates == nil {
			v.Prompts[i].Candidates = []Candidate{}
		}
		if v.Prompts[i].SuggestedPersonIDs == nil {
			v.Prompts[i].SuggestedPersonIDs = []string{}
		}
	}
	if v.Prompts == nil {
		v.Prompts = []Prompt{}
	}
	return v, mapped(err, "Conversation not found")
}

func (p Ports) answer(ctx context.Context, c apix.Call, r Answer) (AnswerResult, error) {
	v, err := p.Speakers.Answer(ctx, c, r)
	if errors.Is(err, ErrStale) {
		return v, refusal(409, "Speaker tag prompt answer could not be applied")
	}
	if v.SegmentIdentities == nil {
		v.SegmentIdentities = []Identity{}
	}
	return v, mapped(err, "Person or conversation not found")
}

func (p Ports) restore(ctx context.Context, c apix.Call, r Speaker) (struct{}, error) {
	err := p.Speakers.Restore(ctx, c, r)
	if errors.Is(err, ErrReceipt) {
		return struct{}{}, &apix.Error{Status: 500, Reason: "speaker_refused", Raw: []byte("Internal Server Error"), Header: map[string]string{"Content-Type": "text/plain; charset=utf-8"}}
	}
	return struct{}{}, mapped(err, "Voice not found")
}

func (p Ports) settings(ctx context.Context, c apix.Call, r Patch) (Settings, error) {
	v, err := p.Speakers.Settings(ctx, c, r)
	if errors.Is(err, ErrWriteGate) {
		e := refusal(503, "account_gate_busy")
		e.Header = map[string]string{"Retry-After": "2"}
		return Settings{}, e
	}
	if errors.Is(err, ErrBusy) {
		return Settings{}, mapped(err, "Account not found")
	}
	if err != nil {
		return Settings{}, &apix.Error{Status: 500, Reason: "speaker_refused", Raw: []byte("Internal Server Error"), Header: map[string]string{"Content-Type": "text/plain; charset=utf-8"}}
	}
	return v, nil
}

func (p Ports) clip(ctx context.Context, c apix.Call, w Window) (Audio, error) {
	pcm, err := p.Speakers.Clip(ctx, c, w)
	switch {
	case errors.Is(err, ErrMismatch):
		return Audio{}, refusal(404, "No matching speech stored for this part of the conversation")
	case errors.Is(err, ErrNoAudio), err == nil && len(pcm) == 0:
		return Audio{}, refusal(404, "No audio stored for this part of the conversation")
	case errors.Is(err, ErrStale):
		return Audio{}, refusal(409, "Owner excerpt bounds changed")
	case err != nil:
		return Audio{}, mapped(err, "Conversation not found")
	case len(pcm) > 12*32000 || len(pcm)%2 != 0:
		return Audio{}, ErrMismatch
	}
	wav := []byte("RIFF....WAVEfmt \x10\x00\x00\x00\x01\x00\x01\x00\x80>\x00\x00\x00}\x00\x00\x02\x00\x10\x00data....")
	n := uint32(len(pcm) & 0xfffff)
	binary.LittleEndian.PutUint32(wav[4:], 36+n)
	binary.LittleEndian.PutUint32(wav[40:], n)
	return Audio{append(wav, pcm...), "audio/wav", math.RoundToEven(float64(n)/32) / 1000}, nil
}

func (p Ports) transcript(ctx context.Context, c apix.Call, id PickerQuery) (Transcript, error) {
	v, err := p.Speakers.Transcript(ctx, c, id)
	if errors.Is(err, ErrMarkers) {
		return v, refusal(503, "Conversation temporarily unavailable")
	}
	if err != nil {
		if e, ok := errors.AsType[*apix.Error](mapped(err, "Conversation not found")); ok {
			return v, e
		}
		return v, &apix.Error{Status: 500, Reason: "speaker_refused", Raw: []byte("Internal Server Error"), Header: map[string]string{"Content-Type": "text/plain; charset=utf-8"}}
	}
	return v, nil
}

func (p Ports) rename(ctx context.Context, c apix.Call, r Edit) (Changes, error) {
	if p.RenameDisabled {
		return Changes{}, refusal(409, "recording_speaker_rename_disabled")
	}
	members := map[string]bool{}
	count := 0
	for _, s := range r.Selections {
		members[s.ConversationID] = true
		count += len(s.SegmentIDs)
	}
	if len(members) > 64 || count > 10000 {
		return Changes{}, mapped(ErrLimit, "")
	}
	v, err := p.Speakers.Rename(ctx, c, r)
	if errors.Is(err, ErrStale) {
		return v, refusal(409, map[string]string{"code": "stale_speaker", "message": "Speaker changed. Select the lines again."})
	}
	return v, mapped(err, "Conversation not found")
}
