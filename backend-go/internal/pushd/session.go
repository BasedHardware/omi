package pushd

import (
	"strconv"
	"time"
)

// AudioTimelineTolerance is AUDIO_TIMELINE_CONTINUITY_TOLERANCE in seconds.
const AudioTimelineTolerance = 0.001

// AppTriggerSeconds is audio_bytes_trigger_delay_seconds: audio-bytes apps get 4 s batches.
const AppTriggerSeconds = 4

// Settings are the owner's per-session switches, read once when the socket opens.
type Settings struct {
	// WebhookSeconds is the developer audio-bytes webhook interval, nil when disabled.
	WebhookSeconds *int
	// AudioApps is true when an enabled app consumes realtime audio bytes.
	AudioApps bool
	// PrivateCloudSync selects durable audio custody, which pushd does not yet own.
	PrivateCloudSync bool
	// Encrypted is data_protection_level == 'enhanced': custody objects are sealed with the
	// owner's key.
	Encrypted bool
}

// ActionKind is what the binary must do after a frame. The set is closed.
type ActionKind uint8

// Actions.
const (
	// ActNone: the frame changed only session state or queues.
	ActNone ActionKind = iota
	// ActReply: send Reply to listen now.
	ActReply
	// ActProcessClose: an external or legacy process frame signals the end of recording.
	ActProcessClose
	// ActCustody: an accepted opcode-101 run of a private-cloud session. Run is what the
	// binary's custody session buffers: the token for its conversation is registered before
	// the run is buffered (custody row 1).
	ActCustody
	// ActConversation: opcode 103 on a private-cloud session. Switch names the conversation
	// being left; the custody session cuts the open window before the new id applies.
	ActConversation
)

// Action is the result of one frame.
type Action struct {
	Kind   ActionKind
	Reply  []byte
	Close  Process
	Run    CustodyRun
	Switch ConversationSwitch
}

// CustodyRun is one accepted opcode-101 run for the durable private-cloud window, after
// audio-timeline v2 continuity: what Python's append_window_run receives.
type CustodyRun struct {
	// ConversationID is the session's conversation when the run arrived; empty before the
	// first 103, which Python commits under "unlinked".
	ConversationID string
	// Start is the run's start: listen's timestamp, or the v2 projected start after an
	// overlap is trimmed.
	Start float64
	PCM   []byte
	// GapBefore is v2 only: the run starts more than 2 ms after the last accepted run ended.
	GapBefore bool
	// Discontinuity is v2 only: the run starts beyond the continuity tolerance, so the open
	// window must be cut before this run (pusher.py's positive-delta flush).
	Discontinuity bool
}

// ConversationSwitch is one 103 on a private-cloud session.
type ConversationSwitch struct {
	From, To string
}

// discontinuityGap is pusher.py's run_gap_before threshold (delta > 0.002 s).
const discontinuityGap = 0.002

// Session is one /v1/trigger/listen connection's state. Handle is called only from the
// receive loop; the queues are shared with the consumers and guard themselves.
type Session struct {
	sampleRate     int
	settings       Settings
	timelineV2     bool
	conversationID string
	generation     int
	lastEnd        float64
	hasLastEnd     bool
	sessionID      string
	transcriptSeq  uint64
	appBuffer      []byte
	webhookBuffer  []byte

	Transcripts  *Ring[TranscriptItem]
	Speakers     *Ring[SpeakerItem]
	SpeakerReady chan struct{}
	Audio        *OptionalAudio
}

// NewSession starts a session for an admitted socket.
func NewSession(p Params, sessionID string, timelineV2 bool, settings Settings, obs Observer) *Session {
	return &Session{
		sampleRate:   p.SampleRate,
		settings:     settings,
		timelineV2:   timelineV2,
		Transcripts:  NewRing[TranscriptItem](TranscriptQueueMax, QueueTranscript, obs),
		Speakers:     NewRing[SpeakerItem](SpeakerQueueMax, QueueSpeaker, obs),
		SpeakerReady: make(chan struct{}, 1),
		Audio:        NewOptionalAudio(obs),
		sessionID:    sessionID,
	}
}

// ConversationID is the id set by the latest opcode 103, empty before the first.
func (s *Session) ConversationID() string { return s.conversationID }

// Generation counts conversation boundaries; it retires v2 continuity on each.
func (s *Session) Generation() int { return s.generation }

