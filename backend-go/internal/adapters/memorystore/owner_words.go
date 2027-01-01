package memorystore

import "regexp"

// Vocabulary from backend/config/memory_secret_text.py. RE2's word boundary
// is ASCII only, so short words and spoken numbers use Unicode boundaries.
const (
	startWord = `(?:^|[^\p{L}\p{N}_])`
	endWord   = `(?:$|[^\p{L}\p{N}_])`
)

var secretWords = regexp.MustCompile(`password|passwort|passcode|passphrase|pass[\s\-]*word|pass[\s\-]*code|pin[\s\-]*code|pin[\s\-]*number|2fa[\s\-]*code|social[\s\-]*security[\s\-]*number` +
	`|account[\s\-]*number|card[\s\-]*number|passport[\s\-]*number|license[\s\-]*number|licence[\s\-]*number|id[\s\-]*number|routing[\s\-]*number|access[\s\-]*code|door[\s\-]*code|gate[\s\-]*code` +
	`|alarm[\s\-]*code|entry[\s\-]*code|security[\s\-]*code|lock[\s\-]*code|safe[\s\-]*code|verification[\s\-]*code|one[\s\-]*time[\s\-]*code|recovery[\s\-]*code|recovery[\s\-]*phrase|seed[\s\-]*phrase` +
	`|private[\s\-]*key|api[\s\-]*key|security[\s\-]*answer|contrasena|clave[\s\-]*de[\s\-]*acceso|clave[\s\-]*secreta|codigo[\s\-]*de[\s\-]*acceso|codigo[\s\-]*de[\s\-]*la[\s\-]*puerta|codigo[\s\-]*de[\s\-]*seguridad|numero[\s\-]*de[\s\-]*cuenta` +
	`|numero[\s\-]*de[\s\-]*tarjeta|numero[\s\-]*de[\s\-]*pasaporte|numero[\s\-]*de[\s\-]*identidad|codigo[\s\-]*da[\s\-]*porta|codigo[\s\-]*do[\s\-]*portao|numero[\s\-]*da[\s\-]*conta|numero[\s\-]*do[\s\-]*cartao|numero[\s\-]*do[\s\-]*passaporte|mot[\s\-]*de[\s\-]*passe|code[\s\-]*d'acces` +
	`|code[\s\-]*d’acces|code[\s\-]*de[\s\-]*la[\s\-]*porte|code[\s\-]*secret|digicode|code[\s\-]*confidenti(?:el)|numero[\s\-]*de[\s\-]*compte|numero[\s\-]*de[\s\-]*carte|numero[\s\-]*de[\s\-]*passeport|numero[\s\-]*de[\s\-]*securite[\s\-]*sociale|kennwort` +
	`|zugangscode|turcode|geheimzahl|kontonummer|kartennummer|ausweisnummer|reisepassnummer|passnummer|sozialversicherungsnummer|steuernummer` +
	`|steuer\-id|sicherheitscode|parola[\s\-]*d'ordine|parola[\s\-]*d’ordine|parola[\s\-]*chiave|codice[\s\-]*di[\s\-]*accesso|codice[\s\-]*d'accesso|codice[\s\-]*della[\s\-]*porta|codice[\s\-]*segreto|codice[\s\-]*fiscale` +
	`|codice[\s\-]*di[\s\-]*sicurezza|numero[\s\-]*di[\s\-]*conto|numero[\s\-]*del[\s\-]*conto|numero[\s\-]*di[\s\-]*carta|numero[\s\-]*della[\s\-]*carta|numero[\s\-]*di[\s\-]*passaporto|паролем|пин\-код|код[\s\-]*доступа|код[\s\-]*двери` +
	`|код[\s\-]*домофона|секретныи[\s\-]*код|номер[\s\-]*счета|номер[\s\-]*карты|номер[\s\-]*паспорта|पासवर्ड|पिन|गुप्त[\s\-]*कोड|एक्सेस[\s\-]*कोड|दरवाज़े[\s\-]*का[\s\-]*कोड` +
	`|दरवाजे[\s\-]*का[\s\-]*कोड|खाता[\s\-]*संख्या|खाता[\s\-]*नंबर|कार्ड[\s\-]*नंबर|पासपोर्ट[\s\-]*नंबर|आधार|ओटीपी|पैन[\s\-]*नंबर|كلمة[\s\-]*المرور|كلمة[\s\-]*السر` +
	`|الرقم[\s\-]*السري|رمز[\s\-]*الدخول|رمز[\s\-]*الباب|رمز[\s\-]*المرور|رمز[\s\-]*التحقق|رقم[\s\-]*الحساب|رقم[\s\-]*البطاقة|رقم[\s\-]*الجواز|رقم[\s\-]*جواز|رقم[\s\-]*الهوية` +
	`|آيبان|パスワード|パスコード|暗証番号|暗証|認証コード|アクセスコード|セキュリティコード|口座番号|カード番号` +
	`|旅券番号|パスポート番号|マイナンバー|免許証番号|비밀번호|비번|패스워드|암호|핀번호|핀[\s\-]*번호` +
	`|인증번호|출입[\s\-]*코드|출입코드|계좌번호|계좌[\s\-]*번호|카드번호|카드[\s\-]*번호|여권번호|여권[\s\-]*번호|주민등록번호` +
	`|주민번호|密码|密碼|口令|验证码|驗證碼|门禁码|门禁密码|账号|账户号` +
	`|帐号|帳號|卡号|卡號|护照号|護照號|身份证号|身份證號|身份证号码|银行卡号` +
	`|识别码|` + startWord + `(?:pins?|puks?|cvvs?|cvcs?|ibans?|ssns?|otps?|tax[\s\-]*ids?|dnis?|nifs?` +
	`|curps?|clabes?|senhas?|cpfs?|rgs?|cnpjs?|парольs?|пароляs?|паролюs?|паролиs?` +
	`|пинs?|пинкодs?|код[\s\-]*отs?|снилсs?|иннs?)` + endWord)
