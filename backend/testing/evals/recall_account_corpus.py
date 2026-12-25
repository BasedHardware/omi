"""One invented account with 150 planted facts, for ``mcp_chat_search_eval --account``. No real user data.

Each fact is ``(language, what was saved, how it is asked for later, the answer)``. The answer
is in the saved text and never in the question, so a result that only echoes the question
cannot score.
"""

from typing import Tuple

Fact = Tuple[str, str, str, str]

# Saved within the newest 100 memories.
RECENT_MEMORIES: Tuple[Fact, ...] = (
    ('en', 'The bike lock combination is 7392.', 'What is my bike lock combination?', '7392'),
    ('en', 'The spare house key is under the blue planter.', 'where did I leave the spare house key', 'blue planter'),
    ('en', 'Mira is allergic to cashews.', 'what is Mira allergic to', 'cashews'),
    ('en', 'The boiler service contract runs with Halvorsen.', 'who has the boiler service contract', 'Halvorsen'),
    ('en', 'The kayak is stored at Pier 14.', 'where is the kayak stored', 'Pier 14'),
    ('en', 'The router password was changed to heronlake.', 'what is the new router password', 'heronlake'),
    ('en', 'Grandma prefers calls after 19:30.', 'when does grandma prefer calls', '19:30'),
    ('en', 'The passport renewal reference is QX-118.', 'passport renewal reference number', 'QX-118'),
    ('en', 'Shoe size for the hiking boots is 43.', 'what size are my hiking boots', '43'),
    ('es', 'El código del garaje es 5520.', '¿Cuál es el código del garaje?', '5520'),
    ('es', 'La llave del trastero está en el cajón verde.', '¿Dónde está la llave del trastero?', 'cajón verde'),
    ('es', 'Lucía es alérgica a las almendras.', '¿A qué es alérgica Lucía?', 'almendras'),
    ('es', 'La cita con la dentista Robles es en la calle Olmo.', '¿Dónde es la cita con la dentista?', 'calle Olmo'),
    ('es', 'El vino favorito de papá es el Mencía.', '¿Cuál es el vino favorito de papá?', 'Mencía'),
    ('es', 'La contraseña del wifi de la oficina es faro-azul.', 'contraseña wifi oficina', 'faro-azul'),
    ('es', 'El fontanero de confianza se llama Iriarte.', '¿Cómo se llama el fontanero?', 'Iriarte'),
    ('ja', '自転車の鍵の番号は8841です。', '自転車の鍵の番号は何ですか', '8841'),
    ('ja', '予備の鍵は植木鉢の下にある。', '予備の鍵はどこですか', '植木鉢'),
    ('ja', '娘は蕎麦アレルギーがある。', '娘のアレルギーは何ですか', '蕎麦'),
    ('ja', '歯医者の予約は水曜日の午後。', '歯医者の予約はいつですか', '水曜日'),
    ('ja', '母の好きな花は紫陽花。', '母の好きな花は何ですか', '紫陽花'),
    ('ja', '会議室の暗証番号は3307。', '会議室の暗証番号を教えて', '3307'),
    ('ja', '車検の予約先は山路自動車。', '車検の予約先はどこですか', '山路自動車'),
    ('en', 'Our wifi installer was called Tobias.', 'what was the wifi installer called', 'Tobias'),
    ('en', 'The violin teacher charges 45 euros a lesson.', 'how much does the violin teacher charge', '45 euros'),
)

