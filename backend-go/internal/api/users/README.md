# Users settings HTTP unit

The shared shell admits each authenticated request. The profile projects documented fields and the legacy onboarding map.

- Route policy matches Python where a manifest row exists (`TestRoutePolicies`).

## D4 route boundary

All paths below start with `/v1/users/`. This package mounts nothing by itself.
Allowlist individual methods and paths only.

| Method | Read-only candidates |
| --- | --- |
| GET | `assistant-settings`, `available-languages`, `language`, `transcription-preferences`, `store-recording-permission`, `private-cloud-sync`, `training-data-opt-in` |
| GET | `profile` is read-only. Review the field projection before cutover. Python permits extra document fields. Go limits output to documented fields and legacy onboarding. |

| Method | Writes to keep unmounted |
| --- | --- |
| PATCH | `assistant-settings`, `geolocation`, `language`, `transcription-preferences`, `onboarding` |
| POST | `pendant-stop-feedback`, `store-recording-permission` |
| DELETE | `preferences/app` |
