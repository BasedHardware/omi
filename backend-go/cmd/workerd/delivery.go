package main

import (
	"context"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/integrationfanout"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

type integrationDelivery struct {
	service    integrationfanout.Service
	suppressed prometheus.Counter
}

func newIntegrationDelivery(registry *prometheus.Registry, service integrationfanout.Service) integrationDelivery {
	suppressed := prometheus.NewCounter(prometheus.CounterOpts{
		Name: "omi_go_conversation_webhook_suppressed_total",
		Help: "Unsettled webhook destinations suppressed because the conversation was deleted or missing.",
	})
	registry.MustRegister(suppressed)
	return integrationDelivery{service: service, suppressed: suppressed}
}

func (d integrationDelivery) Deliver(ctx context.Context, guard queue.Guarded, event finalization.IntegrationEvent, targets []finalization.Target, budget finalization.DeliveryBudget) (bool, error) {
	wire := integrationfanout.Event(event)
	output := make([]integrationfanout.Target, 0, len(targets))
	for _, target := range targets {
		output = append(output, integrationfanout.Target(target))
	}
	report, err := d.service.DeliverGuarded(ctx, guard, wire, output,
		integrationfanout.Budget{Number: budget.Attempt, ClaimToken: budget.Epoch, Final: budget.Final})
	if report.Suppressed > 0 {
		d.suppressed.Add(float64(report.Suppressed))
	}
	// Retry outcomes also carry health updates. A failed handoff leaves the
	// terminal attempt pending for the next guarded claim.
	for _, attempts := range [][]integrationfanout.Attempt{report.Recovered, report.Attempts} {
		for _, attempt := range attempts {
			if bookErr := d.service.Receipts.Bookkeep(ctx, guard, attempt); bookErr != nil {
				return report.Dropped, bookErr
			}
		}
	}
	return report.Dropped, err
}
