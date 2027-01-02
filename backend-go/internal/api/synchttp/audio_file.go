package synchttp

import (
	"context"
	"encoding/binary"
	"errors"
	"fmt"
	"io"
	"slices"
	"strconv"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// AudioFileName serves artifact downloads and recording aliases.
const AudioFileName = "synchttp-audio-file"

// ErrFLACUnavailable prevents a partial recording when the decoder cannot run.
var ErrFLACUnavailable = errors.New("FLAC decoder unavailable")

// FilePorts connects file-only reads to the same owner and task policy as playback polling.
type FilePorts struct {
	AudioPorts
	PCM      func(context.Context, apix.Call, string, []any) (io.ReadCloser, int64, error)
	Original func(context.Context, apix.Call, string, string) ([]byte, error)
}

type fileArtifacts interface {
	PlaybackArtifacts
	Download(context.Context, apix.Call, string, string, bool) (io.ReadCloser, int64, error)
}

// AudioFileUnit serves one recording alias, retained original or live file.
func AudioFileUnit(p FilePorts) apix.Unit {
	const path = audio + "{audio_file_id}"
	policy := routePolicy("GET", path)
	policy.Headers = append(policy.Headers, "X-App-Platform", "X-App-Version")
	policy.Timeout = apix.TimeoutStream
	policy.AuthActivity = apix.AuthWithActivityHooks
	handle := apix.Typed(func(in apix.Input) (PlaybackRequest, *apix.Error) {
		r, issue := playbackRequest(in)
		r.FileID, r.Format, r.Range = in.Path("audio_file_id"), "wav", in.Header("Range")
		if len(in.Query("format")) != 0 {
			r.Format = query(in, "format")
		}
		return r, issue
	}, p.audioFile, func(o output) output { return o })
	return apix.Unit{Name: AudioFileName, Reasons: []apix.Reason{"sync_response", "flac_unavailable"}, Routes: []apix.Route{{Method: "GET", Pattern: path, Policy: policy, Handle: handle}}}
}

func (p FilePorts) audioFile(ctx context.Context, c apix.Call, r PlaybackRequest) (output, error) {
	if r.Format != "wav" && r.Format != "pcm" {
		return reply(422, fields{"detail": []fields{{"loc": []string{"query", "format"}, "type": "string_pattern_mismatch", "msg": "String should match pattern '^(wav|pcm)$'", "input": r.Format, "ctx": fields{"pattern": "^(wav|pcm)$"}}}}), nil
	}
	row, o, err := p.fileOwner(ctx, c, r)
	if err != nil || o.Status != 0 {
		return o, err
	}
	absent := detail(404, "Audio file not found in conversation")
	if strings.HasPrefix(r.FileID, "bp_wh_") {
		return p.originalFile(ctx, c, r, row)
	}
	raw, exists := row["audio_files"]
	files, ok := raw.([]any)
	if exists && !ok {
		return internalFailure()
	}
	for _, v := range files {
		file, ok := v.(fields)
		if !ok {
			return internalFailure()
		}
		if file["id"] != r.FileID {
			match, valid := legacyMatch(file["legacy_ids"], r.FileID)
			if !valid {
				return internalFailure()
			}
			if !match {
				continue
			}
		}
		if _, exists := file["id"]; !exists {
			return internalFailure()
		}
		r.FileID = plain(file["id"])
		return p.liveFile(ctx, c, r, row, file)
	}
	return absent, nil
}

// The Python search uses membership on the stored value, including old
// string keys. Malformed rows after the first match are never inspected.
func legacyMatch(raw any, id string) (bool, bool) {
	switch keys := raw.(type) {
	case []any:
		return slices.Contains(keys, any(id)), true
	case string:
		return strings.Contains(keys, id), true
	case fields:
		_, ok := keys[id]
		return ok, true
	default:
		return false, !heldOrigin(raw)
	}
}

func (p FilePorts) originalFile(ctx context.Context, c apix.Call, r PlaybackRequest, row fields) (output, error) {
	absent := detail(404, "Audio file not found in conversation")
	if !OriginalBlocked(row) && HasOriginal(row, r.FileID, false) {
		pcm, err := p.Original(ctx, c, r.Conversation, r.FileID)
		if errors.Is(err, ErrPrivacyBlocked) {
			return absent, nil
		}
		if err != nil {
			return output{}, err
		}
		if len(pcm) > 0 {
			r.Conversation, r.FileID = "phone", "original"
			if r.Format == "wav" {
				return fileBytes(r, Playback{Audio: wavePCM(pcm), ContentType: "audio/wav"}), nil
			}
			return download(r, Playback{Audio: pcm, ContentType: "application/octet-stream"}), nil
		}
	}
	return absent, nil
}

func (p FilePorts) liveFile(ctx context.Context, c apix.Call, r PlaybackRequest, row, file fields) (output, error) {
	if strings.ContainsAny(r.Conversation+r.FileID, "\r\n/") {
		return detail(404, "Audio file not found in conversation"), nil
	}
	if damaged(file) {
		return reply(202, fields{"status": "unavailable", "poll_after_ms": 3000}), nil
	}
	if heldOrigin(file["recording_id"]) || mixedAudio(row) {
		p.Artifacts = p.Artifacts.ForOwner(ctx, c)
		return p.aliasResponse(ctx, c, r)
	}
	if !heldOrigin(file["chunk_timestamps"]) {
		return detail(500, "Audio file has no chunk timestamps"), nil
	}
	if r.Format == "pcm" {
		body, size, err := p.PCM(ctx, c, r.Conversation, items(file["chunk_timestamps"]))
		if errors.Is(err, ErrFLACUnavailable) {
			return output{}, &apix.Error{Status: 503, Reason: "flac_unavailable", Detail: "Audio decoder unavailable", Header: headers{"Retry-After": "30"}}
		}
		if err != nil {
			return output{}, &apix.Error{Status: 500, Detail: "Failed to download audio file", Reason: "sync_response"}
		}
		if body == nil {
			return detail(404, "Audio chunks not found in storage"), nil
		}
		return streamRendition(r, body, size, false), nil
	}
	p.Artifacts = p.Artifacts.ForOwner(ctx, c)
	return p.rendition(ctx, c, r, file, plain(row["playback_eager_epoch"])), nil
}

func (p FilePorts) aliasResponse(ctx context.Context, c apix.Call, r PlaybackRequest) (output, error) {
	row, o, err := p.refresh(ctx, c, r.Conversation)
	if err != nil || o.Status != 0 {
		return o, err
	}
	var windows playbackWindows
	entry, err := p.conversationURL(ctx, c, r.Conversation, row, &windows)
	if err != nil {
		return output{}, err
	}
	if windows.damaged && !windows.usable[r.FileID] {
		entry = fields{"status": "unavailable"}
	}
	poll := 3000
	return download(r, Playback{Location: plain(entry["signed_url"]), State: plain(entry["status"]), Poll: &poll}), nil
}

func (p FilePorts) rendition(ctx context.Context, c apix.Call, r PlaybackRequest, file fields, epoch string) output {
	failed := detail(500, "Failed to download audio file")
	source, ok := p.Artifacts.(fileArtifacts)
	if !ok {
		return failed
	}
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
		body, size, err := source.Download(ctx, c, r.Conversation, r.FileID, legacy)
		if err != nil {
			return failed
		}
		if body != nil {
			return streamRendition(r, body, size, legacy)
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

// Keep one open object across the range calculation and the response. No
// metadata probe or second GET is required even for a suffix range.
func streamRendition(r PlaybackRequest, body io.ReadCloser, size int64, legacy bool) output {
	media := Playback{ContentType: "audio/mpeg", Extension: "mp3"}
	if r.Format == "pcm" {
		media = Playback{ContentType: "application/octet-stream", Extension: "pcm"}
	} else if legacy {
		media = Playback{ContentType: "audio/wav", Extension: "wav"}
	}
	spec := r.Range
	r.Range = ""
	o := download(r, media)
	start, end := 0, int(size)
	if spec != "" {
		var valid bool
		start, end, valid = byteRange(spec, int(size))
		if !valid {
			if err := body.Close(); err != nil {
				return detail(500, "Failed to download audio file")
			}
			o.Status = 416
			o.Header["Content-Range"] = fmt.Sprintf("bytes */%d", size)
			delete(o.Header, "Content-Type")
			return o
		}
		o.Status = 206
		o.Header["Content-Range"] = fmt.Sprintf("bytes %d-%d/%d", start, end-1, size)
	}
	o.Header["Content-Length"] = strconv.Itoa(end - start)
	o.StreamWithCall = func(_ context.Context, c apix.Call, w apix.StreamWriter) (err error) {
		defer func() { err = errors.Join(err, body.Close()) }()
		if err = c.Err(); err != nil {
			return err
		}
		if _, err = io.CopyN(io.Discard, body, int64(start)); err != nil {
			return err
		}
		_, err = io.CopyN(w, body, int64(end-start))
		return err
	}
	return o
}

// The file endpoint searches lazily and checks retained originals before inspecting audio_files.
func (p FilePorts) fileOwner(ctx context.Context, c apix.Call, r PlaybackRequest) (fields, output, error) {
	row, err := p.Row(ctx, c, r.Conversation, false)
	if err != nil {
		return nil, output{}, err
	}
	if row == nil {
		return nil, detail(404, "Conversation not found"), nil
	}
	locked := detail(402, "A paid plan is required to access this conversation.")
	if heldOrigin(row["is_locked"]) {
		return nil, locked, nil
	}
	if p.History != nil && p.History(ctx, c, row, r.Platform, r.Version) {
		locked.Header = headers{"X-Omi-Lock-Reason": "history"}
		return nil, locked, nil
	}
	return row, output{}, nil
}

func fileBytes(r PlaybackRequest, body Playback) output {
	o := download(r, body)
	if len(o.Raw) > 32<<20 {
		o.StreamWithCall = pcmStream(o.Raw)
		o.Raw = nil
	}
	return o
}

func wavePCM(pcm []byte) []byte {
	size := len(pcm)
	if size < 0 || size > 256<<20 {
		return nil
	}
	n := uint32(size)
	header := []byte("RIFF....WAVEfmt \x10\x00\x00\x00\x01\x00\x01\x00\x80>\x00\x00\x00}\x00\x00\x02\x00\x10\x00data....")
	binary.LittleEndian.PutUint32(header[4:], 36+n)
	binary.LittleEndian.PutUint32(header[40:], n)
	return append(header, pcm...)
}

// OriginalBlocked applies the recording exclusions again inside the receipt snapshot.
func OriginalBlocked(row fields) bool {
	if mixedAudio(row) || row["pre_pairing_quarantined"] == true || row["home_hidden_reason"] == "pre_account_untrusted_capture" || ruleDiscard(row) || row["status"] == "failed" || row["status"] == "merging" {
		return true
	}
	for _, key := range []string{"merge_job_id", "deleted", "deleted_spans", "send_blocked_spans", "v3_backfill_deleted_copies", "is_locked", "discarded", "v3_audio_purge_pending", "record_audio_removal_pending", "v3_claims_transferred_to", "sync_merged_into", "dream_duplicate_of"} {
		if heldOrigin(row[key]) {
			return true
		}
	}
	return false
}

// HasOriginal validates either the recording's own index or the published card index.
func HasOriginal(row fields, job string, recording bool) bool {
	if recording {
		row = fields{"record_wal_original_ids_v1": row["record_wal_original_ids_v1"], "record_wal_original_v1": row["record_wal_original_v1"]}
	}
	return slices.Contains(originalIDs(row), job)
}
