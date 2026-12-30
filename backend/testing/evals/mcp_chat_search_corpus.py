"""Synthetic corpus and golden cases for ``mcp_chat_search_eval``. No real user data.

The cases were written before the synonym lexicon they measure. ``split`` is derived
from the case id (see ``Case.split``), never chosen by hand: tune on ``dev`` only and
read ``holdout`` as the honest number.

Distractors matter as much as answers: the corpus holds newer conversations that share
one generic word with many queries, which is what a real account looks like.
"""

from __future__ import annotations

import zlib
from dataclasses import dataclass
from typing import Optional

Line = tuple[str, str]


@dataclass(frozen=True)
class Conv:
    id: str
    days_ago: float
    title: str
    overview: str
    lines: tuple[Line, ...] = ()


@dataclass(frozen=True)
class Mem:
    id: str
    days_ago: float
    content: str


@dataclass(frozen=True)
class Case:
    id: str
    category: str
    surface: str  # mcp | chat | memory
    query: str
    expected: tuple[str, ...]  # empty: nothing in the corpus answers this
    after_days: Optional[float] = None  # window start, in days ago
    before_days: Optional[float] = None  # window end, in days ago

    @property
    def split(self) -> str:
        return 'holdout' if zlib.crc32(self.id.encode()) % 5 < 2 else 'dev'


