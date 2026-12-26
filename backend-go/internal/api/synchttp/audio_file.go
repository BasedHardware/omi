package synchttp

import (
	"context"
	"slices"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// AudioFileName serves artifact downloads and recording aliases.
const AudioFileName = "synchttp-audio-file"

// AudioFileUnit uses the incumbent stream only for raw source reads and oversized artifacts.
func AudioFileUnit(p AudioPorts) apix.Unit {
	const path = audio + "{audio_file_id}"
	policy := routePolicy("GET", path)
	policy.Headers = append(policy.Headers, "X-App-Platform", "X-App-Version")
	policy.AuthActivity = apix.AuthWithActivityHooks
	policy.StreamUpload = true
	policy.MaxBodyBytes = 1
	handle := apix.Typed(func(in apix.Input) (PlaybackRequest, *apix.Error) {
		r, issue := playbackRequest(in)
		r.FileID, r.Format, r.Range = in.Path("audio_file_id"), "wav", in.Header("Range")
		if len(in.Query("format")) != 0 {
			r.Format = query(in, "format")
		}
		return r, issue
	}, p.audioFile, func(o output) output { return o })
	return apix.Unit{Name: AudioFileName, Reasons: []apix.Reason{"sync_response"}, Routes: []apix.Route{{Method: "GET", Pattern: path, Policy: policy, Handle: handle}}}
}

func (p AudioPorts) audioFile(ctx context.Context, c apix.Call, r PlaybackRequest) (output, error) {
	if r.Format != "wav" && r.Format != "pcm" {
		return reply(422, fields{"detail": []fields{{"loc": []string{"query", "format"}, "type": "string_pattern_mismatch", "msg": "String should match pattern '^(wav|pcm)$'", "input": r.Format, "ctx": fields{"pattern": "^(wav|pcm)$"}}}}), nil
	}
	row, o, err := p.owner(ctx, c, r)
	if err != nil || o.Status != 0 {
		return o, err
	}
	absent := detail(404, "Audio file not found in conversation")
	if strings.HasPrefix(r.FileID, "bp_wh_") {
		if slices.Contains(originalIDs(row), r.FileID) {
			return output{ForwardUpload: true}, nil
		}
		return absent, nil
	}
	for _, file := range audioFiles(row) {
		if file["id"] != r.FileID && !slices.Contains(items(file["legacy_ids"]), any(r.FileID)) {
			continue
		}
		r.FileID = plain(file["id"])
		if plain(file["recording_id"]) != "" {
			p.Artifacts = p.Artifacts.ForOwner(ctx, c)
			return p.aliasResponse(ctx, c, r)
		}
		if len(items(file["chunk_timestamps"])) == 0 {
			return detail(500, "Audio file has no chunk timestamps"), nil
		}
		if r.Format == "pcm" {
			return output{ForwardUpload: true}, nil
		}
		if strings.ContainsAny(r.Conversation+r.FileID, "\r\n/") {
			return absent, nil
		}
		p.Artifacts = p.Artifacts.ForOwner(ctx, c)
		return p.rendition(ctx, c, r, file, plain(row["playback_eager_epoch"])), nil
	}
	return absent, nil
}

func (p AudioPorts) aliasResponse(ctx context.Context, c apix.Call, r PlaybackRequest) (output, error) {
	row, o, err := p.refresh(ctx, c, r.Conversation)
	if err != nil || o.Status != 0 {
		return o, err
	}
	entry, err := p.conversationURL(ctx, c, r.Conversation, row, row["recording_pieces"] != nil)
	if err != nil {
		return output{}, err
	}
	poll := 3000
	return download(r, Playback{Location: plain(entry["signed_url"]), State: plain(entry["status"]), Poll: &poll}), nil
}

func (p AudioPorts) rendition(ctx context.Context, c apix.Call, r PlaybackRequest, file fields, epoch string) output {
	failed := detail(500, "Failed to download audio file")
	for _, legacy := range []bool{false, true} {
		if legacy {
			signed, err := p.Artifacts.Signed(ctx, c, r.Conversation, r.FileID, true)
			if err != nil {
				return failed
			}
			if signed == "" {
				break
			}
		}
		data, large, err := p.Artifacts.Download(ctx, c, r.Conversation, r.FileID, legacy)
		if err != nil {
			return failed
		}
		if large {
			return output{ForwardUpload: true}
		}
		if data != nil {
			return download(r, renditionBytes(data, legacy))
		}
	}
	unavailable, retry, err := p.Artifacts.Failure(ctx, c, r.Conversation, r.FileID, "")
	if err != nil {
		return failed
	}
	if unavailable && retry == "" {
		return detail(404, "Audio is unavailable")
	}
	p.enqueue(ctx, c, r.Conversation, file, "sync_download", epoch, retry)
	return reply(202, fields{"status": "pending", "poll_after_ms": 3000})
}

func renditionBytes(data []byte, legacy bool) Playback {
	if legacy {
		return Playback{Audio: data, ContentType: "audio/wav", Extension: "wav"}
	}
	return Playback{Audio: data, ContentType: "audio/mpeg", Extension: "mp3"}
}
