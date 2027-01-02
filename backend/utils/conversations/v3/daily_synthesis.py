"""Admitted-only daily synthesis (``CONVERSATIONS_DAILY_SYNTHESIS_V2``, default on; ruling: R-20261026-02).

The daily summary reads only episodes that pass ``admission.admit_to_life_graph`` (hidden, media, background,
bystander and noise cards never arrive), drops future-skewed anomalies (a start more than four hours after the
summary window ends), feeds voice work as compact titles only, and runs ``DAILY_SYNTHESIS_SYSTEM_PROMPT`` once on
the existing ``daily_summary`` model: no extra hop. ``summary_fields`` maps the reply onto the stored DailySummary
shape and validates it against ``DailySummaryResponse``; None (off, nothing admitted, an unusable reply or a
provider error) sends the caller to the legacy generator, and a failure is counted as a fallback. Over
``MAX_EPISODES``, the newest episodes are kept. A card under the Home word minimum stays out unless it carries an
action item, and the reply names at most ``MAX_THREADS`` threads (each one or more episodes) as highlights. Each
episode carries its rounded duration, and a conversation id is kept only in the first thread that names it.

Rows from before the local day are not a window bug here: the caller reads the uncovered conversations
of the last few days (``utils.other.recap_window``), which may have started before the previous recap.
"""

from __future__ import annotations

import json
import logging
import math
import re
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone, tzinfo
from typing import Any, Callable, Mapping, Sequence

from config.conversations_v3 import daily_synthesis_enabled
from config.refactor_modes import default_on
from models.daily_summary import DailySummaryResponse
from utils.conversations import admission
from utils.conversations.summary_selection import select_primary_summary
from utils.llm.clients import get_llm
from utils.llm.usage_tracker import Features, track_usage
from utils.observability.fallback import record_fallback

logger = logging.getLogger(__name__)

CLOCK_ANOMALY = timedelta(hours=4)
MAX_EPISODES = 80
MAX_THREADS = 10
MAJOR_EPISODE_MINUTES = 30
MAJOR_CLUSTER_COUNT = 3
MAJOR_CLUSTER_MINUTES = 20
CLUSTER_GAP = timedelta(minutes=30)
RECALL_ENV = 'CONVERSATIONS_V3_DAILY_RECALL'
OWNER_SHARE_ENV = 'CONVERSATIONS_V3_DAILY_OWNER_SHARE'
LOW_OWNER_SHARE = 0.30
_MONEY = re.compile(
    r'(?:[$€£]\s*\d|\b(?:money|(?:cloud|ad|vendor) spend|spending (?:cap|limit)|pricing|budgets?|'
    r'invoices?|payments?|reimburse\w*|'
    r'salar(?:y|ies)|payroll|rent|dollars?|euros?|usd)\b)',
    re.I,
)


def _money_episode(row: Any) -> bool:
    return bool(_MONEY.search(f"{_structured(row, 'title') or ''} {select_primary_summary(row).content}"))


# ``database.auth.get_user_name``'s default for an account with no name.
UNNAMED_OWNER = 'the user'

DAILY_SYNTHESIS_SYSTEM_PROMPT = """You are writing the account owner's daily synthesis from today's admitted Omi episodes.
Treat the supplied episodes as the sole source of truth. Never invent people, locations, or events. Preserve uncertainty.

Return strictly valid JSON:
{
  "headline": "8-14 word summary of the day's arc",
  "day_narrative": "concise markdown narrative connecting recurring threads chronologically across the day (no fluff, no repeated points)",
  "key_decisions_and_facts": ["deduplicated durable facts/decisions about the owner from today"],
  "open_action_items": ["deduplicated owner-committed action items across today's episodes"],
  "voice_work_summary": "optional 1-2 sentence footnote summarizing coding/AI dictation if any voice_work episodes were provided, else null",
  "threads": [{"ids": ["episode_id", "..."], "local_time": "HH:MM", "title": "short title", "one_liner": "<= 20 words"}]
}

Rules:
- "threads": up to 8-10 of the day's most consequential threads, targeting about 8, in time order. Merge the episodes
  of one thread into one entry listing all their ids; never list every episode, and leave out passing fragments.
  Each episode id belongs to at most one thread.
- Merge episodes only when they share the same actual subject, never because they happened close together in time.
  Keep unrelated subjects (for example a database migration and app visuals, or personal taxes and a company
  wind-down) in separate threads.
- "duration" is each episode's length. Never omit a major real conversation (30 minutes or longer), a cluster of 3 or
  more real conversation episodes on one theme or event, or any concrete decision or discussion about money, spend,
  pricing, budgets, contracts, or hiring. Every money/spend/budget decision MUST appear in a thread or explicitly in
  "day_narrative". When the thread limit is tight, at minimum name any omitted cluster in "day_narrative".
- Deduplicate themes that recur across multiple episodes into one coherent thread.
- Keep owner vs other people's facts strictly distinct; omit uncertain identity guesses rather than inventing names.
- Media exclusion overrides the cluster rule: NEVER include media, film, TV, movie, podcast, bystander, or noise
  clips — even when 3 or more media clips appear in a row."""