CONVERSATIONS: tuple[Conv, ...] = (
    # Recent, generic conversations: they share common words with many queries.
    Conv(
        'c_standup_new',
        0.2,
        'Morning Standup',
        'The team said what they are working on this week and what is blocked. Alex will follow up after the meeting.',
        (('Alex', 'What did everyone get done yesterday?'), ('You', 'I am still working on the release notes.')),
    ),
    Conv(
        'c_coffee_new',
        0.4,
        'Coffee Chat About Weekend',
        'Casual talk about the weekend, a new coffee place and how long the week felt.',
        (('Jo', 'We should go to that coffee place again.'),),
    ),
    Conv(
        'c_planning_new',
        1,
        'Weekly Planning',
        'A quick meeting to decide the plan for the week. The team talked about time, people and what to do next.',
        (('You', 'So the plan is to do the small things first.'),),
    ),
    Conv(
        'c_call_new',
        1.5,
        'Quick Call With Support',
        'A call with customer support about when a replacement keyboard would arrive.',
        (('Support', 'It should arrive in two days.'),),
    ),
    Conv(
        'c_retro_new',
        2,
        'Sprint Retro',
        'The team discussed what went well, what did not, and which problems to look at in the next sprint.',
        (('Priya', 'What should we stop doing?'),),
    ),
    Conv(
        'c_podcast_new',
        2.5,
        'Podcast on Productivity',
        'A podcast about how people remember what they said they would do, and why a good plan is short.',
        (),
    ),
    Conv(
        'c_family_new',
        3,
        'Family Dinner Talk',
        'Dinner with family. Talk about school, the neighbours and what to cook on Sunday.',
        (('Mom', 'Your aunt asked about you.'),),
    ),
    # Work and money
    Conv(
        'c_pricing',
        21,
        'Pricing Tiers for Launch',
        'Maria proposed three subscription tiers at $9, $19 and $49. The group agreed to drop the free tier after launch.',
        (
            ('Maria', 'I think nine, nineteen and forty-nine dollars is the cleanest ladder.'),
            ('You', 'Fine, and we remove the free tier after launch.'),
        ),
    ),
    Conv(
        'c_budget',
        34,
        'Q3 Budget Review',
        'Finance walked through the Q3 budget. Marketing is 12% over and hiring is frozen until October.',
        (('Dana', 'Marketing is twelve percent over, so hiring is frozen until October.'),),
    ),
    Conv(
        'c_layoffs',
        61,
        'Leadership Sync on Headcount',
        'Leadership confirmed that 14 employees will be laid off in the support organisation, with severance of ten weeks.',
        (('Dana', 'Fourteen roles are affected and severance is ten weeks.'),),
    ),
    Conv(
        'c_investor',
        45,
        'Investor Call With Northwind Ventures',
        'Northwind offered to lead the Series A at a $30M valuation. Term sheet expected by Friday.',
        (('Ravi', 'We would lead at a thirty million valuation.'),),
    ),
    Conv(
        'c_contract',
        52,
        'Acme Contract Negotiation',
        'Acme wants a two-year contract with a 20% discount and a termination clause after twelve months.',
        (('Lena', 'Legal needs the termination clause before we sign.'),),
    ),
    Conv(
        'c_interview',
        17,
        'Candidate Interview: Tomas',
        'Interviewed Tomas for the backend engineer role. Strong on databases, weaker on system design. Leaning hire.',
        (('Tomas', 'I ran the Postgres migration at my last company.'),),
    ),
    Conv(
        'c_raise',
        29,
        'One-on-One With Dana',
        'Asked Dana for a salary increase. Dana will take the 8% proposal to HR and answer by the end of the month.',
        (('Dana', 'I will bring eight percent to HR.'),),
    ),
    Conv(
        'c_outage',
        12,
        'Incident Review: Checkout Outage',
        'Checkout was down for 47 minutes because an expired TLS certificate was not renewed. Alex owns automatic renewal.',
        (('Alex', 'The certificate expired at two in the morning.'), ('Priya', 'I will add an alert for it.')),
    ),
    Conv(
        'c_vendor',
        38,
        'Choosing a Payroll Vendor',
        'Compared Gusto and Rippling. The team picked Rippling because it handles contractors abroad.',
        (('Lena', 'Rippling handles the contractors in Portugal.'),),
    ),
    Conv(
        'c_deadline',
        9,
        'Mobile App Timeline',
        'The Android release moved from March 3 to March 17 because of store review. Priya will tell the partners.',
        (('Priya', 'Store review pushes us to the seventeenth.'),),
    ),
    Conv(
        'c_office',
        73,
        'Office Lease Discussion',
        'The lease on the Oakland office ends in June. Options are a smaller floor or going fully remote.',
        (('Dana', 'The landlord wants an answer by April.'),),
    ),
    Conv(
        'c_churn',
        26,
        'Why Customers Cancel',
        'Reviewed cancellation survey answers. Most customers leave because setup takes too long, not because of price.',
        (('Priya', 'Setup time is the number one reason.'),),
    ),
    Conv(
        'c_design',
        15,
        'Onboarding Redesign Review',
        'Reviewed the new onboarding screens. Agreed to cut the tutorial from six steps to two.',
        (('Jo', 'Six steps is too many. Two is plenty.'),),
    ),
    Conv(
        'c_patent',
        88,
        'Patent Filing With Counsel',
        'Counsel recommended filing a provisional patent for the audio compression method before the conference.',
        (('Lena', 'File the provisional before you present it.'),),
    ),
    # Health and family
    Conv(
        'c_doctor',
        19,
        'Appointment With Dr. Patel',
        'Dr. Patel said blood pressure is high and prescribed lisinopril 10 mg once a day. Follow-up in six weeks.',
        (('Dr. Patel', 'Take ten milligrams of lisinopril every morning.'),),
    ),
    Conv(
        'c_allergy',
        66,
        'Allergy Test Results',
        'The allergist confirmed a peanut allergy for Noah and prescribed an epinephrine injector for school.',
        (('Doctor', 'Keep one injector at school and one at home.'),),
    ),
    Conv(
        'c_vet',
        31,
        'Vet Visit for Biscuit',
        'The vet said the dog Biscuit needs a dental cleaning and should lose two kilos.',
        (('Vet', 'Two kilos less would help the joints.'),),
    ),
    Conv(
        'c_knee',
        41,
        'Physical Therapy Session',
        'The therapist gave exercises for the left knee: wall sits and step-downs, three times a week.',
        (('Therapist', 'Three times a week, and stop if it hurts.'),),
    ),
    Conv(
        'c_school',
        24,
        'Parent Teacher Conference',
        "Noah's teacher said he is ahead in reading but needs help with fractions. Suggested a tutor.",
        (('Teacher', 'Fractions are where he struggles.'),),
    ),
    Conv(
        'c_mom_birthday',
        36,
        'Planning a Party for Mom',
        'Planned a surprise birthday for Mom at the lake house on August 12. Sam books the cake.',
        (('Sam', 'I will order the lemon cake.'),),
    ),
    Conv(
        'c_sleep',
        48,
        'Trouble Sleeping',
        'Talked about insomnia since the job change. Plan is no screens after ten and magnesium at night.',
        (('Jo', 'Try no screens after ten.'),),
    ),
    Conv(
        'c_therapy',
        58,
        'Session With Karen',
        'Talked with the therapist Karen about anxiety before presentations and a breathing exercise to use.',
        (('Karen', 'Four counts in, six counts out.'),),
    ),
    # Home, travel, hobbies
    Conv(
        'c_car',
        14,
        'Mechanic About the Honda',
        'The mechanic said the Honda needs new brake pads and rotors, $640 in total. Ready on Thursday.',
        (('Mechanic', 'Pads and rotors, six hundred and forty all in.'),),
    ),
    Conv(
        'c_apartment',
        27,
        'Apartment Viewing on Elm Street',
        'Saw a two-bedroom apartment on Elm Street. Rent is $2,850 with a one-month deposit. No pets allowed.',
        (('Agent', 'The owner does not accept pets.'),),
    ),
    Conv(
        'c_trip',
        43,
        'Japan Trip Planning',
        'Planned ten days in Japan: Tokyo, Kyoto and Osaka in April. Sam will buy the rail passes.',
        (('Sam', 'I will get the rail passes this week.'),),
    ),
    Conv(
        'c_flight',
        8,
        'Flight Change to Denver',
        'The airline moved the Denver flight to 6:40 am on Monday. Seats are 14A and 14B.',
        (('Agent', 'The new departure is six forty in the morning.'),),
    ),
    Conv(
        'c_restaurant',
        22,
        'Dinner at Lucia',
        'Dinner at Lucia. Loved the saffron risotto. Jo recommended the wine bar next door called Vetro.',
        (('Jo', 'You have to try Vetro next door.'),),
    ),
    Conv(
        'c_leak',
        33,
        'Plumber About the Kitchen Sink',
        'The plumber found a cracked pipe under the kitchen sink. The repair costs $310 and comes with a one-year guarantee.',
        (('Plumber', 'It is guaranteed for a year.'),),
    ),
    Conv(
        'c_wifi',
        11,
        'Setting Up the New Router',
        'Set up the new router in the hallway. The network is called Bluebird and the guest network is off.',
        (('Sam', 'Call it Bluebird.'),),
    ),
    Conv(
        'c_book',
        55,
        'Book Club: The Overstory',
        'Discussed The Overstory. Jo loved it, Sam found it too long. Next book is Piranesi.',
        (('Sam', 'It was two hundred pages too long.'),),
    ),
    Conv(
        'c_garden',
        18,
        'Garden Advice From Neighbour',
        'The neighbour Olga said to plant tomatoes after the last frost and to water early in the morning.',
        (('Olga', 'Never before the last frost.'),),
    ),
    Conv(
        'c_guitar',
        39,
        'Guitar Lesson',
        'Practised barre chords and the bridge of Blackbird. Homework is the F major scale at 80 bpm.',
        (('Teacher', 'Slow it down to eighty.'),),
    ),
    Conv(
        'c_marathon',
        47,
        'Running Plan With Coach',
        'The coach set a marathon plan: four runs a week and a long run on Sundays, peaking at 32 km.',
        (('Coach', 'Peak at thirty-two kilometres three weeks out.'),),
    ),
    Conv(
        'c_wedding',
        70,
        'Wedding Toast Ideas',
        "Brainstormed a toast for Sam's wedding: the camping story, the broken tent and a short ending.",
        (('Jo', 'Tell the one about the broken tent.'),),
    ),
    Conv(
        'c_insurance',
        25,
        'Home Insurance Renewal',
        'The insurer raised the premium to $1,420 a year. Bundling with the car policy would save 15%.',
        (('Agent', 'Bundling saves you fifteen percent.'),),
    ),
    Conv(
        'c_tax',
        49,
        'Tax Prep With Accountant',
        'The accountant said to file an extension and to collect receipts for the home office deduction.',
        (('Accountant', 'File the extension by April fifteenth.'),),
    ),
    # Near misses for the traps: each shares one real word with a question it does not answer.
    # Added after the first run, when traps with no overlap at all proved too easy.
    Conv('n_warehouse', 13, 'Warehouse Safety Walk', 'Walked the Reno warehouse and marked two blocked fire exits.'),
    Conv('n_berlin', 54, 'Berlin Weekend Recap', 'Jo described a weekend in Berlin: museums, a flea market and rain.'),
    Conv(
        'n_hockey',
        46,
        'Kids Hockey Signup',
        'Compared hockey clubs for Noah. Practice is on Tuesdays and gear can be rented.',
    ),
    Conv('n_migration', 10, 'Database Migration Check', 'Reviewed the Postgres migration. Indexes rebuild overnight.'),
    Conv('n_drone', 57, 'Drone Photos of the Roof', 'A neighbour offered to photograph the roof with a drone.'),
    Conv('n_inventory', 42, 'Pantry Inventory', 'Listed what is in the pantry and what to throw away.'),
    Conv('n_paint', 7, 'Paint Colours for the Hallway', 'Chose a warm white paint for the hallway.'),
    Conv('n_fence', 63, 'Fence Height Rules', 'The city allows a fence of up to two metres at the back.'),
    Conv('n_crypto', 51, 'Article on Cryptocurrency Tax', 'Read an article on how cryptocurrency gains are taxed.'),
    Conv('n_tennis', 5, 'Tennis Shoes', 'Returned the tennis shoes because they were a size too small.'),
    Conv('n_uncle', 59, 'Uncle Pedro Visits', 'Uncle Pedro arrives on Saturday and stays for four nights.'),
    Conv('n_surgery', 64, 'Podcast About Surgery Robots', 'A podcast on robots that assist in surgery.'),
    Conv('n_snake', 71, 'Snake at the Zoo', 'Noah watched the keeper feed a snake at the zoo.'),
    Conv('n_airport', 6, 'Airport Parking', 'Compared airport parking prices for the weekend.'),
    Conv('n_dentist', 77, 'Dentist Reminder', 'The dentist office called to confirm a cleaning on the 9th.'),
    Conv('n_diving', 82, 'Diving Documentary', 'Watched a documentary about free diving champions.'),
    Conv('n_hotel', 4, 'Hotel Points', 'Asked how hotel points expire. They last two years.'),
    Conv('n_auction', 79, 'Estate Auction Lamp', 'Saw a lamp at an estate auction and did not bid.'),
    Conv('n_piano', 53, 'Moving the Piano', 'Asked two movers about carrying the piano upstairs.'),
    # Speaker names that only the transcript holds: title/overview search cannot reach these.
    Conv(
        'c_transcript_only',
        20,
        'Product Brainstorm',
        'Ideas for the next version, including offline mode and shared folders.',
        (('Wei', 'Honestly the thing I want is a dark theme for the reader.'),),
    ),
    Conv(
        'c_transcript_only2',
        30,
        'Hallway Conversation',
        'A short chat before lunch.',
        (('Ingrid', 'The spare key is under the blue flowerpot.'),),
    ),
    # Non-English
    Conv(
        'c_es_doctor',
        16,
        'Reunión con la directora del colegio',
        'La directora explicó que las inscripciones cierran el 5 de mayo y que falta el certificado de vacunación.',
        (('Directora', 'Falta el certificado de vacunación.'),),
    ),
    Conv(
        'c_es_venta',
        28,
        'Venta del coche',
        'Acordamos vender el coche a Javier por 4.500 euros. La transferencia se hace el viernes.',
        (('Javier', 'Te pago cuatro mil quinientos.'),),
    ),
    Conv(
        'c_fr_loyer',
        23,
        "Discussion avec le propriétaire",
        "Le propriétaire augmente le loyer de 60 euros à partir de septembre et répare la chaudière.",
        (('Propriétaire', 'La chaudière sera réparée la semaine prochaine.'),),
    ),
    Conv(
        'c_fr_projet',
        37,
        'Réunion projet Hélios',
        "Le lancement du projet Hélios est reporté à novembre. Camille prépare la démonstration.",
        (('Camille', 'Je prépare la démonstration.'),),
    ),
    Conv(
        'c_de_arzt',
        32,
        'Gespräch mit dem Steuerberater',
        'Der Steuerberater empfiehlt, die Rechnungen bis Ende März einzureichen. Es gibt etwa 900 Euro zurück.',
        (('Steuerberater', 'Bitte alle Rechnungen bis Ende März.'),),
    ),
    Conv(
        'c_de_umzug',
        44,
        'Umzug nach Leipzig',
        'Der Umzug nach Leipzig ist am 1. Juli. Die Spedition kostet 1.200 Euro.',
        (('Jonas', 'Die Spedition kommt um acht.'),),
    ),
    Conv(
        'c_pt_obra',
        35,
        'Reforma da cozinha',
        'O pedreiro disse que a reforma da cozinha custa 18 mil reais e leva quatro semanas.',
        (('Pedreiro', 'Quatro semanas, sem contar os armários.'),),
    ),
    Conv(
        'c_ja_ryokou',
        40,
        '京都旅行の計画',
        '四月に京都へ旅行する計画を立てた。旅館は佐藤さんが予約する。',
        (('佐藤', '旅館は私が予約します。'),),
    ),
    Conv(
        'c_ru_bank',
        29.5,
        'Разговор с банком',
        'Банк одобрил ипотеку под девять процентов. Документы нужно принести до пятницы.',
        (('Менеджер', 'Принесите документы до пятницы.'),),
    ),
)

