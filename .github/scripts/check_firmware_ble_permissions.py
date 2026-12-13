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
  * omi.conf keeps the bonding, pairing-window, SMP and MCUmgr settings in
    REQUIRED_CONF and none of FORBIDDEN_CONF;
  * the user-set device name never leaves the encrypted name characteristic:
    advertising data carries only CONFIG_BT_DEVICE_NAME or the hardware-derived
    default name (`Omi XXXX`), and nothing calls bt_set_name(), whose value the
    SDK's Generic Access Device Name characteristic serves with plain read
    permission;
  * pairing goes through the pairing_accept hook and its physical window, and
    protected reads, writes, CCCs, SMP and notifications need an admitted link
    (the peer's bond verified in flash), not just encryption;
  * the audio pusher's subscription check goes through audio_stream_ready(),
    which also requires an encrypted link and a CCC write on this connection,
    and button notifications hold a connection reference, check the link and
    send through the protected value attribute;
  * only SAFE recovery opens the MCUmgr SMP service and installs the
    refuse-every-pairing policy (docs/safe-mode.md), and it opens nothing else.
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
    "CONFIG_BT_GATT_AUTHORIZATION_CUSTOM": "y",
    "CONFIG_BT_DEVICE_NAME_DYNAMIC": "n",
    "CONFIG_BT_MAX_PAIRED": "1",
    "CONFIG_BT_KEYS_OVERWRITE_OLDEST": "n",
    "CONFIG_BT_SMP_SC_PAIR_ONLY": "y",
    "CONFIG_BT_PRIVACY": "y",
    "CONFIG_MCUMGR_TRANSPORT_BT_PERM_RW_ENCRYPT": "y",
    # SAFE opens the SMP service's permissions in place: its attributes must be RAM.
    "CONFIG_MCUMGR_TRANSPORT_BT_DYNAMIC_SVC_REGISTRATION": "y",
    "CONFIG_MCUMGR_GRP_ZBASIC": "n",
}

FORBIDDEN_CONF = {
    "CONFIG_BT_SMP_ALLOW_UNAUTH_OVERWRITE": "a phone presenting the owner's address could re-pair over the bond",
    "CONFIG_BT_SMP_SC_ONLY": "requires Level 4, which NoInputNoOutput hardware can never reach",
    "CONFIG_MCUMGR_TRANSPORT_BT_PERM_RW": "plain SMP would accept firmware uploads from any central",
    "CONFIG_BT_DEVICE_NAME_GATT_WRITABLE": "any central could rename the pendant through Generic Access",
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
AUDIO_SUBSCRIBED = "bt_gatt_is_subscribed(conn, &audio_service.attrs[1], BT_GATT_CCC_NOTIFY)"
ADV_NAME_RE = re.compile(r"BT_DATA\(\s*BT_DATA_NAME_\w+\s*,\s*(\w+)")
BUTTON_NOTIFY_RE = re.compile(r"bt_gatt_notify\((?:conn|tap->conn), &button_service\.attrs\[2\], ")
# The one place plain permissions are written at run time: SAFE's SMP opening.
RECOVERY_PERM_FUNCTION = "static uint16_t recovery_open_perm(uint16_t perm)"
DEFAULT_NAME = "default_device_name"


def function_body(text: str, signature: str) -> str:
    start = text.find(signature)
    return text[start : text.find("\n}\n", start)] if start >= 0 else ""


def permission_violations(src: Path):
    found = []
    for path in sorted(src.rglob("*.c")):
        text = path.read_text(encoding="utf-8", errors="replace")
        lines = text.splitlines()
        recovery = function_body(text, RECOVERY_PERM_FUNCTION).splitlines()
        for index, line in enumerate(lines):
            stripped = line.strip()
            if stripped.startswith("//") or stripped.startswith("*"):
                continue
            if not PERM_RE.search(line):
                continue
            if path.name == "transport.c" and line in recovery:
                continue  # checked by recovery_violations()
            context = "\n".join(lines[max(0, index - 8) : index + 1])
            names = UUID_RE.findall(context)
            if names and names[-1] in ALLOWED:
                continue
            found.append(f"{path}:{index + 1}: {stripped} (use OMI_GATT_PERM_*; CCC: OMI_GATT_PERM_CCC)")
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


def code_lines(path: Path):
    for index, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines()):
        stripped = line.strip()
        if stripped.startswith("//") or stripped.startswith("*") or stripped.startswith("/*"):
            continue
        yield index + 1, line


