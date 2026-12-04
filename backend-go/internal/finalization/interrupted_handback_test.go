package finalization

import "testing"

func TestNotesV2OperationID(t *testing.T) {
	const job = "12345678-1234-4234-9234-123456789abc"
	const expected = "c229c0fc-45af-4f25-8906-0feaedaa012a"
	if got := NotesV2OperationID(job, 4); got != expected {
		t.Fatalf("operation ID = %q, want %q", got, expected)
	}
	if NotesV2OperationID(job, 5) == expected {
		t.Fatal("input revision did not change operation ID")
	}
}
