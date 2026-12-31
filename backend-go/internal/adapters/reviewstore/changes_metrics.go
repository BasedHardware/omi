package reviewstore

import (
	"slices"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/api/review"
)

const (
	hiddenRemoved      = "removed_recording"
	hiddenLater        = "later_deletion"
	hiddenUnverifiable = "unverifiable_card"
)

// CountHidden registers the count of changes that the recording check hides, each cause at zero.
// Every page load counts its rows again, so this is never a number of people or of changes.
func (s *ChangesStore) CountHidden(reg prometheus.Registerer) error {
	hidden := prometheus.NewCounterVec(prometheus.CounterOpts{
		Name: "omi_apid_review_changes_hidden_total",
		Help: "Review changes hidden by the recording check, counted again on every page load, by cause.",
	}, []string{"cause"})
	if err := reg.Register(hidden); err != nil {
		return err
	}
	for _, cause := range []string{hiddenRemoved, hiddenLater, hiddenUnverifiable} {
		hidden.WithLabelValues(cause)
	}
	s.hidden = hidden
	return nil
}

func (s *ChangesStore) countHidden(causes []string) {
	if s.hidden == nil {
		return
	}
	for _, cause := range causes {
		s.hidden.WithLabelValues(cause).Inc()
	}
}

// hiddenCause names the first cause that holds. A card that vouches for itself leaves only a deletion
// after the change.
func hiddenCause(ids []string, cards map[string]review.Capture) string {
	switch {
	case slices.ContainsFunc(ids, func(id string) bool { return cards[id].Removed }):
		return hiddenRemoved
	case slices.ContainsFunc(ids, func(id string) bool { return cards[id].Cut }):
		return hiddenUnverifiable
	default:
		return hiddenLater
	}
}
