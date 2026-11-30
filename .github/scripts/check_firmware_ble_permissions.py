#!/usr/bin/env python3
"""Static tripwire for the CV1 encrypted, bonded BLE link.

Not a behavioural test: the firmware has no host-runnable GATT or SMP harness.
It exists because every part of the policy is silently reversible. A merge that
moved the button GATT service between files once restored plain
BT_GATT_PERM_READ with nothing failing, and a one-line omi.conf change would
let any phone in range evict the owner's bond.

It checks that
  * sensitive GATT attributes use OMI_GATT_PERM_* (lib/core/ble_perm.h);
    plain BT_GATT_PERM_* stays legal only for the attributes in ALLOWED;
  * omi.conf keeps the bonding, SMP and MCUmgr settings in REQUIRED_CONF and
    none of FORBIDDEN_CONF;
  * the audio pusher's subscription check goes through audio_stream_ready(),
    which also requires an encrypted link and a CCC write on this connection.
"""

import re
import sys
from pathlib import Path

FIRMWARE = Path("omi/firmware/omi")

# Attributes that may keep plain permissions, with the reason they are exempt.
ALLOWED = {
    "features_characteristic_uuid": "features bitmap: no user content, read before pairing to pick a protocol",
    "diagnostics_characteristic_uuid": "read-only link and battery telemetry, no user content",
    "recovery_diagnostics_characteristic_uuid": "read-only recovery state, also served in SAFE",
    "boot_identity_characteristic_uuid": "read-only boot identity, also served in SAFE",
}

REQUIRED_CONF = {
    "CONFIG_OMI_REQUIRE_BLE_ENCRYPTION": "y",
    "CONFIG_BT_SETTINGS": "y",
    "CONFIG_BT_BONDABLE": "y",
    "CONFIG_BT_MAX_PAIRED": "1",
    "CONFIG_BT_KEYS_OVERWRITE_OLDEST": "n",
    "CONFIG_BT_SMP_SC_PAIR_ONLY": "y",
    "CONFIG_BT_PRIVACY": "y",
    "CONFIG_MCUMGR_TRANSPORT_BT_PERM_RW_ENCRYPT": "y",
}

FORBIDDEN_CONF = {
    "CONFIG_BT_SMP_ALLOW_UNAUTH_OVERWRITE": "a phone presenting the owner's address could re-pair over the bond",
    "CONFIG_BT_SMP_SC_ONLY": "requires Level 4, which NoInputNoOutput hardware can never reach",
    "CONFIG_MCUMGR_TRANSPORT_BT_PERM_RW": "plain SMP would accept firmware uploads from any central",
}

PERM_RE = re.compile(r"\bBT_GATT_PERM_(?:READ|WRITE)\b")
UUID_RE = re.compile(r"&(\w+)\.uuid")
CONF_RE = re.compile(r"^(CONFIG_\w+)=(\S+)")
AUDIO_SUBSCRIBED = "bt_gatt_is_subscribed(conn, &audio_service.attrs[1], BT_GATT_CCC_NOTIFY)"


def permission_violations(src: Path):
    found = []
    for path in sorted(src.rglob("*.c")):
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        for index, line in enumerate(lines):
            stripped = line.strip()
            if stripped.startswith("//") or stripped.startswith("*"):
                continue
            if not PERM_RE.search(line):
                continue
            context = "\n".join(lines[max(0, index - 8) : index + 1])
            names = UUID_RE.findall(context)
            if names and names[-1] in ALLOWED:
                continue
            found.append(f"{path}:{index + 1}: {stripped} (use OMI_GATT_PERM_*; CCC: OMI_GATT_PERM_CCC)")
    return found


def conf_violations(conf: Path):
    values = {}
    for line in conf.read_text(encoding="utf-8").splitlines():
        match = CONF_RE.match(line.strip())
        if match:
            values[match.group(1)] = match.group(2)
    found = []
    for key, expected in REQUIRED_CONF.items():
        if values.get(key) != expected:
            found.append(f"{conf}: {key}={expected} is required (found {values.get(key, 'unset')})")
    for key, why in FORBIDDEN_CONF.items():
        if values.get(key) == "y":
            found.append(f"{conf}: {key}=y is forbidden: {why}")
    return found


def audio_gate_violations(transport: Path):
    text = transport.read_text(encoding="utf-8")
    gate = text.find("static bool audio_stream_ready(struct bt_conn *conn)")
    if gate < 0:
        return [f"{transport}: audio_stream_ready() is missing"]
    body = text[gate : text.find("\n}\n", gate)]
    found = []
    for needed in ("audio_notify_written", "transport_link_secure(conn)", AUDIO_SUBSCRIBED):
        if needed not in body:
            found.append(f"{transport}: audio_stream_ready() must check {needed}")
    if text.count(AUDIO_SUBSCRIBED) != 1:
        found.append(f"{transport}: check the audio subscription only through audio_stream_ready()")
    return found


def main() -> int:
    root = Path(__file__).resolve().parents[2] / FIRMWARE
    if not root.is_dir():
        print(f"firmware tree not found: {root}", file=sys.stderr)
        return 1

    found = (
        permission_violations(root / "src")
        + conf_violations(root / "omi.conf")
        + audio_gate_violations(root / "src/lib/core/transport.c")
    )
    if not found:
        print("firmware BLE link security: permissions, bonding config and audio gate intact")
        return 0

    print("CV1 BLE link security regressed:")
    for item in found:
        print(f"  {item}")
    print("Exempt an attribute only by adding it to ALLOWED in this script with the reason it carries no user content.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