var contextWords = regexp.MustCompile(`account|passport|license|licence|username|combination|wi\-fi|member[\s\-]*number|policy[\s\-]*number|serial[\s\-]*number` +
	`|tarjeta|pasaporte|candado|usuario|caja[\s\-]*fuerte|passaporte|cadeado|identidade|passeport|portail` +
	`|cadenas|identifiant|ausweis|reisepass|haustur|schloss|benutzername|alarmanlage|passaporto|cancello` +
	`|lucchetto|cassaforte|allarme|паспорт|домофон|कोड|खाता|खाते|कार्ड|पासपोर्ट` +
	`|दरवाज़ा|दरवाजा|ताला|तिजोरी|رمز|كود|حساب|بطاقة|البطاقة|جواز` +
	`|الباب|باب|قفل|خزنة|コード|番号|口座|カード|パスポート|ドア` +
	`|玄関|鍵|金庫|会員|코드|번호|계좌|카드|여권|현관` +
	`|자물쇠|금고|도어락|代码|号码|號碼|编号|账户|帳戶|卡` +
	`|护照|護照|门|門|锁|鎖|保险箱|保險箱|` + startWord + `(?:codes?|codess?|cards?|ids?|logins?|locks?|lockers?|doors?|gates?|alarms?` +
	`|wifis?|vaults?|safes?|combos?|codigos?|claves?|cuentas?|cedulas?|puertas?|alarmas?` +
	`|contas?|cartaos?|portas?|portaos?|cofres?|comptes?|cartes?|portes?|alarmes?|coffres?` +
	`|kontos?|kartes?|turs?|tresors?|codices?|contos?|cartas?|кодs?|счетs?|счетаs?` +
	`|картаs?|картыs?|дверьs?|двериs?|замокs?|сеифs?|логинs?)` + endWord)
var secretPattern = regexp.MustCompile(`-----BEGIN [A-Z ]*PRIVATE KEY-----` +
	`|(?i:\b[a-z][a-z0-9+.-]*://[^/\s:@]+:[^@\s]+@[^/\s]+[^\s]*)` +
	`|\b(?:sk[-_][A-Za-z0-9_-]{16,}|ghp_[A-Za-z0-9_]{20,}|AKIA[0-9A-Z]{16})\b` +
	`|(?i:\b(?:one[- ]?time code|verification code|2fa code|mfa code|otp)\s+(?:is\s+)?['\"]?([0-9]{4,8})\b)` +
	`|(?i:\b(?:token|auth[_-]?token|access[_-]?token|bearer)\s*[:=]\s*['\"]?([A-Za-z0-9._~+/=-]{16,}))` +
	`|(?i:\b(?:password|passwd|pwd)\s*[:=]\s*['\"]?([^'\"\s]{8,}))` +
	`|(?i:\b(?:session|cookie)\s*[:=]\s*['\"]?([A-Za-z0-9._~+/=-]{16,}))`)