// Handle applies one parsed frame. now stamps speaker-sample requests.
func (s *Session) Handle(f Frame, now time.Time) Action {
	switch f.Op {
	case OpHeartbeat:
		return Action{}
	case OpConversationID:
		from := s.conversationID
		s.conversationID = f.ConversationID
		s.generation++
		s.hasLastEnd = false
		if s.settings.PrivateCloudSync {
			return Action{Kind: ActConversation, Switch: ConversationSwitch{From: from, To: f.ConversationID}}
		}
		return Action{}
	case OpTranscript:
		s.transcriptSeq++
		memoryID := f.Transcript.MemoryID
		if memoryID == "" {
			// A transcript never rebinds the session; it only routes by its own id.
			memoryID = s.conversationID
		}
		s.Transcripts.Push(TranscriptItem{
			RequestID: s.sessionID + ":" + strconv.FormatUint(s.transcriptSeq, 10),
			Segments:  f.Transcript.Segments,
			MemoryID:  memoryID,
		})
		return Action{}
	case OpProcess:
		return s.process(f.Process)
	case OpSpeakerSample:
		if f.SpeakerSample.Queued {
			s.Speakers.Push(SpeakerItem{
				PersonID: f.SpeakerSample.PersonID, ConversationID: f.SpeakerSample.ConversationID,
				SegmentIDs: f.SpeakerSample.SegmentIDs, QueuedAt: now,
			})
			select {
			case s.SpeakerReady <- struct{}{}:
			default:
			}
		}
		return Action{}
	case OpAudio:
		return s.audio(f.Audio)
	case OpFinalizationResult, OpAudioTimelineAck, OpAudioCustodyAck, OpRecordCloseResult:
	}
	return Action{}
}

func (s *Session) process(p Process) Action {
	if p.ConversationID == "" {
		return Action{}
	}
	if p.CloseOnly {
		// pushd never advertises record-close v2 (no opcode 204), so Python's
		// close_protocol is None and every control answers unsupported at watermark 0.
		return Action{Kind: ActReply, Reply: RecordCloseResultFrame(p.ConversationID, p.RequestID, p.Phase, "unsupported", 0)}
	}
	action := Action{Kind: ActProcessClose, Close: p}
	if !p.External {
		action.Reply = legacyFinalizationReply(p)
	}
	return action
}

// audio applies audio-timeline v2 continuity, then feeds the optional consumers.
func (s *Session) audio(a Audio) Action {
	run := CustodyRun{ConversationID: s.conversationID, Start: a.Start, PCM: a.PCM}
	if s.timelineV2 {
		var keep bool
		if run, keep = s.continue2(run); !keep {
			return Action{}
		}
	}
	pcm := run.PCM
	if s.settings.AudioApps {
		s.appBuffer = s.extend(s.appBuffer, pcm, QueueAppBuffer)
	}
	if s.settings.WebhookSeconds != nil {
		s.webhookBuffer = s.extend(s.webhookBuffer, pcm, QueueWebhookBuffer)
	}
	if s.settings.AudioApps && len(s.appBuffer) >= FlushBytes(s.sampleRate, AppTriggerSeconds) {
		s.Audio.enqueue(AudioItem{Kind: AudioApp, SampleRate: s.sampleRate, Data: s.appBuffer})
		s.appBuffer = nil
	}
	if s.settings.WebhookSeconds != nil && len(s.webhookBuffer) >= FlushBytes(s.sampleRate, *s.settings.WebhookSeconds) {
		s.Audio.enqueue(AudioItem{Kind: AudioWebhook, SampleRate: s.sampleRate, Data: s.webhookBuffer})
		s.webhookBuffer = nil
	}
	if s.settings.PrivateCloudSync {
		return Action{Kind: ActCustody, Run: run}
	}
	return Action{}
}

// continue2 is the v2 continuity rule: an exact replay of accepted audio is ignored, an
// overlap is trimmed to its new tail and continues from the accepted end, and a gap starts
// a new run that the custody window must not concatenate across.
func (s *Session) continue2(run CustodyRun) (CustodyRun, bool) {
	bytesPerSecond := float64(s.sampleRate * 2)
	runEnd := run.Start + float64(len(run.PCM))/bytesPerSecond
	if s.hasLastEnd {
		delta := run.Start - s.lastEnd
		run.GapBefore = delta > discontinuityGap
		run.Discontinuity = delta > AudioTimelineTolerance
		if delta < -AudioTimelineTolerance {
			if runEnd <= s.lastEnd+AudioTimelineTolerance {
				return CustodyRun{}, false
			}
			overlap := int((s.lastEnd - run.Start) * bytesPerSecond)
			overlap -= overlap % 2
			if overlap >= len(run.PCM) {
				return CustodyRun{}, false
			}
			run.PCM = run.PCM[overlap:]
			run.Start = s.lastEnd
			runEnd = s.lastEnd + float64(len(run.PCM))/bytesPerSecond
		}
	}
	s.lastEnd, s.hasLastEnd = runEnd, true
	return run, true
}

func (s *Session) extend(buffer, pcm []byte, name string) []byte {
	if len(pcm) == 0 || !s.Audio.reserve(len(pcm), name) {
		return buffer
	}
	return append(buffer, pcm...)
}

// Close releases the reservations of partial buffers that will never be queued. Python
// drops them at session end without dispatch.
func (s *Session) Close() {
	s.Audio.Release(len(s.appBuffer) + len(s.webhookBuffer))
	s.appBuffer, s.webhookBuffer = nil, nil
}
