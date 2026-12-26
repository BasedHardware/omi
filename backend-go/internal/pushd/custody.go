package pushd

import (
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"strconv"
	"strings"
)

// Durable private-cloud audio custody, from backend/utils/other/audio_outbox.py
// (commit_pcm_window, commit_capture) and storage.archive_capture_bytes. A window of PCM is
// committed as one immutable media object under raw-live/ and one content-addressed
// manifest under audio-outbox/; a receipt exists only after both commit.
const (
	// CustodySchema is the custody_schema every custody object carries.
	CustodySchema = "audio_custody_v1"
	// CustodyMediaPrefix is the media object prefix.
	CustodyMediaPrefix = "raw-live"
	// CustodyManifestPrefix is the manifest object prefix.
	CustodyManifestPrefix = "audio-outbox"
	// CustodyManifestFormat is the manifest object's format metadata.
	CustodyManifestFormat = "audio-custody-manifest-v1"
)

// ErrCustodyWindow means a window cannot be committed as given. Nothing is written.
var ErrCustodyWindow = errors.New("pushd: invalid custody window")

// CustodyFrame is one accepted opcode-101 run pinned into a window's manifest: the
// checkpoint append_window_run builds.
type CustodyFrame struct {
	Sequence   int64
	ByteOffset int
	Bytes      int
	Start      float64
	Samples    int
	GapBefore  bool
	SHA256     string
}

// NewCustodyFrame checkpoints pcm, which starts at byteOffset in its window. Odd-length PCM
// is refused, as the per-message commit refused it.
func NewCustodyFrame(sequence int64, byteOffset int, pcm []byte, start float64, gapBefore bool) (CustodyFrame, error) {
	if len(pcm)%2 != 0 {
		return CustodyFrame{}, ErrCustodyWindow
	}
	digest := sha256.Sum256(pcm)
	return CustodyFrame{
		Sequence: sequence, ByteOffset: byteOffset, Bytes: len(pcm), Start: start,
		Samples: len(pcm) / 2, GapBefore: gapBefore, SHA256: hex.EncodeToString(digest[:]),
	}, nil
}

func (f CustodyFrame) json() JSONValue {
	return JObject(
		JSONMember{"sequence", JInt(f.Sequence)},
		JSONMember{"byte_offset", JInt(int64(f.ByteOffset))},
		JSONMember{"bytes", JInt(int64(f.Bytes))},
		JSONMember{"start", JFloat(f.Start)},
		JSONMember{"samples", JInt(int64(f.Samples))},
		JSONMember{"gap_before", JBool(f.GapBefore)},
		JSONMember{"sha256", JStr(f.SHA256)},
	)
}

// Window is one buffered PCM16 window to commit. An empty ConversationID is Python's None.
type Window struct {
	ConversationID string
	Start          float64
	SampleRate     int
	// SourceRoot is the socket's custody_root (uuid4 hex), naming the window's source.
	SourceRoot    string
	FirstSequence int64
	Frames        []CustodyFrame
	PCM           []byte
	// TimelineV2 selects clock_source server_projected; otherwise arrival_estimate.
	TimelineV2 bool
	Framed     bool
}

// Validate refuses a window Python would refuse, and a name segment that could address a
// different object prefix.
func (w Window) Validate() error {
	if len(w.PCM) == 0 || len(w.PCM)%2 != 0 || len(w.Frames) == 0 || w.SampleRate <= 0 || w.FirstSequence < 0 {
		return ErrCustodyWindow
	}
	for _, segment := range []string{w.ConversationID, w.SourceRoot} {
		if strings.Contains(segment, "/") || segment == "." || segment == ".." {
			return ErrCustodyWindow
		}
	}
	if w.SourceRoot == "" {
		return ErrCustodyWindow
	}
	return nil
}

// Samples is the receipt's sample count: the sum of the window's frames.
func (w Window) Samples() int64 {
	var n int64
	for _, f := range w.Frames {
		n += int64(f.Samples)
	}
	return n
}

