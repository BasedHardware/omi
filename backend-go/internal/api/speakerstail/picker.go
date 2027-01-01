package speakerstail

import "github.com/BasedHardware/omi/backend-go/internal/platform/apix"

// PickerLine is RecordingTranscriptSegment in JSON mode.
type PickerLine struct {
	ID           string            `json:"id"`
	Text         string            `json:"text"`
	Original     *string           `json:"original_text,omitempty"`
	Speaker      *string           `json:"speaker"`
	SpeakerID    int               `json:"speaker_id"`
	Scope        *string           `json:"speaker_id_scope"`
	Stream       string            `json:"stream_speaker"`
	User         bool              `json:"is_user"`
	Person       *string           `json:"person_id"`
	Label        *string           `json:"speaker_label_source"`
	Start        apix.Float        `json:"start"`
	End          apix.Float        `json:"end"`
	Translations []Translation     `json:"translations"`
	Processed    bool              `json:"speech_profile_processed"`
	Provider     *string           `json:"stt_provider"`
	Match        *string           `json:"speaker_match_source"`
	Status       string            `json:"speaker_identity_status"`
	Alignment    *string           `json:"audio_alignment,omitempty"`
	Run          *int              `json:"audio_capture_run,omitempty"`
	Recurring    *string           `json:"recurring_voice_id,omitempty"`
	Candidates   *[]VoiceCandidate `json:"voice_candidates,omitempty"`
}

// Translation is the localized text of a line.
type Translation struct {
	Lang string `json:"lang"`
	Text string `json:"text"`
}

// VoiceCandidate allows missing and explicit null values independently.
type VoiceCandidate struct {
	Person  *any `json:"person_id,omitempty"`
	Level   *any `json:"level,omitempty"`
	Suggest *any `json:"suggest,omitempty"`
}
