"""Derived consumers that apply only the life-graph gate and the zero-owner guard."""

from utils.conversations.admission import blocks_personal_extraction


def is_excluded(uid, conversation, *, consumer):
    return blocks_personal_extraction(conversation, consumer)


def eligible_conversations(uid, rows):
    return [row for row in rows if not is_excluded(uid, row, consumer='daily_summary')]
