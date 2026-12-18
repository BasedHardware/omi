package integrationstailstore

import "testing"

func TestValidDest(t *testing.T) {
	for dest, want := range map[string]bool{
		"omi://oauth/success":                true,
		"omi-computer://x/callback":          true,
		"omi-computer-dev://done":            true,
		"https://omi.me/x/done":              true,
		"https://app.omi.me/x/done":          true,
		"https://h.omi.me/x/done":            true,
		"http://127.0.0.1:3000/cb":           true,
		"http://localhost:3000/cb":           true,
		"https://evil.example/land":          false,
		"https://omi.me.evil.example/land":   false,
		"https://omi.me@evil.example/land":   false,
		"https://evil.example@omi.me/land":   false,
		"https://evil.example\\.omi.me/land": false,
		"https://notomi.me/land":             false,
		"https://omi.me:65536/land":          false,
		"http://omi.me/land":                 false,
		"http://localhost.evil.example/land": false,
		"https://localhost/land":             false,
		"omi://done\nX-Injected: 1":          false,
	} {
		if got := validDest(dest); got != want {
			t.Errorf("validDest(%q) = %t, want %t", dest, got, want)
		}
	}
}
