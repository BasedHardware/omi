"""One table: what the owner-only list must hide, and the ordinary sentences it must show."""

import pytest

from config.memory_secret_text import SECRET_TEXT_REASONS, UNSURE_REASONS, secret_text_reason

HIDDEN = [
    # Named secrets, twelve languages.
    'My password is bluebird',
    'The PIN is 4417',
    'Door code: four four one seven',
    'Mi contraseña es girasol',
    'El código de la puerta es 4417',
    'Minha senha é girassol',
    'O número da conta é 48213',
    'Mon mot de passe est tournesol',
    "Le code d'accès est 4417",
    'Mein Passwort ist Sonnenblume',
    'Der Türcode ist 4417',
    'La mia password è girasole',
    'Il codice della porta è 4417',
    'Мой пароль подсолнух',
    'Код от двери 4417',
    'मेरा पासवर्ड सूरजमुखी है',
    'दरवाज़े का कोड ४४१७ है',
    'كلمة المرور هي وردة',
    'رمز الباب هو ٤٤١٧',
    '私のパスワードはひまわりです',
    '玄関の暗証番号は4417です',
    '내 비밀번호는 해바라기야',
    '현관 비번은 4417',
    '我的密码是向日葵',
    '门禁码是四四一七',
    # A code beside a word that only hints at one.
    'The front door is 4417',
    'Login is ann with 9921',
    'La puerta se abre con 4417',
    'O cofre abre com 4417',
    'Le portail, c’est 4417',
    'Der Tresor geht mit 4417 auf',
    'Il cancello si apre con 4417',
    'Сейф открывается на 4417',
    'ताला ४४१७ से खुलता है',
    'القفل يفتح بـ ٤٤١٧',
    '金庫は4417で開く',
    '금고는 4417로 열려',
    '保险箱用4417打开',
    # Card, account and ID numbers with no name, in several scripts and layouts.
    '4111 1111 1111 1111',
    'Pay with 4111-1111-1111-1111',
    'It is 12345678',
    'Mine is 123-45-6789',
    'Use 12-34-56 and 4417',
    'O meu é 123.456.789-09',
    'La mía es 1.234.567.890',
    'यह १२३४५६७८ है',
    'هو ١٢٣٤٥٦٧٨',
    'これは１２３４５６７８です',
    'DE89 3704 0044 0532 0130 00',
    '482913',
    '4417',
    'It is 4 4 1 7',
    'It is 4-4-1-7',
    'It is 0417',
    # Invisible characters do not break a number up.
    '4111\u200b1111\u200b1111\u200b1111',
    # Spelled out, twelve languages.
    'It is four four one seven',
    'It is double four one seven',
    'It is forty-four seventeen',
    'Es cuatro cuatro uno siete',
    'Es cuarenta y cuatro diecisiete',
    'É quatro quatro um sete',
    'C’est quatre quatre un sept',
    'Es ist vier vier eins sieben',
    'Es ist vierundvierzig siebzehn',
    'È quattro quattro uno sette',
    'È quarantaquattro diciassette',
    'Это четыре четыре один семь',
    'यह चार चार एक सात है',
    'هو أربعة أربعة واحد سبعة',
    'それは よん よん いち なな です',
    'それは四四一七です',
    '그건 사사일칠이야',
    '是四四一七',
    # Password shapes and shared ingestion patterns.
    'It is hunter2',
    'Use Tr0ub4dor&3',
    'Use P@ssw0rd!',
    'Use sun!flower$x',
    'Plate AB-4417-CD',
    'sk-abcdefghijklmnop1234',
]

SHOWN = [
    'Allergic to penicillin',
    'Rent is 1,450 a month',
    'Rent is 55,000',
    'Rent is ₹55,000',
    'Bought the house for 14,50,000',
    'Bought the house for $1450000',
    'Paid the card bill of 1,450',
    "Mum's operation is on 12 March",
    'Stays in room 1204',
    'Born 1984',
    'Born nineteen eighty-four',
    'Born on 12/03/1984',
    'Diagnosed 2019-03-12',
    'Had treatment 2019-2023',
    'Takes 50 mg twice a day',
    'Takes 1000mg of vitamin D3 and B12',
    'Takes 100-150 mg',
    'Blood pressure was 128/82',
    'Temperature was 98.6',
    'Walks 10000 steps',
    'Had COVID-19 in 2020',
    'Takes pills at 07:30 and 19:30',
    'Wakes at seven thirty',
    'Has two or three migraines a week',
    'Is twenty-five weeks pregnant',
    'Allergic to codeine',
    'Shares finances with Ana',
    'El alquiler es 1.450 € al mes',
    'Vive en la habitación 1204',
    'Nació en 1984',
    'Toma 50 mg al día',
    'Tiene treinta y uno años',
    'O aluguel é R$ 1.450 por mês',
    'Nasceu em 1984 e toma 50 mg',
    'Le loyer est de 1 450 € par mois',
    'Son père a soixante-dix-sept ans',
    'Sa mère a quatre-vingt-dix-neuf ans',
    'Né en 1984, chambre 1204',
    'Die Miete beträgt 1.450 €',
    'Geboren 1984, Zimmer 1204',
    'Ist fünfundvierzig Jahre alt',
    'L’affitto è 1.450 € al mese',
    'Nato nel 1984, stanza 1204',
    'Аренда 55 000 рублей',
    'Родился в 1984 году, палата 1204',
    'Принимает 50 мг в день',
    'किराया ५५,००० है',
    'जन्म 1984, कमरा 1204',
    '50 मिलीग्राम लेता है',
    'الإيجار ٥٥٬٠٠٠',
    'ولد عام ١٩٨٤ في الغرفة ١٢٠٤',
    'يأخذ ٥٠ ملغ',
    '家賃は55,000円です',
    '1984年生まれ、1204号室',
    '毎日50ミリグラム飲む',
    '월세는 55,000원이야',
    '1984년에 태어났고 1204호에 살아',
    '매일 50밀리그램을 먹어',
    '房租是55,000元',
    '一九八四年出生',
    '1984年3月12日出生，住1204室',
    '每天吃50毫克',
    '',
]


@pytest.mark.parametrize('text', HIDDEN)
def test_secret_text_is_named(text):
    assert secret_text_reason(text) in SECRET_TEXT_REASONS


@pytest.mark.parametrize('text', SHOWN)
def test_ordinary_text_is_shown(text):
    assert secret_text_reason(text) is None


@pytest.mark.parametrize(
    'text', ['My password is bluebird', 'The PIN is 4417', '4111 1111 1111 1111', 'The front door is 4417']
)
def test_a_named_secret_or_a_real_card_number_is_never_a_guess(text):
    assert secret_text_reason(text) not in UNSURE_REASONS


def test_long_text_stays_fast():
    # Stored bodies reach 24,000 characters; a backtracking pattern would hang the list.
    for unit in ('1 ', 'four ', '1,', 'よん', '一', 'a1!', '1.450 '):
        secret_text_reason(unit * (24_000 // len(unit)))
    # The shared database address pattern grows with the square of one unbroken run: 1.5 s of CPU at 24,000.
    secret_text_reason('a-' * 3_000)
