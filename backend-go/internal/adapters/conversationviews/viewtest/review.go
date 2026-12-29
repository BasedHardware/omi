// Package viewtest supplies the real owner projection to adapter tests.
package viewtest

import (
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

// Review uses the caller's fenced snapshot for all reads.
func Review(secret string) *conversationviews.Store {
	return conversationviews.New(nil, crypt.New(secret))
}
