package pyvalue

import (
	"math"
	"testing"
)

func TestInt64(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		value any
		want  int64
		ok    bool
	}{
		{nil, 0, false}, {true, 1, true}, {false, 0, true}, {1, 0, false}, {int64(-1), -1, true},
		{0.0, 0, true}, {2.0, 2, true}, {0.5, 0, false}, {math.NaN(), 0, false}, {math.Inf(1), 0, false},
		{float64(math.MinInt64), math.MinInt64, true}, {float64(math.MaxInt64), 0, false},
		{" +2 ", 2, true}, {"0", 0, true}, {"1.0", 0, false}, {"1_0", 0, false}, {"", 0, false},
		{"9223372036854775807", math.MaxInt64, true}, {"9223372036854775808", 0, false},
		{[]byte("1"), 0, false}, {[]any{}, 0, false}, {map[string]any{}, 0, false},
	} {
		got, ok := Int64(tc.value)
		if ok != tc.ok || ok && got != tc.want {
			t.Errorf("Int64(%T(%v)) = %d, %t, want %d, %t", tc.value, tc.value, got, ok, tc.want, tc.ok)
		}
	}
}
