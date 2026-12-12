package errclassmaint

const (
	// SweepMetric is the Python dead-man counter, labeled by SweepOutcome.
	SweepMetric = "omi_error_class_sweep_total"
	// FiredMetric is the counter incremented for each fresh firing.
	FiredMetric = "omi_error_class_alert_fired_total"
	// FiringMetric is a display gauge: raised this tick, cleared on the next healthy tick.
	FiringMetric = "omi_error_class_alert_firing"
	// LastFiredMetric holds the time of the last fresh firing.
	LastFiredMetric = "omi_error_class_last_fired_timestamp_seconds"
)

// FiringLabel is the metric series key for one sanitized class and service.
type FiringLabel struct {
	Fingerprint string `json:"fingerprint"`
	Service     string `json:"service"`
}

// MetricChanges describes what to publish once from a completed tick receipt. Each raised
// label increments FiredMetric and sets FiringMetric and LastFiredMetric. Clear only zeroes
// FiringMetric. The sweep counter advances even when the window failed closed.
type MetricChanges struct {
	Outcome SweepOutcome  `json:"outcome"`
	Raise   []FiringLabel `json:"raise"`
	Clear   []FiringLabel `json:"clear"`
}

// Metrics derives the former _firing_labels transition from the last successful receipt
// and the current one. A failed tick emits its dead-man label and leaves firing gauges alone.
func Metrics(previous, current Receipt) MetricChanges {
	changes := MetricChanges{Outcome: current.Outcome, Raise: []FiringLabel{}, Clear: []FiringLabel{}}
	if current.Outcome != SweepOK {
		return changes
	}
	active := make(map[FiringLabel]bool)
	for _, alert := range current.Fired {
		label := FiringLabel{Fingerprint: alert.Fingerprint, Service: alert.Service}
		active[label] = true
		changes.Raise = append(changes.Raise, label)
	}
	for _, alert := range previous.Fired {
		label := FiringLabel{Fingerprint: alert.Fingerprint, Service: alert.Service}
		if !active[label] {
			changes.Clear = append(changes.Clear, label)
		}
	}
	return changes
}
