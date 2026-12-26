package pushd

import (
	"errors"
	"sync"
	"testing"
	"time"
)

type drops struct {
	mu     sync.Mutex
	counts map[string]int
	bytes  map[string]int
}

func newDrops() *drops { return &drops{counts: map[string]int{}, bytes: map[string]int{}} }

func (d *drops) Dropped(queue string, n int) {
	d.mu.Lock()
	defer d.mu.Unlock()
	d.counts[queue]++
	d.bytes[queue] += n
}

func handle(t *testing.T, s *Session, data []byte) Action {
	t.Helper()
	f, err := ParseFrame(data)
	if err != nil {
		t.Fatalf("parse: %v", err)
	}
	return s.Handle(f, time.Unix(1000, 0))
}

func TestParamsAndAdmissionFollowFastAPIAndPythonOrder(t *testing.T) {
	t.Parallel()
	if _, err := ParseParams(map[string][]string{"sample_rate": {"16000"}}); !errors.Is(err, ErrParams) {
		t.Fatal("missing uid must be refused before the handshake")
	}
	if _, err := ParseParams(map[string][]string{"uid": {"u"}, "sample_rate": {"x"}}); !errors.Is(err, ErrParams) {
		t.Fatal("non-integer sample_rate must be refused before the handshake")
	}
	p, err := ParseParams(map[string][]string{"uid": {"a", "u"}, "audio_timeline": {"2"}})
	if err != nil || p.UID != "u" || p.SampleRate != DefaultSampleRate || p.ClientKind != "unknown" || *p.AudioTimeline != 2 {
		t.Fatalf("params = %+v, %v", p, err)
	}
	if pNorm, err := ParseParams(map[string][]string{"uid": {"u"}, "client_kind": {" Mobile-iOS "}}); err != nil || pNorm.ClientKind != "mobile_ios" {
		t.Fatalf("normalized client_kind = %+v, %v", pNorm, err)
	}
	if pBad, err := ParseParams(map[string][]string{"uid": {"u"}, "client_kind": {"untrusted-arbitrary-label-value"}}); err != nil || pBad.ClientKind != "unknown" {
		t.Fatalf("unlisted client_kind must bound to unknown: %+v, %v", pBad, err)
	}
	if a := Admit(p, false); a.Close != 0 || !a.TimelineV2 {
		t.Fatalf("admission = %+v", a)
	}
	if a := Admit(p, true); a.Close != CloseGoingAway || !a.TimelineV2 {
		t.Fatalf("draining admission must ack v2 then close 1001: %+v", a)
	}
	bad := map[string]Params{
		"Invalid sample rate":                {UID: "u", SampleRate: 7999},
		"Unsupported audio custody version":  {UID: "u", SampleRate: 16000, AudioCustody: new(int64(2))},
		"Unsupported audio timeline version": {UID: "u", SampleRate: 16000, AudioTimeline: new(int64(1))},
	}
	for reason, params := range bad {
		if a := Admit(params, true); a.Close != ClosePolicy || a.Reason != reason {
			t.Errorf("%s: admission = %+v", reason, a)
		}
	}
}

func TestTranscriptsRouteByOwnMemoryIDWithoutRebindingAndDropOldest(t *testing.T) {
	t.Parallel()
	obs := newDrops()
	s := NewSession(Params{SampleRate: 16000}, "session-test", false, Settings{}, obs)
	handle(t, s, opFrame(OpConversationID, "conv-1"))
	handle(t, s, opFrame(OpTranscript, `{"segments":[{"t":1}],"memory_id":"old"}`))
	handle(t, s, opFrame(OpTranscript, `{"segments":[{"t":2}]}`))
	if s.ConversationID() != "conv-1" {
		t.Fatalf("a transcript memory_id rebound the session to %q", s.ConversationID())
	}
	items := s.Transcripts.Drain()
	if len(items) != 2 || items[0].MemoryID != "old" || items[1].MemoryID != "conv-1" ||
		items[0].RequestID != "session-test:1" || items[1].RequestID != "session-test:2" {
		t.Fatalf("items = %+v", items)
	}
	for range TranscriptQueueMax + 3 {
		handle(t, s, opFrame(OpTranscript, `{"segments":[]}`))
	}
	if s.Transcripts.Len() != TranscriptQueueMax || obs.counts[QueueTranscript] != 3 {
		t.Fatalf("len=%d drops=%d", s.Transcripts.Len(), obs.counts[QueueTranscript])
	}
}