def name_violations(src: Path):
    """The saved name is private: only the encrypted characteristic may serve it."""
    found = []
    for path in sorted(src.rglob("*.c")):
        text = path.read_text(encoding="utf-8", errors="replace")
        for number, line in code_lines(path):
            if "bt_set_name(" in line:
                found.append(f"{path}:{number}: bt_set_name() publishes the name through plain Generic Access")
            if "BT_DATA_NAME_" not in line:
                continue
            match = ADV_NAME_RE.search(line)
            name = match.group(1) if match else None
            generic = name == "CONFIG_BT_DEVICE_NAME" or (
                name is not None and re.search(rf"#define\s+{name}\s+CONFIG_BT_DEVICE_NAME\b", text)
            )
            if not generic and not (name == DEFAULT_NAME and default_name_is_hardware_derived(text)):
                found.append(
                    f"{path}:{number}: advertising may carry only CONFIG_BT_DEVICE_NAME or the hardware-derived default name"
                )
    return found


def default_name_is_hardware_derived(text: str) -> bool:
    """default_device_name is CONFIG_BT_DEVICE_NAME plus four hex digits of the
    hardware ID, written once by prepare_default_device_name() and by nothing else."""
    body = function_body(text, "static void prepare_default_device_name(void)")
    writes = [
        line
        for line in text.splitlines()
        if re.search(rf"(?:snprintf|strcpy|strncpy|memcpy|strcat|strlcpy)\(\s*{DEFAULT_NAME}\b", line)
        or (re.search(rf"\b{DEFAULT_NAME}\[[^\]]*\]\s*=[^=]", line) and "static char" not in line)
    ]
    declared = re.search(rf"static char {DEFAULT_NAME}\[[^\]]*\] = CONFIG_BT_DEVICE_NAME;", text)
    return (
        declared is not None
        and len(writes) == 1
        and writes[0] in body.splitlines()
        and "unit_id_get(unit_id, sizeof(unit_id))" in body
        and 'CONFIG_BT_DEVICE_NAME " %.4s"' in body
    )


def pairing_violations(transport: Path):
    text = transport.read_text(encoding="utf-8")
    found = []
    accept = text.find("static enum bt_security_err pairing_accept(")
    body = text[accept : text.find("\n}\n", accept)] if accept >= 0 else ""
    for needed in ("pairing_window_admits(", "BT_SECURITY_ERR_PAIR_NOT_ALLOWED"):
        if needed not in body:
            found.append(f"{transport}: pairing_accept() must refuse with {needed} outside the pairing window")
    if ".pairing_accept = pairing_accept" not in text or "bt_conn_auth_cb_register(" not in text:
        found.append(f"{transport}: the pairing_accept hook must be registered")
    for needed in (
        ".read_authorize = authorize_read",
        ".write_authorize = authorize_write",
        "bt_gatt_authorization_cb_register(&gatt_authorization)",
    ):
        if needed not in text:
            found.append(f"{transport}: protected attributes must be authorized per link: missing {needed}")
    secure = text.find("bool transport_link_secure(struct bt_conn *conn)")
    secure_body = text[secure : text.find("\n}\n", secure)] if secure >= 0 else ""
    if "link_admitted(conn)" not in secure_body:
        found.append(f"{transport}: transport_link_secure() must require an admitted link, not just encryption")
    state = text.find("static int peer_bond_state(struct bt_conn *conn)")
    state_body = text[state : text.find("\n}\n", state)] if state >= 0 else ""
    if "stored_key_matches(keys, stored, len)" not in state_body:
        found.append(f"{transport}: admission must compare the stored key with the host's, not only find a record")
    if 'bond_store_load_subtree("bt")' not in text or 'settings_load_subtree("bt")' in text:
        found.append(f"{transport}: load the Bluetooth subtree with bond_store_load_subtree(), never the pruning loader")
    return found


