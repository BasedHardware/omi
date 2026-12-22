package speakerstail

import "time"

// Conversation is the product projection returned by the assignment authority.
type Conversation map[string]any

// Speaker identifies one diarized voice within a conversation.
type Speaker struct {
	ConversationID string
	SpeakerID      int
}

// Rejection is the rejection wire model.
type Rejection struct {
	Speaker
	Kind       string   `json:"kind"`
	PersonID   *string  `json:"person_id"`
	SegmentIDs []string `json:"segment_ids"`
}

// Window selects at most twelve seconds of tenant audio.
type Window struct {
	ConversationID       string
	Start, End           float64
	PromptID, EvidenceID *string
}

// Edit binds a recording rename to its anchor conversation.
type Edit struct {
	ID string
	Rename
}

// Match is the match wire model.
type Match struct {
	ConversationID string    `json:"conversation_id"`
	Title          string    `json:"title"`
	StartedAt      time.Time `json:"started_at"`
	SpeakerID      int       `json:"speaker_id"`
	TalkSeconds    float64   `json:"talk_seconds"`
	SegmentIDs     []string  `json:"segment_ids"`
	ClipStart      float64   `json:"clip_start"`
	ClipEnd        float64   `json:"clip_end"`
	MatchLevel     string    `json:"match_level"`
}

// Matches is the matches wire model.
type Matches struct {
	Matches []Match `json:"matches"`
}

// PromptSet is the prompt set wire model.
type PromptSet struct {
	Prompts                []Prompt   `json:"prompts"`
	FirstTime              bool       `json:"first_time"`
	SaveOtherVoiceProfiles bool       `json:"save_other_voice_profiles"`
	Status                 string     `json:"status"`
	NextEligibleAt         *time.Time `json:"next_eligible_at"`
}

// Prompt is the prompt wire model.
type Prompt struct {
	ID                    string      `json:"id"`
	Kind                  string      `json:"kind"`
	Origin                string      `json:"origin"`
	ConversationID        string      `json:"conversation_id"`
	ConversationTitle     string      `json:"conversation_title"`
	ConversationStartedAt *time.Time  `json:"conversation_started_at"`
	SpeakerID             int         `json:"speaker_id"`
	SegmentIDs            []string    `json:"segment_ids"`
	ClipStart             float64     `json:"clip_start"`
	ClipEnd               float64     `json:"clip_end"`
	EvidenceID            *string     `json:"evidence_id"`
	ReceiptGeneration     *int        `json:"receipt_generation"`
	SpeakerIDScope        *string     `json:"speaker_id_scope"`
	AudioCaptureRun       *int        `json:"audio_capture_run"`
	Excerpt               string      `json:"excerpt"`
	SuggestedPersonID     *string     `json:"suggested_person_id"`
	SuggestedPersonName   *string     `json:"suggested_person_name"`
	SuggestedPersonIDs    []string    `json:"suggested_person_ids"`
	Candidates            []Candidate `json:"candidates"`
}

// Candidate is the candidate wire model.
type Candidate struct {
	PersonID   string `json:"person_id"`
	Name       string `json:"name"`
	MatchLevel *int   `json:"match_level"`
	Pinned     bool   `json:"pinned"`
}

// Answer is the answer wire model.
type Answer struct {
	PromptID          string   `json:"prompt_id"`
	Kind              string   `json:"kind"`
	Origin            string   `json:"origin"`
	ConversationID    string   `json:"conversation_id"`
	SpeakerID         *int     `json:"speaker_id"`
	SegmentIDs        []string `json:"segment_ids"`
	Answer            string   `json:"answer"`
	PersonID          *string  `json:"person_id"`
	Name              *string  `json:"name"`
	SuggestedPersonID *string  `json:"suggested_person_id"`
	FirstTime         bool     `json:"first_time"`
	EvidenceID        *string  `json:"evidence_id"`
}

