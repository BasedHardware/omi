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
	// ActCustody: the frame needed durable audio custody, which is not ported. The binary
	// counts it; a serving binary never admits such a session.
	ActCustody
)

// Action is the result of one frame.
type Action struct {
	Kind  ActionKind
	Reply []byte
	Close Process
}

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
		s.conversationID = f.ConversationID
		s.generation++
		s.hasLastEnd = false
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
	pcm := a.PCM
	if s.timelineV2 {
		var keep bool
		if pcm, keep = s.continue2(a.Start, pcm); !keep {
			return Action{}
		}
	}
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
		return Action{Kind: ActCustody}
	}
	return Action{}
}

// continue2 is the v2 continuity rule: an exact replay of accepted audio is ignored, an
// overlap is trimmed to its new tail, and a gap simply starts a new run.
func (s *Session) continue2(start float64, pcm []byte) ([]byte, bool) {
	bytesPerSecond := float64(s.sampleRate * 2)
	runEnd := start + float64(len(pcm))/bytesPerSecond
	if s.hasLastEnd && start-s.lastEnd < -AudioTimelineTolerance {
		if runEnd <= s.lastEnd+AudioTimelineTolerance {
			return nil, false
		}
		overlap := int((s.lastEnd - start) * bytesPerSecond)
		overlap -= overlap % 2
		if overlap >= len(pcm) {
			return nil, false
		}
		pcm = pcm[overlap:]
		runEnd = s.lastEnd + float64(len(pcm))/bytesPerSecond
	}
	s.lastEnd, s.hasLastEnd = runEnd, true
	return pcm, true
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
