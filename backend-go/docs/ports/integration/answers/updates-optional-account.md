# Optional account on the latest firmware route

Status: open (gp-01-apix implementation).

For gp-01-apix and gp-13-updates. [Request](../../updates/requests/apix-output.md)

Give `GET /v2/firmware/latest` an explicit route-level optional Firebase
audience contract. A verified UID may select release eligibility. Missing,
invalid or unverifiable credentials select the anonymous audience, including
when verification is unavailable. Preserve mandatory auth and outage behavior
on existing routes.

Keep the optional UID scoped to audience selection. It grants no tenant
authority. The route reads release configuration and needs no tenant gate for
that lookup. Any future tenant access must use the normal tenant authorization
and fence. Preserve Python's conditional verification when the candidate
releases actually need a UID. The shell must distinguish this declaration from
an ambiguous mix of Firebase auth and `AuthNone`.

Verify that the full updates unit mounts through apitest. Cover anonymous,
verified, invalid and verification-outage calls, plus a mandatory-auth outage
control. Registration in parityd exposes the existing mount blocker until
gp-01-apix supplies the contract.
