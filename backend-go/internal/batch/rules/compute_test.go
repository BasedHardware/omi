package rules

import (
	"math"
	"strings"
	"testing"
	"time"
)

const testVADHash = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"

func computeFixture(action ComputeAction) ComputeInput {
	return ComputeInput{
		Unit:   Unit{Key: UnitKey{SegmentID: "segment"}, DurationSeconds: 10, RequiresAdmission: true},
		Action: action, Now: time.Unix(1_000, 0), LeaseUntil: time.Unix(1_120, 0),
		Token: 3, CurrentToken: 3, AdmissionToken: 3, Attempt: 1, MaxAttempts: 3,
	}
}

func resultFixture() ResultReceipt {
	return ResultReceipt{Operation: "speech-operation", Object: ObjectRef{URI: "gs://results/r", Generation: 5}, Outcome: Success}
}

func TestComputeCompletionAndReplay(t *testing.T) {
	t.Parallel()
	languageReceipt := []byte(`{"version":1,"language":"en","route":"parakeet","word_count":1,"letters":3,"incompatible_letters":0,"scripts":{"other":0,"latin":3,"greek":0,"cyrillic":0}}`)
	for _, tc := range []struct {
		name string
		edit func(*ComputeInput)
		want ComputeDisposition
	}{
		{"first completion", func(*ComputeInput) {}, ComputeReady},
		{"valid optional language receipt", func(in *ComputeInput) { in.Result.LanguageReceipt = languageReceipt }, ComputeReady},
		{"no grant", func(in *ComputeInput) { in.AdmissionToken = 0 }, ComputeStale},
		{"expired exactly now", func(in *ComputeInput) { in.LeaseUntil = in.Now }, ComputeStale},
		{"old token", func(in *ComputeInput) { in.CurrentToken++ }, ComputeStale},
		{"replay after expiry", func(in *ComputeInput) {
			in.LeaseUntil = in.Now
			setComputeReplay(in)
		}, ComputeReplay},
		{"legacy stored result omits language receipt", func(in *ComputeInput) {
			setComputeReplay(in)
			in.Result.LanguageReceipt = languageReceipt
		}, ComputeReplay},
		{"old worker omits language receipt", func(in *ComputeInput) {
			setComputeReplay(in)
			in.SettledResult.LanguageReceipt = languageReceipt
		}, ComputeReplay},
		{"explicit null optional receipt is absent", func(in *ComputeInput) {
			setComputeReplay(in)
			in.Result.LanguageReceipt = []byte("null")
			in.SettledResult.LanguageReceipt = languageReceipt
		}, ComputeReplay},
		{"optional receipt JSON order irrelevant", func(in *ComputeInput) {
			setComputeReplay(in)
			in.Result.LanguageReceipt = languageReceipt
			in.SettledResult.LanguageReceipt = []byte(`{"route":"parakeet","word_count":1,"letters":3,"scripts":{"latin":3,"greek":0,"cyrillic":0,"other":0},"language":"en","version":1,"incompatible_letters":0}`)
		}, ComputeReplay},
		{"different receipt on both sides", func(in *ComputeInput) {
			setComputeReplay(in)
			in.Result.LanguageReceipt = languageReceipt
			in.SettledResult.LanguageReceipt = []byte(strings.ReplaceAll(string(languageReceipt), "parakeet", "modulate"))
		}, ComputeStale},
		{"changed URI", func(in *ComputeInput) { setComputeReplay(in); in.Result.Object.URI += "2" }, ComputeStale},
		{"changed generation", func(in *ComputeInput) { setComputeReplay(in); in.Result.Object.Generation++ }, ComputeStale},
		{"changed operation", func(in *ComputeInput) { setComputeReplay(in); in.Result.Operation += "2" }, ComputeStale},
		{"changed outcome", func(in *ComputeInput) { setComputeReplay(in); in.Result.Outcome = Silence }, ComputeStale},
		{"changed settled token", func(in *ComputeInput) { setComputeReplay(in); in.SettledToken++ }, ComputeStale},
		{"malformed optional receipt", func(in *ComputeInput) {
			in.Result.LanguageReceipt = []byte(`{"version":1,"word":"text"}`)
		}, ""},
		{"overlong result reference", func(in *ComputeInput) { in.Result.Object.URI = strings.Repeat("é", 1025) }, ""},
		{"bad image digest", func(in *ComputeInput) { in.Result.WorkerImageDigest = "sha256:abc" }, ""},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			in, result := computeFixture(ComputeComplete), resultFixture()
			in.Result = &result
			tc.edit(&in)
			got, err := DecideCompute(in, testVADHash)
			if got.Disposition != tc.want || (err != nil) != (tc.want == "") {
				t.Fatalf("disposition = %q, err = %v, want %q", got.Disposition, err, tc.want)
			}
			if tc.want == ComputeReplay && got.Result != in.SettledResult {
				t.Fatal("replay must return the persisted receipt")
			}
		})
	}
}