func TestOptionalAudioBatchesAtPythonThresholdsAndNeverBlocksCapture(t *testing.T) {
	t.Parallel()
	obs := newDrops()
	s := NewSession(Params{SampleRate: 16000}, "session-test", false, Settings{AudioApps: true, WebhookSeconds: new(1)}, obs)
	second := make([]byte, 32000)
	handle(t, s, audioFrame(0, second))
	items := s.Audio.Take()
	if len(items) != 1 || items[0].Kind != AudioWebhook || len(items[0].Data) != 32000 {
		t.Fatalf("1 s webhook batch: %+v", items)
	}
	s.Audio.Release(len(items[0].Data))
	for range 3 {
		handle(t, s, audioFrame(0, second))
	}
	items = s.Audio.Take()
	// Python queues the app batch before the webhook batch of the same frame.
	if len(items) != 4 || items[2].Kind != AudioApp || len(items[2].Data) != 4*32000 || items[3].Kind != AudioWebhook {
		t.Fatalf("4 s app batch among three webhook batches: %d items", len(items))
	}
	for _, item := range items {
		s.Audio.Release(len(item.Data))
	}
	// Nothing consumes now: the 8 MiB budget evicts the oldest queued audio, never the socket.
	for range 400 {
		handle(t, s, audioFrame(0, second))
	}
	if used := s.Audio.Used(); used > OptionalAudioMaxBytes {
		t.Fatalf("budget overrun: %d", used)
	}
	if s.Audio.Len() > AudioBytesQueueMax || obs.counts[QueueAudioBytes] == 0 {
		t.Fatalf("queue len=%d drops=%v", s.Audio.Len(), obs.counts)
	}
	s.Close()
}

func TestOptionalAudioDropsNewBytesOnlyWhenNothingIsQueued(t *testing.T) {
	t.Parallel()
	obs := newDrops()
	s := NewSession(Params{SampleRate: 48000}, "session-test", false, Settings{WebhookSeconds: new(120)}, obs)
	huge := make([]byte, OptionalAudioMaxBytes+2)
	handle(t, s, audioFrame(0, huge))
	if obs.bytes[QueueWebhookBuffer] != len(huge) || s.Audio.Used() != 0 {
		t.Fatalf("oversized frame: drops=%v used=%d", obs.bytes, s.Audio.Used())
	}
	if FlushBytes(48000, 120) != OptionalAudioMaxBytes/4 || FlushBytes(16000, -5) != 1 {
		t.Fatal("flush threshold must be capped at a quarter of the budget and at least one byte")
	}
}

func TestFlushAudioQueuesTheEndOfTheRecordingOnce(t *testing.T) {
	t.Parallel()
	s := NewSession(Params{SampleRate: 16000}, "session-test", false, Settings{AudioApps: true, WebhookSeconds: new(5)}, newDrops())
	handle(t, s, audioFrame(0, make([]byte, 32000)))
	if s.Audio.Len() != 0 {
		t.Fatal("one second must not fill either interval")
	}
	s.FlushAudio()
	s.FlushAudio()
	items := s.Audio.Take()
	if len(items) != 2 || items[0].Kind != AudioApp || items[1].Kind != AudioWebhook ||
		len(items[0].Data) != 32000 || len(items[1].Data) != 32000 || items[1].SampleRate != 16000 {
		t.Fatalf("end of the recording: %+v", len(items))
	}
	for _, item := range items {
		s.Audio.Release(len(item.Data))
	}
	s.Close()
	if s.Audio.Used() != 0 {
		t.Fatalf("budget still held: %d", s.Audio.Used())
	}
}