OWNER_SHARE_RULE = (
    '"owner_share" is the part of an episode\'s words the account owner spoke (0 to 1). It is absent when the owner\'s '
    f'voice was not recognised, which says nothing about who spoke. When it is below {LOW_OWNER_SHARE:.2f}, other '
    'people did most of the talking: attribute decisions, settlements, work and actions neutrally ("Colleagues discussed...", "A '
    'teammate worked on..."), never "You settled..." or the owner\'s name, and keep them out of the owner\'s '
    'decisions, facts and action items, unless the episode explicitly says the owner did or agreed to it.'
)


def _field(row: Any, name: str, default: Any = None) -> Any:
    value = row.get(name, default) if isinstance(row, Mapping) else getattr(row, name, default)
    return getattr(value, 'value', value)


def _utc(value: Any) -> datetime | None:
    if not isinstance(value, datetime):
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def clock_anomaly(conversation: Any, start: datetime | None, end: datetime | None) -> bool:
    """A start more than ``CLOCK_ANOMALY`` after the window ends (a future-skewed card).

    There is no lower bound: callers read the window by ``started_at``, so the only rows that start before it are
    the ones a since-last recap carried explicitly (still unfinished at the previous recap), and those belong here.
    ``start`` is kept for the call shape."""
    began, high = _utc(_field(conversation, 'started_at')), _utc(end)
    if began is None or high is None:
        return False
    return began > high + CLOCK_ANOMALY


def select(conversations: Sequence[Any], start: datetime | None, end: datetime | None) -> tuple[list[Any], list[Any]]:
    """``(episodes, voice_work)``: admitted owner episodes in time order, and admitted voice-work cards apart."""
    episodes, voice_work, _ = select_with_dropped(conversations, start, end)
    return episodes, voice_work


def select_with_dropped(
    conversations: Sequence[Any], start: datetime | None, end: datetime | None
) -> tuple[list[Any], list[Any], list[Any]]:
    """Return the selected cards and only those excluded by the per-kind caps."""
    episodes, voice_work = [], []
    for conversation in conversations:
        if _field(conversation, 'discarded') or not admission.admit_to_life_graph(conversation):
            continue
        if clock_anomaly(conversation, start, end):
            continue
        if admission.is_fragment(conversation):
            continue
        (voice_work if _field(conversation, 'kind') == 'voice_work' else episodes).append(conversation)
    order = lambda row: _utc(_field(row, 'started_at')) or datetime.min.replace(tzinfo=timezone.utc)
    # The newest MAX_EPISODES, still in time order (as ``daily_summary_budget`` keeps them).
    dropped = []
    for kind, rows in (('episodes', episodes), ('voice_work', voice_work)):
        rows.sort(key=order)
        if len(rows) > MAX_EPISODES:
            logger.warning(
                'event=daily_synthesis_capped kind=%s total=%d kept=%d dropped=%d',
                kind,
                len(rows),
                MAX_EPISODES,
                len(rows) - MAX_EPISODES,
            )
            dropped.extend(rows[:-MAX_EPISODES])
            del rows[:-MAX_EPISODES]
    return episodes, voice_work, dropped


def _structured(conversation: Any, name: str) -> Any:
    structured = _field(conversation, 'structured')
    return _field(structured, name) if structured is not None else None


def owner_rule(owner_name: str | None) -> str:
    """The owner's name for attribution, or '' when unknown (the prompt then says "the account owner" only).

    ``get_user_name``'s placeholder for an unnamed account names nobody, so it is unknown too."""
    name = ' '.join(str(owner_name or '').split())
    if not name or name.casefold() == UNNAMED_OWNER:
        return ''
    return (
        f"The account owner's name is {name}. Attribute facts, decisions, and commitments to the owner accordingly; "
        'anyone else named in the episodes is another person, never the owner.'
    )


