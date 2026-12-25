package updatesstore

import (
	"github.com/BasedHardware/omi/backend-go/internal/api/updates"
	"github.com/BasedHardware/omi/backend-go/internal/api/updates/rules"
)

// FeedKeyForTest is the Redis key a deployment uses for a feed's live list.
func FeedKeyForTest(feed updates.Feed) string { return cache{}.key(feedPath(feed)) }

// PointerKeyForTest is the Redis key a deployment uses for a channel's live pointer.
func PointerKeyForTest(platform rules.Platform, channel rules.Channel) string {
	return cache{}.key(pointerPath(platform, channel))
}
