package batch

import (
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

func TestJobContract(t *testing.T) {
	t.Parallel()
	for _, decl := range Declarations() {
		input := Job{
			Kind: Kind(decl.Name), OwnerID: "owner", Epoch: 1, UploadID: "upload", SegmentID: "segment",
			LogSequence: 12, RetentionAt: time.Unix(0, 0), CommitReceipt: &ResultReceipt{
				Operation: "operation", Object: ObjectRef{URI: "fixture", Generation: 1}, Outcome: rules.Success,
				LanguageReceipt: []byte(`{"version":1}`),
			},
		}
		j, err := NewJob(input)
		if err != nil {
			t.Fatal(err)
		}
		if j.Format != decl.Formats[0] || j.Step != decl.Steps[0] || (j.OrderKey != nil) != (input.Kind == KindProject) {
			t.Fatalf("job for %s violates its declaration or ordering", decl.Name)
		}
		decoded, err := DecodeJob(queue.Job{Kind: j.Kind, Tenant: j.Tenant, Subject: j.Subject, Format: j.Format, Meta: j.Meta})
		if err != nil || decoded.Kind != input.Kind || decoded.Epoch != input.Epoch {
			t.Fatalf("decode %s: got %+v, %v", decl.Name, decoded, err)
		}
		if input.Kind == KindCommit && (decoded.CommitReceipt == nil || decoded.CommitReceipt.Object != input.CommitReceipt.Object ||
			string(decoded.CommitReceipt.LanguageReceipt) != string(input.CommitReceipt.LanguageReceipt)) {
			t.Fatal("immutable compute receipt must survive the commit-job round trip")
		}
		input.Epoch++
		next, err := NewJob(input)
		if err != nil || next.Key == j.Key {
			t.Fatalf("new epoch must have a distinct job key for %s: %v", decl.Name, err)
		}
	}
}

func TestUnwiredHandlerParks(t *testing.T) {
	t.Parallel()
	var handler queue.Handler = UnwiredHandler{}
	if got := handler.Work(t.Context(), nil); got != queue.Fail(CauseUnwired) {
		t.Fatalf("placeholder must refuse jobs, got %v", got)
	}
	if got := handler.Exhausted(t.Context(), nil); got != queue.Park() {
		t.Fatalf("placeholder must preserve the parked job, got %v", got)
	}
}
