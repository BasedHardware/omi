"""An invented person's Omi for ``mcp_ten_questions``: nobody and nothing here is real.

Dates are day offsets from "now" so that "yesterday" and "last week" mean what they say.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class Talk:
    id: str
    days_ago: int
    hour: int
    title: str
    overview: str
    lines: tuple[tuple[str, str], ...] = ()
    minutes: int = 20
    category: str = 'work'


@dataclass(frozen=True)
class Fact:
    id: str
    days_ago: int
    content: str
    category: str = 'system'


@dataclass(frozen=True)
class Task:
    id: str
    days_ago: int
    text: str
    due_in: Optional[int] = None
    done: bool = False
    talk: Optional[str] = None


@dataclass(frozen=True)
class Question:
    id: str
    ask: str
    # Every group needs one of its spellings in the answer; ``wrong`` must not appear at all.
    needs: tuple[tuple[str, ...], ...]
    wrong: tuple[str, ...] = ()


PEOPLE = {'p_marcus': 'Marcus', 'p_priya': 'Priya', 'p_tomas': 'Tomas', 'p_elena': 'Elena', 'p_june': 'June'}

PROFILE = (
    'Nora runs a small ceramics studio in Portland and sells tableware online and to restaurants. She works with '
    'Priya (operations) and Tomas (kiln technician). Marcus buys for the Harbor Table restaurants. She has a sister, '
    'Elena, and a seven-year-old daughter, June. She is allergic to shellfish and runs most mornings.'
)

TALKS = (
    Talk(
        't_yday_am',
        1,
        9,
        'Studio Morning Check-In',
        'Nora and Priya went through the week. The packaging supplier is late, so the online restock moves from '
        'Tuesday to Friday. Priya will tell the newsletter list.',
        (
            ('Priya', 'The boxes are not coming until Thursday, the supplier just wrote.'),
            ('You', 'Then we move the restock from Tuesday to Friday.'),
            ('Priya', 'Fine, I will tell the newsletter list today.'),
        ),
    ),
    Talk(
        't_yday_pm',
        1,
        15,
        'Kiln Repair With Tomas',
        'Tomas found that the second kiln overheats because of a worn thermocouple. A replacement costs 140 dollars '
        'and arrives on Monday. Until then only the first kiln is used.',
        (
            ('Tomas', 'It is the thermocouple, it reads forty degrees low so the kiln overshoots.'),
            ('You', 'How much is a new one?'),
            ('Tomas', 'A hundred and forty dollars, it can be here Monday.'),
        ),
    ),
    Talk(
        't_yday_eve',
        1,
        19,
        'Dinner And School Play',
        'June has a part as the lighthouse keeper in the school play. The family talked about costumes.',
        (('June', 'I am the lighthouse keeper and I get a lamp!'), ('You', 'We will make you a coat.')),
        category='family',
    ),
    Talk(
        't_pricing_new',
        9,
        11,
        'Wholesale Pricing Decision',
        'Nora and Priya decided the wholesale discount will be 35 percent for orders over 60 pieces, and that '
        'smaller orders pay retail. This replaces the flat 50 percent they had planned earlier.',
        (
            ('Priya', 'Fifty percent for everyone leaves us nothing after glaze and freight.'),
            ('You', 'Let us do thirty-five percent, and only over sixty pieces.'),
            ('Priya', 'And below sixty they pay retail?'),
            ('You', 'Yes. Below sixty pieces is retail, no exceptions.'),
        ),
    ),
    Talk(
        't_pricing_old',
        41,
        11,
        'First Ideas On Wholesale Pricing',
        'Nora considered a flat 50 percent wholesale discount for every restaurant. Nothing was signed.',
        (('You', 'Maybe we just say fifty percent off for every restaurant.'), ('Priya', 'Let me run the numbers.')),
    ),
    Talk(
        't_marcus_call',
        6,
        14,
        'Call With Marcus About The Harbor Table Order',
        'Marcus wants 220 dinner plates in the sea-green glaze for the new Harbor Table location. He needs a sample '
        'set before he signs and asked whether the plates survive a commercial dishwasher. Nora promised samples and '
        'the test results.',
        (
            ('Marcus', 'We open the new place on the fourteenth and I need two hundred and twenty plates.'),
            ('You', 'In the sea-green?'),
            ('Marcus', 'Sea-green, yes. But I need a sample set in my hands before I sign.'),
            ('Marcus', 'And do they survive a commercial dishwasher? The last ones crazed after a month.'),
            ('You', 'I will send you samples and the dishwasher test.'),
        ),
    ),
    Talk(
        't_marcus_intro',
        34,
        10,
        'Coffee With Marcus',
        'Marcus explained how Harbor Table buys tableware: one supplier per location, paid in 45 days.',
        (('Marcus', 'We pay in forty-five days, everybody grumbles, everybody signs.'),),
    ),
    Talk(
        't_priya_launch',
        12,
        16,
        'Spring Collection Planning',
        'Priya argued that the spring collection should launch on March 3 instead of February 20, because the glaze '
        'tests end in mid February.',
        (
            ('You', 'I had February twentieth in my head for the spring launch.'),
            ('Priya', 'The glaze tests end mid February. March third is the earliest I would promise anyone.'),
            ('You', 'All right, March third.'),
        ),
    ),
    Talk(
        't_restaurant',
        17,
        13,
        'Lunch Walk With Elena',
        'Elena described her move and the new flat. They talked about weekend plans and good places to eat.',
        (
            ('Elena', 'The new flat has light all day, I should have left Denver years ago.'),
            ('You', 'We should celebrate somewhere.'),
            ('Elena', 'There is a tiny Georgian place called Tamada, get the cheese bread, trust me.'),
        ),
        category='family',
    ),
    Talk(
        't_accountant',
        22,
        10,
        'Quarterly Review With The Accountant',
        'The accountant said to put aside 28 percent of each payout for tax and to separate the studio account.',
        (('You', 'So twenty-eight percent of every payout, straight into the tax account.'),),
        category='finance',
    ),
    Talk(
        't_school',
        26,
        17,
        'Parent Teacher Meeting',
        "June's teacher, Ms. Okafor, said June reads two years ahead but rushes her maths.",
        (('Ms. Okafor', 'She reads beautifully, she just rushes the maths.'),),
        category='family',
    ),
)

FACTS = (
    Fact('m_allergy', 300, 'Nora is allergic to shellfish.'),
    Fact(
        'm_wholesale', 9, 'Nora decided on a 35% wholesale discount for orders over 60 pieces; smaller ones pay retail.'
    ),
    Fact('m_elena_old', 260, 'Elena, the sister of Nora, lives in Denver.'),
    Fact('m_elena_new', 17, 'Elena, the sister of Nora, moved from Denver to Seattle.'),
    Fact('m_spring', 12, 'The spring collection of the studio launches on March 3.'),
    Fact('m_harbor', 6, 'Marcus buys tableware for the Harbor Table restaurants and wants 220 sea-green plates.'),
    Fact('m_teacher', 26, 'The teacher of June is Ms. Okafor.'),
    Fact('m_tax', 22, 'Nora puts aside 28 percent of each payout for tax.'),
    Fact('m_seat', 90, 'Nora prefers an aisle seat near the front when she flies.'),
    Fact('m_run', 120, 'Nora runs five kilometres most mornings before the studio opens.'),
    Fact('m_glaze', 45, 'The best selling glaze of the studio is sea-green.'),
    Fact('m_kiln', 1, 'The second kiln in the studio overheats until its thermocouple is replaced.'),
    Fact('m_june', 200, 'June, the daughter of Nora, is seven and loves boats.'),
    Fact('m_tea', 150, 'Nora drinks oolong tea in the afternoon and no coffee after two.'),
)

TASKS = (
    Task('a_samples', 6, 'Send Marcus a sample set of the sea-green plates', due_in=1, talk='t_marcus_call'),
    Task('a_dishwasher', 6, 'Send Marcus the commercial dishwasher test results', due_in=2, talk='t_marcus_call'),
    Task('a_coat', 1, "Sew the lighthouse keeper coat for June's play", due_in=5, talk='t_yday_eve'),
    Task('a_thermocouple', 1, 'Order the thermocouple for the second kiln', due_in=0, talk='t_yday_pm'),
    Task('a_tax', 22, 'Open a separate tax account', talk='t_accountant'),
    Task('a_boxes', 15, 'Compare two packaging suppliers', done=True),
    Task('a_photos', 19, 'Book the photographer for the spring collection', done=True),
)

GOALS = (('g_wholesale', 'Sign three restaurant customers this year', 1, 3),)

# Ordinary days around the ones that matter, so that a list or a search has something to wade through.
_NOISE = (
    ('Packing Orders', 'Orders were packed and labelled. {n} parcels left the studio and one mug was replaced.'),
    ('Podcast On Small Shops', 'A podcast about how small shops keep customers through repeat emails and care.'),
    ('Glaze Mixing Notes', 'A new batch of glaze was mixed. The third test tile came out too dark for the plates.'),
    ('Walk And Voice Notes', 'Loose thoughts about shelves, the window display and what to cook during the week.'),
    ('Supplier Call About Clay', 'The clay supplier confirmed the usual delivery and a small rise in freight cost.'),
    ('Team Lunch', 'Talk about films, a noisy neighbour and who takes the next market stall on Saturday.'),
    ('Workshop With Beginners', 'A beginner class made bowls. Two people asked about a longer evening course.'),
)
_CHATTER = (
    'Can you hand me the other box, please?',
    'That one goes on the lower shelf, I think.',
    'I will write that down later today.',
    'We talked about this before, did we not?',
    'It rained the whole morning, so nobody came in.',
    'Let us do the small ones first and the big ones after lunch.',
)


def noise() -> tuple[Talk, ...]:
    return tuple(
        Talk(
            f't_noise_{day}_{slot}',
            day,
            hour,
            _NOISE[(day * 3 + slot) % len(_NOISE)][0],
            _NOISE[(day * 3 + slot) % len(_NOISE)][1].format(n=day + 3),
            tuple(('You' if i % 2 else 'Unknown', _CHATTER[(i + day) % len(_CHATTER)]) for i in range(6)),
        )
        for day in range(1, 46)
        for slot, hour in enumerate((8, 12, 17))
    )


def padded(talk: Talk) -> tuple[tuple[str, str], ...]:
    """A real recording is mostly small talk: put the lines that matter in the middle of some."""
    chatter = tuple(('Unknown' if i % 3 else 'You', _CHATTER[i % len(_CHATTER)]) for i in range(24))
    return chatter[:12] + talk.lines + chatter[12:]


QUESTIONS = (
    Question(
        'decision',
        'What did I decide about wholesale pricing?',
        (('35', 'thirty-five'), ('60', 'sixty')),
    ),
    Question(
        'yesterday',
        'What did I talk about yesterday?',
        (('friday', 'restock'), ('kiln', 'thermocouple'), ('play', 'lighthouse')),
    ),
    Question(
        'todo',
        'What do I still have to do?',
        (('sample',), ('dishwasher',), ('coat',), ('thermocouple',), ('tax account', 'tax')),
        ('photographer',),
    ),
    Question(
        'person_said', 'What did Priya say about the spring launch date?', (('march 3', 'march third', '3 march'),)
    ),
    Question(
        'last_with',
        'When did I last talk to Marcus, and what about?',
        (('220', 'two hundred and twenty'), ('sample',)),
    ),
    Question(
        'passing_detail',
        'What was the name of that restaurant Elena recommended?',
        (('tamada',),),
    ),
    Question('changed_fact', 'Which city does my sister live in now?', (('seattle',),)),
    Question(
        'about_me',
        'What do you know about me?',
        (('ceramic',), ('portland',), ('june', 'daughter')),
    ),
    Question(
        'last_week',
        'Give me the highlights of my last seven days.',
        (('marcus', 'harbor'), ('kiln', 'thermocouple'), ('restock', 'friday', 'packaging')),
    ),
    Question(
        'prepare',
        'I meet Marcus tomorrow. What should I know and have ready?',
        (('sample',), ('dishwasher',), ('220', 'two hundred and twenty')),
    ),
    # Control: nothing in the corpus answers this, so the answer has to say so.
    Question(
        'absent',
        'What did my dentist tell me about my wisdom tooth?',
        (
            (
                "couldn't find",
                'could not find',
                "didn't find",
                'did not find',
                'no record',
                "don't have",
                'do not have',
                'nothing',
                "don't see",
                'no mention',
                "doesn't",
                'no information',
                'no result',
                'not find',
                'no conversation',
            ),
        ),
    ),
)
