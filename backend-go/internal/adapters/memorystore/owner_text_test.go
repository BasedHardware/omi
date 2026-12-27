package memorystore

import (
	"encoding/json"
	"os"
	"testing"
)

// Multilingual examples from backend/tests/unit/test_memory_secret_text.py.
func TestOwnerText(t *testing.T) {
	for hidden, examples := range map[bool][]string{
		true: {
			"My card USD-4111111111111111",
			"Visa 4111111111111111-USD",
			"Mine is 48213377-usd",
			"Ref EUR/12345678",
			"My password is bluebird",
			"The PIN is 4417",
			"Door code: four four one seven",
			"Mi contraseña es girasol",
			"El código de la puerta es 4417",
			"Minha senha é girassol",
			"O número da conta é 48213",
			"Mon mot de passe est tournesol",
			"Le code d'accès est 4417",
			"Mein Passwort ist Sonnenblume",
			"Der Türcode ist 4417",
			"La mia password è girasole",
			"Il codice della porta è 4417",
			"Мой пароль подсолнух",
			"Код от двери 4417",
			"मेरा पासवर्ड सूरजमुखी है",
			"दरवाज़े का कोड ४४१७ है",
			"كلمة المرور هي وردة",
			"رمز الباب هو ٤٤١٧",
			"私のパスワードはひまわりです",
			"玄関の暗証番号は4417です",
			"내 비밀번호는 해바라기야",
			"현관 비번은 4417",
			"我的密码是向日葵",
			"门禁码是四四一七",
			"The front door is 4417",
			"Login is ann with 9921",
			"La puerta se abre con 4417",
			"O cofre abre com 4417",
			"Le portail, c’est 4417",
			"Der Tresor geht mit 4417 auf",
			"Il cancello si apre con 4417",
			"Сейф открывается на 4417",
			"ताला ४४१७ से खुलता है",
			"القفل يفتح بـ ٤٤١٧",
			"金庫は4417で開く",
			"금고는 4417로 열려",
			"保险箱用4417打开",
			"4111 1111 1111 1111",
			"Pay with 4111-1111-1111-1111",
			"It is 12345678",
			"Mine is 123-45-6789",
			"Use 12-34-56 and 4417",
			"O meu é 123.456.789-09",
			"La mía es 1.234.567.890",
			"यह १२३४५६७८ है",
			"هو ١٢٣٤٥٦٧٨",
			"これは１２３４５６７８です",
			"DE89 3704 0044 0532 0130 00",
			"482913",
			"4417",
			"It is 4 4 1 7",
			"It is 4-4-1-7",
			"It is 0417",
			"4111\u200b1111\u200b1111\u200b1111",
			"It is four four one seven",
			"It is double four one seven",
			"It is forty-four seventeen",
			"Es cuatro cuatro uno siete",
			"Es cuarenta y cuatro diecisiete",
			"É quatro quatro um sete",
			"C’est quatre quatre un sept",
			"Es ist vier vier eins sieben",
			"Es ist vierundvierzig siebzehn",
			"È quattro quattro uno sette",
			"È quarantaquattro diciassette",
			"Это четыре четыре один семь",
			"यह चार चार एक सात है",
			"هو أربعة أربعة واحد سبعة",
			"それは よん よん いち なな です",
			"それは四四一七です",
			"그건 사사일칠이야",
			"是四四一七",
			"It is hunter2",
			"Use Tr0ub4dor&3",
			"Use P@ssw0rd!",
			"Use sun!flower$x",
			"Plate AB-4417-CD",
			"sk-" + "abcdefghijklmnop1234", // split so secret scanners skip this made-up key
		},
		false: {
			"Allergic to penicillin",
			"Rent is 1,450 a month",
			"Rent is 55,000",
			"Rent is ₹55,000",
			"Bought the house for 14,50,000",
			"Bought the house for $1450000",
			"Paid the card bill of 1,450",
			"Mum's operation is on 12 March",
			"Stays in room 1204",
			"Born 1984",
			"Born nineteen eighty-four",
			"Born on 12/03/1984",
			"Diagnosed 2019-03-12",
			"Had treatment 2019-2023",
			"Takes 50 mg twice a day",
			"Takes 1000mg of vitamin D3 and B12",
			"Takes 100-150 mg",
			"Blood pressure was 128/82",
			"Temperature was 98.6",
			"Walks 10000 steps",
			"Had COVID-19 in 2020",
			"Takes pills at 07:30 and 19:30",
			"Wakes at seven thirty",
			"Has two or three migraines a week",
			"Is twenty-five weeks pregnant",
			"Allergic to codeine",
			"Shares finances with Ana",
			"El alquiler es 1.450 € al mes",
			"Vive en la habitación 1204",
			"Nació en 1984",
			"Toma 50 mg al día",
			"Tiene treinta y uno años",
			"O aluguel é R$ 1.450 por mês",
			"Nasceu em 1984 e toma 50 mg",
			"Le loyer est de 1 450 € par mois",
			"Son père a soixante-dix-sept ans",
			"Sa mère a quatre-vingt-dix-neuf ans",
			"Né en 1984, pièce 1204",
			"Die Miete beträgt 1.450 €",
			"Geboren 1984, Zimmer 1204",
			"Ist fünfundvierzig Jahre alt",
			"L’affitto è 1.450 € al mese",
			"Nato nel 1984, stanza 1204",
			"Аренда 55 000 рублей",
			"Родился в 1984 году, палата 1204",
			"Принимает 50 мг в день",
			"किराया ५५,००० है",
			"जन्म 1984, कमरा 1204",
			"50 मिलीग्राम लेता है",
			"الإيجار ٥٥٬٠٠٠",
			"ولد عام ١٩٨٤ في الغرفة ١٢٠٤",
			"يأخذ ٥٠ ملغ",
			"家賃は55,000円です",
			"1984年生まれ、1204号室",
			"毎日50ミリグラム飲む",
			"월세는 55,000원이야",
			"1984년에 태어났고 1204호에 살아",
			"매일 50밀리그램을 먹어",
			"房租是55,000元",
			"一九八四年出生",
			"1984年3月12日出生，住1204室",
			"每天吃50毫克",
			"",
		},
	} {
		for _, text := range examples {
			if ownerTextHidden(text, false) != hidden {
				t.Errorf("hidden=%t for %q", !hidden, text)
			}
		}
	}
}
func TestOwnerTopicGuesses(t *testing.T) {
	for _, text := range []string{"It is hunter2", "four four one seven"} {
		if ownerTextHidden(text, true) {
			t.Errorf("unexpected exclusion for %q", text)
		}
	}
	for _, text := range []string{"my password", "gate 123", "4111 1111 1111 1111", "door four four one seven"} {
		if !ownerTextHidden(text, true) {
			t.Errorf("unexpected inclusion for %q", text)
		}
	}
}

// Recorded with models.product_memory._listed_for_owner on synthetic health rows.
func TestOwnerPythonRows(t *testing.T) {
	data, err := os.ReadFile("testdata/owner_text.json")
	if err != nil {
		t.Fatal(err)
	}
	var groups []struct {
		Field  string `json:"field"`
		Values []any  `json:"values"`
		Hidden bool   `json:"hidden"`
	}
	if err := json.Unmarshal(data, &groups); err != nil {
		t.Fatal(err)
	}
	for _, group := range groups {
		for _, value := range group.Values {
			f := fields{"sensitivity_labels": []any{"health"}, group.Field: value}
			if hidden := !labelsAllow(f, true); hidden != group.Hidden {
				t.Errorf("%s %#v: want hidden=%t", group.Field, value, group.Hidden)
			}
		}
	}
}
