package paymentstail

import (
	"context"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func html(page string) (output, error) {
	return output{Raw: []byte(page), Header: map[string]string{"Content-Type": "text/html; charset=utf-8"}}, nil
}

func (Ports) returned(_ context.Context, _ apix.Call, _ apix.Input) (output, error) {
	return html(`
    <!DOCTYPE html>
    <html>
    <head>
        <title>Return to App</title>
        <meta name="viewport" content="width=device-width, initial-scale=1.0">
        <style>
            body {` + "                " + `
                display: flex;
                flex-direction: column;
                justify-content: center;
                align-items: center;
                min-height: 100vh;
                margin: 0;
                padding: 20px;
                font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Oxygen, Ubuntu, Cantarell, sans-serif;
                box-sizing: border-box;
            }
            .heading {
                font-size: clamp(20px, 5vw, 24px);
                font-weight: bold;
                margin-bottom: 20px;
                color: #333;
                text-align: center;
            }
            .message {
                font-size: clamp(14px, 4vw, 16px);
                color: #666;
                text-align: center;
                margin-bottom: 30px;
                max-width: 600px;
                line-height: 1.5;
            }
            .close-instruction {
                font-size: clamp(14px, 4vw, 16px);
                color: #4CAF50;
                text-align: center;
                margin-top: 20px;
            }
        </style>
    </head>
    <body>
        <h1 class="heading">Stripe Account Setup</h1>
        <p class="message">Your setup session has ended. You can now close this window and return to the app to verify your account status.</p>
        <p class="close-instruction">You can now close this window and return to the app</p>
    </body>
    </html>
    `)
}

func (Ports) success(_ context.Context, _ apix.Call, in apix.Input) (output, error) {
	if _, issues := apix.QueryString(in, "session_id"); issues != nil {
		return output{}, apix.Invalid(issues...)
	}
	return html(`
        <html>
            <head><title>Success</title></head>
            <body style="font-family: sans-serif; display: flex; align-items: center; justify-content: center; height: 100vh; margin: 0; flex-direction: column;">
                <h1>Payment Successful!</h1>
                <p>Your subscription is now active. You can close this window and return to the app.</p>
            </body>
        </html>
    `)
}

func (Ports) cancelled(_ context.Context, _ apix.Call, _ apix.Input) (output, error) {
	return html(`
        <html>
            <head><title>Cancelled</title></head>
            <body style="font-family: sans-serif; display: flex; align-items: center; justify-content: center; height: 100vh; margin: 0; flex-direction: column;">
                <h1>Payment Cancelled</h1>
                <p>Your payment process was cancelled. You can return to the app.</p>
            </body>
        </html>
    `)
}

func (Ports) portalReturn(_ context.Context, _ apix.Call, _ apix.Input) (output, error) {
	return html(`
        <html>
            <head><title>Portal Complete</title></head>
            <body style="font-family: sans-serif; display: flex; align-items: center; justify-content: center; height: 100vh; margin: 0; flex-direction: column;">
                <h1>Settings Updated</h1>
                <p>Your payment settings have been updated. You can close this window and return to the app.</p>
            </body>
        </html>
    `)
}

// ReturnPages serves only static Stripe callbacks. No account or provider is consulted.
func ReturnPages() apix.Unit {
	public := apix.Policy{
		Auth:         []apix.AuthClass{apix.AuthNone},
		Effect:       apix.EffectPureRead,
		Deletion:     apix.GateNone,
		Surface:      apix.SurfaceSharedPublic,
		DataDomain:   apix.DomainBilling,
		MaxBodyBytes: apix.BodyNone,
		Timeout:      apix.TimeoutDefault,
		RateLimit:    apix.NoRateLimit(),
	}
	p := Ports{}
	return apix.Unit{Name: "payment-pages", Reasons: Reasons(), Routes: []apix.Route{
		{Method: "GET", Pattern: "/v1/stripe/return/{account_id}", Policy: public, Handle: p.returned},
		{Method: "GET", Pattern: "/v1/payments/success", Policy: public, Handle: p.success},
		{Method: "GET", Pattern: "/v1/payments/cancel", Policy: public, Handle: p.cancelled},
		{Method: "GET", Pattern: "/v1/payments/portal-return", Policy: public, Handle: p.portalReturn},
	}}
}
