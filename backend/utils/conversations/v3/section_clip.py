"""A card's sections are the outline's sections that start on the card's own lines.

The outline numbers sections by line within the stretch it read. ``planner.windows`` cuts that stretch into cards,
and later passes cut cards again (the two-hour cap, late speech kept apart from a published card), so a section's
line number stops meaning anything for the card that carries it. A 3 s, 10-word fragment of an event once showed all
22 of the event's sections. Each section is therefore anchored to the line it starts on when the window is planned
(``anchored``), and a card keeps only the sections anchored on its own lines (``own``).
"""

ANCHOR = '_anchor'


def _key(line):
    return line.get('conversation_id'), line.get('start'), line.get('end')


def anchored(sections, lines):
    """``sections`` numbered by ``first_line`` (1-based) within ``lines``, each with the line it starts on. A section
    already anchored keeps its anchor; one whose line is outside ``lines`` is dropped."""
    result = []
    for section in sections or ():
        first = section.get('first_line')
        if ANCHOR in section:
            result.append(section)
        elif isinstance(first, int) and 1 <= first <= len(lines):
            result.append({**section, ANCHOR: _key(lines[first - 1])})
    return result


def anchor_rest(sections, line):
    """``sections`` with every section that has no anchor yet anchored on ``line``."""
    return [section if ANCHOR in section else {**section, ANCHOR: _key(line)} for section in sections]


def own(sections, lines):
    """The sections that start on one of ``lines``. A section planned without an anchor is kept as it was."""
    keys = {_key(line) for line in lines}
    return [section for section in sections or () if ANCHOR not in section or section[ANCHOR] in keys]