func TestUsersWithoutAudioConsumersBufferNothing(t *testing.T) {
	t.Parallel()
	s := NewSession(Params{SampleRate: 16000}, "session-test", false, Settings{}, newDrops())
	for range 100 {
		if a := handle(t, s, audioFrame(0, make([]byte, 32000))); a.Kind != ActNone {
			t.Fatalf("action = %v", a.Kind)
		}
	}
	if s.Audio.Used() != 0 || s.Audio.Len() != 0 {
		t.Fatal("audio was retained for a user with no consumer")
	}
	custody := NewSession(Params{SampleRate: 16000}, "session-test", false, Settings{PrivateCloudSync: true}, newDrops())
	if a := handle(t, custody, audioFrame(0, []byte{0, 0})); a.Kind != ActCustody {
		t.Fatal("private cloud sync audio must reach the custody session")
	}
}

// A private-cloud session hands the custody session each accepted run, after v2
// continuity, with pusher.py's gap and discontinuity flags, and every 103 as a switch from
// the conversation being left. Other sessions never see a custody action.
func TestPrivateCloudRunsCarryContinuityAndConversationSwitches(t *testing.T) {
	t.Parallel()
	second := make([]byte, 16000) // 1 s at 8 kHz
	s := NewSession(Params{SampleRate: 8000}, "session-test", true, Settings{PrivateCloudSync: true}, newDrops())
	if a := handle(t, s, opFrame(OpConversationID, "a")); a.Kind != ActConversation || a.Switch != (ConversationSwitch{To: "a"}) {
		t.Fatalf("first 103 = %+v", a)
	}
	for _, tc := range []struct {
		start, wantStart float64
		pcm, wantBytes   int
		gap, cut         bool
	}{
		{0, 0, 16000, 16000, false, false},
		{1.0015, 1.0015, 16000, 16000, false, true}, // past the 1 ms tolerance, within 2 ms
		{2.5, 2.5, 16000, 16000, true, true},
		{3, 3.5, 16000, 8000, false, false}, // overlap: the new tail continues from 3.5
	} {
		a := handle(t, s, audioFrame(tc.start, second[:tc.pcm]))
		r := a.Run
		if a.Kind != ActCustody || r.ConversationID != "a" || r.Start != tc.wantStart || len(r.PCM) != tc.wantBytes ||
			r.GapBefore != tc.gap || r.Discontinuity != tc.cut {
			t.Fatalf("run at %v = %+v (%d bytes)", tc.start, r, len(r.PCM))
		}
	}
	if a := handle(t, s, opFrame(OpConversationID, "b")); a.Switch != (ConversationSwitch{From: "a", To: "b"}) {
		t.Fatalf("switch = %+v", a)
	}
	plain := NewSession(Params{SampleRate: 8000}, "session-test", true, Settings{}, newDrops())
	if a := handle(t, plain, opFrame(OpConversationID, "a")); a.Kind != ActNone {
		t.Fatal("a session without private cloud sync gets no custody action")
	}
	// Production runs timeline v1: the run is the frame as sent, with no gap flags, and
	// audio before the first 103 carries no conversation (Python's 'unlinked').
	v1 := NewSession(Params{SampleRate: 8000}, "session-test", false, Settings{PrivateCloudSync: true}, newDrops())
	for _, start := range []float64{5, 1} {
		a := handle(t, v1, audioFrame(start, second))
		if r := a.Run; a.Kind != ActCustody || r.ConversationID != "" || r.Start != start || len(r.PCM) != len(second) ||
			r.GapBefore || r.Discontinuity {
			t.Fatalf("v1 run at %v = %+v", start, r)
		}
	}
}