// ObjectName is the window's capture name:
// {conversation or "unlinked"}/{start // 3600}/0/{source_root}/{first_sequence}.
func (w Window) ObjectName() string {
	owner := w.ConversationID
	if owner == "" {
		owner = "unlinked"
	}
	hour := strconv.FormatInt(int64(PyFloorDiv(w.Start, 3600)), 10)
	return owner + "/" + hour + "/0/" + w.SourceRoot + "/" + strconv.FormatInt(w.FirstSequence, 10)
}

// PCMSHA256 is the hex digest of the window's PCM.
func (w Window) PCMSHA256() string {
	digest := sha256.Sum256(w.PCM)
	return hex.EncodeToString(digest[:])
}

// Capture is the capture metadata commit_capture records for a PCM16 window:
// CapturePack.encoded() with PCM preserved, then commit_pcm_window's fields, then the
// custody schema. The PCM digest always covers the original samples.
func (w Window) Capture() []JSONMember { return w.EncodedCapture(false) }

// EncodedCapture records the stored codec while retaining the digest of the original PCM.
func (w Window) EncodedCapture(flac bool) []JSONMember {
	codec, format := "pcm16", "pcm16le"
	if flac {
		codec, format = "flac", "flac"
	}
	end := w.Start + float64(len(w.PCM)/2)/float64(w.SampleRate)
	count, gaps := int64(1), int64(0)
	if w.Framed && len(w.Frames) > 0 {
		count = int64(len(w.Frames))
		last := w.Frames[len(w.Frames)-1]
		end = last.Start + float64(last.Samples)/float64(w.SampleRate)
		for _, f := range w.Frames {
			if f.GapBefore {
				gaps++
			}
		}
	}
	clockSource := "arrival_estimate"
	if w.TimelineV2 {
		clockSource = "server_projected"
	}
	capture := []JSONMember{
		{"codec", JStr(codec)},
		{"sample_rate", JInt(int64(w.SampleRate))},
		{"channels", JInt(1)},
		{"format", JStr(format)},
		{"capture_start", JFloat(w.Start)},
		{"capture_end", JFloat(end)},
		{"sequence_count", JInt(count)},
		{"gap_count", JInt(gaps)},
		{"conversation_id", JOptStr(w.ConversationID)},
		{"pcm_sha256", JStr(w.PCMSHA256())},
		{"capture_session_id", JStr(w.SourceRoot)},
		{"channel_index", JInt(0)},
		{"clock_source", JStr(clockSource)},
		{"source_position", JStr("unknown")},
		{"consent_state", JStr("private_cloud_sync_enabled")},
		{"custody_schema", JStr(CustodySchema)},
	}
	if w.Framed {
		capture = append(capture, JSONMember{"frame_schema", JStr("audio_frames_v1")})
	}
	return capture
}

// ManifestSupplied is the metadata commit_capture passes when archiving a manifest.
func ManifestSupplied(conversationID string) []JSONMember {
	return []JSONMember{
		{"format", JStr(CustodyManifestFormat)},
		{"custody_schema", JStr(CustodySchema)},
		{"conversation_id", JOptStr(conversationID)},
	}
}

// provenanceDefaults are the keys raw_audio.provenance always writes, "unknown" until
// supplied.
func provenanceDefaults() [14]string {
	return [...]string{
		"codec", "sample_rate", "channels", "frame_size", "device_model", "firmware", "app_version",
		"capture_start", "capture_end", "sequence_count", "gap_count", "conversation_id",
		"consent_state", "consent_version",
	}
}

// Provenance is the GCS object metadata archive_capture_bytes writes for plaintext raw:
// provenance(raw, {**supplied, 'encrypted': ...}). Every value is a string.
func Provenance(raw []byte, supplied []JSONMember, encrypted bool) (map[string]string, error) {
	defaults := provenanceDefaults()
	metadata := make(map[string]string, len(defaults)+len(supplied)+3)
	for _, key := range defaults {
		metadata[key] = "unknown"
	}
	for _, m := range supplied {
		if m.Value.IsNull() {
			continue
		}
		text, err := m.Value.PyStr()
		if err != nil {
			return nil, err
		}
		metadata[m.Key] = text
	}
	metadata["encrypted"] = strconv.FormatBool(encrypted)
	metadata["schema_version"] = "1"
	digest := sha256.Sum256(raw)
	metadata["sha256"] = hex.EncodeToString(digest[:])
	return metadata, nil
}

