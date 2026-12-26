"""Raw audio requires a complete, visible recording and all of its linked cards."""

from collections import defaultdict
from collections.abc import Mapping
from typing import Any, cast

from models.pre_pairing_quarantine import is_pre_pairing_quarantined
from database.batch_account_authority_schema import data_protection_denies, recording_policy_denies
from database.recording_cuts import SEND_BLOCKED

AUDIO_REASONS = {
    'deleted': 'Deleted in whole or in part',
    'prohibited': 'Excluded by recording permissions',
    'before_pairing': 'Recorded before device pairing, or we could not tell',
    'other_voice': 'Other speaker profiles',
    'unrecognized': 'Could not verify the recording or its owner',
}


class ExportAudio:
    def __init__(self) -> None:
        self._links: dict[str, set[str]] = defaultdict(set)
        self._resolved: dict[tuple[str, str], str] = {}
        self._visible: set[str] = set()
        self._blocked: set[str] = set()
        self.owner_counts: dict[str, int] = {}
        self.path_owned: set[str] = set()
        self.path_audio_objects = 0
        self.owner_known = False
        self.owner_allowed = False
        self._reason: dict[str, str] = {}
        self.reasons = dict.fromkeys(AUDIO_REASONS, 0)
        self.complete = True
        # Only the private multipart job needs labels from the existing JSON pass.
        self.labels: dict[str, tuple[str, Any]] | None = None

    @property
    def omitted(self) -> int:
        return sum(self.reasons.values())

    def audit(self) -> dict[str, Any]:
        # Support action summaries allow only scalar values.
        return {
            'audio_omitted': self.omitted,
            'audio_review_required': bool(self.reasons['unrecognized']),
            **self.owner_counts,
            'audio_owner_from_path': self.path_audio_objects,
            **{f'audio_omitted_{k}': v for k, v in self.reasons.items()},
        }

    def report(self) -> dict[str, Any]:
        return {
            'audio_omitted': self.omitted,
            'audio_omitted_reasons': dict(self.reasons),
            'audio_review_required': bool(self.reasons['unrecognized']),
        }

    def omit(self, cid: str | None = None, *, reason: str | None = None) -> None:
        self.reasons[reason or self._reason.get(cid or '') or 'unrecognized'] += 1

    def block(self, cid: str, reason: str) -> None:
        self._blocked.add(cid)
        self._reason.setdefault(cid, reason)

    def account(self, profile: Mapping[str, Any]) -> None:
        self.owner_known = bool(profile)
        self.owner_allowed = (
            bool(profile)
            and profile.get('private_cloud_sync_enabled', True) is True
            and not data_protection_denies(dict(profile))
        )

    def links(self, row: Mapping[str, Any]) -> None:
        cid = row.get('id')
        if not isinstance(cid, str) or not cid:
            return
        if any(
            row.get(k)
            for k in (
                'deleted',
                'deleted_spans',
                SEND_BLOCKED,
                'v3_audio_erased',
                'v3_audio_purge_pending',
                'record_audio_removal_pending',
            )
        ):
            self.block(cid, 'deleted')
        elif is_pre_pairing_quarantined(row):
            self.block(cid, 'before_pairing')
        elif (
            recording_policy_denies(dict(row))
            or row.get('uses_custom_stt')
            or row.get('is_locked')
            or row.get('private_cloud_sync_enabled', True) is not True
        ):
            self.block(cid, 'prohibited')
        claims = row.get('claims', [])
        # The conversation model stores None for a card without recordings.
        sources = [] if row.get('v3_recording_ids') is None else row['v3_recording_ids']
        # A malformed field must not erase a usable edge from the other field.
        if not isinstance(claims, list):
            self._blocked.add(cid)
            claims = []
        if not isinstance(sources, list):
            self._blocked.add(cid)
            sources = []
        linked = [c.get('conversation_id') if isinstance(c, Mapping) else None for c in claims]
        for other in [*sources, *linked]:
            if not isinstance(other, str) or not other:
                self._blocked.add(cid)
                continue
            self._links[cid].add(other)
            self._links[other].add(cid)

    def observe(self, row: Mapping[str, Any], *, whole: bool) -> None:
        cid = row.get('id')
        if not isinstance(cid, str) or not cid:
            return
        if (
            not whole
            or row.get('status') != 'completed'
            or recording_policy_denies(dict(row))
            or row.get('private_cloud_sync_enabled', True) is not True
            or any(
                row.get(key)
                for key in (
                    'deleted',
                    'deleted_spans',
                    SEND_BLOCKED,
                    'v3_pending',
                    'v3_audio_erased',
                    'v3_audio_purge_pending',
                    'record_audio_removal_pending',
                    'v3_backfill_deleted_copies',
                    'uses_custom_stt',
                    'is_locked',
                    'merge_job_id',
                    'sync_merged_into',
                    'v3_claims_transferred_to',
                )
            )
        ):
            self._blocked.add(cid)
        else:
            self._visible.add(cid)
            if self.labels is not None and not row.get('recording'):
                structured = row.get('structured')
                title = cast(Mapping[str, Any], structured).get('title') if isinstance(structured, Mapping) else None
                self.labels[cid] = (title if isinstance(title, str) else '', row.get('started_at'))

    def index_cards(self) -> dict[str, dict[str, tuple[str, Any]]]:
        if self.labels is None:
            return {}
        allowed = self.allowed()
        result: dict[str, dict[str, tuple[str, Any]]] = {}
        for cid in allowed:
            cards = {cid} if cid in self.labels else self._links.get(cid, set())
            result[cid] = {k: self.labels[k] for k in sorted(cards) if k in allowed and k in self.labels}
        return result

    def resolve_merges(self, card: str, redirects: dict[str, str]) -> None:
        for donor, target in redirects.items():
            self._resolved[card, donor] = target

    def allowed(self) -> set[str]:
        if not self.owner_allowed:
            return set()
        # Both endpoints may arrive in either page order. Replace only the edge
        # confirmed by the whole-card projection. Never admit the retired file.
        for (card, donor), target in self._resolved.items():
            self._links[card].discard(donor)
            self._links[donor].discard(card)
            self._blocked.add(donor)
            self._links[card].add(target)
            self._links[target].add(card)
        # A card can combine multiple sources. Withhold the entire connected set
        # when any source or claimant was filtered out before JSON serialization.
        denied = self._blocked | (self._links.keys() - self._visible)
        # Single deterministic reason per object. Propagate a confirmed reason
        # before unresolved dependencies, even across multiple claimant links.
        frontier = sorted(denied, key=lambda cid: (cid in self._reason, cid))
        while frontier:
            current = frontier.pop()
            for other in self._links.get(current, ()):
                if other not in denied:
                    denied.add(other)
                    if current in self._reason:
                        self._reason[other] = self._reason[current]
                    frontier.append(other)
        return self._visible - denied