func setComputeReplay(in *ComputeInput) {
	prior := *in.Result
	in.SettledResult, in.SettledToken = &prior, in.Token
}

func TestComputeRetryBackoffAndDue(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct{ attempt, seconds int }{
		{math.MinInt, 5}, {0, 5}, {1, 5}, {2, 10}, {3, 20}, {4, 40}, {5, 80},
		{6, 160}, {7, 320}, {8, 600}, {9, 600}, {math.MaxInt, 600},
	} {
		if got, want := ComputeRetryDelay(tc.attempt), time.Duration(tc.seconds)*time.Second; got != want {
			t.Errorf("attempt %d delay = %v, want %v", tc.attempt, got, want)
		}
	}
	now := time.Unix(1_000, 0)
	if ComputeRetryDue(now, now.Add(time.Nanosecond)) || !ComputeRetryDue(now, now) ||
		!ComputeRetryDue(now, now.Add(-time.Nanosecond)) || ComputeRetryDue(now, time.Time{}) {
		t.Fatal("incorrect inclusive due boundary")
	}
}

func TestComputeRetryQuarantineAndRefund(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		name   string
		action ComputeAction
		edit   func(*ComputeInput)
		want   ComputeDisposition
		reason string
		delay  time.Duration
		refund bool
		streak int
	}{
		{"retryable failure", ComputeFail, func(*ComputeInput) {}, ComputeRetry, "worker_failed", 5 * time.Second, false, 0},
		{"worker cap reached", ComputeFail, func(i *ComputeInput) { i.Attempt = 3 }, ComputeQuarantine, "worker_failed", 0, false, 0},
		{"explicit quarantine", ComputeFail, func(i *ComputeInput) { i.Evidence.Quarantine = true }, ComputeQuarantine, "worker_failed", 0, false, 0},
		{"validated failure", ComputeFail, func(i *ComputeInput) {
			i.Evidence.WorkerFailure = []byte(`{"stage":"fetch_decode","reason":"staged_audio_invalid"}`)
		}, ComputeQuarantine, "worker_failed", 0, false, 0},
		{"unbounded worker diagnostic", ComputeFail, func(i *ComputeInput) {
			i.Evidence.WorkerFailure = []byte(`{"stage":"fetch_decode","reason":"raw text"}`)
		}, "", "", 0, false, 0},
		{"closed padded retry", ComputeFail, func(i *ComputeInput) { i.Evidence.PaddedRetry = "invalid" }, "", "", 0, false, 0},
		{"wrong token", ComputeFail, func(i *ComputeInput) { i.Token-- }, ComputeStale, "", 0, false, 0},
		{"not yet expired", ComputeExpire, func(*ComputeInput) {}, ComputeStale, "", 0, false, 0},
		{"expiry at boundary with observe-only cap", ComputeExpire, func(i *ComputeInput) {
			i.LeaseUntil, i.Attempt = i.Now, 4
		}, ComputeRetry, "lease_expired", 40 * time.Second, false, 0},
		{"expiry uses separate serving cap", ComputeExpire, func(i *ComputeInput) {
			i.LeaseUntil, i.ExpiryMaxAttempts = i.Now, 1
		}, ComputeQuarantine, "worker_failed", 0, false, 0},
		{"Go release retries a charged attempt independently of expiry", ComputeRelease, func(i *ComputeInput) {
			i.Attempt, i.ExpiryMaxAttempts = 2, 1
		}, ComputeRetry, "lease_released", 10 * time.Second, false, 0},
		{"defer refunds attempt", ComputeDefer, func(i *ComputeInput) { i.RetryAfter = -time.Second }, ComputeWait, "", time.Second, true, 0},
		{"defer clamps long wait", ComputeDefer, func(i *ComputeInput) { i.RetryAfter = 25 * time.Hour }, ComputeWait, "", 24 * time.Hour, true, 0},
		{"admission refusal uses growing floor", ComputeDefer, func(i *ComputeInput) {
			i.AdmissionRefused, i.RefusalStreak, i.HeldReason = true, 2, "allowance_exhausted"
		}, ComputeWait, "allowance_exhausted", 120 * time.Second, true, 3},
		{"admission refusal caps streak and floor", ComputeDefer, func(i *ComputeInput) {
			i.AdmissionRefused, i.RefusalStreak = true, 5
		}, ComputeWait, "", 300 * time.Second, true, 5},
		{"invalid refusal streak restarts", ComputeDefer, func(i *ComputeInput) {
			i.AdmissionRefused, i.RefusalStreak = true, 6
		}, ComputeWait, "", 30 * time.Second, true, 1},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			in := computeFixture(tc.action)
			tc.edit(&in)
			got, err := DecideCompute(in, testVADHash)
			wantDue := time.Time{}
			if tc.delay > 0 {
				wantDue = in.Now.Add(tc.delay)
			}
			if (err != nil) != (tc.want == "") || got.Disposition != tc.want || got.Reason != tc.reason ||
				!got.DueAt.Equal(wantDue) || got.RefundAttempt != tc.refund || got.RefusalStreak != tc.streak {
				t.Fatalf("decision = %+v with error %v, want %s %s due %v refund %v streak %d",
					got, err, tc.want, tc.reason, wantDue, tc.refund, tc.streak)
			}
		})
	}
}

