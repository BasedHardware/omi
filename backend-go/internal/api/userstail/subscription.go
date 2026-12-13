package userstail

// Backlog projects waiting recordings after an explicit processing choice.
type Backlog struct {
	State           string   `json:"state"`
	Exhausted       bool     `json:"budget_exhausted"`
	Count           int64    `json:"held_audio_count"`
	Seconds         int64    `json:"held_audio_seconds"`
	Deferred        int64    `json:"deferred_conversations"`
	DeferredSeconds int64    `json:"deferred_seconds"`
	Units           float64  `json:"estimated_units"`
	Hours           float64  `json:"estimated_hours"`
	Percent         float64  `json:"estimated_percent"`
	Remaining       *float64 `json:"remaining_units"`
	Exceeds         bool     `json:"exceeds_remaining"`
}

// Subscription carries the public entitlement fields only. Nested catalog objects
// are projected by billing before they cross the port.
type Subscription struct {
	Plan             object     `json:"subscription"`
	SecondsUsed      int64      `json:"transcription_seconds_used"`
	SecondsLimit     int64      `json:"transcription_seconds_limit"`
	WordsUsed        int64      `json:"words_transcribed_used"`
	WordsLimit       int64      `json:"words_transcribed_limit"`
	InsightsUsed     int64      `json:"insights_gained_used"`
	InsightsLimit    int64      `json:"insights_gained_limit"`
	Plans            []object   `json:"available_plans"`
	Show             bool       `json:"show_subscription_ui"`
	Trial            bool       `json:"trial_eligible"`
	ChatUsed         float64    `json:"chat_quota_used"`
	ChatUnit         *string    `json:"chat_quota_unit"`
	ChatPercent      float64    `json:"chat_quota_percent"`
	ChatAllowed      bool       `json:"chat_quota_allowed"`
	ChatReset        *int64     `json:"chat_quota_reset_at"`
	Phone            object     `json:"phone_call_quota"`
	GrandfatherUntil *int64     `json:"desktop_grandfather_until"`
	Allowance        *Allowance `json:"transcription_allowance"`
	Held             *HeldAudio `json:"held_audio,omitempty"`
	Backlog          *Backlog   `json:"processing_backlog,omitempty"`
	Vectors          *bool      `json:"cloud_screen_vectors,omitempty"`
	PaymentIssue     object     `json:"payment_issue,omitempty"`
	Play             object     `json:"play_billing,omitempty"`
	Prepaid          *bool      `json:"prepaid_code_redeem,omitempty"`
	Warning          object     `json:"free_minutes_warning,omitempty"`
}

// Allowance distinguishes unresolved closed quotas from unlimited access.
type Allowance struct {
	Mode      string `json:"mode"`
	Remaining *int64 `json:"remaining_seconds"`
	Reason    string `json:"reason"`
	Limit     *int64 `json:"-"`
}

func (s *Subscription) project() {
	if s.Plans == nil {
		s.Plans = []object{}
	}
	a := s.Allowance
	if a == nil || a.Remaining != nil && (a.Limit == nil || *a.Limit <= 0) {
		return
	}
	s.SecondsLimit = 0
	if a.Limit != nil {
		s.SecondsLimit = *a.Limit
	}
	if limits, ok := s.Plan["limits"].(object); ok {
		limits["transcription_seconds"] = a.Limit
	}
}

// FreeSeconds is the monthly on-demand allowance and the lifetime introductory ceiling.
const FreeSeconds = 18_000

// HeldRecording contains no object reference or capture evidence.
type HeldRecording struct {
	ID        string `json:"id"`
	StartedAt int64  `json:"started_at"`
	Seconds   int64  `json:"seconds"`
}

// HeldAudio totals include all recordings, even beyond the returned page.
type HeldAudio struct {
	Count      int64           `json:"count"`
	Seconds    int64           `json:"seconds"`
	Recordings []HeldRecording `json:"recordings"`
	ResetAt    int64           `json:"reset_at"`
	RetainLive bool            `json:"retain_live"`
	State      string          `json:"state"`
}