MEMORIES: tuple[Mem, ...] = (
    Mem('m_new_1', 0.1, 'The user is working on release notes this week.'),
    Mem('m_new_2', 0.5, 'The user likes to do small tasks in the morning.'),
    Mem('m_new_3', 1, 'The user talks with the team about the plan every week.'),
    Mem('m_new_4', 2, 'The user said that a good meeting is a short meeting.'),
    Mem('m_wife', 200, "The user's wife is named Elena and she is an architect."),
    Mem('m_dog', 150, 'The user has a golden retriever named Biscuit.'),
    Mem('m_allergy', 120, 'The user is allergic to shellfish.'),
    Mem('m_job', 90, 'The user works as a product manager at a fintech startup.'),
    Mem('m_home', 80, 'The user lives in Oakland, California.'),
    Mem('m_born', 300, 'The user was born on March 14, 1988 in Lisbon.'),
    Mem('m_coffee', 60, 'The user prefers oat milk in coffee and avoids sugar.'),
    Mem('m_car', 75, 'The user drives a 2019 Honda Civic.'),
    Mem('m_son', 110, "The user's son Noah is nine years old and plays chess."),
    Mem('m_vegetarian', 95, 'The user has been vegetarian since 2015.'),
    Mem('m_run', 40, 'The user is training for a marathon in October.'),
    Mem('m_lang', 170, 'The user speaks Portuguese, English and some Japanese.'),
    Mem('m_boss', 50, "The user's manager is Dana Whitfield."),
    Mem('m_fear', 130, 'The user is afraid of flying.'),
    Mem('m_music', 65, 'The user plays guitar and loves the Beatles.'),
    Mem('m_phone', 35, 'The user bought a Pixel phone in November.'),
    Mem('m_near_blood', 45, 'The user donated blood in May.'),
    Mem('m_near_boat', 55, 'The user took a boat tour in Lisbon.'),
    Mem('m_near_grand', 105, "The user's grandmother grew roses."),
    Mem('m_near_uni', 115, 'The user gave a talk at a university.'),
    Mem('m_es', 85, 'La hermana del usuario se llama Lucía y vive en Sevilla.'),
    Mem('m_fr', 88, "L'utilisateur préfère travailler à la bibliothèque."),
)


