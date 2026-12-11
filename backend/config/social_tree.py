"""Server switch for automatic relation proposals (Review v3 relation cards)."""

import os


def relation_questions_enabled() -> bool:
    """Off by default: released clients cannot show relation cards, so Dream must not spend questions on them."""
    return os.getenv('SOCIAL_TREE_REVIEW_MODE', 'off').strip().lower() == 'on'
