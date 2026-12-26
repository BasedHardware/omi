package synchttp

import "encoding/json"

// FrameRange describes the outcome for one contiguous source interval.
type FrameRange struct {
	Root   string `json:"capture_root"`
	Epoch  int64  `json:"clock_epoch"`
	Start  int64  `json:"start"`
	End    int64  `json:"end"`
	Status string `json:"status"`
}

// Result exposes only the public fields of a terminal job, in the order of Python's
// SyncLocalFilesResultResponse.
type Result struct {
	explicitFalse        bool
	New                  []string      `json:"new_memories"`
	Updated              []string      `json:"updated_memories"`
	Failed               int           `json:"failed_segments"`
	Total                int           `json:"total_segments"`
	Errors               []string      `json:"errors"`
	Held                 *bool         `json:"held_audio,omitempty"`
	SpeechDetectedNoText bool          `json:"speech_detected_no_text,omitempty"`
	Outcomes             *[]FrameRange `json:"frame_outcomes_v1,omitempty"`
}

// UnmarshalJSON distinguishes an explicit false in a ledger result from a
// missing speech verdict on a session response.
func (r *Result) UnmarshalJSON(data []byte) error {
	type wire Result
	var v struct {
		wire
		Speech *bool `json:"speech_detected_no_text"`
	}
	if err := json.Unmarshal(data, &v); err != nil {
		return err
	}
	*r = Result(v.wire)
	if v.Speech != nil {
		r.SpeechDetectedNoText = *v.Speech
		r.explicitFalse = !*v.Speech
	}
	return nil
}

// MarshalJSON preserves the Python model's empty-list defaults.
func (r Result) MarshalJSON() ([]byte, error) {
	type wire Result
	if r.New == nil {
		r.New = []string{}
	}
	if r.Updated == nil {
		r.Updated = []string{}
	}
	if r.Errors == nil {
		r.Errors = []string{}
	}
	if r.explicitFalse {
		return json.Marshal(struct {
			wire
			Speech bool `json:"speech_detected_no_text"`
		}{wire(r), r.SpeechDetectedNoText})
	}
	return json.Marshal(wire(r))
}
