package main

import "testing"

func TestListenAddress(t *testing.T) {
	t.Setenv("PORT", "9090")
	for _, tc := range []struct{ host, replay, want string }{
		{"", "", "127.0.0.1:9090"},
		{"0.0.0.0", "", "0.0.0.0:9090"},
		{"0.0.0.0", "1", "127.0.0.1:0"},
	} {
		t.Setenv("JOBD_BIND_HOST", tc.host)
		t.Setenv("JOBD_REPLAY_LISTEN", tc.replay)
		cfg, err := loadConfig()
		if err != nil {
			t.Fatal(err)
		}
		if got := cfg.listenAddress(); got != tc.want {
			t.Errorf("host=%q replay=%q: got %q, want %q", tc.host, tc.replay, got, tc.want)
		}
	}
}
