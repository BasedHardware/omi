// ignore: unused_import
import 'package:intl/intl.dart' as intl;
import 'app_localizations.dart';

// ignore_for_file: type=lint

/// The translations for Bulgarian (`bg`).
class AppLocalizationsBg extends AppLocalizations {
  AppLocalizationsBg([String locale = 'bg']) : super(locale);

  @override
  String get chunkTimelineSharing => 'Споделяне на отчети за надеждността на записа';

  @override
  String get chunkTimelineSharingDescription =>
      'Изпращайте часовете на запис, състоянието на качването и на устройството до поддръжката на Omi за проверка на липсващи записи. Отчетите не съдържат звук или преписи.';

  @override
  String get sessionExpiredSignInAgain => 'Сесията изтече — влезте отново.';

  @override
  String get appTitle => 'Omi';

  @override
  String get conversationTab => 'Разговор';

  @override
  String get transcriptTab => 'Транскрипт';

  @override
  String get actionItemsTab => 'Задачи';

  @override
  String get deleteConversationTitle => 'Изтриване на разговор?';

  @override
  String get conversationDeleteCloudWarning =>
      'Облачните копия се изтриват от акаунта ви и всички синхронизирани устройства. След като изтече времето за отмяна, изтриването е окончателно.';

  @override
  String get deleteConversationMessage =>
      'Изтриват се и свързаните задачи, аудиозаписи и спомени. Спомените, които сте написали или редактирали, остават.';

  @override
  String get confirm => 'Потвърди';

  @override
  String get cancel => 'Отказ';

  @override
  String get ok => 'ОК';

  @override
  String get delete => 'Изтрий';

  @override
  String get add => 'Добави';

  @override
  String get update => 'Актуализирай';

  @override
  String get save => 'Запази';

  @override
  String get edit => 'Редактиране';

  @override
  String get close => 'Затвори';

  @override
  String get clear => 'Изчисти';

  @override
  String get copyTranscript => 'Копирай стенограма';

  @override
  String get copySummary => 'Копирай обобщение';

  @override
  String get copyConversationId => 'Копиране на ID на разговора';

  @override
  String get conversationIdCopied => 'ID на разговора е копирано в клипборда';

  @override
  String get testPrompt => 'Тествай подсказка';

  @override
  String get reprocessConversation => 'Преработи разговор';

  @override
  String get deleteConversation => 'Изтриване на разговор';

  @override
  String get contentCopied => 'Съдържанието е копирано в клипборда';

  @override
  String get failedToUpdateStarred => 'Неуспешна актуализация на статуса с отметка.';

  @override
  String get conversationUrlNotShared => 'URL адресът на разговора не можа да бъде споделен.';

  @override
  String get errorProcessingConversation => 'Грешка при обработка на разговора. Моля, опитайте отново по-късно.';

  @override
  String get noInternetConnection => 'Няма интернет връзка';

  @override
  String get unableToDeleteConversation => 'Невъзможно изтриване на разговор';

  @override
  String get somethingWentWrong => 'Нещо се обърка! Моля, опитайте отново по-късно.';

  @override
  String get copyErrorMessage => 'Копирай съобщение за грешка';

  @override
  String get errorCopied => 'Съобщението за грешка е копирано в клипборда';

  @override
  String get remaining => 'Оставащо';

  @override
  String get loading => 'Зареждане…';

  @override
  String get loadingDuration => 'Зареждане на продължителност…';

  @override
  String secondsCount(int count) {
    return '$count секунди';
  }

  @override
  String get people => 'Хора';

  @override
  String get addNewPerson => 'Добави нов човек';

  @override
  String get editPerson => 'Редактирай човек';

  @override
  String get createPersonHint => 'Създайте нов човек и обучете Omi да разпознава и тяхната реч!';

  @override
  String get speechProfile => 'Гласов профил';

  @override
  String sampleNumber(int number) {
    return 'Образец $number';
  }

  @override
  String get settings => 'Настройки';

  @override
  String get language => 'Език';

  @override
  String get selectLanguage => 'Изберете език';

  @override
  String get deleting => 'Изтриване…';

  @override
  String get pleaseCompleteAuthentication =>
      'Моля, завършете удостоверяването в браузъра си. След това се върнете в приложението.';

  @override
  String get failedToStartAuthentication => 'Неуспешно стартиране на удостоверяване';

  @override
  String get importStarted => 'Импортирането започна! Ще получите известие, когато приключи.';

  @override
  String get failedToStartImport => 'Неуспешно стартиране на импортиране. Моля, опитайте отново.';

  @override
  String get couldNotAccessFile => 'Не можа да се получи достъп до избрания файл';

  @override
  String get askOmi => 'Попитай Omi';

  @override
  String get done => 'Готово';

  @override
  String get disconnected => 'Прекъснато';

  @override
  String get searching => 'Търсене';

  @override
  String get connectDevice => 'Свържи устройство';

  @override
  String get monthlyLimitReached => 'Достигнахте месечния си лимит.';

  @override
  String get checkUsage => 'Провери използване';

  @override
  String get syncingRecordings => 'Синхронизиране на записи';

  @override
  String get recordingsToSync => 'Записи за синхронизиране';

  @override
  String get allCaughtUp => 'Всичко е актуално';

  @override
  String get sync => 'Синхронизирай';

  @override
  String get pendantUpToDate => 'Медальонът е актуален';

  @override
  String get allRecordingsSynced => 'Всички записи са синхронизирани';

  @override
  String get syncingInProgress => 'Синхронизацията е в ход';

  @override
  String get readyToSync => 'Готово за синхронизация';

  @override
  String get tapSyncToStart => 'Натиснете Синхронизирай за начало';

  @override
  String get pendantStopQuestionTitle => 'Защо спряхте да носите медальона си?';

  @override
  String get pendantStopReasonUncomfortable => 'Неудобно за носене';

  @override
  String get pendantStopReasonHabit => 'Забравях или така и не свикнах да го нося';

  @override
  String get pendantStopReasonCharging => 'Зареждането е досадно';

  @override
  String get pendantStopReasonValue => 'Недостатъчно полезен';

  @override
  String get pendantStopReasonDevice => 'Проблем с устройството';

  @override
  String get pendantStopReasonOther => 'Друго';

  @override
  String get pendantStopOptionalNote => 'Добавете бележка (по избор)';

  @override
  String get pendantStopSendNote => 'Изпрати бележката';

  @override
  String get pendantStopQuestionThanks => 'Благодарим, че споделихте обратната си връзка';

  @override
  String get pendantNotConnected => 'Медальонът не е свързан. Свържете за синхронизация.';

  @override
  String get everythingSynced => 'Всичко вече е синхронизирано.';

  @override
  String get recordingsNotSynced => 'Имате записи, които все още не са синхронизирани.';

  @override
  String get syncingBackground => 'Ще продължим да синхронизираме записите ви във фонов режим.';

  @override
  String get noConversationsYet => 'Все още няма разговори';

  @override
  String get noStarredConversations => 'Няма отбелязани разговори';

  @override
  String get starConversationHint =>
      'За да отбележите разговор, отворете го и натиснете иконката със звезда в заглавието.';

  @override
  String get searchConversations => 'Търсене на разговори';

  @override
  String selectedCount(int count) {
    return '$count избрани';
  }

  @override
  String get merge => 'Обедини';

  @override
  String get mergeConversations => 'Обедини разговори';

  @override
  String mergeConversationsMessage(int count) {
    return 'Това ще комбинира $count разговора в един. Оригиналните разговори ще бъдат изтрити и не могат да бъдат възстановени.';
  }

  @override
  String get mergingInBackground => 'Обединяване във фонов режим. Това може да отнеме момент.';

  @override
  String get failedToStartMerge => 'Неуспешно стартиране на обединяване';

  @override
  String get askAnything => 'Попитайте каквото и да е';

  @override
  String get noMessagesYet => 'Все още няма съобщения!\nЗащо не започнете разговор?';

  @override
  String get deletingMessages => 'Изтриване на вашите съобщения от паметта на Omi…';

  @override
  String get messageCopied => '✨ Съобщението е копирано в клипборда';

  @override
  String get cannotReportOwnMessage => 'Не можете да докладвате собствените си съобщения.';

  @override
  String get reportMessage => 'Докладване на съобщение';

  @override
  String get reportMessageConfirm => 'Да докладвате ли това съобщение?';

  @override
  String get messageReported => 'Съобщението е докладвано успешно.';

  @override
  String get thankYouFeedback => 'Благодарим за обратната връзка!';

  @override
  String get clearChat => 'Изчисти чата';

  @override
  String get clearChatConfirm =>
      'Всички съобщения в този чат ще бъдат изтрити. Това действие не може да бъде отменено.';

  @override
  String get maxFilesLimit => 'Можете да качите само 4 файла наведнъж';

  @override
  String get chatWithOmi => 'Чат с Omi';

  @override
  String get apps => 'Приложения';

  @override
  String get noAppsFound => 'Не са намерени приложения';

  @override
  String get tryAdjustingSearch => 'Опитайте да коригирате търсенето или филтрите си';

  @override
  String get createYourOwnApp => 'Създайте свое приложение';

  @override
  String get searchApps => 'Търсене на приложения';

  @override
  String get myApps => 'Създадени от мен';

  @override
  String get installedApps => 'Инсталирани приложения';

  @override
  String get unableToFetchApps =>
      'Не могат да се заредят приложенията :(\n\nМоля, проверете интернет връзката си и опитайте отново.';

  @override
  String get aboutOmi => 'За Omi';

  @override
  String get privacyPolicy => 'Политика за поверителност';

  @override
  String get visitWebsite => 'Посетете уебсайта';

  @override
  String get helpOrInquiries => 'Помощ или запитвания?';

  @override
  String get joinCommunity => 'Присъединете се към общността!';

  @override
  String get deleteAccountTitle => 'Изтриване на акаунт';

  @override
  String get deleteAccountConfirm => 'Сигурни ли сте, че искате да изтриете акаунта си?';

  @override
  String get cannotBeUndone => 'Това не може да бъде отменено.';

  @override
  String get allDataErased => 'Вашите спомени и разговори ще бъдат изтрити.';

  @override
  String get appsDisconnected => 'Вашите приложения и интеграции ще бъдат прекъснати.';

  @override
  String get exportBeforeDelete =>
      'Можете да експортирате данните си преди да изтриете акаунта си, но след като бъде изтрит, не може да бъде възстановен.';

  @override
  String get deleteAccountCheckbox =>
      'Разбирам, че изтриването на акаунта ми е постоянно и всички данни, включително спомени и разговори, ще бъдат загубени и не могат да бъдат възстановени.';

  @override
  String get areYouSure => 'Сигурни ли сте?';

  @override
  String get deleteAccountFinal =>
      'Това действие е необратимо и ще изтрие завинаги вашия акаунт и всички свързани данни. Сигурни ли сте, че искате да продължите?';

  @override
  String get deleteNow => 'Изтрий сега';

  @override
  String get goBack => 'Назад';

  @override
  String get checkBoxToConfirm =>
      'Отметнете квадратчето, за да потвърдите, че разбирате, че изтриването на акаунта ви е постоянно и необратимо.';

  @override
  String get profile => 'Профил';

  @override
  String get name => 'Име';

  @override
  String get email => 'Имейл';

  @override
  String get customVocabulary => 'Персонализиран Речник';

  @override
  String get identifyingOthers => 'Идентифициране на Други';

  @override
  String get paymentMethods => 'Методи за Плащане';

  @override
  String get conversationDisplay => 'Показване на Разговори';

  @override
  String get dataPrivacy => 'Поверителност на Данните';

  @override
  String get userId => 'Потребителски ID';

  @override
  String get notSet => 'Не е зададено';

  @override
  String get userIdCopied => 'ID на потребителя е копиран в клипборда';

  @override
  String get systemDefault => 'По подразбиране на системата';

  @override
  String get planAndUsage => 'План и използване';

  @override
  String get offlineSync => 'Офлайн синхронизация';

  @override
  String get autoSync => 'Автоматична синхронизация';

  @override
  String get autoSyncDescription => 'Автоматично синхронизиране на офлайн записите при свързване на устройството ви';

  @override
  String get omiButtonActions => 'Действия на бутона Omi';

  @override
  String get deviceSettings => 'Настройки на устройството';

  @override
  String get integrations => 'Интеграции';

  @override
  String get suggestFeature => 'Предложете функция';

  @override
  String get helpCenter => 'Център за помощ';

  @override
  String get developerSettings => 'Настройки за разработчици';

  @override
  String get getOmiForMac => 'Вземете Omi за Mac';

  @override
  String get referralProgram => 'Програма за препоръки';

  @override
  String get signOut => 'Изход';

  @override
  String get appAndDeviceCopied => 'Детайлите за приложението и устройството са копирани';

  @override
  String get wrapped2025 => 'Обобщение 2025';

  @override
  String get yourPrivacyYourControl => 'Вашата поверителност, вашият контрол';

  @override
  String get learnMore => 'Научете повече…';

  @override
  String get dataProtectionLevel => 'Ниво на защита на данните';

  @override
  String get appAccess => 'Достъп до приложение';

  @override
  String get appAccessDesc =>
      'Следните приложения могат да имат достъп до вашите данни. Докоснете приложение, за да управлявате неговите разрешения.';

  @override
  String get noAppsExternalAccess => 'Няма инсталирани приложения с външен достъп до вашите данни.';

  @override
  String get deviceName => 'Име на устройство';

  @override
  String get deviceId => 'Идентификатор на устройството';

  @override
  String get firmware => 'Фърмуер';

  @override
  String get sdCardSync => 'Синхронизация на SD карта';

  @override
  String get hardwareRevision => 'Хардуерна ревизия';

  @override
  String get modelNumber => 'Номер на модела';

  @override
  String get manufacturer => 'Производител';

  @override
  String get doubleTap => 'Двойно докосване';

  @override
  String get ledBrightness => 'Яркост на LED';

  @override
  String get micGain => 'Усилване на микрофон';

  @override
  String get disconnect => 'Прекъсни';

  @override
  String get forgetDevice => 'Забрави устройство';

  @override
  String get chargingIssues => 'Проблеми със зареждането';

  @override
  String get disconnectDevice => 'Прекъсни връзката с устройството';

  @override
  String get unpairDevice => 'Разкачи устройството';

  @override
  String get unpairAndForget => 'Разедини и забрави устройство';

  @override
  String get deviceDisconnectedMessage => 'Вашият Omi беше прекъснат 😔';

  @override
  String get deviceUnpairedMessage =>
      'Устройството е разкачено. Отидете в Настройки > Bluetooth и забравете устройството, за да завършите разкачването.';

  @override
  String get unpairDialogTitle => 'Разедини устройство';

  @override
  String get unpairDialogMessage =>
      'Това ще разедини устройството, така че да може да бъде свързано с друг телефон. Ще трябва да отидете в Настройки > Bluetooth и да забравите устройството, за да завършите процеса.';

  @override
  String get deviceLastKnownLocation => 'Последно известно местоположение';

  @override
  String get deviceApproximateLocation => 'Приблизително последно местоположение';

  @override
  String deviceLastSeenWhen(String when) {
    return 'Последна връзка $when';
  }

  @override
  String get deviceLastSeenJustNow => 'Последна връзка точно сега';

  @override
  String deviceLocationSavedWhen(String when) {
    return 'Местоположението е запазено $when, преди връзката да прекъсне';
  }

  @override
  String get openInMaps => 'Отвори в Карти';

  @override
  String get deviceSaveLastLocation => 'Запази последното местоположение';

  @override
  String get deviceSaveLastLocationDesc =>
      'Разрешете достъп до местоположението, за да видите къде устройството ви ще прекъсне връзката следващия път.';

  @override
  String get deviceNotConnected => 'Устройството не е свързано';

  @override
  String get connectDeviceMessage =>
      'Свържете вашето Omi устройство за достъп\nдо настройките на устройството и персонализация';

  @override
  String get deviceInfoSection => 'Информация за устройството';

  @override
  String get customizationSection => 'Персонализация';

  @override
  String get hardwareSection => 'Хардуер';

  @override
  String get v2Undetected => 'Офлайн синхронизацията не е налична';

  @override
  String get v2UndetectedMessage =>
      'Офлайн синхронизацията изисква свързано Omi устройство с SD карта. Текущото ви устройство не я поддържа.';

  @override
  String get endConversation => 'Край на разговор';

  @override
  String get pauseResume => 'Пауза/Възобнови';

  @override
  String get starConversation => 'Отбележи разговор';

  @override
  String get doubleTapAction => 'Действие при двойно докосване';

  @override
  String get endAndProcess => 'Край и обработка на разговор';

  @override
  String get pauseResumeRecording => 'Пауза/Възобнови записването';

  @override
  String get starOngoing => 'Отбележи текущ разговор';

  @override
  String get off => 'Изкл';

  @override
  String get max => 'Макс';

  @override
  String get mute => 'Заглуши';

  @override
  String get quiet => 'Тихо';

  @override
  String get normal => 'Нормално';

  @override
  String get high => 'Високо';

  @override
  String get micGainDescMuted => 'Микрофонът е заглушен';

  @override
  String get micGainDescLow => 'Много тихо - за шумни среди';

  @override
  String get micGainDescModerate => 'Тихо - за умерен шум';

  @override
  String get micGainDescNeutral => 'Неутрално - балансирано записване';

  @override
  String get micGainDescSlightlyBoosted => 'Леко засилено - нормално използване';

  @override
  String get micGainDescBoosted => 'Засилено - за тихи среди';

  @override
  String get micGainDescHigh => 'Високо - за далечни или тихи гласове';

  @override
  String get micGainDescVeryHigh => 'Много високо - за много тихи източници';

  @override
  String get micGainDescMax => 'Максимално - използвайте с внимание';

  @override
  String get developerSettingsTitle => 'Настройки за разработчици';

  @override
  String get saving => 'Запазване…';

  @override
  String get beta => 'БЕТА';

  @override
  String get transcription => 'Транскрипция';

  @override
  String get conversationTimeout => 'Изчакване на разговор';

  @override
  String get conversationTimeoutConfig => 'Колко дълго Omi изчаква в тишина, преди да приключи разговор';

  @override
  String get importData => 'Импортирай данни';

  @override
  String get debugDiagnostics => 'Отстраняване на грешки и диагностика';

  @override
  String get endpointUrl => 'URL адрес на крайна точка';

  @override
  String get noApiKeys => 'Все още няма API ключове';

  @override
  String get createKeyToStart => 'Създайте ключ, за да започнете';

  @override
  String get createKey => 'Създай Ключ';

  @override
  String get docs => 'Документация';

  @override
  String get yourOmiInsights => 'Вашите Omi прозрения';

  @override
  String get today => 'Днес';

  @override
  String get thisMonth => 'Този месец';

  @override
  String get thisYear => 'Тази година';

  @override
  String get allTime => 'Цялото време';

  @override
  String get noActivityYet => 'Все още няма дейност';

  @override
  String get startConversationToSeeInsights =>
      'Започнете разговор с Omi,\nза да видите прозренията си за използване тук.';

  @override
  String get listening => 'Слушане';

  @override
  String get listeningSubtitle => 'Общо време, през което Omi активно е слушал.';

  @override
  String get understanding => 'Разбиране';

  @override
  String get providing => 'Предоставяне';

  @override
  String get providingSubtitle => 'Задачи и бележки, записани автоматично.';

  @override
  String get remembering => 'Запомняне';

  @override
  String get unlimitedPlan => 'Omi Pro';

  @override
  String get managePlan => 'Управлявай план';

  @override
  String cancelAtPeriodEnd(String date) {
    return 'Вашият план ще бъде анулиран на $date.';
  }

  @override
  String get basicPlan => 'Безплатен план';

  @override
  String usageLimitMessage(String used, int limit) {
    return '$used от $limit мин използвани';
  }

  @override
  String get upgrade => 'Надстрой';

  @override
  String get upgradeToUnlimited => 'Надграждане до Omi Pro';

  @override
  String basicPlanDesc(int limit) {
    return 'Вашият план включва $limit безплатни минути на месец. Надстройте за неограничен достъп.';
  }

  @override
  String get shareStatsMessage => 'Споделям моите Omi статистики! (omi.me - вашият винаги включен AI асистент)';

  @override
  String get sharePeriodToday => 'Днес Omi има:';

  @override
  String get sharePeriodMonth => 'Този месец Omi има:';

  @override
  String get sharePeriodYear => 'Тази година Omi има:';

  @override
  String get sharePeriodAllTime => 'Досега Omi има:';

  @override
  String shareStatsListened(String minutes) {
    return '🎧 Слушал $minutes минути';
  }

  @override
  String shareStatsWords(String words) {
    return '🧠 Разбрал $words думи';
  }

  @override
  String shareStatsInsights(String count) {
    return '✨ Предоставил $count прозрения';
  }

  @override
  String shareStatsMemories(String count) {
    return '📚 Запомнил $count спомена';
  }

  @override
  String get debugLogs => 'Регистрационни файлове за отстраняване на грешки';

  @override
  String get debugLogsAutoDelete => 'Автоматично се изтриват след 3 дни.';

  @override
  String get noLogFilesFound => 'Не са намерени лог файлове.';

  @override
  String get omiDebugLog => 'Omi дневник за отстраняване на грешки';

  @override
  String get logShared => 'Дневникът е споделен';

  @override
  String get selectLogFile => 'Изберете файл с дневник';

  @override
  String get shareLogs => 'Споделяне на регистрационни файлове';

  @override
  String get debugLogCleared => 'Дневникът за отстраняване на грешки е изчистен';

  @override
  String get exportStarted => 'Експортирането започна. Може да отнеме няколко секунди…';

  @override
  String get exportAllData => 'Експортирай всички данни';

  @override
  String get exportDataDesc => 'Експортирайте разговори в JSON файл';

  @override
  String get exportedConversations => 'Експортирани разговори от Omi';

  @override
  String get exportShared => 'Експортът е споделен';

  @override
  String get deleteKnowledgeGraphTitle => 'Изтриване на граф на знанията?';

  @override
  String get knowledgeGraphDeleted => 'Графът на знанията е изтрит';

  @override
  String deleteGraphFailed(String error) {
    return 'Неуспешно изтриване на граф: $error';
  }

  @override
  String get deleteKnowledgeGraph => 'Изтрий граф на знанията';

  @override
  String get mcp => 'MCP';

  @override
  String get mcpServer => 'MCP сървър';

  @override
  String get mcpServerDesc => 'Свържете AI асистенти с вашите данни';

  @override
  String get serverUrl => 'URL на сървър';

  @override
  String get urlCopied => 'URL адресът е копиран';

  @override
  String get apiKeyAuth => 'Удостоверяване с API ключ';

  @override
  String get header => 'Заглавка';

  @override
  String get authorizationBearer => 'Authorization: Bearer <key>';

  @override
  String get oauth => 'OAuth';

  @override
  String get clientId => 'ID на клиент';

  @override
  String get clientSecret => 'Тайна на клиент';

  @override
  String get useMcpApiKey => 'Използвайте вашия MCP API ключ';

  @override
  String get webhooks => 'Уеб куки';

  @override
  String get conversationEvents => 'Събития на разговори';

  @override
  String get newConversationCreated => 'Създаден нов разговор';

  @override
  String get realtimeTranscript => 'Транскрипт в реално време';

  @override
  String get transcriptReceived => 'Получен транскрипт';

  @override
  String get audioBytes => 'Аудио байтове';

  @override
  String get audioDataReceived => 'Получени аудио данни';

  @override
  String get intervalSeconds => 'Интервал (секунди)';

  @override
  String get daySummary => 'Дневно резюме';

  @override
  String get summaryGenerated => 'Генерирано резюме';

  @override
  String get claudeDesktop => 'Claude Desktop';

  @override
  String get copyConfig => 'Копирай конфигурация';

  @override
  String get configCopied => 'Конфигурацията е копирана в клипборда';

  @override
  String get listeningMins => 'Слушане (мин)';

  @override
  String get understandingWords => 'Разбиране (думи)';

  @override
  String get insights => 'Прозрения';

  @override
  String get memories => 'Спомени';

  @override
  String minsUsedThisMonth(String used, int limit) {
    return '$used от $limit мин използвани този месец';
  }

  @override
  String get visibility => 'Видимост';

  @override
  String get visibilitySubtitle => 'Контролирайте кои разговори се появяват във вашия списък';

  @override
  String get showShortConversations => 'Показвай кратки разговори';

  @override
  String get showShortConversationsDesc => 'Показвай разговори по-къси от прага';

  @override
  String get showDiscardedConversations => 'Показване на филтрираните разговори';

  @override
  String get showDiscardedConversationsDesc =>
      'Включване на филтрирани разговори и разговори с фонов шум на началния екран';

  @override
  String get shortConversationThreshold => 'Праг за кратък разговор';

  @override
  String get shortConversationThresholdSubtitle =>
      'Разговорите по-къси от това ще бъдат скрити, освен ако не са активирани по-горе';

  @override
  String get durationThreshold => 'Праг на продължителност';

  @override
  String get durationThresholdDesc => 'Скривай разговори по-къси от това';

  @override
  String minLabel(int count) {
    return '$count мин';
  }

  @override
  String get customVocabularyTitle => 'Персонализиран речник';

  @override
  String get addWords => 'Добавете думи';

  @override
  String get addWordsDesc => 'Имена, термини или необичайни думи';

  @override
  String get vocabularyHint => 'Omi, Callie, OpenAI';

  @override
  String get connect => 'Свързване';

  @override
  String get comingSoon => 'Скоро';

  @override
  String get integrationsFooter => 'Свържете вашите приложения, за да виждате данни и метрики в чата.';

  @override
  String get completeAuthInBrowser =>
      'Моля, завършете удостоверяването в браузъра си. След това се върнете в приложението.';

  @override
  String failedToStartAuth(String appName) {
    return 'Неуспешно стартиране на $appName удостоверяване';
  }

  @override
  String disconnectAppTitle(String appName) {
    return 'Прекъсни връзката с $appName?';
  }

  @override
  String disconnectAppMessage(String appName) {
    return 'Можете да свържете отново $appName по всяко време.';
  }

  @override
  String disconnectedFrom(String appName) {
    return 'Прекъсната връзка с $appName';
  }

  @override
  String get failedToDisconnect => 'Неуспешно прекъсване на връзката';

  @override
  String connectTo(String appName) {
    return 'Свържи се с $appName';
  }

  @override
  String authAccessMessage(String appName) {
    return 'Ще трябва да упълномощите Omi за достъп до вашите $appName данни. Това ще отвори браузъра ви за удостоверяване.';
  }

  @override
  String get continueAction => 'Продължи';

  @override
  String get languageTitle => 'Език';

  @override
  String get primaryLanguage => 'Основен език';

  @override
  String get automaticTranslation => 'Автоматичен превод';

  @override
  String get detectLanguages => 'Разпознавай 10+ езика';

  @override
  String get authorizeSavingRecordings => 'Разрешете запазване на записи';

  @override
  String get thanksForAuthorizing => 'Благодарим, че разрешихте!';

  @override
  String get needYourPermission => 'Нуждаем се от вашето разрешение';

  @override
  String get alreadyGavePermission =>
      'Вече сте ни дали разрешение да запазваме вашите записи. Ето напомняне защо го нуждаем:';

  @override
  String get wouldLikePermission => 'Бихме искали вашето разрешение да запазваме вашите гласови записи. Ето защо:';

  @override
  String get improveSpeechProfile => 'Подобрете вашия гласов профил';

  @override
  String get improveSpeechProfileDesc => 'Използваме записи, за да обучим и подобрим вашия личен гласов профил.';

  @override
  String get trainFamilyProfiles => 'Обучете профили за приятели и семейство';

  @override
  String get trainFamilyProfilesDesc =>
      'Вашите записи ни помагат да разпознаем и създадем профили за вашите приятели и семейство.';

  @override
  String get enhanceTranscriptAccuracy => 'Подобрете точността на транскрипта';

  @override
  String get legalNotice =>
      'Юридическо уведомление: Законността на записването и съхраняването на гласови данни може да варира в зависимост от вашето местоположение и как използвате тази функция. Вие сте отговорни за спазването на местните закони и разпоредби.';

  @override
  String get alreadyAuthorized => 'Вече разрешено';

  @override
  String get authorize => 'Разреши';

  @override
  String get revokeAuthorization => 'Оттегли разрешение';

  @override
  String get authorizationSuccessful => 'Разрешението е успешно!';

  @override
  String get failedToAuthorize => 'Неуспешно разрешаване. Моля, опитайте отново.';

  @override
  String get authorizationRevoked => 'Разрешението е оттеглено.';

  @override
  String get recordingsDeleted => 'Записите са изтрити.';

  @override
  String get failedToRevoke => 'Неуспешно оттегляне на разрешение. Моля, опитайте отново.';

  @override
  String get permissionRevokedTitle => 'Разрешението е оттеглено';

  @override
  String get permissionRevokedMessage => 'Искате ли да премахнем и всички ваши съществуващи записи?';

  @override
  String get yes => 'Да';

  @override
  String get editName => 'Редактирай име';

  @override
  String get howShouldOmiCallYou => 'Как Omi да ви нарича?';

  @override
  String get enterYourName => 'Въведете вашето име';

  @override
  String get nameCannotBeEmpty => 'Името не може да бъде празно';

  @override
  String get nameUpdatedSuccessfully => 'Името е актуализирано успешно!';

  @override
  String calendarReadSelectionHelp(String calendar) {
    return 'Четене на избраните календари. Новите събития използват $calendar.';
  }

  @override
  String get calendarSettings => 'Настройки на календар';

  @override
  String get calendarProviders => 'Доставчици на календар';

  @override
  String get macOsCalendar => 'macOS Календар';

  @override
  String get connectMacOsCalendar => 'Свържете вашия локален macOS календар';

  @override
  String get googleCalendar => 'Google Календар';

  @override
  String get syncGoogleAccount => 'Синхронизирай с вашия Google акаунт';

  @override
  String get showMeetingsMenuBar => 'Показвай предстоящи срещи в лентата с менюта';

  @override
  String get showMeetingsMenuBarDesc => 'Показвай следващата ви среща и време до нея в macOS лентата с менюта';

  @override
  String get showEventsNoParticipants => 'Показвай събития без участници';

  @override
  String get showEventsNoParticipantsDesc => 'Когато е активирано, показва събития без участници или видео връзка.';

  @override
  String get yourMeetings => 'Вашите срещи';

  @override
  String get refresh => 'Опресни';

  @override
  String get noUpcomingMeetings => 'Няма предстоящи срещи';

  @override
  String get checkingNextDays => 'Проверка на следващите 30 дни';

  @override
  String get tomorrow => 'Утре';

  @override
  String get googleCalendarComingSoon => 'Google Календар интеграция скоро!';

  @override
  String connectedAsUser(String userId) {
    return 'Свързан като потребител: $userId';
  }

  @override
  String get defaultWorkspace => 'Работно пространство по подразбиране';

  @override
  String get tasksCreatedInWorkspace => 'Задачите ще бъдат създадени в това работно пространство';

  @override
  String get defaultProjectOptional => 'Проект по подразбиране (Незадължително)';

  @override
  String get leaveUnselectedTasks => 'Оставете неизбрано, за да създавате задачи без проект';

  @override
  String get noProjectsInWorkspace => 'Няма намерени проекти в това работно пространство';

  @override
  String get conversationTimeoutDesc =>
      'Изберете колко дълго да се чака в тишина преди автоматично приключване на разговор:';

  @override
  String get timeout2Minutes => '2 минути';

  @override
  String get timeout2MinutesDesc => 'Приключи разговор след 2 минути тишина';

  @override
  String get timeout5Minutes => '5 минути';

  @override
  String get timeout5MinutesDesc => 'Приключи разговор след 5 минути тишина';

  @override
  String get timeout10Minutes => '10 минути';

  @override
  String get timeout10MinutesDesc => 'Приключи разговор след 10 минути тишина';

  @override
  String get timeout30Minutes => '30 минути';

  @override
  String get timeout30MinutesDesc => 'Приключи разговор след 30 минути тишина';

  @override
  String get timeout4Hours => '4 часа';

  @override
  String get timeout4HoursDesc => 'Приключи разговор след 4 часа тишина';

  @override
  String get conversationEndAfterHours => 'Разговорите сега ще приключват след 4 часа тишина';

  @override
  String conversationEndAfterMinutes(int minutes) {
    return 'Разговорите сега ще приключват след $minutes минута(и) тишина';
  }

  @override
  String get tellUsPrimaryLanguage => 'Кажете ни вашия основен език';

  @override
  String get languageForTranscription => 'Omi използва този език за транскрипция, резюмета и спомени.';

  @override
  String get singleLanguageModeInfo => 'Режимът с един език е активиран. Преводът е деактивиран за по-висока точност.';

  @override
  String get searchLanguageHint => 'Търсете език по име или код';

  @override
  String get noLanguagesFound => 'Няма намерени езици';

  @override
  String get skip => 'Пропусни';

  @override
  String languageSetTo(String language) {
    return 'Езикът е зададен на $language';
  }

  @override
  String get failedToSetLanguage => 'Неуспешно задаване на език';

  @override
  String appSettings(String appName) {
    return '$appName Настройки';
  }

  @override
  String disconnectFromApp(String appName) {
    return 'Прекъсни връзката с $appName?';
  }

  @override
  String disconnectFromAppDesc(String appName) {
    return 'Това ще премахне вашето $appName удостоверяване. Ще трябва да се свържете отново, за да го използвате.';
  }

  @override
  String connectedToApp(String appName) {
    return 'Свързан с $appName';
  }

  @override
  String get account => 'Акаунт';

  @override
  String actionItemsSyncedTo(String appName) {
    return 'Вашите задачи ще бъдат синхронизирани с вашия $appName акаунт';
  }

  @override
  String get defaultSpace => 'Пространство по подразбиране';

  @override
  String get selectSpaceInWorkspace => 'Изберете пространство във вашето работно пространство';

  @override
  String get noSpacesInWorkspace => 'Няма намерени пространства в това работно пространство';

  @override
  String get defaultList => 'Списък по подразбиране';

  @override
  String get tasksAddedToList => 'Задачите ще бъдат добавени в този списък';

  @override
  String get noListsInSpace => 'Няма намерени списъци в това пространство';

  @override
  String failedToLoadRepos(String error) {
    return 'Неуспешно зареждане на хранилища: $error';
  }

  @override
  String get defaultRepoSaved => 'Хранилището по подразбиране е запазено';

  @override
  String get failedToSaveDefaultRepo => 'Неуспешно запазване на хранилище по подразбиране';

  @override
  String get defaultRepository => 'Хранилище по подразбиране';

  @override
  String get selectDefaultRepoDesc =>
      'Изберете хранилище по подразбиране за създаване на проблеми. Все още можете да посочите различно хранилище при създаване на проблеми.';

  @override
  String get noReposFound => 'Не са намерени хранилища';

  @override
  String get private => 'Частен';

  @override
  String updatedDate(String date) {
    return 'Актуализиран $date';
  }

  @override
  String get yesterday => 'Вчера';

  @override
  String daysAgo(int count) {
    return 'преди $count дни';
  }

  @override
  String get oneWeekAgo => 'преди 1 седмица';

  @override
  String weeksAgo(int count) {
    return 'преди $count седмици';
  }

  @override
  String get oneMonthAgo => 'преди 1 месец';

  @override
  String monthsAgo(int count) {
    return 'преди $count месеца';
  }

  @override
  String get issuesCreatedInRepo => 'Проблемите ще бъдат създадени във вашето хранилище по подразбиране';

  @override
  String get taskIntegrations => 'Интеграции на задачи';

  @override
  String get configureSettings => 'Конфигурирай настройки';

  @override
  String get completeAuthBrowser =>
      'Моля, завършете удостоверяването в браузъра си. След това се върнете в приложението.';

  @override
  String failedToStartAppAuth(String appName) {
    return 'Неуспешно стартиране на $appName удостоверяване';
  }

  @override
  String connectToAppTitle(String appName) {
    return 'Свържи се с $appName';
  }

  @override
  String authorizeOmiForTasks(String appName) {
    return 'Ще трябва да упълномощите Omi за създаване на задачи в вашия $appName акаунт. Това ще отвори браузъра ви за удостоверяване.';
  }

  @override
  String get continueButton => 'Продължи';

  @override
  String appIntegration(String appName) {
    return '$appName Интеграция';
  }

  @override
  String integrationComingSoon(String appName) {
    return '$appName още не се поддържа.';
  }

  @override
  String get gotIt => 'Разбрах';

  @override
  String get tasksExportedOneApp => 'Задачите могат да бъдат експортирани в едно приложение наведнъж.';

  @override
  String get completeYourUpgrade => 'Завършете вашата надстройка';

  @override
  String get importConfiguration => 'Импортирай конфигурация';

  @override
  String get exportConfiguration => 'Експортирай конфигурация';

  @override
  String get bringYourOwn => 'Донесете свой собствен';

  @override
  String get payYourSttProvider => 'Безплатно в Omi. Плащате директно на вашия доставчик на транскрипция.';

  @override
  String get omiUnlimited => 'Omi Unlimited';

  @override
  String get hostRequired => 'Хостът е задължителен';

  @override
  String get validPortRequired => 'Валиден порт е задължителен';

  @override
  String get validWebsocketUrlRequired => 'Валиден WebSocket URL е задължителен (wss://)';

  @override
  String get apiUrlRequired => 'API URL е задължителен';

  @override
  String get apiKeyRequired => 'API ключ е задължителен';

  @override
  String get invalidJsonConfig => 'Невалидна JSON конфигурация';

  @override
  String errorSaving(String error) {
    return 'Грешка при запазване: $error';
  }

  @override
  String get configCopiedToClipboard => 'Конфигурацията е копирана в клипборда';

  @override
  String get pasteJsonConfig => 'Поставете вашата JSON конфигурация по-долу:';

  @override
  String get addApiKeyAfterImport => 'Ще трябва да добавите собствен API ключ след импортиране';

  @override
  String get paste => 'Постави';

  @override
  String get import => 'Импортирай';

  @override
  String get invalidProviderInConfig => 'Невалиден доставчик в конфигурацията';

  @override
  String importedConfig(String providerName) {
    return 'Импортирана $providerName конфигурация';
  }

  @override
  String invalidJson(String error) {
    return 'Невалиден JSON: $error';
  }

  @override
  String get provider => 'Доставчик';

  @override
  String get live => 'На живо';

  @override
  String get onDevice => 'На устройството';

  @override
  String get apiUrl => 'API URL';

  @override
  String get enterSttHttpEndpoint => 'Въведете вашата STT HTTP крайна точка';

  @override
  String get websocketUrl => 'WebSocket URL';

  @override
  String get enterLiveSttWebsocket => 'Въведете вашата STT WebSocket крайна точка на живо';

  @override
  String get apiKey => 'API ключ';

  @override
  String get enterApiKey => 'Въведете вашия API ключ';

  @override
  String get storedLocallyNeverShared =>
      'Ключът за API се съхранява на този телефон и се изпраща на вашия доставчик на транскрипция.';

  @override
  String get host => 'Хост';

  @override
  String get port => 'Порт';

  @override
  String get advanced => 'Разширени';

  @override
  String get configuration => 'Конфигурация';

  @override
  String get requestConfiguration => 'Конфигурация на заявка';

  @override
  String get responseSchema => 'Схема на отговор';

  @override
  String get modified => 'Модифициран';

  @override
  String get resetRequestConfig => 'Нулирай конфигурацията на заявката по подразбиране';

  @override
  String get logs => 'Дневници';

  @override
  String get logsCopied => 'Дневниците са копирани';

  @override
  String get noLogsYet => 'Още няма записи. Запишете нещо, за да видите заявките към вашия доставчик на транскрипция.';

  @override
  String deviceUsesCodec(String device, String reason) {
    return '$device записва във формат, който този доставчик не може да чете ($reason), затова ще се използва транскрипцията на Omi.';
  }

  @override
  String get omiTranscription => 'Omi транскрипция';

  @override
  String get instantSpeakerLabels => 'Моментални етикети на говорител';

  @override
  String get languageTranslation => 'Превод на 100+ езика';

  @override
  String get autoLanguageDetection => 'Автоматично разпознаване на език';

  @override
  String get saveChanges => 'Запази промените';

  @override
  String get resetToDefault => 'Нулиране до стандартно';

  @override
  String get viewTemplate => 'Виж шаблон';

  @override
  String get trySomethingLike => 'Опитайте нещо като…';

  @override
  String get tryIt => 'Опитай го';

  @override
  String get creatingPlan => 'Създаване на план';

  @override
  String get developingLogic => 'Разработване на логика';

  @override
  String get designingApp => 'Дизайниране на приложение';

  @override
  String get generatingIconStep => 'Генериране на икона';

  @override
  String get finalTouches => 'Финални щрихи';

  @override
  String get processing => 'Обработва се';

  @override
  String get features => 'Функции';

  @override
  String get creatingYourApp => 'Създаване на вашето приложение…';

  @override
  String get generatingIcon => 'Генериране на икона…';

  @override
  String get whatShouldWeMake => 'Какво да направим?';

  @override
  String get appName => 'App Name';

  @override
  String get description => 'Описание';

  @override
  String get publicLabel => 'Публично';

  @override
  String get privateLabel => 'Частно';

  @override
  String get free => 'Безплатно';

  @override
  String get perMonth => '/ Месец';

  @override
  String get tailoredConversationSummaries => 'Персонализирани резюмета на разговори';

  @override
  String get customChatbotPersonality => 'Персонализирана личност на чатбот';

  @override
  String get makePublic => 'Направи публична';

  @override
  String get anyoneCanDiscover => 'Всеки може да открие вашето приложение';

  @override
  String get onlyYouCanUse => 'Само вие можете да използвате това приложение';

  @override
  String get paidApp => 'Платено приложение';

  @override
  String get usersPayToUse => 'Потребителите плащат, за да използват вашето приложение';

  @override
  String get freeForEveryone => 'Безплатно за всички';

  @override
  String get perMonthLabel => '/ месец';

  @override
  String get creating => 'Създаване…';

  @override
  String get createApp => 'Създаване на приложение';

  @override
  String get searchingForDevices => 'Търсене на устройства';

  @override
  String devicesFoundNearby(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'устройства',
      one: 'устройство',
    );
    return '$count $_temp0 наблизо';
  }

  @override
  String get pairingSuccessful => 'Свързани сте!';

  @override
  String errorConnectingAppleWatch(String error) {
    return 'Грешка при свързване с Apple Watch: $error';
  }

  @override
  String get dontShowAgain => 'Не показвай отново';

  @override
  String get iUnderstand => 'Разбирам';

  @override
  String get enableBluetooth => 'Активирай Bluetooth';

  @override
  String get bluetoothNeeded =>
      'Omi се нуждае от Bluetooth, за да се свърже с вашето носимо устройство. Моля, активирайте Bluetooth и опитайте отново.';

  @override
  String get contactSupport => 'Свържете се с поддръжката?';

  @override
  String get connectLater => 'Свържи по-късно';

  @override
  String get grantPermissions => 'Предоставяне на разрешения';

  @override
  String get backgroundActivity => 'Фонова активност';

  @override
  String get backgroundActivityDesc =>
      'Omi може да продължи да записва, когато екранът ви е изключен или използвате друго приложение.';

  @override
  String get locationAccess => 'Достъп до местоположение';

  @override
  String get locationAccessDesc => 'За да може Omi да отбелязва къде са се провели разговорите ви.';

  @override
  String get notifications => 'Известия';

  @override
  String get notificationsDesc =>
      'За да може Omi да ви изпраща обобщения на разговори, напомняния за задачи и отговори от приложенията ви.';

  @override
  String get locationServiceDisabled => 'Услугата за местоположение е деактивирана';

  @override
  String get locationServiceDisabledDesc =>
      'Услугите за местоположение са изключени на това устройство. Включете ги в Настройки.';

  @override
  String get backgroundLocationDenied => 'Отказан достъп до фоново местоположение';

  @override
  String get backgroundLocationDeniedDesc =>
      'Моля, отидете в настройките на устройството и задайте разрешението за местоположение на \"Винаги разрешавай\"';

  @override
  String get lovingOmi => 'Обичате ли Omi?';

  @override
  String get maybeLater => 'Може би по-късно';

  @override
  String get speechProfileIntro => 'Omi трябва да научи вашите цели и глас. Ще можете да го промените по-късно.';

  @override
  String get getStarted => 'Започнете';

  @override
  String get allDone => 'Готово!';

  @override
  String get skipThisQuestion => 'Пропусни този въпрос';

  @override
  String get skipForNow => 'Пропусни засега';

  @override
  String get connectionError => 'Грешка в връзката';

  @override
  String get connectionErrorDesc =>
      'Неуспешна връзка със сървъра. Моля, проверете интернет връзката си и опитайте отново.';

  @override
  String get invalidRecordingMultipleSpeakers => 'Открит е невалиден запис';

  @override
  String get multipleSpeakersDesc =>
      'Изглежда има множество говорители в записа. Моля, уверете се, че сте на тихо място и опитайте отново.';

  @override
  String get discardedOnlyRecording => 'That recording was too short or empty to keep.';

  @override
  String get tooShortDesc => 'Не е открита достатъчно реч. Моля, говорете повече и опитайте отново.';

  @override
  String get invalidRecordingDesc => 'Моля, уверете се, че говорите поне 5 секунди и не повече от 90.';

  @override
  String get areYouThere => 'Там ли сте?';

  @override
  String get noSpeechDesc =>
      'Не можахме да открием реч. Моля, уверете се, че говорите поне 10 секунди и не повече от 3 минути.';

  @override
  String get connectionLost => 'Връзката е изгубена';

  @override
  String get connectionLostDesc => 'Връзката беше прекъсната. Моля, проверете интернет връзката си и опитайте отново.';

  @override
  String get tryAgain => 'Опитай отново';

  @override
  String get connectOmiOmiGlass => 'Свържи Omi / OmiGlass';

  @override
  String get continueWithoutDevice => 'Продължи без устройство';

  @override
  String get permissionsRequired => 'Необходими разрешения';

  @override
  String get permissionsRequiredDesc =>
      'Това приложение се нуждае от разрешения за Bluetooth и местоположение, за да функционира правилно. Моля, активирайте ги в настройките.';

  @override
  String get openSettings => 'Отвори настройки';

  @override
  String get whatsYourName => 'Как се казвате?';

  @override
  String get speakTranscribeSummarize => 'Вие говорите. Omi води бележките.';

  @override
  String get signInWithApple => 'Влезте с Apple';

  @override
  String get signInWithGoogle => 'Влезте с Google';

  @override
  String get byContinuingAgree => 'Като продължавате, вие се съгласявате с нашата ';

  @override
  String get termsOfUse => 'Условия за ползване';

  @override
  String get omiYourAiCompanion => 'Omi – Вашият AI спътник';

  @override
  String get captureEveryMoment => 'Omi записва вашите разговори и пише вместо вас\nрезюмето и задачите.';

  @override
  String get appleWatchSetup => 'Настройка на Apple Watch';

  @override
  String get permissionRequestedExclaim => 'Обратно към вашия Apple Watch';

  @override
  String get microphonePermission => 'Позволете на Omi да ви слуша';

  @override
  String get permissionGrantedNow => 'Отворете Omi на вашия Apple Watch, след което докоснете Продължи тук.';

  @override
  String get needMicrophonePermission =>
      'Omi се нуждае от достъп до микрофона, за да записва разговори. Докоснете Продължи, след което изберете дали да разрешите достъпа на вашия iPhone. Ако Omi се затвори на часовника ви, отворете го отново.';

  @override
  String get grantPermissionButton => 'Продължи';

  @override
  String get needHelp => 'Нужда от помощ?';

  @override
  String get troubleshootingSteps =>
      'Инсталирайте и отворете Omi на часовника си. Разрешете достъп до микрофона, ако искате да записвате. Ако приложението се затвори, отворете го отново. След това докоснете Продължи на вашия iPhone.';

  @override
  String get recordingStartedSuccessfully => 'Записването започна успешно!';

  @override
  String get permissionNotGrantedYet =>
      'Omi все още се нуждае от достъп до микрофона. Проверете настройките си, след което отворете Omi отново на часовника.';

  @override
  String get errorRequestingPermission => 'Не успяхме да поискаме достъп до микрофона. Опитайте отново.';

  @override
  String get errorStartingRecording => 'Не успяхме да проверим връзката с вашия Apple Watch. Опитайте отново.';

  @override
  String get selectPrimaryLanguage => 'Изберете вашия основен език';

  @override
  String get languageBenefits => 'Omi ще записва какво казвате и ще създава резюмета и спомени на този език.';

  @override
  String get whatsYourPrimaryLanguage => 'Кой е вашият основен език?';

  @override
  String get selectYourLanguage => 'Изберете вашия език';

  @override
  String get actionItemsTitle => 'Задачи';

  @override
  String get actionItemsDescription => 'Докоснете за редактиране • Натиснете дълго за избор • Плъзнете за действия';

  @override
  String get tabToDo => 'За изпълнение';

  @override
  String get tabDone => 'Готово';

  @override
  String get tabOld => 'Стари';

  @override
  String get emptyTodoMessage => '🎉 Всичко е актуално!\nНяма чакащи задачи';

  @override
  String get emptyDoneMessage => 'Все още няма завършени елементи';

  @override
  String get emptyOldMessage => '✅ Няма стари задачи';

  @override
  String get noItems => 'Няма елементи';

  @override
  String get actionItemMarkedIncomplete => 'Задачата е маркирана като незавършена';

  @override
  String get actionItemCompleted => 'Задачата е завършена';

  @override
  String get deleteActionItemTitle => 'Изтрий задача';

  @override
  String get deleteActionItemMessage => 'Да изтриете ли тази задача?';

  @override
  String get deleteSelectedItemsTitle => 'Изтриване на избраните елементи';

  @override
  String deleteSelectedItemsMessage(int count, String s) {
    return 'Да изтриете ли $count избрани задачи$s?';
  }

  @override
  String actionItemDeletedResult(String description) {
    return 'Задачата \"$description\" е изтрита';
  }

  @override
  String itemsDeletedResult(int count, String s) {
    return '$count задача(и)$s изтрити';
  }

  @override
  String get failedToDeleteItem => 'Неуспешно изтриване на задача';

  @override
  String get failedToDeleteItems => 'Неуспешно изтриване на елементи';

  @override
  String get failedToDeleteSomeItems => 'Неуспешно изтриване на някои елементи';

  @override
  String get welcomeActionItemsTitle => 'Готови за задачи';

  @override
  String get welcomeActionItemsDescription =>
      'Вашият AI автоматично ще извлича задачи от вашите разговори. Те ще се появят тук, когато бъдат създадени.';

  @override
  String get autoExtractionFeature => 'Автоматично извлечени от разговори';

  @override
  String get editSwipeFeature => 'Докоснете за редактиране, плъзнете за завършване или изтриване';

  @override
  String itemsSelected(int count) {
    return '$count избрани';
  }

  @override
  String get selectAll => 'Избери всички';

  @override
  String get deleteSelected => 'Изтрий избраните';

  @override
  String get searchMemories => 'Търсене на спомени';

  @override
  String get memoryDeleted => 'Споменът е изтрит';

  @override
  String get memoryHistoryPartial =>
      'Част от историята на спомените не е налична. Показва се получената досега история.';

  @override
  String get memoryHistory => 'История';

  @override
  String get recordingWithYourPhone => 'Записва с телефона ви';

  @override
  String get wrapUp => 'Приключи';

  @override
  String get recordingDiscarded => 'Записът е отхвърлен';

  @override
  String get undo => 'Отмени';

  @override
  String get noMemoriesYet => 'Все още няма спомени';

  @override
  String get noAutoMemories => 'Все още няма автоматично извлечени спомени';

  @override
  String get noManualMemories => 'Все още няма ръчно добавени спомени';

  @override
  String get noMemoriesInCategories => 'Няма спомени в тези категории';

  @override
  String get noMemoriesFound => 'Не са намерени спомени';

  @override
  String get addFirstMemory => 'Добавете вашия първи спомен';

  @override
  String get clearMemoryTitle => 'Изчистване на паметта на Omi';

  @override
  String get clearMemoryMessage => 'Всички ваши спомени ще бъдат изтрити. Това действие не може да бъде отменено.';

  @override
  String get clearMemoryButton => 'Изчисти паметта';

  @override
  String get memoryClearedSuccess => 'Паметта на Omi за вас е изчистена';

  @override
  String get noMemoriesToDelete => 'Няма спомени за изтриване';

  @override
  String get createMemoryTooltip => 'Създай нов спомен';

  @override
  String get createActionItemTooltip => 'Създай нова задача';

  @override
  String get memoryManagement => 'Управление на спомените';

  @override
  String get filterMemories => 'Филтриране на спомени';

  @override
  String totalMemoriesCount(int count) {
    return 'Имате общо $count спомена';
  }

  @override
  String get publicMemories => 'Публични спомени';

  @override
  String get privateMemories => 'Частни спомени';

  @override
  String get makeAllPrivate => 'Направи всички спомени частни';

  @override
  String get makeAllPublic => 'Направи всички спомени публични';

  @override
  String get deleteAllMemories => 'Изтрий всички спомени';

  @override
  String get allMemoriesPrivateResult => 'Всички спомени сега са частни';

  @override
  String get allMemoriesPublicResult => 'Всички спомени сега са публични';

  @override
  String get newMemory => '✨ Нов спомен';

  @override
  String get editMemory => '✏️ Редактирай спомен';

  @override
  String get pinAsBaseline => 'Закачване като базово';

  @override
  String get unpinAsBaseline => 'Откачване от базово';

  @override
  String get baselineMemory => 'Базова памет';

  @override
  String get memoryContentHint => 'Предпочитам срещи сутрин.';

  @override
  String get failedToSaveMemory => 'Неуспешно запазване. Моля, проверете връзката си.';

  @override
  String get saveMemory => 'Запази спомен';

  @override
  String get retry => 'Опитай отново';

  @override
  String get createActionItem => 'Създаване на задача';

  @override
  String get editActionItem => 'Редактиране на задача';

  @override
  String get actionItemDescriptionHint => 'Какво трябва да се направи?';

  @override
  String get actionItemDescriptionEmpty => 'Описанието на задачата не може да бъде празно.';

  @override
  String get actionItemUpdated => 'Задачата е актуализирана';

  @override
  String get failedToUpdateActionItem => 'Неуспешна актуализация на задачата';

  @override
  String get actionItemCreated => 'Задачата е създадена';

  @override
  String get failedToCreateActionItem => 'Неуспешно създаване на задача';

  @override
  String get dueDate => 'Краен срок';

  @override
  String get time => 'Час';

  @override
  String get addDueDate => 'Добави краен срок';

  @override
  String get pressDoneToSave => 'Натиснете готово за запазване';

  @override
  String get pressDoneToCreate => 'Натиснете готово за създаване';

  @override
  String get filterAll => 'Всички';

  @override
  String get filterSystem => 'За вас';

  @override
  String get filterInteresting => 'Прозрения';

  @override
  String get filterManual => 'Ръчно';

  @override
  String get completed => 'Завършено';

  @override
  String get markComplete => 'Маркирай като завършено';

  @override
  String get actionItemDeleted => 'Задачата е изтрита';

  @override
  String get failedToDeleteActionItem => 'Неуспешно изтриване на задачата';

  @override
  String get deleteActionItemConfirmTitle => 'Изтриване на задача';

  @override
  String get deleteActionItemConfirmMessage => 'Да изтриете ли тази задача?';

  @override
  String get appLanguage => 'Език на приложението';

  @override
  String get appInterfaceSectionTitle => 'Интерфейс на приложението';

  @override
  String get speechTranscriptionSectionTitle => 'Реч и транскрипция';

  @override
  String get languageSettingsHelperText =>
      'Езикът на приложението променя менютата и бутоните. Основният език влияе на начина, по който се транскрибират вашите записи.';

  @override
  String get translationNotice => 'Известие за превод';

  @override
  String get translationNoticeMessage =>
      'Omi превежда разговори на вашия основен език. Актуализирайте го по всяко време в Настройки → Профили.';

  @override
  String get pleaseCheckInternetConnection => 'Моля, проверете интернет връзката си и опитайте отново';

  @override
  String get pleaseSelectReason => 'Моля, изберете причина';

  @override
  String get tellUsMoreWhatWentWrong => 'Разкажете ни повече за това, което се обърка…';

  @override
  String get selectText => 'Избор на текст';

  @override
  String maximumGoalsAllowed(int count) {
    return 'Максимум $count цели са позволени';
  }

  @override
  String get conversationCannotBeMerged => 'Този разговор не може да бъде обединен (заключен или вече се обединява)';

  @override
  String get pleaseEnterFolderName => 'Моля, въведете име на папка';

  @override
  String get failedToCreateFolder => 'Неуспешно създаване на папка';

  @override
  String get failedToUpdateFolder => 'Неуспешно актуализиране на папка';

  @override
  String get folderName => 'Име на папка';

  @override
  String get descriptionOptional => 'Описание (незадължително)';

  @override
  String get failedToDeleteFolder => 'Неуспешно изтриване на папка';

  @override
  String get editFolder => 'Редактиране на папка';

  @override
  String get deleteFolder => 'Изтриване на папка';

  @override
  String get transcriptCopiedToClipboard => 'Преписът е копиран в клипборда';

  @override
  String get summaryCopiedToClipboard => 'Резюмето е копирано в клипборда';

  @override
  String get conversationUrlCouldNotBeShared => 'URL на разговора не може да бъде споделен.';

  @override
  String get urlCopiedToClipboard => 'URL адресът е копиран в клипборда';

  @override
  String get exportTranscript => 'Експортиране на препис';

  @override
  String get exportSummary => 'Експортиране на резюме';

  @override
  String get exportButton => 'Експортиране';

  @override
  String get actionItemsCopiedToClipboard => 'Задачите са копирани в клипборда';

  @override
  String get summarize => 'Резюмиране';

  @override
  String get generateSummary => 'Генерирай обобщение';

  @override
  String get conversationNotFoundOrDeleted => 'Разговорът не е намерен или е изтрит';

  @override
  String get deleteMemory => 'Изтрий спомен';

  @override
  String get thisActionCannotBeUndone => 'Това действие не може да бъде отменено.';

  @override
  String memoriesCount(int count) {
    return '$count спомени';
  }

  @override
  String get noMemoriesInCategory => 'Все още няма спомени в тази категория';

  @override
  String get addYourFirstMemory => 'Добавете първия си спомен';

  @override
  String get firmwareDisconnectUsb => 'Изключете USB';

  @override
  String get firmwareUsbWarning => 'USB връзката по време на актуализации може да повреди устройството ви.';

  @override
  String get firmwareBatteryRequirement => 'Батерия над 30%';

  @override
  String get firmwareEnsureBattery => 'Уверете се, че устройството ви има 30% батерия.';

  @override
  String get firmwareStableConnection => 'Стабилна връзка';

  @override
  String get firmwareConnectWifi => 'Свържете се към WiFi или мобилна мрежа.';

  @override
  String failedToStartUpdate(String error) {
    return 'Неуспешно стартиране на актуализация: $error';
  }

  @override
  String get beforeUpdateMakeSure => 'Преди актуализация, уверете се:';

  @override
  String get confirmed => 'Потвърдено!';

  @override
  String get release => 'Пуснете';

  @override
  String get slideToUpdate => 'Плъзнете за актуализация';

  @override
  String copiedToClipboard(String title) {
    return '$title копирано в клипборда';
  }

  @override
  String get batteryLevel => 'Ниво на батерията';

  @override
  String get charging => 'Зареждане';

  @override
  String get productUpdate => 'Актуализация на продукта';

  @override
  String get offline => 'Офлайн';

  @override
  String get available => 'Наличен';

  @override
  String get unpairDeviceDialogTitle => 'Разкачи устройството';

  @override
  String get unpairDeviceDialogMessage =>
      'Това ще разкачи устройството, за да може да бъде свързано с друг телефон. Ще трябва да отидете в Настройки > Bluetooth и да забравите устройството, за да завършите процеса.';

  @override
  String get unpair => 'Разкачи';

  @override
  String get unpairAndForgetDevice => 'Разкачи и забрави устройството';

  @override
  String get unknownDevice => 'Неизвестно';

  @override
  String get unknown => 'Неизвестно';

  @override
  String get productName => 'Име на продукта';

  @override
  String get serialNumber => 'Сериен номер';

  @override
  String get connected => 'Свързано';

  @override
  String get privacyPolicyTitle => 'Политика за поверителност';

  @override
  String get omiSttProvider => 'Omi';

  @override
  String labelCopied(String label) {
    return '$label копирано';
  }

  @override
  String get noApiKeysYet => 'Все още няма API ключове. Създайте един за интеграция с приложението си.';

  @override
  String get createKeyToGetStarted => 'Създайте ключ, за да започнете';

  @override
  String get setWhenConversationsAutoEnd => 'Колко дълго Omi изчаква в тишина, преди да приключи разговор';

  @override
  String get importDataFromOtherSources => 'Импортиране на данни от други източници';

  @override
  String get debugAndDiagnostics => 'Отстраняване на грешки и диагностика';

  @override
  String get autoDeletesAfter3Days => 'Автоматично изтриване след 3 дни';

  @override
  String get helpsDiagnoseIssues => 'Помага при диагностицирането на проблеми';

  @override
  String get exportStartedMessage => 'Експортирането започна. Това може да отнеме няколко секунди…';

  @override
  String get exportConversationsToJson => 'Експортиране на разговори в JSON файл';

  @override
  String get knowledgeGraphDeletedSuccess => 'Графът на знанията е изтрит успешно';

  @override
  String failedToDeleteGraph(String error) {
    return 'Неуспешно изтриване на графа: $error';
  }

  @override
  String get connectAiAssistantsToData => 'Свържете AI асистенти с вашите данни';

  @override
  String get realTimeTranscript => 'Транскрипция в реално време';

  @override
  String get experimental => 'Експериментални';

  @override
  String get transcriptionDiagnostics => 'Диагностика на транскрипция';

  @override
  String get detailedDiagnosticMessages => 'Подробни диагностични съобщения';

  @override
  String get followUpQuestions => 'Последващи въпроси';

  @override
  String get suggestQuestionsAfterConversations => 'Предложете въпроси след разговори';

  @override
  String get goalTracker => 'Проследяване на цели';

  @override
  String get trackPersonalGoalsOnHomepage => 'Проследявайте личните си цели на началната страница';

  @override
  String get actionItemDescriptionCannotBeEmpty => 'Описанието на задачата не може да бъде празно';

  @override
  String get saved => 'Запазено';

  @override
  String get overdue => 'Просрочено';

  @override
  String get failedToUpdateDueDate => 'Неуспешно актуализиране на крайния срок';

  @override
  String get markIncomplete => 'Маркирай като незавършено';

  @override
  String get editDueDate => 'Редактирай краен срок';

  @override
  String get setDueDate => 'Задай краен срок';

  @override
  String get clearDueDate => 'Изчисти краен срок';

  @override
  String get failedToClearDueDate => 'Неуспешно изчистване на крайния срок';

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
  String get sundayAbbr => 'Нд';

  @override
  String get howDoesItWork => 'Как работи?';

  @override
  String get sdCardSyncDescription => 'SD Card Sync ще импортира вашите спомени от SD картата в приложението';

  @override
  String get checksForAudioFiles => 'Проверява за аудио файлове на SD картата';

  @override
  String get omiSyncsAudioFiles => 'Omi след това синхронизира аудио файловете със сървъра';

  @override
  String get serverProcessesAudio => 'Сървърът обработва аудио файловете и създава спомени';

  @override
  String get youreAllSet => 'Готови сте!';

  @override
  String get startUsingOmi => 'Започнете да използвате Omi';

  @override
  String get back => 'Назад';

  @override
  String get keyboardShortcuts => 'Клавишни Комбинации';

  @override
  String get toggleControlBar => 'Превключване на контролната лента';

  @override
  String get pressKeys => 'Натиснете клавиши…';

  @override
  String get cmdRequired => '⌘ е задължителен';

  @override
  String get invalidKey => 'Невалиден клавиш';

  @override
  String get space => 'Интервал';

  @override
  String get search => 'Търсене';

  @override
  String get searchPlaceholder => 'Търсене';

  @override
  String get untitledConversation => 'Разговор без заглавие';

  @override
  String countRemaining(String count) {
    return '$count оставащи';
  }

  @override
  String get addGoal => 'Добави цел';

  @override
  String get editGoal => 'Редактиране на цел';

  @override
  String get icon => 'Икона';

  @override
  String get goalTitle => 'Заглавие на целта';

  @override
  String get current => 'Текущо';

  @override
  String get target => 'Цел';

  @override
  String get saveGoal => 'Запази';

  @override
  String get goals => 'Цели';

  @override
  String get tapToAddGoal => 'Докоснете, за да добавите цел';

  @override
  String welcomeBack(String name) {
    return 'Добре дошъл обратно, $name';
  }

  @override
  String get yourConversations => 'Вашите разговори';

  @override
  String get reviewAndManageConversations => 'Прегледайте и управлявайте записаните си разговори';

  @override
  String get useMobileAppToCapture => 'Използвайте мобилното приложение за записване на аудио';

  @override
  String get showAll => 'Покажи всички →';

  @override
  String get noTasksForToday => 'Няма задачи за днес.\nПопитайте Omi за повече задачи или създайте ръчно.';

  @override
  String get dailyScore => 'ДНЕВЕН РЕЗУЛТАТ';

  @override
  String get searchResults => 'Резултати от търсенето';

  @override
  String get actionItems => 'Задачи';

  @override
  String get tasksToday => 'Днес';

  @override
  String get tasksTomorrow => 'Утре';

  @override
  String get tasksNoDeadline => 'Без краен срок';

  @override
  String get tasksLater => 'По-късно';

  @override
  String get loadingTasks => 'Зареждане на задачи…';

  @override
  String get tasks => 'Задачи';

  @override
  String get swipeTasksToIndent => 'Плъзнете задачи за отстъп, преместете между категории';

  @override
  String get create => 'Създаване';

  @override
  String get noTasksYet => 'Все още няма задачи';

  @override
  String get tasksFromConversationsWillAppear =>
      'Задачите от вашите разговори ще се показват тук.\nЩракнете върху Създаване, за да добавите една ръчно.';

  @override
  String get monthJan => 'Ян';

  @override
  String get monthFeb => 'Фев';

  @override
  String get monthMar => 'Март';

  @override
  String get monthApr => 'Апр';

  @override
  String get monthMay => 'Май';

  @override
  String get monthJun => 'Юни';

  @override
  String get monthJul => 'Юли';

  @override
  String get monthAug => 'Авг';

  @override
  String get monthSep => 'Сеп';

  @override
  String get monthOct => 'Окт';

  @override
  String get monthNov => 'Ное';

  @override
  String get monthDec => 'Дек';

  @override
  String get timePM => 'сл.об.';

  @override
  String get timeAM => 'пр.об.';

  @override
  String get actionItemUpdatedSuccessfully => 'Задачата е актуализирана успешно';

  @override
  String get actionItemCreatedSuccessfully => 'Задачата е създадена успешно';

  @override
  String get actionItemDeletedSuccessfully => 'Задачата е изтрита успешно';

  @override
  String get deleteActionItem => 'Изтриване на задача';

  @override
  String get deleteActionItemConfirmation => 'Да изтриете ли тази задача? Това действие не може да бъде отменено.';

  @override
  String get enterActionItemDescription => 'Въведете описание на задачата';

  @override
  String get markAsCompleted => 'Маркирай като завършена';

  @override
  String get setDueDateAndTime => 'Задай краен срок и час';

  @override
  String get reloadingApps => 'Презареждане на приложения…';

  @override
  String get loadingApps => 'Зареждане на приложения…';

  @override
  String get browseInstallCreateApps => 'Разглеждане, инсталиране и създаване на приложения';

  @override
  String get all => 'Всички';

  @override
  String get open => 'Отваряне';

  @override
  String get install => 'Инсталиране';

  @override
  String get noAppsAvailable => 'Няма налични приложения';

  @override
  String get unableToLoadApps => 'Неуспешно зареждане на приложения';

  @override
  String get tryAdjustingSearchTermsOrFilters => 'Опитайте да промените термините за търсене или филтрите';

  @override
  String get checkBackLaterForNewApps => 'Проверете отново по-късно за нови приложения';

  @override
  String get pleaseCheckInternetConnectionAndTryAgain => 'Моля, проверете интернет връзката си и опитайте отново';

  @override
  String get createNewApp => 'Създаване на ново приложение';

  @override
  String get buildSubmitCustomOmiApp => 'Създайте и изпратете вашето персонализирано Omi приложение';

  @override
  String get submittingYourApp => 'Изпращане на вашето приложение…';

  @override
  String get preparingFormForYou => 'Подготвяне на формуляра за вас…';

  @override
  String get appDetails => 'Детайли за приложението';

  @override
  String get paymentDetails => 'Детайли за плащането';

  @override
  String get previewAndScreenshots => 'Преглед и екранни снимки';

  @override
  String get appCapabilities => 'Възможности на приложението';

  @override
  String get aiPrompts => 'AI подсказки';

  @override
  String get chatPrompt => 'Подсказка за чат';

  @override
  String get chatPromptPlaceholder =>
      'Вие сте страхотно приложение, вашата задача е да отговаряте на потребителските запитвания и да ги карате да се чувстват добре…';

  @override
  String get conversationPrompt => 'Подканване за разговор';

  @override
  String get conversationPromptPlaceholder =>
      'Вие сте страхотно приложение, ще ви бъде даден транскрипт и резюме на разговор…';

  @override
  String get notificationScopes => 'Обхват на известията';

  @override
  String get appPrivacyAndTerms => 'Поверителност и условия на приложението';

  @override
  String get makeMyAppPublic => 'Направи приложението ми публично';

  @override
  String get submitAppTermsAgreement =>
      'С изпращането на това приложение приемам Условията за ползване и Политиката за поверителност на Omi AI';

  @override
  String get submitApp => 'Изпрати приложението';

  @override
  String get needHelpGettingStarted => 'Нуждаете се от помощ за започване?';

  @override
  String get clickHereForAppBuildingGuides => 'Кликнете тук за ръководства за създаване на приложения и документация';

  @override
  String get submitAppQuestion => 'Изпрати приложението?';

  @override
  String get submitAppPublicDescription =>
      'Вашето приложение ще бъде прегледано и направено публично. Можете да започнете да го използвате веднага, дори по време на прегледа!';

  @override
  String get submitAppPrivateDescription =>
      'Вашето приложение ще бъде прегледано и направено достъпно за вас лично. Можете да започнете да го използвате веднага, дори по време на прегледа!';

  @override
  String get startEarning => 'Започнете да печелите! 💰';

  @override
  String get connectStripeOrPayPal => 'Свържете Stripe или PayPal, за да получавате плащания за вашето приложение.';

  @override
  String get connectNow => 'Свържи сега';

  @override
  String get installsCount => 'Инсталации';

  @override
  String get uninstallApp => 'Деинсталиране на приложението';

  @override
  String get subscribe => 'Абониране';

  @override
  String get dataAccessNotice => 'Уведомление за достъп до данни';

  @override
  String get dataAccessWarning =>
      'Това приложение ще има достъп до вашите данни. Omi AI не носи отговорност за това как вашите данни се използват, модифицират или изтриват от това приложение';

  @override
  String get installApp => 'Инсталиране на приложението';

  @override
  String get betaTesterNotice =>
      'Вие сте бета тестер за това приложение. То все още не е публично. Ще стане публично след одобрение.';

  @override
  String get appUnderReviewOwner =>
      'Вашето приложение е в процес на преглед и е видимо само за вас. Ще стане публично след одобрение.';

  @override
  String get appRejectedNotice =>
      'Вашето приложение е отхвърлено. Моля, актуализирайте детайлите на приложението и го подайте отново за преглед.';

  @override
  String get setupSteps => 'Стъпки за настройка';

  @override
  String get setupInstructions => 'Инструкции за настройка';

  @override
  String get integrationInstructions => 'Инструкции за интеграция';

  @override
  String get preview => 'Преглед';

  @override
  String get aboutTheApp => 'За приложението';

  @override
  String get chatPersonality => 'Личност на чата';

  @override
  String get ratingsAndReviews => 'Рейтинги и отзиви';

  @override
  String get noRatings => 'няма оценки';

  @override
  String ratingsCount(String count) {
    return '$count+ оценки';
  }

  @override
  String get errorActivatingApp => 'Грешка при активиране на приложението';

  @override
  String get integrationSetupRequired => 'Ако това е интеграционно приложение, уверете се, че настройката е завършена.';

  @override
  String get installed => 'Инсталирано';

  @override
  String get appIdLabel => 'ID на приложението';

  @override
  String get appNameLabel => 'Име на приложението';

  @override
  String get appNamePlaceholder => 'Моето страхотно приложение';

  @override
  String get pleaseEnterAppName => 'Моля, въведете име на приложението';

  @override
  String get categoryLabel => 'Категория';

  @override
  String get selectCategory => 'Изберете категория';

  @override
  String get descriptionLabel => 'Описание';

  @override
  String get appDescriptionPlaceholder =>
      'Моето страхотно приложение е страхотно приложение, което прави невероятни неща. То е най-доброто приложение!';

  @override
  String get pleaseProvideValidDescription => 'Моля, предоставете валидно описание';

  @override
  String get appPricingLabel => 'Ценообразуване на приложението';

  @override
  String get noneSelected => 'Няма избрано';

  @override
  String get appIdCopiedToClipboard => 'ID на приложението е копирано в клипборда';

  @override
  String get appCategoryModalTitle => 'Категория на приложението';

  @override
  String get pricingFree => 'Безплатно';

  @override
  String get pricingPaid => 'Платено';

  @override
  String get loadingCapabilities => 'Зареждане на възможностите…';

  @override
  String get filterInstalled => 'Инсталирани';

  @override
  String get filterMyApps => 'Моите приложения';

  @override
  String get clearSelection => 'Изчистване на избора';

  @override
  String get filterCategory => 'Категория';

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
  String get filterCapabilities => 'Възможности';

  @override
  String get noNotificationScopesAvailable => 'Няма налични области за уведомления';

  @override
  String get popularApps => 'Популярни приложения';

  @override
  String get pleaseProvidePrompt => 'Моля, предоставете подсказка';

  @override
  String chatWithAppName(String appName) {
    return 'Чат с $appName';
  }

  @override
  String get defaultAiAssistant => 'AI асистент по подразбиране';

  @override
  String get readyToChat => '✨ Готов за чат!';

  @override
  String get connectionNeeded => '🌐 Необходима връзка';

  @override
  String get checkInternetConnection => 'Моля, проверете интернет връзката си';

  @override
  String get wasThisHelpful => 'Беше ли това полезно?';

  @override
  String get thankYouForFeedback => 'Благодарим за отзива!';

  @override
  String get maxFilesUploadError => 'Можете да качите само 4 файла наведнъж';

  @override
  String get attachedFiles => '📎 Прикачени файлове';

  @override
  String get takePhoto => 'Снимай';

  @override
  String get captureWithCamera => 'Заснемане с камера';

  @override
  String get selectImages => 'Изберете изображения';

  @override
  String get chooseFromGallery => 'Изберете от галерията';

  @override
  String get selectFile => 'Изберете файл';

  @override
  String get chooseAnyFileType => 'Изберете всякакъв тип файл';

  @override
  String get cannotReportOwnMessages => 'Не можете да докладвате собствените си съобщения';

  @override
  String get messageReportedSuccessfully => '✅ Съобщението е докладвано успешно';

  @override
  String get confirmReportMessage => 'Да докладвате ли това съобщение?';

  @override
  String get selectChatAssistant => 'Изберете чат асистент';

  @override
  String get enableMoreApps => 'Активиране на повече приложения';

  @override
  String get chatCleared => 'Чатът е изчистен';

  @override
  String get clearChatTitle => 'Изчистване на чата?';

  @override
  String get confirmClearChat => 'Да изчистите ли този чат? Това действие не може да бъде отменено.';

  @override
  String get copy => 'Копиране';

  @override
  String get share => 'Споделяне';

  @override
  String get report => 'Докладване';

  @override
  String get microphonePermissionRequired => 'Разрешение за микрофон е необходимо за обаждания';

  @override
  String get microphonePermissionDenied =>
      'Разрешението за микрофон е отказано. Моля, предоставете разрешение в Системни настройки > Поверителност и сигурност > Микрофон.';

  @override
  String failedToCheckMicrophonePermission(String error) {
    return 'Неуспешна проверка на разрешението за микрофон: $error';
  }

  @override
  String get failedToTranscribeAudio => 'Неуспешно транскрибиране на аудио';

  @override
  String get transcribing => 'Транскрибиране…';

  @override
  String get discardedConversation => 'Изхвърлен разговор';

  @override
  String get at => 'в';

  @override
  String get from => 'от';

  @override
  String get copied => 'Копирано';

  @override
  String get copyLink => 'Копиране на връзка';

  @override
  String get hideTranscript => 'Скриване на транскрипт';

  @override
  String get viewTranscript => 'Показване на транскрипт';

  @override
  String get conversationDetails => 'Детайли за разговора';

  @override
  String get transcript => 'Транскрипт';

  @override
  String segmentsCount(int count) {
    return '$count сегмента';
  }

  @override
  String get noTranscriptAvailable => 'Няма наличен транскрипт';

  @override
  String get noTranscriptMessage => 'Този разговор няма транскрипт.';

  @override
  String get conversationUrlCouldNotBeGenerated => 'URL адресът на разговора не можа да бъде генериран.';

  @override
  String get failedToGenerateConversationLink => 'Неуспешно генериране на връзка към разговора';

  @override
  String get failedToGenerateShareLink => 'Неуспешно генериране на връзка за споделяне';

  @override
  String get reloadingConversations => 'Презареждане на разговори…';

  @override
  String get user => 'Потребител';

  @override
  String get starred => 'Със звезда';

  @override
  String get date => 'Дата';

  @override
  String get noResultsFound => 'Не са намерени резултати';

  @override
  String get tryAdjustingSearchTerms => 'Опитайте да промените условията за търсене';

  @override
  String get starConversationsToFindQuickly => 'Отбележете разговори, за да ги намирате бързо тук';

  @override
  String noConversationsOnDate(String date) {
    return 'Няма разговори на $date';
  }

  @override
  String get trySelectingDifferentDate => 'Опитайте да изберете друга дата';

  @override
  String get conversations => 'Разговори';

  @override
  String get chat => 'Чат';

  @override
  String get actions => 'Действия';

  @override
  String get syncAvailable => 'Налична синхронизация';

  @override
  String get referAFriend => 'Препоръчай на приятел';

  @override
  String get help => 'Помощ';

  @override
  String get pro => 'Pro';

  @override
  String get upgradeToPro => 'Надграждане до Omi Pro';

  @override
  String get getOmiDevice => 'Вземете Omi устройство';

  @override
  String get loadingMemories => 'Зареждане на спомени…';

  @override
  String get allMemories => 'Всички спомени';

  @override
  String get aboutYou => 'За теб';

  @override
  String get manual => 'Ръчно';

  @override
  String get loadingYourMemories => 'Зареждане на вашите спомени…';

  @override
  String get createYourFirstMemory => 'Създайте първия си спомен, за да започнете';

  @override
  String get tryAdjustingFilter => 'Опитайте да промените търсенето или филтъра';

  @override
  String get whatWouldYouLikeToRemember => 'Какво искате да запомните?';

  @override
  String get category => 'Категория';

  @override
  String get public => 'Публичен';

  @override
  String get transcriptEditLimitReached =>
      'Достигнат е лимитът за редакции на този транскрипт. Промяната ви не беше запазена.';

  @override
  String get failedToSaveCheckConnection => 'Неуспешно запазване. Проверете връзката си.';

  @override
  String get createMemory => 'Създай спомен';

  @override
  String get deleteMemoryConfirmation => 'Да изтриете ли този спомен? Това действие не може да бъде отменено.';

  @override
  String get makePrivate => 'Направи частна';

  @override
  String get total => 'Общо';

  @override
  String get makeAllMemoriesPrivate => 'Направи всички спомени частни';

  @override
  String get makeAllMemoriesPublic => 'Направи всички спомени публични';

  @override
  String get permanentlyRemoveAllMemories => 'Премахни трайно всички спомени от Omi';

  @override
  String get allMemoriesAreNowPrivate => 'Всички спомени са вече частни';

  @override
  String get allMemoriesAreNowPublic => 'Всички спомени са вече публични';

  @override
  String get clearOmisMemory => 'Изчисти паметта на Omi';

  @override
  String clearMemoryConfirmation(int count) {
    return 'Всички спомени ($count) ще бъдат изтрити. Това действие не може да бъде отменено.';
  }

  @override
  String get omisMemoryCleared => 'Паметта на Omi за вас е изчистена';

  @override
  String get welcomeToOmi => 'Добре дошли в Omi';

  @override
  String get continueWithApple => 'Продължи с Apple';

  @override
  String get continueWithGoogle => 'Продължи с Google';

  @override
  String get byContinuingYouAgree => 'Продължавайки, вие се съгласявате с нашите ';

  @override
  String get termsOfService => 'Общи условия';

  @override
  String get and => ' и ';

  @override
  String get dataAndPrivacy => 'Данни и поверителност';

  @override
  String get secureAuthViaAppleId => 'Сигурна автентикация чрез Apple ID';

  @override
  String get secureAuthViaGoogleAccount => 'Сигурна автентикация чрез Google акаунт';

  @override
  String get whatWeCollect => 'Какво събираме';

  @override
  String get dataCollectionMessage =>
      'Продължавайки, вашите разговори, записи и лична информация ще бъдат съхранявани сигурно на нашите сървъри, за да предоставим прозрения, задвижвани от AI, и да активираме всички функции на приложението.';

  @override
  String get dataProtection => 'Защита на данните';

  @override
  String get yourDataIsProtected => 'Вашите данни са защитени и регулирани от нашата ';

  @override
  String get pleaseSelectYourPrimaryLanguage => 'Моля, изберете основния си език';

  @override
  String get chooseYourLanguage => 'Изберете вашия език';

  @override
  String get searchLanguages => 'Търсене на езици';

  @override
  String get selectALanguage => 'Изберете език';

  @override
  String get tryDifferentSearchTerm => 'Опитайте с различен термин за търсене';

  @override
  String get pleaseEnterYourName => 'Моля, въведете вашето име';

  @override
  String get nameMustBeAtLeast2Characters => 'Името трябва да съдържа поне 2 знака';

  @override
  String get tellUsHowYouWouldLikeToBeAddressed =>
      'Кажете ни как бихте искали да се обръщаме към вас. Това помага за персонализиране на вашето Omi изживяване.';

  @override
  String charactersCount(int count) {
    return '$count знака';
  }

  @override
  String get microphoneAccess => 'Достъп до микрофон';

  @override
  String get recordAudioConversations => 'Записване на аудио разговори';

  @override
  String get screenRecording => 'Запис на екрана';

  @override
  String get captureSystemAudioFromMeetings => 'Заснемане на системен звук от срещи';

  @override
  String get screenRecordingDescription =>
      'Omi се нуждае от разрешение за запис на екрана, за да заснема системен звук от вашите срещи в браузъра.';

  @override
  String get accessibility => 'Достъпност';

  @override
  String get detectBrowserBasedMeetings => 'Откриване на срещи в браузъра';

  @override
  String get accessibilityDescription =>
      'Omi се нуждае от разрешение за достъпност, за да открива кога се присъединявате към срещи в Zoom, Meet или Teams във вашия браузър.';

  @override
  String get pleaseWait => 'Моля, изчакайте…';

  @override
  String get joinTheCommunity => 'Присъединете се към общността!';

  @override
  String get loadingProfile => 'Зареждане на профила…';

  @override
  String get profileSettings => 'Настройки на профила';

  @override
  String get noEmailSet => 'Няма зададен имейл';

  @override
  String get userIdCopiedToClipboard => 'Потребителски ID копиран';

  @override
  String get yourInformation => 'Вашата информация';

  @override
  String get setYourName => 'Задайте вашето име';

  @override
  String get changeYourName => 'Променете вашето име';

  @override
  String get voiceAndPeople => 'Глас и Хора';

  @override
  String get teachOmiYourVoice => 'Научете Omi на вашия глас';

  @override
  String get tellOmiWhoSaidIt => 'Кажете на Omi кой го каза 🗣️';

  @override
  String get payment => 'Плащане';

  @override
  String get addOrChangeYourPaymentMethod => 'Добавете или променете метод на плащане';

  @override
  String get preferences => 'Предпочитания';

  @override
  String get helpImproveOmiBySharing =>
      'Помогнете за подобряването на Omi чрез споделяне на анонимизирани данни за анализ';

  @override
  String get deleteAccount => 'Изтриване на Акаунт';

  @override
  String get deleteYourAccountAndAllData => 'Изтрийте вашия акаунт и всички данни';

  @override
  String get clearLogs => 'Изчистване на регистрационни файлове';

  @override
  String get debugLogsCleared => 'Логовете за отстраняване на грешки са изчистени';

  @override
  String get exportConversations => 'Експортиране на разговори';

  @override
  String get exportAllConversationsToJson => 'Експортирайте всички свои разговори в JSON файл.';

  @override
  String get conversationsExportStarted =>
      'Експортирането на разговори започна. Това може да отнеме няколко секунди, моля, изчакайте.';

  @override
  String get mcpDescription =>
      'За свързване на Omi с други приложения за четене, търсене и управление на вашите спомени и разговори. Създайте ключ, за да започнете.';

  @override
  String get apiKeys => 'API ключове';

  @override
  String errorLabel(String error) {
    return 'Грешка: $error';
  }

  @override
  String get noApiKeysFound => 'Не са намерени API ключове. Създайте един, за да започнете.';

  @override
  String get advancedSettings => 'Разширени настройки';

  @override
  String get triggersWhenNewConversationCreated => 'Активира се при създаване на нов разговор.';

  @override
  String get triggersWhenNewTranscriptReceived => 'Активира се при получаване на нов транскрипт.';

  @override
  String get realtimeAudioBytes => 'Аудио байтове в реално време';

  @override
  String get triggersWhenAudioBytesReceived => 'Активира се при получаване на аудио байтове.';

  @override
  String get everyXSeconds => 'На всеки x секунди';

  @override
  String get triggersWhenDaySummaryGenerated => 'Активира се при генериране на дневно резюме.';

  @override
  String get tryLatestExperimentalFeatures => 'Опитайте най-новите експериментални функции от екипа на Omi.';

  @override
  String get transcriptionServiceDiagnosticStatus => 'Диагностично състояние на услугата за транскрипция';

  @override
  String get enableDetailedDiagnosticMessages =>
      'Активирайте подробни диагностични съобщения от услугата за транскрипция';

  @override
  String get autoCreateAndTagNewSpeakers => 'Автоматично създаване и маркиране на нови говорители';

  @override
  String get automaticallyCreateNewPerson => 'Автоматично създаване на нов човек при откриване на име в транскрипта.';

  @override
  String get pilotFeatures => 'Пилотни функции';

  @override
  String get pilotFeaturesDescription => 'Тези функции са тестове и не се гарантира поддръжка.';

  @override
  String get suggestFollowUpQuestion => 'Предложете последващ въпрос';

  @override
  String get saveSettings => 'Запази Настройки';

  @override
  String get syncingDeveloperSettings => 'Синхронизиране на настройките за разработчици…';

  @override
  String get summary => 'Резюме';

  @override
  String get auto => 'Автоматично';

  @override
  String get noSummaryForApp =>
      'Няма налично обобщение за това приложение. Опитайте друго приложение за по-добри резултати.';

  @override
  String get tryAnotherApp => 'Опитайте друго приложение';

  @override
  String generatedBy(String appName) {
    return 'Генерирано от $appName';
  }

  @override
  String get overview => 'Общ преглед';

  @override
  String get otherAppResults => 'Резултати от други приложения';

  @override
  String get unknownApp => 'Неизвестно приложение';

  @override
  String get noSummaryAvailable => 'Няма налично резюме';

  @override
  String get conversationNoSummaryYet => 'Този разговор все още няма резюме.';

  @override
  String get chooseSummarizationApp => 'Изберете приложение за резюме';

  @override
  String setAsDefaultSummarizationApp(String appName) {
    return '$appName е зададено като приложение за резюме по подразбиране';
  }

  @override
  String get letOmiChooseAutomatically => 'Нека Omi избере най-доброто приложение автоматично';

  @override
  String get deleteConversationConfirmation => 'Да изтриете ли този разговор? Това действие не може да бъде отменено.';

  @override
  String get conversationDeleted => 'Разговорът е изтрит';

  @override
  String get generatingLink => 'Генериране на връзка…';

  @override
  String get editConversation => 'Редактиране на разговор';

  @override
  String get conversationLinkCopiedToClipboard => 'Връзката към разговора е копирана в клипборда';

  @override
  String get conversationTranscriptCopiedToClipboard => 'Текстът на разговора е копиран в клипборда';

  @override
  String get editConversationDialogTitle => 'Редактиране на разговор';

  @override
  String get changeTheConversationTitle => 'Промяна на заглавието на разговора';

  @override
  String get conversationTitle => 'Заглавие на разговора';

  @override
  String get enterConversationTitle => 'Въведете заглавие на разговора…';

  @override
  String get conversationTitleUpdatedSuccessfully => 'Заглавието на разговора е актуализирано успешно';

  @override
  String get failedToUpdateConversationTitle => 'Неуспешна актуализация на заглавието на разговора';

  @override
  String get errorUpdatingConversationTitle => 'Грешка при актуализиране на заглавието на разговора';

  @override
  String get settingUp => 'Настройване…';

  @override
  String get startYourFirstRecording => 'Започнете първия си запис';

  @override
  String get preparingSystemAudioCapture => 'Подготовка на системното аудио заснемане';

  @override
  String get reconnecting => 'Повторно свързване…';

  @override
  String get recordingActive => 'Записът е активен';

  @override
  String get startRecording => 'Започнете запис';

  @override
  String resumingInCountdown(String countdown) {
    return 'Възобновяване след ${countdown}s…';
  }

  @override
  String get tapPlayToResume => 'Натиснете възпроизвеждане за възобновяване';

  @override
  String get listeningForAudio => 'Слушане за аудио…';

  @override
  String get preparingAudioCapture => 'Подготовка на аудио заснемане';

  @override
  String get clickToBeginRecording => 'Щракнете, за да започнете запис';

  @override
  String get translated => 'преведено';

  @override
  String get liveTranscript => 'Реален транскрипт';

  @override
  String segmentsSingular(String count) {
    return '$count сегмент';
  }

  @override
  String segmentsPlural(String count) {
    return '$count сегмента';
  }

  @override
  String get paused => 'На пауза';

  @override
  String get initializing => 'Инициализиране…';

  @override
  String get recording => 'Записване';

  @override
  String microphoneChangedResumingIn(String countdown) {
    return 'Микрофонът е сменен. Възобновяване след ${countdown}s';
  }

  @override
  String get clickPlayToResumeOrStop => 'Натиснете възпроизвеждане за възобновяване или стоп за завършване';

  @override
  String get settingUpSystemAudioCapture => 'Настройване на системното аудио заснемане';

  @override
  String get clickToBeginRecordingSystemAudio => 'Щракнете, за да започнете запис на системно аудио';

  @override
  String get you => 'Вие';

  @override
  String speakerWithId(String speakerId) {
    return 'Говорител $speakerId';
  }

  @override
  String get translatedByOmi => 'преведено от Omi';

  @override
  String get backToConversations => 'Обратно към разговорите';

  @override
  String get systemAudio => 'Система';

  @override
  String get mic => 'Микрофон';

  @override
  String audioInputSetTo(String deviceName) {
    return 'Аудио входът е зададен на $deviceName';
  }

  @override
  String errorSwitchingAudioDevice(String error) {
    return 'Грешка при превключване на аудио устройство: $error';
  }

  @override
  String get selectAudioInput => 'Изберете аудио вход';

  @override
  String get loadingDevices => 'Зареждане на устройства…';

  @override
  String get settingsHeader => 'НАСТРОЙКИ';

  @override
  String get plansAndBilling => 'Планове и Фактуриране';

  @override
  String get calendarIntegration => 'Интеграция на Календар';

  @override
  String get dailySummary => 'Дневно обобщение';

  @override
  String get developer => 'Разработчик';

  @override
  String get about => 'За';

  @override
  String get selectTime => 'Изберете час';

  @override
  String get accountGroup => 'Акаунт';

  @override
  String get signOutQuestion => 'Изход?';

  @override
  String get signOutConfirmation =>
      'Ще трябва да влезете отново, за да видите разговорите си. Сдвоеното устройство и настройките на приложението остават на този телефон.';

  @override
  String get customVocabularyHeader => 'ПЕРСОНАЛИЗИРАН РЕЧНИК';

  @override
  String get addWordsDescription => 'Добавете думи, които Omi трябва да разпознава по време на транскрипция.';

  @override
  String get enterWordsHint => 'Въведете думи (разделени със запетая)';

  @override
  String get dailySummaryHeader => 'ДНЕВНО РЕЗЮМЕ';

  @override
  String get dailySummaryTitle => 'Дневно Резюме';

  @override
  String get dailySummaryDescription =>
      'Получавайте персонализирано обобщение на разговорите ви за деня като известие.';

  @override
  String get deliveryTime => 'Час на доставка';

  @override
  String get subscription => 'Абонамент';

  @override
  String get viewPlansAndUsage => 'Преглед на Планове и Използване';

  @override
  String get viewPlansDescription => 'Управлявайте абонамента си и вижте статистика за използването';

  @override
  String get addOrChangePaymentMethod => 'Добавете или променете метода си за плащане';

  @override
  String get displayOptions => 'Опции за показване';

  @override
  String get showMeetingsInMenuBar => 'Показване на срещи в лентата с менюта';

  @override
  String get displayUpcomingMeetingsDescription => 'Показване на предстоящи срещи в лентата с менюта';

  @override
  String get showEventsWithoutParticipants => 'Показване на събития без участници';

  @override
  String get includePersonalEventsDescription => 'Включване на лични събития без участници';

  @override
  String get upcomingMeetings => 'Предстоящи срещи';

  @override
  String get checkingNext7Days => 'Проверка на следващите 7 дни';

  @override
  String get shortcuts => 'Клавишни комбинации';

  @override
  String get shortcutChangeInstruction =>
      'Щракнете върху пряк път, за да го промените. Натиснете Escape, за да отмените.';

  @override
  String get importDataDescription => 'Импортиране на данни от други източници';

  @override
  String get exportConversationsDescription => 'Експортиране на разговори в JSON';

  @override
  String get exportingConversations => 'Експортиране на разговори…';

  @override
  String get deleteKnowledgeGraphQuestion => 'Изтриване на графа на знанието?';

  @override
  String get connectOmiWithAI => 'Свържете Omi с AI асистенти';

  @override
  String get noAPIKeys => 'Няма API ключове. Създайте един, за да започнете.';

  @override
  String get autoCreateWhenDetected => 'Автоматично създаване при откриване на име';

  @override
  String get trackPersonalGoals => 'Проследяване на лични цели на началната страница';

  @override
  String get endpointURL => 'URL на крайна точка';

  @override
  String get links => 'Връзки';

  @override
  String get discordMemberCount => 'Над 8000 членове в Discord';

  @override
  String get userInformation => 'Информация за потребителя';

  @override
  String get capabilities => 'Възможности';

  @override
  String get previewScreenshots => 'Преглед на екранни снимки';

  @override
  String get holdOnPreparingForm => 'Моля, изчакайте, подготвяме формуляра за вас';

  @override
  String get bySubmittingYouAgreeToOmi => 'С изпращането се съгласявате с Omi ';

  @override
  String get termsAndPrivacyPolicy => 'Условия и Политика за поверителност';

  @override
  String get helpsDiagnoseIssuesAutoDeletes => 'Помага за диагностициране на проблеми. Автоматично изтрива след 3 дни.';

  @override
  String get manageYourApp => 'Управление на приложението ви';

  @override
  String get updatingYourApp => 'Актуализиране на приложението ви';

  @override
  String get fetchingYourAppDetails => 'Извличане на детайлите на приложението';

  @override
  String get updateAppQuestion => 'Актуализиране на приложението?';

  @override
  String get updateAppConfirmation => 'Промените ще бъдат отразени след преглед от нашия екип.';

  @override
  String get updateApp => 'Актуализиране на приложението';

  @override
  String get createAndSubmitNewApp => 'Създайте и изпратете ново приложение';

  @override
  String appsCount(String count) {
    return 'Приложения ($count)';
  }

  @override
  String privateAppsCount(String count) {
    return 'Лични приложения ($count)';
  }

  @override
  String publicAppsCount(String count) {
    return 'Публични приложения ($count)';
  }

  @override
  String get no => 'Не';

  @override
  String get subscriptionCancelledSuccessfully =>
      'Абонаментът е отменен успешно. Той ще остане активен до края на текущия период на фактуриране.';

  @override
  String get failedToCancelSubscription => 'Неуспешно отменяне на абонамента. Моля, опитайте отново.';

  @override
  String get invalidPaymentUrl => 'Невалиден URL за плащане';

  @override
  String get permissionsAndTriggers => 'Разрешения и тригери';

  @override
  String get chatFeatures => 'Функции за чат';

  @override
  String get uninstall => 'Деинсталиране';

  @override
  String get installs => 'ИНСТАЛАЦИИ';

  @override
  String get priceLabel => 'ЦЕНА';

  @override
  String get updatedLabel => 'АКТУАЛИЗИРАНО';

  @override
  String get createdLabel => 'СЪЗДАДЕНО';

  @override
  String get featuredLabel => 'ПРЕПОРЪЧАНО';

  @override
  String get cancelSubscriptionQuestion => 'Отмяна на абонамента?';

  @override
  String get cancelSubscriptionConfirmation => 'Ще имате достъп до края на текущия период на фактуриране.';

  @override
  String get cancelSubscriptionButton => 'Отмяна на абонамента';

  @override
  String get cancelling => 'Отменяне…';

  @override
  String get betaTesterMessage =>
      'Вие сте бета тестер за това приложение. То все още не е публично. Ще стане публично след одобрение.';

  @override
  String get appUnderReviewMessage =>
      'Вашето приложение е в процес на преглед и е видимо само за вас. Ще стане публично след одобрение.';

  @override
  String get appRejectedMessage =>
      'Вашето приложение беше отхвърлено. Моля, актуализирайте детайлите и изпратете отново за преглед.';

  @override
  String get invalidIntegrationUrl => 'Невалиден URL за интеграция';

  @override
  String get tapToComplete => 'Докоснете за завършване';

  @override
  String get invalidSetupInstructionsUrl => 'Невалиден URL за инструкции за настройка';

  @override
  String get pushToTalk => 'Натисни за говорене';

  @override
  String get summaryPrompt => 'Подсказка за резюме';

  @override
  String get pleaseSelectARating => 'Моля, изберете оценка';

  @override
  String get reviewAddedSuccessfully => 'Отзивът е добавен успешно 🚀';

  @override
  String get reviewUpdatedSuccessfully => 'Отзивът е актуализиран успешно 🚀';

  @override
  String get failedToSubmitReview => 'Неуспешно изпращане на отзив. Моля, опитайте отново.';

  @override
  String get addYourReview => 'Добавете вашия отзив';

  @override
  String get editYourReview => 'Редактирайте вашия отзив';

  @override
  String get writeAReviewOptional => 'Напишете отзив (по избор)';

  @override
  String get submitReview => 'Изпрати отзив';

  @override
  String get updateReview => 'Актуализиране на отзива';

  @override
  String get yourReview => 'Вашият отзив';

  @override
  String get anonymousUser => 'Анонимен потребител';

  @override
  String get issueActivatingApp => 'Възникна проблем при активирането на това приложение. Моля, опитайте отново.';

  @override
  String get dataAccessNoticeDescription =>
      'Това приложение ще има достъп до вашите данни. Omi AI не носи отговорност за начина, по който вашите данни се използват, променят или изтриват от това приложение';

  @override
  String get copyUrl => 'Копиране на URL';

  @override
  String get txtFormat => 'TXT';

  @override
  String get pdfFormat => 'PDF';

  @override
  String get weekdayMon => 'Пон';

  @override
  String get weekdayTue => 'Вт';

  @override
  String get weekdayWed => 'Ср';

  @override
  String get weekdayThu => 'Чет';

  @override
  String get weekdayFri => 'Пет';

  @override
  String get weekdaySat => 'Съб';

  @override
  String get weekdaySun => 'Нед';

  @override
  String serviceIntegrationComingSoon(String serviceName) {
    return 'Интеграцията с $serviceName предстои';
  }

  @override
  String alreadyExportedTo(String platform) {
    return 'Вече експортирано към $platform';
  }

  @override
  String get anotherPlatform => 'друга платформа';

  @override
  String pleaseAuthenticateWithService(String serviceName) {
    return 'Моля, удостоверете се с $serviceName в Настройки > Интеграции на задачи';
  }

  @override
  String addingToService(String serviceName) {
    return 'Добавяне към $serviceName…';
  }

  @override
  String addedToService(String serviceName) {
    return 'Добавено в $serviceName';
  }

  @override
  String failedToAddToService(String serviceName) {
    return 'Неуспешно добавяне към $serviceName';
  }

  @override
  String get permissionDeniedForAppleReminders => 'Разрешението за Apple Reminders е отказано';

  @override
  String failedToCreateApiKey(String error) {
    return 'Неуспешно създаване на API ключ на доставчика: $error';
  }

  @override
  String get createAKey => 'Създаване на ключ';

  @override
  String get apiKeyRevokedSuccessfully => 'API ключът е отменен успешно';

  @override
  String failedToRevokeApiKey(String error) {
    return 'Неуспешно отменяне на API ключ: $error';
  }

  @override
  String get omiApiKeys => 'Omi API ключове';

  @override
  String get apiKeysDescription =>
      'API ключовете се използват за удостоверяване, когато приложението ви комуникира със сървъра на Omi. Те позволяват на приложението ви да създава спомени и да получава достъп до други услуги на Omi по сигурен начин.';

  @override
  String get aboutOmiApiKeys => 'Относно Omi API ключове';

  @override
  String get yourNewKey => 'Вашият нов ключ:';

  @override
  String get copyToClipboard => 'Копиране в клипборда';

  @override
  String get pleaseCopyKeyNow => 'Моля, копирайте го сега и го запишете на сигурно място. ';

  @override
  String get willNotSeeAgain => 'Няма да можете да го видите отново.';

  @override
  String get revokeKey => 'Отмяна на ключ';

  @override
  String get revokeApiKeyQuestion => 'Отмяна на API ключ?';

  @override
  String get revokeApiKeyWarning =>
      'Приложенията, които използват този ключ, губят достъп до API. Това действие не може да бъде отменено.';

  @override
  String get revoke => 'Отмяна';

  @override
  String get whatWouldYouLikeToCreate => 'Какво искате да създадете?';

  @override
  String get createAnApp => 'Създаване на приложение';

  @override
  String get itemApp => 'Приложение';

  @override
  String keepItemPublic(String item) {
    return 'Запази $item публично';
  }

  @override
  String makeItemPublicQuestion(String item) {
    return 'Да се направи $item публично?';
  }

  @override
  String makeItemPrivateQuestion(String item) {
    return 'Да се направи $item частно?';
  }

  @override
  String makeItemPublicExplanation(String item) {
    return 'Ако направите $item публично, то може да се използва от всички';
  }

  @override
  String makeItemPrivateExplanation(String item) {
    return 'Ако направите $item частно сега, то ще спре да работи за всички и ще бъде видимо само за вас';
  }

  @override
  String get manageApp => 'Управление на приложението';

  @override
  String deleteItemTitle(String item) {
    return 'Изтриване на $item';
  }

  @override
  String deleteItemQuestion(String item) {
    return 'Изтриване на $item?';
  }

  @override
  String deleteItemConfirmation(String item) {
    return '$item ще бъде изтрито. Това не може да бъде отменено.';
  }

  @override
  String get revokeKeyQuestion => 'Отмяна на ключа?';

  @override
  String revokeKeyConfirmation(String keyName) {
    return 'Всичко, което използва \"$keyName\", губи достъп. Това действие не може да бъде отменено.';
  }

  @override
  String get createNewKey => 'Създаване на нов ключ';

  @override
  String get keyNameHint => 'напр. Claude Desktop';

  @override
  String get pleaseEnterAName => 'Моля, въведете име.';

  @override
  String failedToCreateKeyWithError(String error) {
    return 'Неуспешно създаване на ключ: $error';
  }

  @override
  String get failedToCreateKeyTryAgain => 'Неуспешно създаване на ключ. Моля, опитайте отново.';

  @override
  String get keyCreated => 'Ключът е създаден';

  @override
  String get keyCreatedMessage =>
      'Вашият нов ключ е създаден. Моля, копирайте го сега. Няма да можете да го видите отново.';

  @override
  String get keyWord => 'Ключ';

  @override
  String get externalAppAccess => 'Достъп на външни приложения';

  @override
  String get externalAppAccessDescription =>
      'Следните инсталирани приложения имат външни интеграции и могат да достъпват данните ви, като разговори и спомени.';

  @override
  String get noExternalAppsHaveAccess => 'Няма външни приложения с достъп до вашите данни.';

  @override
  String get maximumSecurityE2ee => 'Максимална сигурност (E2EE)';

  @override
  String get importantTradeoffs => 'Важни компромиси:';

  @override
  String get e2eeTradeoff1 => '• Някои функции като интеграции с външни приложения може да бъдат деактивирани.';

  @override
  String get e2eeTradeoff2 => '• Ако загубите паролата си, данните ви не могат да бъдат възстановени.';

  @override
  String get featureComingSoon => 'Тази функция идва скоро!';

  @override
  String get migrationInProgressMessage =>
      'Миграцията е в ход. Не можете да промените нивото на защита, докато не приключи.';

  @override
  String get migrationFailed => 'Миграцията неуспешна';

  @override
  String migratingFromTo(String source, String target) {
    return 'Мигриране от $source към $target';
  }

  @override
  String objectsCount(String processed, String total) {
    return '$processed / $total обекта';
  }

  @override
  String get secureEncryption => 'Сигурно криптиране';

  @override
  String get endToEndEncryption => 'Криптиране от край до край';

  @override
  String get dataAlwaysEncrypted => 'Независимо от нивото, вашите данни винаги са криптирани в покой и при пренос.';

  @override
  String get readOnlyScope => 'Само за четене';

  @override
  String get fullAccessScope => 'Пълен достъп';

  @override
  String get readScope => 'Четене';

  @override
  String get writeScope => 'Запис';

  @override
  String get apiKeyCreated => 'API ключът е създаден!';

  @override
  String get saveKeyWarning => 'Запазете този ключ сега! Няма да можете да го видите отново.';

  @override
  String get yourApiKey => 'ВАШИЯТ API КЛЮЧ';

  @override
  String get tapToCopy => 'Докоснете за копиране';

  @override
  String get copyKey => 'Копиране на ключа';

  @override
  String get createApiKey => 'Създаване на API ключ';

  @override
  String get accessDataProgrammatically => 'Достъп до данните ви програмно';

  @override
  String get keyNameLabel => 'ИМЕ НА КЛЮЧА';

  @override
  String get keyNamePlaceholder => 'напр., Моята интеграция';

  @override
  String get permissionsLabel => 'РАЗРЕШЕНИЯ';

  @override
  String get permissionsInfoNote => 'R = Четене, W = Запис. По подразбиране само за четене, ако не е избрано нищо.';

  @override
  String get developerApi => 'API за разработчици';

  @override
  String get createAKeyToGetStarted => 'Създайте ключ, за да започнете';

  @override
  String errorWithMessage(String error) {
    return 'Грешка: $error';
  }

  @override
  String get omiTraining => 'Обучение на Omi';

  @override
  String get trainingDataProgram => 'Програма за данни за обучение';

  @override
  String get getOmiUnlimitedFree => 'Получете Omi Pro безплатно, като допринесете данните си за обучение на AI модели.';

  @override
  String get trainingDataBullets =>
      '• Вашите данни помагат за подобряване на AI моделите\n• Споделят се само нечувствителни данни';

  @override
  String get learnMoreAtOmiTraining => 'Научете повече на omi.me/training';

  @override
  String get agreeToContributeData => 'Разбирам и се съгласявам да допринеса с данните си за обучение на AI';

  @override
  String get submitRequest => 'Изпрати заявка';

  @override
  String get thankYouRequestUnderReview => 'Благодарим ви! Вашата заявка се разглежда. Ще ви уведомим след одобрение.';

  @override
  String planRemainsActiveUntil(String date) {
    return 'Планът ви ще остане активен до $date. След това ще загубите достъп до неограничените функции.';
  }

  @override
  String get confirmCancellation => 'Потвърдете отказа';

  @override
  String get keepMyPlan => 'Запази плана ми';

  @override
  String get subscriptionSetToCancel => 'Абонаментът ви е настроен да бъде отказан в края на периода.';

  @override
  String get switchedToOnDevice => 'Превключено към транскрипция на устройството';

  @override
  String get couldNotSwitchToFreePlan => 'Не може да се премине към безплатен план. Моля, опитайте отново.';

  @override
  String get couldNotLoadPlans => 'Не може да се заредят наличните планове. Моля, опитайте отново.';

  @override
  String get selectedPlanNotAvailable => 'Избраният план не е наличен. Моля, опитайте отново.';

  @override
  String get upgradeToAnnualPlan => 'Надграждане до годишен план';

  @override
  String get importantBillingInfo => 'Важна информация за фактуриране:';

  @override
  String get monthlyPlanContinues => 'Текущият ви месечен план ще продължи до края на периода на фактуриране';

  @override
  String get paymentMethodCharged =>
      'Съществуващият ви метод на плащане ще бъде таксуван автоматично, когато месечният ви план приключи';

  @override
  String get annualSubscriptionStarts => 'Вашият 12-месечен годишен абонамент ще започне автоматично след таксуването';

  @override
  String get thirteenMonthsCoverage => 'Ще получите общо 13 месеца покритие (текущ месец + 12 месеца годишно)';

  @override
  String get confirmUpgrade => 'Потвърдете надграждането';

  @override
  String get confirmPlanChange => 'Потвърдете промяната на плана';

  @override
  String get confirmAndProceed => 'Потвърди и продължи';

  @override
  String get upgradeScheduled => 'Надграждането е планирано';

  @override
  String get changePlan => 'Промяна на плана';

  @override
  String get upgradeAlreadyScheduled => 'Вашето надграждане до годишен план вече е планирано';

  @override
  String get youAreOnUnlimitedPlan => 'Вие сте на план Неограничен.';

  @override
  String planEndedOn(String date) {
    return 'Планът ви приключи на $date.\nАбонирайте се отново сега - ще бъдете таксувани незабавно за нов период на фактуриране.';
  }

  @override
  String yourPlanEndsOn(String plan, String date) {
    return 'Вашият план $plan приключва на $date.';
  }

  @override
  String resubscribeNowNoChargeUntil(String date) {
    return 'Абонирайте се отново сега, за да запазите предимствата си - без такса до $date.';
  }

  @override
  String planSetToCancelOn(String date) {
    return 'Планът ви е настроен да се отмени на $date.\nАбонирайте се отново сега, за да запазите предимствата си - без такса до $date.';
  }

  @override
  String get annualPlanStartsAutomatically =>
      'Годишният ви план ще започне автоматично, когато месечният ви план приключи.';

  @override
  String yourPlanWillRenewOn(String plan, String date) {
    return 'Вашият план $plan ще се поднови на $date.';
  }

  @override
  String planRenewsOn(String date) {
    return 'Планът ви се подновява на $date.';
  }

  @override
  String get unlimitedConversations => 'Неограничени разговори';

  @override
  String get askOmiAnything => 'Попитайте Omi каквото и да е за живота си';

  @override
  String get unlockOmiInfiniteMemory => 'Неограничени спомени';

  @override
  String get youreOnAnnualPlan => 'Вие сте на годишен план';

  @override
  String get alreadyBestValuePlan => 'Вече имате плана с най-добра стойност. Не са необходими промени.';

  @override
  String get unableToLoadPlans => 'Неуспешно зареждане на планове';

  @override
  String get checkConnectionTryAgain => 'Проверете връзката си и опитайте отново.';

  @override
  String get useFreePlan => 'Използвай безплатен план';

  @override
  String get continueText => 'Продължи';

  @override
  String get checkoutExistingSubscription =>
      'Вече имате абонамент. Управлявайте текущия си абонамент, вместо да започвате нов.';

  @override
  String get resubscribeFirstToChangePlans => 'Първо се абонирайте отново, за да смените плана.';

  @override
  String get resubscribe => 'Повторен абонамент';

  @override
  String get couldNotOpenPaymentSettings => 'Не може да се отворят настройките за плащане. Моля, опитайте отново.';

  @override
  String get managePaymentMethod => 'Управление на метод на плащане';

  @override
  String get cancelSubscription => 'Отмени абонамента';

  @override
  String endsOnDate(String date) {
    return 'Изтича на $date';
  }

  @override
  String get active => 'Активен';

  @override
  String get freePlan => 'Безплатен план';

  @override
  String get configure => 'Конфигуриране';

  @override
  String get privacyInformation => 'Информация за поверителност';

  @override
  String get yourPrivacyMattersToUs => 'Вашата поверителност е важна за нас';

  @override
  String get whatWeTrack => 'Какво проследяваме';

  @override
  String get anonymityAndPrivacy => 'Анонимност и поверителност';

  @override
  String get optInAndOptOutOptions => 'Опции за включване и изключване';

  @override
  String get ourCommitment => 'Нашият ангажимент';

  @override
  String get password => 'Парола';

  @override
  String get saveCredentials => 'Запазване на данните';

  @override
  String get clearCredentials => 'Изчистване на данните';

  @override
  String summaryGeneratedForDate(String date) {
    return 'Резюмето е генерирано за $date';
  }

  @override
  String get failedToGenerateSummaryCheckConversations =>
      'Неуспешно генериране на резюме. Уверете се, че имате разговори за този ден.';

  @override
  String get summaryNotFound => 'Резюмето не е намерено';

  @override
  String get yourDaysJourney => 'Пътуването ви за деня';

  @override
  String get highlights => 'Акценти';

  @override
  String get unresolvedQuestions => 'Нерешени въпроси';

  @override
  String get decisions => 'Решения';

  @override
  String get learnings => 'Научено';

  @override
  String get autoDeletesAfterThreeDays => 'Автоматично се изтрива след 3 дни.';

  @override
  String get knowledgeGraphDeletedSuccessfully => 'Графът на знанията е изтрит успешно';

  @override
  String get exportStartedMayTakeFewSeconds => 'Експортирането започна. Това може да отнеме няколко секунди…';

  @override
  String get configureDailySummaryDigest => 'Конфигурирайте вашия дневен дайджест на задачите';

  @override
  String accessesDataTypes(String dataTypes) {
    return 'Достъп до $dataTypes';
  }

  @override
  String triggeredByType(String triggerType) {
    return 'задействано от $triggerType';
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
  String get noSpecificDataAccessConfigured => 'Няма конфигуриран специфичен достъп до данни.';

  @override
  String get minutes => 'минути';

  @override
  String get omiHas => 'Omi има:';

  @override
  String get premiumMinutesUsed => 'Използвани премиум минути.';

  @override
  String get setupOnDevice => 'Настройте на устройството';

  @override
  String get forUnlimitedFreeTranscription => 'за неограничен безплатен транскрипт.';

  @override
  String premiumMinsLeft(int count) {
    return 'Остават $count премиум минути.';
  }

  @override
  String get alwaysAvailable => 'винаги налично.';

  @override
  String get importHistory => 'История на импортиране';

  @override
  String get noImportsYet => 'Все още няма импортирания';

  @override
  String get selectZipFileToImport => 'Изберете .zip файл за импортиране!';

  @override
  String get otherDevicesComingSoon => 'Други устройства очаквайте скоро';

  @override
  String get deleteAllLimitlessConversations => 'Изтриване на всички разговори от Limitless?';

  @override
  String get deleteAllLimitlessWarning =>
      'Всички разговори, импортирани от Limitless, ще бъдат изтрити. Това действие не може да бъде отменено.';

  @override
  String deletedLimitlessConversations(int count) {
    return 'Изтрити $count разговора от Limitless';
  }

  @override
  String get failedToDeleteConversations => 'Неуспешно изтриване на разговори';

  @override
  String get deleteImportedData => 'Изтриване на импортирани данни';

  @override
  String get statusPending => 'В изчакване';

  @override
  String get statusProcessing => 'Обработва се';

  @override
  String get statusCompleted => 'Завършено';

  @override
  String get statusFailed => 'Неуспешно';

  @override
  String nConversations(int count) {
    return '$count разговора';
  }

  @override
  String get pleaseEnterName => 'Моля, въведете име';

  @override
  String get nameMustBeBetweenCharacters => 'Името трябва да е между 2 и 40 знака';

  @override
  String get deleteSampleQuestion => 'Изтриване на пробата?';

  @override
  String deleteSampleConfirmation(String name) {
    return 'Гласовата проба на $name ще бъде премахната. Това действие не може да бъде отменено.';
  }

  @override
  String get confirmDeletion => 'Потвърдете изтриването';

  @override
  String deletePersonConfirmation(String name) {
    return 'Това премахва гласовите проби на $name и не може да бъде отменено. Репликите в минали разговори стават безименни говорители.';
  }

  @override
  String get howItWorksTitle => 'Как работи?';

  @override
  String get tapToDelete => 'Докоснете за изтриване';

  @override
  String get newTag => 'НОВО';

  @override
  String get needHelpChatWithUs => 'Нуждаете се от помощ? Свържете се с нас';

  @override
  String get localStorageEnabled => 'Локалното хранилище е активирано';

  @override
  String get localStorageDisabled => 'Локалното хранилище е деактивирано';

  @override
  String failedToUpdateSettings(String error) {
    return 'Неуспешно актуализиране на настройките: $error';
  }

  @override
  String get privacyNotice => 'Известие за поверителност';

  @override
  String get recordingsMayCaptureOthers =>
      'Записите могат да уловят гласовете на други хора. Уверете се, че имате съгласието на всички участници преди активиране.';

  @override
  String get enable => 'Активиране';

  @override
  String get storeAudioOnPhone => 'Съхраняване на аудио на телефона';

  @override
  String get on => 'Вкл';

  @override
  String get storeAudioDescription =>
      'Последните разговори се възпроизвеждат веднага от телефона ви. Omi пази последните 7 дни, до 2 GB, и винаги съхранява аудиото, което още не е качено. Изберете „Винаги“, за да запазите всичко.';

  @override
  String get cloudStorageEnabled => 'Облачното хранилище е активирано';

  @override
  String get cloudStorageDisabled => 'Облачното хранилище е деактивирано';

  @override
  String get enableCloudStorage => 'Активиране на облачно хранилище';

  @override
  String get storeAudioOnCloud => 'Съхранявай аудио в облака';

  @override
  String get cloudStorageDialogMessage =>
      'Вашите записи в реално време ще се съхраняват в частно облачно хранилище, докато говорите.';

  @override
  String get storeAudioCloudDescription =>
      'Качва записите ви, докато говорите, за да можете да ги възпроизведете по-късно.';

  @override
  String get downloadingFirmware => 'Изтегляне на фърмуер';

  @override
  String get installingFirmware => 'Инсталиране на фърмуер';

  @override
  String get firmwareUpdateWarning =>
      'Не затваряйте приложението и не изключвайте устройството. Това може да повреди устройството ви.';

  @override
  String get firmwareUpdated => 'Фърмуерът е актуализиран';

  @override
  String restartDeviceToComplete(Object deviceName) {
    return 'Моля, рестартирайте вашия $deviceName, за да завършите актуализацията.';
  }

  @override
  String get yourDeviceIsUpToDate => 'Вашето устройство е актуално';

  @override
  String get currentVersion => 'Текуща версия';

  @override
  String get latestVersion => 'Последна версия';

  @override
  String get whatsNew => 'Какво ново';

  @override
  String get installUpdate => 'Инсталиране на актуализацията';

  @override
  String get updateNow => 'Актуализирай сега';

  @override
  String get updateGuide => 'Ръководство за актуализация';

  @override
  String get checkingForUpdates => 'Проверка за актуализации';

  @override
  String get checkingFirmwareVersion => 'Проверка на версията на фърмуера…';

  @override
  String get firmwareUpdate => 'Актуализация на фърмуера';

  @override
  String get payments => 'Плащания';

  @override
  String get connectPaymentMethodInfo =>
      'Свържете метод на плащане по-долу, за да започнете да получавате плащания за вашите приложения.';

  @override
  String get selectedPaymentMethod => 'Избран метод на плащане';

  @override
  String get availablePaymentMethods => 'Налични методи за плащане';

  @override
  String get activeStatus => 'Активен';

  @override
  String get connectedStatus => 'Свързан';

  @override
  String get notConnectedStatus => 'Не е свързан';

  @override
  String get setActive => 'Задай като активен';

  @override
  String get getPaidThroughStripe => 'Получавайте плащания за продажбите на вашето приложение чрез Stripe';

  @override
  String get monthlyPayouts => 'Месечни плащания';

  @override
  String get monthlyPayoutsDescription =>
      'Получавайте месечни плащания директно в сметката си, когато достигнете \$10 печалби';

  @override
  String get secureAndReliable => 'Сигурно и надеждно';

  @override
  String get stripeSecureDescription =>
      'Stripe осигурява безопасни и навременни преводи на приходите от вашето приложение';

  @override
  String get selectYourCountry => 'Изберете вашата държава';

  @override
  String get countrySelectionPermanent => 'Изборът на държава е постоянен и не може да бъде променен по-късно.';

  @override
  String get byClickingConnectNow => 'Като щракнете върху \"Свържете се сега\", вие се съгласявате с';

  @override
  String get stripeConnectedAccountAgreement => 'Споразумение за свързан акаунт в Stripe';

  @override
  String get errorConnectingToStripe => 'Грешка при свързване със Stripe! Моля, опитайте отново по-късно.';

  @override
  String get connectingYourStripeAccount => 'Свързване на вашия Stripe акаунт';

  @override
  String get stripeOnboardingInstructions =>
      'Моля, завършете процеса на регистрация в Stripe във вашия браузър. Тази страница ще се актуализира автоматично след завършване.';

  @override
  String get failedTryAgain => 'Неуспешно? Опитайте отново';

  @override
  String get illDoItLater => 'Ще го направя по-късно';

  @override
  String get successfullyConnected => 'Успешно свързано!';

  @override
  String get stripeReadyForPayments =>
      'Вашият Stripe акаунт вече е готов да получава плащания. Можете да започнете да печелите от продажбите на приложението си веднага.';

  @override
  String get updateStripeDetails => 'Актуализиране на детайлите на Stripe';

  @override
  String get errorUpdatingStripeDetails =>
      'Грешка при актуализиране на детайлите на Stripe! Моля, опитайте отново по-късно.';

  @override
  String get updatePayPal => 'Актуализиране на PayPal';

  @override
  String get setUpPayPal => 'Настройка на PayPal';

  @override
  String get updatePayPalAccountDetails => 'Актуализирайте данните на вашия PayPal акаунт';

  @override
  String get connectPayPalToReceivePayments =>
      'Свържете вашия PayPal акаунт, за да започнете да получавате плащания за вашите приложения';

  @override
  String get paypalEmail => 'PayPal имейл';

  @override
  String get paypalMeLink => 'PayPal.me връзка';

  @override
  String get stripeRecommendation =>
      'Ако Stripe е наличен във вашата държава, силно препоръчваме да го използвате за по-бързи и лесни плащания.';

  @override
  String get updatePayPalDetails => 'Актуализиране на детайлите на PayPal';

  @override
  String get savePayPalDetails => 'Запазване на детайлите на PayPal';

  @override
  String get pleaseEnterPayPalEmail => 'Моля, въведете вашия PayPal имейл';

  @override
  String get pleaseEnterPayPalMeLink => 'Моля, въведете вашата PayPal.me връзка';

  @override
  String get doNotIncludeHttpInLink => 'Не включвайте http или https или www в връзката';

  @override
  String get pleaseEnterValidPayPalMeLink => 'Моля, въведете валидна PayPal.me връзка';

  @override
  String get pleaseEnterValidEmail => 'Моля, въведете валиден имейл адрес';

  @override
  String get syncingYourRecordings => 'Синхронизиране на записите ви';

  @override
  String get syncYourRecordings => 'Синхронизирай записите си';

  @override
  String get syncNow => 'Синхронизирай сега';

  @override
  String get error => 'Грешка';

  @override
  String get speechSamples => 'Гласови проби';

  @override
  String additionalSampleIndex(String index) {
    return 'Допълнителна проба $index';
  }

  @override
  String durationSeconds(String seconds) {
    return 'Продължителност: $seconds секунди';
  }

  @override
  String get additionalSpeechSampleRemoved => 'Допълнителната гласова проба е премахната';

  @override
  String get consentDataMessage =>
      'С продължаването вашите разговори, записи и лична информация ще бъдат сигурно съхранени на нашите сървъри. Вашите аудиозаписи и транскрипции се обработват от AI услуги на трети страни (включително Deepgram за транскрипция и OpenAI за анализ), за да ви предоставят прозрения, базирани на AI, и да активират всички функции на приложението.';

  @override
  String get tasksEmptyStateMessage => 'Започнете разговор, за да създадете задача.';

  @override
  String get clearChatAction => 'Изчисти чата';

  @override
  String get enableApps => 'Активиране на приложения';

  @override
  String get omiAppName => 'Omi';

  @override
  String get showMore => 'покажи повече ↓';

  @override
  String get showLess => 'покажи по-малко ↑';

  @override
  String get loadingYourRecording => 'Зареждане на записа…';

  @override
  String get photoDiscardedMessage => 'Тази снимка беше отхвърлена, тъй като не е значима.';

  @override
  String get analyzing => 'Анализиране…';

  @override
  String get searchCountries => 'Търсене на държави';

  @override
  String get checkingAppleWatch => 'Проверка на Apple Watch…';

  @override
  String get installOmiOnAppleWatch => 'Инсталирайте Omi на вашия\nApple Watch';

  @override
  String get installOmiOnAppleWatchDescription =>
      'За да използвате Apple Watch с Omi, първо трябва да инсталирате приложението Omi на часовника си.';

  @override
  String get openOmiOnAppleWatch => 'Отворете Omi на вашия\nApple Watch';

  @override
  String get openOmiOnAppleWatchDescription =>
      'Приложението Omi е инсталирано на вашия Apple Watch. Отворете го и натиснете Старт, за да започнете.';

  @override
  String get openWatchApp => 'Отворете приложението Watch';

  @override
  String get iveInstalledAndOpenedTheApp => 'Инсталирах и отворих приложението';

  @override
  String get unableToOpenWatchApp =>
      'Отворете приложението Watch на iPhone. Намерете Omi под „Налични приложения“ и докоснете „Инсталирай“.';

  @override
  String get appleWatchConnectedSuccessfully => 'Apple Watch е свързан успешно!';

  @override
  String get appleWatchNotReachable =>
      'Не успяхме да се свържем с вашия Apple Watch. Отворете Omi на часовника и опитайте отново.';

  @override
  String errorCheckingConnection(String error) {
    return 'Грешка при проверка на връзката: $error';
  }

  @override
  String get muted => 'Заглушено';

  @override
  String get processNow => 'Обработи сега';

  @override
  String get finishedConversation => 'Приключен разговор?';

  @override
  String get stopRecordingConfirmation => 'Да спрете ли записа и да обобщите разговора сега?';

  @override
  String get conversationEndsManually => 'Разговорът ще приключи само ръчно.';

  @override
  String conversationSummarizedAfterMinutes(int minutes, String suffix) {
    return 'Разговорът се обобщава след $minutes минут$suffix без говорене.';
  }

  @override
  String get dontAskAgain => 'Не ме питай отново';

  @override
  String get waitingForTranscriptOrPhotos => 'Изчакване на транскрипция или снимки…';

  @override
  String get noSummaryYet => 'Все още няма резюме';

  @override
  String hints(String text) {
    return 'Съвети: $text';
  }

  @override
  String get testConversationPrompt => 'Тест на подсказка за разговор';

  @override
  String get prompt => 'Подкана';

  @override
  String get result => 'Резултат:';

  @override
  String get compareTranscripts => 'Сравни транскрипции';

  @override
  String get notHelpful => 'Не е полезно';

  @override
  String get exportTasksWithOneTap => 'Експортирайте задачи с едно докосване!';

  @override
  String get inProgress => 'В процес';

  @override
  String get photos => 'Снимки';

  @override
  String get rawData => 'Необработени данни';

  @override
  String get content => 'Съдържание';

  @override
  String get noSummary => 'Няма резюме';

  @override
  String get updateOmiFirmware => 'Актуализиране на фърмуера на Omi';

  @override
  String get anErrorOccurredTryAgain => 'Възникна грешка. Моля, опитайте отново.';

  @override
  String get welcomeBackSimple => 'Добре дошли отново';

  @override
  String get addVocabularyDescription => 'Добавете думи, които Omi трябва да разпознава по време на транскрипция.';

  @override
  String get enterWordsCommaSeparated => 'Въведете думи (разделени със запетая)';

  @override
  String get whenToReceiveDailySummary => 'Кога да получите дневното си резюме';

  @override
  String get checkingNextSevenDays => 'Проверка на следващите 7 дни';

  @override
  String failedToDeleteError(String error) {
    return 'Неуспешно изтриване: $error';
  }

  @override
  String get developerApiKeys => 'API ключове за разработчици';

  @override
  String get noApiKeysCreateOne => 'Няма API ключове. Създайте един, за да започнете.';

  @override
  String get commandRequired => '⌘ е задължителен';

  @override
  String get spaceKey => 'Интервал';

  @override
  String loadMoreRemaining(String count) {
    return 'Зареди още ($count останали)';
  }

  @override
  String wrappedTopPercentUser(String percentile) {
    return 'Топ $percentile% потребител';
  }

  @override
  String get wrappedMinutes => 'минути';

  @override
  String get wrappedConversations => 'разговори';

  @override
  String get wrappedDaysActive => 'активни дни';

  @override
  String get wrappedYouTalkedAbout => 'Говорихте за';

  @override
  String get wrappedActionItems => 'Задачи';

  @override
  String get wrappedTasksCreated => 'създадени задачи';

  @override
  String get wrappedCompleted => 'завършени';

  @override
  String wrappedCompletionRate(String rate) {
    return '$rate% степен на завършване';
  }

  @override
  String get wrappedYourTopDays => 'Вашите топ дни';

  @override
  String get wrappedBestMoments => 'Най-добри моменти';

  @override
  String get wrappedMyBuddies => 'Моите приятели';

  @override
  String get wrappedCouldntStopTalkingAbout => 'Не можех да спра да говоря за';

  @override
  String get wrappedShow => 'СЕРИАЛ';

  @override
  String get wrappedMovie => 'ФИЛМ';

  @override
  String get wrappedBook => 'КНИГА';

  @override
  String get wrappedCelebrity => 'ЗНАМЕНИТОСТ';

  @override
  String get wrappedFood => 'ХРАНА';

  @override
  String get wrappedMovieRecs => 'Филмови препоръки за приятели';

  @override
  String get wrappedBiggest => 'Най-голямо';

  @override
  String get wrappedStruggle => 'Предизвикателство';

  @override
  String get wrappedButYouPushedThrough => 'Но се справихте 💪';

  @override
  String get wrappedWin => 'Победа';

  @override
  String get wrappedYouDidIt => 'Успяхте! 🎉';

  @override
  String get wrappedTopPhrases => 'Топ 5 фрази';

  @override
  String get wrappedMins => 'мин';

  @override
  String get wrappedConvos => 'разговори';

  @override
  String get wrappedDays => 'дни';

  @override
  String get wrappedMyBuddiesLabel => 'МОИТЕ ПРИЯТЕЛИ';

  @override
  String get wrappedObsessionsLabel => 'ОБСЕСИИ';

  @override
  String get wrappedStruggleLabel => 'ПРЕДИЗВИКАТЕЛСТВО';

  @override
  String get wrappedWinLabel => 'ПОБЕДА';

  @override
  String get wrappedTopPhrasesLabel => 'ТОП ФРАЗИ';

  @override
  String get wrappedLetsHitRewind => 'Нека превъртим назад твоята';

  @override
  String get wrappedGenerateMyWrapped => 'Генерирай моя Wrapped';

  @override
  String get wrappedProcessingDefault => 'Обработка…';

  @override
  String get wrappedCreatingYourStory => 'Създаваме твоята\nистория за 2025…';

  @override
  String get wrappedSomethingWentWrong => 'Нещо\nсе обърка';

  @override
  String get wrappedAnErrorOccurred => 'Възникна грешка';

  @override
  String get wrappedTryAgain => 'Опитай отново';

  @override
  String get wrappedNoDataAvailable => 'Няма налични данни';

  @override
  String get wrappedOmiLifeRecap => 'Omi преглед на живота';

  @override
  String get wrappedSwipeUpToBegin => 'Плъзни нагоре за начало';

  @override
  String get wrappedShareText => 'Моята 2025, запомнена от Omi ✨ omi.me/wrapped';

  @override
  String get wrappedFailedToShare => 'Споделянето не успя. Моля, опитайте отново.';

  @override
  String get wrappedFailedToStartGeneration => 'Стартирането на генерирането не успя. Моля, опитайте отново.';

  @override
  String get wrappedStarting => 'Стартиране…';

  @override
  String get wrappedShare => 'Сподели';

  @override
  String get wrappedShareYourWrapped => 'Сподели своя Wrapped';

  @override
  String get wrappedMy2025 => 'Моята 2025';

  @override
  String get wrappedRememberedByOmi => 'запомнена от Omi';

  @override
  String get wrappedMostFunDay => 'Най-забавен';

  @override
  String get wrappedMostProductiveDay => 'Най-продуктивен';

  @override
  String get wrappedMostIntenseDay => 'Най-интензивен';

  @override
  String get wrappedFunniestMoment => 'Най-смешен';

  @override
  String get wrappedMostCringeMoment => 'Най-неудобен';

  @override
  String get wrappedMinutesLabel => 'минути';

  @override
  String get wrappedConversationsLabel => 'разговори';

  @override
  String get wrappedDaysActiveLabel => 'активни дни';

  @override
  String get wrappedTasksGenerated => 'създадени задачи';

  @override
  String get wrappedTasksCompleted => 'завършени задачи';

  @override
  String get wrappedTopFivePhrases => 'Топ 5 фрази';

  @override
  String get wrappedAGreatDay => 'Страхотен ден';

  @override
  String get wrappedGettingItDone => 'Свършване на работата';

  @override
  String get wrappedAChallenge => 'Предизвикателство';

  @override
  String get wrappedAHilariousMoment => 'Смешен момент';

  @override
  String get wrappedThatAwkwardMoment => 'Този неловък момент';

  @override
  String get wrappedYouHadFunnyMoments => 'Имахте забавни моменти тази година!';

  @override
  String get wrappedWeveAllBeenThere => 'Всички сме били там!';

  @override
  String get wrappedFriend => 'Приятел';

  @override
  String get wrappedYourBuddy => 'Твоят приятел!';

  @override
  String get wrappedNotMentioned => 'Не е споменато';

  @override
  String get wrappedTheHardPart => 'Трудната част';

  @override
  String get wrappedPersonalGrowth => 'Личностно развитие';

  @override
  String get wrappedFunDay => 'Забавен';

  @override
  String get wrappedProductiveDay => 'Продуктивен';

  @override
  String get wrappedIntenseDay => 'Интензивен';

  @override
  String get wrappedFunnyMomentTitle => 'Смешен момент';

  @override
  String get wrappedCringeMomentTitle => 'Неловък момент';

  @override
  String get wrappedYouTalkedAboutBadge => 'Говорихте за';

  @override
  String get wrappedCompletedLabel => 'Завършено';

  @override
  String get wrappedMyBuddiesCard => 'Моите приятели';

  @override
  String get wrappedBuddiesLabel => 'ПРИЯТЕЛИ';

  @override
  String get wrappedObsessionsLabelUpper => 'УВЛЕЧЕНИЯ';

  @override
  String get wrappedStruggleLabelUpper => 'БОРБА';

  @override
  String get wrappedWinLabelUpper => 'ПОБЕДА';

  @override
  String get wrappedTopPhrasesLabelUpper => 'ТОП ФРАЗИ';

  @override
  String get wrappedYourHeader => 'Твоите';

  @override
  String get wrappedTopDaysHeader => 'Топ дни';

  @override
  String get wrappedYourTopDaysBadge => 'Твоите топ дни';

  @override
  String get wrappedBestHeader => 'Най-добри';

  @override
  String get wrappedMomentsHeader => 'Моменти';

  @override
  String get wrappedBestMomentsBadge => 'Най-добри моменти';

  @override
  String get wrappedBiggestHeader => 'Най-голям';

  @override
  String get wrappedStruggleHeader => 'Борба';

  @override
  String get wrappedWinHeader => 'Победа';

  @override
  String get wrappedButYouPushedThroughEmoji => 'Но ти се справи 💪';

  @override
  String get wrappedYouDidItEmoji => 'Успя! 🎉';

  @override
  String get wrappedHours => 'часове';

  @override
  String get wrappedActions => 'действия';

  @override
  String get multipleSpeakersDetected => 'Открити са множество говорители';

  @override
  String get multipleSpeakersDescription =>
      'Изглежда, че в записа има множество говорители. Моля, уверете се, че сте на тихо място и опитайте отново.';

  @override
  String get invalidRecordingDetected => 'Открит е невалиден запис';

  @override
  String get notEnoughSpeechDescription => 'Не е открита достатъчно реч. Моля, говорете повече и опитайте отново.';

  @override
  String get speechDurationDescription => 'Моля, уверете се, че говорите поне 5 секунди и не повече от 90.';

  @override
  String get connectionLostDescription =>
      'Връзката беше прекъсната. Моля, проверете интернет връзката си и опитайте отново.';

  @override
  String get howToTakeGoodSample => 'Как да направите добра проба?';

  @override
  String get goodSampleInstructions =>
      '1. Уверете се, че сте на тихо място.\n2. Говорете ясно и естествено.\n3. Уверете се, че устройството ви е в естествена позиция на врата ви.\n\nСлед като бъде създаден, винаги можете да го подобрите или направите отново.';

  @override
  String get noDeviceConnectedUseMic => 'Няма свързано устройство. Ще се използва микрофонът на телефона.';

  @override
  String get doItAgain => 'Направи отново';

  @override
  String get listenToSpeechProfile => 'Слушай моя гласов профил ➡️';

  @override
  String get recognizingOthers => 'Разпознаване на други 👀';

  @override
  String get keepGoingGreat => 'Продължавай, справяш се страхотно';

  @override
  String get somethingWentWrongTryAgain => 'Нещо се обърка! Моля, опитайте отново по-късно.';

  @override
  String get uploadingVoiceProfile => 'Качване на гласовия ви профил….';

  @override
  String get memorizingYourVoice => 'Запаметяване на гласа ви…';

  @override
  String get personalizingExperience => 'Персонализиране на вашето изживяване…';

  @override
  String get keepSpeakingUntil100 => 'Продължавайте да говорите до 100%.';

  @override
  String get greatJobAlmostThere => 'Страхотна работа, почти сте готови';

  @override
  String get soCloseJustLittleMore => 'Съвсем малко остава';

  @override
  String get notificationFrequency => 'Честота на известията';

  @override
  String get controlNotificationFrequency => 'Контролирайте колко често Omi ви изпраща проактивни известия.';

  @override
  String get yourScore => 'Вашият резултат';

  @override
  String get dailyScoreBreakdown => 'Разбивка на дневния резултат';

  @override
  String get todaysScore => 'Днешен резултат';

  @override
  String get tasksCompleted => 'Завършени задачи';

  @override
  String get completionRate => 'Процент на завършване';

  @override
  String get howItWorks => 'Как работи';

  @override
  String get dailyScoreExplanation =>
      'Дневният ви резултат се базира на завършените задачи. Завършете задачите си, за да подобрите резултата!';

  @override
  String get notificationFrequencyDescription =>
      'Контролирайте колко често Omi ви изпраща проактивни известия и напомняния.';

  @override
  String get sliderOff => 'Изкл.';

  @override
  String get sliderMax => 'Макс.';

  @override
  String summaryGeneratedFor(String date) {
    return 'Обобщение генерирано за $date';
  }

  @override
  String get failedToGenerateSummary =>
      'Неуспешно генериране на обобщение. Уверете се, че имате разговори за този ден.';

  @override
  String get recap => 'Резюме';

  @override
  String deleteQuoted(String name) {
    return 'Изтриване на \"$name\"';
  }

  @override
  String moveConversationsTo(int count) {
    return 'Преместване на $count разговора в:';
  }

  @override
  String get noFolder => 'Без папка';

  @override
  String get removeFromAllFolders => 'Премахване от всички папки';

  @override
  String get searchAppsPlaceholder => 'Търсене в 1500+ приложения';

  @override
  String get filters => 'Филтри';

  @override
  String get frequencyOff => 'Изключено';

  @override
  String get frequencyMinimal => 'Минимално';

  @override
  String get frequencyLow => 'Ниско';

  @override
  String get frequencyBalanced => 'Балансирано';

  @override
  String get frequencyHigh => 'Високо';

  @override
  String get frequencyMaximum => 'Максимално';

  @override
  String get frequencyDescOff => 'Без проактивни известия';

  @override
  String get frequencyDescMinimal => 'Само спешни неща, около 1–3 на ден';

  @override
  String get frequencyDescLow => 'Само важните неща, около 3–5 на ден';

  @override
  String get frequencyDescBalanced => 'Полезни предложения, около 5–8 на ден';

  @override
  String get frequencyDescHigh => 'Повече предложения, около 6–9 на ден';

  @override
  String get frequencyDescMaximum => 'Всяка полезна връзка, до 9 на ден';

  @override
  String get clearChatQuestion => 'Изчисти чата?';

  @override
  String get syncingMessages => 'Синхронизиране на съобщенията със сървъра…';

  @override
  String get chatAppsTitle => 'Чат приложения';

  @override
  String get selectApp => 'Избери приложение';

  @override
  String get noChatAppsEnabled =>
      'Няма активирани чат приложения.\nДокоснете \"Активиране на приложения\" за добавяне.';

  @override
  String get disable => 'Деактивирай';

  @override
  String get photoLibrary => 'Фотогалерия';

  @override
  String get chooseFile => 'Избери файл';

  @override
  String get connectAiAssistantsToYourData => 'Свържи AI асистенти към твоите данни';

  @override
  String get oAuth => 'OAuth';

  @override
  String get trackYourGoalsOnHomepage => 'Следи личните си цели на началната страница';

  @override
  String get deleteRecording => 'Изтрий запис';

  @override
  String get thisCannotBeUndone => 'Това действие не може да бъде отменено.';

  @override
  String get sdCard => 'SD Card';

  @override
  String get fromSd => 'От SD';

  @override
  String get limitless => 'Limitless';

  @override
  String get syncingStatus => 'Синхронизиране';

  @override
  String get failedStatus => 'Неуспешно';

  @override
  String etaLabel(String time) {
    return 'Очаквано време: $time';
  }

  @override
  String get phone => 'Телефон';

  @override
  String get cancelSync => 'Отмени синхронизацията';

  @override
  String get cancelSyncMessage => 'Вече изтеглените данни ще бъдат запазени. Можете да продължите по-късно.';

  @override
  String get syncCancelled => 'Синхронизацията е отменена';

  @override
  String get deleteProcessedFiles => 'Изтрий обработените файлове';

  @override
  String get processedFilesDeleted => 'Обработените файлове са изтрити';

  @override
  String get deviceNotResponding => 'Устройството не отговаря. Моля, опитайте отново.';

  @override
  String get sdCardProcessing => 'Обработка на SD карта';

  @override
  String sdCardProcessingMessage(int count) {
    return 'Обработка на $count запис(а). Файловете ще бъдат премахнати от SD картата след това.';
  }

  @override
  String get process => 'Обработи';

  @override
  String get processingFailed => 'Обработката е неуспешна';

  @override
  String get downloadingFromSdCard => 'Изтегляне от SD карта';

  @override
  String conversationsCreated(int count) {
    return '$count създадени разговори';
  }

  @override
  String get internetRequired => 'Необходим е интернет';

  @override
  String get processAudio => 'Обработи аудио';

  @override
  String get start => 'Старт';

  @override
  String get noRecordings => 'Няма записи';

  @override
  String get audioFromOmiWillAppearHere => 'Аудиото от вашето Omi устройство ще се появи тук';

  @override
  String get deleteProcessed => 'Изтрий обработените';

  @override
  String get tryDifferentFilter => 'Опитайте с различен филтър';

  @override
  String get recordings => 'Записи';

  @override
  String get enableRemindersAccess =>
      'Моля, активирайте достъпа до Напомняния в Настройки, за да използвате Apple Напомняния';

  @override
  String todayAtTime(String time) {
    return 'Днес в $time';
  }

  @override
  String yesterdayAtTime(String time) {
    return 'Вчера в $time';
  }

  @override
  String get lessThanAMinute => 'По-малко от минута';

  @override
  String estimatedMinutes(int count) {
    return '~$count минута/минути';
  }

  @override
  String estimatedHours(int count) {
    return '~$count час/часа';
  }

  @override
  String estimatedTimeRemaining(String time) {
    return 'Оставащо време: $time';
  }

  @override
  String get summarizingConversation => 'Обобщаване на разговора…\nТова може да отнеме няколко секунди';

  @override
  String get resummarizingConversation => 'Преобобщаване на разговора…\nТова може да отнеме няколко секунди';

  @override
  String get nothingInterestingRetry => 'Не е намерено нищо интересно,\nискате ли да опитате отново?';

  @override
  String get noSummaryForConversation => 'Няма налично обобщение\nза този разговор.';

  @override
  String get unknownLocation => 'Неизвестно местоположение';

  @override
  String get couldNotLoadMap => 'Картата не може да се зареди';

  @override
  String get triggerConversationIntegration => 'Стартиране на интеграция при създаване на разговор';

  @override
  String get webhookUrlNotSet => 'Webhook URL не е зададен';

  @override
  String get setWebhookUrlInSettings =>
      'Моля, задайте Webhook URL в настройките за разработчици, за да използвате тази функция.';

  @override
  String get sendWebUrl => 'Изпрати уеб връзка';

  @override
  String get sendTranscript => 'Изпрати стенограма';

  @override
  String get sendSummary => 'Изпрати обобщение';

  @override
  String get debugModeDetected => 'Открит е режим за отстраняване на грешки';

  @override
  String get performanceReduced => 'Производителността е намалена 5-10 пъти. Използвайте Release режим.';

  @override
  String autoClosingInSeconds(int seconds) {
    return 'Автоматично затваряне след $secondsс';
  }

  @override
  String get modelRequired => 'Необходим е модел';

  @override
  String get downloadWhisperModel => 'Моля, изтеглете Whisper модел преди запазване.';

  @override
  String get deviceNotCompatible => 'Устройството не е съвместимо';

  @override
  String get deviceRequirements => 'Вашето устройство не отговаря на изискванията за транскрипция на устройството.';

  @override
  String get willLikelyCrash => 'Активирането вероятно ще причини срив или замръзване на приложението.';

  @override
  String get transcriptionSlowerLessAccurate => 'Транскрипцията ще бъде значително по-бавна и по-малко точна.';

  @override
  String get proceedAnyway => 'Продължи въпреки това';

  @override
  String get olderDeviceDetected => 'Открито е по-старо устройство';

  @override
  String get onDeviceSlower => 'Транскрипцията на устройството може да е по-бавна.';

  @override
  String get batteryUsageHigher => 'Консумацията на батерия ще бъде по-висока от облачната транскрипция.';

  @override
  String get considerOmiCloud => 'Помислете за използване на Omi Cloud за по-добра производителност.';

  @override
  String get highResourceUsage => 'Висока консумация на ресурси';

  @override
  String get onDeviceIntensive => 'Транскрипцията на устройството е изчислително интензивна.';

  @override
  String get batteryDrainIncrease => 'Изтощаването на батерията ще се увеличи значително.';

  @override
  String get deviceMayWarmUp => 'Устройството може да се нагрее при продължителна употреба.';

  @override
  String get speedAccuracyLower => 'Скоростта и точността може да бъдат по-ниски от облачните модели.';

  @override
  String get cloudProvider => 'Облачен доставчик';

  @override
  String get viewUsage => 'Преглед на използването';

  @override
  String get localProcessingInfo =>
      'Аудиото се обработва локално. Работи офлайн, по-поверително, но използва повече батерия.';

  @override
  String get model => 'Модел';

  @override
  String get performanceWarning => 'Предупреждение за производителност';

  @override
  String get largeModelWarning =>
      'Този модел е голям и може да срине приложението или да работи много бавно.\n\nПрепоръчва се \"small\" или \"base\".';

  @override
  String get usingNativeIosSpeech => 'Използване на вградено iOS разпознаване на реч';

  @override
  String get noModelDownloadRequired =>
      'Ще се използва вграденият речеви двигател на устройството. Не е необходимо изтегляне на модел.';

  @override
  String get modelReady => 'Моделът е готов';

  @override
  String get redownload => 'Изтегли отново';

  @override
  String get doNotCloseApp => 'Моля, не затваряйте приложението.';

  @override
  String get downloading => 'Изтегляне…';

  @override
  String get downloadModel => 'Изтегляне на модел';

  @override
  String estimatedSize(String size) {
    return 'Прогнозен размер: ~$size MB';
  }

  @override
  String availableSpace(String space) {
    return 'Налично място: $space';
  }

  @override
  String get notEnoughSpace => 'Предупреждение: Няма достатъчно място!';

  @override
  String get download => 'Изтегли';

  @override
  String downloadError(String error) {
    return 'Грешка при изтегляне: $error';
  }

  @override
  String get cancelled => 'Отменено';

  @override
  String get deviceNotCompatibleTitle => 'Устройството не е съвместимо';

  @override
  String get deviceNotMeetRequirements =>
      'Вашето устройство не отговаря на изискванията за транскрипция на устройството.';

  @override
  String get transcriptionSlowerOnDevice => 'Транскрипцията на устройството може да бъде по-бавна на това устройство.';

  @override
  String get computationallyIntensive => 'Транскрипцията на устройството изисква интензивни изчисления.';

  @override
  String get batteryDrainSignificantly => 'Изтощаването на батерията ще се увеличи значително.';

  @override
  String get audioProcessedLocally =>
      'Аудиото се обработва локално. Работи офлайн, по-поверително, но консумира повече батерия.';

  @override
  String get languageLabel => 'Език';

  @override
  String get modelLabel => 'Модел';

  @override
  String get modelTooLargeWarning =>
      'Този модел е голям и може да причини срив на приложението или много бавна работа на мобилни устройства.\n\nПрепоръчва се small или base.';

  @override
  String get nativeEngineNoDownload =>
      'Ще се използва вграденият речеви механизъм на устройството. Не е необходимо изтегляне на модел.';

  @override
  String modelReadyWithName(String model) {
    return 'Моделът е готов ($model)';
  }

  @override
  String get reDownload => 'Изтегли отново';

  @override
  String downloadingModelProgress(String model, String received, String total) {
    return 'Изтегляне на $model: $received / $total MB';
  }

  @override
  String preparingModel(String model) {
    return 'Подготовка на $model…';
  }

  @override
  String downloadErrorWithMessage(String error) {
    return 'Грешка при изтегляне: $error';
  }

  @override
  String estimatedSizeWithValue(String size) {
    return 'Прогнозен размер: ~$size MB';
  }

  @override
  String availableSpaceWithValue(String space) {
    return 'Налично място: $space';
  }

  @override
  String get omiTranscriptionOptimized =>
      'Транскрипцията на живо на Omi е създадена за разговори в реално време и отбелязва кой какво е казал.';

  @override
  String get reset => 'Нулиране';

  @override
  String get useTemplateFrom => 'Използвай шаблон от';

  @override
  String get selectProviderTemplate => 'Изберете шаблон на доставчик…';

  @override
  String get quicklyPopulateResponse => 'Бързо попълване с познат формат на отговор на доставчик';

  @override
  String get quicklyPopulateRequest => 'Бързо попълване с познат формат на заявка на доставчик';

  @override
  String get invalidJsonError => 'Невалиден JSON';

  @override
  String downloadModelWithName(String model) {
    return 'Изтегли модел ($model)';
  }

  @override
  String modelNameWithFile(String model) {
    return 'Модел: $model';
  }

  @override
  String get device => 'Устройство';

  @override
  String get chatAssistantsTitle => 'Чат асистенти';

  @override
  String get permissionReadConversations => 'Четене на разговори';

  @override
  String get permissionReadMemories => 'Четене на спомени';

  @override
  String get permissionReadTasks => 'Четене на задачи';

  @override
  String get permissionCreateConversations => 'Създаване на разговори';

  @override
  String get permissionCreateMemories => 'Създаване на спомени';

  @override
  String get permissionTypeAccess => 'Достъп';

  @override
  String get permissionTypeCreate => 'Създаване';

  @override
  String get permissionTypeTrigger => 'Тригер';

  @override
  String get permissionDescReadConversations => 'Това приложение може да достъпва вашите разговори.';

  @override
  String get permissionDescReadMemories => 'Това приложение може да достъпва вашите спомени.';

  @override
  String get permissionDescReadTasks => 'Това приложение може да достъпва вашите задачи.';

  @override
  String get permissionDescCreateConversations => 'Това приложение може да създава нови разговори.';

  @override
  String get permissionDescCreateMemories => 'Това приложение може да създава нови спомени.';

  @override
  String get realtimeListening => 'Слушане в реално време';

  @override
  String get setupCompleted => 'Завършено';

  @override
  String get pleaseSelectRating => 'Моля, изберете рейтинг';

  @override
  String get writeReviewOptional => 'Напишете отзив (по избор)';

  @override
  String get setupQuestionsIntro => 'Помогнете ни да подобрим Omi, като отговорите на няколко въпроса. 🫶 💜';

  @override
  String get setupQuestionProfession => '1. С какво се занимавате?';

  @override
  String get setupQuestionUsage => '2. Къде планирате да използвате вашия Omi?';

  @override
  String get setupQuestionAge => '3. Каква е вашата възрастова група?';

  @override
  String get setupAnswerAllQuestions => 'Все още не сте отговорили на всички въпроси! 🥺';

  @override
  String get setupSkipHelp => 'Пропусни, не искам да помагам :C';

  @override
  String get professionEntrepreneur => 'Предприемач';

  @override
  String get professionSoftwareEngineer => 'Софтуерен инженер';

  @override
  String get professionProductManager => 'Продуктов мениджър';

  @override
  String get professionExecutive => 'Изпълнителен директор';

  @override
  String get professionSales => 'Продажби';

  @override
  String get professionStudent => 'Студент';

  @override
  String get usageAtWork => 'На работа';

  @override
  String get usageIrlEvents => 'Събития на живо';

  @override
  String get usageOnline => 'Онлайн';

  @override
  String get usageSocialSettings => 'В социални ситуации';

  @override
  String get usageEverywhere => 'Навсякъде';

  @override
  String get customBackendUrlTitle => 'Персонализиран URL на сървъра';

  @override
  String get backendUrlLabel => 'URL на сървъра';

  @override
  String get saveUrlButton => 'Запази URL';

  @override
  String get enterBackendUrlError => 'Моля, въведете URL на сървъра';

  @override
  String get urlMustEndWithSlashError => 'URL трябва да завършва с \"/\"';

  @override
  String get invalidUrlError => 'Моля, въведете валиден URL';

  @override
  String get backendUrlSavedSuccess => 'URL на сървъра е запазен успешно!';

  @override
  String get signInTitle => 'Вход';

  @override
  String get signInButton => 'Вход';

  @override
  String get enterEmailError => 'Моля, въведете вашия имейл';

  @override
  String get invalidEmailError => 'Моля, въведете валиден имейл';

  @override
  String get enterPasswordError => 'Моля, въведете вашата парола';

  @override
  String get passwordMinLengthError => 'Паролата трябва да е поне 8 символа';

  @override
  String get signInSuccess => 'Успешен вход!';

  @override
  String get alreadyHaveAccountLogin => 'Вече имате акаунт? Влезте';

  @override
  String get emailLabel => 'Имейл';

  @override
  String get passwordLabel => 'Парола';

  @override
  String get createAccountTitle => 'Създаване на акаунт';

  @override
  String get nameLabel => 'Име';

  @override
  String get repeatPasswordLabel => 'Повторете паролата';

  @override
  String get signUpButton => 'Регистрация';

  @override
  String get enterNameError => 'Моля, въведете името си';

  @override
  String get passwordsDoNotMatch => 'Паролите не съвпадат';

  @override
  String get signUpSuccess => 'Регистрацията е успешна!';

  @override
  String get loadingKnowledgeGraph => 'Зареждане на графа на знанията…';

  @override
  String get noKnowledgeGraphYet => 'Все още няма граф на знанията';

  @override
  String get buildingKnowledgeGraphFromMemories => 'Изграждане на графа на знанията от спомени…';

  @override
  String get knowledgeGraphWillBuildAutomatically =>
      'Графът на знанията ще се изгради автоматично, когато създавате нови спомени.';

  @override
  String get buildGraphButton => 'Изграждане на граф';

  @override
  String get checkOutMyMemoryGraph => 'Вижте моя граф на паметта!';

  @override
  String get getButton => 'Вземи';

  @override
  String openingApp(String appName) {
    return 'Отваряне на $appName…';
  }

  @override
  String get writeSomething => 'Напишете нещо';

  @override
  String get submitReply => 'Изпрати отговор';

  @override
  String get editYourReply => 'Редактирай отговора';

  @override
  String get replyToReview => 'Отговори на ревюто';

  @override
  String get rateAndReviewThisApp => 'Оценете и рецензирайте това приложение';

  @override
  String get noChangesInReview => 'Няма промени в отзива за актуализиране.';

  @override
  String get cantRateWithoutInternet => 'Не може да оценявате приложението без интернет връзка.';

  @override
  String get appAnalytics => 'Анализ на приложението';

  @override
  String get learnMoreLink => 'научете повече';

  @override
  String get moneyEarned => 'Спечелени пари';

  @override
  String get writeYourReply => 'Напишете вашия отговор…';

  @override
  String get replySentSuccessfully => 'Отговорът е изпратен успешно';

  @override
  String failedToSendReply(String error) {
    return 'Неуспешно изпращане на отговор: $error';
  }

  @override
  String get send => 'Изпрати';

  @override
  String starFilter(int count) {
    return '$count звезда';
  }

  @override
  String get noReviewsFound => 'Няма намерени отзиви';

  @override
  String get editReply => 'Редактиране на отговор';

  @override
  String get reply => 'Отговор';

  @override
  String starFilterLabel(int count) {
    return '$count звезда';
  }

  @override
  String get sharePublicLink => 'Сподели публична връзка';

  @override
  String get connectedKnowledgeData => 'Свързани данни от знания';

  @override
  String get enterName => 'Въведете име';

  @override
  String get goal => 'ЦЕЛ';

  @override
  String get tapToTrackThisGoal => 'Докоснете, за да проследите тази цел';

  @override
  String get tapToSetAGoal => 'Докоснете, за да зададете цел';

  @override
  String get processedConversations => 'Обработени разговори';

  @override
  String get updatedConversations => 'Актуализирани разговори';

  @override
  String get newConversations => 'Нови разговори';

  @override
  String get summaryTemplate => 'Шаблон за резюме';

  @override
  String get suggestedTemplates => 'Предложени шаблони';

  @override
  String get otherTemplates => 'Други шаблони';

  @override
  String get availableTemplates => 'Налични шаблони';

  @override
  String get getCreative => 'Бъдете креативни';

  @override
  String get defaultLabel => 'По подразбиране';

  @override
  String get lastUsedLabel => 'Последно използван';

  @override
  String get setDefaultApp => 'Задаване на приложение по подразбиране';

  @override
  String setDefaultAppContent(String appName) {
    return 'Да зададем $appName като ваше приложение за обобщаване по подразбиране?\n\nТова приложение ще се използва автоматично за всички бъдещи резюмета на разговори.';
  }

  @override
  String get setDefaultButton => 'Задай по подразбиране';

  @override
  String setAsDefaultSuccess(String appName) {
    return '$appName е зададено като приложение за обобщаване по подразбиране';
  }

  @override
  String get createCustomTemplate => 'Създаване на персонализиран шаблон';

  @override
  String get allTemplates => 'Всички шаблони';

  @override
  String failedToInstallApp(String appName) {
    return 'Неуспешно инсталиране на $appName. Моля, опитайте отново.';
  }

  @override
  String errorInstallingApp(String appName, String error) {
    return 'Грешка при инсталиране на $appName: $error';
  }

  @override
  String tagSpeaker(int speakerId) {
    return 'Маркирай говорител $speakerId';
  }

  @override
  String get personNameAlreadyExists => 'Човек с това име вече съществува.';

  @override
  String get selectYouFromList => 'За да маркирате себе си, моля изберете \"Вие\" от списъка.';

  @override
  String get enterPersonsName => 'Въведете име на човека';

  @override
  String get addPerson => 'Добави човек';

  @override
  String tagOtherSegmentsFromSpeaker(int selected, int total) {
    return 'Маркирай други сегменти от този говорител ($selected/$total)';
  }

  @override
  String get tagOtherSegments => 'Маркирай други сегменти';

  @override
  String get managePeople => 'Управлявай хора';

  @override
  String get shareViaSms => 'Споделяне чрез SMS';

  @override
  String get selectContactsToShareSummary => 'Изберете контакти за споделяне на обобщението на разговора';

  @override
  String get searchContactsHint => 'Търсене на контакти';

  @override
  String contactsSelectedCount(int count) {
    return '$count избрани';
  }

  @override
  String get clearAllSelection => 'Изчисти всичко';

  @override
  String get selectContactsToShare => 'Изберете контакти за споделяне';

  @override
  String shareWithContactCount(int count) {
    return 'Споделяне с $count контакт';
  }

  @override
  String shareWithContactsCount(int count) {
    return 'Споделяне с $count контакта';
  }

  @override
  String get contactsPermissionRequired => 'Изисква се разрешение за контакти';

  @override
  String get contactsPermissionRequiredForSms => 'За споделяне чрез SMS е необходимо разрешение за контакти';

  @override
  String get grantContactsPermissionForSms => 'Моля, дайте разрешение за контакти за споделяне чрез SMS';

  @override
  String get noContactsWithPhoneNumbers => 'Не са намерени контакти с телефонни номера';

  @override
  String get noContactsMatchSearch => 'Няма контакти, съответстващи на търсенето';

  @override
  String get failedToLoadContacts => 'Неуспешно зареждане на контакти';

  @override
  String get failedToPrepareConversationForSharing =>
      'Неуспешна подготовка на разговора за споделяне. Моля, опитайте отново.';

  @override
  String get couldNotOpenSmsApp => 'Не можа да се отвори SMS приложението. Моля, опитайте отново.';

  @override
  String heresWhatWeDiscussed(String link) {
    return 'Ето какво обсъдихме: $link';
  }

  @override
  String itemCopiedToClipboard(String item) {
    return '$item копирано в клипборда';
  }

  @override
  String connectingToDeviceName(String deviceName) {
    return 'Свързване с $deviceName';
  }

  @override
  String connectToDeviceName(String deviceName) {
    return 'Свържи се с $deviceName';
  }

  @override
  String get recordingDetails => 'Детайли на записа';

  @override
  String get storageLocationSdCard => 'SD карта';

  @override
  String get storageLocationLimitlessPendant => 'Limitless медальон';

  @override
  String get storageLocationPhone => 'Телефон';

  @override
  String get storageLocationPhoneMemory => 'Телефон (Памет)';

  @override
  String storedOnDevice(String deviceName) {
    return 'Съхранено на $deviceName';
  }

  @override
  String get transferring => 'Прехвърляне…';

  @override
  String get transferRequired => 'Необходимо е прехвърляне';

  @override
  String get downloadingAudioFromSdCard => 'Изтегляне на аудио от SD картата на устройството ви';

  @override
  String get transferRequiredDescription =>
      'Този запис се съхранява на SD картата на вашето устройство. Прехвърлете го на телефона си, за да го слушате или споделите.';

  @override
  String get cancelTransfer => 'Отмени прехвърлянето';

  @override
  String get transferToPhone => 'Прехвърли на телефона';

  @override
  String get privateAndSecureOnDevice => 'Запазено на този телефон';

  @override
  String get recordingInfo => 'Информация за записа';

  @override
  String get transferInProgress => 'Прехвърлянето е в ход…';

  @override
  String get shareRecording => 'Сподели записа';

  @override
  String get deleteRecordingConfirmation => 'Това действие не може да бъде отменено.';

  @override
  String get recordingIdLabel => 'ID на записа';

  @override
  String get dateTimeLabel => 'Дата и час';

  @override
  String get durationLabel => 'Продължителност';

  @override
  String get audioFormatLabel => 'Аудио формат';

  @override
  String get storageLocationLabel => 'Място на съхранение';

  @override
  String get estimatedSizeLabel => 'Приблизителен размер';

  @override
  String get deviceModelLabel => 'Модел на устройството';

  @override
  String get deviceIdLabel => 'ID на устройството';

  @override
  String get statusLabel => 'Статус';

  @override
  String get statusProcessed => 'Обработен';

  @override
  String get statusUnprocessed => 'Необработен';

  @override
  String get transferCompleteMessage => 'Прехвърлянето е завършено! Вече можете да слушате този запис.';

  @override
  String transferFailedMessage(String error) {
    return 'Прехвърлянето е неуспешно: $error';
  }

  @override
  String get transferCancelled => 'Прехвърлянето е отменено';

  @override
  String get bluetoothSyncEnabled => 'Bluetooth синхронизацията е активирана';

  @override
  String get bluetooth => 'Bluetooth';

  @override
  String get bleSpeed => '~30 KB/s чрез BLE';

  @override
  String get bluetoothMethodDescription =>
      'Използва стандартна Bluetooth Low Energy връзка. По-бавно, но не засяга WiFi връзката ви.';

  @override
  String get selected => 'Избрано';

  @override
  String get selectOption => 'Избери';

  @override
  String get lowBatteryAlertTitle => 'Предупреждение за изтощена батерия';

  @override
  String lowBatteryAlertBody(int level) {
    return 'Батерията ви е на $level%. Време е за презареждане! 🔋';
  }

  @override
  String get batteryFullyChargedTitle => 'Omi е напълно зареден';

  @override
  String get batteryFullyChargedBody => 'Вашето устройство Omi е напълно заредено. Можете да го изключите!';

  @override
  String get deviceDisconnectedNotificationTitle => 'Вашето Omi устройство е изключено';

  @override
  String get deviceDisconnectedNotificationBody => 'Моля, свържете се отново, за да продължите да използвате Omi.';

  @override
  String get firmwareUpdateAvailable => 'Налична е актуализация на фърмуера';

  @override
  String firmwareUpdateAvailableDescription(String version) {
    return 'Налична е нова актуализация на фърмуера ($version) за вашето Omi устройство. Искате ли да актуализирате сега?';
  }

  @override
  String get later => 'По-късно';

  @override
  String get appDeletedSuccessfully => 'Приложението е изтрито успешно';

  @override
  String get appDeleteFailed => 'Неуспешно изтриване на приложението. Моля, опитайте отново по-късно.';

  @override
  String get appVisibilityChangedSuccessfully =>
      'Видимостта на приложението е променена успешно. Може да отнеме няколко минути.';

  @override
  String get errorActivatingAppIntegration =>
      'Грешка при активиране на приложението. Ако е интеграционно приложение, уверете се, че настройката е завършена.';

  @override
  String get errorUpdatingAppStatus => 'Възникна грешка при актуализиране на състоянието на приложението.';

  @override
  String get calculatingETA => 'Изчисляване…';

  @override
  String aboutMinutesRemaining(int minutes) {
    return 'Остават около $minutes минути';
  }

  @override
  String get aboutAMinuteRemaining => 'Остава около минута';

  @override
  String get almostDone => 'Почти готово…';

  @override
  String get omiSays => 'Omi казва';

  @override
  String get analyzingYourData => 'Анализиране на вашите данни…';

  @override
  String migratingToProtection(String level) {
    return 'Мигриране към $level защита…';
  }

  @override
  String get noDataToMigrateFinalizing => 'Няма данни за миграция. Завършване…';

  @override
  String migratingItemsProgress(String itemType, int percentage) {
    return 'Мигриране на $itemType… $percentage%';
  }

  @override
  String get allObjectsMigratedFinalizing => 'Всички обекти са мигрирани. Завършване…';

  @override
  String get migrationErrorOccurred => 'Възникна грешка по време на миграцията. Моля, опитайте отново.';

  @override
  String get migrationComplete => 'Миграцията е завършена!';

  @override
  String dataProtectedWithSettings(String level) {
    return 'Вашите данни вече са защитени с новите $level настройки.';
  }

  @override
  String get chatsLowercase => 'чатове';

  @override
  String get dataLowercase => 'данни';

  @override
  String get fallNotificationTitle => 'Ох';

  @override
  String get fallNotificationBody => 'Паднахте ли?';

  @override
  String get importantConversationTitle => 'Важен разговор';

  @override
  String get importantConversationBody =>
      'Току-що проведохте важен разговор. Докоснете, за да споделите резюмето с други.';

  @override
  String get templateName => 'Име на шаблон';

  @override
  String get templateNameHint => 'напр. Екстрактор на задачи от срещи';

  @override
  String get nameMustBeAtLeast3Characters => 'Името трябва да е поне 3 символа';

  @override
  String get conversationPromptHint =>
      'напр. Извлечете задачи, взети решения и ключови изводи от предоставения разговор.';

  @override
  String get pleaseEnterAppPrompt => 'Моля, въведете подсказка за вашето приложение';

  @override
  String get promptMustBeAtLeast10Characters => 'Подсказката трябва да е поне 10 символа';

  @override
  String get anyoneCanDiscoverTemplate => 'Всеки може да открие вашия шаблон';

  @override
  String get onlyYouCanUseTemplate => 'Само вие можете да използвате този шаблон';

  @override
  String get generatingDescription => 'Генериране на описание…';

  @override
  String get creatingAppIcon => 'Създаване на икона…';

  @override
  String get installingApp => 'Инсталиране на приложението…';

  @override
  String get appCreatedAndInstalled => 'Приложението е създадено и инсталирано!';

  @override
  String get appCreatedSuccessfully => 'Приложението е създадено успешно!';

  @override
  String get failedToCreateApp => 'Неуспешно създаване. Моля, опитайте отново.';

  @override
  String get addAppSelectCoreCapability => 'Моля, изберете още една основна способност за вашето приложение';

  @override
  String get addAppSelectPaymentPlan => 'Моля, изберете план за плащане и въведете цена за вашето приложение';

  @override
  String get addAppSelectCapability => 'Моля, изберете поне една способност за вашето приложение';

  @override
  String get addAppSelectLogo => 'Моля, изберете лого за вашето приложение';

  @override
  String get addAppEnterChatPrompt => 'Моля, въведете чат подкана за вашето приложение';

  @override
  String get addAppEnterConversationPrompt => 'Моля, въведете подкана за разговор за вашето приложение';

  @override
  String get addAppSelectTriggerEvent => 'Моля, изберете задействащо събитие за вашето приложение';

  @override
  String get addAppEnterWebhookUrl => 'Моля, въведете webhook URL за вашето приложение';

  @override
  String get addAppSelectCategory => 'Моля, изберете категория за вашето приложение';

  @override
  String get addAppFillRequiredFields => 'Моля, попълнете правилно всички задължителни полета';

  @override
  String get addAppUpdatedSuccess => 'Приложението е актуализирано успешно 🚀';

  @override
  String get addAppUpdateFailed => 'Актуализацията е неуспешна. Опитайте по-късно';

  @override
  String get addAppSubmittedSuccess => 'Приложението е изпратено успешно 🚀';

  @override
  String addAppErrorOpeningFilePicker(String message) {
    return 'Грешка при отваряне на избора на файлове: $message';
  }

  @override
  String addAppErrorSelectingImage(String error) {
    return 'Грешка при избор на изображение: $error';
  }

  @override
  String get addAppPhotosPermissionDenied => 'Разрешението за снимки е отказано. Разрешете достъп до снимки';

  @override
  String get addAppErrorSelectingImageRetry => 'Грешка при избор на изображение. Опитайте отново.';

  @override
  String addAppErrorSelectingThumbnail(String error) {
    return 'Грешка при избор на миниатюра: $error';
  }

  @override
  String get addAppErrorSelectingThumbnailRetry => 'Грешка при избор на миниатюра. Опитайте отново.';

  @override
  String get addAppCapabilityConflictWithPersona => 'Други способности не могат да бъдат избрани с Persona';

  @override
  String get addAppPersonaConflictWithCapabilities => 'Persona не може да бъде избрана с други способности';

  @override
  String get paymentFailedToFetchCountries => 'Неуспешно извличане на поддържани държави. Опитайте по-късно.';

  @override
  String get paymentFailedToSetDefault => 'Неуспешно задаване на метод за плащане по подразбиране. Опитайте по-късно.';

  @override
  String get paymentFailedToSavePaypal => 'Неуспешно запазване на PayPal данни. Опитайте по-късно.';

  @override
  String get paypalEmailHint => 'nik@example.com';

  @override
  String get paypalMeLinkHint => 'paypal.me/nik';

  @override
  String get paymentMethodStripe => 'Stripe';

  @override
  String get paymentMethodPayPal => 'PayPal';

  @override
  String get paymentStatusActive => 'Активен';

  @override
  String get paymentStatusConnected => 'Свързан';

  @override
  String get paymentStatusNotConnected => 'Несвързан';

  @override
  String get paymentAppCost => 'Цена на приложение';

  @override
  String get paymentEnterValidAmount => 'Моля, въведете валидна сума';

  @override
  String get paymentEnterAmountGreaterThanZero => 'Моля, въведете сума по-голяма от 0';

  @override
  String get paymentPlan => 'План за плащане';

  @override
  String get paymentNoneSelected => 'Нищо не е избрано';

  @override
  String get aiGenPleaseEnterDescription => 'Моля, въведете описание за вашето приложение';

  @override
  String get aiGenCreatingAppIcon => 'Създаване на икона на приложението…';

  @override
  String aiGenErrorOccurredWithDetails(String message) {
    return 'Възникна грешка: $message';
  }

  @override
  String get aiGenAppCreatedSuccessfully => 'Приложението е създадено успешно!';

  @override
  String get aiGenFailedToCreateApp => 'Неуспешно създаване на приложение';

  @override
  String get aiGenErrorWhileCreatingApp => 'Възникна грешка при създаването на приложението';

  @override
  String get aiGenFailedToGenerateApp => 'Неуспешно генериране на приложение. Моля, опитайте отново.';

  @override
  String get aiGenFailedToRegenerateIcon => 'Неуспешно регенериране на иконата';

  @override
  String get aiGenPleaseGenerateAppFirst => 'Моля, първо генерирайте приложение';

  @override
  String get nextButton => 'Напред';

  @override
  String get connectOmiDevice => 'Свържете Omi устройство';

  @override
  String planSwitchingDescriptionWithTitle(String title) {
    return 'Превключвате вашия Unlimited план към $title.';
  }

  @override
  String get planUpgradeScheduledMessage =>
      'Надграждането е планирано! Вашият месечен план продължава до края на периода за фактуриране, след което автоматично преминава към годишен.';

  @override
  String get couldNotSchedulePlanChange => 'Не можахме да планираме промяна на плана. Моля, опитайте отново.';

  @override
  String get subscriptionReactivatedDefault =>
      'Вашият абонамент е активиран отново! Без такса сега - ще бъдете таксувани в края на текущия период.';

  @override
  String get subscriptionSuccessfulCharged => 'Абонаментът е успешен! Таксувани сте за новия период на фактуриране.';

  @override
  String get couldNotProcessSubscription => 'Не можахме да обработим абонамента. Моля, опитайте отново.';

  @override
  String get couldNotLaunchUpgradePage => 'Не можахме да отворим страницата за надграждане. Моля, опитайте отново.';

  @override
  String get transcriptionJsonPlaceholder => 'Поставете вашата JSON конфигурация тук…';

  @override
  String get transcriptionSourceOmi => 'Omi';

  @override
  String get pricePlaceholder => '0.00';

  @override
  String importErrorOpeningFilePicker(String message) {
    return 'Грешка при отваряне на избирача на файлове: $message';
  }

  @override
  String importErrorGeneric(String error) {
    return 'Грешка: $error';
  }

  @override
  String get mergeConversationsSuccessTitle => 'Разговорите са обединени успешно';

  @override
  String mergeConversationsSuccessBody(int count) {
    return '$count разговора бяха обединени успешно';
  }

  @override
  String get actionItemReminderTitle => 'Напомняне от Omi';

  @override
  String deviceDisconnectedTitle(String deviceName) {
    return '$deviceName е изключен';
  }

  @override
  String deviceDisconnectedBody(String deviceName) {
    return 'Моля, свържете се отново, за да продължите да използвате вашето $deviceName.';
  }

  @override
  String get onboardingSignIn => 'Вход';

  @override
  String get onboardingYourName => 'Вашето име';

  @override
  String get onboardingLanguage => 'Език';

  @override
  String get onboardingPermissions => 'Разрешения';

  @override
  String get onboardingComplete => 'Завършено';

  @override
  String get onboardingWelcomeToOmi => 'Добре дошли в Omi';

  @override
  String get onboardingTellUsAboutYourself => 'Разкажете ни за себе си';

  @override
  String get onboardingYoureAllSet => 'Всичко е готово';

  @override
  String get searchTranscriptOrSummary => 'Търсене в транскрипция или резюме';

  @override
  String get appNotAvailable => 'Опа! Изглежда, че приложението, което търсите, не е налично.';

  @override
  String get failedToConnectTodoist => 'Неуспешно свързване с Todoist';

  @override
  String get failedToConnectAsana => 'Неуспешно свързване с Asana';

  @override
  String get failedToConnectGoogleTasks => 'Неуспешно свързване с Google Tasks';

  @override
  String get failedToConnectClickUp => 'Неуспешно свързване с ClickUp';

  @override
  String failedToConnectServiceWithError(String serviceName, String error) {
    return 'Неуспешно свързване с $serviceName: $error';
  }

  @override
  String get successfullyConnectedTodoist => 'Успешно свързване с Todoist!';

  @override
  String get failedToConnectTodoistRetry => 'Неуспешно свързване с Todoist. Моля, опитайте отново.';

  @override
  String get successfullyConnectedAsana => 'Успешно свързване с Asana!';

  @override
  String get failedToConnectAsanaRetry => 'Неуспешно свързване с Asana. Моля, опитайте отново.';

  @override
  String get successfullyConnectedGoogleTasks => 'Успешно свързване с Google Tasks!';

  @override
  String get failedToConnectGoogleTasksRetry => 'Неуспешно свързване с Google Tasks. Моля, опитайте отново.';

  @override
  String get successfullyConnectedClickUp => 'Успешно свързване с ClickUp!';

  @override
  String get failedToConnectClickUpRetry => 'Неуспешно свързване с ClickUp. Моля, опитайте отново.';

  @override
  String get successfullyConnectedNotion => 'Успешно свързване с Notion!';

  @override
  String get failedToRefreshNotionStatus => 'Неуспешно обновяване на състоянието на връзката с Notion.';

  @override
  String get successfullyConnectedGoogle => 'Успешно свързване с Google!';

  @override
  String get failedToRefreshGoogleStatus => 'Неуспешно обновяване на състоянието на връзката с Google.';

  @override
  String get successfullyConnectedWhoop => 'Успешно свързване с Whoop!';

  @override
  String get failedToRefreshWhoopStatus => 'Неуспешно обновяване на състоянието на връзката с Whoop.';

  @override
  String get successfullyConnectedGitHub => 'Успешно свързване с GitHub!';

  @override
  String get failedToRefreshGitHubStatus => 'Неуспешно обновяване на състоянието на връзката с GitHub.';

  @override
  String get authFailedToSignInWithGoogle => 'Неуспешно влизане с Google, моля опитайте отново.';

  @override
  String get authenticationFailed => 'Удостоверяването е неуспешно. Моля, опитайте отново.';

  @override
  String get authFailedToSignInWithApple => 'Неуспешно влизане с Apple, моля опитайте отново.';

  @override
  String get authAppleSignInFailedUseGoogle => 'Влизането с Apple не успя. Опитайте отново или продължете с Google.';

  @override
  String get authFailedToRetrieveToken => 'Неуспешно извличане на Firebase токен, моля опитайте отново.';

  @override
  String get authUnexpectedErrorFirebase => 'Неочаквана грешка при влизане, грешка на Firebase, моля опитайте отново.';

  @override
  String get authUnexpectedError => 'Неочаквана грешка при влизане, моля опитайте отново';

  @override
  String get accountSignInMethods => 'Начини за вход';

  @override
  String get accountAddSignInMethod => 'Добавяне на начин за вход';

  @override
  String get accountAddSignInMethodDetails =>
      'Добавете начин за вход в този акаунт в Omi. Планът, записите и интеграциите ви остават в този акаунт.';

  @override
  String get accountSignInConflictTitle => 'Този начин за вход е свързан с друг акаунт';

  @override
  String get accountSignInConflictDetails =>
      'Все още сте влезли в този акаунт. Всеки акаунт в Omi запазва своя план, записи и интеграции.';

  @override
  String get accountSignInMethodAdded => 'Начинът за вход е добавен';

  @override
  String get authFailedToLinkGoogle => 'Неуспешно свързване с Google, моля опитайте отново.';

  @override
  String get authFailedToLinkApple => 'Неуспешно свързване с Apple, моля опитайте отново.';

  @override
  String get onboardingBluetoothRequired => 'За свързване с вашето устройство е необходимо разрешение за Bluetooth.';

  @override
  String get onboardingBluetoothDeniedSystemPrefs =>
      'Разрешението за Bluetooth е отказано. Моля, дайте разрешение в Системни настройки.';

  @override
  String onboardingBluetoothStatusCheckPrefs(String status) {
    return 'Състояние на разрешението за Bluetooth: $status. Моля, проверете Системни настройки.';
  }

  @override
  String onboardingFailedCheckBluetooth(String error) {
    return 'Неуспешна проверка на разрешението за Bluetooth: $error';
  }

  @override
  String get onboardingNotificationDeniedSystemPrefs =>
      'Разрешението за известия е отказано. Моля, дайте разрешение в Системни настройки.';

  @override
  String get onboardingNotificationDeniedNotifications =>
      'Разрешението за известия е отказано. Моля, дайте разрешение в Системни настройки > Известия.';

  @override
  String onboardingNotificationStatusCheckPrefs(String status) {
    return 'Състояние на разрешението за известия: $status. Моля, проверете Системни настройки.';
  }

  @override
  String onboardingFailedCheckNotification(String error) {
    return 'Неуспешна проверка на разрешението за известия: $error';
  }

  @override
  String get onboardingLocationGrantInSettings =>
      'Моля, дайте разрешение за местоположение в Настройки > Поверителност и сигурност > Услуги за местоположение';

  @override
  String get onboardingMicrophoneRequired => 'За запис е необходимо разрешение за микрофон.';

  @override
  String get onboardingMicrophoneDenied =>
      'Разрешението за микрофон е отказано. Моля, дайте разрешение в Системни настройки > Поверителност и сигурност > Микрофон.';

  @override
  String onboardingMicrophoneStatusCheckPrefs(String status) {
    return 'Състояние на разрешението за микрофон: $status. Моля, проверете Системни настройки.';
  }

  @override
  String onboardingFailedCheckMicrophone(String error) {
    return 'Неуспешна проверка на разрешението за микрофон: $error';
  }

  @override
  String get onboardingScreenCaptureRequired =>
      'За запис на системен звук е необходимо разрешение за заснемане на екран.';

  @override
  String get onboardingScreenCaptureDenied =>
      'Разрешението за заснемане на екран е отказано. Моля, дайте разрешение в Системни настройки > Поверителност и сигурност > Запис на екран.';

  @override
  String onboardingScreenCaptureStatusCheckPrefs(String status) {
    return 'Състояние на разрешението за заснемане на екран: $status. Моля, проверете Системни настройки.';
  }

  @override
  String onboardingFailedCheckScreenCapture(String error) {
    return 'Неуспешна проверка на разрешението за заснемане на екран: $error';
  }

  @override
  String get onboardingAccessibilityRequired =>
      'За откриване на срещи в браузъра е необходимо разрешение за достъпност.';

  @override
  String onboardingAccessibilityStatusCheckPrefs(String status) {
    return 'Състояние на разрешението за достъпност: $status. Моля, проверете Системни настройки.';
  }

  @override
  String onboardingFailedCheckAccessibility(String error) {
    return 'Неуспешна проверка на разрешението за достъпност: $error';
  }

  @override
  String get msgCameraNotAvailable => 'Заснемането с камера не е налично на тази платформа';

  @override
  String get msgCameraPermissionDenied => 'Достъпът до камерата е отказан. Моля, разрешете достъп до камерата';

  @override
  String msgCameraAccessError(String error) {
    return 'Грешка при достъп до камерата: $error';
  }

  @override
  String get msgPhotoError => 'Грешка при заснемане на снимка. Моля, опитайте отново.';

  @override
  String get msgMaxImagesLimit => 'Можете да изберете най-много 4 изображения';

  @override
  String msgFilePickerError(String error) {
    return 'Грешка при отваряне на избирача на файлове: $error';
  }

  @override
  String msgSelectImagesError(String error) {
    return 'Грешка при избиране на изображения: $error';
  }

  @override
  String get msgPhotosPermissionDenied =>
      'Достъпът до снимки е отказан. Моля, разрешете достъп до снимки, за да изберете изображения';

  @override
  String get msgSelectImagesGenericError => 'Грешка при избиране на изображения. Моля, опитайте отново.';

  @override
  String get msgMaxFilesLimit => 'Можете да изберете най-много 4 файла';

  @override
  String msgSelectFilesError(String error) {
    return 'Грешка при избиране на файлове: $error';
  }

  @override
  String get msgSelectFilesGenericError => 'Грешка при избиране на файлове. Моля, опитайте отново.';

  @override
  String get msgUploadFileFailed => 'Качването на файла се провали, моля опитайте отново по-късно';

  @override
  String get msgReadingMemories => 'Четене на вашите спомени…';

  @override
  String get msgLearningMemories => 'Учене от вашите спомени…';

  @override
  String get msgUploadAttachedFileFailed => 'Качването на прикачения файл се провали.';

  @override
  String captureRecordingError(String error) {
    return 'Възникна грешка по време на записа: $error';
  }

  @override
  String captureRecordingStoppedDisplayIssue(String reason) {
    return 'Записът спря: $reason. Може да се наложи да свържете отново външните дисплеи или да рестартирате записа.';
  }

  @override
  String get captureMicrophonePermissionRequired => 'Изисква се разрешение за микрофон';

  @override
  String get captureMicrophonePermissionInSystemPreferences => 'Дайте разрешение за микрофон в Системни предпочитания';

  @override
  String get captureScreenRecordingPermissionRequired => 'Изисква се разрешение за запис на екрана';

  @override
  String get captureDisplayDetectionFailed => 'Откриването на дисплея е неуспешно. Записът е спрян.';

  @override
  String get devModeInvalidAudioBytesWebhookUrl => 'Невалиден URL адрес на уебхук за аудио байтове';

  @override
  String get devModeInvalidRealtimeTranscriptWebhookUrl =>
      'Невалиден URL адрес на уебхук за транскрипция в реално време';

  @override
  String get devModeInvalidConversationCreatedWebhookUrl => 'Невалиден URL адрес на уебхук за създаден разговор';

  @override
  String get devModeInvalidDaySummaryWebhookUrl => 'Невалиден URL адрес на уебхук за дневно обобщение';

  @override
  String get devModeSettingsSaved => 'Настройките са запазени!';

  @override
  String get voiceFailedToTranscribe => 'Неуспешно транскрибиране на аудио';

  @override
  String get pdfTranscriptExport => 'Експорт на транскрипт';

  @override
  String get pdfConversationExport => 'Експорт на разговор';

  @override
  String pdfTitleLabel(String title) {
    return 'Заглавие: $title';
  }

  @override
  String get conversationNewIndicator => 'Нов';

  @override
  String conversationPhotosCount(int count) {
    return '$count снимки';
  }

  @override
  String get mergingStatus => 'Сливане…';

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
    return '$count дни';
  }

  @override
  String timeDaysAndHours(int days, int hours) {
    return '$days дни $hours часа';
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
  String get moveToFolder => 'Преместване в папка';

  @override
  String get noFoldersAvailable => 'Няма налични папки';

  @override
  String get newFolder => 'Нова папка';

  @override
  String get color => 'Цвят';

  @override
  String get waitingForDevice => 'Изчаква се устройство…';

  @override
  String get saySomething => 'Кажете нещо…';

  @override
  String get initialisingSystemAudio => 'Инициализиране на системното аудио';

  @override
  String get stopRecording => 'Спиране на записа';

  @override
  String get continueRecording => 'Продължаване на записа';

  @override
  String get initialisingRecorder => 'Инициализиране на записващото устройство';

  @override
  String get pauseRecording => 'Пауза на записа';

  @override
  String get resumeRecording => 'Възобновяване на записа';

  @override
  String get noDailyRecapsYet => 'Все още няма дневни обобщения';

  @override
  String get dailyRecapsDescription => 'Вашите дневни обобщения ще се появят тук, след като бъдат генерирани';

  @override
  String largeTimeGapDetected(String gap) {
    return 'Открита е голяма времева разлика ($gap)';
  }

  @override
  String largeTimeGapsDetected(String gaps) {
    return 'Открити са големи времеви разлики ($gaps)';
  }

  @override
  String get appleHealthNotAvailable => 'Apple Health не е налично на това устройство';

  @override
  String get downloadAudio => 'Изтегляне на аудио';

  @override
  String get audioDownloadSuccess => 'Аудиото е изтеглено успешно';

  @override
  String get audioDownloadFailed => 'Неуспешно изтегляне на аудио';

  @override
  String get downloadingAudio => 'Изтегляне на аудио…';

  @override
  String get shareAudio => 'Споделяне на аудио';

  @override
  String get preparingAudio => 'Подготовка на аудио';

  @override
  String get gettingAudioFiles => 'Получаване на аудио файлове…';

  @override
  String get downloadingAudioProgress => 'Изтегляне на аудио';

  @override
  String get processingAudio => 'Обработка на аудио';

  @override
  String get combiningAudioFiles => 'Комбиниране на аудио файлове…';

  @override
  String get audioReady => 'Аудиото е готово';

  @override
  String get openingShareSheet => 'Отваряне на страницата за споделяне…';

  @override
  String get audioShareFailed => 'Споделянето е неуспешно';

  @override
  String get dailyRecaps => 'Дневни резюмета';

  @override
  String get removeFilter => 'Премахни филтъра';

  @override
  String get categoryConversationAnalysis => 'Анализ на разговори';

  @override
  String get categoryHealth => 'Здраве';

  @override
  String get categoryEducation => 'Образование';

  @override
  String get categoryCommunication => 'Комуникация';

  @override
  String get categoryEmotionalSupport => 'Емоционална подкрепа';

  @override
  String get categoryProductivity => 'Продуктивност';

  @override
  String get categoryEntertainment => 'Забавление';

  @override
  String get categoryFinancial => 'Финанси';

  @override
  String get categoryTravel => 'Пътуване';

  @override
  String get categorySafety => 'Безопасност';

  @override
  String get categoryShopping => 'Пазаруване';

  @override
  String get categorySocial => 'Социални';

  @override
  String get categoryNews => 'Новини';

  @override
  String get categoryUtilities => 'Инструменти';

  @override
  String get categoryOther => 'Други';

  @override
  String get capabilityChat => 'Чат';

  @override
  String get capabilityConversations => 'Разговори';

  @override
  String get capabilityExternalIntegration => 'Външна интеграция';

  @override
  String get capabilityNotification => 'Известие';

  @override
  String get triggerAudioBytes => 'Аудио байтове';

  @override
  String get triggerConversationCreation => 'Създаване на разговор';

  @override
  String get triggerTranscriptProcessed => 'Обработен транскрипт';

  @override
  String get actionCreateConversations => 'Създаване на разговори';

  @override
  String get actionCreateMemories => 'Създаване на спомени';

  @override
  String get actionReadConversations => 'Четене на разговори';

  @override
  String get actionReadMemories => 'Четене на спомени';

  @override
  String get actionReadTasks => 'Четене на задачи';

  @override
  String get scopeUserName => 'Потребителско име';

  @override
  String get scopeUserFacts => 'Факти за потребителя';

  @override
  String get scopeUserConversations => 'Разговори на потребителя';

  @override
  String get scopeUserChat => 'Чат на потребителя';

  @override
  String get capabilitySummary => 'Резюме';

  @override
  String get capabilityFeatured => 'Препоръчани';

  @override
  String get capabilityTasks => 'Задачи';

  @override
  String get capabilityIntegrations => 'Интеграции';

  @override
  String get categoryProductivityLifestyle => 'Продуктивност и начин на живот';

  @override
  String get categorySocialEntertainment => 'Социални и забавление';

  @override
  String get categoryProductivityTools => 'Инструменти за продуктивност';

  @override
  String get categoryPersonalWellness => 'Лично благосъстояние';

  @override
  String get rating => 'Рейтинг';

  @override
  String get categories => 'Категории';

  @override
  String get sortBy => 'Сортиране';

  @override
  String get highestRating => 'Най-висок рейтинг';

  @override
  String get lowestRating => 'Най-нисък рейтинг';

  @override
  String get resetFilters => 'Нулиране на филтрите';

  @override
  String get applyFilters => 'Прилагане на филтрите';

  @override
  String get mostInstalls => 'Най-много инсталации';

  @override
  String get couldNotOpenUrl => 'Не можа да се отвори URL адресът. Моля, опитайте отново.';

  @override
  String get newTask => 'Нова задача';

  @override
  String get viewAll => 'Виж всички';

  @override
  String get expand => 'Разгъни';

  @override
  String get addTask => 'Добавяне на задача';

  @override
  String get addMcpServer => 'Добавяне на MCP сървър';

  @override
  String get connectExternalAiTools => 'Свързване на външни AI инструменти';

  @override
  String get mcpServerUrl => 'MCP Server URL';

  @override
  String mcpServerConnected(int count) {
    return '$count инструмента свързани успешно';
  }

  @override
  String get mcpSignInNeeded => 'Тази връзка изисква ново влизане.';

  @override
  String get mcpConnectionFailed => 'Неуспешно свързване с MCP сървър';

  @override
  String get authorizingMcpServer => 'Упълномощаване…';

  @override
  String get whereDidYouHearAboutOmi => 'Как ни намерихте?';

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
  String get friendWordOfMouth => 'Приятел';

  @override
  String get otherSource => 'Друго';

  @override
  String get pleaseSpecify => 'Моля, уточнете';

  @override
  String get event => 'Събитие';

  @override
  String get coworker => 'Колега';

  @override
  String get linkedIn => 'LinkedIn';

  @override
  String get appStore => 'App Store';

  @override
  String get googleSearch => 'Google Search';

  @override
  String get audioPlaybackUnavailable => 'Аудио файлът не е наличен за възпроизвеждане';

  @override
  String get audioPlaybackFailed => 'Не може да се възпроизведе аудиото. Файлът може да е повреден или липсващ.';

  @override
  String get connectionGuide => 'Ръководство за свързване';

  @override
  String get iveDoneThis => 'Направих го';

  @override
  String get pairNewDevice => 'Сдвояване на ново устройство';

  @override
  String get dontSeeYourDevice => 'Не виждате устройството си?';

  @override
  String get reportAnIssue => 'Докладване на проблем';

  @override
  String get pairingTitleOmi => 'Включете Omi';

  @override
  String get pairingDescOmi =>
      'Натиснете бутона, докато Omi вибрира. Червената светлина означава, че е включен и готов за сдвояване.';

  @override
  String get pairingTitleOmiDevkit => 'Поставете Omi DevKit в режим на сдвояване';

  @override
  String get pairingDescOmiDevkit =>
      'Натиснете бутона веднъж, за да включите. Светодиодът ще мига в лилаво в режим на сдвояване.';

  @override
  String get pairingTitleOmiGlass => 'Включете Omi Glass';

  @override
  String get pairingDescOmiGlass => 'Натиснете и задръжте страничния бутон за 3 секунди, за да включите.';

  @override
  String get pairingTitlePlaudNote => 'Поставете Plaud Note в режим на сдвояване';

  @override
  String get pairingDescPlaudNote =>
      'Натиснете и задръжте страничния бутон за 2 секунди. Червеният светодиод ще мига, когато е готов за сдвояване.';

  @override
  String get pairingTitleBee => 'Поставете Bee в режим на сдвояване';

  @override
  String get pairingDescBee =>
      'Натиснете бутона 5 пъти последователно. Светлината ще започне да мига в синьо и зелено.';

  @override
  String get pairingTitleLimitless => 'Поставете Limitless в режим на сдвояване';

  @override
  String get pairingDescLimitless =>
      'Когато свети индикатор, натиснете веднъж, след това натиснете и задръжте, докато устройството покаже розова светлина, след което отпуснете.';

  @override
  String get pairingTitleFriendPendant => 'Поставете Friend Pendant в режим на сдвояване';

  @override
  String get pairingDescFriendPendant =>
      'Натиснете бутона на медальона, за да го включите. Той ще влезе в режим на сдвояване автоматично.';

  @override
  String get pairingTitleFieldy => 'Поставете Fieldy в режим на сдвояване';

  @override
  String get pairingDescFieldy => 'Натиснете и задръжте устройството, докато се появи светлината, за да го включите.';

  @override
  String get pairingTitleAppleWatch => 'Свържете Apple Watch';

  @override
  String get pairingDescAppleWatch =>
      'Инсталирайте и отворете приложението Omi на вашия Apple Watch, след което натиснете Свързване в приложението.';

  @override
  String get pairingTitleNeoOne => 'Поставете Neo One в режим на сдвояване';

  @override
  String get pairingDescNeoOne =>
      'Натиснете и задръжте бутона за захранване, докато светодиодът мигне. Устройството ще бъде видимо.';

  @override
  String get downloadingFromDevice => 'Изтегляне от устройството';

  @override
  String get reconnectingToInternet => 'Повторно свързване с интернет…';

  @override
  String uploadingToCloud(int current, int total) {
    return 'Качване на $current от $total';
  }

  @override
  String get processingOnServer => 'Обработка на сървъра…';

  @override
  String processingOnServerProgress(int current, int total) {
    return 'Обработка… $current/$total сегмента';
  }

  @override
  String get processedStatus => 'Обработено';

  @override
  String get corruptedStatus => 'Повредено';

  @override
  String nPending(int count) {
    return '$count в изчакване';
  }

  @override
  String nProcessed(int count) {
    return '$count обработени';
  }

  @override
  String get synced => 'Синхронизирано';

  @override
  String get noPendingRecordings => 'Няма записи в изчакване';

  @override
  String get noProcessedRecordings => 'Все още няма обработени записи';

  @override
  String get pending => 'В изчакване';

  @override
  String whatsNewInVersion(String version) {
    return 'Какво ново във $version';
  }

  @override
  String get addToYourTaskList => 'Добавяне към списъка ви със задачи?';

  @override
  String get failedToCreateShareLink => 'Неуспешно създаване на линк за споделяне';

  @override
  String get deleteGoal => 'Изтриване на целта';

  @override
  String get deviceUpToDate => 'Устройството ви е актуално';

  @override
  String get wifiConfiguration => 'WiFi конфигурация';

  @override
  String get wifiConfigurationSubtitle => 'Въведете данните за WiFi, за да може устройството да изтегли фърмуера.';

  @override
  String get networkNameSsid => 'Име на мрежата (SSID)';

  @override
  String get enterWifiNetworkName => 'Въведете името на WiFi мрежата';

  @override
  String get enterWifiPassword => 'Въведете парола за WiFi';

  @override
  String get appIconLabel => 'App Icon';

  @override
  String get onboardingWhatIKnowAboutYouTitle => 'Ето какво знам за теб';

  @override
  String get onboardingWhatIKnowAboutYouDescription => 'Тази карта се обновява, докато Omi учи от вашите разговори.';

  @override
  String get apiEnvironment => 'API среда';

  @override
  String get production => 'Продукция';

  @override
  String get staging => 'Тестова среда';

  @override
  String get switchRequiresRestart => 'Превключването изисква рестартиране на приложението';

  @override
  String get switchApiConfirmTitle => 'Превключване на API среда';

  @override
  String switchApiConfirmBody(String environment) {
    return 'Превключване към $environment? Ще трябва да затворите и отворите отново приложението, за да влязат в сила промените.';
  }

  @override
  String get switchAndRestart => 'Превключи';

  @override
  String get stagingDisclaimer =>
      'Тестовата среда може да е нестабилна, с непостоянна производителност и данните могат да бъдат загубени. Само за тестване.';

  @override
  String get apiEnvSavedRestartRequired =>
      'Запазено. Затворете и отворете отново приложението, за да приложите промените.';

  @override
  String get shared => 'Споделено';

  @override
  String get onlyYouCanSeeConversation => 'Само вие можете да видите този разговор';

  @override
  String get anyoneWithLinkCanView => 'Всеки с връзката може да преглежда';

  @override
  String get tasksCleanTodayTitle => 'Да изчистим днешните задачи?';

  @override
  String get tasksCleanTodayMessage => 'Това само ще премахне крайните срокове';

  @override
  String get tasksOverdue => 'Просрочени';

  @override
  String get phoneCallsWithOmi => 'Телефонни обаждания с Omi';

  @override
  String get phoneCallsSubtitle => 'Обаждайте се с транскрипция в реално време';

  @override
  String get phoneSetupStep1Title => 'Потвърдете телефонния си номер';

  @override
  String get phoneSetupStep1Subtitle => 'Ще ви се обадим, за да потвърдим, че е ваш';

  @override
  String get phoneSetupStep2Title => 'Въведете код за потвърждение';

  @override
  String get phoneSetupStep2Subtitle => 'Кратък код, който ще въведете по време на обаждането';

  @override
  String get phoneSetupStep3Title => 'Започнете да се обаждате на контактите си';

  @override
  String get phoneSetupStep3Subtitle => 'С вградена транскрипция на живо';

  @override
  String get phoneGetStarted => 'Започнете';

  @override
  String get callRecordingConsentDisclaimer =>
      'Записването на обаждания може да изисква съгласие във вашата юрисдикция';

  @override
  String get enterYourNumber => 'Въведете номера си';

  @override
  String get phoneNumberCallerIdHint => 'След потвърждение това ще стане вашият идентификатор на обаждащия се';

  @override
  String get phoneNumberHint => 'Телефонен номер';

  @override
  String get failedToStartVerification => 'Неуспешно стартиране на потвърждението';

  @override
  String get phoneContinue => 'Продължи';

  @override
  String get verifyYourNumber => 'Потвърдете номера си';

  @override
  String get answerTheCallFrom => 'Отговорете на обаждането от';

  @override
  String get onTheCallEnterThisCode => 'По време на обаждането въведете този код';

  @override
  String get followTheVoiceInstructions => 'Следвайте гласовите инструкции';

  @override
  String get statusCalling => 'Обаждане…';

  @override
  String get statusCallInProgress => 'Обаждане в ход';

  @override
  String get statusVerifiedLabel => 'Потвърдено';

  @override
  String get statusCallMissed => 'Пропуснато обаждане';

  @override
  String get statusTimedOut => 'Времето изтече';

  @override
  String get phoneTryAgain => 'Опитайте отново';

  @override
  String get phonePageTitle => 'Телефон';

  @override
  String get phoneContactsTab => 'Контакти';

  @override
  String get phoneKeypadTab => 'Клавиатура';

  @override
  String get grantContactsAccess => 'Предоставете достъп до контактите си';

  @override
  String get phoneAllow => 'Разреши';

  @override
  String get phoneSearchHint => 'Търсене';

  @override
  String get phoneNoContactsFound => 'Няма намерени контакти';

  @override
  String get phoneEnterNumber => 'Въведете номер';

  @override
  String get failedToStartCall => 'Неуспешно стартиране на обаждането';

  @override
  String get callStateConnecting => 'Свързване…';

  @override
  String get callStateRinging => 'Звъни…';

  @override
  String get callStateEnded => 'Обаждането приключи';

  @override
  String get callStateFailed => 'Обаждането не успя';

  @override
  String get transcriptPlaceholder => 'Транскрипцията ще се появи тук…';

  @override
  String get phoneUnmute => 'Включи звука';

  @override
  String get phoneMute => 'Заглуши';

  @override
  String get phoneSpeaker => 'Високоговорител';

  @override
  String get phoneEndCall => 'Край';

  @override
  String get phoneCallSettingsTitle => 'Настройки на телефонните обаждания';

  @override
  String get showPhoneCallButtonTitle => 'Показване на бутона за телефонно обаждане';

  @override
  String get showPhoneCallButtonDesc => 'Показване на бутона за телефонно обаждане на началния екран';

  @override
  String get yourVerifiedNumbers => 'Вашите потвърдени номера';

  @override
  String get verifiedNumbersDescription => 'Когато се обадите на някого, той ще види този номер на телефона си';

  @override
  String get noVerifiedNumbers => 'Няма потвърдени номера';

  @override
  String deletePhoneNumberConfirm(String phoneNumber) {
    return 'Изтриване на $phoneNumber?';
  }

  @override
  String get deletePhoneNumberWarning => 'Ще трябва да потвърдите отново, за да извършвате обаждания';

  @override
  String get phoneDeleteButton => 'Изтрий';

  @override
  String verifiedMinutesAgo(int minutes) {
    return 'Потвърдено преди $minutes мин';
  }

  @override
  String verifiedHoursAgo(int hours) {
    return 'Потвърдено преди $hours ч';
  }

  @override
  String verifiedDaysAgo(int days) {
    return 'Потвърдено преди $days дни';
  }

  @override
  String verifiedOnDate(String date) {
    return 'Потвърдено на $date';
  }

  @override
  String get verifiedFallback => 'Потвърдено';

  @override
  String get callAlreadyInProgress => 'Вече има обаждане в ход';

  @override
  String get failedToGetCallToken => 'Неуспешно получаване на токен за обаждане. Първо потвърдете телефонния си номер.';

  @override
  String get failedToInitializeCallService => 'Неуспешна инициализация на услугата за обаждания';

  @override
  String get speakerLabelYou => 'Вие';

  @override
  String get speakerLabelUnknown => 'Неизвестен';

  @override
  String get showDailyScoreOnHomepage => 'Покажи дневния резултат на началната страница';

  @override
  String get showTasksOnHomepage => 'Покажи задачите на началната страница';

  @override
  String get phoneCallsUnlimitedOnly => 'Телефонни обаждания чрез Omi';

  @override
  String get phoneCallsUpsellSubtitle =>
      'Правете обаждания чрез Omi и получавайте транскрипция в реално време, автоматични резюмета и още. Достъпно само за абонати на план Неограничен.';

  @override
  String get phoneCallsUpsellFeature1 => 'Транскрипция в реално време на всяко обаждане';

  @override
  String get phoneCallsUpsellFeature2 => 'Автоматични резюмета и задачи от обаждания';

  @override
  String get phoneCallsUpsellFeature3 => 'Получателите виждат истинския ви номер, не случаен';

  @override
  String get phoneCallsUpgradeButton => 'Надградете до Неограничен';

  @override
  String get phoneCallsMaybeLater => 'Може би по-късно';

  @override
  String get deleteSynced => 'Изтриване на синхронизираните';

  @override
  String get deletePending => 'Изтриване на чакащите';

  @override
  String get deleteAll => 'Изтриване на всички';

  @override
  String nFiles(int count) {
    return '$count записа';
  }

  @override
  String get manageStorage => 'Управление на хранилището';

  @override
  String get phoneKeypad => 'Клавиатура';

  @override
  String get phoneHideKeypad => 'Скрий клавиатурата';

  @override
  String get fairUsePolicy => 'Честна употреба';

  @override
  String get fairUseLoadError => 'Неуспешно зареждане на статуса на честна употреба. Моля, опитайте отново.';

  @override
  String get fairUseStatusNormal => 'Вашата употреба е в нормалните граници.';

  @override
  String get fairUseStageNormal => 'Нормална';

  @override
  String get fairUseStageWarning => 'Предупреждение';

  @override
  String get fairUseStageThrottle => 'Ограничена';

  @override
  String get fairUseStageRestrict => 'Забранена';

  @override
  String get fairUseSpeechUsage => 'Употреба на реч';

  @override
  String get fairUseToday => 'Днес';

  @override
  String get fairUse3Day => '3-дневен период';

  @override
  String get fairUseWeekly => 'Седмичен период';

  @override
  String get fairUseAboutTitle => 'Относно честната употреба';

  @override
  String get fairUseAboutBody =>
      'Omi е създаден за лични разговори, срещи и живи взаимодействия. Използването се измерва по времето, през което говорите, а не по времето на свързване. Ако използването ви е значително над обичайното за лична употреба, първо ще получите предупреждение. Продължителната интензивна употреба може да забави или ограничи транскрипцията.';

  @override
  String fairUseCaseRefCopied(String caseRef) {
    return '$caseRef копирано';
  }

  @override
  String get fairUseDailyTranscription => 'Daily Transcription';

  @override
  String fairUseBudgetUsed(String used, String limit) {
    return '${used}m / ${limit}m';
  }

  @override
  String get fairUseBudgetExhausted => 'Daily transcription limit reached';

  @override
  String fairUseBudgetResetsAt(String time) {
    return 'Resets $time';
  }

  @override
  String get transcriptionPaused => 'Записва се, свързване отново';

  @override
  String get transcriptionPausedReconnecting => 'Все още се записва — свързване с транскрипцията…';

  @override
  String fairUseBannerStatus(String status) {
    return 'Добросъвестно ползване: $status';
  }

  @override
  String get improveConnectionTitle => 'Подобряване на връзката';

  @override
  String get improveConnectionContent =>
      'Подобрихме начина, по който Omi остава свързан с вашето устройство. За да активирате това, моля, отидете на страницата с информация за устройството, натиснете \"Изключване на устройството\" и сдвоете устройството си отново.';

  @override
  String get improveConnectionAction => 'Разбрах';

  @override
  String clockSkewWarning(int minutes) {
    return 'Часовникът на устройството ви е разместен с ~$minutes мин. Проверете настройките за дата и час.';
  }

  @override
  String get omisStorage => 'Хранилище на Omi';

  @override
  String get phoneStorage => 'Хранилище на телефона';

  @override
  String get cloudStorage => 'Облачно хранилище';

  @override
  String get howSyncingWorks => 'Как работи синхронизацията';

  @override
  String get noSyncedRecordings => 'Все още няма синхронизирани записи';

  @override
  String get recordingsSyncAutomatically => 'Записите се синхронизират автоматично — не е необходимо действие.';

  @override
  String get filesDownloadedUploadedNextTime => 'Вече изтеглените файлове ще бъдат качени следващия път.';

  @override
  String nConversationsCreated(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count разговора създадени',
      one: '1 разговор създаден',
    );
    return '$_temp0';
  }

  @override
  String get tapToView => 'Докоснете за преглед';

  @override
  String get syncFailed => 'Синхронизацията неуспешна';

  @override
  String get keepSyncing => 'Продължи синхронизацията';

  @override
  String get cancelSyncQuestion => 'Отмяна на синхронизацията?';

  @override
  String get phoneStorageDesc =>
      'Когато Omi се свърже отново, записите автоматично се прехвърлят на телефона ви като временно хранилище преди качване.';

  @override
  String get cloudStorageDesc =>
      'След качване, записите ви се обработват и транскрибират. Разговорите ще бъдат налични в рамките на минута.';

  @override
  String get tipKeepPhoneNearby => 'Дръжте телефона наблизо за по-бърза синхронизация';

  @override
  String get tipStableInternet => 'Стабилен интернет ускорява качването в облака';

  @override
  String get tipAutoSync => 'Записите се синхронизират автоматично';

  @override
  String get storageSection => 'Съхранение';

  @override
  String get permissions => 'Разрешения';

  @override
  String get permissionEnabled => 'Активирано';

  @override
  String get permissionEnable => 'Активиране';

  @override
  String get permissionsPageDescription =>
      'Omi използва тези разрешения, за да се свърже с устройството ви, да записва звук, да работи във фонов режим, да изпраща напомняния и да отбелязва къде са се провели разговорите.';

  @override
  String get permissionsRequiredDescription =>
      'Omi се нуждае от няколко разрешения, за да работи правилно. Моля, предоставете ги, за да продължите.';

  @override
  String get permissionsSetupTitle => 'Получете най-доброто изживяване';

  @override
  String get permissionsChangeAnytime => 'Можете да ги промените по всяко време в Настройки > Разрешения';

  @override
  String get location => 'Местоположение';

  @override
  String get microphone => 'Микрофон';

  @override
  String get whyAreYouCanceling => 'Защо отменяте?';

  @override
  String get cancelReasonSubtitle => 'Можете ли да ни кажете защо напускате?';

  @override
  String get cancelReasonTooExpensive => 'Твърде скъпо';

  @override
  String get cancelReasonNotUsing => 'Не го използвам достатъчно';

  @override
  String get cancelReasonMissingFeatures => 'Липсващи функции';

  @override
  String get cancelReasonAudioQuality => 'Качество на аудио/транскрипция';

  @override
  String get cancelReasonBatteryDrain => 'Притеснения за изтощаване на батерията';

  @override
  String get cancelReasonFoundAlternative => 'Намерих алтернатива';

  @override
  String get cancelReasonOther => 'Друго';

  @override
  String get tellUsMore => 'Разкажете ни повече (по избор)';

  @override
  String get cancelReasonDetailHint => 'Ценим всяка обратна връзка…';

  @override
  String get justAMoment => 'Един момент, моля';

  @override
  String get cancelConsequencesSubtitle => 'Силно препоръчваме да разгледате другите си опции вместо да отменяте.';

  @override
  String cancelBillingPeriodInfo(String date) {
    return 'Планът ви ще остане активен до $date. След това ще бъдете преместени на безплатната версия с ограничени функции.';
  }

  @override
  String cancelTrialNotice(String date) {
    return 'Безплатният ви пробен период е до $date. Дотогава не плащате нищо.';
  }

  @override
  String get keepMyTrial => 'Запази пробния период';

  @override
  String get ifYouCancel => 'Ако отмените:';

  @override
  String get cancelConsequenceNoAccess => 'Облачната транскрипция е ограничена до месечните часове на безплатния план.';

  @override
  String get cancelConsequenceBattery =>
      'След безплатните облачни часове можете да транскрибирате на поддържан телефон.';

  @override
  String get cancelConsequenceSpeakers => 'Не може да разпознава други хора по гласа.';

  @override
  String get confirmAndCancel => 'Потвърди и отмени';

  @override
  String get cancelConsequencePhoneCalls => 'Без транскрипция на телефонни разговори в реално време';

  @override
  String get feedbackTitleTooExpensive => 'Каква цена би работила за вас?';

  @override
  String get feedbackTitleMissingFeatures => 'Какви функции ви липсват?';

  @override
  String get feedbackTitleAudioQuality => 'Какви проблеми срещнахте?';

  @override
  String get feedbackTitleBatteryDrain => 'Разкажете ни за проблемите с батерията';

  @override
  String get feedbackTitleFoundAlternative => 'Към какво преминавате?';

  @override
  String get feedbackTitleNotUsing => 'Какво би ви накарало да използвате Omi повече?';

  @override
  String get feedbackSubtitleTooExpensive => 'Обратната ви връзка ни помага да намерим правилния баланс.';

  @override
  String get feedbackSubtitleMissingFeatures => 'Винаги изграждаме — това ни помага да приоритизираме.';

  @override
  String get feedbackSubtitleAudioQuality => 'Бихме искали да разберем какво се е объркало.';

  @override
  String get feedbackSubtitleBatteryDrain => 'Това помага на нашия хардуерен екип да се подобри.';

  @override
  String get feedbackSubtitleFoundAlternative => 'Бихме искали да научим какво ви привлече.';

  @override
  String get feedbackSubtitleNotUsing => 'Искаме да направим Omi по-полезен за вас.';

  @override
  String get deviceDiagnostics => 'Диагностика на устройството';

  @override
  String get signalStrength => 'Сила на сигнала';

  @override
  String get connectionUptime => 'Време на работа';

  @override
  String get reconnections => 'Повторни свързвания';

  @override
  String get disconnectHistory => 'История на прекъсванията';

  @override
  String get noDisconnectsRecorded => 'Няма записани прекъсвания';

  @override
  String get diagnostics => 'Диагностика';

  @override
  String get waitingForData => 'Изчакване на данни…';

  @override
  String get liveRssiOverTime => 'RSSI в реално време';

  @override
  String get noRssiDataYet => 'Все още няма RSSI данни';

  @override
  String get collectingData => 'Събиране на данни…';

  @override
  String get cleanDisconnect => 'Чисто прекъсване';

  @override
  String get connectionTimeout => 'Изтекло време за свързване';

  @override
  String get remoteDeviceTerminated => 'Отдалеченото устройство прекъсна';

  @override
  String get pairedToAnotherPhone => 'Свързано с друг телефон';

  @override
  String get linkKeyMismatch => 'Несъответствие на ключа за връзка';

  @override
  String get connectionFailed => 'Неуспешно свързване';

  @override
  String get appClosed => 'Приложението е затворено';

  @override
  String get manualDisconnect => 'Ръчно прекъсване';

  @override
  String lastNEvents(int count) {
    return 'Последни $count събития';
  }

  @override
  String get signal => 'Сигнал';

  @override
  String get battery => 'Батерия';

  @override
  String get excellent => 'Отлично';

  @override
  String get good => 'Добро';

  @override
  String get fair => 'Задоволително';

  @override
  String get weak => 'Слабо';

  @override
  String gattError(String code) {
    return 'GATT грешка ($code)';
  }

  @override
  String get batteryHistory => 'Батерия';

  @override
  String get noBatteryDataYet => 'Все още няма данни за батерията';

  @override
  String get day => 'Ден';

  @override
  String get week => 'Седмица';

  @override
  String get rollbackToStableFirmware => 'Връщане към стабилен фърмуер';

  @override
  String get rollbackConfirmTitle => 'Връщане на фърмуера?';

  @override
  String rollbackConfirmMessage(String version) {
    return 'Това ще замени текущия фърмуер с последната стабилна версия ($version). Устройството ви ще се рестартира след актуализацията.';
  }

  @override
  String get stableFirmware => 'Стабилен фърмуер';

  @override
  String get fetchingStableFirmware => 'Извличане на последния стабилен фърмуер…';

  @override
  String get noStableFirmwareFound => 'Не може да се намери стабилна версия на фърмуера за вашето устройство.';

  @override
  String get installStableFirmware => 'Инсталиране на стабилен фърмуер';

  @override
  String get alreadyOnStableFirmware => 'Вече сте на последната стабилна версия.';

  @override
  String audioSavedLocally(String duration) {
    return '$duration аудио запазено локално';
  }

  @override
  String uploadingAudioForTranscription(String duration) {
    return 'Качване на аудио с дължина $duration за транскрипция…';
  }

  @override
  String audioUploadRetrying(String duration) {
    return 'Повторен опит за качване… аудио с дължина $duration е запазено на телефона ви';
  }

  @override
  String audioUploadFailedTapRetry(String duration) {
    return 'Качването не бе успешно — аудио с дължина $duration е запазено на телефона ви. Докоснете, за да опитате отново.';
  }

  @override
  String audioUploadFailedKeptLocal(String duration) {
    return 'Качването не бе успешно — аудио с дължина $duration е запазено на телефона ви.';
  }

  @override
  String get listeningTranscriptWillAppear => 'Слушане… тук ще се появи транскрипция.';

  @override
  String get recordingOfflineTranscriptWillCatchUp =>
      'Запис офлайн — транскрипцията ще навакса, когато отново сте онлайн.';

  @override
  String get transcriptionUnavailableRecordingSaved =>
      'Транскрипцията не е налична — записът продължава и аудиото ви се запазва.';

  @override
  String get captureNoAudioFromPendant => 'Няма звук от висулката';

  @override
  String get capturing => 'Записване';

  @override
  String get capturingPhotos => 'Заснемане на снимки';

  @override
  String get willSyncAutomatically => 'ще се синхронизира автоматично';

  @override
  String get enableLocationTitle => 'Активиране на местоположение';

  @override
  String get enableLocationDescription =>
      'Разрешението за местоположение е необходимо за намиране на близки Bluetooth устройства.';

  @override
  String get voiceRecordingFound => 'Намерен запис';

  @override
  String get transcriptionConnecting => 'Свързване на транскрипция…';

  @override
  String get transcriptionReconnecting => 'Повторно свързване на транскрипция…';

  @override
  String get transcriptionUnavailable => 'Транскрипцията не е налична';

  @override
  String get audioOutput => 'Аудио изход';

  @override
  String get firmwareWarningTitle => 'Важно: Прочетете преди актуализация';

  @override
  String get firmwareFormatWarning =>
      'Този фърмуер ще форматира SD картата. Моля, уверете се, че всички офлайн данни са синхронизирани преди обновяване.\n\nАко видите мигаща червена светлина след инсталирането на тази версия, не се притеснявайте. Просто свържете устройството с приложението и то трябва да стане синьо. Червената светлина означава, че часовникът на устройството все още не е синхронизиран.';

  @override
  String get continueAnyway => 'Продължи';

  @override
  String get tasksClearCompleted => 'Изчисти завършените';

  @override
  String get tasksSelectAll => 'Избери всички';

  @override
  String tasksDeleteSelected(int count) {
    return 'Изтрий $count задача(и)';
  }

  @override
  String get tasksMarkComplete => 'Отбелязано като завършено';

  @override
  String get appleHealthManageNote =>
      'Omi осъществява достъп до Apple Health чрез рамката HealthKit на Apple. Можете да отмените достъпа по всяко време от Настройките на iOS.';

  @override
  String get appleHealthConnectCta => 'Свързване с Apple Health';

  @override
  String get appleHealthDisconnectCta => 'Прекратяване на връзката с Apple Health';

  @override
  String get appleHealthConnectedBadge => 'Свързано';

  @override
  String get appleHealthFeatureChatTitle => 'Разговаряйте за здравето си';

  @override
  String get appleHealthFeatureChatDesc => 'Питайте Omi за стъпките, съня, сърдечния ритъм и тренировките.';

  @override
  String get appleHealthFeatureReadOnlyTitle => 'Достъп само за четене';

  @override
  String get appleHealthFeatureReadOnlyDesc => 'Omi никога не записва в Apple Health и не променя данните ви.';

  @override
  String get appleHealthFeatureSecureTitle => 'Сигурна синхронизация';

  @override
  String get appleHealthFeatureSecureDesc => 'Данните от Apple Health се синхронизират поверително с акаунта ви.';

  @override
  String get appleHealthDeniedTitle => 'Достъпът до Apple Health е отказан';

  @override
  String get appleHealthDeniedBody =>
      'Omi няма разрешение да чете данните ви от Apple Health. Активирайте го в Настройки на iOS → Поверителност и сигурност → Health → Omi.';

  @override
  String get deleteFlowReasonTitle => 'Защо си тръгвате?';

  @override
  String get deleteFlowReasonSubtitle => 'Вашата обратна връзка ни помага да направим Omi по-добър за всички.';

  @override
  String get deleteReasonPrivacy => 'Притеснения за поверителността';

  @override
  String get deleteReasonNotUsing => 'Не го използвам достатъчно често';

  @override
  String get deleteReasonMissingFeatures => 'Липсват функции, които са ми нужни';

  @override
  String get deleteReasonTechnicalIssues => 'Твърде много технически проблеми';

  @override
  String get deleteReasonFoundAlternative => 'Използвам нещо друго';

  @override
  String get deleteReasonTakingBreak => 'Просто правя почивка';

  @override
  String get deleteReasonOther => 'Друго';

  @override
  String get deletePauseInsteadTitle => 'Да поставите Omi на пауза вместо това?';

  @override
  String get deletePauseInsteadSubtitle => 'Спрете записването и запазете всичко. Върнете се по всяко време.';

  @override
  String get deletePauseRecordingLine => 'Записването спира. Докато ви няма, няма да се записва нищо ново.';

  @override
  String get deletePauseKeepLine => 'Спомените, разговорите и приложенията ви ще останат точно както са.';

  @override
  String get deletePauseReturnLine =>
      'Ще останете в профила си. Можете да възобновите записването по всяко време. Абонаментът ви ще продължи без промяна.';

  @override
  String get pauseOmiButton => 'Поставяне на Omi на пауза';

  @override
  String get continueDeletingButton => 'Продължаване с изтриването';

  @override
  String get deleteFlowFeedbackTitle => 'Разкажете ни повече';

  @override
  String get deleteFlowFeedbackSubtitle => 'Какво би накарало Omi да работи за вас?';

  @override
  String get deleteFlowFeedbackHint => 'По избор — вашите мисли ни помагат да изградим по-добър продукт.';

  @override
  String get deleteFlowConfirmTitle => 'Изтриване на акаунта ви?';

  @override
  String get deleteFlowConfirmSubtitle => 'Това не може да бъде отменено, дори от поддръжката.';

  @override
  String get deleteConsequenceSubscription => 'Всеки активен абонамент ще бъде отменен.';

  @override
  String get deleteConsequenceNoRecovery => 'Акаунтът ви не може да бъде възстановен — дори от поддръжката.';

  @override
  String deletePendingRecordingsWarning(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Все още се обработват $count записа. Ако ги изтриете сега, ще ги загубите.',
      one: 'Все още се обработва един запис. Ако го изтриете сега, ще го загубите.',
    );
    return '$_temp0';
  }

  @override
  String deleteGracePeriodNotice(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: 'Влезте отново до $days дни, за да възстановите профила си.',
      one: 'Влезте отново до 1 ден, за да възстановите профила си.',
    );
    return '$_temp0';
  }

  @override
  String get deleteTypeToConfirm => 'Въведете DELETE за потвърждение';

  @override
  String get deleteConfirmationWord => 'DELETE';

  @override
  String get deleteAccountPermanently => 'Изтрий акаунта окончателно';

  @override
  String get keepMyAccount => 'Запази акаунта ми';

  @override
  String get deleteAccountFailed => 'Акаунтът ви не може да бъде изтрит. Моля, опитайте отново.';

  @override
  String get planUpdate => 'Актуализация на плана';

  @override
  String get upgradeYourPlan => 'Надградете плана си';

  @override
  String get youAreOnAPaidPlan => 'Вие сте на платен план.';

  @override
  String get chatTitle => 'Чат';

  @override
  String get chatMessages => 'съобщения';

  @override
  String get unlimitedChatThisMonth => 'Неограничени чат съобщения този месец';

  @override
  String chatUsedOfLimitCompute(String used, String limit) {
    return '$used от $limit изчислителен бюджет използван';
  }

  @override
  String chatUsedOfLimitMessages(String used, String limit) {
    return '$used от $limit съобщения използвани този месец';
  }

  @override
  String chatUsageProgress(String used, String limit) {
    return '$used / $limit използвани';
  }

  @override
  String get chatLimitReachedUpgrade => 'Лимитът за чат е достигнат. Надградете за повече съобщения.';

  @override
  String get chatLimitReachedTitle => 'Лимитът за чат е достигнат';

  @override
  String chatUsageDescription(String used, String limitDisplay, String plan) {
    return 'Използвали сте $used от $limitDisplay в план $plan.';
  }

  @override
  String resetsInDays(int count) {
    return 'Нулиране след $count дни';
  }

  @override
  String resetsInHours(int count) {
    return 'Нулиране след $count часа';
  }

  @override
  String get resetsSoon => 'Нулиране скоро';

  @override
  String get upgradePlan => 'Надграждане на плана';

  @override
  String get billingMonthly => 'Месечно';

  @override
  String get billingYearly => 'Годишно';

  @override
  String savePercent(int percent) {
    return 'Спестете ~$percent%';
  }

  @override
  String get popular => 'Популярен';

  @override
  String get currentPlan => 'Текущ';

  @override
  String neoSubtitle(int count) {
    return '$count въпроса на месец';
  }

  @override
  String operatorSubtitle(int count) {
    return '$count въпроса на месец';
  }

  @override
  String chatUsageCost(String used, String limit) {
    return 'Чат: $used / $limit използвани този месец';
  }

  @override
  String chatUsageCostNoLimit(String used) {
    return 'Чат: $used използвани този месец';
  }

  @override
  String chatUsageMessages(String used, String limit) {
    return 'Чат: $used / $limit съобщения този месец';
  }

  @override
  String chatUsageMessagesNoLimit(String used) {
    return 'Чат: $used съобщения този месец';
  }

  @override
  String get chatQuotaSubtitle => 'AI chat messages used with Omi this month.';

  @override
  String get chatQuotaExceededReply =>
      'Достигнахте месечния си лимит. Надградете, за да продължите да чатите с Omi без ограничения.';

  @override
  String get voiceResponseAudio => 'Прочитай отговора на Omi на глас';

  @override
  String get voiceResponseMode => 'Гласов отговор';

  @override
  String get voiceResponseModeTitle => 'Кога да се произнасят отговорите';

  @override
  String get voiceResponseOff => 'Изкл';

  @override
  String get voiceResponseHeadphonesOnly => 'Само слушалки';

  @override
  String get voiceResponseAlways => 'Винаги';

  @override
  String get agreeAndContinue => 'Приемам и продължавам';

  @override
  String get startVoiceRecording => 'Стартиране на гласов запис';

  @override
  String get startCallRecording => 'Стартиране на запис на разговор';

  @override
  String get mindMap => 'Mind Map';

  @override
  String get voiceMode => 'Гласов режим';

  @override
  String get quickActionAskOmi => 'Попитайте Omi всичко';

  @override
  String get record => 'Запис';

  @override
  String get stop => 'Спри';

  @override
  String get recordWithPhoneMic => 'Запис с микрофона на телефона';

  @override
  String get recordWithPhoneMicSubtitle => 'Записване и транскрибиране с микрофона на този телефон';

  @override
  String get phoneCall => 'Телефонно обаждане';

  @override
  String get phoneCallSubtitle => 'Записвайте обаждане с транскрипция в реално време';

  @override
  String get searchActionItems => 'Търсене на задачи';

  @override
  String get selectActionItems => 'Избиране на няколко';

  @override
  String chooseExportDestination(int count) {
    return 'Експортиране на $count елемент(а) в…';
  }

  @override
  String get bulkExportInProgress => 'Експортиране…';

  @override
  String bulkExportSuccess(int count, String platform) {
    return 'Експортирани $count в $platform';
  }

  @override
  String bulkExportPartial(int success, int total, String platform) {
    return 'Експортирани $success от $total в $platform';
  }

  @override
  String get showCompletedTasks => 'Показване на завършените';

  @override
  String get hideCompletedTasks => 'Скриване на завършените';

  @override
  String get selectAllTasksMenu => 'Избиране на всички';

  @override
  String get connectTaskAppToExport => 'Свържете приложение за задачи в Настройки, за да експортирате';

  @override
  String get connectAction => 'Свързване';

  @override
  String get deselectAllTasksMenu => 'Премахване на избора';

  @override
  String get bulkExportAlreadyExported => 'Всички избрани задачи вече са експортирани';

  @override
  String get bulkDeleteFailed => 'Задачите не можаха да бъдат изтрити. Моля, опитайте отново.';

  @override
  String get deleteRecap => 'Изтрий резюмето';

  @override
  String get deleteRecapConfirmTitle => 'Да се изтрие това резюме?';

  @override
  String get deleteRecapConfirmBody =>
      'Резюмето ще бъде премахнато завинаги. Оригиналните разговори от този ден не се засягат.';

  @override
  String get deleteRecapAction => 'Изтрий';

  @override
  String get recapDeletedSnackbar => 'Резюмето е изтрито';

  @override
  String get recapDeleteFailed => 'Резюмето не може да бъде изтрито. Опитайте по-късно.';

  @override
  String get syncStatusBackedUp => 'Архивирано';

  @override
  String get syncStatusBackingUp => 'Синхронизиране…';

  @override
  String get syncStatusWaiting => 'Чака синхронизация';

  @override
  String get syncStatusAutoUploadOff => 'Автоматичното качване е изключено';

  @override
  String get autoUploadOffCustomStt =>
      'Автоматичното качване е изключено, защото използвате собствен доставчик за транскрипция. „Синхронизирай“ изпраща тези записи към Omi.';

  @override
  String get autoUploadOffAutoSync =>
      'Автоматичното качване е изключено, защото „Автоматична синхронизация“ е изключена. „Синхронизирай“ изпраща тези записи към Omi.';

  @override
  String get syncStatusRetrying => 'Неуспешна обработка — нов опит';

  @override
  String get syncStatusFailed => 'Качването не бе успешно';

  @override
  String get syncStatusFileUnavailable => 'Файлът е недостъпен';

  @override
  String get noRecordingsYet => 'Все още няма записи';

  @override
  String get syncInProgress => 'Извършва се синхронизация';

  @override
  String get syncStatusUploaded => 'Качено · обработва се в Omi';

  @override
  String get deleteWhileProcessingTitle => 'Все още се обработва';

  @override
  String get deleteWhileProcessingMessage =>
      'Този запис вече е качен и Omi го обработва. Изтриването тук премахва копието на телефона. Ако обработката се провали, Omi няма да може да опита отново от този телефон.';

  @override
  String get syncCardAllBackedUp => 'Всички записи са синхронизирани';

  @override
  String syncCardReadyCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count записа, готови за синхронизация',
      one: '1 запис, готов за синхронизация',
    );
    return '$_temp0';
  }

  @override
  String get syncCardProcessing => 'Обработка в Omi…';

  @override
  String get syncCardWaitingInternet => 'Изчакване на интернет';

  @override
  String syncCardNeedsAttention(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count записа изискват внимание',
      one: '1 запис изисква внимание',
    );
    return '$_temp0';
  }

  @override
  String get syncFlowIntro =>
      'Записите се прехвърлят от вашето устройство на този телефон и се съхраняват локално, след което се качват на сървъра на Omi, където се транскрибират и се превръщат в разговори.';

  @override
  String get syncStepUpload => 'Синхронизация';

  @override
  String get syncStepUploadDesc => 'Записът ви се изпраща към сървъра на Omi';

  @override
  String get syncStepProcess => 'Транскрибиране';

  @override
  String get syncStepProcessDesc => 'Omi превръща звука в разговор';

  @override
  String get syncStepBackedUp => 'Разговорът е готов';

  @override
  String get syncStepBackedUpDesc => 'Намерете го в Разговори';

  @override
  String get syncFailureFootnote =>
      'Ако обработката е неуспешна, записът се повтаря автоматично при следващата синхронизация.';

  @override
  String get syncStatusConversationCreated => 'Разговорът е създаден';

  @override
  String get syncCardUploadingTitle => 'Качване в Omi';

  @override
  String get syncCardDownloadingTitle => 'Изтегляне от вашето устройство';

  @override
  String syncCardDownloadPercent(int percent) {
    return '$percent%';
  }

  @override
  String syncCardDownloadPercentSpeed(int percent, String speed) {
    return '$percent% · $speed KB/s';
  }

  @override
  String get syncStatusOnDevice => 'На вашето устройство';

  @override
  String get syncStatusDownloadingFromDevice => 'Изтегляне от вашето устройство';

  @override
  String get noSyncedRecordingsYet => 'Все още няма синхронизирани записи';

  @override
  String get morePaymentMethodsComingSoon => 'Скоро ще има още методи на плащане';

  @override
  String get syncProcessingBackgroundHint => 'Това продължава на заден план — можете да напуснете този екран.';

  @override
  String get syncCardRateLimited =>
      'Достигнат е лимитът за честно ползване — синхронизирането ще се възобнови автоматично';

  @override
  String get syncCardThrottlePaused => 'Синхронизирането е спряно за кратко — ще се възобнови автоматично';

  @override
  String get syncCardBackendBusy => 'Качването е спряно засега';

  @override
  String get syncCardPausedOnPhone => 'Аудиото ви е запазено на този телефон.';

  @override
  String get unableToDetermineFirmwareVersion => 'Не може да се определи текущата версия на фърмуера';

  @override
  String get applyCodeToCurrentPlan => 'Приложи към текущия план';

  @override
  String get monthlyProCodeOnly => 'Този код е за месечния план на Omi Pro.';

  @override
  String subscriptionCodeResult(String result) {
    String _temp0 = intl.Intl.selectLogic(
      result,
      {
        'applied': 'Кодът е приложен към текущия ви план.',
        'refused': 'Кодът не може да бъде приложен. Проверете кода и необходимия план.',
        'conflict': 'Кодът вече е използван или планът вече има отстъпка.',
        'rateLimited': 'Твърде много опити. Изчакайте и опитайте по-късно.',
        'other': 'Кодът не беше приложен. Опитайте отново.',
      },
    );
    return '$_temp0';
  }

  @override
  String get promoCode => 'Промо код';

  @override
  String get enterPromoCode => 'Въведете промо код';

  @override
  String get invalidPromotionCode => 'Невалиден промо код.';

  @override
  String get backgroundModeTitle => 'Фонов режим';

  @override
  String get backgroundModeDescription => 'Запазете записа на Omi дори когато приложението е напълно затворено.';

  @override
  String get backgroundModeUnavailable =>
      'Фоновият режим не е наличен, защото няма свързано съвместимо устройство. Свържете устройство Omi, OpenGlass или Friend Pendant, за да използвате тази функция.';

  @override
  String get regenerateRecap => 'Регенерирай резюмето';

  @override
  String get recapRegeneratedSnackbar => 'Резюмето е регенерирано';

  @override
  String get recapRegenerateFailed => 'Резюмето не можа да бъде регенерирано. Опитайте отново по-късно.';

  @override
  String get recapRegenerateCooldown => 'Моля, изчакайте няколко секунди преди повторно регенериране.';

  @override
  String get recapRegenerateNoConversations => 'Няма разговори за обобщаване за този ден.';

  @override
  String get syncCustomSttWarningTitle => 'Синхронизирането използва транскрипция на Omi';

  @override
  String get syncCustomSttWarningMessage =>
      'Използвате собствен доставчик за транскрипция. Синхронизирането на тези записи ги транскрибира на сървърите на Omi и те се отчитат към лимита за транскрипция на вашия план.';

  @override
  String get transcribeLaterTitle => 'Транскрибиране по-късно';

  @override
  String get transcribeLaterDescription =>
      'Записвайте сега, транскрибирайте когато решите. Дотогава аудиото остава на телефона ви.';

  @override
  String get transcribeLaterNote =>
      'Работи с микрофона на телефона и с устройства Omi и Limitless. Аудиото остава на телефона ви, докато не решите да го качите.';

  @override
  String get transcribeLaterStorageFull =>
      'Паметта на телефона ви е на изчерпване, затова записването е спряно на пауза. Освободете място или качете записите си и то ще се възобнови автоматично.';

  @override
  String get recordingMode => 'Режим на запис';

  @override
  String get captureModeLater => 'По-късно';

  @override
  String get captureModeLiveDescription => 'Транскрибиране в реално време, докато говорите.';

  @override
  String get captureModeLaterDescription => 'Запазете звука сега и го транскрибирайте, когато пожелаете.';

  @override
  String get unmute => 'Включи звука';

  @override
  String get newRecording => 'Нов запис';

  @override
  String get transcribeLaterPaused => 'На пауза — звукът не се записва';

  @override
  String get memoryThisDevice => 'Това устройство';

  @override
  String get memoryThisIphone => 'Този iPhone';

  @override
  String get memoryThisPhone => 'Този телефон';

  @override
  String get memoryProvenanceMac => 'Mac';

  @override
  String get memoryProvenanceIphone => 'iPhone';

  @override
  String get memoryProvenanceAndroid => 'Android';

  @override
  String get deviceTutorial => 'Как да използвате Omi';

  @override
  String get deviceOnboardingAskQuestionTitle => 'Задайте въпрос на Omi';

  @override
  String get deviceOnboardingAskQuestionSubtitle =>
      'Натиснете бутона веднъж, задайте въпроса си, а след това натиснете отново, когато сте готови';

  @override
  String get deviceOnboardingProcessingQuestion => 'Мисля…';

  @override
  String get deviceOnboardingListening => 'Слушане…';

  @override
  String get deviceOnboardingTurnOffTitle => 'Изключване';

  @override
  String get deviceOnboardingTurnOnTitle => 'Включване';

  @override
  String get deviceOnboardingTurnOffSubtitle => 'Задръжте бутона за 3 секунди';

  @override
  String get deviceOnboardingTurnOnSubtitle => 'Натиснете бутона, за да го включите отново';

  @override
  String get deviceOnboardingHoldButtonHint => 'Задръжте бутона здраво, докато светлината угасне';

  @override
  String get deviceOnboardingStatusConnected => 'Свързано';

  @override
  String get deviceOnboardingStatusConnectedDone => 'Свързано!';

  @override
  String get deviceOnboardingStatusDisconnected => 'Прекъсната връзка';

  @override
  String get deviceOnboardingStatusTurningOff => 'Изключване…';

  @override
  String get deviceRecordingAfterSetup => 'След настройката натиснете два пъти бутона на Omi, за да започнете запис.';

  @override
  String get deviceRecordingAutomatic => 'Винаги';

  @override
  String get deviceRecordingAutomaticHint => 'Omi записва автоматично.';

  @override
  String get deviceRecordingChoiceFailed =>
      'Не успяхме да потвърдим дали Omi записва. Проверете връзката си и опитайте отново.';

  @override
  String get deviceRecordingChoiceTitle => 'Кога да записва Omi?';

  @override
  String get deviceRecordingOnDemand => 'При поискване';

  @override
  String get deviceRecordingOnDemandHint =>
      'При свързан телефон натиснете два пъти бутона на Omi за старт или пауза на записа.';

  @override
  String get deviceOnboardingDoubleTapTitle => 'Персонализиране на двойното докосване';

  @override
  String get deviceOnboardingEndConversation => 'Край на разговора';

  @override
  String get deviceOnboardingEndConversationDesc => 'Запазва този разговор и започва нов';

  @override
  String get deviceOnboardingMuteUnmute => 'Заглушаване / Включване';

  @override
  String get deviceOnboardingMuteUnmuteDesc => 'Включете или изключете микрофона';

  @override
  String get deviceOnboardingStarConversation => 'Маркиране на текущия разговор';

  @override
  String get deviceOnboardingStarConversationDesc => 'Отбележете разговора като важен';

  @override
  String get deviceOnboardingSingleTapHint => 'Това беше единично докосване — опитайте да докоснете два пъти бързо!';

  @override
  String get deviceOnboardingTryDoubleTap => 'Опитайте сега! Докоснете два пъти вашето Omi';

  @override
  String get deviceOnboardingContinue => 'Продължи';

  @override
  String get deviceOnboardingFinish => 'Готово';

  @override
  String get deviceOnboardingIntroTitle => 'Опознайте своя Omi';

  @override
  String get deviceOnboardingIntroSubtitle => 'Кратка практическа обиколка.';

  @override
  String get deviceOnboardingIntroDuration => 'Около 2 минути';

  @override
  String quoteJumpToTime(String duration) {
    return 'Към $duration';
  }

  @override
  String get quoteShowSources => 'Покажи източниците';

  @override
  String get jumpToLatestMessage => 'Отиди до последното съобщение';

  @override
  String get latest => 'Последно';

  @override
  String get flashFirmware => 'Инсталирай фърмуера';

  @override
  String get pendantRecordingTitle => 'Запис на висулката';

  @override
  String get pendantRecordingNote =>
      'Висулката ви записва самостоятелно. Записите се синхронизират с телефона ви, докато приложението е отворено.';

  @override
  String get pendantSyncingRecordings => 'Синхронизиране на записите от висулката ви…';

  @override
  String pendantMinutesStored(int minutes) {
    return '~$minutes мин съхранени';
  }

  @override
  String get pendantStorageAlmostFull =>
      'Паметта на висулката е почти пълна — дръжте приложението отворено, за да се синхронизира.';

  @override
  String get connectRayBanMeta => 'Свързване на Ray-Ban Meta';

  @override
  String get raybanMetaSetupDescription =>
      'Използвайте вашите очила Ray-Ban Meta като устройство за заснемане на Omi за разговори и визуален контекст. Omi ще отвори приложението Meta AI, за да свърже очилата ви.';

  @override
  String get raybanMetaOpenMetaAI => 'Свързване чрез Meta AI';

  @override
  String get raybanMetaWaitingForMetaAI => 'Завършете свързването в приложението Meta AI и след това се върнете тук.';

  @override
  String get raybanMetaCheckAgain => 'Провери отново';

  @override
  String get raybanMetaAllowCamera => 'Разреши камерата на очилата';

  @override
  String get raybanMetaCameraExplanation =>
      'Omi използва камерата на очилата ви, за да добавя снимки към разговорите ви. Можете да пропуснете това и да използвате само аудио.';

  @override
  String get raybanMetaSkipForNow => 'Пропусни засега';

  @override
  String get raybanMetaAudioOnlyTitle => 'Режим само аудио на Ray-Ban Meta';

  @override
  String get raybanMetaAudioOnlyExplanation =>
      'Тази версия на Omi може да използва микрофона на очилата ви през Bluetooth. Заснемането на снимки изисква версията за разработчици на Omi от Meta.';

  @override
  String get raybanMetaMusicPauseNote =>
      'Музиката на телефона ви се поставя на пауза, докато микрофонът на очилата се използва.';

  @override
  String get raybanMetaContinue => 'Продължи';

  @override
  String get raybanMetaCapturePhoto => 'Заснеми снимка';

  @override
  String get raybanMetaPhotoRequested => 'Заявена е снимка — тя ще се появи в разговора ви.';

  @override
  String get raybanMetaMicrophoneReady => 'Микрофонът е готов';

  @override
  String get raybanMetaImageCaptureReady => 'Заснемането на изображение е готово';

  @override
  String get raybanMetaImageCaptureUnavailable => 'Недостъпно в режим само аудио';

  @override
  String get raybanMetaCamera => 'Камера';

  @override
  String errorConnectingRayBanMeta(String error) {
    return 'Грешка при свързване с Ray-Ban Meta: $error';
  }

  @override
  String get deviceStorageTitle => 'Памет на устройството';

  @override
  String deviceStoragePercentFull(int percent) {
    return '$percent% запълнена';
  }

  @override
  String deviceStorageUsedOfTotal(String used, String total) {
    return '$used от $total използвани';
  }

  @override
  String deviceStorageFree(String free) {
    return '$free свободни';
  }

  @override
  String get deviceStorageNearlyFull => 'Устройството е почти пълно — синхронизирайте, за да освободите място.';

  @override
  String get phoneMicOfflineFallbackMessage =>
      'Няма връзка — записва се локално. Ще бъде транскрибирано, когато отново сте онлайн.';

  @override
  String get dataEncryptedBanner =>
      'Вашите данни са защитени по подразбиране със силно криптиране и вие контролирате как се съхраняват и използват.';

  @override
  String get sttModelAccuracy => 'Точност';

  @override
  String get whisperModelSizeBase => 'Базов';

  @override
  String get cloudTranscription => 'Облачна транскрипция';

  @override
  String get sttProviderDeepgram => 'Deepgram';

  @override
  String get deleteOnDeviceModel => 'Изтриване на модела';

  @override
  String get deleteOnDeviceModelConfirm => 'Да изтриете ли този модел?';

  @override
  String get onDeviceModelDownloaded => 'Изтеглен';

  @override
  String get sttModelFaster => 'По-бързо';

  @override
  String get sttFilterAuto => 'Автоматично';

  @override
  String get sttModelHigher => 'По-висока';

  @override
  String get whisperModelSizeLarge => 'Голям';

  @override
  String get sttModelLower => 'По-ниска';

  @override
  String get whisperModelSizeMedium => 'Среден';

  @override
  String get onDeviceModelDeleted => 'Моделът е изтрит';

  @override
  String get onDeviceModelDownloadFailed => 'Изтеглянето на модела не бе успешно';

  @override
  String get onDeviceModelDownloadFailedDesc => 'Изтеглянето на модела Whisper не бе успешно. Опитайте отново.';

  @override
  String get onDeviceModelDownloadSuccess => 'Моделът е изтеглен';

  @override
  String get onDeviceModelDownloadSuccessDesc => 'Моделът Whisper бе изтеглен успешно';

  @override
  String get onDeviceModelSize => 'Размер на модела';

  @override
  String get sttNone => 'Няма';

  @override
  String get onDeviceTranscription => 'Транскрипция на устройството';

  @override
  String get onDeviceTranscriptionDesc => 'Транскрипцията се обработва локално на вашето устройство';

  @override
  String get sttModelSlower => 'По-бавно';

  @override
  String get whisperModelSizeSmall => 'Малък';

  @override
  String get sttProviderSoniox => 'Soniox';

  @override
  String get speechToTextProvider => 'Доставчик за реч към текст';

  @override
  String get speechToTextProviderDesc => 'Изберете услугата, използвана за транскрипция';

  @override
  String get sttProviderSpeechmatics => 'Speechmatics';

  @override
  String get sttModelSpeed => 'Скорост';

  @override
  String get whisperModelSizeTiny => 'Много малък';

  @override
  String get transcriptionLanguage => 'Език на транскрипцията';

  @override
  String get transcriptionLanguageDesc => 'Изберете езика за транскрипция на речта';

  @override
  String get whisperModel => 'Модел Whisper';

  @override
  String get whisperModelDesc => 'Изберете модела за транскрипция на устройството';

  @override
  String get downgradeToFreemiumTitle => 'Преминаване към безплатния план?';

  @override
  String get downgradeLimitationsHeading => 'Ще срещнете следните ограничения:';

  @override
  String get downgradeLimitBattery => '7 пъти по-голям разход на батерия';

  @override
  String get downgradeLimitQuality => '30% по-ниско качество на транскрипцията';

  @override
  String get downgradeLimitDelay => 'Забавяне от 5–7 секунди';

  @override
  String get downgradeLimitSpeakers => 'Няма разпознаване на говорители';

  @override
  String get downgradeAnyway => 'Понижи въпреки това';

  @override
  String get googleCalendarNotConnected => 'Google Календар не е свързан';

  @override
  String get googleCalendarConnectPrompt =>
      'Свържете Google Календар, за да свързвате разговори със събития в календара.';

  @override
  String linkedToEvent(String title) {
    return 'Свързано с „$title“';
  }

  @override
  String get failedToLinkCalendarEvent => 'Свързването със събитие от календара не бе успешно';

  @override
  String get thanksForYourFeedback => 'Благодарим за обратната връзка!';

  @override
  String get copyMessage => 'Копиране на съобщението';

  @override
  String get searchSettings => 'Търсене в настройките';

  @override
  String get errorLoadingAudio => 'Грешка при зареждане на аудиото';

  @override
  String get rayBanMetaMicPickerTitle => 'Изберете микрофона на Ray-Ban Meta';

  @override
  String get rayBanMetaMicPickerDescription =>
      'Изберете Bluetooth микрофона на очилата. Музиката спира, докато Omi го използва.';

  @override
  String get rayBanMetaMicPickerEmpty =>
      'Не са намерени Bluetooth микрофони. Свържете очилата в настройките на iPhone и опитайте отново.';

  @override
  String get rayBanMetaMicPickerLoadError =>
      'Bluetooth микрофоните не можаха да се заредят. Проверете дали Bluetooth е включен и опитайте отново.';

  @override
  String get rayBanMetaMicPickerConnectError =>
      'Неуспешно свързване с този микрофон. Уверете се, че е свързан в настройките на iPhone.';

  @override
  String get syncStatusTooOld => 'Твърде стар за синхронизиране — Omi не може да го приеме';

  @override
  String get planSheetChooseYourPlan => 'Изберете плана, който ви подхожда.';

  @override
  String get availableOnMacMobileWeb => 'Достъпно на Mac, мобилни устройства и в мрежата';

  @override
  String get popularBadge => 'ПОПУЛЯРЕН';

  @override
  String get worksOnDesktop => 'Работи на настолен компютър';

  @override
  String get noDesktopAccess => 'Не работи на настолен компютър';

  @override
  String annualBillingSummary(int months, String price) {
    return '$months месеца / $price';
  }

  @override
  String monthsFreeBadge(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count месеца безплатно',
      one: '1 месец безплатно',
    );
    return '$_temp0';
  }

  @override
  String get freemiumLimitsIntro =>
      'Omi е безплатен, но безплатната версия има ограничения, които влияят на изживяването ви:';

  @override
  String get downgradeLimitDelayNotRealTime => 'Забавяне от 5-7 секунди (не в реално време)';

  @override
  String get downgradeToFreemiumAction => 'Преминаване към безплатен план';

  @override
  String get getFreeUnlimitedAccess => 'Получете Omi Pro безплатно';

  @override
  String get shareDataForTraining => 'Споделяне на данни за обучение';

  @override
  String get yourRequestUnderReview => 'Заявката ви се разглежда';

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
    return 'За: $title';
  }

  @override
  String get askAboutThisConversation => 'Попитай за това';

  @override
  String get sendRawAudioToOmi => 'Изпращане на необработен звук към Omi';

  @override
  String get sendRawAudioToOmiDescription =>
      'Ако изключите тази опция, ще спре изпращането на копие от аудиото на живо заедно с транскрипцията от вашия доставчик. Гласовите въпроси и други функции все още могат да изпращат аудио до Omi.';

  @override
  String get findDevice => 'Намери';

  @override
  String get diagnosticsShareFailed => 'Диагностиката не можа да бъде споделена. Опитайте отново.';

  @override
  String get appDisabledTitle => 'Това приложение е деактивирано и не може да бъде инсталирано.';

  @override
  String get appDisabledWebhookFailures => 'Крайната му точка се проваля 72 часа поред, затова доставките бяха спрени.';

  @override
  String get appDisabledGeneric => 'Деактивирано е от Omi.';

  @override
  String get appDisabledOwnerHint =>
      'Първо поправете крайната точка — повторното активиране проверява отново всеки конфигуриран URL.';

  @override
  String get appReEnable => 'Активирай отново';

  @override
  String get appReEnableFailedTitle => 'Повторното активиране не бе успешно';

  @override
  String get appReEnableFailedBody => 'Това приложение не можа да бъде активирано отново. Опитайте пак.';

  @override
  String appDisabledOn(String date) {
    return 'Деактивирано на $date.';
  }

  @override
  String appDisabledLastError(String error) {
    return 'Последна грешка: $error.';
  }

  @override
  String get prerecordedTranscript => 'Предварително записано';

  @override
  String get pendantRecordingSyncBlocked =>
      'Pendant все още записва, затова съхраненото аудио не може да бъде прехвърлено. Натиснете бутона на Pendant, за да спрете записа, и синхронизирайте отново.';

  @override
  String get pendantFullSyncBlocked =>
      'Паметта на Pendant е пълна и той все още е в режим на запис, затова съхраненото аудио не може да бъде прехвърлено. Натиснете бутона на Pendant, за да спрете записа, и след това синхронизирайте отново.';

  @override
  String speechProfileOwnerTitle(String name) {
    return 'Гласов профил на $name';
  }

  @override
  String get play => 'Възпроизвеждане';

  @override
  String get redo => 'Запис отново';

  @override
  String get answerWithYourVoice => 'Отговорете с гласа си:';

  @override
  String get speechProfileTopicLocation => 'Къде живеете?';

  @override
  String get speechProfileTopicWork => 'Какво работите?';

  @override
  String get speechProfileTopicGoal => 'Каква е дългосрочната ви цел?';

  @override
  String get transcriptionNoAudio => 'Транскрипцията не получава аудио';

  @override
  String get tapPlusToStartRecording => 'Докоснете бутона за запис, за да започнете запис';

  @override
  String get chatBlockTask => 'Задача';

  @override
  String get chatBlockGoal => 'Цел';

  @override
  String get chatBlockConversation => 'Разговор';

  @override
  String get chatBlockMemory => 'Спомен';

  @override
  String get chatBlockPerson => 'Човек';

  @override
  String get chatBlockUndone => 'Отменено';

  @override
  String get chatBlockUndoFailed => 'Тази промяна не можа да бъде отменена';

  @override
  String get chatBlockQuestion => 'Въпрос';

  @override
  String get chatBlockOpenInGoals => 'Отваряне в „Цели“';

  @override
  String get chatBlockOpenConversation => 'Отваряне на разговора';

  @override
  String get chatBlockOpenInMemories => 'Отваряне в „Спомени“';

  @override
  String get chatBlockUnavailable => 'Вече не е налично';

  @override
  String get chatBlockRecommendedNextSteps => 'Препоръчани следващи стъпки';

  @override
  String get couldNotLoadMemories => 'Неуспешно зареждане на спомените';

  @override
  String get couldNotLoadKnowledgeGraph => 'Неуспешно зареждане на графа на знанията';

  @override
  String get speechToTextUnavailableDesc =>
      'Преобразуването на реч в текст не е налично в момента. Проверете интернет връзката и настройките за разпознаване на реч на устройството си, след което опитайте отново.';

  @override
  String get speechProfileEnrollmentPrompt =>
      'За да знае Omi кой глас е вашият — говорете за каквото искате около 5 секунди.';

  @override
  String get home => 'Начало';

  @override
  String get failedToUpdateBaselineStatus => 'Не можа да се актуализира този спомен. Опитайте отново.';

  @override
  String get unstarConversation => 'Премахни звездата от разговора';

  @override
  String get moreOptions => 'Още опции';

  @override
  String get filterByDate => 'Филтриране по дата';

  @override
  String get memoryGraph => 'Граф на спомените';

  @override
  String voiceRecognitionStatus(String status) {
    String _temp0 = intl.Intl.selectLogic(
      status,
      {
        'ready': 'Гласът е готов за разпознаване',
        'saved_sample_awaiting_embedding': 'Запазена проба, изчаква обработка на гласа',
        'not_learned': 'Гласът не е научен',
        'other': 'Състоянието на гласа е неизвестно',
      },
    );
    return '$_temp0';
  }

  @override
  String get tagSpeakerIncludingLaterSpeech => 'Маркирай и по-късната реч на този говорител';

  @override
  String get updateSummaryWithNewNames => 'Актуализирай резюмето с новите имена';

  @override
  String get syncStatusUnsupportedAudio => 'Звукът не може да се прочете — синхронизирането е невъзможно';

  @override
  String chatStarterPrompt(String kind) {
    String _temp0 = intl.Intl.selectLogic(
      kind,
      {
        'capabilities': 'Какво можеш да направиш за мен?',
        'goal': 'Помогни ми да си поставя цел',
        'activity': 'Обобщи последните ми дейности',
        'improve': 'Как мога да се подобря?',
        'other': '',
      },
    );
    return '$_temp0';
  }

  @override
  String get nextWeek => 'Следващата седмица';

  @override
  String get clearSearch => 'Изчистване на търсенето';

  @override
  String get filterBySpeaker => 'Филтриране по говорещ';

  @override
  String get notNow => 'Не сега';

  @override
  String get discard => 'Отхвърляне';

  @override
  String get keepEditing => 'Продължи редактирането';

  @override
  String get discardChangesTitle => 'Отхвърляне на промените?';

  @override
  String get discardChangesMessage => 'Незаписаните промени ще бъдат загубени.';

  @override
  String get pause => 'Пауза';

  @override
  String deleteConversationsTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Изтриване на $count разговора?',
      one: 'Изтриване на 1 разговор?',
    );
    return '$_temp0';
  }

  @override
  String get deleteConversationsMessage =>
      'Изтриват се и свързаните задачи, аудиозаписи и спомени. Спомените, които сте написали или редактирали, остават.';

  @override
  String conversationsDeletedCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count разговора са изтрити',
      one: '1 разговор е изтрит',
    );
    return '$_temp0';
  }

  @override
  String conversationsMovedCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Преместени са $count разговора',
      one: 'Преместен е 1 разговор',
    );
    return '$_temp0';
  }

  @override
  String get failedToMoveConversations => 'Разговорите не можаха да бъдат преместени';

  @override
  String discardedConversationTitle(String duration) {
    return 'Отхвърлен · $duration';
  }

  @override
  String get noConversationsHeroMessage =>
      'Разговорите, които записвате, се появяват тук. Докоснете бутона за запис на началния екран, за да запишете първия.';

  @override
  String get conversationMap => 'Карта на разговорите';

  @override
  String conversationCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count разговора',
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
  String get skipBack10Seconds => 'Назад с 10 секунди';

  @override
  String get skipForward10Seconds => 'Напред с 10 секунди';

  @override
  String get failedToShareRecap => 'Обобщението не можа да бъде споделено';

  @override
  String get captureOfflineBuffering => 'Офлайн, буфериране';

  @override
  String captureOfflineBufferingFor(int minutes) {
    return 'Офлайн, буфериране · $minutes мин';
  }

  @override
  String get memoryDetailsTitle => 'Спомен';

  @override
  String get editMemoryTitle => 'Редактиране на спомен';

  @override
  String get newMemoryTitle => 'Нов спомен';

  @override
  String get memoryReadOnlyHint => 'Този спомен се пази като история и не може да се редактира.';

  @override
  String get openConversation => 'Отваряне на разговора';

  @override
  String get memoryGraphTitle => 'Графика на спомените';

  @override
  String get memoryReviewTitle => 'Какво научих днес';

  @override
  String get memoryReviewRight => 'Вярно';

  @override
  String get memoryReviewWrong => 'Грешно';

  @override
  String get memoryReviewFix => 'Поправи';

  @override
  String get memoryReviewConfirmed => 'Потвърдено.';

  @override
  String get memoryReviewDropped => 'Премахнато от вашите спомени.';

  @override
  String get memoryReviewUpdated => 'Обновено.';

  @override
  String get memoryReviewSaveFailed => 'Неуспешно запазване, опитайте отново';

  @override
  String get indentTask => 'Увеличи отстъпа';

  @override
  String get outdentTask => 'Намали отстъпа';

  @override
  String get goalDeleted => 'Целта е изтрита';

  @override
  String get sharedTasksAcceptFailed => 'Задачите не можаха да бъдат приети. Може вече да сте приели това споделяне.';

  @override
  String get pausePlayback => 'Пауза';

  @override
  String get deleteSample => 'Изтриване на образеца';

  @override
  String get deletePersonTitle => 'Изтриване на човека?';

  @override
  String get deletePersonLabel => 'Изтриване на човека';

  @override
  String get noPeopleYet => 'Все още няма хора';

  @override
  String deleteTasksTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Изтриване на $count задачи?',
      one: 'Изтриване на 1 задача?',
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
      other: 'Имате $count незавършени задачи',
      one: 'Имате 1 незавършена задача',
    );
    return '$_temp0';
  }

  @override
  String sharedTasksAdded(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count задачи са добавени към списъка ви',
      one: '1 задача е добавена към списъка ви',
    );
    return '$_temp0';
  }

  @override
  String sharedTasksAddButton(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Добави $count задачи',
      one: 'Добави 1 задача',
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
    return 'Експортирано в $platform';
  }

  @override
  String taskDueDate(String date) {
    return 'Срок: $date';
  }

  @override
  String get linkEvent => 'Свързване на събитие';

  @override
  String get noCalendarEventsNearby => 'Няма намерени събития в календара около това време.';

  @override
  String get suggestedEvent => 'Предложено';

  @override
  String get openInGoogleCalendar => 'Отваряне в Google Календар';

  @override
  String get shareWithAttendees => 'Споделяне с участниците';

  @override
  String get unlinkCalendarEvent => 'Премахване на връзката със събитието';

  @override
  String meetingNotesSubject(String title) {
    return 'Бележки: $title';
  }

  @override
  String get previousResult => 'Предишен резултат';

  @override
  String get nextResult => 'Следващ резултат';

  @override
  String get playFromHere => 'Пусни оттук';

  @override
  String get shareConversationQuestion => 'Споделяне на разговора?';

  @override
  String get conversationTasksEmptyMessage => 'Задачите от този разговор ще се появят тук.';

  @override
  String get noPendingTasks => 'Няма чакащи задачи';

  @override
  String nCompleted(int count) {
    return '$count завършени';
  }

  @override
  String get identifySpeaker => 'Разпознаване на говорещия';

  @override
  String get couldNotLoadCheckout =>
      'Страницата за плащане не можа да се зареди. Проверете връзката си и опитайте отново.';

  @override
  String get phoneFreeCallLimitReached =>
      'Месечният лимит на безплатни обаждания е достигнат. Нулира се следващия месец.';

  @override
  String get couldNotLoadImportHistory => 'Историята на импортирането не можа да се зареди';

  @override
  String get phoneCallButton => 'Обаждане';

  @override
  String get searchContacts => 'Търсене на контакти';

  @override
  String get phoneContactsAccessTitle => 'Разрешаване на достъп до контакти';

  @override
  String get phoneSelectCountryTitle => 'Изберете държава';

  @override
  String get phoneNoVerifiedNumbersTitle => 'Няма потвърдени номера';

  @override
  String get phoneNoVerifiedNumbersMessage => 'Потвърдете номера си, за да се обаждате чрез Omi.';

  @override
  String get phoneDeleteNumberFailed => 'Номерът не можа да бъде изтрит';

  @override
  String get forgetDeviceConfirmTitle => 'Да се забрави ли устройството?';

  @override
  String get forgetDeviceConfirmMessage => 'Omi ще спре да се свързва с това устройство.';

  @override
  String get deviceForgottenMessage => 'Устройството е забравено';

  @override
  String get unpairDeviceConfirmTitle => 'Да се прекрати ли сдвояването?';

  @override
  String get rollBack => 'Връщане';

  @override
  String dataRateKbps(String rate) {
    return '$rate kbps';
  }

  @override
  String get diagnosticsExportTitle => 'Диагностика на устройството Omi';

  @override
  String get diagnosticsFailBadge => 'Неуспех';

  @override
  String diagnosticsReconnectedIn(String duration) {
    return 'свързано отново след $duration';
  }

  @override
  String timeCompactDays(int count) {
    return '$countд';
  }

  @override
  String durationAgo(String duration) {
    return 'преди $duration';
  }

  @override
  String get sttLanguageFollowsPrimary => 'Следва основния ви език';

  @override
  String get creatorPayouts => 'Изплащания за създатели';

  @override
  String get sttLanguageOverride => 'Промени';

  @override
  String get sttUsePrimaryLanguage => 'Използване на основния език';

  @override
  String sttPrimaryLanguageUnsupported(String language, String fallback) {
    return 'Този доставчик не поддържа $language, затова използва $fallback.';
  }

  @override
  String deviceRamBelowMinimum(String ram) {
    return 'Открита RAM: $ram GB. Препоръчителен минимум: 4 GB.';
  }

  @override
  String olderIphoneModelDetected(String model) {
    return 'Открит модел: $model (по-стар от iPhone XS). Разпознаването на устройството може да е по-бавно.';
  }

  @override
  String get copyLogs => 'Копиране на журналите';

  @override
  String get openProviderDocs => 'Отваряне на документацията';

  @override
  String get getApiKey => 'Вземете API ключ';

  @override
  String get showApiKey => 'Показване на API ключа';

  @override
  String get hideApiKey => 'Скриване на API ключа';

  @override
  String removeVocabularyWord(String word) {
    return 'Премахване на $word';
  }

  @override
  String vocabularyWordCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count думи',
      one: '1 дума',
    );
    return '$_temp0';
  }

  @override
  String phoneFreeCallsRemaining(int remaining, int limit) {
    return 'Остават $remaining от $limit безплатни обаждания този месец';
  }

  @override
  String phoneFreeCallsRemainingWithMax(int remaining, int limit, int minutes) {
    return 'Остават $remaining от $limit безплатни обаждания този месец · до $minutes мин всяко';
  }

  @override
  String get appCreators => 'Създатели на приложения';

  @override
  String get homeScreen => 'Начален екран';

  @override
  String get phoneCalls => 'Телефонни обаждания';

  @override
  String get vadGate => 'VAD Gate';

  @override
  String get vadGateDescription => 'Пропуска тихия звук преди транскрипцията, за да намали разходите.';

  @override
  String get flashCustomFirmware => 'Инсталиране на собствен фърмуер';

  @override
  String get flashCustomFirmwareDescription => 'Инсталирайте собствени компилации на фърмуера';

  @override
  String get selectFirmwareZip => 'Изберете ZIP файл с фърмуер';

  @override
  String get customFirmwareWarning =>
      'Собственият фърмуер може да повреди устройството ви. Уверете се, че това е валидна компилация на фърмуера на Omi, и не прекъсвайте връзката по време на обновяването.';

  @override
  String get firmwareFlashed => 'Фърмуерът е инсталиран';

  @override
  String get deviceWillRestart => 'Устройството ще се рестартира.';

  @override
  String get exportFailedTryAgain => 'Експортирането не бе успешно. Опитайте отново.';

  @override
  String firmwareFlashTarget(String deviceName) {
    return 'Устройство: $deviceName';
  }

  @override
  String get keepSubscription => 'Запази абонамента';

  @override
  String get couldNotLoadPage => 'Страницата не можа да се зареди. Проверете връзката си и опитайте отново.';

  @override
  String leaveFlowStepOf(int current, int total) {
    return 'Стъпка $current от $total';
  }

  @override
  String get sharedTasksLinkExpired => 'Тези споделени задачи не са намерени или връзката е изтекла.';

  @override
  String get sharedTasksUnknownSender => 'Някой';

  @override
  String get allow => 'Разреши';

  @override
  String get permissionAllowed => 'Разрешено';

  @override
  String get permissionBlockedHint => 'Изключено в Настройки. Разрешете го там, за да го използвате.';

  @override
  String get useDifferentAccount => 'Използване на друг акаунт';

  @override
  String onboardingStepOf(int current, int total) {
    return 'Стъпка $current от $total';
  }

  @override
  String get onboardingCompleteMessage =>
      'Оставете Omi да работи няколко дни. Вашите разговори, спомени и задачи ще започнат да се попълват.';

  @override
  String get cantFindDeviceHint =>
      'Не намирате устройството си? Уверете се, че е включено и близо до телефона, и сканирайте отново.';

  @override
  String get scanAgain => 'Сканиране отново';

  @override
  String get howToPair => 'Как да сдвоите';

  @override
  String get contactSupportAction => 'Свържете се с поддръжката';

  @override
  String deviceOfflineWakeHint(String deviceName) {
    return '$deviceName е офлайн. Натиснете бутона му, за да го събудите, и опитайте отново.';
  }

  @override
  String batteryLevelSemantics(int level) {
    return 'Батерия $level%';
  }

  @override
  String get updateOmiGlassFirmware => 'Актуализиране на фърмуера на OmiGlass';

  @override
  String get deviceConnecting => 'Свързване…';

  @override
  String get recordOptionsTip => 'Съвет: докоснете стрелката на бутона за запис, за да запишете телефонно обаждане.';

  @override
  String get firmwareUpdateFailedTitle => 'Неуспешна актуализация';

  @override
  String get firmwareUpdateFailedMessage =>
      'Актуализацията не завърши. Устройството ви е с текущия фърмуер и е безопасно за използване. Дръжте го заредено и близо до телефона и опитайте отново.';

  @override
  String get firmwareDownloadFailedMessage =>
      'Актуализацията не можа да бъде изтеглена и устройството не е променено. Проверете интернет връзката и опитайте отново.';

  @override
  String get firmwareBatteryUnavailable =>
      'Нивото на батерията все още не е налично. Изчакайте малко и се свържете отново, ако това продължи.';

  @override
  String firmwareBatteryTooLow(int level) {
    return 'Батерията е $level%. Заредете устройството поне до 30%, преди да актуализирате.';
  }

  @override
  String get startUpdate => 'Започване на актуализацията';

  @override
  String get otaNotSupported => 'Този фърмуер не може да се актуализира през Wi-Fi.';

  @override
  String otaConnectFailed(String deviceName) {
    return 'Неуспешно свързване с $deviceName. Дръжте го включено и наблизо и опитайте отново.';
  }

  @override
  String get otaUpdateUnavailable => 'Тази актуализация не е налична в момента. Опитайте по-късно.';

  @override
  String get otaStarting => 'Започване на актуализацията…';

  @override
  String get otaStartFailed =>
      'Актуализацията не можа да започне. Проверете името и паролата на Wi-Fi и опитайте отново.';

  @override
  String otaRebooting(String deviceName) {
    return '$deviceName се рестартира с новия фърмуер.';
  }

  @override
  String get otaUpdateCancelled => 'Актуализацията е отменена';

  @override
  String get cancelUpdate => 'Отказ на актуализацията';

  @override
  String get otaKeepNearby =>
      'По време на актуализацията дръжте устройството включено и наблизо и не затваряйте приложението.';

  @override
  String get otaWifiConnecting => 'Свързване с Wi-Fi…';

  @override
  String get otaWifiConnected => 'Свързано с Wi-Fi';

  @override
  String get otaWifiFailed => 'Неуспешно свързване с Wi-Fi. Проверете името на мрежата и паролата.';

  @override
  String get otaDownloadFailed => 'Изтеглянето на фърмуера не бе успешно. Проверете Wi-Fi връзката и опитайте отново.';

  @override
  String get otaInstallFailed => 'Инсталирането не бе успешно. Устройството ви е с текущия фърмуер.';

  @override
  String otaUpdatedMessage(String deviceName) {
    return '$deviceName е актуализирано и ще се рестартира само.';
  }

  @override
  String get showPassword => 'Показване на паролата';

  @override
  String get hidePassword => 'Скриване на паролата';

  @override
  String get appNotFoundOrRemoved => 'Това приложение вече не е достъпно';

  @override
  String get startupFailedTitle => 'Omi не можа да стартира';

  @override
  String get startupFailedMessage => 'Нещо се обърка при стартирането на Omi. Проверете връзката си и опитайте отново.';

  @override
  String get startupFailedConfigMessage =>
      'Тази версия на Omi има проблем с конфигурацията. Това не е проблем с вашето устройство. Свържете се с поддръжката и включете подробностите по-долу.';

  @override
  String get discardRecordingTitle => 'Отхвърляне на записа?';

  @override
  String get discardRecordingMessage =>
      'Вашата гласова проба все още не е запазена. Ако излезете сега, тя ще бъде отхвърлена.';

  @override
  String get keepRecording => 'Продължи записването';

  @override
  String get view => 'Преглед';

  @override
  String appDataAccessTitle(String appName) {
    return 'Да се разреши ли достъп на $appName?';
  }

  @override
  String appDataAccessMessage(String appName) {
    return '$appName ще получава вашите разговори, спомени и записи на сървъра на разработчика си. Omi не носи отговорност как се използват тези данни там.';
  }

  @override
  String appDisabledNamed(String appName) {
    return '$appName е деактивирано';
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
    return 'Екранна снимка $index от $total';
  }

  @override
  String chatWithApp(String appName) {
    return 'Чат с $appName';
  }

  @override
  String appSettingsLabel(String appName) {
    return 'Настройки на $appName';
  }

  @override
  String get appOptions => 'Опции на приложението';

  @override
  String get cancelSubscriptionKeepAccessMessage => 'Ще запазите достъпа до края на текущия период на плащане.';

  @override
  String get chatSendMessage => 'Изпрати съобщение';

  @override
  String get chatAddAttachment => 'Добави прикачен файл';

  @override
  String get removeAttachment => 'Премахни прикачения файл';

  @override
  String get chatRemoveSelectedText => 'Премахни цитирания текст';

  @override
  String get chatOfflineHint => 'Нямате връзка. Свържете се отново, за да изпращате съобщения.';

  @override
  String get chatReplyFailed => 'Omi не успя да отговори. Проверете връзката си и опитайте отново.';

  @override
  String disableAppNamed(String appName) {
    return 'Деактивирай $appName';
  }

  @override
  String get whatWentWrong => 'Какво се обърка?';

  @override
  String get selectAReason => 'Изберете причина';

  @override
  String get submit => 'Изпрати';

  @override
  String get feedbackReasonTooVerbose => 'Твърде многословно';

  @override
  String get feedbackReasonIncorrect => 'Грешно или измислено';

  @override
  String get feedbackReasonNotHelpful => 'Безполезно или неуместно';

  @override
  String get feedbackReasonIgnoredInstructions => 'Не следва инструкциите';

  @override
  String get additionalFeedbackOptional => 'Допълнителна обратна връзка (по избор)';

  @override
  String get helpful => 'Полезно';

  @override
  String daySummaryForDate(String date) {
    return 'Обобщение на деня · $date';
  }

  @override
  String get chatStarterYesterday => 'Какво правих вчера?';

  @override
  String get chatStarterDoDifferently => 'Какво мога да направя различно днес?';

  @override
  String get chatStarterTeachMe => 'Можеш ли да ме научиш на нещо ново?';

  @override
  String get thinking => 'Мисля';

  @override
  String get couldNotLoadWhatsNew => 'Новостите не можаха да се заредят';

  @override
  String get githubRepositoryUrl => 'URL на хранилище в GitHub';

  @override
  String get githubRepositoryUrlHint => 'Връзка към хранилището с изходния код на приложението';

  @override
  String get triggerEvents => 'Задействащи събития';

  @override
  String get noAppsInCategoryYet => 'Все още няма приложения в тази категория';

  @override
  String get scopes => 'Обхвати';

  @override
  String get aiAppGeneratorBannerTitle => 'Създайте приложение с ИИ с едно докосване';

  @override
  String get refreshManifest => 'Опресни манифеста';

  @override
  String versionLabel(String version) {
    return 'Версия $version';
  }

  @override
  String appUsersCount(int count) {
    return '$count+ потребители';
  }

  @override
  String get discovery => 'Открытие';

  @override
  String get chatBlockShowMore => 'Покажи още';

  @override
  String get chatBlockShowLess => 'Покажи по-малко';

  @override
  String get triggerEvent => 'Задействащо събитие';

  @override
  String get webhookUrl => 'URL адрес на webhook';

  @override
  String get appHomeUrl => 'URL на началната страница на приложението';

  @override
  String get authUrl => 'URL за удостоверяване';

  @override
  String get setupCompletedUrl => 'URL за завършена настройка';

  @override
  String get chatToolsManifestUrl => 'URL на манифеста с инструменти за чат';

  @override
  String get invalidWebhookUrlError => 'Моля, въведете валиден URL адрес на webhook';

  @override
  String get githubRepositoryUrlRequired => 'URL адресът на хранилището в GitHub е задължителен';

  @override
  String get removeScreenshot => 'Премахване на екранната снимка';

  @override
  String get addScreenshot => 'Добавяне на екранна снимка';

  @override
  String get aiGenRegenerateIcon => 'Генериране на иконата отново';

  @override
  String categoryAppCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count приложения',
      one: '1 приложение',
    );
    return '$_temp0';
  }

  @override
  String get generateDescription => 'Генерирай описание';

  @override
  String get selectImageFileTitle => 'Изберете файл с изображение';

  @override
  String get selectThumbnailImageTitle => 'Изберете миниатюрно изображение';

  @override
  String get appIdNotFoundError => 'ID на приложението не е намерено';

  @override
  String get manifestRefreshedSuccess => 'Манифестът е обновен успешно';

  @override
  String get manifestRefreshFailed => 'Неуспешно опресняване на манифеста';

  @override
  String get captureRecordingsSheetTitle => 'Записи на този разговор';

  @override
  String get captureRecordingSeparate => 'Отдели…';

  @override
  String get captureRecordingSeparateTitle => 'Да се отдели ли този запис?';

  @override
  String captureRecordingSeparateMessage(String recording) {
    return '$recording ще се показва като отделен разговор и няма да бъде групиран отново с това събитие.';
  }

  @override
  String get captureRecordingSeparateConfirm => 'Отдели';

  @override
  String get captureRecordingSeparateFailed => 'Неуспешно отделяне. Опитайте отново.';

  @override
  String get captureRecordingOpenFailed => 'Този запис не можа да се отвори.';

  @override
  String get captureRecordingViewing => 'Разглеждате този запис';

  @override
  String captureRecordedBy(String devices) {
    return 'Записано от $devices';
  }

  @override
  String get captureSourceDesktop => 'Компютър';

  @override
  String get renameConversation => 'Преименувай';

  @override
  String captureRecordingsCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count записа',
      one: '1 запис',
    );
    return '$_temp0';
  }

  @override
  String get captureSourcePendant => 'Висулка';

  @override
  String get conversationDeveloperTools => 'Инструменти за разработчици в разговорите';

  @override
  String get conversationDeveloperToolsDescription =>
      'Показване на „Копиране на ID на разговора“ и „Тестване на подкана“ в менюто на разговора';

  @override
  String participantsSummary(String name, int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count други',
      many: '$count други',
      few: '$count други',
      one: '1 друг',
    );
    return '$name + $_temp0';
  }

  @override
  String get recordingAndTranscription => 'Запис и транскрипция';

  @override
  String get notificationsAndDisplay => 'Известия и показване';

  @override
  String get helpAndAbout => 'Помощ и информация';

  @override
  String get speakerTagPromptTitle => 'Помогнете на Omi да разпознава гласове';

  @override
  String get speakerTagPromptIsThisYou => 'Това бяхте ли вие?';

  @override
  String speakerTagPromptIsThisPerson(String name) {
    return 'Това $name ли е?';
  }

  @override
  String get speakerTagPromptWhoIsThis => 'Кой е това?';

  @override
  String get speakerTagPromptThatsMe => 'Това съм аз';

  @override
  String get speakerTagPromptNotMe => 'Не съм аз';

  @override
  String get speakerTagPromptSomeoneNew => 'Някой нов';

  @override
  String get speakerTagPromptDontKnow => 'Някой, когото не познавам';

  @override
  String get speakerTagPromptNotSure => 'Не съм сигурен';

  @override
  String get speakerTagPromptPlayClip => 'Пусни откъса';

  @override
  String get speakerTagPromptSaveVoicesTitle => 'Запомняй гласовете на хората, които назовеш';

  @override
  String get speakerTagPromptSaveVoicesBody =>
      'Omi пази кратък гласов образец, за да ги разпознае следващия път. Можете да промените това по всяко време в Настройки.';

  @override
  String get speakerTagPromptThanks => 'Благодарим! Omi ще разпознава гласовете все по-добре.';

  @override
  String get speakerTagPromptNameHint => 'Име';

  @override
  String get speakerTagPromptClipUnavailable => 'Откъсът не може да бъде пуснат';

  @override
  String get speakerTagPromptAnswerFailed => 'Не можа да се запази. Моля, опитайте отново.';

  @override
  String get voiceSettingsAskToTag => 'Питай ме за гласовете';

  @override
  String get voiceSettingsAskToTagSubtitle => 'От време на време Omi ще пита кой е говорил в последните ви разговори';

  @override
  String get voiceSettingsSaveOthersSubtitle =>
      'Когато назовете някого, Omi пази кратък гласов образец, за да го разпознае следващия път';

  @override
  String get leaveBlank => 'Оставете празно';

  @override
  String get mcpOAuthSetup =>
      'В claude.ai добавете персонализиран конектор и поставете URL адреса на сървъра. Ако Claude поиска разширен OAuth Client ID, използвайте стойността по-долу и оставете тайната празна — никога не използвайте вашия MCP API ключ като OAuth тайна.';

  @override
  String get claudeCode => 'Claude Code';

  @override
  String get addToClaudeCodeConfig => 'Добавяне към ~/.claude.json';

  @override
  String get claudeDesktopConnectorSetup =>
      'В Claude Desktop → Settings → Connectors добавете персонализиран конектор и поставете URL адреса на сървъра. Ако Claude поиска разширен OAuth Client ID, използвайте стойността по-долу и оставете тайната празна — никога не използвайте вашия MCP API ключ като OAuth тайна.';

  @override
  String get transcriptionUnavailableRecordingContinues =>
      'Транскрипциите са недостъпни, записването продължава на устройството и ще бъде обработено по-късно';

  @override
  String transcriptionsPendingFraction(int pending, int total) {
    return 'Чакащи транскрипции $pending/$total';
  }

  @override
  String get captureSourceCall => 'Обаждане';

  @override
  String get captureSourcePhoneMic => 'Микрофон на телефона';

  @override
  String captureStatusWithSource(String status, String source) {
    return '$status · $source';
  }

  @override
  String get resume => 'Продължи';

  @override
  String get finish => 'Приключи';

  @override
  String get pendantPausedResumesWhenYouFinish => 'Висулката е на пауза · продължава, когато приключите';

  @override
  String get pendantIsListeningTitle => 'Висулката ви слуша';

  @override
  String get oneSourceAtATime => 'Omi записва само от един източник наведнъж.';

  @override
  String get recordWithPhoneInstead => 'Запис с телефона вместо това';

  @override
  String get pendantPausesUntilYouFinish => 'Висулката е на пауза, докато приключите';

  @override
  String get pendantPausesDuringCall => 'Висулката е на пауза по време на обаждането';

  @override
  String get keepUsingPendant => 'Продължи с висулката';

  @override
  String get recordWith => 'Запис с';

  @override
  String get moreWaysToRecord => 'Още начини за запис';

  @override
  String get openCall => 'Отвори обаждането';

  @override
  String get captureRecoveryBannerTitle => 'Omi не изпраща аудио';

  @override
  String get phoneRecordingBlockedByPendantBatch =>
      'Спрете Transcribe Later на висулката си, преди да записвате с телефона.';

  @override
  String get captureNotTranscribing => 'Без транскрипция';

  @override
  String get captureAudioSavedTranscribesLater => 'Аудиото е запазено, транскрипция по-късно';

  @override
  String get captureBannerTryReconnect => 'Опитайте отново връзката';

  @override
  String get captureBannerRetrySync => 'Повтори синхронизацията';

  @override
  String get captureWedgeBleExplanation =>
      'Връзката по Bluetooth с вашия Omi прекъсна, така че звукът не стига до приложението. Omi продължава да записва на устройството и ще се синхронизира, щом връзката се възстанови. Повторният опит възстановява връзката; ако продължава да се проваля, проверете устройството си в Настройки > Устройство.';

  @override
  String get captureConnecting => 'Свързване…';

  @override
  String get captureNoAudioDetail => 'Висулката е свързана, но до телефона не достига звук';

  @override
  String get captureIngressNeedsReconnect => 'Аудиото не достига до приложението — свържете отново Omi';

  @override
  String get captureIngressNeedsReconnectExplanation =>
      'Приложението вече не получава звук от устройството Omi и не успя да възстанови връзката автоматично. Откъснете и свържете отново устройството — от настройките на устройството или като го изключите и включите. Звук, запазен на устройството, ще се синхронизира по-късно.';

  @override
  String get captureStillRecording => 'Записът продължава';

  @override
  String get captureMicInUseElsewhere => 'Микрофонът се използва от друго приложение';

  @override
  String get captureMicInterruptedDetail =>
      'Обаждане или друго приложение зае микрофона, затова Omi не може да чува в момента. Omi ще продължи сам, когато микрофонът се освободи. Всичко записано дотук е запазено.';

  @override
  String get captureCustomSttUnreachableDetail =>
      'Вашата собствена услуга за преобразуване на реч в текст е недостъпна. Omi пази аудиото на този телефон и ще го изпрати, когато услугата се върне. Нищо не се губи.';

  @override
  String get captureStarting => 'Стартиране…';

  @override
  String get capturePhoneStorageFull => 'Паметта на телефона е пълна';

  @override
  String get captureStorageAlmostFull => 'Паметта е почти пълна';

  @override
  String participantsSummaryUncounted(String name) {
    return '$name и други';
  }

  @override
  String get deviceOnboardingVoiceReplyTitle => 'Чуйте отговорите на Omi';

  @override
  String get deviceOnboardingVoiceReplySample => 'Готово. Следващата ви среща започва след двадесет минути.';

  @override
  String get deviceOnboardingAllSetTitle => 'Всичко е готово';

  @override
  String get deviceOnboardingAllSetSubtitle => 'Докоснете ред, за да го прегледате или промените.';

  @override
  String get deviceOnboardingAllSetSinglePressBadge => '1×';

  @override
  String get deviceOnboardingAllSetDoublePressBadge => '2×';

  @override
  String get deviceOnboardingVoiceReplySubtitle => 'Когато питате с бутона, Omi може да прочете отговора си на глас.';

  @override
  String get deviceOnboardingVoiceReplyPreviewIdle => 'Чуйте последния си отговор';

  @override
  String get deviceOnboardingVoiceReplyPreviewPlaying => 'Пускане на последния ви отговор...';

  @override
  String deviceOnboardingVoiceReplyPreviewThroughDevice(String device) {
    return 'Чрез $device';
  }

  @override
  String get deviceOnboardingVoiceReplyPreviewThroughPhoneSpeaker => 'През високоговорителя на телефона';

  @override
  String get deviceOnboardingVoiceReplyPreviewThroughCurrentOutput => 'Чрез текущия аудио изход';

  @override
  String get deviceOnboardingVoiceReplyOffDescription => 'Отговорите остават на екрана. Нищо не се говори.';

  @override
  String get deviceOnboardingVoiceReplyHeadphonesDescription =>
      'Частно. Говори само чрез AirPods, Bluetooth или кабелни слушалки.';

  @override
  String get deviceOnboardingVoiceReplyAlwaysDescription =>
      'Използва високоговорителя на телефона, когато няма свързани слушалки.';

  @override
  String get deviceOnboardingVoiceReplyStatusOff => 'Omi ще мълчи. Отговорите все още се показват в приложението.';

  @override
  String deviceOnboardingVoiceReplyStatusHeadphonesConnected(String device) {
    return '$device свързан. Omi ще говори тук.';
  }

  @override
  String get deviceOnboardingVoiceReplyStatusHeadphonesDisconnected =>
      'Няма свързани слушалки. Omi мълчи, докато не свържете някои.';

  @override
  String deviceOnboardingVoiceReplyStatusAlwaysHeadphones(String device) {
    return 'Играе през $device.';
  }

  @override
  String get deviceOnboardingVoiceReplyStatusAlwaysSpeaker =>
      'Възпроизвежда на висок глас през високоговорителя на телефона.';

  @override
  String deviceOnboardingVoiceReplySettingsHint(String settings, String voiceResponse) {
    return 'Можете да промените това по всяко време в $settings › $voiceResponse';
  }

  @override
  String deviceOnboardingAllSetReplayHint(String settings, String deviceSettings, String deviceTutorial) {
    return 'Повторете тази обиколка по всяко време в $settings › $deviceSettings › $deviceTutorial';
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
  String get usageMonth => 'Този месец';

  @override
  String get usageYear => 'Тази година';

  @override
  String get usageAll => 'Цялото време';

  @override
  String get usageNow => 'now';

  @override
  String get usageChatThisMonth => 'Chat this month';

  @override
  String get appearance => 'Облик';

  @override
  String get appearanceSystem => 'Система';

  @override
  String get appearanceLight => 'Светла';

  @override
  String get appearanceDark => 'Тъмна';

  @override
  String get chatDiscardRecording => 'Отхвърляне';

  @override
  String get voiceQuestionNoSpeech => 'Не разбрах — опитайте отново';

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
  String get searchPeople => 'Търсене на хора';

  @override
  String addQueryAsNewPerson(String query) {
    return 'Добавяне на „$query“ като нов човек';
  }

  @override
  String showAllPeople(int count) {
    return 'Показване на всички хора ($count)';
  }

  @override
  String chatGreeting(String name) {
    return 'Здравей, $name, питай каквото искаш';
  }

  @override
  String get activity => 'Активност';

  @override
  String get places => 'Места';

  @override
  String get recaps => 'Обобщения';

  @override
  String get recent => 'Скорошни';

  @override
  String get searchPartialFailure => 'Някои резултати не можаха да се заредят';

  @override
  String get peopleSearchPlaceholder => 'Търсене на хора';

  @override
  String get peopleNotHeardYet => 'Все още не са чути';

  @override
  String get peopleRecent => 'Скорошни';

  @override
  String get deletePeopleMessage =>
      'Това премахва гласовите им проби и не може да бъде отменено. Репликите им в минали разговори стават безименни говорители.';

  @override
  String get personTalkTime => 'Време за говорене';

  @override
  String get personLastHeard => 'Последно чут';

  @override
  String deletePeopleTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Изтриване на $count души?',
      one: 'Изтриване на 1 човек?',
    );
    return '$_temp0';
  }

  @override
  String get peopleFilterNeedsVoice => 'Нужен глас';

  @override
  String peopleCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count души',
      one: '1 човек',
    );
    return '$_temp0';
  }

  @override
  String get noMatchingPeople => 'Няма съвпадащи хора';

  @override
  String get deselectAll => 'Размаркирай всички';

  @override
  String get voiceRecognitionSettings => 'Разпознаване на глас';

  @override
  String get greetingMorning => 'Добро утро';

  @override
  String get greetingAfternoon => 'Добър ден';

  @override
  String get greetingEvening => 'Добър вечер';

  @override
  String greetingWithName(String greeting, String name) {
    return '$greeting, $name';
  }

  @override
  String get whatDoYouWantToKnow => 'Какво искате да знаете?';

  @override
  String get askSuggestDecide => 'Какво реших днес?';

  @override
  String get askSuggestOwe => 'Какво още дължа на хората?';

  @override
  String get askSuggestNotice => 'Какво забеляза Omi?';

  @override
  String get pastChats => 'Предишни чатове';

  @override
  String get newChat => 'Нов чат';

  @override
  String get startFresh => 'Започнете отначало';

  @override
  String get noPastChats => 'Чатовете ви с Omi се показват тук.';

  @override
  String get deleteChatQuestion => 'Да се изтрие ли този чат?';

  @override
  String get deleteChatMessage => 'Ще изчезне от предишните чатове завинаги.';

  @override
  String get deleteChat => 'Изтрий чата';

  @override
  String get appsAskWith => 'Питай Omi с';

  @override
  String conversationsTodayCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count разговора днес.',
      one: '1 разговор днес.',
      zero: 'Днес няма разговори.',
    );
    return '$_temp0';
  }

  @override
  String get meetingScreenshotsTitle => 'Какво имаше на екрана';

  @override
  String get meetingScreenshotFallbackCaption => 'Екранна снимка от тази среща';

  @override
  String get deleteMeetingScreenshotTitle => 'Изтриване на екранната снимка?';

  @override
  String get deleteMeetingScreenshotMessage =>
      'Екранната снимка ще бъде премахната от бележката за тази среща. Това не може да бъде отменено.';

  @override
  String get conversationSummaryFailed => 'Резюмето не бе създадено';

  @override
  String get reconnectionsRecent => 'Повторни свързвания (последните 7 дни)';

  @override
  String get failedConnections => 'Неуспешни връзки';

  @override
  String get failedConnectionsRecent => 'Неуспешни връзки (последните 7 дни)';

  @override
  String diagnosticsCountSincePairing(int count) {
    return '$count от сдвояването';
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
  String get confidenceConfirmed => 'Потвърдено';

  @override
  String get confidenceLikely => 'Вероятно';

  @override
  String get confidenceUnverified => 'Непроверено';

  @override
  String confidenceMeterLabel(String level) {
    return 'Сигурност: $level';
  }

  @override
  String confidenceReasonLabeled(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Означихте $count пъти',
      one: 'Означихте веднъж',
    );
    return '$_temp0';
  }

  @override
  String confidenceReasonPicked(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Избран в $count предложения',
      one: 'Избран в 1 предложение',
    );
    return '$_temp0';
  }

  @override
  String confidenceReasonAutoConfirmed(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Потвърдихте $count автоматични означавания',
      one: 'Потвърдихте 1 автоматично означаване',
    );
    return '$_temp0';
  }

  @override
  String get confidenceReasonAutoOnly => 'Означено автоматично, още не е потвърдено';

  @override
  String get confidenceReasonNeverConfirmed => 'Никога не е потвърдено';

  @override
  String get confidenceReasonCorrected => 'Поправихте съвпадението';

  @override
  String get confidenceReasonVoiceReady => 'гласът е запазен';

  @override
  String get confidenceReasonNeedsVoice => 'още няма глас';

  @override
  String get confidenceReasonNotHeard => 'още не е чут';

  @override
  String get confidenceSheetTitle => 'Сигурност';

  @override
  String confidenceSummaryConfirmed(String name) {
    return 'Omi разпознава гласа на $name и вие сте го потвърдили.';
  }

  @override
  String confidenceSummaryLikely(String name) {
    return 'Omi обикновено разпознава гласа на $name, но сте го потвърдили само няколко пъти.';
  }

  @override
  String confidenceSummaryUnverified(String name) {
    return 'Още не сте означили или потвърдили $name, затова Omi не е сигурен, че познава гласа на този човек.';
  }

  @override
  String get confidenceEvidenceHeader => 'Доказателства';

  @override
  String evidenceManualLabels(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Означен от вас в $count разговора',
      one: 'Означен от вас в 1 разговор',
    );
    return '$_temp0';
  }

  @override
  String evidenceCardConfirms(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '„Да“ на $count предложения',
      one: '„Да“ на 1 предложение',
    );
    return '$_temp0';
  }

  @override
  String evidenceCardPicks(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Избран в $count предложения',
      one: 'Избран в 1 предложение',
    );
    return '$_temp0';
  }

  @override
  String evidenceAutoConfirmed(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Потвърдихте $count автоматични означавания',
      one: 'Потвърдихте 1 автоматично означаване',
    );
    return '$_temp0';
  }

  @override
  String evidenceAutoCorrected(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Променихте $count автоматични означавания на друг човек',
      one: 'Променихте 1 автоматично означаване на друг човек',
    );
    return '$_temp0';
  }

  @override
  String evidenceAutoUnconfirmed(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count автоматични означавания, още непотвърдени',
      one: '1 автоматично означаване, още непотвърдено',
    );
    return '$_temp0';
  }

  @override
  String get evidenceVoiceReady => 'Гласовата проба е готова';

  @override
  String get evidenceNoVoice => 'Още няма гласова проба';

  @override
  String get evidenceNotHeard => 'Още не е чут в разговор';

  @override
  String get evidenceNothing => 'Все още не сте го означили или потвърдили';

  @override
  String get effectCountsALot => 'Помага много';

  @override
  String get effectCounts => 'Помага';

  @override
  String get effectCountsALittle => 'Помага малко';

  @override
  String get effectBarelyCounts => 'Почти не помага';

  @override
  String get effectCountsAgainst => 'Пречи';

  @override
  String get effectNeeded => 'Нужно за „Потвърдено“';

  @override
  String get confidenceToReachConfirmed => 'Как се стига до „Потвърдено“';

  @override
  String confidenceNextVoice(String name) {
    return 'Omi има нужда и от гласова проба на $name. Означете човека при включено „Запомняне на гласове“.';
  }

  @override
  String confidenceIsConfirmed(String name) {
    return '$name: Потвърдено. Нямате нужда от нищо друго.';
  }

  @override
  String get confidenceFootnote =>
      'Вашите означавания и потвърждения са най-важни. Автоматичните означавания имат малко значение, докато не ги потвърдите.';

  @override
  String get personWhyConfidence => 'Защо?';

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
    return 'Защо $level?';
  }

  @override
  String deletePersonNamedTitle(String name) {
    return 'Изтриване на $name?';
  }

  @override
  String deletePinnedPersonMessage(String name) {
    return '$name е закачен. Гласовите проби ще бъдат премахнати, Omi ще спре да го разпознава, а в минали транскрипции ще се показва като безименен говорител. Това не може да се отмени.';
  }

  @override
  String deleteNamedPerson(String name) {
    return 'Изтрий $name';
  }

  @override
  String cleanUpUnsureCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count души, за които Omi не е сигурен',
      one: '1 човек, за когото Omi не е сигурен',
    );
    return '$_temp0';
  }

  @override
  String get cleanUpBannerBody =>
      'Повечето са грешно чути имена. Прегледайте ги и премахнете тези, които не са истински.';

  @override
  String get reviewAction => 'Прегледай';

  @override
  String get cleanUpTitle => 'Почистване';

  @override
  String cleanUpLead(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          'Omi не е сигурен за тези $count души. Повечето са имена, чути погрешно в транскрипциите. Махнете отметката на всеки, когото искате да запазите.',
      one: 'Omi не е сигурен за този човек. Махнете отметката, за да го запазите.',
    );
    return '$_temp0';
  }

  @override
  String get cleanUpPinnedNote => 'Закачените хора никога не се включват в почистването.';

  @override
  String deletePeopleCountAction(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Изтрий $count души',
      one: 'Изтрий 1 човек',
    );
    return '$_temp0';
  }

  @override
  String peopleDeletedToast(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count души са изтрити',
      one: '1 човек е изтрит',
    );
    return '$_temp0';
  }

  @override
  String get cleanUpNothingTitle => 'Няма какво да се почисти';

  @override
  String get cleanUpNothingMessage => 'В момента Omi е сигурен за всички.';

  @override
  String get selectAllSkipsPinned =>
      '„Избери всички“ пропуска закачените хора. Изтривайте ги един по един от страницата им.';

  @override
  String get pinnedNotSelectable => 'Закачен, не може да се избере';

  @override
  String get ignoredVoicesTitle => 'Игнорирани гласове';

  @override
  String get ignoredVoicesSubtitle => 'ТВ, подкасти и други гласове, означени като „Не е човек“';

  @override
  String get ignoredVoicesEmpty => 'Няма игнорирани гласове';

  @override
  String get restoreAction => 'Възстанови';

  @override
  String get voiceRestoredToast => 'Omi може отново да попита за този глас';

  @override
  String get speakerTagPromptSomeoneElse => 'Някой друг…';

  @override
  String get speakerTagPromptNotAPerson => 'Не е човек';

  @override
  String get speakerTagPromptNotSureAction => 'Не съм сигурен';

  @override
  String get speakerTagPromptThatsMeAction => 'Това съм аз';

  @override
  String get speakerTagPromptClosestVoices => 'Най-близки гласове';

  @override
  String get speakerTagPromptRecentPeople => 'Хора, с които наскоро сте говорили';

  @override
  String get voiceMatchClose => 'Близко съвпадение';

  @override
  String get voiceMatchPossible => 'Възможно съвпадение';

  @override
  String get voiceMatchWeak => 'Слабо съвпадение';

  @override
  String voiceMatchMeterLabel(String level) {
    return 'Съвпадение на гласа: $level';
  }

  @override
  String get speakerTagPromptHintIdentify => 'Вашият отговор помага на Omi да разпознае този глас следващия път.';

  @override
  String get speakerTagPromptHintOwner => 'Отговорът ви обозначава само пуснатия откъс.';

  @override
  String speakerTagPromptSavedAs(String name) {
    return 'Запазено като $name';
  }

  @override
  String get speakerTagPromptSavedAsYou => 'Запазено като вас';

  @override
  String get speakerTagPromptIgnoredNote => 'Omi няма да пита повече за този глас';

  @override
  String speakerTagPromptLabeledToast(String name) {
    return 'Означено като $name';
  }

  @override
  String get speakerTagPromptLabeledYouToast => 'Означено като вас';

  @override
  String get speakerTagPromptNotAPersonToast => 'Означено като не е човек';

  @override
  String get speakerTagPromptRejectedToast => 'Означението е премахнато';

  @override
  String get whoIsItTitle => 'Кой е?';

  @override
  String get newPersonEllipsis => 'Нов човек…';

  @override
  String addNamedPersonAction(String name) {
    return 'Добави „$name“';
  }

  @override
  String get everyoneHeader => 'Всички';

  @override
  String speakerSuggestionChip(String name) {
    return '$name?';
  }

  @override
  String get speakerSuggestionAppliesToSpeaker => 'Важи за всеки ред от този говорител';

  @override
  String get collapseAction => 'Свий';

  @override
  String get speakerTagPromptNotMeAction => 'Не съм аз';

  @override
  String confidenceNextLabels(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Етикетирайте човека в още $count разговора.',
      one: 'Етикетирайте човека в още 1 разговор.',
    );
    return '$_temp0';
  }

  @override
  String siriShortcutsSetupHint(String askPhrase, String questionPhrase) {
    return 'Включете Omi в Команди → Siri. Кажете „$askPhrase“ или „$questionPhrase“ и след това задайте въпроса си.';
  }

  @override
  String siriShortcutsSearchHint(String searchPhrase) {
    return ' Може да кажете и „$searchPhrase for what I did today“.';
  }

  @override
  String get updateOmi => 'Актуализирай Omi';

  @override
  String updateVersionReady(String version) {
    return 'Версия $version е готова';
  }

  @override
  String updateReadyToast(String version) {
    return 'Omi $version е готов';
  }

  @override
  String get updateAvailableTitle => 'Налична е актуализация';

  @override
  String get updateAvailableMessage => 'Нова версия на Omi е готова, с поправки и подобрения.';

  @override
  String get updateRequiredTitle => 'Нужна е актуализация';

  @override
  String get updateRequiredMessage =>
      'Тази версия на Omi вече не се поддържа. Актуализирайте, за да продължите да записвате и синхронизирате.';

  @override
  String get exportingAllData =>
      'Експортиране на вашите данни… Не затваряйте Omi; при големи акаунти може да отнеме няколко минути.';

  @override
  String transcriptSpeakerCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count говорители',
      one: '1 говорител',
    );
    return '$_temp0';
  }

  @override
  String get autoRemoveSyncedCopiesTitle => 'Автоматично премахване на синхронизираните копия';

  @override
  String autoRemoveSyncedCopiesDays(int days) {
    return 'Синхронизираните копия се изтриват след $days дни';
  }

  @override
  String autoRemoveSyncedCopiesDescription(int days) {
    return 'Изтрива локалните копия $days дни след синхронизация. Облачните копия се запазват.';
  }

  @override
  String speakerLabelLinesLabeled(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Означени са $count реда',
      one: 'Означен е 1 ред',
    );
    return '$_temp0';
  }

  @override
  String speakerLabelVoiceStatus(String state) {
    String _temp0 = intl.Intl.selectLogic(
      state,
      {
        'learned': 'Гласът е научен',
        'pending': 'Научаване на гласа…',
        'disabled': 'Запазването на глас е изключено',
        'other': 'Гласът още не е научен',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerLabelVoiceDetail(String state, String name) {
    String _temp0 = intl.Intl.selectLogic(
      state,
      {
        'learned': 'Omi ще разпознае $name следващия път.',
        'pending': 'Това отнема няколко секунди.',
        'disabled': 'Включете запазването на гласове в Настройки, за да може Omi да разпознава $name.',
        'other': 'Omi се нуждае от повече ясна реч от $name и ще продължи да опитва.',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerLabelEarlierMatches(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Открит в $count предишни разговора',
      one: 'Открит в 1 предишен разговор',
    );
    return '$_temp0';
  }

  @override
  String speakerLabelText(String part, String name) {
    String _temp0 = intl.Intl.selectLogic(
      part,
      {
        'likely': 'Вероятно',
        'soundsLike': 'Звучи като $name',
        'notPerson': 'Не е $name',
        'alsoTitle': 'Това също ли е $name?',
        'alsoBody': 'Omi откри същия глас в предишни разговори.',
        'confirmed': 'Потвърдихте този етикет',
        'other': 'Преглед',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerLabelTalkTime(String duration) {
    return '$duration от този глас';
  }

  @override
  String get findDeviceNoneTitle => 'Не успяхме да намерим вашия Omi';

  @override
  String get findDeviceNoneMessage => 'Включете го и го дръжте близо до телефона си.';

  @override
  String get startupFailedDetails => 'Подробности';

  @override
  String get couldNotLoadApiKeys => 'API ключовете не можаха да се заредят.';

  @override
  String get speakerTagPromptNoAction => 'Не…';

  @override
  String get diagnosticsRightNow => 'В момента';

  @override
  String get diagnosticsLast7Days => 'Последните 7 дни';

  @override
  String get diagnosticsConnectedFor => 'Свързано от';

  @override
  String get diagnosticsVerdictReconnects => 'Свързва се отново самостоятелно';

  @override
  String diagnosticsVerdictReconnectsDetail(String duration) {
    return 'Кратки прекъсвания, всеки път се връща след около $duration';
  }

  @override
  String get diagnosticsVerdictNoDrops => 'Без прекъсвания тази седмица';

  @override
  String get diagnosticsVerdictTrouble => 'Има проблем със свързването';

  @override
  String diagnosticsVerdictTroubleDetail(int count) {
    return 'Неуспешни връзки през последните 24 часа: $count';
  }

  @override
  String get diagnosticsDrops => 'Прекъсвания';

  @override
  String diagnosticsDropsPerHour(int count) {
    return 'около $count на час';
  }

  @override
  String get diagnosticsLongestGap => 'Най-дълго прекъсване';

  @override
  String diagnosticsSincePairingSummary(int drops, int failed) {
    return 'От сдвояването: $drops повторни свързвания, $failed неуспешни връзки.';
  }

  @override
  String diagnosticsLastDuration(String duration) {
    return 'Последните $duration';
  }

  @override
  String get chatReplyOffline => 'Неуспешно свързване. Проверете връзката си и опитайте отново.';

  @override
  String get chatReplyServerError => 'Нещо се обърка от наша страна. Моля, опитайте отново.';

  @override
  String get chatReplyTimeout => 'Отговорът отне твърде много време. Моля, опитайте отново.';

  @override
  String get chatReplyNotSignedIn => 'Не сте влезли. Влезте и опитайте отново.';

  @override
  String get chatAppsLoadFailed => 'Неуспешно зареждане на чат приложенията. Моля, опитайте отново.';

  @override
  String get assistantVoiceSettingsTitle => 'Глас';

  @override
  String get assistantVoice => 'Глас на асистента';

  @override
  String get voiceSharedAcrossDevices => 'Избраният от вас глас се споделя между мобилната и десктоп версията.';

  @override
  String get readChatRepliesAloud => 'Четене на отговорите в чата на глас';

  @override
  String get readChatRepliesAloudDescription => 'Говори само когато „Гласов отговор\" го позволява.';

  @override
  String get voicePreviewSample => 'Здравей, аз съм Omi. Това е моят глас.';

  @override
  String get peopleStatsIncomplete => 'Бройките може да са непълни.';

  @override
  String get previousDay => 'Предишен ден';

  @override
  String get nextDay => 'Следващ ден';

  @override
  String noTasksOnDate(Object date) {
    return 'Няма задачи на $date';
  }

  @override
  String get reprocessingConversationProgress => 'Разговорът се обработва повторно…';

  @override
  String get conversationReprocessed => 'Разговорът е обновен';

  @override
  String get loadingTranscript => 'Транскрипцията се зарежда…';

  @override
  String get transcriptLoadFailed => 'Транскрипцията не можа да се зареди.';

  @override
  String get processingConversationProgress => 'Разговорът се обработва…';

  @override
  String get conversationProcessingFailedMessage => 'Този разговор не можа да бъде обработен.';

  @override
  String get waitForReprocessing => 'Изчакайте повторната обработка да приключи.';

  @override
  String get unnamedSpeakerLabel => 'Говорител';

  @override
  String get unresolvedSpeakersNotice =>
      'Означенията на говорителите може да не съвпадат между записите в този разговор.';

  @override
  String get unresolvedSpeakersTitle => 'Относно етикетите на говорителите';

  @override
  String get unresolvedSpeakersMessage =>
      'Omi не успя да различи другите гласове в записите. Докоснете етикета на говорител, за да посочите кой говори.';

  @override
  String get nameSpeakerTitle => 'Наименувай говорителя';

  @override
  String get playbackPreparingAudio => 'Подготвяне на аудиото…';

  @override
  String get playbackBackToCurrent => 'Обратно към текущото';

  @override
  String get playbackAudioUnavailable => 'Аудиото е недостъпно';

  @override
  String get playbackAudioLoadFailed => 'Аудиото не можа да се зареди';

  @override
  String get playbackAudioNetworkFailed => 'Проверете връзката';

  @override
  String get dismiss => 'Скрий';

  @override
  String get showOnLockScreen => 'Показване на заключения екран';

  @override
  String get accountDeletionInProgressSignInAgain =>
      'Този акаунт се изтрива. Влезте с друг акаунт или изчакайте няколко минути и опитайте отново.';

  @override
  String get onboardingSetupTitle => 'Настройване на вашия Omi';

  @override
  String get onboardingSetupSubtitle => 'Дайте на Omi малко време да се персонализира';

  @override
  String get onboardingSetupStepWorkspace => 'Подготвяне на работното ви пространство';

  @override
  String get onboardingSetupStepLanguage => 'Настройване на транскрипцията за вашия език';

  @override
  String get onboardingSetupStepMemory => 'Настройване на паметта ви';

  @override
  String get onboardingSetupStepDevices => 'Свързване на устройствата ви';

  @override
  String get onboardingSetupStepPersonalize => 'Персонализиране на вашето изживяване';

  @override
  String get onboardingRatingPromptTitle => 'Харесва ли ви Omi?';

  @override
  String get onboardingRatingPromptYes => 'Да';

  @override
  String get onboardingRatingPromptNo => 'Не';

  @override
  String get partialRecording => 'Частичен запис';

  @override
  String get importTranscriptFiles => 'Файлове с транскрипции';

  @override
  String get importTranscriptFilesDescription => 'Изберете транскрипции SRT, VTT или TXT или ZIP архив с тях';

  @override
  String get importTooManyAttempts => 'Твърде много импортирания в момента. Опитайте отново по-късно.';

  @override
  String get importFileTooLarge => 'Този файл е твърде голям за импортиране.';

  @override
  String get importUnsupportedFileType => 'Файлове от този тип не могат да бъдат импортирани.';

  @override
  String get reviewTitle => 'Преглед';

  @override
  String get reviewEntryTitle => 'Въпроси към вас';

  @override
  String reviewRemaining(int count) {
    return 'Остават $count';
  }

  @override
  String get reviewQuestionSpeaker => 'Кой го каза?';

  @override
  String reviewQuestionSamePerson(String name) {
    return 'Същият човек като „$name“?';
  }

  @override
  String get reviewSpellingContext => 'Контекст на разговора';

  @override
  String get reviewQuestionSpelling => 'Как се пише това?';

  @override
  String get reviewPlayClip => 'Пусни клипа';

  @override
  String get reviewStopClip => 'Спри клипа';

  @override
  String get reviewOpenDetailsHint => 'Отваря подробности';

  @override
  String get reviewAnswerMe => 'Аз';

  @override
  String get reviewAnswerOther => 'Друг';

  @override
  String get reviewAddTask => 'Добави задача';

  @override
  String get reviewAnswerFailed => 'Отговорът не можа да се запази. Опитайте отново.';

  @override
  String reviewAnswersConversations(int count) {
    return 'Този отговор отбелязва $count разговора';
  }

  @override
  String get reviewUnknownSpeaker => 'Непознат говорител';

  @override
  String get reviewNewPersonName => 'Името му';

  @override
  String get reviewSomeoneElse => 'Някой друг…';

  @override
  String get reviewConfirm => 'Потвърди';

  @override
  String reviewConfirmPerson(String name) {
    return 'Потвърди $name';
  }

  @override
  String get reviewNotSure => 'Не съм сигурен';

  @override
  String get reviewOpenConversation => 'Разговор';

  @override
  String get reviewTaskField => 'Задача';

  @override
  String get reviewDue => 'Срок';

  @override
  String get reviewNoDate => 'Няма';

  @override
  String get reviewProject => 'Проект';

  @override
  String get reviewReasonAlreadyDone => 'Вече е готово';

  @override
  String get reviewReasonNotMine => 'Не е моя';

  @override
  String get reviewReasonNotUseful => 'Не е полезно';

  @override
  String get reviewYesMerge => 'Да, обедини';

  @override
  String reviewConversationCount(int count) {
    return 'Разговори: $count';
  }

  @override
  String get reviewSpellingCustom => 'Въведете го';

  @override
  String get reviewLoadFailed => 'Въпросите ви не можаха да се заредят.';

  @override
  String get reviewCaughtUpTitle => 'Няма какво да отговорите';

  @override
  String get reviewCaughtUpBody => 'Omi ще пита тук само когато има нужда от вас.';

  @override
  String get reviewRecentChanges => 'Скорошни промени';

  @override
  String get reviewChangeAfter => 'След';

  @override
  String get reviewChangeBefore => 'Преди';

  @override
  String get reviewChangeRemoved => 'Премахнато от активния списък';

  @override
  String get reviewChangesIntro =>
      'Какво промени Omi сам през последните 30 дни. Отменете всичко, което изглежда грешно.';

  @override
  String get reviewChangeUndone => 'Отменено. Omi няма да повтаря това сам.';

  @override
  String get reviewChangeFailed => 'Промяната не можа да се обнови. Опитайте отново.';

  @override
  String get reviewChangesLoadFailed => 'Скорошните промени не можаха да се заредят.';

  @override
  String get reviewNoChangesTitle => 'Още няма промени';

  @override
  String get reviewNoChangesBody => 'Когато Omi подреди бележките ви, промените ще се появят тук.';

  @override
  String get reviewChangesSectionTerms => 'Имена и термини';

  @override
  String get reviewChangesSectionTitles => 'Заглавия и обобщения';

  @override
  String get reviewChangesSectionOther => 'Други промени';

  @override
  String get reviewChangeUndoAll => 'Отмени всички';

  @override
  String get reviewChangeViewConversation => 'Виж разговора';

  @override
  String reviewChangesUndoPartial(int failed, int total) {
    return 'Не успяхме да отменим $failed от $total. Опитайте отново.';
  }

  @override
  String get reviewShowMore => 'Покажи още';

  @override
  String get entityKeptCurrent => 'Поддържано актуално от Omi';

  @override
  String get entityNotRight => 'Не е вярно?';

  @override
  String get entityCorrectionTitle => 'Какво не е наред?';

  @override
  String get entityCorrectionHint => 'Кажете на Omi какво да поправи';

  @override
  String get entityCorrectionSaved => 'Благодарим. Omi ще го поправи.';

  @override
  String get entityCorrectionFailed => 'Корекцията не можа да се изпрати. Опитайте отново.';

  @override
  String get entityLoadFailed => 'Тази страница не можа да се зареди.';

  @override
  String get entityProject => 'Проект';

  @override
  String get entityProjects => 'Проекти';

  @override
  String get entityDecisions => 'Решения';

  @override
  String get entityOpenTasks => 'Отворени задачи';

  @override
  String get entityOpenThreads => 'Отворени теми';

  @override
  String entityWaitingOn(String name) {
    return 'Чака се $name';
  }

  @override
  String entityDue(String date) {
    return 'Срок: $date';
  }

  @override
  String get entityWhatOmiKnows => 'Какво знае Omi';

  @override
  String get entityRecentConversations => 'Скорошни разговори';

  @override
  String get tasksNoProject => 'Без проект';

  @override
  String get tasksGroupByProject => 'Групиране по проект';

  @override
  String get tasksGroupByDate => 'Групиране по дата';

  @override
  String get dreamReportTitle => 'Отчет на Dream';

  @override
  String get dreamReportLiveBanner =>
      'Dream прилага тези промени сам. Можете да отмените всяка от тях в Скорошни промени.';

  @override
  String get dreamReportRunNow => 'Стартирай сега';

  @override
  String get dreamReportRunLimit => 'Днес няма повече ръчни стартирания';

  @override
  String get dreamReportRunInProgress => 'Вече тече изпълнение. Опитайте отново след минута.';

  @override
  String get dreamReportRunFailed => 'Dream не можа да се стартира. Опитайте отново.';

  @override
  String get dreamReportIdle => 'Още няма нищо ново за преглед.';

  @override
  String get dreamReportLoadFailed => 'Отчетът на Dream не можа да се зареди.';

  @override
  String get dreamReportEmptyTitle => 'Още няма изпълнения';

  @override
  String get dreamReportEmptyBody =>
      'Dream изпълнява проход на заден план, когато се натрупа нова активност, или всеки път, когато натиснете Изпълни сега.';

  @override
  String get dreamReportScheduled => 'По график';

  @override
  String get dreamReportManual => 'Ръчно';

  @override
  String dreamReportFailed(String error) {
    return 'Неуспешно ($error)';
  }

  @override
  String get dreamReportTimedOut => 'Спряно при достигане на лимита за време';

  @override
  String get dreamReportNothingFound => 'Няма какво да се поправи';

  @override
  String get dreamReportWouldFix => 'Би поправил';

  @override
  String get dreamReportFixed => 'Поправено';

  @override
  String get dreamReportWouldAsk => 'Би ви попитал';

  @override
  String get dreamReportWouldSuggestTasks => 'Би предложил задачи';

  @override
  String get dreamReportLearnedWords => 'Научени думи';

  @override
  String get dreamReportDeletedItem => 'Изтрит елемент';

  @override
  String dreamReportRunsLeft(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Днес остават $count ръчни стартирания',
      one: 'Днес остава 1 ръчно стартиране',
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
      other: '$asks предложения',
      one: '1 предложение',
    );
    return '$_temp0 · $_temp1';
  }

  @override
  String get speakerTagPromptExcerptSaved => 'Отговорът е запазен за този откъс.';

  @override
  String get pinPersonDescription =>
      'Закачените хора остават в горната част на вашия списък „Хора“ и не се премахват от „Почистване“.';

  @override
  String get chatAppsProblemFailed => 'Нещо се обърка. Опитай отново.';

  @override
  String chatAppsIsConnected(String app) {
    return '$app е свързан';
  }

  @override
  String get chatAppsRefreshFailed => 'Опресняването не успя. Показваме последното известно.';

  @override
  String chatAppsReadOnlyBanner(String app) {
    return 'Само за четене. Отговаряй на Omi в $app.';
  }

  @override
  String get chatAppsWaitlistConfirmed => 'Благодарим. WhatsApp ще се появи тук, когато е готов.';

  @override
  String get chatAppsUseTelegramForNow => 'Ползвай Telegram засега';

  @override
  String chatAppsCouldNotOpen(String app) {
    return '$app не можа да се отвори. Увери се, че е инсталиран, и опитай отново.';
  }

  @override
  String get chatAppsTryPromise => 'Какво обещах на Сам вчера?';

  @override
  String get chatAppsDoesSave => 'Запазва спомени и управлява задачите ти';

  @override
  String get chatAppsOnTheList => 'В списъка';

  @override
  String get chatAppsNoChatsTitle => 'Още няма чатове';

  @override
  String chatAppsInChannel(String app) {
    return 'В $app';
  }

  @override
  String get chatAppsConnectTelegramMessage => 'Omi ще отвори Telegram с личен линк, предназначен само за теб.';

  @override
  String get chatAppsOpenMessages => 'Отвори Съобщения';

  @override
  String chatAppsDisconnectTitle(String app) {
    return 'Да се разкачи ли $app?';
  }

  @override
  String get chatAppsPrivateMemoriesSubtitle =>
      'Здраве, пари и всичко, което си означил като лично, остава извън чат приложенията.';

  @override
  String get chatAppsConnectIMessageMessage =>
      'Изпрати на Omi едно съобщение от номера, който искаш да използваш. Кодът в него свързва този номер с акаунта ти.';

  @override
  String get chatAppsWhatsAppMessage => 'Работим по добавянето на Omi в WhatsApp. Ще се появи тук, когато е готов.';

  @override
  String chatAppsNoChatsMessage(String app) {
    return 'Чатовете ти с Omi в $app се показват тук.';
  }

  @override
  String get chatAppsViewChats => 'Виж чатовете';

  @override
  String chatAppsDisconnectMessage(String app) {
    return 'Omi ще спре да отговаря в $app и ще изтрие историята на чата, която пази за него. Съобщенията, които вече са в $app, остават там.';
  }

  @override
  String chatAppsReadOnlyFooter(String app) {
    return 'Тук тези чатове са само за четене. Отговаряй в $app.';
  }

  @override
  String get chatAppsAddToContacts => 'Добави Omi в Контакти';

  @override
  String get chatAppsProPerkContext => 'Omi помни контекста във всяко приложение';

  @override
  String get chatAppsWhatsAppMeantime => 'Telegram и iMessage работят още днес, със същите спомени и задачи.';

  @override
  String get chatAppsComingLater => 'Скоро';

  @override
  String get chatAppsProblemRateLimited => 'Твърде много опити. Изчакай минута и опитай отново.';

  @override
  String get chatAppsMessage => 'Съобщението';

  @override
  String chatAppsOpenApp(String app) {
    return 'Отвори $app';
  }

  @override
  String get chatAppsTelegramSubtitle => 'Настройва се с два допира';

  @override
  String get chatAppsLoadFailedTitle => 'Чат приложенията не можаха да се заредят';

  @override
  String get chatAppsInsights => 'Прозрения от Omi';

  @override
  String chatAppsShowInAppOff(String app) {
    return 'Изкл.: виждаш ги само в $app.';
  }

  @override
  String get chatAppsProPerkText => 'Пиши на Omi от Telegram и iMessage';

  @override
  String get chatAppsVoiceNotesSubtitle => 'Изпрати гласово съобщение и Omi ще отговори.';

  @override
  String get chatAppsPartOfPro => 'Чат приложенията са част от Omi Pro';

  @override
  String get chatAppsMessagesApp => 'Съобщения';

  @override
  String get chatAppsTelegramOtherDevice => 'Telegram на друго устройство?';

  @override
  String get chatAppsHeroMessage =>
      'Питай за деня си, запазвай спомени и управлявай задачите си от Telegram или iMessage. Чатовете ти остават в приложението, което използваш, а Omi помни за какво сте говорили навсякъде.';

  @override
  String get chatAppsTryRemind => 'Напомни ми да се обадя на мама в неделя';

  @override
  String get chatAppsChannelsTitle => 'Чат приложения';

  @override
  String get chatAppsDoesAnswer => 'Отговаря на въпроси за разговорите и спомените ти';

  @override
  String chatAppsChannelChats(String app) {
    return 'Чатове в $app';
  }

  @override
  String get chatAppsIncludedWithPro => 'ВКЛЮЧЕНО В OMI PRO';

  @override
  String get chatAppsLink => 'Линкът';

  @override
  String get chatAppsNeverMessagesOthers => 'Никога не пише на други хора вместо теб';

  @override
  String get chatAppsNotConnectedTitle => 'Не е свързано';

  @override
  String get chatAppsTelegramPrivacyNote =>
      'Чатовете ти с Omi се съхраняват и от Telegram. Omi отговаря само на теб, никога на други хора, а можеш да го разкачиш по всяко време.';

  @override
  String get chatAppsProblemOffline => 'Офлайн си. Провери връзката си и опитай отново.';

  @override
  String get chatAppsIMessageSubtitle => 'Пиши на Omi от телефонния си номер';

  @override
  String get chatAppsPrivateMemories => 'Пази личните спомени в приложението';

  @override
  String get chatAppsConnectTelegramTitle => 'Свържи Telegram';

  @override
  String get chatAppsInsightsSubtitle => 'Позволи на Omi да ти изпраща обобщение или прозрение тук.';

  @override
  String get chatAppsTelegramWaiting => 'Чакаме да докоснеш „Старт“ в Telegram…';

  @override
  String get chatAppsEntrySubtitle => 'Говори с Omi от приложенията, които използваш всеки ден.';

  @override
  String chatAppsConnectedAs(String handle) {
    return 'Свързано като $handle';
  }

  @override
  String get chatAppsProPerkSave => 'Запазвай спомени и управлявай задачи направо от чата';

  @override
  String get chatAppsConnectIMessageTitle => 'Пиши на Omi, за да свържеш';

  @override
  String get chatAppsWaitingMessage =>
      'Изпрати съобщението от Съобщения. Този екран се обновява веднага щом Omi го получи.';

  @override
  String get chatAppsShowInApp => 'Показвай тези чатове в приложението Omi';

  @override
  String get chatAppsCodeExpiredMessage => 'Вземи нов код и го изпрати от Съобщения.';

  @override
  String get chatAppsNoMessages => 'Няма съобщения';

  @override
  String get chatAppsHeroTitle => 'Чатувай с Omi там, където вече чатуваш';

  @override
  String get chatAppsEntryRowSubtitle => 'Telegram, iMessage и още';

  @override
  String chatAppsCodeExpiresIn(String time) {
    return 'Кодът изтича след $time';
  }

  @override
  String get chatAppsNotConnectedMessage => 'Това чат приложение е разкачено.';

  @override
  String get chatAppsRepliesOnlyNote => 'Omi отговаря само на теб. Никога не пише първи.';

  @override
  String chatAppsDisconnectFooter(String app) {
    return 'Разкачването изтрива историята, която Omi пази за $app.';
  }

  @override
  String chatAppsReplyThereAnytime(String app) {
    return 'Пиши на Omi в $app по всяко време.';
  }

  @override
  String get chatAppsTryAsking => 'Опитай да попиташ';

  @override
  String get chatAppsTelegramStepReturn => 'Върни се тук. Ще потвърдим, че е успяло.';

  @override
  String get chatAppsDoesFiles => 'Изпраща и получава файлове, снимки и гласови съобщения';

  @override
  String get chatAppsTryWeek => 'Обобщи седмицата ми в три реда';

  @override
  String chatAppsChannelFooter(String app) {
    return 'Чатовете ти в $app остават в $app. Omi пак знае за какво сте говорили в приложението и в другите ти чат приложения.';
  }

  @override
  String get chatAppsWhatsAppTitle => 'WhatsApp идва скоро';

  @override
  String get chatAppsCodeExpiredTitle => 'Този код изтече';

  @override
  String get chatAppsProblemUnavailable => 'Чат приложенията още не са налични за акаунта ти.';

  @override
  String get chatAppsWhatOmiDoes => 'Какво прави Omi в чат приложенията';

  @override
  String get chatAppsVoiceNotes => 'Гласови съобщения';

  @override
  String get chatAppsNotAvailableYet => 'Още не е налично';

  @override
  String get chatAppsOpenMessagesAgain => 'Отвори Съобщения отново';

  @override
  String chatAppsConnectedOn(String date) {
    return 'Свързано на $date';
  }

  @override
  String get chatAppsWaitingTitle => 'Чакаме съобщението ти';

  @override
  String get chatAppsEntryTitle => 'Чат с Omi';

  @override
  String get chatAppsTelegramStepOpen => 'Докосни „Отвори Telegram“ по-долу';

  @override
  String get chatAppsShowInAppOn => 'Вкл.: появяват се в приложението Omi като чатове само за четене.';

  @override
  String chatAppsDisconnectChannel(String app) {
    return 'Разкачи $app';
  }

  @override
  String get chatAppsTelegramStepStart => 'Докосни „Старт“ в чата си с Omi';

  @override
  String get chatAppsLocked => 'Изисква Omi Pro';

  @override
  String chatAppsIMessageBody(String code) {
    return 'Здравей, Omi, код за свързване $code';
  }

  @override
  String chatAppsChatIn(String app) {
    return 'Чат в $app';
  }

  @override
  String get chatAppsContactsApp => 'Контакти';

  @override
  String get chatAppsCodeNote => 'Кодът важи веднъж и изтича след 10 минути.';

  @override
  String get chatAppsMoreComing => 'Предстоят още приложения.';

  @override
  String get chatAppsInTheMeantime => 'Междувременно';

  @override
  String get chatAppsGetNewCode => 'Вземи нов код';

  @override
  String get chatAppsNotifyMe => 'Уведоми ме';

  @override
  String get chatAppsPrefilled => 'Предварително попълнено';

  @override
  String chatAppsTextThisTo(String address) {
    return 'Не се отвори? Изпрати това на $address';
  }

  @override
  String get chatAppsLinkExpired => 'Линкът е изтекъл. Докосни „Отвори Telegram“ за нов.';

  @override
  String chatAppsIMessageTo(String address) {
    return 'До: Omi · $address';
  }

  @override
  String get chatAppsOmiPro => 'OMI PRO';

  @override
  String reviewProposalCloseTask(String task) {
    return 'Да се отбележи ли „$task“ като изпълнена?';
  }

  @override
  String reviewProposalRetireTask(String task) {
    return 'Да се премахне ли задачата „$task“?';
  }

  @override
  String reviewProposalMergePeople(String name, String other) {
    return '„$name“ и „$other“ един и същ човек ли са?';
  }

  @override
  String get reviewProposalMergeMemories => 'Да се обединят ли два дублирани спомена?';

  @override
  String get reviewProposalMemory => 'Да се актуализира ли този спомен?';

  @override
  String reviewProposalEntitySummary(String name) {
    return 'Да се актуализира ли обобщението за „$name“?';
  }

  @override
  String get reviewProposalGeneric => 'Да се приложи ли тази предложена корекция?';

  @override
  String get reviewProposalApply => 'Приложи';

  @override
  String get reviewProposalSuggested => 'Предложено';

  @override
  String get reviewQuestionOutOfDate => 'Този въпрос е остарял, затова нищо не се промени.';

  @override
  String get reviewProposalConflict => 'Това се промени, след като Dream го предложи, затова нищо не беше приложено.';

  @override
  String itemLinkListTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count елемента',
      one: '1 елемент',
      zero: 'Няма елементи',
    );
    return '$_temp0';
  }

  @override
  String get paywallRecommended => 'Препоръчано';

  @override
  String get paywallNoPlans => 'Plans aren\'t available right now. Try again in a minute.';

  @override
  String get paywallOtherPlans => 'Всички планове';

  @override
  String get paywallComparePlans => 'Вижте плановете';

  @override
  String get paywallYourPlan => 'Вашият план';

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
  String get firstCaptureConnectTitle => 'Свържете своя Omi';

  @override
  String get firstCaptureConnectDescription =>
      'Сдвоете своя Omi и той ще записва разговорите ви без ръце, през целия ден.';

  @override
  String get firstCaptureConnect => 'Свържи моя Omi';

  @override
  String get firstCaptureNoDevice => 'Все още нямам Omi';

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
      'Проверете, че вашият Omi е зареден и светлината му е червена. Задръжте го близо до телефона и опитайте отново.';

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
  String get paywallOutlineHeadline => 'Никога повече не пропускайте дума.';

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
    return '$days дни безплатно, след това $price$_temp0';
  }

  @override
  String get paywallTrialBrand => 'Omi Pro';

  @override
  String get paywallPhoneCallsHeadline => 'Записвайте телефонните си разговори с Omi';

  @override
  String get paywallTrialHeadline => 'Ето как работи вашият безплатен пробен период.';

  @override
  String get paywallTrialSlideSummariesTitle => 'Неограничени резюмета, винаги отворени с Pro';

  @override
  String get paywallTrialSlideSummariesBody =>
      'Всеки разговор се превръща в ясно резюме със следващи стъпки, така че нищо да не се изплъзне.';

  @override
  String get paywallTrialSlideTranscriptionTitle => 'Най-добрата транскрипция в класа';

  @override
  String get paywallTrialChipDetails => 'Улавя повече детайли';

  @override
  String get paywallTrialChipSpeakers => 'Различава говорителите';

  @override
  String get paywallTrialChipNoise => 'Работи в шумни помещения';

  @override
  String get paywallTrialChipAccents => 'Справя се с акценти';

  @override
  String get paywallTrialChipJargon => 'Познава вашия жаргон и имена';

  @override
  String get paywallTrialSlideSpeakersTitle => 'Имена на говорители, открити автоматично';

  @override
  String get paywallTrialSlideAskTitle => '1000 въпроса на месец за всички разговори';

  @override
  String get paywallTrialBubbleFollowUp => 'Напишете последващ имейл от тази среща.';

  @override
  String get paywallTrialBubbleConflicts => 'Има ли конфликти с това, което Джон каза във вторник?';

  @override
  String get paywallTrialBubbleBlockers => 'Намерете всичко, което може да ни забави.';

  @override
  String get paywallTrialSlideAppsTitle => 'Работи с любимите ви приложения';

  @override
  String get paywallTrialTodayTitle => 'Днес';

  @override
  String get paywallTrialTodayBody => 'Всичко в Pro е отключено.';

  @override
  String paywallTrialFreeDaysTitle(int days) {
    return '+ $days дни безплатно';
  }

  @override
  String paywallTrialFreeDaysBody(int days) {
    return '$days дни Omi Pro, от нас.';
  }

  @override
  String paywallTrialInDaysTitle(int days) {
    return 'След $days дни';
  }

  @override
  String get paywallTrialEndsBody => 'Пробният период приключва. Ще бъдете таксувани, освен ако не анулирате.';

  @override
  String get paywallTrialFeatureModels => 'Най-новите AI модели';

  @override
  String get paywallTrialProofLabel => 'Какво казват хората';

  @override
  String get paywallTrialFeatureAsk => '1000 въпроса към Omi на месец';

  @override
  String get paywallTrialBilledMonthly => 'Таксуване месечно';

  @override
  String get paywallTrialBilledYearly => 'Таксуване годишно';

  @override
  String paywallTrialCta(String price) {
    return 'Започнете за $price';
  }

  @override
  String get paywallTrialCodeHint => 'Имате код за Omi Pro? Въведете го на следващия екран.';

  @override
  String get paywallTrialCancelNote => 'Анулирайте по всяко време. Без такси, без неустойки.';

  @override
  String get paywallMonthlyFallbackTitle => 'Още не сте готови за цяла година?';

  @override
  String paywallMonthlyFallbackTrialBody(int days, String price) {
    return 'Започнете с месечен план. Същите $days дни безплатно, след това $price на месец. Анулирайте по всяко време.';
  }

  @override
  String get paywallMonthlyFallbackTrialCta => 'Пробвайте месечния безплатно';

  @override
  String paywallTrialStarted(int days) {
    return 'Вашият $days-дневен безплатен пробен период на Omi Pro започна.';
  }

  @override
  String get paywallCancelAnytime => 'Отказ по всяко време.';

  @override
  String get connectAnAgent => 'Свържете агент';

  @override
  String syncCardSyncingAmount(String amount) {
    return 'Синхронизиране на $amount аудио';
  }

  @override
  String get syncCardSyncingTitle => 'Синхронизиране на записите';

  @override
  String syncStepDownloadingAmount(String done, String total) {
    return 'Изтегляне от Omi · $done от $total';
  }

  @override
  String syncStepUploadingAmount(String done, String total) {
    return 'Качване · $done от $total';
  }

  @override
  String syncCardReadyAmount(String amount) {
    return '$amount готови за синхронизиране';
  }

  @override
  String get syncDetailsTitle => 'Подробности за синхронизацията';

  @override
  String get syncDetailsRightNow => 'В момента';

  @override
  String get syncDetailsYourOmi => 'Вашият Omi';

  @override
  String get syncDetailsTransferSpeed => 'Скорост на прехвърляне';

  @override
  String get syncDetailsWaitingOnOmi => 'Чака на Omi';

  @override
  String get syncDetailsWaitingOnPhone => 'Чака на този телефон';

  @override
  String get syncDetailsTranscribing => 'Преобразуване в текст';

  @override
  String get syncDetailsAudioFiles => 'Аудиофайлове';

  @override
  String get syncDetailsUploadedFilesAwaitingResults => 'Качени файлове в очакване на резултати';

  @override
  String get syncDetailsCopy => 'Копиране на данните за поддръжката';

  @override
  String get chatAppsChannelPlanRequired => 'Достъпно в Omi Pro';

  @override
  String chatAppsAtCapacity(String app) {
    return '$app е запълнен';
  }

  @override
  String get chatAppsJoinWaitlist => 'Запиши се в списъка';

  @override
  String get chatAppsOnWaitlist => 'Вие сте в списъка с чакащи';

  @override
  String get chatAppsWaitlistJoined => 'Вие сте в списъка с чакащи. Ще ви уведомим, когато има място.';

  @override
  String onboardingActCongratsTitle(String name) {
    return 'Всичко е готово, $name';
  }

  @override
  String get onboardingActDemoSummary =>
      'Обяд със Сам, която се мести в Лисабон през юни. Искате да изпратите презентацията на екипа до петък и да вземете мляко на път за вкъщи.';

  @override
  String get onboardingActDemoTask1 => 'Да пратя презентацията на екипа до петък';

  @override
  String get onboardingActDemoTask2 => 'Да купя мляко на връщане';

  @override
  String get onboardingActDemoTitle => 'Обяд със Сам';

  @override
  String get onboardingActDictateBody => 'Кажете го по своя начин. Omi ще се погрижи за останалото.';

  @override
  String get onboardingActDictateBodyOmi => 'Просто говорете. Omi слуша.';

  @override
  String get onboardingActDictateExample =>
      'Току-що обядвах със Сам, мести се в Лисабон през юни! Напомни ми да пратя презентацията на екипа до петък и да купя мляко на връщане.';

  @override
  String get onboardingActDictateHint => 'Докоснете отметката, когато сте готови';

  @override
  String get onboardingActDictateTitle => 'Разкажете на Omi за деня си';

  @override
  String get onboardingActIntro => 'Да пробваме Omi.';

  @override
  String get onboardingActJustNow => 'Току-що';

  @override
  String get onboardingActMicAllow => 'Разреши микрофона';

  @override
  String get onboardingActMicBody => 'За да ви чува Omi, когато говорите с него.';

  @override
  String get onboardingActMicFallbackBody => 'Omi все още не изпраща звук. Засега използвайте телефона си.';

  @override
  String get onboardingActMicTitle => 'Omi се нуждае от микрофона ви';

  @override
  String get onboardingActNoAudioOmi => 'Не чуваме Omi. Уверете се, че е включен и наблизо.';

  @override
  String get onboardingActNoAudioPhone => 'Още не ви чуваме. Опитайте да говорите малко по-силно.';

  @override
  String get onboardingActNotesLabel => 'Денят ви накратко';

  @override
  String get onboardingActPhoneMic => 'Микрофон на телефона';

  @override
  String get onboardingActRateTitle => 'Харесва ли ви Omi досега?';

  @override
  String get onboardingActRemembers => 'Omi помни вместо вас';

  @override
  String get onboardingActSavedToTasks => 'Запазено в задачите ви';

  @override
  String get onboardingActTasksLabel => 'Omi улови задачите ви';

  @override
  String get onboardingActWriting => 'Обобщаваме…';

  @override
  String get onboardingActYourWords => 'Ето какво казахте';

  @override
  String get onboardingConnectOmi => 'Свържете Omi';

  @override
  String get onboardingConnectTapToConnect => 'Докоснете Omi, за да се свържете.';

  @override
  String get waitingRoomTitle => 'За начало ви трябва Omi';

  @override
  String get waitingRoomBody => 'Това е малка висулка, която носите. Тя превръща разговорите ви в резюмета и задачи.';

  @override
  String get waitingRoomOrderedTitle => 'Вашият Omi е на път';

  @override
  String get waitingRoomOrderedBody => 'Когато пристигне, върнете се тук и го свържете. Отнема около минута.';

  @override
  String get waitingRoomArrived => 'Моят Omi пристигна';

  @override
  String get waitingRoomStepOrdered => 'Поръчан';

  @override
  String get waitingRoomTrackOrder => 'Проследи поръчката';

  @override
  String get waitingRoomTrackOrderDetail => 'Влезте с имейла, с който сте поръчали';

  @override
  String get onboardingNoOmiYet => 'Все още нямате Omi?';

  @override
  String get onboardingOmiNotOrdered => 'Още не е поръчан';

  @override
  String get onboardingOmiOrdered => 'Вече е поръчан';

  @override
  String get onboardingPermissionTapToFix => 'Докоснете, за да поправите';

  @override
  String get onTheWayTitle => 'На път';

  @override
  String get onTheWayAlmostReady => 'Почти готово';

  @override
  String onTheWayRecordingCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count записа',
      one: '1 запис',
    );
    return '$_temp0';
  }

  @override
  String get activityEmpty => 'Все още няма активност';

  @override
  String get activityNewSemantics => 'Активност, нови елементи';

  @override
  String get activityLoadFailed => 'Не можахме да заредим цялата ви активност';

  @override
  String get activityNewItem => 'Ново';

  @override
  String get activityNeedsAttention => 'Изисква внимание';

  @override
  String get activityRetryAll => 'Опитай всички отново';

  @override
  String get activityAttentionStorageUnknownTitle => 'Хранилището не може да се провери';

  @override
  String get activityAttentionStorageSubtitle => 'Записите са спрени';

  @override
  String get activityAttentionUploadStalledTitle => 'Качването е спряно';

  @override
  String activityAttentionUploadRecordings(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Чакат $count записа',
      one: 'Чака 1 запис',
    );
    return '$_temp0';
  }

  @override
  String get attentionRerunNotes => 'Повторно генериране на бележки';

  @override
  String get attentionSummaryFailed => 'Този разговор не можа да бъде обобщен';

  @override
  String get activityAttentionSemantics => 'Активност, изисква внимание';

  @override
  String connectAgentLastUsed(String time) {
    return 'Последно използван: $time';
  }

  @override
  String get connectAgentDevelopers => 'MCP и API ключове за разработчици';

  @override
  String get connectAgentLoadFailed => 'Връзките ви не можаха да се заредят.';

  @override
  String get connectAgentActionFailed => 'Нещо се обърка. Опитайте отново.';

  @override
  String get connectChatGptTitle => 'Свързване на ChatGPT';

  @override
  String get connectChatGptStepApprove => 'Докоснете „Свързване“, след това влезте в Omi';

  @override
  String get connectChatGptStepSend => 'Изпратете съобщението, което написахме вместо вас';

  @override
  String get openChatGpt => 'Отвори ChatGPT';

  @override
  String get chatGptConnectedEverywhere => 'Свързано на телефона и компютъра';

  @override
  String get tryAskingChatGpt => 'Опитайте да попитате ChatGPT';

  @override
  String get tryAskingChatGptFooter => 'Докоснете някой, за да отворите ChatGPT с него.';

  @override
  String get chatGptExampleMeetings => 'За какво се съгласих на вчерашните срещи?';

  @override
  String get chatGptExampleTasks => 'Превърни отворените ми задачи в Omi в план за тази седмица.';

  @override
  String get chatGptExampleGoals => 'Какво знае Omi за целите ми?';

  @override
  String get disconnectChatGpt => 'Прекъсни ChatGPT';

  @override
  String get disconnectChatGptQuestion => 'Да се прекъсне ли ChatGPT?';

  @override
  String get disconnectChatGptMessage => 'ChatGPT вече няма да може да чете вашите спомени, разговори и задачи в Omi.';

  @override
  String connectAgentNamed(String name) {
    return 'Свързване на $name';
  }

  @override
  String connectAgentKeyCreated(String name) {
    return 'Ключът „$name“ е създаден';
  }

  @override
  String get connectAgentPrepareFailed => 'Ключът не можа да бъде създаден. Проверете връзката си и опитайте отново.';

  @override
  String get copyPrompt => 'Копирай подканата';

  @override
  String revokeAgentKeyQuestion(String name) {
    return 'Да се отмени ли ключът на $name?';
  }

  @override
  String revokeAgentKeyMessage(String name) {
    return '$name веднага губи достъп до паметта ви в Omi.';
  }

  @override
  String get reconnect => 'Свържи отново';

  @override
  String get chatGptNeedsReconnect => 'Нужен е по-голям достъп. Свържи отново, за да поправиш.';

  @override
  String get summaryNotSummarizedYet => 'Все още няма обобщение';

  @override
  String get summaryEmptyStateBody => 'Omi може да превърне този разговор в общ преглед, ключови моменти и задачи.';

  @override
  String get summaryWithOmi => 'Обобщи с Omi';

  @override
  String summaryWithTemplate(String name) {
    return 'Обобщи с $name';
  }

  @override
  String get summaryUseDifferentTemplate => 'Използвай друг шаблон';

  @override
  String get summaryFromTheTranscript => 'От транскрипцията';

  @override
  String get summaryReadFullTranscript => 'Прочети цялата транскрипция';

  @override
  String get summarySheetTitle => 'Обобщи с';

  @override
  String get summaryOmiTemplateSubtitle => 'Общ преглед, ключови моменти и задачи';

  @override
  String get summaryYourTemplates => 'Вашите шаблони';

  @override
  String get summarySuggestedTemplates => 'Предложени за този разговор';

  @override
  String get summaryBrowseTemplates => 'Разгледай шаблоните';

  @override
  String get summaryCreateYourOwn => 'Създай свой';

  @override
  String get summaryUseForNewConversations => 'Задай като основен';

  @override
  String get summaryTemplatesLoadFailed => 'Шаблоните ви не можаха да се заредят. Omi продължава да работи.';

  @override
  String get summaryNoTemplatesYet => 'Все още не сте добавили шаблони. Разгледайте някои или създайте свой.';

  @override
  String summarySummarizingWith(String name) {
    return 'Обобщаване с $name…';
  }

  @override
  String summaryTemplateFailedTitle(String name) {
    return '$name не успя да завърши';
  }

  @override
  String get summaryTemplateFailedBody => 'Шаблонът не върна обобщение за този разговор.';

  @override
  String get summaryWithOmiInstead => 'Обобщи с Omi вместо това';

  @override
  String get summaryBusyTitle => 'Все още се обработва';

  @override
  String get summaryBusyBody => 'Omi вече работи по този разговор. Обобщението ще се появи тук, когато приключи.';

  @override
  String get summaryTranscriptionPendingTitle => 'Все още не е транскрибирано';

  @override
  String get summaryTranscriptionPendingBody => 'Обобщението ще се появи, когато транскрипцията е готова.';

  @override
  String get summaryCheckAgain => 'Провери отново';

  @override
  String get summaryLimitTitle => 'Достигнат е лимитът за обобщения';

  @override
  String get summaryLimitBody => 'Генерирахте отново няколко обобщения през последния час. Опитайте отново по-късно.';

  @override
  String get summaryFailedTitle => 'Неуспешно обобщаване';

  @override
  String get summaryProviderQuota => 'Заредете сметката си при доставчика на ИИ или проверете квотата.';

  @override
  String get summaryProviderRateLimit => 'Доставчикът ви на ИИ ограничава честотата на заявките. Опитайте по-късно.';

  @override
  String get summaryProviderInvalidKey => 'Актуализирайте API ключа на доставчика на ИИ в настройките.';

  @override
  String get summaryFailedBody => 'Нещо се обърка при обобщаването на този разговор.';

  @override
  String get noContentToDisplay => 'Няма съдържание за показване';

  @override
  String get processingTakingLonger => 'Все още работи — отнема повече време от обичайното.';

  @override
  String get onDeviceAtCapTitle => 'Достигнахте лимита за този месец';

  @override
  String get onDeviceAtCapBody => 'Omi продължава да записва. Изберете как да се транскрибира остатъкът от месеца.';

  @override
  String onDeviceLiveHoursReturn(String date) {
    return 'Използването ви се нулира на $date.';
  }

  @override
  String get onDeviceTranscribeOnPhone => 'Транскрибиране на този телефон';

  @override
  String get onDeviceIncluded => 'Включено';

  @override
  String get onDeviceOptionChargingBody => 'Работи, докато телефонът се зарежда.';

  @override
  String get onDeviceUpgradeBody => 'Надстройте до Omi Pro за разделяне на говорителите и по-висока точност';

  @override
  String get onDeviceAtCapFooter =>
      'И в двата случая нищо не се губи. Можете да промените това в Настройки › Транскрипция.';

  @override
  String onDeviceStepOf(int step, int total) {
    return 'Стъпка $step от $total';
  }

  @override
  String get onDeviceSetupBody =>
      'Omi изтегля речевия модел веднъж. След това записите ви се превръщат в текст тук, без да се броят към използването ви.';

  @override
  String get onDeviceSpeechModel => 'Гласов модел';

  @override
  String onDeviceMegabytes(String size) {
    return '$size МБ';
  }

  @override
  String onDeviceDownloadingWifi(int percent) {
    return 'Изтегляне през Wi-Fi · $percent%';
  }

  @override
  String onDeviceDownloadingPercent(int percent) {
    return 'Изтегляне · $percent%';
  }

  @override
  String onDeviceTimeLeft(String time) {
    return 'Остават около $time';
  }

  @override
  String get onDeviceWaitingForWifi => 'Изчакване на Wi-Fi';

  @override
  String get onDeviceDownloadFailed => 'Изтеглянето не завърши';

  @override
  String get onDeviceModelNotDownloaded => 'Не е изтеглен';

  @override
  String onDeviceModelInstalled(String size) {
    return 'Инсталиран · $size';
  }

  @override
  String get onDeviceModelUnsupported => 'Все още не е наличен за този телефон';

  @override
  String get onDeviceSetupKeepRecording => 'Продължавайте да записвате, докато се изтегля. Нищо не чака това.';

  @override
  String get onDeviceSetupAudioStays => 'Аудиото остава на телефона ви, докато не бъде транскрибирано.';

  @override
  String get onDeviceWifiOnly => 'Изтегляне само през Wi-Fi';

  @override
  String get onDeviceDownloadModel => 'Изтегли гласовия модел';

  @override
  String get onDeviceScheduleTitle => 'Кога да се транскрибира';

  @override
  String get onDeviceScheduleHeadline => 'Кога Omi да транскрибира?';

  @override
  String get onDeviceScheduleBody => 'Можете да промените това по всяко време.';

  @override
  String get onDeviceScheduleCharging => 'При зареждане';

  @override
  String get onDeviceScheduleChargingBody =>
      'Транскриптите се появяват, след като включите зарядното, обикновено през нощта.';

  @override
  String get onDeviceBatteryAlmostNone => 'Батерия: почти нищо';

  @override
  String get onDeviceScheduleHours => 'На всеки няколко часа';

  @override
  String get onDeviceScheduleHoursBody =>
      'Наваксва на кратки интервали на батерия, така че транскриптите рядко изостават с повече от няколко часа.';

  @override
  String onDeviceBatteryPerDay(int percent) {
    return 'Батерия: около $percent% на ден';
  }

  @override
  String get onDeviceScheduleLive => 'Докато говорите';

  @override
  String get onDeviceScheduleLiveBody => 'Транскрибира редовно, докато Omi е отворено.';

  @override
  String onDeviceBatteryPerHour(int percent) {
    return 'Батерия: около $percent% на час разговор';
  }

  @override
  String onDeviceQueueWaiting(String duration) {
    return '$duration чакат транскрибиране';
  }

  @override
  String get onDeviceQueueChargingBody =>
      'Ще са готови, след като включите телефона в зарядното. Записът продължава нормално.';

  @override
  String get onDeviceQueueHoursBody => 'Omi наваксва на всеки няколко часа. Записът продължава нормално.';

  @override
  String get onDeviceQueueLowBatteryBody =>
      'Изчаква се зарядно, защото батерията е слаба. Записът продължава нормално.';

  @override
  String get onDeviceTranscribeNow => 'Транскрибирай сега';

  @override
  String get onDeviceUsesBattery => 'Използва батерия';

  @override
  String get onDeviceTranscribing => 'Транскрибиране…';

  @override
  String get onDeviceWaitingForCharger => 'Чака зарядно';

  @override
  String get onDeviceWaitingToTranscribe => 'Чака транскрибиране';

  @override
  String get onDeviceWaitingForSetup => 'Запазено, чака настройка';

  @override
  String get onDeviceTranscribedOnIphone => 'Транскрибирано на този iPhone';

  @override
  String get onDeviceTranscribedOnPhone => 'Транскрибирано на този телефон';

  @override
  String get onDeviceTranscribedSummarizedOnIphone => 'Транскрибирано и обобщено на този iPhone';

  @override
  String get onDeviceSummarizedByCloud => 'Обобщено от Omi Cloud';

  @override
  String get onDeviceWhyPhoneTitle => 'Защо това е направено на телефона ви';

  @override
  String get onDeviceWhyLiveHoursUsed =>
      'Достигнахте лимита за този месец, затова Omi транскрибира това на телефона ви.';

  @override
  String get onDeviceWhySavingLiveHours =>
      'Избрахте да транскрибирате на този телефон, за да спестите използването си.';

  @override
  String get onDeviceWhySummaryOnPhone => 'Резюмето също е създадено на този iPhone.';

  @override
  String get onDeviceWhyNoSummary => 'Резюметата за транскрипции на устройството са изключени, затова няма резюме.';

  @override
  String get onDeviceWhyCloudTitle => 'Защо Omi Cloud написа това резюме';

  @override
  String get onDeviceWhyCloudIphone =>
      'Този iPhone не може сам да създава резюмета (нужен е iPhone 15 Pro или по-нов). Транскриптът е направен на телефона ви и до Omi е изпратен само текстът му за обобщаване. Това не се брои към използването ви.';

  @override
  String get onDeviceWhyCloudPhone =>
      'Този телефон не може сам да създава резюмета. Транскриптът е направен на телефона ви и до Omi е изпратен само текстът му за обобщаване. Това не се брои към използването ви.';

  @override
  String get onDeviceRedoWithCloud => 'Повтори с Omi Cloud';

  @override
  String get onDeviceRedoHint => 'Надстройте до Omi Pro за разделяне на говорителите и по-висока точност';

  @override
  String get onDeviceKeepEverything => 'Без резюмета за транскрипции на устройството';

  @override
  String get onDeviceKeepEverythingSubtitle =>
      'За транскрипциите на устройството не се създават автоматични резюмета. Omi все още може да получава звук при транскрипция на живо и синхронизиране с облака, а текст при чат, редактиране или след изключване на тази настройка.';

  @override
  String get onDeviceAfterLiveHours => 'Когато достигнете лимита си';

  @override
  String get onDeviceWhen => 'Кога';

  @override
  String get onDeviceSummaries => 'Резюмета';

  @override
  String get onDeviceSummariesOnIphone => 'На този iPhone';

  @override
  String get onDeviceSummariesCloud => 'От Omi Cloud';

  @override
  String get onDeviceSaveLiveHours => 'Винаги транскрибирай на този телефон';

  @override
  String get onDeviceSaveLiveHoursSubtitle => 'Пести използването. Без етикети на говорещите.';

  @override
  String get onDeviceOnThisPhone => 'На този телефон';

  @override
  String get onDeviceAudioWaiting => 'Чакащо аудио на телефона';

  @override
  String get onDeviceRemoveModel => 'Премахни гласовия модел';

  @override
  String get onDeviceRemoveModelTitle => 'Премахване на гласовия модел?';

  @override
  String get onDeviceRemoveModelMessage =>
      'Записите ще чакат на този телефон, докато не го изтеглите отново или използването ви се нулира.';

  @override
  String get onDeviceRemove => 'Премахни';

  @override
  String get onDeviceFinishSetupTitle => 'Завършете настройката, за да видите транскриптите си';

  @override
  String get onDeviceFinishSetupBody =>
      'Достигнахте лимита за този месец. Omi все още записва и запазва аудио на телефона ви. Изтеглете речевия модел и той ще навакса.';

  @override
  String onDeviceDownloadSize(String size) {
    return 'Изтегляне: $size';
  }

  @override
  String get onDeviceUnsupportedBody =>
      'Този телефон все още не може да пусне речевия модел. Аудиото остава запазено, докато използването ви се нулира или надстроите.';

  @override
  String get onDeviceEntrySubtitle => 'Когато достигнете лимита си, транскрибирайте на този телефон';

  @override
  String onDeviceMeterLineShort(int percent, String reset) {
    return '$percent% използвани · $reset';
  }

  @override
  String onDeviceMeterLineHours(int percent, int hours, String reset) {
    return '$percent% използвани · остават около $hours часа запис · $reset';
  }

  @override
  String get onDeviceGetMoreUsage => 'Вземете още потребление';

  @override
  String onDeviceGettingSpeechReady(int percent) {
    return 'Подготовка на речта · $percent%';
  }

  @override
  String heldAudioRecordingTitle(String time) {
    return 'Запис, $time';
  }

  @override
  String heldAudioRecordingSubtitle(String duration) {
    return '$duration · Чака транскрипция';
  }

  @override
  String get heldAudioLiveTitle => 'Облачната транскрипция е на пауза';

  @override
  String get heldAudioLiveBody => 'Достигнахте лимита за този месец. Omi продължава да записва.';

  @override
  String heldAudioRecordedSinceLimit(int minutes) {
    return '$minutes мин записани след лимита';
  }

  @override
  String heldAudioWaiting(String duration) {
    return '$duration в изчакване';
  }

  @override
  String heldAudioCardTitle(String duration) {
    return '$duration чакат транскрибиране';
  }

  @override
  String heldAudioAndMore(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'и още $count',
      one: 'и още 1',
    );
    return '$_temp0';
  }

  @override
  String get heldAudioRecovering => 'Транскрибираме чакащите ви записи';

  @override
  String get processingPaused => 'Обработката е на пауза. Достигнахте лимита за този месец.';

  @override
  String get processingStored => 'Вашите записи са запазени за по-късно.';

  @override
  String processingEstimate(String duration, String percent) {
    return '$duration, $percent% от времето за този месец.';
  }

  @override
  String get processingNewestFirst =>
      'Ще обработим първо най-новите записи до наличния лимит. Останалите ще продължат да чакат.';

  @override
  String get processingProgress => 'Обработване на чакащите ви записи…';

  @override
  String get waitingForTranscriptionAllowance => 'Изчаква се налична квота за транскрипция';

  @override
  String get processingDeferred => 'Чака обработка';

  @override
  String processingCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count чакащи разговора',
      one: '1 чакащ разговор',
    );
    return '$_temp0';
  }

  @override
  String playbackPartialAudioSaved(String saved, String total) {
    return 'Запазени $saved от $total аудио';
  }

  @override
  String get activityAttentionLinkStalledSubtitle => 'Omi продължава да записва';

  @override
  String get episodeNow => 'Сега';

  @override
  String episodeLiveFor(String duration) {
    return 'На живо · $duration';
  }

  @override
  String episodeMomentsCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count момента',
      one: '1 момент',
    );
    return '$_temp0';
  }

  @override
  String get episodeMoments => 'Моменти';

  @override
  String get episodeFollowUps => 'Следващи стъпки';

  @override
  String get episodeOpenTranscript => 'Отвори транскрипцията';

  @override
  String get episodeSoFar => 'Досега';

  @override
  String get episodeUpdatedJustNow => 'Обновено току-що · пълни бележки накрая';

  @override
  String episodeUpdatedMinutesAgo(int minutes) {
    return 'Обновено преди $minutes мин · пълни бележки накрая';
  }

  @override
  String get episodeNotesUnavailable => 'Текущите бележки не се обновяват. Засега вижте транскрипцията.';

  @override
  String episodeCaptureFor(String duration) {
    return 'Записване · $duration';
  }

  @override
  String get episodePrevious => 'Предишен епизод';

  @override
  String captureChunksPending(int pending) {
    return 'Чакащи фрагменти: $pending';
  }

  @override
  String get episodeNotesSoon => 'Бележките се появяват след първите минути разговор.';

  @override
  String get episodeWrapUpNow => 'Приключи сега';

  @override
  String get episodeWrapsUpHint => 'Omi приключва това, когато продължите нататък';

  @override
  String episodeTaskCaptured(String text) {
    return 'Засечена задача: $text';
  }

  @override
  String episodeReminderCaptured(String text) {
    return 'Засечено напомняне: $text';
  }

  @override
  String episodeTaskSaved(String text) {
    return 'Задачата е запазена: $text';
  }

  @override
  String episodeAddingFromOmi(String duration) {
    return 'добавят се $duration от вашия Omi';
  }

  @override
  String get episodeListeningNow => 'Слуша сега';

  @override
  String get deviceHeardToday => 'Чуто днес';

  @override
  String get deviceToSync => 'за синхронизиране';

  @override
  String get deviceRightNow => 'В момента';

  @override
  String deviceLiveEpisode(String duration) {
    return 'Епизод на живо · $duration';
  }

  @override
  String get deviceCatchingUp => 'Наваксва';

  @override
  String deviceCatchingUpProgress(int done, int total) {
    return '$done от $total мин';
  }

  @override
  String get deviceControls => 'Управление';

  @override
  String homeBackgroundLine(String items) {
    return 'Също: $items';
  }

  @override
  String get deviceOnboardingPressButtonTitle => 'Натиснете бутона на Omi';

  @override
  String get deviceOnboardingPressButtonSubtitle => 'Едно кратко натискане. После питайте каквото искате.';

  @override
  String get deviceOnboardingAskNowTitle => 'Задайте въпроса си';

  @override
  String get deviceOnboardingAskNowSubtitle => 'Кажете го на глас. Omi слуша.';

  @override
  String get deviceOnboardingPressAgainHint => 'Готово? Натиснете бутона отново, за да изпратите.';

  @override
  String trialUpsellTitle(int days) {
    return 'Изпробвайте Omi Pro безплатно за $days дни';
  }

  @override
  String get trialUpsellCardNote => 'Добавете карта, за да започнете. Днес не плащате нищо.';

  @override
  String trialUpsellRenewalTerms(int days) {
    return 'След $days дни започва платеният план на цената по-долу, освен ако не се откажете преди това. Отказ от „Настройки > План и използване“.';
  }

  @override
  String trialUpsellClaim(int days) {
    return 'Вземи $days дни пробен период';
  }

  @override
  String settingsUpgradeTrialSubtitle(int days) {
    return 'Започнете $days-дневен безплатен пробен период';
  }

  @override
  String get pairingPowerOnTitle => 'Включете своя Omi';

  @override
  String get pairingPowerOnSubtitle => 'Натиснете бутона веднъж и го дръжте близо до телефона.';

  @override
  String get walkthroughBackgroundRecordingNote => 'Готово. Omi ще продължи да записва разговорите ви във фонов режим.';

  @override
  String get noThanks => 'Не, благодаря';

  @override
  String get recapInTheBackground => 'На заден план';

  @override
  String retentionOfferAccept(int percent) {
    return 'Остани с $percent% отстъпка';
  }

  @override
  String retentionOfferBody(String price, int months) {
    return 'Остани и плащай $price на месец за следващите $months месеца.';
  }

  @override
  String retentionOfferApplied(int percent, int months) {
    return 'Готово. $percent% отстъпка за следващите $months месеца.';
  }

  @override
  String get othersSpeakerLabel => 'Други';

  @override
  String get livePreviewListening => 'Listening… words appear here as you speak.';

  @override
  String get livePreviewStarting => 'Starting live preview…';

  @override
  String get openLoopAnswerDone => 'Готово';

  @override
  String get openLoopAnswerRemind => 'Напомни по-късно';

  @override
  String get openLoopAnswerDrop => 'Изостави го';

  @override
  String get syncRejectionInvalidDate => 'Невалидна дата на записа';

  @override
  String get syncDeleteKeptUploading => 'Някои части все още се качват и бяха запазени';

  @override
  String get syncRejectionServer => 'Отказано от сървъра';

  @override
  String get syncRejectionTooLarge => 'Твърде голям';

  @override
  String get syncCardUploadsPaused => 'Качването е спряно за момент. Ще продължи автоматично.';

  @override
  String episodeContinues(Object title) {
    return 'Продължение „$title“';
  }

  @override
  String episodeLiveSince(Object time) {
    return '· от $time';
  }

  @override
  String get episodeNotesStartWithTranscript => 'Бележките започват, когато пристигне окончателната транскрипция.';

  @override
  String livePreviewBehind(Object duration) {
    return 'Окончателната транскрипция изостава с около $duration';
  }

  @override
  String get livePreviewCatchingUp => 'Окончателната транскрипция настига';

  @override
  String get livePreviewNoEngineBody => 'Думите ти се появяват тук минута-две след като ги изговориш.';

  @override
  String get livePreviewOnPhoneDivider => 'Току-що, на този телефон';

  @override
  String get livePreviewTurnOnLiveText => 'Включи текста на живо';

  @override
  String get onTheWayUploadsByItself => 'Качва се автоматично. Разговорите се попълват, щом записите пристигнат.';

  @override
  String get onTheWayUploadsWhenOnline =>
      'Качва се автоматично, щом отново сте онлайн. Разговорите се попълват, щом записите пристигнат.';

  @override
  String get onTheWayDayUploading => 'Качва се';

  @override
  String get onTheWayDayNext => 'Следващи';

  @override
  String get onTheWayDayQueued => 'На опашка';

  @override
  String get onTheWayNoDate => 'Без дата';

  @override
  String get onTheWayFootnote =>
      'Неуспелите записи продължават да се опитват във фонов режим. Всичко, което не можем да транскрибираме, ни се докладва автоматично.';

  @override
  String deleteLocalRecordingsWarning(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          '$count записа все още не са качени. Ако ги изтриете сега, ще ги загубите — оставете приложението отворено, за да завърши качването.',
      one:
          'Един запис все още не е качен. Ако го изтриете сега, ще го загубите — оставете приложението отворено, за да завърши качването.',
    );
    return '$_temp0';
  }

  @override
  String get deleteConfirmGraceSubtitle => 'Прегледайте какво ще се случи с данните ви, преди да си тръгнете.';

  @override
  String get deletePauseConfirmation => 'Omi е на пауза. Можете да възобновите записването по всяко време.';

  @override
  String deleteProcessingKept(int count, int days) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count записа все още се обработват. Те ще се пазят в акаунта ви още ',
      one: '1 запис все още се обработва. Той ще се пази в акаунта ви още ',
    );
    String _temp1 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: '$days дни.',
      one: '1 ден.',
    );
    return '$_temp0$_temp1';
  }

  @override
  String deleteDataErasedAfterDays(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: 'Спомените и разговорите ви ще бъдат изтрити след $days дни.',
      one: 'Спомените и разговорите ви ще бъдат изтрити след 1 ден.',
    );
    return '$_temp0';
  }

  @override
  String get deleteAppsDisconnectImmediately => 'Приложенията и интеграциите ви ще бъдат прекъснати веднага.';

  @override
  String get deleteSubscriptionImmediately => 'Абонаментът ви ще бъде отменен веднага.';

  @override
  String get deleteRestoreTitle => 'Профилът ви чака да бъде изтрит';

  @override
  String get deleteRestoreSubtitle => 'Променихте ли решението си? Възстановете профила си, преди да бъде изтрит.';

  @override
  String get deleteRestoreKeepData => 'Възстановете спомените и разговорите си.';

  @override
  String get deleteRestoreBillingNotice =>
      'Абонаментът ви остава отменен. Свържете отново приложенията и интеграциите след възстановяването.';

  @override
  String deleteRestoreDaysRemaining(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: 'Имате още $days дни, за да възстановите акаунта си.',
      one: 'Имате още 1 ден, за да възстановите акаунта си.',
    );
    return '$_temp0';
  }

  @override
  String get deleteRestoreButton => 'Възстановяване на профила ми';

  @override
  String get deleteFinishButton => 'Завършване на изтриването';

  @override
  String get deleteFinishNowButton => 'Изтриване на профила ми сега';

  @override
  String get deleteFinishNowWarning =>
      'Това прекратява периода за възстановяване. Профилът ви и записите в него ще бъдат изтрити завинаги.';

  @override
  String get deleteRestoreLessThanDayRemaining => 'Имате по-малко от ден, за да възстановите акаунта си.';

  @override
  String get deleteFinishNowTitle => 'Да изтриете акаунта си?';

  @override
  String get syncHealthAlerts => 'Сигнали за състоянието на синхронизацията';

  @override
  String get syncHealthAlertsDescription => 'Сигнал, ако Omi не е синхронизирал записи повече от ден';

  @override
  String get syncStallAlertTitle => 'Omi не се синхронизира';

  @override
  String syncStallAlertBody(int hours) {
    return 'Няма синхронизирани записи от вашия Omi от повече от $hours часа. Отворете Omi, за да проверите връзката на устройството.';
  }

  @override
  String get activityAttentionSyncStalledTitle => 'Omi не се синхронизира';

  @override
  String activityAttentionSyncStalledSubtitle(int hours) {
    return 'Няма синхронизирани записи от повече от $hours часа';
  }

  @override
  String get yearlySwitchTitle => 'Преминете към годишен';

  @override
  String yearlySwitchRowSavings(String amount) {
    return 'Спестете $amount годишно';
  }

  @override
  String yearlySwitchHomeTitle(String amount) {
    return 'Спестете $amount годишно с годишно плащане';
  }

  @override
  String yearlySwitchFirstYearHeadline(String monthly) {
    return 'Годишно: $monthly/мес. през първата година';
  }

  @override
  String yearlySwitchFirstYearBilled(String price, String yearly) {
    return 'Плаща се годишно: $price за първата година, след това $yearly на година';
  }

  @override
  String get yearlySwitchHomeSubtitle => 'Същият план, плащане веднъж годишно';

  @override
  String get yearlySwitchPlanLabel => 'План';

  @override
  String yearlySwitchPlanValue(String plan, String price) {
    return '$plan, $price годишно';
  }

  @override
  String get yearlySwitchFirstYearLabel => 'Първа година';

  @override
  String yearlySwitchFirstYearValue(String monthly, String price) {
    return '$monthly/мес., $price годишно';
  }

  @override
  String get yearlySwitchDueToday => 'Дължимо днес';

  @override
  String get yearlySwitchRenews => 'Подновяване';

  @override
  String yearlySwitchRenewsAt(String date, String price) {
    return '$date за $price';
  }

  @override
  String get yearlySwitchCreditNote => 'Включва кредит за остатъка от този месец.';

  @override
  String get yearlySwitchDeclined => 'Плащането е отказано. Оставате на месечно плащане.';

  @override
  String get yearlySwitchFailed => 'Превключването не успя. Оставате на месечно плащане.';

  @override
  String get yearlySwitchPreviewFailed => 'Цената не можа да се зареди.';

  @override
  String get yearlySwitchUnavailable => 'Годишното плащане в момента не е достъпно за вашия план.';

  @override
  String get yearlySwitchDoneTitle => 'Вече плащате годишно';

  @override
  String yearlySwitchDoneBody(String amount, String date) {
    return 'Днес са таксувани $amount. Подновяване на $date.';
  }

  @override
  String chatAppsWaitingMessageIn(String app) {
    return 'Изпрати съобщението от $app. Този екран се обновява веднага щом Omi го получи.';
  }

  @override
  String chatAppsCodeExpiredMessageIn(String app) {
    return 'Вземи нов код и го изпрати от $app.';
  }

  @override
  String get episodeWritingNotes => 'Пишем бележките…';

  @override
  String get homeStepTranscribing => 'Транскрибираме…';

  @override
  String get episodeWritingNotesDetail => 'Първо довършваме транскрипцията. Можете да напуснете страницата.';

  @override
  String episodeCoversUpTo(Object time) {
    return 'Обхваща до $time · пълните бележки при приключване';
  }

  @override
  String liveTranscribedUpTo(Object time) {
    return 'Транскрибирано до $time';
  }

  @override
  String liveAudioSaved(Object duration) {
    return 'Запазени $duration';
  }

  @override
  String get liveAudioSavedDetail => 'Говорителите и окончателната транскрипция ще се появят тук при качването.';

  @override
  String get searchNoiseFilter => 'Кратки клипове';

  @override
  String reviewChangeConversationCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count разговора',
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
      one: '1 място',
    );
    return '$_temp0';
  }

  @override
  String reviewChangeShowAll(int count) {
    return 'Покажи всички ($count)';
  }

  @override
  String get reviewChangeSeeEvidence => 'Виж доказателствата';

  @override
  String get reviewChangeViewTask => 'Виж задачата';

  @override
  String get dreamReportShadowBanner =>
      'Режим на визуализация: Dream показва какво би променил, но в профила ви засега нищо не се променя.';

  @override
  String dreamReportStats(int records, int tokens) {
    return 'Прочетени елементи: $records · токени: $tokens';
  }

  @override
  String get dreamReportFeedback => 'Докладвано на екипа на Omi';

  @override
  String dreamReportPasses(int count, int limit) {
    return '$count от $limit изпълнения днес';
  }

  @override
  String dreamReportQueued(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count промени чакат',
      one: '1 промяна чака',
      zero: 'Няма чакащи промени',
    );
    return '$_temp0';
  }

  @override
  String dreamReportDropped(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count по-стари промени са пропуснати',
      one: '1 по-стара промяна е пропусната',
    );
    return '$_temp0';
  }

  @override
  String dreamReportPrivacyHeld(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count доклада са задържани заради поверителност',
      one: '1 доклад е задържан заради поверителност',
    );
    return '$_temp0';
  }

  @override
  String get syncStepLabelDownload => 'Omi → телефон';

  @override
  String get syncStepLabelUpload => 'Качване';

  @override
  String get syncStepLabelTranscribe => 'Транскрипция';

  @override
  String get syncDetailsForSupport => 'За поддръжката';

  @override
  String get episodeOnDeviceNotesFootnote =>
      'Създават се на телефона ти, докато говориш. Пълните бележки идват с окончателната транскрипция.';

  @override
  String get episodeOnThisPhone => 'На този телефон';

  @override
  String get livePreviewNoEngineTitle => 'Записва безопасно';

  @override
  String get onTheWayDetailsForSupport => 'Подробности за поддръжката';

  @override
  String homeNoiseFoldHidden(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Скрити кратки записи: $count',
      one: 'Скрит е 1 кратък запис',
    );
    return '$_temp0';
  }

  @override
  String get homeNoiseFoldShow => 'Показвай';

  @override
  String homeNoiseFoldHide(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Скрий кратки записи: $count',
      one: 'Скрий 1 кратък запис',
    );
    return '$_temp0';
  }

  @override
  String get speakerWholeRecording => 'Прилагане към целия запис';

  @override
  String get speakerSelectionChanged => 'Говорителят се промени. Изберете редовете отново.';

  @override
  String speakerRenameIssue(String reason) {
    String _temp0 = intl.Intl.selectLogic(
      reason,
      {
        'limit': 'Записът е твърде голям. Изберете по-малко редове в един разговор.',
        'partial': 'Някои редове са запазени. Изберете останалите и опитайте отново.',
        'other': 'Някои редове са запазени. Изберете останалите и опитайте отново.',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerRecordingCoverage(String state, int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Преименувани са $count реда само в наличните разговори.',
      one: 'Преименувани са 1 реда само в наличните разговори.',
    );
    String _temp1 = intl.Intl.selectLogic(
      state,
      {
        'scope': 'Други редове с този глас (обхватът на записа не е потвърден)',
        'other': '$_temp0',
      },
    );
    return '$_temp1';
  }

  @override
  String get episodeFinishingUp => 'Завършване…';

  @override
  String get buildAndShareApp => 'Създайте и споделете персонализирано приложение';

  @override
  String get membersAndCounting => '8000+ членове и броят продължава да расте.';

  @override
  String get privacyIntro =>
      'В Omi сме ангажирани със защитата на вашата поверителност. Тази страница ви позволява да контролирате как вашите данни се съхраняват и използват.';

  @override
  String get dataProtectionDesc =>
      'Вашите данни са защитени по подразбиране със силно криптиране. Прегледайте настройките си и бъдещите опции за поверителност по-долу.';

  @override
  String get transcriptionConfig => 'Конфигурирай STT доставчик';

  @override
  String get importDataConfig => 'Импортирайте данни от други източници';

  @override
  String get understandingSubtitle => 'Думи, разбрани от вашите разговори.';

  @override
  String get rememberingSubtitle => 'Факти и детайли, запомнени за вас.';

  @override
  String get debugLogsDesc => 'Помага за диагностициране на проблеми';

  @override
  String get deleteKnowledgeGraphMessage =>
      'Това ще изтрие всички производни данни от графа на знанията (възли и връзки). Вашите оригинални спомени ще останат в безопасност. Графът ще бъде възстановен с течение на времето или при следващо запитване.';

  @override
  String get deleteKnowledgeGraphDesc => 'Изчисти всички възли и връзки';

  @override
  String get enhanceTranscriptAccuracyDesc =>
      'С подобряването на нашия модел, можем да предоставим по-добри резултати от транскрипцията за вашите записи.';

  @override
  String get bestInClassTranscription => 'Най-добра транскрипция в класа си без настройки';

  @override
  String get optimizedForConversation => 'Оптимизирано за разговор';

  @override
  String get highAccuracy => 'Висока точност';

  @override
  String get privacyFirst => 'Поверителност на първо място';

  @override
  String get keepGoing => 'Продължавайте, справяте се страхотно';

  @override
  String get personalGrowthJourney => 'Вашето пътешествие на личностен растеж с AI, който слуша всяка ваша дума.';

  @override
  String get memoryAllowUse => 'Разреши използване';

  @override
  String get memoryDontUse => 'Не използвай';

  @override
  String get alwaysInContext => 'Винаги в контекста';

  @override
  String get firmwareBatteryAbove15 => 'Батерия над 15%';

  @override
  String get configureSttProvider => 'Конфигуриране на доставчик на STT';

  @override
  String get clearAllNodesAndConnections => 'Изчистване на всички възли и връзки';

  @override
  String get welcomeToOmiDescription =>
      'Добре дошли в Omi! Вашият AI спътник е готов да ви помогне с разговори, задачи и още.';

  @override
  String get conversationsProcessedAutomatically => 'Разговорите се обработват автоматично';

  @override
  String get getInsightsInstantly => 'Получавайте прозрения и обобщения моментално';

  @override
  String get dailyScoreDescription => 'Резултат, който ви помага\nда се фокусирате върху изпълнението.';

  @override
  String get startConversation => 'Започнете разговор и нека магията започне';

  @override
  String get wearableAiCompanion => 'Носим AI спътник';

  @override
  String get organizeAndControlMemories => 'Организирайте и контролирайте спомените си';

  @override
  String get setAllMemoriesToPrivate => 'Задай всички спомени като частни';

  @override
  String get setAllMemoriesToPublic => 'Задай всички спомени като публични';

  @override
  String get selectPreferredLanguageForBestExperience => 'Изберете предпочитания език за най-добро Omi изживяване';

  @override
  String get enableFeaturesForBestExperience =>
      'Активирайте функции за най-доброто Omi изживяване на вашето устройство.';

  @override
  String get deliveryTimeDescription => 'Кога да получавате дневното си резюме';

  @override
  String get configureSTTProvider => 'Конфигуриране на доставчик на STT';

  @override
  String get setConversationEndDescription => 'Задайте кога разговорите приключват автоматично';

  @override
  String get clearNodesDescription => 'Изчистване на всички възли и връзки';

  @override
  String get deleteKnowledgeGraphWarning =>
      'Това ще изтрие всички производни данни от графа на знанието. Вашите оригинални спомени остават в безопасност.';

  @override
  String get createAndShareYourApp => 'Създайте и споделете вашето приложение';

  @override
  String get e2eeDescription =>
      'Криптирането от край до край е златният стандарт за поверителност. Когато е активирано, вашите данни се криптират на вашето устройство, преди да бъдат изпратени до нашите сървъри. Това означава, че никой, дори Omi, не може да получи достъп до вашето съдържание.';

  @override
  String get secureEncryptionDescription =>
      'Вашите данни са криптирани с ключ, уникален за вас, на нашите сървъри, хоствани в Google Cloud. Това означава, че вашето сурово съдържание е недостъпно за никого, включително персонала на Omi или Google, директно от базата данни.';

  @override
  String get e2eeCardDescription =>
      'Активирайте за максимална сигурност, при която само вие имате достъп до данните си. Докоснете, за да научите повече.';

  @override
  String get yourOmiUnleashed => 'Вашият Omi, освободен. Станете неограничени за безкрайни възможности.';

  @override
  String get privacyIntroText =>
      'В Omi приемаме поверителността ви много сериозно. Искаме да бъдем прозрачни относно данните, които събираме и как ги използваме за подобряване на продукта. Ето какво трябва да знаете:';

  @override
  String get commitmentText =>
      'Ние сме ангажирани да използваме събраните данни само за да направим Omi по-добър продукт за вас. Вашата поверителност и доверие са от първостепенно значение за нас.';

  @override
  String get thankYouText =>
      'Благодарим ви, че сте ценен потребител на Omi. Ако имате въпроси или притеснения, не се колебайте да се свържете с нас на team@basedhardware.com.';

  @override
  String get knowledgeGraphDeleteDescription =>
      'Това ще изтрие всички производни данни от графа на знанията (възли и връзки). Оригиналните ви спомени ще останат в безопасност. Графът ще бъде възстановен с времето или при следваща заявка.';

  @override
  String get howPeopleWorks =>
      'След като създадете човек, можете да отидете в транскрипция на разговор и да му зададете съответните сегменти, така Omi ще може да разпознава и неговата реч!';

  @override
  String get buildAndShareYourCustomApp => 'Създайте и споделете персонализирано приложение';

  @override
  String get onboardingChooseYourPreference => 'Изберете предпочитанието си';

  @override
  String get onboardingGrantRequiredAccess => 'Дайте необходимия достъп';

  @override
  String get apiEnvironmentDescription => 'Изберете към кой сървър да се свържете';

  @override
  String get phoneCallsUpsellFeature4 => 'Вашите обаждания остават лични и сигурни';

  @override
  String get omisStorageDesc =>
      'Когато Omi не е свързан с телефона ви, той съхранява аудиото локално във вградената си памет. Никога няма да загубите запис.';

  @override
  String get permissionsSetupDescription => 'Активирайте няколко разрешения, за да може Omi да работи магически.';

  @override
  String get architectSubtitle => 'AI за напреднали — хиляди чатове + агентна автоматизация';

  @override
  String syncCardProgressOf(int current, int total) {
    return '$current от $total';
  }

  @override
  String get newestFirst => 'Първо най-новите';

  @override
  String get backgroundModeNote => 'Засега работи само с устройства Omi и непрекъснато се подобрява.';

  @override
  String conversationsNotCapturedCount(int count) {
    return 'Не е записано ($count)';
  }

  @override
  String get speakerTagPromptSubtitle => 'Бърза проверка на гласовете от последните два дни';

  @override
  String transcriptionsPendingCount(int count) {
    return 'Чакащи транскрипции $count';
  }

  @override
  String get captureRecoveryBanner => 'Omi не изпраща аудио — докоснете, за да се свържете отново';

  @override
  String get capturePendantDisconnectedDetail =>
      'Висулката загуби връзка с този телефон. Omi ще се свърже отново сам, когато висулката е включена и наблизо. Всичко записано дотук е запазено.';

  @override
  String get capturePendantDisconnectedShort => 'Omi ще се свърже отново сам';

  @override
  String pinPersonSubtitle(String name) {
    return 'Запазете $name и очаквайте този човек във вашите разговори';
  }

  @override
  String get pinPersonHonestLine => 'Omi пита, преди да съпостави близки гласове.';

  @override
  String speakerTagPromptHintConfirm(String name) {
    return '„Да“ повишава сигурността за $name.';
  }

  @override
  String get localCopiesSection => 'Локални копия';

  @override
  String get forYou => 'За вас';

  @override
  String get stopThese => 'Спри тези';

  @override
  String get addToTasks => 'Добави в Задачи';

  @override
  String get showInTranscript => 'Покажи в транскрипцията';

  @override
  String tentativeTaskDueDate(String date) {
    return 'Срок около $date';
  }

  @override
  String tentativeTaskDueDateSemantics(String date) {
    return 'Предполагаем срок $date';
  }

  @override
  String get openTask => 'Отвори задачата';

  @override
  String get completeTask => 'Завърши задачата';

  @override
  String get reopenTask => 'Отвори задачата отново';

  @override
  String get addingToTasks => 'Добавя се в Задачи';

  @override
  String get taskAddedToTasks => 'Задачата е създадена';

  @override
  String get completedStatus => 'Завършено';

  @override
  String get notCompletedStatus => 'В изчакване';

  @override
  String get referralAffiliate => 'Партньорска програма';

  @override
  String get referralCampaignTerms =>
      'Приятелите получават 10% отстъпка за устройства Omi. Покупките на първите 2 различни приятели отключват 2 месеца Pro, покупките на следващите 3 различни приятели още 3. До 5 приятели и 5 месеца общо.';

  @override
  String referralMilestone(int months, int count, int target) {
    return '$months месеца Pro · $count/$target покупки';
  }

  @override
  String get referralClaim => 'Вземи наградата';

  @override
  String referralClaimed(int months) {
    return 'Получени $months месеца Pro';
  }

  @override
  String get referralRewardPending => 'Наградата се запазва до края на платения абонамент.';

  @override
  String get referralCampaignTitle => 'Препоръчайте Omi. Получете Pro безплатно.';

  @override
  String get referralCampaignSubtitle => '10% отстъпка от Omi за тях. До 5 месеца Pro за теб.';

  @override
  String get referralShareInvite => 'Сподели покана';

  @override
  String get referralYourRewards => 'Твоите награди';

  @override
  String get referralRewardFirstTitle => '2 месеца Pro';

  @override
  String get referralRewardFirstDetail => 'Когато 2 приятели купят Omi';

  @override
  String get referralRewardSecondTitle => 'Още 3 месеца';

  @override
  String get referralRewardSecondDetail => 'Когато още 3 приятели купят';

  @override
  String get referralClaimShort => 'Вземи';

  @override
  String get paymentDeclinedTitle => 'Картата ви беше отхвърлена';

  @override
  String paymentDeclinedMonthlyMessage(String plan, String price) {
    return 'Обновете картата или върнете $plan за $price на месец';
  }

  @override
  String paymentDeclinedAutoMonthlyMessage(String yearly, String date, String monthly, String settings) {
    return 'Годишното ви плащане от $yearly не премина. На $date или след това ще ви прехвърлим на месечния план за $monthly на месец. Актуализирайте картата си, за да останете на годишния, или откажете от $settings.';
  }

  @override
  String get monthlyMoveTitle => 'Вече сте на месечния план';

  @override
  String monthlyMoveMessage(String date, String price, String settings, String email) {
    return 'На $date бяха таксувани $price и планът се подновява всеки месец. Откажете от $settings. За възстановяване на сумата пишете на $email.';
  }

  @override
  String get trialChargeDeclinedMessage => 'Вашият план Omi не стартира. Обновете картата си, за да го включите.';

  @override
  String paymentDeclinedKeepPlanMessage(String plan) {
    return 'Обновете картата, за да запазите $plan';
  }

  @override
  String paymentDeclinedMessage(Object plan) {
    return 'Обновете картата, за да възстановите $plan';
  }

  @override
  String get hasLinkedTasksLabel => 'Има свързани задачи';

  @override
  String get hasTasksFilter => 'Със задачи';

  @override
  String firmwareUpdateNotInstalledMessage(String version) {
    return 'The update didn\'t install. Your pendant is still on $version. Please try again.';
  }

  @override
  String firmwareUpdateNotInstalledCv1Message(String version) {
    return 'Актуализацията не се инсталира. Висулката ви продължава да работи с текущия фърмуер ($version). Моля, свържете се с поддръжката, вместо да опитвате актуализацията отново.';
  }

  @override
  String get firmwareUpdateUnconfirmedMessage =>
      'Couldn\'t confirm the update. Your pendant hasn\'t reconnected yet. Keep it nearby and check its firmware version before trying again.';

  @override
  String get firmwareUpdateUnconfirmedTitle => 'Update Not Confirmed';

  @override
  String get firmwareVerifyingInstallation => 'Confirming installation… This may take up to 3 minutes.';

  @override
  String get monthlySwitchTitle => 'Преминете към месечен';

  @override
  String monthlySwitchPlanValue(String plan, String price) {
    return '$plan, $price на месец';
  }

  @override
  String monthlySwitchNote(String yearly) {
    return 'Заменя неплатеното годишно плащане от $yearly. Подновява се всеки месец. Отказ по всяко време.';
  }

  @override
  String get monthlySwitchDeclined => 'Плащането е отказано. Планът ви не е променен.';

  @override
  String get monthlySwitchUnavailable => 'Преминаването в момента не е достъпно. Вместо това обновете картата.';

  @override
  String get monthlySwitchDoneTitle => 'Вече плащате месечно';

  @override
  String monthlySwitchDoneBody(String price) {
    return 'Днес са платени $price. Подновява се всеки месец.';
  }

  @override
  String get processingDeleteScopeChanged => 'Списъкът за обработка се промени. Прегледайте го и опитайте отново.';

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
      other: '$limitString безплатни минути',
      one: '$limitString безплатна минута',
    );
    return 'Използвани $usedString от $_temp0';
  }

  @override
  String freeMinutesResets(String date) {
    return 'Нулиране на $date';
  }

  @override
  String get freeCapBody => 'Безплатната транскрипция в облака е временно спряна.';

  @override
  String get omiProPlanName => 'Omi Pro';

  @override
  String get freeCapProUnlimited => 'Неограничена облачна транскрипция';

  @override
  String get freeCapProAccuracy => 'Най-добра точност';

  @override
  String get freeCapProWaiting => 'Транскрибира чакащите ви записи';

  @override
  String get planChoiceRowTitle => 'Изберете как да продължи транскрипцията';

  @override
  String get planChoiceRowSubtitle => 'Omi Pro или на този телефон';

  @override
  String get freeCapPhoneSubtitle => 'Безплатно. Остава включено, докато не превключите обратно.';

  @override
  String get transcribingOnThisPhone => 'Транскрибира се на този телефон';

  @override
  String get getPro => 'Вземете Pro';

  @override
  String get unlock => 'Отключване';

  @override
  String get transcribeWith => 'Транскрибиране чрез';

  @override
  String get omiCloud => 'Облак на Omi';

  @override
  String get thisPhone => 'Този телефон';

  @override
  String get onDeviceReady => 'Готово';

  @override
  String cloudMinutesLeft(int left, int limit, String date) {
    return 'Остават $left от $limit мин · нулиране на $date';
  }

  @override
  String cloudMinutesAvailable(int minutes) {
    return 'Налични са $minutes облачни минути';
  }

  @override
  String get switchBack => 'Превключване обратно';

  @override
  String get setUpThisPhone => 'Настройване на този телефон';

  @override
  String get speechRecognition => 'Разпознаване на реч';

  @override
  String get audioStaysOnPhone => 'Аудиото остава на телефона ви';

  @override
  String onDeviceModelDownloadSize(int size) {
    return 'Изтегляне $size МБ';
  }

  @override
  String get downloadNow => 'Изтегляне сега';

  @override
  String get onWifiLater => 'По-късно през Wi-Fi';

  @override
  String get conversationWritingSummary => 'Пишем вашето резюме…';

  @override
  String get onTheWayServerWork => 'Работа, отчетена от сървъра';

  @override
  String get finishNothingToProcess => 'Все още няма какво да се обработи.';

  @override
  String get finishStillProcessing => 'Все още се обработва. Ще се появи на началния екран.';

  @override
  String get finishBackToHome => 'Към началото';

  @override
  String get conversationSummaryWhenItEnds => 'Обобщение, когато този разговор приключи';

  @override
  String get deviceUploadsWaitingOnServer => 'Качвания, чакащи на сървъра';

  @override
  String get syncSectionUploaded => 'Качени';

  @override
  String get deviceUploadsWaitingOnServerSubtitle => 'Аудиото ви е в безопасност на устройството или телефона';

  @override
  String conversationSummaryThrough(String time) {
    return 'Обобщение до $time';
  }

  @override
  String get conversationRecentTranscript => 'Скорошен транскрипт';

  @override
  String get finishAlreadySaved => 'Вече е запазено. Намира се в „Начало“.';

  @override
  String get finishAudioNotReceived => 'Аудиото още е по пътя.';

  @override
  String get finishFailedOffline => 'Не успя. Аудиото ви е в безопасност.';

  @override
  String get finishFailed => 'Не успя. Аудиото ви е в безопасност.';

  @override
  String get micBlockedCannotRecord => 'Разрешете микрофона за запис.';

  @override
  String get couldNotStartRecording => 'Записът не можа да бъде стартиран.';

  @override
  String get restorePurchasesFailed => 'Планът ви не можа да бъде проверен.';

  @override
  String get firmwareCheckFailed => 'Проверката за актуализации не успя.';

  @override
  String get conversationStillPublic => 'Все още е споделено чрез връзка.';

  @override
  String get goalSaveFailed => 'Целта ви не можа да бъде запазена.';

  @override
  String get goalDeleteFailed => 'Изтриването не успя. Целта е възстановена.';

  @override
  String get goalsLoadFailed => 'Целите ви не можаха да бъдат заредени.';

  @override
  String get missingTargetEndedRecording => 'Този запис е приключил.';

  @override
  String get missingTargetMemory => 'Този спомен е изчезнал.';

  @override
  String get missingTargetTask => 'Тази задача е изчезнала.';

  @override
  String get missingTargetConversation => 'Този разговор не можа да бъде отворен.';

  @override
  String get couldNotRefreshConversations => 'Обновяването не успя.';

  @override
  String get connectDeviceForOfflineSync => 'Свържете вашия Omi, за да синхронизирате.';

  @override
  String get useDifferentAccountMessage =>
      'Ще излезете от акаунта си, а настройките на Omi на този телефон ще бъдат нулирани.';

  @override
  String get rayBanMetaNotFoundAfterSetup => 'Очилата не са открити. Включени ли са?';

  @override
  String get couldNotMoveTask => 'Задачата не можа да бъде преместена.';

  @override
  String lockedTasksKept(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Изтрито. Запазени са $count заключени задачи.',
      one: 'Изтрито. Запазена е 1 заключена задача.',
    );
    return '$_temp0';
  }

  @override
  String get settingNotSaved => 'Промяната не можа да бъде запазена.';

  @override
  String get couldNotLoadNotificationSettings => 'Настройките ви не можаха да бъдат заредени.';

  @override
  String get waitForOmiToFinish => 'Изчакайте Omi да приключи.';

  @override
  String get voiceNoteTooShort => 'Твърде кратко. Задръжте за запис.';

  @override
  String get submitAppMissingFields => 'За да изпратите, добавете име, описание, изображение, категория и възможност.';

  @override
  String get appSetupNotFinished => 'Настройката още не е завършена.';

  @override
  String get finishNothingKeptTitle => 'Няма какво да се запази';

  @override
  String get submitAppFinishDetails => 'За да изпратите, попълнете отгоре данните за възможността и цените.';

  @override
  String get finishNothingNew => 'Все още няма нищо ново.';

  @override
  String get takingLongerThanUsual => 'Отнема повече време от обичайното. Скоро ще е в „Начало“.';

  @override
  String get couldNotCheckOnIt => 'Не можа да се провери. Опитайте отново.';

  @override
  String get upgradeToOpenThisOne => 'Надградете, за да отворите този разговор.';

  @override
  String get missingTargetConversationGone => 'Този разговор беше изтрит.';

  @override
  String get cantConnectRightNow => 'Не може да се свърже в момента.';

  @override
  String get loadOlderFailed => 'По-старите не можаха да бъдат заредени. Докоснете, за да опитате отново.';

  @override
  String listeningWithDuration(String duration) {
    return 'Слушаме · $duration';
  }

  @override
  String get conversationLiveNoEdits => 'Изчакайте да приключи, за да го промените.';

  @override
  String get finishedSummaryReady => 'Обобщението е готово';

  @override
  String get writingSummaryStatus => 'Пише се обобщение…';

  @override
  String get stillWorkingOnIt => 'Все още работим по него.';

  @override
  String get deviceReadyToUse => 'Готово за използване';

  @override
  String get firmwareUpdateFirmwareTooOld =>
      'Фърмуерът на устройството ви е твърде стар за тази актуализация. Свържете се с поддръжката за помощ с актуализирането на устройството.';

  @override
  String get firmwareUpdateAppRequired =>
      'Тази актуализация на фърмуера изисква по-нова версия на приложението Omi. Актуализирайте приложението от магазина си за приложения и проверете отново.';

  @override
  String get quietPayerTitle => 'Няма записи от 5 дни';

  @override
  String get quietPayerMessage => 'Проверете своя Omi.';

  @override
  String get quietPayerCheck => 'Провери';

  @override
  String get playManageSubscription => 'Управление на абонамента';

  @override
  String get playBilledByGoogle => 'Таксува се чрез Google Play';

  @override
  String get playPurchasePending => 'Плащането чака. Omi Pro започва, щом Google Play го потвърди.';

  @override
  String get playRestoreOtherSignIn =>
      'Вашият Omi Pro е в друг акаунт. Влезте с акаунта, с който сте го купили, или се свържете с поддръжката.';

  @override
  String get playRestoreUnavailable => 'Не успяхме да потвърдим покупката. Опитайте пак или се свържете с поддръжката.';

  @override
  String get playRestoreSwitch => 'Смяна на акаунт';

  @override
  String get playRestoreSupport => 'Свържете се с поддръжката';

  @override
  String get playPurchaseOtherAccount => 'Тази покупка в Google Play принадлежи на друг акаунт в Omi.';

  @override
  String get playPurchaseNotConfirmed => 'Не успяхме да потвърдим покупката. Ще опитаме отново автоматично.';

  @override
  String get playRenewalTerms =>
      'Подновява се автоматично на показаната цена, докато не го откажете. Управлявайте или отказвайте по всяко време в Google Play.';

  @override
  String get playPaidAppUnavailable => 'Не е налично за Android';

  @override
  String get pageNotAvailableInApp => 'Тази страница не е достъпна в приложението.';

  @override
  String get shopOrderPlacedCheckEmail => 'Поръчката е направена. Проверете имейла си за потвърждението.';

  @override
  String get prepaidCodeOnlyEntry => 'Активиране на предплатен код';

  @override
  String get prepaidCodeOnlyDiscountError => 'Тук могат да се активират само изцяло предплатени кодове.';

  @override
  String get prepaidCodeEntry => 'Имате код?';

  @override
  String get prepaidCodeTitle => 'Активиране на код';

  @override
  String get prepaidCodeFieldHint => 'Въведете вашия код';

  @override
  String get prepaidCodeRedeem => 'Активирай';

  @override
  String get prepaidCodeRedeemed => 'Кодът е активиран';

  @override
  String prepaidCodeResult(String reason) {
    String _temp0 = intl.Intl.selectLogic(
      reason,
      {
        'invalid': 'Този код не е валиден. Проверете го и опитайте отново.',
        'used': 'Този код вече е използван.',
        'expired': 'Този код е изтекъл.',
        'hasPlan': 'Вече имате план. Кодът ви не е използван. Активирайте го, след като планът ви приключи.',
        'notPrepaid': 'Този код не може да се активира тук. Използвайте го, когато изберете план.',
        'notEligible': 'Този код не може да се използва в този акаунт.',
        'rateLimited': 'Твърде много опити. Опитайте по-късно.',
        'other': 'Нещо се обърка. Опитайте отново.',
      },
    );
    return '$_temp0';
  }

  @override
  String get playStripeBilledOnWeb => 'Таксува се чрез omi.me. Откажете оттук по всяко време.';

  @override
  String get playStripeBilledOnWebShort => 'Таксува се чрез omi.me.';

  @override
  String playStripePlanPaused(String plan) {
    return 'Планът ви $plan е на пауза.';
  }

  @override
  String get firmwareNewestSupportedForDevice =>
      'Вашето устройство вече работи с най-новата поддържана версия на фърмуера';

  @override
  String get firmwareSyncRecordingsFirstTitle => 'Първо синхронизирайте записите си';

  @override
  String get firmwareSyncRecordingsFirstMessage =>
      'Някои записи все още са на устройството. Оставете ги да приключат със синхронизирането към телефона, след което започнете актуализацията.';

  @override
  String get deleteFromServerTitle => 'Изтриване навсякъде?';

  @override
  String get deleteFromServerMessage =>
      'Този запис е качен, но все още не е транскрибиран. Изтриването му окончателно премахва и копието на сървърите на Omi, така че никога няма да бъде транскрибиран. Това не може да бъде отменено.';

  @override
  String get deletedRecordingAlreadyTranscribed => 'Вече е транскрибиран. Изтрийте разговора му, за да го премахнете.';

  @override
  String get deletedRecordingWillBeProcessed =>
      'Обработката на този запис ще продължи. Можете да изтриете разговора, когато се появи.';

  @override
  String get deleteRecordingKeepsConversation =>
      'Изтриването тук премахва копието от телефона. Разговорите за вече транскрибираните записи остават.';

  @override
  String get batteryRestartToRefresh => 'Рестартирайте Omi, за да опресните стойността';

  @override
  String get transcriptHoldLineHint => 'Натиснете и задръжте ред, за да посочите кой говори.';

  @override
  String get experimentalDesign => 'Експериментален дизайн';

  @override
  String get experimentalDesignDescription => 'Изпробвайте новия дизайн преди пускането му.';

  @override
  String get endConversationShort => 'Край';

  @override
  String get storageUploadedTitle => 'Вече качено';

  @override
  String get storageUploadedSubtitle => 'Вече транскрибирано. Нищо не се губи при изтриването на копието от телефона.';

  @override
  String get storageFreeUpSpace => 'Освободи място';

  @override
  String get storageNotUploadedTitle => 'Още не е качено';

  @override
  String get storageNotUploadedWarning => 'При изтриване това аудио се губи завинаги.';

  @override
  String get storageDeleteEverything => 'Изтрий всичко';

  @override
  String storageFreeUpTitle(String duration) {
    return 'Освобождаване на $duration?';
  }

  @override
  String get storageFreeUpMessage =>
      'Премахва копието на вече транскрибираното аудио от този телефон. Разговорите ви остават.';

  @override
  String get storageDeletePendingMessage =>
      'Това аудио не е качено, така че не може да бъде възстановено. Синхронизацията се спира временно по време на изтриването.';

  @override
  String storageDeleteAllTitle(String duration) {
    return 'Изтриване на всичките $duration аудио?';
  }

  @override
  String storageDeleteAllMessage(String duration) {
    return 'Включва $duration, което не е качено и не може да бъде възстановено. Синхронизацията се спира временно по време на изтриването.';
  }

  @override
  String get storageDeleteAllUploadedMessage =>
      'Премахва всички записи, съхранявани на този телефон. Разговорите ви остават.';

  @override
  String get storageClearStopping => 'Спиране на синхронизацията…';

  @override
  String storageClearDeleting(String progress) {
    return 'Изтриване… $progress';
  }

  @override
  String get storageClearVerifying => 'Проверка какво е останало…';

  @override
  String storageClearDone(String duration) {
    return 'Изтрито $duration';
  }

  @override
  String storageClearPartial(String deleted, String remaining) {
    return 'Изтрито $deleted. $remaining не можа да бъде изтрито.';
  }

  @override
  String storageClearOmiUnreachable(String duration) {
    return '$duration все още е на вашия Omi. Свържете го и опитайте отново.';
  }

  @override
  String get storageClearFailed => 'Изтриването не успя. Опитайте отново.';

  @override
  String get syncDetailsBeingChecked => 'Резервни копия на запазените разговори';

  @override
  String get consentPromisesTitle => 'Разговорите ви си остават ваши';

  @override
  String get consentPromiseEncrypted => 'Криптирани при изпращане и съхранение.';

  @override
  String get consentPromiseOpenSource => 'Omi е с отворен код, така че всеки може да провери как работи.';

  @override
  String get consentPromiseDeleteAnytime => 'Изтривайте всеки разговор или всичките си данни по всяко време.';

  @override
  String get consentPromiseNoTraining => 'Партньорите ни в областта на ИИ не обучават моделите си с вашите разговори.';

  @override
  String get permissionPrimingBlocked => 'Това е изключено в настройките. Включете го там, за да го използвате.';

  @override
  String get permissionPrimingNotificationsTitle => 'Получавайте последващите си напомняния веднага щом са готови';

  @override
  String get permissionPrimingNotificationsBody =>
      'Omi изпраща обобщения на разговори, напомняния за задачи и отговори от приложенията ви. Можете да промените това по всяко време в настройките.';

  @override
  String get permissionPrimingNotificationsCta => 'Разрешаване на известия';

  @override
  String get permissionPrimingNotificationsSample => 'Разговорът ви със Sam: 3 последващи съобщения за изпращане';

  @override
  String get permissionPrimingLocationTitle => 'Помнете къде са се случили нещата';

  @override
  String get permissionPrimingLocationBody =>
      'Omi използва местоположението ви, за да отбелязва къде са се състояли разговорите, и да дава местни отговори в чата (като времето и близките места) с помощта на ИИ и уеб търсене. Можете да промените това по всяко време в Настройки.';

  @override
  String get permissionPrimingLocationCta => 'Разрешаване на местоположението';

  @override
  String get permissionPrimingLocationSample => 'Кафе със Sam · Център';

  @override
  String get permissionPrimingBackgroundTitle => 'Поддържайте Omi активен във фонов режим';

  @override
  String get pairingHavingTrouble => 'Имате затруднения?';

  @override
  String get pairingHoldCloseTitle => 'Дръжте Omi близо до телефона си';

  @override
  String get pairingLookingForOmi => 'Търсене на Omi…';

  @override
  String get pairingConnecting => 'Свързване…';

  @override
  String get pairingConnected => 'Свързано';

  @override
  String get pairingClosedCheckLight => 'Няма светлина? Натиснете бутона веднъж, за да го включите.';

  @override
  String get pairingClosedCheckCharge => 'Все още няма светлина? Заредете го за няколко минути.';

  @override
  String get pairingClosedCheckNear => 'Доближете устройството до телефона си и опитайте отново.';

  @override
  String get pairingPickerClosed => 'Не е избрано устройство.';

  @override
  String get pairingReadyTitle => 'Вашият Omi е готов';

  @override
  String get firstMemoryListeningDevice => 'Слушане през вашия Omi';

  @override
  String get firstMemoryListeningPhone => 'Слушане през телефона ви';

  @override
  String get firstMemoryMicrophoneNeeded => 'Omi се нуждае от микрофона ви, за да ви чува.';

  @override
  String get firstMemoryAllowMicrophone => 'Разрешаване на микрофона';

  @override
  String get firstMemoryCouldNotStart => 'Omi не успя да започне да слуша. Засега можете да пропуснете това.';

  @override
  String get firstMemoryFreeTalkTitle => 'Разкажете на Omi за седмицата си';

  @override
  String get firstMemoryFreeTalkDevice => 'Просто говорете. Вашият Omi вече слуша, не са нужни бутони.';

  @override
  String get firstMemoryFreeTalkPhone => 'Просто говорете. Засега Omi слуша през телефона ви.';

  @override
  String get firstMemoryFreeTalkHints =>
      'Например: върху какво работите, какво обичате да правите или кого ще видите тази седмица.';

  @override
  String get firstMemoryTranscriptPlaceholder => 'Думите ви ще се появяват тук, докато говорите.';

  @override
  String get pairingAddDevice => 'Добавяне на устройство';

  @override
  String get pairingAddDeviceHint =>
      'Включете устройството и го дръжте близо до телефона си, след което докоснете „Добавяне на устройство“.';

  @override
  String get pairingLookingForDevice => 'Търсене на устройството ви…';

  @override
  String get pairingConnectFailed =>
      'Неуспешно свързване. Проверете дали светлината му свети в червено и дали е до телефона ви, или изберете друго устройство.';

  @override
  String get pairingPickerUnavailable => 'Не успяхме да започнем свързването. Опитайте отново след малко.';

  @override
  String get pairingSetupFailed =>
      'Настройката не завърши. Дръжте устройството близо до телефона си и опитайте отново.';

  @override
  String get deviceOnboardingSkipStep => 'Пропускане на тази стъпка';

  @override
  String get voiceProfileNotesOnTheWay => 'Бележките ви се изпращат към началния екран';

  @override
  String get voiceProfileRecordingInProgress =>
      'В момента Omi записва разговор. Отворете го най-горе в „Начало“ и докоснете „Край на разговор“, след което се върнете, за да научите Omi на гласа си.';

  @override
  String playbackSkipBack(String seconds) {
    return 'Назад с $seconds секунди';
  }

  @override
  String playbackSkipForward(String seconds) {
    return 'Напред с $seconds секунди';
  }

  @override
  String speakerTalkTime(String duration) {
    return 'Време за говорене $duration';
  }

  @override
  String speakerClipPlay(String time) {
    return 'Пусни откъса от $time';
  }

  @override
  String get speakerClipStop => 'Спри откъса';

  @override
  String playbackSpeedChange(String speed) {
    return 'Промени скоростта на $speed';
  }

  @override
  String get deviceCatchUpFromOmi => 'от вашия Omi';

  @override
  String get deviceNotUploading => 'Не се качва';

  @override
  String get deviceSafeOnPhone => 'в безопасност на този телефон';

  @override
  String deviceUploadingQueue(String duration) {
    return 'Качва се $duration';
  }

  @override
  String get onTheWayMovingFromOmi =>
      'Прехвърляме аудиото от вашия Omi към този телефон. Разговорите ще се появяват, когато пристигнат.';

  @override
  String get uploadsNotGoingThrough => 'Качването не минава';

  @override
  String uploadsSafeOnPhone(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count записа са в безопасност на този телефон. Omi продължава да опитва автоматично.',
      one: '1 запис е в безопасност на този телефон. Omi продължава да опитва автоматично.',
    );
    return '$_temp0';
  }

  @override
  String get syncDetailsCouldNotUpload => 'Неуспешно качване';

  @override
  String get localAudioKeepRecent => 'Последните 7 дни';

  @override
  String get localAudioKeepAlways => 'Винаги';

  @override
  String get localAudioKeepRecentSubtitle => 'Последните разговори се възпроизвеждат веднага. До 2 GB.';

  @override
  String get localAudioKeepAlwaysSubtitle => 'Всеки запис остава на този телефон.';

  @override
  String get syncCardNoNewRecordings => 'Няма нови записи за синхронизиране';

  @override
  String get deviceAlsoCatchingUp => 'също се прехвърля от вашия Omi';

  @override
  String localAudioKeepDays(int days) {
    return '$days дни';
  }

  @override
  String get localAudioKeepUntilDeleted => 'Докато не го изтриете';

  @override
  String get localAudioKeepCurrentSubtitle =>
      'Текущата ви настройка. Изберете една от опциите по-долу, за да я промените.';

  @override
  String get localAudioKeepRecentConfirmTitle => 'Да запазим само последните 7 дни?';

  @override
  String get localAudioKeepRecentConfirmMessage =>
      'Аудиото, по-старо от 7 дни, ще бъде премахнато от този телефон. Разговорите ви ще останат, както и аудиото, което Omi съхранява в облака.';

  @override
  String get localAudioKeepRecentConfirmAction => 'Премахване на старото аудио';

  @override
  String homeLockedTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count записа в очакване',
      one: '1 запис в очакване',
    );
    return '$_temp0';
  }

  @override
  String get homeLockedSubtitle => 'Запазено безопасно · отключете, за да прочетете';

  @override
  String get homeLockedSubtitleNoPlans => 'На сигурно място · обработката е на пауза';

  @override
  String homeOlderNotesTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count по-стари бележки',
      one: '1 по-стара бележка',
    );
    return '$_temp0';
  }

  @override
  String get homeOlderNotesSubtitle => 'Над 30 дни · не е изтрито';

  @override
  String get olderNotesTitle => 'По-стари от 30 дни';

  @override
  String get olderNotesPlan =>
      'Безплатният план показва бележките от последните 30 дни. Pro отново показва по-старите.';

  @override
  String get freeHistoryNoticeTitle => 'За по-старите бележки ще е нужен Pro';

  @override
  String freeHistoryNoticeBody(String date, int days, String page) {
    return 'От $date безплатният план показва бележките от последните $days дни. По-старите бележки са скрити, а не изтрити. Pro отново показва всички. Можете да експортирате всичко по всяко време в Настройки, в раздел „$page“.';
  }

  @override
  String olderNotesSafe(String page) {
    return 'Нищо не е изтрито. Можете да експортирате всичко в Настройки, в раздел „$page“.';
  }

  @override
  String get homeTakingLonger => 'Отнема повече време от обичайното';

  @override
  String get homeFinishingOpensWhenReady => 'Отваря се веднага щом е готов';

  @override
  String get activityOnThisPhone => 'На този телефон';

  @override
  String activityUnlinkedRecordings(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          'Не успяхме да определим от кой профил са направени $count записа на този телефон. Те остават на телефона.',
      many: 'Не успяхме да определим от кой профил са направени $count записа на този телефон. Те остават на телефона.',
      few: 'Не успяхме да определим от кой профил са направени $count записа на този телефон. Те остават на телефона.',
      one: 'Не успяхме да определим от кой профил е направен $count запис на този телефон. Той остава на телефона.',
    );
    return '$_temp0';
  }

  @override
  String activityOnThisPhoneSummary(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count записа, запазени само на този телефон',
      one: '1 запис, запазен само на този телефон',
    );
    return '$_temp0';
  }

  @override
  String get activityTranscribeAll => 'Транскрибирай всички';

  @override
  String homeRowCouldNotFinish(String title) {
    return 'Не можа да се завърши „$title“';
  }

  @override
  String get homeRowCouldNotFinishUntitled => 'Не можа да се завърши разговор';

  @override
  String get homeRecordingCouldNotSend => 'Не можа да се изпрати запис';

  @override
  String get cancelCheckMyOmi => 'Провери моя Omi';

  @override
  String get firstMemoryKeepTalking => 'Продължавайте да говорите…';

  @override
  String get firstMemoryGotYourVoice => 'Разпознахме гласа ви';

  @override
  String paywallTrialPerMonth(String price) {
    return '$price/мес.';
  }

  @override
  String paywallTrialSavePercent(int percent) {
    return 'Спестете $percent%';
  }

  @override
  String get deviceOnboardingEndConversationSaved => 'Запазено. Започна нов разговор.';

  @override
  String get deviceOnboardingDoubleTapMute => 'Заглушаване / Включване';

  @override
  String get pairingWakeStepPress => 'Натиснете бутона, докато Omi вибрира.';

  @override
  String get pairingWakeStepLight =>
      'Потърсете червена светлина — може да свети постоянно или да мига. Червената светлина означава, че устройството е включено и готово за сдвояване. Свети ли вече в червено? Готови сте.';

  @override
  String get pairingWakeStepClose => 'Дръжте го до телефона си, след което докоснете „Продължи“.';

  @override
  String get pairingChooseDifferentDevice => 'Изберете друго устройство';

  @override
  String get pairingStillConnecting =>
      'Все още се свързва… Проверете дали светлината му свети в червено и дали е точно до телефона ви.';

  @override
  String get pairingSwitchingDevice => 'Прекратяване на тази връзка…';

  @override
  String get pairingHelpTitle => 'Помощ при сдвояване';

  @override
  String get pairingHelpLightTitle => 'Какво означава светлината';

  @override
  String get pairingHelpLightRed => 'Червено: включен и готов за сдвояване';

  @override
  String get pairingHelpLightBlinking => 'Мигащо червено: включен и изчаква телефонът ви да настрои часовника му';

  @override
  String get pairingHelpLightBlue => 'Синьо: свързан с телефона ви';

  @override
  String get pairingHelpLightOff =>
      'Няма светлина: изключен е или батерията е изтощена. Заредете го за няколко минути.';

  @override
  String get pairingHelpPowerTitle => 'Включване и изключване';

  @override
  String get pairingHelpTurnOn => 'Включване: натиснете бутона, докато Omi вибрира.';

  @override
  String get pairingHelpTurnOff => 'Изключване: задръжте бутона за 3 секунди.';

  @override
  String get pairingHelpWaitAfterOff =>
      'Току-що го изключихте? Изчакайте няколко секунди, преди да го включите отново.';

  @override
  String get pairingHelpStillTitle => 'Все още не се свързва?';

  @override
  String get pairingHelpKeepClose => 'Дръжте Omi точно до телефона си и включете Bluetooth.';

  @override
  String get pairingHelpRestart => 'Изключете и включете Omi отново, след което опитайте пак.';

  @override
  String get pairingHelpOtherDevices => 'Използвате друго устройство? Вижте всички поддържани устройства';

  @override
  String get connectClaudeTitle => 'Свързване с Claude';

  @override
  String get connectClaudeStepCopy => 'Копираме връзката към сървъра на Omi';

  @override
  String get connectClaudeStepAdd => 'Поставете я в персонализиран конектор';

  @override
  String get connectClaudeStepApprove => 'Докоснете „Добавяне“, после „Свързване“ и влезте в Omi';

  @override
  String get connectClaudeStepRoutine => 'Наречете го Omi и поставете това, което копирахме';

  @override
  String get connectClaudeStepApi => 'Докоснете API, после „Създаване“';

  @override
  String get connectClaudeStepToken => 'Копирайте токена, върнете се и го поставете';

  @override
  String get connectClaudePasteEmpty => 'Няма какво да се постави. Първо го копирайте в Claude.';

  @override
  String get connectClaudeTokenMissing => 'Това не е токенът. Копирайте го в Claude и го поставете тук.';

  @override
  String get connectClaudeRejected => 'Claude не прие този токен. Създайте нов в Claude и го поставете.';

  @override
  String get connectClaudeStepLink => 'Докоснете „Готово“, копирайте връзката на API, върнете се и я поставете';

  @override
  String get connectClaudeLinkMissing => 'Това не е връзката на API. Копирайте я в Claude и я поставете тук.';

  @override
  String get connectClaudeOpen => 'Копирай връзката и отвори Claude';

  @override
  String get disconnectClaude => 'Прекъсване на връзката с Claude';

  @override
  String get disconnectClaudeQuestion => 'Прекъсване на връзката с Claude?';

  @override
  String get disconnectClaudeMessage =>
      'Claude вече няма да може да чете спомените, разговорите или задачите ви в Omi.';

  @override
  String connectClaudeClientIdHint(String clientId) {
    return 'Ако Claude поиска OAuth Client ID, въведете $clientId и оставете тайната на клиента празна.';
  }

  @override
  String get connectAiPromptGearHint => 'Свържете ChatGPT, Claude или своите агенти по всяко време от Настройки.';

  @override
  String get recapNotifyTitle => 'Дневното ви обобщение е готово';

  @override
  String get recapNotifyBody =>
      'Omi обобщава деня ви: най-важното, решенията и задачите. Включете известията, за да получавате всяко обобщение веднага щом е готово.';

  @override
  String get recapNotifyAllow => 'Включване на известията';

  @override
  String get livePreviewLiveTextReason => 'Вижте как думите ви се появяват, докато говорите.';

  @override
  String paywallTrialFirstChargeOn(String date) {
    return 'Ако започнете днес, първо плащане около $date';
  }

  @override
  String get storageDeleteFromPhone => 'Изтриване от този телефон';

  @override
  String get storageDeleteFromOmi => 'Изтриване от вашия Omi';

  @override
  String storageDeletePhoneTitle(String duration) {
    return 'Изтриване на $duration от този телефон?';
  }

  @override
  String storageDeleteOmiTitle(String duration) {
    return 'Изтриване на $duration от вашия Omi?';
  }

  @override
  String get pairingYourDevices => 'Вашите устройства';

  @override
  String get pairingYourDevicesHint => 'Докоснете устройството, което искате да свържете.';

  @override
  String get pairingDeviceNearby => 'Наблизо';

  @override
  String get pairingDeviceNotNearby => 'Не е наблизо';

  @override
  String get pairingDeviceChecking => 'Проверка…';

  @override
  String get pairingDeviceCurrent => 'Текущо устройство';

  @override
  String get pairingDeviceCouldNotConnect => 'Неуспешно свързване';

  @override
  String get pairingDeviceOptions => 'Опции на устройството';

  @override
  String get pairingRemoveDevice => 'Премахни от Omi';

  @override
  String get pairingRemoveDeviceFailed =>
      'Устройството не можа да бъде премахнато. Опитайте отново или го премахнете от Настройки > Omi > Аксесоари.';

  @override
  String get pairingPairNewDevice => 'Сдвоете ново устройство';

  @override
  String get pairingNewDeviceHint =>
      'Вече сте го свързвали? Изберете го по-горе. За ново устройство го включете и го задръжте близо до телефона.';

  @override
  String get voiceSetupTitle => 'Научете Omi да разпознава гласове';

  @override
  String voiceSetupProgress(int done, int total) {
    return 'Готово: $done/$total';
  }

  @override
  String get voiceSetupReadyTitle => 'Разпознаването на глас е включено';

  @override
  String voiceSetupReadyCount(int count, int total) {
    return 'Гласове, разпознавани от Omi: $count/$total';
  }

  @override
  String get voiceSetupOwnVoice => 'Вашият глас';

  @override
  String get voiceSetupOwnVoiceDone => 'Omi познава гласа ви';

  @override
  String get voiceSetupOwnVoiceTodo => 'За да не ви обърква Omi с някой друг';

  @override
  String get voiceSetupCloudAudio => 'Аудио в облака';

  @override
  String get voiceSetupCloudAudioDone => 'Записите се запазват, за да може Omi да се учи от тях';

  @override
  String get voiceSetupCloudAudioTodo => 'Omi научава всеки глас от запазените записи';

  @override
  String get voiceSetupRemember => 'Запомняйте гласовете на хората, които назовавате';

  @override
  String get voiceSetupRememberDone => 'Omi запазва кратка мостра от гласа на всеки човек, когото назовете';

  @override
  String get voiceSetupRememberTodo => 'Omi запазва кратка мостра, когато назовете някого';

  @override
  String get voiceSetupTurnOn => 'Включване';

  @override
  String get voiceSetupTeach => 'Научете Omi';

  @override
  String voiceBlockerRememberDetail(String name) {
    return 'Включете го, за да може Omi да разпознае $name следващия път.';
  }

  @override
  String get voiceBlockerCloudTitle => 'Аудиото в облака е изключено';

  @override
  String voiceBlockerCloudDetail(String name) {
    return 'Omi научава гласове от запазени записи. Включете аудиото в облака, за да може да разпознае $name.';
  }

  @override
  String get voiceNotSaved => 'Гласът не е запазен';

  @override
  String get personVoiceSection => 'Глас';

  @override
  String personVoiceRecognized(String name) {
    return 'Omi разпознава гласа на $name';
  }

  @override
  String personVoiceLearning(String name) {
    return 'Omi научава гласа на $name…';
  }

  @override
  String get personVoiceNoSample => 'Все още няма мостра на гласа';

  @override
  String personVoiceNoSampleDetail(String name) {
    return 'Обозначете $name в разговор и Omi ще запази кратка мостра от гласа на $name.';
  }

  @override
  String personVoiceNeedsSeconds(int seconds, String name) {
    return 'Още около $seconds s ясна реч от $name ще са достатъчни.';
  }

  @override
  String confidenceNextVoiceSetup(String name) {
    return 'На Omi му трябва и мостра на гласа на $name. Първо завършете настройката на гласа в „Хора“.';
  }

  @override
  String confidenceNextVoiceLabel(String name) {
    return 'На Omi му трябва и мостра на гласа на $name. Обозначете го в разговор.';
  }

  @override
  String peopleDeletePartial(int deleted, int total) {
    return 'Неуспешно изтриване на всички: изтрити са $deleted/$total. Опитайте отново за останалите.';
  }

  @override
  String get voiceProfileEndToTeach =>
      'Omi записва разговор в момента. Завършете го и Omi ще го запази както обикновено, а после ще слуша за гласа ви.';

  @override
  String get voiceProfileEndAndTeach => 'Завършване на разговора и обучение';

  @override
  String get voiceProfileOmiPaused => 'Вашият Omi е на пауза. Възобновете записа, за да научите Omi на гласа си.';

  @override
  String get voiceProfileCouldNotResume => 'Записът не можа да бъде възобновен. Опитайте отново.';

  @override
  String get voiceProfileCouldNotEnd => 'Разговорът не можа да бъде приключен. Опитайте отново.';

  @override
  String get voiceSetupReadyEmpty => 'Назовете човек в разговор и Omi ще научи гласа';

  @override
  String get storageOnThisPhone => 'На този телефон';

  @override
  String get storageOnYourOmi => 'На вашия Omi';

  @override
  String storageOnPhoneAndOmi(String phone, String device) {
    return 'На този телефон $phone · На вашия Omi $device';
  }

  @override
  String storageDeletePendingTitle(String duration) {
    return 'Изтриване на $duration аудио?';
  }

  @override
  String phoneKeptAudioTitle(String duration) {
    return '$duration на телефона ви';
  }

  @override
  String get phoneKeptAudioSubtitle =>
      'Omi запази това на телефона ви. Телефонът ви прави транскрипция безплатно, докато се зарежда.';

  @override
  String get phoneKeptAudioTranscribing => 'Транскрибиране на този телефон…';

  @override
  String get phoneKeptAudioSettingUp => 'Подготовка на транскрибирането на телефона';

  @override
  String get phoneKeptAudioWaitingForWifi => 'Свържете се с Wi-Fi, за да настроите транскрибиране на телефона';

  @override
  String get phoneKeptAudioUnsupported =>
      'Този телефон не може да прави транскрипция на устройството. Надградете до Omi Pro за транскрипция в облака.';

  @override
  String get processOnPhoneNow => 'Транскрибирай на този телефон';

  @override
  String get useThisMonthsMinutes => 'Използвай минутите за този месец';

  @override
  String get phoneKeptUploadStarted => 'Качване с минутите за този месец';

  @override
  String cloudHeldAudioTitle(String duration) {
    return '$duration в изчакване';
  }

  @override
  String get heldAudioWaitingTitle => 'Изчаква обработка';

  @override
  String get heldAudioWaitingStatus => 'Изчаква обработка';

  @override
  String get heldAudioKeptNotice => 'Запазено на телефона ви. Сървърите ни го пазят 60 дни.';

  @override
  String get heldAudioUpgradeToProcess => 'Надградете, за да се обработи сега';

  @override
  String get cloudHeldAudioBody =>
      'Обработката сега използва минутите за този месец, като започва с най-новите записи.';

  @override
  String get cloudHeldAudioProcessing => 'Обработва се';

  @override
  String heldProcessStarted(String duration) {
    return 'Обработват се $duration';
  }

  @override
  String heldProcessPartial(String processed, String left) {
    return 'Обработват се $processed. Минутите за този месец не стигнаха за $left.';
  }

  @override
  String get heldProcessNoMinutes => 'Няма останали минути за този месец';

  @override
  String get heldProcessNothingWaiting => 'Няма нищо в изчакване за обработка';

  @override
  String get onDeviceChargingOnly => 'Изтегляй само при зареждане';

  @override
  String get onDeviceModelChoice => 'Модел';

  @override
  String get onDeviceModelChoiceBody =>
      'Всеки модел поддържа различни езици. Изтегля се само моделът, който използвате.';

  @override
  String get onDeviceModelAuto => 'Автоматично';

  @override
  String onDeviceModelAutoValue(String model) {
    return 'Автоматично ($model)';
  }

  @override
  String onDeviceModelAutoBody(String model) {
    return 'Избира модел според езика на транскрипцията ви. За вас се използва $model.';
  }

  @override
  String get onDeviceModelParakeetBody =>
      '25 европейски езика, включително английски, испански, френски, немски, италиански, португалски, полски, нидерландски, руски и украински.';

  @override
  String get onDeviceModelSenseVoiceBody => 'Китайски, кантонски, японски, корейски и английски.';

  @override
  String get onDeviceModelWhisperSmallBody =>
      'Почти 100 езика. Използвайте го, ако другите модели не поддържат вашия език.';

  @override
  String get onDeviceModelWhisperBaseBody => 'Почти 100 езика. По-малък и по-бърз, но с по-ниска точност.';

  @override
  String get onDeviceModelLowMemory =>
      'Този телефон има по-малко от 6 GB памет, затова използва Whisper base вместо по-големите модели.';

  @override
  String get onDeviceModelSwitchTitle => 'Да смените ли модела за разпознаване на реч?';

  @override
  String onDeviceModelSwitchMessage(String model, String size) {
    return 'Текущият модел ще бъде изтрит от този телефон и ще се изтегли $model ($size).';
  }

  @override
  String get onDeviceModelSwitch => 'Смяна';

  @override
  String get firmwareBatteryNeedsCharger =>
      'Поставете Omi на зарядното устройство за актуализация. Показанието на батерията може да е остаряло.';

  @override
  String get pairingDeviceStillConnecting => 'Все още се свързва · дръжте го до телефона ви';

  @override
  String get pairingDeviceTapToRetry => 'Докоснете, за да опитате отново';

  @override
  String get pairingStopConnecting => 'Спрете свързването';

  @override
  String pairingNotNearbyCount(int count) {
    return 'Извън обхват ($count)';
  }

  @override
  String get recapRecordedTitle => 'Записано';

  @override
  String get recapRecordedExplainer => 'Реч, записана в разговорите от това обобщение.';

  @override
  String get recapScreenTimeTitle => 'Екранно време';

  @override
  String get recapScreenTimeExplainer => 'От Omi за Mac. Почивки над 5 минути не се броят.';

  @override
  String get recapNoMemories => 'Няма нови спомени в това обобщение.';

  @override
  String get recapNoTasks => 'Няма нови задачи в това обобщение.';

  @override
  String get newOwnerOfferTitle => 'Преди да си тръгнете';

  @override
  String get newOwnerOfferSubtitle => 'Вземете първата си година Omi Pro на еднократна цена за нови собственици.';

  @override
  String get newOwnerOfferPeriod => 'за първата година';

  @override
  String newOwnerOfferThen(String regular) {
    return 'След това $regular/година. Отказ по всяко време.';
  }

  @override
  String newOwnerOfferEnds(String date) {
    return 'Офертата изтича на $date';
  }

  @override
  String get newOwnerOfferCta => 'Вземете офертата';

  @override
  String newOwnerOfferFinePrint(String price, String regular) {
    return 'Днес се таксуват $price. Абонаментът се подновява на $regular/година, освен ако не се откажете от „Настройки > План и използване“.';
  }

  @override
  String newOwnerOfferRowMinutesMeta(String price, String date) {
    return 'Първата година Pro за $price до $date';
  }

  @override
  String get newOwnerOfferLastDayTitle => 'Последен ден на цената за нови собственици';

  @override
  String newOwnerOfferLastDayMeta(String price, String date) {
    return 'Цената $price за първата година Pro изтича на $date';
  }

  @override
  String get connectAgentAdd => 'Добавяне на агент';

  @override
  String get connectAgentAddTitle => 'Добавяне на агент';

  @override
  String get connectAgentAddHint => 'Claude Code, Codex, мой асистент…';

  @override
  String get connectAgentAddNameEmpty => 'Въведете име за агента.';

  @override
  String connectAgentAddNameTooLong(int max) {
    return 'Използвайте $max знака или по-малко.';
  }

  @override
  String get connectAgentAddNameReserved => 'Използвайте име без „(Omi app)“.';

  @override
  String connectAgentAddNameTaken(String name) {
    return 'Вече сте свързали агент на име $name. Отворете го от списъка вместо това.';
  }

  @override
  String get connectAgentKeyCopiedNote =>
      'Ключът е копиран. Поставете го само в трезора с тайни на вашия агент, след което изчистете клипборда.';

  @override
  String get connectAgentCopyKeyQuestion => 'Копиране на самия ключ?';

  @override
  String connectAgentCopyKeyMessage(String name) {
    return 'Всеки, който има този ключ, може да чете спомените и разговорите ви в Omi, докато не го отзовете. Поставете го само в трезора с тайни на $name, никога в чат.';
  }

  @override
  String get connectAgentCopyKey => 'Копирай ключа';

  @override
  String get connectAgentKeyWhat => 'Ключ';

  @override
  String disconnectAgentQuestion(String name) {
    return 'Прекъсване на връзката с $name?';
  }

  @override
  String get connectMuseStepPrompt => 'Поставете подсказката в Muse';

  @override
  String get connectMuseStepClientId => 'Въведете клиентския ID на Omi';

  @override
  String get connectMuseStepApprove => 'Отворете връзката и влезте в Omi';

  @override
  String get connectMuseCopyClientId => 'Копирай клиентския ID';

  @override
  String get connectMuseClientIdWhat => 'Клиентски ID';

  @override
  String get homeAgentCardTitle => 'Свържете AI инструментите, които вече използвате, към Omi';

  @override
  String get onboardingAiToolsTitle => 'Кой ИИ използвате?';

  @override
  String get onboardingAiToolsOther => 'Друго';

  @override
  String get moreAgents => 'Още агенти';

  @override
  String get moreApps => 'Още приложения';

  @override
  String get connectAgentAgents => 'Агенти';

  @override
  String get connectAgentWaitingToConnect => 'В очакване на свързване';

  @override
  String get connectAgentLinkOnce => 'Линкът работи само веднъж и изтича след 1 час.';

  @override
  String get connectAgentNewLinkShort => 'Нов линк';

  @override
  String get onboardingAiToolsNone => 'Не използвам AI инструменти';

  @override
  String get onboardingAiToolsPick => 'Изберете един, за да го свържете с Omi.';

  @override
  String get deviceLinkNotConnected => 'Няма връзка';

  @override
  String deviceLinkNotConnectedSince(String time) {
    return 'Няма връзка от $time';
  }

  @override
  String deviceLinkNotNearby(String device) {
    return '$device не е наблизо';
  }

  @override
  String get deviceLinkNotNearbyHint => 'Доближете устройството или проверете дали е заредено';

  @override
  String get yourDaysTitle => 'Вашите дни';

  @override
  String get yourDaysPreviousWeek => 'Предходна седмица';

  @override
  String get yourDaysNextWeek => 'Следваща седмица';

  @override
  String get yourDaysPreviousMonth => 'Предходен месец';

  @override
  String get yourDaysNextMonth => 'Следващ месец';

  @override
  String get yourDaysLoadFailed => 'Вашите дни не можаха да се заредят';

  @override
  String get yourDaysCountsPartial => 'В тези бройки може да липсват някои разговори';

  @override
  String get yourDaysAskAboutWeek => 'Запитайте за тази седмица';

  @override
  String get yourDaysTodaySoFar => 'Днес до момента';

  @override
  String yourDaysRecapTonight(String time) {
    return 'обобщение тази вечер в $time';
  }

  @override
  String get yourDaysNoRecapYet => 'Все още няма обобщение';

  @override
  String get yourDaysWriteRecap => 'Напишете обобщение';

  @override
  String get yourDaysWriting => 'Пише се…';

  @override
  String get yourDaysNothingRecorded => 'Нищо не е записано';

  @override
  String get yourDaysLight => 'Малко';

  @override
  String get yourDaysBusy => 'Много';

  @override
  String yourDaysDayCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count дни',
      one: '1 ден',
    );
    return '$_temp0';
  }

  @override
  String get yourDaysSummarize => 'Обобщете тези дни';

  @override
  String get yourDaysAsk => 'Запитайте за тях';

  @override
  String get yourDaysSeeConversations => 'Вижте разговорите';

  @override
  String yourDaysSummarizePrompt(String range) {
    return 'Обобщи дните ми ($range): какво се случи, какво реших и какво още остава отворено.';
  }

  @override
  String get activityLogTitle => 'Дневник на активността';

  @override
  String get activityLogChangesTitle => 'Промени от Omi';

  @override
  String get activityLogHistoryTitle => 'История на обработката';

  @override
  String get activityLogHistoryEmpty => 'Няма какво да се покаже';

  @override
  String get activityLogAllChanges => 'Всички промени';

  @override
  String activityLogTidiedPeople(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Подреди $count човека',
      one: 'Подреди 1 човек',
    );
    return '$_temp0';
  }

  @override
  String activityLogChangedMemories(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Актуализира $count спомена',
      one: 'Актуализира 1 спомен',
    );
    return '$_temp0';
  }

  @override
  String activityLogChangedTasks(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Актуализира $count задачи',
      one: 'Актуализира 1 задача',
    );
    return '$_temp0';
  }

  @override
  String activityLogFixedTerms(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Поправи $count правописа',
      one: 'Поправи 1 правопис',
    );
    return '$_temp0';
  }

  @override
  String activityLogChangedConversations(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Актуализира $count разговора',
      one: 'Актуализира 1 разговор',
    );
    return '$_temp0';
  }

  @override
  String activityLogMadeChanges(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Направи $count промени',
      one: 'Направи 1 промяна',
    );
    return '$_temp0';
  }

  @override
  String dayPageRecordingAt(String time) {
    return 'Запис · $time';
  }

  @override
  String dayPageDreamPeople(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Dream подреди $count човека',
      one: 'Dream подреди 1 човек',
    );
    return '$_temp0';
  }

  @override
  String dayPageDreamChanges(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Dream направи $count промени',
      one: 'Dream направи 1 промяна',
    );
    return '$_temp0';
  }

  @override
  String phoneOnlyCardTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count записа само на този телефон',
      one: '1 запис само на този телефон',
    );
    return '$_temp0';
  }

  @override
  String phoneOnlySendBefore(String date) {
    return 'Изпратете преди $date';
  }

  @override
  String get phoneOnlyTapToTryAgain => 'Докоснете, за да опитате отново';

  @override
  String get phoneOnlyRecordingPaused => 'Записът е на пауза';

  @override
  String get phoneOnlySheetTitle => 'Само на този телефон';

  @override
  String get phoneOnlySheetBody => 'Omi може да транскрибира аудио до 60 дни след записа.';

  @override
  String phoneOnlyDaysLeft(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Остават $count дни',
      one: 'Остава 1 ден',
      zero: 'Последен ден',
    );
    return '$_temp0';
  }

  @override
  String get phoneOnlyTranscribeAll => 'Транскрибирайте всички';

  @override
  String get phoneOnlyTranscribeBoth => 'Транскрибирайте и двата';

  @override
  String get phoneOnlyRemindLater => 'Напомнете ми след 3 дни';

  @override
  String get phoneOnlySaveAudio => 'Запази аудио';

  @override
  String get phoneOnlySaveAll => 'Запази всички';

  @override
  String get phoneOnlySaveFailed => 'Неуспешно запазване на аудио.';

  @override
  String get phoneOnlyTooOld => 'Твърде старо за транскрибиране';

  @override
  String get yourDaysAskWeekDraft => 'Обобщи тази седмица';

  @override
  String get yourDaysAskDaysDraft => 'Обобщи тези дни';

  @override
  String activityLogMoreChanges(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '+още $count',
      one: '+още 1',
    );
    return '$_temp0';
  }

  @override
  String get connectAgentIntroTitle => 'Свържете Omi с вашите AI агенти';

  @override
  String get onboardingAiToolsMemoryTitle => 'Дайте памет на своя ИИ';

  @override
  String get onboardingAgentExample1 => 'Прия поиска фактурата за Халворсен до четвъртък. Да я подготвя ли?';

  @override
  String get onboardingAgentExample2 => 'Маркус иска разговор за цените във вторник в 10 ч. Да пратя ли покана?';

  @override
  String get onboardingAgentExample3 =>
      'Дана: подновяването зависи от поправката в началните стъпки. Да напиша ли отговор?';

  @override
  String get onboardingAgentExample4 => 'Лена каза, че срещата на екипа се мести в Ашвил. Да сменя ли резервацията?';

  @override
  String get onboardingAgentExample5 => 'Джун иска въпросника за сигурност преди разговора с Acme. Да го започна ли?';

  @override
  String get onboardingAgentExample6 => 'Инес: съветът иска данни за отлива, не приходи. Да преработя ли справката?';

  @override
  String get onboardingAgentExample7 => 'Том премести личната ви среща за сряда и поиска чернова на плана преди нея.';

  @override
  String get onboardingAgentExample8 => 'Кенджи иска петима за интервю до 14-и. Да съкратя ли списъка?';

  @override
  String get onboardingAgentExample9 => 'Обещахте на Бен цена за пилота след разговора. Да подготвя ли отговор?';

  @override
  String get onboardingAgentExample10 => 'Екипът на Роза иска писмен план за миграцията преди прегледа в понеделник.';

  @override
  String get onboardingAgentExample11 => 'Миа има рожден ден в събота и спомена синьо яке. Да го потърся ли?';

  @override
  String get onboardingAgentExample12 => 'Баба ви става на 90 през юни. Да ви напомня ли да ѝ звъннете същата седмица?';

  @override
  String get onboardingAgentExample13 => 'Джона иска комплект с червен робот за рождения си ден. Да потърся ли?';

  @override
  String get onboardingAgentExample14 => 'Рециталът на Кейко е в четвъртък в 18 ч. Да преместя ли разговора ви?';

  @override
  String get onboardingAgentExample15 => 'Сестрата на Рави идва в петък. Искате ли идеи за вечеря за четирима?';

  @override
  String get onboardingAgentExample16 => 'Годишнината ви е на 14-и. Казахте, че Марен иска грамофон.';

  @override
  String get onboardingAgentExample17 => 'Хана поиска рецептата ви за квас. Да ѝ я изпратя ли?';

  @override
  String get onboardingAgentExample18 => 'Майка ви става на 60 през април. Да започна ли план за пътуване до Киото?';

  @override
  String get onboardingAgentExample19 => 'Обещахте на Нур снимките от Байрама. Да ги споделя ли сега?';

  @override
  String get onboardingAgentExample20 =>
      'Дев каца в петък в 9:40. Обещахте да го вземете. Да го добавя ли в календара?';

  @override
  String get onboardingAgentExample21 => 'Водопроводчикът идва във вторник от 8 до 12 ч. Да запазя ли сутринта?';

  @override
  String get onboardingAgentExample22 =>
      'Механикът каза: ремонт на спирачките до март за 640 долара. Да ви напомня ли?';

  @override
  String get onboardingAgentExample23 => 'Г-жа Окафор: формулярът за екскурзията е до понеделник. Да ви напомня ли?';

  @override
  String get onboardingAgentExample24 =>
      'Хазяинът вдига наема на 1850 долара от 1 февруари. Да проверя ли кога е уведомил?';

  @override
  String get onboardingAgentExample25 => 'Казахте, че нямате яйца и овесено мляко. Да ги добавя ли в списъка?';

  @override
  String get onboardingAgentExample26 =>
      'Служителят каза, че паспортът ви изтича през май. Да започна ли подновяването?';

  @override
  String get onboardingAgentExample27 => 'Пианото вече е в четвъртък в 16:15. Да променя ли кога да вземате Мая?';

  @override
  String get onboardingAgentExample28 => 'Ветеринарят каза: ваксина за Бисквит на 3 март. Да запиша ли час?';

  @override
  String get onboardingAgentExample29 => 'Службата за разрешителни затваря в 16 ч. в петък. Да отидете в четвъртък?';

  @override
  String get onboardingAgentExample30 => 'Счетоводителят иска касовите бележки до 31 януари. Да направя ли папка?';

  @override
  String get onboardingAgentExample31 => 'Искате да учите португалски. Да отделим ли по 10 минути на ден?';

  @override
  String get onboardingAgentExample32 => 'Казахте, че раменът на Пето авеню е най-добрият в града. Запазих мястото.';

  @override
  String get onboardingAgentExample33 => 'Споменахте маратона три пъти тази седмица. Искате ли план за тренировки?';

  @override
  String get onboardingAgentExample34 => 'Трима препоръчаха една и съща книга за Киото. Добавих я за четене.';

  @override
  String get onboardingAgentExample35 =>
      'Казахте, че ще върнете обаждането на баща си. Да запазя ли 20 минути в неделя?';

  @override
  String get onboardingAgentExample36 => 'Запазих идеята ви от разходката към вкъщи: минибиблиотека във фоайето.';

  @override
  String get onboardingAgentExample37 => 'Искате да питате Мая за работата в четвъртък. Да подготвя ли бележки?';

  @override
  String get onboardingAgentExample38 => 'Обобщих лекцията: три основни идеи и вашият въпрос. Да ви го покажа ли?';

  @override
  String get onboardingAgentExample39 => 'На вечеря казахте, че Лисабон е бил през 2019 г., не 2018 г. Да проверя ли?';

  @override
  String get onboardingAgentExample40 => 'На разходката обещахте на Джен рецептата. Да я изпратя ли сега?';

  @override
  String get onboardingAgentExample41 => 'Дъщеря ви пита три пъти за Луната. Да подготвя ли прост отговор за нея?';

  @override
  String get onboardingAgentExample42 => 'Нарекохте майстора „човека с буса“. Искате ли номера му?';

  @override
  String get onboardingAgentExample43 => 'В коридора казахте „Да обсъдим пак бюджета в четвъртък“. Да го запиша ли?';

  @override
  String get onboardingAgentExample44 => 'Щяхте да бягате 5 км в събота. Още ли сте навити? Да ви напомня ли в 6:30?';

  @override
  String get onboardingAgentExample45 => 'Казахте на Ана, че Берлин отпада. Да отменя ли резервацията за хотела?';

  @override
  String get onboardingAgentExample46 =>
      'Казахте, че тайландският ресторант затваря в 22 ч. Сега е 21:40. Да звънна ли?';

  @override
  String get onboardingAgentExample47 => 'Казахте, че босилекът вехне. Да ви напомня ли да го полеете?';

  @override
  String get homeListeningHintMessage =>
      'Говорете както обикновено. Резюмето се появява няколко минути след като приключите.';

  @override
  String get homeSampleConversationTitle => 'Първият ви ден с Omi';

  @override
  String get homeSampleConversationLabel => 'Пример';

  @override
  String get homeSampleConversationSummary =>
      'Зъболекарският кабинет трябва да премести почистването ви от четвъртък. Предложиха петък в 10 и ще го запазят, ако се обадите до сряда.';

  @override
  String get homeSampleConversationTask => 'Обадете се в зъболекарския кабинет до сряда, за да потвърдите петък в 10';

  @override
  String get homeSampleConversationLine1 =>
      'Здравейте, от зъболекарския кабинет сме. Трябва да преместим почистването ви в четвъртък.';

  @override
  String get homeSampleConversationLine2 => 'Петък може да ми е удобно. Ще проверя и ще ви се обадя.';

  @override
  String get homeSampleConversationLine3 => 'Добре. Петък в 10 е свободно. Обадете се до сряда и ще го запазим.';

  @override
  String phoneOnlySavePreparing(int done, int total) {
    final intl.NumberFormat doneNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String doneString = doneNumberFormat.format(done);
    final intl.NumberFormat totalNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String totalString = totalNumberFormat.format(total);

    return 'Подготовка $doneString от $totalString';
  }

  @override
  String phoneOnlySavePartial(int saved, int total, int failed) {
    final intl.NumberFormat savedNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String savedString = savedNumberFormat.format(saved);
    final intl.NumberFormat totalNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String totalString = totalNumberFormat.format(total);
    final intl.NumberFormat failedNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String failedString = failedNumberFormat.format(failed);

    return 'Запазени: $savedString от $totalString файла. Не можаха да бъдат прочетени: $failedString.';
  }

  @override
  String phoneOnlySaveNoSpace(int gigabytes) {
    final intl.NumberFormat gigabytesNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String gigabytesString = gigabytesNumberFormat.format(gigabytes);

    return 'Няма достатъчно свободно място. За запазване на този звук са нужни около $gigabytesString ГБ.';
  }

  @override
  String phoneOnlySaveUnmatchedTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count записа не могат да бъдат свързани с профила ви',
      one: '1 запис не може да бъде свързан с профила ви',
    );
    return '$_temp0';
  }

  @override
  String phoneOnlySaveUnmatchedMessage(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Може да са от друг профил, използван на този телефон.',
      one: 'Може да е от друг профил, използван на този телефон.',
    );
    return '$_temp0';
  }

  @override
  String get phoneOnlyDownloadAll => 'Изтегли всички';

  @override
  String get captureCheckSttKey => 'Проверка на API ключа';

  @override
  String get captureSttAudioRefused => 'Част от аудиото не е транскрибирана';

  @override
  String get capturePhoneWarm => 'Телефонът е топъл, пауза';

  @override
  String cancelOfferMoreDaysBody(int days, String date) {
    return 'Вземете още $days дни безплатно. Пробният ви период вече е до $date.';
  }

  @override
  String cancelOfferMoreDaysAccept(int days) {
    return 'Вземете още $days дни безплатно';
  }

  @override
  String cancelOfferMoreDaysApplied(String date) {
    return 'Готово. Безплатният ви пробен период вече е до $date.';
  }

  @override
  String cancelOfferPerMonthFirstYear(String price) {
    return '$price/мес. за първата година';
  }

  @override
  String cancelOfferPerMonthNextYear(String price) {
    return '$price/мес. за следващата година';
  }

  @override
  String cancelOfferBilledYearly(String amount, String date, String renewal) {
    return 'Годишно плащане: $amount на $date, след това $renewal на година. Днес не се таксува нищо.';
  }

  @override
  String cancelOfferSwitchToYearly(String amount, String date, String renewal) {
    return 'Планът ви преминава на годишно плащане. Годишно плащане: $amount на $date, след това $renewal на година. Днес не се таксува нищо.';
  }

  @override
  String cancelOfferStayPerMonth(String price) {
    return 'Останете за $price/мес.';
  }

  @override
  String cancelOfferBilledApplied(String amount, String date) {
    return 'Готово. Ще бъдете таксувани $amount на $date.';
  }

  @override
  String cancelOfferConfirmTitle(String amount, String date) {
    return '$amount се таксуват на $date';
  }

  @override
  String cancelOfferConfirmBody(String price, String renewal) {
    return 'Това е $price/мес. за годината, след това $renewal на година. Днес не се таксува нищо.';
  }

  @override
  String cancelOfferConfirmSwitchBody(String price, String renewal) {
    return 'Планът ви преминава на годишно плащане. Това е $price/мес. за годината, след това $renewal на година. Днес не се таксува нищо.';
  }

  @override
  String get cancelOfferConfirmKeep => 'Запази плана ми';

  @override
  String get cancelTrialTitle30 => 'Вземете 30 дни безплатно';

  @override
  String get cancelTrialTitle45 => 'Вземете още 15 дни безплатно';

  @override
  String get cancelTrialSub30 => 'Седмицата минава бързо. Целият месец е от нас.';

  @override
  String get cancelTrialSub45 => 'Още не сте сигурни? Не бързайте, ние черпим.';

  @override
  String get cancelTrialBadge => 'Еднократна оферта';

  @override
  String get cancelTrialWas7 => '7 дни';

  @override
  String get cancelTrialWas30 => '30 дни';

  @override
  String get cancelTrialFree30 => '30 дни\nбезплатно';

  @override
  String get cancelTrialFree45 => '45 дни\nбезплатно';

  @override
  String get cancelTrialUnit => 'Omi Pro';

  @override
  String get cancelTrialToday => '\$0 днес';

  @override
  String get cancelTrialTodayBody => 'Всичко в Pro остава отключено.';

  @override
  String get cancelTrialReminder => 'Без изненади';

  @override
  String get cancelTrialReminderBody => 'Ще ви напомним 3 дни преди края.';

  @override
  String cancelTrialTermsYear(String date, String price) {
    return 'Безплатно до $date, след това $price на година. Отказ по всяко време преди това.';
  }

  @override
  String cancelTrialTermsMonth(String date, String price) {
    return 'Безплатно до $date, след това $price на месец. Отказ по всяко време преди това.';
  }

  @override
  String get cancelTrialAccept30 => 'Вземи 30 безплатни дни';

  @override
  String get cancelTrialAccept45 => 'Вземи още 15 безплатни дни';

  @override
  String cancelPaidTitleMonth(String price) {
    return 'Следващият месец за $price';
  }

  @override
  String get cancelPaidTitleYear => 'Поемаме половината от цената за следващата година';

  @override
  String get cancelPaidSubtitle => 'Останете с Omi Pro и запазете всичко, което ползвате.';

  @override
  String cancelPaidAcceptMonth(String price) {
    return 'Вземете месец за $price';
  }

  @override
  String get cancelPaidAcceptYear => 'Вземете 6 месеца безплатно';

  @override
  String get cancelPaidFreeYear => '6 месеца\nбезплатно';

  @override
  String get cancelPaidUnitYear => 'през следващата абонаментна година';

  @override
  String get cancelPaidUnitMonth => 'за цял месец с Omi Pro';

  @override
  String cancelPaidTodayYear(String date) {
    return 'Абонаментът ви е платен до $date.';
  }

  @override
  String cancelPaidTodayMonth(String price, String date) {
    return 'Месецът ви за $price започва на $date.';
  }

  @override
  String get cancelPaidFact => 'Всички функции остават достъпни';

  @override
  String get cancelPaidFactBody => 'Запазете всички предимства на Omi Pro.';

  @override
  String cancelPaidTermsMonth(String price, String date, String renewal, String renewalDate) {
    return '$price на $date, после $renewal на месец от $renewalDate. Можете да се откажете по всяко време.';
  }

  @override
  String cancelPaidTermsYear(String price, String date, String renewal, String renewalDate) {
    return '$price за годината на $date, после $renewal на година от $renewalDate. Можете да се откажете по всяко време.';
  }

  @override
  String get deviceCalendarTitle => 'Календар на устройството';

  @override
  String get deviceCalendarConnectBody => 'Синхронизирайте календарите от това устройство за бележки от срещи и чат.';

  @override
  String get deviceCalendarAccessOff => 'Достъпът до календара е изключен. Включете го в Настройки.';

  @override
  String get deviceCalendarNoCalendars => 'Няма календари на това устройство.';

  @override
  String get deviceCalendarOnThisDevice => 'На това устройство';

  @override
  String get deviceCalendarSynced => 'Календарът е синхронизиран';

  @override
  String get paywallTrialMonthlyNoTrial => 'Без безплатен пробен период';

  @override
  String paywallTrialChargedToday(String price) {
    return '$price, таксува се днес';
  }

  @override
  String get paywallPlanHeadline => 'Ето какво получавате с Omi Pro.';

  @override
  String get syncWaitingAutoRetry =>
      'Аудиото ви е запазено на този телефон. Omi ще продължи да опитва да го качи автоматично.';

  @override
  String get syncBackupChecking => 'Omi проверява дали сървърът е получил цялото аудио, записано на живо.';

  @override
  String syncDeleteWholeRecording(int count) {
    return 'Това ще изтрие всичките $count аудио файла в този запис.';
  }

  @override
  String syncPhonePending(String duration) {
    return '$duration на този телефон без потвърдена транскрипция';
  }

  @override
  String get syncReviewRecordings => 'Преглед на записите';

  @override
  String syncPhoneReviewBody(String duration) {
    return 'Искате ли да изпратите $duration записи от този телефон към Omi за транскрипция? Това използва минути в облака.';
  }

  @override
  String get syncSendToCloud => 'Изпрати в облака';

  @override
  String get syncKeepOnPhone => 'Запази на телефона';

  @override
  String get syncPhoneReviewFailed =>
      'Тези записи в момента не са налични за транскрипция в облака. Моля, опитайте отново по-късно.';

  @override
  String get checkingRecording => 'Проверка на записа…';

  @override
  String get noFailedRecordings => 'Няма неуспешни записи';

  @override
  String get reprocessShort => 'Преработи';

  @override
  String chatSourcesCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count източника',
      one: '1 източник',
    );
    return '$_temp0';
  }

  @override
  String get taskProjects => 'Проекти';

  @override
  String get taskProjectUnknown => 'Проектът е недостъпен';

  @override
  String get taskProjectNew => 'Нов проект';

  @override
  String get taskProjectRename => 'Преименувай проекта';

  @override
  String get taskProjectArchive => 'Архивирай проекта';

  @override
  String get taskProjectRestore => 'Възстанови проекта';

  @override
  String get taskProjectAnchor => 'Изберете задача без назначение, за да стартирате този проект.';

  @override
  String get taskProjectName => 'Име на проекта';

  @override
  String get taskProjectMove => 'Премести в проект';

  @override
  String get taskProjectError => 'Неуспешна актуализация на проекта. Опитайте отново.';

  @override
  String get taskProjectLoadError => 'Проектите не можаха да се заредят.';

  @override
  String get taskProjectPartial =>
      'Някои задачи не можаха да бъдат преместени. Проверете дали проектът и задачите споделят една и съща цел.';

  @override
  String get taskProjectArchived => 'Архивирано';

  @override
  String get taskProjectMismatch => 'Изберете отворен проект със същата цел.';

  @override
  String taskProjectAuto(String name) {
    return 'Добавено към $name';
  }

  @override
  String get taskProjectCreateFailed => 'Неуспешно създаване на нов проект. Възможно е задачата вече да има проект.';

  @override
  String get projectCreateAction => 'Създаване на проект';

  @override
  String get projectFirstTask => 'Първа задача';

  @override
  String get projectChooseTask => 'Изберете съществуваща задача';

  @override
  String get projectNoProjects => 'Все още няма проекти';

  @override
  String get projectEmptyHint => 'Групирайте свързаните задачи в проект, за да ги държите заедно.';

  @override
  String get projectAlreadyExists => 'Вече съществува проект с това име.';

  @override
  String get projectArchivedHint => 'Възстановете този проект, преди да добавите задачи.';

  @override
  String get projectSavedTaskRetry => 'Задачата е запазена. Опитайте отново, за да завършите създаването на проекта.';

  @override
  String get projectUseTask => 'Използвайте тази задача';

  @override
  String get projectChooseTitle => 'Избор на задача';

  @override
  String get projectCreatedFeedback => 'Проектът е създаден';

  @override
  String get taskProjectPickerTitle => 'Проект';

  @override
  String get syncDetailsWaitingToUpload => 'В очакване на качване';

  @override
  String get syncDetailsOnDeviceOnly => 'Само на устройството';

  @override
  String get dreamReportExplainer =>
      'Dream подрежда акаунта ви на заден план. Поправя печатни грешки и погрешно чути имена в разговорите ви, обединява дубликатите и превръща това, за което говорите, в спомени и предложени задачи.';

  @override
  String get dreamReportPassExplainer =>
      'Всяко изпълнение е един проход: една проверка на промените в акаунта ви от последния път. Всяка промяна на Dream може да бъде отменена в Последни промени.';

  @override
  String get googleTasksDueDateOnly =>
      'Задачите ви се синхронизират с акаунта ви в Google Tasks. Google Tasks запазва датата за изпълнение, но не и часа, затова собствените напомняния на Omi продължават да ви известяват в часа, който сте задали.';

  @override
  String get phoneRecordingsPickerTitle => 'Записи на устройството';

  @override
  String get phoneRecordingsPickerHint =>
      'Изберете записите за транскрибиране в облака. Нищо не се изпраща, докато не потвърдите.';

  @override
  String get phoneRecordingsSearch => 'Търсене по ден или час';

  @override
  String get phoneRecordingFromOmi => 'От Omi';

  @override
  String phoneRecordingsSelected(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Избрани са $count записа',
      one: 'Избран е 1 запис',
    );
    return '$_temp0';
  }

  @override
  String phoneRecordingsSendDuration(String duration) {
    return 'Изпращане на $duration в облака';
  }

  @override
  String phoneRecordingsSendTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Изпращане на $count записа в облака?',
      one: 'Изпращане на 1 запис в облака?',
    );
    return '$_temp0';
  }

  @override
  String get storageSavedBackupsTitle => 'Запазени резервни копия на разговори';

  @override
  String get storageSavedBackupsSubtitle =>
      'Разговорите ви вече са запазени. Изтриването на тези копия от телефона освобождава място, но кратките пропуски, които транскрипцията на устройството е пропуснала, не могат да бъдат възстановени.';

  @override
  String get storageDeleteBackups => 'Изтриване на резервните копия от този телефон';

  @override
  String storageDeleteBackupsTitle(String duration) {
    return 'Изтриване на $duration резервни копия на разговори?';
  }

  @override
  String get storageDeleteBackupsMessage =>
      'Запазените разговори остават. Кратките пропуски, които транскрипцията на устройството е пропуснала, не могат да бъдат възстановени от тези копия след това. Синхронизирането временно спира, докато се изтриват.';

  @override
  String storageDeleteAllBackupsNote(String duration) {
    return 'Също така изтрива $duration резервни копия на запазени разговори. Кратките пропуски, които транскрипцията на устройството е пропуснала, не могат да бъдат възстановени след това.';
  }

  @override
  String get diagnosticsHistoryUnavailable => 'Историята на връзката не е налична';

  @override
  String get beeAudioKeyTitle => 'Аудио ключ за Bee';

  @override
  String get beeAudioKeyIntro =>
      'Фърмуерът на Bee 0.6.1 и по-нов криптира аудиото. Omi го декриптира на този телефон с ключа на гривната ви. Гривна, която вече има ключ, не приема нов, затова Omi се нуждае от ключа, който тя вече използва. Изтеглете го с данните си за вход в Bee или го поставете, ако го имате. Ключът се изтегля само веднъж и след това се използва отново.';

  @override
  String get beeAudioKeyStoredNone => 'Няма запазен ключ за тази гривна';

  @override
  String get beeAudioKeyStoredToken => 'Запазено: пълен токен на ключа на Bee';

  @override
  String get beeAudioKeyStoredBareKey => 'Запазено: 16-байтов аудио ключ';

  @override
  String beeAudioKeyLastConnection(String status) {
    return 'Последна връзка: $status';
  }

  @override
  String get beeAudioKeyFetchTitle => 'Изтеглете ключа с вход в Bee';

  @override
  String get beeAudioKeyFetchBody =>
      'Omi изпраща същите заявки като приложението Bee. Поставете токена на сесията (заглавката x-bee-token от заявка на приложението Bee) и фразата за възстановяване или стойностите x-bee-proof и x-bee-secret от същата заявка. Те отиват само до сървърите на Bee и не се запазват. Пази се само изтегленият ключ, в защитеното хранилище на този телефон.';

  @override
  String get beeAudioKeyConnectFirst => 'Първо свържете гривната, за да може Omi да прочете ID на устройството ѝ.';

  @override
  String get beeAudioKeySessionTokenLabel => 'Токен на сесията (x-bee-token)';

  @override
  String get beeAudioKeyPassphraseLabel => 'Фраза за възстановяване';

  @override
  String get beeAudioKeyOrProofSecret => 'Или вместо фразата за възстановяване:';

  @override
  String get beeAudioKeyProofLabel => 'Доказателство (x-bee-proof)';

  @override
  String get beeAudioKeySecretLabel => 'Тайна (x-bee-secret)';

  @override
  String get beeAudioKeyFetchButton => 'Изтегли ключа';

  @override
  String get beeAudioKeyFetching => 'Изтегляне...';

  @override
  String get beeAudioKeyPasteTitle => 'Поставете ключ, който вече имате';

  @override
  String get beeAudioKeyPasteBody =>
      'Поставете 16-байтовия аудио ключ или пълния 108-байтов токен на ключа на Bee, като hex или base64. Може и цял кадър за инсталиране на ключ: началното 18 C0 се премахва автоматично.';

  @override
  String get beeAudioKeyPasteLabel => 'Ключ или токен на ключа';

  @override
  String get beeAudioKeyInvalid =>
      'Очаква се 16-байтов ключ или 108-байтов токен на ключа на Bee, като hex или base64.';

  @override
  String get beeAudioKeyWrongBracelet => 'Този токен на ключ е издаден за друга гривна.';

  @override
  String get beeAudioKeySave => 'Запази ключа';

  @override
  String get beeAudioKeyReplace => 'Замени ключа';

  @override
  String get beeAudioKeyCopy => 'Копирай ключа';

  @override
  String get beeAudioKeyRemove => 'Премахни ключа';

  @override
  String get beeAudioKeyRemoveTitle => 'Да се премахне ли аудио ключът за Bee?';

  @override
  String get beeAudioKeyRemoveBody =>
      'Omi няма да може да декриптира аудио от тази гривна, докато не добавите ключа отново. Ключът на гривната не се променя. Първо копирайте ключа, ако искате да го запазите.';

  @override
  String get beeAudioKeySaved => 'Ключът е запазен. Изключете и свържете отново гривната, за да го използвате.';

  @override
  String get beeAudioKeyCopied => 'Ключът е копиран. Пазете го на сигурно място.';

  @override
  String get beeAudioKeySaveFailed => 'Ключът не можа да бъде запазен.';

  @override
  String get beeAudioKeyFetchFailed => 'Ключът не можа да бъде изтеглен. Опитайте отново.';

  @override
  String get beeFetchSessionRejected => 'Bee не прие токена на сесията. Копирайте нов и опитайте отново.';

  @override
  String get beeFetchRecoveryNotFound => 'Bee не върна ключ за възстановяване за този акаунт.';

  @override
  String get beeFetchWrongPassphrase => 'Фразата за възстановяване не съвпада. Проверете думите и опитайте отново.';

  @override
  String get beeFetchCredentialsRejected => 'Bee не прие доказателството и тайната.';

  @override
  String get beeFetchUnreadableResponse => 'Отговорът на Bee не съдържаше токен на ключ за тази гривна.';

  @override
  String get beeFetchNetwork => 'Няма връзка със сървърите на Bee. Проверете връзката си и опитайте отново.';

  @override
  String get beeFetchServerError => 'Сървърът на Bee върна грешка. Опитайте отново по-късно.';

  @override
  String get beeEncryptionReady => 'Криптираното аудио работи.';

  @override
  String get beeEncryptionAwaitingAudio => 'Ключът е зададен. Изчаква се звук от гривната, за да се потвърди.';

  @override
  String get beeEncryptionOpus => 'Гривната изпраща аудио във формат Opus, което Omi все още не декодира от Bee.';

  @override
  String get beeEncryptionNoSecureIds => 'Гривната не отговори на заявката за защитен ID.';

  @override
  String get beeEncryptionSealedNoKey =>
      'Гривната вече има ключ. Изтеглете го или го поставете тук, след което се свържете отново.';

  @override
  String get beeEncryptionNeedsFullToken =>
      'Гривната все още няма ключ и се нуждае от пълния 108-байтов токен на ключа на Bee. Изтеглете го с вход в Bee.';

  @override
  String get beeEncryptionInstallNoReply => 'Гривната не отговори на инсталирането на ключа.';

  @override
  String get beeEncryptionInstallRejected => 'Гривната отхвърли токена на ключа.';

  @override
  String get beeEncryptionNoSessionNonce => 'Гривната не изпрати nonce за сесията.';

  @override
  String get beeEncryptionKeyDoesNotDecrypt =>
      'Аудиото пристига, но не се декриптира. Запазеният ключ вероятно не е на тази гривна.';

  @override
  String get beeEncryptionSetupFailed =>
      'Настройката на криптираното аудио не бе успешна. Свържете се отново, за да опитате пак.';

  @override
  String beeFirmwareNeedsKey(String name, String version) {
    return 'Вашият $name работи с фърмуер v$version, който криптира аудиото.\n\nOmi може да го декодира, след като получи аудио ключа на гривната: отворете Настройки на устройството, докоснете Аудио ключ за Bee, изтеглете ключа с вход в Bee или поставете ключ, който вече имате, след което се свържете отново.\n\nДокато не бъде добавен ключ, записът на аудио няма да работи с този фърмуер.';
  }

  @override
  String get beeAudioKeyCopyTitle => 'Да се копира ли ключът?';

  @override
  String get beeAudioKeyCopyBody =>
      'Всеки, който има този ключ, може да декриптира аудиото от вашата гривна, а други приложения могат да четат клипборда. Поставете го веднага на място, достъпно само за вас. Omi изчиства клипборда след 1 минута.';

  @override
  String get restoreNoPlanHint =>
      'Не е намерен активен план. Включва ли покупката ви Pro? Проверете имейла с поръчката за връзка или код.';

  @override
  String get restoreEnterCode => 'Въвеждане на код';

  @override
  String get shopifyClaimUsed => 'Тази оферта вече е използвана.';

  @override
  String get shopifyClaimHasPlan => 'Вече имате активен план.';

  @override
  String get shopifyClaimRevoked => 'Тази оферта вече не е налична.';

  @override
  String get shopifyClaimInvalid => 'Тази връзка е невалидна. Проверете имейла с поръчката за оригиналната връзка.';

  @override
  String get shopifyClaimFailed => 'Неуспешно активиране на Omi Pro. Моля, опитайте отново.';

  @override
  String shopifyClaimSuccess(String date) {
    return 'Omi Pro е активен до $date.';
  }

  @override
  String get playRestoreOtherSignInTitle => 'Намерихме вашия Omi Pro';

  @override
  String get playRestoreUnavailableTitle => 'Възстановяването не завърши';

  @override
  String get summaryReadingTranscript => 'Четене на транскрипта…';

  @override
  String get summaryGeneratingTitle => 'Генериране на заглавие…';

  @override
  String get summarySafeToLeave => 'Работи във фонов режим · може да напуснете безопасно';

  @override
  String get summaryStageTranscriptReady => 'Транскриптът е готов';

  @override
  String get summaryStageTitleAndActionItems => 'Заглавие и задачи';

  @override
  String get freePlanPhoneOnlyDesc =>
      'Вашият безплатен план прави транскрипция на телефона ви. Надградете, за да правите транскрипция в облака.';

  @override
  String get cloudHeldAudioBodyFree =>
      'Всяко натискане превръща един запис в транскрипт, без обобщение, като използва минутите за този месец.';

  @override
  String get phoneKeptAudioLinkedSubtitle =>
      'Това аудио принадлежи към запазени разговори, така че телефонът ви не може да го транскрибира. Надградете до Omi Pro за транскрипция в облака.';

  @override
  String phoneKeptAudioMixedSubtitle(String freeAmount, String linkedAmount) {
    return 'Вашият телефон транскрибира $freeAmount безплатно, докато се зарежда. Другите $linkedAmount принадлежат към запазени разговори и изискват Omi Pro.';
  }

  @override
  String get continueOnThisPhone => 'Продължете на този телефон';

  @override
  String cloudTranscriptionEndsOn(String date) {
    return 'Транскрипцията в облака приключва на $date';
  }

  @override
  String cloudTranscriptionThrough(String date) {
    return 'Транскрипция в облака до $date';
  }

  @override
  String get cloudWindowPaywallBody =>
      'Запазете мигновените транскрипти в облака с Omi Pro. В противен случай Omi превключва към неограничена безплатна транскрипция на устройството — автоматично през нощта, докато телефонът ви се зарежда, или при поискане по всяко време (използва батерията).';

  @override
  String cloudWindowPaywallUnsupportedBody(String date) {
    return 'Този телефон не може да прави транскрипция на устройството. Надградете до Omi Pro, за да продължите транскрипцията след $date.';
  }

  @override
  String get phoneHelpUnsupportedTitle => 'Защо този телефон не може да прави транскрипция';

  @override
  String get phoneHelpAndroid17Body =>
      'Офлайн транскрипцията е временно спряна на Android 17, за да се предотвратят сривове. Записите ви остават безопасно съхранени на телефона ви — или надградете до Omi Pro за мигновена транскрипция в облака.';

  @override
  String get phoneHelpProcessorBody =>
      'Транскрипцията на устройството изисква поддържан 64-битов телефонен процесор. Записите ви остават безопасно съхранени на телефона ви — или надградете до Omi Pro за мигновена транскрипция в облака.';

  @override
  String get phoneHelpUnavailableBody =>
      'Транскрипцията на устройството все още не е налична за този телефон или език. Записите ви остават безопасно съхранени на телефона ви — или надградете до Omi Pro за мигновена транскрипция в облака.';

  @override
  String get phoneHelpLinkedTitle => 'Защо телефонът ви не може да транскрибира това';

  @override
  String get phoneHelpLinkedBody =>
      'Това аудио е допълнителна реч за разговори, веч запазени в облака. Транскрибирането му на телефона ви би създало дублирани разговори. Надградете до Omi Pro, за да се обедини автоматично с запазените ви разговори.';

  @override
  String get phoneHelpHowTitle => 'Как работи транскрипцията на телефона';

  @override
  String get phoneHelpChargingTitle => 'Безплатно през нощта, докато се зарежда';

  @override
  String get phoneHelpChargingBody =>
      'Omi транскрибира запазените записи автоматично, докато телефонът е включен към зарядното (нужен е Wi-Fi веднъж за изтегляне на речевия модел).';

  @override
  String get phoneHelpOnDemandTitle => 'При поискане по всяко време';

  @override
  String phoneHelpOnDemandBody(String button) {
    return 'Докоснете $button, за да обработите веднага (използва батерията).';
  }

  @override
  String get phoneHelpProTitle => 'Мигновено с Omi Pro';

  @override
  String get phoneHelpProBody =>
      'Надградете за транскрипти в облака в реално време и етикети на говорителите без чакане на зарядно.';

  @override
  String leadAgentNeedsSetup(String name) {
    return '$name все още няма настроен глас. Копирайте тази подсказка и я поставете при $name, така че агентът да може да отговаря на бутона на медальона.';
  }

  @override
  String get leadAgentCopySetupPrompt => 'Копирай инструкцията за гласова настройка';

  @override
  String leadAgentSentTo(String name) {
    return 'Изпратено до $name';
  }

  @override
  String leadAgentSentDelivered(String name) {
    return 'Изпратено до $name · Доставено';
  }

  @override
  String leadAgentSentQueued(String name) {
    return 'Изпратено до $name · В опашка';
  }

  @override
  String get personaSourcesTitle => 'Позволявате ли на персоната да използва частни данни?';

  @override
  String get personaSourcesPublishTitle => 'Да направите ли персоната публична?';

  @override
  String personaSourcesPublicBody(String name) {
    return '„$name“ е публична. Хората, които разговарят с нея, могат да научат всичко, което тя използва.';
  }

  @override
  String get personaSourcesNow => 'В момента това може да включва частните ви спомени и скорошните ви разговори.';

  @override
  String personaSourcesPublishBody(String name) {
    return 'След като „$name“ стане публична, хората, които разговарят с нея, ще могат да научат всичко, което тя използва. Изберете какво да бъде това.';
  }

  @override
  String get personaSourcesPublicOnly => 'Използвай само публични данни';

  @override
  String get personaSourcesPublicOnlyDetail =>
      'Само спомени, отметнати като публични, и вашите публикации в X. Omi пренаписва вашата персона и описанието ѝ, за да съответстват на това.';

  @override
  String get personaSourcesAllow => 'Разреши частни данни';

  @override
  String get personaSourcesAllowDetail =>
      'Също и частните ви спомени и скорошните ви разговори. Други хора могат да разберат какво има в тях.';

  @override
  String get personaSourcesLater =>
      'Нищо не се променя, докато не изберете. Можете да отговорите или да промените това в Настройки, под Данни и поверителност.';

  @override
  String get personaSourcesChangeLater => 'Можете да промените това по-късно в Настройки, под Данни и поверителност.';

  @override
  String get personaSourcesSavedPublicOnly => 'Запазено. Omi пренаписва вашата персона.';

  @override
  String get personaSourcesSavedAllowed => 'Запазено. Вашата персона може да използва частни данни.';

  @override
  String get personaSourcesSetting => 'Публична персона';

  @override
  String get personaSourcesSettingDetail => 'Какво могат да научат хората от вашата персона';

  @override
  String get personaSourcesStatePublicOnly => 'Използва само публични спомени и публикации в X';

  @override
  String get personaSourcesStateAllowed => 'Може да използва частни спомени и разговори';

  @override
  String get personaSourcesStateUnanswered => 'Още не е избрана. Може да използва скорошни разговори';

  @override
  String get freshNoOmiGetOne => 'Нямате Omi? Вземете си';

  @override
  String get freshKickerPrivacy => 'Поверителност';

  @override
  String get freshDataEncrypted => 'Криптирано';

  @override
  String get freshDataEncryptedDetail => 'При пренос и съхранение';

  @override
  String get freshDataOpenSource => 'Отворен код';

  @override
  String get freshDataOpenSourceDetail => 'Всеки може да провери какво прави';

  @override
  String get freshDataDelete => 'Изтривайте по всяко време';

  @override
  String get freshDataDeleteDetail => 'Отделен разговор или всичките си данни';

  @override
  String get freshKickerImportant => 'Важно';

  @override
  String get freshPermissionsTitle => 'Включете известията и местоположението';

  @override
  String get freshPermissionsNoteIphone => 'Вашият iPhone ще попита за всяко от тях.';

  @override
  String get freshPermissionsNotePhone => 'Телефонът ви ще попита за всяко от тях.';

  @override
  String get freshSampleNotification => 'Разговор със Sam: 3 последващи задачи';

  @override
  String get freshSamplePlace => 'Кафе със Sam';

  @override
  String get freshSamplePlaceDetail => 'Център · 10:30';

  @override
  String get freshNotificationsOffTitle => 'Известията са изключени';

  @override
  String get freshNotificationsOffBody => 'Няма да получавате известия, когато резюметата или задачите са готови.';

  @override
  String get freshLocationOffTitle => 'Местоположението е изключено';

  @override
  String get freshLocationOffBody => 'Разговорите ви няма да показват къде са се състояли.';

  @override
  String get freshTurnOnInSettings => 'Включване в Настройки';

  @override
  String get freshContinueWithout => 'Продължи все пак';

  @override
  String get freshMoreLanguages => 'Още езици';

  @override
  String get freshRedLightReady => 'Червената светлина означава, че е готово за свързване.';

  @override
  String get freshKickerTour => 'Обиколка';

  @override
  String get freshTourBody => 'Кратка практическа обиколка. Около 2 минути.';

  @override
  String get freshKickerAsk => 'Попитайте';

  @override
  String get freshAskTitle => 'Omi може да отговаря на въпросите ви';

  @override
  String get freshOneShortPress => 'Едно кратко натискане';

  @override
  String get freshAskOutLoud => 'Попитайте каквото и да е на глас';

  @override
  String get freshPressAgain => 'Натиснете бутона отново, когато приключите';

  @override
  String get freshVoiceOffDetail => 'Отговорите остават на екрана';

  @override
  String get freshVoiceHeadphonesDetail => 'Дискретно, само в ушите ви';

  @override
  String get freshVoiceAlwaysDetail => 'Високоговорител на телефона, ако няма слушалки';

  @override
  String get freshKickerPower => 'Вкл. и изкл.';

  @override
  String get freshTurnOffTitle => 'Изключете своя Omi';

  @override
  String get freshTurnOffDetail => 'Светлината угасва и Omi се изключва';

  @override
  String get freshTurnOnTitle => 'Включете своя Omi отново';

  @override
  String get freshTurnOnPress => 'Натиснете бутона веднъж';

  @override
  String get freshTurnOnDetail => 'Omi вибрира и отново започва да записва';

  @override
  String get freshLightBlue => 'Синя';

  @override
  String get freshLightRed => 'Червена';

  @override
  String get freshLightNone => 'Не свети';

  @override
  String get freshLightReady => 'Готово за свързване';

  @override
  String get freshDoubleTapTitle => 'Изберете какво прави двойното докосване';

  @override
  String get freshMuteDetail => 'Спрете записа на пауза, когато искате уединение';

  @override
  String get freshEndDetail => 'Запазете го и започнете нов';

  @override
  String get freshStarDetail => 'Отбележете го като важен';

  @override
  String get freshAskSummary => 'Натиснете, говорете, натиснете пак';

  @override
  String get freshVoiceAnswers => 'Гласови отговори';

  @override
  String get freshHoldButton => 'Задръжте бутона';

  @override
  String get freshReplay => 'Повторете обиколката по всяко време от Настройки.';

  @override
  String get freshKickerFirstRecording => 'Първи запис';

  @override
  String get freshWorkTitle => 'С какво се занимавате?';

  @override
  String get freshWorkFounder => 'Основател';

  @override
  String get freshWorkManager => 'Мениджър';

  @override
  String get freshWorkEngineer => 'Инженер';

  @override
  String get freshWhyTitle => 'Защо Omi?';

  @override
  String get freshChooseAny => 'Може да изберете няколко';

  @override
  String get freshWhyMeetings => 'Срещи';

  @override
  String get freshWhyStudying => 'Учене';

  @override
  String get freshKickerOneQuestion => 'Един въпрос';

  @override
  String get freshKickerAiTools => 'AI инструменти';

  @override
  String get freshAiToolsTitle => 'Нека вашият AI ви чува';

  @override
  String freshAiToolsConnect(String app) {
    return 'Свързване с $app';
  }

  @override
  String get freshKickerAlmostThere => 'Почти готово';

  @override
  String get freshUseOnMac => 'Използвайте Omi на своя Mac';

  @override
  String get freshWhileYouWait => 'Докато чакате';

  @override
  String get freshTrialReminder => 'Ще ви напомним, преди пробният ви период да изтече.';

  @override
  String get doubleTapAskOmi => 'Попитай Omi (единичното докосване е изключено)';

  @override
  String get memoryOnlyYouCanSee => 'Only you can see this';

  @override
  String get summaryEditChanged =>
      'Резюмето е променено, затова редакцията ви не е запазена. Докоснете два пъти резюмето, за да видите текста си.';

  @override
  String taskAppNotDefault(String appName) {
    return 'Изборът ви е запазен, но $appName все още не получава задачите ви.';
  }

  @override
  String get chooseAList => 'Choose a list';

  @override
  String otaUnconfirmed(Object deviceName) {
    return '$deviceName не потвърди, че актуализацията е завършила. Изчакайте малко и опитайте отново, за да проверите версията.';
  }

  @override
  String get omiStillPaused => 'Omi все още е на пауза';

  @override
  String get phoneCallNumberInvalid =>
      'Този телефонен номер изглежда невалиден. Проверете го или добавете кода на държавата.';

  @override
  String get planChangedNowMessage => 'Новият ви план вече е активен.';

  @override
  String get planChangedAfterTrialMessage =>
      'Безплатният ви пробен период продължава. Новият ви план започва, когато той свърши.';

  @override
  String get planChangeScheduledMonthlyMessage =>
      'Промяната е планирана! Годишният ви план продължава до края на фактурационния период, след което автоматично преминава към месечен.';

  @override
  String get transcriptLineChanged =>
      'Този ред се промени, докато редактирахте. Отворете го отново, за да го коригирате.';

  @override
  String get aiGenIconFailedSendAgain =>
      'Приложението ви е готово, но иконата му не беше създадена. Изпратете подсказката отново, за да повторите само иконата.';

  @override
  String get summaryTranscriptionFailedTitle => 'Неуспешна транскрипция';

  @override
  String get tasksLoadFailed => 'Не можаха да се заредят вашите задачи.';

  @override
  String get couldNotLoadTask => 'Тази задача не можа да се зареди';

  @override
  String get homeLockedProcess => 'Докоснете, за да обработите';

  @override
  String get processingLimitReached => 'Достигнат е месечният лимит';

  @override
  String processingConfirmTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Обработка на $count записа?',
      one: 'Обработка на $count запис?',
    );
    return '$_temp0';
  }

  @override
  String processingAboutMinutes(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Около $count минути',
      one: 'Около $count минута',
    );
    return '$_temp0';
  }

  @override
  String processingAboutHours(num count, String hours) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Около $hours часа',
      one: 'Около $hours час',
    );
    return '$_temp0';
  }

  @override
  String get waitingForSound => 'Изчакване на звук';

  @override
  String get agentHandoffNotDelivered => 'Не е доставено';

  @override
  String get agentHandoffUnconfirmedTitle => 'Не е потвърдено';

  @override
  String agentHandoffUnconfirmed(String name) {
    return '$name може вече да е получил това. Проверете в $name, преди да поискате отново.';
  }

  @override
  String agentHandoffAtLimit(String name) {
    return '$name достигна лимита си';
  }

  @override
  String agentHandoffNotConnected(String name) {
    return '$name не е свързан';
  }

  @override
  String get agentHandoffDeclined => 'Не е изпратено. Omi не може да направи това сам.';

  @override
  String get agentHandoffEarlierMessages => 'Изпращат се и последните съобщения от чата.';

  @override
  String get agentHandoffIncluded => 'Включено в по-късна заявка.';

  @override
  String get agentHandoffAsksOnce => 'Следващия път Omi изпраща веднага, при нужда с последните съобщения.';

  @override
  String agentHandoffTakesButton(String name) {
    return '$name ще отговаря и на бутона на медальона вместо Omi. Можете да промените това в „Интеграции“.';
  }

  @override
  String get pendantButtonTitle => 'Бутон на медальона';

  @override
  String get pendantButtonOmiDetail => 'Отговаря при натискане на бутона на медальона';

  @override
  String pendantButtonPressOnce(String name) {
    return 'Натиснете веднъж, за да говорите с $name';
  }

  @override
  String get pendantButtonNeedsSetup => 'Нуждае се от настройка на гласа';

  @override
  String get pendantButtonSendTest => 'Изпрати тест';

  @override
  String get pendantButtonTestDelivered => 'Доставено';

  @override
  String pendantButtonTestDeliveredIn(int latencyMs) {
    return 'Доставено за $latencyMs мс';
  }

  @override
  String get pendantButtonTestNotConfigured => 'Гласовата пощенска кутия още не е настроена';

  @override
  String get pendantButtonTestNotListening => 'Агентът не слуша в момента';

  @override
  String get pendantButtonTestWakeUnavailable => 'Услугата за събуждане не е достъпна — опитайте отново';

  @override
  String get pendantButtonTestTimeout => 'Изтече времето за изчакване на webhook';

  @override
  String get pendantButtonTestUrlRejected => 'Webhook URL е отхвърлен';

  @override
  String pendantButtonTestStatus(String code) {
    return 'Webhook върна код $code';
  }

  @override
  String get pendantButtonTestRateLimited => 'Твърде много тестове. Изчакайте минута и опитайте отново.';

  @override
  String get pendantButtonTestFailed => 'Тестът не беше изпратен. Опитайте отново.';

  @override
  String get updatePaymentMethod => 'Актуализирай метода за плащане';

  @override
  String storageDeleteAllUnconfirmedNote(String duration) {
    return 'Аудиото без потвърдено резервно копие ($duration) може да бъде безвъзвратно загубено.';
  }

  @override
  String get exportIncomplete => 'Omi не можа да включи всички ваши данни. Не беше споделен нито един файл.';

  @override
  String get exportSaveFailed =>
      'Експортът не можа да бъде запазен на това устройство. Проверете наличното място и опитайте отново.';

  @override
  String get syncInvalidFile => 'Omi не можа да качи файл в този формат. Свържете се с поддръжката за помощ.';

  @override
  String get transcriptReadUnavailable => 'В момента не можем да заредим този транскрипт.';

  @override
  String get connectDotStepPaste => 'Поставете копираното съобщение във вашия Dot.';

  @override
  String get connectDotSetUp => 'Настройка в Dot';

  @override
  String homeOfflineUpdated(String time) {
    return 'Офлайн · Актуализирано $time';
  }

  @override
  String homeCouldNotRefreshUpdated(String time) {
    return 'Неуспешно опресняване · Актуализирано $time';
  }

  @override
  String homeLastUpdated(String time) {
    return 'Последно актуализирано $time';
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
  String get batteryAfterFirstCharge => 'Батерията се показва след първото зареждане (~20–30 мин)';

  @override
  String get batteryChargingFirstReading => 'Зареждане на батерията · показване след ~20–30 мин';

  @override
  String get batteryFirstChargeFullLabel => 'Пълно зареждане';

  @override
  String get batteryFirstChargeFullValue => 'Около 45–60 минути';

  @override
  String get batteryFirstChargeReliableLabel => 'Надеждно показание';

  @override
  String get batteryFirstChargeReliableValue => 'Около 20–30 минути на зарядното устройство';

  @override
  String get batteryFirstChargeSheetBody =>
      'Процентът на батерията на вашия Omi става надежден след първото зареждане. Дотогава го скриваме, за да не виждате неточна стойност.';

  @override
  String get batteryFirstChargeSheetTitle => 'Показание за батерията';

  @override
  String get batteryFirstChargeUnplugTip =>
      'По време на зареждане показанието може да остане скрито, докато не свалите за кратко Omi от зарядното устройство.';

  @override
  String get pairingEmptyBlue => 'Синя светлина? Изключете Omi от другия си телефон.';

  @override
  String get pairingEmptyRed => 'Постоянно или мигащо червено? Дръжте Omi близо до вашия iPhone.';

  @override
  String get pairingEmptyWake => 'Няма светлина? Натиснете бутона на Omi веднъж. Все още не свети? Заредете го.';

  @override
  String get useLocationInChat => 'Използване на местоположението в чата';

  @override
  String get useLocationInChatDesc =>
      'Споделете местоположението си с чата на Omi и уеб търсенето за местни отговори като времето и близките места.';

  @override
  String get pairingTurnBluetoothOn => 'Включване на Bluetooth';

  @override
  String get pairingAndroidBluetoothOff => 'Bluetooth е изключен. Включете го, за да намерите вашето устройство Omi.';

  @override
  String get pairingBluetoothWaiting => 'Omi ще започне търсене веднага щом Bluetooth е готов.';

  @override
  String get pairingBluetoothUnavailable => 'Проверете настройките за Bluetooth на телефона си и опитайте отново.';

  @override
  String get pairingNearbyDevices => 'Разрешаване на близки устройства';

  @override
  String get pairingNearbyReason =>
      'Omi се нуждае от това разрешение, за да намери вашето носимо устройство и да се свърже с него.';

  @override
  String get pairingLocationReason =>
      'Тази версия на Android изисква достъп до местоположението, за да намери вашето устройство Omi.';

  @override
  String get pairingNearbySettings => 'В Настройки докоснете Разрешения и разрешете Близки устройства за Omi.';

  @override
  String get pairingLocationSettings =>
      'В Настройки докоснете Разрешения и разрешете Местоположение за Omi, докато използвате приложението.';

  @override
  String get pairingBluetoothOffTitle => 'Включете Bluetooth';

  @override
  String get pairingBluetoothWaitingTitle => 'Изчакване на Bluetooth';

  @override
  String get pairingBluetoothUnavailableTitle => 'Bluetooth не е наличен';

  @override
  String get setupGetOmiDevice => 'Купете Omi';

  @override
  String get pairingErrorTryAgain => 'Не успяхме да се свържем. Нека опитаме отново.';
}
