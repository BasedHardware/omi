"""Does a memory's text look like a password, PIN, access code, card, account or ID number?

One pure function, ``secret_text_reason``. When unsure it answers with a reason, so the
caller hides the text. Callers may treat ``UNSURE_REASONS`` as guesses from shape alone.
"""

import re
import unicodedata
from datetime import date
from typing import Optional

from config.memory_secret_patterns import SECRET_PATTERNS

SECRET_WORD = 'secret_word'
SECRET_PATTERN = 'secret_pattern'
CARD_NUMBER = 'card_number'
NAMED_CODE = 'named_code'
LONG_NUMBER = 'long_number'
SPELLED_CODE = 'spelled_code'
MIXED_TOKEN = 'mixed_token'
SECRET_TEXT_REASONS = (
    SECRET_PATTERN,
    SECRET_WORD,
    CARD_NUMBER,
    NAMED_CODE,
    LONG_NUMBER,
    SPELLED_CODE,
    MIXED_TOKEN,
)
UNSURE_REASONS = frozenset({LONG_NUMBER, SPELLED_CODE, MIXED_TOKEN})


def _normalize(text: str) -> str:
    """Casefold, use ASCII digits for every script, and drop accents and invisible characters."""
    text = unicodedata.normalize('NFKC', text).casefold().replace('٬', ',').replace('٫', '.')
    out = []
    for char in unicodedata.normalize('NFD', text):
        if '\u0300' <= char <= '\u036f' or '\u064b' <= char <= '\u0652' or unicodedata.category(char) == 'Cf':
            continue
        digit = unicodedata.decimal(char, None)
        out.append(char if digit is None else str(digit))
    return unicodedata.normalize('NFC', ''.join(out)).replace('–', '-').replace('—', '-').replace('−', '-')


def _word_pattern(words: str) -> re.Pattern[str]:
    # Long words match inside compounds and inflections. Short Latin and Cyrillic words match whole.
    parts = []
    for word in (_normalize(entry.strip()) for entry in words.replace('\n', '|').split('|')):
        if not word:
            continue
        escaped = re.escape(word).replace(r'\ ', r'[\s\-]*')
        parts.append(rf'\b{escaped}s?\b' if len(word) < 7 and re.fullmatch(r'[a-zа-я ]+', word) else escaped)
    return re.compile('|'.join(parts))


# These name a secret by themselves, whatever value follows.
_SECRET_WORDS = _word_pattern("""
password|passwort|passcode|passphrase|pass word|pass code|pin|pin code|pin number|puk|cvv|cvc|iban|ssn|otp|2fa code
social security number|account number|card number|passport number|license number|licence number|id number
routing number|tax id|access code|door code|gate code|alarm code|entry code|security code|lock code|safe code
verification code|one time code|recovery code|recovery phrase|seed phrase|private key|api key|security answer
contraseña|clave de acceso|clave secreta|codigo de acceso|codigo de la puerta|codigo de seguridad|numero de cuenta
numero de tarjeta|numero de pasaporte|numero de identidad|dni|nif|curp|clabe
senha|codigo da porta|codigo do portao|numero da conta|numero do cartao|numero do passaporte|cpf|rg|cnpj
mot de passe|code d'acces|code d’acces|code de la porte|code secret|digicode|code confidentiel
numero de compte|numero de carte|numero de passeport|numero de securite sociale
kennwort|zugangscode|turcode|geheimzahl|kontonummer|kartennummer|ausweisnummer|reisepassnummer|passnummer
sozialversicherungsnummer|steuernummer|steuer-id|sicherheitscode
parola d'ordine|parola d’ordine|parola chiave|codice di accesso|codice d'accesso|codice della porta|codice segreto
codice fiscale|codice di sicurezza|numero di conto|numero del conto|numero di carta|numero della carta
numero di passaporto
пароль|пароля|паролю|паролем|пароли|пин|пин-код|пинкод|код доступа|код от|код двери|код домофона|секретный код|номер счета|номер карты
номер паспорта|снилс|инн
पासवर्ड|पिन|गुप्त कोड|एक्सेस कोड|दरवाज़े का कोड|दरवाजे का कोड|खाता संख्या|खाता नंबर|कार्ड नंबर|पासपोर्ट नंबर|आधार|ओटीपी|पैन नंबर
كلمة المرور|كلمة السر|الرقم السري|رمز الدخول|رمز الباب|رمز المرور|رمز التحقق|رقم الحساب|رقم البطاقة|رقم الجواز
رقم جواز|رقم الهوية|آيبان
パスワード|パスコード|暗証番号|暗証|認証コード|アクセスコード|セキュリティコード|口座番号|カード番号|旅券番号
パスポート番号|マイナンバー|免許証番号
비밀번호|비번|패스워드|암호|핀번호|핀 번호|인증번호|출입 코드|출입코드|계좌번호|계좌 번호|카드번호|카드 번호|여권번호
여권 번호|주민등록번호|주민번호
密码|密碼|口令|验证码|驗證碼|门禁码|门禁密码|账号|账户号|帐号|帳號|卡号|卡號|护照号|護照號|身份证号|身份證號
身份证号码|银行卡号|识别码
""")

