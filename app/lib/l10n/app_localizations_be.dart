// ignore: unused_import
import 'package:intl/intl.dart' as intl;
import 'app_localizations.dart';

// ignore_for_file: type=lint

/// The translations for Belarusian (`be`).
class AppLocalizationsBe extends AppLocalizations {
  AppLocalizationsBe([String locale = 'be']) : super(locale);

  @override
  String get chunkTimelineSharing => 'Абагульваць справаздачы аб надзейнасці запісу';

  @override
  String get chunkTimelineSharingDescription =>
      'Адпраўляйце час запісу, стан запампоўвання і прылады ў падтрымку Omi, каб дапамагчы знайсці прычыну знікнення запісаў. Справаздачы не ўключаюць аўдыя і расшыфроўкі.';

  @override
  String get sessionExpiredSignInAgain => 'Сеанс скончыўся — увайдзіце зноў.';

  @override
  String get appTitle => 'Omi';

  @override
  String get conversationTab => 'Размова';

  @override
  String get transcriptTab => 'Транскрыпцыя';

  @override
  String get actionItemsTab => 'Задачы';

  @override
  String get deleteConversationTitle => 'Выдаліць размову?';

  @override
  String get conversationDeleteCloudWarning =>
      'Воблачныя копіі выдаляюцца з вашага ўліковага запісу і ўсіх сінхранізаваных прылад. Пасля заканчэння часу на адмену выдаленне незваротнае.';

  @override
  String get deleteConversationMessage =>
      'Звязаныя задачы, аўдыязапісы і ўспаміны таксама выдаляюцца. Успаміны, якія вы напісалі ці змянілі, застануцца.';

  @override
  String get confirm => 'Пацвердзіць';

  @override
  String get cancel => 'Скасаваць';

  @override
  String get ok => 'Ладна';

  @override
  String get delete => 'Выдаліць';

  @override
  String get add => 'Дадаць';

  @override
  String get update => 'Абнавіць';

  @override
  String get save => 'Захаваць';

  @override
  String get edit => 'Рэдагаваць';

  @override
  String get close => 'Закрыць';

  @override
  String get clear => 'Ачысціць';

  @override
  String get copyTranscript => 'Скапіяваць транскрыпцыю';

  @override
  String get copySummary => 'Скапіяваць рэзюмэ';

  @override
  String get copyConversationId => 'Скапіраваць ID размовы';

  @override
  String get conversationIdCopied => 'ID размовы скапіраваны ў буфер абмену';

  @override
  String get testPrompt => 'Тэставаць запыт';

  @override
  String get reprocessConversation => 'Перапрацаваць размову';

  @override
  String get deleteConversation => 'Выдаліць размову';

  @override
  String get contentCopied => 'Змесціва скапіяванае ў буфер абмену';

  @override
  String get failedToUpdateStarred => 'Не атрымалася абнавіць статус адзнакі.';

  @override
  String get conversationUrlNotShared => 'URL размовы не атрымалася даліться.';

  @override
  String get errorProcessingConversation => 'Памылка пры перапрацоўцы размовы. Спрабуйце яшчэ раз пазней.';

  @override
  String get noInternetConnection => 'Няма падключэння да інтэрнету';

  @override
  String get unableToDeleteConversation => 'Не атрымалася выдаліць размову';

  @override
  String get somethingWentWrong => 'Нешто пайшло не так! Спрабуйце яшчэ раз пазней.';

  @override
  String get copyErrorMessage => 'Скапіяваць повідомленне об памылцы';

  @override
  String get errorCopied => 'Повідомленне об памылцы скапіяванае ў буфер абмену';

  @override
  String get remaining => 'Звесткі';

  @override
  String get loading => 'Загрузка…';

  @override
  String get loadingDuration => 'Загрузка тычасалікі…';

  @override
  String secondsCount(int count) {
    return '$count секунд';
  }

  @override
  String get people => 'Людзі';

  @override
  String get addNewPerson => 'Дадаць новую асобу';

  @override
  String get editPerson => 'Рэдагаваць асобу';

  @override
  String get createPersonHint => 'Стварыце новую асобу і навучыце Omi распазнаваць яе голас!';

  @override
  String get speechProfile => 'Галасавы профіль';

  @override
  String sampleNumber(int number) {
    return 'Узор $number';
  }

  @override
  String get settings => 'Параметры';

  @override
  String get language => 'Мова';

  @override
  String get selectLanguage => 'Выберыце мову';

  @override
  String get deleting => 'Выданне…';

  @override
  String get pleaseCompleteAuthentication => 'Завершыце аўтэнтыфікацыю ў браўзеры. Пасля гэтага вярніцеся ў дадатак.';

  @override
  String get failedToStartAuthentication => 'Не атрымалася пачаць аўтэнтыфікацыю';

  @override
  String get importStarted => 'Імпорт пачаўся! Вы атрымаеце ўведамленне пасля завяршэння.';

  @override
  String get failedToStartImport => 'Не атрымалася пачаць імпорт. Спрабуйце яшчэ раз.';

  @override
  String get couldNotAccessFile => 'Не атрымалася атрымаць доступ да выбранага файла';

  @override
  String get askOmi => 'Запытаць Omi';

  @override
  String get done => 'Готава';

  @override
  String get disconnected => 'Адключана';

  @override
  String get searching => 'Поіск';

  @override
  String get connectDevice => 'Падключыць прыладу';

  @override
  String get monthlyLimitReached => 'Вы дасягнулі месячнага лімітэ.';

  @override
  String get checkUsage => 'Праверыць выкарыстанне';

  @override
  String get syncingRecordings => 'Сінхранізацыя запісаў';

  @override
  String get recordingsToSync => 'Запісы для сінхранізацыі';

  @override
  String get allCaughtUp => 'Усё адноўлена';

  @override
  String get sync => 'Сінхранізаваць';

  @override
  String get pendantUpToDate => 'Прывеска абнаўлена';

  @override
  String get allRecordingsSynced => 'Усе запісы сінхранізаваны';

  @override
  String get syncingInProgress => 'Сінхранізацыя ў прагрэсе';

  @override
  String get readyToSync => 'Готава да сінхранізацыі';

  @override
  String get tapSyncToStart => 'Націсніце \"Сінхранізаваць\", каб пачаць';

  @override
  String get pendantStopQuestionTitle => 'Чаму вы перасталі насіць падвеску?';

  @override
  String get pendantStopReasonUncomfortable => 'Нязручная для нашэння';

  @override
  String get pendantStopReasonHabit => 'Я забываў або так і не прывык';

  @override
  String get pendantStopReasonCharging => 'Зараджанне нязручнае';

  @override
  String get pendantStopReasonValue => 'Недастаткова карысная';

  @override
  String get pendantStopReasonDevice => 'Праблема з прыладай';

  @override
  String get pendantStopReasonOther => 'Іншае';

  @override
  String get pendantStopOptionalNote => 'Дадайце заўвагу (неабавязкова)';

  @override
  String get pendantStopSendNote => 'Даслаць заўвагу';

  @override
  String get pendantStopQuestionThanks => 'Дзякуй, што падзяліліся сваім водгукам';

  @override
  String get pendantNotConnected => 'Прывеска не падключана. Падключыцеся для сінхранізацыі.';

  @override
  String get everythingSynced => 'Усё ўжо сінхранізавана.';

  @override
  String get recordingsNotSynced => 'У вас ёсць запісы, якія яшчэ не сінхранізаваны.';

  @override
  String get syncingBackground => 'Мы будзем сінхранізаваць вашы запісы ў фонавым рэжыме.';

  @override
  String get noConversationsYet => 'Пакі нета размоў';

  @override
  String get noStarredConversations => 'Пакі нета адзначаных размоў';

  @override
  String get starConversationHint => 'Каб адзначыць размову, адкрыйце яе і націсніце значок зоркі ў загаловку.';

  @override
  String get searchConversations => 'Поіск размоў';

  @override
  String selectedCount(int count) {
    return '$count выбрана';
  }

  @override
  String get merge => 'Аб\'яднаць';

  @override
  String get mergeConversations => 'Аб\'яднаць размовы';

  @override
  String mergeConversationsMessage(int count) {
    return 'Гэта аб\'яднае $count размоў у адну. Арыгінальныя размовы будуць выдалены, і іх нельга будзе аднавіць.';
  }

  @override
  String get mergingInBackground => 'Аб\'яднанне ў фонавым рэжыме. Гэта можа заняць хвіліну.';

  @override
  String get failedToStartMerge => 'Не атрымалася пачаць аб\'яднанне';

  @override
  String get askAnything => 'Запытайцеся чаго-небудзь';

  @override
  String get noMessagesYet => 'Пакі нета паведамленняў!\nЧаму б вам не пачаць размову?';

  @override
  String get deletingMessages => 'Выданне вашых паведамленняў з памяці Omi…';

  @override
  String get messageCopied => '✨ Паведамленне скапіяванае ў буфер абмену';

  @override
  String get cannotReportOwnMessage => 'Вы не можаце скаржыцца на вашыя паведамленні.';

  @override
  String get reportMessage => 'Скаржыцца на паведамленне';

  @override
  String get reportMessageConfirm => 'Паскардзіцца на гэта паведамленне?';

  @override
  String get messageReported => 'Паведамленне скаржыцца паспяхова.';

  @override
  String get thankYouFeedback => 'Дзякуй за ваш адзнагадзенне!';

  @override
  String get clearChat => 'Ачысціць чат';

  @override
  String get clearChatConfirm => 'Усе паведамленні ў гэтым чаце будуць выдалены. Гэта нельзя адмяніць.';

  @override
  String get maxFilesLimit => 'Вы можаце загрузіць толькі 4 файлы адначасова';

  @override
  String get chatWithOmi => 'Чатаваць з Omi';

  @override
  String get apps => 'Дадатыі';

  @override
  String get noAppsFound => 'Дадатыі не знойдзены';

  @override
  String get tryAdjustingSearch => 'Спрабуйце адправіць поіск або фільтры';

  @override
  String get createYourOwnApp => 'Стварыце свой дадатак';

  @override
  String get searchApps => 'Поіск дадатаў';

  @override
  String get myApps => 'Створана мной';

  @override
  String get installedApps => 'Усталяваныя дадатыі';

  @override
  String get unableToFetchApps =>
      'Не атрымалася загрузіць дадатыі :(\n\nПрацяніце вашае падключэнне да інтэрнету і спрабуйце яшчэ раз.';

  @override
  String get aboutOmi => 'Пра Omi';

  @override
  String get privacyPolicy => 'Палітыка прыватнасці';

  @override
  String get visitWebsite => 'Наведаць вебсайт';

  @override
  String get helpOrInquiries => 'Дапамога або запыты?';

  @override
  String get joinCommunity => 'Далучыцеся да грамады!';

  @override
  String get deleteAccountTitle => 'Выдаліць рахунак';

  @override
  String get deleteAccountConfirm => 'Вы ўпэўнены, што хочаце выдаліць ваш рахунак?';

  @override
  String get cannotBeUndone => 'Гэта нельга адмяніць.';

  @override
  String get allDataErased => 'Вашы ўспаміны і размовы будуць сцёртыя.';

  @override
  String get appsDisconnected => 'Вашы праграмы і інтэграцыі будуць адключаныя.';

  @override
  String get exportBeforeDelete =>
      'Вы можаце экспартаваць вашы дадзеныя да выдалення рахунка, але пасля выдалення ўспаміны нельга будзе адноўіць.';

  @override
  String get deleteAccountCheckbox =>
      'Я разумею, што выданне мага рахунка перманентна і ўсе дадзеныя, уключаючы ўспаміны і размовы, будуць страчаны і не могуць быць адноўлены.';

  @override
  String get areYouSure => 'Вы ўпэўнены?';

  @override
  String get deleteAccountFinal =>
      'Гэта дзеянне незаўратна і безвяртана выдаліць ваш рахунак і ўсе звязаныя дадзеныя. Вы ўпэўнены, што хочаце перайсці да гэтага?';

  @override
  String get deleteNow => 'Выдаліць зараз';

  @override
  String get goBack => 'Вярніцца';

  @override
  String get checkBoxToConfirm =>
      'Адзначце поле, каб пацвердзіць, што вы разумееце, што выданне вашага рахунка перманентна і незаўратна.';

  @override
  String get profile => 'Профіль';

  @override
  String get name => 'Імя';

  @override
  String get email => 'Электронная пошта';

  @override
  String get customVocabulary => 'Дап. слоўнік';

  @override
  String get identifyingOthers => 'Распазнаванне іншых';

  @override
  String get paymentMethods => 'Спосабы аплаты';

  @override
  String get conversationDisplay => 'Дысплей размовы';

  @override
  String get dataPrivacy => 'Прыватнасць дадзеных';

  @override
  String get userId => 'ID карыстальніка';

  @override
  String get notSet => 'Не ўсталявана';

  @override
  String get userIdCopied => 'ID карыстальніка скапіяваны ў буфер абмену';

  @override
  String get systemDefault => 'Па змаўчанні сістэмы';

  @override
  String get planAndUsage => 'План і выкарыстанне';

  @override
  String get offlineSync => 'Аўтаномная сінхранізацыя';

  @override
  String get autoSync => 'Аўтасінхранізацыя';

  @override
  String get autoSyncDescription => 'Аўтаматычна сінхранізаваць офлайн-запісы пры падключэнні прылады';

  @override
  String get omiButtonActions => 'Дзеянні кнопкі Omi';

  @override
  String get deviceSettings => 'Параметры прылады';

  @override
  String get integrations => 'Інтэграцыі';

  @override
  String get suggestFeature => 'Прапанаваць функцыю';

  @override
  String get helpCenter => 'Центр дапамогі';

  @override
  String get developerSettings => 'Параметры распрацоўніка';

  @override
  String get getOmiForMac => 'Атрымаць Omi для Mac';

  @override
  String get referralProgram => 'Праграма рэферальнага маркетынгу';

  @override
  String get signOut => 'Выйсці';

  @override
  String get appAndDeviceCopied => 'Дасьведамленні пра дадатак і прыладу скапіяваны';

  @override
  String get wrapped2025 => 'Wrapped 2025';

  @override
  String get yourPrivacyYourControl => 'Ваша прыватнасць, ваша кантроль';

  @override
  String get learnMore => 'Даведацца больш…';

  @override
  String get dataProtectionLevel => 'Ўзровень абароны дадзеных';

  @override
  String get appAccess => 'Доступ дадатка';

  @override
  String get appAccessDesc =>
      'Наступныя дадатыі могуць атрымаць доступ да вашых дадзеных. Націсніце на дадатак, каб кантраляваць яго дазволы.';

  @override
  String get noAppsExternalAccess => 'Ні адзін з установленых дадатаў не мае зовнішняга доступу да вашых дадзеных.';

  @override
  String get deviceName => 'Імя прылады';

  @override
  String get deviceId => 'ID прылады';

  @override
  String get firmware => 'Мікрапраграмнае забеспячэнне';

  @override
  String get sdCardSync => 'Сінхранізацыя SD карты';

  @override
  String get hardwareRevision => 'Ревізія апаратнага забеспячэння';

  @override
  String get modelNumber => 'Номар мадэлі';

  @override
  String get manufacturer => 'Вытворца';

  @override
  String get doubleTap => 'Двайны дотык';

  @override
  String get ledBrightness => 'Яркасць LED';

  @override
  String get micGain => 'Узмацненне мікрафона';

  @override
  String get disconnect => 'Адключыць';

  @override
  String get forgetDevice => 'Забыць прыладу';

  @override
  String get chargingIssues => 'Праблемы з зарадкай';

  @override
  String get disconnectDevice => 'Адключыць прыладу';

  @override
  String get unpairDevice => 'Адключыць прыладу ад пары';

  @override
  String get unpairAndForget => 'Адключыць і забыць прыладу';

  @override
  String get deviceDisconnectedMessage => 'Ваш Omi быў адключаны 😔';

  @override
  String get deviceUnpairedMessage =>
      'Прылада адключана ад пары. Перайдзіце ў Параметры > Bluetooth і забудзьцеся прыладе, каб завяршыць адключэнне ад пары.';

  @override
  String get unpairDialogTitle => 'Адключыць прыладу ад пары';

  @override
  String get unpairDialogMessage =>
      'Гэта адключыць прыладу ад пары, каб яе можна было падключыць да іншага тэлефона. Вы павінны будзеце перайсці ў Параметры > Bluetooth і забыць прыладу, каб завяршыць працэс.';

  @override
  String get deviceLastKnownLocation => 'Апошняе вядомае месцазнаходжанне';

  @override
  String get deviceApproximateLocation => 'Прыблізкае апошняе месцазнаходжанне';

  @override
  String deviceLastSeenWhen(String when) {
    return 'Апошняя сувязь: $when';
  }

  @override
  String get deviceLastSeenJustNow => 'Апошняя сувязь: толькі што';

  @override
  String deviceLocationSavedWhen(String when) {
    return 'Месцазнаходжанне захавана $when, да адключэння прылады';
  }

  @override
  String get openInMaps => 'Адкрыць у мапах';

  @override
  String get deviceSaveLastLocation => 'Захаваць апошняе месцазнаходжанне';

  @override
  String get deviceSaveLastLocationDesc =>
      'Дайце доступ да месцазнаходжання, каб убачыць, дзе ваша прылада адключыцца ў наступны раз.';

  @override
  String get deviceNotConnected => 'Прылада не падключана';

  @override
  String get connectDeviceMessage =>
      'Падключыце вашу прыладу Omi, каб атрымаць доступ\nдаа параметраў прылады і персанолізацыі';

  @override
  String get deviceInfoSection => 'Інфармацыя пра прыладу';

  @override
  String get customizationSection => 'Персаналізацыя';

  @override
  String get hardwareSection => 'Апаратнае забеспячэнне';

  @override
  String get v2Undetected => 'Афлайн-сінхранізацыя недаступная';

  @override
  String get v2UndetectedMessage =>
      'Для афлайн-сінхранізацыі патрабуецца падключаная прылада Omi з SD-картай памяці. Ваша бягучая прылада гэта не падтрымлівае.';

  @override
  String get endConversation => 'Завяршыць размову';

  @override
  String get pauseResume => 'Паўза / Абнавіць';

  @override
  String get starConversation => 'Адзначыць размову';

  @override
  String get doubleTapAction => 'Дзеянне двойнага дотыку';

  @override
  String get endAndProcess => 'Завяршыць і перапрацаваць размову';

  @override
  String get pauseResumeRecording => 'Паўза / Абнавіць запіс';

  @override
  String get starOngoing => 'Адзначыць тэкущую размову';

  @override
  String get off => 'Адключена';

  @override
  String get max => 'Макс';

  @override
  String get mute => 'Цьміць';

  @override
  String get quiet => 'Квітка';

  @override
  String get normal => 'Обычна';

  @override
  String get high => 'Высока';

  @override
  String get micGainDescMuted => 'Мікрафон адключаны';

  @override
  String get micGainDescLow => 'Вельмі квітка - для гучных асяродзьдзяў';

  @override
  String get micGainDescModerate => 'Квітка - для умеранага шуму';

  @override
  String get micGainDescNeutral => 'Нейтральна - збалансавана запіс';

  @override
  String get micGainDescSlightlyBoosted => 'Трохі ўзмацнена - звычайнае выкарыстанне';

  @override
  String get micGainDescBoosted => 'Узмацнена - для цішкх асяродзьдзяў';

  @override
  String get micGainDescHigh => 'Высока - для вельмі далёкіх або мяккіх голасаў';

  @override
  String get micGainDescVeryHigh => 'Вельмі высока - для вельмі цішкх крыніц';

  @override
  String get micGainDescMax => 'Максімум - выкарыстоўваць з асцярожнасцю';

  @override
  String get developerSettingsTitle => 'Параметры распрацоўніка';

  @override
  String get saving => 'Захаванне…';

  @override
  String get beta => 'БЕТА';

  @override
  String get transcription => 'Транскрыпцыя';

  @override
  String get conversationTimeout => 'Тайм-аут размовы';

  @override
  String get conversationTimeoutConfig => 'Колькі часу Omi чакае ў цішыні, перш чым завяршыць размову';

  @override
  String get importData => 'Імпартаваць дадзеныя';

  @override
  String get debugDiagnostics => 'Адладка і дыягностыка';

  @override
  String get endpointUrl => 'URL канчатка';

  @override
  String get noApiKeys => 'Пакі API ключаў няма';

  @override
  String get createKeyToStart => 'Стварыце ключ, каб пачаць';

  @override
  String get createKey => 'Стварыць ключ';

  @override
  String get docs => 'Дакументацыя';

  @override
  String get yourOmiInsights => 'Вашы ўсвідомленні Omi';

  @override
  String get today => 'Сёння';

  @override
  String get thisMonth => 'Гэты месяц';

  @override
  String get thisYear => 'Гэты год';

  @override
  String get allTime => 'Ўсё час';

  @override
  String get noActivityYet => 'Пакі няма дзеяння';

  @override
  String get startConversationToSeeInsights =>
      'Пачніце размову з Omi\nкаб убачыць вашыя ўсвідомленні выкарыстання тут.';

  @override
  String get listening => 'Слуханне';

  @override
  String get listeningSubtitle => 'Усяго часу Omi актыўна слуша.';

  @override
  String get understanding => 'Разуменне';

  @override
  String get providing => 'Абеспячэнне';

  @override
  String get providingSubtitle => 'Задачы і нататкі, захопленыя аўтаматычна.';

  @override
  String get remembering => 'Запамінанне';

  @override
  String get unlimitedPlan => 'Omi Pro';

  @override
  String get managePlan => 'Кантраляваць план';

  @override
  String cancelAtPeriodEnd(String date) {
    return 'Ваш план скасуецца на $date.';
  }

  @override
  String get basicPlan => 'Бясплатны план';

  @override
  String usageLimitMessage(String used, int limit) {
    return '$used з $limit хвілін выкарыстана';
  }

  @override
  String get upgrade => 'Абнавіць';

  @override
  String get upgradeToUnlimited => 'Абнавіць да Omi Pro';

  @override
  String basicPlanDesc(int limit) {
    return 'Ваш план ўключае $limit бясплатных хвілін у месяц. Абнавіце, каб атрымаць неабмежаваны доступ.';
  }

  @override
  String get shareStatsMessage => 'Раздзеляюся мая статыстыкай Omi! (omi.me - ваш заўсёды ўключаны AI ассістэнт)';

  @override
  String get sharePeriodToday => 'Сёння, Omi:';

  @override
  String get sharePeriodMonth => 'Гэты месяц, Omi:';

  @override
  String get sharePeriodYear => 'Гэты год, Omi:';

  @override
  String get sharePeriodAllTime => 'Да гэтага пункта, Omi:';

  @override
  String shareStatsListened(String minutes) {
    return '🎧 Слуша $minutes хвілін';
  }

  @override
  String shareStatsWords(String words) {
    return '🧠 Разумеў $words слоў';
  }

  @override
  String shareStatsInsights(String count) {
    return '✨ Забяспечыў $count ўсвідомленняў';
  }

  @override
  String shareStatsMemories(String count) {
    return '📚 Запамінаў $count ўспаміны';
  }

  @override
  String get debugLogs => 'Лагі адладкі';

  @override
  String get debugLogsAutoDelete => 'Аўтаматычна выдаляюцца пасля 3 дзён.';

  @override
  String get noLogFilesFound => 'Файлы логаў не знойдзены.';

  @override
  String get omiDebugLog => 'Лог адладкі Omi';

  @override
  String get logShared => 'Лог раздзелены';

  @override
  String get selectLogFile => 'Выберыце файл логу';

  @override
  String get shareLogs => 'Раздзеліцеся логамі';

  @override
  String get debugLogCleared => 'Лог адладкі ачышчены';

  @override
  String get exportStarted => 'Экспорт пачаўся. Гэта можа заняць нешто секунд…';

  @override
  String get exportAllData => 'Экспартаваць усе дадзеныя';

  @override
  String get exportDataDesc => 'Экспартаваць размовы ў JSON файл';

  @override
  String get exportedConversations => 'Экспартаваныя размовы з Omi';

  @override
  String get exportShared => 'Экспорт раздзелены';

  @override
  String get deleteKnowledgeGraphTitle => 'Выдаліць граф ведаў?';

  @override
  String get knowledgeGraphDeleted => 'Граф ведаў выдалены';

  @override
  String deleteGraphFailed(String error) {
    return 'Не атрымалася выдаліць граф: $error';
  }

  @override
  String get deleteKnowledgeGraph => 'Выдаліць граф ведаў';

  @override
  String get mcp => 'MCP';

  @override
  String get mcpServer => 'MCP сервер';

  @override
  String get mcpServerDesc => 'Падключыце AI ассістэнтаў да вашых дадзеных';

  @override
  String get serverUrl => 'URL сервера';

  @override
  String get urlCopied => 'URL скапіяваны';

  @override
  String get apiKeyAuth => 'Аўтэнтыфікацыя API ключа';

  @override
  String get header => 'Загалавак';

  @override
  String get authorizationBearer => 'Authorization: Bearer <key>';

  @override
  String get oauth => 'OAuth';

  @override
  String get clientId => 'ID клієнта';

  @override
  String get clientSecret => 'Сакрэт клієнта';

  @override
  String get useMcpApiKey => 'Выкарыстоўваць ваш MCP API ключ';

  @override
  String get webhooks => 'Вэбкрокі';

  @override
  String get conversationEvents => 'Падзеі размовы';

  @override
  String get newConversationCreated => 'Новая размова стварена';

  @override
  String get realtimeTranscript => 'Транскрыпцыя ў рэальным часе';

  @override
  String get transcriptReceived => 'Транскрыпцыя атрымана';

  @override
  String get audioBytes => 'Байты аўдыё';

  @override
  String get audioDataReceived => 'Дадзеныя аўдыё атрыманы';

  @override
  String get intervalSeconds => 'Інтэрвал (секунды)';

  @override
  String get daySummary => 'Рэзюмэ дня';

  @override
  String get summaryGenerated => 'Рэзюмэ генераванае';

  @override
  String get claudeDesktop => 'Claude Desktop';

  @override
  String get copyConfig => 'Скапіяваць канфіг';

  @override
  String get configCopied => 'Канфіг скапіяваны ў буфер абмену';

  @override
  String get listeningMins => 'Слуханне (хвіліны)';

  @override
  String get understandingWords => 'Разуменне (словы)';

  @override
  String get insights => 'Ўсвідомленні';

  @override
  String get memories => 'Ўспаміны';

  @override
  String minsUsedThisMonth(String used, int limit) {
    return '$used з $limit хвіл. выкарыстана гэты месяц';
  }

  @override
  String get visibility => 'Рыштатнасць';

  @override
  String get visibilitySubtitle => 'Кантраляйце, якія размовы з\'яўляюцца ў вашым спісе';

  @override
  String get showShortConversations => 'Паказаць коротка размовы';

  @override
  String get showShortConversationsDesc => 'Паказаць размовы, карацейшыя за парог';

  @override
  String get showDiscardedConversations => 'Паказаць адфільтраваныя размовы';

  @override
  String get showDiscardedConversationsDesc =>
      'Уключыць адфільтраваныя размовы і размовы з фонавым шумам на галоўным экране';

  @override
  String get shortConversationThreshold => 'Парог коротка размоў';

  @override
  String get shortConversationThresholdSubtitle =>
      'Размовы, карацейшыя за гэта, будуць схованы, хіба што ўключаны вышэй';

  @override
  String get durationThreshold => 'Парог тычаса';

  @override
  String get durationThresholdDesc => 'Сховаць размовы, карацейшыя за гэта';

  @override
  String minLabel(int count) {
    return '$count хвіл.';
  }

  @override
  String get customVocabularyTitle => 'Дапаўніты слоўнік';

  @override
  String get addWords => 'Дадаць словы';

  @override
  String get addWordsDesc => 'Імёны, тэрміны або не звычайныя словы';

  @override
  String get vocabularyHint => 'Omi, Callie, OpenAI';

  @override
  String get connect => 'Падключыць';

  @override
  String get comingSoon => 'Па-скорасцінаў';

  @override
  String get integrationsFooter => 'Падключыце вашы дадатыі, каб праглядаць дадзеныя і метрыкі ў чаце.';

  @override
  String get completeAuthInBrowser => 'Завершыце аўтэнтыфікацыю ў браўзеры. Пасля гэтага вярніцеся ў дадатак.';

  @override
  String failedToStartAuth(String appName) {
    return 'Не атрымалася пачаць аўтэнтыфікацыю $appName';
  }

  @override
  String disconnectAppTitle(String appName) {
    return 'Адключыць $appName?';
  }

  @override
  String disconnectAppMessage(String appName) {
    return 'Вы можаце зноў падключыць $appName у любы час.';
  }

  @override
  String disconnectedFrom(String appName) {
    return 'Адключана ад $appName';
  }

  @override
  String get failedToDisconnect => 'Не атрымалася адключыцца';

  @override
  String connectTo(String appName) {
    return 'Падключыцца да $appName';
  }

  @override
  String authAccessMessage(String appName) {
    return 'Вам потрабіцца аўтарызаваць Omi, каб атрымаць доступ да вашых дадзеных $appName. Гэта адкрые ваш браўзер для аўтэнтыфікацыі.';
  }

  @override
  String get continueAction => 'Цягнуць';

  @override
  String get languageTitle => 'Мова';

  @override
  String get primaryLanguage => 'Первасная мова';

  @override
  String get automaticTranslation => 'Аўтаматычны пераклад';

  @override
  String get detectLanguages => 'Распазнаць 10+ моў';

  @override
  String get authorizeSavingRecordings => 'Аўтарызаваць захаванне запісаў';

  @override
  String get thanksForAuthorizing => 'Спасібо за аўтарызацыю!';

  @override
  String get needYourPermission => 'Нам трэба ваша разрешэнне';

  @override
  String get alreadyGavePermission =>
      'Вы ўжо даў нам разрешэнне захаваць вашыя голасныя запісы. Вось напоміненне, чаму нам гэта трэба:';

  @override
  String get wouldLikePermission => 'Мы хацелі б вашы разрешэнне захаваць вашыя голасныя запісы. Вось чаму:';

  @override
  String get improveSpeechProfile => 'Палепшыць ваш профіль голасу';

  @override
  String get improveSpeechProfileDesc =>
      'Мы выкарыстоўваем запісы, каб больш тренаваць і зацацаниць ваш персанальны профіль голасу.';

  @override
  String get trainFamilyProfiles => 'Тренаваць профілі для сяброў і сямей';

  @override
  String get trainFamilyProfilesDesc =>
      'Вашы запісы дапамаглі нам распазнаваць і стварыць профілі для вашых сяброў і сямей.';

  @override
  String get enhanceTranscriptAccuracy => 'Палепшыць дакладнасць транскрыпцыі';

  @override
  String get legalNotice =>
      'Юридычнае ўведамленне: Легальнасць запісу і захаванне голасных дадзеных можа варыяваць ў залежнасці ад вашага месцазнаходжання і вашага выкарыстання гэтай функцыі. Вы адказаны за захаванне адпаведнасці месцавым законам і рэгуляцыям.';

  @override
  String get alreadyAuthorized => 'Ужо аўтарызавана';

  @override
  String get authorize => 'Аўтарызаваць';

  @override
  String get revokeAuthorization => 'Адменіць аўтарызацыю';

  @override
  String get authorizationSuccessful => 'Аўтарызацыя паспяхова!';

  @override
  String get failedToAuthorize => 'Не вдалося аўтарызаваць. Спробуйце яшчэ раз.';

  @override
  String get authorizationRevoked => 'Аўтарызацыя адменена.';

  @override
  String get recordingsDeleted => 'Запісы выдалены.';

  @override
  String get failedToRevoke => 'Не вдалося адменіць аўтарызацыю. Спробуйце яшчэ раз.';

  @override
  String get permissionRevokedTitle => 'Дазвол адменены';

  @override
  String get permissionRevokedMessage => 'Хочаце, каб мы выдалілі ўсе вашы існуючыя запісы?';

  @override
  String get yes => 'Так';

  @override
  String get editName => 'Змяніць імя';

  @override
  String get howShouldOmiCallYou => 'Як Omi павінна вас называць?';

  @override
  String get enterYourName => 'Уведзіце ваше імя';

  @override
  String get nameCannotBeEmpty => 'Імя не можа быць пустым';

  @override
  String get nameUpdatedSuccessfully => 'Імя паспяхова абноўлена!';

  @override
  String calendarReadSelectionHelp(String calendar) {
    return 'Чытаць выбраныя календары. Новыя падзеі выкарыстоўваюць $calendar.';
  }

  @override
  String get calendarSettings => 'Налады календара';

  @override
  String get calendarProviders => 'Паставальнікі календара';

  @override
  String get macOsCalendar => 'Календар macOS';

  @override
  String get connectMacOsCalendar => 'Падключыце ваш лакальны календар macOS';

  @override
  String get googleCalendar => 'Google Calendar';

  @override
  String get syncGoogleAccount => 'Сінхранізуйце з вашым ўліком Google';

  @override
  String get showMeetingsMenuBar => 'Паказваць прадстаящыя сустрэчы ў строцы меню';

  @override
  String get showMeetingsMenuBarDesc => 'Паказваць вашу наступную сустрэчу і час да яе пачатку ў строцы меню macOS';

  @override
  String get showEventsNoParticipants => 'Паказваць палітыі без удзельнікаў';

  @override
  String get showEventsNoParticipantsDesc =>
      'Калі ўключана, Coming Up паказвае палітыі без удзельнікаў ці ссылкі на відэа.';

  @override
  String get yourMeetings => 'Ваша сустрэчы';

  @override
  String get refresh => 'Абнавіць';

  @override
  String get noUpcomingMeetings => 'Няма прадстаящых сустрэч';

  @override
  String get checkingNextDays => 'Праверка наступных 30 дзён';

  @override
  String get tomorrow => 'Завтра';

  @override
  String get googleCalendarComingSoon => 'Інтэграцыя Google Calendar скора дойдзе!';

  @override
  String connectedAsUser(String userId) {
    return 'Падключаны як карыстальнік: $userId';
  }

  @override
  String get defaultWorkspace => 'Рабочая прастора па змаўчанні';

  @override
  String get tasksCreatedInWorkspace => 'Задачы будуць створаны ў гэтай рабочай прасторы';

  @override
  String get defaultProjectOptional => 'Праект па змаўчанні (опцыёнальна)';

  @override
  String get leaveUnselectedTasks => 'Астаўце невыбранным, каб створыць задачы без праекта';

  @override
  String get noProjectsInWorkspace => 'Праектаў не знойдзена ў гэтай рабочай прасторы';

  @override
  String get conversationTimeoutDesc => 'Выберыце, як долга чакаць цішыны перад аўтаматычным завяршэннем разговора:';

  @override
  String get timeout2Minutes => '2 мінуты';

  @override
  String get timeout2MinutesDesc => 'Завяршыць разговор пасля 2 мінут цішыны';

  @override
  String get timeout5Minutes => '5 мінут';

  @override
  String get timeout5MinutesDesc => 'Завяршыць разговор пасля 5 мінут цішыны';

  @override
  String get timeout10Minutes => '10 мінут';

  @override
  String get timeout10MinutesDesc => 'Завяршыць разговор пасля 10 мінут цішыны';

  @override
  String get timeout30Minutes => '30 мінут';

  @override
  String get timeout30MinutesDesc => 'Завяршыць разговор пасля 30 мінут цішыны';

  @override
  String get timeout4Hours => '4 гадзіны';

  @override
  String get timeout4HoursDesc => 'Завяршыць разговор пасля 4 гадзін цішыны';

  @override
  String get conversationEndAfterHours => 'Разговоры зараз будуць завяршацца пасля 4 гадзін цішыны';

  @override
  String conversationEndAfterMinutes(int minutes) {
    return 'Разговоры будуць завяршацца пасля $minutes хвіліны(і) цішыны';
  }

  @override
  String get tellUsPrimaryLanguage => 'Скажыце нам вашу асноўную мову';

  @override
  String get languageForTranscription => 'Omi выкарыстоўвае гэту мову для расшыфроўкі, рэзюме і ўспамінаў.';

  @override
  String get singleLanguageModeInfo => 'Адзінмоўны рэжым уключаны. Пераклад адключаны для больш высокай дакладнасці.';

  @override
  String get searchLanguageHint => 'Пошук мовы па імі ці коду';

  @override
  String get noLanguagesFound => 'Мовы не знойдзены';

  @override
  String get skip => 'Прапусціць';

  @override
  String languageSetTo(String language) {
    return 'Мова ўстаноўлена на $language';
  }

  @override
  String get failedToSetLanguage => 'Не вдалося ўстаноўіць мову';

  @override
  String appSettings(String appName) {
    return 'Налады $appName';
  }

  @override
  String disconnectFromApp(String appName) {
    return 'Адлучыцца ад $appName?';
  }

  @override
  String disconnectFromAppDesc(String appName) {
    return 'Гэта выдаліць вашу аўтэнтыфікацыю $appName. Вам трэба перадлучыцца, каб яго выкарыстоўваць.';
  }

  @override
  String connectedToApp(String appName) {
    return 'Падключаны да $appName';
  }

  @override
  String get account => 'Ўлік';

  @override
  String actionItemsSyncedTo(String appName) {
    return 'Вашы задачы будуць сінхранізаваны з вашым уліковым запісам $appName';
  }

  @override
  String get defaultSpace => 'Месца па змаўчанні';

  @override
  String get selectSpaceInWorkspace => 'Выберыце месца ў вашай рабочай прасторы';

  @override
  String get noSpacesInWorkspace => 'Местаў не знойдзена ў гэтай рабочай прасторы';

  @override
  String get defaultList => 'Спіс па змаўчанні';

  @override
  String get tasksAddedToList => 'Задачы будуць даданы ў гэты спіс';

  @override
  String get noListsInSpace => 'Спісаў не знойдзена ў гэтым месцы';

  @override
  String failedToLoadRepos(String error) {
    return 'Не вдалося загрузіць сховішчы: $error';
  }

  @override
  String get defaultRepoSaved => 'Сховішча па змаўчанні захавана';

  @override
  String get failedToSaveDefaultRepo => 'Не вдалося захаваць сховішча па змаўчанні';

  @override
  String get defaultRepository => 'Сховішча па змаўчанні';

  @override
  String get selectDefaultRepoDesc =>
      'Выберыце сховішча па змаўчанні для стварэння задач. Вы ўсё адно можаце вызначыць іншае сховішча пры стварэнні задач.';

  @override
  String get noReposFound => 'Сховішча не знойдзены';

  @override
  String get private => 'Прыватны';

  @override
  String updatedDate(String date) {
    return 'Абноўлена $date';
  }

  @override
  String get yesterday => 'Учора';

  @override
  String daysAgo(int count) {
    return '$count дзён тому';
  }

  @override
  String get oneWeekAgo => '1 тыдзень тому';

  @override
  String weeksAgo(int count) {
    return '$count тыдзняў тому';
  }

  @override
  String get oneMonthAgo => '1 месяц тому';

  @override
  String monthsAgo(int count) {
    return '$count месяцаў тому';
  }

  @override
  String get issuesCreatedInRepo => 'Задачы будуць створаны ў вашым сховішчы па змаўчанні';

  @override
  String get taskIntegrations => 'Інтэграцыі задач';

  @override
  String get configureSettings => 'Канфігураваць налады';

  @override
  String get completeAuthBrowser =>
      'Калі ласка, завяршыце аўтэнтыфікацыю ў вашым браўзеры. Пасля гэтага вярніцеся ў прыкладанне.';

  @override
  String failedToStartAppAuth(String appName) {
    return 'Не вдалося пачаць аўтэнтыфікацыю $appName';
  }

  @override
  String connectToAppTitle(String appName) {
    return 'Падключыцца да $appName';
  }

  @override
  String authorizeOmiForTasks(String appName) {
    return 'Вам трэба авторызаваць Omi для стварэння задач ў вашым ліку $appName. Гэта адкрые ваш браўзер для аўтэнтыфікацыі.';
  }

  @override
  String get continueButton => 'Прадоўжыць';

  @override
  String appIntegration(String appName) {
    return 'Інтэграцыя $appName';
  }

  @override
  String integrationComingSoon(String appName) {
    return '$appName пакуль не падтрымліваецца.';
  }

  @override
  String get gotIt => 'Разумею';

  @override
  String get tasksExportedOneApp => 'Задачы можна экспартаваць у адно прыкладанне адразу.';

  @override
  String get completeYourUpgrade => 'Завяршыце вашу аднаўленне';

  @override
  String get importConfiguration => 'Імпартаваць канфігурацыю';

  @override
  String get exportConfiguration => 'Экспартаваць канфігурацыю';

  @override
  String get bringYourOwn => 'Прынясіце ваше';

  @override
  String get payYourSttProvider => 'У Omi гэта бясплатна. Вы плаціце свайму пастаўшчыку транскрыпцыі напрамую.';

  @override
  String get omiUnlimited => 'Omi Unlimited';

  @override
  String get hostRequired => 'Хост абавязаны';

  @override
  String get validPortRequired => 'Абавязаны сапраўдны порт';

  @override
  String get validWebsocketUrlRequired => 'Абавязаны сапраўдны URL WebSocket (wss://)';

  @override
  String get apiUrlRequired => 'URL API абавязаны';

  @override
  String get apiKeyRequired => 'Ключ API абавязаны';

  @override
  String get invalidJsonConfig => 'Неправільная канфігурацыя JSON';

  @override
  String errorSaving(String error) {
    return 'Памылка пры сахраненні: $error';
  }

  @override
  String get configCopiedToClipboard => 'Канфігурацыя скапіявана ў буфер абмену';

  @override
  String get pasteJsonConfig => 'Убачыце вашу конфігурацыю JSON ніжэй:';

  @override
  String get addApiKeyAfterImport => 'Вам трэба дадаць ваш уласны ключ API пасля імпарту';

  @override
  String get paste => 'Убачыце';

  @override
  String get import => 'Імпарт';

  @override
  String get invalidProviderInConfig => 'Невалідны паставальнік у канфігурацыі';

  @override
  String importedConfig(String providerName) {
    return 'Імпартавана канфігурацыя $providerName';
  }

  @override
  String invalidJson(String error) {
    return 'Невалідны JSON: $error';
  }

  @override
  String get provider => 'Паставальнік';

  @override
  String get live => 'Live';

  @override
  String get onDevice => 'На прыладзе';

  @override
  String get apiUrl => 'URL API';

  @override
  String get enterSttHttpEndpoint => 'Уведзіце ваш STT HTTP endpoint';

  @override
  String get websocketUrl => 'URL WebSocket';

  @override
  String get enterLiveSttWebsocket => 'Уведзіце ваш live STT WebSocket endpoint';

  @override
  String get apiKey => 'Ключ API';

  @override
  String get enterApiKey => 'Уведзіце ваш ключ API';

  @override
  String get storedLocallyNeverShared =>
      'Ключ API захоўваецца на гэтым тэлефоне і адпраўляецца вашаму правайдару расшыфроўкі.';

  @override
  String get host => 'Хост';

  @override
  String get port => 'Порт';

  @override
  String get advanced => 'Развінутыя';

  @override
  String get configuration => 'Канфігурацыя';

  @override
  String get requestConfiguration => 'Канфігурацыя запыту';

  @override
  String get responseSchema => 'Схема адказу';

  @override
  String get modified => 'Зменена';

  @override
  String get resetRequestConfig => 'Скінуць конфігурацыю запыту на змаўчанне';

  @override
  String get logs => 'Логі';

  @override
  String get logsCopied => 'Логі скапіяваны';

  @override
  String get noLogsYet =>
      'Журналаў пакуль няма. Запішыце што-небудзь, каб убачыць запыты да вашага пастаўшчыка транскрыпцыі.';

  @override
  String deviceUsesCodec(String device, String reason) {
    return '$device запісвае ў фармаце, які гэты пастаўшчык не можа прачытаць ($reason), таму будзе выкарыстана транскрыпцыя Omi.';
  }

  @override
  String get omiTranscription => 'Расшыфроўка Omi';

  @override
  String get instantSpeakerLabels => 'Імгненныя метакі дыктарай';

  @override
  String get languageTranslation => 'Пераклад более чем 100 моў';

  @override
  String get autoLanguageDetection => 'Аўтаматычнае вызначэнне мовы';

  @override
  String get saveChanges => 'Захаваць змены';

  @override
  String get resetToDefault => 'Скінуць на змаўчанне';

  @override
  String get viewTemplate => 'Прагледаць шаблон';

  @override
  String get trySomethingLike => 'Спробуйце зробіць штось падобнае…';

  @override
  String get tryIt => 'Спробуйце';

  @override
  String get creatingPlan => 'Стварэнне плана';

  @override
  String get developingLogic => 'Развіццё логікі';

  @override
  String get designingApp => 'Дызайн прыкладання';

  @override
  String get generatingIconStep => 'Генерацыя значка';

  @override
  String get finalTouches => 'Канцовыя штахы';

  @override
  String get processing => 'Апрацоўка';

  @override
  String get features => 'Функцыі';

  @override
  String get creatingYourApp => 'Стварэнне вашага прыкладання…';

  @override
  String get generatingIcon => 'Генерацыя значка…';

  @override
  String get whatShouldWeMake => 'Што мы павінны стварыць?';

  @override
  String get appName => 'Назва прыкладання';

  @override
  String get description => 'Апісанне';

  @override
  String get publicLabel => 'Публічны';

  @override
  String get privateLabel => 'Прыватны';

  @override
  String get free => 'Свабодны';

  @override
  String get perMonth => '/ Месяц';

  @override
  String get tailoredConversationSummaries => 'Прыналежныя рэзюме разговораў';

  @override
  String get customChatbotPersonality => 'Персаніфіцыраны характар чат-бота';

  @override
  String get makePublic => 'Зрабіць публічным';

  @override
  String get anyoneCanDiscover => 'Любы можа адкрыць вашае прыкладанне';

  @override
  String get onlyYouCanUse => 'Толькі вы можаце выкарыстоўваць гэтае прыкладанне';

  @override
  String get paidApp => 'Платнае прыкладанне';

  @override
  String get usersPayToUse => 'Карыстальнікі плацяць за выкарыстанне вашага прыкладання';

  @override
  String get freeForEveryone => 'Свабодна для ўсіх';

  @override
  String get perMonthLabel => '/ месяц';

  @override
  String get creating => 'Стварэнне…';

  @override
  String get createApp => 'Стварыць прыкладанне';

  @override
  String get searchingForDevices => 'Пошук прылад';

  @override
  String devicesFoundNearby(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'прылады',
      one: 'прылада',
    );
    return '$count $_temp0 побач';
  }

  @override
  String get pairingSuccessful => 'Вы падключаны!';

  @override
  String errorConnectingAppleWatch(String error) {
    return 'Памылка пры падлучэнні да Apple Watch: $error';
  }

  @override
  String get dontShowAgain => 'Не паказваць больш';

  @override
  String get iUnderstand => 'Я разумею';

  @override
  String get enableBluetooth => 'Уключыць Bluetooth';

  @override
  String get bluetoothNeeded =>
      'Omi трэба Bluetooth для падлучэння да вашага нашпігальнага прыстроя. Калі ласка, уключыце Bluetooth і спробуйце яшчэ раз.';

  @override
  String get contactSupport => 'Звярнуцца ў тэхподтрымку?';

  @override
  String get connectLater => 'Падключыцца пазней';

  @override
  String get grantPermissions => 'Дайце дазволы';

  @override
  String get backgroundActivity => 'Дзейнасць у фоне';

  @override
  String get backgroundActivityDesc =>
      'Omi можа працягваць запіс, калі экран выключаны або вы карыстаецеся іншай праграмай.';

  @override
  String get locationAccess => 'Доступ да месцазнаходжання';

  @override
  String get locationAccessDesc => 'Каб Omi мог адзначаць, дзе адбываліся вашы размовы.';

  @override
  String get notifications => 'Паведамленні';

  @override
  String get notificationsDesc =>
      'Каб Omi мог дасылаць вам зводкі размоў, напаміны пра задачы і адказы ад вашых праграм.';

  @override
  String get locationServiceDisabled => 'Сервіс месцазнаходжання адключаны';

  @override
  String get locationServiceDisabledDesc => 'Службы геалакацыі выключаны на гэтай прыладзе. Уключыце іх у Наладах.';

  @override
  String get backgroundLocationDenied => 'Доступ да фонавога месцазнаходжання адказаны';

  @override
  String get backgroundLocationDeniedDesc =>
      'Калі ласка, перайдзіце ў налады прыстроя і ўстаноўце дазвол месцазнаходжання на \"Всегда разрешить\"';

  @override
  String get lovingOmi => 'Нравіцца вам Omi?';

  @override
  String get maybeLater => 'Магчыма пазней';

  @override
  String get speechProfileIntro => 'Omi трэба вывучыць вашы мэты і ваш голас. Вы зможаце яго змяніць пазней.';

  @override
  String get getStarted => 'Пачаць';

  @override
  String get allDone => 'Ўсё готова!';

  @override
  String get skipThisQuestion => 'Прапусціць гэта пытанне';

  @override
  String get skipForNow => 'Прапусціць на зараз';

  @override
  String get connectionError => 'Памылка злучэння';

  @override
  String get connectionErrorDesc =>
      'Не вдалося злучыцца з сервером. Калі ласка, праверыце вашу інтэрнэт-злучэнне і спробуйце яшчэ раз.';

  @override
  String get invalidRecordingMultipleSpeakers => 'Невалідны запіс выяўлены';

  @override
  String get multipleSpeakersDesc =>
      'Здаецца, ў запісе больш адной дыктара. Калі ласка, пераканайцеся, што вы ў спакойным месцы, і спробуйце яшчэ раз.';

  @override
  String get discardedOnlyRecording => 'That recording was too short or empty to keep.';

  @override
  String get tooShortDesc => 'Выяўлена недастаткова маў. Калі ласка, гаварыце больш і спробуйце яшчэ раз.';

  @override
  String get invalidRecordingDesc => 'Калі ласка, пераканайцеся, што вы гаварыце мінімум 5 секунд і не больш як 90.';

  @override
  String get areYouThere => 'Вы там?';

  @override
  String get noSpeechDesc =>
      'Мы не можам выявіць маў. Калі ласка, пераканайцеся, што вы гаварыце мінімум 10 секунд і не больш за 3 хвіліны.';

  @override
  String get connectionLost => 'Злучэнне страчана';

  @override
  String get connectionLostDesc =>
      'Злучэнне было перарвана. Калі ласка, праверыце вашу інтэрнэт-злучэнне і спробуйце яшчэ раз.';

  @override
  String get tryAgain => 'Спробуйце яшчэ раз';

  @override
  String get connectOmiOmiGlass => 'Падключыце Omi / OmiGlass';

  @override
  String get continueWithoutDevice => 'Прадоўжыць без прыстроя';

  @override
  String get permissionsRequired => 'Дазволы абавязаны';

  @override
  String get permissionsRequiredDesc =>
      'Гэтаму прыкладанню трэба дазволы Bluetooth і месцазнаходжання для правільнай работы. Калі ласка, уключыце іх у наладах.';

  @override
  String get openSettings => 'Адкрыць налады';

  @override
  String get whatsYourName => 'Якое вашае імя?';

  @override
  String get speakTranscribeSummarize => 'Вы гаворыце. Omi робіць нататкі.';

  @override
  String get signInWithApple => 'Приказаць праз Apple';

  @override
  String get signInWithGoogle => 'Приказаць праз Google';

  @override
  String get byContinuingAgree => 'Прадоўжаючы, вы памятаеце пры нашыях ';

  @override
  String get termsOfUse => 'Усім ўмовам выкарыстання';

  @override
  String get omiYourAiCompanion => 'Omi – вашы AI помочнік';

  @override
  String get captureEveryMoment => 'Omi запісвае вашыя размовы і\nсклада для вас рэзюме і спіс спраў.';

  @override
  String get appleWatchSetup => 'Налада Apple Watch';

  @override
  String get permissionRequestedExclaim => 'Верніцеся да Apple Watch';

  @override
  String get microphonePermission => 'Дазвольце Omi чуць вас';

  @override
  String get permissionGrantedNow => 'Адкрыйце Omi на Apple Watch, а потым націсніце «Працягнуць» тут.';

  @override
  String get needMicrophonePermission =>
      'Omi патрэбен доступ да мікрафона, каб запісваць размовы. Націсніце «Працягнуць», а потым выберыце, ці дазваляць доступ на вашым iPhone. Калі Omi закроецца на гадзінніку, адкрыйце яго зноў.';

  @override
  String get grantPermissionButton => 'Працягнуць';

  @override
  String get needHelp => 'Потрэбна помоч?';

  @override
  String get troubleshootingSteps =>
      'Усталюйце і адкрыйце Omi на гадзінніку. Дазвольце доступ да мікрафона, калі хочаце запісваць. Калі праграма закроецца, адкрыйце яе зноў. Потым націсніце «Працягнуць» на iPhone.';

  @override
  String get recordingStartedSuccessfully => 'Запіс пачаўся паспяхова!';

  @override
  String get permissionNotGrantedYet =>
      'Omi ўсё яшчэ патрэбен доступ да мікрафона. Праверце налады, потым зноў адкрыйце Omi на гадзінніку.';

  @override
  String get errorRequestingPermission => 'Не ўдалося запытаць доступ да мікрафона. Паспрабуйце яшчэ раз.';

  @override
  String get errorStartingRecording => 'Не ўдалося праверыць злучэнне з Apple Watch. Паспрабуйце яшчэ раз.';

  @override
  String get selectPrimaryLanguage => 'Выберыце вашу асноўную мову';

  @override
  String get languageBenefits => 'Omi будзе запісваць тое, што вы кажаце, і ствараць зводкі і ўспаміны на гэтай мове.';

  @override
  String get whatsYourPrimaryLanguage => 'Якая вашая асноўная мова?';

  @override
  String get selectYourLanguage => 'Выберыце вашу мову';

  @override
  String get actionItemsTitle => 'Задачы';

  @override
  String get actionItemsDescription => 'Дакніце для редагавання • Доўгі націк для выбара • Провядзіце для дзеяння';

  @override
  String get tabToDo => 'Да зрабіць';

  @override
  String get tabDone => 'Готова';

  @override
  String get tabOld => 'Старыя';

  @override
  String get emptyTodoMessage => '🎉 Усё зроблена!\nНяма задач у чаканні';

  @override
  String get emptyDoneMessage => 'Завершаных элементаў яшчэ нету';

  @override
  String get emptyOldMessage => '✅ Няма старых задач';

  @override
  String get noItems => 'Няма элементаў';

  @override
  String get actionItemMarkedIncomplete => 'Задача адзначана як незавершаная';

  @override
  String get actionItemCompleted => 'Задача завершана';

  @override
  String get deleteActionItemTitle => 'Выдаліць задачу';

  @override
  String get deleteActionItemMessage => 'Выдаліць гэту задачу?';

  @override
  String get deleteSelectedItemsTitle => 'Выдаліць выбраныя элементы';

  @override
  String deleteSelectedItemsMessage(int count, String s) {
    return 'Выдаліць выбраныя задачы ($count)$s?';
  }

  @override
  String actionItemDeletedResult(String description) {
    return 'Задача \"$description\" выдалена';
  }

  @override
  String itemsDeletedResult(int count, String s) {
    return '$count задач$s выдалена';
  }

  @override
  String get failedToDeleteItem => 'Не ўдалося выдаліць задачу';

  @override
  String get failedToDeleteItems => 'Не вдалося выдаліць элементы';

  @override
  String get failedToDeleteSomeItems => 'Не вдалося выдаліць некалькі элементаў';

  @override
  String get welcomeActionItemsTitle => 'Гатовы да задач';

  @override
  String get welcomeActionItemsDescription =>
      'Ваш AI аўтаматычна выцягне задачы з вашых размоў. Яны з\'явяцца тут пасля стварэння.';

  @override
  String get autoExtractionFeature => 'Аўтаматычна выцягнута з разговораў';

  @override
  String get editSwipeFeature => 'Дакніце для редагавання, провядзіце для завяршэння ці выдалення';

  @override
  String itemsSelected(int count) {
    return '$count выбрана';
  }

  @override
  String get selectAll => 'Выбраць ўсё';

  @override
  String get deleteSelected => 'Выдаліць выбранае';

  @override
  String get searchMemories => 'Пошук спамінаў';

  @override
  String get memoryDeleted => 'Спамін выдалена';

  @override
  String get memoryHistoryPartial => 'Частка гісторыі ўспамінаў недаступная. Паказана гісторыя, атрыманая дагэтуль.';

  @override
  String get memoryHistory => 'Гісторыя';

  @override
  String get recordingWithYourPhone => 'Запіс на тэлефон';

  @override
  String get wrapUp => 'Завяршыць';

  @override
  String get recordingDiscarded => 'Запіс адменены';

  @override
  String get undo => 'Адмяніць';

  @override
  String get noMemoriesYet => 'Спамінаў яшчэ нету';

  @override
  String get noAutoMemories => 'Автоматычна выцягнутых спамінаў яшчэ нету';

  @override
  String get noManualMemories => 'Ручных спамінаў яшчэ нету';

  @override
  String get noMemoriesInCategories => 'Спамінаў у гэтых катэгорыях нету';

  @override
  String get noMemoriesFound => 'Спамінаў не знойдзена';

  @override
  String get addFirstMemory => 'Дадайце ваш першы спамін';

  @override
  String get clearMemoryTitle => 'Вычысціць памяць Omi';

  @override
  String get clearMemoryMessage => 'Усе вашы ўспаміны будуць выдалены. Гэта нельзя адмяніць.';

  @override
  String get clearMemoryButton => 'Вычысціць памяць';

  @override
  String get memoryClearedSuccess => 'Памяць Omi аб вас вычышчана';

  @override
  String get noMemoriesToDelete => 'Спамінаў для выдалення нету';

  @override
  String get createMemoryTooltip => 'Стварыць новы спамін';

  @override
  String get createActionItemTooltip => 'Стварыць новую задачу';

  @override
  String get memoryManagement => 'Кіраванне спамінамі';

  @override
  String get filterMemories => 'Фільтраваць спаміны';

  @override
  String totalMemoriesCount(int count) {
    return 'У вас ёсць $count всяго спамінаў';
  }

  @override
  String get publicMemories => 'Публічныя спаміны';

  @override
  String get privateMemories => 'Прыватныя спаміны';

  @override
  String get makeAllPrivate => 'Зрабіць ўсё спаміны прыватнымі';

  @override
  String get makeAllPublic => 'Зрабіць ўсё спаміны публічнымі';

  @override
  String get deleteAllMemories => 'Выдаліць ўсе спаміны';

  @override
  String get allMemoriesPrivateResult => 'Усе спаміны зараз прыватныя';

  @override
  String get allMemoriesPublicResult => 'Усе спаміны зараз публічныя';

  @override
  String get newMemory => '✨ Новы спамін';

  @override
  String get editMemory => '✏️ Редагаваць спамін';

  @override
  String get pinAsBaseline => 'Замацаваць як базавае';

  @override
  String get unpinAsBaseline => 'Адмацаваць ад базавага';

  @override
  String get baselineMemory => 'Базавая памяць';

  @override
  String get memoryContentHint => 'Я аддаю перавагу ранішнім сустрэчам.';

  @override
  String get failedToSaveMemory => 'Не вдалося захаваць. Калі ласка, праверыце вашу злучэнне.';

  @override
  String get saveMemory => 'Захаваць спамін';

  @override
  String get retry => 'Спробаваць яшчэ раз';

  @override
  String get createActionItem => 'Стварыць задачу';

  @override
  String get editActionItem => 'Рэдагаваць задачу';

  @override
  String get actionItemDescriptionHint => 'Што трэба зробіць?';

  @override
  String get actionItemDescriptionEmpty => 'Апісанне задачы не можа быць пустым.';

  @override
  String get actionItemUpdated => 'Задача абноўлена';

  @override
  String get failedToUpdateActionItem => 'Не ўдалося абнавіць задачу';

  @override
  String get actionItemCreated => 'Задача створана';

  @override
  String get failedToCreateActionItem => 'Не ўдалося стварыць задачу';

  @override
  String get dueDate => 'Тэрмін выканання';

  @override
  String get time => 'Час';

  @override
  String get addDueDate => 'Дадаць тэрмін выканання';

  @override
  String get pressDoneToSave => 'Дакніце \"Готово\" для захаванння';

  @override
  String get pressDoneToCreate => 'Дакніце \"Готово\" для стварэння';

  @override
  String get filterAll => 'Ўсё';

  @override
  String get filterSystem => 'Аб вас';

  @override
  String get filterInteresting => 'Інсайты';

  @override
  String get filterManual => 'Ручны';

  @override
  String get completed => 'Завершана';

  @override
  String get markComplete => 'Адзначыць як завершана';

  @override
  String get actionItemDeleted => 'Задача выдалена';

  @override
  String get failedToDeleteActionItem => 'Не ўдалося выдаліць задачу';

  @override
  String get deleteActionItemConfirmTitle => 'Выдаліць задачу';

  @override
  String get deleteActionItemConfirmMessage => 'Выдаліць гэту задачу?';

  @override
  String get appLanguage => 'Мова прыкладання';

  @override
  String get appInterfaceSectionTitle => 'Інтэрфейс прыкладання';

  @override
  String get speechTranscriptionSectionTitle => 'Маўленне і расшыфроўка';

  @override
  String get languageSettingsHelperText =>
      'Мова прыкладання змяняе меню і кнопкі. Першасная мова ўплывае на тое, як вашы запісы расшыфроўваюцца.';

  @override
  String get translationNotice => 'Паведамленне аб перакладе';

  @override
  String get translationNoticeMessage =>
      'Omi перакладае разговоры на вашу асноўную мову. Абнавіце яе ў любы час у Наладах → Профілі.';

  @override
  String get pleaseCheckInternetConnection => 'Калі ласка, праверыце вашу інтэрнэт-злучэнне і спробуйце яшчэ раз';

  @override
  String get pleaseSelectReason => 'Калі ласка, выберыце прычыну';

  @override
  String get tellUsMoreWhatWentWrong => 'Скажыце нам больш аб тым, што пайшло не так…';

  @override
  String get selectText => 'Выбраць тэкст';

  @override
  String maximumGoalsAllowed(int count) {
    return 'Максімум $count мэты дазволена';
  }

  @override
  String get conversationCannotBeMerged =>
      'Гэты разговор не можа быць аб\'ёдзінаны (заблакаваны ці ўжо аб\'ёдноўваецца)';

  @override
  String get pleaseEnterFolderName => 'Калі ласка, уведзіце назву папкі';

  @override
  String get failedToCreateFolder => 'Не вдалося стварыць папку';

  @override
  String get failedToUpdateFolder => 'Не вдалося абнавіць папку';

  @override
  String get folderName => 'Назва папкі';

  @override
  String get descriptionOptional => 'Апісанне (дадаткова)';

  @override
  String get failedToDeleteFolder => 'Не ўдалося выдаліць папку';

  @override
  String get editFolder => 'Рэдагаваць папку';

  @override
  String get deleteFolder => 'Выдаліць папку';

  @override
  String get transcriptCopiedToClipboard => 'Стэнаграма скапіравана ў буфер абмену';

  @override
  String get summaryCopiedToClipboard => 'Рэзюмэ скапіравана ў буфер абмену';

  @override
  String get conversationUrlCouldNotBeShared => 'URL разнамовы немагчыма паделіцца.';

  @override
  String get urlCopiedToClipboard => 'URL скапіраван ў буфер абмену';

  @override
  String get exportTranscript => 'Экспартаваць стэнаграму';

  @override
  String get exportSummary => 'Экспартаваць рэзюмэ';

  @override
  String get exportButton => 'Экспартаваць';

  @override
  String get actionItemsCopiedToClipboard => 'Задачы скапіраваны ў буфер абмену';

  @override
  String get summarize => 'Рэзюмаваць';

  @override
  String get generateSummary => 'Ствараць рэзюмэ';

  @override
  String get conversationNotFoundOrDeleted => 'Разнамова не знайдзена або была выдалена';

  @override
  String get deleteMemory => 'Выдаліць памяць';

  @override
  String get thisActionCannotBeUndone => 'Гэта нельзя адмяніць.';

  @override
  String memoriesCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count memories',
      one: '1 memory',
      zero: '0 memories',
    );
    return '$_temp0';
  }

  @override
  String get noMemoriesInCategory => 'У гэтай катэгорыі памятак яшчэ няма';

  @override
  String get addYourFirstMemory => 'Дадайце вашу першую памяць';

  @override
  String get firmwareDisconnectUsb => 'Адключыць USB';

  @override
  String get firmwareUsbWarning => 'Падлучэнне USB во час абнаўленняў можа пашкодзіць ваш прыбор.';

  @override
  String get firmwareBatteryRequirement => 'Батарэя вышэй за 30%';

  @override
  String get firmwareEnsureBattery => 'Пераканайцеся, што ў вашага прыбору 30% батарэі.';

  @override
  String get firmwareStableConnection => 'Стабільнае злучэнне';

  @override
  String get firmwareConnectWifi => 'Падлучыцеся да WiFi або мабільнай сеткі.';

  @override
  String failedToStartUpdate(String error) {
    return 'Не ўдалося пачаць абнаўленне: $error';
  }

  @override
  String get beforeUpdateMakeSure => 'Перад абнаўленнем пераканайцеся:';

  @override
  String get confirmed => 'Пацверджана!';

  @override
  String get release => 'Выпуск';

  @override
  String get slideToUpdate => 'Праслізніце, каб абнавіць';

  @override
  String copiedToClipboard(String title) {
    return '$title скапіраван ў буфер абмену';
  }

  @override
  String get batteryLevel => 'Узровень батарэі';

  @override
  String get charging => 'Зарадка';

  @override
  String get productUpdate => 'Абнаўленне прадукту';

  @override
  String get offline => 'Аўтлайн';

  @override
  String get available => 'Даступна';

  @override
  String get unpairDeviceDialogTitle => 'Адлучыць прыбор';

  @override
  String get unpairDeviceDialogMessage =>
      'Гэта адлучыць прыбор, каб яго можна было падлучыць да іншага тэлефона. Вам трэба перайсці ў Параметры > Bluetooth і забыць прыбор, каб завяршыць працэс.';

  @override
  String get unpair => 'Адлучыць';

  @override
  String get unpairAndForgetDevice => 'Адлучыць і забыць прыбор';

  @override
  String get unknownDevice => 'Невядомы';

  @override
  String get unknown => 'Невядомы';

  @override
  String get productName => 'Назва прадукту';

  @override
  String get serialNumber => 'Серыйны нумар';

  @override
  String get connected => 'Падлучана';

  @override
  String get privacyPolicyTitle => 'Палітыка прыватнасці';

  @override
  String get omiSttProvider => 'Omi';

  @override
  String labelCopied(String label) {
    return '$label скапіраван';
  }

  @override
  String get noApiKeysYet => 'Ключаў API яшчэ няма';

  @override
  String get createKeyToGetStarted => 'Стварыце ключ, каб пачаць';

  @override
  String get setWhenConversationsAutoEnd => 'Колькі часу Omi чакае ў цішыні, перш чым завяршыць размову';

  @override
  String get importDataFromOtherSources => 'Імпартаваць дадзеныя з іншых крыніц';

  @override
  String get debugAndDiagnostics => 'Адладка і дыягностыка';

  @override
  String get autoDeletesAfter3Days => 'Аўтаматычна выдаляецца праз 3 дні.';

  @override
  String get helpsDiagnoseIssues => 'Дапамагае дыягнаставаць праблемы';

  @override
  String get exportStartedMessage => 'Экспартацыя пачалася. Гэта может заняць некалькі секунд…';

  @override
  String get exportConversationsToJson => 'Экспартаваць разнамовы ў JSON файл';

  @override
  String get knowledgeGraphDeletedSuccess => 'Граф ведаў паспяхова выдалены';

  @override
  String failedToDeleteGraph(String error) {
    return 'Не ўдалося выдаліць граф: $error';
  }

  @override
  String get connectAiAssistantsToData => 'Падлучыце AI асістэнтаў да вашых дадзеных';

  @override
  String get realTimeTranscript => 'Стэнаграма ў рэальным часе';

  @override
  String get experimental => 'Эксперыментальна';

  @override
  String get transcriptionDiagnostics => 'Дыягностыка трансцыпцыі';

  @override
  String get detailedDiagnosticMessages => 'Дэтальныя дыягностычныя паведамленні';

  @override
  String get followUpQuestions => 'Наступныя пытанні';

  @override
  String get suggestQuestionsAfterConversations => 'Прапаноўваць пытанні пасля разнамоў';

  @override
  String get goalTracker => 'Трэкер цэляў';

  @override
  String get trackPersonalGoalsOnHomepage => 'Отстёгивайте свои личные цели на главной странице';

  @override
  String get actionItemDescriptionCannotBeEmpty => 'Апісанне задачы не можа быць пустым';

  @override
  String get saved => 'Захавана';

  @override
  String get overdue => 'Праср​ван';

  @override
  String get failedToUpdateDueDate => 'Не ўдалося абнавіць дату выконання';

  @override
  String get markIncomplete => 'Пазначыць як незавершанае';

  @override
  String get editDueDate => 'Рэдагаваць дату выконання';

  @override
  String get setDueDate => 'Установіць дату выконання';

  @override
  String get clearDueDate => 'Очыстіць дату выконання';

  @override
  String get failedToClearDueDate => 'Не ўдалося очыстіць дату выконання';

  @override
  String get mondayAbbr => 'Пн';

  @override
  String get tuesdayAbbr => 'Вт';

  @override
  String get wednesdayAbbr => 'Ср';

  @override
  String get thursdayAbbr => 'Чт';

  @override
  String get fridayAbbr => 'Пт';

  @override
  String get saturdayAbbr => 'Сб';

  @override
  String get sundayAbbr => 'Вс';

  @override
  String get howDoesItWork => 'Як гэта працуе?';

  @override
  String get sdCardSyncDescription => 'Сінхронізацыя SD Card імпартуе вашыя памяткі з SD Card ў прыбор';

  @override
  String get checksForAudioFiles => 'Праверыць аўдыёфайлы на SD Card';

  @override
  String get omiSyncsAudioFiles => 'Omi затым сінхранізуе аўдыёфайлы з сервером';

  @override
  String get serverProcessesAudio => 'Сервер апрацоўвае аўдыёфайлы і ствварае памяткі';

  @override
  String get youreAllSet => 'Вы рэды!';

  @override
  String get startUsingOmi => 'Пачаць выкарыстоўваць Omi';

  @override
  String get back => 'Назад';

  @override
  String get keyboardShortcuts => 'Клавіёвыя скарачэнні';

  @override
  String get toggleControlBar => 'Пераключыць панель кіравання';

  @override
  String get pressKeys => 'Націскайце клавішы…';

  @override
  String get cmdRequired => '⌘ абавязкова';

  @override
  String get invalidKey => 'Недапусцімая клавіша';

  @override
  String get space => 'Прабел';

  @override
  String get search => 'Пошук';

  @override
  String get searchPlaceholder => 'Пошук';

  @override
  String get untitledConversation => 'Безназванная разнамова';

  @override
  String countRemaining(String count) {
    return '$count засталося';
  }

  @override
  String get addGoal => 'Дадайце мэту';

  @override
  String get editGoal => 'Рэдагаваць мэту';

  @override
  String get icon => 'Значок';

  @override
  String get goalTitle => 'Названне мэты';

  @override
  String get current => 'Бягучы';

  @override
  String get target => 'Мэта';

  @override
  String get saveGoal => 'Захаваць';

  @override
  String get goals => 'Мэты';

  @override
  String get tapToAddGoal => 'Цукніце, каб дадаць мэту';

  @override
  String welcomeBack(String name) {
    return 'Вітаем вяртання, $name';
  }

  @override
  String get yourConversations => 'Вашыя разнамовы';

  @override
  String get reviewAndManageConversations => 'Рэвью і кіруйце вашымі перехоплены разнамовамі';

  @override
  String get useMobileAppToCapture => 'Выкарыстоўвайце мабільны прыбор для перахоплівання аўдыё';

  @override
  String get showAll => 'Паказаць ўсё';

  @override
  String get noTasksForToday => 'Памежаў на сёння няма.\nПапросіце Omi для дапамогаў або стварыце ручна.';

  @override
  String get dailyScore => 'ЕЖЕДНЕВНАЯ ОЦЕНКА';

  @override
  String get searchResults => 'Вынікі пошуку';

  @override
  String get actionItems => 'Задачы';

  @override
  String get tasksToday => 'Сёння';

  @override
  String get tasksTomorrow => 'Завтра';

  @override
  String get tasksNoDeadline => 'Без узроку';

  @override
  String get tasksLater => 'Позней';

  @override
  String get loadingTasks => 'Загрузка задач…';

  @override
  String get tasks => 'Задачы';

  @override
  String get swipeTasksToIndent => 'Прасдвінуць задачы для адступу, перацягніце паміж катэгорыямі';

  @override
  String get create => 'Ствараць';

  @override
  String get noTasksYet => 'Задач яшчэ няма';

  @override
  String get tasksFromConversationsWillAppear =>
      'Задачы з вашых разнамоў паявяцца здесь.\nЦукніце Ствараць, каб дадаць адну ручна.';

  @override
  String get monthJan => 'Сцяніч';

  @override
  String get monthFeb => 'Люты';

  @override
  String get monthMar => 'Бераз';

  @override
  String get monthApr => 'Квіт';

  @override
  String get monthMay => 'Май';

  @override
  String get monthJun => 'Чэр';

  @override
  String get monthJul => 'Ліп';

  @override
  String get monthAug => 'Жнв';

  @override
  String get monthSep => 'Вер';

  @override
  String get monthOct => 'Каст';

  @override
  String get monthNov => 'Ліст';

  @override
  String get monthDec => 'Снеж';

  @override
  String get timePM => 'ВЧ';

  @override
  String get timeAM => 'ПП';

  @override
  String get actionItemUpdatedSuccessfully => 'Задача паспяхова абноўлена';

  @override
  String get actionItemCreatedSuccessfully => 'Задача паспяхова створана';

  @override
  String get actionItemDeletedSuccessfully => 'Задача паспяхова выдалена';

  @override
  String get deleteActionItem => 'Выдаліць задачу';

  @override
  String get deleteActionItemConfirmation => 'Выдаліць гэту задачу? Гэта нельзя адмяніць.';

  @override
  String get enterActionItemDescription => 'Увядзіце апісанне задачы';

  @override
  String get markAsCompleted => 'Пазначыць як завершанае';

  @override
  String get setDueDateAndTime => 'Установіць дату і час выконання';

  @override
  String get reloadingApps => 'Перагрузка прыбордаў…';

  @override
  String get loadingApps => 'Загрузка прыбордаў…';

  @override
  String get browseInstallCreateApps => 'Праглядайце, ўстанаўлівайце і стварайце прыбордаў';

  @override
  String get all => 'Усё';

  @override
  String get open => 'Адкрыць';

  @override
  String get install => 'Ўстанавіць';

  @override
  String get noAppsAvailable => 'Прыбордаў недаступна';

  @override
  String get unableToLoadApps => 'Немагчыма загрузіць прыбордаў';

  @override
  String get tryAdjustingSearchTermsOrFilters => 'Паспрабуйце адзміні​цца тэрміны пошуку ці фільтры';

  @override
  String get checkBackLaterForNewApps => 'Праверыце позней для новых прыбордаў';

  @override
  String get pleaseCheckInternetConnectionAndTryAgain => 'Будь ласка, праверыце сувязь з Інтэрнэтам і паспрабуйце зноў';

  @override
  String get createNewApp => 'Ствараць новы прыбор';

  @override
  String get buildSubmitCustomOmiApp => 'Збудуйце і падайце ваш другасны Omi прыбор';

  @override
  String get submittingYourApp => 'Адпраўка вашага прыбора…';

  @override
  String get preparingFormForYou => 'Падрыхтоўка формы для вас…';

  @override
  String get appDetails => 'Дэталі прыбора';

  @override
  String get paymentDetails => 'Дэталі плацежа';

  @override
  String get previewAndScreenshots => 'Папярэдні прагляд і скрынкі';

  @override
  String get appCapabilities => 'Магчымасці прыбора';

  @override
  String get aiPrompts => 'AI падказкі';

  @override
  String get chatPrompt => 'Чат падказка';

  @override
  String get chatPromptPlaceholder =>
      'Вы чудасны прыбор, ваша праца - адказаць на пытанні карыстальніка і заставіць яго адчуць сябе добра…';

  @override
  String get conversationPrompt => 'Падказка разнамовы';

  @override
  String get conversationPromptPlaceholder => 'Вы чудасны прыбор, вам будзе дадзена трансцыпцыя і рэзюмэ разнамовы…';

  @override
  String get notificationScopes => 'Сферы паведамленняў';

  @override
  String get appPrivacyAndTerms => 'Прыватнасць & Тэрміны прыбора';

  @override
  String get makeMyAppPublic => 'Ўчыніць мой прыбор публічным';

  @override
  String get submitAppTermsAgreement =>
      'Адпраўляючы гэты прыбор, я пагаджаюся з Тэрмінамі абслугоўвання Omi AI і Палітыкай прыватнасці';

  @override
  String get submitApp => 'Адправіць прыбор';

  @override
  String get needHelpGettingStarted => 'Вам трэба помач пачаткі?';

  @override
  String get clickHereForAppBuildingGuides => 'Цукніце здесь для даведніка па пабудове прыбордаў і дакументацыі';

  @override
  String get submitAppQuestion => 'Адправіць прыбор?';

  @override
  String get submitAppPublicDescription =>
      'Ваш прыбор будзе рэвюявацца і зрабленаў публічным. Вы можаце пачаць выкарыстоўваць яго танічна, нават падчас рэвю!';

  @override
  String get submitAppPrivateDescription =>
      'Ваш прыбор будзе рэвюявацца і зроблены даступны вам прыватна. Вы можаце пачаць выкарыстоўваць яго танічна, нават падчас рэвю!';

  @override
  String get startEarning => 'Пачніце зарабляць! 💰';

  @override
  String get connectStripeOrPayPal => 'Падключыце Stripe ці PayPal, каб атрымаць плацежы за ваш прыбор.';

  @override
  String get connectNow => 'Падключыцеся зараз';

  @override
  String get installsCount => 'Ўстаноўкі';

  @override
  String get uninstallApp => 'Удаліць прыбор';

  @override
  String get subscribe => 'Падпіс​ацца';

  @override
  String get dataAccessNotice => 'Паведамленне аб доступе да дадзеных';

  @override
  String get dataAccessWarning =>
      'Гэты прыбор будзе мець доступ да вашых дадзеных. Omi AI не адказны за тое, як вашыя дадзеныя выкарыстоўваюцца, змяняюцца ці выдаляюцца гэтым прыбором';

  @override
  String get installApp => 'Ўстанавіць прыбор';

  @override
  String get betaTesterNotice =>
      'Вы бета-тэстер гэтага прыбора. Ён яшчэ не публічны. Ён будзе публічным пасля ўхвалення.';

  @override
  String get appUnderReviewOwner => 'Ваш прыбор на рэвю і відны толькі вам. Ён будзе публічным пасля ўхвалення.';

  @override
  String get appRejectedNotice => 'Ваш прыбор быў адхінуты. Будь ласка, абнавіце дэталі прыбора і адправіце на рэвю.';

  @override
  String get setupSteps => 'Этапы ўстаноўкі';

  @override
  String get setupInstructions => 'Інструкцыі па ўстаноўцы';

  @override
  String get integrationInstructions => 'Інструкцыі па інтэграцыі';

  @override
  String get preview => 'Папярэдні прагляд';

  @override
  String get aboutTheApp => 'Аб прыборы';

  @override
  String get chatPersonality => 'Персанальнасць чата';

  @override
  String get ratingsAndReviews => 'Адзнакі & Рэвю';

  @override
  String get noRatings => 'адзнак няма';

  @override
  String ratingsCount(String count) {
    return '$count+ адзнак';
  }

  @override
  String get errorActivatingApp => 'Памылка пры ўключэнні прыбора';

  @override
  String get integrationSetupRequired => 'Калі гэта прыбор інтэграцыі, пераканайцеся, што ўстаноўка завершана.';

  @override
  String get installed => 'Ўстаноўлена';

  @override
  String get appIdLabel => 'ID прыбора';

  @override
  String get appNameLabel => 'Назва прыбора';

  @override
  String get appNamePlaceholder => 'Мой дзівосны прыбор';

  @override
  String get pleaseEnterAppName => 'Будь ласка, уведзіце назву прыбора';

  @override
  String get categoryLabel => 'Катэгорыя';

  @override
  String get selectCategory => 'Выберыце катэгорыю';

  @override
  String get descriptionLabel => 'Апісанне';

  @override
  String get appDescriptionPlaceholder =>
      'Мой дзівосны прыбор - гэта чудасны прыбор, які робіць дзівосныя рэчы. Гэта лепшы прыбор ў свеце!';

  @override
  String get pleaseProvideValidDescription => 'Будь ласка, падайце сапраўднае апісанне';

  @override
  String get appPricingLabel => 'Цаноўка прыбора';

  @override
  String get noneSelected => 'Нічога не выбрана';

  @override
  String get appIdCopiedToClipboard => 'ID прыбора скапіраван ў буфер абмену';

  @override
  String get appCategoryModalTitle => 'Катэгорыя прыбора';

  @override
  String get pricingFree => 'Бясплатна';

  @override
  String get pricingPaid => 'Платная';

  @override
  String get loadingCapabilities => 'Загрузка магчымасцей…';

  @override
  String get filterInstalled => 'Ўстаноўлена';

  @override
  String get filterMyApps => 'Мае прыбордаў';

  @override
  String get clearSelection => 'Очыстіць выбар';

  @override
  String get filterCategory => 'Катэгорыя';

  @override
  String get rating4PlusStars => '4+ зорак';

  @override
  String get rating3PlusStars => '3+ зорак';

  @override
  String get rating2PlusStars => '2+ зорак';

  @override
  String get rating1PlusStars => '1+ зорак';

  @override
  String get filterRating => 'Адзнака';

  @override
  String get filterCapabilities => 'Магчымасці';

  @override
  String get noNotificationScopesAvailable => 'Сферы паведамленняў недаступны';

  @override
  String get popularApps => 'Папулярныя прыбордаў';

  @override
  String get pleaseProvidePrompt => 'Будь ласка, адпрацуйце падказку';

  @override
  String chatWithAppName(String appName) {
    return 'Чат з $appName';
  }

  @override
  String get defaultAiAssistant => 'Стандартны AI асістэнт';

  @override
  String get readyToChat => '✨ Рэдзі чатаць!';

  @override
  String get connectionNeeded => '🌐 Злучэнне потрэбна';

  @override
  String get checkInternetConnection => 'Будь ласка, праверыце сувязь з Інтэрнэтам';

  @override
  String get wasThisHelpful => 'Гэта было дапамогай?';

  @override
  String get thankYouForFeedback => 'Дзякуй за вашы каментары!';

  @override
  String get maxFilesUploadError => 'Вы можаце загрузіць толькі 4 файлы адначасова';

  @override
  String get attachedFiles => '📎 Прыкладзеныя файлы';

  @override
  String get takePhoto => 'Зрабіць фота';

  @override
  String get captureWithCamera => 'Захопіць камерай';

  @override
  String get selectImages => 'Выберыце іміджы';

  @override
  String get chooseFromGallery => 'Выберыце з галерэі';

  @override
  String get selectFile => 'Выберыце файл';

  @override
  String get chooseAnyFileType => 'Выберыце любы тып файла';

  @override
  String get cannotReportOwnMessages => 'Вы не можаце паведаміць аб ваших паведамленнях';

  @override
  String get messageReportedSuccessfully => '✅ Паведамленне паспяхова паведамлена';

  @override
  String get confirmReportMessage => 'Паскардзіцца на гэта паведамленне?';

  @override
  String get selectChatAssistant => 'Выберыце асістэнта чата';

  @override
  String get enableMoreApps => 'Даставіць больш прыбордаў';

  @override
  String get chatCleared => 'Чат очышчаны';

  @override
  String get clearChatTitle => 'Очыстіць чат?';

  @override
  String get confirmClearChat => 'Ачысціць гэты чат? Гэта нельзя адмяніць.';

  @override
  String get copy => 'Копіяваць';

  @override
  String get share => 'Паделіцца';

  @override
  String get report => 'Паведаміць';

  @override
  String get microphonePermissionRequired => 'Дазвол мікрафона патрэбны для рабібаць звонкаў';

  @override
  String get microphonePermissionDenied =>
      'Дазвол мікрафона адхінуты. Будь ласка, дайце дазвол у Сістэмных параметрах > Прыватнасць & Бяспека > Мікрафон.';

  @override
  String failedToCheckMicrophonePermission(String error) {
    return 'Не ўдалося праверыць дазвол мікрафона: $error';
  }

  @override
  String get failedToTranscribeAudio => 'Не ўдалося трансцыбаваць аўдыё';

  @override
  String get transcribing => 'Трансцыпцыя…';

  @override
  String get discardedConversation => 'Адкінутая разнамова';

  @override
  String get at => 'у';

  @override
  String get from => 'з';

  @override
  String get copied => 'Скапіравана';

  @override
  String get copyLink => 'Копіяваць спасылку';

  @override
  String get hideTranscript => 'Схаваць стэнаграму';

  @override
  String get viewTranscript => 'Паглядзіць стэнаграму';

  @override
  String get conversationDetails => 'Дэталі разнамовы';

  @override
  String get transcript => 'Стэнаграма';

  @override
  String segmentsCount(int count) {
    return '$count сегмента';
  }

  @override
  String get noTranscriptAvailable => 'Стэнаграма недаступна';

  @override
  String get noTranscriptMessage => 'Гэтая разнамова не мае стэнаграмы.';

  @override
  String get conversationUrlCouldNotBeGenerated => 'URL разнамовы не мог быць сгенерыраны.';

  @override
  String get failedToGenerateConversationLink => 'Не ўдалося ствараць спасылку разнамовы';

  @override
  String get failedToGenerateShareLink => 'Не ўдалося ствараць спасылку для абмену';

  @override
  String get reloadingConversations => 'Перагрузка разнамоў…';

  @override
  String get user => 'Карыстальнік';

  @override
  String get starred => 'Пазначаны';

  @override
  String get date => 'Дата';

  @override
  String get noResultsFound => 'Вынікаў не знойдзена';

  @override
  String get tryAdjustingSearchTerms => 'Паспрабуйце адзміні​цца тэрміны пошуку';

  @override
  String get starConversationsToFindQuickly => 'Пазначьце разнамовы, каб знайсці іх хутка здесь';

  @override
  String noConversationsOnDate(String date) {
    return 'Разнамоў на $date няма';
  }

  @override
  String get trySelectingDifferentDate => 'Паспрабуйце выбраць іншую дату';

  @override
  String get conversations => 'Разнамовы';

  @override
  String get chat => 'Чат';

  @override
  String get actions => 'Дзеянні';

  @override
  String get syncAvailable => 'Сінхронізацыя даступна';

  @override
  String get referAFriend => 'Рэкамендаваць прыяцеля';

  @override
  String get help => 'Дапамога';

  @override
  String get pro => 'Pro';

  @override
  String get upgradeToPro => 'Абнавіць да Omi Pro';

  @override
  String get getOmiDevice => 'Атрымаць прыбор Omi';

  @override
  String get loadingMemories => 'Загрузка памятак…';

  @override
  String get allMemories => 'Усе памяткі';

  @override
  String get aboutYou => 'Аб вас';

  @override
  String get manual => 'Ручны';

  @override
  String get loadingYourMemories => 'Загрузка вашых памятак…';

  @override
  String get createYourFirstMemory => 'Ствварыце вашу першую памяць, каб пачаць';

  @override
  String get tryAdjustingFilter => 'Паспрабуйце адзміні​цца ваш пошук ці фільтр';

  @override
  String get whatWouldYouLikeToRemember => 'Што вы хочаце памятаць?';

  @override
  String get category => 'Катэгорыя';

  @override
  String get public => 'Публічна';

  @override
  String get transcriptEditLimitReached => 'Дасягнуты ліміт правак гэтай стэнаграмы. Ваша змена не захавана.';

  @override
  String get failedToSaveCheckConnection => 'Не ўдалося захаваць. Будь ласка, праверыце сувязь.';

  @override
  String get createMemory => 'Ствараць памяць';

  @override
  String get deleteMemoryConfirmation => 'Выдаліць гэты ўспамін? Гэта нельзя адмяніць.';

  @override
  String get makePrivate => 'Ўчыніць прыватнай';

  @override
  String get total => 'Усяго';

  @override
  String get makeAllMemoriesPrivate => 'Ўчыніць усе памяткі прыватнымі';

  @override
  String get makeAllMemoriesPublic => 'Ўчыніць усе памяткі публічнымі';

  @override
  String get permanentlyRemoveAllMemories => 'Назаўсёды выдаліць усе памяткі з Omi';

  @override
  String get allMemoriesAreNowPrivate => 'Усе памяткі цяпер прыватныя';

  @override
  String get allMemoriesAreNowPublic => 'Усе памяткі цяпер публічныя';

  @override
  String get clearOmisMemory => 'Очыстіць памяць Omi';

  @override
  String clearMemoryConfirmation(int count) {
    return 'Усе ўспаміны ($count) будуць выдалены. Гэта нельзя адмяніць.';
  }

  @override
  String get omisMemoryCleared => 'Памяць Omi аб вас была очышчана';

  @override
  String get welcomeToOmi => 'Вітаем у Omi';

  @override
  String get continueWithApple => 'Прадоўжыць з Apple';

  @override
  String get continueWithGoogle => 'Продолжыць з Google';

  @override
  String get byContinuingYouAgree => 'Продолжаючы, вы пагаджаецеся з нашымі ';

  @override
  String get termsOfService => 'Умовамі абслугоўвання';

  @override
  String get and => ' і ';

  @override
  String get dataAndPrivacy => 'Даннымі і Прыватнасцю';

  @override
  String get secureAuthViaAppleId => 'Бяспечная аўтэнтыфікацыя праз Apple ID';

  @override
  String get secureAuthViaGoogleAccount => 'Бяспечная аўтэнтыфікацыя праз акаўнт Google';

  @override
  String get whatWeCollect => 'Што мы збіраем';

  @override
  String get dataCollectionMessage =>
      'Продолжаючы, вашы размовы, запісы і персаналь­ная інфармацыя будуць бяспечна захоўваны на нашых серверах для прадастаўлення выснаваў на базе ШІ і ўключэння ўсіх функцый прыкладання.';

  @override
  String get dataProtection => 'Абарона даных';

  @override
  String get yourDataIsProtected => 'Вашы даныя абаронены і кіруюцца нашай ';

  @override
  String get pleaseSelectYourPrimaryLanguage => 'Пажалуйста, выберыце вашу асноўную мову';

  @override
  String get chooseYourLanguage => 'Выберыце вашу мову';

  @override
  String get searchLanguages => 'Шукаць мовы';

  @override
  String get selectALanguage => 'Выберыце мову';

  @override
  String get tryDifferentSearchTerm => 'Спрабуйце іншы тэрмін пошуку';

  @override
  String get pleaseEnterYourName => 'Пажалуйста, увядзіце ваше імя';

  @override
  String get nameMustBeAtLeast2Characters => 'Імя павінна быць не менш за 2 сімвалы';

  @override
  String get tellUsHowYouWouldLikeToBeAddressed =>
      'Скажыце нам, як вас завяць. Гэта дапамагае персаналізаваць ваш вопыт Omi.';

  @override
  String charactersCount(int count) {
    return '$count сімвалаў';
  }

  @override
  String get microphoneAccess => 'Доступ да мікрофона';

  @override
  String get recordAudioConversations => 'Запісваць аўдыёразмовы';

  @override
  String get screenRecording => 'Запіс экрана';

  @override
  String get captureSystemAudioFromMeetings => 'Захопіць сістэмны аўдыё з сустрэч';

  @override
  String get screenRecordingDescription =>
      'Omi патрабуе дазвол на запіс экрана для захопу сістэмнага аўдыё з вашых веб-сустрэч.';

  @override
  String get accessibility => 'Доступнасць';

  @override
  String get detectBrowserBasedMeetings => 'Выявіць веб-сустрэчы';

  @override
  String get accessibilityDescription =>
      'Omi патрабуе дазвол на доступнасць для выявлення, калі вы ўдзельнічаеце ў сустрэчах Zoom, Meet або Teams у вашым браўзеры.';

  @override
  String get pleaseWait => 'Пачакайце…';

  @override
  String get joinTheCommunity => 'Приєднайцеся да суполкі!';

  @override
  String get loadingProfile => 'Загрузка профіля…';

  @override
  String get profileSettings => 'Параметры профіля';

  @override
  String get noEmailSet => 'Email не ўстаноўлен';

  @override
  String get userIdCopiedToClipboard => 'ID карыстальніка скапіяван у буфер абмену';

  @override
  String get yourInformation => 'Ваша інфармацыя';

  @override
  String get setYourName => 'Ўстаноўце ваше імя';

  @override
  String get changeYourName => 'Змяніце ваше імя';

  @override
  String get voiceAndPeople => 'Голас і людзі';

  @override
  String get teachOmiYourVoice => 'Навучыце Omi вашему голасу';

  @override
  String get tellOmiWhoSaidIt => 'Скажыце Omi, хто гэта сказаў 🗣️';

  @override
  String get payment => 'Плата';

  @override
  String get addOrChangeYourPaymentMethod => 'Дадайце або змяніце спосаб платы';

  @override
  String get preferences => 'Адпавіды';

  @override
  String get helpImproveOmiBySharing => 'Дапамажыце палепшыць Omi, дзяліўшыся анонімнымі дадзенымі аналітыкі';

  @override
  String get deleteAccount => 'Выдаліць акаўнт';

  @override
  String get deleteYourAccountAndAllData => 'Выдаліце ваш акаўнт і ўсе даныя';

  @override
  String get clearLogs => 'Очысціць журналы';

  @override
  String get debugLogsCleared => 'Журналы адладкі очышчаны';

  @override
  String get exportConversations => 'Экспартаваць размовы';

  @override
  String get exportAllConversationsToJson => 'Экспартуйце ўсе вашы размовы ў JSON файл.';

  @override
  String get conversationsExportStarted => 'Экспарт размаў пачаўся. Гэта можа заняць некалькі секунд, пачакайце.';

  @override
  String get mcpDescription =>
      'Для злучэння Omi з іншымі прыкладаннямі для чытання, пошуку і кіравання вашымі спогадамі і размовамі. Создайте ключ для пачатку.';

  @override
  String get apiKeys => 'API ключы';

  @override
  String errorLabel(String error) {
    return 'Памылка: $error';
  }

  @override
  String get noApiKeysFound => 'API ключы не знойдзены. Создайте адзін для пачатку.';

  @override
  String get advancedSettings => 'Адвансаваныя параметры';

  @override
  String get triggersWhenNewConversationCreated => 'Спрацёўвае, калі створана новая размова.';

  @override
  String get triggersWhenNewTranscriptReceived => 'Спрацёўвае, калі атрыманая новая транскрыпцыя.';

  @override
  String get realtimeAudioBytes => 'Байты аўдыё ў рэальным часе';

  @override
  String get triggersWhenAudioBytesReceived => 'Спрацёўвае, калі атрыманы байты аўдыё.';

  @override
  String get everyXSeconds => 'Кожныя х секунд';

  @override
  String get triggersWhenDaySummaryGenerated => 'Спрацёўвае, калі генеруецца зводка дня.';

  @override
  String get tryLatestExperimentalFeatures => 'Спрабуйце найноўшыя эксперыментальныя функцыі ад каманды Omi.';

  @override
  String get transcriptionServiceDiagnosticStatus => 'Статус дыягностыкі сервісу транскрыпцыі';

  @override
  String get enableDetailedDiagnosticMessages => 'Ўключыце дэталёвыя дыягностычныя паведамленні з сервісу транскрыпцыі';

  @override
  String get autoCreateAndTagNewSpeakers => 'Аўтаматычна стварыць і пазначыць новых дыктараў';

  @override
  String get automaticallyCreateNewPerson => 'Аўтаматычна стварыце новую персону, калі імя выявлена ў транскрыпцыі.';

  @override
  String get pilotFeatures => 'Пілотныя функцыі';

  @override
  String get pilotFeaturesDescription => 'Гэтыя функцыі апошнямі тэстамі, і гарантыя падтрымкі не аказана.';

  @override
  String get suggestFollowUpQuestion => 'Прапанаваць дапаўняющы пытанне';

  @override
  String get saveSettings => 'Захаваць параметры';

  @override
  String get syncingDeveloperSettings => 'Сінхранізацыя параметраў распрацоўніка…';

  @override
  String get summary => 'Зводка';

  @override
  String get auto => 'Аўта';

  @override
  String get noSummaryForApp =>
      'Зводка не даступна для гэтага прыкладання. Спрабуйце іншае прыкладанне для лепшых результатаў.';

  @override
  String get tryAnotherApp => 'Спрабуйце іншае прыкладанне';

  @override
  String generatedBy(String appName) {
    return 'Генеруецца $appName';
  }

  @override
  String get overview => 'Вобраз';

  @override
  String get otherAppResults => 'Вынікі іншых прыкладанняў';

  @override
  String get unknownApp => 'Невядомае прыкладанне';

  @override
  String get noSummaryAvailable => 'Зводка не даступна';

  @override
  String get conversationNoSummaryYet => 'Гэтая размова яшчэ не мае зводкі.';

  @override
  String get chooseSummarizationApp => 'Выберыце прыкладанне для кратчайшага выкладу';

  @override
  String setAsDefaultSummarizationApp(String appName) {
    return '$appName усталяваны як прыкладанне для кратчайшага выкладу па змаўчанні';
  }

  @override
  String get letOmiChooseAutomatically => 'Дозвольце Omi выбраць най­лепшае прыкладанне аўтаматычна';

  @override
  String get deleteConversationConfirmation => 'Выдаліць гэту размову? Гэта нельзя адмяніць.';

  @override
  String get conversationDeleted => 'Размова выдалена';

  @override
  String get generatingLink => 'Генеруецца спасылка…';

  @override
  String get editConversation => 'Рэдагаваць размову';

  @override
  String get conversationLinkCopiedToClipboard => 'Спасылка на размову скапіяванаў буфер абмену';

  @override
  String get conversationTranscriptCopiedToClipboard => 'Транскрыпцыя размовы скапіяванаў буфер абмену';

  @override
  String get editConversationDialogTitle => 'Рэдагаваць размову';

  @override
  String get changeTheConversationTitle => 'Змяніце назву размовы';

  @override
  String get conversationTitle => 'Назва размовы';

  @override
  String get enterConversationTitle => 'Увядзіце назву размовы…';

  @override
  String get conversationTitleUpdatedSuccessfully => 'Назва размовы паспяхова абноўлена';

  @override
  String get failedToUpdateConversationTitle => 'Не ўдалася абнавіць назву размовы';

  @override
  String get errorUpdatingConversationTitle => 'Памылка пры абнаўленні назвы размовы';

  @override
  String get settingUp => 'Наладка…';

  @override
  String get startYourFirstRecording => 'Пачніце сваю першую запіс';

  @override
  String get preparingSystemAudioCapture => 'Падрыхтоўка захопу сістэмнага аўдыё';

  @override
  String get reconnecting => 'Перападключэнне…';

  @override
  String get recordingActive => 'Запіс актыўны';

  @override
  String get startRecording => 'Пачаць запіс';

  @override
  String resumingInCountdown(String countdown) {
    return 'Възнаўленне праз $countdownс…';
  }

  @override
  String get tapPlayToResume => 'Клацніце прайграўванне для вознаўлення';

  @override
  String get listeningForAudio => 'Слуша аўдыё…';

  @override
  String get preparingAudioCapture => 'Падрыхтоўка захопу аўдыё';

  @override
  String get clickToBeginRecording => 'Клацніце для пачатку запісу';

  @override
  String get translated => 'перавязана';

  @override
  String get liveTranscript => 'Жывая транскрыпцыя';

  @override
  String segmentsSingular(String count) {
    return '$count сегмент';
  }

  @override
  String segmentsPlural(String count) {
    return '$count сегментаў';
  }

  @override
  String get paused => 'Паўзаванна';

  @override
  String get initializing => 'Ініцыалізацыя…';

  @override
  String get recording => 'Запіс';

  @override
  String microphoneChangedResumingIn(String countdown) {
    return 'Мікрофон змяніўся. Вознаўленне праз $countdownс';
  }

  @override
  String get clickPlayToResumeOrStop => 'Клацніце прайграўванне для вознаўлення або стоп для завяршэння';

  @override
  String get settingUpSystemAudioCapture => 'Наладка захопу сістэмнага аўдыё';

  @override
  String get clickToBeginRecordingSystemAudio => 'Клацніце для пачатку запісу сістэмнага аўдыё';

  @override
  String get you => 'Вы';

  @override
  String speakerWithId(String speakerId) {
    return 'Дыктар $speakerId';
  }

  @override
  String get translatedByOmi => 'перавязана Omi';

  @override
  String get backToConversations => 'Вяртаюцца да размаў';

  @override
  String get systemAudio => 'Сістэма';

  @override
  String get mic => 'Мік';

  @override
  String audioInputSetTo(String deviceName) {
    return 'Аўдыё вход ўстаноўлен на $deviceName';
  }

  @override
  String errorSwitchingAudioDevice(String error) {
    return 'Памылка пры перамыканні аўдыёпрыстасавання: $error';
  }

  @override
  String get selectAudioInput => 'Выберыце аўдыё ўвод';

  @override
  String get loadingDevices => 'Загрузка прыстасаванняў…';

  @override
  String get settingsHeader => 'ПАРАМЕТРЫ';

  @override
  String get plansAndBilling => 'Планы і біллінг';

  @override
  String get calendarIntegration => 'Інтэграцыя календара';

  @override
  String get dailySummary => 'Щодзённая зводка';

  @override
  String get developer => 'Распрацоўнік';

  @override
  String get about => 'Аб нас';

  @override
  String get selectTime => 'Выберыце час';

  @override
  String get accountGroup => 'Акаўнт';

  @override
  String get signOutQuestion => 'Выйсці?';

  @override
  String get signOutConfirmation =>
      'Каб убачыць размовы, трэба будзе ўвайсці зноў. Спалучаная прылада і налады праграмы застануцца на гэтым тэлефоне.';

  @override
  String get customVocabularyHeader => 'АДВОЛЬНЫ СЛОЎНІК';

  @override
  String get addWordsDescription => 'Дадайце словы, якія Omi павінна распазнаць падчас транскрыпцыі.';

  @override
  String get enterWordsHint => 'Увядзіце словы (адокремлены коскамі)';

  @override
  String get dailySummaryHeader => 'ЩОДЗЁННАЯ ЗВОДКА';

  @override
  String get dailySummaryTitle => 'Щодзённая зводка';

  @override
  String get dailySummaryDescription =>
      'Атрымайце персаналізаваную зводку размаў вашага дня, дастаўленую як паведамленне.';

  @override
  String get deliveryTime => 'Час дастаўкі';

  @override
  String get subscription => 'Подпіска';

  @override
  String get viewPlansAndUsage => 'Прагледзіце планы і выкарыстанне';

  @override
  String get viewPlansDescription => 'Кіруйце вашай падпіскай і глядзіце статыстыку выкарыстання';

  @override
  String get addOrChangePaymentMethod => 'Дадайце або змяніце спосаб платы';

  @override
  String get displayOptions => 'Опцыі адлюстравання';

  @override
  String get showMeetingsInMenuBar => 'Паказаць сустрэчы ў панэлі меню';

  @override
  String get displayUpcomingMeetingsDescription => 'Адлюстраваць прыходзячыя сустрэчы ў панэлі меню';

  @override
  String get showEventsWithoutParticipants => 'Паказаць падзеі без удзельніков';

  @override
  String get includePersonalEventsDescription => 'Уключыць персанальныя падзеі без удзельніков';

  @override
  String get upcomingMeetings => 'Прыходзячыя сустрэчы';

  @override
  String get checkingNext7Days => 'Праверка наступных 7 дзён';

  @override
  String get shortcuts => 'Ярлыкі';

  @override
  String get shortcutChangeInstruction => 'Клацніце на ярлык, каб змяніць яго. Клацніце Escape для скасавання.';

  @override
  String get importDataDescription => 'Імпартуйце даныя з іншых крыніц';

  @override
  String get exportConversationsDescription => 'Экспартуйце размовы ў JSON';

  @override
  String get exportingConversations => 'Экспарт размаў…';

  @override
  String get deleteKnowledgeGraphQuestion => 'Выдаліць граф ведаў?';

  @override
  String get connectOmiWithAI => 'Злучыце Omi з помацнікамі ШІ';

  @override
  String get noAPIKeys => 'Адсутнічаюць API ключы. Создайте адзін для пачатку.';

  @override
  String get autoCreateWhenDetected => 'Аўтаматычна стварыць, калі выявлена імя';

  @override
  String get trackPersonalGoals => 'Сачыць персанальныя мэты на хатняй старонцы';

  @override
  String get endpointURL => 'URL дакрайнай кропкі';

  @override
  String get links => 'Спасылкі';

  @override
  String get discordMemberCount => '8000+ членаў на Discord';

  @override
  String get userInformation => 'Інфармацыя карыстальніка';

  @override
  String get capabilities => 'Магчымасці';

  @override
  String get previewScreenshots => 'Прагледзіце здымкі экрана';

  @override
  String get holdOnPreparingForm => 'Зачакайце, мы падрыхтоўваем форму для вас';

  @override
  String get bySubmittingYouAgreeToOmi => 'Адправляючы, вы пагаджаецеся з Omi ';

  @override
  String get termsAndPrivacyPolicy => 'Умовамі і палітыкай прыватнасці';

  @override
  String get helpsDiagnoseIssuesAutoDeletes => 'Дапамагае дыягнаставаць праблемы. Аўтаматычна выдаляецца праз 3 дні.';

  @override
  String get manageYourApp => 'Кіруйце вашым прыкладаннем';

  @override
  String get updatingYourApp => 'Абнаўленне вашага прыкладання';

  @override
  String get fetchingYourAppDetails => 'Атрыманне дэталяў вашага прыкладання';

  @override
  String get updateAppQuestion => 'Абнавіць прыкладанне?';

  @override
  String get updateAppConfirmation => 'Змяненні з\'явяцца пасля праверкі нашай камандай.';

  @override
  String get updateApp => 'Абнавіць прыкладанне';

  @override
  String get createAndSubmitNewApp => 'Стварыце і адправце новае прыкладанне';

  @override
  String appsCount(String count) {
    return 'Прыкладанні ($count)';
  }

  @override
  String privateAppsCount(String count) {
    return 'Персанальныя прыкладанні ($count)';
  }

  @override
  String publicAppsCount(String count) {
    return 'Публічныя прыкладанні ($count)';
  }

  @override
  String get no => 'Не';

  @override
  String get subscriptionCancelledSuccessfully =>
      'Подпіска скасована паспяхова. Она застанецца актыўнай да канца цякучага біллінгавога перыяду.';

  @override
  String get failedToCancelSubscription => 'Не ўдалася скасаваць падпіску. Спрабуйце яшчэ раз.';

  @override
  String get invalidPaymentUrl => 'Недапусцімы URL платы';

  @override
  String get permissionsAndTriggers => 'Дазволы і спрацовванні';

  @override
  String get chatFeatures => 'Функцыі чата';

  @override
  String get uninstall => 'Выдаліць';

  @override
  String get installs => 'УСТАЛЯВАННІ';

  @override
  String get priceLabel => 'ЦАНА';

  @override
  String get updatedLabel => 'АБНОЎЛЕНА';

  @override
  String get createdLabel => 'СТВОРЕНА';

  @override
  String get featuredLabel => 'АДЗНАЧЕНА';

  @override
  String get cancelSubscriptionQuestion => 'Скасаваць падпіску?';

  @override
  String get cancelSubscriptionConfirmation => 'Вы будзеце мець доступ да конца цякучага біллінгавога перыяду.';

  @override
  String get cancelSubscriptionButton => 'Скасаваць падпіску';

  @override
  String get cancelling => 'Скасаванне…';

  @override
  String get betaTesterMessage =>
      'Вы бета-тэстар гэтага прыкладання. Яно яшчэ не публічнае. Яно будзе публічным пасля адобрення.';

  @override
  String get appUnderReviewMessage =>
      'Вашае прыкладанне перагледаецца і адлюстраецца толькі вам. Яно будзе публічным пасля адобрення.';

  @override
  String get appRejectedMessage =>
      'Ваша прыкладанне адхілена. Пакалуйста, абнавіце дэталі прыкладання і адправце яго заноў для перагляду.';

  @override
  String get invalidIntegrationUrl => 'Недапусцімы URL інтэграцыі';

  @override
  String get tapToComplete => 'Клацніце для завяршэння';

  @override
  String get invalidSetupInstructionsUrl => 'Недапусцімы URL інструкцый наладкі';

  @override
  String get pushToTalk => 'Пацісніце для раговора';

  @override
  String get summaryPrompt => 'Промт зводкі';

  @override
  String get pleaseSelectARating => 'Пакалуйста, выберыце рэйтынг';

  @override
  String get reviewAddedSuccessfully => 'Рэцэнзія дадана паспяхова 🚀';

  @override
  String get reviewUpdatedSuccessfully => 'Рэцэнзія абноўлена паспяхова 🚀';

  @override
  String get failedToSubmitReview => 'Не ўдалася адправіць рэцэнзію. Спрабуйце яшчэ раз.';

  @override
  String get addYourReview => 'Дадайце вашу рэцэнзію';

  @override
  String get editYourReview => 'Рэдагуйце вашу рэцэнзію';

  @override
  String get writeAReviewOptional => 'Напішыце рэцэнзію (факультатыўна)';

  @override
  String get submitReview => 'Адправіць рэцэнзію';

  @override
  String get updateReview => 'Абнавіць рэцэнзію';

  @override
  String get yourReview => 'Ваша рэцэнзія';

  @override
  String get anonymousUser => 'Анонімны карыстальнік';

  @override
  String get issueActivatingApp => 'Была праблема пры ўключэнні гэтага прыкладання. Спрабуйце яшчэ раз.';

  @override
  String get dataAccessNoticeDescription =>
      'Гэта прыкладанне будзе мець доступ да вашых даных. Omi AI не адказвае за тое, як ваша прыкладанне выкарыстоўвае, змяняе або выдаляе вашы даныя';

  @override
  String get copyUrl => 'Скапіяваць URL';

  @override
  String get txtFormat => 'TXT';

  @override
  String get pdfFormat => 'PDF';

  @override
  String get weekdayMon => 'Пн';

  @override
  String get weekdayTue => 'Вт';

  @override
  String get weekdayWed => 'Ср';

  @override
  String get weekdayThu => 'Чц';

  @override
  String get weekdayFri => 'Пт';

  @override
  String get weekdaySat => 'Сб';

  @override
  String get weekdaySun => 'Вс';

  @override
  String serviceIntegrationComingSoon(String serviceName) {
    return 'Інтэграцыя $serviceName скора';
  }

  @override
  String alreadyExportedTo(String platform) {
    return 'Ужо экспартавана на $platform';
  }

  @override
  String get anotherPlatform => 'іншую платформу';

  @override
  String pleaseAuthenticateWithService(String serviceName) {
    return 'Пакалуйста, аўтэнтыфікуйцеся ў $serviceName у параметрах > інтэграцыях задач';
  }

  @override
  String addingToService(String serviceName) {
    return 'Дадаванне да $serviceName…';
  }

  @override
  String addedToService(String serviceName) {
    return 'Дадана да $serviceName';
  }

  @override
  String failedToAddToService(String serviceName) {
    return 'Не ўдалася дадаць да $serviceName';
  }

  @override
  String get permissionDeniedForAppleReminders => 'Доступ адхілены да Apple Reminders';

  @override
  String failedToCreateApiKey(String error) {
    return 'Не ўдалася стварыць API ключ пастаўшчыка: $error';
  }

  @override
  String get createAKey => 'Стварыце ключ';

  @override
  String get apiKeyRevokedSuccessfully => 'API ключ адкліклен паспяхова';

  @override
  String failedToRevokeApiKey(String error) {
    return 'Не ўдалася адкліклаць API ключ: $error';
  }

  @override
  String get omiApiKeys => 'API ключы Omi';

  @override
  String get apiKeysDescription =>
      'API ключы выкарыстоўваюцца для аўтэнтыфікацыі, калі ваша прыкладанне зносіцца з сервером Omi. Яны дазваляюць вашаму прыкладанню стварыць спогады і бяспечна атрымаць доступ да іншых сервісаў Omi.';

  @override
  String get aboutOmiApiKeys => 'Аб API ключах Omi';

  @override
  String get yourNewKey => 'Ваш новы ключ:';

  @override
  String get copyToClipboard => 'Скапіяваць у буфер абмену';

  @override
  String get pleaseCopyKeyNow => 'Пакалуйста, скапіюйце яго зараз і запішыце яго дзе-небудзь у бяспечным месцы. ';

  @override
  String get willNotSeeAgain => 'Вы не зможаце убачыць яго зноў.';

  @override
  String get revokeKey => 'Адкліклаць ключ';

  @override
  String get revokeApiKeyQuestion => 'Адкліклаць API ключ?';

  @override
  String get revokeApiKeyWarning =>
      'Праграмы, якія выкарыстоўваюць гэты ключ, страцяць доступ да API. Гэта нельзя адмяніць.';

  @override
  String get revoke => 'Адкліклаць';

  @override
  String get whatWouldYouLikeToCreate => 'Што вы хочаце стварыць?';

  @override
  String get createAnApp => 'Стварыце прыкладанне';

  @override
  String get itemApp => 'Прыкладанне';

  @override
  String keepItemPublic(String item) {
    return 'Захаваць $item публічным';
  }

  @override
  String makeItemPublicQuestion(String item) {
    return 'Зрабіць $item публічным?';
  }

  @override
  String makeItemPrivateQuestion(String item) {
    return 'Зрабіць $item персанальным?';
  }

  @override
  String makeItemPublicExplanation(String item) {
    return 'Калі вы зробіце $item публічным, яго зможе выкарыстоўваць кожны';
  }

  @override
  String makeItemPrivateExplanation(String item) {
    return 'Калі вы зробіце $item персанальным, яно перастане працаваць для ўсіх і будзе адлюстраны толькі вам';
  }

  @override
  String get manageApp => 'Кіруйце прыкладаннем';

  @override
  String deleteItemTitle(String item) {
    return 'Выдаліць $item';
  }

  @override
  String deleteItemQuestion(String item) {
    return 'Выдаліць $item?';
  }

  @override
  String deleteItemConfirmation(String item) {
    return '$item будзе выдалена. Гэта нельга адмяніць.';
  }

  @override
  String get revokeKeyQuestion => 'Адкліклаць ключ?';

  @override
  String revokeKeyConfirmation(String keyName) {
    return 'Усё, што выкарыстоўвае \"$keyName\", страціць доступ. Гэта нельзя адмяніць.';
  }

  @override
  String get createNewKey => 'Стварыце новы ключ';

  @override
  String get keyNameHint => 'напр., Claude Desktop';

  @override
  String get pleaseEnterAName => 'Пакалуйста, увядзіце імя.';

  @override
  String failedToCreateKeyWithError(String error) {
    return 'Не ўдалося стварыць ключ: $error';
  }

  @override
  String get failedToCreateKeyTryAgain => 'Не ўдалося стварыць ключ. Спрабуйце яшчэ раз.';

  @override
  String get keyCreated => 'Ключ створен';

  @override
  String get keyCreatedMessage =>
      'Ваш новы ключ створен. Пакалуйста, скапіюйце яго зараз. Вы не зможаце убачыць яго зноў.';

  @override
  String get keyWord => 'Ключ';

  @override
  String get externalAppAccess => 'Доступ зовнішняй прыкладання';

  @override
  String get externalAppAccessDescription =>
      'Наступныя ўсталяваныя прыкладанні маюць вонкавыя інтэграцыі і могуць мець доступ да вашых даных, такія як размовы і спогады.';

  @override
  String get noExternalAppsHaveAccess => 'Ніякія зовнішнія прыкладанні не маюць доступу да вашых даных.';

  @override
  String get maximumSecurityE2ee => 'Максімальная бяспека (E2EE)';

  @override
  String get importantTradeoffs => 'Важныя кампраміс:';

  @override
  String get e2eeTradeoff1 => '• Некаторыя функцыі, такія як інтэграцыі зовнішніх прыкладанняў, могуць быць вывучаны.';

  @override
  String get e2eeTradeoff2 => '• Калі вы загубіце ваш пароль, вашы даныя не могуць быць аднавлены.';

  @override
  String get featureComingSoon => 'Гэта функцыя скора адойдзе!';

  @override
  String get migrationInProgressMessage =>
      'Міграцыя ў працэсе. Вы не можаце змяніць узровень абароны, пакуль яна не завершыцца.';

  @override
  String get migrationFailed => 'Міграцыя не ўдалася';

  @override
  String migratingFromTo(String source, String target) {
    return 'Міграцыя з $source на $target';
  }

  @override
  String objectsCount(String processed, String total) {
    return '$processed / $total аб\'ектаў';
  }

  @override
  String get secureEncryption => 'Бяспечнае шыфраванне';

  @override
  String get endToEndEncryption => 'Шыфраванне ад канца да канца';

  @override
  String get dataAlwaysEncrypted =>
      'Незалежна ад узроўня, вашы даныя заўсёды шыфруюцца ў спокойнаму стане і ў транзіце.';

  @override
  String get readOnlyScope => 'Толькі чытанне';

  @override
  String get fullAccessScope => 'Поўны доступ';

  @override
  String get readScope => 'Чытанне';

  @override
  String get writeScope => 'Запіс';

  @override
  String get apiKeyCreated => 'API ключ створен!';

  @override
  String get saveKeyWarning => 'Захаваць гэты ключ зараз! Вы не зможаце убачыць яго зноў.';

  @override
  String get yourApiKey => 'ВАШ API КЛЮЧ';

  @override
  String get tapToCopy => 'Клацніце для копіяванна';

  @override
  String get copyKey => 'Скапіяваць ключ';

  @override
  String get createApiKey => 'Стварыце API ключ';

  @override
  String get accessDataProgrammatically => 'Мець доступ да вашых даных праграматычна';

  @override
  String get keyNameLabel => 'НАЗВА КЛЮЧА';

  @override
  String get keyNamePlaceholder => 'напр., Мая інтэграцыя прыкладання';

  @override
  String get permissionsLabel => 'ДАЗВОЛЫ';

  @override
  String get permissionsInfoNote => 'R = Чытанне, W = Запіс. Па змаўчанні чытанне толькі, калі нічога не выбрана.';

  @override
  String get developerApi => 'Developer API';

  @override
  String get createAKeyToGetStarted => 'Стварыце ключ для пачатку';

  @override
  String errorWithMessage(String error) {
    return 'Памылка: $error';
  }

  @override
  String get omiTraining => 'Omi обучение';

  @override
  String get trainingDataProgram => 'Праграма даных навучання';

  @override
  String get getOmiUnlimitedFree => 'Атрымайце Omi Pro бясплатна, удзельнічаючы ў даных для навучання мадэляў ШІ.';

  @override
  String get trainingDataBullets =>
      '• Вашы даныя дапамагаюць паляпшаць мадэлі ШІ\n• Дзяляцца толькі неканфідэнцыйнымі данымі';

  @override
  String get learnMoreAtOmiTraining => 'Больш дзеянняў на omi.me/training';

  @override
  String get agreeToContributeData => 'Я разумею і пагаджаюся ўнесці мае даныя для навучання ШІ';

  @override
  String get submitRequest => 'Адправіць запыт';

  @override
  String get thankYouRequestUnderReview => 'Спасібо! Ваш запыт разглядаецца. Мы повядомім вас, калі прыняты.';

  @override
  String planRemainsActiveUntil(String date) {
    return 'Ваш план застанецца актыўным да $date. Пасля гэтага вы страцяеце доступ да вашых неабмежаваных функцый.';
  }

  @override
  String get confirmCancellation => 'Потвердзіце скасаванне';

  @override
  String get keepMyPlan => 'Захаваць мой план';

  @override
  String get subscriptionSetToCancel => 'Ваша подпіска ўстаноўлена для скасавання ў канцы перыяду.';

  @override
  String get switchedToOnDevice => 'Переключыўся на транскрыпцыю на прыладзе';

  @override
  String get couldNotSwitchToFreePlan => 'Не ўдалося переключыцца на бясплатны план. Спробуйце яшчэ раз.';

  @override
  String get couldNotLoadPlans => 'Не ўдалося загрузіць даступныя планы. Спробуйце яшчэ раз.';

  @override
  String get selectedPlanNotAvailable => 'Выбраны план недаступны. Спробуйце яшчэ раз.';

  @override
  String get upgradeToAnnualPlan => 'Абнавіць на Гадавы План';

  @override
  String get importantBillingInfo => 'Важная інфармацыя аб выстаўленні сметы:';

  @override
  String get monthlyPlanContinues => 'Ваш бягучы штомесячны план будзе працягваць да канца перыяду выстаўлення сметы';

  @override
  String get paymentMethodCharged =>
      'Ваш існуючы спосаб плацежу будзе аўтаматычна дэбетаваны, калі ваш штомесячны план скончыцца';

  @override
  String get annualSubscriptionStarts => 'Ваша 12-месячная гадавая подпіска пачнецца аўтаматычна пасля спісання';

  @override
  String get thirteenMonthsCoverage => 'Вы атрымаеце 13 месяцаў пакрыцця ў сумме (бягучы месяц + 12 месяцаў гадавай)';

  @override
  String get confirmUpgrade => 'Пацвердзіць Абнаўленне';

  @override
  String get confirmPlanChange => 'Пацвердзіць Змену Плана';

  @override
  String get confirmAndProceed => 'Пацвердзіць і Прыступіць';

  @override
  String get upgradeScheduled => 'Абнаўленне Запланавана';

  @override
  String get changePlan => 'Змяніць План';

  @override
  String get upgradeAlreadyScheduled => 'Ваша абнаўленне да гадавага плана ўжо запланавана';

  @override
  String get youAreOnUnlimitedPlan => 'Вы прыйшлі да Неабмежаванага Плана.';

  @override
  String planEndedOn(String date) {
    return 'Ваш план скончыўся $date.\nПадпішыцеся яшчэ раз - вы будзеце адразу дэбетаваны за новы перыяд выстаўлення сметы.';
  }

  @override
  String yourPlanEndsOn(String plan, String date) {
    return 'Ваш план $plan заканчваецца $date.';
  }

  @override
  String resubscribeNowNoChargeUntil(String date) {
    return 'Падпішыцеся яшчэ раз, каб сахаваць свае прывілеі - плата адсуцная да $date.';
  }

  @override
  String planSetToCancelOn(String date) {
    return 'Ваш план пастаўлены на скасаванне $date.\nПадпішыцеся яшчэ раз, каб сахаваць свае прывілеі - плата адсуцная да $date.';
  }

  @override
  String get annualPlanStartsAutomatically =>
      'Ваш гадавы план пачнецца аўтаматычна, калі скончыцца ваш штомесячны план.';

  @override
  String yourPlanWillRenewOn(String plan, String date) {
    return 'Ваш план $plan будзе падаўжацца $date.';
  }

  @override
  String planRenewsOn(String date) {
    return 'Ваш план адновіцца $date.';
  }

  @override
  String get unlimitedConversations => 'Неабмежаваныя разговоры';

  @override
  String get askOmiAnything => 'Запытайцеся у Omi ўсё аб вашым жыцці';

  @override
  String get unlockOmiInfiniteMemory => 'Неабмежаваныя ўспаміны';

  @override
  String get youreOnAnnualPlan => 'Вы на Гадавым Плане';

  @override
  String get alreadyBestValuePlan => 'У вас ужо ёсць план з лучшым стаўленнем цаны да якасці. Змен не требуецца.';

  @override
  String get unableToLoadPlans => 'Немагчыма загрузіць планы';

  @override
  String get checkConnectionTryAgain => 'Праверце злучэнне і паспрабуйце яшчэ раз.';

  @override
  String get useFreePlan => 'Выкарыстаць Бясплатны План';

  @override
  String get continueText => 'Прыступіць';

  @override
  String get checkoutExistingSubscription => 'У вас ужо ёсць падпіска. Замест новай падпіскі кіруйце бягучай.';

  @override
  String get resubscribeFirstToChangePlans => 'Спачатку падпішыцеся зноў, каб змяніць план.';

  @override
  String get resubscribe => 'Падпішыцеся яшчэ раз';

  @override
  String get couldNotOpenPaymentSettings => 'Не ўдалося адкрыць параметры плацежу. Спробуйце яшчэ раз.';

  @override
  String get managePaymentMethod => 'Кіраванне Спосабам Плацежу';

  @override
  String get cancelSubscription => 'Скасаваць Падпіску';

  @override
  String endsOnDate(String date) {
    return 'Скончыцца $date';
  }

  @override
  String get active => 'Актыўны';

  @override
  String get freePlan => 'Бясплатны План';

  @override
  String get configure => 'Канфігураваць';

  @override
  String get privacyInformation => 'Інфармацыя аб Прыватнасці';

  @override
  String get yourPrivacyMattersToUs => 'Ваша Прыватнасць Важлівая для Нас';

  @override
  String get whatWeTrack => 'Што мы адсочваем';

  @override
  String get anonymityAndPrivacy => 'Анонімнасць і Прыватнасць';

  @override
  String get optInAndOptOutOptions => 'Параметры Уключэння і Выключэння';

  @override
  String get ourCommitment => 'Наша Адзвяртанне';

  @override
  String get password => 'Пароль';

  @override
  String get saveCredentials => 'Сахаваць Меркаванні';

  @override
  String get clearCredentials => 'Очыстіць Меркаванні';

  @override
  String summaryGeneratedForDate(String date) {
    return 'Рэзюмэ генеравана для $date';
  }

  @override
  String get failedToGenerateSummaryCheckConversations =>
      'Не ўдалося сгенерыраваць рэзюмэ. Пераканайцеся, што ў вас ёсць разговоры за той дзень.';

  @override
  String get summaryNotFound => 'Рэзюмэ не знойдзена';

  @override
  String get yourDaysJourney => 'Ваш Дзённы Паход';

  @override
  String get highlights => 'Асноўныя Пункты';

  @override
  String get unresolvedQuestions => 'Нявырашаныя Пытанні';

  @override
  String get decisions => 'Рашэнні';

  @override
  String get learnings => 'Навучанні';

  @override
  String get autoDeletesAfterThreeDays => 'Аўтаматычна удаляецца праз 3 дні.';

  @override
  String get knowledgeGraphDeletedSuccessfully => 'Граф Ведаў Успешна Удалены';

  @override
  String get exportStartedMayTakeFewSeconds => 'Экспорт пачаўся. Гэта можа заняць некалькі секунд…';

  @override
  String get configureDailySummaryDigest => 'Наладзьце штодзённы дайджэст задач';

  @override
  String accessesDataTypes(String dataTypes) {
    return 'Атрымліваюць доступ да $dataTypes';
  }

  @override
  String triggeredByType(String triggerType) {
    return 'запушчаны $triggerType';
  }

  @override
  String accessesAndTriggeredBy(String accessDescription, String triggerDescription) {
    return '$accessDescription і запушчаны $triggerDescription.';
  }

  @override
  String isTriggeredBy(String triggerDescription) {
    return 'Запушчаны $triggerDescription.';
  }

  @override
  String get noSpecificDataAccessConfigured => 'Немаэ канфігураванага спецыфічнага доступу да дадзеных.';

  @override
  String get minutes => 'хвіліны';

  @override
  String get omiHas => 'Omi мае:';

  @override
  String get premiumMinutesUsed => 'Прэміум хвіліны выкарыстаны.';

  @override
  String get setupOnDevice => 'Канфігураваць на прыладзе';

  @override
  String get forUnlimitedFreeTranscription => 'для неабмежаванага бясплатнага транскрыпцыі.';

  @override
  String premiumMinsLeft(int count) {
    return '$count прэміум мін паліку.';
  }

  @override
  String get alwaysAvailable => 'заўсёды даступна.';

  @override
  String get importHistory => 'Гісторыя Імпорту';

  @override
  String get noImportsYet => 'Яшчэ няма імпортаў';

  @override
  String get selectZipFileToImport => 'Абярыце файл .zip для імпорту!';

  @override
  String get otherDevicesComingSoon => 'Іншыя прыладзі скора прыйдуць';

  @override
  String get deleteAllLimitlessConversations => 'Удаліць Усе Разговоры Limitless?';

  @override
  String get deleteAllLimitlessWarning =>
      'Усе размовы, імпартаваныя з Limitless, будуць выдалены. Гэта нельзя адмяніць.';

  @override
  String deletedLimitlessConversations(int count) {
    return 'Удалены $count разговоры Limitless';
  }

  @override
  String get failedToDeleteConversations => 'Не ўдалося удаліць разговоры';

  @override
  String get deleteImportedData => 'Удаліць Імпартаваныя Дадзеныя';

  @override
  String get statusPending => 'Чакаецца';

  @override
  String get statusProcessing => 'Апрацоўка';

  @override
  String get statusCompleted => 'Завершана';

  @override
  String get statusFailed => 'Не ўдалося';

  @override
  String nConversations(int count) {
    return '$count разговоры';
  }

  @override
  String get pleaseEnterName => 'Калі ласка, уведзіце імя';

  @override
  String get nameMustBeBetweenCharacters => 'Імя павінна быць ад 2 да 40 знаках';

  @override
  String get deleteSampleQuestion => 'Удаліць Ўзор?';

  @override
  String deleteSampleConfirmation(String name) {
    return 'Узор голасу $name будзе выдалены. Гэта нельзя адмяніць.';
  }

  @override
  String get confirmDeletion => 'Пацвердзіць Удаленне';

  @override
  String deletePersonConfirmation(String name) {
    return 'Гэта выдаліць узоры голасу $name, і гэта нельга адмяніць. Рэплікі ў мінулых размовах стануць безыменнымі гаворцамі.';
  }

  @override
  String get howItWorksTitle => 'Як гэта працуе?';

  @override
  String get tapToDelete => 'Тапніце для удалення';

  @override
  String get newTag => 'НОВЫ';

  @override
  String get needHelpChatWithUs => 'Потрэба Дапамога? Пакідайцеся з Намі';

  @override
  String get localStorageEnabled => 'Мясцовае сховіще ўключана';

  @override
  String get localStorageDisabled => 'Мясцовае сховіще выключана';

  @override
  String failedToUpdateSettings(String error) {
    return 'Не ўдалося абнавіць параметры: $error';
  }

  @override
  String get privacyNotice => 'Адведамленне аб Прыватнасці';

  @override
  String get recordingsMayCaptureOthers =>
      'Запісы могуць захопіць голасы іншых. Пераканайцеся, што вы маеце согласія ў усіх удзельнікаў перад уключэннем.';

  @override
  String get enable => 'Уключыць';

  @override
  String get storeAudioOnPhone => 'Захоўваць аўдыя на тэлефоне';

  @override
  String get on => 'Ўкл.';

  @override
  String get storeAudioDescription =>
      'Апошнія размовы імгненна прайграваюцца з тэлефона. Omi захоўвае запісы за апошнія 7 дзён (да 2 ГБ) і заўсёды захоўвае аўдыя, якое яшчэ не загружана. Выберыце «Заўсёды», каб захоўваць усё.';

  @override
  String get cloudStorageEnabled => 'Облачнае сховіще ўключана';

  @override
  String get cloudStorageDisabled => 'Облачнае сховіще выключана';

  @override
  String get enableCloudStorage => 'Уключыць Облачнае Сховіще';

  @override
  String get storeAudioOnCloud => 'Захоўваць Аўдыё ў Облаку';

  @override
  String get cloudStorageDialogMessage =>
      'Ваша запісы ў рэжыме рэальнага часу будуць захаваны ў прыватным облачным сховіщы па мене, як вы гавараеце.';

  @override
  String get storeAudioCloudDescription => 'Загружае вашы запісы падчас гаварэння, каб вы маглі прайграць іх пазней.';

  @override
  String get downloadingFirmware => 'Загрузка Прашыўкі';

  @override
  String get installingFirmware => 'Ўстаноўка Прашыўкі';

  @override
  String get firmwareUpdateWarning => 'Не закрывайце прыладу і не выключайце прыладу. Гэта можа пакаваць вашу прыладу.';

  @override
  String get firmwareUpdated => 'Прашыўка Абнаўлена';

  @override
  String restartDeviceToComplete(Object deviceName) {
    return 'Калі ласка, перазагрузіце ваш $deviceName каб завяршыць абнаўленне.';
  }

  @override
  String get yourDeviceIsUpToDate => 'Ваша прылада сучаснаяс';

  @override
  String get currentVersion => 'Бягучая Версія';

  @override
  String get latestVersion => 'Апошняя Версія';

  @override
  String get whatsNew => 'Што Новага';

  @override
  String get installUpdate => 'Ўсталяваць Абнаўленне';

  @override
  String get updateNow => 'Абнавіць Зараз';

  @override
  String get updateGuide => 'Гід Абнаўлення';

  @override
  String get checkingForUpdates => 'Праверка Абнаўленняў';

  @override
  String get checkingFirmwareVersion => 'Праверка версіі прашыўкі…';

  @override
  String get firmwareUpdate => 'Абнаўленне Прашыўкі';

  @override
  String get payments => 'Плацежы';

  @override
  String get connectPaymentMethodInfo =>
      'Прыстаўце спосаб плацежу ніжэй, каб пачаць атрымліваць выплаты за вашыя прыложэнні.';

  @override
  String get selectedPaymentMethod => 'Выбраны Спосаб Плацежу';

  @override
  String get availablePaymentMethods => 'Даступныя Спосабы Плацежу';

  @override
  String get activeStatus => 'Актыўны';

  @override
  String get connectedStatus => 'Падлучана';

  @override
  String get notConnectedStatus => 'Не Падлучана';

  @override
  String get setActive => 'Ўсталяваць Актыўным';

  @override
  String get getPaidThroughStripe => 'Атрымліваць плацежі за вашыя прыложэнні праз Stripe';

  @override
  String get monthlyPayouts => 'Штомесячныя Выплаты';

  @override
  String get monthlyPayoutsDescription =>
      'Атрымліваць штомесячныя плацежы непасрэдна на ваш рахунак, калі вы дасягнеце \$10 у заробку';

  @override
  String get secureAndReliable => 'Бяспечна і Надзейна';

  @override
  String get stripeSecureDescription => 'Stripe абясцечвае бяспечныя і сваёвыя передачы вашага даходу ад прыложэння';

  @override
  String get selectYourCountry => 'Абярыце Вашу Краіну';

  @override
  String get countrySelectionPermanent => 'Ваш выбар краіны з\'яўляецца перманентным і не можа быць змянёны позней.';

  @override
  String get byClickingConnectNow => 'Клікаючы на \"Padlučyć Zara\", вы гаджаецеся з';

  @override
  String get stripeConnectedAccountAgreement => 'Пагадай Stripe Padlučanaga Raxunku';

  @override
  String get errorConnectingToStripe => 'Ошибка падлучэння да Stripe! Калі ласка, спробуйце яшчэ раз позней.';

  @override
  String get connectingYourStripeAccount => 'Падлучэнне вашага рахунку Stripe';

  @override
  String get stripeOnboardingInstructions =>
      'Калі ласка, завяршыце працэс ўбудовання Stripe ў вашы браўзеры. Гэта старонка аўтаматычна абнавіцца пасля завяршэння.';

  @override
  String get failedTryAgain => 'Не ўдалось? Спробуйце Яшчэ Раз';

  @override
  String get illDoItLater => 'Я гэта зроблю позней';

  @override
  String get successfullyConnected => 'Успешна Падлучана!';

  @override
  String get stripeReadyForPayments =>
      'Ваш рахунак Stripe цяпер гатаў атрымліваць плацежы. Вы можаце пачаць заробляць з вашых прыложэнняў адразу.';

  @override
  String get updateStripeDetails => 'Абнавіць Дадзеныя Stripe';

  @override
  String get errorUpdatingStripeDetails => 'Ошибка абнаўлення дадзеных Stripe! Калі ласка, спробуйце яшчэ раз позней.';

  @override
  String get updatePayPal => 'Абнавіць PayPal';

  @override
  String get setUpPayPal => 'Ўсталяваць PayPal';

  @override
  String get updatePayPalAccountDetails => 'Абнавіць дадзеныя вашага рахунку PayPal';

  @override
  String get connectPayPalToReceivePayments =>
      'Прыстаўце ваш рахунак PayPal, каб пачаць атрымліваць плацежы за вашыя прыложэнні';

  @override
  String get paypalEmail => 'Электронная Пошта PayPal';

  @override
  String get paypalMeLink => 'PayPal.me Спасылка';

  @override
  String get stripeRecommendation =>
      'Калі Stripe даступна ў вашай краіне, мы вельмі рэкамендуем яе выкарыстоўваць для хутчэйшых і лягчэйшых выплат.';

  @override
  String get updatePayPalDetails => 'Абнавіць Дадзеныя PayPal';

  @override
  String get savePayPalDetails => 'Сахаваць Дадзеныя PayPal';

  @override
  String get pleaseEnterPayPalEmail => 'Калі ласка, уведзіце вашу электронную пошту PayPal';

  @override
  String get pleaseEnterPayPalMeLink => 'Калі ласка, уведзіце вашу PayPal.me спасылку';

  @override
  String get doNotIncludeHttpInLink => 'Не ўключайце http ці https ці www у спасылку';

  @override
  String get pleaseEnterValidPayPalMeLink => 'Калі ласка, уведзіце сапраўдную PayPal.me спасылку';

  @override
  String get pleaseEnterValidEmail => 'Калі ласка, уведзіце сапраўдны адрас электронны пошты';

  @override
  String get syncingYourRecordings => 'Сінхранізацыя вашых запісаў';

  @override
  String get syncYourRecordings => 'Сінхранізаваць вашы запісы';

  @override
  String get syncNow => 'Сінхранізаваць Зараз';

  @override
  String get error => 'Ошибка';

  @override
  String get speechSamples => 'Ўзоры Мовы';

  @override
  String additionalSampleIndex(String index) {
    return 'Дадатковы Ўзор $index';
  }

  @override
  String durationSeconds(String seconds) {
    return 'Тривалась: $seconds секунд';
  }

  @override
  String get additionalSpeechSampleRemoved => 'Дадатковы Ўзор Мовы Выдалены';

  @override
  String get consentDataMessage =>
      'Працягваючы, вашы размовы, запісы і асабістая інфармацыя будуць надзейна захоўвацца на нашых серверах. Вашы аўдыязапісы і транскрыпцыі апрацоўваюцца староннімі сэрвісамі ШІ (уключаючы Deepgram для транскрыпцыі і OpenAI для аналізу), каб забяспечыць вас аналітыкай на аснове ШІ і ўключыць усе функцыі праграмы.';

  @override
  String get tasksEmptyStateMessage => 'Пачніце размову, каб стварыць задачу.';

  @override
  String get clearChatAction => 'Очыстіць Чат';

  @override
  String get enableApps => 'Уключыць Прыложэнні';

  @override
  String get omiAppName => 'Omi';

  @override
  String get showMore => 'Паказаць больш ↓';

  @override
  String get showLess => 'Паказаць менш ↑';

  @override
  String get loadingYourRecording => 'Загрузка вашага запісу…';

  @override
  String get photoDiscardedMessage => 'Гэта фота было адкінута, так як яно не было значнае.';

  @override
  String get analyzing => 'Аналіз…';

  @override
  String get searchCountries => 'Пошук краін';

  @override
  String get checkingAppleWatch => 'Праверка Apple Watch…';

  @override
  String get installOmiOnAppleWatch => 'Ўстаноўьце Omi на ваш\nApple Watch';

  @override
  String get installOmiOnAppleWatchDescription =>
      'Каб выкарыстоўваць ваш Apple Watch з Omi, вам трэба спачатку ўсталяваць прыложэнне Omi на вашы гадзінкі.';

  @override
  String get openOmiOnAppleWatch => 'Адкрыйце Omi на ваш\nApple Watch';

  @override
  String get openOmiOnAppleWatchDescription =>
      'Прыложэнне Omi ўстаноўлена на вашым Apple Watch. Адкрыйце яго і тапніце Пачаць, каб пачаць.';

  @override
  String get openWatchApp => 'Адкрыць Прыложэнне Watch';

  @override
  String get iveInstalledAndOpenedTheApp => 'Я Ўсталявам і Адкрыў Прыложэнне';

  @override
  String get unableToOpenWatchApp =>
      'Адкрыйце праграму Watch на iPhone. Знайдзіце Omi ў раздзеле «Даступныя праграмы» і націсніце «Усталяваць».';

  @override
  String get appleWatchConnectedSuccessfully => 'Apple Watch Успешна Падлучана!';

  @override
  String get appleWatchNotReachable =>
      'Не ўдалося злучыцца з Apple Watch. Адкрыйце Omi на гадзінніку і паспрабуйце яшчэ раз.';

  @override
  String errorCheckingConnection(String error) {
    return 'Ошибка праверкі падлучэння: $error';
  }

  @override
  String get muted => 'Адключана';

  @override
  String get processNow => 'Апрацаваць Зараз';

  @override
  String get finishedConversation => 'Завяршыць Разговор?';

  @override
  String get stopRecordingConfirmation => 'Спыніць запіс і падсумаваць размову зараз?';

  @override
  String get conversationEndsManually => 'Разговор буде скончцацца толькі ручнічна.';

  @override
  String conversationSummarizedAfterMinutes(int minutes, String suffix) {
    return 'Разговор рэзюміруецца пасля $minutes хвіліны$suffix беж мовы.';
  }

  @override
  String get dontAskAgain => 'Не пытайцеся мне яшчэ раз';

  @override
  String get waitingForTranscriptOrPhotos => 'Чаканне на транскрыпцыю ці фота…';

  @override
  String get noSummaryYet => 'Рэзюмэ яшчэ няма';

  @override
  String hints(String text) {
    return 'Падказкі: $text';
  }

  @override
  String get testConversationPrompt => 'Тэставаць Прампт Разговора';

  @override
  String get prompt => 'Прампт';

  @override
  String get result => 'Вынік:';

  @override
  String get compareTranscripts => 'Паравнаць Транскрыпцыі';

  @override
  String get notHelpful => 'Не Карысна';

  @override
  String get exportTasksWithOneTap => 'Экспартаваць задачы адным тапам!';

  @override
  String get inProgress => 'У Працэсе';

  @override
  String get photos => 'Фота';

  @override
  String get rawData => 'Сыравільная Інфармацыя';

  @override
  String get content => 'Змест';

  @override
  String get noSummary => 'Нема рэзюмэ';

  @override
  String get updateOmiFirmware => 'Абнавіць прашыўку Omi';

  @override
  String get anErrorOccurredTryAgain => 'Здарылася ошибка. Калі ласка, спробуйце яшчэ раз.';

  @override
  String get welcomeBackSimple => 'Дабро Пажаловаць Назад';

  @override
  String get addVocabularyDescription => 'Дадайце словы, якія Omi павінен распазнаваць падчас транскрыпцыі.';

  @override
  String get enterWordsCommaSeparated => 'Уведзіце словы (падзелены коміст)';

  @override
  String get whenToReceiveDailySummary => 'Кагда атрымаць ваш дзённы рэзюмэ';

  @override
  String get checkingNextSevenDays => 'Праверка наступных 7 дзён';

  @override
  String failedToDeleteError(String error) {
    return 'Не ўдалося удаліць: $error';
  }

  @override
  String get developerApiKeys => 'Ключы API Разпрацоўніка';

  @override
  String get noApiKeysCreateOne => 'Нема ключаў API. Стварыце адзін, каб пачаць.';

  @override
  String get commandRequired => '⌘ Трэба';

  @override
  String get spaceKey => 'Прабел';

  @override
  String loadMoreRemaining(String count) {
    return 'Загрузіць Больш ($count паліку)';
  }

  @override
  String wrappedTopPercentUser(String percentile) {
    return 'Топ $percentile% Карысальнік';
  }

  @override
  String get wrappedMinutes => 'хвіліны';

  @override
  String get wrappedConversations => 'разговоры';

  @override
  String get wrappedDaysActive => 'дзён актыўны';

  @override
  String get wrappedYouTalkedAbout => 'Вы Гаварыў Аб';

  @override
  String get wrappedActionItems => 'Задачы';

  @override
  String get wrappedTasksCreated => 'задачы створаны';

  @override
  String get wrappedCompleted => 'завершана';

  @override
  String wrappedCompletionRate(String rate) {
    return '$rate% Норма Завяршэння';
  }

  @override
  String get wrappedYourTopDays => 'Ваш Топ Дзён';

  @override
  String get wrappedBestMoments => 'Лучшыя Моманты';

  @override
  String get wrappedMyBuddies => 'Мая Дружыны';

  @override
  String get wrappedCouldntStopTalkingAbout => 'Не Магу Пакінуць Гавараць Аб';

  @override
  String get wrappedShow => 'ПАКАЗ';

  @override
  String get wrappedMovie => 'ФІЛЬМ';

  @override
  String get wrappedBook => 'КНІГА';

  @override
  String get wrappedCelebrity => 'ЗНАМЯНІТЫ';

  @override
  String get wrappedFood => 'ЕДА';

  @override
  String get wrappedMovieRecs => 'Рэкамендацыі Фільмаў для Дзяўчат';

  @override
  String get wrappedBiggest => 'Найбольш';

  @override
  String get wrappedStruggle => 'Барацьба';

  @override
  String get wrappedButYouPushedThrough => 'Але вы пушлі скозь 💪';

  @override
  String get wrappedWin => 'Перамога';

  @override
  String get wrappedYouDidIt => 'Вы гэта зробілі! 🎉';

  @override
  String get wrappedTopPhrases => 'Топ 5 Фраз';

  @override
  String get wrappedMins => 'мін';

  @override
  String get wrappedConvos => 'разгаворы';

  @override
  String get wrappedDays => 'дзён';

  @override
  String get wrappedMyBuddiesLabel => 'МА ДРУЖЫНЫ';

  @override
  String get wrappedObsessionsLabel => 'АБСЕСІІ';

  @override
  String get wrappedStruggleLabel => 'БАРАЦЬБА';

  @override
  String get wrappedWinLabel => 'ПЕРАМОГА';

  @override
  String get wrappedTopPhrasesLabel => 'ТОП ФРАЗЫ';

  @override
  String get wrappedLetsHitRewind => 'Давайце адмяніцца';

  @override
  String get wrappedGenerateMyWrapped => 'Генерыраваць Мой Wrapped';

  @override
  String get wrappedProcessingDefault => 'Апрацоўка…';

  @override
  String get wrappedCreatingYourStory => 'Стварэнне вашага\n2025 аповеда…';

  @override
  String get wrappedSomethingWentWrong => 'Што-то пайшло не так';

  @override
  String get wrappedAnErrorOccurred => 'Здарылася ошибка';

  @override
  String get wrappedTryAgain => 'Спробуйце Яшчэ Раз';

  @override
  String get wrappedNoDataAvailable => 'Нема даступных дадзеных';

  @override
  String get wrappedOmiLifeRecap => 'Omi Жыццё Резюмэ';

  @override
  String get wrappedSwipeUpToBegin => 'Пракруціце, каб пачаць';

  @override
  String get wrappedShareText => 'Мая 2025, запамінана Omi ✨ omi.me/wrapped';

  @override
  String get wrappedFailedToShare => 'Не ўдалось дзелік. Калі ласка, спробуйце яшчэ раз.';

  @override
  String get wrappedFailedToStartGeneration => 'Не ўдалось пачаць генерацыю. Калі ласка, спробуйце яшчэ раз.';

  @override
  String get wrappedStarting => 'Пачатак…';

  @override
  String get wrappedShare => 'Дзелік';

  @override
  String get wrappedShareYourWrapped => 'Дзеліцеся Вашым Wrapped';

  @override
  String get wrappedMy2025 => 'Мая 2025';

  @override
  String get wrappedRememberedByOmi => 'запамінана Omi';

  @override
  String get wrappedMostFunDay => 'Найбольш Забавны';

  @override
  String get wrappedMostProductiveDay => 'Найбольш Прадуктыўны';

  @override
  String get wrappedMostIntenseDay => 'Найбольш Інтэнсіўны';

  @override
  String get wrappedFunniestMoment => 'Найсмешнейшы';

  @override
  String get wrappedMostCringeMoment => 'Найбольш Нязручны';

  @override
  String get wrappedMinutesLabel => 'хвіліны';

  @override
  String get wrappedConversationsLabel => 'разговоры';

  @override
  String get wrappedDaysActiveLabel => 'дзён актыўны';

  @override
  String get wrappedTasksGenerated => 'задачы генерыраваны';

  @override
  String get wrappedTasksCompleted => 'задачы завершаны';

  @override
  String get wrappedTopFivePhrases => 'Топ 5 Фраз';

  @override
  String get wrappedAGreatDay => 'Адличны Дзень';

  @override
  String get wrappedGettingItDone => 'Усё Зроблена';

  @override
  String get wrappedAChallenge => 'Выклік';

  @override
  String get wrappedAHilariousMoment => 'Смешны Момант';

  @override
  String get wrappedThatAwkwardMoment => 'Гэта Нязручны Момант';

  @override
  String get wrappedYouHadFunnyMoments => 'У вас быў некалькі смешных моментаў гэтага году!';

  @override
  String get wrappedWeveAllBeenThere => 'Мы ўсе там былі!';

  @override
  String get wrappedFriend => 'Друг';

  @override
  String get wrappedYourBuddy => 'Ваш сябар!';

  @override
  String get wrappedNotMentioned => 'Не Упамінаны';

  @override
  String get wrappedTheHardPart => 'Цяжкая Частка';

  @override
  String get wrappedPersonalGrowth => 'Персанальны Рост';

  @override
  String get wrappedFunDay => 'Забава';

  @override
  String get wrappedProductiveDay => 'Прадуктыўны';

  @override
  String get wrappedIntenseDay => 'Інтэнсіўны';

  @override
  String get wrappedFunnyMomentTitle => 'Смешны Момант';

  @override
  String get wrappedCringeMomentTitle => 'Нязручны Момант';

  @override
  String get wrappedYouTalkedAboutBadge => 'Вы Гаварыў Аб';

  @override
  String get wrappedCompletedLabel => 'Завершана';

  @override
  String get wrappedMyBuddiesCard => 'Мая Дружыны';

  @override
  String get wrappedBuddiesLabel => 'ДРУЖЫНЫ';

  @override
  String get wrappedObsessionsLabelUpper => 'АБСЕСІІ';

  @override
  String get wrappedStruggleLabelUpper => 'БАРАЦЬБА';

  @override
  String get wrappedWinLabelUpper => 'ПЕРАМОГА';

  @override
  String get wrappedTopPhrasesLabelUpper => 'ТОП ФРАЗЫ';

  @override
  String get wrappedYourHeader => 'Ваш';

  @override
  String get wrappedTopDaysHeader => 'Топ Дзён';

  @override
  String get wrappedYourTopDaysBadge => 'Ваш Топ Дзён';

  @override
  String get wrappedBestHeader => 'Лучшыя';

  @override
  String get wrappedMomentsHeader => 'Моманты';

  @override
  String get wrappedBestMomentsBadge => 'Лучшыя Моманты';

  @override
  String get wrappedBiggestHeader => 'Найбольш';

  @override
  String get wrappedStruggleHeader => 'Барацьба';

  @override
  String get wrappedWinHeader => 'Перамога';

  @override
  String get wrappedButYouPushedThroughEmoji => 'Але вы пушлі скозь 💪';

  @override
  String get wrappedYouDidItEmoji => 'Вы гэта зробілі! 🎉';

  @override
  String get wrappedHours => 'часы';

  @override
  String get wrappedActions => 'дзеяннi';

  @override
  String get multipleSpeakersDetected => 'Выяўлена Некалькі Спікераў';

  @override
  String get multipleSpeakersDescription =>
      'Здаецца, ў запісе ёсць некалькі спікераў. Калі ласка, пераканайцеся, што вы знаходзіцеся ў спакойным месцы і спробуйце яшчэ раз.';

  @override
  String get invalidRecordingDetected => 'Выяўлена Неправільны Запіс';

  @override
  String get notEnoughSpeechDescription => 'Нема дастаткова мовы. Калі ласка, гавараеце больш і спробуйце яшчэ раз.';

  @override
  String get speechDurationDescription =>
      'Пожалуйста, переконайцеся, што вы гавораце не менш за 5 секунд і не больш за 90.';

  @override
  String get connectionLostDescription =>
      'Сувязь была перарвана. Пожалуйста, праверце сувязь з інтэрнэтам і паспрабуйце яшчэ раз.';

  @override
  String get howToTakeGoodSample => 'Як зрабіць добрую выбарку?';

  @override
  String get goodSampleInstructions =>
      '1. Переконайцеся, што вы ў цішкім месцы.\n2. Гавораце ясна і натуральна.\n3. Переконайцеся, што ваш прыбор у натуральным становішчы, на вашай шыі.\n\nПасля стварэння вы заўсёды можаце яго палепшыць або зрабіць яшчэ раз.';

  @override
  String get noDeviceConnectedUseMic => 'Прыбор не падключаны. Будзе выкарыстаны мікрафон тэлефона.';

  @override
  String get doItAgain => 'Зрабіць яшчэ раз';

  @override
  String get listenToSpeechProfile => 'Слухаць мой профіль голаса ➡️';

  @override
  String get recognizingOthers => 'Распазнаванне іншых 👀';

  @override
  String get keepGoingGreat => 'Працягвайце, вы робіце чудоўна';

  @override
  String get somethingWentWrongTryAgain => 'Нешто палося не так! Пожалуйста, паспрабуйце яшчэ раз пазней.';

  @override
  String get uploadingVoiceProfile => 'Загрузка вашага профіля голаса….';

  @override
  String get memorizingYourVoice => 'Запамінанне вашага голаса…';

  @override
  String get personalizingExperience => 'Персаналізацыя вашага досведу…';

  @override
  String get keepSpeakingUntil100 => 'Гавораце, пакуль вы не атрымаеце 100%.';

  @override
  String get greatJobAlmostThere => 'Выдатна, вы ўжо блізка';

  @override
  String get soCloseJustLittleMore => 'Так блізка, толькі крупіцу больш';

  @override
  String get notificationFrequency => 'Частата апавяшчэнняў';

  @override
  String get controlNotificationFrequency => 'Кантраліруйце, як часта Omi адпраўляе вам прааактыўныя апавяшчэнні.';

  @override
  String get yourScore => 'Ваш бал';

  @override
  String get dailyScoreBreakdown => 'Раскладанне дзённага балу';

  @override
  String get todaysScore => 'Dzеnny bal';

  @override
  String get tasksCompleted => 'Выкананыя задачы';

  @override
  String get completionRate => 'Адсотак завяршэння';

  @override
  String get howItWorks => 'Як гэта працуе';

  @override
  String get dailyScoreExplanation =>
      'Ваш дзённы бал базуецца на выкананні задач. Выканайце свае задачы, каб палепшыць ваш бал!';

  @override
  String get notificationFrequencyDescription =>
      'Кантраліруйце, як часта Omi адпраўляе вам прааактыўныя апавяшчэнні і напамінаўі.';

  @override
  String get sliderOff => 'Выкл.';

  @override
  String get sliderMax => 'Макс.';

  @override
  String summaryGeneratedFor(String date) {
    return 'Рэзюмэ створана для $date';
  }

  @override
  String get failedToGenerateSummary =>
      'Не удалося стварыць рэзюмэ. Переконайцеся, што у вас ёсць разговоры для гэтага дня.';

  @override
  String get recap => 'Адно воку';

  @override
  String deleteQuoted(String name) {
    return 'Выдаліць \"$name\"';
  }

  @override
  String moveConversationsTo(int count) {
    return 'Перамясціць $count разговор(аў) у:';
  }

  @override
  String get noFolder => 'Нема папкі';

  @override
  String get removeFromAllFolders => 'Выдаліць з усіх папак';

  @override
  String get searchAppsPlaceholder => 'Пошук 1500+ прыкладанняў';

  @override
  String get filters => 'Фільтры';

  @override
  String get frequencyOff => 'Выкл.';

  @override
  String get frequencyMinimal => 'Мінімальна';

  @override
  String get frequencyLow => 'Нізка';

  @override
  String get frequencyBalanced => 'Збалансавана';

  @override
  String get frequencyHigh => 'Высока';

  @override
  String get frequencyMaximum => 'Максімальна';

  @override
  String get frequencyDescOff => 'Без прааактыўных апавяшчэнняў';

  @override
  String get frequencyDescMinimal => 'Толькі тэрміновае, каля 1–3 на дзень';

  @override
  String get frequencyDescLow => 'Толькі важнае, каля 3–5 на дзень';

  @override
  String get frequencyDescBalanced => 'Карысныя прапановы, каля 5–8 на дзень';

  @override
  String get frequencyDescHigh => 'Больш прапаноў, каля 6–9 на дзень';

  @override
  String get frequencyDescMaximum => 'Кожная карысная сувязь, да 9 на дзень';

  @override
  String get clearChatQuestion => 'Ачысціць чат?';

  @override
  String get syncingMessages => 'Синхранізацыя паведамленняў з сервером…';

  @override
  String get chatAppsTitle => 'Прыкладанні чата';

  @override
  String get selectApp => 'Абраць прыкладанне';

  @override
  String get noChatAppsEnabled =>
      'Няма ўключаных прыкладанняў чата.\nНатісніце \"Ўключыць прыкладанні\", каб дадаць яшчэ.';

  @override
  String get disable => 'Выключыць';

  @override
  String get photoLibrary => 'Бібліятэка фотаў';

  @override
  String get chooseFile => 'Абраць файл';

  @override
  String get connectAiAssistantsToYourData => 'Падлучыце AI асістэнтаў да ваших даных';

  @override
  String get oAuth => 'OAuth';

  @override
  String get trackYourGoalsOnHomepage => 'Śleдзьце свае личныя мэты на галаўнай старонцы';

  @override
  String get deleteRecording => 'Выдаліць запіс';

  @override
  String get thisCannotBeUndone => 'Гэта нельзя адмяніць.';

  @override
  String get sdCard => 'SD картка';

  @override
  String get fromSd => 'З SD';

  @override
  String get limitless => 'Limitless';

  @override
  String get syncingStatus => 'Синхранізацыя';

  @override
  String get failedStatus => 'Не вышло';

  @override
  String etaLabel(String time) {
    return 'ETA: $time';
  }

  @override
  String get phone => 'Тэлефон';

  @override
  String get cancelSync => 'Скасаваць синхранізацыю';

  @override
  String get cancelSyncMessage => 'Даныя, якія ўжо звантажаны, будуць сахаваны. Вы можаце пановіць пазней.';

  @override
  String get syncCancelled => 'Синхранізацыя скасавана';

  @override
  String get deleteProcessedFiles => 'Выдаліць апрацаваныя файлы';

  @override
  String get processedFilesDeleted => 'Апрацаваныя файлы выдалены';

  @override
  String get deviceNotResponding => 'Прыбор не адрэагаваў. Пожалуйста, паспрабуйце яшчэ раз.';

  @override
  String get sdCardProcessing => 'Апрацаванне SD картка';

  @override
  String sdCardProcessingMessage(int count) {
    return 'Апрацаванне $count запісу(ў). Файлы будуць выдалены з SD картка пасля.';
  }

  @override
  String get process => 'Апрацаваць';

  @override
  String get processingFailed => 'Апрацаванне не вышло';

  @override
  String get downloadingFromSdCard => 'Загрузка з SD картка';

  @override
  String conversationsCreated(int count) {
    return '$count разговор(аў) стварана';
  }

  @override
  String get internetRequired => 'Інтэрнэт патрэбны';

  @override
  String get processAudio => 'Апрацаваць аудыё';

  @override
  String get start => 'Пачаць';

  @override
  String get noRecordings => 'Няма запісаў';

  @override
  String get audioFromOmiWillAppearHere => 'Аудыё з вашага прыбора Omi будзе пацвяршана тут';

  @override
  String get deleteProcessed => 'Выдаліць апрацаваныя';

  @override
  String get tryDifferentFilter => 'Паспрабуйце іншы фільтр';

  @override
  String get recordings => 'Запісы';

  @override
  String get enableRemindersAccess =>
      'Пожалуйста, ўключыце доступ да напамінаўяў ў налладах, каб выкарыстоўваць Apple Reminders';

  @override
  String todayAtTime(String time) {
    return 'Сёння ў $time';
  }

  @override
  String yesterdayAtTime(String time) {
    return 'Учора ў $time';
  }

  @override
  String get lessThanAMinute => 'Менш за хвіліну';

  @override
  String estimatedMinutes(int count) {
    return '~$count хвіліна(м)';
  }

  @override
  String estimatedHours(int count) {
    return '~$count гадзіна(м)';
  }

  @override
  String estimatedTimeRemaining(String time) {
    return 'Прыблізны: $time засталося';
  }

  @override
  String get summarizingConversation => 'Рэзюмаванне разговора…\nГэта можа занять некалькі секунд';

  @override
  String get resummarizingConversation => 'Пераўтварэнне разговора…\nГэта можа занять некалькі секунд';

  @override
  String get nothingInterestingRetry => 'Нічога цікавага не знойдзена,\nхочаце паспрабаваць яшчэ раз?';

  @override
  String get noSummaryForConversation => 'Рэзюмэ не даступна\nдля гэтага разговора.';

  @override
  String get unknownLocation => 'Невядомае месцазнаходжанне';

  @override
  String get couldNotLoadMap => 'Не вышло загрузіць карту';

  @override
  String get triggerConversationIntegration => 'Запусціць інтэграцыю разговора, созданного';

  @override
  String get webhookUrlNotSet => 'URL webhook не ўстаўлены';

  @override
  String get setWebhookUrlInSettings =>
      'Пожалуйста, ўстаўце URL webhook ў налады разработчыка, каб выкарыстоўваць гэтую функцыю.';

  @override
  String get sendWebUrl => 'Адправіць URL вэба';

  @override
  String get sendTranscript => 'Адправіць транскрыпцыю';

  @override
  String get sendSummary => 'Адправіць рэзюмэ';

  @override
  String get debugModeDetected => 'Праверка рэжыму выявлена';

  @override
  String get performanceReduced => 'Прадуктыўнасць скошана ў 5-10 разоў. Выкарыстайце рэжым выпуску.';

  @override
  String autoClosingInSeconds(int seconds) {
    return 'Аўтаматычна закрывацца ў ${seconds}s';
  }

  @override
  String get modelRequired => 'Мадэль патрэбна';

  @override
  String get downloadWhisperModel => 'Пожалуйста, загрузьце мадэль Whisper перад тым, як захаваць.';

  @override
  String get deviceNotCompatible => 'Прыбор не сумяшчаўны';

  @override
  String get deviceRequirements => 'Ваш прыбор не адпавядае патрабаванням для транскрыпцыі на прыборы.';

  @override
  String get willLikelyCrash => 'Ўключэнне гэтага, верагодна, прывядзе да краху або замарожання прыкладання.';

  @override
  String get transcriptionSlowerLessAccurate => 'Транскрыпцыя будзе значна павольнейшая і менш дакладная.';

  @override
  String get proceedAnyway => 'Працягнуць у любым выпадку';

  @override
  String get olderDeviceDetected => 'Старэйшы прыбор выявлены';

  @override
  String get onDeviceSlower => 'Транскрыпцыя на прыборы можа быць павольнейшая на гэтым прыборы.';

  @override
  String get batteryUsageHigher => 'Выкарыстанне батарэі будзе вышэй за облачную транскрыпцыю.';

  @override
  String get considerOmiCloud => 'Разгледайце выкарыстанне Omi Cloud для лепшай прадуктыўнасці.';

  @override
  String get highResourceUsage => 'Высокае выкарыстанне рэсурсаў';

  @override
  String get onDeviceIntensive => 'Транскрыпцыя на прыборы вельмі інтэнсіўная ў вычыслядель.';

  @override
  String get batteryDrainIncrease => 'Дранаж батарэі значна павеліцца.';

  @override
  String get deviceMayWarmUp => 'Прыбор можа наніцца падчас доўгого выкарыстання.';

  @override
  String get speedAccuracyLower => 'Хутквасць і дакладнасць могуць быць ніжэй за облачныя мадэлі.';

  @override
  String get cloudProvider => 'Облачны пастаўшчык';

  @override
  String get viewUsage => 'Прагляд выкарыстання';

  @override
  String get localProcessingInfo =>
      'Аудыё апрацоўваецца лакальна. Працуе аўтаномна, больш прыватна, але выкарыстоўвае больш батарэі.';

  @override
  String get model => 'Мадэль';

  @override
  String get performanceWarning => 'Папярэджаны аб прадуктыўнасці';

  @override
  String get largeModelWarning =>
      'Гэтая мадэль вельмі воладзьма і можа прывесці да краху прыкладання або працаваць вельмі павольна на мабільных прыборах.\n\nРакамендаваны \"small\" ці \"base\".';

  @override
  String get usingNativeIosSpeech => 'Выкарыстанне родзімага распазнавання маўлення iOS';

  @override
  String get noModelDownloadRequired =>
      'Будзе выкарыстаны родзім рухавік маўлення вашага прыбора. Загрузка мадэлі не патрэбна.';

  @override
  String get modelReady => 'Мадэль готавая';

  @override
  String get redownload => 'Загрузіць яшчэ раз';

  @override
  String get doNotCloseApp => 'Пожалуйста, не закрывайце прыкладанне.';

  @override
  String get downloading => 'Загрузка…';

  @override
  String get downloadModel => 'Загрузіць мадэль';

  @override
  String estimatedSize(String size) {
    return 'Прыблізны памер: ~$size MB';
  }

  @override
  String availableSpace(String space) {
    return 'Даступна месца: $space';
  }

  @override
  String get notEnoughSpace => 'Папярэджаны: Няма дастатковага месца!';

  @override
  String get download => 'Загрузіць';

  @override
  String downloadError(String error) {
    return 'Памылка загрузкі: $error';
  }

  @override
  String get cancelled => 'Скасавана';

  @override
  String get deviceNotCompatibleTitle => 'Прыбор не сумяшчаўны';

  @override
  String get deviceNotMeetRequirements => 'Ваш прыбор не адпавядае патрабаванням для транскрыпцыі на прыборы.';

  @override
  String get transcriptionSlowerOnDevice => 'Транскрыпцыя на прыборы можа быць павольнейшая на гэтым прыборы.';

  @override
  String get computationallyIntensive => 'Транскрыпцыя на прыборы вельмі інтэнсіўная ў вычыслядель.';

  @override
  String get batteryDrainSignificantly => 'Дранаж батарэі значна павеліцца.';

  @override
  String get audioProcessedLocally =>
      'Аудыё апрацоўваецца лакальна. Працуе аўтаномна, больш прыватна, але выкарыстоўвае больш батарэі.';

  @override
  String get languageLabel => 'Мова';

  @override
  String get modelLabel => 'Мадэль';

  @override
  String get modelTooLargeWarning =>
      'Гэтая мадэль вельмі воладзьма і можа прывесці да краху прыкладання або працаваць вельмі павольна на мабільных прыборах.\n\nРакамендаваны \"small\" ці \"base\".';

  @override
  String get nativeEngineNoDownload =>
      'Будзе выкарыстаны родзім рухавік маўлення вашага прыбора. Загрузка мадэлі не патрэбна.';

  @override
  String modelReadyWithName(String model) {
    return 'Мадэль готавая ($model)';
  }

  @override
  String get reDownload => 'Загрузіць яшчэ раз';

  @override
  String downloadingModelProgress(String model, String received, String total) {
    return 'Загрузка $model: $received / $total MB';
  }

  @override
  String preparingModel(String model) {
    return 'Падрыхтоўка $model…';
  }

  @override
  String downloadErrorWithMessage(String error) {
    return 'Памылка загрузкі: $error';
  }

  @override
  String estimatedSizeWithValue(String size) {
    return 'Прыблізны памер: ~$size MB';
  }

  @override
  String availableSpaceWithValue(String space) {
    return 'Даступна месца: $space';
  }

  @override
  String get omiTranscriptionOptimized =>
      'Жывая расшыфроўка Omi створана для размоў у рэальным часе і пазначае, хто што сказаў.';

  @override
  String get reset => 'Скінуць';

  @override
  String get useTemplateFrom => 'Выкарыстоўваць шаблон з';

  @override
  String get selectProviderTemplate => 'Абраць шаблон пастаўшчыка…';

  @override
  String get quicklyPopulateResponse => 'Хутка запоўніце вядомым фарматам адказу пастаўшчыка';

  @override
  String get quicklyPopulateRequest => 'Хутка запоўніце вядомым фарматам запыту пастаўшчыка';

  @override
  String get invalidJsonError => 'Няправільны JSON';

  @override
  String downloadModelWithName(String model) {
    return 'Загрузіць мадэль ($model)';
  }

  @override
  String modelNameWithFile(String model) {
    return 'Мадэль: $model';
  }

  @override
  String get device => 'Прыбор';

  @override
  String get chatAssistantsTitle => 'Асістэнты чата';

  @override
  String get permissionReadConversations => 'Чытаць разговоры';

  @override
  String get permissionReadMemories => 'Чытаць памяць';

  @override
  String get permissionReadTasks => 'Чытаць задачы';

  @override
  String get permissionCreateConversations => 'Стварыць разговоры';

  @override
  String get permissionCreateMemories => 'Стварыць памяць';

  @override
  String get permissionTypeAccess => 'Доступ';

  @override
  String get permissionTypeCreate => 'Стварыць';

  @override
  String get permissionTypeTrigger => 'Запусціць';

  @override
  String get permissionDescReadConversations => 'Гэтае прыкладанне можа адкрыць доступ да вашых разговораў.';

  @override
  String get permissionDescReadMemories => 'Гэтае прыкладанне можа адкрыць доступ да вашой памяці.';

  @override
  String get permissionDescReadTasks => 'Гэтае прыкладанне можа адкрыць доступ да ваших задач.';

  @override
  String get permissionDescCreateConversations => 'Гэтае прыкладанне можа стварыць новыя разговоры.';

  @override
  String get permissionDescCreateMemories => 'Гэтае прыкладанне можа стварыць новую памяць.';

  @override
  String get realtimeListening => 'Слуханне ў рэальным часе';

  @override
  String get setupCompleted => 'Завершана';

  @override
  String get pleaseSelectRating => 'Пожалуйста, абярыце адзнаку';

  @override
  String get writeReviewOptional => 'Напісаць адгук (неабавязаельна)';

  @override
  String get setupQuestionsIntro => 'Дапамажыце нам палепшыць Omi, адпавядаючы на некалькі пытанняў. 🫶 💜';

  @override
  String get setupQuestionProfession => '1. Што вы робіце?';

  @override
  String get setupQuestionUsage => '2. Дзе вы плануеце выкарыстоўваць сваю Omi?';

  @override
  String get setupQuestionAge => '3. Якой ваш ўзрост?';

  @override
  String get setupAnswerAllQuestions => 'Вы яшчэ не адпавяділі на ўсе пытанні! 🥺';

  @override
  String get setupSkipHelp => 'Прапусціць, я не хачу дапамагаць :C';

  @override
  String get professionEntrepreneur => 'Прадпрымальнік';

  @override
  String get professionSoftwareEngineer => 'Інжынер па апрацоўцы';

  @override
  String get professionProductManager => 'Менеджэр прадукту';

  @override
  String get professionExecutive => 'Кіраўнік';

  @override
  String get professionSales => 'Продажі';

  @override
  String get professionStudent => 'Студэнт';

  @override
  String get usageAtWork => 'На пра­цы';

  @override
  String get usageIrlEvents => 'Мерапрыемства IRL';

  @override
  String get usageOnline => 'В сеціве';

  @override
  String get usageSocialSettings => 'У сацыальных параўдах';

  @override
  String get usageEverywhere => 'Скрыж ва ўсюды';

  @override
  String get customBackendUrlTitle => 'Адмысловы URL бэкэнда';

  @override
  String get backendUrlLabel => 'URL бэкэнда';

  @override
  String get saveUrlButton => 'Захаваць URL';

  @override
  String get enterBackendUrlError => 'Пожалуйста, ўвядзіце URL бэкэнда';

  @override
  String get urlMustEndWithSlashError => 'URL мусіць заканчвацца на \"/\"';

  @override
  String get invalidUrlError => 'Пожалуйста, ўвядзіце дакладны URL';

  @override
  String get backendUrlSavedSuccess => 'URL бэкэнда сахаваны паспяхова!';

  @override
  String get signInTitle => 'Уваход';

  @override
  String get signInButton => 'Уваход';

  @override
  String get enterEmailError => 'Пожалуйста, ўвядзіце ваш email';

  @override
  String get invalidEmailError => 'Пожалуйста, ўвядзіце дакладны email';

  @override
  String get enterPasswordError => 'Пожалуйста, ўвядзіце ваш пароль';

  @override
  String get passwordMinLengthError => 'Пароль мусіць быць адна ў 8 сімвалаў';

  @override
  String get signInSuccess => 'Уваход паспяхово!';

  @override
  String get alreadyHaveAccountLogin => 'Ужо ёсць рахунак? Увайдзіце';

  @override
  String get emailLabel => 'Email';

  @override
  String get passwordLabel => 'Пароль';

  @override
  String get createAccountTitle => 'Стварыць рахунак';

  @override
  String get nameLabel => 'Імя';

  @override
  String get repeatPasswordLabel => 'Паўтарыць пароль';

  @override
  String get signUpButton => 'Зарэгістравацца';

  @override
  String get enterNameError => 'Пожалуйста, ўвядзіце ваше імя';

  @override
  String get passwordsDoNotMatch => 'Паролі не супадаюць';

  @override
  String get signUpSuccess => 'Рэгістрацыя паспяхова!';

  @override
  String get loadingKnowledgeGraph => 'Загрузка графіка ведаў…';

  @override
  String get noKnowledgeGraphYet => 'Графіка ведаў яшчэ нема';

  @override
  String get buildingKnowledgeGraphFromMemories => 'Пабудова графіка ведаў з памяці…';

  @override
  String get knowledgeGraphWillBuildAutomatically =>
      'Ваш графік ведаў будзе пабудаваны аўтаматычна, калі вы стварыце новыя памяці.';

  @override
  String get buildGraphButton => 'Пабудаваць графік';

  @override
  String get checkOutMyMemoryGraph => 'Праверыце мой графік памяці!';

  @override
  String get getButton => 'Атрымаць';

  @override
  String openingApp(String appName) {
    return 'Адкрыванне $appName…';
  }

  @override
  String get writeSomething => 'Напішыце нешто';

  @override
  String get submitReply => 'Адправіць адказ';

  @override
  String get editYourReply => 'Адрэдагаваць ваш адказ';

  @override
  String get replyToReview => 'Адказаць на адгук';

  @override
  String get rateAndReviewThisApp => 'Адзнаціць і адправіць адгук гэтага прыкладання';

  @override
  String get noChangesInReview => 'Няма змен у адгуку для абнаўлення.';

  @override
  String get cantRateWithoutInternet => 'Нельзя адзнаціць прыкладанне без сувязі з інтэрнэтам.';

  @override
  String get appAnalytics => 'Аналітыка прыкладання';

  @override
  String get learnMoreLink => 'узнаць больш';

  @override
  String get moneyEarned => 'Зарабіены грошы';

  @override
  String get writeYourReply => 'Напішыце ваш адказ…';

  @override
  String get replySentSuccessfully => 'Адказ адправлены паспяхово';

  @override
  String failedToSendReply(String error) {
    return 'Не вышло адправіць адказ: $error';
  }

  @override
  String get send => 'Адправіць';

  @override
  String starFilter(int count) {
    return '$count звязда';
  }

  @override
  String get noReviewsFound => 'Адгукаў не знойдзена';

  @override
  String get editReply => 'Адрэдагаваць адказ';

  @override
  String get reply => 'Адказаць';

  @override
  String starFilterLabel(int count) {
    return '$count звязда';
  }

  @override
  String get sharePublicLink => 'Дзелісь публічным спасылкай';

  @override
  String get connectedKnowledgeData => 'Падлучаныя даныя ведаў';

  @override
  String get enterName => 'Ўвядзіце імя';

  @override
  String get goal => 'МЭТА';

  @override
  String get tapToTrackThisGoal => 'Натісніце, каб сцягнуць гэту мэту';

  @override
  String get tapToSetAGoal => 'Натісніце, каб ўстаўіць мэту';

  @override
  String get processedConversations => 'Апрацаваны разговоры';

  @override
  String get updatedConversations => 'Абнаўленыя разговоры';

  @override
  String get newConversations => 'Новыя разговоры';

  @override
  String get summaryTemplate => 'Шаблон рэзюмэ';

  @override
  String get suggestedTemplates => 'Прапанаваны шаблоны';

  @override
  String get otherTemplates => 'Іншыя шаблоны';

  @override
  String get availableTemplates => 'Даступныя шаблоны';

  @override
  String get getCreative => 'Будзьце крэатыўны';

  @override
  String get defaultLabel => 'Па змоўчанню';

  @override
  String get lastUsedLabel => 'Апошняе выкарыстанне';

  @override
  String get setDefaultApp => 'Устаўіць прыкладанне па змоўчанню';

  @override
  String setDefaultAppContent(String appName) {
    return 'Ўстаўіць $appName як адмысловае прыкладанне рэзюмавання?\n\nГэтае прыкладанне будзе аўтаматычна выкарыстоўвацца для ўсіх будучых рэзюме разговораў.';
  }

  @override
  String get setDefaultButton => 'Устаўіць па змоўчанню';

  @override
  String setAsDefaultSuccess(String appName) {
    return '$appName ўстаўлена як адмысловае прыкладанне рэзюмавання';
  }

  @override
  String get createCustomTemplate => 'Стварыць адмысловы шаблон';

  @override
  String get allTemplates => 'Усе шаблоны';

  @override
  String failedToInstallApp(String appName) {
    return 'Не вышло ўстаноўць $appName. Пожалуйста, паспрабуйце яшчэ раз.';
  }

  @override
  String errorInstallingApp(String appName, String error) {
    return 'Памылка ўстаноўкі $appName: $error';
  }

  @override
  String tagSpeaker(int speakerId) {
    return 'Пазначыць дыктара $speakerId';
  }

  @override
  String get personNameAlreadyExists => 'Персона з гэтым імем ужо існуе.';

  @override
  String get selectYouFromList => 'Каб пазначыць сябе, пожалуйста, абярыце \"Вы\" са спіса.';

  @override
  String get enterPersonsName => 'Ўвядзіце імя персоны';

  @override
  String get addPerson => 'Дадаць персону';

  @override
  String tagOtherSegmentsFromSpeaker(int selected, int total) {
    return 'Пазначыць іншыя сегменты з гэтага дыктара ($selected/$total)';
  }

  @override
  String get tagOtherSegments => 'Пазначыць іншыя сегменты';

  @override
  String get managePeople => 'Кіраваць людзьмі';

  @override
  String get shareViaSms => 'Дзелісь праз SMS';

  @override
  String get selectContactsToShareSummary => 'Абярыце контакты, каб дзелініцца рэзюмэ разговара';

  @override
  String get searchContactsHint => 'Шукаць контакты';

  @override
  String contactsSelectedCount(int count) {
    return '$count выбрана';
  }

  @override
  String get clearAllSelection => 'Ачысціць ўсё';

  @override
  String get selectContactsToShare => 'Абярыце контакты для дзяління';

  @override
  String shareWithContactCount(int count) {
    return 'Дзелісь з $count контактам';
  }

  @override
  String shareWithContactsCount(int count) {
    return 'Дзелісь з $count контактамі';
  }

  @override
  String get contactsPermissionRequired => 'Дозвол контактаў патрэбны';

  @override
  String get contactsPermissionRequiredForSms => 'Дозвол контактаў патрэбны для дзяління праз SMS';

  @override
  String get grantContactsPermissionForSms => 'Пожалуйста, даруйце дозвол контактаў для дзяління праз SMS';

  @override
  String get noContactsWithPhoneNumbers => 'Контакты з нумарамі тэлефонаў не знойдзены';

  @override
  String get noContactsMatchSearch => 'Контакты, якія адпавядаюць вашаму пошуку, не знойдзены';

  @override
  String get failedToLoadContacts => 'Не вышло загрузіць контакты';

  @override
  String get failedToPrepareConversationForSharing =>
      'Не вышло падрыхтаваць разговор для дзяління. Пожалуйста, паспрабуйце яшчэ раз.';

  @override
  String get couldNotOpenSmsApp => 'Не вышло адкрыць прыкладанне SMS. Пожалуйста, паспрабуйце яшчэ раз.';

  @override
  String heresWhatWeDiscussed(String link) {
    return 'Вось што мы толькі што абмяркоўвалі: $link';
  }

  @override
  String itemCopiedToClipboard(String item) {
    return '$item скапіяваны ў буфер абмену';
  }

  @override
  String connectingToDeviceName(String deviceName) {
    return 'Падлучэнне да $deviceName';
  }

  @override
  String connectToDeviceName(String deviceName) {
    return 'Падлучыцца да $deviceName';
  }

  @override
  String get recordingDetails => 'Дэталі запісу';

  @override
  String get storageLocationSdCard => 'SD картка';

  @override
  String get storageLocationLimitlessPendant => 'Limitless кулон';

  @override
  String get storageLocationPhone => 'Тэлефон';

  @override
  String get storageLocationPhoneMemory => 'Тэлефон (памяць)';

  @override
  String storedOnDevice(String deviceName) {
    return 'Сахавана на $deviceName';
  }

  @override
  String get transferring => 'Пераноса…';

  @override
  String get transferRequired => 'Пераноса патрэбна';

  @override
  String get downloadingAudioFromSdCard => 'Загрузка аудыё з SD картка вашага прыбора';

  @override
  String get transferRequiredDescription =>
      'Гэты запіс сахаваны на SD картка вашага прыбора. Перамясціце яго на ваш тэлефон, каб слухаць ці дзелініцца.';

  @override
  String get cancelTransfer => 'Скасаваць пераноса';

  @override
  String get transferToPhone => 'Перамясціць на тэлефон';

  @override
  String get privateAndSecureOnDevice => 'Захавана на гэтым тэлефоне';

  @override
  String get recordingInfo => 'Інфармацыя запісу';

  @override
  String get transferInProgress => 'Пераноска выконваецца…';

  @override
  String get shareRecording => 'Абагуліць запіс';

  @override
  String get deleteRecordingConfirmation => 'Гэта нельзя адмяніць.';

  @override
  String get recordingIdLabel => 'ID запісу';

  @override
  String get dateTimeLabel => 'Дата і час';

  @override
  String get durationLabel => 'Трыванне';

  @override
  String get audioFormatLabel => 'Фармат аўдыё';

  @override
  String get storageLocationLabel => 'Месцазнаходжанне сховішча';

  @override
  String get estimatedSizeLabel => 'Прыблізны памер';

  @override
  String get deviceModelLabel => 'Мадэль прыстасавання';

  @override
  String get deviceIdLabel => 'ID прыстасавання';

  @override
  String get statusLabel => 'Статус';

  @override
  String get statusProcessed => 'Апрацавана';

  @override
  String get statusUnprocessed => 'Не апрацавана';

  @override
  String get transferCompleteMessage => 'Пераноска завершана! Вы можаце граць гэты запіс.';

  @override
  String transferFailedMessage(String error) {
    return 'Пераноска не атрымалася: $error';
  }

  @override
  String get transferCancelled => 'Пераноска скасавана';

  @override
  String get bluetoothSyncEnabled => 'Синхранізацыя Bluetooth ўключана';

  @override
  String get bluetooth => 'Bluetooth';

  @override
  String get bleSpeed => '~30 KB/s праз BLE';

  @override
  String get bluetoothMethodDescription =>
      'Выкарыстоўвае стандартнае Bluetooth Low Energy злучэнне. Павольней, але не ўплывае на ваше WiFi злучэнне.';

  @override
  String get selected => 'Выбрана';

  @override
  String get selectOption => 'Выбраць';

  @override
  String get lowBatteryAlertTitle => 'Абвяшчэнне пра нізкі заряд батарэі';

  @override
  String lowBatteryAlertBody(int level) {
    return 'Ваша батарэя на $level%. Час пазарадзіць! 🔋';
  }

  @override
  String get batteryFullyChargedTitle => 'Omi поўнасцю зараджаны';

  @override
  String get batteryFullyChargedBody => 'Ваш прылада Omi поўнасцю зараджана. Можаце адключыць!';

  @override
  String get deviceDisconnectedNotificationTitle => 'Ваша прыстасаванне Omi адключылося';

  @override
  String get deviceDisconnectedNotificationBody => 'Калі ласка, перазлучыцеся, каб пацягнуць Omi.';

  @override
  String get firmwareUpdateAvailable => 'Абнаўленне прашывак даступнае';

  @override
  String firmwareUpdateAvailableDescription(String version) {
    return 'Новае абнаўленне прашывак ($version) даступнае для вашага прыстасавання Omi. Ці хочаце вы абнавіць прямо зараз?';
  }

  @override
  String get later => 'Позней';

  @override
  String get appDeletedSuccessfully => 'Прыклад выдалены ўдала';

  @override
  String get appDeleteFailed => 'Не вдалося выдаліць дадатак. Спрабуйце яшчэ раз позней.';

  @override
  String get appVisibilityChangedSuccessfully => 'Відимасць дадатка змененая ўдала. Гэта можа заняць некалькі хвілін.';

  @override
  String get errorActivatingAppIntegration =>
      'Памылка пры актывізацыі дадатка. Калі гэта дадатак інтэграцыі, заканчыце наладку.';

  @override
  String get errorUpdatingAppStatus => 'Адбылася памылка пры абнаўленні стану дадатка.';

  @override
  String get calculatingETA => 'Разлічваецца…';

  @override
  String aboutMinutesRemaining(int minutes) {
    return 'Прыблізна $minutes хвілін да канца';
  }

  @override
  String get aboutAMinuteRemaining => 'Прыблізна хвіліна да канца';

  @override
  String get almostDone => 'Амаль скончана…';

  @override
  String get omiSays => 'Omi кажа';

  @override
  String get analyzingYourData => 'Аналіз вашых даных…';

  @override
  String migratingToProtection(String level) {
    return 'Пераносяцца да $level абаронячу…';
  }

  @override
  String get noDataToMigrateFinalizing => 'Няма даных для пераносу. Завяршаюцца…';

  @override
  String migratingItemsProgress(String itemType, int percentage) {
    return 'Пераносяцца $itemType… $percentage%';
  }

  @override
  String get allObjectsMigratedFinalizing => 'Ўсе аб\'екты перанесены. Завяршаюцца…';

  @override
  String get migrationErrorOccurred => 'Адбылася памылка пры міграцыі. Спрабуйце яшчэ раз.';

  @override
  String get migrationComplete => 'Міграцыя завершана!';

  @override
  String dataProtectedWithSettings(String level) {
    return 'Ваша даты цяпер абаронены новымі $level наладкамі.';
  }

  @override
  String get chatsLowercase => 'чаты';

  @override
  String get dataLowercase => 'даты';

  @override
  String get fallNotificationTitle => 'Ой';

  @override
  String get fallNotificationBody => 'Вы упалі?';

  @override
  String get importantConversationTitle => 'Важная разма';

  @override
  String get importantConversationBody =>
      'Вы толькі што мелі важную размову. Націсніце, каб абагуліць рэзюмэ з іншымі.';

  @override
  String get templateName => 'Назва шаблёна';

  @override
  String get templateNameHint => 'напрыклад, Экстрактар задач з сустрэч';

  @override
  String get nameMustBeAtLeast3Characters => 'Назва павінна быць не менш за 3 сімвалы';

  @override
  String get conversationPromptHint =>
      'напрыклад, Вылучыце задачы, прынятыя рашэнні і ключавыя высновы з прадстаўленай размовы.';

  @override
  String get pleaseEnterAppPrompt => 'Калі ласка, введзіце запіт да вашага дадатка';

  @override
  String get promptMustBeAtLeast10Characters => 'Запіт павінен быць не менш за 10 сімвалаў';

  @override
  String get anyoneCanDiscoverTemplate => 'Любы можа адкрыць ваш шаблён';

  @override
  String get onlyYouCanUseTemplate => 'Толькі вы можаце выкарыстаць гэты шаблён';

  @override
  String get generatingDescription => 'Генерацыя апісання…';

  @override
  String get creatingAppIcon => 'Стварэнне значка дадатка…';

  @override
  String get installingApp => 'Ўстанаўленне дадатка…';

  @override
  String get appCreatedAndInstalled => 'Дадатак створаны і ўстаноўлены!';

  @override
  String get appCreatedSuccessfully => 'Дадатак створаны ўдала!';

  @override
  String get failedToCreateApp => 'Не вдалося стварыць дадатак. Спрабуйце яшчэ раз.';

  @override
  String get addAppSelectCoreCapability => 'Калі ласка, выберыце адну яшчэ асноўную магчымасць для вашага дадатка';

  @override
  String get addAppSelectPaymentPlan => 'Калі ласка, выберыце план плацежа і ўведзіце цану за ваш дадатак';

  @override
  String get addAppSelectCapability => 'Калі ласка, выберыце хаця б адну магчымасць для вашага дадатка';

  @override
  String get addAppSelectLogo => 'Калі ласка, выберыце лога для вашага дадатка';

  @override
  String get addAppEnterChatPrompt => 'Калі ласка, введзіце запіт чата для вашага дадатка';

  @override
  String get addAppEnterConversationPrompt => 'Калі ласка, введзіце запіт разма для вашага дадатка';

  @override
  String get addAppSelectTriggerEvent => 'Калі ласка, выберыце падзею трыгера для вашага дадатка';

  @override
  String get addAppEnterWebhookUrl => 'Калі ласка, введзіце URL-адрас вэбхука для вашага дадатка';

  @override
  String get addAppSelectCategory => 'Калі ласка, выберыце катэгорыю для вашага дадатка';

  @override
  String get addAppFillRequiredFields => 'Калі ласка, запоўніце ўсе абавязковыя палі правільна';

  @override
  String get addAppUpdatedSuccess => 'Дадатак абнаўлены ўдала 🚀';

  @override
  String get addAppUpdateFailed => 'Не вдалося абнавіць дадатак. Спрабуйце яшчэ раз позней';

  @override
  String get addAppSubmittedSuccess => 'Дадатак прыняты ўдала 🚀';

  @override
  String addAppErrorOpeningFilePicker(String message) {
    return 'Памылка пры адкрыцці вызначальніка файлаў: $message';
  }

  @override
  String addAppErrorSelectingImage(String error) {
    return 'Памылка пры выбары выявы: $error';
  }

  @override
  String get addAppPhotosPermissionDenied =>
      'Дозвол на фотаграфіі адмоўлены. Калі ласка, разрэшыце доступ да фотаграфій, каб выбраць выяву';

  @override
  String get addAppErrorSelectingImageRetry => 'Памылка пры выбары выявы. Спрабуйце яшчэ раз.';

  @override
  String addAppErrorSelectingThumbnail(String error) {
    return 'Памылка пры выбары мініяцюры: $error';
  }

  @override
  String get addAppErrorSelectingThumbnailRetry => 'Памылка пры выбары мініяцюры. Спрабуйце яшчэ раз.';

  @override
  String get addAppCapabilityConflictWithPersona => 'Іншыя магчымасці не могуць быць выбраны з асобай';

  @override
  String get addAppPersonaConflictWithCapabilities => 'Персана не можа быць выбрана з іншымі магчымасцямі';

  @override
  String get paymentFailedToFetchCountries => 'Не вдалося атрымаць падтрымліваемыя краіны. Спрабуйце яшчэ раз позней.';

  @override
  String get paymentFailedToSetDefault => 'Не вдалося задаць спосаб плацежа па змаўчанню. Спрабуйце яшчэ раз позней.';

  @override
  String get paymentFailedToSavePaypal => 'Не вдалося захаваць дэталі PayPal. Спрабуйце яшчэ раз позней.';

  @override
  String get paypalEmailHint => 'nik@example.com';

  @override
  String get paypalMeLinkHint => 'paypal.me/nik';

  @override
  String get paymentMethodStripe => 'Stripe';

  @override
  String get paymentMethodPayPal => 'PayPal';

  @override
  String get paymentStatusActive => 'Актыўны';

  @override
  String get paymentStatusConnected => 'Падключана';

  @override
  String get paymentStatusNotConnected => 'Не падключана';

  @override
  String get paymentAppCost => 'Кошт дадатка';

  @override
  String get paymentEnterValidAmount => 'Калі ласка, введзіце правільную суму';

  @override
  String get paymentEnterAmountGreaterThanZero => 'Калі ласка, введзіце суму больш за 0';

  @override
  String get paymentPlan => 'План плацежа';

  @override
  String get paymentNoneSelected => 'Ніхто не выбраны';

  @override
  String get aiGenPleaseEnterDescription => 'Калі ласка, введзіце апісанне для вашага дадатка';

  @override
  String get aiGenCreatingAppIcon => 'Стварэнне значка дадатка…';

  @override
  String aiGenErrorOccurredWithDetails(String message) {
    return 'Адбылася памылка: $message';
  }

  @override
  String get aiGenAppCreatedSuccessfully => 'Дадатак створаны ўдала!';

  @override
  String get aiGenFailedToCreateApp => 'Не вдалося стварыць дадатак';

  @override
  String get aiGenErrorWhileCreatingApp => 'Адбылася памылка пры стварэнні дадатка';

  @override
  String get aiGenFailedToGenerateApp => 'Не вдалося стварыць дадатак. Спрабуйце яшчэ раз.';

  @override
  String get aiGenFailedToRegenerateIcon => 'Не вдалося перастварыць значок';

  @override
  String get aiGenPleaseGenerateAppFirst => 'Калі ласка, спачатку стварыце дадатак';

  @override
  String get nextButton => 'Далей';

  @override
  String get connectOmiDevice => 'Падключыць прыстасаванне Omi';

  @override
  String planSwitchingDescriptionWithTitle(String title) {
    return 'Вы мяняеце ваш план Unlimited на $title.';
  }

  @override
  String get planUpgradeScheduledMessage =>
      'Паўпшасцэнне заплянавана! Ваш штомесячны план працягваецца да канца вашага біліцейнага перыёда, затым аўтаматычна мяняецца на річны.';

  @override
  String get couldNotSchedulePlanChange => 'Не вдалося заплянаваць смену плана. Спрабуйце яшчэ раз.';

  @override
  String get subscriptionReactivatedDefault =>
      'Ваша подпіска была перазапушчана! Без плацежа зараз - вы будзеце выставлены рахунак у канцы вашага цяперашняга перыёда.';

  @override
  String get subscriptionSuccessfulCharged => 'Подпіска ўспяшнай! Вам вылічаны плата за новы біліцейны перыёд.';

  @override
  String get couldNotProcessSubscription => 'Не вдалося апрацаваць подпіску. Спрабуйце яшчэ раз.';

  @override
  String get couldNotLaunchUpgradePage => 'Не вдалося запусціць старонку паўпшасцэння. Спрабуйце яшчэ раз.';

  @override
  String get transcriptionJsonPlaceholder => 'Вставіце вашу кагфіўрацыю JSON тут…';

  @override
  String get transcriptionSourceOmi => 'Omi';

  @override
  String get pricePlaceholder => '0.00';

  @override
  String importErrorOpeningFilePicker(String message) {
    return 'Памылка пры адкрыцці вызначальніка файлаў: $message';
  }

  @override
  String importErrorGeneric(String error) {
    return 'Памылка: $error';
  }

  @override
  String get mergeConversationsSuccessTitle => 'Разьмовы злучаны ўдала';

  @override
  String mergeConversationsSuccessBody(int count) {
    return '$count разьмовы злучаны ўдала';
  }

  @override
  String get actionItemReminderTitle => 'Нагадаванне Omi';

  @override
  String deviceDisconnectedTitle(String deviceName) {
    return '$deviceName адключаны';
  }

  @override
  String deviceDisconnectedBody(String deviceName) {
    return 'Калі ласка, перазлучыцеся, каб пацягнуць ваш $deviceName.';
  }

  @override
  String get onboardingSignIn => 'Уваход';

  @override
  String get onboardingYourName => 'Ваша назва';

  @override
  String get onboardingLanguage => 'Мова';

  @override
  String get onboardingPermissions => 'Дозволы';

  @override
  String get onboardingComplete => 'Завяршыць';

  @override
  String get onboardingWelcomeToOmi => 'Вітаем у Omi';

  @override
  String get onboardingTellUsAboutYourself => 'Расказыце нам пра сябе';

  @override
  String get onboardingYoureAllSet => 'Вы ўсё гатовы';

  @override
  String get searchTranscriptOrSummary => 'Пошук транскрыпцыі або рэзюмэ';

  @override
  String get appNotAvailable => 'Ой! Здаецца, дадатак, якi вы шукаеце, недаступны.';

  @override
  String get failedToConnectTodoist => 'Не вдалося падключыцца да Todoist';

  @override
  String get failedToConnectAsana => 'Не вдалося падключыцца да Asana';

  @override
  String get failedToConnectGoogleTasks => 'Не вдалося падключыцца да Google Tasks';

  @override
  String get failedToConnectClickUp => 'Не вдалося падключыцца да ClickUp';

  @override
  String failedToConnectServiceWithError(String serviceName, String error) {
    return 'Не вдалося падключыцца да $serviceName: $error';
  }

  @override
  String get successfullyConnectedTodoist => 'Успяшна падключаны да Todoist!';

  @override
  String get failedToConnectTodoistRetry => 'Не вдалося падключыцца да Todoist. Спрабуйце яшчэ раз.';

  @override
  String get successfullyConnectedAsana => 'Успяшна падключаны да Asana!';

  @override
  String get failedToConnectAsanaRetry => 'Не вдалося падключыцца да Asana. Спрабуйце яшчэ раз.';

  @override
  String get successfullyConnectedGoogleTasks => 'Успяшна падключаны да Google Tasks!';

  @override
  String get failedToConnectGoogleTasksRetry => 'Не вдалося падключыцца да Google Tasks. Спрабуйце яшчэ раз.';

  @override
  String get successfullyConnectedClickUp => 'Успяшна падключаны да ClickUp!';

  @override
  String get failedToConnectClickUpRetry => 'Не вдалося падключыцца да ClickUp. Спрабуйце яшчэ раз.';

  @override
  String get successfullyConnectedNotion => 'Успяшна падключаны да Notion!';

  @override
  String get failedToRefreshNotionStatus => 'Не вдалося абнавіць статус пакучэння Notion.';

  @override
  String get successfullyConnectedGoogle => 'Успяшна падключаны да Google!';

  @override
  String get failedToRefreshGoogleStatus => 'Не вдалося абнавіць статус пакучэння Google.';

  @override
  String get successfullyConnectedWhoop => 'Успяшна падключаны да Whoop!';

  @override
  String get failedToRefreshWhoopStatus => 'Не вдалося абнавіць статус пакучэння Whoop.';

  @override
  String get successfullyConnectedGitHub => 'Успяшна падключаны да GitHub!';

  @override
  String get failedToRefreshGitHubStatus => 'Не вдалося абнавіць статус пакучэння GitHub.';

  @override
  String get authFailedToSignInWithGoogle => 'Не вдалося ўвайсці праз Google, спрабуйце яшчэ раз.';

  @override
  String get authenticationFailed => 'Аўтэнтыфікацыя не атрымалася. Спрабуйце яшчэ раз.';

  @override
  String get authFailedToSignInWithApple => 'Не вдалося ўвайсці праз Apple, спрабуйце яшчэ раз.';

  @override
  String get authAppleSignInFailedUseGoogle =>
      'Не атрымалася ўвайсці праз Apple. Паспрабуйце яшчэ раз або працягніце з Google.';

  @override
  String get authFailedToRetrieveToken => 'Не вдалося атрымаць токен firebase, спрабуйце яшчэ раз.';

  @override
  String get authUnexpectedErrorFirebase => 'Неўдаўдаўёнауўхіба пры ўваходзе, памылка Firebase, спрабуйце яшчэ раз.';

  @override
  String get authUnexpectedError => 'Неўдаўдаўёнауўхіба пры ўваходзе, спрабуйце яшчэ раз';

  @override
  String get accountSignInMethods => 'Спосабы ўваходу';

  @override
  String get accountAddSignInMethod => 'Дадаць спосаб уваходу';

  @override
  String get accountAddSignInMethodDetails =>
      'Дадайце спосаб уваходу ў гэты ўліковы запіс Omi. Ваш тарыфны план, запісы і інтэграцыі застануцца ў гэтым уліковым запісе.';

  @override
  String get accountSignInConflictTitle => 'Гэты спосаб уваходу звязаны з іншым уліковым запісам';

  @override
  String get accountSignInConflictDetails =>
      'Вы па-ранейшаму ўвайшлі ў гэты ўліковы запіс. Кожны ўліковы запіс Omi захоўвае свой тарыфны план, запісы і інтэграцыі.';

  @override
  String get accountSignInMethodAdded => 'Спосаб уваходу дададзены';

  @override
  String get authFailedToLinkGoogle => 'Не вдалося звязаць з Google, спрабуйце яшчэ раз.';

  @override
  String get authFailedToLinkApple => 'Не вдалося звязаць з Apple, спрабуйце яшчэ раз.';

  @override
  String get onboardingBluetoothRequired => 'Дозвол Bluetooth патрэбны для падключэння да вашага прыстасавання.';

  @override
  String get onboardingBluetoothDeniedSystemPrefs =>
      'Дозвол Bluetooth адмоўлены. Калі ласка, разрэшыце дозвол у Параметрах системы.';

  @override
  String onboardingBluetoothStatusCheckPrefs(String status) {
    return 'Статус дозволу Bluetooth: $status. Калі ласка, праверыце Параметры системы.';
  }

  @override
  String onboardingFailedCheckBluetooth(String error) {
    return 'Не вдалося праверыць дозвол Bluetooth: $error';
  }

  @override
  String get onboardingNotificationDeniedSystemPrefs =>
      'Дозвол на ведаміяць адмоўлены. Калі ласка, разрэшыце дозвол у Параметрах системы.';

  @override
  String get onboardingNotificationDeniedNotifications =>
      'Дозвол на ведаміяць адмоўлены. Калі ласка, разрэшыце дозвол у Параметрах системы > Ведаміяці.';

  @override
  String onboardingNotificationStatusCheckPrefs(String status) {
    return 'Статус дозволу ведаміяці: $status. Калі ласка, праверыце Параметры системы.';
  }

  @override
  String onboardingFailedCheckNotification(String error) {
    return 'Не вдалося праверыць дозвол ведаміяці: $error';
  }

  @override
  String get onboardingLocationGrantInSettings =>
      'Калі ласка, разрэшыце дозвол на месцазнаходжанне ў Параметрах > Прыватнасць і бяспека > Сервісы месцазнаходжання';

  @override
  String get onboardingMicrophoneRequired => 'Дозвол мікрофона патрэбны для запісу.';

  @override
  String get onboardingMicrophoneDenied =>
      'Дозвол мікрофона адмоўлены. Калі ласка, разрэшыце дозвол у Параметрах системы > Прыватнасць і бяспека > Мікрофон.';

  @override
  String onboardingMicrophoneStatusCheckPrefs(String status) {
    return 'Статус дозволу мікрофона: $status. Калі ласка, праверыце Параметры системы.';
  }

  @override
  String onboardingFailedCheckMicrophone(String error) {
    return 'Не вдалося праверыць дозвол мікрофона: $error';
  }

  @override
  String get onboardingScreenCaptureRequired => 'Дозвол на захоп экрана патрэбны для запісу сістэмнага аўдыё.';

  @override
  String get onboardingScreenCaptureDenied =>
      'Дозвол на захоп экрана адмоўлены. Калі ласка, разрэшыце дозвол у Параметрах системы > Прыватнасць і бяспека > Запіс экрана.';

  @override
  String onboardingScreenCaptureStatusCheckPrefs(String status) {
    return 'Статус дозволу захопу экрана: $status. Калі ласка, праверыце Параметры системы.';
  }

  @override
  String onboardingFailedCheckScreenCapture(String error) {
    return 'Не вдалося праверыць дозвол захопу экрана: $error';
  }

  @override
  String get onboardingAccessibilityRequired => 'Дозвол на даступнасць патрэбны для вызначэння сустрэч браўзара.';

  @override
  String onboardingAccessibilityStatusCheckPrefs(String status) {
    return 'Статус дозволу даступнасці: $status. Калі ласка, праверыце Параметры системы.';
  }

  @override
  String onboardingFailedCheckAccessibility(String error) {
    return 'Не вдалося праверыць дозвол даступнасці: $error';
  }

  @override
  String get msgCameraNotAvailable => 'Захоп камеры недаступны на гэтай платформе';

  @override
  String get msgCameraPermissionDenied => 'Дозвол камеры адмоўлены. Калі ласка, разрэшыце доступ да камеры';

  @override
  String msgCameraAccessError(String error) {
    return 'Памылка пры доступе да камеры: $error';
  }

  @override
  String get msgPhotoError => 'Памылка пры фатаграфіцы. Спрабуйце яшчэ раз.';

  @override
  String get msgMaxImagesLimit => 'Вы можаце выбраць не больш за 4 выявы';

  @override
  String msgFilePickerError(String error) {
    return 'Памылка пры адкрыцці вызначальніка файлаў: $error';
  }

  @override
  String msgSelectImagesError(String error) {
    return 'Памылка пры выбары выяў: $error';
  }

  @override
  String get msgPhotosPermissionDenied =>
      'Дозвол на фотаграфіі адмоўлены. Калі ласка, разрэшыце доступ да фотаграфій, каб выбраць выявы';

  @override
  String get msgSelectImagesGenericError => 'Памылка пры выбары выяў. Спрабуйце яшчэ раз.';

  @override
  String get msgMaxFilesLimit => 'Вы можаце выбраць не больш за 4 файлы';

  @override
  String msgSelectFilesError(String error) {
    return 'Памылка пры выбары файлаў: $error';
  }

  @override
  String get msgSelectFilesGenericError => 'Памылка пры выбары файлаў. Спрабуйце яшчэ раз.';

  @override
  String get msgUploadFileFailed => 'Не вдалося загрузіць файл, спрабуйце яшчэ раз позней';

  @override
  String get msgReadingMemories => 'Чытанне вашых успамінаў…';

  @override
  String get msgLearningMemories => 'Навучанне ад вашых успамінаў…';

  @override
  String get msgUploadAttachedFileFailed => 'Не вдалося загрузіць прыкладзены файл.';

  @override
  String captureRecordingError(String error) {
    return 'Адбылася памылка пры запісе: $error';
  }

  @override
  String captureRecordingStoppedDisplayIssue(String reason) {
    return 'Запіс прыпынены: $reason. Вам можа потрабавацца перападключыць знешнія дысплеі або перастварыць запіс.';
  }

  @override
  String get captureMicrophonePermissionRequired => 'Дозвол мікрофона патрэбны';

  @override
  String get captureMicrophonePermissionInSystemPreferences => 'Разрэшыце дозвол мікрофона ў Параметрах системы';

  @override
  String get captureScreenRecordingPermissionRequired => 'Дозвол на запіс экрана патрэбны';

  @override
  String get captureDisplayDetectionFailed => 'Вызначэнне дысплея не атрымалася. Запіс прыпынены.';

  @override
  String get devModeInvalidAudioBytesWebhookUrl => 'Недапушчальны URL-адрас вэбхука байтаў аўдыё';

  @override
  String get devModeInvalidRealtimeTranscriptWebhookUrl =>
      'Недапушчальны URL-адрас вэбхука транскрыпцыі рэального часу';

  @override
  String get devModeInvalidConversationCreatedWebhookUrl => 'Недапушчальны URL-адрас вэбхука стварэння разьмовы';

  @override
  String get devModeInvalidDaySummaryWebhookUrl => 'Недапушчальны URL-адрас вэбхука рэзюмэ дня';

  @override
  String get devModeSettingsSaved => 'Параметры захаваны!';

  @override
  String get voiceFailedToTranscribe => 'Не вдалося пераскладаць аўдыё';

  @override
  String get pdfTranscriptExport => 'Экспорт транскрыпцыі';

  @override
  String get pdfConversationExport => 'Экспорт разьмовы';

  @override
  String pdfTitleLabel(String title) {
    return 'Заголовак: $title';
  }

  @override
  String get conversationNewIndicator => 'Новая';

  @override
  String conversationPhotosCount(int count) {
    return '$count выяў';
  }

  @override
  String get mergingStatus => 'Злучанне…';

  @override
  String timeSecsSingular(int count) {
    return '$count сек';
  }

  @override
  String timeSecsPlural(int count) {
    return '$count сек';
  }

  @override
  String timeMinSingular(int count) {
    return '$count хвіл';
  }

  @override
  String timeMinsPlural(int count) {
    return '$count хвіл';
  }

  @override
  String timeMinsAndSecs(int mins, int secs) {
    return '$mins хвіл $secs сек';
  }

  @override
  String timeHourSingular(int count) {
    return '$count гадзіна';
  }

  @override
  String timeHoursPlural(int count) {
    return '$count гадзін';
  }

  @override
  String timeHoursAndMins(int hours, int mins) {
    return '$hours гадзін $mins хвіл';
  }

  @override
  String timeDaySingular(int count) {
    return '$count дзень';
  }

  @override
  String timeDaysPlural(int count) {
    return '$count дзён';
  }

  @override
  String timeDaysAndHours(int days, int hours) {
    return '$days дзён $hours гадзін';
  }

  @override
  String timeCompactSecs(int count) {
    return '$countс';
  }

  @override
  String timeCompactMins(int count) {
    return '$countх';
  }

  @override
  String timeCompactMinsAndSecs(int mins, int secs) {
    return '$minsх $secsс';
  }

  @override
  String timeCompactHours(int count) {
    return '$countг';
  }

  @override
  String timeCompactHoursAndMins(int hours, int mins) {
    return '$hoursг $minsх';
  }

  @override
  String get moveToFolder => 'Перамясціць у папку';

  @override
  String get noFoldersAvailable => 'Папкі не даступны';

  @override
  String get newFolder => 'Новая папка';

  @override
  String get color => 'Колер';

  @override
  String get waitingForDevice => 'Чаканне прыстасавання…';

  @override
  String get saySomething => 'Расказыце што-небудзь…';

  @override
  String get initialisingSystemAudio => 'Ініцыялізацыя сістэмнага аўдыё';

  @override
  String get stopRecording => 'Спыніць запіс';

  @override
  String get continueRecording => 'Адновіць запіс';

  @override
  String get initialisingRecorder => 'Ініцыялізацыя рэкордэра';

  @override
  String get pauseRecording => 'Паўзаваць запіс';

  @override
  String get resumeRecording => 'Адновіць запіс';

  @override
  String get noDailyRecapsYet => 'Штодзённых рэзюмэ яшчэ нема';

  @override
  String get dailyRecapsDescription => 'Ваша штодзённыя рэзюмэ з\'явяцца тут пасля стварэння';

  @override
  String largeTimeGapDetected(String gap) {
    return 'Вялікі часовы разрыў выяўлены ($gap)';
  }

  @override
  String largeTimeGapsDetected(String gaps) {
    return 'Вялікі часовы разрывы выяўлены ($gaps)';
  }

  @override
  String get appleHealthNotAvailable => 'Apple Health недаступна на гэтым прыстасаванні';

  @override
  String get downloadAudio => 'Загрузіць аўдыё';

  @override
  String get audioDownloadSuccess => 'Аўдыё загружана ўдала';

  @override
  String get audioDownloadFailed => 'Не вдалося загрузіць аўдыё';

  @override
  String get downloadingAudio => 'Загрузка аўдыё…';

  @override
  String get shareAudio => 'Абагуліць аўдыё';

  @override
  String get preparingAudio => 'Падрыхтоўка аўдыё';

  @override
  String get gettingAudioFiles => 'Атрыманне файлаў аўдыё…';

  @override
  String get downloadingAudioProgress => 'Загрузка аўдыё';

  @override
  String get processingAudio => 'Апрацоўка аўдыё';

  @override
  String get combiningAudioFiles => 'Комбініраванне файлаў аўдыё…';

  @override
  String get audioReady => 'Аўдыё гатова';

  @override
  String get openingShareSheet => 'Адкрыццё аркуша абагулення…';

  @override
  String get audioShareFailed => 'Абагуленне не атрымалася';

  @override
  String get dailyRecaps => 'Штодзённыя рэзюмэ';

  @override
  String get removeFilter => 'Прыбраць фільтр';

  @override
  String get categoryConversationAnalysis => 'Аналіз разьмовы';

  @override
  String get categoryHealth => 'Здаровье';

  @override
  String get categoryEducation => 'Адукацыя';

  @override
  String get categoryCommunication => 'Камунікацыя';

  @override
  String get categoryEmotionalSupport => 'Эмацыянальная падтрымка';

  @override
  String get categoryProductivity => 'Прадуктыўнасць';

  @override
  String get categoryEntertainment => 'Забава';

  @override
  String get categoryFinancial => 'Фінансавы';

  @override
  String get categoryTravel => 'Падарожжы';

  @override
  String get categorySafety => 'Бяспека';

  @override
  String get categoryShopping => 'Пакупкі';

  @override
  String get categorySocial => 'Сацыяльны';

  @override
  String get categoryNews => 'Навіны';

  @override
  String get categoryUtilities => 'Утыліты';

  @override
  String get categoryOther => 'Іншае';

  @override
  String get capabilityChat => 'Чат';

  @override
  String get capabilityConversations => 'Разьмовы';

  @override
  String get capabilityExternalIntegration => 'Знешняя інтэграцыя';

  @override
  String get capabilityNotification => 'Ведаміяць';

  @override
  String get triggerAudioBytes => 'Байты аўдыё';

  @override
  String get triggerConversationCreation => 'Стварэнне разьмовы';

  @override
  String get triggerTranscriptProcessed => 'Транскрыпцыя апрацавана';

  @override
  String get actionCreateConversations => 'Стварыць разьмовы';

  @override
  String get actionCreateMemories => 'Стварыць успамніны';

  @override
  String get actionReadConversations => 'Чытаць разьмовы';

  @override
  String get actionReadMemories => 'Чытаць успамніны';

  @override
  String get actionReadTasks => 'Чытаць завданні';

  @override
  String get scopeUserName => 'Імя карыстальніка';

  @override
  String get scopeUserFacts => 'Факты карыстальніка';

  @override
  String get scopeUserConversations => 'Разьмовы карыстальніка';

  @override
  String get scopeUserChat => 'Чат карыстальніка';

  @override
  String get capabilitySummary => 'Рэзюмэ';

  @override
  String get capabilityFeatured => 'Асноўны';

  @override
  String get capabilityTasks => 'Завданні';

  @override
  String get capabilityIntegrations => 'Інтэграцыі';

  @override
  String get categoryProductivityLifestyle => 'Прадуктыўнасць і стыль жыцця';

  @override
  String get categorySocialEntertainment => 'Сацыяльны і забава';

  @override
  String get categoryProductivityTools => 'Прадуктыўнасць і інструменты';

  @override
  String get categoryPersonalWellness => 'Асобiсты жыццё і ўзаёмаальнасць';

  @override
  String get rating => 'Рэйтынг';

  @override
  String get categories => 'Катэгорыi';

  @override
  String get sortBy => 'Сартаванне';

  @override
  String get highestRating => 'Найвышэйшы рэйтынг';

  @override
  String get lowestRating => 'Найніжэйшы рэйтынг';

  @override
  String get resetFilters => 'Очысціць фільтры';

  @override
  String get applyFilters => 'Прыменіць фільтры';

  @override
  String get mostInstalls => 'Найбольш устаноўак';

  @override
  String get couldNotOpenUrl => 'Не ўдалося адкрыць URL. Спрабуйце яшчэ раз.';

  @override
  String get newTask => 'Новая задача';

  @override
  String get viewAll => 'Паглядзець ўсё';

  @override
  String get expand => 'Разгарнуць';

  @override
  String get addTask => 'Дадаць задачу';

  @override
  String get addMcpServer => 'Дадаць MCP-сервер';

  @override
  String get connectExternalAiTools => 'Падключыць внешнія інструменты AI';

  @override
  String get mcpServerUrl => 'URL MCP-сервера';

  @override
  String mcpServerConnected(int count) {
    return 'Усё $count інструментаў успяшна падключаны';
  }

  @override
  String get mcpSignInNeeded => 'Гэтаму падключэнню патрэбны новы ўваход.';

  @override
  String get mcpConnectionFailed => 'Не ўдалося падключыцца да MCP-сервера';

  @override
  String get authorizingMcpServer => 'Аўтарызацыя…';

  @override
  String get whereDidYouHearAboutOmi => 'Як вы пра нас даведаліся?';

  @override
  String get tiktok => 'TikTok';

  @override
  String get youtube => 'YouTube';

  @override
  String get instagram => 'Instagram';

  @override
  String get xTwitter => 'X (Twitter)';

  @override
  String get reddit => 'Reddit';

  @override
  String get friendWordOfMouth => 'Ад друга';

  @override
  String get otherSource => 'Іншае';

  @override
  String get pleaseSpecify => 'Калі ласка, уточніце';

  @override
  String get event => 'Мерапрыемства';

  @override
  String get coworker => '칈лег';

  @override
  String get linkedIn => 'LinkedIn';

  @override
  String get appStore => 'App Store';

  @override
  String get googleSearch => 'Google Search';

  @override
  String get audioPlaybackUnavailable => 'Аўдыё-файл недаступны для прайграння';

  @override
  String get audioPlaybackFailed => 'Не ўдалося ўключыць аўдыё. Файл можа быць пашкоджаны ці адсутнічаць.';

  @override
  String get connectionGuide => 'Кіраўнік па падключэнню';

  @override
  String get iveDoneThis => 'Я гэта зрабіў';

  @override
  String get pairNewDevice => 'Спарыць новае прыстасаванне';

  @override
  String get dontSeeYourDevice => 'Не бачыце свайго прыстасавання?';

  @override
  String get reportAnIssue => 'Паведаміць аб праблеме';

  @override
  String get pairingTitleOmi => 'Уключыце Omi';

  @override
  String get pairingDescOmi =>
      'Націсніце кнопку, пакуль Omi не завібруе. Чырвонае святло азначае, што прылада ўключана і гатовая да спалучэння.';

  @override
  String get pairingTitleOmiDevkit => 'Пакладзіце Omi DevKit у рэжым спарыпання';

  @override
  String get pairingDescOmiDevkit =>
      'Натысніце кнопку адзін раз для ўключэння. Калі рэжым спарыпання актыўны, LED мігацьме фіялетавым.';

  @override
  String get pairingTitleOmiGlass => 'Уключыце Omi Glass';

  @override
  String get pairingDescOmiGlass => 'Уключыце, натыснуўшы бакавую кнопку на 3 секунды.';

  @override
  String get pairingTitlePlaudNote => 'Пакладзіце Plaud Note у рэжым спарыпання';

  @override
  String get pairingDescPlaudNote =>
      'Прыціскайце і трымайце бакавую кнопку на 2 секунды. Чырвоны LED мігацьме, калі гатовы.';

  @override
  String get pairingTitleBee => 'Пакладзіце Bee у рэжым спарыпання';

  @override
  String get pairingDescBee => 'Натысніце кнопку 5 разоў без пазы. Індыкатар пачне мігаць сінім і зялёным.';

  @override
  String get pairingTitleLimitless => 'Пакладзіце Limitless у рэжым спарыпання';

  @override
  String get pairingDescLimitless =>
      'Калі любы індыкатар бачны, натысніце адзін раз, потым прыціскайце кнопку да ружоватага сцвятлення і адпусціце.';

  @override
  String get pairingTitleFriendPendant => 'Пакладзіце Friend Pendant у рэжым спарыпання';

  @override
  String get pairingDescFriendPendant =>
      'Натысніце кнопку на медальёне для ўключэння. Ён аўтаматычна ўвойде у рэжым спарыпання.';

  @override
  String get pairingTitleFieldy => 'Пакладзіце Fieldy у рэжым спарыпання';

  @override
  String get pairingDescFieldy => 'Прыціскайце і трымайце прыстасаванне да з\'яўлення сцвятла.';

  @override
  String get pairingTitleAppleWatch => 'Падключыце Apple Watch';

  @override
  String get pairingDescAppleWatch =>
      'Устанавіце і адкрыйце прыкладанне Omi на сваім Apple Watch, потым натысніце Connect у прыкладанні.';

  @override
  String get pairingTitleNeoOne => 'Пакладзіце Neo One у рэжым спарыпання';

  @override
  String get pairingDescNeoOne =>
      'Прыціскайце і трымайце кнопку ўключэння, пакуль LED не пачне мігаць. Прыстасаванне будзе адкрыта.';

  @override
  String get downloadingFromDevice => 'Загрузка з прыстасавання';

  @override
  String get reconnectingToInternet => 'Перасяданне да Інтэрнету…';

  @override
  String uploadingToCloud(int current, int total) {
    return 'Загрузка $current з $total';
  }

  @override
  String get processingOnServer => 'Апрацоўка на сервері…';

  @override
  String processingOnServerProgress(int current, int total) {
    return 'Апрацоўка… $current/$total сегментаў';
  }

  @override
  String get processedStatus => 'Апрацавана';

  @override
  String get corruptedStatus => 'Пашкоджана';

  @override
  String nPending(int count) {
    return '$count чакаючых';
  }

  @override
  String nProcessed(int count) {
    return '$count апрацаваных';
  }

  @override
  String get synced => 'Сінхранізавана';

  @override
  String get noPendingRecordings => 'Няма чакаючых запісаў';

  @override
  String get noProcessedRecordings => 'Пакуль няма апрацаваных запісаў';

  @override
  String get pending => 'Чакаючыя';

  @override
  String whatsNewInVersion(String version) {
    return 'Што новага ў версіі $version';
  }

  @override
  String get addToYourTaskList => 'Дадаць у спіс задач?';

  @override
  String get failedToCreateShareLink => 'Не ўдалося стварыць спасылку на абагуленне';

  @override
  String get deleteGoal => 'Выдаліць мету';

  @override
  String get deviceUpToDate => 'Ваша прыстасаванне заўсёды актуальна';

  @override
  String get wifiConfiguration => 'Канфігурацыя WiFi';

  @override
  String get wifiConfigurationSubtitle =>
      'Уведзіце свае ўліку дадаткі WiFi, каб дазволіць прыстасаванню загруліцца прошыўку.';

  @override
  String get networkNameSsid => 'Назва сеткі (SSID)';

  @override
  String get enterWifiNetworkName => 'Уведзіце назву сеткі WiFi';

  @override
  String get enterWifiPassword => 'Уведзіце пароль WiFi';

  @override
  String get appIconLabel => 'Значок прыкладання';

  @override
  String get onboardingWhatIKnowAboutYouTitle => 'Вось што я пра вас ведаю';

  @override
  String get onboardingWhatIKnowAboutYouDescription => 'Гэта карта абнаўляецца, калі Omi вучыцца з вашых размоў.';

  @override
  String get apiEnvironment => 'Окружэнне API';

  @override
  String get production => 'Прадукцыйна';

  @override
  String get staging => 'Этап';

  @override
  String get switchRequiresRestart => 'Пераключэнне патрабуе перазагрузкі прыкладання';

  @override
  String get switchApiConfirmTitle => 'Пераключыць окружэнне API';

  @override
  String switchApiConfirmBody(String environment) {
    return 'Пераключыцца на $environment? Вам трэба буде закрыць і заноў адкрыць прыкладанне.';
  }

  @override
  String get switchAndRestart => 'Пераключыцца';

  @override
  String get stagingDisclaimer =>
      'Этап можа мець ошыбкі, непаслядоўную прадукцыйнасць і стрататы дадзеных. Ужывайце толькі для тэставання.';

  @override
  String get apiEnvSavedRestartRequired => 'Захавана. Закрыйце і перападкрыйце прыкладанне.';

  @override
  String get shared => 'Абагул.';

  @override
  String get onlyYouCanSeeConversation => 'Толькі вы можаце бачыць гэты размову';

  @override
  String get anyoneWithLinkCanView => 'Любы са спасылкай можа праглядаць';

  @override
  String get tasksCleanTodayTitle => 'Очысціць сённяшнія задачы?';

  @override
  String get tasksCleanTodayMessage => 'Гэта толькі прыберыце тэрміны';

  @override
  String get tasksOverdue => 'Прострочаныя';

  @override
  String get phoneCallsWithOmi => 'Тэлефонныя вызовы з Omi';

  @override
  String get phoneCallsSubtitle => 'Делайце вызовы з трансляцыяй у рэжыме рэальнага часу';

  @override
  String get phoneSetupStep1Title => 'Параўнайце свой тэлефонны нумар';

  @override
  String get phoneSetupStep1Subtitle => 'Мы вам пазвоним, каб растацьь яго';

  @override
  String get phoneSetupStep2Title => 'Уведзіце код аўтэнтыфікацыі';

  @override
  String get phoneSetupStep2Subtitle => 'Кароткі код, які вы напішаце на вызове';

  @override
  String get phoneSetupStep3Title => 'Пачніце звязвацьсяе са сваімі кантактамі';

  @override
  String get phoneSetupStep3Subtitle => 'З убудаванай трансляцыяй у рэжыме рэальнага часу';

  @override
  String get phoneGetStarted => 'Пачаць';

  @override
  String get callRecordingConsentDisclaimer => 'Запіс вызова можа патрабаваць зваду ў вашай юрысдыкцыі';

  @override
  String get enterYourNumber => 'Уведзіце свой нумар';

  @override
  String get phoneNumberCallerIdHint => 'Пасля праверкі гэта стане вашым ідэнтыфікатарам абонента';

  @override
  String get phoneNumberHint => 'Тэлефонны нумар';

  @override
  String get failedToStartVerification => 'Не ўдалося пачаць аўтэнтыфікацыю';

  @override
  String get phoneContinue => '働き';

  @override
  String get verifyYourNumber => 'Параўнайце свой нумар';

  @override
  String get answerTheCallFrom => 'Адкажыце на вызоў ад';

  @override
  String get onTheCallEnterThisCode => 'На вызове уведзіце гэты код';

  @override
  String get followTheVoiceInstructions => 'Следуйце голасавым інструкцыям';

  @override
  String get statusCalling => 'Звязванне…';

  @override
  String get statusCallInProgress => 'Вызоў у прагрэсе';

  @override
  String get statusVerifiedLabel => 'Параўнана';

  @override
  String get statusCallMissed => 'Вызоў ддатак';

  @override
  String get statusTimedOut => 'Утэчка часу';

  @override
  String get phoneTryAgain => 'Спрабуйце яшчэ раз';

  @override
  String get phonePageTitle => 'Тэлефон';

  @override
  String get phoneContactsTab => 'Кантакты';

  @override
  String get phoneKeypadTab => 'Клавіятура';

  @override
  String get grantContactsAccess => 'Дазволіць доступ да вашых кантактаў';

  @override
  String get phoneAllow => 'Дазволіць';

  @override
  String get phoneSearchHint => 'Пошук';

  @override
  String get phoneNoContactsFound => 'Кантакты не знойдзены';

  @override
  String get phoneEnterNumber => 'Уведзіце нумар';

  @override
  String get failedToStartCall => 'Не ўдалося пачаць вызоў';

  @override
  String get callStateConnecting => 'Па\'яданне…';

  @override
  String get callStateRinging => 'Звянелла…';

  @override
  String get callStateEnded => 'Вызоў завершаны';

  @override
  String get callStateFailed => 'Вызоў сабрал';

  @override
  String get transcriptPlaceholder => 'Трансляцыя з\'явіцца тут…';

  @override
  String get phoneUnmute => 'Ўвічыўіць гук';

  @override
  String get phoneMute => 'Адмяніць гук';

  @override
  String get phoneSpeaker => 'Спікер';

  @override
  String get phoneEndCall => 'Завершыць';

  @override
  String get phoneCallSettingsTitle => 'Параметры тэлефонных вызваў';

  @override
  String get showPhoneCallButtonTitle => 'Паказаць кнопку тэлефоннага выкліку';

  @override
  String get showPhoneCallButtonDesc => 'Адлюстраваць кнопку тэлефоннага выкліку на галоўным экране';

  @override
  String get yourVerifiedNumbers => 'Ваш параўныя нумары';

  @override
  String get verifiedNumbersDescription => 'Калі вы звяжэцца з кім-небудзь, яны паўідяць гэты нумар на сваім тэлефоне';

  @override
  String get noVerifiedNumbers => 'Няма параўныш нумараў';

  @override
  String deletePhoneNumberConfirm(String phoneNumber) {
    return 'Выдаліць $phoneNumber?';
  }

  @override
  String get deletePhoneNumberWarning => 'Вам трэба будзе яшчэ раз параўнаць, каб дзвоніць';

  @override
  String get phoneDeleteButton => 'Выдаліць';

  @override
  String verifiedMinutesAgo(int minutes) {
    return 'Параўнана $minutesм назад';
  }

  @override
  String verifiedHoursAgo(int hours) {
    return 'Параўнана $hoursг назад';
  }

  @override
  String verifiedDaysAgo(int days) {
    return 'Параўнана $daysд назад';
  }

  @override
  String verifiedOnDate(String date) {
    return 'Параўнана на $date';
  }

  @override
  String get verifiedFallback => 'Параўнана';

  @override
  String get callAlreadyInProgress => 'Вызоў ужо ў прагрэсе';

  @override
  String get failedToGetCallToken => 'Не ўдалося атрымаць токен вызова. Спачатку параўнайце свой тэлефонны нумар.';

  @override
  String get failedToInitializeCallService => 'Не ўдалося ініцыялізаваць сэрвіс вызваў';

  @override
  String get speakerLabelYou => 'Вы';

  @override
  String get speakerLabelUnknown => 'Невядомо';

  @override
  String get showDailyScoreOnHomepage => 'Паказаць папялёнак дня на хаме';

  @override
  String get showTasksOnHomepage => 'Паказаць задачы на хаме';

  @override
  String get phoneCallsUnlimitedOnly => 'Тэлефонныя вызовы праз Omi';

  @override
  String get phoneCallsUpsellSubtitle =>
      'Звяжэцца праз Omi і атрымайце трансляцыю у рэжыме рэальнага часу, аўтаматычныя аніяцыі і іншае. Даступна толькі для падпісчыкаў плана Unlimited.';

  @override
  String get phoneCallsUpsellFeature1 => 'Трансляцыя кожнага вызова у рэжыме рэальнага часу';

  @override
  String get phoneCallsUpsellFeature2 => 'Аўтаматычныя зводкі званкоў і задачы';

  @override
  String get phoneCallsUpsellFeature3 => 'Адпраўляючы яны бачаць вашы сапраўдны нумар, а не выпадковы';

  @override
  String get phoneCallsUpgradeButton => 'Абнавіць на Unlimited';

  @override
  String get phoneCallsMaybeLater => 'Можа быць, пазней';

  @override
  String get deleteSynced => 'Выдаліць сінхранізавана';

  @override
  String get deletePending => 'Выдаліць чакаючыя';

  @override
  String get deleteAll => 'Выдаліць ўсё';

  @override
  String nFiles(int count) {
    return '$count запісаў';
  }

  @override
  String get manageStorage => 'Кіраваць сховішчам';

  @override
  String get phoneKeypad => 'Клавіятура';

  @override
  String get phoneHideKeypad => 'Хаваць клавіятуру';

  @override
  String get fairUsePolicy => 'Справядлівы ўжыванне';

  @override
  String get fairUseLoadError => 'Не ўдалося загруліць статус справядлівага ўжывання. Спрабуйце яшчэ раз.';

  @override
  String get fairUseStatusNormal => 'Ваше ўжыванне ў нармальных límach.';

  @override
  String get fairUseStageNormal => 'Нармальны';

  @override
  String get fairUseStageWarning => 'Папярэджанне';

  @override
  String get fairUseStageThrottle => 'Дроселявана';

  @override
  String get fairUseStageRestrict => 'Абмежавана';

  @override
  String get fairUseSpeechUsage => 'Ужыванне мовы';

  @override
  String get fairUseToday => 'Сёння';

  @override
  String get fairUse3Day => '3-дневны прокат';

  @override
  String get fairUseWeekly => 'Еженедельны прокат';

  @override
  String get fairUseAboutTitle => 'Аб справядлівым ўжыванні';

  @override
  String get fairUseAboutBody =>
      'Omi створаны для асабістых размоў, сустрэч і жывых узаемадзеянняў. Выкарыстанне вымяраецца часам мовы, а не часам злучэння. Калі ваша выкарыстанне значна перавышае звычайнае асабістае, вы спачатку атрымаеце папярэджанне. Працяглае інтэнсіўнае выкарыстанне можа запаволіць або абмежаваць расшыфроўку.';

  @override
  String fairUseCaseRefCopied(String caseRef) {
    return '$caseRef скапіравана';
  }

  @override
  String get fairUseDailyTranscription => 'Щаднённая трансляцыя';

  @override
  String fairUseBudgetUsed(String used, String limit) {
    return '${used}m / ${limit}m';
  }

  @override
  String get fairUseBudgetExhausted => 'Лімітанне дзённай трансляцыі дасягнута';

  @override
  String fairUseBudgetResetsAt(String time) {
    return 'Перазагружаецца $time';
  }

  @override
  String get transcriptionPaused => 'Запіс, перасяданне';

  @override
  String get transcriptionPausedReconnecting => 'Запіс усё яшчэ працяглідаецца — перасяданне да трансляцыі…';

  @override
  String fairUseBannerStatus(String status) {
    return 'Справядлівы ўжыванне: $status';
  }

  @override
  String get improveConnectionTitle => 'Палепшыць злучэнне';

  @override
  String get improveConnectionContent =>
      'Мы палепшылі, як Omi астается злучаным з вашым прыстасаваннем. Каб актывіраваць гэта, перайдзіце на старонку Device Info, натысніце \"Адключыць прыстасаванне\", а потым яшчэ раз спарыце свая прыстасаванне.';

  @override
  String get improveConnectionAction => 'Зразумелі';

  @override
  String clockSkewWarning(int minutes) {
    return 'Годзiнник вашага прыстасавання збіты прыблізна на $minutes мін. Праверьце параметры даты і часу.';
  }

  @override
  String get omisStorage => 'Сховішча Omi';

  @override
  String get phoneStorage => 'Сховішча тэлефона';

  @override
  String get cloudStorage => 'Облачнае сховішча';

  @override
  String get howSyncingWorks => 'Як працуе сінхранізацыя';

  @override
  String get noSyncedRecordings => 'Пакуль няма сінхранізаваных запісаў';

  @override
  String get recordingsSyncAutomatically => 'Запісы сінхранізуюцца аўтаматычна — дзеянне не патрэбна.';

  @override
  String get filesDownloadedUploadedNextTime => 'Файлы, ужо загружаныя, будуць загружаны наступны раз.';

  @override
  String nConversationsCreated(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 's',
      one: '',
    );
    return '$count conversation$_temp0 created';
  }

  @override
  String get tapToView => 'Натысніце, каб праглядаць';

  @override
  String get syncFailed => 'Сінхранізацыя не ўдалася';

  @override
  String get keepSyncing => 'Прадолжыць сінхранізацыю';

  @override
  String get cancelSyncQuestion => 'Адмяніць сінхранізацыю?';

  @override
  String get phoneStorageDesc =>
      'Калі Omi яшчэ раз злучаюцца, запісы аўтаматычна переносяцца на вашы тэлефон як часовае адзінаў да загрузкі.';

  @override
  String get cloudStorageDesc =>
      'Пасля загрузкі ваш запісы апрацоўваюцца і трансляцуюцца. Размовы будуць даступны у велічыні хвіліны.';

  @override
  String get tipKeepPhoneNearby => 'Трымайце тэлефон побач для хутшыбшай сінхранізацыі';

  @override
  String get tipStableInternet => 'Стабільны Інтэрнэт паскарае загрузку ў облако';

  @override
  String get tipAutoSync => 'Запісы сінхранізуюцца аўтаматычна';

  @override
  String get storageSection => 'Сховішча';

  @override
  String get permissions => 'Дазволы';

  @override
  String get permissionEnabled => 'Уключана';

  @override
  String get permissionEnable => 'Уключыць';

  @override
  String get permissionsPageDescription =>
      'Omi выкарыстоўвае гэтыя дазволы, каб падключацца да прылады, запісваць гук, працаваць у фоне, адпраўляць напаміны і адзначаць, дзе адбываліся размовы.';

  @override
  String get permissionsRequiredDescription =>
      'Omi патрабуе некалькі дазволаў для нармальнай работы. Калі ласка, дайце іх, каб прадолжыць.';

  @override
  String get permissionsSetupTitle => 'Атрымайце найлепшыя адносіны';

  @override
  String get permissionsChangeAnytime => 'Вы можаце змяніць гэтыя дазволы ў любы час у Параметрах > Дазволы';

  @override
  String get location => 'Месцазнаходжанне';

  @override
  String get microphone => 'Мікрофон';

  @override
  String get whyAreYouCanceling => 'Чаму вы адмяняеце?';

  @override
  String get cancelReasonSubtitle => 'Вы можаце мне сказаць, чаму вы адыходзіце?';

  @override
  String get cancelReasonTooExpensive => 'Занадта дорга';

  @override
  String get cancelReasonNotUsing => 'Не ўжываюць дастаткова';

  @override
  String get cancelReasonMissingFeatures => 'Адсутнічаюць функцыі';

  @override
  String get cancelReasonAudioQuality => 'Якасць аўдыё/трансляцыі';

  @override
  String get cancelReasonBatteryDrain => 'Праблемы сцяканнем батарэі';

  @override
  String get cancelReasonFoundAlternative => 'Знайшлі альтэрнатыўу';

  @override
  String get cancelReasonOther => 'Іншае';

  @override
  String get tellUsMore => 'Скажыце больш (апцыёнальна)';

  @override
  String get cancelReasonDetailHint => 'Мы оцэнім любыя адгуку…';

  @override
  String get justAMoment => 'Толькі адну хвілінку, калі ласка';

  @override
  String get cancelConsequencesSubtitle => 'Мы настойліва рэкамендуем разгледзеці іншыя варыянты замест адмены.';

  @override
  String cancelBillingPeriodInfo(String date) {
    return 'Ваш план будзе актыўны да $date. Пасля гэтага вы будзеце перайманы на бясплатную версію з абмежаванымі функцыямі.';
  }

  @override
  String cancelTrialNotice(String date) {
    return 'Ваш бясплатны пробны перыяд доўжыцца да $date. Да гэтага часу вы нічога не плаціце.';
  }

  @override
  String get keepMyTrial => 'Захаваць пробны перыяд';

  @override
  String get ifYouCancel => 'Калі вы адменяеце:';

  @override
  String get cancelConsequenceNoAccess =>
      'Воблачная транскрыпцыя абмежаваная штомесячнымі гадзінамі бясплатнага плана.';

  @override
  String get cancelConsequenceBattery =>
      'Пасля бясплатных воблачных гадзін вы можаце рабіць транскрыпцыю на падтрымліваемым тэлефоне.';

  @override
  String get cancelConsequenceSpeakers => 'Немагчыма пазнаваць іншых людзей па голасе.';

  @override
  String get confirmAndCancel => 'Апаўнаміць і адмяніць';

  @override
  String get cancelConsequencePhoneCalls => 'Няма трансляцыі тэлефонных вызваў у рэжыме рэальнага часу';

  @override
  String get feedbackTitleTooExpensive => 'Якая цэна была б вам прыдаўся?';

  @override
  String get feedbackTitleMissingFeatures => 'Якія функцыі вам адсутнічаюць?';

  @override
  String get feedbackTitleAudioQuality => 'Якія праблемы вы испытваlī?';

  @override
  String get feedbackTitleBatteryDrain => 'Раскажыце нам аб праблемах з батарэяй';

  @override
  String get feedbackTitleFoundAlternative => 'На што вы пераходзіце?';

  @override
  String get feedbackTitleNotUsing => 'Што б зрабіў Omi больш карыснаю?';

  @override
  String get feedbackSubtitleTooExpensive => 'Ваш адгук дапамагае нам знайсці правільнае баланс.';

  @override
  String get feedbackSubtitleMissingFeatures => 'Мы ўсё будуем — гэта дапамагае нам расстаўіць прыярытэты.';

  @override
  String get feedbackSubtitleAudioQuality => 'Мы б хацелі зразумець, что пайшло не так.';

  @override
  String get feedbackSubtitleBatteryDrain => 'Гэта дапамагае нашай каманде аборудавання палепшыцца.';

  @override
  String get feedbackSubtitleFoundAlternative => 'Мы б хацелі даведацца, якая рашэнне прыцягнула вашу ўвагу.';

  @override
  String get feedbackSubtitleNotUsing => 'Мы хочам зрабіць Omi больш карыснаю для вас.';

  @override
  String get deviceDiagnostics => 'Дыягностыка прыстасавання';

  @override
  String get signalStrength => 'Мацнасць сігналу';

  @override
  String get connectionUptime => 'Час ўчынёння';

  @override
  String get reconnections => 'Перасяданні';

  @override
  String get disconnectHistory => 'Гісторыя адлучэнняў';

  @override
  String get noDisconnectsRecorded => 'Нема зафіксаваных адлучэнняў';

  @override
  String get diagnostics => 'Дыягностыка';

  @override
  String get waitingForData => 'Чаканне дадзеных…';

  @override
  String get liveRssiOverTime => 'Жывая RSSI на працягу часу';

  @override
  String get noRssiDataYet => 'Дадзеных RSSI яшчэ няма';

  @override
  String get collectingData => 'Зборка дадзеных…';

  @override
  String get cleanDisconnect => 'Чыстае адлучэнне';

  @override
  String get connectionTimeout => 'Тайм-аут злучэння';

  @override
  String get remoteDeviceTerminated => 'Адлегле прыстасаванне завершана';

  @override
  String get pairedToAnotherPhone => 'Спарана з іншым тэлефонам';

  @override
  String get linkKeyMismatch => 'Спарвніванне ключа спасылкі';

  @override
  String get connectionFailed => 'Злучэнне не ўдалося';

  @override
  String get appClosed => 'Прыкладанне закрыта';

  @override
  String get manualDisconnect => 'Ручное адлучэнне';

  @override
  String lastNEvents(int count) {
    return 'Апошнія $count падзей';
  }

  @override
  String get signal => 'Сігнал';

  @override
  String get battery => 'Батарэя';

  @override
  String get excellent => 'Прекрасна';

  @override
  String get good => 'Добра';

  @override
  String get fair => 'Добра';

  @override
  String get weak => 'Слаба';

  @override
  String gattError(String code) {
    return 'Ошыбка GATT ($code)';
  }

  @override
  String get batteryHistory => 'Батарэя';

  @override
  String get noBatteryDataYet => 'Даных пра батарэю яшчэ няма';

  @override
  String get day => 'Дзень';

  @override
  String get week => 'Тыдзень';

  @override
  String get rollbackToStableFirmware => 'Вярнуцца да стабільнай прошыўкі';

  @override
  String get rollbackConfirmTitle => 'Вярнуцца да прошыўкі?';

  @override
  String rollbackConfirmMessage(String version) {
    return 'Гэта замяніць вашу бягучую прошыўку на апошнюю стабільную версію ($version). Вашы прыстасаванне перазагрузіцца пасля абнаўлення.';
  }

  @override
  String get stableFirmware => 'Стабільная прошыўка';

  @override
  String get fetchingStableFirmware => 'Загрузка апошняй стабільнай прошыўкі…';

  @override
  String get noStableFirmwareFound => 'Не ўдалося знайсці стабільную версію прошыўкі для вашага прыстасавання.';

  @override
  String get installStableFirmware => 'Устанавіць стабільную прошыўку';

  @override
  String get alreadyOnStableFirmware => 'Вы ужо на апошняй стабільнай версіі.';

  @override
  String audioSavedLocally(String duration) {
    return '$duration аўдыё захаваны адзінаў';
  }

  @override
  String uploadingAudioForTranscription(String duration) {
    return 'Запампоўка аўдыя працягласцю $duration для транскрыпцыі…';
  }

  @override
  String audioUploadRetrying(String duration) {
    return 'Паўторная спроба запампоўкі… аўдыя працягласцю $duration захавана на вашым тэлефоне';
  }

  @override
  String audioUploadFailedTapRetry(String duration) {
    return 'Не ўдалося запампаваць — аўдыя працягласцю $duration захавана на вашым тэлефоне. Націсніце, каб паўтарыць.';
  }

  @override
  String audioUploadFailedKeptLocal(String duration) {
    return 'Не ўдалося запампаваць — аўдыя працягласцю $duration захавана на вашым тэлефоне.';
  }

  @override
  String get listeningTranscriptWillAppear => 'Слухаю… тут з\'явіцца транскрыпцыя.';

  @override
  String get recordingOfflineTranscriptWillCatchUp =>
      'Запіс па-за сеткай — транскрыпцыя абновіцца, калі вы зноў будзеце ў сетцы.';

  @override
  String get transcriptionUnavailableRecordingSaved =>
      'Транскрыпцыя недаступная — запіс працягваецца, і ваша аўдыя захоўваецца.';

  @override
  String get captureNoAudioFromPendant => 'Няма гуку з кулона';

  @override
  String get capturing => 'Запіс';

  @override
  String get capturingPhotos => 'Здымка фота';

  @override
  String get willSyncAutomatically => 'будзе сінхранізавана аўтаматычна';

  @override
  String get enableLocationTitle => 'Уключыць месцазнаходжанне';

  @override
  String get enableLocationDescription =>
      'Дазвол на месцазнаходжанне патрэбны, каб знайсці pobliski Bluetooth-прыстасаванні.';

  @override
  String get voiceRecordingFound => 'Запіс знойдзены';

  @override
  String get transcriptionConnecting => 'Падключэнне трансляцыі…';

  @override
  String get transcriptionReconnecting => 'Перасяданне трансляцыі…';

  @override
  String get transcriptionUnavailable => 'Трансляцыя недаступна';

  @override
  String get audioOutput => 'Аўдыё выхад';

  @override
  String get firmwareWarningTitle => 'Важна: Прачытайце перад абнаўленнем';

  @override
  String get firmwareFormatWarning =>
      'Гэта прашыўка адфарматуе SD-карту. Калі ласка, пераканайцеся, што ўсе афлайн-даныя сінхранізаваны перад абнаўленнем.\n\nКалі пасля ўстаноўкі гэтай версіі вы ўбачыце мігатлівы чырвоны індыкатар, не хвалюйцеся. Проста падключыце прыладу да праграмы, і яна павінна стаць сіняй. Чырвоны індыкатар азначае, што гадзіннік прылады яшчэ не сінхранізаваны.';

  @override
  String get continueAnyway => 'Працягнуць';

  @override
  String get tasksClearCompleted => 'Ачысціць выкананыя';

  @override
  String get tasksSelectAll => 'Выбраць усё';

  @override
  String tasksDeleteSelected(int count) {
    return 'Выдаліць $count задачу(і)';
  }

  @override
  String get tasksMarkComplete => 'Адзначана як выкананае';

  @override
  String get appleHealthManageNote =>
      'Omi атрымлівае доступ да Apple Health праз фрэймворк HealthKit ад Apple. Вы можаце адклікаць доступ у любы час у Наладах iOS.';

  @override
  String get appleHealthConnectCta => 'Падключыць Apple Health';

  @override
  String get appleHealthDisconnectCta => 'Адключыць Apple Health';

  @override
  String get appleHealthConnectedBadge => 'Падключана';

  @override
  String get appleHealthFeatureChatTitle => 'Размаўляйце пра здароўе';

  @override
  String get appleHealthFeatureChatDesc => 'Пытайцеся ў Omi пра крокі, сон, пульс і трэніроўкі.';

  @override
  String get appleHealthFeatureReadOnlyTitle => 'Толькі для чытання';

  @override
  String get appleHealthFeatureReadOnlyDesc => 'Omi ніколі не піша ў Apple Health і не змяняе вашы даныя.';

  @override
  String get appleHealthFeatureSecureTitle => 'Бяспечная сінхранізацыя';

  @override
  String get appleHealthFeatureSecureDesc => 'Даныя Apple Health прыватна сінхранізуюцца з акаўнтам Omi.';

  @override
  String get appleHealthDeniedTitle => 'Доступ да Apple Health адхілены';

  @override
  String get appleHealthDeniedBody =>
      'У Omi няма дазволу на чытанне даных Apple Health. Уключыце яго ў Налады iOS → Прыватнасць і бяспека → Health → Omi.';

  @override
  String get deleteFlowReasonTitle => 'Чаму вы сыходзіце?';

  @override
  String get deleteFlowReasonSubtitle => 'Ваш водгук дапамагае нам зрабіць Omi лепшым для ўсіх.';

  @override
  String get deleteReasonPrivacy => 'Праблемы з прыватнасцю';

  @override
  String get deleteReasonNotUsing => 'Карыстаюся недастаткова часта';

  @override
  String get deleteReasonMissingFeatures => 'Не хапае патрэбных функцый';

  @override
  String get deleteReasonTechnicalIssues => 'Зашмат тэхнічных праблем';

  @override
  String get deleteReasonFoundAlternative => 'Карыстаюся нечым іншым';

  @override
  String get deleteReasonTakingBreak => 'Проста раблю перапынак';

  @override
  String get deleteReasonOther => 'Іншае';

  @override
  String get deletePauseInsteadTitle => 'Прыпыніць Omi замест выдалення?';

  @override
  String get deletePauseInsteadSubtitle => 'Спыніце запіс і захавайце ўсё. Вяртайцеся ў любы час.';

  @override
  String get deletePauseRecordingLine => 'Запіс спыніцца. Пакуль вас няма, новыя запісы не будуць стварацца.';

  @override
  String get deletePauseKeepLine => 'Вашы ўспаміны, размовы і праграмы застануцца без змен.';

  @override
  String get deletePauseReturnLine =>
      'Вы застаняцеся ў сістэме. Аднавіць запіс можна ў любы час. Ваша падпіска працягнецца без змен.';

  @override
  String get pauseOmiButton => 'Прыпыніць Omi';

  @override
  String get continueDeletingButton => 'Працягнуць выдаленне';

  @override
  String get deleteFlowFeedbackTitle => 'Раскажыце падрабязней';

  @override
  String get deleteFlowFeedbackSubtitle => 'Што прымусіла б Omi працаваць для вас?';

  @override
  String get deleteFlowFeedbackHint => 'Неабавязкова — вашы думкі дапамагаюць нам ствараць лепшы прадукт.';

  @override
  String get deleteFlowConfirmTitle => 'Выдаліць ваш уліковы запіс?';

  @override
  String get deleteFlowConfirmSubtitle => 'Гэта нельга адмяніць, нават службе падтрымкі.';

  @override
  String get deleteConsequenceSubscription => 'Любая актыўная падпіска будзе скасавана.';

  @override
  String get deleteConsequenceNoRecovery => 'Ваш уліковы запіс нельга аднавіць — нават службай падтрымкі.';

  @override
  String deletePendingRecordingsWarning(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count запісаў яшчэ апрацоўваюцца. Калі выдаліць іх цяпер, яны будуць страчаны.',
      one: 'Адзін запіс яшчэ апрацоўваецца. Калі выдаліць яго цяпер, ён будзе страчаны.',
    );
    return '$_temp0';
  }

  @override
  String deleteGracePeriodNotice(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: 'Увайдзіце зноў на працягу $days дзён, каб аднавіць уліковы запіс.',
      one: 'Увайдзіце зноў на працягу 1 дня, каб аднавіць уліковы запіс.',
    );
    return '$_temp0';
  }

  @override
  String get deleteTypeToConfirm => 'Увядзіце DELETE для пацвярджэння';

  @override
  String get deleteConfirmationWord => 'DELETE';

  @override
  String get deleteAccountPermanently => 'Выдаліць уліковы запіс назаўсёды';

  @override
  String get keepMyAccount => 'Захаваць мой уліковы запіс';

  @override
  String get deleteAccountFailed => 'Не атрымалася выдаліць ваш уліковы запіс. Паспрабуйце яшчэ раз.';

  @override
  String get planUpdate => 'Абнаўленне плана';

  @override
  String get upgradeYourPlan => 'Палепшыце свой план';

  @override
  String get youAreOnAPaidPlan => 'Вы на платным плане.';

  @override
  String get chatTitle => 'Чат';

  @override
  String get chatMessages => 'паведамленняў';

  @override
  String get unlimitedChatThisMonth => 'Неабмежаваныя паведамленні ў чаце гэты месяц';

  @override
  String chatUsedOfLimitCompute(String used, String limit) {
    return '$used з $limit бюджэту вылічэнняў выкарыстана';
  }

  @override
  String chatUsedOfLimitMessages(String used, String limit) {
    return '$used з $limit паведамленняў выкарыстана гэты месяц';
  }

  @override
  String chatUsageProgress(String used, String limit) {
    return '$used / $limit выкарыстана';
  }

  @override
  String get chatLimitReachedUpgrade => 'Ліміт чату дасягнуты. Абнавіце для большай колькасці паведамленняў.';

  @override
  String get chatLimitReachedTitle => 'Ліміт чату дасягнуты';

  @override
  String chatUsageDescription(String used, String limitDisplay, String plan) {
    return 'Вы выкарысталі $used з $limitDisplay на плане $plan.';
  }

  @override
  String resetsInDays(int count) {
    return 'Скід праз $count дзён';
  }

  @override
  String resetsInHours(int count) {
    return 'Скід праз $count гадзін';
  }

  @override
  String get resetsSoon => 'Хутка скінецца';

  @override
  String get upgradePlan => 'Абнавіць план';

  @override
  String get billingMonthly => 'Штомесяц';

  @override
  String get billingYearly => 'Штогод';

  @override
  String savePercent(int percent) {
    return 'Зэканомце ~$percent%';
  }

  @override
  String get popular => 'Папулярны';

  @override
  String get currentPlan => 'Бягучы';

  @override
  String neoSubtitle(int count) {
    return '$count пытанняў у месяц';
  }

  @override
  String operatorSubtitle(int count) {
    return '$count пытанняў у месяц';
  }

  @override
  String chatUsageCost(String used, String limit) {
    return 'Чат: $used / $limit выкарыстана ў гэтым месяцы';
  }

  @override
  String chatUsageCostNoLimit(String used) {
    return 'Чат: $used выкарыстана ў гэтым месяцы';
  }

  @override
  String chatUsageMessages(String used, String limit) {
    return 'Чат: $used / $limit паведамленняў у гэтым месяцы';
  }

  @override
  String chatUsageMessagesNoLimit(String used) {
    return 'Чат: $used паведамленняў у гэтым месяцы';
  }

  @override
  String get chatQuotaSubtitle => 'AI chat messages used with Omi this month.';

  @override
  String get chatQuotaExceededReply =>
      'Вы дасягнулі свайго месячнага ліміту. Абнавіце, каб працягваць размаўляць з Omi без абмежаванняў.';

  @override
  String get voiceResponseAudio => 'Чытаць адказ Omi уголас';

  @override
  String get voiceResponseMode => 'Галасавы адказ';

  @override
  String get voiceResponseModeTitle => 'Калі агучваць адказы';

  @override
  String get voiceResponseOff => 'Выкл';

  @override
  String get voiceResponseHeadphonesOnly => 'Толькі навушнікі';

  @override
  String get voiceResponseAlways => 'Заўсёды';

  @override
  String get agreeAndContinue => 'Прыняць і працягнуць';

  @override
  String get startVoiceRecording => 'Пачаць галасавы запіс';

  @override
  String get startCallRecording => 'Пачаць запіс званка';

  @override
  String get mindMap => 'Mind Map';

  @override
  String get voiceMode => 'Галасавы рэжым';

  @override
  String get quickActionAskOmi => 'Спытайце ў Омі што заўгодна';

  @override
  String get record => 'Запісаць';

  @override
  String get stop => 'Спыніць';

  @override
  String get recordWithPhoneMic => 'Запіс мікрафонам тэлефона';

  @override
  String get recordWithPhoneMicSubtitle => 'Запісвайце і расшыфроўвайце з мікрафона гэтага тэлефона';

  @override
  String get phoneCall => 'Тэлефонны званок';

  @override
  String get phoneCallSubtitle => 'Запіс званка з жывой транскрыпцыяй';

  @override
  String get searchActionItems => 'Шукаць задачы';

  @override
  String get selectActionItems => 'Выбраць некалькі';

  @override
  String chooseExportDestination(int count) {
    return 'Экспартаваць $count элемент(аў) у…';
  }

  @override
  String get bulkExportInProgress => 'Экспарт…';

  @override
  String bulkExportSuccess(int count, String platform) {
    return 'Экспартавана $count у $platform';
  }

  @override
  String bulkExportPartial(int success, int total, String platform) {
    return 'Экспартавана $success з $total у $platform';
  }

  @override
  String get showCompletedTasks => 'Паказаць завершаныя';

  @override
  String get hideCompletedTasks => 'Схаваць завершаныя';

  @override
  String get selectAllTasksMenu => 'Выбраць усе';

  @override
  String get connectTaskAppToExport => 'Падключыце праграму задач у Наладах для экспарту';

  @override
  String get connectAction => 'Злучыць';

  @override
  String get deselectAllTasksMenu => 'Зняць выбар усіх';

  @override
  String get bulkExportAlreadyExported => 'Усе выбраныя задачы ўжо экспартаваны';

  @override
  String get bulkDeleteFailed => 'Не ўдалося выдаліць задачы. Калі ласка, паспрабуйце яшчэ раз.';

  @override
  String get deleteRecap => 'Выдаліць агляд';

  @override
  String get deleteRecapConfirmTitle => 'Выдаліць гэты агляд?';

  @override
  String get deleteRecapConfirmBody =>
      'Гэты агляд будзе выдалены назаўсёды. Зыходныя размовы за той дзень не будуць закрануты.';

  @override
  String get deleteRecapAction => 'Выдаліць';

  @override
  String get recapDeletedSnackbar => 'Агляд выдалены';

  @override
  String get recapDeleteFailed => 'Не атрымалася выдаліць агляд. Паспрабуйце пазней.';

  @override
  String get syncStatusBackedUp => 'Рэзервова захавана';

  @override
  String get syncStatusBackingUp => 'Сінхранізацыя…';

  @override
  String get syncStatusWaiting => 'Чакае сінхранізацыі';

  @override
  String get syncStatusAutoUploadOff => 'Аўтаматычная загрузка выключана';

  @override
  String get autoUploadOffCustomStt =>
      'Аўтаматычная загрузка выключана, бо вы карыстаецеся ўласным сэрвісам транскрыпцыі. Кнопка «Сінхранізаваць» адпраўляе гэтыя запісы ў Omi.';

  @override
  String get autoUploadOffAutoSync =>
      'Аўтаматычная загрузка выключана, бо «Аўтасінхранізацыя» выключана. Кнопка «Сінхранізаваць» адпраўляе гэтыя запісы ў Omi.';

  @override
  String get syncStatusRetrying => 'Не атрымалася апрацаваць — паўтор';

  @override
  String get syncStatusFailed => 'Не ўдалося запампаваць';

  @override
  String get syncStatusFileUnavailable => 'Файл недаступны';

  @override
  String get noRecordingsYet => 'Запісаў пакуль няма';

  @override
  String get syncInProgress => 'Сінхранізацыя выконваецца';

  @override
  String get syncStatusUploaded => 'Запампавана · апрацоўка ў Omi';

  @override
  String get deleteWhileProcessingTitle => 'Усё яшчэ апрацоўваецца';

  @override
  String get deleteWhileProcessingMessage =>
      'Гэты запіс ужо запампаваны, і Omi яго апрацоўвае. Выдаленне тут прыбірае копію на тэлефоне. Калі апрацоўка не атрымаецца, Omi не зможа паўтарыць спробу з гэтага тэлефона.';

  @override
  String get syncCardAllBackedUp => 'Усе запісы сінхранізаваны';

  @override
  String syncCardReadyCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count запісу гатовыя да сінхранізацыі',
      many: '$count запісаў гатовыя да сінхранізацыі',
      few: '$count запісы гатовыя да сінхранізацыі',
      one: '1 запіс гатовы да сінхранізацыі',
    );
    return '$_temp0';
  }

  @override
  String get syncCardProcessing => 'Апрацоўка ў Omi…';

  @override
  String get syncCardWaitingInternet => 'Чаканне інтэрнэту';

  @override
  String syncCardNeedsAttention(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count запісу патрабуе ўвагі',
      many: '$count запісаў патрабуюць увагі',
      few: '$count запісы патрабуюць увагі',
      one: '$count запіс патрабуе ўвагі',
    );
    return '$_temp0';
  }

  @override
  String get syncFlowIntro =>
      'Запісы перадаюцца з вашага прыбора на гэты тэлефон і захоўваюцца лакальна, а потым загружаюцца на сервер Omi, дзе яны транскрыбуюцца і ператвараюцца ў размовы.';

  @override
  String get syncStepUpload => 'Сінхранізацыя';

  @override
  String get syncStepUploadDesc => 'Ваш запіс адпраўляецца на сервер Omi';

  @override
  String get syncStepProcess => 'Транскрыпцыя';

  @override
  String get syncStepProcessDesc => 'Omi ператварае аўдыя ў размову';

  @override
  String get syncStepBackedUp => 'Размова гатовая';

  @override
  String get syncStepBackedUpDesc => 'Знайдзіце яе ў раздзеле «Разнамовы»';

  @override
  String get syncFailureFootnote =>
      'Калі апрацоўка не атрымаецца, запіс будзе аўтаматычна паўторны падчас наступнай сінхранізацыі.';

  @override
  String get syncStatusConversationCreated => 'Размова створана';

  @override
  String get syncCardUploadingTitle => 'Запампоўка ў Omi';

  @override
  String get syncCardDownloadingTitle => 'Загрузка з вашага прыбора';

  @override
  String syncCardDownloadPercent(int percent) {
    return '$percent%';
  }

  @override
  String syncCardDownloadPercentSpeed(int percent, String speed) {
    return '$percent% · $speed KB/s';
  }

  @override
  String get syncStatusOnDevice => 'На вашым прыборы';

  @override
  String get syncStatusDownloadingFromDevice => 'Загрузка з вашага прыбора';

  @override
  String get noSyncedRecordingsYet => 'Пакуль няма сінхранізаваных запісаў';

  @override
  String get morePaymentMethodsComingSoon => 'Хутка з\'явяцца новыя спосабы аплаты';

  @override
  String get syncProcessingBackgroundHint => 'Працэс працягваецца ў фонавым рэжыме — вы можаце пакінуць гэты экран.';

  @override
  String get syncCardRateLimited => 'Дасягнуты ліміт сумленнага выкарыстання — сінхранізацыя адновіцца аўтаматычна';

  @override
  String get syncCardThrottlePaused => 'Сінхранізацыя ненадоўга прыпынена — яна адновіцца аўтаматычна';

  @override
  String get syncCardBackendBusy => 'Запампоўка пакуль прыпынена';

  @override
  String get syncCardPausedOnPhone => 'Ваша аўдыя захоўваецца на гэтым тэлефоне.';

  @override
  String get unableToDetermineFirmwareVersion => 'Не ўдалося вызначыць бягучую версію прашыўкі';

  @override
  String get applyCodeToCurrentPlan => 'Ужыць да бягучага плана';

  @override
  String get monthlyProCodeOnly => 'Гэты код прызначаны для штомесячнай падпіскі Omi Pro.';

  @override
  String subscriptionCodeResult(String result) {
    String _temp0 = intl.Intl.selectLogic(
      result,
      {
        'applied': 'Код ужыты да вашага бягучага плана.',
        'refused': 'Немагчыма ўжыць код. Праверце код і патрэбны план.',
        'conflict': 'Код ужо выкарыстаны або план ужо мае зніжку.',
        'rateLimited': 'Зашмат спроб. Пачакайце і паспрабуйце пазней.',
        'other': 'Не ўдалося ўжыць код. Паспрабуйце яшчэ раз.',
      },
    );
    return '$_temp0';
  }

  @override
  String get promoCode => 'Промакод';

  @override
  String get enterPromoCode => 'Увядзіце промакод';

  @override
  String get invalidPromotionCode => 'Няправільны промакод.';

  @override
  String get backgroundModeTitle => 'Фонавы рэжым';

  @override
  String get backgroundModeDescription => 'Працягвайце запіс Omi, нават калі праграма цалкам закрыта.';

  @override
  String get backgroundModeUnavailable =>
      'Фонавы рэжым недаступны, бо не падключана сумяшчальная прылада. Падключыце Omi, OpenGlass або Friend Pendant, каб выкарыстоўваць гэту функцыю.';

  @override
  String get regenerateRecap => 'Згенераваць рэзюмэ паўторна';

  @override
  String get recapRegeneratedSnackbar => 'Рэзюмэ перагенеравана';

  @override
  String get recapRegenerateFailed => 'Не атрымалася перагенераваць рэзюмэ. Паспрабуйце пазней.';

  @override
  String get recapRegenerateCooldown => 'Калі ласка, пачакайце некалькі секунд перад паўторнай генерацыяй.';

  @override
  String get recapRegenerateNoConversations => 'Няма размоў для рэзюмавання гэтага дня.';

  @override
  String get syncCustomSttWarningTitle => 'Сінхранізацыя выкарыстоўвае транскрыпцыю Omi';

  @override
  String get syncCustomSttWarningMessage =>
      'Вы карыстаецеся ўласным сэрвісам транскрыпцыі. Сінхранізацыя гэтых запісаў транскрыбуе іх на серверах Omi, і яны залічацца ў ліміт транскрыпцыі вашага тарыфу.';

  @override
  String get transcribeLaterTitle => 'Транскрыпцыя пазней';

  @override
  String get transcribeLaterDescription =>
      'Запісвайце зараз, расшыфроўвайце, калі захочаце. Да таго часу аўдыя застаецца на тэлефоне.';

  @override
  String get transcribeLaterNote =>
      'Працуе з мікрафонам тэлефона, прыладамі Omi і Limitless. Аўдыя застаецца на тэлефоне, пакуль вы самі не вырашыце яго загрузіць.';

  @override
  String get transcribeLaterStorageFull =>
      'На тэлефоне мала вольнага месца, таму запіс прыпынены. Вызваліце месца ці загрузіце свае запісы — і ён аднавіцца аўтаматычна.';

  @override
  String get recordingMode => 'Рэжым запісу';

  @override
  String get captureModeLater => 'Пазней';

  @override
  String get captureModeLiveDescription => 'Транскрыбаванне ў рэальным часе падчас размовы.';

  @override
  String get captureModeLaterDescription => 'Захавайце аўдыя зараз і транскрыбуйце калі заўгодна.';

  @override
  String get unmute => 'Уключыць гук';

  @override
  String get newRecording => 'Новы запіс';

  @override
  String get transcribeLaterPaused => 'Прыпынена — аўдыя не запісваецца';

  @override
  String get memoryThisDevice => 'Гэта прылада';

  @override
  String get memoryThisIphone => 'Гэты iPhone';

  @override
  String get memoryThisPhone => 'Гэты тэлефон';

  @override
  String get memoryProvenanceMac => 'Mac';

  @override
  String get memoryProvenanceIphone => 'iPhone';

  @override
  String get memoryProvenanceAndroid => 'Android';

  @override
  String get deviceTutorial => 'Як карыстацца Omi';

  @override
  String get deviceOnboardingAskQuestionTitle => 'Задайце Omi пытанне';

  @override
  String get deviceOnboardingAskQuestionSubtitle =>
      'Націсніце кнопку адзін раз, задайце пытанне, а пасля скончыўшы націсніце зноў';

  @override
  String get deviceOnboardingProcessingQuestion => 'Думаю…';

  @override
  String get deviceOnboardingListening => 'Слухаю…';

  @override
  String get deviceOnboardingTurnOffTitle => 'Выключыць';

  @override
  String get deviceOnboardingTurnOnTitle => 'Уключыць';

  @override
  String get deviceOnboardingTurnOffSubtitle => 'Утрымлівайце кнопку 3 секунды';

  @override
  String get deviceOnboardingTurnOnSubtitle => 'Націсніце кнопку, каб уключыць зноў';

  @override
  String get deviceOnboardingHoldButtonHint => 'Моцна ўтрымлівайце кнопку, пакуль не патухне індыкатар';

  @override
  String get deviceOnboardingStatusConnected => 'Падключана';

  @override
  String get deviceOnboardingStatusConnectedDone => 'Падключана!';

  @override
  String get deviceOnboardingStatusDisconnected => 'Адключана';

  @override
  String get deviceOnboardingStatusTurningOff => 'Выключэнне…';

  @override
  String get deviceRecordingAfterSetup => 'Пасля наладкі двойчы націсніце кнопку Omi, каб пачаць запіс.';

  @override
  String get deviceRecordingAutomatic => 'Заўсёды';

  @override
  String get deviceRecordingAutomaticHint => 'Omi запісвае аўтаматычна.';

  @override
  String get deviceRecordingChoiceFailed =>
      'Не ўдалося пацвердзіць, ці запісвае Omi. Праверце злучэнне і паспрабуйце яшчэ раз.';

  @override
  String get deviceRecordingChoiceTitle => 'Калі Omi павінен запісваць?';

  @override
  String get deviceRecordingOnDemand => 'Па націсканні';

  @override
  String get deviceRecordingOnDemandHint =>
      'Калі тэлефон падключаны, двойчы націсніце кнопку Omi для пачатку запісу або паўзы.';

  @override
  String get deviceOnboardingDoubleTapTitle => 'Налада двайнога націску';

  @override
  String get deviceOnboardingEndConversation => 'Завяршыць размову';

  @override
  String get deviceOnboardingEndConversationDesc => 'Захоўвае гэтую размову і пачынае новую';

  @override
  String get deviceOnboardingMuteUnmute => 'Мікрафон укл./выкл.';

  @override
  String get deviceOnboardingMuteUnmuteDesc => 'Уключыць або выключыць мікрафон';

  @override
  String get deviceOnboardingStarConversation => 'Пазначыць бягучую размову';

  @override
  String get deviceOnboardingStarConversationDesc => 'Пазначыць размову як важную';

  @override
  String get deviceOnboardingSingleTapHint => 'Гэта быў адзіночны націск — паспрабуйце націснуць двойчы хутка!';

  @override
  String get deviceOnboardingTryDoubleTap => 'Паспрабуйце цяпер! Двойчы націсніце свой Omi';

  @override
  String get deviceOnboardingContinue => 'Працягнуць';

  @override
  String get deviceOnboardingFinish => 'Гатова';

  @override
  String get deviceOnboardingIntroTitle => 'Пазнаёмцеся з Omi';

  @override
  String get deviceOnboardingIntroSubtitle => 'Кароткае практычнае знаёмства.';

  @override
  String get deviceOnboardingIntroDuration => 'Каля 2 хвілін';

  @override
  String quoteJumpToTime(String duration) {
    return 'Перайсці да $duration';
  }

  @override
  String get quoteShowSources => 'Паказаць крыніцы';

  @override
  String get jumpToLatestMessage => 'Перайсці да апошняга паведамлення';

  @override
  String get latest => 'Апошні';

  @override
  String get flashFirmware => 'Усталяваць прашыўку';

  @override
  String get pendantRecordingTitle => 'Запіс на кулоне';

  @override
  String get pendantRecordingNote =>
      'Ваш кулон запісвае самастойна. Запісы сінхранізуюцца з тэлефонам, пакуль праграма адкрыта.';

  @override
  String get pendantSyncingRecordings => 'Сінхранізацыя запісаў з вашага кулона…';

  @override
  String pendantMinutesStored(int minutes) {
    return '~$minutes хв захавана';
  }

  @override
  String get pendantStorageAlmostFull =>
      'Памяць кулона амаль запоўнена — трымайце праграму адкрытай для сінхранізацыі.';

  @override
  String get connectRayBanMeta => 'Падключыць Ray-Ban Meta';

  @override
  String get raybanMetaSetupDescription =>
      'Выкарыстоўвайце свае акуляры Ray-Ban Meta ў якасці прылады захопу Omi для размоў і візуальнага кантэксту. Omi адкрые праграму Meta AI, каб звязаць вашы акуляры.';

  @override
  String get raybanMetaOpenMetaAI => 'Падключыцца праз Meta AI';

  @override
  String get raybanMetaWaitingForMetaAI => 'Завяршыце падключэнне ў праграме Meta AI, а потым вярніцеся сюды.';

  @override
  String get raybanMetaCheckAgain => 'Праверыць зноў';

  @override
  String get raybanMetaAllowCamera => 'Дазволіць камеру на акулярах';

  @override
  String get raybanMetaCameraExplanation =>
      'Omi выкарыстоўвае камеру вашых акуляраў, каб дадаваць фота ў вашы размовы. Вы можаце прапусціць гэта і выкарыстоўваць толькі гук.';

  @override
  String get raybanMetaSkipForNow => 'Прапусціць пакуль';

  @override
  String get raybanMetaAudioOnlyTitle => 'Рэжым толькі гук для Ray-Ban Meta';

  @override
  String get raybanMetaAudioOnlyExplanation =>
      'Гэтая версія Omi можа выкарыстоўваць мікрафон вашых акуляраў праз Bluetooth. Захоп фота патрабуе версіі распрацоўшчыка Omi ад Meta.';

  @override
  String get raybanMetaMusicPauseNote =>
      'Музыка на вашым тэлефоне прыпыняецца, пакуль выкарыстоўваецца мікрафон акуляраў.';

  @override
  String get raybanMetaContinue => 'Працягнуць';

  @override
  String get raybanMetaCapturePhoto => 'Зрабіць фота';

  @override
  String get raybanMetaPhotoRequested => 'Фота запытана — яно з\'явіцца ў вашай размове.';

  @override
  String get raybanMetaMicrophoneReady => 'Мікрафон гатовы';

  @override
  String get raybanMetaImageCaptureReady => 'Захоп выявы гатовы';

  @override
  String get raybanMetaImageCaptureUnavailable => 'Недаступна ў рэжыме толькі гук';

  @override
  String get raybanMetaCamera => 'Камера';

  @override
  String errorConnectingRayBanMeta(String error) {
    return 'Памылка падключэння да Ray-Ban Meta: $error';
  }

  @override
  String get deviceStorageTitle => 'Сховішча прылады';

  @override
  String deviceStoragePercentFull(int percent) {
    return 'запоўнена $percent%';
  }

  @override
  String deviceStorageUsedOfTotal(String used, String total) {
    return '$used з $total выкарыстана';
  }

  @override
  String deviceStorageFree(String free) {
    return '$free вольна';
  }

  @override
  String get deviceStorageNearlyFull => 'Прылада амаль запоўнена — сінхранізуйце, каб вызваліць месца.';

  @override
  String get phoneMicOfflineFallbackMessage =>
      'Няма злучэння — запіс вядзецца лакальна. Транскрыпцыя адбудзецца, калі вы зноў будзеце ў сетцы.';

  @override
  String get dataEncryptedBanner =>
      'Вашы даныя па змаўчанні абаронены моцным шыфраваннем, і вы кантралюеце, як яны захоўваюцца і выкарыстоўваюцца.';

  @override
  String get sttModelAccuracy => 'Дакладнасць';

  @override
  String get whisperModelSizeBase => 'Базавая';

  @override
  String get cloudTranscription => 'Воблачная транскрыпцыя';

  @override
  String get sttProviderDeepgram => 'Deepgram';

  @override
  String get deleteOnDeviceModel => 'Выдаліць мадэль';

  @override
  String get deleteOnDeviceModelConfirm => 'Выдаліць гэту мадэль?';

  @override
  String get onDeviceModelDownloaded => 'Загружана';

  @override
  String get sttModelFaster => 'Хутчэй';

  @override
  String get sttFilterAuto => 'Аўта';

  @override
  String get sttModelHigher => 'Вышэй';

  @override
  String get whisperModelSizeLarge => 'Вялікая';

  @override
  String get sttModelLower => 'Ніжэй';

  @override
  String get whisperModelSizeMedium => 'Сярэдняя';

  @override
  String get onDeviceModelDeleted => 'Мадэль выдалена';

  @override
  String get onDeviceModelDownloadFailed => 'Не ўдалося загрузіць мадэль';

  @override
  String get onDeviceModelDownloadFailedDesc => 'Не ўдалося загрузіць мадэль Whisper. Паспрабуйце яшчэ раз.';

  @override
  String get onDeviceModelDownloadSuccess => 'Мадэль загружана';

  @override
  String get onDeviceModelDownloadSuccessDesc => 'Мадэль Whisper паспяхова загружана';

  @override
  String get onDeviceModelSize => 'Памер мадэлі';

  @override
  String get sttNone => 'Няма';

  @override
  String get onDeviceTranscription => 'Транскрыпцыя на прыладзе';

  @override
  String get onDeviceTranscriptionDesc => 'Транскрыпцыя апрацоўваецца лакальна на вашай прыладзе';

  @override
  String get sttModelSlower => 'Павольней';

  @override
  String get whisperModelSizeSmall => 'Малая';

  @override
  String get sttProviderSoniox => 'Soniox';

  @override
  String get speechToTextProvider => 'Пастаўшчык распазнавання маўлення';

  @override
  String get speechToTextProviderDesc => 'Выберыце сэрвіс для транскрыпцыі';

  @override
  String get sttProviderSpeechmatics => 'Speechmatics';

  @override
  String get sttModelSpeed => 'Хуткасць';

  @override
  String get whisperModelSizeTiny => 'Мініяцюрная';

  @override
  String get transcriptionLanguage => 'Мова транскрыпцыі';

  @override
  String get transcriptionLanguageDesc => 'Выберыце мову для транскрыпцыі маўлення';

  @override
  String get whisperModel => 'Мадэль Whisper';

  @override
  String get whisperModelDesc => 'Выберыце мадэль для транскрыпцыі на прыладзе';

  @override
  String get downgradeToFreemiumTitle => 'Перайсці на бясплатны план?';

  @override
  String get downgradeLimitationsHeading => 'Вы сутыкнецеся з такімі абмежаваннямі:';

  @override
  String get downgradeLimitBattery => 'У 7 разоў большы расход батарэі';

  @override
  String get downgradeLimitQuality => 'На 30% горшая якасць транскрыпцыі';

  @override
  String get downgradeLimitDelay => 'Затрымка 5–7 секунд';

  @override
  String get downgradeLimitSpeakers => 'Немагчыма распазнаць дыктараў';

  @override
  String get downgradeAnyway => 'Усё роўна перайсці';

  @override
  String get googleCalendarNotConnected => 'Google Calendar не падключаны';

  @override
  String get googleCalendarConnectPrompt => 'Падключыце Google Calendar, каб звязваць размовы з падзеямі календара.';

  @override
  String linkedToEvent(String title) {
    return 'Звязана з «$title»';
  }

  @override
  String get failedToLinkCalendarEvent => 'Не ўдалося звязаць падзею календара';

  @override
  String get thanksForYourFeedback => 'Дзякуй за ваш водгук!';

  @override
  String get copyMessage => 'Капіяваць паведамленне';

  @override
  String get searchSettings => 'Пошук у параметрах';

  @override
  String get errorLoadingAudio => 'Памылка загрузкі аўдыя';

  @override
  String get rayBanMetaMicPickerTitle => 'Выберыце мікрафон Ray-Ban Meta';

  @override
  String get rayBanMetaMicPickerDescription =>
      'Выберыце Bluetooth-мікрафон акуляраў. Музыка прыпыніцца, пакуль Omi яго выкарыстоўвае.';

  @override
  String get rayBanMetaMicPickerEmpty =>
      'Bluetooth-мікрафоны не знойдзены. Падключыце акуляры ў наладах iPhone і паўтарыце спробу.';

  @override
  String get rayBanMetaMicPickerLoadError =>
      'Не ўдалося загрузіць Bluetooth-мікрафоны. Праверце, ці ўключаны Bluetooth, і паўтарыце спробу.';

  @override
  String get rayBanMetaMicPickerConnectError =>
      'Не ўдалося падключыцца да гэтага мікрафона. Праверце, ці падключаны ён у наладах iPhone.';

  @override
  String get syncStatusTooOld => 'Занадта старое для сінхранізацыі — Omi не можа яго прыняць';

  @override
  String get planSheetChooseYourPlan => 'Выберыце план, які вам падыходзіць.';

  @override
  String get availableOnMacMobileWeb => 'Даступна на Mac, мабільным і ў вэбе';

  @override
  String get popularBadge => 'ПАПУЛЯРНЫ';

  @override
  String get worksOnDesktop => 'Працуе на камп\'ютары';

  @override
  String get noDesktopAccess => 'Не працуе на камп\'ютары';

  @override
  String annualBillingSummary(int months, String price) {
    return '$months мес. / $price';
  }

  @override
  String monthsFreeBadge(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count месяца бясплатна',
      many: '$count месяцаў бясплатна',
      few: '$count месяцы бясплатна',
      one: '$count месяц бясплатна',
    );
    return '$_temp0';
  }

  @override
  String get freemiumLimitsIntro =>
      'Omi бясплатны, але бясплатная версія мае абмежаванні, якія ўплываюць на ваш вопыт:';

  @override
  String get downgradeLimitDelayNotRealTime => 'Затрымка 5-7 секунд (не ў рэальным часе)';

  @override
  String get downgradeToFreemiumAction => 'Перайсці на бясплатны план';

  @override
  String get getFreeUnlimitedAccess => 'Атрымайце Omi Pro бясплатна';

  @override
  String get shareDataForTraining => 'Дзяліцца дадзенымі для навучання';

  @override
  String get yourRequestUnderReview => 'Ваш запыт разглядаецца';

  @override
  String get accountCutoverUpdateRequiredTitle => 'Требуется обновление';

  @override
  String get accountCutoverUpdateRequiredMessage =>
      'Установите последнее приложение Omi, чтобы продолжить после миграции аккаунта.';

  @override
  String get accountCutoverMigrationInProgressTitle => 'Идёт миграция';

  @override
  String get accountCutoverMigrationInProgressMessage =>
      'Ваш аккаунт мигрирует. Функции продукта приостановлены до завершения миграции.';

  @override
  String get accountCutoverMigrationRollbackMessage =>
      'Ваш аккаунт на обслуживании после отката миграции. Часть более новых данных может быть изолирована.';

  @override
  String get accountCutoverOpenStore => 'Открыть магазин';

  @override
  String chatScopeAbout(String title) {
    return 'Пра: $title';
  }

  @override
  String get askAboutThisConversation => 'Спытаць пра гэта';

  @override
  String get sendRawAudioToOmi => 'Адпраўляць неапрацаванае аўдыя ў Omi';

  @override
  String get sendRawAudioToOmiDescription =>
      'Калі выключыць гэту опцыю, копія аўдыя больш не будзе адпраўляцца ў рэальным часе разам з тэкстам ад вашага правайдара. Галасавыя пытанні і іншыя функцыі па-ранейшаму могуць адпраўляць аўдыя ў Omi.';

  @override
  String get findDevice => 'Знайсці';

  @override
  String get diagnosticsShareFailed => 'Не ўдалося падзяліцца дыягностыкай. Паспрабуйце яшчэ раз.';

  @override
  String get appDisabledTitle => 'Гэта праграма адключана, і яе нельга ўсталяваць.';

  @override
  String get appDisabledWebhookFailures => 'Яе endpoint не працаваў 72 гадзіны запар, таму дастаўка спынена.';

  @override
  String get appDisabledGeneric => 'Яе адключыла Omi.';

  @override
  String get appDisabledOwnerHint =>
      'Спачатку выправіце endpoint — паўторнае ўключэнне зноў правярае кожны наладжаны URL.';

  @override
  String get appReEnable => 'Уключыць зноў';

  @override
  String get appReEnableFailedTitle => 'Не ўдалося ўключыць зноў';

  @override
  String get appReEnableFailedBody => 'Не ўдалося паўторна ўключыць гэту праграму. Паспрабуйце яшчэ раз.';

  @override
  String appDisabledOn(String date) {
    return 'Адключана $date.';
  }

  @override
  String appDisabledLastError(String error) {
    return 'Апошняя памылка: $error.';
  }

  @override
  String get prerecordedTranscript => 'Папярэдне запісанае';

  @override
  String get pendantRecordingSyncBlocked =>
      'Pendant усё яшчэ запісвае, таму захаваны гук нельга перадаць. Націсніце кнопку Pendant, каб спыніць запіс, а потым сінхранізуйце зноў.';

  @override
  String get pendantFullSyncBlocked =>
      'Памяць Pendant запоўнена, і ён усё яшчэ ў рэжыме запісу, таму захаванае аўдыя нельга перадаць. Націсніце кнопку Pendant, каб спыніць запіс, а затым сінхранізуйце зноў.';

  @override
  String speechProfileOwnerTitle(String name) {
    return 'Галасавы профіль: $name';
  }

  @override
  String get play => 'Прайграць';

  @override
  String get redo => 'Перазапісаць';

  @override
  String get answerWithYourVoice => 'Адкажыце голасам:';

  @override
  String get speechProfileTopicLocation => 'Дзе вы жывяце?';

  @override
  String get speechProfileTopicWork => 'Кім вы працуеце?';

  @override
  String get speechProfileTopicGoal => 'Якая ваша доўгатэрміновая мэта?';

  @override
  String get transcriptionNoAudio => 'Транскрыпцыя не атрымлівае аўдыё';

  @override
  String get tapPlusToStartRecording => 'Націсніце кнопку запісу, каб пачаць запіс';

  @override
  String get chatBlockTask => 'Задача';

  @override
  String get chatBlockGoal => 'Мэта';

  @override
  String get chatBlockConversation => 'Размова';

  @override
  String get chatBlockMemory => 'Успамін';

  @override
  String get chatBlockPerson => 'Чалавек';

  @override
  String get chatBlockUndone => 'Адменена';

  @override
  String get chatBlockUndoFailed => 'Не ўдалося адмяніць гэтую змену';

  @override
  String get chatBlockQuestion => 'Пытанне';

  @override
  String get chatBlockOpenInGoals => 'Адкрыць у мэтах';

  @override
  String get chatBlockOpenConversation => 'Адкрыць размову';

  @override
  String get chatBlockOpenInMemories => 'Адкрыць ва ўспамінах';

  @override
  String get chatBlockUnavailable => 'Больш недаступна';

  @override
  String get chatBlockRecommendedNextSteps => 'Рэкамендаваныя наступныя крокі';

  @override
  String get couldNotLoadMemories => 'Не ўдалося загрузіць успаміны';

  @override
  String get couldNotLoadKnowledgeGraph => 'Не ўдалося загрузіць граф ведаў';

  @override
  String get speechToTextUnavailableDesc =>
      'Пераўтварэнне маўлення ў тэкст зараз недаступнае. Праверце падключэнне да інтэрнэту і налады распазнавання маўлення на прыладзе, затым паспрабуйце яшчэ раз.';

  @override
  String get speechProfileEnrollmentPrompt => 'Каб Omi ведаў, які голас ваш, гаварыце пра што заўгодна каля 5 секунд.';

  @override
  String get home => 'Галоўная';

  @override
  String get failedToUpdateBaselineStatus => 'Не атрымалася абнавіць гэты ўспамін. Паспрабуйце яшчэ раз.';

  @override
  String get unstarConversation => 'Зняць зорку з размовы';

  @override
  String get moreOptions => 'Дадатковыя параметры';

  @override
  String get filterByDate => 'Фільтр па даце';

  @override
  String get memoryGraph => 'Граф успамінаў';

  @override
  String voiceRecognitionStatus(String status) {
    String _temp0 = intl.Intl.selectLogic(
      status,
      {
        'ready': 'Голас гатовы да распазнавання',
        'saved_sample_awaiting_embedding': 'Узор захаваны, чакае апрацоўкі голасу',
        'not_learned': 'Голас не вывучаны',
        'other': 'Стан голасу невядомы',
      },
    );
    return '$_temp0';
  }

  @override
  String get tagSpeakerIncludingLaterSpeech => 'Таксама пазначыць пазнейшую мову гэтага спікера';

  @override
  String get updateSummaryWithNewNames => 'Абнавіць зводку з новымі імёнамі';

  @override
  String get syncStatusUnsupportedAudio => 'Не ўдалося прачытаць аўдыя — сінхранізацыя немагчымая';

  @override
  String chatStarterPrompt(String kind) {
    String _temp0 = intl.Intl.selectLogic(
      kind,
      {
        'capabilities': 'Што ты можаш зрабіць для мяне?',
        'goal': 'Дапамажы мне паставіць мэту',
        'activity': 'Падсумуй маю нядаўнюю дзейнасць',
        'improve': 'Як я магу палепшыцца?',
        'other': '',
      },
    );
    return '$_temp0';
  }

  @override
  String get nextWeek => 'На наступным тыдні';

  @override
  String get clearSearch => 'Ачысціць пошук';

  @override
  String get filterBySpeaker => 'Фільтр па суразмоўцы';

  @override
  String get notNow => 'Не зараз';

  @override
  String get discard => 'Адхіліць';

  @override
  String get keepEditing => 'Працягнуць рэдагаванне';

  @override
  String get discardChangesTitle => 'Адхіліць змены?';

  @override
  String get discardChangesMessage => 'Вашы незахаваныя змены будуць страчаны.';

  @override
  String get pause => 'Паўза';

  @override
  String deleteConversationsTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Выдаліць размовы ($count)?',
      one: 'Выдаліць 1 размову?',
    );
    return '$_temp0';
  }

  @override
  String get deleteConversationsMessage =>
      'Звязаныя задачы, аўдыязапісы і ўспаміны таксама выдаляюцца. Успаміны, якія вы напісалі ці змянілі, застануцца.';

  @override
  String conversationsDeletedCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Выдалена размоў: $count',
      one: '1 размова выдалена',
    );
    return '$_temp0';
  }

  @override
  String conversationsMovedCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Перамешчана размоў: $count',
      one: 'Перамешчана 1 размова',
    );
    return '$_temp0';
  }

  @override
  String get failedToMoveConversations => 'Не ўдалося перамясціць размовы';

  @override
  String discardedConversationTitle(String duration) {
    return 'Адкінута · $duration';
  }

  @override
  String get noConversationsHeroMessage =>
      'Тут з\'яўляюцца размовы, якія вы запісваеце. Націсніце кнопку запісу на галоўнай, каб запісаць першую.';

  @override
  String get conversationMap => 'Карта размоў';

  @override
  String conversationCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Размоў: $count',
      one: '1 размова',
    );
    return '$_temp0';
  }

  @override
  String taskCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Задач: $count',
      one: '1 задача',
    );
    return '$_temp0';
  }

  @override
  String get skipBack10Seconds => 'Назад на 10 секунд';

  @override
  String get skipForward10Seconds => 'Наперад на 10 секунд';

  @override
  String get failedToShareRecap => 'Не ўдалося падзяліцца зводкай';

  @override
  String get captureOfflineBuffering => 'Па-за сеткай, буферызацыя';

  @override
  String captureOfflineBufferingFor(int minutes) {
    return 'Па-за сеткай, буферызацыя · $minutes хв';
  }

  @override
  String get memoryDetailsTitle => 'Успамін';

  @override
  String get editMemoryTitle => 'Рэдагаваць успамін';

  @override
  String get newMemoryTitle => 'Новы ўспамін';

  @override
  String get memoryReadOnlyHint => 'Гэты ўспамін захоўваецца як гісторыя і не можа быць зменены.';

  @override
  String get openConversation => 'Адкрыць размову';

  @override
  String get memoryGraphTitle => 'Граф успамінаў';

  @override
  String get memoryReviewTitle => 'Што я даведаўся сёння';

  @override
  String get memoryReviewRight => 'Дакладна';

  @override
  String get memoryReviewWrong => 'Няправільна';

  @override
  String get memoryReviewFix => 'Выправіць';

  @override
  String get memoryReviewConfirmed => 'Пацверджана.';

  @override
  String get memoryReviewDropped => 'Выдалена з вашых успамінаў.';

  @override
  String get memoryReviewUpdated => 'Абноўлена.';

  @override
  String get memoryReviewSaveFailed => 'Не ўдалося захаваць, паспрабуйце яшчэ раз';

  @override
  String get indentTask => 'Павялічыць водступ';

  @override
  String get outdentTask => 'Паменшыць водступ';

  @override
  String get goalDeleted => 'Мэта выдалена';

  @override
  String get sharedTasksAcceptFailed => 'Не ўдалося прыняць гэтыя задачы. Магчыма, вы ўжо прынялі гэты доступ.';

  @override
  String get pausePlayback => 'Паўза';

  @override
  String get deleteSample => 'Выдаліць узор';

  @override
  String get deletePersonTitle => 'Выдаліць чалавека?';

  @override
  String get deletePersonLabel => 'Выдаліць чалавека';

  @override
  String get noPeopleYet => 'Пакуль няма людзей';

  @override
  String deleteTasksTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Выдаліць задачы: $count?',
      one: 'Выдаліць 1 задачу?',
    );
    return '$_temp0';
  }

  @override
  String tasksCountLabel(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Задач: $count',
      one: '1 задача',
    );
    return '$_temp0';
  }

  @override
  String homeUnresolvedTasks(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Нявыкананыя заданні: $count',
      one: 'У вас 1 нявыкананае заданне',
    );
    return '$_temp0';
  }

  @override
  String sharedTasksAdded(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Дададзена задач у ваш спіс: $count',
      one: 'Дададзена 1 задача ў ваш спіс',
    );
    return '$_temp0';
  }

  @override
  String sharedTasksAddButton(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Дадаць задачы: $count',
      one: 'Дадаць 1 задачу',
    );
    return '$_temp0';
  }

  @override
  String sharedTasksTitle(String name, int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'задачамі: $count',
      one: '1 задачай',
    );
    return '$name падзяліўся(-лася) $_temp0';
  }

  @override
  String exportedToPlatform(String platform) {
    return 'Экспартавана ў $platform';
  }

  @override
  String taskDueDate(String date) {
    return 'Тэрмін: $date';
  }

  @override
  String get linkEvent => 'Звязаць падзею';

  @override
  String get noCalendarEventsNearby => 'Каля гэтага часу падзей у календары не знойдзена.';

  @override
  String get suggestedEvent => 'Прапанавана';

  @override
  String get openInGoogleCalendar => 'Адкрыць у Google Календары';

  @override
  String get shareWithAttendees => 'Падзяліцца з удзельнікамі';

  @override
  String get unlinkCalendarEvent => 'Адвязаць падзею календара';

  @override
  String meetingNotesSubject(String title) {
    return 'Нататкі: $title';
  }

  @override
  String get previousResult => 'Папярэдні вынік';

  @override
  String get nextResult => 'Наступны вынік';

  @override
  String get playFromHere => 'Прайграць адсюль';

  @override
  String get shareConversationQuestion => 'Падзяліцца размовай?';

  @override
  String get conversationTasksEmptyMessage => 'Задачы з гэтай размовы з\'явяцца тут.';

  @override
  String get noPendingTasks => 'Няма невыкананых задач';

  @override
  String nCompleted(int count) {
    return 'Выканана: $count';
  }

  @override
  String get identifySpeaker => 'Вызначыць удзельніка';

  @override
  String get couldNotLoadCheckout => 'Не ўдалося загрузіць старонку аплаты. Праверце злучэнне і паспрабуйце яшчэ раз.';

  @override
  String get phoneFreeCallLimitReached =>
      'Месячны ліміт бясплатных званкоў вычарпаны. Ён абнавіцца ў наступным месяцы.';

  @override
  String get couldNotLoadImportHistory => 'Не ўдалося загрузіць гісторыю імпарту';

  @override
  String get phoneCallButton => 'Патэлефанаваць';

  @override
  String get searchContacts => 'Пошук кантактаў';

  @override
  String get phoneContactsAccessTitle => 'Дазволіць доступ да кантактаў';

  @override
  String get phoneSelectCountryTitle => 'Выберыце краіну';

  @override
  String get phoneNoVerifiedNumbersTitle => 'Няма пацверджаных нумароў';

  @override
  String get phoneNoVerifiedNumbersMessage => 'Пацвердзіце свой нумар, каб тэлефанаваць праз Omi.';

  @override
  String get phoneDeleteNumberFailed => 'Не ўдалося выдаліць гэты нумар';

  @override
  String get forgetDeviceConfirmTitle => 'Забыць прыладу?';

  @override
  String get forgetDeviceConfirmMessage => 'Omi перастане падключацца да гэтай прылады.';

  @override
  String get deviceForgottenMessage => 'Прылада забыта';

  @override
  String get unpairDeviceConfirmTitle => 'Разарваць спалучэнне з прыладай?';

  @override
  String get rollBack => 'Адкаціць';

  @override
  String dataRateKbps(String rate) {
    return '$rate кбіт/с';
  }

  @override
  String get diagnosticsExportTitle => 'Дыягностыка прылады Omi';

  @override
  String get diagnosticsFailBadge => 'Збой';

  @override
  String diagnosticsReconnectedIn(String duration) {
    return 'перападключана за $duration';
  }

  @override
  String timeCompactDays(int count) {
    return '$countд';
  }

  @override
  String durationAgo(String duration) {
    return '$duration таму';
  }

  @override
  String get sttLanguageFollowsPrimary => 'Ідзе за вашай асноўнай мовай';

  @override
  String get creatorPayouts => 'Выплаты стваральнікам';

  @override
  String get sttLanguageOverride => 'Змяніць';

  @override
  String get sttUsePrimaryLanguage => 'Выкарыстоўваць асноўную мову';

  @override
  String sttPrimaryLanguageUnsupported(String language, String fallback) {
    return 'Гэты пастаўшчык не падтрымлівае $language, таму выкарыстоўваецца $fallback.';
  }

  @override
  String deviceRamBelowMinimum(String ram) {
    return 'Выяўлена RAM: $ram ГБ. Рэкамендаваны мінімум: 4 ГБ.';
  }

  @override
  String olderIphoneModelDetected(String model) {
    return 'Выяўленая мадэль: $model (старэйшая за iPhone XS). Распазнаванне на прыладзе можа быць павольнейшым.';
  }

  @override
  String get copyLogs => 'Скапіраваць журналы';

  @override
  String get openProviderDocs => 'Адкрыць дакументацыю';

  @override
  String get getApiKey => 'Атрымаць ключ API';

  @override
  String get showApiKey => 'Паказаць ключ API';

  @override
  String get hideApiKey => 'Схаваць ключ API';

  @override
  String removeVocabularyWord(String word) {
    return 'Выдаліць $word';
  }

  @override
  String vocabularyWordCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count слоў',
      one: '1 слова',
    );
    return '$_temp0';
  }

  @override
  String phoneFreeCallsRemaining(int remaining, int limit) {
    return 'Засталося $remaining з $limit бясплатных званкоў у гэтым месяцы';
  }

  @override
  String phoneFreeCallsRemainingWithMax(int remaining, int limit, int minutes) {
    return 'Засталося $remaining з $limit бясплатных званкоў у гэтым месяцы · да $minutes хв кожны';
  }

  @override
  String get appCreators => 'Стваральнікі праграм';

  @override
  String get homeScreen => 'Галоўны экран';

  @override
  String get phoneCalls => 'Тэлефонныя выклікі';

  @override
  String get vadGate => 'VAD Gate';

  @override
  String get vadGateDescription => 'Прапускае ціхі гук перад расшыфроўкай, каб знізіць кошт.';

  @override
  String get flashCustomFirmware => 'Усталяваць уласную прашыўку';

  @override
  String get flashCustomFirmwareDescription => 'Усталёўвайце ўласныя зборкі прашыўкі';

  @override
  String get selectFirmwareZip => 'Выберыце ZIP-файл прашыўкі';

  @override
  String get customFirmwareWarning =>
      'Уласная прашыўка можа вывесці прыладу са строю. Пераканайцеся, што гэта сапраўдная зборка прашыўкі Omi, і не адключайце прыладу падчас абнаўлення.';

  @override
  String get firmwareFlashed => 'Прашыўка ўсталявана';

  @override
  String get deviceWillRestart => 'Прылада перазапусціцца.';

  @override
  String get exportFailedTryAgain => 'Не ўдалося экспартаваць. Паспрабуйце яшчэ раз.';

  @override
  String firmwareFlashTarget(String deviceName) {
    return 'Прылада: $deviceName';
  }

  @override
  String get keepSubscription => 'Захаваць падпіску';

  @override
  String get couldNotLoadPage => 'Не ўдалося загрузіць старонку. Праверце падключэнне і паспрабуйце яшчэ раз.';

  @override
  String leaveFlowStepOf(int current, int total) {
    return 'Крок $current з $total';
  }

  @override
  String get sharedTasksLinkExpired => 'Гэтыя агульныя задачы не знойдзены або спасылка састарэла.';

  @override
  String get sharedTasksUnknownSender => 'Нехта';

  @override
  String get allow => 'Дазволіць';

  @override
  String get permissionAllowed => 'Дазволена';

  @override
  String get permissionBlockedHint => 'Выключана ў Наладах. Дазвольце гэта там, каб карыстацца.';

  @override
  String get useDifferentAccount => 'Выкарыстаць іншы ўліковы запіс';

  @override
  String onboardingStepOf(int current, int total) {
    return 'Крок $current з $total';
  }

  @override
  String get onboardingCompleteMessage =>
      'Пакіньце Omi працаваць некалькі дзён. Вашы размовы, успаміны і справы пачнуць запаўняцца.';

  @override
  String get cantFindDeviceHint =>
      'Не можаце знайсці прыладу? Пераканайцеся, што яна ўключана і побач з тэлефонам, і пашукайце зноў.';

  @override
  String get scanAgain => 'Шукаць зноў';

  @override
  String get howToPair => 'Як спалучыць';

  @override
  String get contactSupportAction => 'Звязацца з падтрымкай';

  @override
  String deviceOfflineWakeHint(String deviceName) {
    return '$deviceName па-за сеткай. Націсніце яе кнопку, каб абудзіць, і паспрабуйце зноў.';
  }

  @override
  String batteryLevelSemantics(int level) {
    return 'Батарэя $level%';
  }

  @override
  String get updateOmiGlassFirmware => 'Абнавіць прашыўку OmiGlass';

  @override
  String get deviceConnecting => 'Падключэнне…';

  @override
  String get recordOptionsTip => 'Парада: націсніце стрэлку на кнопцы запісу, каб запісаць тэлефонны званок.';

  @override
  String get firmwareUpdateFailedTitle => 'Абнаўленне не ўдалося';

  @override
  String get firmwareUpdateFailedMessage =>
      'Абнаўленне не завяршылася. Прылада працуе на бягучай прашыўцы, ёю можна бяспечна карыстацца. Зарадзіце яе і трымайце побач з тэлефонам, потым паспрабуйце зноў.';

  @override
  String get firmwareDownloadFailedMessage =>
      'Не ўдалося спампаваць абнаўленне, прылада не змянілася. Праверце падключэнне да інтэрнэту і паспрабуйце зноў.';

  @override
  String get firmwareBatteryUnavailable =>
      'Узровень зараду батарэі пакуль недаступны. Пачакайце крыху і падключыце прыладу зноў, калі нічога не зменіцца.';

  @override
  String firmwareBatteryTooLow(int level) {
    return 'Зарад батарэі $level%. Зарадзіце прыладу хаця б да 30% перад абнаўленнем.';
  }

  @override
  String get startUpdate => 'Пачаць абнаўленне';

  @override
  String get otaNotSupported => 'Гэтую прашыўку нельга абнавіць праз Wi-Fi.';

  @override
  String otaConnectFailed(String deviceName) {
    return 'Не ўдалося падключыцца да $deviceName. Трымайце прыладу ўключанай і побач, потым паспрабуйце зноў.';
  }

  @override
  String get otaUpdateUnavailable => 'Гэтае абнаўленне зараз недаступнае. Паспрабуйце пазней.';

  @override
  String get otaStarting => 'Пачатак абнаўлення…';

  @override
  String get otaStartFailed => 'Не ўдалося пачаць абнаўленне. Праверце назву і пароль Wi-Fi, потым паспрабуйце зноў.';

  @override
  String otaRebooting(String deviceName) {
    return '$deviceName перазапускаецца з новай прашыўкай.';
  }

  @override
  String get otaUpdateCancelled => 'Абнаўленне скасавана';

  @override
  String get cancelUpdate => 'Скасаваць абнаўленне';

  @override
  String get otaKeepNearby => 'Падчас абнаўлення трымайце прыладу ўключанай і побач і не закрывайце праграму.';

  @override
  String get otaWifiConnecting => 'Падключэнне да Wi-Fi…';

  @override
  String get otaWifiConnected => 'Падключана да Wi-Fi';

  @override
  String get otaWifiFailed => 'Не ўдалося падключыцца да Wi-Fi. Праверце назву сеткі і пароль.';

  @override
  String get otaDownloadFailed => 'Не ўдалося спампаваць прашыўку. Праверце падключэнне Wi-Fi і паспрабуйце зноў.';

  @override
  String get otaInstallFailed => 'Усталяванне не ўдалося. Прылада працуе на бягучай прашыўцы.';

  @override
  String otaUpdatedMessage(String deviceName) {
    return '$deviceName абноўлена і перазапусціцца сама.';
  }

  @override
  String get showPassword => 'Паказаць пароль';

  @override
  String get hidePassword => 'Схаваць пароль';

  @override
  String get appNotFoundOrRemoved => 'Гэта праграма больш недаступная';

  @override
  String get startupFailedTitle => 'Не ўдалося запусціць Omi';

  @override
  String get startupFailedMessage =>
      'Падчас запуску Omi нешта пайшло не так. Праверце злучэнне і паспрабуйце яшчэ раз.';

  @override
  String get startupFailedConfigMessage =>
      'У гэтай зборцы Omi ёсць праблема з канфігурацыяй. Гэта не праблема з вашай прыладай. Звярніцеся ў падтрымку і дадайце дадзеныя ніжэй.';

  @override
  String get discardRecordingTitle => 'Адхіліць запіс?';

  @override
  String get discardRecordingMessage => 'Ваш узор голасу яшчэ не захаваны. Калі вы выйдзеце зараз, ён будзе адхілены.';

  @override
  String get keepRecording => 'Працягнуць запіс';

  @override
  String get view => 'Прагляд';

  @override
  String appDataAccessTitle(String appName) {
    return 'Дазволіць доступ $appName?';
  }

  @override
  String appDataAccessMessage(String appName) {
    return '$appName атрымае вашы размовы, успаміны і запісы на сервер свайго распрацоўшчыка. Omi не адказвае за тое, як там выкарыстоўваюцца гэтыя даныя.';
  }

  @override
  String appDisabledNamed(String appName) {
    return '$appName адключана';
  }

  @override
  String appRatingCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Ацэнак: $count',
      one: '1 ацэнка',
    );
    return '$_temp0';
  }

  @override
  String previewImageLabel(int index, int total) {
    return 'Здымак экрана $index з $total';
  }

  @override
  String chatWithApp(String appName) {
    return 'Чат з $appName';
  }

  @override
  String appSettingsLabel(String appName) {
    return 'Налады $appName';
  }

  @override
  String get appOptions => 'Параметры праграмы';

  @override
  String get cancelSubscriptionKeepAccessMessage => 'Доступ захаваецца да канца бягучага разліковага перыяду.';

  @override
  String get chatSendMessage => 'Адправіць паведамленне';

  @override
  String get chatAddAttachment => 'Дадаць укладанне';

  @override
  String get removeAttachment => 'Выдаліць укладанне';

  @override
  String get chatRemoveSelectedText => 'Выдаліць цытату';

  @override
  String get chatOfflineHint => 'Вы па-за сеткай. Падключыцеся, каб адпраўляць паведамленні.';

  @override
  String get chatReplyFailed => 'Omi не змог адказаць. Праверце злучэнне і паспрабуйце яшчэ раз.';

  @override
  String disableAppNamed(String appName) {
    return 'Адключыць $appName';
  }

  @override
  String get whatWentWrong => 'Што пайшло не так?';

  @override
  String get selectAReason => 'Выберыце прычыну';

  @override
  String get submit => 'Адправіць';

  @override
  String get feedbackReasonTooVerbose => 'Занадта шматслоўна';

  @override
  String get feedbackReasonIncorrect => 'Памылкова або выдумана';

  @override
  String get feedbackReasonNotHelpful => 'Бескарысна або недарэчна';

  @override
  String get feedbackReasonIgnoredInstructions => 'Не выканаў інструкцыі';

  @override
  String get additionalFeedbackOptional => 'Дадатковы водгук (неабавязкова)';

  @override
  String get helpful => 'Карысна';

  @override
  String daySummaryForDate(String date) {
    return 'Вынікі дня · $date';
  }

  @override
  String get chatStarterYesterday => 'Што я рабіў учора?';

  @override
  String get chatStarterDoDifferently => 'Што я магу зрабіць інакш сёння?';

  @override
  String get chatStarterTeachMe => 'Можаш навучыць мяне чамусьці новаму?';

  @override
  String get thinking => 'Думаю';

  @override
  String get couldNotLoadWhatsNew => 'Не ўдалося загрузіць навінкі';

  @override
  String get githubRepositoryUrl => 'URL рэпазіторыя GitHub';

  @override
  String get githubRepositoryUrlHint => 'Спасылка на рэпазіторый зыходнага кода праграмы';

  @override
  String get triggerEvents => 'Падзеі запуску';

  @override
  String get noAppsInCategoryYet => 'У гэтай катэгорыі пакуль няма праграм';

  @override
  String get scopes => 'Вобласці доступу';

  @override
  String get aiAppGeneratorBannerTitle => 'Стварыце праграму з ШІ адным дотыкам';

  @override
  String get refreshManifest => 'Абнавіць маніфест';

  @override
  String versionLabel(String version) {
    return 'Версія $version';
  }

  @override
  String appUsersCount(int count) {
    return '$count+ карыстальнікаў';
  }

  @override
  String get discovery => 'Адкрыццё';

  @override
  String get chatBlockShowMore => 'Паказаць больш';

  @override
  String get chatBlockShowLess => 'Паказаць менш';

  @override
  String get triggerEvent => 'Падзея запуску';

  @override
  String get webhookUrl => 'URL вэбхука';

  @override
  String get appHomeUrl => 'URL галоўнай старонкі праграмы';

  @override
  String get authUrl => 'URL аўтэнтыфікацыі';

  @override
  String get setupCompletedUrl => 'URL завяршэння наладжвання';

  @override
  String get chatToolsManifestUrl => 'URL маніфеста інструментаў чата';

  @override
  String get invalidWebhookUrlError => 'Увядзіце сапраўдны URL вэбхука';

  @override
  String get githubRepositoryUrlRequired => 'Патрэбны URL рэпазіторыя GitHub';

  @override
  String get removeScreenshot => 'Выдаліць здымак экрана';

  @override
  String get addScreenshot => 'Дадаць здымак экрана';

  @override
  String get aiGenRegenerateIcon => 'Згенераваць значок нанова';

  @override
  String categoryAppCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Дадаткаў: $count',
      one: '1 дадатак',
    );
    return '$_temp0';
  }

  @override
  String get generateDescription => 'Стварыць апісанне';

  @override
  String get selectImageFileTitle => 'Абраць файл выявы';

  @override
  String get selectThumbnailImageTitle => 'Абраць мініяцюру';

  @override
  String get appIdNotFoundError => 'ID прыбора не знойдзены';

  @override
  String get manifestRefreshedSuccess => 'Маніфест паспяхова абноўлены';

  @override
  String get manifestRefreshFailed => 'Не ўдалося абнавіць маніфест';

  @override
  String get captureRecordingsSheetTitle => 'Запісы гэтай размовы';

  @override
  String get captureRecordingSeparate => 'Аддзяліць…';

  @override
  String get captureRecordingSeparateTitle => 'Аддзяліць гэты запіс?';

  @override
  String captureRecordingSeparateMessage(String recording) {
    return '$recording будзе паказвацца як асобная размова і больш не будзе аб\'ядноўвацца з гэтай падзеяй.';
  }

  @override
  String get captureRecordingSeparateConfirm => 'Аддзяліць';

  @override
  String get captureRecordingSeparateFailed => 'Не ўдалося аддзяліць. Паспрабуйце яшчэ раз.';

  @override
  String get captureRecordingOpenFailed => 'Не ўдалося адкрыць гэты запіс.';

  @override
  String get captureRecordingViewing => 'Вы праглядаеце гэты запіс';

  @override
  String captureRecordedBy(String devices) {
    return 'Запісана: $devices';
  }

  @override
  String get captureSourceDesktop => 'Камп\'ютар';

  @override
  String get renameConversation => 'Перайменаваць';

  @override
  String captureRecordingsCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Запісаў: $count',
      one: '1 запіс',
    );
    return '$_temp0';
  }

  @override
  String get captureSourcePendant => 'Кулон';

  @override
  String get conversationDeveloperTools => 'Інструменты распрацоўшчыка ў размовах';

  @override
  String get conversationDeveloperToolsDescription =>
      'Паказваць «Скапіраваць ID размовы» і «Праверыць промпт» у меню размовы';

  @override
  String participantsSummary(String name, int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'яшчэ $count',
      many: 'яшчэ $count',
      few: 'яшчэ $count',
      one: 'яшчэ 1',
    );
    return '$name + $_temp0';
  }

  @override
  String get recordingAndTranscription => 'Запіс і транскрыпцыя';

  @override
  String get notificationsAndDisplay => 'Паведамленні і адлюстраванне';

  @override
  String get helpAndAbout => 'Дапамога і пра праграму';

  @override
  String get speakerTagPromptTitle => 'Дапамажыце Omi распазнаваць галасы';

  @override
  String get speakerTagPromptIsThisYou => 'Гэта былі вы?';

  @override
  String speakerTagPromptIsThisPerson(String name) {
    return 'Гэта $name?';
  }

  @override
  String get speakerTagPromptWhoIsThis => 'Хто гэта?';

  @override
  String get speakerTagPromptThatsMe => 'Гэта я';

  @override
  String get speakerTagPromptNotMe => 'Не я';

  @override
  String get speakerTagPromptSomeoneNew => 'Хтосьці новы';

  @override
  String get speakerTagPromptDontKnow => 'Незнаёмы чалавек';

  @override
  String get speakerTagPromptNotSure => 'Не ўпэўнены';

  @override
  String get speakerTagPromptPlayClip => 'Прайграць фрагмент';

  @override
  String get speakerTagPromptSaveVoicesTitle => 'Запамінаць галасы людзей, якіх вы назвалі';

  @override
  String get speakerTagPromptSaveVoicesBody =>
      'Omi захоўвае кароткі ўзор голасу, каб пазнаць іх наступным разам. Гэта можна змяніць у любы час у Наладах.';

  @override
  String get speakerTagPromptThanks => 'Дзякуй! Omi будзе лепш распазнаваць галасы.';

  @override
  String get speakerTagPromptNameHint => 'Імя';

  @override
  String get speakerTagPromptClipUnavailable => 'Не ўдалося прайграць гэты фрагмент';

  @override
  String get speakerTagPromptAnswerFailed => 'Не ўдалося захаваць. Паспрабуйце яшчэ раз.';

  @override
  String get voiceSettingsAskToTag => 'Прасіць мяне пазначаць галасы';

  @override
  String get voiceSettingsAskToTagSubtitle => 'Час ад часу Omi пытаецца, хто гаварыў у вашых нядаўніх размовах';

  @override
  String get voiceSettingsSaveOthersSubtitle =>
      'Калі вы называеце кагосьці, Omi захоўвае кароткі ўзор голасу, каб пазнаць яго наступным разам';

  @override
  String get leaveBlank => 'Пакіньце пустым';

  @override
  String get mcpOAuthSetup =>
      'На claude.ai дадайце карыстальніцкі каннектар і ўстаўце URL сервера. Калі Claude запытае пашыраны OAuth Client ID, выкарыстайце значэнне ніжэй і пакіньце сакрэт пустым — ніколі не выкарыстоўвайце свой ключ MCP API як сакрэт OAuth.';

  @override
  String get claudeCode => 'Claude Code';

  @override
  String get addToClaudeCodeConfig => 'Дадайце да ~/.claude.json';

  @override
  String get claudeDesktopConnectorSetup =>
      'На Claude Desktop → Settings → Connectors дадайце карыстальніцкі каннектар і ўстаўце URL сервера. Калі Claude запытае пашыраны OAuth Client ID, выкарыстайце значэнне ніжэй і пакіньце сакрэт пустым — ніколі не выкарыстоўвайце свой ключ MCP API як сакрэт OAuth.';

  @override
  String get transcriptionUnavailableRecordingContinues =>
      'Транскрыпцыя недаступная, запіс працягваецца на прыладзе і будзе апрацаваны пазней';

  @override
  String transcriptionsPendingFraction(int pending, int total) {
    return 'Транскрыпцый у чаканні $pending/$total';
  }

  @override
  String get captureSourceCall => 'Званок';

  @override
  String get captureSourcePhoneMic => 'Мікрафон тэлефона';

  @override
  String captureStatusWithSource(String status, String source) {
    return '$status · $source';
  }

  @override
  String get resume => 'Працягнуць';

  @override
  String get finish => 'Завяршыць';

  @override
  String get pendantPausedResumesWhenYouFinish => 'Кулон на паўзе · працягне пасля завяршэння';

  @override
  String get pendantIsListeningTitle => 'Ваш кулон слухае';

  @override
  String get oneSourceAtATime => 'Omi запісвае толькі з адной крыніцы за раз.';

  @override
  String get recordWithPhoneInstead => 'Запісаць тэлефонам замест кулона';

  @override
  String get pendantPausesUntilYouFinish => 'Кулон на паўзе да завяршэння запісу';

  @override
  String get pendantPausesDuringCall => 'Кулон на паўзе падчас званка';

  @override
  String get keepUsingPendant => 'Працягнуць з кулонам';

  @override
  String get recordWith => 'Запісаць праз';

  @override
  String get moreWaysToRecord => 'Іншыя спосабы запісу';

  @override
  String get openCall => 'Адкрыць званок';

  @override
  String get captureRecoveryBannerTitle => 'Omi не перадае гук';

  @override
  String get phoneRecordingBlockedByPendantBatch => 'Спыніце Transcribe Later на падвесцы перад запісам на тэлефоне.';

  @override
  String get captureNotTranscribing => 'Няма транскрыпцыі';

  @override
  String get captureAudioSavedTranscribesLater => 'Аўдыя захавана, транскрыпцыя пазней';

  @override
  String get captureBannerTryReconnect => 'Спробаваць падключыць зноў';

  @override
  String get captureBannerRetrySync => 'Паўтарыць сінхранізацыю';

  @override
  String get captureWedgeBleExplanation =>
      'Спынілася Bluetooth-злучэнне з вашым Omi, таму гук не трапляе ў праграму. Omi працягвае запіс на прыладзе і сінхранізуецца, калі злучэнне адновіцца. Паўтор спрабыў зноў падлучыць злучэнне; калі гэта працягвае не працаваць, праверце прыладу ў Налады > Прылада.';

  @override
  String get captureConnecting => 'Злучэнне…';

  @override
  String get captureNoAudioDetail => 'Кулон падлучаны, але гук не паступае на ваш тэлефон';

  @override
  String get captureIngressNeedsReconnect => 'Аўдыё не даходзіць да праграмы — перападлучыце Omi';

  @override
  String get captureIngressNeedsReconnectExplanation =>
      'Праграма больш не прымае аўдыё з прылады Omi і не змагла аднавіць сувязь аўтаматычна. Адлучыце і зноў падлучыце прыладу — у наладах прылады або выключыўшы і ўключыўшы яе. Аўдыё, якое захавана на прыладзе, сінхранізуецца пазней.';

  @override
  String get captureStillRecording => 'Запіс працягваецца';

  @override
  String get captureMicInUseElsewhere => 'Мікрафон заняты іншай праграмай';

  @override
  String get captureMicInterruptedDetail =>
      'Званок або іншая праграма заняла мікрафон, таму Omi зараз не чуе. Omi адновіць запіс сам, калі мікрафон вызваліцца. Усё, што запісана да гэтага, захавана.';

  @override
  String get captureCustomSttUnreachableDetail =>
      'Ваш уласны сэрвіс распазнавання маўлення недаступны. Omi захоўвае аўдыя на гэтым тэлефоне і адправіць яго, калі сэрвіс вернецца. Нічога не страціцца.';

  @override
  String get captureStarting => 'Запуск…';

  @override
  String get capturePhoneStorageFull => 'Памяць тэлефона запоўнена';

  @override
  String get captureStorageAlmostFull => 'Памяць амаль запоўнена';

  @override
  String participantsSummaryUncounted(String name) {
    return '$name і іншыя';
  }

  @override
  String get deviceOnboardingVoiceReplyTitle => 'Слухайце адказы Omi';

  @override
  String get deviceOnboardingVoiceReplySample => 'Гатова. Ваша наступная сустрэча пачнецца праз дваццаць хвілін.';

  @override
  String get deviceOnboardingAllSetTitle => 'Усё гатова';

  @override
  String get deviceOnboardingAllSetSubtitle => 'Націсніце на радок, каб праглядзець або змяніць яго.';

  @override
  String get deviceOnboardingAllSetSinglePressBadge => '1×';

  @override
  String get deviceOnboardingAllSetDoublePressBadge => '2×';

  @override
  String get deviceOnboardingVoiceReplySubtitle =>
      'Калі вы пытаецеся з дапамогай кнопкі, Omi можа прачытаць свой адказ услых.';

  @override
  String get deviceOnboardingVoiceReplyPreviewIdle => 'Слухайце свой апошні адказ';

  @override
  String get deviceOnboardingVoiceReplyPreviewPlaying => 'Прайграванне вашага апошняга адказу...';

  @override
  String deviceOnboardingVoiceReplyPreviewThroughDevice(String device) {
    return 'Праз $device';
  }

  @override
  String get deviceOnboardingVoiceReplyPreviewThroughPhoneSpeaker => 'Праз дынамік тэлефона';

  @override
  String get deviceOnboardingVoiceReplyPreviewThroughCurrentOutput => 'Праз бягучы гукавы выхад';

  @override
  String get deviceOnboardingVoiceReplyOffDescription => 'Адказы застаюцца на экране. Нічога не гавораць.';

  @override
  String get deviceOnboardingVoiceReplyHeadphonesDescription =>
      'Прыватны. Размаўляе толькі праз AirPods, Bluetooth або праз правадныя навушнікі.';

  @override
  String get deviceOnboardingVoiceReplyAlwaysDescription =>
      'Выкарыстоўвае дынамік тэлефона, калі навушнікі не падключаны.';

  @override
  String get deviceOnboardingVoiceReplyStatusOff => 'Omi будзе маўчаць. Адказы па-ранейшаму з\'яўляюцца ў праграме.';

  @override
  String deviceOnboardingVoiceReplyStatusHeadphonesConnected(String device) {
    return '$device падлучаны. Тут будзе гаварыць Omi.';
  }

  @override
  String get deviceOnboardingVoiceReplyStatusHeadphonesDisconnected =>
      'Навушнікі не падключаны. Omi маўчыць, пакуль вы не падключыце некаторыя.';

  @override
  String deviceOnboardingVoiceReplyStatusAlwaysHeadphones(String device) {
    return 'Гуляе праз $device.';
  }

  @override
  String get deviceOnboardingVoiceReplyStatusAlwaysSpeaker => 'Прайграванне ўслых праз дынамік тэлефона.';

  @override
  String deviceOnboardingVoiceReplySettingsHint(String settings, String voiceResponse) {
    return 'Вы можаце змяніць гэта ў любы час у $settings › $voiceResponse';
  }

  @override
  String deviceOnboardingAllSetReplayHint(String settings, String deviceSettings, String deviceTutorial) {
    return 'Паўтарыце гэты тур у любы час у $settings › $deviceSettings › $deviceTutorial';
  }

  @override
  String get deviceOnboardingVoiceReplyGenericHeadphones => 'Навушнікі';

  @override
  String get usageListened => 'Listened';

  @override
  String get usageWordsHeard => 'Words heard';

  @override
  String get usageTasksNotes => 'Tasks & notes';

  @override
  String get usagePeakHour => 'Peak hour';

  @override
  String get usageBestDay => 'Best day';

  @override
  String get usageBestMonth => 'Best month';

  @override
  String get usageBestYear => 'Best year';

  @override
  String get usageMinutes => 'хвіліны';

  @override
  String get usageWords => 'Words';

  @override
  String get usageTasks => 'Задачы';

  @override
  String get usageMonth => 'Гэты месяц';

  @override
  String get usageYear => 'Гэты год';

  @override
  String get usageAll => 'Ўсё час';

  @override
  String get usageNow => 'now';

  @override
  String get usageChatThisMonth => 'Chat this month';

  @override
  String get appearance => 'Выгляд';

  @override
  String get appearanceSystem => 'Сістэма';

  @override
  String get appearanceLight => 'Светлы';

  @override
  String get appearanceDark => 'Цёмны';

  @override
  String get chatDiscardRecording => 'Адхіліць';

  @override
  String get voiceQuestionNoSpeech => 'Не ўдалося распазнаць — паспрабуйце яшчэ раз';

  @override
  String get siriIndexSetting => 'Use Omi with Siri & Apple Intelligence';

  @override
  String get siriIndexSettingDescription =>
      'Allow Siri to find your conversations, memories, and tasks on this device. Turning this off removes them from Apple search.';

  @override
  String get sendToSupport => 'Send to support';

  @override
  String get deviceDiagnosticsUploadDescription =>
      'Review the diagnostics JSON below. It includes your device identifier, connection history, battery readings, firmware diagnostics, and BLE events. No audio or transcripts are included.';

  @override
  String get deviceDiagnosticsTicket => 'Support ticket code';

  @override
  String get deviceDiagnosticsUploadFailed => 'Could not send diagnostics to support. Please try again.';

  @override
  String get feedbackGiveFeedback => 'Give feedback';

  @override
  String get feedbackAllGood => 'All good';

  @override
  String get feedbackChatWithUs => 'More detail? Chat with us';

  @override
  String get feedbackReasonSummaryInaccurate => 'Inaccurate';

  @override
  String get feedbackReasonSummaryIncomplete => 'Incomplete';

  @override
  String get feedbackReasonSummaryIrrelevant => 'Not relevant';

  @override
  String get feedbackReasonSummaryWrongContext => 'Wrong context';

  @override
  String get feedbackReasonSummaryOther => 'Something else';

  @override
  String get feedbackReasonRecordingMissingAudio => 'Missing audio';

  @override
  String get feedbackReasonRecordingPoorTranscription => 'Poor transcription';

  @override
  String get feedbackReasonRecordingWrongSpeaker => 'Wrong speaker';

  @override
  String get feedbackReasonRecordingDelayedOrStuck => 'Delayed or stuck';

  @override
  String get feedbackReasonRecordingFragmentedOrDuplicated => 'Fragmented or duplicated';

  @override
  String get feedbackReasonRecordingOther => 'Something else';

  @override
  String get searchPeople => 'Пошук людзей';

  @override
  String addQueryAsNewPerson(String query) {
    return 'Дадаць «$query» як новага чалавека';
  }

  @override
  String showAllPeople(int count) {
    return 'Паказаць усіх людзей ($count)';
  }

  @override
  String chatGreeting(String name) {
    return 'Прывітанне, $name, пытайся пра што заўгодна';
  }

  @override
  String get activity => 'Актыўнасць';

  @override
  String get places => 'Месцы';

  @override
  String get recaps => 'Зводкі';

  @override
  String get recent => 'Нядаўнія';

  @override
  String get searchPartialFailure => 'Не ўдалося загрузіць некаторыя вынікі';

  @override
  String get peopleSearchPlaceholder => 'Пошук людзей';

  @override
  String get peopleNotHeardYet => 'Пакуль не чутыя';

  @override
  String get peopleRecent => 'Нядаўнія';

  @override
  String get deletePeopleMessage =>
      'Гэта выдаліць узоры іх голасу, і гэта нельга скасаваць. Іх рэплікі ў мінулых размовах стануць безыменнымі гаворцамі.';

  @override
  String get personTalkTime => 'Час размовы';

  @override
  String get personLastHeard => 'Апошні раз чутны';

  @override
  String deletePeopleTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Выдаліць людзей: $count?',
      one: 'Выдаліць 1 чалавека?',
    );
    return '$_temp0';
  }

  @override
  String get peopleFilterNeedsVoice => 'Патрэбны голас';

  @override
  String peopleCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Людзей: $count',
      one: '1 чалавек',
    );
    return '$_temp0';
  }

  @override
  String get noMatchingPeople => 'Няма адпаведных людзей';

  @override
  String get deselectAll => 'Зняць выбар з усіх';

  @override
  String get voiceRecognitionSettings => 'Распазнаванне голасу';

  @override
  String get greetingMorning => 'Добрай раніцы';

  @override
  String get greetingAfternoon => 'Добры дзень';

  @override
  String get greetingEvening => 'Добры вечар';

  @override
  String greetingWithName(String greeting, String name) {
    return '$greeting, $name';
  }

  @override
  String get whatDoYouWantToKnow => 'Што вы хочаце даведацца?';

  @override
  String get askSuggestDecide => 'Што я вырашыў сёння?';

  @override
  String get askSuggestOwe => 'Што я яшчэ павінен людзям?';

  @override
  String get askSuggestNotice => 'Што заўважыў Omi?';

  @override
  String get pastChats => 'Мінулыя чаты';

  @override
  String get newChat => 'Новы чат';

  @override
  String get startFresh => 'Пачаць нанова';

  @override
  String get noPastChats => 'Вашы чаты з Omi з\'явяцца тут.';

  @override
  String get deleteChatQuestion => 'Выдаліць гэты чат?';

  @override
  String get deleteChatMessage => 'Ён знікне з мінулых чатаў назаўсёды.';

  @override
  String get deleteChat => 'Выдаліць чат';

  @override
  String get appsAskWith => 'Пытайцеся ў Omi з';

  @override
  String conversationsTodayCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count размоў сёння.',
      one: '1 размова сёння.',
      zero: 'Сёння размоў няма.',
    );
    return '$_temp0';
  }

  @override
  String get meetingScreenshotsTitle => 'Што было на экране';

  @override
  String get meetingScreenshotFallbackCaption => 'Здымак экрана з гэтай сустрэчы';

  @override
  String get deleteMeetingScreenshotTitle => 'Выдаліць здымак экрана?';

  @override
  String get deleteMeetingScreenshotMessage =>
      'Здымак экрана будзе выдалены з нататкі гэтай сустрэчы. Гэта нельга адрабіць.';

  @override
  String get conversationSummaryFailed => 'Не ўдалося стварыць зводку';

  @override
  String get reconnectionsRecent => 'Перазлучэнні (апошнія 7 дзён)';

  @override
  String get failedConnections => 'Няўдалыя злучэнні';

  @override
  String get failedConnectionsRecent => 'Няўдалыя злучэнні (апошнія 7 дзён)';

  @override
  String diagnosticsCountSincePairing(int count) {
    return '$count з моманту спарвання';
  }

  @override
  String get peopleFilterLowConfidence => 'Нізкая ўпэўненасць';

  @override
  String get peopleFilterPinned => 'Замацаваныя';

  @override
  String peoplePinnedCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Замацавана: $count',
      one: 'Замацавана: 1',
    );
    return '$_temp0';
  }

  @override
  String get confidenceConfirmed => 'Пацверджана';

  @override
  String get confidenceLikely => 'Верагодна';

  @override
  String get confidenceUnverified => 'Не праверана';

  @override
  String confidenceMeterLabel(String level) {
    return 'Упэўненасць: $level';
  }

  @override
  String confidenceReasonLabeled(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Вы назвалі разоў: $count',
      one: 'Вы назвалі адзін раз',
    );
    return '$_temp0';
  }

  @override
  String confidenceReasonPicked(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Абрана ў падказках: $count',
      one: 'Абрана ў 1 падказцы',
    );
    return '$_temp0';
  }

  @override
  String confidenceReasonAutoConfirmed(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Вы пацвердзілі аўтаматычных пазнак: $count',
      one: 'Вы пацвердзілі 1 аўтаматычную пазнаку',
    );
    return '$_temp0';
  }

  @override
  String get confidenceReasonAutoOnly => 'Пазначана аўтаматычна, яшчэ не пацверджана';

  @override
  String get confidenceReasonNeverConfirmed => 'Без пацвярджэння';

  @override
  String get confidenceReasonCorrected => 'Вы выправілі супадзенне';

  @override
  String get confidenceReasonVoiceReady => 'голас захаваны';

  @override
  String get confidenceReasonNeedsVoice => 'голасавага ўзору пакуль няма';

  @override
  String get confidenceReasonNotHeard => 'пакуль не чуваць';

  @override
  String get confidenceSheetTitle => 'Упэўненасць';

  @override
  String confidenceSummaryConfirmed(String name) {
    return 'Omi распазнае голас $name, і вы гэта пацвердзілі.';
  }

  @override
  String confidenceSummaryLikely(String name) {
    return 'Omi звычайна распазнае голас $name, але вы пацвердзілі гэта толькі некалькі разоў.';
  }

  @override
  String confidenceSummaryUnverified(String name) {
    return 'Вы яшчэ не пазначылі і не пацвердзілі $name, таму Omi не ўпэўнены, што ведае яго голас.';
  }

  @override
  String get confidenceEvidenceHeader => 'Доказы';

  @override
  String evidenceManualLabels(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Вы назвалі ў размовах: $count',
      one: 'Вы назвалі ў 1 размове',
    );
    return '$_temp0';
  }

  @override
  String evidenceCardConfirms(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '«Так» у падказках: $count',
      one: '«Так» у 1 падказцы',
    );
    return '$_temp0';
  }

  @override
  String evidenceCardPicks(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Абрана ў падказках: $count',
      one: 'Абрана ў 1 падказцы',
    );
    return '$_temp0';
  }

  @override
  String evidenceAutoConfirmed(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Вы пацвердзілі аўтаматычных пазнак: $count',
      one: 'Вы пацвердзілі 1 аўтаматычную пазнаку',
    );
    return '$_temp0';
  }

  @override
  String evidenceAutoCorrected(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Вы перанеслі аўтаматычных пазнак да іншых людзей: $count',
      one: 'Вы перанеслі 1 аўтаматычную пазнаку да іншага чалавека',
    );
    return '$_temp0';
  }

  @override
  String evidenceAutoUnconfirmed(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Аўтаматычных пазнак яшчэ не пацверджана: $count',
      one: '1 аўтаматычная пазнака яшчэ не пацверджана',
    );
    return '$_temp0';
  }

  @override
  String get evidenceVoiceReady => 'Узор голасу гатовы';

  @override
  String get evidenceNoVoice => 'Узору голасу пакуль няма';

  @override
  String get evidenceNotHeard => 'Яшчэ не было ў размовах';

  @override
  String get evidenceNothing => 'Вы яшчэ не называлі і не пацвярджалі';

  @override
  String get effectCountsALot => 'Вельмі дапамагае';

  @override
  String get effectCounts => 'Дапамагае';

  @override
  String get effectCountsALittle => 'Крыху дапамагае';

  @override
  String get effectBarelyCounts => 'Амаль не дапамагае';

  @override
  String get effectCountsAgainst => 'Шкодзіць';

  @override
  String get effectNeeded => 'Патрэбна для «Пацверджана»';

  @override
  String get confidenceToReachConfirmed => 'Як дасягнуць «Пацверджана»';

  @override
  String confidenceNextVoice(String name) {
    return 'Omi патрэбны яшчэ ўзор голасу $name. Назавіце чалавека пры ўключаным «Запамінаць галасы».';
  }

  @override
  String confidenceIsConfirmed(String name) {
    return '$name: Пацверджана. Нічога больш рабіць не трэба.';
  }

  @override
  String get confidenceFootnote =>
      'Вашыя пазнакі і пацвярджэнні маюць найбольшую вагу. Аўтаматычныя пазнакі маюць мала значэння, пакуль вы іх не пацвердзіце.';

  @override
  String get personWhyConfidence => 'Чаму?';

  @override
  String pinPersonTitle(String name) {
    return 'Замацаваць $name';
  }

  @override
  String get pinAction => 'Замацаваць';

  @override
  String get unpinAction => 'Зняць замацаванне';

  @override
  String personPinnedToast(String name) {
    return 'Замацавана: $name';
  }

  @override
  String personUnpinnedToast(String name) {
    return 'Замацаванне знята: $name';
  }

  @override
  String whyConfidenceMenu(String level) {
    return 'Чаму $level?';
  }

  @override
  String deletePersonNamedTitle(String name) {
    return 'Выдаліць $name?';
  }

  @override
  String deletePinnedPersonMessage(String name) {
    return 'Замацавана: $name. Узоры голасу будуць выдалены, Omi перастане распазнаваць гэтага чалавека, а ў ранейшых расшыфроўках ён будзе безымянным спікерам. Гэта нельга адрабіць.';
  }

  @override
  String deleteNamedPerson(String name) {
    return 'Выдаліць $name';
  }

  @override
  String cleanUpUnsureCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Людзей, у якіх Omi не ўпэўнены: $count',
      one: '1 чалавек, у якім Omi не ўпэўнены',
    );
    return '$_temp0';
  }

  @override
  String get cleanUpBannerBody =>
      'Часцей за ўсё гэта няправільна пачутыя імёны. Праглядзіце іх і выдаліце несапраўдныя.';

  @override
  String get reviewAction => 'Праглядзець';

  @override
  String get cleanUpTitle => 'Ачыстка';

  @override
  String cleanUpLead(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          'Omi не ўпэўнены ў гэтых людзях: $count. Большасць — імёны, памылкова пачутыя ў расшыфроўках. Здыміце адзнаку з тых, каго хочаце пакінуць.',
      one: 'Omi не ўпэўнены ў гэтым чалавеку. Здыміце адзнаку, каб пакінуць.',
    );
    return '$_temp0';
  }

  @override
  String get cleanUpPinnedNote => 'Замацаваныя людзі ніколі не трапляюць у ачыстку.';

  @override
  String deletePeopleCountAction(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Выдаліць людзей: $count',
      one: 'Выдаліць 1 чалавека',
    );
    return '$_temp0';
  }

  @override
  String peopleDeletedToast(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Выдалена людзей: $count',
      one: 'Выдалены 1 чалавек',
    );
    return '$_temp0';
  }

  @override
  String get cleanUpNothingTitle => 'Няма чаго ачышчаць';

  @override
  String get cleanUpNothingMessage => 'Цяпер Omi ва ўсіх упэўнены.';

  @override
  String get selectAllSkipsPinned =>
      '«Выбраць усё» прапускае замацаваных людзей. Выдаляйце іх па адным на іх старонках.';

  @override
  String get pinnedNotSelectable => 'Замацаваны, выбраць нельга';

  @override
  String get ignoredVoicesTitle => 'Ігнараваныя галасы';

  @override
  String get ignoredVoicesSubtitle => 'Тэлевізар, падкасты і іншыя галасы, пазначаныя «Не чалавек»';

  @override
  String get ignoredVoicesEmpty => 'Няма ігнараваных галасоў';

  @override
  String get restoreAction => 'Аднавіць';

  @override
  String get voiceRestoredToast => 'Omi можа зноў спытаць пра гэты голас';

  @override
  String get speakerTagPromptSomeoneElse => 'Хтосьці іншы…';

  @override
  String get speakerTagPromptNotAPerson => 'Не чалавек';

  @override
  String get speakerTagPromptNotSureAction => 'Не ведаю';

  @override
  String get speakerTagPromptThatsMeAction => 'Гэта я';

  @override
  String get speakerTagPromptClosestVoices => 'Найбольш падобныя галасы';

  @override
  String get speakerTagPromptRecentPeople => 'Людзі, з якімі вы нядаўна размаўлялі';

  @override
  String get voiceMatchClose => 'Блізкае супадзенне';

  @override
  String get voiceMatchPossible => 'Магчымае супадзенне';

  @override
  String get voiceMatchWeak => 'Слабое супадзенне';

  @override
  String voiceMatchMeterLabel(String level) {
    return 'Супадзенне голасу: $level';
  }

  @override
  String get speakerTagPromptHintIdentify => 'Ваш адказ дапаможа Omi распазнаваць гэты голас наступным разам.';

  @override
  String get speakerTagPromptHintOwner => 'Ваш адказ пазначае толькі праслуханы ўрывак.';

  @override
  String speakerTagPromptSavedAs(String name) {
    return 'Захавана як $name';
  }

  @override
  String get speakerTagPromptSavedAsYou => 'Захавана як вы';

  @override
  String get speakerTagPromptIgnoredNote => 'Omi больш не будзе пытацца пра гэты голас';

  @override
  String speakerTagPromptLabeledToast(String name) {
    return 'Пазначана як $name';
  }

  @override
  String get speakerTagPromptLabeledYouToast => 'Пазначана як вы';

  @override
  String get speakerTagPromptNotAPersonToast => 'Пазначана як не чалавек';

  @override
  String get speakerTagPromptRejectedToast => 'Пазнаку выдалена';

  @override
  String get whoIsItTitle => 'Хто гэта?';

  @override
  String get newPersonEllipsis => 'Новы чалавек…';

  @override
  String addNamedPersonAction(String name) {
    return 'Дадаць “$name”';
  }

  @override
  String get everyoneHeader => 'Усе';

  @override
  String speakerSuggestionChip(String name) {
    return '$name?';
  }

  @override
  String get speakerSuggestionAppliesToSpeaker => 'Датычыцца ўсіх радкоў гэтага спікера';

  @override
  String get collapseAction => 'Згарнуць';

  @override
  String get speakerTagPromptNotMeAction => 'Не я';

  @override
  String confidenceNextLabels(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Пазначце яго яшчэ ў $count размовах.',
      one: 'Пазначце яго яшчэ ў 1 размове.',
    );
    return '$_temp0';
  }

  @override
  String siriShortcutsSetupHint(String askPhrase, String questionPhrase) {
    return 'Уключыце Omi ў Камандах → Siri. Скажыце «$askPhrase» або «$questionPhrase», а затым задайце сваё пытанне.';
  }

  @override
  String siriShortcutsSearchHint(String searchPhrase) {
    return ' Также можно сказать «$searchPhrase for what I did today».';
  }

  @override
  String get updateOmi => 'Абнавіць Omi';

  @override
  String updateVersionReady(String version) {
    return 'Версія $version гатовая';
  }

  @override
  String updateReadyToast(String version) {
    return 'Omi $version гатовы';
  }

  @override
  String get updateAvailableTitle => 'Даступнае абнаўленне';

  @override
  String get updateAvailableMessage => 'Новая версія Omi гатовая: з выпраўленнямі і паляпшэннямі.';

  @override
  String get updateRequiredTitle => 'Патрабуецца абнаўленне';

  @override
  String get updateRequiredMessage =>
      'Гэтая версія Omi больш не падтрымліваецца. Абнавіце, каб працягваць запіс і сінхранізацыю.';

  @override
  String get exportingAllData =>
      'Экспарт вашых даных… Не закрывайце Omi; вялікія ўліковыя запісы могуць патрабаваць некалькі хвілін.';

  @override
  String transcriptSpeakerCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Удзельнікаў: $count',
      one: '1 удзельнік',
    );
    return '$_temp0';
  }

  @override
  String get autoRemoveSyncedCopiesTitle => 'Аўтаматычна выдаляць сінхранізаваныя копіі';

  @override
  String autoRemoveSyncedCopiesDays(int days) {
    return 'Сінхранізаваныя копіі выдаляюцца праз $days дзён';
  }

  @override
  String autoRemoveSyncedCopiesDescription(int days) {
    return 'Выдаляе лакальныя копіі праз $days дзён пасля сінхранізацыі. Воблачныя копіі захоўваюцца.';
  }

  @override
  String speakerLabelLinesLabeled(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Пазначана радкоў: $count',
      one: 'Пазначаны 1 радок',
    );
    return '$_temp0';
  }

  @override
  String speakerLabelVoiceStatus(String state) {
    String _temp0 = intl.Intl.selectLogic(
      state,
      {
        'learned': 'Голас запомнены',
        'pending': 'Вывучэнне голасу…',
        'disabled': 'Захаванне голасу выключана',
        'other': 'Голас яшчэ не вывучаны',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerLabelVoiceDetail(String state, String name) {
    String _temp0 = intl.Intl.selectLogic(
      state,
      {
        'learned': 'Omi пазнае $name наступным разам.',
        'pending': 'Гэта зойме некалькі секунд.',
        'disabled': 'Уключыце захаванне галасоў у Наладах, каб Omi мог пазнаваць $name.',
        'other': 'Omi патрэбна больш выразнай мовы ад $name, і ён будзе працягваць спробы.',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerLabelEarlierMatches(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Ёсць у ранейшых размовах: $count',
      one: 'Ёсць у 1 ранейшай размове',
    );
    return '$_temp0';
  }

  @override
  String speakerLabelText(String part, String name) {
    String _temp0 = intl.Intl.selectLogic(
      part,
      {
        'likely': 'Магчыма',
        'soundsLike': 'Падобна на $name',
        'notPerson': 'Не $name',
        'alsoTitle': 'Гэта таксама $name?',
        'alsoBody': 'Omi знайшоў такі ж голас у ранейшых размовах.',
        'confirmed': 'Вы пацвердзілі гэту пазнаку',
        'other': 'Праглядзець',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerLabelTalkTime(String duration) {
    return '$duration гэтага голасу';
  }

  @override
  String get findDeviceNoneTitle => 'Не ўдалося знайсці ваш Omi';

  @override
  String get findDeviceNoneMessage => 'Уключыце яго і трымайце побач з тэлефонам.';

  @override
  String get startupFailedDetails => 'Падрабязнасці';

  @override
  String get couldNotLoadApiKeys => 'Не ўдалося загрузіць ключы API.';

  @override
  String get speakerTagPromptNoAction => 'Не…';

  @override
  String get diagnosticsRightNow => 'Зараз';

  @override
  String get diagnosticsLast7Days => 'Апошнія 7 дзён';

  @override
  String get diagnosticsConnectedFor => 'Падключана';

  @override
  String get diagnosticsVerdictReconnects => 'Перападключаецца сама';

  @override
  String diagnosticsVerdictReconnectsDetail(String duration) {
    return 'Кароткія разрывы, кожны раз вяртаецца прыкладна за $duration';
  }

  @override
  String get diagnosticsVerdictNoDrops => 'На гэтым тыдні разрываў не было';

  @override
  String get diagnosticsVerdictTrouble => 'Праблемы з падключэннем';

  @override
  String diagnosticsVerdictTroubleDetail(int count) {
    return 'Няўдалыя злучэнні за апошнія 24 гадзіны: $count';
  }

  @override
  String get diagnosticsDrops => 'Разрывы';

  @override
  String diagnosticsDropsPerHour(int count) {
    return 'прыкладна $count у гадзіну';
  }

  @override
  String get diagnosticsLongestGap => 'Найдаўжэйшы перапынак';

  @override
  String diagnosticsSincePairingSummary(int drops, int failed) {
    return 'З моманту спалучэння: $drops паўторных падключэнняў, $failed няўдалых падключэнняў.';
  }

  @override
  String diagnosticsLastDuration(String duration) {
    return 'Апошнія $duration';
  }

  @override
  String get chatReplyOffline => 'Не ўдалося падключыцца. Праверце злучэнне і паспрабуйце яшчэ раз.';

  @override
  String get chatReplyServerError => 'Нешта пайшло не так на нашым баку. Паспрабуйце яшчэ раз.';

  @override
  String get chatReplyTimeout => 'Адказ заняў занадта шмат часу. Паспрабуйце яшчэ раз.';

  @override
  String get chatReplyNotSignedIn => 'Вы не ўвайшлі. Увайдзіце і паспрабуйце яшчэ раз.';

  @override
  String get chatAppsLoadFailed => 'Не ўдалося загрузіць праграмы чата. Паспрабуйце яшчэ раз.';

  @override
  String get assistantVoiceSettingsTitle => 'Голас';

  @override
  String get assistantVoice => 'Голас памочніка';

  @override
  String get voiceSharedAcrossDevices => 'Выбраны вамі голас выкарыстоўваецца на мабільнай прыладзе і на камп\'ютары.';

  @override
  String get readChatRepliesAloud => 'Чытаць адказы ў чаце ўголас';

  @override
  String get readChatRepliesAloudDescription => 'Агучвае толькі тады, калі гэта дазваляе «Галасавы адказ».';

  @override
  String get voicePreviewSample => 'Прывітанне, я Omi. Гэта мой голас.';

  @override
  String get peopleStatsIncomplete => 'Колькасць можа быць няпоўнай.';

  @override
  String get previousDay => 'Папярэдні дзень';

  @override
  String get nextDay => 'Наступны дзень';

  @override
  String noTasksOnDate(Object date) {
    return 'Няма задач на $date';
  }

  @override
  String get reprocessingConversationProgress => 'Паўторная апрацоўка размовы…';

  @override
  String get conversationReprocessed => 'Размова абноўлена';

  @override
  String get loadingTranscript => 'Загрузка транскрыпцыі…';

  @override
  String get transcriptLoadFailed => 'Не ўдалося загрузіць транскрыпцыю.';

  @override
  String get processingConversationProgress => 'Апрацоўка размовы…';

  @override
  String get conversationProcessingFailedMessage => 'Не ўдалося апрацаваць гэту размову.';

  @override
  String get waitForReprocessing => 'Пачакайце, пакуль скончыцца паўторная апрацоўка.';

  @override
  String get unnamedSpeakerLabel => 'Дыктар';

  @override
  String get unresolvedSpeakersNotice => 'Пазнакі спікераў могуць не супадаць у розных запісах гэтай размовы.';

  @override
  String get unresolvedSpeakersTitle => 'Пра пазнакі спікераў';

  @override
  String get unresolvedSpeakersMessage =>
      'Omi не змогла адрозніць іншыя галасы паміж запісамі. Націсніце пазнаку спікера, каб назваць таго, хто гаворыць.';

  @override
  String get nameSpeakerTitle => 'Назваць дыктара';

  @override
  String get playbackPreparingAudio => 'Падрыхтоўка аўдыё…';

  @override
  String get playbackBackToCurrent => 'Назад да бягучага';

  @override
  String get playbackAudioUnavailable => 'Аўдыё недаступнае';

  @override
  String get playbackAudioLoadFailed => 'Не ўдалося загрузіць аўдыё';

  @override
  String get playbackAudioNetworkFailed => 'Праверце злучэнне';

  @override
  String get dismiss => 'Схаваць';

  @override
  String get showOnLockScreen => 'Паказваць на экране блакіроўкі';

  @override
  String get accountDeletionInProgressSignInAgain =>
      'Гэты ўліковы запіс выдаляецца. Увайдзіце з іншым уліковым запісам або пачакайце некалькі хвілін і паспрабуйце зноў.';

  @override
  String get onboardingSetupTitle => 'Налада вашага Omi';

  @override
  String get onboardingSetupSubtitle => 'Дайце Omi хвілінку, каб наладзіцца пад вас';

  @override
  String get onboardingSetupStepWorkspace => 'Падрыхтоўка вашай працоўнай прасторы';

  @override
  String get onboardingSetupStepLanguage => 'Налада транскрыпцыі пад вашу мову';

  @override
  String get onboardingSetupStepMemory => 'Налада вашай памяці';

  @override
  String get onboardingSetupStepDevices => 'Падключэнне вашых прылад';

  @override
  String get onboardingSetupStepPersonalize => 'Персаналізацыя вашага вопыту';

  @override
  String get onboardingRatingPromptTitle => 'Вам падабаецца Omi?';

  @override
  String get onboardingRatingPromptYes => 'Так';

  @override
  String get onboardingRatingPromptNo => 'Не';

  @override
  String get partialRecording => 'Частковы запіс';

  @override
  String get importTranscriptFiles => 'Файлы стэнаграм';

  @override
  String get importTranscriptFilesDescription => 'Выберыце стэнаграмы SRT, VTT або TXT ці ZIP-архіў з імі';

  @override
  String get importTooManyAttempts => 'Зараз занадта шмат імпартаванняў. Паспрабуйце пазней.';

  @override
  String get importFileTooLarge => 'Гэты файл занадта вялікі для імпарту.';

  @override
  String get importUnsupportedFileType => 'Файлы гэтага тыпу нельга імпартаваць.';

  @override
  String get reviewTitle => 'Агляд';

  @override
  String get reviewEntryTitle => 'Пытанні да вас';

  @override
  String reviewRemaining(int count) {
    return 'Засталося $count';
  }

  @override
  String get reviewQuestionSpeaker => 'Хто гэта сказаў?';

  @override
  String reviewQuestionSamePerson(String name) {
    return 'Той самы чалавек, што і «$name»?';
  }

  @override
  String get reviewSpellingContext => 'Кантэкст размовы';

  @override
  String get reviewQuestionSpelling => 'Як гэта пішацца?';

  @override
  String get reviewPlayClip => 'Прайграць фрагмент';

  @override
  String get reviewStopClip => 'Спыніць фрагмент';

  @override
  String get reviewOpenDetailsHint => 'Адкрывае падрабязнасці';

  @override
  String get reviewAnswerMe => 'Я';

  @override
  String get reviewAnswerOther => 'Іншы';

  @override
  String get reviewAddTask => 'Дадаць задачу';

  @override
  String get reviewAnswerFailed => 'Не ўдалося захаваць адказ. Паспрабуйце яшчэ раз.';

  @override
  String reviewAnswersConversations(int count) {
    return 'Гэты адказ пазначае размоў: $count';
  }

  @override
  String get reviewUnknownSpeaker => 'Невядомы суразмоўца';

  @override
  String get reviewNewPersonName => 'Яго імя';

  @override
  String get reviewSomeoneElse => 'Хтосьці іншы…';

  @override
  String get reviewConfirm => 'Пацвердзіць';

  @override
  String reviewConfirmPerson(String name) {
    return 'Пацвердзіць: $name';
  }

  @override
  String get reviewNotSure => 'Не ўпэўнены';

  @override
  String get reviewOpenConversation => 'Размова';

  @override
  String get reviewTaskField => 'Задача';

  @override
  String get reviewDue => 'Тэрмін';

  @override
  String get reviewNoDate => 'Няма';

  @override
  String get reviewProject => 'Праект';

  @override
  String get reviewReasonAlreadyDone => 'Ужо зроблена';

  @override
  String get reviewReasonNotMine => 'Не мая';

  @override
  String get reviewReasonNotUseful => 'Не карысна';

  @override
  String get reviewYesMerge => 'Так, аб’яднаць';

  @override
  String reviewConversationCount(int count) {
    return 'Размоў: $count';
  }

  @override
  String get reviewSpellingCustom => 'Увесці ўручную';

  @override
  String get reviewLoadFailed => 'Не ўдалося загрузіць вашы пытанні.';

  @override
  String get reviewCaughtUpTitle => 'Няма пытанняў';

  @override
  String get reviewCaughtUpBody => 'Omi пакажа пытанне тут, толькі калі спатрэбіцца ваша дапамога.';

  @override
  String get reviewRecentChanges => 'Нядаўнія змены';

  @override
  String get reviewChangeAfter => 'Пасля';

  @override
  String get reviewChangeBefore => 'Да';

  @override
  String get reviewChangeRemoved => 'Выдалена з актыўнага спісу';

  @override
  String get reviewChangesIntro => 'Што Omi змяніў сам за апошнія 30 дзён. Скасуйце ўсё, што выглядае няправільна.';

  @override
  String get reviewChangeUndone => 'Скасавана. Omi не будзе паўтараць гэта сам.';

  @override
  String get reviewChangeFailed => 'Не ўдалося абнавіць гэту змену. Паспрабуйце яшчэ раз.';

  @override
  String get reviewChangesLoadFailed => 'Не ўдалося загрузіць нядаўнія змены.';

  @override
  String get reviewNoChangesTitle => 'Змен пакуль няма';

  @override
  String get reviewNoChangesBody => 'Калі Omi наведзе парадак у нататках, змены з’явяцца тут.';

  @override
  String get reviewChangesSectionTerms => 'Імёны і тэрміны';

  @override
  String get reviewChangesSectionTitles => 'Назвы і зводкі';

  @override
  String get reviewChangesSectionOther => 'Іншыя змены';

  @override
  String get reviewChangeUndoAll => 'Адрабіць усё';

  @override
  String get reviewChangeViewConversation => 'Адкрыць размову';

  @override
  String reviewChangesUndoPartial(int failed, int total) {
    return 'Не ўдалося адрабіць $failed з $total. Паспрабуйце яшчэ раз.';
  }

  @override
  String get reviewShowMore => 'Паказаць больш';

  @override
  String get entityKeptCurrent => 'Актуальнасць падтрымлівае Omi';

  @override
  String get entityNotRight => 'Не так?';

  @override
  String get entityCorrectionTitle => 'Што няправільна?';

  @override
  String get entityCorrectionHint => 'Скажыце Omi, што выправіць';

  @override
  String get entityCorrectionSaved => 'Дзякуй. Omi гэта выправіць.';

  @override
  String get entityCorrectionFailed => 'Не ўдалося адправіць выпраўленне. Паспрабуйце яшчэ раз.';

  @override
  String get entityLoadFailed => 'Не ўдалося загрузіць гэту старонку.';

  @override
  String get entityProject => 'Праект';

  @override
  String get entityProjects => 'Праекты';

  @override
  String get entityDecisions => 'Рашэнні';

  @override
  String get entityOpenTasks => 'Адкрытыя задачы';

  @override
  String get entityOpenThreads => 'Адкрытыя пытанні';

  @override
  String entityWaitingOn(String name) {
    return 'Чакаем адказу ад: $name';
  }

  @override
  String entityDue(String date) {
    return 'Тэрмін: $date';
  }

  @override
  String get entityWhatOmiKnows => 'Што ведае Omi';

  @override
  String get entityRecentConversations => 'Нядаўнія размовы';

  @override
  String get tasksNoProject => 'Без праекта';

  @override
  String get tasksGroupByProject => 'Групаваць па праектах';

  @override
  String get tasksGroupByDate => 'Групаваць па даце';

  @override
  String get dreamReportTitle => 'Справаздача Dream';

  @override
  String get dreamReportLiveBanner =>
      'Dream прымяняе гэтыя змены сам. Адмяніць любую з іх можна ў раздзеле «Нядаўнія змены».';

  @override
  String get dreamReportRunNow => 'Запусціць зараз';

  @override
  String get dreamReportRunLimit => 'Ручныя запускі на сёння скончыліся';

  @override
  String get dreamReportRunInProgress => 'Запуск ужо выконваецца. Паўтарыце праз хвіліну.';

  @override
  String get dreamReportRunFailed => 'Не ўдалося запусціць Dream. Паспрабуйце яшчэ раз.';

  @override
  String get dreamReportIdle => 'Пакуль няма нічога новага.';

  @override
  String get dreamReportLoadFailed => 'Не ўдалося загрузіць справаздачу Dream.';

  @override
  String get dreamReportEmptyTitle => 'Запускаў пакуль няма';

  @override
  String get dreamReportEmptyBody =>
      'Dream запускае праход у фонавым рэжыме, калі назбіраецца новая актыўнасць, або ўсякі раз, калі націснеце \"Запусціць зараз\".';

  @override
  String get dreamReportScheduled => 'Па раскладзе';

  @override
  String get dreamReportManual => 'Уручную';

  @override
  String dreamReportFailed(String error) {
    return 'Памылка ($error)';
  }

  @override
  String get dreamReportTimedOut => 'Спынена з-за ліміту часу';

  @override
  String get dreamReportNothingFound => 'Няма чаго выпраўляць';

  @override
  String get dreamReportWouldFix => 'Выправіў бы';

  @override
  String get dreamReportFixed => 'Выпраўлена';

  @override
  String get dreamReportWouldAsk => 'Спытаў бы вас';

  @override
  String get dreamReportWouldSuggestTasks => 'Прапанаваў бы задачы';

  @override
  String get dreamReportLearnedWords => 'Вывучаныя словы';

  @override
  String get dreamReportDeletedItem => 'Выдалены элемент';

  @override
  String dreamReportRunsLeft(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Сёння засталося $count ручныя запускі',
      one: 'Сёння застаўся 1 ручны запуск',
    );
    return '$_temp0';
  }

  @override
  String dreamReportFound(int fixes, int asks) {
    String _temp0 = intl.Intl.pluralLogic(
      fixes,
      locale: localeName,
      other: '$fixes выпраўленні',
      one: '1 выпраўленне',
    );
    String _temp1 = intl.Intl.pluralLogic(
      asks,
      locale: localeName,
      other: '$asks прапановы',
      one: '1 прапанова',
    );
    return '$_temp0 · $_temp1';
  }

  @override
  String get speakerTagPromptExcerptSaved => 'Адказ захаваны для гэтага ўрыўка.';

  @override
  String get pinPersonDescription =>
      'Замацаваныя людзі заўсёды знаходзяцца ўверсе вашага спісу «Людзі» і не выдаляюцца пры Ачыстцы.';

  @override
  String get chatAppsProblemFailed => 'Нешта пайшло не так. Паспрабуй яшчэ раз.';

  @override
  String chatAppsIsConnected(String app) {
    return '$app падключаны';
  }

  @override
  String get chatAppsRefreshFailed => 'Не атрымалася абнавіць. Паказваем апошнія даныя.';

  @override
  String chatAppsReadOnlyBanner(String app) {
    return 'Толькі для чытання. Адказвай Omi у $app.';
  }

  @override
  String get chatAppsWaitlistConfirmed => 'Дзякуй. WhatsApp пакажацца тут, калі будзе гатовы.';

  @override
  String get chatAppsUseTelegramForNow => 'Выкарыстоўваць Telegram пакуль';

  @override
  String chatAppsCouldNotOpen(String app) {
    return 'Не атрымалася адкрыць $app. Пераканайся, што праграма ўсталявана, і паспрабуй яшчэ раз.';
  }

  @override
  String get chatAppsTryPromise => 'Што я ўчора абяцаў Сяргею?';

  @override
  String get chatAppsDoesSave => 'Захоўвае памяці і кіруе тваімі задачамі';

  @override
  String get chatAppsOnTheList => 'У спісе';

  @override
  String get chatAppsNoChatsTitle => 'Чатаў пакуль няма';

  @override
  String chatAppsInChannel(String app) {
    return 'У $app';
  }

  @override
  String get chatAppsConnectTelegramMessage => 'Omi адкрые Telegram з прыватнай спасылкай, якая толькі для цябе.';

  @override
  String get chatAppsOpenMessages => 'Адкрыць Паведамленні';

  @override
  String chatAppsDisconnectTitle(String app) {
    return 'Адключыць $app?';
  }

  @override
  String get chatAppsPrivateMemoriesSubtitle =>
      'Здароўе, грошы і ўсё, што ты пазначыў прыватным, не трапляе ў чат-праграмы.';

  @override
  String get chatAppsConnectIMessageMessage =>
      'Адпраў Omi адно паведамленне з нумара, які хочаш выкарыстоўваць. Код у ім прывяжа гэты нумар да твайго акаўнта.';

  @override
  String get chatAppsWhatsAppMessage =>
      'Мы працуем над тым, каб Omi з\'явіўся ў WhatsApp. Ён пакажацца тут, калі будзе гатовы.';

  @override
  String chatAppsNoChatsMessage(String app) {
    return 'Чаты з Omi у $app з\'явяцца тут.';
  }

  @override
  String get chatAppsViewChats => 'Паказаць чаты';

  @override
  String chatAppsDisconnectMessage(String app) {
    return 'Omi перастане адказваць у $app і выдаліць гісторыю чата, якую захоўвае для яго. Паведамленні, якія ўжо ёсць у $app, там і застануцца.';
  }

  @override
  String chatAppsReadOnlyFooter(String app) {
    return 'Тут гэтыя чаты толькі для чытання. Адказвай у $app.';
  }

  @override
  String get chatAppsAddToContacts => 'Дадаць Omi ў Кантакты';

  @override
  String get chatAppsProPerkContext => 'Omi памятае кантэкст ва ўсіх праграмах';

  @override
  String get chatAppsWhatsAppMeantime => 'Telegram і iMessage працуюць ужо сёння, з тымі ж памяцямі і задачамі.';

  @override
  String get chatAppsComingLater => 'Пазней';

  @override
  String get chatAppsProblemRateLimited => 'Занадта шмат спроб. Пачакай хвіліну і паспрабуй яшчэ раз.';

  @override
  String get chatAppsMessage => 'Паведамленне';

  @override
  String chatAppsOpenApp(String app) {
    return 'Адкрыць $app';
  }

  @override
  String get chatAppsTelegramSubtitle => 'Наладжваецца за два націсканні';

  @override
  String get chatAppsLoadFailedTitle => 'Не атрымалася загрузіць чат-праграмы';

  @override
  String get chatAppsInsights => 'Ідэі ад Omi';

  @override
  String chatAppsShowInAppOff(String app) {
    return 'Выключана: ты бачыш іх толькі ў $app.';
  }

  @override
  String get chatAppsProPerkText => 'Пішы Omi з Telegram і iMessage';

  @override
  String get chatAppsVoiceNotesSubtitle => 'Адпраў галасавое паведамленне, і Omi адкажа на яго.';

  @override
  String get chatAppsPartOfPro => 'Чат-праграмы ўваходзяць у Omi Pro';

  @override
  String get chatAppsMessagesApp => 'Паведамленні';

  @override
  String get chatAppsTelegramOtherDevice => 'Telegram на іншай прыладзе?';

  @override
  String get chatAppsHeroMessage =>
      'Пытайся пра свой дзень, захоўвай памяці і кіруй задачамі з Telegram або iMessage. Твае чаты застаюцца ў праграме, якой ты карыстаешся, а Omi памятае, пра што вы размаўлялі, усюды.';

  @override
  String get chatAppsTryRemind => 'Нагадай патэлефанаваць маме ў нядзелю';

  @override
  String get chatAppsChannelsTitle => 'Чат-праграмы';

  @override
  String get chatAppsDoesAnswer => 'Адказвае на пытанні пра твае размовы і памяці';

  @override
  String chatAppsChannelChats(String app) {
    return 'Чаты $app';
  }

  @override
  String get chatAppsIncludedWithPro => 'УКЛЮЧАНА Ў OMI PRO';

  @override
  String get chatAppsLink => 'Спасылка';

  @override
  String get chatAppsNeverMessagesOthers => 'Ніколі не піша іншым людзям ад твайго імя';

  @override
  String get chatAppsNotConnectedTitle => 'Не падключана';

  @override
  String get chatAppsTelegramPrivacyNote =>
      'Твае чаты з Omi таксама захоўвае Telegram. Omi адказвае толькі табе, ніколі іншым людзям, і ты можаш адключыць яго ў любы момант.';

  @override
  String get chatAppsProblemOffline => 'Няма злучэння. Праверь інтэрнэт і паспрабуй яшчэ раз.';

  @override
  String get chatAppsIMessageSubtitle => 'Пішы Omi са свайго нумара тэлефона';

  @override
  String get chatAppsPrivateMemories => 'Трымаць прыватныя памяці ў праграме';

  @override
  String get chatAppsConnectTelegramTitle => 'Падключыць Telegram';

  @override
  String get chatAppsInsightsSubtitle => 'Дазволь Omi дасылаць табе тут рэзюмэ або ідэю.';

  @override
  String get chatAppsTelegramWaiting => 'Чакаем, пакуль ты націснеш «Пачаць» у Telegram…';

  @override
  String get chatAppsEntrySubtitle => 'Размаўляй з Omi у праграмах, якімі карыстаешся штодня.';

  @override
  String chatAppsConnectedAs(String handle) {
    return 'Падключана: $handle';
  }

  @override
  String get chatAppsProPerkSave => 'Захоўвай памяці і кіруй задачамі проста з чата';

  @override
  String get chatAppsConnectIMessageTitle => 'Напішы Omi, каб падключыць';

  @override
  String get chatAppsWaitingMessage =>
      'Адпраў паведамленне ў Паведамленнях. Гэты экран абновіцца, як толькі Omi яго атрымае.';

  @override
  String get chatAppsShowInApp => 'Паказваць гэтыя чаты ў праграме Omi';

  @override
  String get chatAppsCodeExpiredMessage => 'Атрымай новы код і адпраў яго з Паведамленняў.';

  @override
  String get chatAppsNoMessages => 'Няма паведамленняў';

  @override
  String get chatAppsHeroTitle => 'Чат з Omi там, дзе ты ўжо перапісваешся';

  @override
  String get chatAppsEntryRowSubtitle => 'Telegram, iMessage і не толькі';

  @override
  String chatAppsCodeExpiresIn(String time) {
    return 'Код дзейнічае яшчэ $time';
  }

  @override
  String get chatAppsNotConnectedMessage => 'Гэта чат-праграма была адключана.';

  @override
  String get chatAppsRepliesOnlyNote => 'Omi адказвае толькі табе. Ён ніколі не піша першым.';

  @override
  String chatAppsDisconnectFooter(String app) {
    return 'Пры адключэнні выдаляецца гісторыя, якую Omi захоўвае для $app.';
  }

  @override
  String chatAppsReplyThereAnytime(String app) {
    return 'Пішы Omi у $app у любы час.';
  }

  @override
  String get chatAppsTryAsking => 'Паспрабуй спытаць';

  @override
  String get chatAppsTelegramStepReturn => 'Вярніся сюды. Мы пацвердзім, што ўсё атрымалася.';

  @override
  String get chatAppsDoesFiles => 'Адпраўляе і атрымлівае файлы, фота і галасавыя паведамленні';

  @override
  String get chatAppsTryWeek => 'Падсумуй мой тыдзень у трох радках';

  @override
  String chatAppsChannelFooter(String app) {
    return 'Твае чаты ў $app застаюцца ў $app. Omi ўсё роўна ведае, пра што вы размаўлялі ў праграме і ў іншых чат-праграмах.';
  }

  @override
  String get chatAppsWhatsAppTitle => 'WhatsApp хутка будзе';

  @override
  String get chatAppsCodeExpiredTitle => 'Тэрмін дзеяння кода скончыўся';

  @override
  String get chatAppsProblemUnavailable => 'Чат-праграмы пакуль недаступныя для твайго акаўнта.';

  @override
  String get chatAppsWhatOmiDoes => 'Што Omi робіць у чат-праграмах';

  @override
  String get chatAppsVoiceNotes => 'Галасавыя паведамленні';

  @override
  String get chatAppsNotAvailableYet => 'Пакуль недаступна';

  @override
  String get chatAppsOpenMessagesAgain => 'Адкрыць Паведамленні яшчэ раз';

  @override
  String chatAppsConnectedOn(String date) {
    return 'Падключана $date';
  }

  @override
  String get chatAppsWaitingTitle => 'Чакаем тваё паведамленне';

  @override
  String get chatAppsEntryTitle => 'Чат з Omi';

  @override
  String get chatAppsTelegramStepOpen => 'Націсні «Адкрыць Telegram» ніжэй';

  @override
  String get chatAppsShowInAppOn => 'Уключана: яны паказваюцца ў праграме Omi як чаты толькі для чытання.';

  @override
  String chatAppsDisconnectChannel(String app) {
    return 'Адключыць $app';
  }

  @override
  String get chatAppsTelegramStepStart => 'Націсні «Пачаць» у чаце з Omi';

  @override
  String get chatAppsLocked => 'Патрабуецца Omi Pro';

  @override
  String chatAppsIMessageBody(String code) {
    return 'Прывітанне, Omi, код прывязкі $code';
  }

  @override
  String chatAppsChatIn(String app) {
    return 'Чат у $app';
  }

  @override
  String get chatAppsContactsApp => 'Кантакты';

  @override
  String get chatAppsCodeNote => 'Код дзейнічае адзін раз і заканчваецца праз 10 хвілін.';

  @override
  String get chatAppsMoreComing => 'Праграм будзе больш.';

  @override
  String get chatAppsInTheMeantime => 'Тым часам';

  @override
  String get chatAppsGetNewCode => 'Атрымаць новы код';

  @override
  String get chatAppsNotifyMe => 'Паведаміце мне';

  @override
  String get chatAppsPrefilled => 'Запоўнена';

  @override
  String chatAppsTextThisTo(String address) {
    return 'Не адкрылася? Адпраў гэта на $address';
  }

  @override
  String get chatAppsLinkExpired =>
      'Тэрмін дзеяння спасылкі скончыўся. Націсні «Адкрыць Telegram», каб атрымаць новую.';

  @override
  String chatAppsIMessageTo(String address) {
    return 'Каму: Omi · $address';
  }

  @override
  String get chatAppsOmiPro => 'OMI PRO';

  @override
  String reviewProposalCloseTask(String task) {
    return 'Пазначыць «$task» як выкананае?';
  }

  @override
  String reviewProposalRetireTask(String task) {
    return 'Выдаліць задачу «$task»?';
  }

  @override
  String reviewProposalMergePeople(String name, String other) {
    return '«$name» і «$other» — адзін і той жа чалавек?';
  }

  @override
  String get reviewProposalMergeMemories => 'Аб’яднаць два дубліраваныя ўспаміны?';

  @override
  String get reviewProposalMemory => 'Абнавіць гэты ўспамін?';

  @override
  String reviewProposalEntitySummary(String name) {
    return 'Абнавіць зводку для «$name»?';
  }

  @override
  String get reviewProposalGeneric => 'Ужыць гэта прапанаванае выпраўленне?';

  @override
  String get reviewProposalApply => 'Ужыць';

  @override
  String get reviewProposalSuggested => 'Прапанавана';

  @override
  String get reviewQuestionOutOfDate => 'Гэтае пытанне састарэла, таму нічога не змянілася.';

  @override
  String get reviewProposalConflict => 'Гэта змянілася пасля прапановы Dream, таму нічога не ўжыта.';

  @override
  String itemLinkListTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count элементаў',
      one: '1 элемент',
      zero: 'Няма элементаў',
    );
    return '$_temp0';
  }

  @override
  String get paywallRecommended => 'Рэкамендаваны';

  @override
  String get paywallNoPlans => 'Plans aren\'t available right now. Try again in a minute.';

  @override
  String get paywallOtherPlans => 'Усе планы';

  @override
  String get paywallComparePlans => 'Паглядзець планы';

  @override
  String get paywallYourPlan => 'Ваш план';

  @override
  String get paywallNotNow => 'Не зараз';

  @override
  String get paywallTryAgain => 'Try again';

  @override
  String get paywallManageBilling => 'Manage billing';

  @override
  String get paywallLoadError => 'Couldn\'t load plans. Check your connection and try again.';

  @override
  String get paywallPlans => 'Plans';

  @override
  String get firstCaptureTitle => 'How will you capture?';

  @override
  String get firstCaptureDescription => 'Choose how you want to capture your first conversation.';

  @override
  String get firstCaptureOmi => 'У мяне ёсць Omi';

  @override
  String get firstCapturePhone => 'This Phone';

  @override
  String get firstCaptureWatch => 'Apple Watch';

  @override
  String get firstCaptureConnectTitle => 'Падключыце свой Omi';

  @override
  String get firstCaptureConnectDescription => 'Спалучыце свой Omi, і ён будзе запісваць размовы без рук увесь дзень.';

  @override
  String get firstCaptureConnect => 'Падключыць мой Omi';

  @override
  String get firstCaptureNoDevice => 'У мяне яшчэ няма Omi';

  @override
  String get firstCaptureSkip => 'Skip for Now';

  @override
  String get firstCapturePrompt =>
      'Tell Omi what you\'re working on today, or what\'s on your mind. Talk for about 30 seconds.';

  @override
  String get firstCaptureKeepGoing => 'Keep going… 30 seconds is ideal.';

  @override
  String get firstCaptureReady => 'You can finish now, or keep talking.';

  @override
  String get firstCaptureStart => 'Start Recording';

  @override
  String get firstCaptureFinish => 'Finish Recording';

  @override
  String get firstCaptureListening => 'Listening… your words will appear here.';

  @override
  String get firstCaptureProcessing => 'Creating your first conversation…';

  @override
  String get firstCaptureResult => 'Your first conversation';

  @override
  String get firstCaptureEmpty => 'I didn\'t catch enough speech, try again with a few sentences';

  @override
  String get watchCaptureTitle => 'Record from your Apple Watch';

  @override
  String get watchCaptureOpen => 'Open Omi on your Apple Watch.';

  @override
  String get watchCaptureRecord => 'Tap Record. Allow microphone access if asked.';

  @override
  String get watchCaptureSync => 'Your recording syncs to Omi on this phone.';

  @override
  String get pairingBluetoothOff => 'Turn on Bluetooth on your phone, then try again.';

  @override
  String get pairingBluetoothPermission => 'Allow Bluetooth access for Omi in Settings, then try again.';

  @override
  String get pairingNearbyPermission => 'Allow Nearby devices access for Omi in Settings, then try again.';

  @override
  String get pairingLocationPermission =>
      'Allow location access for Omi in Settings so this phone can find your device, then try again.';

  @override
  String get pairingNotFoundOrDropped =>
      'Праверце, што Omi зараджаны і яго індыкатар чырвоны. Трымайце яго побач з телефонам і паспрабуйце яшчэ раз.';

  @override
  String get pairingBondRecovery => 'Forget Omi in your phone’s Bluetooth settings, then try pairing again.';

  @override
  String get pairingHowTo => 'How to pair';

  @override
  String get firstCaptureWatchInstructions =>
      'Open Omi on your Apple Watch and tap Record. Allow microphone access if asked. Your capture will sync to Omi on this phone.';

  @override
  String get firstCaptureWatchInstall =>
      'In the Watch app on your iPhone, install Omi on your Apple Watch. Then open Omi on your watch and tap Record.';

  @override
  String get firstCaptureWatchPair =>
      'Pair your Apple Watch with this iPhone using the Watch app, then install and open Omi on your watch.';

  @override
  String get firstCaptureUnavailable =>
      'Recording could not start. Check microphone access and your connection, then try again.';

  @override
  String get firstCaptureDelayed =>
      'Your recording is taking longer to process. You can check your conversations on Home or try again.';

  @override
  String get firstCaptureEmptyTitle => 'Let\'s try that again';

  @override
  String get firstCaptureShortTitle => 'Finish This Recording?';

  @override
  String get firstCaptureShortWarning => 'A few more sentences help Omi understand you. About 30 seconds is ideal.';

  @override
  String get firstCaptureCancelTitle => 'Leave This Recording?';

  @override
  String get firstCaptureCancelWarning =>
      'Going back stops this recording. Keep talking to give Omi a few more sentences.';

  @override
  String get firstCaptureSiriTip => 'Tip: Enable Omi in Shortcuts → Siri.';

  @override
  String get paywallOutlineHeadline => 'Больш не прапусціце ніводнага слова.';

  @override
  String billingRecurringPrice(String price, String interval) {
    String _temp0 = intl.Intl.selectLogic(
      interval,
      {
        'year': '/год',
        'other': '/месяц',
      },
    );
    return '$price$_temp0';
  }

  @override
  String billingTrialPrice(int days, String price, String interval) {
    String _temp0 = intl.Intl.selectLogic(
      interval,
      {
        'year': '/год',
        'other': '/месяц',
      },
    );
    return '$days дзён бясплатна, потым $price$_temp0';
  }

  @override
  String get paywallTrialBrand => 'Omi Pro';

  @override
  String get paywallPhoneCallsHeadline => 'Запісвайце свае тэлефонныя званкі з Omi';

  @override
  String get paywallTrialHeadline => 'Вось як працуе ваша бясплатная пробная версія.';

  @override
  String get paywallTrialSlideSummariesTitle => 'Неабмежаваныя зводкі, заўсёды адкрытыя на Pro';

  @override
  String get paywallTrialSlideSummariesBody =>
      'Кожная размова становіцца чыстай зводкай з наступнымі крокамі, каб нічога не прапусціць.';

  @override
  String get paywallTrialSlideTranscriptionTitle => 'Лепшая ў сваім класе транскрыпцыя';

  @override
  String get paywallTrialChipDetails => 'Захоплівае больш дэталяў';

  @override
  String get paywallTrialChipSpeakers => 'Адрознівае прамоўцаў';

  @override
  String get paywallTrialChipNoise => 'Працуе ў шумных памяшканнях';

  @override
  String get paywallTrialChipAccents => 'Распазнае акцэнты';

  @override
  String get paywallTrialChipJargon => 'Ведае ваш жаргон і імёны';

  @override
  String get paywallTrialSlideSpeakersTitle => 'Імёны прамоўцаў, вызначаюцца аўтаматычна';

  @override
  String get paywallTrialSlideAskTitle => '1 000 пытанняў у месяц па ўсіх размовах';

  @override
  String get paywallTrialBubbleFollowUp => 'Складзіце наступны ліст па выніках гэтай сустрэчы.';

  @override
  String get paywallTrialBubbleConflicts => 'Ці ёсць якія-небудзь супярэчнасці з тым, што сказаў Джон у аўторак?';

  @override
  String get paywallTrialBubbleBlockers => 'Знайдзіце ўсё, што можа нас запаволіць.';

  @override
  String get paywallTrialSlideAppsTitle => 'Працуе з вашымі любімымі праграмамі';

  @override
  String get paywallTrialTodayTitle => 'Сёння';

  @override
  String get paywallTrialTodayBody => 'Усё ў Pro разблакіравана.';

  @override
  String paywallTrialFreeDaysTitle(int days) {
    return '+ $days дзён бясплатна';
  }

  @override
  String paywallTrialFreeDaysBody(int days) {
    return '$days дзён Omi Pro, за наш кошт.';
  }

  @override
  String paywallTrialInDaysTitle(int days) {
    return 'Праз $days дзён';
  }

  @override
  String get paywallTrialEndsBody =>
      'Пробны перыяд заканчваецца. З вас будзе спагнана плата, калі вы не адменіце падпіску.';

  @override
  String get paywallTrialFeatureModels => 'Найноўшыя мадэлі штучнага інтэлекту';

  @override
  String get paywallTrialProofLabel => 'Што кажуць людзі';

  @override
  String get paywallTrialFeatureAsk => '1 000 пытанняў да Omi у месяц';

  @override
  String get paywallTrialBilledMonthly => 'Аплата штомесяц';

  @override
  String get paywallTrialBilledYearly => 'Аплата штогод';

  @override
  String paywallTrialCta(String price) {
    return 'Пачаць за $price';
  }

  @override
  String get paywallTrialCodeHint => 'Ёсць код Omi Pro? Увядзіце яго на наступным экране.';

  @override
  String get paywallTrialCancelNote => 'Адмяніць у любы час. Без камісій і штрафаў.';

  @override
  String get paywallMonthlyFallbackTitle => 'Пакуль не гатовыя на год?';

  @override
  String paywallMonthlyFallbackTrialBody(int days, String price) {
    return 'Пачніце з месячнага плана. Тыя ж $days дзён бясплатна, потым $price у месяц. Адмяніць можна ў любы момант.';
  }

  @override
  String get paywallMonthlyFallbackTrialCta => 'Паспрабаваць месячны бясплатна';

  @override
  String paywallTrialStarted(int days) {
    return 'Ваш $days-дзённы бясплатны пробны перыяд Omi Pro пачаўся.';
  }

  @override
  String get paywallCancelAnytime => 'Адмяняйце ў любы час.';

  @override
  String get connectAnAgent => 'Падключыць агента';

  @override
  String syncCardSyncingAmount(String amount) {
    return 'Сінхранізацыя $amount аўдыё';
  }

  @override
  String get syncCardSyncingTitle => 'Сінхранізацыя запісаў';

  @override
  String syncStepDownloadingAmount(String done, String total) {
    return 'Спампоўка з Omi · $done з $total';
  }

  @override
  String syncStepUploadingAmount(String done, String total) {
    return 'Загрузка на сервер · $done з $total';
  }

  @override
  String syncCardReadyAmount(String amount) {
    return '$amount гатова да сінхранізацыі';
  }

  @override
  String get syncDetailsTitle => 'Дэталі сінхранізацыі';

  @override
  String get syncDetailsRightNow => 'Цяпер';

  @override
  String get syncDetailsYourOmi => 'Ваш Omi';

  @override
  String get syncDetailsTransferSpeed => 'Хуткасць перадачы';

  @override
  String get syncDetailsWaitingOnOmi => 'Чакае на Omi';

  @override
  String get syncDetailsWaitingOnPhone => 'Чакае на гэтым тэлефоне';

  @override
  String get syncDetailsTranscribing => 'Пераўтварэнне ў тэкст';

  @override
  String get syncDetailsAudioFiles => 'Аўдыяфайлы';

  @override
  String get syncDetailsUploadedFilesAwaitingResults => 'Адпраўленыя файлы ў чаканні вынікаў';

  @override
  String get syncDetailsCopy => 'Скапіяваць дэталі для падтрымкі';

  @override
  String get chatAppsChannelPlanRequired => 'Даступна ў Omi Pro';

  @override
  String chatAppsAtCapacity(String app) {
    return '$app цалкам запоўнены';
  }

  @override
  String get chatAppsJoinWaitlist => 'Далучыцца да спісу чакання';

  @override
  String get chatAppsOnWaitlist => 'Вы ў спісе чакання';

  @override
  String get chatAppsWaitlistJoined => 'Вы ў спісе чакання. Мы паведамім, калі з\'явіцца месца.';

  @override
  String onboardingActCongratsTitle(String name) {
    return 'Усё гатова, $name';
  }

  @override
  String get onboardingActDemoSummary =>
      'Абед з Сэм, якая ў чэрвені пераязджае ў Лісабон. Вы хочаце адправіць прэзентацыю камандзе да пятніцы і купіць малако па дарозе дадому.';

  @override
  String get onboardingActDemoTask1 => 'Адправіць прэзентацыю камандзе да пятніцы';

  @override
  String get onboardingActDemoTask2 => 'Купіць малако па дарозе дадому';

  @override
  String get onboardingActDemoTitle => 'Абед з Сэм';

  @override
  String get onboardingActDictateBody => 'Кажыце па-свойму. Астатняе зробіць Omi.';

  @override
  String get onboardingActDictateBodyOmi => 'Проста гаварыце. Omi слухае.';

  @override
  String get onboardingActDictateExample =>
      'Толькі што паабедаў з Сэм, яна пераязджае ў Лісабон у чэрвені! Нагадай мне адправіць прэзентацыю камандзе да пятніцы і купіць малако па дарозе дадому.';

  @override
  String get onboardingActDictateHint => 'Націсніце галачку, калі скончыце';

  @override
  String get onboardingActDictateTitle => 'Раскажыце Omi пра свой дзень';

  @override
  String get onboardingActIntro => 'Паспрабуем Omi.';

  @override
  String get onboardingActJustNow => 'Толькі што';

  @override
  String get onboardingActMicAllow => 'Дазволіць мікрафон';

  @override
  String get onboardingActMicBody => 'Каб Omi чуў вас, калі вы з ім размаўляеце.';

  @override
  String get onboardingActMicFallbackBody => 'Omi яшчэ не перадае гук. Пакуль скарыстайцеся тэлефонам.';

  @override
  String get onboardingActMicTitle => 'Omi патрэбны мікрафон';

  @override
  String get onboardingActNoAudioOmi => 'Не чуваць Omi. Пераканайцеся, што ён уключаны і побач.';

  @override
  String get onboardingActNoAudioPhone => 'Пакуль вас не чуваць. Паспрабуйце гаварыць крыху гучней.';

  @override
  String get onboardingActNotesLabel => 'Ваш дзень коратка';

  @override
  String get onboardingActPhoneMic => 'Мікрафон тэлефона';

  @override
  String get onboardingActRateTitle => 'Як вам Omi?';

  @override
  String get onboardingActRemembers => 'Omi памятае, каб вам не трэба было';

  @override
  String get onboardingActSavedToTasks => 'Захавана ў вашыя справы';

  @override
  String get onboardingActTasksLabel => 'Omi заўважыў вашы справы';

  @override
  String get onboardingActWriting => 'Падсумоўваем…';

  @override
  String get onboardingActYourWords => 'Вось што вы сказалі';

  @override
  String get onboardingConnectOmi => 'Падключыце Omi';

  @override
  String get onboardingConnectTapToConnect => 'Націсніце на Omi, каб падключыць.';

  @override
  String get waitingRoomTitle => 'Для пачатку патрэбен Omi';

  @override
  String get waitingRoomBody => 'Гэта невялікі кулон, які вы носіце. Ён ператварае размовы ў зводкі і задачы.';

  @override
  String get waitingRoomOrderedTitle => 'Ваш Omi ужо ў дарозе';

  @override
  String get waitingRoomOrderedBody => 'Калі ён прыйдзе, вярніцеся сюды і падключыце яго. Гэта зойме каля хвіліны.';

  @override
  String get waitingRoomArrived => 'Мой Omi прыйшоў';

  @override
  String get waitingRoomStepOrdered => 'Замоўлены';

  @override
  String get waitingRoomTrackOrder => 'Адсачыць заказ';

  @override
  String get waitingRoomTrackOrderDetail => 'Увайдзіце з поштай, якую ўказалі пры заказе';

  @override
  String get onboardingNoOmiYet => 'Яшчэ няма Omi?';

  @override
  String get onboardingOmiNotOrdered => 'Яшчэ не замоўлены';

  @override
  String get onboardingOmiOrdered => 'Omi ужо замоўлены';

  @override
  String get onboardingPermissionTapToFix => 'Націсніце, каб выправіць';

  @override
  String get onTheWayTitle => 'У дарозе';

  @override
  String get onTheWayAlmostReady => 'Амаль гатова';

  @override
  String onTheWayRecordingCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Запісаў: $count',
      one: '1 запіс',
    );
    return '$_temp0';
  }

  @override
  String get activityEmpty => 'Пакуль няма актыўнасці';

  @override
  String get activityNewSemantics => 'Актыўнасць, новыя элементы';

  @override
  String get activityLoadFailed => 'Не ўдалося загрузіць усю вашу актыўнасць';

  @override
  String get activityNewItem => 'Новае';

  @override
  String get activityNeedsAttention => 'Патрабуе ўвагі';

  @override
  String get activityRetryAll => 'Паўтарыць усё';

  @override
  String get activityAttentionStorageUnknownTitle => 'Немагчыма праверыць памяць';

  @override
  String get activityAttentionStorageSubtitle => 'Запісы прыпынены';

  @override
  String get activityAttentionUploadStalledTitle => 'Загрузка спынілася';

  @override
  String activityAttentionUploadRecordings(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Чакаюць $count запісы',
      one: 'Чакае 1 запіс',
    );
    return '$_temp0';
  }

  @override
  String get attentionRerunNotes => 'Стварыць нататкі зноў';

  @override
  String get attentionSummaryFailed => 'Не ўдалося падсумаваць гэту размову';

  @override
  String get activityAttentionSemantics => 'Актыўнасць, патрабуе ўвагі';

  @override
  String connectAgentLastUsed(String time) {
    return 'Апошняе выкарыстанне: $time';
  }

  @override
  String get connectAgentDevelopers => 'Ключы MCP і API для распрацоўшчыкаў';

  @override
  String get connectAgentLoadFailed => 'Не ўдалося загрузіць вашы падключэнні.';

  @override
  String get connectAgentActionFailed => 'Нешта пайшло не так. Паспрабуйце яшчэ раз.';

  @override
  String get connectChatGptTitle => 'Падключыць ChatGPT';

  @override
  String get connectChatGptStepApprove => 'Націсніце «Падключыць», потым увайдзіце ў Omi';

  @override
  String get connectChatGptStepSend => 'Адпраўце паведамленне, якое мы набралі за вас';

  @override
  String get openChatGpt => 'Адкрыць ChatGPT';

  @override
  String get chatGptConnectedEverywhere => 'Падключана на тэлефоне і камп\'ютары';

  @override
  String get tryAskingChatGpt => 'Паспрабуйце спытаць у ChatGPT';

  @override
  String get tryAskingChatGptFooter => 'Націсніце на пытанне, каб адкрыць ChatGPT з ім.';

  @override
  String get chatGptExampleMeetings => 'На што я пагадзіўся на ўчорашніх сустрэчах?';

  @override
  String get chatGptExampleTasks => 'Ператвары мае адкрытыя задачы ў Omi ў план на гэты тыдзень.';

  @override
  String get chatGptExampleGoals => 'Што Omi ведае пра мае мэты?';

  @override
  String get disconnectChatGpt => 'Адключыць ChatGPT';

  @override
  String get disconnectChatGptQuestion => 'Адключыць ChatGPT?';

  @override
  String get disconnectChatGptMessage => 'ChatGPT больш не зможа чытаць вашы ўспаміны, размовы і задачы ў Omi.';

  @override
  String connectAgentNamed(String name) {
    return 'Падключыць $name';
  }

  @override
  String connectAgentKeyCreated(String name) {
    return 'Ключ «$name» створаны';
  }

  @override
  String get connectAgentPrepareFailed => 'Не ўдалося стварыць ключ. Праверце падключэнне і паспрабуйце яшчэ раз.';

  @override
  String get copyPrompt => 'Скапіраваць запыт';

  @override
  String revokeAgentKeyQuestion(String name) {
    return 'Адклікаць ключ $name?';
  }

  @override
  String revokeAgentKeyMessage(String name) {
    return '$name адразу страціць доступ да вашай памяці Omi.';
  }

  @override
  String get reconnect => 'Падключыць зноў';

  @override
  String get chatGptNeedsReconnect => 'Патрабуецца больш доступу. Падключыце зноў, каб выправіць.';

  @override
  String get summaryNotSummarizedYet => 'Яшчэ не падсумавана';

  @override
  String get summaryEmptyStateBody => 'Omi можа ператварыць гэту размову ў агляд, ключавыя моманты і задачы.';

  @override
  String get summaryWithOmi => 'Падсумаваць з Omi';

  @override
  String summaryWithTemplate(String name) {
    return 'Падсумаваць з $name';
  }

  @override
  String get summaryUseDifferentTemplate => 'Выкарыстаць іншы шаблон';

  @override
  String get summaryFromTheTranscript => 'З транскрыпцыі';

  @override
  String get summaryReadFullTranscript => 'Чытаць поўную транскрыпцыю';

  @override
  String get summarySheetTitle => 'Падсумаваць з дапамогай';

  @override
  String get summaryOmiTemplateSubtitle => 'Агляд, ключавыя моманты і задачы';

  @override
  String get summaryYourTemplates => 'Вашы шаблоны';

  @override
  String get summarySuggestedTemplates => 'Прапанаваныя для гэтай размовы';

  @override
  String get summaryBrowseTemplates => 'Праглядзець шаблоны';

  @override
  String get summaryCreateYourOwn => 'Стварыць свой';

  @override
  String get summaryUseForNewConversations => 'Зрабіць гэта прадвызначаным';

  @override
  String get summaryTemplatesLoadFailed => 'Не ўдалося загрузіць вашы шаблоны. Omi усё яшчэ працуе.';

  @override
  String get summaryNoTemplatesYet => 'Вы яшчэ не дадалі ніводнага шаблону. Праглядзіце некалькі або стварыце свой.';

  @override
  String summarySummarizingWith(String name) {
    return 'Падсумоўванне з $name…';
  }

  @override
  String summaryTemplateFailedTitle(String name) {
    return '$name не ўдалося завяршыць';
  }

  @override
  String get summaryTemplateFailedBody => 'Шаблон не вярнуў падсумавання для гэтай размовы.';

  @override
  String get summaryWithOmiInstead => 'Падсумаваць з Omi замест гэтага';

  @override
  String get summaryBusyTitle => 'Усё яшчэ апрацоўваецца';

  @override
  String get summaryBusyBody => 'Omi ужо працуе над гэтай размовай. Падсумаванне з\'явіцца тут, калі будзе гатова.';

  @override
  String get summaryTranscriptionPendingTitle => 'Яшчэ не транскрыбавана';

  @override
  String get summaryTranscriptionPendingBody => 'Падсумаванне з\'явіцца, калі будзе гатовая транскрыпцыя.';

  @override
  String get summaryCheckAgain => 'Праверыць зноў';

  @override
  String get summaryLimitTitle => 'Дасягнуты ліміт падсумаванняў';

  @override
  String get summaryLimitBody => 'За апошнюю гадзіну вы некалькі разоў перастваралі падсумаванні. Паспрабуйце пазней.';

  @override
  String get summaryFailedTitle => 'Не ўдалося падсумаваць';

  @override
  String get summaryProviderQuota => 'Папоўніце баланс у свайго пастаўшчыка ШІ або праверце квоту.';

  @override
  String get summaryProviderRateLimit => 'Ваш пастаўшчык ШІ абмяжоўвае частату запытаў. Паспрабуйце пазней.';

  @override
  String get summaryProviderInvalidKey => 'Абнавіце API-ключ пастаўшчыка ШІ ў наладах.';

  @override
  String get summaryFailedBody => 'Падчас падсумоўвання гэтай размовы нешта пайшло не так.';

  @override
  String get noContentToDisplay => 'Нема зместу для адлюстравання';

  @override
  String get processingTakingLonger => 'Яшчэ апрацоўваецца — гэта доўжыцца даўжэй, чым звычайна.';

  @override
  String get onDeviceAtCapTitle => 'Вы дасягнулі ліміту гэтага месяца';

  @override
  String get onDeviceAtCapBody => 'Omi працягвае запіс. Выберыце, як будзе транскрыбавацца рэшта месяца.';

  @override
  String onDeviceLiveHoursReturn(String date) {
    return 'Вашае выкарыстанне скідаецца $date.';
  }

  @override
  String get onDeviceTranscribeOnPhone => 'Транскрыбаваць на гэтым тэлефоне';

  @override
  String get onDeviceIncluded => 'Уключана';

  @override
  String get onDeviceOptionChargingBody => 'Працуе, пакуль тэлефон зараджаецца.';

  @override
  String get onDeviceUpgradeBody => 'Перайдзіце на Omi Pro для падзелу суразмоўцаў і большай дакладнасці';

  @override
  String get onDeviceAtCapFooter =>
      'У любым выпадку нічога не страціцца. Гэта можна змяніць у Параметры › Транскрыпцыя.';

  @override
  String onDeviceStepOf(int step, int total) {
    return 'Крок $step з $total';
  }

  @override
  String get onDeviceSetupBody =>
      'Omi аднойчы спампоўвае маўленчую мадэль. Пасля гэтага вашы запісы ператвараюцца ў тэкст прама тут і не ўлічваюцца ў выкарыстанне.';

  @override
  String get onDeviceSpeechModel => 'Маўленчая мадэль';

  @override
  String onDeviceMegabytes(String size) {
    return '$size МБ';
  }

  @override
  String onDeviceDownloadingWifi(int percent) {
    return 'Спампоўванне праз Wi-Fi · $percent%';
  }

  @override
  String onDeviceDownloadingPercent(int percent) {
    return 'Спампоўванне · $percent%';
  }

  @override
  String onDeviceTimeLeft(String time) {
    return 'Засталося каля $time';
  }

  @override
  String get onDeviceWaitingForWifi => 'Чаканне Wi-Fi';

  @override
  String get onDeviceDownloadFailed => 'Спампоўванне не завяршылася';

  @override
  String get onDeviceModelNotDownloaded => 'Не спампавана';

  @override
  String onDeviceModelInstalled(String size) {
    return 'Усталявана · $size';
  }

  @override
  String get onDeviceModelUnsupported => 'Пакуль недаступна на гэтым тэлефоне';

  @override
  String get onDeviceSetupKeepRecording => 'Працягвайце запіс, пакуль ідзе спампоўванне. Нішто гэтага не чакае.';

  @override
  String get onDeviceSetupAudioStays => 'Аўдыя застаецца на вашым тэлефоне, пакуль не будзе транскрыбавана.';

  @override
  String get onDeviceWifiOnly => 'Спампоўваць толькі праз Wi-Fi';

  @override
  String get onDeviceDownloadModel => 'Спампаваць маўленчую мадэль';

  @override
  String get onDeviceScheduleTitle => 'Калі транскрыбаваць';

  @override
  String get onDeviceScheduleHeadline => 'Калі Omi транскрыбаваць?';

  @override
  String get onDeviceScheduleBody => 'Вы можаце змяніць гэта ў любы час.';

  @override
  String get onDeviceScheduleCharging => 'Падчас зарадкі';

  @override
  String get onDeviceScheduleChargingBody => 'Стэнаграмы з\'яўляюцца пасля падключэння да зарадкі, звычайна за ноч.';

  @override
  String get onDeviceBatteryAlmostNone => 'Батарэя: амаль нічога';

  @override
  String get onDeviceScheduleHours => 'Кожныя некалькі гадзін';

  @override
  String get onDeviceScheduleHoursBody =>
      'Даганяе кароткімі сеансамі ад батарэі, таму стэнаграмы рэдка адстаюць больш чым на некалькі гадзін.';

  @override
  String onDeviceBatteryPerDay(int percent) {
    return 'Батарэя: каля $percent% у дзень';
  }

  @override
  String get onDeviceScheduleLive => 'Падчас размовы';

  @override
  String get onDeviceScheduleLiveBody => 'Рэгулярна расшыфроўвае, пакуль Omi адкрыта.';

  @override
  String onDeviceBatteryPerHour(int percent) {
    return 'Батарэя: каля $percent% за гадзіну размовы';
  }

  @override
  String onDeviceQueueWaiting(String duration) {
    return '$duration чакае транскрыпцыі';
  }

  @override
  String get onDeviceQueueChargingBody =>
      'Яны будуць гатовыя, калі вы падключыце тэлефон да зарадкі. Запіс працягваецца як звычайна.';

  @override
  String get onDeviceQueueHoursBody => 'Omi даганяе кожныя некалькі гадзін. Запіс працягваецца як звычайна.';

  @override
  String get onDeviceQueueLowBatteryBody =>
      'Чакаецца зарадка, бо батарэя разраджаецца. Запіс працягваецца як звычайна.';

  @override
  String get onDeviceTranscribeNow => 'Транскрыбаваць зараз';

  @override
  String get onDeviceUsesBattery => 'Расходуе батарэю';

  @override
  String get onDeviceTranscribing => 'Транскрыбаванне…';

  @override
  String get onDeviceWaitingForCharger => 'Чакае зарадкі';

  @override
  String get onDeviceWaitingToTranscribe => 'Чакае транскрыпцыі';

  @override
  String get onDeviceWaitingForSetup => 'Захавана, чакае наладжвання';

  @override
  String get onDeviceTranscribedOnIphone => 'Транскрыбавана на гэтым iPhone';

  @override
  String get onDeviceTranscribedOnPhone => 'Транскрыбавана на гэтым тэлефоне';

  @override
  String get onDeviceTranscribedSummarizedOnIphone => 'Транскрыбавана і абагульнена на гэтым iPhone';

  @override
  String get onDeviceSummarizedByCloud => 'Зводку зрабіў Omi Cloud';

  @override
  String get onDeviceWhyPhoneTitle => 'Чаму гэта зроблена на вашым тэлефоне';

  @override
  String get onDeviceWhyLiveHoursUsed =>
      'Вы дасягнулі ліміту гэтага месяца, таму Omi транскрыбаваў гэта на вашым тэлефоне.';

  @override
  String get onDeviceWhySavingLiveHours => 'Вы абралі транскрыбаваць на гэтым тэлефоне, каб зэканоміць выкарыстанне.';

  @override
  String get onDeviceWhySummaryOnPhone => 'Зводка таксама створана на гэтым iPhone.';

  @override
  String get onDeviceWhyNoSummary => 'Для расшыфровак на тэлефоне зводкі выключаны, таму зводкі няма.';

  @override
  String get onDeviceWhyCloudTitle => 'Чаму гэту зводку напісаў Omi Cloud';

  @override
  String get onDeviceWhyCloudIphone =>
      'Гэты iPhone не можа сам ствараць зводкі (для гэтага патрэбны iPhone 15 Pro або навейшы). Стэнаграма створана на вашым тэлефоне, і ў Omi для зводкі адпраўлены толькі яе тэкст. Гэта не ўлічваецца ў ваша выкарыстанне.';

  @override
  String get onDeviceWhyCloudPhone =>
      'Гэты тэлефон не можа сам ствараць зводкі. Стэнаграма створана на вашым тэлефоне, і ў Omi для зводкі адпраўлены толькі яе тэкст. Гэта не ўлічваецца ў ваша выкарыстанне.';

  @override
  String get onDeviceRedoWithCloud => 'Перарабіць у Omi Cloud';

  @override
  String get onDeviceRedoHint => 'Перайдзіце на Omi Pro для падзелу суразмоўцаў і большай дакладнасці';

  @override
  String get onDeviceKeepEverything => 'Без зводак для расшыфровак на тэлефоне';

  @override
  String get onDeviceKeepEverythingSubtitle =>
      'Для расшыфровак на тэлефоне зводкі не ствараюцца аўтаматычна. Omi па-ранейшаму можа атрымліваць гук пры расшыфроўцы ў рэальным часе і воблачнай сінхранізацыі, а тэкст у чаце, пры праўках і пасля выключэння гэтай налады.';

  @override
  String get onDeviceAfterLiveHours => 'Калі вы дасягнеце ліміту';

  @override
  String get onDeviceWhen => 'Калі';

  @override
  String get onDeviceSummaries => 'Зводкі';

  @override
  String get onDeviceSummariesOnIphone => 'На гэтым iPhone';

  @override
  String get onDeviceSummariesCloud => 'Праз Omi Cloud';

  @override
  String get onDeviceSaveLiveHours => 'Заўсёды транскрыбаваць на гэтым тэлефоне';

  @override
  String get onDeviceSaveLiveHoursSubtitle => 'Эканоміць выкарыстанне. Без пазнак дыктараў.';

  @override
  String get onDeviceOnThisPhone => 'На гэтым тэлефоне';

  @override
  String get onDeviceAudioWaiting => 'Аўдыя ў чарзе на тэлефоне';

  @override
  String get onDeviceRemoveModel => 'Выдаліць маўленчую мадэль';

  @override
  String get onDeviceRemoveModelTitle => 'Выдаліць маўленчую мадэль?';

  @override
  String get onDeviceRemoveModelMessage =>
      'Запісы будуць чакаць на гэтым тэлефоне, пакуль вы не спампуеце яго зноў або не скінецца выкарыстанне.';

  @override
  String get onDeviceRemove => 'Выдаліць';

  @override
  String get onDeviceFinishSetupTitle => 'Завяршыце наладжванне, каб убачыць стэнаграмы';

  @override
  String get onDeviceFinishSetupBody =>
      'Вы дасягнулі ліміту гэтага месяца. Omi працягвае запісваць і захоўваць аўдыя на вашым тэлефоне. Спампуйце маўленчую мадэль, і яна наздожа.';

  @override
  String onDeviceDownloadSize(String size) {
    return 'Спампоўка $size';
  }

  @override
  String get onDeviceUnsupportedBody =>
      'Гэты тэлефон пакуль не можа запускаць маўленчую мадэль. Аўдыя застаецца захаваным, пакуль не скінецца выкарыстанне або вы не абновіце план.';

  @override
  String get onDeviceEntrySubtitle => 'Калі дасягнеце ліміту, транскрыбуйце на гэтым тэлефоне';

  @override
  String onDeviceMeterLineShort(int percent, String reset) {
    return '$percent% выкарыстана · $reset';
  }

  @override
  String onDeviceMeterLineHours(int percent, int hours, String reset) {
    return '$percent% выкарыстана · засталося каля $hours гадзін запісу · $reset';
  }

  @override
  String get onDeviceGetMoreUsage => 'Атрымайце больш выкарыстання';

  @override
  String onDeviceGettingSpeechReady(int percent) {
    return 'Падрыхтоўка маўлення · $percent%';
  }

  @override
  String heldAudioRecordingTitle(String time) {
    return 'Запіс, $time';
  }

  @override
  String heldAudioRecordingSubtitle(String duration) {
    return '$duration · Чакае расшыфроўкі';
  }

  @override
  String get heldAudioLiveTitle => 'Воблачная расшыфроўка прыпынена';

  @override
  String get heldAudioLiveBody => 'Вы дасягнулі ліміту гэтага месяца. Omi працягвае запіс.';

  @override
  String heldAudioRecordedSinceLimit(int minutes) {
    return '$minutes хв запісана пасля ліміту';
  }

  @override
  String heldAudioWaiting(String duration) {
    return '$duration у чаканні';
  }

  @override
  String heldAudioCardTitle(String duration) {
    return '$duration чакае транскрыпцыі';
  }

  @override
  String heldAudioAndMore(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'і яшчэ $count',
      one: 'і яшчэ 1',
    );
    return '$_temp0';
  }

  @override
  String get heldAudioRecovering => 'Транскрыбуем вашы запісы ў чаканні';

  @override
  String get processingPaused => 'Апрацоўка прыпынена. Вы дасягнулі ліміту на гэты месяц.';

  @override
  String get processingStored => 'Вашыя запісы захаваны на потым.';

  @override
  String processingEstimate(String duration, String percent) {
    return '$duration, $percent% часу за гэты месяц.';
  }

  @override
  String get processingNewestFirst =>
      'Спачатку апрацуем найноўшыя запісы ў межах даступнага ліміту. Астатнія будуць чакаць.';

  @override
  String get processingProgress => 'Апрацоўваем запісы ў чаканні…';

  @override
  String get waitingForTranscriptionAllowance => 'Чакаем даступнага ліміту транскрыпцыі';

  @override
  String get processingDeferred => 'Чакае апрацоўкі';

  @override
  String processingCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count размоў у чаканні',
      one: '1 размова ў чаканні',
    );
    return '$_temp0';
  }

  @override
  String playbackPartialAudioSaved(String saved, String total) {
    return 'Захавана $saved з $total аўдыя';
  }

  @override
  String get activityAttentionLinkStalledSubtitle => 'Omi працягвае запіс';

  @override
  String get episodeNow => 'Зараз';

  @override
  String episodeLiveFor(String duration) {
    return 'Наўпрост · $duration';
  }

  @override
  String episodeMomentsCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count момантаў',
      one: '1 момант',
    );
    return '$_temp0';
  }

  @override
  String get episodeMoments => 'Моманты';

  @override
  String get episodeFollowUps => 'Наступныя крокі';

  @override
  String get episodeOpenTranscript => 'Адкрыць расшыфроўку';

  @override
  String get episodeSoFar => 'Пакуль што';

  @override
  String get episodeUpdatedJustNow => 'Абноўлена толькі што · поўныя нататкі ў канцы';

  @override
  String episodeUpdatedMinutesAgo(int minutes) {
    return 'Абноўлена $minutes хв таму · поўныя нататкі ў канцы';
  }

  @override
  String get episodeNotesUnavailable => 'Бягучыя нататкі не абнаўляюцца. Пакуль праглядзіце расшыфроўку.';

  @override
  String episodeCaptureFor(String duration) {
    return 'Запіс · $duration';
  }

  @override
  String get episodePrevious => 'Папярэдні эпізод';

  @override
  String captureChunksPending(int pending) {
    return 'Чакаюць фрагменты: $pending';
  }

  @override
  String get episodeNotesSoon => 'Нататкі з’явяцца пасля першых хвілін размовы.';

  @override
  String get episodeWrapUpNow => 'Завяршыць зараз';

  @override
  String get episodeWrapsUpHint => 'Omi завершыць гэта, калі вы пяройдзеце да іншага';

  @override
  String episodeTaskCaptured(String text) {
    return 'Задача заўважана: $text';
  }

  @override
  String episodeReminderCaptured(String text) {
    return 'Напамін заўважаны: $text';
  }

  @override
  String episodeTaskSaved(String text) {
    return 'Задача захавана: $text';
  }

  @override
  String episodeAddingFromOmi(String duration) {
    return 'дадаецца $duration з вашага Omi';
  }

  @override
  String get episodeListeningNow => 'Слухае зараз';

  @override
  String get deviceHeardToday => 'Пачута сёння';

  @override
  String get deviceToSync => 'чакае сінхранізацыі';

  @override
  String get deviceRightNow => 'Цяпер';

  @override
  String deviceLiveEpisode(String duration) {
    return 'Жывы эпізод · $duration';
  }

  @override
  String get deviceCatchingUp => 'Даганяе';

  @override
  String deviceCatchingUpProgress(int done, int total) {
    return '$done з $total хв';
  }

  @override
  String get deviceControls => 'Кіраванне';

  @override
  String homeBackgroundLine(String items) {
    return 'Таксама: $items';
  }

  @override
  String get deviceOnboardingPressButtonTitle => 'Націсніце кнопку на Omi';

  @override
  String get deviceOnboardingPressButtonSubtitle => 'Адзін кароткі націск. Потым спытайце што заўгодна.';

  @override
  String get deviceOnboardingAskNowTitle => 'Задайце пытанне';

  @override
  String get deviceOnboardingAskNowSubtitle => 'Скажыце ўслых. Omi слухае.';

  @override
  String get deviceOnboardingPressAgainHint => 'Гатова? Націсніце кнопку яшчэ раз, каб адправіць.';

  @override
  String trialUpsellTitle(int days) {
    return 'Паспрабуйце Omi Pro бясплатна $days дзён';
  }

  @override
  String get trialUpsellCardNote => 'Каб пачаць, дадайце картку. Сёння вы нічога не плаціце.';

  @override
  String trialUpsellRenewalTerms(int days) {
    return 'Праз $days дзён пачнецца платны план па цане ніжэй, калі вы не адменіце раней. Адмяніць можна ў «Параметры > План і выкарыстанне».';
  }

  @override
  String trialUpsellClaim(int days) {
    return 'Атрымаць $days дзён пробна';
  }

  @override
  String settingsUpgradeTrialSubtitle(int days) {
    return 'Пачніце бясплатны перыяд на $days дзён';
  }

  @override
  String get pairingPowerOnTitle => 'Уключыце свой Omi';

  @override
  String get pairingPowerOnSubtitle => 'Націсніце кнопку адзін раз і трымайце побач з тэлефонам.';

  @override
  String get walkthroughBackgroundRecordingNote => 'Гатова. Omi будзе запісваць вашы размовы ў фоне.';

  @override
  String get noThanks => 'Не, дзякуй';

  @override
  String get recapInTheBackground => 'У фоне';

  @override
  String retentionOfferAccept(int percent) {
    return 'Застацца са зніжкай $percent%';
  }

  @override
  String retentionOfferBody(String price, int months) {
    return 'Застаньцеся і плаціце $price у месяц на працягу $months месяцаў.';
  }

  @override
  String retentionOfferApplied(int percent, int months) {
    return 'Гатова. Зніжка $percent% на $months месяцы.';
  }

  @override
  String get othersSpeakerLabel => 'Іншыя';

  @override
  String get livePreviewListening => 'Listening… words appear here as you speak.';

  @override
  String get livePreviewStarting => 'Starting live preview…';

  @override
  String get openLoopAnswerDone => 'Гатова';

  @override
  String get openLoopAnswerRemind => 'Нагадаць пазней';

  @override
  String get openLoopAnswerDrop => 'Адкінуць';

  @override
  String get syncRejectionInvalidDate => 'Несапраўдная дата запісу';

  @override
  String get syncDeleteKeptUploading => 'Некаторыя часткі ўсё яшчэ выгружаюцца і былі захаваны';

  @override
  String get syncRejectionServer => 'Адхілена серверам';

  @override
  String get syncRejectionTooLarge => 'Занадта вялікі';

  @override
  String get syncCardUploadsPaused => 'Выгрузка часова прыпынена. Яна аўтаматычна адновіцца.';

  @override
  String episodeContinues(Object title) {
    return 'Працяг «$title»';
  }

  @override
  String episodeLiveSince(Object time) {
    return '· з $time';
  }

  @override
  String get episodeNotesStartWithTranscript => 'Нататкі з’явяцца, калі прыбудзе канчатковая расшыфроўка.';

  @override
  String livePreviewBehind(Object duration) {
    return 'Канчатковая расшыфроўка адстае прыблізна на $duration';
  }

  @override
  String get livePreviewCatchingUp => 'Канчатковая расшыфроўка даганяе';

  @override
  String get livePreviewNoEngineBody => 'Вашы словы з’явяцца тут праз хвіліну-две пасля таго, як вы іх вымовіце.';

  @override
  String get livePreviewOnPhoneDivider => 'Толькі што, на гэтым тэлефоне';

  @override
  String get livePreviewTurnOnLiveText => 'Уключыць жывы тэкст';

  @override
  String get onTheWayUploadsByItself => 'Загрузка ідзе аўтаматычна. Размовы з\'яўляюцца па меры прыбыцця запісаў.';

  @override
  String get onTheWayUploadsWhenOnline =>
      'Загрузка ідзе аўтаматычна, калі вы зноў будзеце онлайн. Размовы з\'яўляюцца па меры прыбыцця запісаў.';

  @override
  String get onTheWayDayUploading => 'Загружаецца';

  @override
  String get onTheWayDayNext => 'Наступныя';

  @override
  String get onTheWayDayQueued => 'У чарзе';

  @override
  String get onTheWayNoDate => 'Без даты';

  @override
  String get onTheWayFootnote =>
      'Запісы, якія не ўдалося загрузіць, працягнуць спробы ў фонавым рэжыме. Пра ўсё, што мы не зможам пераўтварыць у тэкст, нам паведамяць аўтаматычна.';

  @override
  String deleteLocalRecordingsWarning(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          '$count запісаў яшчэ не загружаны. Калі выдаліць іх цяпер, яны будуць страчаны — пакіньце праграму адкрытай, каб завяршыць загрузку.',
      one:
          'Адзін запіс яшчэ не загружаны. Калі выдаліць яго цяпер, ён будзе страчаны — пакіньце праграму адкрытай, каб завяршыць загрузку.',
    );
    return '$_temp0';
  }

  @override
  String get deleteConfirmGraceSubtitle => 'Перш чым сысці, даведайцеся, што будзе з вашымі данымі.';

  @override
  String get deletePauseConfirmation => 'Omi прыпынены. Аднавіць запіс можна ў любы час.';

  @override
  String deleteProcessingKept(int count, int days) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count запісаў яшчэ апрацоўваюцца. Яны будуць захоўвацца ў вашым акаўнце яшчэ ',
      one: '1 запіс яшчэ апрацоўваецца. Ён будзе захоўвацца ў вашым акаўнце яшчэ ',
    );
    String _temp1 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: '$days дзён.',
      one: '1 дзень.',
    );
    return '$_temp0$_temp1';
  }

  @override
  String deleteDataErasedAfterDays(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: 'Вашы ўспаміны і размовы будуць выдалены праз $days дзён.',
      one: 'Вашы ўспаміны і размовы будуць выдалены праз 1 дзень.',
    );
    return '$_temp0';
  }

  @override
  String get deleteAppsDisconnectImmediately => 'Вашы праграмы і інтэграцыі будуць адключаны адразу.';

  @override
  String get deleteSubscriptionImmediately => 'Ваша падпіска будзе адменена адразу.';

  @override
  String get deleteRestoreTitle => 'Ваш уліковы запіс чакае выдалення';

  @override
  String get deleteRestoreSubtitle => 'Перадумалі? Аднавіце ўліковы запіс, пакуль яго не выдалілі.';

  @override
  String get deleteRestoreKeepData => 'Аднавіце свае ўспаміны і размовы.';

  @override
  String get deleteRestoreBillingNotice =>
      'Падпіска застанецца скасаванай. Пасля аднаўлення зноў падключыце праграмы і інтэграцыі.';

  @override
  String deleteRestoreDaysRemaining(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: 'У вас засталося $days дзён, каб аднавіць ваш рахунак.',
      one: 'У вас застаўся 1 дзень, каб аднавіць ваш рахунак.',
    );
    return '$_temp0';
  }

  @override
  String get deleteRestoreButton => 'Аднавіць мой уліковы запіс';

  @override
  String get deleteFinishButton => 'Завяршыць выдаленне';

  @override
  String get deleteFinishNowButton => 'Выдаліць мой уліковы запіс цяпер';

  @override
  String get deleteFinishNowWarning =>
      'Пасля гэтага аднаўленне будзе немагчымае. Ваш уліковы запіс і запісы будуць выдалены назаўжды.';

  @override
  String get deleteRestoreLessThanDayRemaining => 'У вас засталося менш за дзень, каб аднавіць ваш рахунак.';

  @override
  String get deleteFinishNowTitle => 'Выдаліць ваш рахунак?';

  @override
  String get syncHealthAlerts => 'Апавяшчэнні пра стан сінхранізацыі';

  @override
  String get syncHealthAlertsDescription => 'Апавяшчаць, калі запісы Omi не сінхранізуюцца больш за суткі';

  @override
  String get syncStallAlertTitle => 'Omi не сінхранізуецца';

  @override
  String syncStallAlertBody(int hours) {
    return 'Запісы з вашага Omi не сінхранізаваліся больш за $hours гадзін. Адкрыйце Omi, каб праверыць падключэнне прылады.';
  }

  @override
  String get activityAttentionSyncStalledTitle => 'Omi не сінхранізуецца';

  @override
  String activityAttentionSyncStalledSubtitle(int hours) {
    return 'Запісы не сінхранізаваліся больш за $hours гадзін';
  }

  @override
  String get yearlySwitchTitle => 'Перайсці на гадавы';

  @override
  String yearlySwitchRowSavings(String amount) {
    return 'Зэканомце $amount за год';
  }

  @override
  String yearlySwitchHomeTitle(String amount) {
    return 'Зэканомце $amount за год з гадавой аплатай';
  }

  @override
  String yearlySwitchFirstYearHeadline(String monthly) {
    return 'Штогод: $monthly/мес у першы год';
  }

  @override
  String yearlySwitchFirstYearBilled(String price, String yearly) {
    return 'Аплата раз у год: $price за першы год, потым $yearly у год';
  }

  @override
  String get yearlySwitchHomeSubtitle => 'Той жа план, аплата раз на год';

  @override
  String get yearlySwitchPlanLabel => 'План';

  @override
  String yearlySwitchPlanValue(String plan, String price) {
    return '$plan, $price за год';
  }

  @override
  String get yearlySwitchFirstYearLabel => 'Першы год';

  @override
  String yearlySwitchFirstYearValue(String monthly, String price) {
    return '$monthly/мес, $price раз у год';
  }

  @override
  String get yearlySwitchDueToday => 'Да аплаты сёння';

  @override
  String get yearlySwitchRenews => 'Падаўжэнне';

  @override
  String yearlySwitchRenewsAt(String date, String price) {
    return '$date за $price';
  }

  @override
  String get yearlySwitchCreditNote => 'Уключае крэдыт за астатак гэтага месяца.';

  @override
  String get yearlySwitchDeclined => 'Аплата адхілена. Вы застаяцеся на штомесячнай аплаце.';

  @override
  String get yearlySwitchFailed => 'Не ўдалося перайсці. Вы застаяцеся на штомесячнай аплаце.';

  @override
  String get yearlySwitchPreviewFailed => 'Не ўдалося загрузіць цану.';

  @override
  String get yearlySwitchUnavailable => 'Гадавая аплата зараз недаступная для вашага плана.';

  @override
  String get yearlySwitchDoneTitle => 'Цяпер у вас гадавая аплата';

  @override
  String yearlySwitchDoneBody(String amount, String date) {
    return 'Сёння спісана $amount. Падаўжэнне $date.';
  }

  @override
  String chatAppsWaitingMessageIn(String app) {
    return 'Адпраў паведамленне ў праграме $app. Гэты экран абновіцца, як толькі Omi яго атрымае.';
  }

  @override
  String chatAppsCodeExpiredMessageIn(String app) {
    return 'Атрымай новы код і адпраў яго з праграмы $app.';
  }

  @override
  String get episodeWritingNotes => 'Пішам нататкі…';

  @override
  String get homeStepTranscribing => 'Расшыфроўваем…';

  @override
  String get episodeWritingNotesDetail => 'Спачатку завяршаем транскрыпцыю. Можаце пакінуць гэту старонку.';

  @override
  String episodeCoversUpTo(Object time) {
    return 'Ахоплівае да $time · поўныя нататкі пасля завяршэння';
  }

  @override
  String liveTranscribedUpTo(Object time) {
    return 'Транскрыбавана да $time';
  }

  @override
  String liveAudioSaved(Object duration) {
    return 'Захавана $duration';
  }

  @override
  String get liveAudioSavedDetail => 'Удзельнікі і канчатковая транскрыпцыя з\'явяцца тут падчас загрузкі.';

  @override
  String get searchNoiseFilter => 'Кароткія кліпы';

  @override
  String reviewChangeConversationCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Размоў: $count',
      one: '1 размова',
    );
    return '$_temp0';
  }

  @override
  String reviewChangePlaceCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Месцаў: $count',
      one: '1 месца',
    );
    return '$_temp0';
  }

  @override
  String reviewChangeShowAll(int count) {
    return 'Паказаць усе ($count)';
  }

  @override
  String get reviewChangeSeeEvidence => 'Паказаць доказы';

  @override
  String get reviewChangeViewTask => 'Адкрыць задачу';

  @override
  String get dreamReportShadowBanner =>
      'Рэжым папярэдняга прагляду: Dream паказвае, што б змяніў, але ў вашым акаўнце пакуль нічога не мяняецца.';

  @override
  String dreamReportStats(int records, int tokens) {
    return 'Прачытана элементаў: $records · токенаў: $tokens';
  }

  @override
  String get dreamReportFeedback => 'Адпраўлена камандзе Omi';

  @override
  String dreamReportPasses(int count, int limit) {
    return '$count з $limit запускаў сёння';
  }

  @override
  String dreamReportQueued(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count змены чакаюць',
      one: '1 змена чакае',
      zero: 'Няма змен у чаканні',
    );
    return '$_temp0';
  }

  @override
  String dreamReportDropped(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count больш старыя змены прапушчаны',
      one: '1 больш старая змена прапушчана',
    );
    return '$_temp0';
  }

  @override
  String dreamReportPrivacyHeld(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count справаздачы затрыманы з меркаванняў прыватнасці',
      one: '1 справаздача затрымана з меркаванняў прыватнасці',
    );
    return '$_temp0';
  }

  @override
  String get syncStepLabelDownload => 'Omi → тэлефон';

  @override
  String get syncStepLabelUpload => 'Загрузка';

  @override
  String get syncStepLabelTranscribe => 'Расшыфроўка';

  @override
  String get syncDetailsForSupport => 'Для падтрымкі';

  @override
  String get episodeOnDeviceNotesFootnote =>
      'Ствараюцца на вашым тэлефоне, пакуль вы гаварыце. Поўныя нататкі з’явяцца разам з канчатковай расшыфроўкай.';

  @override
  String get episodeOnThisPhone => 'На гэтым тэлефоне';

  @override
  String get livePreviewNoEngineTitle => 'Бяспечны запіс';

  @override
  String get onTheWayDetailsForSupport => 'Падрабязнасці для падтрымкі';

  @override
  String homeNoiseFoldHidden(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Схаваныя кароткія запісы: $count',
      one: '1 кароткі запіс схаваны',
    );
    return '$_temp0';
  }

  @override
  String get homeNoiseFoldShow => 'Паказаць';

  @override
  String homeNoiseFoldHide(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Схаваць кароткія запісы: $count',
      one: 'Схаваць 1 кароткі запіс',
    );
    return '$_temp0';
  }

  @override
  String get speakerWholeRecording => 'Ужыць да ўсяго запісу';

  @override
  String get speakerSelectionChanged => 'Дакладчык змяніўся. Выберыце радкі зноў.';

  @override
  String speakerRenameIssue(String reason) {
    String _temp0 = intl.Intl.selectLogic(
      reason,
      {
        'limit': 'Запіс занадта вялікі. Выберыце менш радкоў у адной размове.',
        'partial': 'Некаторыя радкі захаваны. Выберыце астатнія і паспрабуйце зноў.',
        'other': 'Некаторыя радкі захаваны. Выберыце астатнія і паспрабуйце зноў.',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerRecordingCoverage(String state, int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Перайменавана $count радкоў толькі ў даступных размовах.',
      one: 'Перайменавана 1 радкоў толькі ў даступных размовах.',
    );
    String _temp1 = intl.Intl.selectLogic(
      state,
      {
        'scope': 'Іншыя радкі гэтага голасу (ахоп запісу не пацверджаны)',
        'other': '$_temp0',
      },
    );
    return '$_temp1';
  }

  @override
  String get episodeFinishingUp => 'Завяршаем…';

  @override
  String get buildAndShareApp => 'Стварыце і раздзеліцеся сваім дадатком';

  @override
  String get membersAndCounting => '8000+ членаў і больш.';

  @override
  String get privacyIntro =>
      'У Omi мы адданы абаронцы вашай прыватнасці. Гэта старонка дазваляе вам кантраляваць, як вашы дадзеныя захоўваюцца і выкарыстоўваюцца.';

  @override
  String get dataProtectionDesc =>
      'Вашы дадзеныя абаронены па змаўчанні сільным шыфраваннем. Прагледзьце ваш параметры і адносныя вариянты прыватнасці ніжэй.';

  @override
  String get transcriptionConfig => 'Наладзіць пастаўшчыка STT';

  @override
  String get importDataConfig => 'Імпартаваць дадзеныя з іншых крыніц';

  @override
  String get understandingSubtitle => 'Слоў разумена з вашых размоў.';

  @override
  String get rememberingSubtitle => 'Факты і дэталі запамінаны для вас.';

  @override
  String get debugLogsDesc => 'Дапамагае дыягнаставаць праблемы';

  @override
  String get deleteKnowledgeGraphMessage =>
      'Гэта выдаліць усе вывераныя дадзеныя графа ведаў (вузлы і звязкі). Вашы арыгінальныя ўспаміны заставаюцца бяспечныя. Граф будзе перабудаваны з часам або пры наступным запыце.';

  @override
  String get deleteKnowledgeGraphDesc => 'Ачысціць усе вузлы і звязкі';

  @override
  String get enhanceTranscriptAccuracyDesc =>
      'Па меры палепшэння нашай мадэлі, мы можам забяспечыць лепшыя вынікі транскрыпцыі для вашых запісаў.';

  @override
  String get bestInClassTranscription => 'Лепшая ў сваім класе расшыфроўка без наладкі';

  @override
  String get optimizedForConversation => 'Аптымізавана для разговора';

  @override
  String get highAccuracy => 'Высокая дакладнасць';

  @override
  String get privacyFirst => 'Прыватнасць наперш';

  @override
  String get keepGoing => 'Прадоўжайце, вы робіце адлічна';

  @override
  String get personalGrowthJourney => 'Ваш персаніфічны шлях росту з AI, які слухае кожнае вашае слова.';

  @override
  String get memoryAllowUse => 'Дазволіць выкарыстанне';

  @override
  String get memoryDontUse => 'Не выкарыстоўваць';

  @override
  String get alwaysInContext => 'Заўсёды ў кантэксце';

  @override
  String get firmwareBatteryAbove15 => 'Батарэя вышэй за 15%';

  @override
  String get configureSttProvider => 'Наладзьце пастаўшчыка STT';

  @override
  String get clearAllNodesAndConnections => 'Очыстіць усе вузлы і злучэнні';

  @override
  String get welcomeToOmiDescription =>
      'Вітаем у Omi! Ваш AI асістэнт готаў дапамагаць вам з разнамовамі, задачамі і многім іншым.';

  @override
  String get conversationsProcessedAutomatically => 'Разнамовы апрацоўваюцца аўтаматычна';

  @override
  String get getInsightsInstantly => 'Атрымаць ўгледзінаў і рэзюмаў танічна';

  @override
  String get dailyScoreDescription => 'Оценка, чтобы помочь вам лучше\nсосредоточиться на исполнении.';

  @override
  String get startConversation => 'Пачніце разнамову і дайце чарадзэйству пачаціся';

  @override
  String get wearableAiCompanion => 'Надзеваны AI асістэнт';

  @override
  String get organizeAndControlMemories => 'Арганізуйце і кіруйце вашымі памяткамі';

  @override
  String get setAllMemoriesToPrivate => 'Установіць усе памяткі на прыватны доступ';

  @override
  String get setAllMemoriesToPublic => 'Установіць усе памяткі на публічны доступ';

  @override
  String get selectPreferredLanguageForBestExperience => 'Выберыце вашу аддаленую мову для лепшага вопыту Omi';

  @override
  String get enableFeaturesForBestExperience => 'Ўключыце функцыі для лепшага вопыту Omi на вашым прыладзе.';

  @override
  String get deliveryTimeDescription => 'Когда атрымаць вашу щодзённую зводку';

  @override
  String get configureSTTProvider => 'Наканфігуйце пастаўшчыка STT';

  @override
  String get setConversationEndDescription => 'Ўстаноўце, калі размовы аўтаматычна заканчваюцца';

  @override
  String get clearNodesDescription => 'Очысціць ўсе вузлы і злучэнні';

  @override
  String get deleteKnowledgeGraphWarning =>
      'Гэта выдаліць ўсе вывядзеныя даныя графа ведаў. Вашы асноўныя спогады застаюцца бяспечны.';

  @override
  String get createAndShareYourApp => 'Стварыце і дзяліцеся вашым прыкладаннем';

  @override
  String get e2eeDescription =>
      'Шыфраванне ад канца да канца - гэта золаты стандарт для прыватнасці. Калі ўключана, вашы даныя шыфруюцца на вашым прыладзе да адпраўкі на нашы серверы. Гэта азначае, што ніхто, нават Omi, не можа атрымаць доступ да вашага змесціва.';

  @override
  String get secureEncryptionDescription =>
      'Вашы даныя шыфруюцца з ключом, адзінкавым для вас на нашых серверах, размешчаны на Google Cloud. Гэта азначае, што ваше сыра змесціва недаступна ніхто, уключаючы персонал Omi або Google, непасрэдна з базы даных.';

  @override
  String get e2eeCardDescription =>
      'Ўключыце для максімальнай бяспекі, дзе толькі вы можаце мець доступ да вашых даных. Клацніце для больш дэталяў.';

  @override
  String get yourOmiUnleashed => 'Ваш Omi, далі. Прайсцяце неабмежавана для бясконцых магчымасцей.';

  @override
  String get privacyIntroText =>
      'У Omi мы вельмі цэнім вашу прыватнасць. Мы хочам быць прозрыстымі адносна дадзеных, якія мы збіраем, і як мы іх выкарыстоўваем для палепшэння нашага прадукту для вас. Вось што вам трэба ведаць:';

  @override
  String get commitmentText =>
      'Мы зацвёрджаны выкарыстоўваць дадзеныя, якія мы збіраем, толькі для палепшэння Omi. Ваша прыватнасць і даверыгу нам вельмі важныя.';

  @override
  String get thankYouText =>
      'Дзякуем, што вы каристальнік Omi. Калі ў вас ёсць якія-либо пытанні або ўзнікаюць праблемы, не вагайцеся звяртацца да нас team@basedhardware.com.';

  @override
  String get knowledgeGraphDeleteDescription =>
      'Гэта удаліт усе дадзеныя дэрыванага графа ведаў (вузлы і злучэнні). Ваша арыгінальная память застанецца ў безпеце. Граф будзе адбудаваны з часам або пры наступным запыце.';

  @override
  String get howPeopleWorks =>
      'Як толькі чалавек створаны, вы можаце перайсці да транскрыпцыі разговора і прызначыць яму іх адпаведныя сегменты, гэта дозваліт Omi распазнаваць іх мову!';

  @override
  String get buildAndShareYourCustomApp => 'Постаў і дзелісь сваім адмысловым прыкладаннем';

  @override
  String get onboardingChooseYourPreference => 'Выберыце ваш перавагу';

  @override
  String get onboardingGrantRequiredAccess => 'Прадаць патрэбны доступ';

  @override
  String get apiEnvironmentDescription => 'Выберыце, да якога бэкэнда падключыцца';

  @override
  String get phoneCallsUpsellFeature4 => 'Ваш вызовы астаюцца прыватнымі і бяспечнымі';

  @override
  String get omisStorageDesc =>
      'Калі вашы Omi не злучаны з вашым тэлефонам, ён захоўвае аўдыё адзінаў у абрана пам\'яці прыстасавання. Вы ніколі не страчаеце запіс.';

  @override
  String get permissionsSetupDescription => 'Уключыце некалькі дазволаў, каб Omi мог адкрыць свайна магію.';

  @override
  String get architectSubtitle => 'AI для прафесіяналаў — тысячы чатаў + агентная аўтаматызацыя';

  @override
  String syncCardProgressOf(int current, int total) {
    return '$current з $total';
  }

  @override
  String get newestFirst => 'Спачатку новыя';

  @override
  String get backgroundModeNote => 'Пакуль працуе толькі з прыладамі Omi і пастаянна ўдасканальваецца.';

  @override
  String conversationsNotCapturedCount(int count) {
    return 'Не запісана ($count)';
  }

  @override
  String get speakerTagPromptSubtitle => 'Хуткая праверка галасоў за апошнія два дні';

  @override
  String transcriptionsPendingCount(int count) {
    return 'Транскрыпцый у чаканні $count';
  }

  @override
  String get captureRecoveryBanner => 'Omi не перадае гук — націсніце, каб падключыцца зноў';

  @override
  String get capturePendantDisconnectedDetail =>
      'Кулон страціў сувязь з гэтым тэлефонам. Omi перападключыцца сам, калі кулон уключаны і побач. Усё, што запісана да гэтага, захавана.';

  @override
  String get capturePendantDisconnectedShort => 'Omi перападключыцца сам';

  @override
  String pinPersonSubtitle(String name) {
    return 'Захаваць $name і чакаць у вашых размовах';
  }

  @override
  String get pinPersonHonestLine => 'Omi пытаецца, перш чым супаставіць падобныя галасы.';

  @override
  String speakerTagPromptHintConfirm(String name) {
    return '«Так» павышае ўпэўненасць у $name.';
  }

  @override
  String get localCopiesSection => 'Лакальныя копіі';

  @override
  String get forYou => 'Для вас';

  @override
  String get stopThese => 'Спыніць гэта';

  @override
  String get addToTasks => 'Дадаць у задачы';

  @override
  String get showInTranscript => 'Паказаць у расшыфроўцы';

  @override
  String tentativeTaskDueDate(String date) {
    return 'Тэрмін прыблізна $date';
  }

  @override
  String tentativeTaskDueDateSemantics(String date) {
    return 'Меркаваны тэрмін $date';
  }

  @override
  String get openTask => 'Адкрыць задачу';

  @override
  String get completeTask => 'Завяршыць задачу';

  @override
  String get reopenTask => 'Адкрыць задачу нанова';

  @override
  String get addingToTasks => 'Дадаецца ў задачы';

  @override
  String get taskAddedToTasks => 'Задача створана';

  @override
  String get completedStatus => 'Завершана';

  @override
  String get notCompletedStatus => 'Чакаючыя';

  @override
  String get referralAffiliate => 'Партнёрская праграма';

  @override
  String get referralCampaignTerms =>
      'Сябры атрымліваюць зніжку 10% на прылады Omi. Пакупкі першых 2 розных сяброў адкрываюць 2 месяцы Pro, пакупкі наступных 3 розных сяброў — яшчэ 3. Да 5 сяброў і 5 месяцаў.';

  @override
  String referralMilestone(int months, int count, int target) {
    return '$months мес. Pro · $count/$target пакупак';
  }

  @override
  String get referralClaim => 'Атрымаць узнагароду';

  @override
  String referralClaimed(int months) {
    return 'Атрымана $months мес. Pro';
  }

  @override
  String get referralRewardPending => 'Узнагарода захоўваецца да заканчэння платнай падпіскі.';

  @override
  String get referralCampaignTitle => 'Запрашайце ў Omi. Атрымлівайце Pro бясплатна.';

  @override
  String get referralCampaignSubtitle => 'Ім зніжка 10% на Omi. Вам да 5 месяцаў Pro.';

  @override
  String get referralShareInvite => 'Падзяліцца запрашэннем';

  @override
  String get referralYourRewards => 'Вашы ўзнагароды';

  @override
  String get referralRewardFirstTitle => '2 месяцы Pro';

  @override
  String get referralRewardFirstDetail => 'Калі 2 сябры купяць Omi';

  @override
  String get referralRewardSecondTitle => 'Яшчэ 3 месяцы';

  @override
  String get referralRewardSecondDetail => 'Калі яшчэ 3 сябры купяць';

  @override
  String get referralClaimShort => 'Атрымаць';

  @override
  String get paymentDeclinedTitle => 'Вашу картку адхілілі';

  @override
  String paymentDeclinedMonthlyMessage(String plan, String price) {
    return 'Абнавіце картку або вярніце $plan за $price у месяц';
  }

  @override
  String paymentDeclinedAutoMonthlyMessage(String yearly, String date, String monthly, String settings) {
    return 'Ваш гадавы плацеж $yearly не прайшоў. $date ці пазней мы пераведзём вас на месячны тарыф за $monthly у месяц. Абнавіце картку, каб застацца на гадавым, або скасуйце ў $settings.';
  }

  @override
  String get monthlyMoveTitle => 'Цяпер у вас месячны тарыф';

  @override
  String monthlyMoveMessage(String date, String price, String settings, String email) {
    return '$date спісана $price, падпіска працягваецца штомесяц. Скасаваць можна ў $settings. Каб вярнуць грошы, напішыце на $email.';
  }

  @override
  String get trialChargeDeclinedMessage => 'Ваш план Omi не пачаўся. Абнавіце картку, каб уключыць яго.';

  @override
  String paymentDeclinedKeepPlanMessage(String plan) {
    return 'Абнавіце картку, каб захаваць $plan';
  }

  @override
  String paymentDeclinedMessage(Object plan) {
    return 'Абнавіце картку, каб вярнуць $plan';
  }

  @override
  String get hasLinkedTasksLabel => 'Ёсць звязаныя задачы';

  @override
  String get hasTasksFilter => 'З задачамі';

  @override
  String firmwareUpdateNotInstalledMessage(String version) {
    return 'The update didn\'t install. Your pendant is still on $version. Please try again.';
  }

  @override
  String firmwareUpdateNotInstalledCv1Message(String version) {
    return 'Абнаўленне не ўсталявалася. Ваш кулон працуе на бягучай прашыўцы ($version). Звярніцеся ў службу падтрымкі, а не паўтарайце абнаўленне.';
  }

  @override
  String get firmwareUpdateUnconfirmedMessage =>
      'Couldn\'t confirm the update. Your pendant hasn\'t reconnected yet. Keep it nearby and check its firmware version before trying again.';

  @override
  String get firmwareUpdateUnconfirmedTitle => 'Update Not Confirmed';

  @override
  String get firmwareVerifyingInstallation => 'Confirming installation… This may take up to 3 minutes.';

  @override
  String get monthlySwitchTitle => 'Перайсці на штомесячны';

  @override
  String monthlySwitchPlanValue(String plan, String price) {
    return '$plan, $price у месяц';
  }

  @override
  String monthlySwitchNote(String yearly) {
    return 'Замяняе неаплачаны гадавы плацёж $yearly. Падаўжаецца штомесяц. Скасаваць можна ў любы час.';
  }

  @override
  String get monthlySwitchDeclined => 'Аплата адхілена. Ваш план не змяніўся.';

  @override
  String get monthlySwitchUnavailable => 'Пераход зараз недаступны. Замест гэтага абнавіце картку.';

  @override
  String get monthlySwitchDoneTitle => 'Цяпер у вас штомесячная аплата';

  @override
  String monthlySwitchDoneBody(String price) {
    return 'Сёння аплачана $price. Падаўжаецца штомесяц.';
  }

  @override
  String get processingDeleteScopeChanged => 'Спіс апрацоўкі змяніўся. Праверце яго і паспрабуйце зноў.';

  @override
  String get syncTooOldExplanation =>
      'This recording is older than Omi\'s sync window, so Omi can\'t transcribe it. Download the audio to keep it, then delete it here.';

  @override
  String freeMinutesUsedTitle(int used, int limit) {
    final intl.NumberFormat usedNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String usedString = usedNumberFormat.format(used);
    final intl.NumberFormat limitNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String limitString = limitNumberFormat.format(limit);

    String _temp0 = intl.Intl.pluralLogic(
      limit,
      locale: localeName,
      other: '$limitString бясплатных хвілін',
      one: '$limitString бясплатнай хвіліны',
    );
    return 'Выкарыстана $usedString з $_temp0';
  }

  @override
  String freeMinutesResets(String date) {
    return 'Скід: $date';
  }

  @override
  String get freeCapBody => 'Бясплатная транскрыпцыя ў воблаку прыпынена.';

  @override
  String get omiProPlanName => 'Omi Pro';

  @override
  String get freeCapProUnlimited => 'Неабмежаваная воблачная транскрыпцыя';

  @override
  String get freeCapProAccuracy => 'Найлепшая дакладнасць';

  @override
  String get freeCapProWaiting => 'Транскрыбуе вашы запісы, якія чакаюць';

  @override
  String get planChoiceRowTitle => 'Выберыце, як працягнуць транскрыпцыю';

  @override
  String get planChoiceRowSubtitle => 'Omi Pro або на гэтым тэлефоне';

  @override
  String get freeCapPhoneSubtitle => 'Бясплатна. Застаецца ўключаным, пакуль не пераключыце назад.';

  @override
  String get transcribingOnThisPhone => 'Транскрыпцыя на гэтым тэлефоне';

  @override
  String get getPro => 'Атрымаць Pro';

  @override
  String get unlock => 'Разблакаваць';

  @override
  String get transcribeWith => 'Транскрыбаваць праз';

  @override
  String get omiCloud => 'Воблака Omi';

  @override
  String get thisPhone => 'Гэты тэлефон';

  @override
  String get onDeviceReady => 'Гатова';

  @override
  String cloudMinutesLeft(int left, int limit, String date) {
    return 'Засталося $left з $limit хв · абнаўленне $date';
  }

  @override
  String cloudMinutesAvailable(int minutes) {
    return 'Даступна $minutes хв у воблаку';
  }

  @override
  String get switchBack => 'Вярнуцца';

  @override
  String get setUpThisPhone => 'Наладзіць гэты тэлефон';

  @override
  String get speechRecognition => 'Распазнаванне маўлення';

  @override
  String get audioStaysOnPhone => 'Аўдыя застаецца на вашым тэлефоне';

  @override
  String onDeviceModelDownloadSize(int size) {
    return 'Спампоўка $size МБ';
  }

  @override
  String get downloadNow => 'Спампаваць зараз';

  @override
  String get onWifiLater => 'Пазней праз Wi-Fi';

  @override
  String get conversationWritingSummary => 'Пішам ваша рэзюмэ…';

  @override
  String get onTheWayServerWork => 'Праца паводле сервера';

  @override
  String get finishNothingToProcess => 'Пакуль няма чаго апрацоўваць.';

  @override
  String get finishStillProcessing => 'Яшчэ апрацоўваецца. З\'явіцца на галоўнай.';

  @override
  String get finishBackToHome => 'На галоўную';

  @override
  String get conversationSummaryWhenItEnds => 'Рэзюмэ, калі гэтая размова скончыцца';

  @override
  String get deviceUploadsWaitingOnServer => 'Загрузкі, якія чакаюць на серверы';

  @override
  String get syncSectionUploaded => 'Запампавана';

  @override
  String get deviceUploadsWaitingOnServerSubtitle => 'Ваш аўдыё ў бяспецы на вашай прыладзе або тэлефоне';

  @override
  String conversationSummaryThrough(String time) {
    return 'Рэзюмэ да $time';
  }

  @override
  String get conversationRecentTranscript => 'Апошняя транскрыпцыя';

  @override
  String get finishAlreadySaved => 'Ужо захавана. Яно на галоўнай.';

  @override
  String get finishAudioNotReceived => 'Аўдыё яшчэ ў дарозе.';

  @override
  String get finishFailedOffline => 'Не атрымалася. Ваша аўдыё ў бяспецы.';

  @override
  String get finishFailed => 'Не атрымалася. Ваша аўдыё ў бяспецы.';

  @override
  String get micBlockedCannotRecord => 'Дазвольце запіс з мікрафона.';

  @override
  String get couldNotStartRecording => 'Не ўдалося пачаць запіс.';

  @override
  String get restorePurchasesFailed => 'Не ўдалося праверыць ваш план.';

  @override
  String get firmwareCheckFailed => 'Не ўдалося праверыць абнаўленні.';

  @override
  String get conversationStillPublic => 'Яно ўсё яшчэ даступнае па спасылцы.';

  @override
  String get goalSaveFailed => 'Не ўдалося захаваць вашу мэту.';

  @override
  String get goalDeleteFailed => 'Не ўдалося выдаліць. Мэта адноўлена.';

  @override
  String get goalsLoadFailed => 'Не ўдалося загрузіць вашы мэты.';

  @override
  String get missingTargetEndedRecording => 'Гэты запіс скончыўся.';

  @override
  String get missingTargetMemory => 'Гэты ўспамін знік.';

  @override
  String get missingTargetTask => 'Гэта задача знікла.';

  @override
  String get missingTargetConversation => 'Не ўдалося адкрыць гэту размову.';

  @override
  String get couldNotRefreshConversations => 'Не ўдалося абнавіць.';

  @override
  String get connectDeviceForOfflineSync => 'Падключыце свой Omi для сінхранення.';

  @override
  String get useDifferentAccountMessage => 'Вы выйдзеце з акаўнта, а налады Omi на гэтым тэлефоне будуць скінуты.';

  @override
  String get rayBanMetaNotFoundAfterSetup => 'Акуляры не знойдзены. Ці яны ўключаны?';

  @override
  String get couldNotMoveTask => 'Не ўдалося перамясціць задачу.';

  @override
  String lockedTasksKept(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Выдалена. Пакінута заблакаваных задач: $count.',
      one: 'Выдалена. Пакінута адна заблакаваная задача.',
    );
    return '$_temp0';
  }

  @override
  String get settingNotSaved => 'Не ўдалося захаваць гэта змяненне.';

  @override
  String get couldNotLoadNotificationSettings => 'Не ўдалося загрузіць вашы налады.';

  @override
  String get waitForOmiToFinish => 'Пачакайце, пакуль Omi скончыць.';

  @override
  String get voiceNoteTooShort => 'Занадта каротка. Зацісніце для запісу.';

  @override
  String get submitAppMissingFields => 'Каб адправіць, дадайце назву, апісанне, выяву, катэгорыю і магчымасць.';

  @override
  String get appSetupNotFinished => 'Наладка яшчэ не скончана.';

  @override
  String get finishNothingKeptTitle => 'Няма чаго захаваць';

  @override
  String get submitAppFinishDetails => 'Каб адправіць, запоўніце вышэй звесткі пра магчымасць і цэны.';

  @override
  String get finishNothingNew => 'Пакуль нічога новага.';

  @override
  String get takingLongerThanUsual => 'Гэта доўжыцца даўжэй, чым звычайна. Хутка яно з\'явіцца на галоўнай.';

  @override
  String get couldNotCheckOnIt => 'Не ўдалося праверыць. Паспрабуйце яшчэ раз.';

  @override
  String get upgradeToOpenThisOne => 'Абнавіце план, каб адкрыць гэтую размову.';

  @override
  String get missingTargetConversationGone => 'Гэтая размова была выдалена.';

  @override
  String get cantConnectRightNow => 'Зараз не ўдаецца злучыцца.';

  @override
  String get loadOlderFailed => 'Не ўдалося загрузіць больш старыя. Націсніце, каб паўтарыць.';

  @override
  String listeningWithDuration(String duration) {
    return 'Слухаем · $duration';
  }

  @override
  String get conversationLiveNoEdits => 'Дачакайцеся сканчэння, каб змяніць яго.';

  @override
  String get finishedSummaryReady => 'Рэзюмэ гатовае';

  @override
  String get writingSummaryStatus => 'Пішам рэзюмэ…';

  @override
  String get stillWorkingOnIt => 'Усё яшчэ працуем над гэтым.';

  @override
  String get deviceReadyToUse => 'Гатова да выкарыстання';

  @override
  String get firmwareUpdateFirmwareTooOld =>
      'Прашыўка вашай прылады занадта старая для гэтага абнаўлення. Звярніцеся ў службу падтрымкі па дапамогу з абнаўленнем прылады.';

  @override
  String get firmwareUpdateAppRequired =>
      'Для гэтага абнаўлення прашыўкі патрэбна навейшая версія праграмы Omi. Абнавіце праграму ў краме праграм, затым праверце яшчэ раз.';

  @override
  String get quietPayerTitle => 'Няма запісаў 5 дзён';

  @override
  String get quietPayerMessage => 'Праверце свой Omi.';

  @override
  String get quietPayerCheck => 'Праверыць';

  @override
  String get playManageSubscription => 'Кіраваць падпіскай';

  @override
  String get playBilledByGoogle => 'Аплата праз Google Play';

  @override
  String get playPurchasePending => 'Аплата ў чаканні. Omi Pro пачнецца, калі Google Play яе пацвердзіць.';

  @override
  String get playRestoreOtherSignIn =>
      'Ваш Omi Pro звязаны з іншым уліковым запісам. Увайдзіце ў запіс, з якога зрабілі пакупку, або звярніцеся ў падтрымку.';

  @override
  String get playRestoreUnavailable => 'Не ўдалося праверыць пакупку. Паўтарыце спробу або звярніцеся ў падтрымку.';

  @override
  String get playRestoreSwitch => 'Змяніць уліковы запіс';

  @override
  String get playRestoreSupport => 'Звязацца з падтрымкай';

  @override
  String get playPurchaseOtherAccount => 'Гэтая пакупка ў Google Play належыць іншаму акаўнту Omi.';

  @override
  String get playPurchaseNotConfirmed => 'Не ўдалося пацвердзіць пакупку. Мы паспрабуем зноў аўтаматычна.';

  @override
  String get playRenewalTerms =>
      'Аўтаматычна падаўжаецца па паказаным кошце, пакуль вы не скасуеце. Кіраваць ці скасаваць можна ў любы час у Google Play.';

  @override
  String get playPaidAppUnavailable => 'Недаступна на Android';

  @override
  String get pageNotAvailableInApp => 'Гэтая старонка недаступная ў праграме.';

  @override
  String get shopOrderPlacedCheckEmail => 'Заказ аформлены. Пацвярджэнне прыйдзе на вашу пошту.';

  @override
  String get prepaidCodeOnlyEntry => 'Актываваць перадаплачаны код';

  @override
  String get prepaidCodeOnlyDiscountError => 'Тут можна актываваць толькі цалкам перадаплачаныя коды.';

  @override
  String get prepaidCodeEntry => 'Ёсць код?';

  @override
  String get prepaidCodeTitle => 'Актываваць код';

  @override
  String get prepaidCodeFieldHint => 'Увядзіце ваш код';

  @override
  String get prepaidCodeRedeem => 'Актываваць';

  @override
  String get prepaidCodeRedeemed => 'Код актываваны';

  @override
  String prepaidCodeResult(String reason) {
    String _temp0 = intl.Intl.selectLogic(
      reason,
      {
        'invalid': 'Гэты код несапраўдны. Праверце яго і паспрабуйце зноў.',
        'used': 'Гэты код ужо выкарыстаны.',
        'expired': 'Тэрмін дзеяння гэтага кода скончыўся.',
        'hasPlan': 'У вас ужо ёсць план. Ваш код не выкарыстаны. Актывуйце яго пасля заканчэння плана.',
        'notPrepaid': 'Гэты код нельга актываваць тут. Выкарыстайце яго пры выбары плана.',
        'notEligible': 'Гэты код нельга выкарыстаць на гэтым акаўнце.',
        'rateLimited': 'Занадта шмат спроб. Паспрабуйце пазней.',
        'other': 'Нешта пайшло не так. Паспрабуйце зноў.',
      },
    );
    return '$_temp0';
  }

  @override
  String get playStripeBilledOnWeb => 'Аплата праз omi.me. Скасуйце тут у любы час.';

  @override
  String get playStripeBilledOnWebShort => 'Аплата праз omi.me.';

  @override
  String playStripePlanPaused(String plan) {
    return 'Ваш план $plan прыпынены.';
  }

  @override
  String get firmwareNewestSupportedForDevice => 'Ваша прылада ўжо працуе на найноўшай падтрыманай версіі прашыўкі';

  @override
  String get firmwareSyncRecordingsFirstTitle => 'Спачатку сінхранізуйце свае запісы';

  @override
  String get firmwareSyncRecordingsFirstMessage =>
      'Некаторыя запісы ўсё яшчэ на вашай прыладзе. Дайце ім завяршыць сінхранізацыю на тэлефон, а потым пачніце абнаўленне.';

  @override
  String get deleteFromServerTitle => 'Выдаліць усюды?';

  @override
  String get deleteFromServerMessage =>
      'Гэты запіс загружаны, але яшчэ не расшыфраваны. Выдаленне таксама назаўсёды сатрэ копію на серверах Omi, таму ён ніколі не будзе расшыфраваны. Гэта нельга адмяніць.';

  @override
  String get deletedRecordingAlreadyTranscribed => 'Ужо расшыфравана. Выдаліце размову, каб прыбраць запіс.';

  @override
  String get deletedRecordingWillBeProcessed =>
      'Апрацоўка гэтага запісу працягнецца. Вы зможаце выдаліць размову, калі яна з’явіцца.';

  @override
  String get deleteRecordingKeepsConversation =>
      'Выдаленне тут прыбірае копію з тэлефона. Размовы для ўжо транскрыбаваных запісаў застаюцца.';

  @override
  String get batteryRestartToRefresh => 'Перазагрузіце Omi, каб абнавіць паказанне';

  @override
  String get transcriptHoldLineHint => 'Націсніце і ўтрымлівайце радок, каб назваць таго, хто гаворыць.';

  @override
  String get experimentalDesign => 'Эксперыментальны дызайн';

  @override
  String get experimentalDesignDescription => 'Паспрабуйце новы дызайн да выхаду.';

  @override
  String get endConversationShort => 'Завяршыць';

  @override
  String get storageUploadedTitle => 'Ужо запампавана';

  @override
  String get storageUploadedSubtitle => 'Ужо расшыфравана. Выдаліўшы копію з тэлефона, вы нічога не згубіце.';

  @override
  String get storageFreeUpSpace => 'Вызваліць месца';

  @override
  String get storageNotUploadedTitle => 'Яшчэ не запампавана';

  @override
  String get storageNotUploadedWarning => 'Выдаленне згубіць гэта аўдыё назаўжды.';

  @override
  String get storageDeleteEverything => 'Выдаліць усё';

  @override
  String storageFreeUpTitle(String duration) {
    return 'Вызваліць $duration?';
  }

  @override
  String get storageFreeUpMessage =>
      'Выдаляе з гэтага тэлефона копію ўжо расшыфраванага аўдыё. Вашы размовы застаюцца.';

  @override
  String get storageDeletePendingMessage =>
      'Гэта аўдыё яшчэ не запампавана, таму аднавіць яго немагчыма. На час выдалення сінхранізацыя прыпыняецца.';

  @override
  String storageDeleteAllTitle(String duration) {
    return 'Выдаліць усе $duration аўдыё?';
  }

  @override
  String storageDeleteAllMessage(String duration) {
    return 'Уключае $duration, якое яшчэ не запампавана і якое немагчыма аднавіць. На час выдалення сінхранізацыя прыпыняецца.';
  }

  @override
  String get storageDeleteAllUploadedMessage =>
      'Выдаляе ўсе запісы, захаваныя на гэтым тэлефоне. Вашы размовы застаюцца.';

  @override
  String get storageClearStopping => 'Спыненне сінхранізацыі…';

  @override
  String storageClearDeleting(String progress) {
    return 'Выдаленне… $progress';
  }

  @override
  String get storageClearVerifying => 'Праверка таго, што засталося…';

  @override
  String storageClearDone(String duration) {
    return 'Выдалена $duration';
  }

  @override
  String storageClearPartial(String deleted, String remaining) {
    return 'Выдалена $deleted. Не атрымалася выдаліць $remaining.';
  }

  @override
  String storageClearOmiUnreachable(String duration) {
    return '$duration ўсё яшчэ на вашым Omi. Падключыце яго і паспрабуйце яшчэ раз.';
  }

  @override
  String get storageClearFailed => 'Не атрымалася выдаліць. Паспрабуйце яшчэ раз.';

  @override
  String get syncDetailsBeingChecked => 'Рэзервовыя копіі захаваных размоў';

  @override
  String get consentPromisesTitle => 'Вашы размовы застаюцца вашымі';

  @override
  String get consentPromiseEncrypted => 'Шыфруюцца пры перадачы і захоўванні.';

  @override
  String get consentPromiseOpenSource => 'Omi мае адкрыты зыходны код, таму кожны можа праверыць, як ён працуе.';

  @override
  String get consentPromiseDeleteAnytime => 'Выдаляйце любую размову або ўсе свае даныя ў любы час.';

  @override
  String get consentPromiseNoTraining => 'Нашы партнёры ў галіне ШІ не навучаюць свае мадэлі на вашых размовах.';

  @override
  String get permissionPrimingBlocked => 'Гэта адключана ў наладах. Уключыце там, каб карыстацца.';

  @override
  String get permissionPrimingNotificationsTitle => 'Атрымлівайце напаміны адразу, як яны будуць гатовыя';

  @override
  String get permissionPrimingNotificationsBody =>
      'Omi дасылае зводкі размоў, напаміны пра задачы і адказы з вашых праграм. Гэта можна змяніць у наладах у любы час.';

  @override
  String get permissionPrimingNotificationsCta => 'Дазволіць апавяшчэнні';

  @override
  String get permissionPrimingNotificationsSample => 'Ваша размова з Sam: 3 напаміны, якія трэба адправіць';

  @override
  String get permissionPrimingLocationTitle => 'Памятайце, дзе што адбывалася';

  @override
  String get permissionPrimingLocationBody =>
      'Omi выкарыстоўвае ваша месцазнаходжанне, каб адзначаць, дзе адбываліся размовы, і даваць мясцовыя адказы ў чаце (напрыклад, аб надвор\'і і бліжэйшых месцах) з дапамогай ІІ і пошуку ў інтэрнэце. Вы можаце змяніць гэта ў любы час у Параметрах.';

  @override
  String get permissionPrimingLocationCta => 'Дазволіць доступ да месцазнаходжання';

  @override
  String get permissionPrimingLocationSample => 'Кава з Sam · Цэнтр горада';

  @override
  String get permissionPrimingBackgroundTitle => 'Пакіньце Omi працаваць у фонавым рэжыме';

  @override
  String get pairingHavingTrouble => 'Праблемы?';

  @override
  String get pairingHoldCloseTitle => 'Трымайце Omi побач з тэлефонам';

  @override
  String get pairingLookingForOmi => 'Пошук Omi…';

  @override
  String get pairingConnecting => 'Падключэнне…';

  @override
  String get pairingConnected => 'Падключана';

  @override
  String get pairingClosedCheckLight => 'Няма святла? Націсніце кнопку адзін раз, каб уключыць яго.';

  @override
  String get pairingClosedCheckCharge => 'Святла ўсё яшчэ няма? Зарадзіце яго некалькі хвілін.';

  @override
  String get pairingClosedCheckNear => 'Паднясіце прыладу да тэлефона і паспрабуйце яшчэ раз.';

  @override
  String get pairingPickerClosed => 'Прыладу не выбрана.';

  @override
  String get pairingReadyTitle => 'Ваш Omi гатовы';

  @override
  String get firstMemoryListeningDevice => 'Слухае праз ваш Omi';

  @override
  String get firstMemoryListeningPhone => 'Слухае праз ваш тэлефон';

  @override
  String get firstMemoryMicrophoneNeeded => 'Omi патрэбны мікрафон, каб вас чуць.';

  @override
  String get firstMemoryAllowMicrophone => 'Дазволіць доступ да мікрафона';

  @override
  String get firstMemoryCouldNotStart => 'Omi не змог пачаць слухаць. Пакуль гэта можна прапусціць.';

  @override
  String get firstMemoryFreeTalkTitle => 'Раскажыце Omi пра свой тыдзень';

  @override
  String get firstMemoryFreeTalkDevice => 'Проста гаварыце. Ваш Omi ужо слухае, кнопкі не патрэбныя.';

  @override
  String get firstMemoryFreeTalkPhone => 'Проста гаварыце. Пакуль Omi слухае праз ваш тэлефон.';

  @override
  String get firstMemoryFreeTalkHints =>
      'Напрыклад: над чым вы працуеце, чым любіце займацца або каго ўбачыце на гэтым тыдні.';

  @override
  String get firstMemoryTranscriptPlaceholder => 'Вашы словы будуць з\'яўляцца тут, пакуль вы гаворыце.';

  @override
  String get pairingAddDevice => 'Дадаць прыладу';

  @override
  String get pairingAddDeviceHint =>
      'Уключыце прыладу і трымайце яе побач з тэлефонам, затым націсніце «Дадаць прыладу».';

  @override
  String get pairingLookingForDevice => 'Пошук вашай прылады…';

  @override
  String get pairingConnectFailed =>
      'Не ўдалося падключыцца. Праверце, ці гарыць чырвонае святло і ці знаходзіцца прылада побач з тэлефонам, або выберыце іншую прыладу.';

  @override
  String get pairingPickerUnavailable => 'Не ўдалося пачаць злучэнне. Паспрабуйце яшчэ раз праз хвіліну.';

  @override
  String get pairingSetupFailed =>
      'Не ўдалося завяршыць наладжванне. Трымайце прыладу побач з тэлефонам і паспрабуйце яшчэ раз.';

  @override
  String get deviceOnboardingSkipStep => 'Прапусціць гэты крок';

  @override
  String get voiceProfileNotesOnTheWay => 'Вашы нататкі ўжо адпраўляюцца на галоўную';

  @override
  String get voiceProfileRecordingInProgress =>
      'Omi зараз запісвае размову. Адкрыйце яе ўверсе на старонцы «Галоўная» і націсніце «Завяршыць размову», а потым вярніцеся, каб навучыць Omi вашаму голасу.';

  @override
  String playbackSkipBack(String seconds) {
    return 'Назад на $seconds секунд';
  }

  @override
  String playbackSkipForward(String seconds) {
    return 'Наперад на $seconds секунд';
  }

  @override
  String speakerTalkTime(String duration) {
    return 'Час маўлення $duration';
  }

  @override
  String speakerClipPlay(String time) {
    return 'Прайграць фрагмент з $time';
  }

  @override
  String get speakerClipStop => 'Спыніць фрагмент';

  @override
  String playbackSpeedChange(String speed) {
    return 'Змяніць хуткасць на $speed';
  }

  @override
  String get deviceCatchUpFromOmi => 'з вашага Omi';

  @override
  String get deviceNotUploading => 'Не загружаецца';

  @override
  String get deviceSafeOnPhone => 'захоўваецца на гэтым тэлефоне';

  @override
  String deviceUploadingQueue(String duration) {
    return 'Загружаецца $duration';
  }

  @override
  String get onTheWayMovingFromOmi =>
      'Пераносім аўдыя з вашага Omi на гэты тэлефон. Размовы з\'явяцца па меры пераносу.';

  @override
  String get uploadsNotGoingThrough => 'Не ўдаецца загрузіць';

  @override
  String uploadsSafeOnPhone(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Запісы ў бяспецы на гэтым тэлефоне. Колькасць: $count. Omi працягвае спробы аўтаматычна.',
      one: '1 запіс захоўваецца на гэтым тэлефоне. Omi працягвае спробы аўтаматычна.',
    );
    return '$_temp0';
  }

  @override
  String get syncDetailsCouldNotUpload => 'Не ўдалося загрузіць';

  @override
  String get localAudioKeepRecent => 'Апошнія 7 дзён';

  @override
  String get localAudioKeepAlways => 'Заўсёды';

  @override
  String get localAudioKeepRecentSubtitle => 'Апошнія размовы прайграваюцца імгненна. Да 2 ГБ.';

  @override
  String get localAudioKeepAlwaysSubtitle => 'Усе запісы застаюцца на гэтым тэлефоне.';

  @override
  String get syncCardNoNewRecordings => 'Няма новых запісаў для сінхранізацыі';

  @override
  String get deviceAlsoCatchingUp => 'таксама пераносіцца з вашага Omi';

  @override
  String localAudioKeepDays(int days) {
    return '$days дзён';
  }

  @override
  String get localAudioKeepUntilDeleted => 'Пакуль вы не выдаліце';

  @override
  String get localAudioKeepCurrentSubtitle => 'Вашы бягучыя налады. Выберыце ніжэй, каб змяніць іх.';

  @override
  String get localAudioKeepRecentConfirmTitle => 'Захоўваць толькі апошнія 7 дзён?';

  @override
  String get localAudioKeepRecentConfirmMessage =>
      'Аўдыя, старэйшае за 7 дзён, будзе выдалена з гэтага тэлефона. Вашы размовы застануцца, як і ўсе копіі ў воблаку, якія захоўвае Omi.';

  @override
  String get localAudioKeepRecentConfirmAction => 'Выдаліць старэйшае аўдыя';

  @override
  String homeLockedTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count запісаў чакаюць',
      one: '1 запіс чакае',
    );
    return '$_temp0';
  }

  @override
  String get homeLockedSubtitle => 'Надзейна захавана · разблакуйце, каб прачытаць';

  @override
  String get homeLockedSubtitleNoPlans => 'У бяспецы · апрацоўка прыпынена';

  @override
  String homeOlderNotesTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Старэйшыя нататкі: $count',
      one: '1 старэйшая нататка',
    );
    return '$_temp0';
  }

  @override
  String get homeOlderNotesSubtitle => 'Больш за 30 дзён · не выдалена';

  @override
  String get olderNotesTitle => 'Старэй за 30 дзён';

  @override
  String get olderNotesPlan => 'Бясплатны план паказвае нататкі за апошнія 30 дзён. Pro зноў паказвае старэйшыя.';

  @override
  String get freeHistoryNoticeTitle => 'Для старэйшых нататак спатрэбіцца Pro';

  @override
  String freeHistoryNoticeBody(String date, int days, String page) {
    return 'З $date бясплатны план паказвае нататкі за апошнія $days дзён. Старэйшыя нататкі схаваны, а не выдалены. Pro зноў паказвае іх усе. Вы можаце ў любы час экспартаваць усё ў наладах, у раздзеле «$page».';
  }

  @override
  String olderNotesSafe(String page) {
    return 'Нічога не выдалена. Вы можаце экспартаваць усё ў наладах, у раздзеле «$page».';
  }

  @override
  String get homeTakingLonger => 'Займае больш часу, чым звычайна';

  @override
  String get homeFinishingOpensWhenReady => 'Адкрыецца, як толькі будзе гатовая';

  @override
  String get activityOnThisPhone => 'На гэтым тэлефоне';

  @override
  String activityUnlinkedRecordings(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          '$count запісаў на гэтым тэлефоне: не ўдалося вызначыць, з якога ўліковага запісу іх зрабілі. Яны застаюцца на тэлефоне.',
      many:
          '$count запісаў на гэтым тэлефоне: не ўдалося вызначыць, з якога ўліковага запісу іх зрабілі. Яны застаюцца на тэлефоне.',
      few:
          '$count запісы на гэтым тэлефоне: не ўдалося вызначыць, з якога ўліковага запісу іх зрабілі. Яны застаюцца на тэлефоне.',
      one:
          '$count запіс на гэтым тэлефоне: не ўдалося вызначыць, з якога ўліковага запісу яго зрабілі. Ён застаецца на тэлефоне.',
    );
    return '$_temp0';
  }

  @override
  String activityOnThisPhoneSummary(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count запісаў, захоўваюцца толькі на гэтым тэлефоне',
      one: '1 запіс, захоўваецца толькі на гэтым тэлефоне',
    );
    return '$_temp0';
  }

  @override
  String get activityTranscribeAll => 'Транскрыбаваць усе';

  @override
  String homeRowCouldNotFinish(String title) {
    return 'Не ўдалося завяршыць «$title»';
  }

  @override
  String get homeRowCouldNotFinishUntitled => 'Не ўдалося завяршыць размову';

  @override
  String get homeRecordingCouldNotSend => 'Не ўдалося адправіць запіс';

  @override
  String get cancelCheckMyOmi => 'Праверыць мой Omi';

  @override
  String get firstMemoryKeepTalking => 'Працягвайце гаварыць…';

  @override
  String get firstMemoryGotYourVoice => 'Ваш голас распазнаны';

  @override
  String paywallTrialPerMonth(String price) {
    return '$price/мес.';
  }

  @override
  String paywallTrialSavePercent(int percent) {
    return 'Зэканомце $percent%';
  }

  @override
  String get deviceOnboardingEndConversationSaved => 'Захавана. Пачалася новая размова.';

  @override
  String get deviceOnboardingDoubleTapMute => 'Мікрафон укл./выкл.';

  @override
  String get pairingWakeStepPress => 'Націсніце кнопку, пакуль Omi не завібруе.';

  @override
  String get pairingWakeStepLight =>
      'Знайдзіце чырвонае святло — яно можа гарэць пастаянна або міргаць. Чырвонае святло азначае, што прылада ўключана і гатовая да спалучэння. Святло ўжо чырвонае? Усё гатова.';

  @override
  String get pairingWakeStepClose => 'Трымайце прыладу побач з тэлефонам, затым націсніце «Працягнуць».';

  @override
  String get pairingChooseDifferentDevice => 'Выберыце іншую прыладу';

  @override
  String get pairingStillConnecting =>
      'Падключэнне ўсё яшчэ выконваецца… Праверце, ці гарыць чырвонае святло і ці знаходзіцца прылада зусім побач з тэлефонам.';

  @override
  String get pairingSwitchingDevice => 'Завяршаем гэта злучэнне…';

  @override
  String get pairingHelpTitle => 'Дапамога са спалучэннем';

  @override
  String get pairingHelpLightTitle => 'Што азначае святло';

  @override
  String get pairingHelpLightRed => 'Чырвонае: прылада ўключана і гатовая да спалучэння';

  @override
  String get pairingHelpLightBlinking =>
      'Міргае чырвоным: прылада ўключана і чакае, пакуль тэлефон наладзіць яе гадзіннік';

  @override
  String get pairingHelpLightBlue => 'Сіняе: прылада падключана да тэлефона';

  @override
  String get pairingHelpLightOff =>
      'Святла няма: прылада выключана або разрадзілася. Пастаўце яе на зарадку на некалькі хвілін.';

  @override
  String get pairingHelpPowerTitle => 'Як уключыць і выключыць';

  @override
  String get pairingHelpTurnOn => 'Каб уключыць: націсніце кнопку, пакуль Omi не завібруе.';

  @override
  String get pairingHelpTurnOff => 'Каб выключыць: утрымлівайце кнопку 3 секунды.';

  @override
  String get pairingHelpWaitAfterOff => 'Толькі што выключылі? Пачакайце некалькі секунд, перш чым уключыць зноў.';

  @override
  String get pairingHelpStillTitle => 'Усё яшчэ не падключаецца?';

  @override
  String get pairingHelpKeepClose => 'Трымайце Omi зусім побач з тэлефонам і ўключыце Bluetooth.';

  @override
  String get pairingHelpRestart => 'Выключыце і зноў уключыце Omi, а затым паспрабуйце яшчэ раз.';

  @override
  String get pairingHelpOtherDevices => 'Карыстаецеся іншай прыладай? Паглядзіце ўсе прылады з падтрымкай';

  @override
  String get connectClaudeTitle => 'Падключыць Claude';

  @override
  String get connectClaudeStepCopy => 'Скапіруем спасылку на сервер Omi';

  @override
  String get connectClaudeStepAdd => 'Устаўце яе ў карыстальніцкі канектар';

  @override
  String get connectClaudeStepApprove => 'Націсніце «Дадаць», потым «Падключыць» і ўвайдзіце ў Omi';

  @override
  String get connectClaudeStepRoutine => 'Назавіце яго Omi і ўстаўце тое, што мы скапіравалі';

  @override
  String get connectClaudeStepApi => 'Націсніце API, потым «Стварыць»';

  @override
  String get connectClaudeStepToken => 'Скапіруйце токен, вярніцеся і ўстаўце яго';

  @override
  String get connectClaudePasteEmpty => 'Няма чаго ўставіць. Спачатку скапіруйце гэта ў Claude.';

  @override
  String get connectClaudeTokenMissing => 'Гэта не токен. Скапіруйце яго ў Claude і ўстаўце сюды.';

  @override
  String get connectClaudeRejected => 'Claude не прыняў гэты токен. Стварыце новы ў Claude і ўстаўце яго.';

  @override
  String get connectClaudeStepLink => 'Націсніце «Гатова», скапіруйце спасылку API, вярніцеся і ўстаўце яе';

  @override
  String get connectClaudeLinkMissing => 'Гэта не спасылка API. Скапіруйце яе ў Claude і ўстаўце сюды.';

  @override
  String get connectClaudeOpen => 'Скапіяваць спасылку і адкрыць Claude';

  @override
  String get disconnectClaude => 'Адключыць Claude';

  @override
  String get disconnectClaudeQuestion => 'Адключыць Claude?';

  @override
  String get disconnectClaudeMessage => 'Claude больш не зможа чытаць вашы ўспаміны, размовы і задачы ў Omi.';

  @override
  String connectClaudeClientIdHint(String clientId) {
    return 'Калі Claude запытае OAuth Client ID, увядзіце $clientId, а поле сакрэтнага ключа пакіньце пустым.';
  }

  @override
  String get connectAiPromptGearHint => 'Падключыце ChatGPT, Claude або сваіх агентаў у любы час у наладах.';

  @override
  String get recapNotifyTitle => 'Ваш штодзённы агляд гатовы';

  @override
  String get recapNotifyBody =>
      'Omi падсумоўвае ваш дзень: галоўныя моманты, рашэнні і задачы. Уключыце апавяшчэнні, каб атрымліваць кожную зводку адразу, як толькі яна будзе гатовая.';

  @override
  String get recapNotifyAllow => 'Уключыць апавяшчэнні';

  @override
  String get livePreviewLiveTextReason => 'Глядзіце, як вашы словы з\'яўляюцца падчас размовы.';

  @override
  String paywallTrialFirstChargeOn(String date) {
    return 'Калі пачаць сёння, першае спісанне каля $date';
  }

  @override
  String get storageDeleteFromPhone => 'Выдаліць з гэтага тэлефона';

  @override
  String get storageDeleteFromOmi => 'Выдаліць з вашага Omi';

  @override
  String storageDeletePhoneTitle(String duration) {
    return 'Выдаліць $duration з гэтага тэлефона?';
  }

  @override
  String storageDeleteOmiTitle(String duration) {
    return 'Выдаліць $duration з вашага Omi?';
  }

  @override
  String get pairingYourDevices => 'Вашы прылады';

  @override
  String get pairingYourDevicesHint => 'Націсніце на прыладу, якую хочаце падключыць.';

  @override
  String get pairingDeviceNearby => 'Паблізу';

  @override
  String get pairingDeviceNotNearby => 'Не паблізу';

  @override
  String get pairingDeviceChecking => 'Праверка…';

  @override
  String get pairingDeviceCurrent => 'Бягучая прылада';

  @override
  String get pairingDeviceCouldNotConnect => 'Не ўдалося падключыцца';

  @override
  String get pairingDeviceOptions => 'Параметры прылады';

  @override
  String get pairingRemoveDevice => 'Выдаліць з Omi';

  @override
  String get pairingRemoveDeviceFailed =>
      'Не ўдалося выдаліць гэту прыладу. Паспрабуйце яшчэ раз або выдаліце яе ў Параметрах > Omi > Аксесуары.';

  @override
  String get pairingPairNewDevice => 'Спалучыць новую прыладу';

  @override
  String get pairingNewDeviceHint =>
      'Ужо падключалі раней? Выберыце яго вышэй. Для новай прылады ўключыце яе і трымайце побач з телефонам.';

  @override
  String get voiceSetupTitle => 'Навучыце Omi распазнаваць галасы';

  @override
  String voiceSetupProgress(int done, int total) {
    return 'Выканана: $done/$total';
  }

  @override
  String get voiceSetupReadyTitle => 'Распазнаванне голасу ўключана';

  @override
  String voiceSetupReadyCount(int count, int total) {
    return 'Галасы, якія распазнае Omi: $count/$total';
  }

  @override
  String get voiceSetupOwnVoice => 'Ваш голас';

  @override
  String get voiceSetupOwnVoiceDone => 'Omi ведае ваш голас';

  @override
  String get voiceSetupOwnVoiceTodo => 'Каб Omi не блытаў вас з кімсьці іншым';

  @override
  String get voiceSetupCloudAudio => 'Аўдыя ў воблаку';

  @override
  String get voiceSetupCloudAudioDone => 'Запісы захоўваюцца, каб Omi мог вучыцца на іх';

  @override
  String get voiceSetupCloudAudioTodo => 'Omi вывучае кожны голас па захаваных запісах';

  @override
  String get voiceSetupRemember => 'Запамінаць названыя вамі галасы';

  @override
  String get voiceSetupRememberDone => 'Omi захоўвае кароткі ўзор голасу кожнага названага вамі чалавека';

  @override
  String get voiceSetupRememberTodo => 'Omi захоўвае кароткі ўзор голасу, калі вы называеце чалавека';

  @override
  String get voiceSetupTurnOn => 'Уключыць';

  @override
  String get voiceSetupTeach => 'Навучыць Omi';

  @override
  String voiceBlockerRememberDetail(String name) {
    return 'Уключыце, каб Omi распазнаў $name наступным разам.';
  }

  @override
  String get voiceBlockerCloudTitle => 'Аўдыя ў воблаку выключана';

  @override
  String voiceBlockerCloudDetail(String name) {
    return 'Omi вывучае галасы па захаваных запісах. Уключыце аўдыя ў воблаку, каб Omi распазнаў $name.';
  }

  @override
  String get voiceNotSaved => 'Голас не захаваны';

  @override
  String get personVoiceSection => 'Голас';

  @override
  String personVoiceRecognized(String name) {
    return 'Omi распазнае голас $name';
  }

  @override
  String personVoiceLearning(String name) {
    return 'Omi вывучае голас $name…';
  }

  @override
  String get personVoiceNoSample => 'Узору голасу пакуль няма';

  @override
  String personVoiceNoSampleDetail(String name) {
    return 'Пазначце $name у размове, і Omi захавае кароткі ўзор голасу.';
  }

  @override
  String personVoiceNeedsSeconds(int seconds, String name) {
    return 'Яшчэ каля $seconds s выразнай гаворкі ад $name — і Omi вывучыць голас.';
  }

  @override
  String confidenceNextVoiceSetup(String name) {
    return 'Omi таксама патрэбны ўзор голасу $name. Спачатку скончыце наладжванне голасу ў раздзеле «Людзі».';
  }

  @override
  String confidenceNextVoiceLabel(String name) {
    return 'Omi таксама патрэбны ўзор голасу $name. Пазначце гэтага чалавека ў размове.';
  }

  @override
  String peopleDeletePartial(int deleted, int total) {
    return 'Не ўдалося выдаліць усіх: выдалена $deleted/$total. Паспрабуйце яшчэ раз выдаліць астатніх.';
  }

  @override
  String get voiceProfileEndToTeach =>
      'Omi зараз запісвае размову. Завяршыце яе: Omi захавае запіс як звычайна, а потым пачне слухаць ваш голас.';

  @override
  String get voiceProfileEndAndTeach => 'Завяршыць размову і навучыць';

  @override
  String get voiceProfileOmiPaused => 'Ваш Omi прыпынены. Аднавіце запіс, каб навучыць Omi вашаму голасу.';

  @override
  String get voiceProfileCouldNotResume => 'Не ўдалося аднавіць запіс. Паспрабуйце яшчэ раз.';

  @override
  String get voiceProfileCouldNotEnd => 'Не ўдалося завяршыць размову. Паспрабуйце яшчэ раз.';

  @override
  String get voiceSetupReadyEmpty => 'Назавіце кагосьці ў размове, і Omi вывучыць голас';

  @override
  String get storageOnThisPhone => 'На гэтым тэлефоне';

  @override
  String get storageOnYourOmi => 'На вашым Omi';

  @override
  String storageOnPhoneAndOmi(String phone, String device) {
    return 'На гэтым тэлефоне $phone · На вашым Omi $device';
  }

  @override
  String storageDeletePendingTitle(String duration) {
    return 'Выдаліць $duration аўдыё?';
  }

  @override
  String phoneKeptAudioTitle(String duration) {
    return '$duration на вашым тэлефоне';
  }

  @override
  String get phoneKeptAudioSubtitle =>
      'Omi пакінуў гэта на вашым тэлефоне. Ваш тэлефон бясплатна ператварае яго ў транскрыпцыю падчас зарадкі.';

  @override
  String get phoneKeptAudioTranscribing => 'Расшыфроўка на гэтым тэлефоне…';

  @override
  String get phoneKeptAudioSettingUp => 'Падрыхтоўка расшыфроўкі на тэлефоне';

  @override
  String get phoneKeptAudioWaitingForWifi => 'Падключыцеся да Wi-Fi, каб наладзіць расшыфроўку на тэлефоне';

  @override
  String get phoneKeptAudioUnsupported =>
      'Гэты тэлефон не можа рабіць транскрыпцыю на прыладзе. Абнавіцеся да Omi Pro для транскрыпцыі ў воблаку.';

  @override
  String get processOnPhoneNow => 'Транскрыпцыя на гэтым тэлефоне';

  @override
  String get useThisMonthsMinutes => 'Выкарыстаць хвіліны гэтага месяца';

  @override
  String get phoneKeptUploadStarted => 'Загрузка з выкарыстаннем хвілін гэтага месяца';

  @override
  String cloudHeldAudioTitle(String duration) {
    return '$duration чакае';
  }

  @override
  String get heldAudioWaitingTitle => 'Чакае апрацоўкі';

  @override
  String get heldAudioWaitingStatus => 'Чакае апрацоўкі';

  @override
  String get heldAudioKeptNotice => 'Захавана на вашым тэлефоне. Нашы серверы трымаюць яго 60 дзён.';

  @override
  String get heldAudioUpgradeToProcess => 'Абнавіце, каб апрацаваць зараз';

  @override
  String get cloudHeldAudioBody =>
      'Апрацоўка зараз выкарыстоўвае хвіліны гэтага месяца, пачынаючы з самых новых запісаў.';

  @override
  String get cloudHeldAudioProcessing => 'Апрацоўваецца';

  @override
  String heldProcessStarted(String duration) {
    return 'Апрацоўваецца $duration';
  }

  @override
  String heldProcessPartial(String processed, String left) {
    return 'Апрацоўваецца $processed. На $left не хапіла хвілін гэтага месяца.';
  }

  @override
  String get heldProcessNoMinutes => 'На гэты месяц хвілін не засталося';

  @override
  String get heldProcessNothingWaiting => 'Няма запісаў, якія чакаюць апрацоўкі';

  @override
  String get onDeviceChargingOnly => 'Спампоўваць толькі падчас зарадкі';

  @override
  String get onDeviceModelChoice => 'Мадэль';

  @override
  String get onDeviceModelChoiceBody =>
      'Кожная мадэль падтрымлівае розныя мовы. Спампоўваецца толькі тая, якой вы карыстаецеся.';

  @override
  String get onDeviceModelAuto => 'Аўтаматычна';

  @override
  String onDeviceModelAutoValue(String model) {
    return 'Аўтаматычна ($model)';
  }

  @override
  String onDeviceModelAutoBody(String model) {
    return 'Выбірае мадэль для мовы транскрыпцыі. У вас выкарыстоўваецца $model.';
  }

  @override
  String get onDeviceModelParakeetBody =>
      '25 еўрапейскіх моў, у тым ліку англійская, іспанская, французская, нямецкая, італьянская, партугальская, польская, нідэрландская, руская і ўкраінская.';

  @override
  String get onDeviceModelSenseVoiceBody => 'Кітайская, кантонская, японская, карэйская і англійская мовы.';

  @override
  String get onDeviceModelWhisperSmallBody =>
      'Амаль 100 моў. Выкарыстоўвайце яе, калі іншыя мадэлі не падтрымліваюць вашу мову.';

  @override
  String get onDeviceModelWhisperBaseBody => 'Амаль 100 моў. Меншая і хутчэйшая, але менш дакладная.';

  @override
  String get onDeviceModelLowMemory =>
      'У гэтым тэлефоне менш за 6 ГБ памяці, таму ён выкарыстоўвае Whisper base замест большых мадэляў.';

  @override
  String get onDeviceModelSwitchTitle => 'Пераключыць мадэль распазнавання маўлення?';

  @override
  String onDeviceModelSwitchMessage(String model, String size) {
    return 'Бягучая мадэль будзе выдалена з гэтага тэлефона, а $model ($size) будзе спампавана.';
  }

  @override
  String get onDeviceModelSwitch => 'Пераключыць';

  @override
  String get firmwareBatteryNeedsCharger =>
      'Пакладзіце Omi на зарадную прыладу для абнаўлення. Паказанне батарэі можа быць неактуальным.';

  @override
  String get pairingDeviceStillConnecting => 'Усё яшчэ падключаем · трымаеце побач з тэлефонам';

  @override
  String get pairingDeviceTapToRetry => 'Націсніце, каб паспрабаваць яшчэ раз';

  @override
  String get pairingStopConnecting => 'Спыніць падключэнне';

  @override
  String pairingNotNearbyCount(int count) {
    return 'Не поблизу ($count)';
  }

  @override
  String get recapRecordedTitle => 'Запісана';

  @override
  String get recapRecordedExplainer => 'Маўленне, запісанае ў размовах гэтай зводкі.';

  @override
  String get recapScreenTimeTitle => 'Экранны час';

  @override
  String get recapScreenTimeExplainer => 'З Omi для Mac. Паўзы даўжэй за 5 хвілін не ўлічваюцца.';

  @override
  String get recapNoMemories => 'Няма новых успамінаў у гэтай зводцы.';

  @override
  String get recapNoTasks => 'Няма новых задач у гэтай зводцы.';

  @override
  String get newOwnerOfferTitle => 'Перш чым пайсці';

  @override
  String get newOwnerOfferSubtitle => 'Атрымайце першы год Omi Pro па разовай цане для новых уладальнікаў.';

  @override
  String get newOwnerOfferPeriod => 'за першы год';

  @override
  String newOwnerOfferThen(String regular) {
    return 'Потым $regular/год. Адмяняйце ў любы час.';
  }

  @override
  String newOwnerOfferEnds(String date) {
    return 'Прапанова заканчваецца $date';
  }

  @override
  String get newOwnerOfferCta => 'Атрымаць прапанову';

  @override
  String newOwnerOfferFinePrint(String price, String regular) {
    return 'Сёння спісваецца $price. Падпіска падаўжаецца па $regular/год, калі вы не адменіце яе ў «Параметры > План і выкарыстанне».';
  }

  @override
  String newOwnerOfferRowMinutesMeta(String price, String date) {
    return 'Першы год Pro за $price да $date';
  }

  @override
  String get newOwnerOfferLastDayTitle => 'Апошні дзень цаны для новых уладальнікаў';

  @override
  String newOwnerOfferLastDayMeta(String price, String date) {
    return 'Прапанова $price за першы год Pro заканчваецца $date';
  }

  @override
  String get connectAgentAdd => 'Дадаць агента';

  @override
  String get connectAgentAddTitle => 'Дадаць агента';

  @override
  String get connectAgentAddHint => 'Claude Code, Codex, мой памочнік…';

  @override
  String get connectAgentAddNameEmpty => 'Увядзіце назву для агента.';

  @override
  String connectAgentAddNameTooLong(int max) {
    return 'Выкарыстоўвайце не больш за $max сімвалаў.';
  }

  @override
  String get connectAgentAddNameReserved => 'Выкарыстоўвайце назву без «(Omi app)».';

  @override
  String connectAgentAddNameTaken(String name) {
    return 'Вы ўжо падключылі агента з назвай $name. Адкрыйце яго са спісу.';
  }

  @override
  String get connectAgentKeyCopiedNote =>
      'Ключ скапіраваны. Устаўце яго толькі ў сховішча сакрэтаў вашага агента, а потым ачысціце буфер абмену.';

  @override
  String get connectAgentCopyKeyQuestion => 'Скапіраваць сам ключ?';

  @override
  String connectAgentCopyKeyMessage(String name) {
    return 'Усе, хто мае гэты ключ, могуць чытаць вашыя ўспаміны і размовы ў Omi, пакуль вы яго не адклічаеце. Устаўце яго толькі ў сховішча сакрэтаў $name, ніколі ў чат.';
  }

  @override
  String get connectAgentCopyKey => 'Скапіраваць ключ';

  @override
  String get connectAgentKeyWhat => 'Ключ';

  @override
  String disconnectAgentQuestion(String name) {
    return 'Адключыць $name?';
  }

  @override
  String get connectMuseStepPrompt => 'Устаўце запыт у Muse';

  @override
  String get connectMuseStepClientId => 'Увядзіце ID кліента Omi';

  @override
  String get connectMuseStepApprove => 'Адкрыйце спасылку і ўвайдзіце ў Omi';

  @override
  String get connectMuseCopyClientId => 'Скапіраваць ID кліента';

  @override
  String get connectMuseClientIdWhat => 'ID кліента';

  @override
  String get homeAgentCardTitle => 'Падключыце да Omi AI-інструменты, якімі вы ўжо карыстаецеся';

  @override
  String get onboardingAiToolsTitle => 'Які ШІ вы выкарыстоўваеце?';

  @override
  String get onboardingAiToolsOther => 'Іншае';

  @override
  String get moreAgents => 'Яшчэ агенты';

  @override
  String get moreApps => 'Яшчэ праграмы';

  @override
  String get connectAgentAgents => 'Агенты';

  @override
  String get connectAgentWaitingToConnect => 'Чакае падключэння';

  @override
  String get connectAgentLinkOnce => 'Спасылка працуе адзін раз і мінае праз 1 гадзіну.';

  @override
  String get connectAgentNewLinkShort => 'Новая спасылка';

  @override
  String get onboardingAiToolsNone => 'Я не выкарыстоўваю інструменты AI';

  @override
  String get onboardingAiToolsPick => 'Абярыце адзін, каб падключыць яго да Omi.';

  @override
  String get deviceLinkNotConnected => 'Не падключана';

  @override
  String deviceLinkNotConnectedSince(String time) {
    return 'Не падключана з $time';
  }

  @override
  String deviceLinkNotNearby(String device) {
    return 'Поблизу няма $device';
  }

  @override
  String get deviceLinkNotNearbyHint => 'Паднясіце прыладу бліжэй або праверце, ці яна зараджана';

  @override
  String get yourDaysTitle => 'Вашы дні';

  @override
  String get yourDaysPreviousWeek => 'Папярэдні тыдзень';

  @override
  String get yourDaysNextWeek => 'Наступны тыдзень';

  @override
  String get yourDaysPreviousMonth => 'Папярэдні месяц';

  @override
  String get yourDaysNextMonth => 'Наступны месяц';

  @override
  String get yourDaysLoadFailed => 'Не ўдалося загрузіць вашы дні';

  @override
  String get yourDaysCountsPartial => 'У гэтых падліках можа бракаваць некаторых размоў';

  @override
  String get yourDaysAskAboutWeek => 'Спытаць пра гэты тыдзень';

  @override
  String get yourDaysTodaySoFar => 'Сёння пакуль';

  @override
  String yourDaysRecapTonight(String time) {
    return 'падсумаванне сёння ў $time';
  }

  @override
  String get yourDaysNoRecapYet => 'Падсумавання яшчэ няма';

  @override
  String get yourDaysWriteRecap => 'Напісаць падсумаванне';

  @override
  String get yourDaysWriting => 'Пішацца…';

  @override
  String get yourDaysNothingRecorded => 'Нічога не запісана';

  @override
  String get yourDaysLight => 'Мала';

  @override
  String get yourDaysBusy => 'Шмат';

  @override
  String yourDaysDayCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count дні',
      one: '1 дзень',
    );
    return '$_temp0';
  }

  @override
  String get yourDaysSummarize => 'Падсумаваць гэтыя дні';

  @override
  String get yourDaysAsk => 'Спытаць пра іх';

  @override
  String get yourDaysSeeConversations => 'Паглядзець размовы';

  @override
  String yourDaysSummarizePrompt(String range) {
    return 'Падсумаваць мае дні ($range): што адбылося, якія рашэнні былі прынятыя і што яшчэ застаецца адкрытым.';
  }

  @override
  String get activityLogTitle => 'Журнал актыўнасці';

  @override
  String get activityLogChangesTitle => 'Змены ад Omi';

  @override
  String get activityLogHistoryTitle => 'Гісторыя апрацоўкі';

  @override
  String get activityLogHistoryEmpty => 'Няма чаго паказаць';

  @override
  String get activityLogAllChanges => 'Усе змены';

  @override
  String activityLogTidiedPeople(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Упарадкавана $count асоб',
      one: 'Упарадкавана 1 асоба',
    );
    return '$_temp0';
  }

  @override
  String activityLogChangedMemories(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Абноўлена $count успамінаў',
      one: 'Абноўлена 1 ўспамін',
    );
    return '$_temp0';
  }

  @override
  String activityLogChangedTasks(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Абноўлена $count задач',
      one: 'Абноўлена 1 задача',
    );
    return '$_temp0';
  }

  @override
  String activityLogFixedTerms(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Выпраўлена $count напісанняў',
      one: 'Выпраўлена 1 напісанне',
    );
    return '$_temp0';
  }

  @override
  String activityLogChangedConversations(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Абноўлена $count размоў',
      one: 'Абноўлена 1 размова',
    );
    return '$_temp0';
  }

  @override
  String activityLogMadeChanges(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Унесена $count змен',
      one: 'Унесена 1 змена',
    );
    return '$_temp0';
  }

  @override
  String dayPageRecordingAt(String time) {
    return 'Запіс · $time';
  }

  @override
  String dayPageDreamPeople(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Dream упарадкаваў $count асоб',
      one: 'Dream упарадкаваў 1 асобу',
    );
    return '$_temp0';
  }

  @override
  String dayPageDreamChanges(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Dream унёс $count змен',
      one: 'Dream унёс 1 змену',
    );
    return '$_temp0';
  }

  @override
  String phoneOnlyCardTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count запісаў толькі на гэтым тэлефоне',
      one: '1 запіс толькі на гэтым тэлефоне',
    );
    return '$_temp0';
  }

  @override
  String phoneOnlySendBefore(String date) {
    return 'Адправіць да $date';
  }

  @override
  String get phoneOnlyTapToTryAgain => 'Націсніце, каб паспрабаваць зноў';

  @override
  String get phoneOnlyRecordingPaused => 'Запіс прыпынены';

  @override
  String get phoneOnlySheetTitle => 'Толькі на гэтым тэлефоне';

  @override
  String get phoneOnlySheetBody => 'Omi можа расшыфраваць аўдыё да 60 дзён пасля запісу.';

  @override
  String phoneOnlyDaysLeft(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Засталося $count дзён',
      one: 'Застаўся 1 дзень',
      zero: 'Апошні дзень',
    );
    return '$_temp0';
  }

  @override
  String get phoneOnlyTranscribeAll => 'Расшыфраваць усе';

  @override
  String get phoneOnlyTranscribeBoth => 'Расшыфраваць абодва';

  @override
  String get phoneOnlyRemindLater => 'Нагадаць праз 3 дні';

  @override
  String get phoneOnlySaveAudio => 'Захаваць аўдыё';

  @override
  String get phoneOnlySaveAll => 'Захаваць усё';

  @override
  String get phoneOnlySaveFailed => 'Не ўдалося захаваць аўдыё.';

  @override
  String get phoneOnlyTooOld => 'Занадта стары для расшыфроўкі';

  @override
  String get yourDaysAskWeekDraft => 'Падсумуй гэты тыдзень';

  @override
  String get yourDaysAskDaysDraft => 'Падсумуй гэтыя дні';

  @override
  String activityLogMoreChanges(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '+яшчэ $count',
      one: '+яшчэ 1',
    );
    return '$_temp0';
  }

  @override
  String get connectAgentIntroTitle => 'Падключыце Omi да сваіх ШІ-агентаў';

  @override
  String get onboardingAiToolsMemoryTitle => 'Дайце свайму ШІ памяць';

  @override
  String get onboardingAgentExample1 => 'Прыя папрасіла рахунак для Хальворсена да чацвярга. Падрыхтаваць?';

  @override
  String get onboardingAgentExample2 => 'Маркус хоча абмеркаваць цэны ў аўторак а 10-й. Даслаць запрашэнне?';

  @override
  String get onboardingAgentExample3 => 'Дана: падаўжэнне залежыць ад выпраўлення адаптацыі. Падрыхтаваць адказ?';

  @override
  String get onboardingAgentExample4 => 'Лена сказала, што выезд перанеслі ў Эшвіл. Перабраніраваць гатэль?';

  @override
  String get onboardingAgentExample5 => 'Джуну патрэбна анкета па бяспецы да званка з Acme. Пачаць запаўняць?';

  @override
  String get onboardingAgentExample6 => 'Інэс: радзе патрэбны адток кліентаў, а не выручка. Перарабіць справаздачу?';

  @override
  String get onboardingAgentExample7 => 'Том перанёс вашу сустрэчу на сераду і папрасіў чарнавік плана загадзя.';

  @override
  String get onboardingAgentExample8 => 'Кэндзі хоча пяць кандыдатаў на сумоўі да 14-га. Скараціць спіс?';

  @override
  String get onboardingAgentExample9 => 'Вы абяцалі Бэну адказаць пра цану пілота пасля званка. Падрыхтаваць адказ?';

  @override
  String get onboardingAgentExample10 => 'Камандзе Розы патрэбны пісьмовы план міграцыі да абмеркавання ў панядзелак.';

  @override
  String get onboardingAgentExample11 => 'У Міі дзень нараджэння ў суботу. Яна згадвала сінюю куртку. Пашукаць?';

  @override
  String get onboardingAgentExample12 => 'У чэрвені бабулі споўніцца 90. Нагадаць патэлефанаваць ёй у той тыдзень?';

  @override
  String get onboardingAgentExample13 => 'Ёна хоча набор з чырвоным робатам на дзень нараджэння. Пашукаць?';

  @override
  String get onboardingAgentExample14 => 'Выступ Кэйко ў чацвер а 18:00. Перанесці ваш званок на іншы час?';

  @override
  String get onboardingAgentExample15 => 'Сястра Раві прыедзе ў пятніцу. Прапанаваць вячэру на чацвярых?';

  @override
  String get onboardingAgentExample16 => 'Ваша гадавіна 14-га. Вы згадвалі, што Марэн хоча прайгравальнік пласцінак.';

  @override
  String get onboardingAgentExample17 => 'Хана папрасіла ваш рэцэпт хлебнай закваскі. Даслаць?';

  @override
  String get onboardingAgentExample18 => 'У красавіку маме споўніцца 60. Пачаць планаваць паездку ў Кіёта?';

  @override
  String get onboardingAgentExample19 => 'Вы абяцалі Нур фота са свята Ід. Даслаць іх цяпер?';

  @override
  String get onboardingAgentExample20 => 'Дэў прылятае ў пятніцу а 9:40. Вы абяцалі яго сустрэць. Дадаць у каляндар?';

  @override
  String get onboardingAgentExample21 => 'Сантэхнік прыйдзе ў аўторак з 8 да 12. Заняць гэты час у календары?';

  @override
  String get onboardingAgentExample22 => 'Механік: рамонт тармазоў за 640 долараў патрэбны да сакавіка. Нагадаць?';

  @override
  String get onboardingAgentExample23 => 'Спадарыня Акафор: бланк на экскурсію трэба здаць да панядзелка. Нагадаць?';

  @override
  String get onboardingAgentExample24 => 'Гаспадар: з 1 лютага арэнда 1850 долараў. Праверыць дату паведамлення?';

  @override
  String get onboardingAgentExample25 => 'У вас скончыліся яйкі і аўсянае малако. Дадаць іх у спіс?';

  @override
  String get onboardingAgentExample26 => 'Супрацоўнік сказаў, што пашпарт дзейнічае да мая. Пачаць замену?';

  @override
  String get onboardingAgentExample27 => 'Фартэпіяна цяпер па чацвяргах а 16:15. Змяніць час, калі забіраць Маю?';

  @override
  String get onboardingAgentExample28 => 'Ветэрынар сказаў, што Бісквіту патрэбна прышчэпка 3 сакавіка. Запісаць?';

  @override
  String get onboardingAgentExample29 => 'Аддзел дазволаў у пятніцу зачыняецца а 16-й. Схадзіць у чацвер?';

  @override
  String get onboardingAgentExample30 => 'Бухгалтар просіць чэкі да 31 студзеня. Стварыць для іх папку?';

  @override
  String get onboardingAgentExample31 => 'Вы хацелі вывучыць партугальскую. Вылучыць па 10 хвілін штодня?';

  @override
  String get onboardingAgentExample32 => 'Вы назвалі рамэн на Пятай найлепшым у горадзе. Месца захавана.';

  @override
  String get onboardingAgentExample33 => 'Вы тройчы згадалі марафон на гэтым тыдні. Скласці план трэніровак?';

  @override
  String get onboardingAgentExample34 => 'Трое параілі адну і тую ж кнігу пра Кіёта. Яна ў вашым спісе для чытання.';

  @override
  String get onboardingAgentExample35 => 'Вы абяцалі ператэлефанаваць тату. Вылучыць 20 хвілін у нядзелю?';

  @override
  String get onboardingAgentExample36 => 'Захавалася ваша ідэя па дарозе дадому: міні-бібліятэка ў вестыбюлі.';

  @override
  String get onboardingAgentExample37 => 'Вы хочаце спытаць Маю пра працу ў чацвер. Падрыхтаваць нататкі?';

  @override
  String get onboardingAgentExample38 => 'У канспекце лекцыі тры асноўныя ідэі і ваша пытанне. Паказаць?';

  @override
  String get onboardingAgentExample39 => 'За вячэрай вы сказалі, што Лісабон быў у 2019-м, а не ў 2018-м. Праверыць?';

  @override
  String get onboardingAgentExample40 => 'На прагулцы вы абяцалі Джэн рэцэпт. Даслаць яго цяпер?';

  @override
  String get onboardingAgentExample41 => 'Дачка тройчы пыталася пра Месяц. Падрыхтаваць просты адказ для яе?';

  @override
  String get onboardingAgentExample42 => 'Вы назвалі падрадчыка «хлопцам з фургонам». Паказаць яго нумар?';

  @override
  String get onboardingAgentExample43 => 'У калідоры вы сказалі: «Вернемся да бюджэту ў чацвер». Дадаць у каляндар?';

  @override
  String get onboardingAgentExample44 => 'У суботу вы планавалі бегчы 5 км. План у сіле? Нагадаць а 6:30?';

  @override
  String get onboardingAgentExample45 => 'Вы сказалі Ане, што паездка ў Берлін адмяняецца. Скасаваць бронь гатэля?';

  @override
  String get onboardingAgentExample46 => 'Вы казалі, што тайскі рэстаран да 22:00. Цяпер 21:40. Патэлефанаваць?';

  @override
  String get onboardingAgentExample47 => 'Вы казалі, што базілік вяне. Нагадаць паліць?';

  @override
  String get homeListeningHintMessage =>
      'Размаўляйце як звычайна. Кароткі змест з\'явіцца праз некалькі хвілін пасля таго, як вы скончыце.';

  @override
  String get homeSampleConversationTitle => 'Ваш першы дзень з Omi';

  @override
  String get homeSampleConversationLabel => 'Прыклад';

  @override
  String get homeSampleConversationSummary =>
      'Стаматалогія мусіць перанесці вашу чыстку зубоў з чацвярга. Прапанавалі пятніцу а 10 і пакінуць час, калі вы ператэлефануеце да серады.';

  @override
  String get homeSampleConversationTask => 'Патэлефанаваць у стаматалогію да серады і пацвердзіць пятніцу а 10';

  @override
  String get homeSampleConversationLine1 => 'Добры дзень, гэта стаматалогія. Нам трэба перанесці вашу чыстку ў чацвер.';

  @override
  String get homeSampleConversationLine2 => 'Пятніца можа падысці. Я праверу і ператэлефаную.';

  @override
  String get homeSampleConversationLine3 =>
      'Добра. У пятніцу а 10 ёсць час. Патэлефануйце да серады, і мы яго пакінем.';

  @override
  String phoneOnlySavePreparing(int done, int total) {
    final intl.NumberFormat doneNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String doneString = doneNumberFormat.format(done);
    final intl.NumberFormat totalNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String totalString = totalNumberFormat.format(total);

    return 'Падрыхтоўка $doneString з $totalString';
  }

  @override
  String phoneOnlySavePartial(int saved, int total, int failed) {
    final intl.NumberFormat savedNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String savedString = savedNumberFormat.format(saved);
    final intl.NumberFormat totalNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String totalString = totalNumberFormat.format(total);
    final intl.NumberFormat failedNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String failedString = failedNumberFormat.format(failed);

    return 'Захавана: $savedString з $totalString файлаў. Не ўдалося прачытаць: $failedString.';
  }

  @override
  String phoneOnlySaveNoSpace(int gigabytes) {
    final intl.NumberFormat gigabytesNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String gigabytesString = gigabytesNumberFormat.format(gigabytes);

    return 'Недастаткова вольнага месца. Каб захаваць гэта аўдыя, патрэбна каля $gigabytesString ГБ.';
  }

  @override
  String phoneOnlySaveUnmatchedTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Запісы, якія немагчыма звязаць з вашым акаўнтам: $count',
      one: '1 запіс немагчыма звязаць з вашым акаўнтам',
    );
    return '$_temp0';
  }

  @override
  String phoneOnlySaveUnmatchedMessage(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Яны могуць быць з іншага акаўнта, які выкарыстоўваўся на гэтым тэлефоне.',
      one: 'Ён можа быць з іншага акаўнта, які выкарыстоўваўся на гэтым тэлефоне.',
    );
    return '$_temp0';
  }

  @override
  String get phoneOnlyDownloadAll => 'Загрузіць усё';

  @override
  String get captureCheckSttKey => 'Праверка API-ключа';

  @override
  String get captureSttAudioRefused => 'Частка аўдыё без транскрыпцыі';

  @override
  String get capturePhoneWarm => 'Тэлефон нагрэўся, паўза';

  @override
  String cancelOfferMoreDaysBody(int days, String date) {
    return 'Атрымайце яшчэ $days дзён бясплатна. Цяпер ваш пробны перыяд доўжыцца да $date.';
  }

  @override
  String cancelOfferMoreDaysAccept(int days) {
    return 'Атрымаць яшчэ $days дзён бясплатна';
  }

  @override
  String cancelOfferMoreDaysApplied(String date) {
    return 'Гатова. Цяпер ваш бясплатны пробны перыяд доўжыцца да $date.';
  }

  @override
  String cancelOfferPerMonthFirstYear(String price) {
    return '$price/мес. у першы год';
  }

  @override
  String cancelOfferPerMonthNextYear(String price) {
    return '$price/мес. у наступны год';
  }

  @override
  String cancelOfferBilledYearly(String amount, String date, String renewal) {
    return 'Аплата раз на год: $amount $date, потым $renewal у год. Сёння нічога не спісваецца.';
  }

  @override
  String cancelOfferSwitchToYearly(String amount, String date, String renewal) {
    return 'Ваш план пераходзіць на гадавую аплату. Аплата раз на год: $amount $date, потым $renewal у год. Сёння нічога не спісваецца.';
  }

  @override
  String cancelOfferStayPerMonth(String price) {
    return 'Застацца за $price/мес.';
  }

  @override
  String cancelOfferBilledApplied(String amount, String date) {
    return 'Гатова. Сума $amount будзе спісана $date.';
  }

  @override
  String cancelOfferConfirmTitle(String amount, String date) {
    return '$amount будзе спісана $date';
  }

  @override
  String cancelOfferConfirmBody(String price, String renewal) {
    return 'Гэта $price/мес. на год, потым $renewal у год. Сёння нічога не спісваецца.';
  }

  @override
  String cancelOfferConfirmSwitchBody(String price, String renewal) {
    return 'Ваш план пераходзіць на гадавую аплату. Гэта $price/мес. на год, потым $renewal у год. Сёння нічога не спісваецца.';
  }

  @override
  String get cancelOfferConfirmKeep => 'Захаваць мой план';

  @override
  String get cancelTrialTitle30 => 'Вазьміце 30 дзён бясплатна';

  @override
  String get cancelTrialTitle45 => 'Вазьміце яшчэ 15 дзён бясплатна';

  @override
  String get cancelTrialSub30 => 'Тыдзень праходзіць хутка. Увесь месяц за наш кошт.';

  @override
  String get cancelTrialSub45 => 'Яшчэ не ўпэўнены? Не спяшайцеся, гэта за наш кошт.';

  @override
  String get cancelTrialBadge => 'Аднаразовая прапанова';

  @override
  String get cancelTrialWas7 => '7 дзён';

  @override
  String get cancelTrialWas30 => '30 дзён';

  @override
  String get cancelTrialFree30 => '30 дзён\nбясплатна';

  @override
  String get cancelTrialFree45 => '45 дзён\nбясплатна';

  @override
  String get cancelTrialUnit => 'Omi Pro';

  @override
  String get cancelTrialToday => '\$0 сёння';

  @override
  String get cancelTrialTodayBody => 'Усё ў Pro застаецца адкрытым.';

  @override
  String get cancelTrialReminder => 'Без сюрпрызаў';

  @override
  String get cancelTrialReminderBody => 'Мы нагадаем за 3 дні да заканчэння.';

  @override
  String cancelTrialTermsYear(String date, String price) {
    return 'Бясплатна да $date, потым $price у год. Скасаваць можна ў любы момант да гэтага.';
  }

  @override
  String cancelTrialTermsMonth(String date, String price) {
    return 'Бясплатна да $date, потым $price у месяц. Скасаваць можна ў любы момант да гэтага.';
  }

  @override
  String get cancelTrialAccept30 => 'Атрымаць 30 дзён бясплатна';

  @override
  String get cancelTrialAccept45 => 'Атрымаць яшчэ 15 дзён бясплатна';

  @override
  String cancelPaidTitleMonth(String price) {
    return 'Наступны месяц за $price';
  }

  @override
  String get cancelPaidTitleYear => 'Аплацім палову наступнага года';

  @override
  String get cancelPaidSubtitle => 'Заставайцеся з Omi Pro і захавайце ўсе свае магчымасці.';

  @override
  String cancelPaidAcceptMonth(String price) {
    return 'Атрымаць месяц за $price';
  }

  @override
  String get cancelPaidAcceptYear => 'Атрымаць 6 месяцаў бясплатна';

  @override
  String get cancelPaidFreeYear => '6 месяцаў\nбясплатна';

  @override
  String get cancelPaidUnitYear => 'у наступным годзе падпіскі';

  @override
  String get cancelPaidUnitMonth => 'за цэлы месяц Omi Pro';

  @override
  String cancelPaidTodayYear(String date) {
    return 'Падпіска аплачана да $date.';
  }

  @override
  String cancelPaidTodayMonth(String price, String date) {
    return 'Ваш месяц за $price пачнецца $date.';
  }

  @override
  String get cancelPaidFact => 'Усе функцыі застануцца даступнымі';

  @override
  String get cancelPaidFactBody => 'Захавайце ўсе магчымасці Omi Pro.';

  @override
  String cancelPaidTermsMonth(String price, String date, String renewal, String renewalDate) {
    return '$price за месяц $date, потым $renewal у месяц з $renewalDate. Скасаваць можна ў любы момант.';
  }

  @override
  String cancelPaidTermsYear(String price, String date, String renewal, String renewalDate) {
    return '$price за год $date, потым $renewal у год з $renewalDate. Скасаваць можна ў любы момант.';
  }

  @override
  String get deviceCalendarTitle => 'Каляндар прылады';

  @override
  String get deviceCalendarConnectBody => 'Сінхранізуйце календары з гэтай прылады для нататак паседжанняў і чату.';

  @override
  String get deviceCalendarAccessOff => 'Доступ да календара выключаны. Уключыце яго ў Параметрах.';

  @override
  String get deviceCalendarNoCalendars => 'На гэтай прыладзе няма календароў.';

  @override
  String get deviceCalendarOnThisDevice => 'На гэтай прыладзе';

  @override
  String get deviceCalendarSynced => 'Каляндар сінхранізаваны';

  @override
  String get paywallTrialMonthlyNoTrial => 'Без бясплатнага пробнага перыяду';

  @override
  String paywallTrialChargedToday(String price) {
    return '$price, спісваецца сёння';
  }

  @override
  String get paywallPlanHeadline => 'Вось што вы атрымліваеце з Omi Pro.';

  @override
  String get syncWaitingAutoRetry =>
      'Ваша аўдыё захавана на гэтым тэлефоне. Omi будзе працягваць спрабаваць загрузіць яго аўтаматычна.';

  @override
  String get syncBackupChecking => 'Omi правярае, ці атрымаў сервер увесь аўдыё, запісаны ў рэальным часе.';

  @override
  String syncDeleteWholeRecording(int count) {
    return 'Гэта выдаліць усе аўдыёфайлы ў гэтым запісе ($count).';
  }

  @override
  String syncPhonePending(String duration) {
    return '$duration на гэтым тэлефоне без пацверджанай транскрыпцыі';
  }

  @override
  String get syncReviewRecordings => 'Прагледзець запісы';

  @override
  String syncPhoneReviewBody(String duration) {
    return 'Даслаць $duration запісаў з гэтага тэлефона ў Omi для транскрыпцыі? Гэта будзе выкарыстоўваць хмарныя хвіліны.';
  }

  @override
  String get syncSendToCloud => 'Даслаць у воблака';

  @override
  String get syncKeepOnPhone => 'Пакінуць на тэлефоне';

  @override
  String get syncPhoneReviewFailed =>
      'Гэтыя запісы зараз недаступныя для хмарнай транскрыпцыі. Спрабуйце яшчэ раз пазней.';

  @override
  String get checkingRecording => 'Праверка запісу…';

  @override
  String get noFailedRecordings => 'Няма няўдалых запісаў';

  @override
  String get reprocessShort => 'Перапрацаваць';

  @override
  String chatSourcesCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Крыніцы: $count',
      one: '1 крыніца',
    );
    return '$_temp0';
  }

  @override
  String get taskProjects => 'Праекты';

  @override
  String get taskProjectUnknown => 'Праект недаступны';

  @override
  String get taskProjectNew => 'Новы праект';

  @override
  String get taskProjectRename => 'Перайменаваць праект';

  @override
  String get taskProjectArchive => 'Архіваваць праект';

  @override
  String get taskProjectRestore => 'Аднавіць праект';

  @override
  String get taskProjectAnchor => 'Выберыце задачу без прызначэння, каб пачаць гэты праект.';

  @override
  String get taskProjectName => 'Назва праекта';

  @override
  String get taskProjectMove => 'Перамясціць у праект';

  @override
  String get taskProjectError => 'Не атрымалася абнавіць праект. Паспрабуйце яшчэ раз.';

  @override
  String get taskProjectLoadError => 'Не атрымалася загрузіць праекты.';

  @override
  String get taskProjectPartial =>
      'Некаторыя задачы не ўдалося перамясціць. Праверце, ці адносяцца праект і задачы да адной мэты.';

  @override
  String get taskProjectArchived => 'Архівавана';

  @override
  String get taskProjectMismatch => 'Выберыце адкрыты праект з той самай мэтай.';

  @override
  String taskProjectAuto(String name) {
    return 'Дададзена ў $name';
  }

  @override
  String get taskProjectCreateFailed => 'Не атрымалася стварыць новы праект. Магчыма, гэтая задача ўжо мае праект.';

  @override
  String get projectCreateAction => 'Стварыць праект';

  @override
  String get projectFirstTask => 'Першая задача';

  @override
  String get projectChooseTask => 'Выбраць наяўную задачу';

  @override
  String get projectNoProjects => 'Пакуль няма праектаў';

  @override
  String get projectEmptyHint => 'Групуйце звязаныя задачы ў праекце, каб трымаць іх разам.';

  @override
  String get projectAlreadyExists => 'Праект з такой назвай ужо існуе.';

  @override
  String get projectArchivedHint => 'Аднавіце гэты праект, перш чым дадаваць задачы.';

  @override
  String get projectSavedTaskRetry => 'Задачу захавана. Паспрабуйце яшчэ раз, каб завяршыць стварэнне праекта.';

  @override
  String get projectUseTask => 'Выкарыстаць гэту задачу';

  @override
  String get projectChooseTitle => 'Выберыце задачу';

  @override
  String get projectCreatedFeedback => 'Праект створаны';

  @override
  String get taskProjectPickerTitle => 'Праект';

  @override
  String get syncDetailsWaitingToUpload => 'Чакае загрузкі';

  @override
  String get syncDetailsOnDeviceOnly => 'Толькі на прыладзе';

  @override
  String get dreamReportExplainer =>
      'Dream наводзіць парадак у вашым акаўнце ў фонавым рэжыме. Ён выпраўляе памылкі друку і памылкова пачутыя імёны ў размовах, аб\'ядноўвае дублікаты і ператварае тое, пра што вы размаўляеце, ва ўспаміны і прапанаваныя задачы.';

  @override
  String get dreamReportPassExplainer =>
      'Кожны запуск — гэта адзін праход: адна праверка таго, што змянілася ў акаўнце з апошняга разу. Любое змяненне, якое робіць Dream, можна скасаваць у Апошніх змяненнях.';

  @override
  String get googleTasksDueDateOnly =>
      'Вашы задачы сінхранізуюцца з вашым акаўнтам Google Tasks. Google Tasks захоўвае дату выканання, але не час, таму ўласныя напаміны Omi ўсё роўна нагадаюць вам у зададзены час.';

  @override
  String get phoneRecordingsPickerTitle => 'Запісы на прыладзе';

  @override
  String get phoneRecordingsPickerHint =>
      'Выберыце запісы для расшыфроўкі ў воблаку. Нічога не будзе адпраўлена, пакуль вы не пацвердзіце.';

  @override
  String get phoneRecordingsSearch => 'Пошук па дні або часу';

  @override
  String get phoneRecordingFromOmi => 'З Omi';

  @override
  String phoneRecordingsSelected(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Выбрана $count запісаў',
      one: 'Выбраны 1 запіс',
    );
    return '$_temp0';
  }

  @override
  String phoneRecordingsSendDuration(String duration) {
    return 'Адправіць $duration у воблака';
  }

  @override
  String phoneRecordingsSendTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Адправіць $count запісаў у воблака?',
      one: 'Адправіць 1 запіс у воблака?',
    );
    return '$_temp0';
  }

  @override
  String get storageSavedBackupsTitle => 'Захаваныя рэзервовыя копіі размоў';

  @override
  String get storageSavedBackupsSubtitle =>
      'Вашы размовы ўжо захаваны. Выдаленне гэтых копій з тэлефона вызваліць месца, але кароткія пропускі, якія прапусціла расшыфроўка на прыладзе, ужо не атрымаецца аднавіць.';

  @override
  String get storageDeleteBackups => 'Выдаліць рэзервовыя копіі з гэтага тэлефона';

  @override
  String storageDeleteBackupsTitle(String duration) {
    return 'Выдаліць $duration рэзервовых копій размоў?';
  }

  @override
  String get storageDeleteBackupsMessage =>
      'Вашы захаваныя размовы застануцца. Кароткія пропускі, якія прапусціла расшыфроўка на прыладзе, пасля ўжо нельга будзе аднавіць з гэтых копій. Падчас выдалення сінхранізацыя прыпыняецца.';

  @override
  String storageDeleteAllBackupsNote(String duration) {
    return 'Таксама выдаляе $duration рэзервовых копій захаваных размоў. Кароткія пропускі, якія прапусціла расшыфроўка на прыладзе, ужо нельга будзе аднавіць.';
  }

  @override
  String get diagnosticsHistoryUnavailable => 'Гісторыя падключэння недаступная';

  @override
  String get beeAudioKeyTitle => 'Аўдыяключ Bee';

  @override
  String get beeAudioKeyIntro =>
      'Прашыўка Bee 0.6.1 і навейшыя шыфруюць аўдыя. Omi расшыфроўвае яго на гэтым тэлефоне ключом вашага бранзалета. Бранзалет, які ўжо мае ключ, не прыме новы, таму Omi патрэбны ключ, які ён ужо выкарыстоўвае. Атрымайце яго праз уваход у Bee або ўстаўце, калі ён у вас ёсць. Ключ дастаткова атрымаць адзін раз, потым ён выкарыстоўваецца паўторна.';

  @override
  String get beeAudioKeyStoredNone => 'Для гэтага бранзалета ключ не захаваны';

  @override
  String get beeAudioKeyStoredToken => 'Захавана: поўны токен ключа Bee';

  @override
  String get beeAudioKeyStoredBareKey => 'Захавана: 16-байтавы аўдыяключ';

  @override
  String beeAudioKeyLastConnection(String status) {
    return 'Апошняе падключэнне: $status';
  }

  @override
  String get beeAudioKeyFetchTitle => 'Атрымаць ключ праз уваход у Bee';

  @override
  String get beeAudioKeyFetchBody =>
      'Omi робіць тыя ж запыты, што і праграма Bee. Устаўце токен сеанса (загаловак x-bee-token з запыту праграмы Bee) і фразу аднаўлення або значэнні x-bee-proof і x-bee-secret з таго ж запыту. Яны адпраўляюцца толькі на серверы Bee і не захоўваюцца. Захоўваецца толькі атрыманы ключ, у бяспечным сховішчы гэтага тэлефона.';

  @override
  String get beeAudioKeyConnectFirst => 'Спачатку падключыце бранзалет, каб Omi змог прачытаць яго ID прылады.';

  @override
  String get beeAudioKeySessionTokenLabel => 'Токен сеанса (x-bee-token)';

  @override
  String get beeAudioKeyPassphraseLabel => 'Фраза аднаўлення';

  @override
  String get beeAudioKeyOrProofSecret => 'Або замест фразы аднаўлення:';

  @override
  String get beeAudioKeyProofLabel => 'Доказ (x-bee-proof)';

  @override
  String get beeAudioKeySecretLabel => 'Сакрэт (x-bee-secret)';

  @override
  String get beeAudioKeyFetchButton => 'Атрымаць ключ';

  @override
  String get beeAudioKeyFetching => 'Атрыманне...';

  @override
  String get beeAudioKeyPasteTitle => 'Устаўце ключ, які ў вас ужо ёсць';

  @override
  String get beeAudioKeyPasteBody =>
      'Устаўце 16-байтавы аўдыяключ або поўны 108-байтавы токен ключа Bee у фармаце hex або base64. Падыходзіць і цэлы кадр усталёўкі ключа: пачатковыя 18 C0 будуць выдалены аўтаматычна.';

  @override
  String get beeAudioKeyPasteLabel => 'Ключ або токен ключа';

  @override
  String get beeAudioKeyInvalid => 'Чакаўся 16-байтавы ключ або 108-байтавы токен ключа Bee у фармаце hex або base64.';

  @override
  String get beeAudioKeyWrongBracelet => 'Гэты токен ключа выдадзены для іншага бранзалета.';

  @override
  String get beeAudioKeySave => 'Захаваць ключ';

  @override
  String get beeAudioKeyReplace => 'Замяніць ключ';

  @override
  String get beeAudioKeyCopy => 'Скапіяваць ключ';

  @override
  String get beeAudioKeyRemove => 'Выдаліць ключ';

  @override
  String get beeAudioKeyRemoveTitle => 'Выдаліць аўдыяключ Bee?';

  @override
  String get beeAudioKeyRemoveBody =>
      'Omi не зможа расшыфроўваць аўдыя з гэтага бранзалета, пакуль вы зноў не дадасце ключ. Ключ на бранзалеце не змяняецца. Калі хочаце захаваць ключ, спачатку скапіюйце яго.';

  @override
  String get beeAudioKeySaved => 'Ключ захаваны. Адключыце і зноў падключыце бранзалет, каб выкарыстаць яго.';

  @override
  String get beeAudioKeyCopied => 'Ключ скапіяваны. Захоўвайце яго ў надзейным месцы.';

  @override
  String get beeAudioKeySaveFailed => 'Не ўдалося захаваць ключ.';

  @override
  String get beeAudioKeyFetchFailed => 'Не ўдалося атрымаць ключ. Паспрабуйце яшчэ раз.';

  @override
  String get beeFetchSessionRejected => 'Bee не прыняў токен сеанса. Скапіюйце новы і паспрабуйце яшчэ раз.';

  @override
  String get beeFetchRecoveryNotFound => 'Bee не вярнуў ключ аднаўлення для гэтага ўліковага запісу.';

  @override
  String get beeFetchWrongPassphrase => 'Фраза аднаўлення не супала. Праверце словы і паспрабуйце яшчэ раз.';

  @override
  String get beeFetchCredentialsRejected => 'Bee не прыняў доказ і сакрэт.';

  @override
  String get beeFetchUnreadableResponse => 'Адказ Bee не ўтрымліваў токен ключа для гэтага бранзалета.';

  @override
  String get beeFetchNetwork => 'Не ўдалося звязацца з серверамі Bee. Праверце злучэнне і паспрабуйце яшчэ раз.';

  @override
  String get beeFetchServerError => 'Сервер Bee вярнуў памылку. Паспрабуйце пазней.';

  @override
  String get beeEncryptionReady => 'Зашыфраванае аўдыя працуе.';

  @override
  String get beeEncryptionAwaitingAudio => 'Ключ усталяваны. Чакаем гук ад бранзалета, каб пацвердзіць яго.';

  @override
  String get beeEncryptionOpus => 'Бранзалет адпраўляе аўдыя Opus, якое Omi пакуль не дэкадуе з Bee.';

  @override
  String get beeEncryptionNoSecureIds => 'Бранзалет не адказаў на запыт бяспечнага ID.';

  @override
  String get beeEncryptionSealedNoKey =>
      'У бранзалета ўжо ёсць ключ. Атрымайце або ўстаўце яго тут, а потым падключыцеся зноў.';

  @override
  String get beeEncryptionNeedsFullToken =>
      'У бранзалета яшчэ няма ключа, і яму патрэбны поўны 108-байтавы токен ключа Bee. Атрымайце яго праз уваход у Bee.';

  @override
  String get beeEncryptionInstallNoReply => 'Бранзалет не адказаў на ўсталёўку ключа.';

  @override
  String get beeEncryptionInstallRejected => 'Бранзалет адхіліў токен ключа.';

  @override
  String get beeEncryptionNoSessionNonce => 'Бранзалет не адправіў nonce сеанса.';

  @override
  String get beeEncryptionKeyDoesNotDecrypt =>
      'Аўдыя паступае, але не расшыфроўваецца. Хутчэй за ўсё, захаваны ключ не ад гэтага бранзалета.';

  @override
  String get beeEncryptionSetupFailed =>
      'Не ўдалося наладзіць зашыфраванае аўдыя. Падключыцеся зноў, каб паўтарыць спробу.';

  @override
  String beeFirmwareNeedsKey(String name, String version) {
    return 'Ваш $name працуе на прашыўцы v$version, якая шыфруе аўдыя.\n\nOmi зможа дэкадаваць яго, калі атрымае аўдыяключ бранзалета: адкрыйце Параметры прылады, націсніце Аўдыяключ Bee, атрымайце ключ праз уваход у Bee або ўстаўце ключ, які ў вас ужо ёсць, а потым падключыцеся зноў.\n\nПакуль ключ не дададзены, запіс аўдыя з гэтай прашыўкай не працуе.';
  }

  @override
  String get beeAudioKeyCopyTitle => 'Скапіяваць ключ?';

  @override
  String get beeAudioKeyCopyBody =>
      'Любы, хто мае гэты ключ, можа расшыфраваць аўдыя з вашага бранзалета, а іншыя праграмы могуць чытаць буфер абмену. Адразу ўстаўце яго ў месца, даступнае толькі вам. Omi ачысціць буфер абмену праз 1 хвіліну.';

  @override
  String get restoreNoPlanHint =>
      'Актыўнага плана не знойдзена. Ці ўключае ваша пакупка Pro? Знайдзіце спасылку або код у лісце аб замове.';

  @override
  String get restoreEnterCode => 'Увесці код';

  @override
  String get shopifyClaimUsed => 'Гэта прапанова ўжо выкарыстана.';

  @override
  String get shopifyClaimHasPlan => 'У вас ужо ёсць актыўны план.';

  @override
  String get shopifyClaimRevoked => 'Гэтая прапанова больш недаступная.';

  @override
  String get shopifyClaimInvalid => 'Гэта спасылка недзейная. Знайдзіце арыгінальную спасылку ў лісце аб замове.';

  @override
  String get shopifyClaimFailed => 'Не ўдалося атрымаць Omi Pro. Спрабуйце яшчэ раз.';

  @override
  String shopifyClaimSuccess(String date) {
    return 'Omi Pro дзейнічае да $date.';
  }

  @override
  String get playRestoreOtherSignInTitle => 'Мы знайшлі ваш Omi Pro';

  @override
  String get playRestoreUnavailableTitle => 'Аднаўленне не завяршылася';

  @override
  String get summaryReadingTranscript => 'Чытаем транскрыпцыю…';

  @override
  String get summaryGeneratingTitle => 'Генерацыя назвы…';

  @override
  String get summarySafeToLeave => 'Працуе ў фонавым рэжыме · можна бяспечна выйсці';

  @override
  String get summaryStageTranscriptReady => 'Транскрыпцыя гатова';

  @override
  String get summaryStageTitleAndActionItems => 'Назва і задачы';

  @override
  String get freePlanPhoneOnlyDesc =>
      'Ваш бясплатны план робіць транскрыпцыю на вашым тэлефоне. Абнавіцеся, каб рабіць транскрыпцыю ў воблаку.';

  @override
  String get cloudHeldAudioBodyFree =>
      'Кожнае націсканне ператварае адзін запіс у транскрыпцыю, без рэзюмэ, выкарыстоўваючы хвіліны гэтага месяца.';

  @override
  String get phoneKeptAudioLinkedSubtitle =>
      'Гэта аўдыё належыць захаваным размовам, таму ваш тэлефон не можа ператварыць яго ў транскрыпцыю. Абнавіцеся да Omi Pro для транскрыпцыі ў воблаку.';

  @override
  String phoneKeptAudioMixedSubtitle(String freeAmount, String linkedAmount) {
    return 'Ваш тэлефон бясплатна ператварае $freeAmount у транскрыпцыю падчас зарадкі. Астатнія $linkedAmount належаць захаваным размовам і патрабуюць Omi Pro.';
  }

  @override
  String get continueOnThisPhone => 'Працягнуць на гэтым тэлефоне';

  @override
  String cloudTranscriptionEndsOn(String date) {
    return 'Транскрыпцыя ў воблаку заканчваецца $date';
  }

  @override
  String cloudTranscriptionThrough(String date) {
    return 'Транскрыпцыя ў воблаку да $date';
  }

  @override
  String get cloudWindowPaywallBody =>
      'Захоўвайце імгненныя транскрыпцыі ў воблаку з Omi Pro. Інакш Omi пераключыцца на бясплатную бязмежную транскрыпцыю на прыладзе — аўтаматычна за ноч, пакуль зараджаецца ваш тэлефон, або па запыце ў любы час (спажывае батарэю).';

  @override
  String cloudWindowPaywallUnsupportedBody(String date) {
    return 'Гэты тэлефон не можа рабіць транскрыпцыю на прыладзе. Абнавіцеся да Omi Pro, каб працягнуць транскрыпцыю пасля $date.';
  }

  @override
  String get phoneHelpUnsupportedTitle => 'Чаму гэты тэлефон не можа рабіць транскрыпцыю';

  @override
  String get phoneHelpAndroid17Body =>
      'Транскрыпцыя без інтэрнэту часова прыпынена на Android 17, каб пазбегнуць збояў. Вашы запісы застаюцца ў бяспецы на вашым тэлефоне — або абнавіцеся да Omi Pro для імгненнай транскрыпцыі ў воблаку.';

  @override
  String get phoneHelpProcessorBody =>
      'Транскрыпцыя на прыладзе патрабуе падтрымоўванага 64-бітнага тэлефоннага працэсара. Вашы запісы застаюцца ў бяспецы на вашым тэлефоне — або абнавіцеся да Omi Pro для імгненнай транскрыпцыі ў воблаку.';

  @override
  String get phoneHelpUnavailableBody =>
      'Транскрыпцыя на прыладзе пакуль недаступная для гэтага тэлефона ці мовы. Вашы запісы застаюцца ў бяспецы на вашым тэлефоне — або абнавіцеся да Omi Pro для імгненнай транскрыпцыі ў воблаку.';

  @override
  String get phoneHelpLinkedTitle => 'Чаму ваш тэлефон не можа зрабіць транскрыпцыю гэтага';

  @override
  String get phoneHelpLinkedBody =>
      'Гэта аўдыё — дадатковая гаворка да размоў, ужо захаваных у воблаку. Транскрыпцыя яго на вашым тэлефоне стварыла б дублікаты размоў. Абнавіцеся да Omi Pro, каб аўтаматычна аб\'яднаць яго з вашымі захаванымі размовамі.';

  @override
  String get phoneHelpHowTitle => 'Як працуе транскрыпцыя на тэлефоне';

  @override
  String get phoneHelpChargingTitle => 'Бясплатна за ноч падчас зарадкі';

  @override
  String get phoneHelpChargingBody =>
      'Omi аўтаматычна робіць транскрыпцыю захаваных запісаў падчас зарадкі (адзін раз патрэбны Wi-Fi, каб спампаваць моўную мадэль).';

  @override
  String get phoneHelpOnDemandTitle => 'Па запыце ў любы час';

  @override
  String phoneHelpOnDemandBody(String button) {
    return 'Націсніце $button, каб неадкладна перапрацаваць (спажывае батарэю).';
  }

  @override
  String get phoneHelpProTitle => 'Імгненна з Omi Pro';

  @override
  String get phoneHelpProBody =>
      'Абнавіцеся, каб атрымліваць транскрыпцыю ў воблаку ў рэальным часе і пазнакі гаваркоў без чакання зараднай прылады.';

  @override
  String leadAgentNeedsSetup(String name) {
    return 'У $name яшчэ няма наладжанага галасу. Скапіюйце гэты запыт і ўстаўце яго ў чат з $name, каб агент мог адказваць на кнопку медальёна.';
  }

  @override
  String get leadAgentCopySetupPrompt => 'Скапіяваць запыт налады галасу';

  @override
  String leadAgentSentTo(String name) {
    return 'Адпраўлена агенту $name';
  }

  @override
  String leadAgentSentDelivered(String name) {
    return 'Адпраўлена агенту $name · Дастаўлена';
  }

  @override
  String leadAgentSentQueued(String name) {
    return 'Адпраўлена агенту $name · У чарзе';
  }

  @override
  String get personaSourcesTitle => 'Дазволіць персане выкарыстоўваць прыватныя даныя?';

  @override
  String get personaSourcesPublishTitle => 'Зрабіць персану агульнадаступнай?';

  @override
  String personaSourcesPublicBody(String name) {
    return '«$name» агульнадаступная. Тыя, хто з ёй размаўляе, могуць даведацца ўсё, што яна выкарыстоўвае.';
  }

  @override
  String get personaSourcesNow => 'Зараз гэта можа ўключаць вашы прыватныя ўспаміны і нядаўнія размовы.';

  @override
  String personaSourcesPublishBody(String name) {
    return 'Калі «$name» стане агульнадаступнай, тыя, хто з ёй размаўляе, змогуць даведацца ўсё, што яна выкарыстоўвае. Выберыце, што гэта будзе.';
  }

  @override
  String get personaSourcesPublicOnly => 'Выкарыстоўваць толькі агульнадаступныя даныя';

  @override
  String get personaSourcesPublicOnlyDetail =>
      'Толькі ўспаміны з доступам «агульнадаступна» і вашыя посты ў X. Omi перапіша вашу персану і яе апісанне, каб яны адпавядалі гэтаму.';

  @override
  String get personaSourcesAllow => 'Дазволіць прыватныя даныя';

  @override
  String get personaSourcesAllowDetail =>
      'Таксама вашыя прыватныя ўспаміны і нядаўнія размовы. Іншыя людзі могуць даведацца, што ў іх.';

  @override
  String get personaSourcesLater =>
      'Нічога не змяніцца, пакуль вы не выбярэце. Адказаць або змяніць гэта можна ў Параметрах, у раздзеле Даныя і прыватнасць.';

  @override
  String get personaSourcesChangeLater => 'Гэта можна змяніць пазней у Параметрах, у раздзеле Даныя і прыватнасць.';

  @override
  String get personaSourcesSavedPublicOnly => 'Захавана. Omi перапісвае вашу персану.';

  @override
  String get personaSourcesSavedAllowed => 'Захавана. Ваша персана можа выкарыстоўваць прыватныя даныя.';

  @override
  String get personaSourcesSetting => 'Агульнадаступная персана';

  @override
  String get personaSourcesSettingDetail => 'Што людзі могуць даведацца з вашай персаны';

  @override
  String get personaSourcesStatePublicOnly => 'Выкарыстоўвае толькі агульнадаступныя ўспаміны і посты ў X';

  @override
  String get personaSourcesStateAllowed => 'Можа выкарыстоўваць прыватныя ўспаміны і размовы';

  @override
  String get personaSourcesStateUnanswered => 'Яшчэ не выбрана. Можа выкарыстоўваць нядаўнія размовы';

  @override
  String get freshNoOmiGetOne => 'Няма Omi? Набудзьце яго';

  @override
  String get freshKickerPrivacy => 'Прыватнасць';

  @override
  String get freshDataEncrypted => 'Зашыфравана';

  @override
  String get freshDataEncryptedDetail => 'Пры перадачы і захоўванні';

  @override
  String get freshDataOpenSource => 'Адкрыты код';

  @override
  String get freshDataOpenSourceDetail => 'Кожны можа праверыць, што ён робіць';

  @override
  String get freshDataDelete => 'Выдаляйце ў любы час';

  @override
  String get freshDataDeleteDetail => 'Любую размову або ўсе свае даныя';

  @override
  String get freshKickerImportant => 'Важна';

  @override
  String get freshPermissionsTitle => 'Уключыце паведамленні і месцазнаходжанне';

  @override
  String get freshPermissionsNoteIphone => 'Ваш iPhone спытае пра кожны дазвол.';

  @override
  String get freshPermissionsNotePhone => 'Ваш тэлефон спытае пра кожны дазвол.';

  @override
  String get freshSampleNotification => 'Размова з Sam: 3 наступныя задачы';

  @override
  String get freshSamplePlace => 'Кава з Sam';

  @override
  String get freshSamplePlaceDetail => 'Цэнтр горада · 10:30';

  @override
  String get freshNotificationsOffTitle => 'Паведамленні выключаны';

  @override
  String get freshNotificationsOffBody => 'Вы не атрымаеце апавяшчэнняў, калі зводкі або задачы будуць гатовы.';

  @override
  String get freshLocationOffTitle => 'Месцазнаходжанне выключана';

  @override
  String get freshLocationOffBody => 'У размовах не будзе відаць, дзе яны адбыліся.';

  @override
  String get freshTurnOnInSettings => 'Уключыць у наладах';

  @override
  String get freshContinueWithout => 'Усё роўна працягнуць';

  @override
  String get freshMoreLanguages => 'Іншыя мовы';

  @override
  String get freshRedLightReady => 'Чырвонае святло азначае гатоўнасць да падключэння.';

  @override
  String get freshKickerTour => 'Знаёмства';

  @override
  String get freshTourBody => 'Кароткае практычнае знаёмства. Каля 2 хвілін.';

  @override
  String get freshKickerAsk => 'Спытайце';

  @override
  String get freshAskTitle => 'Omi можа адказваць на вашы пытанні';

  @override
  String get freshOneShortPress => 'Адзін кароткі націск';

  @override
  String get freshAskOutLoud => 'Спытайце што заўгодна ўголас';

  @override
  String get freshPressAgain => 'Скончыўшы, націсніце кнопку яшчэ раз';

  @override
  String get freshVoiceOffDetail => 'Адказы застаюцца на экране';

  @override
  String get freshVoiceHeadphonesDetail => 'Прыватна, толькі ў вашых вушах';

  @override
  String get freshVoiceAlwaysDetail => 'Дынамік тэлефона, калі няма навушнікаў';

  @override
  String get freshKickerPower => 'Укл. і выкл.';

  @override
  String get freshTurnOffTitle => 'Выключыце свой Omi';

  @override
  String get freshTurnOffDetail => 'Святло гасне, і Omi выключаецца';

  @override
  String get freshTurnOnTitle => 'Зноў уключыце свой Omi';

  @override
  String get freshTurnOnPress => 'Націсніце кнопку адзін раз';

  @override
  String get freshTurnOnDetail => 'Omi вібруе і зноў пачынае запіс';

  @override
  String get freshLightBlue => 'Сіняе';

  @override
  String get freshLightRed => 'Чырвонае';

  @override
  String get freshLightNone => 'Не свеціцца';

  @override
  String get freshLightReady => 'Гатовы да падключэння';

  @override
  String get freshDoubleTapTitle => 'Выберыце дзеянне двайнога націску';

  @override
  String get freshMuteDetail => 'Прыпыніце запіс, калі патрэбна прыватнасць';

  @override
  String get freshEndDetail => 'Захаваць яе і пачаць новую';

  @override
  String get freshStarDetail => 'Пазначыць як важную';

  @override
  String get freshAskSummary => 'Націсніце, скажыце, націсніце зноў';

  @override
  String get freshVoiceAnswers => 'Галасавыя адказы';

  @override
  String get freshHoldButton => 'Утрымлівайце кнопку';

  @override
  String get freshReplay => 'Паўтарыць знаёмства можна ў любы час у наладах.';

  @override
  String get freshKickerFirstRecording => 'Першы запіс';

  @override
  String get freshWorkTitle => 'Чым вы займаецеся?';

  @override
  String get freshWorkFounder => 'Заснавальнік';

  @override
  String get freshWorkManager => 'Менеджар';

  @override
  String get freshWorkEngineer => 'Інжынер';

  @override
  String get freshWhyTitle => 'Чаму Omi?';

  @override
  String get freshChooseAny => 'Можна выбраць некалькі';

  @override
  String get freshWhyMeetings => 'Сустрэчы';

  @override
  String get freshWhyStudying => 'Вучоба';

  @override
  String get freshKickerOneQuestion => 'Адно пытанне';

  @override
  String get freshKickerAiTools => 'Інструменты ШІ';

  @override
  String get freshAiToolsTitle => 'Няхай ваш ШІ пачуе';

  @override
  String freshAiToolsConnect(String app) {
    return 'Падключыць $app';
  }

  @override
  String get freshKickerAlmostThere => 'Амаль гатова';

  @override
  String get freshUseOnMac => 'Карыстайцеся Omi на Mac';

  @override
  String get freshWhileYouWait => 'Пакуль вы чакаеце';

  @override
  String get freshTrialReminder => 'Мы нагадаем вам перад заканчэннем пробнага перыяду.';

  @override
  String get doubleTapAskOmi => 'Спытаць Omi (адзіночны націск выключаны)';

  @override
  String get memoryOnlyYouCanSee => 'Only you can see this';

  @override
  String get summaryEditChanged =>
      'Зводка змянілася, таму вашу праўку не захавана. Двойчы націсніце на зводку, каб убачыць свой тэкст.';

  @override
  String taskAppNotDefault(String appName) {
    return 'Ваш выбар захаваны, але $appName пакуль не атрымлівае вашы задачы.';
  }

  @override
  String get chooseAList => 'Choose a list';

  @override
  String otaUnconfirmed(Object deviceName) {
    return '$deviceName не пацвердзіла, што абнаўленне завершана. Пачакайце крыху, а потым паспрабуйце яшчэ раз, каб праверыць версію.';
  }

  @override
  String get omiStillPaused => 'Omi усё яшчэ прыпынены';

  @override
  String get phoneCallNumberInvalid => 'Гэты нумар тэлефона выглядае няправільна. Праверце яго або дадайце код краіны.';

  @override
  String get planChangedNowMessage => 'Ваш новы план ужо актыўны.';

  @override
  String get planChangedAfterTrialMessage =>
      'Ваш бясплатны выпрабавальны перыяд працягваецца. Ваш новы план пачне дзейнічаць пасля яго заканчэння.';

  @override
  String get planChangeScheduledMonthlyMessage =>
      'Змяненне запланавана! Ваш гадавы план будзе дзейнічаць да канца разліковага перыяду, а потым аўтаматычна зменіцца на месячны.';

  @override
  String get transcriptLineChanged => 'Гэты радок змяніўся, пакуль вы рэдагавалі. Адкрыйце яго зноў, каб выправіць.';

  @override
  String get aiGenIconFailedSendAgain =>
      'Ваша праграма гатовая, але яе значок не ўдалося стварыць. Дашліце запыт яшчэ раз, каб паўтарыць толькі значок.';

  @override
  String get summaryTranscriptionFailedTitle => 'Не ўдалося транскрыбіраваць';

  @override
  String get tasksLoadFailed => 'Не ўдалося загрузіць вашы задачы.';

  @override
  String get couldNotLoadTask => 'Не ўдалося загрузіць гэту задачу';

  @override
  String get homeLockedProcess => 'Націсніце, каб апрацаваць';

  @override
  String get processingLimitReached => 'Месячны ліміт дасягнуты';

  @override
  String processingConfirmTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Апрацаваць $count запісаў?',
      one: 'Апрацаваць $count запіс?',
    );
    return '$_temp0';
  }

  @override
  String processingAboutMinutes(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Каля $count хвілін',
      one: 'Каля $count хвіліны',
    );
    return '$_temp0';
  }

  @override
  String processingAboutHours(num count, String hours) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Каля $hours гадзін',
      one: 'Каля $hours гадзіны',
    );
    return '$_temp0';
  }

  @override
  String get waitingForSound => 'Чаканне гуку';

  @override
  String get agentHandoffNotDelivered => 'Не дастаўлена';

  @override
  String get agentHandoffUnconfirmedTitle => 'Не пацверджана';

  @override
  String agentHandoffUnconfirmed(String name) {
    return 'Магчыма, $name ужо мае гэты запыт. Праверце $name, перш чым прасіць зноў.';
  }

  @override
  String agentHandoffAtLimit(String name) {
    return 'Агент $name дасягнуў ліміту';
  }

  @override
  String agentHandoffNotConnected(String name) {
    return 'Агент $name не падключаны';
  }

  @override
  String get agentHandoffDeclined => 'Не адпраўлена. Omi не можа зрабіць гэта сам.';

  @override
  String get agentHandoffEarlierMessages => 'Разам адпраўляюцца нядаўнія паведамленні чата.';

  @override
  String get agentHandoffIncluded => 'Уключана ў пазнейшы запыт.';

  @override
  String get agentHandoffAsksOnce => 'Наступны раз Omi адправіць адразу, пры патрэбе з нядаўнімі паведамленнямі.';

  @override
  String agentHandoffTakesButton(String name) {
    return '$name таксама будзе адказваць на кнопку вашага медальёна замест Omi. Гэта можна змяніць у раздзеле «Інтэграцыі».';
  }

  @override
  String get pendantButtonTitle => 'Кнопка медальёна';

  @override
  String get pendantButtonOmiDetail => 'Адказвае на кнопку вашага медальёна';

  @override
  String pendantButtonPressOnce(String name) {
    return 'Націсніце адзін раз, каб пагаварыць з $name';
  }

  @override
  String get pendantButtonNeedsSetup => 'Патрэбна налада голасу';

  @override
  String get pendantButtonSendTest => 'Даслаць тэст';

  @override
  String get pendantButtonTestDelivered => 'Дастаўлена';

  @override
  String pendantButtonTestDeliveredIn(int latencyMs) {
    return 'Дастаўлена за $latencyMs мс';
  }

  @override
  String get pendantButtonTestNotConfigured => 'Галасавая скрыня яшчэ не наладжана';

  @override
  String get pendantButtonTestNotListening => 'Зараз агент не слухае';

  @override
  String get pendantButtonTestWakeUnavailable => 'Служба абуджэння недаступная — паспрабуйце яшчэ раз';

  @override
  String get pendantButtonTestTimeout => 'Скончыўся час чакання webhook';

  @override
  String get pendantButtonTestUrlRejected => 'Webhook URL адхілены';

  @override
  String pendantButtonTestStatus(String code) {
    return 'Webhook вярнуў код $code';
  }

  @override
  String get pendantButtonTestRateLimited => 'Занадта шмат тэстаў. Пачакайце хвіліну і паспрабуйце яшчэ раз.';

  @override
  String get pendantButtonTestFailed => 'Не ўдалося даслаць тэст. Паспрабуйце яшчэ раз.';

  @override
  String get updatePaymentMethod => 'Абнавіць спосаб аплаты';

  @override
  String storageDeleteAllUnconfirmedNote(String duration) {
    return 'Аўдыя без пацверджанай рэзервовай копіі ($duration) можа быць страчана назаўсёды.';
  }

  @override
  String get exportIncomplete => 'Omi не змог уключыць усе вашы даныя. Ніводзін файл не быў абагулены.';

  @override
  String get exportSaveFailed =>
      'Не атрымалася захаваць экспарт на гэтай прыладзе. Праверце даступную памяць і паспрабуйце яшчэ раз.';

  @override
  String get syncInvalidFile =>
      'Omi не змог загрузіць файл у гэтым фармаце. Звярніцеся ў службу падтрымкі за дапамогай.';

  @override
  String get transcriptReadUnavailable => 'Зараз мы не можам загрузіць гэтую транскрыпцыю.';

  @override
  String get connectDotStepPaste => 'Устаўце скапіяванае паведамленне ў ваш Dot.';

  @override
  String get connectDotSetUp => 'Наладзіць у Dot';

  @override
  String homeOfflineUpdated(String time) {
    return 'Па-за сеткай · Абноўлена $time';
  }

  @override
  String homeCouldNotRefreshUpdated(String time) {
    return 'Не ўдалося абнавіць · Абноўлена $time';
  }

  @override
  String homeLastUpdated(String time) {
    return 'Апошняе абнаўленне $time';
  }

  @override
  String get trialReminderManageTitle => 'Manage your trial';

  @override
  String get trialReminderLoading => 'Loading your plan…';

  @override
  String get trialReminderLoadFailure =>
      'We couldn’t load your current plan. Refresh to check whether the trial has changed.';

  @override
  String trialReminderHeadline(String dateTime) {
    return 'Your Omi Pro trial ends $dateTime.';
  }

  @override
  String get trialReminderAnnualLabel => 'Annual';

  @override
  String trialReminderAnnualTerms(String firstCharge, String date, String renewalTerms) {
    return 'You pay $firstCharge on $date, then $renewalTerms.';
  }

  @override
  String get trialReminderAnnualTermsUnavailable =>
      'Your annual price couldn’t be confirmed. Refresh to check your trial terms.';

  @override
  String trialReminderMonthlyTerms(String firstCharge, String date, String renewalTerms) {
    return 'You pay $firstCharge on $date, then $renewalTerms.';
  }

  @override
  String trialReminderMonthlyRecurringTerms(String date, String renewalTerms) {
    return 'Your monthly plan starts $date. Future charges are $renewalTerms.';
  }

  @override
  String get trialReminderMonthlyTermsUnavailable =>
      'Your monthly price couldn’t be confirmed. Refresh to check your trial terms.';

  @override
  String trialReminderNoChargeToday(String dateTime) {
    return 'No charge today. Your current Omi Pro trial access continues through $dateTime.';
  }

  @override
  String trialReminderActionFailed(String date) {
    return 'We couldn’t confirm the change. Check your plan status or try again; the next charge may still be scheduled for $date.';
  }

  @override
  String trialReminderSwitched(String dateTime) {
    return 'Your plan will switch to Monthly at the end of your trial. No charge today. Your trial access continues through $dateTime.';
  }

  @override
  String trialReminderCancelled(String dateTime) {
    return 'Your trial is canceled. You won’t be charged when it ends, and your Omi Pro access continues through $dateTime.';
  }

  @override
  String get trialReminderCancelTrial => 'Cancel Trial';

  @override
  String get trialReminderNotificationTitle => 'Trial ends in 3 days';

  @override
  String get batteryAfterFirstCharge => 'Зарад батарэі з\'явіцца пасля першай зарадкі (~20–30 хв)';

  @override
  String get batteryChargingFirstReading => 'Зараджанне батарэі · паказ зараду праз ~20–30 хв';

  @override
  String get batteryFirstChargeFullLabel => 'Поўная зарадка';

  @override
  String get batteryFirstChargeFullValue => 'Каля 45–60 хвілін';

  @override
  String get batteryFirstChargeReliableLabel => 'Надзейны паказ';

  @override
  String get batteryFirstChargeReliableValue => 'Каля 20–30 хвілін на зараднай прыладзе';

  @override
  String get batteryFirstChargeSheetBody =>
      'Працэнт зараду вашай падвескі Omi становіцца надзейным пасля першай зарадкі. Да таго часу мы хаваем яго, каб вы не бачылі недакладнага ліку.';

  @override
  String get batteryFirstChargeSheetTitle => 'Паказ зараду';

  @override
  String get batteryFirstChargeUnplugTip =>
      'Падчас зараджання паказ можа заставацца схаваным, пакуль вы не зняце Omi з зараднай прылады хоць на імгненне.';

  @override
  String get pairingEmptyBlue => 'Сіняе святло? Адключыце Omi ад вашага другога тэлефона.';

  @override
  String get pairingEmptyRed => 'Пастаяннае або мігаючае чырвонае святло? Держыце Omi блізка да вашага iPhone.';

  @override
  String get pairingEmptyWake => 'Няма святла? Націсніце кнопку Omi адзін раз. Усё яшчэ не святіцца? Зарадзіце яе.';

  @override
  String get useLocationInChat => 'Выкарыстоўваць месцазнаходжанне ў чаце';

  @override
  String get useLocationInChatDesc =>
      'Абагульвайце сваё месцазнаходжанне з чатам Omi і пошукам у інтэрнэце для мясцовых адказаў, напрыклад аб надвор\'і і бліжэйшых месцах.';

  @override
  String get pairingTurnBluetoothOn => 'Уключыць Bluetooth';

  @override
  String get pairingAndroidBluetoothOff => 'Bluetooth выключаны. Уключыце яго, каб знайсці ваш Omi.';

  @override
  String get pairingBluetoothWaiting => 'Omi пачне пошук, як толькі Bluetooth будзе гатовы.';

  @override
  String get pairingBluetoothUnavailable => 'Праверце налады Bluetooth на тэлефоне і паспрабуйце яшчэ раз.';

  @override
  String get pairingNearbyDevices => 'Дазволіць прылады побач';

  @override
  String get pairingNearbyReason => 'Omi патрэбны гэты дазвол, каб знайсці вашу носімую прыладу і падключыцца да яе.';

  @override
  String get pairingLocationReason => 'Гэтая версія Android патрабуе доступу да месцазнаходжання, каб знайсці ваш Omi.';

  @override
  String get pairingNearbySettings => 'У Параметрах націсніце «Дазволы» і дазвольце прылады побач для Omi.';

  @override
  String get pairingLocationSettings =>
      'У Параметрах націсніце «Дазволы» і дазвольце месцазнаходжанне для Omi падчас выкарыстання дадатка.';

  @override
  String get pairingBluetoothOffTitle => 'Уключыце Bluetooth';

  @override
  String get pairingBluetoothWaitingTitle => 'Чакаем Bluetooth';

  @override
  String get pairingBluetoothUnavailableTitle => 'Bluetooth недаступны';

  @override
  String get setupGetOmiDevice => 'Купіць Omi';

  @override
  String get pairingErrorTryAgain => 'Не ўдалося падключыцца. Паспрабуем яшчэ раз.';
}
