package main

import (
	"strings"
	"testing"
)

func TestLogOnlyCallsDoNotConsumeMutationSites(t *testing.T) {
	t.Parallel()
	const src = `package sample
import (
	"context"
	"errors"
	"fmt"
	stdlog "log"
	"log/slog"
)
type cache struct {
	logger *slog.Logger
	store store
}
type store interface {
	Write(context.Context, int) int
	Error(context.Context, string)
}
func (c *cache) dropped(ctx context.Context, err error) {
	c.logger.WarnContext(ctx, "cache miss", slog.String("cause", cause(err)))
}
func cause(err error) string {
	if errors.Is(err, context.Canceled) {
		return "canceled"
	}
	return "unavailable"
}
func (c *cache) write(ctx context.Context, n int) (int, string) {
	slog.Info("logging only", "bound", n > 2)
	stdlog.Printf("%s", fmt.Sprintf("log format %d", 3))
	c.logger.LogAttrs(ctx, slog.LevelInfo, "event", slog.Int("n", 4))
	c.dropped(ctx, nil)
	if n > 5 {
		c.logger.WarnContext(ctx, "too high")
	}
	c.store.Error(ctx, "store error")
	c.logger.InfoContext(ctx, "store result", c.store.Write(ctx, 6))
	stdlog.Panicf("stop at %d", 7)
	return 400, fmt.Sprintf("response %d", n)
}
`
	found := findTestSites(t, src)
	lines := strings.Split(src, "\n")
	for _, line := range []string{
		"c.logger.WarnContext", "slog.Info", "stdlog.Printf",
		"c.logger.LogAttrs", "c.dropped",
	} {
		for _, s := range found {
			if strings.HasPrefix(strings.TrimSpace(lines[s.Line-1]), line) {
				t.Errorf("generated %s for %s", s.Operator, s.Detail)
			}
		}
	}
	for _, want := range []struct{ operator, detail string }{
		{opNegate, "n > 5"},
		{opSwap, "n > 5"},
		{opDelete, "c.store.Error("},
		{opDuplicate, "c.logger.InfoContext("},
		{opConstant, "6"},
		{opConstant, "7"},
		{opConstant, "400"},
		{opConstant, `"response %d"`},
	} {
		requireSite(t, found, want.operator, want.detail)
	}
}

func TestOnlyEquivalentMathLiteralsAreSkipped(t *testing.T) {
	t.Parallel()
	const src = `package math
import m "math"
func bounds(x float64) bool {
	_, _, _ = m.Inf(1), m.Inf(-2), m.Inf(0)
	_, _, _ = m.IsInf(x, (9)), m.IsInf(x, -8), m.IsNaN(42) || m.IsInf(43, 1)
	_ = m.IsInf(x, 0)
	_ = m.Inf(-0)
	if m.IsNaN(x) || m.IsInf(x, -1) {
		return false
	}
	{
		m := struct{ Inf func(int) float64 }{}
		x = m.Inf(13)
	}
	return x > 17
}
func Inf(sign int) int { return sign }
func localInf() int { return Inf(23) }
`
	found := findTestSites(t, src)
	for _, s := range found {
		if s.Operator == opConstant && (s.Line == 4 || s.Line == 5 || s.Line == 8) {
			t.Errorf("generated an equivalent mutant for %s on line %d", s.Detail, s.Line)
		}
	}
	for _, want := range []struct{ operator, detail string }{
		{opConstant, "0"},
		{opConstant, "13"},
		{opConstant, "17"},
		{opConstant, "23"},
		{opNegate, "m.IsNaN(x) || m.IsInf(x, -1)"},
		{opSwap, "x > 17"},
	} {
		requireSite(t, found, want.operator, want.detail)
	}
	zeros := 0
	for _, s := range found {
		if s.Operator == opConstant && s.Detail == "0" {
			zeros++
		}
	}
	if zeros != 2 {
		t.Errorf("got %d non-equivalent zero mutations, want 2", zeros)
	}
}

func TestOnlyEquivalentParseFloatBitSizesAreSkipped(t *testing.T) {
	t.Parallel()
	src := "package sample\n" +
		"import s \"strconv\"\n" +
		"func parse(text string) {\n" +
		"	_, _ = s.ParseFloat(text, (64))\n" +
		"	_, _ = s.ParseFloat(text, 31)\n" +
		"	_, _ = s.ParseFloat(text, 32)\n" +
		"	s := struct{ ParseFloat func(string, int) }{}\n" +
		"	s.ParseFloat(text, 64)\n" +
		"}\n"
	found := findTestSites(t, src)
	var lines []int
	for _, s := range found {
		if s.Operator == opConstant {
			lines = append(lines, s.Line)
		}
	}
	if len(lines) != 3 || lines[0] != 5 || lines[1] != 6 || lines[2] != 8 {
		t.Fatalf("constant mutations at lines %v, want [5 6 8]", lines)
	}
}

func findTestSites(t *testing.T, src string) []site {
	t.Helper()
	found, err := findSites("sample.go", []byte(src))
	if err != nil {
		t.Fatal(err)
	}
	return found
}

func requireSite(t *testing.T, found []site, operator, prefix string) {
	t.Helper()
	for _, s := range found {
		if s.Operator == operator && strings.HasPrefix(s.Detail, prefix) {
			return
		}
	}
	t.Errorf("missing %s for %q", operator, prefix)
}