# These only point at a secret when a code-like value is in the same text.
_CONTEXT_WORDS = _word_pattern("""
code|codes|account|card|passport|license|licence|id|username|login|combination|lock|locker|door|gate|alarm|wifi|wi-fi
vault|safe|combo|member number|policy number|serial number
codigo|clave|cuenta|tarjeta|pasaporte|cedula|puerta|alarma|candado|usuario|caja fuerte
conta|cartao|passaporte|porta|portao|cofre|cadeado|identidade
compte|carte|passeport|porte|portail|alarme|cadenas|coffre|identifiant
konto|karte|ausweis|reisepass|tur|haustur|schloss|tresor|benutzername|alarmanlage
codice|conto|carta|passaporto|cancello|lucchetto|cassaforte|allarme
код|счет|счета|карта|карты|паспорт|дверь|двери|домофон|замок|сейф|логин
कोड|खाता|खाते|कार्ड|पासपोर्ट|दरवाज़ा|दरवाजा|ताला|तिजोरी
رمز|كود|حساب|بطاقة|البطاقة|جواز|الباب|باب|قفل|خزنة
コード|番号|口座|カード|パスポート|ドア|玄関|鍵|金庫|会員
코드|번호|계좌|카드|여권|현관|자물쇠|금고|도어락
代码|号码|號碼|编号|账户|帳戶|卡|护照|護照|门|門|锁|鎖|保险箱|保險箱
""")

_CURRENCY = (
    r'(?:[$€£¥₹₩₽₺₫฿₪₴]|r\$|\b(?:usd|eur|gbp|inr|jpy|cny|rmb|krw|brl|mxn|rub|rs|aed|sar|egp|chf|cad|aud'
    r'|dollars?|euros?|pounds?|rupees?|yen|yuan|won|pesos?|dolares|dolar|reais|real|dollari|livres?|rublos'
    r'|рубл\w*|руб)\b|रुपये|रुपए|रु|دولار|ريال|درهم|جنيه|يورو|ドル|円|ユーロ|달러|원|유로|人民币|元|美元|欧元|块)'
)
_GROUPED = r'\d{1,3}(?:,\d{2,3})*,\d{3}(?:\.\d{1,2})?'
_AMOUNT = re.compile(
    rf"(?<![\d.,\-/]){_GROUPED}(?![\d\-/]|[.,]\d)"
    rf"|(?<![\d.,\-/])\d{{1,3}}(?:\.\d{{3}}){{1}}(?:,\d{{1,2}})?(?![\d\-/]|[.,]\d)"
    rf"|{_CURRENCY}\s?\d[\d.,' ]{{0,20}}\d|{_CURRENCY}\s?\d|(?<![\d\-/])\d[\d.,' ]{{0,20}}\s?{_CURRENCY}"
)
_MEASURE = re.compile(
    r'(?<![\d\-/.])\d{1,5}(?:[.,]\d+)?\s?(?:%|(?:mg|mcg|ug|g|kg|lbs?|ml|l|cm|mm|m|km|kcal|cal|bpm|iu|steps?|hours?|days?'
    r'|мг|кг|мл|км|шагов)\b|毫克|公斤|歩|步|ミリ|グラム|キロ|밀리그램|킬로|보\b|मिलीग्राम|مجم|ملغ)'
)
_TIME = re.compile(r'(?<!\d)(?:[01]?\d|2[0-3]):[0-5]\d(?::[0-5]\d)?(?!\d)')
_NUMBER = re.compile(r'\d+(?:(?: ?[./\-] ?| )\d+)*')
_YEAR = re.compile(r'(?:19|20)\d\d')
_LATIN = 'a-zа-я'
_TOKEN = re.compile(rf'[{_LATIN}0-9]+(?:[\-_][{_LATIN}0-9]+)*')
_SYMBOL_TOKEN = re.compile(rf'[{_LATIN}0-9][$%^*=~|\\{{}}<>!@#&_+]+[{_LATIN}0-9]')

