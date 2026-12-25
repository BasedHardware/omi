# Firmware and desktop update reads

This gp-13 slice declares only GET routes. The application owns mounting and
authentication. Python retains all nine mutations, including cache invalidation.

## Python routes

| Route | Python | What it decides |
| --- | --- | --- |
| `GET /v2/firmware/latest` | `firmware.py:497-549` | newest eligible release strictly newer than the device's version |
| `GET /v2/firmware/stable` | `firmware.py:552-573` | newest eligible release for the device, any version (rollback path) |
| `GET /v2/firmware/version` | `firmware.py:576-600` | one named published version, ignoring `rollout_percent`, honouring `blocked` |

| Route | Python | Auth in Python |
| --- | --- | --- |
| `GET /v2/desktop/appcast.xml` | `updates.py:825-912` | public |
| `GET /v2/desktop/download/latest` | `updates.py:915-968` | public |
| `GET /v2/desktop/download/beta` | `updates.py:971-982` | public |
| `GET /v2/desktop/update-feed/windows` | `updates.py:985-1029` | public |
| `GET /v2/desktop/download/windows` | `updates.py:1032-1083` | public |
| `GET /v2/desktop/previews/{slug}` | `updates.py:1093-1102` | public |
| `GET /v2/desktop/previews/{slug}/{source_sha}` | `updates.py:1105-1114` | public |
| `GET /v2/desktop/update-policy` | `updates.py:1174-1202` | public |
| `GET /v2/desktop/releases/{release_id}` | `updates.py:1341-1349` | admin key |

## Implicit state

Firmware latest resolves the optional Firebase audience lazily. The caller's
channel, device identifier and verified account may affect rollout. No caller
identity enters a shared cache. The policy clock and maintenance notice affect
the macOS banner. Legacy mode bypasses channel pointers.

Firestore access uses ReadGlobal for manifests, channel pointers, previews
and policy. GitHub access lists releases with GET, up to 20 pages per refresh.
Only Redis cache fills and refreshes write data. Both runtimes share live
and last-known-good keys. Go also records the release list refresh time.
The process remembers the highest generation read from Firestore per channel.

## Sparkle key-rotation bridge

`OMI_DESKTOP_SPARKLE_BRIDGE_BUILD` and `OMI_DESKTOP_SPARKLE_BRIDGE_TAG` name one macOS release,
the last signed with the previous EdDSA key and the first to embed the current one. While both
are set and the channel's latest build is past the bridge, the appcast offers it to a Sparkle
client whose User-Agent version is older. A channel at or before the bridge serves its own latest,
so a bridge still on Beta never reaches Stable. Unset, or not naming one release, means off. If
the release list lacks it, GitHub is asked for the tag and the answer is cached (Go in Redis,
Python in memory): one hour when found, one minute when not. If it still cannot be served, the
latest is, and `desktop_sparkle_bridge_missed` is logged.

## Crash and race table

| Event | Result |
| --- | --- |
| A GitHub page fails mid-refresh | Serve the last good list if available. Otherwise serve what the earlier pages read (possibly nothing), cached for 60 s and never recorded as last good, as Python does (U1). A request that ended mid-page serves and writes nothing. |
| The process exits during a list cache fill | Missing entries refresh on demand. A missing timestamp means age unknown. |
| Two pointer readers refresh out of order | Redis compares both cache generations atomically. The process rejects cached generations below its local floor. |
| Redis cannot accept a refresh | Serve the source result. No authoritative state changes. |
| The policy read fails | Use the inactive policy and apply any eligible maintenance notice. |

## Intentional differences from Python

A failed release-list refresh with no last-known-good list serves what it read, possibly nothing, cached for 60 s and never recorded as last good, as Python does (U1 matched 2026-12-15; Go answered 503 before).
The shell authenticates the admin manifest request before decoding it (U4).
Go skips random reconciliation scans and reads pointers only on macOS (U6–U7).
A missing publication timestamp falls back to creation time (U10).
Closed query sets reject trailing newlines, as Python's pydantic-core patterns do (U11 is not a departure).
