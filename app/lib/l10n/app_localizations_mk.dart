// ignore: unused_import
import 'package:intl/intl.dart' as intl;
import 'app_localizations.dart';

// ignore_for_file: type=lint

/// The translations for Macedonian (`mk`).
class AppLocalizationsMk extends AppLocalizations {
  AppLocalizationsMk([String locale = 'mk']) : super(locale);

  @override
  String get chunkTimelineSharing => 'Споделувај извештаи за сигурноста на снимањето';

  @override
  String get chunkTimelineSharingDescription =>
      'Испратете го времето на снимање, статусот на прикачувањето и состојбата на уредот до поддршката на Omi за проверка на снимки што недостигаат. Извештаите не содржат звук или преписи.';

  @override
  String get sessionExpiredSignInAgain => 'Сесијата истече — најавете се повторно.';

  @override
  String get appTitle => 'Omi';

  @override
  String get conversationTab => 'Разговор';

  @override
  String get transcriptTab => 'Транскрипт';

  @override
  String get actionItemsTab => 'Задачи';

  @override
  String get deleteConversationTitle => 'Избриши разговор?';

  @override
  String get conversationDeleteCloudWarning =>
      'Копиите во облакот се бришат од вашата сметка и од сите синхронизирани уреди. По истекот на времето за враќање, бришењето е трајно.';

  @override
  String get deleteConversationMessage =>
      'Се бришат и поврзаните задачи, аудиоснимки и спомени. Спомените што ги напишавте или уредивте остануваат.';

  @override
  String get confirm => 'Потврди';

  @override
  String get cancel => 'Откажи';

  @override
  String get ok => 'ОК';

  @override
  String get delete => 'Избриши';

  @override
  String get add => 'Додај';

  @override
  String get update => 'Ажурирај';

  @override
  String get save => 'Зачувај';

  @override
  String get edit => 'Уреди';

  @override
  String get close => 'Затвори';

  @override
  String get clear => 'Очисти';

  @override
  String get copyTranscript => 'Копирај транскрипт';

  @override
  String get copySummary => 'Копирај резиме';

  @override
  String get copyConversationId => 'Копирај ID на разговорот';

  @override
  String get conversationIdCopied => 'ID на разговорот е копиран во клипборд';

  @override
  String get testPrompt => 'Тест подсетник';

  @override
  String get reprocessConversation => 'Прерапди разговор';

  @override
  String get deleteConversation => 'Избриши разговор';

  @override
  String get contentCopied => 'Содржината е копирана во меморија';

  @override
  String get failedToUpdateStarred => 'Неуспешно ажурирање на означување со ѕвезда.';

  @override
  String get conversationUrlNotShared => 'URL адресата на разговорот не можеше да се сподели.';

  @override
  String get errorProcessingConversation => 'Грешка при обработка на разговорот. Обидете се повторно подоцна.';

  @override
  String get noInternetConnection => 'Нема интернет врска';

  @override
  String get unableToDeleteConversation => 'Неможно да се избрише разговорот';

  @override
  String get somethingWentWrong => 'Нешто тргна наопако! Обидете се повторно подоцна.';

  @override
  String get copyErrorMessage => 'Копирај порака за грешка';

  @override
  String get errorCopied => 'Пораката за грешка е копирана во меморија';

  @override
  String get remaining => 'Преостанало';

  @override
  String get loading => 'Вчитување…';

  @override
  String get loadingDuration => 'Вчитување траење…';

  @override
  String secondsCount(int count) {
    return '$count секунди';
  }

  @override
  String get people => 'Луѓе';

  @override
  String get addNewPerson => 'Додај ново лице';

  @override
  String get editPerson => 'Уреди лице';

  @override
  String get createPersonHint => 'Направи ново лице и научи ја Omi да препознава и нивниот глас!';

  @override
  String get speechProfile => 'Гласовен профил';

  @override
  String sampleNumber(int number) {
    return 'Примерок $number';
  }

  @override
  String get settings => 'Поставки';

  @override
  String get language => 'Јазик';

  @override
  String get selectLanguage => 'Избери јазик';

  @override
  String get deleting => 'Бришам…';

  @override
  String get pleaseCompleteAuthentication =>
      'Завршите аутентификација во вашиот претседател. Откако ќе завршите, вратете се во апликацијата.';

  @override
  String get failedToStartAuthentication => 'Неуспешен почеток на аутентификација';

  @override
  String get importStarted => 'Увозот почна! Ќе бидете известени кога ќе биде завршен.';

  @override
  String get failedToStartImport => 'Неуспешен почеток на увоз. Обидете се повторно.';

  @override
  String get couldNotAccessFile => 'Не можеше да се пристапи до избраната датотека';

  @override
  String get askOmi => 'Праши ја Omi';

  @override
  String get done => 'Завршено';

  @override
  String get disconnected => 'Исклучено';

  @override
  String get searching => 'Пребарување';

  @override
  String get connectDevice => 'Поврзи уред';

  @override
  String get monthlyLimitReached => 'Достигнувте го вашиот месечен лимит.';

  @override
  String get checkUsage => 'Проверете користење';

  @override
  String get syncingRecordings => 'Синхронизирање записи';

  @override
  String get recordingsToSync => 'Записи за синхронизирање';

  @override
  String get allCaughtUp => 'Сите се чувани';

  @override
  String get sync => 'Синхронизирај';

  @override
  String get pendantUpToDate => 'Привесокот е ажуриран';

  @override
  String get allRecordingsSynced => 'Сите записи се синхронизирани';

  @override
  String get syncingInProgress => 'Синхронизирањето е во тек';

  @override
  String get readyToSync => 'Подготовено за синхронизирање';

  @override
  String get tapSyncToStart => 'Допрете синхронизирај за почеток';

  @override
  String get pendantStopQuestionTitle => 'Зошто престанавте да го носите привесокот?';

  @override
  String get pendantStopReasonUncomfortable => 'Незгодно за носење';

  @override
  String get pendantStopReasonHabit => 'Заборавав или никогаш не навикнав да го носам';

  @override
  String get pendantStopReasonCharging => 'Полнењето е мачно';

  @override
  String get pendantStopReasonValue => 'Недоволно корисен';

  @override
  String get pendantStopReasonDevice => 'Проблем со уредот';

  @override
  String get pendantStopReasonOther => 'Друго';

  @override
  String get pendantStopOptionalNote => 'Додади белешка (опционално)';

  @override
  String get pendantStopSendNote => 'Испрати белешка';

  @override
  String get pendantStopQuestionThanks => 'Благодариме што ја споделивте вашата повратна информација';

  @override
  String get pendantNotConnected => 'Привесокот не е поврзан. Поврзете се за синхронизирање.';

  @override
  String get everythingSynced => 'Сегорашното е веќе синхронизирано.';

  @override
  String get recordingsNotSynced => 'Имате записи кои сè нису синхронизирани.';

  @override
  String get syncingBackground => 'Ќе продолжиме да синхронизираме ваши записи во позадина.';

  @override
  String get noConversationsYet => 'Сè нема разговори';

  @override
  String get noStarredConversations => 'Нема означени разговори со ѕвезда';

  @override
  String get starConversationHint =>
      'За да означите разговор со ѕвезда, отворете го и допрете икона ѕвезда во заглавието.';

  @override
  String get searchConversations => 'Пребарај разговори';

  @override
  String selectedCount(int count) {
    return '$count избрано';
  }

  @override
  String get merge => 'Спои';

  @override
  String get mergeConversations => 'Спој разговори';

  @override
  String mergeConversationsMessage(int count) {
    return 'Ово ќе ги спои $count разговори во еден. Оригиналните разговори ќе бидат избришани и нема да можат да се вратат.';
  }

  @override
  String get mergingInBackground => 'Спојување во позадина. Ова може да трае минута.';

  @override
  String get failedToStartMerge => 'Неуспешен почеток на спојување';

  @override
  String get askAnything => 'Праши било што';

  @override
  String get noMessagesYet => 'Сè нема пораки!\nЗошто не почнете разговор?';

  @override
  String get deletingMessages => 'Бришам ваши пораки од меморија на Omi…';

  @override
  String get messageCopied => '✨ Пораката е копирана во меморија';

  @override
  String get cannotReportOwnMessage => 'Не можете да пријавите ваши сопствени пораки.';

  @override
  String get reportMessage => 'Пријави порака';

  @override
  String get reportMessageConfirm => 'Да се пријави оваа порака?';

  @override
  String get messageReported => 'Пораката е успешно пријавена.';

  @override
  String get thankYouFeedback => 'Благодариме за вашата повратна информација!';

  @override
  String get clearChat => 'Очисти разговор';

  @override
  String get clearChatConfirm => 'Сите пораки во овој разговор ќе бидат избришани. Ова не може да се врати.';

  @override
  String get maxFilesLimit => 'Можете да подигнете максимално 4 датотеки одеднаш';

  @override
  String get chatWithOmi => 'Разговарај со Omi';

  @override
  String get apps => 'Апликации';

  @override
  String get noAppsFound => 'Нема пронајдени апликации';

  @override
  String get tryAdjustingSearch => 'Обидете се да ги прилагодите пребарувањето или филтрите';

  @override
  String get createYourOwnApp => 'Направи своја апликација';

  @override
  String get searchApps => 'Пребарај апликации';

  @override
  String get myApps => 'Создадено од мене';

  @override
  String get installedApps => 'Инсталирани апликации';

  @override
  String get unableToFetchApps =>
      'Неможно да се преземат апликациите :(\n\nПроверете ја интернет врската и обидете се повторно.';

  @override
  String get aboutOmi => 'За Omi';

  @override
  String get privacyPolicy => 'Политика за приватност';

  @override
  String get visitWebsite => 'Посети веб-сајт';

  @override
  String get helpOrInquiries => 'Помош или прашања?';

  @override
  String get joinCommunity => 'Придружи се на заедницата!';

  @override
  String get deleteAccountTitle => 'Избриши профил';

  @override
  String get deleteAccountConfirm => 'Дали сте сигурни дека сакате да го избришете вашиот профил?';

  @override
  String get cannotBeUndone => 'Ова не може да се отповика.';

  @override
  String get allDataErased => 'Вашите сеќавања и разговори ќе бидат избришани.';

  @override
  String get appsDisconnected => 'Вашите апликации и интеграции ќе бидат исклучени.';

  @override
  String get exportBeforeDelete =>
      'Можете да ги извезете ваши податоци пред да го избришете профилот, но откако ќе биде избришан, не може да се врати.';

  @override
  String get deleteAccountCheckbox =>
      'Разбирам дека бришењето на мој профил е трајно и сите податоци, вклучувајќи ги спомените и разговорите, ќе бидат изгубени и не можат да се вратат.';

  @override
  String get areYouSure => 'Дали сте сигурни?';

  @override
  String get deleteAccountFinal =>
      'Оваа акција е неревидна и трајно ќе го избрише вашиот профил и сите поврзани податоци. Дали сте сигурни дека сакате да продолжите?';

  @override
  String get deleteNow => 'Избриши сега';

  @override
  String get goBack => 'Назад';

  @override
  String get checkBoxToConfirm =>
      'Означете го полето за да потврдите дека разбирате дека бришењето на вашиот профил е трајно и неревидно.';

  @override
  String get profile => 'Профил';

  @override
  String get name => 'Име';

  @override
  String get email => 'Е-пошта';

  @override
  String get customVocabulary => 'Прилагодена лексика';

  @override
  String get identifyingOthers => 'Идентификување на други';

  @override
  String get paymentMethods => 'Начини на плаќање';

  @override
  String get conversationDisplay => 'Приказ на разговор';

  @override
  String get dataPrivacy => 'Приватност на податоци';

  @override
  String get userId => 'ID на корисник';

  @override
  String get notSet => 'Не е поставено';

  @override
  String get userIdCopied => 'ID на корисник е копиран во меморија';

  @override
  String get systemDefault => 'Системска стандардна вредност';

  @override
  String get planAndUsage => 'План и користење';

  @override
  String get offlineSync => 'Синхронизирање без интернет';

  @override
  String get autoSync => 'Автоматска синхронизација';

  @override
  String get autoSyncDescription => 'Автоматски синхронизирај офлајн снимки кога ќе се поврзе уредот';

  @override
  String get omiButtonActions => 'Дејства на копчето Omi';

  @override
  String get deviceSettings => 'Поставки на уред';

  @override
  String get integrations => 'Интеграции';

  @override
  String get suggestFeature => 'Предложи функција';

  @override
  String get helpCenter => 'Центар за помош';

  @override
  String get developerSettings => 'Поставки за развивачи';

  @override
  String get getOmiForMac => 'Земи Omi за Mac';

  @override
  String get referralProgram => 'Програма за препорачување';

  @override
  String get signOut => 'Одјави се';

  @override
  String get appAndDeviceCopied => 'Детали на апликацијата и уредот се копирани';

  @override
  String get wrapped2025 => 'Wrapped 2025';

  @override
  String get yourPrivacyYourControl => 'Вашата приватност, вашата контрола';

  @override
  String get learnMore => 'Научи повеќе…';

  @override
  String get dataProtectionLevel => 'Ниво на заштита на податоци';

  @override
  String get appAccess => 'Пристап на апликација';

  @override
  String get appAccessDesc =>
      'Следниве апликации можат да пристапат до ваши податоци. Допрете апликација за управување нејзините дозволи.';

  @override
  String get noAppsExternalAccess => 'Нема инсталирани апликации со надворешен пристап до ваши податоци.';

  @override
  String get deviceName => 'Име на уред';

  @override
  String get deviceId => 'ID на уред';

  @override
  String get firmware => 'Фирмвер';

  @override
  String get sdCardSync => 'Синхронизирање на SD картичка';

  @override
  String get hardwareRevision => 'Преработка на хардвер';

  @override
  String get modelNumber => 'Број на модел';

  @override
  String get manufacturer => 'Производител';

  @override
  String get doubleTap => 'Двојно допирање';

  @override
  String get ledBrightness => 'Осветленост на LED';

  @override
  String get micGain => 'Pojачање на микрофон';

  @override
  String get disconnect => 'Исклучи';

  @override
  String get forgetDevice => 'Заборави уред';

  @override
  String get chargingIssues => 'Проблеми со полнење';

  @override
  String get disconnectDevice => 'Исклучи уред';

  @override
  String get unpairDevice => 'Раскачи уред';

  @override
  String get unpairAndForget => 'Раскачи и заборави уред';

  @override
  String get deviceDisconnectedMessage => 'Вашиот Omi е исклучен 😔';

  @override
  String get deviceUnpairedMessage =>
      'Уредот е раскачен. Одите на Поставки > Bluetooth и заборавете го уредот за завршување раскачување.';

  @override
  String get unpairDialogTitle => 'Раскачи уред';

  @override
  String get unpairDialogMessage =>
      'Ово ќе го раскачи уредот така што може да се поврзи со друг телефон. Ќе мора да одите на Поставки > Bluetooth и да го заборавите уредот за завршување на процесот.';

  @override
  String get deviceLastKnownLocation => 'Последна позната локација';

  @override
  String get deviceApproximateLocation => 'Приближна последна локација';

  @override
  String deviceLastSeenWhen(String when) {
    return 'Последно виден $when';
  }

  @override
  String get deviceLastSeenJustNow => 'Последно виден токму сега';

  @override
  String deviceLocationSavedWhen(String when) {
    return 'Локацијата е зачувана $when, пред да се исклучи';
  }

  @override
  String get openInMaps => 'Отвори во Мапи';

  @override
  String get deviceSaveLastLocation => 'Зачувај ја последната локација';

  @override
  String get deviceSaveLastLocationDesc =>
      'Дозволете пристап до локација за да видите каде ќе се исклучи вашиот уред следниот пат.';

  @override
  String get deviceNotConnected => 'Уредот не е поврзан';

  @override
  String get connectDeviceMessage => 'Поврзете го вашиот Omi уред за пристап\nна поставки на уред и прилагодување';

  @override
  String get deviceInfoSection => 'Информации на уред';

  @override
  String get customizationSection => 'Прилагодување';

  @override
  String get hardwareSection => 'Хардвер';

  @override
  String get v2Undetected => 'Офлајн синхронизацијата не е достапна';

  @override
  String get v2UndetectedMessage =>
      'За офлајн синхронизација е потребен поврзан уред Omi со меморија на SD-картичка. Вашиот тековен уред не го поддржува тоа.';

  @override
  String get endConversation => 'Крај разговор';

  @override
  String get pauseResume => 'Пауза/Продолжи';

  @override
  String get starConversation => 'Означи разговор со ѕвезда';

  @override
  String get doubleTapAction => 'Акција при двојно допирање';

  @override
  String get endAndProcess => 'Крај и обработи разговор';

  @override
  String get pauseResumeRecording => 'Пауза/Продолжи запис';

  @override
  String get starOngoing => 'Означи текуч разговор со ѕвезда';

  @override
  String get off => 'Исклучено';

  @override
  String get max => 'Макс';

  @override
  String get mute => 'Исклучи звук';

  @override
  String get quiet => 'Тивко';

  @override
  String get normal => 'Нормално';

  @override
  String get high => 'Високо';

  @override
  String get micGainDescMuted => 'Микрофонот е исклучен';

  @override
  String get micGainDescLow => 'Многу тивко - за гласни средини';

  @override
  String get micGainDescModerate => 'Тивко - за умерена бука';

  @override
  String get micGainDescNeutral => 'Неутрално - уравнотежена снимање';

  @override
  String get micGainDescSlightlyBoosted => 'Малку зајачано - нормална употреба';

  @override
  String get micGainDescBoosted => 'Зајачано - за тивки средини';

  @override
  String get micGainDescHigh => 'Високо - за далечни или мeки гласови';

  @override
  String get micGainDescVeryHigh => 'Многу високо - за многу тивни извори';

  @override
  String get micGainDescMax => 'Максимално - користете со внимание';

  @override
  String get developerSettingsTitle => 'Поставки за развивачи';

  @override
  String get saving => 'Зачувување…';

  @override
  String get beta => 'БЕТА';

  @override
  String get transcription => 'Трансрипција';

  @override
  String get conversationTimeout => 'Време за истек на разговор';

  @override
  String get conversationTimeoutConfig => 'Колку време Omi чека во тишина пред да заврши разговор';

  @override
  String get importData => 'Увези податоци';

  @override
  String get debugDiagnostics => 'Debug & Дијагностика';

  @override
  String get endpointUrl => 'URL адреса на крајната точка';

  @override
  String get noApiKeys => 'Сè нема API клучеви';

  @override
  String get createKeyToStart => 'Направи клучи за почеток';

  @override
  String get createKey => 'Направи клучи';

  @override
  String get docs => 'Документација';

  @override
  String get yourOmiInsights => 'Ваши Omi увиди';

  @override
  String get today => 'Денес';

  @override
  String get thisMonth => 'Овој месец';

  @override
  String get thisYear => 'Оваа година';

  @override
  String get allTime => 'Целото време';

  @override
  String get noActivityYet => 'Сè нема активност';

  @override
  String get startConversationToSeeInsights => 'Почнете разговор со Omi\nза да видите ваши увиди за користење овде.';

  @override
  String get listening => 'Слушам';

  @override
  String get listeningSubtitle => 'Вкупно време кога Omi активно слушала.';

  @override
  String get understanding => 'Разбирање';

  @override
  String get providing => 'Обезбедување';

  @override
  String get providingSubtitle => 'Задачи и белешки, автоматски зачувани.';

  @override
  String get remembering => 'Помнење';

  @override
  String get unlimitedPlan => 'Omi Pro';

  @override
  String get managePlan => 'Управувај со план';

  @override
  String cancelAtPeriodEnd(String date) {
    return 'Вашиот план ќе биде отказан на $date.';
  }

  @override
  String get basicPlan => 'Бесплатен план';

  @override
  String usageLimitMessage(String used, int limit) {
    return '$used од $limit минути користени';
  }

  @override
  String get upgrade => 'Надгради';

  @override
  String get upgradeToUnlimited => 'Надгради на Omi Pro';

  @override
  String basicPlanDesc(int limit) {
    return 'Вашиот план вклучува $limit бесплатни минути месечно. Надградете за неограничено.';
  }

  @override
  String get shareStatsMessage => 'Дели ги моите Omi статистики! (omi.me - твој секогаш-активен AI асистент)';

  @override
  String get sharePeriodToday => 'Денес, Omi има:';

  @override
  String get sharePeriodMonth => 'Овој месец, Omi има:';

  @override
  String get sharePeriodYear => 'Оваа година, Omi има:';

  @override
  String get sharePeriodAllTime => 'Досега, Omi има:';

  @override
  String shareStatsListened(String minutes) {
    return '🎧 Слушала за $minutes минути';
  }

  @override
  String shareStatsWords(String words) {
    return '🧠 Разбрала $words зборови';
  }

  @override
  String shareStatsInsights(String count) {
    return '✨ Обезбедила $count увиди';
  }

  @override
  String shareStatsMemories(String count) {
    return '📚 Запомнала $count спомени';
  }

  @override
  String get debugLogs => 'Debug логови';

  @override
  String get debugLogsAutoDelete => 'Автоматски се бриши по 3 денови.';

  @override
  String get noLogFilesFound => 'Нема пронајдени датотеки логови.';

  @override
  String get omiDebugLog => 'Omi debug лог';

  @override
  String get logShared => 'Логот е споделен';

  @override
  String get selectLogFile => 'Избери датотека лог';

  @override
  String get shareLogs => 'Сподели логови';

  @override
  String get debugLogCleared => 'Debug логот е очистен';

  @override
  String get exportStarted => 'Извезување почна. Ова може да трае неколку секунди…';

  @override
  String get exportAllData => 'Извези сите податоци';

  @override
  String get exportDataDesc => 'Извези разговори во JSON датотека';

  @override
  String get exportedConversations => 'Извезени разговори од Omi';

  @override
  String get exportShared => 'Извезување споделено';

  @override
  String get deleteKnowledgeGraphTitle => 'Избриши граф на знаење?';

  @override
  String get knowledgeGraphDeleted => 'Граф на знаење е избришан';

  @override
  String deleteGraphFailed(String error) {
    return 'Неуспешно бришење на граф: $error';
  }

  @override
  String get deleteKnowledgeGraph => 'Избриши граф на знаење';

  @override
  String get mcp => 'MCP';

  @override
  String get mcpServer => 'MCP сервер';

  @override
  String get mcpServerDesc => 'Поврзи AI асистенти со твои податоци';

  @override
  String get serverUrl => 'URL адреса на сервер';

  @override
  String get urlCopied => 'URL адреса копирана';

  @override
  String get apiKeyAuth => 'API клучи аутентификација';

  @override
  String get header => 'Заглавие';

  @override
  String get authorizationBearer => 'Authorization: Bearer <key>';

  @override
  String get oauth => 'OAuth';

  @override
  String get clientId => 'ID на клиент';

  @override
  String get clientSecret => 'Тајна на клиент';

  @override
  String get useMcpApiKey => 'Користи твој MCP API клучи';

  @override
  String get webhooks => 'Webhooks';

  @override
  String get conversationEvents => 'События на разговор';

  @override
  String get newConversationCreated => 'Нов разговор создаден';

  @override
  String get realtimeTranscript => 'Реално време транскрипт';

  @override
  String get transcriptReceived => 'Транскрипт примен';

  @override
  String get audioBytes => 'Audio бајти';

  @override
  String get audioDataReceived => 'Audio податоци примени';

  @override
  String get intervalSeconds => 'Интервал (секунди)';

  @override
  String get daySummary => 'Резиме на ден';

  @override
  String get summaryGenerated => 'Резиме генерирано';

  @override
  String get claudeDesktop => 'Claude Desktop';

  @override
  String get copyConfig => 'Копирај конфигурација';

  @override
  String get configCopied => 'Конфигурација копирана во меморија';

  @override
  String get listeningMins => 'Слушање (мин)';

  @override
  String get understandingWords => 'Разбирање (зборови)';

  @override
  String get insights => 'Увиди';

  @override
  String get memories => 'Спомени';

  @override
  String minsUsedThisMonth(String used, int limit) {
    return '$used од $limit мин користени овој месец';
  }

  @override
  String get visibility => 'Видливост';

  @override
  String get visibilitySubtitle => 'Контролирај кои разговори се појавуваат во твоја листа';

  @override
  String get showShortConversations => 'Покажи кратки разговори';

  @override
  String get showShortConversationsDesc => 'Прикажи разговори пократки од прагот';

  @override
  String get showDiscardedConversations => 'Прикажи филтрирани разговори';

  @override
  String get showDiscardedConversationsDesc =>
      'Вклучи ги филтрираните разговори и разговорите со позадинска бука на почетниот екран';

  @override
  String get shortConversationThreshold => 'Праг на кратък разговор';

  @override
  String get shortConversationThresholdSubtitle =>
      'Разговори пократки од ова ќе бидат скриени освен ако е овозможено горе';

  @override
  String get durationThreshold => 'Праг на траење';

  @override
  String get durationThresholdDesc => 'Скрии разговори пократки од ова';

  @override
  String minLabel(int count) {
    return '$count мин';
  }

  @override
  String get customVocabularyTitle => 'Прилагодена лексика';

  @override
  String get addWords => 'Додај зборови';

  @override
  String get addWordsDesc => 'Имиња, термини или необични зборови';

  @override
  String get vocabularyHint => 'Omi, Callie, OpenAI';

  @override
  String get connect => 'Поврзи';

  @override
  String get comingSoon => 'Наскоро';

  @override
  String get integrationsFooter => 'Поврзи ги ваши апликации за преглед на податоци и метрики во разговор.';

  @override
  String get completeAuthInBrowser =>
      'Завршите аутентификација во вашиот претседател. Откако ќе завршите, вратете се во апликацијата.';

  @override
  String failedToStartAuth(String appName) {
    return 'Неуспешен почеток на $appName аутентификација';
  }

  @override
  String disconnectAppTitle(String appName) {
    return 'Исклучи се од $appName?';
  }

  @override
  String disconnectAppMessage(String appName) {
    return 'Можете повторно да го поврзете $appName во секое време.';
  }

  @override
  String disconnectedFrom(String appName) {
    return 'Исклучен од $appName';
  }

  @override
  String get failedToDisconnect => 'Неуспешно исклучување';

  @override
  String connectTo(String appName) {
    return 'Поврзи се со $appName';
  }

  @override
  String authAccessMessage(String appName) {
    return 'Ќе треба да го авторизирате Omi за пристап до вашите $appName податоци. Ово ќе го отвори вашиот претседател за аутентификација.';
  }

  @override
  String get continueAction => 'Продолжи';

  @override
  String get languageTitle => 'Јазик';

  @override
  String get primaryLanguage => 'Примарен јазик';

  @override
  String get automaticTranslation => 'Автоматска превод';

  @override
  String get detectLanguages => 'Препознај 10+ јазици';

  @override
  String get authorizeSavingRecordings => 'Авторизирај зачувување записи';

  @override
  String get thanksForAuthorizing => 'Благодариме на авторизирањето!';

  @override
  String get needYourPermission => 'Ви треба вашата дозвола';

  @override
  String get alreadyGavePermission =>
      'Веќе ни дадовте дозвола да ги зачувуваме ваши записи. Еве напомена зошто ни треба:';

  @override
  String get wouldLikePermission => 'Би ја сакале вашата дозвола да ги зачувуваме ваши гласни записи. Еве зошто:';

  @override
  String get improveSpeechProfile => 'Подобри ја твојата токолна личност';

  @override
  String get improveSpeechProfileDesc =>
      'Ги користиме записите за понатамошно обука и подобрување на твојот личен профил на глас.';

  @override
  String get trainFamilyProfiles => 'Обучи профили за пријатели и семејство';

  @override
  String get trainFamilyProfilesDesc =>
      'Ваши записи ни помагаат да препознаеме и направиме профили за вашите пријатели и семејство.';

  @override
  String get enhanceTranscriptAccuracy => 'Подобри точност на транскрипт';

  @override
  String get legalNotice =>
      'Правна напомена: Законитоста на снимање и складирање на гласни податоци може да варира во зависност од вашата локација и начинот на кој ја користите оваа функција. Вашa е одговорност да обезбедите соответност со локалните закони и регулативи.';

  @override
  String get alreadyAuthorized => 'Веќе авторизирано';

  @override
  String get authorize => 'Авторизирај';

  @override
  String get revokeAuthorization => 'Отповики авторизација';

  @override
  String get authorizationSuccessful => 'Авторизацијата е успешна!';

  @override
  String get failedToAuthorize => 'Не можете да се најдете. Пробајте повторно.';

  @override
  String get authorizationRevoked => 'Авторизацијата е отповикана.';

  @override
  String get recordingsDeleted => 'Записите се избришани.';

  @override
  String get failedToRevoke => 'Не можеше да се отповика авторизацијата. Пробајте повторно.';

  @override
  String get permissionRevokedTitle => 'Дозволата е отповикана';

  @override
  String get permissionRevokedMessage => 'Дали сакате да ги избришеме и сите ваши постоечки записи?';

  @override
  String get yes => 'Да';

  @override
  String get editName => 'Уредување на име';

  @override
  String get howShouldOmiCallYou => 'Како да Вас зовува Omi?';

  @override
  String get enterYourName => 'Внесете ваше име';

  @override
  String get nameCannotBeEmpty => 'Името не може да биде празно';

  @override
  String get nameUpdatedSuccessfully => 'Името е успешно ажурирано!';

  @override
  String calendarReadSelectionHelp(String calendar) {
    return 'Читај ги избраните календари. Новите настани користат $calendar.';
  }

  @override
  String get calendarSettings => 'Поставки на календар';

  @override
  String get calendarProviders => 'Добавувачи на календар';

  @override
  String get macOsCalendar => 'macOS Календар';

  @override
  String get connectMacOsCalendar => 'Поврзете го вашиот локален macOS календар';

  @override
  String get googleCalendar => 'Google Calendar';

  @override
  String get syncGoogleAccount => 'Синхронизирајте се со вашата Google сметка';

  @override
  String get showMeetingsMenuBar => 'Прикажи предстојни состаноци во мени лента';

  @override
  String get showMeetingsMenuBarDesc =>
      'Прикажете го вашиот следниот состанок и време до почеток во macOS мени лентата';

  @override
  String get showEventsNoParticipants => 'Прикажи настани без учесници';

  @override
  String get showEventsNoParticipantsDesc => 'Кога е активирано, Наскоро прикажува настани без учесници или видеолинк.';

  @override
  String get yourMeetings => 'Ваши состаноци';

  @override
  String get refresh => 'Освежување';

  @override
  String get noUpcomingMeetings => 'Нема предстојни состаноци';

  @override
  String get checkingNextDays => 'Проверување на следните 30 дни';

  @override
  String get tomorrow => 'Утре';

  @override
  String get googleCalendarComingSoon => 'Google Calendar интеграција ускоро!';

  @override
  String connectedAsUser(String userId) {
    return 'Поврзано како корисник: $userId';
  }

  @override
  String get defaultWorkspace => 'Стандардна работна област';

  @override
  String get tasksCreatedInWorkspace => 'Задачите ќе бидат создадени во оваа работна област';

  @override
  String get defaultProjectOptional => 'Стандарден проект (опционално)';

  @override
  String get leaveUnselectedTasks => 'Оставете неизбрано за да создадете задачи без проект';

  @override
  String get noProjectsInWorkspace => 'Нема пронајдени проекти во оваа работна област';

  @override
  String get conversationTimeoutDesc =>
      'Изберете колку долго да чекате во тишина пред автоматско завршување на разговор:';

  @override
  String get timeout2Minutes => '2 минути';

  @override
  String get timeout2MinutesDesc => 'Завршете разговор по 2 минути тишина';

  @override
  String get timeout5Minutes => '5 минути';

  @override
  String get timeout5MinutesDesc => 'Завршете разговор по 5 минути тишина';

  @override
  String get timeout10Minutes => '10 минути';

  @override
  String get timeout10MinutesDesc => 'Завршете разговор по 10 минути тишина';

  @override
  String get timeout30Minutes => '30 минути';

  @override
  String get timeout30MinutesDesc => 'Завршете разговор по 30 минути тишина';

  @override
  String get timeout4Hours => '4 часа';

  @override
  String get timeout4HoursDesc => 'Завршете разговор по 4 часа тишина';

  @override
  String get conversationEndAfterHours => 'Разговорите сега ќе се завршат по 4 часа тишина';

  @override
  String conversationEndAfterMinutes(int minutes) {
    return 'Разговорите сега ќе се завршат по $minutes минута/и тишина';
  }

  @override
  String get tellUsPrimaryLanguage => 'Кажете ни го вашиот основен јазик';

  @override
  String get languageForTranscription => 'Omi го користи овој јазик за транскрипции, резимеа и спомени.';

  @override
  String get singleLanguageModeInfo => 'Режимот на еден јазик е активиран. Преводот е онемогучен за поголема точност.';

  @override
  String get searchLanguageHint => 'Пребарувајте јазик по име или код';

  @override
  String get noLanguagesFound => 'Нема пронајдени јазици';

  @override
  String get skip => 'Прескочи';

  @override
  String languageSetTo(String language) {
    return 'Јазик поставен на $language';
  }

  @override
  String get failedToSetLanguage => 'Не можеше да се постави јазикот';

  @override
  String appSettings(String appName) {
    return '$appName поставки';
  }

  @override
  String disconnectFromApp(String appName) {
    return 'Откажување од $appName?';
  }

  @override
  String disconnectFromAppDesc(String appName) {
    return 'Ова ќе го отстрани вашиот $appName пристап. Ќе треба да се повторно поврзете за да го користите.';
  }

  @override
  String connectedToApp(String appName) {
    return 'Поврзано на $appName';
  }

  @override
  String get account => 'Сметка';

  @override
  String actionItemsSyncedTo(String appName) {
    return 'Вашите задачи ќе бидат синхронизирани со вашата $appName сметка';
  }

  @override
  String get defaultSpace => 'Стандардна област';

  @override
  String get selectSpaceInWorkspace => 'Изберете област во вашата работна област';

  @override
  String get noSpacesInWorkspace => 'Нема пронајдени области во оваа работна област';

  @override
  String get defaultList => 'Стандардна листа';

  @override
  String get tasksAddedToList => 'Задачите ќе бидат додадени на оваа листа';

  @override
  String get noListsInSpace => 'Нема пронајдени листи во оваа област';

  @override
  String failedToLoadRepos(String error) {
    return 'Не можеше да се вчитаат складишта: $error';
  }

  @override
  String get defaultRepoSaved => 'Стандардното складиште е зачувано';

  @override
  String get failedToSaveDefaultRepo => 'Не можеше да се зачува стандардното складиште';

  @override
  String get defaultRepository => 'Стандардно складиште';

  @override
  String get selectDefaultRepoDesc =>
      'Изберете стандардно складиште за создавање на проблеми. Сепак можете да назначите различно складиште при создавање на проблеми.';

  @override
  String get noReposFound => 'Нема пронајдени складишта';

  @override
  String get private => 'Приватно';

  @override
  String updatedDate(String date) {
    return 'Ажурирано $date';
  }

  @override
  String get yesterday => 'Вчера';

  @override
  String daysAgo(int count) {
    return 'пред $count денови';
  }

  @override
  String get oneWeekAgo => 'пред 1 неделја';

  @override
  String weeksAgo(int count) {
    return 'пред $count недели';
  }

  @override
  String get oneMonthAgo => 'пред 1 месец';

  @override
  String monthsAgo(int count) {
    return 'пред $count месеци';
  }

  @override
  String get issuesCreatedInRepo => 'Проблемите ќе бидат создадени во вашето стандардно складиште';

  @override
  String get taskIntegrations => 'Интеграции на задачи';

  @override
  String get configureSettings => 'Конфигурирај поставки';

  @override
  String get completeAuthBrowser =>
      'Ве молиме завршете аутентификација во вашиот прелистувач. По завршувањето, вратете се во апликацијата.';

  @override
  String failedToStartAppAuth(String appName) {
    return 'Не можеше да се започне $appName аутентификација';
  }

  @override
  String connectToAppTitle(String appName) {
    return 'Поврзување на $appName';
  }

  @override
  String authorizeOmiForTasks(String appName) {
    return 'Ќе треба да го авторизирате Omi да создава задачи во вашата $appName сметка. Ова ќе го отвори вашиот прелистувач за аутентификација.';
  }

  @override
  String get continueButton => 'Продолжи';

  @override
  String appIntegration(String appName) {
    return '$appName интеграција';
  }

  @override
  String integrationComingSoon(String appName) {
    return '$appName сè уште не е поддржано.';
  }

  @override
  String get gotIt => 'Разбрав';

  @override
  String get tasksExportedOneApp => 'Задачите можат да бидат извезени на една апликација одеднаш.';

  @override
  String get completeYourUpgrade => 'Завршете го вашиот надградба';

  @override
  String get importConfiguration => 'Конфигурирај увоз';

  @override
  String get exportConfiguration => 'Извезување конфигурација';

  @override
  String get bringYourOwn => 'Донесете ваше';

  @override
  String get payYourSttProvider => 'Бесплатно во Omi. Директно му плаќате на вашиот добавувач за транскрипција.';

  @override
  String get omiUnlimited => 'Omi Unlimited';

  @override
  String get hostRequired => 'Домаќин е задолжителен';

  @override
  String get validPortRequired => 'Валиден порт е задолжителен';

  @override
  String get validWebsocketUrlRequired => 'Валиден WebSocket URL е задолжителен (wss://)';

  @override
  String get apiUrlRequired => 'API URL е задолжителен';

  @override
  String get apiKeyRequired => 'API клучот е задолжителен';

  @override
  String get invalidJsonConfig => 'Невалидна JSON конфигурација';

  @override
  String errorSaving(String error) {
    return 'Грешка при зачување: $error';
  }

  @override
  String get configCopiedToClipboard => 'Конфигурација копирана во клипбордот';

  @override
  String get pasteJsonConfig => 'Залепете ја вашата JSON конфигурација подолу:';

  @override
  String get addApiKeyAfterImport => 'Ќе треба да го додадете ваш API клуч по увезувањето';

  @override
  String get paste => 'Залепи';

  @override
  String get import => 'Увоз';

  @override
  String get invalidProviderInConfig => 'Невалиден добавувач во конфигурација';

  @override
  String importedConfig(String providerName) {
    return 'Увезена $providerName конфигурација';
  }

  @override
  String invalidJson(String error) {
    return 'Невалидна JSON: $error';
  }

  @override
  String get provider => 'Добавувач';

  @override
  String get live => 'Вживо';

  @override
  String get onDevice => 'На уред';

  @override
  String get apiUrl => 'API URL';

  @override
  String get enterSttHttpEndpoint => 'Внесете го вашиот STT HTTP крајна точка';

  @override
  String get websocketUrl => 'WebSocket URL';

  @override
  String get enterLiveSttWebsocket => 'Внесете го вашиот вживо STT WebSocket крајна точка';

  @override
  String get apiKey => 'API клуч';

  @override
  String get enterApiKey => 'Внесете го вашиот API клуч';

  @override
  String get storedLocallyNeverShared =>
      'Клучот за API се чува на овој телефон и се испраќа до вашиот давател на услуги за транскрипција.';

  @override
  String get host => 'Домаќин';

  @override
  String get port => 'Порт';

  @override
  String get advanced => 'Напредно';

  @override
  String get configuration => 'Конфигурација';

  @override
  String get requestConfiguration => 'Конфигурирај барање';

  @override
  String get responseSchema => 'Шема на одговор';

  @override
  String get modified => 'Измено';

  @override
  String get resetRequestConfig => 'Ресетирај конфигурација на стандардна';

  @override
  String get logs => 'Дневници';

  @override
  String get logsCopied => 'Дневници копирани';

  @override
  String get noLogsYet =>
      'Сè уште нема дневници. Снимете нешто за да ги видите барањата до вашиот добавувач за транскрипција.';

  @override
  String deviceUsesCodec(String device, String reason) {
    return '$device снима во формат што овој добавувач не може да го чита ($reason), па ќе се користи транскрипцијата на Omi.';
  }

  @override
  String get omiTranscription => 'Omi транскрипција';

  @override
  String get instantSpeakerLabels => 'Веќе означување на звучник';

  @override
  String get languageTranslation => 'Превод на 100+ јазици';

  @override
  String get autoLanguageDetection => 'Автоматско откривање на јазик';

  @override
  String get saveChanges => 'Зачувај промени';

  @override
  String get resetToDefault => 'Ресетирај на стандардна';

  @override
  String get viewTemplate => 'Преглед шаблон';

  @override
  String get trySomethingLike => 'Пробајте нешто како…';

  @override
  String get tryIt => 'Пробај го';

  @override
  String get creatingPlan => 'Создавање план';

  @override
  String get developingLogic => 'Развивање логика';

  @override
  String get designingApp => 'Дизајнирање апликација';

  @override
  String get generatingIconStep => 'Генерирање икона';

  @override
  String get finalTouches => 'Последни штипови';

  @override
  String get processing => 'Се обработува';

  @override
  String get features => 'Карактеристики';

  @override
  String get creatingYourApp => 'Создавање на вашата апликација…';

  @override
  String get generatingIcon => 'Генерирање икона…';

  @override
  String get whatShouldWeMake => 'Што треба да направиме?';

  @override
  String get appName => 'Име на апликација';

  @override
  String get description => 'Опис';

  @override
  String get publicLabel => 'Јавно';

  @override
  String get privateLabel => 'Приватно';

  @override
  String get free => 'Слободно';

  @override
  String get perMonth => '/ месец';

  @override
  String get tailoredConversationSummaries => 'Усклађени резимеа на разговори';

  @override
  String get customChatbotPersonality => 'Прилагодена личност на chatbot';

  @override
  String get makePublic => 'Направи јавно';

  @override
  String get anyoneCanDiscover => 'Секој може да ја открие вашата апликација';

  @override
  String get onlyYouCanUse => 'Само вие можете да ја користите оваа апликација';

  @override
  String get paidApp => 'Платена апликација';

  @override
  String get usersPayToUse => 'Корисниците плаќаат да ја користат вашата апликација';

  @override
  String get freeForEveryone => 'Слободно за сите';

  @override
  String get perMonthLabel => '/ месец';

  @override
  String get creating => 'Создавање…';

  @override
  String get createApp => 'Создај апликација';

  @override
  String get searchingForDevices => 'Пребарување на уреди';

  @override
  String devicesFoundNearby(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'уреди',
      one: 'уред',
    );
    return '$count $_temp0 во близина';
  }

  @override
  String get pairingSuccessful => 'Поврзани сте!';

  @override
  String errorConnectingAppleWatch(String error) {
    return 'Грешка при поврзување на Apple Watch: $error';
  }

  @override
  String get dontShowAgain => 'Не прикажи повторно';

  @override
  String get iUnderstand => 'Разбирам';

  @override
  String get enableBluetooth => 'Активирај Bluetooth';

  @override
  String get bluetoothNeeded =>
      'Omi има потреба од Bluetooth за поврзување на вашето нослива опрема. Ве молиме активирајте Bluetooth и пробајте повторно.';

  @override
  String get contactSupport => 'Контактирај поддршка?';

  @override
  String get connectLater => 'Поврзи се подоцна';

  @override
  String get grantPermissions => 'Одобри дозволи';

  @override
  String get backgroundActivity => 'Активност во позадина';

  @override
  String get backgroundActivityDesc =>
      'Omi може да продолжи со снимање кога екранот е исклучен или користите друга апликација.';

  @override
  String get locationAccess => 'Пристап на локација';

  @override
  String get locationAccessDesc => 'За Omi да може да забележи каде се одвивале вашите разговори.';

  @override
  String get notifications => 'Известувања';

  @override
  String get notificationsDesc =>
      'За Omi да може да ви испраќа резимеа од разговори, потсетници за задачи и одговори од вашите апликации.';

  @override
  String get locationServiceDisabled => 'Услугата за локација е деактивирана';

  @override
  String get locationServiceDisabledDesc => 'Услугите за локација се исклучени на овој уред. Вклучете ги во Поставки.';

  @override
  String get backgroundLocationDenied => 'Пристап на локација во позадина одбиен';

  @override
  String get backgroundLocationDeniedDesc =>
      'Ве молиме одите на поставки на уредот и поставете дозвола за локација на \"Секогаш дозволи\"';

  @override
  String get lovingOmi => 'Вам се допаѓа Omi?';

  @override
  String get maybeLater => 'Можеби подоцна';

  @override
  String get speechProfileIntro =>
      'Omi има потреба да научи ваши цели и вашиот глас. Ќе можете да го менувате подоцна.';

  @override
  String get getStarted => 'Почни';

  @override
  String get allDone => 'Сè завршено!';

  @override
  String get skipThisQuestion => 'Прескочи го овој прашање';

  @override
  String get skipForNow => 'Прескочи засега';

  @override
  String get connectionError => 'Грешка при поврзување';

  @override
  String get connectionErrorDesc =>
      'Не успеав да се поврзам на серверот. Ве молиме проверете ја вашата интернет врска и пробајте повторно.';

  @override
  String get invalidRecordingMultipleSpeakers => 'Пронајдена невалидна снимка';

  @override
  String get multipleSpeakersDesc =>
      'Изгледа дека има повеќе звучници во снимката. Ве молиме осигурајте се дека сте на тивуа локација и пробајте повторно.';

  @override
  String get discardedOnlyRecording => 'That recording was too short or empty to keep.';

  @override
  String get tooShortDesc => 'Нема доволно откриен говор. Ве молиме говорете повеќе и пробајте повторно.';

  @override
  String get invalidRecordingDesc => 'Ве молиме осигурајте се дека говорите барем 5 секунди и не повеќе од 90.';

  @override
  String get areYouThere => 'Дали сте тука?';

  @override
  String get noSpeechDesc =>
      'Не можевме да откријеме никакво говор. Ве молиме осигурајте се да говорите барем 10 секунди и не повеќе од 3 минути.';

  @override
  String get connectionLost => 'Врската е прекината';

  @override
  String get connectionLostDesc =>
      'Врската беше прекината. Ве молиме проверете ја вашата интернет врска и пробајте повторно.';

  @override
  String get tryAgain => 'Пробај повторно';

  @override
  String get connectOmiOmiGlass => 'Поврзување Omi / OmiGlass';

  @override
  String get continueWithoutDevice => 'Продолжи без уред';

  @override
  String get permissionsRequired => 'Потребни се дозволи';

  @override
  String get permissionsRequiredDesc =>
      'Оваа апликација има потреба од Bluetooth и дозволи за локација за да функционира правилно. Ве молиме активирајте ги во поставките.';

  @override
  String get openSettings => 'Отворете поставки';

  @override
  String get whatsYourName => 'Кое е вашето име?';

  @override
  String get speakTranscribeSummarize => 'Вие зборувате. Omi води белешки.';

  @override
  String get signInWithApple => 'Најавете се со Apple';

  @override
  String get signInWithGoogle => 'Најавете се со Google';

  @override
  String get byContinuingAgree => 'Со продолжување, се согласувате со нашиот ';

  @override
  String get termsOfUse => 'Услови на користење';

  @override
  String get omiYourAiCompanion => 'Omi – Ваш AI сопатник';

  @override
  String get captureEveryMoment => 'Omi ги снима вашите разговори и ги пишува\nрезимеа и задачите за вас.';

  @override
  String get appleWatchSetup => 'Подесување на Apple Watch';

  @override
  String get permissionRequestedExclaim => 'Назад на вашиот Apple Watch';

  @override
  String get microphonePermission => 'Дозволете Omi да ве слуша';

  @override
  String get permissionGrantedNow => 'Отворете Omi на вашиот Apple Watch, потоа допрете „Продолжи“ тука.';

  @override
  String get needMicrophonePermission =>
      'Omi има потреба од пристап до микрофон за снимање разговори. Допрете „Продолжи“, потоа изберете дали ќе дозволите пристап на вашиот iPhone. Ако Omi се затвори на часовникот, отворете го повторно.';

  @override
  String get grantPermissionButton => 'Продолжи';

  @override
  String get needHelp => 'Ви треба помош?';

  @override
  String get troubleshootingSteps =>
      'Инсталирајте и отворете Omi на часовникот. Дозволете пристап до микрофон ако сакате да снимате. Ако апликацијата се затвори, отворете ја повторно. Потоа допрете „Продолжи“ на вашиот iPhone.';

  @override
  String get recordingStartedSuccessfully => 'Снимката е успешно започната!';

  @override
  String get permissionNotGrantedYet =>
      'Omi сè уште има потреба од пристап до микрофон. Проверете ги поставките, потоа повторно отворете го Omi на часовникот.';

  @override
  String get errorRequestingPermission => 'Не можевме да побараме пристап до микрофон. Обидете се повторно.';

  @override
  String get errorStartingRecording => 'Не можевме да ја провериме врската со вашиот Apple Watch. Обидете се повторно.';

  @override
  String get selectPrimaryLanguage => 'Изберете го вашиот основен јазик';

  @override
  String get languageBenefits => 'Omi ќе го запише она што го зборувате и ќе создаде резимеа и спомени на овој јазик.';

  @override
  String get whatsYourPrimaryLanguage => 'Кое е вашето основно јазик?';

  @override
  String get selectYourLanguage => 'Изберете го вашиот јазик';

  @override
  String get actionItemsTitle => 'Задачи';

  @override
  String get actionItemsDescription => 'Притиснете за уредување • Долго притиснете за избор • Swipe за акции';

  @override
  String get tabToDo => 'За да направам';

  @override
  String get tabDone => 'Завршено';

  @override
  String get tabOld => 'Старо';

  @override
  String get emptyTodoMessage => '🎉 Сè е расчистено!\nНема задачи на чекање';

  @override
  String get emptyDoneMessage => 'Нема завршени предмети сеуште';

  @override
  String get emptyOldMessage => '✅ Нема стари задачи';

  @override
  String get noItems => 'Нема предмети';

  @override
  String get actionItemMarkedIncomplete => 'Задачата е означена како незавршена';

  @override
  String get actionItemCompleted => 'Задачата е завршена';

  @override
  String get deleteActionItemTitle => 'Избриши задача';

  @override
  String get deleteActionItemMessage => 'Да се избрише оваа задача?';

  @override
  String get deleteSelectedItemsTitle => 'Избрирајте ги избраните предмети';

  @override
  String deleteSelectedItemsMessage(int count, String s) {
    return 'Да се избришат $count избрани задачи$s?';
  }

  @override
  String actionItemDeletedResult(String description) {
    return 'Задачата \"$description\" е избришана';
  }

  @override
  String itemsDeletedResult(int count, String s) {
    return '$count задачи$s избришани';
  }

  @override
  String get failedToDeleteItem => 'Не успеав да ја избришам задачата';

  @override
  String get failedToDeleteItems => 'Не успеав да ги избришам предметите';

  @override
  String get failedToDeleteSomeItems => 'Не успеав да избришам некои предмети';

  @override
  String get welcomeActionItemsTitle => 'Готови за задачи';

  @override
  String get welcomeActionItemsDescription =>
      'Вашиот AI автоматски ќе извлекува задачи од вашите разговори. Тие ќе се појават овде кога ќе бидат создадени.';

  @override
  String get autoExtractionFeature => 'Автоматски извлечено од разговори';

  @override
  String get editSwipeFeature => 'Притиснете за уредување, swipe за завршување или бришење';

  @override
  String itemsSelected(int count) {
    return '$count избрано';
  }

  @override
  String get selectAll => 'Изберете ги сите';

  @override
  String get deleteSelected => 'Избришете избрано';

  @override
  String get searchMemories => 'Пребарување на успомени';

  @override
  String get memoryDeleted => 'Успоменa е избришана';

  @override
  String get memoryHistoryPartial =>
      'Дел од историјата на сеќавањата не е достапен. Се прикажува досега примената историја.';

  @override
  String get memoryHistory => 'Историја';

  @override
  String get recordingWithYourPhone => 'Снима со телефонот';

  @override
  String get wrapUp => 'Заврши';

  @override
  String get recordingDiscarded => 'Снимката е отфрлена';

  @override
  String get undo => 'Врати';

  @override
  String get noMemoriesYet => 'Нема успомени сеуште';

  @override
  String get noAutoMemories => 'Нема автоматски извлечени успомени сеуште';

  @override
  String get noManualMemories => 'Нема ручни успомени сеуште';

  @override
  String get noMemoriesInCategories => 'Нема успомени во овие категории';

  @override
  String get noMemoriesFound => 'Нема пронајдени успомени';

  @override
  String get addFirstMemory => 'Додајте ја вашата прва успомена';

  @override
  String get clearMemoryTitle => 'Исчисти ја меморијата на Omi';

  @override
  String get clearMemoryMessage => 'Сите ваши спомени ќе бидат избришани. Ова не може да се врати.';

  @override
  String get clearMemoryButton => 'Исчисти меморија';

  @override
  String get memoryClearedSuccess => 'Меморијата на Omi за вас е исчистена';

  @override
  String get noMemoriesToDelete => 'Нема успомени за бришење';

  @override
  String get createMemoryTooltip => 'Создај нова успомена';

  @override
  String get createActionItemTooltip => 'Создај нова задача';

  @override
  String get memoryManagement => 'Управување на меморија';

  @override
  String get filterMemories => 'Филтрирај успомени';

  @override
  String totalMemoriesCount(int count) {
    return 'Имате $count вкупно успомени';
  }

  @override
  String get publicMemories => 'Јавни успомени';

  @override
  String get privateMemories => 'Приватни успомени';

  @override
  String get makeAllPrivate => 'Направи ги сите успомени приватни';

  @override
  String get makeAllPublic => 'Направи ги сите успомени јавни';

  @override
  String get deleteAllMemories => 'Избршите ги сите успомени';

  @override
  String get allMemoriesPrivateResult => 'Сите успомени се сега приватни';

  @override
  String get allMemoriesPublicResult => 'Сите успомени се сега јавни';

  @override
  String get newMemory => '✨ Нова успомена';

  @override
  String get editMemory => '✏️ Уредување успомена';

  @override
  String get pinAsBaseline => 'Закачи како основа';

  @override
  String get unpinAsBaseline => 'Откачи од основа';

  @override
  String get baselineMemory => 'Основна меморија';

  @override
  String get memoryContentHint => 'Претпочитам утрински состаноци.';

  @override
  String get failedToSaveMemory => 'Не успеав да зачувам. Ве молиме проверете го вашиот врска.';

  @override
  String get saveMemory => 'Зачувај успомена';

  @override
  String get retry => 'Пробај повторно';

  @override
  String get createActionItem => 'Создај задача';

  @override
  String get editActionItem => 'Уреди задача';

  @override
  String get actionItemDescriptionHint => 'Што треба да се направи?';

  @override
  String get actionItemDescriptionEmpty => 'Описот на задачата не може да биде празен.';

  @override
  String get actionItemUpdated => 'Задачата е ажурирана';

  @override
  String get failedToUpdateActionItem => 'Не успеав да ја ажурирам задачата';

  @override
  String get actionItemCreated => 'Задачата е создадена';

  @override
  String get failedToCreateActionItem => 'Не успеав да создадам задача';

  @override
  String get dueDate => 'Рок';

  @override
  String get time => 'Време';

  @override
  String get addDueDate => 'Додај рок';

  @override
  String get pressDoneToSave => 'Притиснете готово за зачување';

  @override
  String get pressDoneToCreate => 'Притиснете готово за создавање';

  @override
  String get filterAll => 'Сите';

  @override
  String get filterSystem => 'За вас';

  @override
  String get filterInteresting => 'Увиди';

  @override
  String get filterManual => 'Ручни';

  @override
  String get completed => 'Завршено';

  @override
  String get markComplete => 'Означи како завршено';

  @override
  String get actionItemDeleted => 'Задачата е избришана';

  @override
  String get failedToDeleteActionItem => 'Не успеав да ја избришам задачата';

  @override
  String get deleteActionItemConfirmTitle => 'Избриши задача';

  @override
  String get deleteActionItemConfirmMessage => 'Да се избрише оваа задача?';

  @override
  String get appLanguage => 'Јазик на апликација';

  @override
  String get appInterfaceSectionTitle => 'Интерфејс на апликација';

  @override
  String get speechTranscriptionSectionTitle => 'Говор и транскрипција';

  @override
  String get languageSettingsHelperText =>
      'Јазикот на апликацијата ги менува менијата и копчињата. Примарниот јазик влијае на тоа како се транскрибираат вашите записи.';

  @override
  String get translationNotice => 'Известување за превод';

  @override
  String get translationNoticeMessage =>
      'Omi преводи разговори на вашиот основен јазик. Ажурирајте го во било кое време во Поставки → Профили.';

  @override
  String get pleaseCheckInternetConnection => 'Ве молиме проверете ја вашата интернет врска и пробајте повторно';

  @override
  String get pleaseSelectReason => 'Ве молиме изберете причина';

  @override
  String get tellUsMoreWhatWentWrong => 'Кажете ни повеќе за тоа што се случи…';

  @override
  String get selectText => 'Изберете текст';

  @override
  String maximumGoalsAllowed(int count) {
    return 'Максимум $count цели дозволени';
  }

  @override
  String get conversationCannotBeMerged => 'Овој разговор не може да биде спојен (заклучен или веќе се спојува)';

  @override
  String get pleaseEnterFolderName => 'Ве молиме внесете име на папка';

  @override
  String get failedToCreateFolder => 'Не успеав да создам папка';

  @override
  String get failedToUpdateFolder => 'Не успеав да ја ажурирам папката';

  @override
  String get folderName => 'Име на папка';

  @override
  String get descriptionOptional => 'Опис (по избор)';

  @override
  String get failedToDeleteFolder => 'Неуспешно бришење на папка';

  @override
  String get editFolder => 'Уреди папка';

  @override
  String get deleteFolder => 'Избриши папка';

  @override
  String get transcriptCopiedToClipboard => 'Препис копиран во клипбордот';

  @override
  String get summaryCopiedToClipboard => 'Резиме копирано во клипбордот';

  @override
  String get conversationUrlCouldNotBeShared => 'URL на разговор не можеше да се сподели.';

  @override
  String get urlCopiedToClipboard => 'URL копиран во клипбордот';

  @override
  String get exportTranscript => 'Извези препис';

  @override
  String get exportSummary => 'Извези резиме';

  @override
  String get exportButton => 'Извези';

  @override
  String get actionItemsCopiedToClipboard => 'Задачите се копирани во клипбордот';

  @override
  String get summarize => 'Резимирај';

  @override
  String get generateSummary => 'Генерирај резиме';

  @override
  String get conversationNotFoundOrDeleted => 'Разговор не е пронајден или е избришан';

  @override
  String get deleteMemory => 'Избриши меморија';

  @override
  String get thisActionCannotBeUndone => 'Ова не може да се врати.';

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
  String get noMemoriesInCategory => 'Нема мемории во оваа категорија сè уште';

  @override
  String get addYourFirstMemory => 'Додај твоја прва меморија';

  @override
  String get firmwareDisconnectUsb => 'Исклучи USB';

  @override
  String get firmwareUsbWarning => 'USB врска durante обновувања може да го оштети твојот уред.';

  @override
  String get firmwareBatteryRequirement => 'Батерија над 30%';

  @override
  String get firmwareEnsureBattery => 'Осигури дека твојот уред има 30% батерија.';

  @override
  String get firmwareStableConnection => 'Стабилна врска';

  @override
  String get firmwareConnectWifi => 'Поврзи се на WiFi или мобилна мрежа.';

  @override
  String failedToStartUpdate(String error) {
    return 'Неуспешен почеток на ажурирање: $error';
  }

  @override
  String get beforeUpdateMakeSure => 'Пред ажурирање, осигури:';

  @override
  String get confirmed => 'Потврдено!';

  @override
  String get release => 'Издание';

  @override
  String get slideToUpdate => 'Движи нагоре за ажурирање';

  @override
  String copiedToClipboard(String title) {
    return '$title копирано во клипбордот';
  }

  @override
  String get batteryLevel => 'Ниво на батерија';

  @override
  String get charging => 'Полнење';

  @override
  String get productUpdate => 'Ажурирање на производ';

  @override
  String get offline => 'Офлајн';

  @override
  String get available => 'Достапно';

  @override
  String get unpairDeviceDialogTitle => 'Отвори паирање на уред';

  @override
  String get unpairDeviceDialogMessage =>
      'Ова ќе го отвори паирањето на уредот така што може да се поврзе на телефон. Ќе мораш да отидеш на Поставки > Bluetooth и да го заборавиш уредот за да го завршиш процесот.';

  @override
  String get unpair => 'Отвори паирање';

  @override
  String get unpairAndForgetDevice => 'Отвори паирање и заборави уред';

  @override
  String get unknownDevice => 'Непознато';

  @override
  String get unknown => 'Непознато';

  @override
  String get productName => 'Име на производ';

  @override
  String get serialNumber => 'Серијски број';

  @override
  String get connected => 'Поврзано';

  @override
  String get privacyPolicyTitle => 'Политика на приватност';

  @override
  String get omiSttProvider => 'Omi';

  @override
  String labelCopied(String label) {
    return '$label копирано';
  }

  @override
  String get noApiKeysYet => 'Нема API клучеви сè уште';

  @override
  String get createKeyToGetStarted => 'Создај клуч за да почнеш';

  @override
  String get setWhenConversationsAutoEnd => 'Колку време Omi чека во тишина пред да заврши разговор';

  @override
  String get importDataFromOtherSources => 'Увези податоци од други извори';

  @override
  String get debugAndDiagnostics => 'Дебугирање и дијагностика';

  @override
  String get autoDeletesAfter3Days => 'Автоматски се брише по 3 денови.';

  @override
  String get helpsDiagnoseIssues => 'Помага да се дијагностицираат проблеми';

  @override
  String get exportStartedMessage => 'Извезување почнато. Ово може да потрае неколку секунди…';

  @override
  String get exportConversationsToJson => 'Извези разговори во JSON датотека';

  @override
  String get knowledgeGraphDeletedSuccess => 'Граф на знаење успешно избришан';

  @override
  String failedToDeleteGraph(String error) {
    return 'Неуспешно бришење на граф: $error';
  }

  @override
  String get connectAiAssistantsToData => 'Поврзи AI асистенти со твои податоци';

  @override
  String get realTimeTranscript => 'Препис во реално време';

  @override
  String get experimental => 'Експериментално';

  @override
  String get transcriptionDiagnostics => 'Дијагностика на транскрипција';

  @override
  String get detailedDiagnosticMessages => 'Детални дијагностички пораки';

  @override
  String get followUpQuestions => 'Следни прашања';

  @override
  String get suggestQuestionsAfterConversations => 'Предложи прашања по разговори';

  @override
  String get goalTracker => 'Траченик на цели';

  @override
  String get trackPersonalGoalsOnHomepage => 'Прати твои лични цели на почетната страница';

  @override
  String get actionItemDescriptionCannotBeEmpty => 'Описот на задачата не може да биде празен';

  @override
  String get saved => 'Зачувано';

  @override
  String get overdue => 'Закаснено';

  @override
  String get failedToUpdateDueDate => 'Неуспешно ажурирање на датумот на доспеност';

  @override
  String get markIncomplete => 'Означи како незавршено';

  @override
  String get editDueDate => 'Уреди датум на доспеност';

  @override
  String get setDueDate => 'Постави датум на доспеност';

  @override
  String get clearDueDate => 'Обриши датум на доспеност';

  @override
  String get failedToClearDueDate => 'Неуспешно бришење на датумот на доспеност';

  @override
  String get mondayAbbr => 'Пон';

  @override
  String get tuesdayAbbr => 'Вто';

  @override
  String get wednesdayAbbr => 'Сря';

  @override
  String get thursdayAbbr => 'Чет';

  @override
  String get fridayAbbr => 'Пет';

  @override
  String get saturdayAbbr => 'Саб';

  @override
  String get sundayAbbr => 'Нед';

  @override
  String get howDoesItWork => 'Како функционира?';

  @override
  String get sdCardSyncDescription =>
      'SD картата за синхронизација ќе ги увезе твои мемории од SD картата во апликацијата';

  @override
  String get checksForAudioFiles => 'Проверува за аудио датотеки на SD картата';

  @override
  String get omiSyncsAudioFiles => 'Omi потоа синхронизира аудио датотеки со серверот';

  @override
  String get serverProcessesAudio => 'Серверот обработува аудио датотеки и создава мемории';

  @override
  String get youreAllSet => 'Сте целосно подготвени!';

  @override
  String get startUsingOmi => 'Почни да користиш Omi';

  @override
  String get back => 'Назад';

  @override
  String get keyboardShortcuts => 'Пречици на тастатура';

  @override
  String get toggleControlBar => 'Вклучи/исклучи контролна лента';

  @override
  String get pressKeys => 'Притисни копчиња…';

  @override
  String get cmdRequired => '⌘ е задолжително';

  @override
  String get invalidKey => 'Невалидно копче';

  @override
  String get space => 'Простор';

  @override
  String get search => 'Барај';

  @override
  String get searchPlaceholder => 'Барај';

  @override
  String get untitledConversation => 'Без назив разговор';

  @override
  String countRemaining(String count) {
    return '$count преостанаа';
  }

  @override
  String get addGoal => 'Додај цел';

  @override
  String get editGoal => 'Уреди цел';

  @override
  String get icon => 'Икона';

  @override
  String get goalTitle => 'Насlov на цел';

  @override
  String get current => 'Тековно';

  @override
  String get target => 'Целта';

  @override
  String get saveGoal => 'Зачувај';

  @override
  String get goals => 'Цели';

  @override
  String get tapToAddGoal => 'Допри за да додаш цел';

  @override
  String welcomeBack(String name) {
    return 'Добредојде, $name';
  }

  @override
  String get yourConversations => 'Твои разговори';

  @override
  String get reviewAndManageConversations => 'Прегледај и управувај со твои зафатени разговори';

  @override
  String get useMobileAppToCapture => 'Користи твоја мобилна апликација за да зафатиш аудио';

  @override
  String get showAll => 'Покажи се';

  @override
  String get noTasksForToday => 'Нема задачи за денес.\nПрашај Omi за повеќе задачи или создај рачно.';

  @override
  String get dailyScore => 'ДНЕВНА ОЦЕНКА';

  @override
  String get searchResults => 'Резултати од барање';

  @override
  String get actionItems => 'Задачи';

  @override
  String get tasksToday => 'Денес';

  @override
  String get tasksTomorrow => 'Утре';

  @override
  String get tasksNoDeadline => 'Нема рок';

  @override
  String get tasksLater => 'Подоцна';

  @override
  String get loadingTasks => 'Се учитуваат задачи…';

  @override
  String get tasks => 'Задачи';

  @override
  String get swipeTasksToIndent => 'Движи задачи за да ги вовлачиш, влечи помеѓу категории';

  @override
  String get create => 'Создај';

  @override
  String get noTasksYet => 'Нема задачи сè уште';

  @override
  String get tasksFromConversationsWillAppear =>
      'Задачи од твои разговори ќе се појават тука.\nКликни Создај за да додаш една рачно.';

  @override
  String get monthJan => 'јан';

  @override
  String get monthFeb => 'феб';

  @override
  String get monthMar => 'мар';

  @override
  String get monthApr => 'апр';

  @override
  String get monthMay => 'мај';

  @override
  String get monthJun => 'јун';

  @override
  String get monthJul => 'јул';

  @override
  String get monthAug => 'авг';

  @override
  String get monthSep => 'сеп';

  @override
  String get monthOct => 'окт';

  @override
  String get monthNov => 'ное';

  @override
  String get monthDec => 'дек';

  @override
  String get timePM => 'по пладне';

  @override
  String get timeAM => 'претпладне';

  @override
  String get actionItemUpdatedSuccessfully => 'Задачата е успешно ажурирана';

  @override
  String get actionItemCreatedSuccessfully => 'Задачата е успешно создадена';

  @override
  String get actionItemDeletedSuccessfully => 'Задачата е успешно избришана';

  @override
  String get deleteActionItem => 'Избриши задача';

  @override
  String get deleteActionItemConfirmation => 'Да се избрише оваа задача? Ова не може да се врати.';

  @override
  String get enterActionItemDescription => 'Внеси опис на задачата';

  @override
  String get markAsCompleted => 'Означи како завршено';

  @override
  String get setDueDateAndTime => 'Постави датум и време на доспеност';

  @override
  String get reloadingApps => 'Повторно учитување на апликации…';

  @override
  String get loadingApps => 'Се учитуваат апликации…';

  @override
  String get browseInstallCreateApps => 'Прегледај, инсталирај и создавај апликации';

  @override
  String get all => 'Се';

  @override
  String get open => 'Отвори';

  @override
  String get install => 'Инсталирај';

  @override
  String get noAppsAvailable => 'Нема достапни апликации';

  @override
  String get unableToLoadApps => 'Не можам да ги учитам апликациите';

  @override
  String get tryAdjustingSearchTermsOrFilters => 'Пробај да ги прилагодиш условите за барање или филтрите';

  @override
  String get checkBackLaterForNewApps => 'Врати се подоцна за нови апликации';

  @override
  String get pleaseCheckInternetConnectionAndTryAgain => 'Молиме провери твоја интернет врска и пробај повторно';

  @override
  String get createNewApp => 'Создај нова апликација';

  @override
  String get buildSubmitCustomOmiApp => 'Создај и поднеси твоја прилагодена Omi апликација';

  @override
  String get submittingYourApp => 'Поднесување на твоја апликација…';

  @override
  String get preparingFormForYou => 'Подготвување на формуларот за тебе…';

  @override
  String get appDetails => 'Детали на апликација';

  @override
  String get paymentDetails => 'Детали за плаќање';

  @override
  String get previewAndScreenshots => 'Преглед и снимки на екран';

  @override
  String get appCapabilities => 'Способности на апликација';

  @override
  String get aiPrompts => 'AI упатствувања';

  @override
  String get chatPrompt => 'Упатствување за разговор';

  @override
  String get chatPromptPlaceholder =>
      'Ти си одлична апликација, твоја работа е да одговориш на прашањата на корисникот и да го направиш среќен…';

  @override
  String get conversationPrompt => 'Упатствување за разговор';

  @override
  String get conversationPromptPlaceholder => 'Ти си одлична апликација, ќе добиеш препис и резиме на разговор…';

  @override
  String get notificationScopes => 'Опсег на известувања';

  @override
  String get appPrivacyAndTerms => 'Приватност и услови на апликација';

  @override
  String get makeMyAppPublic => 'Направи моја апликација јавна';

  @override
  String get submitAppTermsAgreement =>
      'Со поднесување на оваа апликација, се согласувам со Omi AI услови за услуга и политика за приватност';

  @override
  String get submitApp => 'Поднеси апликација';

  @override
  String get needHelpGettingStarted => 'Ти треба помош за почеток?';

  @override
  String get clickHereForAppBuildingGuides => 'Кликни тука за водичи за изградба на апликации и документација';

  @override
  String get submitAppQuestion => 'Поднеси апликација?';

  @override
  String get submitAppPublicDescription =>
      'Твоја апликација ќе биде прегледана и направена јавна. Можеш да почнеш да ја користиш веднаш, дури и за време на преглед!';

  @override
  String get submitAppPrivateDescription =>
      'Твоја апликација ќе биде прегледана и направена достапна за тебе приватно. Можеш да почнеш да ја користиш веднаш, дури и за време на преглед!';

  @override
  String get startEarning => 'Почни да заработуваш! 💰';

  @override
  String get connectStripeOrPayPal => 'Поврзи Stripe или PayPal за да примиш плаќања за твоја апликација.';

  @override
  String get connectNow => 'Поврзи сега';

  @override
  String get installsCount => 'Инсталации';

  @override
  String get uninstallApp => 'Деинсталирај апликација';

  @override
  String get subscribe => 'Претплати се';

  @override
  String get dataAccessNotice => 'Известување за пристап до податоци';

  @override
  String get dataAccessWarning =>
      'Оваа апликација ќе има пристап до твои податоци. Omi AI не е одговорна за начинот на кој твои податоци се користат, менуваат или бришат од оваа апликација';

  @override
  String get installApp => 'Инсталирај апликација';

  @override
  String get betaTesterNotice =>
      'Ти си бета тестер за оваа апликација. Сè уште не е јавна. Ќе биде јавна откако ќе биде одобрена.';

  @override
  String get appUnderReviewOwner =>
      'Твоја апликација е под преглед и видлива само за тебе. Ќе биде јавна откако ќе биде одобрена.';

  @override
  String get appRejectedNotice =>
      'Твоја апликација е одбиена. Молиме ажурирај ги деталите на апликацијата и повторно поднеси за преглед.';

  @override
  String get setupSteps => 'Чекори на подготовка';

  @override
  String get setupInstructions => 'Упатствувања за подготовка';

  @override
  String get integrationInstructions => 'Упатствувања за интеграција';

  @override
  String get preview => 'Преглед';

  @override
  String get aboutTheApp => 'За апликацијата';

  @override
  String get chatPersonality => 'Личност на разговор';

  @override
  String get ratingsAndReviews => 'Оценки и критики';

  @override
  String get noRatings => 'нема оценки';

  @override
  String ratingsCount(String count) {
    return '$count+ оценки';
  }

  @override
  String get errorActivatingApp => 'Грешка при активирање на апликацијата';

  @override
  String get integrationSetupRequired => 'Ако ова е интеграциона апликација, осигури дека подготовката е завршена.';

  @override
  String get installed => 'Инсталирано';

  @override
  String get appIdLabel => 'ID на апликација';

  @override
  String get appNameLabel => 'Име на апликација';

  @override
  String get appNamePlaceholder => 'Моја одлична апликација';

  @override
  String get pleaseEnterAppName => 'Молиме внеси име на апликација';

  @override
  String get categoryLabel => 'Категорија';

  @override
  String get selectCategory => 'Избери категорија';

  @override
  String get descriptionLabel => 'Опис';

  @override
  String get appDescriptionPlaceholder =>
      'Моја одлична апликација е одлична апликација која прави невероватни работи. Таа е најдобрата апликација кога икогаш!';

  @override
  String get pleaseProvideValidDescription => 'Молиме обезбеди важечки опис';

  @override
  String get appPricingLabel => 'Цена на апликација';

  @override
  String get noneSelected => 'Ниеден избран';

  @override
  String get appIdCopiedToClipboard => 'ID на апликација копиран во клипбордот';

  @override
  String get appCategoryModalTitle => 'Категорија на апликација';

  @override
  String get pricingFree => 'Слободно';

  @override
  String get pricingPaid => 'Плаќано';

  @override
  String get loadingCapabilities => 'Се учитуваат способности…';

  @override
  String get filterInstalled => 'Инсталирано';

  @override
  String get filterMyApps => 'Мои апликации';

  @override
  String get clearSelection => 'Обриши селекција';

  @override
  String get filterCategory => 'Категорија';

  @override
  String get rating4PlusStars => '4+ звезди';

  @override
  String get rating3PlusStars => '3+ звезди';

  @override
  String get rating2PlusStars => '2+ звезди';

  @override
  String get rating1PlusStars => '1+ звезди';

  @override
  String get filterRating => 'Оценка';

  @override
  String get filterCapabilities => 'Способности';

  @override
  String get noNotificationScopesAvailable => 'Нема достапни обсеги на известувања';

  @override
  String get popularApps => 'Популарни апликации';

  @override
  String get pleaseProvidePrompt => 'Молиме обезбеди упатствување';

  @override
  String chatWithAppName(String appName) {
    return 'Разговарај со $appName';
  }

  @override
  String get defaultAiAssistant => 'Стандарден AI асистент';

  @override
  String get readyToChat => '✨ Подготвено за разговор!';

  @override
  String get connectionNeeded => '🌐 Врска е потребна';

  @override
  String get checkInternetConnection => 'Молиме провери твоја интернет врска';

  @override
  String get wasThisHelpful => 'Дали ово беше корисно?';

  @override
  String get thankYouForFeedback => 'Благодарам за твојата повратна информација!';

  @override
  String get maxFilesUploadError => 'Можеш да преземаш само 4 датотеки одеднаш';

  @override
  String get attachedFiles => '📎 Приложени датотеки';

  @override
  String get takePhoto => 'Фотографирај';

  @override
  String get captureWithCamera => 'Фатете со камера';

  @override
  String get selectImages => 'Избери слики';

  @override
  String get chooseFromGallery => 'Избери од галерија';

  @override
  String get selectFile => 'Избери датотека';

  @override
  String get chooseAnyFileType => 'Избери било каков тип датотека';

  @override
  String get cannotReportOwnMessages => 'Не можеш да пријавиш твои пораки';

  @override
  String get messageReportedSuccessfully => '✅ Порака е успешно пријавена';

  @override
  String get confirmReportMessage => 'Да се пријави оваа порака?';

  @override
  String get selectChatAssistant => 'Избери асистент за разговор';

  @override
  String get enableMoreApps => 'Активирај повеќе апликации';

  @override
  String get chatCleared => 'Разговор е обришан';

  @override
  String get clearChatTitle => 'Обриши разговор?';

  @override
  String get confirmClearChat => 'Да се исчисти овој разговор? Ова не може да се врати.';

  @override
  String get copy => 'Копирај';

  @override
  String get share => 'Сподели';

  @override
  String get report => 'Пријави';

  @override
  String get microphonePermissionRequired => 'Дозвола за микрофон е потребна за да прави повици';

  @override
  String get microphonePermissionDenied =>
      'Дозвола за микрофон е одбиена. Молиме додели дозвола во Системски поставки > Приватност и безбедност > Микрофон.';

  @override
  String failedToCheckMicrophonePermission(String error) {
    return 'Неуспешна проверка на дозвола за микрофон: $error';
  }

  @override
  String get failedToTranscribeAudio => 'Неуспешна транскрипција на аудио';

  @override
  String get transcribing => 'Се транскрибира…';

  @override
  String get discardedConversation => 'Отфрлен разговор';

  @override
  String get at => 'во';

  @override
  String get from => 'од';

  @override
  String get copied => 'Копирано';

  @override
  String get copyLink => 'Копирај врска';

  @override
  String get hideTranscript => 'Скриј препис';

  @override
  String get viewTranscript => 'Преглед препис';

  @override
  String get conversationDetails => 'Детали на разговор';

  @override
  String get transcript => 'Препис';

  @override
  String segmentsCount(int count) {
    return '$count делови';
  }

  @override
  String get noTranscriptAvailable => 'Нема достапен препис';

  @override
  String get noTranscriptMessage => 'Овој разговор нема препис.';

  @override
  String get conversationUrlCouldNotBeGenerated => 'URL на разговор не можеше да се генерира.';

  @override
  String get failedToGenerateConversationLink => 'Неуспешна генерирање на врска на разговор';

  @override
  String get failedToGenerateShareLink => 'Неуспешна генерирање на врска за делење';

  @override
  String get reloadingConversations => 'Повторно учитување на разговори…';

  @override
  String get user => 'Корисник';

  @override
  String get starred => 'Означено со ѕвезда';

  @override
  String get date => 'Датум';

  @override
  String get noResultsFound => 'Нема пронајдени резултати';

  @override
  String get tryAdjustingSearchTerms => 'Пробај да ги прилагодиш условите за барање';

  @override
  String get starConversationsToFindQuickly => 'Означи разговори со ѕвезда за да ги пронајдеш брзо тука';

  @override
  String noConversationsOnDate(String date) {
    return 'Нема разговори на $date';
  }

  @override
  String get trySelectingDifferentDate => 'Пробај да избереш различен датум';

  @override
  String get conversations => 'Разговори';

  @override
  String get chat => 'Разговор';

  @override
  String get actions => 'Акции';

  @override
  String get syncAvailable => 'Синхронизација достапна';

  @override
  String get referAFriend => 'Препоручи пријател';

  @override
  String get help => 'Помош';

  @override
  String get pro => 'Pro';

  @override
  String get upgradeToPro => 'Надгради на Omi Pro';

  @override
  String get getOmiDevice => 'Набави Omi уред';

  @override
  String get loadingMemories => 'Се учитуваат мемории…';

  @override
  String get allMemories => 'Сите мемории';

  @override
  String get aboutYou => 'За тебе';

  @override
  String get manual => 'Рачно';

  @override
  String get loadingYourMemories => 'Се учитуваат твои мемории…';

  @override
  String get createYourFirstMemory => 'Создај твоја прва меморија за да почнеш';

  @override
  String get tryAdjustingFilter => 'Пробај да ја прилагодиш твоја потрага или филтер';

  @override
  String get whatWouldYouLikeToRemember => 'Што би сакал да се сетиш?';

  @override
  String get category => 'Категорија';

  @override
  String get public => 'Јавно';

  @override
  String get transcriptEditLimitReached =>
      'Овој препис го достигна ограничувањето за измени. Вашата промена не е зачувана.';

  @override
  String get failedToSaveCheckConnection => 'Неуспешно зачување. Молиме провери твоја врска.';

  @override
  String get createMemory => 'Создај меморија';

  @override
  String get deleteMemoryConfirmation => 'Да се избрише овој спомен? Ова не може да се врати.';

  @override
  String get makePrivate => 'Направи приватна';

  @override
  String get total => 'Вкупно';

  @override
  String get makeAllMemoriesPrivate => 'Направи сите мемории приватни';

  @override
  String get makeAllMemoriesPublic => 'Направи сите мемории јавни';

  @override
  String get permanentlyRemoveAllMemories => 'Трајно отстрани сите мемории од Omi';

  @override
  String get allMemoriesAreNowPrivate => 'Сите мемории се сега приватни';

  @override
  String get allMemoriesAreNowPublic => 'Сите мемории се сега јавни';

  @override
  String get clearOmisMemory => 'Обриши Omi меморија';

  @override
  String clearMemoryConfirmation(int count) {
    return 'Сите спомени ($count) ќе бидат избришани. Ова не може да се врати.';
  }

  @override
  String get omisMemoryCleared => 'Omi меморијата за тебе е обришана';

  @override
  String get welcomeToOmi => 'Добредојде на Omi';

  @override
  String get continueWithApple => 'Продолжи со Apple';

  @override
  String get continueWithGoogle => 'Продолжи со Google';

  @override
  String get byContinuingYouAgree => 'Со продолжување, се согласувате со нашите ';

  @override
  String get termsOfService => 'Услови на коришћење';

  @override
  String get and => ' и ';

  @override
  String get dataAndPrivacy => 'Податоци и приватност';

  @override
  String get secureAuthViaAppleId => 'Безбедна аутентификација преку Apple ID';

  @override
  String get secureAuthViaGoogleAccount => 'Безбедна аутентификација преку Google налог';

  @override
  String get whatWeCollect => 'Што собираме';

  @override
  String get dataCollectionMessage =>
      'Со продолжување, вашите разговори, записи и лични информации ќе бидат безбедно складирани на нашите серверни места за да обезбедиме AI-моќни увиди и да ги омозниме сите функции на апликацијата.';

  @override
  String get dataProtection => 'Заштита на податоци';

  @override
  String get yourDataIsProtected => 'Вашите податоци се заштитени и ги регулира нашата ';

  @override
  String get pleaseSelectYourPrimaryLanguage => 'Молам, одберете го вашиот примарен јазик';

  @override
  String get chooseYourLanguage => 'Одберете го вашиот јазик';

  @override
  String get searchLanguages => 'Пребарувај јазици';

  @override
  String get selectALanguage => 'Одберете јазик';

  @override
  String get tryDifferentSearchTerm => 'Пробајте со друг термин за пребарување';

  @override
  String get pleaseEnterYourName => 'Молам, внесете го вашето име';

  @override
  String get nameMustBeAtLeast2Characters => 'Името мора да има барем 2 знака';

  @override
  String get tellUsHowYouWouldLikeToBeAddressed =>
      'Кажи ни како би сакал/сакала да бидеш титулиран/титулирана. Ово помага да го персонализираме твоето Omi искуство.';

  @override
  String charactersCount(int count) {
    return '$count знака';
  }

  @override
  String get microphoneAccess => 'Приступ на микрофон';

  @override
  String get recordAudioConversations => 'Запиши аудио разговори';

  @override
  String get screenRecording => 'Снимање на екран';

  @override
  String get captureSystemAudioFromMeetings => 'Прилози системски аудио од состаноци';

  @override
  String get screenRecordingDescription =>
      'Omi треба дозвола за снимање на екран за да прилози системски аудио од твои состаноци преку веб-прелистувач.';

  @override
  String get accessibility => 'Приступачност';

  @override
  String get detectBrowserBasedMeetings => 'Откри состаноци врз основа на прелистувач';

  @override
  String get accessibilityDescription =>
      'Omi треба дозвола за приступачност за да откри кога се приклучиш на Zoom, Meet или Teams состаноци во твоја веб-прелистувач.';

  @override
  String get pleaseWait => 'Молам, чекајте…';

  @override
  String get joinTheCommunity => 'Придружи се на заедницата!';

  @override
  String get loadingProfile => 'Се вчитува профилот…';

  @override
  String get profileSettings => 'Поставки на профилот';

  @override
  String get noEmailSet => 'Нема поставено е-пошта';

  @override
  String get userIdCopiedToClipboard => 'Корисничко ID копирано во клипбордот';

  @override
  String get yourInformation => 'Твоите информации';

  @override
  String get setYourName => 'Постави го твоето име';

  @override
  String get changeYourName => 'Промени го твоето име';

  @override
  String get voiceAndPeople => 'Глас и луѓе';

  @override
  String get teachOmiYourVoice => 'Научи го Omi твој глас';

  @override
  String get tellOmiWhoSaidIt => 'Кажи му на Omi кој го рече тоа 🗣️';

  @override
  String get payment => 'Плаќање';

  @override
  String get addOrChangeYourPaymentMethod => 'Додај или промени го твој начин на плаќање';

  @override
  String get preferences => 'Преференции';

  @override
  String get helpImproveOmiBySharing => 'Помогни да го подобриме Omi со делење анонимни податоци од аналитика';

  @override
  String get deleteAccount => 'Избриши налог';

  @override
  String get deleteYourAccountAndAllData => 'Избриши го твој налог и сите твои податоци';

  @override
  String get clearLogs => 'Избриши логи';

  @override
  String get debugLogsCleared => 'Дебаг логи избришани';

  @override
  String get exportConversations => 'Експортирај разговори';

  @override
  String get exportAllConversationsToJson => 'Експортирај ги сите твои разговори во JSON датотека.';

  @override
  String get conversationsExportStarted =>
      'Експортирање на разговори почнатокритично. Ово може да потрае неколку секунди, молам чекајте.';

  @override
  String get mcpDescription =>
      'За да поврзи Omi со други апликации за да читаш, пребарув и управуваш со твои спомени и разговори. Создај клуч за да почнеш.';

  @override
  String get apiKeys => 'API клучеви';

  @override
  String errorLabel(String error) {
    return 'Грешка: $error';
  }

  @override
  String get noApiKeysFound => 'Нема пронајдени API клучеви. Создај еден за да почнеш.';

  @override
  String get advancedSettings => 'Напредни поставки';

  @override
  String get triggersWhenNewConversationCreated => 'Се активира кога се создава нов разговор.';

  @override
  String get triggersWhenNewTranscriptReceived => 'Се активира кога се прими нова транскрипција.';

  @override
  String get realtimeAudioBytes => 'Аудио бајтови во реално време';

  @override
  String get triggersWhenAudioBytesReceived => 'Се активира кога се примат аудио бајтови.';

  @override
  String get everyXSeconds => 'Секој х секунди';

  @override
  String get triggersWhenDaySummaryGenerated => 'Се активира кога се генерира резиме на денот.';

  @override
  String get tryLatestExperimentalFeatures => 'Пробај ги најновите експериментални функции од Omi Team.';

  @override
  String get transcriptionServiceDiagnosticStatus => 'Статус на дијагностика на услугата за транскрипција';

  @override
  String get enableDetailedDiagnosticMessages => 'Овозможи детални дијагностички пораки од услугата за транскрипција';

  @override
  String get autoCreateAndTagNewSpeakers => 'Автоматски создај и означи нови говорувачи';

  @override
  String get automaticallyCreateNewPerson => 'Автоматски создај нова личност кога се открие име во транскрипцијата.';

  @override
  String get pilotFeatures => 'Пилот функции';

  @override
  String get pilotFeaturesDescription => 'Овие функции се тестови и не е гарантирана поддршка.';

  @override
  String get suggestFollowUpQuestion => 'Предложи следно прашање';

  @override
  String get saveSettings => 'Зачувај поставки';

  @override
  String get syncingDeveloperSettings => 'Синхронизирање на поставки за развивач…';

  @override
  String get summary => 'Резиме';

  @override
  String get auto => 'Автоматско';

  @override
  String get noSummaryForApp =>
      'Нема достапно резиме за оваа апликација. Пробај друга апликација за подобри резултати.';

  @override
  String get tryAnotherApp => 'Пробај друга апликација';

  @override
  String generatedBy(String appName) {
    return 'Генерирано од $appName';
  }

  @override
  String get overview => 'Преглед';

  @override
  String get otherAppResults => 'Резултати од други апликации';

  @override
  String get unknownApp => 'Непозната апликација';

  @override
  String get noSummaryAvailable => 'Нема достапно резиме';

  @override
  String get conversationNoSummaryYet => 'Овој разговор сеуште нема резиме.';

  @override
  String get chooseSummarizationApp => 'Одберете апликација за резимирање';

  @override
  String setAsDefaultSummarizationApp(String appName) {
    return '$appName поставена како предвидена апликација за резимирање';
  }

  @override
  String get letOmiChooseAutomatically => 'Дозволи му на Omi да избере најдобра апликација автоматски';

  @override
  String get deleteConversationConfirmation => 'Да се избрише овој разговор? Ова не може да се врати.';

  @override
  String get conversationDeleted => 'Разговор избришан';

  @override
  String get generatingLink => 'Се генерира врска…';

  @override
  String get editConversation => 'Уредување разговор';

  @override
  String get conversationLinkCopiedToClipboard => 'Врската на разговорот копирана во клипбордот';

  @override
  String get conversationTranscriptCopiedToClipboard => 'Транскрипцијата на разговорот копирана во клипбордот';

  @override
  String get editConversationDialogTitle => 'Уредување на разговор';

  @override
  String get changeTheConversationTitle => 'Промени го наслова на разговорот';

  @override
  String get conversationTitle => 'Наслов на разговорот';

  @override
  String get enterConversationTitle => 'Внеси наслов на разговорот…';

  @override
  String get conversationTitleUpdatedSuccessfully => 'Наслова на разговорот успешно ажуриран';

  @override
  String get failedToUpdateConversationTitle => 'Неуспешно ажурирање на наслова на разговорот';

  @override
  String get errorUpdatingConversationTitle => 'Грешка при ажурирање на наслова на разговорот';

  @override
  String get settingUp => 'Се поставува…';

  @override
  String get startYourFirstRecording => 'Почни со твоја прва снимка';

  @override
  String get preparingSystemAudioCapture => 'Подготовка на прилог на системски аудио';

  @override
  String get reconnecting => 'Повторно поврзување…';

  @override
  String get recordingActive => 'Снимањето е активно';

  @override
  String get startRecording => 'Почни со снимање';

  @override
  String resumingInCountdown(String countdown) {
    return 'Се враќа за ${countdown}s…';
  }

  @override
  String get tapPlayToResume => 'Кликни play за да се врати';

  @override
  String get listeningForAudio => 'Слушање за аудио…';

  @override
  String get preparingAudioCapture => 'Подготовка на прилог на аудио';

  @override
  String get clickToBeginRecording => 'Кликни за да почнеш со снимање';

  @override
  String get translated => 'преведено';

  @override
  String get liveTranscript => 'Жив транскрипт';

  @override
  String segmentsSingular(String count) {
    return '$count сегмент';
  }

  @override
  String segmentsPlural(String count) {
    return '$count сегменти';
  }

  @override
  String get paused => 'Паузирано';

  @override
  String get initializing => 'Се инијализира…';

  @override
  String get recording => 'Снимање';

  @override
  String microphoneChangedResumingIn(String countdown) {
    return 'Микрофонот се променил. Се враќа за ${countdown}s';
  }

  @override
  String get clickPlayToResumeOrStop => 'Кликни play за да се врати или stop за да завршиш';

  @override
  String get settingUpSystemAudioCapture => 'Поставување на прилог на системски аудио';

  @override
  String get clickToBeginRecordingSystemAudio => 'Кликни за да почнеш со снимање на системски аудио';

  @override
  String get you => 'Ти';

  @override
  String speakerWithId(String speakerId) {
    return 'Говорувач $speakerId';
  }

  @override
  String get translatedByOmi => 'преведено од Omi';

  @override
  String get backToConversations => 'Назад на разговори';

  @override
  String get systemAudio => 'Систем';

  @override
  String get mic => 'Мик';

  @override
  String audioInputSetTo(String deviceName) {
    return 'Аудио улез поставен на $deviceName';
  }

  @override
  String errorSwitchingAudioDevice(String error) {
    return 'Грешка при смена на аудио уредување: $error';
  }

  @override
  String get selectAudioInput => 'Одберете аудио улез';

  @override
  String get loadingDevices => 'Се вчитуваат уредива…';

  @override
  String get settingsHeader => 'ПОСТАВКИ';

  @override
  String get plansAndBilling => 'Планови и Наплата';

  @override
  String get calendarIntegration => 'Интеграција со календар';

  @override
  String get dailySummary => 'Дневно резиме';

  @override
  String get developer => 'Развивач';

  @override
  String get about => 'За';

  @override
  String get selectTime => 'Одберете време';

  @override
  String get accountGroup => 'Налог';

  @override
  String get signOutQuestion => 'Одјава?';

  @override
  String get signOutConfirmation =>
      'Ќе треба повторно да се најавите за да ги видите разговорите. Спарениот уред и поставките на апликацијата остануваат на овој телефон.';

  @override
  String get customVocabularyHeader => 'ПРИЛАГОДЕНО РЕЧЕСТВО';

  @override
  String get addWordsDescription => 'Додај зборови што Omi требаше да ги препознае во текот на транскрипција.';

  @override
  String get enterWordsHint => 'Внеси зборови (одделени со запирка)';

  @override
  String get dailySummaryHeader => 'ДНЕВНО РЕЗИМЕ';

  @override
  String get dailySummaryTitle => 'Дневно резиме';

  @override
  String get dailySummaryDescription =>
      'Добиј персонализирано резиме на твојот дневен разговор доставено како известување.';

  @override
  String get deliveryTime => 'Време на доставување';

  @override
  String get subscription => 'Претплата';

  @override
  String get viewPlansAndUsage => 'Преглед планови и користење';

  @override
  String get viewPlansDescription => 'Управувај со твојата претплата и види статистика на користење';

  @override
  String get addOrChangePaymentMethod => 'Додај или промени го твој начин на плаќање';

  @override
  String get displayOptions => 'Можности на приказ';

  @override
  String get showMeetingsInMenuBar => 'Прикажи состаноци во мени барот';

  @override
  String get displayUpcomingMeetingsDescription => 'Прикажи долни состаноци во мени барот';

  @override
  String get showEventsWithoutParticipants => 'Прикажи настани без учесници';

  @override
  String get includePersonalEventsDescription => 'Вклучи лични настани без присутни лица';

  @override
  String get upcomingMeetings => 'Долни состаноци';

  @override
  String get checkingNext7Days => 'Проверување на следните 7 дена';

  @override
  String get shortcuts => 'Кратенки';

  @override
  String get shortcutChangeInstruction => 'Кликни на кратенка за да је промениш. Притисни Escape за откажување.';

  @override
  String get importDataDescription => 'Увезување податоци од други извори';

  @override
  String get exportConversationsDescription => 'Експортирај разговори во JSON';

  @override
  String get exportingConversations => 'Експортирање разговори…';

  @override
  String get deleteKnowledgeGraphQuestion => 'Избриши граф на знаење?';

  @override
  String get connectOmiWithAI => 'Поврзи Omi со AI асистенти';

  @override
  String get noAPIKeys => 'Нема API клучеви. Создај еден за да почнеш.';

  @override
  String get autoCreateWhenDetected => 'Автоматски создај кога се открие име';

  @override
  String get trackPersonalGoals => 'Праток лични цели на почетна страница';

  @override
  String get endpointURL => 'URL на крајна точка';

  @override
  String get links => 'Врски';

  @override
  String get discordMemberCount => '8000+ членови на Discord';

  @override
  String get userInformation => 'Информации на корисникот';

  @override
  String get capabilities => 'Способности';

  @override
  String get previewScreenshots => 'Преглед на снимки на екран';

  @override
  String get holdOnPreparingForm => 'Седи, ја подготвуваме формата за тебе';

  @override
  String get bySubmittingYouAgreeToOmi => 'Со поднесување, се согласувате со Omi ';

  @override
  String get termsAndPrivacyPolicy => 'Услови и политика на приватност';

  @override
  String get helpsDiagnoseIssuesAutoDeletes =>
      'Помага да се дијагностицираат проблеми. Автоматски се избришува по 3 дена.';

  @override
  String get manageYourApp => 'Управувај со твоја апликација';

  @override
  String get updatingYourApp => 'Ажурирање твоја апликација';

  @override
  String get fetchingYourAppDetails => 'Преземање детали на твоја апликација';

  @override
  String get updateAppQuestion => 'Ажурирај апликација?';

  @override
  String get updateAppConfirmation => 'Промените ќе бидат објавени откако нашиот тим ќе ги прегледа.';

  @override
  String get updateApp => 'Ажурирај апликација';

  @override
  String get createAndSubmitNewApp => 'Создај и поднеси нова апликација';

  @override
  String appsCount(String count) {
    return 'Апликации ($count)';
  }

  @override
  String privateAppsCount(String count) {
    return 'Приватни апликации ($count)';
  }

  @override
  String publicAppsCount(String count) {
    return 'Јавни апликации ($count)';
  }

  @override
  String get no => 'Не';

  @override
  String get subscriptionCancelledSuccessfully =>
      'Претплатата успешно отказана. Тоа ќе остане активно до крајот на текуцата година за наплата.';

  @override
  String get failedToCancelSubscription => 'Неуспешно откажување на претплатата. Молам, пробајте повторно.';

  @override
  String get invalidPaymentUrl => 'Невалидна URL на плаќање';

  @override
  String get permissionsAndTriggers => 'Дозволи и активирачи';

  @override
  String get chatFeatures => 'Функции на разговор';

  @override
  String get uninstall => 'Отинсталирај';

  @override
  String get installs => 'ИНСТАЛАЦИИ';

  @override
  String get priceLabel => 'ЦЕНА';

  @override
  String get updatedLabel => 'АЖУРИРАНО';

  @override
  String get createdLabel => 'СОЗДАДЕНО';

  @override
  String get featuredLabel => 'ИСТАКНАТО';

  @override
  String get cancelSubscriptionQuestion => 'Откажи претплата?';

  @override
  String get cancelSubscriptionConfirmation => 'Ќе имаш приступ до крајот на твојата теречна година за наплата.';

  @override
  String get cancelSubscriptionButton => 'Откажи претплата';

  @override
  String get cancelling => 'Откажување…';

  @override
  String get betaTesterMessage =>
      'Ти си бета тестер за оваа апликација. Таа сеуште не е јавна. Ќе биде јавна кога ќе биде одобрена.';

  @override
  String get appUnderReviewMessage =>
      'Твоја апликација е под преглед и видлива само за тебе. Ќе биде јавна кога ќе биде одобрена.';

  @override
  String get appRejectedMessage =>
      'Твоја апликација е отфрлена. Молам, ажурирај детали на апликацијата и повторно поднеси за преглед.';

  @override
  String get invalidIntegrationUrl => 'Невалидна URL на интеграција';

  @override
  String get tapToComplete => 'Кликни за да завршиш';

  @override
  String get invalidSetupInstructionsUrl => 'Невалидна URL на инструкции за поставување';

  @override
  String get pushToTalk => 'Притисни за да зборуваш';

  @override
  String get summaryPrompt => 'Промпт на резиме';

  @override
  String get pleaseSelectARating => 'Молам, одберете рејтинг';

  @override
  String get reviewAddedSuccessfully => 'Преглед успешно додаден 🚀';

  @override
  String get reviewUpdatedSuccessfully => 'Преглед успешно ажуриран 🚀';

  @override
  String get failedToSubmitReview => 'Неуспешно поднесување на преглед. Молам, пробајте повторно.';

  @override
  String get addYourReview => 'Додај твој преглед';

  @override
  String get editYourReview => 'Уредување твој преглед';

  @override
  String get writeAReviewOptional => 'Напиши преглед (опционално)';

  @override
  String get submitReview => 'Поднеси преглед';

  @override
  String get updateReview => 'Ажурирај преглед';

  @override
  String get yourReview => 'Твој преглед';

  @override
  String get anonymousUser => 'Анонимен корисник';

  @override
  String get issueActivatingApp => 'Имаше проблем при активирање на оваа апликација. Молам, пробајте повторно.';

  @override
  String get dataAccessNoticeDescription =>
      'Оваа апликација ќе пристапи твои податоци. Omi AI не е одговорна за тоа како твои податоци се користат, модифицираат или избришуваат од оваа апликација';

  @override
  String get copyUrl => 'Копирај URL';

  @override
  String get txtFormat => 'TXT';

  @override
  String get pdfFormat => 'PDF';

  @override
  String get weekdayMon => 'Пон';

  @override
  String get weekdayTue => 'Вто';

  @override
  String get weekdayWed => 'Сре';

  @override
  String get weekdayThu => 'Чет';

  @override
  String get weekdayFri => 'Пет';

  @override
  String get weekdaySat => 'Сабота';

  @override
  String get weekdaySun => 'Недела';

  @override
  String serviceIntegrationComingSoon(String serviceName) {
    return 'Интеграција со $serviceName доаѓа наскоро';
  }

  @override
  String alreadyExportedTo(String platform) {
    return 'Веќе експортирано на $platform';
  }

  @override
  String get anotherPlatform => 'друга платформа';

  @override
  String pleaseAuthenticateWithService(String serviceName) {
    return 'Молам, аутентификувај се со $serviceName во Поставки > Интеграции на задачи';
  }

  @override
  String addingToService(String serviceName) {
    return 'Додавање на $serviceName…';
  }

  @override
  String addedToService(String serviceName) {
    return 'Додадено на $serviceName';
  }

  @override
  String failedToAddToService(String serviceName) {
    return 'Неуспешно додавање на $serviceName';
  }

  @override
  String get permissionDeniedForAppleReminders => 'Дозвола одобрена за Apple Reminders';

  @override
  String failedToCreateApiKey(String error) {
    return 'Неуспешно создавање на добавувач API клуч: $error';
  }

  @override
  String get createAKey => 'Создај клуч';

  @override
  String get apiKeyRevokedSuccessfully => 'API клуч успешно одозван';

  @override
  String failedToRevokeApiKey(String error) {
    return 'Неуспешно одозивање на API клучот: $error';
  }

  @override
  String get omiApiKeys => 'Omi API клучеви';

  @override
  String get apiKeysDescription =>
      'API клучевите се користат за аутентификација кога твоја апликација комуницира со Omi серверот. Тие овозможуваат твоја апликација да создава спомени и безбедно пристапува други Omi услуги.';

  @override
  String get aboutOmiApiKeys => 'За Omi API клучеви';

  @override
  String get yourNewKey => 'Твој нов клуч:';

  @override
  String get copyToClipboard => 'Копирај во клипборд';

  @override
  String get pleaseCopyKeyNow => 'Молам, копирај го сега и го запиши некаде безбедно.';

  @override
  String get willNotSeeAgain => 'Нема да можеш да го видиш повторно.';

  @override
  String get revokeKey => 'Одозови клуч';

  @override
  String get revokeApiKeyQuestion => 'Одозови API клуч?';

  @override
  String get revokeApiKeyWarning =>
      'Апликациите што го користат овој клуч губат пристап до API. Ова не може да се врати.';

  @override
  String get revoke => 'Одозови';

  @override
  String get whatWouldYouLikeToCreate => 'Што би сакал/сакала да создадеш?';

  @override
  String get createAnApp => 'Создај апликација';

  @override
  String get itemApp => 'Апликација';

  @override
  String keepItemPublic(String item) {
    return 'Держи $item јавна';
  }

  @override
  String makeItemPublicQuestion(String item) {
    return 'Направи $item јавна?';
  }

  @override
  String makeItemPrivateQuestion(String item) {
    return 'Направи $item приватна?';
  }

  @override
  String makeItemPublicExplanation(String item) {
    return 'Ако направиш $item јавна, може да се користи од сите';
  }

  @override
  String makeItemPrivateExplanation(String item) {
    return 'Ако направиш $item приватна сега, нема да функционира за сите и ќе биде видлива само за тебе';
  }

  @override
  String get manageApp => 'Управувај апликација';

  @override
  String deleteItemTitle(String item) {
    return 'Избриши $item';
  }

  @override
  String deleteItemQuestion(String item) {
    return 'Избриши $item?';
  }

  @override
  String deleteItemConfirmation(String item) {
    return '$item ќе биде избришана. Ова не може да се врати.';
  }

  @override
  String get revokeKeyQuestion => 'Одозови клуч?';

  @override
  String revokeKeyConfirmation(String keyName) {
    return 'Сè што користи \"$keyName\" губи пристап. Ова не може да се врати.';
  }

  @override
  String get createNewKey => 'Создај нов клуч';

  @override
  String get keyNameHint => 'пр. Claude Desktop';

  @override
  String get pleaseEnterAName => 'Молам, внесете име.';

  @override
  String failedToCreateKeyWithError(String error) {
    return 'Неуспешно создавање на клуч: $error';
  }

  @override
  String get failedToCreateKeyTryAgain => 'Неуспешно создавање на клуч. Молам, пробајте повторно.';

  @override
  String get keyCreated => 'Клуч создаден';

  @override
  String get keyCreatedMessage =>
      'Твој нов клуч е создаден. Молам, копирај го сега. Нема да можеш да го видиш повторно.';

  @override
  String get keyWord => 'Клуч';

  @override
  String get externalAppAccess => 'Приступ на надворешна апликација';

  @override
  String get externalAppAccessDescription =>
      'Следните инсталирани апликации имаат надворешни интеграции и можат да пристапат твои податоци, како што се разговори и спомени.';

  @override
  String get noExternalAppsHaveAccess => 'Нема надворешни апликации што имаат приступ твои податоци.';

  @override
  String get maximumSecurityE2ee => 'Максимална безбедност (E2EE)';

  @override
  String get importantTradeoffs => 'Важни трговски замени:';

  @override
  String get e2eeTradeoff1 => '• Некои функции како интеграции на надворешни апликации можеби ќе бидат оневозможени.';

  @override
  String get e2eeTradeoff2 => '• Ако го загубиш твоја лозинка, твои податоци не можат да бидат враќени.';

  @override
  String get featureComingSoon => 'Оваа функција доаѓа наскоро!';

  @override
  String get migrationInProgressMessage =>
      'Миграција во прогрес. Не можеш да го промениш нивото на заштита додека не завршиме.';

  @override
  String get migrationFailed => 'Миграција неуспешна';

  @override
  String migratingFromTo(String source, String target) {
    return 'Мигрирање од $source во $target';
  }

  @override
  String objectsCount(String processed, String total) {
    return '$processed / $total објекти';
  }

  @override
  String get secureEncryption => 'Безбедна криптирање';

  @override
  String get endToEndEncryption => 'Криптирање крај-до-крај';

  @override
  String get dataAlwaysEncrypted =>
      'Независно од нивото, твои податоци се секогаш криптирани на мирување и во транзит.';

  @override
  String get readOnlyScope => 'Само читање';

  @override
  String get fullAccessScope => 'Целосен приступ';

  @override
  String get readScope => 'Читање';

  @override
  String get writeScope => 'Пишување';

  @override
  String get apiKeyCreated => 'API клуч создаден!';

  @override
  String get saveKeyWarning => 'Зачувај го овој клуч сега! Нема да можеш да го видиш повторно.';

  @override
  String get yourApiKey => 'ТВОЈ API КЛУЧ';

  @override
  String get tapToCopy => 'Кликни за копирање';

  @override
  String get copyKey => 'Копирај клуч';

  @override
  String get createApiKey => 'Создај API клуч';

  @override
  String get accessDataProgrammatically => 'Пристапи твои податоци програматски';

  @override
  String get keyNameLabel => 'ИМЕ НА КЛУЧ';

  @override
  String get keyNamePlaceholder => 'пр. Моја интеграција на апликација';

  @override
  String get permissionsLabel => 'ДОЗВОЛИ';

  @override
  String get permissionsInfoNote => 'R = Читање, W = Пишување. Подразбирана е само за читање ако ничего не е одберено.';

  @override
  String get developerApi => 'API за развивачи';

  @override
  String get createAKeyToGetStarted => 'Создај клуч за да почнеш';

  @override
  String errorWithMessage(String error) {
    return 'Грешка: $error';
  }

  @override
  String get omiTraining => 'Omi обука';

  @override
  String get trainingDataProgram => 'Програма за обучни податоци';

  @override
  String get getOmiUnlimitedFree => 'Добиј Omi Pro бесплатно со допринесување твои податоци за обука на AI модели.';

  @override
  String get trainingDataBullets =>
      '• Вашите податоци помагаат да се подобрат AI моделите\n• Се споделуваат само нечувствителни податоци';

  @override
  String get learnMoreAtOmiTraining => 'Научи повеќе на omi.me/training';

  @override
  String get agreeToContributeData => 'Го разбирам и се согласувам да ги допринесам твои податоци за AI обука';

  @override
  String get submitRequest => 'Поднеси барање';

  @override
  String get thankYouRequestUnderReview =>
      'Благодарам! Твое барање е под преглед. Ќе те известиме кога ќе биде одобрено.';

  @override
  String planRemainsActiveUntil(String date) {
    return 'Твој план ќе остане активен до $date. По тоа, ќе ја загубиш приступ твоите неограничени функции.';
  }

  @override
  String get confirmCancellation => 'Потврди откажување';

  @override
  String get keepMyPlan => 'Držи мој план';

  @override
  String get subscriptionSetToCancel => 'Твоја претплата е постављена да се откаже на крајот на периодот.';

  @override
  String get switchedToOnDevice => 'Потврдена врата на уредување транскрипција';

  @override
  String get couldNotSwitchToFreePlan => 'Не можеше да се префрли на бесплатниот план. Обидете се повторно.';

  @override
  String get couldNotLoadPlans => 'Не можеше да се вчитаат достапните планови. Обидете се повторно.';

  @override
  String get selectedPlanNotAvailable => 'Избраниот план не е достапен. Обидете се повторно.';

  @override
  String get upgradeToAnnualPlan => 'Надградба на годишен план';

  @override
  String get importantBillingInfo => 'Важни информации за наплатување:';

  @override
  String get monthlyPlanContinues => 'Вашиот тековен месечен план ќе продолжи до крајот на периодот на наплатување';

  @override
  String get paymentMethodCharged =>
      'Вашиот постоечки начин на плаќање ќе биде наплатен автоматски кога ќе заврши месечниот план';

  @override
  String get annualSubscriptionStarts => 'Вашата 12-месечна годишна претплата ќе почне автоматски по наплатата';

  @override
  String get thirteenMonthsCoverage => 'Ќе добиете вкупно 13 месеци покриеност (тековен месец + 12 месеци годишно)';

  @override
  String get confirmUpgrade => 'Потврди надградба';

  @override
  String get confirmPlanChange => 'Потврди промена на план';

  @override
  String get confirmAndProceed => 'Потврди и продолжи';

  @override
  String get upgradeScheduled => 'Надградба закажана';

  @override
  String get changePlan => 'Промени план';

  @override
  String get upgradeAlreadyScheduled => 'Вашата надградба на годишниот план е веќе закажана';

  @override
  String get youAreOnUnlimitedPlan => 'Сте на Неограничениот план.';

  @override
  String planEndedOn(String date) {
    return 'Вашиот план заврши на $date.\nПретплатете се сега - ќе бидете наплатени веднаш за нов период на наплатување.';
  }

  @override
  String yourPlanEndsOn(String plan, String date) {
    return 'Вашиот план $plan завршува на $date.';
  }

  @override
  String resubscribeNowNoChargeUntil(String date) {
    return 'Претплатете се сега за да ги задржите вашите бенефиции - без наплата до $date.';
  }

  @override
  String planSetToCancelOn(String date) {
    return 'Вашиот план е поставен да се откаже на $date.\nПретплатете се сега за да ги задржите вашите бенефиции - без наплата до $date.';
  }

  @override
  String get annualPlanStartsAutomatically => 'Вашиот годишен план ќе почне автоматски кога ќе заврши месечниот план.';

  @override
  String yourPlanWillRenewOn(String plan, String date) {
    return 'Вашиот план $plan ќе се обнови на $date.';
  }

  @override
  String planRenewsOn(String date) {
    return 'Вашиот план се обновува на $date.';
  }

  @override
  String get unlimitedConversations => 'Неограничени разговори';

  @override
  String get askOmiAnything => 'Праши Omi било што за вашиот живот';

  @override
  String get unlockOmiInfiniteMemory => 'Неограничени сеќавања';

  @override
  String get youreOnAnnualPlan => 'Сте на годишниот план';

  @override
  String get alreadyBestValuePlan => 'Веќе имате план со најдобра вредност. Не се потребни промени.';

  @override
  String get unableToLoadPlans => 'Не можат да се вчитаат плановите';

  @override
  String get checkConnectionTryAgain => 'Проверете ја врската и обидете се повторно.';

  @override
  String get useFreePlan => 'Користи бесплатен план';

  @override
  String get continueText => 'Продолжи';

  @override
  String get checkoutExistingSubscription =>
      'Веќе имате претплата. Управувајте со тековната претплата наместо да започнете нова.';

  @override
  String get resubscribeFirstToChangePlans => 'Прво претплатете се повторно за да го смените планот.';

  @override
  String get resubscribe => 'Претплати се повторно';

  @override
  String get couldNotOpenPaymentSettings => 'Не можеше да се отворат поставките за плаќање. Обидете се повторно.';

  @override
  String get managePaymentMethod => 'Управувај со начин на плаќање';

  @override
  String get cancelSubscription => 'Откажи претплата';

  @override
  String endsOnDate(String date) {
    return 'Завршува на $date';
  }

  @override
  String get active => 'Активно';

  @override
  String get freePlan => 'Бесплатен план';

  @override
  String get configure => 'Конфигурирај';

  @override
  String get privacyInformation => 'Информации за приватност';

  @override
  String get yourPrivacyMattersToUs => 'Вашата приватност е важна за нас';

  @override
  String get whatWeTrack => 'Што го следиме';

  @override
  String get anonymityAndPrivacy => 'Анонимност и приватност';

  @override
  String get optInAndOptOutOptions => 'Опции за избор и отфрлање';

  @override
  String get ourCommitment => 'Нашето обврзување';

  @override
  String get password => 'Лозинка';

  @override
  String get saveCredentials => 'Зачувај врите';

  @override
  String get clearCredentials => 'Избриши врите';

  @override
  String summaryGeneratedForDate(String date) {
    return 'Резиме генерирано за $date';
  }

  @override
  String get failedToGenerateSummaryCheckConversations =>
      'Не успеа да се генерира резиме. Проверете дали имате разговори за тој ден.';

  @override
  String get summaryNotFound => 'Резиме не е пронајдено';

  @override
  String get yourDaysJourney => 'Патување на вашиот ден';

  @override
  String get highlights => 'Главни пункти';

  @override
  String get unresolvedQuestions => 'Нерешени прашања';

  @override
  String get decisions => 'Одлуки';

  @override
  String get learnings => 'Учења';

  @override
  String get autoDeletesAfterThreeDays => 'Автоматски брише по 3 дни.';

  @override
  String get knowledgeGraphDeletedSuccessfully => 'Графикот на знаење беше успешно избришан';

  @override
  String get exportStartedMayTakeFewSeconds => 'Извозот почна. Ова може да потрае неколку секунди…';

  @override
  String get configureDailySummaryDigest => 'Конфигурирајте го вашиот дневен преглед на задачи';

  @override
  String accessesDataTypes(String dataTypes) {
    return 'Пристапува $dataTypes';
  }

  @override
  String triggeredByType(String triggerType) {
    return 'активирано од $triggerType';
  }

  @override
  String accessesAndTriggeredBy(String accessDescription, String triggerDescription) {
    return '$accessDescription и е $triggerDescription.';
  }

  @override
  String isTriggeredBy(String triggerDescription) {
    return 'Е $triggerDescription.';
  }

  @override
  String get noSpecificDataAccessConfigured => 'Нема конфигуриран специфичен пристап до податоци.';

  @override
  String get minutes => 'минути';

  @override
  String get omiHas => 'Omi има:';

  @override
  String get premiumMinutesUsed => 'Премиум минути потрошени.';

  @override
  String get setupOnDevice => 'Конфигурирај на уред';

  @override
  String get forUnlimitedFreeTranscription => 'за неограничена бесплатна транскрипција.';

  @override
  String premiumMinsLeft(int count) {
    return '$count премиум минути останати.';
  }

  @override
  String get alwaysAvailable => 'секогаш достапни.';

  @override
  String get importHistory => 'Историја на увоз';

  @override
  String get noImportsYet => 'Нема увозни извештаи';

  @override
  String get selectZipFileToImport => 'Избери .zip датотека за увоз!';

  @override
  String get otherDevicesComingSoon => 'Други уреди ќе дојдат наскоро';

  @override
  String get deleteAllLimitlessConversations => 'Избриши ги сите разговори од Limitless?';

  @override
  String get deleteAllLimitlessWarning =>
      'Сите разговори увезени од Limitless ќе бидат избришани. Ова не може да се врати.';

  @override
  String deletedLimitlessConversations(int count) {
    return 'Избришани $count разговори од Limitless';
  }

  @override
  String get failedToDeleteConversations => 'Не успеа да се избришат разговори';

  @override
  String get deleteImportedData => 'Избриши увезени податоци';

  @override
  String get statusPending => 'На чекање';

  @override
  String get statusProcessing => 'Се обработува';

  @override
  String get statusCompleted => 'Завршено';

  @override
  String get statusFailed => 'Неуспешно';

  @override
  String nConversations(int count) {
    return '$count разговори';
  }

  @override
  String get pleaseEnterName => 'Внесете назив';

  @override
  String get nameMustBeBetweenCharacters => 'Називот мора да содржи од 2 до 40 карактери';

  @override
  String get deleteSampleQuestion => 'Избриши примерок?';

  @override
  String deleteSampleConfirmation(String name) {
    return 'Гласовниот примерок на $name ќе биде отстранет. Ова не може да се врати.';
  }

  @override
  String get confirmDeletion => 'Потврди бришење';

  @override
  String deletePersonConfirmation(String name) {
    return 'Ова ги отстранува гласовните примероци на $name и не може да се врати. Репликите во минатите разговори стануваат безимени говорници.';
  }

  @override
  String get howItWorksTitle => 'Како функционира?';

  @override
  String get tapToDelete => 'Отвори за да избришеш';

  @override
  String get newTag => 'НОВО';

  @override
  String get needHelpChatWithUs => 'Потребна помош? Разговарај со нас';

  @override
  String get localStorageEnabled => 'Локално складирање активирано';

  @override
  String get localStorageDisabled => 'Локално складирање деактивирано';

  @override
  String failedToUpdateSettings(String error) {
    return 'Не успеа да се ажурираат поставките: $error';
  }

  @override
  String get privacyNotice => 'Обвест за приватност';

  @override
  String get recordingsMayCaptureOthers =>
      'Снимките може да ја прифатат гласовите на други. Осигурајте се дека имате согласност од сите учесници пред да активирате.';

  @override
  String get enable => 'Активирај';

  @override
  String get storeAudioOnPhone => 'Чувај аудио на телефонот';

  @override
  String get on => 'Вклучено';

  @override
  String get storeAudioDescription =>
      'Неодамнешните разговори се репродуцираат веднаш од телефонот. Omi ги чува снимките од последните 7 дена (до 2 GB) и секогаш го чува аудиото што сè уште не е прикачено. Изберете „Секогаш“ за да задржите сè.';

  @override
  String get cloudStorageEnabled => 'Облачно складирање активирано';

  @override
  String get cloudStorageDisabled => 'Облачно складирање деактивирано';

  @override
  String get enableCloudStorage => 'Активирај облачно складирање';

  @override
  String get storeAudioOnCloud => 'Складирај аудио на облак';

  @override
  String get cloudStorageDialogMessage =>
      'Вашите снимки во реално време ќе бидат складирани во приватно облачно складирање додека говорите.';

  @override
  String get storeAudioCloudDescription =>
      'Ги прикачува вашите снимки додека зборувате за да можете подоцна да ги пуштите.';

  @override
  String get downloadingFirmware => 'Преземање на фирмвер';

  @override
  String get installingFirmware => 'Инсталирање на фирмвер';

  @override
  String get firmwareUpdateWarning =>
      'Не затворајте ја апликацијата или исклучувајте го уредот. Ова може да го оштети вашиот уред.';

  @override
  String get firmwareUpdated => 'Фирмверот е ажуриран';

  @override
  String restartDeviceToComplete(Object deviceName) {
    return 'Рестартирајте го вашиот $deviceName за да ја завршите ажурирањето.';
  }

  @override
  String get yourDeviceIsUpToDate => 'Вашиот уред е ажуриран';

  @override
  String get currentVersion => 'Тековна верзија';

  @override
  String get latestVersion => 'Најнова верзија';

  @override
  String get whatsNew => 'Што е ново';

  @override
  String get installUpdate => 'Инсталирај ажурирање';

  @override
  String get updateNow => 'Ажурирај сега';

  @override
  String get updateGuide => 'Водич за ажурирање';

  @override
  String get checkingForUpdates => 'Проверување за ажурирања';

  @override
  String get checkingFirmwareVersion => 'Проверување верзија на фирмверот…';

  @override
  String get firmwareUpdate => 'Ажурирање на фирмверот';

  @override
  String get payments => 'Плаќања';

  @override
  String get connectPaymentMethodInfo =>
      'Поврзи начин на плаќање подолу за да почнеш да добиваш исплати за твоите апликации.';

  @override
  String get selectedPaymentMethod => 'Избран начин на плаќање';

  @override
  String get availablePaymentMethods => 'Достапни начини на плаќање';

  @override
  String get activeStatus => 'Активно';

  @override
  String get connectedStatus => 'Поврзано';

  @override
  String get notConnectedStatus => 'Не е поврзано';

  @override
  String get setActive => 'Постави како активно';

  @override
  String get getPaidThroughStripe => 'Добивајте плаќање за продажба на апликациите преку Stripe';

  @override
  String get monthlyPayouts => 'Месечни исплати';

  @override
  String get monthlyPayoutsDescription =>
      'Добивајте месечни плаќања директно на вашата сметка кога ќе достигнете \$10 зараб';

  @override
  String get secureAndReliable => 'Безбедно и поуздано';

  @override
  String get stripeSecureDescription =>
      'Stripe осигурува безбедни и навремени трансфери на вашите приходи од апликацијата';

  @override
  String get selectYourCountry => 'Избери ја твоја земја';

  @override
  String get countrySelectionPermanent => 'Вашиот избор на земја е трајан и не може да се промени подоцна.';

  @override
  String get byClickingConnectNow => 'Со клик на \"Поврзи се сега\" согласувате со';

  @override
  String get stripeConnectedAccountAgreement => 'Договор за поврзана сметка на Stripe';

  @override
  String get errorConnectingToStripe => 'Грешка при поврзување на Stripe! Обидете се повторно подоцна.';

  @override
  String get connectingYourStripeAccount => 'Поврзување на вашата Stripe сметка';

  @override
  String get stripeOnboardingInstructions =>
      'Ве молиме завршете го процесот на Stripe онбординг во вашиот прелистувач. Оваа страница ќе се ажурира автоматски откако ќе завршите.';

  @override
  String get failedTryAgain => 'Неуспешно? Обидете се повторно';

  @override
  String get illDoItLater => 'Ќе го направам подоцна';

  @override
  String get successfullyConnected => 'Успешно поврзан!';

  @override
  String get stripeReadyForPayments =>
      'Вашата Stripe сметка е сега подготвена да прима плаќања. Можете да почнете да заработувате од продажба на вашата апликација веднаш.';

  @override
  String get updateStripeDetails => 'Ажурирај детали на Stripe';

  @override
  String get errorUpdatingStripeDetails => 'Грешка при ажурирање на детали на Stripe! Обидете се повторно подоцна.';

  @override
  String get updatePayPal => 'Ажурирај PayPal';

  @override
  String get setUpPayPal => 'Конфигурирај PayPal';

  @override
  String get updatePayPalAccountDetails => 'Ажурирајте ги детали на вашата PayPal сметка';

  @override
  String get connectPayPalToReceivePayments =>
      'Поврзете ја вашата PayPal сметка за да почнете да примате плаќања за вашите апликации';

  @override
  String get paypalEmail => 'PayPal е-пошта';

  @override
  String get paypalMeLink => 'PayPal.me врска';

  @override
  String get stripeRecommendation =>
      'Ако Stripe е достапен во вашата земја, ја препорачуваме да ја користите за побрзи и полесни исплати.';

  @override
  String get updatePayPalDetails => 'Ажурирај детали на PayPal';

  @override
  String get savePayPalDetails => 'Зачувај детали на PayPal';

  @override
  String get pleaseEnterPayPalEmail => 'Внесете ја вашата PayPal е-пошта';

  @override
  String get pleaseEnterPayPalMeLink => 'Внесете ја вашата PayPal.me врска';

  @override
  String get doNotIncludeHttpInLink => 'Не вклучувајте http или https или www во врската';

  @override
  String get pleaseEnterValidPayPalMeLink => 'Внесете валидна PayPal.me врска';

  @override
  String get pleaseEnterValidEmail => 'Внесете валидна адреса на е-пошта';

  @override
  String get syncingYourRecordings => 'Синхронизирање на вашите снимки';

  @override
  String get syncYourRecordings => 'Синхронизирај ги вашите снимки';

  @override
  String get syncNow => 'Синхронизирај сега';

  @override
  String get error => 'Грешка';

  @override
  String get speechSamples => 'Примероци на говор';

  @override
  String additionalSampleIndex(String index) {
    return 'Дополнителен примерок $index';
  }

  @override
  String durationSeconds(String seconds) {
    return 'Траење: $seconds секунди';
  }

  @override
  String get additionalSpeechSampleRemoved => 'Дополнителен примерок на говор отстранет';

  @override
  String get consentDataMessage =>
      'Со продолжување, вашите разговори, снимки и лични информации ќе бидат безбедно зачувани на нашите сервери. Вашите аудио снимки и транскрипти се обработуваат од AI услуги на трети страни (вклучувајќи Deepgram за транскрипција и OpenAI за анализа) за да ви обезбедат увиди базирани на AI и да ги овозможат сите функции на апликацијата.';

  @override
  String get tasksEmptyStateMessage => 'Започнете разговор за да создадете задача.';

  @override
  String get clearChatAction => 'Очисти разговор';

  @override
  String get enableApps => 'Активирај апликации';

  @override
  String get omiAppName => 'Omi';

  @override
  String get showMore => 'покажи повеќе ↓';

  @override
  String get showLess => 'покажи помалку ↑';

  @override
  String get loadingYourRecording => 'Вчитување на вашата снимка…';

  @override
  String get photoDiscardedMessage => 'Оваа фотографија беше отфрлена бидејќи не беше значајна.';

  @override
  String get analyzing => 'Анализирање…';

  @override
  String get searchCountries => 'Пребарај земји';

  @override
  String get checkingAppleWatch => 'Проверување на Apple Watch…';

  @override
  String get installOmiOnAppleWatch => 'Инсталирај Omi на вашиот\nApple Watch';

  @override
  String get installOmiOnAppleWatchDescription =>
      'За да го користите вашиот Apple Watch со Omi, прво мораш да ја инсталираш апликацијата Omi на твој часовник.';

  @override
  String get openOmiOnAppleWatch => 'Отвори Omi на вашиот\nApple Watch';

  @override
  String get openOmiOnAppleWatchDescription =>
      'Апликацијата Omi е инсталирана на вашиот Apple Watch. Отвори ја и отвори го Start за да почнеш.';

  @override
  String get openWatchApp => 'Отвори апликацијата на часовникот';

  @override
  String get iveInstalledAndOpenedTheApp => 'Ја инсталирав и отворив апликацијата';

  @override
  String get unableToOpenWatchApp =>
      'Отворете ја апликацијата Watch на вашиот iPhone. Најдете го Omi под „Достапни апликации“ и допрете „Инсталирај“.';

  @override
  String get appleWatchConnectedSuccessfully => 'Apple Watch успешно поврзан!';

  @override
  String get appleWatchNotReachable =>
      'Не успеавме да се поврземе со вашиот Apple Watch. Отворете Omi на часовникот и обидете се повторно.';

  @override
  String errorCheckingConnection(String error) {
    return 'Грешка при проверување на врска: $error';
  }

  @override
  String get muted => 'Ставена на молчење';

  @override
  String get processNow => 'Обработи сега';

  @override
  String get finishedConversation => 'Завршена разговор?';

  @override
  String get stopRecordingConfirmation => 'Да се запре снимањето и сега да се сумира разговорот?';

  @override
  String get conversationEndsManually => 'Разговорот ќе завршип само ручно.';

  @override
  String conversationSummarizedAfterMinutes(int minutes, String suffix) {
    return 'Разговорот се резимира по $minutes минута$suffix без говор.';
  }

  @override
  String get dontAskAgain => 'Не прашувај ме повторно';

  @override
  String get waitingForTranscriptOrPhotos => 'Чека се транскрипт или фотографии…';

  @override
  String get noSummaryYet => 'Нема резиме сè уште';

  @override
  String hints(String text) {
    return 'Совети: $text';
  }

  @override
  String get testConversationPrompt => 'Тестирај разговор упатство';

  @override
  String get prompt => 'Упатство';

  @override
  String get result => 'Резултат:';

  @override
  String get compareTranscripts => 'Спореди транскрипти';

  @override
  String get notHelpful => 'Не е корисно';

  @override
  String get exportTasksWithOneTap => 'Извези задачи со еден клик!';

  @override
  String get inProgress => 'Во напредок';

  @override
  String get photos => 'Фотографии';

  @override
  String get rawData => 'Сурови податоци';

  @override
  String get content => 'Содржина';

  @override
  String get noSummary => 'Нема резиме';

  @override
  String get updateOmiFirmware => 'Ажурирај Omi фирмвер';

  @override
  String get anErrorOccurredTryAgain => 'Се појави грешка. Обидете се повторно.';

  @override
  String get welcomeBackSimple => 'Добредојде повторно';

  @override
  String get addVocabularyDescription => 'Додајте зборови што Omi треба да ги препознае за време на транскрипција.';

  @override
  String get enterWordsCommaSeparated => 'Внесете зборови (одделени со запирка)';

  @override
  String get whenToReceiveDailySummary => 'Кога да прима дневно резиме';

  @override
  String get checkingNextSevenDays => 'Проверување на следниот 7 дни';

  @override
  String failedToDeleteError(String error) {
    return 'Не успеа да се избрише: $error';
  }

  @override
  String get developerApiKeys => 'API клучеви за разработувачи';

  @override
  String get noApiKeysCreateOne => 'Нема API клучеви. Создајте еден за да почнете.';

  @override
  String get commandRequired => '⌘ потребна';

  @override
  String get spaceKey => 'Место';

  @override
  String loadMoreRemaining(String count) {
    return 'Вчитај повеќе ($count останати)';
  }

  @override
  String wrappedTopPercentUser(String percentile) {
    return 'Топ $percentile% корисник';
  }

  @override
  String get wrappedMinutes => 'минути';

  @override
  String get wrappedConversations => 'разговори';

  @override
  String get wrappedDaysActive => 'денови активни';

  @override
  String get wrappedYouTalkedAbout => 'Разговараше за';

  @override
  String get wrappedActionItems => 'Задачи';

  @override
  String get wrappedTasksCreated => 'задачи создадени';

  @override
  String get wrappedCompleted => 'завршени';

  @override
  String wrappedCompletionRate(String rate) {
    return '$rate% стопка на завршување';
  }

  @override
  String get wrappedYourTopDays => 'Твои топ денови';

  @override
  String get wrappedBestMoments => 'Најдобри моменти';

  @override
  String get wrappedMyBuddies => 'Мои другари';

  @override
  String get wrappedCouldntStopTalkingAbout => 'Не можеше да престане да разговара за';

  @override
  String get wrappedShow => 'ШОУ';

  @override
  String get wrappedMovie => 'ФИЛМ';

  @override
  String get wrappedBook => 'КНИГА';

  @override
  String get wrappedCelebrity => 'ЗНАМЕНИТОСТ';

  @override
  String get wrappedFood => 'ЈАДЕЊЕ';

  @override
  String get wrappedMovieRecs => 'Препораки на филм за пријатели';

  @override
  String get wrappedBiggest => 'Најголема';

  @override
  String get wrappedStruggle => 'Борба';

  @override
  String get wrappedButYouPushedThrough => 'Но си го притиснал низ 💪';

  @override
  String get wrappedWin => 'Победа';

  @override
  String get wrappedYouDidIt => 'Си го направил! 🎉';

  @override
  String get wrappedTopPhrases => 'Топ 5 фрази';

  @override
  String get wrappedMins => 'мин';

  @override
  String get wrappedConvos => 'разговори';

  @override
  String get wrappedDays => 'денови';

  @override
  String get wrappedMyBuddiesLabel => 'МЕНИ ДРУГАРИ';

  @override
  String get wrappedObsessionsLabel => 'ОПСЕСИИ';

  @override
  String get wrappedStruggleLabel => 'БОРБА';

  @override
  String get wrappedWinLabel => 'ПОБЕДА';

  @override
  String get wrappedTopPhrasesLabel => 'ТОП ФРАЗИ';

  @override
  String get wrappedLetsHitRewind => 'Да ударимо назад на твоја';

  @override
  String get wrappedGenerateMyWrapped => 'Генерирај мој резиме';

  @override
  String get wrappedProcessingDefault => 'Обработка…';

  @override
  String get wrappedCreatingYourStory => 'Создавање на твоја\n2025 приказна…';

  @override
  String get wrappedSomethingWentWrong => 'Нешто\nпоморисе';

  @override
  String get wrappedAnErrorOccurred => 'Се случи грешка';

  @override
  String get wrappedTryAgain => 'Обидете се повторно';

  @override
  String get wrappedNoDataAvailable => 'Нема достапни податоци';

  @override
  String get wrappedOmiLifeRecap => 'Omi животен преглед';

  @override
  String get wrappedSwipeUpToBegin => 'Повлечи нагоре за да почнеш';

  @override
  String get wrappedShareText => 'Мој 2025, запомнет од Omi ✨ omi.me/wrapped';

  @override
  String get wrappedFailedToShare => 'Не успеа да се дели. Обидете се повторно.';

  @override
  String get wrappedFailedToStartGeneration => 'Не успеа да се почне генерирање. Обидете се повторно.';

  @override
  String get wrappedStarting => 'Почнување…';

  @override
  String get wrappedShare => 'Дели';

  @override
  String get wrappedShareYourWrapped => 'Делење на твој резиме';

  @override
  String get wrappedMy2025 => 'Мој 2025';

  @override
  String get wrappedRememberedByOmi => 'запомнет од Omi';

  @override
  String get wrappedMostFunDay => 'Најсмешно';

  @override
  String get wrappedMostProductiveDay => 'Најпродуктивно';

  @override
  String get wrappedMostIntenseDay => 'Најинтензивно';

  @override
  String get wrappedFunniestMoment => 'Најсмешен';

  @override
  String get wrappedMostCringeMoment => 'Најзамачко';

  @override
  String get wrappedMinutesLabel => 'минути';

  @override
  String get wrappedConversationsLabel => 'разговори';

  @override
  String get wrappedDaysActiveLabel => 'денови активни';

  @override
  String get wrappedTasksGenerated => 'задачи генерирани';

  @override
  String get wrappedTasksCompleted => 'задачи завршени';

  @override
  String get wrappedTopFivePhrases => 'Топ 5 фрази';

  @override
  String get wrappedAGreatDay => 'Одличен ден';

  @override
  String get wrappedGettingItDone => 'Го направив';

  @override
  String get wrappedAChallenge => 'Предизвик';

  @override
  String get wrappedAHilariousMoment => 'Хиларичен момент';

  @override
  String get wrappedThatAwkwardMoment => 'Таа чудна момент';

  @override
  String get wrappedYouHadFunnyMoments => 'Имаше некои смешни моменти оваа година!';

  @override
  String get wrappedWeveAllBeenThere => 'Сите сме таму биле!';

  @override
  String get wrappedFriend => 'Пријател';

  @override
  String get wrappedYourBuddy => 'Твој другар!';

  @override
  String get wrappedNotMentioned => 'Не е споменато';

  @override
  String get wrappedTheHardPart => 'Тешкиот дел';

  @override
  String get wrappedPersonalGrowth => 'Личен раст';

  @override
  String get wrappedFunDay => 'Смешно';

  @override
  String get wrappedProductiveDay => 'Продуктивно';

  @override
  String get wrappedIntenseDay => 'Интензивно';

  @override
  String get wrappedFunnyMomentTitle => 'Смешен момент';

  @override
  String get wrappedCringeMomentTitle => 'Замачок момент';

  @override
  String get wrappedYouTalkedAboutBadge => 'Разговараше за';

  @override
  String get wrappedCompletedLabel => 'Завршено';

  @override
  String get wrappedMyBuddiesCard => 'Мои другари';

  @override
  String get wrappedBuddiesLabel => 'ДРУГАРИ';

  @override
  String get wrappedObsessionsLabelUpper => 'ОПСЕСИИ';

  @override
  String get wrappedStruggleLabelUpper => 'БОРБА';

  @override
  String get wrappedWinLabelUpper => 'ПОБЕДА';

  @override
  String get wrappedTopPhrasesLabelUpper => 'ТОП ФРАЗИ';

  @override
  String get wrappedYourHeader => 'Твој';

  @override
  String get wrappedTopDaysHeader => 'Топ денови';

  @override
  String get wrappedYourTopDaysBadge => 'Твои топ денови';

  @override
  String get wrappedBestHeader => 'Најдобр';

  @override
  String get wrappedMomentsHeader => 'Моменти';

  @override
  String get wrappedBestMomentsBadge => 'Најдобри моменти';

  @override
  String get wrappedBiggestHeader => 'Најголем';

  @override
  String get wrappedStruggleHeader => 'Борба';

  @override
  String get wrappedWinHeader => 'Победа';

  @override
  String get wrappedButYouPushedThroughEmoji => 'Но си го притиснал низ 💪';

  @override
  String get wrappedYouDidItEmoji => 'Си го направил! 🎉';

  @override
  String get wrappedHours => 'часови';

  @override
  String get wrappedActions => 'активности';

  @override
  String get multipleSpeakersDetected => 'Обнаружени повеќе говорници';

  @override
  String get multipleSpeakersDescription =>
      'Изгледа дека има повеќе говорници во снимката. Ве молиме проверете дали сте на тихо место и обидете се повторно.';

  @override
  String get invalidRecordingDetected => 'Обнаружена невалидна снимка';

  @override
  String get notEnoughSpeechDescription =>
      'Нема доволно говор обнаружен. Ве молиме говорете повеќе и обидете се повторно.';

  @override
  String get speechDurationDescription => 'Моля, обезбедете да зборувате најмалку 5 секунди и не повеќе од 90.';

  @override
  String get connectionLostDescription =>
      'Врската беше прекината. Моля, проверете ја вашата интернет врска и обидете се повторно.';

  @override
  String get howToTakeGoodSample => 'Како да земе добар примерок?';

  @override
  String get goodSampleInstructions =>
      '1. Обезбедете дека сте на тихо место.\n2. Зборувајте јасно и природно.\n3. Обезбедете дека вашиот уред е во неговата природна позиција, на вашата врат.\n\nКога ќе биде создадено, можете да го подобрите или да го направите повторно.';

  @override
  String get noDeviceConnectedUseMic => 'Нема поврзан уред. Ќе се користи микрофон на телефон.';

  @override
  String get doItAgain => 'Направи го повторно';

  @override
  String get listenToSpeechProfile => 'Слушај го мој профил за говор ➡️';

  @override
  String get recognizingOthers => 'Препознавање на други 👀';

  @override
  String get keepGoingGreat => 'Продолжи, се снаходиш одлично';

  @override
  String get somethingWentWrongTryAgain => 'Нешто се случи погрешно! Моля, обидете се повторно подоцна.';

  @override
  String get uploadingVoiceProfile => 'Се подига вашиот профил на глас….';

  @override
  String get memorizingYourVoice => 'Се памти твојот глас…';

  @override
  String get personalizingExperience => 'Персонализирање на вашето искуство…';

  @override
  String get keepSpeakingUntil100 => 'Продолжи да зборуваш додека не добиеш 100%.';

  @override
  String get greatJobAlmostThere => 'Добра работа, речиси си на крај';

  @override
  String get soCloseJustLittleMore => 'Толку блиску, само малку повеќе';

  @override
  String get notificationFrequency => 'Честина на известувања';

  @override
  String get controlNotificationFrequency => 'Контролирајте колку често Omi ви испраќа проактивни известувања.';

  @override
  String get yourScore => 'Твој резултат';

  @override
  String get dailyScoreBreakdown => 'Дневна анализа на резултати';

  @override
  String get todaysScore => 'Денешниот резултат';

  @override
  String get tasksCompleted => 'Завршени задачи';

  @override
  String get completionRate => 'Процент на завршување';

  @override
  String get howItWorks => 'Како работи';

  @override
  String get dailyScoreExplanation =>
      'Вашиот дневен резултат е врз основа на завршување на задачи. Завршете ги вашите задачи за да го подобрите вашиот резултат!';

  @override
  String get notificationFrequencyDescription =>
      'Контролирајте колку често Omi ви испраќа проактивни известувања и потсетници.';

  @override
  String get sliderOff => 'Исклучено';

  @override
  String get sliderMax => 'Максимум';

  @override
  String summaryGeneratedFor(String date) {
    return 'Резиме создадено за $date';
  }

  @override
  String get failedToGenerateSummary => 'Не успеаше да се создаде резиме. Обезбедете дека имате разговори за тој ден.';

  @override
  String get recap => 'Сумирано';

  @override
  String deleteQuoted(String name) {
    return 'Избриши \"$name\"';
  }

  @override
  String moveConversationsTo(int count) {
    return 'Преместете $count разговори во:';
  }

  @override
  String get noFolder => 'Нема папка';

  @override
  String get removeFromAllFolders => 'Отстранете од сите папки';

  @override
  String get searchAppsPlaceholder => 'Претражи 1500+ апликации';

  @override
  String get filters => 'Филтри';

  @override
  String get frequencyOff => 'Исклучено';

  @override
  String get frequencyMinimal => 'Минимално';

  @override
  String get frequencyLow => 'Ниско';

  @override
  String get frequencyBalanced => 'Избалансирано';

  @override
  String get frequencyHigh => 'Високо';

  @override
  String get frequencyMaximum => 'Максимум';

  @override
  String get frequencyDescOff => 'Нема проактивни известувања';

  @override
  String get frequencyDescMinimal => 'Само итни работи, околу 1–3 дневно';

  @override
  String get frequencyDescLow => 'Само важни работи, околу 3–5 дневно';

  @override
  String get frequencyDescBalanced => 'Корисни предлози, околу 5–8 дневно';

  @override
  String get frequencyDescHigh => 'Повеќе предлози, околу 6–9 дневно';

  @override
  String get frequencyDescMaximum => 'Секоја корисна врска, до 9 дневно';

  @override
  String get clearChatQuestion => 'Очисти разговор?';

  @override
  String get syncingMessages => 'Синхронизирање на пораки со сервер…';

  @override
  String get chatAppsTitle => 'Апликации за разговор';

  @override
  String get selectApp => 'Избери апликација';

  @override
  String get noChatAppsEnabled =>
      'Нема активирани апликации за разговор.\nТапни \"Активирај апликации\" за да додаш некои.';

  @override
  String get disable => 'Деактивирај';

  @override
  String get photoLibrary => 'Библиотека на фотографии';

  @override
  String get chooseFile => 'Избери датотека';

  @override
  String get connectAiAssistantsToYourData => 'Поврзи ИИ асистенти со твојите податоци';

  @override
  String get oAuth => 'OAuth';

  @override
  String get trackYourGoalsOnHomepage => 'Следи ги твоите лични цели на главната страница';

  @override
  String get deleteRecording => 'Избриши запис';

  @override
  String get thisCannotBeUndone => 'Ова не може да се врати.';

  @override
  String get sdCard => 'SD картичка';

  @override
  String get fromSd => 'Од SD';

  @override
  String get limitless => 'Limitless';

  @override
  String get syncingStatus => 'Синхронизирање';

  @override
  String get failedStatus => 'Неуспешно';

  @override
  String etaLabel(String time) {
    return 'Проценено време: $time';
  }

  @override
  String get phone => 'Телефон';

  @override
  String get cancelSync => 'Откажи синхронизирање';

  @override
  String get cancelSyncMessage => 'Веќе преземените податоци ќе бидат зачувани. Можете да се врнете подоцна.';

  @override
  String get syncCancelled => 'Синхронизирањето е откажано';

  @override
  String get deleteProcessedFiles => 'Избриши обработени датотеки';

  @override
  String get processedFilesDeleted => 'Обработените датотеки се избришаа';

  @override
  String get deviceNotResponding => 'Уредот не одговори. Моля, обидете се повторно.';

  @override
  String get sdCardProcessing => 'Обработка на SD картичка';

  @override
  String sdCardProcessingMessage(int count) {
    return 'Обработка $count запис(и). Датотеките ќе бидат отстранети од SD картичката после.';
  }

  @override
  String get process => 'Обработи';

  @override
  String get processingFailed => 'Обработката неуспеа';

  @override
  String get downloadingFromSdCard => 'Преземање од SD картичка';

  @override
  String conversationsCreated(int count) {
    return '$count разговори создадени';
  }

  @override
  String get internetRequired => 'Интернет е потребен';

  @override
  String get processAudio => 'Обработи аудио';

  @override
  String get start => 'Почни';

  @override
  String get noRecordings => 'Нема записи';

  @override
  String get audioFromOmiWillAppearHere => 'Аудио од твојот Omi уред ќе се појави овде';

  @override
  String get deleteProcessed => 'Избриши обработени';

  @override
  String get tryDifferentFilter => 'Пробај различит филтер';

  @override
  String get recordings => 'Записи';

  @override
  String get enableRemindersAccess =>
      'Моля, активирајте пристап до потсетници во подесувањата за да го користите Apple Reminders';

  @override
  String todayAtTime(String time) {
    return 'Денес во $time';
  }

  @override
  String yesterdayAtTime(String time) {
    return 'Вчера во $time';
  }

  @override
  String get lessThanAMinute => 'Помалку од минута';

  @override
  String estimatedMinutes(int count) {
    return '~$count минута(и)';
  }

  @override
  String estimatedHours(int count) {
    return '~$count час(ови)';
  }

  @override
  String estimatedTimeRemaining(String time) {
    return 'Проценено: $time преостанато';
  }

  @override
  String get summarizingConversation => 'Сумирање на разговор…\nОво може да трае неколку секунди';

  @override
  String get resummarizingConversation => 'Повторно сумирање на разговор…\nОво може да трае неколку секунди';

  @override
  String get nothingInterestingRetry => 'Ничего интересно не е пронајдено,\nсаќаш ли да се обидеш повторно?';

  @override
  String get noSummaryForConversation => 'Нема достапно резиме\nза овој разговор.';

  @override
  String get unknownLocation => 'Непозната локација';

  @override
  String get couldNotLoadMap => 'Не можеше да се вчита маپата';

  @override
  String get triggerConversationIntegration => 'Активирај интеграција за создадена разговор';

  @override
  String get webhookUrlNotSet => 'URL-ot за webhook не е поставен';

  @override
  String get setWebhookUrlInSettings =>
      'Моля, поставете го URL-от на webhook во подесувањата за програмери за да ја користите оваа функција.';

  @override
  String get sendWebUrl => 'Пошали веб URL';

  @override
  String get sendTranscript => 'Пошали транскрипт';

  @override
  String get sendSummary => 'Пошали резиме';

  @override
  String get debugModeDetected => 'Откривен е режим на отстранување грешки';

  @override
  String get performanceReduced => 'Перформансите се намалени 5-10x. Користи режим на издавање.';

  @override
  String autoClosingInSeconds(int seconds) {
    return 'Автоматско затворање за ${seconds}s';
  }

  @override
  String get modelRequired => 'Модел е потребен';

  @override
  String get downloadWhisperModel => 'Моля, преземете Whisper модел пред да зачувате.';

  @override
  String get deviceNotCompatible => 'Уредот не е компатибилен';

  @override
  String get deviceRequirements => 'Вашиот уред не ги задоволува требованијата за транскрипција на уредот.';

  @override
  String get willLikelyCrash => 'Активирањето на ова веројатно ќе предизвика крај на апликацијата или замрзнување.';

  @override
  String get transcriptionSlowerLessAccurate => 'Транскрипцијата ќе биде значајно побавна и помалку точна.';

  @override
  String get proceedAnyway => 'Продолжи секако';

  @override
  String get olderDeviceDetected => 'Откривен е постар уред';

  @override
  String get onDeviceSlower => 'Транскрипцијата на уредот може да биде побава на овој уред.';

  @override
  String get batteryUsageHigher => 'Потрошувачката на батеријата ќе биде повисока од облачната транскрипција.';

  @override
  String get considerOmiCloud => 'Разметни да користиш Omi Cloud за подобрени перформанси.';

  @override
  String get highResourceUsage => 'Висока потрошувачка на ресурси';

  @override
  String get onDeviceIntensive => 'Транскрипцијата на уредот е интензивна во однос на пресметување.';

  @override
  String get batteryDrainIncrease => 'Потрошувачката на батеријата ќе се зголеми значајно.';

  @override
  String get deviceMayWarmUp => 'Уредот може да се загрее за време на долг употреба.';

  @override
  String get speedAccuracyLower => 'Брзината и точноста можат да бидат пониски од облачните модели.';

  @override
  String get cloudProvider => 'Облачен добавувач';

  @override
  String get viewUsage => 'Преглед на користење';

  @override
  String get localProcessingInfo =>
      'Аудиото се обработува локално. Работи без интернет, поприватно, но користи повеќе батеријата.';

  @override
  String get model => 'Модел';

  @override
  String get performanceWarning => 'Предупредување за перформанси';

  @override
  String get largeModelWarning =>
      'Овој модел е голем и може да предизвика крај на апликацијата или многу спора работа на мобилни уреди.\n\n\"small\" или \"base\" е препорачано.';

  @override
  String get usingNativeIosSpeech => 'Користи нативно iOS препознавање на говор';

  @override
  String get noModelDownloadRequired =>
      'Ќе се користи нативната говор-машина на твојот уред. Нема потреба од преземање модел.';

  @override
  String get modelReady => 'Модел е подготвен';

  @override
  String get redownload => 'Преземи повторно';

  @override
  String get doNotCloseApp => 'Молиме, не затворајте ја апликацијата.';

  @override
  String get downloading => 'Се преземa…';

  @override
  String get downloadModel => 'Преземи модел';

  @override
  String estimatedSize(String size) {
    return 'Проценена големина: ~$size MB';
  }

  @override
  String availableSpace(String space) {
    return 'Достапно место: $space';
  }

  @override
  String get notEnoughSpace => 'Предупредување: Нема доволно место!';

  @override
  String get download => 'Преземи';

  @override
  String downloadError(String error) {
    return 'Грешка при преземање: $error';
  }

  @override
  String get cancelled => 'Откажано';

  @override
  String get deviceNotCompatibleTitle => 'Уредот не е компатибилен';

  @override
  String get deviceNotMeetRequirements => 'Вашиот уред не ги задоволува требованијата за транскрипција на уредот.';

  @override
  String get transcriptionSlowerOnDevice => 'Транскрипцијата на уредот може да биде побава на овој уред.';

  @override
  String get computationallyIntensive => 'Транскрипцијата на уредот е интензивна во однос на пресметување.';

  @override
  String get batteryDrainSignificantly => 'Потрошувачката на батеријата ќе се зголеми значајно.';

  @override
  String get audioProcessedLocally =>
      'Аудиото се обработува локално. Работи без интернет, поприватно, но користи повеќе батеријата.';

  @override
  String get languageLabel => 'Јазик';

  @override
  String get modelLabel => 'Модел';

  @override
  String get modelTooLargeWarning =>
      'Овој модел е голем и може да предизвика крај на апликацијата или многу спора работа на мобилни уреди.\n\n\"small\" или \"base\" е препорачано.';

  @override
  String get nativeEngineNoDownload =>
      'Ќе се користи нативната машина за говор на твојот уред. Нема потреба од преземање модел.';

  @override
  String modelReadyWithName(String model) {
    return 'Модел е подготвен ($model)';
  }

  @override
  String get reDownload => 'Преземи повторно';

  @override
  String downloadingModelProgress(String model, String received, String total) {
    return 'Се преземa $model: $received / $total MB';
  }

  @override
  String preparingModel(String model) {
    return 'Подготвување $model…';
  }

  @override
  String downloadErrorWithMessage(String error) {
    return 'Грешка при преземање: $error';
  }

  @override
  String estimatedSizeWithValue(String size) {
    return 'Проценена големина: ~$size MB';
  }

  @override
  String availableSpaceWithValue(String space) {
    return 'Достапно место: $space';
  }

  @override
  String get omiTranscriptionOptimized =>
      'Транскрипцијата во живо на Omi е создадена за разговори во реално време и означува кој што рекол.';

  @override
  String get reset => 'Ресетирај';

  @override
  String get useTemplateFrom => 'Користи шаблон од';

  @override
  String get selectProviderTemplate => 'Избери шаблон на добавувач…';

  @override
  String get quicklyPopulateResponse => 'Брзо пополни со познат формат на одговор од добавувачот';

  @override
  String get quicklyPopulateRequest => 'Брзо пополни со познат формат на барање од добавувачот';

  @override
  String get invalidJsonError => 'Невалидна JSON';

  @override
  String downloadModelWithName(String model) {
    return 'Преземи модел ($model)';
  }

  @override
  String modelNameWithFile(String model) {
    return 'Модел: $model';
  }

  @override
  String get device => 'Уред';

  @override
  String get chatAssistantsTitle => 'Асистенти за разговор';

  @override
  String get permissionReadConversations => 'Прочитај разговори';

  @override
  String get permissionReadMemories => 'Прочитај сеќавања';

  @override
  String get permissionReadTasks => 'Прочитај задачи';

  @override
  String get permissionCreateConversations => 'Создади разговори';

  @override
  String get permissionCreateMemories => 'Создади сеќавања';

  @override
  String get permissionTypeAccess => 'Пристап';

  @override
  String get permissionTypeCreate => 'Создади';

  @override
  String get permissionTypeTrigger => 'Активирај';

  @override
  String get permissionDescReadConversations => 'Оваа апликација може да пристапи до твоите разговори.';

  @override
  String get permissionDescReadMemories => 'Оваа апликација може да пристапи до твоите сеќавања.';

  @override
  String get permissionDescReadTasks => 'Оваа апликација може да пристапи до твоите задачи.';

  @override
  String get permissionDescCreateConversations => 'Оваа апликација може да создаде нови разговори.';

  @override
  String get permissionDescCreateMemories => 'Оваа апликација може да создаде нови сеќавања.';

  @override
  String get realtimeListening => 'Слушање во реално време';

  @override
  String get setupCompleted => 'Завршено';

  @override
  String get pleaseSelectRating => 'Молиме, избери оценка';

  @override
  String get writeReviewOptional => 'Напиши преглед (опционално)';

  @override
  String get setupQuestionsIntro => 'Помозни нам да го подобриме Omi со одговорање на неколку прашања. 🫶 💜';

  @override
  String get setupQuestionProfession => '1. Што работиш?';

  @override
  String get setupQuestionUsage => '2. Каде планираш да ја користиш твојата Omi?';

  @override
  String get setupQuestionAge => '3. Која е твоја возрасна група?';

  @override
  String get setupAnswerAllQuestions => 'Нема одговорено на сите прашања! 🥺';

  @override
  String get setupSkipHelp => 'Прескочи, не сакам да помогнам :C';

  @override
  String get professionEntrepreneur => 'Претприемач';

  @override
  String get professionSoftwareEngineer => 'Софтверски инженер';

  @override
  String get professionProductManager => 'Раководител на производ';

  @override
  String get professionExecutive => 'Извршна личност';

  @override
  String get professionSales => 'Продажба';

  @override
  String get professionStudent => 'Студент';

  @override
  String get usageAtWork => 'На работа';

  @override
  String get usageIrlEvents => 'IRL настани';

  @override
  String get usageOnline => 'На интернет';

  @override
  String get usageSocialSettings => 'Во друштвени средини';

  @override
  String get usageEverywhere => 'Насекаде';

  @override
  String get customBackendUrlTitle => 'Прилагодена URL на позадина';

  @override
  String get backendUrlLabel => 'URL на позадина';

  @override
  String get saveUrlButton => 'Зачувај URL';

  @override
  String get enterBackendUrlError => 'Молиме, внесете ја URL-от на позадина';

  @override
  String get urlMustEndWithSlashError => 'URL мора да се завршува со \"/\"';

  @override
  String get invalidUrlError => 'Молиме, внесете валидна URL';

  @override
  String get backendUrlSavedSuccess => 'URL на позадина е успешно зачувана!';

  @override
  String get signInTitle => 'Најава';

  @override
  String get signInButton => 'Најави се';

  @override
  String get enterEmailError => 'Молиме, внесете ја вашата е-пошта';

  @override
  String get invalidEmailError => 'Молиме, внесете валидна е-пошта';

  @override
  String get enterPasswordError => 'Молиме, внесете ја вашата лозинка';

  @override
  String get passwordMinLengthError => 'Лозинката мора да биде најмалку 8 знакови долга';

  @override
  String get signInSuccess => 'Успешна најава!';

  @override
  String get alreadyHaveAccountLogin => 'Веќе имаш сметка? Најави се';

  @override
  String get emailLabel => 'Е-пошта';

  @override
  String get passwordLabel => 'Лозинка';

  @override
  String get createAccountTitle => 'Создади сметка';

  @override
  String get nameLabel => 'Име';

  @override
  String get repeatPasswordLabel => 'Повтори лозинка';

  @override
  String get signUpButton => 'Регистрирај се';

  @override
  String get enterNameError => 'Молиме, внесете го вашето име';

  @override
  String get passwordsDoNotMatch => 'Лозинките не се совпаѓаат';

  @override
  String get signUpSuccess => 'Успешна регистрација!';

  @override
  String get loadingKnowledgeGraph => 'Учитување на графа на знаење…';

  @override
  String get noKnowledgeGraphYet => 'Нема граф на знаење сè уште';

  @override
  String get buildingKnowledgeGraphFromMemories => 'Се гради твојата граф на знаење од сеќавања…';

  @override
  String get knowledgeGraphWillBuildAutomatically =>
      'Твојата граф на знаење ќе се гради автоматски кога ќе создадаш нови сеќавања.';

  @override
  String get buildGraphButton => 'Направи граф';

  @override
  String get checkOutMyMemoryGraph => 'Проверете ја мојата граф на сеќавања!';

  @override
  String get getButton => 'Земи';

  @override
  String openingApp(String appName) {
    return 'Се отвора $appName…';
  }

  @override
  String get writeSomething => 'Напиши нешто';

  @override
  String get submitReply => 'Поднеси одговор';

  @override
  String get editYourReply => 'Уреди го твојот одговор';

  @override
  String get replyToReview => 'Одговори на преглед';

  @override
  String get rateAndReviewThisApp => 'Оцени и дај преглед на оваа апликација';

  @override
  String get noChangesInReview => 'Нема промени во преглед за ажурирање.';

  @override
  String get cantRateWithoutInternet => 'Не можеш да оцениш апликација без интернет врска.';

  @override
  String get appAnalytics => 'Аналитика на апликација';

  @override
  String get learnMoreLink => 'научи повеќе';

  @override
  String get moneyEarned => 'Заработени пари';

  @override
  String get writeYourReply => 'Напиши го твојот одговор…';

  @override
  String get replySentSuccessfully => 'Одговорот е успешно испратен';

  @override
  String failedToSendReply(String error) {
    return 'Не успеаше да се испрати одговор: $error';
  }

  @override
  String get send => 'Пошли';

  @override
  String starFilter(int count) {
    return '$count звезда';
  }

  @override
  String get noReviewsFound => 'Нема пронајдени прегледи';

  @override
  String get editReply => 'Уреди одговор';

  @override
  String get reply => 'Одговори';

  @override
  String starFilterLabel(int count) {
    return '$count звезда';
  }

  @override
  String get sharePublicLink => 'Дели јавна врска';

  @override
  String get connectedKnowledgeData => 'Поврзани податоци на знаење';

  @override
  String get enterName => 'Внеси име';

  @override
  String get goal => 'ЦЕЛ';

  @override
  String get tapToTrackThisGoal => 'Тапни за да ја следиш оваа цел';

  @override
  String get tapToSetAGoal => 'Тапни за да поставиш цел';

  @override
  String get processedConversations => 'Обработени разговори';

  @override
  String get updatedConversations => 'Ажурирани разговори';

  @override
  String get newConversations => 'Нови разговори';

  @override
  String get summaryTemplate => 'Шаблон на резиме';

  @override
  String get suggestedTemplates => 'Предложени шаблони';

  @override
  String get otherTemplates => 'Други шаблони';

  @override
  String get availableTemplates => 'Достапни шаблони';

  @override
  String get getCreative => 'Биди креативен';

  @override
  String get defaultLabel => 'Подразумеван';

  @override
  String get lastUsedLabel => 'Последно користено';

  @override
  String get setDefaultApp => 'Постави подразумевана апликација';

  @override
  String setDefaultAppContent(String appName) {
    return 'Постави $appName како твоја подразумевана апликација за сумирање?\n\nОваа апликација ќе се користи автоматски за сите идни сумирања на разговори.';
  }

  @override
  String get setDefaultButton => 'Постави подразумевано';

  @override
  String setAsDefaultSuccess(String appName) {
    return '$appName е поставена како подразумевана апликација за сумирање';
  }

  @override
  String get createCustomTemplate => 'Создади прилагодена шаблон';

  @override
  String get allTemplates => 'Сите шаблони';

  @override
  String failedToInstallApp(String appName) {
    return 'Не успеаше да се инсталира $appName. Молиме, обидете се повторно.';
  }

  @override
  String errorInstallingApp(String appName, String error) {
    return 'Грешка при инсталација на $appName: $error';
  }

  @override
  String tagSpeaker(int speakerId) {
    return 'Означи говорник $speakerId';
  }

  @override
  String get personNameAlreadyExists => 'Веќе постои лице со ово име.';

  @override
  String get selectYouFromList => 'За да се означиш себе, молиме избери \"Ти\" од листата.';

  @override
  String get enterPersonsName => 'Внесете го името на лицето';

  @override
  String get addPerson => 'Додај лице';

  @override
  String tagOtherSegmentsFromSpeaker(int selected, int total) {
    return 'Означи други делови од овој говорник ($selected/$total)';
  }

  @override
  String get tagOtherSegments => 'Означи други делови';

  @override
  String get managePeople => 'Управувај со луѓе';

  @override
  String get shareViaSms => 'Дели преку SMS';

  @override
  String get selectContactsToShareSummary => 'Избери контакти за да го делиш твое резиме на разговор';

  @override
  String get searchContactsHint => 'Претражи контакти';

  @override
  String contactsSelectedCount(int count) {
    return '$count избрани';
  }

  @override
  String get clearAllSelection => 'Очисти сè';

  @override
  String get selectContactsToShare => 'Избери контакти за делење';

  @override
  String shareWithContactCount(int count) {
    return 'Дели со $count контакт';
  }

  @override
  String shareWithContactsCount(int count) {
    return 'Дели со $count контакти';
  }

  @override
  String get contactsPermissionRequired => 'Е потребна дозвола за контакти';

  @override
  String get contactsPermissionRequiredForSms => 'Е потребна дозвола за контакти за делење преку SMS';

  @override
  String get grantContactsPermissionForSms => 'Молиме, дај дозвола за контакти за делење преку SMS';

  @override
  String get noContactsWithPhoneNumbers => 'Нема пронајдени контакти со телефонски броеви';

  @override
  String get noContactsMatchSearch => 'Нема контакти кои се совпаѓаат со твојата претрага';

  @override
  String get failedToLoadContacts => 'Не успеаше да се вчитаат контакти';

  @override
  String get failedToPrepareConversationForSharing =>
      'Не успеаше да се подготви разговор за делење. Молиме, обидете се повторно.';

  @override
  String get couldNotOpenSmsApp => 'Не можеше да се отвори SMS апликација. Молиме, обидете се повторно.';

  @override
  String heresWhatWeDiscussed(String link) {
    return 'Ево што штом дискутиравме: $link';
  }

  @override
  String itemCopiedToClipboard(String item) {
    return '$item е копирано во клипбордот';
  }

  @override
  String connectingToDeviceName(String deviceName) {
    return 'Поврзување со $deviceName';
  }

  @override
  String connectToDeviceName(String deviceName) {
    return 'Поврзи се на $deviceName';
  }

  @override
  String get recordingDetails => 'Детали на запис';

  @override
  String get storageLocationSdCard => 'SD картичка';

  @override
  String get storageLocationLimitlessPendant => 'Limitless привезок';

  @override
  String get storageLocationPhone => 'Телефон';

  @override
  String get storageLocationPhoneMemory => 'Телефон (сеќавање)';

  @override
  String storedOnDevice(String deviceName) {
    return 'Складирано на $deviceName';
  }

  @override
  String get transferring => 'Се преносува…';

  @override
  String get transferRequired => 'Пренос е потребен';

  @override
  String get downloadingAudioFromSdCard => 'Се преземa аудио од SD картичката на твојот уред';

  @override
  String get transferRequiredDescription =>
      'Овој запис е складиран на SD картичката на твојот уред. Пренеси го на твојот телефон за да можеш да го слушаш или делиш.';

  @override
  String get cancelTransfer => 'Откажи пренос';

  @override
  String get transferToPhone => 'Пренеси во телефон';

  @override
  String get privateAndSecureOnDevice => 'Зачувано на овој телефон';

  @override
  String get recordingInfo => 'Информации за запис';

  @override
  String get transferInProgress => 'Трансфер во напредок…';

  @override
  String get shareRecording => 'Сподели Снимање';

  @override
  String get deleteRecordingConfirmation => 'Ова не може да се врати.';

  @override
  String get recordingIdLabel => 'ID на Снимање';

  @override
  String get dateTimeLabel => 'Датум и Време';

  @override
  String get durationLabel => 'Траење';

  @override
  String get audioFormatLabel => 'Формат на Аудио';

  @override
  String get storageLocationLabel => 'Локација на Складување';

  @override
  String get estimatedSizeLabel => 'Проценета Големина';

  @override
  String get deviceModelLabel => 'Модел на Уред';

  @override
  String get deviceIdLabel => 'ID на Уред';

  @override
  String get statusLabel => 'Статус';

  @override
  String get statusProcessed => 'Обработено';

  @override
  String get statusUnprocessed => 'Необработено';

  @override
  String get transferCompleteMessage => 'Трансфер завршен! Сега можете да го пуштите ово снимање.';

  @override
  String transferFailedMessage(String error) {
    return 'Трансфер неуспешен: $error';
  }

  @override
  String get transferCancelled => 'Трансфер откажан';

  @override
  String get bluetoothSyncEnabled => 'Синхронизација преку Bluetooth активирана';

  @override
  String get bluetooth => 'Bluetooth';

  @override
  String get bleSpeed => '~30 KB/s преку BLE';

  @override
  String get bluetoothMethodDescription =>
      'Користи стандардна Bluetooth Low Energy врска. Побавно, но не влијае на вашата WiFi врска.';

  @override
  String get selected => 'Избрано';

  @override
  String get selectOption => 'Одбери';

  @override
  String get lowBatteryAlertTitle => 'Предупредување за Мала Батерија';

  @override
  String lowBatteryAlertBody(int level) {
    return 'Вашата батерија е на $level%. Време е за полнење! 🔋';
  }

  @override
  String get batteryFullyChargedTitle => 'Omi е целосно наполнет';

  @override
  String get batteryFullyChargedBody => 'Вашиот Omi уред е целосно наполнет. Можете да го исклучите!';

  @override
  String get deviceDisconnectedNotificationTitle => 'Вашиот Omi Уред се Откачи';

  @override
  String get deviceDisconnectedNotificationBody =>
      'Ве молиме се поврзете повторно за да продолжите да го користите вашиот Omi.';

  @override
  String get firmwareUpdateAvailable => 'Достапна е Ажурирање на Firmware';

  @override
  String firmwareUpdateAvailableDescription(String version) {
    return 'Ново ажурирање на firmware ($version) е достапно за вашиот Omi уред. Дали сакате да ажурирате сега?';
  }

  @override
  String get later => 'Подоцна';

  @override
  String get appDeletedSuccessfully => 'Апликацијата е избришана успешно';

  @override
  String get appDeleteFailed => 'Неуспешно бришење на апликација. Ве молиме обидете се подоцна.';

  @override
  String get appVisibilityChangedSuccessfully =>
      'Видливоста на апликацијата е променена успешно. Може да потрае неколку минути да се рефлектира.';

  @override
  String get errorActivatingAppIntegration =>
      'Грешка при активирање на апликацијата. Ако е интеграциона апликација, осигурајте се дека постапката за подготовка е завршена.';

  @override
  String get errorUpdatingAppStatus => 'Дошло до грешка при ажурирање на статусот на апликацијата.';

  @override
  String get calculatingETA => 'Пресметување…';

  @override
  String aboutMinutesRemaining(int minutes) {
    return 'Приближно $minutes минути преостануваат';
  }

  @override
  String get aboutAMinuteRemaining => 'Приближно една минута преостанува';

  @override
  String get almostDone => 'Скоро завршено…';

  @override
  String get omiSays => 'Omi вели';

  @override
  String get analyzingYourData => 'Анализа на вашите податоци…';

  @override
  String migratingToProtection(String level) {
    return 'Мигрирање на $level заштита…';
  }

  @override
  String get noDataToMigrateFinalizing => 'Нема податоци за мигрирање. Финализирање…';

  @override
  String migratingItemsProgress(String itemType, int percentage) {
    return 'Мигрирање $itemType… $percentage%';
  }

  @override
  String get allObjectsMigratedFinalizing => 'Сите објекти мигрирани. Финализирање…';

  @override
  String get migrationErrorOccurred => 'Дошло до грешка durante мигрирањето. Ве молиме обидете се повторно.';

  @override
  String get migrationComplete => 'Мигрирањето е завршено!';

  @override
  String dataProtectedWithSettings(String level) {
    return 'Вашите податоци се сега заштитени со новите $level поставки.';
  }

  @override
  String get chatsLowercase => 'разговори';

  @override
  String get dataLowercase => 'податоци';

  @override
  String get fallNotificationTitle => 'Ауч';

  @override
  String get fallNotificationBody => 'Дали паднавте?';

  @override
  String get importantConversationTitle => 'Важен Разговор';

  @override
  String get importantConversationBody =>
      'Штотуку имавте важен разговор. Допрете за да го споделите резимеот со други.';

  @override
  String get templateName => 'Име на Шаблон';

  @override
  String get templateNameHint => 'нпр., Извлекувач на задачи од состанок';

  @override
  String get nameMustBeAtLeast3Characters => 'Името мора да содржи најмалку 3 карактери';

  @override
  String get conversationPromptHint => 'нпр., Извлечи задачи, донесени одлуки и клучни заклучоци од дадениот разговор.';

  @override
  String get pleaseEnterAppPrompt => 'Ве молиме внесете промпт за вашата апликација';

  @override
  String get promptMustBeAtLeast10Characters => 'Промптот мора да содржи најмалку 10 карактери';

  @override
  String get anyoneCanDiscoverTemplate => 'Секој може да го откае вашиот шаблон';

  @override
  String get onlyYouCanUseTemplate => 'Само вие можете да го користите овој шаблон';

  @override
  String get generatingDescription => 'Генерирање опис…';

  @override
  String get creatingAppIcon => 'Создавање икона на апликација…';

  @override
  String get installingApp => 'Инсталирање апликација…';

  @override
  String get appCreatedAndInstalled => 'Апликацијата е создадена и инсталирана!';

  @override
  String get appCreatedSuccessfully => 'Апликацијата е успешно создадена!';

  @override
  String get failedToCreateApp => 'Неуспешно создавање на апликација. Ве молиме обидете се повторно.';

  @override
  String get addAppSelectCoreCapability =>
      'Ве молиме одберете една повеќе основна способност за вашата апликација за да продолжите';

  @override
  String get addAppSelectPaymentPlan => 'Ве молиме одберете план за плаќање и внесете цена за вашата апликација';

  @override
  String get addAppSelectCapability => 'Ве молиме одберете најмалку една способност за вашата апликација';

  @override
  String get addAppSelectLogo => 'Ве молиме одберете лого за вашата апликација';

  @override
  String get addAppEnterChatPrompt => 'Ве молиме внесете промпт за разговор за вашата апликација';

  @override
  String get addAppEnterConversationPrompt => 'Ве молиме внесете промпт за разговор за вашата апликација';

  @override
  String get addAppSelectTriggerEvent => 'Ве молиме одберете настан за активирање за вашата апликација';

  @override
  String get addAppEnterWebhookUrl => 'Ве молиме внесете URL на вебхук за вашата апликација';

  @override
  String get addAppSelectCategory => 'Ве молиме одберете категорија за вашата апликација';

  @override
  String get addAppFillRequiredFields => 'Ве молиме пополнете ги сите задолжителни полиња правилно';

  @override
  String get addAppUpdatedSuccess => 'Апликацијата е успешно ажурирана 🚀';

  @override
  String get addAppUpdateFailed => 'Неуспешно ажурирање на апликација. Ве молиме обидете се подоцна';

  @override
  String get addAppSubmittedSuccess => 'Апликацијата е успешно поднесена 🚀';

  @override
  String addAppErrorOpeningFilePicker(String message) {
    return 'Грешка при отворање на избирач на датотеки: $message';
  }

  @override
  String addAppErrorSelectingImage(String error) {
    return 'Грешка при избирање на слика: $error';
  }

  @override
  String get addAppPhotosPermissionDenied =>
      'Дозвола за фотографии одбиена. Ве молиме дозволете пристап до фотографии за да одберете слика';

  @override
  String get addAppErrorSelectingImageRetry => 'Грешка при избирање на слика. Ве молиме обидете се повторно.';

  @override
  String addAppErrorSelectingThumbnail(String error) {
    return 'Грешка при избирање на минијатура: $error';
  }

  @override
  String get addAppErrorSelectingThumbnailRetry => 'Грешка при избирање на минијатура. Ве молиме обидете се повторно.';

  @override
  String get addAppCapabilityConflictWithPersona => 'Други способности не можат да бидат избрани со Persona';

  @override
  String get addAppPersonaConflictWithCapabilities => 'Persona не може да биде избрана со други способности';

  @override
  String get paymentFailedToFetchCountries => 'Неуспешно преземање на поддржани держави. Ве молиме обидете се подоцна.';

  @override
  String get paymentFailedToSetDefault =>
      'Неуспешна постава на стандарден метод за плаќање. Ве молиме обидете се подоцна.';

  @override
  String get paymentFailedToSavePaypal => 'Неуспешно зачување на детали за PayPal. Ве молиме обидете се подоцна.';

  @override
  String get paypalEmailHint => 'nik@example.com';

  @override
  String get paypalMeLinkHint => 'paypal.me/nik';

  @override
  String get paymentMethodStripe => 'Stripe';

  @override
  String get paymentMethodPayPal => 'PayPal';

  @override
  String get paymentStatusActive => 'Активно';

  @override
  String get paymentStatusConnected => 'Поврзано';

  @override
  String get paymentStatusNotConnected => 'Не е поврзано';

  @override
  String get paymentAppCost => 'Цена на Апликација';

  @override
  String get paymentEnterValidAmount => 'Ве молиме внесете валидна сума';

  @override
  String get paymentEnterAmountGreaterThanZero => 'Ве молиме внесете сума поголема од 0';

  @override
  String get paymentPlan => 'План за Плаќање';

  @override
  String get paymentNoneSelected => 'Ничего не е избрано';

  @override
  String get aiGenPleaseEnterDescription => 'Ве молиме внесете опис за вашата апликација';

  @override
  String get aiGenCreatingAppIcon => 'Создавање икона на апликација…';

  @override
  String aiGenErrorOccurredWithDetails(String message) {
    return 'Дошло до грешка: $message';
  }

  @override
  String get aiGenAppCreatedSuccessfully => 'Апликацијата е успешно создадена!';

  @override
  String get aiGenFailedToCreateApp => 'Неуспешно создавање на апликација';

  @override
  String get aiGenErrorWhileCreatingApp => 'Дошло до грешка при создавање на апликацијата';

  @override
  String get aiGenFailedToGenerateApp => 'Неуспешно генерирање на апликација. Ве молиме обидете се повторно.';

  @override
  String get aiGenFailedToRegenerateIcon => 'Неуспешна регенерирање на икона';

  @override
  String get aiGenPleaseGenerateAppFirst => 'Ве молиме прво генерирајте апликација';

  @override
  String get nextButton => 'Следно';

  @override
  String get connectOmiDevice => 'Поврзи Omi Уред';

  @override
  String planSwitchingDescriptionWithTitle(String title) {
    return 'Го сменувате вашиот Unlimited План на $title.';
  }

  @override
  String get planUpgradeScheduledMessage =>
      'Ажурирање закажано! Вашиот месечен план продолжува до крајот на вашиот билинг период, потоа автоматски се смена на годишен.';

  @override
  String get couldNotSchedulePlanChange => 'Не можеше да се закаже промена на план. Ве молиме обидете се повторно.';

  @override
  String get subscriptionReactivatedDefault =>
      'Вашата претплата е повторно активирана! Без наплата сега - ќе бидете наплатени на крајот на вашиот тековен период.';

  @override
  String get subscriptionSuccessfulCharged => 'Претплата успешна! Сте наплатени за новиот билинг период.';

  @override
  String get couldNotProcessSubscription => 'Не можеше да се обработи претплата. Ве молиме обидете се повторно.';

  @override
  String get couldNotLaunchUpgradePage =>
      'Не можеше да се лансира страница за ажурирање. Ве молиме обидете се повторно.';

  @override
  String get transcriptionJsonPlaceholder => 'Налепете вашата JSON конфигурација овде…';

  @override
  String get transcriptionSourceOmi => 'Omi';

  @override
  String get pricePlaceholder => '0.00';

  @override
  String importErrorOpeningFilePicker(String message) {
    return 'Грешка при отворање на избирач на датотеки: $message';
  }

  @override
  String importErrorGeneric(String error) {
    return 'Грешка: $error';
  }

  @override
  String get mergeConversationsSuccessTitle => 'Разговорите се Успешно Споени';

  @override
  String mergeConversationsSuccessBody(int count) {
    return '$count разговори се успешно споени';
  }

  @override
  String get actionItemReminderTitle => 'Omi Потсетник';

  @override
  String deviceDisconnectedTitle(String deviceName) {
    return '$deviceName Откачено';
  }

  @override
  String deviceDisconnectedBody(String deviceName) {
    return 'Ве молиме се поврзете повторно за да продолжите да го користите вашиот $deviceName.';
  }

  @override
  String get onboardingSignIn => 'Пријава';

  @override
  String get onboardingYourName => 'Вашето Име';

  @override
  String get onboardingLanguage => 'Јазик';

  @override
  String get onboardingPermissions => 'Дозволи';

  @override
  String get onboardingComplete => 'Завршено';

  @override
  String get onboardingWelcomeToOmi => 'Добредојде на Omi';

  @override
  String get onboardingTellUsAboutYourself => 'Кажи ни за себеси';

  @override
  String get onboardingYoureAllSet => 'Сите сте подготвени';

  @override
  String get searchTranscriptOrSummary => 'Пребарај транскрипт или резиме';

  @override
  String get appNotAvailable => 'Ој! Изгледа дека апликацијата што ја бараш не е достапна.';

  @override
  String get failedToConnectTodoist => 'Неуспешна поврзување со Todoist';

  @override
  String get failedToConnectAsana => 'Неуспешна поврзување со Asana';

  @override
  String get failedToConnectGoogleTasks => 'Неуспешна поврзување со Google Tasks';

  @override
  String get failedToConnectClickUp => 'Неуспешна поврзување со ClickUp';

  @override
  String failedToConnectServiceWithError(String serviceName, String error) {
    return 'Неуспешна поврзување со $serviceName: $error';
  }

  @override
  String get successfullyConnectedTodoist => 'Успешно поврзување со Todoist!';

  @override
  String get failedToConnectTodoistRetry => 'Неуспешна поврзување со Todoist. Ве молиме обидете се повторно.';

  @override
  String get successfullyConnectedAsana => 'Успешно поврзување со Asana!';

  @override
  String get failedToConnectAsanaRetry => 'Неуспешна поврзување со Asana. Ве молиме обидете се повторно.';

  @override
  String get successfullyConnectedGoogleTasks => 'Успешно поврзување со Google Tasks!';

  @override
  String get failedToConnectGoogleTasksRetry => 'Неуспешна поврзување со Google Tasks. Ве молиме обидете се повторно.';

  @override
  String get successfullyConnectedClickUp => 'Успешно поврзување со ClickUp!';

  @override
  String get failedToConnectClickUpRetry => 'Неуспешна поврзување со ClickUp. Ве молиме обидете се повторно.';

  @override
  String get successfullyConnectedNotion => 'Успешно поврзување со Notion!';

  @override
  String get failedToRefreshNotionStatus => 'Неуспешна освежување на статусот на поврзување со Notion.';

  @override
  String get successfullyConnectedGoogle => 'Успешно поврзување со Google!';

  @override
  String get failedToRefreshGoogleStatus => 'Неуспешна освежување на статусот на поврзување со Google.';

  @override
  String get successfullyConnectedWhoop => 'Успешно поврзување со Whoop!';

  @override
  String get failedToRefreshWhoopStatus => 'Неуспешна освежување на статусот на поврзување со Whoop.';

  @override
  String get successfullyConnectedGitHub => 'Успешно поврзување со GitHub!';

  @override
  String get failedToRefreshGitHubStatus => 'Неуспешна освежување на статусот на поврзување со GitHub.';

  @override
  String get authFailedToSignInWithGoogle => 'Неуспешна пријава со Google, ве молиме обидете се повторно.';

  @override
  String get authenticationFailed => 'Пријавата неуспешна. Ве молиме обидете се повторно.';

  @override
  String get authFailedToSignInWithApple => 'Неуспешна пријава со Apple, ве молиме обидете се повторно.';

  @override
  String get authAppleSignInFailedUseGoogle =>
      'Најавувањето со Apple не успеа. Обидете се повторно или продолжете со Google.';

  @override
  String get authFailedToRetrieveToken => 'Неуспешно преземање на firebase жетон, ве молиме обидете се повторно.';

  @override
  String get authUnexpectedErrorFirebase =>
      'Неочекувана грешка при пријава, Firebase грешка, ве молиме обидете се повторно.';

  @override
  String get authUnexpectedError => 'Неочекувана грешка при пријава, ве молиме обидете се повторно';

  @override
  String get accountSignInMethods => 'Начини на најавување';

  @override
  String get accountAddSignInMethod => 'Додај начин на најавување';

  @override
  String get accountAddSignInMethodDetails =>
      'Додај начин за најавување на оваа сметка на Omi. Твојот план, снимките и интеграциите остануваат на оваа сметка.';

  @override
  String get accountSignInConflictTitle => 'Ова најавување е поврзано со друга сметка';

  @override
  String get accountSignInConflictDetails =>
      'Сè уште си најавен на оваа сметка. Секоја сметка на Omi ги задржува својот план, снимките и интеграциите.';

  @override
  String get accountSignInMethodAdded => 'Начинот на најавување е додаден';

  @override
  String get authFailedToLinkGoogle => 'Неуспешно поврзување со Google, ве молиме обидете се повторно.';

  @override
  String get authFailedToLinkApple => 'Неуспешно поврзување со Apple, ве молиме обидете се повторно.';

  @override
  String get onboardingBluetoothRequired => 'Дозволата за Bluetooth е потребна за поврзување со вашиот уред.';

  @override
  String get onboardingBluetoothDeniedSystemPrefs =>
      'Дозволата за Bluetooth е одбиена. Ве молиме дозволете дозвола во Системски Преференции.';

  @override
  String onboardingBluetoothStatusCheckPrefs(String status) {
    return 'Статус на дозвола за Bluetooth: $status. Ве молиме проверете Системски Преференции.';
  }

  @override
  String onboardingFailedCheckBluetooth(String error) {
    return 'Неуспешна проверка на дозвола за Bluetooth: $error';
  }

  @override
  String get onboardingNotificationDeniedSystemPrefs =>
      'Дозволата за Известување е одбиена. Ве молиме дозволете дозвола во Системски Преференции.';

  @override
  String get onboardingNotificationDeniedNotifications =>
      'Дозволата за Известување е одбиена. Ве молиме дозволете дозвола во Системски Преференции > Известувања.';

  @override
  String onboardingNotificationStatusCheckPrefs(String status) {
    return 'Статус на дозвола за Известување: $status. Ве молиме проверете Системски Преференции.';
  }

  @override
  String onboardingFailedCheckNotification(String error) {
    return 'Неуспешна проверка на дозвола за Известување: $error';
  }

  @override
  String get onboardingLocationGrantInSettings =>
      'Ве молиме дозволете дозвола за локација во Поставки > Приватност и Безбедност > Услуги на Локација';

  @override
  String get onboardingMicrophoneRequired => 'Дозволата за Микрофон е потребна за снимање.';

  @override
  String get onboardingMicrophoneDenied =>
      'Дозволата за Микрофон е одбиена. Ве молиме дозволете дозвола во Системски Преференции > Приватност и Безбедност > Микрофон.';

  @override
  String onboardingMicrophoneStatusCheckPrefs(String status) {
    return 'Статус на дозвола за Микрофон: $status. Ве молиме проверете Системски Преференции.';
  }

  @override
  String onboardingFailedCheckMicrophone(String error) {
    return 'Неуспешна проверка на дозвола за Микрофон: $error';
  }

  @override
  String get onboardingScreenCaptureRequired =>
      'Дозволата за Снимање на Екран е потребна за снимање на системски аудио.';

  @override
  String get onboardingScreenCaptureDenied =>
      'Дозволата за Снимање на Екран е одбиена. Ве молиме дозволете дозвола во Системски Преференции > Приватност и Безбедност > Снимање на Екран.';

  @override
  String onboardingScreenCaptureStatusCheckPrefs(String status) {
    return 'Статус на дозвола за Снимање на Екран: $status. Ве молиме проверете Системски Преференции.';
  }

  @override
  String onboardingFailedCheckScreenCapture(String error) {
    return 'Неуспешна проверка на дозвола за Снимање на Екран: $error';
  }

  @override
  String get onboardingAccessibilityRequired =>
      'Дозволата за Пристапност е потребна за детектирање на состаноци во прелистувачот.';

  @override
  String onboardingAccessibilityStatusCheckPrefs(String status) {
    return 'Статус на дозвола за Пристапност: $status. Ве молиме проверете Системски Преференции.';
  }

  @override
  String onboardingFailedCheckAccessibility(String error) {
    return 'Неуспешна проверка на дозвола за Пристапност: $error';
  }

  @override
  String get msgCameraNotAvailable => 'Снимање со камера не е достапно на оваа платформа';

  @override
  String get msgCameraPermissionDenied => 'Дозволата за Камера е одбиена. Ве молиме дозволете пристап до камера';

  @override
  String msgCameraAccessError(String error) {
    return 'Грешка при пристап до камера: $error';
  }

  @override
  String get msgPhotoError => 'Грешка при фотографирање. Ве молиме обидете се повторно.';

  @override
  String get msgMaxImagesLimit => 'Можете да одберете до 4 слики';

  @override
  String msgFilePickerError(String error) {
    return 'Грешка при отворање на избирач на датотеки: $error';
  }

  @override
  String msgSelectImagesError(String error) {
    return 'Грешка при избирање на слики: $error';
  }

  @override
  String get msgPhotosPermissionDenied =>
      'Дозволата за Фотографии е одбиена. Ве молиме дозволете пристап до фотографии за да одберете слики';

  @override
  String get msgSelectImagesGenericError => 'Грешка при избирање на слики. Ве молиме обидете се повторно.';

  @override
  String get msgMaxFilesLimit => 'Можете да одберете до 4 датотеки';

  @override
  String msgSelectFilesError(String error) {
    return 'Грешка при избирање на датотеки: $error';
  }

  @override
  String get msgSelectFilesGenericError => 'Грешка при избирање на датотеки. Ве молиме обидете се повторно.';

  @override
  String get msgUploadFileFailed => 'Неуспешна подигање на датотека, ве молиме обидете се подоцна';

  @override
  String get msgReadingMemories => 'Читање на вашите спомени…';

  @override
  String get msgLearningMemories => 'Учење од вашите спомени…';

  @override
  String get msgUploadAttachedFileFailed => 'Неуспешна подигање на приложената датотека.';

  @override
  String captureRecordingError(String error) {
    return 'Дошло до грешка durante снимањето: $error';
  }

  @override
  String captureRecordingStoppedDisplayIssue(String reason) {
    return 'Снимањето е застанато: $reason. Можеби ќе треба да ги повеќе поврзете надворешните дисплеи или да го почнете повторно снимањето.';
  }

  @override
  String get captureMicrophonePermissionRequired => 'Дозвола за микрофон потребна';

  @override
  String get captureMicrophonePermissionInSystemPreferences => 'Дозволете дозвола за микрофон во Системски Преференции';

  @override
  String get captureScreenRecordingPermissionRequired => 'Дозвола за снимање на екран потребна';

  @override
  String get captureDisplayDetectionFailed => 'Детектирање на екран неуспешно. Снимањето е застанато.';

  @override
  String get devModeInvalidAudioBytesWebhookUrl => 'Невалиден URL на вебхук за аудио бајтови';

  @override
  String get devModeInvalidRealtimeTranscriptWebhookUrl => 'Невалиден URL на вебхук за приливно-времече транскрипт';

  @override
  String get devModeInvalidConversationCreatedWebhookUrl => 'Невалиден URL на вебхук за создадена разговор';

  @override
  String get devModeInvalidDaySummaryWebhookUrl => 'Невалиден URL на вебхук за резиме на ден';

  @override
  String get devModeSettingsSaved => 'Поставките се зачувани!';

  @override
  String get voiceFailedToTranscribe => 'Неуспешна транскрипција на аудио';

  @override
  String get pdfTranscriptExport => 'Извоз на Транскрипт';

  @override
  String get pdfConversationExport => 'Извоз на Разговор';

  @override
  String pdfTitleLabel(String title) {
    return 'Наслов: $title';
  }

  @override
  String get conversationNewIndicator => 'Ново';

  @override
  String conversationPhotosCount(int count) {
    return '$count фотографии';
  }

  @override
  String get mergingStatus => 'Спојување…';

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
    return '$count мин';
  }

  @override
  String timeMinsPlural(int count) {
    return '$count мин';
  }

  @override
  String timeMinsAndSecs(int mins, int secs) {
    return '$mins мин $secs сек';
  }

  @override
  String timeHourSingular(int count) {
    return '$count час';
  }

  @override
  String timeHoursPlural(int count) {
    return '$count часа';
  }

  @override
  String timeHoursAndMins(int hours, int mins) {
    return '$hours часа $mins мин';
  }

  @override
  String timeDaySingular(int count) {
    return '$count ден';
  }

  @override
  String timeDaysPlural(int count) {
    return '$count денови';
  }

  @override
  String timeDaysAndHours(int days, int hours) {
    return '$days денови $hours часа';
  }

  @override
  String timeCompactSecs(int count) {
    return '$countс';
  }

  @override
  String timeCompactMins(int count) {
    return '$countм';
  }

  @override
  String timeCompactMinsAndSecs(int mins, int secs) {
    return '$minsм $secsс';
  }

  @override
  String timeCompactHours(int count) {
    return '$countч';
  }

  @override
  String timeCompactHoursAndMins(int hours, int mins) {
    return '$hoursч $minsм';
  }

  @override
  String get moveToFolder => 'Премести во Папка';

  @override
  String get noFoldersAvailable => 'Нема достапни папки';

  @override
  String get newFolder => 'Нова Папка';

  @override
  String get color => 'Боја';

  @override
  String get waitingForDevice => 'Чекање на уред…';

  @override
  String get saySomething => 'Кажи нешто…';

  @override
  String get initialisingSystemAudio => 'Иницијализирање на Системски Аудио';

  @override
  String get stopRecording => 'Стоп Снимање';

  @override
  String get continueRecording => 'Продолжи Снимање';

  @override
  String get initialisingRecorder => 'Иницијализирање на Снимач';

  @override
  String get pauseRecording => 'Пауза Снимање';

  @override
  String get resumeRecording => 'Продолжи Снимање';

  @override
  String get noDailyRecapsYet => 'Нема дневни резимеа сѐ пока';

  @override
  String get dailyRecapsDescription => 'Вашите дневни резимеа ќе се појават овде кога ќе бидат генерирани';

  @override
  String largeTimeGapDetected(String gap) {
    return 'Голем временски јаз детектиран ($gap)';
  }

  @override
  String largeTimeGapsDetected(String gaps) {
    return 'Големи временски јазови детектирани ($gaps)';
  }

  @override
  String get appleHealthNotAvailable => 'Apple Health не е достапно на овој уред';

  @override
  String get downloadAudio => 'Преземи Аудио';

  @override
  String get audioDownloadSuccess => 'Аудио е успешно преземен';

  @override
  String get audioDownloadFailed => 'Неуспешно преземање на аудио';

  @override
  String get downloadingAudio => 'Преземање на аудио…';

  @override
  String get shareAudio => 'Сподели Аудио';

  @override
  String get preparingAudio => 'Подготовка на Аудио';

  @override
  String get gettingAudioFiles => 'Преземање на аудио датотеки…';

  @override
  String get downloadingAudioProgress => 'Преземање на Аудио';

  @override
  String get processingAudio => 'Обработка на Аудио';

  @override
  String get combiningAudioFiles => 'Комбинирање на аудио датотеки…';

  @override
  String get audioReady => 'Аудио Подготвено';

  @override
  String get openingShareSheet => 'Отворање на лист за споделување…';

  @override
  String get audioShareFailed => 'Спелување Неуспешно';

  @override
  String get dailyRecaps => 'Дневни Резимеа';

  @override
  String get removeFilter => 'Отстрани Филтер';

  @override
  String get categoryConversationAnalysis => 'Анализа на Разговор';

  @override
  String get categoryHealth => 'Здравје';

  @override
  String get categoryEducation => 'Образование';

  @override
  String get categoryCommunication => 'Комуникација';

  @override
  String get categoryEmotionalSupport => 'Емоционална Поддршка';

  @override
  String get categoryProductivity => 'Продуктивност';

  @override
  String get categoryEntertainment => 'Забава';

  @override
  String get categoryFinancial => 'Финансиско';

  @override
  String get categoryTravel => 'Патување';

  @override
  String get categorySafety => 'Безбедност';

  @override
  String get categoryShopping => 'Куповање';

  @override
  String get categorySocial => 'Социјално';

  @override
  String get categoryNews => 'Вести';

  @override
  String get categoryUtilities => 'Комунални Услуги';

  @override
  String get categoryOther => 'Друго';

  @override
  String get capabilityChat => 'Разговор';

  @override
  String get capabilityConversations => 'Разговори';

  @override
  String get capabilityExternalIntegration => 'Надворешна Интеграција';

  @override
  String get capabilityNotification => 'Известување';

  @override
  String get triggerAudioBytes => 'Аудио Бајтови';

  @override
  String get triggerConversationCreation => 'Создавање на Разговор';

  @override
  String get triggerTranscriptProcessed => 'Транскрипт Обработен';

  @override
  String get actionCreateConversations => 'Создади разговори';

  @override
  String get actionCreateMemories => 'Создади спомени';

  @override
  String get actionReadConversations => 'Читај разговори';

  @override
  String get actionReadMemories => 'Читај спомени';

  @override
  String get actionReadTasks => 'Читај задачи';

  @override
  String get scopeUserName => 'Име на Корисник';

  @override
  String get scopeUserFacts => 'Факти на Корисник';

  @override
  String get scopeUserConversations => 'Разговори на Корисник';

  @override
  String get scopeUserChat => 'Разговор на Корисник';

  @override
  String get capabilitySummary => 'Резиме';

  @override
  String get capabilityFeatured => 'Избраңо';

  @override
  String get capabilityTasks => 'Задачи';

  @override
  String get capabilityIntegrations => 'Интеграции';

  @override
  String get categoryProductivityLifestyle => 'Продуктивност и Начин на Живот';

  @override
  String get categorySocialEntertainment => 'Социјално и Забава';

  @override
  String get categoryProductivityTools => 'Продуктивност и Алатки';

  @override
  String get categoryPersonalWellness => 'Лично и начин на живот';

  @override
  String get rating => 'Оценка';

  @override
  String get categories => 'Категории';

  @override
  String get sortBy => 'Сортирај';

  @override
  String get highestRating => 'Највисока оценка';

  @override
  String get lowestRating => 'Најниска оценка';

  @override
  String get resetFilters => 'Исчисти филтери';

  @override
  String get applyFilters => 'Примени филтери';

  @override
  String get mostInstalls => 'Најмногу инсталирања';

  @override
  String get couldNotOpenUrl => 'Неможам да ја отворам врската. Пробај повторно.';

  @override
  String get newTask => 'Нова задача';

  @override
  String get viewAll => 'Преглед на сите';

  @override
  String get expand => 'Прошири';

  @override
  String get addTask => 'Додај задача';

  @override
  String get addMcpServer => 'Додај MCP сервер';

  @override
  String get connectExternalAiTools => 'Поврзи надворешни алатки за вештачка интелигенција';

  @override
  String get mcpServerUrl => 'MCP сервер URL';

  @override
  String mcpServerConnected(int count) {
    return '$count алатки успешно поврзани';
  }

  @override
  String get mcpSignInNeeded => 'За оваа врска е потребна нова најава.';

  @override
  String get mcpConnectionFailed => 'Неуспешна врска со MCP сервер';

  @override
  String get authorizingMcpServer => 'Овластување…';

  @override
  String get whereDidYouHearAboutOmi => 'Како ви се натипа Omi?';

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
  String get friendWordOfMouth => 'Пријател';

  @override
  String get otherSource => 'Друго';

  @override
  String get pleaseSpecify => 'Веќе специфицирај';

  @override
  String get event => 'Настан';

  @override
  String get coworker => 'Колега';

  @override
  String get linkedIn => 'LinkedIn';

  @override
  String get appStore => 'App Store';

  @override
  String get googleSearch => 'Google Search';

  @override
  String get audioPlaybackUnavailable => 'Аудио датотеката не е достапна за пуштање';

  @override
  String get audioPlaybackFailed => 'Неможам да го пуштам аудиото. Датотеката може да е оштетена или недостасува.';

  @override
  String get connectionGuide => 'Водич за поврзување';

  @override
  String get iveDoneThis => 'Веќе го направив ова';

  @override
  String get pairNewDevice => 'Спарај ново уред';

  @override
  String get dontSeeYourDevice => 'Не видиш го твојот уред?';

  @override
  String get reportAnIssue => 'Пријави проблем';

  @override
  String get pairingTitleOmi => 'Вклучи го Omi';

  @override
  String get pairingDescOmi =>
      'Притискајте го копчето додека Omi не завибрира. Црвеното светло значи дека е вклучен и подготвен за спарување.';

  @override
  String get pairingTitleOmiDevkit => 'Стави го Omi DevKit во режим на спарување';

  @override
  String get pairingDescOmiDevkit =>
      'Притисни го копчето еднаш за вклучување. LED ќе блика виолетово кога е во режим на спарување.';

  @override
  String get pairingTitleOmiGlass => 'Вклучи го Omi Glass';

  @override
  String get pairingDescOmiGlass => 'Вклучи го притиснувајќи го страничното копче 3 секунди.';

  @override
  String get pairingTitlePlaudNote => 'Стави го Plaud Note во режим на спарување';

  @override
  String get pairingDescPlaudNote =>
      'Притисни и држи го страничното копче 2 секунди. Црвениот LED ќе блика кога е спремен за спарување.';

  @override
  String get pairingTitleBee => 'Стави го Bee во режим на спарување';

  @override
  String get pairingDescBee =>
      'Притисни го копчето 5 пати последователно. Светлината ќе почне да блика синьо и зелено.';

  @override
  String get pairingTitleLimitless => 'Стави го Limitless во режим на спарување';

  @override
  String get pairingDescLimitless =>
      'Кога е видлива каква било светлина, притисни еднаш и потоа притисни и држи додека уредот не покаже розова светлина, потоа пушти.';

  @override
  String get pairingTitleFriendPendant => 'Стави го Friend Pendant во режим на спарување';

  @override
  String get pairingDescFriendPendant =>
      'Притисни го копчето на привескот за да го вклучиш. Автоматски ќе влезе во режим на спарување.';

  @override
  String get pairingTitleFieldy => 'Стави го Fieldy во режим на спарување';

  @override
  String get pairingDescFieldy => 'Притисни и држи го уредот додека светлината не се појави за да го вклучиш.';

  @override
  String get pairingTitleAppleWatch => 'Поврзи го Apple Watch';

  @override
  String get pairingDescAppleWatch =>
      'Инсталирај и отвори ја апликацијата Omi на твојот Apple Watch, потоа допри Поврзи во апликацијата.';

  @override
  String get pairingTitleNeoOne => 'Стави го Neo One во режим на спарување';

  @override
  String get pairingDescNeoOne =>
      'Притисни и држи го копчето за напајување додека LED не трепери. Уредот ќе биде достопен.';

  @override
  String get downloadingFromDevice => 'Преземање од уред';

  @override
  String get reconnectingToInternet => 'Повторна поврзување на интернет…';

  @override
  String uploadingToCloud(int current, int total) {
    return 'Ископување $current од $total';
  }

  @override
  String get processingOnServer => 'Обработка на сервер…';

  @override
  String processingOnServerProgress(int current, int total) {
    return 'Обработка… $current/$total сегменти';
  }

  @override
  String get processedStatus => 'Обработено';

  @override
  String get corruptedStatus => 'Оштетено';

  @override
  String nPending(int count) {
    return '$count во очекување';
  }

  @override
  String nProcessed(int count) {
    return '$count обработено';
  }

  @override
  String get synced => 'Синхронизирано';

  @override
  String get noPendingRecordings => 'Нема записи во очекување';

  @override
  String get noProcessedRecordings => 'Нема обработени записи сè уште';

  @override
  String get pending => 'Во очекување';

  @override
  String whatsNewInVersion(String version) {
    return 'Што е ново во $version';
  }

  @override
  String get addToYourTaskList => 'Додај на твоја листа на задачи?';

  @override
  String get failedToCreateShareLink => 'Неуспешно создавање врска за споделување';

  @override
  String get deleteGoal => 'Избриши цел';

  @override
  String get deviceUpToDate => 'Твојот уред е ажуриран';

  @override
  String get wifiConfiguration => 'WiFi конфигурација';

  @override
  String get wifiConfigurationSubtitle =>
      'Внеси ги твоите WiFi верификации за да дозволиш уредот да ја преземе фирмверот.';

  @override
  String get networkNameSsid => 'Назив на мрежа (SSID)';

  @override
  String get enterWifiNetworkName => 'Внеси назив на WiFi мрежа';

  @override
  String get enterWifiPassword => 'Внеси WiFi лозинка';

  @override
  String get appIconLabel => 'Икона на апликација';

  @override
  String get onboardingWhatIKnowAboutYouTitle => 'Ево што знам за тебе';

  @override
  String get onboardingWhatIKnowAboutYouDescription => 'Оваа карта се ажурира додека Omi учи од твоите разговори.';

  @override
  String get apiEnvironment => 'API окружување';

  @override
  String get production => 'Производство';

  @override
  String get staging => 'Фаза на тестирање';

  @override
  String get switchRequiresRestart => 'Менување бара рестартање на апликацијата';

  @override
  String get switchApiConfirmTitle => 'Смени API окружување';

  @override
  String switchApiConfirmBody(String environment) {
    return 'Смени во $environment? Мораш да ја затвориш и повторно да ја отвориш апликацијата за промените да влезат во сила.';
  }

  @override
  String get switchAndRestart => 'Смени';

  @override
  String get stagingDisclaimer =>
      'Фаза на тестирање може да биде со грешки, нестабилна и податоците може да се изгубат. Користи само за тестирање.';

  @override
  String get apiEnvSavedRestartRequired => 'Сачувано. Затвори и повторно отвори ја апликацијата да применя.';

  @override
  String get shared => 'Споделено';

  @override
  String get onlyYouCanSeeConversation => 'Само ти можеш да видиш овој разговор';

  @override
  String get anyoneWithLinkCanView => 'Секој со врска може да види';

  @override
  String get tasksCleanTodayTitle => 'Избриши ги денешните задачи?';

  @override
  String get tasksCleanTodayMessage => 'Ќе ги избрише само рокови';

  @override
  String get tasksOverdue => 'Закаснело';

  @override
  String get phoneCallsWithOmi => 'Телефонски разговори со Omi';

  @override
  String get phoneCallsSubtitle => 'Направи повици со транскрипција во реално време';

  @override
  String get phoneSetupStep1Title => 'Потврди го твојот телефонски број';

  @override
  String get phoneSetupStep1Subtitle => 'Ќе те повикаме за да потврдиме дека е твој';

  @override
  String get phoneSetupStep2Title => 'Внеси верификачки код';

  @override
  String get phoneSetupStep2Subtitle => 'Кратък код што ќе го напишеш на повикот';

  @override
  String get phoneSetupStep3Title => 'Почни да повикуваш ги твоите контакти';

  @override
  String get phoneSetupStep3Subtitle => 'Со вградена транскрипција во реално време';

  @override
  String get phoneGetStarted => 'Почни';

  @override
  String get callRecordingConsentDisclaimer => 'Снимање на повици може да бара согласност во твојата јурисдикција';

  @override
  String get enterYourNumber => 'Внеси го твојот број';

  @override
  String get phoneNumberCallerIdHint => 'Откако ќе се потврди, ова станува твој ID на повик';

  @override
  String get phoneNumberHint => 'Телефонски број';

  @override
  String get failedToStartVerification => 'Неуспешно стартување на верификација';

  @override
  String get phoneContinue => 'Продолжи';

  @override
  String get verifyYourNumber => 'Потврди го твојот број';

  @override
  String get answerTheCallFrom => 'Одговори на повикот од';

  @override
  String get onTheCallEnterThisCode => 'На повикот, внеси го овој код';

  @override
  String get followTheVoiceInstructions => 'Следи ги гласовните инструкции';

  @override
  String get statusCalling => 'Се повикува…';

  @override
  String get statusCallInProgress => 'Повик во тек';

  @override
  String get statusVerifiedLabel => 'Потврдено';

  @override
  String get statusCallMissed => 'Пропуштен повик';

  @override
  String get statusTimedOut => 'Истекло време';

  @override
  String get phoneTryAgain => 'Пробај повторно';

  @override
  String get phonePageTitle => 'Телефон';

  @override
  String get phoneContactsTab => 'Контакти';

  @override
  String get phoneKeypadTab => 'Табела со броеви';

  @override
  String get grantContactsAccess => 'Дозволи пристап до твоите контакти';

  @override
  String get phoneAllow => 'Дозволи';

  @override
  String get phoneSearchHint => 'Пребарај';

  @override
  String get phoneNoContactsFound => 'Нема пронајдени контакти';

  @override
  String get phoneEnterNumber => 'Внеси број';

  @override
  String get failedToStartCall => 'Неуспешно стартување на повик';

  @override
  String get callStateConnecting => 'Се поврзува…';

  @override
  String get callStateRinging => 'Се звони…';

  @override
  String get callStateEnded => 'Повик завршен';

  @override
  String get callStateFailed => 'Повик неуспешен';

  @override
  String get transcriptPlaceholder => 'Транскрипцијата ќе се појави овде…';

  @override
  String get phoneUnmute => 'Вклучи звук';

  @override
  String get phoneMute => 'Исклучи звук';

  @override
  String get phoneSpeaker => 'Глас';

  @override
  String get phoneEndCall => 'Завршена';

  @override
  String get phoneCallSettingsTitle => 'Поставки за телефонски разговор';

  @override
  String get showPhoneCallButtonTitle => 'Прикажи копче за повик';

  @override
  String get showPhoneCallButtonDesc => 'Прикажи копче за телефонски повик на почетниот екран';

  @override
  String get yourVerifiedNumbers => 'Твоите потврдени броеви';

  @override
  String get verifiedNumbersDescription => 'Кога ќе повикаш некој, тие ќе видат овој број на нивниот телефон';

  @override
  String get noVerifiedNumbers => 'Нема потврдени броеви';

  @override
  String deletePhoneNumberConfirm(String phoneNumber) {
    return 'Избриши $phoneNumber?';
  }

  @override
  String get deletePhoneNumberWarning => 'Мораш повторно да верификуваш за да направиш повици';

  @override
  String get phoneDeleteButton => 'Избриши';

  @override
  String verifiedMinutesAgo(int minutes) {
    return 'Потврдено ${minutes}m поради';
  }

  @override
  String verifiedHoursAgo(int hours) {
    return 'Потврдено ${hours}h поради';
  }

  @override
  String verifiedDaysAgo(int days) {
    return 'Потврдено ${days}d поради';
  }

  @override
  String verifiedOnDate(String date) {
    return 'Потврдено на $date';
  }

  @override
  String get verifiedFallback => 'Потврдено';

  @override
  String get callAlreadyInProgress => 'Веќе е во тек повик';

  @override
  String get failedToGetCallToken => 'Неуспешно добивање на жетон за повик. Прво потврди го твојот телефонски број.';

  @override
  String get failedToInitializeCallService => 'Неуспешна иницијализација на услуга за повици';

  @override
  String get speakerLabelYou => 'Ти';

  @override
  String get speakerLabelUnknown => 'Непознато';

  @override
  String get showDailyScoreOnHomepage => 'Прикажи дневна оценка на почетната страница';

  @override
  String get showTasksOnHomepage => 'Прикажи задачи на почетната страница';

  @override
  String get phoneCallsUnlimitedOnly => 'Телефонски разговори преку Omi';

  @override
  String get phoneCallsUpsellSubtitle =>
      'Направи повици преку Omi и добиј транскрипција во реално време, автоматски резимеја и многу повеќе. Достапно исклучиво за претплатници на Unlimited план.';

  @override
  String get phoneCallsUpsellFeature1 => 'Транскрипција во реално време на секој повик';

  @override
  String get phoneCallsUpsellFeature2 => 'Автоматски резимеја на повици и задачи';

  @override
  String get phoneCallsUpsellFeature3 => 'Примачите го видат твојот вистински број, а не случаен';

  @override
  String get phoneCallsUpgradeButton => 'Надгради на Unlimited';

  @override
  String get phoneCallsMaybeLater => 'Можеби подоцна';

  @override
  String get deleteSynced => 'Избриши синхронизирано';

  @override
  String get deletePending => 'Избриши во очекување';

  @override
  String get deleteAll => 'Избриши сите';

  @override
  String nFiles(int count) {
    return '$count записи';
  }

  @override
  String get manageStorage => 'Управување со складирање';

  @override
  String get phoneKeypad => 'Табела со броеви';

  @override
  String get phoneHideKeypad => 'Скрии ја табелата со броеви';

  @override
  String get fairUsePolicy => 'Правично користење';

  @override
  String get fairUseLoadError => 'Неможам да го учитам статусот на правично користење. Пробај повторно.';

  @override
  String get fairUseStatusNormal => 'Твојата употреба е во нормални граници.';

  @override
  String get fairUseStageNormal => 'Нормално';

  @override
  String get fairUseStageWarning => 'Предупредување';

  @override
  String get fairUseStageThrottle => 'Ограничено';

  @override
  String get fairUseStageRestrict => 'Забранено';

  @override
  String get fairUseSpeechUsage => 'Употреба на говор';

  @override
  String get fairUseToday => 'Денес';

  @override
  String get fairUse3Day => '3-дневен намотување';

  @override
  String get fairUseWeekly => 'Неделна намотување';

  @override
  String get fairUseAboutTitle => 'За правично користење';

  @override
  String get fairUseAboutBody =>
      'Omi е дизајниран за лични разговори, состаноци и живи интеракции. Употребата се мери според времето на зборување, а не според времето на поврзување. Ако вашата употреба е далеку над нормалната лична употреба, прво ќе добиете предупредување. Континуираната интензивна употреба може да ја забави или ограничи транскрипцијата.';

  @override
  String fairUseCaseRefCopied(String caseRef) {
    return '$caseRef копирано';
  }

  @override
  String get fairUseDailyTranscription => 'Дневна транскрипција';

  @override
  String fairUseBudgetUsed(String used, String limit) {
    return '${used}m / ${limit}m';
  }

  @override
  String get fairUseBudgetExhausted => 'Дневна граница на транскрипција достигната';

  @override
  String fairUseBudgetResetsAt(String time) {
    return 'Рестартирање $time';
  }

  @override
  String get transcriptionPaused => 'Снимање, повторна поврзување';

  @override
  String get transcriptionPausedReconnecting => 'Сè уште снима — повторна поврзување на транскрипција…';

  @override
  String fairUseBannerStatus(String status) {
    return 'Правично користење: $status';
  }

  @override
  String get improveConnectionTitle => 'Подобри врска';

  @override
  String get improveConnectionContent =>
      'Подобривме како Omi останува поврзана со твојот уред. За да го активираш ова, молиме оди на страницата Device Info, допри \"Откачи уред\" и потоа спарај го твојот уред повторно.';

  @override
  String get improveConnectionAction => 'Разбирам';

  @override
  String clockSkewWarning(int minutes) {
    return 'Часовникот на твојот уред е оделен за ~$minutes мин. Проверка на твоите поставки за датум и време.';
  }

  @override
  String get omisStorage => 'Складирање на Omi';

  @override
  String get phoneStorage => 'Складирање на телефон';

  @override
  String get cloudStorage => 'Облачно складирање';

  @override
  String get howSyncingWorks => 'Како функционира синхронизирањето';

  @override
  String get noSyncedRecordings => 'Нема синхронизирани записи сё уште';

  @override
  String get recordingsSyncAutomatically => 'Записите се синхронизираат автоматски — нема потреба за дејствување.';

  @override
  String get filesDownloadedUploadedNextTime => 'Датотеки веќе преземени ќе бидат ископани следниот пат.';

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
  String get tapToView => 'Допри за преглед';

  @override
  String get syncFailed => 'Синхронизирање неуспешно';

  @override
  String get keepSyncing => 'Продолжи синхронизирање';

  @override
  String get cancelSyncQuestion => 'Откажи синхронизирање?';

  @override
  String get phoneStorageDesc =>
      'Кога Omi се повторно поврзе, записите се автоматски пренесуваат на твојот телефон како привремена облас за ископување пред ископување.';

  @override
  String get cloudStorageDesc =>
      'Откако ќе ги ископаш, твоите записи се обработуваат и транскрибираат. Разговорите ќе бидат достапни во минута.';

  @override
  String get tipKeepPhoneNearby => 'Задржи го телефонот во близина за побрзо синхронизирање';

  @override
  String get tipStableInternet => 'Стабилна интернет брзина го забрзува облачното ископување';

  @override
  String get tipAutoSync => 'Записите се синхронизираат автоматски';

  @override
  String get storageSection => 'Складирање';

  @override
  String get permissions => 'Дозволи';

  @override
  String get permissionEnabled => 'Дозволено';

  @override
  String get permissionEnable => 'Дозволи';

  @override
  String get permissionsPageDescription =>
      'Omi ги користи овие за да се поврзе со вашиот уред, да снима звук, да работи во заднина, да испраќа потсетници и да забележува каде се случиле разговорите.';

  @override
  String get permissionsRequiredDescription =>
      'Omi има потреба од неколку дозволи за правилна работа. Молиме дозволи им да продолжи.';

  @override
  String get permissionsSetupTitle => 'Добиј најдобро искуство';

  @override
  String get permissionsChangeAnytime => 'Можеш да ги смениш овие било кога во Поставки > Дозволи';

  @override
  String get location => 'Локација';

  @override
  String get microphone => 'Микрофон';

  @override
  String get whyAreYouCanceling => 'Зошто го отказуваш?';

  @override
  String get cancelReasonSubtitle => 'Можеш ли да ни кажеш зошто го напушташ?';

  @override
  String get cancelReasonTooExpensive => 'Прескупо';

  @override
  String get cancelReasonNotUsing => 'Не го користам доволно';

  @override
  String get cancelReasonMissingFeatures => 'Недостасуваат функции';

  @override
  String get cancelReasonAudioQuality => 'Квалитет на звук/транскрипција';

  @override
  String get cancelReasonBatteryDrain => 'Загрижености за исцрнување на батерија';

  @override
  String get cancelReasonFoundAlternative => 'Нашол нова алтернатива';

  @override
  String get cancelReasonOther => 'Друго';

  @override
  String get tellUsMore => 'Кажи нам повеќе (опционално)';

  @override
  String get cancelReasonDetailHint => 'Го ценимеме секоја повратна информација…';

  @override
  String get justAMoment => 'Чекај малку, молиме';

  @override
  String get cancelConsequencesSubtitle =>
      'Силно препорачуваме да ги истражиш твоите останатите опции наместо откажување.';

  @override
  String cancelBillingPeriodInfo(String date) {
    return 'Твојот план останува активен до $date. После тоа, ќе биш преместен на бесплатната верзија со ограничени функции.';
  }

  @override
  String cancelTrialNotice(String date) {
    return 'Вашиот бесплатен пробен период трае до $date. Дотогаш не плаќате ништо.';
  }

  @override
  String get keepMyTrial => 'Задржи го пробниот период';

  @override
  String get ifYouCancel => 'Доколку го отказеш:';

  @override
  String get cancelConsequenceNoAccess =>
      'Транскрипцијата во облак е ограничена на месечните часови од бесплатниот план.';

  @override
  String get cancelConsequenceBattery =>
      'По бесплатните часови во облак, можете да транскрибирате на поддржан телефон.';

  @override
  String get cancelConsequenceSpeakers => 'Не може да препознае други луѓе по гласот.';

  @override
  String get confirmAndCancel => 'Потврди и откажи';

  @override
  String get cancelConsequencePhoneCalls => 'Нема транскрипција на телефонски разговори во реално време';

  @override
  String get feedbackTitleTooExpensive => 'Каква цена би ти одговорила?';

  @override
  String get feedbackTitleMissingFeatures => 'Кои функции ти недостасуваат?';

  @override
  String get feedbackTitleAudioQuality => 'Кои проблеми имаше?';

  @override
  String get feedbackTitleBatteryDrain => 'Кажи ни за проблемите со батеријата';

  @override
  String get feedbackTitleFoundAlternative => 'На што се пребрзуваш?';

  @override
  String get feedbackTitleNotUsing => 'Што би те довело да користиш повеќе Omi?';

  @override
  String get feedbackSubtitleTooExpensive => 'Твојата повратна информација ни помага да најдеме вистина рамнотежа.';

  @override
  String get feedbackSubtitleMissingFeatures => 'Сé време градиме — ова ни помага да пристапиме.';

  @override
  String get feedbackSubtitleAudioQuality => 'Би сакале да разумеме што отиде наопако.';

  @override
  String get feedbackSubtitleBatteryDrain => 'Ово помага на нашиот хардверски тим да побољшава.';

  @override
  String get feedbackSubtitleFoundAlternative => 'Би сакале да научиме што те привлече.';

  @override
  String get feedbackSubtitleNotUsing => 'Сакаме да го направиме Omi полезен за тебе.';

  @override
  String get deviceDiagnostics => 'Дијагностика на уред';

  @override
  String get signalStrength => 'Јачина на сигнал';

  @override
  String get connectionUptime => 'Време на активност';

  @override
  String get reconnections => 'Повторни поврзувања';

  @override
  String get disconnectHistory => 'Историја на разединување';

  @override
  String get noDisconnectsRecorded => 'Нема запишани разединувања';

  @override
  String get diagnostics => 'Дијагностика';

  @override
  String get waitingForData => 'Чекање на податоци…';

  @override
  String get liveRssiOverTime => 'Жива RSSI временски тек';

  @override
  String get noRssiDataYet => 'Нема RSSI податоци сё уште';

  @override
  String get collectingData => 'Собирање податоци…';

  @override
  String get cleanDisconnect => 'Чисто разединување';

  @override
  String get connectionTimeout => 'Истекло време на врска';

  @override
  String get remoteDeviceTerminated => 'Далечинскиот уред е прекинат';

  @override
  String get pairedToAnotherPhone => 'Спарено со друг телефон';

  @override
  String get linkKeyMismatch => 'Неусклад на клучот на врска';

  @override
  String get connectionFailed => 'Врска неуспешна';

  @override
  String get appClosed => 'Апликацијата е затворена';

  @override
  String get manualDisconnect => 'Рачно разединување';

  @override
  String lastNEvents(int count) {
    return 'Последни $count настани';
  }

  @override
  String get signal => 'Сигнал';

  @override
  String get battery => 'Батерија';

  @override
  String get excellent => 'Одличен';

  @override
  String get good => 'Добар';

  @override
  String get fair => 'Одличен';

  @override
  String get weak => 'Слаб';

  @override
  String gattError(String code) {
    return 'GATT грешка ($code)';
  }

  @override
  String get batteryHistory => 'Батерија';

  @override
  String get noBatteryDataYet => 'Сè уште нема податоци за батеријата';

  @override
  String get day => 'Ден';

  @override
  String get week => 'Седмица';

  @override
  String get rollbackToStableFirmware => 'Врати се на стабилен фирмвер';

  @override
  String get rollbackConfirmTitle => 'Враќање на фирмвер?';

  @override
  String rollbackConfirmMessage(String version) {
    return 'Ова ќе ја замени твојата тековна фирмвер со најновата стабилна верзија ($version). Твојот уред ќе се рестартира после ажурирањето.';
  }

  @override
  String get stableFirmware => 'Стабилен фирмвер';

  @override
  String get fetchingStableFirmware => 'Преземање на најновиот стабилен фирмвер…';

  @override
  String get noStableFirmwareFound => 'Неможам да најде стабилна верзија на фирмвер за твојот уред.';

  @override
  String get installStableFirmware => 'Инсталирај стабилен фирмвер';

  @override
  String get alreadyOnStableFirmware => 'Веќе си на најновата стабилна верзија.';

  @override
  String audioSavedLocally(String duration) {
    return '$duration звук сачуван локално';
  }

  @override
  String uploadingAudioForTranscription(String duration) {
    return 'Прикачување аудио со времетраење $duration за транскрипција…';
  }

  @override
  String audioUploadRetrying(String duration) {
    return 'Повторен обид за прикачување… аудио со времетраење $duration е зачувано на вашиот телефон';
  }

  @override
  String audioUploadFailedTapRetry(String duration) {
    return 'Прикачувањето не успеа — аудио со времетраење $duration е зачувано на вашиот телефон. Допрете за да се обидете повторно.';
  }

  @override
  String audioUploadFailedKeptLocal(String duration) {
    return 'Прикачувањето не успеа — аудио со времетраење $duration е зачувано на вашиот телефон.';
  }

  @override
  String get listeningTranscriptWillAppear => 'Слушам… овде ќе се појави транскрипт.';

  @override
  String get recordingOfflineTranscriptWillCatchUp =>
      'Снимање без мрежа — транскриптот ќе се ажурира кога повторно ќе бидете на мрежа.';

  @override
  String get transcriptionUnavailableRecordingSaved =>
      'Транскрипцијата не е достапна — снимањето продолжува и вашето аудио се зачувува.';

  @override
  String get captureNoAudioFromPendant => 'Нема звук од приврзокот';

  @override
  String get capturing => 'Снимање';

  @override
  String get capturingPhotos => 'Снимање фотографии';

  @override
  String get willSyncAutomatically => 'ќе се синхронизира автоматски';

  @override
  String get enableLocationTitle => 'Дозволи локација';

  @override
  String get enableLocationDescription => 'Дозвола за локација е потребна за пронаоѓање на близу Bluetooth уреди.';

  @override
  String get voiceRecordingFound => 'Запис пронајден';

  @override
  String get transcriptionConnecting => 'Поврзување на транскрипција…';

  @override
  String get transcriptionReconnecting => 'Повторна поврзување на транскрипција…';

  @override
  String get transcriptionUnavailable => 'Транскрипција недостапна';

  @override
  String get audioOutput => 'Звучен излез';

  @override
  String get firmwareWarningTitle => 'Важно: Прочитајте пред ажурирање';

  @override
  String get firmwareFormatWarning =>
      'Овој фирмвер ќе ја форматира SD картичката. Ве молиме осигурајте се дека сите офлајн податоци се синхронизирани пред надградба.\n\nАко видите трепкачко црвено светло по инсталирањето на оваа верзија, не грижете се. Едноставно поврзете го уредот со апликацијата и треба да стане сино. Црвеното светло значи дека часовникот на уредот сè уште не е синхронизиран.';

  @override
  String get continueAnyway => 'Продолжи';

  @override
  String get tasksClearCompleted => 'Исчисти завршени';

  @override
  String get tasksSelectAll => 'Избери сè';

  @override
  String tasksDeleteSelected(int count) {
    return 'Избриши $count задача(и)';
  }

  @override
  String get tasksMarkComplete => 'Означено како завршено';

  @override
  String get appleHealthManageNote =>
      'Omi пристапува до Apple Health преку HealthKit рамката на Apple. Пристапот можете да го повлечете во секое време во поставките на iOS.';

  @override
  String get appleHealthConnectCta => 'Поврзи со Apple Health';

  @override
  String get appleHealthDisconnectCta => 'Прекини врска со Apple Health';

  @override
  String get appleHealthConnectedBadge => 'Поврзано';

  @override
  String get appleHealthFeatureChatTitle => 'Разговарајте за своето здравје';

  @override
  String get appleHealthFeatureChatDesc => 'Прашајте го Omi за вашите чекори, сон, срцев ритам и тренинзи.';

  @override
  String get appleHealthFeatureReadOnlyTitle => 'Пристап само за читање';

  @override
  String get appleHealthFeatureReadOnlyDesc =>
      'Omi никогаш не запишува во Apple Health и не ги менува вашите податоци.';

  @override
  String get appleHealthFeatureSecureTitle => 'Безбедна синхронизација';

  @override
  String get appleHealthFeatureSecureDesc => 'Вашите Apple Health податоци приватно се синхронизираат со Omi сметката.';

  @override
  String get appleHealthDeniedTitle => 'Пристапот до Apple Health е одбиен';

  @override
  String get appleHealthDeniedBody =>
      'Omi нема дозвола да ги чита вашите Apple Health податоци. Овозможете го во iOS Поставки → Приватност и безбедност → Health → Omi.';

  @override
  String get deleteFlowReasonTitle => 'Зошто си одите?';

  @override
  String get deleteFlowReasonSubtitle => 'Вашите повратни информации ни помагаат да го подобриме Omi за сите.';

  @override
  String get deleteReasonPrivacy => 'Грижи за приватноста';

  @override
  String get deleteReasonNotUsing => 'Не го користам доволно често';

  @override
  String get deleteReasonMissingFeatures => 'Недостасуваат функции што ми се потребни';

  @override
  String get deleteReasonTechnicalIssues => 'Премногу технички проблеми';

  @override
  String get deleteReasonFoundAlternative => 'Користам нешто друго';

  @override
  String get deleteReasonTakingBreak => 'Само правам пауза';

  @override
  String get deleteReasonOther => 'Друго';

  @override
  String get deletePauseInsteadTitle => 'Да го паузирате Omi?';

  @override
  String get deletePauseInsteadSubtitle => 'Запрете со снимање и зачувајте сè. Вратете се кога било.';

  @override
  String get deletePauseRecordingLine => 'Снимањето ќе запре. Додека ве нема, нема да се снима ништо ново.';

  @override
  String get deletePauseKeepLine => 'Вашите спомени, разговори и апликации ќе останат токму такви какви што се.';

  @override
  String get deletePauseReturnLine =>
      'Ќе останете најавени. Продолжете со снимање кога било. Вашата претплата ќе остане непроменета.';

  @override
  String get pauseOmiButton => 'Паузирај го Omi';

  @override
  String get continueDeletingButton => 'Продолжи со бришењето';

  @override
  String get deleteFlowFeedbackTitle => 'Кажете ни повеќе';

  @override
  String get deleteFlowFeedbackSubtitle => 'Што би направило Omi да работи за вас?';

  @override
  String get deleteFlowFeedbackHint => 'Опционално — вашите мисли ни помагаат да изградиме подобар производ.';

  @override
  String get deleteFlowConfirmTitle => 'Да се избрише вашата сметка?';

  @override
  String get deleteFlowConfirmSubtitle => 'Ова не може да се врати, дури ни од поддршката.';

  @override
  String get deleteConsequenceSubscription => 'Секоја активна претплата ќе биде откажана.';

  @override
  String get deleteConsequenceNoRecovery => 'Вашата сметка не може да се обнови — ниту од поддршката.';

  @override
  String deletePendingRecordingsWarning(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Сè уште се обработуваат $count снимки. Ако избришете сега, ќе ги изгубите.',
      one: 'Сè уште се обработува 1 снимка. Ако избришете сега, ќе ја изгубите.',
    );
    return '$_temp0';
  }

  @override
  String deleteGracePeriodNotice(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: 'Најавете се повторно во рок од $days дена за да ја обновите сметката.',
      one: 'Најавете се повторно во рок од 1 ден за да ја обновите сметката.',
    );
    return '$_temp0';
  }

  @override
  String get deleteTypeToConfirm => 'Внесете DELETE за потврда';

  @override
  String get deleteConfirmationWord => 'DELETE';

  @override
  String get deleteAccountPermanently => 'Трајно избриши ја сметката';

  @override
  String get keepMyAccount => 'Задржи ја мојата сметка';

  @override
  String get deleteAccountFailed => 'Не успеавме да ја избришеме вашата сметка. Обидете се повторно.';

  @override
  String get planUpdate => 'Ажурирање на планот';

  @override
  String get upgradeYourPlan => 'Надградете го вашиот план';

  @override
  String get youAreOnAPaidPlan => 'Вие сте на платен план.';

  @override
  String get chatTitle => 'Чат';

  @override
  String get chatMessages => 'пораки';

  @override
  String get unlimitedChatThisMonth => 'Неограничени пораки овој месец';

  @override
  String chatUsedOfLimitCompute(String used, String limit) {
    return '$used од $limit буџет за пресметка искористен';
  }

  @override
  String chatUsedOfLimitMessages(String used, String limit) {
    return '$used од $limit пораки искористени овој месец';
  }

  @override
  String chatUsageProgress(String used, String limit) {
    return '$used / $limit искористено';
  }

  @override
  String get chatLimitReachedUpgrade => 'Лимитот за чат е достигнат. Надградете за повеќе пораки.';

  @override
  String get chatLimitReachedTitle => 'Лимитот за чат е достигнат';

  @override
  String chatUsageDescription(String used, String limitDisplay, String plan) {
    return 'Искористивте $used од $limitDisplay на планот $plan.';
  }

  @override
  String resetsInDays(int count) {
    return 'Се ресетира за $count дена';
  }

  @override
  String resetsInHours(int count) {
    return 'Се ресетира за $count часа';
  }

  @override
  String get resetsSoon => 'Наскоро се ресетира';

  @override
  String get upgradePlan => 'Надгради план';

  @override
  String get billingMonthly => 'Месечно';

  @override
  String get billingYearly => 'Годишно';

  @override
  String savePercent(int percent) {
    return 'Заштедете ~$percent%';
  }

  @override
  String get popular => 'Популарно';

  @override
  String get currentPlan => 'Тековен';

  @override
  String neoSubtitle(int count) {
    return '$count прашања месечно';
  }

  @override
  String operatorSubtitle(int count) {
    return '$count прашања месечно';
  }

  @override
  String chatUsageCost(String used, String limit) {
    return 'Разговор: $used / $limit искористено овој месец';
  }

  @override
  String chatUsageCostNoLimit(String used) {
    return 'Разговор: $used искористено овој месец';
  }

  @override
  String chatUsageMessages(String used, String limit) {
    return 'Разговор: $used / $limit пораки овој месец';
  }

  @override
  String chatUsageMessagesNoLimit(String used) {
    return 'Разговор: $used пораки овој месец';
  }

  @override
  String get chatQuotaSubtitle => 'AI chat messages used with Omi this month.';

  @override
  String get chatQuotaExceededReply =>
      'Го достигнавте вашиот месечен лимит. Надградете за да продолжите да разговарате со Omi без ограничувања.';

  @override
  String get voiceResponseAudio => 'Прочитај го одговорот на Omi гласно';

  @override
  String get voiceResponseMode => 'Гласовен одговор';

  @override
  String get voiceResponseModeTitle => 'Кога да се изговараат одговорите';

  @override
  String get voiceResponseOff => 'Исклучено';

  @override
  String get voiceResponseHeadphonesOnly => 'Само слушалки';

  @override
  String get voiceResponseAlways => 'Секогаш';

  @override
  String get agreeAndContinue => 'Се согласувам и продолжи';

  @override
  String get startVoiceRecording => 'Започни гласовно снимање';

  @override
  String get startCallRecording => 'Започни снимање повик';

  @override
  String get mindMap => 'Mind Map';

  @override
  String get voiceMode => 'Гласовен режим';

  @override
  String get quickActionAskOmi => 'Прашајте го Omi за сè';

  @override
  String get record => 'Сними';

  @override
  String get stop => 'Стоп';

  @override
  String get recordWithPhoneMic => 'Снимај со микрофон на телефонот';

  @override
  String get recordWithPhoneMicSubtitle => 'Снимајте и транскрибирајте со микрофонот на овој телефон';

  @override
  String get phoneCall => 'Телефонски повик';

  @override
  String get phoneCallSubtitle => 'Снимајте повик со транскрипција во живо';

  @override
  String get searchActionItems => 'Пребарај задачи';

  @override
  String get selectActionItems => 'Избери повеќе';

  @override
  String chooseExportDestination(int count) {
    return 'Извези $count ставка/и во…';
  }

  @override
  String get bulkExportInProgress => 'Извезување…';

  @override
  String bulkExportSuccess(int count, String platform) {
    return 'Извезени $count во $platform';
  }

  @override
  String bulkExportPartial(int success, int total, String platform) {
    return 'Извезени $success од $total во $platform';
  }

  @override
  String get showCompletedTasks => 'Прикажи завршени';

  @override
  String get hideCompletedTasks => 'Сокриј завршени';

  @override
  String get selectAllTasksMenu => 'Избери ги сите';

  @override
  String get connectTaskAppToExport => 'Поврзете апликација за задачи во Поставки за извоз';

  @override
  String get connectAction => 'Поврзи';

  @override
  String get deselectAllTasksMenu => 'Одселектирај ги сите';

  @override
  String get bulkExportAlreadyExported => 'Сите избрани задачи се веќе извезени';

  @override
  String get bulkDeleteFailed => 'Задачите не можеа да се избришат. Обидете се повторно.';

  @override
  String get deleteRecap => 'Избриши преглед';

  @override
  String get deleteRecapConfirmTitle => 'Да се избрише овој преглед?';

  @override
  String get deleteRecapConfirmBody =>
      'Овој преглед ќе биде трајно отстранет. Оригиналните разговори од тој ден остануваат недопрени.';

  @override
  String get deleteRecapAction => 'Избриши';

  @override
  String get recapDeletedSnackbar => 'Прегледот е избришан';

  @override
  String get recapDeleteFailed => 'Прегледот не може да се избрише. Обидете се повторно подоцна.';

  @override
  String get syncStatusBackedUp => 'Резервно зачувано';

  @override
  String get syncStatusBackingUp => 'Синхронизирање…';

  @override
  String get syncStatusWaiting => 'Чека синхронизација';

  @override
  String get syncStatusAutoUploadOff => 'Автоматското прикачување е исклучено';

  @override
  String get autoUploadOffCustomStt =>
      'Автоматското прикачување е исклучено бидејќи користите сопствен провајдер за транскрипција. „Синхронизирај“ ги испраќа овие снимки до Omi.';

  @override
  String get autoUploadOffAutoSync =>
      'Автоматското прикачување е исклучено бидејќи „Автоматска синхронизација“ е исклучена. „Синхронизирај“ ги испраќа овие снимки до Omi.';

  @override
  String get syncStatusRetrying => 'Обработката не успеа — нов обид';

  @override
  String get syncStatusFailed => 'Прикачувањето не успеа';

  @override
  String get syncStatusFileUnavailable => 'Датотеката е недостапна';

  @override
  String get noRecordingsYet => 'Сè уште нема снимки';

  @override
  String get syncInProgress => 'Синхронизацијата е во тек';

  @override
  String get syncStatusUploaded => 'Поставено · се обработува на Omi';

  @override
  String get deleteWhileProcessingTitle => 'Сè уште се обработува';

  @override
  String get deleteWhileProcessingMessage =>
      'Оваа снимка е веќе поставена и Omi ја обработува. Бришењето тука ја отстранува копијата на телефонот. Ако обработката не успее, Omi нема да може повторно да проба од овој телефон.';

  @override
  String get syncCardAllBackedUp => 'Сите снимки се синхронизирани';

  @override
  String syncCardReadyCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count снимки спремни за синхронизација',
      one: '1 снимка спремна за синхронизација',
    );
    return '$_temp0';
  }

  @override
  String get syncCardProcessing => 'Се обработува во Omi…';

  @override
  String get syncCardWaitingInternet => 'Се чека интернет';

  @override
  String syncCardNeedsAttention(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count снимки бараат внимание',
      one: '$count снимка бара внимание',
    );
    return '$_temp0';
  }

  @override
  String get syncFlowIntro =>
      'Снимките се пренесуваат од вашиот уред на овој телефон и се складираат локално, а потоа се прикачуваат на серверот на Omi, каде што се транскрибираат и се претвораат во разговори.';

  @override
  String get syncStepUpload => 'Синхронизација';

  @override
  String get syncStepUploadDesc => 'Вашиот запис се испраќа на серверот на Omi';

  @override
  String get syncStepProcess => 'Транскрипција';

  @override
  String get syncStepProcessDesc => 'Omi го претвора звукот во разговор';

  @override
  String get syncStepBackedUp => 'Разговорот е готов';

  @override
  String get syncStepBackedUpDesc => 'Најди го во Разговори';

  @override
  String get syncFailureFootnote =>
      'Ако обработката не успее, снимката автоматски се повторува при следната синхронизација.';

  @override
  String get syncStatusConversationCreated => 'Разговорот е создаден';

  @override
  String get syncCardUploadingTitle => 'Се прикачува на Omi';

  @override
  String get syncCardDownloadingTitle => 'Се презема од вашиот уред';

  @override
  String syncCardDownloadPercent(int percent) {
    return '$percent%';
  }

  @override
  String syncCardDownloadPercentSpeed(int percent, String speed) {
    return '$percent% · $speed KB/s';
  }

  @override
  String get syncStatusOnDevice => 'На вашиот уред';

  @override
  String get syncStatusDownloadingFromDevice => 'Се презема од вашиот уред';

  @override
  String get noSyncedRecordingsYet => 'Сè уште нема синхронизирани записи';

  @override
  String get morePaymentMethodsComingSoon => 'Наскоро повеќе начини на плаќање';

  @override
  String get syncProcessingBackgroundHint => 'Ова продолжува во заднина — може да го напуштите овој екран.';

  @override
  String get syncCardRateLimited => 'Достигнат е лимитот за фер користење — синхронизацијата автоматски ќе продолжи';

  @override
  String get syncCardThrottlePaused => 'Синхронизацијата е накратко паузирана — ќе продолжи автоматски';

  @override
  String get syncCardBackendBusy => 'Качувањата засега се паузирани';

  @override
  String get syncCardPausedOnPhone => 'Вашиот звук е зачуван на овој телефон.';

  @override
  String get unableToDetermineFirmwareVersion => 'Не може да се одреди тековната верзија на фирмверот';

  @override
  String get applyCodeToCurrentPlan => 'Примени на тековната претплата';

  @override
  String get monthlyProCodeOnly => 'Овој код е за месечниот план на Omi Pro.';

  @override
  String subscriptionCodeResult(String result) {
    String _temp0 = intl.Intl.selectLogic(
      result,
      {
        'applied': 'Кодот е применет на вашата тековна претплата.',
        'refused': 'Кодот не може да се примени. Проверете го кодот и потребната претплата.',
        'conflict': 'Кодот е веќе искористен или претплатата веќе има попуст.',
        'rateLimited': 'Премногу обиди. Почекајте и обидете се подоцна.',
        'other': 'Кодот не е применет. Обидете се повторно.',
      },
    );
    return '$_temp0';
  }

  @override
  String get promoCode => 'Промо код';

  @override
  String get enterPromoCode => 'Внесете промо код';

  @override
  String get invalidPromotionCode => 'Невалиден промо код.';

  @override
  String get backgroundModeTitle => 'Режим во заднина';

  @override
  String get backgroundModeDescription => 'Зачувајте го снимањето на Omi дури и кога апликацијата е целосно затворена.';

  @override
  String get backgroundModeUnavailable =>
      'Режимот во заднина не е достапен бидејќи не е поврзан компатибилен уред. Поврзете Omi, OpenGlass или Friend Pendant уред за да ја користите оваа функција.';

  @override
  String get regenerateRecap => 'Регенерирај резиме';

  @override
  String get recapRegeneratedSnackbar => 'Резимето е регенерирано';

  @override
  String get recapRegenerateFailed => 'Не успеа регенерирањето на резимето. Обидете се повторно подоцна.';

  @override
  String get recapRegenerateCooldown => 'Почекајте неколку секунди пред повторно регенерирање.';

  @override
  String get recapRegenerateNoConversations => 'Нема разговори за сумирање за овој ден.';

  @override
  String get syncCustomSttWarningTitle => 'Синхронизацијата користи транскрипција од Omi';

  @override
  String get syncCustomSttWarningMessage =>
      'Користите сопствен провајдер за транскрипција. Синхронизирањето на овие снимки ги транскрибира на серверите на Omi и се сметаат во лимитот за транскрипција на вашиот план.';

  @override
  String get transcribeLaterTitle => 'Транскрибирај подоцна';

  @override
  String get transcribeLaterDescription =>
      'Снимајте сега, транскрибирајте кога ќе сакате. Дотогаш звукот останува на вашиот телефон.';

  @override
  String get transcribeLaterNote =>
      'Работи со микрофонот на телефонот и со Omi и Limitless уреди. Аудиото останува на твојот телефон сè додека сам не одлучиш да го прикачиш.';

  @override
  String get transcribeLaterStorageFull =>
      'На телефонот ти снема простор, па снимањето е паузирано. Ослободи простор или прикачи ги снимките и тогаш ќе продолжи автоматски.';

  @override
  String get recordingMode => 'Режим на снимање';

  @override
  String get captureModeLater => 'Подоцна';

  @override
  String get captureModeLiveDescription => 'Транскрибирајте во реално време додека зборувате.';

  @override
  String get captureModeLaterDescription => 'Зачувајте го звукот сега и транскрибирајте кога сакате.';

  @override
  String get unmute => 'Вклучи звук';

  @override
  String get newRecording => 'Ново снимање';

  @override
  String get transcribeLaterPaused => 'Паузирано — аудиото не се снима';

  @override
  String get memoryThisDevice => 'Овој уред';

  @override
  String get memoryThisIphone => 'Овој iPhone';

  @override
  String get memoryThisPhone => 'Овој телефон';

  @override
  String get memoryProvenanceMac => 'Mac';

  @override
  String get memoryProvenanceIphone => 'iPhone';

  @override
  String get memoryProvenanceAndroid => 'Android';

  @override
  String get deviceTutorial => 'Како да го користите Omi';

  @override
  String get deviceOnboardingAskQuestionTitle => 'Поставете прашање на Omi';

  @override
  String get deviceOnboardingAskQuestionSubtitle =>
      'Притиснете го копчето еднаш, изговорете го прашањето, па притиснете повторно кога ќе завршите';

  @override
  String get deviceOnboardingProcessingQuestion => 'Размислува…';

  @override
  String get deviceOnboardingListening => 'Слуша…';

  @override
  String get deviceOnboardingTurnOffTitle => 'Исклучи';

  @override
  String get deviceOnboardingTurnOnTitle => 'Вклучи';

  @override
  String get deviceOnboardingTurnOffSubtitle => 'Држете го копчето 3 секунди';

  @override
  String get deviceOnboardingTurnOnSubtitle => 'Притиснете го копчето за да го вклучите повторно';

  @override
  String get deviceOnboardingHoldButtonHint => 'Држете го копчето цврсто додека светлото не се изгасне';

  @override
  String get deviceOnboardingStatusConnected => 'Поврзано';

  @override
  String get deviceOnboardingStatusConnectedDone => 'Поврзано!';

  @override
  String get deviceOnboardingStatusDisconnected => 'Исклучено';

  @override
  String get deviceOnboardingStatusTurningOff => 'Се исклучува…';

  @override
  String get deviceRecordingAfterSetup => 'По поставувањето, притиснете го копчето на Omi двапати за снимање.';

  @override
  String get deviceRecordingAutomatic => 'Секогаш вклучено';

  @override
  String get deviceRecordingAutomaticHint => 'Omi снима автоматски.';

  @override
  String get deviceRecordingChoiceFailed =>
      'Не можевме да потврдиме дали Omi снима. Проверете ја вашата врска и обидете се повторно.';

  @override
  String get deviceRecordingChoiceTitle => 'Кога да снима Omi?';

  @override
  String get deviceRecordingOnDemand => 'По потреба';

  @override
  String get deviceRecordingOnDemandHint =>
      'Кога телефонот е поврзан, притиснете го копчето на Omi двапати за почеток или пауза на снимањето.';

  @override
  String get deviceOnboardingDoubleTapTitle => 'Прилагодете го двојниот допир';

  @override
  String get deviceOnboardingEndConversation => 'Заврши разговор';

  @override
  String get deviceOnboardingEndConversationDesc => 'Го зачувува овој разговор и започнува нов';

  @override
  String get deviceOnboardingMuteUnmute => 'Исклучи / вклучи звук';

  @override
  String get deviceOnboardingMuteUnmuteDesc => 'Вклучи или исклучи го микрофонот';

  @override
  String get deviceOnboardingStarConversation => 'Означи го разговорот со ѕвезда';

  @override
  String get deviceOnboardingStarConversationDesc => 'Означи го разговорот како важен';

  @override
  String get deviceOnboardingSingleTapHint => 'Тоа беше еден допир — обидете се да допрете двапати брзо!';

  @override
  String get deviceOnboardingTryDoubleTap => 'Обидете се сега! Допрете двапати на вашиот Omi';

  @override
  String get deviceOnboardingContinue => 'Продолжи';

  @override
  String get deviceOnboardingFinish => 'Заврши';

  @override
  String get deviceOnboardingIntroTitle => 'Запознајте се со вашиот Omi';

  @override
  String get deviceOnboardingIntroSubtitle => 'Кратка практична обиколка.';

  @override
  String get deviceOnboardingIntroDuration => 'Околу 2 минути';

  @override
  String quoteJumpToTime(String duration) {
    return 'Оди на $duration';
  }

  @override
  String get quoteShowSources => 'Прикажи извори';

  @override
  String get jumpToLatestMessage => 'Оди до последната порака';

  @override
  String get latest => 'Најново';

  @override
  String get flashFirmware => 'Инсталирај фирмвер';

  @override
  String get pendantRecordingTitle => 'Снимање на приврзокот';

  @override
  String get pendantRecordingNote =>
      'Твојот приврзок снима самостојно. Снимките се синхронизираат со телефонот додека апликацијата е отворена.';

  @override
  String get pendantSyncingRecordings => 'Синхронизирање снимки од твојот приврзок…';

  @override
  String pendantMinutesStored(int minutes) {
    return '~$minutes мин зачувано';
  }

  @override
  String get pendantStorageAlmostFull =>
      'Меморијата на приврзокот е речиси полна — држи ја апликацијата отворена за синхронизација.';

  @override
  String get connectRayBanMeta => 'Поврзи Ray-Ban Meta';

  @override
  String get raybanMetaSetupDescription =>
      'Користете ги вашите Ray-Ban Meta очила како уред за снимање на Omi за разговори и визуелен контекст. Omi ќе ја отвори апликацијата Meta AI за да ги поврзе вашите очила.';

  @override
  String get raybanMetaOpenMetaAI => 'Поврзи преку Meta AI';

  @override
  String get raybanMetaWaitingForMetaAI => 'Завршете го поврзувањето во апликацијата Meta AI, а потоа вратете се тука.';

  @override
  String get raybanMetaCheckAgain => 'Провери повторно';

  @override
  String get raybanMetaAllowCamera => 'Дозволи камера на очилата';

  @override
  String get raybanMetaCameraExplanation =>
      'Omi ја користи камерата на вашите очила за да додаде фотографии во вашите разговори. Можете да го прескокнете ова и да користите само аудио.';

  @override
  String get raybanMetaSkipForNow => 'Прескокни засега';

  @override
  String get raybanMetaAudioOnlyTitle => 'Ray-Ban Meta режим само со аудио';

  @override
  String get raybanMetaAudioOnlyExplanation =>
      'Оваа верзија на Omi може да го користи микрофонот на вашите очила преку Bluetooth. За снимање фотографии е потребна Meta developer верзијата на Omi.';

  @override
  String get raybanMetaMusicPauseNote =>
      'Музиката на вашиот телефон се паузира додека се користи микрофонот на очилата.';

  @override
  String get raybanMetaContinue => 'Продолжи';

  @override
  String get raybanMetaCapturePhoto => 'Сними фотографија';

  @override
  String get raybanMetaPhotoRequested => 'Фотографијата е побарана — ќе се појави во вашиот разговор.';

  @override
  String get raybanMetaMicrophoneReady => 'Микрофонот е подготвен';

  @override
  String get raybanMetaImageCaptureReady => 'Снимањето слики е подготвено';

  @override
  String get raybanMetaImageCaptureUnavailable => 'Недостапно во режим само со аудио';

  @override
  String get raybanMetaCamera => 'Камера';

  @override
  String errorConnectingRayBanMeta(String error) {
    return 'Грешка при поврзување со Ray-Ban Meta: $error';
  }

  @override
  String get deviceStorageTitle => 'Меморија на уредот';

  @override
  String deviceStoragePercentFull(int percent) {
    return '$percent% полна';
  }

  @override
  String deviceStorageUsedOfTotal(String used, String total) {
    return '$used од $total искористени';
  }

  @override
  String deviceStorageFree(String free) {
    return '$free слободни';
  }

  @override
  String get deviceStorageNearlyFull => 'Уредот е речиси полн — синхронизирајте за да ослободите простор.';

  @override
  String get phoneMicOfflineFallbackMessage =>
      'Нема врска — се снима локално. Ќе биде транскрибирано кога повторно ќе бидете онлајн.';

  @override
  String get dataEncryptedBanner =>
      'Вашите податоци се стандардно заштитени со силна енкрипција, а вие контролирате како се складираат и користат.';

  @override
  String get sttModelAccuracy => 'Точност';

  @override
  String get whisperModelSizeBase => 'Основен';

  @override
  String get cloudTranscription => 'Транскрипција во облак';

  @override
  String get sttProviderDeepgram => 'Deepgram';

  @override
  String get deleteOnDeviceModel => 'Избриши модел';

  @override
  String get deleteOnDeviceModelConfirm => 'Да се избрише овој модел?';

  @override
  String get onDeviceModelDownloaded => 'Преземено';

  @override
  String get sttModelFaster => 'Побрзо';

  @override
  String get sttFilterAuto => 'Автоматско';

  @override
  String get sttModelHigher => 'Повисока';

  @override
  String get whisperModelSizeLarge => 'Голем';

  @override
  String get sttModelLower => 'Пониска';

  @override
  String get whisperModelSizeMedium => 'Среден';

  @override
  String get onDeviceModelDeleted => 'Моделот е избришан';

  @override
  String get onDeviceModelDownloadFailed => 'Преземањето на моделот не успеа';

  @override
  String get onDeviceModelDownloadFailedDesc => 'Whisper моделот не можеше да се преземе. Обидете се повторно.';

  @override
  String get onDeviceModelDownloadSuccess => 'Моделот е преземен';

  @override
  String get onDeviceModelDownloadSuccessDesc => 'Whisper моделот е успешно преземен';

  @override
  String get onDeviceModelSize => 'Големина на моделот';

  @override
  String get sttNone => 'Нема';

  @override
  String get onDeviceTranscription => 'Транскрипција на уредот';

  @override
  String get onDeviceTranscriptionDesc => 'Транскрипцијата се обработува локално на вашиот уред';

  @override
  String get sttModelSlower => 'Побавно';

  @override
  String get whisperModelSizeSmall => 'Мал';

  @override
  String get sttProviderSoniox => 'Soniox';

  @override
  String get speechToTextProvider => 'Провајдер за говор во текст';

  @override
  String get speechToTextProviderDesc => 'Изберете ја услугата што се користи за транскрипција';

  @override
  String get sttProviderSpeechmatics => 'Speechmatics';

  @override
  String get sttModelSpeed => 'Брзина';

  @override
  String get whisperModelSizeTiny => 'Многу мал';

  @override
  String get transcriptionLanguage => 'Јазик на транскрипцијата';

  @override
  String get transcriptionLanguageDesc => 'Изберете го јазикот за транскрипција на говорот';

  @override
  String get whisperModel => 'Whisper модел';

  @override
  String get whisperModelDesc => 'Изберете модел за транскрипција на уредот';

  @override
  String get downgradeToFreemiumTitle => 'Намалување на бесплатниот план?';

  @override
  String get downgradeLimitationsHeading => 'Ќе ги имате следниве ограничувања:';

  @override
  String get downgradeLimitBattery => '7x поголема потрошувачка на батерија';

  @override
  String get downgradeLimitQuality => '30% послаб квалитет на транскрипцијата';

  @override
  String get downgradeLimitDelay => 'Доцнење од 5-7 секунди';

  @override
  String get downgradeLimitSpeakers => 'Не може да ги препознае говорниците';

  @override
  String get downgradeAnyway => 'Сепак намали го планот';

  @override
  String get googleCalendarNotConnected => 'Google Calendar не е поврзан';

  @override
  String get googleCalendarConnectPrompt =>
      'Поврзете го вашиот Google Calendar за да ги поврзувате разговорите со настани од календарот.';

  @override
  String linkedToEvent(String title) {
    return 'Поврзано со „$title“';
  }

  @override
  String get failedToLinkCalendarEvent => 'Неуспешно поврзување со настан од календарот';

  @override
  String get thanksForYourFeedback => 'Ви благодариме за повратната информација!';

  @override
  String get copyMessage => 'Копирај порака';

  @override
  String get searchSettings => 'Пребарај поставки';

  @override
  String get errorLoadingAudio => 'Грешка при вчитување на аудиото';

  @override
  String get rayBanMetaMicPickerTitle => 'Изберете го микрофонот на Ray-Ban Meta';

  @override
  String get rayBanMetaMicPickerDescription =>
      'Изберете го Bluetooth микрофонот на очилата. Музиката се паузира додека Omi го користи.';

  @override
  String get rayBanMetaMicPickerEmpty =>
      'Не се пронајдени Bluetooth микрофони. Поврзете ги очилата во поставките на iPhone и обидете се повторно.';

  @override
  String get rayBanMetaMicPickerLoadError =>
      'Bluetooth микрофоните не можеа да се вчитаат. Проверете дали Bluetooth е вклучен и обидете се повторно.';

  @override
  String get rayBanMetaMicPickerConnectError =>
      'Не може да се поврзе со тој микрофон. Проверете дали е поврзан во поставките на iPhone.';

  @override
  String get syncStatusTooOld => 'Премногу стар за синхронизација — Omi не може да го прифати';

  @override
  String get planSheetChooseYourPlan => 'Изберете го планот што ви одговара.';

  @override
  String get availableOnMacMobileWeb => 'Достапно на Mac, мобилен и веб';

  @override
  String get popularBadge => 'ПОПУЛАРНО';

  @override
  String get worksOnDesktop => 'Работи на компјутер';

  @override
  String get noDesktopAccess => 'Не работи на компјутер';

  @override
  String annualBillingSummary(int months, String price) {
    return '$months месеци / $price';
  }

  @override
  String monthsFreeBadge(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count месеци бесплатно',
      one: '1 месец бесплатно',
    );
    return '$_temp0';
  }

  @override
  String get freemiumLimitsIntro =>
      'Omi е бесплатен, но бесплатната верзија има ограничувања што влијаат на вашето искуство:';

  @override
  String get downgradeLimitDelayNotRealTime => 'Доцнење од 5-7 секунди (не во реално време)';

  @override
  String get downgradeToFreemiumAction => 'Префрлете се на бесплатна верзија';

  @override
  String get getFreeUnlimitedAccess => 'Добијте Omi Pro бесплатно';

  @override
  String get shareDataForTraining => 'Споделете податоци за обука';

  @override
  String get yourRequestUnderReview => 'Вашето барање се разгледува';

  @override
  String get accountCutoverUpdateRequiredTitle => 'Je vyžadována aktualizace';

  @override
  String get accountCutoverUpdateRequiredMessage =>
      'Nainstalujte nejnovější aplikaci Omi, abyste mohli pokračovat po migraci účtu.';

  @override
  String get accountCutoverMigrationInProgressTitle => 'Probíhá migrace';

  @override
  String get accountCutoverMigrationInProgressMessage =>
      'Váš účet se migrací. Produktové funkce jsou pozastaveny až do dokončení migrace.';

  @override
  String get accountCutoverMigrationRollbackMessage =>
      'Váš účet je po vrácení migrace v režimu údržby. Novější data mohou být izolována.';

  @override
  String get accountCutoverOpenStore => 'Otevřít obchod';

  @override
  String chatScopeAbout(String title) {
    return 'За: $title';
  }

  @override
  String get askAboutThisConversation => 'Прашај за ова';

  @override
  String get sendRawAudioToOmi => 'Испраќај необработено аудио до Omi';

  @override
  String get sendRawAudioToOmiDescription =>
      'Ако ја исклучите оваа опција, ќе престане испраќањето копија од звукот во живо заедно со транскриптот од вашиот давател на услуги. Гласовните прашања и другите функции сè уште може да испраќаат звук до Omi.';

  @override
  String get findDevice => 'Пронајди';

  @override
  String get diagnosticsShareFailed => 'Дијагностиката не можеше да се сподели. Обидете се повторно.';

  @override
  String get appDisabledTitle => 'Оваа апликација е оневозможена и не може да се инсталира.';

  @override
  String get appDisabledWebhookFailures =>
      'Нејзината крајна точка не работеше 72 часа по ред, па испораките беа запрени.';

  @override
  String get appDisabledGeneric => 'Ја оневозможи Omi.';

  @override
  String get appDisabledOwnerHint =>
      'Прво поправете ја крајната точка — повторното овозможување повторно ја проверува секоја конфигурирана URL адреса.';

  @override
  String get appReEnable => 'Овозможи повторно';

  @override
  String get appReEnableFailedTitle => 'Повторното овозможување не успеа';

  @override
  String get appReEnableFailedBody => 'Оваа апликација не можеше повторно да се овозможи. Обидете се повторно.';

  @override
  String appDisabledOn(String date) {
    return 'Оневозможена на $date.';
  }

  @override
  String appDisabledLastError(String error) {
    return 'Последна грешка: $error.';
  }

  @override
  String get prerecordedTranscript => 'Претходно снимено';

  @override
  String get pendantRecordingSyncBlocked =>
      'Pendant сè уште снима, па складираното аудио не може да се пренесе. Притиснете го копчето на Pendant за да го запрете снимањето, а потоа синхронизирајте повторно.';

  @override
  String get pendantFullSyncBlocked =>
      'Меморијата на Pendant е полна и тој сè уште е во режим на снимање, па зачуваното аудио не може да се пренесе. Притиснете го копчето на Pendant за да го запрете снимањето, а потоа синхронизирајте повторно.';

  @override
  String speechProfileOwnerTitle(String name) {
    return 'Гласовен профил на $name';
  }

  @override
  String get play => 'Пушти';

  @override
  String get redo => 'Сними повторно';

  @override
  String get answerWithYourVoice => 'Одговорете со глас:';

  @override
  String get speechProfileTopicLocation => 'Каде живеете?';

  @override
  String get speechProfileTopicWork => 'Што работите?';

  @override
  String get speechProfileTopicGoal => 'Која е вашата долгорочна цел?';

  @override
  String get transcriptionNoAudio => 'Транскрипцијата не прима аудио';

  @override
  String get tapPlusToStartRecording => 'Допрете го копчето за снимање за да започнете со снимање';

  @override
  String get chatBlockTask => 'Задача';

  @override
  String get chatBlockGoal => 'Цел';

  @override
  String get chatBlockConversation => 'Разговор';

  @override
  String get chatBlockMemory => 'Спомен';

  @override
  String get chatBlockPerson => 'Лице';

  @override
  String get chatBlockUndone => 'Поништено';

  @override
  String get chatBlockUndoFailed => 'Оваа промена не можеше да се поништи';

  @override
  String get chatBlockQuestion => 'Прашање';

  @override
  String get chatBlockOpenInGoals => 'Отвори во Цели';

  @override
  String get chatBlockOpenConversation => 'Отвори разговор';

  @override
  String get chatBlockOpenInMemories => 'Отвори во Спомени';

  @override
  String get chatBlockUnavailable => 'Веќе не е достапно';

  @override
  String get chatBlockRecommendedNextSteps => 'Препорачани следни чекори';

  @override
  String get couldNotLoadMemories => 'Не можеа да се вчитаат спомените';

  @override
  String get couldNotLoadKnowledgeGraph => 'Не можеше да се вчита графот на знаење';

  @override
  String get speechToTextUnavailableDesc =>
      'Претворањето говор во текст моментално не е достапно. Проверете ги интернет-врската и поставките за препознавање говор на уредот, па обидете се повторно.';

  @override
  String get speechProfileEnrollmentPrompt =>
      'За Omi да знае кој глас е вашиот — зборувајте за што било околу 5 секунди.';

  @override
  String get home => 'Почетна';

  @override
  String get failedToUpdateBaselineStatus => 'Не можеше да се ажурира овој спомен. Обидете се повторно.';

  @override
  String get unstarConversation => 'Отстрани ѕвезда од разговорот';

  @override
  String get moreOptions => 'Повеќе опции';

  @override
  String get filterByDate => 'Филтрирај по датум';

  @override
  String get memoryGraph => 'Граф на спомени';

  @override
  String voiceRecognitionStatus(String status) {
    String _temp0 = intl.Intl.selectLogic(
      status,
      {
        'ready': 'Гласот е подготвен за препознавање',
        'saved_sample_awaiting_embedding': 'Примерокот е зачуван, се чека обработка на гласот',
        'not_learned': 'Гласот не е научен',
        'other': 'Статусот на гласот е непознат',
      },
    );
    return '$_temp0';
  }

  @override
  String get tagSpeakerIncludingLaterSpeech => 'Означи го и подоцнежниот говор на овој говорник';

  @override
  String get updateSummaryWithNewNames => 'Ажурирај го резимето со новите имиња';

  @override
  String get syncStatusUnsupportedAudio => 'Аудиото не може да се прочита — не може да се синхронизира';

  @override
  String chatStarterPrompt(String kind) {
    String _temp0 = intl.Intl.selectLogic(
      kind,
      {
        'capabilities': 'Што можеш да направиш за мене?',
        'goal': 'Помогни ми да поставам цел',
        'activity': 'Сумирај ги моите неодамнешни активности',
        'improve': 'Како можам да се подобрам?',
        'other': '',
      },
    );
    return '$_temp0';
  }

  @override
  String get nextWeek => 'Следната недела';

  @override
  String get clearSearch => 'Исчисти го пребарувањето';

  @override
  String get filterBySpeaker => 'Филтрирај по говорник';

  @override
  String get notNow => 'Не сега';

  @override
  String get discard => 'Отфрли';

  @override
  String get keepEditing => 'Продолжи со уредување';

  @override
  String get discardChangesTitle => 'Да се отфрлат промените?';

  @override
  String get discardChangesMessage => 'Вашите незачувани промени ќе бидат изгубени.';

  @override
  String get pause => 'Пауза';

  @override
  String deleteConversationsTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Да се избришат $count разговори?',
      one: 'Да се избрише 1 разговор?',
    );
    return '$_temp0';
  }

  @override
  String get deleteConversationsMessage =>
      'Се бришат и поврзаните задачи, аудиоснимки и спомени. Спомените што ги напишавте или уредивте остануваат.';

  @override
  String conversationsDeletedCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Избришани се $count разговори',
      one: 'Избришан е 1 разговор',
    );
    return '$_temp0';
  }

  @override
  String conversationsMovedCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Преместени се $count разговори',
      one: 'Преместен е 1 разговор',
    );
    return '$_temp0';
  }

  @override
  String get failedToMoveConversations => 'Разговорите не можеа да се преместат';

  @override
  String discardedConversationTitle(String duration) {
    return 'Отфрлено · $duration';
  }

  @override
  String get noConversationsHeroMessage =>
      'Разговорите што ги снимате се појавуваат тука. Допрете го копчето за снимање на почетната за да го снимите првиот.';

  @override
  String get conversationMap => 'Мапа на разговори';

  @override
  String conversationCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count разговори',
      one: '1 разговор',
    );
    return '$_temp0';
  }

  @override
  String taskCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count задачи',
      one: '1 задача',
    );
    return '$_temp0';
  }

  @override
  String get skipBack10Seconds => 'Назад 10 секунди';

  @override
  String get skipForward10Seconds => 'Напред 10 секунди';

  @override
  String get failedToShareRecap => 'Резимето не можеше да се сподели';

  @override
  String get captureOfflineBuffering => 'Офлајн, баферирање';

  @override
  String captureOfflineBufferingFor(int minutes) {
    return 'Офлајн, баферирање · $minutes мин';
  }

  @override
  String get memoryDetailsTitle => 'Спомен';

  @override
  String get editMemoryTitle => 'Уреди спомен';

  @override
  String get newMemoryTitle => 'Нов спомен';

  @override
  String get memoryReadOnlyHint => 'Овој спомен се чува како историја и не може да се уредува.';

  @override
  String get openConversation => 'Отвори разговор';

  @override
  String get memoryGraphTitle => 'Граф на спомени';

  @override
  String get memoryReviewTitle => 'Што научив денес';

  @override
  String get memoryReviewRight => 'Точно';

  @override
  String get memoryReviewWrong => 'Погрешно';

  @override
  String get memoryReviewFix => 'Поправи';

  @override
  String get memoryReviewConfirmed => 'Потврдено.';

  @override
  String get memoryReviewDropped => 'Отстрането од вашите спомени.';

  @override
  String get memoryReviewUpdated => 'Ажурирано.';

  @override
  String get memoryReviewSaveFailed => 'Не може да се зачува, обидете се повторно';

  @override
  String get indentTask => 'Вовлечи';

  @override
  String get outdentTask => 'Извлечи';

  @override
  String get goalDeleted => 'Целта е избришана';

  @override
  String get sharedTasksAcceptFailed =>
      'Не може да се прифатат овие задачи. Можеби веќе го прифативте ова споделување.';

  @override
  String get pausePlayback => 'Пауза';

  @override
  String get deleteSample => 'Избриши примерок';

  @override
  String get deletePersonTitle => 'Да се избрише лицето?';

  @override
  String get deletePersonLabel => 'Избриши лице';

  @override
  String get noPeopleYet => 'Сè уште нема лица';

  @override
  String deleteTasksTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Да се избришат $count задачи?',
      one: 'Да се избрише 1 задача?',
    );
    return '$_temp0';
  }

  @override
  String tasksCountLabel(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count задачи',
      one: '1 задача',
    );
    return '$_temp0';
  }

  @override
  String homeUnresolvedTasks(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Имате $count незавршени задачи',
      one: 'Имате 1 незавршена задача',
    );
    return '$_temp0';
  }

  @override
  String sharedTasksAdded(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Додадени се $count задачи во вашата листа',
      one: 'Додадена е 1 задача во вашата листа',
    );
    return '$_temp0';
  }

  @override
  String sharedTasksAddButton(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Додај $count задачи',
      one: 'Додај 1 задача',
    );
    return '$_temp0';
  }

  @override
  String sharedTasksTitle(String name, int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count задачи',
      one: '1 задача',
    );
    return '$name сподели $_temp0';
  }

  @override
  String exportedToPlatform(String platform) {
    return 'Извезено во $platform';
  }

  @override
  String taskDueDate(String date) {
    return 'Рок: $date';
  }

  @override
  String get linkEvent => 'Поврзи настан';

  @override
  String get noCalendarEventsNearby => 'Не се пронајдени настани во календарот околу ова време.';

  @override
  String get suggestedEvent => 'Предложено';

  @override
  String get openInGoogleCalendar => 'Отвори во Google Календар';

  @override
  String get shareWithAttendees => 'Сподели со учесниците';

  @override
  String get unlinkCalendarEvent => 'Откачи го настанот';

  @override
  String meetingNotesSubject(String title) {
    return 'Белешки: $title';
  }

  @override
  String get previousResult => 'Претходен резултат';

  @override
  String get nextResult => 'Следен резултат';

  @override
  String get playFromHere => 'Пушти од тука';

  @override
  String get shareConversationQuestion => 'Да се сподели разговорот?';

  @override
  String get conversationTasksEmptyMessage => 'Задачите од овој разговор ќе се појават тука.';

  @override
  String get noPendingTasks => 'Нема задачи на чекање';

  @override
  String nCompleted(int count) {
    return 'Завршени: $count';
  }

  @override
  String get identifySpeaker => 'Означи го говорникот';

  @override
  String get couldNotLoadCheckout =>
      'Страницата за плаќање не можеше да се вчита. Проверете ја врската и обидете се повторно.';

  @override
  String get phoneFreeCallLimitReached =>
      'Достигнат е месечниот лимит на бесплатни повици. Се ресетира следниот месец.';

  @override
  String get couldNotLoadImportHistory => 'Историјата на увоз не можеше да се вчита';

  @override
  String get phoneCallButton => 'Јави се';

  @override
  String get searchContacts => 'Пребарај контакти';

  @override
  String get phoneContactsAccessTitle => 'Дозволи пристап до контакти';

  @override
  String get phoneSelectCountryTitle => 'Избери земја';

  @override
  String get phoneNoVerifiedNumbersTitle => 'Нема потврдени броеви';

  @override
  String get phoneNoVerifiedNumbersMessage => 'Потврдете го бројот за да се јавувате преку Omi.';

  @override
  String get phoneDeleteNumberFailed => 'Бројот не може да се избрише';

  @override
  String get forgetDeviceConfirmTitle => 'Да се заборави уредот?';

  @override
  String get forgetDeviceConfirmMessage => 'Omi ќе престане да се поврзува со овој уред.';

  @override
  String get deviceForgottenMessage => 'Уредот е заборавен';

  @override
  String get unpairDeviceConfirmTitle => 'Да се раздели уредот?';

  @override
  String get rollBack => 'Врати';

  @override
  String dataRateKbps(String rate) {
    return '$rate kbps';
  }

  @override
  String get diagnosticsExportTitle => 'Дијагностика на уредот Omi';

  @override
  String get diagnosticsFailBadge => 'Неуспешно';

  @override
  String diagnosticsReconnectedIn(String duration) {
    return 'повторно поврзано за $duration';
  }

  @override
  String timeCompactDays(int count) {
    return '$countд';
  }

  @override
  String durationAgo(String duration) {
    return 'пред $duration';
  }

  @override
  String get sttLanguageFollowsPrimary => 'Го следи вашиот примарен јазик';

  @override
  String get creatorPayouts => 'Исплати за креатори';

  @override
  String get sttLanguageOverride => 'Промени';

  @override
  String get sttUsePrimaryLanguage => 'Користи примарен јазик';

  @override
  String sttPrimaryLanguageUnsupported(String language, String fallback) {
    return 'Овој провајдер не поддржува $language, па користи $fallback.';
  }

  @override
  String deviceRamBelowMinimum(String ram) {
    return 'Откриена RAM: $ram GB. Препорачан минимум: 4 GB.';
  }

  @override
  String olderIphoneModelDetected(String model) {
    return 'Откриен модел: $model (постар од iPhone XS). Препознавањето на уредот може да биде побавно.';
  }

  @override
  String get copyLogs => 'Копирај дневници';

  @override
  String get openProviderDocs => 'Отвори документација';

  @override
  String get getApiKey => 'Земи API клуч';

  @override
  String get showApiKey => 'Прикажи API клуч';

  @override
  String get hideApiKey => 'Сокриј API клуч';

  @override
  String removeVocabularyWord(String word) {
    return 'Отстрани $word';
  }

  @override
  String vocabularyWordCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count зборови',
      one: '1 збор',
    );
    return '$_temp0';
  }

  @override
  String phoneFreeCallsRemaining(int remaining, int limit) {
    return 'Преостануваат $remaining од $limit бесплатни повици овој месец';
  }

  @override
  String phoneFreeCallsRemainingWithMax(int remaining, int limit, int minutes) {
    return 'Преостануваат $remaining од $limit бесплатни повици овој месец · до $minutes мин секој';
  }

  @override
  String get appCreators => 'Креатори на апликации';

  @override
  String get homeScreen => 'Почетен екран';

  @override
  String get phoneCalls => 'Телефонски повици';

  @override
  String get vadGate => 'VAD Gate';

  @override
  String get vadGateDescription => 'Ги прескокнува тивките аудиа пред транскрипцијата за да ги намали трошоците.';

  @override
  String get flashCustomFirmware => 'Инсталирај прилагоден фирмвер';

  @override
  String get flashCustomFirmwareDescription => 'Инсталирајте прилагодени верзии на фирмвер';

  @override
  String get selectFirmwareZip => 'Изберете ZIP-датотека со фирмвер';

  @override
  String get customFirmwareWarning =>
      'Прилагодениот фирмвер може трајно да го оштети уредот. Проверете дали ова е валидна верзија на Omi фирмвер и не прекинувајте ја врската за време на ажурирањето.';

  @override
  String get firmwareFlashed => 'Фирмверот е инсталиран';

  @override
  String get deviceWillRestart => 'Уредот ќе се рестартира.';

  @override
  String get exportFailedTryAgain => 'Извозот не успеа. Обидете се повторно.';

  @override
  String firmwareFlashTarget(String deviceName) {
    return 'Уред: $deviceName';
  }

  @override
  String get keepSubscription => 'Задржи ја претплатата';

  @override
  String get couldNotLoadPage => 'Страницата не можеше да се вчита. Проверете ја врската и обидете се повторно.';

  @override
  String leaveFlowStepOf(int current, int total) {
    return 'Чекор $current од $total';
  }

  @override
  String get sharedTasksLinkExpired => 'Овие споделени задачи не се пронајдени или врската е истечена.';

  @override
  String get sharedTasksUnknownSender => 'Некој';

  @override
  String get allow => 'Дозволи';

  @override
  String get permissionAllowed => 'Дозволено';

  @override
  String get permissionBlockedHint => 'Исклучено во Поставки. Дозволете го таму за да го користите.';

  @override
  String get useDifferentAccount => 'Користи друга сметка';

  @override
  String onboardingStepOf(int current, int total) {
    return 'Чекор $current од $total';
  }

  @override
  String get onboardingCompleteMessage =>
      'Оставете го Omi да работи неколку дена. Вашите разговори, спомени и задачи ќе почнат да се пополнуваат.';

  @override
  String get cantFindDeviceHint =>
      'Не го наоѓате уредот? Проверете дали е вклучен и блиску до телефонот, па пребарајте повторно.';

  @override
  String get scanAgain => 'Пребарај повторно';

  @override
  String get howToPair => 'Како да се спари';

  @override
  String get contactSupportAction => 'Контактирај поддршка';

  @override
  String deviceOfflineWakeHint(String deviceName) {
    return '$deviceName е офлајн. Притиснете го копчето за да го разбудите, па обидете се повторно.';
  }

  @override
  String batteryLevelSemantics(int level) {
    return 'Батерија $level%';
  }

  @override
  String get updateOmiGlassFirmware => 'Ажурирај го фирмверот на OmiGlass';

  @override
  String get deviceConnecting => 'Се поврзува…';

  @override
  String get recordOptionsTip => 'Совет: допрете ја стрелката на копчето за снимање за да снимите телефонски повик.';

  @override
  String get firmwareUpdateFailedTitle => 'Ажурирањето не успеа';

  @override
  String get firmwareUpdateFailedMessage =>
      'Ажурирањето не заврши. Уредот сè уште е на тековниот фирмвер и е безбеден за користење. Држете го наполнет и блиску до телефонот, па обидете се повторно.';

  @override
  String get firmwareDownloadFailedMessage =>
      'Ажурирањето не можеше да се преземе и уредот не е променет. Проверете ја интернет-врската, па обидете се повторно.';

  @override
  String get firmwareBatteryUnavailable =>
      'Нивото на батеријата сè уште не е достапно. Почекајте малку и поврзете се повторно ако остане вака.';

  @override
  String firmwareBatteryTooLow(int level) {
    return 'Батеријата е на $level%. Наполнете го уредот најмалку до 30% пред ажурирање.';
  }

  @override
  String get startUpdate => 'Започни ажурирање';

  @override
  String get otaNotSupported => 'Овој фирмвер не може да се ажурира преку Wi-Fi.';

  @override
  String otaConnectFailed(String deviceName) {
    return 'Не може да се поврзе со $deviceName. Држете го вклучен и блиску, па обидете се повторно.';
  }

  @override
  String get otaUpdateUnavailable => 'Ова ажурирање моментално не е достапно. Обидете се подоцна.';

  @override
  String get otaStarting => 'Се започнува ажурирањето…';

  @override
  String get otaStartFailed =>
      'Ажурирањето не може да започне. Проверете го името и лозинката на Wi-Fi, па обидете се повторно.';

  @override
  String otaRebooting(String deviceName) {
    return '$deviceName се рестартира со новиот фирмвер.';
  }

  @override
  String get otaUpdateCancelled => 'Ажурирањето е откажано';

  @override
  String get cancelUpdate => 'Откажи ажурирање';

  @override
  String get otaKeepNearby =>
      'За време на ажурирањето држете го уредот вклучен и блиску и не ја затворајте апликацијата.';

  @override
  String get otaWifiConnecting => 'Поврзување со Wi-Fi…';

  @override
  String get otaWifiConnected => 'Поврзано со Wi-Fi';

  @override
  String get otaWifiFailed => 'Не може да се поврзе на Wi-Fi. Проверете го името на мрежата и лозинката.';

  @override
  String get otaDownloadFailed =>
      'Преземањето на фирмверот не успеа. Проверете ја Wi-Fi врската и обидете се повторно.';

  @override
  String get otaInstallFailed => 'Инсталацијата не успеа. Уредот сè уште е на тековниот фирмвер.';

  @override
  String otaUpdatedMessage(String deviceName) {
    return '$deviceName е ажуриран и сам ќе се рестартира.';
  }

  @override
  String get showPassword => 'Прикажи лозинка';

  @override
  String get hidePassword => 'Скриј лозинка';

  @override
  String get appNotFoundOrRemoved => 'Оваа апликација повеќе не е достапна';

  @override
  String get startupFailedTitle => 'Omi не можеше да се стартува';

  @override
  String get startupFailedMessage =>
      'Нешто тргна наопаку при стартувањето на Omi. Проверете ја вашата врска, а потоа обидете се повторно.';

  @override
  String get startupFailedConfigMessage =>
      'Оваа верзија на Omi има проблем со конфигурацијата. Не е проблем со вашиот уред. Контактирајте поддршка и вклучете ги деталите подолу.';

  @override
  String get discardRecordingTitle => 'Да се отфрли записот?';

  @override
  String get discardRecordingMessage =>
      'Вашиот гласовен примерок сè уште не е зачуван. Ако излезете сега, ќе биде отфрлен.';

  @override
  String get keepRecording => 'Продолжи со снимање';

  @override
  String get view => 'Прикажи';

  @override
  String appDataAccessTitle(String appName) {
    return 'Да се дозволи пристап на $appName?';
  }

  @override
  String appDataAccessMessage(String appName) {
    return '$appName ќе ги прима вашите разговори, спомени и снимки на серверот на својот развивач. Omi не е одговорен за тоа како тие податоци се користат таму.';
  }

  @override
  String appDisabledNamed(String appName) {
    return '$appName е оневозможена';
  }

  @override
  String appRatingCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count оценки',
      one: '1 оценка',
    );
    return '$_temp0';
  }

  @override
  String previewImageLabel(int index, int total) {
    return 'Слика од екран $index од $total';
  }

  @override
  String chatWithApp(String appName) {
    return 'Разговор со $appName';
  }

  @override
  String appSettingsLabel(String appName) {
    return 'Поставки на $appName';
  }

  @override
  String get appOptions => 'Опции на апликацијата';

  @override
  String get cancelSubscriptionKeepAccessMessage => 'Пристапот ќе остане до крајот на тековниот период на наплата.';

  @override
  String get chatSendMessage => 'Испрати порака';

  @override
  String get chatAddAttachment => 'Додај прилог';

  @override
  String get removeAttachment => 'Отстрани прилог';

  @override
  String get chatRemoveSelectedText => 'Отстрани цитиран текст';

  @override
  String get chatOfflineHint => 'Не сте поврзани. Поврзете се повторно за да испраќате пораки.';

  @override
  String get chatReplyFailed => 'Omi не можеше да одговори. Проверете ја врската и обидете се повторно.';

  @override
  String disableAppNamed(String appName) {
    return 'Оневозможи $appName';
  }

  @override
  String get whatWentWrong => 'Што тргна наопаку?';

  @override
  String get selectAReason => 'Изберете причина';

  @override
  String get submit => 'Испрати';

  @override
  String get feedbackReasonTooVerbose => 'Премногу опширно';

  @override
  String get feedbackReasonIncorrect => 'Неточно или измислено';

  @override
  String get feedbackReasonNotHelpful => 'Некорисно или ирелевантно';

  @override
  String get feedbackReasonIgnoredInstructions => 'Не ги следеше упатствата';

  @override
  String get additionalFeedbackOptional => 'Дополнителни коментари (незадолжително)';

  @override
  String get helpful => 'Корисно';

  @override
  String daySummaryForDate(String date) {
    return 'Резиме на денот · $date';
  }

  @override
  String get chatStarterYesterday => 'Што правев вчера?';

  @override
  String get chatStarterDoDifferently => 'Што можам да направам поинаку денес?';

  @override
  String get chatStarterTeachMe => 'Можеш ли да ме научиш нешто ново?';

  @override
  String get thinking => 'Размислувам';

  @override
  String get couldNotLoadWhatsNew => 'Новостите не можеа да се вчитаат';

  @override
  String get githubRepositoryUrl => 'URL на GitHub складиште';

  @override
  String get githubRepositoryUrlHint => 'Врска до складиштето со изворниот код на апликацијата';

  @override
  String get triggerEvents => 'Настани за активирање';

  @override
  String get noAppsInCategoryYet => 'Сè уште нема апликации во оваа категорија';

  @override
  String get scopes => 'Опсези';

  @override
  String get aiAppGeneratorBannerTitle => 'Направете апликација со ВИ со еден допир';

  @override
  String get refreshManifest => 'Освежи манифест';

  @override
  String versionLabel(String version) {
    return 'Верзија $version';
  }

  @override
  String appUsersCount(int count) {
    return '$count+ корисници';
  }

  @override
  String get discovery => 'Откритие';

  @override
  String get chatBlockShowMore => 'Прикажи повеќе';

  @override
  String get chatBlockShowLess => 'Прикажи помалку';

  @override
  String get triggerEvent => 'Настан за активирање';

  @override
  String get webhookUrl => 'URL на webhook';

  @override
  String get appHomeUrl => 'URL на почетната страница на апликацијата';

  @override
  String get authUrl => 'URL за автентикација';

  @override
  String get setupCompletedUrl => 'URL за завршено поставување';

  @override
  String get chatToolsManifestUrl => 'URL на манифестот со алатки за разговор';

  @override
  String get invalidWebhookUrlError => 'Внесете важечки URL на webhook';

  @override
  String get githubRepositoryUrlRequired => 'URL на GitHub складиштето е задолжителен';

  @override
  String get removeScreenshot => 'Отстрани снимка од екранот';

  @override
  String get addScreenshot => 'Додај снимка од екранот';

  @override
  String get aiGenRegenerateIcon => 'Повторно генерирај икона';

  @override
  String categoryAppCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count апликации',
      one: '1 апликација',
    );
    return '$_temp0';
  }

  @override
  String get generateDescription => 'Генерирај опис';

  @override
  String get selectImageFileTitle => 'Изберете датотека со слика';

  @override
  String get selectThumbnailImageTitle => 'Изберете сликичка';

  @override
  String get appIdNotFoundError => 'ID на апликацијата не е пронајден';

  @override
  String get manifestRefreshedSuccess => 'Манифестот е успешно освежен';

  @override
  String get manifestRefreshFailed => 'Неуспешно освежување на манифестот';

  @override
  String get captureRecordingsSheetTitle => 'Снимки од овој разговор';

  @override
  String get captureRecordingSeparate => 'Одвои…';

  @override
  String get captureRecordingSeparateTitle => 'Да се одвои ли оваа снимка?';

  @override
  String captureRecordingSeparateMessage(String recording) {
    return '$recording ќе се прикажува како посебен разговор и повеќе нема да се групира со овој настан.';
  }

  @override
  String get captureRecordingSeparateConfirm => 'Одвои';

  @override
  String get captureRecordingSeparateFailed => 'Одвојувањето не успеа. Обидете се повторно.';

  @override
  String get captureRecordingOpenFailed => 'Оваа снимка не можеше да се отвори.';

  @override
  String get captureRecordingViewing => 'Ја гледате оваа снимка';

  @override
  String captureRecordedBy(String devices) {
    return 'Снимено од $devices';
  }

  @override
  String get captureSourceDesktop => 'Компјутер';

  @override
  String get renameConversation => 'Преименувај';

  @override
  String captureRecordingsCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count снимки',
      one: '1 снимка',
    );
    return '$_temp0';
  }

  @override
  String get captureSourcePendant => 'Приврзок';

  @override
  String get conversationDeveloperTools => 'Алатки за програмери во разговорите';

  @override
  String get conversationDeveloperToolsDescription =>
      'Прикажи „Копирај ID на разговор“ и „Тестирај промпт“ во менито на разговорот';

  @override
  String participantsSummary(String name, int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'уште $count',
      many: 'уште $count',
      few: 'уште $count',
      one: 'уште 1',
    );
    return '$name + $_temp0';
  }

  @override
  String get recordingAndTranscription => 'Снимање и транскрипција';

  @override
  String get notificationsAndDisplay => 'Известувања и приказ';

  @override
  String get helpAndAbout => 'Помош и за апликацијата';

  @override
  String get speakerTagPromptTitle => 'Помогнете му на Omi да препознава гласови';

  @override
  String get speakerTagPromptIsThisYou => 'Дали ова бевте вие?';

  @override
  String speakerTagPromptIsThisPerson(String name) {
    return 'Дали ова е $name?';
  }

  @override
  String get speakerTagPromptWhoIsThis => 'Кој е ова?';

  @override
  String get speakerTagPromptThatsMe => 'Тоа сум јас';

  @override
  String get speakerTagPromptNotMe => 'Не сум јас';

  @override
  String get speakerTagPromptSomeoneNew => 'Некој нов';

  @override
  String get speakerTagPromptDontKnow => 'Некој што не го познавам';

  @override
  String get speakerTagPromptNotSure => 'Не сум сигурен';

  @override
  String get speakerTagPromptPlayClip => 'Пушти го исечокот';

  @override
  String get speakerTagPromptSaveVoicesTitle => 'Запомни ги гласовите на луѓето што ги именуваш';

  @override
  String get speakerTagPromptSaveVoicesBody =>
      'Omi чува краток примерок од гласот за да ги препознае следниот пат. Ова можете да го промените во секое време во Поставки.';

  @override
  String get speakerTagPromptThanks => 'Ви благодариме! Omi ќе ги препознава гласовите сè подобро.';

  @override
  String get speakerTagPromptNameHint => 'Име';

  @override
  String get speakerTagPromptClipUnavailable => 'Исечокот не може да се пушти';

  @override
  String get speakerTagPromptAnswerFailed => 'Не може да се зачува. Обидете се повторно.';

  @override
  String get voiceSettingsAskToTag => 'Барај од мене да означувам гласови';

  @override
  String get voiceSettingsAskToTagSubtitle =>
      'Од време на време, Omi прашува кој зборувал во вашите неодамнешни разговори';

  @override
  String get voiceSettingsSaveOthersSubtitle =>
      'Кога ќе именувате некого, Omi чува краток примерок од гласот за да го препознае следниот пат';

  @override
  String get leaveBlank => 'Оставете празно';

  @override
  String get mcpOAuthSetup =>
      'На claude.ai додадете прилагоден конектор и залепете ја URL-адресата на серверот. Ако Claude побара напреден OAuth Client ID, користете ја вредноста подолу и оставете ја тајната празна — никогаш не користете го вашиот MCP API клуч како OAuth тајна.';

  @override
  String get claudeCode => 'Claude Code';

  @override
  String get addToClaudeCodeConfig => 'Додај во ~/.claude.json';

  @override
  String get claudeDesktopConnectorSetup =>
      'На Claude Desktop → Settings → Connectors додадете прилагоден конектор и залепете ја URL-адресата на серверот. Ако Claude побара напреден OAuth Client ID, користете ја вредноста подолу и оставете ја тајната празна — никогаш не користете го вашиот MCP API клуч како OAuth тајна.';

  @override
  String get transcriptionUnavailableRecordingContinues =>
      'Транскрипциите се недостапни, снимањето продолжува на уредот и ќе биде обработено подоцна';

  @override
  String transcriptionsPendingFraction(int pending, int total) {
    return 'Чекаат транскрипции $pending/$total';
  }

  @override
  String get captureSourceCall => 'Повик';

  @override
  String get captureSourcePhoneMic => 'Микрофон на телефонот';

  @override
  String captureStatusWithSource(String status, String source) {
    return '$status · $source';
  }

  @override
  String get resume => 'Продолжи';

  @override
  String get finish => 'Заврши';

  @override
  String get pendantPausedResumesWhenYouFinish => 'Приврзокот е паузиран · продолжува кога ќе завршите';

  @override
  String get pendantIsListeningTitle => 'Вашиот приврзок слуша';

  @override
  String get oneSourceAtATime => 'Omi снима само од еден извор истовремено.';

  @override
  String get recordWithPhoneInstead => 'Наместо тоа, снимај со телефонот';

  @override
  String get pendantPausesUntilYouFinish => 'Приврзокот е паузиран додека не завршите';

  @override
  String get pendantPausesDuringCall => 'Приврзокот е паузиран за време на повикот';

  @override
  String get keepUsingPendant => 'Продолжи со приврзокот';

  @override
  String get recordWith => 'Снимај со';

  @override
  String get moreWaysToRecord => 'Повеќе начини за снимање';

  @override
  String get openCall => 'Отвори го повикот';

  @override
  String get captureRecoveryBannerTitle => 'Omi не испраќа звук';

  @override
  String get phoneRecordingBlockedByPendantBatch =>
      'Запрете Transcribe Later на привезокот пред да снимате со телефонот.';

  @override
  String get captureNotTranscribing => 'Нема транскрипција';

  @override
  String get captureAudioSavedTranscribesLater => 'Аудиото е зачувано, транскрипција подоцна';

  @override
  String get captureBannerTryReconnect => 'Обиди се да поврзеш повторно';

  @override
  String get captureBannerRetrySync => 'Повтори ја синхронизацијата';

  @override
  String get captureWedgeBleExplanation =>
      'Bluetooth-врската со вашиот Omi застана, така што звукот не стига до апликацијата. Omi продолжува да снима на уредот и ќе се синхронизира кога ќе се врати врската. Обидот повторно ја воспоставува врската; ако продолжува да не успева, проверете го уредот во Поставки > Уред.';

  @override
  String get captureConnecting => 'Се поврзува…';

  @override
  String get captureNoAudioDetail => 'Привесоката е поврзана, но никој звук не стигнува до вашиот телефон';

  @override
  String get captureIngressNeedsReconnect => 'Аудиото не стига до апликацијата — повторно поврзете го Omi';

  @override
  String get captureIngressNeedsReconnectExplanation =>
      'Апликацијата повеќе не може да прима аудио од уредот Omi и не успеа автоматски да ја обнови врската. Исклучете и повторно поврзете го уредот — од поставките за уред или со гаснење и палење. Аудиото зачувано на уредот ќе се синхронизира подоцна.';

  @override
  String get captureStillRecording => 'Снимањето продолжува';

  @override
  String get captureMicInUseElsewhere => 'Микрофонот го користи друга апликација';

  @override
  String get captureMicInterruptedDetail =>
      'Повик или друга апликација го презеде микрофонот, па Omi моментално не слуша. Omi ќе продолжи сам кога микрофонот ќе се ослободи. Сè што е снимено досега е безбедно.';

  @override
  String get captureCustomSttUnreachableDetail =>
      'Вашата прилагодена услуга за говор во текст не е достапна. Omi го чува аудиото на овој телефон и ќе го испрати кога услугата ќе се врати. Ништо не се губи.';

  @override
  String get captureStarting => 'Се стартува…';

  @override
  String get capturePhoneStorageFull => 'Меморијата на телефонот е полна';

  @override
  String get captureStorageAlmostFull => 'Меморијата е речиси полна';

  @override
  String participantsSummaryUncounted(String name) {
    return '$name и други';
  }

  @override
  String get deviceOnboardingVoiceReplyTitle => 'Слушнете ги одговорите на Omi';

  @override
  String get deviceOnboardingVoiceReplySample => 'Разбрано. Вашиот следен состанок започнува за дваесет минути.';

  @override
  String get deviceOnboardingAllSetTitle => 'Сè е подготвено';

  @override
  String get deviceOnboardingAllSetSubtitle => 'Допрете ред за да го прегледате или промените.';

  @override
  String get deviceOnboardingAllSetSinglePressBadge => '1×';

  @override
  String get deviceOnboardingAllSetDoublePressBadge => '2×';

  @override
  String get deviceOnboardingVoiceReplySubtitle =>
      'Кога прашувате со копчето, Omi може гласно да го прочита својот одговор.';

  @override
  String get deviceOnboardingVoiceReplyPreviewIdle => 'Слушнете го вашиот последен одговор';

  @override
  String get deviceOnboardingVoiceReplyPreviewPlaying => 'Се репродуцира вашиот последен одговор...';

  @override
  String deviceOnboardingVoiceReplyPreviewThroughDevice(String device) {
    return 'Преку $device';
  }

  @override
  String get deviceOnboardingVoiceReplyPreviewThroughPhoneSpeaker => 'Преку звучникот на телефонот';

  @override
  String get deviceOnboardingVoiceReplyPreviewThroughCurrentOutput => 'Преку тековниот аудио излез';

  @override
  String get deviceOnboardingVoiceReplyOffDescription => 'Одговорите остануваат на екранот. Ништо не се зборува.';

  @override
  String get deviceOnboardingVoiceReplyHeadphonesDescription =>
      'Приватен. Зборува само преку AirPods, Bluetooth или жични слушалки.';

  @override
  String get deviceOnboardingVoiceReplyAlwaysDescription =>
      'Го користи звучникот на телефонот кога нема поврзани слушалки.';

  @override
  String get deviceOnboardingVoiceReplyStatusOff => 'Omi ќе молчи. Одговорите сè уште се појавуваат во апликацијата.';

  @override
  String deviceOnboardingVoiceReplyStatusHeadphonesConnected(String device) {
    return '$device поврзани. Omi ќе зборува овде.';
  }

  @override
  String get deviceOnboardingVoiceReplyStatusHeadphonesDisconnected =>
      'Нема поврзани слушалки. Omi останува нечујно додека не поврзете некои.';

  @override
  String deviceOnboardingVoiceReplyStatusAlwaysHeadphones(String device) {
    return 'Се репродуцира преку $device.';
  }

  @override
  String get deviceOnboardingVoiceReplyStatusAlwaysSpeaker => 'Репродуцира гласно преку звучникот на телефонот.';

  @override
  String deviceOnboardingVoiceReplySettingsHint(String settings, String voiceResponse) {
    return 'Можете да го промените ова во секое време во $settings › $voiceResponse';
  }

  @override
  String deviceOnboardingAllSetReplayHint(String settings, String deviceSettings, String deviceTutorial) {
    return 'Повторете ја оваа турнеја во секое време во $settings › $deviceSettings › $deviceTutorial';
  }

  @override
  String get deviceOnboardingVoiceReplyGenericHeadphones => 'Слушалки';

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
  String get usageMinutes => 'минути';

  @override
  String get usageWords => 'Words';

  @override
  String get usageTasks => 'Задачи';

  @override
  String get usageMonth => 'Овој месец';

  @override
  String get usageYear => 'Оваа година';

  @override
  String get usageAll => 'Целото време';

  @override
  String get usageNow => 'now';

  @override
  String get usageChatThisMonth => 'Chat this month';

  @override
  String get appearance => 'Изглед';

  @override
  String get appearanceSystem => 'Систем';

  @override
  String get appearanceLight => 'Светло';

  @override
  String get appearanceDark => 'Темно';

  @override
  String get chatDiscardRecording => 'Отфрли';

  @override
  String get voiceQuestionNoSpeech => 'Не разбрав — обидете се повторно';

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
  String get searchPeople => 'Пребарај луѓе';

  @override
  String addQueryAsNewPerson(String query) {
    return 'Додај „$query“ како ново лице';
  }

  @override
  String showAllPeople(int count) {
    return 'Прикажи сите луѓе ($count)';
  }

  @override
  String chatGreeting(String name) {
    return 'Здраво $name, прашај што сакаш';
  }

  @override
  String get activity => 'Активност';

  @override
  String get places => 'Места';

  @override
  String get recaps => 'Резимеа';

  @override
  String get recent => 'Неодамнешни';

  @override
  String get searchPartialFailure => 'Некои резултати не можеа да се вчитаат';

  @override
  String get peopleSearchPlaceholder => 'Пребарај луѓе';

  @override
  String get peopleNotHeardYet => 'Сè уште не е слушнато';

  @override
  String get peopleRecent => 'Неодамнешни';

  @override
  String get deletePeopleMessage =>
      'Ова ги отстранува нивните гласовни примероци и не може да се врати. Нивните реплики во минатите разговори стануваат безимени говорници.';

  @override
  String get personTalkTime => 'Време на говор';

  @override
  String get personLastHeard => 'Последно слушано';

  @override
  String deletePeopleTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Избриши $count лица?',
      one: 'Избриши 1 лице?',
    );
    return '$_temp0';
  }

  @override
  String get peopleFilterNeedsVoice => 'Потребен глас';

  @override
  String peopleCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Луѓе: $count',
      one: '1 личност',
    );
    return '$_temp0';
  }

  @override
  String get noMatchingPeople => 'Нема соодветни луѓе';

  @override
  String get deselectAll => 'Поништи ги сите';

  @override
  String get voiceRecognitionSettings => 'Препознавање глас';

  @override
  String get greetingMorning => 'Добро утро';

  @override
  String get greetingAfternoon => 'Добар ден';

  @override
  String get greetingEvening => 'Добра вечер';

  @override
  String greetingWithName(String greeting, String name) {
    return '$greeting, $name';
  }

  @override
  String get whatDoYouWantToKnow => 'Што сакате да знаете?';

  @override
  String get askSuggestDecide => 'Што одлучив денес?';

  @override
  String get askSuggestOwe => 'Што уште им должам на луѓето?';

  @override
  String get askSuggestNotice => 'Што забележа Omi?';

  @override
  String get pastChats => 'Претходни разговори';

  @override
  String get newChat => 'Нов разговор';

  @override
  String get startFresh => 'Почни одново';

  @override
  String get noPastChats => 'Вашите разговори со Omi се прикажуваат тука.';

  @override
  String get deleteChatQuestion => 'Да се избрише овој разговор?';

  @override
  String get deleteChatMessage => 'Трајно исчезнува од претходните разговори.';

  @override
  String get deleteChat => 'Избриши разговор';

  @override
  String get appsAskWith => 'Прашај го Omi со';

  @override
  String conversationsTodayCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count разговори денес.',
      one: '1 разговор денес.',
      zero: 'Денес нема разговори.',
    );
    return '$_temp0';
  }

  @override
  String get meetingScreenshotsTitle => 'Што имаше на екранот';

  @override
  String get meetingScreenshotFallbackCaption => 'Слика од екранот од овој состанок';

  @override
  String get deleteMeetingScreenshotTitle => 'Да се избрише сликата од екранот?';

  @override
  String get deleteMeetingScreenshotMessage =>
      'Ова ја отстранува сликата од екранот од белешката на овој состанок. Не може да се врати.';

  @override
  String get conversationSummaryFailed => 'Резимето не успеа';

  @override
  String get reconnectionsRecent => 'Повторни поврзувања (последните 7 дена)';

  @override
  String get failedConnections => 'Неуспешни поврзувања';

  @override
  String get failedConnectionsRecent => 'Неуспешни поврзувања (последните 7 дена)';

  @override
  String diagnosticsCountSincePairing(int count) {
    return '$count од спарувањето';
  }

  @override
  String get peopleFilterLowConfidence => 'Ниска сигурност';

  @override
  String get peopleFilterPinned => 'Закачени';

  @override
  String peoplePinnedCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count закачени',
      one: '1 закачен',
    );
    return '$_temp0';
  }

  @override
  String get confidenceConfirmed => 'Потврдено';

  @override
  String get confidenceLikely => 'Веројатно';

  @override
  String get confidenceUnverified => 'Непотврдено';

  @override
  String confidenceMeterLabel(String level) {
    return 'Сигурност: $level';
  }

  @override
  String confidenceReasonLabeled(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Означивте $count пати',
      one: 'Означивте еднаш',
    );
    return '$_temp0';
  }

  @override
  String confidenceReasonPicked(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Избрано во $count предлози',
      one: 'Избрано во 1 предлог',
    );
    return '$_temp0';
  }

  @override
  String confidenceReasonAutoConfirmed(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Потврдивте $count автоматски ознаки',
      one: 'Потврдивте 1 автоматска ознака',
    );
    return '$_temp0';
  }

  @override
  String get confidenceReasonAutoOnly => 'Автоматски означено, сè уште не е потврдено';

  @override
  String get confidenceReasonNeverConfirmed => 'Никогаш потврдено';

  @override
  String get confidenceReasonCorrected => 'Го поправивте неговото совпаѓање';

  @override
  String get confidenceReasonVoiceReady => 'гласот е зачуван';

  @override
  String get confidenceReasonNeedsVoice => 'сè уште нема примерок од глас';

  @override
  String get confidenceReasonNotHeard => 'сè уште не е слушнат';

  @override
  String get confidenceSheetTitle => 'Сигурност';

  @override
  String confidenceSummaryConfirmed(String name) {
    return 'Omi го препознава гласот на $name, а вие го потврдивте.';
  }

  @override
  String confidenceSummaryLikely(String name) {
    return 'Omi обично го препознава гласот на $name, но вие сте го потврдиле само неколку пати.';
  }

  @override
  String confidenceSummaryUnverified(String name) {
    return 'Сè уште не сте ја означиле или потврдиле $name, па Omi не е сигурен дека го познава нивниот глас.';
  }

  @override
  String get confidenceEvidenceHeader => 'Докази';

  @override
  String evidenceManualLabels(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Означено од вас во $count разговори',
      one: 'Означено од вас во 1 разговор',
    );
    return '$_temp0';
  }

  @override
  String evidenceCardConfirms(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Да на $count предлози',
      one: 'Да на 1 предлог',
    );
    return '$_temp0';
  }

  @override
  String evidenceCardPicks(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Избрано во $count предлози',
      one: 'Избрано во 1 предлог',
    );
    return '$_temp0';
  }

  @override
  String evidenceAutoConfirmed(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Потврдивте $count автоматски ознаки',
      one: 'Потврдивте 1 автоматска ознака',
    );
    return '$_temp0';
  }

  @override
  String evidenceAutoCorrected(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Променивте $count автоматски ознаки на друга личност',
      one: 'Променивте 1 автоматска ознака на друга личност',
    );
    return '$_temp0';
  }

  @override
  String evidenceAutoUnconfirmed(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count автоматски ознаки сè уште не се потврдени',
      one: '1 автоматска ознака сè уште не е потврдена',
    );
    return '$_temp0';
  }

  @override
  String get evidenceVoiceReady => 'Примерокот од гласот е подготвен';

  @override
  String get evidenceNoVoice => 'Сè уште нема примерок од глас';

  @override
  String get evidenceNotHeard => 'Сè уште не е слушнат во разговор';

  @override
  String get evidenceNothing => 'Сè уште не сте го означиле ниту потврдиле';

  @override
  String get effectCountsALot => 'Многу помага';

  @override
  String get effectCounts => 'Помага';

  @override
  String get effectCountsALittle => 'Малку помага';

  @override
  String get effectBarelyCounts => 'Едвај помага';

  @override
  String get effectCountsAgainst => 'Штети';

  @override
  String get effectNeeded => 'Потребно за да биде потврдено';

  @override
  String get confidenceToReachConfirmed => 'За да стане потврдено';

  @override
  String confidenceNextVoice(String name) {
    return 'На Omi му треба и примерок од гласот на $name. Означете го со вклучено „Запомни гласови“.';
  }

  @override
  String confidenceIsConfirmed(String name) {
    return '$name е Потврдено. Не треба да правите ништо друго.';
  }

  @override
  String get confidenceFootnote =>
      'Ознаките и потврдите од вас се најважни. Автоматските ознаки имаат мала тежина додека не ги потврдите.';

  @override
  String get personWhyConfidence => 'Зошто?';

  @override
  String pinPersonTitle(String name) {
    return 'Закачи $name';
  }

  @override
  String get pinAction => 'Закачи';

  @override
  String get unpinAction => 'Откачи';

  @override
  String personPinnedToast(String name) {
    return '$name е закачен';
  }

  @override
  String personUnpinnedToast(String name) {
    return '$name е откачен';
  }

  @override
  String whyConfidenceMenu(String level) {
    return 'Зошто $level?';
  }

  @override
  String deletePersonNamedTitle(String name) {
    return 'Да се избрише $name?';
  }

  @override
  String deletePinnedPersonMessage(String name) {
    return '$name е закачен. Примероците од гласот се отстрануваат, Omi престанува да го препознава, а во претходните транскрипти се појавува како неименуван говорник. Ова не може да се врати.';
  }

  @override
  String deleteNamedPerson(String name) {
    return 'Избриши $name';
  }

  @override
  String cleanUpUnsureCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count лица за кои Omi не е сигурен',
      one: '1 лице за кое Omi не е сигурен',
    );
    return '$_temp0';
  }

  @override
  String get cleanUpBannerBody =>
      'Најчесто погрешно слушнати имиња. Прегледајте ги и отстранете ги оние што не се вистински.';

  @override
  String get reviewAction => 'Прегледај';

  @override
  String get cleanUpTitle => 'Чистење';

  @override
  String cleanUpLead(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          'Omi не е сигурен за овие $count лица. Повеќето се имиња погрешно слушнати од транскрипти. Отштиклирајте ги оние што сакате да ги задржите.',
      one: 'Omi не е сигурен за ова лице. Отштиклирајте го за да го задржите.',
    );
    return '$_temp0';
  }

  @override
  String get cleanUpPinnedNote => 'Закачените луѓе никогаш не се вклучени во чистењето.';

  @override
  String deletePeopleCountAction(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Избриши $count луѓе',
      one: 'Избриши 1 лице',
    );
    return '$_temp0';
  }

  @override
  String peopleDeletedToast(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Избришани $count луѓе',
      one: 'Избришано 1 лице',
    );
    return '$_temp0';
  }

  @override
  String get cleanUpNothingTitle => 'Нема што да се чисти';

  @override
  String get cleanUpNothingMessage => 'Omi моментално не е несигурен за никого.';

  @override
  String get selectAllSkipsPinned =>
      '„Избери сè“ ги прескокнува закачените луѓе. Избришете ги еден по еден од нивната страница.';

  @override
  String get pinnedNotSelectable => 'Закачен, не може да се избере';

  @override
  String get ignoredVoicesTitle => 'Игнорирани гласови';

  @override
  String get ignoredVoicesSubtitle => 'ТВ, подкасти и други гласови што сте ги означиле како „Не е лице“';

  @override
  String get ignoredVoicesEmpty => 'Нема игнорирани гласови';

  @override
  String get restoreAction => 'Врати';

  @override
  String get voiceRestoredToast => 'Omi може повторно да праша за овој глас';

  @override
  String get speakerTagPromptSomeoneElse => 'Некој друг…';

  @override
  String get speakerTagPromptNotAPerson => 'Не е лице';

  @override
  String get speakerTagPromptNotSureAction => 'Не сум сигурен';

  @override
  String get speakerTagPromptThatsMeAction => 'Тоа сум јас';

  @override
  String get speakerTagPromptClosestVoices => 'Најблиски гласови';

  @override
  String get speakerTagPromptRecentPeople => 'Луѓе со кои неодамна разговаравте';

  @override
  String get voiceMatchClose => 'Блиско совпаѓање';

  @override
  String get voiceMatchPossible => 'Можно совпаѓање';

  @override
  String get voiceMatchWeak => 'Слабо совпаѓање';

  @override
  String voiceMatchMeterLabel(String level) {
    return 'Совпаѓање на глас: $level';
  }

  @override
  String get speakerTagPromptHintIdentify => 'Вашиот одговор му помага на Omi да го препознае овој глас следниот пат.';

  @override
  String get speakerTagPromptHintOwner => 'Вашиот одговор го означува само пуштениот извадок.';

  @override
  String speakerTagPromptSavedAs(String name) {
    return 'Зачувано како $name';
  }

  @override
  String get speakerTagPromptSavedAsYou => 'Зачувано како вие';

  @override
  String get speakerTagPromptIgnoredNote => 'Omi повеќе нема да праша за овој глас';

  @override
  String speakerTagPromptLabeledToast(String name) {
    return 'Означено како $name';
  }

  @override
  String get speakerTagPromptLabeledYouToast => 'Означено како вие';

  @override
  String get speakerTagPromptNotAPersonToast => 'Означено како не е лице';

  @override
  String get speakerTagPromptRejectedToast => 'Ознаката е отстранета';

  @override
  String get whoIsItTitle => 'Кој е?';

  @override
  String get newPersonEllipsis => 'Ново лице…';

  @override
  String addNamedPersonAction(String name) {
    return 'Додај „$name“';
  }

  @override
  String get everyoneHeader => 'Сите';

  @override
  String speakerSuggestionChip(String name) {
    return '$name?';
  }

  @override
  String get speakerSuggestionAppliesToSpeaker => 'Важи за секоја реплика од овој говорник';

  @override
  String get collapseAction => 'Собери';

  @override
  String get speakerTagPromptNotMeAction => 'Не сум јас';

  @override
  String confidenceNextLabels(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Означете ги во уште $count разговори.',
      one: 'Означете ги во уште 1 разговор.',
    );
    return '$_temp0';
  }

  @override
  String siriShortcutsSetupHint(String askPhrase, String questionPhrase) {
    return 'Вклучете Omi во Кратенки → Siri. Кажете „$askPhrase“ или „$questionPhrase“, а потоа поставете го вашето прашање.';
  }

  @override
  String siriShortcutsSearchHint(String searchPhrase) {
    return ' Може да кажете и „$searchPhrase for what I did today“.';
  }

  @override
  String get updateOmi => 'Ажурирај го Omi';

  @override
  String updateVersionReady(String version) {
    return 'Верзијата $version е подготвена';
  }

  @override
  String updateReadyToast(String version) {
    return 'Omi $version е подготвен';
  }

  @override
  String get updateAvailableTitle => 'Достапно е ажурирање';

  @override
  String get updateAvailableMessage => 'Нова верзија на Omi е подготвена, со поправки и подобрувања.';

  @override
  String get updateRequiredTitle => 'Потребно е ажурирање';

  @override
  String get updateRequiredMessage =>
      'Оваа верзија на Omi веќе не е поддржана. Ажурирајте за да продолжите со снимање и синхронизација.';

  @override
  String get exportingAllData =>
      'Вашите податоци се извезуваат… Држете го Omi отворено; за големи сметки може да треба неколку минути.';

  @override
  String transcriptSpeakerCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count говорници',
      one: '1 говорник',
    );
    return '$_temp0';
  }

  @override
  String get autoRemoveSyncedCopiesTitle => 'Автоматски отстранувај синхронизирани копии';

  @override
  String autoRemoveSyncedCopiesDays(int days) {
    return 'Синхронизираните копии се бришат по $days дена';
  }

  @override
  String autoRemoveSyncedCopiesDescription(int days) {
    return 'Ги брише локалните копии $days дена по синхронизацијата. Облачните копии се задржуваат.';
  }

  @override
  String speakerLabelLinesLabeled(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Означени се $count линии',
      one: 'Означена е 1 линија',
    );
    return '$_temp0';
  }

  @override
  String speakerLabelVoiceStatus(String state) {
    String _temp0 = intl.Intl.selectLogic(
      state,
      {
        'learned': 'Гласот е научен',
        'pending': 'Се учи гласот…',
        'disabled': 'Зачувувањето на глас е исклучено',
        'other': 'Гласот сѐ уште не е научен',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerLabelVoiceDetail(String state, String name) {
    String _temp0 = intl.Intl.selectLogic(
      state,
      {
        'learned': 'Omi ќе препознае $name следниот пат.',
        'pending': 'Ова трае неколку секунди.',
        'disabled': 'Вклучете го зачувувањето на гласови во Поставки за Omi да може да препознава $name.',
        'other': 'На Omi му треба појасен говор од $name и ќе продолжи да се обидува.',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerLabelEarlierMatches(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Пронајден во $count претходни разговори',
      one: 'Пронајден во 1 претходен разговор',
    );
    return '$_temp0';
  }

  @override
  String speakerLabelText(String part, String name) {
    String _temp0 = intl.Intl.selectLogic(
      part,
      {
        'likely': 'Веројатно',
        'soundsLike': 'Звучи како $name',
        'notPerson': 'Не е $name',
        'alsoTitle': 'Дали и ова е $name?',
        'alsoBody': 'Omi го најде истиот глас во претходни разговори.',
        'confirmed': 'Ја потврдивте оваа ознака',
        'other': 'Прегледај',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerLabelTalkTime(String duration) {
    return '$duration од овој глас';
  }

  @override
  String get findDeviceNoneTitle => 'Не можевме да го најдеме вашиот Omi';

  @override
  String get findDeviceNoneMessage => 'Вклучете го и држете го близу до телефонот.';

  @override
  String get startupFailedDetails => 'Детали';

  @override
  String get couldNotLoadApiKeys => 'API клучевите не можеа да се вчитаат.';

  @override
  String get speakerTagPromptNoAction => 'Не…';

  @override
  String get diagnosticsRightNow => 'Моментално';

  @override
  String get diagnosticsLast7Days => 'Последните 7 дена';

  @override
  String get diagnosticsConnectedFor => 'Поврзано';

  @override
  String get diagnosticsVerdictReconnects => 'Самостојно повторно се поврзува';

  @override
  String diagnosticsVerdictReconnectsDetail(String duration) {
    return 'Кратки прекини, секој пат се враќа за околу $duration';
  }

  @override
  String get diagnosticsVerdictNoDrops => 'Без прекини оваа недела';

  @override
  String get diagnosticsVerdictTrouble => 'Проблеми со поврзувањето';

  @override
  String diagnosticsVerdictTroubleDetail(int count) {
    return 'Неуспешни поврзувања во последните 24 часа: $count';
  }

  @override
  String get diagnosticsDrops => 'Прекини';

  @override
  String diagnosticsDropsPerHour(int count) {
    return 'околу $count на час';
  }

  @override
  String get diagnosticsLongestGap => 'Најдолг прекин';

  @override
  String diagnosticsSincePairingSummary(int drops, int failed) {
    return 'Од спарувањето: $drops повторни поврзувања, $failed неуспешни поврзувања.';
  }

  @override
  String diagnosticsLastDuration(String duration) {
    return 'Последните $duration';
  }

  @override
  String get chatReplyOffline => 'Не може да се воспостави врска. Проверете ја врската и обидете се повторно.';

  @override
  String get chatReplyServerError => 'Нешто тргна наопаку од наша страна. Обидете се повторно.';

  @override
  String get chatReplyTimeout => 'Одговорот траеше предолго. Обидете се повторно.';

  @override
  String get chatReplyNotSignedIn => 'Не сте најавени. Најавете се и обидете се повторно.';

  @override
  String get chatAppsLoadFailed => 'Не може да се вчитаат апликациите за разговор. Обидете се повторно.';

  @override
  String get assistantVoiceSettingsTitle => 'Глас';

  @override
  String get assistantVoice => 'Глас на асистентот';

  @override
  String get voiceSharedAcrossDevices => 'Вашиот избор на глас се споделува меѓу мобилен и десктоп.';

  @override
  String get readChatRepliesAloud => 'Читај ги одговорите од разговорот наглас';

  @override
  String get readChatRepliesAloudDescription => 'Зборува само кога \"Гласовен одговор\" дозволува.';

  @override
  String get voicePreviewSample => 'Здраво, јас сум Omi. Ова е мојот глас.';

  @override
  String get peopleStatsIncomplete => 'Бројките може да се нецелосни.';

  @override
  String get previousDay => 'Претходен ден';

  @override
  String get nextDay => 'Следен ден';

  @override
  String noTasksOnDate(Object date) {
    return 'Нема задачи на $date';
  }

  @override
  String get reprocessingConversationProgress => 'Разговорот повторно се обработува…';

  @override
  String get conversationReprocessed => 'Разговорот е ажуриран';

  @override
  String get loadingTranscript => 'Се вчитува транскриптот…';

  @override
  String get transcriptLoadFailed => 'Транскриптот не можеше да се вчита.';

  @override
  String get processingConversationProgress => 'Разговорот се обработува…';

  @override
  String get conversationProcessingFailedMessage => 'Овој разговор не можеше да се обработи.';

  @override
  String get waitForReprocessing => 'Почекајте да заврши повторната обработка.';

  @override
  String get unnamedSpeakerLabel => 'Говорувач';

  @override
  String get unresolvedSpeakersNotice =>
      'Ознаките на говорниците можеби не се совпаѓаат низ снимките во овој разговор.';

  @override
  String get unresolvedSpeakersTitle => 'За ознаките на говорници';

  @override
  String get unresolvedSpeakersMessage =>
      'Omi не можеше да ги разликува другите гласови низ снимките. Допрете ознака на говорник за да именувате кој зборува.';

  @override
  String get nameSpeakerTitle => 'Именувај говорник';

  @override
  String get playbackPreparingAudio => 'Се подготвува аудио…';

  @override
  String get playbackBackToCurrent => 'Назад кон тековното';

  @override
  String get playbackAudioUnavailable => 'Аудиото не е достапно';

  @override
  String get playbackAudioLoadFailed => 'Аудиото не можеше да се вчита';

  @override
  String get playbackAudioNetworkFailed => 'Проверете ја врската';

  @override
  String get dismiss => 'Сокриј';

  @override
  String get showOnLockScreen => 'Прикажи на заклучениот екран';

  @override
  String get accountDeletionInProgressSignInAgain =>
      'Оваа сметка се брише. Најавете се со друга сметка или почекајте неколку минути и обидете се повторно.';

  @override
  String get onboardingSetupTitle => 'Го подесуваме вашиот Omi';

  @override
  String get onboardingSetupSubtitle => 'Дајте му на Omi момент да се прилагоди';

  @override
  String get onboardingSetupStepWorkspace => 'Го подготвуваме вашиот работен простор';

  @override
  String get onboardingSetupStepLanguage => 'Ја прилагодуваме транскрипцијата на вашиот јазик';

  @override
  String get onboardingSetupStepMemory => 'Ја подесуваме вашата меморија';

  @override
  String get onboardingSetupStepDevices => 'Ги поврзуваме вашите уреди';

  @override
  String get onboardingSetupStepPersonalize => 'Го персонализираме вашето искуство';

  @override
  String get onboardingRatingPromptTitle => 'Дали уживате во Omi?';

  @override
  String get onboardingRatingPromptYes => 'Да';

  @override
  String get onboardingRatingPromptNo => 'Не';

  @override
  String get partialRecording => 'Делумна снимка';

  @override
  String get importTranscriptFiles => 'Датотеки со транскрипти';

  @override
  String get importTranscriptFilesDescription => 'Изберете SRT, VTT или TXT транскрипти или ZIP со нив';

  @override
  String get importTooManyAttempts => 'Моментално има премногу увезувања. Обидете се повторно подоцна.';

  @override
  String get importFileTooLarge => 'Оваа датотека е преголема за увезување.';

  @override
  String get importUnsupportedFileType => 'Овој тип на датотека не може да се увезе.';

  @override
  String get reviewTitle => 'Преглед';

  @override
  String get reviewEntryTitle => 'Прашања за вас';

  @override
  String reviewRemaining(int count) {
    return 'Преостануваат $count';
  }

  @override
  String get reviewQuestionSpeaker => 'Кој го рече ова?';

  @override
  String reviewQuestionSamePerson(String name) {
    return 'Истата личност како „$name“?';
  }

  @override
  String get reviewSpellingContext => 'Контекст на разговорот';

  @override
  String get reviewQuestionSpelling => 'Како се пишува ова?';

  @override
  String get reviewPlayClip => 'Пушти клип';

  @override
  String get reviewStopClip => 'Запри клип';

  @override
  String get reviewOpenDetailsHint => 'Ги отвора деталите';

  @override
  String get reviewAnswerMe => 'Јас';

  @override
  String get reviewAnswerOther => 'Друго';

  @override
  String get reviewAddTask => 'Додај задача';

  @override
  String get reviewAnswerFailed => 'Одговорот не можеше да се зачува. Обидете се повторно.';

  @override
  String reviewAnswersConversations(int count) {
    return 'Овој одговор означува разговори: $count';
  }

  @override
  String get reviewUnknownSpeaker => 'Непознат говорник';

  @override
  String get reviewNewPersonName => 'Нивното име';

  @override
  String get reviewSomeoneElse => 'Некој друг…';

  @override
  String get reviewConfirm => 'Потврди';

  @override
  String reviewConfirmPerson(String name) {
    return 'Потврди $name';
  }

  @override
  String get reviewNotSure => 'Не сум сигурен';

  @override
  String get reviewOpenConversation => 'Разговор';

  @override
  String get reviewTaskField => 'Задача';

  @override
  String get reviewDue => 'Рок';

  @override
  String get reviewNoDate => 'Нема';

  @override
  String get reviewProject => 'Проект';

  @override
  String get reviewReasonAlreadyDone => 'Веќе завршено';

  @override
  String get reviewReasonNotMine => 'Не е моја';

  @override
  String get reviewReasonNotUseful => 'Не е корисно';

  @override
  String get reviewYesMerge => 'Да, спои';

  @override
  String reviewConversationCount(int count) {
    return 'Разговори: $count';
  }

  @override
  String get reviewSpellingCustom => 'Внесете';

  @override
  String get reviewLoadFailed => 'Вашите прашања не можеа да се вчитаат.';

  @override
  String get reviewCaughtUpTitle => 'Нема на што да одговорите';

  @override
  String get reviewCaughtUpBody => 'Omi ќе прашува овде само кога ќе ви затреба.';

  @override
  String get reviewRecentChanges => 'Неодамнешни промени';

  @override
  String get reviewChangeAfter => 'По';

  @override
  String get reviewChangeBefore => 'Пред';

  @override
  String get reviewChangeRemoved => 'Отстрането од активната листа';

  @override
  String get reviewChangesIntro => 'Што Omi сам го промени во последните 30 дена. Вратете сè што изгледа погрешно.';

  @override
  String get reviewChangeUndone => 'Вратено. Omi нема да го повтори тоа сам.';

  @override
  String get reviewChangeFailed => 'Промената не можеше да се ажурира. Обидете се повторно.';

  @override
  String get reviewChangesLoadFailed => 'Неодамнешните промени не можеа да се вчитаат.';

  @override
  String get reviewNoChangesTitle => 'Сѐ уште нема промени';

  @override
  String get reviewNoChangesBody => 'Кога Omi ќе ги среди вашите белешки, промените ќе се појават овде.';

  @override
  String get reviewChangesSectionTerms => 'Имиња и поими';

  @override
  String get reviewChangesSectionTitles => 'Наслови и резимеа';

  @override
  String get reviewChangesSectionOther => 'Други промени';

  @override
  String get reviewChangeUndoAll => 'Поништи ги сите';

  @override
  String get reviewChangeViewConversation => 'Види разговор';

  @override
  String reviewChangesUndoPartial(int failed, int total) {
    return 'Не успеа поништувањето на $failed од $total. Обидете се повторно.';
  }

  @override
  String get reviewShowMore => 'Прикажи повеќе';

  @override
  String get entityKeptCurrent => 'Го одржува ажурно Omi';

  @override
  String get entityNotRight => 'Не е точно?';

  @override
  String get entityCorrectionTitle => 'Што не е точно?';

  @override
  String get entityCorrectionHint => 'Кажете му на Omi што да поправи';

  @override
  String get entityCorrectionSaved => 'Благодарам. Omi ќе го поправи.';

  @override
  String get entityCorrectionFailed => 'Исправката не можеше да се испрати. Обидете се повторно.';

  @override
  String get entityLoadFailed => 'Оваа страница не можеше да се вчита.';

  @override
  String get entityProject => 'Проект';

  @override
  String get entityProjects => 'Проекти';

  @override
  String get entityDecisions => 'Одлуки';

  @override
  String get entityOpenTasks => 'Отворени задачи';

  @override
  String get entityOpenThreads => 'Отворени теми';

  @override
  String entityWaitingOn(String name) {
    return 'Се чека $name';
  }

  @override
  String entityDue(String date) {
    return 'Рок: $date';
  }

  @override
  String get entityWhatOmiKnows => 'Што знае Omi';

  @override
  String get entityRecentConversations => 'Неодамнешни разговори';

  @override
  String get tasksNoProject => 'Без проект';

  @override
  String get tasksGroupByProject => 'Групирај по проект';

  @override
  String get tasksGroupByDate => 'Групирај по датум';

  @override
  String get dreamReportTitle => 'Извештај на Dream';

  @override
  String get dreamReportLiveBanner =>
      'Dream ги применува овие промени самиот. Секоја може да ја поништите во Неодамнешни промени.';

  @override
  String get dreamReportRunNow => 'Стартувај сега';

  @override
  String get dreamReportRunLimit => 'Денес нема повеќе рачни стартувања';

  @override
  String get dreamReportRunInProgress => 'Веќе е во тек едно извршување. Обидете се повторно по минута.';

  @override
  String get dreamReportRunFailed => 'Dream не можеше да се стартува. Обидете се повторно.';

  @override
  String get dreamReportIdle => 'Засега нема ништо ново за преглед.';

  @override
  String get dreamReportLoadFailed => 'Извештајот на Dream не можеше да се вчита.';

  @override
  String get dreamReportEmptyTitle => 'Сè уште нема извршувања';

  @override
  String get dreamReportEmptyBody =>
      'Dream извршува премин во позадина кога ќе се насобере нова активност, или секогаш кога ќе го допрете Изврши сега.';

  @override
  String get dreamReportScheduled => 'Закажано';

  @override
  String get dreamReportManual => 'Рачно';

  @override
  String dreamReportFailed(String error) {
    return 'Неуспешно ($error)';
  }

  @override
  String get dreamReportTimedOut => 'Запрено поради временско ограничување';

  @override
  String get dreamReportNothingFound => 'Нема што да се поправи';

  @override
  String get dreamReportWouldFix => 'Би поправил';

  @override
  String get dreamReportFixed => 'Поправено';

  @override
  String get dreamReportWouldAsk => 'Би ве прашал';

  @override
  String get dreamReportWouldSuggestTasks => 'Би предложил задачи';

  @override
  String get dreamReportLearnedWords => 'Научени зборови';

  @override
  String get dreamReportDeletedItem => 'Избришана ставка';

  @override
  String dreamReportRunsLeft(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Денес остануваат $count рачни стартувања',
      one: 'Денес остава 1 рачно стартување',
    );
    return '$_temp0';
  }

  @override
  String dreamReportFound(int fixes, int asks) {
    String _temp0 = intl.Intl.pluralLogic(
      fixes,
      locale: localeName,
      other: '$fixes поправки',
      one: '1 поправка',
    );
    String _temp1 = intl.Intl.pluralLogic(
      asks,
      locale: localeName,
      other: '$asks предлози',
      one: '1 предлог',
    );
    return '$_temp0 · $_temp1';
  }

  @override
  String get speakerTagPromptExcerptSaved => 'Одговорот е зачуван за овој извадок.';

  @override
  String get pinPersonDescription =>
      'Закачените луѓе остануваат на врвот на вашата листа Луѓе и не се отстрануваат со Чистење.';

  @override
  String get chatAppsProblemFailed => 'Нешто тргна наопаку. Обидете се повторно.';

  @override
  String chatAppsIsConnected(String app) {
    return '$app е поврзан';
  }

  @override
  String get chatAppsRefreshFailed => 'Не може да се освежи. Го прикажуваме последното што го видовме.';

  @override
  String chatAppsReadOnlyBanner(String app) {
    return 'Само за читање. Одговорете му на Omi во $app.';
  }

  @override
  String get chatAppsWaitlistConfirmed => 'Благодариме. WhatsApp ќе се појави тука кога ќе биде подготвен.';

  @override
  String get chatAppsUseTelegramForNow => 'Користи Telegram засега';

  @override
  String chatAppsCouldNotOpen(String app) {
    return 'Не може да се отвори $app. Проверете дали е инсталирана и обидете се повторно.';
  }

  @override
  String get chatAppsTryPromise => 'Што му ветив на Сем вчера?';

  @override
  String get chatAppsDoesSave => 'Зачувува спомени и управува со вашите задачи';

  @override
  String get chatAppsOnTheList => 'На листата';

  @override
  String get chatAppsNoChatsTitle => 'Сè уште нема разговори';

  @override
  String chatAppsInChannel(String app) {
    return 'Во $app';
  }

  @override
  String get chatAppsConnectTelegramMessage => 'Omi ќе го отвори Telegram со приватна врска што е само за вас.';

  @override
  String get chatAppsOpenMessages => 'Отвори Пораки';

  @override
  String chatAppsDisconnectTitle(String app) {
    return 'Да се исклучи $app?';
  }

  @override
  String get chatAppsPrivateMemoriesSubtitle =>
      'Здравјето, парите и сè што сте означиле како приватно остануваат надвор од апликациите за разговор.';

  @override
  String get chatAppsConnectIMessageMessage =>
      'Испратете му на Omi една порака од бројот што сакате да го користите. Кодот во неа го поврзува тој број со вашата сметка.';

  @override
  String get chatAppsWhatsAppMessage =>
      'Работиме на довесување на Omi на WhatsApp. Ќе се појави тука кога ќе биде подготвено.';

  @override
  String chatAppsNoChatsMessage(String app) {
    return 'Разговорите со Omi во $app се појавуваат тука.';
  }

  @override
  String get chatAppsViewChats => 'Прикажи разговори';

  @override
  String chatAppsDisconnectMessage(String app) {
    return 'Omi ќе престане да одговара во $app и ќе ја избрише историјата на разговори што ја чува за него. Пораките што веќе се во $app остануваат таму.';
  }

  @override
  String chatAppsReadOnlyFooter(String app) {
    return 'Овие разговори се само за читање тука. Одговарајте во $app.';
  }

  @override
  String get chatAppsAddToContacts => 'Додај го Omi во Контакти';

  @override
  String get chatAppsProPerkContext => 'Omi го помни контекстот во сите апликации';

  @override
  String get chatAppsWhatsAppMeantime => 'Telegram и iMessage работат веќе денес, со истите спомени и задачи.';

  @override
  String get chatAppsComingLater => 'Наскоро';

  @override
  String get chatAppsProblemRateLimited => 'Премногу обиди. Почекајте една минута и обидете се повторно.';

  @override
  String get chatAppsMessage => 'Пораката';

  @override
  String chatAppsOpenApp(String app) {
    return 'Отвори $app';
  }

  @override
  String get chatAppsTelegramSubtitle => 'Поставете со две допири';

  @override
  String get chatAppsLoadFailedTitle => 'Не може да се вчитаат апликациите за разговор';

  @override
  String get chatAppsInsights => 'Увиди од Omi';

  @override
  String chatAppsShowInAppOff(String app) {
    return 'Исклучено: ги гледате само во $app.';
  }

  @override
  String get chatAppsProPerkText => 'Пишувајте му на Omi од Telegram и iMessage';

  @override
  String get chatAppsVoiceNotesSubtitle => 'Испратете гласовна белешка и Omi ќе одговори.';

  @override
  String get chatAppsPartOfPro => 'Апликациите за разговор се дел од Omi Pro';

  @override
  String get chatAppsMessagesApp => 'Пораки';

  @override
  String get chatAppsTelegramOtherDevice => 'Telegram на друг уред?';

  @override
  String get chatAppsHeroMessage =>
      'Прашувајте за вашиот ден, зачувувајте спомени и управувајте со задачи од Telegram или iMessage. Вашите разговори остануваат во апликацијата што ја користите, а Omi помни за што сте зборувале насекаде.';

  @override
  String get chatAppsTryRemind => 'Потсети ме да ѝ се јавам на мама во недела';

  @override
  String get chatAppsChannelsTitle => 'Апликации за разговор';

  @override
  String get chatAppsDoesAnswer => 'Одговара на прашања за вашите разговори и спомени';

  @override
  String chatAppsChannelChats(String app) {
    return 'Разговори во $app';
  }

  @override
  String get chatAppsIncludedWithPro => 'ВКЛУЧЕНО ВО OMI PRO';

  @override
  String get chatAppsLink => 'Врската';

  @override
  String get chatAppsNeverMessagesOthers => 'Никогаш не им пишува на други луѓе наместо вас';

  @override
  String get chatAppsNotConnectedTitle => 'Не е поврзано';

  @override
  String get chatAppsTelegramPrivacyNote =>
      'Вашите разговори со Omi ги чува и Telegram. Omi одговара само вам, никогаш на други луѓе, а можете да се исклучите во секое време.';

  @override
  String get chatAppsProblemOffline => 'Не сте на интернет. Проверете ја врската и обидете се повторно.';

  @override
  String get chatAppsIMessageSubtitle => 'Пишувајте му на Omi од вашиот телефонски број';

  @override
  String get chatAppsPrivateMemories => 'Чувај ги приватните спомени во апликацијата';

  @override
  String get chatAppsConnectTelegramTitle => 'Поврзи Telegram';

  @override
  String get chatAppsInsightsSubtitle => 'Дозволете му на Omi да ви испрати резиме или увид тука.';

  @override
  String get chatAppsTelegramWaiting => 'Чекаме да допрете Започни во Telegram…';

  @override
  String get chatAppsEntrySubtitle => 'Разговарајте со Omi во апликациите што веќе ги користите секој ден.';

  @override
  String chatAppsConnectedAs(String handle) {
    return 'Поврзано како $handle';
  }

  @override
  String get chatAppsProPerkSave => 'Зачувувајте спомени и управувајте со задачи директно од разговорот';

  @override
  String get chatAppsConnectIMessageTitle => 'Испратете порака до Omi за да се поврзете';

  @override
  String get chatAppsWaitingMessage => 'Испратете ја пораката во Пораки. Овој екран се ажурира штом Omi ќе ја добие.';

  @override
  String get chatAppsShowInApp => 'Прикажи ги овие разговори во апликацијата Omi';

  @override
  String get chatAppsCodeExpiredMessage => 'Добијте нов код и испратете го од Пораки.';

  @override
  String get chatAppsNoMessages => 'Нема пораки';

  @override
  String get chatAppsHeroTitle => 'Разговарајте со Omi таму каде што веќе разговарате';

  @override
  String get chatAppsEntryRowSubtitle => 'Telegram, iMessage и повеќе';

  @override
  String chatAppsCodeExpiresIn(String time) {
    return 'Кодот истекува за $time';
  }

  @override
  String get chatAppsNotConnectedMessage => 'Оваа апликација за разговор е исклучена.';

  @override
  String get chatAppsRepliesOnlyNote => 'Omi одговара само вам. Никогаш не пишува први.';

  @override
  String chatAppsDisconnectFooter(String app) {
    return 'Исклучувањето ја брише историјата што Omi ја чува за $app.';
  }

  @override
  String chatAppsReplyThereAnytime(String app) {
    return 'Пишувајте му на Omi во $app во секое време.';
  }

  @override
  String get chatAppsTryAsking => 'Пробајте да прашате';

  @override
  String get chatAppsTelegramStepReturn => 'Вратете се тука. Ќе потврдиме дека успеало.';

  @override
  String get chatAppsDoesFiles => 'Испраќа и прима датотеки, фотографии и гласовни белешки';

  @override
  String get chatAppsTryWeek => 'Сумирај ми ја неделата во три реда';

  @override
  String chatAppsChannelFooter(String app) {
    return 'Вашите разговори во $app остануваат во $app. Omi сепак знае за што сте зборувале во апликацијата и во другите ваши апликации за разговор.';
  }

  @override
  String get chatAppsWhatsAppTitle => 'WhatsApp доаѓа наскоро';

  @override
  String get chatAppsCodeExpiredTitle => 'Овој код истече';

  @override
  String get chatAppsProblemUnavailable => 'Апликациите за разговор сè уште не се достапни за вашата сметка.';

  @override
  String get chatAppsWhatOmiDoes => 'Што прави Omi во апликациите за разговор';

  @override
  String get chatAppsVoiceNotes => 'Гласовни белешки';

  @override
  String get chatAppsNotAvailableYet => 'Сè уште не е достапно';

  @override
  String get chatAppsOpenMessagesAgain => 'Отвори Пораки повторно';

  @override
  String chatAppsConnectedOn(String date) {
    return 'Поврзано на $date';
  }

  @override
  String get chatAppsWaitingTitle => 'Чекаме на вашата порака';

  @override
  String get chatAppsEntryTitle => 'Разговарајте со Omi';

  @override
  String get chatAppsTelegramStepOpen => 'Допрете Отвори Telegram подолу';

  @override
  String get chatAppsShowInAppOn => 'Вклучено: се појавуваат во апликацијата Omi како разговори само за читање.';

  @override
  String chatAppsDisconnectChannel(String app) {
    return 'Исклучи $app';
  }

  @override
  String get chatAppsTelegramStepStart => 'Допрете Започни во разговорот со Omi';

  @override
  String get chatAppsLocked => 'Бара Omi Pro';

  @override
  String chatAppsIMessageBody(String code) {
    return 'Здраво Omi, код за поврзување $code';
  }

  @override
  String chatAppsChatIn(String app) {
    return 'Разговор во $app';
  }

  @override
  String get chatAppsContactsApp => 'Контакти';

  @override
  String get chatAppsCodeNote => 'Кодот важи еднаш и истекува за 10 минути.';

  @override
  String get chatAppsMoreComing => 'Доаѓаат уште апликации.';

  @override
  String get chatAppsInTheMeantime => 'Во меѓувреме';

  @override
  String get chatAppsGetNewCode => 'Добиј нов код';

  @override
  String get chatAppsNotifyMe => 'Извести ме';

  @override
  String get chatAppsPrefilled => 'Однапред пополнето';

  @override
  String chatAppsTextThisTo(String address) {
    return 'Не се отвори? Испратете го ова на $address';
  }

  @override
  String get chatAppsLinkExpired => 'Таа врска истече. Допрете Отвори Telegram за нова.';

  @override
  String chatAppsIMessageTo(String address) {
    return 'До: Omi · $address';
  }

  @override
  String get chatAppsOmiPro => 'OMI PRO';

  @override
  String reviewProposalCloseTask(String task) {
    return 'Да се означи „$task“ како завршена?';
  }

  @override
  String reviewProposalRetireTask(String task) {
    return 'Да се отстрани задачата „$task“?';
  }

  @override
  String reviewProposalMergePeople(String name, String other) {
    return 'Дали „$name“ е истата личност како „$other“?';
  }

  @override
  String get reviewProposalMergeMemories => 'Да се спојат две дупликатни сеќавања?';

  @override
  String get reviewProposalMemory => 'Да се ажурира ова сеќавање?';

  @override
  String reviewProposalEntitySummary(String name) {
    return 'Да се ажурира резимето за „$name“?';
  }

  @override
  String get reviewProposalGeneric => 'Да се примени оваа предложена поправка?';

  @override
  String get reviewProposalApply => 'Примени';

  @override
  String get reviewProposalSuggested => 'Предложено';

  @override
  String get reviewQuestionOutOfDate => 'Ова прашање е застарено, па ништо не се промени.';

  @override
  String get reviewProposalConflict => 'Ова се промени откако Dream го предложи, па ништо не е применето.';

  @override
  String itemLinkListTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count ставки',
      one: '1 ставка',
      zero: 'Нема ставки',
    );
    return '$_temp0';
  }

  @override
  String get paywallRecommended => 'Препорачано';

  @override
  String get paywallNoPlans => 'Plans aren\'t available right now. Try again in a minute.';

  @override
  String get paywallOtherPlans => 'Погледнете ги сите планови';

  @override
  String get paywallComparePlans => 'Види планови';

  @override
  String get paywallYourPlan => 'Вашиот план';

  @override
  String get paywallNotNow => 'Не сега';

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
  String get firstCaptureOmi => 'Имам Omi';

  @override
  String get firstCapturePhone => 'This Phone';

  @override
  String get firstCaptureWatch => 'Apple Watch';

  @override
  String get firstCaptureConnectTitle => 'Поврзете го вашиот Omi';

  @override
  String get firstCaptureConnectDescription =>
      'Спарете го вашиот Omi и тој ќе ги снима вашите разговори без раце, цел ден.';

  @override
  String get firstCaptureConnect => 'Поврзи го мојот Omi';

  @override
  String get firstCaptureNoDevice => 'Сè уште немам Omi';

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
      'Проверете дали вашиот Omi е наполнет и дали светлото е црвено. Држете го близу до телефонот и обидете се повторно.';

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
  String get paywallOutlineHeadline => 'Никогаш повеќе не пропуштајте ниту збор.';

  @override
  String billingRecurringPrice(String price, String interval) {
    String _temp0 = intl.Intl.selectLogic(
      interval,
      {
        'year': '/година',
        'other': '/месец',
      },
    );
    return '$price$_temp0';
  }

  @override
  String billingTrialPrice(int days, String price, String interval) {
    String _temp0 = intl.Intl.selectLogic(
      interval,
      {
        'year': '/година',
        'other': '/месец',
      },
    );
    return '$days дена бесплатно, потоа $price$_temp0';
  }

  @override
  String get paywallTrialBrand => 'Omi Pro';

  @override
  String get paywallPhoneCallsHeadline => 'Снимајте ги вашите телефонски повици со Omi';

  @override
  String get paywallTrialHeadline => 'Еве како функционира вашиот бесплатен пробен период.';

  @override
  String get paywallTrialSlideSummariesTitle => 'Неограничени резимеа, секогаш отворени со Pro';

  @override
  String get paywallTrialSlideSummariesBody =>
      'Секој разговор станува чисто резиме со следни чекори, за ништо да не се пропушти.';

  @override
  String get paywallTrialSlideTranscriptionTitle => 'Најдобра транскрипција во класата';

  @override
  String get paywallTrialChipDetails => 'Фаќа повеќе детали';

  @override
  String get paywallTrialChipSpeakers => 'Разликува говорници';

  @override
  String get paywallTrialChipNoise => 'Работи во бучни простории';

  @override
  String get paywallTrialChipAccents => 'Се справува со акценти';

  @override
  String get paywallTrialChipJargon => 'Ги знае вашиот жаргон и имиња';

  @override
  String get paywallTrialSlideSpeakersTitle => 'Имиња на говорници, автоматски детектирани';

  @override
  String get paywallTrialSlideAskTitle => '1.000 прашања месечно, низ сите разговори';

  @override
  String get paywallTrialBubbleFollowUp => 'Напишете follow-up е-пошта од овој состанок.';

  @override
  String get paywallTrialBubbleConflicts => 'Има ли конфликти со она што Џон го кажа во вторник?';

  @override
  String get paywallTrialBubbleBlockers => 'Најдете сè што може да нè забави.';

  @override
  String get paywallTrialSlideAppsTitle => 'Работи со вашите омилени апликации';

  @override
  String get paywallTrialTodayTitle => 'Денес';

  @override
  String get paywallTrialTodayBody => 'Сè во Pro е отклучено.';

  @override
  String paywallTrialFreeDaysTitle(int days) {
    return '+ $days дена бесплатно';
  }

  @override
  String paywallTrialFreeDaysBody(int days) {
    return '$days дена Omi Pro, од нас.';
  }

  @override
  String paywallTrialInDaysTitle(int days) {
    return 'За $days дена';
  }

  @override
  String get paywallTrialEndsBody => 'Пробниот период завршува. Ќе ви биде наплатено освен ако не откажете.';

  @override
  String get paywallTrialFeatureModels => 'Најновите AI модели';

  @override
  String get paywallTrialProofLabel => 'Што велат луѓето';

  @override
  String get paywallTrialFeatureAsk => '1.000 прашања до Omi месечно';

  @override
  String get paywallTrialBilledMonthly => 'Се наплаќа месечно';

  @override
  String get paywallTrialBilledYearly => 'Се наплаќа годишно';

  @override
  String paywallTrialCta(String price) {
    return 'Започнете за $price';
  }

  @override
  String get paywallTrialCodeHint => 'Имате код за Omi Pro? Внесете го на следниот екран.';

  @override
  String get paywallTrialCancelNote => 'Откажете во секое време. Без надоместоци, без казни.';

  @override
  String get paywallMonthlyFallbackTitle => 'Сè уште не сте подготвени за цела година?';

  @override
  String paywallMonthlyFallbackTrialBody(int days, String price) {
    return 'Почнете со месечен план. Истите $days дена бесплатно, потоа $price месечно. Откажете кога сакате.';
  }

  @override
  String get paywallMonthlyFallbackTrialCta => 'Пробајте месечен бесплатно';

  @override
  String paywallTrialStarted(int days) {
    return 'Вашиот $days-дневен бесплатен пробен период на Omi Pro започна.';
  }

  @override
  String get paywallCancelAnytime => 'Откажете во секое време.';

  @override
  String get connectAnAgent => 'Поврзете агент';

  @override
  String syncCardSyncingAmount(String amount) {
    return 'Синхронизирање на $amount аудио';
  }

  @override
  String get syncCardSyncingTitle => 'Синхронизирање на снимките';

  @override
  String syncStepDownloadingAmount(String done, String total) {
    return 'Преземање од Omi · $done од $total';
  }

  @override
  String syncStepUploadingAmount(String done, String total) {
    return 'Подигање · $done од $total';
  }

  @override
  String syncCardReadyAmount(String amount) {
    return '$amount подготвени за синхронизација';
  }

  @override
  String get syncDetailsTitle => 'Детали за синхронизацијата';

  @override
  String get syncDetailsRightNow => 'Моментално';

  @override
  String get syncDetailsYourOmi => 'Вашиот Omi';

  @override
  String get syncDetailsTransferSpeed => 'Брзина на пренос';

  @override
  String get syncDetailsWaitingOnOmi => 'Чека на Omi';

  @override
  String get syncDetailsWaitingOnPhone => 'Чека на овој телефон';

  @override
  String get syncDetailsTranscribing => 'Се транскрибира';

  @override
  String get syncDetailsAudioFiles => 'Аудио датотеки';

  @override
  String get syncDetailsUploadedFilesAwaitingResults => 'Поставени датотеки што чекаат резултати';

  @override
  String get syncDetailsCopy => 'Копирај ги деталите за поддршка';

  @override
  String get chatAppsChannelPlanRequired => 'Достапно со Omi Pro';

  @override
  String chatAppsAtCapacity(String app) {
    return '$app е пополнет';
  }

  @override
  String get chatAppsJoinWaitlist => 'Приклучи се на листата на чекање';

  @override
  String get chatAppsOnWaitlist => 'Вие сте на листата на чекање';

  @override
  String get chatAppsWaitlistJoined => 'Вие сте на листата на чекање. Ќе ве известиме кога ќе има место.';

  @override
  String onboardingActCongratsTitle(String name) {
    return 'Сè е подготвено, $name';
  }

  @override
  String get onboardingActDemoSummary =>
      'Ручек со Сем, која во јуни се сели во Лисабон. Сакате да ја испратите презентацијата до тимот до петок и да купите млеко на пат кон дома.';

  @override
  String get onboardingActDemoTask1 => 'Да ја пратам презентацијата на тимот до петок';

  @override
  String get onboardingActDemoTask2 => 'Да купам млеко на пат кон дома';

  @override
  String get onboardingActDemoTitle => 'Ручек со Сем';

  @override
  String get onboardingActDictateBody => 'Кажете го на свој начин. Omi ќе се погрижи за останатото.';

  @override
  String get onboardingActDictateBodyOmi => 'Само зборувајте. Вашиот Omi слуша.';

  @override
  String get onboardingActDictateExample =>
      'Штотуку ручав со Сем, се сели во Лисабон во јуни! Потсети ме да ја пратам презентацијата на тимот до петок и да купам млеко на пат кон дома.';

  @override
  String get onboardingActDictateHint => 'Допрете ја штиклата кога ќе завршите';

  @override
  String get onboardingActDictateTitle => 'Кажете му на Omi за вашиот ден';

  @override
  String get onboardingActIntro => 'Да го пробаме Omi.';

  @override
  String get onboardingActJustNow => 'Токму сега';

  @override
  String get onboardingActMicAllow => 'Дозволи микрофон';

  @override
  String get onboardingActMicBody => 'За Omi да ве слуша кога зборувате со него.';

  @override
  String get onboardingActMicFallbackBody => 'Omi сè уште не испраќа звук. Засега користете го телефонот.';

  @override
  String get onboardingActMicTitle => 'На Omi му треба микрофонот';

  @override
  String get onboardingActNoAudioOmi => 'Не се слуша Omi. Проверете дали е вклучен и блиску.';

  @override
  String get onboardingActNoAudioPhone => 'Сè уште не ве слушаме. Обидете се да зборувате малку погласно.';

  @override
  String get onboardingActNotesLabel => 'Вашиот ден, накратко';

  @override
  String get onboardingActPhoneMic => 'Микрофон на телефонот';

  @override
  String get onboardingActRateTitle => 'Ви се допаѓа Omi досега?';

  @override
  String get onboardingActRemembers => 'Omi памети наместо вас';

  @override
  String get onboardingActSavedToTasks => 'Зачувано во вашите задачи';

  @override
  String get onboardingActTasksLabel => 'Omi ги фати вашите задачи';

  @override
  String get onboardingActWriting => 'Сумираме…';

  @override
  String get onboardingActYourWords => 'Еве што рековте';

  @override
  String get onboardingConnectOmi => 'Поврзете Omi';

  @override
  String get onboardingConnectTapToConnect => 'Допрете го вашиот Omi за да се поврзете.';

  @override
  String get waitingRoomTitle => 'За почеток ви треба Omi';

  @override
  String get waitingRoomBody => 'Тоа е мал приврзок што го носите. Ги претвора вашите разговори во резимеа и задачи.';

  @override
  String get waitingRoomOrderedTitle => 'Вашиот Omi е на пат';

  @override
  String get waitingRoomOrderedBody => 'Кога ќе пристигне, вратете се тука и поврзете го. Трае околу една минута.';

  @override
  String get waitingRoomArrived => 'Мојот Omi пристигна';

  @override
  String get waitingRoomStepOrdered => 'Нарачан';

  @override
  String get waitingRoomTrackOrder => 'Следи ја нарачката';

  @override
  String get waitingRoomTrackOrderDetail => 'Најавете се со е-поштата со која нарачавте';

  @override
  String get onboardingNoOmiYet => 'Сè уште немате Omi?';

  @override
  String get onboardingOmiNotOrdered => 'Сè уште не е нарачан';

  @override
  String get onboardingOmiOrdered => 'Го нарачав';

  @override
  String get onboardingPermissionTapToFix => 'Допрете за да поправите';

  @override
  String get onTheWayTitle => 'На пат';

  @override
  String get onTheWayAlmostReady => 'Речиси готово';

  @override
  String onTheWayRecordingCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count снимки',
      one: '1 снимка',
    );
    return '$_temp0';
  }

  @override
  String get activityEmpty => 'Сè уште нема активност';

  @override
  String get activityNewSemantics => 'Активност, нови ставки';

  @override
  String get activityLoadFailed => 'Не можевме да ја вчитаме целата ваша активност';

  @override
  String get activityNewItem => 'Ново';

  @override
  String get activityNeedsAttention => 'Потребно е внимание';

  @override
  String get activityRetryAll => 'Обиди ги сите повторно';

  @override
  String get activityAttentionStorageUnknownTitle => 'Складиштето не може да се провери';

  @override
  String get activityAttentionStorageSubtitle => 'Снимките се паузирани';

  @override
  String get activityAttentionUploadStalledTitle => 'Преносот е запрен';

  @override
  String activityAttentionUploadRecordings(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Чекаат $count снимки',
      one: 'Чека 1 снимка',
    );
    return '$_temp0';
  }

  @override
  String get attentionRerunNotes => 'Повторно создај белешки';

  @override
  String get attentionSummaryFailed => 'Овој разговор не можеше да се сумира';

  @override
  String get activityAttentionSemantics => 'Активност, бара внимание';

  @override
  String connectAgentLastUsed(String time) {
    return 'Последно користен: $time';
  }

  @override
  String get connectAgentDevelopers => 'MCP и API клучеви за програмери';

  @override
  String get connectAgentLoadFailed => 'Не можеа да се вчитаат вашите врски.';

  @override
  String get connectAgentActionFailed => 'Нешто тргна наопаку. Обидете се повторно.';

  @override
  String get connectChatGptTitle => 'Поврзи ChatGPT';

  @override
  String get connectChatGptStepApprove => 'Допрете „Поврзи“, потоа најавете се во Omi';

  @override
  String get connectChatGptStepSend => 'Испратете ја пораката што ја напишавме за вас';

  @override
  String get openChatGpt => 'Отвори ChatGPT';

  @override
  String get chatGptConnectedEverywhere => 'Поврзано на телефон и компјутер';

  @override
  String get tryAskingChatGpt => 'Обидете се да го прашате ChatGPT';

  @override
  String get tryAskingChatGptFooter => 'Допрете едно за да го отворите ChatGPT со веќе внесено прашање.';

  @override
  String get chatGptExampleMeetings => 'Со што се согласив на вчерашните состаноци?';

  @override
  String get chatGptExampleTasks => 'Претвори ги моите отворени Omi задачи во план за оваа недела.';

  @override
  String get chatGptExampleGoals => 'Што знае Omi за моите цели?';

  @override
  String get disconnectChatGpt => 'Исклучи ChatGPT';

  @override
  String get disconnectChatGptQuestion => 'Да се исклучи ChatGPT?';

  @override
  String get disconnectChatGptMessage =>
      'ChatGPT веќе нема да може да ги чита вашите Omi спомени, разговори или задачи.';

  @override
  String connectAgentNamed(String name) {
    return 'Поврзи $name';
  }

  @override
  String connectAgentKeyCreated(String name) {
    return 'Клучот „$name“ е создаден';
  }

  @override
  String get connectAgentPrepareFailed => 'Клучот не можеше да се создаде. Проверете ја врската и обидете се повторно.';

  @override
  String get copyPrompt => 'Копирај промпт';

  @override
  String revokeAgentKeyQuestion(String name) {
    return 'Да се одозове клучот на $name?';
  }

  @override
  String revokeAgentKeyMessage(String name) {
    return '$name веднаш го губи пристапот до вашата Omi меморија.';
  }

  @override
  String get reconnect => 'Поврзи повторно';

  @override
  String get chatGptNeedsReconnect => 'Потребен е повеќе пристап. Поврзи повторно за да поправиш.';

  @override
  String get summaryNotSummarizedYet => 'Сè уште не е сумирано';

  @override
  String get summaryEmptyStateBody => 'Omi може да го претвори овој разговор во преглед, клучни точки и задачи.';

  @override
  String get summaryWithOmi => 'Сумирај со Omi';

  @override
  String summaryWithTemplate(String name) {
    return 'Сумирај со $name';
  }

  @override
  String get summaryUseDifferentTemplate => 'Користи друг шаблон';

  @override
  String get summaryFromTheTranscript => 'Од транскриптот';

  @override
  String get summaryReadFullTranscript => 'Прочитај го целиот транскрипт';

  @override
  String get summarySheetTitle => 'Сумирај со';

  @override
  String get summaryOmiTemplateSubtitle => 'Преглед, клучни точки и задачи';

  @override
  String get summaryYourTemplates => 'Ваши шаблони';

  @override
  String get summarySuggestedTemplates => 'Предложени за овој разговор';

  @override
  String get summaryBrowseTemplates => 'Прегледај шаблони';

  @override
  String get summaryCreateYourOwn => 'Создај свој';

  @override
  String get summaryUseForNewConversations => 'Постави како мој стандарден';

  @override
  String get summaryTemplatesLoadFailed => 'Не може да се вчитаат вашите шаблони. Omi сè уште работи.';

  @override
  String get summaryNoTemplatesYet => 'Сè уште немате додадено шаблони. Прегледајте неколку или создајте свој.';

  @override
  String summarySummarizingWith(String name) {
    return 'Се сумира со $name…';
  }

  @override
  String summaryTemplateFailedTitle(String name) {
    return '$name не можеше да заврши';
  }

  @override
  String get summaryTemplateFailedBody => 'Шаблонот не врати резиме за овој разговор.';

  @override
  String get summaryWithOmiInstead => 'Наместо тоа, сумирај со Omi';

  @override
  String get summaryBusyTitle => 'Сè уште се обработува';

  @override
  String get summaryBusyBody => 'Omi веќе работи на овој разговор. Резимето ќе се појави тука кога ќе заврши.';

  @override
  String get summaryTranscriptionPendingTitle => 'Сè уште не е транскрибирано';

  @override
  String get summaryTranscriptionPendingBody => 'Резимето ќе се појави кога транскриптот ќе биде подготвен.';

  @override
  String get summaryCheckAgain => 'Провери повторно';

  @override
  String get summaryLimitTitle => 'Достигнато е ограничувањето за резимеа';

  @override
  String get summaryLimitBody =>
      'Во последниот час повеќе пати повторно генериравте резимеа. Обидете се повторно подоцна.';

  @override
  String get summaryFailedTitle => 'Не може да се сумира';

  @override
  String get summaryProviderQuota => 'Надополнете ја сметката кај вашиот давател на ВИ или проверете ја квотата.';

  @override
  String get summaryProviderRateLimit =>
      'Вашиот давател на ВИ ја ограничува зачестеноста на барањата. Обидете се повторно подоцна.';

  @override
  String get summaryProviderInvalidKey => 'Ажурирајте го API-клучот на вашиот давател на ВИ во поставките.';

  @override
  String get summaryFailedBody => 'Нешто тргна наопаку при сумирањето на овој разговор.';

  @override
  String get noContentToDisplay => 'Нема содржина за приказ';

  @override
  String get processingTakingLonger => 'Сè уште се обработува — ова трае подолго од вообичаеното.';

  @override
  String get onDeviceAtCapTitle => 'Ја достигнавте границата за овој месец';

  @override
  String get onDeviceAtCapBody => 'Omi сè уште снима. Изберете како ќе се транскрибира остатокот од месецов.';

  @override
  String onDeviceLiveHoursReturn(String date) {
    return 'Вашето користење се ресетира на $date.';
  }

  @override
  String get onDeviceTranscribeOnPhone => 'Транскрибирај на овој телефон';

  @override
  String get onDeviceIncluded => 'Вклучено';

  @override
  String get onDeviceOptionChargingBody => 'Работи додека телефонот се полни.';

  @override
  String get onDeviceUpgradeBody => 'Надградете на Omi Pro за раздвојување на говорниците и поголема точност';

  @override
  String get onDeviceAtCapFooter => 'Ништо не се губи. Ова може да го промените во Поставки › Трансрипција.';

  @override
  String onDeviceStepOf(int step, int total) {
    return 'Чекор $step од $total';
  }

  @override
  String get onDeviceSetupBody =>
      'Omi еднаш го презема говорниот модел. Потоа вашите снимки се претвораат во текст токму тука, без да се бројат во користењето.';

  @override
  String get onDeviceSpeechModel => 'Говорен модел';

  @override
  String onDeviceMegabytes(String size) {
    return '$size МБ';
  }

  @override
  String onDeviceDownloadingWifi(int percent) {
    return 'Се презема преку Wi-Fi · $percent%';
  }

  @override
  String onDeviceDownloadingPercent(int percent) {
    return 'Се презема · $percent%';
  }

  @override
  String onDeviceTimeLeft(String time) {
    return 'Уште околу $time';
  }

  @override
  String get onDeviceWaitingForWifi => 'Се чека Wi-Fi';

  @override
  String get onDeviceDownloadFailed => 'Преземањето не заврши';

  @override
  String get onDeviceModelNotDownloaded => 'Не е преземен';

  @override
  String onDeviceModelInstalled(String size) {
    return 'Инсталиран · $size';
  }

  @override
  String get onDeviceModelUnsupported => 'Сè уште не е достапен на овој телефон';

  @override
  String get onDeviceSetupKeepRecording => 'Продолжете да снимате додека се презема. Ништо не чека на ова.';

  @override
  String get onDeviceSetupAudioStays => 'Аудиото останува на телефонот додека не се транскрибира.';

  @override
  String get onDeviceWifiOnly => 'Преземај само преку Wi-Fi';

  @override
  String get onDeviceDownloadModel => 'Преземи говорен модел';

  @override
  String get onDeviceScheduleTitle => 'Кога да се транскрибира';

  @override
  String get onDeviceScheduleHeadline => 'Кога Omi да транскрибира?';

  @override
  String get onDeviceScheduleBody => 'Ова можете да го промените во секое време.';

  @override
  String get onDeviceScheduleCharging => 'Додека се полни';

  @override
  String get onDeviceScheduleChargingBody =>
      'Преписите се појавуваат откако ќе го приклучите телефонот на полнач, обично преку ноќ.';

  @override
  String get onDeviceBatteryAlmostNone => 'Батерија: речиси ништо';

  @override
  String get onDeviceScheduleHours => 'На секои неколку часа';

  @override
  String get onDeviceScheduleHoursBody =>
      'Го надоместува заостатокот во кратки интервали на батерија, па преписите ретко доцнат повеќе од неколку часа.';

  @override
  String onDeviceBatteryPerDay(int percent) {
    return 'Батерија: околу $percent% дневно';
  }

  @override
  String get onDeviceScheduleLive => 'Додека зборувате';

  @override
  String get onDeviceScheduleLiveBody => 'Редовно транскрибира додека Omi е отворен.';

  @override
  String onDeviceBatteryPerHour(int percent) {
    return 'Батерија: околу $percent% на час разговор';
  }

  @override
  String onDeviceQueueWaiting(String duration) {
    return '$duration чека транскрипција';
  }

  @override
  String get onDeviceQueueChargingBody =>
      'Ќе бидат подготвени откако ќе го приклучите телефонот на полнач. Снимањето продолжува нормално.';

  @override
  String get onDeviceQueueHoursBody =>
      'Omi го надоместува заостатокот на секои неколку часа. Снимањето продолжува нормално.';

  @override
  String get onDeviceQueueLowBatteryBody => 'Се чека полнач бидејќи батеријата е слаба. Снимањето продолжува нормално.';

  @override
  String get onDeviceTranscribeNow => 'Транскрибирај сега';

  @override
  String get onDeviceUsesBattery => 'Троши батерија';

  @override
  String get onDeviceTranscribing => 'Се транскрибира…';

  @override
  String get onDeviceWaitingForCharger => 'Се чека полнач';

  @override
  String get onDeviceWaitingToTranscribe => 'Чека транскрипција';

  @override
  String get onDeviceWaitingForSetup => 'Зачувано, се чека поставување';

  @override
  String get onDeviceTranscribedOnIphone => 'Транскрибирано на овој iPhone';

  @override
  String get onDeviceTranscribedOnPhone => 'Транскрибирано на овој телефон';

  @override
  String get onDeviceTranscribedSummarizedOnIphone => 'Транскрибирано и сумирано на овој iPhone';

  @override
  String get onDeviceSummarizedByCloud => 'Сумирано од Omi Cloud';

  @override
  String get onDeviceWhyPhoneTitle => 'Зошто ова е направено на вашиот телефон';

  @override
  String get onDeviceWhyLiveHoursUsed =>
      'Ја достигнавте границата за овој месец, па Omi го транскрибираше ова на вашиот телефон.';

  @override
  String get onDeviceWhySavingLiveHours => 'Избравте да транскрибирате на овој телефон за да ја заштедите употребата.';

  @override
  String get onDeviceWhySummaryOnPhone => 'И резимето е напишано на овој iPhone.';

  @override
  String get onDeviceWhyNoSummary => 'Резимеата за транскрипти создадени на уредот се исклучени, па затоа нема резиме.';

  @override
  String get onDeviceWhyCloudTitle => 'Зошто Omi Cloud го напиша ова резиме';

  @override
  String get onDeviceWhyCloudIphone =>
      'Овој iPhone не може сам да прави резиме (за тоа е потребен iPhone 15 Pro или понов). Преписот е направен на вашиот телефон, а до Omi е испратен само неговиот текст за резиме. Не се брои во вашето користење.';

  @override
  String get onDeviceWhyCloudPhone =>
      'Овој телефон не може сам да прави резиме. Преписот е направен на вашиот телефон, а до Omi е испратен само неговиот текст за резиме. Не се брои во вашето користење.';

  @override
  String get onDeviceRedoWithCloud => 'Повтори со Omi Cloud';

  @override
  String get onDeviceRedoHint => 'Надградете на Omi Pro за раздвојување на говорниците и поголема точност';

  @override
  String get onDeviceKeepEverything => 'Прескокни ги резимеата за транскриптите создадени на уредот';

  @override
  String get onDeviceKeepEverythingSubtitle =>
      'За транскриптите на уредот не се создава автоматско резиме. Omi и понатаму може да добива звук при транскрипција во живо и синхронизација со облакот, а текст при разговор во чат, уредување или по исклучување на поставкава.';

  @override
  String get onDeviceAfterLiveHours => 'Кога ќе ја достигнете границата';

  @override
  String get onDeviceWhen => 'Кога';

  @override
  String get onDeviceSummaries => 'Резимеа';

  @override
  String get onDeviceSummariesOnIphone => 'На овој iPhone';

  @override
  String get onDeviceSummariesCloud => 'Од Omi Cloud';

  @override
  String get onDeviceSaveLiveHours => 'Секогаш транскрибирај на овој телефон';

  @override
  String get onDeviceSaveLiveHoursSubtitle => 'Ја штеди употребата. Без ознаки на говорници.';

  @override
  String get onDeviceOnThisPhone => 'На овој телефон';

  @override
  String get onDeviceAudioWaiting => 'Аудио што чека на телефонот';

  @override
  String get onDeviceRemoveModel => 'Отстрани говорен модел';

  @override
  String get onDeviceRemoveModelTitle => 'Да се отстрани говорниот модел?';

  @override
  String get onDeviceRemoveModelMessage =>
      'Снимките ќе чекаат на овој телефон додека не го преземете повторно или додека користењето не се ресетира.';

  @override
  String get onDeviceRemove => 'Отстрани';

  @override
  String get onDeviceFinishSetupTitle => 'Завршете го поставувањето за да ги видите преписите';

  @override
  String get onDeviceFinishSetupBody =>
      'Ја достигнавте границата за овој месец. Omi сè уште снима и зачувува аудио на вашиот телефон. Преземете го говорниот модел и ќе стигне.';

  @override
  String onDeviceDownloadSize(String size) {
    return 'Преземање од $size';
  }

  @override
  String get onDeviceUnsupportedBody =>
      'Овој телефон сè уште не може да го пушти говорниот модел. Аудиото останува зачувано додека користењето не се ресетира или не надградите.';

  @override
  String get onDeviceEntrySubtitle => 'Кога ќе ја достигнете границата, транскрибирајте на овој телефон';

  @override
  String onDeviceMeterLineShort(int percent, String reset) {
    return '$percent% искористено · $reset';
  }

  @override
  String onDeviceMeterLineHours(int percent, int hours, String reset) {
    return '$percent% искористено · преостануваат околу $hours часа снимање · $reset';
  }

  @override
  String get onDeviceGetMoreUsage => 'Добијте повеќе употреба';

  @override
  String onDeviceGettingSpeechReady(int percent) {
    return 'Се подготвува говорот · $percent%';
  }

  @override
  String heldAudioRecordingTitle(String time) {
    return 'Снимка, $time';
  }

  @override
  String heldAudioRecordingSubtitle(String duration) {
    return '$duration · Чека транскрипција';
  }

  @override
  String get heldAudioLiveTitle => 'Транскрипцијата во облак е паузирана';

  @override
  String get heldAudioLiveBody => 'Ја достигнавте границата за овој месец. Omi продолжува да снима.';

  @override
  String heldAudioRecordedSinceLimit(int minutes) {
    return '$minutes мин снимени по границата';
  }

  @override
  String heldAudioWaiting(String duration) {
    return '$duration на чекање';
  }

  @override
  String heldAudioCardTitle(String duration) {
    return '$duration чека транскрипција';
  }

  @override
  String heldAudioAndMore(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'и уште $count',
      one: 'и уште 1',
    );
    return '$_temp0';
  }

  @override
  String get heldAudioRecovering => 'Се транскрибираат вашите снимки на чекање';

  @override
  String get processingPaused => 'Обработката е паузирана. Го достигнавте лимитот за овој месец.';

  @override
  String get processingStored => 'Вашите снимања се зачувани за подоцна.';

  @override
  String processingEstimate(String duration, String percent) {
    return '$duration, $percent% од времето за овој месец.';
  }

  @override
  String get processingNewestFirst =>
      'Прво ќе ги обработиме најновите снимки до достапниот лимит. Останатите ќе останат на чекање.';

  @override
  String get processingProgress => 'Обработка на вашите снимки на чекање…';

  @override
  String get waitingForTranscriptionAllowance => 'Се чека достапна квота за транскрипција';

  @override
  String get processingDeferred => 'Чека обработка';

  @override
  String processingCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count разговори на чекање',
      one: '1 разговор на чекање',
    );
    return '$_temp0';
  }

  @override
  String playbackPartialAudioSaved(String saved, String total) {
    return 'Зачувано $saved од $total аудио';
  }

  @override
  String get activityAttentionLinkStalledSubtitle => 'Omi продолжува да снима';

  @override
  String get episodeNow => 'Сега';

  @override
  String episodeLiveFor(String duration) {
    return 'Во живо · $duration';
  }

  @override
  String episodeMomentsCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count моменти',
      one: '1 момент',
    );
    return '$_temp0';
  }

  @override
  String get episodeMoments => 'Моменти';

  @override
  String get episodeFollowUps => 'Следни чекори';

  @override
  String get episodeOpenTranscript => 'Отвори транскрипција';

  @override
  String get episodeSoFar => 'Досега';

  @override
  String get episodeUpdatedJustNow => 'Ажурирано сега · целосни белешки на крајот';

  @override
  String episodeUpdatedMinutesAgo(int minutes) {
    return 'Ажурирано пред $minutes мин · целосни белешки на крајот';
  }

  @override
  String get episodeNotesUnavailable => 'Тековните белешки не се ажурираат. Засега погледнете го транскриптот.';

  @override
  String episodeCaptureFor(String duration) {
    return 'Снимање · $duration';
  }

  @override
  String get episodePrevious => 'Претходна епизода';

  @override
  String captureChunksPending(int pending) {
    return 'Делови на чекање: $pending';
  }

  @override
  String get episodeNotesSoon => 'Белешките се појавуваат по првите минути разговор.';

  @override
  String get episodeWrapUpNow => 'Заврши сега';

  @override
  String get episodeWrapsUpHint => 'Omi го завршува ова кога ќе продолжите понатаму';

  @override
  String episodeTaskCaptured(String text) {
    return 'Забележана задача: $text';
  }

  @override
  String episodeReminderCaptured(String text) {
    return 'Забележан потсетник: $text';
  }

  @override
  String episodeTaskSaved(String text) {
    return 'Задачата е зачувана: $text';
  }

  @override
  String episodeAddingFromOmi(String duration) {
    return 'се додаваат $duration од вашиот Omi';
  }

  @override
  String get episodeListeningNow => 'Слуша сега';

  @override
  String get deviceHeardToday => 'Слушнато денес';

  @override
  String get deviceToSync => 'за синхронизација';

  @override
  String get deviceRightNow => 'Во моментов';

  @override
  String deviceLiveEpisode(String duration) {
    return 'Епизода во живо · $duration';
  }

  @override
  String get deviceCatchingUp => 'Надоместува';

  @override
  String deviceCatchingUpProgress(int done, int total) {
    return '$done од $total мин';
  }

  @override
  String get deviceControls => 'Контроли';

  @override
  String homeBackgroundLine(String items) {
    return 'Исто така: $items';
  }

  @override
  String get deviceOnboardingPressButtonTitle => 'Притиснете го копчето на Omi';

  @override
  String get deviceOnboardingPressButtonSubtitle => 'Едно кратко притискање. Потоа прашајте што било.';

  @override
  String get deviceOnboardingAskNowTitle => 'Постави го прашањето';

  @override
  String get deviceOnboardingAskNowSubtitle => 'Кажете го гласно. Omi слуша.';

  @override
  String get deviceOnboardingPressAgainHint => 'Готово? Притиснете го копчето повторно за да испратите.';

  @override
  String trialUpsellTitle(int days) {
    return 'Пробајте го Omi Pro бесплатно $days дена';
  }

  @override
  String get trialUpsellCardNote => 'Додајте картичка за да започнете. Денес не плаќате ништо.';

  @override
  String trialUpsellRenewalTerms(int days) {
    return 'По $days дена почнува платениот план по цената подолу, освен ако не откажете претходно. Откажете во „Поставки > План и користење“.';
  }

  @override
  String trialUpsellClaim(int days) {
    return 'Земи проба од $days дена';
  }

  @override
  String settingsUpgradeTrialSubtitle(int days) {
    return 'Започнете бесплатна проба од $days дена';
  }

  @override
  String get pairingPowerOnTitle => 'Вклучете го вашиот Omi';

  @override
  String get pairingPowerOnSubtitle => 'Притиснете го копчето еднаш и држете го блиску до телефонот.';

  @override
  String get walkthroughBackgroundRecordingNote => 'Тоа е сè. Omi ќе продолжи да ги снима вашите разговори во заднина.';

  @override
  String get noThanks => 'Не, благодарам';

  @override
  String get recapInTheBackground => 'Во позадина';

  @override
  String retentionOfferAccept(int percent) {
    return 'Остани со $percent% попуст';
  }

  @override
  String retentionOfferBody(String price, int months) {
    return 'Остани и плаќај $price месечно во следните $months месеци.';
  }

  @override
  String retentionOfferApplied(int percent, int months) {
    return 'Готово. $percent% попуст за следните $months месеци.';
  }

  @override
  String get othersSpeakerLabel => 'Други';

  @override
  String get livePreviewListening => 'Listening… words appear here as you speak.';

  @override
  String get livePreviewStarting => 'Starting live preview…';

  @override
  String get openLoopAnswerDone => 'Завршено';

  @override
  String get openLoopAnswerRemind => 'Потсети ме подоцна';

  @override
  String get openLoopAnswerDrop => 'Отфрли';

  @override
  String get syncRejectionInvalidDate => 'Неважечки датум на снимање';

  @override
  String get syncDeleteKeptUploading => 'Некои делови сè уште се прикачуваат и беа задржани';

  @override
  String get syncRejectionServer => 'Одбиено од серверот';

  @override
  String get syncRejectionTooLarge => 'Преголемо';

  @override
  String get syncCardUploadsPaused => 'Качувањата се привремено паузирани. Ќе продолжат автоматски.';

  @override
  String episodeContinues(Object title) {
    return 'Продолжува „$title“';
  }

  @override
  String episodeLiveSince(Object time) {
    return '· од $time';
  }

  @override
  String get episodeNotesStartWithTranscript => 'Белешките започнуваат кога ќе пристигне конечната транскрипција.';

  @override
  String livePreviewBehind(Object duration) {
    return 'Конечната транскрипција доцни околу $duration';
  }

  @override
  String get livePreviewCatchingUp => 'Конечната транскрипција стигнува';

  @override
  String get livePreviewNoEngineBody => 'Твоите зборови се појавуваат тука минута-две откако ќе ги изговориш.';

  @override
  String get livePreviewOnPhoneDivider => 'Токму сега, на овој телефон';

  @override
  String get livePreviewTurnOnLiveText => 'Вклучи текст во живо';

  @override
  String get onTheWayUploadsByItself => 'Се прикачува автоматски. Разговорите се пополнуваат штом ќе стигнат записите.';

  @override
  String get onTheWayUploadsWhenOnline =>
      'Се прикачува автоматски штом ќе се поврзете повторно. Разговорите се пополнуваат штом ќе стигнат записите.';

  @override
  String get onTheWayDayUploading => 'Се прикачува';

  @override
  String get onTheWayDayNext => 'Следно на ред';

  @override
  String get onTheWayDayQueued => 'На чекање';

  @override
  String get onTheWayNoDate => 'Без датум';

  @override
  String get onTheWayFootnote =>
      'Записите што не успеат продолжуваат да се обидуваат во позадина. Сè што не можеме да го транскрибираме, автоматски ни се пријавува.';

  @override
  String deleteLocalRecordingsWarning(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          '$count снимки сè уште не се поставени. Ако избришете сега, ќе ги изгубите — оставете ја апликацијата отворена додека не заврши поставувањето.',
      one:
          '1 снимка сè уште не е поставена. Ако избришете сега, ќе ја изгубите — оставете ја апликацијата отворена додека не заврши поставувањето.',
    );
    return '$_temp0';
  }

  @override
  String get deleteConfirmGraceSubtitle => 'Проверете што ќе се случи со вашите податоци пред да заминете.';

  @override
  String get deletePauseConfirmation => 'Omi е паузиран. Продолжете со снимање кога било.';

  @override
  String deleteProcessingKept(int count, int days) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Сè уште се обработуваат $count снимки. Ќе се чуваат на вашата сметка уште ',
      one: '1 снимка сè уште се обработува. Ќе се чува на вашата сметка уште ',
    );
    String _temp1 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: '$days дена.',
      one: '1 ден.',
    );
    return '$_temp0$_temp1';
  }

  @override
  String deleteDataErasedAfterDays(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: 'Вашите спомени и разговори ќе бидат избришани по $days дена.',
      one: 'Вашите спомени и разговори ќе бидат избришани по 1 ден.',
    );
    return '$_temp0';
  }

  @override
  String get deleteAppsDisconnectImmediately => 'Вашите апликации и интеграции веднаш ќе се исклучат.';

  @override
  String get deleteSubscriptionImmediately => 'Вашата претплата веднаш ќе биде откажана.';

  @override
  String get deleteRestoreTitle => 'Вашата сметка чека бришење';

  @override
  String get deleteRestoreSubtitle => 'Се премисливте? Обновете ја сметката пред да биде избришана.';

  @override
  String get deleteRestoreKeepData => 'Обновете ги вашите спомени и разговори.';

  @override
  String get deleteRestoreBillingNotice =>
      'Претплатата ќе остане откажана. Повторно поврзете ги апликациите и интеграциите по обновувањето.';

  @override
  String deleteRestoreDaysRemaining(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: 'Имате уште $days дена за да го вратите вашиот профил.',
      one: 'Имате уште 1 ден за да го вратите вашиот профил.',
    );
    return '$_temp0';
  }

  @override
  String get deleteRestoreButton => 'Обнови ја мојата сметка';

  @override
  String get deleteFinishButton => 'Заврши со бришењето';

  @override
  String get deleteFinishNowButton => 'Избриши ја мојата сметка сега';

  @override
  String get deleteFinishNowWarning =>
      'Со ова завршува периодот за обновување. Вашата сметка и снимките во неа ќе бидат трајно избришани.';

  @override
  String get deleteRestoreLessThanDayRemaining => 'Имате помалку од еден ден за да го вратите вашиот профил.';

  @override
  String get deleteFinishNowTitle => 'Да го избришете вашиот профил?';

  @override
  String get syncHealthAlerts => 'Известувања за состојба на синхронизација';

  @override
  String get syncHealthAlertsDescription => 'Извести ме ако Omi повеќе од ден не синхронизира снимки';

  @override
  String get syncStallAlertTitle => 'Omi не се синхронизира';

  @override
  String syncStallAlertBody(int hours) {
    return 'Повеќе од $hours часа нема синхронизирано снимки од вашиот Omi. Отворете Omi за да ја проверите врската на уредот.';
  }

  @override
  String get activityAttentionSyncStalledTitle => 'Omi не се синхронизира';

  @override
  String activityAttentionSyncStalledSubtitle(int hours) {
    return 'Повеќе од $hours часа нема синхронизирано снимки';
  }

  @override
  String get yearlySwitchTitle => 'Префрли на годишно';

  @override
  String yearlySwitchRowSavings(String amount) {
    return 'Заштедете $amount годишно';
  }

  @override
  String yearlySwitchHomeTitle(String amount) {
    return 'Заштедете $amount годишно со годишно плаќање';
  }

  @override
  String yearlySwitchFirstYearHeadline(String monthly) {
    return 'Годишно: $monthly/мес. првата година';
  }

  @override
  String yearlySwitchFirstYearBilled(String price, String yearly) {
    return 'Се наплаќа годишно: $price за првата година, потоа $yearly годишно';
  }

  @override
  String get yearlySwitchHomeSubtitle => 'Истиот план, плаќање еднаш годишно';

  @override
  String get yearlySwitchPlanLabel => 'План';

  @override
  String yearlySwitchPlanValue(String plan, String price) {
    return '$plan, $price годишно';
  }

  @override
  String get yearlySwitchFirstYearLabel => 'Прва година';

  @override
  String yearlySwitchFirstYearValue(String monthly, String price) {
    return '$monthly/мес., $price годишно';
  }

  @override
  String get yearlySwitchDueToday => 'За плаќање денес';

  @override
  String get yearlySwitchRenews => 'Обновување';

  @override
  String yearlySwitchRenewsAt(String date, String price) {
    return '$date за $price';
  }

  @override
  String get yearlySwitchCreditNote => 'Вклучува кредит за остатокот од овој месец.';

  @override
  String get yearlySwitchDeclined => 'Плаќањето е одбиено. И понатаму плаќате месечно.';

  @override
  String get yearlySwitchFailed => 'Префрлањето не успеа. И понатаму плаќате месечно.';

  @override
  String get yearlySwitchPreviewFailed => 'Цената не можеше да се вчита.';

  @override
  String get yearlySwitchUnavailable => 'Годишното плаќање моментално не е достапно за вашиот план.';

  @override
  String get yearlySwitchDoneTitle => 'Сега плаќате годишно';

  @override
  String yearlySwitchDoneBody(String amount, String date) {
    return 'Денес се наплатени $amount. Обновување на $date.';
  }

  @override
  String chatAppsWaitingMessageIn(String app) {
    return 'Испратете ја пораката во $app. Овој екран се ажурира штом Omi ќе ја добие.';
  }

  @override
  String chatAppsCodeExpiredMessageIn(String app) {
    return 'Добијте нов код и испратете го од $app.';
  }

  @override
  String get episodeWritingNotes => 'Пишуваме белешки…';

  @override
  String get homeStepTranscribing => 'Транскрибираме…';

  @override
  String get episodeWritingNotesDetail => 'Прво ја завршуваме транскрипцијата. Може да ја напуштите страницата.';

  @override
  String episodeCoversUpTo(Object time) {
    return 'Опфаќа до $time · целосни белешки на крајот';
  }

  @override
  String liveTranscribedUpTo(Object time) {
    return 'Транскрибирано до $time';
  }

  @override
  String liveAudioSaved(Object duration) {
    return 'Зачувани $duration';
  }

  @override
  String get liveAudioSavedDetail => 'Говорниците и конечната транскрипција ќе се појават тука при прикачувањето.';

  @override
  String get searchNoiseFilter => 'Кратки клипови';

  @override
  String reviewChangeConversationCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count разговори',
      one: '1 разговор',
    );
    return '$_temp0';
  }

  @override
  String reviewChangePlaceCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count места',
      one: '1 место',
    );
    return '$_temp0';
  }

  @override
  String reviewChangeShowAll(int count) {
    return 'Прикажи ги сите ($count)';
  }

  @override
  String get reviewChangeSeeEvidence => 'Види докази';

  @override
  String get reviewChangeViewTask => 'Види задача';

  @override
  String get dreamReportShadowBanner =>
      'Режим на преглед: Dream покажува што би променил, но во вашата сметка засега ништо не се менува.';

  @override
  String dreamReportStats(int records, int tokens) {
    return 'Прочитани ставки: $records · токени: $tokens';
  }

  @override
  String get dreamReportFeedback => 'Пријавено до тимот на Omi';

  @override
  String dreamReportPasses(int count, int limit) {
    return '$count од $limit извршувања денес';
  }

  @override
  String dreamReportQueued(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count промени чекаат',
      one: '1 промена чека',
      zero: 'Нема промени на чекање',
    );
    return '$_temp0';
  }

  @override
  String dreamReportDropped(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count постари промени се прескокнати',
      one: '1 постара промена е прескокната',
    );
    return '$_temp0';
  }

  @override
  String dreamReportPrivacyHeld(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count извештаи се задржани поради приватност',
      one: '1 извештај е задржан поради приватност',
    );
    return '$_temp0';
  }

  @override
  String get syncStepLabelDownload => 'Omi → телефон';

  @override
  String get syncStepLabelUpload => 'Подигање';

  @override
  String get syncStepLabelTranscribe => 'Транскрипција';

  @override
  String get syncDetailsForSupport => 'За поддршка';

  @override
  String get episodeOnDeviceNotesFootnote =>
      'Се создаваат на твојот телефон додека зборуваш. Целосните белешки доаѓаат со конечната транскрипција.';

  @override
  String get episodeOnThisPhone => 'На овој телефон';

  @override
  String get livePreviewNoEngineTitle => 'Безбедно снима';

  @override
  String get onTheWayDetailsForSupport => 'Детали за поддршка';

  @override
  String homeNoiseFoldHidden(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Скриени се $count кратки клипови',
      one: 'Скриен е 1 краток клип',
    );
    return '$_temp0';
  }

  @override
  String get homeNoiseFoldShow => 'Прикажи';

  @override
  String homeNoiseFoldHide(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Скрии $count кратки клипови',
      one: 'Скрии 1 краток клип',
    );
    return '$_temp0';
  }

  @override
  String get speakerWholeRecording => 'Примени на целата снимка';

  @override
  String get speakerSelectionChanged => 'Говорникот се промени. Изберете ги редовите повторно.';

  @override
  String speakerRenameIssue(String reason) {
    String _temp0 = intl.Intl.selectLogic(
      reason,
      {
        'limit': 'Снимката е преголема. Изберете помалку редови во еден разговор.',
        'partial': 'Некои редови се зачувани. Изберете ги преостанатите и обидете се повторно.',
        'other': 'Некои редови се зачувани. Изберете ги преостанатите и обидете се повторно.',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerRecordingCoverage(String state, int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Преименувани се $count редови само во достапните разговори.',
      one: 'Преименувани се 1 редови само во достапните разговори.',
    );
    String _temp1 = intl.Intl.selectLogic(
      state,
      {
        'scope': 'Други редови со овој глас (опфатот на снимката не е потврден)',
        'other': '$_temp0',
      },
    );
    return '$_temp1';
  }

  @override
  String get episodeFinishingUp => 'Се завршува…';

  @override
  String get buildAndShareApp => 'Направи и сподели своја прилагодена апликација';

  @override
  String get membersAndCounting => '8000+ членови и се зголемува.';

  @override
  String get privacyIntro =>
      'На Omi, сме посветени на заштита на вашата приватност. Оваа страница вам овозможува контрола како ваши податоци се складираат и користат.';

  @override
  String get dataProtectionDesc =>
      'Вашите податоци се безбедни по стандард со силна енкрипција. Преглед ваши поставки и идните опции за приватност подолу.';

  @override
  String get transcriptionConfig => 'Конфигурирај STT провајдер';

  @override
  String get importDataConfig => 'Увези податоци од други извори';

  @override
  String get understandingSubtitle => 'Зборови разбрани од ваши разговори.';

  @override
  String get rememberingSubtitle => 'Факти и детали запомнети за вас.';

  @override
  String get debugLogsDesc => 'Помага при дијагностицирање проблеми';

  @override
  String get deleteKnowledgeGraphMessage =>
      'Ово ќе избрише сави извлечени податоци на граф на знаење (чворови и врски). Ваши оригинални спомени ќе останат безбедни. Графот ќе биде обновен со текот на времето или при следното барање.';

  @override
  String get deleteKnowledgeGraphDesc => 'Очисти сите чворови и врски';

  @override
  String get enhanceTranscriptAccuracyDesc =>
      'Како што нашиот модел се подобрува, можеме да обезбедиме подобри резултати на транскрипција за ваши записи.';

  @override
  String get bestInClassTranscription => 'Најдобра транскрипција без подесување';

  @override
  String get optimizedForConversation => 'Оптимизирано за разговор';

  @override
  String get highAccuracy => 'Висока точност';

  @override
  String get privacyFirst => 'Приватност прво';

  @override
  String get keepGoing => 'Продолжи, ја правиш добро работа';

  @override
  String get personalGrowthJourney => 'Вашите лично растење патување со AI што слуша на секое ваше слово.';

  @override
  String get memoryAllowUse => 'Дозволи употреба';

  @override
  String get memoryDontUse => 'Не користи';

  @override
  String get alwaysInContext => 'Секогаш во контекст';

  @override
  String get firmwareBatteryAbove15 => 'Батерија над 15%';

  @override
  String get configureSttProvider => 'Конфигурирај STT обезбедувач';

  @override
  String get clearAllNodesAndConnections => 'Обриши сите јазли и врски';

  @override
  String get welcomeToOmiDescription =>
      'Добредојде на Omi! Твојот AI придружник е подготвен да ти помогне со разговори, задачи и повеќе.';

  @override
  String get conversationsProcessedAutomatically => 'Разговорите се обработуваат автоматски';

  @override
  String get getInsightsInstantly => 'Добивај увиди и резимеа веднаш';

  @override
  String get dailyScoreDescription => 'Оценка која ти помага да се\nфокусираш на извршување.';

  @override
  String get startConversation => 'Почни разговор и дозволи магијата да почне';

  @override
  String get wearableAiCompanion => 'Преносив AI придружник';

  @override
  String get organizeAndControlMemories => 'Организирај и управувај со твои мемории';

  @override
  String get setAllMemoriesToPrivate => 'Постави сите мемории во приватна видливост';

  @override
  String get setAllMemoriesToPublic => 'Постави сите мемории во јавна видливост';

  @override
  String get selectPreferredLanguageForBestExperience =>
      'Одберете го вашиот претпочитан јазик за најдобро Omi искуство';

  @override
  String get enableFeaturesForBestExperience => 'Овозможи функции за најдобро Omi искуство на твоето уредување.';

  @override
  String get deliveryTimeDescription => 'Кога да приме твое дневно резиме';

  @override
  String get configureSTTProvider => 'Конфигурирај STT добавувач';

  @override
  String get setConversationEndDescription => 'Постави кога разговорите автоматски завршува';

  @override
  String get clearNodesDescription => 'Избриши сите јазлови и врски';

  @override
  String get deleteKnowledgeGraphWarning =>
      'Ово ќе избрише сви изведени податоци на граф на знаење. Твоите оригинални спомени остануваат безбедни.';

  @override
  String get createAndShareYourApp => 'Создај и дели твоја апликација';

  @override
  String get e2eeDescription =>
      'Криптирање крај-до-крај е голдениот стандард за приватност. Кога е овозможено, твои податоци се криптирани на твоето уредување пред да се испрати на нашите серверски места. Тоа значи нема никој, дури и Omi, може да пристапи твој содржај.';

  @override
  String get secureEncryptionDescription =>
      'Твои податоци се криптирани со клуч единствен за тебе на нашите серверски места, хостирани на Google Cloud. Тоа значи твој суров содржај е недостапен за никој, вклучително Omi персонал или Google, директно од базата на податоци.';

  @override
  String get e2eeCardDescription =>
      'Овозможи за максимална безбедност каде само ти можеш пристапи твои податоци. Кликни за да научиш повеќе.';

  @override
  String get yourOmiUnleashed => 'Вашиот Omi, ослободен. Одете неограничено за бесконечни можности.';

  @override
  String get privacyIntroText =>
      'Во Omi, го земаме вашата приватност многу сериозно. Сакаме да бидеме транспарентни за податоците што ги собираме и како ги користиме за да го подобриме нашиот производ за вас. Ево што треба да знаете:';

  @override
  String get commitmentText =>
      'Посветени сме да ги користиме соберените податоци само за да го направиме Omi подобар производ за вас. Вашата приватност и доверба се од највисокo значење за нас.';

  @override
  String get thankYouText =>
      'Благодариме што сте вреден корисник на Omi. Ако имате прашања или забрзи, слободно нас контактирајте на team@basedhardware.com.';

  @override
  String get knowledgeGraphDeleteDescription =>
      'Ова ќе го избрише целиот извлечен графички податок на знаење (чворови и врски). Вашите оригинални мемории ќе остану безбедни. Графикот ќе се преправи со текот на времето или по следната барање.';

  @override
  String get howPeopleWorks =>
      'Откако лицето ќе се создаде, можете да одите на разговор транскрипт и да им доделите одговарачки сегменти, на тој начин Omi ќе биде способен да го препознае и нивниот говор!';

  @override
  String get buildAndShareYourCustomApp => 'Создавај и дели ја твојата прилагодена апликација';

  @override
  String get onboardingChooseYourPreference => 'Одберете вашата преференција';

  @override
  String get onboardingGrantRequiredAccess => 'Дозволете потребен пристап';

  @override
  String get apiEnvironmentDescription => 'Одбери на кој позадински систем да се поврзеш';

  @override
  String get phoneCallsUpsellFeature4 => 'Твоите повици останувач приватни и безбедни';

  @override
  String get omisStorageDesc =>
      'Кога твојот Omi не е поврзан на твојот телефон, тој складира звук локално на неговата вградена меморија. Никогаш не теглиш запис.';

  @override
  String get permissionsSetupDescription => 'Дозволи неколку дозволи за да Omi може да ја направи своја магија.';

  @override
  String get architectSubtitle => 'Напреден AI — илјадници разговори + агентна автоматизација';

  @override
  String syncCardProgressOf(int current, int total) {
    return '$current од $total';
  }

  @override
  String get newestFirst => 'Прво најнови';

  @override
  String get backgroundModeNote => 'Засега работи само со уреди Omi и постојано се подобрува.';

  @override
  String conversationsNotCapturedCount(int count) {
    return 'Не е снимено ($count)';
  }

  @override
  String get speakerTagPromptSubtitle => 'Брза проверка на гласовите од последните два дена';

  @override
  String transcriptionsPendingCount(int count) {
    return 'Чекаат транскрипции $count';
  }

  @override
  String get captureRecoveryBanner => 'Omi не испраќа звук — допрете за повторно поврзување';

  @override
  String get capturePendantDisconnectedDetail =>
      'Приврзокот ја изгуби врската со овој телефон. Omi ќе се поврзе повторно сам кога приврзокот е вклучен и во близина. Сè што е снимено досега е безбедно.';

  @override
  String get capturePendantDisconnectedShort => 'Omi ќе се поврзе повторно сам';

  @override
  String pinPersonSubtitle(String name) {
    return 'Задржете го $name и очекувајте го во вашите разговори';
  }

  @override
  String get pinPersonHonestLine => 'Omi прашува пред да поврзе слични гласови.';

  @override
  String speakerTagPromptHintConfirm(String name) {
    return 'Да ја зголемува сигурноста за $name.';
  }

  @override
  String get localCopiesSection => 'Локални копии';

  @override
  String get forYou => 'За вас';

  @override
  String get stopThese => 'Запри ги овие';

  @override
  String get addToTasks => 'Додај во Задачи';

  @override
  String get showInTranscript => 'Прикажи транскрипт';

  @override
  String tentativeTaskDueDate(String date) {
    return 'Рок околу $date';
  }

  @override
  String tentativeTaskDueDateSemantics(String date) {
    return 'Привремен рок $date';
  }

  @override
  String get openTask => 'Отвори задача';

  @override
  String get completeTask => 'Заврши задача';

  @override
  String get reopenTask => 'Повторно отвори задача';

  @override
  String get addingToTasks => 'Се додава во Задачи';

  @override
  String get taskAddedToTasks => 'Задачата е создадена';

  @override
  String get completedStatus => 'Завршено';

  @override
  String get notCompletedStatus => 'Во очекување';

  @override
  String get referralAffiliate => 'Партнерска програма';

  @override
  String get referralCampaignTerms =>
      'Пријателите добиваат 10% попуст на Omi уреди. Купувањата на првите 2 различни пријатели отклучуваат 2 месеца Pro, купувањата на следните 3 различни пријатели уште 3. До 5 пријатели и вкупно 5 месеци.';

  @override
  String referralMilestone(int months, int count, int target) {
    return '$months месеци Pro · $count/$target купувања';
  }

  @override
  String get referralClaim => 'Преземи награда';

  @override
  String referralClaimed(int months) {
    return 'Преземени $months месеци Pro';
  }

  @override
  String get referralRewardPending => 'Наградата се чува до крајот на платената претплата.';

  @override
  String get referralCampaignTitle => 'Препорачајте Omi. Добијте Pro бесплатно.';

  @override
  String get referralCampaignSubtitle => '10% попуст на Omi за нив. До 5 месеци Pro за тебе.';

  @override
  String get referralShareInvite => 'Сподели покана';

  @override
  String get referralYourRewards => 'Твоите награди';

  @override
  String get referralRewardFirstTitle => '2 месеци Pro';

  @override
  String get referralRewardFirstDetail => 'Кога 2 пријатели ќе купат Omi';

  @override
  String get referralRewardSecondTitle => 'Уште 3 месеци';

  @override
  String get referralRewardSecondDetail => 'Кога уште 3 пријатели ќе купат';

  @override
  String get referralClaimShort => 'Преземи';

  @override
  String get paymentDeclinedTitle => 'Вашата картичка е одбиена';

  @override
  String paymentDeclinedMonthlyMessage(String plan, String price) {
    return 'Ажурирајте ја картичката или вратете го $plan за $price месечно';
  }

  @override
  String paymentDeclinedAutoMonthlyMessage(String yearly, String date, String monthly, String settings) {
    return 'Вашето годишно плаќање од $yearly не помина. На $date или потоа ќе ве префрлиме на месечниот план за $monthly месечно. Ажурирајте ја картичката за да останете на годишниот, или откажете во $settings.';
  }

  @override
  String get monthlyMoveTitle => 'Сега сте на месечниот план';

  @override
  String monthlyMoveMessage(String date, String price, String settings, String email) {
    return 'На $date беа наплатени $price и планот се обновува месечно. Откажете во $settings. За враќање на парите, пишете на $email.';
  }

  @override
  String get trialChargeDeclinedMessage => 'Вашиот Omi план не започна. Ажурирајте ја картичката за да го вклучите.';

  @override
  String paymentDeclinedKeepPlanMessage(String plan) {
    return 'Ажурирајте ја картичката за да го задржите $plan';
  }

  @override
  String paymentDeclinedMessage(Object plan) {
    return 'Ажурирајте ја картичката за да го вратите $plan';
  }

  @override
  String get hasLinkedTasksLabel => 'Има поврзани задачи';

  @override
  String get hasTasksFilter => 'Со задачи';

  @override
  String firmwareUpdateNotInstalledMessage(String version) {
    return 'The update didn\'t install. Your pendant is still on $version. Please try again.';
  }

  @override
  String firmwareUpdateNotInstalledCv1Message(String version) {
    return 'Ажурирањето не се инсталираше. Вашиот приврзок и понатаму работи на тековниот фирмвер ($version). Контактирајте ја поддршката наместо повторно да го пробувате ажурирањето.';
  }

  @override
  String get firmwareUpdateUnconfirmedMessage =>
      'Couldn\'t confirm the update. Your pendant hasn\'t reconnected yet. Keep it nearby and check its firmware version before trying again.';

  @override
  String get firmwareUpdateUnconfirmedTitle => 'Update Not Confirmed';

  @override
  String get firmwareVerifyingInstallation => 'Confirming installation… This may take up to 3 minutes.';

  @override
  String get monthlySwitchTitle => 'Префрли на месечно';

  @override
  String monthlySwitchPlanValue(String plan, String price) {
    return '$plan, $price месечно';
  }

  @override
  String monthlySwitchNote(String yearly) {
    return 'Го заменува неплатеното годишно плаќање од $yearly. Се обновува месечно. Откажете во секое време.';
  }

  @override
  String get monthlySwitchDeclined => 'Плаќањето е одбиено. Вашиот план не е променет.';

  @override
  String get monthlySwitchUnavailable => 'Префрлањето моментално не е достапно. Наместо тоа, ажурирајте ја картичката.';

  @override
  String get monthlySwitchDoneTitle => 'Сега плаќате месечно';

  @override
  String monthlySwitchDoneBody(String price) {
    return 'Денес платено $price. Се обновува месечно.';
  }

  @override
  String get processingDeleteScopeChanged => 'Списокот за обработка се промени. Прегледајте го и обидете се повторно.';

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
      other: '$limitString бесплатни минути',
      one: '$limitString бесплатна минута',
    );
    return 'Искористени $usedString од $_temp0';
  }

  @override
  String freeMinutesResets(String date) {
    return 'Се обновува на $date';
  }

  @override
  String get freeCapBody => 'Бесплатната транскрипција во облакот е паузирана.';

  @override
  String get omiProPlanName => 'Omi Pro';

  @override
  String get freeCapProUnlimited => 'Неограничена транскрипција во облак';

  @override
  String get freeCapProAccuracy => 'Најдобра точност';

  @override
  String get freeCapProWaiting => 'Ги транскрибира вашите снимки што чекаат';

  @override
  String get planChoiceRowTitle => 'Изберете како да продолжи транскрипцијата';

  @override
  String get planChoiceRowSubtitle => 'Omi Pro или на овој телефон';

  @override
  String get freeCapPhoneSubtitle => 'Бесплатно. Останува вклучено додека не се вратите.';

  @override
  String get transcribingOnThisPhone => 'Транскрипција на овој телефон';

  @override
  String get getPro => 'Земете Pro';

  @override
  String get unlock => 'Отклучи';

  @override
  String get transcribeWith => 'Транскрибирај со';

  @override
  String get omiCloud => 'Omi облак';

  @override
  String get thisPhone => 'Овој телефон';

  @override
  String get onDeviceReady => 'Подготвено';

  @override
  String cloudMinutesLeft(int left, int limit, String date) {
    return 'Преостануваат $left од $limit мин · се обновува на $date';
  }

  @override
  String cloudMinutesAvailable(int minutes) {
    return 'Достапни се $minutes минути во облак';
  }

  @override
  String get switchBack => 'Врати се';

  @override
  String get setUpThisPhone => 'Поставете го овој телефон';

  @override
  String get speechRecognition => 'Препознавање говор';

  @override
  String get audioStaysOnPhone => 'Аудиото останува на вашиот телефон';

  @override
  String onDeviceModelDownloadSize(int size) {
    return 'Преземање $size MB';
  }

  @override
  String get downloadNow => 'Преземи сега';

  @override
  String get onWifiLater => 'Подоцна на Wi-Fi';

  @override
  String get conversationWritingSummary => 'Го пишуваме вашето резиме…';

  @override
  String get onTheWayServerWork => 'Работа пријавена од серверот';

  @override
  String get finishNothingToProcess => 'Сè уште нема ништо за обработка.';

  @override
  String get finishStillProcessing => 'Сè уште се обработува. Ќе се појави на почетната.';

  @override
  String get finishBackToHome => 'Назад кон почетна';

  @override
  String get conversationSummaryWhenItEnds => 'Резиме кога ќе заврши овој разговор';

  @override
  String get deviceUploadsWaitingOnServer => 'Подигнувања што чекаат на серверот';

  @override
  String get syncSectionUploaded => 'Прикачени';

  @override
  String get deviceUploadsWaitingOnServerSubtitle => 'Вашето аудио е безбедно на вашиот уред или телефон';

  @override
  String conversationSummaryThrough(String time) {
    return 'Резиме до $time';
  }

  @override
  String get conversationRecentTranscript => 'Скорешен транскрипт';

  @override
  String get finishAlreadySaved => 'Веќе е зачувано. Се наоѓа на Дома.';

  @override
  String get finishAudioNotReceived => 'Аудиото сè уште е на пат.';

  @override
  String get finishFailedOffline => 'Не успеа. Вашето аудио е безбедно.';

  @override
  String get finishFailed => 'Не успеа. Вашето аудио е безбедно.';

  @override
  String get micBlockedCannotRecord => 'Дозволете го микрофонот за снимање.';

  @override
  String get couldNotStartRecording => 'Не успеа да започне снимањето.';

  @override
  String get restorePurchasesFailed => 'Не успеа да се провери вашиот план.';

  @override
  String get firmwareCheckFailed => 'Не успеа да се провери за ажурирања.';

  @override
  String get conversationStillPublic => 'Сè уште е споделено преку линк.';

  @override
  String get goalSaveFailed => 'Не успеа да се зачува вашата цел.';

  @override
  String get goalDeleteFailed => 'Не успеа бришењето. Целта е вратена.';

  @override
  String get goalsLoadFailed => 'Не успеа да се вчитаат вашите цели.';

  @override
  String get missingTargetEndedRecording => 'Снимањето веќе заврши.';

  @override
  String get missingTargetMemory => 'Тој спомен повеќе не постои.';

  @override
  String get missingTargetTask => 'Таа задача повеќе не постои.';

  @override
  String get missingTargetConversation => 'Не успеа да се отвори овој разговор.';

  @override
  String get couldNotRefreshConversations => 'Не успеа да се освежи.';

  @override
  String get connectDeviceForOfflineSync => 'Поврзете го вашиот Omi за синхронизација.';

  @override
  String get useDifferentAccountMessage => 'Ќе бидете одјавени, а поставките за Omi на овој телефон ќе се ресетираат.';

  @override
  String get rayBanMetaNotFoundAfterSetup => 'Наочалите не се најдени. Дали се вклучени?';

  @override
  String get couldNotMoveTask => 'Не успеа да се премести задачата.';

  @override
  String lockedTasksKept(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Избришано. $count заклучени задачи се задржани.',
      one: 'Избришано. 1 заклучена задача е задржана.',
    );
    return '$_temp0';
  }

  @override
  String get settingNotSaved => 'Не успеа да се зачува таа промена.';

  @override
  String get couldNotLoadNotificationSettings => 'Не успеа да се вчитаат вашите поставки.';

  @override
  String get waitForOmiToFinish => 'Почекајте Omi да заврши.';

  @override
  String get voiceNoteTooShort => 'Премногу кратко. Задржете за снимање.';

  @override
  String get submitAppMissingFields => 'Додадете име, опис, слика, категорија и способност за да поднесете.';

  @override
  String get appSetupNotFinished => 'Поставувањето сè уште не е завршено.';

  @override
  String get finishNothingKeptTitle => 'Ништо за задржување';

  @override
  String get submitAppFinishDetails => 'Дополнете ги деталите за способноста и цените погоре за да поднесете.';

  @override
  String get finishNothingNew => 'Уште нема ништо ново.';

  @override
  String get takingLongerThanUsual => 'Трае подолго од вообичаено. Ќе го имате на Дома.';

  @override
  String get couldNotCheckOnIt => 'Не успеа проверката. Обидете се повторно.';

  @override
  String get upgradeToOpenThisOne => 'Надградете за да го отворите овој.';

  @override
  String get missingTargetConversationGone => 'Тој разговор беше избришан.';

  @override
  String get cantConnectRightNow => 'Моментално не може да се поврзе.';

  @override
  String get loadOlderFailed => 'Не успеа да се вчитаат постарите. Допрете за повторен обид.';

  @override
  String listeningWithDuration(String duration) {
    return 'Слуша · $duration';
  }

  @override
  String get conversationLiveNoEdits => 'Почекајте да заврши за да го промените.';

  @override
  String get finishedSummaryReady => 'Резимето е готово';

  @override
  String get writingSummaryStatus => 'Пишува резиме…';

  @override
  String get stillWorkingOnIt => 'Сè уште се работи на тоа.';

  @override
  String get deviceReadyToUse => 'Подготовено за употреба';

  @override
  String get firmwareUpdateFirmwareTooOld =>
      'Фирмверот на вашиот уред е премногу стар за ова ажурирање. Контактирајте со поддршката за помош при ажурирањето на уредот.';

  @override
  String get firmwareUpdateAppRequired =>
      'Ова ажурирање на фирмверот бара понова верзија на апликацијата Omi. Ажурирајте ја апликацијата од вашата продавница за апликации, па проверете повторно.';

  @override
  String get quietPayerTitle => 'Нема снимки 5 дена';

  @override
  String get quietPayerMessage => 'Проверете го вашиот Omi.';

  @override
  String get quietPayerCheck => 'Провери';

  @override
  String get playManageSubscription => 'Управувај со претплатата';

  @override
  String get playBilledByGoogle => 'Се наплаќа преку Google Play';

  @override
  String get playPurchasePending => 'Плаќањето чека. Omi Pro започнува штом Google Play го потврди.';

  @override
  String get playRestoreOtherSignIn =>
      'Вашиот Omi Pro е на друга сметка. Најавете се со сметката со која го купивте или контактирајте со поддршката.';

  @override
  String get playRestoreUnavailable =>
      'Не можевме да го потврдиме купувањето. Обидете се повторно или контактирајте со поддршката.';

  @override
  String get playRestoreSwitch => 'Смени сметка';

  @override
  String get playRestoreSupport => 'Контактирај поддршка';

  @override
  String get playPurchaseOtherAccount => 'Ова купување на Google Play припаѓа на друга Omi сметка.';

  @override
  String get playPurchaseNotConfirmed =>
      'Сè уште не можевме да го потврдиме купувањето. Ќе пробаме повторно автоматски.';

  @override
  String get playRenewalTerms =>
      'Автоматски се обновува по прикажаната цена додека не откажете. Управувајте или откажете во секое време на Google Play.';

  @override
  String get playPaidAppUnavailable => 'Не е достапно на Android';

  @override
  String get pageNotAvailableInApp => 'Оваа страница не е достапна во апликацијата.';

  @override
  String get shopOrderPlacedCheckEmail => 'Нарачката е направена. Потврдата ќе ја најдете во е-поштата.';

  @override
  String get prepaidCodeOnlyEntry => 'Искористи однапред платен код';

  @override
  String get prepaidCodeOnlyDiscountError => 'Тука може да се искористат само целосно однапред платени кодови.';

  @override
  String get prepaidCodeEntry => 'Имате код?';

  @override
  String get prepaidCodeTitle => 'Искористете код';

  @override
  String get prepaidCodeFieldHint => 'Внесете го вашиот код';

  @override
  String get prepaidCodeRedeem => 'Искористи';

  @override
  String get prepaidCodeRedeemed => 'Кодот е искористен';

  @override
  String prepaidCodeResult(String reason) {
    String _temp0 = intl.Intl.selectLogic(
      reason,
      {
        'invalid': 'Овој код не е важечки. Проверете го и обидете се повторно.',
        'used': 'Овој код е веќе искористен.',
        'expired': 'Овој код е истечен.',
        'hasPlan': 'Веќе имате план. Вашиот код не е искористен. Искористете го кога ќе заврши вашиот план.',
        'notPrepaid': 'Овој код не може да се искористи тука. Искористете го кога ќе изберете план.',
        'notEligible': 'Овој код не може да се користи на оваа сметка.',
        'rateLimited': 'Премногу обиди. Обидете се подоцна.',
        'other': 'Нешто тргна наопаку. Обидете се повторно.',
      },
    );
    return '$_temp0';
  }

  @override
  String get playStripeBilledOnWeb => 'Се наплаќа преку omi.me. Откажете овде во секое време.';

  @override
  String get playStripeBilledOnWebShort => 'Се наплаќа преку omi.me.';

  @override
  String playStripePlanPaused(String plan) {
    return 'Вашиот план $plan е паузиран.';
  }

  @override
  String get firmwareNewestSupportedForDevice => 'Вашиот уред веќе ја користи најновата поддржана верзија на фирмверот';

  @override
  String get firmwareSyncRecordingsFirstTitle => 'Прво синхронизирајте ги вашите записи';

  @override
  String get firmwareSyncRecordingsFirstMessage =>
      'Некои записи се уште се на вашиот уред. Оставете ги да ја завршат синхронизацијата со телефонот, а потоа започнете со ажурирањето.';

  @override
  String get deleteFromServerTitle => 'Да се избрише насекаде?';

  @override
  String get deleteFromServerMessage =>
      'Оваа снимка е прикачена, но сè уште не е транскрибирана. Со бришењето трајно се брише и копијата на серверите на Omi, па никогаш нема да биде транскрибирана. Ова не може да се врати.';

  @override
  String get deletedRecordingAlreadyTranscribed =>
      'Веќе е транскрибирана. Избришете го нејзиниот разговор за да ја отстраните.';

  @override
  String get deletedRecordingWillBeProcessed =>
      'Обработката на оваа снимка ќе продолжи. Можеш да го избришеш разговорот кога ќе се појави.';

  @override
  String get deleteRecordingKeepsConversation =>
      'Бришењето овде ја отстранува копијата од телефонот. Разговорите за веќе транскрибираните снимки остануваат.';

  @override
  String get batteryRestartToRefresh => 'Рестартирајте го Omi за освежување';

  @override
  String get transcriptHoldLineHint => 'Притиснете и задржете ред за да именувате кој зборува.';

  @override
  String get experimentalDesign => 'Експериментален дизајн';

  @override
  String get experimentalDesignDescription => 'Испробајте го новиот дизајн пред објавување.';

  @override
  String get endConversationShort => 'Заврши';

  @override
  String get storageUploadedTitle => 'Веќе е подигнато';

  @override
  String get storageUploadedSubtitle => 'Транскрибирано. Отстранувањето на копијата од телефонот не губи ништо.';

  @override
  String get storageFreeUpSpace => 'Ослободи простор';

  @override
  String get storageNotUploadedTitle => 'Сè уште не е подигнато';

  @override
  String get storageNotUploadedWarning => 'Бришењето го губи ова аудио засекогаш.';

  @override
  String get storageDeleteEverything => 'Избриши сè';

  @override
  String storageFreeUpTitle(String duration) {
    return 'Ослободи $duration?';
  }

  @override
  String get storageFreeUpMessage =>
      'Го отстранува копијата од телефонот на веќе транскрибирано аудио. Вашите разговори остануваат.';

  @override
  String get storageDeletePendingMessage =>
      'Ова аудио не е подигнато, па не може да се врати. За време на бришењето синхронизацијата се паузира.';

  @override
  String storageDeleteAllTitle(String duration) {
    return 'Избриши сите $duration аудио?';
  }

  @override
  String storageDeleteAllMessage(String duration) {
    return 'Вклучува $duration што не е подигнато и не може да се врати. За време на бришењето синхронизацијата се паузира.';
  }

  @override
  String get storageDeleteAllUploadedMessage =>
      'Ги отстранува сите снимки зачувани на овој телефон. Вашите разговори остануваат.';

  @override
  String get storageClearStopping => 'Синхронизацијата се запира…';

  @override
  String storageClearDeleting(String progress) {
    return 'Се брише… $progress';
  }

  @override
  String get storageClearVerifying => 'Се проверува што остана…';

  @override
  String storageClearDone(String duration) {
    return 'Избришано $duration';
  }

  @override
  String storageClearPartial(String deleted, String remaining) {
    return 'Избришано $deleted. $remaining не можеше да се избрише.';
  }

  @override
  String storageClearOmiUnreachable(String duration) {
    return '$duration сè уште е на вашиот Omi. Поврзете го и обидете се повторно.';
  }

  @override
  String get storageClearFailed => 'Не можеше да се избрише. Обидете се повторно.';

  @override
  String get syncDetailsBeingChecked => 'Резервни копии од зачуваните разговори';

  @override
  String get consentPromisesTitle => 'Вашите разговори остануваат ваши';

  @override
  String get consentPromiseEncrypted => 'Шифрирани при пренос и складирање.';

  @override
  String get consentPromiseOpenSource => 'Omi е со отворен код, па секој може да провери што прави.';

  @override
  String get consentPromiseDeleteAnytime => 'Избришете кој било разговор или сите ваши податоци во секое време.';

  @override
  String get consentPromiseNoTraining => 'Нашите партнери за ВИ не ги обучуваат своите модели со вашите разговори.';

  @override
  String get permissionPrimingBlocked => 'Ова е исклучено во Поставки. Вклучете го таму за да го користите.';

  @override
  String get permissionPrimingNotificationsTitle => 'Добијте ги потсетниците штом бидат подготвени';

  @override
  String get permissionPrimingNotificationsBody =>
      'Omi испраќа резимеа од разговори, потсетници за задачи и одговори од вашите апликации. Ова може да го промените во секое време во Поставки.';

  @override
  String get permissionPrimingNotificationsCta => 'Дозволи известувања';

  @override
  String get permissionPrimingNotificationsSample => 'Вашиот разговор со Sam: 3 следни чекори за испраќање';

  @override
  String get permissionPrimingLocationTitle => 'Запомнете каде се случиле работите';

  @override
  String get permissionPrimingLocationBody =>
      'Omi ја користи вашата локација за да бележи каде се одржале разговорите и за да дава локални одговори во чатот (како временска прогноза и места во близина) со помош на АИ и пребарување на интернет. Ова можете да го промените во секое време во Поставки.';

  @override
  String get permissionPrimingLocationCta => 'Дозволи локација';

  @override
  String get permissionPrimingLocationSample => 'Кафе со Sam · Центар';

  @override
  String get permissionPrimingBackgroundTitle => 'Оставете Omi да работи во заднина';

  @override
  String get pairingHavingTrouble => 'Имате проблеми?';

  @override
  String get pairingHoldCloseTitle => 'Држете го Omi блиску до телефонот';

  @override
  String get pairingLookingForOmi => 'Се бара вашиот Omi…';

  @override
  String get pairingConnecting => 'Се поврзува…';

  @override
  String get pairingConnected => 'Поврзано';

  @override
  String get pairingClosedCheckLight => 'Нема светло? Притиснете го копчето еднаш за да го вклучите.';

  @override
  String get pairingClosedCheckCharge => 'Сè уште нема светло? Полнете го неколку минути.';

  @override
  String get pairingClosedCheckNear => 'Држете го уредот до телефонот, па обидете се повторно.';

  @override
  String get pairingPickerClosed => 'Не е избран уред.';

  @override
  String get pairingReadyTitle => 'Вашиот Omi е подготвен';

  @override
  String get firstMemoryListeningDevice => 'Слуша преку вашиот Omi';

  @override
  String get firstMemoryListeningPhone => 'Слуша преку вашиот телефон';

  @override
  String get firstMemoryMicrophoneNeeded => 'На Omi ѝ треба микрофонот за да ве слуша.';

  @override
  String get firstMemoryAllowMicrophone => 'Дозволи микрофон';

  @override
  String get firstMemoryCouldNotStart => 'Omi не успеа да започне со слушање. Засега може да го прескокнете ова.';

  @override
  String get firstMemoryFreeTalkTitle => 'Раскажете му на Omi за вашата недела';

  @override
  String get firstMemoryFreeTalkDevice => 'Само зборувајте. Вашиот Omi веќе слуша, не се потребни копчиња.';

  @override
  String get firstMemoryFreeTalkPhone => 'Само зборувајте. Засега Omi слуша преку вашиот телефон.';

  @override
  String get firstMemoryFreeTalkHints =>
      'На пример: на што работите, што правите за забава или кого ќе видите оваа недела.';

  @override
  String get firstMemoryTranscriptPlaceholder => 'Вашите зборови ќе се појавуваат тука додека зборувате.';

  @override
  String get pairingAddDevice => 'Додај уред';

  @override
  String get pairingAddDeviceHint => 'Вклучете го уредот и држете го блиску до телефонот, па допрете „Додај уред“.';

  @override
  String get pairingLookingForDevice => 'Се бара вашиот уред…';

  @override
  String get pairingConnectFailed =>
      'Не може да се поврзе. Проверете дали светлото е црвено и дали уредот е до телефонот, или изберете друг уред.';

  @override
  String get pairingPickerUnavailable => 'Не успеавме да започнеме со поврзување. Обидете се повторно за малку.';

  @override
  String get pairingSetupFailed =>
      'Поставувањето не заврши. Држете го уредот блиску до телефонот и обидете се повторно.';

  @override
  String get deviceOnboardingSkipStep => 'Прескокни го овој чекор';

  @override
  String get voiceProfileNotesOnTheWay => 'Вашите белешки се на пат кон Почетна';

  @override
  String get voiceProfileRecordingInProgress =>
      'Omi снима разговор во моментов. Отворете го најгоре на Почетна и допрете „Крај разговор“, па вратете се за да го научите Omi на вашиот глас.';

  @override
  String playbackSkipBack(String seconds) {
    return 'Премотај $seconds секунди наназад';
  }

  @override
  String playbackSkipForward(String seconds) {
    return 'Премотај $seconds секунди нанапред';
  }

  @override
  String speakerTalkTime(String duration) {
    return 'Време на зборување $duration';
  }

  @override
  String speakerClipPlay(String time) {
    return 'Пушти го клипот на $time';
  }

  @override
  String get speakerClipStop => 'Запри го клипот';

  @override
  String playbackSpeedChange(String speed) {
    return 'Промени ја брзината на $speed';
  }

  @override
  String get deviceCatchUpFromOmi => 'од вашиот Omi';

  @override
  String get deviceNotUploading => 'Не се прикачува';

  @override
  String get deviceSafeOnPhone => 'безбедно на овој телефон';

  @override
  String deviceUploadingQueue(String duration) {
    return 'Се прикачува $duration';
  }

  @override
  String get onTheWayMovingFromOmi =>
      'Аудиото се префрла од вашиот Omi на овој телефон. Разговорите се дополнуваат кога ќе пристигне.';

  @override
  String get uploadsNotGoingThrough => 'Прикачувањата не поминуваат';

  @override
  String uploadsSafeOnPhone(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count снимки се безбедни на овој телефон. Omi автоматски продолжува да се обидува.',
      one: '1 снимка е безбедна на овој телефон. Omi автоматски продолжува да се обидува.',
    );
    return '$_temp0';
  }

  @override
  String get syncDetailsCouldNotUpload => 'Не може да се прикачи';

  @override
  String get localAudioKeepRecent => 'Последни 7 дена';

  @override
  String get localAudioKeepAlways => 'Секогаш';

  @override
  String get localAudioKeepRecentSubtitle => 'Неодамнешните разговори се репродуцираат веднаш. До 2 GB.';

  @override
  String get localAudioKeepAlwaysSubtitle => 'Секоја снимка останува на овој телефон.';

  @override
  String get syncCardNoNewRecordings => 'Нема нови снимки за синхронизирање';

  @override
  String get deviceAlsoCatchingUp => 'исто така се префрла од вашиот Omi';

  @override
  String localAudioKeepDays(int days) {
    return '$days дена';
  }

  @override
  String get localAudioKeepUntilDeleted => 'Додека не ги избришете';

  @override
  String get localAudioKeepCurrentSubtitle =>
      'Вашата тековна поставка. Изберете една од опциите подолу за да ја промените.';

  @override
  String get localAudioKeepRecentConfirmTitle => 'Да се зачуваат само последните 7 дена?';

  @override
  String get localAudioKeepRecentConfirmMessage =>
      'Аудиото постаро од 7 дена ќе биде отстрането од овој телефон. Разговорите ќе останат, а аудиото што Omi го чува во облакот ќе остане таму.';

  @override
  String get localAudioKeepRecentConfirmAction => 'Отстрани постаро аудио';

  @override
  String homeLockedTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count записи чекаат',
      one: '1 запис чека',
    );
    return '$_temp0';
  }

  @override
  String get homeLockedSubtitle => 'Зачувани безбедно · отклучи за читање';

  @override
  String get homeLockedSubtitleNoPlans => 'На сигурно · обработката е паузирана';

  @override
  String homeOlderNotesTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count постари белешки',
      one: '1 постара белешка',
    );
    return '$_temp0';
  }

  @override
  String get homeOlderNotesSubtitle => 'Постара од 30 дена · не е избришана';

  @override
  String get olderNotesTitle => 'Постари од 30 дена';

  @override
  String get olderNotesPlan =>
      'Бесплатниот план ги прикажува белешките од последните 30 дена. Pro повторно ги прикажува постарите.';

  @override
  String get freeHistoryNoticeTitle => 'За постарите белешки ќе треба Pro';

  @override
  String freeHistoryNoticeBody(String date, int days, String page) {
    return 'Од $date, бесплатниот план ги прикажува белешките од последните $days дена. Постарите белешки се скриени, а не избришани. Pro повторно ги прикажува сите. Може да извезете сè во секое време во Поставки, во „$page“.';
  }

  @override
  String olderNotesSafe(String page) {
    return 'Ништо не е избришано. Може да извезете сè во Поставки, во „$page“.';
  }

  @override
  String get homeTakingLonger => 'Потребно е повеќе време од вообичаено';

  @override
  String get homeFinishingOpensWhenReady => 'Ќе се отвори штом ќе биде подготвено';

  @override
  String get activityOnThisPhone => 'На овој телефон';

  @override
  String activityUnlinkedRecordings(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          'Не успеавме да утврдиме со која сметка се направени $count снимки на овој телефон. Остануваат на телефонот.',
      many:
          'Не успеавме да утврдиме со која сметка се направени $count снимки на овој телефон. Остануваат на телефонот.',
      few:
          'Не успеавме да утврдиме со која сметка се направени $count снимки на овој телефон. Остануваат на телефонот.',
      one: 'Не успеавме да утврдиме со која сметка е направена $count снимка на овој телефон. Останува на телефонот.',
    );
    return '$_temp0';
  }

  @override
  String activityOnThisPhoneSummary(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count записи, зачувани само на овој телефон',
      one: '1 запис, зачуван само на овој телефон',
    );
    return '$_temp0';
  }

  @override
  String get activityTranscribeAll => 'Транскрибирај ги сите';

  @override
  String homeRowCouldNotFinish(String title) {
    return '„$title“ не можеше да се заврши';
  }

  @override
  String get homeRowCouldNotFinishUntitled => 'Разговорот не можеше да се заврши';

  @override
  String get homeRecordingCouldNotSend => 'Записот не можеше да се испрати';

  @override
  String get cancelCheckMyOmi => 'Провери го мојот Omi';

  @override
  String get firstMemoryKeepTalking => 'Продолжете да зборувате…';

  @override
  String get firstMemoryGotYourVoice => 'Гласот е препознаен';

  @override
  String paywallTrialPerMonth(String price) {
    return '$price/мес.';
  }

  @override
  String paywallTrialSavePercent(int percent) {
    return 'Заштедете $percent%';
  }

  @override
  String get deviceOnboardingEndConversationSaved => 'Зачувано. Започна нов разговор.';

  @override
  String get deviceOnboardingDoubleTapMute => 'Исклучи / вклучи звук';

  @override
  String get pairingWakeStepPress => 'Притискајте го копчето додека Omi не завибрира.';

  @override
  String get pairingWakeStepLight =>
      'Проверете дали свети или трепка црвено светло. Црвеното значи дека уредот е вклучен и подготвен за спарување. Веќе свети црвено? Подготвени сте.';

  @override
  String get pairingWakeStepClose => 'Држете го до телефонот, па допрете Продолжи.';

  @override
  String get pairingChooseDifferentDevice => 'Изберете друг уред';

  @override
  String get pairingStillConnecting =>
      'Сè уште се поврзува… Проверете дали светлото е црвено и дали уредот е веднаш до телефонот.';

  @override
  String get pairingSwitchingDevice => 'Оваа врска се прекинува…';

  @override
  String get pairingHelpTitle => 'Помош за спарување';

  @override
  String get pairingHelpLightTitle => 'Што значи светлото';

  @override
  String get pairingHelpLightRed => 'Црвено: вклучен и подготвен за спарување';

  @override
  String get pairingHelpLightBlinking => 'Трепка црвено: вклучен и чека телефонот да го постави часовникот';

  @override
  String get pairingHelpLightBlue => 'Сино: поврзан со телефонот';

  @override
  String get pairingHelpLightOff => 'Нема светло: исклучен е или батеријата е празна. Полнете го неколку минути.';

  @override
  String get pairingHelpPowerTitle => 'Вклучување и исклучување';

  @override
  String get pairingHelpTurnOn => 'Вклучување: притискајте го копчето додека Omi не завибрира.';

  @override
  String get pairingHelpTurnOff => 'Исклучување: држете го копчето 3 секунди.';

  @override
  String get pairingHelpWaitAfterOff =>
      'Штотуку го исклучивте? Почекајте неколку секунди пред повторно да го вклучите.';

  @override
  String get pairingHelpStillTitle => 'Сè уште не се поврзува?';

  @override
  String get pairingHelpKeepClose => 'Вклучете Bluetooth и држете го Omi веднаш до телефонот.';

  @override
  String get pairingHelpRestart => 'Исклучете го Omi и повторно вклучете го, па обидете се пак.';

  @override
  String get pairingHelpOtherDevices => 'Користите друг уред? Видете ги сите поддржани уреди';

  @override
  String get connectClaudeTitle => 'Поврзи Claude';

  @override
  String get connectClaudeStepCopy => 'Ја копираме серверската врска на Omi';

  @override
  String get connectClaudeStepAdd => 'Залепете ја во приспособен конектор';

  @override
  String get connectClaudeStepApprove => 'Допрете Додај, потоа Поврзи и најавете се во Omi';

  @override
  String get connectClaudeStepRoutine => 'Наречете го Omi и залепете го она што го копиравме';

  @override
  String get connectClaudeStepApi => 'Допрете API, потоа Создај';

  @override
  String get connectClaudeStepToken => 'Копирајте го токенот, вратете се и залепете го';

  @override
  String get connectClaudePasteEmpty => 'Нема што да се залепи. Прво копирајте го во Claude.';

  @override
  String get connectClaudeTokenMissing => 'Тоа не е токенот. Копирајте го во Claude и залепете го тука.';

  @override
  String get connectClaudeRejected => 'Claude не го прифати овој токен. Создајте нов во Claude и залепете го.';

  @override
  String get connectClaudeStepLink => 'Допрете Готово, копирајте ја врската за API, вратете се и залепете ја';

  @override
  String get connectClaudeLinkMissing => 'Тоа не е врската за API. Копирајте ја во Claude и залепете ја тука.';

  @override
  String get connectClaudeOpen => 'Копирај врска и отвори Claude';

  @override
  String get disconnectClaude => 'Исклучи го Claude';

  @override
  String get disconnectClaudeQuestion => 'Да го исклучите Claude?';

  @override
  String get disconnectClaudeMessage =>
      'Claude повеќе нема да може да ги чита вашите Omi спомени, разговори или задачи.';

  @override
  String connectClaudeClientIdHint(String clientId) {
    return 'Ако Claude побара OAuth Client ID, внесете $clientId и оставете го клиентскиот таен клуч празен.';
  }

  @override
  String get connectAiPromptGearHint => 'Поврзете ChatGPT, Claude или вашите агенти во Поставки во секое време.';

  @override
  String get recapNotifyTitle => 'Вашиот дневен преглед е подготвен';

  @override
  String get recapNotifyBody =>
      'Omi го сумира вашиот ден: главните моменти, одлуки и задачи. Вклучете ги известувањата за да го добиете секое резиме веднаш штом ќе биде подготвено.';

  @override
  String get recapNotifyAllow => 'Вклучи известувања';

  @override
  String get livePreviewLiveTextReason => 'Видете ги вашите зборови како се појавуваат додека зборувате.';

  @override
  String paywallTrialFirstChargeOn(String date) {
    return 'Ако започнете денес, прва наплата околу $date';
  }

  @override
  String get storageDeleteFromPhone => 'Избриши од овој телефон';

  @override
  String get storageDeleteFromOmi => 'Избриши од вашиот Omi';

  @override
  String storageDeletePhoneTitle(String duration) {
    return 'Избриши $duration од овој телефон?';
  }

  @override
  String storageDeleteOmiTitle(String duration) {
    return 'Избриши $duration од вашиот Omi?';
  }

  @override
  String get pairingYourDevices => 'Вашите уреди';

  @override
  String get pairingYourDevicesHint => 'Допрете го уредот што сакате да го поврзете.';

  @override
  String get pairingDeviceNearby => 'Во близина';

  @override
  String get pairingDeviceNotNearby => 'Не е во близина';

  @override
  String get pairingDeviceChecking => 'Се проверува…';

  @override
  String get pairingDeviceCurrent => 'Тековен уред';

  @override
  String get pairingDeviceCouldNotConnect => 'Не може да се поврзе';

  @override
  String get pairingDeviceOptions => 'Опции за уредот';

  @override
  String get pairingRemoveDevice => 'Отстрани од Omi';

  @override
  String get pairingRemoveDeviceFailed =>
      'Овој уред не може да се отстрани. Обидете се повторно или отстранете го во Поставки > Omi > Додатоци.';

  @override
  String get pairingPairNewDevice => 'Спари нов уред';

  @override
  String get pairingNewDeviceHint =>
      'Веќе сте го поврзувале порано? Изберете го погоре. За нов уред, вклучете го и држете го близу до телефонот.';

  @override
  String get voiceSetupTitle => 'Научете го Omi да препознава гласови';

  @override
  String voiceSetupProgress(int done, int total) {
    return '$done/$total завршени';
  }

  @override
  String get voiceSetupReadyTitle => 'Препознавањето глас е вклучено';

  @override
  String voiceSetupReadyCount(int count, int total) {
    return 'Гласови што Omi ги препознава: $count/$total';
  }

  @override
  String get voiceSetupOwnVoice => 'Вашиот глас';

  @override
  String get voiceSetupOwnVoiceDone => 'Omi го знае вашиот глас';

  @override
  String get voiceSetupOwnVoiceTodo => 'За Omi никогаш да не ве помеша со некој друг';

  @override
  String get voiceSetupCloudAudio => 'Аудио во облак';

  @override
  String get voiceSetupCloudAudioDone => 'Снимките се зачувуваат за Omi да може да учи од нив';

  @override
  String get voiceSetupCloudAudioTodo => 'Omi го учи секој глас од зачуваните снимки';

  @override
  String get voiceSetupRemember => 'Запомни ги гласовите на именуваните луѓе';

  @override
  String get voiceSetupRememberDone => 'Omi чува краток примерок од гласот на секое лице што ќе го именувате';

  @override
  String get voiceSetupRememberTodo => 'Кога ќе именувате некого, Omi чува краток примерок од неговиот глас';

  @override
  String get voiceSetupTurnOn => 'Вклучи';

  @override
  String get voiceSetupTeach => 'Научи го Omi';

  @override
  String voiceBlockerRememberDetail(String name) {
    return 'Вклучете го за Omi да може да го препознае $name следниот пат.';
  }

  @override
  String get voiceBlockerCloudTitle => 'Аудиото во облак е исклучено';

  @override
  String voiceBlockerCloudDetail(String name) {
    return 'Omi учи гласови од зачувани снимки. Вклучете аудио во облак за да може да го препознае $name.';
  }

  @override
  String get voiceNotSaved => 'Гласот не е зачуван';

  @override
  String get personVoiceSection => 'Глас';

  @override
  String personVoiceRecognized(String name) {
    return 'Omi го препознава гласот на $name';
  }

  @override
  String personVoiceLearning(String name) {
    return 'Omi го учи гласот на $name…';
  }

  @override
  String get personVoiceNoSample => 'Сè уште нема примерок од гласот';

  @override
  String personVoiceNoSampleDetail(String name) {
    return 'Означете го $name во разговор и Omi ќе зачува краток примерок од неговиот глас.';
  }

  @override
  String personVoiceNeedsSeconds(int seconds, String name) {
    return 'Ќе бидат доволни уште околу $seconds s јасен говор од $name.';
  }

  @override
  String confidenceNextVoiceSetup(String name) {
    return 'На Omi му треба и примерок од гласот на $name. Прво завршете го поставувањето на гласот во Луѓе.';
  }

  @override
  String confidenceNextVoiceLabel(String name) {
    return 'На Omi му треба и примерок од гласот на $name. Означете го лицето во разговор.';
  }

  @override
  String peopleDeletePartial(int deleted, int total) {
    return 'Не можеа да се избришат сите: избришани се $deleted/$total. Обидете се повторно за останатите.';
  }

  @override
  String get voiceProfileEndToTeach =>
      'Omi снима разговор во моментов. Завршете го, па Omi ќе го зачува како и обично и потоа ќе го слуша вашиот глас.';

  @override
  String get voiceProfileEndAndTeach => 'Заврши го разговорот и научи го';

  @override
  String get voiceProfileOmiPaused =>
      'Вашиот Omi е паузиран. Продолжете со снимањето за да го научите Omi на вашиот глас.';

  @override
  String get voiceProfileCouldNotResume => 'Снимањето не можеше да продолжи. Обидете се повторно.';

  @override
  String get voiceProfileCouldNotEnd => 'Разговорот не можеше да се заврши. Обидете се повторно.';

  @override
  String get voiceSetupReadyEmpty => 'Наведете нечие име во разговор и Omi ќе го научи гласот на таа личност';

  @override
  String get storageOnThisPhone => 'На овој телефон';

  @override
  String get storageOnYourOmi => 'На вашиот Omi';

  @override
  String storageOnPhoneAndOmi(String phone, String device) {
    return 'На овој телефон $phone · На вашиот Omi $device';
  }

  @override
  String storageDeletePendingTitle(String duration) {
    return 'Избриши $duration аудио?';
  }

  @override
  String phoneKeptAudioTitle(String duration) {
    return '$duration на телефонот';
  }

  @override
  String get phoneKeptAudioSubtitle =>
      'Omi го задржа ова на вашиот телефон. Вашиот телефон го транскрибира бесплатно додека се полни.';

  @override
  String get phoneKeptAudioTranscribing => 'Се транскрибира на овој телефон…';

  @override
  String get phoneKeptAudioSettingUp => 'Се подготвува транскрипција на телефонот';

  @override
  String get phoneKeptAudioWaitingForWifi => 'Поврзете се на Wi-Fi за да поставите транскрипција на телефонот';

  @override
  String get phoneKeptAudioUnsupported =>
      'Овој телефон не може да транскрибира на уредот. Надградете на Omi Pro за транскрипција во облакот.';

  @override
  String get processOnPhoneNow => 'Транскрибирај на овој телефон';

  @override
  String get useThisMonthsMinutes => 'Искористи ги минутите за овој месец';

  @override
  String get phoneKeptUploadStarted => 'Се прикачува со минутите за овој месец';

  @override
  String cloudHeldAudioTitle(String duration) {
    return '$duration на чекање';
  }

  @override
  String get heldAudioWaitingTitle => 'Чека обработка';

  @override
  String get heldAudioWaitingStatus => 'Чека обработка';

  @override
  String get heldAudioKeptNotice => 'Зачувано на вашиот телефон. Нашите сервери го чуваат 60 дена.';

  @override
  String get heldAudioUpgradeToProcess => 'Надградете за да обработите сега';

  @override
  String get cloudHeldAudioBody =>
      'Обработката сега ги користи минутите за овој месец, почнувајќи од најновите снимки.';

  @override
  String get cloudHeldAudioProcessing => 'Се обработува';

  @override
  String heldProcessStarted(String duration) {
    return 'Се обработува $duration';
  }

  @override
  String heldProcessPartial(String processed, String left) {
    return 'Се обработува $processed. $left не се вклопи во минутите за овој месец.';
  }

  @override
  String get heldProcessNoMinutes => 'Нема преостанати минути за овој месец';

  @override
  String get heldProcessNothingWaiting => 'Нема ништо што чека обработка';

  @override
  String get onDeviceChargingOnly => 'Преземај само додека се полни';

  @override
  String get onDeviceModelChoice => 'Модел';

  @override
  String get onDeviceModelChoiceBody =>
      'Секој модел поддржува различни јазици. Се презема само моделот што го користите.';

  @override
  String get onDeviceModelAuto => 'Автоматски';

  @override
  String onDeviceModelAutoValue(String model) {
    return 'Автоматски ($model)';
  }

  @override
  String onDeviceModelAutoBody(String model) {
    return 'Го избира моделот според јазикот на транскрипцијата. Се користи $model.';
  }

  @override
  String get onDeviceModelParakeetBody =>
      '25 европски јазици, вклучувајќи англиски, шпански, француски, германски, италијански, португалски, полски, холандски, руски и украински.';

  @override
  String get onDeviceModelSenseVoiceBody => 'Кинески, кантонски, јапонски, корејски и англиски.';

  @override
  String get onDeviceModelWhisperSmallBody =>
      'Речиси 100 јазици. Користете го кога другите модели не го поддржуваат вашиот јазик.';

  @override
  String get onDeviceModelWhisperBaseBody => 'Речиси 100 јазици. Помал и побрз, но помалку точен.';

  @override
  String get onDeviceModelLowMemory =>
      'Овој телефон има помалку од 6 GB меморија, па затоа користи Whisper base наместо поголемите модели.';

  @override
  String get onDeviceModelSwitchTitle => 'Да се смени моделот за говор?';

  @override
  String onDeviceModelSwitchMessage(String model, String size) {
    return 'Тековниот модел ќе се избрише од телефонот, а ќе се преземе $model ($size).';
  }

  @override
  String get onDeviceModelSwitch => 'Смени';

  @override
  String get firmwareBatteryNeedsCharger =>
      'За ажурирање, стави го Omi на полначот. Отчитањето на батеријата можеби е застарено.';

  @override
  String get pairingDeviceStillConnecting => 'Сè уште се поврзува · држете го до телефонот';

  @override
  String get pairingDeviceTapToRetry => 'Допрнете за повторен обид';

  @override
  String get pairingStopConnecting => 'Запрете го поврзувањето';

  @override
  String pairingNotNearbyCount(int count) {
    return 'Не е во близина ($count)';
  }

  @override
  String get recapRecordedTitle => 'Снимено';

  @override
  String get recapRecordedExplainer => 'Говор снимен во разговорите од овој преглед.';

  @override
  String get recapScreenTimeTitle => 'Време на екранот';

  @override
  String get recapScreenTimeExplainer => 'Од Omi за Mac. Паузите подолги од 5 минути не се бројат.';

  @override
  String get recapNoMemories => 'Нема нови спомени во овој преглед.';

  @override
  String get recapNoTasks => 'Нема нови задачи во овој преглед.';

  @override
  String get newOwnerOfferTitle => 'Пред да заминете';

  @override
  String get newOwnerOfferSubtitle => 'Земете ја првата година од Omi Pro по еднократна цена за нови сопственици.';

  @override
  String get newOwnerOfferPeriod => 'за првата година';

  @override
  String newOwnerOfferThen(String regular) {
    return 'Потоа $regular/година. Откажете во секое време.';
  }

  @override
  String newOwnerOfferEnds(String date) {
    return 'Понудата истекува на $date';
  }

  @override
  String get newOwnerOfferCta => 'Искористете ја понудата';

  @override
  String newOwnerOfferFinePrint(String price, String regular) {
    return 'Денес се наплаќа $price. Се обновува по $regular/година, освен ако не откажете во „Поставки > План и користење“.';
  }

  @override
  String newOwnerOfferRowMinutesMeta(String price, String date) {
    return 'Прва година Pro за $price до $date';
  }

  @override
  String get newOwnerOfferLastDayTitle => 'Последен ден за цената за нови сопственици';

  @override
  String newOwnerOfferLastDayMeta(String price, String date) {
    return 'Цената од $price за првата година Pro истекува на $date';
  }

  @override
  String get connectAgentAdd => 'Додади агент';

  @override
  String get connectAgentAddTitle => 'Додади агент';

  @override
  String get connectAgentAddHint => 'Claude Code, Codex, мојот асистент…';

  @override
  String get connectAgentAddNameEmpty => 'Внесете име за агентот.';

  @override
  String connectAgentAddNameTooLong(int max) {
    return 'Користите $max знаци или помалку.';
  }

  @override
  String get connectAgentAddNameReserved => 'Користете име без „(Omi app)“.';

  @override
  String connectAgentAddNameTaken(String name) {
    return 'Веќе сте поврзале агент по име $name. Наместо тоа, отворете го од листата.';
  }

  @override
  String get connectAgentKeyCopiedNote =>
      'Клучот е копиран. Залепете го само во трезорот со тајни на вашиот агент, па исчистете го клипбордот.';

  @override
  String get connectAgentCopyKeyQuestion => 'Да се копира самиот клуч?';

  @override
  String connectAgentCopyKeyMessage(String name) {
    return 'Секој со овој клуч може да ги чита вашите Omi спомени и разговори додека не го повлечете. Залепете го само во трезорот со тајни на $name, никогаш во чет.';
  }

  @override
  String get connectAgentCopyKey => 'Копирај клуч';

  @override
  String get connectAgentKeyWhat => 'Клуч';

  @override
  String disconnectAgentQuestion(String name) {
    return 'Да го исклучите $name?';
  }

  @override
  String get connectMuseStepPrompt => 'Залепете го промптот во Muse';

  @override
  String get connectMuseStepClientId => 'Внесете го клиентскиот ID на Omi';

  @override
  String get connectMuseStepApprove => 'Отворете го линкот и најавете се на Omi';

  @override
  String get connectMuseCopyClientId => 'Копирај клиентски ID';

  @override
  String get connectMuseClientIdWhat => 'Клиентски ID';

  @override
  String get homeAgentCardTitle => 'Поврзи ги AI алатките што веќе ги користиш со Omi';

  @override
  String get onboardingAiToolsTitle => 'Кој AI користите?';

  @override
  String get onboardingAiToolsOther => 'Друго';

  @override
  String get moreAgents => 'Повеќе агенти';

  @override
  String get moreApps => 'Повеќе апликации';

  @override
  String get connectAgentAgents => 'Агенти';

  @override
  String get connectAgentWaitingToConnect => 'Се чека поврзување';

  @override
  String get connectAgentLinkOnce => 'Линкот работи само еднаш и истекува по 1 час.';

  @override
  String get connectAgentNewLinkShort => 'Нов линк';

  @override
  String get onboardingAiToolsNone => 'Не користам AI алатки';

  @override
  String get onboardingAiToolsPick => 'Избери едно за да го поврзеш со Omi.';

  @override
  String get deviceLinkNotConnected => 'Не е поврзан';

  @override
  String deviceLinkNotConnectedSince(String time) {
    return 'Не е поврзан од $time';
  }

  @override
  String deviceLinkNotNearby(String device) {
    return '$device не е во близина';
  }

  @override
  String get deviceLinkNotNearbyHint => 'Задржете го поблиску или проверете дали е наполнет';

  @override
  String get yourDaysTitle => 'Вашите денови';

  @override
  String get yourDaysPreviousWeek => 'Претходна недела';

  @override
  String get yourDaysNextWeek => 'Следна недела';

  @override
  String get yourDaysPreviousMonth => 'Претходен месец';

  @override
  String get yourDaysNextMonth => 'Следен месец';

  @override
  String get yourDaysLoadFailed => 'Вашите денови не можеа да се вчитаат';

  @override
  String get yourDaysCountsPartial => 'Во овие бројки можеби недостасуваат некои разговори';

  @override
  String get yourDaysAskAboutWeek => 'Прашај за оваа недела';

  @override
  String get yourDaysTodaySoFar => 'Денес досега';

  @override
  String yourDaysRecapTonight(String time) {
    return 'резиме вечер во $time';
  }

  @override
  String get yourDaysNoRecapYet => 'Сè уште нема резиме';

  @override
  String get yourDaysWriteRecap => 'Напиши резиме';

  @override
  String get yourDaysWriting => 'Пишува…';

  @override
  String get yourDaysNothingRecorded => 'Ништо не е снимено';

  @override
  String get yourDaysLight => 'Малку';

  @override
  String get yourDaysBusy => 'Многу';

  @override
  String yourDaysDayCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count дена',
      one: '1 ден',
    );
    return '$_temp0';
  }

  @override
  String get yourDaysSummarize => 'Резимирај ги овие денови';

  @override
  String get yourDaysAsk => 'Прашај за нив';

  @override
  String get yourDaysSeeConversations => 'Види разговори';

  @override
  String yourDaysSummarizePrompt(String range) {
    return 'Резимирај ги моите денови ($range): што се случи, што одлучив и што сè уште стои отворено.';
  }

  @override
  String get activityLogTitle => 'Дневник на активности';

  @override
  String get activityLogChangesTitle => 'Промени од Omi';

  @override
  String get activityLogHistoryTitle => 'Историја на обработка';

  @override
  String get activityLogHistoryEmpty => 'Нема ништо за прикажување';

  @override
  String get activityLogAllChanges => 'Сите промени';

  @override
  String activityLogTidiedPeople(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Средени $count лица',
      one: 'Средена 1 личност',
    );
    return '$_temp0';
  }

  @override
  String activityLogChangedMemories(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Ажурирани $count спомени',
      one: 'Ажуриран 1 спомен',
    );
    return '$_temp0';
  }

  @override
  String activityLogChangedTasks(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Ажурирани $count задачи',
      one: 'Ажурирана 1 задача',
    );
    return '$_temp0';
  }

  @override
  String activityLogFixedTerms(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Исправени $count правописни грешки',
      one: 'Исправена 1 правописна грешка',
    );
    return '$_temp0';
  }

  @override
  String activityLogChangedConversations(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Ажурирани $count разговори',
      one: 'Ажуриран 1 разговор',
    );
    return '$_temp0';
  }

  @override
  String activityLogMadeChanges(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Направени $count промени',
      one: 'Направена 1 промена',
    );
    return '$_temp0';
  }

  @override
  String dayPageRecordingAt(String time) {
    return 'Снимање · $time';
  }

  @override
  String dayPageDreamPeople(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Dream среде $count лица',
      one: 'Dream среде 1 личност',
    );
    return '$_temp0';
  }

  @override
  String dayPageDreamChanges(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Dream направи $count промени',
      one: 'Dream направи 1 промена',
    );
    return '$_temp0';
  }

  @override
  String phoneOnlyCardTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count снимки само на овој телефон',
      one: '1 снимка само на овој телефон',
    );
    return '$_temp0';
  }

  @override
  String phoneOnlySendBefore(String date) {
    return 'Испрати до $date';
  }

  @override
  String get phoneOnlyTapToTryAgain => 'Допрете за да пробате повторно';

  @override
  String get phoneOnlyRecordingPaused => 'Снимањето е паузирано';

  @override
  String get phoneOnlySheetTitle => 'Само на овој телефон';

  @override
  String get phoneOnlySheetBody => 'Omi може да препише аудио стар до 60 дена.';

  @override
  String phoneOnlyDaysLeft(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Уште $count дена',
      one: 'Уште 1 ден',
      zero: 'Последен ден',
    );
    return '$_temp0';
  }

  @override
  String get phoneOnlyTranscribeAll => 'Препиши ги сите';

  @override
  String get phoneOnlyTranscribeBoth => 'Препиши ги двете';

  @override
  String get phoneOnlyRemindLater => 'Потсети ме за 3 дена';

  @override
  String get phoneOnlySaveAudio => 'Зачувај аудио';

  @override
  String get phoneOnlySaveAll => 'Зачувај сè';

  @override
  String get phoneOnlySaveFailed => 'Не успеа да се зачува аудиото.';

  @override
  String get phoneOnlyTooOld => 'Премногу старо за транскрибирање';

  @override
  String get yourDaysAskWeekDraft => 'Резимирај ја оваа недела';

  @override
  String get yourDaysAskDaysDraft => 'Резимирај ги овие денови';

  @override
  String activityLogMoreChanges(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'уште +$count',
      one: 'уште +1',
    );
    return '$_temp0';
  }

  @override
  String get connectAgentIntroTitle => 'Поврзете го Omi со вашите агенти со ВИ';

  @override
  String get onboardingAiToolsMemoryTitle => 'Дајте ѝ меморија на вашата ВИ';

  @override
  String get onboardingAgentExample1 => 'Прија ја побара фактурата за Халворсен до четврток. Да ја подготвам?';

  @override
  String get onboardingAgentExample2 => 'Маркус сака разговор за цените во вторник во 10. Да пратам покана?';

  @override
  String get onboardingAgentExample3 => 'Дана вели дека обновата зависи од поправката на воведот. Да пишам одговор?';

  @override
  String get onboardingAgentExample4 => 'Лена рече дека тимскиот собир е преместен во Ешвил. Да го сменам хотелот?';

  @override
  String get onboardingAgentExample5 => 'На Џун му треба безбедносниот прашалник пред повикот со Акме. Да почнам?';

  @override
  String get onboardingAgentExample6 => 'Одборот бара бројки за изгубени клиенти, не за приходи. Да сменам извештај?';

  @override
  String get onboardingAgentExample7 => 'Том ја премести вашата средба за среда. Дотогаш го бара нацрт-планот.';

  @override
  String get onboardingAgentExample8 => 'Кенџи сака 5 кандидати за интервју до 14-ти. Да ги одберам?';

  @override
  String get onboardingAgentExample9 => 'Му ветивте на Бен одговор за цената на пилотот по повикот. Да го подготвам?';

  @override
  String get onboardingAgentExample10 =>
      'На тимот на Роса му треба писмен план за миграција до прегледот во понеделник.';

  @override
  String get onboardingAgentExample11 => 'На Миа ѝ е роденден во сабота. Спомна сина јакна. Да ја побарам?';

  @override
  String get onboardingAgentExample12 => 'Баба ви полни 90 во јуни. Да ве потсетам да ѝ се јавите таа недела?';

  @override
  String get onboardingAgentExample13 => 'Јона сака комплет за црвен робот за роденден. Да побарам?';

  @override
  String get onboardingAgentExample14 => 'Кеико настапува во четврток во 18 ч. Да ви го преместам повикот?';

  @override
  String get onboardingAgentExample15 => 'Сестрата на Рави доаѓа во петок. Сакате идеи за вечера за четворица?';

  @override
  String get onboardingAgentExample16 => 'Годишнината ви е на 14-ти, а спомнавте дека Марен сака грамофон.';

  @override
  String get onboardingAgentExample17 => 'Хана ви побара рецепт за стартер за кисело тесто. Да ѝ го пратам?';

  @override
  String get onboardingAgentExample18 => 'Мајка ви полни 60 во април. Да почнам да планирам патување во Кјото?';

  @override
  String get onboardingAgentExample19 => 'На Нур ѝ ги ветивте фотографиите од Бајрам. Да ги пратам сега?';

  @override
  String get onboardingAgentExample20 => 'Дев слетува в петок во 9:40. Рековте дека ќе го пречекате. Да го запишам?';

  @override
  String get onboardingAgentExample21 => 'Водоводџијата доаѓа во вторник од 8 до 12. Да ви го резервирам утрото?';

  @override
  String get onboardingAgentExample22 => 'Сопирачките чинат 640 \$ и треба да се сменат до март. Да ве потсетам?';

  @override
  String get onboardingAgentExample23 => 'Г-ѓа Окафор рече дека формуларот за излет е до понеделник. Да ве потсетам?';

  @override
  String get onboardingAgentExample24 => 'Киријата се качува на 1.850 \$ од 1 февруари. Да проверам кога ве известиле?';

  @override
  String get onboardingAgentExample25 => 'Рековте дека снемало јајца и овесно млеко. Да ги додадам на списокот?';

  @override
  String get onboardingAgentExample26 => 'Пасошот ви истекува во мај. Да почнам со обновата?';

  @override
  String get onboardingAgentExample27 => 'Пијано е во четврток во 16:15. Да го сменам терминот за земање на Маја?';

  @override
  String get onboardingAgentExample28 => 'Ветеринарот рече дека Бисквит треба да се вакцинира на 3 март. Да закажам?';

  @override
  String get onboardingAgentExample29 => 'Службата за дозволи затвора во 16 ч. во петок. Да одите во четврток?';

  @override
  String get onboardingAgentExample30 => 'Сметководителот ги бара сметките до 31 јануари. Да отворам папка?';

  @override
  String get onboardingAgentExample31 => 'Спомнавте дека сакате да учите португалски. По 10 минути дневно?';

  @override
  String get onboardingAgentExample32 => 'Рековте дека локалот за рамен на Петтата е најдобар во градот. Го зачував.';

  @override
  String get onboardingAgentExample33 => 'Трипати неделава го спомнавте маратонот. Сакате план за тренинг?';

  @override
  String get onboardingAgentExample34 =>
      'Тројца ја препорачаа истата книга за Кјото. Ја додадов на списокот за читање.';

  @override
  String get onboardingAgentExample35 => 'Рековте дека ќе му се јавите на татко ви. Да одвојам 20 минути во недела?';

  @override
  String get onboardingAgentExample36 => 'Ја зачував идејата од патот до дома – мала библиотека во фоајето.';

  @override
  String get onboardingAgentExample37 => 'Сакате да ја прашате Маја за работата во четврток. Да подготвам белешки?';

  @override
  String get onboardingAgentExample38 => 'Во резимето на предавањето се 3 главни идеи и вашето прашање. Да го покажам?';

  @override
  String get onboardingAgentExample39 => 'На вечера рековте дека Лисабон беше во 2019, не во 2018. Да проверам?';

  @override
  String get onboardingAgentExample40 => 'На прошетка ѝ ветивте на Џен дека ќе ѝ го пратите рецептот. Да го пратам?';

  @override
  String get onboardingAgentExample41 => 'Ќерка ви трипати праша за Месечината. Да подготвам одговор за деца?';

  @override
  String get onboardingAgentExample42 => 'Мајсторот го нарековте „типот со комбето“. Да го најдам бројот?';

  @override
  String get onboardingAgentExample43 => 'Во ходникот рековте „пак за буџетот во четврток“. Да го ставам во календар?';

  @override
  String get onboardingAgentExample44 => 'Рековте дека ќе трчате 5 км во сабота. Уште важи? Да ве потсетам во 6:30?';

  @override
  String get onboardingAgentExample45 => 'На Ана ѝ рековте дека нема да одите во Берлин. Да го откажам хотелот?';

  @override
  String get onboardingAgentExample46 => 'Тајландскиот ресторан затвора во 22 ч. Сега е 21:40. Да се јавам однапред?';

  @override
  String get onboardingAgentExample47 => 'Рековте дека босилекот венее. Да ве потсетам да го полеете?';

  @override
  String get homeListeningHintMessage =>
      'Зборувајте како и обично. Резимето се појавува неколку минути откако ќе завршите.';

  @override
  String get homeSampleConversationTitle => 'Вашиот прв ден со Omi';

  @override
  String get homeSampleConversationLabel => 'Пример';

  @override
  String get homeSampleConversationSummary =>
      'Стоматолошката ординација мора да го помести вашето чистење од четврток. Понудија петок во 10 и ќе го чуваат ако се јавите до среда.';

  @override
  String get homeSampleConversationTask =>
      'Јавете се во стоматолошката ординација до среда за да потврдите петок во 10';

  @override
  String get homeSampleConversationLine1 =>
      'Добар ден, од стоматолошката ординација сме. Мора да го поместиме вашето чистење во четврток.';

  @override
  String get homeSampleConversationLine2 => 'Петок би можел да ми одговара. Ќе проверам и ќе ве повикам.';

  @override
  String get homeSampleConversationLine3 => 'Во ред. Петок во 10 е слободно. Јавете се до среда и ќе го чуваме.';

  @override
  String phoneOnlySavePreparing(int done, int total) {
    final intl.NumberFormat doneNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String doneString = doneNumberFormat.format(done);
    final intl.NumberFormat totalNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String totalString = totalNumberFormat.format(total);

    return 'Подготовка $doneString од $totalString';
  }

  @override
  String phoneOnlySavePartial(int saved, int total, int failed) {
    final intl.NumberFormat savedNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String savedString = savedNumberFormat.format(saved);
    final intl.NumberFormat totalNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String totalString = totalNumberFormat.format(total);
    final intl.NumberFormat failedNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String failedString = failedNumberFormat.format(failed);

    return 'Зачувани: $savedString од $totalString датотеки. Не можеа да се прочитаат: $failedString.';
  }

  @override
  String phoneOnlySaveNoSpace(int gigabytes) {
    final intl.NumberFormat gigabytesNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String gigabytesString = gigabytesNumberFormat.format(gigabytes);

    return 'Нема доволно слободен простор. За зачувување на овој звук потребни се околу $gigabytesString GB.';
  }

  @override
  String phoneOnlySaveUnmatchedTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count снимки не можат да се поврзат со вашата сметка',
      one: '1 снимка не може да се поврзе со вашата сметка',
    );
    return '$_temp0';
  }

  @override
  String phoneOnlySaveUnmatchedMessage(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Можеби се од друга сметка користена на овој телефон.',
      one: 'Можеби е од друга сметка користена на овој телефон.',
    );
    return '$_temp0';
  }

  @override
  String get phoneOnlyDownloadAll => 'Преземи сè';

  @override
  String get captureCheckSttKey => 'Проверете го API клучот';

  @override
  String get captureSttAudioRefused => 'Дел од аудиото не е транскрибиран';

  @override
  String get capturePhoneWarm => 'Телефонот е загреан, пауза';

  @override
  String cancelOfferMoreDaysBody(int days, String date) {
    return 'Добијте уште $days дена бесплатно. Вашиот пробен период сега трае до $date.';
  }

  @override
  String cancelOfferMoreDaysAccept(int days) {
    return 'Добијте уште $days дена бесплатно';
  }

  @override
  String cancelOfferMoreDaysApplied(String date) {
    return 'Готово. Вашиот бесплатен пробен период сега трае до $date.';
  }

  @override
  String cancelOfferPerMonthFirstYear(String price) {
    return '$price/мес. за првата година';
  }

  @override
  String cancelOfferPerMonthNextYear(String price) {
    return '$price/мес. за следната година';
  }

  @override
  String cancelOfferBilledYearly(String amount, String date, String renewal) {
    return 'Годишна наплата: $amount на $date, потоа $renewal годишно. Денес не се наплаќа ништо.';
  }

  @override
  String cancelOfferSwitchToYearly(String amount, String date, String renewal) {
    return 'Вашиот план преминува на годишен. Годишна наплата: $amount на $date, потоа $renewal годишно. Денес не се наплаќа ништо.';
  }

  @override
  String cancelOfferStayPerMonth(String price) {
    return 'Останете за $price/мес.';
  }

  @override
  String cancelOfferBilledApplied(String amount, String date) {
    return 'Готово. Ќе ви биде наплатено $amount на $date.';
  }

  @override
  String cancelOfferConfirmTitle(String amount, String date) {
    return '$amount ќе се наплатат на $date';
  }

  @override
  String cancelOfferConfirmBody(String price, String renewal) {
    return 'Тоа е $price/мес. за годината, потоа $renewal годишно. Денес не се наплаќа ништо.';
  }

  @override
  String cancelOfferConfirmSwitchBody(String price, String renewal) {
    return 'Вашиот план преминува на годишен. Тоа е $price/мес. за годината, потоа $renewal годишно. Денес не се наплаќа ништо.';
  }

  @override
  String get cancelOfferConfirmKeep => 'Задржи го мојот план';

  @override
  String get cancelTrialTitle30 => 'Земете 30 дена бесплатно';

  @override
  String get cancelTrialTitle45 => 'Земете уште 15 дена бесплатно';

  @override
  String get cancelTrialSub30 => 'Неделата брзо поминува. Целиот месец е од нас.';

  @override
  String get cancelTrialSub45 => 'Сè уште не сте сигурни? Не брзајте, ние честиме.';

  @override
  String get cancelTrialBadge => 'Еднократна понуда';

  @override
  String get cancelTrialWas7 => '7 дена';

  @override
  String get cancelTrialWas30 => '30 дена';

  @override
  String get cancelTrialFree30 => '30 дена\nбесплатно';

  @override
  String get cancelTrialFree45 => '45 дена\nбесплатно';

  @override
  String get cancelTrialUnit => 'Omi Pro';

  @override
  String get cancelTrialToday => '\$0 денес';

  @override
  String get cancelTrialTodayBody => 'Сè во Pro останува отклучено.';

  @override
  String get cancelTrialReminder => 'Без изненадувања';

  @override
  String get cancelTrialReminderBody => 'Ќе ве потсетиме 3 дена пред крајот.';

  @override
  String cancelTrialTermsYear(String date, String price) {
    return 'Бесплатно до $date, потоа $price годишно. Откажете во кое било време пред тоа.';
  }

  @override
  String cancelTrialTermsMonth(String date, String price) {
    return 'Бесплатно до $date, потоа $price месечно. Откажете во кое било време пред тоа.';
  }

  @override
  String get cancelTrialAccept30 => 'Земи 30 бесплатни дена';

  @override
  String get cancelTrialAccept45 => 'Земи уште 15 бесплатни дена';

  @override
  String cancelPaidTitleMonth(String price) {
    return 'Следниот месец за $price';
  }

  @override
  String get cancelPaidTitleYear => 'Половина од следната година е на наша сметка';

  @override
  String get cancelPaidSubtitle => 'Останете со Omi Pro и задржете ги сите придобивки.';

  @override
  String cancelPaidAcceptMonth(String price) {
    return 'Земете еден месец за $price';
  }

  @override
  String get cancelPaidAcceptYear => 'Добијте 6 месеци бесплатно';

  @override
  String get cancelPaidFreeYear => '6 месеци\nбесплатно';

  @override
  String get cancelPaidUnitYear => 'во следната година од претплатата';

  @override
  String get cancelPaidUnitMonth => 'за цел месец со Omi Pro';

  @override
  String cancelPaidTodayYear(String date) {
    return 'Претплатата ви е платена до $date.';
  }

  @override
  String cancelPaidTodayMonth(String price, String date) {
    return 'Месецот за $price почнува на $date.';
  }

  @override
  String get cancelPaidFact => 'Сè останува достапно';

  @override
  String get cancelPaidFactBody => 'Задржете ги сите функции на Omi Pro.';

  @override
  String cancelPaidTermsMonth(String price, String date, String renewal, String renewalDate) {
    return '$price на $date, потоа $renewal месечно од $renewalDate. Може да откажете во секое време.';
  }

  @override
  String cancelPaidTermsYear(String price, String date, String renewal, String renewalDate) {
    return '$price за годината на $date, потоа $renewal годишно од $renewalDate. Може да откажете во секое време.';
  }

  @override
  String get deviceCalendarTitle => 'Календар на уредот';

  @override
  String get deviceCalendarConnectBody => 'Синхронизирајте календари од овој уред за белешки од состаноци и разговори.';

  @override
  String get deviceCalendarAccessOff => 'Пристапот до календарот е исклучен. Вклучете го во Поставки.';

  @override
  String get deviceCalendarNoCalendars => 'Нема календари на овој уред.';

  @override
  String get deviceCalendarOnThisDevice => 'На овој уред';

  @override
  String get deviceCalendarSynced => 'Календарот е синхронизиран';

  @override
  String get paywallTrialMonthlyNoTrial => 'Без бесплатен пробен период';

  @override
  String paywallTrialChargedToday(String price) {
    return '$price, се наплаќа денес';
  }

  @override
  String get paywallPlanHeadline => 'Еве што добивате со Omi Pro.';

  @override
  String get syncWaitingAutoRetry =>
      'Вашето аудио е зачувано на овој телефон. Omi ќе продолжи автоматски да се обидува да го прикачи.';

  @override
  String get syncBackupChecking => 'Omi проверува дали серверот ги прими сите аудио записи снимени во живо.';

  @override
  String syncDeleteWholeRecording(int count) {
    return 'Ова ќе ги избрише сите $count аудио датотеки од ова снимање.';
  }

  @override
  String syncPhonePending(String duration) {
    return '$duration на овој телефон без потврдена транскрипција';
  }

  @override
  String get syncReviewRecordings => 'Прегледај записи';

  @override
  String syncPhoneReviewBody(String duration) {
    return 'Да испратите $duration записи од овој телефон на Omi за транскрипција? Ова користи минути од облакот.';
  }

  @override
  String get syncSendToCloud => 'Испрати во облак';

  @override
  String get syncKeepOnPhone => 'Задржи на телефон';

  @override
  String get syncPhoneReviewFailed =>
      'Овие записи моментално не се достапни за транскрипција во облакот. Обидете се повторно подоцна.';

  @override
  String get checkingRecording => 'Се проверува снимањето…';

  @override
  String get noFailedRecordings => 'Нема неуспешни снимки';

  @override
  String get reprocessShort => 'Преработи';

  @override
  String chatSourcesCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count извори',
      one: '1 извор',
    );
    return '$_temp0';
  }

  @override
  String get taskProjects => 'Проекти';

  @override
  String get taskProjectUnknown => 'Проектот е недостапен';

  @override
  String get taskProjectNew => 'Нов проект';

  @override
  String get taskProjectRename => 'Преименувај проект';

  @override
  String get taskProjectArchive => 'Архивирај проект';

  @override
  String get taskProjectRestore => 'Врати проект';

  @override
  String get taskProjectAnchor => 'Изберете недоделена задача за да го започнете овој проект.';

  @override
  String get taskProjectName => 'Име на проектот';

  @override
  String get taskProjectMove => 'Премести во проект';

  @override
  String get taskProjectError => 'Не успеа да се ажурира проектот. Обидете се повторно.';

  @override
  String get taskProjectLoadError => 'Не успеа да се вчитаат проектите.';

  @override
  String get taskProjectPartial =>
      'Некои задачи не успеаја да се преместат. Проверете дали проектот и задачите имаат иста цел.';

  @override
  String get taskProjectArchived => 'Архивиран';

  @override
  String get taskProjectMismatch => 'Изберете отворен проект со иста цел.';

  @override
  String taskProjectAuto(String name) {
    return 'Додадено во $name';
  }

  @override
  String get taskProjectCreateFailed => 'Не успеа да се создаде нов проект. Можеби оваа задача веќе има проект.';

  @override
  String get projectCreateAction => 'Креирај проект';

  @override
  String get projectFirstTask => 'Прва задача';

  @override
  String get projectChooseTask => 'Избери постоечна задача';

  @override
  String get projectNoProjects => 'Сè уште нема проекти';

  @override
  String get projectEmptyHint => 'Групирајте поврзани задачи во проект за да бидат заедно.';

  @override
  String get projectAlreadyExists => 'Проект со ова име веќе постои.';

  @override
  String get projectArchivedHint => 'Вратете го овој проект пред да додадете задачи.';

  @override
  String get projectSavedTaskRetry =>
      'Задачата е зачувана. Обидете се повторно за да го завршите креирањето на проектот.';

  @override
  String get projectUseTask => 'Користи ја оваа задача';

  @override
  String get projectChooseTitle => 'Избери задача';

  @override
  String get projectCreatedFeedback => 'Проектот е креиран';

  @override
  String get taskProjectPickerTitle => 'Проект';

  @override
  String get syncDetailsWaitingToUpload => 'Се чека подигнување';

  @override
  String get syncDetailsOnDeviceOnly => 'Само на уред';

  @override
  String get dreamReportExplainer =>
      'Dream ја средува вашата сметка во позадина. Ги поправа правописните грешки и погрешно слушнатите имиња во вашите разговори, ги спојува дупликатите и претвора она за што зборувате во спомени и предложени задачи.';

  @override
  String get dreamReportPassExplainer =>
      'Секое извршување е еден премин: една проверка на тоа што се променило во вашата сметка од последниот пат. Сите промени на Dream можете да ги вратите во Скорешни промени.';

  @override
  String get googleTasksDueDateOnly =>
      'Вашите задачи се синхронизираат со вашата Google Tasks сметка. Google Tasks го задржува датумот на краен рок, но не и времето, така што сопствените потсетници на Omi сепак ќе ве известат во времето што сте го поставиле.';

  @override
  String get phoneRecordingsPickerTitle => 'Снимки на уредот';

  @override
  String get phoneRecordingsPickerHint =>
      'Изберете снимки за транскрипција во облакот. Ништо не се испраќа додека не потврдите.';

  @override
  String get phoneRecordingsSearch => 'Пребарај по ден или време';

  @override
  String get phoneRecordingFromOmi => 'Од Omi';

  @override
  String phoneRecordingsSelected(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Избрани се $count снимки',
      one: 'Избрана е 1 снимка',
    );
    return '$_temp0';
  }

  @override
  String phoneRecordingsSendDuration(String duration) {
    return 'Испрати $duration во облак';
  }

  @override
  String phoneRecordingsSendTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Да се испратат $count снимки во облакот?',
      one: 'Да се испрати 1 снимка во облакот?',
    );
    return '$_temp0';
  }

  @override
  String get storageSavedBackupsTitle => 'Резервни копии на зачувани разговори';

  @override
  String get storageSavedBackupsSubtitle =>
      'Вашите разговори веќе се зачувани. Бришењето на овие копии од телефонот ослободува простор, но кратките празнини што транскрипцијата на уредот ги пропуштила не може да се вратат.';

  @override
  String get storageDeleteBackups => 'Избриши резервни копии од овој телефон';

  @override
  String storageDeleteBackupsTitle(String duration) {
    return 'Избриши $duration резервни копии на разговори?';
  }

  @override
  String get storageDeleteBackupsMessage =>
      'Вашите зачувани разговори остануваат. Кратките празнини што транскрипцијата на уредот ги пропуштила подоцна не може да се вратат од овие копии. Синхронизацијата се паузира додека тие се бришаат.';

  @override
  String storageDeleteAllBackupsNote(String duration) {
    return 'Ќе се избришат и $duration резервни копии на зачувани разговори. Кратките празнини што транскрипцијата на уредот ги пропуштила подоцна не може да се вратат.';
  }

  @override
  String get diagnosticsHistoryUnavailable => 'Историјата на врските не е достапна';

  @override
  String get beeAudioKeyTitle => 'Аудио клуч за Bee';

  @override
  String get beeAudioKeyIntro =>
      'Фирмверот на Bee 0.6.1 и понов го шифрира аудиото. Omi го дешифрира на овој телефон со клучот на вашата нараквица. Нараквица што веќе има клуч нема да прифати нов, па на Omi му треба клучот што таа веќе го користи. Преземете го со вашата најава на Bee или залепете го ако го имате. Клучот треба да се преземе само еднаш, а потоа повторно се користи.';

  @override
  String get beeAudioKeyStoredNone => 'Нема зачуван клуч за оваа нараквица';

  @override
  String get beeAudioKeyStoredToken => 'Зачувано: целосен токен на клучот за Bee';

  @override
  String get beeAudioKeyStoredBareKey => 'Зачувано: аудио клуч од 16 бајти';

  @override
  String beeAudioKeyLastConnection(String status) {
    return 'Последно поврзување: $status';
  }

  @override
  String get beeAudioKeyFetchTitle => 'Преземете го клучот со најава на Bee';

  @override
  String get beeAudioKeyFetchBody =>
      'Omi ги испраќа истите барања како апликацијата Bee. Залепете го токенот за сесија (заглавието x-bee-token од барање на апликацијата Bee) и фразата за враќање, или вредностите x-bee-proof и x-bee-secret од истото барање. Тие одат само до серверите на Bee и не се зачувуваат. Се чува само преземениот клуч, во безбедното складиште на овој телефон.';

  @override
  String get beeAudioKeyConnectFirst =>
      'Прво поврзете ја нараквицата за Omi да може да го прочита нејзиниот ID на уредот.';

  @override
  String get beeAudioKeySessionTokenLabel => 'Токен за сесија (x-bee-token)';

  @override
  String get beeAudioKeyPassphraseLabel => 'Фраза за враќање';

  @override
  String get beeAudioKeyOrProofSecret => 'Или, наместо фразата за враќање:';

  @override
  String get beeAudioKeyProofLabel => 'Доказ (x-bee-proof)';

  @override
  String get beeAudioKeySecretLabel => 'Тајна (x-bee-secret)';

  @override
  String get beeAudioKeyFetchButton => 'Преземи клуч';

  @override
  String get beeAudioKeyFetching => 'Се презема...';

  @override
  String get beeAudioKeyPasteTitle => 'Залепете клуч што веќе го имате';

  @override
  String get beeAudioKeyPasteBody =>
      'Залепете го аудио клучот од 16 бајти или целосниот токен на клучот за Bee од 108 бајти, како hex или base64. Може и цела рамка за инсталирање клуч, почетното 18 C0 се отстранува автоматски.';

  @override
  String get beeAudioKeyPasteLabel => 'Клуч или токен на клуч';

  @override
  String get beeAudioKeyInvalid =>
      'Се очекува клуч од 16 бајти или токен на клучот за Bee од 108 бајти, како hex или base64.';

  @override
  String get beeAudioKeyWrongBracelet => 'Овој токен на клуч е издаден за друга нараквица.';

  @override
  String get beeAudioKeySave => 'Зачувај клуч';

  @override
  String get beeAudioKeyReplace => 'Замени клуч';

  @override
  String get beeAudioKeyCopy => 'Копирај клуч';

  @override
  String get beeAudioKeyRemove => 'Отстрани клуч';

  @override
  String get beeAudioKeyRemoveTitle => 'Да се отстрани аудио клучот за Bee?';

  @override
  String get beeAudioKeyRemoveBody =>
      'Omi нема да може да дешифрира аудио од оваа нараквица додека повторно не го додадете клучот. Клучот на нараквицата не се менува. Прво копирајте го клучот ако сакате да го задржите.';

  @override
  String get beeAudioKeySaved =>
      'Клучот е зачуван. Исклучете ја и повторно поврзете ја нараквицата за да го користите.';

  @override
  String get beeAudioKeyCopied => 'Клучот е копиран. Чувајте го на приватно место.';

  @override
  String get beeAudioKeySaveFailed => 'Клучот не можеше да се зачува.';

  @override
  String get beeAudioKeyFetchFailed => 'Клучот не можеше да се преземе. Обидете се повторно.';

  @override
  String get beeFetchSessionRejected => 'Bee не го прифати токенот за сесија. Копирајте нов и обидете се повторно.';

  @override
  String get beeFetchRecoveryNotFound => 'Bee не врати клуч за враќање за оваа сметка.';

  @override
  String get beeFetchWrongPassphrase =>
      'Фразата за враќање не се совпаѓа. Проверете ги зборовите и обидете се повторно.';

  @override
  String get beeFetchCredentialsRejected => 'Bee не ги прифати доказот и тајната.';

  @override
  String get beeFetchUnreadableResponse => 'Одговорот од Bee не содржеше токен на клуч за оваа нараквица.';

  @override
  String get beeFetchNetwork =>
      'Не може да се пристапи до серверите на Bee. Проверете ја врската и обидете се повторно.';

  @override
  String get beeFetchServerError => 'Серверот на Bee врати грешка. Обидете се повторно подоцна.';

  @override
  String get beeEncryptionReady => 'Шифрираното аудио работи.';

  @override
  String get beeEncryptionAwaitingAudio => 'Клучот е поставен. Се чека звук од нараквицата за да се потврди.';

  @override
  String get beeEncryptionOpus => 'Нараквицата испраќа Opus аудио, кое Omi сè уште не го декодира од Bee.';

  @override
  String get beeEncryptionNoSecureIds => 'Нараквицата не одговори на барањето за безбеден ID.';

  @override
  String get beeEncryptionSealedNoKey =>
      'Нараквицата веќе има клуч. Преземете го или залепете го тука, а потоа повторно поврзете се.';

  @override
  String get beeEncryptionNeedsFullToken =>
      'Нараквицата сè уште нема клуч и ѝ треба целосниот токен на клучот за Bee од 108 бајти. Преземете го со најава на Bee.';

  @override
  String get beeEncryptionInstallNoReply => 'Нараквицата не одговори на инсталирањето на клучот.';

  @override
  String get beeEncryptionInstallRejected => 'Нараквицата го одби токенот на клучот.';

  @override
  String get beeEncryptionNoSessionNonce => 'Нараквицата не испрати nonce за сесијата.';

  @override
  String get beeEncryptionKeyDoesNotDecrypt =>
      'Аудиото пристигнува, но не се дешифрира. Зачуваниот клуч веројатно не е од оваа нараквица.';

  @override
  String get beeEncryptionSetupFailed =>
      'Поставувањето шифрирано аудио не успеа. Повторно поврзете се за да се обидете пак.';

  @override
  String beeFirmwareNeedsKey(String name, String version) {
    return 'Вашиот $name работи со фирмвер v$version, кој го шифрира аудиото.\n\nOmi може да го декодира откако ќе го има аудио клучот на нараквицата: отворете Поставки на уред, допрете Аудио клуч за Bee, преземете го клучот со најава на Bee или залепете клуч што веќе го имате, а потоа повторно поврзете се.\n\nДодека не се додаде клуч, снимањето аудио нема да работи со овој фирмвер.';
  }

  @override
  String get beeAudioKeyCopyTitle => 'Да се копира клучот?';

  @override
  String get beeAudioKeyCopyBody =>
      'Секој што го има овој клуч може да го дешифрира аудиото од вашата нараквица, а другите апликации можат да ја читаат привремената меморија. Веднаш залепете го на место достапно само за вас. Omi ја чисти привремената меморија по 1 минута.';

  @override
  String get restoreNoPlanHint =>
      'Не е пронајден активен план. Дали вашето купување вклучува Pro? Проверете ја е-поштата од нарачката за линк или код.';

  @override
  String get restoreEnterCode => 'Внесете код';

  @override
  String get shopifyClaimUsed => 'Оваа понуда е веќе искористена.';

  @override
  String get shopifyClaimHasPlan => 'Веќе имате активен план.';

  @override
  String get shopifyClaimRevoked => 'Оваа понуда повеќе не е достапна.';

  @override
  String get shopifyClaimInvalid => 'Овој линк е неважечки. Проверете ја е-поштата од нарачката за оригиналниот линк.';

  @override
  String get shopifyClaimFailed => 'Не успеавме да го активираме Omi Pro. Обидете се повторно.';

  @override
  String shopifyClaimSuccess(String date) {
    return 'Omi Pro е активен до $date.';
  }

  @override
  String get playRestoreOtherSignInTitle => 'Го пронајдовме вашиот Omi Pro';

  @override
  String get playRestoreUnavailableTitle => 'Враќањето не заврши';

  @override
  String get summaryReadingTranscript => 'Читање на транскрипт…';

  @override
  String get summaryGeneratingTitle => 'Генерирање на наслов…';

  @override
  String get summarySafeToLeave => 'Работи во позадина · можете безбедно да излезете';

  @override
  String get summaryStageTranscriptReady => 'Транскриптот е подготвен';

  @override
  String get summaryStageTitleAndActionItems => 'Наслов и задачи';

  @override
  String get freePlanPhoneOnlyDesc =>
      'Вашиот бесплатен план транскрибира на вашиот телефон. Надградете за да транскрибира во облакот.';

  @override
  String get cloudHeldAudioBodyFree =>
      'Секое притискање претвора едно снимање во транскрипт, без резиме, користејќи ги минутите од овој месец.';

  @override
  String get phoneKeptAudioLinkedSubtitle =>
      'Ова аудио припаѓа на зачуваните разговори, па телефонот не може да го транскрибира. Надградете на Omi Pro за транскрипција во облакот.';

  @override
  String phoneKeptAudioMixedSubtitle(String freeAmount, String linkedAmount) {
    return 'Телефонот бесплатно го транскрибира $freeAmount додека се полни. Останатите $linkedAmount припаѓаат на зачуваните разговори и бараат Omi Pro.';
  }

  @override
  String get continueOnThisPhone => 'Продолжи на овој телефон';

  @override
  String cloudTranscriptionEndsOn(String date) {
    return 'Транскрипцијата во облакот завршува на $date';
  }

  @override
  String cloudTranscriptionThrough(String date) {
    return 'Транскрипција во облакот до $date';
  }

  @override
  String get cloudWindowPaywallBody =>
      'Задржете моментални транскрипти во облакот со Omi Pro. Инаку, Omi преминува на неограничена бесплатна транскрипција на уредот — автоматски преку ноќ додека телефонот се полни, или по барање во секое време (користи батерија).';

  @override
  String cloudWindowPaywallUnsupportedBody(String date) {
    return 'Овој телефон не може да транскрибира на уредот. Надградете на Omi Pro за да продолжите со транскрипција по $date.';
  }

  @override
  String get phoneHelpUnsupportedTitle => 'Зошто овој телефон не може да транскрибира';

  @override
  String get phoneHelpAndroid17Body =>
      'Офлајн транскрипцијата е привремено запрена на Android 17 за да се спречат падови. Вашите снимања остануваат безбедно на телефонот — или надградете на Omi Pro за моментална транскрипција во облакот.';

  @override
  String get phoneHelpProcessorBody =>
      'Транскрипцијата на уредот бара поддржан 64-битен телефонски процесор. Вашите снимања остануваат безбедно на телефонот — или надградете на Omi Pro за моментална транскрипција во облакот.';

  @override
  String get phoneHelpUnavailableBody =>
      'Транскрипцијата на уредот сè уште не е достапна за овој телефон или јазик. Вашите снимања остануваат безбедно на телефонот — или надградете на Omi Pro за моментална транскрипција во облакот.';

  @override
  String get phoneHelpLinkedTitle => 'Зошто вашиот телефон не може да го транскрибира ова';

  @override
  String get phoneHelpLinkedBody =>
      'Ова аудио е дополнителен говор за разговорите веќе зачувани во облакот. Транскрибирањето на телефонот би создало дуплирани разговори. Надградете на Omi Pro, за да се спои автоматски во вашите зачувани разговори.';

  @override
  String get phoneHelpHowTitle => 'Како работи транскрипцијата на телефонот';

  @override
  String get phoneHelpChargingTitle => 'Бесплатно преку ноќ додека се полни';

  @override
  String get phoneHelpChargingBody =>
      'Omi автоматски ги транскрибира задржаните снимања додека е приклучен на полнење (му треба Wi-Fi еднаш за да го преземе говорниот модел).';

  @override
  String get phoneHelpOnDemandTitle => 'По барање во секое време';

  @override
  String phoneHelpOnDemandBody(String button) {
    return 'Допрете $button за веднаш обработка (користи батерија).';
  }

  @override
  String get phoneHelpProTitle => 'Моментално со Omi Pro';

  @override
  String get phoneHelpProBody =>
      'Надградете за транскрипти во облакот во реално време и ознаки за говорници, без да чекате полнење.';

  @override
  String leadAgentNeedsSetup(String name) {
    return 'Гласот на $name сè уште не е поставен. Копирајте го ова упатство и залепете го кај $name за да може да одговара на копчето од вашиот приврзок.';
  }

  @override
  String get leadAgentCopySetupPrompt => 'Копирај упатство за гласовно подесување';

  @override
  String leadAgentSentTo(String name) {
    return 'Испратено до $name';
  }

  @override
  String leadAgentSentDelivered(String name) {
    return 'Испратено до $name · Доставено';
  }

  @override
  String leadAgentSentQueued(String name) {
    return 'Испратено до $name · На чекање';
  }

  @override
  String get personaSourcesTitle => 'Да ѝ дозволите на вашата персона да користи приватни податоци?';

  @override
  String get personaSourcesPublishTitle => 'Да ја направите персоната јавна?';

  @override
  String personaSourcesPublicBody(String name) {
    return '„$name“ е јавна. Луѓето кои зборуваат со неа можат да учат од сè што користи.';
  }

  @override
  String get personaSourcesNow => 'Моментално тоа може да вклучува ваши приватни спомени и скорешни разговори.';

  @override
  String personaSourcesPublishBody(String name) {
    return 'Откако „$name“ ќе стане јавна, луѓето кои зборуваат со неа ќе можат да учат од сè што користи. Изберете што ќе користи.';
  }

  @override
  String get personaSourcesPublicOnly => 'Користи само јавни податоци';

  @override
  String get personaSourcesPublicOnlyDetail =>
      'Само спомени поставени како јавни и вашите поврзани објави на X. Omi ги препишува вашата персона и нејзиниот опис за да се усогласат.';

  @override
  String get personaSourcesAllow => 'Дозволи приватни податоци';

  @override
  String get personaSourcesAllowDetail =>
      'Исто така и ваши приватни спомени и скорешни разговори. Други луѓе можат да дознаат што има во нив.';

  @override
  String get personaSourcesLater =>
      'Ништо не се менува додека не изберете. Можете да одговорите или да го промените ова во Поставки, под Податоци и приватност.';

  @override
  String get personaSourcesChangeLater => 'Подоцна можете да го промените ова во Поставки, под Податоци и приватност.';

  @override
  String get personaSourcesSavedPublicOnly => 'Зачувано. Omi ја препишува вашата персона.';

  @override
  String get personaSourcesSavedAllowed => 'Зачувано. Вашата персона може да користи приватни податоци.';

  @override
  String get personaSourcesSetting => 'Јавна персона';

  @override
  String get personaSourcesSettingDetail => 'Што можат луѓето да научат од вашата персона';

  @override
  String get personaSourcesStatePublicOnly => 'Користи само јавни спомени и објави на X';

  @override
  String get personaSourcesStateAllowed => 'Може да користи приватни спомени и разговори';

  @override
  String get personaSourcesStateUnanswered => 'Сè уште не е избрано. Може да користи скорешни разговори';

  @override
  String get freshNoOmiGetOne => 'Немате Omi? Набавете го';

  @override
  String get freshKickerPrivacy => 'Приватност';

  @override
  String get freshDataEncrypted => 'Шифрирано';

  @override
  String get freshDataEncryptedDetail => 'При пренос и складирање';

  @override
  String get freshDataOpenSource => 'Отворен код';

  @override
  String get freshDataOpenSourceDetail => 'Секој може да провери што прави';

  @override
  String get freshDataDelete => 'Избришете кога сакате';

  @override
  String get freshDataDeleteDetail => 'Кој било разговор или сите податоци';

  @override
  String get freshKickerImportant => 'Важно';

  @override
  String get freshPermissionsTitle => 'Вклучете известувања и локација';

  @override
  String get freshPermissionsNoteIphone => 'Вашиот iPhone ќе праша за секое посебно.';

  @override
  String get freshPermissionsNotePhone => 'Телефонот ќе праша за секое посебно.';

  @override
  String get freshSampleNotification => 'Разговор со Sam: 3 следни задачи';

  @override
  String get freshSamplePlace => 'Кафе со Sam';

  @override
  String get freshSamplePlaceDetail => 'Центар · 10:30';

  @override
  String get freshNotificationsOffTitle => 'Известувањата се исклучени';

  @override
  String get freshNotificationsOffBody =>
      'Нема да добивате известувања кога резимеата или задачите ќе бидат подготвени.';

  @override
  String get freshLocationOffTitle => 'Локацијата е исклучена';

  @override
  String get freshLocationOffBody => 'Кај разговорите нема да се гледа каде се одвивале.';

  @override
  String get freshTurnOnInSettings => 'Вклучи во Поставки';

  @override
  String get freshContinueWithout => 'Продолжи сепак';

  @override
  String get freshMoreLanguages => 'Повеќе јазици';

  @override
  String get freshRedLightReady => 'Црвено светло значи дека е подготвен за поврзување.';

  @override
  String get freshKickerTour => 'Обиколка';

  @override
  String get freshTourBody => 'Кратка практична обиколка. Околу 2 минути.';

  @override
  String get freshKickerAsk => 'Прашања';

  @override
  String get freshAskTitle => 'Omi може да одговори на вашите прашања';

  @override
  String get freshOneShortPress => 'Едно кратко притискање';

  @override
  String get freshAskOutLoud => 'Прашајте што било на глас';

  @override
  String get freshPressAgain => 'Притиснете го копчето повторно кога ќе завршите';

  @override
  String get freshVoiceOffDetail => 'Одговорите остануваат на екранот';

  @override
  String get freshVoiceHeadphonesDetail => 'Приватно, само во вашите уши';

  @override
  String get freshVoiceAlwaysDetail => 'Преку звучникот на телефонот кога нема слушалки';

  @override
  String get freshKickerPower => 'Напојување';

  @override
  String get freshTurnOffTitle => 'Исклучете го вашиот Omi';

  @override
  String get freshTurnOffDetail => 'Светлото се гаси и Omi се исклучува';

  @override
  String get freshTurnOnTitle => 'Повторно вклучете го вашиот Omi';

  @override
  String get freshTurnOnPress => 'Притиснете го копчето еднаш';

  @override
  String get freshTurnOnDetail => 'Omi вибрира и повторно почнува да снима';

  @override
  String get freshLightBlue => 'Сино';

  @override
  String get freshLightRed => 'Црвено';

  @override
  String get freshLightNone => 'Нема светло';

  @override
  String get freshLightReady => 'Подготвен за поврзување';

  @override
  String get freshDoubleTapTitle => 'Изберете што прави двојниот допир';

  @override
  String get freshMuteDetail => 'Паузирајте го снимањето кога сакате приватност';

  @override
  String get freshEndDetail => 'Зачувај го и започни нов';

  @override
  String get freshStarDetail => 'Означи го како важен';

  @override
  String get freshAskSummary => 'Притиснете, зборувајте, притиснете повторно';

  @override
  String get freshVoiceAnswers => 'Гласовни одговори';

  @override
  String get freshHoldButton => 'Држете го копчето';

  @override
  String get freshReplay => 'Повторете ја обиколката кога сакате во Поставки.';

  @override
  String get freshKickerFirstRecording => 'Прва снимка';

  @override
  String get freshWorkTitle => 'Со што се занимавате?';

  @override
  String get freshWorkFounder => 'Основач';

  @override
  String get freshWorkManager => 'Менаџер';

  @override
  String get freshWorkEngineer => 'Инженер';

  @override
  String get freshWhyTitle => 'Зошто Omi?';

  @override
  String get freshChooseAny => 'Изберете повеќе';

  @override
  String get freshWhyMeetings => 'Состаноци';

  @override
  String get freshWhyStudying => 'Учење';

  @override
  String get freshKickerOneQuestion => 'Едно прашање';

  @override
  String get freshKickerAiTools => 'AI алатки';

  @override
  String get freshAiToolsTitle => 'Дајте му слух на вашиот AI';

  @override
  String freshAiToolsConnect(String app) {
    return 'Поврзи $app';
  }

  @override
  String get freshKickerAlmostThere => 'Уште малку';

  @override
  String get freshUseOnMac => 'Користете Omi на вашиот Mac';

  @override
  String get freshWhileYouWait => 'Додека чекате';

  @override
  String get freshTrialReminder => 'Ќе ве потсетиме пред да заврши пробниот период.';

  @override
  String get doubleTapAskOmi => 'Прашај Omi (еден допир исклучен)';

  @override
  String get memoryOnlyYouCanSee => 'Only you can see this';

  @override
  String get summaryEditChanged =>
      'Резимето се промени, па твојата измена не е зачувана. Допри двапати на резимето за да го видиш својот текст.';

  @override
  String taskAppNotDefault(String appName) {
    return 'Вашиот избор е зачуван, но $appName сè уште не ги добива вашите задачи.';
  }

  @override
  String get chooseAList => 'Choose a list';

  @override
  String otaUnconfirmed(Object deviceName) {
    return '$deviceName не потврди дека ажурирањето заврши. Почекајте малку, па обидете се повторно за да ја проверите верзијата.';
  }

  @override
  String get omiStillPaused => 'Omi сè уште е паузиран';

  @override
  String get phoneCallNumberInvalid =>
      'Овој телефонски број не изгледа како вистински. Проверете го или додадете код на земја.';

  @override
  String get planChangedNowMessage => 'Вашиот нов план сега е активен.';

  @override
  String get planChangedAfterTrialMessage =>
      'Вашиот бесплатен пробен период продолжува. Вашиот нов план започнува кога ќе заврши.';

  @override
  String get planChangeScheduledMonthlyMessage =>
      'Промената е закажана! Вашиот годишен план продолжува до крајот на вашиот период на наплата, а потоа автоматски се префрла на месечен.';

  @override
  String get transcriptLineChanged =>
      'Оваа линија се промени додека уредувавте. Отворете ја повторно за да ја поправите.';

  @override
  String get aiGenIconFailedSendAgain =>
      'Вашата апликација е подготвена, но иконата не успеа. Испратете го промптот повторно за повторен обид само за иконата.';

  @override
  String get summaryTranscriptionFailedTitle => 'Не успеа да се транскрибира';

  @override
  String get tasksLoadFailed => 'Вашите задачи не можеа да се вчитаат.';

  @override
  String get couldNotLoadTask => 'Не успеа да се вчита оваа задача';

  @override
  String get homeLockedProcess => 'Допрете за обработка';

  @override
  String get processingLimitReached => 'Месечниот лимит е достигнат';

  @override
  String processingConfirmTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Да се обработат $count снимања?',
      one: 'Да се обработи $count снимање?',
    );
    return '$_temp0';
  }

  @override
  String processingAboutMinutes(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Околу $count минути',
      one: 'Околу $count минута',
    );
    return '$_temp0';
  }

  @override
  String processingAboutHours(num count, String hours) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Околу $hours часа',
      one: 'Околу $hours час',
    );
    return '$_temp0';
  }

  @override
  String get waitingForSound => 'Се чека звук';

  @override
  String get agentHandoffNotDelivered => 'Не е испорачано';

  @override
  String get agentHandoffUnconfirmedTitle => 'Не е потврдено';

  @override
  String agentHandoffUnconfirmed(String name) {
    return '$name можеби веќе го доби ова. Проверете во $name пред да побарате повторно.';
  }

  @override
  String agentHandoffAtLimit(String name) {
    return '$name го достигна лимитот';
  }

  @override
  String agentHandoffNotConnected(String name) {
    return '$name не е поврзан';
  }

  @override
  String get agentHandoffDeclined => 'Не е испратено. Omi не може сам да го направи тоа.';

  @override
  String get agentHandoffEarlierMessages => 'Се испраќаат и неодамнешните пораки од разговорот.';

  @override
  String get agentHandoffIncluded => 'Вклучено во подоцнежно барање.';

  @override
  String get agentHandoffAsksOnce => 'Следниот пат Omi испраќа веднаш, по потреба со неодамнешните пораки.';

  @override
  String agentHandoffTakesButton(String name) {
    return '$name ќе одговара и на копчето од вашиот приврзок наместо Omi. Тоа може да го смените во Интеграции.';
  }

  @override
  String get pendantButtonTitle => 'Копче на приврзокот';

  @override
  String get pendantButtonOmiDetail => 'Одговара на копчето од вашиот приврзок';

  @override
  String pendantButtonPressOnce(String name) {
    return 'Притиснете еднаш за да зборувате со $name';
  }

  @override
  String get pendantButtonNeedsSetup => 'Потребно е поставување на глас';

  @override
  String get pendantButtonSendTest => 'Испрати тест';

  @override
  String get pendantButtonTestDelivered => 'Испорачано';

  @override
  String pendantButtonTestDeliveredIn(int latencyMs) {
    return 'Испорачано за $latencyMs ms';
  }

  @override
  String get pendantButtonTestNotConfigured => 'Гласовното сандаче сè уште не е поставено';

  @override
  String get pendantButtonTestNotListening => 'Агентот моментално не слуша';

  @override
  String get pendantButtonTestWakeUnavailable => 'Услугата за будење е недостапна — обидете се повторно';

  @override
  String get pendantButtonTestTimeout => 'Истече времето на чекање на webhook';

  @override
  String get pendantButtonTestUrlRejected => 'Webhook URL е отфрлен';

  @override
  String pendantButtonTestStatus(String code) {
    return 'Webhook врати $code';
  }

  @override
  String get pendantButtonTestRateLimited => 'Премногу тестови. Почекајте минута и обидете се повторно.';

  @override
  String get pendantButtonTestFailed => 'Не можеше да се испрати тестот. Обидете се повторно.';

  @override
  String get updatePaymentMethod => 'Ажурирај начин на плаќање';

  @override
  String storageDeleteAllUnconfirmedNote(String duration) {
    return 'Аудиото без потврдена резервна копија ($duration) може трајно да се изгуби.';
  }

  @override
  String get exportIncomplete => 'Omi не можеше да ги вклучи сите ваши податоци. Ниедна датотека не беше споделена.';

  @override
  String get exportSaveFailed =>
      'Не можеше да се зачува извозот на овој уред. Проверете го достапниот простор за складирање и обидете се повторно.';

  @override
  String get syncInvalidFile =>
      'Omi не можеше да прикачи датотека во овој формат. Контактирајте со поддршката за помош.';

  @override
  String get transcriptReadUnavailable => 'Во моментов не може да се вчита овој транскрипт.';

  @override
  String get connectDotStepPaste => 'Залепете ја копираната порака во вашиот Dot';

  @override
  String get connectDotSetUp => 'Постави во Dot';

  @override
  String homeOfflineUpdated(String time) {
    return 'Офлајн · Ажурирано $time';
  }

  @override
  String homeCouldNotRefreshUpdated(String time) {
    return 'Освежувањето не успеа · Ажурирано $time';
  }

  @override
  String homeLastUpdated(String time) {
    return 'Последно ажурирано $time';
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
  String get batteryAfterFirstCharge => 'Батеријата се прикажува по првото полнење (~20–30 мин)';

  @override
  String get batteryChargingFirstReading => 'Батеријата се полни · исчитување за ~20–30 мин';

  @override
  String get batteryFirstChargeFullLabel => 'Целосно полнење';

  @override
  String get batteryFirstChargeFullValue => 'Околу 45–60 минути';

  @override
  String get batteryFirstChargeReliableLabel => 'Доверливо исчитување';

  @override
  String get batteryFirstChargeReliableValue => 'Околу 20–30 минути на полначот';

  @override
  String get batteryFirstChargeSheetBody =>
      'Процентот на батеријата на вашиот Omi станува доверлив по првото полнење. До тогаш го криеме за да не видите неточен број.';

  @override
  String get batteryFirstChargeSheetTitle => 'Исчитување на батеријата';

  @override
  String get batteryFirstChargeUnplugTip =>
      'За време на полнење, исчитувањето може да остане скриено сѐ додека накратко не го тргнете Omi од полначот.';

  @override
  String get pairingEmptyBlue => 'Сина светлина? Исклучете го Omi од вашиот друг телефон.';

  @override
  String get pairingEmptyRed => 'Постојана или трепкачка црвена светлина? Држете го Omi близу до вашиот iPhone.';

  @override
  String get pairingEmptyWake => 'Нема светло? Притиснете го копчето на Omi еднаш. Уште не се вклучува? Наполнете го.';

  @override
  String get useLocationInChat => 'Користи локација во чатот';

  @override
  String get useLocationInChatDesc =>
      'Споделете ја вашата локација со Omi чатот и пребарувањето на интернет за локални одговори како временска прогноза и места во близина.';

  @override
  String get pairingTurnBluetoothOn => 'Вклучи Bluetooth';

  @override
  String get pairingAndroidBluetoothOff => 'Bluetooth е исклучен. Вклучете го за да го пронајдете вашиот Omi.';

  @override
  String get pairingBluetoothWaiting => 'Штом Bluetooth ќе биде подготвен, Omi ќе започне да пребарува.';

  @override
  String get pairingBluetoothUnavailable => 'Проверете ги Bluetooth поставките на телефонот и обидете се повторно.';

  @override
  String get pairingNearbyDevices => 'Дозволи уреди во близина';

  @override
  String get pairingNearbyReason =>
      'Omi и треба оваа дозвола за да го пронајде вашиот нослив уред и да се поврзе со него.';

  @override
  String get pairingLocationReason =>
      'Оваа верзија на Android има потреба од пристап до локација за да го пронајде вашиот Omi.';

  @override
  String get pairingNearbySettings => 'Во Поставки, допрете Дозволи и дозволете Уреди во близина за Omi.';

  @override
  String get pairingLocationSettings =>
      'Во Поставки, допрете Дозволи и дозволете Локација за Omi додека ја користите апликацијата.';

  @override
  String get pairingBluetoothOffTitle => 'Вклучете Bluetooth';

  @override
  String get pairingBluetoothWaitingTitle => 'Се чека Bluetooth';

  @override
  String get pairingBluetoothUnavailableTitle => 'Bluetooth не е достапен';

  @override
  String get setupGetOmiDevice => 'Набави Omi';

  @override
  String get pairingErrorTryAgain => 'Не успеавме да се поврземе. Да пробаме повторно.';
}