// AnswerResult is the answer result wire model.
type AnswerResult struct {
	Status            string     `json:"status"`
	PersonID          *string    `json:"person_id"`
	QualityOutcome    string     `json:"quality_outcome"`
	VoiceSampleQueued bool       `json:"voice_sample_queued"`
	ConversationID    *string    `json:"conversation_id"`
	SegmentIdentities []Identity `json:"segment_identities"`
}

// Identity is the identity wire model.
type Identity struct {
	ID       string  `json:"id"`
	IsUser   bool    `json:"is_user"`
	PersonID *string `json:"person_id"`
}

// Audio is the audio wire model.
type Audio struct {
	AudioBase64     []byte  `json:"audio_base64"`
	ContentType     string  `json:"content_type"`
	DurationSeconds float64 `json:"duration_seconds"`
}

// Settings is the settings wire model.
type Settings struct {
	SpeakerTagPromptsEnabled bool `json:"speaker_tag_prompts_enabled"`
	SaveOtherVoiceProfiles   bool `json:"save_other_voice_profiles"`
}

// Patch is the patch wire model.
type Patch struct {
	SpeakerTagPromptsEnabled *bool   `json:"speaker_tag_prompts_enabled"`
	SaveOtherVoiceProfiles   *bool   `json:"save_other_voice_profiles"`
	Source                   *string `json:"source"`
}

// Voice is the voice wire model.
type Voice struct {
	SpeakerIDScope string `json:"speaker_id_scope"`
	StreamSpeaker  string `json:"stream_speaker"`
}

// Selection is the selection wire model.
type Selection struct {
	ConversationID string   `json:"conversation_id"`
	SegmentIDs     []string `json:"segment_ids"`
	SpeakerID      *int     `json:"speaker_id"`
	Voice          *Voice   `json:"voice"`
}

// Rename is the rename wire model.
type Rename struct {
	PersonID             *string     `json:"person_id"`
	IsUser               bool        `json:"is_user"`
	Selections           []Selection `json:"selections"`
	Voice                *Voice      `json:"voice"`
	WholeRecording       bool        `json:"whole_recording"`
	UseForSpeechTraining bool        `json:"use_for_speech_training"`
}

// Transcript is the transcript wire model.
type Transcript struct {
	Coverage      string   `json:"coverage"`
	Enabled       bool     `json:"enabled"`
	EpisodeID     *string  `json:"episode_id"`
	Conversations []Member `json:"conversations"`
}

// Member is the member wire model.
type Member struct {
	ID                     string    `json:"id"`
	RecordingOffsetSeconds float64   `json:"recording_offset_seconds"`
	TranscriptSegments     []Segment `json:"transcript_segments"`
}

// Segment is the segment wire model.
type Segment struct {
	ID             string  `json:"id"`
	Speaker        string  `json:"speaker"`
	SpeakerID      int     `json:"speaker_id"`
	SpeakerIDScope *string `json:"speaker_id_scope"`
	StreamSpeaker  string  `json:"stream_speaker"`
	Text           string  `json:"text"`
	Start          float64 `json:"start"`
	End            float64 `json:"end"`
	IsUser         bool    `json:"is_user"`
	PersonID       *string `json:"person_id"`
}

// Changes is the changes wire model.
type Changes struct {
	Coverage      string  `json:"coverage"`
	EpisodeID     *string `json:"episode_id"`
	Conversations []Count `json:"conversations"`
	AppliedCount  int     `json:"applied_count"`
}

// Count is the count wire model.
type Count struct {
	ConversationID string  `json:"conversation_id"`
	AppliedCount   int     `json:"applied_count"`
	Error          *string `json:"error"`
}

// Source is the source wire model.
type Source struct {
	Device string `json:"device"`
	Epoch  string `json:"epoch"`
}

// Capability is the capability wire model.
type Capability struct {
	Owner      string `json:"owner"`
	Version    int    `json:"version"`
	Generation int64  `json:"generation"`
	CloudAudio bool   `json:"cloud_audio"`
	Release    bool   `json:"release"`
	Enabled    bool   `json:"enabled"`
	Replay     bool   `json:"replay"`
	Device     string `json:"device,omitempty"`
	Epoch      string `json:"epoch,omitempty"`
}
