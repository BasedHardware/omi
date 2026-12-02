#!/usr/bin/env python3
"""Check the CV1 GATT permission and bonding configuration."""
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
    "CONFIG_BT_MAX_PAIRED": "4",
    "CONFIG_BT_KEYS_OVERWRITE_OLDEST": "n",
    "CONFIG_BT_SMP_SC_PAIR_ONLY": "y",
    "CONFIG_MCUMGR_TRANSPORT_BT_PERM_RW_ENCRYPT": "y",
    "CONFIG_MCUMGR_GRP_ZBASIC": "n",
}

FORBIDDEN_CONF = {
    "CONFIG_BT_SMP_ALLOW_UNAUTH_OVERWRITE": "bond replacement requires owner consent",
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


if __name__ == "__main__":
    root = Path(__file__).resolve().parents[2] / FIRMWARE
    if len(sys.argv) == 3 and sys.argv[1] == "--effective-config":
        errors = conf_violations(Path(sys.argv[2]), effective=True)
    elif len(sys.argv) == 1:
        errors = permission_violations(root / "src") + conf_violations(root / "omi.conf")
    else:
        sys.exit("expected no arguments or --effective-config CONFIG")
    for error in errors:
        print(error, file=sys.stderr)
    sys.exit(bool(errors))
