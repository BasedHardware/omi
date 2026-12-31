package appscatalog

import (
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// baseWire is AppBaseModel: an app in a v1 list.
type baseWire struct {
	ID                      string            `json:"id"`
	Name                    string            `json:"name"`
	UID                     *string           `json:"uid"`
	Private                 bool              `json:"private"`
	Approved                bool              `json:"approved"`
	Status                  string            `json:"status"`
	Category                string            `json:"category"`
	Author                  string            `json:"author"`
	Description             string            `json:"description"`
	Image                   string            `json:"image"`
	Capabilities            []string          `json:"capabilities"`
	Username                *string           `json:"username"`
	ConnectedAccounts       []string          `json:"connected_accounts"`
	ExternalIntegration     *integrationWire  `json:"external_integration"`
	RatingAvg               *pyFloat          `json:"rating_avg"`
	RatingCount             int64             `json:"rating_count"`
	Enabled                 bool              `json:"enabled"`
	TriggerWorkflowMemories bool              `json:"trigger_workflow_memories"`
	Installs                int64             `json:"installs"`
	Score                   *pyFloat          `json:"score"`
	ProactiveNotification   *notificationWire `json:"proactive_notification"`
	CreatedAt               *string           `json:"created_at"`
	IsPaid                  *bool             `json:"is_paid"`
	Price                   *pyFloat          `json:"price"`
	PaymentPlan             *string           `json:"payment_plan"`
	PaymentLink             *string           `json:"payment_link"`
	IsUserPaid              *bool             `json:"is_user_paid"`
	Thumbnails              []string          `json:"thumbnails"`
	ThumbnailURLs           []string          `json:"thumbnail_urls"`
	IsInfluencer            *bool             `json:"is_influencer"`
	IsPopular               *bool             `json:"is_popular"`
	Official                *bool             `json:"official"`
	ChatTools               []chatToolWire    `json:"chat_tools"`
	SourceCodeURL           *string           `json:"source_code_url"`
	Disabled                *bool             `json:"disabled"`
	DisabledReason          *string           `json:"disabled_reason"`
	DisabledAt              *string           `json:"disabled_at"`
	DisabledError           *string           `json:"disabled_error"`
}

// detailWire is App: an app in the detail view.
type detailWire struct {
	baseWire
	Email            *string        `json:"email"`
	MemoryPrompt     *string        `json:"memory_prompt"`
	ChatPrompt       *string        `json:"chat_prompt"`
	PersonaPrompt    *string        `json:"persona_prompt"`
	Twitter          map[string]any `json:"twitter"`
	Reviews          []reviewWire   `json:"reviews"`
	UserReview       *reviewWire    `json:"user_review"`
	MoneyMade        *pyFloat       `json:"money_made"`
	UsageCount       *int64         `json:"usage_count"`
	PaymentProductID *string        `json:"payment_product_id"`
	PaymentPriceID   *string        `json:"payment_price_id"`
	PaymentLinkID    *string        `json:"payment_link_id"`
}

// itemWire is AppCatalogItem: an app in a v2 list.
type itemWire struct {
	ID                  string           `json:"id"`
	Name                string           `json:"name"`
	Description         string           `json:"description"`
	Image               string           `json:"image"`
	Category            string           `json:"category"`
	Author              string           `json:"author"`
	Capabilities        []string         `json:"capabilities"`
	Approved            bool             `json:"approved"`
	Status              string           `json:"status"`
	Private             bool             `json:"private"`
	Installs            int64            `json:"installs"`
	RatingAvg           *pyFloat         `json:"rating_avg"`
	RatingCount         int64            `json:"rating_count"`
	ExternalIntegration *integrationWire `json:"external_integration"`
	IsPaid              *bool            `json:"is_paid"`
	Price               *pyFloat         `json:"price"`
	Enabled             bool             `json:"enabled"`
}

// integrationWire is ExternalIntegration.
type integrationWire struct {
	TriggersOn                *string        `json:"triggers_on"`
	WebhookURL                *string        `json:"webhook_url"`
	SetupCompletedURL         *string        `json:"setup_completed_url"`
	SetupInstructionsFilePath *string        `json:"setup_instructions_file_path"`
	IsInstructionsURL         bool           `json:"is_instructions_url"`
	AuthSteps                 []authStepWire `json:"auth_steps"`
	AppHomeURL                *string        `json:"app_home_url"`
	Actions                   []actionRef    `json:"actions"`
	ChatToolsManifestURL      *string        `json:"chat_tools_manifest_url"`
	ChatMessagesEnabled       bool           `json:"chat_messages_enabled"`
	ChatMessagesTarget        string         `json:"chat_messages_target"`
	ChatMessagesNotify        bool           `json:"chat_messages_notify"`
	MCPServerURL              *string        `json:"mcp_server_url"`
	MCPSignInRequired         bool           `json:"mcp_sign_in_required"`
}

type authStepWire struct {
	Name string `json:"name"`
	URL  string `json:"url"`
}

type actionRef struct {
	Action string `json:"action"`
}

type notificationWire struct {
	Scopes []string `json:"scopes"`
}

// chatToolWire is ChatTool.
type chatToolWire struct {
	Name          string         `json:"name"`
	Description   string         `json:"description"`
	Endpoint      string         `json:"endpoint"`
	Method        string         `json:"method"`
	Parameters    map[string]any `json:"parameters"`
	AuthRequired  bool           `json:"auth_required"`
	StatusMessage *string        `json:"status_message"`
	IsMCP         bool           `json:"is_mcp"`
	Transport     string         `json:"transport"`
}

// reviewWire is AppReview.
type reviewWire struct {
	UID         string  `json:"uid"`
	RatedAt     string  `json:"rated_at"`
	Score       pyFloat `json:"score"`
	Review      string  `json:"review"`
	Username    *string `json:"username"`
	Response    *string `json:"response"`
	RespondedAt *string `json:"responded_at"`
}

func stamp(s *rules.Stamp) *string {
	if s == nil {
		return nil
	}
	out := s.String()
	return &out
}

func integration(i *Integration) *integrationWire {
	if i == nil {
		return nil
	}
	wire := &integrationWire{
		TriggersOn: i.TriggersOn, WebhookURL: i.WebhookURL, SetupCompletedURL: i.SetupCompletedURL,
		SetupInstructionsFilePath: i.SetupInstructionsFilePath, IsInstructionsURL: i.IsInstructionsURL,
		AppHomeURL: i.AppHomeURL, ChatToolsManifestURL: i.ChatToolsManifestURL,
		ChatMessagesEnabled: i.ChatMessagesEnabled, ChatMessagesTarget: i.ChatMessagesTarget,
		ChatMessagesNotify: i.ChatMessagesNotify, MCPServerURL: i.MCPServerURL,
		MCPSignInRequired: i.MCPSignInRequired,
	}
	if !i.AuthStepsNull {
		wire.AuthSteps = make([]authStepWire, 0, len(i.AuthSteps))
		for _, step := range i.AuthSteps {
			wire.AuthSteps = append(wire.AuthSteps, authStepWire(step))
		}
	}
	if !i.ActionsNull {
		wire.Actions = make([]actionRef, 0, len(i.Actions))
		for _, action := range i.Actions {
			wire.Actions = append(wire.Actions, actionRef{Action: action})
		}
	}
	return wire
}

func chatTools(tools []ChatTool) []chatToolWire {
	if tools == nil {
		return nil
	}
	out := make([]chatToolWire, 0, len(tools))
	for _, tool := range tools {
		out = append(out, chatToolWire(tool))
	}
	return out
}

// Project only the response copy. The shared snapshot must retain the author's addresses.
func (v view) integration() *integrationWire {
	wire := integration(v.app.Integration)
	if wire != nil && !v.owner {
		wire.ChatToolsManifestURL, wire.MCPServerURL = nil, nil
		if text(wire.WebhookURL) != "" {
			wire.WebhookURL = new("")
		}
	}
	return wire
}

func base(v view) baseWire {
	app := v.app
	wire := baseWire{
		ID: app.ID, Name: app.Name, UID: app.Owner, Private: app.Private, Approved: app.Approved, Status: app.Status,
		Category: app.Category, Author: app.Author, Description: app.Description, Image: app.Image,
		Capabilities: app.Capabilities, Username: app.Username, ConnectedAccounts: app.ConnectedAccounts,
		ExternalIntegration: v.integration(), RatingAvg: float(v.ratingAvg()),
		RatingCount: v.ratingCount(), Enabled: v.isEnabled(), TriggerWorkflowMemories: app.TriggerWorkflowMemories,
		Installs: v.installs, Score: float(app.Score), CreatedAt: stamp(app.CreatedAt), IsPaid: app.IsPaid,
		Price: float(app.Price), PaymentPlan: app.PaymentPlan, PaymentLink: app.PaymentLink,
		IsUserPaid: app.IsUserPaid, Thumbnails: app.Thumbnails, ThumbnailURLs: app.ThumbnailURLs,
		IsInfluencer: app.IsInfluencer, IsPopular: app.IsPopular, Official: app.Official,
		ChatTools: chatTools(app.ChatTools), SourceCodeURL: app.SourceCodeURL, Disabled: app.Disabled,
		DisabledReason: app.DisabledReason, DisabledAt: app.DisabledAt, DisabledError: app.DisabledError,
	}
	if !v.owner {
		wire.DisabledError = nil
		for i := range wire.ChatTools {
			wire.ChatTools[i].Endpoint = ""
		}
	}
	if app.Notification != nil {
		wire.ProactiveNotification = &notificationWire{Scopes: app.Notification.Scopes}
	}
	return wire
}

func catalogItems(views []view) []itemWire {
	out := make([]itemWire, 0, len(views))
	for _, v := range views {
		app := v.app
		out = append(out, itemWire{
			ID: app.ID, Name: app.Name, Description: app.Description, Image: app.Image, Category: app.Category,
			Author: app.Author, Capabilities: app.Capabilities, Approved: app.Approved, Status: app.Status,
			Private: app.Private, Installs: v.installs, RatingAvg: float(v.ratingAvg()), RatingCount: v.ratingCount(),
			ExternalIntegration: v.integration(), IsPaid: app.IsPaid, Price: float(app.Price),
			Enabled: v.isEnabled(),
		})
	}
	return out
}

func review(r rules.Review) reviewWire {
	return reviewWire{
		UID: r.UID, RatedAt: r.RatedAt.String(), Score: pyFloat(r.Score), Review: r.Text, Username: r.Username,
		Response: r.Response, RespondedAt: stamp(r.RespondedAt),
	}
}

func reviews(list []rules.Review) []reviewWire {
	out := make([]reviewWire, 0, len(list))
	for _, r := range list {
		out = append(out, review(r))
	}
	return out
}

func encodeReviews(list []rules.Review) apix.Output { return apix.Output{Body: reviews(list)} }

func encodeDetail(d appDetail) apix.Output {
	app := d.view.app
	wire := detailWire{
		baseWire: base(d.view), ChatPrompt: app.Detail.ChatPrompt, PersonaPrompt: app.Detail.PersonaPrompt,
		Twitter: app.Detail.Twitter, Reviews: reviews(d.reviews),
	}
	if d.view.owner {
		wire.MemoryPrompt = app.Detail.MemoryPrompt
	} else {
		if strings.Contains(text(wire.ChatPrompt), generatedPromptMark) {
			wire.ChatPrompt = nil
		}
		if text(wire.PersonaPrompt) != "" && app.Detail.generated {
			wire.PersonaPrompt = new("You are " + app.Name + " AI, a persona created by " + app.Name + ". Be friendly and brief. You have no facts about " + app.Name + " yet: say so when asked, and never make any up.")
		}
	}
	wire.PaymentLink, wire.IsUserPaid, wire.ThumbnailURLs = d.link, &d.paid, d.thumbnails
	if d.userReview != nil {
		own := review(*d.userReview)
		wire.UserReview = &own
	}
	out := apix.Output{Body: wire}
	if d.accessReview != "" {
		out.Header = map[string]string{"X-App-Access-Review": d.accessReview}
	}
	return out
}