func TestComputeSpeechEvidence(t *testing.T) {
	t.Parallel()
	zero, positive, negative, excessive, nan := 0.0, 1.0, -1.0, 11.0, math.NaN()
	bound := VADReceipt{
		Version: 1, State: "measured", SpeechSamples: 16_000, CaptureSamples: 160_000,
		SampleRateHz: 16_000, InputURISHA256: testVADHash,
	}
	wrongBytes := bound
	wrongBytes.InputURISHA256 = strings.Repeat("b", 64)
	for _, tc := range []struct {
		name                  string
		prior, measured, want *float64
		receipt               *VADReceipt
		invalid               bool
	}{
		{"missing speech stays unknown", nil, nil, nil, nil, false},
		{"measured zero", nil, &zero, &zero, nil, false},
		{"positive survives lower measurement", &positive, &zero, &positive, nil, false},
		{"missing current retains prior", &positive, nil, &positive, nil, false},
		{"valid bound measurement", nil, &positive, &positive, &bound, false},
		{"different audio bytes", nil, &positive, nil, &wrongBytes, true},
		{"receipt disagrees with number", nil, &zero, nil, &bound, true},
		{"bound receipt with absent measurement", nil, nil, nil, &bound, true},
		{"negative", nil, &negative, nil, nil, true},
		{"too much speech", nil, &excessive, nil, nil, true},
		{"non-finite", nil, &nan, nil, nil, true},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			in := computeFixture(ComputeFail)
			in.PreviousSpeech = tc.prior
			in.Evidence = ComputeEvidence{Quarantine: true, SpeechSeconds: tc.measured, VAD: tc.receipt}
			got, err := DecideCompute(in, testVADHash)
			if (err != nil) != tc.invalid || got.SpeechSeconds != tc.want {
				t.Fatalf("decision = %+v with error %v, want census %v invalid %v", got, err, tc.want, tc.invalid)
			}
			if !tc.invalid && (got.Disposition != ComputeQuarantine || got.VAD != tc.receipt) {
				t.Fatalf("decision lost quarantine or VAD: %+v", got)
			}
		})
	}
}

func TestHeldResultRequiresSpeechAndLanguageProof(t *testing.T) {
	t.Parallel()
	zero, subframe, frame, speech := 0.0, 511.0/16_000, 512.0/16_000, 1.0
	for _, tc := range []struct {
		name    string
		outcome Outcome
		e       HeldResultEvidence
		allowed bool
	}{
		{"unknown cannot be silence", Silence, HeldResultEvidence{StrictVAD: true}, false},
		{"zero without strict VAD", Silence, HeldResultEvidence{MeasuredSpeech: &zero}, false},
		{"strict measured zero", Silence, HeldResultEvidence{StrictVAD: true, MeasuredSpeech: &zero}, true},
		{"guarded zero without independent receipts", Silence, HeldResultEvidence{StrictVAD: true, MeasuredSpeech: &zero, LanguageGuarded: true}, false},
		{"prior speech defeats later zero", Silence, HeldResultEvidence{StrictVAD: true, PriorSpeech: &speech, MeasuredSpeech: &zero}, false},
		{"independent subframe proof", Silence, HeldResultEvidence{StrictVAD: true, MeasuredSpeech: &subframe, LanguageGuarded: true, IndependentEmptyReceipts: true}, true},
		{"one full frame is speech", Silence, HeldResultEvidence{StrictVAD: true, MeasuredSpeech: &frame, IndependentEmptyReceipts: true}, false},
		{"earlier full frame wins over subframe", Silence, HeldResultEvidence{StrictVAD: true, PriorSpeech: &frame, MeasuredSpeech: &subframe, IndependentEmptyReceipts: true}, false},
		{"guarded empty needs enabled policy", NoRecoverableSpeech, HeldResultEvidence{LanguageGuarded: true, GuardedRecognizersExhausted: true}, false},
		{"guarded empty needs both recognizers", NoRecoverableSpeech, HeldResultEvidence{LanguageGuarded: true, GuardedEmptyCloseEnabled: true}, false},
		{"guarded empty close with proof", NoRecoverableSpeech, HeldResultEvidence{LanguageGuarded: true, GuardedEmptyCloseEnabled: true, GuardedRecognizersExhausted: true}, true},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			if got, _ := HeldResultAllowed(10, tc.outcome, tc.e); got != tc.allowed {
				t.Fatalf("allowed = %v, want %v", got, tc.allowed)
			}
		})
	}
}
