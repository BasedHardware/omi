package rules

// HomeStep projects the existing wire vocabulary without consulting a clock.
func HomeStep(r Row) string {
	switch r.State {
	case Open, Erased:
		return ""
	case Sealed, Transcribing, Held:
		return "transcribing"
	case WordsSaved:
		return "writing_notes"
	case Visible:
		return "ready"
	case Silent, NoAudio:
		return "noise"
	case Failed:
		return "failed"
	}
	return ""
}
