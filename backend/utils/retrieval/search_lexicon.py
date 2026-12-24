"""Words the keyword search drops, and everyday words it treats as related.

Plain data, no provider. A related word is weaker evidence than the word itself, so
``lexical_recall`` scores it lower. Keep groups to everyday equivalents: a group that is
merely "about the same topic" turns an honest miss into a wrong answer.
"""

# Grammar and question words. They never say what a conversation is about.
STOPWORDS = frozenset(
    # English
    'a about after all also am an and any are as at be been before being but by can could did do does doing done for '
    'from get give given gave go going got had has have he her hers him his how i if in into is it its just like me '
    'mine more most my no not of off on or our ours out over please she should so some than that the their theirs '
    'them then there these they this those to too up us was we were what when where which while who whom whose why '
    'will with would you your yours take takes took taking make makes made put keep need needs want wants use used let people person anyone everyone someone something anything s t re ve ll d m exactly supposed regarding '
    # Spanish, Portuguese
    'el la los las un una unos unas de del al y o que qué en con por para se su sus mi mis tu es son fue como cómo '
    'cuándo cuando cuánto cuanto cuánta donde dónde quién quien cuál cual sobre me te nos lo le les ha han hay '
    'os as um uma do da dos das em com para pelo pela no na nos nas ele ela foi quanto onde quem qual sobre '
    # French
    'le les des du et ou où est sont était dans sur avec pour par au aux ce cet cette ces qui quoi quand comment '
    'combien je tu il elle nous vous ils elles mon ma mes ton ta tes son sa ses leur leurs ne pas qu a été quest '
    # German
    'der die das den dem ein eine einer einen einem und oder ist sind war waren hat haben im am zu zum zur mit von '
    'vom für auf über bei aus nach wann wer was wie wo warum welche welcher welches ich du er sie wir ihr mein '
    'meine sein seine nicht '
    # Russian
    'и в во не что он на я с со как а то все она так его но да ты к у же вы за бы по от из о про когда где кто '
    'какие какой какая мой моя мне нас нам это был была были нужно '
    # Japanese, Chinese question words
    '誰 何 何時 谁 什么 哪里'.split()
)

# How people refer to remembering or to time. Dates are a filter argument, not a search word.
RECALL_WORDS = frozenset(
    'ask asked call called chat conversation decide decided discuss discussed discussing discussion find hear heard '
    'know last latest look looked mention mentioned name note recall recent recently remember said say saying says '
    'show speak spoke talk talked talking tell telling thing think told topic update went '
    'ago day days earlier month months morning now today tonight week weeks year years yesterday '
    'first second one two three four five six much many time '
    'dijo decir hablamos dit gesagt sagte disse falou сказал сказала говорили'.split()
)

# Fixed phrases rewritten to the word an Omi summary would use.
PHRASES: dict[str, str] = {
    'date of birth': 'born',
    'fall asleep': 'sleep',
    'first run': 'onboarding',
    'go down': 'outage',
    'going down': 'outage',
    'went down': 'outage',
    'laid off': 'layoff',
    'lay off': 'layoff',
    'let go': 'layoff',
    'losing their job': 'layoff',
    'lost their job': 'layoff',
    'wi fi': 'wifi',
    'pay rise': 'raise',
    'pay raise': 'raise',
    'sign up': 'signup',
    'check up': 'checkup',
    'term sheet': 'investor',
    'real estate': 'property',
}

# Everyday equivalents. Every member is related to every other member of its group.
GROUPS: tuple[str, ...] = (
    # People and family
    'wife husband spouse partner married',
    'mom mum mother mama',
    'dad father papa',
    'son daughter kid child children boy girl',
    'boss manager supervisor',
    'doctor physician clinician dr',
    'lawyer attorney counsel legal',
    'therapist counselor psychologist therapy',
    'teacher tutor instructor professor',
    'customer client user subscriber',
    'coworker colleague teammate',
    'applicant candidate interviewee',
    'engineer developer programmer',
    'employee staff worker headcount personnel',
    'landlord owner lessor',
    'accountant bookkeeper cpa',
    # Work
    'job work occupation profession career role position',
    'raise salary compensation wage pay',
    'layoff laid severance redundancy fire',
    'hire hiring recruit recruiting',
    'meeting sync standup',
    'contract agreement deal',
    'price pricing cost fee rate tier',
    'discount reduction rebate',
    'plan tier subscription',
    'cancel churn quit leave unsubscribe',
    'invest investor fundraising funding valuation venture series',
    'budget spend spending overspend expense',
    'marketing advertising ads promotion',
    'vendor provider supplier',
    'launch release ship rollout',
    'delay postpone slip slipped moved pushed late',
    'deadline timeline schedule',
    'outage incident downtime down',
    'certificate cert tls ssl',
    'bug defect issue error',
    'onboarding tutorial setup',
    'simplify cut reduce shorten',
    'app application mobile',
    'office workspace',
    'patent invention',
    'website site webpage',
    # Money and home
    'rent lease rental',
    'apartment flat condo',
    'house home',
    'mortgage loan',
    'insurance insure insurer premium',
    'tax taxes irs',
    'repair fix mend',
    'plumber plumbing pipe',
    'wifi wireless router internet network',
    'garden gardening plant planting grow growing',
    'vegetable tomato',
    # Health
    'medicine medication pill drug prescription prescribed',
    'appointment visit checkup',
    'allergy allergic',
    'sleep asleep insomnia sleeping',
    'anxiety anxious nervous',
    'exercise workout training',
    'injury injured hurt pain',
    'fear afraid phobia scared',
    'vegetarian vegan meat',
    # Travel, food, life
    'trip travel vacation holiday journey',
    'flight plane airline',
    'departure depart leave',
    'hotel accommodation lodging',
    'car vehicle auto automobile drive',
    'restaurant dinner eat',
    'birthday born birth',
    'wedding marriage married',
    'speech toast presentation',
    'run running jog jogging marathon',
    'movie film',
    'school class grade',
    'pet dog cat',
    'dog puppy',
    'vet veterinarian',
    'phone smartphone',
    'city live lives',
    'buy bought purchase order',
)