func TestTimelineV2IgnoresReplaysAndTrimsOverlapToTheNewTail(t *testing.T) {
	t.Parallel()
	s := NewSession(Params{SampleRate: 8000}, "session-test", true, Settings{WebhookSeconds: new(100)}, newDrops())
	pcm := func(n int, b byte) []byte {
		out := make([]byte, n)
		for i := range out {
			out[i] = b
		}
		return out
	}
	handle(t, s, audioFrame(10, pcm(16000, 1)))   // [10, 11)
	handle(t, s, audioFrame(10.5, pcm(8000, 2)))  // exact replay of [10.5, 11)
	handle(t, s, audioFrame(10.5, pcm(16000, 3))) // overlap: keep [11, 11.5)
	handle(t, s, audioFrame(13, pcm(2, 4)))       // gap: a new run
	handle(t, s, audioFrame(10, pcm(2, 5)))       // old replay after a gap
	buffer := s.webhookBuffer
	if len(buffer) != 16000+8000+2 || buffer[16000] != 3 || buffer[len(buffer)-1] != 4 {
		t.Fatalf("buffer length %d", len(buffer))
	}
	handle(t, s, opFrame(OpConversationID, "next"))
	handle(t, s, audioFrame(0, pcm(2, 6)))
	if s.Generation() != 1 || s.webhookBuffer[len(s.webhookBuffer)-1] != 6 {
		t.Fatal("a conversation boundary must reset v2 continuity")
	}
}

func TestProcessSignalsCloseOrAnswersCloseControlUnsupported(t *testing.T) {
	t.Parallel()
	s := NewSession(Params{SampleRate: 16000}, "session-test", false, Settings{}, newDrops())
	if a := handle(t, s, opFrame(OpProcess, `{"conversation_id":""}`)); a.Kind != ActNone {
		t.Fatal("an empty conversation id must be ignored")
	}
	a := handle(t, s, opFrame(OpProcess, `{"conversation_id":"c","language":"fr","finalization_job_id":"j"}`))
	if a.Kind != ActProcessClose || a.Close.ConversationID != "c" || a.Close.External || len(a.Reply) == 0 {
		t.Fatalf("legacy close = %+v", a)
	}
	a = handle(t, s, opFrame(OpProcess, `{"conversation_id":"c","finalization_route":"extern\u0061l"}`))
	if a.Kind != ActProcessClose || a.Close.ConversationID != "c" || !a.Close.External || a.Reply != nil {
		t.Fatalf("external close = %+v", a)
	}
	a = handle(t, s, opFrame(OpProcess, `{"conversation_id":"c","record_close_only":true,"request_id":"r1",`+
		`"phase":"commit","watermark":5}`))
	want := RecordCloseResultFrame("c", "r1", CloseCommit, "unsupported", 0)
	if a.Kind != ActReply || string(a.Reply) != string(want) {
		t.Fatalf("close control = %+v", a)
	}
}

func TestSpeakerSampleWakesConsumerImmediately(t *testing.T) {
	t.Parallel()
	s := NewSession(Params{SampleRate: 16000}, "session-test", false, Settings{}, newDrops())
	handle(t, s, opFrame(OpSpeakerSample, `{"person_id":"p","conversation_id":"c","segment_ids":["s"]}`))
	select {
	case <-s.SpeakerReady:
	default:
		t.Fatal("speaker consumer was not woken")
	}
	if got := s.Speakers.Drain(); len(got) != 1 || got[0].PersonID != "p" {
		t.Fatalf("queued speaker requests: %+v", got)
	}
}

func TestAudioKeepsItsRecordingThroughSwitch(t *testing.T) {
	s := NewSession(Params{SampleRate: 16000}, "session-test", false, Settings{AudioApps: true, WebhookSeconds: new(5)}, newDrops())
	ids := []string{"", "first", "second"}
	for i, id := range ids {
		if id != "" {
			handle(t, s, opFrame(OpConversationID, id))
		}
		handle(t, s, audioFrame(float64(i), []byte{byte(i), 0}))
	}
	s.FlushAudio()
	items := s.Audio.Take()
	if len(items) != 6 {
		t.Fatalf("batches = %d", len(items))
	}
	for i, item := range items {
		if item.ConversationID != ids[i/2] || len(item.Data) != 2 || item.Data[0] != byte(i/2) {
			t.Errorf("mixed batch %d", i)
		}
		s.Audio.Release(len(item.Data))
	}
	s.Close()
	if s.Audio.Used() != 0 {
		t.Fatal("reserved bytes after drain")
	}
}
