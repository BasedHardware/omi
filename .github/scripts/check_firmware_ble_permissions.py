#!/usr/bin/env python3
"""Check the CV1 GATT permissions, the bonding configuration and SAFE's open update channel.

A merge or a one-line config change can undo any of these without failing a
build or a host test: the firmware has no host harness for GATT or pairing.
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
    "CONFIG_BT_BONDING_REQUIRED": "y",
    "CONFIG_BT_SMP_APP_PAIRING_ACCEPT": "y",
    "CONFIG_BT_MAX_PAIRED": "1",
    "CONFIG_BT_KEYS_OVERWRITE_OLDEST": "n",
    "CONFIG_BT_SMP_SC_PAIR_ONLY": "y",
    "CONFIG_MCUMGR_TRANSPORT_BT_PERM_RW_ENCRYPT": "y",
    # SAFE opens the SMP service's permissions in place: its attributes must be RAM.
    "CONFIG_MCUMGR_TRANSPORT_BT_DYNAMIC_SVC_REGISTRATION": "y",
    "CONFIG_MCUMGR_GRP_ZBASIC": "n",
}

FORBIDDEN_CONF = {
    "CONFIG_BT_SMP_ALLOW_UNAUTH_OVERWRITE": "the owner releases the pendant before another phone pairs",
    "CONFIG_BT_SMP_SC_ONLY": "requires Level 4, which NoInputNoOutput hardware can never reach",
    "CONFIG_MCUMGR_TRANSPORT_BT_PERM_RW": "SMP requires encryption",
    "CONFIG_BT_DEVICE_NAME_GATT_WRITABLE": "device name changes require encryption",
}

# The MCUmgr storage-erase handler (basic_mgmt.c) is built only inside the ZBASIC group
# (add_subdirectory_ifdef in zephyr/subsys/mgmt/mcumgr/grp/CMakeLists.txt). The NCS DFU
# sample also defaults ZBASIC_STORAGE_ERASE to y outside the group's `if`, so that value
# alone builds nothing; with the group on it builds the handler.
ERASE_HANDLER = ("CONFIG_MCUMGR_GRP_ZBASIC", "CONFIG_MCUMGR_GRP_ZBASIC_STORAGE_ERASE")

PERM_RE = re.compile(r"\bBT_GATT_PERM_(?:READ|WRITE)\b")
UUID_RE = re.compile(r"&(\w+)\.uuid")
CONF_RE = re.compile(r"^(CONFIG_\w+)=(\S+)")
NOT_SET_RE = re.compile(r"^# (CONFIG_\w+) is not set")


def permission_violations(src: Path):
    found = []
    for path in sorted(src.rglob("*.c")):
        code = re.sub(r"/\*.*?\*/|//[^\n]*", "", path.read_text(), flags=re.S)
        # Parse whole GATT declarations so an adjacent exempt attribute cannot
        # accidentally exempt its neighbour.
        for match in re.finditer(r"BT_GATT_(?:CHARACTERISTIC|CCC(?:_MANAGED)?)\s*\((.*?)\)(?=\s*,?\s*(?:BT_GATT_|#|}))", code, re.S):
            decl = match.group(1)
            if not PERM_RE.search(decl):
                continue
            names = UUID_RE.findall(decl.split(",", 1)[0])
            if names and names[0] in ALLOWED and "BT_GATT_PERM_WRITE" not in decl:
                continue
            if path.name == "ble_open_mode.c":
                if decl.startswith("DEV_UUID(0x19B1D002)") and "codec," in decl.replace(" ", ""):
                    continue
                if re.fullmatch(r"NULL,\s*BT_GATT_PERM_READ\s*\|\s*BT_GATT_PERM_WRITE", decl):
                    continue
            found.append(f"{path}: unexpected plain GATT permission in {decl[:100]}")
    return found


def conf_violations(conf: Path, effective: bool = False):
    """omi.conf must state every value; the built .config must keep them.

    In the effective config a symbol that is off may be absent or written as
    "# CONFIG_X is not set", and Kconfig can drop a requested value whose
    dependencies are unmet, so the built image is checked too (CI).
    """
    values = {}
    for line in conf.read_text(encoding="utf-8").splitlines():
        match = CONF_RE.match(line.strip()) or NOT_SET_RE.match(line.strip())
        if match:
            values[match.group(1)] = match.group(2) if match.re is CONF_RE else "n"
    found = []
    for key, expected in REQUIRED_CONF.items():
        value = values.get(key, "n" if effective else None)
        if value != expected:
            found.append(f"{conf}: {key}={expected} is required (found {value or 'unset'})")
    for key, why in FORBIDDEN_CONF.items():
        if values.get(key) == "y":
            found.append(f"{conf}: {key}=y is forbidden: {why}")
    if all(values.get(key) == "y" for key in ERASE_HANDLER):
        found.append(
            f"{conf}: the MCUmgr storage-erase handler is built ({'=y, '.join(ERASE_HANDLER)}=y): "
            "an update could erase the settings partition: the bond, identity and app settings"
        )
    return found


def function_body(text: str, signature: str) -> str:
    start = text.find(signature)
    return text[start : text.find("\n}\n", start)] if start >= 0 else ""


def recovery_violations(src: Path):
    """SAFE keeps an open update channel. Nothing else may open an attribute, and SAFE opens SMP alone."""
    transport = src / "lib/core/transport.c"
    text = transport.read_text(encoding="utf-8")
    safe = function_body(text, "int transport_start_safe(void)\n{")
    if not safe:
        return [f"{transport}: transport_start_safe() is missing"]
    found = []
    for call in ("ble_pairing_start_safe();", "open_recovery_update_channel();"):
        if text.count(call) != 1 or call not in safe:
            found.append(f"{transport}: {call[:-1]} must be called exactly once, from transport_start_safe()")
        elif safe.find(call) > safe.find("bt_le_adv_start("):
            found.append(f"{transport}: {call[:-1]} must run before SAFE advertises")
    opener = function_body(text, "static uint8_t recovery_open_smp_attr(")
    for path in sorted(src.rglob("*.c")):
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            if re.search(r"->perm\s*=[^=]", line) and line not in opener.splitlines():
                found.append(f"{path}: only recovery_open_smp_attr() may change an attribute's permissions")
    for needed in ("&smp_service_uuid.uuid) == 0", "if (scan->in_service) {"):
        if needed not in opener:
            found.append(f"{transport}: recovery_open_smp_attr() must open the SMP service only: missing {needed}")
    if "0x8d53dc1d, 0x1db7, 0x4cd3, 0x868b, 0x8a527460aa84" not in text.lower():
        found.append(f"{transport}: smp_service_uuid must be the MCUmgr SMP service")
    return found


if __name__ == "__main__":
    root = Path(__file__).resolve().parents[2] / FIRMWARE
    if len(sys.argv) == 3 and sys.argv[1] == "--effective-config":
        errors = conf_violations(Path(sys.argv[2]), effective=True)
    elif len(sys.argv) == 1:
        errors = (
            permission_violations(root / "src")
            + conf_violations(root / "omi.conf")
            + recovery_violations(root / "src")
        )
    else:
        sys.exit("expected no arguments or --effective-config CONFIG")
    for error in errors:
        print(error, file=sys.stderr)
    sys.exit(bool(errors))
