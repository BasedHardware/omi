package disclosure

import (
	"github.com/BasedHardware/omi/backend-go/internal/playback"
)

// pairingAllows applies the pairing rule with the owner's document from the request's snapshot.
func (c *Cards) pairingAllows(row map[string]any) (bool, error) {
	return playback.PairingAllows(row, func() (map[string]any, error) {
		if c.user == nil {
			user := map[string]any{}
			if _, err := c.read.Get(nil, &user); err != nil {
				return nil, unread(err)
			}
			c.user = user
		}
		return c.user, nil
	})
}