var spokenYear = regexp.MustCompile(`^(?:nineteen (?:oh )?\w+(?: \w+)?|twenty \w+(?: \w+)?)$`)
var frenchCompound = regexp.MustCompile(`\b(?:quatre[ -]vingts?|soixante)(?:[ -](?:et[ -])?(?:dix|onze|douze|treize|quatorze|quinze|seize))?`)
var chineseNumber = regexp.MustCompile(`[零〇一二两三四五六七八九幺壹贰叁肆伍陆柒捌玖](?:[ 、,\-]?[零〇一二两三四五六七八九幺壹贰叁肆伍陆柒捌玖]){2,}`)
var textNumber = regexp.MustCompile(`\d+(?:(?: ?[./\-] ?| )\d+)*`)
var mixedToken = regexp.MustCompile(`[a-zа-я0-9]+(?:[\-_][a-zа-я0-9]+)*`)
var symbolToken = regexp.MustCompile(`[a-zа-я0-9][$%^*=~|\\{}<>!@#&_+]+[a-zа-я0-9]`)

const enSmall = `(?:double|triple|three|seven|eight|zero|four|five|nine|one|two|six|oh)`
const enJoined = `(?:` + enSmall + `und)?(?:seventeen|thirteen|fourteen|eighteen|nineteen|fifteen|sixteen|seventy|eleven|twelve|twenty|thirty|eighty|ninety|forty|fifty|sixty|ten)` + enSmall + `?`
const enWord = `(?:` + enJoined + `|` + enSmall + `)`

var enSpoken = regexp.MustCompile(startWord + `(?:` + enWord + `(?:` + spokenLink + enWord + `){2,}|` + enJoined + spokenGap + enJoined + `)` + endWord)

const esSmall = `(?:cuatro|cinco|siete|nueve|cero|tres|seis|ocho|uno|una|dos)`
const esJoined = `(?:` + esSmall + `und)?(?:diecisiete|diecinueve|dieciseis|dieciocho|cincuenta|cuarenta|catorce|treinta|sesenta|setenta|ochenta|noventa|quince|veinte|trece|diez|once|doce)` + esSmall + `?`
const esWord = `(?:` + esJoined + `|` + esSmall + `)`

var esSpoken = regexp.MustCompile(startWord + `(?:` + esWord + `(?:` + spokenLink + esWord + `){2,}|` + esJoined + spokenGap + esJoined + `)` + endWord)

const ptSmall = `(?:quatro|cinco|zero|dois|duas|tres|seis|meia|sete|oito|nove|uma|um)`
const ptJoined = `(?:` + ptSmall + `und)?(?:dezesseis|dezessete|cinquenta|quatorze|dezenove|quarenta|sessenta|catorze|dezoito|setenta|oitenta|noventa|quinze|trinta|treze|vinte|onze|doze|dez)` + ptSmall + `?`
const ptWord = `(?:` + ptJoined + `|` + ptSmall + `)`

var ptSpoken = regexp.MustCompile(startWord + `(?:` + ptWord + `(?:` + spokenLink + ptWord + `){2,}|` + ptJoined + spokenGap + ptJoined + `)` + endWord)

const frSmall = `(?:quatre|trois|zero|deux|cinq|sept|huit|neuf|une|six|un)`
const frJoined = `(?:` + frSmall + `und)?(?:cinquante|quatorze|(?:quar|soix)ante|treize|quinze|trente|douze|seize|vingt|onze|dix)` + frSmall + `?`
const frWord = `(?:` + frJoined + `|` + frSmall + `)`

var frSpoken = regexp.MustCompile(startWord + `(?:` + frWord + `(?:` + spokenLink + frWord + `){2,}|` + frJoined + spokenGap + frJoined + `)` + endWord)

const deSmall = `(?:sieben|sechs|null|eins|zwei|drei|vier|funf|acht|neun|ein|zwo)`
const deJoined = `(?:` + deSmall + `und)?(?:dreizehn|vierzehn|funfzehn|sechzehn|siebzehn|achtzehn|neunzehn|dreissig|zwanzig|vierzig|funfzig|sechzig|siebzig|achtzig|neunzig|zwolf|zehn|elf)` + deSmall + `?`
const deWord = `(?:` + deJoined + `|` + deSmall + `)`

