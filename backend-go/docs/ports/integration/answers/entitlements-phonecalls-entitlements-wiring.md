# Phone calls use the entitlement plan adapter

Status: resolved.

apid and parityd construct `entitlementstore.Plans` for
`phonecalls.Entitlements`. apid reads the campaign and pro-alias settings.
Parity fixtures use both settings off. The monthly counter and operator
overrides stay in phone-calls. The apid mount requires an explicit webhook
URL and the Twilio and encryption settings before it can serve.
