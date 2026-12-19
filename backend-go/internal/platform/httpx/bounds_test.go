package httpx

import (
	"testing"
	"time"
)

func TestResponseHeaderTimeoutCapsAt30s(t *testing.T) {
	t.Parallel()
	if responseHeaderTimeout(70*time.Second) != 30*time.Second {
		t.Fatal("a 70s client must not wait 70s for headers")
	}
	if responseHeaderTimeout(5*time.Second) != 5*time.Second {
		t.Fatal("a short client timeout is the header bound")
	}
}
