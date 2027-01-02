package conversationviews

// WithBatchStage selects the primary job collection for owner reads.
func (s *Store) WithBatchStage(stage string) *Store {
	s.batchStage = stage
	return s
}

func seconds(v any) float64 {
	switch n := v.(type) {
	case float64:
		return n
	case int64:
		return float64(n)
	}
	return 0
}

// captureFailed reports a recording whose upload or finalization ended in failure.
func captureFailed(fields map[string]any) bool {
	return fields["record_upload_failed"] == true || fields["finalization_status"] == "dead_letter"
}