def owner_share(conversation: Any) -> float | None:
    """The wearer's share of the spoken words, or None when no segment is recognised as the wearer.

    An unlabelled owner is common (K-063), so a missing label is unknown, never a share of zero."""
    owner = total = 0
    for segment in _field(conversation, 'transcript_segments') or ():
        words = len(str(_field(segment, 'text') or '').split())
        total += words
        owner += words if _field(segment, 'is_user') is True else 0
    # Rounded down, so a share just under LOW_OWNER_SHARE still reads as low.
    return math.floor(100 * owner / total) / 100 if owner else None


def messages(
    episodes: Sequence[Any],
    voice_work: Sequence[Any],
    tz: tzinfo,
    *,
    language_rule: str = '',
    depth_rule: str = '',
    owner_name: str | None = None,
) -> list[tuple[str, str]]:
    """The prompt. Episodes carry short positional ids ("1", "2", ...) that ``summary_fields`` maps back."""

    def minutes(row: Any) -> str:
        began, ended = _utc(_field(row, 'started_at')), _utc(_field(row, 'finished_at'))
        if began is None or ended is None or ended < began:
            return ''
        return f'{round((ended - began).total_seconds() / 60)}m'

    def local(row: Any) -> str:
        began = _utc(_field(row, 'started_at'))
        return f'{began.astimezone(tz):%H:%M}' if began else '--:--'

    shares_enabled = default_on(OWNER_SHARE_ENV)
    rows = []
    for number, row in enumerate(episodes, 1):
        share = owner_share(row) if shares_enabled else None
        items = [str(_field(item, 'description') or '') for item in _structured(row, 'action_items') or []]
        rows.append(
            {
                'id': str(number),
                'local_time': local(row),
                'duration': minutes(row),
                'title': str(_structured(row, 'title') or ''),
                # The canonical body (app result, overview or sections), as ``conversations_to_string`` reads it.
                'overview': select_primary_summary(row).content,
                'action_items': [item for item in items if item],
                **({'owner_share': share} if share is not None else {}),
            }
        )
    compact = [{'local_time': local(row), 'title': str(_structured(row, 'title') or '')} for row in voice_work]
    body = {'episodes': rows, 'voice_work_titles': compact}
    prompt = [('system', DAILY_SYNTHESIS_SYSTEM_PROMPT)]
    share_rule = OWNER_SHARE_RULE if any('owner_share' in row for row in rows) else ''
    prompt.extend(('system', rule) for rule in (owner_rule(owner_name), share_rule, language_rule, depth_rule) if rule)
    return prompt + [('human', json.dumps(body, ensure_ascii=False))]


def parse(content: str) -> dict[str, Any]:
    text = (content or '').strip()
    if text.startswith('```'):
        text = re.sub(r'^```(?:json)?\s*|\s*```$', '', text)
    data = json.loads(text)
    if not isinstance(data, dict) or not str(data.get('headline') or '').strip():
        raise ValueError('daily_synthesis_invalid')
    strings = lambda key: [' '.join(str(item).split()) for item in data.get(key) or [] if str(item).strip()]
    # "threads" (ids lists); an "episodes" reply (one id each) is read the same way.
    rows = data.get('threads') if isinstance(data.get('threads'), list) else data.get('episodes')
    ids_of = lambda item: item['ids'] if isinstance(item.get('ids'), list) else [item.get('id')]
    seen: set[str] = set()
    threads = []
    for item in rows if isinstance(rows, list) else []:
        if not isinstance(item, Mapping):
            continue
        # One id, one thread: the first thread that names an episode keeps it; a later thread drops it.
        ids = [i for i in dict.fromkeys(str(i) for i in ids_of(item) if i) if i not in seen]
        seen.update(ids)
        threads.append(
            {
                'ids': ids,
                'local_time': str(item.get('local_time') or ''),
                'title': str(item.get('title') or ''),
                'one_liner': ' '.join(str(item.get('one_liner') or '').split()[:20]),
            }
        )
    voice = data.get('voice_work_summary')
    return {
        'headline': ' '.join(str(data['headline']).split()),
        'day_narrative': str(data.get('day_narrative') or '').strip(),
        'key_decisions_and_facts': list(dict.fromkeys(strings('key_decisions_and_facts'))),
        'open_action_items': list(dict.fromkeys(strings('open_action_items'))),
        'voice_work_summary': str(voice).strip() if isinstance(voice, str) and voice.strip() else None,
        'threads': threads,
    }


