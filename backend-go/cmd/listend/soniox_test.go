package main

import (
	"bytes"
	"encoding/json"
	"errors"
	"os"
	"os/exec"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/stream/listen/soniox"
)

const replaySection = `"soniox_replay":{"mode":"replay_only","percent":0,"language":"en"},`

func replayPin(t *testing.T, section string) (policyPin, bool) {
	t.Helper()
	t.Setenv("OMI_ENV_STAGE", "prod")
	t.Setenv("OMI_DEPLOYMENT", "")
	name := policyFixture(t, strings.Replace(validPolicy, "{", "{"+section, 1))
	return loadPolicy(name, "based-hardware", "omi-uc1", policyNow())
}

func TestSonioxReplayRequiresPinnedZero(t *testing.T) {
	for _, bad := range []string{
		strings.Replace(replaySection, ":0", ":1", 1),
		strings.Replace(replaySection, `"percent":0,`, "", 1),
		strings.Replace(replaySection, ":0", ":null", 1),
		strings.Replace(replaySection, "replay_only", "live", 1),
		strings.Replace(replaySection, `"en"`, `"unsupported"`, 1),
		strings.Replace(replaySection, "{", `{"api_key":"ignored",`, 1),
	} {
		if _, ok := replayPin(t, bad); ok {
			t.Fatal("unsafe section admitted")
		}
	}
	if p, ok := replayPin(t, ""); !ok || p.policy.SonioxReplay != nil {
		t.Fatal("batch-only snapshot changed")
	}
	p, ok := replayPin(t, replaySection)
	if !ok {
		t.Fatal("replay policy rejected")
	}
	stream, _, err := soniox.Open(*p.policy.SonioxReplay, p.current, policyNow())
	if err != nil {
		t.Fatal(err)
	}
	if err = os.WriteFile(p.path, []byte("{}"), 0600); err != nil {
		t.Fatal(err)
	}
	if _, err = stream.Audio(policyNow(), []byte{1, 2}); !errors.Is(err, soniox.ErrPolicy) {
		t.Fatal("continued on replacement")
	}
}

// Replay both provider implementations against the same synthetic input.
// No socket is dialed. Only the isolated Python test process writes rows.
func TestSonioxPythonDurableReplay(t *testing.T) {
	python := os.Getenv("LISTEND_TEST_PYTHON")
	if python == "" {
		t.Skip("set LISTEND_TEST_PYTHON to the backend interpreter")
	}
	store := docstoretest.Open(t)
	project := strings.Split(store.Raw.Doc("a/b").Path, "/")[1]
	p, ok := replayPin(t, replaySection)
	if !ok {
		t.Fatal("missing replay policy")
	}
	now := policyNow()
	stream, config, err := soniox.Open(*p.policy.SonioxReplay, p.current, now)
	if err != nil {
		t.Fatal(err)
	}
	pcm := bytes.Repeat([]byte{1, 0}, 16000)
	partial, err := stream.Audio(now, pcm[:1])
	if err != nil || partial.Data != nil {
		t.Fatal("partial sample emitted")
	}
	audio, err := stream.Audio(now, pcm[1:])
	if err != nil || !audio.Binary || !bytes.Equal(audio.Data, pcm) {
		t.Fatal("PCM order")
	}
	final, err := stream.Finalize(now)
	if err != nil || final.Binary {
		t.Fatal("checkpoint")
	}
	responses := []json.RawMessage{
		[]byte(`{"tokens":[{"text":"Hel","start_ms":10,"end_ms":95,"speaker":"1","language":"en","is_final":true},{"text":"lo"}]}`),
		[]byte(`{"tokens":[{"text":"lo","start_ms":95,"end_ms":180,"speaker":1,"language":"en","is_final":true},{"text":" monde","translation_status":"translation","is_final":true},{"text":" world"}]}`),
		[]byte(`{"tokens":[{"text":" world","start_ms":240,"end_ms":380,"speaker":"1","language":"en","is_final":true},{"text":"<fin>","is_final":true}]}`),
		[]byte(`{"tokens":[{"text":" Nice","start_ms":400,"end_ms":545,"speaker":"2","language":"en","is_final":true},{"text":"!","start_ms":545,"end_ms":600,"speaker":2,"language":"fr","is_final":true}],"total_audio_proc_ms":1700}`),
		[]byte(`{"tokens":[{"text":" Again","start_ms":710,"end_ms":930,"speaker":"1","language":"en","is_final":true}],"finished":true}`),
	}
	var batches [][]soniox.Segment
	for i, raw := range responses {
		if i == len(responses)-1 {
			end, pending, finishErr := stream.Finish(now)
			batches = append(batches, pending.Batches...)
			if finishErr != nil || end.Binary || end.Data == nil || len(end.Data) != 0 {
				t.Fatal("end marker")
			}
		}
		out, receiveErr := stream.Receive(now, raw)
		if receiveErr != nil || out.Checkpoint != (i == 2) || out.Finished != (i == len(responses)-1) {
			t.Fatalf("response %d: %v", i, receiveErr)
		}
		batches = append(batches, out.Batches...)
	}
	payload, err := json.Marshal(map[string]any{"config": json.RawMessage(config.Data), "audio": audio.Data, "finalize": json.RawMessage(final.Data), "responses": responses, "batches": batches})
	if err != nil {
		t.Fatal(err)
	}
	cmd := exec.CommandContext(t.Context(), python, "testdata/soniox_replay.py", project)
	cmd.Stdin = bytes.NewReader(payload)
	cmd.Env = []string{"PATH=" + os.Getenv("PATH"), "FIRESTORE_EMULATOR_HOST=" + os.Getenv("FIRESTORE_EMULATOR_HOST"), "REDIS_TEST_ADDR=" + os.Getenv("REDIS_TEST_ADDR"), "REDIS_TEST_PASSWORD=" + os.Getenv("REDIS_TEST_PASSWORD"), "PYTHONDONTWRITEBYTECODE=1"}
	if output, runErr := cmd.CombinedOutput(); runErr != nil {
		t.Fatalf("Python replay: %v\n%s", runErr, output)
	}
}
