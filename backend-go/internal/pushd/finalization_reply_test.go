package pushd

import "testing"

func TestLegacyFinalizationReplyMatchesPython(t *testing.T) {
	t.Parallel()
	generation := int64(1)
	for _, tc := range []struct {
		name string
		p    Process
		want string
	}{
		{
			name: "queued with Python ASCII escaping",
			p:    Process{ConversationID: "é🙂<\x7f\n", FinalizationJobID: "j", DispatchGeneration: &generation},
			want: `{"conversation_id": "\u00e9\ud83d\ude42<\u007f\n", "error": "job_queued", "terminal": false}`,
		},
		{
			name: "missing job ID",
			p:    Process{ConversationID: "a", DispatchGeneration: &generation},
			want: `{"conversation_id": "a", "error": "durable_job_required"}`,
		},
		{
			name: "missing generation",
			p:    Process{ConversationID: "a", FinalizationJobID: "j"},
			want: `{"conversation_id": "a", "error": "durable_job_required"}`,
		},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			if got := string(FinalizationReply(tc.p, "queued")); got != "\xc9\x00\x00\x00"+tc.want {
				t.Fatalf("reply = %q, want opcode 201 + %q", got, tc.want)
			}
		})
	}
}
