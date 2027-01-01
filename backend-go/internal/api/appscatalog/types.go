// Package appscatalog is the read side of the apps marketplace: the catalog lists, the
// grouped catalog, search, app detail, reviews, the tester check and the static option
// lists of backend/routers/apps.py. It decides and encodes; every read is a port.
package appscatalog

import (
	"slices"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog/rules"
)

// App is one marketplace app as the wire models accept it (backend/models/app.py App). A
// pointer or a nil slice is a field the model allows to be null.
type App struct {
	ID, Name                             string
	Owner                                *string
	Private, Approved                    bool
	Status                               string
	Category, Author, Description, Image string
	// Capabilities is a set, kept sorted.
	Capabilities            []string
	Username                *string
	ConnectedAccounts       []string
	Integration             *Integration
	RatingAvg               *float64
	RatingCount             int64
	Enabled                 bool
	TriggerWorkflowMemories bool
	Installs                int64
	Score                   *float64
	Notification            *Notification
	CreatedAt               *rules.Stamp
	IsPaid                  *bool
	Price                   *float64
	PaymentPlan             *string
	PaymentLink             *string
	IsUserPaid              *bool
	Thumbnails              []string
	ThumbnailURLs           []string
	IsInfluencer            *bool
	IsPopular               *bool
	Official                *bool
	ChatTools               []ChatTool
	SourceCodeURL           *string
	Disabled                *bool
	DisabledReason          *string
	DisabledAt              *string
	DisabledError           *string
	// Detail carries the fields only the detail view serves.
	Detail Detail
}

// Detail is the part of an app that list views and the shared cache leave out.
type Detail struct {
	generated                                       bool
	Email, MemoryPrompt, ChatPrompt, PersonaPrompt  *string
	Twitter                                         map[string]any
	PaymentProductID, PaymentPriceID, PaymentLinkID *string
}

// Integration is an app's external integration (ExternalIntegration). It has no credential
// field: credentials stay on the stored document.
type Integration struct {
	TriggersOn, WebhookURL, SetupCompletedURL, SetupInstructionsFilePath *string
	IsInstructionsURL                                                    bool
	AuthSteps                                                            []AuthStep
	AppHomeURL                                                           *string
	Actions                                                              []string
	ChatToolsManifestURL                                                 *string
	ChatMessagesEnabled                                                  bool
	ChatMessagesTarget                                                   string
	ChatMessagesNotify                                                   bool
	MCPServerURL                                                         *string
	MCPSignInRequired                                                    bool
	// AuthStepsNull and ActionsNull record a stored null, which the model keeps.
	AuthStepsNull, ActionsNull bool
}

// AuthStep is one setup step of an integration.
type AuthStep struct{ Name, URL string }

// Notification is an app's proactive-notification grant; Scopes is a set, kept sorted.
type Notification struct{ Scopes []string }

// ChatTool is a tool an app offers to chat.
type ChatTool struct {
	Name, Description, Endpoint, Method string
	// Parameters is the tool's JSON schema; nil when absent or not valid JSON.
	Parameters    map[string]any
	AuthRequired  bool
	StatusMessage *string
	IsMCP         bool
	Transport     string
}

// IsPersona reports whether the app has the persona capability.
func (a App) IsPersona() bool { return a.has(rules.CapPersona) }

func (a App) has(capability string) bool { return slices.Contains(a.Capabilities, capability) }

// HasMCP reports whether the app's integration names an MCP server.
func (a App) HasMCP() bool {
	return a.Integration != nil && a.Integration.MCPServerURL != nil && *a.Integration.MCPServerURL != ""
}

func (a App) owner() string {
	if a.Owner == nil {
		return ""
	}
	return *a.Owner
}

func truthy(b *bool) bool { return b != nil && *b }

// Rating is an app's review aggregate.
type Rating struct {
	Average *float64
	Count   int
}

// Snapshot is the shared catalog as one process last loaded it. Apps, Installs and Ratings
// are read-only: every request shares them.
type Snapshot struct {
	Apps []App
	// Installs is each app's install counter, floored at zero.
	Installs map[string]int64
	// Ratings is each app's review aggregate; nil when the caller did not ask for reviews.
	Ratings map[string]Rating
	// Age is how long ago the snapshot was loaded.
	Age time.Duration
}

// TesterGrant is the viewer's tester document.
type TesterGrant struct {
	// Is is true when the document exists.
	Is bool
	// Apps are the ids it names.
	Apps []string
}

// Usage is a public app's usage counters.
type Usage struct {
	MoneyMade float64
	Count     int64
}

// Config is the unit's configuration, read once by the mount file.
type Config struct {
	// Reviewers are the marketplace reviewer uids (MARKETPLACE_APP_REVIEWERS): they hold
	// every paid app and are offered no payment plan.
	Reviewers []string
	// ThumbnailBucket is the bucket app thumbnails are served from (BUCKET_APP_THUMBNAILS).
	ThumbnailBucket string
	// PlayMinBuild, PlayMode and PlayAccountKeySet are the Google Play Billing facts.
	PlayMinBuild      int
	PlayMode          bool
	PlayAccountKeySet bool
}

func (c Config) reviewer(uid string) bool { return slices.Contains(c.Reviewers, uid) }
