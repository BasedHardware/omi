package integrationstailstore

import (
	"strings"
	"testing"
)

func TestValidDest(t *testing.T) {
	for dest, want := range map[string]bool{
		"omi-omi-subagent-test://x/callback":                     false,
		"omi-omi-e2e-1://x/callback":                             false,
		"omi-omi-9://x/callback":                                 false,
		"omi-foo://x/callback":                                   false,
		"omi-omi-://x/callback":                                  false,
		"omi-omi--test://x/callback":                             false,
		"omi-omi-test-://x/callback":                             false,
		"omi-omi-test--one://x/callback":                         false,
		"omi-omi-Test://x/callback":                              false,
		"omi-omi_test://x/callback":                              false,
		"omi-omi-test.1://x/callback":                            false,
		"omi-omi-test+one://x/callback":                          false,
		"omi://other/callback":                                   false,
		"omi://x/other":                                          false,
		"omi://x/callback/":                                      false,
		"omi://x/callback?":                                      false,
		"omi://x/callback?next=https://evil.example":             false,
		"omi://x/callback#":                                      false,
		"omi://x/callback#fragment":                              false,
		"omi://user@x/callback":                                  false,
		"omi://x:80/callback":                                    false,
		"omi://X/callback":                                       false,
		"omi://x/%63allback":                                     false,
		"omi://x/call\nback":                                     false,
		"https://x/callback":                                     false,
		"http://localhost/x/callback":                            false,
		"omi-omi-" + strings.Repeat("a", 2048) + "://x/callback": false,
		"omi://x/callback":                                       true,
		"omi-computer-dev://x/callback":                          true,
		"omi://oauth/success":                                    false,
		"omi-computer://x/callback":                              true,
		"omi-computer-dev://done":                                false,
		"https://omi.me/x/done":                                  false,
		"https://app.omi.me/x/done":                              false,
		"https://h.omi.me/x/done":                                false,
		"http://127.0.0.1:3000/cb":                               false,
		"http://localhost:3000/cb":                               false,
		"https://evil.example/land":                              false,
		"https://omi.me.evil.example/land":                       false,
		"https://omi.me@evil.example/land":                       false,
		"https://evil.example@omi.me/land":                       false,
		"https://evil.example\\.omi.me/land":                     false,
		"https://notomi.me/land":                                 false,
		"https://omi.me:65536/land":                              false,
		"http://omi.me/land":                                     false,
		"http://localhost.evil.example/land":                     false,
		"https://localhost/land":                                 false,
		"omi://done\nX-Injected: 1":                              false,
	} {
		if got := validDest(dest); got != want {
			t.Errorf("validDest(%q) = %t, want %t", dest, got, want)
		}
	}
}
