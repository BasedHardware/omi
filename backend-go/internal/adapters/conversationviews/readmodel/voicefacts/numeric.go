package voicefacts

// The arithmetic of pools.unit, pools.vector and owner_safe, in numpy's order.

import "math"

// vector is pools.vector up to its owner check: unit(np.average(units, axis=0,
// weights=2 ** (-(now - at) / HALF_LIFE))). numpy sums the weights and the weighted rows in
// entry order (measured: bit-equal to the sequential sums below). float64(x*y) stops the
// compiler fusing a multiply into the following add, which numpy never does.
func vector(entries []entry, now float64) []float64 {
	weights := make([]float64, len(entries))
	var total float64
	for i, e := range entries {
		weights[i] = exp2(-(now - e.at) / halfLife)
		total += weights[i]
	}
	avg := make([]float64, dim)
	for d := range avg {
		s := float64(entries[0].unit[d] * weights[0])
		for i := 1; i < len(entries); i++ {
			s += float64(entries[i].unit[d] * weights[i])
		}
		avg[d] = s / total
	}
	return unitFloats(avg)
}

// ownerSafe is owner_safe(v, owner): 1 - unit(v) @ unit(owner) > OWNER_DISTANCE. reference is
// unit(owner), taken once.
func ownerSafe(v, reference []float64) bool {
	if v == nil || reference == nil {
		return false
	}
	incoming := unitFloats(v)
	return incoming != nil && 1-dot(incoming, reference) > ownerDistance
}

// unit is pools.unit: np.asarray(value, dtype=np.float64), then shape (256,), all finite, norm
// at least 1e-8, divided by the norm. nil is Python's None.
func unit(value any) []float64 {
	items, ok := value.([]any)
	if !ok || len(items) != dim {
		return nil
	}
	v := make([]float64, dim)
	for i, item := range items {
		f, ok := element(item)
		if !ok {
			return nil
		}
		v[i] = f
	}
	return unitFloats(v)
}

func unitFloats(v []float64) []float64 {
	for _, x := range v {
		if math.IsInf(x, 0) || math.IsNaN(x) {
			return nil
		}
	}
	n := math.Sqrt(dot(v, v))
	if n < 1e-8 {
		return nil
	}
	out := make([]float64, len(v))
	for i, x := range v {
		out[i] = x / n
	}
	return out
}

// dot sums products in order. numpy's dot goes through BLAS, whose order differs by build;
// the integrator measured that difference at no more than 2.5e-16 on the owner cosine.
func dot(a, b []float64) float64 {
	var s float64
	for i := range a {
		s += float64(a[i] * b[i])
	}
	return s
}

// exp2 is 2 ** x correctly rounded, for the decay weights (x in [-3, 0]). Python's 2 ** x is
// the platform libm's pow, which is not correctly rounded everywhere: macOS and glibc 2.41
// disagree with each other on 309 of 200,000 weights, and Go's math.Pow and math.Exp2 miss on
// 58,526 and 20,236 (measured 2026-12-15). Correct rounding is the closest any one function
// gets to every platform. It sums the Taylor series of e^(f ln 2) in double-double.
func exp2(x float64) float64 {
	k := math.Round(x)
	t := ddMul(dd{x - k, 0}, dd{ln2Hi, ln2Lo})
	sum, term := dd{1, 0}, dd{1, 0}
	for n := 1.0; n <= 24; n++ {
		term = ddDiv(ddMul(term, t), n)
		sum = ddAdd(sum, term)
	}
	return math.Ldexp(sum.hi, int(k))
}

// dd is an unevaluated sum hi + lo with |lo| <= ulp(hi)/2.
type dd struct{ hi, lo float64 }

// ln2 as a double-double.
const (
	ln2Hi = 0x1.62e42fefa39efp-1
	ln2Lo = 0x1.abc9e3b39803fp-56
)

func twoSum(a, b float64) (float64, float64) {
	s := a + b
	bb := s - a
	return s, (a - (s - bb)) + (b - bb)
}

func fastTwoSum(a, b float64) dd {
	s := a + b
	return dd{s, b - (s - a)}
}

// twoProd is the exact product: math.FMA is an explicit, correctly rounded fused operation.
func twoProd(a, b float64) (float64, float64) {
	p := float64(a * b)
	return p, math.FMA(a, b, -p)
}

func ddAdd(a, b dd) dd {
	s, e := twoSum(a.hi, b.hi)
	return fastTwoSum(s, e+(a.lo+b.lo))
}

func ddMul(a, b dd) dd {
	p, e := twoProd(a.hi, b.hi)
	return fastTwoSum(p, e+(float64(a.hi*b.lo)+float64(a.lo*b.hi)))
}

func ddDiv(a dd, b float64) dd {
	q := a.hi / b
	p, e := twoProd(q, b)
	s, f := twoSum(a.hi, -p)
	return fastTwoSum(q, (s+((f-e)+a.lo))/b)
}
