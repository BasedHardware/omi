package telemetrystore

import "testing"

func TestDeviceIdentityNeedsAKnownPlatformAndAnEightDigitHexHash(t *testing.T) {
	t.Parallel()
	cases := []struct {
		device clientDevice
		id     string
	}{
		{clientDevice{Platform: " macOS ", Hash: "0A1B2C3D"}, "macos_0a1b2c3d"},
		{clientDevice{Platform: "linux", Hash: "00000000"}, "linux_00000000"},
		{clientDevice{Platform: "desktop", Hash: "0a1b2c3d"}, ""},
		{clientDevice{Platform: "macos", Hash: "0a1b2c3"}, ""},
		{clientDevice{Platform: "macos", Hash: "0a1b2c3z"}, ""},
		{clientDevice{}, ""},
	}
	for _, c := range cases {
		if got := c.device.id(); got != c.id {
			t.Errorf("%+v id = %q, want %q", c.device, got, c.id)
		}
	}
	if _, ok := (clientDevice{Platform: "plan9"}).platform(); ok {
		t.Error("an unknown platform records nothing")
	}
}