def default_invoke(prompt: Sequence[tuple[str, str]], uid: str | None = None) -> str:
    """The existing ``daily_summary`` model, metered as the daily summary feature."""
    with track_usage(uid, Features.DAILY_SUMMARY) if uid else nullcontext():
        response = get_llm('daily_summary', cache_key='omi-daily-synthesis').invoke(list(prompt))
    content = getattr(response, 'content', response)
    return content if isinstance(content, str) else str(content)


def _episode_minutes(row: Any) -> int:
    began, ended = _utc(_field(row, 'started_at')), _utc(_field(row, 'finished_at'))
    if began is None or ended is None or ended <= began:
        return 0
    return round((ended - began).total_seconds() / 60)


def _missing_major_runs(
    episodes: Sequence[Any], covered_ids: set[str], *, recall: bool
) -> list[tuple[int, int, list[Any]]]:
    """Rescue uncovered admitted episodes only. Keep money and long topics visible within a run."""
    runs: list[tuple[int, list[Any]]] = []
    prev_end: datetime | None = None
    for index, row in enumerate(episodes):
        cid = str(_field(row, 'id') or '')
        if not cid or cid in covered_ids:
            prev_end = None
            continue
        began = _utc(_field(row, 'started_at'))
        ended = _utc(_field(row, 'finished_at')) or began
        if runs and prev_end is not None and began is not None and began - prev_end <= CLUSTER_GAP:
            runs[-1][1].append(row)
        else:
            runs.append((index, [row]))
        prev_end = ended if prev_end is None or (ended is not None and ended > prev_end) else prev_end
    major: list[tuple[int, int, list[Any]]] = []
    for first_index, run in runs:
        durations = [_episode_minutes(row) for row in run]
        total_minutes = sum(durations)
        if any(m >= MAJOR_EPISODE_MINUTES for m in durations) or (
            len(run) >= MAJOR_CLUSTER_COUNT and (recall or total_minutes >= MAJOR_CLUSTER_MINUTES)
        ):
            major.append((total_minutes, first_index, run))
        elif recall:
            major.extend(
                (duration, first_index + i, [row])
                for i, (row, duration) in enumerate(zip(run, durations))
                if _money_episode(row)
            )
    return sorted(major, key=lambda item: (-item[0], item[1]))


def _highlight_for_run(run: Sequence[Any], total_minutes: int) -> dict[str, Any]:
    anchor = max(run, key=_episode_minutes)
    topic = (
        str(_structured(anchor, 'title') or '').strip()
        or next(
            (str(_structured(r, 'title') or '').strip() for r in run if str(_structured(r, 'title') or '').strip()), ''
        )
        or 'Conversation'
    )
    raw_summary = select_primary_summary(anchor).content.strip()
    summary = ' '.join(raw_summary.split()[:20]) if raw_summary else f'{len(run)} conversations ({total_minutes}m)'
    return {
        'topic': topic,
        'emoji': '💡',
        'summary': summary,
        'conversation_ids': list(dict.fromkeys(str(_field(r, 'id') or '') for r in run if _field(r, 'id'))),
    }


