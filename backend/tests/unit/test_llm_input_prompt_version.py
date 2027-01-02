"""The notes/L1 reuse key is an explicit prompt version, guarded by a source digest.

The digest lives here, not on the runtime path. A prompt edit must fail this
test until the author bumps the version in ``config/llm_input_versions.py`` and
records the new digest, because a missed bump would serve stale notes or
memories for unchanged input. The runtime key combines that explicit version
with routing and installed dependency versions; unrelated deploy edits do not
re-buy unchanged input.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from config.llm_input_versions import PROMPT_VERSIONS, prompt_version

BACKEND = Path(__file__).resolve().parents[2]

# Prompt text, output schema, and the deterministic shaping that feeds the
# prompt. A change here can change the model's output for the same input.
PROMPT_SOURCES: dict[str, tuple[str, ...]] = {
    'notes': (
        'utils/summary_quality.py',
        'utils/llm/notes_agent_prompt.py',
        'utils/llm/notes_agent_serving.py',
        'utils/conversations/notes_agent_tools.py',
        'config/notes_detail.py',
        'utils/llm/conversation_notes_prompts.py',
        'utils/llm/notes_packet.py',
        'utils/llm/notes_output.py',
        'utils/llm/notes_output_contract.py',
        'utils/llm/notes_identity.py',
        'utils/llm/notes_lengths.py',
        'utils/llm/notes_effort.py',
        'utils/llm/notes_short_clip.py',
        'utils/llm/notes_language_inputs.py',
        'utils/llm/conversation_title_people.py',
        'utils/llm/meeting_notes_rich_prompts.py',
        'utils/llm/meeting_notes_presentation.py',
        'utils/llm/meeting_notes_validation.py',
        'utils/llm/speaker_evidence_prompt.py',
        'utils/llm/conversation_prompt_context.py',
        'utils/llm/output_language.py',
        'utils/llm/conversation_processing.py',
        'utils/conversations/followups_section.py',
        'utils/prompts.py',
        'models/structured.py',
        'models/structured_extraction.py',
    ),
    'l1': (
        'utils/llm/working_observations.py',
        'utils/llm/memories.py',
        'utils/memory/rejected_memory_feedback.py',
        'utils/llm/conversation_prompt_context.py',
        'utils/prompts.py',
        'models/memory_contracts.py',
        'models/memories.py',
    ),
}

# version -> digest of PROMPT_SOURCES at that version. Append, never rewrite:
# the newest entry must be the version the runtime key carries.
PINNED: dict[str, dict[str, str]] = {
    'notes': {
        'notes-1': '3f46a967f7c9e179f295724f3e9e4678515f87588b98bd62f130e2601a2e24bf',
        'notes-2': 'da38487a9fb7cc52ef0508b6fa3639c6724b42666c5b38600e5235fa9fbc7437',
        'notes-3': '5307871ec67f0f81cafbca8d9aa209dd4fdc3fe9eec9d13139156fd0706ac766',
        'notes-4': '018b0f5c72af37d0ccb23f8a492ebfd88d8f8c28d30024042ad7ce0114efddc8',
        'notes-5': '618f083cb5fb222e0982df19e52b2ad7e18b7b9871c839463eb931f3aa636801',
        'notes-6': '25076427ce2b964154d4e1ccc272b48690e875cc937e65aa4e8d16533f401462',
        'notes-7': 'e73813a82cc476d83424b516a264368c12708e2532ca259ee5b8d70dcb5e66c8',
        'notes-8': '4a5a5a90a9a12e62c3cdc2fe2613a404e6d0b9d03aa3bc884a6e3d15a0161359',
        # notes-9 digest refreshed in place: the from-segments request deadline
        # only bounds how long the notes step may run. It cannot change the
        # output for the same input, so the version is not bumped and existing
        # notes-9 checkpoints stay reusable.
        'notes-9': 'd150f39c05377979d9f7f42055f44b7abc9f1b548c06f12229d2e9482d25d135',
        'notes-10': 'f30e589568d4f2050e800e032e2edff2d9c9117d48a2138db22bd48721d37450',
        # The async notes runner changes scheduling while keeping the same prompt inputs and output schema.
        # SCA-4146 refreshes the digest for deadline classification only. Keep completed checkpoints reusable.
        # SCA-5535 refreshes it again for an import-path move in utils/llm/output_language.py (the pin moved
        # from config.episodes to config.output_language); prompt text and output are unchanged.
        # SCA-5535 PR4a drops an unused TYPE_CHECKING import of the deleted episode_evidence module from
        # utils/llm/conversation_processing.py; prompt text and output are unchanged.
        # SCA-5535 residue removal drops the unused episode_quality from utils/summary_quality.py; no notes
        # code path called it, so prompt text and output are unchanged.
        # SCA-5449 adds request-budget handling and notes-lane telemetry; neither changes generated output.
        # SCA-4388 also changes explicit-template empty handling in a hashed module.
        # Refreshed in place again (2026-12-01): deleting the ACTION_ITEMS_V2 arm removes utils/llm/action_item_v2.py
        # from the sources and a prompt swap in conversation_processing.py that never ran for any account (no mode
        # or cohort was ever bound), so prompt inputs and output are unchanged.
        'notes-11': 'ad4467431b6707c53ec21fa11e69573834d30a61a12532aa232cf51d998a96c3',
        # SCA-4852 notes-12, re-pinned on the merge with main (main's ACTION_ITEMS_V2 removal touches the sources).
        'notes-12': '59b0ae12d0921fffe2bd9582a382519a96acc4baab7f860b2f3988354a1adcc1',
        # notes-13 includes the main L1 prompt addition and the lane's serving prompt sources.
        'notes-13': '11abd3db2138577df401c16faf8dc5a3555e08c46905c9290793358974ca9e74',
        # notes-14 adds optional volatile quality_rules in utils/llm/conversation_processing.py.
        'notes-14': 'b450459e4ca2059ee0bd6be3f7c34d4f8e28afd7769d65f893c0f22e30dbfe37',
        # notes-15 adds the voice-work task rule and the "Follow-ups mentioned" section (followups_section.py).
        'notes-15': '91c5330abb9f170896c8b053906807dd473ae246b615da52142c0389dff21aa1',
        # notes-16 adds the single-subject title rule to OUTPUT_RULES in utils/llm/notes_output_contract.py.
        # Re-pinned in place (SCA-5512): the notes turn now reroutes once off a provider route the account's
        # data policy excludes (utils/llm/conversation_processing.py). That only replaces a call that previously
        # raised, so successful inputs keep identical prompt text and output and notes-16 checkpoints stay reusable.
        'notes-16': '9ec480ff8ceea21d0aaba1b369e41ff4e97073b682d05e78bb4e7a62b1eac528',
        # notes-17 applies normalized output-language instructions to every notes writer.
        # SCA-9051 re-pins notes-17 for agent packet source coverage and aligned
        # post-generation language filtering. Existing checkpoints stay reusable.
        # #28583 re-pins notes-17 in place: held-summary mode binds max_tokens/max_retries=0
        # without changing ordinary notes prompt text or output, so existing checkpoints stay reusable.
        # Re-pinned in place (CONVERSATIONS_V3_FOLLOWUPS_SKIP_DICTATION): voice-work cards stop receiving the
        # follow-ups rule in their volatile quality_rules. Those cards get a distinct input fingerprint; identical
        # inputs keep identical prompts and output, so notes-17 checkpoints stay reusable.
        # SCA-9633 / SCA-4247 re-pins notes-17 in place. agent_window and background_flex scope Flex
        # transport budgets for notes/action-items/app-results without changing notes prompt inputs,
        # turn budget, or output schema, so completed notes-17 checkpoints remain reusable.
        # Removing unused app selection and learnings code also leaves notes inputs and output unchanged.
        'notes-17': '1aa328875ac1cda2ab7bdabede041af5272f3d5c8bc9ab095ba6165a1cec0e9a',
        # notes-18 adds the task ownership and implicit-commitment rules (SCA-10325).
        # Re-pinned in place (from-segments durable handoff): a dependency deadline in the notes step now always
        # raises TimeoutError. Prompt inputs and output are unchanged, so notes-18 checkpoints stay reusable.
        # SCA-5350 re-pins notes-18 in place: deleting the unserved notes-packet-v2 arm edits these files
        # without changing what any account sends, so notes-18 checkpoints stay reusable.
        # SCA-6637 re-pins notes-18 in place: notes_agent_tools.py keeps the agent's memory and task lookups to the
        # newest rows, as they were. The prompt and output schema are unchanged, so checkpoints stay reusable.
        # Re-pinned in place (#29915) on the merge with main: get_app_result in utils/llm/conversation_processing.py
        # adds an optional request-scoped streaming callback; notes prompt text, inputs, and output are unchanged,
        # so notes-18 checkpoints stay reusable.
        'notes-18': '4a02112a81ce738e9a526a4e555086b6a324ddf5e42394bef6793b278044c4cc',
        # notes-19 adds the one-shot output-language script mismatch retry (CONVERSATION_NOTES_LANGUAGE_RETRY_ENABLED).
        'notes-19': '4d5ee19f10145b7e743725ac10d6897a7045556f2d71c343648a659be60a0abd',
        'notes-20': '011927d0049c54b7e739ad5165e3be2c99f50dd0ce24c4eea3703929fa75602e',
        'notes-21': 'fdefb319d4fed6d105e57f01aa75931c97e421ac5612b38a1ff0a175fbf9a906',
        # notes-22 bounds long transcripts/photos/notes prompts at 24k chars while keeping <=24k inputs identical.
        'notes-22': '2fa4aef1cc21ebb1de91b325f7a5109932a95732816bb311a3b628f7672f3e6b',
    },
    # SCA-6066 changes model dispatch authorization. Admitted calls use the
    # same prompt inputs and output schema, so existing L1 checkpoints remain reusable.
    # Refreshed in place (CONVERSATIONS_V3_QUALITY_GUARDS): the guarded prompt is read only by
    # new_memories_extractor (offline scripts/rag). The reuse-keyed L1 paths (canonical extractor and external
    # text) never read it, so their output is unchanged and l1-1 checkpoints must not be re-bought. Re-pinned
    # again when utils/llm/memories.py moved its prompt imports to module scope (no prompt text changed).
    # Removed unused model classes, learnings extractor and prompt. L1 prompt inputs and output schema are unchanged.
    # The background Flex scope extends only the gateway request timeout in extract_memories_from_text.
    # It leaves the prompt and output schema unchanged, so existing l1-1 checkpoints remain reusable.
    'l1': {
        'l1-1': '84d962a4d0ab218e59050764774a595d4b4b930125f8a608800e6c2d005c5164',
        # l1-2 adds the joke, self-introduction, insurance and name rules (SCA-10325).
        # SCA-10324 adds internal `Evidence.source_usable` (`exclude=True`) in models/memories.py for AI user-profile
        # read gating; L1 prompt inputs and output schema are unchanged, so existing l1-2 checkpoints remain reusable.
        'l1-2': '19633fc8713c7a0ff2e24d1fc6926219668b738c19c9f0f59fe4df31a053f339',
        # l1-3 adds the unlabelled-owner prompt (MEMORY_L1_OWNER_INFERENCE_ENABLED, default on); the labelled prompt
        # is byte-identical, so l1-2 and l1-1 checkpoints remain reusable.
        'l1-3': 'de6ad27e977725c1899f9ce74a44929f0db9d0f86b6b80d7932dfe8b34912e0b',
        # l1-4 bounds long L1 source text at 24k chars while keeping <=24k inputs identical.
        'l1-4': '3b6a656793a09c38de77af8b692c2f4d0a54d2f13d7106fb9c6d1937a3b38665',
    },
}


def prompt_digest(feature: str) -> str:
    digest = hashlib.sha256()
    for relative in PROMPT_SOURCES[feature]:
        digest.update(relative.encode())
        digest.update(b'\0')
        digest.update((BACKEND / relative).read_bytes())
        digest.update(b'\0')
    return digest.hexdigest()


@pytest.mark.parametrize('feature', sorted(PROMPT_SOURCES))
def test_prompt_sources_match_the_pinned_digest(feature):
    version = prompt_version(feature)
    assert version in PINNED[feature], (
        f'{feature}: prompt version {version!r} has no pinned digest. Add '
        f'PINNED[{feature!r}][{version!r}] = prompt_digest({feature!r}).'
    )
    assert prompt_digest(feature) == PINNED[feature][version], (
        f'{feature}: prompt sources changed without a version bump. Bump the version in '
        f'config/llm_input_versions.py and pin the new digest, or revert the prompt change.'
    )


@pytest.mark.parametrize('feature', sorted(PROMPT_SOURCES))
def test_current_version_is_the_newest_pinned(feature):
    assert prompt_version(feature) == list(PINNED[feature])[-1]


def test_unknown_feature_fails_closed():
    with pytest.raises(ValueError):
        prompt_version('unknown')


def test_reuse_key_carries_the_version_not_a_file_digest():
    from utils.conversations import llm_input_dedupe

    assert llm_input_dedupe.implementation_digest('notes').startswith(PROMPT_VERSIONS['notes'] + ':')
    assert llm_input_dedupe.implementation_digest('l1').startswith(PROMPT_VERSIONS['l1'] + ':')
