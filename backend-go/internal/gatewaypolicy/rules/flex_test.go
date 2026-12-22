package rules

import (
	"testing"
	"time"
)

func TestAfterFlexFailure(t *testing.T) {
	rejected := FlexFailure{
		Class: Provider429OmiPaid, UpstreamStatus: 429, Scoped: true, FlexAttempts: 1, WindowLeft: 40 * time.Second,
	}
	with := func(change func(f *FlexFailure)) FlexFailure {
		f := rejected
		change(&f)
		return f
	}
	cases := []struct {
		name     string
		failure  FlexFailure
		want     FlexStep
		wantWait time.Duration
	}{
		{"a Flex 429 inside the window is retried on Flex after the backoff", rejected, FlexRetry, 2 * time.Second},
		{
			"the provider's Retry-After sets the wait when it fits the window",
			with(func(f *FlexFailure) { f.RetryAfter = 5 * time.Second }), FlexRetry, 5 * time.Second,
		},
		{
			"a Retry-After longer than the window allows goes to Standard",
			with(func(f *FlexFailure) { f.RetryAfter = 30 * time.Second }), FlexStandard, 0,
		},
		{
			"a second Flex 429 goes to Standard",
			with(func(f *FlexFailure) { f.FlexAttempts = 2 }), FlexStandard, 0,
		},
		{
			"too little window for another Flex attempt goes to Standard",
			with(func(f *FlexFailure) { f.WindowLeft = 13 * time.Second }), FlexStandard, 0,
		},
		{
			"a timeout ends the request: the Flex call may have been billed",
			with(func(f *FlexFailure) { f.Class, f.UpstreamStatus = TimeoutBeforeOutput, 0 }), FlexTerminal, 0,
		},
		{
			"a 429 that reported usage ends the request",
			with(func(f *FlexFailure) { f.UsageReported = true }), FlexTerminal, 0,
		},
		{
			"a rate-limit failure the provider did not answer with 429 ends a scoped request",
			with(func(f *FlexFailure) { f.UpstreamStatus = 503 }), FlexTerminal, 0,
		},
		{
			"a server error ends a scoped request",
			with(func(f *FlexFailure) { f.Class, f.UpstreamStatus = Provider5xxOmiPaid, 500 }), FlexTerminal, 0,
		},
		{
			"flex-first goes to Standard after a 429",
			with(func(f *FlexFailure) { f.Scoped = false }), FlexStandard, 0,
		},
		{
			"flex-first goes to Standard after a server error",
			with(func(f *FlexFailure) { f.Scoped, f.Class, f.UpstreamStatus = false, Provider5xxOmiPaid, 500 }), FlexStandard, 0,
		},
		{
			"flex-first ends the request on a timeout",
			with(func(f *FlexFailure) { f.Scoped, f.Class, f.UpstreamStatus = false, TimeoutBeforeOutput, 0 }), FlexTerminal, 0,
		},
		{
			"a single Flex dispatch returns its failure, whatever it was",
			with(func(f *FlexFailure) { f.SingleDispatch, f.Class = true, TimeoutBeforeOutput }), FlexReturn, 0,
		},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			step, wait := AfterFlexFailure(tc.failure)
			if step != tc.want || wait != tc.wantWait {
				t.Errorf("AfterFlexFailure = %d after %s, want %d after %s", step, wait, tc.want, tc.wantWait)
			}
		})
	}
}

func TestFlexWindowAllows(t *testing.T) {
	if !FlexWindowAllows(12 * time.Second) {
		t.Error("twelve seconds is enough to start a Flex attempt")
	}
	if FlexWindowAllows(12*time.Second - time.Millisecond) {
		t.Error("less than twelve seconds is not enough to start a Flex attempt")
	}
}
