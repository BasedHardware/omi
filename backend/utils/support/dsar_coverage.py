"""Describe gaps in the Support copy from the JSON sections already written, without reading more user data."""

from __future__ import annotations

from collections.abc import Mapping

# Each name is independent so adding one collection cannot hide a gap in another.
_GROUPS = (
    {
        "folders": "conversation folders",
        "meetings": "calendar meetings",
        "files": "chat attachment records",
        "chat_sessions": "chat session details",
        "x_posts": "imported X posts",
    },
    {
        "knowledge_nodes": "topics learned from your activity",
        "knowledge_edges": "connections between topics",
        "memory_graph_assertions": "relationships inferred from memories",
        "entity_pages": "summary pages about people and topics",
        "wrapped": "yearly recaps",
    },
    {
        "daily_summaries": "daily summaries",
        "open_loops": "unfinished follow-ups",
        "dream_vocabulary": "learned vocabulary",
        "transcript_corrections": "transcript correction history",
    },
    {
        "review_proposals": "suggested edits",
        "review_answers": "your answers to suggestions",
        "review_changes": "edit history",
        "review_do_not_redo": "edits you asked Omi not to repeat",
    },
    {
        "proactivity_items": "proactive suggestions",
        "proactivity_preferences": "suggestion preferences",
        "budget_choice": "your choice when you reached a usage limit",
        "phone_numbers": "saved phone numbers",
        "channel_links": "linked messaging accounts",
    },
    {
        "client_devices": "connected device records",
        "hourly_usage": "hourly usage",
        "desktop_daily_usage": "daily desktop usage",
    },
)


def exclusions(counts: Mapping[str, int | dict[str, int]], *, audio: bool, staging: bool) -> str:
    # Even an empty array means the export covers that category. Never infer that a person has a record.
    other = counts.get("other_data")
    covered = set(counts)
    if isinstance(other, dict):
        covered.update(other)
    lines = [
        "Not included:",
        "These categories are outside this export. You may not have used all of these features.",
    ]
    for group in _GROUPS:
        missing = [label for key, label in group.items() if key not in covered]
        if missing:
            missing[0] = missing[0][0].upper() + missing[0][1:]
            lines.append("- " + ", ".join(missing) + ".")
    if len(lines) > 2:
        lines.append("- The categories above are left out for now. They have not been deleted from your account.")
    if "nested_records" not in counts:
        lines.append("- Intermediate transcription results from speech recognition services.")
    if audio and not staging:
        lines.append("- Original audio kept separately during processing.")
    if audio:
        lines.append("- Audio waiting for transcription after a usage limit may be missing from this copy.")
        lines.append(
            "- Duplicate uploads and regional copies, temporary audio fragments and cleaned versions of recordings."
        )
    lines += [
        "- We leave out summaries and other derived text if we cannot verify every source or a source is restricted.",
        "- Memories, tasks and other records made from conversations you deleted, and the history of deleted memories,",
        "  including ones Omi replaced. Records Omi still shows are kept, without the link to a deleted conversation",
        "  and quotes from it.",
        "- The assistant's saved tool results and reasoning in chat, and message text made from them, if any",
        "  conversation was deleted. Previews of chat sessions, which repeat the start of the last message.",
        "- We treat a conversation as deleted while the account keeps a record of the deletion.",
        "- A person's voice samples, if one of them came from a conversation you deleted all or part of.",
        "- Parts of some records. $source_hidden marks one whose conversation is hidden or only partly in this copy,",
        "  and $undecodable marks one we could not read in full.",
        "- Desktop screen history, including screenshots, window titles, focus sessions and screen-based coaching.",
        "- Original chat attachment files. Messages may still contain file details or links.",
        "- Chat edit history and delivery logs, speaker matching history and internal copies of earlier transcripts.",
        "- Hidden conversations and deleted sections. Audio is left out if any part was deleted, recording permissions",
        "  prevent sharing, it was recorded before pairing or we could not verify its owner and conversation.",
        "- Apps you published, app reviews, support messages, feedback reports and email delivery history.",
        "- Payment history, purchase receipts, usage limit calculations and experiment assignments.",
        "- Device diagnostics, import and processing logs, deletion logs and internal search indexes.",
        "- Sign-in credentials, access keys, notification tokens and private connection details.",
        "- Files kept only on a device or by another service. Connected apps may keep their own copies.",
        "",
        "If you need any of these categories, reply to your request and we will review it.",
    ]
    return "\n".join(lines)
