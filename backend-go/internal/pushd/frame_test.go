package pushd

import (
	"encoding/binary"
	"encoding/hex"
	"errors"
	"math"
	"strings"
	"testing"
)

func opFrame(op Opcode, body string) []byte {
	out := make([]byte, 4, 4+len(body))
	binary.LittleEndian.PutUint32(out, uint32(op))
	return append(out, body...)
}

func audioFrame(start float64, pcm []byte) []byte {
	out := make([]byte, 12, 12+len(pcm))
	binary.LittleEndian.PutUint32(out, uint32(OpAudio))
	binary.LittleEndian.PutUint64(out[4:], math.Float64bits(start))
	return append(out, pcm...)
}

func TestParseFrameRejectsWhatPythonRejects(t *testing.T) {
	t.Parallel()
	cases := map[string][]byte{
		"short header":           {100, 0, 0},
		"unknown opcode":         opFrame(99, ""),
		"outbound opcode":        opFrame(OpAudioTimelineAck, "{}"),
		"short audio":            opFrame(OpAudio, "1234567"),
		"bad utf8 conversation":  opFrame(OpConversationID, "\xff"),
		"transcript not object":  opFrame(OpTranscript, `[1]`),
		"transcript bad json":    opFrame(OpTranscript, `{"segments":`),
		"segments missing":       opFrame(OpTranscript, `{}`),
		"segments not objects":   opFrame(OpTranscript, `{"segments":[1]}`),
		"memory_id not string":   opFrame(OpTranscript, `{"segments":[],"memory_id":3}`),
		"bad utf8 json":          opFrame(OpTranscript, "{\"segments\":[],\"memory_id\":\"\xff\"}"),
		"person_id not string":   opFrame(OpSpeakerSample, `{"person_id":1}`),
		"segment_ids not list":   opFrame(OpSpeakerSample, `{"segment_ids":"a"}`),
		"segment_ids has null":   opFrame(OpSpeakerSample, `{"segment_ids":["a",null]}`),
		"segment_ids has number": opFrame(OpSpeakerSample, `{"segment_ids":["a",2]}`),
		"process not object":     opFrame(OpProcess, `"x"`),
	}
	for name, data := range cases {
		if _, err := ParseFrame(data); !errors.Is(err, ErrProtocol) {
			t.Errorf("%s: err = %v, want ErrProtocol", name, err)
		}
	}
}

func TestParseFrameDecodesEveryInboundOpcode(t *testing.T) {
	t.Parallel()
	f, err := ParseFrame(opFrame(OpHeartbeat, "ignored"))
	if err != nil || f.Op != OpHeartbeat {
		t.Fatalf("heartbeat = %+v, %v", f, err)
	}
	f, err = ParseFrame(audioFrame(12.5, []byte{1, 2, 3, 4}))
	if err != nil || f.Audio.Start != 12.5 || string(f.Audio.PCM) != "\x01\x02\x03\x04" {
		t.Fatalf("audio = %+v, %v", f, err)
	}
	if f, err = ParseFrame(audioFrame(0, nil)); err != nil || len(f.Audio.PCM) != 0 {
		t.Fatalf("empty audio = %+v, %v", f, err)
	}
	if f, err = ParseFrame(opFrame(OpConversationID, "conv-é")); err != nil || f.ConversationID != "conv-é" {
		t.Fatalf("conversation = %+v, %v", f, err)
	}
	f, err = ParseFrame(opFrame(OpTranscript, `{"segments":[{"text":"hi"},{}],"memory_id":null}`))
	if err != nil || len(f.Transcript.Segments) != 2 || f.Transcript.MemoryID != "" {
		t.Fatalf("transcript = %+v, %v", f, err)
	}
	f, err = ParseFrame(opFrame(OpSpeakerSample, `{"person_id":"p","conversation_id":"c","segment_ids":["s1"]}`))
	if err != nil || !f.SpeakerSample.Queued || f.SpeakerSample.SegmentIDs[0] != "s1" {
		t.Fatalf("speaker = %+v, %v", f, err)
	}
	f, err = ParseFrame(opFrame(OpSpeakerSample, `{"person_id":"p","conversation_id":"c"}`))
	if err != nil || f.SpeakerSample.Queued {
		t.Fatalf("speaker without segments must parse and not queue: %+v, %v", f, err)
	}
}

func TestTranscriptBoundsMatchBackendSyncRoute(t *testing.T) {
	t.Parallel()
	validSegments := `{"segments":[` + strings.TrimSuffix(strings.Repeat(`{},`, maxTranscriptSegments), ",") + `]}`
	frame, err := ParseFrame(opFrame(OpTranscript, validSegments))
	if err != nil || len(frame.Transcript.Segments) != maxTranscriptSegments {
		t.Fatalf("max-size transcript = %d segments, %v", len(frame.Transcript.Segments), err)
	}
	tooMany := `{"segments":[` + strings.TrimSuffix(strings.Repeat(`{},`, maxTranscriptSegments+1), ",") + `]}`
	if _, err := ParseFrame(opFrame(OpTranscript, tooMany)); !errors.Is(err, ErrProtocol) {
		t.Fatalf("transcript with %d segments: err = %v, want ErrProtocol", maxTranscriptSegments+1, err)
	}
}

