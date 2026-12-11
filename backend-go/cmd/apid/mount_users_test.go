package main

import "testing"

func TestUsersMountRequiresClock(t *testing.T) {
	t.Parallel()
	if _, err := mountUsers(&builder{lookup: func(string) (string, bool) { return "", false }}); err == nil {
		t.Fatal("users mount accepted a missing clock")
	}
}
