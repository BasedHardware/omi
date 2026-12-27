package rules

import "testing"

func TestPlanBatchCustodyBoundary(t *testing.T) {
	t.Parallel()
	owned := BatchFacts{Owned: true}
	cases := []struct {
		name                     string
		facts                    BatchFacts
		hasTranscript, discarded bool
		want                     BatchAction
	}{
		{
			name:          "unowned audio never enters batch custody",
			facts:         BatchFacts{HasAudio: true, ArchiveClosed: true, HasPhotos: true},
			hasTranscript: true, discarded: true, want: BatchOrdinary,
		},
		{
			name:  "owned transcript that was discarded stays ordinary",
			facts: owned, hasTranscript: true, discarded: true, want: BatchOrdinary,
		},
		{
			name:      "owned photos that were discarded stay ordinary",
			facts:     BatchFacts{Owned: true, HasPhotos: true, HasAudio: true},
			discarded: true, want: BatchOrdinary,
		},
		{
			name:          "closed empty archive with a transcript stays ordinary",
			facts:         BatchFacts{Owned: true, ArchiveClosed: true},
			hasTranscript: true, want: BatchOrdinary,
		},
		{
			name:          "closed archive that still has audio reserves the transcript",
			facts:         BatchFacts{Owned: true, ArchiveClosed: true, HasAudio: true},
			hasTranscript: true, want: BatchReserve,
		},
		{
			name:  "photos without a transcript still reserve",
			facts: BatchFacts{Owned: true, HasPhotos: true},
			want:  BatchReserve,
		},
		{
			name:          "open archive with audio and a transcript reserves rather than completing",
			facts:         BatchFacts{Owned: true, HasAudio: true},
			hasTranscript: true, want: BatchReserve,
		},
		{
			name:      "discarded row with no transcript completes as discarded even if audio remains",
			facts:     BatchFacts{Owned: true, HasAudio: true, ArchiveClosed: true},
			discarded: true, want: BatchCompleteDiscarded,
		},
		{
			name:  "audio without a transcript reserves and completes",
			facts: BatchFacts{Owned: true, HasAudio: true},
			want:  BatchReserveAndComplete,
		},
		{
			name:  "closed empty archive with no transcript deletes",
			facts: BatchFacts{Owned: true, ArchiveClosed: true},
			want:  BatchDeleteEmpty,
		},
		{
			name:  "open archive with no transcript, photos, or audio waits",
			facts: owned, want: BatchWaitArchive,
		},
		{
			name:  "closed archive that still has audio and no transcript does not delete",
			facts: BatchFacts{Owned: true, ArchiveClosed: true, HasAudio: true},
			want:  BatchReserveAndComplete,
		},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			if got := PlanBatch(tc.facts, tc.hasTranscript, tc.discarded); got != tc.want {
				t.Fatalf("PlanBatch(%+v, transcript=%v, discarded=%v) = %v, want %v",
					tc.facts, tc.hasTranscript, tc.discarded, got, tc.want)
			}
		})
	}
}
