package batchstub

import (
	"encoding/json"
	"math"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/batchcompare"
)

// KernelCorpus translates pinned synthetic case inputs and recognizer outputs.
type KernelCorpus struct {
	view *Replay
}

func OpenKernelCorpus(c Case, timeline []byte, sha string) (KernelCorpus, error) {
	view, err := New(c, timeline, sha, nil, nil)
	if err == nil {
		view.stream.envelope.Emitter = "go-batch"
	}
	return KernelCorpus{view}, err
}

func (c KernelCorpus) Owners() map[string]string {
	out := make(map[string]string)
	for _, o := range c.view.caseData.Owners {
		out[o.Ref] = o.ID
	}
	return out
}

func (c KernelCorpus) Funding(id string) rules.AdmissionInput {
	f := c.view.funding[id]
	return rules.AdmissionInput{OwnKey: f.OwnKey, Exhausted: f.Exhausted, EntitlementGeneration: f.Generation}
}

func (c KernelCorpus) Elapsed() time.Duration {
	return c.view.now.Sub(c.view.caseData.Clock.Epoch)
}

func (c KernelCorpus) ObserveFunding(ref string, generation int64, exhausted bool) {
	id := c.Owners()[ref]
	f := c.view.funding[id]
	if generation > f.Generation {
		f.Generation, f.Exhausted = generation, exhausted
		c.view.funding[id] = f
	}
}

// Upload preserves the reference driver's content-derived IDs and recorded clocks.
func (c KernelCorpus) Upload(ref string, deadline time.Time) (batch.Upload, error) {
	u, a, err := c.view.upload(ref)
	if err != nil {
		return batch.Upload{}, err
	}
	o, err := c.view.owner(u.Owner)
	if err != nil {
		return batch.Upload{}, err
	}
	identity, err := batchcompare.CanonicalJSON([]string{o.ID, ref, a.Digest})
	if err != nil {
		return batch.Upload{}, err
	}
	content := digest(identity)
	offset, err := relative(u.Capture)
	if err != nil {
		return batch.Upload{}, err
	}
	if u.DurationOverride != nil {
		if parseErr := json.Unmarshal(u.DurationOverride, &a.Seconds); parseErr != nil {
			a.Seconds = 0
		}
	}
	pieces, err := split(c.view.caseData.Clock.Epoch.Add(offset), u, o.ID, a, content, c.view.maxSeconds)
	if err != nil {
		// Let the real admission handler reject the invalid envelope.
		pieces = nil
	}
	archive := batch.ObjectRef{URI: "gs://recorded-fixtures/audio/" + a.Digest, Generation: 1}
	upload := batch.Upload{OwnerID: o.ID, Epoch: 1, UploadID: "bp_go_" + content, ContentID: content,
		Lane: rules.FreshLane, TotalFiles: 1, Archive: []batch.ObjectRef{archive}, PrivacyGeneration: o.Generation,
		ConversationID: u.Conversation, Binding: rules.ProjectionBinding{Source: "omi", ClientDeviceID: u.Device, DataProtectionLevel: "standard"}}
	for i, p := range pieces {
		c.view.pieces[p.id] = p
		unit := batch.Unit{Key: batch.UnitKey{SegmentID: p.id}, Ordinal: i,
			Position:        rules.Position{CaptureAt: float64(p.capture.UnixNano()) / 1e9, SegmentID: p.id},
			DurationSeconds: p.end() - p.start(), Route: rules.Parakeet, Funding: rules.Platform,
			FreshCapture: true, Audio: batch.ObjectRef{URI: archive.URI + "/" + p.id, Generation: 1},
			CustodyDeadline: deadline, PrivacyGeneration: o.Generation, RequiresAdmission: true,
			TargetConversationID: u.Conversation, UntrustedCapture: u.CaptureTrust == "untrusted"}
		upload.Units = append(upload.Units, unit)
	}
	return upload, nil
}

type RecordedResult struct {
	Receipt batch.ResultReceipt
	Payload []byte
	Fault   string
}