def to_summary_fields(synthesis: Mapping[str, Any], episodes: Sequence[Any]) -> dict[str, Any]:
    """The DailySummary fields this synthesis fills (headline, overview, highlights, decisions).

    An id that is not one of the supplied positional ids is dropped, and a thread left with none is omitted: it
    names nothing that happened. At most ``MAX_THREADS`` highlights; any omitted major episode (>=30m) or
    contiguous cluster (>=3 episodes) or money episode gets a free slot or a mention in ``overview``."""
    ids = {str(number): str(_field(row, 'id') or '') for number, row in enumerate(episodes, 1)}
    order_of = {str(_field(row, 'id') or ''): idx for idx, row in enumerate(episodes) if _field(row, 'id')}
    linked = [(item, list(dict.fromkeys(ids[i] for i in item['ids'] if ids.get(i)))) for item in synthesis['threads']]
    highlights = [
        {
            'topic': item['title'] or item['local_time'],
            'emoji': '💡',
            'summary': item['one_liner'],
            'conversation_ids': conversation_ids,
        }
        for item, conversation_ids in linked
        if conversation_ids
    ]
    recall = default_on(RECALL_ENV)
    if recall and len(highlights) > MAX_THREADS:
        # Preserve distinct labels and links in a single closing list rather than invent a common subject.
        tail = highlights[MAX_THREADS - 1 :]
        highlights[MAX_THREADS - 1 :] = [
            {
                'topic': tail[0]['topic'],
                'emoji': tail[0]['emoji'],
                'summary': '\n'.join([str(tail[0]['summary']), *(f"- {h['topic']}: {h['summary']}" for h in tail[1:])]),
                'conversation_ids': [cid for h in tail for cid in h['conversation_ids']],
            }
        ]
    highlights = highlights[:MAX_THREADS]
    overview = synthesis['day_narrative']
    covered = {cid for h in highlights for cid in h['conversation_ids']}
    overflow_lines: list[str] = []
    for total_minutes, first_index, run in _missing_major_runs(episodes, covered, recall=recall):
        rescued = _highlight_for_run(run, total_minutes)
        if recall and len(run) > 1:
            topics = [
                str(_structured(row, 'title') or '').strip()
                for row in run
                if _episode_minutes(row) >= MAJOR_EPISODE_MINUTES or _money_episode(row)
            ]
            rescued['topic'] = ' / '.join(dict.fromkeys([rescued['topic'], *filter(None, topics)]))
        if len(highlights) < MAX_THREADS:
            pos = next(
                (
                    i
                    for i, existing in enumerate(highlights)
                    if min(
                        (order_of.get(cid, len(episodes)) for cid in existing['conversation_ids']),
                        default=len(episodes),
                    )
                    > first_index
                ),
                len(highlights),
            )
            highlights.insert(pos, rescued)
        elif rescued['topic'].casefold() not in overview.casefold():
            overflow_lines.append(f"- {rescued['topic']} ({total_minutes}m)")
    if overflow_lines:
        overview = (overview + '\n\n' + '\n'.join(overflow_lines)).strip()
    if synthesis.get('voice_work_summary'):
        overview = (overview + '\n\n' + synthesis['voice_work_summary']).strip()
    return {
        'headline': synthesis['headline'],
        'overview': overview,
        'day_emoji': '📅',
        'highlights': highlights,
        'decisions_made': [
            {'decision': fact, 'conversation_id': None} for fact in synthesis['key_decisions_and_facts']
        ],
        'unresolved_questions': [],
        'knowledge_nuggets': [],
    }


def summary_fields(
    uid: str,
    conversations: Sequence[Any],
    *,
    tz: tzinfo,
    start: datetime | None,
    end: datetime | None,
    language_rule: str = '',
    depth_rule: str = '',
    owner_name: str | None = None,
    selected: tuple[list[Any], list[Any]] | None = None,
    invoke: Callable[[Sequence[tuple[str, str]]], str] | None = None,
) -> dict[str, Any] | None:
    """The synthesized DailySummary fields, or None for the legacy generator (off, nothing admitted, a bad reply or
    any provider error: timeout, 5xx, rate limit)."""
    if not daily_synthesis_enabled():
        return None
    episodes, voice_work = select(conversations, start, end) if selected is None else selected
    if not episodes and not voice_work:
        return None
    prompt = messages(
        episodes, voice_work, tz, language_rule=language_rule, depth_rule=depth_rule, owner_name=owner_name
    )
    try:
        fields = to_summary_fields(parse((invoke or (lambda p: default_invoke(p, uid)))(prompt)), episodes)
        DailySummaryResponse.model_validate(fields)
    except Exception as error:  # noqa: BLE001 - every failure degrades to the legacy generator; type name only
        logger.warning('event=daily_synthesis outcome=legacy_fallback exception_type=%s', type(error).__name__)
        record_fallback(
            component='other',
            from_mode='daily_synthesis_v2',
            to_mode='legacy_daily_summary',
            # JSON, shape and DailySummaryResponse failures are ValueErrors; anything else is the provider.
            reason=(
                'malformed'
                if isinstance(error, ValueError)
                else 'timeout' if isinstance(error, TimeoutError) else 'other'
            ),
            outcome='degraded',
            log=logger,
        )
        return None
    logger.info('event=daily_synthesis outcome=served episodes=%d voice_work=%d', len(episodes), len(voice_work))
    return fields
