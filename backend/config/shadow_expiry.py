"""Generated from config/feature-flags.yaml by scripts/render_shadow_expiry.py; do not edit.

A shadow row stops by itself: from the date here, config.refactor_modes.mode() reads a
``shadow`` binding as ``off`` (created + 7 days by default, R-20261222-04). A backend-only
reliability experiment does too: from its date, config.reliability_experiments reads it as off for every account.
"""

SHADOW_EXPIRES: dict[str, str] = {
    'BPP_CERT_MODE': '2026-12-10',
    'KG_CHAT_LABELS_MODE': '2027-01-02',
    'RECORD_WAL_PACKET_DIFF_MODE': '2026-12-16',
}

EXPERIMENT_EXPIRES: dict[str, str] = {}