def recovery_violations(transport: Path):
    """SAFE keeps an open update channel. Nothing else may open an attribute or
    swap the pairing policy for the recovery one, and SAFE opens SMP alone."""
    text = transport.read_text(encoding="utf-8")
    found = []
    safe = function_body(text, "int transport_start_safe(void)")
    if not safe:
        return [f"{transport}: transport_start_safe() is missing"]
    for call in ("register_recovery_pairing_policy();", "open_recovery_update_channel();"):
        if text.count(call) != 1 or call not in safe:
            found.append(f"{transport}: {call[:-1]} may be called only once, from transport_start_safe()")
    if safe.find("register_recovery_pairing_policy();") > safe.find("bt_le_adv_start("):
        found.append(f"{transport}: SAFE must refuse pairing before it advertises")
    policy = function_body(text, "static int register_recovery_pairing_policy(void)")
    if "bt_conn_auth_cb_register(&pairing_auth_callbacks)" not in policy:
        found.append(f"{transport}: SAFE must install pairing_accept, which refuses every pairing outside a window")
    if any(call in safe for call in ("open_pairing_window(", "pairing_window_open(", "set_enrollment_ready(")):
        found.append(f"{transport}: SAFE must never open a pairing window")
    opener = function_body(text, "static uint8_t recovery_open_smp_attr(")
    writes = [line for line in text.splitlines() if re.search(r"->perm\s*=[^=]", line)]
    if len(writes) != 1 or writes[0] not in opener.splitlines():
        found.append(f"{transport}: only recovery_open_smp_attr() may change an attribute's permissions")
    for needed in (
        "bt_uuid_cmp(attr->user_data, &smp_service_uuid.uuid) == 0",
        "if (scan->in_service) {",
        "recovery_open_perm(attr->perm)",
    ):
        if needed not in opener:
            found.append(f"{transport}: recovery_open_smp_attr() must open the SMP service only: missing {needed}")
    if "BT_UUID_128_ENCODE(0x8d53dc1d, 0x1db7, 0x4cd3, 0x868b, 0x8a527460aa84)" not in text:
        found.append(f"{transport}: smp_service_uuid must be the MCUmgr SMP service")
    if text.count("recovery_open_perm(") != 2:
        found.append(f"{transport}: recovery_open_perm() may be used only by recovery_open_smp_attr()")
    return found


def button_violations(button: Path):
    text = button.read_text(encoding="utf-8")
    found = []
    # Two senders, each checking the link itself: the plain state and the
    # double tap that carries an audio frame marker.
    senders = {
        "static void notify_button_state(int state)": (
            "get_current_connection_ref()",
            "transport_link_secure(conn)",
            "bt_conn_unref(conn)",
        ),
        "static void send_tap(struct pending_tap *tap, bool ordered)": ("transport_link_secure(tap->conn)",),
    }
    allowed_lines = set()
    for signature, needs in senders.items():
        body = function_body(text, signature)
        for needed in needs:
            if needed not in body:
                found.append(f"{button}: {signature.split('(')[0].split()[-1]}() must use {needed}")
        check = body.find("transport_link_secure(")
        first_notify = body.find("bt_gatt_notify(")
        if first_notify >= 0 and (check < 0 or check > first_notify):
            found.append(f"{button}: {signature.split('(')[0].split()[-1]}() must check the link before it notifies")
        allowed_lines.update(line for line in body.splitlines() if "bt_gatt_notify" in line)
    for number, line in code_lines(button):
        if "bt_gatt_notify" not in line:
            continue
        if line not in allowed_lines or not BUTTON_NOTIFY_RE.search(line):
            found.append(
                f"{button}:{number}: notify buttons only from notify_button_state() or send_tap(), "
                "through &button_service.attrs[2]"
            )
    if "get_current_connection()" in text:
        found.append(f"{button}: hold a reference (get_current_connection_ref) instead of borrowing the connection")
    return found


def main() -> int:
    if len(sys.argv) == 3 and sys.argv[1] == "--effective-config":
        found = conf_violations(Path(sys.argv[2]), effective=True)
        if not found:
            print("firmware BLE link security: built configuration keeps the bonding, pairing and SMP policy")
            return 0
        print("CV1 BLE link security regressed in the built configuration:")
        for item in found:
            print(f"  {item}")
        return 1

    root = Path(__file__).resolve().parents[2] / FIRMWARE
    if not root.is_dir():
        print(f"firmware tree not found: {root}", file=sys.stderr)
        return 1

    found = (
        permission_violations(root / "src")
        + conf_violations(root / "omi.conf")
        + audio_gate_violations(root / "src/lib/core/transport.c")
        + name_violations(root / "src")
        + pairing_violations(root / "src/lib/core/transport.c")
        + recovery_violations(root / "src/lib/core/transport.c")
        + button_violations(root / "src/lib/core/button.c")
    )
    if not found:
        print("firmware BLE link security: permissions, bonding and pairing config, name privacy, pairing hook, SAFE opening, audio and button gates intact")
        return 0

    print("CV1 BLE link security regressed:")
    for item in found:
        print(f"  {item}")
    print("Exempt an attribute only by adding it to ALLOWED in this script with the reason it carries no user content.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