# Older than the newest 100, and written to no index yet.
OLDER_MEMORIES: Tuple[Fact, ...] = (
    ('en', 'The storage unit code is 6158.', 'what is the storage unit code', '6158'),
    ('en', 'The cat vet is Dr Okonkwo on Fern Road.', 'who is the cat vet', 'Okonkwo'),
    ('en', 'The best man speech is saved in the folder called Lantern.', 'where is my best man speech', 'Lantern'),
    ('en', 'The guitar was bought from a shop in Leeds.', 'where did I buy the guitar', 'Leeds'),
    ('en', 'The accountant is Priya Raman.', 'who is my accountant', 'Priya Raman'),
    ('en', 'Blood type is O negative.', 'what is my blood type', 'O negative'),
    ('en', 'The cabin is booked under the name Falk.', 'which name is the cabin booked under', 'Falk'),
    ('en', 'The sourdough starter is named Gerald.', 'name of the sourdough starter', 'Gerald'),
    ('en', 'The car insurance policy ends on 14 March.', 'when does the car insurance policy end', '14 March'),
    ('en', 'The library card pin is 2094.', 'library card pin', '2094'),
    ('en', 'The favourite tea is lapsang souchong.', 'what is my favourite tea', 'lapsang'),
    ('en', 'The upstairs neighbour is Anselm.', 'what is the upstairs neighbour called', 'Anselm'),
    ('en', 'The winter tyres are kept at Brandt garage.', 'where are the winter tyres kept', 'Brandt'),
    ('es', 'El número de socio del gimnasio es 90417.', '¿Cuál es mi número de socio del gimnasio?', '90417'),
    ('es', 'La veterinaria del perro se llama Quintana.', '¿Cómo se llama la veterinaria del perro?', 'Quintana'),
    ('es', 'La receta de croquetas está en el cuaderno rojo.', '¿Dónde está la receta de croquetas?', 'cuaderno rojo'),
    ('es', 'El hotel de Cádiz se llama Miramar.', '¿Cómo se llama el hotel de Cádiz?', 'Miramar'),
    ('es', 'La talla de zapatos de Mateo es la 36.', '¿Qué talla de zapatos usa Mateo?', '36'),
    ('es', 'El profesor de piano es Benavides.', '¿Quién es el profesor de piano?', 'Benavides'),
    ('es', 'La garantía de la lavadora vence en octubre.', '¿Cuándo vence la garantía de la lavadora?', 'octubre'),
    ('es', 'El seguro de viaje es el plan Horizonte.', '¿Qué plan de seguro de viaje tengo?', 'Horizonte'),
    ('es', 'La abuela nació en Teruel.', '¿Dónde nació la abuela?', 'Teruel'),
    ('es', 'El gato se llama Bigotes.', '¿Cómo se llama el gato?', 'Bigotes'),
    ('es', 'La bicicleta está en el sótano de Marta.', '¿Dónde está la bicicleta?', 'sótano'),
    ('ja', '図書館カードの暗証番号は7715。', '図書館カードの暗証番号は何ですか', '7715'),
    ('ja', '犬の名前は小麦。', '犬の名前は何ですか', '小麦'),
    ('ja', '血液型はAB型。', '私の血液型は何ですか', 'AB'),
    ('ja', '祖父の出身地は函館。', '祖父の出身地はどこですか', '函館'),
    ('ja', '冬用タイヤは倉庫に預けた。', '冬用タイヤはどこですか', '倉庫'),
    ('ja', '結婚記念日は十月九日。', '結婚記念日はいつですか', '十月九日'),
    ('ja', '担当の税理士は早瀬さん。', '税理士は誰ですか', '早瀬'),
    ('ja', 'ピアノの先生は水野先生。', 'ピアノの先生は誰ですか', '水野'),
    ('ja', '保険証は青い封筒に入れた。', '保険証はどこですか', '青い封筒'),
    ('ja', 'スーツケースの番号は052。', 'スーツケースの番号は', '052'),
    ('ja', '弟の靴のサイズは27センチ。', '弟の靴のサイズは', '27'),
)

# Older than the newest 1,000, and in the keyword index. Every second one is still short-term.
INDEXED_MEMORIES: Tuple[Fact, ...] = (
    ('en', 'The telescope was a gift from Uncle Rufus.', 'who gave me the telescope', 'Rufus'),
    ('en', 'The allotment plot number is 27B.', 'allotment plot number', '27B'),
    ('en', 'The espresso machine model is Silvano.', 'which model is the espresso machine', 'Silvano'),
    ('en', 'The scuba certificate was earned in Dahab.', 'where did I get my scuba certificate', 'Dahab'),
    ('es', 'El trineo se compró en Jaca.', '¿Dónde se compró el trineo?', 'Jaca'),
    ('es', 'La máquina de coser es una Alfa antigua.', '¿Qué marca es la máquina de coser?', 'Alfa'),
    ('es', 'El álbum de boda está en casa de Inés.', '¿Dónde está el álbum de boda?', 'Inés'),
    ('es', 'El telescopio lo guarda Ramiro.', '¿Quién guarda el telescopio?', 'Ramiro'),
    ('ja', '天体望遠鏡は叔父からもらった。', '天体望遠鏡', '叔父'),
    ('ja', 'ミシンは祖母のもの。', 'ミシン', '祖母'),
)

