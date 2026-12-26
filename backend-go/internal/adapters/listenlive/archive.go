package listenlive

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"math"
	"os"
	"path"
	"strconv"
	"time"

	"github.com/google/uuid"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

// Same owned local directory layout as backend/utils/other/local_storage.py.
// Only unframed PCM16 without source claims, one bounded window per socket.
type browserArchive struct {
	sources           []row
	root              *os.Root
	window            pushd.Window
	writer, processID string
	settled           bool
}

const archiveBucket = "demo-archive"

func (a *browserArchive) owns(data row) bool {
	writers, ok := data["listen_audio_writers"].(row)
	if !ok || data["listen_audio_revision"] != int64(1) {
		return false
	}
	if a.settled {
		return len(writers) == 0
	}
	return len(writers) == 1 && writers[a.writer] == a.processID
}

func archiveSource(claim []byte, size int) row {
	if len(claim) == 0 {
		return nil
	}
	var values map[string]json.RawMessage
	if json.Unmarshal(claim, &values) != nil {
		return nil
	}
	var length, version int
	var epoch, ordinal *int64
	var root string
	if json.Unmarshal(values["version"], &version) != nil || version != 1 ||
		json.Unmarshal(values["byte_length"], &length) != nil || length != size ||
		json.Unmarshal(values["capture_root"], &root) != nil ||
		json.Unmarshal(values["clock_epoch"], &epoch) != nil || epoch == nil || *epoch < 0 ||
		json.Unmarshal(values["source_frame"], &ordinal) != nil || ordinal == nil || *ordinal < 0 {
		return nil
	}
	id, err := uuid.Parse(root)
	if err != nil {
		return nil
	}
	return row{"capture_root": id.String(), "clock_epoch": *epoch, "source_frame": *ordinal}
}

func (a *browserArchive) accept(now time.Time, pcm, claim []byte) error {
	w := &a.window
	start := float64(now.UnixMicro())/1e6 - float64(len(pcm))/32000
	if len(w.Frames) == 0 {
		w.Start = start
	}
	if math.Floor(start/3600) != math.Floor(w.Start/3600) || len(w.PCM)+len(pcm) > 60*32000 || len(w.Frames) >= 4096 {
		return ErrFenced
	}
	end := w.Start + float64(len(w.PCM))/32000
	if start-end > 0.002 {
		return ErrFenced
	}
	frame, err := pushd.NewCustodyFrame(int64(len(w.Frames)), len(w.PCM), pcm, end, false)
	if err != nil {
		return err
	}
	w.Frames = append(w.Frames, frame)
	a.sources = append(a.sources, archiveSource(claim, len(pcm)))
	w.PCM = append(w.PCM, pcm...)
	return nil
}

func (a *browserArchive) capture() []pushd.JSONMember {
	fields := a.window.Capture()
	var out []pushd.JSONMember
	for _, field := range fields {
		switch field.Key {
		case "source_position":
			continue
		case "sequence_count":
			field.Value = pushd.JInt(int64(len(a.window.Frames)))
		}
		out = append(out, field)
	}
	for k, v := range map[string]string{"gap_domain": "server_projected_sample_clock", "device_model": "phone", "consent_scope": "cloud_audio_storage",
		"frame_size": "sample-aligned", "source_layout": "mono", "consent_version": "unknown", "training_consent_state": "unknown", "capture_sha256": a.window.PCMSHA256()} {
		out = append(out, pushd.JSONMember{Key: k, Value: pushd.JStr(v)})
	}
	return append(out, pushd.JSONMember{Key: "firmware", Value: pushd.JNull()}, pushd.JSONMember{Key: "app_version", Value: pushd.JNull()})
}

// Listen explicitly includes a null source on unpaired frames, including the
// last-frame checkpoint. Preserve Python's number spelling from pushd.Manifest.
func (a *browserArchive) listenManifest(media pushd.MediaRef, capture []pushd.JSONMember) ([]byte, error) {
	raw, err := pushd.Manifest(media, capture, a.window.Frames)
	if err != nil {
		return nil, err
	}
	var doc row
	decoder := json.NewDecoder(bytes.NewReader(raw))
	decoder.UseNumber()
	if err = decoder.Decode(&doc); err != nil {
		return nil, err
	}
	entries, ok := doc["frames"].([]any)
	if !ok || len(entries) == 0 || len(entries) != len(a.sources) {
		return nil, ErrFenced
	}
	for i, entry := range entries {
		frame, valid := entry.(row)
		if !valid {
			return nil, ErrFenced
		}
		frame["source"] = a.sources[i]
	}
	doc["capture_end_checkpoint"] = entries[len(entries)-1]
	return json.Marshal(doc)
}

