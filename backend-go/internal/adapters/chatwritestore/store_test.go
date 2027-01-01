package chatwritestore

import "testing"

func TestSessionID(t *testing.T) {
	for _, tc := range []struct {
		row  Fields
		want string
	}{
		{Fields{"chat_session_id": "current", "session_id": "legacy"}, "current"},
		{Fields{"session_id": "legacy"}, "legacy"},
		{Fields{}, ""},
	} {
		if got := sessionID(tc.row); got != tc.want {
			t.Errorf("sessionID(%v) = %q, want %q", tc.row, got, tc.want)
		}
	}
}
