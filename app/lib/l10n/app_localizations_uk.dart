// ignore: unused_import
import 'package:intl/intl.dart' as intl;
import 'app_localizations.dart';

// ignore_for_file: type=lint

/// The translations for Ukrainian (`uk`).
class AppLocalizationsUk extends AppLocalizations {
  AppLocalizationsUk([String locale = 'uk']) : super(locale);

  @override
  String get chunkTimelineSharing => 'Надсилати звіти про надійність запису';

  @override
  String get chunkTimelineSharingDescription =>
      'Надсилайте час запису, стан завантаження та стан пристрою до служби підтримки Omi для перевірки зниклих записів. Звіти не містять аудіо чи розшифровок.';

  @override
  String get sessionExpiredSignInAgain => 'Сеанс завершено — увійдіть знову.';

  @override
  String get appTitle => 'Omi';

  @override
  String get conversationTab => 'Розмова';

  @override
  String get transcriptTab => 'Транскрипція';

  @override
  String get actionItemsTab => 'Завдання';

  @override
  String get deleteConversationTitle => 'Видалити розмову?';

  @override
  String get conversationDeleteCloudWarning =>
      'Хмарні копії буде видалено з вашого облікового запису й усіх синхронізованих пристроїв. Після завершення часу на скасування відновити їх буде неможливо.';

  @override
  String get deleteConversationMessage =>
      'Пов’язані завдання, аудіо й спогади буде видалено. Написані чи змінені вами спогади залишаться.';

  @override
  String get confirm => 'Підтвердити';

  @override
  String get cancel => 'Скасувати';

  @override
  String get ok => 'OK';

  @override
  String get delete => 'Видалити';

  @override
  String get add => 'Додати';

  @override
  String get update => 'Оновити';

  @override
  String get save => 'Зберегти';

  @override
  String get edit => 'Редагувати';

  @override
  String get close => 'Закрити';

  @override
  String get clear => 'Очистити';

  @override
  String get copyTranscript => 'Копіювати транскрипт';

  @override
  String get copySummary => 'Копіювати підсумок';

  @override
  String get copyConversationId => 'Копіювати ID розмови';

  @override
  String get conversationIdCopied => 'ID розмови скопійовано в буфер обміну';

  @override
  String get testPrompt => 'Тестовий запит';

  @override
  String get reprocessConversation => 'Перепрацювати розмову';

  @override
  String get deleteConversation => 'Видалити розмову';

  @override
  String get contentCopied => 'Вміст скопійовано до буфера обміну';

  @override
  String get failedToUpdateStarred => 'Не вдалося оновити статус обраного.';

  @override
  String get conversationUrlNotShared => 'Не вдалося поділитися URL розмови.';

  @override
  String get errorProcessingConversation => 'Помилка під час обробки розмови. Будь ласка, спробуйте пізніше.';

  @override
  String get noInternetConnection => 'Немає підключення до Інтернету';

  @override
  String get unableToDeleteConversation => 'Не вдалося видалити розмову';

  @override
  String get somethingWentWrong => 'Щось пішло не так! Будь ласка, спробуйте пізніше.';

  @override
  String get copyErrorMessage => 'Копіювати повідомлення про помилку';

  @override
  String get errorCopied => 'Повідомлення про помилку скопійовано до буфера обміну';

  @override
  String get remaining => 'Залишилося';

  @override
  String get loading => 'Завантаження…';

  @override
  String get loadingDuration => 'Завантаження тривалості…';

  @override
  String secondsCount(int count) {
    return '$count секунд';
  }

  @override
  String get people => 'Люди';

  @override
  String get addNewPerson => 'Додати нову особу';

  @override
  String get editPerson => 'Редагувати особу';

  @override
  String get createPersonHint => 'Створіть нову особу та навчіть Omi розпізнавати її мовлення!';

  @override
  String get speechProfile => 'Голосовий профіль';

  @override
  String sampleNumber(int number) {
    return 'Зразок $number';
  }

  @override
  String get settings => 'Налаштування';

  @override
  String get language => 'Мова';

  @override
  String get selectLanguage => 'Вибрати мову';

  @override
  String get deleting => 'Видалення…';

  @override
  String get pleaseCompleteAuthentication =>
      'Будь ласка, завершіть автентифікацію у браузері. Після завершення поверніться до додатка.';

  @override
  String get failedToStartAuthentication => 'Не вдалося розпочати автентифікацію';

  @override
  String get importStarted => 'Імпорт розпочато! Ви отримаєте сповіщення після завершення.';

  @override
  String get failedToStartImport => 'Не вдалося розпочати імпорт. Будь ласка, спробуйте ще раз.';

  @override
  String get couldNotAccessFile => 'Не вдалося отримати доступ до вибраного файлу';

  @override
  String get askOmi => 'Запитати Omi';

  @override
  String get done => 'Готово';

  @override
  String get disconnected => 'Відєднано';

  @override
  String get searching => 'Пошук';

  @override
  String get connectDevice => 'Підключити пристрій';

  @override
  String get monthlyLimitReached => 'Ви досягли свого місячного ліміту.';

  @override
  String get checkUsage => 'Перевірити використання';

  @override
  String get syncingRecordings => 'Синхронізація записів';

  @override
  String get recordingsToSync => 'Записи для синхронізації';

  @override
  String get allCaughtUp => 'Все синхронізовано';

  @override
  String get sync => 'Синхронізувати';

  @override
  String get pendantUpToDate => 'Підвіска оновлена';

  @override
  String get allRecordingsSynced => 'Всі записи синхронізовано';

  @override
  String get syncingInProgress => 'Йде синхронізація';

  @override
  String get readyToSync => 'Готово до синхронізації';

  @override
  String get tapSyncToStart => 'Натисніть Синхронізувати, щоб почати';

  @override
  String get pendantStopQuestionTitle => 'Чому ви перестали носити підвіску?';

  @override
  String get pendantStopReasonUncomfortable => 'Незручно носити';

  @override
  String get pendantStopReasonHabit => 'Забув або так і не звик';

  @override
  String get pendantStopReasonCharging => 'Заряджати незручно';

  @override
  String get pendantStopReasonValue => 'Недостатньо корисна';

  @override
  String get pendantStopReasonDevice => 'Проблема з пристроєм';

  @override
  String get pendantStopReasonOther => 'Інше';

  @override
  String get pendantStopOptionalNote => 'Додати нотатку (необов\'язково)';

  @override
  String get pendantStopSendNote => 'Надіслати нотатку';

  @override
  String get pendantStopQuestionThanks => 'Дякуємо, що поділилися своїм відгуком';

  @override
  String get pendantNotConnected => 'Підвіска не підключена. Підключіть для синхронізації.';

  @override
  String get everythingSynced => 'Все вже синхронізовано.';

  @override
  String get recordingsNotSynced => 'У вас є записи, які ще не синхронізовано.';

  @override
  String get syncingBackground => 'Ми продовжимо синхронізацію ваших записів у фоновому режимі.';

  @override
  String get noConversationsYet => 'Ще немає розмов';

  @override
  String get noStarredConversations => 'Немає обраних бесід';

  @override
  String get starConversationHint =>
      'Щоб позначити розмову зірочкою, відкрийте її та натисніть іконку зірки в заголовку.';

  @override
  String get searchConversations => 'Пошук розмов';

  @override
  String selectedCount(int count) {
    return 'Вибрано: $count';
  }

  @override
  String get merge => 'Об\'єднати';

  @override
  String get mergeConversations => 'Об\'єднати розмови';

  @override
  String mergeConversationsMessage(int count) {
    return 'Це об\'єднає $count розмов в одну. Початкові розмови буде видалено без можливості відновлення.';
  }

  @override
  String get mergingInBackground => 'Об\'єднання у фоновому режимі. Це може зайняти деякий час.';

  @override
  String get failedToStartMerge => 'Не вдалося розпочати об\'єднання';

  @override
  String get askAnything => 'Запитайте що завгодно';

  @override
  String get noMessagesYet => 'Повідомлень поки немає!\nЧому б не почати розмову?';

  @override
  String get deletingMessages => 'Видалення ваших повідомлень з пам\'яті Omi…';

  @override
  String get messageCopied => '✨ Повідомлення скопійовано в буфер обміну';

  @override
  String get cannotReportOwnMessage => 'Ви не можете поскаржитись на власні повідомлення.';

  @override
  String get reportMessage => 'Повідомити про повідомлення';

  @override
  String get reportMessageConfirm => 'Поскаржитися на це повідомлення?';

  @override
  String get messageReported => 'Повідомлення успішно відправлено.';

  @override
  String get thankYouFeedback => 'Дякуємо за ваш відгук!';

  @override
  String get clearChat => 'Очистити чат';

  @override
  String get clearChatConfirm => 'Усі повідомлення в цьому чаті буде видалено. Цю дію неможливо скасувати.';

  @override
  String get maxFilesLimit => 'Ви можете завантажити лише 4 файли за раз';

  @override
  String get chatWithOmi => 'Чат з Omi';

  @override
  String get apps => 'Додатки';

  @override
  String get noAppsFound => 'Додатків не знайдено';

  @override
  String get tryAdjustingSearch => 'Спробуйте змінити пошуковий запит або фільтри';

  @override
  String get createYourOwnApp => 'Створіть власний додаток';

  @override
  String get searchApps => 'Шукати додатки';

  @override
  String get myApps => 'Створено мною';

  @override
  String get installedApps => 'Встановлені додатки';

  @override
  String get unableToFetchApps =>
      'Не вдалося завантажити додатки :(\n\nБудь ласка, перевірте підключення до інтернету та спробуйте ще раз.';

  @override
  String get aboutOmi => 'Про Omi';

  @override
  String get privacyPolicy => 'Політикою конфіденційності';

  @override
  String get visitWebsite => 'Відвідати веб-сайт';

  @override
  String get helpOrInquiries => 'Допомога чи запитання?';

  @override
  String get joinCommunity => 'Приєднуйтесь до спільноти!';

  @override
  String get deleteAccountTitle => 'Видалити обліковий запис';

  @override
  String get deleteAccountConfirm => 'Ви впевнені, що хочете видалити свій обліковий запис?';

  @override
  String get cannotBeUndone => 'Це не можна скасувати.';

  @override
  String get allDataErased => 'Ваші спогади й розмови буде видалено.';

  @override
  String get appsDisconnected => 'Ваші застосунки й інтеграції буде від’єднано.';

  @override
  String get exportBeforeDelete =>
      'Ви можете експортувати свої дані перед видаленням облікового запису, але після видалення їх неможливо буде відновити.';

  @override
  String get deleteAccountCheckbox =>
      'Я розумію, що видалення мого облікового запису є остаточним, і всі дані, включно зі спогадами та розмовами, будуть втрачені і не можуть бути відновлені.';

  @override
  String get areYouSure => 'Ви впевнені?';

  @override
  String get deleteAccountFinal =>
      'Ця дія є незворотною та назавжди видалить ваш обліковий запис і всі пов\'язані дані. Ви впевнені, що хочете продовжити?';

  @override
  String get deleteNow => 'Видалити зараз';

  @override
  String get goBack => 'Повернутися';

  @override
  String get checkBoxToConfirm =>
      'Встановіть прапорець, щоб підтвердити, що ви розумієте, що видалення облікового запису є остаточним і незворотним.';

  @override
  String get profile => 'Профіль';

  @override
  String get name => 'Ім\'я';

  @override
  String get email => 'Електронна пошта';

  @override
  String get customVocabulary => 'Користувацький Словник';

  @override
  String get identifyingOthers => 'Ідентифікація Інших';

  @override
  String get paymentMethods => 'Способи Оплати';

  @override
  String get conversationDisplay => 'Відображення Розмов';

  @override
  String get dataPrivacy => 'Конфіденційність Даних';

  @override
  String get userId => 'ID Користувача';

  @override
  String get notSet => 'Не задано';

  @override
  String get userIdCopied => 'ID користувача скопійовано до буфера обміну';

  @override
  String get systemDefault => 'За замовчуванням системи';

  @override
  String get planAndUsage => 'План та використання';

  @override
  String get offlineSync => 'Офлайн синхронізація';

  @override
  String get autoSync => 'Автоматична синхронізація';

  @override
  String get autoSyncDescription => 'Автоматично синхронізувати офлайн-записи під час підключення пристрою';

  @override
  String get omiButtonActions => 'Дії кнопки Omi';

  @override
  String get deviceSettings => 'Налаштування пристрою';

  @override
  String get integrations => 'Інтеграції';

  @override
  String get suggestFeature => 'Запропонувати функцію';

  @override
  String get helpCenter => 'Центр допомоги';

  @override
  String get developerSettings => 'Налаштування розробника';

  @override
  String get getOmiForMac => 'Отримати Omi для Mac';

  @override
  String get referralProgram => 'Реферальна програма';

  @override
  String get signOut => 'Вийти';

  @override
  String get appAndDeviceCopied => 'Деталі додатка та пристрою скопійовано';

  @override
  String get wrapped2025 => 'Підсумки 2025';

  @override
  String get yourPrivacyYourControl => 'Ваша конфіденційність, ваш контроль';

  @override
  String get learnMore => 'Дізнатися більше…';

  @override
  String get dataProtectionLevel => 'Рівень захисту даних';

  @override
  String get appAccess => 'Доступ додатків';

  @override
  String get appAccessDesc =>
      'Наступні додатки можуть отримувати доступ до ваших даних. Натисніть на додаток, щоб керувати його дозволами.';

  @override
  String get noAppsExternalAccess => 'Жоден встановлений додаток не має зовнішнього доступу до ваших даних.';

  @override
  String get deviceName => 'Назва пристрою';

  @override
  String get deviceId => 'ID пристрою';

  @override
  String get firmware => 'Прошивка';

  @override
  String get sdCardSync => 'Синхронізація SD-карти';

  @override
  String get hardwareRevision => 'Ревізія апаратного забезпечення';

  @override
  String get modelNumber => 'Номер моделі';

  @override
  String get manufacturer => 'Виробник';

  @override
  String get doubleTap => 'Подвійне натискання';

  @override
  String get ledBrightness => 'Яскравість світлодіода';

  @override
  String get micGain => 'Підсилення мікрофона';

  @override
  String get disconnect => 'Відключити';

  @override
  String get forgetDevice => 'Забути пристрій';

  @override
  String get chargingIssues => 'Проблеми із зарядкою';

  @override
  String get disconnectDevice => 'Від\'єднати пристрій';

  @override
  String get unpairDevice => 'Скасувати з\'єднання пристрою';

  @override
  String get unpairAndForget => 'Роз\'єднати та забути пристрій';

  @override
  String get deviceDisconnectedMessage => 'Ваш Omi було відключено 😔';

  @override
  String get deviceUnpairedMessage =>
      'З\'єднання пристрою скасовано. Перейдіть до Налаштування > Bluetooth і забудьте пристрій, щоб завершити скасування з\'єднання.';

  @override
  String get unpairDialogTitle => 'Роз\'єднати пристрій';

  @override
  String get unpairDialogMessage =>
      'Це роз\'єднає пристрій, щоб його можна було підключити до іншого телефону. Вам потрібно буде перейти до Налаштування > Bluetooth і забути пристрій, щоб завершити процес.';

  @override
  String get deviceLastKnownLocation => 'Остання відома локація';

  @override
  String get deviceApproximateLocation => 'Приблизна остання локація';

  @override
  String deviceLastSeenWhen(String when) {
    return 'Востаннє на зв\'язку $when';
  }

  @override
  String get deviceLastSeenJustNow => 'Востаннє на зв\'язку щойно';

  @override
  String deviceLocationSavedWhen(String when) {
    return 'Локацію збережено $when, до від\'єднання пристрою';
  }

  @override
  String get openInMaps => 'Відкрити у Картах';

  @override
  String get deviceSaveLastLocation => 'Зберегти останню локацію';

  @override
  String get deviceSaveLastLocationDesc =>
      'Надайте доступ до локації, щоб бачити, де ваш пристрій від\'єднається наступного разу.';

  @override
  String get deviceNotConnected => 'Пристрій не підключено';

  @override
  String get connectDeviceMessage =>
      'Підключіть свій пристрій Omi для доступу до\nналаштувань пристрою та налаштування';

  @override
  String get deviceInfoSection => 'Інформація про пристрій';

  @override
  String get customizationSection => 'Налаштування';

  @override
  String get hardwareSection => 'Апаратне забезпечення';

  @override
  String get v2Undetected => 'Офлайн-синхронізація недоступна';

  @override
  String get v2UndetectedMessage =>
      'Для офлайн-синхронізації потрібен підключений пристрій Omi з картою пам’яті SD. Ваш поточний пристрій це не підтримує.';

  @override
  String get endConversation => 'Завершити розмову';

  @override
  String get pauseResume => 'Призупинити/Відновити';

  @override
  String get starConversation => 'Позначити розмову';

  @override
  String get doubleTapAction => 'Дія подвійного натискання';

  @override
  String get endAndProcess => 'Завершити та обробити розмову';

  @override
  String get pauseResumeRecording => 'Призупинити/Відновити запис';

  @override
  String get starOngoing => 'Позначити поточну розмову';

  @override
  String get off => 'Вимк.';

  @override
  String get max => 'Максимум';

  @override
  String get mute => 'Без звуку';

  @override
  String get quiet => 'Тихо';

  @override
  String get normal => 'Нормально';

  @override
  String get high => 'Високо';

  @override
  String get micGainDescMuted => 'Мікрофон вимкнено';

  @override
  String get micGainDescLow => 'Дуже тихо - для гучного середовища';

  @override
  String get micGainDescModerate => 'Тихо - для помірного шуму';

  @override
  String get micGainDescNeutral => 'Нейтрально - збалансований запис';

  @override
  String get micGainDescSlightlyBoosted => 'Трохи посилено - нормальне використання';

  @override
  String get micGainDescBoosted => 'Посилено - для тихого середовища';

  @override
  String get micGainDescHigh => 'Високо - для далеких або тихих голосів';

  @override
  String get micGainDescVeryHigh => 'Дуже високо - для дуже тихих джерел';

  @override
  String get micGainDescMax => 'Максимум - використовувати обережно';

  @override
  String get developerSettingsTitle => 'Налаштування розробника';

  @override
  String get saving => 'Збереження…';

  @override
  String get beta => 'БЕТА';

  @override
  String get transcription => 'Транскрипція';

  @override
  String get conversationTimeout => 'Час очікування розмови';

  @override
  String get conversationTimeoutConfig => 'Скільки Omi чекає в тиші, перш ніж завершити розмову';

  @override
  String get importData => 'Імпортувати дані';

  @override
  String get debugDiagnostics => 'Налагодження та діагностика';

  @override
  String get endpointUrl => 'URL кінцевої точки';

  @override
  String get noApiKeys => 'API-ключів поки немає';

  @override
  String get createKeyToStart => 'Створіть ключ, щоб почати';

  @override
  String get createKey => 'Створити Ключ';

  @override
  String get docs => 'Документація';

  @override
  String get yourOmiInsights => 'Ваша статистика Omi';

  @override
  String get today => 'Сьогодні';

  @override
  String get thisMonth => 'Цей місяць';

  @override
  String get thisYear => 'Цей рік';

  @override
  String get allTime => 'За весь час';

  @override
  String get noActivityYet => 'Активності поки немає';

  @override
  String get startConversationToSeeInsights => 'Почніть розмову з Omi,\nщоб побачити статистику використання тут.';

  @override
  String get listening => 'Прослуховування';

  @override
  String get listeningSubtitle => 'Загальний час активного прослуховування Omi.';

  @override
  String get understanding => 'Розуміння';

  @override
  String get providing => 'Надання';

  @override
  String get providingSubtitle => 'Завдання та нотатки, зафіксовані автоматично.';

  @override
  String get remembering => 'Запам\'ятовування';

  @override
  String get unlimitedPlan => 'Omi Pro';

  @override
  String get managePlan => 'Керувати планом';

  @override
  String cancelAtPeriodEnd(String date) {
    return 'Ваш план буде скасовано $date.';
  }

  @override
  String get basicPlan => 'Безкоштовний план';

  @override
  String usageLimitMessage(String used, int limit) {
    return '$used з $limit хв використано';
  }

  @override
  String get upgrade => 'Оновити';

  @override
  String get upgradeToUnlimited => 'Оновити до Omi Pro';

  @override
  String basicPlanDesc(int limit) {
    return 'Ваш план включає $limit безкоштовних хвилин на місяць. Оновіть, щоб отримати необмежений доступ.';
  }

  @override
  String get shareStatsMessage => 'Ділюся своєю статистикою Omi! (omi.me - ваш завжди активний AI-асистент)';

  @override
  String get sharePeriodToday => 'Сьогодні Omi:';

  @override
  String get sharePeriodMonth => 'Цього місяця Omi:';

  @override
  String get sharePeriodYear => 'Цього року Omi:';

  @override
  String get sharePeriodAllTime => 'Загалом Omi:';

  @override
  String shareStatsListened(String minutes) {
    return '🎧 Прослухав $minutes хвилин';
  }

  @override
  String shareStatsWords(String words) {
    return '🧠 Зрозумів $words слів';
  }

  @override
  String shareStatsInsights(String count) {
    return '✨ Надав $count insights';
  }

  @override
  String shareStatsMemories(String count) {
    return '📚 Запам\'ятав $count спогадів';
  }

  @override
  String get debugLogs => 'Журнали налагодження';

  @override
  String get debugLogsAutoDelete => 'Автоматичне видалення через 3 дні.';

  @override
  String get noLogFilesFound => 'Файли журналу не знайдено.';

  @override
  String get omiDebugLog => 'Журнал налагодження Omi';

  @override
  String get logShared => 'Журнал надіслано';

  @override
  String get selectLogFile => 'Вибрати файл журналу';

  @override
  String get shareLogs => 'Поділитися журналами';

  @override
  String get debugLogCleared => 'Журнал налагодження очищено';

  @override
  String get exportStarted => 'Експорт розпочато. Це може зайняти кілька секунд…';

  @override
  String get exportAllData => 'Експортувати всі дані';

  @override
  String get exportDataDesc => 'Експортувати розмови у файл JSON';

  @override
  String get exportedConversations => 'Експортовані розмови з Omi';

  @override
  String get exportShared => 'Експорт надіслано';

  @override
  String get deleteKnowledgeGraphTitle => 'Видалити граф знань?';

  @override
  String get knowledgeGraphDeleted => 'Граф знань видалено';

  @override
  String deleteGraphFailed(String error) {
    return 'Не вдалося видалити граф: $error';
  }

  @override
  String get deleteKnowledgeGraph => 'Видалити граф знань';

  @override
  String get mcp => 'MCP';

  @override
  String get mcpServer => 'MCP-сервер';

  @override
  String get mcpServerDesc => 'Підключіть AI-асистентів до ваших даних';

  @override
  String get serverUrl => 'URL сервера';

  @override
  String get urlCopied => 'URL скопійовано';

  @override
  String get apiKeyAuth => 'Автентифікація API-ключем';

  @override
  String get header => 'Заголовок';

  @override
  String get authorizationBearer => 'Авторизація: Bearer <key>';

  @override
  String get oauth => 'OAuth';

  @override
  String get clientId => 'ID клієнта';

  @override
  String get clientSecret => 'Секрет клієнта';

  @override
  String get useMcpApiKey => 'Використовуйте свій MCP API-ключ';

  @override
  String get webhooks => 'Вебхуки';

  @override
  String get conversationEvents => 'Події розмови';

  @override
  String get newConversationCreated => 'Створено нову розмову';

  @override
  String get realtimeTranscript => 'Транскрипт у реальному часі';

  @override
  String get transcriptReceived => 'Транскрипцію отримано';

  @override
  String get audioBytes => 'Аудіо байти';

  @override
  String get audioDataReceived => 'Аудіо дані отримано';

  @override
  String get intervalSeconds => 'Інтервал (секунди)';

  @override
  String get daySummary => 'Підсумок дня';

  @override
  String get summaryGenerated => 'Підсумок згенеровано';

  @override
  String get claudeDesktop => 'Claude Desktop';

  @override
  String get copyConfig => 'Копіювати конфігурацію';

  @override
  String get configCopied => 'Конфігурацію скопійовано до буфера обміну';

  @override
  String get listeningMins => 'Прослуховування (хв)';

  @override
  String get understandingWords => 'Розуміння (слів)';

  @override
  String get insights => 'Ідеї';

  @override
  String get memories => 'Спогади';

  @override
  String minsUsedThisMonth(String used, int limit) {
    return '$used з $limit хв використано цього місяця';
  }

  @override
  String get visibility => 'Видимість';

  @override
  String get visibilitySubtitle => 'Керуйте тим, які розмови відображаються у вашому списку';

  @override
  String get showShortConversations => 'Показувати короткі розмови';

  @override
  String get showShortConversationsDesc => 'Відображати розмови коротші за поріг';

  @override
  String get showDiscardedConversations => 'Показувати відфільтровані розмови';

  @override
  String get showDiscardedConversationsDesc => 'Включати відфільтровані та фонові шумові розмови на головному екрані';

  @override
  String get shortConversationThreshold => 'Поріг коротких розмов';

  @override
  String get shortConversationThresholdSubtitle =>
      'Розмови коротші за це значення будуть приховані, якщо не увімкнено вище';

  @override
  String get durationThreshold => 'Поріг тривалості';

  @override
  String get durationThresholdDesc => 'Приховувати розмови коротші за це';

  @override
  String minLabel(int count) {
    return '$count хв';
  }

  @override
  String get customVocabularyTitle => 'Власний словник';

  @override
  String get addWords => 'Додати слова';

  @override
  String get addWordsDesc => 'Імена, терміни або незвичні слова';

  @override
  String get vocabularyHint => 'Omi, Callie, OpenAI';

  @override
  String get connect => 'Підключити';

  @override
  String get comingSoon => 'Незабаром';

  @override
  String get integrationsFooter => 'Підключіть свої додатки для перегляду даних та метрик у чаті.';

  @override
  String get completeAuthInBrowser =>
      'Будь ласка, завершіть автентифікацію у браузері. Після завершення поверніться до додатка.';

  @override
  String failedToStartAuth(String appName) {
    return 'Не вдалося розпочати автентифікацію $appName';
  }

  @override
  String disconnectAppTitle(String appName) {
    return 'Відключити $appName?';
  }

  @override
  String disconnectAppMessage(String appName) {
    return 'Ви можете знову підключити $appName будь-коли.';
  }

  @override
  String disconnectedFrom(String appName) {
    return 'Відключено від $appName';
  }

  @override
  String get failedToDisconnect => 'Не вдалося відключитись';

  @override
  String connectTo(String appName) {
    return 'Підключитись до $appName';
  }

  @override
  String authAccessMessage(String appName) {
    return 'Вам потрібно авторизувати Omi для доступу до ваших даних $appName. Це відкриє ваш браузер для автентифікації.';
  }

  @override
  String get continueAction => 'Продовжити';

  @override
  String get languageTitle => 'Мова';

  @override
  String get primaryLanguage => 'Основна мова';

  @override
  String get automaticTranslation => 'Автоматичний переклад';

  @override
  String get detectLanguages => 'Виявлення 10+ мов';

  @override
  String get authorizeSavingRecordings => 'Авторизувати збереження записів';

  @override
  String get thanksForAuthorizing => 'Дякуємо за авторизацію!';

  @override
  String get needYourPermission => 'Нам потрібен ваш дозвіл';

  @override
  String get alreadyGavePermission =>
      'Ви вже надали нам дозвіл на збереження ваших записів. Нагадуємо, навіщо це потрібно:';

  @override
  String get wouldLikePermission => 'Ми хотіли б отримати ваш дозвіл на збереження ваших голосових записів. Ось чому:';

  @override
  String get improveSpeechProfile => 'Покращити ваш мовний профіль';

  @override
  String get improveSpeechProfileDesc =>
      'Ми використовуємо записи для подальшого навчання та покращення вашого особистого мовного профілю.';

  @override
  String get trainFamilyProfiles => 'Навчити профілі для друзів та родини';

  @override
  String get trainFamilyProfilesDesc =>
      'Ваші записи допомагають нам розпізнавати та створювати профілі для ваших друзів та родини.';

  @override
  String get enhanceTranscriptAccuracy => 'Покращити точність транскрипції';

  @override
  String get legalNotice =>
      'Юридичне повідомлення: Законність запису та зберігання голосових даних може відрізнятися залежно від вашого місцезнаходження та того, як ви використовуєте цю функцію. Ви несете відповідальність за дотримання місцевих законів та правил.';

  @override
  String get alreadyAuthorized => 'Вже авторизовано';

  @override
  String get authorize => 'Авторизувати';

  @override
  String get revokeAuthorization => 'Відкликати авторизацію';

  @override
  String get authorizationSuccessful => 'Авторизація успішна!';

  @override
  String get failedToAuthorize => 'Не вдалося авторизувати. Будь ласка, спробуйте ще раз.';

  @override
  String get authorizationRevoked => 'Авторизацію відкликано.';

  @override
  String get recordingsDeleted => 'Записи видалено.';

  @override
  String get failedToRevoke => 'Не вдалося відкликати авторизацію. Будь ласка, спробуйте ще раз.';

  @override
  String get permissionRevokedTitle => 'Дозвіл відкликано';

  @override
  String get permissionRevokedMessage => 'Чи хочете ви також видалити всі ваші існуючі записи?';

  @override
  String get yes => 'Так';

  @override
  String get editName => 'Редагувати ім\'я';

  @override
  String get howShouldOmiCallYou => 'Як Omi має до вас звертатися?';

  @override
  String get enterYourName => 'Введіть ваше ім\'я';

  @override
  String get nameCannotBeEmpty => 'Ім\'я не може бути порожнім';

  @override
  String get nameUpdatedSuccessfully => 'Ім\'я успішно оновлено!';

  @override
  String calendarReadSelectionHelp(String calendar) {
    return 'Читати вибрані календарі. Нові події використовують $calendar.';
  }

  @override
  String get calendarSettings => 'Налаштування календаря';

  @override
  String get calendarProviders => 'Провайдери календаря';

  @override
  String get macOsCalendar => 'Календар macOS';

  @override
  String get connectMacOsCalendar => 'Підключіть свій локальний календар macOS';

  @override
  String get googleCalendar => 'Google Календар';

  @override
  String get syncGoogleAccount => 'Синхронізація з вашим обліковим записом Google';

  @override
  String get showMeetingsMenuBar => 'Показувати майбутні зустрічі у меню';

  @override
  String get showMeetingsMenuBarDesc => 'Відображати вашу наступну зустріч та час до її початку у меню macOS';

  @override
  String get showEventsNoParticipants => 'Показувати події без учасників';

  @override
  String get showEventsNoParticipantsDesc => 'Коли увімкнено, показує події без учасників або відео-посилання.';

  @override
  String get yourMeetings => 'Ваші зустрічі';

  @override
  String get refresh => 'Оновити';

  @override
  String get noUpcomingMeetings => 'Немає майбутніх зустрічей';

  @override
  String get checkingNextDays => 'Перевірка наступних 30 днів';

  @override
  String get tomorrow => 'Завтра';

  @override
  String get googleCalendarComingSoon => 'Інтеграція з Google Календарем незабаром!';

  @override
  String connectedAsUser(String userId) {
    return 'Підключено як користувач: $userId';
  }

  @override
  String get defaultWorkspace => 'Робочий простір за замовчуванням';

  @override
  String get tasksCreatedInWorkspace => 'Завдання будуть створені у цьому робочому просторі';

  @override
  String get defaultProjectOptional => 'Проект за замовчуванням (необов\'язково)';

  @override
  String get leaveUnselectedTasks => 'Залиште невибраним для створення завдань без проекту';

  @override
  String get noProjectsInWorkspace => 'У цьому робочому просторі не знайдено проектів';

  @override
  String get conversationTimeoutDesc => 'Виберіть, скільки часу чекати в тиші перед автоматичним завершенням розмови:';

  @override
  String get timeout2Minutes => '2 хвилини';

  @override
  String get timeout2MinutesDesc => 'Завершити розмову після 2 хвилин тиші';

  @override
  String get timeout5Minutes => '5 хвилин';

  @override
  String get timeout5MinutesDesc => 'Завершити розмову після 5 хвилин тиші';

  @override
  String get timeout10Minutes => '10 хвилин';

  @override
  String get timeout10MinutesDesc => 'Завершити розмову після 10 хвилин тиші';

  @override
  String get timeout30Minutes => '30 хвилин';

  @override
  String get timeout30MinutesDesc => 'Завершити розмову після 30 хвилин тиші';

  @override
  String get timeout4Hours => '4 години';

  @override
  String get timeout4HoursDesc => 'Завершити розмову після 4 годин тиші';

  @override
  String get conversationEndAfterHours => 'Розмови тепер завершуватимуться після 4 годин тиші';

  @override
  String conversationEndAfterMinutes(int minutes) {
    return 'Розмови тепер завершуватимуться після $minutes хвилин тиші';
  }

  @override
  String get tellUsPrimaryLanguage => 'Вкажіть свою основну мову';

  @override
  String get languageForTranscription => 'Omi використовує цю мову для транскрибування, підсумків і спогадів.';

  @override
  String get singleLanguageModeInfo => 'Режим однієї мови увімкнено. Переклад вимкнено для вищої точності.';

  @override
  String get searchLanguageHint => 'Шукайте мову за назвою або кодом';

  @override
  String get noLanguagesFound => 'Мови не знайдені';

  @override
  String get skip => 'Пропустити';

  @override
  String languageSetTo(String language) {
    return 'Мову встановлено на $language';
  }

  @override
  String get failedToSetLanguage => 'Не вдалося встановити мову';

  @override
  String appSettings(String appName) {
    return 'Налаштування $appName';
  }

  @override
  String disconnectFromApp(String appName) {
    return 'Відключитись від $appName?';
  }

  @override
  String disconnectFromAppDesc(String appName) {
    return 'Це видалить вашу автентифікацію $appName. Вам потрібно буде підключитися знову, щоб використовувати це.';
  }

  @override
  String connectedToApp(String appName) {
    return 'Підключено до $appName';
  }

  @override
  String get account => 'Обліковий запис';

  @override
  String actionItemsSyncedTo(String appName) {
    return 'Ваші завдання будуть синхронізовані з вашим обліковим записом $appName';
  }

  @override
  String get defaultSpace => 'Простір за замовчуванням';

  @override
  String get selectSpaceInWorkspace => 'Виберіть простір у вашому робочому просторі';

  @override
  String get noSpacesInWorkspace => 'У цьому робочому просторі не знайдено просторів';

  @override
  String get defaultList => 'Список за замовчуванням';

  @override
  String get tasksAddedToList => 'Завдання будуть додані до цього списку';

  @override
  String get noListsInSpace => 'У цьому просторі не знайдено списків';

  @override
  String failedToLoadRepos(String error) {
    return 'Не вдалося завантажити репозиторії: $error';
  }

  @override
  String get defaultRepoSaved => 'Репозиторій за замовчуванням збережено';

  @override
  String get failedToSaveDefaultRepo => 'Не вдалося зберегти репозиторій за замовчуванням';

  @override
  String get defaultRepository => 'Репозиторій за замовчуванням';

  @override
  String get selectDefaultRepoDesc =>
      'Виберіть репозиторій за замовчуванням для створення issues. Ви все ще можете вказати інший репозиторій під час створення issues.';

  @override
  String get noReposFound => 'Репозиторіїв не знайдено';

  @override
  String get private => 'Приватна';

  @override
  String updatedDate(String date) {
    return 'Оновлено $date';
  }

  @override
  String get yesterday => 'Вчора';

  @override
  String daysAgo(int count) {
    return '$count днів тому';
  }

  @override
  String get oneWeekAgo => '1 тиждень тому';

  @override
  String weeksAgo(int count) {
    return '$count тижнів тому';
  }

  @override
  String get oneMonthAgo => '1 місяць тому';

  @override
  String monthsAgo(int count) {
    return '$count місяців тому';
  }

  @override
  String get issuesCreatedInRepo => 'Issues будуть створені у вашому репозиторії за замовчуванням';

  @override
  String get taskIntegrations => 'Інтеграції завдань';

  @override
  String get configureSettings => 'Налаштувати параметри';

  @override
  String get completeAuthBrowser =>
      'Будь ласка, завершіть автентифікацію у браузері. Після завершення поверніться до додатка.';

  @override
  String failedToStartAppAuth(String appName) {
    return 'Не вдалося розпочати автентифікацію $appName';
  }

  @override
  String connectToAppTitle(String appName) {
    return 'Підключитися до $appName';
  }

  @override
  String authorizeOmiForTasks(String appName) {
    return 'Вам потрібно авторизувати Omi для створення завдань у вашому обліковому записі $appName. Це відкриє ваш браузер для автентифікації.';
  }

  @override
  String get continueButton => 'Продовжити';

  @override
  String appIntegration(String appName) {
    return 'Інтеграція $appName';
  }

  @override
  String integrationComingSoon(String appName) {
    return '$appName ще не підтримується.';
  }

  @override
  String get gotIt => 'Зрозуміло';

  @override
  String get tasksExportedOneApp => 'Завдання можна експортувати в один додаток за раз.';

  @override
  String get completeYourUpgrade => 'Завершіть оновлення';

  @override
  String get importConfiguration => 'Імпортувати конфігурацію';

  @override
  String get exportConfiguration => 'Експортувати конфігурацію';

  @override
  String get bringYourOwn => 'Використовуйте власний';

  @override
  String get payYourSttProvider => 'Безкоштовно в Omi. Ви платите провайдеру транскрибування напряму.';

  @override
  String get omiUnlimited => 'Omi Безлімітний';

  @override
  String get hostRequired => 'Хост обов\'язковий';

  @override
  String get validPortRequired => 'Потрібен дійсний порт';

  @override
  String get validWebsocketUrlRequired => 'Потрібен дійсний URL WebSocket (wss://)';

  @override
  String get apiUrlRequired => 'API URL обов\'язковий';

  @override
  String get apiKeyRequired => 'API-ключ обов\'язковий';

  @override
  String get invalidJsonConfig => 'Недійсна конфігурація JSON';

  @override
  String errorSaving(String error) {
    return 'Помилка збереження: $error';
  }

  @override
  String get configCopiedToClipboard => 'Конфігурацію скопійовано до буфера обміну';

  @override
  String get pasteJsonConfig => 'Вставте свою конфігурацію JSON нижче:';

  @override
  String get addApiKeyAfterImport => 'Вам потрібно буде додати власний API-ключ після імпорту';

  @override
  String get paste => 'Вставити';

  @override
  String get import => 'Імпортувати';

  @override
  String get invalidProviderInConfig => 'Недійсний провайдер у конфігурації';

  @override
  String importedConfig(String providerName) {
    return 'Імпортовано конфігурацію $providerName';
  }

  @override
  String invalidJson(String error) {
    return 'Недійсний JSON: $error';
  }

  @override
  String get provider => 'Провайдер';

  @override
  String get live => 'В реальному часі';

  @override
  String get onDevice => 'На пристрої';

  @override
  String get apiUrl => 'URL API';

  @override
  String get enterSttHttpEndpoint => 'Введіть свою HTTP кінцеву точку STT';

  @override
  String get websocketUrl => 'URL WebSocket';

  @override
  String get enterLiveSttWebsocket => 'Введіть свою WebSocket кінцеву точку STT в реальному часі';

  @override
  String get apiKey => 'API ключ';

  @override
  String get enterApiKey => 'Введіть свій API-ключ';

  @override
  String get storedLocallyNeverShared =>
      'Ключ API зберігається на цьому телефоні й надсилається вашому постачальнику послуг розшифровки.';

  @override
  String get host => 'Хост';

  @override
  String get port => 'Порт';

  @override
  String get advanced => 'Розширені';

  @override
  String get configuration => 'Конфігурація';

  @override
  String get requestConfiguration => 'Конфігурація запиту';

  @override
  String get responseSchema => 'Схема відповіді';

  @override
  String get modified => 'Змінено';

  @override
  String get resetRequestConfig => 'Скинути конфігурацію запиту до значень за замовчуванням';

  @override
  String get logs => 'Журнали';

  @override
  String get logsCopied => 'Журнали скопійовано';

  @override
  String get noLogsYet =>
      'Журналів поки немає. Запишіть щось, щоб побачити запити до вашого провайдера транскрибування.';

  @override
  String deviceUsesCodec(String device, String reason) {
    return '$device записує у форматі, який цей провайдер не може прочитати ($reason), тож натомість буде використано транскрибування Omi.';
  }

  @override
  String get omiTranscription => 'Транскрипція Omi';

  @override
  String get instantSpeakerLabels => 'Миттєві мітки спікерів';

  @override
  String get languageTranslation => 'Переклад 100+ мов';

  @override
  String get autoLanguageDetection => 'Автоматичне визначення мови';

  @override
  String get saveChanges => 'Зберегти зміни';

  @override
  String get resetToDefault => 'Скинути до типового';

  @override
  String get viewTemplate => 'Переглянути шаблон';

  @override
  String get trySomethingLike => 'Спробуйте щось подібне…';

  @override
  String get tryIt => 'Спробувати';

  @override
  String get creatingPlan => 'Створення плану';

  @override
  String get developingLogic => 'Розробка логіки';

  @override
  String get designingApp => 'Проектування додатка';

  @override
  String get generatingIconStep => 'Генерація іконки';

  @override
  String get finalTouches => 'Фінальні штрихи';

  @override
  String get processing => 'Обробка';

  @override
  String get features => 'Можливості';

  @override
  String get creatingYourApp => 'Створення вашого додатка…';

  @override
  String get generatingIcon => 'Генерація іконки…';

  @override
  String get whatShouldWeMake => 'Що ми повинні створити?';

  @override
  String get appName => 'App Name';

  @override
  String get description => 'Опис';

  @override
  String get publicLabel => 'Публічний';

  @override
  String get privateLabel => 'Приватний';

  @override
  String get free => 'Безкоштовно';

  @override
  String get perMonth => '/ Місяць';

  @override
  String get tailoredConversationSummaries => 'Персоналізовані підсумки розмов';

  @override
  String get customChatbotPersonality => 'Налаштована особистість чат-бота';

  @override
  String get makePublic => 'Зробити публічною';

  @override
  String get anyoneCanDiscover => 'Будь-хто може знайти ваш додаток';

  @override
  String get onlyYouCanUse => 'Лише ви можете використовувати цей додаток';

  @override
  String get paidApp => 'Платний додаток';

  @override
  String get usersPayToUse => 'Користувачі платять за використання вашого додатка';

  @override
  String get freeForEveryone => 'Безкоштовно для всіх';

  @override
  String get perMonthLabel => '/ місяць';

  @override
  String get creating => 'Створення…';

  @override
  String get createApp => 'Створити додаток';

  @override
  String get searchingForDevices => 'Пошук пристроїв';

  @override
  String devicesFoundNearby(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'пристрої',
      one: 'пристрій',
    );
    return '$count $_temp0 поруч';
  }

  @override
  String get pairingSuccessful => 'Ви під\'єднані!';

  @override
  String errorConnectingAppleWatch(String error) {
    return 'Помилка підключення до Apple Watch: $error';
  }

  @override
  String get dontShowAgain => 'Більше не показувати';

  @override
  String get iUnderstand => 'Я розумію';

  @override
  String get enableBluetooth => 'Увімкнути Bluetooth';

  @override
  String get bluetoothNeeded =>
      'Omi потребує Bluetooth для підключення до вашого носимого пристрою. Будь ласка, увімкніть Bluetooth та спробуйте ще раз.';

  @override
  String get contactSupport => 'Зв\'язатися з підтримкою?';

  @override
  String get connectLater => 'Підключити пізніше';

  @override
  String get grantPermissions => 'Надати дозволи';

  @override
  String get backgroundActivity => 'Фонова активність';

  @override
  String get backgroundActivityDesc =>
      'Omi може продовжувати запис, коли ваш екран вимкнено або ви користуєтеся іншим застосунком.';

  @override
  String get locationAccess => 'Доступ до місцезнаходження';

  @override
  String get locationAccessDesc => 'Щоб Omi міг позначати, де відбувалися ваші розмови.';

  @override
  String get notifications => 'Сповіщення';

  @override
  String get notificationsDesc =>
      'Щоб Omi міг надсилати підсумки розмов, нагадування про завдання та відповіді з ваших застосунків.';

  @override
  String get locationServiceDisabled => 'Служба визначення місцезнаходження вимкнена';

  @override
  String get locationServiceDisabledDesc =>
      'Служби геолокації на цьому пристрої вимкнено. Увімкніть їх у Налаштуваннях.';

  @override
  String get backgroundLocationDenied => 'Відмовлено в доступі до фонового місцезнаходження';

  @override
  String get backgroundLocationDeniedDesc =>
      'Будь ласка, перейдіть до налаштувань пристрою та встановіть дозвіл на місцезнаходження на \"Завжди дозволяти\"';

  @override
  String get lovingOmi => 'Подобається Omi?';

  @override
  String get maybeLater => 'Можливо пізніше';

  @override
  String get speechProfileIntro => 'Omi потрібно вивчити ваші цілі та голос. Ви зможете змінити це пізніше.';

  @override
  String get getStarted => 'Почати';

  @override
  String get allDone => 'Все готово!';

  @override
  String get skipThisQuestion => 'Пропустити це питання';

  @override
  String get skipForNow => 'Пропустити поки що';

  @override
  String get connectionError => 'Помилка підключення';

  @override
  String get connectionErrorDesc =>
      'Не вдалося підключитися до сервера. Будь ласка, перевірте підключення до інтернету та спробуйте ще раз.';

  @override
  String get invalidRecordingMultipleSpeakers => 'Виявлено недійсний запис';

  @override
  String get multipleSpeakersDesc =>
      'Схоже, що в записі кілька спікерів. Будь ласка, переконайтеся, що ви знаходитесь у тихому місці, та спробуйте ще раз.';

  @override
  String get discardedOnlyRecording => 'That recording was too short or empty to keep.';

  @override
  String get tooShortDesc => 'Недостатньо мовлення виявлено. Будь ласка, говоріть більше та спробуйте ще раз.';

  @override
  String get invalidRecordingDesc => 'Будь ласка, переконайтеся, що ви говорите щонайменше 5 секунд і не більше 90.';

  @override
  String get areYouThere => 'Ви тут?';

  @override
  String get noSpeechDesc =>
      'Ми не змогли виявити жодного мовлення. Будь ласка, переконайтеся, що ви говорите щонайменше 10 секунд і не більше 3 хвилин.';

  @override
  String get connectionLost => 'З\'єднання втрачено';

  @override
  String get connectionLostDesc =>
      'З\'єднання було перервано. Будь ласка, перевірте підключення до інтернету та спробуйте ще раз.';

  @override
  String get tryAgain => 'Спробувати ще раз';

  @override
  String get connectOmiOmiGlass => 'Підключити Omi / OmiGlass';

  @override
  String get continueWithoutDevice => 'Продовжити без пристрою';

  @override
  String get permissionsRequired => 'Потрібні дозволи';

  @override
  String get permissionsRequiredDesc =>
      'Цей додаток потребує дозволів Bluetooth та Місцезнаходження для правильної роботи. Будь ласка, увімкніть їх у налаштуваннях.';

  @override
  String get openSettings => 'Відкрити налаштування';

  @override
  String get whatsYourName => 'Як вас звати?';

  @override
  String get speakTranscribeSummarize => 'Ви говорите. Omi веде нотатки.';

  @override
  String get signInWithApple => 'Увійти через Apple';

  @override
  String get signInWithGoogle => 'Увійти через Google';

  @override
  String get byContinuingAgree => 'Продовжуючи, ви погоджуєтесь з нашою ';

  @override
  String get termsOfUse => 'Умовами використання';

  @override
  String get omiYourAiCompanion => 'Omi – ваш AI-компаньйон';

  @override
  String get captureEveryMoment => 'Omi записує ваші розмови та за вас\nскладає підсумок і завдання.';

  @override
  String get appleWatchSetup => 'Налаштування Apple Watch';

  @override
  String get permissionRequestedExclaim => 'Поверніться до свого Apple Watch';

  @override
  String get microphonePermission => 'Дозвольте Omi почути вас';

  @override
  String get permissionGrantedNow => 'Відкрийте Omi на своєму Apple Watch, а потім натисніть тут «Продовжити».';

  @override
  String get needMicrophonePermission =>
      'Omi потрібен доступ до мікрофона, щоб записувати розмови. Натисніть «Продовжити», потім виберіть, чи дозволити доступ на вашому iPhone. Якщо Omi закриється на вашому годиннику, відкрийте його знову.';

  @override
  String get grantPermissionButton => 'Продовжити';

  @override
  String get needHelp => 'Потрібна допомога?';

  @override
  String get troubleshootingSteps =>
      'Установіть і відкрийте Omi на годиннику. Якщо хочете записувати, дозвольте доступ до мікрофона. Якщо застосунок закриється, відкрийте його знову. Потім натисніть «Продовжити» на iPhone.';

  @override
  String get recordingStartedSuccessfully => 'Запис успішно розпочато!';

  @override
  String get permissionNotGrantedYet =>
      'Omi досі потрібен доступ до мікрофона. Перевірте налаштування, потім знову відкрийте Omi на годиннику.';

  @override
  String get errorRequestingPermission => 'Не вдалося запросити доступ до мікрофона. Спробуйте ще раз.';

  @override
  String get errorStartingRecording => 'Не вдалося перевірити з\'єднання з вашим Apple Watch. Спробуйте ще раз.';

  @override
  String get selectPrimaryLanguage => 'Виберіть свою основну мову';

  @override
  String get languageBenefits => 'Omi записуватиме те, що ви кажете, і створюватиме резюме та спогади цією мовою.';

  @override
  String get whatsYourPrimaryLanguage => 'Яка ваша основна мова?';

  @override
  String get selectYourLanguage => 'Виберіть свою мову';

  @override
  String get actionItemsTitle => 'Завдання';

  @override
  String get actionItemsDescription => 'Торкніться для редагування • Довге натискання для вибору • Проведіть для дій';

  @override
  String get tabToDo => 'До виконання';

  @override
  String get tabDone => 'Виконано';

  @override
  String get tabOld => 'Старі';

  @override
  String get emptyTodoMessage => '🎉 Все виконано!\nНемає завдань у черзі';

  @override
  String get emptyDoneMessage => 'Виконаних завдань поки немає';

  @override
  String get emptyOldMessage => '✅ Немає старих завдань';

  @override
  String get noItems => 'Немає елементів';

  @override
  String get actionItemMarkedIncomplete => 'Завдання позначено як невиконане';

  @override
  String get actionItemCompleted => 'Завдання виконано';

  @override
  String get deleteActionItemTitle => 'Видалити завдання';

  @override
  String get deleteActionItemMessage => 'Видалити це завдання?';

  @override
  String get deleteSelectedItemsTitle => 'Видалити вибрані елементи';

  @override
  String deleteSelectedItemsMessage(int count, String s) {
    return 'Видалити вибрані завдання ($count)$s?';
  }

  @override
  String actionItemDeletedResult(String description) {
    return 'Завдання \"$description\" видалено';
  }

  @override
  String itemsDeletedResult(int count, String s) {
    return '$count завдань$s видалено';
  }

  @override
  String get failedToDeleteItem => 'Не вдалося видалити завдання';

  @override
  String get failedToDeleteItems => 'Не вдалося видалити елементи';

  @override
  String get failedToDeleteSomeItems => 'Не вдалося видалити деякі елементи';

  @override
  String get welcomeActionItemsTitle => 'Готовий до завдань';

  @override
  String get welcomeActionItemsDescription =>
      'Ваш AI автоматично витягуватиме завдання з ваших розмов. Вони з\'являться тут після створення.';

  @override
  String get autoExtractionFeature => 'Автоматично витягуються з розмов';

  @override
  String get editSwipeFeature => 'Торкніться для редагування, проведіть для завершення або видалення';

  @override
  String itemsSelected(int count) {
    return 'Вибрано: $count';
  }

  @override
  String get selectAll => 'Вибрати все';

  @override
  String get deleteSelected => 'Видалити вибрані';

  @override
  String get searchMemories => 'Пошук спогадів';

  @override
  String get memoryDeleted => 'Спогад видалено';

  @override
  String get memoryHistoryPartial => 'Частина історії спогадів недоступна. Показано історію, отриману на цей момент.';

  @override
  String get memoryHistory => 'Історія';

  @override
  String get recordingWithYourPhone => 'Запис на телефон';

  @override
  String get wrapUp => 'Завершити';

  @override
  String get recordingDiscarded => 'Запис скасовано';

  @override
  String get undo => 'Скасувати';

  @override
  String get noMemoriesYet => 'Поки що немає спогадів';

  @override
  String get noAutoMemories => 'Автоматично витягнутих спогадів поки немає';

  @override
  String get noManualMemories => 'Власних спогадів поки немає';

  @override
  String get noMemoriesInCategories => 'Немає спогадів у цих категоріях';

  @override
  String get noMemoriesFound => 'Спогади не знайдено';

  @override
  String get addFirstMemory => 'Додати перший спогад';

  @override
  String get clearMemoryTitle => 'Очистити пам\'ять Omi';

  @override
  String get clearMemoryMessage => 'Усі ваші спогади буде видалено. Цю дію неможливо скасувати.';

  @override
  String get clearMemoryButton => 'Очистити пам\'ять';

  @override
  String get memoryClearedSuccess => 'Пам\'ять Omi про вас очищено';

  @override
  String get noMemoriesToDelete => 'Немає спогадів для видалення';

  @override
  String get createMemoryTooltip => 'Створити новий спогад';

  @override
  String get createActionItemTooltip => 'Створити нове завдання';

  @override
  String get memoryManagement => 'Керування пам\'яттю';

  @override
  String get filterMemories => 'Фільтрувати спогади';

  @override
  String totalMemoriesCount(int count) {
    return 'У вас є $count спогадів загалом';
  }

  @override
  String get publicMemories => 'Публічні спогади';

  @override
  String get privateMemories => 'Приватні спогади';

  @override
  String get makeAllPrivate => 'Зробити всі спогади приватними';

  @override
  String get makeAllPublic => 'Зробити всі спогади публічними';

  @override
  String get deleteAllMemories => 'Видалити всі спогади';

  @override
  String get allMemoriesPrivateResult => 'Всі спогади тепер приватні';

  @override
  String get allMemoriesPublicResult => 'Всі спогади тепер публічні';

  @override
  String get newMemory => '✨ Нова пам\'ять';

  @override
  String get editMemory => '✏️ Редагувати пам\'ять';

  @override
  String get pinAsBaseline => 'Закріпити як базове';

  @override
  String get unpinAsBaseline => 'Відкріпити від базового';

  @override
  String get baselineMemory => 'Базова пам\'ять';

  @override
  String get memoryContentHint => 'Я віддаю перевагу ранковим зустрічам.';

  @override
  String get failedToSaveMemory => 'Не вдалося зберегти. Будь ласка, перевірте підключення.';

  @override
  String get saveMemory => 'Зберегти спогад';

  @override
  String get retry => 'Повторити';

  @override
  String get createActionItem => 'Створити завдання';

  @override
  String get editActionItem => 'Редагувати завдання';

  @override
  String get actionItemDescriptionHint => 'Що потрібно зробити?';

  @override
  String get actionItemDescriptionEmpty => 'Опис завдання не може бути порожнім.';

  @override
  String get actionItemUpdated => 'Завдання оновлено';

  @override
  String get failedToUpdateActionItem => 'Не вдалося оновити завдання';

  @override
  String get actionItemCreated => 'Завдання створено';

  @override
  String get failedToCreateActionItem => 'Не вдалося створити завдання';

  @override
  String get dueDate => 'Термін виконання';

  @override
  String get time => 'Час';

  @override
  String get addDueDate => 'Додати термін виконання';

  @override
  String get pressDoneToSave => 'Натисніть готово для збереження';

  @override
  String get pressDoneToCreate => 'Натисніть готово для створення';

  @override
  String get filterAll => 'Всі';

  @override
  String get filterSystem => 'Про вас';

  @override
  String get filterInteresting => 'Інсайти';

  @override
  String get filterManual => 'Власні';

  @override
  String get completed => 'Завершено';

  @override
  String get markComplete => 'Позначити як виконане';

  @override
  String get actionItemDeleted => 'Завдання видалено';

  @override
  String get failedToDeleteActionItem => 'Не вдалося видалити завдання';

  @override
  String get deleteActionItemConfirmTitle => 'Видалити завдання';

  @override
  String get deleteActionItemConfirmMessage => 'Видалити це завдання?';

  @override
  String get appLanguage => 'Мова додатка';

  @override
  String get appInterfaceSectionTitle => 'Інтерфейс додатку';

  @override
  String get speechTranscriptionSectionTitle => 'Мовлення та транскрипція';

  @override
  String get languageSettingsHelperText =>
      'Мова додатка змінює меню та кнопки. Основна мова впливає на те, як транскрибуються ваші записи.';

  @override
  String get translationNotice => 'Повідомлення про переклад';

  @override
  String get translationNoticeMessage =>
      'Omi перекладає розмови на вашу основну мову. Оновіть її в будь-який час у Налаштування → Профілі.';

  @override
  String get pleaseCheckInternetConnection => 'Будь ласка, перевірте підключення до Інтернету та спробуйте ще раз';

  @override
  String get pleaseSelectReason => 'Будь ласка, виберіть причину';

  @override
  String get tellUsMoreWhatWentWrong => 'Розкажіть нам більше про те, що пішло не так…';

  @override
  String get selectText => 'Вибрати текст';

  @override
  String maximumGoalsAllowed(int count) {
    return 'Максимум $count цілей дозволено';
  }

  @override
  String get conversationCannotBeMerged => 'Цю розмову не можна об\'єднати (заблокована або вже об\'єднується)';

  @override
  String get pleaseEnterFolderName => 'Будь ласка, введіть ім\'я папки';

  @override
  String get failedToCreateFolder => 'Не вдалося створити папку';

  @override
  String get failedToUpdateFolder => 'Не вдалося оновити папку';

  @override
  String get folderName => 'Назва папки';

  @override
  String get descriptionOptional => 'Опис (необов\'язково)';

  @override
  String get failedToDeleteFolder => 'Не вдалося видалити папку';

  @override
  String get editFolder => 'Редагувати папку';

  @override
  String get deleteFolder => 'Видалити папку';

  @override
  String get transcriptCopiedToClipboard => 'Транскрипт скопійовано в буфер обміну';

  @override
  String get summaryCopiedToClipboard => 'Резюме скопійовано в буфер обміну';

  @override
  String get conversationUrlCouldNotBeShared => 'Не вдалося поділитися посиланням на розмову.';

  @override
  String get urlCopiedToClipboard => 'URL скопійовано в буфер обміну';

  @override
  String get exportTranscript => 'Експортувати транскрипт';

  @override
  String get exportSummary => 'Експортувати резюме';

  @override
  String get exportButton => 'Експортувати';

  @override
  String get actionItemsCopiedToClipboard => 'Завдання скопійовано в буфер обміну';

  @override
  String get summarize => 'Резюмувати';

  @override
  String get generateSummary => 'Створити підсумок';

  @override
  String get conversationNotFoundOrDeleted => 'Розмову не знайдено або вона була видалена';

  @override
  String get deleteMemory => 'Видалити пам\'ять';

  @override
  String get thisActionCannotBeUndone => 'Цю дію неможливо скасувати.';

  @override
  String memoriesCount(int count) {
    return '$count спогадів';
  }

  @override
  String get noMemoriesInCategory => 'У цій категорії поки немає спогадів';

  @override
  String get addYourFirstMemory => 'Додайте перший спогад';

  @override
  String get firmwareDisconnectUsb => 'Від\'єднайте USB';

  @override
  String get firmwareUsbWarning => 'USB-з\'єднання під час оновлень може пошкодити ваш пристрій.';

  @override
  String get firmwareBatteryRequirement => 'Батарея вище 30%';

  @override
  String get firmwareEnsureBattery => 'Переконайтеся, що ваш пристрій має 30% заряду батареї.';

  @override
  String get firmwareStableConnection => 'Стабільне з\'єднання';

  @override
  String get firmwareConnectWifi => 'Підключіться до WiFi або мобільної мережі.';

  @override
  String failedToStartUpdate(String error) {
    return 'Не вдалося почати оновлення: $error';
  }

  @override
  String get beforeUpdateMakeSure => 'Перед оновленням переконайтеся:';

  @override
  String get confirmed => 'Підтверджено!';

  @override
  String get release => 'Відпустіть';

  @override
  String get slideToUpdate => 'Проведіть для оновлення';

  @override
  String copiedToClipboard(String title) {
    return '$title скопійовано в буфер обміну';
  }

  @override
  String get batteryLevel => 'Рівень заряду';

  @override
  String get charging => 'Заряджається';

  @override
  String get productUpdate => 'Оновлення продукту';

  @override
  String get offline => 'Не в мережі';

  @override
  String get available => 'Доступно';

  @override
  String get unpairDeviceDialogTitle => 'Скасувати з\'єднання пристрою';

  @override
  String get unpairDeviceDialogMessage =>
      'Це скасує з\'єднання пристрою, щоб його можна було підключити до іншого телефону. Вам потрібно буде перейти до Налаштування > Bluetooth і забути пристрій, щоб завершити процес.';

  @override
  String get unpair => 'Скасувати з\'єднання';

  @override
  String get unpairAndForgetDevice => 'Скасувати з\'єднання та забути пристрій';

  @override
  String get unknownDevice => 'Невідомий';

  @override
  String get unknown => 'Невідомо';

  @override
  String get productName => 'Назва продукту';

  @override
  String get serialNumber => 'Серійний номер';

  @override
  String get connected => 'Підключено';

  @override
  String get privacyPolicyTitle => 'Політика конфіденційності';

  @override
  String get omiSttProvider => 'Omi';

  @override
  String labelCopied(String label) {
    return '$label скопійовано';
  }

  @override
  String get noApiKeysYet => 'API-ключів поки немає. Створіть один для інтеграції з вашим додатком.';

  @override
  String get createKeyToGetStarted => 'Створіть ключ, щоб почати';

  @override
  String get setWhenConversationsAutoEnd => 'Скільки Omi чекає в тиші, перш ніж завершити розмову';

  @override
  String get importDataFromOtherSources => 'Імпорт даних з інших джерел';

  @override
  String get debugAndDiagnostics => 'Налагодження та діагностика';

  @override
  String get autoDeletesAfter3Days => 'Автоматичне видалення через 3 дні';

  @override
  String get helpsDiagnoseIssues => 'Допомагає діагностувати проблеми';

  @override
  String get exportStartedMessage => 'Експорт розпочато. Це може зайняти кілька секунд…';

  @override
  String get exportConversationsToJson => 'Експортувати розмови у JSON-файл';

  @override
  String get knowledgeGraphDeletedSuccess => 'Граф знань успішно видалено';

  @override
  String failedToDeleteGraph(String error) {
    return 'Не вдалося видалити граф: $error';
  }

  @override
  String get connectAiAssistantsToData => 'Підключіть AI-помічників до ваших даних';

  @override
  String get realTimeTranscript => 'Транскрипція в реальному часі';

  @override
  String get experimental => 'Експериментальний';

  @override
  String get transcriptionDiagnostics => 'Діагностика транскрипції';

  @override
  String get detailedDiagnosticMessages => 'Детальні діагностичні повідомлення';

  @override
  String get followUpQuestions => 'Додаткові питання';

  @override
  String get suggestQuestionsAfterConversations => 'Пропонувати питання після розмов';

  @override
  String get goalTracker => 'Відстеження цілей';

  @override
  String get trackPersonalGoalsOnHomepage => 'Відстежуйте особисті цілі на головній сторінці';

  @override
  String get actionItemDescriptionCannotBeEmpty => 'Опис завдання не може бути порожнім';

  @override
  String get saved => 'Збережено';

  @override
  String get overdue => 'Прострочено';

  @override
  String get failedToUpdateDueDate => 'Не вдалося оновити термін';

  @override
  String get markIncomplete => 'Позначити як невиконане';

  @override
  String get editDueDate => 'Редагувати термін';

  @override
  String get setDueDate => 'Встановити термін';

  @override
  String get clearDueDate => 'Очистити термін';

  @override
  String get failedToClearDueDate => 'Не вдалося очистити термін';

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
  String get howDoesItWork => 'Як це працює?';

  @override
  String get sdCardSyncDescription => 'Синхронізація SD-карти імпортує ваші спогади з SD-карти в додаток';

  @override
  String get checksForAudioFiles => 'Перевіряє аудіофайли на SD-карті';

  @override
  String get omiSyncsAudioFiles => 'Omi потім синхронізує аудіофайли з сервером';

  @override
  String get serverProcessesAudio => 'Сервер обробляє аудіофайли та створює спогади';

  @override
  String get youreAllSet => 'Все готово!';

  @override
  String get startUsingOmi => 'Почати використання Omi';

  @override
  String get back => 'Назад';

  @override
  String get keyboardShortcuts => 'Гарячі Клавіші';

  @override
  String get toggleControlBar => 'Перемкнути панель керування';

  @override
  String get pressKeys => 'Натисніть клавіші…';

  @override
  String get cmdRequired => '⌘ потрібно';

  @override
  String get invalidKey => 'Недійсна клавіша';

  @override
  String get space => 'Пробіл';

  @override
  String get search => 'Пошук';

  @override
  String get searchPlaceholder => 'Пошук';

  @override
  String get untitledConversation => 'Розмова без назви';

  @override
  String countRemaining(String count) {
    return '$count залишилось';
  }

  @override
  String get addGoal => 'Додати ціль';

  @override
  String get editGoal => 'Редагувати ціль';

  @override
  String get icon => 'Значок';

  @override
  String get goalTitle => 'Назва цілі';

  @override
  String get current => 'Поточне';

  @override
  String get target => 'Ціль';

  @override
  String get saveGoal => 'Зберегти';

  @override
  String get goals => 'Цілі';

  @override
  String get tapToAddGoal => 'Натисніть, щоб додати ціль';

  @override
  String welcomeBack(String name) {
    return 'З поверненням, $name';
  }

  @override
  String get yourConversations => 'Ваші розмови';

  @override
  String get reviewAndManageConversations => 'Переглядайте та керуйте записаними розмовами';

  @override
  String get useMobileAppToCapture => 'Використовуйте мобільний додаток для запису аудіо';

  @override
  String get showAll => 'Показати все →';

  @override
  String get noTasksForToday => 'Немає завдань на сьогодні.\nЗапитайте Omi про більше завдань або створіть вручну.';

  @override
  String get dailyScore => 'ДЕННИЙ РАХУНОК';

  @override
  String get searchResults => 'Результати пошуку';

  @override
  String get actionItems => 'Завдання';

  @override
  String get tasksToday => 'Сьогодні';

  @override
  String get tasksTomorrow => 'Завтра';

  @override
  String get tasksNoDeadline => 'Без терміну';

  @override
  String get tasksLater => 'Пізніше';

  @override
  String get loadingTasks => 'Завантаження завдань…';

  @override
  String get tasks => 'Завдання';

  @override
  String get swipeTasksToIndent => 'Проведіть пальцем по завданнях для відступу, перетягніть між категоріями';

  @override
  String get create => 'Створити';

  @override
  String get noTasksYet => 'Поки що немає завдань';

  @override
  String get tasksFromConversationsWillAppear =>
      'Завдання з ваших розмов з\'являться тут.\nНатисніть Створити, щоб додати завдання вручну.';

  @override
  String get monthJan => 'Січ';

  @override
  String get monthFeb => 'Лют';

  @override
  String get monthMar => 'Бер';

  @override
  String get monthApr => 'Кві';

  @override
  String get monthMay => 'Тра';

  @override
  String get monthJun => 'Чер';

  @override
  String get monthJul => 'Лип';

  @override
  String get monthAug => 'Сер';

  @override
  String get monthSep => 'Вер';

  @override
  String get monthOct => 'Жов';

  @override
  String get monthNov => 'Лис';

  @override
  String get monthDec => 'Гру';

  @override
  String get timePM => 'ПП';

  @override
  String get timeAM => 'ДП';

  @override
  String get actionItemUpdatedSuccessfully => 'Завдання успішно оновлено';

  @override
  String get actionItemCreatedSuccessfully => 'Завдання успішно створено';

  @override
  String get actionItemDeletedSuccessfully => 'Завдання успішно видалено';

  @override
  String get deleteActionItem => 'Видалити завдання';

  @override
  String get deleteActionItemConfirmation => 'Видалити це завдання? Цю дію неможливо скасувати.';

  @override
  String get enterActionItemDescription => 'Введіть опис завдання';

  @override
  String get markAsCompleted => 'Позначити як виконане';

  @override
  String get setDueDateAndTime => 'Встановити термін і час';

  @override
  String get reloadingApps => 'Перезавантаження додатків…';

  @override
  String get loadingApps => 'Завантаження додатків…';

  @override
  String get browseInstallCreateApps => 'Переглядайте, встановлюйте та створюйте додатки';

  @override
  String get all => 'Усі';

  @override
  String get open => 'Відкрити';

  @override
  String get install => 'Встановити';

  @override
  String get noAppsAvailable => 'Немає доступних додатків';

  @override
  String get unableToLoadApps => 'Не вдалося завантажити додатки';

  @override
  String get tryAdjustingSearchTermsOrFilters => 'Спробуйте змінити умови пошуку або фільтри';

  @override
  String get checkBackLaterForNewApps => 'Повертайтеся пізніше за новими додатками';

  @override
  String get pleaseCheckInternetConnectionAndTryAgain =>
      'Будь ласка, перевірте підключення до Інтернету та спробуйте ще раз';

  @override
  String get createNewApp => 'Створити новий додаток';

  @override
  String get buildSubmitCustomOmiApp => 'Створіть і надішліть свій власний додаток Omi';

  @override
  String get submittingYourApp => 'Надсилання вашого додатка…';

  @override
  String get preparingFormForYou => 'Підготовка форми для вас…';

  @override
  String get appDetails => 'Деталі додатка';

  @override
  String get paymentDetails => 'Платіжні дані';

  @override
  String get previewAndScreenshots => 'Попередній перегляд і знімки екрана';

  @override
  String get appCapabilities => 'Можливості додатка';

  @override
  String get aiPrompts => 'Підказки ШІ';

  @override
  String get chatPrompt => 'Підказка чату';

  @override
  String get chatPromptPlaceholder =>
      'Ви чудовий додаток, ваше завдання - відповідати на запити користувачів і змушувати їх почуватися добре…';

  @override
  String get conversationPrompt => 'Запит розмови';

  @override
  String get conversationPromptPlaceholder =>
      'Ви чудовий додаток, вам будуть надані транскрипція та короткий зміст розмови…';

  @override
  String get notificationScopes => 'Області сповіщень';

  @override
  String get appPrivacyAndTerms => 'Конфіденційність і умови додатка';

  @override
  String get makeMyAppPublic => 'Зробити мій додаток публічним';

  @override
  String get submitAppTermsAgreement =>
      'Надсилаючи цей додаток, я приймаю Умови використання та Політику конфіденційності Omi AI';

  @override
  String get submitApp => 'Надіслати додаток';

  @override
  String get needHelpGettingStarted => 'Потрібна допомога для початку роботи?';

  @override
  String get clickHereForAppBuildingGuides => 'Натисніть тут для посібників зі створення додатків та документації';

  @override
  String get submitAppQuestion => 'Надіслати додаток?';

  @override
  String get submitAppPublicDescription =>
      'Ваш додаток буде розглянуто і опубліковано. Ви можете почати використовувати його негайно, навіть під час розгляду!';

  @override
  String get submitAppPrivateDescription =>
      'Ваш додаток буде розглянуто і стане доступним для вас приватно. Ви можете почати використовувати його негайно, навіть під час розгляду!';

  @override
  String get startEarning => 'Почніть заробляти! 💰';

  @override
  String get connectStripeOrPayPal => 'Підключіть Stripe або PayPal, щоб отримувати платежі за ваш додаток.';

  @override
  String get connectNow => 'Підключити зараз';

  @override
  String get installsCount => 'Встановлення';

  @override
  String get uninstallApp => 'Видалити додаток';

  @override
  String get subscribe => 'Підписатися';

  @override
  String get dataAccessNotice => 'Повідомлення про доступ до даних';

  @override
  String get dataAccessWarning =>
      'Цей додаток матиме доступ до ваших даних. Omi AI не несе відповідальності за те, як ваші дані використовуються, змінюються або видаляються цим додатком';

  @override
  String get installApp => 'Встановити додаток';

  @override
  String get betaTesterNotice =>
      'Ви бета-тестувальник цього додатка. Він ще не є публічним. Він стане публічним після схвалення.';

  @override
  String get appUnderReviewOwner => 'Ваш додаток на розгляді та видимий лише вам. Він стане публічним після схвалення.';

  @override
  String get appRejectedNotice =>
      'Ваш додаток було відхилено. Будь ласка, оновіть деталі додатка та надішліть його на розгляд знову.';

  @override
  String get setupSteps => 'Кроки налаштування';

  @override
  String get setupInstructions => 'Інструкції з налаштування';

  @override
  String get integrationInstructions => 'Інструкції з інтеграції';

  @override
  String get preview => 'Попередній перегляд';

  @override
  String get aboutTheApp => 'Про додаток';

  @override
  String get chatPersonality => 'Особистість чату';

  @override
  String get ratingsAndReviews => 'Оцінки та відгуки';

  @override
  String get noRatings => 'немає оцінок';

  @override
  String ratingsCount(String count) {
    return '$count+ оцінок';
  }

  @override
  String get errorActivatingApp => 'Помилка активації додатка';

  @override
  String get integrationSetupRequired => 'Якщо це додаток інтеграції, переконайтеся, що налаштування завершено.';

  @override
  String get installed => 'Встановлено';

  @override
  String get appIdLabel => 'ID додатку';

  @override
  String get appNameLabel => 'Назва додатку';

  @override
  String get appNamePlaceholder => 'Мій чудовий додаток';

  @override
  String get pleaseEnterAppName => 'Будь ласка, введіть назву додатку';

  @override
  String get categoryLabel => 'Категорія';

  @override
  String get selectCategory => 'Виберіть категорію';

  @override
  String get descriptionLabel => 'Опис';

  @override
  String get appDescriptionPlaceholder =>
      'Мій чудовий додаток — це чудовий додаток, який робить дивовижні речі. Це найкращий додаток!';

  @override
  String get pleaseProvideValidDescription => 'Будь ласка, надайте дійсний опис';

  @override
  String get appPricingLabel => 'Ціноутворення додатку';

  @override
  String get noneSelected => 'Нічого не вибрано';

  @override
  String get appIdCopiedToClipboard => 'ID додатку скопійовано в буфер обміну';

  @override
  String get appCategoryModalTitle => 'Категорія додатку';

  @override
  String get pricingFree => 'Безкоштовно';

  @override
  String get pricingPaid => 'Платно';

  @override
  String get loadingCapabilities => 'Завантаження можливостей…';

  @override
  String get filterInstalled => 'Встановлено';

  @override
  String get filterMyApps => 'Мої додатки';

  @override
  String get clearSelection => 'Очистити вибір';

  @override
  String get filterCategory => 'Категорія';

  @override
  String get rating4PlusStars => '4+ зірки';

  @override
  String get rating3PlusStars => '3+ зірки';

  @override
  String get rating2PlusStars => '2+ зірки';

  @override
  String get rating1PlusStars => '1+ зірка';

  @override
  String get filterRating => 'Рейтинг';

  @override
  String get filterCapabilities => 'Можливості';

  @override
  String get noNotificationScopesAvailable => 'Немає доступних областей сповіщень';

  @override
  String get popularApps => 'Популярні додатки';

  @override
  String get pleaseProvidePrompt => 'Будь ласка, надайте запит';

  @override
  String chatWithAppName(String appName) {
    return 'Чат з $appName';
  }

  @override
  String get defaultAiAssistant => 'AI-асистент за замовчуванням';

  @override
  String get readyToChat => '✨ Готовий до чату!';

  @override
  String get connectionNeeded => '🌐 Потрібне підключення';

  @override
  String get checkInternetConnection => 'Будь ласка, перевірте підключення до Інтернету';

  @override
  String get wasThisHelpful => 'Чи було це корисно?';

  @override
  String get thankYouForFeedback => 'Дякуємо за ваш відгук!';

  @override
  String get maxFilesUploadError => 'Ви можете завантажити лише 4 файли за раз';

  @override
  String get attachedFiles => '📎 Прикріплені файли';

  @override
  String get takePhoto => 'Зробити фото';

  @override
  String get captureWithCamera => 'Зняти камерою';

  @override
  String get selectImages => 'Вибрати зображення';

  @override
  String get chooseFromGallery => 'Вибрати з галереї';

  @override
  String get selectFile => 'Вибрати файл';

  @override
  String get chooseAnyFileType => 'Вибрати будь-який тип файлу';

  @override
  String get cannotReportOwnMessages => 'Ви не можете повідомити про власні повідомлення';

  @override
  String get messageReportedSuccessfully => '✅ Повідомлення успішно надіслано';

  @override
  String get confirmReportMessage => 'Поскаржитися на це повідомлення?';

  @override
  String get selectChatAssistant => 'Вибрати чат-асистента';

  @override
  String get enableMoreApps => 'Увімкнути більше додатків';

  @override
  String get chatCleared => 'Чат очищено';

  @override
  String get clearChatTitle => 'Очистити чат?';

  @override
  String get confirmClearChat => 'Очистити цей чат? Цю дію неможливо скасувати.';

  @override
  String get copy => 'Копіювати';

  @override
  String get share => 'Поділитися';

  @override
  String get report => 'Повідомити';

  @override
  String get microphonePermissionRequired => 'Для запису голосу потрібен дозвіл мікрофона.';

  @override
  String get microphonePermissionDenied =>
      'Доступ до мікрофона заборонено. Будь ласка, надайте дозвіл у Системні налаштування > Конфіденційність та безпека > Мікрофон.';

  @override
  String failedToCheckMicrophonePermission(String error) {
    return 'Не вдалося перевірити дозвіл мікрофона: $error';
  }

  @override
  String get failedToTranscribeAudio => 'Не вдалося розшифрувати аудіо';

  @override
  String get transcribing => 'Розшифровка…';

  @override
  String get discardedConversation => 'Відхилена розмова';

  @override
  String get at => 'о';

  @override
  String get from => 'з';

  @override
  String get copied => 'Скопійовано';

  @override
  String get copyLink => 'Копіювати посилання';

  @override
  String get hideTranscript => 'Сховати розшифровку';

  @override
  String get viewTranscript => 'Показати розшифровку';

  @override
  String get conversationDetails => 'Деталі розмови';

  @override
  String get transcript => 'Розшифровка';

  @override
  String segmentsCount(int count) {
    return '$count сегментів';
  }

  @override
  String get noTranscriptAvailable => 'Розшифровка недоступна';

  @override
  String get noTranscriptMessage => 'Ця розмова не має розшифровки.';

  @override
  String get conversationUrlCouldNotBeGenerated => 'URL-адресу розмови не вдалося створити.';

  @override
  String get failedToGenerateConversationLink => 'Не вдалося створити посилання на розмову';

  @override
  String get failedToGenerateShareLink => 'Не вдалося створити посилання для спільного доступу';

  @override
  String get reloadingConversations => 'Перезавантаження бесід…';

  @override
  String get user => 'Користувач';

  @override
  String get starred => 'Із зірочкою';

  @override
  String get date => 'Дата';

  @override
  String get noResultsFound => 'Результатів не знайдено';

  @override
  String get tryAdjustingSearchTerms => 'Спробуйте змінити умови пошуку';

  @override
  String get starConversationsToFindQuickly => 'Позначте бесіди зіркою, щоб швидко знаходити їх тут';

  @override
  String noConversationsOnDate(String date) {
    return 'Немає бесід $date';
  }

  @override
  String get trySelectingDifferentDate => 'Спробуйте вибрати іншу дату';

  @override
  String get conversations => 'Бесіди';

  @override
  String get chat => 'Чат';

  @override
  String get actions => 'Дії';

  @override
  String get syncAvailable => 'Синхронізація доступна';

  @override
  String get referAFriend => 'Порекомендувати друга';

  @override
  String get help => 'Допомога';

  @override
  String get pro => 'Pro';

  @override
  String get upgradeToPro => 'Оновити до Omi Pro';

  @override
  String get getOmiDevice => 'Отримати пристрій Omi';

  @override
  String get loadingMemories => 'Завантаження спогадів…';

  @override
  String get allMemories => 'Всі спогади';

  @override
  String get aboutYou => 'Про вас';

  @override
  String get manual => 'Ручне';

  @override
  String get loadingYourMemories => 'Завантаження ваших спогадів…';

  @override
  String get createYourFirstMemory => 'Створіть перший спогад, щоб почати';

  @override
  String get tryAdjustingFilter => 'Спробуйте змінити параметри пошуку або фільтр';

  @override
  String get whatWouldYouLikeToRemember => 'Що ви хочете запам\'ятати?';

  @override
  String get category => 'Категорія';

  @override
  String get public => 'Публічна';

  @override
  String get transcriptEditLimitReached => 'Для цієї розшифровки досягнуто ліміту правок. Вашу зміну не збережено.';

  @override
  String get failedToSaveCheckConnection => 'Не вдалося зберегти. Перевірте підключення.';

  @override
  String get createMemory => 'Створити пам\'ять';

  @override
  String get deleteMemoryConfirmation => 'Видалити цей спогад? Цю дію неможливо скасувати.';

  @override
  String get makePrivate => 'Зробити приватною';

  @override
  String get total => 'Всього';

  @override
  String get makeAllMemoriesPrivate => 'Зробити всі спогади приватними';

  @override
  String get makeAllMemoriesPublic => 'Зробити всі спогади публічними';

  @override
  String get permanentlyRemoveAllMemories => 'Назавжди видалити всі спогади з Omi';

  @override
  String get allMemoriesAreNowPrivate => 'Всі спогади тепер приватні';

  @override
  String get allMemoriesAreNowPublic => 'Всі спогади тепер публічні';

  @override
  String get clearOmisMemory => 'Очистити пам\'ять Omi';

  @override
  String clearMemoryConfirmation(int count) {
    return 'Усі спогади ($count) буде видалено. Цю дію неможливо скасувати.';
  }

  @override
  String get omisMemoryCleared => 'Пам\'ять Omi про вас очищено';

  @override
  String get welcomeToOmi => 'Ласкаво просимо до Omi';

  @override
  String get continueWithApple => 'Продовжити з Apple';

  @override
  String get continueWithGoogle => 'Продовжити з Google';

  @override
  String get byContinuingYouAgree => 'Продовжуючи, ви погоджуєтесь з нашими ';

  @override
  String get termsOfService => 'Умовами надання послуг';

  @override
  String get and => ' та ';

  @override
  String get dataAndPrivacy => 'Дані та конфіденційність';

  @override
  String get secureAuthViaAppleId => 'Безпечна автентифікація через Apple ID';

  @override
  String get secureAuthViaGoogleAccount => 'Безпечна автентифікація через обліковий запис Google';

  @override
  String get whatWeCollect => 'Що ми збираємо';

  @override
  String get dataCollectionMessage =>
      'Продовжуючи, ваші розмови, записи та особиста інформація будуть безпечно зберігатися на наших серверах для надання аналітики на основі ШІ та увімкнення всіх функцій додатку.';

  @override
  String get dataProtection => 'Захист даних';

  @override
  String get yourDataIsProtected => 'Ваші дані захищені та регулюються нашою ';

  @override
  String get pleaseSelectYourPrimaryLanguage => 'Будь ласка, оберіть вашу основну мову';

  @override
  String get chooseYourLanguage => 'Оберіть вашу мову';

  @override
  String get searchLanguages => 'Пошук мов';

  @override
  String get selectALanguage => 'Оберіть мову';

  @override
  String get tryDifferentSearchTerm => 'Спробуйте інший пошуковий запит';

  @override
  String get pleaseEnterYourName => 'Будь ласка, введіть ваше ім\'я';

  @override
  String get nameMustBeAtLeast2Characters => 'Ім\'я повинно містити принаймні 2 символи';

  @override
  String get tellUsHowYouWouldLikeToBeAddressed =>
      'Розкажіть нам, як ви хотіли б, щоб до вас зверталися. Це допомагає персоналізувати ваш досвід Omi.';

  @override
  String charactersCount(int count) {
    return '$count символів';
  }

  @override
  String get microphoneAccess => 'Доступ до мікрофона';

  @override
  String get recordAudioConversations => 'Записувати аудіо розмови';

  @override
  String get screenRecording => 'Запис екрана';

  @override
  String get captureSystemAudioFromMeetings => 'Захоплення системного звуку зі зустрічей';

  @override
  String get screenRecordingDescription =>
      'Omi потребує дозволу на запис екрана для захоплення системного звуку з ваших зустрічей на основі браузера.';

  @override
  String get accessibility => 'Доступність';

  @override
  String get detectBrowserBasedMeetings => 'Виявлення зустрічей на основі браузера';

  @override
  String get accessibilityDescription =>
      'Omi потребує дозволу доступності для виявлення, коли ви приєднуєтесь до зустрічей Zoom, Meet або Teams у вашому браузері.';

  @override
  String get pleaseWait => 'Будь ласка, зачекайте…';

  @override
  String get joinTheCommunity => 'Приєднуйтесь до спільноти!';

  @override
  String get loadingProfile => 'Завантаження профілю…';

  @override
  String get profileSettings => 'Налаштування профілю';

  @override
  String get noEmailSet => 'Електронну пошту не встановлено';

  @override
  String get userIdCopiedToClipboard => 'ID користувача скопійовано';

  @override
  String get yourInformation => 'Ваша Інформація';

  @override
  String get setYourName => 'Встановити ваше ім\'я';

  @override
  String get changeYourName => 'Змінити ваше ім\'я';

  @override
  String get voiceAndPeople => 'Голос і Люди';

  @override
  String get teachOmiYourVoice => 'Навчіть Omi вашому голосу';

  @override
  String get tellOmiWhoSaidIt => 'Скажіть Omi, хто це сказав 🗣️';

  @override
  String get payment => 'Оплата';

  @override
  String get addOrChangeYourPaymentMethod => 'Додати або змінити спосіб оплати';

  @override
  String get preferences => 'Налаштування';

  @override
  String get helpImproveOmiBySharing => 'Допоможіть покращити Omi, діліться анонімними аналітичними даними';

  @override
  String get deleteAccount => 'Видалити Обліковий запис';

  @override
  String get deleteYourAccountAndAllData => 'Видалити обліковий запис та всі дані';

  @override
  String get clearLogs => 'Очистити журнали';

  @override
  String get debugLogsCleared => 'Журнали відлагодження очищено';

  @override
  String get exportConversations => 'Експорт розмов';

  @override
  String get exportAllConversationsToJson => 'Експортуйте всі свої розмови до файлу JSON.';

  @override
  String get conversationsExportStarted =>
      'Експорт розмов розпочато. Це може зайняти кілька секунд, будь ласка, зачекайте.';

  @override
  String get mcpDescription =>
      'Для підключення Omi до інших додатків для читання, пошуку та керування вашими спогадами та розмовами. Створіть ключ для початку.';

  @override
  String get apiKeys => 'Ключі API';

  @override
  String errorLabel(String error) {
    return 'Помилка: $error';
  }

  @override
  String get noApiKeysFound => 'Ключі API не знайдено. Створіть один для початку.';

  @override
  String get advancedSettings => 'Розширені налаштування';

  @override
  String get triggersWhenNewConversationCreated => 'Спрацьовує при створенні нової розмови.';

  @override
  String get triggersWhenNewTranscriptReceived => 'Спрацьовує при отриманні нового транскрипту.';

  @override
  String get realtimeAudioBytes => 'Байти аудіо в реальному часі';

  @override
  String get triggersWhenAudioBytesReceived => 'Спрацьовує при отриманні байтів аудіо.';

  @override
  String get everyXSeconds => 'Кожні x секунд';

  @override
  String get triggersWhenDaySummaryGenerated => 'Спрацьовує при генерації підсумку дня.';

  @override
  String get tryLatestExperimentalFeatures => 'Спробуйте найновіші експериментальні функції від команди Omi.';

  @override
  String get transcriptionServiceDiagnosticStatus => 'Діагностичний статус служби транскрипції';

  @override
  String get enableDetailedDiagnosticMessages => 'Увімкнути детальні діагностичні повідомлення від служби транскрипції';

  @override
  String get autoCreateAndTagNewSpeakers => 'Автоматично створювати та позначати нових мовців';

  @override
  String get automaticallyCreateNewPerson => 'Автоматично створювати нову особу, коли ім\'я виявлено в транскрипті.';

  @override
  String get pilotFeatures => 'Пілотні функції';

  @override
  String get pilotFeaturesDescription => 'Ці функції є тестами, і підтримка не гарантується.';

  @override
  String get suggestFollowUpQuestion => 'Запропонувати додаткове запитання';

  @override
  String get saveSettings => 'Зберегти Налаштування';

  @override
  String get syncingDeveloperSettings => 'Синхронізація налаштувань розробника…';

  @override
  String get summary => 'Резюме';

  @override
  String get auto => 'Автоматично';

  @override
  String get noSummaryForApp =>
      'Для цього застосунку немає підсумку. Спробуйте інший застосунок для кращих результатів.';

  @override
  String get tryAnotherApp => 'Спробувати інший додаток';

  @override
  String generatedBy(String appName) {
    return 'Створено $appName';
  }

  @override
  String get overview => 'Огляд';

  @override
  String get otherAppResults => 'Результати інших додатків';

  @override
  String get unknownApp => 'Невідомий застосунок';

  @override
  String get noSummaryAvailable => 'Резюме недоступне';

  @override
  String get conversationNoSummaryYet => 'Ця розмова ще не має резюме.';

  @override
  String get chooseSummarizationApp => 'Виберіть додаток для резюме';

  @override
  String setAsDefaultSummarizationApp(String appName) {
    return '$appName встановлено як додаток для резюме за замовчуванням';
  }

  @override
  String get letOmiChooseAutomatically => 'Дозвольте Omi автоматично вибрати найкращий додаток';

  @override
  String get deleteConversationConfirmation => 'Видалити цю розмову? Цю дію неможливо скасувати.';

  @override
  String get conversationDeleted => 'Розмову видалено';

  @override
  String get generatingLink => 'Генерація посилання…';

  @override
  String get editConversation => 'Редагувати розмову';

  @override
  String get conversationLinkCopiedToClipboard => 'Посилання на розмову скопійовано в буфер обміну';

  @override
  String get conversationTranscriptCopiedToClipboard => 'Транскрипцію розмови скопійовано в буфер обміну';

  @override
  String get editConversationDialogTitle => 'Редагувати розмову';

  @override
  String get changeTheConversationTitle => 'Змінити назву розмови';

  @override
  String get conversationTitle => 'Назва розмови';

  @override
  String get enterConversationTitle => 'Введіть назву розмови…';

  @override
  String get conversationTitleUpdatedSuccessfully => 'Назву розмови успішно оновлено';

  @override
  String get failedToUpdateConversationTitle => 'Не вдалося оновити назву розмови';

  @override
  String get errorUpdatingConversationTitle => 'Помилка при оновленні назви розмови';

  @override
  String get settingUp => 'Налаштування…';

  @override
  String get startYourFirstRecording => 'Розпочніть свій перший запис';

  @override
  String get preparingSystemAudioCapture => 'Підготовка запису системного аудіо';

  @override
  String get reconnecting => 'Перепідключення…';

  @override
  String get recordingActive => 'Запис активний';

  @override
  String get startRecording => 'Почати запис';

  @override
  String resumingInCountdown(String countdown) {
    return 'Відновлення через $countdownс…';
  }

  @override
  String get tapPlayToResume => 'Натисніть відтворення, щоб продовжити';

  @override
  String get listeningForAudio => 'Прослуховування аудіо…';

  @override
  String get preparingAudioCapture => 'Підготовка запису аудіо';

  @override
  String get clickToBeginRecording => 'Натисніть, щоб почати запис';

  @override
  String get translated => 'перекладено';

  @override
  String get liveTranscript => 'Живий транскрипт';

  @override
  String segmentsSingular(String count) {
    return '$count сегмент';
  }

  @override
  String segmentsPlural(String count) {
    return '$count сегментів';
  }

  @override
  String get paused => 'Призупинено';

  @override
  String get initializing => 'Ініціалізація…';

  @override
  String get recording => 'Запис';

  @override
  String microphoneChangedResumingIn(String countdown) {
    return 'Мікрофон змінено. Відновлення через $countdownс';
  }

  @override
  String get clickPlayToResumeOrStop => 'Натисніть відтворення для продовження або зупинку для завершення';

  @override
  String get settingUpSystemAudioCapture => 'Налаштування запису системного аудіо';

  @override
  String get clickToBeginRecordingSystemAudio => 'Натисніть, щоб почати запис системного аудіо';

  @override
  String get you => 'Ви';

  @override
  String speakerWithId(String speakerId) {
    return 'Доповідач $speakerId';
  }

  @override
  String get translatedByOmi => 'перекладено Omi';

  @override
  String get backToConversations => 'Повернутися до розмов';

  @override
  String get systemAudio => 'Система';

  @override
  String get mic => 'Мікрофон';

  @override
  String audioInputSetTo(String deviceName) {
    return 'Аудіовхід встановлено на $deviceName';
  }

  @override
  String errorSwitchingAudioDevice(String error) {
    return 'Помилка перемикання аудіопристрою: $error';
  }

  @override
  String get selectAudioInput => 'Виберіть аудіовхід';

  @override
  String get loadingDevices => 'Завантаження пристроїв…';

  @override
  String get settingsHeader => 'НАЛАШТУВАННЯ';

  @override
  String get plansAndBilling => 'Плани та Оплата';

  @override
  String get calendarIntegration => 'Інтеграція Календаря';

  @override
  String get dailySummary => 'Щоденний підсумок';

  @override
  String get developer => 'Розробник';

  @override
  String get about => 'Про програму';

  @override
  String get selectTime => 'Вибрати час';

  @override
  String get accountGroup => 'Обліковий запис';

  @override
  String get signOutQuestion => 'Вийти?';

  @override
  String get signOutConfirmation =>
      'Щоб побачити розмови, потрібно буде ввійти знову. Спарений пристрій і налаштування застосунку залишаться на цьому телефоні.';

  @override
  String get customVocabularyHeader => 'КОРИСТУВАЦЬКИЙ СЛОВНИК';

  @override
  String get addWordsDescription => 'Додайте слова, які Omi має розпізнавати під час транскрипції.';

  @override
  String get enterWordsHint => 'Введіть слова (через кому)';

  @override
  String get dailySummaryHeader => 'ЩОДЕННА ЗВЕДЕННЯ';

  @override
  String get dailySummaryTitle => 'Щоденна Зведення';

  @override
  String get dailySummaryDescription => 'Отримуйте персоналізований підсумок розмов за день у вигляді сповіщення.';

  @override
  String get deliveryTime => 'Час доставки';

  @override
  String get subscription => 'Підписка';

  @override
  String get viewPlansAndUsage => 'Перегляд Планів та Використання';

  @override
  String get viewPlansDescription => 'Керуйте підпискою та переглядайте статистику використання';

  @override
  String get addOrChangePaymentMethod => 'Додати або змінити спосіб оплати';

  @override
  String get displayOptions => 'Параметри відображення';

  @override
  String get showMeetingsInMenuBar => 'Показувати зустрічі в рядку меню';

  @override
  String get displayUpcomingMeetingsDescription => 'Відображати майбутні зустрічі в рядку меню';

  @override
  String get showEventsWithoutParticipants => 'Показувати події без учасників';

  @override
  String get includePersonalEventsDescription => 'Включити особисті події без учасників';

  @override
  String get upcomingMeetings => 'Майбутні зустрічі';

  @override
  String get checkingNext7Days => 'Перевірка наступних 7 днів';

  @override
  String get shortcuts => 'Комбінації клавіш';

  @override
  String get shortcutChangeInstruction =>
      'Натисніть на комбінацію клавіш, щоб змінити її. Натисніть Escape для скасування.';

  @override
  String get importDataDescription => 'Імпортувати дані з інших джерел';

  @override
  String get exportConversationsDescription => 'Експортувати розмови в JSON';

  @override
  String get exportingConversations => 'Експорт розмов…';

  @override
  String get deleteKnowledgeGraphQuestion => 'Видалити граф знань?';

  @override
  String get connectOmiWithAI => 'Підключіть Omi до ШІ-асистентів';

  @override
  String get noAPIKeys => 'Немає ключів API. Створіть один, щоб почати.';

  @override
  String get autoCreateWhenDetected => 'Автоматично створювати при виявленні імені';

  @override
  String get trackPersonalGoals => 'Відстежувати особисті цілі на головній сторінці';

  @override
  String get endpointURL => 'URL кінцевої точки';

  @override
  String get links => 'Посилання';

  @override
  String get discordMemberCount => 'Понад 8000 учасників у Discord';

  @override
  String get userInformation => 'Інформація про користувача';

  @override
  String get capabilities => 'Можливості';

  @override
  String get previewScreenshots => 'Попередній перегляд знімків';

  @override
  String get holdOnPreparingForm => 'Зачекайте, ми готуємо форму для вас';

  @override
  String get bySubmittingYouAgreeToOmi => 'Надсилаючи, ви погоджуєтеся з Omi ';

  @override
  String get termsAndPrivacyPolicy => 'Умови та Політика конфіденційності';

  @override
  String get helpsDiagnoseIssuesAutoDeletes => 'Допомагає діагностувати проблеми. Автоматично видаляється через 3 дні.';

  @override
  String get manageYourApp => 'Керуйте своїм додатком';

  @override
  String get updatingYourApp => 'Оновлення вашого додатка';

  @override
  String get fetchingYourAppDetails => 'Отримання даних додатка';

  @override
  String get updateAppQuestion => 'Оновити додаток?';

  @override
  String get updateAppConfirmation => 'Зміни набудуть чинності після перевірки нашою командою.';

  @override
  String get updateApp => 'Оновити додаток';

  @override
  String get createAndSubmitNewApp => 'Створіть і надішліть новий додаток';

  @override
  String appsCount(String count) {
    return 'Додатки ($count)';
  }

  @override
  String privateAppsCount(String count) {
    return 'Приватні додатки ($count)';
  }

  @override
  String publicAppsCount(String count) {
    return 'Публічні додатки ($count)';
  }

  @override
  String get no => 'Ні';

  @override
  String get subscriptionCancelledSuccessfully =>
      'Підписку успішно скасовано. Вона залишиться активною до кінця поточного розрахункового періоду.';

  @override
  String get failedToCancelSubscription => 'Не вдалося скасувати підписку. Будь ласка, спробуйте ще раз.';

  @override
  String get invalidPaymentUrl => 'Недійсний URL оплати';

  @override
  String get permissionsAndTriggers => 'Дозволи та тригери';

  @override
  String get chatFeatures => 'Функції чату';

  @override
  String get uninstall => 'Видалити';

  @override
  String get installs => 'ВСТАНОВЛЕННЯ';

  @override
  String get priceLabel => 'ЦІНА';

  @override
  String get updatedLabel => 'ОНОВЛЕНО';

  @override
  String get createdLabel => 'СТВОРЕНО';

  @override
  String get featuredLabel => 'РЕКОМЕНДОВАНО';

  @override
  String get cancelSubscriptionQuestion => 'Скасувати підписку?';

  @override
  String get cancelSubscriptionConfirmation => 'Ви матимете доступ до кінця поточного розрахункового періоду.';

  @override
  String get cancelSubscriptionButton => 'Скасувати підписку';

  @override
  String get cancelling => 'Скасування…';

  @override
  String get betaTesterMessage => 'Ви бета-тестер цього додатка. Він ще не публічний. Стане публічним після схвалення.';

  @override
  String get appUnderReviewMessage => 'Ваш додаток на розгляді і видимий тільки вам. Стане публічним після схвалення.';

  @override
  String get appRejectedMessage => 'Ваш додаток відхилено. Оновіть дані та надішліть повторно на розгляд.';

  @override
  String get invalidIntegrationUrl => 'Недійсна URL інтеграції';

  @override
  String get tapToComplete => 'Натисніть для завершення';

  @override
  String get invalidSetupInstructionsUrl => 'Недійсна URL інструкцій з налаштування';

  @override
  String get pushToTalk => 'Натисни і говори';

  @override
  String get summaryPrompt => 'Промпт для резюме';

  @override
  String get pleaseSelectARating => 'Будь ласка, виберіть оцінку';

  @override
  String get reviewAddedSuccessfully => 'Відгук успішно додано 🚀';

  @override
  String get reviewUpdatedSuccessfully => 'Відгук успішно оновлено 🚀';

  @override
  String get failedToSubmitReview => 'Не вдалося надіслати відгук. Будь ласка, спробуйте ще раз.';

  @override
  String get addYourReview => 'Додайте свій відгук';

  @override
  String get editYourReview => 'Редагувати свій відгук';

  @override
  String get writeAReviewOptional => 'Написати відгук (необов\'язково)';

  @override
  String get submitReview => 'Надіслати відгук';

  @override
  String get updateReview => 'Оновити відгук';

  @override
  String get yourReview => 'Ваш відгук';

  @override
  String get anonymousUser => 'Анонімний користувач';

  @override
  String get issueActivatingApp => 'Виникла проблема з активацією цього додатка. Будь ласка, спробуйте ще раз.';

  @override
  String get dataAccessNoticeDescription =>
      'Цей додаток отримає доступ до ваших даних. Omi AI не несе відповідальності за те, як ваші дані використовуються, змінюються або видаляються цим додатком';

  @override
  String get copyUrl => 'Копіювати URL';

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
  String get weekdayThu => 'Чт';

  @override
  String get weekdayFri => 'Пт';

  @override
  String get weekdaySat => 'Сб';

  @override
  String get weekdaySun => 'Нд';

  @override
  String serviceIntegrationComingSoon(String serviceName) {
    return 'Інтеграція з $serviceName незабаром';
  }

  @override
  String alreadyExportedTo(String platform) {
    return 'Вже експортовано до $platform';
  }

  @override
  String get anotherPlatform => 'іншу платформу';

  @override
  String pleaseAuthenticateWithService(String serviceName) {
    return 'Будь ласка, авторизуйтесь в $serviceName у Налаштування > Інтеграції завдань';
  }

  @override
  String addingToService(String serviceName) {
    return 'Додавання до $serviceName…';
  }

  @override
  String addedToService(String serviceName) {
    return 'Додано до $serviceName';
  }

  @override
  String failedToAddToService(String serviceName) {
    return 'Не вдалося додати до $serviceName';
  }

  @override
  String get permissionDeniedForAppleReminders => 'Дозвіл для Apple Reminders відхилено';

  @override
  String failedToCreateApiKey(String error) {
    return 'Не вдалося створити API-ключ провайдера: $error';
  }

  @override
  String get createAKey => 'Створити ключ';

  @override
  String get apiKeyRevokedSuccessfully => 'API-ключ успішно відкликано';

  @override
  String failedToRevokeApiKey(String error) {
    return 'Не вдалося відкликати API-ключ: $error';
  }

  @override
  String get omiApiKeys => 'API-ключі Omi';

  @override
  String get apiKeysDescription =>
      'API-ключі використовуються для автентифікації, коли ваш додаток взаємодіє з сервером Omi. Вони дозволяють вашому додатку створювати спогади та безпечно отримувати доступ до інших сервісів Omi.';

  @override
  String get aboutOmiApiKeys => 'Про API-ключі Omi';

  @override
  String get yourNewKey => 'Ваш новий ключ:';

  @override
  String get copyToClipboard => 'Копіювати в буфер обміну';

  @override
  String get pleaseCopyKeyNow => 'Будь ласка, скопіюйте його зараз і запишіть у безпечному місці. ';

  @override
  String get willNotSeeAgain => 'Ви не зможете побачити його знову.';

  @override
  String get revokeKey => 'Відкликати ключ';

  @override
  String get revokeApiKeyQuestion => 'Відкликати API-ключ?';

  @override
  String get revokeApiKeyWarning =>
      'Застосунки, що використовують цей ключ, втратять доступ до API. Цю дію неможливо скасувати.';

  @override
  String get revoke => 'Відкликати';

  @override
  String get whatWouldYouLikeToCreate => 'Що ви хочете створити?';

  @override
  String get createAnApp => 'Створити додаток';

  @override
  String get itemApp => 'Додаток';

  @override
  String keepItemPublic(String item) {
    return 'Залишити $item публічним';
  }

  @override
  String makeItemPublicQuestion(String item) {
    return 'Зробити $item публічним?';
  }

  @override
  String makeItemPrivateQuestion(String item) {
    return 'Зробити $item приватним?';
  }

  @override
  String makeItemPublicExplanation(String item) {
    return 'Якщо ви зробите $item публічним, ним зможуть користуватися всі';
  }

  @override
  String makeItemPrivateExplanation(String item) {
    return 'Якщо ви зараз зробите $item приватним, він перестане працювати для всіх і буде видимий тільки вам';
  }

  @override
  String get manageApp => 'Керувати додатком';

  @override
  String deleteItemTitle(String item) {
    return 'Видалити $item';
  }

  @override
  String deleteItemQuestion(String item) {
    return 'Видалити $item?';
  }

  @override
  String deleteItemConfirmation(String item) {
    return '$item буде видалено. Цю дію неможливо скасувати.';
  }

  @override
  String get revokeKeyQuestion => 'Відкликати ключ?';

  @override
  String revokeKeyConfirmation(String keyName) {
    return 'Усе, що використовує \"$keyName\", втратить доступ. Цю дію неможливо скасувати.';
  }

  @override
  String get createNewKey => 'Створити новий ключ';

  @override
  String get keyNameHint => 'напр., Claude Desktop';

  @override
  String get pleaseEnterAName => 'Будь ласка, введіть назву.';

  @override
  String failedToCreateKeyWithError(String error) {
    return 'Не вдалося створити ключ: $error';
  }

  @override
  String get failedToCreateKeyTryAgain => 'Не вдалося створити ключ. Будь ласка, спробуйте ще раз.';

  @override
  String get keyCreated => 'Ключ створено';

  @override
  String get keyCreatedMessage =>
      'Ваш новий ключ створено. Будь ласка, скопіюйте його зараз. Ви більше не зможете його побачити.';

  @override
  String get keyWord => 'Ключ';

  @override
  String get externalAppAccess => 'Доступ зовнішніх додатків';

  @override
  String get externalAppAccessDescription =>
      'Наступні встановлені додатки мають зовнішні інтеграції та можуть отримати доступ до ваших даних, таких як розмови та спогади.';

  @override
  String get noExternalAppsHaveAccess => 'Жоден зовнішній додаток не має доступу до ваших даних.';

  @override
  String get maximumSecurityE2ee => 'Максимальна безпека (E2EE)';

  @override
  String get importantTradeoffs => 'Важливі компроміси:';

  @override
  String get e2eeTradeoff1 => '• Деякі функції, такі як інтеграції із зовнішніми додатками, можуть бути вимкнені.';

  @override
  String get e2eeTradeoff2 => '• Якщо ви втратите пароль, ваші дані не можуть бути відновлені.';

  @override
  String get featureComingSoon => 'Ця функція незабаром зявиться!';

  @override
  String get migrationInProgressMessage =>
      'Міграція виконується. Ви не можете змінити рівень захисту, поки вона не завершиться.';

  @override
  String get migrationFailed => 'Міграція не вдалася';

  @override
  String migratingFromTo(String source, String target) {
    return 'Міграція з $source до $target';
  }

  @override
  String objectsCount(String processed, String total) {
    return '$processed / $total обєктів';
  }

  @override
  String get secureEncryption => 'Безпечне шифрування';

  @override
  String get endToEndEncryption => 'Наскрізне шифрування';

  @override
  String get dataAlwaysEncrypted =>
      'Незалежно від рівня, ваші дані завжди зашифровані в стані спокою та під час передачі.';

  @override
  String get readOnlyScope => 'Лише читання';

  @override
  String get fullAccessScope => 'Повний доступ';

  @override
  String get readScope => 'Читання';

  @override
  String get writeScope => 'Запис';

  @override
  String get apiKeyCreated => 'API ключ створено!';

  @override
  String get saveKeyWarning => 'Збережіть цей ключ зараз! Ви більше не зможете його побачити.';

  @override
  String get yourApiKey => 'ВАШ API КЛЮЧ';

  @override
  String get tapToCopy => 'Торкніться, щоб скопіювати';

  @override
  String get copyKey => 'Копіювати ключ';

  @override
  String get createApiKey => 'Створити API ключ';

  @override
  String get accessDataProgrammatically => 'Програмний доступ до ваших даних';

  @override
  String get keyNameLabel => 'НАЗВА КЛЮЧА';

  @override
  String get keyNamePlaceholder => 'напр., Моя інтеграція';

  @override
  String get permissionsLabel => 'ДОЗВОЛИ';

  @override
  String get permissionsInfoNote => 'R = Читання, W = Запис. За замовчуванням лише читання, якщо нічого не вибрано.';

  @override
  String get developerApi => 'API розробника';

  @override
  String get createAKeyToGetStarted => 'Створіть ключ, щоб почати';

  @override
  String errorWithMessage(String error) {
    return 'Помилка: $error';
  }

  @override
  String get omiTraining => 'Навчання Omi';

  @override
  String get trainingDataProgram => 'Програма даних для навчання';

  @override
  String get getOmiUnlimitedFree => 'Отримайте Omi Pro безкоштовно, надавши свої дані для навчання моделей ШІ.';

  @override
  String get trainingDataBullets => '• Ваші дані допомагають покращувати моделі ШІ\n• Передаються лише нечутливі дані';

  @override
  String get learnMoreAtOmiTraining => 'Дізнайтеся більше на omi.me/training';

  @override
  String get agreeToContributeData => 'Я розумію і погоджуюсь надати свої дані для навчання ШІ';

  @override
  String get submitRequest => 'Надіслати запит';

  @override
  String get thankYouRequestUnderReview => 'Дякуємо! Ваш запит розглядається. Ми повідомимо вас після схвалення.';

  @override
  String planRemainsActiveUntil(String date) {
    return 'Ваш план залишиться активним до $date. Після цього ви втратите доступ до необмежених функцій.';
  }

  @override
  String get confirmCancellation => 'Підтвердити скасування';

  @override
  String get keepMyPlan => 'Зберегти мій план';

  @override
  String get subscriptionSetToCancel => 'Вашу підписку встановлено для скасування в кінці періоду.';

  @override
  String get switchedToOnDevice => 'Переключено на транскрипцію на пристрої';

  @override
  String get couldNotSwitchToFreePlan => 'Не вдалося перейти на безкоштовний план. Будь ласка, спробуйте ще раз.';

  @override
  String get couldNotLoadPlans => 'Не вдалося завантажити доступні плани. Будь ласка, спробуйте ще раз.';

  @override
  String get selectedPlanNotAvailable => 'Вибраний план недоступний. Будь ласка, спробуйте ще раз.';

  @override
  String get upgradeToAnnualPlan => 'Оновити до річного плану';

  @override
  String get importantBillingInfo => 'Важлива інформація про виставлення рахунків:';

  @override
  String get monthlyPlanContinues => 'Ваш поточний місячний план продовжуватиметься до кінця розрахункового періоду';

  @override
  String get paymentMethodCharged =>
      'Ваш існуючий спосіб оплати буде автоматично списано, коли закінчиться ваш місячний план';

  @override
  String get annualSubscriptionStarts => 'Ваша 12-місячна річна підписка розпочнеться автоматично після списання';

  @override
  String get thirteenMonthsCoverage =>
      'Ви отримаєте 13 місяців покриття загалом (поточний місяць + 12 місяців річної підписки)';

  @override
  String get confirmUpgrade => 'Підтвердити оновлення';

  @override
  String get confirmPlanChange => 'Підтвердити зміну плану';

  @override
  String get confirmAndProceed => 'Підтвердити і продовжити';

  @override
  String get upgradeScheduled => 'Оновлення заплановано';

  @override
  String get changePlan => 'Змінити план';

  @override
  String get upgradeAlreadyScheduled => 'Ваше оновлення до річного плану вже заплановано';

  @override
  String get youAreOnUnlimitedPlan => 'Ви на плані Безлімітний.';

  @override
  String planEndedOn(String date) {
    return 'Ваш план закінчився $date.\nПідпишіться знову зараз - з вас буде негайно списано за новий розрахунковий період.';
  }

  @override
  String yourPlanEndsOn(String plan, String date) {
    return 'Ваш план $plan закінчується $date.';
  }

  @override
  String resubscribeNowNoChargeUntil(String date) {
    return 'Підпишіться знову, щоб зберегти переваги - без оплати до $date.';
  }

  @override
  String planSetToCancelOn(String date) {
    return 'Ваш план налаштовано на скасування $date.\nПідпишіться знову, щоб зберегти переваги - без оплати до $date.';
  }

  @override
  String get annualPlanStartsAutomatically =>
      'Ваш річний план розпочнеться автоматично, коли закінчиться ваш місячний план.';

  @override
  String yourPlanWillRenewOn(String plan, String date) {
    return 'Ваш план $plan поновиться $date.';
  }

  @override
  String planRenewsOn(String date) {
    return 'Ваш план поновлюється $date.';
  }

  @override
  String get unlimitedConversations => 'Необмежені розмови';

  @override
  String get askOmiAnything => 'Запитайте Omi будь-що про своє життя';

  @override
  String get unlockOmiInfiniteMemory => 'Необмежені спогади';

  @override
  String get youreOnAnnualPlan => 'Ви на річному плані';

  @override
  String get alreadyBestValuePlan => 'У вас вже найвигідніший план. Зміни не потрібні.';

  @override
  String get unableToLoadPlans => 'Не вдалося завантажити плани';

  @override
  String get checkConnectionTryAgain => 'Перевірте з’єднання та спробуйте ще раз.';

  @override
  String get useFreePlan => 'Використати безкоштовний план';

  @override
  String get continueText => 'Продовжити';

  @override
  String get checkoutExistingSubscription =>
      'У вас уже є підписка. Керуйте поточною підпискою замість оформлення нової.';

  @override
  String get resubscribeFirstToChangePlans => 'Спочатку підпишіться знову, щоб змінити план.';

  @override
  String get resubscribe => 'Підписатися знову';

  @override
  String get couldNotOpenPaymentSettings => 'Не вдалося відкрити налаштування оплати. Будь ласка, спробуйте ще раз.';

  @override
  String get managePaymentMethod => 'Керування способом оплати';

  @override
  String get cancelSubscription => 'Скасувати підписку';

  @override
  String endsOnDate(String date) {
    return 'Закінчується $date';
  }

  @override
  String get active => 'Активний';

  @override
  String get freePlan => 'Безкоштовний план';

  @override
  String get configure => 'Налаштувати';

  @override
  String get privacyInformation => 'Інформація про конфіденційність';

  @override
  String get yourPrivacyMattersToUs => 'Ваша конфіденційність важлива для нас';

  @override
  String get whatWeTrack => 'Що ми відстежуємо';

  @override
  String get anonymityAndPrivacy => 'Анонімність і конфіденційність';

  @override
  String get optInAndOptOutOptions => 'Опції згоди та відмови';

  @override
  String get ourCommitment => 'Наше зобов\'язання';

  @override
  String get password => 'Пароль';

  @override
  String get saveCredentials => 'Зберегти облікові дані';

  @override
  String get clearCredentials => 'Очистити облікові дані';

  @override
  String summaryGeneratedForDate(String date) {
    return 'Підсумок створено для $date';
  }

  @override
  String get failedToGenerateSummaryCheckConversations =>
      'Не вдалося створити підсумок. Переконайтеся, що у вас є розмови за цей день.';

  @override
  String get summaryNotFound => 'Підсумок не знайдено';

  @override
  String get yourDaysJourney => 'Ваша подорож за день';

  @override
  String get highlights => 'Основні моменти';

  @override
  String get unresolvedQuestions => 'Невирішені питання';

  @override
  String get decisions => 'Рішення';

  @override
  String get learnings => 'Висновки';

  @override
  String get autoDeletesAfterThreeDays => 'Автоматично видаляється через 3 дні.';

  @override
  String get knowledgeGraphDeletedSuccessfully => 'Граф знань успішно видалено';

  @override
  String get exportStartedMayTakeFewSeconds => 'Експорт розпочато. Це може зайняти кілька секунд…';

  @override
  String get configureDailySummaryDigest => 'Налаштуйте щоденний підсумок завдань';

  @override
  String accessesDataTypes(String dataTypes) {
    return 'Доступ до $dataTypes';
  }

  @override
  String triggeredByType(String triggerType) {
    return 'запускається $triggerType';
  }

  @override
  String accessesAndTriggeredBy(String accessDescription, String triggerDescription) {
    return '$accessDescription і $triggerDescription.';
  }

  @override
  String isTriggeredBy(String triggerDescription) {
    return '$triggerDescription.';
  }

  @override
  String get noSpecificDataAccessConfigured => 'Конкретний доступ до даних не налаштовано.';

  @override
  String get minutes => 'хвилин';

  @override
  String get omiHas => 'У Omi:';

  @override
  String get premiumMinutesUsed => 'Преміум хвилини використано.';

  @override
  String get setupOnDevice => 'Налаштувати на пристрої';

  @override
  String get forUnlimitedFreeTranscription => 'для необмеженої безкоштовної транскрипції.';

  @override
  String premiumMinsLeft(int count) {
    return 'Залишилось $count преміум хвилин.';
  }

  @override
  String get alwaysAvailable => 'завжди доступно.';

  @override
  String get importHistory => 'Історія імпорту';

  @override
  String get noImportsYet => 'Імпортів поки немає';

  @override
  String get selectZipFileToImport => 'Виберіть .zip файл для імпорту!';

  @override
  String get otherDevicesComingSoon => 'Інші пристрої незабаром';

  @override
  String get deleteAllLimitlessConversations => 'Видалити всі розмови Limitless?';

  @override
  String get deleteAllLimitlessWarning =>
      'Усі розмови, імпортовані з Limitless, буде видалено. Цю дію неможливо скасувати.';

  @override
  String deletedLimitlessConversations(int count) {
    return 'Видалено $count розмов Limitless';
  }

  @override
  String get failedToDeleteConversations => 'Не вдалося видалити розмови';

  @override
  String get deleteImportedData => 'Видалити імпортовані дані';

  @override
  String get statusPending => 'Очікує';

  @override
  String get statusProcessing => 'Обробка';

  @override
  String get statusCompleted => 'Завершено';

  @override
  String get statusFailed => 'Помилка';

  @override
  String nConversations(int count) {
    return '$count розмов';
  }

  @override
  String get pleaseEnterName => 'Будь ласка, введіть ім\'я';

  @override
  String get nameMustBeBetweenCharacters => 'Ім\'я має бути від 2 до 40 символів';

  @override
  String get deleteSampleQuestion => 'Видалити зразок?';

  @override
  String deleteSampleConfirmation(String name) {
    return 'Зразок голосу $name буде видалено. Цю дію неможливо скасувати.';
  }

  @override
  String get confirmDeletion => 'Підтвердити видалення';

  @override
  String deletePersonConfirmation(String name) {
    return 'Це видалить зразки голосу $name, і скасувати це не можна. Репліки в минулих розмовах стануть безіменними мовцями.';
  }

  @override
  String get howItWorksTitle => 'Як це працює?';

  @override
  String get tapToDelete => 'Торкніться, щоб видалити';

  @override
  String get newTag => 'НОВЕ';

  @override
  String get needHelpChatWithUs => 'Потрібна допомога? Напишіть нам';

  @override
  String get localStorageEnabled => 'Локальне сховище увімкнено';

  @override
  String get localStorageDisabled => 'Локальне сховище вимкнено';

  @override
  String failedToUpdateSettings(String error) {
    return 'Не вдалося оновити налаштування: $error';
  }

  @override
  String get privacyNotice => 'Повідомлення про конфіденційність';

  @override
  String get recordingsMayCaptureOthers =>
      'Записи можуть фіксувати голоси інших людей. Перед увімкненням переконайтеся, що ви отримали згоду від усіх учасників.';

  @override
  String get enable => 'Увімкнути';

  @override
  String get storeAudioOnPhone => 'Зберігати аудіо на телефоні';

  @override
  String get on => 'Увімк.';

  @override
  String get storeAudioDescription =>
      'Нещодавні розмови відтворюються миттєво з телефона. Omi зберігає записи за останні 7 днів обсягом до 2 ГБ і завжди зберігає аудіо, яке ще не завантажено. Виберіть «Завжди», щоб зберігати все.';

  @override
  String get cloudStorageEnabled => 'Хмарне сховище увімкнено';

  @override
  String get cloudStorageDisabled => 'Хмарне сховище вимкнено';

  @override
  String get enableCloudStorage => 'Увімкнути хмарне сховище';

  @override
  String get storeAudioOnCloud => 'Зберігати аудіо в хмарі';

  @override
  String get cloudStorageDialogMessage =>
      'Ваші записи в реальному часі зберігатимуться в приватному хмарному сховищі під час розмови.';

  @override
  String get storeAudioCloudDescription =>
      'Завантажує ваші записи, поки ви говорите, щоб ви могли відтворити їх пізніше.';

  @override
  String get downloadingFirmware => 'Завантаження прошивки';

  @override
  String get installingFirmware => 'Встановлення прошивки';

  @override
  String get firmwareUpdateWarning =>
      'Не закривайте програму та не вимикайте пристрій. Це може пошкодити ваш пристрій.';

  @override
  String get firmwareUpdated => 'Прошивку оновлено';

  @override
  String restartDeviceToComplete(Object deviceName) {
    return 'Будь ласка, перезавантажте $deviceName, щоб завершити оновлення.';
  }

  @override
  String get yourDeviceIsUpToDate => 'Ваш пристрій оновлено';

  @override
  String get currentVersion => 'Поточна версія';

  @override
  String get latestVersion => 'Остання версія';

  @override
  String get whatsNew => 'Що нового';

  @override
  String get installUpdate => 'Встановити оновлення';

  @override
  String get updateNow => 'Оновити зараз';

  @override
  String get updateGuide => 'Посібник з оновлення';

  @override
  String get checkingForUpdates => 'Перевірка оновлень';

  @override
  String get checkingFirmwareVersion => 'Перевірка версії прошивки…';

  @override
  String get firmwareUpdate => 'Оновлення прошивки';

  @override
  String get payments => 'Платежі';

  @override
  String get connectPaymentMethodInfo =>
      'Підключіть спосіб оплати нижче, щоб почати отримувати виплати за ваші додатки.';

  @override
  String get selectedPaymentMethod => 'Обраний спосіб оплати';

  @override
  String get availablePaymentMethods => 'Доступні способи оплати';

  @override
  String get activeStatus => 'Активний';

  @override
  String get connectedStatus => 'Підключено';

  @override
  String get notConnectedStatus => 'Не підключено';

  @override
  String get setActive => 'Встановити активним';

  @override
  String get getPaidThroughStripe => 'Отримуйте оплату за продажі додатків через Stripe';

  @override
  String get monthlyPayouts => 'Щомісячні виплати';

  @override
  String get monthlyPayoutsDescription => 'Отримуйте щомісячні виплати прямо на рахунок, коли заробите \$10';

  @override
  String get secureAndReliable => 'Безпечно та надійно';

  @override
  String get stripeSecureDescription => 'Stripe забезпечує безпечні та своєчасні перекази доходів від додатка';

  @override
  String get selectYourCountry => 'Виберіть свою країну';

  @override
  String get countrySelectionPermanent => 'Вибір країни є постійним і не може бути змінений пізніше.';

  @override
  String get byClickingConnectNow => 'Натискаючи \"Підключити зараз\", ви погоджуєтесь з';

  @override
  String get stripeConnectedAccountAgreement => 'Угода про підключений обліковий запис Stripe';

  @override
  String get errorConnectingToStripe => 'Помилка підключення до Stripe! Будь ласка, спробуйте пізніше.';

  @override
  String get connectingYourStripeAccount => 'Підключення вашого облікового запису Stripe';

  @override
  String get stripeOnboardingInstructions =>
      'Будь ласка, завершіть процес реєстрації Stripe у вашому браузері. Ця сторінка автоматично оновиться після завершення.';

  @override
  String get failedTryAgain => 'Не вдалося? Спробувати знову';

  @override
  String get illDoItLater => 'Зроблю це пізніше';

  @override
  String get successfullyConnected => 'Успішно підключено!';

  @override
  String get stripeReadyForPayments =>
      'Ваш обліковий запис Stripe готовий отримувати платежі. Ви можете одразу почати заробляти на продажах додатків.';

  @override
  String get updateStripeDetails => 'Оновити дані Stripe';

  @override
  String get errorUpdatingStripeDetails => 'Помилка оновлення даних Stripe! Будь ласка, спробуйте пізніше.';

  @override
  String get updatePayPal => 'Оновити PayPal';

  @override
  String get setUpPayPal => 'Налаштувати PayPal';

  @override
  String get updatePayPalAccountDetails => 'Оновіть дані вашого облікового запису PayPal';

  @override
  String get connectPayPalToReceivePayments =>
      'Підключіть свій обліковий запис PayPal, щоб почати отримувати платежі за ваші додатки';

  @override
  String get paypalEmail => 'Email PayPal';

  @override
  String get paypalMeLink => 'Посилання PayPal.me';

  @override
  String get stripeRecommendation =>
      'Якщо Stripe доступний у вашій країні, ми наполегливо рекомендуємо використовувати його для швидших і простіших виплат.';

  @override
  String get updatePayPalDetails => 'Оновити дані PayPal';

  @override
  String get savePayPalDetails => 'Зберегти дані PayPal';

  @override
  String get pleaseEnterPayPalEmail => 'Будь ласка, введіть ваш email PayPal';

  @override
  String get pleaseEnterPayPalMeLink => 'Будь ласка, введіть ваше посилання PayPal.me';

  @override
  String get doNotIncludeHttpInLink => 'Не включайте http, https або www у посилання';

  @override
  String get pleaseEnterValidPayPalMeLink => 'Будь ласка, введіть дійсне посилання PayPal.me';

  @override
  String get pleaseEnterValidEmail => 'Будь ласка, введіть дійсну адресу електронної пошти';

  @override
  String get syncingYourRecordings => 'Синхронізація ваших записів';

  @override
  String get syncYourRecordings => 'Синхронізуйте ваші записи';

  @override
  String get syncNow => 'Синхронізувати зараз';

  @override
  String get error => 'Помилка';

  @override
  String get speechSamples => 'Зразки голосу';

  @override
  String additionalSampleIndex(String index) {
    return 'Додатковий зразок $index';
  }

  @override
  String durationSeconds(String seconds) {
    return 'Тривалість: $seconds секунд';
  }

  @override
  String get additionalSpeechSampleRemoved => 'Додатковий зразок голосу видалено';

  @override
  String get consentDataMessage =>
      'Продовжуючи, ваші розмови, записи та особиста інформація будуть надійно зберігатися на наших серверах. Ваші аудіозаписи та транскрипції обробляються сторонніми AI-сервісами (включаючи Deepgram для транскрипції та OpenAI для аналізу), щоб надати вам аналітику на основі ШІ та увімкнути всі функції додатку.';

  @override
  String get tasksEmptyStateMessage => 'Почніть розмову, щоб створити завдання.';

  @override
  String get clearChatAction => 'Очистити чат';

  @override
  String get enableApps => 'Увімкнути додатки';

  @override
  String get omiAppName => 'Omi';

  @override
  String get showMore => 'показати більше ↓';

  @override
  String get showLess => 'показати менше ↑';

  @override
  String get loadingYourRecording => 'Завантаження запису…';

  @override
  String get photoDiscardedMessage => 'Це фото було відхилено, оскільки воно не було значущим.';

  @override
  String get analyzing => 'Аналіз…';

  @override
  String get searchCountries => 'Пошук країн...';

  @override
  String get checkingAppleWatch => 'Перевірка Apple Watch…';

  @override
  String get installOmiOnAppleWatch => 'Встановіть Omi на\nApple Watch';

  @override
  String get installOmiOnAppleWatchDescription =>
      'Щоб використовувати Apple Watch з Omi, спочатку потрібно встановити додаток Omi на годинник.';

  @override
  String get openOmiOnAppleWatch => 'Відкрийте Omi на\nApple Watch';

  @override
  String get openOmiOnAppleWatchDescription =>
      'Додаток Omi встановлено на Apple Watch. Відкрийте його та натисніть Старт.';

  @override
  String get openWatchApp => 'Відкрити додаток Watch';

  @override
  String get iveInstalledAndOpenedTheApp => 'Я встановив і відкрив додаток';

  @override
  String get unableToOpenWatchApp =>
      'Відкрийте застосунок Watch на iPhone. Знайдіть Omi у розділі «Доступні програми» і натисніть «Установити».';

  @override
  String get appleWatchConnectedSuccessfully => 'Apple Watch успішно підключено!';

  @override
  String get appleWatchNotReachable =>
      'Не вдалося з\'єднатися з вашим Apple Watch. Відкрийте Omi на годиннику та спробуйте ще раз.';

  @override
  String errorCheckingConnection(String error) {
    return 'Помилка перевірки підключення: $error';
  }

  @override
  String get muted => 'Вимкнено звук';

  @override
  String get processNow => 'Обробити зараз';

  @override
  String get finishedConversation => 'Завершити розмову?';

  @override
  String get stopRecordingConfirmation => 'Зупинити запис і підсумувати розмову зараз?';

  @override
  String get conversationEndsManually => 'Розмова завершиться лише вручну.';

  @override
  String conversationSummarizedAfterMinutes(int minutes, String suffix) {
    return 'Розмова підсумовується після $minutes хвилин$suffix мовчання.';
  }

  @override
  String get dontAskAgain => 'Більше не питати';

  @override
  String get waitingForTranscriptOrPhotos => 'Очікування транскрипції або фотографій…';

  @override
  String get noSummaryYet => 'Ще немає підсумку';

  @override
  String hints(String text) {
    return 'Підказки: $text';
  }

  @override
  String get testConversationPrompt => 'Тестувати запит розмови';

  @override
  String get prompt => 'Запит';

  @override
  String get result => 'Результат:';

  @override
  String get compareTranscripts => 'Порівняти транскрипції';

  @override
  String get notHelpful => 'Не корисно';

  @override
  String get exportTasksWithOneTap => 'Експортуйте завдання одним дотиком!';

  @override
  String get inProgress => 'В процесі';

  @override
  String get photos => 'Фото';

  @override
  String get rawData => 'Необроблені дані';

  @override
  String get content => 'Вміст';

  @override
  String get noSummary => 'Немає підсумку';

  @override
  String get updateOmiFirmware => 'Оновити прошивку Omi';

  @override
  String get anErrorOccurredTryAgain => 'Сталася помилка. Будь ласка, спробуйте ще раз.';

  @override
  String get welcomeBackSimple => 'З поверненням';

  @override
  String get addVocabularyDescription => 'Додайте слова, які Omi повинен розпізнавати під час транскрипції.';

  @override
  String get enterWordsCommaSeparated => 'Введіть слова (через кому)';

  @override
  String get whenToReceiveDailySummary => 'Коли отримувати щоденний підсумок';

  @override
  String get checkingNextSevenDays => 'Перевірка наступних 7 днів';

  @override
  String failedToDeleteError(String error) {
    return 'Не вдалося видалити: $error';
  }

  @override
  String get developerApiKeys => 'API-ключі розробника';

  @override
  String get noApiKeysCreateOne => 'Немає API-ключів. Створіть один, щоб почати.';

  @override
  String get commandRequired => '⌘ обов\'язкова';

  @override
  String get spaceKey => 'Пробіл';

  @override
  String loadMoreRemaining(String count) {
    return 'Завантажити ще ($count залишилося)';
  }

  @override
  String wrappedTopPercentUser(String percentile) {
    return 'Топ $percentile% користувач';
  }

  @override
  String get wrappedMinutes => 'хвилин';

  @override
  String get wrappedConversations => 'розмов';

  @override
  String get wrappedDaysActive => 'активних днів';

  @override
  String get wrappedYouTalkedAbout => 'Ви говорили про';

  @override
  String get wrappedActionItems => 'Завдання';

  @override
  String get wrappedTasksCreated => 'створених завдань';

  @override
  String get wrappedCompleted => 'виконано';

  @override
  String wrappedCompletionRate(String rate) {
    return '$rate% завершеність';
  }

  @override
  String get wrappedYourTopDays => 'Ваші найкращі дні';

  @override
  String get wrappedBestMoments => 'Найкращі моменти';

  @override
  String get wrappedMyBuddies => 'Мої друзі';

  @override
  String get wrappedCouldntStopTalkingAbout => 'Не міг перестати говорити про';

  @override
  String get wrappedShow => 'СЕРІАЛ';

  @override
  String get wrappedMovie => 'ФІЛЬМ';

  @override
  String get wrappedBook => 'КНИГА';

  @override
  String get wrappedCelebrity => 'ЗНАМЕНИТІСТЬ';

  @override
  String get wrappedFood => 'ЇЖА';

  @override
  String get wrappedMovieRecs => 'Рекомендації фільмів для друзів';

  @override
  String get wrappedBiggest => 'Найбільший';

  @override
  String get wrappedStruggle => 'Виклик';

  @override
  String get wrappedButYouPushedThrough => 'Але ви впоралися 💪';

  @override
  String get wrappedWin => 'Перемога';

  @override
  String get wrappedYouDidIt => 'У вас вийшло! 🎉';

  @override
  String get wrappedTopPhrases => 'Топ-5 фраз';

  @override
  String get wrappedMins => 'хв';

  @override
  String get wrappedConvos => 'розмов';

  @override
  String get wrappedDays => 'днів';

  @override
  String get wrappedMyBuddiesLabel => 'МОЇ ДРУЗІ';

  @override
  String get wrappedObsessionsLabel => 'ЗАХОПЛЕННЯ';

  @override
  String get wrappedStruggleLabel => 'ВИКЛИК';

  @override
  String get wrappedWinLabel => 'ПЕРЕМОГА';

  @override
  String get wrappedTopPhrasesLabel => 'ТОП ФРАЗ';

  @override
  String get wrappedLetsHitRewind => 'Давай перемотаємо твій';

  @override
  String get wrappedGenerateMyWrapped => 'Створити мій Wrapped';

  @override
  String get wrappedProcessingDefault => 'Обробка…';

  @override
  String get wrappedCreatingYourStory => 'Створюємо твою\nісторію 2025…';

  @override
  String get wrappedSomethingWentWrong => 'Щось пішло\nне так';

  @override
  String get wrappedAnErrorOccurred => 'Сталася помилка';

  @override
  String get wrappedTryAgain => 'Спробувати ще';

  @override
  String get wrappedNoDataAvailable => 'Дані недоступні';

  @override
  String get wrappedOmiLifeRecap => 'Огляд життя Omi';

  @override
  String get wrappedSwipeUpToBegin => 'Свайпни вгору, щоб почати';

  @override
  String get wrappedShareText => 'Мій 2025, збережений Omi ✨ omi.me/wrapped';

  @override
  String get wrappedFailedToShare => 'Не вдалося поділитися. Будь ласка, спробуйте ще раз.';

  @override
  String get wrappedFailedToStartGeneration => 'Не вдалося почати генерацію. Будь ласка, спробуйте ще раз.';

  @override
  String get wrappedStarting => 'Запуск…';

  @override
  String get wrappedShare => 'Поділитися';

  @override
  String get wrappedShareYourWrapped => 'Поділися своїм Wrapped';

  @override
  String get wrappedMy2025 => 'Мій 2025';

  @override
  String get wrappedRememberedByOmi => 'збережений Omi';

  @override
  String get wrappedMostFunDay => 'Найвеселіший';

  @override
  String get wrappedMostProductiveDay => 'Найпродуктивніший';

  @override
  String get wrappedMostIntenseDay => 'Найінтенсивніший';

  @override
  String get wrappedFunniestMoment => 'Найсмішніший';

  @override
  String get wrappedMostCringeMoment => 'Найніяковіший';

  @override
  String get wrappedMinutesLabel => 'хвилин';

  @override
  String get wrappedConversationsLabel => 'розмов';

  @override
  String get wrappedDaysActiveLabel => 'активних днів';

  @override
  String get wrappedTasksGenerated => 'завдань створено';

  @override
  String get wrappedTasksCompleted => 'завдань виконано';

  @override
  String get wrappedTopFivePhrases => 'Топ-5 фраз';

  @override
  String get wrappedAGreatDay => 'Чудовий день';

  @override
  String get wrappedGettingItDone => 'Зробити це';

  @override
  String get wrappedAChallenge => 'Виклик';

  @override
  String get wrappedAHilariousMoment => 'Смішний момент';

  @override
  String get wrappedThatAwkwardMoment => 'Той ніяковий момент';

  @override
  String get wrappedYouHadFunnyMoments => 'У тебе були смішні моменти цього року!';

  @override
  String get wrappedWeveAllBeenThere => 'Ми всі через це проходили!';

  @override
  String get wrappedFriend => 'Друг';

  @override
  String get wrappedYourBuddy => 'Твій друг!';

  @override
  String get wrappedNotMentioned => 'Не згадано';

  @override
  String get wrappedTheHardPart => 'Важка частина';

  @override
  String get wrappedPersonalGrowth => 'Особистісний ріст';

  @override
  String get wrappedFunDay => 'Веселий';

  @override
  String get wrappedProductiveDay => 'Продуктивний';

  @override
  String get wrappedIntenseDay => 'Інтенсивний';

  @override
  String get wrappedFunnyMomentTitle => 'Смішний момент';

  @override
  String get wrappedCringeMomentTitle => 'Ніяковий момент';

  @override
  String get wrappedYouTalkedAboutBadge => 'Ти говорив про';

  @override
  String get wrappedCompletedLabel => 'Виконано';

  @override
  String get wrappedMyBuddiesCard => 'Мої друзі';

  @override
  String get wrappedBuddiesLabel => 'ДРУЗІ';

  @override
  String get wrappedObsessionsLabelUpper => 'ЗАХОПЛЕННЯ';

  @override
  String get wrappedStruggleLabelUpper => 'БОРОТЬБА';

  @override
  String get wrappedWinLabelUpper => 'ПЕРЕМОГА';

  @override
  String get wrappedTopPhrasesLabelUpper => 'ТОП ФРАЗИ';

  @override
  String get wrappedYourHeader => 'Твої';

  @override
  String get wrappedTopDaysHeader => 'Найкращі дні';

  @override
  String get wrappedYourTopDaysBadge => 'Твої найкращі дні';

  @override
  String get wrappedBestHeader => 'Найкращі';

  @override
  String get wrappedMomentsHeader => 'Моменти';

  @override
  String get wrappedBestMomentsBadge => 'Найкращі моменти';

  @override
  String get wrappedBiggestHeader => 'Найбільший';

  @override
  String get wrappedStruggleHeader => 'Боротьба';

  @override
  String get wrappedWinHeader => 'Перемога';

  @override
  String get wrappedButYouPushedThroughEmoji => 'Але ти впорався 💪';

  @override
  String get wrappedYouDidItEmoji => 'Ти зробив це! 🎉';

  @override
  String get wrappedHours => 'годин';

  @override
  String get wrappedActions => 'дій';

  @override
  String get multipleSpeakersDetected => 'Виявлено кількох мовців';

  @override
  String get multipleSpeakersDescription =>
      'Схоже, що в записі є кілька мовців. Переконайтеся, що ви знаходитесь у тихому місці, і спробуйте знову.';

  @override
  String get invalidRecordingDetected => 'Виявлено недійсний запис';

  @override
  String get notEnoughSpeechDescription =>
      'Недостатньо мовлення виявлено. Будь ласка, говоріть більше і спробуйте знову.';

  @override
  String get speechDurationDescription => 'Переконайтеся, що ви говорите не менше 5 секунд і не більше 90.';

  @override
  String get connectionLostDescription =>
      'Зʼєднання було перервано. Перевірте підключення до інтернету і спробуйте знову.';

  @override
  String get howToTakeGoodSample => 'Як зробити хороший зразок?';

  @override
  String get goodSampleInstructions =>
      '1. Переконайтеся, що ви в тихому місці.\n2. Говоріть чітко і природно.\n3. Переконайтеся, що ваш пристрій знаходиться в природному положенні на шиї.\n\nПісля створення ви завжди можете покращити його або зробити знову.';

  @override
  String get noDeviceConnectedUseMic => 'Пристрій не підключено. Буде використано мікрофон телефону.';

  @override
  String get doItAgain => 'Зробити знову';

  @override
  String get listenToSpeechProfile => 'Послухати мій голосовий профіль ➡️';

  @override
  String get recognizingOthers => 'Розпізнавання інших 👀';

  @override
  String get keepGoingGreat => 'Продовжуйте, у вас чудово виходить';

  @override
  String get somethingWentWrongTryAgain => 'Щось пішло не так! Будь ласка, спробуйте пізніше.';

  @override
  String get uploadingVoiceProfile => 'Завантаження вашого голосового профілю….';

  @override
  String get memorizingYourVoice => 'Запам\'ятовування вашого голосу…';

  @override
  String get personalizingExperience => 'Персоналізація вашого досвіду…';

  @override
  String get keepSpeakingUntil100 => 'Продовжуйте говорити, поки не досягнете 100%.';

  @override
  String get greatJobAlmostThere => 'Чудова робота, майже готово';

  @override
  String get soCloseJustLittleMore => 'Так близько, ще трохи';

  @override
  String get notificationFrequency => 'Частота сповіщень';

  @override
  String get controlNotificationFrequency => 'Контролюйте, як часто Omi надсилає вам проактивні сповіщення.';

  @override
  String get yourScore => 'Ваш рахунок';

  @override
  String get dailyScoreBreakdown => 'Деталі денного рахунку';

  @override
  String get todaysScore => 'Сьогоднішній рахунок';

  @override
  String get tasksCompleted => 'Завдання виконано';

  @override
  String get completionRate => 'Відсоток виконання';

  @override
  String get howItWorks => 'Як це працює';

  @override
  String get dailyScoreExplanation =>
      'Ваш денний рахунок базується на виконанні завдань. Виконуйте завдання, щоб покращити рахунок!';

  @override
  String get notificationFrequencyDescription =>
      'Контролюйте, як часто Omi надсилає вам проактивні сповіщення та нагадування.';

  @override
  String get sliderOff => 'Вимк.';

  @override
  String get sliderMax => 'Макс.';

  @override
  String summaryGeneratedFor(String date) {
    return 'Підсумок створено для $date';
  }

  @override
  String get failedToGenerateSummary => 'Не вдалося створити підсумок. Переконайтеся, що у вас є розмови за цей день.';

  @override
  String get recap => 'Огляд';

  @override
  String deleteQuoted(String name) {
    return 'Видалити «$name»';
  }

  @override
  String moveConversationsTo(int count) {
    return 'Перемістити $count розмов до:';
  }

  @override
  String get noFolder => 'Без папки';

  @override
  String get removeFromAllFolders => 'Видалити з усіх папок';

  @override
  String get searchAppsPlaceholder => 'Шукати серед 1500+ додатків';

  @override
  String get filters => 'Фільтри';

  @override
  String get frequencyOff => 'Вимкнено';

  @override
  String get frequencyMinimal => 'Мінімальна';

  @override
  String get frequencyLow => 'Низька';

  @override
  String get frequencyBalanced => 'Збалансована';

  @override
  String get frequencyHigh => 'Висока';

  @override
  String get frequencyMaximum => 'Максимальна';

  @override
  String get frequencyDescOff => 'Без проактивних сповіщень';

  @override
  String get frequencyDescMinimal => 'Лише термінове, приблизно 1–3 на день';

  @override
  String get frequencyDescLow => 'Лише важливе, приблизно 3–5 на день';

  @override
  String get frequencyDescBalanced => 'Корисні пропозиції, приблизно 5–8 на день';

  @override
  String get frequencyDescHigh => 'Більше пропозицій, приблизно 6–9 на день';

  @override
  String get frequencyDescMaximum => 'Кожен корисний зв’язок, до 9 на день';

  @override
  String get clearChatQuestion => 'Очистити чат?';

  @override
  String get syncingMessages => 'Синхронізація повідомлень з сервером…';

  @override
  String get chatAppsTitle => 'Чат-застосунки';

  @override
  String get selectApp => 'Обрати застосунок';

  @override
  String get noChatAppsEnabled => 'Чат-застосунки не ввімкнено.\nНатисніть \"Увімкнути застосунки\", щоб додати.';

  @override
  String get disable => 'Вимкнути';

  @override
  String get photoLibrary => 'Бібліотека фото';

  @override
  String get chooseFile => 'Обрати файл';

  @override
  String get connectAiAssistantsToYourData => 'Підключіть AI асистентів до ваших даних';

  @override
  String get oAuth => 'OAuth';

  @override
  String get trackYourGoalsOnHomepage => 'Відстежуйте свої особисті цілі на головній сторінці';

  @override
  String get deleteRecording => 'Видалити запис';

  @override
  String get thisCannotBeUndone => 'Цю дію неможливо скасувати.';

  @override
  String get sdCard => 'SD-карта';

  @override
  String get fromSd => 'З SD';

  @override
  String get limitless => 'Limitless';

  @override
  String get syncingStatus => 'Синхронізація';

  @override
  String get failedStatus => 'Помилка';

  @override
  String etaLabel(String time) {
    return 'Орієнтовний час: $time';
  }

  @override
  String get phone => 'Телефон';

  @override
  String get cancelSync => 'Скасувати синхронізацію';

  @override
  String get cancelSyncMessage => 'Вже завантажені дані будуть збережені. Ви зможете продовжити пізніше.';

  @override
  String get syncCancelled => 'Синхронізацію скасовано';

  @override
  String get deleteProcessedFiles => 'Видалити оброблені файли';

  @override
  String get processedFilesDeleted => 'Оброблені файли видалено';

  @override
  String get deviceNotResponding => 'Пристрій не відповідає. Спробуйте ще раз.';

  @override
  String get sdCardProcessing => 'Обробка SD-карти';

  @override
  String sdCardProcessingMessage(int count) {
    return 'Обробка $count запису(ів). Файли буде видалено з SD-карти після обробки.';
  }

  @override
  String get process => 'Обробити';

  @override
  String get processingFailed => 'Помилка обробки';

  @override
  String get downloadingFromSdCard => 'Завантаження з SD-карти';

  @override
  String conversationsCreated(int count) {
    return 'Створено $count розмов';
  }

  @override
  String get internetRequired => 'Потрібен інтернет';

  @override
  String get processAudio => 'Обробити аудіо';

  @override
  String get start => 'Почати';

  @override
  String get noRecordings => 'Немає записів';

  @override
  String get audioFromOmiWillAppearHere => 'Аудіо з вашого пристрою Omi з\'явиться тут';

  @override
  String get deleteProcessed => 'Видалити оброблені';

  @override
  String get tryDifferentFilter => 'Спробуйте інший фільтр';

  @override
  String get recordings => 'Записи';

  @override
  String get enableRemindersAccess =>
      'Будь ласка, увімкніть доступ до Нагадувань у Налаштуваннях для використання Нагадувань Apple';

  @override
  String todayAtTime(String time) {
    return 'Сьогодні о $time';
  }

  @override
  String yesterdayAtTime(String time) {
    return 'Вчора о $time';
  }

  @override
  String get lessThanAMinute => 'Менше хвилини';

  @override
  String estimatedMinutes(int count) {
    return '~$count хв.';
  }

  @override
  String estimatedHours(int count) {
    return '~$count год.';
  }

  @override
  String estimatedTimeRemaining(String time) {
    return 'Приблизно: залишилось $time';
  }

  @override
  String get summarizingConversation => 'Підсумовування розмови…\nЦе може зайняти кілька секунд';

  @override
  String get resummarizingConversation => 'Повторне підсумовування розмови…\nЦе може зайняти кілька секунд';

  @override
  String get nothingInterestingRetry => 'Нічого цікавого не знайдено,\nхочете спробувати ще раз?';

  @override
  String get noSummaryForConversation => 'Для цієї розмови\nнемає підсумку.';

  @override
  String get unknownLocation => 'Невідоме місцезнаходження';

  @override
  String get couldNotLoadMap => 'Не вдалося завантажити карту';

  @override
  String get triggerConversationIntegration => 'Запустити інтеграцію створення розмови';

  @override
  String get webhookUrlNotSet => 'URL вебхука не встановлено';

  @override
  String get setWebhookUrlInSettings =>
      'Встановіть URL вебхука в налаштуваннях розробника для використання цієї функції.';

  @override
  String get sendWebUrl => 'Надіслати веб-посилання';

  @override
  String get sendTranscript => 'Надіслати транскрипт';

  @override
  String get sendSummary => 'Надіслати підсумок';

  @override
  String get debugModeDetected => 'Виявлено режим налагодження';

  @override
  String get performanceReduced => 'Продуктивність може бути знижена';

  @override
  String autoClosingInSeconds(int seconds) {
    return 'Автоматичне закриття через $seconds секунд';
  }

  @override
  String get modelRequired => 'Потрібна модель';

  @override
  String get downloadWhisperModel => 'Завантажте модель whisper для використання транскрипції на пристрої';

  @override
  String get deviceNotCompatible => 'Ваш пристрій несумісний з транскрипцією на пристрої';

  @override
  String get deviceRequirements => 'Ваш пристрій не відповідає вимогам для транскрипції на пристрої';

  @override
  String get willLikelyCrash => 'Увімкнення, ймовірно, призведе до збою або зависання програми.';

  @override
  String get transcriptionSlowerLessAccurate => 'Транскрипція буде значно повільнішою та менш точною.';

  @override
  String get proceedAnyway => 'Все одно продовжити';

  @override
  String get olderDeviceDetected => 'Виявлено старіший пристрій';

  @override
  String get onDeviceSlower => 'Транскрипція на пристрої може бути повільнішою на цьому пристрої.';

  @override
  String get batteryUsageHigher => 'Використання батареї буде вищим, ніж при хмарній транскрипції.';

  @override
  String get considerOmiCloud => 'Розгляньте можливість використання Omi Cloud для кращої продуктивності.';

  @override
  String get highResourceUsage => 'Високе використання ресурсів';

  @override
  String get onDeviceIntensive => 'Транскрипція на пристрої є обчислювально інтенсивною.';

  @override
  String get batteryDrainIncrease => 'Споживання батареї значно зросте.';

  @override
  String get deviceMayWarmUp => 'Пристрій може нагрітися під час тривалого використання.';

  @override
  String get speedAccuracyLower => 'Швидкість і точність можуть бути нижчими, ніж у хмарних моделей.';

  @override
  String get cloudProvider => 'Хмарний провайдер';

  @override
  String get viewUsage => 'Переглянути використання';

  @override
  String get localProcessingInfo =>
      'Аудіо обробляється локально. Працює офлайн, більш приватно, але може бути менш точним.';

  @override
  String get model => 'Модель';

  @override
  String get performanceWarning => 'Попередження про продуктивність';

  @override
  String get largeModelWarning => 'Ця модель велика і може призвести до збою додатку або працювати дуже повільно.';

  @override
  String get usingNativeIosSpeech => 'Використання вбудованого розпізнавання мовлення iOS';

  @override
  String get noModelDownloadRequired =>
      'Буде використано вбудований мовний движок вашого пристрою. Завантаження моделі не потрібне.';

  @override
  String get modelReady => 'Модель готова';

  @override
  String get redownload => 'Перезавантажити';

  @override
  String get doNotCloseApp => 'Будь ласка, не закривайте програму.';

  @override
  String get downloading => 'Завантаження…';

  @override
  String get downloadModel => 'Завантажити модель';

  @override
  String estimatedSize(String size) {
    return 'Орієнтовний розмір: ~$size МБ';
  }

  @override
  String availableSpace(String space) {
    return 'Доступний простір: $space';
  }

  @override
  String get notEnoughSpace => 'Попередження: Недостатньо місця!';

  @override
  String get download => 'Завантажити';

  @override
  String downloadError(String error) {
    return 'Помилка завантаження: $error';
  }

  @override
  String get cancelled => 'Скасовано';

  @override
  String get deviceNotCompatibleTitle => 'Пристрій несумісний';

  @override
  String get deviceNotMeetRequirements => 'Ваш пристрій не відповідає вимогам для транскрипції на пристрої.';

  @override
  String get transcriptionSlowerOnDevice => 'Транскрипція на пристрої може бути повільнішою на цьому пристрої.';

  @override
  String get computationallyIntensive => 'Транскрипція на пристрої потребує значних обчислювальних ресурсів.';

  @override
  String get batteryDrainSignificantly => 'Розряд батареї значно збільшиться.';

  @override
  String get audioProcessedLocally =>
      'Аудіо обробляється локально. Працює офлайн, більш приватно, але споживає більше батареї.';

  @override
  String get languageLabel => 'Мова';

  @override
  String get modelLabel => 'Модель';

  @override
  String get modelTooLargeWarning =>
      'Ця модель велика і може спричинити збій програми або дуже повільну роботу на мобільних пристроях.\n\nРекомендується small або base.';

  @override
  String get nativeEngineNoDownload =>
      'Буде використано вбудований мовленнєвий рушій вашого пристрою. Завантаження моделі не потрібне.';

  @override
  String modelReadyWithName(String model) {
    return 'Модель готова ($model)';
  }

  @override
  String get reDownload => 'Завантажити знову';

  @override
  String downloadingModelProgress(String model, String received, String total) {
    return 'Завантаження $model: $received / $total МБ';
  }

  @override
  String preparingModel(String model) {
    return 'Підготовка $model…';
  }

  @override
  String downloadErrorWithMessage(String error) {
    return 'Помилка завантаження: $error';
  }

  @override
  String estimatedSizeWithValue(String size) {
    return 'Орієнтовний розмір: ~$size МБ';
  }

  @override
  String availableSpaceWithValue(String space) {
    return 'Доступний простір: $space';
  }

  @override
  String get omiTranscriptionOptimized =>
      'Транскрипція наживо в Omi створена для розмов у реальному часі й позначає, хто що сказав.';

  @override
  String get reset => 'Скинути';

  @override
  String get useTemplateFrom => 'Використати шаблон від';

  @override
  String get selectProviderTemplate => 'Виберіть шаблон провайдера…';

  @override
  String get quicklyPopulateResponse => 'Швидко заповнити відомим форматом відповіді провайдера';

  @override
  String get quicklyPopulateRequest => 'Швидко заповнити відомим форматом запиту провайдера';

  @override
  String get invalidJsonError => 'Недійсний JSON';

  @override
  String downloadModelWithName(String model) {
    return 'Завантажити модель ($model)';
  }

  @override
  String modelNameWithFile(String model) {
    return 'Модель: $model';
  }

  @override
  String get device => 'Пристрій';

  @override
  String get chatAssistantsTitle => 'Чат-асистенти';

  @override
  String get permissionReadConversations => 'Читати розмови';

  @override
  String get permissionReadMemories => 'Читати спогади';

  @override
  String get permissionReadTasks => 'Читати завдання';

  @override
  String get permissionCreateConversations => 'Створювати розмови';

  @override
  String get permissionCreateMemories => 'Створювати спогади';

  @override
  String get permissionTypeAccess => 'Доступ';

  @override
  String get permissionTypeCreate => 'Створення';

  @override
  String get permissionTypeTrigger => 'Тригер';

  @override
  String get permissionDescReadConversations => 'Цей додаток може отримати доступ до ваших розмов.';

  @override
  String get permissionDescReadMemories => 'Цей додаток може отримати доступ до ваших спогадів.';

  @override
  String get permissionDescReadTasks => 'Цей додаток може отримати доступ до ваших завдань.';

  @override
  String get permissionDescCreateConversations => 'Цей додаток може створювати нові розмови.';

  @override
  String get permissionDescCreateMemories => 'Цей додаток може створювати нові спогади.';

  @override
  String get realtimeListening => 'Прослуховування в реальному часі';

  @override
  String get setupCompleted => 'Завершено';

  @override
  String get pleaseSelectRating => 'Будь ласка, виберіть оцінку';

  @override
  String get writeReviewOptional => 'Написати відгук (необов\'язково)';

  @override
  String get setupQuestionsIntro => 'Допоможіть нам покращити Omi, відповівши на кілька запитань. 🫶 💜';

  @override
  String get setupQuestionProfession => '1. Чим ви займаєтесь?';

  @override
  String get setupQuestionUsage => '2. Де ви плануєте використовувати Omi?';

  @override
  String get setupQuestionAge => '3. Який ваш віковий діапазон?';

  @override
  String get setupAnswerAllQuestions => 'Ви ще не відповіли на всі запитання! 🥺';

  @override
  String get setupSkipHelp => 'Пропустити, я не хочу допомагати :C';

  @override
  String get professionEntrepreneur => 'Підприємець';

  @override
  String get professionSoftwareEngineer => 'Інженер-програміст';

  @override
  String get professionProductManager => 'Продакт-менеджер';

  @override
  String get professionExecutive => 'Керівник';

  @override
  String get professionSales => 'Продажі';

  @override
  String get professionStudent => 'Студент';

  @override
  String get usageAtWork => 'На роботі';

  @override
  String get usageIrlEvents => 'На заходах';

  @override
  String get usageOnline => 'Онлайн';

  @override
  String get usageSocialSettings => 'У соціальних умовах';

  @override
  String get usageEverywhere => 'Скрізь';

  @override
  String get customBackendUrlTitle => 'Користувацька URL сервера';

  @override
  String get backendUrlLabel => 'URL сервера';

  @override
  String get saveUrlButton => 'Зберегти URL';

  @override
  String get enterBackendUrlError => 'Введіть URL сервера';

  @override
  String get urlMustEndWithSlashError => 'URL повинен закінчуватися на \"/\"';

  @override
  String get invalidUrlError => 'Введіть дійсну URL';

  @override
  String get backendUrlSavedSuccess => 'URL сервера успішно збережено!';

  @override
  String get signInTitle => 'Увійти';

  @override
  String get signInButton => 'Увійти';

  @override
  String get enterEmailError => 'Будь ласка, введіть вашу електронну пошту';

  @override
  String get invalidEmailError => 'Будь ласка, введіть дійсну електронну пошту';

  @override
  String get enterPasswordError => 'Будь ласка, введіть ваш пароль';

  @override
  String get passwordMinLengthError => 'Пароль повинен містити не менше 8 символів';

  @override
  String get signInSuccess => 'Вхід успішний!';

  @override
  String get alreadyHaveAccountLogin => 'Вже маєте обліковий запис? Увійдіть';

  @override
  String get emailLabel => 'Електронна пошта';

  @override
  String get passwordLabel => 'Пароль';

  @override
  String get createAccountTitle => 'Створити обліковий запис';

  @override
  String get nameLabel => 'Ім\'я';

  @override
  String get repeatPasswordLabel => 'Повторіть пароль';

  @override
  String get signUpButton => 'Зареєструватися';

  @override
  String get enterNameError => 'Будь ласка, введіть ваше ім\'я';

  @override
  String get passwordsDoNotMatch => 'Паролі не співпадають';

  @override
  String get signUpSuccess => 'Реєстрація успішна!';

  @override
  String get loadingKnowledgeGraph => 'Завантаження графа знань…';

  @override
  String get noKnowledgeGraphYet => 'Графа знань ще немає';

  @override
  String get buildingKnowledgeGraphFromMemories => 'Побудова графа знань зі спогадів…';

  @override
  String get knowledgeGraphWillBuildAutomatically =>
      'Ваш граф знань буде побудовано автоматично, коли ви створите нові спогади.';

  @override
  String get buildGraphButton => 'Побудувати граф';

  @override
  String get checkOutMyMemoryGraph => 'Подивіться мій граф пам\'яті!';

  @override
  String get getButton => 'Отримати';

  @override
  String openingApp(String appName) {
    return 'Відкриваємо $appName…';
  }

  @override
  String get writeSomething => 'Напишіть щось';

  @override
  String get submitReply => 'Надіслати відповідь';

  @override
  String get editYourReply => 'Редагувати відповідь';

  @override
  String get replyToReview => 'Відповісти на відгук';

  @override
  String get rateAndReviewThisApp => 'Оцініть і залиште відгук про цей додаток';

  @override
  String get noChangesInReview => 'Немає змін у відгуку для оновлення.';

  @override
  String get cantRateWithoutInternet => 'Неможливо оцінити додаток без підключення до інтернету.';

  @override
  String get appAnalytics => 'Аналітика додатку';

  @override
  String get learnMoreLink => 'дізнатися більше';

  @override
  String get moneyEarned => 'Зароблено';

  @override
  String get writeYourReply => 'Напишіть вашу відповідь…';

  @override
  String get replySentSuccessfully => 'Відповідь успішно надіслано';

  @override
  String failedToSendReply(String error) {
    return 'Не вдалося надіслати відповідь: $error';
  }

  @override
  String get send => 'Надіслати';

  @override
  String starFilter(int count) {
    return '$count Зірок';
  }

  @override
  String get noReviewsFound => 'Відгуків не знайдено';

  @override
  String get editReply => 'Редагувати відповідь';

  @override
  String get reply => 'Відповісти';

  @override
  String starFilterLabel(int count) {
    return '$count зірка';
  }

  @override
  String get sharePublicLink => 'Поділитися публічним посиланням';

  @override
  String get connectedKnowledgeData => 'Підключені дані знань';

  @override
  String get enterName => 'Введіть ім\'я';

  @override
  String get goal => 'ЦІЛЬ';

  @override
  String get tapToTrackThisGoal => 'Торкніться, щоб відстежувати цю ціль';

  @override
  String get tapToSetAGoal => 'Торкніться, щоб встановити ціль';

  @override
  String get processedConversations => 'Оброблені розмови';

  @override
  String get updatedConversations => 'Оновлені розмови';

  @override
  String get newConversations => 'Нові розмови';

  @override
  String get summaryTemplate => 'Шаблон підсумку';

  @override
  String get suggestedTemplates => 'Рекомендовані шаблони';

  @override
  String get otherTemplates => 'Інші шаблони';

  @override
  String get availableTemplates => 'Доступні шаблони';

  @override
  String get getCreative => 'Будьте креативні';

  @override
  String get defaultLabel => 'За замовчуванням';

  @override
  String get lastUsedLabel => 'Останнє використання';

  @override
  String get setDefaultApp => 'Встановити додаток за замовчуванням';

  @override
  String setDefaultAppContent(String appName) {
    return 'Встановити $appName як додаток для підсумків за замовчуванням?\n\nЦей додаток буде автоматично використовуватися для всіх майбутніх підсумків розмов.';
  }

  @override
  String get setDefaultButton => 'Встановити за замовчуванням';

  @override
  String setAsDefaultSuccess(String appName) {
    return '$appName встановлено як додаток для підсумків за замовчуванням';
  }

  @override
  String get createCustomTemplate => 'Створити власний шаблон';

  @override
  String get allTemplates => 'Усі шаблони';

  @override
  String failedToInstallApp(String appName) {
    return 'Не вдалося встановити $appName. Будь ласка, спробуйте ще раз.';
  }

  @override
  String errorInstallingApp(String appName, String error) {
    return 'Помилка встановлення $appName: $error';
  }

  @override
  String tagSpeaker(int speakerId) {
    return 'Позначити спікера $speakerId';
  }

  @override
  String get personNameAlreadyExists => 'Людина з таким ім\'ям вже існує.';

  @override
  String get selectYouFromList => 'Щоб позначити себе, виберіть \"Ви\" зі списку.';

  @override
  String get enterPersonsName => 'Введіть ім\'я людини';

  @override
  String get addPerson => 'Додати людину';

  @override
  String tagOtherSegmentsFromSpeaker(int selected, int total) {
    return 'Позначити інші сегменти від цього спікера ($selected/$total)';
  }

  @override
  String get tagOtherSegments => 'Позначити інші сегменти';

  @override
  String get managePeople => 'Керувати людьми';

  @override
  String get shareViaSms => 'Поділитися через SMS';

  @override
  String get selectContactsToShareSummary => 'Виберіть контакти для надсилання підсумку розмови';

  @override
  String get searchContactsHint => 'Пошук контактів';

  @override
  String contactsSelectedCount(int count) {
    return '$count вибрано';
  }

  @override
  String get clearAllSelection => 'Очистити все';

  @override
  String get selectContactsToShare => 'Виберіть контакти для надсилання';

  @override
  String shareWithContactCount(int count) {
    return 'Надіслати $count контакту';
  }

  @override
  String shareWithContactsCount(int count) {
    return 'Надіслати $count контактам';
  }

  @override
  String get contactsPermissionRequired => 'Потрібен дозвіл на доступ до контактів';

  @override
  String get contactsPermissionRequiredForSms => 'Для надсилання через SMS потрібен дозвіл на доступ до контактів';

  @override
  String get grantContactsPermissionForSms =>
      'Будь ласка, надайте дозвіл на доступ до контактів для надсилання через SMS';

  @override
  String get noContactsWithPhoneNumbers => 'Не знайдено контактів з номерами телефонів';

  @override
  String get noContactsMatchSearch => 'Контакти за вашим запитом не знайдено';

  @override
  String get failedToLoadContacts => 'Не вдалося завантажити контакти';

  @override
  String get failedToPrepareConversationForSharing =>
      'Не вдалося підготувати розмову для надсилання. Будь ласка, спробуйте знову.';

  @override
  String get couldNotOpenSmsApp => 'Не вдалося відкрити додаток SMS. Будь ласка, спробуйте знову.';

  @override
  String heresWhatWeDiscussed(String link) {
    return 'Ось про що ми щойно говорили: $link';
  }

  @override
  String itemCopiedToClipboard(String item) {
    return '$item скопійовано в буфер обміну';
  }

  @override
  String connectingToDeviceName(String deviceName) {
    return 'Підключення до $deviceName';
  }

  @override
  String connectToDeviceName(String deviceName) {
    return 'Підключитися до $deviceName';
  }

  @override
  String get recordingDetails => 'Деталі запису';

  @override
  String get storageLocationSdCard => 'SD-карта';

  @override
  String get storageLocationLimitlessPendant => 'Limitless Pendant';

  @override
  String get storageLocationPhone => 'Телефон';

  @override
  String get storageLocationPhoneMemory => 'Телефон (Пам\'ять)';

  @override
  String storedOnDevice(String deviceName) {
    return 'Збережено на $deviceName';
  }

  @override
  String get transferring => 'Передача…';

  @override
  String get transferRequired => 'Потрібна передача';

  @override
  String get downloadingAudioFromSdCard => 'Завантаження аудіо з SD-карти вашого пристрою';

  @override
  String get transferRequiredDescription =>
      'Цей запис зберігається на SD-карті вашого пристрою. Передайте його на телефон, щоб відтворити або поділитися.';

  @override
  String get cancelTransfer => 'Скасувати передачу';

  @override
  String get transferToPhone => 'Передати на телефон';

  @override
  String get privateAndSecureOnDevice => 'Зберігається на цьому телефоні';

  @override
  String get recordingInfo => 'Інформація про запис';

  @override
  String get transferInProgress => 'Передача в процесі…';

  @override
  String get shareRecording => 'Поділитися записом';

  @override
  String get deleteRecordingConfirmation => 'Цю дію неможливо скасувати.';

  @override
  String get recordingIdLabel => 'ID запису';

  @override
  String get dateTimeLabel => 'Дата та час';

  @override
  String get durationLabel => 'Тривалість';

  @override
  String get audioFormatLabel => 'Формат аудіо';

  @override
  String get storageLocationLabel => 'Місце зберігання';

  @override
  String get estimatedSizeLabel => 'Орієнтовний розмір';

  @override
  String get deviceModelLabel => 'Модель пристрою';

  @override
  String get deviceIdLabel => 'ID пристрою';

  @override
  String get statusLabel => 'Статус';

  @override
  String get statusProcessed => 'Оброблено';

  @override
  String get statusUnprocessed => 'Не оброблено';

  @override
  String get transferCompleteMessage => 'Передача завершена! Тепер ви можете відтворити цей запис.';

  @override
  String transferFailedMessage(String error) {
    return 'Помилка передачі: $error';
  }

  @override
  String get transferCancelled => 'Передачу скасовано';

  @override
  String get bluetoothSyncEnabled => 'Синхронізацію Bluetooth увімкнено';

  @override
  String get bluetooth => 'Bluetooth';

  @override
  String get bleSpeed => '~30 КБ/с через BLE';

  @override
  String get bluetoothMethodDescription =>
      'Використовує стандартне підключення Bluetooth Low Energy. Повільніше, але не впливає на WiFi-з\'єднання.';

  @override
  String get selected => 'Вибрано';

  @override
  String get selectOption => 'Вибрати';

  @override
  String get lowBatteryAlertTitle => 'Попередження про низький заряд батареї';

  @override
  String lowBatteryAlertBody(int level) {
    return 'Заряд батареї $level%. Час зарядити! 🔋';
  }

  @override
  String get batteryFullyChargedTitle => 'Omi повністю заряджений';

  @override
  String get batteryFullyChargedBody => 'Ваш пристрій Omi повністю заряджений. Можна відключити від зарядки!';

  @override
  String get deviceDisconnectedNotificationTitle => 'Ваш пристрій Omi відключено';

  @override
  String get deviceDisconnectedNotificationBody => 'Будь ласка, підключіться знову, щоб продовжити використання Omi.';

  @override
  String get firmwareUpdateAvailable => 'Доступне оновлення прошивки';

  @override
  String firmwareUpdateAvailableDescription(String version) {
    return 'Для вашого пристрою Omi доступне нове оновлення прошивки ($version). Бажаєте оновити зараз?';
  }

  @override
  String get later => 'Пізніше';

  @override
  String get appDeletedSuccessfully => 'Додаток успішно видалено';

  @override
  String get appDeleteFailed => 'Не вдалося видалити додаток. Спробуйте пізніше.';

  @override
  String get appVisibilityChangedSuccessfully =>
      'Видимість додатка успішно змінено. Зміни можуть відобразитися через кілька хвилин.';

  @override
  String get errorActivatingAppIntegration =>
      'Помилка при активації додатка. Якщо це інтеграційний додаток, переконайтеся, що налаштування завершено.';

  @override
  String get errorUpdatingAppStatus => 'Виникла помилка під час оновлення статусу додатка.';

  @override
  String get calculatingETA => 'Розрахунок…';

  @override
  String aboutMinutesRemaining(int minutes) {
    return 'Залишилось близько $minutes хвилин';
  }

  @override
  String get aboutAMinuteRemaining => 'Залишилось близько хвилини';

  @override
  String get almostDone => 'Майже готово…';

  @override
  String get omiSays => 'Omi каже';

  @override
  String get analyzingYourData => 'Аналіз ваших даних…';

  @override
  String migratingToProtection(String level) {
    return 'Міграція до захисту $level…';
  }

  @override
  String get noDataToMigrateFinalizing => 'Немає даних для міграції. Завершення…';

  @override
  String migratingItemsProgress(String itemType, int percentage) {
    return 'Міграція $itemType… $percentage%';
  }

  @override
  String get allObjectsMigratedFinalizing => 'Усі об\'єкти мігровано. Завершення…';

  @override
  String get migrationErrorOccurred => 'Під час міграції сталася помилка. Спробуйте ще раз.';

  @override
  String get migrationComplete => 'Міграцію завершено!';

  @override
  String dataProtectedWithSettings(String level) {
    return 'Ваші дані тепер захищені новими налаштуваннями $level.';
  }

  @override
  String get chatsLowercase => 'чати';

  @override
  String get dataLowercase => 'дані';

  @override
  String get fallNotificationTitle => 'Ой';

  @override
  String get fallNotificationBody => 'Ви впали?';

  @override
  String get importantConversationTitle => 'Важлива розмова';

  @override
  String get importantConversationBody => 'Ви щойно провели важливу розмову. Торкніться, щоб поділитися резюме.';

  @override
  String get templateName => 'Назва шаблону';

  @override
  String get templateNameHint => 'напр. Екстрактор завдань зустрічі';

  @override
  String get nameMustBeAtLeast3Characters => 'Назва повинна містити щонайменше 3 символи';

  @override
  String get conversationPromptHint => 'напр., Витягніть завдання, прийняті рішення та ключові висновки з розмови.';

  @override
  String get pleaseEnterAppPrompt => 'Будь ласка, введіть підказку для програми';

  @override
  String get promptMustBeAtLeast10Characters => 'Підказка повинна містити щонайменше 10 символів';

  @override
  String get anyoneCanDiscoverTemplate => 'Будь-хто може знайти ваш шаблон';

  @override
  String get onlyYouCanUseTemplate => 'Тільки ви можете використовувати цей шаблон';

  @override
  String get generatingDescription => 'Створення опису…';

  @override
  String get creatingAppIcon => 'Створення значка програми…';

  @override
  String get installingApp => 'Встановлення програми…';

  @override
  String get appCreatedAndInstalled => 'Програму створено та встановлено!';

  @override
  String get appCreatedSuccessfully => 'Програму успішно створено!';

  @override
  String get failedToCreateApp => 'Не вдалося створити програму. Спробуйте ще раз.';

  @override
  String get addAppSelectCoreCapability => 'Виберіть ще одну основну можливість для вашого додатку';

  @override
  String get addAppSelectPaymentPlan => 'Виберіть план оплати та введіть ціну для вашого додатку';

  @override
  String get addAppSelectCapability => 'Виберіть принаймні одну можливість для вашого додатку';

  @override
  String get addAppSelectLogo => 'Виберіть логотип для вашого додатку';

  @override
  String get addAppEnterChatPrompt => 'Введіть підказку чату для вашого додатку';

  @override
  String get addAppEnterConversationPrompt => 'Введіть підказку розмови для вашого додатку';

  @override
  String get addAppSelectTriggerEvent => 'Виберіть подію-тригер для вашого додатку';

  @override
  String get addAppEnterWebhookUrl => 'Введіть URL вебхука для вашого додатку';

  @override
  String get addAppSelectCategory => 'Виберіть категорію для вашого додатку';

  @override
  String get addAppFillRequiredFields => 'Заповніть правильно всі обов\'язкові поля';

  @override
  String get addAppUpdatedSuccess => 'Додаток успішно оновлено 🚀';

  @override
  String get addAppUpdateFailed => 'Не вдалося оновити. Спробуйте пізніше';

  @override
  String get addAppSubmittedSuccess => 'Додаток успішно надіслано 🚀';

  @override
  String addAppErrorOpeningFilePicker(String message) {
    return 'Помилка відкриття вибору файлів: $message';
  }

  @override
  String addAppErrorSelectingImage(String error) {
    return 'Помилка вибору зображення: $error';
  }

  @override
  String get addAppPhotosPermissionDenied => 'Доступ до фото заборонено. Дозвольте доступ до фотографій';

  @override
  String get addAppErrorSelectingImageRetry => 'Помилка вибору зображення. Спробуйте знову.';

  @override
  String addAppErrorSelectingThumbnail(String error) {
    return 'Помилка вибору мініатюри: $error';
  }

  @override
  String get addAppErrorSelectingThumbnailRetry => 'Помилка вибору мініатюри. Спробуйте знову.';

  @override
  String get addAppCapabilityConflictWithPersona => 'Інші можливості не можна вибрати разом з Персоною';

  @override
  String get addAppPersonaConflictWithCapabilities => 'Персону не можна вибрати разом з іншими можливостями';

  @override
  String get paymentFailedToFetchCountries => 'Не вдалося отримати підтримувані країни. Спробуйте пізніше.';

  @override
  String get paymentFailedToSetDefault => 'Не вдалося встановити спосіб оплати за замовчуванням. Спробуйте пізніше.';

  @override
  String get paymentFailedToSavePaypal => 'Не вдалося зберегти дані PayPal. Спробуйте пізніше.';

  @override
  String get paypalEmailHint => 'nik@example.com';

  @override
  String get paypalMeLinkHint => 'paypal.me/nik';

  @override
  String get paymentMethodStripe => 'Stripe';

  @override
  String get paymentMethodPayPal => 'PayPal';

  @override
  String get paymentStatusActive => 'Активний';

  @override
  String get paymentStatusConnected => 'Підключено';

  @override
  String get paymentStatusNotConnected => 'Не підключено';

  @override
  String get paymentAppCost => 'Вартість додатку';

  @override
  String get paymentEnterValidAmount => 'Введіть дійсну суму';

  @override
  String get paymentEnterAmountGreaterThanZero => 'Введіть суму більше 0';

  @override
  String get paymentPlan => 'План оплати';

  @override
  String get paymentNoneSelected => 'Не вибрано';

  @override
  String get aiGenPleaseEnterDescription => 'Будь ласка, введіть опис вашого додатку';

  @override
  String get aiGenCreatingAppIcon => 'Створення іконки додатку…';

  @override
  String aiGenErrorOccurredWithDetails(String message) {
    return 'Сталася помилка: $message';
  }

  @override
  String get aiGenAppCreatedSuccessfully => 'Додаток успішно створено!';

  @override
  String get aiGenFailedToCreateApp => 'Не вдалося створити додаток';

  @override
  String get aiGenErrorWhileCreatingApp => 'Під час створення додатку сталася помилка';

  @override
  String get aiGenFailedToGenerateApp => 'Не вдалося згенерувати додаток. Будь ласка, спробуйте ще раз.';

  @override
  String get aiGenFailedToRegenerateIcon => 'Не вдалося повторно згенерувати іконку';

  @override
  String get aiGenPleaseGenerateAppFirst => 'Будь ласка, спочатку згенеруйте додаток';

  @override
  String get nextButton => 'Далі';

  @override
  String get connectOmiDevice => 'Підключити пристрій Omi';

  @override
  String planSwitchingDescriptionWithTitle(String title) {
    return 'Ви переключаєте свій Безлімітний план на $title.';
  }

  @override
  String get planUpgradeScheduledMessage =>
      'Оновлення заплановано! Ваш місячний план продовжується до кінця платіжного періоду, потім автоматично переключиться на річний.';

  @override
  String get couldNotSchedulePlanChange => 'Не вдалося запланувати зміну плану. Спробуйте ще раз.';

  @override
  String get subscriptionReactivatedDefault =>
      'Вашу підписку відновлено! Оплата зараз не стягується - вам буде виставлено рахунок наприкінці поточного періоду.';

  @override
  String get subscriptionSuccessfulCharged =>
      'Підписку успішно оформлено! З вас стягнуто оплату за новий платіжний період.';

  @override
  String get couldNotProcessSubscription => 'Не вдалося обробити підписку. Спробуйте ще раз.';

  @override
  String get couldNotLaunchUpgradePage => 'Не вдалося відкрити сторінку оновлення. Спробуйте ще раз.';

  @override
  String get transcriptionJsonPlaceholder => 'Вставте вашу JSON конфігурацію тут…';

  @override
  String get transcriptionSourceOmi => 'Omi';

  @override
  String get pricePlaceholder => '0.00';

  @override
  String importErrorOpeningFilePicker(String message) {
    return 'Помилка при відкритті вибору файлів: $message';
  }

  @override
  String importErrorGeneric(String error) {
    return 'Помилка: $error';
  }

  @override
  String get mergeConversationsSuccessTitle => 'Розмови успішно об\'єднані';

  @override
  String mergeConversationsSuccessBody(int count) {
    return '$count розмов успішно об\'єднано';
  }

  @override
  String get actionItemReminderTitle => 'Нагадування Omi';

  @override
  String deviceDisconnectedTitle(String deviceName) {
    return '$deviceName відключено';
  }

  @override
  String deviceDisconnectedBody(String deviceName) {
    return 'Будь ласка, підключіться знову, щоб продовжити використання вашого $deviceName.';
  }

  @override
  String get onboardingSignIn => 'Увійти';

  @override
  String get onboardingYourName => 'Ваше ім\'я';

  @override
  String get onboardingLanguage => 'Мова';

  @override
  String get onboardingPermissions => 'Дозволи';

  @override
  String get onboardingComplete => 'Завершено';

  @override
  String get onboardingWelcomeToOmi => 'Ласкаво просимо до Omi';

  @override
  String get onboardingTellUsAboutYourself => 'Розкажіть про себе';

  @override
  String get onboardingYoureAllSet => 'Все готово';

  @override
  String get searchTranscriptOrSummary => 'Пошук у транскрипції або резюме';

  @override
  String get appNotAvailable => 'Ой! Схоже, що застосунок, який ви шукаєте, недоступний.';

  @override
  String get failedToConnectTodoist => 'Не вдалося підключитися до Todoist';

  @override
  String get failedToConnectAsana => 'Не вдалося підключитися до Asana';

  @override
  String get failedToConnectGoogleTasks => 'Не вдалося підключитися до Google Tasks';

  @override
  String get failedToConnectClickUp => 'Не вдалося підключитися до ClickUp';

  @override
  String failedToConnectServiceWithError(String serviceName, String error) {
    return 'Не вдалося підключитися до $serviceName: $error';
  }

  @override
  String get successfullyConnectedTodoist => 'Успішно підключено до Todoist!';

  @override
  String get failedToConnectTodoistRetry => 'Не вдалося підключитися до Todoist. Будь ласка, спробуйте ще раз.';

  @override
  String get successfullyConnectedAsana => 'Успішно підключено до Asana!';

  @override
  String get failedToConnectAsanaRetry => 'Не вдалося підключитися до Asana. Будь ласка, спробуйте ще раз.';

  @override
  String get successfullyConnectedGoogleTasks => 'Успішно підключено до Google Tasks!';

  @override
  String get failedToConnectGoogleTasksRetry =>
      'Не вдалося підключитися до Google Tasks. Будь ласка, спробуйте ще раз.';

  @override
  String get successfullyConnectedClickUp => 'Успішно підключено до ClickUp!';

  @override
  String get failedToConnectClickUpRetry => 'Не вдалося підключитися до ClickUp. Будь ласка, спробуйте ще раз.';

  @override
  String get successfullyConnectedNotion => 'Успішно підключено до Notion!';

  @override
  String get failedToRefreshNotionStatus => 'Не вдалося оновити статус підключення Notion.';

  @override
  String get successfullyConnectedGoogle => 'Успішно підключено до Google!';

  @override
  String get failedToRefreshGoogleStatus => 'Не вдалося оновити статус підключення Google.';

  @override
  String get successfullyConnectedWhoop => 'Успішно підключено до Whoop!';

  @override
  String get failedToRefreshWhoopStatus => 'Не вдалося оновити статус підключення Whoop.';

  @override
  String get successfullyConnectedGitHub => 'Успішно підключено до GitHub!';

  @override
  String get failedToRefreshGitHubStatus => 'Не вдалося оновити статус підключення GitHub.';

  @override
  String get authFailedToSignInWithGoogle => 'Не вдалося увійти через Google, спробуйте ще раз.';

  @override
  String get authenticationFailed => 'Помилка автентифікації. Будь ласка, спробуйте ще раз.';

  @override
  String get authFailedToSignInWithApple => 'Не вдалося увійти через Apple, спробуйте ще раз.';

  @override
  String get authAppleSignInFailedUseGoogle =>
      'Не вдалося увійти через Apple. Спробуйте ще раз або продовжте з Google.';

  @override
  String get authFailedToRetrieveToken => 'Не вдалося отримати токен Firebase, спробуйте ще раз.';

  @override
  String get authUnexpectedErrorFirebase => 'Неочікувана помилка під час входу, помилка Firebase, спробуйте ще раз.';

  @override
  String get authUnexpectedError => 'Неочікувана помилка під час входу, спробуйте ще раз';

  @override
  String get accountSignInMethods => 'Способи входу';

  @override
  String get accountAddSignInMethod => 'Додати спосіб входу';

  @override
  String get accountAddSignInMethodDetails =>
      'Додайте спосіб входу до цього облікового запису Omi. Ваш тариф, записи й інтеграції залишаться в цьому обліковому записі.';

  @override
  String get accountSignInConflictTitle => 'Цей спосіб входу прив’язано до іншого облікового запису';

  @override
  String get accountSignInConflictDetails =>
      'Ви досі в цьому обліковому записі. У кожному обліковому записі Omi залишаються його тариф, записи й інтеграції.';

  @override
  String get accountSignInMethodAdded => 'Спосіб входу додано';

  @override
  String get authFailedToLinkGoogle => 'Не вдалося зв\'язати з Google, спробуйте ще раз.';

  @override
  String get authFailedToLinkApple => 'Не вдалося зв\'язати з Apple, спробуйте ще раз.';

  @override
  String get onboardingBluetoothRequired => 'Для підключення до пристрою потрібен дозвіл Bluetooth.';

  @override
  String get onboardingBluetoothDeniedSystemPrefs =>
      'Дозвіл Bluetooth відхилено. Надайте дозвіл у Системних налаштуваннях.';

  @override
  String onboardingBluetoothStatusCheckPrefs(String status) {
    return 'Статус дозволу Bluetooth: $status. Перевірте Системні налаштування.';
  }

  @override
  String onboardingFailedCheckBluetooth(String error) {
    return 'Не вдалося перевірити дозвіл Bluetooth: $error';
  }

  @override
  String get onboardingNotificationDeniedSystemPrefs =>
      'Дозвіл на сповіщення відхилено. Надайте дозвіл у Системних налаштуваннях.';

  @override
  String get onboardingNotificationDeniedNotifications =>
      'Дозвіл на сповіщення відхилено. Надайте дозвіл у Системні налаштування > Сповіщення.';

  @override
  String onboardingNotificationStatusCheckPrefs(String status) {
    return 'Статус дозволу на сповіщення: $status. Перевірте Системні налаштування.';
  }

  @override
  String onboardingFailedCheckNotification(String error) {
    return 'Не вдалося перевірити дозвіл на сповіщення: $error';
  }

  @override
  String get onboardingLocationGrantInSettings =>
      'Надайте дозвіл на місцезнаходження в Налаштування > Конфіденційність і безпека > Служби геолокації';

  @override
  String get onboardingMicrophoneRequired => 'Для запису потрібен дозвіл мікрофона.';

  @override
  String get onboardingMicrophoneDenied =>
      'Дозвіл мікрофона відхилено. Надайте дозвіл у Системні налаштування > Конфіденційність і безпека > Мікрофон.';

  @override
  String onboardingMicrophoneStatusCheckPrefs(String status) {
    return 'Статус дозволу мікрофона: $status. Перевірте Системні налаштування.';
  }

  @override
  String onboardingFailedCheckMicrophone(String error) {
    return 'Не вдалося перевірити дозвіл мікрофона: $error';
  }

  @override
  String get onboardingScreenCaptureRequired => 'Для запису системного звуку потрібен дозвіл на захоплення екрана.';

  @override
  String get onboardingScreenCaptureDenied =>
      'Дозвіл на захоплення екрана відхилено. Надайте дозвіл у Системні налаштування > Конфіденційність і безпека > Запис екрана.';

  @override
  String onboardingScreenCaptureStatusCheckPrefs(String status) {
    return 'Статус дозволу на захоплення екрана: $status. Перевірте Системні налаштування.';
  }

  @override
  String onboardingFailedCheckScreenCapture(String error) {
    return 'Не вдалося перевірити дозвіл на захоплення екрана: $error';
  }

  @override
  String get onboardingAccessibilityRequired => 'Для виявлення зустрічей у браузері потрібен дозвіл на доступність.';

  @override
  String onboardingAccessibilityStatusCheckPrefs(String status) {
    return 'Статус дозволу на доступність: $status. Перевірте Системні налаштування.';
  }

  @override
  String onboardingFailedCheckAccessibility(String error) {
    return 'Не вдалося перевірити дозвіл на доступність: $error';
  }

  @override
  String get msgCameraNotAvailable => 'Зйомка камерою недоступна на цій платформі';

  @override
  String get msgCameraPermissionDenied => 'Дозвіл на камеру відхилено. Будь ласка, дозвольте доступ до камери';

  @override
  String msgCameraAccessError(String error) {
    return 'Помилка доступу до камери: $error';
  }

  @override
  String get msgPhotoError => 'Помилка під час фотографування. Будь ласка, спробуйте ще раз.';

  @override
  String get msgMaxImagesLimit => 'Ви можете вибрати лише до 4 зображень';

  @override
  String msgFilePickerError(String error) {
    return 'Помилка відкриття вибору файлів: $error';
  }

  @override
  String msgSelectImagesError(String error) {
    return 'Помилка вибору зображень: $error';
  }

  @override
  String get msgPhotosPermissionDenied =>
      'Дозвіл на фото відхилено. Будь ласка, дозвольте доступ до фото для вибору зображень';

  @override
  String get msgSelectImagesGenericError => 'Помилка вибору зображень. Будь ласка, спробуйте ще раз.';

  @override
  String get msgMaxFilesLimit => 'Ви можете вибрати лише до 4 файлів';

  @override
  String msgSelectFilesError(String error) {
    return 'Помилка вибору файлів: $error';
  }

  @override
  String get msgSelectFilesGenericError => 'Помилка вибору файлів. Будь ласка, спробуйте ще раз.';

  @override
  String get msgUploadFileFailed => 'Не вдалося завантажити файл, спробуйте пізніше';

  @override
  String get msgReadingMemories => 'Читаємо ваші спогади…';

  @override
  String get msgLearningMemories => 'Вчимося з ваших спогадів…';

  @override
  String get msgUploadAttachedFileFailed => 'Не вдалося завантажити прикріплений файл.';

  @override
  String captureRecordingError(String error) {
    return 'Під час запису сталася помилка: $error';
  }

  @override
  String captureRecordingStoppedDisplayIssue(String reason) {
    return 'Запис зупинено: $reason. Можливо, вам потрібно буде повторно підключити зовнішні дисплеї або перезапустити запис.';
  }

  @override
  String get captureMicrophonePermissionRequired => 'Потрібен дозвіл на мікрофон';

  @override
  String get captureMicrophonePermissionInSystemPreferences => 'Надайте дозвіл на мікрофон у Системних налаштуваннях';

  @override
  String get captureScreenRecordingPermissionRequired => 'Потрібен дозвіл на запис екрану';

  @override
  String get captureDisplayDetectionFailed => 'Виявлення дисплея не вдалося. Запис зупинено.';

  @override
  String get devModeInvalidAudioBytesWebhookUrl => 'Недійсний URL вебхука аудіо-байтів';

  @override
  String get devModeInvalidRealtimeTranscriptWebhookUrl => 'Недійсний URL вебхука транскрипції в реальному часі';

  @override
  String get devModeInvalidConversationCreatedWebhookUrl => 'Недійсний URL вебхука створеної бесіди';

  @override
  String get devModeInvalidDaySummaryWebhookUrl => 'Недійсний URL вебхука денного звіту';

  @override
  String get devModeSettingsSaved => 'Налаштування збережено!';

  @override
  String get voiceFailedToTranscribe => 'Не вдалося транскрибувати аудіо';

  @override
  String get pdfTranscriptExport => 'Експорт транскрипції';

  @override
  String get pdfConversationExport => 'Експорт бесіди';

  @override
  String pdfTitleLabel(String title) {
    return 'Заголовок: $title';
  }

  @override
  String get conversationNewIndicator => 'Нове';

  @override
  String conversationPhotosCount(int count) {
    return '$count фото';
  }

  @override
  String get mergingStatus => 'Об\'єднання…';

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
    return '$count хв';
  }

  @override
  String timeMinsPlural(int count) {
    return '$count хв';
  }

  @override
  String timeMinsAndSecs(int mins, int secs) {
    return '$mins хв $secs сек';
  }

  @override
  String timeHourSingular(int count) {
    return '$count година';
  }

  @override
  String timeHoursPlural(int count) {
    return '$count годин';
  }

  @override
  String timeHoursAndMins(int hours, int mins) {
    return '$hours годин $mins хв';
  }

  @override
  String timeDaySingular(int count) {
    return '$count день';
  }

  @override
  String timeDaysPlural(int count) {
    return '$count днів';
  }

  @override
  String timeDaysAndHours(int days, int hours) {
    return '$days днів $hours годин';
  }

  @override
  String timeCompactSecs(int count) {
    return '$countс';
  }

  @override
  String timeCompactMins(int count) {
    return '$countхв';
  }

  @override
  String timeCompactMinsAndSecs(int mins, int secs) {
    return '$minsхв $secsс';
  }

  @override
  String timeCompactHours(int count) {
    return '$countг';
  }

  @override
  String timeCompactHoursAndMins(int hours, int mins) {
    return '$hoursг $minsхв';
  }

  @override
  String get moveToFolder => 'Перемістити до папки';

  @override
  String get noFoldersAvailable => 'Немає доступних папок';

  @override
  String get newFolder => 'Нова папка';

  @override
  String get color => 'Колір';

  @override
  String get waitingForDevice => 'Очікування пристрою…';

  @override
  String get saySomething => 'Скажіть щось…';

  @override
  String get initialisingSystemAudio => 'Ініціалізація системного аудіо';

  @override
  String get stopRecording => 'Зупинити запис';

  @override
  String get continueRecording => 'Продовжити запис';

  @override
  String get initialisingRecorder => 'Ініціалізація диктофона';

  @override
  String get pauseRecording => 'Призупинити запис';

  @override
  String get resumeRecording => 'Відновити запис';

  @override
  String get noDailyRecapsYet => 'Podsumowania dzienne jeszcze niedostępne';

  @override
  String get dailyRecapsDescription => 'Twoje podsumowania dzienne pojawią się tutaj po wygenerowaniu';

  @override
  String largeTimeGapDetected(String gap) {
    return 'Виявлено великий часовий розрив ($gap)';
  }

  @override
  String largeTimeGapsDetected(String gaps) {
    return 'Виявлено великі часові розриви ($gaps)';
  }

  @override
  String get appleHealthNotAvailable => 'Apple Health недоступний на цьому пристрої';

  @override
  String get downloadAudio => 'Завантажити аудіо';

  @override
  String get audioDownloadSuccess => 'Аудіо успішно завантажено';

  @override
  String get audioDownloadFailed => 'Не вдалося завантажити аудіо';

  @override
  String get downloadingAudio => 'Завантаження аудіо…';

  @override
  String get shareAudio => 'Поділитися аудіо';

  @override
  String get preparingAudio => 'Підготовка аудіо';

  @override
  String get gettingAudioFiles => 'Отримання аудіофайлів…';

  @override
  String get downloadingAudioProgress => 'Завантаження аудіо';

  @override
  String get processingAudio => 'Обробка аудіо';

  @override
  String get combiningAudioFiles => 'Об\'єднання аудіофайлів…';

  @override
  String get audioReady => 'Аудіо готове';

  @override
  String get openingShareSheet => 'Відкриття аркушу спільного доступу…';

  @override
  String get audioShareFailed => 'Не вдалося поділитися';

  @override
  String get dailyRecaps => 'Щоденні підсумки';

  @override
  String get removeFilter => 'Видалити фільтр';

  @override
  String get categoryConversationAnalysis => 'Аналіз розмов';

  @override
  String get categoryHealth => 'Здоров\'я';

  @override
  String get categoryEducation => 'Освіта';

  @override
  String get categoryCommunication => 'Комунікація';

  @override
  String get categoryEmotionalSupport => 'Емоційна підтримка';

  @override
  String get categoryProductivity => 'Продуктивність';

  @override
  String get categoryEntertainment => 'Розваги';

  @override
  String get categoryFinancial => 'Фінанси';

  @override
  String get categoryTravel => 'Подорожі';

  @override
  String get categorySafety => 'Безпека';

  @override
  String get categoryShopping => 'Покупки';

  @override
  String get categorySocial => 'Соціальне';

  @override
  String get categoryNews => 'Новини';

  @override
  String get categoryUtilities => 'Інструменти';

  @override
  String get categoryOther => 'Інше';

  @override
  String get capabilityChat => 'Чат';

  @override
  String get capabilityConversations => 'Розмови';

  @override
  String get capabilityExternalIntegration => 'Зовнішня інтеграція';

  @override
  String get capabilityNotification => 'Сповіщення';

  @override
  String get triggerAudioBytes => 'Аудіо байти';

  @override
  String get triggerConversationCreation => 'Створення розмови';

  @override
  String get triggerTranscriptProcessed => 'Транскрипт оброблено';

  @override
  String get actionCreateConversations => 'Створити розмови';

  @override
  String get actionCreateMemories => 'Створити спогади';

  @override
  String get actionReadConversations => 'Читати розмови';

  @override
  String get actionReadMemories => 'Читати спогади';

  @override
  String get actionReadTasks => 'Читати завдання';

  @override
  String get scopeUserName => 'Ім\'я користувача';

  @override
  String get scopeUserFacts => 'Дані користувача';

  @override
  String get scopeUserConversations => 'Розмови користувача';

  @override
  String get scopeUserChat => 'Чат користувача';

  @override
  String get capabilitySummary => 'Підсумок';

  @override
  String get capabilityFeatured => 'Рекомендовані';

  @override
  String get capabilityTasks => 'Завдання';

  @override
  String get capabilityIntegrations => 'Інтеграції';

  @override
  String get categoryProductivityLifestyle => 'Продуктивність та спосіб життя';

  @override
  String get categorySocialEntertainment => 'Соціальне та розваги';

  @override
  String get categoryProductivityTools => 'Інструменти продуктивності';

  @override
  String get categoryPersonalWellness => 'Особисте благополуччя';

  @override
  String get rating => 'Рейтинг';

  @override
  String get categories => 'Категорії';

  @override
  String get sortBy => 'Сортування';

  @override
  String get highestRating => 'Найвищий рейтинг';

  @override
  String get lowestRating => 'Найнижчий рейтинг';

  @override
  String get resetFilters => 'Скинути фільтри';

  @override
  String get applyFilters => 'Застосувати фільтри';

  @override
  String get mostInstalls => 'Найбільше встановлень';

  @override
  String get couldNotOpenUrl => 'Не вдалося відкрити URL. Будь ласка, спробуйте ще раз.';

  @override
  String get newTask => 'Нове завдання';

  @override
  String get viewAll => 'Переглянути все';

  @override
  String get expand => 'Розгорнути';

  @override
  String get addTask => 'Додати завдання';

  @override
  String get addMcpServer => 'Додати сервер MCP';

  @override
  String get connectExternalAiTools => 'Підключити зовнішні інструменти ШІ';

  @override
  String get mcpServerUrl => 'MCP Server URL';

  @override
  String mcpServerConnected(int count) {
    return 'Успішно підключено інструментів: $count';
  }

  @override
  String get mcpSignInNeeded => 'Для цього підключення потрібно увійти знову.';

  @override
  String get mcpConnectionFailed => 'Не вдалося підключитися до сервера MCP';

  @override
  String get authorizingMcpServer => 'Авторизація…';

  @override
  String get whereDidYouHearAboutOmi => 'Як ви про нас дізналися?';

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
  String get friendWordOfMouth => 'Друг';

  @override
  String get otherSource => 'Інше';

  @override
  String get pleaseSpecify => 'Будь ласка, уточніть';

  @override
  String get event => 'Подія';

  @override
  String get coworker => 'Колега';

  @override
  String get linkedIn => 'LinkedIn';

  @override
  String get appStore => 'App Store';

  @override
  String get googleSearch => 'Google Search';

  @override
  String get audioPlaybackUnavailable => 'Аудіофайл недоступний для відтворення';

  @override
  String get audioPlaybackFailed => 'Неможливо відтворити аудіо. Файл може бути пошкоджений або відсутній.';

  @override
  String get connectionGuide => 'Посібник з підключення';

  @override
  String get iveDoneThis => 'Я це зробив';

  @override
  String get pairNewDevice => 'Сполучити новий пристрій';

  @override
  String get dontSeeYourDevice => 'Не бачите свій пристрій?';

  @override
  String get reportAnIssue => 'Повідомити про проблему';

  @override
  String get pairingTitleOmi => 'Увімкніть Omi';

  @override
  String get pairingDescOmi =>
      'Натисніть кнопку й утримуйте, доки Omi не завібрує. Червоний індикатор означає, що пристрій увімкнений і готовий до сполучення.';

  @override
  String get pairingTitleOmiDevkit => 'Переведіть Omi DevKit в режим сполучення';

  @override
  String get pairingDescOmiDevkit =>
      'Натисніть кнопку один раз для ввімкнення. Світлодіод блиматиме фіолетовим у режимі сполучення.';

  @override
  String get pairingTitleOmiGlass => 'Увімкніть Omi Glass';

  @override
  String get pairingDescOmiGlass => 'Натисніть і утримуйте бічну кнопку 3 секунди для ввімкнення.';

  @override
  String get pairingTitlePlaudNote => 'Переведіть Plaud Note в режим сполучення';

  @override
  String get pairingDescPlaudNote =>
      'Натисніть і утримуйте бічну кнопку протягом 2 секунд. Червоний світлодіод блиматиме, коли пристрій буде готовий до сполучення.';

  @override
  String get pairingTitleBee => 'Переведіть Bee в режим сполучення';

  @override
  String get pairingDescBee => 'Натисніть кнопку 5 разів поспіль. Індикатор почне блимати синім і зеленим.';

  @override
  String get pairingTitleLimitless => 'Переведіть Limitless в режим сполучення';

  @override
  String get pairingDescLimitless =>
      'Коли горить будь-який індикатор, натисніть один раз, потім натисніть і утримуйте, доки пристрій не покаже рожеве світло, потім відпустіть.';

  @override
  String get pairingTitleFriendPendant => 'Переведіть Friend Pendant в режим сполучення';

  @override
  String get pairingDescFriendPendant =>
      'Натисніть кнопку на кулоні, щоб увімкнути його. Він автоматично перейде в режим сполучення.';

  @override
  String get pairingTitleFieldy => 'Переведіть Fieldy в режим сполучення';

  @override
  String get pairingDescFieldy => 'Натисніть і утримуйте пристрій, доки не з\'явиться індикатор, щоб увімкнути його.';

  @override
  String get pairingTitleAppleWatch => 'Під\'єднайте Apple Watch';

  @override
  String get pairingDescAppleWatch =>
      'Встановіть і відкрийте додаток Omi на Apple Watch, потім натисніть Під\'єднати в додатку.';

  @override
  String get pairingTitleNeoOne => 'Переведіть Neo One в режим сполучення';

  @override
  String get pairingDescNeoOne =>
      'Натисніть і утримуйте кнопку живлення, доки не заблимає світлодіод. Пристрій стане видимим.';

  @override
  String get downloadingFromDevice => 'Завантаження з пристрою';

  @override
  String get reconnectingToInternet => 'Повторне підключення до інтернету…';

  @override
  String uploadingToCloud(int current, int total) {
    return 'Завантаження $current з $total';
  }

  @override
  String get processingOnServer => 'Обробка на сервері…';

  @override
  String processingOnServerProgress(int current, int total) {
    return 'Обробка… $current/$total сегментів';
  }

  @override
  String get processedStatus => 'Оброблено';

  @override
  String get corruptedStatus => 'Пошкоджено';

  @override
  String nPending(int count) {
    return '$count очікують';
  }

  @override
  String nProcessed(int count) {
    return '$count оброблено';
  }

  @override
  String get synced => 'Синхронізовано';

  @override
  String get noPendingRecordings => 'Немає очікуючих записів';

  @override
  String get noProcessedRecordings => 'Ще немає оброблених записів';

  @override
  String get pending => 'Очікування';

  @override
  String whatsNewInVersion(String version) {
    return 'Що нового у $version';
  }

  @override
  String get addToYourTaskList => 'Додати до списку завдань?';

  @override
  String get failedToCreateShareLink => 'Не вдалося створити посилання для поширення';

  @override
  String get deleteGoal => 'Видалити ціль';

  @override
  String get deviceUpToDate => 'Ваш пристрій оновлений';

  @override
  String get wifiConfiguration => 'Налаштування WiFi';

  @override
  String get wifiConfigurationSubtitle => 'Введіть дані WiFi, щоб пристрій міг завантажити прошивку.';

  @override
  String get networkNameSsid => 'Назва мережі (SSID)';

  @override
  String get enterWifiNetworkName => 'Введіть назву мережі WiFi';

  @override
  String get enterWifiPassword => 'Введіть пароль WiFi';

  @override
  String get appIconLabel => 'App Icon';

  @override
  String get onboardingWhatIKnowAboutYouTitle => 'Ось що я знаю про тебе';

  @override
  String get onboardingWhatIKnowAboutYouDescription => 'Ця карта оновлюється, коли Omi навчається з ваших розмов.';

  @override
  String get apiEnvironment => 'Середовище API';

  @override
  String get production => 'Продакшн';

  @override
  String get staging => 'Тестове середовище';

  @override
  String get switchRequiresRestart => 'Перемикання потребує перезапуску додатку';

  @override
  String get switchApiConfirmTitle => 'Перемикання середовища API';

  @override
  String switchApiConfirmBody(String environment) {
    return 'Перемкнути на $environment? Вам потрібно буде закрити та знову відкрити додаток, щоб зміни набули чинності.';
  }

  @override
  String get switchAndRestart => 'Перемкнути';

  @override
  String get stagingDisclaimer =>
      'Тестове середовище може бути нестабільним, мати непослідовну продуктивність, і дані можуть бути втрачені. Тільки для тестування.';

  @override
  String get apiEnvSavedRestartRequired => 'Збережено. Закрийте та знову відкрийте додаток, щоб застосувати зміни.';

  @override
  String get shared => 'Спільний';

  @override
  String get onlyYouCanSeeConversation => 'Лише ви можете бачити цю розмову';

  @override
  String get anyoneWithLinkCanView => 'Будь-хто з посиланням може переглядати';

  @override
  String get tasksCleanTodayTitle => 'Очистити завдання на сьогодні?';

  @override
  String get tasksCleanTodayMessage => 'Це видалить лише дедлайни';

  @override
  String get tasksOverdue => 'Прострочені';

  @override
  String get phoneCallsWithOmi => 'Дзвінки з Omi';

  @override
  String get phoneCallsSubtitle => 'Дзвоніть з транскрипцією в реальному часі';

  @override
  String get phoneSetupStep1Title => 'Підтвердіть свій номер телефону';

  @override
  String get phoneSetupStep1Subtitle => 'Ми зателефонуємо для підтвердження';

  @override
  String get phoneSetupStep2Title => 'Введіть код підтвердження';

  @override
  String get phoneSetupStep2Subtitle => 'Короткий код, який ви введете під час дзвінка';

  @override
  String get phoneSetupStep3Title => 'Почніть дзвонити своїм контактам';

  @override
  String get phoneSetupStep3Subtitle => 'З вбудованою живою транскрипцією';

  @override
  String get phoneGetStarted => 'Розпочати';

  @override
  String get callRecordingConsentDisclaimer => 'Запис дзвінків може вимагати згоди у вашій юрисдикції';

  @override
  String get enterYourNumber => 'Введіть свій номер';

  @override
  String get phoneNumberCallerIdHint => 'Після підтвердження це стане вашим ID дзвінка';

  @override
  String get phoneNumberHint => 'Номер телефону';

  @override
  String get failedToStartVerification => 'Не вдалося розпочати підтвердження';

  @override
  String get phoneContinue => 'Продовжити';

  @override
  String get verifyYourNumber => 'Підтвердіть свій номер';

  @override
  String get answerTheCallFrom => 'Відповідайте на дзвінок від';

  @override
  String get onTheCallEnterThisCode => 'Під час дзвінка введіть цей код';

  @override
  String get followTheVoiceInstructions => 'Дотримуйтесь голосових інструкцій';

  @override
  String get statusCalling => 'Дзвоним…';

  @override
  String get statusCallInProgress => 'Дзвінок йде';

  @override
  String get statusVerifiedLabel => 'Підтверджено';

  @override
  String get statusCallMissed => 'Пропущений дзвінок';

  @override
  String get statusTimedOut => 'Час вийшов';

  @override
  String get phoneTryAgain => 'Спробувати знову';

  @override
  String get phonePageTitle => 'Телефон';

  @override
  String get phoneContactsTab => 'Контакти';

  @override
  String get phoneKeypadTab => 'Клавіатура';

  @override
  String get grantContactsAccess => 'Надайте доступ до контактів';

  @override
  String get phoneAllow => 'Дозволити';

  @override
  String get phoneSearchHint => 'Пошук';

  @override
  String get phoneNoContactsFound => 'Контакти не знайдено';

  @override
  String get phoneEnterNumber => 'Введіть номер';

  @override
  String get failedToStartCall => 'Не вдалося розпочати дзвінок';

  @override
  String get callStateConnecting => 'Підключення…';

  @override
  String get callStateRinging => 'Дзвонить…';

  @override
  String get callStateEnded => 'Дзвінок завершено';

  @override
  String get callStateFailed => 'Дзвінок не вдався';

  @override
  String get transcriptPlaceholder => 'Транскрипція з\'явиться тут…';

  @override
  String get phoneUnmute => 'Увімкнути звук';

  @override
  String get phoneMute => 'Вимкнути звук';

  @override
  String get phoneSpeaker => 'Динамік';

  @override
  String get phoneEndCall => 'Завершити';

  @override
  String get phoneCallSettingsTitle => 'Налаштування дзвінків';

  @override
  String get showPhoneCallButtonTitle => 'Показати кнопку дзвінка';

  @override
  String get showPhoneCallButtonDesc => 'Відображати кнопку телефонного дзвінка на головному екрані';

  @override
  String get yourVerifiedNumbers => 'Ваші підтверджені номери';

  @override
  String get verifiedNumbersDescription => 'Коли ви дзвоните, абонент побачить цей номер';

  @override
  String get noVerifiedNumbers => 'Немає підтверджених номерів';

  @override
  String deletePhoneNumberConfirm(String phoneNumber) {
    return 'Видалити $phoneNumber?';
  }

  @override
  String get deletePhoneNumberWarning => 'Для дзвінків потрібно буде повторно підтвердити';

  @override
  String get phoneDeleteButton => 'Видалити';

  @override
  String verifiedMinutesAgo(int minutes) {
    return 'Підтверджено $minutesхв тому';
  }

  @override
  String verifiedHoursAgo(int hours) {
    return 'Підтверджено $hoursгод тому';
  }

  @override
  String verifiedDaysAgo(int days) {
    return 'Підтверджено $daysд тому';
  }

  @override
  String verifiedOnDate(String date) {
    return 'Підтверджено $date';
  }

  @override
  String get verifiedFallback => 'Підтверджено';

  @override
  String get callAlreadyInProgress => 'Дзвінок вже йде';

  @override
  String get failedToGetCallToken => 'Не вдалося отримати токен. Спочатку підтвердіть номер.';

  @override
  String get failedToInitializeCallService => 'Не вдалося ініціалізувати службу дзвінків';

  @override
  String get speakerLabelYou => 'Ви';

  @override
  String get speakerLabelUnknown => 'Невідомий';

  @override
  String get showDailyScoreOnHomepage => 'Показати щоденний рахунок на головній сторінці';

  @override
  String get showTasksOnHomepage => 'Показати завдання на головній сторінці';

  @override
  String get phoneCallsUnlimitedOnly => 'Телефонні дзвінки через Omi';

  @override
  String get phoneCallsUpsellSubtitle =>
      'Здійснюйте дзвінки через Omi та отримуйте транскрипцію в реальному часі, автоматичні зведення та багато іншого.';

  @override
  String get phoneCallsUpsellFeature1 => 'Транскрипція кожного дзвінка в реальному часі';

  @override
  String get phoneCallsUpsellFeature2 => 'Автоматичні зведення дзвінків та завдання';

  @override
  String get phoneCallsUpsellFeature3 => 'Одержувачі бачать ваш справжній номер, а не випадковий';

  @override
  String get phoneCallsUpgradeButton => 'Перейти на Безлімітний';

  @override
  String get phoneCallsMaybeLater => 'Можливо пізніше';

  @override
  String get deleteSynced => 'Видалити синхронізовані';

  @override
  String get deletePending => 'Видалити очікувані';

  @override
  String get deleteAll => 'Видалити все';

  @override
  String nFiles(int count) {
    return '$count записів';
  }

  @override
  String get manageStorage => 'Керування сховищем';

  @override
  String get phoneKeypad => 'Клавіатура';

  @override
  String get phoneHideKeypad => 'Сховати клавіатуру';

  @override
  String get fairUsePolicy => 'Справедливе використання';

  @override
  String get fairUseLoadError =>
      'Не вдалося завантажити статус справедливого використання. Будь ласка, спробуйте ще раз.';

  @override
  String get fairUseStatusNormal => 'Ваше використання в межах норми.';

  @override
  String get fairUseStageNormal => 'Нормальне';

  @override
  String get fairUseStageWarning => 'Попередження';

  @override
  String get fairUseStageThrottle => 'Обмежене';

  @override
  String get fairUseStageRestrict => 'Заблоковане';

  @override
  String get fairUseSpeechUsage => 'Використання мовлення';

  @override
  String get fairUseToday => 'Сьогодні';

  @override
  String get fairUse3Day => '3-денний період';

  @override
  String get fairUseWeekly => 'Тижневий період';

  @override
  String get fairUseAboutTitle => 'Про справедливе використання';

  @override
  String get fairUseAboutBody =>
      'Omi створено для особистих розмов, зустрічей і живої взаємодії. Використання вимірюється часом, протягом якого ви говорите, а не часом підключення. Якщо ваше використання значно перевищує звичайне особисте, спершу ви отримаєте попередження. Тривале інтенсивне використання може сповільнити або обмежити транскрибування.';

  @override
  String fairUseCaseRefCopied(String caseRef) {
    return '$caseRef скопійовано';
  }

  @override
  String get fairUseDailyTranscription => 'Щоденна транскрипція';

  @override
  String fairUseBudgetUsed(String used, String limit) {
    return '$usedхв / $limitхв';
  }

  @override
  String get fairUseBudgetExhausted => 'Досягнуто денний ліміт транскрипції';

  @override
  String fairUseBudgetResetsAt(String time) {
    return 'Скидання $time';
  }

  @override
  String get transcriptionPaused => 'Запис, повторне підключення';

  @override
  String get transcriptionPausedReconnecting => 'Запис продовжується — повторне підключення до транскрипції…';

  @override
  String fairUseBannerStatus(String status) {
    return 'Справедливе використання: $status';
  }

  @override
  String get improveConnectionTitle => 'Покращити з\'єднання';

  @override
  String get improveConnectionContent =>
      'Ми покращили спосіб підключення Omi до вашого пристрою. Щоб активувати це, перейдіть на сторінку інформації про пристрій, натисніть \"Від\'єднати пристрій\" і знову підключіть ваш пристрій.';

  @override
  String get improveConnectionAction => 'Зрозуміло';

  @override
  String clockSkewWarning(int minutes) {
    return 'Годинник вашого пристрою відрізняється на ~$minutes хв. Перевірте налаштування дати та часу.';
  }

  @override
  String get omisStorage => 'Сховище Omi';

  @override
  String get phoneStorage => 'Сховище телефону';

  @override
  String get cloudStorage => 'Хмарне сховище';

  @override
  String get howSyncingWorks => 'Як працює синхронізація';

  @override
  String get noSyncedRecordings => 'Ще немає синхронізованих записів';

  @override
  String get recordingsSyncAutomatically => 'Записи синхронізуються автоматично — жодних дій не потрібно.';

  @override
  String get filesDownloadedUploadedNextTime => 'Вже завантажені файли будуть вивантажені наступного разу.';

  @override
  String nConversationsCreated(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count розмов створено',
      one: '1 розмову створено',
    );
    return '$_temp0';
  }

  @override
  String get tapToView => 'Торкніться для перегляду';

  @override
  String get syncFailed => 'Помилка синхронізації';

  @override
  String get keepSyncing => 'Продовжити синхронізацію';

  @override
  String get cancelSyncQuestion => 'Скасувати синхронізацію?';

  @override
  String get phoneStorageDesc =>
      'Коли Omi знову підключається, записи автоматично переносяться на телефон перед завантаженням.';

  @override
  String get cloudStorageDesc =>
      'Після завантаження ваші записи обробляються та транскрибуються. Розмови будуть доступні протягом хвилини.';

  @override
  String get tipKeepPhoneNearby => 'Тримайте телефон поруч для швидшої синхронізації';

  @override
  String get tipStableInternet => 'Стабільний інтернет прискорює завантаження в хмару';

  @override
  String get tipAutoSync => 'Записи синхронізуються автоматично';

  @override
  String get storageSection => 'Сховище';

  @override
  String get permissions => 'Дозволи';

  @override
  String get permissionEnabled => 'Увімкнено';

  @override
  String get permissionEnable => 'Увімкнути';

  @override
  String get permissionsPageDescription =>
      'Omi використовує ці дозволи, щоб підключатися до вашого пристрою, записувати звук, працювати у фоновому режимі, надсилати нагадування та фіксувати, де відбулися розмови.';

  @override
  String get permissionsRequiredDescription =>
      'Omi потребує кількох дозволів для коректної роботи. Будь ласка, надайте їх, щоб продовжити.';

  @override
  String get permissionsSetupTitle => 'Отримайте найкращий досвід';

  @override
  String get permissionsChangeAnytime => 'Ви можете змінити це будь-коли в Налаштування > Дозволи';

  @override
  String get location => 'Місцезнаходження';

  @override
  String get microphone => 'Мікрофон';

  @override
  String get whyAreYouCanceling => 'Чому ви скасовуєте?';

  @override
  String get cancelReasonSubtitle => 'Чи можете ви розповісти, чому йдете?';

  @override
  String get cancelReasonTooExpensive => 'Занадто дорого';

  @override
  String get cancelReasonNotUsing => 'Недостатньо використовую';

  @override
  String get cancelReasonMissingFeatures => 'Відсутні функції';

  @override
  String get cancelReasonAudioQuality => 'Якість аудіо/транскрипції';

  @override
  String get cancelReasonBatteryDrain => 'Занепокоєння щодо витрати батареї';

  @override
  String get cancelReasonFoundAlternative => 'Знайшов альтернативу';

  @override
  String get cancelReasonOther => 'Інше';

  @override
  String get tellUsMore => 'Розкажіть більше (необов\'язково)';

  @override
  String get cancelReasonDetailHint => 'Ми цінуємо будь-який відгук…';

  @override
  String get justAMoment => 'Одну хвилинку';

  @override
  String get cancelConsequencesSubtitle => 'Ми наполегливо рекомендуємо дослідити інші варіанти замість скасування.';

  @override
  String cancelBillingPeriodInfo(String date) {
    return 'Ваш план залишиться активним до $date. Після цього вас буде переведено на безкоштовну версію з обмеженими функціями.';
  }

  @override
  String cancelTrialNotice(String date) {
    return 'Ваш безкоштовний пробний період триває до $date. До того часу ви нічого не платите.';
  }

  @override
  String get keepMyTrial => 'Залишити пробний період';

  @override
  String get ifYouCancel => 'Якщо ви скасуєте:';

  @override
  String get cancelConsequenceNoAccess => 'Хмарна транскрипція обмежена щомісячними годинами безкоштовного плану.';

  @override
  String get cancelConsequenceBattery =>
      'Після безкоштовних хмарних годин ви можете транскрибувати на підтримуваному телефоні.';

  @override
  String get cancelConsequenceSpeakers => 'Не може впізнавати інших людей за голосом.';

  @override
  String get confirmAndCancel => 'Підтвердити та скасувати';

  @override
  String get cancelConsequencePhoneCalls => 'Без транскрипції телефонних дзвінків у реальному часі';

  @override
  String get feedbackTitleTooExpensive => 'Яка ціна була б прийнятною для вас?';

  @override
  String get feedbackTitleMissingFeatures => 'Яких функцій вам бракує?';

  @override
  String get feedbackTitleAudioQuality => 'З якими проблемами ви зіткнулися?';

  @override
  String get feedbackTitleBatteryDrain => 'Розкажіть нам про проблеми з батареєю';

  @override
  String get feedbackTitleFoundAlternative => 'На що ви переходите?';

  @override
  String get feedbackTitleNotUsing => 'Що змусило б вас використовувати Omi більше?';

  @override
  String get feedbackSubtitleTooExpensive => 'Ваш відгук допомагає нам знайти правильний баланс.';

  @override
  String get feedbackSubtitleMissingFeatures => 'Ми завжди створюємо — це допомагає нам визначати пріоритети.';

  @override
  String get feedbackSubtitleAudioQuality => 'Ми хотіли б зрозуміти, що пішло не так.';

  @override
  String get feedbackSubtitleBatteryDrain => 'Це допомагає нашій команді апаратного забезпечення покращуватися.';

  @override
  String get feedbackSubtitleFoundAlternative => 'Нам цікаво дізнатися, що привернуло вашу увагу.';

  @override
  String get feedbackSubtitleNotUsing => 'Ми хочемо зробити Omi кориснішим для вас.';

  @override
  String get deviceDiagnostics => 'Діагностика пристрою';

  @override
  String get signalStrength => 'Рівень сигналу';

  @override
  String get connectionUptime => 'Час роботи';

  @override
  String get reconnections => 'Повторні підключення';

  @override
  String get disconnectHistory => 'Історія відключень';

  @override
  String get noDisconnectsRecorded => 'Відключень не зафіксовано';

  @override
  String get diagnostics => 'Діагностика';

  @override
  String get waitingForData => 'Очікування даних…';

  @override
  String get liveRssiOverTime => 'RSSI в реальному часі';

  @override
  String get noRssiDataYet => 'Даних RSSI поки немає';

  @override
  String get collectingData => 'Збір даних…';

  @override
  String get cleanDisconnect => 'Чисте відключення';

  @override
  String get connectionTimeout => 'Тайм-аут з\'єднання';

  @override
  String get remoteDeviceTerminated => 'Віддалений пристрій розірвав з\'єднання';

  @override
  String get pairedToAnotherPhone => 'Сполучено з іншим телефоном';

  @override
  String get linkKeyMismatch => 'Невідповідність ключа зв\'язку';

  @override
  String get connectionFailed => 'Помилка підключення';

  @override
  String get appClosed => 'Додаток закрито';

  @override
  String get manualDisconnect => 'Ручне відключення';

  @override
  String lastNEvents(int count) {
    return 'Останні $count подій';
  }

  @override
  String get signal => 'Сигнал';

  @override
  String get battery => 'Батарея';

  @override
  String get excellent => 'Відмінно';

  @override
  String get good => 'Добре';

  @override
  String get fair => 'Задовільно';

  @override
  String get weak => 'Слабкий';

  @override
  String gattError(String code) {
    return 'Помилка GATT ($code)';
  }

  @override
  String get batteryHistory => 'Батарея';

  @override
  String get noBatteryDataYet => 'Даних про батарею ще немає';

  @override
  String get day => 'День';

  @override
  String get week => 'Тиждень';

  @override
  String get rollbackToStableFirmware => 'Повернутися до стабільної прошивки';

  @override
  String get rollbackConfirmTitle => 'Повернути прошивку?';

  @override
  String rollbackConfirmMessage(String version) {
    return 'Це замінить поточну прошивку на останню стабільну версію ($version). Ваш пристрій перезавантажиться після оновлення.';
  }

  @override
  String get stableFirmware => 'Стабільна прошивка';

  @override
  String get fetchingStableFirmware => 'Отримання останньої стабільної прошивки…';

  @override
  String get noStableFirmwareFound => 'Не вдалося знайти стабільну версію прошивки для вашого пристрою.';

  @override
  String get installStableFirmware => 'Встановити стабільну прошивку';

  @override
  String get alreadyOnStableFirmware => 'Ви вже використовуєте останню стабільну версію.';

  @override
  String audioSavedLocally(String duration) {
    return '$duration аудіо збережено локально';
  }

  @override
  String uploadingAudioForTranscription(String duration) {
    return 'Завантаження аудіо тривалістю $duration для транскрипції…';
  }

  @override
  String audioUploadRetrying(String duration) {
    return 'Повторна спроба завантаження… аудіо тривалістю $duration збережено на вашому телефоні';
  }

  @override
  String audioUploadFailedTapRetry(String duration) {
    return 'Не вдалося завантажити — аудіо тривалістю $duration збережено на вашому телефоні. Торкніться, щоб повторити.';
  }

  @override
  String audioUploadFailedKeptLocal(String duration) {
    return 'Не вдалося завантажити — аудіо тривалістю $duration збережено на вашому телефоні.';
  }

  @override
  String get listeningTranscriptWillAppear => 'Слухаю… тут з\'явиться транскрипція.';

  @override
  String get recordingOfflineTranscriptWillCatchUp =>
      'Запис офлайн — транскрипція наздожене, коли ви знову будете в мережі.';

  @override
  String get transcriptionUnavailableRecordingSaved =>
      'Транскрипція недоступна — запис триває, а ваше аудіо зберігається.';

  @override
  String get captureNoAudioFromPendant => 'Немає звуку з кулона';

  @override
  String get capturing => 'Запис';

  @override
  String get capturingPhotos => 'Зйомка фото';

  @override
  String get willSyncAutomatically => 'буде синхронізовано автоматично';

  @override
  String get enableLocationTitle => 'Увімкнути місцезнаходження';

  @override
  String get enableLocationDescription =>
      'Дозвіл на визначення місцезнаходження потрібен для пошуку пристроїв Bluetooth поблизу.';

  @override
  String get voiceRecordingFound => 'Запис знайдено';

  @override
  String get transcriptionConnecting => 'Підключення транскрипції…';

  @override
  String get transcriptionReconnecting => 'Повторне підключення транскрипції…';

  @override
  String get transcriptionUnavailable => 'Транскрипція недоступна';

  @override
  String get audioOutput => 'Аудіовихід';

  @override
  String get firmwareWarningTitle => 'Важливо: Прочитайте перед оновленням';

  @override
  String get firmwareFormatWarning =>
      'Ця прошивка відформатує SD-карту. Будь ласка, переконайтеся, що всі офлайн-дані синхронізовані перед оновленням.\n\nЯкщо після встановлення цієї версії ви побачите блимаючий червоний індикатор, не хвилюйтеся. Просто підключіть пристрій до додатку, і він повинен стати синім. Червоний індикатор означає, що годинник пристрою ще не синхронізовано.';

  @override
  String get continueAnyway => 'Продовжити';

  @override
  String get tasksClearCompleted => 'Очистити виконані';

  @override
  String get tasksSelectAll => 'Вибрати все';

  @override
  String tasksDeleteSelected(int count) {
    return 'Видалити $count завдання(нь)';
  }

  @override
  String get tasksMarkComplete => 'Позначено як виконане';

  @override
  String get appleHealthManageNote =>
      'Omi отримує доступ до Apple Health через фреймворк HealthKit від Apple. Ви можете відкликати доступ у будь-який час у Налаштуваннях iOS.';

  @override
  String get appleHealthConnectCta => 'Підключити Apple Health';

  @override
  String get appleHealthDisconnectCta => 'Відключити Apple Health';

  @override
  String get appleHealthConnectedBadge => 'Підключено';

  @override
  String get appleHealthFeatureChatTitle => 'Говоріть про своє здоров\'я';

  @override
  String get appleHealthFeatureChatDesc => 'Запитайте Omi про кроки, сон, пульс і тренування.';

  @override
  String get appleHealthFeatureReadOnlyTitle => 'Доступ лише для читання';

  @override
  String get appleHealthFeatureReadOnlyDesc => 'Omi ніколи не записує в Apple Health і не змінює ваші дані.';

  @override
  String get appleHealthFeatureSecureTitle => 'Безпечна синхронізація';

  @override
  String get appleHealthFeatureSecureDesc => 'Ваші дані Apple Health приватно синхронізуються з обліковим записом Omi.';

  @override
  String get appleHealthDeniedTitle => 'Доступ до Apple Health заборонено';

  @override
  String get appleHealthDeniedBody =>
      'Omi не має дозволу на читання даних Apple Health. Увімкніть це в Налаштування iOS → Конфіденційність і безпека → Здоров\'я → Omi.';

  @override
  String get deleteFlowReasonTitle => 'Чому ви йдете?';

  @override
  String get deleteFlowReasonSubtitle => 'Ваш відгук допомагає нам покращити Omi для всіх.';

  @override
  String get deleteReasonPrivacy => 'Питання конфіденційності';

  @override
  String get deleteReasonNotUsing => 'Користуюся недостатньо часто';

  @override
  String get deleteReasonMissingFeatures => 'Бракує потрібних функцій';

  @override
  String get deleteReasonTechnicalIssues => 'Забагато технічних проблем';

  @override
  String get deleteReasonFoundAlternative => 'Використовую щось інше';

  @override
  String get deleteReasonTakingBreak => 'Просто роблю перерву';

  @override
  String get deleteReasonOther => 'Інше';

  @override
  String get deletePauseInsteadTitle => 'Призупинити Omi?';

  @override
  String get deletePauseInsteadSubtitle => 'Зупиніть запис і збережіть усе. Повертайтеся будь-коли.';

  @override
  String get deletePauseRecordingLine => 'Запис зупиниться. Поки вас немає, нові дані не записуватимуться.';

  @override
  String get deletePauseKeepLine => 'Ваші спогади, розмови та додатки залишаться без змін.';

  @override
  String get deletePauseReturnLine => 'Ви залишитесь у системі. Відновіть запис будь-коли. Ваша підписка не зміниться.';

  @override
  String get pauseOmiButton => 'Призупинити Omi';

  @override
  String get continueDeletingButton => 'Продовжити видалення';

  @override
  String get deleteFlowFeedbackTitle => 'Розкажіть більше';

  @override
  String get deleteFlowFeedbackSubtitle => 'Що змусило б Omi працювати для вас?';

  @override
  String get deleteFlowFeedbackHint => 'Необов\'язково — ваші думки допомагають нам створювати кращий продукт.';

  @override
  String get deleteFlowConfirmTitle => 'Видалити обліковий запис?';

  @override
  String get deleteFlowConfirmSubtitle => 'Це не можна скасувати, навіть через підтримку.';

  @override
  String get deleteConsequenceSubscription => 'Активну підписку буде скасовано.';

  @override
  String get deleteConsequenceNoRecovery => 'Ваш акаунт неможливо відновити — навіть службою підтримки.';

  @override
  String deletePendingRecordingsWarning(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'У вас є $count записи, які ще обробляються. Якщо видалити їх зараз, ви їх втратите.',
      one: 'У вас є 1 запис, який ще обробляється. Якщо видалити його зараз, ви його втратите.',
    );
    return '$_temp0';
  }

  @override
  String deleteGracePeriodNotice(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: 'Увійдіть знову протягом $days днів, щоб відновити обліковий запис.',
      one: 'Увійдіть знову протягом 1 дня, щоб відновити обліковий запис.',
    );
    return '$_temp0';
  }

  @override
  String get deleteTypeToConfirm => 'Введіть DELETE для підтвердження';

  @override
  String get deleteConfirmationWord => 'DELETE';

  @override
  String get deleteAccountPermanently => 'Видалити акаунт назавжди';

  @override
  String get keepMyAccount => 'Зберегти мій акаунт';

  @override
  String get deleteAccountFailed => 'Не вдалося видалити ваш акаунт. Спробуйте ще раз.';

  @override
  String get planUpdate => 'Оновлення плану';

  @override
  String get upgradeYourPlan => 'Покращіть свій план';

  @override
  String get youAreOnAPaidPlan => 'Ви на платному плані.';

  @override
  String get chatTitle => 'Чат';

  @override
  String get chatMessages => 'повідомлень';

  @override
  String get unlimitedChatThisMonth => 'Необмежені повідомлення в чаті цього місяця';

  @override
  String chatUsedOfLimitCompute(String used, String limit) {
    return '$used з $limit обчислювального бюджету використано';
  }

  @override
  String chatUsedOfLimitMessages(String used, String limit) {
    return '$used з $limit повідомлень використано цього місяця';
  }

  @override
  String chatUsageProgress(String used, String limit) {
    return '$used / $limit використано';
  }

  @override
  String get chatLimitReachedUpgrade => 'Ліміт чату досягнуто. Оновіть план для більше повідомлень.';

  @override
  String get chatLimitReachedTitle => 'Ліміт чату досягнуто';

  @override
  String chatUsageDescription(String used, String limitDisplay, String plan) {
    return 'Ви використали $used з $limitDisplay на плані $plan.';
  }

  @override
  String resetsInDays(int count) {
    return 'Скидання через $count днів';
  }

  @override
  String resetsInHours(int count) {
    return 'Скидання через $count годин';
  }

  @override
  String get resetsSoon => 'Скоро скинеться';

  @override
  String get upgradePlan => 'Оновити план';

  @override
  String get billingMonthly => 'Щомісячно';

  @override
  String get billingYearly => 'Щорічно';

  @override
  String savePercent(int percent) {
    return 'Заощаджуйте ~$percent%';
  }

  @override
  String get popular => 'Популярний';

  @override
  String get currentPlan => 'Поточний';

  @override
  String neoSubtitle(int count) {
    return '$count запитань на місяць';
  }

  @override
  String operatorSubtitle(int count) {
    return '$count запитань на місяць';
  }

  @override
  String chatUsageCost(String used, String limit) {
    return 'Чат: $used / $limit використано цього місяця';
  }

  @override
  String chatUsageCostNoLimit(String used) {
    return 'Чат: $used використано цього місяця';
  }

  @override
  String chatUsageMessages(String used, String limit) {
    return 'Чат: $used / $limit повідомлень цього місяця';
  }

  @override
  String chatUsageMessagesNoLimit(String used) {
    return 'Чат: $used повідомлень цього місяця';
  }

  @override
  String get chatQuotaSubtitle => 'AI chat messages used with Omi this month.';

  @override
  String get chatQuotaExceededReply =>
      'Ви досягли місячного ліміту. Оновіть, щоб продовжити спілкування з Omi без обмежень.';

  @override
  String get voiceResponseAudio => 'Читати відповідь Omi вголос';

  @override
  String get voiceResponseMode => 'Голосова відповідь';

  @override
  String get voiceResponseModeTitle => 'Коли озвучувати відповіді';

  @override
  String get voiceResponseOff => 'Вимк';

  @override
  String get voiceResponseHeadphonesOnly => 'Лише навушники';

  @override
  String get voiceResponseAlways => 'Завжди';

  @override
  String get agreeAndContinue => 'Прийняти та продовжити';

  @override
  String get startVoiceRecording => 'Почати голосовий запис';

  @override
  String get startCallRecording => 'Почати запис дзвінка';

  @override
  String get mindMap => 'Mind Map';

  @override
  String get voiceMode => 'Голосовий режим';

  @override
  String get quickActionAskOmi => 'Запитайте Omi що завгодно';

  @override
  String get record => 'Запис';

  @override
  String get stop => 'Стоп';

  @override
  String get recordWithPhoneMic => 'Запис мікрофоном телефона';

  @override
  String get recordWithPhoneMicSubtitle => 'Записуйте й транскрибуйте за допомогою мікрофона цього телефона';

  @override
  String get phoneCall => 'Телефонний дзвінок';

  @override
  String get phoneCallSubtitle => 'Запис дзвінка з живою транскрипцією';

  @override
  String get searchActionItems => 'Шукати завдання';

  @override
  String get selectActionItems => 'Вибрати кілька';

  @override
  String chooseExportDestination(int count) {
    return 'Експортувати $count елемент(ів) до…';
  }

  @override
  String get bulkExportInProgress => 'Експорт…';

  @override
  String bulkExportSuccess(int count, String platform) {
    return 'Експортовано $count до $platform';
  }

  @override
  String bulkExportPartial(int success, int total, String platform) {
    return 'Експортовано $success з $total до $platform';
  }

  @override
  String get showCompletedTasks => 'Показати завершені';

  @override
  String get hideCompletedTasks => 'Приховати завершені';

  @override
  String get selectAllTasksMenu => 'Вибрати все';

  @override
  String get connectTaskAppToExport => 'Підключіть додаток завдань у Налаштуваннях для експорту';

  @override
  String get connectAction => 'Підключити';

  @override
  String get deselectAllTasksMenu => 'Зняти виділення з усіх';

  @override
  String get bulkExportAlreadyExported => 'Усі вибрані завдання вже експортовано';

  @override
  String get bulkDeleteFailed => 'Не вдалося видалити завдання. Спробуйте ще раз.';

  @override
  String get deleteRecap => 'Видалити підсумок';

  @override
  String get deleteRecapConfirmTitle => 'Видалити цей підсумок?';

  @override
  String get deleteRecapConfirmBody =>
      'Цей підсумок буде видалено назавжди. Оригінальні розмови того дня не зазнають змін.';

  @override
  String get deleteRecapAction => 'Видалити';

  @override
  String get recapDeletedSnackbar => 'Підсумок видалено';

  @override
  String get recapDeleteFailed => 'Не вдалося видалити підсумок. Спробуйте пізніше.';

  @override
  String get syncStatusBackedUp => 'Збережено в резерв';

  @override
  String get syncStatusBackingUp => 'Синхронізація…';

  @override
  String get syncStatusWaiting => 'Очікує синхронізації';

  @override
  String get syncStatusAutoUploadOff => 'Автозавантаження вимкнено';

  @override
  String get autoUploadOffCustomStt =>
      'Автозавантаження вимкнено, бо ви використовуєте власний сервіс транскрипції. Кнопка «Синхронізувати» надсилає ці записи в Omi.';

  @override
  String get autoUploadOffAutoSync =>
      'Автозавантаження вимкнено, бо «Автоматична синхронізація» вимкнена. Кнопка «Синхронізувати» надсилає ці записи в Omi.';

  @override
  String get syncStatusRetrying => 'Не вдалося обробити — повтор';

  @override
  String get syncStatusFailed => 'Не вдалося завантажити';

  @override
  String get syncStatusFileUnavailable => 'Файл недоступний';

  @override
  String get noRecordingsYet => 'Записів ще немає';

  @override
  String get syncInProgress => 'Триває синхронізація';

  @override
  String get syncStatusUploaded => 'Завантажено · обробка в Omi';

  @override
  String get deleteWhileProcessingTitle => 'Ще обробляється';

  @override
  String get deleteWhileProcessingMessage =>
      'Цей запис уже завантажено, і Omi його обробляє. Видалення тут прибирає копію на телефоні. Якщо обробка не вдасться, Omi не зможе повторити спробу з цього телефона.';

  @override
  String get syncCardAllBackedUp => 'Усі записи синхронізовано';

  @override
  String syncCardReadyCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count запису готові до синхронізації',
      many: '$count записів готові до синхронізації',
      few: '$count записи готові до синхронізації',
      one: '1 запис готовий до синхронізації',
    );
    return '$_temp0';
  }

  @override
  String get syncCardProcessing => 'Обробка в Omi…';

  @override
  String get syncCardWaitingInternet => 'Очікування інтернету';

  @override
  String syncCardNeedsAttention(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count запису потребує уваги',
      many: '$count записів потребують уваги',
      few: '$count записи потребують уваги',
      one: '$count запис потребує уваги',
    );
    return '$_temp0';
  }

  @override
  String get syncFlowIntro =>
      'Записи передаються з вашого пристрою на цей телефон і зберігаються локально, а потім завантажуються на сервер Omi, де вони транскрибуються та перетворюються на розмови.';

  @override
  String get syncStepUpload => 'Синхронізація';

  @override
  String get syncStepUploadDesc => 'Ваш запис надсилається на сервер Omi';

  @override
  String get syncStepProcess => 'Транскрибування';

  @override
  String get syncStepProcessDesc => 'Omi перетворює звук на бесіду';

  @override
  String get syncStepBackedUp => 'Бесіда готова';

  @override
  String get syncStepBackedUpDesc => 'Знайдете її в розділі Бесіди';

  @override
  String get syncFailureFootnote =>
      'Якщо обробка не вдасться, запис буде автоматично повторено під час наступної синхронізації.';

  @override
  String get syncStatusConversationCreated => 'Розмову створено';

  @override
  String get syncCardUploadingTitle => 'Завантаження в Omi';

  @override
  String get syncCardDownloadingTitle => 'Завантаження з вашого пристрою';

  @override
  String syncCardDownloadPercent(int percent) {
    return '$percent%';
  }

  @override
  String syncCardDownloadPercentSpeed(int percent, String speed) {
    return '$percent% · $speed KB/s';
  }

  @override
  String get syncStatusOnDevice => 'На вашому пристрої';

  @override
  String get syncStatusDownloadingFromDevice => 'Завантаження з вашого пристрою';

  @override
  String get noSyncedRecordingsYet => 'Синхронізованих записів ще немає';

  @override
  String get morePaymentMethodsComingSoon => 'Незабаром більше способів оплати';

  @override
  String get syncProcessingBackgroundHint => 'Це триває у фоновому режимі — ви можете залишити цей екран.';

  @override
  String get syncCardRateLimited => 'Досягнуто ліміт використання — синхронізація відновиться автоматично';

  @override
  String get syncCardThrottlePaused => 'Синхронізацію ненадовго призупинено — вона відновиться автоматично';

  @override
  String get syncCardBackendBusy => 'Завантаження поки призупинено';

  @override
  String get syncCardPausedOnPhone => 'Ваші записи збережено на цьому телефоні.';

  @override
  String get unableToDetermineFirmwareVersion => 'Не вдається визначити поточну версію мікропрограми';

  @override
  String get applyCodeToCurrentPlan => 'Застосувати до поточного плану';

  @override
  String get monthlyProCodeOnly => 'Цей код призначений для щомісячної підписки Omi Pro.';

  @override
  String subscriptionCodeResult(String result) {
    String _temp0 = intl.Intl.selectLogic(
      result,
      {
        'applied': 'Код застосовано до вашого поточного плану.',
        'refused': 'Неможливо застосувати цей код. Перевірте код і потрібний план.',
        'conflict': 'Код уже використано або ваш план уже має знижку.',
        'rateLimited': 'Забагато спроб. Зачекайте й повторіть пізніше.',
        'other': 'Не вдалося застосувати код. Спробуйте ще раз.',
      },
    );
    return '$_temp0';
  }

  @override
  String get promoCode => 'Промокод';

  @override
  String get enterPromoCode => 'Введіть промокод';

  @override
  String get invalidPromotionCode => 'Недійсний промокод.';

  @override
  String get backgroundModeTitle => 'Фоновий режим';

  @override
  String get backgroundModeDescription => 'Продовжуйте запис Omi, навіть коли застосунок повністю закрито.';

  @override
  String get backgroundModeUnavailable =>
      'Фоновий режим недоступний, оскільки не підключено сумісний пристрій. Підключіть пристрій Omi, OpenGlass або Friend Pendant, щоб скористатися цією функцією.';

  @override
  String get regenerateRecap => 'Створити підсумок знову';

  @override
  String get recapRegeneratedSnackbar => 'Підсумок створено знову';

  @override
  String get recapRegenerateFailed => 'Не вдалося створити підсумок заново. Спробуйте пізніше.';

  @override
  String get recapRegenerateCooldown => 'Зачекайте кілька секунд перед повторним створенням.';

  @override
  String get recapRegenerateNoConversations => 'Немає розмов для підбиття підсумку за цей день.';

  @override
  String get syncCustomSttWarningTitle => 'Синхронізація використовує транскрипцію Omi';

  @override
  String get syncCustomSttWarningMessage =>
      'Ви використовуєте власний сервіс транскрипції. Синхронізація цих записів розшифрує їх на серверах Omi, і вони зараховуються до ліміту транскрипції вашого тарифу.';

  @override
  String get transcribeLaterTitle => 'Транскрибувати пізніше';

  @override
  String get transcribeLaterDescription =>
      'Записуйте зараз, транскрибуйте, коли захочете. Доти аудіо залишається на телефоні.';

  @override
  String get transcribeLaterNote =>
      'Працює з мікрофоном телефона, а також із пристроями Omi та Limitless. Аудіо залишається на вашому телефоні, доки ви не вирішите його завантажити.';

  @override
  String get transcribeLaterStorageFull =>
      'На телефоні бракує місця, тому запис призупинено. Звільніть місце або завантажте свої записи — і запис автоматично відновиться.';

  @override
  String get recordingMode => 'Режим запису';

  @override
  String get captureModeLater => 'Пізніше';

  @override
  String get captureModeLiveDescription => 'Транскрибуйте в реальному часі, поки говорите.';

  @override
  String get captureModeLaterDescription => 'Збережіть аудіо зараз і транскрибуйте коли завгодно.';

  @override
  String get unmute => 'Увімкнути звук';

  @override
  String get newRecording => 'Новий запис';

  @override
  String get transcribeLaterPaused => 'Призупинено — аудіо не записується';

  @override
  String get memoryThisDevice => 'Цей пристрій';

  @override
  String get memoryThisIphone => 'Цей iPhone';

  @override
  String get memoryThisPhone => 'Цей телефон';

  @override
  String get memoryProvenanceMac => 'Mac';

  @override
  String get memoryProvenanceIphone => 'iPhone';

  @override
  String get memoryProvenanceAndroid => 'Android';

  @override
  String get deviceTutorial => 'Як користуватися Omi';

  @override
  String get deviceOnboardingAskQuestionTitle => 'Запитайте щось в Omi';

  @override
  String get deviceOnboardingAskQuestionSubtitle =>
      'Натисніть кнопку один раз, поставте запитання, а потім натисніть ще раз, коли закінчите';

  @override
  String get deviceOnboardingProcessingQuestion => 'Думає…';

  @override
  String get deviceOnboardingListening => 'Слухаю…';

  @override
  String get deviceOnboardingTurnOffTitle => 'Вимкнути';

  @override
  String get deviceOnboardingTurnOnTitle => 'Увімкнути';

  @override
  String get deviceOnboardingTurnOffSubtitle => 'Утримуйте кнопку 3 секунди';

  @override
  String get deviceOnboardingTurnOnSubtitle => 'Натисніть кнопку, щоб увімкнути знову';

  @override
  String get deviceOnboardingHoldButtonHint => 'Міцно утримуйте кнопку, доки індикатор не згасне';

  @override
  String get deviceOnboardingStatusConnected => 'Підключено';

  @override
  String get deviceOnboardingStatusConnectedDone => 'Підключено!';

  @override
  String get deviceOnboardingStatusDisconnected => 'Відключено';

  @override
  String get deviceOnboardingStatusTurningOff => 'Вимикається…';

  @override
  String get deviceRecordingAfterSetup => 'Після налаштування двічі натисніть кнопку Omi, щоб почати запис.';

  @override
  String get deviceRecordingAutomatic => 'Завжди';

  @override
  String get deviceRecordingAutomaticHint => 'Omi записує автоматично.';

  @override
  String get deviceRecordingChoiceFailed =>
      'Не вдалося підтвердити, чи Omi веде запис. Перевірте з\'єднання та спробуйте ще раз.';

  @override
  String get deviceRecordingChoiceTitle => 'Коли Omi має записувати?';

  @override
  String get deviceRecordingOnDemand => 'За натисканням';

  @override
  String get deviceRecordingOnDemandHint =>
      'Коли телефон під’єднано, двічі натисніть кнопку Omi, щоб почати запис або призупинити його.';

  @override
  String get deviceOnboardingDoubleTapTitle => 'Налаштувати подвійне натискання';

  @override
  String get deviceOnboardingEndConversation => 'Завершити розмову';

  @override
  String get deviceOnboardingEndConversationDesc => 'Зберігає цю розмову та починає нову';

  @override
  String get deviceOnboardingMuteUnmute => 'Вимкнути / увімкнути звук';

  @override
  String get deviceOnboardingMuteUnmuteDesc => 'Увімкнути або вимкнути мікрофон';

  @override
  String get deviceOnboardingStarConversation => 'Позначити поточну розмову зіркою';

  @override
  String get deviceOnboardingStarConversationDesc => 'Позначити розмову як важливу';

  @override
  String get deviceOnboardingSingleTapHint => 'Це було одне натискання — спробуйте швидко натиснути двічі!';

  @override
  String get deviceOnboardingTryDoubleTap => 'Спробуйте зараз! Двічі натисніть на свій Omi';

  @override
  String get deviceOnboardingContinue => 'Продовжити';

  @override
  String get deviceOnboardingFinish => 'Завершити';

  @override
  String get deviceOnboardingIntroTitle => 'Знайомство з Omi';

  @override
  String get deviceOnboardingIntroSubtitle => 'Короткий практичний тур.';

  @override
  String get deviceOnboardingIntroDuration => 'Близько 2 хвилин';

  @override
  String quoteJumpToTime(String duration) {
    return 'Перейти до $duration';
  }

  @override
  String get quoteShowSources => 'Показати джерела';

  @override
  String get jumpToLatestMessage => 'Перейти до останнього повідомлення';

  @override
  String get latest => 'Останнє';

  @override
  String get flashFirmware => 'Встановити прошивку';

  @override
  String get pendantRecordingTitle => 'Запис на кулоні';

  @override
  String get pendantRecordingNote =>
      'Ваш кулон записує самостійно. Записи синхронізуються з телефоном, поки застосунок відкритий.';

  @override
  String get pendantSyncingRecordings => 'Синхронізація записів із вашого кулона…';

  @override
  String pendantMinutesStored(int minutes) {
    return '~$minutes хв збережено';
  }

  @override
  String get pendantStorageAlmostFull =>
      'Пам\'ять кулона майже заповнена — тримайте застосунок відкритим для синхронізації.';

  @override
  String get connectRayBanMeta => 'Підключити Ray-Ban Meta';

  @override
  String get raybanMetaSetupDescription =>
      'Використовуйте окуляри Ray-Ban Meta як пристрій запису Omi для бесід і візуального контексту. Omi відкриє додаток Meta AI, щоб підключити ваші окуляри.';

  @override
  String get raybanMetaOpenMetaAI => 'Підключити через Meta AI';

  @override
  String get raybanMetaWaitingForMetaAI => 'Завершіть підключення в додатку Meta AI, а потім поверніться сюди.';

  @override
  String get raybanMetaCheckAgain => 'Перевірити знову';

  @override
  String get raybanMetaAllowCamera => 'Дозволити камеру на окулярах';

  @override
  String get raybanMetaCameraExplanation =>
      'Omi використовує камеру ваших окулярів, щоб додавати фотографії до ваших бесід. Ви можете пропустити це й використовувати лише звук.';

  @override
  String get raybanMetaSkipForNow => 'Пропустити поки що';

  @override
  String get raybanMetaAudioOnlyTitle => 'Режим лише звуку Ray-Ban Meta';

  @override
  String get raybanMetaAudioOnlyExplanation =>
      'Ця версія Omi може використовувати мікрофон ваших окулярів через Bluetooth. Для зйомки фотографій потрібна версія Omi для розробників Meta.';

  @override
  String get raybanMetaMusicPauseNote =>
      'Музика на вашому телефоні призупиняється, поки використовується мікрофон окулярів.';

  @override
  String get raybanMetaContinue => 'Продовжити';

  @override
  String get raybanMetaCapturePhoto => 'Зробити фото';

  @override
  String get raybanMetaPhotoRequested => 'Фото запитано — воно з\'явиться у вашій бесіді.';

  @override
  String get raybanMetaMicrophoneReady => 'Мікрофон готовий';

  @override
  String get raybanMetaImageCaptureReady => 'Зйомка зображення готова';

  @override
  String get raybanMetaImageCaptureUnavailable => 'Недоступно в режимі лише звуку';

  @override
  String get raybanMetaCamera => 'Камера';

  @override
  String errorConnectingRayBanMeta(String error) {
    return 'Помилка підключення до Ray-Ban Meta: $error';
  }

  @override
  String get deviceStorageTitle => 'Сховище пристрою';

  @override
  String deviceStoragePercentFull(int percent) {
    return 'заповнено $percent%';
  }

  @override
  String deviceStorageUsedOfTotal(String used, String total) {
    return 'використано $used з $total';
  }

  @override
  String deviceStorageFree(String free) {
    return '$free вільно';
  }

  @override
  String get deviceStorageNearlyFull => 'Пристрій майже заповнений — синхронізуйте, щоб звільнити місце.';

  @override
  String get phoneMicOfflineFallbackMessage =>
      'Немає з\'єднання — запис ведеться локально. Розшифрування виконається, коли ви знову будете онлайн.';

  @override
  String get dataEncryptedBanner =>
      'Ваші дані за замовчуванням захищені надійним шифруванням, і ви контролюєте, як вони зберігаються та використовуються.';

  @override
  String get sttModelAccuracy => 'Точність';

  @override
  String get whisperModelSizeBase => 'Базова';

  @override
  String get cloudTranscription => 'Хмарна транскрипція';

  @override
  String get sttProviderDeepgram => 'Deepgram';

  @override
  String get deleteOnDeviceModel => 'Видалити модель';

  @override
  String get deleteOnDeviceModelConfirm => 'Видалити цю модель?';

  @override
  String get onDeviceModelDownloaded => 'Завантажено';

  @override
  String get sttModelFaster => 'Швидше';

  @override
  String get sttFilterAuto => 'Автоматично';

  @override
  String get sttModelHigher => 'Вища';

  @override
  String get whisperModelSizeLarge => 'Велика';

  @override
  String get sttModelLower => 'Нижча';

  @override
  String get whisperModelSizeMedium => 'Середня';

  @override
  String get onDeviceModelDeleted => 'Модель видалено';

  @override
  String get onDeviceModelDownloadFailed => 'Не вдалося завантажити модель';

  @override
  String get onDeviceModelDownloadFailedDesc => 'Не вдалося завантажити модель Whisper. Спробуйте ще раз.';

  @override
  String get onDeviceModelDownloadSuccess => 'Модель завантажено';

  @override
  String get onDeviceModelDownloadSuccessDesc => 'Модель Whisper успішно завантажено';

  @override
  String get onDeviceModelSize => 'Розмір моделі';

  @override
  String get sttNone => 'Немає';

  @override
  String get onDeviceTranscription => 'Транскрипція на пристрої';

  @override
  String get onDeviceTranscriptionDesc => 'Транскрипція обробляється локально на вашому пристрої';

  @override
  String get sttModelSlower => 'Повільніше';

  @override
  String get whisperModelSizeSmall => 'Мала';

  @override
  String get sttProviderSoniox => 'Soniox';

  @override
  String get speechToTextProvider => 'Постачальник мовлення в текст';

  @override
  String get speechToTextProviderDesc => 'Виберіть сервіс для транскрипції';

  @override
  String get sttProviderSpeechmatics => 'Speechmatics';

  @override
  String get sttModelSpeed => 'Швидкість';

  @override
  String get whisperModelSizeTiny => 'Крихітна';

  @override
  String get transcriptionLanguage => 'Мова транскрипції';

  @override
  String get transcriptionLanguageDesc => 'Виберіть мову для транскрипції мовлення';

  @override
  String get whisperModel => 'Модель Whisper';

  @override
  String get whisperModelDesc => 'Виберіть модель для транскрипції на пристрої';

  @override
  String get downgradeToFreemiumTitle => 'Перейти на безкоштовний план?';

  @override
  String get downgradeLimitationsHeading => 'Ви зіткнетеся з такими обмеженнями:';

  @override
  String get downgradeLimitBattery => 'У 7 разів більша витрата заряду';

  @override
  String get downgradeLimitQuality => 'На 30% нижча якість розшифровки';

  @override
  String get downgradeLimitDelay => 'Затримка 5–7 секунд';

  @override
  String get downgradeLimitSpeakers => 'Неможливо розпізнати мовців';

  @override
  String get downgradeAnyway => 'Усе одно знизити';

  @override
  String get googleCalendarNotConnected => 'Google Календар не підключено';

  @override
  String get googleCalendarConnectPrompt => 'Підключіть Google Календар, щоб прив’язувати розмови до подій календаря.';

  @override
  String linkedToEvent(String title) {
    return 'Прив’язано до «$title»';
  }

  @override
  String get failedToLinkCalendarEvent => 'Не вдалося прив’язати подію календаря';

  @override
  String get thanksForYourFeedback => 'Дякуємо за ваш відгук!';

  @override
  String get copyMessage => 'Копіювати повідомлення';

  @override
  String get searchSettings => 'Пошук налаштувань';

  @override
  String get errorLoadingAudio => 'Помилка завантаження аудіо';

  @override
  String get rayBanMetaMicPickerTitle => 'Виберіть мікрофон Ray-Ban Meta';

  @override
  String get rayBanMetaMicPickerDescription =>
      'Виберіть Bluetooth-мікрофон окулярів. Музика призупиняється, поки Omi використовує його.';

  @override
  String get rayBanMetaMicPickerEmpty =>
      'Bluetooth-мікрофони не знайдено. Підключіть окуляри в параметрах iPhone і повторіть спробу.';

  @override
  String get rayBanMetaMicPickerLoadError =>
      'Не вдалося завантажити Bluetooth-мікрофони. Перевірте, чи ввімкнено Bluetooth, і повторіть спробу.';

  @override
  String get rayBanMetaMicPickerConnectError =>
      'Не вдалося підключитися до цього мікрофона. Переконайтеся, що його підключено в параметрах iPhone.';

  @override
  String get syncStatusTooOld => 'Занадто старий для синхронізації — Omi не може його прийняти';

  @override
  String get planSheetChooseYourPlan => 'Виберіть план, який вам підходить.';

  @override
  String get availableOnMacMobileWeb => 'Доступно на Mac, мобільному та в вебі';

  @override
  String get popularBadge => 'ПОПУЛЯРНИЙ';

  @override
  String get worksOnDesktop => 'Працює на комп\'ютері';

  @override
  String get noDesktopAccess => 'Не працює на комп\'ютері';

  @override
  String annualBillingSummary(int months, String price) {
    return '$months міс. / $price';
  }

  @override
  String monthsFreeBadge(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count місяця безкоштовно',
      many: '$count місяців безкоштовно',
      few: '$count місяці безкоштовно',
      one: '$count місяць безкоштовно',
    );
    return '$_temp0';
  }

  @override
  String get freemiumLimitsIntro =>
      'Omi безкоштовний, але безкоштовна версія має обмеження, що впливають на ваш досвід:';

  @override
  String get downgradeLimitDelayNotRealTime => 'Затримка 5–7 секунд (не в реальному часі)';

  @override
  String get downgradeToFreemiumAction => 'Перейти на безкоштовну версію';

  @override
  String get getFreeUnlimitedAccess => 'Отримайте Omi Pro безкоштовно';

  @override
  String get shareDataForTraining => 'Поділитися даними для навчання';

  @override
  String get yourRequestUnderReview => 'Ваш запит розглядається';

  @override
  String get accountCutoverUpdateRequiredTitle => 'Потрібне оновлення';

  @override
  String get accountCutoverUpdateRequiredMessage =>
      'Встановіть найновіший додаток Omi, щоб продовжити після міграції облікового запису.';

  @override
  String get accountCutoverMigrationInProgressTitle => 'Триває міграція';

  @override
  String get accountCutoverMigrationInProgressMessage =>
      'Ваш обліковий запис мігрує. Функції продукту призупинено до завершення міграції.';

  @override
  String get accountCutoverMigrationRollbackMessage =>
      'Ваш обліковий запис на обслуговуванні після відкату міграції. Частина новіших даних може бути ізольована.';

  @override
  String get accountCutoverOpenStore => 'Відкрити магазин';

  @override
  String chatScopeAbout(String title) {
    return 'Про: $title';
  }

  @override
  String get askAboutThisConversation => 'Запитати про це';

  @override
  String get sendRawAudioToOmi => 'Надсилати необроблений звук до Omi';

  @override
  String get sendRawAudioToOmiDescription =>
      'Якщо вимкнути цю функцію, копія звуку більше не надсилатиметься в реальному часі разом із розшифровкою від вашого постачальника. Голосові запитання й інші функції й надалі можуть надсилати звук в Omi.';

  @override
  String get findDevice => 'Знайти';

  @override
  String get diagnosticsShareFailed => 'Не вдалося поділитися діагностикою. Спробуйте ще раз.';

  @override
  String get appDisabledTitle => 'Цей застосунок вимкнено, і його не можна встановити.';

  @override
  String get appDisabledWebhookFailures => 'Його endpoint не працював 72 години поспіль, тому доставку зупинено.';

  @override
  String get appDisabledGeneric => 'Його вимкнула Omi.';

  @override
  String get appDisabledOwnerHint =>
      'Спершу виправте endpoint — повторне ввімкнення перевіряє кожну налаштовану URL-адресу.';

  @override
  String get appReEnable => 'Увімкнути знову';

  @override
  String get appReEnableFailedTitle => 'Не вдалося ввімкнути знову';

  @override
  String get appReEnableFailedBody => 'Не вдалося повторно ввімкнути цей застосунок. Спробуйте ще раз.';

  @override
  String appDisabledOn(String date) {
    return 'Вимкнено $date.';
  }

  @override
  String appDisabledLastError(String error) {
    return 'Остання помилка: $error.';
  }

  @override
  String get prerecordedTranscript => 'Попередній запис';

  @override
  String get pendantRecordingSyncBlocked =>
      'Pendant усе ще записує, тому збережене аудіо не можна передати. Натисніть кнопку Pendant, щоб зупинити запис, а потім синхронізуйте знову.';

  @override
  String get pendantFullSyncBlocked =>
      'Пам\'ять Pendant заповнена, і він досі в режимі запису, тому збережене аудіо не можна передати. Натисніть кнопку Pendant, щоб зупинити запис, а потім синхронізуйте знову.';

  @override
  String speechProfileOwnerTitle(String name) {
    return 'Голосовий профіль: $name';
  }

  @override
  String get play => 'Відтворити';

  @override
  String get redo => 'Записати знову';

  @override
  String get answerWithYourVoice => 'Відповідайте голосом:';

  @override
  String get speechProfileTopicLocation => 'Де ви живете?';

  @override
  String get speechProfileTopicWork => 'Ким ви працюєте?';

  @override
  String get speechProfileTopicGoal => 'Яка ваша довгострокова мета?';

  @override
  String get transcriptionNoAudio => 'Транскрипція не отримує аудіо';

  @override
  String get tapPlusToStartRecording => 'Натисніть кнопку запису, щоб почати запис';

  @override
  String get chatBlockTask => 'Завдання';

  @override
  String get chatBlockGoal => 'Ціль';

  @override
  String get chatBlockConversation => 'Розмова';

  @override
  String get chatBlockMemory => 'Спогад';

  @override
  String get chatBlockPerson => 'Людина';

  @override
  String get chatBlockUndone => 'Скасовано';

  @override
  String get chatBlockUndoFailed => 'Не вдалося скасувати цю зміну';

  @override
  String get chatBlockQuestion => 'Питання';

  @override
  String get chatBlockOpenInGoals => 'Відкрити в «Цілях»';

  @override
  String get chatBlockOpenConversation => 'Відкрити розмову';

  @override
  String get chatBlockOpenInMemories => 'Відкрити у «Спогадах»';

  @override
  String get chatBlockUnavailable => 'Більше недоступно';

  @override
  String get chatBlockRecommendedNextSteps => 'Рекомендовані наступні кроки';

  @override
  String get couldNotLoadMemories => 'Не вдалося завантажити спогади';

  @override
  String get couldNotLoadKnowledgeGraph => 'Не вдалося завантажити граф знань';

  @override
  String get speechToTextUnavailableDesc =>
      'Перетворення мовлення на текст зараз недоступне. Перевірте підключення до інтернету та налаштування розпізнавання мовлення на пристрої й спробуйте ще раз.';

  @override
  String get speechProfileEnrollmentPrompt => 'Щоб Omi знав, який голос ваш, говоріть про будь-що приблизно 5 секунд.';

  @override
  String get home => 'Головна';

  @override
  String get failedToUpdateBaselineStatus => 'Не вдалося оновити цей спогад. Спробуйте ще раз.';

  @override
  String get unstarConversation => 'Зняти позначку з розмови';

  @override
  String get moreOptions => 'Інші параметри';

  @override
  String get filterByDate => 'Фільтрувати за датою';

  @override
  String get memoryGraph => 'Граф спогадів';

  @override
  String voiceRecognitionStatus(String status) {
    String _temp0 = intl.Intl.selectLogic(
      status,
      {
        'ready': 'Голос готовий до розпізнавання',
        'saved_sample_awaiting_embedding': 'Зразок збережено; потрібна обробка голосу',
        'not_learned': 'Голос не вивчено',
        'other': 'Стан голосу невідомий',
      },
    );
    return '$_temp0';
  }

  @override
  String get tagSpeakerIncludingLaterSpeech => 'Також позначити пізніше мовлення цього мовця';

  @override
  String get updateSummaryWithNewNames => 'Оновити підсумок з новими іменами';

  @override
  String get syncStatusUnsupportedAudio => 'Не вдалося прочитати аудіо — синхронізація неможлива';

  @override
  String chatStarterPrompt(String kind) {
    String _temp0 = intl.Intl.selectLogic(
      kind,
      {
        'capabilities': 'Що ти можеш для мене зробити?',
        'goal': 'Допоможи мені поставити мету',
        'activity': 'Підсумуй мою нещодавню діяльність',
        'improve': 'Як я можу покращитися?',
        'other': '',
      },
    );
    return '$_temp0';
  }

  @override
  String get nextWeek => 'Наступного тижня';

  @override
  String get clearSearch => 'Очистити пошук';

  @override
  String get filterBySpeaker => 'Фільтр за мовцем';

  @override
  String get notNow => 'Не зараз';

  @override
  String get discard => 'Скасувати';

  @override
  String get keepEditing => 'Продовжити редагування';

  @override
  String get discardChangesTitle => 'Скасувати зміни?';

  @override
  String get discardChangesMessage => 'Незбережені зміни буде втрачено.';

  @override
  String get pause => 'Пауза';

  @override
  String deleteConversationsTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Видалити розмови ($count)?',
      one: 'Видалити 1 розмову?',
    );
    return '$_temp0';
  }

  @override
  String get deleteConversationsMessage =>
      'Пов’язані завдання, аудіо й спогади буде видалено. Написані чи змінені вами спогади залишаться.';

  @override
  String conversationsDeletedCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Видалено розмов: $count',
      one: '1 розмову видалено',
    );
    return '$_temp0';
  }

  @override
  String conversationsMovedCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Переміщено розмов: $count',
      one: '1 розмову переміщено',
    );
    return '$_temp0';
  }

  @override
  String get failedToMoveConversations => 'Не вдалося перемістити розмови';

  @override
  String discardedConversationTitle(String duration) {
    return 'Відхилено · $duration';
  }

  @override
  String get noConversationsHeroMessage =>
      'Тут з\'являються записані розмови. Торкніться кнопки запису на головній, щоб записати першу.';

  @override
  String get conversationMap => 'Мапа розмов';

  @override
  String conversationCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Розмов: $count',
      one: '1 розмова',
    );
    return '$_temp0';
  }

  @override
  String taskCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Завдань: $count',
      one: '1 завдання',
    );
    return '$_temp0';
  }

  @override
  String get skipBack10Seconds => 'Назад на 10 секунд';

  @override
  String get skipForward10Seconds => 'Вперед на 10 секунд';

  @override
  String get failedToShareRecap => 'Не вдалося поділитися підсумком';

  @override
  String get captureOfflineBuffering => 'Офлайн, буферизація';

  @override
  String captureOfflineBufferingFor(int minutes) {
    return 'Офлайн, буферизація · $minutes хв';
  }

  @override
  String get memoryDetailsTitle => 'Спогад';

  @override
  String get editMemoryTitle => 'Редагувати спогад';

  @override
  String get newMemoryTitle => 'Новий спогад';

  @override
  String get memoryReadOnlyHint => 'Цей спогад зберігається як історія і не може бути змінений.';

  @override
  String get openConversation => 'Відкрити розмову';

  @override
  String get memoryGraphTitle => 'Граф спогадів';

  @override
  String get memoryReviewTitle => 'Що я дізнався сьогодні';

  @override
  String get memoryReviewRight => 'Правильно';

  @override
  String get memoryReviewWrong => 'Неправильно';

  @override
  String get memoryReviewFix => 'Виправити';

  @override
  String get memoryReviewConfirmed => 'Підтверджено.';

  @override
  String get memoryReviewDropped => 'Видалено зі спогадів.';

  @override
  String get memoryReviewUpdated => 'Оновлено.';

  @override
  String get memoryReviewSaveFailed => 'Не вдалося зберегти, спробуйте ще раз';

  @override
  String get indentTask => 'Збільшити відступ';

  @override
  String get outdentTask => 'Зменшити відступ';

  @override
  String get goalDeleted => 'Ціль видалено';

  @override
  String get sharedTasksAcceptFailed => 'Не вдалося прийняти ці завдання. Можливо, ви вже прийняли цей доступ.';

  @override
  String get pausePlayback => 'Пауза';

  @override
  String get deleteSample => 'Видалити зразок';

  @override
  String get deletePersonTitle => 'Видалити людину?';

  @override
  String get deletePersonLabel => 'Видалити людину';

  @override
  String get noPeopleYet => 'Поки немає людей';

  @override
  String deleteTasksTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Видалити завдання ($count)?',
      one: 'Видалити 1 завдання?',
    );
    return '$_temp0';
  }

  @override
  String tasksCountLabel(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Завдань: $count',
      one: '1 завдання',
    );
    return '$_temp0';
  }

  @override
  String homeUnresolvedTasks(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Незавершені завдання: $count',
      one: 'У вас 1 незавершене завдання',
    );
    return '$_temp0';
  }

  @override
  String sharedTasksAdded(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'До вашого списку додано завдань: $count',
      one: 'До вашого списку додано 1 завдання',
    );
    return '$_temp0';
  }

  @override
  String sharedTasksAddButton(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Додати завдання ($count)',
      one: 'Додати 1 завдання',
    );
    return '$_temp0';
  }

  @override
  String sharedTasksTitle(String name, int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'завданнями ($count)',
      one: '1 завданням',
    );
    return '$name ділиться $_temp0';
  }

  @override
  String exportedToPlatform(String platform) {
    return 'Експортовано в $platform';
  }

  @override
  String taskDueDate(String date) {
    return 'Термін: $date';
  }

  @override
  String get linkEvent => 'Пов\'язати подію';

  @override
  String get noCalendarEventsNearby => 'Близько цього часу подій у календарі не знайдено.';

  @override
  String get suggestedEvent => 'Рекомендовано';

  @override
  String get openInGoogleCalendar => 'Відкрити в Google Календарі';

  @override
  String get shareWithAttendees => 'Поділитися з учасниками';

  @override
  String get unlinkCalendarEvent => 'Відв\'язати подію календаря';

  @override
  String meetingNotesSubject(String title) {
    return 'Нотатки: $title';
  }

  @override
  String get previousResult => 'Попередній результат';

  @override
  String get nextResult => 'Наступний результат';

  @override
  String get playFromHere => 'Відтворити звідси';

  @override
  String get shareConversationQuestion => 'Поділитися розмовою?';

  @override
  String get conversationTasksEmptyMessage => 'Завдання з цієї розмови з\'являться тут.';

  @override
  String get noPendingTasks => 'Немає незавершених завдань';

  @override
  String nCompleted(int count) {
    return 'Виконано: $count';
  }

  @override
  String get identifySpeaker => 'Указати мовця';

  @override
  String get couldNotLoadCheckout =>
      'Не вдалося завантажити сторінку оплати. Перевірте з\'єднання та спробуйте ще раз.';

  @override
  String get phoneFreeCallLimitReached =>
      'Місячний ліміт безкоштовних дзвінків вичерпано. Він оновиться наступного місяця.';

  @override
  String get couldNotLoadImportHistory => 'Не вдалося завантажити історію імпорту';

  @override
  String get phoneCallButton => 'Зателефонувати';

  @override
  String get searchContacts => 'Пошук контактів';

  @override
  String get phoneContactsAccessTitle => 'Дозволити доступ до контактів';

  @override
  String get phoneSelectCountryTitle => 'Виберіть країну';

  @override
  String get phoneNoVerifiedNumbersTitle => 'Немає підтверджених номерів';

  @override
  String get phoneNoVerifiedNumbersMessage => 'Підтвердьте номер, щоб телефонувати через Omi.';

  @override
  String get phoneDeleteNumberFailed => 'Не вдалося видалити цей номер';

  @override
  String get forgetDeviceConfirmTitle => 'Забути пристрій?';

  @override
  String get forgetDeviceConfirmMessage => 'Omi більше не підключатиметься до цього пристрою.';

  @override
  String get deviceForgottenMessage => 'Пристрій забуто';

  @override
  String get unpairDeviceConfirmTitle => 'Роз’єднати пристрій?';

  @override
  String get rollBack => 'Відкотити';

  @override
  String dataRateKbps(String rate) {
    return '$rate кбіт/с';
  }

  @override
  String get diagnosticsExportTitle => 'Діагностика пристрою Omi';

  @override
  String get diagnosticsFailBadge => 'Збій';

  @override
  String diagnosticsReconnectedIn(String duration) {
    return 'перепідключено за $duration';
  }

  @override
  String timeCompactDays(int count) {
    return '$countд';
  }

  @override
  String durationAgo(String duration) {
    return '$duration тому';
  }

  @override
  String get sttLanguageFollowsPrimary => 'Використовує вашу основну мову';

  @override
  String get creatorPayouts => 'Виплати авторам';

  @override
  String get sttLanguageOverride => 'Змінити';

  @override
  String get sttUsePrimaryLanguage => 'Використовувати основну мову';

  @override
  String sttPrimaryLanguageUnsupported(String language, String fallback) {
    return 'Цей постачальник не підтримує $language, тому використовується $fallback.';
  }

  @override
  String deviceRamBelowMinimum(String ram) {
    return 'Виявлено RAM: $ram ГБ. Рекомендований мінімум: 4 ГБ.';
  }

  @override
  String olderIphoneModelDetected(String model) {
    return 'Виявлена модель: $model (старша за iPhone XS). Розпізнавання на пристрої може бути повільнішим.';
  }

  @override
  String get copyLogs => 'Скопіювати журнали';

  @override
  String get openProviderDocs => 'Відкрити документацію';

  @override
  String get getApiKey => 'Отримати ключ API';

  @override
  String get showApiKey => 'Показати ключ API';

  @override
  String get hideApiKey => 'Приховати ключ API';

  @override
  String removeVocabularyWord(String word) {
    return 'Вилучити $word';
  }

  @override
  String vocabularyWordCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count слів',
      one: '1 слово',
    );
    return '$_temp0';
  }

  @override
  String phoneFreeCallsRemaining(int remaining, int limit) {
    return 'Залишилося $remaining з $limit безкоштовних дзвінків цього місяця';
  }

  @override
  String phoneFreeCallsRemainingWithMax(int remaining, int limit, int minutes) {
    return 'Залишилося $remaining з $limit безкоштовних дзвінків цього місяця · до $minutes хв кожен';
  }

  @override
  String get appCreators => 'Автори застосунків';

  @override
  String get homeScreen => 'Головний екран';

  @override
  String get phoneCalls => 'Телефонні дзвінки';

  @override
  String get vadGate => 'VAD-фільтр';

  @override
  String get vadGateDescription => 'Пропускає тихий звук перед транскрибуванням, щоб зменшити витрати.';

  @override
  String get flashCustomFirmware => 'Прошити власну прошивку';

  @override
  String get flashCustomFirmwareDescription => 'Прошивка власних збірок';

  @override
  String get selectFirmwareZip => 'Виберіть ZIP-файл прошивки';

  @override
  String get customFirmwareWarning =>
      'Стороння прошивка може вивести пристрій з ладу. Переконайтеся, що це коректна збірка прошивки Omi, і не від\'єднуйте пристрій під час оновлення.';

  @override
  String get firmwareFlashed => 'Прошивку встановлено';

  @override
  String get deviceWillRestart => 'Пристрій перезапуститься.';

  @override
  String get exportFailedTryAgain => 'Не вдалося експортувати. Спробуйте ще раз.';

  @override
  String firmwareFlashTarget(String deviceName) {
    return 'Пристрій: $deviceName';
  }

  @override
  String get keepSubscription => 'Зберегти підписку';

  @override
  String get couldNotLoadPage => 'Не вдалося завантажити сторінку. Перевірте з\'єднання та спробуйте ще раз.';

  @override
  String leaveFlowStepOf(int current, int total) {
    return 'Крок $current з $total';
  }

  @override
  String get sharedTasksLinkExpired => 'Ці спільні завдання не знайдено, або термін дії посилання минув.';

  @override
  String get sharedTasksUnknownSender => 'Хтось';

  @override
  String get allow => 'Дозволити';

  @override
  String get permissionAllowed => 'Дозволено';

  @override
  String get permissionBlockedHint => 'Вимкнено в Налаштуваннях. Дозвольте це там, щоб користуватися.';

  @override
  String get useDifferentAccount => 'Використати інший обліковий запис';

  @override
  String onboardingStepOf(int current, int total) {
    return 'Крок $current з $total';
  }

  @override
  String get onboardingCompleteMessage =>
      'Залиште Omi працювати кілька днів. Ваші розмови, спогади та завдання почнуть заповнюватися.';

  @override
  String get cantFindDeviceHint =>
      'Не вдається знайти пристрій? Переконайтеся, що він увімкнений і поруч із телефоном, і шукайте знову.';

  @override
  String get scanAgain => 'Шукати знову';

  @override
  String get howToPair => 'Як підключити';

  @override
  String get contactSupportAction => 'Звернутися до підтримки';

  @override
  String deviceOfflineWakeHint(String deviceName) {
    return '$deviceName не в мережі. Натисніть його кнопку, щоб розбудити, і спробуйте знову.';
  }

  @override
  String batteryLevelSemantics(int level) {
    return 'Акумулятор $level%';
  }

  @override
  String get updateOmiGlassFirmware => 'Оновити прошивку OmiGlass';

  @override
  String get deviceConnecting => 'Підключення…';

  @override
  String get recordOptionsTip => 'Порада: торкніться стрілки на кнопці запису, щоб записати телефонний дзвінок.';

  @override
  String get firmwareUpdateFailedTitle => 'Не вдалося оновити';

  @override
  String get firmwareUpdateFailedMessage =>
      'Оновлення не завершилося. Пристрій і далі має поточну прошивку, ним можна безпечно користуватися. Зарядіть його, тримайте поруч із телефоном і спробуйте знову.';

  @override
  String get firmwareDownloadFailedMessage =>
      'Не вдалося завантажити оновлення, пристрій не змінено. Перевірте підключення до інтернету і спробуйте знову.';

  @override
  String get firmwareBatteryUnavailable =>
      'Рівень заряду батареї поки недоступний. Зачекайте трохи й підключіть пристрій знову, якщо нічого не зміниться.';

  @override
  String firmwareBatteryTooLow(int level) {
    return 'Заряд акумулятора $level%. Перед оновленням зарядіть пристрій щонайменше до 30%.';
  }

  @override
  String get startUpdate => 'Почати оновлення';

  @override
  String get otaNotSupported => 'Цю прошивку не можна оновити через Wi-Fi.';

  @override
  String otaConnectFailed(String deviceName) {
    return 'Не вдалося підключитися до $deviceName. Тримайте пристрій увімкненим і поруч, потім спробуйте знову.';
  }

  @override
  String get otaUpdateUnavailable => 'Це оновлення зараз недоступне. Спробуйте пізніше.';

  @override
  String get otaStarting => 'Запуск оновлення…';

  @override
  String get otaStartFailed => 'Не вдалося почати оновлення. Перевірте назву й пароль Wi-Fi і спробуйте знову.';

  @override
  String otaRebooting(String deviceName) {
    return '$deviceName перезапускається з новою прошивкою.';
  }

  @override
  String get otaUpdateCancelled => 'Оновлення скасовано';

  @override
  String get cancelUpdate => 'Скасувати оновлення';

  @override
  String get otaKeepNearby => 'Під час оновлення тримайте пристрій увімкненим і поруч і не закривайте застосунок.';

  @override
  String get otaWifiConnecting => 'Підключення до Wi-Fi…';

  @override
  String get otaWifiConnected => 'Підключено до Wi-Fi';

  @override
  String get otaWifiFailed => 'Не вдалося підключитися до Wi-Fi. Перевірте назву мережі та пароль.';

  @override
  String get otaDownloadFailed => 'Не вдалося завантажити прошивку. Перевірте підключення до Wi-Fi і спробуйте знову.';

  @override
  String get otaInstallFailed => 'Не вдалося встановити. Пристрій і далі має поточну прошивку.';

  @override
  String otaUpdatedMessage(String deviceName) {
    return '$deviceName оновлено, і він сам перезапуститься.';
  }

  @override
  String get showPassword => 'Показати пароль';

  @override
  String get hidePassword => 'Приховати пароль';

  @override
  String get appNotFoundOrRemoved => 'Цей застосунок більше недоступний';

  @override
  String get startupFailedTitle => 'Не вдалося запустити Omi';

  @override
  String get startupFailedMessage =>
      'Під час запуску Omi щось пішло не так. Перевірте з\'єднання, а потім спробуйте ще раз.';

  @override
  String get startupFailedConfigMessage =>
      'У цій збірці Omi є проблема з конфігурацією. Це не проблема з вашим пристроєм. Зверніться до підтримки та додайте наведені нижче дані.';

  @override
  String get discardRecordingTitle => 'Скасувати запис?';

  @override
  String get discardRecordingMessage =>
      'Ваш голосовий зразок ще не збережено. Якщо ви вийдете зараз, він буде видалений.';

  @override
  String get keepRecording => 'Продовжити запис';

  @override
  String get view => 'Переглянути';

  @override
  String appDataAccessTitle(String appName) {
    return 'Дозволити доступ застосунку $appName?';
  }

  @override
  String appDataAccessMessage(String appName) {
    return '$appName отримуватиме ваші розмови, спогади та записи на сервер свого розробника. Omi не відповідає за те, як там використовуються ці дані.';
  }

  @override
  String appDisabledNamed(String appName) {
    return '$appName вимкнено';
  }

  @override
  String appRatingCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Оцінок: $count',
      one: '1 оцінка',
    );
    return '$_temp0';
  }

  @override
  String previewImageLabel(int index, int total) {
    return 'Знімок екрана $index з $total';
  }

  @override
  String chatWithApp(String appName) {
    return 'Чат із $appName';
  }

  @override
  String appSettingsLabel(String appName) {
    return 'Налаштування $appName';
  }

  @override
  String get appOptions => 'Параметри застосунку';

  @override
  String get cancelSubscriptionKeepAccessMessage => 'Доступ збережеться до кінця поточного розрахункового періоду.';

  @override
  String get chatSendMessage => 'Надіслати повідомлення';

  @override
  String get chatAddAttachment => 'Додати вкладення';

  @override
  String get removeAttachment => 'Вилучити вкладення';

  @override
  String get chatRemoveSelectedText => 'Вилучити цитату';

  @override
  String get chatOfflineHint => 'Немає з\'єднання. Підключіться, щоб надсилати повідомлення.';

  @override
  String get chatReplyFailed => 'Omi не зміг відповісти. Перевірте з\'єднання й повторіть спробу.';

  @override
  String disableAppNamed(String appName) {
    return 'Вимкнути $appName';
  }

  @override
  String get whatWentWrong => 'Що пішло не так?';

  @override
  String get selectAReason => 'Виберіть причину';

  @override
  String get submit => 'Надіслати';

  @override
  String get feedbackReasonTooVerbose => 'Занадто багатослівно';

  @override
  String get feedbackReasonIncorrect => 'Неправильно або вигадано';

  @override
  String get feedbackReasonNotHelpful => 'Некорисно або не на тему';

  @override
  String get feedbackReasonIgnoredInstructions => 'Не виконав інструкції';

  @override
  String get additionalFeedbackOptional => 'Додатковий відгук (необов\'язково)';

  @override
  String get helpful => 'Корисно';

  @override
  String daySummaryForDate(String date) {
    return 'Підсумок дня · $date';
  }

  @override
  String get chatStarterYesterday => 'Що я робив учора?';

  @override
  String get chatStarterDoDifferently => 'Що я можу зробити інакше сьогодні?';

  @override
  String get chatStarterTeachMe => 'Можеш навчити мене чогось нового?';

  @override
  String get thinking => 'Думаю';

  @override
  String get couldNotLoadWhatsNew => 'Не вдалося завантажити новинки';

  @override
  String get githubRepositoryUrl => 'URL репозиторію GitHub';

  @override
  String get githubRepositoryUrlHint => 'Посилання на репозиторій вихідного коду застосунку';

  @override
  String get triggerEvents => 'Події запуску';

  @override
  String get noAppsInCategoryYet => 'У цій категорії ще немає застосунків';

  @override
  String get scopes => 'Області доступу';

  @override
  String get aiAppGeneratorBannerTitle => 'Створіть застосунок за допомогою ШІ одним дотиком';

  @override
  String get refreshManifest => 'Оновити маніфест';

  @override
  String versionLabel(String version) {
    return 'Версія $version';
  }

  @override
  String appUsersCount(int count) {
    return '$count+ користувачів';
  }

  @override
  String get discovery => 'Відкриття';

  @override
  String get chatBlockShowMore => 'Показати більше';

  @override
  String get chatBlockShowLess => 'Показати менше';

  @override
  String get triggerEvent => 'Подія-тригер';

  @override
  String get webhookUrl => 'URL вебхука';

  @override
  String get appHomeUrl => 'URL головної сторінки застосунку';

  @override
  String get authUrl => 'URL автентифікації';

  @override
  String get setupCompletedUrl => 'URL завершення налаштування';

  @override
  String get chatToolsManifestUrl => 'URL маніфесту інструментів чату';

  @override
  String get invalidWebhookUrlError => 'Введіть дійсний URL вебхука';

  @override
  String get githubRepositoryUrlRequired => 'Потрібен URL репозиторію GitHub';

  @override
  String get removeScreenshot => 'Видалити знімок екрана';

  @override
  String get addScreenshot => 'Додати знімок екрана';

  @override
  String get aiGenRegenerateIcon => 'Згенерувати значок знову';

  @override
  String categoryAppCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Застосунків: $count',
      one: '1 застосунок',
    );
    return '$_temp0';
  }

  @override
  String get generateDescription => 'Згенерувати опис';

  @override
  String get selectImageFileTitle => 'Виберіть файл зображення';

  @override
  String get selectThumbnailImageTitle => 'Виберіть мініатюру зображення';

  @override
  String get appIdNotFoundError => 'ID додатку не знайдено';

  @override
  String get manifestRefreshedSuccess => 'Маніфест успішно оновлено';

  @override
  String get manifestRefreshFailed => 'Не вдалося оновити маніфест';

  @override
  String get captureRecordingsSheetTitle => 'Записи цієї розмови';

  @override
  String get captureRecordingSeparate => 'Відокремити…';

  @override
  String get captureRecordingSeparateTitle => 'Відокремити цей запис?';

  @override
  String captureRecordingSeparateMessage(String recording) {
    return '$recording показуватиметься як окрема розмова й більше не групуватиметься з цією подією.';
  }

  @override
  String get captureRecordingSeparateConfirm => 'Відокремити';

  @override
  String get captureRecordingSeparateFailed => 'Не вдалося відокремити. Спробуйте ще раз.';

  @override
  String get captureRecordingOpenFailed => 'Не вдалося відкрити цей запис.';

  @override
  String get captureRecordingViewing => 'Ви переглядаєте цей запис';

  @override
  String captureRecordedBy(String devices) {
    return 'Записано: $devices';
  }

  @override
  String get captureSourceDesktop => 'Комп\'ютер';

  @override
  String get renameConversation => 'Перейменувати';

  @override
  String captureRecordingsCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Записів: $count',
      one: '1 запис',
    );
    return '$_temp0';
  }

  @override
  String get captureSourcePendant => 'Кулон';

  @override
  String get conversationDeveloperTools => 'Інструменти розробника в розмовах';

  @override
  String get conversationDeveloperToolsDescription =>
      'Показувати «Копіювати ID розмови» і «Перевірити промпт» у меню розмови';

  @override
  String participantsSummary(String name, int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'ще $count',
      many: 'ще $count',
      few: 'ще $count',
      one: 'ще 1',
    );
    return '$name + $_temp0';
  }

  @override
  String get recordingAndTranscription => 'Запис і транскрипція';

  @override
  String get notificationsAndDisplay => 'Сповіщення і відображення';

  @override
  String get helpAndAbout => 'Допомога і про програму';

  @override
  String get speakerTagPromptTitle => 'Допоможіть Omi розпізнавати голоси';

  @override
  String get speakerTagPromptIsThisYou => 'Це були ви?';

  @override
  String speakerTagPromptIsThisPerson(String name) {
    return 'Це $name?';
  }

  @override
  String get speakerTagPromptWhoIsThis => 'Хто це?';

  @override
  String get speakerTagPromptThatsMe => 'Це я';

  @override
  String get speakerTagPromptNotMe => 'Не я';

  @override
  String get speakerTagPromptSomeoneNew => 'Хтось новий';

  @override
  String get speakerTagPromptDontKnow => 'Незнайома людина';

  @override
  String get speakerTagPromptNotSure => 'Не впевнений';

  @override
  String get speakerTagPromptPlayClip => 'Відтворити фрагмент';

  @override
  String get speakerTagPromptSaveVoicesTitle => 'Запам’ятовувати голоси людей, яких ви назвали';

  @override
  String get speakerTagPromptSaveVoicesBody =>
      'Omi зберігає короткий зразок голосу, щоб наступного разу впізнати людину. Це можна змінити будь-коли в Налаштуваннях.';

  @override
  String get speakerTagPromptThanks => 'Дякуємо! Omi краще розпізнаватиме голоси.';

  @override
  String get speakerTagPromptNameHint => 'Ім’я';

  @override
  String get speakerTagPromptClipUnavailable => 'Не вдалося відтворити фрагмент';

  @override
  String get speakerTagPromptAnswerFailed => 'Не вдалося зберегти. Спробуйте ще раз.';

  @override
  String get voiceSettingsAskToTag => 'Просити мене позначати голоси';

  @override
  String get voiceSettingsAskToTagSubtitle => 'Час від часу Omi запитує, хто говорив у ваших нещодавніх розмовах';

  @override
  String get voiceSettingsSaveOthersSubtitle =>
      'Коли ви називаєте когось, Omi зберігає короткий зразок голосу, щоб наступного разу впізнати цю людину';

  @override
  String get leaveBlank => 'Залиште порожнім';

  @override
  String get mcpOAuthSetup =>
      'На claude.ai додайте користувацький конектор і вставте URL сервера. Якщо Claude попросить розширений OAuth Client ID, використайте значення нижче і залиште секрет порожнім — ніколи не використовуйте свій MCP API ключ як секрет OAuth.';

  @override
  String get claudeCode => 'Claude Code';

  @override
  String get addToClaudeCodeConfig => 'Додати до ~/.claude.json';

  @override
  String get claudeDesktopConnectorSetup =>
      'На Claude Desktop → Settings → Connectors додайте користувацький конектор і вставте URL сервера. Якщо Claude попросить розширений OAuth Client ID, використайте значення нижче і залиште секрет порожнім — ніколи не використовуйте свій MCP API ключ як секрет OAuth.';

  @override
  String get transcriptionUnavailableRecordingContinues =>
      'Транскрипція недоступна, запис триває на пристрої та буде оброблений пізніше';

  @override
  String transcriptionsPendingFraction(int pending, int total) {
    return 'Транскрипцій у черзі $pending/$total';
  }

  @override
  String get captureSourceCall => 'Дзвінок';

  @override
  String get captureSourcePhoneMic => 'Мікрофон телефона';

  @override
  String captureStatusWithSource(String status, String source) {
    return '$status · $source';
  }

  @override
  String get resume => 'Продовжити';

  @override
  String get finish => 'Завершити';

  @override
  String get pendantPausedResumesWhenYouFinish => 'Кулон на паузі · продовжить після завершення';

  @override
  String get pendantIsListeningTitle => 'Ваш кулон слухає';

  @override
  String get oneSourceAtATime => 'Omi записує лише з одного джерела за раз.';

  @override
  String get recordWithPhoneInstead => 'Записати телефоном замість кулона';

  @override
  String get pendantPausesUntilYouFinish => 'Кулон на паузі до завершення запису';

  @override
  String get pendantPausesDuringCall => 'Кулон на паузі під час дзвінка';

  @override
  String get keepUsingPendant => 'Продовжити з кулоном';

  @override
  String get recordWith => 'Записати через';

  @override
  String get moreWaysToRecord => 'Інші способи запису';

  @override
  String get openCall => 'Відкрити дзвінок';

  @override
  String get captureRecoveryBannerTitle => 'Omi не передає звук';

  @override
  String get phoneRecordingBlockedByPendantBatch => 'Зупиніть Transcribe Later на підвісці перед записом на телефоні.';

  @override
  String get captureNotTranscribing => 'Немає транскрипції';

  @override
  String get captureAudioSavedTranscribesLater => 'Аудіо збережено, транскрипція пізніше';

  @override
  String get captureBannerTryReconnect => 'Спробувати підключити знову';

  @override
  String get captureBannerRetrySync => 'Повторити синхронізацію';

  @override
  String get captureWedgeBleExplanation =>
      'Зв\'язок Bluetooth із вашим Omi перервався, тому звук не потрапляє в застосунок. Omi продовжує запис на пристрої та синхронізується, коли зв\'язок відновиться. Повторна спроба знову встановлює зв\'язок; якщо він і далі не працює, перевірте пристрій у розділі Налаштування > Пристрій.';

  @override
  String get captureConnecting => 'З’єднання…';

  @override
  String get captureNoAudioDetail => 'Кулон підключений, але звук не надходить на ваш телефон';

  @override
  String get captureIngressNeedsReconnect => 'Звук не доходить до застосунку — перепід\'єднайте Omi';

  @override
  String get captureIngressNeedsReconnectExplanation =>
      'Застосунок більше не може отримувати звук із пристрою Omi і не зміг автоматично відновити з\'єднання. Від\'єднайте та знову під\'єднайте пристрій — у налаштуваннях пристрою або вимкнувши та ввімкнувши його. Звук, збережений на пристрої, синхронізується пізніше.';

  @override
  String get captureStillRecording => 'Запис триває';

  @override
  String get captureMicInUseElsewhere => 'Мікрофон зайнятий іншою програмою';

  @override
  String get captureMicInterruptedDetail =>
      'Дзвінок або інша програма зайняли мікрофон, тому Omi зараз не чує. Omi продовжить сам, коли мікрофон звільниться. Усе, що записано до цього, збережено.';

  @override
  String get captureCustomSttUnreachableDetail =>
      'Ваш власний сервіс розпізнавання мовлення недоступний. Omi зберігає аудіо на цьому телефоні й надішле його, коли сервіс запрацює. Нічого не втратиться.';

  @override
  String get captureStarting => 'Запуск…';

  @override
  String get capturePhoneStorageFull => 'Пам’ять телефона заповнена';

  @override
  String get captureStorageAlmostFull => 'Пам’ять майже заповнена';

  @override
  String participantsSummaryUncounted(String name) {
    return '$name та інші';
  }

  @override
  String get deviceOnboardingVoiceReplyTitle => 'Слухайте відповіді Omi';

  @override
  String get deviceOnboardingVoiceReplySample => 'Зрозуміло. Ваша наступна зустріч почнеться за двадцять хвилин.';

  @override
  String get deviceOnboardingAllSetTitle => 'Усе готово';

  @override
  String get deviceOnboardingAllSetSubtitle => 'Торкніться рядка, щоб переглянути або змінити його.';

  @override
  String get deviceOnboardingAllSetSinglePressBadge => '1×';

  @override
  String get deviceOnboardingAllSetDoublePressBadge => '2×';

  @override
  String get deviceOnboardingVoiceReplySubtitle =>
      'Коли ви запитуєте за допомогою кнопки, Omi може прочитати свою відповідь вголос.';

  @override
  String get deviceOnboardingVoiceReplyPreviewIdle => 'Почуй свою останню відповідь';

  @override
  String get deviceOnboardingVoiceReplyPreviewPlaying => 'Відтворення вашої останньої відповіді...';

  @override
  String deviceOnboardingVoiceReplyPreviewThroughDevice(String device) {
    return 'Через $device';
  }

  @override
  String get deviceOnboardingVoiceReplyPreviewThroughPhoneSpeaker => 'Через динамік телефону';

  @override
  String get deviceOnboardingVoiceReplyPreviewThroughCurrentOutput => 'Через поточний аудіовихід';

  @override
  String get deviceOnboardingVoiceReplyOffDescription => 'Відповіді залишаються на екрані. Нічого не говориться.';

  @override
  String get deviceOnboardingVoiceReplyHeadphonesDescription =>
      'Приватний. Розмовляє тільки через AirPods, Bluetooth або дротові навушники.';

  @override
  String get deviceOnboardingVoiceReplyAlwaysDescription =>
      'Використовує динамік телефону, коли навушники не підключені.';

  @override
  String get deviceOnboardingVoiceReplyStatusOff => 'Omi буде мовчати. Відповіді все ще відображаються в додатку.';

  @override
  String deviceOnboardingVoiceReplyStatusHeadphonesConnected(String device) {
    return '$device підключено. Тут говоритиме Omi.';
  }

  @override
  String get deviceOnboardingVoiceReplyStatusHeadphonesDisconnected =>
      'Навушники не підключено. Omi мовчить, доки ви не підключите кілька.';

  @override
  String deviceOnboardingVoiceReplyStatusAlwaysHeadphones(String device) {
    return 'Грає через $device.';
  }

  @override
  String get deviceOnboardingVoiceReplyStatusAlwaysSpeaker => 'Відтворюється вголос через динамік телефону.';

  @override
  String deviceOnboardingVoiceReplySettingsHint(String settings, String voiceResponse) {
    return 'Ви можете будь-коли змінити це в $settings › $voiceResponse';
  }

  @override
  String deviceOnboardingAllSetReplayHint(String settings, String deviceSettings, String deviceTutorial) {
    return 'Повторіть цей тур будь-коли в $settings › $deviceSettings › $deviceTutorial';
  }

  @override
  String get deviceOnboardingVoiceReplyGenericHeadphones => 'Навушники';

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
  String get usageMinutes => 'хвилин';

  @override
  String get usageWords => 'Words';

  @override
  String get usageTasks => 'Завдання';

  @override
  String get usageMonth => 'Цей місяць';

  @override
  String get usageYear => 'Цей рік';

  @override
  String get usageAll => 'За весь час';

  @override
  String get usageNow => 'now';

  @override
  String get usageChatThisMonth => 'Chat this month';

  @override
  String get appearance => 'Вигляд';

  @override
  String get appearanceSystem => 'Система';

  @override
  String get appearanceLight => 'Світла';

  @override
  String get appearanceDark => 'Темна';

  @override
  String get chatDiscardRecording => 'Скасувати';

  @override
  String get voiceQuestionNoSpeech => 'Не вдалося розчути — спробуйте ще раз';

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
  String get feedbackGiveFeedback => 'Надіслати відгук';

  @override
  String get feedbackAllGood => 'Усе добре';

  @override
  String get feedbackChatWithUs => 'Більше деталей? Напишіть нам';

  @override
  String get feedbackReasonSummaryInaccurate => 'Неточно';

  @override
  String get feedbackReasonSummaryIncomplete => 'Неповно';

  @override
  String get feedbackReasonSummaryIrrelevant => 'Не до теми';

  @override
  String get feedbackReasonSummaryWrongContext => 'Не той контекст';

  @override
  String get feedbackReasonSummaryOther => 'Інше';

  @override
  String get feedbackReasonRecordingMissingAudio => 'Немає звуку';

  @override
  String get feedbackReasonRecordingPoorTranscription => 'Погана розшифровка';

  @override
  String get feedbackReasonRecordingWrongSpeaker => 'Не той спікер';

  @override
  String get feedbackReasonRecordingDelayedOrStuck => 'Затримка або зависання';

  @override
  String get feedbackReasonRecordingFragmentedOrDuplicated => 'Фрагментація або дублювання';

  @override
  String get feedbackReasonRecordingOther => 'Інше';

  @override
  String get searchPeople => 'Пошук людей';

  @override
  String addQueryAsNewPerson(String query) {
    return 'Додати «$query» як нову людину';
  }

  @override
  String showAllPeople(int count) {
    return 'Показати всіх людей ($count)';
  }

  @override
  String chatGreeting(String name) {
    return 'Привіт, $name, питай про що завгодно';
  }

  @override
  String get activity => 'Дії';

  @override
  String get places => 'Місця';

  @override
  String get recaps => 'Підсумки';

  @override
  String get recent => 'Нещодавні';

  @override
  String get searchPartialFailure => 'Не вдалося завантажити деякі результати';

  @override
  String get peopleSearchPlaceholder => 'Пошук людей';

  @override
  String get peopleNotHeardYet => 'Ще не чули';

  @override
  String get peopleRecent => 'Нещодавні';

  @override
  String get deletePeopleMessage =>
      'Це видалить зразки їхнього голосу, і скасувати це не можна. Їхні репліки в минулих розмовах стануть безіменними мовцями.';

  @override
  String get personTalkTime => 'Час мовлення';

  @override
  String get personLastHeard => 'Востаннє чули';

  @override
  String deletePeopleTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Видалити людей: $count?',
      one: 'Видалити 1 людину?',
    );
    return '$_temp0';
  }

  @override
  String get peopleFilterNeedsVoice => 'Потрібен голос';

  @override
  String peopleCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Людей: $count',
      one: '1 людина',
    );
    return '$_temp0';
  }

  @override
  String get noMatchingPeople => 'Немає відповідних людей';

  @override
  String get deselectAll => 'Зняти вибір';

  @override
  String get voiceRecognitionSettings => 'Розпізнавання голосу';

  @override
  String get greetingMorning => 'Доброго ранку';

  @override
  String get greetingAfternoon => 'Добрий день';

  @override
  String get greetingEvening => 'Добрий вечір';

  @override
  String greetingWithName(String greeting, String name) {
    return '$greeting, $name';
  }

  @override
  String get whatDoYouWantToKnow => 'Що ви хочете дізнатися?';

  @override
  String get askSuggestDecide => 'Що я вирішив сьогодні?';

  @override
  String get askSuggestOwe => 'Що я ще винен людям?';

  @override
  String get askSuggestNotice => 'Що помітив Omi?';

  @override
  String get pastChats => 'Попередні чати';

  @override
  String get newChat => 'Новий чат';

  @override
  String get startFresh => 'Почати заново';

  @override
  String get noPastChats => 'Тут з\'являться ваші чати з Omi.';

  @override
  String get deleteChatQuestion => 'Видалити цей чат?';

  @override
  String get deleteChatMessage => 'Він назавжди зникне з попередніх чатів.';

  @override
  String get deleteChat => 'Видалити чат';

  @override
  String get appsAskWith => 'Питати Omi з';

  @override
  String conversationsTodayCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count розмов сьогодні.',
      one: '1 розмова сьогодні.',
      zero: 'Сьогодні розмов немає.',
    );
    return '$_temp0';
  }

  @override
  String get meetingScreenshotsTitle => 'Що було на екрані';

  @override
  String get meetingScreenshotFallbackCaption => 'Знімок екрана з цієї зустрічі';

  @override
  String get deleteMeetingScreenshotTitle => 'Видалити знімок екрана?';

  @override
  String get deleteMeetingScreenshotMessage =>
      'Знімок екрана буде видалено з нотатки цієї зустрічі. Цю дію не можна скасувати.';

  @override
  String get conversationSummaryFailed => 'Не вдалося створити підсумок';

  @override
  String get reconnectionsRecent => 'Повторні підключення (останні 7 днів)';

  @override
  String get failedConnections => 'Невдалі підключення';

  @override
  String get failedConnectionsRecent => 'Невдалі підключення (останні 7 днів)';

  @override
  String diagnosticsCountSincePairing(int count) {
    return '$count з моменту спарування';
  }

  @override
  String get peopleFilterLowConfidence => 'Низька впевненість';

  @override
  String get peopleFilterPinned => 'Закріплені';

  @override
  String peoplePinnedCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Закріплено: $count',
      one: 'Закріплено: 1',
    );
    return '$_temp0';
  }

  @override
  String get confidenceConfirmed => 'Підтверджено';

  @override
  String get confidenceLikely => 'Імовірно';

  @override
  String get confidenceUnverified => 'Не підтверджено';

  @override
  String confidenceMeterLabel(String level) {
    return 'Впевненість: $level';
  }

  @override
  String confidenceReasonLabeled(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Ви позначили: $count р.',
      one: 'Ви позначили один раз',
    );
    return '$_temp0';
  }

  @override
  String confidenceReasonPicked(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Обрано в підказках: $count',
      one: 'Обрано в 1 підказці',
    );
    return '$_temp0';
  }

  @override
  String confidenceReasonAutoConfirmed(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Ви підтвердили позначок: $count',
      one: 'Ви підтвердили 1 автоматичну позначку',
    );
    return '$_temp0';
  }

  @override
  String get confidenceReasonAutoOnly => 'Позначено автоматично, ще не підтверджено';

  @override
  String get confidenceReasonNeverConfirmed => 'Ніколи не підтверджено';

  @override
  String get confidenceReasonCorrected => 'Ви виправили його збіг';

  @override
  String get confidenceReasonVoiceReady => 'голос збережено';

  @override
  String get confidenceReasonNeedsVoice => 'ще немає зразка голосу';

  @override
  String get confidenceReasonNotHeard => 'ще не чути';

  @override
  String get confidenceSheetTitle => 'Впевненість';

  @override
  String confidenceSummaryConfirmed(String name) {
    return 'Omi розпізнає голос $name, і ви це підтвердили.';
  }

  @override
  String confidenceSummaryLikely(String name) {
    return 'Omi зазвичай розпізнає голос $name, але ви підтвердили це лише кілька разів.';
  }

  @override
  String confidenceSummaryUnverified(String name) {
    return 'Ви ще не позначили і не підтвердили $name, тож Omi не певен, що знає голос цієї людини.';
  }

  @override
  String get confidenceEvidenceHeader => 'Докази';

  @override
  String evidenceManualLabels(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Ви позначили в розмовах: $count',
      one: 'Ви позначили в 1 розмові',
    );
    return '$_temp0';
  }

  @override
  String evidenceCardConfirms(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '«Так» у підказках: $count',
      one: '«Так» у 1 підказці',
    );
    return '$_temp0';
  }

  @override
  String evidenceCardPicks(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Обрано в підказках: $count',
      one: 'Обрано в 1 підказці',
    );
    return '$_temp0';
  }

  @override
  String evidenceAutoConfirmed(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Ви підтвердили позначок: $count',
      one: 'Ви підтвердили 1 автоматичну позначку',
    );
    return '$_temp0';
  }

  @override
  String evidenceAutoCorrected(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Ви змінили $count автоматичних позначок на іншу людину',
      one: 'Ви змінили 1 автоматичну позначку на іншу людину',
    );
    return '$_temp0';
  }

  @override
  String evidenceAutoUnconfirmed(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Автоматичних позначок ще не підтверджено: $count',
      one: '1 автоматична позначка ще не підтверджена',
    );
    return '$_temp0';
  }

  @override
  String get evidenceVoiceReady => 'Зразок голосу готовий';

  @override
  String get evidenceNoVoice => 'Зразка голосу ще немає';

  @override
  String get evidenceNotHeard => 'Ще не чути в розмовах';

  @override
  String get evidenceNothing => 'Ви ще не позначали і не підтверджували цю людину';

  @override
  String get effectCountsALot => 'Дуже допомагає';

  @override
  String get effectCounts => 'Допомагає';

  @override
  String get effectCountsALittle => 'Трохи допомагає';

  @override
  String get effectBarelyCounts => 'Майже не допомагає';

  @override
  String get effectCountsAgainst => 'Шкодить';

  @override
  String get effectNeeded => 'Потрібно для рівня «Підтверджено»';

  @override
  String get confidenceToReachConfirmed => 'Як досягти рівня «Підтверджено»';

  @override
  String confidenceNextVoice(String name) {
    return 'Omi також потрібен зразок голосу $name. Позначте цю людину, коли увімкнено «Запам’ятовувати голоси».';
  }

  @override
  String confidenceIsConfirmed(String name) {
    return '$name: Підтверджено. Більше нічого робити не потрібно.';
  }

  @override
  String get confidenceFootnote =>
      'Ваші позначки та підтвердження важать найбільше. Автоматичні позначки майже не мають ваги, доки ви їх не підтвердите.';

  @override
  String get personWhyConfidence => 'Чому?';

  @override
  String pinPersonTitle(String name) {
    return 'Закріпити $name';
  }

  @override
  String get pinAction => 'Закріпити';

  @override
  String get unpinAction => 'Відкріпити';

  @override
  String personPinnedToast(String name) {
    return '$name закріплено';
  }

  @override
  String personUnpinnedToast(String name) {
    return '$name відкріплено';
  }

  @override
  String whyConfidenceMenu(String level) {
    return 'Чому $level?';
  }

  @override
  String deletePersonNamedTitle(String name) {
    return 'Видалити $name?';
  }

  @override
  String deletePinnedPersonMessage(String name) {
    return '$name закріплено. Зразки голосу буде видалено, Omi більше не розпізнаватиме цю людину, а в попередніх транскрипціях її буде показано як безіменного мовця. Це не можна скасувати.';
  }

  @override
  String deleteNamedPerson(String name) {
    return 'Видалити $name';
  }

  @override
  String cleanUpUnsureCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Людей, у яких Omi не впевнений: $count',
      one: '1 людина, у якій Omi не впевнений',
    );
    return '$_temp0';
  }

  @override
  String get cleanUpBannerBody =>
      'Здебільшого це хибно розпізнані імена. Перегляньте їх і видаліть ті, що не справжні.';

  @override
  String get reviewAction => 'Переглянути';

  @override
  String get cleanUpTitle => 'Очищення';

  @override
  String cleanUpLead(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          'Omi не впевнений щодо цих людей: $count. Здебільшого це імена, хибно розпізнані в транскрипціях. Зніміть позначку з тих, кого хочете залишити.',
      one: 'Omi не впевнений щодо цієї людини. Зніміть позначку, щоб залишити її.',
    );
    return '$_temp0';
  }

  @override
  String get cleanUpPinnedNote => 'Закріплені люди ніколи не потрапляють в очищення.';

  @override
  String deletePeopleCountAction(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Видалити людей: $count',
      one: 'Видалити 1 людину',
    );
    return '$_temp0';
  }

  @override
  String peopleDeletedToast(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Видалено людей: $count',
      one: 'Видалено 1 людину',
    );
    return '$_temp0';
  }

  @override
  String get cleanUpNothingTitle => 'Нічого очищати';

  @override
  String get cleanUpNothingMessage => 'Наразі Omi не сумнівається ні в кому.';

  @override
  String get selectAllSkipsPinned =>
      '«Вибрати все» пропускає закріплених людей. Видаляйте їх по одному на їхніх сторінках.';

  @override
  String get pinnedNotSelectable => 'Закріплено, вибір недоступний';

  @override
  String get ignoredVoicesTitle => 'Ігноровані голоси';

  @override
  String get ignoredVoicesSubtitle => 'ТБ, подкасти та інші голоси, які ви позначили як «Не людина»';

  @override
  String get ignoredVoicesEmpty => 'Немає ігнорованих голосів';

  @override
  String get restoreAction => 'Відновити';

  @override
  String get voiceRestoredToast => 'Omi може знову запитати про цей голос';

  @override
  String get speakerTagPromptSomeoneElse => 'Хтось інший…';

  @override
  String get speakerTagPromptNotAPerson => 'Не людина';

  @override
  String get speakerTagPromptNotSureAction => 'Не знаю';

  @override
  String get speakerTagPromptThatsMeAction => 'Це я';

  @override
  String get speakerTagPromptClosestVoices => 'Найближчі голоси';

  @override
  String get speakerTagPromptRecentPeople => 'Люди, з якими ви нещодавно спілкувалися';

  @override
  String get voiceMatchClose => 'Близький збіг';

  @override
  String get voiceMatchPossible => 'Можливий збіг';

  @override
  String get voiceMatchWeak => 'Слабкий збіг';

  @override
  String voiceMatchMeterLabel(String level) {
    return 'Збіг голосу: $level';
  }

  @override
  String get speakerTagPromptHintIdentify => 'Ваша відповідь допомагає Omi наступного разу розпізнати цей голос.';

  @override
  String get speakerTagPromptHintOwner => 'Ваша відповідь позначає лише відтворений уривок.';

  @override
  String speakerTagPromptSavedAs(String name) {
    return 'Збережено як $name';
  }

  @override
  String get speakerTagPromptSavedAsYou => 'Збережено як ви';

  @override
  String get speakerTagPromptIgnoredNote => 'Omi більше не питатиме про цей голос';

  @override
  String speakerTagPromptLabeledToast(String name) {
    return 'Позначено як $name';
  }

  @override
  String get speakerTagPromptLabeledYouToast => 'Позначено як ви';

  @override
  String get speakerTagPromptNotAPersonToast => 'Позначено як не людину';

  @override
  String get speakerTagPromptRejectedToast => 'Позначку видалено';

  @override
  String get whoIsItTitle => 'Хто це?';

  @override
  String get newPersonEllipsis => 'Нова людина…';

  @override
  String addNamedPersonAction(String name) {
    return 'Додати «$name»';
  }

  @override
  String get everyoneHeader => 'Усі';

  @override
  String speakerSuggestionChip(String name) {
    return '$name?';
  }

  @override
  String get speakerSuggestionAppliesToSpeaker => 'Застосовується до кожного рядка цього мовця';

  @override
  String get collapseAction => 'Згорнути';

  @override
  String get speakerTagPromptNotMeAction => 'Не я';

  @override
  String confidenceNextLabels(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Позначте їх ще в $count розмовах.',
      one: 'Позначте їх ще в 1 розмові.',
    );
    return '$_temp0';
  }

  @override
  String siriShortcutsSetupHint(String askPhrase, String questionPhrase) {
    return 'Увімкніть Omi у Командах → Siri. Скажіть «$askPhrase» або «$questionPhrase», а потім поставте своє запитання.';
  }

  @override
  String siriShortcutsSearchHint(String searchPhrase) {
    return ' Також можна сказати «$searchPhrase for what I did today».';
  }

  @override
  String get updateOmi => 'Оновити Omi';

  @override
  String updateVersionReady(String version) {
    return 'Версія $version готова';
  }

  @override
  String updateReadyToast(String version) {
    return 'Omi $version готовий';
  }

  @override
  String get updateAvailableTitle => 'Доступне оновлення';

  @override
  String get updateAvailableMessage => 'Нова версія Omi готова: з виправленнями та покращеннями.';

  @override
  String get updateRequiredTitle => 'Потрібне оновлення';

  @override
  String get updateRequiredMessage =>
      'Ця версія Omi більше не підтримується. Оновіть, щоб і далі записувати та синхронізувати.';

  @override
  String get exportingAllData =>
      'Експорт ваших даних… Не закривайте Omi; для великих акаунтів це може тривати кілька хвилин.';

  @override
  String transcriptSpeakerCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Учасників: $count',
      one: '1 учасник',
    );
    return '$_temp0';
  }

  @override
  String get autoRemoveSyncedCopiesTitle => 'Автоматичне видалення синхронізованих копій';

  @override
  String autoRemoveSyncedCopiesDays(int days) {
    return 'Синхронізовані копії видаляються через $days днів';
  }

  @override
  String autoRemoveSyncedCopiesDescription(int days) {
    return 'Видаляє локальні копії через $days днів після синхронізації. Хмарні копії зберігаються.';
  }

  @override
  String speakerLabelLinesLabeled(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Позначено рядків: $count',
      one: 'Позначено 1 рядок',
    );
    return '$_temp0';
  }

  @override
  String speakerLabelVoiceStatus(String state) {
    String _temp0 = intl.Intl.selectLogic(
      state,
      {
        'learned': 'Голос запам’ятано',
        'pending': 'Вивчення голосу…',
        'disabled': 'Збереження голосу вимкнено',
        'other': 'Голос ще не запам’ятано',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerLabelVoiceDetail(String state, String name) {
    String _temp0 = intl.Intl.selectLogic(
      state,
      {
        'learned': 'Omi впізнає $name наступного разу.',
        'pending': 'Це займе кілька секунд.',
        'disabled': 'Увімкніть збереження голосів у налаштуваннях, щоб Omi міг впізнавати $name.',
        'other': 'Omi потрібно більше чіткого мовлення від $name, і він продовжить спроби.',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerLabelEarlierMatches(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Є в попередніх розмовах: $count',
      one: 'Є в 1 попередній розмові',
    );
    return '$_temp0';
  }

  @override
  String speakerLabelText(String part, String name) {
    String _temp0 = intl.Intl.selectLogic(
      part,
      {
        'likely': 'Імовірно',
        'soundsLike': 'Схоже на $name',
        'notPerson': 'Не $name',
        'alsoTitle': 'Це теж $name?',
        'alsoBody': 'Omi знайшов такий самий голос у попередніх розмовах.',
        'confirmed': 'Ви підтвердили цю мітку',
        'other': 'Переглянути',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerLabelTalkTime(String duration) {
    return '$duration цього голосу';
  }

  @override
  String get findDeviceNoneTitle => 'Не вдалося знайти ваш Omi';

  @override
  String get findDeviceNoneMessage => 'Увімкніть його й тримайте поруч із телефоном.';

  @override
  String get startupFailedDetails => 'Подробиці';

  @override
  String get couldNotLoadApiKeys => 'Не вдалося завантажити ключі API.';

  @override
  String get speakerTagPromptNoAction => 'Ні…';

  @override
  String get diagnosticsRightNow => 'Зараз';

  @override
  String get diagnosticsLast7Days => 'Останні 7 днів';

  @override
  String get diagnosticsConnectedFor => 'Підключено';

  @override
  String get diagnosticsVerdictReconnects => 'Перепідключається самостійно';

  @override
  String diagnosticsVerdictReconnectsDetail(String duration) {
    return 'Короткі обриви, щоразу повертається приблизно за $duration';
  }

  @override
  String get diagnosticsVerdictNoDrops => 'Цього тижня обривів не було';

  @override
  String get diagnosticsVerdictTrouble => 'Проблеми з підключенням';

  @override
  String diagnosticsVerdictTroubleDetail(int count) {
    return 'Невдалі підключення за останні 24 години: $count';
  }

  @override
  String get diagnosticsDrops => 'Обриви';

  @override
  String diagnosticsDropsPerHour(int count) {
    return 'приблизно $count на годину';
  }

  @override
  String get diagnosticsLongestGap => 'Найдовша перерва';

  @override
  String diagnosticsSincePairingSummary(int drops, int failed) {
    return 'Від сполучення: $drops повторних підключень, $failed невдалих підключень.';
  }

  @override
  String diagnosticsLastDuration(String duration) {
    return 'Останні $duration';
  }

  @override
  String get chatReplyOffline => 'Не вдалося під\'єднатися. Перевірте з\'єднання та повторіть спробу.';

  @override
  String get chatReplyServerError => 'Щось пішло не так з нашого боку. Спробуйте ще раз.';

  @override
  String get chatReplyTimeout => 'Відповідь забрала забагато часу. Спробуйте ще раз.';

  @override
  String get chatReplyNotSignedIn => 'Ви не ввійшли. Увійдіть і спробуйте ще раз.';

  @override
  String get chatAppsLoadFailed => 'Не вдалося завантажити застосунки чату. Спробуйте ще раз.';

  @override
  String get assistantVoiceSettingsTitle => 'Голос';

  @override
  String get assistantVoice => 'Голос асистента';

  @override
  String get voiceSharedAcrossDevices => 'Ваш вибір голосу спільний для мобільної та комп\'ютерної версій.';

  @override
  String get readChatRepliesAloud => 'Читати відповіді в чаті вголос';

  @override
  String get readChatRepliesAloudDescription => 'Озвучує лише тоді, коли це дозволяє \"Голосова відповідь\".';

  @override
  String get voicePreviewSample => 'Привіт, я Omi. Це мій голос.';

  @override
  String get peopleStatsIncomplete => 'Підрахунки можуть бути неповними.';

  @override
  String get previousDay => 'Попередній день';

  @override
  String get nextDay => 'Наступний день';

  @override
  String noTasksOnDate(Object date) {
    return 'Немає завдань на $date';
  }

  @override
  String get reprocessingConversationProgress => 'Повторна обробка розмови…';

  @override
  String get conversationReprocessed => 'Розмову оновлено';

  @override
  String get loadingTranscript => 'Завантаження транскрипції…';

  @override
  String get transcriptLoadFailed => 'Не вдалося завантажити транскрипцію.';

  @override
  String get processingConversationProgress => 'Обробка розмови…';

  @override
  String get conversationProcessingFailedMessage => 'Не вдалося обробити цю розмову.';

  @override
  String get waitForReprocessing => 'Зачекайте, доки завершиться повторна обробка.';

  @override
  String get unnamedSpeakerLabel => 'Доповідач';

  @override
  String get unresolvedSpeakersNotice => 'Мітки мовців можуть не збігатися між записами в цій розмові.';

  @override
  String get unresolvedSpeakersTitle => 'Про мітки спікерів';

  @override
  String get unresolvedSpeakersMessage =>
      'Omi не змогла розрізнити інші голоси між записами. Торкніться мітки спікера, щоб назвати, хто говорить.';

  @override
  String get nameSpeakerTitle => 'Назвати спікера';

  @override
  String get playbackPreparingAudio => 'Підготовка аудіо…';

  @override
  String get playbackBackToCurrent => 'Назад до поточного';

  @override
  String get playbackAudioUnavailable => 'Аудіо недоступне';

  @override
  String get playbackAudioLoadFailed => 'Не вдалося завантажити аудіо';

  @override
  String get playbackAudioNetworkFailed => 'Перевірте з\'єднання';

  @override
  String get dismiss => 'Приховати';

  @override
  String get showOnLockScreen => 'Показувати на екрані блокування';

  @override
  String get accountDeletionInProgressSignInAgain =>
      'Цей обліковий запис видаляється. Увійдіть з іншим обліковим записом або зачекайте кілька хвилин і спробуйте знову.';

  @override
  String get onboardingSetupTitle => 'Налаштовуємо ваш Omi';

  @override
  String get onboardingSetupSubtitle => 'Дайте Omi хвилинку, щоб підлаштуватися під вас';

  @override
  String get onboardingSetupStepWorkspace => 'Готуємо ваш робочий простір';

  @override
  String get onboardingSetupStepLanguage => 'Налаштовуємо транскрипцію під вашу мову';

  @override
  String get onboardingSetupStepMemory => 'Налаштовуємо вашу пам\'ять';

  @override
  String get onboardingSetupStepDevices => 'Підключаємо ваші пристрої';

  @override
  String get onboardingSetupStepPersonalize => 'Персоналізуємо ваш досвід';

  @override
  String get onboardingRatingPromptTitle => 'Вам подобається Omi?';

  @override
  String get onboardingRatingPromptYes => 'Так';

  @override
  String get onboardingRatingPromptNo => 'Ні';

  @override
  String get partialRecording => 'Частковий запис';

  @override
  String get importTranscriptFiles => 'Файли розшифровок';

  @override
  String get importTranscriptFilesDescription => 'Виберіть розшифровки SRT, VTT або TXT чи ZIP-архів із ними';

  @override
  String get importTooManyAttempts => 'Зараз забагато імпортів. Спробуйте пізніше.';

  @override
  String get importFileTooLarge => 'Цей файл завеликий для імпорту.';

  @override
  String get importUnsupportedFileType => 'Файли цього типу не можна імпортувати.';

  @override
  String get reviewTitle => 'Перегляд';

  @override
  String get reviewEntryTitle => 'Запитання до вас';

  @override
  String reviewRemaining(int count) {
    return 'Залишилося: $count';
  }

  @override
  String get reviewQuestionSpeaker => 'Хто це сказав?';

  @override
  String reviewQuestionSamePerson(String name) {
    return 'Це та сама людина, що й «$name»?';
  }

  @override
  String get reviewSpellingContext => 'Контекст розмови';

  @override
  String get reviewQuestionSpelling => 'Як це пишеться?';

  @override
  String get reviewPlayClip => 'Відтворити фрагмент';

  @override
  String get reviewStopClip => 'Зупинити фрагмент';

  @override
  String get reviewOpenDetailsHint => 'Відкриває подробиці';

  @override
  String get reviewAnswerMe => 'Я';

  @override
  String get reviewAnswerOther => 'Інше';

  @override
  String get reviewAddTask => 'Додати завдання';

  @override
  String get reviewAnswerFailed => 'Не вдалося зберегти відповідь. Спробуйте ще раз.';

  @override
  String reviewAnswersConversations(int count) {
    return 'Ця відповідь позначить розмови: $count';
  }

  @override
  String get reviewUnknownSpeaker => 'Невідомий мовець';

  @override
  String get reviewNewPersonName => 'Ім’я';

  @override
  String get reviewSomeoneElse => 'Хтось інший…';

  @override
  String get reviewConfirm => 'Підтвердити';

  @override
  String reviewConfirmPerson(String name) {
    return 'Підтвердити: $name';
  }

  @override
  String get reviewNotSure => 'Не впевнений';

  @override
  String get reviewOpenConversation => 'Розмова';

  @override
  String get reviewTaskField => 'Завдання';

  @override
  String get reviewDue => 'Строк';

  @override
  String get reviewNoDate => 'Немає';

  @override
  String get reviewProject => 'Проєкт';

  @override
  String get reviewReasonAlreadyDone => 'Уже зроблено';

  @override
  String get reviewReasonNotMine => 'Не моє';

  @override
  String get reviewReasonNotUseful => 'Некорисно';

  @override
  String get reviewYesMerge => 'Так, об’єднати';

  @override
  String reviewConversationCount(int count) {
    return 'Розмови: $count';
  }

  @override
  String get reviewSpellingCustom => 'Ввести вручну';

  @override
  String get reviewLoadFailed => 'Не вдалося завантажити ваші запитання.';

  @override
  String get reviewCaughtUpTitle => 'Нічого відповідати';

  @override
  String get reviewCaughtUpBody => 'Omi запитає тут, лише коли ви йому знадобитесь.';

  @override
  String get reviewRecentChanges => 'Нещодавні зміни';

  @override
  String get reviewChangeAfter => 'Після';

  @override
  String get reviewChangeBefore => 'До';

  @override
  String get reviewChangeRemoved => 'Вилучено з активного списку';

  @override
  String get reviewChangesIntro => 'Що Omi змінив сам за останні 30 днів. Скасуйте все, що виглядає неправильно.';

  @override
  String get reviewChangeUndone => 'Скасовано. Omi не робитиме цього знову сам.';

  @override
  String get reviewChangeFailed => 'Не вдалося оновити цю зміну. Спробуйте ще раз.';

  @override
  String get reviewChangesLoadFailed => 'Не вдалося завантажити нещодавні зміни.';

  @override
  String get reviewNoChangesTitle => 'Змін поки немає';

  @override
  String get reviewNoChangesBody => 'Коли Omi наведе лад у ваших нотатках, зміни з’являться тут.';

  @override
  String get reviewChangesSectionTerms => 'Імена й терміни';

  @override
  String get reviewChangesSectionTitles => 'Назви й підсумки';

  @override
  String get reviewChangesSectionOther => 'Інші зміни';

  @override
  String get reviewChangeUndoAll => 'Скасувати все';

  @override
  String get reviewChangeViewConversation => 'Переглянути розмову';

  @override
  String reviewChangesUndoPartial(int failed, int total) {
    return 'Не вдалося скасувати $failed з $total. Спробуйте ще раз.';
  }

  @override
  String get reviewShowMore => 'Показати більше';

  @override
  String get entityKeptCurrent => 'Актуальність підтримує Omi';

  @override
  String get entityNotRight => 'Неправильно?';

  @override
  String get entityCorrectionTitle => 'Що неправильно?';

  @override
  String get entityCorrectionHint => 'Скажіть Omi, що виправити';

  @override
  String get entityCorrectionSaved => 'Дякуємо. Omi це виправить.';

  @override
  String get entityCorrectionFailed => 'Не вдалося надіслати виправлення. Спробуйте ще раз.';

  @override
  String get entityLoadFailed => 'Не вдалося завантажити цю сторінку.';

  @override
  String get entityProject => 'Проєкт';

  @override
  String get entityProjects => 'Проєкти';

  @override
  String get entityDecisions => 'Рішення';

  @override
  String get entityOpenTasks => 'Відкриті завдання';

  @override
  String get entityOpenThreads => 'Відкриті питання';

  @override
  String entityWaitingOn(String name) {
    return 'Очікування відповіді: $name';
  }

  @override
  String entityDue(String date) {
    return 'Строк: $date';
  }

  @override
  String get entityWhatOmiKnows => 'Що знає Omi';

  @override
  String get entityRecentConversations => 'Нещодавні розмови';

  @override
  String get tasksNoProject => 'Без проєкту';

  @override
  String get tasksGroupByProject => 'Групувати за проєктом';

  @override
  String get tasksGroupByDate => 'Групувати за датою';

  @override
  String get dreamReportTitle => 'Звіт Dream';

  @override
  String get dreamReportLiveBanner =>
      'Dream застосовує ці зміни сам. Скасувати будь-яку з них можна в розділі «Нещодавні зміни».';

  @override
  String get dreamReportRunNow => 'Запустити зараз';

  @override
  String get dreamReportRunLimit => 'Ручні запуски на сьогодні закінчилися';

  @override
  String get dreamReportRunInProgress => 'Запуск уже триває. Повторіть за хвилину.';

  @override
  String get dreamReportRunFailed => 'Не вдалося запустити Dream. Спробуйте ще раз.';

  @override
  String get dreamReportIdle => 'Поки немає нічого нового.';

  @override
  String get dreamReportLoadFailed => 'Не вдалося завантажити звіт Dream.';

  @override
  String get dreamReportEmptyTitle => 'Запусків поки немає';

  @override
  String get dreamReportEmptyBody =>
      'Dream виконує прохід у фоновому режимі, коли накопичується нова активність, або щоразу, коли ви натискаєте «Запустити зараз».';

  @override
  String get dreamReportScheduled => 'За розкладом';

  @override
  String get dreamReportManual => 'Вручну';

  @override
  String dreamReportFailed(String error) {
    return 'Помилка ($error)';
  }

  @override
  String get dreamReportTimedOut => 'Зупинено через ліміт часу';

  @override
  String get dreamReportNothingFound => 'Нічого виправляти';

  @override
  String get dreamReportWouldFix => 'Виправив би';

  @override
  String get dreamReportFixed => 'Виправлено';

  @override
  String get dreamReportWouldAsk => 'Запитав би вас';

  @override
  String get dreamReportWouldSuggestTasks => 'Запропонував би завдання';

  @override
  String get dreamReportLearnedWords => 'Вивчені слова';

  @override
  String get dreamReportDeletedItem => 'Видалений елемент';

  @override
  String dreamReportRunsLeft(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Сьогодні залишилось $count ручні запуски',
      one: 'Сьогодні залишився 1 ручний запуск',
    );
    return '$_temp0';
  }

  @override
  String dreamReportFound(int fixes, int asks) {
    String _temp0 = intl.Intl.pluralLogic(
      fixes,
      locale: localeName,
      other: '$fixes виправлення',
      one: '1 виправлення',
    );
    String _temp1 = intl.Intl.pluralLogic(
      asks,
      locale: localeName,
      other: '$asks пропозиції',
      one: '1 пропозиція',
    );
    return '$_temp0 · $_temp1';
  }

  @override
  String get speakerTagPromptExcerptSaved => 'Відповідь збережено для цього уривка.';

  @override
  String get pinPersonDescription =>
      'Закріплені люди залишаються вгорі вашого списку «Люди» і не видаляються через «Очищення».';

  @override
  String get chatAppsProblemFailed => 'Щось пішло не так. Спробуйте ще раз.';

  @override
  String chatAppsIsConnected(String app) {
    return '$app підключено';
  }

  @override
  String get chatAppsRefreshFailed => 'Не вдалося оновити. Показуємо останні відомі дані.';

  @override
  String chatAppsReadOnlyBanner(String app) {
    return 'Лише для читання. Відповідайте Omi в $app.';
  }

  @override
  String get chatAppsWaitlistConfirmed => 'Дякуємо. WhatsApp з\'явиться тут, коли буде готовий.';

  @override
  String get chatAppsUseTelegramForNow => 'Поки що використати Telegram';

  @override
  String chatAppsCouldNotOpen(String app) {
    return 'Не вдалося відкрити $app. Переконайтеся, що застосунок установлено, і спробуйте ще раз.';
  }

  @override
  String get chatAppsTryPromise => 'Що я вчора пообіцяв Сему?';

  @override
  String get chatAppsDoesSave => 'Зберігає спогади й керує вашими завданнями';

  @override
  String get chatAppsOnTheList => 'У списку';

  @override
  String get chatAppsNoChatsTitle => 'Чатів поки немає';

  @override
  String chatAppsInChannel(String app) {
    return 'У $app';
  }

  @override
  String get chatAppsConnectTelegramMessage =>
      'Omi відкриє Telegram за приватним посиланням, призначеним лише для вас.';

  @override
  String get chatAppsOpenMessages => 'Відкрити Повідомлення';

  @override
  String chatAppsDisconnectTitle(String app) {
    return 'Відключити $app?';
  }

  @override
  String get chatAppsPrivateMemoriesSubtitle =>
      'Здоров\'я, гроші та все, що ви позначили як приватне, не потрапляє в застосунки для чату.';

  @override
  String get chatAppsConnectIMessageMessage =>
      'Надішліть Omi одне повідомлення з номера, який хочете використовувати. Код у ньому прив\'яже цей номер до вашого облікового запису.';

  @override
  String get chatAppsWhatsAppMessage =>
      'Ми працюємо над тим, щоб Omi з\'явився у WhatsApp. Щойно він буде готовий, він з\'явиться тут.';

  @override
  String chatAppsNoChatsMessage(String app) {
    return 'Ваші чати з Omi в $app з\'являться тут.';
  }

  @override
  String get chatAppsViewChats => 'Переглянути чати';

  @override
  String chatAppsDisconnectMessage(String app) {
    return 'Omi припинить відповідати в $app і видалить збережену для нього історію чатів. Повідомлення, що вже є в $app, там і залишаться.';
  }

  @override
  String chatAppsReadOnlyFooter(String app) {
    return 'Ці чати тут лише для читання. Відповідайте в $app.';
  }

  @override
  String get chatAppsAddToContacts => 'Додати Omi до контактів';

  @override
  String get chatAppsProPerkContext => 'Omi пам\'ятає контекст у кожному застосунку';

  @override
  String get chatAppsWhatsAppMeantime =>
      'Telegram та iMessage працюють уже сьогодні, з тими самими спогадами й завданнями.';

  @override
  String get chatAppsComingLater => 'Згодом';

  @override
  String get chatAppsProblemRateLimited => 'Забагато спроб. Зачекайте хвилину й спробуйте ще раз.';

  @override
  String get chatAppsMessage => 'Повідомлення';

  @override
  String chatAppsOpenApp(String app) {
    return 'Відкрити $app';
  }

  @override
  String get chatAppsTelegramSubtitle => 'Налаштування за два дотики';

  @override
  String get chatAppsLoadFailedTitle => 'Не вдалося завантажити застосунки для чату';

  @override
  String get chatAppsInsights => 'Інсайти від Omi';

  @override
  String chatAppsShowInAppOff(String app) {
    return 'Вимкнено: ви бачите їх лише в $app.';
  }

  @override
  String get chatAppsProPerkText => 'Пишіть Omi з Telegram та iMessage';

  @override
  String get chatAppsVoiceNotesSubtitle => 'Надішліть голосову нотатку, і Omi відповість.';

  @override
  String get chatAppsPartOfPro => 'Застосунки для чату входять у Omi Pro';

  @override
  String get chatAppsMessagesApp => 'Повідомлення';

  @override
  String get chatAppsTelegramOtherDevice => 'Telegram на іншому пристрої?';

  @override
  String get chatAppsHeroMessage =>
      'Питайте про свій день, зберігайте спогади й керуйте завданнями з Telegram або iMessage. Ваші чати залишаються в застосунку, яким ви користуєтеся, а Omi пам\'ятає, про що ви говорили, всюди.';

  @override
  String get chatAppsTryRemind => 'Нагадай подзвонити мамі в неділю';

  @override
  String get chatAppsChannelsTitle => 'Застосунки для чату';

  @override
  String get chatAppsDoesAnswer => 'Відповідає на запитання про ваші розмови та спогади';

  @override
  String chatAppsChannelChats(String app) {
    return 'Чати $app';
  }

  @override
  String get chatAppsIncludedWithPro => 'ВХОДИТЬ У OMI PRO';

  @override
  String get chatAppsLink => 'Посилання';

  @override
  String get chatAppsNeverMessagesOthers => 'Ніколи не пише іншим людям замість вас';

  @override
  String get chatAppsNotConnectedTitle => 'Не підключено';

  @override
  String get chatAppsTelegramPrivacyNote =>
      'Ваші чати з Omi також зберігаються в Telegram. Omi відповідає лише вам, ніколи іншим людям, і ви можете відключитися будь-коли.';

  @override
  String get chatAppsProblemOffline => 'Ви офлайн. Перевірте з\'єднання й спробуйте ще раз.';

  @override
  String get chatAppsIMessageSubtitle => 'Пишіть Omi зі свого номера телефону';

  @override
  String get chatAppsPrivateMemories => 'Залишати приватні спогади в застосунку';

  @override
  String get chatAppsConnectTelegramTitle => 'Підключити Telegram';

  @override
  String get chatAppsInsightsSubtitle => 'Дозвольте Omi надсилати вам тут підсумок або інсайт.';

  @override
  String get chatAppsTelegramWaiting => 'Чекаємо, поки ви натиснете «Почати» в Telegram…';

  @override
  String get chatAppsEntrySubtitle => 'Спілкуйтеся з Omi у застосунках, якими ви вже користуєтеся щодня.';

  @override
  String chatAppsConnectedAs(String handle) {
    return 'Підключено як $handle';
  }

  @override
  String get chatAppsProPerkSave => 'Зберігайте спогади й керуйте завданнями просто з чату';

  @override
  String get chatAppsConnectIMessageTitle => 'Напишіть Omi, щоб підключити';

  @override
  String get chatAppsWaitingMessage =>
      'Надішліть повідомлення в застосунку «Повідомлення». Цей екран оновиться, щойно Omi його отримає.';

  @override
  String get chatAppsShowInApp => 'Показувати ці чати в застосунку Omi';

  @override
  String get chatAppsCodeExpiredMessage => 'Отримайте новий код і надішліть його з «Повідомлень».';

  @override
  String get chatAppsNoMessages => 'Немає повідомлень';

  @override
  String get chatAppsHeroTitle => 'Спілкуйтеся з Omi там, де вже спілкуєтеся';

  @override
  String get chatAppsEntryRowSubtitle => 'Telegram, iMessage та інші';

  @override
  String chatAppsCodeExpiresIn(String time) {
    return 'Код спливе через $time';
  }

  @override
  String get chatAppsNotConnectedMessage => 'Цей застосунок для чату відключено.';

  @override
  String get chatAppsRepliesOnlyNote => 'Omi відповідає лише вам. Він ніколи не пише першим.';

  @override
  String chatAppsDisconnectFooter(String app) {
    return 'Після відключення буде видалено історію, яку Omi зберігає для $app.';
  }

  @override
  String chatAppsReplyThereAnytime(String app) {
    return 'Пишіть Omi в $app будь-коли.';
  }

  @override
  String get chatAppsTryAsking => 'Спробуйте запитати';

  @override
  String get chatAppsTelegramStepReturn => 'Поверніться сюди. Ми підтвердимо, що все спрацювало.';

  @override
  String get chatAppsDoesFiles => 'Надсилає й отримує файли, фото та голосові нотатки';

  @override
  String get chatAppsTryWeek => 'Підсумуй мій тиждень у трьох рядках';

  @override
  String chatAppsChannelFooter(String app) {
    return 'Ваші чати $app залишаються в $app. Omi все одно знає, про що ви говорили в застосунку та інших застосунках для чату.';
  }

  @override
  String get chatAppsWhatsAppTitle => 'WhatsApp скоро буде';

  @override
  String get chatAppsCodeExpiredTitle => 'Термін дії коду минув';

  @override
  String get chatAppsProblemUnavailable => 'Застосунки для чату ще недоступні для вашого облікового запису.';

  @override
  String get chatAppsWhatOmiDoes => 'Що Omi робить у застосунках для чату';

  @override
  String get chatAppsVoiceNotes => 'Голосові нотатки';

  @override
  String get chatAppsNotAvailableYet => 'Поки недоступно';

  @override
  String get chatAppsOpenMessagesAgain => 'Відкрити Повідомлення знову';

  @override
  String chatAppsConnectedOn(String date) {
    return 'Підключено $date';
  }

  @override
  String get chatAppsWaitingTitle => 'Чекаємо на ваше повідомлення';

  @override
  String get chatAppsEntryTitle => 'Чат з Omi';

  @override
  String get chatAppsTelegramStepOpen => 'Натисніть «Відкрити Telegram» нижче';

  @override
  String get chatAppsShowInAppOn => 'Увімкнено: вони з\'являються в застосунку Omi як чати лише для читання.';

  @override
  String chatAppsDisconnectChannel(String app) {
    return 'Відключити $app';
  }

  @override
  String get chatAppsTelegramStepStart => 'У чаті з Omi натисніть «Почати»';

  @override
  String get chatAppsLocked => 'Потрібен Omi Pro';

  @override
  String chatAppsIMessageBody(String code) {
    return 'Привіт, Omi, код прив\'язки $code';
  }

  @override
  String chatAppsChatIn(String app) {
    return 'Чат у $app';
  }

  @override
  String get chatAppsContactsApp => 'Контакти';

  @override
  String get chatAppsCodeNote => 'Код діє один раз і спливає за 10 хвилин.';

  @override
  String get chatAppsMoreComing => 'Незабаром з\'являться й інші застосунки.';

  @override
  String get chatAppsInTheMeantime => 'А поки що';

  @override
  String get chatAppsGetNewCode => 'Отримати новий код';

  @override
  String get chatAppsNotifyMe => 'Повідомити мене';

  @override
  String get chatAppsPrefilled => 'Заповнено наперед';

  @override
  String chatAppsTextThisTo(String address) {
    return 'Не відкрилося? Надішліть це на $address';
  }

  @override
  String get chatAppsLinkExpired => 'Термін дії посилання минув. Натисніть «Відкрити Telegram», щоб отримати нове.';

  @override
  String chatAppsIMessageTo(String address) {
    return 'Кому: Omi · $address';
  }

  @override
  String get chatAppsOmiPro => 'OMI PRO';

  @override
  String reviewProposalCloseTask(String task) {
    return 'Позначити «$task» як виконане?';
  }

  @override
  String reviewProposalRetireTask(String task) {
    return 'Видалити завдання «$task»?';
  }

  @override
  String reviewProposalMergePeople(String name, String other) {
    return '«$name» і «$other» — це та сама людина?';
  }

  @override
  String get reviewProposalMergeMemories => 'Об’єднати два дубльовані спогади?';

  @override
  String get reviewProposalMemory => 'Оновити цей спогад?';

  @override
  String reviewProposalEntitySummary(String name) {
    return 'Оновити підсумок для «$name»?';
  }

  @override
  String get reviewProposalGeneric => 'Застосувати це запропоноване виправлення?';

  @override
  String get reviewProposalApply => 'Застосувати';

  @override
  String get reviewProposalSuggested => 'Запропоновано';

  @override
  String get reviewQuestionOutOfDate => 'Це запитання застаріло, тому нічого не змінилося.';

  @override
  String get reviewProposalConflict => 'Це змінилося після пропозиції Dream, тому нічого не застосовано.';

  @override
  String itemLinkListTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count елементів',
      one: '1 елемент',
      zero: 'Немає елементів',
    );
    return '$_temp0';
  }

  @override
  String get paywallRecommended => 'Рекомендовано';

  @override
  String get paywallNoPlans => 'Plans aren\'t available right now. Try again in a minute.';

  @override
  String get paywallOtherPlans => 'Усі плани';

  @override
  String get paywallComparePlans => 'Переглянути плани';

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
  String get firstCaptureOmi => 'У мене є Omi';

  @override
  String get firstCapturePhone => 'This Phone';

  @override
  String get firstCaptureWatch => 'Apple Watch';

  @override
  String get firstCaptureConnectTitle => 'Підключіть свій Omi';

  @override
  String get firstCaptureConnectDescription =>
      'Підключіть свій Omi, і він записуватиме ваші розмови без рук, цілий день.';

  @override
  String get firstCaptureConnect => 'Підключити мій Omi';

  @override
  String get firstCaptureNoDevice => 'У мене ще немає Omi';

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
      'Перевірте, чи ваш Omi заряджений і чи світиться червоним його індикатор. Тримайте його поруч із телефоном і спробуйте ще раз.';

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
  String get paywallOutlineHeadline => 'Більше не пропускайте жодного слова.';

  @override
  String billingRecurringPrice(String price, String interval) {
    String _temp0 = intl.Intl.selectLogic(
      interval,
      {
        'year': '/рік',
        'other': '/місяць',
      },
    );
    return '$price$_temp0';
  }

  @override
  String billingTrialPrice(int days, String price, String interval) {
    String _temp0 = intl.Intl.selectLogic(
      interval,
      {
        'year': '/рік',
        'other': '/місяць',
      },
    );
    return '$days днів безкоштовно, потім $price$_temp0';
  }

  @override
  String get paywallTrialBrand => 'Omi Pro';

  @override
  String get paywallPhoneCallsHeadline => 'Записуйте телефонні дзвінки з Omi';

  @override
  String get paywallTrialHeadline => 'Ось як працює ваша безкоштовна пробна версія.';

  @override
  String get paywallTrialSlideSummariesTitle => 'Необмежені підсумки, завжди відкриті в Pro';

  @override
  String get paywallTrialSlideSummariesBody =>
      'Кожна розмова перетворюється на чіткий підсумок з наступними кроками, щоб нічого не пропустити.';

  @override
  String get paywallTrialSlideTranscriptionTitle => 'Найкраща транскрипція у своєму класі';

  @override
  String get paywallTrialChipDetails => 'Вловлює більше деталей';

  @override
  String get paywallTrialChipSpeakers => 'Розрізняє мовців';

  @override
  String get paywallTrialChipNoise => 'Працює в галасливих приміщеннях';

  @override
  String get paywallTrialChipAccents => 'Розпізнає акценти';

  @override
  String get paywallTrialChipJargon => 'Знає ваш жаргон та імена';

  @override
  String get paywallTrialSlideSpeakersTitle => 'Імена мовців, виявляються автоматично';

  @override
  String get paywallTrialSlideAskTitle => '1 000 запитань на місяць по всіх розмовах';

  @override
  String get paywallTrialBubbleFollowUp => 'Складіть лист-нагадування за результатами цієї зустрічі.';

  @override
  String get paywallTrialBubbleConflicts => 'Чи є якісь розбіжності з тим, що Джон сказав у вівторок?';

  @override
  String get paywallTrialBubbleBlockers => 'Знайдіть усе, що може нас уповільнити.';

  @override
  String get paywallTrialSlideAppsTitle => 'Працює з вашими улюбленими програмами';

  @override
  String get paywallTrialTodayTitle => 'Сьогодні';

  @override
  String get paywallTrialTodayBody => 'Усе в Pro розблоковано.';

  @override
  String paywallTrialFreeDaysTitle(int days) {
    return '+ $days днів безкоштовно';
  }

  @override
  String paywallTrialFreeDaysBody(int days) {
    return '$days днів Omi Pro за наш рахунок.';
  }

  @override
  String paywallTrialInDaysTitle(int days) {
    return 'Через $days днів';
  }

  @override
  String get paywallTrialEndsBody =>
      'Пробний період закінчується. З вас буде стягнуто плату, якщо ви не скасуєте підписку.';

  @override
  String get paywallTrialFeatureModels => 'Найновіші моделі ШІ';

  @override
  String get paywallTrialProofLabel => 'Що кажуть люди';

  @override
  String get paywallTrialFeatureAsk => '1 000 запитань до Omi на місяць';

  @override
  String get paywallTrialBilledMonthly => 'Оплата щомісяця';

  @override
  String get paywallTrialBilledYearly => 'Оплата щорічно';

  @override
  String paywallTrialCta(String price) {
    return 'Почати за $price';
  }

  @override
  String get paywallTrialCodeHint => 'Маєте код Omi Pro? Введіть його на наступному екрані.';

  @override
  String get paywallTrialCancelNote => 'Скасувати будь-коли. Без комісій, без штрафів.';

  @override
  String get paywallMonthlyFallbackTitle => 'Поки не готові на цілий рік?';

  @override
  String paywallMonthlyFallbackTrialBody(int days, String price) {
    return 'Почніть із місячного плану. Ті самі $days днів безкоштовно, потім $price на місяць. Скасувати можна будь-коли.';
  }

  @override
  String get paywallMonthlyFallbackTrialCta => 'Спробувати місячний безкоштовно';

  @override
  String paywallTrialStarted(int days) {
    return 'Ваша $days-денна безкоштовна пробна версія Omi Pro розпочалася.';
  }

  @override
  String get paywallCancelAnytime => 'Скасовуйте будь-коли.';

  @override
  String get connectAnAgent => 'Підключити агента';

  @override
  String syncCardSyncingAmount(String amount) {
    return 'Синхронізація $amount аудіо';
  }

  @override
  String get syncCardSyncingTitle => 'Синхронізація записів';

  @override
  String syncStepDownloadingAmount(String done, String total) {
    return 'Завантаження з Omi · $done із $total';
  }

  @override
  String syncStepUploadingAmount(String done, String total) {
    return 'Завантаження на сервер · $done із $total';
  }

  @override
  String syncCardReadyAmount(String amount) {
    return '$amount готово до синхронізації';
  }

  @override
  String get syncDetailsTitle => 'Відомості про синхронізацію';

  @override
  String get syncDetailsRightNow => 'Зараз';

  @override
  String get syncDetailsYourOmi => 'Ваш Omi';

  @override
  String get syncDetailsTransferSpeed => 'Швидкість передачі';

  @override
  String get syncDetailsWaitingOnOmi => 'Очікує на Omi';

  @override
  String get syncDetailsWaitingOnPhone => 'Очікує на цьому телефоні';

  @override
  String get syncDetailsTranscribing => 'Транскрибування';

  @override
  String get syncDetailsAudioFiles => 'Аудіофайли';

  @override
  String get syncDetailsUploadedFilesAwaitingResults => 'Завантажені файли, що очікують на результати';

  @override
  String get syncDetailsCopy => 'Скопіювати дані для підтримки';

  @override
  String get chatAppsChannelPlanRequired => 'Доступно в Omi Pro';

  @override
  String chatAppsAtCapacity(String app) {
    return '$app заповнено';
  }

  @override
  String get chatAppsJoinWaitlist => 'Приєднатися до списку очікування';

  @override
  String get chatAppsOnWaitlist => 'Ви в списку очікування';

  @override
  String get chatAppsWaitlistJoined => 'Ви в списку очікування. Ми повідомимо, коли з\'явиться місце.';

  @override
  String onboardingActCongratsTitle(String name) {
    return 'Усе готово, $name';
  }

  @override
  String get onboardingActDemoSummary =>
      'Обід із Сем, яка в червні переїжджає до Лісабона. Треба надіслати презентацію команді до пʼятниці й купити молоко дорогою додому.';

  @override
  String get onboardingActDemoTask1 => 'Надіслати презентацію команді до п\'ятниці';

  @override
  String get onboardingActDemoTask2 => 'Купити молоко дорогою додому';

  @override
  String get onboardingActDemoTitle => 'Обід із Сем';

  @override
  String get onboardingActDictateBody => 'Кажіть по-своєму. Решту зробить Omi.';

  @override
  String get onboardingActDictateBodyOmi => 'Просто говоріть. Omi слухає.';

  @override
  String get onboardingActDictateExample =>
      'Щойно пообідав із Сем, у червні вона переїжджає до Лісабона! Нагадай надіслати презентацію команді до п\'ятниці й купити молоко дорогою додому.';

  @override
  String get onboardingActDictateHint => 'Торкніться галочки, коли закінчите';

  @override
  String get onboardingActDictateTitle => 'Розкажіть Omi про свій день';

  @override
  String get onboardingActIntro => 'Спробуймо Omi.';

  @override
  String get onboardingActJustNow => 'Щойно';

  @override
  String get onboardingActMicAllow => 'Дозволити мікрофон';

  @override
  String get onboardingActMicBody => 'Щоб Omi чув вас, коли ви з ним говорите.';

  @override
  String get onboardingActMicFallbackBody => 'Omi ще не передає звук. Поки що скористайтеся телефоном.';

  @override
  String get onboardingActMicTitle => 'Omi потрібен мікрофон';

  @override
  String get onboardingActNoAudioOmi => 'Omi не чути. Перевірте, що він увімкнений і поруч.';

  @override
  String get onboardingActNoAudioPhone => 'Поки вас не чути. Спробуйте говорити трохи голосніше.';

  @override
  String get onboardingActNotesLabel => 'Ваш день коротко';

  @override
  String get onboardingActPhoneMic => 'Мікрофон телефона';

  @override
  String get onboardingActRateTitle => 'Подобається Omi?';

  @override
  String get onboardingActRemembers => 'Omi пам\'ятає, щоб вам не доводилося';

  @override
  String get onboardingActSavedToTasks => 'Збережено у ваші завдання';

  @override
  String get onboardingActTasksLabel => 'Omi помітив ваші справи';

  @override
  String get onboardingActWriting => 'Підсумовуємо…';

  @override
  String get onboardingActYourWords => 'Ось що ви сказали';

  @override
  String get onboardingConnectOmi => 'Підключіть Omi';

  @override
  String get onboardingConnectTapToConnect => 'Торкніться Omi, щоб підключити.';

  @override
  String get waitingRoomTitle => 'Щоб почати, потрібен Omi';

  @override
  String get waitingRoomBody => 'Це невеликий кулон, який ви носите. Він перетворює розмови на підсумки та завдання.';

  @override
  String get waitingRoomOrderedTitle => 'Ваш Omi вже в дорозі';

  @override
  String get waitingRoomOrderedBody =>
      'Коли він прибуде, поверніться сюди й підключіть його. Це займе близько хвилини.';

  @override
  String get waitingRoomArrived => 'Мій Omi прибув';

  @override
  String get waitingRoomStepOrdered => 'Замовлено';

  @override
  String get waitingRoomTrackOrder => 'Відстежити замовлення';

  @override
  String get waitingRoomTrackOrderDetail => 'Увійдіть з поштою, на яку оформлено замовлення';

  @override
  String get onboardingNoOmiYet => 'Ще немає Omi?';

  @override
  String get onboardingOmiNotOrdered => 'Ще не замовлено';

  @override
  String get onboardingOmiOrdered => 'Omi вже замовлено';

  @override
  String get onboardingPermissionTapToFix => 'Торкніться, щоб виправити';

  @override
  String get onTheWayTitle => 'У дорозі';

  @override
  String get onTheWayAlmostReady => 'Майже готово';

  @override
  String onTheWayRecordingCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Записів: $count',
      one: '1 запис',
    );
    return '$_temp0';
  }

  @override
  String get activityEmpty => 'Поки немає активності';

  @override
  String get activityNewSemantics => 'Активність, нові елементи';

  @override
  String get activityLoadFailed => 'Не вдалося завантажити всю активність';

  @override
  String get activityNewItem => 'Нове';

  @override
  String get activityNeedsAttention => 'Потребує уваги';

  @override
  String get activityRetryAll => 'Повторити все';

  @override
  String get activityAttentionStorageUnknownTitle => 'Не вдалося перевірити памʼять';

  @override
  String get activityAttentionStorageSubtitle => 'Записи призупинено';

  @override
  String get activityAttentionUploadStalledTitle => 'Завантаження зупинилося';

  @override
  String activityAttentionUploadRecordings(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Очікують $count записи',
      one: 'Очікує 1 запис',
    );
    return '$_temp0';
  }

  @override
  String get attentionRerunNotes => 'Створити нотатки знову';

  @override
  String get attentionSummaryFailed => 'Не вдалося підсумувати цю розмову';

  @override
  String get activityAttentionSemantics => 'Активність, потребує уваги';

  @override
  String connectAgentLastUsed(String time) {
    return 'Востаннє використано: $time';
  }

  @override
  String get connectAgentDevelopers => 'Ключі MCP і API для розробників';

  @override
  String get connectAgentLoadFailed => 'Не вдалося завантажити ваші підключення.';

  @override
  String get connectAgentActionFailed => 'Щось пішло не так. Спробуйте ще раз.';

  @override
  String get connectChatGptTitle => 'Підключити ChatGPT';

  @override
  String get connectChatGptStepApprove => 'Натисніть «Підключити», потім увійдіть в Omi';

  @override
  String get connectChatGptStepSend => 'Надішліть повідомлення, яке ми набрали за вас';

  @override
  String get openChatGpt => 'Відкрити ChatGPT';

  @override
  String get chatGptConnectedEverywhere => 'Підключено на телефоні та комп\'ютері';

  @override
  String get tryAskingChatGpt => 'Спробуйте запитати ChatGPT';

  @override
  String get tryAskingChatGptFooter => 'Торкніться питання, щоб відкрити ChatGPT із уже введеним текстом.';

  @override
  String get chatGptExampleMeetings => 'Про що я домовився на вчорашніх зустрічах?';

  @override
  String get chatGptExampleTasks => 'Перетвори мої відкриті завдання в Omi на план на цей тиждень.';

  @override
  String get chatGptExampleGoals => 'Що Omi знає про мої цілі?';

  @override
  String get disconnectChatGpt => 'Відключити ChatGPT';

  @override
  String get disconnectChatGptQuestion => 'Відключити ChatGPT?';

  @override
  String get disconnectChatGptMessage => 'ChatGPT більше не зможе читати ваші спогади, бесіди й завдання в Omi.';

  @override
  String connectAgentNamed(String name) {
    return 'Підключити $name';
  }

  @override
  String connectAgentKeyCreated(String name) {
    return 'Ключ «$name» створено';
  }

  @override
  String get connectAgentPrepareFailed => 'Не вдалося створити ключ. Перевірте підключення й спробуйте ще раз.';

  @override
  String get copyPrompt => 'Скопіювати запит';

  @override
  String revokeAgentKeyQuestion(String name) {
    return 'Відкликати ключ $name?';
  }

  @override
  String revokeAgentKeyMessage(String name) {
    return '$name одразу втратить доступ до вашої пам\'яті Omi.';
  }

  @override
  String get reconnect => 'Підключити знову';

  @override
  String get chatGptNeedsReconnect => 'Потрібен додатковий доступ. Підключіть знову, щоб виправити.';

  @override
  String get summaryNotSummarizedYet => 'Ще не підсумовано';

  @override
  String get summaryEmptyStateBody => 'Omi може перетворити цю розмову на огляд, ключові моменти та завдання.';

  @override
  String get summaryWithOmi => 'Підсумувати з Omi';

  @override
  String summaryWithTemplate(String name) {
    return 'Підсумувати з $name';
  }

  @override
  String get summaryUseDifferentTemplate => 'Вибрати інший шаблон';

  @override
  String get summaryFromTheTranscript => 'З транскрипції';

  @override
  String get summaryReadFullTranscript => 'Читати повну транскрипцію';

  @override
  String get summarySheetTitle => 'Підсумувати за допомогою';

  @override
  String get summaryOmiTemplateSubtitle => 'Огляд, ключові моменти та завдання';

  @override
  String get summaryYourTemplates => 'Ваші шаблони';

  @override
  String get summarySuggestedTemplates => 'Рекомендовані для цієї розмови';

  @override
  String get summaryBrowseTemplates => 'Переглянути шаблони';

  @override
  String get summaryCreateYourOwn => 'Створити власний';

  @override
  String get summaryUseForNewConversations => 'Зробити типовим';

  @override
  String get summaryTemplatesLoadFailed => 'Не вдалося завантажити ваші шаблони. Omi і далі працює.';

  @override
  String get summaryNoTemplatesYet => 'Ви ще не додали жодного шаблону. Перегляньте кілька або створіть власний.';

  @override
  String summarySummarizingWith(String name) {
    return 'Підсумовування з $name…';
  }

  @override
  String summaryTemplateFailedTitle(String name) {
    return '$name не вдалося завершити';
  }

  @override
  String get summaryTemplateFailedBody => 'Шаблон не повернув підсумок для цієї розмови.';

  @override
  String get summaryWithOmiInstead => 'Натомість підсумувати з Omi';

  @override
  String get summaryBusyTitle => 'Ще обробляється';

  @override
  String get summaryBusyBody => 'Omi вже працює над цією розмовою. Підсумок з\'явиться тут, щойно буде готовий.';

  @override
  String get summaryTranscriptionPendingTitle => 'Ще не транскрибовано';

  @override
  String get summaryTranscriptionPendingBody => 'Підсумок з\'явиться, щойно буде готова транскрипція.';

  @override
  String get summaryCheckAgain => 'Перевірити знову';

  @override
  String get summaryLimitTitle => 'Досягнуто ліміту підсумків';

  @override
  String get summaryLimitBody => 'За останню годину ви кілька разів повторно створили підсумки. Спробуйте пізніше.';

  @override
  String get summaryFailedTitle => 'Не вдалося підсумувати';

  @override
  String get summaryProviderQuota => 'Поповніть баланс облікового запису в постачальника ШІ або перевірте квоту.';

  @override
  String get summaryProviderRateLimit => 'Ваш постачальник ШІ обмежує частоту запитів. Спробуйте пізніше.';

  @override
  String get summaryProviderInvalidKey => 'Оновіть ключ API постачальника ШІ в налаштуваннях.';

  @override
  String get summaryFailedBody => 'Під час підсумовування цієї розмови сталася помилка.';

  @override
  String get noContentToDisplay => 'Немає вмісту для відображення';

  @override
  String get processingTakingLonger => 'Ще обробляється — це триває довше, ніж зазвичай.';

  @override
  String get onDeviceAtCapTitle => 'Ви досягли ліміту цього місяця';

  @override
  String get onDeviceAtCapBody => 'Omi і далі записує. Виберіть, як транскрибувати решту місяця.';

  @override
  String onDeviceLiveHoursReturn(String date) {
    return 'Використання скидається $date.';
  }

  @override
  String get onDeviceTranscribeOnPhone => 'Транскрибувати на цьому телефоні';

  @override
  String get onDeviceIncluded => 'Включено';

  @override
  String get onDeviceOptionChargingBody => 'Працює, поки телефон заряджається.';

  @override
  String get onDeviceUpgradeBody => 'Перейдіть на Omi Pro для розділення мовців і вищої точності';

  @override
  String get onDeviceAtCapFooter =>
      'Нічого не втратиться в будь-якому разі. Це можна змінити в Налаштування › Транскрипція.';

  @override
  String onDeviceStepOf(int step, int total) {
    return 'Крок $step з $total';
  }

  @override
  String get onDeviceSetupBody =>
      'Omi один раз завантажує мовну модель. Після цього записи перетворюються на текст прямо тут і не зараховуються до використання.';

  @override
  String get onDeviceSpeechModel => 'Мовна модель';

  @override
  String onDeviceMegabytes(String size) {
    return '$size МБ';
  }

  @override
  String onDeviceDownloadingWifi(int percent) {
    return 'Завантаження через Wi-Fi · $percent%';
  }

  @override
  String onDeviceDownloadingPercent(int percent) {
    return 'Завантаження · $percent%';
  }

  @override
  String onDeviceTimeLeft(String time) {
    return 'Залишилося близько $time';
  }

  @override
  String get onDeviceWaitingForWifi => 'Очікування Wi-Fi';

  @override
  String get onDeviceDownloadFailed => 'Завантаження не завершено';

  @override
  String get onDeviceModelNotDownloaded => 'Не завантажено';

  @override
  String onDeviceModelInstalled(String size) {
    return 'Встановлено · $size';
  }

  @override
  String get onDeviceModelUnsupported => 'Поки недоступно на цьому телефоні';

  @override
  String get onDeviceSetupKeepRecording => 'Записуйте далі, поки триває завантаження. Ніщо на це не чекає.';

  @override
  String get onDeviceSetupAudioStays => 'Аудіо залишається на телефоні, доки його не транскрибовано.';

  @override
  String get onDeviceWifiOnly => 'Завантажувати лише через Wi-Fi';

  @override
  String get onDeviceDownloadModel => 'Завантажити мовну модель';

  @override
  String get onDeviceScheduleTitle => 'Коли транскрибувати';

  @override
  String get onDeviceScheduleHeadline => 'Коли Omi має транскрибувати?';

  @override
  String get onDeviceScheduleBody => 'Це можна змінити будь-коли.';

  @override
  String get onDeviceScheduleCharging => 'Під час заряджання';

  @override
  String get onDeviceScheduleChargingBody => 'Розшифровки з’являються після підключення до зарядки, зазвичай уночі.';

  @override
  String get onDeviceBatteryAlmostNone => 'Батарея: майже не витрачається';

  @override
  String get onDeviceScheduleHours => 'Раз на кілька годин';

  @override
  String get onDeviceScheduleHoursBody =>
      'Надолужує короткими сеансами від батареї, тож розшифровки рідко відстають більш ніж на кілька годин.';

  @override
  String onDeviceBatteryPerDay(int percent) {
    return 'Батарея: близько $percent% на день';
  }

  @override
  String get onDeviceScheduleLive => 'Під час розмови';

  @override
  String get onDeviceScheduleLiveBody => 'Регулярно транскрибує, поки Omi відкрито.';

  @override
  String onDeviceBatteryPerHour(int percent) {
    return 'Батарея: близько $percent% за годину розмови';
  }

  @override
  String onDeviceQueueWaiting(String duration) {
    return '$duration очікує на транскрипцію';
  }

  @override
  String get onDeviceQueueChargingBody =>
      'Вони будуть готові після підключення телефона до зарядки. Запис триває як звичайно.';

  @override
  String get onDeviceQueueHoursBody => 'Omi надолужує раз на кілька годин. Запис триває як звичайно.';

  @override
  String get onDeviceQueueLowBatteryBody => 'Очікування зарядки, бо батарея розряджається. Запис триває як звичайно.';

  @override
  String get onDeviceTranscribeNow => 'Транскрибувати зараз';

  @override
  String get onDeviceUsesBattery => 'Витрачає батарею';

  @override
  String get onDeviceTranscribing => 'Транскрибування…';

  @override
  String get onDeviceWaitingForCharger => 'Очікування зарядки';

  @override
  String get onDeviceWaitingToTranscribe => 'Очікує на транскрипцію';

  @override
  String get onDeviceWaitingForSetup => 'Збережено, очікує налаштування';

  @override
  String get onDeviceTranscribedOnIphone => 'Транскрибовано на цьому iPhone';

  @override
  String get onDeviceTranscribedOnPhone => 'Транскрибовано на цьому телефоні';

  @override
  String get onDeviceTranscribedSummarizedOnIphone => 'Транскрибовано й підсумовано на цьому iPhone';

  @override
  String get onDeviceSummarizedByCloud => 'Підсумовано Omi Cloud';

  @override
  String get onDeviceWhyPhoneTitle => 'Чому це зроблено на вашому телефоні';

  @override
  String get onDeviceWhyLiveHoursUsed => 'Ви досягли ліміту цього місяця, тож Omi транскрибував це на вашому телефоні.';

  @override
  String get onDeviceWhySavingLiveHours => 'Ви обрали транскрипцію на цьому телефоні, щоб економити використання.';

  @override
  String get onDeviceWhySummaryOnPhone => 'Резюме також створено на цьому iPhone.';

  @override
  String get onDeviceWhyNoSummary => 'Резюме для розшифровок, створених на телефоні, вимкнено, тому резюме немає.';

  @override
  String get onDeviceWhyCloudTitle => 'Чому це резюме створив Omi Cloud';

  @override
  String get onDeviceWhyCloudIphone =>
      'Цей iPhone не може самостійно створювати резюме (для цього потрібен iPhone 15 Pro або новіший). Розшифровку створено на вашому телефоні, а в Omi для резюме надіслано лише її текст. Це не зараховується до використання.';

  @override
  String get onDeviceWhyCloudPhone =>
      'Цей телефон не може самостійно створювати резюме. Розшифровку створено на вашому телефоні, а в Omi для резюме надіслано лише її текст. Це не зараховується до використання.';

  @override
  String get onDeviceRedoWithCloud => 'Повторити в Omi Cloud';

  @override
  String get onDeviceRedoHint => 'Перейдіть на Omi Pro для розділення мовців і вищої точності';

  @override
  String get onDeviceKeepEverything => 'Без резюме для розшифровок, створених на телефоні';

  @override
  String get onDeviceKeepEverythingSubtitle =>
      'Для розшифровок на телефоні резюме не створюються автоматично. Omi все одно може отримувати звук під час розшифровки в реальному часі й хмарної синхронізації, а текст під час чату, редагування або після вимкнення цього налаштування.';

  @override
  String get onDeviceAfterLiveHours => 'Коли ви досягнете ліміту';

  @override
  String get onDeviceWhen => 'Коли';

  @override
  String get onDeviceSummaries => 'Резюме';

  @override
  String get onDeviceSummariesOnIphone => 'На цьому iPhone';

  @override
  String get onDeviceSummariesCloud => 'В Omi Cloud';

  @override
  String get onDeviceSaveLiveHours => 'Завжди транскрибувати на цьому телефоні';

  @override
  String get onDeviceSaveLiveHoursSubtitle => 'Економить використання. Без позначок мовців.';

  @override
  String get onDeviceOnThisPhone => 'На цьому телефоні';

  @override
  String get onDeviceAudioWaiting => 'Аудіо, що очікує на телефоні';

  @override
  String get onDeviceRemoveModel => 'Видалити мовну модель';

  @override
  String get onDeviceRemoveModelTitle => 'Видалити мовну модель?';

  @override
  String get onDeviceRemoveModelMessage =>
      'Записи чекатимуть на цьому телефоні, доки ви не завантажите його знову або використання не скинеться.';

  @override
  String get onDeviceRemove => 'Видалити';

  @override
  String get onDeviceFinishSetupTitle => 'Завершіть налаштування, щоб побачити розшифровки';

  @override
  String get onDeviceFinishSetupBody =>
      'Ви досягли ліміту цього місяця. Omi досі записує й зберігає аудіо на вашому телефоні. Завантажте мовну модель, і вона надолужить.';

  @override
  String onDeviceDownloadSize(String size) {
    return 'Завантаження $size';
  }

  @override
  String get onDeviceUnsupportedBody =>
      'Цей телефон ще не може запустити мовну модель. Аудіо лишається збереженим, доки використання не скинеться або ви не оновите план.';

  @override
  String get onDeviceEntrySubtitle => 'Коли досягнете ліміту, транскрибуйте на цьому телефоні';

  @override
  String onDeviceMeterLineShort(int percent, String reset) {
    return '$percent% використано · $reset';
  }

  @override
  String onDeviceMeterLineHours(int percent, int hours, String reset) {
    return '$percent% використано · залишилося близько $hours годин запису · $reset';
  }

  @override
  String get onDeviceGetMoreUsage => 'Отримати більше використання';

  @override
  String onDeviceGettingSpeechReady(int percent) {
    return 'Підготовка мовлення · $percent%';
  }

  @override
  String heldAudioRecordingTitle(String time) {
    return 'Запис, $time';
  }

  @override
  String heldAudioRecordingSubtitle(String duration) {
    return '$duration · Очікує розшифрування';
  }

  @override
  String get heldAudioLiveTitle => 'Хмарне розшифрування призупинено';

  @override
  String get heldAudioLiveBody => 'Ви досягли ліміту цього місяця. Omi продовжує запис.';

  @override
  String heldAudioRecordedSinceLimit(int minutes) {
    return '$minutes хв записано після ліміту';
  }

  @override
  String heldAudioWaiting(String duration) {
    return '$duration в очікуванні';
  }

  @override
  String heldAudioCardTitle(String duration) {
    return '$duration очікує на транскрипцію';
  }

  @override
  String heldAudioAndMore(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'і ще $count',
      one: 'і ще 1',
    );
    return '$_temp0';
  }

  @override
  String get heldAudioRecovering => 'Транскрибуємо ваші записи в очікуванні';

  @override
  String get processingPaused => 'Обробку призупинено. Ви досягли ліміту на цей місяць.';

  @override
  String get processingStored => 'Ваші записи збережено на потім.';

  @override
  String processingEstimate(String duration, String percent) {
    return '$duration, $percent% часу цього місяця.';
  }

  @override
  String get processingNewestFirst =>
      'Спочатку обробимо найновіші записи в межах доступного ліміту. Решта залишаться в очікуванні.';

  @override
  String get processingProgress => 'Обробка записів в очікуванні…';

  @override
  String get waitingForTranscriptionAllowance => 'Очікуємо на доступну квоту транскрибування';

  @override
  String get processingDeferred => 'Очікує на обробку';

  @override
  String processingCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count розмов в очікуванні',
      one: '1 розмова в очікуванні',
    );
    return '$_temp0';
  }

  @override
  String playbackPartialAudioSaved(String saved, String total) {
    return 'Збережено $saved з $total аудіо';
  }

  @override
  String get activityAttentionLinkStalledSubtitle => 'Omi продовжує запис';

  @override
  String get episodeNow => 'Зараз';

  @override
  String episodeLiveFor(String duration) {
    return 'Наживо · $duration';
  }

  @override
  String episodeMomentsCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count моментів',
      one: '1 момент',
    );
    return '$_temp0';
  }

  @override
  String get episodeMoments => 'Моменти';

  @override
  String get episodeFollowUps => 'Наступні кроки';

  @override
  String get episodeOpenTranscript => 'Відкрити розшифровку';

  @override
  String get episodeSoFar => 'Поки що';

  @override
  String get episodeUpdatedJustNow => 'Оновлено щойно · повні нотатки наприкінці';

  @override
  String episodeUpdatedMinutesAgo(int minutes) {
    return 'Оновлено $minutes хв тому · повні нотатки наприкінці';
  }

  @override
  String get episodeNotesUnavailable => 'Поточні нотатки не оновлюються. Поки перегляньте розшифровку.';

  @override
  String episodeCaptureFor(String duration) {
    return 'Запис · $duration';
  }

  @override
  String get episodePrevious => 'Попередній епізод';

  @override
  String captureChunksPending(int pending) {
    return 'Фрагменти в очікуванні: $pending';
  }

  @override
  String get episodeNotesSoon => 'Нотатки з’являться після перших хвилин розмови.';

  @override
  String get episodeWrapUpNow => 'Завершити зараз';

  @override
  String get episodeWrapsUpHint => 'Omi завершить це, коли ви перейдете до іншого';

  @override
  String episodeTaskCaptured(String text) {
    return 'Помічено завдання: $text';
  }

  @override
  String episodeReminderCaptured(String text) {
    return 'Помічено нагадування: $text';
  }

  @override
  String episodeTaskSaved(String text) {
    return 'Завдання збережено: $text';
  }

  @override
  String episodeAddingFromOmi(String duration) {
    return 'додається $duration з вашого Omi';
  }

  @override
  String get episodeListeningNow => 'Слухає зараз';

  @override
  String get deviceHeardToday => 'Почуто сьогодні';

  @override
  String get deviceToSync => 'до синхронізації';

  @override
  String get deviceRightNow => 'Просто зараз';

  @override
  String deviceLiveEpisode(String duration) {
    return 'Епізод наживо · $duration';
  }

  @override
  String get deviceCatchingUp => 'Наздоганяє';

  @override
  String deviceCatchingUpProgress(int done, int total) {
    return '$done з $total хв';
  }

  @override
  String get deviceControls => 'Керування';

  @override
  String homeBackgroundLine(String items) {
    return 'Також: $items';
  }

  @override
  String get deviceOnboardingPressButtonTitle => 'Натисніть кнопку на Omi';

  @override
  String get deviceOnboardingPressButtonSubtitle => 'Одне коротке натискання. Потім запитайте будь-що.';

  @override
  String get deviceOnboardingAskNowTitle => 'Поставте запитання';

  @override
  String get deviceOnboardingAskNowSubtitle => 'Скажіть уголос. Omi слухає.';

  @override
  String get deviceOnboardingPressAgainHint => 'Готово? Натисніть кнопку ще раз, щоб надіслати.';

  @override
  String trialUpsellTitle(int days) {
    return 'Спробуйте Omi Pro безкоштовно $days днів';
  }

  @override
  String get trialUpsellCardNote => 'Щоб почати, додайте картку. Сьогодні ви нічого не платите.';

  @override
  String trialUpsellRenewalTerms(int days) {
    return 'Через $days днів почнеться платний план за ціною нижче, якщо ви не скасуєте раніше. Скасувати можна в «Налаштування > План та використання».';
  }

  @override
  String trialUpsellClaim(int days) {
    return 'Отримати $days днів пробно';
  }

  @override
  String settingsUpgradeTrialSubtitle(int days) {
    return 'Почніть безкоштовний період на $days днів';
  }

  @override
  String get pairingPowerOnTitle => 'Увімкніть свій Omi';

  @override
  String get pairingPowerOnSubtitle => 'Натисніть кнопку один раз і тримайте поруч із телефоном.';

  @override
  String get walkthroughBackgroundRecordingNote => 'Готово. Omi продовжить записувати ваші розмови у фоні.';

  @override
  String get noThanks => 'Ні, дякую';

  @override
  String get recapInTheBackground => 'У фоні';

  @override
  String retentionOfferAccept(int percent) {
    return 'Залишитися зі знижкою $percent%';
  }

  @override
  String retentionOfferBody(String price, int months) {
    return 'Залишайтеся і платіть $price на місяць наступні $months місяці.';
  }

  @override
  String retentionOfferApplied(int percent, int months) {
    return 'Готово. Знижка $percent% на наступні $months місяці.';
  }

  @override
  String get othersSpeakerLabel => 'Інші';

  @override
  String get livePreviewListening => 'Listening… words appear here as you speak.';

  @override
  String get livePreviewStarting => 'Starting live preview…';

  @override
  String get openLoopAnswerDone => 'Готово';

  @override
  String get openLoopAnswerRemind => 'Нагадати пізніше';

  @override
  String get openLoopAnswerDrop => 'Відхилити';

  @override
  String get syncRejectionInvalidDate => 'Недійсна дата запису';

  @override
  String get syncDeleteKeptUploading => 'Деякі частини все ще завантажуються і були збережені';

  @override
  String get syncRejectionServer => 'Відхилено сервером';

  @override
  String get syncRejectionTooLarge => 'Занадто великий';

  @override
  String get syncCardUploadsPaused => 'Завантаження ненадовго призупинено. Воно відновиться автоматично.';

  @override
  String episodeContinues(Object title) {
    return 'Продовження «$title»';
  }

  @override
  String episodeLiveSince(Object time) {
    return '· з $time';
  }

  @override
  String get episodeNotesStartWithTranscript => 'Нотатки з’являться, коли прибуде фінальна розшифровка.';

  @override
  String livePreviewBehind(Object duration) {
    return 'Фінальна розшифровка відстає приблизно на $duration';
  }

  @override
  String get livePreviewCatchingUp => 'Фінальна розшифровка наздоганяє';

  @override
  String get livePreviewNoEngineBody => 'Ваші слова з’являться тут через хвилину-дві після того, як ви їх промовите.';

  @override
  String get livePreviewOnPhoneDivider => 'Щойно, на цьому телефоні';

  @override
  String get livePreviewTurnOnLiveText => 'Увімкнути текст наживо';

  @override
  String get onTheWayUploadsByItself => 'Завантажується самостійно. Розмови з\'являться, щойно записи надійдуть.';

  @override
  String get onTheWayUploadsWhenOnline =>
      'Завантажиться самостійно, коли ви знову будете онлайн. Розмови з\'являться, щойно записи надійдуть.';

  @override
  String get onTheWayDayUploading => 'Завантаження';

  @override
  String get onTheWayDayNext => 'Наступні';

  @override
  String get onTheWayDayQueued => 'У черзі';

  @override
  String get onTheWayNoDate => 'Без дати';

  @override
  String get onTheWayFootnote =>
      'Невдалі записи продовжать повторні спроби у фоновому режимі. Все, що ми не зможемо розшифрувати, автоматично повідомляється нам.';

  @override
  String deleteLocalRecordingsWarning(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          '$count записи ще не завантажено. Якщо видалити їх зараз, ви їх втратите — залиште додаток відкритим, щоб завантаження завершилося.',
      one:
          '1 запис ще не завантажено. Якщо видалити його зараз, ви його втратите — залиште додаток відкритим, щоб завантаження завершилося.',
    );
    return '$_temp0';
  }

  @override
  String get deleteConfirmGraceSubtitle => 'Перегляньте, що станеться з вашими даними, перш ніж піти.';

  @override
  String get deletePauseConfirmation => 'Omi призупинено. Відновіть запис будь-коли.';

  @override
  String deleteProcessingKept(int count, int days) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Ще триває обробка $count записів. Вони зберігатимуться у вашому обліковому записі ще ',
      one: '1 запис усе ще обробляється. Він зберігатиметься у вашому обліковому записі ще ',
    );
    String _temp1 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: '$days днів.',
      one: '1 день.',
    );
    return '$_temp0$_temp1';
  }

  @override
  String deleteDataErasedAfterDays(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: 'Ваші спогади та розмови буде видалено через $days днів.',
      one: 'Ваші спогади та розмови буде видалено через 1 день.',
    );
    return '$_temp0';
  }

  @override
  String get deleteAppsDisconnectImmediately => 'Ваші додатки та інтеграції буде відключено негайно.';

  @override
  String get deleteSubscriptionImmediately => 'Вашу підписку буде негайно скасовано.';

  @override
  String get deleteRestoreTitle => 'Ваш обліковий запис очікує на видалення';

  @override
  String get deleteRestoreSubtitle => 'Передумали? Відновіть обліковий запис, перш ніж його буде стерто.';

  @override
  String get deleteRestoreKeepData => 'Відновіть свої спогади та розмови.';

  @override
  String get deleteRestoreBillingNotice =>
      'Підписка залишиться скасованою. Після відновлення знову підключіть додатки та інтеграції.';

  @override
  String deleteRestoreDaysRemaining(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: 'У вас залишилося $days днів, щоб відновити свій обліковий запис.',
      one: 'У вас залишився 1 день, щоб відновити свій обліковий запис.',
    );
    return '$_temp0';
  }

  @override
  String get deleteRestoreButton => 'Відновити обліковий запис';

  @override
  String get deleteFinishButton => 'Завершити видалення';

  @override
  String get deleteFinishNowButton => 'Стерти обліковий запис зараз';

  @override
  String get deleteFinishNowWarning =>
      'Після цього період відновлення завершиться. Ваш обліковий запис і його записи буде стерто назавжди.';

  @override
  String get deleteRestoreLessThanDayRemaining =>
      'У вас залишилося менше ніж день, щоб відновити свій обліковий запис.';

  @override
  String get deleteFinishNowTitle => 'Видалити ваш обліковий запис?';

  @override
  String get syncHealthAlerts => 'Оповіщення про стан синхронізації';

  @override
  String get syncHealthAlertsDescription => 'Повідомляти, якщо Omi не синхронізує записи понад добу';

  @override
  String get syncStallAlertTitle => 'Omi не синхронізується';

  @override
  String syncStallAlertBody(int hours) {
    return 'Записи з вашого Omi не синхронізувалися понад $hours годин. Відкрийте Omi, щоб перевірити з\'єднання пристрою.';
  }

  @override
  String get activityAttentionSyncStalledTitle => 'Omi не синхронізується';

  @override
  String activityAttentionSyncStalledSubtitle(int hours) {
    return 'Записи не синхронізувалися понад $hours годин';
  }

  @override
  String get yearlySwitchTitle => 'Перейти на річний';

  @override
  String yearlySwitchRowSavings(String amount) {
    return 'Заощаджуйте $amount на рік';
  }

  @override
  String yearlySwitchHomeTitle(String amount) {
    return 'Заощаджуйте $amount на рік з річною оплатою';
  }

  @override
  String yearlySwitchFirstYearHeadline(String monthly) {
    return 'Річний: $monthly/міс у перший рік';
  }

  @override
  String yearlySwitchFirstYearBilled(String price, String yearly) {
    return 'Оплата раз на рік: $price за перший рік, потім $yearly на рік';
  }

  @override
  String get yearlySwitchHomeSubtitle => 'Той самий план, оплата раз на рік';

  @override
  String get yearlySwitchPlanLabel => 'План';

  @override
  String yearlySwitchPlanValue(String plan, String price) {
    return '$plan, $price на рік';
  }

  @override
  String get yearlySwitchFirstYearLabel => 'Перший рік';

  @override
  String yearlySwitchFirstYearValue(String monthly, String price) {
    return '$monthly/міс, $price на рік';
  }

  @override
  String get yearlySwitchDueToday => 'До сплати сьогодні';

  @override
  String get yearlySwitchRenews => 'Поновлення';

  @override
  String yearlySwitchRenewsAt(String date, String price) {
    return '$date за $price';
  }

  @override
  String get yearlySwitchCreditNote => 'Містить кредит за решту цього місяця.';

  @override
  String get yearlySwitchDeclined => 'Платіж відхилено. Ви й надалі платите щомісяця.';

  @override
  String get yearlySwitchFailed => 'Не вдалося перейти. Ви й надалі платите щомісяця.';

  @override
  String get yearlySwitchPreviewFailed => 'Не вдалося завантажити ціну.';

  @override
  String get yearlySwitchUnavailable => 'Річна оплата зараз недоступна для вашого плану.';

  @override
  String get yearlySwitchDoneTitle => 'Тепер ви платите раз на рік';

  @override
  String yearlySwitchDoneBody(String amount, String date) {
    return 'Сьогодні списано $amount. Поновлення $date.';
  }

  @override
  String chatAppsWaitingMessageIn(String app) {
    return 'Надішліть повідомлення в застосунку «$app». Цей екран оновиться, щойно Omi його отримає.';
  }

  @override
  String chatAppsCodeExpiredMessageIn(String app) {
    return 'Отримайте новий код і надішліть його з застосунку «$app».';
  }

  @override
  String get episodeWritingNotes => 'Пишемо нотатки…';

  @override
  String get homeStepTranscribing => 'Транскрибуємо…';

  @override
  String get episodeWritingNotesDetail => 'Спочатку завершуємо транскрипцію. Можете залишити цю сторінку.';

  @override
  String episodeCoversUpTo(Object time) {
    return 'Охоплює до $time · повні нотатки після завершення';
  }

  @override
  String liveTranscribedUpTo(Object time) {
    return 'Транскрибовано до $time';
  }

  @override
  String liveAudioSaved(Object duration) {
    return 'Збережено $duration';
  }

  @override
  String get liveAudioSavedDetail => 'Учасники й остаточна транскрипція з\'являться тут під час завантаження.';

  @override
  String get searchNoiseFilter => 'Короткі кліпи';

  @override
  String reviewChangeConversationCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Розмов: $count',
      one: '1 розмова',
    );
    return '$_temp0';
  }

  @override
  String reviewChangePlaceCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Місць: $count',
      one: '1 місце',
    );
    return '$_temp0';
  }

  @override
  String reviewChangeShowAll(int count) {
    return 'Показати всі ($count)';
  }

  @override
  String get reviewChangeSeeEvidence => 'Переглянути докази';

  @override
  String get reviewChangeViewTask => 'Переглянути завдання';

  @override
  String get dreamReportShadowBanner =>
      'Режим попереднього перегляду: Dream показує, що змінив би, але у вашому обліковому записі поки нічого не змінюється.';

  @override
  String dreamReportStats(int records, int tokens) {
    return 'Прочитано елементів: $records · токенів: $tokens';
  }

  @override
  String get dreamReportFeedback => 'Надіслано команді Omi';

  @override
  String dreamReportPasses(int count, int limit) {
    return '$count із $limit запусків сьогодні';
  }

  @override
  String dreamReportQueued(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count зміни очікують',
      one: '1 зміна очікує',
      zero: 'Немає змін в очікуванні',
    );
    return '$_temp0';
  }

  @override
  String dreamReportDropped(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count старіші зміни пропущено',
      one: '1 старішу зміну пропущено',
    );
    return '$_temp0';
  }

  @override
  String dreamReportPrivacyHeld(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count звіти затримано з міркувань конфіденційності',
      one: '1 звіт затримано з міркувань конфіденційності',
    );
    return '$_temp0';
  }

  @override
  String get syncStepLabelDownload => 'Omi → телефон';

  @override
  String get syncStepLabelUpload => 'Завантаження';

  @override
  String get syncStepLabelTranscribe => 'Розшифровка';

  @override
  String get syncDetailsForSupport => 'Для підтримки';

  @override
  String get episodeOnDeviceNotesFootnote =>
      'Створюються на вашому телефоні, поки ви говорите. Повні нотатки з’являться разом із фінальною розшифровкою.';

  @override
  String get episodeOnThisPhone => 'На цьому телефоні';

  @override
  String get livePreviewNoEngineTitle => 'Безпечний запис';

  @override
  String get onTheWayDetailsForSupport => 'Подробиці для підтримки';

  @override
  String homeNoiseFoldHidden(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Приховано $count коротких записів',
      one: 'Приховано 1 короткий запис',
    );
    return '$_temp0';
  }

  @override
  String get homeNoiseFoldShow => 'Показати';

  @override
  String homeNoiseFoldHide(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Приховати $count коротких записів',
      one: 'Приховати 1 короткий запис',
    );
    return '$_temp0';
  }

  @override
  String get speakerWholeRecording => 'Застосувати до всього запису';

  @override
  String get speakerSelectionChanged => 'Мовець змінився. Виберіть рядки знову.';

  @override
  String speakerRenameIssue(String reason) {
    String _temp0 = intl.Intl.selectLogic(
      reason,
      {
        'limit': 'Запис завеликий. Виберіть менше рядків в одній розмові.',
        'partial': 'Деякі рядки збережено. Виберіть решту та спробуйте ще раз.',
        'other': 'Деякі рядки збережено. Виберіть решту та спробуйте ще раз.',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerRecordingCoverage(String state, int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Перейменовано $count рядків лише в доступних розмовах.',
      one: 'Перейменовано 1 рядків лише в доступних розмовах.',
    );
    String _temp1 = intl.Intl.selectLogic(
      state,
      {
        'scope': 'Інші рядки цього голосу (охоплення запису не підтверджено)',
        'other': '$_temp0',
      },
    );
    return '$_temp1';
  }

  @override
  String get episodeFinishingUp => 'Завершення…';

  @override
  String get buildAndShareApp => 'Створюйте та діліться своїм власним додатком';

  @override
  String get membersAndCounting => '8000+ учасників і їх кількість зростає.';

  @override
  String get privacyIntro =>
      'В Omi ми прагнемо захистити вашу конфіденційність. Ця сторінка дозволяє контролювати, як зберігаються та використовуються ваші дані.';

  @override
  String get dataProtectionDesc =>
      'Ваші дані за замовчуванням захищені надійним шифруванням. Перегляньте свої налаштування та майбутні параметри конфіденційності нижче.';

  @override
  String get transcriptionConfig => 'Налаштувати STT-провайдер';

  @override
  String get importDataConfig => 'Імпортуйте дані з інших джерел';

  @override
  String get understandingSubtitle => 'Слів зрозуміно з ваших розмов.';

  @override
  String get rememberingSubtitle => 'Факти та деталі, запам\'ятовані для вас.';

  @override
  String get debugLogsDesc => 'Допомагає діагностувати проблеми';

  @override
  String get deleteKnowledgeGraphMessage =>
      'Це видалить всі похідні дані графа знань (вузли та з\'єднання). Ваші оригінальні спогади залишаться в безпеці. Граф буде перебудовано з часом або за наступним запитом.';

  @override
  String get deleteKnowledgeGraphDesc => 'Очистити всі вузли та з\'єднання';

  @override
  String get enhanceTranscriptAccuracyDesc =>
      'У міру вдосконалення нашої моделі ми можемо надавати кращі результати транскрипції ваших записів.';

  @override
  String get bestInClassTranscription => 'Найкраща транскрипція без налаштування';

  @override
  String get optimizedForConversation => 'Оптимізовано для розмов';

  @override
  String get highAccuracy => 'Висока точність';

  @override
  String get privacyFirst => 'Конфіденційність на першому місці';

  @override
  String get keepGoing => 'Продовжуйте, у вас чудово виходить';

  @override
  String get personalGrowthJourney =>
      'Ваша подорож особистісного зростання зі штучним інтелектом, який слухає кожне ваше слово.';

  @override
  String get memoryAllowUse => 'Дозволити використання';

  @override
  String get memoryDontUse => 'Не використовувати';

  @override
  String get alwaysInContext => 'Завжди в контексті';

  @override
  String get firmwareBatteryAbove15 => 'Батарея вище 15%';

  @override
  String get configureSttProvider => 'Налаштувати провайдера STT';

  @override
  String get clearAllNodesAndConnections => 'Очистити всі вузли та з\'єднання';

  @override
  String get welcomeToOmiDescription =>
      'Ласкаво просимо до Omi! Ваш AI-компаньйон готовий допомогти вам із розмовами, завданнями та багато іншим.';

  @override
  String get conversationsProcessedAutomatically => 'Розмови обробляються автоматично';

  @override
  String get getInsightsInstantly => 'Отримуйте інформацію та резюме миттєво';

  @override
  String get dailyScoreDescription => 'Рахунок, який допомагає краще\nзосередитися на виконанні.';

  @override
  String get startConversation => 'Почніть розмову і дозвольте магії розпочатися';

  @override
  String get wearableAiCompanion => 'Носимий AI-компаньйон';

  @override
  String get organizeAndControlMemories => 'Організуйте та керуйте своїми спогадами';

  @override
  String get setAllMemoriesToPrivate => 'Встановити всі спогади як приватні';

  @override
  String get setAllMemoriesToPublic => 'Встановити всі спогади як публічні';

  @override
  String get selectPreferredLanguageForBestExperience => 'Оберіть бажану мову для найкращого досвіду Omi';

  @override
  String get enableFeaturesForBestExperience => 'Увімкніть функції для найкращого досвіду Omi на вашому пристрої.';

  @override
  String get deliveryTimeDescription => 'Коли отримувати щоденну зведення';

  @override
  String get configureSTTProvider => 'Налаштувати постачальника STT';

  @override
  String get setConversationEndDescription => 'Встановіть, коли розмови автоматично завершуються';

  @override
  String get clearNodesDescription => 'Очистити всі вузли та з\'єднання';

  @override
  String get deleteKnowledgeGraphWarning =>
      'Це видалить усі похідні дані графа знань. Ваші оригінальні спогади залишаться в безпеці.';

  @override
  String get createAndShareYourApp => 'Створіть і поділіться своїм додатком';

  @override
  String get e2eeDescription =>
      'Наскрізне шифрування є золотим стандартом конфіденційності. Коли ввімкнено, ваші дані шифруються на вашому пристрої перед відправленням на наші сервери. Це означає, що ніхто, навіть Omi, не може отримати доступ до вашого вмісту.';

  @override
  String get secureEncryptionDescription =>
      'Ваші дані зашифровані унікальним для вас ключем на наших серверах, розміщених у Google Cloud. Це означає, що ваш необроблений вміст недоступний нікому, включаючи співробітників Omi або Google, безпосередньо з бази даних.';

  @override
  String get e2eeCardDescription =>
      'Увімкніть для максимальної безпеки, де тільки ви можете отримати доступ до своїх даних. Торкніться, щоб дізнатися більше.';

  @override
  String get yourOmiUnleashed => 'Ваш Omi, розкритий. Перейдіть на безлімітний для безмежних можливостей.';

  @override
  String get privacyIntroText =>
      'В Omi ми дуже серйозно ставимося до вашої конфіденційності. Ми хочемо бути прозорими щодо даних, які збираємо, і як їх використовуємо. Ось що вам потрібно знати:';

  @override
  String get commitmentText =>
      'Ми зобов\'язуємося використовувати зібрані дані лише для того, щоб зробити Omi кращим продуктом для вас. Ваша конфіденційність і довіра є для нас найважливішими.';

  @override
  String get thankYouText =>
      'Дякуємо, що ви цінний користувач Omi. Якщо у вас є запитання чи занепокоєння, зв\'яжіться з нами за адресою team@basedhardware.com.';

  @override
  String get knowledgeGraphDeleteDescription =>
      'Це видалить усі похідні дані графа знань (вузли та з\'єднання). Ваші оригінальні спогади залишаться в безпеці. Граф буде відновлено з часом або за наступним запитом.';

  @override
  String get howPeopleWorks =>
      'Після створення особи ви можете перейти до транскрипції розмови та призначити їм відповідні сегменти, таким чином Omi зможе розпізнавати і їхнє мовлення!';

  @override
  String get buildAndShareYourCustomApp => 'Створюйте та діліться своїм додатком';

  @override
  String get onboardingChooseYourPreference => 'Оберіть ваші налаштування';

  @override
  String get onboardingGrantRequiredAccess => 'Надати необхідний доступ';

  @override
  String get apiEnvironmentDescription => 'Оберіть сервер для підключення';

  @override
  String get phoneCallsUpsellFeature4 => 'Ваші дзвінки залишаються приватними та захищеними';

  @override
  String get omisStorageDesc =>
      'Коли ваш Omi не підключений до телефону, він зберігає аудіо локально у вбудованій пам\'яті. Ви ніколи не втратите запис.';

  @override
  String get permissionsSetupDescription => 'Увімкніть кілька дозволів, щоб Omi міг творити свою магію.';

  @override
  String get architectSubtitle => 'AI для просунутих — тисячі чатів + агентна автоматизація';

  @override
  String syncCardProgressOf(int current, int total) {
    return '$current з $total';
  }

  @override
  String get newestFirst => 'Спочатку нові';

  @override
  String get backgroundModeNote => 'Наразі працює лише з пристроями Omi і постійно вдосконалюється.';

  @override
  String conversationsNotCapturedCount(int count) {
    return 'Не записано ($count)';
  }

  @override
  String get speakerTagPromptSubtitle => 'Швидка перевірка голосів за останні два дні';

  @override
  String transcriptionsPendingCount(int count) {
    return 'Транскрипцій у черзі $count';
  }

  @override
  String get captureRecoveryBanner => 'Omi не передає звук — натисніть, щоб підключитися знову';

  @override
  String get capturePendantDisconnectedDetail =>
      'Кулон втратив зв’язок із цим телефоном. Omi перепідключиться сам, коли кулон буде ввімкнений і поруч. Усе, що записано до цього, збережено.';

  @override
  String get capturePendantDisconnectedShort => 'Omi перепідключиться сам';

  @override
  String pinPersonSubtitle(String name) {
    return 'Зберегти $name і очікувати цю людину у ваших розмовах';
  }

  @override
  String get pinPersonHonestLine => 'Omi запитує, перш ніж зіставити схожі голоси.';

  @override
  String speakerTagPromptHintConfirm(String name) {
    return '«Так» підвищує впевненість щодо $name.';
  }

  @override
  String get localCopiesSection => 'Локальні копії';

  @override
  String get forYou => 'Для вас';

  @override
  String get stopThese => 'Вимкнути такі';

  @override
  String get addToTasks => 'Додати до Завдань';

  @override
  String get showInTranscript => 'Показати транскрипт';

  @override
  String tentativeTaskDueDate(String date) {
    return 'Термін приблизно $date';
  }

  @override
  String tentativeTaskDueDateSemantics(String date) {
    return 'Попередній термін $date';
  }

  @override
  String get openTask => 'Відкрити завдання';

  @override
  String get completeTask => 'Завершити завдання';

  @override
  String get reopenTask => 'Відкрити завдання знову';

  @override
  String get addingToTasks => 'Додавання до Завдань…';

  @override
  String get taskAddedToTasks => 'Завдання створено';

  @override
  String get completedStatus => 'Завершено';

  @override
  String get notCompletedStatus => 'Очікування';

  @override
  String get referralAffiliate => 'Партнерська програма';

  @override
  String get referralCampaignTerms =>
      'Друзі отримують знижку 10% на пристрої Omi. Покупки перших 2 різних друзів дають 2 місяці Pro, покупки наступних 3 різних друзів — ще 3. Разом до 5 друзів і 5 місяців.';

  @override
  String referralMilestone(int months, int count, int target) {
    return '$months міс. Pro · $count/$target покупок';
  }

  @override
  String get referralClaim => 'Отримати винагороду';

  @override
  String referralClaimed(int months) {
    return 'Отримано місяців Pro: $months';
  }

  @override
  String get referralRewardPending => 'Винагороду збережено до завершення платної підписки.';

  @override
  String get referralCampaignTitle => 'Запрошуйте в Omi. Отримуйте Pro безкоштовно.';

  @override
  String get referralCampaignSubtitle => 'Їм знижка 10% на Omi. Вам до 5 місяців Pro.';

  @override
  String get referralShareInvite => 'Поділитися запрошенням';

  @override
  String get referralYourRewards => 'Ваші винагороди';

  @override
  String get referralRewardFirstTitle => '2 місяці Pro';

  @override
  String get referralRewardFirstDetail => 'Коли 2 друзі куплять Omi';

  @override
  String get referralRewardSecondTitle => 'Ще 3 місяці';

  @override
  String get referralRewardSecondDetail => 'Коли ще 3 друзі куплять';

  @override
  String get referralClaimShort => 'Отримати';

  @override
  String get paymentDeclinedTitle => 'Вашу картку відхилено';

  @override
  String paymentDeclinedMonthlyMessage(String plan, String price) {
    return 'Оновіть картку або поверніть $plan за $price на місяць';
  }

  @override
  String paymentDeclinedAutoMonthlyMessage(String yearly, String date, String monthly, String settings) {
    return 'Ваш річний платіж $yearly не пройшов. $date або пізніше ми переведемо вас на місячний тариф за $monthly на місяць. Оновіть картку, щоб залишитися на річному, або скасуйте підписку в розділі $settings.';
  }

  @override
  String get monthlyMoveTitle => 'Тепер у вас місячний тариф';

  @override
  String monthlyMoveMessage(String date, String price, String settings, String email) {
    return '$date списано $price, підписка продовжується щомісяця. Скасувати можна в розділі $settings. Щоб повернути гроші, напишіть на $email.';
  }

  @override
  String get trialChargeDeclinedMessage => 'Ваш план Omi не розпочався. Оновіть картку, щоб увімкнути його.';

  @override
  String paymentDeclinedKeepPlanMessage(String plan) {
    return 'Оновіть картку, щоб зберегти $plan';
  }

  @override
  String paymentDeclinedMessage(Object plan) {
    return 'Оновіть картку, щоб повернути $plan';
  }

  @override
  String get hasLinkedTasksLabel => 'Є пов’язані завдання';

  @override
  String get hasTasksFilter => 'Із завданнями';

  @override
  String firmwareUpdateNotInstalledMessage(String version) {
    return 'The update didn\'t install. Your pendant is still on $version. Please try again.';
  }

  @override
  String firmwareUpdateNotInstalledCv1Message(String version) {
    return 'Оновлення не встановилося. Ваш кулон і далі працює на поточній прошивці ($version). Будь ласка, зверніться до підтримки, а не повторюйте оновлення.';
  }

  @override
  String get firmwareUpdateUnconfirmedMessage =>
      'Couldn\'t confirm the update. Your pendant hasn\'t reconnected yet. Keep it nearby and check its firmware version before trying again.';

  @override
  String get firmwareUpdateUnconfirmedTitle => 'Update Not Confirmed';

  @override
  String get firmwareVerifyingInstallation => 'Confirming installation… This may take up to 3 minutes.';

  @override
  String get monthlySwitchTitle => 'Перейти на щомісячний';

  @override
  String monthlySwitchPlanValue(String plan, String price) {
    return '$plan, $price на місяць';
  }

  @override
  String monthlySwitchNote(String yearly) {
    return 'Замінює неоплачений річний платіж $yearly. Подовжується щомісяця. Скасувати можна будь-коли.';
  }

  @override
  String get monthlySwitchDeclined => 'Платіж відхилено. Ваш план не змінився.';

  @override
  String get monthlySwitchUnavailable => 'Перехід зараз недоступний. Натомість оновіть картку.';

  @override
  String get monthlySwitchDoneTitle => 'Тепер ви платите щомісяця';

  @override
  String monthlySwitchDoneBody(String price) {
    return 'Сьогодні сплачено $price. Подовжується щомісяця.';
  }

  @override
  String get processingDeleteScopeChanged => 'Список обробки змінився. Перевірте його та спробуйте знову.';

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
      other: '$limitString безкоштовних хвилин',
      one: '$limitString безкоштовної хвилини',
    );
    return 'Використано $usedString із $_temp0';
  }

  @override
  String freeMinutesResets(String date) {
    return 'Скидання: $date';
  }

  @override
  String get freeCapBody => 'Безкоштовне транскрибування в хмарі призупинено.';

  @override
  String get omiProPlanName => 'Omi Pro';

  @override
  String get freeCapProUnlimited => 'Необмежене хмарне транскрибування';

  @override
  String get freeCapProAccuracy => 'Найкраща точність';

  @override
  String get freeCapProWaiting => 'Транскрибує ваші записи в очікуванні';

  @override
  String get planChoiceRowTitle => 'Виберіть, як продовжити транскрибування';

  @override
  String get planChoiceRowSubtitle => 'Omi Pro або на цьому телефоні';

  @override
  String get freeCapPhoneSubtitle => 'Безкоштовно. Залишається ввімкненим, доки не переключитеся назад.';

  @override
  String get transcribingOnThisPhone => 'Транскрибування на цьому телефоні';

  @override
  String get getPro => 'Отримати Pro';

  @override
  String get unlock => 'Розблокувати';

  @override
  String get transcribeWith => 'Транскрибувати через';

  @override
  String get omiCloud => 'Хмара Omi';

  @override
  String get thisPhone => 'Цей телефон';

  @override
  String get onDeviceReady => 'Готово';

  @override
  String cloudMinutesLeft(int left, int limit, String date) {
    return 'Залишилося $left з $limit хв · оновлення $date';
  }

  @override
  String cloudMinutesAvailable(int minutes) {
    return 'Доступно $minutes хв у хмарі';
  }

  @override
  String get switchBack => 'Повернутися';

  @override
  String get setUpThisPhone => 'Налаштувати цей телефон';

  @override
  String get speechRecognition => 'Розпізнавання мовлення';

  @override
  String get audioStaysOnPhone => 'Аудіо залишається на телефоні';

  @override
  String onDeviceModelDownloadSize(int size) {
    return 'Завантаження $size МБ';
  }

  @override
  String get downloadNow => 'Завантажити зараз';

  @override
  String get onWifiLater => 'Пізніше через Wi-Fi';

  @override
  String get conversationWritingSummary => 'Пишемо ваш підсумок…';

  @override
  String get onTheWayServerWork => 'Робота за даними сервера';

  @override
  String get finishNothingToProcess => 'Поки що нічого обробляти.';

  @override
  String get finishStillProcessing => 'Ще обробляється. З\'явиться на головній.';

  @override
  String get finishBackToHome => 'На головну';

  @override
  String get conversationSummaryWhenItEnds => 'Підсумок, коли ця розмова завершиться';

  @override
  String get deviceUploadsWaitingOnServer => 'Завантаження, що очікують на сервері';

  @override
  String get syncSectionUploaded => 'Завантажено';

  @override
  String get deviceUploadsWaitingOnServerSubtitle => 'Ваше аудіо у безпеці на вашому пристрої або телефоні';

  @override
  String conversationSummaryThrough(String time) {
    return 'Підсумок станом на $time';
  }

  @override
  String get conversationRecentTranscript => 'Останній транскрипт';

  @override
  String get finishAlreadySaved => 'Вже збережено. На головній.';

  @override
  String get finishAudioNotReceived => 'Аудіо ще в дорозі.';

  @override
  String get finishFailedOffline => 'Не вдалося надіслати. Ваше аудіо в безпеці.';

  @override
  String get finishFailed => 'Не вдалося надіслати. Ваше аудіо в безпеці.';

  @override
  String get micBlockedCannotRecord => 'Дозвольте мікрофону записувати.';

  @override
  String get couldNotStartRecording => 'Не вдалося почати запис.';

  @override
  String get restorePurchasesFailed => 'Не вдалося перевірити ваш план.';

  @override
  String get firmwareCheckFailed => 'Не вдалося перевірити оновлення.';

  @override
  String get conversationStillPublic => 'Досі доступно за посиланням.';

  @override
  String get goalSaveFailed => 'Не вдалося зберегти вашу ціль.';

  @override
  String get goalDeleteFailed => 'Не вдалося видалити. Ціль відновлено.';

  @override
  String get goalsLoadFailed => 'Не вдалося завантажити ваші цілі.';

  @override
  String get missingTargetEndedRecording => 'Цей запис уже завершено.';

  @override
  String get missingTargetMemory => 'Того спогаду більше немає.';

  @override
  String get missingTargetTask => 'Того завдання більше немає.';

  @override
  String get missingTargetConversation => 'Не вдалося відкрити цю розмову.';

  @override
  String get couldNotRefreshConversations => 'Не вдалося оновити.';

  @override
  String get connectDeviceForOfflineSync => 'Підключіть свій Omi, щоб синхронізувати.';

  @override
  String get useDifferentAccountMessage => 'Ви вийдете з акаунта, а налаштування Omi на цьому телефоні буде скинуто.';

  @override
  String get rayBanMetaNotFoundAfterSetup => 'Окуляри не знайдено. Вони увімкнені?';

  @override
  String get couldNotMoveTask => 'Не вдалося перемістити завдання.';

  @override
  String lockedTasksKept(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Видалено. $count заблокованих завдань залишилося.',
      one: 'Видалено. 1 заблоковане завдання залишилося.',
    );
    return '$_temp0';
  }

  @override
  String get settingNotSaved => 'Не вдалося зберегти цю зміну.';

  @override
  String get couldNotLoadNotificationSettings => 'Не вдалося завантажити ваші налаштування.';

  @override
  String get waitForOmiToFinish => 'Зачекайте, доки Omi завершить.';

  @override
  String get voiceNoteTooShort => 'Занадто коротко. Утримуйте кнопку, щоб записати.';

  @override
  String get submitAppMissingFields => 'Щоб надіслати, додайте назву, опис, зображення, категорію та здібність.';

  @override
  String get appSetupNotFinished => 'Налаштування ще не завершено.';

  @override
  String get finishNothingKeptTitle => 'Немає чого зберігати';

  @override
  String get submitAppFinishDetails => 'Щоб надіслати, дозаповніть відомості про здібність і ціни вище.';

  @override
  String get finishNothingNew => 'Поки що нічого нового.';

  @override
  String get takingLongerThanUsual => 'Триває довше, ніж зазвичай. Незабаром з\'явиться на головній.';

  @override
  String get couldNotCheckOnIt => 'Не вдалося перевірити. Спробуйте ще раз.';

  @override
  String get upgradeToOpenThisOne => 'Оновіть план, щоб відкрити її.';

  @override
  String get missingTargetConversationGone => 'Ту розмову видалено.';

  @override
  String get cantConnectRightNow => 'Зараз не вдається з\'єднатися.';

  @override
  String get loadOlderFailed => 'Не вдалося завантажити старіші. Торкніться, щоб спробувати знову.';

  @override
  String listeningWithDuration(String duration) {
    return 'Слухає · $duration';
  }

  @override
  String get conversationLiveNoEdits => 'Зачекайте на завершення, щоб змінити її.';

  @override
  String get finishedSummaryReady => 'Підсумок готовий';

  @override
  String get writingSummaryStatus => 'Пишемо підсумок…';

  @override
  String get stillWorkingOnIt => 'Ще працюємо над цим.';

  @override
  String get deviceReadyToUse => 'Готово до використання';

  @override
  String get firmwareUpdateFirmwareTooOld =>
      'Прошивка вашого пристрою застаріла для цього оновлення. Зверніться до служби підтримки по допомогу з оновленням пристрою.';

  @override
  String get firmwareUpdateAppRequired =>
      'Для цього оновлення прошивки потрібна новіша версія застосунку Omi. Оновіть застосунок у магазині застосунків, а потім перевірте ще раз.';

  @override
  String get quietPayerTitle => 'Немає записів 5 днів';

  @override
  String get quietPayerMessage => 'Перевірте свій Omi.';

  @override
  String get quietPayerCheck => 'Перевірити';

  @override
  String get playManageSubscription => 'Керувати підпискою';

  @override
  String get playBilledByGoogle => 'Оплата через Google Play';

  @override
  String get playPurchasePending => 'Платіж очікує. Omi Pro почнеться, щойно Google Play його підтвердить.';

  @override
  String get playRestoreOtherSignIn =>
      'Ваш Omi Pro прив’язано до іншого облікового запису. Увійдіть в обліковий запис, з якого здійснили покупку, або зверніться до підтримки.';

  @override
  String get playRestoreUnavailable => 'Не вдалося перевірити покупку. Спробуйте ще раз або зверніться до підтримки.';

  @override
  String get playRestoreSwitch => 'Змінити обліковий запис';

  @override
  String get playRestoreSupport => 'Звернутися до підтримки';

  @override
  String get playPurchaseOtherAccount => 'Ця покупка в Google Play належить іншому акаунту Omi.';

  @override
  String get playPurchaseNotConfirmed => 'Поки не вдалося підтвердити покупку. Ми спробуємо знову автоматично.';

  @override
  String get playRenewalTerms =>
      'Автоматично поновлюється за вказаною ціною, доки ви не скасуєте. Керуйте або скасовуйте будь-коли в Google Play.';

  @override
  String get playPaidAppUnavailable => 'Недоступно на Android';

  @override
  String get pageNotAvailableInApp => 'Ця сторінка недоступна в застосунку.';

  @override
  String get shopOrderPlacedCheckEmail => 'Замовлення оформлено. Підтвердження надійде на вашу пошту.';

  @override
  String get prepaidCodeOnlyEntry => 'Активувати передплачений код';

  @override
  String get prepaidCodeOnlyDiscountError => 'Тут можна активувати лише повністю передплачені коди.';

  @override
  String get prepaidCodeEntry => 'Маєте код?';

  @override
  String get prepaidCodeTitle => 'Активувати код';

  @override
  String get prepaidCodeFieldHint => 'Введіть ваш код';

  @override
  String get prepaidCodeRedeem => 'Активувати';

  @override
  String get prepaidCodeRedeemed => 'Код активовано';

  @override
  String prepaidCodeResult(String reason) {
    String _temp0 = intl.Intl.selectLogic(
      reason,
      {
        'invalid': 'Цей код недійсний. Перевірте його та спробуйте ще раз.',
        'used': 'Цей код уже використано.',
        'expired': 'Термін дії цього коду минув.',
        'hasPlan': 'У вас уже є план. Ваш код не використано. Активуйте його після завершення плану.',
        'notPrepaid': 'Цей код не можна активувати тут. Використайте його під час вибору плану.',
        'notEligible': 'Цей код не можна використати в цьому акаунті.',
        'rateLimited': 'Забагато спроб. Спробуйте пізніше.',
        'other': 'Щось пішло не так. Спробуйте ще раз.',
      },
    );
    return '$_temp0';
  }

  @override
  String get playStripeBilledOnWeb => 'Оплата через omi.me. Скасовуйте тут будь-коли.';

  @override
  String get playStripeBilledOnWebShort => 'Оплата через omi.me.';

  @override
  String playStripePlanPaused(String plan) {
    return 'Ваш план $plan призупинено.';
  }

  @override
  String get firmwareNewestSupportedForDevice => 'Ваш пристрій уже працює на найновішій підтримуваній версії прошивки';

  @override
  String get firmwareSyncRecordingsFirstTitle => 'Спочатку синхронізуйте свої записи';

  @override
  String get firmwareSyncRecordingsFirstMessage =>
      'Деякі записи ще зберігаються на вашому пристрої. Дочекайтеся завершення синхронізації з телефоном, а потім почніть оновлення.';

  @override
  String get deleteFromServerTitle => 'Видалити всюди?';

  @override
  String get deleteFromServerMessage =>
      'Цей запис завантажено, але ще не розшифровано. Видалення також назавжди зітре копію на серверах Omi, тож його ніколи не буде розшифровано. Цю дію не можна скасувати.';

  @override
  String get deletedRecordingAlreadyTranscribed => 'Уже розшифровано. Щоб прибрати запис, видаліть його розмову.';

  @override
  String get deletedRecordingWillBeProcessed =>
      'Обробка цього запису триватиме. Коли розмова з’явиться, її можна буде видалити.';

  @override
  String get deleteRecordingKeepsConversation =>
      'Видалення тут прибирає копію з телефона. Розмови з уже транскрибованих записів залишаються.';

  @override
  String get batteryRestartToRefresh => 'Перезавантажте Omi, щоб оновити';

  @override
  String get transcriptHoldLineHint => 'Натисніть і утримуйте рядок, щоб указати, хто говорить.';

  @override
  String get experimentalDesign => 'Експериментальний дизайн';

  @override
  String get experimentalDesignDescription => 'Спробуйте новий дизайн до випуску.';

  @override
  String get endConversationShort => 'Завершити';

  @override
  String get storageUploadedTitle => 'Уже завантажено';

  @override
  String get storageUploadedSubtitle => 'Розшифровано. Видаливши копію з телефону, ви нічого не втратите.';

  @override
  String get storageFreeUpSpace => 'Звільнити місце';

  @override
  String get storageNotUploadedTitle => 'Ще не завантажено';

  @override
  String get storageNotUploadedWarning => 'Видалення призведе до безповоротної втрати цього аудіо.';

  @override
  String get storageDeleteEverything => 'Видалити все';

  @override
  String storageFreeUpTitle(String duration) {
    return 'Звільнити $duration?';
  }

  @override
  String get storageFreeUpMessage =>
      'Видаляє копію вже розшифрованого аудіо з цього телефона. Ваші розмови залишаться.';

  @override
  String get storageDeletePendingMessage =>
      'Це аудіо не завантажено, тому його неможливо відновити. Під час видалення синхронізація призупиняється.';

  @override
  String storageDeleteAllTitle(String duration) {
    return 'Видалити всі $duration аудіо?';
  }

  @override
  String storageDeleteAllMessage(String duration) {
    return 'Зокрема $duration, що не завантажено та неможливо відновити. Під час видалення синхронізація призупиняється.';
  }

  @override
  String get storageDeleteAllUploadedMessage =>
      'Видаляє всі записи, збережені на цьому телефоні. Ваші розмови залишаться.';

  @override
  String get storageClearStopping => 'Зупинка синхронізації…';

  @override
  String storageClearDeleting(String progress) {
    return 'Видалення… $progress';
  }

  @override
  String get storageClearVerifying => 'Перевірка того, що залишилося…';

  @override
  String storageClearDone(String duration) {
    return 'Видалено $duration';
  }

  @override
  String storageClearPartial(String deleted, String remaining) {
    return 'Видалено $deleted. $remaining не вдалося видалити.';
  }

  @override
  String storageClearOmiUnreachable(String duration) {
    return '$duration досі на вашому Omi. Підключіть його та спробуйте ще раз.';
  }

  @override
  String get storageClearFailed => 'Не вдалося видалити. Спробуйте ще раз.';

  @override
  String get syncDetailsBeingChecked => 'Резервні копії збережених розмов';

  @override
  String get consentPromisesTitle => 'Ваші розмови залишаються вашими';

  @override
  String get consentPromiseEncrypted => 'Зашифровано під час передавання та зберігання.';

  @override
  String get consentPromiseOpenSource => 'Omi має відкритий код, тож кожен може перевірити, що він робить.';

  @override
  String get consentPromiseDeleteAnytime => 'Видаляйте будь-яку розмову або всі свої дані будь-коли.';

  @override
  String get consentPromiseNoTraining => 'Наші партнери з ШІ не навчають свої моделі на ваших розмовах.';

  @override
  String get permissionPrimingBlocked => 'Це вимкнено в налаштуваннях. Увімкніть там, щоб скористатися.';

  @override
  String get permissionPrimingNotificationsTitle => 'Отримуйте нагадування щойно вони будуть готові';

  @override
  String get permissionPrimingNotificationsBody =>
      'Omi надсилає підсумки розмов, нагадування про завдання та відповіді з ваших програм. Це можна будь-коли змінити в налаштуваннях.';

  @override
  String get permissionPrimingNotificationsCta => 'Дозволити сповіщення';

  @override
  String get permissionPrimingNotificationsSample => 'Ваш чат із Семом: 3 повідомлення для надсилання';

  @override
  String get permissionPrimingLocationTitle => 'Запам’ятовуйте, де все відбувалося';

  @override
  String get permissionPrimingLocationBody =>
      'Omi використовує ваше місцезнаходження, щоб зазначати, де відбувалися розмови, і за допомогою ШІ та веб-пошуку надавати в чаті локальні відповіді (як-от погоду та місця поруч). Ви можете змінити це будь-коли у Налаштуваннях.';

  @override
  String get permissionPrimingLocationCta => 'Дозволити доступ до місцезнаходження';

  @override
  String get permissionPrimingLocationSample => 'Кава із Семом · Центр міста';

  @override
  String get permissionPrimingBackgroundTitle => 'Дозвольте Omi працювати у фоновому режимі';

  @override
  String get pairingHavingTrouble => 'Виникли проблеми?';

  @override
  String get pairingHoldCloseTitle => 'Тримайте Omi поруч із телефоном';

  @override
  String get pairingLookingForOmi => 'Шукаємо ваш Omi…';

  @override
  String get pairingConnecting => 'Підключення…';

  @override
  String get pairingConnected => 'Підключено';

  @override
  String get pairingClosedCheckLight => 'Індикатор не світиться? Натисніть кнопку один раз, щоб увімкнути пристрій.';

  @override
  String get pairingClosedCheckCharge => 'Світла досі немає? Заряджайте його кілька хвилин.';

  @override
  String get pairingClosedCheckNear => 'Піднесіть пристрій до телефона й спробуйте ще раз.';

  @override
  String get pairingPickerClosed => 'Пристрій не вибрано.';

  @override
  String get pairingReadyTitle => 'Ваш Omi готовий';

  @override
  String get firstMemoryListeningDevice => 'Слухає через ваш Omi';

  @override
  String get firstMemoryListeningPhone => 'Слухає через ваш телефон';

  @override
  String get firstMemoryMicrophoneNeeded => 'Omi потрібен мікрофон, щоб чути вас.';

  @override
  String get firstMemoryAllowMicrophone => 'Дозволити доступ до мікрофона';

  @override
  String get firstMemoryCouldNotStart => 'Omi не вдалося почати слухати. Поки що можна пропустити цей крок.';

  @override
  String get firstMemoryFreeTalkTitle => 'Розкажіть Omi про свій тиждень';

  @override
  String get firstMemoryFreeTalkDevice => 'Просто говоріть. Ваш Omi вже слухає, натискати кнопки не потрібно.';

  @override
  String get firstMemoryFreeTalkPhone => 'Просто говоріть. Поки що Omi слухає через ваш телефон.';

  @override
  String get firstMemoryFreeTalkHints =>
      'Наприклад: над чим ви працюєте, чим займаєтеся для задоволення або з ким зустрінетеся цього тижня.';

  @override
  String get firstMemoryTranscriptPlaceholder => 'Ваші слова з’являтимуться тут, поки ви говорите.';

  @override
  String get pairingAddDevice => 'Додати пристрій';

  @override
  String get pairingAddDeviceHint =>
      'Увімкніть пристрій і тримайте його поруч із телефоном, а потім натисніть «Додати пристрій».';

  @override
  String get pairingLookingForDevice => 'Шукаємо ваш пристрій…';

  @override
  String get pairingConnectFailed =>
      'Не вдалося підключитися. Переконайтеся, що індикатор світиться червоним, а пристрій лежить поруч із телефоном, або виберіть інший пристрій.';

  @override
  String get pairingPickerUnavailable => 'Не вдалося почати з\'єднання. Спробуйте трохи згодом.';

  @override
  String get pairingSetupFailed =>
      'Не вдалося завершити налаштування. Тримайте пристрій поруч із телефоном і спробуйте ще раз.';

  @override
  String get deviceOnboardingSkipStep => 'Пропустити цей крок';

  @override
  String get voiceProfileNotesOnTheWay => 'Ваші нотатки прямують на головний екран';

  @override
  String get voiceProfileRecordingInProgress =>
      'Omi зараз записує розмову. Відкрийте її вгорі екрана «Головна» і натисніть «Завершити розмову», а потім поверніться, щоб навчити Omi вашого голосу.';

  @override
  String playbackSkipBack(String seconds) {
    return 'Назад на $seconds секунд';
  }

  @override
  String playbackSkipForward(String seconds) {
    return 'Вперед на $seconds секунд';
  }

  @override
  String speakerTalkTime(String duration) {
    return 'Час мовлення $duration';
  }

  @override
  String speakerClipPlay(String time) {
    return 'Відтворити фрагмент на позначці $time';
  }

  @override
  String get speakerClipStop => 'Зупинити фрагмент';

  @override
  String playbackSpeedChange(String speed) {
    return 'Змінити швидкість на $speed';
  }

  @override
  String get deviceCatchUpFromOmi => 'з вашого Omi';

  @override
  String get deviceNotUploading => 'Не завантажується';

  @override
  String get deviceSafeOnPhone => 'у безпеці на цьому телефоні';

  @override
  String deviceUploadingQueue(String duration) {
    return 'Завантажується $duration';
  }

  @override
  String get onTheWayMovingFromOmi =>
      'Аудіо передається з вашого Omi на цей телефон. Розмови з’являтимуться в міру надходження.';

  @override
  String get uploadsNotGoingThrough => 'Не вдається завантажити';

  @override
  String uploadsSafeOnPhone(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Записи в безпеці на цьому телефоні. Кількість: $count. Omi автоматично продовжує спроби.',
      one: '1 запис у безпеці на цьому телефоні. Omi автоматично продовжує спроби.',
    );
    return '$_temp0';
  }

  @override
  String get syncDetailsCouldNotUpload => 'Не вдалося завантажити';

  @override
  String get localAudioKeepRecent => 'Останні 7 днів';

  @override
  String get localAudioKeepAlways => 'Завжди';

  @override
  String get localAudioKeepRecentSubtitle => 'Нещодавні розмови відтворюються миттєво. До 2 ГБ.';

  @override
  String get localAudioKeepAlwaysSubtitle => 'Усі записи залишаються на цьому телефоні.';

  @override
  String get syncCardNoNewRecordings => 'Немає нових записів для синхронізації';

  @override
  String get deviceAlsoCatchingUp => 'також передається з вашого Omi';

  @override
  String localAudioKeepDays(int days) {
    return '$days днів';
  }

  @override
  String get localAudioKeepUntilDeleted => 'Поки ви не видалите';

  @override
  String get localAudioKeepCurrentSubtitle => 'Ваше поточне налаштування. Виберіть варіант нижче, щоб змінити його.';

  @override
  String get localAudioKeepRecentConfirmTitle => 'Зберігати лише записи за останні 7 днів?';

  @override
  String get localAudioKeepRecentConfirmMessage =>
      'Аудіо старше за 7 днів буде видалено з цього телефона. Ваші розмови залишаться, як і аудіо, яке Omi зберігає у хмарі.';

  @override
  String get localAudioKeepRecentConfirmAction => 'Видалити старі аудіозаписи';

  @override
  String homeLockedTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count записів очікують',
      one: '1 запис очікує',
    );
    return '$_temp0';
  }

  @override
  String get homeLockedSubtitle => 'Надійно збережено · розблокуйте, щоб прочитати';

  @override
  String get homeLockedSubtitleNoPlans => 'У безпеці · обробку призупинено';

  @override
  String homeOlderNotesTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Старіші нотатки: $count',
      one: '1 старіша нотатка',
    );
    return '$_temp0';
  }

  @override
  String get homeOlderNotesSubtitle => 'Понад 30 днів · не видалено';

  @override
  String get olderNotesTitle => 'Старіші за 30 днів';

  @override
  String get olderNotesPlan => 'Безкоштовний план показує нотатки за останні 30 днів. Pro знову показує старіші.';

  @override
  String get freeHistoryNoticeTitle => 'Для старіших нотаток знадобиться Pro';

  @override
  String freeHistoryNoticeBody(String date, int days, String page) {
    return 'Від $date безкоштовний план показує нотатки за останні $days днів. Старіші нотатки приховано, а не видалено. Pro знову показує їх усі. Усе можна будь-коли експортувати в налаштуваннях, у розділі «$page».';
  }

  @override
  String olderNotesSafe(String page) {
    return 'Нічого не видалено. Усе можна експортувати в налаштуваннях, у розділі «$page».';
  }

  @override
  String get homeTakingLonger => 'Триває довше, ніж зазвичай';

  @override
  String get homeFinishingOpensWhenReady => 'Відкриється одразу, як буде готово';

  @override
  String get activityOnThisPhone => 'На цьому телефоні';

  @override
  String activityUnlinkedRecordings(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          '$count записів на цьому телефоні: не вдалося визначити, з якого облікового запису їх зроблено. Вони залишаються на телефоні.',
      many:
          '$count записів на цьому телефоні: не вдалося визначити, з якого облікового запису їх зроблено. Вони залишаються на телефоні.',
      few:
          '$count записи на цьому телефоні: не вдалося визначити, з якого облікового запису їх зроблено. Вони залишаються на телефоні.',
      one:
          '$count запис на цьому телефоні: не вдалося визначити, з якого облікового запису його зроблено. Він залишається на телефоні.',
    );
    return '$_temp0';
  }

  @override
  String activityOnThisPhoneSummary(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count записів, збережено лише на цьому телефоні',
      one: '1 запис, збережено лише на цьому телефоні',
    );
    return '$_temp0';
  }

  @override
  String get activityTranscribeAll => 'Транскрибувати все';

  @override
  String homeRowCouldNotFinish(String title) {
    return 'Не вдалося завершити «$title»';
  }

  @override
  String get homeRowCouldNotFinishUntitled => 'Не вдалося завершити розмову';

  @override
  String get homeRecordingCouldNotSend => 'Не вдалося надіслати запис';

  @override
  String get cancelCheckMyOmi => 'Перевірити мій Omi';

  @override
  String get firstMemoryKeepTalking => 'Продовжуйте говорити…';

  @override
  String get firstMemoryGotYourVoice => 'Ваш голос розпізнано';

  @override
  String paywallTrialPerMonth(String price) {
    return '$price/міс.';
  }

  @override
  String paywallTrialSavePercent(int percent) {
    return 'Заощадьте $percent%';
  }

  @override
  String get deviceOnboardingEndConversationSaved => 'Збережено. Розпочато нову розмову.';

  @override
  String get deviceOnboardingDoubleTapMute => 'Вимкнути / увімкнути звук';

  @override
  String get pairingWakeStepPress => 'Натисніть кнопку й утримуйте, доки Omi не завібрує.';

  @override
  String get pairingWakeStepLight =>
      'Знайдіть червоний індикатор: він може світитися постійно або блимати. Червоний означає, що пристрій увімкнений і готовий до сполучення. Він уже червоний? Усе готово.';

  @override
  String get pairingWakeStepClose => 'Покладіть пристрій поруч із телефоном і натисніть «Продовжити».';

  @override
  String get pairingChooseDifferentDevice => 'Вибрати інший пристрій';

  @override
  String get pairingStillConnecting =>
      'Підключення триває… Переконайтеся, що індикатор світиться червоним, а пристрій лежить поруч із телефоном.';

  @override
  String get pairingSwitchingDevice => 'Завершуємо це з\'єднання…';

  @override
  String get pairingHelpTitle => 'Допомога зі сполученням';

  @override
  String get pairingHelpLightTitle => 'Що означає індикатор';

  @override
  String get pairingHelpLightRed => 'Червоний: увімкнений і готовий до сполучення';

  @override
  String get pairingHelpLightBlinking => 'Блимає червоним: увімкнений і чекає, поки телефон налаштує годинник';

  @override
  String get pairingHelpLightBlue => 'Синій: підключений до телефону';

  @override
  String get pairingHelpLightOff =>
      'Індикатор не світиться: пристрій вимкнений або батарея розряджена. Заряджайте кілька хвилин.';

  @override
  String get pairingHelpPowerTitle => 'Увімкнення та вимкнення';

  @override
  String get pairingHelpTurnOn => 'Щоб увімкнути: натисніть кнопку й утримуйте, доки Omi не завібрує.';

  @override
  String get pairingHelpTurnOff => 'Щоб вимкнути: утримуйте кнопку 3 секунди.';

  @override
  String get pairingHelpWaitAfterOff =>
      'Щойно вимкнули пристрій? Зачекайте кілька секунд, перш ніж увімкнути його знову.';

  @override
  String get pairingHelpStillTitle => 'Не вдається підключитися?';

  @override
  String get pairingHelpKeepClose => 'Тримайте Omi поруч із телефоном і ввімкніть Bluetooth.';

  @override
  String get pairingHelpRestart => 'Вимкніть і знову ввімкніть Omi, а потім спробуйте ще раз.';

  @override
  String get pairingHelpOtherDevices => 'Користуєтеся іншим пристроєм? Перегляньте всі підтримувані пристрої';

  @override
  String get connectClaudeTitle => 'Підключити Claude';

  @override
  String get connectClaudeStepCopy => 'Ми скопіюємо посилання на сервер Omi';

  @override
  String get connectClaudeStepAdd => 'Вставте посилання в спеціальний конектор';

  @override
  String get connectClaudeStepApprove => 'Натисніть Add, потім Connect і ввійдіть в Omi';

  @override
  String get connectClaudeStepRoutine => 'Назвіть його Omi і вставте те, що ми скопіювали';

  @override
  String get connectClaudeStepApi => 'Натисніть API, потім Create';

  @override
  String get connectClaudeStepToken => 'Скопіюйте токен, поверніться і вставте його';

  @override
  String get connectClaudePasteEmpty => 'Немає чого вставляти. Спочатку скопіюйте це в Claude.';

  @override
  String get connectClaudeTokenMissing => 'Це не токен. Скопіюйте його в Claude і вставте сюди.';

  @override
  String get connectClaudeRejected => 'Claude не прийняв цей токен. Створіть новий у Claude і вставте його.';

  @override
  String get connectClaudeStepLink => 'Натисніть Done, скопіюйте посилання API, поверніться і вставте його';

  @override
  String get connectClaudeLinkMissing => 'Це не посилання API. Скопіюйте його в Claude і вставте сюди.';

  @override
  String get connectClaudeOpen => 'Скопіювати посилання й відкрити Claude';

  @override
  String get disconnectClaude => 'Від’єднати Claude';

  @override
  String get disconnectClaudeQuestion => 'Від’єднати Claude?';

  @override
  String get disconnectClaudeMessage => 'Claude більше не зможе читати ваші спогади, розмови чи завдання в Omi.';

  @override
  String connectClaudeClientIdHint(String clientId) {
    return 'Якщо Claude попросить OAuth Client ID, введіть $clientId, а поле client secret залиште порожнім.';
  }

  @override
  String get connectAiPromptGearHint => 'Підключіть ChatGPT, Claude або своїх агентів будь-коли в Налаштуваннях.';

  @override
  String get recapNotifyTitle => 'Ваш щоденний підсумок готовий';

  @override
  String get recapNotifyBody =>
      'Omi підсумовує ваш день: найважливіші моменти, рішення та завдання. Увімкніть сповіщення, щоб отримувати кожен підсумок одразу, щойно він буде готовий.';

  @override
  String get recapNotifyAllow => 'Увімкнути сповіщення';

  @override
  String get livePreviewLiveTextReason => 'Дивіться, як ваші слова з\'являються під час розмови.';

  @override
  String paywallTrialFirstChargeOn(String date) {
    return 'Якщо почати сьогодні, перше списання близько $date';
  }

  @override
  String get storageDeleteFromPhone => 'Видалити з цього телефону';

  @override
  String get storageDeleteFromOmi => 'Видалити з вашого Omi';

  @override
  String storageDeletePhoneTitle(String duration) {
    return 'Видалити $duration з цього телефону?';
  }

  @override
  String storageDeleteOmiTitle(String duration) {
    return 'Видалити $duration з вашого Omi?';
  }

  @override
  String get pairingYourDevices => 'Ваші пристрої';

  @override
  String get pairingYourDevicesHint => 'Торкніться пристрою, який хочете підключити.';

  @override
  String get pairingDeviceNearby => 'Поруч';

  @override
  String get pairingDeviceNotNearby => 'Не поруч';

  @override
  String get pairingDeviceChecking => 'Перевірка…';

  @override
  String get pairingDeviceCurrent => 'Поточний пристрій';

  @override
  String get pairingDeviceCouldNotConnect => 'Не вдалося підключитися';

  @override
  String get pairingDeviceOptions => 'Параметри пристрою';

  @override
  String get pairingRemoveDevice => 'Видалити з Omi';

  @override
  String get pairingRemoveDeviceFailed =>
      'Не вдалося видалити цей пристрій. Спробуйте ще раз або видаліть його в Налаштуваннях > Omi > Аксесуари.';

  @override
  String get pairingPairNewDevice => 'Підключити новий пристрій';

  @override
  String get pairingNewDeviceHint =>
      'Вже під\'єднували раніше? Виберіть його вище. Для нового пристрою увімкніть його та тримайте поруч із телефоном.';

  @override
  String get voiceSetupTitle => 'Навчіть Omi розпізнавати голоси';

  @override
  String voiceSetupProgress(int done, int total) {
    return '$done/$total готово';
  }

  @override
  String get voiceSetupReadyTitle => 'Розпізнавання голосу ввімкнено';

  @override
  String voiceSetupReadyCount(int count, int total) {
    return 'Голоси, які розпізнає Omi: $count/$total';
  }

  @override
  String get voiceSetupOwnVoice => 'Ваш голос';

  @override
  String get voiceSetupOwnVoiceDone => 'Omi розпізнає ваш голос';

  @override
  String get voiceSetupOwnVoiceTodo => 'Так Omi не плутатиме вас з іншими';

  @override
  String get voiceSetupCloudAudio => 'Хмарне аудіо';

  @override
  String get voiceSetupCloudAudioDone => 'Записи зберігаються, щоб Omi міг навчатися на них';

  @override
  String get voiceSetupCloudAudioTodo => 'Omi вивчає кожен голос зі збережених записів';

  @override
  String get voiceSetupRemember => 'Запам’ятовувати голоси людей, яких ви називаєте';

  @override
  String get voiceSetupRememberDone => 'Omi зберігає короткий зразок голосу кожної людини, яку ви називаєте';

  @override
  String get voiceSetupRememberTodo => 'Коли ви називаєте когось, Omi зберігає короткий зразок його голосу';

  @override
  String get voiceSetupTurnOn => 'Увімкнути';

  @override
  String get voiceSetupTeach => 'Навчити Omi';

  @override
  String voiceBlockerRememberDetail(String name) {
    return 'Увімкніть це, щоб наступного разу Omi розпізнав $name.';
  }

  @override
  String get voiceBlockerCloudTitle => 'Хмарне аудіо вимкнено';

  @override
  String voiceBlockerCloudDetail(String name) {
    return 'Omi вивчає голоси зі збережених записів. Увімкніть хмарне аудіо, щоб Omi розпізнавав $name.';
  }

  @override
  String get voiceNotSaved => 'Голос не збережено';

  @override
  String get personVoiceSection => 'Голос';

  @override
  String personVoiceRecognized(String name) {
    return 'Omi розпізнає голос $name';
  }

  @override
  String personVoiceLearning(String name) {
    return 'Omi вивчає голос $name…';
  }

  @override
  String get personVoiceNoSample => 'Зразка голосу ще немає';

  @override
  String personVoiceNoSampleDetail(String name) {
    return 'Позначте $name у розмові, і Omi збереже короткий зразок його голосу.';
  }

  @override
  String personVoiceNeedsSeconds(int seconds, String name) {
    return 'Ще приблизно $seconds s чіткого мовлення від $name буде достатньо.';
  }

  @override
  String confidenceNextVoiceSetup(String name) {
    return 'Omi також потрібен зразок голосу $name. Спершу завершіть налаштування голосу в розділі «Люди».';
  }

  @override
  String confidenceNextVoiceLabel(String name) {
    return 'Omi також потрібен зразок голосу $name. Позначте цю людину в розмові.';
  }

  @override
  String peopleDeletePartial(int deleted, int total) {
    return 'Не вдалося видалити всіх: видалено $deleted/$total. Спробуйте ще раз, щоб видалити решту.';
  }

  @override
  String get voiceProfileEndToTeach =>
      'Omi зараз записує розмову. Завершіть її: Omi збереже запис як зазвичай, а потім слухатиме ваш голос.';

  @override
  String get voiceProfileEndAndTeach => 'Завершити розмову й навчити';

  @override
  String get voiceProfileOmiPaused => 'Ваш Omi на паузі. Відновіть запис, щоб навчити Omi вашому голосу.';

  @override
  String get voiceProfileCouldNotResume => 'Не вдалося відновити запис. Спробуйте ще раз.';

  @override
  String get voiceProfileCouldNotEnd => 'Не вдалося завершити розмову. Спробуйте ще раз.';

  @override
  String get voiceSetupReadyEmpty => 'Назвіть когось у розмові, і Omi вивчить голос цієї людини';

  @override
  String get storageOnThisPhone => 'На цьому телефоні';

  @override
  String get storageOnYourOmi => 'На вашому Omi';

  @override
  String storageOnPhoneAndOmi(String phone, String device) {
    return 'На цьому телефоні $phone · На вашому Omi $device';
  }

  @override
  String storageDeletePendingTitle(String duration) {
    return 'Видалити $duration аудіо?';
  }

  @override
  String phoneKeptAudioTitle(String duration) {
    return '$duration на вашому телефоні';
  }

  @override
  String get phoneKeptAudioSubtitle =>
      'Omi залишив це на вашому телефоні. Ваш телефон безкоштовно виконає транскрипцію під час заряджання.';

  @override
  String get phoneKeptAudioTranscribing => 'Триває транскрибування на цьому телефоні…';

  @override
  String get phoneKeptAudioSettingUp => 'Підготовка транскрибування на телефоні';

  @override
  String get phoneKeptAudioWaitingForWifi => 'Підключіться до Wi-Fi, щоб налаштувати транскрибування на телефоні';

  @override
  String get phoneKeptAudioUnsupported =>
      'Цей телефон не може виконувати транскрипцію на пристрої. Оновіть до Omi Pro для хмарної транскрипції.';

  @override
  String get processOnPhoneNow => 'Транскрибувати на цьому телефоні';

  @override
  String get useThisMonthsMinutes => 'Використати хвилини цього місяця';

  @override
  String get phoneKeptUploadStarted => 'Завантаження з використанням хвилин цього місяця';

  @override
  String cloudHeldAudioTitle(String duration) {
    return '$duration очікує';
  }

  @override
  String get heldAudioWaitingTitle => 'Очікує обробки';

  @override
  String get heldAudioWaitingStatus => 'Очікує обробки';

  @override
  String get heldAudioKeptNotice => 'Збережено на вашому телефоні. Наші сервери зберігають його 60 днів.';

  @override
  String get heldAudioUpgradeToProcess => 'Оновіть план, щоб обробити зараз';

  @override
  String get cloudHeldAudioBody => 'Обробка зараз використає хвилини цього місяця, починаючи з найновіших записів.';

  @override
  String get cloudHeldAudioProcessing => 'Обробка';

  @override
  String heldProcessStarted(String duration) {
    return 'Обробляється $duration';
  }

  @override
  String heldProcessPartial(String processed, String left) {
    return 'Обробляється $processed. $left не вмістилося у хвилини цього місяця.';
  }

  @override
  String get heldProcessNoMinutes => 'На цей місяць хвилин не залишилося';

  @override
  String get heldProcessNothingWaiting => 'Немає записів, що очікують обробки';

  @override
  String get onDeviceChargingOnly => 'Завантажувати лише під час заряджання';

  @override
  String get onDeviceModelChoice => 'Модель';

  @override
  String get onDeviceModelChoiceBody =>
      'Кожна модель підтримує різні мови. Завантажується лише та, якою ви користуєтеся.';

  @override
  String get onDeviceModelAuto => 'Автоматично';

  @override
  String onDeviceModelAutoValue(String model) {
    return 'Автоматично ($model)';
  }

  @override
  String onDeviceModelAutoBody(String model) {
    return 'Вибирає модель для мови транскрибування. Ви використовуєте $model.';
  }

  @override
  String get onDeviceModelParakeetBody =>
      '25 європейських мов, зокрема англійська, іспанська, французька, німецька, італійська, португальська, польська, нідерландська, російська та українська.';

  @override
  String get onDeviceModelSenseVoiceBody => 'Китайська, кантонська, японська, корейська та англійська.';

  @override
  String get onDeviceModelWhisperSmallBody =>
      'Майже 100 мов. Використовуйте цю модель, якщо інші не підтримують вашу мову.';

  @override
  String get onDeviceModelWhisperBaseBody => 'Майже 100 мов. Менша й швидша, але менш точна.';

  @override
  String get onDeviceModelLowMemory =>
      'У цьому телефоні менше ніж 6 GB пам’яті, тому замість більших моделей використовується Whisper base.';

  @override
  String get onDeviceModelSwitchTitle => 'Змінити мовну модель?';

  @override
  String onDeviceModelSwitchMessage(String model, String size) {
    return 'Поточну модель буде видалено з цього телефона, а $model ($size) завантажиться.';
  }

  @override
  String get onDeviceModelSwitch => 'Змінити';

  @override
  String get firmwareBatteryNeedsCharger =>
      'Покладіть Omi на зарядний пристрій, щоб оновити. Показання батареї можуть бути застарілими.';

  @override
  String get pairingDeviceStillConnecting => 'Триває підключення · тримайте пристрій поруч із телефоном';

  @override
  String get pairingDeviceTapToRetry => 'Торкніться, щоб спробувати ще раз';

  @override
  String get pairingStopConnecting => 'Скасувати підключення';

  @override
  String pairingNotNearbyCount(int count) {
    return 'Немає поруч ($count)';
  }

  @override
  String get recapRecordedTitle => 'Записано';

  @override
  String get recapRecordedExplainer => 'Мовлення, записане в розмовах цього підсумку.';

  @override
  String get recapScreenTimeTitle => 'Екранний час';

  @override
  String get recapScreenTimeExplainer => 'З Omi для Mac. Перерви понад 5 хвилин не враховуються.';

  @override
  String get recapNoMemories => 'У цьому підсумку немає нових спогадів.';

  @override
  String get recapNoTasks => 'У цьому підсумку немає нових завдань.';

  @override
  String get newOwnerOfferTitle => 'Перш ніж піти';

  @override
  String get newOwnerOfferSubtitle => 'Отримайте перший рік Omi Pro за одноразовою ціною для нових власників.';

  @override
  String get newOwnerOfferPeriod => 'за перший рік';

  @override
  String newOwnerOfferThen(String regular) {
    return 'Потім $regular/рік. Скасовуйте будь-коли.';
  }

  @override
  String newOwnerOfferEnds(String date) {
    return 'Пропозиція закінчується $date';
  }

  @override
  String get newOwnerOfferCta => 'Отримати пропозицію';

  @override
  String newOwnerOfferFinePrint(String price, String regular) {
    return 'Сьогодні списується $price. Підписка продовжується за $regular/рік, якщо ви не скасуєте її в «Налаштування > План та використання».';
  }

  @override
  String newOwnerOfferRowMinutesMeta(String price, String date) {
    return 'Перший рік Pro за $price до $date';
  }

  @override
  String get newOwnerOfferLastDayTitle => 'Останній день ціни для нових власників';

  @override
  String newOwnerOfferLastDayMeta(String price, String date) {
    return 'Пропозиція $price за перший рік Pro закінчується $date';
  }

  @override
  String get connectAgentAdd => 'Додати агента';

  @override
  String get connectAgentAddTitle => 'Додати агента';

  @override
  String get connectAgentAddHint => 'Claude Code, Codex, мій асистент…';

  @override
  String get connectAgentAddNameEmpty => 'Введіть назву агента.';

  @override
  String connectAgentAddNameTooLong(int max) {
    return 'Використайте не більше ніж $max символів.';
  }

  @override
  String get connectAgentAddNameReserved => 'Використайте назву без «(Omi app)».';

  @override
  String connectAgentAddNameTaken(String name) {
    return 'Ви вже підключили агента з назвою $name. Натомість відкрийте його зі списку.';
  }

  @override
  String get connectAgentKeyCopiedNote =>
      'Ключ скопійовано. Вставте його лише до сховища секретів вашого агента, а потім очистіть буфер обміну.';

  @override
  String get connectAgentCopyKeyQuestion => 'Скопіювати сам ключ?';

  @override
  String connectAgentCopyKeyMessage(String name) {
    return 'Будь-хто, хто має цей ключ, може читати ваші спогади та розмови в Omi, доки ви його не відкличете. Вставляйте його лише до сховища секретів $name, ніколи не вставляйте до чату.';
  }

  @override
  String get connectAgentCopyKey => 'Копіювати ключ';

  @override
  String get connectAgentKeyWhat => 'Ключ';

  @override
  String disconnectAgentQuestion(String name) {
    return 'Відключити $name?';
  }

  @override
  String get connectMuseStepPrompt => 'Вставте запит у Muse';

  @override
  String get connectMuseStepClientId => 'Введіть ID клієнта Omi';

  @override
  String get connectMuseStepApprove => 'Відкрийте посилання та увійдіть до Omi';

  @override
  String get connectMuseCopyClientId => 'Копіювати ID клієнта';

  @override
  String get connectMuseClientIdWhat => 'ID клієнта';

  @override
  String get homeAgentCardTitle => 'Підключіть AI-інструменти, якими ви вже користуєтеся, до Omi';

  @override
  String get onboardingAiToolsTitle => 'Який ШІ ви використовуєте?';

  @override
  String get onboardingAiToolsOther => 'Інше';

  @override
  String get moreAgents => 'Більше агентів';

  @override
  String get moreApps => 'Більше додатків';

  @override
  String get connectAgentAgents => 'Агенти';

  @override
  String get connectAgentWaitingToConnect => 'Очікує підключення';

  @override
  String get connectAgentLinkOnce => 'Посилання працює лише один раз і діє 1 годину.';

  @override
  String get connectAgentNewLinkShort => 'Нове посилання';

  @override
  String get onboardingAiToolsNone => 'Я не використовую AI-інструменти';

  @override
  String get onboardingAiToolsPick => 'Виберіть один, щоб підключити його до Omi.';

  @override
  String get deviceLinkNotConnected => 'Не підключено';

  @override
  String deviceLinkNotConnectedSince(String time) {
    return 'Не підключено з $time';
  }

  @override
  String deviceLinkNotNearby(String device) {
    return 'Поруч немає $device';
  }

  @override
  String get deviceLinkNotNearbyHint => 'Піднесіть ближче або перевірте, чи він заряджений';

  @override
  String get yourDaysTitle => 'Ваші дні';

  @override
  String get yourDaysPreviousWeek => 'Попередній тиждень';

  @override
  String get yourDaysNextWeek => 'Наступний тиждень';

  @override
  String get yourDaysPreviousMonth => 'Попередній місяць';

  @override
  String get yourDaysNextMonth => 'Наступний місяць';

  @override
  String get yourDaysLoadFailed => 'Не вдалося завантажити ваші дні';

  @override
  String get yourDaysCountsPartial => 'Деяких розмов може не бути в цих підрахунках';

  @override
  String get yourDaysAskAboutWeek => 'Запитати про цей тиждень';

  @override
  String get yourDaysTodaySoFar => 'Сьогодні поки що';

  @override
  String yourDaysRecapTonight(String time) {
    return 'підсумок сьогодні о $time';
  }

  @override
  String get yourDaysNoRecapYet => 'Підсумку ще немає';

  @override
  String get yourDaysWriteRecap => 'Написати підсумок';

  @override
  String get yourDaysWriting => 'Пишемо…';

  @override
  String get yourDaysNothingRecorded => 'Нічого не записано';

  @override
  String get yourDaysLight => 'Мало';

  @override
  String get yourDaysBusy => 'Багато';

  @override
  String yourDaysDayCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count днів',
      one: '1 день',
    );
    return '$_temp0';
  }

  @override
  String get yourDaysSummarize => 'Підсумувати ці дні';

  @override
  String get yourDaysAsk => 'Запитати про них';

  @override
  String get yourDaysSeeConversations => 'Переглянути розмови';

  @override
  String yourDaysSummarizePrompt(String range) {
    return 'Підсумуй мої дні ($range): що сталося, які рішення ухвалено та що ще залишається невирішеним.';
  }

  @override
  String get activityLogTitle => 'Журнал активності';

  @override
  String get activityLogChangesTitle => 'Зміни від Omi';

  @override
  String get activityLogHistoryTitle => 'Історія обробки';

  @override
  String get activityLogHistoryEmpty => 'Немає даних';

  @override
  String get activityLogAllChanges => 'Усі зміни';

  @override
  String activityLogTidiedPeople(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Упорядковано $count осіб',
      one: 'Упорядковано 1 особу',
    );
    return '$_temp0';
  }

  @override
  String activityLogChangedMemories(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Оновлено $count спогадів',
      one: 'Оновлено 1 спогад',
    );
    return '$_temp0';
  }

  @override
  String activityLogChangedTasks(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Оновлено $count завдань',
      one: 'Оновлено 1 завдання',
    );
    return '$_temp0';
  }

  @override
  String activityLogFixedTerms(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Виправлено $count написань',
      one: 'Виправлено 1 написання',
    );
    return '$_temp0';
  }

  @override
  String activityLogChangedConversations(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Оновлено $count розмов',
      one: 'Оновлено 1 розмову',
    );
    return '$_temp0';
  }

  @override
  String activityLogMadeChanges(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Зроблено $count змін',
      one: 'Зроблено 1 зміну',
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
      other: 'Dream упорядкував $count осіб',
      one: 'Dream упорядкував 1 особу',
    );
    return '$_temp0';
  }

  @override
  String dayPageDreamChanges(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Dream зробив $count змін',
      one: 'Dream зробив 1 зміну',
    );
    return '$_temp0';
  }

  @override
  String phoneOnlyCardTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count записів лише на цьому телефоні',
      one: '1 запис лише на цьому телефоні',
    );
    return '$_temp0';
  }

  @override
  String phoneOnlySendBefore(String date) {
    return 'Надіслати до $date';
  }

  @override
  String get phoneOnlyTapToTryAgain => 'Торкніться, щоб спробувати ще раз';

  @override
  String get phoneOnlyRecordingPaused => 'Запис призупинено';

  @override
  String get phoneOnlySheetTitle => 'Лише на цьому телефоні';

  @override
  String get phoneOnlySheetBody => 'Omi може транскрибувати аудіо віком до 60 днів.';

  @override
  String phoneOnlyDaysLeft(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Залишилося $count днів',
      one: 'Залишився 1 день',
      zero: 'Останній день',
    );
    return '$_temp0';
  }

  @override
  String get phoneOnlyTranscribeAll => 'Транскрибувати все';

  @override
  String get phoneOnlyTranscribeBoth => 'Транскрибувати обидва';

  @override
  String get phoneOnlyRemindLater => 'Нагадати за 3 дні';

  @override
  String get phoneOnlySaveAudio => 'Зберегти аудіо';

  @override
  String get phoneOnlySaveAll => 'Зберегти все';

  @override
  String get phoneOnlySaveFailed => 'Не вдалося зберегти аудіо.';

  @override
  String get phoneOnlyTooOld => 'Занадто старий для транскрипції';

  @override
  String get yourDaysAskWeekDraft => 'Підсумуй цей тиждень';

  @override
  String get yourDaysAskDaysDraft => 'Підсумуй ці дні';

  @override
  String activityLogMoreChanges(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '+ще $count',
      one: '+ще 1',
    );
    return '$_temp0';
  }

  @override
  String get connectAgentIntroTitle => 'Підключіть Omi до своїх ШІ-агентів';

  @override
  String get onboardingAiToolsMemoryTitle => 'Додайте пам’ять своєму ШІ';

  @override
  String get onboardingAgentExample1 => 'Прії потрібен рахунок Halvorsen до четверга. Підготувати чернетку?';

  @override
  String get onboardingAgentExample2 => 'Маркус хоче обговорити ціни у вівторок о 10:00. Надіслати запрошення?';

  @override
  String get onboardingAgentExample3 =>
      'За словами Дани, від виправлення онбордингу залежить продовження. Скласти відповідь?';

  @override
  String get onboardingAgentExample4 => 'За словами Лени, виїзну зустріч перенесли в Ешвілл. Перебронювати готель?';

  @override
  String get onboardingAgentExample5 => 'Джуну потрібна анкета з безпеки до дзвінка з Acme. Почати заповнювати?';

  @override
  String get onboardingAgentExample6 => 'Інес каже, раді потрібні дані про відтік, а не виручку. Переробити звіт?';

  @override
  String get onboardingAgentExample7 => 'Том переніс вашу 1:1 на середу й просить спершу чернетку дорожньої карти.';

  @override
  String get onboardingAgentExample8 => 'Кенджі просить лишити 5 кандидатів до 14-го. Скоротити список?';

  @override
  String get onboardingAgentExample9 => 'Ви обіцяли Бену відповісти про ціну пілоту після дзвінка. Скласти чернетку?';

  @override
  String get onboardingAgentExample10 => 'Команді Рози потрібен письмовий план міграції до огляду в понеділок.';

  @override
  String get onboardingAgentExample11 => 'У Мії день народження в суботу. Вона згадала синю куртку. Знайти її?';

  @override
  String get onboardingAgentExample12 => 'У червні бабусі виповниться 90. Нагадати зателефонувати їй того тижня?';

  @override
  String get onboardingAgentExample13 => 'Джона хоче набір із червоним роботом на день народження. Пошукати?';

  @override
  String get onboardingAgentExample14 => 'Виступ Кейко в четвер о 18:00. Перенести ваш дзвінок на інший час?';

  @override
  String get onboardingAgentExample15 => 'Сестра Раві приїде в п’ятницю. Запропонувати ідеї для вечері на чотирьох?';

  @override
  String get onboardingAgentExample16 => 'Ваша річниця 14-го. Ви казали, що Марен хоче програвач вінілу.';

  @override
  String get onboardingAgentExample17 => 'Хана попросила ваш рецепт хлібної закваски. Надіслати?';

  @override
  String get onboardingAgentExample18 => 'У квітні вашій мамі 60. Почати планувати поїздку до Кіото?';

  @override
  String get onboardingAgentExample19 => 'Ви обіцяли Нур фото зі свята Ід. Надіслати їх зараз?';

  @override
  String get onboardingAgentExample20 =>
      'Дев прилітає в п’ятницю о 9:40. Ви казали, що зустрінете його. Додати в календар?';

  @override
  String get onboardingAgentExample21 => 'Сантехнік прийде у вівторок з 8 до 12. Зарезервувати цей ранок?';

  @override
  String get onboardingAgentExample22 =>
      'Механік каже, гальма обійдуться в \$640 і їх треба зробити до березня. Нагадати?';

  @override
  String get onboardingAgentExample23 => 'Пані Окафор просить здати бланк на екскурсію до понеділка. Нагадати?';

  @override
  String get onboardingAgentExample24 =>
      'Орендодавець піднімає оренду до \$1 850 з 1 лютого. Перевірити дату сповіщення?';

  @override
  String get onboardingAgentExample25 =>
      'Ви казали, що яйця й вівсяне молоко закінчилися. Додати і те, й інше до списку?';

  @override
  String get onboardingAgentExample26 => 'Службовець каже, що паспорт чинний до травня. Почати оформлення нового?';

  @override
  String get onboardingAgentExample27 => 'Піаніно тепер щочетверга о 16:15. Змінити час, коли забираєте Маю?';

  @override
  String get onboardingAgentExample28 => 'Ветеринар каже, що Бісквіту час на щеплення 3 березня. Записати його?';

  @override
  String get onboardingAgentExample29 => 'У п’ятницю відділ дозволів зачиняється о 16:00. Може, піти в четвер?';

  @override
  String get onboardingAgentExample30 => 'Бухгалтер просить чеки до 31 січня. Створити папку?';

  @override
  String get onboardingAgentExample31 => 'Ви хотіли вчити португальську. Виділити 10 хвилин на день?';

  @override
  String get onboardingAgentExample32 => 'Ви назвали рамен на 5-й найкращим у місті. Заклад збережено.';

  @override
  String get onboardingAgentExample33 => 'Ви тричі згадали марафон цього тижня. Скласти план тренувань?';

  @override
  String get onboardingAgentExample34 =>
      'Троє людей радили ту саму книжку про Кіото. Вона вже у вашому списку читання.';

  @override
  String get onboardingAgentExample35 => 'Ви збиралися передзвонити татові. Виділити 20 хвилин у неділю?';

  @override
  String get onboardingAgentExample36 => 'Збережено вашу ідею з дороги додому: мінібібліотека у вестибюлі.';

  @override
  String get onboardingAgentExample37 => 'Ви хочете в четвер спитати Маю про роботу. Підготувати нотатки?';

  @override
  String get onboardingAgentExample38 => 'Конспект лекції: три головні ідеї та ваше запитання. Показати?';

  @override
  String get onboardingAgentExample39 => 'За вечерею ви казали, що Лісабон був у 2019-му, а не 2018-му. Перевірити?';

  @override
  String get onboardingAgentExample40 => 'На прогулянці ви обіцяли Джен надіслати рецепт. Надіслати зараз?';

  @override
  String get onboardingAgentExample41 => 'Донька тричі питала про Місяць. Підготувати пояснення для дитини?';

  @override
  String get onboardingAgentExample42 => 'Ви назвали підрядника «той чоловік із фургоном». Показати його номер?';

  @override
  String get onboardingAgentExample43 => 'У коридорі ви сказали: «Повернімося до бюджету в четвер». Додати в календар?';

  @override
  String get onboardingAgentExample44 => 'У суботу ви збиралися бігти 5 км. Усе в силі? Нагадати о 6:30?';

  @override
  String get onboardingAgentExample45 => 'Ви сказали Ані, що поїздку в Берлін скасовано. Скасувати бронь у готелі?';

  @override
  String get onboardingAgentExample46 =>
      'Ви казали, що тайський ресторан зачиняється о 22:00. Уже 21:40. Зателефонувати?';

  @override
  String get onboardingAgentExample47 => 'Ви казали, що базилік в’яне. Нагадати полити?';

  @override
  String get homeListeningHintMessage => 'Говоріть як зазвичай. Підсумок з\'явиться за кілька хвилин після завершення.';

  @override
  String get homeSampleConversationTitle => 'Ваш перший день з Omi';

  @override
  String get homeSampleConversationLabel => 'Приклад';

  @override
  String get homeSampleConversationSummary =>
      'Стоматологія має перенести вашу чистку зубів із четверга. Запропонували пʼятницю о 10 і залишать час, якщо ви передзвоните до середи.';

  @override
  String get homeSampleConversationTask => 'Зателефонувати в стоматологію до середи й підтвердити пʼятницю о 10';

  @override
  String get homeSampleConversationLine1 =>
      'Добрий день, це стоматологія. Нам потрібно перенести вашу чистку в четвер.';

  @override
  String get homeSampleConversationLine2 => 'Пʼятниця може підійти. Я перевірю й передзвоню.';

  @override
  String get homeSampleConversationLine3 =>
      'Добре. У пʼятницю о 10 вільно. Зателефонуйте до середи, і ми його залишимо.';

  @override
  String phoneOnlySavePreparing(int done, int total) {
    final intl.NumberFormat doneNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String doneString = doneNumberFormat.format(done);
    final intl.NumberFormat totalNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String totalString = totalNumberFormat.format(total);

    return 'Підготовка $doneString з $totalString';
  }

  @override
  String phoneOnlySavePartial(int saved, int total, int failed) {
    final intl.NumberFormat savedNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String savedString = savedNumberFormat.format(saved);
    final intl.NumberFormat totalNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String totalString = totalNumberFormat.format(total);
    final intl.NumberFormat failedNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String failedString = failedNumberFormat.format(failed);

    return 'Збережено: $savedString з $totalString файлів. Не вдалося прочитати: $failedString.';
  }

  @override
  String phoneOnlySaveNoSpace(int gigabytes) {
    final intl.NumberFormat gigabytesNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String gigabytesString = gigabytesNumberFormat.format(gigabytes);

    return 'Недостатньо вільного місця. Для збереження цього аудіо потрібно близько $gigabytesString ГБ.';
  }

  @override
  String phoneOnlySaveUnmatchedTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Записи, які не вдається пов\'язати з вашим акаунтом: $count',
      one: '1 запис не вдається пов\'язати з вашим акаунтом',
    );
    return '$_temp0';
  }

  @override
  String phoneOnlySaveUnmatchedMessage(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Вони можуть бути з іншого акаунта, який використовувався на цьому телефоні.',
      one: 'Він може бути з іншого акаунта, який використовувався на цьому телефоні.',
    );
    return '$_temp0';
  }

  @override
  String get phoneOnlyDownloadAll => 'Завантажити все';

  @override
  String get captureCheckSttKey => 'Перевірте API-ключ';

  @override
  String get captureSttAudioRefused => 'Частину аудіо не транскрибовано';

  @override
  String get capturePhoneWarm => 'Телефон нагрівається, пауза';

  @override
  String cancelOfferMoreDaysBody(int days, String date) {
    return 'Отримайте ще $days днів безкоштовно. Тепер ваш пробний період триває до $date.';
  }

  @override
  String cancelOfferMoreDaysAccept(int days) {
    return 'Отримати ще $days днів безкоштовно';
  }

  @override
  String cancelOfferMoreDaysApplied(String date) {
    return 'Готово. Тепер ваш безкоштовний пробний період триває до $date.';
  }

  @override
  String cancelOfferPerMonthFirstYear(String price) {
    return '$price/міс. у перший рік';
  }

  @override
  String cancelOfferPerMonthNextYear(String price) {
    return '$price/міс. у наступний рік';
  }

  @override
  String cancelOfferBilledYearly(String amount, String date, String renewal) {
    return 'Оплата раз на рік: $amount $date, потім $renewal на рік. Сьогодні нічого не списується.';
  }

  @override
  String cancelOfferSwitchToYearly(String amount, String date, String renewal) {
    return 'Ваш план переходить на річну оплату. Оплата раз на рік: $amount $date, потім $renewal на рік. Сьогодні нічого не списується.';
  }

  @override
  String cancelOfferStayPerMonth(String price) {
    return 'Залишитися за $price/міс.';
  }

  @override
  String cancelOfferBilledApplied(String amount, String date) {
    return 'Готово. Сума $amount буде списана $date.';
  }

  @override
  String cancelOfferConfirmTitle(String amount, String date) {
    return '$amount буде списано $date';
  }

  @override
  String cancelOfferConfirmBody(String price, String renewal) {
    return 'Це $price/міс. протягом року, потім $renewal на рік. Сьогодні нічого не списується.';
  }

  @override
  String cancelOfferConfirmSwitchBody(String price, String renewal) {
    return 'Ваш план переходить на річну оплату. Це $price/міс. протягом року, потім $renewal на рік. Сьогодні нічого не списується.';
  }

  @override
  String get cancelOfferConfirmKeep => 'Зберегти мій план';

  @override
  String get cancelTrialTitle30 => '30 днів безкоштовно';

  @override
  String get cancelTrialTitle45 => 'Ще 15 днів безкоштовно';

  @override
  String get cancelTrialSub30 => 'Тиждень минає швидко. Увесь місяць за наш рахунок.';

  @override
  String get cancelTrialSub45 => 'Ще не вирішили? Не поспішайте, це за наш рахунок.';

  @override
  String get cancelTrialBadge => 'Одноразова пропозиція';

  @override
  String get cancelTrialWas7 => '7 днів';

  @override
  String get cancelTrialWas30 => '30 днів';

  @override
  String get cancelTrialFree30 => '30 днів\nбезкоштовно';

  @override
  String get cancelTrialFree45 => '45 днів\nбезкоштовно';

  @override
  String get cancelTrialUnit => 'Omi Pro';

  @override
  String get cancelTrialToday => '\$0 сьогодні';

  @override
  String get cancelTrialTodayBody => 'Усе в Pro залишається доступним.';

  @override
  String get cancelTrialReminder => 'Без сюрпризів';

  @override
  String get cancelTrialReminderBody => 'Нагадаємо за 3 дні до завершення.';

  @override
  String cancelTrialTermsYear(String date, String price) {
    return 'Безкоштовно до $date, потім $price на рік. До цього можна скасувати будь-коли.';
  }

  @override
  String cancelTrialTermsMonth(String date, String price) {
    return 'Безкоштовно до $date, потім $price на місяць. До цього можна скасувати будь-коли.';
  }

  @override
  String get cancelTrialAccept30 => 'Отримати 30 днів безкоштовно';

  @override
  String get cancelTrialAccept45 => 'Отримати ще 15 днів безкоштовно';

  @override
  String cancelPaidTitleMonth(String price) {
    return 'Наступний місяць за $price';
  }

  @override
  String get cancelPaidTitleYear => 'Оплатимо половину наступного року';

  @override
  String get cancelPaidSubtitle => 'Залишайтеся з Omi Pro й збережіть усі свої переваги.';

  @override
  String cancelPaidAcceptMonth(String price) {
    return 'Отримати місяць за $price';
  }

  @override
  String get cancelPaidAcceptYear => 'Отримати 6 місяців безкоштовно';

  @override
  String get cancelPaidFreeYear => '6 місяців\nбезкоштовно';

  @override
  String get cancelPaidUnitYear => 'у наступному році передплати';

  @override
  String get cancelPaidUnitMonth => 'за повний місяць Omi Pro';

  @override
  String cancelPaidTodayYear(String date) {
    return 'Передплату оплачено до $date.';
  }

  @override
  String cancelPaidTodayMonth(String price, String date) {
    return 'Ваш місяць за $price почнеться $date.';
  }

  @override
  String get cancelPaidFact => 'Усе залишиться доступним';

  @override
  String get cancelPaidFactBody => 'Збережіть усі можливості Omi Pro.';

  @override
  String cancelPaidTermsMonth(String price, String date, String renewal, String renewalDate) {
    return 'Платіж $price буде списано $date, далі $renewal на місяць із $renewalDate. Скасувати можна будь-коли.';
  }

  @override
  String cancelPaidTermsYear(String price, String date, String renewal, String renewalDate) {
    return 'Платіж $price за рік буде списано $date, далі $renewal на рік із $renewalDate. Скасувати можна будь-коли.';
  }

  @override
  String get deviceCalendarTitle => 'Календар пристрою';

  @override
  String get deviceCalendarConnectBody => 'Синхронізуйте календарі з цього пристрою для нотаток із зустрічей та чату.';

  @override
  String get deviceCalendarAccessOff => 'Доступ до календаря вимкнено. Увімкніть його в Налаштуваннях.';

  @override
  String get deviceCalendarNoCalendars => 'На цьому пристрої немає календарів.';

  @override
  String get deviceCalendarOnThisDevice => 'На цьому пристрої';

  @override
  String get deviceCalendarSynced => 'Календар синхронізовано';

  @override
  String get paywallTrialMonthlyNoTrial => 'Без безкоштовного пробного періоду';

  @override
  String paywallTrialChargedToday(String price) {
    return '$price, списання сьогодні';
  }

  @override
  String get paywallPlanHeadline => 'Ось що дає Omi Pro.';

  @override
  String get syncWaitingAutoRetry =>
      'Ваше аудіо збережено на цьому телефоні. Omi і надалі намагатиметься автоматично завантажити його.';

  @override
  String get syncBackupChecking => 'Omi перевіряє, чи сервер отримав усе аудіо, записане наживо.';

  @override
  String syncDeleteWholeRecording(int count) {
    return 'Це видалить усі аудіофайли цього запису ($count).';
  }

  @override
  String syncPhonePending(String duration) {
    return '$duration на цьому телефоні без підтвердженої транскрипції';
  }

  @override
  String get syncReviewRecordings => 'Переглянути записи';

  @override
  String syncPhoneReviewBody(String duration) {
    return 'Надіслати $duration записів із цього телефону до Omi для транскрипції? Це використає хмарні хвилини.';
  }

  @override
  String get syncSendToCloud => 'Надіслати в хмару';

  @override
  String get syncKeepOnPhone => 'Залишити на телефоні';

  @override
  String get syncPhoneReviewFailed =>
      'Ці записи наразі недоступні для хмарної транскрипції. Будь ласка, спробуйте пізніше.';

  @override
  String get checkingRecording => 'Перевірка запису…';

  @override
  String get noFailedRecordings => 'Немає невдалих записів';

  @override
  String get reprocessShort => 'Обробити повторно';

  @override
  String chatSourcesCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count джерел',
      one: '1 джерело',
    );
    return '$_temp0';
  }

  @override
  String get taskProjects => 'Проєкти';

  @override
  String get taskProjectUnknown => 'Проєкт недоступний';

  @override
  String get taskProjectNew => 'Новий проєкт';

  @override
  String get taskProjectRename => 'Перейменувати проєкт';

  @override
  String get taskProjectArchive => 'Архівувати проєкт';

  @override
  String get taskProjectRestore => 'Відновити проєкт';

  @override
  String get taskProjectAnchor => 'Виберіть непризначене завдання, щоб почати цей проєкт.';

  @override
  String get taskProjectName => 'Назва проєкту';

  @override
  String get taskProjectMove => 'Перемістити до проєкту';

  @override
  String get taskProjectError => 'Не вдалося оновити проєкт. Спробуйте ще раз.';

  @override
  String get taskProjectLoadError => 'Не вдалося завантажити проєкти.';

  @override
  String get taskProjectPartial =>
      'Деякі завдання не вдалося перемістити. Переконайтеся, що проєкт і завдання мають спільну ціль.';

  @override
  String get taskProjectArchived => 'Архівовано';

  @override
  String get taskProjectMismatch => 'Виберіть відкритий проєкт із такою самою ціллю.';

  @override
  String taskProjectAuto(String name) {
    return 'Додано до $name';
  }

  @override
  String get taskProjectCreateFailed => 'Не вдалося створити новий проєкт. Можливо, це завдання вже має проєкт.';

  @override
  String get projectCreateAction => 'Створити проєкт';

  @override
  String get projectFirstTask => 'Перше завдання';

  @override
  String get projectChooseTask => 'Вибрати наявне завдання';

  @override
  String get projectNoProjects => 'Проєктів ще немає';

  @override
  String get projectEmptyHint => 'Групуйте пов\'язані завдання в проєкті, щоб тримати їх разом.';

  @override
  String get projectAlreadyExists => 'Проєкт з такою назвою вже існує.';

  @override
  String get projectArchivedHint => 'Відновіть цей проєкт перед додаванням завдань.';

  @override
  String get projectSavedTaskRetry => 'Завдання збережено. Спробуйте ще раз, щоб завершити створення проєкту.';

  @override
  String get projectUseTask => 'Використати це завдання';

  @override
  String get projectChooseTitle => 'Вибрати завдання';

  @override
  String get projectCreatedFeedback => 'Проєкт створено';

  @override
  String get taskProjectPickerTitle => 'Проєкт';

  @override
  String get syncDetailsWaitingToUpload => 'Очікує на завантаження';

  @override
  String get syncDetailsOnDeviceOnly => 'Лише на пристрої';

  @override
  String get dreamReportExplainer =>
      'Dream наводить лад у вашому обліковому записі у фоновому режимі. Він виправляє одруки та неправильно почуті імена у ваших розмовах, об\'єднує дублікати та перетворює те, про що ви говорите, на спогади й запропоновані завдання.';

  @override
  String get dreamReportPassExplainer =>
      'Кожен запуск — це прохід: одна перевірка того, що змінилося у вашому обліковому записі з моменту попереднього. Будь-яку зміну, яку вносить Dream, можна скасувати в розділі «Останні зміни».';

  @override
  String get googleTasksDueDateOnly =>
      'Ваші завдання синхронізуються з вашим обліковим записом Google Tasks. Google Tasks зберігає дату завершення, але не час, тому власні нагадування Omi все одно сповістять вас у призначений вами час.';

  @override
  String get phoneRecordingsPickerTitle => 'Записи на пристрої';

  @override
  String get phoneRecordingsPickerHint =>
      'Виберіть записи для транскрибування в хмарі. Нічого не надсилатиметься, доки ви не підтвердите.';

  @override
  String get phoneRecordingsSearch => 'Пошук за днем або часом';

  @override
  String get phoneRecordingFromOmi => 'З Omi';

  @override
  String phoneRecordingsSelected(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Вибрано $count записів',
      one: 'Вибрано 1 запис',
    );
    return '$_temp0';
  }

  @override
  String phoneRecordingsSendDuration(String duration) {
    return 'Надіслати $duration у хмару';
  }

  @override
  String phoneRecordingsSendTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Надіслати $count записів у хмару?',
      one: 'Надіслати 1 запис у хмару?',
    );
    return '$_temp0';
  }

  @override
  String get storageSavedBackupsTitle => 'Резервні копії збережених розмов';

  @override
  String get storageSavedBackupsSubtitle =>
      'Ваші розмови вже збережено. Видалення цих телефонних копій звільнить місце, але короткі фрагменти, які пропустила транскрипція на пристрої, відновити не вдасться.';

  @override
  String get storageDeleteBackups => 'Видалити резервні копії з цього телефона';

  @override
  String storageDeleteBackupsTitle(String duration) {
    return 'Видалити $duration резервних копій розмов?';
  }

  @override
  String get storageDeleteBackupsMessage =>
      'Ваші збережені розмови залишаться. Короткі фрагменти, які пропустила транскрипція на пристрої, надалі не вдасться відновити з цих копій. Під час їх видалення синхронізацію буде призупинено.';

  @override
  String storageDeleteAllBackupsNote(String duration) {
    return 'Також буде видалено $duration резервних копій збережених розмов. Короткі фрагменти, які пропустила транскрипція на пристрої, надалі відновити не вдасться.';
  }

  @override
  String get diagnosticsHistoryUnavailable => 'Історія підключень недоступна';

  @override
  String get beeAudioKeyTitle => 'Аудіоключ Bee';

  @override
  String get beeAudioKeyIntro =>
      'Прошивка Bee 0.6.1 і новіші шифрують аудіо. Omi розшифровує його на цьому телефоні ключем вашого браслета. Браслет, який уже має ключ, не прийме новий, тому Omi потрібен ключ, який він уже використовує. Отримайте його через вхід у Bee або вставте, якщо він у вас є. Ключ достатньо отримати один раз, далі він використовується повторно.';

  @override
  String get beeAudioKeyStoredNone => 'Для цього браслета ключ не збережено';

  @override
  String get beeAudioKeyStoredToken => 'Збережено: повний токен ключа Bee';

  @override
  String get beeAudioKeyStoredBareKey => 'Збережено: 16-байтовий аудіоключ';

  @override
  String beeAudioKeyLastConnection(String status) {
    return 'Останнє підключення: $status';
  }

  @override
  String get beeAudioKeyFetchTitle => 'Отримати ключ через вхід у Bee';

  @override
  String get beeAudioKeyFetchBody =>
      'Omi надсилає ті самі запити, що й застосунок Bee. Вставте токен сеансу (заголовок x-bee-token із запиту застосунку Bee) і фразу відновлення або значення x-bee-proof і x-bee-secret із того самого запиту. Вони надсилаються лише на сервери Bee і не зберігаються. Зберігається лише отриманий ключ, у захищеному сховищі цього телефона.';

  @override
  String get beeAudioKeyConnectFirst => 'Спочатку підключіть браслет, щоб Omi міг прочитати його ID пристрою.';

  @override
  String get beeAudioKeySessionTokenLabel => 'Токен сеансу (x-bee-token)';

  @override
  String get beeAudioKeyPassphraseLabel => 'Фраза відновлення';

  @override
  String get beeAudioKeyOrProofSecret => 'Або замість фрази відновлення:';

  @override
  String get beeAudioKeyProofLabel => 'Доказ (x-bee-proof)';

  @override
  String get beeAudioKeySecretLabel => 'Секрет (x-bee-secret)';

  @override
  String get beeAudioKeyFetchButton => 'Отримати ключ';

  @override
  String get beeAudioKeyFetching => 'Отримання...';

  @override
  String get beeAudioKeyPasteTitle => 'Вставте ключ, який у вас уже є';

  @override
  String get beeAudioKeyPasteBody =>
      'Вставте 16-байтовий аудіоключ або повний 108-байтовий токен ключа Bee у форматі hex або base64. Підійде й цілий кадр встановлення ключа: початкові 18 C0 буде видалено автоматично.';

  @override
  String get beeAudioKeyPasteLabel => 'Ключ або токен ключа';

  @override
  String get beeAudioKeyInvalid =>
      'Очікується 16-байтовий ключ або 108-байтовий токен ключа Bee у форматі hex або base64.';

  @override
  String get beeAudioKeyWrongBracelet => 'Цей токен ключа видано для іншого браслета.';

  @override
  String get beeAudioKeySave => 'Зберегти ключ';

  @override
  String get beeAudioKeyReplace => 'Замінити ключ';

  @override
  String get beeAudioKeyCopy => 'Копіювати ключ';

  @override
  String get beeAudioKeyRemove => 'Видалити ключ';

  @override
  String get beeAudioKeyRemoveTitle => 'Видалити аудіоключ Bee?';

  @override
  String get beeAudioKeyRemoveBody =>
      'Omi не зможе розшифровувати аудіо з цього браслета, доки ви знову не додасте ключ. Ключ на браслеті не змінюється. Якщо хочете зберегти ключ, спочатку скопіюйте його.';

  @override
  String get beeAudioKeySaved => 'Ключ збережено. Від\'єднайте й знову під\'єднайте браслет, щоб використати його.';

  @override
  String get beeAudioKeyCopied => 'Ключ скопійовано. Зберігайте його в надійному місці.';

  @override
  String get beeAudioKeySaveFailed => 'Не вдалося зберегти ключ.';

  @override
  String get beeAudioKeyFetchFailed => 'Не вдалося отримати ключ. Спробуйте ще раз.';

  @override
  String get beeFetchSessionRejected => 'Bee не прийняв токен сеансу. Скопіюйте новий і спробуйте ще раз.';

  @override
  String get beeFetchRecoveryNotFound => 'Bee не повернув ключ відновлення для цього облікового запису.';

  @override
  String get beeFetchWrongPassphrase => 'Фраза відновлення не збіглася. Перевірте слова й спробуйте ще раз.';

  @override
  String get beeFetchCredentialsRejected => 'Bee не прийняв доказ і секрет.';

  @override
  String get beeFetchUnreadableResponse => 'Відповідь Bee не містила токен ключа для цього браслета.';

  @override
  String get beeFetchNetwork => 'Не вдалося зв\'язатися із серверами Bee. Перевірте з\'єднання й спробуйте ще раз.';

  @override
  String get beeFetchServerError => 'Сервер Bee повернув помилку. Спробуйте пізніше.';

  @override
  String get beeEncryptionReady => 'Зашифроване аудіо працює.';

  @override
  String get beeEncryptionAwaitingAudio => 'Ключ встановлено. Очікування звуку від браслета для підтвердження.';

  @override
  String get beeEncryptionOpus => 'Браслет надсилає аудіо Opus, яке Omi поки не декодує з Bee.';

  @override
  String get beeEncryptionNoSecureIds => 'Браслет не відповів на запит захищеного ID.';

  @override
  String get beeEncryptionSealedNoKey =>
      'Браслет уже має ключ. Отримайте або вставте його тут, а потім під\'єднайтеся знову.';

  @override
  String get beeEncryptionNeedsFullToken =>
      'Браслет ще не має ключа, і йому потрібен повний 108-байтовий токен ключа Bee. Отримайте його через вхід у Bee.';

  @override
  String get beeEncryptionInstallNoReply => 'Браслет не відповів на встановлення ключа.';

  @override
  String get beeEncryptionInstallRejected => 'Браслет відхилив токен ключа.';

  @override
  String get beeEncryptionNoSessionNonce => 'Браслет не надіслав nonce сеансу.';

  @override
  String get beeEncryptionKeyDoesNotDecrypt =>
      'Аудіо надходить, але не розшифровується. Імовірно, збережений ключ не від цього браслета.';

  @override
  String get beeEncryptionSetupFailed =>
      'Не вдалося налаштувати зашифроване аудіо. Під\'єднайтеся знову, щоб повторити спробу.';

  @override
  String beeFirmwareNeedsKey(String name, String version) {
    return 'Ваш $name працює на прошивці v$version, яка шифрує аудіо.\n\nOmi зможе декодувати його, коли матиме аудіоключ браслета: відкрийте Налаштування пристрою, торкніться Аудіоключ Bee, отримайте ключ через вхід у Bee або вставте ключ, який у вас уже є, а потім під\'єднайтеся знову.\n\nДоки ключ не додано, запис аудіо з цією прошивкою не працюватиме.';
  }

  @override
  String get beeAudioKeyCopyTitle => 'Скопіювати ключ?';

  @override
  String get beeAudioKeyCopyBody =>
      'Будь-хто з цим ключем може розшифрувати аудіо з вашого браслета, а інші застосунки можуть читати буфер обміну. Одразу вставте його в місце, доступне лише вам. Omi очистить буфер обміну через 1 хвилину.';

  @override
  String get restoreNoPlanHint =>
      'Активний план не знайдено. Чи включає ваша покупка Pro? Перевірте лист про замовлення, щоб знайти посилання або код.';

  @override
  String get restoreEnterCode => 'Ввести код';

  @override
  String get shopifyClaimUsed => 'Цю пропозицію вже використано.';

  @override
  String get shopifyClaimHasPlan => 'У вас уже є активний план.';

  @override
  String get shopifyClaimRevoked => 'Ця пропозиція більше недоступна.';

  @override
  String get shopifyClaimInvalid =>
      'Це посилання недійсне. Перевірте лист про замовлення, щоб знайти оригінальне посилання.';

  @override
  String get shopifyClaimFailed => 'Не вдалося активувати Omi Pro. Будь ласка, спробуйте ще раз.';

  @override
  String shopifyClaimSuccess(String date) {
    return 'Omi Pro активний до $date.';
  }

  @override
  String get playRestoreOtherSignInTitle => 'Ми знайшли ваш Omi Pro';

  @override
  String get playRestoreUnavailableTitle => 'Відновлення не завершилося';

  @override
  String get summaryReadingTranscript => 'Читання транскрипції…';

  @override
  String get summaryGeneratingTitle => 'Створення назви…';

  @override
  String get summarySafeToLeave => 'Працює у фоновому режимі · сторінку можна залишити';

  @override
  String get summaryStageTranscriptReady => 'Транскрипція готова';

  @override
  String get summaryStageTitleAndActionItems => 'Назва & завдання';

  @override
  String get freePlanPhoneOnlyDesc =>
      'Ваш безкоштовний план виконує транскрипцію на вашому телефоні. Оновіть план, щоб виконувати транскрипцію в хмарі.';

  @override
  String get cloudHeldAudioBodyFree =>
      'Кожне натискання перетворює один запис на транскрипт, без підсумку, використовуючи хвилини цього місяця.';

  @override
  String get phoneKeptAudioLinkedSubtitle =>
      'Це аудіо належить до збережених розмов, тому ваш телефон не може виконати його транскрипцію. Оновіть до Omi Pro для хмарної транскрипції.';

  @override
  String phoneKeptAudioMixedSubtitle(String freeAmount, String linkedAmount) {
    return 'Ваш телефон безкоштовно виконає транскрипцію $freeAmount під час заряджання. Решта — $linkedAmount — належить до збережених розмов і потребує Omi Pro.';
  }

  @override
  String get continueOnThisPhone => 'Продовжити на цьому телефоні';

  @override
  String cloudTranscriptionEndsOn(String date) {
    return 'Хмарна транскрипція завершується $date';
  }

  @override
  String cloudTranscriptionThrough(String date) {
    return 'Хмарна транскрипція до $date';
  }

  @override
  String get cloudWindowPaywallBody =>
      'Зберігайте миттєві хмарні транскрипти з Omi Pro. Інакше Omi перейде на необмежену безкоштовну транскрипцію на пристрої — автоматично вночі під час заряджання телефона або на запит будь-коли (використовує батарею).';

  @override
  String cloudWindowPaywallUnsupportedBody(String date) {
    return 'Цей телефон не може виконувати транскрипцію на пристрої. Оновіть до Omi Pro, щоб продовжити транскрипцію після $date.';
  }

  @override
  String get phoneHelpUnsupportedTitle => 'Чому цей телефон не може виконувати транскрипцію';

  @override
  String get phoneHelpAndroid17Body =>
      'Офлайн-транскрипцію тимчасово призупинено на Android 17, щоб уникнути збоїв. Ваші записи безпечно зберігаються на телефоні — або оновіть до Omi Pro для миттєвої хмарної транскрипції.';

  @override
  String get phoneHelpProcessorBody =>
      'Для транскрипції на пристрої потрібен підтримуваний 64-бітний процесор телефону. Ваші записи безпечно зберігаються на телефоні — або оновіть до Omi Pro для миттєвої хмарної транскрипції.';

  @override
  String get phoneHelpUnavailableBody =>
      'Транскрипція на пристрої поки недоступна для цього телефона або мови. Ваші записи безпечно зберігаються на телефоні — або оновіть до Omi Pro для миттєвої хмарної транскрипції.';

  @override
  String get phoneHelpLinkedTitle => 'Чому ваш телефон не може це транскрибувати';

  @override
  String get phoneHelpLinkedBody =>
      'Це аудіо — додаткове мовлення для розмов, уже збережених у хмарі. Транскрипція на вашому телефоні створила б дублікати розмов. Оновіть до Omi Pro, щоб автоматично об\'єднати його зі своїми збереженими розмовами.';

  @override
  String get phoneHelpHowTitle => 'Як працює транскрипція на телефоні';

  @override
  String get phoneHelpChargingTitle => 'Безкоштовно вночі під час заряджання';

  @override
  String get phoneHelpChargingBody =>
      'Omi автоматично виконує транскрипцію записів, залишених на телефоні, поки він заряджається (для завантаження мовної моделі один раз потрібен Wi-Fi).';

  @override
  String get phoneHelpOnDemandTitle => 'На запит будь-коли';

  @override
  String phoneHelpOnDemandBody(String button) {
    return 'Торкніться $button, щоб обробити одразу (використовує батарею).';
  }

  @override
  String get phoneHelpProTitle => 'Миттєво з Omi Pro';

  @override
  String get phoneHelpProBody =>
      'Оновіть, щоб отримувати хмарні транскрипти в реальному часі та мітки спікерів без очікування зарядки.';

  @override
  String leadAgentNeedsSetup(String name) {
    return '$name ще не налаштував голос. Скопіюйте цей промпт і вставте його в чат із $name, щоб він міг відповідати на кнопку вашого кулона.';
  }

  @override
  String get leadAgentCopySetupPrompt => 'Копіювати запит на налаштування голосу';

  @override
  String leadAgentSentTo(String name) {
    return 'Надіслано до $name';
  }

  @override
  String leadAgentSentDelivered(String name) {
    return 'Надіслано до $name · Доставлено';
  }

  @override
  String leadAgentSentQueued(String name) {
    return 'Надіслано до $name · У черзі';
  }

  @override
  String get personaSourcesTitle => 'Дозволити вашій персоні використовувати приватні дані?';

  @override
  String get personaSourcesPublishTitle => 'Зробити вашу персону загальнодоступною?';

  @override
  String personaSourcesPublicBody(String name) {
    return '«$name» — загальнодоступна. Ті, хто спілкується з нею, можуть дізнатися з усього, що вона використовує.';
  }

  @override
  String get personaSourcesNow => 'Зараз це може включати ваші приватні спогади та нещодавні розмови.';

  @override
  String personaSourcesPublishBody(String name) {
    return 'Щойно «$name» стане загальнодоступною, ті, хто спілкується з нею, зможуть дізнатися з усього, що вона використовує. Виберіть, що саме це буде.';
  }

  @override
  String get personaSourcesPublicOnly => 'Використовувати лише загальнодоступні дані';

  @override
  String get personaSourcesPublicOnlyDetail =>
      'Лише спогади, позначені як загальнодоступні, та ваші підключені публікації в X. Omi перепише вашу персону та її опис відповідно до цього.';

  @override
  String get personaSourcesAllow => 'Дозволити приватні дані';

  @override
  String get personaSourcesAllowDetail =>
      'Також ваші приватні спогади та нещодавні розмови. Інші люди можуть дізнатися, що в них міститься.';

  @override
  String get personaSourcesLater =>
      'Поки ви не зробите вибір, нічого не зміниться. Ви можете відповісти або змінити це в Налаштуваннях, у розділі «Дані та приватність».';

  @override
  String get personaSourcesChangeLater =>
      'Ви можете змінити це пізніше в Налаштуваннях, у розділі «Дані та приватність».';

  @override
  String get personaSourcesSavedPublicOnly => 'Збережено. Omi переписує вашу персону.';

  @override
  String get personaSourcesSavedAllowed => 'Збережено. Ваша персона може використовувати приватні дані.';

  @override
  String get personaSourcesSetting => 'Загальнодоступна персона';

  @override
  String get personaSourcesSettingDetail => 'Що люди можуть дізнатися з вашої персони';

  @override
  String get personaSourcesStatePublicOnly => 'Використовує лише загальнодоступні спогади та публікації в X';

  @override
  String get personaSourcesStateAllowed => 'Може використовувати приватні спогади та розмови';

  @override
  String get personaSourcesStateUnanswered => 'Ще не вибрано. Може використовувати нещодавні розмови';

  @override
  String get freshNoOmiGetOne => 'Немає Omi? Придбайте';

  @override
  String get freshKickerPrivacy => 'Конфіденційність';

  @override
  String get freshDataEncrypted => 'Зашифровано';

  @override
  String get freshDataEncryptedDetail => 'Під час передавання та зберігання';

  @override
  String get freshDataOpenSource => 'Відкритий код';

  @override
  String get freshDataOpenSourceDetail => 'Кожен може перевірити, що він робить';

  @override
  String get freshDataDelete => 'Видалення будь-коли';

  @override
  String get freshDataDeleteDetail => 'Будь-яка бесіда або всі ваші дані';

  @override
  String get freshKickerImportant => 'Важливо';

  @override
  String get freshPermissionsTitle => 'Увімкніть сповіщення та геолокацію';

  @override
  String get freshPermissionsNoteIphone => 'iPhone запитає про кожен дозвіл окремо.';

  @override
  String get freshPermissionsNotePhone => 'Телефон запитає про кожен дозвіл окремо.';

  @override
  String get freshSampleNotification => 'Розмова із Sam: 3 завдання';

  @override
  String get freshSamplePlace => 'Кава із Sam';

  @override
  String get freshSamplePlaceDetail => 'Центр · 10:30';

  @override
  String get freshNotificationsOffTitle => 'Сповіщення вимкнено';

  @override
  String get freshNotificationsOffBody => 'Ви не отримуватимете сповіщення, коли резюме або завдання будуть готові.';

  @override
  String get freshLocationOffTitle => 'Геолокацію вимкнено';

  @override
  String get freshLocationOffBody => 'У бесідах не буде видно, де вони відбулися.';

  @override
  String get freshTurnOnInSettings => 'Увімкнути в Налаштуваннях';

  @override
  String get freshContinueWithout => 'Все одно продовжити';

  @override
  String get freshMoreLanguages => 'Інші мови';

  @override
  String get freshRedLightReady => 'Червоний індикатор означає, що Omi готовий до підключення.';

  @override
  String get freshKickerTour => 'Огляд';

  @override
  String get freshTourBody => 'Короткий практичний огляд. Близько 2 хвилин.';

  @override
  String get freshKickerAsk => 'Запитайте';

  @override
  String get freshAskTitle => 'Omi може відповідати на ваші запитання';

  @override
  String get freshOneShortPress => 'Одне коротке натискання';

  @override
  String get freshAskOutLoud => 'Запитайте вголос про що завгодно';

  @override
  String get freshPressAgain => 'Натисніть кнопку ще раз, коли закінчите';

  @override
  String get freshVoiceOffDetail => 'Відповіді лишаються на екрані';

  @override
  String get freshVoiceHeadphonesDetail => 'Приватно, чуєте лише ви';

  @override
  String get freshVoiceAlwaysDetail => 'Динамік телефону, коли немає навушників';

  @override
  String get freshKickerPower => 'Живлення';

  @override
  String get freshTurnOffTitle => 'Вимкніть свій Omi';

  @override
  String get freshTurnOffDetail => 'Індикатор згасне, і Omi вимкнеться';

  @override
  String get freshTurnOnTitle => 'Знову увімкніть свій Omi';

  @override
  String get freshTurnOnPress => 'Натисніть кнопку один раз';

  @override
  String get freshTurnOnDetail => 'Omi завібрує і знову почне запис';

  @override
  String get freshLightBlue => 'Синій';

  @override
  String get freshLightRed => 'Червоний';

  @override
  String get freshLightNone => 'Не світиться';

  @override
  String get freshLightReady => 'Готовий до підключення';

  @override
  String get freshDoubleTapTitle => 'Виберіть, що робить подвійне натискання';

  @override
  String get freshMuteDetail => 'Призупиніть запис, коли потрібна приватність';

  @override
  String get freshEndDetail => 'Зберегти її та почати нову';

  @override
  String get freshStarDetail => 'Позначити її як важливу';

  @override
  String get freshAskSummary => 'Натисніть, говоріть, натисніть ще раз';

  @override
  String get freshVoiceAnswers => 'Голосові відповіді';

  @override
  String get freshHoldButton => 'Утримуйте кнопку';

  @override
  String get freshReplay => 'Цей огляд можна будь-коли повторити в Налаштуваннях.';

  @override
  String get freshKickerFirstRecording => 'Перший запис';

  @override
  String get freshWorkTitle => 'Чим ви займаєтеся?';

  @override
  String get freshWorkFounder => 'Засновник';

  @override
  String get freshWorkManager => 'Менеджер';

  @override
  String get freshWorkEngineer => 'Інженер';

  @override
  String get freshWhyTitle => 'Чому Omi?';

  @override
  String get freshChooseAny => 'Можна вибрати кілька';

  @override
  String get freshWhyMeetings => 'Зустрічі';

  @override
  String get freshWhyStudying => 'Навчання';

  @override
  String get freshKickerOneQuestion => 'Одне запитання';

  @override
  String get freshKickerAiTools => 'Інструменти ШІ';

  @override
  String get freshAiToolsTitle => 'Подаруйте своєму ШІ слух';

  @override
  String freshAiToolsConnect(String app) {
    return 'Підключити $app';
  }

  @override
  String get freshKickerAlmostThere => 'Майже готово';

  @override
  String get freshUseOnMac => 'Користуйтеся Omi на Mac';

  @override
  String get freshWhileYouWait => 'Поки ви чекаєте';

  @override
  String get freshTrialReminder => 'Ми нагадаємо вам до завершення пробного періоду.';

  @override
  String get doubleTapAskOmi => 'Запитати Omi (одне натискання вимкнено)';

  @override
  String get memoryOnlyYouCanSee => 'Only you can see this';

  @override
  String get summaryEditChanged =>
      'Резюме змінилося, тому вашу правку не збережено. Двічі торкніться резюме, щоб побачити свій текст.';

  @override
  String taskAppNotDefault(String appName) {
    return 'Ваш вибір збережено, але $appName поки не отримує ваші завдання.';
  }

  @override
  String get chooseAList => 'Choose a list';

  @override
  String otaUnconfirmed(Object deviceName) {
    return '$deviceName не підтверджує завершення оновлення. Зачекайте трохи, потім спробуйте знову, щоб перевірити версію.';
  }

  @override
  String get omiStillPaused => 'Omi досі на паузі';

  @override
  String get phoneCallNumberInvalid =>
      'Цей номер телефону виглядає некоректним. Перевірте його або додайте код країни.';

  @override
  String get planChangedNowMessage => 'Ваш новий тариф уже активний.';

  @override
  String get planChangedAfterTrialMessage =>
      'Ваш безкоштовний пробний період триває. Новий тариф почне діяти після його завершення.';

  @override
  String get planChangeScheduledMonthlyMessage =>
      'Зміну заплановано! Ваш річний тариф діятиме до кінця платіжного періоду, а потім автоматично перейде на місячний.';

  @override
  String get transcriptLineChanged => 'Цей рядок змінився, поки ви його редагували. Відкрийте знову, щоб виправити.';

  @override
  String get aiGenIconFailedSendAgain =>
      'Ваш застосунок готовий, але його іконка не створилася. Надішліть свій запит ще раз, щоб повторити лише іконку.';

  @override
  String get summaryTranscriptionFailedTitle => 'Не вдалося транскрибувати';

  @override
  String get tasksLoadFailed => 'Не вдалося завантажити ваші завдання.';

  @override
  String get couldNotLoadTask => 'Не вдалося завантажити це завдання';

  @override
  String get homeLockedProcess => 'Торкніться, щоб обробити';

  @override
  String get processingLimitReached => 'Досягнуто місячного ліміту';

  @override
  String processingConfirmTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Обробити $count записів?',
      one: 'Обробити $count запис?',
    );
    return '$_temp0';
  }

  @override
  String processingAboutMinutes(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Близько $count хвилин',
      one: 'Близько $count хвилини',
    );
    return '$_temp0';
  }

  @override
  String processingAboutHours(num count, String hours) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Близько $hours годин',
      one: 'Близько $hours години',
    );
    return '$_temp0';
  }

  @override
  String get waitingForSound => 'Очікування звуку';

  @override
  String get agentHandoffNotDelivered => 'Не доставлено';

  @override
  String get agentHandoffUnconfirmedTitle => 'Не підтверджено';

  @override
  String agentHandoffUnconfirmed(String name) {
    return 'Можливо, $name уже отримав цей запит. Перевірте $name, перш ніж просити знову.';
  }

  @override
  String agentHandoffAtLimit(String name) {
    return '$name: досягнуто ліміту';
  }

  @override
  String agentHandoffNotConnected(String name) {
    return '$name: немає підключення';
  }

  @override
  String get agentHandoffDeclined => 'Не надіслано. Сам Omi цього зробити не може.';

  @override
  String get agentHandoffEarlierMessages => 'Разом із цим буде надіслано нещодавні повідомлення чату.';

  @override
  String get agentHandoffIncluded => 'Включено до пізнішого запиту.';

  @override
  String get agentHandoffAsksOnce => 'Наступного разу Omi надішле одразу, за потреби з нещодавніми повідомленнями.';

  @override
  String agentHandoffTakesButton(String name) {
    return '$name також відповідатиме на кнопку вашого кулона замість Omi. Це можна змінити в розділі «Інтеграції».';
  }

  @override
  String get pendantButtonTitle => 'Кнопка на кулоні';

  @override
  String get pendantButtonOmiDetail => 'Відповідає на кнопку вашого кулона';

  @override
  String pendantButtonPressOnce(String name) {
    return 'Натисніть один раз, щоб поговорити з $name';
  }

  @override
  String get pendantButtonNeedsSetup => 'Потрібне налаштування голосу';

  @override
  String get pendantButtonSendTest => 'Надіслати тест';

  @override
  String get pendantButtonTestDelivered => 'Доставлено';

  @override
  String pendantButtonTestDeliveredIn(int latencyMs) {
    return 'Доставлено за $latencyMs мс';
  }

  @override
  String get pendantButtonTestNotConfigured => 'Голосову скриньку ще не налаштовано';

  @override
  String get pendantButtonTestNotListening => 'Агент зараз не слухає';

  @override
  String get pendantButtonTestWakeUnavailable => 'Служба пробудження недоступна — спробуйте ще раз';

  @override
  String get pendantButtonTestTimeout => 'Час очікування Webhook вичерпано';

  @override
  String get pendantButtonTestUrlRejected => 'Webhook URL відхилено';

  @override
  String pendantButtonTestStatus(String code) {
    return 'Webhook повернув $code';
  }

  @override
  String get pendantButtonTestRateLimited => 'Занадто багато тестів. Зачекайте хвилину та спробуйте ще раз.';

  @override
  String get pendantButtonTestFailed => 'Не вдалося надіслати тест. Спробуйте ще раз.';

  @override
  String get updatePaymentMethod => 'Оновити спосіб оплати';

  @override
  String storageDeleteAllUnconfirmedNote(String duration) {
    return 'Аудіо без підтвердженої резервної копії ($duration) може бути втрачено назавжди.';
  }

  @override
  String get exportIncomplete => 'Omi не вдалося включити всі ваші дані. Файл не було надіслано.';

  @override
  String get exportSaveFailed =>
      'Не вдалося зберегти експорт на цьому пристрої. Перевірте доступне сховище та спробуйте ще раз.';

  @override
  String get syncInvalidFile =>
      'Omi не вдалося надіслати файл у цьому форматі. Зверніться по допомогу до служби підтримки.';

  @override
  String get transcriptReadUnavailable => 'Наразі не вдається завантажити цю транскрипцію.';

  @override
  String get connectDotStepPaste => 'Вставте скопійоване повідомлення у свій Dot';

  @override
  String get connectDotSetUp => 'Налаштувати в Dot';

  @override
  String homeOfflineUpdated(String time) {
    return 'Офлайн · Оновлено $time';
  }

  @override
  String homeCouldNotRefreshUpdated(String time) {
    return 'Не вдалося оновити · Оновлено $time';
  }

  @override
  String homeLastUpdated(String time) {
    return 'Останнє оновлення $time';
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
  String get batteryAfterFirstCharge => 'Батарея з\'явиться після першого зарядження (~20–30 хв)';

  @override
  String get batteryChargingFirstReading => 'Батарея заряджається · показники за ~20–30 хв';

  @override
  String get batteryFirstChargeFullLabel => 'Повне зарядження';

  @override
  String get batteryFirstChargeFullValue => 'Приблизно 45–60 хвилин';

  @override
  String get batteryFirstChargeReliableLabel => 'Надійні показники';

  @override
  String get batteryFirstChargeReliableValue => 'Приблизно 20–30 хвилин на зарядному пристрої';

  @override
  String get batteryFirstChargeSheetBody =>
      'Відсоток заряду батареї вашого Omi стає надійним після першого зарядження. До того часу ми приховуємо його, щоб ви не бачили неточного числа.';

  @override
  String get batteryFirstChargeSheetTitle => 'Показники батареї';

  @override
  String get batteryFirstChargeUnplugTip =>
      'Під час заряджання показники можуть залишатися прихованими, доки ви ненадовго не знімете Omi із зарядного пристрою.';

  @override
  String get pairingEmptyBlue => 'Синє світло? Від’єднайте Omi від іншого телефона.';

  @override
  String get pairingEmptyRed => 'Постійне або миготливе червоне світло? Тримайте Omi ближче до iPhone.';

  @override
  String get pairingEmptyWake => 'Немає світла? Натисніть кнопку Omi один раз. Досі не світиться? Зарядіть пристрій.';

  @override
  String get useLocationInChat => 'Використовувати місцезнаходження в чаті';

  @override
  String get useLocationInChatDesc =>
      'Діліться своїм місцезнаходженням із чатом Omi та веб-пошуком, щоб отримувати локальні відповіді, як-от погоду та місця поруч.';

  @override
  String get pairingTurnBluetoothOn => 'Увімкнути Bluetooth';

  @override
  String get pairingAndroidBluetoothOff => 'Bluetooth вимкнено. Увімкніть його, щоб знайти свій Omi.';

  @override
  String get pairingBluetoothWaiting => 'Omi почне пошук, щойно Bluetooth буде готовий.';

  @override
  String get pairingBluetoothUnavailable => 'Перевірте налаштування Bluetooth на телефоні та спробуйте ще раз.';

  @override
  String get pairingNearbyDevices => 'Дозволити пристрої поблизу';

  @override
  String get pairingNearbyReason => 'Omi потрібен цей дозвіл, щоб знайти й підключити ваш носимий пристрій.';

  @override
  String get pairingLocationReason => 'Ця версія Android потребує доступу до локації, щоб знайти ваш Omi.';

  @override
  String get pairingNearbySettings => 'У Налаштуваннях натисніть «Дозволи» та дозвольте пристрої поблизу для Omi.';

  @override
  String get pairingLocationSettings =>
      'У Налаштуваннях натисніть «Дозволи» та дозвольте Omi доступ до локації під час використання додатка.';

  @override
  String get pairingBluetoothOffTitle => 'Увімкнути Bluetooth';

  @override
  String get pairingBluetoothWaitingTitle => 'Очікування Bluetooth';

  @override
  String get pairingBluetoothUnavailableTitle => 'Bluetooth недоступний';

  @override
  String get setupGetOmiDevice => 'Придбати Omi';

  @override
  String get pairingErrorTryAgain => 'Не вдалося під\'єднатися. Спробуймо ще раз.';
}