func createLocal(root *os.Root, name string, data []byte) error {
	if err := root.MkdirAll(path.Dir(name), 0700); err != nil {
		return err
	}
	file, err := root.OpenFile(name, os.O_CREATE|os.O_EXCL|os.O_WRONLY, 0600)
	if err != nil {
		return err
	}
	_, err = file.Write(data)
	if err == nil {
		err = file.Sync()
	}
	if err = errors.Join(err, file.Close()); err != nil {
		return errors.Join(err, root.Remove(name))
	}
	return nil
}

func (r *Replay) checkArchive(ctx context.Context) error {
	return r.browserWrite(ctx, func(*docstore.Tx, docstore.Ref, docstore.Ref) error { return nil })
}

func (r *Replay) writeObject(ctx context.Context, prefix string, data []byte, fields []pushd.JSONMember) (pushd.MediaRef, error) {
	var ref pushd.MediaRef
	a := r.browser.archive
	metadata, err := pushd.Provenance(data, fields, true)
	if err != nil {
		return ref, err
	}
	blob, err := r.codec.SealAudioChunk(r.b.Owner, data)
	if err != nil {
		return ref, err
	}
	body, err := json.Marshal(metadata)
	if err != nil {
		return ref, err
	}
	ref.Bucket, ref.SHA256 = archiveBucket, metadata["sha256"]
	ref.Path = pushd.ArchivePath(prefix, r.b.Owner, a.window.ObjectName(), ref.SHA256, true)
	name := archiveBucket + "/" + ref.Path
	meta := ".metadata/" + name + ".json"
	if err = r.checkArchive(ctx); err != nil {
		return ref, err
	}
	if err = createLocal(a.root, name, blob); err != nil {
		return ref, err
	}
	if err = createLocal(a.root, meta, body); err != nil {
		return ref, errors.Join(err, a.root.Remove(name))
	}
	stat, err := a.root.Stat(name)
	if err == nil {
		err = r.checkArchive(ctx)
	}
	if err != nil {
		return ref, errors.Join(err, a.root.Remove(name), a.root.Remove(meta))
	}
	ref.Generation = strconv.FormatInt(stat.ModTime().UnixNano(), 10)
	return ref, nil
}

// SealBrowser writes immutable audio before its manifest. A failed write leaves
// the writer registered. Projection can be scheduled only after both succeed.
func (r *Replay) SealBrowser(ctx context.Context, mark func(context.Context, string, []string) error) error {
	a := r.browser.archive
	if a == nil || mark == nil || a.settled || a.window.Validate() != nil {
		return ErrFenced
	}
	fields := a.capture()
	media, err := r.writeObject(ctx, pushd.CustodyMediaPrefix, a.window.PCM, fields)
	if err != nil {
		return err
	}
	payload, err := a.listenManifest(media, fields)
	if err != nil {
		return err
	}
	if _, err = r.writeObject(ctx, pushd.CustodyManifestPrefix, payload, pushd.ManifestSupplied(r.b.Conversation)); err != nil {
		name := archiveBucket + "/" + media.Path
		return errors.Join(err, a.root.Remove(name), a.root.Remove(".metadata/"+name+".json"))
	}
	if err = mark(ctx, r.b.Owner, []string{r.b.Conversation}); err != nil {
		return err
	}
	err = r.browserWrite(ctx, func(tx *docstore.Tx, _, conv docstore.Ref) error {
		return tx.Update(conv, row{"listen_audio_writers": row{}})
	})
	if err == nil {
		a.settled = true
		clear(a.window.PCM)
		a.window.PCM = nil
	}
	return err
}

func (r *Replay) startArchive(root *os.Root) {
	r.browser.archive = &browserArchive{root: root, processID: newID(), writer: newID(), window: pushd.Window{SourceRoot: newID(), ConversationID: r.b.Conversation, SampleRate: 16000, TimelineV2: true}}
}