// ArchivePath is archive_capture_bytes' object path: {prefix}/{uid}/{name}/{identity}.bin,
// with ".enc" when the owner's protection level encrypts it.
func ArchivePath(prefix, uid, name, identity string, encrypted bool) string {
	path := prefix + "/" + uid + "/" + name + "/" + identity + ".bin"
	if encrypted {
		path += ".enc"
	}
	return path
}

// MediaRef pins the committed media object a manifest describes.
type MediaRef struct {
	Bucket     string
	Path       string
	Generation string
	SHA256     string
}

// Manifest is the custody manifest's bytes: json.dumps(manifest, sort_keys=True,
// separators=(',', ':'), allow_nan=False).
func Manifest(media MediaRef, capture []JSONMember, frames []CustodyFrame) ([]byte, error) {
	items := make([]JSONValue, 0, len(frames))
	for _, f := range frames {
		items = append(items, f.json())
	}
	checkpoint := JNull()
	if len(items) > 0 {
		checkpoint = items[len(items)-1]
	}
	return JObject(
		JSONMember{"schema", JStr(CustodySchema)},
		JSONMember{"media", JObject(
			JSONMember{"bucket", JStr(media.Bucket)}, JSONMember{"path", JStr(media.Path)},
			JSONMember{"generation", JStr(media.Generation)}, JSONMember{"sha256", JStr(media.SHA256)},
		)},
		JSONMember{"capture", JObject(capture...)},
		JSONMember{"frames", JList(items...)},
		JSONMember{"capture_end_checkpoint", checkpoint},
	).Encode(JSONStyle{SortKeys: true, Compact: true})
}

// Receipt is AudioReceipt: proof that a window's media and manifest both committed.
type Receipt struct {
	Bucket             string
	Path               string
	Generation         string
	SHA256             string
	ManifestPath       string
	ManifestGeneration string
	ManifestSHA256     string
	PCMSHA256          string
	ConversationID     string
	Start              float64
	Samples            int64
	SampleRate         int
}

func (r Receipt) json() JSONValue {
	return JObject(
		JSONMember{"bucket", JStr(r.Bucket)},
		JSONMember{"path", JStr(r.Path)},
		JSONMember{"generation", JStr(r.Generation)},
		JSONMember{"sha256", JStr(r.SHA256)},
		JSONMember{"manifest_path", JStr(r.ManifestPath)},
		JSONMember{"manifest_generation", JStr(r.ManifestGeneration)},
		JSONMember{"manifest_sha256", JStr(r.ManifestSHA256)},
		JSONMember{"pcm_sha256", JOptStr(r.PCMSHA256)},
		JSONMember{"conversation_id", JOptStr(r.ConversationID)},
		JSONMember{"start", JFloat(r.Start)},
		JSONMember{"samples", JInt(r.Samples)},
		JSONMember{"sample_rate", JInt(int64(r.SampleRate))},
	)
}

// AudioCustodyAckFrame is audio_custody_ack_frame(receipt.to_dict()): opcode 203 and
// json.dumps({'type': 'audio_custody', 'version': 1, 'receipt': ...}, allow_nan=False). The
// version is the audio_custody query version the socket opted into.
func AudioCustodyAckFrame(r Receipt) ([]byte, error) {
	body, err := JObject(
		JSONMember{"type", JStr("audio_custody")},
		JSONMember{"version", JInt(AudioCustodyVersion)},
		JSONMember{"receipt", r.json()},
	).Encode(JSONStyle{})
	if err != nil {
		return nil, err
	}
	return frame(OpAudioCustodyAck, string(body)), nil
}