var deSpoken = regexp.MustCompile(startWord + `(?:` + deWord + `(?:` + spokenLink + deWord + `){2,}|` + deJoined + spokenGap + deJoined + `)` + endWord)

const itSmall = `(?:quattro|cinque|sette|zero|otto|nove|uno|una|due|tre|sei)`
const itJoined = `(?:` + itSmall + `und)?(?:quattordici|diciassette|diciannove|cinquanta|quindici|diciotto|quaranta|sessanta|settanta|tredici|ottanta|novanta|undici|dodici|sedici|trenta|dieci|venti)` + itSmall + `?`
const itWord = `(?:` + itJoined + `|` + itSmall + `)`

var itSpoken = regexp.MustCompile(startWord + `(?:` + itWord + `(?:` + spokenLink + itWord + `){2,}|` + itJoined + spokenGap + itJoined + `)` + endWord)

const ruSmall = `(?:четыре|восемь|девять|шесть|ноль|нуль|один|одна|пять|семь|два|две|три)`
const ruJoined = `(?:` + ruSmall + `und)?(?:четырнадцать|восемнадцать|девятнадцать|одиннадцать|шестнадцать|восемьдесят|двенадцать|тринадцать|пятнадцать|семнадцать|шестьдесят|пятьдесят|семьдесят|девяносто|двадцать|тридцать|десять|сорок)` + ruSmall + `?`
const ruWord = `(?:` + ruJoined + `|` + ruSmall + `)`

var ruSpoken = regexp.MustCompile(startWord + `(?:` + ruWord + `(?:` + spokenLink + ruWord + `){2,}|` + ruJoined + spokenGap + ruJoined + `)` + endWord)
var hiSpoken = regexp.MustCompile(startWord + `(?:शून्य|ज़ीरो|जीरो|पांच|पाँच|तीन|चार|सात|एक|दो|छह|छः|आठ|नौ)(?:[\s,.、،\-]+و?(?:शून्य|ज़ीरो|जीरो|पांच|पाँच|तीन|चार|सात|एक|दो|छह|छः|आठ|नौ)){2,}` + endWord)
var arSpoken = regexp.MustCompile(startWord + `(?:ثمانية|اثنان|اثنين|ثلاثة|اربعة|أربعة|واحد|ثلاث|أربع|خمسة|سبعة|ثمان|تسعة|صفر|خمس|ستة|سبع|تسع|ست)(?:[\s,.、،\-]+و?(?:ثمانية|اثنان|اثنين|ثلاثة|اربعة|أربعة|واحد|ثلاث|أربع|خمسة|سبعة|ثمان|تسعة|صفر|خمس|ستة|سبع|تسع|ست)){2,}` + endWord)
var jaSpoken = regexp.MustCompile(`(?:きゅう|ゼロ|れい|まる|いち|さん|よん|ろく|なな|しち|はち|に|し|ご)(?:[\s,、\-]*(?:きゅう|ゼロ|れい|まる|いち|さん|よん|ろく|なな|しち|はち|に|し|ご)){3,}`)
var koSpoken = regexp.MustCompile(`(?:하나|다섯|여섯|일곱|여덟|아홉|영|공|일|이|삼|사|오|육|칠|팔|구|둘|셋|넷)(?:[\s,、\-]*(?:하나|다섯|여섯|일곱|여덟|아홉|영|공|일|이|삼|사|오|육|칠|팔|구|둘|셋|넷)){3,}`)

const spokenGap = `[\s,.、،\-]+`
const spokenLink = spokenGap + `(?:(?:y|e|et)` + spokenGap + `)?`
const currencySign = `(?:[$€£¥₹₩₽₺₫฿₪₴]|r\$|रुपये|रुपए|रु|دولار|ريال|درهم|جنيه|يورو|ドル|円|ユーロ|달러|원|유로|人民币|元|美元|欧元|块)`
const currencyWord = `(?:usd|eur|gbp|inr|jpy|cny|rmb|krw|brl|mxn|rub|rs|aed|sar|egp|chf|cad|aud|dollars?|euros?|pounds?|rupees?|yen|yuan|won|pesos?|dolares|dolar|reais|real|dollari|livres?|rublos|рубл[\p{L}\p{N}_]*|руб)`
