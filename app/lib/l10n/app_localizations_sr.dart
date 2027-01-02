// ignore: unused_import
import 'package:intl/intl.dart' as intl;
import 'app_localizations.dart';

// ignore_for_file: type=lint

/// The translations for Serbian (`sr`).
class AppLocalizationsSr extends AppLocalizations {
  AppLocalizationsSr([String locale = 'sr']) : super(locale);

  @override
  String get chunkTimelineSharing => 'Делите извештаје о поузданости снимања';

  @override
  String get chunkTimelineSharingDescription =>
      'Шаљите време снимања, статус отпремања и стање уређаја подршци за Omi ради провере снимака који недостају. Извештаји не садрже звук ни транскрипте.';

  @override
  String get sessionExpiredSignInAgain => 'Сесија је истекла — пријавите се поново.';

  @override
  String get appTitle => 'Omi';

  @override
  String get conversationTab => 'Разговор';

  @override
  String get transcriptTab => 'Препис';

  @override
  String get actionItemsTab => 'Задаци';

  @override
  String get deleteConversationTitle => 'Обрисати разговор?';

  @override
  String get conversationDeleteCloudWarning =>
      'Копије у облаку бришу се са вашег налога и свих синхронизованих уређаја. Када истекне време за поништавање, брисање је трајно.';

  @override
  String get deleteConversationMessage =>
      'Бришу се и повезани задаци, аудио-снимци и успомене. Успомене које сте написали или уредили остају.';

  @override
  String get confirm => 'Потврди';

  @override
  String get cancel => 'Отказ';

  @override
  String get ok => 'Ок';

  @override
  String get delete => 'Обриши';

  @override
  String get add => 'Додај';

  @override
  String get update => 'Ажурирај';

  @override
  String get save => 'Сачувај';

  @override
  String get edit => 'Уреди';

  @override
  String get close => 'Затвори';

  @override
  String get clear => 'Очисти';

  @override
  String get copyTranscript => 'Копирај препис';

  @override
  String get copySummary => 'Копирај садржај';

  @override
  String get copyConversationId => 'Копирај ID разговора';

  @override
  String get conversationIdCopied => 'ID разговора је копиран у клипборд';

  @override
  String get testPrompt => 'Тестирај подстицај';

  @override
  String get reprocessConversation => 'Поново обради разговор';

  @override
  String get deleteConversation => 'Обриши разговор';

  @override
  String get contentCopied => 'Садржај скопиран у привремену меморију';

  @override
  String get failedToUpdateStarred => 'Неуспешно ажурирање статуса звезде.';

  @override
  String get conversationUrlNotShared => 'URL разговора се не може делити.';

  @override
  String get errorProcessingConversation => 'Грешка при обради разговора. Молим вас, покушајте касније.';

  @override
  String get noInternetConnection => 'Нема интернет повезаности';

  @override
  String get unableToDeleteConversation => 'Није могуће обрисати разговор';

  @override
  String get somethingWentWrong => 'Нешто је пошло наопако! Молим вас, покушајте касније.';

  @override
  String get copyErrorMessage => 'Копирај поруку о грешци';

  @override
  String get errorCopied => 'Порука о грешци скопирана у привремену меморију';

  @override
  String get remaining => 'Преостало';

  @override
  String get loading => 'Учитавање…';

  @override
  String get loadingDuration => 'Учитавање трајања…';

  @override
  String secondsCount(int count) {
    return '$count секунди';
  }

  @override
  String get people => 'Људи';

  @override
  String get addNewPerson => 'Додај нову особу';

  @override
  String get editPerson => 'Уреди особу';

  @override
  String get createPersonHint => 'Направи нову особу и обучи Omi да препознаје њихов глас!';

  @override
  String get speechProfile => 'Гласовни профил';

  @override
  String sampleNumber(int number) {
    return 'Узорак $number';
  }

  @override
  String get settings => 'Подешавања';

  @override
  String get language => 'Језик';

  @override
  String get selectLanguage => 'Изаберите језик';

  @override
  String get deleting => 'Брисање…';

  @override
  String get pleaseCompleteAuthentication =>
      'Молим вас, завршите аутентификацију у својој прегледачу. Када завршите, вратите се у апликацију.';

  @override
  String get failedToStartAuthentication => 'Неуспешан почетак аутентификације';

  @override
  String get importStarted => 'Увоз почет! Бићете обавештени када је готово.';

  @override
  String get failedToStartImport => 'Неуспешан почетак увоза. Молим вас, покушајте поново.';

  @override
  String get couldNotAccessFile => 'Није могуће приступити одабраној датотеци';

  @override
  String get askOmi => 'Питај Omi';

  @override
  String get done => 'Готово';

  @override
  String get disconnected => 'Прекинута повезаност';

  @override
  String get searching => 'Претраживање';

  @override
  String get connectDevice => 'Повежи уређај';

  @override
  String get monthlyLimitReached => 'Достигли сте месечни лимит.';

  @override
  String get checkUsage => 'Проверите употребу';

  @override
  String get syncingRecordings => 'Синхронизовање снимака';

  @override
  String get recordingsToSync => 'Снимци за синхронизовање';

  @override
  String get allCaughtUp => 'Све је правилно';

  @override
  String get sync => 'Синхронизуј';

  @override
  String get pendantUpToDate => 'Привесак је ажуриран';

  @override
  String get allRecordingsSynced => 'Сви снимци су синхронизовани';

  @override
  String get syncingInProgress => 'Синхронизовање је у току';

  @override
  String get readyToSync => 'Спремно за синхронизовање';

  @override
  String get tapSyncToStart => 'Додирни Синхронизуј да почнеш';

  @override
  String get pendantStopQuestionTitle => 'Зашто сте престали да носите привесак?';

  @override
  String get pendantStopReasonUncomfortable => 'Незгодно за ношење';

  @override
  String get pendantStopReasonHabit => 'Заборављам га или се навика никад није развила';

  @override
  String get pendantStopReasonCharging => 'Пуњење је досадно';

  @override
  String get pendantStopReasonValue => 'Није довољно користан';

  @override
  String get pendantStopReasonDevice => 'Проблем са уређајем';

  @override
  String get pendantStopReasonOther => 'Друго';

  @override
  String get pendantStopOptionalNote => 'Додајте белешку (опционално)';

  @override
  String get pendantStopSendNote => 'Пошаљите белешку';

  @override
  String get pendantStopQuestionThanks => 'Хвала вам на повратној информацији';

  @override
  String get pendantNotConnected => 'Привесак није повезан. Повежи се да синхронизуеш.';

  @override
  String get everythingSynced => 'Све је већ синхронизовано.';

  @override
  String get recordingsNotSynced => 'Имате снимке који нису још синхронизовани.';

  @override
  String get syncingBackground => 'Наставићемо да синхронизујемо ваше снимке у позадини.';

  @override
  String get noConversationsYet => 'Нема разговора';

  @override
  String get noStarredConversations => 'Нема означених разговора';

  @override
  String get starConversationHint => 'Да означиш разговор, отвори га и додирни икону звезде у заглављу.';

  @override
  String get searchConversations => 'Претражи разговоре';

  @override
  String selectedCount(int count) {
    return '$count изабрано';
  }

  @override
  String get merge => 'Спаја';

  @override
  String get mergeConversations => 'Спаја разговоре';

  @override
  String mergeConversationsMessage(int count) {
    return 'Ово ће комбиновати $count разговора у један. Оригинални разговори ће бити избрисани и не могу се вратити.';
  }

  @override
  String get mergingInBackground => 'Спајање у позадини. Ово може потрајати.';

  @override
  String get failedToStartMerge => 'Неуспешан почетак спајања';

  @override
  String get askAnything => 'Питај шта год';

  @override
  String get noMessagesYet => 'Нема поруга до сада!\nЗашто не почнеш разговор?';

  @override
  String get deletingMessages => 'Брисање твоих порука из Omi-јеве меморије…';

  @override
  String get messageCopied => '✨ Порука скопирана у привремену меморију';

  @override
  String get cannotReportOwnMessage => 'Не можеш пријавити своје поруке.';

  @override
  String get reportMessage => 'Пријави поруку';

  @override
  String get reportMessageConfirm => 'Пријавити ову поруку?';

  @override
  String get messageReported => 'Порука успешно пријављена.';

  @override
  String get thankYouFeedback => 'Хвала вам на повратној информацији!';

  @override
  String get clearChat => 'Очисти разговор';

  @override
  String get clearChatConfirm => 'Све поруке у овом ћаскању биће обрисане. Ово не може бити опозвано.';

  @override
  String get maxFilesLimit => 'Можете учитати само 4 датотеке одједном';

  @override
  String get chatWithOmi => 'Разговарај са Omi';

  @override
  String get apps => 'Апликације';

  @override
  String get noAppsFound => 'Нема пронађених апликација';

  @override
  String get tryAdjustingSearch => 'Покушајте да прилагодите претрагу или филтере';

  @override
  String get createYourOwnApp => 'Направи своју апликацију';

  @override
  String get searchApps => 'Претражи апликације';

  @override
  String get myApps => 'Направљено од мене';

  @override
  String get installedApps => 'Инсталиране апликације';

  @override
  String get unableToFetchApps =>
      'Није могуће добити апликације :(\n\nМолим вас, проверите вашу интернет повезаност и покушајте поново.';

  @override
  String get aboutOmi => 'О Omi';

  @override
  String get privacyPolicy => 'Политика приватности';

  @override
  String get visitWebsite => 'Посетите веб страницу';

  @override
  String get helpOrInquiries => 'Помоћ или упитивања?';

  @override
  String get joinCommunity => 'Придружи се заједници!';

  @override
  String get deleteAccountTitle => 'Обриши налог';

  @override
  String get deleteAccountConfirm => 'Да ли сте сигурни да желите обрисати свој налог?';

  @override
  String get cannotBeUndone => 'Ово се не може отказати.';

  @override
  String get allDataErased => 'Ваше успомене и разговори биће избрисани.';

  @override
  String get appsDisconnected => 'Ваше апликације и интеграције биће искључене.';

  @override
  String get exportBeforeDelete =>
      'Можете извезти своје податке пре брисања налога, али када буду обрисани, не могу се опоравити.';

  @override
  String get deleteAccountCheckbox =>
      'Разумем да је брисање мог налога трајно и сви подаци, укључујући успомене и разговоре, биће изгубљени и не могу се опоравити.';

  @override
  String get areYouSure => 'Да ли сте сигурни?';

  @override
  String get deleteAccountFinal =>
      'Ова радња је неповратна и трајно ће обрисати ваш налог и све повезане податке. Да ли сте сигурни да желите да наставите?';

  @override
  String get deleteNow => 'Обриши сада';

  @override
  String get goBack => 'Назад';

  @override
  String get checkBoxToConfirm => 'Означи поље да потврдиш да разумеш да је брисање налога трајно и неповратно.';

  @override
  String get profile => 'Профил';

  @override
  String get name => 'Име';

  @override
  String get email => 'Имејл';

  @override
  String get customVocabulary => 'Прилагођени вокабулар';

  @override
  String get identifyingOthers => 'Препознавање других';

  @override
  String get paymentMethods => 'Методе плаћања';

  @override
  String get conversationDisplay => 'Приказ разговора';

  @override
  String get dataPrivacy => 'Приватност података';

  @override
  String get userId => 'Корисник ID';

  @override
  String get notSet => 'Није постављено';

  @override
  String get userIdCopied => 'Корисник ID скопиран у привремену меморију';

  @override
  String get systemDefault => 'Подразумевана системска подешавања';

  @override
  String get planAndUsage => 'План и употреба';

  @override
  String get offlineSync => 'Синхронизовање без интернета';

  @override
  String get autoSync => 'Аутоматска синхронизација';

  @override
  String get autoSyncDescription => 'Аутоматски синхронизуј офлајн снимке када се уређај повеже';

  @override
  String get omiButtonActions => 'Радње Omi дугмета';

  @override
  String get deviceSettings => 'Подешавања уређаја';

  @override
  String get integrations => 'Интеграције';

  @override
  String get suggestFeature => 'Предложи функцију';

  @override
  String get helpCenter => 'Центар за помоћ';

  @override
  String get developerSettings => 'Подешавања разработача';

  @override
  String get getOmiForMac => 'Преузмите Omi за Mac';

  @override
  String get referralProgram => 'Програм препоруке';

  @override
  String get signOut => 'Одјави се';

  @override
  String get appAndDeviceCopied => 'Детаљи апликације и уређаја скопирани';

  @override
  String get wrapped2025 => 'Wrapped 2025';

  @override
  String get yourPrivacyYourControl => 'Твоја приватност, твоја контрола';

  @override
  String get learnMore => 'Сазнајте више…';

  @override
  String get dataProtectionLevel => 'Ниво заштите података';

  @override
  String get appAccess => 'Приступ апликације';

  @override
  String get appAccessDesc =>
      'Следеће апликације могу приступити вашим подацима. Додирни апликацију да управљаш њеним дозволама.';

  @override
  String get noAppsExternalAccess => 'Ниједна инсталирана апликација нема спољни приступ вашим подацима.';

  @override
  String get deviceName => 'Име уређаја';

  @override
  String get deviceId => 'Уређај ID';

  @override
  String get firmware => 'Фирмвер';

  @override
  String get sdCardSync => 'Синхронизовање SD картице';

  @override
  String get hardwareRevision => 'Ревизија хардвера';

  @override
  String get modelNumber => 'Број модела';

  @override
  String get manufacturer => 'Произвођач';

  @override
  String get doubleTap => 'Дупло додирни';

  @override
  String get ledBrightness => 'Сјајност LED';

  @override
  String get micGain => 'Дојачање микрофона';

  @override
  String get disconnect => 'Прекини повезаност';

  @override
  String get forgetDevice => 'Забави уређај';

  @override
  String get chargingIssues => 'Проблеми са пуњењем';

  @override
  String get disconnectDevice => 'Прекини повезаност уређаја';

  @override
  String get unpairDevice => 'Распари уређај';

  @override
  String get unpairAndForget => 'Распари и забави уређај';

  @override
  String get deviceDisconnectedMessage => 'Ваш Omi је прекинут 😔';

  @override
  String get deviceUnpairedMessage =>
      'Уређај је распарен. Идите на Подешавања > Bluetooth и забавите уређај да завршите распаривање.';

  @override
  String get unpairDialogTitle => 'Распари уређај';

  @override
  String get unpairDialogMessage =>
      'Ово ће распарити уређај тако да га можеш повезати са другим телефоном. Мораћеш да идеш на Подешавања > Bluetooth и забаву уређај да завршиш процес.';

  @override
  String get deviceLastKnownLocation => 'Последња позната локација';

  @override
  String get deviceApproximateLocation => 'Приближна последња локација';

  @override
  String deviceLastSeenWhen(String when) {
    return 'Последњи пут виђено $when';
  }

  @override
  String get deviceLastSeenJustNow => 'Последњи пут виђено управо сада';

  @override
  String deviceLocationSavedWhen(String when) {
    return 'Локација сачувана $when, пре прекида везе';
  }

  @override
  String get openInMaps => 'Отвори у Мапама';

  @override
  String get deviceSaveLastLocation => 'Сачувај последњу локацију';

  @override
  String get deviceSaveLastLocationDesc =>
      'Дозволите приступ локацији да бисте видели где ће ваш уређај следећи пут изгубити везу.';

  @override
  String get deviceNotConnected => 'Уређај није повезан';

  @override
  String get connectDeviceMessage => 'Повежи свој Omi уређај да приступиш\nподешавањима уређаја и прилагођавању';

  @override
  String get deviceInfoSection => 'Информације о уређају';

  @override
  String get customizationSection => 'Прилагођавање';

  @override
  String get hardwareSection => 'Хардвер';

  @override
  String get v2Undetected => 'Офлајн синхронизација није доступна';

  @override
  String get v2UndetectedMessage =>
      'Offline синхронизација захтева повезан Omi уређај са SD картицом. Ваш тренутни уређај га не подржава.';

  @override
  String get endConversation => 'Заврши разговор';

  @override
  String get pauseResume => 'Паузирај/Наставак';

  @override
  String get starConversation => 'Означи разговор';

  @override
  String get doubleTapAction => 'Акција дуплог додира';

  @override
  String get endAndProcess => 'Заврши и обради разговор';

  @override
  String get pauseResumeRecording => 'Паузирај/Наставак снимања';

  @override
  String get starOngoing => 'Означи текући разговор';

  @override
  String get off => 'Искључено';

  @override
  String get max => 'Макс';

  @override
  String get mute => 'Утишај';

  @override
  String get quiet => 'Тихо';

  @override
  String get normal => 'Нормално';

  @override
  String get high => 'Високо';

  @override
  String get micGainDescMuted => 'Микрофон је утишан';

  @override
  String get micGainDescLow => 'Веома тихо - за бучну окружење';

  @override
  String get micGainDescModerate => 'Тихо - за умерену буку';

  @override
  String get micGainDescNeutral => 'Неутрално - балансирано снимање';

  @override
  String get micGainDescSlightlyBoosted => 'Благо дојачано - за нормалну употребу';

  @override
  String get micGainDescBoosted => 'Дојачано - за тиха окружења';

  @override
  String get micGainDescHigh => 'Високо - за удаљене или тихе гласове';

  @override
  String get micGainDescVeryHigh => 'Веома високо - за веома тихе изворе';

  @override
  String get micGainDescMax => 'Максимално - користи опрезно';

  @override
  String get developerSettingsTitle => 'Подешавања разработача';

  @override
  String get saving => 'Чување…';

  @override
  String get beta => 'БЕТА';

  @override
  String get transcription => 'Препис';

  @override
  String get conversationTimeout => 'Временски лимит разговора';

  @override
  String get conversationTimeoutConfig => 'Колико дуго Omi чека у тишини пре него што заврши разговор';

  @override
  String get importData => 'Увези податке';

  @override
  String get debugDiagnostics => 'Дебаговање и дијагностика';

  @override
  String get endpointUrl => 'URL крајње тачке';

  @override
  String get noApiKeys => 'Нема API кључева';

  @override
  String get createKeyToStart => 'Направи кључ да почнеш';

  @override
  String get createKey => 'Направи кључ';

  @override
  String get docs => 'Документација';

  @override
  String get yourOmiInsights => 'Твоји Omi увиди';

  @override
  String get today => 'Данас';

  @override
  String get thisMonth => 'Овог месеца';

  @override
  String get thisYear => 'Ове године';

  @override
  String get allTime => 'Свих времена';

  @override
  String get noActivityYet => 'Нема активности';

  @override
  String get startConversationToSeeInsights => 'Почни разговор са Omi\nда видиш своје увиде у употреби овде.';

  @override
  String get listening => 'Слушање';

  @override
  String get listeningSubtitle => 'Укупно време Omi је активно слушао.';

  @override
  String get understanding => 'Разумевање';

  @override
  String get providing => 'Пружање';

  @override
  String get providingSubtitle => 'Задаци и напомене аутоматски ухваћени.';

  @override
  String get remembering => 'Памћење';

  @override
  String get unlimitedPlan => 'Omi Pro';

  @override
  String get managePlan => 'Управљај планом';

  @override
  String cancelAtPeriodEnd(String date) {
    return 'Твој план ће бити отказан $date.';
  }

  @override
  String get basicPlan => 'Бесплатан план';

  @override
  String usageLimitMessage(String used, int limit) {
    return '$used од $limit минута коришћено';
  }

  @override
  String get upgrade => 'Надогради';

  @override
  String get upgradeToUnlimited => 'Напредуј на Omi Pro';

  @override
  String basicPlanDesc(int limit) {
    return 'Твој план укључује $limit бесплатних минута месечно. Надогради да иде неограничено.';
  }

  @override
  String get shareStatsMessage => 'Делим своје Omi статистике! (omi.me - твој алати-укључени AI асистент)';

  @override
  String get sharePeriodToday => 'Данас, Omi има:';

  @override
  String get sharePeriodMonth => 'Овог месеца, Omi има:';

  @override
  String get sharePeriodYear => 'Ове године, Omi има:';

  @override
  String get sharePeriodAllTime => 'До сада, Omi има:';

  @override
  String shareStatsListened(String minutes) {
    return '🎧 Слушао за $minutes минута';
  }

  @override
  String shareStatsWords(String words) {
    return '🧠 Разумео $words речи';
  }

  @override
  String shareStatsInsights(String count) {
    return '✨ Пружио $count увида';
  }

  @override
  String shareStatsMemories(String count) {
    return '📚 Запамтио $count успомена';
  }

  @override
  String get debugLogs => 'Дебаг логови';

  @override
  String get debugLogsAutoDelete => 'Аутоматски бриши после 3 дана.';

  @override
  String get noLogFilesFound => 'Нема пронађених лог датотека.';

  @override
  String get omiDebugLog => 'Omi дебаг лог';

  @override
  String get logShared => 'Лог дељен';

  @override
  String get selectLogFile => 'Изабери лог датотеку';

  @override
  String get shareLogs => 'Дели логове';

  @override
  String get debugLogCleared => 'Дебаг лог очишћен';

  @override
  String get exportStarted => 'Извоз почет. Ово може потрајати неколико секунди…';

  @override
  String get exportAllData => 'Извези све податке';

  @override
  String get exportDataDesc => 'Извези разговоре у JSON датотеку';

  @override
  String get exportedConversations => 'Извезени разговори из Omi';

  @override
  String get exportShared => 'Извоз дељен';

  @override
  String get deleteKnowledgeGraphTitle => 'Обриши граф знања?';

  @override
  String get knowledgeGraphDeleted => 'Граф знања обрисан';

  @override
  String deleteGraphFailed(String error) {
    return 'Неуспешно брисање графа: $error';
  }

  @override
  String get deleteKnowledgeGraph => 'Обриши граф знања';

  @override
  String get mcp => 'MCP';

  @override
  String get mcpServer => 'MCP сервер';

  @override
  String get mcpServerDesc => 'Повежи AI асистенте са својим податцима';

  @override
  String get serverUrl => 'URL сервера';

  @override
  String get urlCopied => 'URL скопиран';

  @override
  String get apiKeyAuth => 'API кључ аутентификација';

  @override
  String get header => 'Заглавље';

  @override
  String get authorizationBearer => 'Ауторизација: Bearer <key>';

  @override
  String get oauth => 'OAuth';

  @override
  String get clientId => 'Client ID';

  @override
  String get clientSecret => 'Client Secret';

  @override
  String get useMcpApiKey => 'Користи твој MCP API кључ';

  @override
  String get webhooks => 'Webhooks';

  @override
  String get conversationEvents => 'События разговора';

  @override
  String get newConversationCreated => 'Нов разговор направљен';

  @override
  String get realtimeTranscript => 'Препис у реалном времену';

  @override
  String get transcriptReceived => 'Препис примљен';

  @override
  String get audioBytes => 'Аудио Bytes';

  @override
  String get audioDataReceived => 'Аудио подаци примљени';

  @override
  String get intervalSeconds => 'Интервал (секунди)';

  @override
  String get daySummary => 'Дневни садржај';

  @override
  String get summaryGenerated => 'Садржај генерисан';

  @override
  String get claudeDesktop => 'Claude Desktop';

  @override
  String get copyConfig => 'Копирај конфигурацију';

  @override
  String get configCopied => 'Конфигурација скопирана у привремену меморију';

  @override
  String get listeningMins => 'Слушање (минути)';

  @override
  String get understandingWords => 'Разумевање (речи)';

  @override
  String get insights => 'Увиди';

  @override
  String get memories => 'Успомене';

  @override
  String minsUsedThisMonth(String used, int limit) {
    return '$used од $limit минута коришћено овог месеца';
  }

  @override
  String get visibility => 'Видљивост';

  @override
  String get visibilitySubtitle => 'Контролиши који разговори се приказују у твојој листи';

  @override
  String get showShortConversations => 'Прикажи кратке разговоре';

  @override
  String get showShortConversationsDesc => 'Прикажи разговоре краће од прага';

  @override
  String get showDiscardedConversations => 'Прикажи филтриране разговоре';

  @override
  String get showDiscardedConversationsDesc =>
      'Укључи филтриране разговоре и разговоре са позадинском буком на почетном екрану';

  @override
  String get shortConversationThreshold => 'Праг кратког разговора';

  @override
  String get shortConversationThresholdSubtitle =>
      'Разговори краћи од овога ће бити скривени осим ако су омогућени горе';

  @override
  String get durationThreshold => 'Праг трајања';

  @override
  String get durationThresholdDesc => 'Скриј разговоре краће од овога';

  @override
  String minLabel(int count) {
    return '$count мин';
  }

  @override
  String get customVocabularyTitle => 'Прилагођени вокабулар';

  @override
  String get addWords => 'Додај речи';

  @override
  String get addWordsDesc => 'Имена, термини или необични речи';

  @override
  String get vocabularyHint => 'Omi, Callie, OpenAI';

  @override
  String get connect => 'Повежи';

  @override
  String get comingSoon => 'Скоро доступно';

  @override
  String get integrationsFooter => 'Повежи своје апликације да видиш податке и метрике у разговору.';

  @override
  String get completeAuthInBrowser =>
      'Молим вас, завршите аутентификацију у својој прегледачу. Када завршите, вратите се у апликацију.';

  @override
  String failedToStartAuth(String appName) {
    return 'Неуспешан почетак аутентификације $appName';
  }

  @override
  String disconnectAppTitle(String appName) {
    return 'Прекини повезаност са $appName?';
  }

  @override
  String disconnectAppMessage(String appName) {
    return '$appName можете поново да повежете било када.';
  }

  @override
  String disconnectedFrom(String appName) {
    return 'Одсоединиран од $appName';
  }

  @override
  String get failedToDisconnect => 'Неуспешно отпајање';

  @override
  String connectTo(String appName) {
    return 'Повежи се на $appName';
  }

  @override
  String authAccessMessage(String appName) {
    return 'Требаћеш да овластиш Omi да приступи твоим $appName подацима. Ово ће отворити твој прегледач за аутентификацију.';
  }

  @override
  String get continueAction => 'Наставак';

  @override
  String get languageTitle => 'Језик';

  @override
  String get primaryLanguage => 'Главни језик';

  @override
  String get automaticTranslation => 'Аутоматски превод';

  @override
  String get detectLanguages => 'Открај 10+ језика';

  @override
  String get authorizeSavingRecordings => 'Овласти чување снимака';

  @override
  String get thanksForAuthorizing => 'Хвала што сте овластили!';

  @override
  String get needYourPermission => 'Требамо твоју дозволу';

  @override
  String get alreadyGavePermission =>
      'Већ си нам дао дозволу да чувамо твоје снимке. Ево подсетника зашто је то потребно:';

  @override
  String get wouldLikePermission => 'Желели бисмо твоју дозволу да чувамо твоје гласовне снимке. Ево зашто:';

  @override
  String get improveSpeechProfile => 'Побољшај свој профил говора';

  @override
  String get improveSpeechProfileDesc => 'Користимо снимке да додатно обучимо и побољшамо твој лични профил говора.';

  @override
  String get trainFamilyProfiles => 'Обучи профиле за пријатеље и породицу';

  @override
  String get trainFamilyProfilesDesc =>
      'Твоји снимци нам помажу да препознамо и направимо профиле за твоје пријатеље и породицу.';

  @override
  String get enhanceTranscriptAccuracy => 'Побољшај тачност преписа';

  @override
  String get legalNotice =>
      'Правна напомена: Законитост снимања и чувања гласовних података може варирати у зависности од твоје локације и како користиш ову функцију. Твоја је одговорност да обезбедиш усклађеност са локалним законима и прописима.';

  @override
  String get alreadyAuthorized => 'Већ овлашћен';

  @override
  String get authorize => 'Овласти';

  @override
  String get revokeAuthorization => 'Опозови овлаћење';

  @override
  String get authorizationSuccessful => 'Аутентификација успешна!';

  @override
  String get failedToAuthorize => 'Не могу да аутентификујем. Покушајте поново.';

  @override
  String get authorizationRevoked => 'Аутентификација је одозвана.';

  @override
  String get recordingsDeleted => 'Снимци су избрисани.';

  @override
  String get failedToRevoke => 'Не могу да одозовем аутентификацију. Покушајте поново.';

  @override
  String get permissionRevokedTitle => 'Дозвола је одозвана';

  @override
  String get permissionRevokedMessage => 'Да ли желите да избришемо све ваше постојеће снимке?';

  @override
  String get yes => 'Да';

  @override
  String get editName => 'Уреди име';

  @override
  String get howShouldOmiCallYou => 'Како да те Omi зове?';

  @override
  String get enterYourName => 'Унеси своје име';

  @override
  String get nameCannotBeEmpty => 'Име не може бити празно';

  @override
  String get nameUpdatedSuccessfully => 'Име је успешно ажурирано!';

  @override
  String calendarReadSelectionHelp(String calendar) {
    return 'Читај изабране календаре. Нови догађаји користе $calendar.';
  }

  @override
  String get calendarSettings => 'Подешавања календара';

  @override
  String get calendarProviders => 'Добављачи календара';

  @override
  String get macOsCalendar => 'macOS календар';

  @override
  String get connectMacOsCalendar => 'Повежи локални macOS календар';

  @override
  String get googleCalendar => 'Google календар';

  @override
  String get syncGoogleAccount => 'Синхронизуј са Google налогом';

  @override
  String get showMeetingsMenuBar => 'Прикажи предстојеће састанке у траци менија';

  @override
  String get showMeetingsMenuBarDesc => 'Прикажи следећи састанак и време док почне у macOS траци менија';

  @override
  String get showEventsNoParticipants => 'Прикажи догађаје без учесника';

  @override
  String get showEventsNoParticipantsDesc =>
      'Када је омогућено, Coming Up приказује догађаје без учесника или видео линка.';

  @override
  String get yourMeetings => 'Ваши састанци';

  @override
  String get refresh => 'Освежи';

  @override
  String get noUpcomingMeetings => 'Нема предстојећих састанака';

  @override
  String get checkingNextDays => 'Проверавам следећих 30 дана';

  @override
  String get tomorrow => 'Сутра';

  @override
  String get googleCalendarComingSoon => 'Google календар интеграција ускоро!';

  @override
  String connectedAsUser(String userId) {
    return 'Повезан као корисник: $userId';
  }

  @override
  String get defaultWorkspace => 'Подразумевани радни простор';

  @override
  String get tasksCreatedInWorkspace => 'Задаци ће бити креирани у овом радном простору';

  @override
  String get defaultProjectOptional => 'Подразумевани пројекат (опционално)';

  @override
  String get leaveUnselectedTasks => 'Оставите неизабрано да креирате задатке без пројекта';

  @override
  String get noProjectsInWorkspace => 'Нису пронађени пројекти у овом радном простору';

  @override
  String get conversationTimeoutDesc =>
      'Одаберите колико дуго чекати у тишини пре него што аутоматски завршите разговор:';

  @override
  String get timeout2Minutes => '2 минута';

  @override
  String get timeout2MinutesDesc => 'Заврши разговор после 2 минута тишине';

  @override
  String get timeout5Minutes => '5 минута';

  @override
  String get timeout5MinutesDesc => 'Заврши разговор после 5 минута тишине';

  @override
  String get timeout10Minutes => '10 минута';

  @override
  String get timeout10MinutesDesc => 'Заврши разговор после 10 минута тишине';

  @override
  String get timeout30Minutes => '30 минута';

  @override
  String get timeout30MinutesDesc => 'Заврши разговор после 30 минута тишине';

  @override
  String get timeout4Hours => '4 часа';

  @override
  String get timeout4HoursDesc => 'Заврши разговор после 4 часа тишине';

  @override
  String get conversationEndAfterHours => 'Разговори ће сада завршити се после 4 часа тишине';

  @override
  String conversationEndAfterMinutes(int minutes) {
    return 'Разговори ће сада завршити се после $minutes минут(е) тишине';
  }

  @override
  String get tellUsPrimaryLanguage => 'Реци нам свој примарни језик';

  @override
  String get languageForTranscription => 'Omi користи овај језик за транскрипцију, резимее и успомене.';

  @override
  String get singleLanguageModeInfo => 'Режим једног језика је омогућен. Превођење је онемогућено за већу тачност.';

  @override
  String get searchLanguageHint => 'Претражи језик по имену или коду';

  @override
  String get noLanguagesFound => 'Нису пронађени језици';

  @override
  String get skip => 'Прескочи';

  @override
  String languageSetTo(String language) {
    return 'Језик је постављен на $language';
  }

  @override
  String get failedToSetLanguage => 'Не могу да постави језик';

  @override
  String appSettings(String appName) {
    return '$appName подешавања';
  }

  @override
  String disconnectFromApp(String appName) {
    return 'Откачи се од $appName?';
  }

  @override
  String disconnectFromAppDesc(String appName) {
    return 'Ово ће уклонити вашу $appName аутентификацију. Требаћете да се поново повежете да бисте је користили.';
  }

  @override
  String connectedToApp(String appName) {
    return 'Повезан на $appName';
  }

  @override
  String get account => 'Налог';

  @override
  String actionItemsSyncedTo(String appName) {
    return 'Ваши задаци ће бити синхронизовани са вашим $appName налогом';
  }

  @override
  String get defaultSpace => 'Подразумевани простор';

  @override
  String get selectSpaceInWorkspace => 'Одаберите простор у вашем радном простору';

  @override
  String get noSpacesInWorkspace => 'Нису пронађени простори у овом радном простору';

  @override
  String get defaultList => 'Подразумевана листа';

  @override
  String get tasksAddedToList => 'Задаци ће бити додати на ову листу';

  @override
  String get noListsInSpace => 'Нису пронађене листе у овом простору';

  @override
  String failedToLoadRepos(String error) {
    return 'Не могу да учитам складишта: $error';
  }

  @override
  String get defaultRepoSaved => 'Подразумевано складиште је сачувано';

  @override
  String get failedToSaveDefaultRepo => 'Не могу да сачувам подразумевано складиште';

  @override
  String get defaultRepository => 'Подразумевано складиште';

  @override
  String get selectDefaultRepoDesc =>
      'Одаберите подразумевано складиште за прављење проблема. Можете и даље одредити друго складиште при прављењу проблема.';

  @override
  String get noReposFound => 'Нису пронађена складишта';

  @override
  String get private => 'Приватно';

  @override
  String updatedDate(String date) {
    return 'Ажурирано $date';
  }

  @override
  String get yesterday => 'Јучер';

  @override
  String daysAgo(int count) {
    return 'пре $count дана';
  }

  @override
  String get oneWeekAgo => 'пре 1 недеље';

  @override
  String weeksAgo(int count) {
    return 'пре $count недеља';
  }

  @override
  String get oneMonthAgo => 'пре 1 месеца';

  @override
  String monthsAgo(int count) {
    return 'пре $count месеци';
  }

  @override
  String get issuesCreatedInRepo => 'Проблеми ће бити креирани у вашем подразуеваном складишту';

  @override
  String get taskIntegrations => 'Интеграције задатака';

  @override
  String get configureSettings => 'Подешавања';

  @override
  String get completeAuthBrowser =>
      'Молим вас, завршите аутентификацију у браузеру. Када завршите, вратите се у апликацију.';

  @override
  String failedToStartAppAuth(String appName) {
    return 'Не могу да почnem $appName аутентификацију';
  }

  @override
  String connectToAppTitle(String appName) {
    return 'Повежи се на $appName';
  }

  @override
  String authorizeOmiForTasks(String appName) {
    return 'Требаћете да аутентификујете Omi да креира задатке у вашем $appName налогу. Ово ће отворити браузер за аутентификацију.';
  }

  @override
  String get continueButton => 'Наставите';

  @override
  String appIntegration(String appName) {
    return '$appName интеграција';
  }

  @override
  String integrationComingSoon(String appName) {
    return '$appName још није подржан.';
  }

  @override
  String get gotIt => 'Разумем';

  @override
  String get tasksExportedOneApp => 'Задаци могу бити извезени на једну апликацију одједном.';

  @override
  String get completeYourUpgrade => 'Завршите унапређење';

  @override
  String get importConfiguration => 'Увоз конфигурације';

  @override
  String get exportConfiguration => 'Извоз конфигурације';

  @override
  String get bringYourOwn => 'Донесите своју';

  @override
  String get payYourSttProvider => 'Бесплатно у апликацији Omi. Плаћате директно свом добављачу транскрипције.';

  @override
  String get omiUnlimited => 'Omi Unlimited';

  @override
  String get hostRequired => 'Хост је обавезан';

  @override
  String get validPortRequired => 'Важећи порт је обавезан';

  @override
  String get validWebsocketUrlRequired => 'Важећи WebSocket URL је обавезан (wss://)';

  @override
  String get apiUrlRequired => 'API URL је обавезан';

  @override
  String get apiKeyRequired => 'API кључ је обавезан';

  @override
  String get invalidJsonConfig => 'Неважећа JSON конфигурација';

  @override
  String errorSaving(String error) {
    return 'Грешка при чувању: $error';
  }

  @override
  String get configCopiedToClipboard => 'Конфигурација је копирана у привремену меморију';

  @override
  String get pasteJsonConfig => 'Налепите вашу JSON конфигурацију испод:';

  @override
  String get addApiKeyAfterImport => 'Требаћете да додате сопствени API кључ после увоза';

  @override
  String get paste => 'Налепи';

  @override
  String get import => 'Увози';

  @override
  String get invalidProviderInConfig => 'Неважећи добављач у конфигурацији';

  @override
  String importedConfig(String providerName) {
    return 'Увезена $providerName конфигурација';
  }

  @override
  String invalidJson(String error) {
    return 'Неважећи JSON: $error';
  }

  @override
  String get provider => 'Добављач';

  @override
  String get live => 'Уживо';

  @override
  String get onDevice => 'На уређају';

  @override
  String get apiUrl => 'API URL';

  @override
  String get enterSttHttpEndpoint => 'Унесите STT HTTP крајњу тачку';

  @override
  String get websocketUrl => 'WebSocket URL';

  @override
  String get enterLiveSttWebsocket => 'Унесите вашу уживо STT WebSocket крајњу тачку';

  @override
  String get apiKey => 'API кључ';

  @override
  String get enterApiKey => 'Унесите ваш API кључ';

  @override
  String get storedLocallyNeverShared =>
      'API кључ се чува на овом телефону и шаље вашем пружаоцу услуге транскрипције.';

  @override
  String get host => 'Хост';

  @override
  String get port => 'Порт';

  @override
  String get advanced => 'Напредно';

  @override
  String get configuration => 'Конфигурација';

  @override
  String get requestConfiguration => 'Конфигурација захтева';

  @override
  String get responseSchema => 'Шема одговора';

  @override
  String get modified => 'Измењено';

  @override
  String get resetRequestConfig => 'Ресетуј конфигурацију захтева на подразумевану';

  @override
  String get logs => 'Дневници';

  @override
  String get logsCopied => 'Дневници су копирани';

  @override
  String get noLogsYet => 'Још нема евиденција. Снимите нешто да видите захтеве вашем добављачу транскрипције.';

  @override
  String deviceUsesCodec(String device, String reason) {
    return '$device снима у формату који овај добављач не може да чита ($reason), па ће уместо тога бити коришћена Omi транскрипција.';
  }

  @override
  String get omiTranscription => 'Omi препознавање говора';

  @override
  String get instantSpeakerLabels => 'Тренутне ознаке говорника';

  @override
  String get languageTranslation => 'Превод на 100+ језика';

  @override
  String get autoLanguageDetection => 'Аутоматска детекција језика';

  @override
  String get saveChanges => 'Сачувај измене';

  @override
  String get resetToDefault => 'Ресетуј на подразумевано';

  @override
  String get viewTemplate => 'Приказ шаблона';

  @override
  String get trySomethingLike => 'Покушајте нешто као…';

  @override
  String get tryIt => 'Покушај';

  @override
  String get creatingPlan => 'Прављење плана';

  @override
  String get developingLogic => 'Развој логике';

  @override
  String get designingApp => 'Дизајнирање апликације';

  @override
  String get generatingIconStep => 'Прављење иконе';

  @override
  String get finalTouches => 'Финалне дораде';

  @override
  String get processing => 'Обрада';

  @override
  String get features => 'Функције';

  @override
  String get creatingYourApp => 'Прављење ваше апликације…';

  @override
  String get generatingIcon => 'Прављење иконе…';

  @override
  String get whatShouldWeMake => 'Шта би требало да направимо?';

  @override
  String get appName => 'Име апликације';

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
  String get tailoredConversationSummaries => 'Прилагођени резимеи разговора';

  @override
  String get customChatbotPersonality => 'Прилагођена личност чатбота';

  @override
  String get makePublic => 'Направи јавно';

  @override
  String get anyoneCanDiscover => 'Свако може открити вашу апликацију';

  @override
  String get onlyYouCanUse => 'Само ви можете користити ову апликацију';

  @override
  String get paidApp => 'Плаћена апликација';

  @override
  String get usersPayToUse => 'Корисници плаћају за коришћење ваше апликације';

  @override
  String get freeForEveryone => 'Слободно за све';

  @override
  String get perMonthLabel => '/ месец';

  @override
  String get creating => 'Прављење…';

  @override
  String get createApp => 'Направи апликацију';

  @override
  String get searchingForDevices => 'Претраживање уређаја';

  @override
  String devicesFoundNearby(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'уређаја',
      one: 'уређај',
    );
    return '$count $_temp0 у близини';
  }

  @override
  String get pairingSuccessful => 'Повезани сте!';

  @override
  String errorConnectingAppleWatch(String error) {
    return 'Грешка при повезивању на Apple Watch: $error';
  }

  @override
  String get dontShowAgain => 'Не приказуј поново';

  @override
  String get iUnderstand => 'Разумем';

  @override
  String get enableBluetooth => 'Омогући Bluetooth';

  @override
  String get bluetoothNeeded =>
      'Omi треба Bluetooth да би се повезао на вашу носиву. Омогућите Bluetooth и покушајте поново.';

  @override
  String get contactSupport => 'Контактирајте подршку?';

  @override
  String get connectLater => 'Повежи се касније';

  @override
  String get grantPermissions => 'Додели дозволе';

  @override
  String get backgroundActivity => 'Позадинска активност';

  @override
  String get backgroundActivityDesc =>
      'Omi може да настави снимање када је екран искључен или када користите другу апликацију.';

  @override
  String get locationAccess => 'Приступ локацији';

  @override
  String get locationAccessDesc => 'Да би Omi могао да забележи где су се ваши разговори одвијали.';

  @override
  String get notifications => 'Обавештења';

  @override
  String get notificationsDesc =>
      'Да би вам Omi могао да шаље сажетке разговора, подсетнике за задатке и одговоре из ваших апликација.';

  @override
  String get locationServiceDisabled => 'Услуга локације је онемогућена';

  @override
  String get locationServiceDisabledDesc => 'Услуге локације су искључене на овом уређају. Укључите их у Подешавањима.';

  @override
  String get backgroundLocationDenied => 'Приступ позадинској локацији је одбијен';

  @override
  String get backgroundLocationDeniedDesc =>
      'Молим вас идите на подешавања уређаја и постављање дозволе за локацију на \"Увек дозволи\"';

  @override
  String get lovingOmi => 'Волиш ли Omi?';

  @override
  String get maybeLater => 'Можда касније';

  @override
  String get speechProfileIntro => 'Omi треба да научи твоје циљеве и твој глас. Касније ћеш моћи да га мењаш.';

  @override
  String get getStarted => 'Почни';

  @override
  String get allDone => 'Све је завршено!';

  @override
  String get skipThisQuestion => 'Прескочи ово питање';

  @override
  String get skipForNow => 'Прескочи за сада';

  @override
  String get connectionError => 'Грешка при повезивању';

  @override
  String get connectionErrorDesc =>
      'Не могу да се повежем на сервер. Молим вас проверите интернет везу и покушајте поново.';

  @override
  String get invalidRecordingMultipleSpeakers => 'Неважећи снимак открит';

  @override
  String get multipleSpeakersDesc =>
      'Чини се да су у снимку мултипли говорници. Молим вас уверите се да сте на тихој локацији и покушајте поново.';

  @override
  String get discardedOnlyRecording => 'That recording was too short or empty to keep.';

  @override
  String get tooShortDesc => 'Нема довољно говора открит. Молим вас говорите више и покушајте поново.';

  @override
  String get invalidRecordingDesc => 'Молим вас уверите се да говорите најмање 5 секунди и не више од 90.';

  @override
  String get areYouThere => 'Да ли си ту?';

  @override
  String get noSpeechDesc =>
      'Нисмо могли открит говор. Молим вас уверите се да говорите најмање 10 секунди и не више од 3 минута.';

  @override
  String get connectionLost => 'Веза је потргана';

  @override
  String get connectionLostDesc => 'Веза је прекинута. Молим вас проверите интернет везу и покушајте поново.';

  @override
  String get tryAgain => 'Покушај поново';

  @override
  String get connectOmiOmiGlass => 'Повежи Omi / OmiGlass';

  @override
  String get continueWithoutDevice => 'Наставите без уређаја';

  @override
  String get permissionsRequired => 'Дозволе су обавезне';

  @override
  String get permissionsRequiredDesc =>
      'Ова апликација треба Bluetooth и дозволе за локацију да функционише правилно. Молим вас омогућите их у подешавањима.';

  @override
  String get openSettings => 'Отвори подешавања';

  @override
  String get whatsYourName => 'Како се зовеш?';

  @override
  String get speakTranscribeSummarize => 'Ви говорите. Omi бележи.';

  @override
  String get signInWithApple => 'Пријави се са Apple-ом';

  @override
  String get signInWithGoogle => 'Пријави се са Google-ом';

  @override
  String get byContinuingAgree => 'Наставком, слажеш се са нашим ';

  @override
  String get termsOfUse => 'Условима коришћења';

  @override
  String get omiYourAiCompanion => 'Omi – Твој AI пратилац';

  @override
  String get captureEveryMoment => 'Omi бележи ваше разговоре и уместо вас\nпише резиме и задатке.';

  @override
  String get appleWatchSetup => 'Apple Watch подешавање';

  @override
  String get permissionRequestedExclaim => 'Назад на ваш Apple Watch';

  @override
  String get microphonePermission => 'Дозволите Omi да вас чује';

  @override
  String get permissionGrantedNow => 'Отворите Omi на вашем Apple Watch-у, па додирните „Настави\" овде.';

  @override
  String get needMicrophonePermission =>
      'Omi треба приступ микрофону да би снимао разговоре. Додирните „Настави\", па изаберите да ли ћете дозволити приступ на вашем iPhone-у. Ако се Omi затвори на сату, отворите га поново.';

  @override
  String get grantPermissionButton => 'Настави';

  @override
  String get needHelp => 'Требаш помоћ?';

  @override
  String get troubleshootingSteps =>
      'Инсталирајте и отворите Omi на сату. Дозволите приступ микрофону ако желите да снимате. Ако се апликација затвори, отворите је поново. Затим додирните „Настави\" на iPhone-у.';

  @override
  String get recordingStartedSuccessfully => 'Снимање је успешно почело!';

  @override
  String get permissionNotGrantedYet =>
      'Omi и даље треба приступ микрофону. Проверите подешавања, па поново отворите Omi на сату.';

  @override
  String get errorRequestingPermission => 'Нисмо могли да затражимо приступ микрофону. Покушајте поново.';

  @override
  String get errorStartingRecording => 'Нисмо могли да проверимо везу са Apple Watch-ом. Покушајте поново.';

  @override
  String get selectPrimaryLanguage => 'Одаберите свој примарни језик';

  @override
  String get languageBenefits => 'Omi ће записати оно што кажете и направити сажетке и сећања на овом језику.';

  @override
  String get whatsYourPrimaryLanguage => 'Који је твој примарни језик?';

  @override
  String get selectYourLanguage => 'Одаберите свој језик';

  @override
  String get actionItemsTitle => 'Задаци';

  @override
  String get actionItemsDescription => 'Нажми да уредиш • Дуго притисни да одабереш • Повуци за акције';

  @override
  String get tabToDo => 'За-рађивања';

  @override
  String get tabDone => 'Завршено';

  @override
  String get tabOld => 'Старо';

  @override
  String get emptyTodoMessage => '🎉 Све је завршено!\nНема задатака на чекању';

  @override
  String get emptyDoneMessage => 'Нема завршених ставки';

  @override
  String get emptyOldMessage => '✅ Нема старих задатака';

  @override
  String get noItems => 'Нема ставки';

  @override
  String get actionItemMarkedIncomplete => 'Задатак је означен као незавршен';

  @override
  String get actionItemCompleted => 'Задатак је завршен';

  @override
  String get deleteActionItemTitle => 'Избриши задатак';

  @override
  String get deleteActionItemMessage => 'Обрисати овај задатак?';

  @override
  String get deleteSelectedItemsTitle => 'Избриши одабране ставке';

  @override
  String deleteSelectedItemsMessage(int count, String s) {
    return 'Обрисати $count одабраних задатака$s?';
  }

  @override
  String actionItemDeletedResult(String description) {
    return 'Задатак \"$description\" је избрисан';
  }

  @override
  String itemsDeletedResult(int count, String s) {
    return '$count задатак$s је избрисан';
  }

  @override
  String get failedToDeleteItem => 'Не могу да избришем задатак';

  @override
  String get failedToDeleteItems => 'Не могу да избришем ставке';

  @override
  String get failedToDeleteSomeItems => 'Не могу да избришем неке ставке';

  @override
  String get welcomeActionItemsTitle => 'Спреман за задатке';

  @override
  String get welcomeActionItemsDescription =>
      'Твој AI ће аутоматски извлачити задатке из твојих разговора. Они ће се појавити овде када буду креирани.';

  @override
  String get autoExtractionFeature => 'Аутоматски извучено из разговора';

  @override
  String get editSwipeFeature => 'Нажми да уредиш, повуци да завршиш или избришеш';

  @override
  String itemsSelected(int count) {
    return '$count одабрано';
  }

  @override
  String get selectAll => 'Одаберите све';

  @override
  String get deleteSelected => 'Избриши одабрано';

  @override
  String get searchMemories => 'Претражи сећања';

  @override
  String get memoryDeleted => 'Сећање је избрисано';

  @override
  String get memoryHistoryPartial => 'Део историје сећања није доступан. Приказује се до сада примљена историја.';

  @override
  String get memoryHistory => 'Историја';

  @override
  String get recordingWithYourPhone => 'Снима се телефоном';

  @override
  String get wrapUp => 'Заврши';

  @override
  String get recordingDiscarded => 'Снимак одбачен';

  @override
  String get undo => 'Врати';

  @override
  String get noMemoriesYet => 'Нема сећања';

  @override
  String get noAutoMemories => 'Нема аутоматски извучених сећања';

  @override
  String get noManualMemories => 'Нема ручно додатих сећања';

  @override
  String get noMemoriesInCategories => 'Нема сећања у овим категоријама';

  @override
  String get noMemoriesFound => 'Нема пронађених сећања';

  @override
  String get addFirstMemory => 'Додај своје прво сећање';

  @override
  String get clearMemoryTitle => 'Очисти Omi-јево сећање';

  @override
  String get clearMemoryMessage => 'Све ваше успомене биће обрисане. Ово не може бити опозвано.';

  @override
  String get clearMemoryButton => 'Очисти сећање';

  @override
  String get memoryClearedSuccess => 'Omi-јево сећање о теби је очишћено';

  @override
  String get noMemoriesToDelete => 'Нема сећања за брисање';

  @override
  String get createMemoryTooltip => 'Направи ново сећање';

  @override
  String get createActionItemTooltip => 'Направи нов задатак';

  @override
  String get memoryManagement => 'Управљање сећањем';

  @override
  String get filterMemories => 'Филтрирај сећања';

  @override
  String totalMemoriesCount(int count) {
    return 'Имаш $count укупно сећања';
  }

  @override
  String get publicMemories => 'Јавна сећања';

  @override
  String get privateMemories => 'Приватна сећања';

  @override
  String get makeAllPrivate => 'Направи сва сећања приватна';

  @override
  String get makeAllPublic => 'Направи сва сећања јавна';

  @override
  String get deleteAllMemories => 'Избриши сва сећања';

  @override
  String get allMemoriesPrivateResult => 'Сва сећања су сада приватна';

  @override
  String get allMemoriesPublicResult => 'Сва сећања су сада јавна';

  @override
  String get newMemory => '✨ Ново сећање';

  @override
  String get editMemory => '✏️ Уреди сећање';

  @override
  String get pinAsBaseline => 'Закачи као основу';

  @override
  String get unpinAsBaseline => 'Откачи са основе';

  @override
  String get baselineMemory => 'Основна меморија';

  @override
  String get memoryContentHint => 'Више волим јутарње састанке.';

  @override
  String get failedToSaveMemory => 'Не могу да сачувам. Молим вас проверите везу.';

  @override
  String get saveMemory => 'Сачувај сећање';

  @override
  String get retry => 'Покушај поново';

  @override
  String get createActionItem => 'Направи задатак';

  @override
  String get editActionItem => 'Уреди задатак';

  @override
  String get actionItemDescriptionHint => 'Шта треба да буде урађено?';

  @override
  String get actionItemDescriptionEmpty => 'Опис задатка не може бити празан.';

  @override
  String get actionItemUpdated => 'Задатак је ажуриран';

  @override
  String get failedToUpdateActionItem => 'Не могу да ажурирам задатак';

  @override
  String get actionItemCreated => 'Задатак је креиран';

  @override
  String get failedToCreateActionItem => 'Не могу да направим задатак';

  @override
  String get dueDate => 'Рок';

  @override
  String get time => 'Време';

  @override
  String get addDueDate => 'Додај рок';

  @override
  String get pressDoneToSave => 'Притисни готово да сачуваш';

  @override
  String get pressDoneToCreate => 'Притисни готово да направиш';

  @override
  String get filterAll => 'Све';

  @override
  String get filterSystem => 'О теби';

  @override
  String get filterInteresting => 'Увиди';

  @override
  String get filterManual => 'Ручно';

  @override
  String get completed => 'Завршено';

  @override
  String get markComplete => 'Означи као завршено';

  @override
  String get actionItemDeleted => 'Задатак је избрисан';

  @override
  String get failedToDeleteActionItem => 'Не могу да избришем задатак';

  @override
  String get deleteActionItemConfirmTitle => 'Избриши задатак';

  @override
  String get deleteActionItemConfirmMessage => 'Обрисати овај задатак?';

  @override
  String get appLanguage => 'Језик апликације';

  @override
  String get appInterfaceSectionTitle => 'Интерфејс апликације';

  @override
  String get speechTranscriptionSectionTitle => 'Говор и препознавање';

  @override
  String get languageSettingsHelperText =>
      'Језик апликације мења меније и дугмад. Главни језик утиче на то како се транскрибују ваши снимци.';

  @override
  String get translationNotice => 'Напомена о преводу';

  @override
  String get translationNoticeMessage =>
      'Omi преводи разговоре на твој примарни језик. Ажурирај га у било које време у Подешавањима → Профили.';

  @override
  String get pleaseCheckInternetConnection => 'Молим вас проверите интернет везу и покушајте поново';

  @override
  String get pleaseSelectReason => 'Молим вас одаберите разлог';

  @override
  String get tellUsMoreWhatWentWrong => 'Реци нам више шта је пошло наопако…';

  @override
  String get selectText => 'Одаберите текст';

  @override
  String maximumGoalsAllowed(int count) {
    return 'Максимално $count циљева дозвољено';
  }

  @override
  String get conversationCannotBeMerged => 'Овај разговор се не може обединити (закључан или већ се обединјава)';

  @override
  String get pleaseEnterFolderName => 'Молим вас унесите име фолдера';

  @override
  String get failedToCreateFolder => 'Не могу да направим фолдер';

  @override
  String get failedToUpdateFolder => 'Не могу да ажурирам фолдер';

  @override
  String get folderName => 'Име фолдера';

  @override
  String get descriptionOptional => 'Опис (опционално)';

  @override
  String get failedToDeleteFolder => 'Неуспешно брисање фолдера';

  @override
  String get editFolder => 'Уреди фолдер';

  @override
  String get deleteFolder => 'Обриши фолдер';

  @override
  String get transcriptCopiedToClipboard => 'Транскрипт копиран у привремену меморију';

  @override
  String get summaryCopiedToClipboard => 'Резиме копирано у привремену меморију';

  @override
  String get conversationUrlCouldNotBeShared => 'URL разговора није могао бити дељен.';

  @override
  String get urlCopiedToClipboard => 'URL копиран у привремену меморију';

  @override
  String get exportTranscript => 'Извези транскрипт';

  @override
  String get exportSummary => 'Извези резиме';

  @override
  String get exportButton => 'Извези';

  @override
  String get actionItemsCopiedToClipboard => 'Задаци копирани у привремену меморију';

  @override
  String get summarize => 'Направи резиме';

  @override
  String get generateSummary => 'Генериши резиме';

  @override
  String get conversationNotFoundOrDeleted => 'Разговор није пронађен или је обрисан';

  @override
  String get deleteMemory => 'Обриши меморију';

  @override
  String get thisActionCannotBeUndone => 'Ово не може бити опозвано.';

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
  String get noMemoriesInCategory => 'Нема меморија у овој категорији';

  @override
  String get addYourFirstMemory => 'Додај своју прву меморију';

  @override
  String get firmwareDisconnectUsb => 'Откачи USB';

  @override
  String get firmwareUsbWarning => 'USB веза током ажурирања може оштетити ваш уређај.';

  @override
  String get firmwareBatteryRequirement => 'Батерија изнад 30%';

  @override
  String get firmwareEnsureBattery => 'Уверите се да ваш уређај има 30% батерије.';

  @override
  String get firmwareStableConnection => 'Стабилна веза';

  @override
  String get firmwareConnectWifi => 'Повежите се на WiFi или мобилну мрежу.';

  @override
  String failedToStartUpdate(String error) {
    return 'Неуспешан почетак ажурирања: $error';
  }

  @override
  String get beforeUpdateMakeSure => 'Пре ажурирања, уверите се:';

  @override
  String get confirmed => 'Потврђено!';

  @override
  String get release => 'Издање';

  @override
  String get slideToUpdate => 'Клизи да ажурираш';

  @override
  String copiedToClipboard(String title) {
    return '$title копирано у привремену меморију';
  }

  @override
  String get batteryLevel => 'Ниво батерије';

  @override
  String get charging => 'Пуњење';

  @override
  String get productUpdate => 'Ажурирање производа';

  @override
  String get offline => 'Офлајн';

  @override
  String get available => 'Доступно';

  @override
  String get unpairDeviceDialogTitle => 'Откачи уређај';

  @override
  String get unpairDeviceDialogMessage =>
      'Ово ће откачити уређај како би могао бити повезан на други телефон. Мораћете да идете на Подешавања > Bluetooth и заборавите уређај да бисте завршили процес.';

  @override
  String get unpair => 'Откачи';

  @override
  String get unpairAndForgetDevice => 'Откачи и заборави уређај';

  @override
  String get unknownDevice => 'Непознато';

  @override
  String get unknown => 'Непознато';

  @override
  String get productName => 'Назив производа';

  @override
  String get serialNumber => 'Серијски број';

  @override
  String get connected => 'Повезано';

  @override
  String get privacyPolicyTitle => 'Политика приватности';

  @override
  String get omiSttProvider => 'Omi';

  @override
  String labelCopied(String label) {
    return '$label копиран';
  }

  @override
  String get noApiKeysYet => 'Нема API кључева';

  @override
  String get createKeyToGetStarted => 'Направи кључ да почнеш';

  @override
  String get setWhenConversationsAutoEnd => 'Колико дуго Omi чека у тишини пре него што заврши разговор';

  @override
  String get importDataFromOtherSources => 'Увези податке из других извора';

  @override
  String get debugAndDiagnostics => 'Отклањање грешака и дијагностика';

  @override
  String get autoDeletesAfter3Days => 'Аутоматски briši после 3 дана.';

  @override
  String get helpsDiagnoseIssues => 'Помаже у дијагностици проблема';

  @override
  String get exportStartedMessage => 'Извоз је почео. Ово може потрајати неколико секунди…';

  @override
  String get exportConversationsToJson => 'Извези разговоре у JSON датотеку';

  @override
  String get knowledgeGraphDeletedSuccess => 'Граф знања успешно обрисан';

  @override
  String failedToDeleteGraph(String error) {
    return 'Неуспешно брисање графа: $error';
  }

  @override
  String get connectAiAssistantsToData => 'Повежи AI асистенте са својим подацима';

  @override
  String get realTimeTranscript => 'Транскрипт у реалном времену';

  @override
  String get experimental => 'Експериментално';

  @override
  String get transcriptionDiagnostics => 'Дијагностика транскрипције';

  @override
  String get detailedDiagnosticMessages => 'Детаљне дијагностичке поруке';

  @override
  String get followUpQuestions => 'Додатна питања';

  @override
  String get suggestQuestionsAfterConversations => 'Предложи питања после разговора';

  @override
  String get goalTracker => 'Пратач циљева';

  @override
  String get trackPersonalGoalsOnHomepage => 'Пратите своје личне циљеве на почетној страници';

  @override
  String get actionItemDescriptionCannotBeEmpty => 'Опис задатка не може бити празан';

  @override
  String get saved => 'Сачувано';

  @override
  String get overdue => 'Просрочено';

  @override
  String get failedToUpdateDueDate => 'Неуспешна промена датума завршетка';

  @override
  String get markIncomplete => 'Означи као незавршено';

  @override
  String get editDueDate => 'Уреди датум завршетка';

  @override
  String get setDueDate => 'Постави датум завршетка';

  @override
  String get clearDueDate => 'Очисти датум завршетка';

  @override
  String get failedToClearDueDate => 'Неуспешно брисање датума завршетка';

  @override
  String get mondayAbbr => 'Пон';

  @override
  String get tuesdayAbbr => 'Уто';

  @override
  String get wednesdayAbbr => 'Сре';

  @override
  String get thursdayAbbr => 'Чет';

  @override
  String get fridayAbbr => 'Пет';

  @override
  String get saturdayAbbr => 'Суб';

  @override
  String get sundayAbbr => 'Нед';

  @override
  String get howDoesItWork => 'Како функционише?';

  @override
  String get sdCardSyncDescription => 'SD картица синхронизација ће увести твоје меморије са SD картице у апликацију';

  @override
  String get checksForAudioFiles => 'Проверава звучне датотеке на SD картици';

  @override
  String get omiSyncsAudioFiles => 'Omi затим синхронизује звучне датотеке са сервером';

  @override
  String get serverProcessesAudio => 'Сервер обрађује звучне датотеке и прави меморије';

  @override
  String get youreAllSet => 'Све си спремна!';

  @override
  String get startUsingOmi => 'Почни користити Omi';

  @override
  String get back => 'Назад';

  @override
  String get keyboardShortcuts => 'Пречице за тастатуру';

  @override
  String get toggleControlBar => 'Пребаци контролну траку';

  @override
  String get pressKeys => 'Притисни дугмиће…';

  @override
  String get cmdRequired => '⌘ обавезно';

  @override
  String get invalidKey => 'Неважећи дугме';

  @override
  String get space => 'Размак';

  @override
  String get search => 'Претрага';

  @override
  String get searchPlaceholder => 'Претрага';

  @override
  String get untitledConversation => 'Разговор без наслова';

  @override
  String countRemaining(String count) {
    return '$count преостало';
  }

  @override
  String get addGoal => 'Додај циљ';

  @override
  String get editGoal => 'Уреди циљ';

  @override
  String get icon => 'Икона';

  @override
  String get goalTitle => 'Наслов циља';

  @override
  String get current => 'Тренутно';

  @override
  String get target => 'Циљ';

  @override
  String get saveGoal => 'Сачувај';

  @override
  String get goals => 'Циљеви';

  @override
  String get tapToAddGoal => 'Додирни да додаш циљ';

  @override
  String welcomeBack(String name) {
    return 'Добродошли назад, $name';
  }

  @override
  String get yourConversations => 'Твои разговори';

  @override
  String get reviewAndManageConversations => 'Преглед и управљање твоим заснетим разговорима';

  @override
  String get useMobileAppToCapture => 'Користи своју мобилну апликацију да снимиш аудио';

  @override
  String get showAll => 'Покажи све';

  @override
  String get noTasksForToday => 'Нема задатака за данас.\nПитај Omi за више задатака или направи ручно.';

  @override
  String get dailyScore => 'ДНЕВНА ОЦЕНА';

  @override
  String get searchResults => 'Резултати претраге';

  @override
  String get actionItems => 'Задаци';

  @override
  String get tasksToday => 'Данас';

  @override
  String get tasksTomorrow => 'Сутра';

  @override
  String get tasksNoDeadline => 'Нема крајњег рока';

  @override
  String get tasksLater => 'Касније';

  @override
  String get loadingTasks => 'Учитавање задатака…';

  @override
  String get tasks => 'Задаци';

  @override
  String get swipeTasksToIndent => 'Превуци задатке за увлачење, превлачи између категорија';

  @override
  String get create => 'Направи';

  @override
  String get noTasksYet => 'Нема задатака';

  @override
  String get tasksFromConversationsWillAppear =>
      'Задаци из твоих разговора ће се појавити овде.\nЛикни Направи да додаш један ручно.';

  @override
  String get monthJan => 'Јан';

  @override
  String get monthFeb => 'Феб';

  @override
  String get monthMar => 'Мар';

  @override
  String get monthApr => 'Апр';

  @override
  String get monthMay => 'Мај';

  @override
  String get monthJun => 'Јун';

  @override
  String get monthJul => 'Јул';

  @override
  String get monthAug => 'Авг';

  @override
  String get monthSep => 'Сеп';

  @override
  String get monthOct => 'Окт';

  @override
  String get monthNov => 'Нов';

  @override
  String get monthDec => 'Дец';

  @override
  String get timePM => 'ПМ';

  @override
  String get timeAM => 'АМ';

  @override
  String get actionItemUpdatedSuccessfully => 'Задатак успешно ажуриран';

  @override
  String get actionItemCreatedSuccessfully => 'Задатак успешно направљен';

  @override
  String get actionItemDeletedSuccessfully => 'Задатак успешно обрисан';

  @override
  String get deleteActionItem => 'Обриши задатак';

  @override
  String get deleteActionItemConfirmation => 'Обрисати овај задатак? Ово не може бити опозвано.';

  @override
  String get enterActionItemDescription => 'Унеси опис задатка';

  @override
  String get markAsCompleted => 'Означи као завршено';

  @override
  String get setDueDateAndTime => 'Постави датум и време завршетка';

  @override
  String get reloadingApps => 'Поново учитавање апликација…';

  @override
  String get loadingApps => 'Учитавање апликација…';

  @override
  String get browseInstallCreateApps => 'Прегледај, инсталирај и направи апликације';

  @override
  String get all => 'Све';

  @override
  String get open => 'Отвори';

  @override
  String get install => 'Инсталирај';

  @override
  String get noAppsAvailable => 'Нема доступних апликација';

  @override
  String get unableToLoadApps => 'Неуспешно учитавање апликација';

  @override
  String get tryAdjustingSearchTermsOrFilters => 'Покушај да прилагодиш своје услове претраге или филтере';

  @override
  String get checkBackLaterForNewApps => 'Враћи се касније за нове апликације';

  @override
  String get pleaseCheckInternetConnectionAndTryAgain => 'Молимо проверите своју интернет везу и покушајте поново';

  @override
  String get createNewApp => 'Направи нову апликацију';

  @override
  String get buildSubmitCustomOmiApp => 'Направи и пошаљи своју прилагођену Omi апликацију';

  @override
  String get submittingYourApp => 'Слање твоје апликације…';

  @override
  String get preparingFormForYou => 'Припремам формулар за тебе…';

  @override
  String get appDetails => 'Детаљи апликације';

  @override
  String get paymentDetails => 'Детаљи плаћања';

  @override
  String get previewAndScreenshots => 'Преглед и снимци екрана';

  @override
  String get appCapabilities => 'Могућности апликације';

  @override
  String get aiPrompts => 'AI упите';

  @override
  String get chatPrompt => 'Чат упит';

  @override
  String get chatPromptPlaceholder =>
      'Ти си невероватна апликација, твој посао је да одговориш на упите корисника и учиниш га срећним…';

  @override
  String get conversationPrompt => 'Упит разговора';

  @override
  String get conversationPromptPlaceholder => 'Ти си невероватна апликација, добићеш транскрипт и резиме разговора…';

  @override
  String get notificationScopes => 'Опсезима обавештења';

  @override
  String get appPrivacyAndTerms => 'Приватност и услови апликације';

  @override
  String get makeMyAppPublic => 'Направи моју апликацију јавном';

  @override
  String get submitAppTermsAgreement =>
      'Слањем ове апликације, слажем се са Omi AI условима коришћења и политиком приватности';

  @override
  String get submitApp => 'Пошаљи апликацију';

  @override
  String get needHelpGettingStarted => 'Треба ти помоћ на почетку?';

  @override
  String get clickHereForAppBuildingGuides => 'Лики овде за водиче за прављење апликација и документацију';

  @override
  String get submitAppQuestion => 'Пошаљи апликацију?';

  @override
  String get submitAppPublicDescription =>
      'Твоја апликација ће бити прегледана и направљена јавна. Можеш почети да је користиш одмах, чак и док је у прегледу!';

  @override
  String get submitAppPrivateDescription =>
      'Твоја апликација ће бити прегледана и направљена доступна теби приватно. Можеш почети да је користиш одмах, чак и док је у прегледу!';

  @override
  String get startEarning => 'Почни да зарађиваш! 💰';

  @override
  String get connectStripeOrPayPal => 'Повежи Stripe или PayPal да примиш плаћања за своју апликацију.';

  @override
  String get connectNow => 'Повежи се сада';

  @override
  String get installsCount => 'Инсталације';

  @override
  String get uninstallApp => 'Деинсталирај апликацију';

  @override
  String get subscribe => 'Претплати се';

  @override
  String get dataAccessNotice => 'Обавеза приступа подаципма';

  @override
  String get dataAccessWarning =>
      'Ова апликација ће приступити твоим подаципма. Omi AI није одговоран за начин на који твоји подаци буду коришћени, модификовани или обрисани од стране ове апликације';

  @override
  String get installApp => 'Инсталирај апликацију';

  @override
  String get betaTesterNotice =>
      'Ти си бета тестер за ову апликацију. Она још није јавна. Биће јавна када буде одобрена.';

  @override
  String get appUnderReviewOwner =>
      'Твоја апликација је на прегледу и видљива само теби. Биће јавна када буде одобрена.';

  @override
  String get appRejectedNotice =>
      'Твоја апликација је одбијена. Молимо ажурирај детаље апликације и поново пошаљи на преглед.';

  @override
  String get setupSteps => 'Кораци подешавања';

  @override
  String get setupInstructions => 'Упутства за подешавање';

  @override
  String get integrationInstructions => 'Упутства за интеграцију';

  @override
  String get preview => 'Преглед';

  @override
  String get aboutTheApp => 'О апликацији';

  @override
  String get chatPersonality => 'Личност чата';

  @override
  String get ratingsAndReviews => 'Оцене и отзиви';

  @override
  String get noRatings => 'без оцена';

  @override
  String ratingsCount(String count) {
    return '$count+ оцена';
  }

  @override
  String get errorActivatingApp => 'Грешка при активирању апликације';

  @override
  String get integrationSetupRequired => 'Ако је ово апликација за интеграцију, уверите се да је подешавање завршено.';

  @override
  String get installed => 'Инсталирано';

  @override
  String get appIdLabel => 'ID апликације';

  @override
  String get appNameLabel => 'Назив апликације';

  @override
  String get appNamePlaceholder => 'Моја невероватна апликација';

  @override
  String get pleaseEnterAppName => 'Молимо унеси назив апликације';

  @override
  String get categoryLabel => 'Категорија';

  @override
  String get selectCategory => 'Изабери категорију';

  @override
  String get descriptionLabel => 'Опис';

  @override
  String get appDescriptionPlaceholder =>
      'Моја невероватна апликација је одличнна апликација која чини невероватне ствари. То је најбоља апликација икад!';

  @override
  String get pleaseProvideValidDescription => 'Молимо дај важећи опис';

  @override
  String get appPricingLabel => 'Цена апликације';

  @override
  String get noneSelected => 'Ничего није изабрано';

  @override
  String get appIdCopiedToClipboard => 'ID апликације копиран у привремену меморију';

  @override
  String get appCategoryModalTitle => 'Категорија апликације';

  @override
  String get pricingFree => 'Бесплатно';

  @override
  String get pricingPaid => 'Плаћено';

  @override
  String get loadingCapabilities => 'Учитавање могућности…';

  @override
  String get filterInstalled => 'Инсталирано';

  @override
  String get filterMyApps => 'Моје апликације';

  @override
  String get clearSelection => 'Очисти избор';

  @override
  String get filterCategory => 'Категорија';

  @override
  String get rating4PlusStars => '4+ звезде';

  @override
  String get rating3PlusStars => '3+ звезде';

  @override
  String get rating2PlusStars => '2+ звезде';

  @override
  String get rating1PlusStars => '1+ звезда';

  @override
  String get filterRating => 'Оцена';

  @override
  String get filterCapabilities => 'Могућности';

  @override
  String get noNotificationScopesAvailable => 'Нема доступних опсезима обавештења';

  @override
  String get popularApps => 'Популарне апликације';

  @override
  String get pleaseProvidePrompt => 'Молимо дај упит';

  @override
  String chatWithAppName(String appName) {
    return 'Чатуј са $appName';
  }

  @override
  String get defaultAiAssistant => 'Подразумевани AI асистент';

  @override
  String get readyToChat => '✨ Спреман за чат!';

  @override
  String get connectionNeeded => '🌐 Веза је потребна';

  @override
  String get checkInternetConnection => 'Молимо проверите своју интернет везу';

  @override
  String get wasThisHelpful => 'Да ли је ово помогло?';

  @override
  String get thankYouForFeedback => 'Хвала на повратној информацији!';

  @override
  String get maxFilesUploadError => 'Можеш учитати само 4 датотеке одједном';

  @override
  String get attachedFiles => '📎 Приложене датотеке';

  @override
  String get takePhoto => 'Направи фотографију';

  @override
  String get captureWithCamera => 'Сними са камером';

  @override
  String get selectImages => 'Изабери слике';

  @override
  String get chooseFromGallery => 'Одабери из галерије';

  @override
  String get selectFile => 'Изабери датотеку';

  @override
  String get chooseAnyFileType => 'Одабери било коју врсту датотеке';

  @override
  String get cannotReportOwnMessages => 'Не можеш пријавити своје поруке';

  @override
  String get messageReportedSuccessfully => '✅ Порука успешно пријављена';

  @override
  String get confirmReportMessage => 'Пријавити ову поруку?';

  @override
  String get selectChatAssistant => 'Изабери чат асистента';

  @override
  String get enableMoreApps => 'Омогући више апликација';

  @override
  String get chatCleared => 'Чат је очишћен';

  @override
  String get clearChatTitle => 'Очисти чат?';

  @override
  String get confirmClearChat => 'Обрисати ово ћаскање? Ово не може бити опозвано.';

  @override
  String get copy => 'Копирај';

  @override
  String get share => 'Дели';

  @override
  String get report => 'Пријави';

  @override
  String get microphonePermissionRequired => 'Дозвола за микрофон је потребна за позивање';

  @override
  String get microphonePermissionDenied =>
      'Дозвола за микрофон одбијена. Молимо одобри дозволу у системским подешавањима > Приватност и безбедност > Микрофон.';

  @override
  String failedToCheckMicrophonePermission(String error) {
    return 'Неуспешна проверка дозволе за микрофон: $error';
  }

  @override
  String get failedToTranscribeAudio => 'Неуспешна транскрипција аудиа';

  @override
  String get transcribing => 'Транскрибовање…';

  @override
  String get discardedConversation => 'Одбачени разговор';

  @override
  String get at => 'у';

  @override
  String get from => 'од';

  @override
  String get copied => 'Копирано';

  @override
  String get copyLink => 'Копирај везу';

  @override
  String get hideTranscript => 'Сакриј транскрипт';

  @override
  String get viewTranscript => 'Погледај транскрипт';

  @override
  String get conversationDetails => 'Детаљи разговора';

  @override
  String get transcript => 'Транскрипт';

  @override
  String segmentsCount(int count) {
    return '$count сегмената';
  }

  @override
  String get noTranscriptAvailable => 'Нема доступног транскрипта';

  @override
  String get noTranscriptMessage => 'Овај разговор нема транскрипт.';

  @override
  String get conversationUrlCouldNotBeGenerated => 'URL разговора није могао бити генерисан.';

  @override
  String get failedToGenerateConversationLink => 'Неуспешна генерисање везе разговора';

  @override
  String get failedToGenerateShareLink => 'Неуспешна генерисање везе за дељење';

  @override
  String get reloadingConversations => 'Поново учитавање разговора…';

  @override
  String get user => 'Корисник';

  @override
  String get starred => 'Означено звездом';

  @override
  String get date => 'Датум';

  @override
  String get noResultsFound => 'Нема пронађених резултата';

  @override
  String get tryAdjustingSearchTerms => 'Покушај прилагођавање услова претраге';

  @override
  String get starConversationsToFindQuickly => 'Означи разговоре звездом да их брзо пронађеш овде';

  @override
  String noConversationsOnDate(String date) {
    return 'Нема разговора на дан $date';
  }

  @override
  String get trySelectingDifferentDate => 'Покушај да изабереш другачију датум';

  @override
  String get conversations => 'Разговори';

  @override
  String get chat => 'Чат';

  @override
  String get actions => 'Радње';

  @override
  String get syncAvailable => 'Синхронизација доступна';

  @override
  String get referAFriend => 'Препоручи пријатељу';

  @override
  String get help => 'Помоћ';

  @override
  String get pro => 'Pro';

  @override
  String get upgradeToPro => 'Напредуј на Omi Pro';

  @override
  String get getOmiDevice => 'Добави Omi уређај';

  @override
  String get loadingMemories => 'Учитавање меморија…';

  @override
  String get allMemories => 'Све меморије';

  @override
  String get aboutYou => 'О теби';

  @override
  String get manual => 'Ручно';

  @override
  String get loadingYourMemories => 'Учитавање твоих меморија…';

  @override
  String get createYourFirstMemory => 'Направи своју прву меморију да почнеш';

  @override
  String get tryAdjustingFilter => 'Покушај прилагођавање своје претраге или филтера';

  @override
  String get whatWouldYouLikeToRemember => 'Шта би волео да запамтиш?';

  @override
  String get category => 'Категорија';

  @override
  String get public => 'Јавно';

  @override
  String get transcriptEditLimitReached => 'Овај транскрипт је достигао ограничење измена. Ваша измена није сачувана.';

  @override
  String get failedToSaveCheckConnection => 'Неуспешно чување. Молимо проверите вашу везу.';

  @override
  String get createMemory => 'Направи меморију';

  @override
  String get deleteMemoryConfirmation => 'Обрисати ову успомену? Ово не може бити опозвано.';

  @override
  String get makePrivate => 'Направи приватном';

  @override
  String get total => 'Укупно';

  @override
  String get makeAllMemoriesPrivate => 'Направи све меморије приватним';

  @override
  String get makeAllMemoriesPublic => 'Направи све меморије јавним';

  @override
  String get permanentlyRemoveAllMemories => 'Трајно уклони све меморије из Omi';

  @override
  String get allMemoriesAreNowPrivate => 'Све меморије су сада приватне';

  @override
  String get allMemoriesAreNowPublic => 'Све меморије су сада јавне';

  @override
  String get clearOmisMemory => 'Очисти Omi-јеву меморију';

  @override
  String clearMemoryConfirmation(int count) {
    return 'Све успомене ($count) биће обрисане. Ово не може бити опозвано.';
  }

  @override
  String get omisMemoryCleared => 'Omi-јева меморија о теби је очишћена';

  @override
  String get welcomeToOmi => 'Добродошли у Omi';

  @override
  String get continueWithApple => 'Настави са Apple';

  @override
  String get continueWithGoogle => 'Наставите са Гуглом';

  @override
  String get byContinuingYouAgree => 'Наставком се слажете са нашим ';

  @override
  String get termsOfService => 'Условима коришћења';

  @override
  String get and => ' и ';

  @override
  String get dataAndPrivacy => 'Подацима и приватношћу';

  @override
  String get secureAuthViaAppleId => 'Безбедна аутентификација преко Apple ID';

  @override
  String get secureAuthViaGoogleAccount => 'Безбедна аутентификација преко Google налога';

  @override
  String get whatWeCollect => 'Шта прикупљамо';

  @override
  String get dataCollectionMessage =>
      'Наставком, ваше разговоре, снимке и личне информације ће бити безбедно похрањене на нашим серверима да би вам пружили AI-подржане увиде и омогућили све функције апликације.';

  @override
  String get dataProtection => 'Заштита podataka';

  @override
  String get yourDataIsProtected => 'Ваши подаци су заштићени и регулисани са нашим ';

  @override
  String get pleaseSelectYourPrimaryLanguage => 'Молимо изаберите свој главни језик';

  @override
  String get chooseYourLanguage => 'Изаберите свој језик';

  @override
  String get searchLanguages => 'Претражите језике';

  @override
  String get selectALanguage => 'Изаберите језик';

  @override
  String get tryDifferentSearchTerm => 'Покушајте други термин претраге';

  @override
  String get pleaseEnterYourName => 'Молимо унесите своје име';

  @override
  String get nameMustBeAtLeast2Characters => 'Име мора имати најмање 2 карактера';

  @override
  String get tellUsHowYouWouldLikeToBeAddressed =>
      'Скажите нам како бисте желели да будете названи. Ово помаже да персонализујемо ваше Omi искуство.';

  @override
  String charactersCount(int count) {
    return '$count карактера';
  }

  @override
  String get microphoneAccess => 'Приступ микрофону';

  @override
  String get recordAudioConversations => 'Снимајте аудио разговоре';

  @override
  String get screenRecording => 'Снимање екрана';

  @override
  String get captureSystemAudioFromMeetings => 'Хватајте системски звук са састанака';

  @override
  String get screenRecordingDescription =>
      'Omi треба дозвола за снимање екрана да би хватио системски звук са ваших веб-базираних састанака.';

  @override
  String get accessibility => 'Приступачност';

  @override
  String get detectBrowserBasedMeetings => 'Откријте веб-базиране састанке';

  @override
  String get accessibilityDescription =>
      'Omi треба дозвола за приступачност да би открио када се прикључите Zoom, Meet или Teams sastancima у вашем прегледачу.';

  @override
  String get pleaseWait => 'Молимо чекајте…';

  @override
  String get joinTheCommunity => 'Придружите се заједници!';

  @override
  String get loadingProfile => 'Учитавање профила…';

  @override
  String get profileSettings => 'Поставке профила';

  @override
  String get noEmailSet => 'Нема постављене е-поште';

  @override
  String get userIdCopiedToClipboard => 'ID корисника копиран у клипборд';

  @override
  String get yourInformation => 'Ваше информације';

  @override
  String get setYourName => 'Поставите своје име';

  @override
  String get changeYourName => 'Промените своје име';

  @override
  String get voiceAndPeople => 'Глас и људи';

  @override
  String get teachOmiYourVoice => 'Научите Omi вашем гласу';

  @override
  String get tellOmiWhoSaidIt => 'Скажите Omi ко је то рекао 🗣️';

  @override
  String get payment => 'Плаћање';

  @override
  String get addOrChangeYourPaymentMethod => 'Додајте или промените своју методу плаћања';

  @override
  String get preferences => 'Преференце';

  @override
  String get helpImproveOmiBySharing => 'Помогните да се Omi побољша дељењем анонимизованих аналитичких podataka';

  @override
  String get deleteAccount => 'Обришите налог';

  @override
  String get deleteYourAccountAndAllData => 'Обришите свој налог и све podatke';

  @override
  String get clearLogs => 'Очистите дневнике';

  @override
  String get debugLogsCleared => 'Дебаг дневници очишћени';

  @override
  String get exportConversations => 'Извезите разговоре';

  @override
  String get exportAllConversationsToJson => 'Извезите све своје разговоре у JSON датотеку.';

  @override
  String get conversationsExportStarted =>
      'Извоз разговора почео. Ово може потрајати неколико секунди, молимо чекајте.';

  @override
  String get mcpDescription =>
      'Повежите Omi са другим апликацијама да читате, претражите и управљате својим успоменама и разговорима. Направите кључ да почнете.';

  @override
  String get apiKeys => 'API кључеви';

  @override
  String errorLabel(String error) {
    return 'Грешка: $error';
  }

  @override
  String get noApiKeysFound => 'Нема найдених API кључева. Направите један да почнете.';

  @override
  String get advancedSettings => 'Напредне поставке';

  @override
  String get triggersWhenNewConversationCreated => 'Активира се када се направи нов разговор.';

  @override
  String get triggersWhenNewTranscriptReceived => 'Активира се када се прими нова транскрипција.';

  @override
  String get realtimeAudioBytes => 'Аудио бајтови у реалном времену';

  @override
  String get triggersWhenAudioBytesReceived => 'Активира се када се примају аудио бајтови.';

  @override
  String get everyXSeconds => 'Свих x секунди';

  @override
  String get triggersWhenDaySummaryGenerated => 'Активира се када се генерише дневни резиме.';

  @override
  String get tryLatestExperimentalFeatures => 'Пробајте најновије експерименталне функције од Omi тима.';

  @override
  String get transcriptionServiceDiagnosticStatus => 'Статус дијагнозе услуге транскрипције';

  @override
  String get enableDetailedDiagnosticMessages => 'Омогућите детаљне дијагностичке поруке од услуге транскрипције';

  @override
  String get autoCreateAndTagNewSpeakers => 'Аутоматски направите и означите нове говорнике';

  @override
  String get automaticallyCreateNewPerson => 'Аутоматски направите нову особу када се име открије у транскрипцији.';

  @override
  String get pilotFeatures => 'Пилотне функције';

  @override
  String get pilotFeaturesDescription => 'Ове функције су тестови и подршка није гарантована.';

  @override
  String get suggestFollowUpQuestion => 'Предложи праћење питања';

  @override
  String get saveSettings => 'Сачувај поставке';

  @override
  String get syncingDeveloperSettings => 'Синхронизовање поставки разработнвача…';

  @override
  String get summary => 'Резиме';

  @override
  String get auto => 'Аутоматско';

  @override
  String get noSummaryForApp =>
      'Нема доступног резимеа за ову апликацију. Пробајте другу апликацију за боље резултате.';

  @override
  String get tryAnotherApp => 'Пробајте другу апликацију';

  @override
  String generatedBy(String appName) {
    return 'Генерисано од $appName';
  }

  @override
  String get overview => 'Преглед';

  @override
  String get otherAppResults => 'Резултати других апликација';

  @override
  String get unknownApp => 'Непозната апликација';

  @override
  String get noSummaryAvailable => 'Нема доступног резимеа';

  @override
  String get conversationNoSummaryYet => 'Овај разговор још увек нема резиме.';

  @override
  String get chooseSummarizationApp => 'Изаберите апликацију за резимирање';

  @override
  String setAsDefaultSummarizationApp(String appName) {
    return '$appName је постављена као подразумевана апликација за резимирање';
  }

  @override
  String get letOmiChooseAutomatically => 'Дозволи Omi да аутоматски изабере најбољу апликацију';

  @override
  String get deleteConversationConfirmation => 'Обрисати овај разговор? Ово не може бити опозвано.';

  @override
  String get conversationDeleted => 'Разговор обрисан';

  @override
  String get generatingLink => 'Генерисање веће…';

  @override
  String get editConversation => 'Уредите разговор';

  @override
  String get conversationLinkCopiedToClipboard => 'Веза разговора копирана у клипборд';

  @override
  String get conversationTranscriptCopiedToClipboard => 'Транскрипција разговора копирана у клипборд';

  @override
  String get editConversationDialogTitle => 'Уредите разговор';

  @override
  String get changeTheConversationTitle => 'Промените наслов разговора';

  @override
  String get conversationTitle => 'Наслов разговора';

  @override
  String get enterConversationTitle => 'Унесите наслов разговора…';

  @override
  String get conversationTitleUpdatedSuccessfully => 'Наслов разговора је успешно ажуриран';

  @override
  String get failedToUpdateConversationTitle => 'Неуспешна ажурирања наслова разговора';

  @override
  String get errorUpdatingConversationTitle => 'Грешка при ажурирању наслова разговора';

  @override
  String get settingUp => 'Постављање…';

  @override
  String get startYourFirstRecording => 'Почните ваш први снимак';

  @override
  String get preparingSystemAudioCapture => 'Припремање хватања системског звука';

  @override
  String get reconnecting => 'Поновно повезивање…';

  @override
  String get recordingActive => 'Снимање активно';

  @override
  String get startRecording => 'Почните снимање';

  @override
  String resumingInCountdown(String countdown) {
    return 'Наставља се за ${countdown}s…';
  }

  @override
  String get tapPlayToResume => 'Додирните палај да наставите';

  @override
  String get listeningForAudio => 'Слушање звука…';

  @override
  String get preparingAudioCapture => 'Припремање хватања звука';

  @override
  String get clickToBeginRecording => 'Кликните да почнете снимање';

  @override
  String get translated => 'преведено';

  @override
  String get liveTranscript => 'Директна транскрипција';

  @override
  String segmentsSingular(String count) {
    return '$count сегмент';
  }

  @override
  String segmentsPlural(String count) {
    return '$count сегмената';
  }

  @override
  String get paused => 'Паузирано';

  @override
  String get initializing => 'Иницијализовање…';

  @override
  String get recording => 'Снимање';

  @override
  String microphoneChangedResumingIn(String countdown) {
    return 'Микрофон промењен. Наставља се за ${countdown}s';
  }

  @override
  String get clickPlayToResumeOrStop => 'Кликните палај да наставите или стопирајте да завршите';

  @override
  String get settingUpSystemAudioCapture => 'Постављање хватања системског звука';

  @override
  String get clickToBeginRecordingSystemAudio => 'Кликните да почнете снимање системског звука';

  @override
  String get you => 'Ви';

  @override
  String speakerWithId(String speakerId) {
    return 'Говорник $speakerId';
  }

  @override
  String get translatedByOmi => 'преведено од стране Omi';

  @override
  String get backToConversations => 'Назад на разговоре';

  @override
  String get systemAudio => 'Систем';

  @override
  String get mic => 'Микрофон';

  @override
  String audioInputSetTo(String deviceName) {
    return 'Аудио улаз постављен на $deviceName';
  }

  @override
  String errorSwitchingAudioDevice(String error) {
    return 'Грешка при преласку аудио уређаја: $error';
  }

  @override
  String get selectAudioInput => 'Изаберите аудио улаз';

  @override
  String get loadingDevices => 'Учитавање уређаја…';

  @override
  String get settingsHeader => 'ПОСТАВКЕ';

  @override
  String get plansAndBilling => 'Планови и наплате';

  @override
  String get calendarIntegration => 'Интеграција календара';

  @override
  String get dailySummary => 'Дневни резиме';

  @override
  String get developer => 'Разработнвач';

  @override
  String get about => 'О апликацији';

  @override
  String get selectTime => 'Изаберите време';

  @override
  String get accountGroup => 'Налог';

  @override
  String get signOutQuestion => 'Одјава?';

  @override
  String get signOutConfirmation =>
      'Мораћете поново да се пријавите да бисте видели разговоре. Упарени уређај и подешавања апликације остају на овом телефону.';

  @override
  String get customVocabularyHeader => 'ПРИЛАГОЂЕНИ РЕЧНИК';

  @override
  String get addWordsDescription => 'Додајте речи које Omi требо да препозна при транскрипцији.';

  @override
  String get enterWordsHint => 'Унесите речи (одвојене зарезом)';

  @override
  String get dailySummaryHeader => 'ДНЕВНИ РЕЗИМЕ';

  @override
  String get dailySummaryTitle => 'Дневни резиме';

  @override
  String get dailySummaryDescription => 'Добијте персонализовани резиме разговора вашег дана достављен као обавештење.';

  @override
  String get deliveryTime => 'Време доставе';

  @override
  String get subscription => 'Претплата';

  @override
  String get viewPlansAndUsage => 'Прегледајте планове и употребу';

  @override
  String get viewPlansDescription => 'Управљајте вашом претплатом и видите статистику употребе';

  @override
  String get addOrChangePaymentMethod => 'Додајте или променитеваше методе плаћања';

  @override
  String get displayOptions => 'Опције приказа';

  @override
  String get showMeetingsInMenuBar => 'Приказ састанака у траци менија';

  @override
  String get displayUpcomingMeetingsDescription => 'Приказ предстојећих састанака у траци менија';

  @override
  String get showEventsWithoutParticipants => 'Приказ догађаја без учесника';

  @override
  String get includePersonalEventsDescription => 'Укључи личне догађаје без присутвујућих';

  @override
  String get upcomingMeetings => 'Предстојећи састанци';

  @override
  String get checkingNext7Days => 'Проверавање наредних 7 дана';

  @override
  String get shortcuts => 'Пречице';

  @override
  String get shortcutChangeInstruction => 'Кликните на пречицу да је промените. Притисните Escape да отказете.';

  @override
  String get importDataDescription => 'Увезите податке из других извора';

  @override
  String get exportConversationsDescription => 'Извезите разговоре у JSON';

  @override
  String get exportingConversations => 'Извоз разговора…';

  @override
  String get deleteKnowledgeGraphQuestion => 'Обришите граф знања?';

  @override
  String get connectOmiWithAI => 'Повежите Omi са AI асистентима';

  @override
  String get noAPIKeys => 'Нема API кључева. Направите један да почнете.';

  @override
  String get autoCreateWhenDetected => 'Аутоматски направи када је име открито';

  @override
  String get trackPersonalGoals => 'Пратите личне циљеве на почетној страни';

  @override
  String get endpointURL => 'URL крајне тачке';

  @override
  String get links => 'Веза';

  @override
  String get discordMemberCount => '8000+ чланова на Discord-у';

  @override
  String get userInformation => 'Информације о кориснику';

  @override
  String get capabilities => 'Способности';

  @override
  String get previewScreenshots => 'Прегледајте снимке екрана';

  @override
  String get holdOnPreparingForm => 'Задржите се, припремамо образац за вас';

  @override
  String get bySubmittingYouAgreeToOmi => 'Слањем се слажете са Omi ';

  @override
  String get termsAndPrivacyPolicy => 'Условима и политиком приватности';

  @override
  String get helpsDiagnoseIssuesAutoDeletes =>
      'Помаже да се дијагностикују проблеми. Аутоматски брише се после 3 дана.';

  @override
  String get manageYourApp => 'Управљајте својом апликацијом';

  @override
  String get updatingYourApp => 'Ажурирање ваше апликације';

  @override
  String get fetchingYourAppDetails => 'Преузимање детаља ваше апликације';

  @override
  String get updateAppQuestion => 'Ажурирати апликацију?';

  @override
  String get updateAppConfirmation => 'Измене ће бити објављене када их наш тим прегледа.';

  @override
  String get updateApp => 'Ажурирај апликацију';

  @override
  String get createAndSubmitNewApp => 'Направите и пошаљите нову апликацију';

  @override
  String appsCount(String count) {
    return 'Апликације ($count)';
  }

  @override
  String privateAppsCount(String count) {
    return 'Приватне апликације ($count)';
  }

  @override
  String publicAppsCount(String count) {
    return 'Јавне апликације ($count)';
  }

  @override
  String get no => 'Не';

  @override
  String get subscriptionCancelledSuccessfully =>
      'Претплата је успешно отказана. Остаће активна до краја тренутног периода наплате.';

  @override
  String get failedToCancelSubscription => 'Неуспешно отказивање претплате. Молимо покушајте поново.';

  @override
  String get invalidPaymentUrl => 'Неважећи URL плаћања';

  @override
  String get permissionsAndTriggers => 'Дозволе и активирачи';

  @override
  String get chatFeatures => 'Функције за ћаскање';

  @override
  String get uninstall => 'Деинсталирај';

  @override
  String get installs => 'ИНСТАЛАЦИЈЕ';

  @override
  String get priceLabel => 'ЦЕНА';

  @override
  String get updatedLabel => 'АЖУРИРАНО';

  @override
  String get createdLabel => 'НАПРАВЉЕНО';

  @override
  String get featuredLabel => 'ИСТАКНУТО';

  @override
  String get cancelSubscriptionQuestion => 'Отказати претплату?';

  @override
  String get cancelSubscriptionConfirmation => 'Наставићете да имате приступ до краја вашег тренутног периода наплате.';

  @override
  String get cancelSubscriptionButton => 'Отказати претплату';

  @override
  String get cancelling => 'Отказивање…';

  @override
  String get betaTesterMessage =>
      'Вештаци сте бета тестер за ову апликацију. Није јавна. Биће јавна када буде одобрена.';

  @override
  String get appUnderReviewMessage =>
      'Ваша апликација је на прегледу и видљива је само вама. Биће јавна када буде одобрена.';

  @override
  String get appRejectedMessage =>
      'Ваша апликација је одбијена. Молимо ажурирајте детаље апликације и поново пошаљите на преглед.';

  @override
  String get invalidIntegrationUrl => 'Неважећи URL интеграције';

  @override
  String get tapToComplete => 'Додирни да завршиш';

  @override
  String get invalidSetupInstructionsUrl => 'Неважећи URL упутстава за подешавање';

  @override
  String get pushToTalk => 'Притисни да говориш';

  @override
  String get summaryPrompt => 'Подсетник за резиме';

  @override
  String get pleaseSelectARating => 'Молимо изаберите оцену';

  @override
  String get reviewAddedSuccessfully => 'Преглед је успешно додан 🚀';

  @override
  String get reviewUpdatedSuccessfully => 'Преглед је успешно ажуриран 🚀';

  @override
  String get failedToSubmitReview => 'Неуспешно слање прегледа. Молимо покушајте поново.';

  @override
  String get addYourReview => 'Додајте своју рецензију';

  @override
  String get editYourReview => 'Уредите своју рецензију';

  @override
  String get writeAReviewOptional => 'Напишите прегледа (опционално)';

  @override
  String get submitReview => 'Пошаљи преглед';

  @override
  String get updateReview => 'Ажурирај преглед';

  @override
  String get yourReview => 'Ваш преглед';

  @override
  String get anonymousUser => 'Анониман корисник';

  @override
  String get issueActivatingApp => 'Дошло је до проблема при активирању ове апликације. Молимо покушајте поново.';

  @override
  String get dataAccessNoticeDescription =>
      'Ова апликација ће приступити вашим подацима. Omi AI није одговоран за то како ваши подаци буду коришћени, измењени или избрисани од стране ове апликације';

  @override
  String get copyUrl => 'Копирај URL';

  @override
  String get txtFormat => 'TXT';

  @override
  String get pdfFormat => 'PDF';

  @override
  String get weekdayMon => 'Пон';

  @override
  String get weekdayTue => 'Ут';

  @override
  String get weekdayWed => 'Сре';

  @override
  String get weekdayThu => 'Чет';

  @override
  String get weekdayFri => 'Пет';

  @override
  String get weekdaySat => 'Суб';

  @override
  String get weekdaySun => 'Нед';

  @override
  String serviceIntegrationComingSoon(String serviceName) {
    return '$serviceName интеграција ускоро';
  }

  @override
  String alreadyExportedTo(String platform) {
    return 'Већ извезено на $platform';
  }

  @override
  String get anotherPlatform => 'другу платформу';

  @override
  String pleaseAuthenticateWithService(String serviceName) {
    return 'Молимо аутентификујте са $serviceName у Поставке > Интеграције задатака';
  }

  @override
  String addingToService(String serviceName) {
    return 'Додавање у $serviceName…';
  }

  @override
  String addedToService(String serviceName) {
    return 'Додано у $serviceName';
  }

  @override
  String failedToAddToService(String serviceName) {
    return 'Неуспешно додавање у $serviceName';
  }

  @override
  String get permissionDeniedForAppleReminders => 'Дозвола одбијена за Apple подсетнике';

  @override
  String failedToCreateApiKey(String error) {
    return 'Неуспешно стварање API кључа провајдера: $error';
  }

  @override
  String get createAKey => 'Направите кључ';

  @override
  String get apiKeyRevokedSuccessfully => 'API кључ је успешно опозван';

  @override
  String failedToRevokeApiKey(String error) {
    return 'Неуспешно опозивање API кључа: $error';
  }

  @override
  String get omiApiKeys => 'Omi API кључеви';

  @override
  String get apiKeysDescription =>
      'API кључеви се користе за аутентификацију када ваша апликација комуницира са Omi серверу. Дозвољавају вашој апликацији да прави успомене и безбедно приступа другим Omi услугама.';

  @override
  String get aboutOmiApiKeys => 'О Omi API кључевима';

  @override
  String get yourNewKey => 'Ваш нов кључ:';

  @override
  String get copyToClipboard => 'Копирај у клипборд';

  @override
  String get pleaseCopyKeyNow => 'Молимо копирајте сада и запишите га на безбедном месту. ';

  @override
  String get willNotSeeAgain => 'Нећете моћи да га видите поново.';

  @override
  String get revokeKey => 'Опозови кључ';

  @override
  String get revokeApiKeyQuestion => 'Опозови API кључ?';

  @override
  String get revokeApiKeyWarning => 'Апликације које користе овај кључ губе приступ API-ју. Ово не може бити опозвано.';

  @override
  String get revoke => 'Опозови';

  @override
  String get whatWouldYouLikeToCreate => 'Шта би ли желели да направите?';

  @override
  String get createAnApp => 'Направите апликацију';

  @override
  String get itemApp => 'Апликација';

  @override
  String keepItemPublic(String item) {
    return 'Držite $item јавно';
  }

  @override
  String makeItemPublicQuestion(String item) {
    return 'Направити $item јавно?';
  }

  @override
  String makeItemPrivateQuestion(String item) {
    return 'Направити $item приватно?';
  }

  @override
  String makeItemPublicExplanation(String item) {
    return 'Ако направите $item јавно, може га користити свако';
  }

  @override
  String makeItemPrivateExplanation(String item) {
    return 'Ако направите $item приватно сада, престаће да ради за све и биће видљиво само вама';
  }

  @override
  String get manageApp => 'Управљај апликацијом';

  @override
  String deleteItemTitle(String item) {
    return 'Обришите $item';
  }

  @override
  String deleteItemQuestion(String item) {
    return 'Обришите $item?';
  }

  @override
  String deleteItemConfirmation(String item) {
    return '$item ће бити обрисана. Ово не може бити опозвано.';
  }

  @override
  String get revokeKeyQuestion => 'Опозови кључ?';

  @override
  String revokeKeyConfirmation(String keyName) {
    return 'Све што користи \"$keyName\" губи приступ. Ово не може бити опозвано.';
  }

  @override
  String get createNewKey => 'Направи нов кључ';

  @override
  String get keyNameHint => 'нпр., Claude Desktop';

  @override
  String get pleaseEnterAName => 'Молимо унесите име.';

  @override
  String failedToCreateKeyWithError(String error) {
    return 'Неуспешно стварање кључа: $error';
  }

  @override
  String get failedToCreateKeyTryAgain => 'Неуспешно стварање кључа. Молимо покушајте поново.';

  @override
  String get keyCreated => 'Кључ направљен';

  @override
  String get keyCreatedMessage => 'Ваш нов кључ је направљен. Молимо копирајте сада. Нећете моћи да га видите поново.';

  @override
  String get keyWord => 'Кључ';

  @override
  String get externalAppAccess => 'Приступ外ње апликације';

  @override
  String get externalAppAccessDescription =>
      'Следеће инсталиране апликације имају外не интеграције и могу приступити вашим подацима, као што су разговори и успомене.';

  @override
  String get noExternalAppsHaveAccess => 'Нема外њих апликација које имају приступ вашим подацима.';

  @override
  String get maximumSecurityE2ee => 'Максимална безбедност (E2EE)';

  @override
  String get importantTradeoffs => 'Важна одступања:';

  @override
  String get e2eeTradeoff1 => '• Неке функције као што су外не интеграције апликација могу бити онемогућене.';

  @override
  String get e2eeTradeoff2 => '• Ако изгубите своју лозинку, ваши подаци не могу бити повраћени.';

  @override
  String get featureComingSoon => 'Ова функција ускоро долази!';

  @override
  String get migrationInProgressMessage => 'Миграција у току. Не можете променити ниво заштите док се не заврши.';

  @override
  String get migrationFailed => 'Миграција неуспешна';

  @override
  String migratingFromTo(String source, String target) {
    return 'Миграција са $source на $target';
  }

  @override
  String objectsCount(String processed, String total) {
    return '$processed / $total објеката';
  }

  @override
  String get secureEncryption => 'Безбедна криптција';

  @override
  String get endToEndEncryption => 'Криптирање од краја до краја';

  @override
  String get dataAlwaysEncrypted =>
      'Без обзира на ниво, ваши подаци су увек криптовани у мирујућем стању и у транзиту.';

  @override
  String get readOnlyScope => 'Само читање';

  @override
  String get fullAccessScope => 'Потпун приступ';

  @override
  String get readScope => 'Читај';

  @override
  String get writeScope => 'Напиши';

  @override
  String get apiKeyCreated => 'API кључ направљен!';

  @override
  String get saveKeyWarning => 'Сачувај овај кључ сада! Нећеш моћи да га видиш поново.';

  @override
  String get yourApiKey => 'ВАШ API КЉУЧ';

  @override
  String get tapToCopy => 'Додирни да копираш';

  @override
  String get copyKey => 'Копирај кључ';

  @override
  String get createApiKey => 'Направи API кључ';

  @override
  String get accessDataProgrammatically => 'Приступи својим подацима програмски';

  @override
  String get keyNameLabel => 'ИМЕ КЉУЧА';

  @override
  String get keyNamePlaceholder => 'нпр., Моја интеграција апликације';

  @override
  String get permissionsLabel => 'ДОЗВОЛЕ';

  @override
  String get permissionsInfoNote => 'R = Читај, W = Напиши. Подразумева се само читање ако ничего нису означено.';

  @override
  String get developerApi => 'Developer API';

  @override
  String get createAKeyToGetStarted => 'Направи кључ да почнеш';

  @override
  String errorWithMessage(String error) {
    return 'Грешка: $error';
  }

  @override
  String get omiTraining => 'Omi обука';

  @override
  String get trainingDataProgram => 'Програм обучних podataka';

  @override
  String get getOmiUnlimitedFree => 'Добијте Omi Pro бесплатно доприносећи своје податке за обуку AI модела.';

  @override
  String get trainingDataBullets => '• Ваши подаци помажу да се побољшају AI модели\n• Само неосетљиви подаци се деле';

  @override
  String get learnMoreAtOmiTraining => 'Сазнајте више на omi.me/training';

  @override
  String get agreeToContributeData => 'Разумем и слажем се да допринесем своје податке за обуку AI модела';

  @override
  String get submitRequest => 'Пошаљи захтев';

  @override
  String get thankYouRequestUnderReview => 'Хвала! Ваш захтев је на прегледу. Обавестићемо вас када буде одобрен.';

  @override
  String planRemainsActiveUntil(String date) {
    return 'Ваш план остаје активан до $date. После тога, изгубићете приступ вашим неограниченим функцијама.';
  }

  @override
  String get confirmCancellation => 'Потврди отказивање';

  @override
  String get keepMyPlan => 'Задржи мој план';

  @override
  String get subscriptionSetToCancel => 'Ваша претплата је постављена да се отказе на крају периода.';

  @override
  String get switchedToOnDevice => 'Пребачена на транскрипцију на уређају';

  @override
  String get couldNotSwitchToFreePlan => 'Не могу да пребродам на бесплатни план. Молим вас, покушајте поново.';

  @override
  String get couldNotLoadPlans => 'Не могу да учитам доступне планове. Молим вас, покушајте поново.';

  @override
  String get selectedPlanNotAvailable => 'Изабрани план није доступан. Молим вас, покушајте поново.';

  @override
  String get upgradeToAnnualPlan => 'Надгради на годишњи план';

  @override
  String get importantBillingInfo => 'Важне информације о наплати:';

  @override
  String get monthlyPlanContinues => 'Ваш тренутни месечни план ће се наставити до краја вашег периода наплате';

  @override
  String get paymentMethodCharged =>
      'Ваш постојећи начин плаћања ће бити аутоматски наплаћен када се ваш месечни план заврши';

  @override
  String get annualSubscriptionStarts => 'Ваша 12-месечна годишња претплата ће почети аутоматски после наплате';

  @override
  String get thirteenMonthsCoverage => 'Добићете укупно 13 месеци покривености (тренутни месец + 12 месеци годишње)';

  @override
  String get confirmUpgrade => 'Потврди надградњу';

  @override
  String get confirmPlanChange => 'Потврди промену плана';

  @override
  String get confirmAndProceed => 'Потврди и настави';

  @override
  String get upgradeScheduled => 'Надградња је заказана';

  @override
  String get changePlan => 'Промени план';

  @override
  String get upgradeAlreadyScheduled => 'Ваша надградња на годишњи план је већ заказана';

  @override
  String get youAreOnUnlimitedPlan => 'Налазите се на плану Без ограничења.';

  @override
  String planEndedOn(String date) {
    return 'Ваш план је завршио дана $date.\nПретплатите се поново - одмах ћемо вас наплатити за нов период наплате.';
  }

  @override
  String yourPlanEndsOn(String plan, String date) {
    return 'Твој план $plan се завршава $date.';
  }

  @override
  String resubscribeNowNoChargeUntil(String date) {
    return 'Претплатите се поново да бисте задржали своје предности - никаква наплата до $date.';
  }

  @override
  String planSetToCancelOn(String date) {
    return 'Ваш план је подешен да буде отказан дана $date.\nПретплатите се поново да бисте задржали своје предности - никаква наплата до $date.';
  }

  @override
  String get annualPlanStartsAutomatically => 'Ваш годишњи план ће почети аутоматски када се ваш месечни план заврши.';

  @override
  String yourPlanWillRenewOn(String plan, String date) {
    return 'Твој план $plan ће се обновити $date.';
  }

  @override
  String planRenewsOn(String date) {
    return 'Ваш план се обнављa дана $date.';
  }

  @override
  String get unlimitedConversations => 'Неограничене разговоре';

  @override
  String get askOmiAnything => 'Питај Omi било шта о својој животу';

  @override
  String get unlockOmiInfiniteMemory => 'Неограничене успомене';

  @override
  String get youreOnAnnualPlan => 'Налазите се на годишњем плану';

  @override
  String get alreadyBestValuePlan => 'Већ имате план са најбољом вредношћу. Никаква промена није потребна.';

  @override
  String get unableToLoadPlans => 'Није могуће учитати планове';

  @override
  String get checkConnectionTryAgain => 'Проверите везу и покушајте поново.';

  @override
  String get useFreePlan => 'Користи бесплатни план';

  @override
  String get continueText => 'Настави';

  @override
  String get checkoutExistingSubscription =>
      'Већ имате претплату. Управљајте постојећом претплатом уместо покретања нове.';

  @override
  String get resubscribeFirstToChangePlans => 'Прво се поново претплати да промениш план.';

  @override
  String get resubscribe => 'Претплати се поново';

  @override
  String get couldNotOpenPaymentSettings => 'Не могу да отворим postavke плаћања. Молим вас, покушајте поново.';

  @override
  String get managePaymentMethod => 'Управљај начином плаћања';

  @override
  String get cancelSubscription => 'Отакажи претплату';

  @override
  String endsOnDate(String date) {
    return 'Завршава се дана $date';
  }

  @override
  String get active => 'Активна';

  @override
  String get freePlan => 'Бесплатни план';

  @override
  String get configure => 'Конфигуриши';

  @override
  String get privacyInformation => 'Информације о приватности';

  @override
  String get yourPrivacyMattersToUs => 'Твоја приватност је важна нама';

  @override
  String get whatWeTrack => 'Шта ми пратимо';

  @override
  String get anonymityAndPrivacy => 'Аноним и приватност';

  @override
  String get optInAndOptOutOptions => 'Опције за укупну поард и одустајање';

  @override
  String get ourCommitment => 'Наша обавеза';

  @override
  String get password => 'Лозинка';

  @override
  String get saveCredentials => 'Сачувај акредитиве';

  @override
  String get clearCredentials => 'Обриши акредитиве';

  @override
  String summaryGeneratedForDate(String date) {
    return 'Резиме генерисано за $date';
  }

  @override
  String get failedToGenerateSummaryCheckConversations =>
      'Неуспешно генерисање резимеа. Пажите да имате разговоре за тај дан.';

  @override
  String get summaryNotFound => 'Резиме није пронађен';

  @override
  String get yourDaysJourney => 'Путовање вашег дана';

  @override
  String get highlights => 'Истицања';

  @override
  String get unresolvedQuestions => 'Неразрешена питања';

  @override
  String get decisions => 'Одлуке';

  @override
  String get learnings => 'Учења';

  @override
  String get autoDeletesAfterThreeDays => 'Аутоматски брише после 3 дана.';

  @override
  String get knowledgeGraphDeletedSuccessfully => 'Граф знања је успешно обрисан';

  @override
  String get exportStartedMayTakeFewSeconds => 'Извоз је почео. Ово може да потраје неколико секунди…';

  @override
  String get configureDailySummaryDigest => 'Конфигуриши свој дневни резиме задатака';

  @override
  String accessesDataTypes(String dataTypes) {
    return 'Приступа $dataTypes';
  }

  @override
  String triggeredByType(String triggerType) {
    return 'покренуто од $triggerType';
  }

  @override
  String accessesAndTriggeredBy(String accessDescription, String triggerDescription) {
    return '$accessDescription и је $triggerDescription.';
  }

  @override
  String isTriggeredBy(String triggerDescription) {
    return 'Је $triggerDescription.';
  }

  @override
  String get noSpecificDataAccessConfigured => 'Нема конфигурисаног специфичног приступа подаците.';

  @override
  String get minutes => 'минута';

  @override
  String get omiHas => 'Omi има:';

  @override
  String get premiumMinutesUsed => 'Премиум минута коришћено.';

  @override
  String get setupOnDevice => 'Конфигуриши на уређају';

  @override
  String get forUnlimitedFreeTranscription => 'за неограничену бесплатну транскрипцију.';

  @override
  String premiumMinsLeft(int count) {
    return '$count премиум минута остало.';
  }

  @override
  String get alwaysAvailable => 'увек доступно.';

  @override
  String get importHistory => 'Историја увоза';

  @override
  String get noImportsYet => 'Нема увоза';

  @override
  String get selectZipFileToImport => 'Изаберите .zip датотеку за увоз!';

  @override
  String get otherDevicesComingSoon => 'Други уређаји долазе ускоро';

  @override
  String get deleteAllLimitlessConversations => 'Избрисати све разговоре без ограничења?';

  @override
  String get deleteAllLimitlessWarning =>
      'Сви разговори увезени из Limitless-а биће обрисани. Ово не може бити опозвано.';

  @override
  String deletedLimitlessConversations(int count) {
    return 'Избрисано $count Limitless разговора';
  }

  @override
  String get failedToDeleteConversations => 'Неуспешно брисање разговора';

  @override
  String get deleteImportedData => 'Избриши увезене податке';

  @override
  String get statusPending => 'На чекању';

  @override
  String get statusProcessing => 'Обрада';

  @override
  String get statusCompleted => 'Завршено';

  @override
  String get statusFailed => 'Неуспешно';

  @override
  String nConversations(int count) {
    return '$count разговора';
  }

  @override
  String get pleaseEnterName => 'Молим вас, унесите назив';

  @override
  String get nameMustBeBetweenCharacters => 'Назив мора бити између 2 и 40 карактера';

  @override
  String get deleteSampleQuestion => 'Избрисати узорак?';

  @override
  String deleteSampleConfirmation(String name) {
    return 'Узорак гласа особе $name биће уклоњен. Ово не може бити опозвано.';
  }

  @override
  String get confirmDeletion => 'Потврди брисање';

  @override
  String deletePersonConfirmation(String name) {
    return 'Ово уклања узорке гласа особе $name и не може се поништити. Реплике у прошлим разговорима постају неименовани говорници.';
  }

  @override
  String get howItWorksTitle => 'Како функционише?';

  @override
  String get tapToDelete => 'Гаси да избришеш';

  @override
  String get newTag => 'НОВО';

  @override
  String get needHelpChatWithUs => 'Требаш помоћ? Комуницирај са нама';

  @override
  String get localStorageEnabled => 'Локална складишта је омогућена';

  @override
  String get localStorageDisabled => 'Локална складишта је онемогућена';

  @override
  String failedToUpdateSettings(String error) {
    return 'Неуспешна ажурирање поставки: $error';
  }

  @override
  String get privacyNotice => 'Обавештење о приватности';

  @override
  String get recordingsMayCaptureOthers =>
      'Снимања могу захватити гласове других. Пажите да имате сагласност свих учесника пре омогућавања.';

  @override
  String get enable => 'Омогући';

  @override
  String get storeAudioOnPhone => 'Чувај звук на телефону';

  @override
  String get on => 'Укл.';

  @override
  String get storeAudioDescription =>
      'Недавни разговори се одмах пуштају са телефона. Оми чува последњих 7 дана, до 2 GB, и увек чува звук који још није отпремљен. Изаберите „Увек“ да бисте чували све.';

  @override
  String get cloudStorageEnabled => 'Облак складишта је омогућена';

  @override
  String get cloudStorageDisabled => 'Облак складишта је онемогућена';

  @override
  String get enableCloudStorage => 'Омогући облак складишту';

  @override
  String get storeAudioOnCloud => 'Чувај аудио у облаку';

  @override
  String get cloudStorageDialogMessage =>
      'Ваша снимања у реалном времену ће бити чувана у приватном облак складишту док говорите.';

  @override
  String get storeAudioCloudDescription => 'Отпрема ваша снимања док говорите, да бисте их касније могли пустити.';

  @override
  String get downloadingFirmware => 'Преузимање фирмвера';

  @override
  String get installingFirmware => 'Инсталирање фирмвера';

  @override
  String get firmwareUpdateWarning => 'Не затварајте апликацију и не гасите уређај. Ово би могло да оштети ваш уређај.';

  @override
  String get firmwareUpdated => 'Фирмвер ажуриран';

  @override
  String restartDeviceToComplete(Object deviceName) {
    return 'Молим вас, поново покрените ваш $deviceName да завршите ажурирање.';
  }

  @override
  String get yourDeviceIsUpToDate => 'Ваш уређај је ажуриран';

  @override
  String get currentVersion => 'Тренутна верзија';

  @override
  String get latestVersion => 'Последња верзија';

  @override
  String get whatsNew => 'Шта је ново';

  @override
  String get installUpdate => 'Инсталирај ажурирање';

  @override
  String get updateNow => 'Ажурирај сада';

  @override
  String get updateGuide => 'Водич за ажурирање';

  @override
  String get checkingForUpdates => 'Проверавање ажурирања';

  @override
  String get checkingFirmwareVersion => 'Проверавање верзије фирмвера…';

  @override
  String get firmwareUpdate => 'Ажурирање фирмвера';

  @override
  String get payments => 'Плаћања';

  @override
  String get connectPaymentMethodInfo => 'Повежи начин плаћања испод да почнеш да прима исплате за своје апликације.';

  @override
  String get selectedPaymentMethod => 'Изабран начин плаћања';

  @override
  String get availablePaymentMethods => 'Доступни начини плаћања';

  @override
  String get activeStatus => 'Активна';

  @override
  String get connectedStatus => 'Повезана';

  @override
  String get notConnectedStatus => 'Није повезана';

  @override
  String get setActive => 'Постави активну';

  @override
  String get getPaidThroughStripe => 'Добиј плаћање за продају своје апликације кроз Stripe';

  @override
  String get monthlyPayouts => 'Месечне исплате';

  @override
  String get monthlyPayoutsDescription => 'Прими месечна плаћања директно на свој рачун када достигнеш \$10 зараде';

  @override
  String get secureAndReliable => 'Безбедно и поузданно';

  @override
  String get stripeSecureDescription => 'Stripe обезбеђује безбедан и благовремен пренос прихода твоје апликације';

  @override
  String get selectYourCountry => 'Изаберите вашу земљу';

  @override
  String get countrySelectionPermanent => 'Ваш избор земље је трајан и не може се касније променити.';

  @override
  String get byClickingConnectNow => 'Кликом на \"Повежи сада\" прихватате';

  @override
  String get stripeConnectedAccountAgreement => 'Stripe уговор о повезаном рачуну';

  @override
  String get errorConnectingToStripe => 'Грешка при повезивању на Stripe! Молим вас, покушајте касније.';

  @override
  String get connectingYourStripeAccount => 'Повезивање вашег Stripe рачуна';

  @override
  String get stripeOnboardingInstructions =>
      'Молим вас, завршите Stripe процес укупне обуке у вашем прегледачу. Ова страна ће се аутоматски ажурирати када буде завршена.';

  @override
  String get failedTryAgain => 'Неуспешно? Покушај поново';

  @override
  String get illDoItLater => 'Урадићу то касније';

  @override
  String get successfullyConnected => 'Успешно повезано!';

  @override
  String get stripeReadyForPayments =>
      'Ваш Stripe рачун је сада спреман да прима плаћања. Можете почети да зарађујете од продаје своје апликације одмах.';

  @override
  String get updateStripeDetails => 'Ажурирај Stripe детаље';

  @override
  String get errorUpdatingStripeDetails => 'Грешка при ажурирању Stripe детаља! Молим вас, покушајте касније.';

  @override
  String get updatePayPal => 'Ажурирај PayPal';

  @override
  String get setUpPayPal => 'Подеси PayPal';

  @override
  String get updatePayPalAccountDetails => 'Ажурирај своје PayPal детаље рачуна';

  @override
  String get connectPayPalToReceivePayments =>
      'Повежи свој PayPal рачун да почнеш да прима плаћања за своје апликације';

  @override
  String get paypalEmail => 'PayPal имејл';

  @override
  String get paypalMeLink => 'PayPal.me веза';

  @override
  String get stripeRecommendation =>
      'Ако је Stripe доступан у вашој земљи, препоручујемо вам да га користите за брже и лакше исплате.';

  @override
  String get updatePayPalDetails => 'Ажурирај PayPal детаље';

  @override
  String get savePayPalDetails => 'Сачувај PayPal детаље';

  @override
  String get pleaseEnterPayPalEmail => 'Молим вас, унесите свој PayPal имејл';

  @override
  String get pleaseEnterPayPalMeLink => 'Молим вас, унесите своју PayPal.me везу';

  @override
  String get doNotIncludeHttpInLink => 'Не укључујте http или https или www у вези';

  @override
  String get pleaseEnterValidPayPalMeLink => 'Молим вас, унесите важећу PayPal.me везу';

  @override
  String get pleaseEnterValidEmail => 'Молим вас, унесите важећу имејл адресу';

  @override
  String get syncingYourRecordings => 'Синхронизација твоја снимања';

  @override
  String get syncYourRecordings => 'Синхронизуј твоја снимања';

  @override
  String get syncNow => 'Синхронизуј сада';

  @override
  String get error => 'Грешка';

  @override
  String get speechSamples => 'Узорци говора';

  @override
  String additionalSampleIndex(String index) {
    return 'Додатни узорак $index';
  }

  @override
  String durationSeconds(String seconds) {
    return 'Трајање: $seconds секунди';
  }

  @override
  String get additionalSpeechSampleRemoved => 'Додатни узорак говора је уклоњен';

  @override
  String get consentDataMessage =>
      'Настављањем, ваши разговори, снимци и лични подаци биће безбедно ускладиштени на нашим серверима. Ваши аудио снимци и транскрипти се обрађују од стране AI сервиса трећих страна (укључујући Deepgram за транскрипцију и OpenAI за анализу) како би вам пружили увиде засноване на вештачкој интелигенцији и омогућили све функције апликације.';

  @override
  String get tasksEmptyStateMessage => 'Започните разговор да бисте направили задатак.';

  @override
  String get clearChatAction => 'Обриши разговор';

  @override
  String get enableApps => 'Омогући апликације';

  @override
  String get omiAppName => 'Omi';

  @override
  String get showMore => 'прикажи више ↓';

  @override
  String get showLess => 'прикажи мање ↑';

  @override
  String get loadingYourRecording => 'Учитавање твог снимања…';

  @override
  String get photoDiscardedMessage => 'Ова фотографија је одбачена јер није била значајна.';

  @override
  String get analyzing => 'Анализирање…';

  @override
  String get searchCountries => 'Претражи земље';

  @override
  String get checkingAppleWatch => 'Проверавање Apple Watch…';

  @override
  String get installOmiOnAppleWatch => 'Инсталирај Omi на твој\nApple Watch';

  @override
  String get installOmiOnAppleWatchDescription =>
      'Да користиш Apple Watch са Omi, прво мораш да инсталираш Omi апликацију на твом часовнику.';

  @override
  String get openOmiOnAppleWatch => 'Отвори Omi на твој\nApple Watch';

  @override
  String get openOmiOnAppleWatchDescription =>
      'Omi апликација је инсталирана на твом Apple Watch. Отвори је и гаски Почни да почнеш.';

  @override
  String get openWatchApp => 'Отвори Watch апликацију';

  @override
  String get iveInstalledAndOpenedTheApp => 'Сам инсталирао и открио апликацију';

  @override
  String get unableToOpenWatchApp =>
      'Отворите апликацију Watch на iPhone-у. Пронађите Omi у делу „Доступне апликације\" и додирните „Инсталирај\".';

  @override
  String get appleWatchConnectedSuccessfully => 'Apple Watch је успешно повезан!';

  @override
  String get appleWatchNotReachable =>
      'Нисмо могли да се повежемо са вашим Apple Watch-ом. Отворите Omi на сату и покушајте поново.';

  @override
  String errorCheckingConnection(String error) {
    return 'Грешка при проверавању конексије: $error';
  }

  @override
  String get muted => 'Утишана';

  @override
  String get processNow => 'Процесирај сада';

  @override
  String get finishedConversation => 'Завршио разговор?';

  @override
  String get stopRecordingConfirmation => 'Зауставити снимање и сада сажети разговор?';

  @override
  String get conversationEndsManually => 'Разговор ће завршити само ручно.';

  @override
  String conversationSummarizedAfterMinutes(int minutes, String suffix) {
    return 'Разговор је sažet nakon $minutes миnut$suffix без говора.';
  }

  @override
  String get dontAskAgain => 'Не питај ме опет';

  @override
  String get waitingForTranscriptOrPhotos => 'Чека транскрипцију или фотографије…';

  @override
  String get noSummaryYet => 'Нема резимеа';

  @override
  String hints(String text) {
    return 'Савети: $text';
  }

  @override
  String get testConversationPrompt => 'Тестирај разговор Prompt';

  @override
  String get prompt => 'Prompt';

  @override
  String get result => 'Резултат:';

  @override
  String get compareTranscripts => 'Упореди транскрипције';

  @override
  String get notHelpful => 'Није помогло';

  @override
  String get exportTasksWithOneTap => 'Извези активне ставке са једним гаском!';

  @override
  String get inProgress => 'У процесу';

  @override
  String get photos => 'Фотографије';

  @override
  String get rawData => 'Сирови подаци';

  @override
  String get content => 'Садржај';

  @override
  String get noSummary => 'Нема резимеа';

  @override
  String get updateOmiFirmware => 'Ажурирај Omi firmware';

  @override
  String get anErrorOccurredTryAgain => 'Дошло је до грешке. Молим вас, покушајте поново.';

  @override
  String get welcomeBackSimple => 'Добродошли назад';

  @override
  String get addVocabularyDescription => 'Додај речи које Omi треба да препозна durante транскрипције.';

  @override
  String get enterWordsCommaSeparated => 'Унесите речи (одвојено запетом)';

  @override
  String get whenToReceiveDailySummary => 'Када да прими твој дневни резиме';

  @override
  String get checkingNextSevenDays => 'Проверавање наредних 7 дана';

  @override
  String failedToDeleteError(String error) {
    return 'Неуспешно брисање: $error';
  }

  @override
  String get developerApiKeys => 'Кључеви API разработача';

  @override
  String get noApiKeysCreateOne => 'Нема кључева API. Направи једног да почнеш.';

  @override
  String get commandRequired => '⌘ потребно';

  @override
  String get spaceKey => 'Размак';

  @override
  String loadMoreRemaining(String count) {
    return 'Учитај више ($count остало)';
  }

  @override
  String wrappedTopPercentUser(String percentile) {
    return 'Корисник са $percentile%';
  }

  @override
  String get wrappedMinutes => 'минута';

  @override
  String get wrappedConversations => 'разговора';

  @override
  String get wrappedDaysActive => 'дана активна';

  @override
  String get wrappedYouTalkedAbout => 'Причао си о';

  @override
  String get wrappedActionItems => 'Задаци';

  @override
  String get wrappedTasksCreated => 'направљене активне ставке';

  @override
  String get wrappedCompleted => 'завршено';

  @override
  String wrappedCompletionRate(String rate) {
    return '$rate% стопа завршетка';
  }

  @override
  String get wrappedYourTopDays => 'Твоја најбоља дана';

  @override
  String get wrappedBestMoments => 'Најбоља момента';

  @override
  String get wrappedMyBuddies => 'Мој пријатељи';

  @override
  String get wrappedCouldntStopTalkingAbout => 'Не могу да престану да причају о';

  @override
  String get wrappedShow => 'ШОУ';

  @override
  String get wrappedMovie => 'ФИЛМ';

  @override
  String get wrappedBook => 'КЊИГА';

  @override
  String get wrappedCelebrity => 'СЛАВНА ЛИЧНОСТ';

  @override
  String get wrappedFood => 'ХРАНА';

  @override
  String get wrappedMovieRecs => 'Препоруке филмова за пријатеље';

  @override
  String get wrappedBiggest => 'Највећи';

  @override
  String get wrappedStruggle => 'Борба';

  @override
  String get wrappedButYouPushedThrough => 'Али си пробио 💪';

  @override
  String get wrappedWin => 'Победа';

  @override
  String get wrappedYouDidIt => 'Урадио си то! 🎉';

  @override
  String get wrappedTopPhrases => 'Преди 5 фраза';

  @override
  String get wrappedMins => 'мин';

  @override
  String get wrappedConvos => 'разговара';

  @override
  String get wrappedDays => 'дана';

  @override
  String get wrappedMyBuddiesLabel => 'МЕШЕЈ ПРИЈАТЕЉИ';

  @override
  String get wrappedObsessionsLabel => 'ОПСЕДНУТОСТ';

  @override
  String get wrappedStruggleLabel => 'БОРБА';

  @override
  String get wrappedWinLabel => 'ПОБЕДА';

  @override
  String get wrappedTopPhrasesLabel => 'ПРЕДИ ФРАЗА';

  @override
  String get wrappedLetsHitRewind => 'Хајде да се враћамо на твој';

  @override
  String get wrappedGenerateMyWrapped => 'Направи мој Wrapped';

  @override
  String get wrappedProcessingDefault => 'Обрада…';

  @override
  String get wrappedCreatingYourStory => 'Правим твој\n2025 причу…';

  @override
  String get wrappedSomethingWentWrong => 'Нешто\nје пошло наниже';

  @override
  String get wrappedAnErrorOccurred => 'Дошло је до грешке';

  @override
  String get wrappedTryAgain => 'Покушај поново';

  @override
  String get wrappedNoDataAvailable => 'Нема доступних podataka';

  @override
  String get wrappedOmiLifeRecap => 'Omi животни преглед';

  @override
  String get wrappedSwipeUpToBegin => 'Плови мене да почнеш';

  @override
  String get wrappedShareText => 'Мој 2025, запамћен од Omi ✨ omi.me/wrapped';

  @override
  String get wrappedFailedToShare => 'Неуспешно дељење. Молим вас, покушајте поново.';

  @override
  String get wrappedFailedToStartGeneration => 'Неуспешно почињање генерисања. Молим вас, покушајте поново.';

  @override
  String get wrappedStarting => 'Почињање…';

  @override
  String get wrappedShare => 'Подели';

  @override
  String get wrappedShareYourWrapped => 'Подели свој Wrapped';

  @override
  String get wrappedMy2025 => 'Мој 2025';

  @override
  String get wrappedRememberedByOmi => 'запамћено од Omi';

  @override
  String get wrappedMostFunDay => 'Најбоље забаве';

  @override
  String get wrappedMostProductiveDay => 'Најпродуктивнија';

  @override
  String get wrappedMostIntenseDay => 'Најинтензивнија';

  @override
  String get wrappedFunniestMoment => 'Најсмешнија';

  @override
  String get wrappedMostCringeMoment => 'Најнезгодна';

  @override
  String get wrappedMinutesLabel => 'минута';

  @override
  String get wrappedConversationsLabel => 'разговора';

  @override
  String get wrappedDaysActiveLabel => 'дана активна';

  @override
  String get wrappedTasksGenerated => 'активне ставке генерисане';

  @override
  String get wrappedTasksCompleted => 'активне ставке завршене';

  @override
  String get wrappedTopFivePhrases => 'Преди 5 фраза';

  @override
  String get wrappedAGreatDay => 'Одличан дан';

  @override
  String get wrappedGettingItDone => 'Завршавање';

  @override
  String get wrappedAChallenge => 'Изазов';

  @override
  String get wrappedAHilariousMoment => 'Смешна момента';

  @override
  String get wrappedThatAwkwardMoment => 'Та неугодна момента';

  @override
  String get wrappedYouHadFunnyMoments => 'Имао си неке смешне момента ове године!';

  @override
  String get wrappedWeveAllBeenThere => 'Сви смо били тамо!';

  @override
  String get wrappedFriend => 'Пријатељ';

  @override
  String get wrappedYourBuddy => 'Твој пријатељ!';

  @override
  String get wrappedNotMentioned => 'Није спомињено';

  @override
  String get wrappedTheHardPart => 'Тешка деловања';

  @override
  String get wrappedPersonalGrowth => 'Лични раст';

  @override
  String get wrappedFunDay => 'Забава';

  @override
  String get wrappedProductiveDay => 'Продуктивна';

  @override
  String get wrappedIntenseDay => 'Интензивна';

  @override
  String get wrappedFunnyMomentTitle => 'Смешна момента';

  @override
  String get wrappedCringeMomentTitle => 'Неугодна момента';

  @override
  String get wrappedYouTalkedAboutBadge => 'Причао си о';

  @override
  String get wrappedCompletedLabel => 'Завршено';

  @override
  String get wrappedMyBuddiesCard => 'Мешеј пријатељи';

  @override
  String get wrappedBuddiesLabel => 'ПРИЈАТЕЉИ';

  @override
  String get wrappedObsessionsLabelUpper => 'ОПСЕДНУТОСТ';

  @override
  String get wrappedStruggleLabelUpper => 'БОРБА';

  @override
  String get wrappedWinLabelUpper => 'ПОБЕДА';

  @override
  String get wrappedTopPhrasesLabelUpper => 'ПРЕДИ ФРАЗА';

  @override
  String get wrappedYourHeader => 'Твој';

  @override
  String get wrappedTopDaysHeader => 'Њихови дана';

  @override
  String get wrappedYourTopDaysBadge => 'Твоја најбоља дана';

  @override
  String get wrappedBestHeader => 'Најбоља';

  @override
  String get wrappedMomentsHeader => 'Момента';

  @override
  String get wrappedBestMomentsBadge => 'Најбоља момента';

  @override
  String get wrappedBiggestHeader => 'Највећи';

  @override
  String get wrappedStruggleHeader => 'Борба';

  @override
  String get wrappedWinHeader => 'Победа';

  @override
  String get wrappedButYouPushedThroughEmoji => 'Али си пробио 💪';

  @override
  String get wrappedYouDidItEmoji => 'Урадио си то! 🎉';

  @override
  String get wrappedHours => 'сати';

  @override
  String get wrappedActions => 'акције';

  @override
  String get multipleSpeakersDetected => 'Открити више говорника';

  @override
  String get multipleSpeakersDescription =>
      'Чини се да има више говорника у записивању. Молим вас, пажите да сте у тихој локацији и покушајте поново.';

  @override
  String get invalidRecordingDetected => 'Открити неважећи записивање';

  @override
  String get notEnoughSpeechDescription => 'Нема довољно говора открити. Молим вас, причајте више и покушајте поново.';

  @override
  String get speechDurationDescription => 'Обавезно говорите најмање 5 секунди и не више од 90.';

  @override
  String get connectionLostDescription => 'Веза је прекинута. Проверите вашу интернет везу и покушајте поново.';

  @override
  String get howToTakeGoodSample => 'Како направити добар узорак?';

  @override
  String get goodSampleInstructions =>
      '1. Уверите се да сте на тихом месту.\n2. Говорите јасно и природно.\n3. Уверите се да је ваш уређај у природној позицији, на вашем врату.\n\nКада буде креиран, можете га увек побољшати или поново направити.';

  @override
  String get noDeviceConnectedUseMic => 'Ниједан уређај није повезан. Биће коришћен микрофон телефона.';

  @override
  String get doItAgain => 'Направи то поново';

  @override
  String get listenToSpeechProfile => 'Слушајте мој профил гласа ➡️';

  @override
  String get recognizingOthers => 'Препознавање осталих 👀';

  @override
  String get keepGoingGreat => 'Наставите, добро вам иде';

  @override
  String get somethingWentWrongTryAgain => 'Нешто је пошло наопако! Покушајте поново касније.';

  @override
  String get uploadingVoiceProfile => 'Отпремање вашег профила гласа….';

  @override
  String get memorizingYourVoice => 'Памћење вашег гласа…';

  @override
  String get personalizingExperience => 'Персонализација вашег искуства…';

  @override
  String get keepSpeakingUntil100 => 'Наставите да говорите док не достигнете 100%.';

  @override
  String get greatJobAlmostThere => 'Одличан посао, скоро сте на крају';

  @override
  String get soCloseJustLittleMore => 'Веома близу, само још мало';

  @override
  String get notificationFrequency => 'Учесталост обавештења';

  @override
  String get controlNotificationFrequency => 'Контролишите колико често Omi шаље активна обавештења.';

  @override
  String get yourScore => 'Ваш резултат';

  @override
  String get dailyScoreBreakdown => 'Преглед дневног резултата';

  @override
  String get todaysScore => 'Данашњи резултат';

  @override
  String get tasksCompleted => 'Завршени задаци';

  @override
  String get completionRate => 'Стопа завршетка';

  @override
  String get howItWorks => 'Како то функционише';

  @override
  String get dailyScoreExplanation =>
      'Ваш дневни резултат је заснован на завршавању задатака. Завршите своје задатке да бисте побољшали резултат!';

  @override
  String get notificationFrequencyDescription => 'Контролишите колико често Omi шаље активна обавештења и подсетнике.';

  @override
  String get sliderOff => 'Искључено';

  @override
  String get sliderMax => 'Максимално';

  @override
  String summaryGeneratedFor(String date) {
    return 'Резиме генерисано за $date';
  }

  @override
  String get failedToGenerateSummary => 'Грешка приликом генерисања резимеа. Уверите се да имате разговоре за тај дан.';

  @override
  String get recap => 'Преглед';

  @override
  String deleteQuoted(String name) {
    return 'Обриши \"$name\"';
  }

  @override
  String moveConversationsTo(int count) {
    return 'Преместите $count разговора на:';
  }

  @override
  String get noFolder => 'Без папке';

  @override
  String get removeFromAllFolders => 'Уклоните из свих папки';

  @override
  String get searchAppsPlaceholder => 'Претражите 1500+ апликација';

  @override
  String get filters => 'Филтери';

  @override
  String get frequencyOff => 'Искључено';

  @override
  String get frequencyMinimal => 'Минимално';

  @override
  String get frequencyLow => 'Ниско';

  @override
  String get frequencyBalanced => 'Уравнотежено';

  @override
  String get frequencyHigh => 'Високо';

  @override
  String get frequencyMaximum => 'Максимално';

  @override
  String get frequencyDescOff => 'Нема активних обавештења';

  @override
  String get frequencyDescMinimal => 'Само хитне ствари, отприлике 1–3 дневно';

  @override
  String get frequencyDescLow => 'Само важне ствари, отприлике 3–5 дневно';

  @override
  String get frequencyDescBalanced => 'Корисни предлози, отприлике 5–8 дневно';

  @override
  String get frequencyDescHigh => 'Више предлога, отприлике 6–9 дневно';

  @override
  String get frequencyDescMaximum => 'Свака корисна веза, до 9 дневно';

  @override
  String get clearChatQuestion => 'Очистити разговор?';

  @override
  String get syncingMessages => 'Синхронизација порука са сервером…';

  @override
  String get chatAppsTitle => 'Апликације за разговор';

  @override
  String get selectApp => 'Одаберите апликацију';

  @override
  String get noChatAppsEnabled =>
      'Нема омогућених апликација за разговор.\nДотакните \"Омогући апликације\" да додате неке.';

  @override
  String get disable => 'Искључи';

  @override
  String get photoLibrary => 'Библиотека фотографија';

  @override
  String get chooseFile => 'Одаберите датотеку';

  @override
  String get connectAiAssistantsToYourData => 'Повежите AI асистенте са вашим подацима';

  @override
  String get oAuth => 'OAuth';

  @override
  String get trackYourGoalsOnHomepage => 'Пратите своје личне циљеве на почетној страни';

  @override
  String get deleteRecording => 'Обриши снимак';

  @override
  String get thisCannotBeUndone => 'Ово не може бити опозвано.';

  @override
  String get sdCard => 'SD картица';

  @override
  String get fromSd => 'Из SD';

  @override
  String get limitless => 'Limitless';

  @override
  String get syncingStatus => 'Синхронизација';

  @override
  String get failedStatus => 'Неуспешно';

  @override
  String etaLabel(String time) {
    return 'Процењено време: $time';
  }

  @override
  String get phone => 'Телефон';

  @override
  String get cancelSync => 'Отказати синхронизацију';

  @override
  String get cancelSyncMessage => 'Подаци који су већ преузети биће сачувани. Можете наставити касније.';

  @override
  String get syncCancelled => 'Синхронизација отказана';

  @override
  String get deleteProcessedFiles => 'Обриши обрађене датотеке';

  @override
  String get processedFilesDeleted => 'Обрађене датотеке су обрисане';

  @override
  String get deviceNotResponding => 'Уређај није одговорио. Покушајте поново.';

  @override
  String get sdCardProcessing => 'Обрада SD картице';

  @override
  String sdCardProcessingMessage(int count) {
    return 'Обрада $count снимка. Датотеке ће бити уклоњене са SD картице наконсто.';
  }

  @override
  String get process => 'Обради';

  @override
  String get processingFailed => 'Обрада неуспешна';

  @override
  String get downloadingFromSdCard => 'Преузимање са SD картице';

  @override
  String conversationsCreated(int count) {
    return '$count разговор(а) креирано';
  }

  @override
  String get internetRequired => 'Потребан је интернет';

  @override
  String get processAudio => 'Обради аудио';

  @override
  String get start => 'Почетак';

  @override
  String get noRecordings => 'Нема снимака';

  @override
  String get audioFromOmiWillAppearHere => 'Аудио са вашег Omi уређаја ће се појавити овде';

  @override
  String get deleteProcessed => 'Обриши обрађене';

  @override
  String get tryDifferentFilter => 'Покушајте са другим филтером';

  @override
  String get recordings => 'Снимци';

  @override
  String get enableRemindersAccess => 'Омогућите приступ подсетницима у подешавањима да користите Apple Reminders';

  @override
  String todayAtTime(String time) {
    return 'Данас у $time';
  }

  @override
  String yesterdayAtTime(String time) {
    return 'Јуче у $time';
  }

  @override
  String get lessThanAMinute => 'Мање од минута';

  @override
  String estimatedMinutes(int count) {
    return '~$count минут(а)';
  }

  @override
  String estimatedHours(int count) {
    return '~$count сат(и)';
  }

  @override
  String estimatedTimeRemaining(String time) {
    return 'Процењено: $time остаје';
  }

  @override
  String get summarizingConversation => 'Сумирање разговора…\nОво може потрајати неколико секунди';

  @override
  String get resummarizingConversation => 'Поново сумирање разговора…\nОво може потрајати неколико секунди';

  @override
  String get nothingInterestingRetry => 'Ничег занимљивог нет,\nжелите ли да покушате поново?';

  @override
  String get noSummaryForConversation => 'Нема доступног резимеа\nза овај разговор.';

  @override
  String get unknownLocation => 'Непозната локација';

  @override
  String get couldNotLoadMap => 'Грешка при учитавању мапе';

  @override
  String get triggerConversationIntegration => 'Активирај интеграцију креираног разговора';

  @override
  String get webhookUrlNotSet => 'Webhook URL није постављен';

  @override
  String get setWebhookUrlInSettings =>
      'Молимо поставите webhook URL у развојачка подешавања да користите ову функцију.';

  @override
  String get sendWebUrl => 'Пошаљи веб адресу';

  @override
  String get sendTranscript => 'Пошаљи транскрипцију';

  @override
  String get sendSummary => 'Пошаљи резиме';

  @override
  String get debugModeDetected => 'Откривен режим отклањања грешака';

  @override
  String get performanceReduced => 'Перформансе смањене 5-10 пута. Користите режим издања.';

  @override
  String autoClosingInSeconds(int seconds) {
    return 'Аутоматско затварање за ${seconds}s';
  }

  @override
  String get modelRequired => 'Модел захтеван';

  @override
  String get downloadWhisperModel => 'Молимо преузмите Whisper модел пре него што сачувате.';

  @override
  String get deviceNotCompatible => 'Уређај није компатибилан';

  @override
  String get deviceRequirements => 'Ваш уређај не испуњава захтеве за транскрипцију на уређају.';

  @override
  String get willLikelyCrash => 'Омогућавање овога ће вероватно узроковати пад или замрзавање апликације.';

  @override
  String get transcriptionSlowerLessAccurate => 'Транскрипција ће бити значајно спорија и мање тачна.';

  @override
  String get proceedAnyway => 'Настави свакако';

  @override
  String get olderDeviceDetected => 'Откривен старији уређај';

  @override
  String get onDeviceSlower => 'Транскрипција на уређају може бити спорија на овом уређају.';

  @override
  String get batteryUsageHigher => 'Утрошак батерије ће бити већи него код облачне транскрипције.';

  @override
  String get considerOmiCloud => 'Размотрите коришћење Omi Cloud за боље перформансе.';

  @override
  String get highResourceUsage => 'Висока потрошња ресурса';

  @override
  String get onDeviceIntensive => 'Транскрипција на уређају је рачунски интензивна.';

  @override
  String get batteryDrainIncrease => 'Исцрпљивање батерије ће се значајно повећати.';

  @override
  String get deviceMayWarmUp => 'Уређај може постати топлији при дужој употреби.';

  @override
  String get speedAccuracyLower => 'Брзина и тачност могу бити мање него код облачних модела.';

  @override
  String get cloudProvider => 'Облачни провајдер';

  @override
  String get viewUsage => 'Погледајте утрошак';

  @override
  String get localProcessingInfo =>
      'Аудио се обрађује локално. Функционише без интернета, приватније је, али больше исцрпљује батерију.';

  @override
  String get model => 'Модел';

  @override
  String get performanceWarning => 'Упозорење о перформансама';

  @override
  String get largeModelWarning =>
      'Овај модел је велик и може узроковати пад апликације или веома спорно покретање на мобилним уређајима.\n\nПрепоручена су \"small\" или \"base\".';

  @override
  String get usingNativeIosSpeech => 'Коришћење изворног iOS препознавања говора';

  @override
  String get noModelDownloadRequired =>
      'Биће коришћен изворни говорни механизам вашег уређаја. Преузимање модела није потребно.';

  @override
  String get modelReady => 'Модел спреман';

  @override
  String get redownload => 'Поново преузми';

  @override
  String get doNotCloseApp => 'Молимо затворите апликацију.';

  @override
  String get downloading => 'Преузимање…';

  @override
  String get downloadModel => 'Преузми модел';

  @override
  String estimatedSize(String size) {
    return 'Процењена величина: ~$size MB';
  }

  @override
  String availableSpace(String space) {
    return 'Доступан простор: $space';
  }

  @override
  String get notEnoughSpace => 'Упозорење: Нема довољно простора!';

  @override
  String get download => 'Преузми';

  @override
  String downloadError(String error) {
    return 'Грешка при преузимању: $error';
  }

  @override
  String get cancelled => 'Отказано';

  @override
  String get deviceNotCompatibleTitle => 'Уређај није компатибилан';

  @override
  String get deviceNotMeetRequirements => 'Ваш уређај не испуњава захтеве за транскрипцију на уређају.';

  @override
  String get transcriptionSlowerOnDevice => 'Транскрипција на уређају може бити спорија на овом уређају.';

  @override
  String get computationallyIntensive => 'Транскрипција на уређају је рачунски интензивна.';

  @override
  String get batteryDrainSignificantly => 'Исцрпљивање батерије ће се значајно повећати.';

  @override
  String get audioProcessedLocally =>
      'Аудио се обрађује локално. Функционише без интернета, приватније је, али больше исцрпљује батерију.';

  @override
  String get languageLabel => 'Језик';

  @override
  String get modelLabel => 'Модел';

  @override
  String get modelTooLargeWarning =>
      'Овај модел је велик и може узроковати пад апликације или веома спорно покретање на мобилним уређајима.\n\nПрепоручена су \"small\" или \"base\".';

  @override
  String get nativeEngineNoDownload =>
      'Биће коришћен изворни говорни механизам вашег уређаја. Преузимање модела није потребно.';

  @override
  String modelReadyWithName(String model) {
    return 'Модел спреман ($model)';
  }

  @override
  String get reDownload => 'Поново преузми';

  @override
  String downloadingModelProgress(String model, String received, String total) {
    return 'Преузимање $model: $received / $total MB';
  }

  @override
  String preparingModel(String model) {
    return 'Припремање $model…';
  }

  @override
  String downloadErrorWithMessage(String error) {
    return 'Грешка при преузимању: $error';
  }

  @override
  String estimatedSizeWithValue(String size) {
    return 'Процењена величина: ~$size MB';
  }

  @override
  String availableSpaceWithValue(String space) {
    return 'Доступан простор: $space';
  }

  @override
  String get omiTranscriptionOptimized =>
      'Omi транскрипција уживо направљена је за разговоре у реалном времену и означава ко је шта рекао.';

  @override
  String get reset => 'Ресетуј';

  @override
  String get useTemplateFrom => 'Користи шаблон од';

  @override
  String get selectProviderTemplate => 'Одаберите шаблон провајдера…';

  @override
  String get quicklyPopulateResponse => 'Брзо попуните са познатим форматом одговора провајдера';

  @override
  String get quicklyPopulateRequest => 'Брзо попуните са познатим форматом захтева провајдера';

  @override
  String get invalidJsonError => 'Неважећи JSON';

  @override
  String downloadModelWithName(String model) {
    return 'Преузми модел ($model)';
  }

  @override
  String modelNameWithFile(String model) {
    return 'Модел: $model';
  }

  @override
  String get device => 'Уређај';

  @override
  String get chatAssistantsTitle => 'Асистенти за разговор';

  @override
  String get permissionReadConversations => 'Читање разговора';

  @override
  String get permissionReadMemories => 'Читање сећања';

  @override
  String get permissionReadTasks => 'Читање задатака';

  @override
  String get permissionCreateConversations => 'Креирање разговора';

  @override
  String get permissionCreateMemories => 'Креирање сећања';

  @override
  String get permissionTypeAccess => 'Приступ';

  @override
  String get permissionTypeCreate => 'Креирање';

  @override
  String get permissionTypeTrigger => 'Активирање';

  @override
  String get permissionDescReadConversations => 'Ова апликација може приступити вашим разговорима.';

  @override
  String get permissionDescReadMemories => 'Ова апликација може приступити вашем сећању.';

  @override
  String get permissionDescReadTasks => 'Ова апликација може приступити вашим задацима.';

  @override
  String get permissionDescCreateConversations => 'Ова апликација може креирати нове разговоре.';

  @override
  String get permissionDescCreateMemories => 'Ова апликација може креирати ново сећање.';

  @override
  String get realtimeListening => 'Слушање у реалном времену';

  @override
  String get setupCompleted => 'Завршено';

  @override
  String get pleaseSelectRating => 'Молимо одаберите оцену';

  @override
  String get writeReviewOptional => 'Напишите рецензију (опционално)';

  @override
  String get setupQuestionsIntro => 'Помогните нам да побољшамо Omi одговарањем на неколико питања. 🫶 💜';

  @override
  String get setupQuestionProfession => '1. Шта радите?';

  @override
  String get setupQuestionUsage => '2. Где планирате да користите своју Omi?';

  @override
  String get setupQuestionAge => '3. Који је ваш узрастни опсег?';

  @override
  String get setupAnswerAllQuestions => 'Нисте одговорили на сва питања! 🥺';

  @override
  String get setupSkipHelp => 'Прескочи, не желим да помогnem :C';

  @override
  String get professionEntrepreneur => 'Предузетник';

  @override
  String get professionSoftwareEngineer => 'Инжењер софтвера';

  @override
  String get professionProductManager => 'Управник производа';

  @override
  String get professionExecutive => 'Извршни директор';

  @override
  String get professionSales => 'Продаја';

  @override
  String get professionStudent => 'Студент';

  @override
  String get usageAtWork => 'На послу';

  @override
  String get usageIrlEvents => 'IRL догађаји';

  @override
  String get usageOnline => 'Онлајн';

  @override
  String get usageSocialSettings => 'У социјалним окружењима';

  @override
  String get usageEverywhere => 'Свуда';

  @override
  String get customBackendUrlTitle => 'Прилагођена URL адреса позадине';

  @override
  String get backendUrlLabel => 'URL адреса позадине';

  @override
  String get saveUrlButton => 'Сачувај URL';

  @override
  String get enterBackendUrlError => 'Молимо унесите URL адресу позадине';

  @override
  String get urlMustEndWithSlashError => 'URL адреса мора завршити са \"/\"';

  @override
  String get invalidUrlError => 'Молимо унесите важећу URL адресу';

  @override
  String get backendUrlSavedSuccess => 'URL адреса позадине успешно сачувана!';

  @override
  String get signInTitle => 'Пријава';

  @override
  String get signInButton => 'Пријава';

  @override
  String get enterEmailError => 'Молимо унесите своју имејл адресу';

  @override
  String get invalidEmailError => 'Молимо унесите важећу имејл адресу';

  @override
  String get enterPasswordError => 'Молимо унесите своју лозинку';

  @override
  String get passwordMinLengthError => 'Лозинка мора имати најмање 8 карактера';

  @override
  String get signInSuccess => 'Пријава успешна!';

  @override
  String get alreadyHaveAccountLogin => 'Већ имате налог? Пријавите се';

  @override
  String get emailLabel => 'Имејл';

  @override
  String get passwordLabel => 'Лозинка';

  @override
  String get createAccountTitle => 'Креирај налог';

  @override
  String get nameLabel => 'Име';

  @override
  String get repeatPasswordLabel => 'Поновите лозинку';

  @override
  String get signUpButton => 'Направи налог';

  @override
  String get enterNameError => 'Молимо унесите своје име';

  @override
  String get passwordsDoNotMatch => 'Лозинке се не подударају';

  @override
  String get signUpSuccess => 'Регистрација успешна!';

  @override
  String get loadingKnowledgeGraph => 'Учитавање графа знања…';

  @override
  String get noKnowledgeGraphYet => 'Нема графа знања';

  @override
  String get buildingKnowledgeGraphFromMemories => 'Грађење вашег графа знања из сећања…';

  @override
  String get knowledgeGraphWillBuildAutomatically =>
      'Ваш граф знања ће бити изграђен аутоматски док креирате ново сећање.';

  @override
  String get buildGraphButton => 'Направи граф';

  @override
  String get checkOutMyMemoryGraph => 'Погледајте мој граф сећања!';

  @override
  String get getButton => 'Добијање';

  @override
  String openingApp(String appName) {
    return 'Отварање $appName…';
  }

  @override
  String get writeSomething => 'Напишите нешто';

  @override
  String get submitReply => 'Пошаљи одговор';

  @override
  String get editYourReply => 'Уредите одговор';

  @override
  String get replyToReview => 'Одговори на рецензију';

  @override
  String get rateAndReviewThisApp => 'Оцени и рецензирај ову апликацију';

  @override
  String get noChangesInReview => 'Нема промена у рецензији за ажурирање.';

  @override
  String get cantRateWithoutInternet => 'Не можете оценити апликацију без интернет везе.';

  @override
  String get appAnalytics => 'Аналитика апликације';

  @override
  String get learnMoreLink => 'сазнајте више';

  @override
  String get moneyEarned => 'Зарађено';

  @override
  String get writeYourReply => 'Напишите одговор…';

  @override
  String get replySentSuccessfully => 'Одговор успешно послат';

  @override
  String failedToSendReply(String error) {
    return 'Грешка при слању одговора: $error';
  }

  @override
  String get send => 'Пошаљи';

  @override
  String starFilter(int count) {
    return '$count звезда';
  }

  @override
  String get noReviewsFound => 'Нема пронађених рецензија';

  @override
  String get editReply => 'Уредити одговор';

  @override
  String get reply => 'Одговори';

  @override
  String starFilterLabel(int count) {
    return '$count звезда';
  }

  @override
  String get sharePublicLink => 'Дели јавну везу';

  @override
  String get connectedKnowledgeData => 'Повезани подаци знања';

  @override
  String get enterName => 'Унесите име';

  @override
  String get goal => 'ЦИЉ';

  @override
  String get tapToTrackThisGoal => 'Додирните да пратите овај циљ';

  @override
  String get tapToSetAGoal => 'Додирните да поставите циљ';

  @override
  String get processedConversations => 'Обрађени разговори';

  @override
  String get updatedConversations => 'Ажурирани разговори';

  @override
  String get newConversations => 'Нови разговори';

  @override
  String get summaryTemplate => 'Шаблон резимеа';

  @override
  String get suggestedTemplates => 'Предложени шаблони';

  @override
  String get otherTemplates => 'Остали шаблони';

  @override
  String get availableTemplates => 'Доступни шаблони';

  @override
  String get getCreative => 'Будите креативни';

  @override
  String get defaultLabel => 'Подразумевано';

  @override
  String get lastUsedLabel => 'Последњи пут коришћено';

  @override
  String get setDefaultApp => 'Постави подразумевану апликацију';

  @override
  String setDefaultAppContent(String appName) {
    return 'Поставите $appName као подразумевану апликацију за сумирање?\n\nОва апликација ће аутоматски бити коришћена за сва будућа резимеа разговора.';
  }

  @override
  String get setDefaultButton => 'Постави подразумевану';

  @override
  String setAsDefaultSuccess(String appName) {
    return '$appName постављена као подразумевана апликација за сумирање';
  }

  @override
  String get createCustomTemplate => 'Направи прилагођени шаблон';

  @override
  String get allTemplates => 'Сви шаблони';

  @override
  String failedToInstallApp(String appName) {
    return 'Грешка при инсталирању $appName. Покушајте поново.';
  }

  @override
  String errorInstallingApp(String appName, String error) {
    return 'Грешка при инсталирању $appName: $error';
  }

  @override
  String tagSpeaker(int speakerId) {
    return 'Означи говорника $speakerId';
  }

  @override
  String get personNameAlreadyExists => 'Особа са овим именом већ постоји.';

  @override
  String get selectYouFromList => 'Да бисте означили себе, молимо одаберите \"Ви\" са листе.';

  @override
  String get enterPersonsName => 'Унесите име особе';

  @override
  String get addPerson => 'Додај особу';

  @override
  String tagOtherSegmentsFromSpeaker(int selected, int total) {
    return 'Означи остале сегменте од овог говорника ($selected/$total)';
  }

  @override
  String get tagOtherSegments => 'Означи остале сегменте';

  @override
  String get managePeople => 'Управљање особама';

  @override
  String get shareViaSms => 'Дели преко SMS';

  @override
  String get selectContactsToShareSummary => 'Одаберите контакте са којима желите да поделите резиме разговора';

  @override
  String get searchContactsHint => 'Претражите контакте';

  @override
  String contactsSelectedCount(int count) {
    return '$count одабрано';
  }

  @override
  String get clearAllSelection => 'Обриши све';

  @override
  String get selectContactsToShare => 'Одаберите контакте за дељење';

  @override
  String shareWithContactCount(int count) {
    return 'Дели са $count контактом';
  }

  @override
  String shareWithContactsCount(int count) {
    return 'Дели са $count контаката';
  }

  @override
  String get contactsPermissionRequired => 'Потребна дозвола за контакте';

  @override
  String get contactsPermissionRequiredForSms => 'Дозвола за контакте је потребна за дељење преко SMS';

  @override
  String get grantContactsPermissionForSms => 'Молимо дајте дозволу за контакте за дељење преко SMS';

  @override
  String get noContactsWithPhoneNumbers => 'Нема пронађених контаката са бројевима телефона';

  @override
  String get noContactsMatchSearch => 'Нема контаката који одговарају вашој претрази';

  @override
  String get failedToLoadContacts => 'Грешка при учитавању контаката';

  @override
  String get failedToPrepareConversationForSharing => 'Грешка при припремању разговора за дељење. Покушајте поново.';

  @override
  String get couldNotOpenSmsApp => 'Грешка при отварању SMS апликације. Покушајте поново.';

  @override
  String heresWhatWeDiscussed(String link) {
    return 'Ево шта смо управо разговарали: $link';
  }

  @override
  String itemCopiedToClipboard(String item) {
    return '$item копиран у привремену меморију';
  }

  @override
  String connectingToDeviceName(String deviceName) {
    return 'Повезивање на $deviceName';
  }

  @override
  String connectToDeviceName(String deviceName) {
    return 'Повежи на $deviceName';
  }

  @override
  String get recordingDetails => 'Детаљи снимка';

  @override
  String get storageLocationSdCard => 'SD картица';

  @override
  String get storageLocationLimitlessPendant => 'Limitless привезак';

  @override
  String get storageLocationPhone => 'Телефон';

  @override
  String get storageLocationPhoneMemory => 'Телефон (меморија)';

  @override
  String storedOnDevice(String deviceName) {
    return 'Сачувано на $deviceName';
  }

  @override
  String get transferring => 'Пренос у току…';

  @override
  String get transferRequired => 'Потребан пренос';

  @override
  String get downloadingAudioFromSdCard => 'Преузимање аудиа са SD картице вашег уређаја';

  @override
  String get transferRequiredDescription =>
      'Овај снимак је сачуван на SD картици вашег уређаја. Пренесите га на телефон да бисте могли да га слушате или поделите.';

  @override
  String get cancelTransfer => 'Отказати пренос';

  @override
  String get transferToPhone => 'Пренеси на телефон';

  @override
  String get privateAndSecureOnDevice => 'Сачувано на овом телефону';

  @override
  String get recordingInfo => 'Информације о снимку';

  @override
  String get transferInProgress => 'Пренос је у току…';

  @override
  String get shareRecording => 'Дели снимак';

  @override
  String get deleteRecordingConfirmation => 'Ово не може бити опозвано.';

  @override
  String get recordingIdLabel => 'Шифра записа';

  @override
  String get dateTimeLabel => 'Датум и време';

  @override
  String get durationLabel => 'Трајање';

  @override
  String get audioFormatLabel => 'Облик звука';

  @override
  String get storageLocationLabel => 'Место складишта';

  @override
  String get estimatedSizeLabel => 'Процењена величина';

  @override
  String get deviceModelLabel => 'Модел уређаја';

  @override
  String get deviceIdLabel => 'Шифра уређаја';

  @override
  String get statusLabel => 'Статус';

  @override
  String get statusProcessed => 'Обрађено';

  @override
  String get statusUnprocessed => 'Необрађено';

  @override
  String get transferCompleteMessage => 'Пренос је завршен! Сада можете пустити овај снимак.';

  @override
  String transferFailedMessage(String error) {
    return 'Пренос је неуспешан: $error';
  }

  @override
  String get transferCancelled => 'Пренос је отказан';

  @override
  String get bluetoothSyncEnabled => 'Синхронизација путем Bluetooth је омогућена';

  @override
  String get bluetooth => 'Bluetooth';

  @override
  String get bleSpeed => '~30 KB/s преко BLE';

  @override
  String get bluetoothMethodDescription =>
      'Користи стандардну Bluetooth Low Energy везу. Спорија али не утиче на вашу WiFi везу.';

  @override
  String get selected => 'Изабрано';

  @override
  String get selectOption => 'Изабери';

  @override
  String get lowBatteryAlertTitle => 'Обавештење о слабој батерији';

  @override
  String lowBatteryAlertBody(int level) {
    return 'Батерија вам је на $level%. Време је за пуњење! 🔋';
  }

  @override
  String get batteryFullyChargedTitle => 'Omi је потпуно напуњен';

  @override
  String get batteryFullyChargedBody => 'Ваш Omi уређај је потпуно напуњен. Можете га искључити!';

  @override
  String get deviceDisconnectedNotificationTitle => 'Ваш Omi уређај је одсоединут';

  @override
  String get deviceDisconnectedNotificationBody => 'Поново се повезујте да бисте наставили да користите Omi.';

  @override
  String get firmwareUpdateAvailable => 'Ажурирање фирмвера је доступно';

  @override
  String firmwareUpdateAvailableDescription(String version) {
    return 'Ново ажурирање фирмвера ($version) је доступно за ваш Omi уређај. Да ли желите да ажурирате сада?';
  }

  @override
  String get later => 'Касније';

  @override
  String get appDeletedSuccessfully => 'Апликација је успешно избрисана';

  @override
  String get appDeleteFailed => 'Неуспешно брисање апликације. Молим покушајте касније.';

  @override
  String get appVisibilityChangedSuccessfully =>
      'Видљивост апликације је успешно промењена. Може потрајати неколико минута да се рефлектује.';

  @override
  String get errorActivatingAppIntegration =>
      'Грешка при активирању апликације. Ако је ово апликација за интеграцију, проверите да ли је подешавање завршено.';

  @override
  String get errorUpdatingAppStatus => 'Дошло је до грешке при ажурирању статуса апликације.';

  @override
  String get calculatingETA => 'Израчунавање…';

  @override
  String aboutMinutesRemaining(int minutes) {
    return 'Остало је приближно $minutes минута';
  }

  @override
  String get aboutAMinuteRemaining => 'Остало је приближно једна минута';

  @override
  String get almostDone => 'Скоро готово…';

  @override
  String get omiSays => 'Omi каже';

  @override
  String get analyzingYourData => 'Анализирам ваше податке…';

  @override
  String migratingToProtection(String level) {
    return 'Пребацивање на $level заштиту…';
  }

  @override
  String get noDataToMigrateFinalizing => 'Нема података за пребацивање. Завршавање…';

  @override
  String migratingItemsProgress(String itemType, int percentage) {
    return 'Пребацивање $itemType… $percentage%';
  }

  @override
  String get allObjectsMigratedFinalizing => 'Сви објекти су пребачени. Завршавање…';

  @override
  String get migrationErrorOccurred => 'Дошло је до грешке при пребацивању. Молим покушајте поново.';

  @override
  String get migrationComplete => 'Пребацивање је завршено!';

  @override
  String dataProtectedWithSettings(String level) {
    return 'Ваши подаци су сада заштићени новим $level подешавањима.';
  }

  @override
  String get chatsLowercase => 'разговори';

  @override
  String get dataLowercase => 'подаци';

  @override
  String get fallNotificationTitle => 'Ауч';

  @override
  String get fallNotificationBody => 'Да ли сте пали?';

  @override
  String get importantConversationTitle => 'Важан разговор';

  @override
  String get importantConversationBody => 'Управо сте имали важан разговор. Додирните да делите резиме са другима.';

  @override
  String get templateName => 'Назив шаблона';

  @override
  String get templateNameHint => 'нпр. Извлачач задатака са састанака';

  @override
  String get nameMustBeAtLeast3Characters => 'Назив мора имати најмање 3 карактера';

  @override
  String get conversationPromptHint => 'нпр. Извуците задатке, донете одлуке и кључне закључке из датог разговора.';

  @override
  String get pleaseEnterAppPrompt => 'Молим унесите упутство за вашу апликацију';

  @override
  String get promptMustBeAtLeast10Characters => 'Упутство мора имати најмање 10 карактера';

  @override
  String get anyoneCanDiscoverTemplate => 'Свако може открити ваш шаблон';

  @override
  String get onlyYouCanUseTemplate => 'Само вии можете користити овај шаблон';

  @override
  String get generatingDescription => 'Генерисање описа…';

  @override
  String get creatingAppIcon => 'Прављење иконе апликације…';

  @override
  String get installingApp => 'Инсталирање апликације…';

  @override
  String get appCreatedAndInstalled => 'Апликација је креирана и инсталирана!';

  @override
  String get appCreatedSuccessfully => 'Апликација је успешно креирана!';

  @override
  String get failedToCreateApp => 'Неуспешно прављење апликације. Молим покушајте поново.';

  @override
  String get addAppSelectCoreCapability =>
      'Молим одаберите једну другу основну способност за вашу апликацију да наставите';

  @override
  String get addAppSelectPaymentPlan => 'Молим одаберите план плаћања и унесите цену за вашу апликацију';

  @override
  String get addAppSelectCapability => 'Молим одаберите најмање једну способност за вашу апликацију';

  @override
  String get addAppSelectLogo => 'Молим одаберите логотип за вашу апликацију';

  @override
  String get addAppEnterChatPrompt => 'Молим унесите упутство за чет за вашу апликацију';

  @override
  String get addAppEnterConversationPrompt => 'Молим унесите упутство за разговор за вашу апликацију';

  @override
  String get addAppSelectTriggerEvent => 'Молим одаберите дogan event за вашу апликацију';

  @override
  String get addAppEnterWebhookUrl => 'Молим унесите webhook URL за вашу апликацију';

  @override
  String get addAppSelectCategory => 'Молим одаберите категорију за вашу апликацију';

  @override
  String get addAppFillRequiredFields => 'Молим попуните сва обавезна поља исправно';

  @override
  String get addAppUpdatedSuccess => 'Апликација је успешно ажурирана 🚀';

  @override
  String get addAppUpdateFailed => 'Неуспешно ажурирање апликације. Молим покушајте касније';

  @override
  String get addAppSubmittedSuccess => 'Апликација је успешно послата 🚀';

  @override
  String addAppErrorOpeningFilePicker(String message) {
    return 'Грешка при отварању избирача датотека: $message';
  }

  @override
  String addAppErrorSelectingImage(String error) {
    return 'Грешка при избору слике: $error';
  }

  @override
  String get addAppPhotosPermissionDenied =>
      'Дозвола за слике је одбијена. Молим дозволите приступ сликама да одабрате слику';

  @override
  String get addAppErrorSelectingImageRetry => 'Грешка при избору слике. Молим покушајте поново.';

  @override
  String addAppErrorSelectingThumbnail(String error) {
    return 'Грешка при избору смањене слике: $error';
  }

  @override
  String get addAppErrorSelectingThumbnailRetry => 'Грешка при избору смањене слике. Молим покушајте поново.';

  @override
  String get addAppCapabilityConflictWithPersona => 'Остале способности се не могу одабрати са Persona';

  @override
  String get addAppPersonaConflictWithCapabilities => 'Persona се не може одабрати са осталим способностима';

  @override
  String get paymentFailedToFetchCountries => 'Неуспешно преузимање подржаних земаља. Молим покушајте касније.';

  @override
  String get paymentFailedToSetDefault => 'Неуспешно подешавање подразумеване методе плаћања. Молим покушајте касније.';

  @override
  String get paymentFailedToSavePaypal => 'Неуспешно чување PayPal детаља. Молим покушајте касније.';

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
  String get paymentStatusConnected => 'Повезано';

  @override
  String get paymentStatusNotConnected => 'Није повезано';

  @override
  String get paymentAppCost => 'Цена апликације';

  @override
  String get paymentEnterValidAmount => 'Молим унесите исправну суму';

  @override
  String get paymentEnterAmountGreaterThanZero => 'Молим унесите суму већу од 0';

  @override
  String get paymentPlan => 'План плаћања';

  @override
  String get paymentNoneSelected => 'Ништа није изабрано';

  @override
  String get aiGenPleaseEnterDescription => 'Молим унесите опис за вашу апликацију';

  @override
  String get aiGenCreatingAppIcon => 'Прављење иконе апликације…';

  @override
  String aiGenErrorOccurredWithDetails(String message) {
    return 'Дошло је до грешке: $message';
  }

  @override
  String get aiGenAppCreatedSuccessfully => 'Апликација је успешно креирана!';

  @override
  String get aiGenFailedToCreateApp => 'Неуспешно прављење апликације';

  @override
  String get aiGenErrorWhileCreatingApp => 'Дошло је до грешке при прављењу апликације';

  @override
  String get aiGenFailedToGenerateApp => 'Неуспешна генерација апликације. Молим покушајте поново.';

  @override
  String get aiGenFailedToRegenerateIcon => 'Неуспешна регенерација иконе';

  @override
  String get aiGenPleaseGenerateAppFirst => 'Молим прво генеришите апликацију';

  @override
  String get nextButton => 'Даље';

  @override
  String get connectOmiDevice => 'Повежи Omi уређај';

  @override
  String planSwitchingDescriptionWithTitle(String title) {
    return 'Прелазите са Неограниченог плана на $title.';
  }

  @override
  String get planUpgradeScheduledMessage =>
      'Надоградња је заказана! Ваш месечни план наставља до краја периода наплате, а затим се аутоматски пребацује на годишњи.';

  @override
  String get couldNotSchedulePlanChange => 'Није могуће заказати промену плана. Молим покушајте поново.';

  @override
  String get subscriptionReactivatedDefault =>
      'Ваша претплата је реактивирана! Нема наплате сада - биће вам наплаћено на крају текућег периода.';

  @override
  String get subscriptionSuccessfulCharged => 'Претплата је успешна! Наплаћена вам је за нови период наплате.';

  @override
  String get couldNotProcessSubscription => 'Није могуће обработити претплату. Молим покушајте поново.';

  @override
  String get couldNotLaunchUpgradePage => 'Није могуће отворити страну за надоградњу. Молим покушајте поново.';

  @override
  String get transcriptionJsonPlaceholder => 'Уклоните вашу JSON конфигурацију овде…';

  @override
  String get transcriptionSourceOmi => 'Omi';

  @override
  String get pricePlaceholder => '0.00';

  @override
  String importErrorOpeningFilePicker(String message) {
    return 'Грешка при отварању избирача датотека: $message';
  }

  @override
  String importErrorGeneric(String error) {
    return 'Грешка: $error';
  }

  @override
  String get mergeConversationsSuccessTitle => 'Разговори су успешно спојени';

  @override
  String mergeConversationsSuccessBody(int count) {
    return '$count разговора је успешно спојено';
  }

  @override
  String get actionItemReminderTitle => 'Omi подсетник';

  @override
  String deviceDisconnectedTitle(String deviceName) {
    return '$deviceName је одсоединут';
  }

  @override
  String deviceDisconnectedBody(String deviceName) {
    return 'Молим повезујте се да наставите са коришћењем $deviceName.';
  }

  @override
  String get onboardingSignIn => 'Пријави се';

  @override
  String get onboardingYourName => 'Ваше име';

  @override
  String get onboardingLanguage => 'Језик';

  @override
  String get onboardingPermissions => 'Дозволе';

  @override
  String get onboardingComplete => 'Заврши';

  @override
  String get onboardingWelcomeToOmi => 'Добро дошли у Omi';

  @override
  String get onboardingTellUsAboutYourself => 'Расскажите нам о себи';

  @override
  String get onboardingYoureAllSet => 'Сви сте спремни';

  @override
  String get searchTranscriptOrSummary => 'Претражите транскрипт или резиме';

  @override
  String get appNotAvailable => 'Упс! Чини се да апликација коју тражите није доступна.';

  @override
  String get failedToConnectTodoist => 'Неуспешна веза са Todoist';

  @override
  String get failedToConnectAsana => 'Неуспешна веза са Asana';

  @override
  String get failedToConnectGoogleTasks => 'Неуспешна веза са Google Tasks';

  @override
  String get failedToConnectClickUp => 'Неуспешна веза са ClickUp';

  @override
  String failedToConnectServiceWithError(String serviceName, String error) {
    return 'Неуспешна веза са $serviceName: $error';
  }

  @override
  String get successfullyConnectedTodoist => 'Успешно повезани са Todoist!';

  @override
  String get failedToConnectTodoistRetry => 'Неуспешна веза са Todoist. Молим покушајте поново.';

  @override
  String get successfullyConnectedAsana => 'Успешно повезани са Asana!';

  @override
  String get failedToConnectAsanaRetry => 'Неуспешна веза са Asana. Молим покушајте поново.';

  @override
  String get successfullyConnectedGoogleTasks => 'Успешно повезани са Google Tasks!';

  @override
  String get failedToConnectGoogleTasksRetry => 'Неуспешна веза са Google Tasks. Молим покушајте поново.';

  @override
  String get successfullyConnectedClickUp => 'Успешно повезани са ClickUp!';

  @override
  String get failedToConnectClickUpRetry => 'Неуспешна веза са ClickUp. Молим покушајте поново.';

  @override
  String get successfullyConnectedNotion => 'Успешно повезани са Notion!';

  @override
  String get failedToRefreshNotionStatus => 'Неуспешна освежавање статуса Notion povezаности.';

  @override
  String get successfullyConnectedGoogle => 'Успешно повезани са Google!';

  @override
  String get failedToRefreshGoogleStatus => 'Неуспешна освежавање статуса Google povezаности.';

  @override
  String get successfullyConnectedWhoop => 'Успешно повезани са Whoop!';

  @override
  String get failedToRefreshWhoopStatus => 'Неуспешна освежавање статуса Whoop povezаности.';

  @override
  String get successfullyConnectedGitHub => 'Успешно повезани са GitHub!';

  @override
  String get failedToRefreshGitHubStatus => 'Неуспешна освежавање статуса GitHub povezаности.';

  @override
  String get authFailedToSignInWithGoogle => 'Неуспешна пријава са Google, молим покушајте поново.';

  @override
  String get authenticationFailed => 'Аутентификација је неуспешна. Молим покушајте поново.';

  @override
  String get authFailedToSignInWithApple => 'Неуспешна пријава са Apple, молим покушајте поново.';

  @override
  String get authAppleSignInFailedUseGoogle =>
      'Пријава преко Apple-а није успела. Покушајте поново или наставите са Google-ом.';

  @override
  String get authFailedToRetrieveToken => 'Неуспешно преузимање firebase токена, молим покушајте поново.';

  @override
  String get authUnexpectedErrorFirebase => 'Неочекивана грешка при пријави, Firebase грешка, молим покушајте поново.';

  @override
  String get authUnexpectedError => 'Неочекивана грешка при пријави, молим покушајте поново';

  @override
  String get accountSignInMethods => 'Начини пријављивања';

  @override
  String get accountAddSignInMethod => 'Додај начин пријављивања';

  @override
  String get accountAddSignInMethodDetails =>
      'Додајте начин пријављивања на овај Omi налог. Ваш пакет, снимци и интеграције остају на овом налогу.';

  @override
  String get accountSignInConflictTitle => 'Овај начин пријављивања припада другом налогу';

  @override
  String get accountSignInConflictDetails =>
      'И даље сте на овом налогу. Сваки Omi налог задржава свој пакет, снимке и интеграције.';

  @override
  String get accountSignInMethodAdded => 'Начин пријављивања је додат';

  @override
  String get authFailedToLinkGoogle => 'Неуспешна повезивање са Google, молим покушајте поново.';

  @override
  String get authFailedToLinkApple => 'Неуспешна повезивање са Apple, молим покушајте поново.';

  @override
  String get onboardingBluetoothRequired => 'Дозвола за Bluetooth је потребна да бисте се повезали на ваш уређај.';

  @override
  String get onboardingBluetoothDeniedSystemPrefs =>
      'Дозвола за Bluetooth је одбијена. Молим дајте дозволу у Системским преферентијама.';

  @override
  String onboardingBluetoothStatusCheckPrefs(String status) {
    return 'Статус дозволе за Bluetooth: $status. Молим проверите Системске преференције.';
  }

  @override
  String onboardingFailedCheckBluetooth(String error) {
    return 'Неуспешна провера дозволе за Bluetooth: $error';
  }

  @override
  String get onboardingNotificationDeniedSystemPrefs =>
      'Дозвола за обавештења је одбијена. Молим дајте дозволу у Системским преферентијама.';

  @override
  String get onboardingNotificationDeniedNotifications =>
      'Дозвола за обавештења је одбијена. Молим дајте дозволу у Системским преферентијама > Обавештења.';

  @override
  String onboardingNotificationStatusCheckPrefs(String status) {
    return 'Статус дозволе за обавештења: $status. Молим проверите Системске преференције.';
  }

  @override
  String onboardingFailedCheckNotification(String error) {
    return 'Неуспешна провера дозволе за обавештења: $error';
  }

  @override
  String get onboardingLocationGrantInSettings =>
      'Молим дајте дозволу за локацију у Подешавањима > Приватност и безбедност > Услуге локације';

  @override
  String get onboardingMicrophoneRequired => 'Дозвола за микрофон је потребна за снимање.';

  @override
  String get onboardingMicrophoneDenied =>
      'Дозвола за микрофон је одбијена. Молим дајте дозволу у Системским преферентијама > Приватност и безбедност > Микрофон.';

  @override
  String onboardingMicrophoneStatusCheckPrefs(String status) {
    return 'Статус дозволе за микрофон: $status. Молим проверите Системске преференције.';
  }

  @override
  String onboardingFailedCheckMicrophone(String error) {
    return 'Неуспешна провера дозволе за микрофон: $error';
  }

  @override
  String get onboardingScreenCaptureRequired => 'Дозвола за снимање екрана је потребна за снимање системског звука.';

  @override
  String get onboardingScreenCaptureDenied =>
      'Дозвола за снимање екрана је одбијена. Молим дајте дозволу у Системским преферентијама > Приватност и безбедност > Снимање екрана.';

  @override
  String onboardingScreenCaptureStatusCheckPrefs(String status) {
    return 'Статус дозволе за снимање екрана: $status. Молим проверите Системске преференције.';
  }

  @override
  String onboardingFailedCheckScreenCapture(String error) {
    return 'Неуспешна провера дозволе за снимање екрана: $error';
  }

  @override
  String get onboardingAccessibilityRequired =>
      'Дозвола за приступачност је потребна за детектовање веб сајта мајтинга.';

  @override
  String onboardingAccessibilityStatusCheckPrefs(String status) {
    return 'Статус дозволе за приступачност: $status. Молим проверите Системске преференције.';
  }

  @override
  String onboardingFailedCheckAccessibility(String error) {
    return 'Неуспешна провера дозволе за приступачност: $error';
  }

  @override
  String get msgCameraNotAvailable => 'Снимање камере није доступно на овој платформи';

  @override
  String get msgCameraPermissionDenied => 'Дозвола за камеру је одбијена. Молим дозволите приступ камери';

  @override
  String msgCameraAccessError(String error) {
    return 'Грешка при приступу камери: $error';
  }

  @override
  String get msgPhotoError => 'Грешка при прављењу слике. Молим покушајте поново.';

  @override
  String get msgMaxImagesLimit => 'Можете одабрати максимално 4 слике';

  @override
  String msgFilePickerError(String error) {
    return 'Грешка при отварању избирача датотека: $error';
  }

  @override
  String msgSelectImagesError(String error) {
    return 'Грешка при избору слика: $error';
  }

  @override
  String get msgPhotosPermissionDenied =>
      'Дозвола за слике је одбијена. Молим дозволите приступ сликама да одабрате слике';

  @override
  String get msgSelectImagesGenericError => 'Грешка при избору слика. Молим покушајте поново.';

  @override
  String get msgMaxFilesLimit => 'Можете одабрати максимално 4 датотеке';

  @override
  String msgSelectFilesError(String error) {
    return 'Грешка при избору датотека: $error';
  }

  @override
  String get msgSelectFilesGenericError => 'Грешка при избору датотека. Молим покушајте поново.';

  @override
  String get msgUploadFileFailed => 'Неуспешно отпремање датотеке, молим покушајте касније';

  @override
  String get msgReadingMemories => 'Читам ваше успомене…';

  @override
  String get msgLearningMemories => 'Учим из ваших успомена…';

  @override
  String get msgUploadAttachedFileFailed => 'Неуспешно отпремање приложене датотеке.';

  @override
  String captureRecordingError(String error) {
    return 'Дошло је до грешке при снимању: $error';
  }

  @override
  String captureRecordingStoppedDisplayIssue(String reason) {
    return 'Снимање је заустављено: $reason. Можда ћете морати да поново повежете екстерне дисплеје или да поново почнете снимање.';
  }

  @override
  String get captureMicrophonePermissionRequired => 'Потребна је дозвола за микрофон';

  @override
  String get captureMicrophonePermissionInSystemPreferences => 'Дајте дозволу за микрофон у Системским преферентијама';

  @override
  String get captureScreenRecordingPermissionRequired => 'Потребна је дозвола за снимање екрана';

  @override
  String get captureDisplayDetectionFailed => 'Детектовање дисплеја је неуспешно. Снимање је заустављено.';

  @override
  String get devModeInvalidAudioBytesWebhookUrl => 'Неисправан webhook URL за аудио бајтове';

  @override
  String get devModeInvalidRealtimeTranscriptWebhookUrl => 'Неисправан webhook URL за реално време транскрипта';

  @override
  String get devModeInvalidConversationCreatedWebhookUrl => 'Неисправан webhook URL за креирани разговор';

  @override
  String get devModeInvalidDaySummaryWebhookUrl => 'Неисправан webhook URL за дневни резиме';

  @override
  String get devModeSettingsSaved => 'Подешавања су сачувана!';

  @override
  String get voiceFailedToTranscribe => 'Неуспешна транскрипција аудиа';

  @override
  String get pdfTranscriptExport => 'Извоз транскрипта';

  @override
  String get pdfConversationExport => 'Извоз разговора';

  @override
  String pdfTitleLabel(String title) {
    return 'Наслов: $title';
  }

  @override
  String get conversationNewIndicator => 'Ново';

  @override
  String conversationPhotosCount(int count) {
    return '$count слика';
  }

  @override
  String get mergingStatus => 'Спајање…';

  @override
  String timeSecsSingular(int count) {
    return '$count сек';
  }

  @override
  String timeSecsPlural(int count) {
    return '$count секи';
  }

  @override
  String timeMinSingular(int count) {
    return '$count мин';
  }

  @override
  String timeMinsPlural(int count) {
    return '$count мина';
  }

  @override
  String timeMinsAndSecs(int mins, int secs) {
    return '$mins мина $secs секи';
  }

  @override
  String timeHourSingular(int count) {
    return '$count час';
  }

  @override
  String timeHoursPlural(int count) {
    return '$count часова';
  }

  @override
  String timeHoursAndMins(int hours, int mins) {
    return '$hours часова $mins мина';
  }

  @override
  String timeDaySingular(int count) {
    return '$count дан';
  }

  @override
  String timeDaysPlural(int count) {
    return '$count дана';
  }

  @override
  String timeDaysAndHours(int days, int hours) {
    return '$days дана $hours часова';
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
  String get moveToFolder => 'Премести у фасциклу';

  @override
  String get noFoldersAvailable => 'Нема доступних фасцикли';

  @override
  String get newFolder => 'Нова фасцикла';

  @override
  String get color => 'Боја';

  @override
  String get waitingForDevice => 'Чекање на уређај…';

  @override
  String get saySomething => 'Реците нешто…';

  @override
  String get initialisingSystemAudio => 'Инијализирање системског звука';

  @override
  String get stopRecording => 'Заустави снимање';

  @override
  String get continueRecording => 'Настави снимање';

  @override
  String get initialisingRecorder => 'Инијализирање снимача';

  @override
  String get pauseRecording => 'Паузирај снимање';

  @override
  String get resumeRecording => 'Настави снимање';

  @override
  String get noDailyRecapsYet => 'Нема дневних резимеа за сада';

  @override
  String get dailyRecapsDescription => 'Ваши дневни резимеи ће се појавити овде када буду генерисани';

  @override
  String largeTimeGapDetected(String gap) {
    return 'Откривена велика временска разлика ($gap)';
  }

  @override
  String largeTimeGapsDetected(String gaps) {
    return 'Откривене велике временске разлике ($gaps)';
  }

  @override
  String get appleHealthNotAvailable => 'Apple Health није доступна на овом уређају';

  @override
  String get downloadAudio => 'Преузми звук';

  @override
  String get audioDownloadSuccess => 'Звук је успешно преузет';

  @override
  String get audioDownloadFailed => 'Неуспешно преузимање звука';

  @override
  String get downloadingAudio => 'Преузимање звука…';

  @override
  String get shareAudio => 'Дели звук';

  @override
  String get preparingAudio => 'Припремање звука';

  @override
  String get gettingAudioFiles => 'Преузимање аудио датотека…';

  @override
  String get downloadingAudioProgress => 'Преузимање звука';

  @override
  String get processingAudio => 'Обрада звука';

  @override
  String get combiningAudioFiles => 'Комбиновање аудио датотека…';

  @override
  String get audioReady => 'Звук је спреман';

  @override
  String get openingShareSheet => 'Отварање листе дељења…';

  @override
  String get audioShareFailed => 'Дељење је неуспешно';

  @override
  String get dailyRecaps => 'Дневни резимеи';

  @override
  String get removeFilter => 'Уклони филтер';

  @override
  String get categoryConversationAnalysis => 'Анализа разговора';

  @override
  String get categoryHealth => 'Здравље';

  @override
  String get categoryEducation => 'Образовање';

  @override
  String get categoryCommunication => 'Комуникација';

  @override
  String get categoryEmotionalSupport => 'Емоционална подршка';

  @override
  String get categoryProductivity => 'Продуктивност';

  @override
  String get categoryEntertainment => 'Забава';

  @override
  String get categoryFinancial => 'Финансије';

  @override
  String get categoryTravel => 'Путовање';

  @override
  String get categorySafety => 'Безбедност';

  @override
  String get categoryShopping => 'Куповање';

  @override
  String get categorySocial => 'Друштво';

  @override
  String get categoryNews => 'Вести';

  @override
  String get categoryUtilities => 'Услужни програми';

  @override
  String get categoryOther => 'Остало';

  @override
  String get capabilityChat => 'Чет';

  @override
  String get capabilityConversations => 'Разговори';

  @override
  String get capabilityExternalIntegration => 'Екстерна интеграција';

  @override
  String get capabilityNotification => 'Обавештење';

  @override
  String get triggerAudioBytes => 'Аудио бајтови';

  @override
  String get triggerConversationCreation => 'Прављење разговора';

  @override
  String get triggerTranscriptProcessed => 'Транскрипт је обрађен';

  @override
  String get actionCreateConversations => 'Прави разговоре';

  @override
  String get actionCreateMemories => 'Прави успомене';

  @override
  String get actionReadConversations => 'Читај разговоре';

  @override
  String get actionReadMemories => 'Читај успомене';

  @override
  String get actionReadTasks => 'Читај задатке';

  @override
  String get scopeUserName => 'Користничко име';

  @override
  String get scopeUserFacts => 'Кориснички чињенице';

  @override
  String get scopeUserConversations => 'Кориснички разговори';

  @override
  String get scopeUserChat => 'Кориснички чет';

  @override
  String get capabilitySummary => 'Резиме';

  @override
  String get capabilityFeatured => 'Препоручено';

  @override
  String get capabilityTasks => 'Задаци';

  @override
  String get capabilityIntegrations => 'Интеграције';

  @override
  String get categoryProductivityLifestyle => 'Продуктивност и начин живота';

  @override
  String get categorySocialEntertainment => 'Друштво и забава';

  @override
  String get categoryProductivityTools => 'Продуктивност и алати';

  @override
  String get categoryPersonalWellness => 'Лично добростање и начин живота';

  @override
  String get rating => 'Оцена';

  @override
  String get categories => 'Категорије';

  @override
  String get sortBy => 'Сортирај';

  @override
  String get highestRating => 'Највиша оцена';

  @override
  String get lowestRating => 'Најнижа оцена';

  @override
  String get resetFilters => 'Ресетуј филтере';

  @override
  String get applyFilters => 'Примени филтере';

  @override
  String get mostInstalls => 'Највише инсталација';

  @override
  String get couldNotOpenUrl => 'Не могу отворити УРЛ. Покушај поново.';

  @override
  String get newTask => 'Нов задатак';

  @override
  String get viewAll => 'Погледај све';

  @override
  String get expand => 'Прошири';

  @override
  String get addTask => 'Додај задатак';

  @override
  String get addMcpServer => 'Додај MCP сервер';

  @override
  String get connectExternalAiTools => 'Повежи екстерне ВИ алате';

  @override
  String get mcpServerUrl => 'MCP сервер УРЛ';

  @override
  String mcpServerConnected(int count) {
    return '$count алата су успешно повезана';
  }

  @override
  String get mcpSignInNeeded => 'За ову везу потребна је нова пријава.';

  @override
  String get mcpConnectionFailed => 'Неуспело повезивање на MCP сервер';

  @override
  String get authorizingMcpServer => 'Аутентификовање…';

  @override
  String get whereDidYouHearAboutOmi => 'Како си сазнао за нас?';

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
  String get friendWordOfMouth => 'Пријатељ';

  @override
  String get otherSource => 'Друго';

  @override
  String get pleaseSpecify => 'Молимо наведи';

  @override
  String get event => 'Догађај';

  @override
  String get coworker => 'Колега';

  @override
  String get linkedIn => 'LinkedIn';

  @override
  String get appStore => 'App Store';

  @override
  String get googleSearch => 'Google претрага';

  @override
  String get audioPlaybackUnavailable => 'Аудио датотека није доступна за пуштање';

  @override
  String get audioPlaybackFailed => 'Не могу пустити аудио. Датотека може бити оштећена или недостаје.';

  @override
  String get connectionGuide => 'Водич за повезивање';

  @override
  String get iveDoneThis => 'Урадио/ла сам ово';

  @override
  String get pairNewDevice => 'Упари нов уређај';

  @override
  String get dontSeeYourDevice => 'Не видиш свој уређај?';

  @override
  String get reportAnIssue => 'Пријави проблем';

  @override
  String get pairingTitleOmi => 'Укључи Omi';

  @override
  String get pairingDescOmi =>
      'Притисните дугме и држите га док Omi не завибрира. Црвено светло значи да је уређај укључен и спреман за упаривање.';

  @override
  String get pairingTitleOmiDevkit => 'Постави Omi DevKit у режим паривања';

  @override
  String get pairingDescOmiDevkit =>
      'Притисни дугме једном да укључиш. LED ће трептати наранџасто када је у режиму паривања.';

  @override
  String get pairingTitleOmiGlass => 'Укључи Omi Glass';

  @override
  String get pairingDescOmiGlass => 'Укључи притиском на боково дугме 3 секунде.';

  @override
  String get pairingTitlePlaudNote => 'Постави Plaud Note у режим паривања';

  @override
  String get pairingDescPlaudNote =>
      'Притисни и држи боково дугме 2 секунде. Црвена LED ће трептати када је спремна за паривање.';

  @override
  String get pairingTitleBee => 'Постави Bee у режим паривања';

  @override
  String get pairingDescBee => 'Притисни дугме 5 пута узастопно. Светло ће почети да трепти плаво и зелено.';

  @override
  String get pairingTitleLimitless => 'Постави Limitless у режим паривања';

  @override
  String get pairingDescLimitless =>
      'Када су светла видљива, притисни једном и затим притисни и држи док уређај не покаже розо светло, затим отпусти.';

  @override
  String get pairingTitleFriendPendant => 'Постави Friend Pendant у режим паривања';

  @override
  String get pairingDescFriendPendant =>
      'Притисни дугме на привеску да га укључиш. Аутоматски ће ући у режим паривања.';

  @override
  String get pairingTitleFieldy => 'Постави Fieldy у режим паривања';

  @override
  String get pairingDescFieldy => 'Притисни и држи уређај док се светло не појави да га укључиш.';

  @override
  String get pairingTitleAppleWatch => 'Повежи Apple Watch';

  @override
  String get pairingDescAppleWatch =>
      'Инсталирај и отвори Omi апликацију на Apple Watch, затим притисни \"Повежи\" у апликацији.';

  @override
  String get pairingTitleNeoOne => 'Постави Neo One у режим паривања';

  @override
  String get pairingDescNeoOne => 'Притисни и држи дугме за напајање док LED не трепти. Уређај ће бити открив.';

  @override
  String get downloadingFromDevice => 'Преузимање са уређаја';

  @override
  String get reconnectingToInternet => 'Поновно повезивање на интернет…';

  @override
  String uploadingToCloud(int current, int total) {
    return 'Слање $current од $total';
  }

  @override
  String get processingOnServer => 'Обработка на серверу…';

  @override
  String processingOnServerProgress(int current, int total) {
    return 'Обработка… $current/$total сегмената';
  }

  @override
  String get processedStatus => 'Обработена';

  @override
  String get corruptedStatus => 'Оштећена';

  @override
  String nPending(int count) {
    return '$count на чекању';
  }

  @override
  String nProcessed(int count) {
    return '$count обработена';
  }

  @override
  String get synced => 'Синхронизована';

  @override
  String get noPendingRecordings => 'Нема снимака на чекању';

  @override
  String get noProcessedRecordings => 'Нема обработених снимака';

  @override
  String get pending => 'На чекању';

  @override
  String whatsNewInVersion(String version) {
    return 'Шта је ново у верзији $version';
  }

  @override
  String get addToYourTaskList => 'Додај на твој списак задатака?';

  @override
  String get failedToCreateShareLink => 'Неуспело прављење линка за дељење';

  @override
  String get deleteGoal => 'Избриши циљ';

  @override
  String get deviceUpToDate => 'Твој уређај је најновија верзија';

  @override
  String get wifiConfiguration => 'WiFi конфигурација';

  @override
  String get wifiConfigurationSubtitle => 'Унеси своје WiFi акредитиве да би уређај могао да преузме firmware.';

  @override
  String get networkNameSsid => 'Назив мреже (SSID)';

  @override
  String get enterWifiNetworkName => 'Унеси назив WiFi мреже';

  @override
  String get enterWifiPassword => 'Унеси WiFi лозинку';

  @override
  String get appIconLabel => 'Икона апликације';

  @override
  String get onboardingWhatIKnowAboutYouTitle => 'Ево шта знам о теби';

  @override
  String get onboardingWhatIKnowAboutYouDescription => 'Ова мапа се ажурира док Omi учи из твојих разговора.';

  @override
  String get apiEnvironment => 'API окружење';

  @override
  String get production => 'Производна верзија';

  @override
  String get staging => 'Staging';

  @override
  String get switchRequiresRestart => 'Преуслањање захтева рестартовање апликације';

  @override
  String get switchApiConfirmTitle => 'Промени API окружење';

  @override
  String switchApiConfirmBody(String environment) {
    return 'Промени на $environment? Мораћеш затворити и отворити апликацију да би се промене применила.';
  }

  @override
  String get switchAndRestart => 'Промени';

  @override
  String get stagingDisclaimer =>
      'Staging може бити пун грешака, има неусаглашене перформансе и подаци могу бити изгубљени. Користи само за тестирање.';

  @override
  String get apiEnvSavedRestartRequired => 'Сачувано. Затвори и поново отвори апликацију да би се применила.';

  @override
  String get shared => 'Дељено';

  @override
  String get onlyYouCanSeeConversation => 'Само ти можеш видети овај разговор';

  @override
  String get anyoneWithLinkCanView => 'Било ко са линком може видети';

  @override
  String get tasksCleanTodayTitle => 'Очисти данашње задатке?';

  @override
  String get tasksCleanTodayMessage => 'Ово ће уклонити само време истека';

  @override
  String get tasksOverdue => 'Просрочени';

  @override
  String get phoneCallsWithOmi => 'Телефонски позиви са Omi';

  @override
  String get phoneCallsSubtitle => 'Направи позиве са трансцирпцијом у реално време';

  @override
  String get phoneSetupStep1Title => 'Потврди твој телефонски број';

  @override
  String get phoneSetupStep1Subtitle => 'Позваћемо те да потврдимо да је твој';

  @override
  String get phoneSetupStep2Title => 'Унеси код за потврду';

  @override
  String get phoneSetupStep2Subtitle => 'Кратки код који ћеш унети у позиву';

  @override
  String get phoneSetupStep3Title => 'Почни да позиваш своје контакте';

  @override
  String get phoneSetupStep3Subtitle => 'Са трансцирпцијом у реално време';

  @override
  String get phoneGetStarted => 'Почни';

  @override
  String get callRecordingConsentDisclaimer => 'Снимање позива може захтевати сагласност у твој јурисдикцији';

  @override
  String get enterYourNumber => 'Унеси свој број';

  @override
  String get phoneNumberCallerIdHint => 'Када буде потврђен, ово постаје твој ID позиваоца';

  @override
  String get phoneNumberHint => 'Телефонски број';

  @override
  String get failedToStartVerification => 'Неуспело покретање верификације';

  @override
  String get phoneContinue => 'Настави';

  @override
  String get verifyYourNumber => 'Потврди свој број';

  @override
  String get answerTheCallFrom => 'Одговори на позив од';

  @override
  String get onTheCallEnterThisCode => 'У позиву, унеси овај код';

  @override
  String get followTheVoiceInstructions => 'Следи гласовне инструкције';

  @override
  String get statusCalling => 'Позивање…';

  @override
  String get statusCallInProgress => 'Позив је у току';

  @override
  String get statusVerifiedLabel => 'Потврђено';

  @override
  String get statusCallMissed => 'Позив пропуштен';

  @override
  String get statusTimedOut => 'Време истекло';

  @override
  String get phoneTryAgain => 'Покушај поново';

  @override
  String get phonePageTitle => 'Телефон';

  @override
  String get phoneContactsTab => 'Контакти';

  @override
  String get phoneKeypadTab => 'Тастатура';

  @override
  String get grantContactsAccess => 'Дозволи приступ твојим контактима';

  @override
  String get phoneAllow => 'Дозволи';

  @override
  String get phoneSearchHint => 'Претрага';

  @override
  String get phoneNoContactsFound => 'Нема пронађених контаката';

  @override
  String get phoneEnterNumber => 'Унеси број';

  @override
  String get failedToStartCall => 'Неуспело покретање позива';

  @override
  String get callStateConnecting => 'Повезивање…';

  @override
  String get callStateRinging => 'Звони…';

  @override
  String get callStateEnded => 'Позив завршен';

  @override
  String get callStateFailed => 'Позив неуспешан';

  @override
  String get transcriptPlaceholder => 'Трансцирпција ће се појавити овде…';

  @override
  String get phoneUnmute => 'Укључи звук';

  @override
  String get phoneMute => 'Искључи звук';

  @override
  String get phoneSpeaker => 'Звучник';

  @override
  String get phoneEndCall => 'Заврши';

  @override
  String get phoneCallSettingsTitle => 'Подешавања телефонског позива';

  @override
  String get showPhoneCallButtonTitle => 'Прикажи дугме за позив';

  @override
  String get showPhoneCallButtonDesc => 'Прикажи дугме за телефонски позив на почетном екрану';

  @override
  String get yourVerifiedNumbers => 'Твоји потврђени бројеви';

  @override
  String get verifiedNumbersDescription => 'Када позиваш неког, видећу овај број на телефону';

  @override
  String get noVerifiedNumbers => 'Нема потврђених бројева';

  @override
  String deletePhoneNumberConfirm(String phoneNumber) {
    return 'Избриши $phoneNumber?';
  }

  @override
  String get deletePhoneNumberWarning => 'Мораћеш поново да потвردиш да направиш позиве';

  @override
  String get phoneDeleteButton => 'Избриши';

  @override
  String verifiedMinutesAgo(int minutes) {
    return 'Потврђено пре $minutesм';
  }

  @override
  String verifiedHoursAgo(int hours) {
    return 'Потврђено пре $hoursч';
  }

  @override
  String verifiedDaysAgo(int days) {
    return 'Потврђено пре $daysд';
  }

  @override
  String verifiedOnDate(String date) {
    return 'Потврђено $date';
  }

  @override
  String get verifiedFallback => 'Потврђено';

  @override
  String get callAlreadyInProgress => 'Позив је већ у току';

  @override
  String get failedToGetCallToken => 'Неуспело добијање позив токена. Прво потврди твој телефонски број.';

  @override
  String get failedToInitializeCallService => 'Неуспело иницијализовање услуге позива';

  @override
  String get speakerLabelYou => 'Ти';

  @override
  String get speakerLabelUnknown => 'Непозната';

  @override
  String get showDailyScoreOnHomepage => 'Прикажи дневну оцену на почетној страни';

  @override
  String get showTasksOnHomepage => 'Прикажи задатке на почетној страни';

  @override
  String get phoneCallsUnlimitedOnly => 'Телефонски позиви преко Omi';

  @override
  String get phoneCallsUpsellSubtitle =>
      'Направи позиве преко Omi и добиј трансцирпцију у реално време, аутоматске резиме и више. Доступно искључиво за Unlimited план кориснике.';

  @override
  String get phoneCallsUpsellFeature1 => 'Трансцирпција у реално време за сваки позив';

  @override
  String get phoneCallsUpsellFeature2 => 'Аутоматски резимеи позива и задаци';

  @override
  String get phoneCallsUpsellFeature3 => 'Примаоци виде твој прави број, а не насумичан';

  @override
  String get phoneCallsUpgradeButton => 'Надогради на Unlimited';

  @override
  String get phoneCallsMaybeLater => 'Можда касније';

  @override
  String get deleteSynced => 'Избриши синхронизовано';

  @override
  String get deletePending => 'Избриши на чекању';

  @override
  String get deleteAll => 'Избриши све';

  @override
  String nFiles(int count) {
    return '$count снимка';
  }

  @override
  String get manageStorage => 'Управљај складиштем';

  @override
  String get phoneKeypad => 'Тастатура';

  @override
  String get phoneHideKeypad => 'Скриј тастатуру';

  @override
  String get fairUsePolicy => 'Честита употреба';

  @override
  String get fairUseLoadError => 'Не могу учитати статус честите употребе. Молимо покушај поново.';

  @override
  String get fairUseStatusNormal => 'Твоја употреба је у нормалним границама.';

  @override
  String get fairUseStageNormal => 'Нормално';

  @override
  String get fairUseStageWarning => 'Упозорење';

  @override
  String get fairUseStageThrottle => 'Ограничена';

  @override
  String get fairUseStageRestrict => 'Ограничена јако';

  @override
  String get fairUseSpeechUsage => 'Употреба говора';

  @override
  String get fairUseToday => 'Данас';

  @override
  String get fairUse3Day => '3-дневно кољење';

  @override
  String get fairUseWeekly => 'Недељно кољење';

  @override
  String get fairUseAboutTitle => 'О честитој употреби';

  @override
  String get fairUseAboutBody =>
      'Omi је направљен за личне разговоре, састанке и живе интеракције. Употреба се мери временом у којем говорите, а не временом повезивања. Ако је ваша употреба знатно већа од уобичајене личне употребе, прво ћете добити упозорење. Настављена интензивна употреба може успорити или ограничити транскрипцију.';

  @override
  String fairUseCaseRefCopied(String caseRef) {
    return '$caseRef копиран';
  }

  @override
  String get fairUseDailyTranscription => 'Дневна трансцирпција';

  @override
  String fairUseBudgetUsed(String used, String limit) {
    return '$usedм / $limitм';
  }

  @override
  String get fairUseBudgetExhausted => 'Дневна граница трансцирпције достигнута';

  @override
  String fairUseBudgetResetsAt(String time) {
    return 'Ресетује се $time';
  }

  @override
  String get transcriptionPaused => 'Снимање, поновно повезивање';

  @override
  String get transcriptionPausedReconnecting => 'Још увек се снима — поновно повезивање на трансцирпцију…';

  @override
  String fairUseBannerStatus(String status) {
    return 'Честита употреба: $status';
  }

  @override
  String get improveConnectionTitle => 'Побољшај повезивање';

  @override
  String get improveConnectionContent =>
      'Побољшали смо како Omi остаје повезан са твојим уређајем. Да би активирао ово, молимо отиди на страницу Информације о уређају, притисни \"Одвежи уређај\" и затим поново упари твој уређај.';

  @override
  String get improveConnectionAction => 'Разумем';

  @override
  String clockSkewWarning(int minutes) {
    return 'Сат твог уређаја је разликован за ~$minutes мин. Провери подешавања датума и времена.';
  }

  @override
  String get omisStorage => 'Omi складиште';

  @override
  String get phoneStorage => 'Складиште телефона';

  @override
  String get cloudStorage => 'Облачно складиште';

  @override
  String get howSyncingWorks => 'Како функционише синхронизовање';

  @override
  String get noSyncedRecordings => 'Нема синхронизованих снимака';

  @override
  String get recordingsSyncAutomatically => 'Снимци се синхронизују аутоматски — није потребно ничего.';

  @override
  String get filesDownloadedUploadedNextTime => 'Датотеке које су већ преузете биће послане следећи пут.';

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
  String get tapToView => 'Притисни да видиш';

  @override
  String get syncFailed => 'Синхронизовање неуспешно';

  @override
  String get keepSyncing => 'Настави синхронизовање';

  @override
  String get cancelSyncQuestion => 'Отказати синхронизовање?';

  @override
  String get phoneStorageDesc =>
      'Када се Omi поново повезује, снимци се аутоматски преносе на твој телефон као привремена складишна подручја пре слања.';

  @override
  String get cloudStorageDesc =>
      'Када буде послано, твоји снимци се обрађују и трансцирају. Разговори ће бити доступни за минут.';

  @override
  String get tipKeepPhoneNearby => 'Держи свој телефон близу за брже синхронизовање';

  @override
  String get tipStableInternet => 'Стабилна интернет брзина убрзава облачна слања';

  @override
  String get tipAutoSync => 'Снимци се синхронизују аутоматски';

  @override
  String get storageSection => 'Складиште';

  @override
  String get permissions => 'Дозволе';

  @override
  String get permissionEnabled => 'Омогућена';

  @override
  String get permissionEnable => 'Омогући';

  @override
  String get permissionsPageDescription =>
      'Omi користи ове дозволе да се повеже са уређајем, снима звук, ради у позадини, шаље подсетнике и бележи где су се разговори одвијали.';

  @override
  String get permissionsRequiredDescription =>
      'Omi затреба неколико дозвола да функционише правилно. Молимо их допусти да наставиш.';

  @override
  String get permissionsSetupTitle => 'Добиј најбоље искуство';

  @override
  String get permissionsChangeAnytime => 'Можеш променити ове дозволе било када у Подешаваља > Дозволе';

  @override
  String get location => 'Локација';

  @override
  String get microphone => 'Микрофон';

  @override
  String get whyAreYouCanceling => 'Зашто отказујеш?';

  @override
  String get cancelReasonSubtitle => 'Можеш ли нам рећи зашто одлазиш?';

  @override
  String get cancelReasonTooExpensive => 'Превише скупо';

  @override
  String get cancelReasonNotUsing => 'Недовољно користим';

  @override
  String get cancelReasonMissingFeatures => 'Недостају функције';

  @override
  String get cancelReasonAudioQuality => 'Аудио/трансцирпција квалитета';

  @override
  String get cancelReasonBatteryDrain => 'Забринутост због пражњења батерије';

  @override
  String get cancelReasonFoundAlternative => 'Нашао/ла алтернативу';

  @override
  String get cancelReasonOther => 'Друго';

  @override
  String get tellUsMore => 'Речи нам више (опционално)';

  @override
  String get cancelReasonDetailHint => 'Ценимо сваку повратну информацију…';

  @override
  String get justAMoment => 'Чекај мало';

  @override
  String get cancelConsequencesSubtitle => 'Високо препоручујемо да истражиш друге опције уместо отказивања.';

  @override
  String cancelBillingPeriodInfo(String date) {
    return 'Твој план ће остати активан до $date. Након тога, бићеш премештен на бесплатну верзију са ограниченим функцијама.';
  }

  @override
  String cancelTrialNotice(String date) {
    return 'Ваш бесплатни пробни период траје до $date. До тада не плаћате ништа.';
  }

  @override
  String get keepMyTrial => 'Задржи пробни период';

  @override
  String get ifYouCancel => 'Ако отажиш:';

  @override
  String get cancelConsequenceNoAccess => 'Транскрипција у облаку ограничена је на месечне сате бесплатног плана.';

  @override
  String get cancelConsequenceBattery =>
      'Након бесплатних сати у облаку можете да транскрибујете на подржаном телефону.';

  @override
  String get cancelConsequenceSpeakers => 'Не може да препозна друге људе по гласу.';

  @override
  String get confirmAndCancel => 'Потврди и откази';

  @override
  String get cancelConsequencePhoneCalls => 'Нема трансцирпције телефонског позива у реално време';

  @override
  String get feedbackTitleTooExpensive => 'Која цена би функционисала за тебе?';

  @override
  String get feedbackTitleMissingFeatures => 'Које функције недостају?';

  @override
  String get feedbackTitleAudioQuality => 'Какве проблеме си доживео/ла?';

  @override
  String get feedbackTitleBatteryDrain => 'Речи нам о проблемима са батеријом';

  @override
  String get feedbackTitleFoundAlternative => 'На шта прелазиш?';

  @override
  String get feedbackTitleNotUsing => 'Шта би те учинило да више користиш Omi?';

  @override
  String get feedbackSubtitleTooExpensive => 'Твоја повратна информација нам помаже да наћемо право равнотежу.';

  @override
  String get feedbackSubtitleMissingFeatures => 'Стално градимо — ово нам помаже да одредимо приоритете.';

  @override
  String get feedbackSubtitleAudioQuality => 'Веома желимо да разумемо шта је пошло наопако.';

  @override
  String get feedbackSubtitleBatteryDrain => 'Ово помаже нашем hardware тиму да се побољша.';

  @override
  String get feedbackSubtitleFoundAlternative => 'Веома желимо да научимо шта је привукло твоју пажњу.';

  @override
  String get feedbackSubtitleNotUsing => 'Желимо да направимо Omi кориснијим за тебе.';

  @override
  String get deviceDiagnostics => 'Дијагностика уређаја';

  @override
  String get signalStrength => 'Јачина сигнала';

  @override
  String get connectionUptime => 'Време док је повезано';

  @override
  String get reconnections => 'Поновна повезивања';

  @override
  String get disconnectHistory => 'Историја прекида';

  @override
  String get noDisconnectsRecorded => 'Нема снимљених прекида';

  @override
  String get diagnostics => 'Дијагностика';

  @override
  String get waitingForData => 'Чекам податке…';

  @override
  String get liveRssiOverTime => 'Живи RSSI током времена';

  @override
  String get noRssiDataYet => 'Нема RSSI podataka';

  @override
  String get collectingData => 'Прикупљање podataka…';

  @override
  String get cleanDisconnect => 'Чист прекид';

  @override
  String get connectionTimeout => 'Време за повезивање истекло';

  @override
  String get remoteDeviceTerminated => 'Удаљени уређај прекинут';

  @override
  String get pairedToAnotherPhone => 'Упарено са другим телефоном';

  @override
  String get linkKeyMismatch => 'Неподударање кључа линка';

  @override
  String get connectionFailed => 'Повезивање неуспешно';

  @override
  String get appClosed => 'Апликација затворена';

  @override
  String get manualDisconnect => 'Ручан прекид';

  @override
  String lastNEvents(int count) {
    return 'Последњих $count догађаја';
  }

  @override
  String get signal => 'Сигнал';

  @override
  String get battery => 'Батерија';

  @override
  String get excellent => 'Одличан';

  @override
  String get good => 'Добар';

  @override
  String get fair => 'Задовољавајућ';

  @override
  String get weak => 'Слаб';

  @override
  String gattError(String code) {
    return 'GATT грешка ($code)';
  }

  @override
  String get batteryHistory => 'Батерија';

  @override
  String get noBatteryDataYet => 'Још нема података о батерији';

  @override
  String get day => 'Дан';

  @override
  String get week => 'Недеља';

  @override
  String get rollbackToStableFirmware => 'Врати се на стабилан firmware';

  @override
  String get rollbackConfirmTitle => 'Врати се на firmware?';

  @override
  String rollbackConfirmMessage(String version) {
    return 'Ово ће заменити твој тренутни firmware са најновијом стабилном верзијом ($version). Твој уређај ће се рестартовати после ажурирања.';
  }

  @override
  String get stableFirmware => 'Стабилан firmware';

  @override
  String get fetchingStableFirmware => 'Преузимање најновијег стабилног firmware-а…';

  @override
  String get noStableFirmwareFound => 'Не могу пронаћи стабилну firmware верзију за твој уређај.';

  @override
  String get installStableFirmware => 'Инсталирај стабилан firmware';

  @override
  String get alreadyOnStableFirmware => 'Већ си на најновијој стабилној верзији.';

  @override
  String audioSavedLocally(String duration) {
    return '$duration аудио сачувано локално';
  }

  @override
  String uploadingAudioForTranscription(String duration) {
    return 'Отпремање звука трајања $duration за препис…';
  }

  @override
  String audioUploadRetrying(String duration) {
    return 'Поновни покушај отпремања… звук трајања $duration сачуван је на вашем телефону';
  }

  @override
  String audioUploadFailedTapRetry(String duration) {
    return 'Отпремање није успело — звук трајања $duration сачуван је на вашем телефону. Додирните да бисте покушали поново.';
  }

  @override
  String audioUploadFailedKeptLocal(String duration) {
    return 'Отпремање није успело — звук трајања $duration сачуван је на вашем телефону.';
  }

  @override
  String get listeningTranscriptWillAppear => 'Слушам… овде ће се појавити препис.';

  @override
  String get recordingOfflineTranscriptWillCatchUp =>
      'Снимање ван мреже — препис ће се ажурирати када поново будете на мрежи.';

  @override
  String get transcriptionUnavailableRecordingSaved =>
      'Препис није доступан — снимање се наставља и ваш звук је сачуван.';

  @override
  String get captureNoAudioFromPendant => 'Нема звука са привеска';

  @override
  String get capturing => 'Снимање';

  @override
  String get capturingPhotos => 'Снимање фотографија';

  @override
  String get willSyncAutomatically => 'ће се синхронизовати аутоматски';

  @override
  String get enableLocationTitle => 'Омогући локацију';

  @override
  String get enableLocationDescription => 'Дозвола за локацију је потребна да пронађеш близу Bluetooth уређаје.';

  @override
  String get voiceRecordingFound => 'Снимак пронађен';

  @override
  String get transcriptionConnecting => 'Повезивање трансцирпције…';

  @override
  String get transcriptionReconnecting => 'Поновно повезивање трансцирпције…';

  @override
  String get transcriptionUnavailable => 'Трансцирпција недоступна';

  @override
  String get audioOutput => 'Аудио излаз';

  @override
  String get firmwareWarningTitle => 'Важно: Прочитајте пре ажурирања';

  @override
  String get firmwareFormatWarning =>
      'Овај фирмвер ће форматирати SD картицу. Молимо вас да се уверите да су сви офлајн подаци синхронизовани пре надоградње.\n\nАко видите треперeће црвено светло након инсталирања ове верзије, не брините. Једноставно повежите уређај са апликацијом и требало би да постане плаво. Црвено светло значи да сат уређаја још увек није синхронизован.';

  @override
  String get continueAnyway => 'Настави';

  @override
  String get tasksClearCompleted => 'Обриши завршене';

  @override
  String get tasksSelectAll => 'Изабери све';

  @override
  String tasksDeleteSelected(int count) {
    return 'Обриши $count задатак(е)';
  }

  @override
  String get tasksMarkComplete => 'Означено као завршено';

  @override
  String get appleHealthManageNote =>
      'Omi приступа Apple Health-у преко Apple-овог HealthKit оквира. Приступ можете опозвати у било ком тренутку у подешавањима iOS-а.';

  @override
  String get appleHealthConnectCta => 'Повежи са Apple Health';

  @override
  String get appleHealthDisconnectCta => 'Прекини везу са Apple Health';

  @override
  String get appleHealthConnectedBadge => 'Повезано';

  @override
  String get appleHealthFeatureChatTitle => 'Разговарајте о свом здрављу';

  @override
  String get appleHealthFeatureChatDesc => 'Питајте Omi о корацима, сну, откуцајима срца и тренинзима.';

  @override
  String get appleHealthFeatureReadOnlyTitle => 'Приступ само за читање';

  @override
  String get appleHealthFeatureReadOnlyDesc => 'Omi никада не уписује у Apple Health и не мења ваше податке.';

  @override
  String get appleHealthFeatureSecureTitle => 'Безбедна синхронизација';

  @override
  String get appleHealthFeatureSecureDesc => 'Ваши Apple Health подаци се приватно синхронизују са Omi налогом.';

  @override
  String get appleHealthDeniedTitle => 'Приступ Apple Health-у одбијен';

  @override
  String get appleHealthDeniedBody =>
      'Omi нема дозволу да чита ваше Apple Health податке. Омогућите га у iOS Подешавања → Приватност и безбедност → Health → Omi.';

  @override
  String get deleteFlowReasonTitle => 'Зашто одлазите?';

  @override
  String get deleteFlowReasonSubtitle => 'Ваше повратне информације помажу нам да побољшамо Omi за све.';

  @override
  String get deleteReasonPrivacy => 'Бриге о приватности';

  @override
  String get deleteReasonNotUsing => 'Не користим довољно често';

  @override
  String get deleteReasonMissingFeatures => 'Недостају функције које су ми потребне';

  @override
  String get deleteReasonTechnicalIssues => 'Превише техничких проблема';

  @override
  String get deleteReasonFoundAlternative => 'Користим нешто друго';

  @override
  String get deleteReasonTakingBreak => 'Само правим паузу';

  @override
  String get deleteReasonOther => 'Остало';

  @override
  String get deletePauseInsteadTitle => 'Паузирати Omi уместо брисања?';

  @override
  String get deletePauseInsteadSubtitle => 'Зауставите снимање и сачувајте све. Вратите се кад год пожелите.';

  @override
  String get deletePauseRecordingLine => 'Снимање се зауставља. Док сте одсутни, ништа ново се не снима.';

  @override
  String get deletePauseKeepLine => 'Ваше успомене, разговори и апликације остају онакви какви јесу.';

  @override
  String get deletePauseReturnLine =>
      'Остајете пријављени. Наставите снимање кад год пожелите. Ваша претплата остаје непромењена.';

  @override
  String get pauseOmiButton => 'Паузирај Omi';

  @override
  String get continueDeletingButton => 'Настави брисање';

  @override
  String get deleteFlowFeedbackTitle => 'Реците нам више';

  @override
  String get deleteFlowFeedbackSubtitle => 'Шта би учинило да Omi ради за вас?';

  @override
  String get deleteFlowFeedbackHint => 'Опционо — ваше мисли нам помажу да направимо бољи производ.';

  @override
  String get deleteFlowConfirmTitle => 'Избрисати ваш налог?';

  @override
  String get deleteFlowConfirmSubtitle => 'Ово не може да се поништи, чак ни уз помоћ подршке.';

  @override
  String get deleteConsequenceSubscription => 'Свака активна претплата биће отказана.';

  @override
  String get deleteConsequenceNoRecovery => 'Ваш налог се не може вратити — чак ни путем подршке.';

  @override
  String deletePendingRecordingsWarning(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Још се обрађује $count снимака. Њиховим брисањем сада биће изгубљени.',
      one: 'Имате 1 снимак који се још обрађује. Ако га сада обришете, изгубићете га.',
    );
    return '$_temp0';
  }

  @override
  String deleteGracePeriodNotice(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: 'Пријавите се поново у року од $days дана да бисте вратили налог.',
      one: 'Пријавите се поново у року од 1 дана да бисте вратили налог.',
    );
    return '$_temp0';
  }

  @override
  String get deleteTypeToConfirm => 'Унесите DELETE за потврду';

  @override
  String get deleteConfirmationWord => 'DELETE';

  @override
  String get deleteAccountPermanently => 'Трајно избриши налог';

  @override
  String get keepMyAccount => 'Задржи мој налог';

  @override
  String get deleteAccountFailed => 'Брисање вашег налога није успело. Покушајте поново.';

  @override
  String get planUpdate => 'Ажурирање плана';

  @override
  String get upgradeYourPlan => 'Надоградите свој план';

  @override
  String get youAreOnAPaidPlan => 'На плаћеном сте плану.';

  @override
  String get chatTitle => 'Ћаскање';

  @override
  String get chatMessages => 'порука';

  @override
  String get unlimitedChatThisMonth => 'Неограничене поруке овог месеца';

  @override
  String chatUsedOfLimitCompute(String used, String limit) {
    return '$used од $limit буџета за рачунање искоришћено';
  }

  @override
  String chatUsedOfLimitMessages(String used, String limit) {
    return '$used од $limit порука искоришћено овог месеца';
  }

  @override
  String chatUsageProgress(String used, String limit) {
    return '$used / $limit искоришћено';
  }

  @override
  String get chatLimitReachedUpgrade => 'Лимит ћаскања достигнут. Надоградите за више порука.';

  @override
  String get chatLimitReachedTitle => 'Лимит ћаскања достигнут';

  @override
  String chatUsageDescription(String used, String limitDisplay, String plan) {
    return 'Искористили сте $used од $limitDisplay на плану $plan.';
  }

  @override
  String resetsInDays(int count) {
    return 'Ресетује се за $count дана';
  }

  @override
  String resetsInHours(int count) {
    return 'Ресетује се за $count сати';
  }

  @override
  String get resetsSoon => 'Ускоро се ресетује';

  @override
  String get upgradePlan => 'Надогради план';

  @override
  String get billingMonthly => 'Месечно';

  @override
  String get billingYearly => 'Годишње';

  @override
  String savePercent(int percent) {
    return 'Уштедите ~$percent%';
  }

  @override
  String get popular => 'Популарно';

  @override
  String get currentPlan => 'Тренутни';

  @override
  String neoSubtitle(int count) {
    return '$count питања месечно';
  }

  @override
  String operatorSubtitle(int count) {
    return '$count питања месечно';
  }

  @override
  String chatUsageCost(String used, String limit) {
    return 'Ћаскање: $used / $limit искоришћено овог месеца';
  }

  @override
  String chatUsageCostNoLimit(String used) {
    return 'Ћаскање: $used искоришћено овог месеца';
  }

  @override
  String chatUsageMessages(String used, String limit) {
    return 'Ћаскање: $used / $limit порука овог месеца';
  }

  @override
  String chatUsageMessagesNoLimit(String used) {
    return 'Ћаскање: $used порука овог месеца';
  }

  @override
  String get chatQuotaSubtitle => 'AI chat messages used with Omi this month.';

  @override
  String get chatQuotaExceededReply =>
      'Достигли сте свој месечни лимит. Надоградите да наставите да разговарате са Omi без ограничења.';

  @override
  String get voiceResponseAudio => 'Прочитај Omi одговор наглас';

  @override
  String get voiceResponseMode => 'Гласовни одговор';

  @override
  String get voiceResponseModeTitle => 'Када изговарати одговоре';

  @override
  String get voiceResponseOff => 'Искључено';

  @override
  String get voiceResponseHeadphonesOnly => 'Само слушалице';

  @override
  String get voiceResponseAlways => 'Увек';

  @override
  String get agreeAndContinue => 'Slažem se i nastavi';

  @override
  String get startVoiceRecording => 'Покрени гласовно снимање';

  @override
  String get startCallRecording => 'Покрени снимање позива';

  @override
  String get mindMap => 'Mind Map';

  @override
  String get voiceMode => 'Гласовни режим';

  @override
  String get quickActionAskOmi => 'Питајте Omi bilo što';

  @override
  String get record => 'Сними';

  @override
  String get stop => 'Заустави';

  @override
  String get recordWithPhoneMic => 'Снимај микрофоном телефона';

  @override
  String get recordWithPhoneMicSubtitle => 'Снимајте и преписујте помоћу микрофона на овом телефону';

  @override
  String get phoneCall => 'Телефонски позив';

  @override
  String get phoneCallSubtitle => 'Снимајте позив са транскрипцијом уживо';

  @override
  String get searchActionItems => 'Претражи задатке';

  @override
  String get selectActionItems => 'Изабери више';

  @override
  String chooseExportDestination(int count) {
    return 'Извези $count ставку/и у…';
  }

  @override
  String get bulkExportInProgress => 'Извоз…';

  @override
  String bulkExportSuccess(int count, String platform) {
    return 'Извезено $count у $platform';
  }

  @override
  String bulkExportPartial(int success, int total, String platform) {
    return 'Извезено $success од $total у $platform';
  }

  @override
  String get showCompletedTasks => 'Прикажи завршене';

  @override
  String get hideCompletedTasks => 'Сакриј завршене';

  @override
  String get selectAllTasksMenu => 'Изабери све';

  @override
  String get connectTaskAppToExport => 'Повежите апликацију за задатке у Подешавањима за извоз';

  @override
  String get connectAction => 'Повежи';

  @override
  String get deselectAllTasksMenu => 'Поништи избор свих';

  @override
  String get bulkExportAlreadyExported => 'Сви изабрани задаци су већ извезени';

  @override
  String get bulkDeleteFailed => 'Задаци нису могли бити обрисани. Покушајте поново.';

  @override
  String get deleteRecap => 'Обриши преглед';

  @override
  String get deleteRecapConfirmTitle => 'Обрисати овај преглед?';

  @override
  String get deleteRecapConfirmBody => 'Овај преглед биће трајно уклоњен. Изворни разговори тог дана нису погођени.';

  @override
  String get deleteRecapAction => 'Обриши';

  @override
  String get recapDeletedSnackbar => 'Преглед обрисан';

  @override
  String get recapDeleteFailed => 'Преглед није могуће обрисати. Покушајте поново касније.';

  @override
  String get syncStatusBackedUp => 'Направљена резервна копија';

  @override
  String get syncStatusBackingUp => 'Синхронизација…';

  @override
  String get syncStatusWaiting => 'Чека синхронизацију';

  @override
  String get syncStatusAutoUploadOff => 'Аутоматско отпремање искључено';

  @override
  String get autoUploadOffCustomStt =>
      'Аутоматско отпремање је искључено јер користите сопственог пружаоца транскрипције. „Синхронизуј“ шаље ове снимке у Omi.';

  @override
  String get autoUploadOffAutoSync =>
      'Аутоматско отпремање је искључено јер је опција „Аутоматска синхронизација“ искључена. „Синхронизуј“ шаље ове снимке у Omi.';

  @override
  String get syncStatusRetrying => 'Обрада није успела — нови покушај';

  @override
  String get syncStatusFailed => 'Отпремање није успело';

  @override
  String get syncStatusFileUnavailable => 'Датотека није доступна';

  @override
  String get noRecordingsYet => 'Још нема снимака';

  @override
  String get syncInProgress => 'Синхронизација у току';

  @override
  String get syncStatusUploaded => 'Отпремљено · обрада на Omi';

  @override
  String get deleteWhileProcessingTitle => 'Још се обрађује';

  @override
  String get deleteWhileProcessingMessage =>
      'Овај снимак је већ отпремљен и Omi га обрађује. Брисање овде уклања копију са телефона. Ако обрада не успе, Omi неће моћи поново да покуша са овог телефона.';

  @override
  String get syncCardAllBackedUp => 'Сви снимци синхронизовани';

  @override
  String syncCardReadyCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count снимака спремно за синхронизацију',
      few: '$count снимка спремна за синхронизацију',
      one: '1 снимак спреман за синхронизацију',
    );
    return '$_temp0';
  }

  @override
  String get syncCardProcessing => 'Обрада у Omi…';

  @override
  String get syncCardWaitingInternet => 'Чекање интернета';

  @override
  String syncCardNeedsAttention(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count снимака захтева пажњу',
      few: '$count снимка захтевају пажњу',
      one: '$count снимак захтева пажњу',
    );
    return '$_temp0';
  }

  @override
  String get syncFlowIntro =>
      'Снимци се преносе са вашег уређаја на овај телефон и чувају локално, а затим отпремају на Omi сервер где се транскрибују и претварају у разговоре.';

  @override
  String get syncStepUpload => 'Синхронизација';

  @override
  String get syncStepUploadDesc => 'Ваш снимак се шаље на Omi сервер';

  @override
  String get syncStepProcess => 'Транскрипција';

  @override
  String get syncStepProcessDesc => 'Omi претвара звук у разговор';

  @override
  String get syncStepBackedUp => 'Разговор је спреман';

  @override
  String get syncStepBackedUpDesc => 'Пронађи га у Разговори';

  @override
  String get syncFailureFootnote => 'Ако обрада не успе, снимак се аутоматски понавља при следећој синхронизацији.';

  @override
  String get syncStatusConversationCreated => 'Разговор је направљен';

  @override
  String get syncCardUploadingTitle => 'Отпремање на Omi';

  @override
  String get syncCardDownloadingTitle => 'Преузимање са вашег уређаја';

  @override
  String syncCardDownloadPercent(int percent) {
    return '$percent%';
  }

  @override
  String syncCardDownloadPercentSpeed(int percent, String speed) {
    return '$percent% · $speed KB/s';
  }

  @override
  String get syncStatusOnDevice => 'На вашем уређају';

  @override
  String get syncStatusDownloadingFromDevice => 'Преузимање са вашег уређаја';

  @override
  String get noSyncedRecordingsYet => 'Још нема синхронизованих снимака';

  @override
  String get morePaymentMethodsComingSoon => 'Ускоро више начина плаћања';

  @override
  String get syncProcessingBackgroundHint => 'Ово се наставља у позадини — можете напустити овај екран.';

  @override
  String get syncCardRateLimited => 'Достигнут је лимит фер коришћења — синхронизација ће се аутоматски наставити';

  @override
  String get syncCardThrottlePaused => 'Синхронизација је накратко паузирана — наставиће се аутоматски';

  @override
  String get syncCardBackendBusy => 'Отпремање је засад паузирано';

  @override
  String get syncCardPausedOnPhone => 'Ваш звук је сачуван на овом телефону.';

  @override
  String get unableToDetermineFirmwareVersion => 'Није могуће одредити тренутну верзију фирмвера';

  @override
  String get applyCodeToCurrentPlan => 'Примени на тренутни план';

  @override
  String get monthlyProCodeOnly => 'Овај код је за месечну претплату на Omi Pro.';

  @override
  String subscriptionCodeResult(String result) {
    String _temp0 = intl.Intl.selectLogic(
      result,
      {
        'applied': 'Код је примењен на ваш тренутни план.',
        'refused': 'Овај код није могуће применити. Проверите код и потребан план.',
        'conflict': 'Код је већ искоришћен или ваш план већ има попуст.',
        'rateLimited': 'Превише покушаја. Сачекајте и покушајте касније.',
        'other': 'Код није примењен. Покушајте поново.',
      },
    );
    return '$_temp0';
  }

  @override
  String get promoCode => 'Промо код';

  @override
  String get enterPromoCode => 'Унесите промо код';

  @override
  String get invalidPromotionCode => 'Неважећи промо код.';

  @override
  String get backgroundModeTitle => 'Позадински режим';

  @override
  String get backgroundModeDescription => 'Задржите Omi снимање чак и када је апликација потпуно затворена.';

  @override
  String get backgroundModeUnavailable =>
      'Режим у позадини није доступан јер није повезан компатибилан уређај. Повежите Omi, OpenGlass или Friend Pendant уређај да бисте користили ову функцију.';

  @override
  String get regenerateRecap => 'Поново генериши резиме';

  @override
  String get recapRegeneratedSnackbar => 'Резиме је поново генерисан';

  @override
  String get recapRegenerateFailed => 'Није могуће поново генерисати резиме. Покушајте поново касније.';

  @override
  String get recapRegenerateCooldown => 'Сачекајте неколико секунди пре поновног генерисања.';

  @override
  String get recapRegenerateNoConversations => 'Нема разговора за сумирање за овај дан.';

  @override
  String get syncCustomSttWarningTitle => 'Синхронизација користи Omi транскрипцију';

  @override
  String get syncCustomSttWarningMessage =>
      'Користите сопственог пружаоца транскрипције. Синхронизација ових снимака их транскрибује на Omi серверима и рачунају се у лимит транскрипције вашег плана.';

  @override
  String get transcribeLaterTitle => 'Transkripcija kasnije';

  @override
  String get transcribeLaterDescription =>
      'Снимајте сада, транскрибујте када желите. До тада звук остаје на вашем телефону.';

  @override
  String get transcribeLaterNote =>
      'Radi sa mikrofonom telefona i sa Omi i Limitless uređajima. Zvuk ostaje na vašem telefonu dok ne odlučite da ga otpremite.';

  @override
  String get transcribeLaterStorageFull =>
      'Na telefonu je ostalo malo prostora, pa je snimanje pauzirano. Oslobodite prostor ili otpremite snimke i automatski će se nastaviti.';

  @override
  String get recordingMode => 'Режим снимања';

  @override
  String get captureModeLater => 'Касније';

  @override
  String get captureModeLiveDescription => 'Транскрибујте у реалном времену док говорите.';

  @override
  String get captureModeLaterDescription => 'Сачувајте звук сада и транскрибујте кад год желите.';

  @override
  String get unmute => 'Uključi zvuk';

  @override
  String get newRecording => 'Novi snimak';

  @override
  String get transcribeLaterPaused => 'Pauzirano — zvuk se ne snima';

  @override
  String get memoryThisDevice => 'Овај уређај';

  @override
  String get memoryThisIphone => 'Овај iPhone';

  @override
  String get memoryThisPhone => 'Овај телефон';

  @override
  String get memoryProvenanceMac => 'Mac';

  @override
  String get memoryProvenanceIphone => 'iPhone';

  @override
  String get memoryProvenanceAndroid => 'Android';

  @override
  String get deviceTutorial => 'Како да користите Omi';

  @override
  String get deviceOnboardingAskQuestionTitle => 'Поставите Omi-ју питање';

  @override
  String get deviceOnboardingAskQuestionSubtitle =>
      'Притисните дугме једном, изговорите питање, па притисните поново када завршите';

  @override
  String get deviceOnboardingProcessingQuestion => 'Размишљам…';

  @override
  String get deviceOnboardingListening => 'Слушам…';

  @override
  String get deviceOnboardingTurnOffTitle => 'Искључи';

  @override
  String get deviceOnboardingTurnOnTitle => 'Укључи';

  @override
  String get deviceOnboardingTurnOffSubtitle => 'Држите дугме 3 секунде';

  @override
  String get deviceOnboardingTurnOnSubtitle => 'Притисните дугме да га поново укључите';

  @override
  String get deviceOnboardingHoldButtonHint => 'Чврсто држите дугме док се светло не угаси';

  @override
  String get deviceOnboardingStatusConnected => 'Повезано';

  @override
  String get deviceOnboardingStatusConnectedDone => 'Повезано!';

  @override
  String get deviceOnboardingStatusDisconnected => 'Прекинута веза';

  @override
  String get deviceOnboardingStatusTurningOff => 'Искључивање…';

  @override
  String get deviceRecordingAfterSetup =>
      'Након подешавања двапут притисните дугме на уређају Omi да бисте почели снимање.';

  @override
  String get deviceRecordingAutomatic => 'Увек укључено';

  @override
  String get deviceRecordingAutomaticHint => 'Omi снима аутоматски.';

  @override
  String get deviceRecordingChoiceFailed =>
      'Нисмо могли да потврдимо да ли Omi снима. Проверите везу и покушајте поново.';

  @override
  String get deviceRecordingChoiceTitle => 'Када да Omi снима?';

  @override
  String get deviceRecordingOnDemand => 'По потреби';

  @override
  String get deviceRecordingOnDemandHint =>
      'Кад је телефон повезан, двапут притисните дугме на уређају Omi за почетак или паузу снимања.';

  @override
  String get deviceOnboardingDoubleTapTitle => 'Прилагодите двоструки додир';

  @override
  String get deviceOnboardingEndConversation => 'Заврши разговор';

  @override
  String get deviceOnboardingEndConversationDesc => 'Чува овај разговор и започиње нови';

  @override
  String get deviceOnboardingMuteUnmute => 'Искључи / Укључи звук';

  @override
  String get deviceOnboardingMuteUnmuteDesc => 'Укључите или искључите микрофон';

  @override
  String get deviceOnboardingStarConversation => 'Означи звездицом текући разговор';

  @override
  String get deviceOnboardingStarConversationDesc => 'Означите разговор као важан';

  @override
  String get deviceOnboardingSingleTapHint => 'То је био један додир — покушајте да брзо додирнете двапут!';

  @override
  String get deviceOnboardingTryDoubleTap => 'Покушајте сада! Двапут додирните свој Omi';

  @override
  String get deviceOnboardingContinue => 'Настави';

  @override
  String get deviceOnboardingFinish => 'Заврши';

  @override
  String get deviceOnboardingIntroTitle => 'Упознајте свој Omi';

  @override
  String get deviceOnboardingIntroSubtitle => 'Кратак практични водич.';

  @override
  String get deviceOnboardingIntroDuration => 'Око 2 минута';

  @override
  String quoteJumpToTime(String duration) {
    return 'Иди на $duration';
  }

  @override
  String get quoteShowSources => 'Прикажи изворе';

  @override
  String get jumpToLatestMessage => 'Иди на најновију поруку';

  @override
  String get latest => 'Најновије';

  @override
  String get flashFirmware => 'Инсталирај фирмвер';

  @override
  String get pendantRecordingTitle => 'Snimanje na privesku';

  @override
  String get pendantRecordingNote =>
      'Vaš privezak snima samostalno. Snimci se sinhronizuju sa telefonom dok je aplikacija otvorena.';

  @override
  String get pendantSyncingRecordings => 'Sinhronizacija snimaka sa vašeg priveska…';

  @override
  String pendantMinutesStored(int minutes) {
    return '~$minutes min sačuvano';
  }

  @override
  String get pendantStorageAlmostFull =>
      'Memorija priveska je skoro puna — držite aplikaciju otvorenom radi sinhronizacije.';

  @override
  String get connectRayBanMeta => 'Повежи Ray-Ban Meta';

  @override
  String get raybanMetaSetupDescription =>
      'Користите Ray-Ban Meta наочаре као Omi уређај за снимање разговора и визуелног контекста. Omi ће отворити Meta AI апликацију да повеже ваше наочаре.';

  @override
  String get raybanMetaOpenMetaAI => 'Повежи преко Meta AI';

  @override
  String get raybanMetaWaitingForMetaAI => 'Завршите повезивање у Meta AI апликацији, а затим се вратите овде.';

  @override
  String get raybanMetaCheckAgain => 'Провери поново';

  @override
  String get raybanMetaAllowCamera => 'Дозволи камеру на наочарима';

  @override
  String get raybanMetaCameraExplanation =>
      'Omi користи камеру ваших наочара да дода фотографије вашим разговорима. Ово можете прескочити и користити само звук.';

  @override
  String get raybanMetaSkipForNow => 'Прескочи за сада';

  @override
  String get raybanMetaAudioOnlyTitle => 'Ray-Ban Meta режим само за звук';

  @override
  String get raybanMetaAudioOnlyExplanation =>
      'Ова верзија Omi може да користи микрофон ваших наочара преко Bluetooth. Снимање фотографија захтева Meta програмерску верзију Omi.';

  @override
  String get raybanMetaMusicPauseNote => 'Музика на вашем телефону се паузира док се микрофон наочара користи.';

  @override
  String get raybanMetaContinue => 'Настави';

  @override
  String get raybanMetaCapturePhoto => 'Направи фотографију';

  @override
  String get raybanMetaPhotoRequested => 'Фотографија је затражена — појавиће се у вашем разговору.';

  @override
  String get raybanMetaMicrophoneReady => 'Микрофон спреман';

  @override
  String get raybanMetaImageCaptureReady => 'Снимање слике спремно';

  @override
  String get raybanMetaImageCaptureUnavailable => 'Није доступно у режиму само за звук';

  @override
  String get raybanMetaCamera => 'Камера';

  @override
  String errorConnectingRayBanMeta(String error) {
    return 'Грешка при повезивању са Ray-Ban Meta: $error';
  }

  @override
  String get deviceStorageTitle => 'Меморија уређаја';

  @override
  String deviceStoragePercentFull(int percent) {
    return '$percent% попуњено';
  }

  @override
  String deviceStorageUsedOfTotal(String used, String total) {
    return '$used од $total искоришћено';
  }

  @override
  String deviceStorageFree(String free) {
    return '$free слободно';
  }

  @override
  String get deviceStorageNearlyFull => 'Уређај је скоро пун — синхронизујте да ослободите простор.';

  @override
  String get phoneMicOfflineFallbackMessage =>
      'Nema veze — snima se lokalno. Biće transkribovano kada ponovo budete na mreži.';

  @override
  String get dataEncryptedBanner =>
      'Ваши подаци су подразумевано заштићени јаким шифровањем, а ви контролишете како се чувају и користе.';

  @override
  String get sttModelAccuracy => 'Тачност';

  @override
  String get whisperModelSizeBase => 'Основни';

  @override
  String get cloudTranscription => 'Препис у облаку';

  @override
  String get sttProviderDeepgram => 'Deepgram';

  @override
  String get deleteOnDeviceModel => 'Обриши модел';

  @override
  String get deleteOnDeviceModelConfirm => 'Обрисати овај модел?';

  @override
  String get onDeviceModelDownloaded => 'Преузето';

  @override
  String get sttModelFaster => 'Брже';

  @override
  String get sttFilterAuto => 'Аутоматски';

  @override
  String get sttModelHigher => 'Већа';

  @override
  String get whisperModelSizeLarge => 'Велики';

  @override
  String get sttModelLower => 'Мања';

  @override
  String get whisperModelSizeMedium => 'Средњи';

  @override
  String get onDeviceModelDeleted => 'Модел је обрисан';

  @override
  String get onDeviceModelDownloadFailed => 'Преузимање модела није успело';

  @override
  String get onDeviceModelDownloadFailedDesc => 'Преузимање Whisper модела није успело. Покушајте поново.';

  @override
  String get onDeviceModelDownloadSuccess => 'Модел је преузет';

  @override
  String get onDeviceModelDownloadSuccessDesc => 'Whisper модел је успешно преузет';

  @override
  String get onDeviceModelSize => 'Величина модела';

  @override
  String get sttNone => 'Ништа';

  @override
  String get onDeviceTranscription => 'Препис на уређају';

  @override
  String get onDeviceTranscriptionDesc => 'Препис се обрађује локално на вашем уређају';

  @override
  String get sttModelSlower => 'Спорије';

  @override
  String get whisperModelSizeSmall => 'Мали';

  @override
  String get sttProviderSoniox => 'Soniox';

  @override
  String get speechToTextProvider => 'Добављач говора у текст';

  @override
  String get speechToTextProviderDesc => 'Изаберите услугу која се користи за препис';

  @override
  String get sttProviderSpeechmatics => 'Speechmatics';

  @override
  String get sttModelSpeed => 'Брзина';

  @override
  String get whisperModelSizeTiny => 'Најмањи';

  @override
  String get transcriptionLanguage => 'Језик преписа';

  @override
  String get transcriptionLanguageDesc => 'Изаберите језик за препис говора';

  @override
  String get whisperModel => 'Whisper модел';

  @override
  String get whisperModelDesc => 'Изаберите модел за препис на уређају';

  @override
  String get downgradeToFreemiumTitle => 'Прелазак на бесплатни план?';

  @override
  String get downgradeLimitationsHeading => 'Наићи ћете на следећа ограничења:';

  @override
  String get downgradeLimitBattery => '7 пута већа потрошња батерије';

  @override
  String get downgradeLimitQuality => '30% лошији квалитет преписа';

  @override
  String get downgradeLimitDelay => 'Кашњење од 5–7 секунди';

  @override
  String get downgradeLimitSpeakers => 'Говорници се не могу препознати';

  @override
  String get downgradeAnyway => 'Ипак пређи';

  @override
  String get googleCalendarNotConnected => 'Google календар није повезан';

  @override
  String get googleCalendarConnectPrompt =>
      'Повежите Google календар да бисте разговоре повезали са догађајима у календару.';

  @override
  String linkedToEvent(String title) {
    return 'Повезано са „$title“';
  }

  @override
  String get failedToLinkCalendarEvent => 'Повезивање догађаја из календара није успело';

  @override
  String get thanksForYourFeedback => 'Хвала на повратној информацији!';

  @override
  String get copyMessage => 'Копирај поруку';

  @override
  String get searchSettings => 'Претражи подешавања';

  @override
  String get errorLoadingAudio => 'Грешка при учитавању звука';

  @override
  String get rayBanMetaMicPickerTitle => 'Изаберите микрофон Ray-Ban Meta';

  @override
  String get rayBanMetaMicPickerDescription =>
      'Изаберите Bluetooth микрофон наочара. Музика се паузира док га Omi користи.';

  @override
  String get rayBanMetaMicPickerEmpty =>
      'Није пронађен ниједан Bluetooth микрофон. Повежите наочаре у подешавањима iPhone-а и покушајте поново.';

  @override
  String get rayBanMetaMicPickerLoadError =>
      'Bluetooth микрофони нису могли да се учитају. Проверите да ли је Bluetooth укључен и покушајте поново.';

  @override
  String get rayBanMetaMicPickerConnectError =>
      'Повезивање са тим микрофоном није успело. Проверите да ли је повезан у подешавањима iPhone-а.';

  @override
  String get syncStatusTooOld => 'Превише стара за синхронизацију — Omi не може да је прихвати';

  @override
  String get planSheetChooseYourPlan => 'Изаберите план који вам одговара.';

  @override
  String get availableOnMacMobileWeb => 'Доступно на Mac-у, мобилном и вебу';

  @override
  String get popularBadge => 'ПОПУЛАРНО';

  @override
  String get worksOnDesktop => 'Ради на рачунару';

  @override
  String get noDesktopAccess => 'Не ради на рачунару';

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
      few: '$count месеца бесплатно',
      one: '$count месец бесплатно',
    );
    return '$_temp0';
  }

  @override
  String get freemiumLimitsIntro =>
      'Omi је бесплатан, али бесплатна верзија има ограничења која утичу на ваше искуство:';

  @override
  String get downgradeLimitDelayNotRealTime => 'Кашњење од 5-7 секунди (није у реалном времену)';

  @override
  String get downgradeToFreemiumAction => 'Пређите на бесплатну верзију';

  @override
  String get getFreeUnlimitedAccess => 'Добијте Omi Pro бесплатно';

  @override
  String get shareDataForTraining => 'Делите податке за обуку';

  @override
  String get yourRequestUnderReview => 'Ваш захтев је на прегледу';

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
    return 'О: $title';
  }

  @override
  String get askAboutThisConversation => 'Питај о овоме';

  @override
  String get sendRawAudioToOmi => 'Шаљи необрађени звук у Omi';

  @override
  String get sendRawAudioToOmiDescription =>
      'Ако ово искључите, копија звука уживо више се неће слати уз транскрипт вашег добављача услуге. Гласовна питања и друге функције и даље могу да шаљу звук сервису Omi.';

  @override
  String get findDevice => 'Пронађи';

  @override
  String get diagnosticsShareFailed => 'Dijagnostiku nije bilo moguće podeliti. Pokušaj ponovo.';

  @override
  String get appDisabledTitle => 'Ova aplikacija je onemogućena i ne može da se instalira.';

  @override
  String get appDisabledWebhookFailures =>
      'Njena krajnja tačka nije radila 72 sata zaredom, pa je isporuka zaustavljena.';

  @override
  String get appDisabledGeneric => 'Onemogućila ju je Omi.';

  @override
  String get appDisabledOwnerHint =>
      'Prvo popravi krajnju tačku — ponovno omogućavanje iznova proverava svaki podešeni URL.';

  @override
  String get appReEnable => 'Ponovo omogući';

  @override
  String get appReEnableFailedTitle => 'Ponovno omogućavanje nije uspelo';

  @override
  String get appReEnableFailedBody => 'Ovu aplikaciju nije bilo moguće ponovo omogućiti. Pokušaj ponovo.';

  @override
  String appDisabledOn(String date) {
    return 'Onemogućeno $date.';
  }

  @override
  String appDisabledLastError(String error) {
    return 'Poslednja greška: $error.';
  }

  @override
  String get prerecordedTranscript => 'Унапред снимљено';

  @override
  String get pendantRecordingSyncBlocked =>
      'Pendant и даље снима, па сачувани звук не може да се пренесе. Притисните дугме на Pendant-у да зауставите снимање, а затим поново синхронизујте.';

  @override
  String get pendantFullSyncBlocked =>
      'Меморија Pendant-а је пуна и он је и даље у режиму снимања, па сачувани звук не може да се пренесе. Притисните дугме на Pendant-у да зауставите снимање, а затим поново синхронизујте.';

  @override
  String speechProfileOwnerTitle(String name) {
    return 'Гласовни профил: $name';
  }

  @override
  String get play => 'Пусти';

  @override
  String get redo => 'Сними поново';

  @override
  String get answerWithYourVoice => 'Одговорите гласом:';

  @override
  String get speechProfileTopicLocation => 'Где живите?';

  @override
  String get speechProfileTopicWork => 'Чиме се бавите?';

  @override
  String get speechProfileTopicGoal => 'Који је ваш дугорочни циљ?';

  @override
  String get transcriptionNoAudio => 'Транскрипција не прима аудио';

  @override
  String get tapPlusToStartRecording => 'Додирните дугме за снимање да започнете снимање';

  @override
  String get chatBlockTask => 'Задатак';

  @override
  String get chatBlockGoal => 'Циљ';

  @override
  String get chatBlockConversation => 'Разговор';

  @override
  String get chatBlockMemory => 'Сећање';

  @override
  String get chatBlockPerson => 'Особа';

  @override
  String get chatBlockUndone => 'Поништено';

  @override
  String get chatBlockUndoFailed => 'Ова промена није могла да се поништи';

  @override
  String get chatBlockQuestion => 'Питање';

  @override
  String get chatBlockOpenInGoals => 'Отвори у Циљевима';

  @override
  String get chatBlockOpenConversation => 'Отвори разговор';

  @override
  String get chatBlockOpenInMemories => 'Отвори у Сећањима';

  @override
  String get chatBlockUnavailable => 'Више није доступно';

  @override
  String get chatBlockRecommendedNextSteps => 'Препоручени следећи кораци';

  @override
  String get couldNotLoadMemories => 'Није могуће учитати успомене';

  @override
  String get couldNotLoadKnowledgeGraph => 'Није могуће учитати граф знања';

  @override
  String get speechToTextUnavailableDesc =>
      'Претварање говора у текст тренутно није доступно. Проверите интернет везу и подешавања препознавања говора на уређају, па покушајте поново.';

  @override
  String get speechProfileEnrollmentPrompt => 'Да би Omi знао који је глас ваш — причајте о било чему око 5 секунди.';

  @override
  String get home => 'Почетна';

  @override
  String get failedToUpdateBaselineStatus => 'Није могуће ажурирати ову успомену. Пробајте поново.';

  @override
  String get unstarConversation => 'Уклони звездицу са разговора';

  @override
  String get moreOptions => 'Више опција';

  @override
  String get filterByDate => 'Филтрирај по датуму';

  @override
  String get memoryGraph => 'Граф сећања';

  @override
  String voiceRecognitionStatus(String status) {
    String _temp0 = intl.Intl.selectLogic(
      status,
      {
        'ready': 'Глас је спреман за препознавање',
        'saved_sample_awaiting_embedding': 'Узорак је сачуван, потребна је обрада гласа',
        'not_learned': 'Глас није научен',
        'other': 'Статус гласа није познат',
      },
    );
    return '$_temp0';
  }

  @override
  String get tagSpeakerIncludingLaterSpeech => 'Означи и каснији говор овог говорника';

  @override
  String get updateSummaryWithNewNames => 'Ажурирај резиме са новим именима';

  @override
  String get syncStatusUnsupportedAudio => 'Звук не може да се прочита — синхронизација није могућа';

  @override
  String chatStarterPrompt(String kind) {
    String _temp0 = intl.Intl.selectLogic(
      kind,
      {
        'capabilities': 'Шта можеш да урадиш за мене?',
        'goal': 'Помози ми да поставим циљ',
        'activity': 'Сажми моје недавне активности',
        'improve': 'Како могу да напредујем?',
        'other': '',
      },
    );
    return '$_temp0';
  }

  @override
  String get nextWeek => 'Следеће недеље';

  @override
  String get clearSearch => 'Обриши претрагу';

  @override
  String get filterBySpeaker => 'Филтрирај по говорнику';

  @override
  String get notNow => 'Не сада';

  @override
  String get discard => 'Одбаци';

  @override
  String get keepEditing => 'Настави уређивање';

  @override
  String get discardChangesTitle => 'Одбацити промене?';

  @override
  String get discardChangesMessage => 'Ваше несачуване промене ће бити изгубљене.';

  @override
  String get pause => 'Пауза';

  @override
  String deleteConversationsTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Обрисати разговоре ($count)?',
      one: 'Обрисати 1 разговор?',
    );
    return '$_temp0';
  }

  @override
  String get deleteConversationsMessage =>
      'Бришу се и повезани задаци, аудио-снимци и успомене. Успомене које сте написали или уредили остају.';

  @override
  String conversationsDeletedCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Обрисано разговора: $count',
      one: '1 разговор обрисан',
    );
    return '$_temp0';
  }

  @override
  String conversationsMovedCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Премештено разговора: $count',
      one: '1 разговор премештен',
    );
    return '$_temp0';
  }

  @override
  String get failedToMoveConversations => 'Премештање разговора није успело';

  @override
  String discardedConversationTitle(String duration) {
    return 'Одбачено · $duration';
  }

  @override
  String get noConversationsHeroMessage =>
      'Разговори које снимите појављују се овде. Додирните дугме за снимање на почетној да снимите први.';

  @override
  String get conversationMap => 'Мапа разговора';

  @override
  String conversationCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Разговора: $count',
      one: '1 разговор',
    );
    return '$_temp0';
  }

  @override
  String taskCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Задатака: $count',
      one: '1 задатак',
    );
    return '$_temp0';
  }

  @override
  String get skipBack10Seconds => 'Назад 10 секунди';

  @override
  String get skipForward10Seconds => 'Напред 10 секунди';

  @override
  String get failedToShareRecap => 'Дељење резимеа није успело';

  @override
  String get captureOfflineBuffering => 'Ван мреже, баферовање';

  @override
  String captureOfflineBufferingFor(int minutes) {
    return 'Ван мреже, баферовање · $minutes мин';
  }

  @override
  String get memoryDetailsTitle => 'Сећање';

  @override
  String get editMemoryTitle => 'Измени сећање';

  @override
  String get newMemoryTitle => 'Ново сећање';

  @override
  String get memoryReadOnlyHint => 'Ово сећање се чува као историја и не може да се мења.';

  @override
  String get openConversation => 'Отвори разговор';

  @override
  String get memoryGraphTitle => 'Граф сећања';

  @override
  String get memoryReviewTitle => 'Шта сам данас научио';

  @override
  String get memoryReviewRight => 'Тачно';

  @override
  String get memoryReviewWrong => 'Нетачно';

  @override
  String get memoryReviewFix => 'Исправи';

  @override
  String get memoryReviewConfirmed => 'Потврђено.';

  @override
  String get memoryReviewDropped => 'Уклоњено из ваших успомена.';

  @override
  String get memoryReviewUpdated => 'Ажурирано.';

  @override
  String get memoryReviewSaveFailed => 'Чување није успело, покушајте поново';

  @override
  String get indentTask => 'Увуци';

  @override
  String get outdentTask => 'Извуци';

  @override
  String get goalDeleted => 'Циљ је обрисан';

  @override
  String get sharedTasksAcceptFailed => 'Није могуће прихватити ове задатке. Можда сте ово дељење већ прихватили.';

  @override
  String get pausePlayback => 'Пауза';

  @override
  String get deleteSample => 'Обриши узорак';

  @override
  String get deletePersonTitle => 'Обрисати особу?';

  @override
  String get deletePersonLabel => 'Обриши особу';

  @override
  String get noPeopleYet => 'Још нема особа';

  @override
  String deleteTasksTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Обрисати задатке ($count)?',
      one: 'Обрисати 1 задатак?',
    );
    return '$_temp0';
  }

  @override
  String tasksCountLabel(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Задатака: $count',
      one: '1 задатак',
    );
    return '$_temp0';
  }

  @override
  String homeUnresolvedTasks(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Незавршени задаци: $count',
      one: 'Имате 1 незавршен задатак',
    );
    return '$_temp0';
  }

  @override
  String sharedTasksAdded(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Додато задатака на вашу листу: $count',
      one: 'Додат је 1 задатак на вашу листу',
    );
    return '$_temp0';
  }

  @override
  String sharedTasksAddButton(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Додај задатке ($count)',
      one: 'Додај 1 задатак',
    );
    return '$_temp0';
  }

  @override
  String sharedTasksTitle(String name, int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'задатке ($count)',
      one: '1 задатак',
    );
    return '$name дели $_temp0';
  }

  @override
  String exportedToPlatform(String platform) {
    return 'Извезено у $platform';
  }

  @override
  String taskDueDate(String date) {
    return 'Рок: $date';
  }

  @override
  String get linkEvent => 'Повежи догађај';

  @override
  String get noCalendarEventsNearby => 'Око овог времена нема догађаја у календару.';

  @override
  String get suggestedEvent => 'Предложено';

  @override
  String get openInGoogleCalendar => 'Отвори у Google календару';

  @override
  String get shareWithAttendees => 'Подели са учесницима';

  @override
  String get unlinkCalendarEvent => 'Уклони везу са догађајем';

  @override
  String meetingNotesSubject(String title) {
    return 'Белешке: $title';
  }

  @override
  String get previousResult => 'Претходни резултат';

  @override
  String get nextResult => 'Следећи резултат';

  @override
  String get playFromHere => 'Пусти одавде';

  @override
  String get shareConversationQuestion => 'Поделити разговор?';

  @override
  String get conversationTasksEmptyMessage => 'Задаци из овог разговора ће се појавити овде.';

  @override
  String get noPendingTasks => 'Нема задатака на чекању';

  @override
  String nCompleted(int count) {
    return 'Завршено: $count';
  }

  @override
  String get identifySpeaker => 'Означи говорника';

  @override
  String get couldNotLoadCheckout => 'Страница за плаћање није могла да се учита. Проверите везу и покушајте поново.';

  @override
  String get phoneFreeCallLimitReached =>
      'Достигнуто је месечно ограничење бесплатних позива. Ресетује се следећег месеца.';

  @override
  String get couldNotLoadImportHistory => 'Историја увоза није могла да се учита';

  @override
  String get phoneCallButton => 'Позови';

  @override
  String get searchContacts => 'Претражи контакте';

  @override
  String get phoneContactsAccessTitle => 'Дозволи приступ контактима';

  @override
  String get phoneSelectCountryTitle => 'Изабери државу';

  @override
  String get phoneNoVerifiedNumbersTitle => 'Нема потврђених бројева';

  @override
  String get phoneNoVerifiedNumbersMessage => 'Потврдите свој број да бисте звали преко Omi.';

  @override
  String get phoneDeleteNumberFailed => 'Није могуће избрисати овај број';

  @override
  String get forgetDeviceConfirmTitle => 'Заборавити уређај?';

  @override
  String get forgetDeviceConfirmMessage => 'Omi више неће повезивати овај уређај.';

  @override
  String get deviceForgottenMessage => 'Уређај је заборављен';

  @override
  String get unpairDeviceConfirmTitle => 'Раскинути упаривање уређаја?';

  @override
  String get rollBack => 'Врати';

  @override
  String dataRateKbps(String rate) {
    return '$rate kbps';
  }

  @override
  String get diagnosticsExportTitle => 'Дијагностика Omi уређаја';

  @override
  String get diagnosticsFailBadge => 'Неуспешно';

  @override
  String diagnosticsReconnectedIn(String duration) {
    return 'поново повезано за $duration';
  }

  @override
  String timeCompactDays(int count) {
    return '$countд';
  }

  @override
  String durationAgo(String duration) {
    return 'пре $duration';
  }

  @override
  String get sttLanguageFollowsPrimary => 'Прати ваш главни језик';

  @override
  String get creatorPayouts => 'Исплате креаторима';

  @override
  String get sttLanguageOverride => 'Промени';

  @override
  String get sttUsePrimaryLanguage => 'Користи главни језик';

  @override
  String sttPrimaryLanguageUnsupported(String language, String fallback) {
    return 'Овај провајдер не подржава $language, па користи $fallback.';
  }

  @override
  String deviceRamBelowMinimum(String ram) {
    return 'Откривена RAM меморија: $ram GB. Препоручени минимум: 4 GB.';
  }

  @override
  String olderIphoneModelDetected(String model) {
    return 'Откривен модел: $model (старији од iPhone XS). Препознавање на уређају може бити спорије.';
  }

  @override
  String get copyLogs => 'Копирај дневнике';

  @override
  String get openProviderDocs => 'Отвори документацију';

  @override
  String get getApiKey => 'Преузми API кључ';

  @override
  String get showApiKey => 'Прикажи API кључ';

  @override
  String get hideApiKey => 'Сакриј API кључ';

  @override
  String removeVocabularyWord(String word) {
    return 'Уклони $word';
  }

  @override
  String vocabularyWordCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count речи',
      one: '1 реч',
    );
    return '$_temp0';
  }

  @override
  String phoneFreeCallsRemaining(int remaining, int limit) {
    return 'Преостало $remaining од $limit бесплатних позива овог месеца';
  }

  @override
  String phoneFreeCallsRemainingWithMax(int remaining, int limit, int minutes) {
    return 'Преостало $remaining од $limit бесплатних позива овог месеца · до $minutes мин сваки';
  }

  @override
  String get appCreators => 'Креатори апликација';

  @override
  String get homeScreen => 'Почетни екран';

  @override
  String get phoneCalls => 'Телефонски позиви';

  @override
  String get vadGate => 'VAD Gate';

  @override
  String get vadGateDescription => 'Прескаче тихи звук пре транскрипције да смањи трошкове.';

  @override
  String get flashCustomFirmware => 'Инсталирај прилагођени фирмвер';

  @override
  String get flashCustomFirmwareDescription => 'Инсталирајте прилагођене верзије фирмвера';

  @override
  String get selectFirmwareZip => 'Изаберите ZIP датотеку фирмвера';

  @override
  String get customFirmwareWarning =>
      'Прилагођени фирмвер може трајно да оштети уређај. Проверите да ли је ово исправна верзија Omi фирмвера и не прекидајте везу током ажурирања.';

  @override
  String get firmwareFlashed => 'Фирмвер је инсталиран';

  @override
  String get deviceWillRestart => 'Уређај ће се поново покренути.';

  @override
  String get exportFailedTryAgain => 'Извоз није успео. Покушајте поново.';

  @override
  String firmwareFlashTarget(String deviceName) {
    return 'Уређај: $deviceName';
  }

  @override
  String get keepSubscription => 'Задржи претплату';

  @override
  String get couldNotLoadPage => 'Страница није могла да се учита. Проверите везу и покушајте поново.';

  @override
  String leaveFlowStepOf(int current, int total) {
    return 'Корак $current од $total';
  }

  @override
  String get sharedTasksLinkExpired => 'Ови дељени задаци нису пронађени или је веза истекла.';

  @override
  String get sharedTasksUnknownSender => 'Неко';

  @override
  String get allow => 'Дозволи';

  @override
  String get permissionAllowed => 'Дозвољено';

  @override
  String get permissionBlockedHint => 'Искључено у Подешавањима. Дозволите то тамо да бисте ово користили.';

  @override
  String get useDifferentAccount => 'Користи други налог';

  @override
  String onboardingStepOf(int current, int total) {
    return 'Корак $current од $total';
  }

  @override
  String get onboardingCompleteMessage =>
      'Оставите Omi да ради неколико дана. Ваши разговори, успомене и задаци почеће да се попуњавају.';

  @override
  String get cantFindDeviceHint =>
      'Не можете да пронађете уређај? Проверите да ли је укључен и близу телефона, па поново претражите.';

  @override
  String get scanAgain => 'Претражи поново';

  @override
  String get howToPair => 'Како упарити';

  @override
  String get contactSupportAction => 'Контактирај подршку';

  @override
  String deviceOfflineWakeHint(String deviceName) {
    return '$deviceName није повезан. Притисните његово дугме да га пробудите, па покушајте поново.';
  }

  @override
  String batteryLevelSemantics(int level) {
    return 'Батерија $level%';
  }

  @override
  String get updateOmiGlassFirmware => 'Ажурирај фирмвер за OmiGlass';

  @override
  String get deviceConnecting => 'Повезивање…';

  @override
  String get recordOptionsTip => 'Савет: додирните стрелицу на дугмету за снимање да бисте снимили телефонски позив.';

  @override
  String get firmwareUpdateFailedTitle => 'Ажурирање није успело';

  @override
  String get firmwareUpdateFailedMessage =>
      'Ажурирање није завршено. Уређај је и даље на тренутном фирмверу и безбедан је за употребу. Држите га напуњеним и близу телефона, па покушајте поново.';

  @override
  String get firmwareDownloadFailedMessage =>
      'Ажурирање није могло да се преузме и уређај није промењен. Проверите интернет везу, па покушајте поново.';

  @override
  String get firmwareBatteryUnavailable =>
      'Ниво батерије још није доступан. Сачекајте тренутак и поново се повежите ако се то не промени.';

  @override
  String firmwareBatteryTooLow(int level) {
    return 'Батерија је на $level%. Пре ажурирања напуните уређај на најмање 30%.';
  }

  @override
  String get startUpdate => 'Започни ажурирање';

  @override
  String get otaNotSupported => 'Овај фирмвер не може да се ажурира преко Wi-Fi мреже.';

  @override
  String otaConnectFailed(String deviceName) {
    return 'Повезивање са уређајем $deviceName није успело. Држите га укљученим и близу, па покушајте поново.';
  }

  @override
  String get otaUpdateUnavailable => 'Ово ажурирање тренутно није доступно. Покушајте касније.';

  @override
  String get otaStarting => 'Покретање ажурирања…';

  @override
  String get otaStartFailed =>
      'Ажурирање није могло да почне. Проверите назив и лозинку Wi-Fi мреже, па покушајте поново.';

  @override
  String otaRebooting(String deviceName) {
    return '$deviceName се поново покреће са новим фирмвером.';
  }

  @override
  String get otaUpdateCancelled => 'Ажурирање је отказано';

  @override
  String get cancelUpdate => 'Откажи ажурирање';

  @override
  String get otaKeepNearby => 'Током ажурирања држите уређај укљученим и близу и не затварајте апликацију.';

  @override
  String get otaWifiConnecting => 'Повезивање на Wi-Fi…';

  @override
  String get otaWifiConnected => 'Повезано на Wi-Fi';

  @override
  String get otaWifiFailed => 'Повезивање на Wi-Fi није успело. Проверите назив мреже и лозинку.';

  @override
  String get otaDownloadFailed => 'Преузимање фирмвера није успело. Проверите Wi-Fi везу и покушајте поново.';

  @override
  String get otaInstallFailed => 'Инсталација није успела. Уређај је и даље на тренутном фирмверу.';

  @override
  String otaUpdatedMessage(String deviceName) {
    return '$deviceName је ажуриран и сам ће се поново покренути.';
  }

  @override
  String get showPassword => 'Прикажи лозинку';

  @override
  String get hidePassword => 'Сакриј лозинку';

  @override
  String get appNotFoundOrRemoved => 'Ова апликација више није доступна';

  @override
  String get startupFailedTitle => 'Omi није успео да се покрене';

  @override
  String get startupFailedMessage =>
      'Нешто је пошло по злу током покретања Omi-ја. Проверите везу, а затим покушајте поново.';

  @override
  String get startupFailedConfigMessage =>
      'Ова верзија Omi-ја има проблем са конфигурацијом. Није у питању проблем са вашим уређајем. Контактирајте подршку и приложите детаље испод.';

  @override
  String get discardRecordingTitle => 'Одбацити снимање?';

  @override
  String get discardRecordingMessage => 'Ваш узорак гласа још није сачуван. Ако сада изађете, биће одбачен.';

  @override
  String get keepRecording => 'Настави снимање';

  @override
  String get view => 'Прикажи';

  @override
  String appDataAccessTitle(String appName) {
    return 'Дозволити приступ апликацији $appName?';
  }

  @override
  String appDataAccessMessage(String appName) {
    return '$appName ће примати ваше разговоре, успомене и снимке на серверу свог програмера. Omi није одговоран за то како се ти подаци тамо користе.';
  }

  @override
  String appDisabledNamed(String appName) {
    return '$appName је онемогућена';
  }

  @override
  String appRatingCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count оцена',
      one: '1 оцена',
    );
    return '$_temp0';
  }

  @override
  String previewImageLabel(int index, int total) {
    return 'Снимак екрана $index од $total';
  }

  @override
  String chatWithApp(String appName) {
    return 'Ћаскање са $appName';
  }

  @override
  String appSettingsLabel(String appName) {
    return 'Подешавања апликације $appName';
  }

  @override
  String get appOptions => 'Опције апликације';

  @override
  String get cancelSubscriptionKeepAccessMessage => 'Приступ ћете задржати до краја текућег обрачунског периода.';

  @override
  String get chatSendMessage => 'Пошаљи поруку';

  @override
  String get chatAddAttachment => 'Додај прилог';

  @override
  String get removeAttachment => 'Уклони прилог';

  @override
  String get chatRemoveSelectedText => 'Уклони цитирани текст';

  @override
  String get chatOfflineHint => 'Нисте на мрежи. Поново се повежите да бисте слали поруке.';

  @override
  String get chatReplyFailed => 'Omi није могао да одговори. Проверите везу и покушајте поново.';

  @override
  String disableAppNamed(String appName) {
    return 'Онемогући $appName';
  }

  @override
  String get whatWentWrong => 'Шта није у реду?';

  @override
  String get selectAReason => 'Изаберите разлог';

  @override
  String get submit => 'Пошаљи';

  @override
  String get feedbackReasonTooVerbose => 'Превише опширно';

  @override
  String get feedbackReasonIncorrect => 'Нетачно или измишљено';

  @override
  String get feedbackReasonNotHelpful => 'Некорисно или небитно';

  @override
  String get feedbackReasonIgnoredInstructions => 'Није пратио упутства';

  @override
  String get additionalFeedbackOptional => 'Додатне повратне информације (опционо)';

  @override
  String get helpful => 'Корисно';

  @override
  String daySummaryForDate(String date) {
    return 'Резиме дана · $date';
  }

  @override
  String get chatStarterYesterday => 'Шта сам радио јуче?';

  @override
  String get chatStarterDoDifferently => 'Шта бих данас могао да урадим другачије?';

  @override
  String get chatStarterTeachMe => 'Можеш ли да ме научиш нешто ново?';

  @override
  String get thinking => 'Размишљам';

  @override
  String get couldNotLoadWhatsNew => 'Није могуће учитати новости';

  @override
  String get githubRepositoryUrl => 'URL GitHub репозиторијума';

  @override
  String get githubRepositoryUrlHint => 'Веза до репозиторијума изворног кода апликације';

  @override
  String get triggerEvents => 'Догађаји покретања';

  @override
  String get noAppsInCategoryYet => 'Још нема апликација у овој категорији';

  @override
  String get scopes => 'Опсези';

  @override
  String get aiAppGeneratorBannerTitle => 'Направите апликацију уз AI једним додиром';

  @override
  String get refreshManifest => 'Освежи манифест';

  @override
  String versionLabel(String version) {
    return 'Верзија $version';
  }

  @override
  String appUsersCount(int count) {
    return '$count+ корисника';
  }

  @override
  String get discovery => 'Откриће';

  @override
  String get chatBlockShowMore => 'Прикажи више';

  @override
  String get chatBlockShowLess => 'Прикажи мање';

  @override
  String get triggerEvent => 'Događaj okidača';

  @override
  String get webhookUrl => 'URL webhook-a';

  @override
  String get appHomeUrl => 'URL početne stranice aplikacije';

  @override
  String get authUrl => 'URL za autentifikaciju';

  @override
  String get setupCompletedUrl => 'URL završetka podešavanja';

  @override
  String get chatToolsManifestUrl => 'URL manifesta alata za ćaskanje';

  @override
  String get invalidWebhookUrlError => 'Unesite važeći URL webhook-a';

  @override
  String get githubRepositoryUrlRequired => 'URL GitHub repozitorijuma je obavezan';

  @override
  String get removeScreenshot => 'Ukloni snimak ekrana';

  @override
  String get addScreenshot => 'Dodaj snimak ekrana';

  @override
  String get aiGenRegenerateIcon => 'Поново генериши иконицу';

  @override
  String categoryAppCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Апликације: $count',
      one: '1 апликација',
    );
    return '$_temp0';
  }

  @override
  String get generateDescription => 'Генериши опис';

  @override
  String get selectImageFileTitle => 'Изаберите датотеку слике';

  @override
  String get selectThumbnailImageTitle => 'Изаберите сличицу';

  @override
  String get appIdNotFoundError => 'ID апликације није пронађен';

  @override
  String get manifestRefreshedSuccess => 'Манифест је успешно освежен';

  @override
  String get manifestRefreshFailed => 'Освежавање манифеста није успело';

  @override
  String get captureRecordingsSheetTitle => 'Снимци овог разговора';

  @override
  String get captureRecordingSeparate => 'Одвоји…';

  @override
  String get captureRecordingSeparateTitle => 'Одвојити овај снимак?';

  @override
  String captureRecordingSeparateMessage(String recording) {
    return '$recording ће се приказивати као засебан разговор и више се неће груписати са овим догађајем.';
  }

  @override
  String get captureRecordingSeparateConfirm => 'Одвоји';

  @override
  String get captureRecordingSeparateFailed => 'Одвајање није успело. Покушајте поново.';

  @override
  String get captureRecordingOpenFailed => 'Није могуће отворити овај снимак.';

  @override
  String get captureRecordingViewing => 'Прегледате овај снимак';

  @override
  String captureRecordedBy(String devices) {
    return 'Снимио: $devices';
  }

  @override
  String get captureSourceDesktop => 'Рачунар';

  @override
  String get renameConversation => 'Преименуј';

  @override
  String captureRecordingsCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Снимака: $count',
      one: '1 снимак',
    );
    return '$_temp0';
  }

  @override
  String get captureSourcePendant => 'Привезак';

  @override
  String get conversationDeveloperTools => 'Алати за програмере у разговорима';

  @override
  String get conversationDeveloperToolsDescription =>
      'Прикажи „Копирај ID разговора“ и „Тестирај упит“ у менију разговора';

  @override
  String participantsSummary(String name, int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'још $count',
      many: 'још $count',
      few: 'још $count',
      one: 'још 1',
    );
    return '$name + $_temp0';
  }

  @override
  String get recordingAndTranscription => 'Снимање и препис';

  @override
  String get notificationsAndDisplay => 'Обавештења и приказ';

  @override
  String get helpAndAbout => 'Помоћ и о апликацији';

  @override
  String get speakerTagPromptTitle => 'Помозите Omi-ју да препознаје гласове';

  @override
  String get speakerTagPromptIsThisYou => 'Да ли сте то били ви?';

  @override
  String speakerTagPromptIsThisPerson(String name) {
    return 'Да ли је ово $name?';
  }

  @override
  String get speakerTagPromptWhoIsThis => 'Ко је ово?';

  @override
  String get speakerTagPromptThatsMe => 'То сам ја';

  @override
  String get speakerTagPromptNotMe => 'Нисам ја';

  @override
  String get speakerTagPromptSomeoneNew => 'Неко нови';

  @override
  String get speakerTagPromptDontKnow => 'Неко кога не познајем';

  @override
  String get speakerTagPromptNotSure => 'Нисам сигуран';

  @override
  String get speakerTagPromptPlayClip => 'Пусти исечак';

  @override
  String get speakerTagPromptSaveVoicesTitle => 'Запамти гласове особа које именујеш';

  @override
  String get speakerTagPromptSaveVoicesBody =>
      'Omi чува кратак узорак гласа да би их следећи пут препознао. Ово можете променити било када у Подешавањима.';

  @override
  String get speakerTagPromptThanks => 'Хвала! Omi ће све боље препознавати гласове.';

  @override
  String get speakerTagPromptNameHint => 'Име особе';

  @override
  String get speakerTagPromptClipUnavailable => 'Није могуће пустити овај исечак';

  @override
  String get speakerTagPromptAnswerFailed => 'Чување није успело. Покушајте поново.';

  @override
  String get voiceSettingsAskToTag => 'Тражи од мене да означим гласове';

  @override
  String get voiceSettingsAskToTagSubtitle => 'Повремено Omi пита ко је говорио у вашим недавним разговорима';

  @override
  String get voiceSettingsSaveOthersSubtitle =>
      'Када некога именујете, Omi чува кратак узорак гласа да би га следећи пут препознао';

  @override
  String get leaveBlank => 'Оставите празно';

  @override
  String get mcpOAuthSetup =>
      'На claude.ai додајте прилагођени конектор и налепите URL сервера. Ако Claude тражи напредни OAuth Client ID, користите вредност испод и оставите тајну празном — никада не користите свој MCP API кључ као OAuth тајну.';

  @override
  String get claudeCode => 'Claude Code';

  @override
  String get addToClaudeCodeConfig => 'Додај у ~/.claude.json';

  @override
  String get claudeDesktopConnectorSetup =>
      'На Claude Desktop → Settings → Connectors додајте прилагођени конектор и налепите URL сервера. Ако Claude тражи напредни OAuth Client ID, користите вредност испод и оставите тајну празном — никада не користите свој MCP API кључ као OAuth тајну.';

  @override
  String get transcriptionUnavailableRecordingContinues =>
      'Транскрипције нису доступне, снимање се наставља на уређају и биће обрађено касније';

  @override
  String transcriptionsPendingFraction(int pending, int total) {
    return 'Транскрипције на чекању $pending/$total';
  }

  @override
  String get captureSourceCall => 'Позив';

  @override
  String get captureSourcePhoneMic => 'Микрофон телефона';

  @override
  String captureStatusWithSource(String status, String source) {
    return '$status · $source';
  }

  @override
  String get resume => 'Настави';

  @override
  String get finish => 'Заврши';

  @override
  String get pendantPausedResumesWhenYouFinish => 'Привезак паузиран · наставља када завршите';

  @override
  String get pendantIsListeningTitle => 'Ваш привезак слуша';

  @override
  String get oneSourceAtATime => 'Omi снима само из једног извора истовремено.';

  @override
  String get recordWithPhoneInstead => 'Уместо тога снимај телефоном';

  @override
  String get pendantPausesUntilYouFinish => 'Привезак је паузиран док не завршите';

  @override
  String get pendantPausesDuringCall => 'Привезак је паузиран током позива';

  @override
  String get keepUsingPendant => 'Настави са привеском';

  @override
  String get recordWith => 'Снимај помоћу';

  @override
  String get moreWaysToRecord => 'Више начина снимања';

  @override
  String get openCall => 'Отвори позив';

  @override
  String get captureRecoveryBannerTitle => 'Omi не шаље звук';

  @override
  String get phoneRecordingBlockedByPendantBatch => 'Zaustavite Transcribe Later na privesku pre snimanja telefonom.';

  @override
  String get captureNotTranscribing => 'Нема транскрипције';

  @override
  String get captureAudioSavedTranscribesLater => 'Звук је сачуван, транскрипција касније';

  @override
  String get captureBannerTryReconnect => 'Покушај поново да повежеш';

  @override
  String get captureBannerRetrySync => 'Понови синхронизацију';

  @override
  String get captureWedgeBleExplanation =>
      'Bluetooth веза са вашим Omi је стала, па звук не стиже до апликације. Omi наставља да снима на уређају и синхронизоваће се када се веза опорави. Поновни покушај поново успоставља везу; ако и даље не успева, проверите уређај у Подешавања > Уређај.';

  @override
  String get captureConnecting => 'Повезивање…';

  @override
  String get captureNoAudioDetail => 'Привезак је повезан, али звук не стиже до вашег телефона';

  @override
  String get captureIngressNeedsReconnect => 'Аудио не стиже до апликације — поново повежите Omi';

  @override
  String get captureIngressNeedsReconnectExplanation =>
      'Апликација више не може да прима аудио са Omi уређаја и није успела аутоматски да поврати везу. Искључите и поново повежите уређај — у подешавањима уређаја или га искључите и укључите. Аудио сачуван на уређају синхронизоваће се касније.';

  @override
  String get captureStillRecording => 'Снимање се наставља';

  @override
  String get captureMicInUseElsewhere => 'Микрофон користи друга апликација';

  @override
  String get captureMicInterruptedDetail =>
      'Позив или друга апликација преузела је микрофон, па Omi тренутно не чује. Omi ће сам наставити кад микрофон буде слободан. Све снимљено до сада је безбедно.';

  @override
  String get captureCustomSttUnreachableDetail =>
      'Ваша прилагођена услуга претварања говора у текст није доступна. Omi чува звук на овом телефону и послаће га кад се услуга врати. Ништа се не губи.';

  @override
  String get captureStarting => 'Покретање…';

  @override
  String get capturePhoneStorageFull => 'Меморија телефона је пуна';

  @override
  String get captureStorageAlmostFull => 'Меморија је скоро пуна';

  @override
  String participantsSummaryUncounted(String name) {
    return '$name и други';
  }

  @override
  String get deviceOnboardingVoiceReplyTitle => 'Чујте Omi одговоре';

  @override
  String get deviceOnboardingVoiceReplySample => 'Разумем. Ваш следећи састанак почиње за двадесет минута.';

  @override
  String get deviceOnboardingAllSetTitle => 'Све је спремно';

  @override
  String get deviceOnboardingAllSetSubtitle => 'Додирните ред да бисте га прегледали или променили.';

  @override
  String get deviceOnboardingAllSetSinglePressBadge => '1×';

  @override
  String get deviceOnboardingAllSetDoublePressBadge => '2×';

  @override
  String get deviceOnboardingVoiceReplySubtitle =>
      'Када питате помоћу дугмета, Omi може да прочита свој одговор наглас.';

  @override
  String get deviceOnboardingVoiceReplyPreviewIdle => 'Чуј свој последњи одговор';

  @override
  String get deviceOnboardingVoiceReplyPreviewPlaying => 'Пуштање вашег последњег одговора...';

  @override
  String deviceOnboardingVoiceReplyPreviewThroughDevice(String device) {
    return 'Преко $device';
  }

  @override
  String get deviceOnboardingVoiceReplyPreviewThroughPhoneSpeaker => 'Преко звучника телефона';

  @override
  String get deviceOnboardingVoiceReplyPreviewThroughCurrentOutput => 'Преко тренутног аудио излаза';

  @override
  String get deviceOnboardingVoiceReplyOffDescription => 'Одговори остају на екрану. Ништа се не говори.';

  @override
  String get deviceOnboardingVoiceReplyHeadphonesDescription =>
      'Приватно. Говори само преко AirPods, Bluetooth или жичаних слушалица.';

  @override
  String get deviceOnboardingVoiceReplyAlwaysDescription => 'Користи звучник телефона када нису повезане слушалице.';

  @override
  String get deviceOnboardingVoiceReplyStatusOff => 'Omi ће ћутати. Одговори се и даље појављују у апликацији.';

  @override
  String deviceOnboardingVoiceReplyStatusHeadphonesConnected(String device) {
    return '$device повезан. Omi ће говорити овде.';
  }

  @override
  String get deviceOnboardingVoiceReplyStatusHeadphonesDisconnected =>
      'Нису повезане слушалице. Omi ћути док не повежете неке.';

  @override
  String deviceOnboardingVoiceReplyStatusAlwaysHeadphones(String device) {
    return 'Репродуцира преко $device.';
  }

  @override
  String get deviceOnboardingVoiceReplyStatusAlwaysSpeaker => 'Свира наглас преко звучника телефона.';

  @override
  String deviceOnboardingVoiceReplySettingsHint(String settings, String voiceResponse) {
    return 'Ово можете променити било када у $settings › $voiceResponse';
  }

  @override
  String deviceOnboardingAllSetReplayHint(String settings, String deviceSettings, String deviceTutorial) {
    return 'Поновите овај обилазак било када у $settings › $deviceSettings › $deviceTutorial';
  }

  @override
  String get deviceOnboardingVoiceReplyGenericHeadphones => 'Слушалице';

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
  String get usageMinutes => 'минута';

  @override
  String get usageWords => 'Words';

  @override
  String get usageTasks => 'Задаци';

  @override
  String get usageMonth => 'Овог месеца';

  @override
  String get usageYear => 'Ове године';

  @override
  String get usageAll => 'Свих времена';

  @override
  String get usageNow => 'now';

  @override
  String get usageChatThisMonth => 'Chat this month';

  @override
  String get appearance => 'Izgled';

  @override
  String get appearanceSystem => 'Sistem';

  @override
  String get appearanceLight => 'Svetlo';

  @override
  String get appearanceDark => 'Tamno';

  @override
  String get chatDiscardRecording => 'Одбаци';

  @override
  String get voiceQuestionNoSpeech => 'Нисам разумео — покушајте поново';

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
  String get searchPeople => 'Претражи особе';

  @override
  String addQueryAsNewPerson(String query) {
    return 'Додај „$query“ као нову особу';
  }

  @override
  String showAllPeople(int count) {
    return 'Прикажи све особе ($count)';
  }

  @override
  String chatGreeting(String name) {
    return 'Здраво $name, питај било шта';
  }

  @override
  String get activity => 'Активност';

  @override
  String get places => 'Места';

  @override
  String get recaps => 'Резимеи';

  @override
  String get recent => 'Недавно';

  @override
  String get searchPartialFailure => 'Неки резултати нису могли да се учитају';

  @override
  String get peopleSearchPlaceholder => 'Претражи особе';

  @override
  String get peopleNotHeardYet => 'Још није чуто';

  @override
  String get peopleRecent => 'Недавно';

  @override
  String get deletePeopleMessage =>
      'Ово уклања њихове узорке гласа и не може се поништити. Њихове реплике у прошлим разговорима постају неименовани говорници.';

  @override
  String get personTalkTime => 'Време говора';

  @override
  String get personLastHeard => 'Последњи пут чуто';

  @override
  String deletePeopleTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Избрисати особе: $count?',
      one: 'Избрисати 1 особу?',
    );
    return '$_temp0';
  }

  @override
  String get peopleFilterNeedsVoice => 'Потребан глас';

  @override
  String peopleCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Особа: $count',
      one: '1 особа',
    );
    return '$_temp0';
  }

  @override
  String get noMatchingPeople => 'Нема одговарајућих особа';

  @override
  String get deselectAll => 'Поништи избор свих';

  @override
  String get voiceRecognitionSettings => 'Препознавање гласа';

  @override
  String get greetingMorning => 'Добро јутро';

  @override
  String get greetingAfternoon => 'Добар дан';

  @override
  String get greetingEvening => 'Добро вече';

  @override
  String greetingWithName(String greeting, String name) {
    return '$greeting, $name';
  }

  @override
  String get whatDoYouWantToKnow => 'Šta želite da znate?';

  @override
  String get askSuggestDecide => 'Šta sam danas odlučio?';

  @override
  String get askSuggestOwe => 'Šta još dugujem ljudima?';

  @override
  String get askSuggestNotice => 'Šta je Omi primetio?';

  @override
  String get pastChats => 'Prethodni razgovori';

  @override
  String get newChat => 'Novi razgovor';

  @override
  String get startFresh => 'Počni ispočetka';

  @override
  String get noPastChats => 'Vaši razgovori sa Omijem pojavljuju se ovde.';

  @override
  String get deleteChatQuestion => 'Izbrisati ovaj razgovor?';

  @override
  String get deleteChatMessage => 'Trajno nestaje iz prethodnih razgovora.';

  @override
  String get deleteChat => 'Izbriši razgovor';

  @override
  String get appsAskWith => 'Pitaj Omi uz';

  @override
  String conversationsTodayCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count razgovora danas.',
      one: '1 razgovor danas.',
      zero: 'Danas nema razgovora.',
    );
    return '$_temp0';
  }

  @override
  String get meetingScreenshotsTitle => 'Шта је било на екрану';

  @override
  String get meetingScreenshotFallbackCaption => 'Снимак екрана са овог састанка';

  @override
  String get deleteMeetingScreenshotTitle => 'Избрисати снимак екрана?';

  @override
  String get deleteMeetingScreenshotMessage =>
      'Ово уклања снимак екрана из белешке овог састанка. Не може се опозвати.';

  @override
  String get conversationSummaryFailed => 'Резиме није успео';

  @override
  String get reconnectionsRecent => 'Поновна повезивања (последњих 7 дана)';

  @override
  String get failedConnections => 'Неуспеле везе';

  @override
  String get failedConnectionsRecent => 'Неуспеле везе (последњих 7 дана)';

  @override
  String diagnosticsCountSincePairing(int count) {
    return '$count од упаривања';
  }

  @override
  String get peopleFilterLowConfidence => 'Мала поузданост';

  @override
  String get peopleFilterPinned => 'Закачени';

  @override
  String peoplePinnedCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Закачених: $count',
      one: '1 закачен',
    );
    return '$_temp0';
  }

  @override
  String get confidenceConfirmed => 'Потврђено';

  @override
  String get confidenceLikely => 'Вероватно';

  @override
  String get confidenceUnverified => 'Непроверено';

  @override
  String confidenceMeterLabel(String level) {
    return 'Поузданост: $level';
  }

  @override
  String confidenceReasonLabeled(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Означили сте $count пута',
      one: 'Означили сте једном',
    );
    return '$_temp0';
  }

  @override
  String confidenceReasonPicked(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Изабрано у предлозима: $count',
      one: 'Изабрано у 1 предлогу',
    );
    return '$_temp0';
  }

  @override
  String confidenceReasonAutoConfirmed(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Потврђених аутоматских ознака: $count',
      one: 'Потврдили сте 1 аутоматску ознаку',
    );
    return '$_temp0';
  }

  @override
  String get confidenceReasonAutoOnly => 'Означено аутоматски, још није потврђено';

  @override
  String get confidenceReasonNeverConfirmed => 'Никад потврђено';

  @override
  String get confidenceReasonCorrected => 'Исправили сте његово подударање';

  @override
  String get confidenceReasonVoiceReady => 'глас сачуван';

  @override
  String get confidenceReasonNeedsVoice => 'још нема узорка гласа';

  @override
  String get confidenceReasonNotHeard => 'још није чут';

  @override
  String get confidenceSheetTitle => 'Поузданост';

  @override
  String confidenceSummaryConfirmed(String name) {
    return 'Omi препознаје глас особе $name, а ви сте то потврдили.';
  }

  @override
  String confidenceSummaryLikely(String name) {
    return 'Omi обично препознаје глас особе $name, али сте га потврдили тек неколико пута.';
  }

  @override
  String confidenceSummaryUnverified(String name) {
    return 'Још нисте означили нити потврдили $name, па Omi није сигуран да препознаје глас те особе.';
  }

  @override
  String get confidenceEvidenceHeader => 'Докази';

  @override
  String evidenceManualLabels(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Означили сте у разговорима: $count',
      one: 'Означили сте у 1 разговору',
    );
    return '$_temp0';
  }

  @override
  String evidenceCardConfirms(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Да на предлоге: $count',
      one: 'Да на 1 предлог',
    );
    return '$_temp0';
  }

  @override
  String evidenceCardPicks(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Изабрано у предлозима: $count',
      one: 'Изабрано у 1 предлогу',
    );
    return '$_temp0';
  }

  @override
  String evidenceAutoConfirmed(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Потврђених аутоматских ознака: $count',
      one: 'Потврдили сте 1 аутоматску ознаку',
    );
    return '$_temp0';
  }

  @override
  String evidenceAutoCorrected(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Променили сте $count аутоматских ознака на другу особу',
      one: 'Променили сте 1 аутоматску ознаку на другу особу',
    );
    return '$_temp0';
  }

  @override
  String evidenceAutoUnconfirmed(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Аутоматских ознака још није потврђено: $count',
      one: '1 аутоматска ознака још није потврђена',
    );
    return '$_temp0';
  }

  @override
  String get evidenceVoiceReady => 'Гласовни узорак је спреман';

  @override
  String get evidenceNoVoice => 'Још нема гласовног узорка';

  @override
  String get evidenceNotHeard => 'Још није чут у разговору';

  @override
  String get evidenceNothing => 'Ову особу још нисте означили ни потврдили';

  @override
  String get effectCountsALot => 'Много помаже';

  @override
  String get effectCounts => 'Помаже';

  @override
  String get effectCountsALittle => 'Мало помаже';

  @override
  String get effectBarelyCounts => 'Једва помаже';

  @override
  String get effectCountsAgainst => 'Штети';

  @override
  String get effectNeeded => 'Потребно за ниво Потврђено';

  @override
  String get confidenceToReachConfirmed => 'За ниво Потврђено';

  @override
  String confidenceNextVoice(String name) {
    return 'Omi треба и гласовни узорак особе $name. Означите је уз укључено Запамти гласове.';
  }

  @override
  String confidenceIsConfirmed(String name) {
    return '$name: Потврђено. Не треба вам ништа друго.';
  }

  @override
  String get confidenceFootnote =>
      'Ваше ознаке и потврде највише значе. Аутоматске ознаке значе мало док их не потврдите.';

  @override
  String get personWhyConfidence => 'Зашто?';

  @override
  String pinPersonTitle(String name) {
    return 'Закачи особу $name';
  }

  @override
  String get pinAction => 'Закачи';

  @override
  String get unpinAction => 'Откачи';

  @override
  String personPinnedToast(String name) {
    return 'Особа $name је закачена';
  }

  @override
  String personUnpinnedToast(String name) {
    return 'Особа $name је откачена';
  }

  @override
  String whyConfidenceMenu(String level) {
    return 'Зашто: $level?';
  }

  @override
  String deletePersonNamedTitle(String name) {
    return 'Обрисати особу $name?';
  }

  @override
  String deletePinnedPersonMessage(String name) {
    return 'Особа $name је закачена. Њени гласовни узорци се уклањају, Omi је више не препознаје, а прошли транскрипти је приказују као неименованог говорника. Ово се не може опозвати.';
  }

  @override
  String deleteNamedPerson(String name) {
    return 'Обриши особу $name';
  }

  @override
  String cleanUpUnsureCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Особа у које Omi није сигуран: $count',
      one: '1 особа у коју Omi није сигуран',
    );
    return '$_temp0';
  }

  @override
  String get cleanUpBannerBody => 'Углавном погрешно чута имена. Прегледајте их и уклоните она која нису стварна.';

  @override
  String get reviewAction => 'Прегледај';

  @override
  String get cleanUpTitle => 'Почисти';

  @override
  String cleanUpLead(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          'Omi није сигуран у ове особе ($count). Углавном су то погрешно чута имена из транскрипата. Скините ознаку са свих које желите да задржите.',
      one: 'Omi није сигуран у ову особу. Скините ознаку ако желите да је задржите.',
    );
    return '$_temp0';
  }

  @override
  String get cleanUpPinnedNote => 'Закачене особе се никад не укључују у чишћење.';

  @override
  String deletePeopleCountAction(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Обриши особе: $count',
      one: 'Обриши 1 особу',
    );
    return '$_temp0';
  }

  @override
  String peopleDeletedToast(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Обрисаних особа: $count',
      one: '1 особа обрисана',
    );
    return '$_temp0';
  }

  @override
  String get cleanUpNothingTitle => 'Нема шта да се почисти';

  @override
  String get cleanUpNothingMessage => 'Omi тренутно није несигуран ни у кога.';

  @override
  String get selectAllSkipsPinned =>
      'Избор свих прескаче закачене особе. Бришите их једну по једну са њихове странице.';

  @override
  String get pinnedNotSelectable => 'Закачено, не може се изабрати';

  @override
  String get ignoredVoicesTitle => 'Игнорисани гласови';

  @override
  String get ignoredVoicesSubtitle => 'ТВ, подкасти и други гласови које сте означили као Није особа';

  @override
  String get ignoredVoicesEmpty => 'Нема игнорисаних гласова';

  @override
  String get restoreAction => 'Врати';

  @override
  String get voiceRestoredToast => 'Omi вас можда поново пита за овај глас';

  @override
  String get speakerTagPromptSomeoneElse => 'Неко други…';

  @override
  String get speakerTagPromptNotAPerson => 'Није особа';

  @override
  String get speakerTagPromptNotSureAction => 'Нисам сигуран';

  @override
  String get speakerTagPromptThatsMeAction => 'Ја сам';

  @override
  String get speakerTagPromptClosestVoices => 'Најближи гласови';

  @override
  String get speakerTagPromptRecentPeople => 'Људи са којима сте недавно разговарали';

  @override
  String get voiceMatchClose => 'Блиско подударање';

  @override
  String get voiceMatchPossible => 'Могуће подударање';

  @override
  String get voiceMatchWeak => 'Слабо подударање';

  @override
  String voiceMatchMeterLabel(String level) {
    return 'Подударање гласа: $level';
  }

  @override
  String get speakerTagPromptHintIdentify => 'Ваш одговор помаже Omi да следећи пут препозна овај глас.';

  @override
  String get speakerTagPromptHintOwner => 'Ваш одговор означава само пуштени исечак.';

  @override
  String speakerTagPromptSavedAs(String name) {
    return 'Сачувано као $name';
  }

  @override
  String get speakerTagPromptSavedAsYou => 'Сачувано као ви';

  @override
  String get speakerTagPromptIgnoredNote => 'Omi вас више неће питати за овај глас';

  @override
  String speakerTagPromptLabeledToast(String name) {
    return 'Означено као $name';
  }

  @override
  String get speakerTagPromptLabeledYouToast => 'Означено као ви';

  @override
  String get speakerTagPromptNotAPersonToast => 'Означено као није особа';

  @override
  String get speakerTagPromptRejectedToast => 'Ознака уклоњена';

  @override
  String get whoIsItTitle => 'Ко је ово?';

  @override
  String get newPersonEllipsis => 'Нова особа…';

  @override
  String addNamedPersonAction(String name) {
    return 'Додај „$name“';
  }

  @override
  String get everyoneHeader => 'Сви';

  @override
  String speakerSuggestionChip(String name) {
    return '$name?';
  }

  @override
  String get speakerSuggestionAppliesToSpeaker => 'Важи за сваку реплику овог говорника';

  @override
  String get collapseAction => 'Скупи';

  @override
  String get speakerTagPromptNotMeAction => 'Нисам ја';

  @override
  String confidenceNextLabels(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Означите их у још $count разговора.',
      one: 'Означите их у још 1 разговору.',
    );
    return '$_temp0';
  }

  @override
  String siriShortcutsSetupHint(String askPhrase, String questionPhrase) {
    return 'Укључите Omi у Пречицама → Siri. Реците „$askPhrase“ или „$questionPhrase“, а затим поставите своје питање.';
  }

  @override
  String siriShortcutsSearchHint(String searchPhrase) {
    return ' Можете рећи и „$searchPhrase for what I did today“.';
  }

  @override
  String get updateOmi => 'Ажурирај Omi';

  @override
  String updateVersionReady(String version) {
    return 'Верзија $version је спремна';
  }

  @override
  String updateReadyToast(String version) {
    return 'Omi $version је спреман';
  }

  @override
  String get updateAvailableTitle => 'Доступно је ажурирање';

  @override
  String get updateAvailableMessage => 'Нова верзија Omi-ја је спремна, са исправкама и побољшањима.';

  @override
  String get updateRequiredTitle => 'Потребно је ажурирање';

  @override
  String get updateRequiredMessage =>
      'Ова верзија Omi-ја више није подржана. Ажурирајте да бисте наставили снимање и синхронизацију.';

  @override
  String get exportingAllData =>
      'Извоз ваших података… Држите Omi отвореним; велики налози могу потрајати неколико минута.';

  @override
  String transcriptSpeakerCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Govornika: $count',
      one: '1 govornik',
    );
    return '$_temp0';
  }

  @override
  String get autoRemoveSyncedCopiesTitle => 'Аутоматски уклони синхронизоване копије';

  @override
  String autoRemoveSyncedCopiesDays(int days) {
    return 'Синхронизоване копије се бришу после $days дана';
  }

  @override
  String autoRemoveSyncedCopiesDescription(int days) {
    return 'Брише локалне копије $days дана после синхронизације. Облачне копије се задржавају.';
  }

  @override
  String speakerLabelLinesLabeled(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Означено редова: $count',
      one: 'Означен 1 ред',
    );
    return '$_temp0';
  }

  @override
  String speakerLabelVoiceStatus(String state) {
    String _temp0 = intl.Intl.selectLogic(
      state,
      {
        'learned': 'Глас је научен',
        'pending': 'Учење гласа…',
        'disabled': 'Чување гласа је искључено',
        'other': 'Глас још није научен',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerLabelVoiceDetail(String state, String name) {
    String _temp0 = intl.Intl.selectLogic(
      state,
      {
        'learned': 'Omi ће препознати особу $name следећи пут.',
        'pending': 'Ово траје неколико секунди.',
        'disabled': 'Укључите чување гласова у подешавањима да би Omi могао да препозна особу $name.',
        'other': 'Omi треба више јасног говора особе $name и наставиће да покушава.',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerLabelEarlierMatches(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Пронађен у ранијим разговорима: $count',
      one: 'Пронађен у 1 ранијем разговору',
    );
    return '$_temp0';
  }

  @override
  String speakerLabelText(String part, String name) {
    String _temp0 = intl.Intl.selectLogic(
      part,
      {
        'likely': 'Вероватно',
        'soundsLike': 'Звучи као $name',
        'notPerson': 'Није $name',
        'alsoTitle': 'Да ли је ово такође $name?',
        'alsoBody': 'Omi је пронашао исти глас у ранијим разговорима.',
        'confirmed': 'Потврдили сте ову ознаку',
        'other': 'Прегледај',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerLabelTalkTime(String duration) {
    return '$duration овог гласа';
  }

  @override
  String get findDeviceNoneTitle => 'Нисмо могли да пронађемо ваш Omi';

  @override
  String get findDeviceNoneMessage => 'Uključite ga i držite blizu telefona.';

  @override
  String get startupFailedDetails => 'Детаљи';

  @override
  String get couldNotLoadApiKeys => 'Учитавање API кључева није успело.';

  @override
  String get speakerTagPromptNoAction => 'Не…';

  @override
  String get diagnosticsRightNow => 'Тренутно';

  @override
  String get diagnosticsLast7Days => 'Последњих 7 дана';

  @override
  String get diagnosticsConnectedFor => 'Повезано';

  @override
  String get diagnosticsVerdictReconnects => 'Само се поново повезује';

  @override
  String diagnosticsVerdictReconnectsDetail(String duration) {
    return 'Кратки прекиди, сваки пут се врати за отприлике $duration';
  }

  @override
  String get diagnosticsVerdictNoDrops => 'Без прекида ове недеље';

  @override
  String get diagnosticsVerdictTrouble => 'Проблеми са повезивањем';

  @override
  String diagnosticsVerdictTroubleDetail(int count) {
    return 'Неуспеле везе у последња 24 сата: $count';
  }

  @override
  String get diagnosticsDrops => 'Прекиди';

  @override
  String diagnosticsDropsPerHour(int count) {
    return 'отприлике $count на сат';
  }

  @override
  String get diagnosticsLongestGap => 'Најдужи прекид';

  @override
  String diagnosticsSincePairingSummary(int drops, int failed) {
    return 'Од упаривања: $drops поновних повезивања, $failed неуспешних повезивања.';
  }

  @override
  String diagnosticsLastDuration(String duration) {
    return 'Последњих $duration';
  }

  @override
  String get chatReplyOffline => 'Није могуће повезивање. Проверите везу и покушајте поново.';

  @override
  String get chatReplyServerError => 'Нешто је пошло по злу са наше стране. Покушајте поново.';

  @override
  String get chatReplyTimeout => 'Одговор је предуго трајао. Покушајте поново.';

  @override
  String get chatReplyNotSignedIn => 'Нисте пријављени. Пријавите се и покушајте поново.';

  @override
  String get chatAppsLoadFailed => 'Није могуће учитати апликације за ћаскање. Покушајте поново.';

  @override
  String get assistantVoiceSettingsTitle => 'Глас';

  @override
  String get assistantVoice => 'Глас асистента';

  @override
  String get voiceSharedAcrossDevices => 'Ваш избор гласа дели се између мобилне и десктоп апликације.';

  @override
  String get readChatRepliesAloud => 'Читај одговоре из ћаскања наглас';

  @override
  String get readChatRepliesAloudDescription => 'Говори само када то дозволи \"Гласовни одговор\".';

  @override
  String get voicePreviewSample => 'Ћао, ја сам Omi. Ово је мој глас.';

  @override
  String get peopleStatsIncomplete => 'Бројеви можда нису потпуни.';

  @override
  String get previousDay => 'Претходни дан';

  @override
  String get nextDay => 'Следећи дан';

  @override
  String noTasksOnDate(Object date) {
    return 'Нема задатака за $date';
  }

  @override
  String get reprocessingConversationProgress => 'Поновна обрада разговора…';

  @override
  String get conversationReprocessed => 'Разговор је ажуриран';

  @override
  String get loadingTranscript => 'Учитавање транскрипта…';

  @override
  String get transcriptLoadFailed => 'Учитавање транскрипта није успело.';

  @override
  String get processingConversationProgress => 'Обрада разговора…';

  @override
  String get conversationProcessingFailedMessage => 'Овај разговор није могао да се обради.';

  @override
  String get waitForReprocessing => 'Сачекајте да се поновна обрада заврши.';

  @override
  String get unnamedSpeakerLabel => 'Говорник';

  @override
  String get unresolvedSpeakersNotice => 'Ознаке говорника можда се не поклапају између снимака у овом разговору.';

  @override
  String get unresolvedSpeakersTitle => 'О ознакама говорника';

  @override
  String get unresolvedSpeakersMessage =>
      'Omi није могао да разликује остале гласове кроз снимке. Додирните ознаку говорника да именујете ко говори.';

  @override
  String get nameSpeakerTitle => 'Именуј говорника';

  @override
  String get playbackPreparingAudio => 'Priprema zvuka…';

  @override
  String get playbackBackToCurrent => 'Nazad na trenutno';

  @override
  String get playbackAudioUnavailable => 'Zvuk nije dostupan';

  @override
  String get playbackAudioLoadFailed => 'Zvuk nije moguće učitati';

  @override
  String get playbackAudioNetworkFailed => 'Proverite vezu';

  @override
  String get dismiss => 'Сакриј';

  @override
  String get showOnLockScreen => 'Прикажи на закључаном екрану';

  @override
  String get accountDeletionInProgressSignInAgain =>
      'Овај налог се брише. Пријавите се другим налогом или сачекајте неколико минута и покушајте поново.';

  @override
  String get onboardingSetupTitle => 'Подешавамо ваш Omi';

  @override
  String get onboardingSetupSubtitle => 'Дајте Omi-ју тренутак да се прилагоди';

  @override
  String get onboardingSetupStepWorkspace => 'Припремамо ваш радни простор';

  @override
  String get onboardingSetupStepLanguage => 'Прилагођавамо транскрипцију вашем језику';

  @override
  String get onboardingSetupStepMemory => 'Подешавамо вашу меморију';

  @override
  String get onboardingSetupStepDevices => 'Повезујемо ваше уређаје';

  @override
  String get onboardingSetupStepPersonalize => 'Персонализујемо ваше искуство';

  @override
  String get onboardingRatingPromptTitle => 'Да ли уживате у Omi?';

  @override
  String get onboardingRatingPromptYes => 'Да';

  @override
  String get onboardingRatingPromptNo => 'Не';

  @override
  String get partialRecording => 'Делимичан снимак';

  @override
  String get importTranscriptFiles => 'Датотеке транскрипата';

  @override
  String get importTranscriptFilesDescription => 'Изаберите SRT, VTT или TXT транскрипте или ZIP са њима';

  @override
  String get importTooManyAttempts => 'Тренутно има превише увоза. Покушајте поново касније.';

  @override
  String get importFileTooLarge => 'Ова датотека је превелика за увоз.';

  @override
  String get importUnsupportedFileType => 'Ова врста датотеке не може да се увезе.';

  @override
  String get reviewTitle => 'Преглед';

  @override
  String get reviewEntryTitle => 'Питања за вас';

  @override
  String reviewRemaining(int count) {
    return 'Преостало: $count';
  }

  @override
  String get reviewQuestionSpeaker => 'Ко је ово рекао?';

  @override
  String reviewQuestionSamePerson(String name) {
    return 'Иста особа као „$name“?';
  }

  @override
  String get reviewSpellingContext => 'Контекст разговора';

  @override
  String get reviewQuestionSpelling => 'Како се ово пише?';

  @override
  String get reviewPlayClip => 'Пусти исечак';

  @override
  String get reviewStopClip => 'Заустави исечак';

  @override
  String get reviewOpenDetailsHint => 'Отвара детаље';

  @override
  String get reviewAnswerMe => 'Ја';

  @override
  String get reviewAnswerOther => 'Остало';

  @override
  String get reviewAddTask => 'Додај задатак';

  @override
  String get reviewAnswerFailed => 'Одговор није могао да се сачува. Покушајте поново.';

  @override
  String reviewAnswersConversations(int count) {
    return 'Овај одговор означава разговоре: $count';
  }

  @override
  String get reviewUnknownSpeaker => 'Непознат говорник';

  @override
  String get reviewNewPersonName => 'Њихово име';

  @override
  String get reviewSomeoneElse => 'Неко други…';

  @override
  String get reviewConfirm => 'Потврди';

  @override
  String reviewConfirmPerson(String name) {
    return 'Потврди $name';
  }

  @override
  String get reviewNotSure => 'Нисам сигуран';

  @override
  String get reviewOpenConversation => 'Разговор';

  @override
  String get reviewTaskField => 'Задатак';

  @override
  String get reviewDue => 'Рок';

  @override
  String get reviewNoDate => 'Нема';

  @override
  String get reviewProject => 'Пројекат';

  @override
  String get reviewReasonAlreadyDone => 'Већ урађено';

  @override
  String get reviewReasonNotMine => 'Није моје';

  @override
  String get reviewReasonNotUseful => 'Није корисно';

  @override
  String get reviewYesMerge => 'Да, споји';

  @override
  String reviewConversationCount(int count) {
    return 'Разговори: $count';
  }

  @override
  String get reviewSpellingCustom => 'Унесите';

  @override
  String get reviewLoadFailed => 'Ваша питања нису могла да се учитају.';

  @override
  String get reviewCaughtUpTitle => 'Нема на шта да одговорите';

  @override
  String get reviewCaughtUpBody => 'Omi ће овде питати само када вас буде требало.';

  @override
  String get reviewRecentChanges => 'Скорашње измене';

  @override
  String get reviewChangeAfter => 'После';

  @override
  String get reviewChangeBefore => 'Пре';

  @override
  String get reviewChangeRemoved => 'Уклоњено са активне листе';

  @override
  String get reviewChangesIntro => 'Шта је Omi сам променио у последњих 30 дана. Поништите све што изгледа погрешно.';

  @override
  String get reviewChangeUndone => 'Поништено. Omi ово неће поновити сам.';

  @override
  String get reviewChangeFailed => 'Ова измена није могла да се ажурира. Покушајте поново.';

  @override
  String get reviewChangesLoadFailed => 'Скорашње измене нису могле да се учитају.';

  @override
  String get reviewNoChangesTitle => 'Још нема измена';

  @override
  String get reviewNoChangesBody => 'Када Omi среди ваше белешке, измене ће се појавити овде.';

  @override
  String get reviewChangesSectionTerms => 'Имена и појмови';

  @override
  String get reviewChangesSectionTitles => 'Наслови и сажеци';

  @override
  String get reviewChangesSectionOther => 'Друге промене';

  @override
  String get reviewChangeUndoAll => 'Поништи све';

  @override
  String get reviewChangeViewConversation => 'Прикажи разговор';

  @override
  String reviewChangesUndoPartial(int failed, int total) {
    return 'Није успело поништавање $failed од $total. Покушајте поново.';
  }

  @override
  String get reviewShowMore => 'Прикажи више';

  @override
  String get entityKeptCurrent => 'Omi одржава ажурним';

  @override
  String get entityNotRight => 'Није тачно?';

  @override
  String get entityCorrectionTitle => 'Шта није тачно?';

  @override
  String get entityCorrectionHint => 'Реците Omi-ју шта да исправи';

  @override
  String get entityCorrectionSaved => 'Хвала. Omi ће то исправити.';

  @override
  String get entityCorrectionFailed => 'Исправка није могла да се пошаље. Покушајте поново.';

  @override
  String get entityLoadFailed => 'Ова страница није могла да се учита.';

  @override
  String get entityProject => 'Пројекат';

  @override
  String get entityProjects => 'Пројекти';

  @override
  String get entityDecisions => 'Одлуке';

  @override
  String get entityOpenTasks => 'Отворени задаци';

  @override
  String get entityOpenThreads => 'Отворене теме';

  @override
  String entityWaitingOn(String name) {
    return 'Чека се $name';
  }

  @override
  String entityDue(String date) {
    return 'Рок: $date';
  }

  @override
  String get entityWhatOmiKnows => 'Шта Omi зна';

  @override
  String get entityRecentConversations => 'Скорашњи разговори';

  @override
  String get tasksNoProject => 'Без пројекта';

  @override
  String get tasksGroupByProject => 'Групиши по пројекту';

  @override
  String get tasksGroupByDate => 'Групиши по датуму';

  @override
  String get dreamReportTitle => 'Dream извештај';

  @override
  String get dreamReportLiveBanner => 'Dream сам примењује ове промене. Сваку можете поништити у Недавним променама.';

  @override
  String get dreamReportRunNow => 'Покрени сада';

  @override
  String get dreamReportRunLimit => 'Данас нема више ручних покретања';

  @override
  String get dreamReportRunInProgress => 'Пролаз је већ у току. Покушајте поново за минут.';

  @override
  String get dreamReportRunFailed => 'Dream није могуће покренути. Покушајте поново.';

  @override
  String get dreamReportIdle => 'Засад нема ничег новог за преглед.';

  @override
  String get dreamReportLoadFailed => 'Dream извештај није могуће учитати.';

  @override
  String get dreamReportEmptyTitle => 'Још нема проласка';

  @override
  String get dreamReportEmptyBody =>
      'Dream извршава пролаз у позадини када се накупи довољно нових активности, или кад год додирнете Покрени сада.';

  @override
  String get dreamReportScheduled => 'Заказано';

  @override
  String get dreamReportManual => 'Ручно';

  @override
  String dreamReportFailed(String error) {
    return 'Није успело ($error)';
  }

  @override
  String get dreamReportTimedOut => 'Заустављено на временском ограничењу';

  @override
  String get dreamReportNothingFound => 'Нема шта да се исправи';

  @override
  String get dreamReportWouldFix => 'Исправио би';

  @override
  String get dreamReportFixed => 'Исправљено';

  @override
  String get dreamReportWouldAsk => 'Питао би вас';

  @override
  String get dreamReportWouldSuggestTasks => 'Предложио би задатке';

  @override
  String get dreamReportLearnedWords => 'Научене речи';

  @override
  String get dreamReportDeletedItem => 'Избрисана ставка';

  @override
  String dreamReportRunsLeft(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Данас је остало $count ручних покретања',
      one: 'Данас је остало 1 ручно покретање',
    );
    return '$_temp0';
  }

  @override
  String dreamReportFound(int fixes, int asks) {
    String _temp0 = intl.Intl.pluralLogic(
      fixes,
      locale: localeName,
      other: '$fixes исправки',
      one: '1 исправка',
    );
    String _temp1 = intl.Intl.pluralLogic(
      asks,
      locale: localeName,
      other: '$asks предлога',
      one: '1 предлог',
    );
    return '$_temp0 · $_temp1';
  }

  @override
  String get speakerTagPromptExcerptSaved => 'Одговор је сачуван за овај исечак.';

  @override
  String get pinPersonDescription =>
      'Закачени људи остају на врху вашег списка „Људи“ и не уклања их функција „Почисти“.';

  @override
  String get chatAppsProblemFailed => 'Нешто је пошло наопако. Покушајте поново.';

  @override
  String chatAppsIsConnected(String app) {
    return '$app је повезан';
  }

  @override
  String get chatAppsRefreshFailed => 'Освежавање није успело. Приказујемо последње познато стање.';

  @override
  String chatAppsReadOnlyBanner(String app) {
    return 'Само за читање. Одговорите Omi-ју у апликацији $app.';
  }

  @override
  String get chatAppsWaitlistConfirmed => 'Хвала. WhatsApp ће се појавити овде када буде спреман.';

  @override
  String get chatAppsUseTelegramForNow => 'За сада користи Telegram';

  @override
  String chatAppsCouldNotOpen(String app) {
    return 'Није могуће отворити $app. Проверите да ли је инсталиран и покушајте поново.';
  }

  @override
  String get chatAppsTryPromise => 'Шта сам јуче обећао Сави?';

  @override
  String get chatAppsDoesSave => 'Чува сећања и управља вашим задацима';

  @override
  String get chatAppsOnTheList => 'На листи';

  @override
  String get chatAppsNoChatsTitle => 'Још нема разговора';

  @override
  String chatAppsInChannel(String app) {
    return 'У апликацији $app';
  }

  @override
  String get chatAppsConnectTelegramMessage => 'Omi ће отворити Telegram са приватном везом која је само за вас.';

  @override
  String get chatAppsOpenMessages => 'Отвори Поруке';

  @override
  String chatAppsDisconnectTitle(String app) {
    return 'Прекинути везу са $app?';
  }

  @override
  String get chatAppsPrivateMemoriesSubtitle =>
      'Здравље, новац и све што сте означили као приватно остаје ван апликација за ћаскање.';

  @override
  String get chatAppsConnectIMessageMessage =>
      'Пошаљите Omi једну поруку са броја који желите да користите. Код у њој повезује тај број са вашим налогом.';

  @override
  String get chatAppsWhatsAppMessage => 'Радимо на томе да Omi стигне на WhatsApp. Појавиће се овде када буде спреман.';

  @override
  String chatAppsNoChatsMessage(String app) {
    return 'Разговори које водите са Omi у апликацији $app појављују се овде.';
  }

  @override
  String get chatAppsViewChats => 'Прикажи разговоре';

  @override
  String chatAppsDisconnectMessage(String app) {
    return 'Omi ће престати да одговара у апликацији $app и обрисаће историју разговора коју чува за њу. Поруке које су већ у апликацији $app остају тамо.';
  }

  @override
  String chatAppsReadOnlyFooter(String app) {
    return 'Ови разговори су овде само за читање. Одговорите у апликацији $app.';
  }

  @override
  String get chatAppsAddToContacts => 'Додај Omi у контакте';

  @override
  String get chatAppsProPerkContext => 'Omi памти контекст у свакој апликацији';

  @override
  String get chatAppsWhatsAppMeantime => 'Telegram и iMessage већ раде, са истим сећањима и задацима.';

  @override
  String get chatAppsComingLater => 'Стиже касније';

  @override
  String get chatAppsProblemRateLimited => 'Превише покушаја. Сачекајте минут и покушајте поново.';

  @override
  String get chatAppsMessage => 'Порука';

  @override
  String chatAppsOpenApp(String app) {
    return 'Отвори $app';
  }

  @override
  String get chatAppsTelegramSubtitle => 'Подесите са два додира';

  @override
  String get chatAppsLoadFailedTitle => 'Није могуће учитати апликације за ћаскање';

  @override
  String get chatAppsInsights => 'Увиди од Omi-ја';

  @override
  String chatAppsShowInAppOff(String app) {
    return 'Искључено: виде се само у апликацији $app.';
  }

  @override
  String get chatAppsProPerkText => 'Пишите Omi из Telegram-а и iMessage-а';

  @override
  String get chatAppsVoiceNotesSubtitle => 'Пошаљите гласовну белешку и Omi ће одговорити.';

  @override
  String get chatAppsPartOfPro => 'Апликације за ћаскање су део плана Omi Pro';

  @override
  String get chatAppsMessagesApp => 'Поруке';

  @override
  String get chatAppsTelegramOtherDevice => 'Telegram на другом уређају?';

  @override
  String get chatAppsHeroMessage =>
      'Питајте о свом дану, чувајте сећања и управљајте задацима из Telegram-а или iMessage-а. Ваши разговори остају у апликацији коју користите, а Omi памти о чему сте причали свуда.';

  @override
  String get chatAppsTryRemind => 'Подсети ме да у недељу назовем маму';

  @override
  String get chatAppsChannelsTitle => 'Апликације за ћаскање';

  @override
  String get chatAppsDoesAnswer => 'Одговара на питања о вашим разговорима и сећањима';

  @override
  String chatAppsChannelChats(String app) {
    return 'Разговори у апликацији $app';
  }

  @override
  String get chatAppsIncludedWithPro => 'УКЉУЧЕНО У OMI PRO';

  @override
  String get chatAppsLink => 'Веза';

  @override
  String get chatAppsNeverMessagesOthers => 'Никада не пише другима уместо вас';

  @override
  String get chatAppsNotConnectedTitle => 'Није повезано';

  @override
  String get chatAppsTelegramPrivacyNote =>
      'Ваше разговоре са Omi чува и Telegram. Omi одговара само вама, никада другима, а везу можете прекинути кад год желите.';

  @override
  String get chatAppsProblemOffline => 'Нисте на мрежи. Проверите везу и покушајте поново.';

  @override
  String get chatAppsIMessageSubtitle => 'Пишите Omi са свог броја телефона';

  @override
  String get chatAppsPrivateMemories => 'Задржи приватна сећања у апликацији';

  @override
  String get chatAppsConnectTelegramTitle => 'Повежи Telegram';

  @override
  String get chatAppsInsightsSubtitle => 'Дозволите да вам Omi овде пошаље резиме или увид.';

  @override
  String get chatAppsTelegramWaiting => 'Чекамо да у Telegram-у додирнете Покрени…';

  @override
  String get chatAppsEntrySubtitle => 'Разговарајте са Omi у апликацијама које већ користите сваког дана.';

  @override
  String chatAppsConnectedAs(String handle) {
    return 'Повезано као $handle';
  }

  @override
  String get chatAppsProPerkSave => 'Чувајте сећања и управљајте задацима директно из ћаскања';

  @override
  String get chatAppsConnectIMessageTitle => 'Пошаљите поруку Omi да се повежете';

  @override
  String get chatAppsWaitingMessage => 'Пошаљите поруку у апликацији Поруке. Овај екран се ажурира чим је Omi прими.';

  @override
  String get chatAppsShowInApp => 'Прикажи ове разговоре у апликацији Omi';

  @override
  String get chatAppsCodeExpiredMessage => 'Затражите нови код и пошаљите га из апликације Поруке.';

  @override
  String get chatAppsNoMessages => 'Нема порука';

  @override
  String get chatAppsHeroTitle => 'Ћаскајте са Omi тамо где већ ћаскате';

  @override
  String get chatAppsEntryRowSubtitle => 'Telegram, iMessage и још';

  @override
  String chatAppsCodeExpiresIn(String time) {
    return 'Код истиче за $time';
  }

  @override
  String get chatAppsNotConnectedMessage => 'Веза са овом апликацијом за ћаскање је прекинута.';

  @override
  String get chatAppsRepliesOnlyNote => 'Omi одговара само вама. Никада не пише први.';

  @override
  String chatAppsDisconnectFooter(String app) {
    return 'Прекидом везе брише се историја коју Omi чува за $app.';
  }

  @override
  String chatAppsReplyThereAnytime(String app) {
    return 'Пишите Omi у апликацији $app било када.';
  }

  @override
  String get chatAppsTryAsking => 'Покушајте да питате';

  @override
  String get chatAppsTelegramStepReturn => 'Вратите се овде. Потврдићемо да је успело.';

  @override
  String get chatAppsDoesFiles => 'Шаље и прима фајлове, фотографије и гласовне белешке';

  @override
  String get chatAppsTryWeek => 'Резимирај ми недељу у три реда';

  @override
  String chatAppsChannelFooter(String app) {
    return 'Ваши разговори у апликацији $app остају у апликацији $app. Omi и даље зна о чему сте причали у апликацији и у другим апликацијама за ћаскање.';
  }

  @override
  String get chatAppsWhatsAppTitle => 'WhatsApp стиже';

  @override
  String get chatAppsCodeExpiredTitle => 'Овај код је истекао';

  @override
  String get chatAppsProblemUnavailable => 'Апликације за ћаскање још нису доступне за ваш налог.';

  @override
  String get chatAppsWhatOmiDoes => 'Шта Omi ради у апликацијама за ћаскање';

  @override
  String get chatAppsVoiceNotes => 'Гласовне белешке';

  @override
  String get chatAppsNotAvailableYet => 'Још није доступно';

  @override
  String get chatAppsOpenMessagesAgain => 'Поново отвори Поруке';

  @override
  String chatAppsConnectedOn(String date) {
    return 'Повезано $date';
  }

  @override
  String get chatAppsWaitingTitle => 'Чекамо вашу поруку';

  @override
  String get chatAppsEntryTitle => 'Ћаскајте са Omi';

  @override
  String get chatAppsTelegramStepOpen => 'Испод додирните Отвори Telegram';

  @override
  String get chatAppsShowInAppOn => 'Укључено: појављују се у апликацији Omi као разговори само за читање.';

  @override
  String chatAppsDisconnectChannel(String app) {
    return 'Прекини везу са $app';
  }

  @override
  String get chatAppsTelegramStepStart => 'У ћаскању са Omi додирните Покрени';

  @override
  String get chatAppsLocked => 'Потребан је Omi Pro';

  @override
  String chatAppsIMessageBody(String code) {
    return 'Здраво Omi, код за повезивање $code';
  }

  @override
  String chatAppsChatIn(String app) {
    return 'Ћаскање у апликацији $app';
  }

  @override
  String get chatAppsContactsApp => 'Контакти';

  @override
  String get chatAppsCodeNote => 'Код важи једном и истиче за 10 минута.';

  @override
  String get chatAppsMoreComing => 'Стижу и друге апликације.';

  @override
  String get chatAppsInTheMeantime => 'У међувремену';

  @override
  String get chatAppsGetNewCode => 'Затражи нови код';

  @override
  String get chatAppsNotifyMe => 'Обавести ме';

  @override
  String get chatAppsPrefilled => 'Унапред попуњено';

  @override
  String chatAppsTextThisTo(String address) {
    return 'Није се отворило? Пошаљите ово на $address';
  }

  @override
  String get chatAppsLinkExpired => 'Та веза је истекла. Додирните Отвори Telegram за нову.';

  @override
  String chatAppsIMessageTo(String address) {
    return 'За: Omi · $address';
  }

  @override
  String get chatAppsOmiPro => 'OMI PRO';

  @override
  String reviewProposalCloseTask(String task) {
    return 'Označiti „$task“ kao završeno?';
  }

  @override
  String reviewProposalRetireTask(String task) {
    return 'Ukloniti zadatak „$task“?';
  }

  @override
  String reviewProposalMergePeople(String name, String other) {
    return 'Da li je „$name“ ista osoba kao „$other“?';
  }

  @override
  String get reviewProposalMergeMemories => 'Spojiti dve duplirane uspomene?';

  @override
  String get reviewProposalMemory => 'Ažurirati ovu uspomenu?';

  @override
  String reviewProposalEntitySummary(String name) {
    return 'Ažurirati rezime za „$name“?';
  }

  @override
  String get reviewProposalGeneric => 'Primeniti ovu predloženu ispravku?';

  @override
  String get reviewProposalApply => 'Primeni';

  @override
  String get reviewProposalSuggested => 'Predloženo';

  @override
  String get reviewQuestionOutOfDate => 'Ово питање је застарело, па ништа није промењено.';

  @override
  String get reviewProposalConflict => 'Ovo se promenilo otkako je Dream to predložio, pa ništa nije primenjeno.';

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
  String get paywallRecommended => 'Препоручено';

  @override
  String get paywallNoPlans => 'Plans aren\'t available right now. Try again in a minute.';

  @override
  String get paywallOtherPlans => 'Погледајте све планове';

  @override
  String get paywallComparePlans => 'Погледај планове';

  @override
  String get paywallYourPlan => 'Ваш план';

  @override
  String get paywallNotNow => 'Не сада';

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
  String get firstCaptureConnectTitle => 'Povežite svoj Omi';

  @override
  String get firstCaptureConnectDescription => 'Uparite svoj Omi i snimajte razgovore slobodnih ruku, ceo dan.';

  @override
  String get firstCaptureConnect => 'Poveži moj Omi';

  @override
  String get firstCaptureNoDevice => 'Još nemam Omi';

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
      'Проверите да ли је ваш Omi напуњен и да ли му је лампица црвена. Држите га близу телефона и покушајте поново.';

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
  String get paywallOutlineHeadline => 'Никада више не пропустите ни реч.';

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
    return '$days дана бесплатно, затим $price$_temp0';
  }

  @override
  String get paywallTrialBrand => 'Omi Pro';

  @override
  String get paywallPhoneCallsHeadline => 'Snimajte svoje telefonske pozive uz Omi';

  @override
  String get paywallTrialHeadline => 'Evo kako funkcioniše vaša besplatna proba.';

  @override
  String get paywallTrialSlideSummariesTitle => 'Unlimited rezimea, uvek otvorena uz Pro';

  @override
  String get paywallTrialSlideSummariesBody =>
      'Svaki razgovor postaje jasan rezime sa sledećim koracima, tako da ništa ne promakne.';

  @override
  String get paywallTrialSlideTranscriptionTitle => 'Vrhunska transkripcija';

  @override
  String get paywallTrialChipDetails => 'Hvata više detalja';

  @override
  String get paywallTrialChipSpeakers => 'Razlikuje govornike';

  @override
  String get paywallTrialChipNoise => 'Radi u bučnim prostorijama';

  @override
  String get paywallTrialChipAccents => 'Prepoznaje akcente';

  @override
  String get paywallTrialChipJargon => 'Poznaje vaš žargon i imena';

  @override
  String get paywallTrialSlideSpeakersTitle => 'Imena govornika, automatski detektovana';

  @override
  String get paywallTrialSlideAskTitle => '1.000 pitanja mesečno, kroz sve razgovore';

  @override
  String get paywallTrialBubbleFollowUp => 'Sastavite prateći imejl sa ovog sastanka.';

  @override
  String get paywallTrialBubbleConflicts => 'Ima li neslaganja sa onim što je Džon rekao u utorak?';

  @override
  String get paywallTrialBubbleBlockers => 'Pronađite sve što bi nas moglo usporiti.';

  @override
  String get paywallTrialSlideAppsTitle => 'Radi sa vašim omiljenim aplikacijama';

  @override
  String get paywallTrialTodayTitle => 'Danas';

  @override
  String get paywallTrialTodayBody => 'Sve u Pro je otključano.';

  @override
  String paywallTrialFreeDaysTitle(int days) {
    return '+ $days dana besplatno';
  }

  @override
  String paywallTrialFreeDaysBody(int days) {
    return '$days dana Omi Pro, na naš račun.';
  }

  @override
  String paywallTrialInDaysTitle(int days) {
    return 'Za $days dana';
  }

  @override
  String get paywallTrialEndsBody => 'Proba se završava. Biće vam naplaćeno osim ako ne otkažete.';

  @override
  String get paywallTrialFeatureModels => 'Najnoviji AI modeli';

  @override
  String get paywallTrialProofLabel => 'Šta ljudi kažu';

  @override
  String get paywallTrialFeatureAsk => '1.000 pitanja za Omi mesečno';

  @override
  String get paywallTrialBilledMonthly => 'Naplaćuje se mesečno';

  @override
  String get paywallTrialBilledYearly => 'Naplaćuje se godišnje';

  @override
  String paywallTrialCta(String price) {
    return 'Započnite za $price';
  }

  @override
  String get paywallTrialCodeHint => 'Имате Omi Pro код? Унесите га на следећем екрану.';

  @override
  String get paywallTrialCancelNote => 'Otkažite bilo kada. Bez naknada, bez penala.';

  @override
  String get paywallMonthlyFallbackTitle => 'Још нисте спремни за целу годину?';

  @override
  String paywallMonthlyFallbackTrialBody(int days, String price) {
    return 'Почните са месечним планом. Истих $days дана бесплатно, затим $price месечно. Откажите било када.';
  }

  @override
  String get paywallMonthlyFallbackTrialCta => 'Испробајте месечни бесплатно';

  @override
  String paywallTrialStarted(int days) {
    return 'Vaša $days-dnevna besplatna proba Omi Pro je počela.';
  }

  @override
  String get paywallCancelAnytime => 'Откажите било када.';

  @override
  String get connectAnAgent => 'Повежите агента';

  @override
  String syncCardSyncingAmount(String amount) {
    return 'Синхронизација $amount звука';
  }

  @override
  String get syncCardSyncingTitle => 'Синхронизација снимака';

  @override
  String syncStepDownloadingAmount(String done, String total) {
    return 'Преузимање са уређаја Omi · $done од $total';
  }

  @override
  String syncStepUploadingAmount(String done, String total) {
    return 'Слање · $done од $total';
  }

  @override
  String syncCardReadyAmount(String amount) {
    return '$amount спремно за синхронизацију';
  }

  @override
  String get syncDetailsTitle => 'Детаљи синхронизације';

  @override
  String get syncDetailsRightNow => 'Тренутно';

  @override
  String get syncDetailsYourOmi => 'Ваш Omi';

  @override
  String get syncDetailsTransferSpeed => 'Брзина преноса';

  @override
  String get syncDetailsWaitingOnOmi => 'Чека на Omi';

  @override
  String get syncDetailsWaitingOnPhone => 'Чека на овом телефону';

  @override
  String get syncDetailsTranscribing => 'Транскрибовање';

  @override
  String get syncDetailsAudioFiles => 'Аудио датотеке';

  @override
  String get syncDetailsUploadedFilesAwaitingResults => 'Отпремљене датотеке које чекају резултате';

  @override
  String get syncDetailsCopy => 'Копирај детаље за подршку';

  @override
  String get chatAppsChannelPlanRequired => 'Доступно уз Omi Pro';

  @override
  String chatAppsAtCapacity(String app) {
    return '$app је попуњен';
  }

  @override
  String get chatAppsJoinWaitlist => 'Придружи се листи чекања';

  @override
  String get chatAppsOnWaitlist => 'На листи чекања сте';

  @override
  String get chatAppsWaitlistJoined => 'На листи чекања сте. Јавићемо вам када буде места.';

  @override
  String onboardingActCongratsTitle(String name) {
    return 'Све је спремно, $name';
  }

  @override
  String get onboardingActDemoSummary =>
      'Ручак са Сем, која се у јуну сели у Лисабон. Желите да пошаљете презентацију тиму до петка и купите млеко на путу кући.';

  @override
  String get onboardingActDemoTask1 => 'Послати презентацију тиму до петка';

  @override
  String get onboardingActDemoTask2 => 'Купити млеко на путу кући';

  @override
  String get onboardingActDemoTitle => 'Ручак са Сем';

  @override
  String get onboardingActDictateBody => 'Реците то на свој начин. Omi ће се побринути за остало.';

  @override
  String get onboardingActDictateBodyOmi => 'Само причајте. Ваш Omi слуша.';

  @override
  String get onboardingActDictateExample =>
      'Управо сам ручао са Сем, у јуну се сели у Лисабон! Подсети ме да пошаљем презентацију тиму до петка и да купим млеко на путу кући.';

  @override
  String get onboardingActDictateHint => 'Додирните квачицу када завршите';

  @override
  String get onboardingActDictateTitle => 'Испричајте Omi-ју свој дан';

  @override
  String get onboardingActIntro => 'Испробајмо Omi.';

  @override
  String get onboardingActJustNow => 'Управо сада';

  @override
  String get onboardingActMicAllow => 'Дозволи микрофон';

  @override
  String get onboardingActMicBody => 'Да вас Omi чује када му се обратите.';

  @override
  String get onboardingActMicFallbackBody => 'Omi још не шаље звук. За сада користите телефон.';

  @override
  String get onboardingActMicTitle => 'Omi-ју треба микрофон';

  @override
  String get onboardingActNoAudioOmi => 'Не чујемо Omi. Проверите да ли је укључен и близу.';

  @override
  String get onboardingActNoAudioPhone => 'Још вас не чујемо. Покушајте да говорите мало гласније.';

  @override
  String get onboardingActNotesLabel => 'Ваш дан, укратко';

  @override
  String get onboardingActPhoneMic => 'Микрофон телефона';

  @override
  String get onboardingActRateTitle => 'Да ли вам се Omi допада?';

  @override
  String get onboardingActRemembers => 'Omi памти уместо вас';

  @override
  String get onboardingActSavedToTasks => 'Сачувано у ваше задатке';

  @override
  String get onboardingActTasksLabel => 'Omi је ухватио ваше задатке';

  @override
  String get onboardingActWriting => 'Сажимамо…';

  @override
  String get onboardingActYourWords => 'Ево шта сте рекли';

  @override
  String get onboardingConnectOmi => 'Повежите Omi';

  @override
  String get onboardingConnectTapToConnect => 'Додирните свој Omi да бисте се повезали.';

  @override
  String get waitingRoomTitle => 'За почетак вам треба Omi';

  @override
  String get waitingRoomBody => 'То је мали привезак који носите. Ваше разговоре претвара у резимее и задатке.';

  @override
  String get waitingRoomOrderedTitle => 'Ваш Omi је на путу';

  @override
  String get waitingRoomOrderedBody => 'Када стигне, вратите се овде и повежите га. Траје око минут.';

  @override
  String get waitingRoomArrived => 'Мој Omi је стигао';

  @override
  String get waitingRoomStepOrdered => 'Наручено';

  @override
  String get waitingRoomTrackOrder => 'Прати поруџбину';

  @override
  String get waitingRoomTrackOrderDetail => 'Пријавите се е-поштом којом сте наручили';

  @override
  String get onboardingNoOmiYet => 'Још немате Omi?';

  @override
  String get onboardingOmiNotOrdered => 'Још није наручен';

  @override
  String get onboardingOmiOrdered => 'Већ је наручен';

  @override
  String get onboardingPermissionTapToFix => 'Додирните да поправите';

  @override
  String get onTheWayTitle => 'На путу';

  @override
  String get onTheWayAlmostReady => 'Скоро спремно';

  @override
  String onTheWayRecordingCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Снимака: $count',
      one: '1 снимак',
    );
    return '$_temp0';
  }

  @override
  String get activityEmpty => 'Још нема активности';

  @override
  String get activityNewSemantics => 'Активност, нове ставке';

  @override
  String get activityLoadFailed => 'Није могуће учитати сву вашу активност';

  @override
  String get activityNewItem => 'Ново';

  @override
  String get activityNeedsAttention => 'Потребна пажња';

  @override
  String get activityRetryAll => 'Покушај све поново';

  @override
  String get activityAttentionStorageUnknownTitle => 'Складиште није могуће проверити';

  @override
  String get activityAttentionStorageSubtitle => 'Снимке су паузиране';

  @override
  String get activityAttentionUploadStalledTitle => 'Отпремање је застало';

  @override
  String activityAttentionUploadRecordings(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Чека $count снимки',
      one: 'Чека 1 снимка',
    );
    return '$_temp0';
  }

  @override
  String get attentionRerunNotes => 'Поново генериши белешке';

  @override
  String get attentionSummaryFailed => 'Овај разговор није могуће сажети';

  @override
  String get activityAttentionSemantics => 'Активност, захтева пажњу';

  @override
  String connectAgentLastUsed(String time) {
    return 'Последња употреба: $time';
  }

  @override
  String get connectAgentDevelopers => 'MCP и API кључеви за програмере';

  @override
  String get connectAgentLoadFailed => 'Није могуће учитати ваше везе.';

  @override
  String get connectAgentActionFailed => 'Нешто није у реду. Покушајте поново.';

  @override
  String get connectChatGptTitle => 'Повежи ChatGPT';

  @override
  String get connectChatGptStepApprove => 'Додирните „Повежи“, затим се пријавите у Omi';

  @override
  String get connectChatGptStepSend => 'Пошаљи поруку коју смо откуцали за тебе';

  @override
  String get openChatGpt => 'Отвори ChatGPT';

  @override
  String get chatGptConnectedEverywhere => 'Повезано на телефону и рачунару';

  @override
  String get tryAskingChatGpt => 'Покушајте да питате ChatGPT';

  @override
  String get tryAskingChatGptFooter => 'Додирните једно да отворите ChatGPT са већ уписаним питањем.';

  @override
  String get chatGptExampleMeetings => 'На шта сам пристао на јучерашњим састанцима?';

  @override
  String get chatGptExampleTasks => 'Претвори моје отворене Omi задатке у план за ову недељу.';

  @override
  String get chatGptExampleGoals => 'Шта Omi зна о мојим циљевима?';

  @override
  String get disconnectChatGpt => 'Прекини везу са ChatGPT-ом';

  @override
  String get disconnectChatGptQuestion => 'Прекинути везу са ChatGPT-ом?';

  @override
  String get disconnectChatGptMessage => 'ChatGPT више неће моћи да чита ваше Omi успомене, разговоре ни задатке.';

  @override
  String connectAgentNamed(String name) {
    return 'Повежи $name';
  }

  @override
  String connectAgentKeyCreated(String name) {
    return 'Кључ „$name“ је направљен';
  }

  @override
  String get connectAgentPrepareFailed => 'Није могуће направити кључ. Проверите везу и покушајте поново.';

  @override
  String get copyPrompt => 'Копирај промпт';

  @override
  String revokeAgentKeyQuestion(String name) {
    return 'Опозвати кључ за $name?';
  }

  @override
  String revokeAgentKeyMessage(String name) {
    return '$name одмах губи приступ вашој Omi меморији.';
  }

  @override
  String get reconnect => 'Поново повежи';

  @override
  String get chatGptNeedsReconnect => 'Потребан је већи приступ. Поново повежи да бисте поправили.';

  @override
  String get summaryNotSummarizedYet => 'Још није сажето';

  @override
  String get summaryEmptyStateBody => 'Omi може да претвори овај разговор у преглед, кључне тачке и задатке.';

  @override
  String get summaryWithOmi => 'Сажми помоћу Omi';

  @override
  String summaryWithTemplate(String name) {
    return 'Сажми помоћу $name';
  }

  @override
  String get summaryUseDifferentTemplate => 'Користи други шаблон';

  @override
  String get summaryFromTheTranscript => 'Из транскрипта';

  @override
  String get summaryReadFullTranscript => 'Прочитај цео транскрипт';

  @override
  String get summarySheetTitle => 'Сажми помоћу';

  @override
  String get summaryOmiTemplateSubtitle => 'Преглед, кључне тачке и задаци';

  @override
  String get summaryYourTemplates => 'Ваши шаблони';

  @override
  String get summarySuggestedTemplates => 'Предложено за овај разговор';

  @override
  String get summaryBrowseTemplates => 'Прегледај шаблоне';

  @override
  String get summaryCreateYourOwn => 'Направи сопствени';

  @override
  String get summaryUseForNewConversations => 'Постави као подразумевано';

  @override
  String get summaryTemplatesLoadFailed => 'Није могуће учитати ваше шаблоне. Omi и даље ради.';

  @override
  String get summaryNoTemplatesYet => 'Још нисте додали ниједан шаблон. Прегледајте неке или направите сопствени.';

  @override
  String summarySummarizingWith(String name) {
    return 'Сажимање помоћу $name…';
  }

  @override
  String summaryTemplateFailedTitle(String name) {
    return '$name није успео да заврши';
  }

  @override
  String get summaryTemplateFailedBody => 'Шаблон није вратио сажетак за овај разговор.';

  @override
  String get summaryWithOmiInstead => 'Ипак сажми помоћу Omi';

  @override
  String get summaryBusyTitle => 'Обрада је још у току';

  @override
  String get summaryBusyBody => 'Omi већ ради на овом разговору. Сажетак ће се појавити овде када буде готов.';

  @override
  String get summaryTranscriptionPendingTitle => 'Још није транскрибовано';

  @override
  String get summaryTranscriptionPendingBody => 'Сажетак ће се појавити када транскрипт буде спреман.';

  @override
  String get summaryCheckAgain => 'Провери поново';

  @override
  String get summaryLimitTitle => 'Достигнуто је ограничење сажетака';

  @override
  String get summaryLimitBody =>
      'У последњих сат времена сте више пута поново генерисали сажетке. Покушајте поново касније.';

  @override
  String get summaryFailedTitle => 'Сажимање није успело';

  @override
  String get summaryProviderQuota => 'Допуните стање на налогу код свог пружаоца AI услуге или проверите квоту.';

  @override
  String get summaryProviderRateLimit =>
      'Ваш пружалац AI услуге ограничава учесталост захтева. Покушајте поново касније.';

  @override
  String get summaryProviderInvalidKey => 'Ажурирајте API кључ свог пружаоца AI услуге у подешавањима.';

  @override
  String get summaryFailedBody => 'Дошло је до грешке приликом сажимања овог разговора.';

  @override
  String get noContentToDisplay => 'Нема садржаја за приказ';

  @override
  String get processingTakingLonger => 'Još traje — ovo traje duže nego inače.';

  @override
  String get onDeviceAtCapTitle => 'Достигли сте ограничење за овај месец';

  @override
  String get onDeviceAtCapBody => 'Omi и даље снима. Изаберите како ће остатак месеца бити преписан.';

  @override
  String onDeviceLiveHoursReturn(String date) {
    return 'Ваше коришћење се ресетује $date.';
  }

  @override
  String get onDeviceTranscribeOnPhone => 'Препиши на овом телефону';

  @override
  String get onDeviceIncluded => 'Укључено';

  @override
  String get onDeviceOptionChargingBody => 'Ради док се телефон пуни.';

  @override
  String get onDeviceUpgradeBody => 'Надоградите на Omi Pro за раздвајање говорника и већу прецизност';

  @override
  String get onDeviceAtCapFooter => 'Ништа се не губи. Ово можете променити у Подешавања › Препис.';

  @override
  String onDeviceStepOf(int step, int total) {
    return 'Корак $step од $total';
  }

  @override
  String get onDeviceSetupBody =>
      'Omi једном преузима говорни модел. После тога се ваши снимци претварају у текст управо овде, без урачунавања у коришћење.';

  @override
  String get onDeviceSpeechModel => 'Говорни модел';

  @override
  String onDeviceMegabytes(String size) {
    return '$size МБ';
  }

  @override
  String onDeviceDownloadingWifi(int percent) {
    return 'Преузимање преко Wi-Fi мреже · $percent%';
  }

  @override
  String onDeviceDownloadingPercent(int percent) {
    return 'Преузимање · $percent%';
  }

  @override
  String onDeviceTimeLeft(String time) {
    return 'Још око $time';
  }

  @override
  String get onDeviceWaitingForWifi => 'Чека се Wi-Fi';

  @override
  String get onDeviceDownloadFailed => 'Преузимање није завршено';

  @override
  String get onDeviceModelNotDownloaded => 'Није преузето';

  @override
  String onDeviceModelInstalled(String size) {
    return 'Инсталирано · $size';
  }

  @override
  String get onDeviceModelUnsupported => 'Још није доступно на овом телефону';

  @override
  String get onDeviceSetupKeepRecording => 'Наставите да снимате док се преузима. Ништа не чека на ово.';

  @override
  String get onDeviceSetupAudioStays => 'Звук остаје на вашем телефону док не буде преписан.';

  @override
  String get onDeviceWifiOnly => 'Преузимај само преко Wi-Fi мреже';

  @override
  String get onDeviceDownloadModel => 'Преузми говорни модел';

  @override
  String get onDeviceScheduleTitle => 'Када преписивати';

  @override
  String get onDeviceScheduleHeadline => 'Када Omi треба да преписује?';

  @override
  String get onDeviceScheduleBody => 'Ово можете променити било када.';

  @override
  String get onDeviceScheduleCharging => 'Током пуњења';

  @override
  String get onDeviceScheduleChargingBody => 'Преписи се појављују када прикључите пуњач, обично преко ноћи.';

  @override
  String get onDeviceBatteryAlmostNone => 'Батерија: готово ништа';

  @override
  String get onDeviceScheduleHours => 'На сваких неколико сати';

  @override
  String get onDeviceScheduleHoursBody =>
      'Сустиже у кратким налетима на батерији, па преписи ретко касне више од неколико сати.';

  @override
  String onDeviceBatteryPerDay(int percent) {
    return 'Батерија: око $percent% дневно';
  }

  @override
  String get onDeviceScheduleLive => 'Док причате';

  @override
  String get onDeviceScheduleLiveBody => 'Редовно транскрибује док је Omi отворен.';

  @override
  String onDeviceBatteryPerHour(int percent) {
    return 'Батерија: око $percent% по сату разговора';
  }

  @override
  String onDeviceQueueWaiting(String duration) {
    return '$duration чека на препис';
  }

  @override
  String get onDeviceQueueChargingBody =>
      'Биће спремни када прикључите телефон на пуњач. Снимање се наставља нормално.';

  @override
  String get onDeviceQueueHoursBody => 'Omi сустиже на сваких неколико сати. Снимање се наставља нормално.';

  @override
  String get onDeviceQueueLowBatteryBody => 'Чека се пуњач јер је батерија при крају. Снимање се наставља нормално.';

  @override
  String get onDeviceTranscribeNow => 'Препиши сада';

  @override
  String get onDeviceUsesBattery => 'Троши батерију';

  @override
  String get onDeviceTranscribing => 'Преписивање…';

  @override
  String get onDeviceWaitingForCharger => 'Чека се пуњач';

  @override
  String get onDeviceWaitingToTranscribe => 'Чека на препис';

  @override
  String get onDeviceWaitingForSetup => 'Сачувано, чека подешавање';

  @override
  String get onDeviceTranscribedOnIphone => 'Преписано на овом iPhone уређају';

  @override
  String get onDeviceTranscribedOnPhone => 'Преписано на овом телефону';

  @override
  String get onDeviceTranscribedSummarizedOnIphone => 'Преписано и сажето на овом iPhone уређају';

  @override
  String get onDeviceSummarizedByCloud => 'Сажео Omi Cloud';

  @override
  String get onDeviceWhyPhoneTitle => 'Зашто је ово урађено на вашем телефону';

  @override
  String get onDeviceWhyLiveHoursUsed =>
      'Достигли сте ограничење за овај месец, па је Omi ово транскрибовао на вашем телефону.';

  @override
  String get onDeviceWhySavingLiveHours => 'Изабрали сте транскрипцију на овом телефону да бисте уштедели коришћење.';

  @override
  String get onDeviceWhySummaryOnPhone => 'И резиме је написан на овом iPhone уређају.';

  @override
  String get onDeviceWhyNoSummary => 'Резимеи за транскрипте направљене на уређају су искључени, па нема резимеа.';

  @override
  String get onDeviceWhyCloudTitle => 'Зашто је Omi Cloud написао овај резиме';

  @override
  String get onDeviceWhyCloudIphone =>
      'Овај iPhone не може сам да прави резиме (за то је потребан iPhone 15 Pro или новији). Препис је направљен на вашем телефону, а Omi-ју је ради резимеа послат само његов текст. Не урачунава се у ваше коришћење.';

  @override
  String get onDeviceWhyCloudPhone =>
      'Овај телефон не може сам да прави резиме. Препис је направљен на вашем телефону, а Omi-ју је ради резимеа послат само његов текст. Не урачунава се у ваше коришћење.';

  @override
  String get onDeviceRedoWithCloud => 'Понови помоћу Omi Cloud';

  @override
  String get onDeviceRedoHint => 'Надоградите на Omi Pro за раздвајање говорника и већу прецизност';

  @override
  String get onDeviceKeepEverything => 'Прескочи резимее транскрипата направљених на уређају';

  @override
  String get onDeviceKeepEverythingSubtitle =>
      'За транскрипте на уређају се не праве аутоматски резимеи. Omi и даље може да прима звук при транскрипцији уживо и синхронизацији са облаком, а текст при ћаскању, изменама или након искључивања ове поставке.';

  @override
  String get onDeviceAfterLiveHours => 'Када достигнете ограничење';

  @override
  String get onDeviceWhen => 'Када';

  @override
  String get onDeviceSummaries => 'Резимеи';

  @override
  String get onDeviceSummariesOnIphone => 'На овом iPhone уређају';

  @override
  String get onDeviceSummariesCloud => 'Преко Omi Cloud';

  @override
  String get onDeviceSaveLiveHours => 'Увек транскрибуј на овом телефону';

  @override
  String get onDeviceSaveLiveHoursSubtitle => 'Штеди коришћење. Без ознака говорника.';

  @override
  String get onDeviceOnThisPhone => 'На овом телефону';

  @override
  String get onDeviceAudioWaiting => 'Звук који чека на телефону';

  @override
  String get onDeviceRemoveModel => 'Уклони говорни модел';

  @override
  String get onDeviceRemoveModelTitle => 'Уклонити говорни модел?';

  @override
  String get onDeviceRemoveModelMessage =>
      'Снимци ће чекати на овом телефону док га поново не преузмете или се коришћење не ресетује.';

  @override
  String get onDeviceRemove => 'Уклони';

  @override
  String get onDeviceFinishSetupTitle => 'Довршите подешавање да бисте видели преписе';

  @override
  String get onDeviceFinishSetupBody =>
      'Достигли сте ограничење за овај месец. Omi и даље снима и чува звук на вашем телефону. Преузмите говорни модел и сустићи ће.';

  @override
  String onDeviceDownloadSize(String size) {
    return 'Преузимање од $size';
  }

  @override
  String get onDeviceUnsupportedBody =>
      'Овај телефон још не може да покрене говорни модел. Звук остаје сачуван док се коришћење не ресетује или не надоградите.';

  @override
  String get onDeviceEntrySubtitle => 'Када достигнете ограничење, транскрибујте на овом телефону';

  @override
  String onDeviceMeterLineShort(int percent, String reset) {
    return '$percent% искоришћено · $reset';
  }

  @override
  String onDeviceMeterLineHours(int percent, int hours, String reset) {
    return '$percent% искоришћено · остало је око $hours сати снимања · $reset';
  }

  @override
  String get onDeviceGetMoreUsage => 'Набавите још коришћења';

  @override
  String onDeviceGettingSpeechReady(int percent) {
    return 'Припрема говора · $percent%';
  }

  @override
  String heldAudioRecordingTitle(String time) {
    return 'Snimak, $time';
  }

  @override
  String heldAudioRecordingSubtitle(String duration) {
    return '$duration · Čeka transkripciju';
  }

  @override
  String get heldAudioLiveTitle => 'Transkripcija u oblaku je pauzirana';

  @override
  String get heldAudioLiveBody => 'Dostigli ste limit za ovaj mesec. Omi nastavlja snimanje.';

  @override
  String heldAudioRecordedSinceLimit(int minutes) {
    return '$minutes min snimljeno nakon limita';
  }

  @override
  String heldAudioWaiting(String duration) {
    return '$duration na čekanju';
  }

  @override
  String heldAudioCardTitle(String duration) {
    return '$duration чека на препис';
  }

  @override
  String heldAudioAndMore(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'i još $count',
      one: 'i još 1',
    );
    return '$_temp0';
  }

  @override
  String get heldAudioRecovering => 'Транскрибујемо ваше снимке на чекању';

  @override
  String get processingPaused => 'Обрада је паузирана. Достигли сте ограничење за овај месец.';

  @override
  String get processingStored => 'Ваши снимци су сачувани за касније.';

  @override
  String processingEstimate(String duration, String percent) {
    return '$duration, $percent% времена овог месеца.';
  }

  @override
  String get processingNewestFirst => 'Прво ћемо обрадити најновије снимке до доступне квоте. Остали остају на чекању.';

  @override
  String get processingProgress => 'Обрада ваших снимака на чекању…';

  @override
  String get waitingForTranscriptionAllowance => 'Чека се доступна квота за транскрипцију';

  @override
  String get processingDeferred => 'Чека обраду';

  @override
  String processingCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count разговора на чекању',
      one: '1 разговор на чекању',
    );
    return '$_temp0';
  }

  @override
  String playbackPartialAudioSaved(String saved, String total) {
    return 'Сачувано $saved од $total аудија';
  }

  @override
  String get activityAttentionLinkStalledSubtitle => 'Omi i dalje snima';

  @override
  String get episodeNow => 'Сада';

  @override
  String episodeLiveFor(String duration) {
    return 'Уживо · $duration';
  }

  @override
  String episodeMomentsCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count тренутака',
      one: '1 тренутак',
    );
    return '$_temp0';
  }

  @override
  String get episodeMoments => 'Тренуци';

  @override
  String get episodeFollowUps => 'Следећи кораци';

  @override
  String get episodeOpenTranscript => 'Отвори транскрипт';

  @override
  String get episodeSoFar => 'До сада';

  @override
  String get episodeUpdatedJustNow => 'Ажурирано управо · потпуне белешке на крају';

  @override
  String episodeUpdatedMinutesAgo(int minutes) {
    return 'Ажурирано пре $minutes мин · потпуне белешке на крају';
  }

  @override
  String get episodeNotesUnavailable => 'Текуће белешке се не ажурирају. За сада погледајте транскрипт.';

  @override
  String episodeCaptureFor(String duration) {
    return 'Снимање · $duration';
  }

  @override
  String get episodePrevious => 'Претходна епизода';

  @override
  String captureChunksPending(int pending) {
    return 'Делови на чекању: $pending';
  }

  @override
  String get episodeNotesSoon => 'Белешке се појављују после првих минута разговора.';

  @override
  String get episodeWrapUpNow => 'Заврши сада';

  @override
  String get episodeWrapsUpHint => 'Omi ово завршава када пређете на нешто друго';

  @override
  String episodeTaskCaptured(String text) {
    return 'Забележен задатак: $text';
  }

  @override
  String episodeReminderCaptured(String text) {
    return 'Забележен подсетник: $text';
  }

  @override
  String episodeTaskSaved(String text) {
    return 'Задатак сачуван: $text';
  }

  @override
  String episodeAddingFromOmi(String duration) {
    return 'додаје се $duration са вашег Omi-ja';
  }

  @override
  String get episodeListeningNow => 'Слуша сада';

  @override
  String get deviceHeardToday => 'Чуто данас';

  @override
  String get deviceToSync => 'за синхронизацију';

  @override
  String get deviceRightNow => 'Тренутно';

  @override
  String deviceLiveEpisode(String duration) {
    return 'Епизода уживо · $duration';
  }

  @override
  String get deviceCatchingUp => 'Сустиже';

  @override
  String deviceCatchingUpProgress(int done, int total) {
    return '$done од $total мин';
  }

  @override
  String get deviceControls => 'Контроле';

  @override
  String homeBackgroundLine(String items) {
    return 'Такође: $items';
  }

  @override
  String get deviceOnboardingPressButtonTitle => 'Pritisnite dugme na Omiju';

  @override
  String get deviceOnboardingPressButtonSubtitle => 'Jedan kratak pritisak. Zatim pitajte bilo šta.';

  @override
  String get deviceOnboardingAskNowTitle => 'Postavite pitanje';

  @override
  String get deviceOnboardingAskNowSubtitle => 'Recite naglas. Omi sluša.';

  @override
  String get deviceOnboardingPressAgainHint => 'Gotovo? Pritisnite dugme ponovo da pošaljete.';

  @override
  String trialUpsellTitle(int days) {
    return 'Isprobajte Omi Pro besplatno $days dana';
  }

  @override
  String get trialUpsellCardNote => 'Dodajte karticu da biste počeli. Danas ne plaćate ništa.';

  @override
  String trialUpsellRenewalTerms(int days) {
    return 'Posle $days dana počinje plaćeni plan po ceni ispod, osim ako ranije ne otkažete. Otkažite u „Подешавања > План и употреба“.';
  }

  @override
  String trialUpsellClaim(int days) {
    return 'Preuzmi probu od $days dana';
  }

  @override
  String settingsUpgradeTrialSubtitle(int days) {
    return 'Započnite besplatnu probu od $days dana';
  }

  @override
  String get pairingPowerOnTitle => 'Укључите свој Omi';

  @override
  String get pairingPowerOnSubtitle => 'Pritisnite dugme jednom i držite ga blizu telefona.';

  @override
  String get walkthroughBackgroundRecordingNote => 'To je to. Omi će nastaviti da snima vaše razgovore u pozadini.';

  @override
  String get noThanks => 'Ne, hvala';

  @override
  String get recapInTheBackground => 'У позадини';

  @override
  String retentionOfferAccept(int percent) {
    return 'Остани уз $percent% попуста';
  }

  @override
  String retentionOfferBody(String price, int months) {
    return 'Остани и плаћај $price месечно наредних $months месеца.';
  }

  @override
  String retentionOfferApplied(int percent, int months) {
    return 'Готово. $percent% попуста наредних $months месеца.';
  }

  @override
  String get othersSpeakerLabel => 'Остали';

  @override
  String get livePreviewListening => 'Listening… words appear here as you speak.';

  @override
  String get livePreviewStarting => 'Starting live preview…';

  @override
  String get openLoopAnswerDone => 'Готово';

  @override
  String get openLoopAnswerRemind => 'Подсети ме касније';

  @override
  String get openLoopAnswerDrop => 'Одбаци';

  @override
  String get syncRejectionInvalidDate => 'Неважећи датум снимања';

  @override
  String get syncDeleteKeptUploading => 'Неки делови се још увек отпремају и задржани су';

  @override
  String get syncRejectionServer => 'Сервер је одбио';

  @override
  String get syncRejectionTooLarge => 'Превелико';

  @override
  String get syncCardUploadsPaused => 'Отпремање је кратко паузирано. Аутоматски ће се наставити.';

  @override
  String episodeContinues(Object title) {
    return 'Наставак „$title”';
  }

  @override
  String episodeLiveSince(Object time) {
    return '· од $time';
  }

  @override
  String get episodeNotesStartWithTranscript => 'Белешке почињу када стигне коначни транскрипт.';

  @override
  String livePreviewBehind(Object duration) {
    return 'Коначни транскрипт касни око $duration';
  }

  @override
  String get livePreviewCatchingUp => 'Коначни транскрипт сустиже';

  @override
  String get livePreviewNoEngineBody => 'Твоје речи се овде појављују минут или два након што их изговориш.';

  @override
  String get livePreviewOnPhoneDivider => 'Управо сада, на овом телефону';

  @override
  String get livePreviewTurnOnLiveText => 'Укључи текст уживо';

  @override
  String get onTheWayUploadsByItself => 'Отпрема се аутоматски. Разговори се попуњавају како снимци стижу.';

  @override
  String get onTheWayUploadsWhenOnline =>
      'Отпрема се аутоматски када поново будете онлајн. Разговори се попуњавају како снимци стижу.';

  @override
  String get onTheWayDayUploading => 'Отпрема се';

  @override
  String get onTheWayDayNext => 'Следећи';

  @override
  String get onTheWayDayQueued => 'У реду чекања';

  @override
  String get onTheWayNoDate => 'Без датума';

  @override
  String get onTheWayFootnote =>
      'Снимци који не успеју наставиће покушаје у позадини. Све што не можемо да транскрибуемо биће нам аутоматски пријављено.';

  @override
  String deleteLocalRecordingsWarning(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          '$count снимака још није отпремљено. Њиховим брисањем сада биће изгубљени — оставите апликацију отворену да се отпремање заврши.',
      one:
          '1 снимак још није отпремљен. Ако га сада обришете, изгубићете га — оставите апликацију отворену да се отпремање заврши.',
    );
    return '$_temp0';
  }

  @override
  String get deleteConfirmGraceSubtitle => 'Погледајте шта ће се десити са вашим подацима пре него што одете.';

  @override
  String get deletePauseConfirmation => 'Omi је паузиран. Можете наставити снимање кад год пожелите.';

  @override
  String deleteProcessingKept(int count, int days) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Још се обрађује $count снимака. Они ће остати сачувани на вашем налогу још ',
      one: '1 снимак се још обрађује. Остаће сачуван на вашем налогу још ',
    );
    String _temp1 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: '$days дана.',
      one: '1 дан.',
    );
    return '$_temp0$_temp1';
  }

  @override
  String deleteDataErasedAfterDays(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: 'Ваше успомене и разговори биће обрисани након $days дана.',
      one: 'Ваше успомене и разговори биће обрисани након 1 дана.',
    );
    return '$_temp0';
  }

  @override
  String get deleteAppsDisconnectImmediately => 'Ваше апликације и интеграције биће одмах искључене.';

  @override
  String get deleteSubscriptionImmediately => 'Ваша претплата биће одмах отказана.';

  @override
  String get deleteRestoreTitle => 'Ваш налог чека на брисање';

  @override
  String get deleteRestoreSubtitle => 'Предомислили сте се? Вратите налог пре него што буде обрисан.';

  @override
  String get deleteRestoreKeepData => 'Вратите своје успомене и разговоре.';

  @override
  String get deleteRestoreBillingNotice =>
      'Ваша претплата остаје отказана. Поново повежите апликације и интеграције након враћања налога.';

  @override
  String deleteRestoreDaysRemaining(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: 'Преостало вам је још $days дана за опоравак налога.',
      one: 'Преостао вам је још 1 дан за опоравак налога.',
    );
    return '$_temp0';
  }

  @override
  String get deleteRestoreButton => 'Врати мој налог';

  @override
  String get deleteFinishButton => 'Заврши брисање';

  @override
  String get deleteFinishNowButton => 'Обриши мој налог сада';

  @override
  String get deleteFinishNowWarning =>
      'Овим се завршава период за враћање налога. Ваш налог и снимци биће трајно обрисани.';

  @override
  String get deleteRestoreLessThanDayRemaining => 'Преостаје вам мање од једног дана за опоравак налога.';

  @override
  String get deleteFinishNowTitle => 'Обрисати налог?';

  @override
  String get syncHealthAlerts => 'Обавештења о стању синхронизације';

  @override
  String get syncHealthAlertsDescription => 'Обавести ме ако Omi није синхронизовао снимке дуже од једног дана';

  @override
  String get syncStallAlertTitle => 'Omi се не синхронизује';

  @override
  String syncStallAlertBody(int hours) {
    return 'Снимци са вашег Omija нису синхронизовани дуже од $hours сати. Отворите Omi да проверите везу уређаја.';
  }

  @override
  String get activityAttentionSyncStalledTitle => 'Omi се не синхронизује';

  @override
  String activityAttentionSyncStalledSubtitle(int hours) {
    return 'Ниједан снимак није синхронизован дуже од $hours сати';
  }

  @override
  String get yearlySwitchTitle => 'Пређите на годишње';

  @override
  String yearlySwitchRowSavings(String amount) {
    return 'Уштедите $amount годишње';
  }

  @override
  String yearlySwitchHomeTitle(String amount) {
    return 'Уштедите $amount годишње уз годишње плаћање';
  }

  @override
  String yearlySwitchFirstYearHeadline(String monthly) {
    return 'Годишње: $monthly/мес. прве године';
  }

  @override
  String yearlySwitchFirstYearBilled(String price, String yearly) {
    return 'Наплата годишње: $price за прву годину, затим $yearly годишње';
  }

  @override
  String get yearlySwitchHomeSubtitle => 'Исти план, плаћање једном годишње';

  @override
  String get yearlySwitchPlanLabel => 'План';

  @override
  String yearlySwitchPlanValue(String plan, String price) {
    return '$plan, $price годишње';
  }

  @override
  String get yearlySwitchFirstYearLabel => 'Прва година';

  @override
  String yearlySwitchFirstYearValue(String monthly, String price) {
    return '$monthly/мес., $price годишње';
  }

  @override
  String get yearlySwitchDueToday => 'За плаћање данас';

  @override
  String get yearlySwitchRenews => 'Обнавља се';

  @override
  String yearlySwitchRenewsAt(String date, String price) {
    return '$date за $price';
  }

  @override
  String get yearlySwitchCreditNote => 'Укључује кредит за остатак овог месеца.';

  @override
  String get yearlySwitchDeclined => 'Плаћање је одбијено. И даље плаћате месечно.';

  @override
  String get yearlySwitchFailed => 'Прелазак није успео. И даље плаћате месечно.';

  @override
  String get yearlySwitchPreviewFailed => 'Цена није могла да се учита.';

  @override
  String get yearlySwitchUnavailable => 'Годишње плаћање тренутно није доступно за ваш план.';

  @override
  String get yearlySwitchDoneTitle => 'Сада плаћате годишње';

  @override
  String yearlySwitchDoneBody(String amount, String date) {
    return 'Данас наплаћено $amount. Обнавља се $date.';
  }

  @override
  String chatAppsWaitingMessageIn(String app) {
    return 'Пошаљите поруку у апликацији $app. Овај екран се ажурира чим је Omi прими.';
  }

  @override
  String chatAppsCodeExpiredMessageIn(String app) {
    return 'Затражите нови код и пошаљите га из апликације $app.';
  }

  @override
  String get episodeWritingNotes => 'Пишемо белешке…';

  @override
  String get homeStepTranscribing => 'Транскрибујемо…';

  @override
  String get episodeWritingNotesDetail => 'Прво завршавамо транскрипт. Можете напустити ову страницу.';

  @override
  String episodeCoversUpTo(Object time) {
    return 'Покрива до $time · потпуне белешке по завршетку';
  }

  @override
  String liveTranscribedUpTo(Object time) {
    return 'Транскрибовано до $time';
  }

  @override
  String liveAudioSaved(Object duration) {
    return 'Сачувано $duration';
  }

  @override
  String get liveAudioSavedDetail => 'Говорници и коначни транскрипт појавиће се овде током отпремања.';

  @override
  String get searchNoiseFilter => 'Кратки клипови';

  @override
  String reviewChangeConversationCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Разговора: $count',
      one: '1 разговор',
    );
    return '$_temp0';
  }

  @override
  String reviewChangePlaceCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Места: $count',
      one: '1 место',
    );
    return '$_temp0';
  }

  @override
  String reviewChangeShowAll(int count) {
    return 'Прикажи све ($count)';
  }

  @override
  String get reviewChangeSeeEvidence => 'Погледај доказе';

  @override
  String get reviewChangeViewTask => 'Прикажи задатак';

  @override
  String get dreamReportShadowBanner =>
      'Режим прегледа: Dream приказује шта би променио, али се у вашем налогу засад ништа не мења.';

  @override
  String dreamReportStats(int records, int tokens) {
    return 'Прочитано ставки: $records · токена: $tokens';
  }

  @override
  String get dreamReportFeedback => 'Пријављено Omi тиму';

  @override
  String dreamReportPasses(int count, int limit) {
    return 'Данас $count од $limit проласка';
  }

  @override
  String dreamReportQueued(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count промена чека',
      one: '1 промена чека',
      zero: 'Нема промена на чекању',
    );
    return '$_temp0';
  }

  @override
  String dreamReportDropped(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count старијих промена прескочено',
      one: '1 старија промена прескочена',
    );
    return '$_temp0';
  }

  @override
  String dreamReportPrivacyHeld(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count извештаја задржано због приватности',
      one: '1 извештај задржан због приватности',
    );
    return '$_temp0';
  }

  @override
  String get syncStepLabelDownload => 'Omi → телефон';

  @override
  String get syncStepLabelUpload => 'Слање';

  @override
  String get syncStepLabelTranscribe => 'Транскрипција';

  @override
  String get syncDetailsForSupport => 'За подршку';

  @override
  String get episodeOnDeviceNotesFootnote =>
      'Настају на твом телефону док причаш. Потпуне белешке стижу са коначним транскриптом.';

  @override
  String get episodeOnThisPhone => 'На овом телефону';

  @override
  String get livePreviewNoEngineTitle => 'Безбедно снима';

  @override
  String get onTheWayDetailsForSupport => 'Детаљи за подршку';

  @override
  String homeNoiseFoldHidden(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count кратких снимака је скривено',
      one: 'Скривен је 1 кратак снимак',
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
      other: 'Сакриј $count кратких снимака',
      one: 'Сакриј 1 кратак снимак',
    );
    return '$_temp0';
  }

  @override
  String get speakerWholeRecording => 'Примени на цео снимак';

  @override
  String get speakerSelectionChanged => 'Говорник се променио. Поново изаберите редове.';

  @override
  String speakerRenameIssue(String reason) {
    String _temp0 = intl.Intl.selectLogic(
      reason,
      {
        'limit': 'Снимак је превелик. Изаберите мање редова у једном разговору.',
        'partial': 'Неки редови су сачувани. Изаберите преостале и покушајте поново.',
        'other': 'Неки редови су сачувани. Изаберите преостале и покушајте поново.',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerRecordingCoverage(String state, int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Преименовано је $count редова само у доступним разговорима.',
      one: 'Преименовано је 1 редова само у доступним разговорима.',
    );
    String _temp1 = intl.Intl.selectLogic(
      state,
      {
        'scope': 'Други редови овог гласа (обухват снимка није потврђен)',
        'other': '$_temp0',
      },
    );
    return '$_temp1';
  }

  @override
  String get episodeFinishingUp => 'Завршавање…';

  @override
  String get buildAndShareApp => 'Направи и дели своју прилагођену апликацију';

  @override
  String get membersAndCounting => '8000+ чланова и наставља се.';

  @override
  String get privacyIntro =>
      'На Omi, посвећени смо заштити ваше приватности. Ова страница вам омогућава да контролишете како се ваши подаци чувају и користе.';

  @override
  String get dataProtectionDesc =>
      'Ваши подаци су подразумевано заштићени јаким шифровањем. Прегледајте своја подешавања и будуће опције приватности испод.';

  @override
  String get transcriptionConfig => 'Конфигуриши STT добављача';

  @override
  String get importDataConfig => 'Увези податке из других извора';

  @override
  String get understandingSubtitle => 'Речи разумене из твоих разговора.';

  @override
  String get rememberingSubtitle => 'Чињенице и детаљи запамћени за тебе.';

  @override
  String get debugLogsDesc => 'Помаже у дијагностицирању проблема';

  @override
  String get deleteKnowledgeGraphMessage =>
      'Ово ће обрисати све изведене податке графа знања (чворове и конекције). Ваше оригиналне успомене остају безбедне. Граф ће бити обновљен током времена или при следећем захтеву.';

  @override
  String get deleteKnowledgeGraphDesc => 'Очисти све чворове и конекције';

  @override
  String get enhanceTranscriptAccuracyDesc =>
      'Како се наш модел побољшава, можемо пружити боље резултате преписа за твоје снимке.';

  @override
  String get bestInClassTranscription => 'Најбоље препознавање говора без постављања';

  @override
  String get optimizedForConversation => 'Оптимизовано за разговор';

  @override
  String get highAccuracy => 'Висока тачност';

  @override
  String get privacyFirst => 'Приватност прво';

  @override
  String get keepGoing => 'Настави, чиниш одличан посао';

  @override
  String get personalGrowthJourney => 'Твој путь личног развоја са AI који слуша сваку твоју реч.';

  @override
  String get memoryAllowUse => 'Дозволи употребу';

  @override
  String get memoryDontUse => 'Не користи';

  @override
  String get alwaysInContext => 'Увек у контексту';

  @override
  String get firmwareBatteryAbove15 => 'Батерија изнад 15%';

  @override
  String get configureSttProvider => 'Конфигуриши STT провајдера';

  @override
  String get clearAllNodesAndConnections => 'Очисти све чворове и везе';

  @override
  String get welcomeToOmiDescription =>
      'Добродошли у Omi! Твој AI пратилац је спреман да те помогне са разговорима, задацима и још много чега.';

  @override
  String get conversationsProcessedAutomatically => 'Разговори се обрађују аутоматски';

  @override
  String get getInsightsInstantly => 'Добити увиде и резимеа мгновено';

  @override
  String get dailyScoreDescription => 'Оцена која те помаже да боље\nфокусираш се на извршење.';

  @override
  String get startConversation => 'Почни разговор и нека магија почне';

  @override
  String get wearableAiCompanion => 'Носиви AI пратилац';

  @override
  String get organizeAndControlMemories => 'Организуј и контролиши своје меморије';

  @override
  String get setAllMemoriesToPrivate => 'Постави све меморије на приватну видљивост';

  @override
  String get setAllMemoriesToPublic => 'Постави све меморије на јавну видљивост';

  @override
  String get selectPreferredLanguageForBestExperience => 'Изаберите префериран језик за најбољи Omi искуство';

  @override
  String get enableFeaturesForBestExperience => 'Омогућите функције за најбоље Omi искуство на вашем уређају.';

  @override
  String get deliveryTimeDescription => 'Када желите да примите ваш дневни резиме';

  @override
  String get configureSTTProvider => 'Конфигуришите STT провајдера';

  @override
  String get setConversationEndDescription => 'Поставите када разговори аутоматски завршавају';

  @override
  String get clearNodesDescription => 'Очистите све чворове и веза';

  @override
  String get deleteKnowledgeGraphWarning =>
      'Ово ће обрисати све изведене податке графа знања. Ваше оригиналне успомене остају безбедне.';

  @override
  String get createAndShareYourApp => 'Направите и делите своју апликацију';

  @override
  String get e2eeDescription =>
      'Криптировање од краја до краја је золни стандард за приватност. Када је омогућено, ваши подаци су криптовани на вашем уређају пре него што буду послати нашим серверима. То значи да нико, чак ни Omi, не може приступити вашем садржају.';

  @override
  String get secureEncryptionDescription =>
      'Ваши подаци су криптовани са кључем јединственим за вас на нашим серверима, смештеним на Google Cloud. То значи да ваш сирови садржај није приступачан никоме, укључујући Omi особље или Google, директно из базе podataka.';

  @override
  String get e2eeCardDescription =>
      'Омогућите за максималну безбедност где само вас можете приступити вашим подацима. Додирни да сазнаш више.';

  @override
  String get yourOmiUnleashed => 'Твој Omi, ослобођен. Иди без ограничења за бесконачне могућности.';

  @override
  String get privacyIntroText =>
      'У Omi, озбиљно узимамо вашу приватност. Желимо да будемо транспарентни у вези са подаците које скупљамо и како их користимо да унапредимо наш производ за вас. Ево шта требате знати:';

  @override
  String get commitmentText =>
      'Обавезани смо да користимо податке које скупљамо само да направимо Omi бољи производ за вас. Ваша приватност и поверење су од крајње важности за нас.';

  @override
  String get thankYouText =>
      'Хвала вам што сте драгоцени корисник Omi. Ако имате неке питање или забринутости, слободно нас контактирајте на team@basedhardware.com.';

  @override
  String get knowledgeGraphDeleteDescription =>
      'Ово ће обрисати све изведене податке графа знања (чворове и конексије). Ваша оригинална меморија остаће безбедна. Граф ће бити обновљен течајом времена или при следећем захтеву.';

  @override
  String get howPeopleWorks =>
      'Када се особа направи, можете да идете на транскрипцију разговора и доделите јој одговарајуће сегменте, на тај начин Omi ће бити способна да препозна и њихов говор!';

  @override
  String get buildAndShareYourCustomApp => 'Направите и поделите своју прилагођену апликацију';

  @override
  String get onboardingChooseYourPreference => 'Одаберите своју преференцу';

  @override
  String get onboardingGrantRequiredAccess => 'Дајте потребан приступ';

  @override
  String get apiEnvironmentDescription => 'Одабери са којим backend-ом да се повежеш';

  @override
  String get phoneCallsUpsellFeature4 => 'Твоји позиви су приватни и безбедни';

  @override
  String get omisStorageDesc =>
      'Када твој Omi није повезан са твојим телефоном, снимци аудио се чувају локално на уграђеној меморији. Никада не губиш снимак.';

  @override
  String get permissionsSetupDescription => 'Омогући неколико дозвола да Omi может радити своју магију.';

  @override
  String get architectSubtitle => 'Напредни AI — хиљаде разговора + агентна аутоматизација';

  @override
  String syncCardProgressOf(int current, int total) {
    return '$current од $total';
  }

  @override
  String get newestFirst => 'Прво најновије';

  @override
  String get backgroundModeNote => 'Засад ради само са Omi уређајима и непрекидно се побољшава.';

  @override
  String conversationsNotCapturedCount(int count) {
    return 'Није снимљено ($count)';
  }

  @override
  String get speakerTagPromptSubtitle => 'Брза провера гласова из последња два дана';

  @override
  String transcriptionsPendingCount(int count) {
    return 'Транскрипције на чекању $count';
  }

  @override
  String get captureRecoveryBanner => 'Omi не шаље звук — додирните за поновно повезивање';

  @override
  String get capturePendantDisconnectedDetail =>
      'Привезак је изгубио везу са овим телефоном. Omi ће се сам поново повезати кад је привезак укључен и у близини. Све снимљено до сада је безбедно.';

  @override
  String get capturePendantDisconnectedShort => 'Omi ће се сам поново повезати';

  @override
  String pinPersonSubtitle(String name) {
    return 'Задржи особу $name и очекуј је у својим разговорима';
  }

  @override
  String get pinPersonHonestLine => 'Omi пита пре него што упари сличне гласове.';

  @override
  String speakerTagPromptHintConfirm(String name) {
    return 'Да повећава поузданост особе $name.';
  }

  @override
  String get localCopiesSection => 'Локалне копије';

  @override
  String get forYou => 'За вас';

  @override
  String get stopThese => 'Заустави ово';

  @override
  String get addToTasks => 'Додај у задатке';

  @override
  String get showInTranscript => 'Прикажи транскрипт';

  @override
  String tentativeTaskDueDate(String date) {
    return 'Рок око $date';
  }

  @override
  String tentativeTaskDueDateSemantics(String date) {
    return 'Оквирни рок $date';
  }

  @override
  String get openTask => 'Отвори задатак';

  @override
  String get completeTask => 'Заврши задатак';

  @override
  String get reopenTask => 'Поново отвори задатак';

  @override
  String get addingToTasks => 'Додаје се у задатке';

  @override
  String get taskAddedToTasks => 'Задатак је креиран';

  @override
  String get completedStatus => 'Завршено';

  @override
  String get notCompletedStatus => 'На чекању';

  @override
  String get referralAffiliate => 'Партнерски програм';

  @override
  String get referralCampaignTerms =>
      'Пријатељи добијају 10% попуста на Omi уређаје. Куповине прва 2 различита пријатеља откључавају 2 месеца Pro, куповине следећа 3 различита пријатеља још 3. До 5 пријатеља и укупно 5 месеци.';

  @override
  String referralMilestone(int months, int count, int target) {
    return '$months месеци Pro · $count/$target куповина';
  }

  @override
  String get referralClaim => 'Преузми награду';

  @override
  String referralClaimed(int months) {
    return 'Преузето $months месеци Pro';
  }

  @override
  String get referralRewardPending => 'Награда се чува до краја плаћене претплате.';

  @override
  String get referralCampaignTitle => 'Препоручите Omi. Добијте Pro бесплатно.';

  @override
  String get referralCampaignSubtitle => 'Њима 10% попуста на Omi. Теби до 5 месеци Pro.';

  @override
  String get referralShareInvite => 'Подели позивницу';

  @override
  String get referralYourRewards => 'Твоје награде';

  @override
  String get referralRewardFirstTitle => '2 месеца Pro';

  @override
  String get referralRewardFirstDetail => 'Када 2 пријатеља купе Omi';

  @override
  String get referralRewardSecondTitle => 'Још 3 месеца';

  @override
  String get referralRewardSecondDetail => 'Када још 3 пријатеља купе';

  @override
  String get referralClaimShort => 'Преузми';

  @override
  String get paymentDeclinedTitle => 'Ваша картица је одбијена';

  @override
  String paymentDeclinedMonthlyMessage(String plan, String price) {
    return 'Ажурирајте картицу или вратите $plan за $price месечно';
  }

  @override
  String paymentDeclinedAutoMonthlyMessage(String yearly, String date, String monthly, String settings) {
    return 'Ваше годишње плаћање од $yearly није прошло. $date или касније пребацићемо вас на месечни план по цени од $monthly месечно. Ажурирајте картицу да останете на годишњем или откажите у $settings.';
  }

  @override
  String get monthlyMoveTitle => 'Сада сте на месечном плану';

  @override
  String monthlyMoveMessage(String date, String price, String settings, String email) {
    return '$date наплаћено је $price и план се обнавља месечно. Откажите у $settings. За повраћај новца пишите на $email.';
  }

  @override
  String get trialChargeDeclinedMessage => 'Ваш Omi план није почео. Ажурирајте картицу да бисте га укључили.';

  @override
  String paymentDeclinedKeepPlanMessage(String plan) {
    return 'Ажурирајте картицу да бисте задржали $plan';
  }

  @override
  String paymentDeclinedMessage(Object plan) {
    return 'Ажурирајте картицу да бисте вратили $plan';
  }

  @override
  String get hasLinkedTasksLabel => 'Има повезане задатке';

  @override
  String get hasTasksFilter => 'Са задацима';

  @override
  String firmwareUpdateNotInstalledMessage(String version) {
    return 'The update didn\'t install. Your pendant is still on $version. Please try again.';
  }

  @override
  String firmwareUpdateNotInstalledCv1Message(String version) {
    return 'Ажурирање није инсталирано. Ваш привезак и даље ради на тренутном фирмверу ($version). Уместо поновног покушаја ажурирања обратите се подршци.';
  }

  @override
  String get firmwareUpdateUnconfirmedMessage =>
      'Couldn\'t confirm the update. Your pendant hasn\'t reconnected yet. Keep it nearby and check its firmware version before trying again.';

  @override
  String get firmwareUpdateUnconfirmedTitle => 'Update Not Confirmed';

  @override
  String get firmwareVerifyingInstallation => 'Confirming installation… This may take up to 3 minutes.';

  @override
  String get monthlySwitchTitle => 'Пређите на месечно';

  @override
  String monthlySwitchPlanValue(String plan, String price) {
    return '$plan, $price месечно';
  }

  @override
  String monthlySwitchNote(String yearly) {
    return 'Замењује неплаћену годишњу наплату од $yearly. Обнавља се месечно. Откажите било када.';
  }

  @override
  String get monthlySwitchDeclined => 'Плаћање је одбијено. Ваш план се није променио.';

  @override
  String get monthlySwitchUnavailable => 'Прелазак тренутно није доступан. Уместо тога ажурирајте картицу.';

  @override
  String get monthlySwitchDoneTitle => 'Сада плаћате месечно';

  @override
  String monthlySwitchDoneBody(String price) {
    return 'Данас плаћено $price. Обнавља се месечно.';
  }

  @override
  String get processingDeleteScopeChanged => 'Листа обраде се променила. Прегледајте је и покушајте поново.';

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
      other: '$limitString бесплатних минута',
      one: '$limitString бесплатног минута',
    );
    return 'Искоришћено $usedString од $_temp0';
  }

  @override
  String freeMinutesResets(String date) {
    return 'Обнавља се $date';
  }

  @override
  String get freeCapBody => 'Бесплатна транскрипција у облаку је паузирана.';

  @override
  String get omiProPlanName => 'Omi Pro';

  @override
  String get freeCapProUnlimited => 'Неограничена транскрипција у облаку';

  @override
  String get freeCapProAccuracy => 'Најбоља тачност';

  @override
  String get freeCapProWaiting => 'Транскрибује ваше снимке на чекању';

  @override
  String get planChoiceRowTitle => 'Изаберите како да наставите са транскрипцијом';

  @override
  String get planChoiceRowSubtitle => 'Omi Pro или на овом телефону';

  @override
  String get freeCapPhoneSubtitle => 'Бесплатно. Остаје укључено док се не вратите.';

  @override
  String get transcribingOnThisPhone => 'Транскрипција на овом телефону';

  @override
  String get getPro => 'Узмите Pro';

  @override
  String get unlock => 'Откључај';

  @override
  String get transcribeWith => 'Транскрибуј помоћу';

  @override
  String get omiCloud => 'Omi облак';

  @override
  String get thisPhone => 'Овај телефон';

  @override
  String get onDeviceReady => 'Спремно';

  @override
  String cloudMinutesLeft(int left, int limit, String date) {
    return 'Преостало $left од $limit мин · обнавља се $date';
  }

  @override
  String cloudMinutesAvailable(int minutes) {
    return 'Доступно $minutes минута у облаку';
  }

  @override
  String get switchBack => 'Врати се';

  @override
  String get setUpThisPhone => 'Подесите овај телефон';

  @override
  String get speechRecognition => 'Препознавање говора';

  @override
  String get audioStaysOnPhone => 'Звук остаје на вашем телефону';

  @override
  String onDeviceModelDownloadSize(int size) {
    return 'Преузимање $size MB';
  }

  @override
  String get downloadNow => 'Преузми сада';

  @override
  String get onWifiLater => 'Касније на Wi-Fi';

  @override
  String get conversationWritingSummary => 'Пишемо ваш сажетак…';

  @override
  String get onTheWayServerWork => 'Рад који је пријавио сервер';

  @override
  String get finishNothingToProcess => 'Још нема ничега за обраду.';

  @override
  String get finishStillProcessing => 'Још се обрађује. Појавиће се на почетној.';

  @override
  String get finishBackToHome => 'Назад на почетну';

  @override
  String get conversationSummaryWhenItEnds => 'Резиме када се овај разговор заврши';

  @override
  String get deviceUploadsWaitingOnServer => 'Отпремања која чекају на серверу';

  @override
  String get syncSectionUploaded => 'Отпремљено';

  @override
  String get deviceUploadsWaitingOnServerSubtitle => 'Ваш звук је безбедан на вашем уређају или телефону';

  @override
  String conversationSummaryThrough(String time) {
    return 'Резиме до $time';
  }

  @override
  String get conversationRecentTranscript => 'Недавни препис';

  @override
  String get finishAlreadySaved => 'Већ је сачувано. Наћи ћете га на Почетној.';

  @override
  String get finishAudioNotReceived => 'Звук је још на путу.';

  @override
  String get finishFailedOffline => 'Није успело. Ваш звук је безбедан.';

  @override
  String get finishFailed => 'Није успело. Ваш звук је безбедан.';

  @override
  String get micBlockedCannotRecord => 'За снимање дозволите приступ микрофону.';

  @override
  String get couldNotStartRecording => 'Снимање није могло да почне.';

  @override
  String get restorePurchasesFailed => 'Ваш план није могао да се провери.';

  @override
  String get firmwareCheckFailed => 'Провера ажурирања није успела.';

  @override
  String get conversationStillPublic => 'Још увек је дељен линком.';

  @override
  String get goalSaveFailed => 'Циљ није могао да се сачува.';

  @override
  String get goalDeleteFailed => 'Брисање није успело. Циљ је враћен.';

  @override
  String get goalsLoadFailed => 'Ваши циљеви нису могли да се учитају.';

  @override
  String get missingTargetEndedRecording => 'То снимање је завршено.';

  @override
  String get missingTargetMemory => 'Та успомена више не постоји.';

  @override
  String get missingTargetTask => 'Тај задатак више не постоји.';

  @override
  String get missingTargetConversation => 'Овај разговор није могао да се отвори.';

  @override
  String get couldNotRefreshConversations => 'Освежавање није успело.';

  @override
  String get connectDeviceForOfflineSync => 'За синхронизацију повежите свој Omi.';

  @override
  String get useDifferentAccountMessage => 'Бићете одјављени, а подешавања Omi на овом телефону биће ресетована.';

  @override
  String get rayBanMetaNotFoundAfterSetup => 'Наочаре нису пронађене. Да ли су укључене?';

  @override
  String get couldNotMoveTask => 'Задатак није могао да се помери.';

  @override
  String lockedTasksKept(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Обрисано. Задржани закључани задаци: $count.',
      one: 'Обрисано. Задржан је 1 закључани задатак.',
    );
    return '$_temp0';
  }

  @override
  String get settingNotSaved => 'Та промена није могла да се сачува.';

  @override
  String get couldNotLoadNotificationSettings => 'Ваша подешавања нису могла да се учитају.';

  @override
  String get waitForOmiToFinish => 'Сачекајте да Omi заврши.';

  @override
  String get voiceNoteTooShort => 'Прекратко. Држите притиснуто за снимање.';

  @override
  String get submitAppMissingFields => 'Да бисте послали, додайте назив, опис, слику, категорију и могућност.';

  @override
  String get appSetupNotFinished => 'Подешавање још није завршено.';

  @override
  String get finishNothingKeptTitle => 'Ништа за задржавање';

  @override
  String get submitAppFinishDetails => 'Да бисте послали, попуните горе наведене податке о могућности и ценама.';

  @override
  String get finishNothingNew => 'Још нема ничег новог.';

  @override
  String get takingLongerThanUsual => 'Траје дуже него обично. Наћи ћете га на Почетној.';

  @override
  String get couldNotCheckOnIt => 'Није успела провера. Покушајте поново.';

  @override
  String get upgradeToOpenThisOne => 'За отварање овог разговора пређите на виши план.';

  @override
  String get missingTargetConversationGone => 'Тај разговор је обрисан.';

  @override
  String get cantConnectRightNow => 'Тренутно није могуће повезивање.';

  @override
  String get loadOlderFailed => 'Старије ставке нису могле да се учитају. Додирните да покушате поново.';

  @override
  String listeningWithDuration(String duration) {
    return 'Слуша се · $duration';
  }

  @override
  String get conversationLiveNoEdits => 'Сачекајте да се заврши, па га измените.';

  @override
  String get finishedSummaryReady => 'Резиме је спреман';

  @override
  String get writingSummaryStatus => 'Пише се резиме…';

  @override
  String get stillWorkingOnIt => 'Још увек радимо на томе.';

  @override
  String get deviceReadyToUse => 'Спремно за употребу';

  @override
  String get firmwareUpdateFirmwareTooOld =>
      'Фирмвер вашег уређаја је престар за ово ажурирање. Обратите се подршци за помоћ при ажурирању уређаја.';

  @override
  String get firmwareUpdateAppRequired =>
      'Ово ажурирање фирмвера захтева новију апликацију Omi. Ажурирајте апликацију у продавници апликација, па проверите поново.';

  @override
  String get quietPayerTitle => 'Нема снимака 5 дана';

  @override
  String get quietPayerMessage => 'Проверите свој Omi.';

  @override
  String get quietPayerCheck => 'Провери';

  @override
  String get playManageSubscription => 'Управљај претплатом';

  @override
  String get playBilledByGoogle => 'Наплаћује се преко Google Play-а';

  @override
  String get playPurchasePending => 'Плаћање је на чекању. Omi Pro почиње када га Google Play потврди.';

  @override
  String get playRestoreOtherSignIn =>
      'Ваш Omi Pro је на другом налогу. Пријавите се налогом који сте користили за куповину или се обратите подршци.';

  @override
  String get playRestoreUnavailable => 'Нисмо могли да потврдимо куповину. Покушајте поново или се обратите подршци.';

  @override
  String get playRestoreSwitch => 'Промени налог';

  @override
  String get playRestoreSupport => 'Контактирај подршку';

  @override
  String get playPurchaseOtherAccount => 'Ова куповина на Google Play-у припада другом Omi налогу.';

  @override
  String get playPurchaseNotConfirmed => 'Куповину још нисмо могли да потврдимо. Покушаћемо поново аутоматски.';

  @override
  String get playRenewalTerms =>
      'Аутоматски се обнавља по приказаној цени док не откажете. Управљајте или откажите било када на Google Play-у.';

  @override
  String get playPaidAppUnavailable => 'Није доступно на Android-у';

  @override
  String get pageNotAvailableInApp => 'Ова страница није доступна у апликацији.';

  @override
  String get shopOrderPlacedCheckEmail => 'Поруџбина је послата. Потврду потражите у е-пошти.';

  @override
  String get prepaidCodeOnlyEntry => 'Искористи унапред плаћени код';

  @override
  String get prepaidCodeOnlyDiscountError => 'Овде се могу искористити само у потпуности унапред плаћени кодови.';

  @override
  String get prepaidCodeEntry => 'Имате код?';

  @override
  String get prepaidCodeTitle => 'Искористите код';

  @override
  String get prepaidCodeFieldHint => 'Унесите свој код';

  @override
  String get prepaidCodeRedeem => 'Искористи';

  @override
  String get prepaidCodeRedeemed => 'Код је искоришћен';

  @override
  String prepaidCodeResult(String reason) {
    String _temp0 = intl.Intl.selectLogic(
      reason,
      {
        'invalid': 'Овај код није важећи. Проверите га и покушајте поново.',
        'used': 'Овај код је већ искоришћен.',
        'expired': 'Овај код је истекао.',
        'hasPlan': 'Већ имате план. Ваш код није искоришћен. Искористите га када вам план истекне.',
        'notPrepaid': 'Овај код не може да се искористи овде. Искористите га када изаберете план.',
        'notEligible': 'Овај код не може да се користи на овом налогу.',
        'rateLimited': 'Превише покушаја. Покушајте касније.',
        'other': 'Нешто није у реду. Покушајте поново.',
      },
    );
    return '$_temp0';
  }

  @override
  String get playStripeBilledOnWeb => 'Наплаћује се преко omi.me. Откажите овде у било ком тренутку.';

  @override
  String get playStripeBilledOnWebShort => 'Наплаћује се преко omi.me.';

  @override
  String playStripePlanPaused(String plan) {
    return 'Ваш $plan план је паузиран.';
  }

  @override
  String get firmwareNewestSupportedForDevice => 'Ваш уређај већ користи најновију подржану верзију фирмвера';

  @override
  String get firmwareSyncRecordingsFirstTitle => 'Прво синхронизујте снимке';

  @override
  String get firmwareSyncRecordingsFirstMessage =>
      'Неки снимци се још увек налазе на вашем уређају. Сачекајте да заврше синхронизовање са телефоном, а затим покрените ажурирање.';

  @override
  String get deleteFromServerTitle => 'Обрисати свуда?';

  @override
  String get deleteFromServerMessage =>
      'Овај снимак је отпремљен, али још није транскрибован. Брисањем се трајно брише и копија на Omi серверима, па никада неће бити транскрибован. Ово се не може опозвати.';

  @override
  String get deletedRecordingAlreadyTranscribed =>
      'Већ је транскрибован. Обришите његов разговор да бисте га уклонили.';

  @override
  String get deletedRecordingWillBeProcessed =>
      'Обрада овог снимка ће се наставити. Разговор можеш да избришеш кад се појави.';

  @override
  String get deleteRecordingKeepsConversation =>
      'Брисањем овде уклањаш копију са телефона. Разговори из већ транскрибованих снимака остају.';

  @override
  String get batteryRestartToRefresh => 'Поново покрените Omi да освежите податке';

  @override
  String get transcriptHoldLineHint => 'Притисните и држите ред да именујете ко говори.';

  @override
  String get experimentalDesign => 'Експериментални дизајн';

  @override
  String get experimentalDesignDescription => 'Испробајте нови дизајн пре објављивања.';

  @override
  String get endConversationShort => 'Заврши';

  @override
  String get storageUploadedTitle => 'Већ отпремљено';

  @override
  String get storageUploadedSubtitle => 'Транскрибовано. Уклањањем копије са телефона не губи се ништа.';

  @override
  String get storageFreeUpSpace => 'Ослободи простор';

  @override
  String get storageNotUploadedTitle => 'Још није отпремљено';

  @override
  String get storageNotUploadedWarning => 'Брисањем се овај аудио трајно губи.';

  @override
  String get storageDeleteEverything => 'Обриши све';

  @override
  String storageFreeUpTitle(String duration) {
    return 'Ослободити $duration?';
  }

  @override
  String get storageFreeUpMessage =>
      'Брише копију већ транскрибованог аудио записа са овог телефона. Ваши разговори остају.';

  @override
  String get storageDeletePendingMessage =>
      'Овај аудио није отпремљен, па се не може повратити. Синхронизација се паузира током брисања.';

  @override
  String storageDeleteAllTitle(String duration) {
    return 'Обрисати свих $duration аудио записа?';
  }

  @override
  String storageDeleteAllMessage(String duration) {
    return 'Укључује $duration аудио записа који није отпремљен и не може се повратити. Синхронизација се паузира током брисања.';
  }

  @override
  String get storageDeleteAllUploadedMessage => 'Брише све снимке сачуване на овом телефону. Ваши разговори остају.';

  @override
  String get storageClearStopping => 'Заустављање синхронизације…';

  @override
  String storageClearDeleting(String progress) {
    return 'Брисање… $progress';
  }

  @override
  String get storageClearVerifying => 'Проверава се шта је остало…';

  @override
  String storageClearDone(String duration) {
    return 'Обрисано $duration';
  }

  @override
  String storageClearPartial(String deleted, String remaining) {
    return 'Обрисано $deleted. $remaining није могло да се обрише.';
  }

  @override
  String storageClearOmiUnreachable(String duration) {
    return '$duration је још увек на вашем Omi. Повежите га и покушајте поново.';
  }

  @override
  String get storageClearFailed => 'Није могуће обрисати. Покушајте поново.';

  @override
  String get syncDetailsBeingChecked => 'Резервне копије сачуваних разговора';

  @override
  String get consentPromisesTitle => 'Ваши разговори остају ваши';

  @override
  String get consentPromiseEncrypted => 'Шифровано током преноса и чувања.';

  @override
  String get consentPromiseOpenSource => 'Оми је отвореног кода, па свако може да провери шта ради.';

  @override
  String get consentPromiseDeleteAnytime =>
      'У било ком тренутку можете да обришете било који разговор или све своје податке.';

  @override
  String get consentPromiseNoTraining =>
      'Наши партнери за вештачку интелигенцију не обучавају своје моделе на вашим разговорима.';

  @override
  String get permissionPrimingBlocked => 'Ово је искључено у подешавањима. Тамо га укључите да бисте га користили.';

  @override
  String get permissionPrimingNotificationsTitle => 'Примите подсетнике чим буду спремни';

  @override
  String get permissionPrimingNotificationsBody =>
      'Оми шаље сажетке разговора, подсетнике за задатке и одговоре из ваших апликација. Ово можете да промените у подешавањима у било ком тренутку.';

  @override
  String get permissionPrimingNotificationsCta => 'Дозволи обавештења';

  @override
  String get permissionPrimingNotificationsSample => 'Ваш разговор са Семом: 3 подсетника за слање';

  @override
  String get permissionPrimingLocationTitle => 'Запамтите где су се ствари догодиле';

  @override
  String get permissionPrimingLocationBody =>
      'Omi користи вашу локацију да забележи где су се одвијали разговори и да пружи локалне одговоре у ћаскању (као што су време и места у близини) помоћу вештачке интелигенције и веб-претраге. Ово можете у сваком тренутку променити у Подешавањима.';

  @override
  String get permissionPrimingLocationCta => 'Дозволи приступ локацији';

  @override
  String get permissionPrimingLocationSample => 'Кафа са Семом · Центар града';

  @override
  String get permissionPrimingBackgroundTitle => 'Нека Оми ради у позадини';

  @override
  String get pairingHavingTrouble => 'Имате проблема?';

  @override
  String get pairingHoldCloseTitle => 'Приближите Оми телефону';

  @override
  String get pairingLookingForOmi => 'Тражимо ваш Оми…';

  @override
  String get pairingConnecting => 'Повезивање…';

  @override
  String get pairingConnected => 'Повезано';

  @override
  String get pairingClosedCheckLight => 'Нема светла? Притисните дугме једном да га укључите.';

  @override
  String get pairingClosedCheckCharge => 'И даље нема светла? Пуните га неколико минута.';

  @override
  String get pairingClosedCheckNear => 'Приближите уређај телефону и покушајте поново.';

  @override
  String get pairingPickerClosed => 'Уређај није изабран.';

  @override
  String get pairingReadyTitle => 'Ваш Оми је спреман';

  @override
  String get firstMemoryListeningDevice => 'Слушање преко уређаја Оми';

  @override
  String get firstMemoryListeningPhone => 'Слушање преко телефона';

  @override
  String get firstMemoryMicrophoneNeeded => 'Омију је потребан микрофон да би вас чуо.';

  @override
  String get firstMemoryAllowMicrophone => 'Дозволи микрофон';

  @override
  String get firstMemoryCouldNotStart => 'Оми није могао да почне да слуша. За сада можете да прескочите овај корак.';

  @override
  String get firstMemoryFreeTalkTitle => 'Испричајте Омију како вам је протекла недеља';

  @override
  String get firstMemoryFreeTalkDevice => 'Само причајте. Ваш Оми већ слуша, не треба да притискате ниједно дугме.';

  @override
  String get firstMemoryFreeTalkPhone => 'Само причајте. За сада Оми слуша преко телефона.';

  @override
  String get firstMemoryFreeTalkHints =>
      'На пример: на чему радите, шта волите да радите у слободно време или кога ћете видети ове недеље.';

  @override
  String get firstMemoryTranscriptPlaceholder => 'Ваше речи ће се појављивати овде док говорите.';

  @override
  String get pairingAddDevice => 'Додај уређај';

  @override
  String get pairingAddDeviceHint => 'Укључите уређај и приближите га телефону, па додирните „Додај уређај“.';

  @override
  String get pairingLookingForDevice => 'Тражимо ваш уређај…';

  @override
  String get pairingConnectFailed =>
      'Повезивање није успело. Проверите да ли светло светли црвено и да ли је уређај поред телефона или изаберите други уређај.';

  @override
  String get pairingPickerUnavailable => 'Нисмо могли да започнемо повезивање. Покушајте поново за тренутак.';

  @override
  String get pairingSetupFailed => 'Подешавање није завршено. Држите уређај близу телефона и покушајте поново.';

  @override
  String get deviceOnboardingSkipStep => 'Прескочи овај корак';

  @override
  String get voiceProfileNotesOnTheWay => 'Ваше белешке стижу на почетни екран';

  @override
  String get voiceProfileRecordingInProgress =>
      'Оми тренутно снима разговор. Отворите га на врху екрана Почетна и додирните „Заврши разговор“, па се вратите да научите Оми свом гласу.';

  @override
  String playbackSkipBack(String seconds) {
    return 'Уназад $seconds секунди';
  }

  @override
  String playbackSkipForward(String seconds) {
    return 'Напред $seconds секунди';
  }

  @override
  String speakerTalkTime(String duration) {
    return 'Време говора $duration';
  }

  @override
  String speakerClipPlay(String time) {
    return 'Пусти исечак на $time';
  }

  @override
  String get speakerClipStop => 'Заустави исечак';

  @override
  String playbackSpeedChange(String speed) {
    return 'Промени брзину на $speed';
  }

  @override
  String get deviceCatchUpFromOmi => 'са вашег Омија';

  @override
  String get deviceNotUploading => 'Не отпрема се';

  @override
  String get deviceSafeOnPhone => 'безбедно на овом телефону';

  @override
  String deviceUploadingQueue(String duration) {
    return 'отпрема се $duration';
  }

  @override
  String get onTheWayMovingFromOmi =>
      'Звук се преноси са вашег Омија на овај телефон. Разговори се појављују чим стигну.';

  @override
  String get uploadsNotGoingThrough => 'Отпремање не успева';

  @override
  String uploadsSafeOnPhone(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Снимци су безбедни на овом телефону. Број снимака: $count. Оми аутоматски наставља да покушава.',
      one: '1 снимак је безбедан на овом телефону. Оми аутоматски наставља да покушава.',
    );
    return '$_temp0';
  }

  @override
  String get syncDetailsCouldNotUpload => 'Није отпремљено';

  @override
  String get localAudioKeepRecent => 'Последњих 7 дана';

  @override
  String get localAudioKeepAlways => 'Увек';

  @override
  String get localAudioKeepRecentSubtitle => 'Недавни разговори се одмах пуштају. До 2 GB.';

  @override
  String get localAudioKeepAlwaysSubtitle => 'Сви снимци остају на овом телефону.';

  @override
  String get syncCardNoNewRecordings => 'Нема нових снимака за синхронизацију';

  @override
  String get deviceAlsoCatchingUp => 'преноси се и са вашег Омија';

  @override
  String localAudioKeepDays(int days) {
    return '$days дана';
  }

  @override
  String get localAudioKeepUntilDeleted => 'Док их не обришете';

  @override
  String get localAudioKeepCurrentSubtitle => 'Ваша тренутна поставка. Изаберите опцију испод да бисте је променили.';

  @override
  String get localAudioKeepRecentConfirmTitle => 'Задржати само последњих 7 дана?';

  @override
  String get localAudioKeepRecentConfirmMessage =>
      'Звук старији од 7 дана биће уклоњен са овог телефона. Разговори остају, као и звук који Оми чува у облаку.';

  @override
  String get localAudioKeepRecentConfirmAction => 'Уклони старији звук';

  @override
  String homeLockedTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Снимци на чекању: $count',
      one: '1 снимак на чекању',
    );
    return '$_temp0';
  }

  @override
  String get homeLockedSubtitle => 'Безбедно сачувано · откључајте да бисте прочитали';

  @override
  String get homeLockedSubtitleNoPlans => 'На сигурном · обрада је паузирана';

  @override
  String homeOlderNotesTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Старије белешке: $count',
      one: '1 старија белешка',
    );
    return '$_temp0';
  }

  @override
  String get homeOlderNotesSubtitle => 'Старије од 30 дана · није избрисано';

  @override
  String get olderNotesTitle => 'Старије од 30 дана';

  @override
  String get olderNotesPlan => 'Бесплатни план приказује белешке из последњих 30 дана. Pro поново приказује старије.';

  @override
  String get freeHistoryNoticeTitle => 'За старије белешке биће потребан Pro';

  @override
  String freeHistoryNoticeBody(String date, int days, String page) {
    return 'Од $date бесплатни план приказује белешке из последњих $days дана. Старије белешке су сакривене, а не избрисане. Pro поново приказује све. Све можете извести у било ком тренутку у подешавањима, у одељку „$page“.';
  }

  @override
  String olderNotesSafe(String page) {
    return 'Ништа није избрисано. Све можете извести у подешавањима, у одељку „$page“.';
  }

  @override
  String get homeTakingLonger => 'Траје дуже него обично';

  @override
  String get homeFinishingOpensWhenReady => 'Отвориће се чим буде спреман';

  @override
  String get activityOnThisPhone => 'На овом телефону';

  @override
  String activityUnlinkedRecordings(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          'Нисмо успели да утврдимо са ког налога је направљено $count снимака на овом телефону. Остају на телефону.',
      many: 'Нисмо успели да утврдимо са ког налога је направљено $count снимака на овом телефону. Остају на телефону.',
      few: 'Нисмо успели да утврдимо са ког налога су направљена $count снимка на овом телефону. Остају на телефону.',
      one: 'Нисмо успели да утврдимо са ког налога је направљен $count снимак на овом телефону. Остаје на телефону.',
    );
    return '$_temp0';
  }

  @override
  String activityOnThisPhoneSummary(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count снимака, сачуваних само на овом телефону',
      one: '1 снимак, сачуван само на овом телефону',
    );
    return '$_temp0';
  }

  @override
  String get activityTranscribeAll => 'Транскрибуј све';

  @override
  String homeRowCouldNotFinish(String title) {
    return 'Није било могуће завршити „$title“';
  }

  @override
  String get homeRowCouldNotFinishUntitled => 'Није било могуће завршити разговор';

  @override
  String get homeRecordingCouldNotSend => 'Није било могуће послати снимак';

  @override
  String get cancelCheckMyOmi => 'Провери мој Omi';

  @override
  String get firstMemoryKeepTalking => 'Наставите да говорите…';

  @override
  String get firstMemoryGotYourVoice => 'Глас је препознат';

  @override
  String paywallTrialPerMonth(String price) {
    return '$price/мес.';
  }

  @override
  String paywallTrialSavePercent(int percent) {
    return 'Уштедите $percent%';
  }

  @override
  String get deviceOnboardingEndConversationSaved => 'Сачувано. Започет је нови разговор.';

  @override
  String get deviceOnboardingDoubleTapMute => 'Искључи / Укључи звук';

  @override
  String get pairingWakeStepPress => 'Притисните дугме и држите га док Omi не завибрира.';

  @override
  String get pairingWakeStepLight =>
      'Потражите црвено светло, које непрекидно светли или трепће. Црвено значи да је уређај укључен и спреман за упаривање. Већ светли црвено? Спремни сте.';

  @override
  String get pairingWakeStepClose => 'Држите га поред телефона, па додирните Настави.';

  @override
  String get pairingChooseDifferentDevice => 'Изаберите други уређај';

  @override
  String get pairingStillConnecting =>
      'Још се повезује… Проверите да ли светло светли црвено и да ли је уређај тик уз телефон.';

  @override
  String get pairingSwitchingDevice => 'Прекидамо ову везу…';

  @override
  String get pairingHelpTitle => 'Помоћ при упаривању';

  @override
  String get pairingHelpLightTitle => 'Шта значи светло';

  @override
  String get pairingHelpLightRed => 'Црвено: укључен и спреман за упаривање';

  @override
  String get pairingHelpLightBlinking => 'Трепћуће црвено: укључен и чека да телефон подеси сат';

  @override
  String get pairingHelpLightBlue => 'Плаво: повезан са телефоном';

  @override
  String get pairingHelpLightOff =>
      'Нема светла: уређај је искључен или је батерија празна. Пуните га неколико минута.';

  @override
  String get pairingHelpPowerTitle => 'Укључивање и искључивање';

  @override
  String get pairingHelpTurnOn => 'Укључивање: притисните дугме и држите га док Omi не завибрира.';

  @override
  String get pairingHelpTurnOff => 'Искључивање: држите дугме 3 секунде.';

  @override
  String get pairingHelpWaitAfterOff =>
      'Управо сте га искључили? Сачекајте неколико секунди пре него што га поново укључите.';

  @override
  String get pairingHelpStillTitle => 'Још увек се не повезује?';

  @override
  String get pairingHelpKeepClose => 'Држите Omi тик уз телефон, а Bluetooth нека буде укључен.';

  @override
  String get pairingHelpRestart => 'Искључите и поново укључите Omi, па покушајте поново.';

  @override
  String get pairingHelpOtherDevices => 'Користите други уређај? Погледајте све подржане уређаје';

  @override
  String get connectClaudeTitle => 'Повежи Claude';

  @override
  String get connectClaudeStepCopy => 'Копирамо везу до Omi сервера';

  @override
  String get connectClaudeStepAdd => 'Налепи је у прилагођени конектор';

  @override
  String get connectClaudeStepApprove => 'Додирни Додај, затим Повежи и пријави се на Omi';

  @override
  String get connectClaudeStepRoutine => 'Назови га Omi и налепи оно што смо копирали';

  @override
  String get connectClaudeStepApi => 'Додирни API, затим Направи';

  @override
  String get connectClaudeStepToken => 'Копирај токен, врати се и налепи га';

  @override
  String get connectClaudePasteEmpty => 'Нема шта да се налепи. Прво копирај у Claude-у.';

  @override
  String get connectClaudeTokenMissing => 'То није токен. Копирај га у Claude-у и налепи овде.';

  @override
  String get connectClaudeRejected => 'Claude није прихватио тај токен. Направи нови у Claude-у и налепи га.';

  @override
  String get connectClaudeStepLink => 'Додирни Готово, копирај API везу, врати се и налепи је';

  @override
  String get connectClaudeLinkMissing => 'То није API веза. Копирај је у Claude-у и налепи овде.';

  @override
  String get connectClaudeOpen => 'Копирај везу и отвори Claude';

  @override
  String get disconnectClaude => 'Прекини везу са Claude-ом';

  @override
  String get disconnectClaudeQuestion => 'Прекинути везу са Claude-ом?';

  @override
  String get disconnectClaudeMessage =>
      'Claude више неће моћи да приступа твојим Omi успоменама, разговорима или задацима.';

  @override
  String connectClaudeClientIdHint(String clientId) {
    return 'Ако Claude затражи OAuth Client ID, унеси $clientId, а тајну клијента остави празном.';
  }

  @override
  String get connectAiPromptGearHint => 'Повежи ChatGPT, Claude или своје агенте било када у Подешавањима.';

  @override
  String get recapNotifyTitle => 'Твој дневни преглед је спреман';

  @override
  String get recapNotifyBody =>
      'Omi даје резиме твог дана: најважнији тренуци, одлуке и задаци. Укључи обавештења да би добио сваки резиме чим буде спреман.';

  @override
  String get recapNotifyAllow => 'Укључи обавештења';

  @override
  String get livePreviewLiveTextReason => 'Гледајте како се ваше речи појављују док говорите.';

  @override
  String paywallTrialFirstChargeOn(String date) {
    return 'Ако почнете данас, прва наплата око $date';
  }

  @override
  String get storageDeleteFromPhone => 'Обриши са овог телефона';

  @override
  String get storageDeleteFromOmi => 'Обриши са вашег Omi';

  @override
  String storageDeletePhoneTitle(String duration) {
    return 'Обрисати $duration са овог телефона?';
  }

  @override
  String storageDeleteOmiTitle(String duration) {
    return 'Обрисати $duration са вашег Omi?';
  }

  @override
  String get pairingYourDevices => 'Ваши уређаји';

  @override
  String get pairingYourDevicesHint => 'Додирните уређај који желите да повежете.';

  @override
  String get pairingDeviceNearby => 'У близини';

  @override
  String get pairingDeviceNotNearby => 'Није у близини';

  @override
  String get pairingDeviceChecking => 'Провера…';

  @override
  String get pairingDeviceCurrent => 'Тренутни уређај';

  @override
  String get pairingDeviceCouldNotConnect => 'Повезивање није успело';

  @override
  String get pairingDeviceOptions => 'Опције уређаја';

  @override
  String get pairingRemoveDevice => 'Уклони из Omi';

  @override
  String get pairingRemoveDeviceFailed =>
      'Није могуће уклонити овај уређај. Покушајте поново или га уклоните у Подешавања > Omi > Додатна опрема.';

  @override
  String get pairingPairNewDevice => 'Упари нови уређај';

  @override
  String get pairingNewDeviceHint =>
      'Већ сте повезивали уређај? Изаберите га изнад. Нови уређај укључите и држите близу телефона.';

  @override
  String get voiceSetupTitle => 'Научите Omi да препознаје гласове';

  @override
  String voiceSetupProgress(int done, int total) {
    return '$done/$total завршено';
  }

  @override
  String get voiceSetupReadyTitle => 'Препознавање гласа је укључено';

  @override
  String voiceSetupReadyCount(int count, int total) {
    return 'Гласови које Omi препознаје: $count/$total';
  }

  @override
  String get voiceSetupOwnVoice => 'Ваш глас';

  @override
  String get voiceSetupOwnVoiceDone => 'Omi препознаје ваш глас';

  @override
  String get voiceSetupOwnVoiceTodo => 'Тако вас Omi никада неће помешати с неким другим';

  @override
  String get voiceSetupCloudAudio => 'Аудио у облаку';

  @override
  String get voiceSetupCloudAudioDone => 'Снимци се чувају како би Omi могла да учи из њих';

  @override
  String get voiceSetupCloudAudioTodo => 'Omi учи гласове из сачуваних снимака';

  @override
  String get voiceSetupRemember => 'Запамтите гласове особа које означите';

  @override
  String get voiceSetupRememberDone => 'Omi чува кратак узорак гласа сваке особе коју означите';

  @override
  String get voiceSetupRememberTodo => 'Omi чува кратак узорак гласа када некога означите';

  @override
  String get voiceSetupTurnOn => 'Укључите';

  @override
  String get voiceSetupTeach => 'Научите Omi';

  @override
  String voiceBlockerRememberDetail(String name) {
    return 'Укључите чување гласова како би Omi следећи пут препознала особу $name.';
  }

  @override
  String get voiceBlockerCloudTitle => 'Аудио у облаку је искључен';

  @override
  String voiceBlockerCloudDetail(String name) {
    return 'Omi учи гласове из сачуваних снимака. Укључите аудио у облаку како би Omi препознала особу $name.';
  }

  @override
  String get voiceNotSaved => 'Глас није сачуван';

  @override
  String get personVoiceSection => 'Глас';

  @override
  String personVoiceRecognized(String name) {
    return 'Omi препознаје глас особе $name';
  }

  @override
  String personVoiceLearning(String name) {
    return 'Omi учи глас особе $name…';
  }

  @override
  String get personVoiceNoSample => 'Још нема узорка гласа';

  @override
  String personVoiceNoSampleDetail(String name) {
    return 'Означите особу $name у разговору и Omi ће сачувати кратак узорак њеног гласа.';
  }

  @override
  String personVoiceNeedsSeconds(int seconds, String name) {
    return 'Још око $seconds с јасног говора од $name биће довољно.';
  }

  @override
  String confidenceNextVoiceSetup(String name) {
    return 'Omi је потребан и узорак гласа особе $name. Прво довршите подешавање гласа у одељку Особе.';
  }

  @override
  String confidenceNextVoiceLabel(String name) {
    return 'Omi је потребан и узорак гласа особе $name. Означите је у разговору.';
  }

  @override
  String peopleDeletePartial(int deleted, int total) {
    return 'Није могуће обрисати све: обрисано $deleted/$total. Покушајте поново за остатак.';
  }

  @override
  String get voiceProfileEndToTeach =>
      'Omi тренутно снима разговор. Завршите га, па ће га Omi сачувати као и обично, а затим слушати ваш глас.';

  @override
  String get voiceProfileEndAndTeach => 'Завршите разговор и научите Omi';

  @override
  String get voiceProfileOmiPaused => 'Ваш Omi је паузиран. Наставите снимање да бисте научили Omi свом гласу.';

  @override
  String get voiceProfileCouldNotResume => 'Није могуће наставити снимање. Покушајте поново.';

  @override
  String get voiceProfileCouldNotEnd => 'Није могуће завршити разговор. Покушајте поново.';

  @override
  String get voiceSetupReadyEmpty =>
      'Изговорите нечије име током разговора и Omi ће научити да препознаје глас те особе';

  @override
  String get storageOnThisPhone => 'На овом телефону';

  @override
  String get storageOnYourOmi => 'На вашем Omi';

  @override
  String storageOnPhoneAndOmi(String phone, String device) {
    return 'На овом телефону $phone · На вашем Omi $device';
  }

  @override
  String storageDeletePendingTitle(String duration) {
    return 'Обрисати $duration аудио записа?';
  }

  @override
  String phoneKeptAudioTitle(String duration) {
    return '$duration на телефону';
  }

  @override
  String get phoneKeptAudioSubtitle =>
      'Omi је ово задржао на вашем телефону. Ваш телефон га бесплатно преписује током пуњења.';

  @override
  String get phoneKeptAudioTranscribing => 'Транскрипција на овом телефону…';

  @override
  String get phoneKeptAudioSettingUp => 'Припрема транскрипције на телефону';

  @override
  String get phoneKeptAudioWaitingForWifi => 'Повежите се на Wi-Fi да бисте подесили транскрипцију на телефону';

  @override
  String get phoneKeptAudioUnsupported =>
      'Овај телефон не може да преписује на уређају. Надоградите на Omi Pro за препис у облаку.';

  @override
  String get processOnPhoneNow => 'Препиши на овом телефону';

  @override
  String get useThisMonthsMinutes => 'Искористи минуте за овај месец';

  @override
  String get phoneKeptUploadStarted => 'Отпремање уз коришћење минута за овај месец';

  @override
  String cloudHeldAudioTitle(String duration) {
    return '$duration на чекању';
  }

  @override
  String get heldAudioWaitingTitle => 'Чека на обраду';

  @override
  String get heldAudioWaitingStatus => 'Чека на обраду';

  @override
  String get heldAudioKeptNotice => 'Сачувано на вашем телефону. Наши сервери га чувају 60 дана.';

  @override
  String get heldAudioUpgradeToProcess => 'Надоградите за тренутну обраду';

  @override
  String get cloudHeldAudioBody => 'Обрада сада користи минуте за овај месец, почевши од најновијих снимака.';

  @override
  String get cloudHeldAudioProcessing => 'Обрада';

  @override
  String heldProcessStarted(String duration) {
    return 'Обрађује се $duration';
  }

  @override
  String heldProcessPartial(String processed, String left) {
    return 'Обрађује се $processed. За $left није било довољно минута овог месеца.';
  }

  @override
  String get heldProcessNoMinutes => 'Нема више минута за овај месец';

  @override
  String get heldProcessNothingWaiting => 'Ништа не чека на обраду';

  @override
  String get onDeviceChargingOnly => 'Преузимај само док се телефон пуни';

  @override
  String get onDeviceModelChoice => 'Модел';

  @override
  String get onDeviceModelChoiceBody => 'Сваки модел подржава различите језике. Преузима се само модел који користиш.';

  @override
  String get onDeviceModelAuto => 'Аутоматски';

  @override
  String onDeviceModelAutoValue(String model) {
    return 'Аутоматски ($model)';
  }

  @override
  String onDeviceModelAutoBody(String model) {
    return 'Бира модел према језику транскрипције. Код тебе се користи $model.';
  }

  @override
  String get onDeviceModelParakeetBody =>
      '25 европских језика, укључујући енглески, шпански, француски, немачки, италијански, португалски, пољски, холандски, руски и украјински.';

  @override
  String get onDeviceModelSenseVoiceBody => 'Кинески, кантонски, јапански, корејски и енглески.';

  @override
  String get onDeviceModelWhisperSmallBody =>
      'Скоро 100 језика. Користи овај модел када остали не подржавају твој језик.';

  @override
  String get onDeviceModelWhisperBaseBody => 'Скоро 100 језика. Мањи је и бржи, али мање прецизан.';

  @override
  String get onDeviceModelLowMemory =>
      'Овај телефон има мање од 6 GB меморије, па користи Whisper base уместо већих модела.';

  @override
  String get onDeviceModelSwitchTitle => 'Променити модел за препознавање говора?';

  @override
  String onDeviceModelSwitchMessage(String model, String size) {
    return 'Тренутни модел ће бити обрисан са овог телефона, а $model ($size) ће бити преузет.';
  }

  @override
  String get onDeviceModelSwitch => 'Промени';

  @override
  String get firmwareBatteryNeedsCharger => 'Ставите Omi на пуњач за ажурирање. Очитавање батерије можда је застарело.';

  @override
  String get pairingDeviceStillConnecting => 'Још увек се повезује · држите га уз телефон';

  @override
  String get pairingDeviceTapToRetry => 'Додирните да покушате поново';

  @override
  String get pairingStopConnecting => 'Зауставите повезивање';

  @override
  String pairingNotNearbyCount(int count) {
    return 'Нису у близини ($count)';
  }

  @override
  String get recapRecordedTitle => 'Време снимања';

  @override
  String get recapRecordedExplainer => 'Снимљени говор у разговорима овог прегледа.';

  @override
  String get recapScreenTimeTitle => 'Време пред екраном';

  @override
  String get recapScreenTimeExplainer => 'Из Omi за Mac. Паузе дуже од 5 минута се не рачунају.';

  @override
  String get recapNoMemories => 'Нема нових успомена у овом прегледу.';

  @override
  String get recapNoTasks => 'Нема нових задатака у овом прегледу.';

  @override
  String get newOwnerOfferTitle => 'Пре него што одете';

  @override
  String get newOwnerOfferSubtitle => 'Узмите прву годину Omi Pro по једнократној цени за нове власнике.';

  @override
  String get newOwnerOfferPeriod => 'за прву годину';

  @override
  String newOwnerOfferThen(String regular) {
    return 'Затим $regular/година. Откажите било када.';
  }

  @override
  String newOwnerOfferEnds(String date) {
    return 'Понуда истиче $date';
  }

  @override
  String get newOwnerOfferCta => 'Искористите понуду';

  @override
  String newOwnerOfferFinePrint(String price, String regular) {
    return 'Данас се наплаћује $price. Обнавља се по цени од $regular/година, осим ако не откажете у „Подешавања > План и употреба“.';
  }

  @override
  String newOwnerOfferRowMinutesMeta(String price, String date) {
    return 'Прва година Pro за $price до $date';
  }

  @override
  String get newOwnerOfferLastDayTitle => 'Последњи дан цене за нове власнике';

  @override
  String newOwnerOfferLastDayMeta(String price, String date) {
    return 'Цена од $price за прву годину Pro истиче $date';
  }

  @override
  String get connectAgentAdd => 'Додај агента';

  @override
  String get connectAgentAddTitle => 'Додај агента';

  @override
  String get connectAgentAddHint => 'Claude Code, Codex, мој асистент…';

  @override
  String get connectAgentAddNameEmpty => 'Унесите назив за агента.';

  @override
  String connectAgentAddNameTooLong(int max) {
    return 'Користите највише $max знакова.';
  }

  @override
  String get connectAgentAddNameReserved => 'Користите назив без „(Omi app)“.';

  @override
  String connectAgentAddNameTaken(String name) {
    return 'Већ сте повезали агента по имену $name. Отворите га са списка.';
  }

  @override
  String get connectAgentKeyCopiedNote =>
      'Кључ је копиран. Налепите га само у тајни сеф вашег агента, а затим очистите клипборд.';

  @override
  String get connectAgentCopyKeyQuestion => 'Копирати сам кључ?';

  @override
  String connectAgentCopyKeyMessage(String name) {
    return 'Свако са овим кључем може читати ваше Omi успомене и разговоре док га не опозовете. Налепите га само у тајни сеф агента $name, никад у чат.';
  }

  @override
  String get connectAgentCopyKey => 'Копирај кључ';

  @override
  String get connectAgentKeyWhat => 'Кључ';

  @override
  String disconnectAgentQuestion(String name) {
    return 'Прекинути везу са $name?';
  }

  @override
  String get connectMuseStepPrompt => 'Налепите подстицај у Muse';

  @override
  String get connectMuseStepClientId => 'Унесите ID клијента Omi';

  @override
  String get connectMuseStepApprove => 'Отворите линк и пријавите се на Omi';

  @override
  String get connectMuseCopyClientId => 'Копирај ID клијента';

  @override
  String get connectMuseClientIdWhat => 'ID клијента';

  @override
  String get homeAgentCardTitle => 'Повежи AI алате које већ користиш са Omi';

  @override
  String get onboardingAiToolsTitle => 'Који AI користите?';

  @override
  String get onboardingAiToolsOther => 'Друго';

  @override
  String get moreAgents => 'Још агената';

  @override
  String get moreApps => 'Још апликација';

  @override
  String get connectAgentAgents => 'Агенти';

  @override
  String get connectAgentWaitingToConnect => 'Чека на повезивање';

  @override
  String get connectAgentLinkOnce => 'Линк ради само једном и истиче за 1 сат.';

  @override
  String get connectAgentNewLinkShort => 'Нови линк';

  @override
  String get onboardingAiToolsNone => 'Не користим AI алате';

  @override
  String get onboardingAiToolsPick => 'Изабери један да га повежеш са Omi.';

  @override
  String get deviceLinkNotConnected => 'Није повезан';

  @override
  String deviceLinkNotConnectedSince(String time) {
    return 'Није повезан од $time';
  }

  @override
  String deviceLinkNotNearby(String device) {
    return '$device није у близини';
  }

  @override
  String get deviceLinkNotNearbyHint => 'Приблизите га или проверите да ли је напуњен';

  @override
  String get yourDaysTitle => 'Ваши дани';

  @override
  String get yourDaysPreviousWeek => 'Претходна недеља';

  @override
  String get yourDaysNextWeek => 'Следећа недеља';

  @override
  String get yourDaysPreviousMonth => 'Претходни месец';

  @override
  String get yourDaysNextMonth => 'Следећи месец';

  @override
  String get yourDaysLoadFailed => 'Учитавање ваших дана није успело';

  @override
  String get yourDaysCountsPartial => 'Неки разговори могу недостајати у овим бројањима';

  @override
  String get yourDaysAskAboutWeek => 'Питај за ову недељу';

  @override
  String get yourDaysTodaySoFar => 'Данас за сада';

  @override
  String yourDaysRecapTonight(String time) {
    return 'вечерашње резиме у $time';
  }

  @override
  String get yourDaysNoRecapYet => 'Још нема резимеа';

  @override
  String get yourDaysWriteRecap => 'Напиши резиме';

  @override
  String get yourDaysWriting => 'Писање…';

  @override
  String get yourDaysNothingRecorded => 'Ништа није снимљено';

  @override
  String get yourDaysLight => 'Мало';

  @override
  String get yourDaysBusy => 'Много';

  @override
  String yourDaysDayCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Дана: $count',
      one: '1 дан',
    );
    return '$_temp0';
  }

  @override
  String get yourDaysSummarize => 'Резимирај ове дане';

  @override
  String get yourDaysAsk => 'Питај за њих';

  @override
  String get yourDaysSeeConversations => 'Погледај разговоре';

  @override
  String yourDaysSummarizePrompt(String range) {
    return 'Резимирај моје дане ($range): шта се десило, шта је одлучено и шта је још отворено.';
  }

  @override
  String get activityLogTitle => 'Дневник активности';

  @override
  String get activityLogChangesTitle => 'Измене које је начинио Omi';

  @override
  String get activityLogHistoryTitle => 'Историја обраде';

  @override
  String get activityLogHistoryEmpty => 'Ништа за приказ';

  @override
  String get activityLogAllChanges => 'Све измене';

  @override
  String activityLogTidiedPeople(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Сређене особе: $count',
      one: 'Сређена 1 особа',
    );
    return '$_temp0';
  }

  @override
  String activityLogChangedMemories(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Ажуриране успомене: $count',
      one: 'Ажурирана 1 успомена',
    );
    return '$_temp0';
  }

  @override
  String activityLogChangedTasks(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Ажурирани задаци: $count',
      one: 'Ажуриран 1 задатак',
    );
    return '$_temp0';
  }

  @override
  String activityLogFixedTerms(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Исправљене правописне грешке: $count',
      one: 'Исправљена 1 правописна грешка',
    );
    return '$_temp0';
  }

  @override
  String activityLogChangedConversations(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Ажурирани разговори: $count',
      one: 'Ажуриран 1 разговор',
    );
    return '$_temp0';
  }

  @override
  String activityLogMadeChanges(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Начинене измене: $count',
      one: 'Начинена 1 измена',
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
      other: 'Dream је средио особе: $count',
      one: 'Dream је средио 1 особу',
    );
    return '$_temp0';
  }

  @override
  String dayPageDreamChanges(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Dream је начинио измене: $count',
      one: 'Dream је начинио 1 измену',
    );
    return '$_temp0';
  }

  @override
  String phoneOnlyCardTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Снимци само на овом телефону: $count',
      one: '1 снимак само на овом телефону',
    );
    return '$_temp0';
  }

  @override
  String phoneOnlySendBefore(String date) {
    return 'Пошаљи пре $date';
  }

  @override
  String get phoneOnlyTapToTryAgain => 'Додирните да покушате поново';

  @override
  String get phoneOnlyRecordingPaused => 'Снимање је паузирано';

  @override
  String get phoneOnlySheetTitle => 'Само на овом телефону';

  @override
  String get phoneOnlySheetBody => 'Omi може да транскрибује аудио стар до 60 дана.';

  @override
  String phoneOnlyDaysLeft(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Преостало дана: $count',
      one: 'Преостао је 1 дан',
      zero: 'Последњи дан',
    );
    return '$_temp0';
  }

  @override
  String get phoneOnlyTranscribeAll => 'Транскрибуј све';

  @override
  String get phoneOnlyTranscribeBoth => 'Транскрибуј оба';

  @override
  String get phoneOnlyRemindLater => 'Подсети ме за 3 дана';

  @override
  String get phoneOnlySaveAudio => 'Сачувај аудио';

  @override
  String get phoneOnlySaveAll => 'Сачувај све';

  @override
  String get phoneOnlySaveFailed => 'Не могу да сачувам аудио.';

  @override
  String get phoneOnlyTooOld => 'Престар за транскрипцију';

  @override
  String get yourDaysAskWeekDraft => 'Резимирај ову недељу';

  @override
  String get yourDaysAskDaysDraft => 'Резимирај ове дане';

  @override
  String activityLogMoreChanges(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'још $count',
      one: 'још 1',
    );
    return '$_temp0';
  }

  @override
  String get connectAgentIntroTitle => 'Повежите Omi са својим AI агентима';

  @override
  String get onboardingAiToolsMemoryTitle => 'Дајте својој вештачкој интелигенцији памћење';

  @override
  String get onboardingAgentExample1 => 'Прија тражи фактуру за Халворсена до четвртка. Да је припремим?';

  @override
  String get onboardingAgentExample2 => 'Марко жели позив о ценама у уторак у 10. Да пошаљем позивницу?';

  @override
  String get onboardingAgentExample3 =>
      'Дана каже да обнова зависи од поправке увођења корисника. Да саставим одговор?';

  @override
  String get onboardingAgentExample4 => 'Лена каже да је скуп тима премештен у Ешвил. Да променим резервацију хотела?';

  @override
  String get onboardingAgentExample5 => 'Џуну треба безбедносни упитник пре позива са Акмеом. Да кренем с попуњавањем?';

  @override
  String get onboardingAgentExample6 => 'Инес каже да одбор тражи број одлазака клијената, а не приход. Да прерадим?';

  @override
  String get onboardingAgentExample7 => 'Том је ваш састанак удвоје померио за среду. Прво тражи нацрт плана.';

  @override
  String get onboardingAgentExample8 => 'Кенџи до 14. тражи само пет кандидата за интервју. Да направим ужи избор?';

  @override
  String get onboardingAgentExample9 => 'Бен после позива очекује ваш одговор о цени пилота. Да га саставим?';

  @override
  String get onboardingAgentExample10 => 'Росином тиму треба писани план миграције пре прегледа у понедељак.';

  @override
  String get onboardingAgentExample11 => 'Мији је рођендан у суботу. Поменула је плаву јакну. Да је потражим?';

  @override
  String get onboardingAgentExample12 => 'Бака у јуну пуни 90. Да вас подсетим да је позовете те недеље?';

  @override
  String get onboardingAgentExample13 => 'Јона за рођендан жели комплет за склапање црвеног робота. Да га потражим?';

  @override
  String get onboardingAgentExample14 => 'Кеико наступа у четвртак у 18. Да померим ваш позив у исто време?';

  @override
  String get onboardingAgentExample15 => 'Равијева сестра долази у петак. Желите ли идеје за вечеру за четворо?';

  @override
  String get onboardingAgentExample16 => 'Годишњица вам је 14. Поменули сте да Марен жели грамофон.';

  @override
  String get onboardingAgentExample17 => 'Хана тражи ваш рецепт за стартер за кисело тесто. Да јој га пошаљем?';

  @override
  String get onboardingAgentExample18 => 'Мама у априлу пуни 60. Да почнем да планирам пут у Кјото?';

  @override
  String get onboardingAgentExample19 => 'Обећали сте Нур слике с Бајрама. Да их пошаљем сада?';

  @override
  String get onboardingAgentExample20 => 'Дев слеће у петак у 9.40. Да убележим да идете по њега?';

  @override
  String get onboardingAgentExample21 => 'Водоинсталатер долази у уторак од 8 до 12. Да резервишем преподне?';

  @override
  String get onboardingAgentExample22 => 'Механичар каже да кочнице коштају 640 \$ и да је рок март. Да вас подсетим?';

  @override
  String get onboardingAgentExample23 => 'Гђа Окафор каже да је рок за образац за излет у понедељак. Да вас подсетим?';

  @override
  String get onboardingAgentExample24 => 'Кирија расте на 1.850 \$ од 1. фебруара. Да проверим датум обавештења?';

  @override
  String get onboardingAgentExample25 => 'Понестало вам је јаја и овсеног млека. Да додам обоје на списак?';

  @override
  String get onboardingAgentExample26 => 'Службеник каже да вам пасош истиче у мају. Да покренем обнову?';

  @override
  String get onboardingAgentExample27 => 'Клавир је одсад четвртком у 16.15. Да померим време кад идете по Мају?';

  @override
  String get onboardingAgentExample28 => 'Бисквит треба да прими вакцину 3. марта. Да закажем код ветеринара?';

  @override
  String get onboardingAgentExample29 => 'Служба за дозволе петком ради до 16. Да одете у четвртак?';

  @override
  String get onboardingAgentExample30 => 'Рачуновођа тражи рачуне до 31. јануара. Да направим фасциклу?';

  @override
  String get onboardingAgentExample31 => 'Желите да учите португалски. Да одвојим 10 минута дневно?';

  @override
  String get onboardingAgentExample32 => 'Кажете да је рамен у Петој најбољи у граду. Место је сачувано.';

  @override
  String get onboardingAgentExample33 => 'Трипут сте ове недеље поменули маратон. Желите ли план тренинга?';

  @override
  String get onboardingAgentExample34 => 'Троје је препоручило исту књигу о Кјоту. На вашем је списку за читање.';

  @override
  String get onboardingAgentExample35 => 'Рекли сте да ћете узвратити тати позив. Да одвојим 20 минута у недељу?';

  @override
  String get onboardingAgentExample36 => 'Ваша идеја из шетње до куће је сачувана: мала библиотека у предворју.';

  @override
  String get onboardingAgentExample37 => 'У четвртак желите да питате Мају за посао. Да припремим белешке за разговор?';

  @override
  String get onboardingAgentExample38 => 'Сажетак предавања: три главне идеје и ваше питање. Желите ли га?';

  @override
  String get onboardingAgentExample39 => 'За вечером сте рекли да је Лисабон био 2019, а не 2018. Да проверим?';

  @override
  String get onboardingAgentExample40 => 'У шетњи сте Џен обећали рецепт. Да га пошаљем сада?';

  @override
  String get onboardingAgentExample41 => 'Ћерка је трипут питала о Месецу. Желите ли одговор прилагођен деци?';

  @override
  String get onboardingAgentExample42 => 'Извођача сте назвали „онај с комбијем“. Желите ли његов број?';

  @override
  String get onboardingAgentExample43 =>
      'У ходнику сте рекли: „Да се вратимо буџету у четвртак.“ Да упишем у календар?';

  @override
  String get onboardingAgentExample44 => 'Планирали сте 5 км у суботу. И даље важи? Да вас подсетим у 6.30?';

  @override
  String get onboardingAgentExample45 => 'Рекли сте Ани да пут у Берлин отпада. Да откажем резервацију хотела?';

  @override
  String get onboardingAgentExample46 => 'Тајландски ресторан се затвара у 22. Сад је 21.40. Да их позовем?';

  @override
  String get onboardingAgentExample47 => 'Поменули сте да босиљак вене. Да вас подсетим да га залијете?';

  @override
  String get homeListeningHintMessage => 'Причајте као и обично. Резиме се појави неколико минута након што завршите.';

  @override
  String get homeSampleConversationTitle => 'Ваш први дан са Omi';

  @override
  String get homeSampleConversationLabel => 'Пример';

  @override
  String get homeSampleConversationSummary =>
      'Стоматолошка ординација мора да помери ваше чишћење зуба са четвртка. Понудили су петак у 10 и задржаће термин ако их позовете до среде.';

  @override
  String get homeSampleConversationTask => 'Позвати стоматолошку ординацију до среде и потврдити петак у 10';

  @override
  String get homeSampleConversationLine1 =>
      'Добар дан, овде стоматолошка ординација. Морамо да померимо ваше чишћење у четвртак.';

  @override
  String get homeSampleConversationLine2 => 'Петак би могао да одговара. Проверићу и позвати вас.';

  @override
  String get homeSampleConversationLine3 => 'Може. Петак у 10 је слободан. Позовите до среде и задржаћемо га.';

  @override
  String phoneOnlySavePreparing(int done, int total) {
    final intl.NumberFormat doneNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String doneString = doneNumberFormat.format(done);
    final intl.NumberFormat totalNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String totalString = totalNumberFormat.format(total);

    return 'Припрема $doneString од $totalString';
  }

  @override
  String phoneOnlySavePartial(int saved, int total, int failed) {
    final intl.NumberFormat savedNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String savedString = savedNumberFormat.format(saved);
    final intl.NumberFormat totalNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String totalString = totalNumberFormat.format(total);
    final intl.NumberFormat failedNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String failedString = failedNumberFormat.format(failed);

    return 'Сачувано: $savedString од $totalString датотека. Није могуће прочитати: $failedString.';
  }

  @override
  String phoneOnlySaveNoSpace(int gigabytes) {
    final intl.NumberFormat gigabytesNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String gigabytesString = gigabytesNumberFormat.format(gigabytes);

    return 'Нема довољно слободног простора. За чување овог звука потребно је око $gigabytesString GB.';
  }

  @override
  String phoneOnlySaveUnmatchedTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Снимци које није могуће повезати са вашим налогом: $count',
      one: '1 снимак није могуће повезати са вашим налогом',
    );
    return '$_temp0';
  }

  @override
  String phoneOnlySaveUnmatchedMessage(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Можда потичу са другог налога који је коришћен на овом телефону.',
      one: 'Можда потиче са другог налога који је коришћен на овом телефону.',
    );
    return '$_temp0';
  }

  @override
  String get phoneOnlyDownloadAll => 'Преузми све';

  @override
  String get captureCheckSttKey => 'Проверите API кључ';

  @override
  String get captureSttAudioRefused => 'Део звука није преписан';

  @override
  String get capturePhoneWarm => 'Телефон се загрејао, пауза';

  @override
  String cancelOfferMoreDaysBody(int days, String date) {
    return 'Добијте још $days дана бесплатно. Ваш пробни период сада траје до $date.';
  }

  @override
  String cancelOfferMoreDaysAccept(int days) {
    return 'Добијте још $days дана бесплатно';
  }

  @override
  String cancelOfferMoreDaysApplied(String date) {
    return 'Готово. Ваш бесплатни пробни период сада траје до $date.';
  }

  @override
  String cancelOfferPerMonthFirstYear(String price) {
    return '$price/мес. прве године';
  }

  @override
  String cancelOfferPerMonthNextYear(String price) {
    return '$price/мес. следеће године';
  }

  @override
  String cancelOfferBilledYearly(String amount, String date, String renewal) {
    return 'Годишња наплата: $amount дана $date, затим $renewal годишње. Данас се ништа не наплаћује.';
  }

  @override
  String cancelOfferSwitchToYearly(String amount, String date, String renewal) {
    return 'Ваш план прелази на годишњи. Годишња наплата: $amount дана $date, затим $renewal годишње. Данас се ништа не наплаћује.';
  }

  @override
  String cancelOfferStayPerMonth(String price) {
    return 'Останите за $price/мес.';
  }

  @override
  String cancelOfferBilledApplied(String amount, String date) {
    return 'Готово. Биће вам наплаћено $amount дана $date.';
  }

  @override
  String cancelOfferConfirmTitle(String amount, String date) {
    return '$amount биће наплаћено $date';
  }

  @override
  String cancelOfferConfirmBody(String price, String renewal) {
    return 'То је $price/мес. током године, затим $renewal годишње. Данас се ништа не наплаћује.';
  }

  @override
  String cancelOfferConfirmSwitchBody(String price, String renewal) {
    return 'Ваш план прелази на годишњи. То је $price/мес. током године, затим $renewal годишње. Данас се ништа не наплаћује.';
  }

  @override
  String get cancelOfferConfirmKeep => 'Задржи мој план';

  @override
  String get cancelTrialTitle30 => 'Узмите 30 дана бесплатно';

  @override
  String get cancelTrialTitle45 => 'Узмите још 15 дана бесплатно';

  @override
  String get cancelTrialSub30 => 'Недеља брзо прође. Цео месец је на нас.';

  @override
  String get cancelTrialSub45 => 'Још нисте сигурни? Не журите, ми частимо.';

  @override
  String get cancelTrialBadge => 'Једнократна понуда';

  @override
  String get cancelTrialWas7 => '7 дана';

  @override
  String get cancelTrialWas30 => '30 дана';

  @override
  String get cancelTrialFree30 => '30 дана\nбесплатно';

  @override
  String get cancelTrialFree45 => '45 дана\nбесплатно';

  @override
  String get cancelTrialUnit => 'Omi Pro';

  @override
  String get cancelTrialToday => '\$0 данас';

  @override
  String get cancelTrialTodayBody => 'Све у Pro остаје откључано.';

  @override
  String get cancelTrialReminder => 'Без изненађења';

  @override
  String get cancelTrialReminderBody => 'Подсетићемо вас 3 дана пре истека.';

  @override
  String cancelTrialTermsYear(String date, String price) {
    return 'Бесплатно до $date, затим $price годишње. Откажите било када пре тога.';
  }

  @override
  String cancelTrialTermsMonth(String date, String price) {
    return 'Бесплатно до $date, затим $price месечно. Откажите било када пре тога.';
  }

  @override
  String get cancelTrialAccept30 => 'Узми 30 бесплатних дана';

  @override
  String get cancelTrialAccept45 => 'Узми још 15 бесплатних дана';

  @override
  String cancelPaidTitleMonth(String price) {
    return 'Следећи месец за $price';
  }

  @override
  String get cancelPaidTitleYear => 'Плаћамо половину следеће године';

  @override
  String get cancelPaidSubtitle => 'Останите уз Omi Pro и задржите све што имате.';

  @override
  String cancelPaidAcceptMonth(String price) {
    return 'Узмите месец за $price';
  }

  @override
  String get cancelPaidAcceptYear => 'Добијте 6 месеци бесплатно';

  @override
  String get cancelPaidFreeYear => '6 месеци\nбесплатно';

  @override
  String get cancelPaidUnitYear => 'у следећој години претплате';

  @override
  String get cancelPaidUnitMonth => 'за цео месец уз Omi Pro';

  @override
  String cancelPaidTodayYear(String date) {
    return 'Претплата вам важи до $date.';
  }

  @override
  String cancelPaidTodayMonth(String price, String date) {
    return 'Ваш месец за $price почиње $date.';
  }

  @override
  String get cancelPaidFact => 'Све остаје доступно';

  @override
  String get cancelPaidFactBody => 'Задржите све функције Omi Pro.';

  @override
  String cancelPaidTermsMonth(String price, String date, String renewal, String renewalDate) {
    return '$price на дан $date, затим $renewal месечно од $renewalDate. Откажите у било ком тренутку.';
  }

  @override
  String cancelPaidTermsYear(String price, String date, String renewal, String renewalDate) {
    return '$price за годину на дан $date, затим $renewal годишње од $renewalDate. Откажите у било ком тренутку.';
  }

  @override
  String get deviceCalendarTitle => 'Календар уређаја';

  @override
  String get deviceCalendarConnectBody => 'Синхронизуј календаре са овог уређаја за белешке са састанака и ћаскање.';

  @override
  String get deviceCalendarAccessOff => 'Приступ календару је искључен. Укључи га у подешавањима.';

  @override
  String get deviceCalendarNoCalendars => 'Нема календара на овом уређају.';

  @override
  String get deviceCalendarOnThisDevice => 'На овом уређају';

  @override
  String get deviceCalendarSynced => 'Календар је синхронизован';

  @override
  String get paywallTrialMonthlyNoTrial => 'Без бесплатног пробног периода';

  @override
  String paywallTrialChargedToday(String price) {
    return '$price, наплаћује се данас';
  }

  @override
  String get paywallPlanHeadline => 'Ево шта добијате уз Omi Pro.';

  @override
  String get syncWaitingAutoRetry =>
      'Твој звук је сачуван на овом телефону. Omi ће и даље покушавати да га аутоматски отпреми.';

  @override
  String get syncBackupChecking => 'Omi проверава да ли је сервер примио сав звук снимљен уживо.';

  @override
  String syncDeleteWholeRecording(int count) {
    return 'Ово ће обрисати све аудио датотеке у овом снимку ($count).';
  }

  @override
  String syncPhonePending(String duration) {
    return '$duration на овом телефону без потврђене транскрипције';
  }

  @override
  String get syncReviewRecordings => 'Прегледајте снимке';

  @override
  String syncPhoneReviewBody(String duration) {
    return 'Послати $duration снимака са овог телефона у Omi ради транскрипције? Ово користи минуте у облаку.';
  }

  @override
  String get syncSendToCloud => 'Пошаљите у облак';

  @override
  String get syncKeepOnPhone => 'Задржите на телефону';

  @override
  String get syncPhoneReviewFailed =>
      'Ови снимци тренутно нису доступни за транскрипцију у облаку. Молим вас, покушајте касније.';

  @override
  String get checkingRecording => 'Провера снимања…';

  @override
  String get noFailedRecordings => 'Нема неуспешних снимака';

  @override
  String get reprocessShort => 'Поново обради';

  @override
  String chatSourcesCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count извора',
      one: '1 извор',
    );
    return '$_temp0';
  }

  @override
  String get taskProjects => 'Пројекти';

  @override
  String get taskProjectUnknown => 'Пројекат није доступан';

  @override
  String get taskProjectNew => 'Нови пројекат';

  @override
  String get taskProjectRename => 'Преименуј пројекат';

  @override
  String get taskProjectArchive => 'Архивирај пројекат';

  @override
  String get taskProjectRestore => 'Обнови пројекат';

  @override
  String get taskProjectAnchor => 'Изаберите нераспоређен задатак да започнете овај пројекат.';

  @override
  String get taskProjectName => 'Назив пројекта';

  @override
  String get taskProjectMove => 'Премести у пројекат';

  @override
  String get taskProjectError => 'Ажурирање пројекта није успело. Покушајте поново.';

  @override
  String get taskProjectLoadError => 'Учитавање пројеката није успело.';

  @override
  String get taskProjectPartial =>
      'Неки задаци нису могли бити премештени. Проверите да ли пројекат и задаци имају исти циљ.';

  @override
  String get taskProjectArchived => 'Архивиран';

  @override
  String get taskProjectMismatch => 'Изаберите отворени пројекат са истим циљем.';

  @override
  String taskProjectAuto(String name) {
    return 'Додат у $name';
  }

  @override
  String get taskProjectCreateFailed => 'Прављење новог пројекта није успело. Овај задатак можда већ има пројекат.';

  @override
  String get projectCreateAction => 'Направи пројекат';

  @override
  String get projectFirstTask => 'Први задатак';

  @override
  String get projectChooseTask => 'Изабери постојећи задатак';

  @override
  String get projectNoProjects => 'Још нема пројеката';

  @override
  String get projectEmptyHint => 'Групишите повезане задатке у пројекат да буду заједно.';

  @override
  String get projectAlreadyExists => 'Пројекат са овим називом већ постоји.';

  @override
  String get projectArchivedHint => 'Вратите овај пројекат пре додавања задатака.';

  @override
  String get projectSavedTaskRetry => 'Задатак је сачуван. Покушајте поново да бисте завршили прављење пројекта.';

  @override
  String get projectUseTask => 'Користи овај задатак';

  @override
  String get projectChooseTitle => 'Изабери задатак';

  @override
  String get projectCreatedFeedback => 'Пројекат је направљен';

  @override
  String get taskProjectPickerTitle => 'Пројекат';

  @override
  String get syncDetailsWaitingToUpload => 'Чека на отпремање';

  @override
  String get syncDetailsOnDeviceOnly => 'Само на уређају';

  @override
  String get dreamReportExplainer =>
      'Dream уређује ваш налог у позадини. Поправља куцачке грешке и погрешно чујена имена у вашим разговорима, спаја дупликате и оно о чему разговарате претвара у успомене и предложене задатке.';

  @override
  String get dreamReportPassExplainer =>
      'Свако покретање је један пролаз: једна провера шта се променило у вашем налогу од прошлог пута. Сваку измену коју Dream направи можете опозвати у Недавним изменама.';

  @override
  String get googleTasksDueDateOnly =>
      'Ваши задаци се синхронизују са вашим Google Tasks налогом. Google Tasks задржава датум доспећа, али не и време, тако да сопствени подсетници Omi и даље обавештавају у време које сте задали.';

  @override
  String get phoneRecordingsPickerTitle => 'Снимци на уређају';

  @override
  String get phoneRecordingsPickerHint =>
      'Изаберите снимке за преписивање у облаку. Док не потврдите, ништа се не шаље.';

  @override
  String get phoneRecordingsSearch => 'Претрага по дану или времену';

  @override
  String get phoneRecordingFromOmi => 'Са Omi';

  @override
  String phoneRecordingsSelected(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Изабраних снимака: $count',
      one: 'Изабран 1 снимак',
    );
    return '$_temp0';
  }

  @override
  String phoneRecordingsSendDuration(String duration) {
    return 'Пошаљи $duration у облак';
  }

  @override
  String phoneRecordingsSendTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Пошаљи снимке ($count) у облак?',
      one: 'Пошаљи 1 снимак у облак?',
    );
    return '$_temp0';
  }

  @override
  String get storageSavedBackupsTitle => 'Сачуване резервне копије разговора';

  @override
  String get storageSavedBackupsSubtitle =>
      'Ваши разговори су већ сачувани. Брисање ових копија на телефону ослобађа простор, али кратке празнине које препис на уређају није обухватио неће моћи да се врате.';

  @override
  String get storageDeleteBackups => 'Обриши резервне копије са овог телефона';

  @override
  String storageDeleteBackupsTitle(String duration) {
    return 'Обрисати резервне копије разговора ($duration)?';
  }

  @override
  String get storageDeleteBackupsMessage =>
      'Сачувани разговори остају. Кратке празнине које препис на уређају није обухватио касније неће моћи да се врате из ових копија. Синхронизација се привремено зауставља док се копије бришу.';

  @override
  String storageDeleteAllBackupsNote(String duration) {
    return 'Овиме се бришу и сачуване резервне копије разговора ($duration). Кратке празнине које препис на уређају није обухватио касније неће моћи да се врате.';
  }

  @override
  String get diagnosticsHistoryUnavailable => 'Историја повезивања није доступна';

  @override
  String get beeAudioKeyTitle => 'Аудио кључ за Bee';

  @override
  String get beeAudioKeyIntro =>
      'Bee фирмвер 0.6.1 и новији шифрује звук. Omi га дешифрује на овом телефону помоћу кључа ваше наруквице. Наруквица која већ има кључ неће прихватити нови, па је Omi потребан кључ који она већ користи. Преузмите га помоћу Bee пријаве или га налепите ако га имате. Кључ је потребно преузети само једном, а затим се поново користи.';

  @override
  String get beeAudioKeyStoredNone => 'Нема сачуваног кључа за ову наруквицу';

  @override
  String get beeAudioKeyStoredToken => 'Сачувано: цео Bee токен кључа';

  @override
  String get beeAudioKeyStoredBareKey => 'Сачувано: аудио кључ од 16 бајтова';

  @override
  String beeAudioKeyLastConnection(String status) {
    return 'Последња веза: $status';
  }

  @override
  String get beeAudioKeyFetchTitle => 'Преузмите кључ помоћу Bee пријаве';

  @override
  String get beeAudioKeyFetchBody =>
      'Omi шаље исте захтеве као апликација Bee. Налепите токен сесије (заглавље x-bee-token из захтева апликације Bee) и фразу за опоравак, или вредности x-bee-proof и x-bee-secret из истог захтева. Шаљу се само на Bee сервере и не чувају се. Чува се само преузети кључ, у безбедном складишту овог телефона.';

  @override
  String get beeAudioKeyConnectFirst => 'Прво повежите наруквицу како би Omi могао да прочита њен ID уређаја.';

  @override
  String get beeAudioKeySessionTokenLabel => 'Токен сесије (x-bee-token)';

  @override
  String get beeAudioKeyPassphraseLabel => 'Фраза за опоравак';

  @override
  String get beeAudioKeyOrProofSecret => 'Или, уместо фразе за опоравак:';

  @override
  String get beeAudioKeyProofLabel => 'Доказ (x-bee-proof)';

  @override
  String get beeAudioKeySecretLabel => 'Тајна (x-bee-secret)';

  @override
  String get beeAudioKeyFetchButton => 'Преузми кључ';

  @override
  String get beeAudioKeyFetching => 'Преузимање...';

  @override
  String get beeAudioKeyPasteTitle => 'Налепите кључ који већ имате';

  @override
  String get beeAudioKeyPasteBody =>
      'Налепите аудио кључ од 16 бајтова или цео Bee токен кључа од 108 бајтова, као hex или base64. Може и цео оквир за инсталацију кључа, почетни 18 C0 се уклања аутоматски.';

  @override
  String get beeAudioKeyPasteLabel => 'Кључ или токен кључа';

  @override
  String get beeAudioKeyInvalid =>
      'Очекује се кључ од 16 бајтова или Bee токен кључа од 108 бајтова, као hex или base64.';

  @override
  String get beeAudioKeyWrongBracelet => 'Овај токен кључа је издат за другу наруквицу.';

  @override
  String get beeAudioKeySave => 'Сачувај кључ';

  @override
  String get beeAudioKeyReplace => 'Замени кључ';

  @override
  String get beeAudioKeyCopy => 'Копирај кључ';

  @override
  String get beeAudioKeyRemove => 'Уклони кључ';

  @override
  String get beeAudioKeyRemoveTitle => 'Уклонити аудио кључ за Bee?';

  @override
  String get beeAudioKeyRemoveBody =>
      'Omi неће моћи да дешифрује звук са ове наруквице док поново не додате кључ. Кључ на наруквици се не мења. Прво копирајте кључ ако желите да га задржите.';

  @override
  String get beeAudioKeySaved =>
      'Кључ је сачуван. Прекините везу са наруквицом и поново је повежите да бисте га користили.';

  @override
  String get beeAudioKeyCopied => 'Кључ је копиран. Чувајте га на приватном месту.';

  @override
  String get beeAudioKeySaveFailed => 'Није могуће сачувати кључ.';

  @override
  String get beeAudioKeyFetchFailed => 'Није могуће преузети кључ. Покушајте поново.';

  @override
  String get beeFetchSessionRejected => 'Bee није прихватио токен сесије. Копирајте нови и покушајте поново.';

  @override
  String get beeFetchRecoveryNotFound => 'Bee није вратио кључ за опоравак за овај налог.';

  @override
  String get beeFetchWrongPassphrase => 'Фраза за опоравак се не поклапа. Проверите речи и покушајте поново.';

  @override
  String get beeFetchCredentialsRejected => 'Bee није прихватио доказ и тајну.';

  @override
  String get beeFetchUnreadableResponse => 'Одговор од Bee није садржао токен кључа за ову наруквицу.';

  @override
  String get beeFetchNetwork => 'Није могуће повезати се са Bee серверима. Проверите везу и покушајте поново.';

  @override
  String get beeFetchServerError => 'Bee сервер је вратио грешку. Покушајте поново касније.';

  @override
  String get beeEncryptionReady => 'Шифровани звук ради.';

  @override
  String get beeEncryptionAwaitingAudio => 'Кључ је постављен. Чека се звук са наруквице да га потврди.';

  @override
  String get beeEncryptionOpus => 'Наруквица шаље Opus звук, који Omi још не декодира са Bee уређаја.';

  @override
  String get beeEncryptionNoSecureIds => 'Наруквица није одговорила на захтев за безбедни ID.';

  @override
  String get beeEncryptionSealedNoKey =>
      'Наруквица већ има кључ. Преузмите га или налепите овде, а затим се поново повежите.';

  @override
  String get beeEncryptionNeedsFullToken =>
      'Наруквица још нема кључ и потребан јој је цео Bee токен кључа од 108 бајтова. Преузмите га помоћу Bee пријаве.';

  @override
  String get beeEncryptionInstallNoReply => 'Наруквица није одговорила на инсталацију кључа.';

  @override
  String get beeEncryptionInstallRejected => 'Наруквица је одбила токен кључа.';

  @override
  String get beeEncryptionNoSessionNonce => 'Наруквица није послала nonce сесије.';

  @override
  String get beeEncryptionKeyDoesNotDecrypt =>
      'Звук стиже, али се не дешифрује. Сачувани кључ вероватно није од ове наруквице.';

  @override
  String get beeEncryptionSetupFailed =>
      'Подешавање шифрованог звука није успело. Поново се повежите да бисте покушали опет.';

  @override
  String beeFirmwareNeedsKey(String name, String version) {
    return 'Ваш $name користи фирмвер v$version, који шифрује звук.\n\nOmi може да га декодира када добије аудио кључ наруквице: отворите Подешавања уређаја, додирните Аудио кључ за Bee, преузмите кључ помоћу Bee пријаве или налепите кључ који већ имате, а затим се поново повежите.\n\nДок се не дода кључ, снимање звука неће радити са овим фирмвером.';
  }

  @override
  String get beeAudioKeyCopyTitle => 'Копирати кључ?';

  @override
  String get beeAudioKeyCopyBody =>
      'Свако ко има овај кључ може да дешифрује звук са ваше наруквице, а друге апликације могу да читају привремену меморију. Одмах га налепите на место које је доступно само вама. Omi брише привремену меморију након 1 минута.';

  @override
  String get restoreNoPlanHint =>
      'Није пронађен активан план. Да ли ваша куповина укључује Pro? Проверите линк или код у имејлу са поруџбином.';

  @override
  String get restoreEnterCode => 'Унесите код';

  @override
  String get shopifyClaimUsed => 'Ова понуда је већ искоришћена.';

  @override
  String get shopifyClaimHasPlan => 'Већ имате активан план.';

  @override
  String get shopifyClaimRevoked => 'Ова понуда више није доступна.';

  @override
  String get shopifyClaimInvalid => 'Овај линк није важећи. Оригинални линк потражите у имејлу са поруџбином.';

  @override
  String get shopifyClaimFailed => 'Није успело активирање понуде Omi Pro. Молим вас, покушајте поново.';

  @override
  String shopifyClaimSuccess(String date) {
    return 'Omi Pro је активан до $date.';
  }

  @override
  String get playRestoreOtherSignInTitle => 'Пронашли смо ваш Omi Pro';

  @override
  String get playRestoreUnavailableTitle => 'Обнављање није завршено';

  @override
  String get summaryReadingTranscript => 'Читање преписа…';

  @override
  String get summaryGeneratingTitle => 'Прављење наслова…';

  @override
  String get summarySafeToLeave => 'Ради у позадини · можете слободно изаћи';

  @override
  String get summaryStageTranscriptReady => 'Препис је спреман';

  @override
  String get summaryStageTitleAndActionItems => 'Наслов и задаци';

  @override
  String get freePlanPhoneOnlyDesc => 'Ваш бесплатни план преписује на телефону. Надоградите да преписујете у облаку.';

  @override
  String get cloudHeldAudioBodyFree =>
      'Сваки притисак претвара један снимак у препис — без сажетка — користећи минуте за овај месец.';

  @override
  String get phoneKeptAudioLinkedSubtitle =>
      'Овај звук припада сачуваним разговорима, тако да га ваш телефон не може преписати. Надоградите на Omi Pro за препис у облаку.';

  @override
  String phoneKeptAudioMixedSubtitle(String freeAmount, String linkedAmount) {
    return 'Ваш телефон бесплатно преписује $freeAmount током пуњења. Остали $linkedAmount припадају сачуваним разговорима и захтевају Omi Pro.';
  }

  @override
  String get continueOnThisPhone => 'Настави на овом телефону';

  @override
  String cloudTranscriptionEndsOn(String date) {
    return 'Препис у облаку се завршава $date';
  }

  @override
  String cloudTranscriptionThrough(String date) {
    return 'Препис у облаку до $date';
  }

  @override
  String get cloudWindowPaywallBody =>
      'Задржите тренутне преписе у облаку са Omi Pro. У супротном, Omi прелази на неограничени бесплатни препис на уређају — аутоматски преко ноћи док се телефон пуни, или на захтев у било које доба (троши батерију).';

  @override
  String cloudWindowPaywallUnsupportedBody(String date) {
    return 'Овај телефон не може да преписује на уређају. Надоградите на Omi Pro да бисте наставили са преписом после $date.';
  }

  @override
  String get phoneHelpUnsupportedTitle => 'Зашто овај телефон не може да преписује';

  @override
  String get phoneHelpAndroid17Body =>
      'Препис без интернета је привремено паузиран на Android 17 да би се спречили падови. Ваши снимци остају безбедно на телефону — или надоградите на Omi Pro за тренутни препис у облаку.';

  @override
  String get phoneHelpProcessorBody =>
      'Препис на уређају захтева подржан 64-битни процесор телефона. Ваши снимци остају безбедно на телефону — или надоградите на Omi Pro за тренутни препис у облаку.';

  @override
  String get phoneHelpUnavailableBody =>
      'Препис на уређају још није доступан за овај телефон или језик. Ваши снимци остају безбедно на телефону — или надоградите на Omi Pro за тренутни препис у облаку.';

  @override
  String get phoneHelpLinkedTitle => 'Зашто ваш телефон не може да препише ово';

  @override
  String get phoneHelpLinkedBody =>
      'Овај звук је додатни говор разговора већ сачуваних у облаку. Његово преписивање на телефону би направило дуплиране разговоре. Надоградите на Omi Pro да би се аутоматски спојио са сачуваним разговорима.';

  @override
  String get phoneHelpHowTitle => 'Како функционише препис на телефону';

  @override
  String get phoneHelpChargingTitle => 'Бесплатно преко ноћи током пуњења';

  @override
  String get phoneHelpChargingBody =>
      'Omi аутоматски преписује задржане снимке док је телефон прикључен на пуњач (једном потребан Wi-Fi за преузимање модела говора).';

  @override
  String get phoneHelpOnDemandTitle => 'На захтев, у свако доба';

  @override
  String phoneHelpOnDemandBody(String button) {
    return 'Додирните $button за тренутну обраду (троши батерију).';
  }

  @override
  String get phoneHelpProTitle => 'Тренутно са Omi Pro';

  @override
  String get phoneHelpProBody =>
      'Надоградите за преписе у облаку у реалном времену и ознаке говорника без чекања на пуњач.';

  @override
  String leadAgentNeedsSetup(String name) {
    return '$name још нема подешен глас. Копирајте овај упит и налепите га у разговор са $name, да агент може да одговара на дугме на пенданту.';
  }

  @override
  String get leadAgentCopySetupPrompt => 'Копирај упутство за подешавање гласа';

  @override
  String leadAgentSentTo(String name) {
    return 'Послато агенту $name';
  }

  @override
  String leadAgentSentDelivered(String name) {
    return 'Послато агенту $name · Достављено';
  }

  @override
  String leadAgentSentQueued(String name) {
    return 'Послато агенту $name · У реду';
  }

  @override
  String get personaSourcesTitle => 'Дозволити вашој персони да користи приватне податке?';

  @override
  String get personaSourcesPublishTitle => 'Учинити вашу персону јавном?';

  @override
  String personaSourcesPublicBody(String name) {
    return '„$name“ је јавна. Људи који разговарају са њом могу научити из свега што користи.';
  }

  @override
  String get personaSourcesNow => 'Тренутно то може обухватати ваше приватне успомене и недавне разговоре.';

  @override
  String personaSourcesPublishBody(String name) {
    return 'Када „$name“ постане јавна, људи који разговарају са њом моћи ће научити из свега што користи. Одаберите шта ће то бити.';
  }

  @override
  String get personaSourcesPublicOnly => 'Користи само јавне податке';

  @override
  String get personaSourcesPublicOnlyDetail =>
      'Само успомене постављене као јавне и ваши повезани постови на X. Omi преписује вашу персону и њен опис у складу са тим.';

  @override
  String get personaSourcesAllow => 'Дозволи приватне податке';

  @override
  String get personaSourcesAllowDetail =>
      'Такође ваше приватне успомене и недавне разговоре. Други људи могу сазнати шта се у њима налази.';

  @override
  String get personaSourcesLater =>
      'Ништа се неће променити док не одаберете. Можете одговорити или ово променити у Подешавањима, у делу Подаци и приватност.';

  @override
  String get personaSourcesChangeLater => 'Ово можете касније променити у Подешавањима, у делу Подаци и приватност.';

  @override
  String get personaSourcesSavedPublicOnly => 'Сачувано. Omi преписује вашу персону.';

  @override
  String get personaSourcesSavedAllowed => 'Сачувано. Ваша персона може користити приватне податке.';

  @override
  String get personaSourcesSetting => 'Јавна персона';

  @override
  String get personaSourcesSettingDetail => 'Шта људи могу научити из ваше персоне';

  @override
  String get personaSourcesStatePublicOnly => 'Користи само јавне успомене и постове на X';

  @override
  String get personaSourcesStateAllowed => 'Може користити приватне успомене и разговоре';

  @override
  String get personaSourcesStateUnanswered => 'Још није одабрано. Може користити недавне разговоре';

  @override
  String get freshNoOmiGetOne => 'Немате Omi? Набавите га';

  @override
  String get freshKickerPrivacy => 'Приватност';

  @override
  String get freshDataEncrypted => 'Шифровано';

  @override
  String get freshDataEncryptedDetail => 'Током преноса и у складишту';

  @override
  String get freshDataOpenSource => 'Отворени код';

  @override
  String get freshDataOpenSourceDetail => 'Свако може да провери шта ради';

  @override
  String get freshDataDelete => 'Брисање у сваком тренутку';

  @override
  String get freshDataDeleteDetail => 'Било који разговор или сви подаци';

  @override
  String get freshKickerImportant => 'Важно';

  @override
  String get freshPermissionsTitle => 'Укључите обавештења и локацију';

  @override
  String get freshPermissionsNoteIphone => 'iPhone ће вас питати за свако посебно.';

  @override
  String get freshPermissionsNotePhone => 'Телефон ће вас питати за свако посебно.';

  @override
  String get freshSampleNotification => 'Разговор са Sam: 3 задатка';

  @override
  String get freshSamplePlace => 'Кафа са Sam';

  @override
  String get freshSamplePlaceDetail => 'Центар · 10:30';

  @override
  String get freshNotificationsOffTitle => 'Обавештења су искључена';

  @override
  String get freshNotificationsOffBody => 'Нећете добијати обавештења када буду спремни сажетци или задаци.';

  @override
  String get freshLocationOffTitle => 'Локација је искључена';

  @override
  String get freshLocationOffBody => 'Уз разговоре се неће видети где су вођени.';

  @override
  String get freshTurnOnInSettings => 'Укључите у подешавањима';

  @override
  String get freshContinueWithout => 'Ипак настави';

  @override
  String get freshMoreLanguages => 'Још језика';

  @override
  String get freshRedLightReady => 'Црвено светло значи да је спреман за повезивање.';

  @override
  String get freshKickerTour => 'Обилазак';

  @override
  String get freshTourBody => 'Кратак практичан обилазак. Око 2 минута.';

  @override
  String get freshKickerAsk => 'Питајте';

  @override
  String get freshAskTitle => 'Omi може да одговара на ваша питања';

  @override
  String get freshOneShortPress => 'Један кратак притисак';

  @override
  String get freshAskOutLoud => 'Питајте било шта наглас';

  @override
  String get freshPressAgain => 'Поново притисните дугме када завршите';

  @override
  String get freshVoiceOffDetail => 'Одговори остају на екрану';

  @override
  String get freshVoiceHeadphonesDetail => 'Приватно, само у вашим ушима';

  @override
  String get freshVoiceAlwaysDetail => 'Звучник телефона када нема слушалица';

  @override
  String get freshKickerPower => 'Укључивање и искључивање';

  @override
  String get freshTurnOffTitle => 'Искључите свој Omi';

  @override
  String get freshTurnOffDetail => 'Светло се гаси и Omi се искључује';

  @override
  String get freshTurnOnTitle => 'Поново укључите свој Omi';

  @override
  String get freshTurnOnPress => 'Притисните дугме једном';

  @override
  String get freshTurnOnDetail => 'Omi завибрира и поново почиње да снима';

  @override
  String get freshLightBlue => 'Плаво';

  @override
  String get freshLightRed => 'Црвено';

  @override
  String get freshLightNone => 'Без светла';

  @override
  String get freshLightReady => 'Спреман за повезивање';

  @override
  String get freshDoubleTapTitle => 'Изаберите шта ради дупли додир';

  @override
  String get freshMuteDetail => 'Паузирајте снимање када желите приватност';

  @override
  String get freshEndDetail => 'Сачувајте га и започните нови';

  @override
  String get freshStarDetail => 'Означите га као важан';

  @override
  String get freshAskSummary => 'Притисните, говорите, поново притисните';

  @override
  String get freshVoiceAnswers => 'Гласовни одговори';

  @override
  String get freshHoldButton => 'Држите дугме';

  @override
  String get freshReplay => 'Обилазак можете поновити било када у подешавањима.';

  @override
  String get freshKickerFirstRecording => 'Први снимак';

  @override
  String get freshWorkTitle => 'Чиме се бавите?';

  @override
  String get freshWorkFounder => 'Оснивач';

  @override
  String get freshWorkManager => 'Менаџер';

  @override
  String get freshWorkEngineer => 'Инжењер';

  @override
  String get freshWhyTitle => 'Зашто Omi?';

  @override
  String get freshChooseAny => 'Изаберите једно или више';

  @override
  String get freshWhyMeetings => 'Састанци';

  @override
  String get freshWhyStudying => 'Учење';

  @override
  String get freshKickerOneQuestion => 'Једно питање';

  @override
  String get freshKickerAiTools => 'AI алати';

  @override
  String get freshAiToolsTitle => 'Нека ваш AI и чује';

  @override
  String freshAiToolsConnect(String app) {
    return 'Повежите $app';
  }

  @override
  String get freshKickerAlmostThere => 'Још мало';

  @override
  String get freshUseOnMac => 'Користите Omi на Mac рачунару';

  @override
  String get freshWhileYouWait => 'Док чекате';

  @override
  String get freshTrialReminder => 'Подсетићемо вас пре него што пробни период истекне.';

  @override
  String get doubleTapAskOmi => 'Питај Omi (један додир искључен)';

  @override
  String get memoryOnlyYouCanSee => 'Only you can see this';

  @override
  String get summaryEditChanged =>
      'Резиме је промењен, па ваша измена није сачувана. Двапут додирните резиме да бисте видели свој текст.';

  @override
  String taskAppNotDefault(String appName) {
    return 'Ваш избор је сачуван, али $appName још не прима ваше задатке.';
  }

  @override
  String get chooseAList => 'Choose a list';

  @override
  String otaUnconfirmed(Object deviceName) {
    return '$deviceName није потврдио да је ажурирање завршено. Сачекајте мало, па покушајте поново да проверите верзију.';
  }

  @override
  String get omiStillPaused => 'Omi је и даље паузиран';

  @override
  String get phoneCallNumberInvalid =>
      'Овај број телефона не изгледа тачно. Проверите га или додајте позивни број земље.';

  @override
  String get planChangedNowMessage => 'Ваш нови пакет је сада активан.';

  @override
  String get planChangedAfterTrialMessage =>
      'Ваше бесплатно пробно раздобље се наставља. Нови пакет почиње када се оно заврши.';

  @override
  String get planChangeScheduledMonthlyMessage =>
      'Промена је заказана! Ваш годишњи пакет важи до краја периода наплате, а затим се аутоматски пребацује на месечни.';

  @override
  String get transcriptLineChanged =>
      'Ова линија је промењена док сте је уређивали. Отворите је поново да је исправите.';

  @override
  String get aiGenIconFailedSendAgain =>
      'Ваша апликација је спремна, али њена икона није направљена. Пошаљите поново исти промпт да бисте поново покушали да генеришете само икону.';

  @override
  String get summaryTranscriptionFailedTitle => 'Транскрипција није успела';

  @override
  String get tasksLoadFailed => 'Није успело учитавање ваших задатака.';

  @override
  String get couldNotLoadTask => 'Није успело учитавање овог задатка';

  @override
  String get homeLockedProcess => 'Додирните за обраду';

  @override
  String get processingLimitReached => 'Месечни лимит је достигнут';

  @override
  String processingConfirmTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Обрадити снимке ($count)?',
      one: 'Обрадити $count снимак?',
    );
    return '$_temp0';
  }

  @override
  String processingAboutMinutes(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Око $count минута',
      one: 'Око $count минута',
    );
    return '$_temp0';
  }

  @override
  String processingAboutHours(num count, String hours) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Око $hours h',
      one: 'Око $hours сата',
    );
    return '$_temp0';
  }

  @override
  String get waitingForSound => 'Чекање на звук';

  @override
  String get agentHandoffNotDelivered => 'Није испоручено';

  @override
  String get agentHandoffUnconfirmedTitle => 'Није потврђено';

  @override
  String agentHandoffUnconfirmed(String name) {
    return '$name је ово можда већ добио. Провери $name пре него што поново затражиш.';
  }

  @override
  String agentHandoffAtLimit(String name) {
    return '$name је достигао ограничење';
  }

  @override
  String agentHandoffNotConnected(String name) {
    return '$name није повезан';
  }

  @override
  String get agentHandoffDeclined => 'Није послато. Omi то не може сам да уради.';

  @override
  String get agentHandoffEarlierMessages => 'Шаљу се и недавне поруке из ћаскања.';

  @override
  String get agentHandoffIncluded => 'Укључено у каснији захтев.';

  @override
  String get agentHandoffAsksOnce => 'Следећи пут Omi шаље одмах, по потреби са недавним порукама.';

  @override
  String agentHandoffTakesButton(String name) {
    return '$name ће одговарати и на дугме на пенданту уместо Omi-ја. То можеш да промениш у одељку Интеграције.';
  }

  @override
  String get pendantButtonTitle => 'Дугме на пенданту';

  @override
  String get pendantButtonOmiDetail => 'Одговара на дугме на пенданту';

  @override
  String pendantButtonPressOnce(String name) {
    return 'Притисни једном за разговор са $name';
  }

  @override
  String get pendantButtonNeedsSetup => 'Потребно подешавање гласа';

  @override
  String get pendantButtonSendTest => 'Пошаљи тест';

  @override
  String get pendantButtonTestDelivered => 'Испоручено';

  @override
  String pendantButtonTestDeliveredIn(int latencyMs) {
    return 'Испоручено за $latencyMs мс';
  }

  @override
  String get pendantButtonTestNotConfigured => 'Гласовно сандуче још није подешено';

  @override
  String get pendantButtonTestNotListening => 'Агент тренутно не слуша';

  @override
  String get pendantButtonTestWakeUnavailable => 'Услуга буђења није доступна — покушајте поново';

  @override
  String get pendantButtonTestTimeout => 'Истекло време чекања на webhook';

  @override
  String get pendantButtonTestUrlRejected => 'Webhook URL је одбијен';

  @override
  String pendantButtonTestStatus(String code) {
    return 'Webhook је вратио $code';
  }

  @override
  String get pendantButtonTestRateLimited => 'Превише тестова. Сачекајте минут и покушајте поново.';

  @override
  String get pendantButtonTestFailed => 'Није успело слање теста. Покушајте поново.';

  @override
  String get updatePaymentMethod => 'Ажурирај начин плаћања';

  @override
  String storageDeleteAllUnconfirmedNote(String duration) {
    return 'Аудио без потврђене резервне копије ($duration) може бити трајно изгубљен.';
  }

  @override
  String get exportIncomplete => 'Omi није успело да обухвати све ваше податке. Ниједна датотека није дељена.';

  @override
  String get exportSaveFailed =>
      'Није било могуће сачувати извоз на овом уређају. Проверите расположиви простор за складиштење и покушајте поново.';

  @override
  String get syncInvalidFile => 'Omi није успело да отпреми датотеку у овом формату. Контактирајте подршку за помоћ.';

  @override
  String get transcriptReadUnavailable => 'Тренутно не можемо учитати овај препис.';

  @override
  String get connectDotStepPaste => 'Налепите копирану поруку у свој Dot';

  @override
  String get connectDotSetUp => 'Подеси у апликацији Dot';

  @override
  String homeOfflineUpdated(String time) {
    return 'Офлајн · Ажурирано $time';
  }

  @override
  String homeCouldNotRefreshUpdated(String time) {
    return 'Није могуће освежити · Ажурирано $time';
  }

  @override
  String homeLastUpdated(String time) {
    return 'Последње ажурирање $time';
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
  String get batteryAfterFirstCharge => 'Батерија се приказује након првог пуњења (~20–30 мин)';

  @override
  String get batteryChargingFirstReading => 'Батерија се пуни · очитавање за ~20–30 мин';

  @override
  String get batteryFirstChargeFullLabel => 'Потпуно пуњење';

  @override
  String get batteryFirstChargeFullValue => 'Око 45–60 минута';

  @override
  String get batteryFirstChargeReliableLabel => 'Поуздано очитавање';

  @override
  String get batteryFirstChargeReliableValue => 'Око 20–30 минута на пуњачу';

  @override
  String get batteryFirstChargeSheetBody =>
      'Напуњеност батерије вашег Omi-ја постаје поуздана након првог пуњења. До тада је скривамо да не видите нетачан број.';

  @override
  String get batteryFirstChargeSheetTitle => 'Очитавање батерије';

  @override
  String get batteryFirstChargeUnplugTip =>
      'Током пуњења очитавање може остати скривено док на кратко не извадите Omi са пуњача.';

  @override
  String get pairingEmptyBlue => 'Плаво светло? Прекините везу Omi са другим телефоном.';

  @override
  String get pairingEmptyRed => 'Стабилно или трепћуће црвено светло? Држите Omi близу iPhone-а.';

  @override
  String get pairingEmptyWake => 'Нема светлости? Притисните дугме на Omi једном. Још увек угашено? Напуните привесак.';

  @override
  String get useLocationInChat => 'Користи локацију у ћаскању';

  @override
  String get useLocationInChatDesc =>
      'Делите своју локацију са ћаскањем Omi и веб-претрагом за локалне одговоре попут времена и места у близини.';

  @override
  String get pairingTurnBluetoothOn => 'Укључите Bluetooth';

  @override
  String get pairingAndroidBluetoothOff => 'Bluetooth је искључен. Укључите га да бисте пронашли свој Omi.';

  @override
  String get pairingBluetoothWaiting => 'Omi ће почети претрагу чим Bluetooth буде спреман.';

  @override
  String get pairingBluetoothUnavailable => 'Проверите Bluetooth подешавања на телефону и покушајте поново.';

  @override
  String get pairingNearbyDevices => 'Дозволите уређаје у близини';

  @override
  String get pairingNearbyReason => 'Omi треба ову дозволу да пронађе ваш носиви уређај и повеже се са њим.';

  @override
  String get pairingLocationReason => 'Ова верзија система Android захтева приступ локацији да би пронашла ваш Omi.';

  @override
  String get pairingNearbySettings =>
      'У Подешавањима додирните Дозволе и дозволите апликацији Omi приступ уређајима у близини.';

  @override
  String get pairingLocationSettings =>
      'У Подешавањима додирните Дозволе и дозволите апликацији Omi приступ локацији током коришћења апликације.';

  @override
  String get pairingBluetoothOffTitle => 'Укључите Bluetooth';

  @override
  String get pairingBluetoothWaitingTitle => 'Чекање Bluetooth-а';

  @override
  String get pairingBluetoothUnavailableTitle => 'Bluetooth није доступан';

  @override
  String get setupGetOmiDevice => 'Купите Omi';

  @override
  String get pairingErrorTryAgain => 'Нисмо могли да се повежемо. Покушајмо поново.';
}