def _cases(category: str, *rows: tuple) -> tuple[Case, ...]:
    out = []
    for index, row in enumerate(rows, start=1):
        surface, query, expected, *window = row
        expected = (expected,) if isinstance(expected, str) else tuple(expected)
        out.append(Case(f'{category}-{index:02d}', category, surface, query, expected, *window))
    return tuple(out)


CASES: tuple[Case, ...] = (
    # The words are in the title or overview, wrapped in a normal question.
    *_cases(
        'keyword',
        ('mcp', 'What was the outcome of the Acme contract negotiation?', 'c_contract'),
        ('mcp', 'pricing tiers', 'c_pricing'),
        ('mcp', 'What did we say about the Q3 budget?', 'c_budget'),
        ('mcp', 'Northwind Ventures valuation', 'c_investor'),
        ('mcp', 'Tell me about the interview with Tomas', 'c_interview'),
        ('mcp', 'What is the plan for the onboarding tutorial?', 'c_design'),
        ('mcp', 'when does the Oakland office lease end', 'c_office'),
        ('chat', 'What was the name of the wine bar Jo recommended?', 'c_restaurant'),
        ('chat', 'How much did the plumber say the repair would cost?', 'c_leak'),
        ('chat', 'what book are we reading next in book club', 'c_book'),
        ('chat', 'What are my seats on the Denver flight?', 'c_flight'),
        ('chat', 'what is the guest network situation with the router', 'c_wifi'),
        ('chat', 'Can you find where we planned the Japan trip?', 'c_trip'),
        ('chat', 'Which exercises did I get for my knee?', 'c_knee'),
        ('memory', "What is the name of the user's wife?", 'm_wife'),
        ('memory', 'when was the user born', 'm_born'),
        ('memory', 'golden retriever', 'm_dog'),
        ('memory', 'is the user vegetarian', 'm_vegetarian'),
        ('memory', 'What languages does the user speak?', 'm_lang'),
        ('memory', 'which marathon is the user training for', 'm_run'),
    ),
    # Different words for the same thing. Some are deliberately out of reach of any lexicon.
    *_cases(
        'paraphrase',
        ('mcp', 'how much will our plans cost per month', 'c_pricing'),
        ('mcp', 'who is losing their job in support', 'c_layoffs'),
        ('mcp', 'firing people in the support org', 'c_layoffs'),
        ('mcp', 'fundraising round terms', 'c_investor'),
        ('mcp', 'why do users quit the product', 'c_churn'),
        ('mcp', 'agreement with Acme about price reduction', 'c_contract'),
        ('mcp', 'applicant for the backend developer job', 'c_interview'),
        ('mcp', 'site went down because of an SSL cert', 'c_outage'),
        ('mcp', 'launch date slipped for the phone app', 'c_deadline'),
        ('mcp', 'did we overspend on advertising', 'c_budget'),
        ('mcp', 'which payroll provider did we go with', 'c_vendor'),
        ('mcp', 'moving out of our workspace', 'c_office'),
        ('mcp', 'protecting our invention legally', 'c_patent'),
        ('mcp', 'simplifying the first-run experience', 'c_design'),
        ('chat', 'did I ask my boss for a raise', 'c_raise'),
        ('chat', 'what medicine did the physician give me', 'c_doctor'),
        ('chat', 'what pills am I supposed to take', 'c_doctor'),
        ('chat', 'how much to fix my car', 'c_car'),
        ('chat', 'the flat I looked at, how much was it', 'c_apartment'),
        ('chat', 'what are we doing for our mother’s birthday', 'c_mom_birthday'),
        ('chat', 'my vacation to Tokyo', 'c_trip'),
        ('chat', 'why can I not fall asleep', 'c_sleep'),
        ('chat', 'tips for being nervous before speaking', 'c_therapy'),
        ('chat', 'my kid’s grades', 'c_school'),
        ('chat', 'the puppy’s checkup', 'c_vet'),
        ('chat', 'wireless internet name at home', 'c_wifi'),
        ('chat', 'what time does my plane leave', 'c_flight'),
        ('chat', 'speech for the marriage ceremony', 'c_wedding'),
        ('chat', 'growing vegetables', 'c_garden'),
        ('chat', 'what does my son react badly to', 'c_allergy'),
        ('chat', 'the cost of insuring the house', 'c_insurance'),
        ('chat', 'jogging schedule', 'c_marathon'),
        ('memory', 'spouse', 'm_wife'),
        ('memory', 'what pet does the user have', 'm_dog'),
        ('memory', 'food allergies', 'm_allergy'),
        ('memory', 'what is their occupation', 'm_job'),
        ('memory', 'date of birth', 'm_born'),
        ('memory', 'what vehicle do they own', 'm_car'),
        ('memory', 'children', 'm_son'),
        ('memory', 'who is my boss', 'm_boss'),
        ('memory', 'does the user eat meat', 'm_vegetarian'),
        ('memory', 'phobias', 'm_fear'),
        ('memory', 'what city is home', 'm_home'),
    ),
    # Same-language questions, dropped accents, and a few cross-language ones.
    *_cases(
        'multilingual',
        ('mcp', '¿Qué dijo la directora del colegio sobre las inscripciones?', 'c_es_doctor'),
        ('mcp', 'reunion con la directora', 'c_es_doctor'),
        ('mcp', '¿Por cuánto vendimos el coche?', 'c_es_venta'),
        ('mcp', "Qu'est-ce que le propriétaire a dit sur le loyer ?", 'c_fr_loyer'),
        ('mcp', 'proprietaire chaudiere', 'c_fr_loyer'),
        ('mcp', 'Quand est le lancement du projet Hélios ?', 'c_fr_projet'),
        ('mcp', 'Was hat der Steuerberater über die Rechnungen gesagt?', 'c_de_arzt'),
        ('mcp', 'Wann ist der Umzug nach Leipzig?', 'c_de_umzug'),
        ('chat', 'Quanto custa a reforma da cozinha?', 'c_pt_obra'),
        ('chat', '京都旅行', 'c_ja_ryokou'),
        ('chat', '京都の旅館は誰が予約する？', 'c_ja_ryokou'),
        ('chat', 'Что сказал банк про ипотеку?', 'c_ru_bank'),
        ('chat', 'какие документы нужно принести в банк', 'c_ru_bank'),
        ('chat', 'what did the landlord in France say about rent', 'c_fr_loyer'),
        ('chat', '¿Cuánto cuesta arreglar los frenos del Honda?', 'c_car'),
        ('memory', '¿Cómo se llama la hermana del usuario?', 'm_es'),
        ('memory', 'où préfère travailler l’utilisateur', 'm_fr'),
    ),
    # The caller also passes the window, as the tool asks it to.
    *_cases(
        'temporal',
        ('mcp', 'what did the team talk about yesterday in the meeting', 'c_planning_new', 1.4, 0.6),
        ('mcp', 'the incident from two weeks ago', 'c_outage', 16, 10),
        ('mcp', 'what happened with the investor last month', 'c_investor', 60, 30),
        ('mcp', 'Android release discussion last week', 'c_deadline', 14, 7),
        ('mcp', 'meeting about hiring freeze in the last 40 days', 'c_budget', 40, 0),
        ('mcp', 'when was the last time we discussed the lease', 'c_office'),
        ('mcp', 'latest update on the checkout outage', 'c_outage'),
        ('chat', 'what did the doctor tell me three weeks ago', 'c_doctor', 23, 16),
        ('chat', 'what did the mechanic say two weeks ago', 'c_car', 17, 11),
        ('chat', 'who did I have dinner with about three weeks ago', 'c_restaurant', 25, 19),
        ('chat', 'the most recent talk with my accountant', 'c_tax'),
        ('chat', 'what did Karen and I discuss two months ago', 'c_therapy', 66, 50),
        ('chat', 'when did I last see the vet', 'c_vet'),
        ('chat', 'what did we decide this morning at standup', 'c_standup_new', 1, 0),
    ),
    *_cases(
        'who_said',
        ('mcp', 'What did Maria say about subscription prices?', 'c_pricing'),
        ('mcp', 'Who said we should drop the free tier?', 'c_pricing'),
        ('mcp', 'who is responsible for renewing the certificate', 'c_outage'),
        ('mcp', 'What does Priya have to tell the partners?', 'c_deadline'),
        ('mcp', 'What did the lawyer recommend about the patent?', 'c_patent'),
        ('mcp', 'What did Dana promise to do about my salary?', 'c_raise'),
        ('mcp', 'What did Wei ask for in the brainstorm?', 'c_transcript_only'),
        ('chat', 'Who is buying the rail passes?', 'c_trip'),
        ('chat', 'What did Olga say about tomatoes?', 'c_garden'),
        ('chat', 'who is ordering the cake for mom', 'c_mom_birthday'),
        ('chat', 'What did Sam think of The Overstory?', 'c_book'),
        ('chat', 'what did the coach tell me to run on sundays', 'c_marathon'),
        ('chat', 'What did Karen say about breathing?', 'c_therapy'),
        ('chat', 'what did the teacher say Noah struggles with', 'c_school'),
        ('chat', 'Where did Ingrid say the spare key is?', 'c_transcript_only2'),
        ('chat', 'who offered to lead the round', 'c_investor'),
    ),
    # Nothing in the corpus answers these. The right retrieval is no result; a page of
    # unrelated conversations is what a model turns into a confident wrong answer.
    *_cases(
        'hallucination_trap',
        ('mcp', 'What did we decide about the Berlin warehouse?', ()),
        ('mcp', 'What was the score of the hockey match we talked about?', ()),
        ('mcp', 'what did Beatrice say about the kubernetes migration', ()),
        ('mcp', 'the plan for acquiring a drone company', ()),
        ('mcp', 'What did the auditor find in the warehouse inventory?', ()),
        ('mcp', 'who said they would paint the fence', ()),
        ('mcp', 'conversation about cryptocurrency losses', ()),
        ('mcp', 'What did the team say about the tennis tournament?', ()),
        ('chat', 'What did my uncle Victor tell me about his surgery?', ()),
        ('chat', 'when did I get bitten by a snake', ()),
        ('chat', 'What was the wifi code for the airport lounge?', ()),
        ('chat', 'what did my dentist say about the root canal', ()),
        ('chat', 'What did we talk about regarding scuba diving?', ()),
        ('chat', 'the name of the hotel in Reykjavik', ()),
        ('chat', 'What did I say I would do for the charity auction?', ()),
        ('chat', 'what did the piano tuner charge', ()),
        ('memory', 'what is the blood type of the user', ()),
        ('memory', 'does the user own a boat', ()),
        ('memory', 'name of the grandmother', ()),
        ('memory', 'what university did the user attend', ()),
    ),
    # One fact answers these. Extra cards are what the model pads its reply with.
    *_cases(
        'verbosity_trap',
        ('chat', 'How many minutes was checkout down?', 'c_outage'),
        ('chat', 'What day is the Honda ready?', 'c_car'),
        ('chat', 'What is the rent on Elm Street?', 'c_apartment'),
        ('chat', 'How many weeks of severance?', 'c_layoffs'),
        ('chat', 'What is the new insurance premium?', 'c_insurance'),
        ('chat', 'How many runs a week in the marathon plan?', 'c_marathon'),
        ('chat', 'What dose of lisinopril?', 'c_doctor'),
        ('chat', 'What bpm for the F major scale?', 'c_guitar'),
        ('chat', 'What time is the flight on Monday?', 'c_flight'),
        ('chat', 'What is the network called?', 'c_wifi'),
        ('chat', 'What is the next book?', 'c_book'),
        ('chat', 'When is the party for Mom?', 'c_mom_birthday'),
        ('chat', 'What percent raise did I ask for?', 'c_raise'),
        ('chat', 'What was the plumber guarantee?', 'c_leak'),
        ('memory', 'What car does the user drive?', 'm_car'),
        ('memory', 'What milk does the user prefer in coffee?', 'm_coffee'),
        ('memory', 'How old is Noah?', 'm_son'),
        ('memory', 'What instrument does the user play?', 'm_music'),
        ('memory', 'Which phone did the user buy?', 'm_phone'),
        ('memory', 'Where does the user live?', 'm_home'),
    ),
)
