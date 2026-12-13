package lep_test

import (
	"errors"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/stream/listen/lep"
)

type wireControl struct {
	CoalesceMs    int64   `json:"coalesce_ms"`
	VAD           bool    `json:"vad"`
	VADFromSample *uint64 `json:"vad_from_sample"`
}

type controlVector struct {
	Description string       `json:"description"`
	Text        string       `json:"text"`
	Result      string       `json:"result"`
	Control     *wireControl `json:"control"`
	Error       string       `json:"error"`
}

func TestEveryEdgeControlVectorIsClassifiedAndParsedAsTheContractSays(t *testing.T) {
	t.Parallel()
	for name, v := range load[controlVector](t, "edge_control/*.json") {
		kind, got, err := lep.ParseUpstream([]byte(v.Text))
		switch v.Result {
		case "forward":
			if kind != lep.UpstreamForward || err != nil {
				t.Errorf("%s: got %v, %v; want forward", name, kind, err)
			}
		case "control":
			want := lep.Control{Coalesce: time.Duration(v.Control.CoalesceMs) * time.Millisecond, VAD: v.Control.VAD}
			if v.Control.VADFromSample != nil {
				want.VADFrom, want.HasVADFrom = *v.Control.VADFromSample, true
			}
			if kind != lep.UpstreamControl || err != nil || got != want {
				t.Errorf("%s: got %v %+v, %v; want %+v", name, kind, got, err, want)
			}
		case "error":
			e, ok := errors.AsType[*lep.ControlError](err)
			if kind != lep.UpstreamControl || !ok || e.Fault.String() != v.Error {
				t.Errorf("%s: got %v, %v; want a refused control with %s", name, kind, err, v.Error)
			}
		default:
			t.Fatalf("%s: unknown result %q", name, v.Result)
		}
	}
}

func TestARefusedEdgeControlIsNeverForwardedAndNamesNoMessageText(t *testing.T) {
	t.Parallel()
	for _, text := range []string{
		`{"type": "edge_control", "version": 1, "coalesce_ms": 200, "vad": true, "secret-transcript-words": 1}`,
		`{"type": "edge_control", "version": 1, "coalesce_ms": 9223372036854775807, "vad": true}`,
		`{"type": "edge_control", "version": "1", "coalesce_ms": 200, "vad": true}`,
		`{"type": "edge_control", "version": 1, "coalesce_ms": 200, "vad": true, "vad_from_sample": null}`,
		`{"type": "edge_control", "coalesce_ms": 200, "vad": true}`,
	} {
		kind, _, err := lep.ParseUpstream([]byte(text))
		if kind != lep.UpstreamControl || err == nil {
			t.Errorf("%s: got %v, %v; want a refused control", text, kind, err)
			continue
		}
		if e, _ := errors.AsType[*lep.ControlError](err); e.Field == "secret-transcript-words" {
			t.Errorf("the error carries text from the message: %v", err)
		}
	}
}

func TestAnEdgeControlIsRecognisedByItsDecodedTypeNotItsBytes(t *testing.T) {
	t.Parallel()
	bs := `\`
	for name, text := range map[string]string{
		"an escape in the value":  `{"type":"edge` + bs + `u005fcontrol","version":1,"coalesce_ms":200,"vad":true}`,
		"an escape in the key":    `{"typ` + bs + `u0065":"edge_control","version":1,"coalesce_ms":200,"vad":true}`,
		"leading JSON whitespace": " \n\t" + `{"type":"edge_control","version":1,"coalesce_ms":200,"vad":true}`,
	} {
		kind, got, err := lep.ParseUpstream([]byte(text))
		if kind != lep.UpstreamControl || err != nil || got.Coalesce != 200*time.Millisecond || !got.VAD {
			t.Errorf("%s: got %v %+v, %v; want the control consumed", name, kind, got, err)
		}
	}
	// Keys are case-sensitive, as in Python: "Type" is not "type".
	if kind, _, err := lep.ParseUpstream([]byte(`{"Type":"edge_control","version":1}`)); kind != lep.UpstreamForward || err != nil {
		t.Errorf("a message keyed Type was consumed: %v, %v", kind, err)
	}
}
