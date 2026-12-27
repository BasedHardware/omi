package main

import (
	"net/http"
	"os"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/integrationsstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/taskintegrationsstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/taskintegrationsstore/oauth"
	"github.com/BasedHardware/omi/backend-go/internal/api/integrations"
	"github.com/BasedHardware/omi/backend-go/internal/api/taskintegrations"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

func taskClient() *http.Client {
	return &http.Client{Timeout: 10 * time.Second, CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }}
}

func (b *batch) taskProviders() taskintegrationsstore.Providers {
	return taskintegrationsstore.Providers{Store: taskintegrationsstore.New(b.docs, nil, nil, nil), Clock: clock.System{},
		Client:   taskClient(),
		ClientID: os.Getenv("ASANA_CLIENT_ID"), ClientSecret: os.Getenv("ASANA_CLIENT_SECRET"),
		GoogleID: os.Getenv("GOOGLE_TASKS_CLIENT_ID"), GoogleSecret: os.Getenv("GOOGLE_TASKS_CLIENT_SECRET")}
}

func (b *batch) taskAsana() (apix.Unit, error) {
	return taskintegrations.AsanaUnit(b.taskProviders()), nil
}

func (b *batch) taskClickUp() (apix.Unit, error) {
	return taskintegrations.ClickUpUnit(b.taskProviders()), nil
}

func (b *batch) taskProvider() (apix.Unit, error) {
	return taskintegrations.ProviderUnit(b.taskProviders()), nil
}

func (b *batch) taskCallback() (apix.Unit, error) {
	return integrations.TaskCallbackUnit(oauth.Callbacks{Docs: b.docs, Redis: b.redis, Clock: clock.System{}, Client: taskClient(), BaseURL: os.Getenv("BASE_API_URL"),
		ClientID: os.Getenv("ASANA_CLIENT_ID"), ClientSecret: os.Getenv("ASANA_CLIENT_SECRET"), GoogleID: os.Getenv("GOOGLE_TASKS_CLIENT_ID"), GoogleSecret: os.Getenv("GOOGLE_TASKS_CLIENT_SECRET"),
		TodoistID: os.Getenv("TODOIST_CLIENT_ID"), TodoistSecret: os.Getenv("TODOIST_CLIENT_SECRET"), ClickUpID: os.Getenv("CLICKUP_CLIENT_ID"), ClickUpSecret: os.Getenv("CLICKUP_CLIENT_SECRET")}), nil
}

func (b *batch) integrationCallback() (apix.Unit, error) {
	g := integrationsstore.Google{Docs: b.docs, Redis: b.redis, Clock: clock.System{}, Base: os.Getenv("BASE_API_URL"), Client: os.Getenv("GOOGLE_CLIENT_ID"), Secret: os.Getenv("GOOGLE_CLIENT_SECRET")}
	return integrations.CallbackUnit(g, g.Base != "" && g.Client != "" && g.Secret != ""), nil
}

func (b *batch) integrationURL() (apix.Unit, error) {
	return integrations.URLUnit(taskintegrationsstore.GoogleState{Redis: b.redis}, clock.System{}, os.Getenv("BASE_API_URL"), os.Getenv("GOOGLE_CLIENT_ID")), nil
}