func (c KernelCorpus) Recognize(lease batch.ComputeLease) (RecordedResult, error) {
	unit := lease.Unit
	p, ok := c.view.pieces[unit.Key.SegmentID]
	if !ok {
		return RecordedResult{}, errInput
	}
	out := c.view.recognizer.read(p)
	spans := make([]span, 0, len(out.vad))
	var speech float64
	for _, s := range out.vad {
		left, right := math.Round(s.Start*16000), math.Round(s.End*16000)
		if right > left {
			spans = append(spans, span{Start: left / 16000, End: right / 16000})
			speech += right - left
		}
	}
	vad := &rules.VADReceipt{Version: 1, State: "measured", SampleRateHz: 16000,
		CaptureSamples: int64(math.Round(unit.DurationSeconds * 16000)), SpeechSamples: int64(speech),
		InputURISHA256: digest([]byte(unit.Audio.URI))}
	speech /= 16000
	words := make([]map[string]any, 0, len(out.words))
	for _, w := range out.words {
		words = append(words, map[string]any{"word": w.Text, "timestamp": []float64{w.Start, w.End}, "speaker": w.Speaker})
	}
	payload, err := json.Marshal(map[string]any{"audio_seconds": unit.DurationSeconds, "speech_seconds": speech,
		"speech_spans": spans, "language": out.language, "words": words, "diarization": map[string]any{"turns": out.turns}})
	if err != nil {
		return RecordedResult{}, err
	}
	outcome := rules.Success
	if len(words) == 0 {
		outcome = rules.Silence
		if speech > 0 {
			outcome = rules.NoRecoverableSpeech
		}
	}
	r := batch.ResultReceipt{Operation: lease.Operation, Outcome: outcome,
		Object:        batch.ObjectRef{URI: "gs://recorded-fixtures/results/" + digest(payload) + "/" + p.id, Generation: 1},
		SpeechSeconds: &speech, VAD: vad}
	return RecordedResult{Receipt: r, Payload: payload, Fault: out.fault}, nil
}

func (c KernelCorpus) Advance(step Step) error {
	if step.Do == "advance" || step.Do == "upload" && step.At != "" {
		offset, err := relative(step.At)
		if err != nil {
			return err
		}
		c.view.now = c.view.caseData.Clock.Epoch.Add(offset)
	}
	return nil
}

func (c KernelCorpus) Emit(owner, kind, id, boundary, disposition string, shared, issued map[string]any) {
	c.view.stream.emit(decision{owner: owner, kind: kind, id: id, boundary: boundary, disposition: disposition,
		shared: shared, issued: issued}, c.view.now)
	if kind == "upload" && (boundary == "upload_complete" || boundary == "usage_commit") {
		c.fixUploadSequence(owner, id, 1<<31)
	}
}

func (c KernelCorpus) fixUploadSequence(owner, content string, seq uint64) {
	c.view.stream.records[len(c.view.stream.records)-1].Key.Seq = seq
	c.view.stream.seq[[3]string{owner, "upload", content}]--
}

func (c KernelCorpus) EmitEdit(owner, id string, edit batchcompare.Edit) {
	c.Emit(owner, "unit", id, "projection_part", "appended", map[string]any{"part_ids": edit.Parts}, nil)
	c.view.stream.records[len(c.view.stream.records)-1].Edit = &edit
}

// EmitStatus identifies a poll by script step even when other upload
// decisions are missing or occur on only one side.
func (c KernelCorpus) EmitStatus(owner, content, status, poll string, index int, issued map[string]any) {
	if index < 0 {
		return
	}
	c.Emit(owner, "upload", content, "status_view", status, map[string]any{
		"status": status, "poll_class": poll, "checkpoint": strconv.Itoa(index),
	}, issued)
	c.fixUploadSequence(owner, content, (1<<32)+uint64(index))
}

func (c KernelCorpus) TagCapture(at float64) {
	sec, fraction := math.Modf(at)
	c.view.stream.records[len(c.view.stream.records)-1].Instant["capture_at"] = time.Unix(int64(sec), int64(fraction*1e9)).UTC().Format(time.RFC3339Nano)
}

func (c KernelCorpus) TagLease(duration time.Duration, end time.Time) {
	row := &c.view.stream.records[len(c.view.stream.records)-1]
	row.Duration["lease_s"] = seconds(duration.Seconds())
	row.Instant["issued_at"] = end.Add(-duration).UTC().Format(time.RFC3339Nano)
	row.Instant["expires_at"] = end.UTC().Format(time.RFC3339Nano)
}

func (c KernelCorpus) TagDuration(field string, duration time.Duration) {
	c.view.stream.records[len(c.view.stream.records)-1].Duration[field] = seconds(duration.Seconds())
}

func (c KernelCorpus) TagOperation(op batchcompare.External) {
	record := &c.view.stream.records[len(c.view.stream.records)-1]
	record.External = append(record.External, op)
}

func (c KernelCorpus) Count() int             { return c.view.Count() }
func (c KernelCorpus) JSONL() ([]byte, error) { return c.view.JSONL() }

func (c KernelCorpus) Interval(sid string) ([]string, string) {
	p := c.view.pieces[sid]
	return []string{seconds(p.start()), seconds(p.end())}, seconds(p.end() - p.start())
}

func (c KernelCorpus) RecordEvidence(labels ...string) {
	c.view.stream.records[len(c.view.stream.records)-1].Evidence["go"] = map[string]any{"unsupported_steps": strings.Join(labels, ",")}
}