# Zero to nine, then ten and up where the language joins them with spaces.
_DIGIT_WORDS = {
    'en': 'zero oh one two three four five six seven eight nine double triple',
    'es': 'cero uno una dos tres cuatro cinco seis siete ocho nueve',
    'pt': 'zero um uma dois duas tres quatro cinco seis meia sete oito nove',
    'fr': 'zero un une deux trois quatre cinq six sept huit neuf',
    'de': 'null eins ein zwei zwo drei vier funf sechs sieben acht neun',
    'it': 'zero uno una due tre quattro cinque sei sette otto nove',
    'ru': 'ноль нуль один одна два две три четыре пять шесть семь восемь девять',
    'hi': 'शून्य जीरो ज़ीरो एक दो तीन चार पांच पाँच छह छः सात आठ नौ',
    'ar': 'صفر واحد اثنان اثنين ثلاثة ثلاث اربعة أربعة أربع خمسة خمس ستة ست سبعة سبع ثمانية ثمان تسعة تسع',
    'ja': 'ゼロ れい まる いち に さん よん し ご ろく なな しち はち きゅう',
    'ko': '영 공 일 이 삼 사 오 육 칠 팔 구 하나 둘 셋 넷 다섯 여섯 일곱 여덟 아홉',
    'zh': '零 〇 一 二 两 三 四 五 六 七 八 九 幺 壹 贰 叁 肆 伍 陆 柒 捌 玖',
}
_TENS_WORDS = {
    'en': 'ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen twenty thirty forty fifty '
    'sixty seventy eighty ninety',
    'es': 'diez once doce trece catorce quince dieciseis diecisiete dieciocho diecinueve veinte treinta cuarenta '
    'cincuenta sesenta setenta ochenta noventa',
    'pt': 'dez onze doze treze quatorze catorze quinze dezesseis dezessete dezoito dezenove vinte trinta quarenta '
    'cinquenta sessenta setenta oitenta noventa',
    'fr': 'dix onze douze treize quatorze quinze seize vingt trente quarante cinquante soixante',
    'de': 'zehn elf zwolf dreizehn vierzehn funfzehn sechzehn siebzehn achtzehn neunzehn zwanzig dreissig vierzig '
    'funfzig sechzig siebzig achtzig neunzig',
    'it': 'dieci undici dodici tredici quattordici quindici sedici diciassette diciotto diciannove venti trenta '
    'quaranta cinquanta sessanta settanta ottanta novanta',
    'ru': 'десять одиннадцать двенадцать тринадцать четырнадцать пятнадцать шестнадцать семнадцать восемнадцать '
    'девятнадцать двадцать тридцать сорок пятьдесят шестьдесят семьдесят восемьдесят девяносто',
}
_FRENCH_COMPOUND = re.compile(
    r'\b(?:quatre[ -]vingts?|soixante)(?:[ -](?:et[ -])?(?:dix|onze|douze|treize|quatorze|quinze|seize))?'
)
_SPELLED_YEAR = re.compile(r'nineteen (?:oh )?\w+(?: \w+)?|twenty \w+(?: \w+)?')
_CJK_RUN = re.compile(
    r'[零〇一二两三四五六七八九幺壹贰叁肆伍陆柒捌玖](?:[ 、,\-]?[零〇一二两三四五六七八九幺壹贰叁肆伍陆柒捌玖]){2,}'
)


def _alternatives(words: str) -> str:
    return '|'.join(re.escape(word) for word in sorted(map(_normalize, words.split()), key=len, reverse=True))


def _spelled_patterns() -> dict[str, re.Pattern[str]]:
    patterns = {}
    for language, digits in _DIGIT_WORDS.items():
        if language == 'zh':
            continue
        small, tens = _alternatives(digits), _alternatives(_TENS_WORDS.get(language, ''))
        gap = r'[\s,.、،\-]+'
        if language in {'ja', 'ko'}:
            # No spaces needed, so ask for four in a row: three can be ordinary syllables.
            patterns[language] = re.compile(rf'(?:{small})(?:[\s,、\-]*(?:{small})){{3,}}')
        elif tens:
            joined = rf'(?:(?:{small})und)?(?:{tens})(?:(?:{small}))?'
            word = rf'(?:{joined}|{small})'
            link = rf'(?:{gap}(?:(?:y|e|et){gap})?)'
            patterns[language] = re.compile(rf'\b{word}(?:{link}{word}){{2,}}\b|\b{joined}{gap}{joined}\b')
        else:
            patterns[language] = re.compile(rf'(?<!\w)(?:{small})(?:{gap}و?(?:{small})){{2,}}(?!\w)')
    return patterns


