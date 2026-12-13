package batchstub

import "testing"

func TestTimelineClipsSpansAndTakesFaultOnce(t *testing.T) {
	t.Parallel()
	r, err := newRecognizer(recognizerSpec{Faults: map[string]string{"u1@2-4s": "empty_once"}}, []byte(`{
		"version":1,"language":"en","repeat_seconds":10,
		"words":[{"start":2.5,"end":3,"text":"test"},{"start":3.5,"end":4.5,"text":"boundary"}],
		"vad":[{"start":1,"end":5}]
	}`))
	if err != nil {
		t.Fatal(err)
	}
	p := piece{upload: "u1", source: audio{Seconds: 6}, interval: interval{2, 4}}
	first, second := r.read(p), r.read(p)
	if len(first.words) != 0 || first.fault != "empty_once" || second.fault != "" || len(second.words) != 1 {
		t.Fatal("one-shot fault or interior word clipping was incorrect")
	}
	if second.words[0].Start != 0.5 || len(second.vad) != 1 || second.vad[0].Start != 0 || second.vad[0].End != 2 {
		t.Fatal("recognition clocks were not clipped and rebased")
	}
}