func TestProcessFrameValidatesLikePython(t *testing.T) {
	t.Parallel()
	invalid := []string{
		`{"conversation_id":1}`,
		`{"conversation_id":"c","language":null}`,
		`{"conversation_id":"c","byok_keys":"k"}`,
		`{"conversation_id":"c","byok_keys":{"a":1}}`,
		`{"conversation_id":"c","finalization_job_id":5}`,
		`{"conversation_id":"c","dispatch_generation":true}`,
		`{"conversation_id":"c","dispatch_generation":1.0}`,
		`{"conversation_id":"c","finalization_result_protocol":0}`,
		`{"conversation_id":"c","finalization_result_protocol":"2"}`,
		`{"conversation_id":"c","record_close_only":true,"request_id":"","phase":"commit","watermark":0}`,
		`{"conversation_id":"c","record_close_only":true,"request_id":"r","phase":"other","watermark":0}`,
		`{"conversation_id":"c","record_close_only":true,"request_id":"r","phase":"commit","watermark":-1}`,
		`{"conversation_id":"c","record_close_only":true,"request_id":"r","phase":"commit","watermark":9223372036854775808}`,
		`{"conversation_id":"c","record_close_only":true,"request_id":"r","phase":"commit","watermark":false}`,
	}
	for _, body := range invalid {
		if _, err := ParseFrame(opFrame(OpProcess, body)); !errors.Is(err, ErrProtocol) {
			t.Errorf("%s: err = %v, want ErrProtocol", body, err)
		}
	}
	f, err := ParseFrame(opFrame(OpProcess, `{"conversation_id":"c","byok_keys":{},"dispatch_generation":7,`+
		`"finalization_job_id":"j","finalization_result_protocol":2,"record_close_only":1}`))
	p := f.Process
	if err != nil || p.Language != "en" || p.BYOKKeys != nil || *p.DispatchGeneration != 7 ||
		p.FinalizationJobID != "j" || p.ResultProtocol != 2 || p.CloseOnly {
		t.Fatalf("process = %+v, %v", p, err)
	}
	f, err = ParseFrame(opFrame(OpProcess, `{"conversation_id":"","language":"en","byok_keys":0}`))
	if err != nil || f.Process.ConversationID != "" || f.Process.ResultProtocol != LegacyResultProtocol {
		t.Fatalf("empty conversation must parse: %+v, %v", f.Process, err)
	}
	f, err = ParseFrame(opFrame(OpProcess, `{"conversation_id":"c","record_close_only":true,`+
		`"request_id":"`+string([]rune("ééééééééééééééééééééééééééééééééééééééééééééééééééééééééééééééé"))+`","phase":"abort","watermark":9223372036854775807}`))
	if err != nil || !f.Process.CloseOnly || f.Process.Phase != CloseAbort || f.Process.Watermark != math.MaxInt64 {
		t.Fatalf("64-rune close control = %+v, %v", f.Process, err)
	}
}

func TestOutboundFramesMatchPythonBytes(t *testing.T) {
	t.Parallel()
	if got := string(AudioTimelineAckFrame()); got != "\xca\x00\x00\x00"+`{"type": "audio_timeline_ack", "version": 2}` {
		t.Fatalf("202 frame = %q", got)
	}
	// python3: struct.pack('<I',206)+json.dumps(dict(type=..., ..., watermark=0)).encode()
	want := "ce0000007b2274797065223a20227265636f72645f636c6f73655f726573756c74222c202276657273696f6e223a20332c20" +
		"22636f6e766572736174696f6e5f6964223a2022635c75303065395c75643833645c75646530305c225c6e5c7530303766222c" +
		"2022726571756573745f6964223a20227231222c20227068617365223a2022636f6d6d6974222c2022737461747573223a2022" +
		"756e737570706f72746564222c202277617465726d61726b223a20307d"
	got := hex.EncodeToString(RecordCloseResultFrame("cé\U0001F600\"\n\x7f", "r1", CloseCommit, "unsupported", 0))
	if got != want {
		t.Fatalf("206 frame\n got %s\nwant %s", got, want)
	}
	if got := FinalizationResultFrame([]byte(`{"a": 1}`)); string(got) != "\xc9\x00\x00\x00{\"a\": 1}" {
		t.Fatalf("201 frame = %q", got)
	}
}

func TestSessionOutcomeClassifiesCloseCodes(t *testing.T) {
	t.Parallel()
	for code, want := range map[int]string{1000: "success", 1001: "success", 1011: "failure", 1006: "cancelled", 1003: "cancelled"} {
		if got := SessionOutcome(code, false); got != want {
			t.Errorf("SessionOutcome(%d) = %s, want %s", code, got, want)
		}
	}
	if SessionOutcome(1000, true) != "failure" {
		t.Error("an application failure must fail even with a normal close code")
	}
}
