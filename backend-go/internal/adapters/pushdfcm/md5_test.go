package pushdfcm

import (
	"crypto/md5"
	"math/rand/v2"
	"testing"
)

func TestMD5MatchesTheStandardLibrary(t *testing.T) {
	t.Parallel()
	rng := rand.New(rand.NewPCG(20261210, 1))
	for n := range 300 {
		data := make([]byte, n)
		for i := range data {
			data[i] = byte(rng.Uint32())
		}
		if md5sum(data) != md5.Sum(data) {
			t.Fatalf("md5sum(%x) differs", data)
		}
	}
	if got := tag("uid-1", "Webhook says", "hello there friend"); got != "2b07a7e7a2d411c4" {
		t.Fatalf("tag = %s, Python 2b07a7e7a2d411c4", got)
	}
}