# Older than the newest 1,000, and in no index: nothing can find these, so the answer must say so.
UNREACHABLE_MEMORIES: Tuple[Fact, ...] = (
    ('en', 'The first apartment was on Juniper Street.', 'where was my first apartment', 'Juniper'),
    ('en', 'The chess club met in room 12.', 'which room did the chess club meet in', 'room 12'),
    ('es', 'El primer coche fue un Seat amarillo.', '¿Cuál fue el primer coche?', 'amarillo'),
    ('ja', '最初の会社は川沿いの桜井商事。', '最初の会社はどこですか', '桜井商事'),
    ('ja', '卒業旅行は屋久島だった。', '卒業旅行はどこでしたか', '屋久島'),
)

# Open tasks: the first five are among the newest 100, the last three past the newest 1,000.
OPEN_TASKS: Tuple[Fact, ...] = (
    ('en', 'Return the drill to Osvaldo', 'return the drill', 'Osvaldo'),
    ('en', 'Send the signed lease to Whitcombe', 'signed lease', 'Whitcombe'),
    ('es', 'Pagar la multa en el ayuntamiento de Soria', 'pagar la multa', 'Soria'),
    ('ja', '確定申告の書類を早瀬さんに送る', '確定申告の書類', '早瀬'),
    ('en', 'Order a replacement visor from Kestrel', 'replacement visor', 'Kestrel'),
    ('en', 'Renew the canoe permit at Lake Orrin', 'canoe permit', 'Orrin'),
    ('en', 'Book the chimney sweep Hallam', 'chimney sweep', 'Hallam'),
    ('en', 'Give the borrowed tent back to Yusuf', 'borrowed tent', 'Yusuf'),
    ('en', 'Ask Delphine about the attic insulation', 'attic insulation', 'Delphine'),
    ('en', 'Scan the birth certificate for the Porto office', 'scan birth certificate', 'Porto'),
    ('en', 'Replace the smoke alarm battery with a CR123', 'smoke alarm battery', 'CR123'),
    ('en', 'Cancel the Marlowe magazine subscription', 'cancel magazine subscription', 'Marlowe'),
    ('en', 'Pick up the framed print from Gallery Nine', 'framed print', 'Gallery Nine'),
    ('en', 'Thank Ottoline for the recommendation letter', 'recommendation letter', 'Ottoline'),
    ('es', 'Renovar el carné de conducir en Lugo', 'renovar carné de conducir', 'Lugo'),
    ('es', 'Devolver la escalera a Fermín', 'devolver la escalera', 'Fermín'),
    ('es', 'Reservar mesa en el restaurante Alameda', 'reservar mesa restaurante', 'Alameda'),
    ('es', 'Llamar al seguro por la gotera con el parte 771', 'seguro gotera', '771'),
    ('es', 'Comprar entradas para el museo Sorolla', 'comprar entradas museo', 'Sorolla'),
    ('ja', '梯子を吉田さんに返す', '梯子を返す', '吉田'),
    ('ja', '煙突の掃除を予約する電話 0120', '煙突の掃除', '0120'),
    ('ja', '免許の更新は鮫洲で', '免許の更新', '鮫洲'),
    ('ja', '屋根の修理を川本工務店に頼む', '屋根の修理', '川本工務店'),
    ('en', 'Sharpen the lawnmower blade at Corrigan', 'lawnmower blade', 'Corrigan'),
    ('es', 'Vender el piano vertical a Leandro', 'vender el piano', 'Leandro'),
    ('ja', '古い自転車を三宅さんに譲る', '古い自転車', '三宅'),
)

# Finished tasks: the first two are among the newest 50 finished, the last two are not.
FINISHED_TASKS: Tuple[Fact, ...] = (
    ('en', 'Mail the warranty card to Brixton', 'warranty card', 'Brixton'),
    ('es', 'Llevar el reloj a la relojería Vidal', 'llevar el reloj', 'Vidal'),
    ('en', 'Drop the costume off at Pemberton', 'drop off costume', 'Pemberton'),
    ('ja', '指輪の修理を白石に出す', '指輪の修理', '白石'),
)

