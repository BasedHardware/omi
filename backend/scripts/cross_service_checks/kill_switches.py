"""Invariants `kill-switch-reader` and `ignored-off-word`: turning a switch off in config turns it off in code.

Registered in ``scripts/cross_service_contract.INVARIANTS``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from scripts.cross_service_contract import Context, Violation


def policy_ignored_off_words() -> dict[str, frozenset[str]]:
    """Off words each ``config.policy.kill_switches`` switch ignores, asked of the parser itself."""
    from config.policy import kill_switches
    from scripts.cross_service_contract import OFF_WORDS

    muted, kill_switches.logger.disabled = kill_switches.logger.disabled, True  # it warns about every ignored word
    try:
        return {
            name: frozenset(w for w in OFF_WORDS if kill_switches.kill_switch(name, flags={name: w}, log=False))
            for name in kill_switches.KILL_SWITCHES
        }
    finally:
        kill_switches.logger.disabled = muted


def check_kill_switches(ctx: Context) -> list[Violation]:
    """Declared ops kill switches are read by code; a missing reader means flipping it off does nothing."""
    from scripts.cross_service_contract import Violation, _mapping

    out: list[Violation] = []
    for model in ctx.models.values():
        environment = _mapping(_mapping(model.manifest.get('environments')).get(model.env))
        hosts = {
            **{
                f'cloud_run/{k}': v for k, v in _mapping(_mapping(environment.get('cloud_run')).get('services')).items()
            },
            **{f'gke/{k}': v for k, v in _mapping(environment.get('gke')).items() if k != 'config_map'},
        }
        for host, raw in hosts.items():
            for key, entry in _mapping(_mapping(raw).get('env')).items():
                if _mapping(entry).get('category') == 'ops_kill' and key not in ctx.readers.all_reads:
                    out.append(
                        Violation(
                            'kill-switch-reader', model.env, f'{host}/{key}', 'no code path reads this kill switch'
                        )
                    )
    return out


def check_ignored_off_words(ctx: Context) -> list[Violation]:
    """A switch deployed with an off word is read as off. Many default-on switches obey one word only, so
    an emergency ``'0'`` or ``'off'`` deploys cleanly and leaves the feature running."""
    from scripts.cross_service_contract import OFF_WORDS, Violation

    policy = policy_ignored_off_words()
    out: list[Violation] = []
    for model in ctx.models.values():
        for deployment in model.deployments.values():
            for key, value in deployment.env.items():
                word = value.strip().lower()
                if word not in OFF_WORDS:
                    continue
                read = ctx.readers.all_reads.get(key)
                ignored = policy.get(key, frozenset()) | (read.ignored_off if read else set())
                if word in ignored:
                    accepted = sorted(OFF_WORDS - ignored)
                    out.append(
                        Violation(
                            'ignored-off-word',
                            model.env,
                            f'{deployment.id}/{key}',
                            f'{word!r} leaves this switch ON; the code turns it off only for {accepted}',
                        )
                    )
    return out