_SPELLED = _spelled_patterns()


def _is_date(chunks: list[str]) -> bool:
    if len(chunks) != 3 or any(len(chunk) > 4 for chunk in chunks):
        return False
    first, second, third = (int(chunk) for chunk in chunks)
    if len(chunks[0]) == 4:
        candidates = [(first, second, third)] if _YEAR.fullmatch(chunks[0]) else []
    elif len(chunks[2]) == 4:
        candidates = [(third, second, first), (third, first, second)] if _YEAR.fullmatch(chunks[2]) else []
    else:
        candidates = [(2000 + third % 100, second, first), (2000 + third % 100, first, second)]
    for year, month, day in candidates:
        try:
            date(year, month, day)
            return True
        except ValueError:
            continue
    return False


def _passes_luhn(digits: str) -> bool:
    total = 0
    for index, char in enumerate(reversed(digits)):
        value = int(char) * (2 if index % 2 else 1)
        total += value - 9 if value > 9 else value
    return total % 10 == 0


def _number_reason(text: str) -> Optional[str]:
    for match in _NUMBER.finditer(text):
        chunks = re.findall(r'\d+', match.group())
        digits = ''.join(chunks)
        if 13 <= len(digits) <= 19 and _passes_luhn(digits):
            return CARD_NUMBER
        if _is_date(chunks) or (len(chunks) == 2 and all(_YEAR.fullmatch(chunk) for chunk in chunks)):
            continue
        if (
            len(digits) >= 7
            or max(map(len, chunks)) >= 6
            or (len(chunks) >= 4 and all(len(chunk) == 1 for chunk in chunks))
            or (len(chunks) == 3 and all(len(chunk) == 2 for chunk in chunks))
            or (len(chunks[0]) >= 4 and chunks[0].startswith('0'))
        ):
            return LONG_NUMBER
    return None


def _is_mixed(token: str) -> bool:
    letters, digits = sum(char.isalpha() for char in token), sum(char.isdigit() for char in token)
    if not letters or not digits or token in {'covid19'}:
        return False
    if '-' in token or '_' in token:
        numbers = [chunk for chunk in re.findall(r'\d+', token) if not _YEAR.fullmatch(chunk)]
        return sum(map(len, numbers)) >= 4 or any(_is_mixed(part) for part in re.split(r'[\-_]', token))
    # "1000mg", "12weeks": a short count and its unit.
    return len(token) >= 6 and re.fullmatch(rf'\d{{1,4}}[{_LATIN}]+', token) is None


def _spelled_reason(text: str) -> Optional[str]:
    for match in _CJK_RUN.finditer(text):
        if not text[match.end() :].startswith('年'):
            return SPELLED_CODE
    for language, pattern in _SPELLED.items():
        subject = _FRENCH_COMPOUND.sub('vingt', text) if language == 'fr' else text
        for match in pattern.finditer(subject):
            spoken = re.sub(r'[\s,\-]+', ' ', match.group())
            if language == 'en' and _SPELLED_YEAR.fullmatch(spoken):
                continue
            return SPELLED_CODE
    return None


def secret_text_reason(text: str) -> Optional[str]:
    """Return why ``text`` looks like a secret, or None when it reads as an ordinary sentence."""
    if any(pattern.regex.search(text) for pattern in SECRET_PATTERNS):
        return SECRET_PATTERN
    normalized = _normalize(text)
    if _SECRET_WORDS.search(normalized):
        return SECRET_WORD
    # Amounts, measures and clock times are ordinary; what is left may be a code.
    remaining = normalized
    for ordinary in (_AMOUNT, _MEASURE, _TIME):
        remaining = ordinary.sub(' | ', remaining)
    number = _number_reason(remaining)
    if number == CARD_NUMBER:
        return CARD_NUMBER
    mixed = any(_is_mixed(token) for token in _TOKEN.findall(remaining)) or any(
        len(token) >= 8 and _SYMBOL_TOKEN.search(token) for token in remaining.split()
    )
    spelled = _spelled_reason(normalized)
    if _CONTEXT_WORDS.search(normalized) and (
        number or mixed or spelled or re.search(r'\d[ .\-/]?\d[ .\-/]?\d', remaining)
    ):
        return NAMED_CODE
    if number or (re.search(r'\d{3}', remaining) and sum(char.isalpha() for char in normalized) < 3):
        return LONG_NUMBER
    if spelled:
        return SPELLED_CODE
    return MIXED_TOKEN if mixed else None
