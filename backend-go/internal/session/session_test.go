package session

import (
	"crypto/sha256"
	"testing"
)

func TestKeyScopesContentToOwnerAndCapture(t *testing.T) {
	h := sha256.Sum256([]byte("audio"))
	first := Key("owner", 1, h)
	if first != Key("owner", 1, h) || first == Key("other", 1, h) || first == Key("owner", 2, h) {
		t.Fatal("key did not bind owner, capture and content")
	}
}
