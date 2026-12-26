package main

import (
	"context"
	"errors"

	"google.golang.org/api/cloudtasks/v2"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdlearn"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

func (a *adapterConfig) checkSpeakerLearning(lookup lookupEnv, mode string) error {
	if err := a.checkServeOnly("PUSHD_SPEAKER_LEARNING", a.speakerLearning, adapterShadow, mode,
		"creates speaker learning tasks"); err != nil {
		return err
	}
	if a.speakerLearning != adapterLive {
		return nil
	}
	if readback, _ := lookup("PUSHD_SPEAKER_LEARNING_READBACK"); readback != "approved" {
		return errors.New("live speaker learning needs approved backend-sync learning readback")
	}
	handler, _ := lookup("SPEAKER_LEARNING_TASKS_HANDLER_URL")
	invoker, _ := lookup("SPEAKER_LEARNING_TASKS_INVOKER_SA")
	a.speakerTasks = pushdlearn.Config{
		Project: a.firestore.Project, Location: "us-central1", Handler: handler, Invoker: invoker,
	}
	if !a.speakerTasks.Valid() {
		return errors.New("live speaker learning needs a dedicated invoker and HTTPS speaker learning handler URL")
	}
	return nil
}

func openSpeakerLearning(ctx context.Context, cfg pushdlearn.Config, m *metrics) (*pushdlearn.Tasks, error) {
	client, err := cloudtasks.NewService(ctx)
	if err != nil {
		return nil, err
	}
	return pushdlearn.New(cfg, client, clock.System{}, func(kind, outcome string) {
		m.speakerLearningTasks.WithLabelValues(kind, outcome).Inc()
	}), nil
}

type shadowSpeakerLearning struct{ m *metrics }

func (s shadowSpeakerLearning) ProjectionApplied(context.Context, string, string) error {
	s.m.speakerLearningTasks.WithLabelValues("retry", "shadow").Inc()
	return nil
}
func (s shadowSpeakerLearning) Learn(context.Context, string, int, pushd.SpeakerItem) error {
	s.m.speakerLearningTasks.WithLabelValues("learn", "shadow").Inc()
	return nil
}
