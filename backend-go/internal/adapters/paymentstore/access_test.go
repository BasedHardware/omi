package paymentstore

import (
	"strconv"
	"testing"
)

func TestFlagBucketPythonDigest(t *testing.T) {
	t.Parallel()
	// hashlib.sha1(b"yearly-switch-price-test-arm.user-42").hexdigest()
	const digest = "929d26b81b07728901ec77748c73c0a401bac5a4"
	prefix, err := strconv.ParseUint(digest[:15], 16, 64)
	if err != nil {
		t.Fatal(err)
	}
	want := float64(prefix) / float64(0xfffffffffffffff)
	if got := flagBucket("yearly-switch-price-test-arm", "user-42"); got != want {
		t.Fatalf("bucket = %v, want %v for digest %s", got, want, digest)
	}
}