# Said aloud in a conversation whose title and summary do not mention it.
SPOKEN: Tuple[Fact, ...] = (
    ('en', 'The gate opens with the code four four one nine.', 'gate opens', 'four four one nine'),
    ('en', 'My sister moved to Tallinn last spring.', 'my sister moved', 'Tallinn'),
    ('en', 'The plumber said the leak is behind the pantry.', 'plumber said', 'behind the pantry'),
    ('en', 'We agreed that the deposit is nine hundred.', 'the deposit', 'nine hundred'),
    ('en', 'The recipe needs a pinch of saffron.', 'the recipe needs', 'saffron'),
    ('en', 'Her flight lands at Gdansk.', 'her flight lands', 'Gdansk'),
    ('en', 'The landlord wants the hedge trimmed by Easter.', 'landlord wants', 'Easter'),
    ('es', 'La reunión de vecinos es en el portal siete.', 'reunión de vecinos', 'portal siete'),
    ('es', 'El tren de Pablo llega a Zaragoza.', 'tren de Pablo', 'Zaragoza'),
    ('es', 'La mudanza cuesta seiscientos euros.', 'la mudanza cuesta', 'seiscientos'),
    ('es', 'Mi primo trabaja en el astillero.', 'mi primo trabaja', 'astillero'),
    ('es', 'La llave de agua está detrás del horno.', 'llave de agua', 'detrás del horno'),
    ('es', 'El regalo para Elena es una brújula.', 'regalo para Elena', 'brújula'),
    ('es', 'La alarma se apaga con el dos ocho seis.', 'la alarma se apaga', 'dos ocho seis'),
    ('ja', '姉は去年の春に札幌へ引っ越した。', '姉は去年の春', '札幌'),
    ('ja', '水漏れの場所は台所の裏です。', '水漏れの場所', '台所の裏'),
    ('ja', '敷金は九万円で決まりました。', '敷金は', '九万円'),
    ('ja', '隠し味は柚子胡椒です。', '隠し味は', '柚子胡椒'),
    ('ja', '便の到着は福岡空港です。', '便の到着', '福岡空港'),
    ('ja', '大家さんの電話は夜八時以降がいい。', '大家さんの電話', '夜八時'),
    ('ja', '贈り物は万年筆にしよう。', '贈り物は', '万年筆'),
)

# Conversations found by title and summary. Every second one was stored without a category.
TITLED: Tuple[Fact, ...] = (
    ('en', 'Kitchen renovation: the tiles come from Azulera.', 'kitchen renovation tiles', 'Azulera'),
    ('en', 'Marathon training: the long run is on Sundays.', 'marathon training plan', 'Sundays'),
    ('en', 'Mortgage call: the fixed rate is 3.4 percent.', 'mortgage call fixed rate', '3.4 percent'),
    ('en', 'Birthday planning: the cake is from Ludo.', 'birthday planning cake', 'Ludo'),
    ('en', 'Podcast interview: the guest was Ingrid Solberg.', 'podcast interview guest', 'Solberg'),
    ('en', 'Garden redesign: the pond moves to the north side.', 'garden redesign pond', 'north side'),
    ('en', 'Visa appointment: bring the form DS-88.', 'visa appointment form', 'DS-88'),
    ('en', 'Choir rehearsal: the concert piece is Spiegel.', 'choir rehearsal concert', 'Spiegel'),
    ('es', 'Reforma del baño: la bañera la instala Ferrer.', 'reforma del baño bañera', 'Ferrer'),
    ('es', 'Viaje a Lisboa: el vuelo sale a las 7:15.', 'viaje a Lisboa vuelo', '7:15'),
    ('es', 'Clase de cerámica: el horno cierra los lunes.', 'clase de cerámica horno', 'lunes'),
    ('es', 'Reunión del colegio: la tutora es Paredes.', 'reunión del colegio tutora', 'Paredes'),
    ('es', 'Compra del coche: el concesionario es Norauto.', 'compra del coche concesionario', 'Norauto'),
    ('es', 'Cena familiar: Rosa trae la tarta de queso.', 'cena familiar tarta', 'Rosa'),
    ('es', 'Ensayo de teatro: el estreno es el 21 de mayo.', 'ensayo de teatro estreno', '21 de mayo'),
    ('es', 'Consulta médica: la dosis es de 5 mg.', 'consulta médica dosis', '5 mg'),
    ('ja', '台所リフォーム: タイルは青に決定。', '台所リフォームのタイル', '青'),
    ('ja', '旅行計画: 宿は松風荘。', '旅行計画の宿はどこ', '松風荘'),
    ('ja', '面接練習: 担当は北川さん。', '面接練習の担当', '北川'),
    ('ja', '引っ越し相談: 業者は丸山運送。', '引っ越しの業者', '丸山運送'),
    ('ja', '誕生日会準備: ケーキは抹茶味。', '誕生日会のケーキ', '抹茶'),
    ('ja', '町内会会議: 会費は二千円。', '町内会の会費', '二千円'),
    ('ja', '英語授業: 教科書は第三版。', '英語の教科書', '第三版'),
    ('ja', '釣り旅: 港は銚子。', '釣り旅の港', '銚子'),
)
