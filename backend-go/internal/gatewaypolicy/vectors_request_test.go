package gatewaypolicy

import (
	"testing"
	"time"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/gatewaypolicy/rules"
)

func TestValidateChatVectors(t *testing.T) {
	runVectors(t, "validate_chat", 80, func(w world, in fields) fields {
		request, rejection := rules.ValidateChat(in.obj("body"), w.lane(in.str("lane")))
		if rejection != nil {
			return rejected(rejection)
		}
		var format any
		if request.ResponseFormat != nil {
			format = request.ResponseFormat
		}
		return fields{
			"model": request.Model, "messages": request.Messages, "response_format": format,
			"forwarded": request.Forwarded,
		}
	})
}

func TestValidateEmbeddingVectors(t *testing.T) {
	runVectors(t, "validate_embedding", 18, func(_ world, in fields) fields {
		request, rejection := rules.ValidateEmbedding(in.obj("body"))
		if rejection != nil {
			return rejected(rejection)
		}
		first := ""
		if len(request.Inputs) > 0 {
			first = request.Inputs[0]
		}
		return fields{
			"model": request.Model, "input_count": len(request.Inputs), "first_input": first,
			"task_type": request.TaskType, "title": request.Title,
		}
	})
}

func TestValidateSystemOneVectors(t *testing.T) {
	runVectors(t, "validate_systemone", 38, func(_ world, in fields) fields {
		var order []string
		for _, name := range in.list("question_order") {
			order = append(order, cast[string](name))
		}
		request, rejection := rules.ValidateSystemOne(in.obj("body"), order)
		if rejection != nil {
			return rejected(rejection)
		}
		return fields{
			"model": request.Model, "state_chars": utf8.RuneCountInString(request.State),
			"questions": append([]string{}, request.Questions...),
		}
	})
}

func outputBudget(in fields) fields {
	if in.str("kind") == "bucket" {
		budget := rules.OutputBudget{Source: rules.BudgetNone}
		known := in.isNumber("value")
		if known {
			budget = rules.OutputBudget{Source: rules.BudgetFromCaller, MaxCompletionTokens: in.num("value")}
		}
		return fields{
			"output_budget":   rules.OutputBudgetBucket(budget),
			"completion_size": rules.CompletionSizeBucket(in.num("value"), known),
		}
	}
	request, budget := rules.ApplyOutputBudget(in.obj("request"), int(in.num("route_max_completion_tokens")))
	var limit any
	if budget.Source != rules.BudgetNone {
		limit = budget.MaxCompletionTokens
	}
	return fields{"source": string(budget.Source), "max_completion_tokens": limit, "request": request}
}

func TestOutputBudgetVectors(t *testing.T) {
	runVectors(t, "output_budget", 60, func(_ world, in fields) fields { return outputBudget(in) })
}

func milliseconds(value int64) time.Duration {
	return time.Duration(value) * time.Millisecond
}

func TestBackoffVectors(t *testing.T) {
	runVectors(t, "backoff", 600, func(_ world, in fields) fields {
		delay := rules.Backoff429(
			int(in.num("attempt")), milliseconds(in.num("retry_after_ms")), in.isNumber("retry_after_ms"),
			milliseconds(in.num("remaining_ms")), milliseconds(in.num("jitter_ms")),
		)
		return fields{"delay_ms": delay.Milliseconds()}
	})
}

func flex(t *testing.T, w world, in fields) fields {
	t.Helper()
	switches := switchesFor(t, w, in.obj("env"))
	lane := w.lane(in.str("lane"))
	if in.str("kind") == "timeout" {
		return fields{"timeout_ms": rules.FlexFirstTimeoutMs(switches, lane, int(in.num("remaining_ms")))}
	}
	mode, known := rules.ParseCredentialMode(in.str("mode"))
	if !known {
		t.Fatalf("unknown credential mode %q", in.str("mode"))
	}
	route := w.routes[lane.ActiveRoute]
	facts := rules.FlexFacts{
		Lane: lane, Provider: route.Primary, Primary: route.Primary, Mode: mode,
		Capped: in.flag("attempt_cap"), Forwarded: in.obj("forwarded"),
	}
	return fields{
		"flex_first":      rules.FlexFirstApplies(switches, facts),
		"background_flex": rules.BackgroundFlexApplies(switches, w.config.PT, facts),
	}
}

func TestFlexVectors(t *testing.T) {
	runVectors(t, "flex", 690, func(w world, in fields) fields { return flex(t, w, in) })
}
