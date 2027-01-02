// ignore: unused_import
import 'package:intl/intl.dart' as intl;
import 'app_localizations.dart';

// ignore_for_file: type=lint

/// The translations for Hungarian (`hu`).
class AppLocalizationsHu extends AppLocalizations {
  AppLocalizationsHu([String locale = 'hu']) : super(locale);

  @override
  String get chunkTimelineSharing => 'Felvételmegbízhatósági jelentések megosztása';

  @override
  String get chunkTimelineSharingDescription =>
      'A hiányzó felvételek kivizsgálásához küldje el a rögzítés idejét, a feltöltés és a készülék állapotát az Omi ügyfélszolgálatának. A jelentések nem tartalmaznak hangot vagy átiratot.';

  @override
  String get sessionExpiredSignInAgain => 'A munkamenet lejárt — jelentkezz be újra.';

  @override
  String get appTitle => 'Omi';

  @override
  String get conversationTab => 'Beszélgetés';

  @override
  String get transcriptTab => 'Átirat';

  @override
  String get actionItemsTab => 'Feladatok';

  @override
  String get deleteConversationTitle => 'Beszélgetés törlése?';

  @override
  String get conversationDeleteCloudWarning =>
      'A felhőben tárolt másolatok törlődnek a fiókodból és az összes szinkronizált eszközödről. A visszavonási idő lejárta után a törlés végleges.';

  @override
  String get deleteConversationMessage =>
      'A kapcsolódó feladatok, hangfelvételek és emlékek is törlődnek. Az általad írt vagy szerkesztett emlékek megmaradnak.';

  @override
  String get confirm => 'Megerősítés';

  @override
  String get cancel => 'Mégse';

  @override
  String get ok => 'OK';

  @override
  String get delete => 'Törlés';

  @override
  String get add => 'Hozzáadás';

  @override
  String get update => 'Frissítés';

  @override
  String get save => 'Mentés';

  @override
  String get edit => 'Szerkesztés';

  @override
  String get close => 'Bezárás';

  @override
  String get clear => 'Törlés';

  @override
  String get copyTranscript => 'Átirat másolása';

  @override
  String get copySummary => 'Összefoglaló másolása';

  @override
  String get copyConversationId => 'Társalgás azonosítójának másolása';

  @override
  String get conversationIdCopied => 'A társalgás azonosítója vágólapra másolva';

  @override
  String get testPrompt => 'Prompt tesztelése';

  @override
  String get reprocessConversation => 'Beszélgetés újrafeldolgozása';

  @override
  String get deleteConversation => 'Beszélgetés törlése';

  @override
  String get contentCopied => 'Tartalom vágólapra másolva';

  @override
  String get failedToUpdateStarred => 'A csillagozás frissítése sikertelen.';

  @override
  String get conversationUrlNotShared => 'A beszélgetés URL-je nem volt megosztható.';

  @override
  String get errorProcessingConversation =>
      'Hiba történt a beszélgetés feldolgozása során. Kérlek, próbáld újra később.';

  @override
  String get noInternetConnection => 'Nincs internetkapcsolat';

  @override
  String get unableToDeleteConversation => 'Nem lehet törölni a beszélgetést';

  @override
  String get somethingWentWrong => 'Valami hiba történt! Kérlek, próbáld újra később.';

  @override
  String get copyErrorMessage => 'Hibaüzenet másolása';

  @override
  String get errorCopied => 'Hibaüzenet vágólapra másolva';

  @override
  String get remaining => 'Hátralevő';

  @override
  String get loading => 'Betöltés…';

  @override
  String get loadingDuration => 'Időtartam betöltése…';

  @override
  String secondsCount(int count) {
    return '$count másodperc';
  }

  @override
  String get people => 'Személyek';

  @override
  String get addNewPerson => 'Új személy hozzáadása';

  @override
  String get editPerson => 'Személy szerkesztése';

  @override
  String get createPersonHint => 'Hozz létre egy új személyt, és tanítsd meg az Omi-t, hogy felismerje a beszédét is!';

  @override
  String get speechProfile => 'Hangprofil';

  @override
  String sampleNumber(int number) {
    return '$number. minta';
  }

  @override
  String get settings => 'Beállítások';

  @override
  String get language => 'Nyelv';

  @override
  String get selectLanguage => 'Nyelv kiválasztása';

  @override
  String get deleting => 'Törlés…';

  @override
  String get pleaseCompleteAuthentication =>
      'Kérlek, fejezd be a hitelesítést a böngésződben. Ha kész, térj vissza az alkalmazásba.';

  @override
  String get failedToStartAuthentication => 'A hitelesítés indítása sikertelen';

  @override
  String get importStarted => 'Az importálás elkezdődött! Értesítünk, amikor befejeződik.';

  @override
  String get failedToStartImport => 'Az importálás indítása sikertelen. Kérlek, próbáld újra.';

  @override
  String get couldNotAccessFile => 'Nem sikerült hozzáférni a kiválasztott fájlhoz';

  @override
  String get askOmi => 'Kérdezd meg Omit';

  @override
  String get done => 'Kész';

  @override
  String get disconnected => 'Megszakítva';

  @override
  String get searching => 'Keresés';

  @override
  String get connectDevice => 'Eszköz csatlakoztatása';

  @override
  String get monthlyLimitReached => 'Elérted a havi keretet.';

  @override
  String get checkUsage => 'Használat ellenőrzése';

  @override
  String get syncingRecordings => 'Felvételek szinkronizálása';

  @override
  String get recordingsToSync => 'Szinkronizálandó felvételek';

  @override
  String get allCaughtUp => 'Minden naprakész';

  @override
  String get sync => 'Szinkronizálás';

  @override
  String get pendantUpToDate => 'A medál naprakész';

  @override
  String get allRecordingsSynced => 'Minden felvétel szinkronizálva';

  @override
  String get syncingInProgress => 'Szinkronizálás folyamatban';

  @override
  String get readyToSync => 'Készen áll a szinkronizálásra';

  @override
  String get tapSyncToStart => 'Érintsd meg a Szinkronizálást az indításhoz';

  @override
  String get pendantStopQuestionTitle => 'Miért hagytad abba a medál viselését?';

  @override
  String get pendantStopReasonUncomfortable => 'Kényelmetlen viselni';

  @override
  String get pendantStopReasonHabit => 'Elfelejtettem, vagy sosem vált szokássá';

  @override
  String get pendantStopReasonCharging => 'A töltés macerás';

  @override
  String get pendantStopReasonValue => 'Nem elég hasznos';

  @override
  String get pendantStopReasonDevice => 'Probléma az eszközzel';

  @override
  String get pendantStopReasonOther => 'Egyéb';

  @override
  String get pendantStopOptionalNote => 'Megjegyzés hozzáadása (nem kötelező)';

  @override
  String get pendantStopSendNote => 'Megjegyzés elküldése';

  @override
  String get pendantStopQuestionThanks => 'Köszönjük, hogy megosztottad a visszajelzésedet';

  @override
  String get pendantNotConnected => 'A medál nincs csatlakoztatva. Csatlakoztasd a szinkronizáláshoz.';

  @override
  String get everythingSynced => 'Minden már szinkronizálva van.';

  @override
  String get recordingsNotSynced => 'Vannak még szinkronizálatlan felvételeid.';

  @override
  String get syncingBackground => 'Folytatjuk a felvételek szinkronizálását a háttérben.';

  @override
  String get noConversationsYet => 'Még nincsenek beszélgetések';

  @override
  String get noStarredConversations => 'Nincsenek csillagozott beszélgetések';

  @override
  String get starConversationHint =>
      'Beszélgetés csillagozásához nyisd meg, és érintsd meg a csillag ikont a fejlécben.';

  @override
  String get searchConversations => 'Beszélgetések keresése';

  @override
  String selectedCount(int count) {
    return '$count kiválasztva';
  }

  @override
  String get merge => 'Összevonás';

  @override
  String get mergeConversations => 'Beszélgetések összevonása';

  @override
  String mergeConversationsMessage(int count) {
    return 'Ez $count beszélgetést egyesít egybe. Az eredeti beszélgetések törlődnek, és nem állíthatók vissza.';
  }

  @override
  String get mergingInBackground => 'Összevonás a háttérben. Ez eltarthat egy pillanatig.';

  @override
  String get failedToStartMerge => 'Az összevonás indítása sikertelen';

  @override
  String get askAnything => 'Kérdezz bármit';

  @override
  String get noMessagesYet => 'Még nincsenek üzenetek!\nMiért nem kezdesz egy beszélgetést?';

  @override
  String get deletingMessages => 'Üzenetek törlése az Omi memóriájából…';

  @override
  String get messageCopied => '✨ Üzenet vágólapra másolva';

  @override
  String get cannotReportOwnMessage => 'Nem jelentheted be a saját üzeneteidet.';

  @override
  String get reportMessage => 'Üzenet jelentése';

  @override
  String get reportMessageConfirm => 'Jelented ezt az üzenetet?';

  @override
  String get messageReported => 'Üzenet sikeresen bejelentve.';

  @override
  String get thankYouFeedback => 'Köszönjük a visszajelzést!';

  @override
  String get clearChat => 'Csevegés törlése';

  @override
  String get clearChatConfirm => 'A csevegés összes üzenete törlődik. Ez nem vonható vissza.';

  @override
  String get maxFilesLimit => 'Egyszerre csak 4 fájlt tölthetsz fel';

  @override
  String get chatWithOmi => 'Csevegés Omi-val';

  @override
  String get apps => 'Alkalmazások';

  @override
  String get noAppsFound => 'Nem található alkalmazás';

  @override
  String get tryAdjustingSearch => 'Próbáld módosítani a keresést vagy a szűrőket';

  @override
  String get createYourOwnApp => 'Hozd létre saját alkalmazásod';

  @override
  String get searchApps => 'Alkalmazások keresése';

  @override
  String get myApps => 'Általam létrehozva';

  @override
  String get installedApps => 'Telepített alkalmazások';

  @override
  String get unableToFetchApps =>
      'Nem sikerült betölteni az alkalmazásokat :(\n\nKérlek, ellenőrizd az internetkapcsolatot, és próbáld újra.';

  @override
  String get aboutOmi => 'Az Omi-ról';

  @override
  String get privacyPolicy => 'Adatvédelmi szabályzatot';

  @override
  String get visitWebsite => 'Weboldal megtekintése';

  @override
  String get helpOrInquiries => 'Segítség vagy kérdések?';

  @override
  String get joinCommunity => 'Csatlakozz a közösséghez!';

  @override
  String get deleteAccountTitle => 'Fiók törlése';

  @override
  String get deleteAccountConfirm => 'Biztosan törölni szeretnéd a fiókodat?';

  @override
  String get cannotBeUndone => 'Ez nem vonható vissza.';

  @override
  String get allDataErased => 'Az emlékeid és a beszélgetéseid törlődnek.';

  @override
  String get appsDisconnected => 'Az alkalmazásaid és integrációid leválasztásra kerülnek.';

  @override
  String get exportBeforeDelete =>
      'Exportálhatod az adataidat a fiók törlése előtt, de törlés után nem állítható vissza.';

  @override
  String get deleteAccountCheckbox =>
      'Megértettem, hogy a fiókom törlése végleges, és minden adat, beleértve az emlékeket és beszélgetéseket, elvész és nem állítható vissza.';

  @override
  String get areYouSure => 'Biztos vagy benne?';

  @override
  String get deleteAccountFinal =>
      'Ez a művelet visszafordíthatatlan, és véglegesen törli a fiókodat és minden kapcsolódó adatot. Biztosan folytatni szeretnéd?';

  @override
  String get deleteNow => 'Törlés most';

  @override
  String get goBack => 'Vissza';

  @override
  String get checkBoxToConfirm =>
      'Jelöld be a négyzetet, hogy megerősítsd, megértetted, hogy a fiókod törlése végleges és visszafordíthatatlan.';

  @override
  String get profile => 'Profil';

  @override
  String get name => 'Név';

  @override
  String get email => 'E-mail';

  @override
  String get customVocabulary => 'Egyéni Szókincs';

  @override
  String get identifyingOthers => 'Mások Azonosítása';

  @override
  String get paymentMethods => 'Fizetési Módok';

  @override
  String get conversationDisplay => 'Beszélgetések Megjelenítése';

  @override
  String get dataPrivacy => 'Adatvédelem';

  @override
  String get userId => 'Felhasználói Azonosító';

  @override
  String get notSet => 'Nincs beállítva';

  @override
  String get userIdCopied => 'Felhasználói azonosító vágólapra másolva';

  @override
  String get systemDefault => 'Rendszer alapértelmezett';

  @override
  String get planAndUsage => 'Előfizetés és használat';

  @override
  String get offlineSync => 'Offline szinkronizálás';

  @override
  String get autoSync => 'Automatikus szinkronizálás';

  @override
  String get autoSyncDescription => 'Offline felvételek automatikus szinkronizálása az eszköz csatlakozásakor';

  @override
  String get omiButtonActions => 'Omi gombműveletek';

  @override
  String get deviceSettings => 'Eszköz beállításai';

  @override
  String get integrations => 'Integrációk';

  @override
  String get suggestFeature => 'Funkció javaslata';

  @override
  String get helpCenter => 'Súgó központ';

  @override
  String get developerSettings => 'Fejlesztői beállítások';

  @override
  String get getOmiForMac => 'Szerezd be az Omi-t Mac-re';

  @override
  String get referralProgram => 'Ajánlói program';

  @override
  String get signOut => 'Kijelentkezés';

  @override
  String get appAndDeviceCopied => 'Alkalmazás és eszköz részletei másolva';

  @override
  String get wrapped2025 => '2025 összefoglaló';

  @override
  String get yourPrivacyYourControl => 'Adatvédelem, saját ellenőrzésed alatt';

  @override
  String get learnMore => 'További információ…';

  @override
  String get dataProtectionLevel => 'Adatvédelmi szint';

  @override
  String get appAccess => 'Alkalmazás hozzáférés';

  @override
  String get appAccessDesc =>
      'A következő alkalmazások férhetnek hozzá az adataidhoz. Érintsd meg az alkalmazást az engedélyek kezeléséhez.';

  @override
  String get noAppsExternalAccess => 'Egyik telepített alkalmazás sem rendelkezik külső hozzáféréssel az adataidhoz.';

  @override
  String get deviceName => 'Eszköz neve';

  @override
  String get deviceId => 'Eszköz azonosító';

  @override
  String get firmware => 'Firmware';

  @override
  String get sdCardSync => 'SD kártya szinkronizálás';

  @override
  String get hardwareRevision => 'Hardver verzió';

  @override
  String get modelNumber => 'Modellszám';

  @override
  String get manufacturer => 'Gyártó';

  @override
  String get doubleTap => 'Dupla érintés';

  @override
  String get ledBrightness => 'LED fényerő';

  @override
  String get micGain => 'Mikrofon erősítés';

  @override
  String get disconnect => 'Leválasztás';

  @override
  String get forgetDevice => 'Eszköz elfelejtése';

  @override
  String get chargingIssues => 'Töltési problémák';

  @override
  String get disconnectDevice => 'Eszköz leválasztása';

  @override
  String get unpairDevice => 'Eszköz párosítás megszüntetése';

  @override
  String get unpairAndForget => 'Párosítás megszüntetése és elfelejtés';

  @override
  String get deviceDisconnectedMessage => 'Az Omi leválasztásra került 😔';

  @override
  String get deviceUnpairedMessage =>
      'Eszköz párosítása megszüntetve. Menjen a Beállítások > Bluetooth menüpontba, és felejtse el az eszközt a párosítás megszüntetésének befejezéséhez.';

  @override
  String get unpairDialogTitle => 'Eszköz párosításának megszüntetése';

  @override
  String get unpairDialogMessage =>
      'Ez megszünteti az eszköz párosítását, így másik telefonhoz csatlakoztatható. Menned kell a Beállítások > Bluetooth menübe, és el kell felejtened az eszközt a folyamat befejezéséhez.';

  @override
  String get deviceLastKnownLocation => 'Utolsó ismert hely';

  @override
  String get deviceApproximateLocation => 'Hozzávetőleges utolsó hely';

  @override
  String deviceLastSeenWhen(String when) {
    return 'Utoljára látva $when';
  }

  @override
  String get deviceLastSeenJustNow => 'Utoljára látva épp most';

  @override
  String deviceLocationSavedWhen(String when) {
    return 'Hely mentve $when, mielőtt megszakadt a kapcsolat';
  }

  @override
  String get openInMaps => 'Megnyitás Térképekben';

  @override
  String get deviceSaveLastLocation => 'Utolsó hely mentése';

  @override
  String get deviceSaveLastLocationDesc =>
      'Engedélyezd a helymeghatározást, hogy lásd, hol csatlakozik le az eszközöd legközelebb.';

  @override
  String get deviceNotConnected => 'Eszköz nincs csatlakoztatva';

  @override
  String get connectDeviceMessage =>
      'Csatlakoztasd az Omi eszközödet az eszköz\nbeállítások és testreszabás eléréséhez';

  @override
  String get deviceInfoSection => 'Eszköz információk';

  @override
  String get customizationSection => 'Testreszabás';

  @override
  String get hardwareSection => 'Hardver';

  @override
  String get v2Undetected => 'Az offline szinkronizálás nem érhető el';

  @override
  String get v2UndetectedMessage =>
      'Az offline szinkronizáláshoz SD-kártyás tárhellyel rendelkező csatlakoztatott Omi eszközre van szükség. A jelenlegi eszközöd ezt nem támogatja.';

  @override
  String get endConversation => 'Beszélgetés befejezése';

  @override
  String get pauseResume => 'Szünet/folytatás';

  @override
  String get starConversation => 'Beszélgetés csillagozása';

  @override
  String get doubleTapAction => 'Dupla érintés művelet';

  @override
  String get endAndProcess => 'Beszélgetés befejezése és feldolgozása';

  @override
  String get pauseResumeRecording => 'Felvétel szüneteltetése/folytatása';

  @override
  String get starOngoing => 'Folyamatban lévő beszélgetés csillagozása';

  @override
  String get off => 'Ki';

  @override
  String get max => 'Maximum';

  @override
  String get mute => 'Némítás';

  @override
  String get quiet => 'Halk';

  @override
  String get normal => 'Normál';

  @override
  String get high => 'Magas';

  @override
  String get micGainDescMuted => 'Mikrofon némítva';

  @override
  String get micGainDescLow => 'Nagyon halk - zajos környezethez';

  @override
  String get micGainDescModerate => 'Halk - közepes zajhoz';

  @override
  String get micGainDescNeutral => 'Semleges - kiegyensúlyozott felvétel';

  @override
  String get micGainDescSlightlyBoosted => 'Enyhén felerősített - normál használat';

  @override
  String get micGainDescBoosted => 'Felerősített - csendes környezethez';

  @override
  String get micGainDescHigh => 'Magas - távoli vagy halk hangokhoz';

  @override
  String get micGainDescVeryHigh => 'Nagyon magas - nagyon csendes forrásokhoz';

  @override
  String get micGainDescMax => 'Maximum - óvatosan használd';

  @override
  String get developerSettingsTitle => 'Fejlesztői beállítások';

  @override
  String get saving => 'Mentés…';

  @override
  String get beta => 'BÉTA';

  @override
  String get transcription => 'Átírás';

  @override
  String get conversationTimeout => 'Beszélgetés időkorlátja';

  @override
  String get conversationTimeoutConfig => 'Mennyi csendet vár az Omi a beszélgetés befejezése előtt';

  @override
  String get importData => 'Adatok importálása';

  @override
  String get debugDiagnostics => 'Hibakeresés és diagnosztika';

  @override
  String get endpointUrl => 'Végpont URL';

  @override
  String get noApiKeys => 'Még nincsenek API kulcsok';

  @override
  String get createKeyToStart => 'Hozz létre egy kulcsot a kezdéshez';

  @override
  String get createKey => 'Kulcs Létrehozása';

  @override
  String get docs => 'Dokumentáció';

  @override
  String get yourOmiInsights => 'Omi statisztikáid';

  @override
  String get today => 'Ma';

  @override
  String get thisMonth => 'Ez a hónap';

  @override
  String get thisYear => 'Ez az év';

  @override
  String get allTime => 'Minden idők';

  @override
  String get noActivityYet => 'Még nincs aktivitás';

  @override
  String get startConversationToSeeInsights =>
      'Kezdj egy beszélgetést Omi-val,\nhogy itt lásd a használati statisztikáidat.';

  @override
  String get listening => 'Figyelés';

  @override
  String get listeningSubtitle => 'Az összes idő, amit az Omi aktívan figyelt.';

  @override
  String get understanding => 'Megértés';

  @override
  String get providing => 'Nyújtás';

  @override
  String get providingSubtitle => 'Feladatok és jegyzetek, automatikusan rögzítve.';

  @override
  String get remembering => 'Emlékezés';

  @override
  String get unlimitedPlan => 'Omi Pro';

  @override
  String get managePlan => 'Csomag kezelése';

  @override
  String cancelAtPeriodEnd(String date) {
    return 'Előfizetésed $date-án megszűnik.';
  }

  @override
  String get basicPlan => 'Ingyenes csomag';

  @override
  String usageLimitMessage(String used, int limit) {
    return '$used / $limit perc felhasználva';
  }

  @override
  String get upgrade => 'Frissítés';

  @override
  String get upgradeToUnlimited => 'Frissítés Omi Pro-ra';

  @override
  String basicPlanDesc(int limit) {
    return 'Csomagod $limit ingyenes percet tartalmaz havonta. Frissíts a korlátlan használathoz.';
  }

  @override
  String get shareStatsMessage =>
      'Megosztom az Omi statisztikáimat! (omi.me - mindig rendelkezésre álló AI asszisztensed)';

  @override
  String get sharePeriodToday => 'Ma az Omi:';

  @override
  String get sharePeriodMonth => 'Ebben a hónapban az Omi:';

  @override
  String get sharePeriodYear => 'Ebben az évben az Omi:';

  @override
  String get sharePeriodAllTime => 'Eddig az Omi:';

  @override
  String shareStatsListened(String minutes) {
    return '🎧 $minutes percet figyelt';
  }

  @override
  String shareStatsWords(String words) {
    return '🧠 $words szót megértett';
  }

  @override
  String shareStatsInsights(String count) {
    return '✨ $count betekintést nyújtott';
  }

  @override
  String shareStatsMemories(String count) {
    return '📚 $count emléket jegyzett meg';
  }

  @override
  String get debugLogs => 'Hibakeresési naplók';

  @override
  String get debugLogsAutoDelete => 'Automatikus törlés 3 nap után.';

  @override
  String get noLogFilesFound => 'Nem találhatók naplófájlok.';

  @override
  String get omiDebugLog => 'Omi hibakeresési napló';

  @override
  String get logShared => 'Napló megosztva';

  @override
  String get selectLogFile => 'Naplófájl kiválasztása';

  @override
  String get shareLogs => 'Naplók megosztása';

  @override
  String get debugLogCleared => 'Hibakeresési napló törölve';

  @override
  String get exportStarted => 'Exportálás elkezdődött. Ez eltarthat néhány másodpercig…';

  @override
  String get exportAllData => 'Minden adat exportálása';

  @override
  String get exportDataDesc => 'Beszélgetések exportálása JSON fájlba';

  @override
  String get exportedConversations => 'Exportált beszélgetések az Omi-ból';

  @override
  String get exportShared => 'Exportálás megosztva';

  @override
  String get deleteKnowledgeGraphTitle => 'Tudásgráf törlése?';

  @override
  String get knowledgeGraphDeleted => 'Tudásgráf törölve';

  @override
  String deleteGraphFailed(String error) {
    return 'Gráf törlése sikertelen: $error';
  }

  @override
  String get deleteKnowledgeGraph => 'Tudásgráf törlése';

  @override
  String get mcp => 'MCP';

  @override
  String get mcpServer => 'MCP szerver';

  @override
  String get mcpServerDesc => 'AI asszisztensek csatlakoztatása az adataidhoz';

  @override
  String get serverUrl => 'Szerver URL';

  @override
  String get urlCopied => 'URL másolva';

  @override
  String get apiKeyAuth => 'API kulcs hitelesítés';

  @override
  String get header => 'Fejléc';

  @override
  String get authorizationBearer => 'Engedélyezés: Bearer <kulcs>';

  @override
  String get oauth => 'OAuth';

  @override
  String get clientId => 'Kliens azonosító';

  @override
  String get clientSecret => 'Kliens titok';

  @override
  String get useMcpApiKey => 'Használd az MCP API kulcsodat';

  @override
  String get webhooks => 'Webhookok';

  @override
  String get conversationEvents => 'Beszélgetés események';

  @override
  String get newConversationCreated => 'Új beszélgetés létrehozva';

  @override
  String get realtimeTranscript => 'Valós idejű átirat';

  @override
  String get transcriptReceived => 'Átirat fogadva';

  @override
  String get audioBytes => 'Hang byte-ok';

  @override
  String get audioDataReceived => 'Hangadatok fogadva';

  @override
  String get intervalSeconds => 'Intervallum (másodperc)';

  @override
  String get daySummary => 'Napi összefoglaló';

  @override
  String get summaryGenerated => 'Összefoglaló generálva';

  @override
  String get claudeDesktop => 'Claude Desktop';

  @override
  String get copyConfig => 'Konfiguráció másolása';

  @override
  String get configCopied => 'Konfiguráció vágólapra másolva';

  @override
  String get listeningMins => 'Figyelés (perc)';

  @override
  String get understandingWords => 'Megértés (szavak)';

  @override
  String get insights => 'Betekintések';

  @override
  String get memories => 'Emlékek';

  @override
  String minsUsedThisMonth(String used, int limit) {
    return '$used / $limit perc felhasználva ebben a hónapban';
  }

  @override
  String get visibility => 'Láthatóság';

  @override
  String get visibilitySubtitle => 'Szabályozd, mely beszélgetések jelenjenek meg a listában';

  @override
  String get showShortConversations => 'Rövid beszélgetések megjelenítése';

  @override
  String get showShortConversationsDesc => 'Küszöbértéknél rövidebb beszélgetések megjelenítése';

  @override
  String get showDiscardedConversations => 'Szűrt beszélgetések megjelenítése';

  @override
  String get showDiscardedConversationsDesc =>
      'Szűrt és háttérzajt tartalmazó beszélgetések megjelenítése a kezdőképernyőn';

  @override
  String get shortConversationThreshold => 'Rövid beszélgetés küszöbérték';

  @override
  String get shortConversationThresholdSubtitle =>
      'Ennél rövidebb beszélgetések el lesznek rejtve, ha fent nincs engedélyezve';

  @override
  String get durationThreshold => 'Időtartam küszöbérték';

  @override
  String get durationThresholdDesc => 'Ennél rövidebb beszélgetések elrejtése';

  @override
  String minLabel(int count) {
    return '$count perc';
  }

  @override
  String get customVocabularyTitle => 'Egyedi szókincs';

  @override
  String get addWords => 'Szavak hozzáadása';

  @override
  String get addWordsDesc => 'Nevek, kifejezések vagy ritka szavak';

  @override
  String get vocabularyHint => 'Omi, Callie, OpenAI';

  @override
  String get connect => 'Csatlakozás';

  @override
  String get comingSoon => 'Hamarosan';

  @override
  String get integrationsFooter =>
      'Csatlakoztasd az alkalmazásaidat az adatok és metrikák megjelenítéséhez a csevegésben.';

  @override
  String get completeAuthInBrowser =>
      'Kérlek, fejezd be a hitelesítést a böngésződben. Ha kész, térj vissza az alkalmazásba.';

  @override
  String failedToStartAuth(String appName) {
    return '$appName hitelesítés indítása sikertelen';
  }

  @override
  String disconnectAppTitle(String appName) {
    return '$appName leválasztása?';
  }

  @override
  String disconnectAppMessage(String appName) {
    return 'A(z) $appName bármikor újra csatlakoztatható.';
  }

  @override
  String disconnectedFrom(String appName) {
    return '$appName-től leválasztva';
  }

  @override
  String get failedToDisconnect => 'Leválasztás sikertelen';

  @override
  String connectTo(String appName) {
    return 'Csatlakozás: $appName';
  }

  @override
  String authAccessMessage(String appName) {
    return 'Engedélyezned kell az Omi-nak, hogy hozzáférjen a(z) $appName adataidhoz. Ez megnyitja a böngésződ a hitelesítéshez.';
  }

  @override
  String get continueAction => 'Folytatás';

  @override
  String get languageTitle => 'Nyelv';

  @override
  String get primaryLanguage => 'Elsődleges nyelv';

  @override
  String get automaticTranslation => 'Automatikus fordítás';

  @override
  String get detectLanguages => '10+ nyelv érzékelése';

  @override
  String get authorizeSavingRecordings => 'Felvételek mentésének engedélyezése';

  @override
  String get thanksForAuthorizing => 'Köszönjük az engedélyezést!';

  @override
  String get needYourPermission => 'Szükségünk van az engedélyedre';

  @override
  String get alreadyGavePermission =>
      'Már engedélyezted a felvételeid mentését. Itt egy emlékeztető, hogy miért van erre szükségünk:';

  @override
  String get wouldLikePermission =>
      'Szeretnénk az engedélyedet kérni a hangfelvételeid mentéséhez. Itt van, hogy miért:';

  @override
  String get improveSpeechProfile => 'Beszédprofil fejlesztése';

  @override
  String get improveSpeechProfileDesc =>
      'A felvételeket használjuk a személyes beszédprofilod további tanítására és fejlesztésére.';

  @override
  String get trainFamilyProfiles => 'Profilok tanítása barátoknak és családtagoknak';

  @override
  String get trainFamilyProfilesDesc =>
      'A felvételeid segítenek felismerni és profilokat létrehozni a barátaidnak és családtagjaidnak.';

  @override
  String get enhanceTranscriptAccuracy => 'Átirat pontosságának növelése';

  @override
  String get legalNotice =>
      'Jogi közlemény: A hangadatok rögzítésének és tárolásának jogszerűsége a tartózkodási helyedtől és a funkció használatától függően változhat. A helyi törvényeknek és szabályozásoknak való megfelelés a te felelősséged.';

  @override
  String get alreadyAuthorized => 'Már engedélyezve';

  @override
  String get authorize => 'Engedélyezés';

  @override
  String get revokeAuthorization => 'Engedély visszavonása';

  @override
  String get authorizationSuccessful => 'Engedélyezés sikeres!';

  @override
  String get failedToAuthorize => 'Engedélyezés sikertelen. Kérlek, próbáld újra.';

  @override
  String get authorizationRevoked => 'Engedély visszavonva.';

  @override
  String get recordingsDeleted => 'Felvételek törölve.';

  @override
  String get failedToRevoke => 'Engedély visszavonása sikertelen. Kérlek, próbáld újra.';

  @override
  String get permissionRevokedTitle => 'Engedély visszavonva';

  @override
  String get permissionRevokedMessage => 'Szeretnéd, hogy az összes meglévő felvételedet is töröljük?';

  @override
  String get yes => 'Igen';

  @override
  String get editName => 'Név szerkesztése';

  @override
  String get howShouldOmiCallYou => 'Hogyan szólítson az Omi?';

  @override
  String get enterYourName => 'Adja meg a nevét';

  @override
  String get nameCannotBeEmpty => 'A név nem lehet üres';

  @override
  String get nameUpdatedSuccessfully => 'Név sikeresen frissítve!';

  @override
  String calendarReadSelectionHelp(String calendar) {
    return 'Kijelölt naptárak olvasása. Az új események naptára: $calendar.';
  }

  @override
  String get calendarSettings => 'Naptár beállítások';

  @override
  String get calendarProviders => 'Naptár szolgáltatók';

  @override
  String get macOsCalendar => 'macOS naptár';

  @override
  String get connectMacOsCalendar => 'Helyi macOS naptár csatlakoztatása';

  @override
  String get googleCalendar => 'Google naptár';

  @override
  String get syncGoogleAccount => 'Szinkronizálás Google fiókoddal';

  @override
  String get showMeetingsMenuBar => 'Közelgő találkozók megjelenítése a menüsorban';

  @override
  String get showMeetingsMenuBarDesc =>
      'A következő találkozód és a kezdésig hátralévő idő megjelenítése a macOS menüsorban';

  @override
  String get showEventsNoParticipants => 'Résztvevők nélküli események megjelenítése';

  @override
  String get showEventsNoParticipantsDesc =>
      'Ha engedélyezve van, a Közelgő események résztvevők vagy videó link nélküli eseményeket is mutat.';

  @override
  String get yourMeetings => 'Találkozóid';

  @override
  String get refresh => 'Frissítés';

  @override
  String get noUpcomingMeetings => 'Nincs közelgő találkozó';

  @override
  String get checkingNextDays => 'Következő 30 nap ellenőrzése';

  @override
  String get tomorrow => 'Holnap';

  @override
  String get googleCalendarComingSoon => 'Google naptár integráció hamarosan!';

  @override
  String connectedAsUser(String userId) {
    return 'Csatlakozva mint felhasználó: $userId';
  }

  @override
  String get defaultWorkspace => 'Alapértelmezett munkaterület';

  @override
  String get tasksCreatedInWorkspace => 'A feladatok ebben a munkaterületen lesznek létrehozva';

  @override
  String get defaultProjectOptional => 'Alapértelmezett projekt (opcionális)';

  @override
  String get leaveUnselectedTasks => 'Hagyd kiválasztatlanul projekt nélküli feladatok létrehozásához';

  @override
  String get noProjectsInWorkspace => 'Nem találhatók projektek ebben a munkaterületen';

  @override
  String get conversationTimeoutDesc =>
      'Válaszd ki, mennyi ideig várjon csendben a beszélgetés automatikus befejezése előtt:';

  @override
  String get timeout2Minutes => '2 perc';

  @override
  String get timeout2MinutesDesc => 'Beszélgetés befejezése 2 perc csend után';

  @override
  String get timeout5Minutes => '5 perc';

  @override
  String get timeout5MinutesDesc => 'Beszélgetés befejezése 5 perc csend után';

  @override
  String get timeout10Minutes => '10 perc';

  @override
  String get timeout10MinutesDesc => 'Beszélgetés befejezése 10 perc csend után';

  @override
  String get timeout30Minutes => '30 perc';

  @override
  String get timeout30MinutesDesc => 'Beszélgetés befejezése 30 perc csend után';

  @override
  String get timeout4Hours => '4 óra';

  @override
  String get timeout4HoursDesc => 'Beszélgetés befejezése 4 óra csend után';

  @override
  String get conversationEndAfterHours => 'A beszélgetések mostantól 4 óra csend után végződnek';

  @override
  String conversationEndAfterMinutes(int minutes) {
    return 'A beszélgetések mostantól $minutes perc csend után végződnek';
  }

  @override
  String get tellUsPrimaryLanguage => 'Add meg az elsődleges nyelvedet';

  @override
  String get languageForTranscription => 'Az Omi ezt a nyelvet használja az átíráshoz, összefoglalókhoz és emlékekhez.';

  @override
  String get singleLanguageModeInfo =>
      'Egynyelvű mód engedélyezve. A fordítás ki van kapcsolva a nagyobb pontosság érdekében.';

  @override
  String get searchLanguageHint => 'Keress nyelvet név vagy kód alapján';

  @override
  String get noLanguagesFound => 'Nem található nyelv';

  @override
  String get skip => 'Kihagyás';

  @override
  String languageSetTo(String language) {
    return 'Nyelv beállítva: $language';
  }

  @override
  String get failedToSetLanguage => 'Nyelv beállítása sikertelen';

  @override
  String appSettings(String appName) {
    return '$appName beállítások';
  }

  @override
  String disconnectFromApp(String appName) {
    return '$appName leválasztása?';
  }

  @override
  String disconnectFromAppDesc(String appName) {
    return 'Ez eltávolítja a(z) $appName hitelesítésedet. Újra kell csatlakoznod a használathoz.';
  }

  @override
  String connectedToApp(String appName) {
    return 'Csatlakozva: $appName';
  }

  @override
  String get account => 'Fiók';

  @override
  String actionItemsSyncedTo(String appName) {
    return 'A feladataid szinkronizálva lesznek a(z) $appName fiókodhoz';
  }

  @override
  String get defaultSpace => 'Alapértelmezett terület';

  @override
  String get selectSpaceInWorkspace => 'Válassz egy területet a munkaterületen';

  @override
  String get noSpacesInWorkspace => 'Nem találhatók területek ebben a munkaterületen';

  @override
  String get defaultList => 'Alapértelmezett lista';

  @override
  String get tasksAddedToList => 'A feladatok ehhez a listához lesznek hozzáadva';

  @override
  String get noListsInSpace => 'Nem találhatók listák ezen a területen';

  @override
  String failedToLoadRepos(String error) {
    return 'Tárolók betöltése sikertelen: $error';
  }

  @override
  String get defaultRepoSaved => 'Alapértelmezett tároló mentve';

  @override
  String get failedToSaveDefaultRepo => 'Alapértelmezett tároló mentése sikertelen';

  @override
  String get defaultRepository => 'Alapértelmezett tároló';

  @override
  String get selectDefaultRepoDesc =>
      'Válassz egy alapértelmezett tárolót a problémák létrehozásához. Problémák létrehozásakor továbbra is megadhatsz másik tárolót.';

  @override
  String get noReposFound => 'Nem találhatók tárolók';

  @override
  String get private => 'Privát';

  @override
  String updatedDate(String date) {
    return 'Frissítve: $date';
  }

  @override
  String get yesterday => 'Tegnap';

  @override
  String daysAgo(int count) {
    return '$count napja';
  }

  @override
  String get oneWeekAgo => '1 hete';

  @override
  String weeksAgo(int count) {
    return '$count hete';
  }

  @override
  String get oneMonthAgo => '1 hónapja';

  @override
  String monthsAgo(int count) {
    return '$count hónapja';
  }

  @override
  String get issuesCreatedInRepo => 'A problémák az alapértelmezett tárolódban lesznek létrehozva';

  @override
  String get taskIntegrations => 'Feladat integrációk';

  @override
  String get configureSettings => 'Beállítások konfigurálása';

  @override
  String get completeAuthBrowser =>
      'Kérlek, fejezd be a hitelesítést a böngésződben. Ha kész, térj vissza az alkalmazásba.';

  @override
  String failedToStartAppAuth(String appName) {
    return '$appName hitelesítés indítása sikertelen';
  }

  @override
  String connectToAppTitle(String appName) {
    return 'Csatlakozás: $appName';
  }

  @override
  String authorizeOmiForTasks(String appName) {
    return 'Engedélyezned kell az Omi-nak, hogy feladatokat hozzon létre a(z) $appName fiókodban. Ez megnyitja a böngésződ a hitelesítéshez.';
  }

  @override
  String get continueButton => 'Folytatás';

  @override
  String appIntegration(String appName) {
    return '$appName integráció';
  }

  @override
  String integrationComingSoon(String appName) {
    return 'A(z) $appName még nem támogatott.';
  }

  @override
  String get gotIt => 'Értem';

  @override
  String get tasksExportedOneApp => 'A feladatok egyszerre csak egy alkalmazásba exportálhatók.';

  @override
  String get completeYourUpgrade => 'Fejezd be a frissítést';

  @override
  String get importConfiguration => 'Konfiguráció importálása';

  @override
  String get exportConfiguration => 'Konfiguráció exportálása';

  @override
  String get bringYourOwn => 'Hozd a sajátod';

  @override
  String get payYourSttProvider => 'Az Omi-ban ingyenes. Az átíró szolgáltatódnak közvetlenül fizetsz.';

  @override
  String get omiUnlimited => 'Omi Unlimited';

  @override
  String get hostRequired => 'Host szükséges';

  @override
  String get validPortRequired => 'Érvényes port szükséges';

  @override
  String get validWebsocketUrlRequired => 'Érvényes WebSocket URL szükséges (wss://)';

  @override
  String get apiUrlRequired => 'API URL szükséges';

  @override
  String get apiKeyRequired => 'API kulcs szükséges';

  @override
  String get invalidJsonConfig => 'Érvénytelen JSON konfiguráció';

  @override
  String errorSaving(String error) {
    return 'Mentési hiba: $error';
  }

  @override
  String get configCopiedToClipboard => 'Konfiguráció vágólapra másolva';

  @override
  String get pasteJsonConfig => 'Illeszd be a JSON konfigurációdat alább:';

  @override
  String get addApiKeyAfterImport => 'Importálás után hozzá kell adnod a saját API kulcsodat';

  @override
  String get paste => 'Beillesztés';

  @override
  String get import => 'Importálás';

  @override
  String get invalidProviderInConfig => 'Érvénytelen szolgáltató a konfigurációban';

  @override
  String importedConfig(String providerName) {
    return '$providerName konfiguráció importálva';
  }

  @override
  String invalidJson(String error) {
    return 'Érvénytelen JSON: $error';
  }

  @override
  String get provider => 'Szolgáltató';

  @override
  String get live => 'Élő';

  @override
  String get onDevice => 'Eszközön';

  @override
  String get apiUrl => 'API URL';

  @override
  String get enterSttHttpEndpoint => 'Add meg az STT HTTP végpontodat';

  @override
  String get websocketUrl => 'WebSocket URL';

  @override
  String get enterLiveSttWebsocket => 'Add meg az élő STT WebSocket végpontodat';

  @override
  String get apiKey => 'API kulcs';

  @override
  String get enterApiKey => 'Add meg az API kulcsodat';

  @override
  String get storedLocallyNeverShared =>
      'Az API-kulcsot ezen a telefonon tároljuk, és elküldjük az átírási szolgáltatódnak.';

  @override
  String get host => 'Host';

  @override
  String get port => 'Port';

  @override
  String get advanced => 'Speciális';

  @override
  String get configuration => 'Konfiguráció';

  @override
  String get requestConfiguration => 'Kérés konfiguráció';

  @override
  String get responseSchema => 'Válasz séma';

  @override
  String get modified => 'Módosítva';

  @override
  String get resetRequestConfig => 'Kérés konfiguráció alaphelyzetbe állítása';

  @override
  String get logs => 'Naplók';

  @override
  String get logsCopied => 'Naplók másolva';

  @override
  String get noLogsYet =>
      'Még nincsenek naplók. Rögzíts valamit, hogy lásd az átíró szolgáltatódnak küldött kéréseket.';

  @override
  String deviceUsesCodec(String device, String reason) {
    return 'A(z) $device olyan formátumban rögzít, amelyet ez a szolgáltató nem tud olvasni ($reason), ezért helyette az Omi átírása lesz használva.';
  }

  @override
  String get omiTranscription => 'Omi átírás';

  @override
  String get instantSpeakerLabels => 'Azonnali beszélő címkék';

  @override
  String get languageTranslation => '100+ nyelv fordítása';

  @override
  String get autoLanguageDetection => 'Automatikus nyelvfelismerés';

  @override
  String get saveChanges => 'Változtatások mentése';

  @override
  String get resetToDefault => 'Visszaállítás alapértelmezettre';

  @override
  String get viewTemplate => 'Sablon megtekintése';

  @override
  String get trySomethingLike => 'Próbálj valami ilyesmit…';

  @override
  String get tryIt => 'Próbáld ki';

  @override
  String get creatingPlan => 'Terv készítése';

  @override
  String get developingLogic => 'Logika fejlesztése';

  @override
  String get designingApp => 'Alkalmazás tervezése';

  @override
  String get generatingIconStep => 'Ikon generálása';

  @override
  String get finalTouches => 'Utolsó simítások';

  @override
  String get processing => 'Feldolgozás';

  @override
  String get features => 'Funkciók';

  @override
  String get creatingYourApp => 'Alkalmazásod létrehozása…';

  @override
  String get generatingIcon => 'Ikon generálása…';

  @override
  String get whatShouldWeMake => 'Mit készítsünk?';

  @override
  String get appName => 'App Name';

  @override
  String get description => 'Leírás';

  @override
  String get publicLabel => 'Nyilvános';

  @override
  String get privateLabel => 'Privát';

  @override
  String get free => 'Ingyenes';

  @override
  String get perMonth => '/ hónap';

  @override
  String get tailoredConversationSummaries => 'Személyre szabott beszélgetés összefoglalók';

  @override
  String get customChatbotPersonality => 'Egyéni chatbot személyiség';

  @override
  String get makePublic => 'Nyilvánossá tétel';

  @override
  String get anyoneCanDiscover => 'Bárki felfedezheti az alkalmazásodat';

  @override
  String get onlyYouCanUse => 'Csak te használhatod ezt az alkalmazást';

  @override
  String get paidApp => 'Fizetős alkalmazás';

  @override
  String get usersPayToUse => 'A felhasználók fizetnek az alkalmazásod használatáért';

  @override
  String get freeForEveryone => 'Ingyenes mindenki számára';

  @override
  String get perMonthLabel => '/ hónap';

  @override
  String get creating => 'Létrehozás…';

  @override
  String get createApp => 'Alkalmazás létrehozása';

  @override
  String get searchingForDevices => 'Eszközök keresése';

  @override
  String devicesFoundNearby(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'eszköz',
      one: 'eszköz',
    );
    return '$count $_temp0 a közelben';
  }

  @override
  String get pairingSuccessful => 'A csatlakozás sikerült!';

  @override
  String errorConnectingAppleWatch(String error) {
    return 'Hiba az Apple Watch csatlakoztatása során: $error';
  }

  @override
  String get dontShowAgain => 'Ne jelenjen meg újra';

  @override
  String get iUnderstand => 'Megértettem';

  @override
  String get enableBluetooth => 'Bluetooth engedélyezése';

  @override
  String get bluetoothNeeded =>
      'Az Omi-nak Bluetoothra van szüksége a viselhető eszközhöz való csatlakozáshoz. Kérlek, engedélyezd a Bluetooth-t, és próbáld újra.';

  @override
  String get contactSupport => 'Ügyfélszolgálat elérése?';

  @override
  String get connectLater => 'Csatlakozás később';

  @override
  String get grantPermissions => 'Engedélyek megadása';

  @override
  String get backgroundActivity => 'Háttérműködés';

  @override
  String get backgroundActivityDesc =>
      'Az Omi tovább folytathatja a felvételt, ha a képernyő ki van kapcsolva, vagy egy másik alkalmazást használsz.';

  @override
  String get locationAccess => 'Helymeghatározás';

  @override
  String get locationAccessDesc => 'Hogy az Omi feljegyezhesse, hol zajlottak a beszélgetéseid.';

  @override
  String get notifications => 'Értesítések';

  @override
  String get notificationsDesc =>
      'Hogy az Omi elküldhesse a beszélgetések összefoglalóit, a feladatemlékeztetőket és az alkalmazásaid válaszait.';

  @override
  String get locationServiceDisabled => 'Helymeghatározási szolgáltatás letiltva';

  @override
  String get locationServiceDisabledDesc =>
      'A helymeghatározás ki van kapcsolva ezen az eszközön. Kapcsold be a Beállításokban.';

  @override
  String get backgroundLocationDenied => 'Háttérhelymeghatározás megtagadva';

  @override
  String get backgroundLocationDeniedDesc =>
      'Kérlek, menj az eszköz beállításaihoz, és állítsd a helymeghatározási engedélyt \"Mindig engedélyezés\"-re';

  @override
  String get lovingOmi => 'Tetszik az Omi?';

  @override
  String get maybeLater => 'Talán később';

  @override
  String get speechProfileIntro => 'Az Ominak meg kell tanulnia a céljait és a hangját. Később módosíthatja.';

  @override
  String get getStarted => 'Kezdés';

  @override
  String get allDone => 'Kész!';

  @override
  String get skipThisQuestion => 'Kérdés kihagyása';

  @override
  String get skipForNow => 'Kihagyás most';

  @override
  String get connectionError => 'Kapcsolódási hiba';

  @override
  String get connectionErrorDesc =>
      'Nem sikerült csatlakozni a szerverhez. Kérlek, ellenőrizd az internetkapcsolatot, és próbáld újra.';

  @override
  String get invalidRecordingMultipleSpeakers => 'Érvénytelen felvétel észlelve';

  @override
  String get multipleSpeakersDesc =>
      'Úgy tűnik, több beszélő van a felvételen. Kérlek, győződj meg róla, hogy csendes helyen vagy, és próbáld újra.';

  @override
  String get discardedOnlyRecording => 'That recording was too short or empty to keep.';

  @override
  String get tooShortDesc => 'Nem észlelhető elegendő beszéd. Kérlek, beszélj többet, és próbáld újra.';

  @override
  String get invalidRecordingDesc =>
      'Kérlek, győződj meg róla, hogy legalább 5 másodpercig, de legfeljebb 90 másodpercig beszélsz.';

  @override
  String get areYouThere => 'Ott vagy?';

  @override
  String get noSpeechDesc =>
      'Nem tudtunk beszédet észlelni. Kérlek, győződj meg róla, hogy legalább 10 másodpercig, de legfeljebb 3 percig beszélsz.';

  @override
  String get connectionLost => 'Kapcsolat megszakadt';

  @override
  String get connectionLostDesc =>
      'A kapcsolat megszakadt. Kérlek, ellenőrizd az internetkapcsolatot, és próbáld újra.';

  @override
  String get tryAgain => 'Próbáld újra';

  @override
  String get connectOmiOmiGlass => 'Omi / OmiGlass csatlakoztatása';

  @override
  String get continueWithoutDevice => 'Folytatás eszköz nélkül';

  @override
  String get permissionsRequired => 'Engedélyek szükségesek';

  @override
  String get permissionsRequiredDesc =>
      'Ez az alkalmazás Bluetooth és helymeghatározási engedélyekre van szüksége a megfelelő működéshez. Kérlek, engedélyezd őket a beállításokban.';

  @override
  String get openSettings => 'Beállítások megnyitása';

  @override
  String get whatsYourName => 'Mi a neved?';

  @override
  String get speakTranscribeSummarize => 'Te beszélsz. Az Omi jegyzetel.';

  @override
  String get signInWithApple => 'Bejelentkezés Apple-lel';

  @override
  String get signInWithGoogle => 'Bejelentkezés Google-lel';

  @override
  String get byContinuingAgree => 'A folytatással elfogadod az ';

  @override
  String get termsOfUse => 'Felhasználási feltételeket';

  @override
  String get omiYourAiCompanion => 'Omi – AI társad';

  @override
  String get captureEveryMoment =>
      'Az Omi rögzíti a beszélgetéseidet, és elkészíti\nhelyetted az összefoglalót és a teendőket.';

  @override
  String get appleWatchSetup => 'Apple Watch beállítása';

  @override
  String get permissionRequestedExclaim => 'Térj vissza az Apple Watchodhoz';

  @override
  String get microphonePermission => 'Engedd, hogy az Omi hallja a hangodat.';

  @override
  String get permissionGrantedNow => 'Nyisd meg az Omi-t az Apple Watchodon, majd itt koppints a Tovább gombra.';

  @override
  String get needMicrophonePermission =>
      'Az Omi mikrofon-hozzáférésre van szüksége a beszélgetések rögzítéséhez. Koppints a Tovább gombra, majd válaszd meg, hogy engedélyezed-e a hozzáférést az iPhone-odon. Ha az Omi bezárul az órádon, nyisd meg újra.';

  @override
  String get grantPermissionButton => 'Tovább';

  @override
  String get needHelp => 'Segítség kell?';

  @override
  String get troubleshootingSteps =>
      'Telepítsd és nyisd meg az Omi-t az órádon. Ha rögzíteni szeretnél, engedélyezd a mikrofonhoz való hozzáférést. Ha az alkalmazás bezárul, nyisd meg újra. Ezután koppints a Tovább gombra az iPhone-odon.';

  @override
  String get recordingStartedSuccessfully => 'Felvétel sikeresen elindult!';

  @override
  String get permissionNotGrantedYet =>
      'Az Omi továbbra is mikrofon-hozzáférésre van szüksége. Ellenőrizd a beállításokat, majd nyisd meg újra az Omi-t az órádon.';

  @override
  String get errorRequestingPermission => 'Nem sikerült elkérni a mikrofonhoz való hozzáférést. Próbáld újra.';

  @override
  String get errorStartingRecording => 'Nem sikerült ellenőrizni az Apple Watchod kapcsolatát. Próbáld újra.';

  @override
  String get selectPrimaryLanguage => 'Válaszd ki az elsődleges nyelvedet';

  @override
  String get languageBenefits => 'Az Omi leírja, amit mondasz, és ezen a nyelven készít összefoglalókat és emlékeket.';

  @override
  String get whatsYourPrimaryLanguage => 'Mi az elsődleges nyelved?';

  @override
  String get selectYourLanguage => 'Válaszd ki a nyelvedet';

  @override
  String get actionItemsTitle => 'Feladatok';

  @override
  String get actionItemsDescription =>
      'Érintsd meg a szerkesztéshez • Hosszan nyomd a kiválasztáshoz • Húzd a műveletekhez';

  @override
  String get tabToDo => 'Tennivaló';

  @override
  String get tabDone => 'Kész';

  @override
  String get tabOld => 'Régi';

  @override
  String get emptyTodoMessage => '🎉 Minden naprakész!\nNincsenek függőben lévő feladatok';

  @override
  String get emptyDoneMessage => 'Még nincsenek befejezett elemek';

  @override
  String get emptyOldMessage => '✅ Nincsenek régi feladatok';

  @override
  String get noItems => 'Nincsenek elemek';

  @override
  String get actionItemMarkedIncomplete => 'Feladat befejezetlenként megjelölve';

  @override
  String get actionItemCompleted => 'Feladat befejezve';

  @override
  String get deleteActionItemTitle => 'Feladat törlése';

  @override
  String get deleteActionItemMessage => 'Törlöd ezt a feladatot?';

  @override
  String get deleteSelectedItemsTitle => 'Kiválasztott elemek törlése';

  @override
  String deleteSelectedItemsMessage(int count, String s) {
    return 'Törlöd a(z) $count kiválasztott feladatot$s?';
  }

  @override
  String actionItemDeletedResult(String description) {
    return '\"$description\" feladat törölve';
  }

  @override
  String itemsDeletedResult(int count, String s) {
    return '$count feladat$s törölve';
  }

  @override
  String get failedToDeleteItem => 'Feladat törlése sikertelen';

  @override
  String get failedToDeleteItems => 'Elemek törlése sikertelen';

  @override
  String get failedToDeleteSomeItems => 'Néhány elem törlése sikertelen';

  @override
  String get welcomeActionItemsTitle => 'Készen állsz a feladatokra';

  @override
  String get welcomeActionItemsDescription =>
      'Az AI automatikusan kinyeri a feladatokat a beszélgetéseidből. Itt jelennek meg, amikor létrejönnek.';

  @override
  String get autoExtractionFeature => 'Automatikusan kinyerve a beszélgetésekből';

  @override
  String get editSwipeFeature => 'Érintsd meg a szerkesztéshez, húzd a befejezéshez vagy törléshez';

  @override
  String itemsSelected(int count) {
    return '$count kiválasztva';
  }

  @override
  String get selectAll => 'Összes kiválasztása';

  @override
  String get deleteSelected => 'Kiválasztottak törlése';

  @override
  String get searchMemories => 'Emlékek keresése';

  @override
  String get memoryDeleted => 'Emlék törölve';

  @override
  String get memoryHistoryPartial =>
      'Az emlékek előzményeinek egy része nem érhető el. Az eddig megkapott előzmények láthatók.';

  @override
  String get memoryHistory => 'Előzmények';

  @override
  String get recordingWithYourPhone => 'Felvétel a telefonnal';

  @override
  String get wrapUp => 'Lezárás';

  @override
  String get recordingDiscarded => 'Felvétel elvetve';

  @override
  String get undo => 'Visszavonás';

  @override
  String get noMemoriesYet => 'Még nincsenek emlékek';

  @override
  String get noAutoMemories => 'Még nincsenek automatikusan kinyert emlékek';

  @override
  String get noManualMemories => 'Még nincsenek manuális emlékek';

  @override
  String get noMemoriesInCategories => 'Nincsenek emlékek ezekben a kategóriákban';

  @override
  String get noMemoriesFound => 'Nem találhatók emlékek';

  @override
  String get addFirstMemory => 'Add hozzá az első emlékedet';

  @override
  String get clearMemoryTitle => 'Omi emlékének törlése';

  @override
  String get clearMemoryMessage => 'Az összes emléked törlődik. Ez nem vonható vissza.';

  @override
  String get clearMemoryButton => 'Memória törlése';

  @override
  String get memoryClearedSuccess => 'Az Omi rólad szóló emléke törölve lett';

  @override
  String get noMemoriesToDelete => 'Nincs törlendő emlékezet';

  @override
  String get createMemoryTooltip => 'Új emlék létrehozása';

  @override
  String get createActionItemTooltip => 'Új feladat létrehozása';

  @override
  String get memoryManagement => 'Memória kezelés';

  @override
  String get filterMemories => 'Emlékek szűrése';

  @override
  String totalMemoriesCount(int count) {
    return 'Összesen $count emléked van';
  }

  @override
  String get publicMemories => 'Nyilvános emlékek';

  @override
  String get privateMemories => 'Privát emlékek';

  @override
  String get makeAllPrivate => 'Minden emlék priváttá tétele';

  @override
  String get makeAllPublic => 'Minden emlék nyilvánossá tétele';

  @override
  String get deleteAllMemories => 'Minden emlékezet törlése';

  @override
  String get allMemoriesPrivateResult => 'Minden emlék most privát';

  @override
  String get allMemoriesPublicResult => 'Minden emlék most nyilvános';

  @override
  String get newMemory => '✨ Új emlékezet';

  @override
  String get editMemory => '✏️ Emlékezet szerkesztése';

  @override
  String get pinAsBaseline => 'Rögzítés alapként';

  @override
  String get unpinAsBaseline => 'Rögzítés feloldása alapként';

  @override
  String get baselineMemory => 'Alapmemória';

  @override
  String get memoryContentHint => 'A délelőtti megbeszéléseket részesítem előnyben.';

  @override
  String get failedToSaveMemory => 'Mentés sikertelen. Kérlek, ellenőrizd a kapcsolatot.';

  @override
  String get saveMemory => 'Emlék mentése';

  @override
  String get retry => 'Újrapróbálkozás';

  @override
  String get createActionItem => 'Feladat létrehozása';

  @override
  String get editActionItem => 'Feladat szerkesztése';

  @override
  String get actionItemDescriptionHint => 'Mit kell elvégezni?';

  @override
  String get actionItemDescriptionEmpty => 'A feladat leírása nem lehet üres.';

  @override
  String get actionItemUpdated => 'Feladat frissítve';

  @override
  String get failedToUpdateActionItem => 'A feladat frissítése sikertelen';

  @override
  String get actionItemCreated => 'Feladat létrehozva';

  @override
  String get failedToCreateActionItem => 'A feladat létrehozása sikertelen';

  @override
  String get dueDate => 'Határidő';

  @override
  String get time => 'Idő';

  @override
  String get addDueDate => 'Határidő hozzáadása';

  @override
  String get pressDoneToSave => 'Nyomd meg a kész gombot a mentéshez';

  @override
  String get pressDoneToCreate => 'Nyomd meg a kész gombot a létrehozáshoz';

  @override
  String get filterAll => 'Összes';

  @override
  String get filterSystem => 'Rólad';

  @override
  String get filterInteresting => 'Betekintések';

  @override
  String get filterManual => 'Manuális';

  @override
  String get completed => 'Befejezve';

  @override
  String get markComplete => 'Megjelölés befejezettként';

  @override
  String get actionItemDeleted => 'Feladat törölve';

  @override
  String get failedToDeleteActionItem => 'A feladat törlése sikertelen';

  @override
  String get deleteActionItemConfirmTitle => 'Feladat törlése';

  @override
  String get deleteActionItemConfirmMessage => 'Törlöd ezt a feladatot?';

  @override
  String get appLanguage => 'Alkalmazás nyelve';

  @override
  String get appInterfaceSectionTitle => 'Alkalmazás felület';

  @override
  String get speechTranscriptionSectionTitle => 'Beszéd és átírás';

  @override
  String get languageSettingsHelperText =>
      'Az alkalmazás nyelve megváltoztatja a menüket és gombokat. Az elsődleges nyelv befolyásolja, hogyan íródnak át a felvételei.';

  @override
  String get translationNotice => 'Fordítási értesítés';

  @override
  String get translationNoticeMessage =>
      'Az Omi az elsődleges nyelvedre fordítja a beszélgetéseket. Bármikor frissítheted a Beállítások → Profilok menüpontban.';

  @override
  String get pleaseCheckInternetConnection => 'Kérjük, ellenőrizd az internetkapcsolatot, és próbáld újra';

  @override
  String get pleaseSelectReason => 'Kérjük, válassz egy okot';

  @override
  String get tellUsMoreWhatWentWrong => 'Mondj el többet arról, mi ment rosszul…';

  @override
  String get selectText => 'Szöveg kijelölése';

  @override
  String maximumGoalsAllowed(int count) {
    return 'Maximum $count cél engedélyezett';
  }

  @override
  String get conversationCannotBeMerged => 'Ez a beszélgetés nem egyesíthető (zárolva vagy már egyesítés alatt)';

  @override
  String get pleaseEnterFolderName => 'Kérjük, adj meg egy mappanevet';

  @override
  String get failedToCreateFolder => 'A mappa létrehozása sikertelen';

  @override
  String get failedToUpdateFolder => 'A mappa frissítése sikertelen';

  @override
  String get folderName => 'Mappa neve';

  @override
  String get descriptionOptional => 'Leírás (opcionális)';

  @override
  String get failedToDeleteFolder => 'A mappa törlése sikertelen';

  @override
  String get editFolder => 'Mappa szerkesztése';

  @override
  String get deleteFolder => 'Mappa törlése';

  @override
  String get transcriptCopiedToClipboard => 'Átirat vágólapra másolva';

  @override
  String get summaryCopiedToClipboard => 'Összefoglaló vágólapra másolva';

  @override
  String get conversationUrlCouldNotBeShared => 'A beszélgetés URL-je nem osztható meg.';

  @override
  String get urlCopiedToClipboard => 'URL vágólapra másolva';

  @override
  String get exportTranscript => 'Átirat exportálása';

  @override
  String get exportSummary => 'Összefoglaló exportálása';

  @override
  String get exportButton => 'Exportálás';

  @override
  String get actionItemsCopiedToClipboard => 'Feladatok vágólapra másolva';

  @override
  String get summarize => 'Összefoglalás';

  @override
  String get generateSummary => 'Összefoglaló generálása';

  @override
  String get conversationNotFoundOrDeleted => 'A beszélgetés nem található vagy törölve lett';

  @override
  String get deleteMemory => 'Emlékezet törlése';

  @override
  String get thisActionCannotBeUndone => 'Ez nem vonható vissza.';

  @override
  String memoriesCount(int count) {
    return '$count emlék';
  }

  @override
  String get noMemoriesInCategory => 'Ebben a kategóriában még nincsenek emlékek';

  @override
  String get addYourFirstMemory => 'Add hozzá az első emlékedet';

  @override
  String get firmwareDisconnectUsb => 'USB leválasztása';

  @override
  String get firmwareUsbWarning => 'Az USB-kapcsolat a frissítések során károsíthatja az eszközt.';

  @override
  String get firmwareBatteryRequirement => 'Akkumulátor 30% felett';

  @override
  String get firmwareEnsureBattery => 'Győződjön meg róla, hogy az eszköz akkumulátora 30%.';

  @override
  String get firmwareStableConnection => 'Stabil kapcsolat';

  @override
  String get firmwareConnectWifi => 'Csatlakozzon WiFi-hez vagy mobilhálózathoz.';

  @override
  String failedToStartUpdate(String error) {
    return 'Nem sikerült elindítani a frissítést: $error';
  }

  @override
  String get beforeUpdateMakeSure => 'Frissítés előtt győződjön meg:';

  @override
  String get confirmed => 'Megerősítve!';

  @override
  String get release => 'Elenged';

  @override
  String get slideToUpdate => 'Csúsztassa a frissítéshez';

  @override
  String copiedToClipboard(String title) {
    return '$title a vágólapra másolva';
  }

  @override
  String get batteryLevel => 'Akkumulátor szint';

  @override
  String get charging => 'Töltés';

  @override
  String get productUpdate => 'Termékfrissítés';

  @override
  String get offline => 'Offline';

  @override
  String get available => 'Elérhető';

  @override
  String get unpairDeviceDialogTitle => 'Eszköz párosítás megszüntetése';

  @override
  String get unpairDeviceDialogMessage =>
      'Ez megszünteti az eszköz párosítását, hogy egy másik telefonhoz csatlakozhasson. A Beállítások > Bluetooth menüpontba kell mennie, és el kell felejtenie az eszközt a folyamat befejezéséhez.';

  @override
  String get unpair => 'Párosítás megszüntetése';

  @override
  String get unpairAndForgetDevice => 'Párosítás megszüntetése és eszköz elfelejtése';

  @override
  String get unknownDevice => 'Ismeretlen';

  @override
  String get unknown => 'Ismeretlen';

  @override
  String get productName => 'Termék neve';

  @override
  String get serialNumber => 'Sorozatszám';

  @override
  String get connected => 'Csatlakoztatva';

  @override
  String get privacyPolicyTitle => 'Adatvédelmi irányelvek';

  @override
  String get omiSttProvider => 'Omi';

  @override
  String labelCopied(String label) {
    return '$label másolva';
  }

  @override
  String get noApiKeysYet => 'Még nincsenek API-kulcsok. Hozzon létre egyet az alkalmazásával való integrációhoz.';

  @override
  String get createKeyToGetStarted => 'Hozzon létre egy kulcsot a kezdéshez';

  @override
  String get setWhenConversationsAutoEnd => 'Mennyi csendet vár az Omi a beszélgetés befejezése előtt';

  @override
  String get importDataFromOtherSources => 'Adatok importálása más forrásokból';

  @override
  String get debugAndDiagnostics => 'Hibakeresés és diagnosztika';

  @override
  String get autoDeletesAfter3Days => 'Automatikus törlés 3 nap után';

  @override
  String get helpsDiagnoseIssues => 'Segít a problémák diagnosztizálásában';

  @override
  String get exportStartedMessage => 'Exportálás elindult. Ez néhány másodpercig tarthat…';

  @override
  String get exportConversationsToJson => 'Beszélgetések exportálása JSON fájlba';

  @override
  String get knowledgeGraphDeletedSuccess => 'Tudásgráf sikeresen törölve';

  @override
  String failedToDeleteGraph(String error) {
    return 'Nem sikerült törölni a gráfot: $error';
  }

  @override
  String get connectAiAssistantsToData => 'Csatlakoztassa AI asszisztenseit az adataihoz';

  @override
  String get realTimeTranscript => 'Valós idejű átirat';

  @override
  String get experimental => 'Kísérleti';

  @override
  String get transcriptionDiagnostics => 'Átírási diagnosztika';

  @override
  String get detailedDiagnosticMessages => 'Részletes diagnosztikai üzenetek';

  @override
  String get followUpQuestions => 'Követő kérdések';

  @override
  String get suggestQuestionsAfterConversations => 'Kérdések javaslása beszélgetések után';

  @override
  String get goalTracker => 'Célkövetés';

  @override
  String get trackPersonalGoalsOnHomepage => 'Kövesse személyes céljait a kezdőlapon';

  @override
  String get actionItemDescriptionCannotBeEmpty => 'A feladat leírása nem lehet üres';

  @override
  String get saved => 'Mentve';

  @override
  String get overdue => 'Lejárt határidejű';

  @override
  String get failedToUpdateDueDate => 'Nem sikerült frissíteni a határidőt';

  @override
  String get markIncomplete => 'Megjelölés befejezetlen ként';

  @override
  String get editDueDate => 'Határidő szerkesztése';

  @override
  String get setDueDate => 'Határidő beállítása';

  @override
  String get clearDueDate => 'Határidő törlése';

  @override
  String get failedToClearDueDate => 'Nem sikerült törölni a határidőt';

  @override
  String get mondayAbbr => 'H';

  @override
  String get tuesdayAbbr => 'K';

  @override
  String get wednesdayAbbr => 'Sze';

  @override
  String get thursdayAbbr => 'Cs';

  @override
  String get fridayAbbr => 'P';

  @override
  String get saturdayAbbr => 'Szo';

  @override
  String get sundayAbbr => 'V';

  @override
  String get howDoesItWork => 'Hogyan működik?';

  @override
  String get sdCardSyncDescription =>
      'Az SD kártya szinkronizálás importálja az emlékeidet az SD kártyáról az alkalmazásba';

  @override
  String get checksForAudioFiles => 'Ellenőrzi a hangfájlokat az SD kártyán';

  @override
  String get omiSyncsAudioFiles => 'Az Omi ezután szinkronizálja a hangfájlokat a szerverrel';

  @override
  String get serverProcessesAudio => 'A szerver feldolgozza a hangfájlokat és emlékeket hoz létre';

  @override
  String get youreAllSet => 'Készen állsz!';

  @override
  String get startUsingOmi => 'Omi használatának megkezdése';

  @override
  String get back => 'Vissza';

  @override
  String get keyboardShortcuts => 'Billentyűparancsok';

  @override
  String get toggleControlBar => 'Vezérlősáv váltása';

  @override
  String get pressKeys => 'Nyomja meg a billentyűket…';

  @override
  String get cmdRequired => '⌘ szükséges';

  @override
  String get invalidKey => 'Érvénytelen billentyű';

  @override
  String get space => 'Szóköz';

  @override
  String get search => 'Keresés';

  @override
  String get searchPlaceholder => 'Keresés';

  @override
  String get untitledConversation => 'Névtelen beszélgetés';

  @override
  String countRemaining(String count) {
    return '$count hátra';
  }

  @override
  String get addGoal => 'Cél hozzáadása';

  @override
  String get editGoal => 'Cél szerkesztése';

  @override
  String get icon => 'Ikon';

  @override
  String get goalTitle => 'Cél címe';

  @override
  String get current => 'Jelenlegi';

  @override
  String get target => 'Cél';

  @override
  String get saveGoal => 'Mentés';

  @override
  String get goals => 'Célok';

  @override
  String get tapToAddGoal => 'Koppints cél hozzáadásához';

  @override
  String welcomeBack(String name) {
    return 'Üdvözöljük vissza, $name';
  }

  @override
  String get yourConversations => 'A beszélgetéseid';

  @override
  String get reviewAndManageConversations => 'Tekintse át és kezelje rögzített beszélgetéseit';

  @override
  String get useMobileAppToCapture => 'Használja mobilalkalmazását hang rögzítéséhez';

  @override
  String get showAll => 'Összes megjelenítése →';

  @override
  String get noTasksForToday => 'Nincs feladat mára.\nKérdezzen Omit több feladatért, vagy hozzon létre manuálisan.';

  @override
  String get dailyScore => 'NAPI PONTSZÁM';

  @override
  String get searchResults => 'Keresési eredmények';

  @override
  String get actionItems => 'Feladatok';

  @override
  String get tasksToday => 'Ma';

  @override
  String get tasksTomorrow => 'Holnap';

  @override
  String get tasksNoDeadline => 'Nincs határidő';

  @override
  String get tasksLater => 'Később';

  @override
  String get loadingTasks => 'Feladatok betöltése…';

  @override
  String get tasks => 'Feladatok';

  @override
  String get swipeTasksToIndent => 'Húzza el a feladatokat a behúzáshoz, húzza a kategóriák között';

  @override
  String get create => 'Létrehozás';

  @override
  String get noTasksYet => 'Még nincsenek feladatok';

  @override
  String get tasksFromConversationsWillAppear =>
      'A beszélgetésekből származó feladatok itt jelennek meg.\nKattintson a Létrehozás gombra egy manuális hozzáadásához.';

  @override
  String get monthJan => 'Jan';

  @override
  String get monthFeb => 'Feb';

  @override
  String get monthMar => 'Már';

  @override
  String get monthApr => 'Ápr';

  @override
  String get monthMay => 'Máj';

  @override
  String get monthJun => 'Jún';

  @override
  String get monthJul => 'Júl';

  @override
  String get monthAug => 'Aug';

  @override
  String get monthSep => 'Szep';

  @override
  String get monthOct => 'Okt';

  @override
  String get monthNov => 'Nov';

  @override
  String get monthDec => 'Dec';

  @override
  String get timePM => 'DU';

  @override
  String get timeAM => 'DE';

  @override
  String get actionItemUpdatedSuccessfully => 'Feladat sikeresen frissítve';

  @override
  String get actionItemCreatedSuccessfully => 'Feladat sikeresen létrehozva';

  @override
  String get actionItemDeletedSuccessfully => 'Feladat sikeresen törölve';

  @override
  String get deleteActionItem => 'Feladat törlése';

  @override
  String get deleteActionItemConfirmation => 'Törlöd ezt a feladatot? Ez nem vonható vissza.';

  @override
  String get enterActionItemDescription => 'Adja meg a feladat leírását';

  @override
  String get markAsCompleted => 'Megjelölés befejezettként';

  @override
  String get setDueDateAndTime => 'Határidő és időpont beállítása';

  @override
  String get reloadingApps => 'Alkalmazások újratöltése…';

  @override
  String get loadingApps => 'Alkalmazások betöltése…';

  @override
  String get browseInstallCreateApps => 'Böngésszen, telepítsen és hozzon létre alkalmazásokat';

  @override
  String get all => 'All';

  @override
  String get open => 'Megnyitás';

  @override
  String get install => 'Telepítés';

  @override
  String get noAppsAvailable => 'Nincsenek elérhető alkalmazások';

  @override
  String get unableToLoadApps => 'Nem sikerült betölteni az alkalmazásokat';

  @override
  String get tryAdjustingSearchTermsOrFilters => 'Próbálja meg módosítani a keresési kifejezéseket vagy szűrőket';

  @override
  String get checkBackLaterForNewApps => 'Nézzen vissza később új alkalmazásokért';

  @override
  String get pleaseCheckInternetConnectionAndTryAgain => 'Kérjük, ellenőrizze az internetkapcsolatát és próbálja újra';

  @override
  String get createNewApp => 'Új alkalmazás létrehozása';

  @override
  String get buildSubmitCustomOmiApp => 'Készítsd el és nyújtsd be egyedi Omi alkalmazásodat';

  @override
  String get submittingYourApp => 'Alkalmazásod beküldése…';

  @override
  String get preparingFormForYou => 'Az űrlap előkészítése számodra…';

  @override
  String get appDetails => 'Alkalmazás részletei';

  @override
  String get paymentDetails => 'Fizetési részletek';

  @override
  String get previewAndScreenshots => 'Előnézet és képernyőképek';

  @override
  String get appCapabilities => 'Alkalmazás képességei';

  @override
  String get aiPrompts => 'MI utasítások';

  @override
  String get chatPrompt => 'Chat utasítás';

  @override
  String get chatPromptPlaceholder =>
      'Egy fantasztikus alkalmazás vagy, a feladatod, hogy válaszolj a felhasználói kérdésekre és jól éreztess velük…';

  @override
  String get conversationPrompt => 'Beszélgetési felszólítás';

  @override
  String get conversationPromptPlaceholder =>
      'Egy fantasztikus alkalmazás vagy, kapsz egy beszélgetés átírását és összefoglalóját…';

  @override
  String get notificationScopes => 'Értesítési körök';

  @override
  String get appPrivacyAndTerms => 'Alkalmazás adatvédelem és feltételek';

  @override
  String get makeMyAppPublic => 'Tedd nyilvánossá az alkalmazásomat';

  @override
  String get submitAppTermsAgreement =>
      'Az alkalmazás beküldésével elfogadom az Omi AI Szolgáltatási Feltételeit és Adatvédelmi Irányelveit';

  @override
  String get submitApp => 'Alkalmazás beküldése';

  @override
  String get needHelpGettingStarted => 'Segítségre van szükséged az induláshoz?';

  @override
  String get clickHereForAppBuildingGuides => 'Kattints ide az alkalmazáskészítési útmutatókért és dokumentációért';

  @override
  String get submitAppQuestion => 'Alkalmazás beküldése?';

  @override
  String get submitAppPublicDescription =>
      'Alkalmazásod felülvizsgálásra kerül és nyilvánossá válik. Azonnal elkezdheted használni, még a felülvizsgálat alatt is!';

  @override
  String get submitAppPrivateDescription =>
      'Alkalmazásod felülvizsgálásra kerül és privát módon elérhetővé válik számodra. Azonnal elkezdheted használni, még a felülvizsgálat alatt is!';

  @override
  String get startEarning => 'Kezdj el keresni! 💰';

  @override
  String get connectStripeOrPayPal =>
      'Csatlakoztasd a Stripe-ot vagy PayPalt, hogy fizetéseket fogadhass az alkalmazásodért.';

  @override
  String get connectNow => 'Csatlakoztatás most';

  @override
  String get installsCount => 'Telepítések';

  @override
  String get uninstallApp => 'Alkalmazás eltávolítása';

  @override
  String get subscribe => 'Feliratkozás';

  @override
  String get dataAccessNotice => 'Adathozzáférési értesítés';

  @override
  String get dataAccessWarning =>
      'Ez az alkalmazás hozzáfér az adataihoz. Az Omi AI nem felelős azért, hogy ez az alkalmazás hogyan használja, módosítja vagy törli az adatait';

  @override
  String get installApp => 'Alkalmazás telepítése';

  @override
  String get betaTesterNotice =>
      'Ön ennek az alkalmazásnak a béta tesztelője. Még nem nyilvános. Jóváhagyás után nyilvános lesz.';

  @override
  String get appUnderReviewOwner =>
      'Az alkalmazása felülvizsgálat alatt áll, és csak Ön számára látható. Jóváhagyás után nyilvános lesz.';

  @override
  String get appRejectedNotice =>
      'Az alkalmazását elutasították. Kérjük, frissítse az alkalmazás adatait, és küldje be újra felülvizsgálatra.';

  @override
  String get setupSteps => 'Beállítási lépések';

  @override
  String get setupInstructions => 'Beállítási útmutató';

  @override
  String get integrationInstructions => 'Integrációs utasítások';

  @override
  String get preview => 'Előnézet';

  @override
  String get aboutTheApp => 'Az alkalmazásról';

  @override
  String get chatPersonality => 'Chat személyiség';

  @override
  String get ratingsAndReviews => 'Értékelések és vélemények';

  @override
  String get noRatings => 'nincs értékelés';

  @override
  String ratingsCount(String count) {
    return '$count+ értékelés';
  }

  @override
  String get errorActivatingApp => 'Hiba az alkalmazás aktiválása során';

  @override
  String get integrationSetupRequired =>
      'Ha ez egy integrációs alkalmazás, győződjön meg róla, hogy a beállítás befejeződött.';

  @override
  String get installed => 'Telepítve';

  @override
  String get appIdLabel => 'Alkalmazás azonosító';

  @override
  String get appNameLabel => 'Alkalmazás neve';

  @override
  String get appNamePlaceholder => 'Nagyszerű alkalmazásom';

  @override
  String get pleaseEnterAppName => 'Kérjük, adja meg az alkalmazás nevét';

  @override
  String get categoryLabel => 'Kategória';

  @override
  String get selectCategory => 'Kategória kiválasztása';

  @override
  String get descriptionLabel => 'Leírás';

  @override
  String get appDescriptionPlaceholder =>
      'Nagyszerű alkalmazásom egy remek alkalmazás, amely csodálatos dolgokat tesz. Ez a legjobb alkalmazás!';

  @override
  String get pleaseProvideValidDescription => 'Kérjük, adjon meg érvényes leírást';

  @override
  String get appPricingLabel => 'Alkalmazás árazása';

  @override
  String get noneSelected => 'Nincs kiválasztva';

  @override
  String get appIdCopiedToClipboard => 'Alkalmazás azonosító vágólapra másolva';

  @override
  String get appCategoryModalTitle => 'Alkalmazás kategória';

  @override
  String get pricingFree => 'Ingyenes';

  @override
  String get pricingPaid => 'Fizetős';

  @override
  String get loadingCapabilities => 'Képességek betöltése…';

  @override
  String get filterInstalled => 'Telepítve';

  @override
  String get filterMyApps => 'Saját alkalmazásaim';

  @override
  String get clearSelection => 'Kijelölés törlése';

  @override
  String get filterCategory => 'Kategória';

  @override
  String get rating4PlusStars => '4+ csillag';

  @override
  String get rating3PlusStars => '3+ csillag';

  @override
  String get rating2PlusStars => '2+ csillag';

  @override
  String get rating1PlusStars => '1+ csillag';

  @override
  String get filterRating => 'Értékelés';

  @override
  String get filterCapabilities => 'Képességek';

  @override
  String get noNotificationScopesAvailable => 'Nincsenek elérhető értesítési hatókörök';

  @override
  String get popularApps => 'Népszerű alkalmazások';

  @override
  String get pleaseProvidePrompt => 'Kérjük, adjon meg egy promptot';

  @override
  String chatWithAppName(String appName) {
    return 'Chat $appName alkalmazással';
  }

  @override
  String get defaultAiAssistant => 'Alapértelmezett AI asszisztens';

  @override
  String get readyToChat => '✨ Készen áll a csevegésre!';

  @override
  String get connectionNeeded => '🌐 Kapcsolat szükséges';

  @override
  String get checkInternetConnection => 'Kérjük, ellenőrizze az internetkapcsolatot';

  @override
  String get wasThisHelpful => 'Hasznos volt ez?';

  @override
  String get thankYouForFeedback => 'Köszönjük a visszajelzést!';

  @override
  String get maxFilesUploadError => 'Egyszerre csak 4 fájlt tölthet fel';

  @override
  String get attachedFiles => '📎 Csatolt fájlok';

  @override
  String get takePhoto => 'Fénykép készítése';

  @override
  String get captureWithCamera => 'Felvétel kamerával';

  @override
  String get selectImages => 'Képek kiválasztása';

  @override
  String get chooseFromGallery => 'Válasszon a galériából';

  @override
  String get selectFile => 'Fájl kiválasztása';

  @override
  String get chooseAnyFileType => 'Bármilyen fájltípus választása';

  @override
  String get cannotReportOwnMessages => 'Nem jelentheti saját üzeneteit';

  @override
  String get messageReportedSuccessfully => '✅ Üzenet sikeresen jelentve';

  @override
  String get confirmReportMessage => 'Jelented ezt az üzenetet?';

  @override
  String get selectChatAssistant => 'Chat asszisztens kiválasztása';

  @override
  String get enableMoreApps => 'További alkalmazások engedélyezése';

  @override
  String get chatCleared => 'Chat törölve';

  @override
  String get clearChatTitle => 'Chat törlése?';

  @override
  String get confirmClearChat => 'Törlöd ezt a csevegést? Ez nem vonható vissza.';

  @override
  String get copy => 'Másolás';

  @override
  String get share => 'Megosztás';

  @override
  String get report => 'Jelentés';

  @override
  String get microphonePermissionRequired => 'Mikrofon engedély szükséges a hangfelvételhez.';

  @override
  String get microphonePermissionDenied =>
      'Mikrofon engedély megtagadva. Kérjük, adjon engedélyt a Rendszerbeállítások > Adatvédelem és biztonság > Mikrofon alatt.';

  @override
  String failedToCheckMicrophonePermission(String error) {
    return 'Nem sikerült ellenőrizni a mikrofon engedélyt: $error';
  }

  @override
  String get failedToTranscribeAudio => 'Nem sikerült átírni a hangot';

  @override
  String get transcribing => 'Átírás…';

  @override
  String get discardedConversation => 'Elvetett beszélgetés';

  @override
  String get at => 'ekkor:';

  @override
  String get from => 'ettől:';

  @override
  String get copied => 'Másolva';

  @override
  String get copyLink => 'Link másolása';

  @override
  String get hideTranscript => 'Átirat elrejtése';

  @override
  String get viewTranscript => 'Átirat megtekintése';

  @override
  String get conversationDetails => 'Beszélgetés részletei';

  @override
  String get transcript => 'Átirat';

  @override
  String segmentsCount(int count) {
    return '$count szegmens';
  }

  @override
  String get noTranscriptAvailable => 'Nincs elérhető átirat';

  @override
  String get noTranscriptMessage => 'Ehhez a beszélgetéshez nincs átirat.';

  @override
  String get conversationUrlCouldNotBeGenerated => 'A beszélgetés URL-je nem generálható.';

  @override
  String get failedToGenerateConversationLink => 'Beszélgetés link generálása sikertelen';

  @override
  String get failedToGenerateShareLink => 'Megosztási link generálása sikertelen';

  @override
  String get reloadingConversations => 'Beszélgetések újratöltése…';

  @override
  String get user => 'Felhasználó';

  @override
  String get starred => 'Csillagozott';

  @override
  String get date => 'Dátum';

  @override
  String get noResultsFound => 'Nem található eredmény';

  @override
  String get tryAdjustingSearchTerms => 'Próbálja meg módosítani a keresési kifejezéseket';

  @override
  String get starConversationsToFindQuickly => 'Csillagozza meg a beszélgetéseket, hogy gyorsan megtalálja őket itt';

  @override
  String noConversationsOnDate(String date) {
    return 'Nincsenek beszélgetések $date-kor';
  }

  @override
  String get trySelectingDifferentDate => 'Próbáljon meg egy másik dátumot kiválasztani';

  @override
  String get conversations => 'Beszélgetések';

  @override
  String get chat => 'Csevegés';

  @override
  String get actions => 'Műveletek';

  @override
  String get syncAvailable => 'Szinkronizálás elérhető';

  @override
  String get referAFriend => 'Ajánljon egy barátnak';

  @override
  String get help => 'Súgó';

  @override
  String get pro => 'Pro';

  @override
  String get upgradeToPro => 'Frissítés Omi Pro-ra';

  @override
  String get getOmiDevice => 'Omi eszköz beszerzése';

  @override
  String get loadingMemories => 'Emlékek betöltése…';

  @override
  String get allMemories => 'Összes emlék';

  @override
  String get aboutYou => 'Rólad';

  @override
  String get manual => 'Kézi';

  @override
  String get loadingYourMemories => 'Emlékeid betöltése…';

  @override
  String get createYourFirstMemory => 'Hozd létre az első emlékedet a kezdéshez';

  @override
  String get tryAdjustingFilter => 'Próbáld meg módosítani a keresést vagy a szűrőt';

  @override
  String get whatWouldYouLikeToRemember => 'Mire szeretnél emlékezni?';

  @override
  String get category => 'Kategória';

  @override
  String get public => 'Nyilvános';

  @override
  String get transcriptEditLimitReached =>
      'Ez az átirat elérte a szerkesztési korlátot. A módosításod nem lett mentve.';

  @override
  String get failedToSaveCheckConnection => 'Sikertelen mentés. Ellenőrizd a kapcsolatot.';

  @override
  String get createMemory => 'Emlékezet létrehozása';

  @override
  String get deleteMemoryConfirmation => 'Törlöd ezt az emléket? Ez nem vonható vissza.';

  @override
  String get makePrivate => 'Priváttá tétel';

  @override
  String get total => 'Összesen';

  @override
  String get makeAllMemoriesPrivate => 'Minden emlékezet priváttá tétele';

  @override
  String get makeAllMemoriesPublic => 'Minden emlékezet nyilvánossá tétele';

  @override
  String get permanentlyRemoveAllMemories => 'Minden emlékezet végleges eltávolítása az Omiból';

  @override
  String get allMemoriesAreNowPrivate => 'Minden emlékezet most privát';

  @override
  String get allMemoriesAreNowPublic => 'Minden emlékezet most nyilvános';

  @override
  String get clearOmisMemory => 'Omi memóriájának törlése';

  @override
  String clearMemoryConfirmation(int count) {
    return 'Mind a(z) $count emlék törlődik. Ez nem vonható vissza.';
  }

  @override
  String get omisMemoryCleared => 'Az Omi rólad szóló memóriája törölve lett';

  @override
  String get welcomeToOmi => 'Üdvözöljük az Omiban';

  @override
  String get continueWithApple => 'Folytatás Apple-lel';

  @override
  String get continueWithGoogle => 'Folytatás Google-lel';

  @override
  String get byContinuingYouAgree => 'A folytatással elfogadod ';

  @override
  String get termsOfService => 'Szolgáltatási feltételeinket';

  @override
  String get and => ' és ';

  @override
  String get dataAndPrivacy => 'Adatok és adatvédelem';

  @override
  String get secureAuthViaAppleId => 'Biztonságos hitelesítés Apple ID-n keresztül';

  @override
  String get secureAuthViaGoogleAccount => 'Biztonságos hitelesítés Google fiókon keresztül';

  @override
  String get whatWeCollect => 'Mit gyűjtünk';

  @override
  String get dataCollectionMessage =>
      'A folytatással beszélgetéseid, felvételeid és személyes adataid biztonságosan tárolódnak szervereiken, hogy AI-alapú betekintéseket nyújtsunk és engedélyezzük az összes app funkciót.';

  @override
  String get dataProtection => 'Adatvédelem';

  @override
  String get yourDataIsProtected => 'Adataid védettek és ';

  @override
  String get pleaseSelectYourPrimaryLanguage => 'Kérjük, válassza ki az elsődleges nyelvét';

  @override
  String get chooseYourLanguage => 'Válassza ki a nyelvét';

  @override
  String get searchLanguages => 'Nyelvek keresése';

  @override
  String get selectALanguage => 'Válasszon egy nyelvet';

  @override
  String get tryDifferentSearchTerm => 'Próbáljon ki egy másik keresési kifejezést';

  @override
  String get pleaseEnterYourName => 'Kérjük, adja meg a nevét';

  @override
  String get nameMustBeAtLeast2Characters => 'A névnek legalább 2 karakterből kell állnia';

  @override
  String get tellUsHowYouWouldLikeToBeAddressed =>
      'Mondja el nekünk, hogyan szeretné, ha megszólítanánk. Ez segít személyre szabni az Omi élményt.';

  @override
  String charactersCount(int count) {
    return '$count karakter';
  }

  @override
  String get microphoneAccess => 'Mikrofon hozzáférés';

  @override
  String get recordAudioConversations => 'Hangbeszélgetések rögzítése';

  @override
  String get screenRecording => 'Képernyőrögzítés';

  @override
  String get captureSystemAudioFromMeetings => 'Rendszerhang rögzítése találkozókból';

  @override
  String get screenRecordingDescription =>
      'Az Omi-nak képernyőrögzítési engedélyre van szüksége a rendszerhang rögzítéséhez a böngésző alapú találkozókból.';

  @override
  String get accessibility => 'Akadálymentesség';

  @override
  String get detectBrowserBasedMeetings => 'Böngésző alapú találkozók észlelése';

  @override
  String get accessibilityDescription =>
      'Az Omi-nak akadálymentesítési engedélyre van szüksége annak észleléséhez, amikor csatlakozik Zoom, Meet vagy Teams találkozókhoz a böngészőjében.';

  @override
  String get pleaseWait => 'Kérem várjon…';

  @override
  String get joinTheCommunity => 'Csatlakozz a közösséghez!';

  @override
  String get loadingProfile => 'Profil betöltése…';

  @override
  String get profileSettings => 'Profil beállításai';

  @override
  String get noEmailSet => 'Nincs beállított e-mail';

  @override
  String get userIdCopiedToClipboard => 'Felhasználói azonosító másolva';

  @override
  String get yourInformation => 'Az Ön Adatai';

  @override
  String get setYourName => 'Név beállítása';

  @override
  String get changeYourName => 'Név módosítása';

  @override
  String get voiceAndPeople => 'Hang és Emberek';

  @override
  String get teachOmiYourVoice => 'Tanítsa meg az Omi-nak a hangját';

  @override
  String get tellOmiWhoSaidIt => 'Mondja meg az Omi-nak, ki mondta 🗣️';

  @override
  String get payment => 'Fizetés';

  @override
  String get addOrChangeYourPaymentMethod => 'Fizetési mód hozzáadása vagy módosítása';

  @override
  String get preferences => 'Beállítások';

  @override
  String get helpImproveOmiBySharing => 'Segítsen az Omi fejlesztésében anonim elemzési adatok megosztásával';

  @override
  String get deleteAccount => 'Fiók Törlése';

  @override
  String get deleteYourAccountAndAllData => 'Fiók és minden adat törlése';

  @override
  String get clearLogs => 'Naplók törlése';

  @override
  String get debugLogsCleared => 'Hibakeresési naplók törölve';

  @override
  String get exportConversations => 'Beszélgetések exportálása';

  @override
  String get exportAllConversationsToJson => 'Exportálja az összes beszélgetését JSON fájlba.';

  @override
  String get conversationsExportStarted =>
      'Beszélgetések exportálása elindult. Ez eltarthat néhány másodpercig, kérem várjon.';

  @override
  String get mcpDescription =>
      'Az Omi más alkalmazásokhoz való csatlakoztatásához, hogy olvassa, keresse és kezelje az emlékeit és beszélgetéseit. Hozzon létre egy kulcsot az induláshoz.';

  @override
  String get apiKeys => 'API kulcsok';

  @override
  String errorLabel(String error) {
    return 'Hiba: $error';
  }

  @override
  String get noApiKeysFound => 'Nem találhatók API kulcsok. Hozzon létre egyet az induláshoz.';

  @override
  String get advancedSettings => 'Speciális beállítások';

  @override
  String get triggersWhenNewConversationCreated => 'Aktiválódik, amikor új beszélgetés jön létre.';

  @override
  String get triggersWhenNewTranscriptReceived => 'Aktiválódik, amikor új átirat érkezik.';

  @override
  String get realtimeAudioBytes => 'Valós idejű audio bájtok';

  @override
  String get triggersWhenAudioBytesReceived => 'Aktiválódik, amikor audio bájtok érkeznek.';

  @override
  String get everyXSeconds => 'Minden x másodperc';

  @override
  String get triggersWhenDaySummaryGenerated => 'Aktiválódik, amikor a napi összefoglaló generálódik.';

  @override
  String get tryLatestExperimentalFeatures => 'Próbálja ki az Omi csapat legújabb kísérleti funkcióit.';

  @override
  String get transcriptionServiceDiagnosticStatus => 'Átírási szolgáltatás diagnosztikai állapota';

  @override
  String get enableDetailedDiagnosticMessages =>
      'Részletes diagnosztikai üzenetek engedélyezése az átírási szolgáltatástól';

  @override
  String get autoCreateAndTagNewSpeakers => 'Új beszélők automatikus létrehozása és címkézése';

  @override
  String get automaticallyCreateNewPerson => 'Új személy automatikus létrehozása, amikor nevet észlel az átiratban.';

  @override
  String get pilotFeatures => 'Pilot funkciók';

  @override
  String get pilotFeaturesDescription => 'Ezek a funkciók tesztek, és nem garantált a támogatás.';

  @override
  String get suggestFollowUpQuestion => 'Utánkövetési kérdés javaslása';

  @override
  String get saveSettings => 'Beállítások Mentése';

  @override
  String get syncingDeveloperSettings => 'Fejlesztői beállítások szinkronizálása…';

  @override
  String get summary => 'Összefoglaló';

  @override
  String get auto => 'Automatikus';

  @override
  String get noSummaryForApp =>
      'Nincs elérhető összefoglaló ehhez az alkalmazáshoz. Próbálj ki egy másik alkalmazást a jobb eredmények érdekében.';

  @override
  String get tryAnotherApp => 'Próbáljon ki egy másik alkalmazást';

  @override
  String generatedBy(String appName) {
    return 'Létrehozta: $appName';
  }

  @override
  String get overview => 'Áttekintés';

  @override
  String get otherAppResults => 'Más alkalmazások eredményei';

  @override
  String get unknownApp => 'Ismeretlen alkalmazás';

  @override
  String get noSummaryAvailable => 'Nincs elérhető összefoglaló';

  @override
  String get conversationNoSummaryYet => 'Ennek a beszélgetésnek még nincs összefoglalója.';

  @override
  String get chooseSummarizationApp => 'Összefoglaló alkalmazás kiválasztása';

  @override
  String setAsDefaultSummarizationApp(String appName) {
    return '$appName beállítva alapértelmezett összefoglaló alkalmazásként';
  }

  @override
  String get letOmiChooseAutomatically => 'Hagyja, hogy az Omi automatikusan válassza ki a legjobb alkalmazást';

  @override
  String get deleteConversationConfirmation => 'Törlöd ezt a beszélgetést? Ez nem vonható vissza.';

  @override
  String get conversationDeleted => 'Beszélgetés törölve';

  @override
  String get generatingLink => 'Link generálása…';

  @override
  String get editConversation => 'Beszélgetés szerkesztése';

  @override
  String get conversationLinkCopiedToClipboard => 'Beszélgetés link vágólapra másolva';

  @override
  String get conversationTranscriptCopiedToClipboard => 'Beszélgetés átírása vágólapra másolva';

  @override
  String get editConversationDialogTitle => 'Beszélgetés szerkesztése';

  @override
  String get changeTheConversationTitle => 'Beszélgetés címének módosítása';

  @override
  String get conversationTitle => 'Beszélgetés címe';

  @override
  String get enterConversationTitle => 'Adja meg a beszélgetés címét…';

  @override
  String get conversationTitleUpdatedSuccessfully => 'Beszélgetés címe sikeresen frissítve';

  @override
  String get failedToUpdateConversationTitle => 'Beszélgetés címének frissítése sikertelen';

  @override
  String get errorUpdatingConversationTitle => 'Hiba a beszélgetés címének frissítése során';

  @override
  String get settingUp => 'Beállítás…';

  @override
  String get startYourFirstRecording => 'Indítsa el első felvételét';

  @override
  String get preparingSystemAudioCapture => 'Rendszer hangfelvétel előkészítése';

  @override
  String get reconnecting => 'Újracsatlakozás…';

  @override
  String get recordingActive => 'Felvétel aktív';

  @override
  String get startRecording => 'Felvétel indítása';

  @override
  String resumingInCountdown(String countdown) {
    return 'Folytatás ${countdown}mp múlva…';
  }

  @override
  String get tapPlayToResume => 'Koppintson a lejátszásra a folytatáshoz';

  @override
  String get listeningForAudio => 'Hang figyelése…';

  @override
  String get preparingAudioCapture => 'Hangfelvétel előkészítése';

  @override
  String get clickToBeginRecording => 'Kattintson a felvétel indításához';

  @override
  String get translated => 'lefordítva';

  @override
  String get liveTranscript => 'Élő átirat';

  @override
  String segmentsSingular(String count) {
    return '$count szegmens';
  }

  @override
  String segmentsPlural(String count) {
    return '$count szegmens';
  }

  @override
  String get paused => 'Szüneteltetve';

  @override
  String get initializing => 'Inicializálás…';

  @override
  String get recording => 'Felvétel';

  @override
  String microphoneChangedResumingIn(String countdown) {
    return 'Mikrofon megváltoztatva. Folytatás ${countdown}mp múlva';
  }

  @override
  String get clickPlayToResumeOrStop => 'Kattintson a lejátszásra a folytatáshoz vagy a megállításra a befejezéshez';

  @override
  String get settingUpSystemAudioCapture => 'Rendszer hangfelvétel beállítása';

  @override
  String get clickToBeginRecordingSystemAudio => 'Kattintson a rendszer hangfelvétel indításához';

  @override
  String get you => 'Ön';

  @override
  String speakerWithId(String speakerId) {
    return 'Beszélő $speakerId';
  }

  @override
  String get translatedByOmi => 'fordította az Omi';

  @override
  String get backToConversations => 'Vissza a beszélgetésekhez';

  @override
  String get systemAudio => 'Rendszer';

  @override
  String get mic => 'Mikrofon';

  @override
  String audioInputSetTo(String deviceName) {
    return 'Hangbemenet beállítva: $deviceName';
  }

  @override
  String errorSwitchingAudioDevice(String error) {
    return 'Hiba a hangeszköz váltásakor: $error';
  }

  @override
  String get selectAudioInput => 'Válasszon hangbemenetet';

  @override
  String get loadingDevices => 'Eszközök betöltése…';

  @override
  String get settingsHeader => 'BEÁLLÍTÁSOK';

  @override
  String get plansAndBilling => 'Csomagok és Számlázás';

  @override
  String get calendarIntegration => 'Naptár Integráció';

  @override
  String get dailySummary => 'Napi összefoglaló';

  @override
  String get developer => 'Fejlesztő';

  @override
  String get about => 'Névjegy';

  @override
  String get selectTime => 'Időpont választása';

  @override
  String get accountGroup => 'Fiók';

  @override
  String get signOutQuestion => 'Kijelentkezik?';

  @override
  String get signOutConfirmation =>
      'A beszélgetések megtekintéséhez újra be kell jelentkezned. A párosított eszköz és az alkalmazás beállításai ezen a telefonon maradnak.';

  @override
  String get customVocabularyHeader => 'EGYÉNI SZÓKINCS';

  @override
  String get addWordsDescription => 'Adjon hozzá szavakat, amelyeket az Ominek fel kell ismernie az átírás során.';

  @override
  String get enterWordsHint => 'Adjon meg szavakat (vesszővel elválasztva)';

  @override
  String get dailySummaryHeader => 'NAPI ÖSSZEFOGLALÓ';

  @override
  String get dailySummaryTitle => 'Napi Összefoglaló';

  @override
  String get dailySummaryDescription => 'Kapj személyre szabott összefoglalót a nap beszélgetéseiről értesítésként.';

  @override
  String get deliveryTime => 'Kézbesítési idő';

  @override
  String get subscription => 'Előfizetés';

  @override
  String get viewPlansAndUsage => 'Csomagok és Használat Megtekintése';

  @override
  String get viewPlansDescription => 'Kezelje előfizetését és tekintse meg a használati statisztikákat';

  @override
  String get addOrChangePaymentMethod => 'Adjon hozzá vagy módosítsa fizetési módját';

  @override
  String get displayOptions => 'Megjelenítési beállítások';

  @override
  String get showMeetingsInMenuBar => 'Találkozók megjelenítése a menüsorban';

  @override
  String get displayUpcomingMeetingsDescription => 'Közelgő találkozók megjelenítése a menüsorban';

  @override
  String get showEventsWithoutParticipants => 'Résztvevők nélküli események megjelenítése';

  @override
  String get includePersonalEventsDescription => 'Résztvevők nélküli személyes események befoglalása';

  @override
  String get upcomingMeetings => 'Közelgő találkozók';

  @override
  String get checkingNext7Days => 'A következő 7 nap ellenőrzése';

  @override
  String get shortcuts => 'Gyorsbillentyűk';

  @override
  String get shortcutChangeInstruction =>
      'Kattintson egy gyorsbillentyűre a módosításához. Nyomja meg az Escape gombot a megszakításhoz.';

  @override
  String get importDataDescription => 'Adatok importálása más forrásokból';

  @override
  String get exportConversationsDescription => 'Beszélgetések exportálása JSON-ba';

  @override
  String get exportingConversations => 'Beszélgetések exportálása…';

  @override
  String get deleteKnowledgeGraphQuestion => 'Törölni a tudásgráfot?';

  @override
  String get connectOmiWithAI => 'Csatlakoztassa az Omi-t AI asszisztensekhez';

  @override
  String get noAPIKeys => 'Nincsenek API kulcsok. Hozzon létre egyet a kezdéshez.';

  @override
  String get autoCreateWhenDetected => 'Automatikus létrehozás név észlelésekor';

  @override
  String get trackPersonalGoals => 'Személyes célok követése a főoldalon';

  @override
  String get endpointURL => 'Végpont URL';

  @override
  String get links => 'Linkek';

  @override
  String get discordMemberCount => 'Több mint 8000 tag a Discordon';

  @override
  String get userInformation => 'Felhasználói információk';

  @override
  String get capabilities => 'Képességek';

  @override
  String get previewScreenshots => 'Képernyőkép előnézet';

  @override
  String get holdOnPreparingForm => 'Várjon, előkészítjük az űrlapot';

  @override
  String get bySubmittingYouAgreeToOmi => 'Beküldéssel elfogadja az Omi ';

  @override
  String get termsAndPrivacyPolicy => 'Feltételek és Adatvédelmi Irányelvek';

  @override
  String get helpsDiagnoseIssuesAutoDeletes =>
      'Segít a problémák diagnosztizálásában. 3 nap után automatikusan törlődik.';

  @override
  String get manageYourApp => 'Alkalmazás kezelése';

  @override
  String get updatingYourApp => 'Alkalmazás frissítése';

  @override
  String get fetchingYourAppDetails => 'Alkalmazás részleteinek lekérése';

  @override
  String get updateAppQuestion => 'Alkalmazás frissítése?';

  @override
  String get updateAppConfirmation => 'A változtatások a csapatunk általi felülvizsgálat után lépnek érvénybe.';

  @override
  String get updateApp => 'Alkalmazás frissítése';

  @override
  String get createAndSubmitNewApp => 'Új alkalmazás létrehozása és beküldése';

  @override
  String appsCount(String count) {
    return 'Alkalmazások ($count)';
  }

  @override
  String privateAppsCount(String count) {
    return 'Privát alkalmazások ($count)';
  }

  @override
  String publicAppsCount(String count) {
    return 'Nyilvános alkalmazások ($count)';
  }

  @override
  String get no => 'Nem';

  @override
  String get subscriptionCancelledSuccessfully =>
      'Előfizetés sikeresen lemondva. Az aktuális számlázási időszak végéig aktív marad.';

  @override
  String get failedToCancelSubscription => 'Az előfizetés lemondása sikertelen. Kérjük, próbálja újra.';

  @override
  String get invalidPaymentUrl => 'Érvénytelen fizetési URL';

  @override
  String get permissionsAndTriggers => 'Engedélyek és triggerek';

  @override
  String get chatFeatures => 'Chat funkciók';

  @override
  String get uninstall => 'Eltávolítás';

  @override
  String get installs => 'TELEPÍTÉSEK';

  @override
  String get priceLabel => 'ÁR';

  @override
  String get updatedLabel => 'FRISSÍTVE';

  @override
  String get createdLabel => 'LÉTREHOZVA';

  @override
  String get featuredLabel => 'KIEMELT';

  @override
  String get cancelSubscriptionQuestion => 'Előfizetés lemondása?';

  @override
  String get cancelSubscriptionConfirmation => 'Az aktuális számlázási időszak végéig továbbra is hozzáférhet.';

  @override
  String get cancelSubscriptionButton => 'Előfizetés lemondása';

  @override
  String get cancelling => 'Lemondás…';

  @override
  String get betaTesterMessage =>
      'Ön ennek az alkalmazásnak a béta tesztelője. Még nem nyilvános. A jóváhagyás után lesz nyilvános.';

  @override
  String get appUnderReviewMessage =>
      'Az alkalmazása felülvizsgálat alatt áll és csak Ön láthatja. A jóváhagyás után lesz nyilvános.';

  @override
  String get appRejectedMessage => 'Az alkalmazása el lett utasítva. Kérjük, frissítse az adatokat és küldje el újra.';

  @override
  String get invalidIntegrationUrl => 'Érvénytelen integrációs URL';

  @override
  String get tapToComplete => 'Koppints a befejezéshez';

  @override
  String get invalidSetupInstructionsUrl => 'Érvénytelen beállítási útmutató URL';

  @override
  String get pushToTalk => 'Nyomd meg a beszédhez';

  @override
  String get summaryPrompt => 'Összefoglaló prompt';

  @override
  String get pleaseSelectARating => 'Kérjük, válasszon értékelést';

  @override
  String get reviewAddedSuccessfully => 'Vélemény sikeresen hozzáadva 🚀';

  @override
  String get reviewUpdatedSuccessfully => 'Vélemény sikeresen frissítve 🚀';

  @override
  String get failedToSubmitReview => 'Nem sikerült elküldeni a véleményt. Kérlek próbáld újra.';

  @override
  String get addYourReview => 'Értékelés hozzáadása';

  @override
  String get editYourReview => 'Értékelés szerkesztése';

  @override
  String get writeAReviewOptional => 'Írjon értékelést (opcionális)';

  @override
  String get submitReview => 'Értékelés küldése';

  @override
  String get updateReview => 'Értékelés frissítése';

  @override
  String get yourReview => 'Az Ön értékelése';

  @override
  String get anonymousUser => 'Névtelen felhasználó';

  @override
  String get issueActivatingApp => 'Probléma merült fel az alkalmazás aktiválásakor. Kérjük, próbálja újra.';

  @override
  String get dataAccessNoticeDescription =>
      'Ez az alkalmazás hozzá fog férni az adataidhoz. Az Omi AI nem felelős azért, hogy ez az alkalmazás hogyan használja, módosítja vagy törli az adataidat';

  @override
  String get copyUrl => 'URL másolása';

  @override
  String get txtFormat => 'TXT';

  @override
  String get pdfFormat => 'PDF';

  @override
  String get weekdayMon => 'Hét';

  @override
  String get weekdayTue => 'Kedd';

  @override
  String get weekdayWed => 'Szer';

  @override
  String get weekdayThu => 'Csüt';

  @override
  String get weekdayFri => 'Pén';

  @override
  String get weekdaySat => 'Szo';

  @override
  String get weekdaySun => 'Vas';

  @override
  String serviceIntegrationComingSoon(String serviceName) {
    return '$serviceName integráció hamarosan';
  }

  @override
  String alreadyExportedTo(String platform) {
    return 'Már exportálva ide: $platform';
  }

  @override
  String get anotherPlatform => 'másik platform';

  @override
  String pleaseAuthenticateWithService(String serviceName) {
    return 'Kérjük, jelentkezzen be a $serviceName szolgáltatásba a Beállítások > Feladatintegrációk menüben';
  }

  @override
  String addingToService(String serviceName) {
    return 'Hozzáadás a $serviceName szolgáltatáshoz…';
  }

  @override
  String addedToService(String serviceName) {
    return 'Hozzáadva a $serviceName szolgáltatáshoz';
  }

  @override
  String failedToAddToService(String serviceName) {
    return 'Nem sikerült hozzáadni a $serviceName szolgáltatáshoz';
  }

  @override
  String get permissionDeniedForAppleReminders => 'Engedély megtagadva az Apple Emlékeztetők számára';

  @override
  String failedToCreateApiKey(String error) {
    return 'Nem sikerült létrehozni a szolgáltató API-kulcsát: $error';
  }

  @override
  String get createAKey => 'Kulcs létrehozása';

  @override
  String get apiKeyRevokedSuccessfully => 'API-kulcs sikeresen visszavonva';

  @override
  String failedToRevokeApiKey(String error) {
    return 'Nem sikerült visszavonni az API-kulcsot: $error';
  }

  @override
  String get omiApiKeys => 'Omi API-kulcsok';

  @override
  String get apiKeysDescription =>
      'Az API-kulcsokat hitelesítésre használják, amikor az alkalmazásod kommunikál az Omi szerverrel. Lehetővé teszik az alkalmazásod számára, hogy emlékeket hozzon létre és biztonságosan hozzáférjen más Omi szolgáltatásokhoz.';

  @override
  String get aboutOmiApiKeys => 'Az Omi API-kulcsokról';

  @override
  String get yourNewKey => 'Az új kulcsod:';

  @override
  String get copyToClipboard => 'Másolás a vágólapra';

  @override
  String get pleaseCopyKeyNow => 'Kérjük, másold le most és írd le valahova biztonságos helyre. ';

  @override
  String get willNotSeeAgain => 'Nem fogod tudni újra látni.';

  @override
  String get revokeKey => 'Kulcs visszavonása';

  @override
  String get revokeApiKeyQuestion => 'API-kulcs visszavonása?';

  @override
  String get revokeApiKeyWarning =>
      'A kulcsot használó alkalmazások elveszítik az API-hozzáférést. Ez nem vonható vissza.';

  @override
  String get revoke => 'Visszavonás';

  @override
  String get whatWouldYouLikeToCreate => 'Mit szeretne létrehozni?';

  @override
  String get createAnApp => 'Alkalmazás létrehozása';

  @override
  String get itemApp => 'Alkalmazás';

  @override
  String keepItemPublic(String item) {
    return '$item nyilvános tartása';
  }

  @override
  String makeItemPublicQuestion(String item) {
    return '$item nyilvánossá tétele?';
  }

  @override
  String makeItemPrivateQuestion(String item) {
    return '$item priváttá tétele?';
  }

  @override
  String makeItemPublicExplanation(String item) {
    return 'Ha nyilvánossá teszi a(z) $item-t, mindenki használhatja';
  }

  @override
  String makeItemPrivateExplanation(String item) {
    return 'Ha most priváttá teszi a(z) $item-t, az mindenki számára leáll és csak ön láthatja';
  }

  @override
  String get manageApp => 'Alkalmazás kezelése';

  @override
  String deleteItemTitle(String item) {
    return '$item törlése';
  }

  @override
  String deleteItemQuestion(String item) {
    return '$item törlése?';
  }

  @override
  String deleteItemConfirmation(String item) {
    return 'A(z) $item törlődik. Ez nem vonható vissza.';
  }

  @override
  String get revokeKeyQuestion => 'Kulcs visszavonása?';

  @override
  String revokeKeyConfirmation(String keyName) {
    return 'Minden, ami a(z) \"$keyName\" kulcsot használja, elveszíti a hozzáférést. Ez nem vonható vissza.';
  }

  @override
  String get createNewKey => 'Új kulcs létrehozása';

  @override
  String get keyNameHint => 'pl. Claude Desktop';

  @override
  String get pleaseEnterAName => 'Kérjük, adjon meg egy nevet.';

  @override
  String failedToCreateKeyWithError(String error) {
    return 'Nem sikerült létrehozni a kulcsot: $error';
  }

  @override
  String get failedToCreateKeyTryAgain => 'Nem sikerült létrehozni a kulcsot. Kérjük, próbálja újra.';

  @override
  String get keyCreated => 'Kulcs létrehozva';

  @override
  String get keyCreatedMessage => 'Az új kulcsa létrejött. Kérjük, másolja most. Nem fogja tudni újra megtekinteni.';

  @override
  String get keyWord => 'Kulcs';

  @override
  String get externalAppAccess => 'Külső alkalmazás hozzáférés';

  @override
  String get externalAppAccessDescription =>
      'A következő telepített alkalmazásoknak külső integrációi vannak, és hozzáférhetnek az adataihoz, például beszélgetésekhez és emlékekhez.';

  @override
  String get noExternalAppsHaveAccess => 'Egyetlen külső alkalmazásnak sincs hozzáférése az adataihoz.';

  @override
  String get maximumSecurityE2ee => 'Maximális biztonság (E2EE)';

  @override
  String get importantTradeoffs => 'Fontos kompromisszumok:';

  @override
  String get e2eeTradeoff1 => '• Egyes funkciók, mint például a külső alkalmazás-integrációk, letilthatók.';

  @override
  String get e2eeTradeoff2 => '• Ha elveszíti jelszavát, az adatai nem állíthatók helyre.';

  @override
  String get featureComingSoon => 'Ez a funkció hamarosan érkezik!';

  @override
  String get migrationInProgressMessage =>
      'Migráció folyamatban. A védelmi szintet nem módosíthatja, amíg be nem fejeződik.';

  @override
  String get migrationFailed => 'A migráció sikertelen';

  @override
  String migratingFromTo(String source, String target) {
    return 'Migráció $source típusról $target típusra';
  }

  @override
  String objectsCount(String processed, String total) {
    return '$processed / $total objektum';
  }

  @override
  String get secureEncryption => 'Biztonságos titkosítás';

  @override
  String get endToEndEncryption => 'Végpontok közötti titkosítás';

  @override
  String get dataAlwaysEncrypted =>
      'A szinttől függetlenül az adatai mindig titkosítva vannak nyugalmi állapotban és átvitel közben.';

  @override
  String get readOnlyScope => 'Csak olvasható';

  @override
  String get fullAccessScope => 'Teljes hozzáférés';

  @override
  String get readScope => 'Olvasás';

  @override
  String get writeScope => 'Írás';

  @override
  String get apiKeyCreated => 'API kulcs létrehozva!';

  @override
  String get saveKeyWarning => 'Mentse el ezt a kulcsot most! Nem fogja tudni újra megtekinteni.';

  @override
  String get yourApiKey => 'AZ ÖN API KULCSA';

  @override
  String get tapToCopy => 'Másoláshoz érintse meg';

  @override
  String get copyKey => 'Kulcs másolása';

  @override
  String get createApiKey => 'API kulcs létrehozása';

  @override
  String get accessDataProgrammatically => 'Programozott hozzáférés az adataihoz';

  @override
  String get keyNameLabel => 'KULCS NEVE';

  @override
  String get keyNamePlaceholder => 'pl. Az én integrációm';

  @override
  String get permissionsLabel => 'ENGEDÉLYEK';

  @override
  String get permissionsInfoNote =>
      'R = Olvasás, W = Írás. Alapértelmezés szerint csak olvasható, ha nincs semmi kiválasztva.';

  @override
  String get developerApi => 'Fejlesztői API';

  @override
  String get createAKeyToGetStarted => 'Hozzon létre egy kulcsot a kezdéshez';

  @override
  String errorWithMessage(String error) {
    return 'Hiba: $error';
  }

  @override
  String get omiTraining => 'Omi Képzés';

  @override
  String get trainingDataProgram => 'Képzési adatprogram';

  @override
  String get getOmiUnlimitedFree =>
      'Szerezze meg az Omi Pro-t ingyen, ha hozzájárul adataival az AI modellek képzéséhez.';

  @override
  String get trainingDataBullets =>
      '• Az adataid segítenek az AI-modellek fejlesztésében\n• Csak a nem érzékeny adatok kerülnek megosztásra';

  @override
  String get learnMoreAtOmiTraining => 'További információ: omi.me/training';

  @override
  String get agreeToContributeData => 'Megértem és beleegyezem, hogy hozzájáruljak adataimmal az AI képzéséhez';

  @override
  String get submitRequest => 'Kérelem beküldése';

  @override
  String get thankYouRequestUnderReview => 'Köszönjük! Kérelme felülvizsgálat alatt áll. Értesítjük a jóváhagyás után.';

  @override
  String planRemainsActiveUntil(String date) {
    return 'A csomagja $date-ig aktív marad. Ezután elveszíti a korlátlan funkciókhoz való hozzáférést.';
  }

  @override
  String get confirmCancellation => 'Lemondás megerősítése';

  @override
  String get keepMyPlan => 'Csomagom megtartása';

  @override
  String get subscriptionSetToCancel => 'Az előfizetése az időszak végén törlésre van beállítva.';

  @override
  String get switchedToOnDevice => 'Eszközön történő átírásra váltva';

  @override
  String get couldNotSwitchToFreePlan => 'Nem sikerült váltani az ingyenes csomagra. Kérjük, próbálja újra.';

  @override
  String get couldNotLoadPlans => 'Nem sikerült betölteni az elérhető csomagokat. Kérjük, próbálja újra.';

  @override
  String get selectedPlanNotAvailable => 'A kiválasztott csomag nem érhető el. Kérjük, próbálja újra.';

  @override
  String get upgradeToAnnualPlan => 'Frissítés éves csomagra';

  @override
  String get importantBillingInfo => 'Fontos számlázási információk:';

  @override
  String get monthlyPlanContinues => 'Jelenlegi havi csomagja a számlázási időszak végéig folytatódik';

  @override
  String get paymentMethodCharged =>
      'A meglévő fizetési módja automatikusan terhelésre kerül, amikor a havi csomagja lejár';

  @override
  String get annualSubscriptionStarts => '12 hónapos éves előfizetése automatikusan elindul a terhelés után';

  @override
  String get thirteenMonthsCoverage => 'Összesen 13 hónap lefedettséget kap (jelenlegi hónap + 12 hónap éves)';

  @override
  String get confirmUpgrade => 'Frissítés megerősítése';

  @override
  String get confirmPlanChange => 'Csomagváltás megerősítése';

  @override
  String get confirmAndProceed => 'Megerősítés és folytatás';

  @override
  String get upgradeScheduled => 'Frissítés ütemezve';

  @override
  String get changePlan => 'Csomag váltás';

  @override
  String get upgradeAlreadyScheduled => 'Az éves csomagra való frissítése már ütemezve van';

  @override
  String get youAreOnUnlimitedPlan => 'Ön a Korlátlan csomagban van.';

  @override
  String planEndedOn(String date) {
    return 'A csomagja $date-án lejárt.\nIratkozzon fel újra most - azonnal felszámítjuk az új számlázási időszakot.';
  }

  @override
  String yourPlanEndsOn(String plan, String date) {
    return 'A $plan csomagod $date-án lejár.';
  }

  @override
  String resubscribeNowNoChargeUntil(String date) {
    return 'Iratkozzon fel újra most, hogy megtartsa előnyeit - nincs díj $date-ig.';
  }

  @override
  String planSetToCancelOn(String date) {
    return 'A csomagja $date-án törlésre van beállítva.\nIratkozzon fel újra most, hogy megtartsa előnyeit - nincs díj $date-ig.';
  }

  @override
  String get annualPlanStartsAutomatically => 'Az éves csomagja automatikusan elindul, amikor a havi csomagja lejár.';

  @override
  String yourPlanWillRenewOn(String plan, String date) {
    return 'A $plan csomagod $date-án megújul.';
  }

  @override
  String planRenewsOn(String date) {
    return 'A csomagja $date-án megújul.';
  }

  @override
  String get unlimitedConversations => 'Korlátlan beszélgetések';

  @override
  String get askOmiAnything => 'Kérdezzen Omi-tól bármit az életéről';

  @override
  String get unlockOmiInfiniteMemory => 'Korlátlan emlék';

  @override
  String get youreOnAnnualPlan => 'Ön az éves csomagon van';

  @override
  String get alreadyBestValuePlan => 'Már a legjobb értékű csomagja van. Nincs szükség változtatásra.';

  @override
  String get unableToLoadPlans => 'Nem sikerült betölteni a csomagokat';

  @override
  String get checkConnectionTryAgain => 'Ellenőrizd a kapcsolatot, és próbáld újra.';

  @override
  String get useFreePlan => 'Ingyenes csomag használata';

  @override
  String get continueText => 'Folytatás';

  @override
  String get checkoutExistingSubscription =>
      'Már van előfizetésed. Új indítása helyett kezeld a meglévő előfizetésedet.';

  @override
  String get resubscribeFirstToChangePlans => 'Csomagváltáshoz először fizess elő újra.';

  @override
  String get resubscribe => 'Újra feliratkozás';

  @override
  String get couldNotOpenPaymentSettings => 'Nem sikerült megnyitni a fizetési beállításokat. Kérjük, próbálja újra.';

  @override
  String get managePaymentMethod => 'Fizetési mód kezelése';

  @override
  String get cancelSubscription => 'Előfizetés lemondása';

  @override
  String endsOnDate(String date) {
    return 'Lejár: $date';
  }

  @override
  String get active => 'Aktív';

  @override
  String get freePlan => 'Ingyenes csomag';

  @override
  String get configure => 'Beállítás';

  @override
  String get privacyInformation => 'Adatvédelmi információk';

  @override
  String get yourPrivacyMattersToUs => 'Adatai védelme fontos számunkra';

  @override
  String get whatWeTrack => 'Mit követünk nyomon';

  @override
  String get anonymityAndPrivacy => 'Anonimitás és adatvédelem';

  @override
  String get optInAndOptOutOptions => 'Feliratkozási és leiratkozási lehetőségek';

  @override
  String get ourCommitment => 'Elkötelezettségünk';

  @override
  String get password => 'Jelszó';

  @override
  String get saveCredentials => 'Hitelesítő adatok mentése';

  @override
  String get clearCredentials => 'Hitelesítő adatok törlése';

  @override
  String summaryGeneratedForDate(String date) {
    return 'Összefoglaló létrehozva: $date';
  }

  @override
  String get failedToGenerateSummaryCheckConversations =>
      'Nem sikerült létrehozni az összefoglalót. Győződjön meg róla, hogy vannak beszélgetései aznap.';

  @override
  String get summaryNotFound => 'Összefoglaló nem található';

  @override
  String get yourDaysJourney => 'A napod útja';

  @override
  String get highlights => 'Kiemelések';

  @override
  String get unresolvedQuestions => 'Megoldatlan kérdések';

  @override
  String get decisions => 'Döntések';

  @override
  String get learnings => 'Tanulságok';

  @override
  String get autoDeletesAfterThreeDays => 'Automatikusan törlődik 3 nap után.';

  @override
  String get knowledgeGraphDeletedSuccessfully => 'Tudásgráf sikeresen törölve';

  @override
  String get exportStartedMayTakeFewSeconds => 'Exportálás elindítva. Ez eltarthat néhány másodpercig…';

  @override
  String get configureDailySummaryDigest => 'Állítsa be a napi feladatösszesítőt';

  @override
  String accessesDataTypes(String dataTypes) {
    return 'Hozzáfér: $dataTypes';
  }

  @override
  String triggeredByType(String triggerType) {
    return '$triggerType által kiváltva';
  }

  @override
  String accessesAndTriggeredBy(String accessDescription, String triggerDescription) {
    return '$accessDescription és $triggerDescription.';
  }

  @override
  String isTriggeredBy(String triggerDescription) {
    return '$triggerDescription.';
  }

  @override
  String get noSpecificDataAccessConfigured => 'Nincs beállítva specifikus adathozzáférés.';

  @override
  String get minutes => 'perc';

  @override
  String get omiHas => 'Omi:';

  @override
  String get premiumMinutesUsed => 'Prémium percek elhasználva.';

  @override
  String get setupOnDevice => 'Eszközön beállítás';

  @override
  String get forUnlimitedFreeTranscription => 'korlátlan ingyenes átíráshoz.';

  @override
  String premiumMinsLeft(int count) {
    return '$count prémium perc maradt.';
  }

  @override
  String get alwaysAvailable => 'mindig elérhető.';

  @override
  String get importHistory => 'Importálási előzmények';

  @override
  String get noImportsYet => 'Még nincs importálás';

  @override
  String get selectZipFileToImport => 'Válassza ki az importálandó .zip fájlt!';

  @override
  String get otherDevicesComingSoon => 'Más eszközök hamarosan';

  @override
  String get deleteAllLimitlessConversations => 'Törli az összes Limitless beszélgetést?';

  @override
  String get deleteAllLimitlessWarning =>
      'A Limitlessből importált összes beszélgetés törlődik. Ez nem vonható vissza.';

  @override
  String deletedLimitlessConversations(int count) {
    return '$count Limitless beszélgetés törölve';
  }

  @override
  String get failedToDeleteConversations => 'A beszélgetések törlése sikertelen';

  @override
  String get deleteImportedData => 'Importált adatok törlése';

  @override
  String get statusPending => 'Függőben';

  @override
  String get statusProcessing => 'Feldolgozás';

  @override
  String get statusCompleted => 'Befejezve';

  @override
  String get statusFailed => 'Sikertelen';

  @override
  String nConversations(int count) {
    return '$count beszélgetés';
  }

  @override
  String get pleaseEnterName => 'Kérjük, adjon meg egy nevet';

  @override
  String get nameMustBeBetweenCharacters => 'A névnek 2 és 40 karakter között kell lennie';

  @override
  String get deleteSampleQuestion => 'Minta törlése?';

  @override
  String deleteSampleConfirmation(String name) {
    return '$name hangmintája törlődik. Ez nem vonható vissza.';
  }

  @override
  String get confirmDeletion => 'Törlés megerősítése';

  @override
  String deletePersonConfirmation(String name) {
    return 'Ez eltávolítja $name hangmintáit, és nem vonható vissza. A korábbi beszélgetésekben elhangzott mondatai névtelen beszélőkké válnak.';
  }

  @override
  String get howItWorksTitle => 'Hogyan működik?';

  @override
  String get tapToDelete => 'Koppintson a törléshez';

  @override
  String get newTag => 'ÚJ';

  @override
  String get needHelpChatWithUs => 'Segítségre van szüksége? Csevegjen velünk';

  @override
  String get localStorageEnabled => 'Helyi tárolás engedélyezve';

  @override
  String get localStorageDisabled => 'Helyi tárolás letiltva';

  @override
  String failedToUpdateSettings(String error) {
    return 'A beállítások frissítése sikertelen: $error';
  }

  @override
  String get privacyNotice => 'Adatvédelmi figyelmeztetés';

  @override
  String get recordingsMayCaptureOthers =>
      'A felvételek rögzíthetik mások hangját. A bekapcsolás előtt győződjön meg arról, hogy minden résztvevő beleegyezését megkapta.';

  @override
  String get enable => 'Engedélyezés';

  @override
  String get storeAudioOnPhone => 'Hang megtartása a telefonon';

  @override
  String get on => 'Be';

  @override
  String get storeAudioDescription =>
      'A legutóbbi beszélgetéseket azonnal lejátszhatod a telefonodról. Az Omi az elmúlt 7 nap felvételeit tartja meg, legfeljebb 2 GB-ig, a még fel nem töltött hangot pedig mindig megőrzi. Válaszd a Mindig lehetőséget, ha mindent meg szeretnél tartani.';

  @override
  String get cloudStorageEnabled => 'Felhőtárhely engedélyezve';

  @override
  String get cloudStorageDisabled => 'Felhőtárhely letiltva';

  @override
  String get enableCloudStorage => 'Felhőtárhely engedélyezése';

  @override
  String get storeAudioOnCloud => 'Hanganyag tárolása felhőben';

  @override
  String get cloudStorageDialogMessage =>
      'Valós idejű felvételei a beszéd közben privát felhőtárhelyen kerülnek tárolásra.';

  @override
  String get storeAudioCloudDescription => 'Felvételeidet beszéd közben feltölti, hogy később vissza tudd játszani.';

  @override
  String get downloadingFirmware => 'Firmware letöltése';

  @override
  String get installingFirmware => 'Firmware telepítése';

  @override
  String get firmwareUpdateWarning =>
      'Ne zárja be az alkalmazást és ne kapcsolja ki az eszközt. Ez károsíthatja az eszközét.';

  @override
  String get firmwareUpdated => 'Firmware frissítve';

  @override
  String restartDeviceToComplete(Object deviceName) {
    return 'Kérjük, indítsa újra a(z) $deviceName eszközét a frissítés befejezéséhez.';
  }

  @override
  String get yourDeviceIsUpToDate => 'Az eszköze naprakész';

  @override
  String get currentVersion => 'Jelenlegi verzió';

  @override
  String get latestVersion => 'Legújabb verzió';

  @override
  String get whatsNew => 'Újdonságok';

  @override
  String get installUpdate => 'Frissítés telepítése';

  @override
  String get updateNow => 'Frissítés most';

  @override
  String get updateGuide => 'Frissítési útmutató';

  @override
  String get checkingForUpdates => 'Frissítések keresése';

  @override
  String get checkingFirmwareVersion => 'Firmware verzió ellenőrzése…';

  @override
  String get firmwareUpdate => 'Firmware frissítés';

  @override
  String get payments => 'Fizetések';

  @override
  String get connectPaymentMethodInfo =>
      'Csatlakoztasson alább egy fizetési módot, hogy elkezdhesse fogadni a kifizetéseket az alkalmazásaiért.';

  @override
  String get selectedPaymentMethod => 'Kiválasztott fizetési mód';

  @override
  String get availablePaymentMethods => 'Elérhető fizetési módok';

  @override
  String get activeStatus => 'Aktív';

  @override
  String get connectedStatus => 'Csatlakoztatva';

  @override
  String get notConnectedStatus => 'Nincs csatlakoztatva';

  @override
  String get setActive => 'Beállítás aktívként';

  @override
  String get getPaidThroughStripe => 'Kapjon fizetést az alkalmazás-eladásaiért a Stripe-on keresztül';

  @override
  String get monthlyPayouts => 'Havi kifizetések';

  @override
  String get monthlyPayoutsDescription =>
      'Kapjon havi kifizetéseket közvetlenül a számlájára, amikor eléri a 10 \$ bevételt';

  @override
  String get secureAndReliable => 'Biztonságos és megbízható';

  @override
  String get stripeSecureDescription =>
      'A Stripe biztonságos és időben történő átutalásokat biztosít az alkalmazás bevételeihez';

  @override
  String get selectYourCountry => 'Válassza ki az országát';

  @override
  String get countrySelectionPermanent => 'Az országválasztás végleges és később nem módosítható.';

  @override
  String get byClickingConnectNow => 'A \"Csatlakozás most\" gombra kattintva elfogadja';

  @override
  String get stripeConnectedAccountAgreement => 'Stripe Connected Account megállapodás';

  @override
  String get errorConnectingToStripe => 'Hiba a Stripe-hoz való csatlakozáskor! Kérjük, próbálja újra később.';

  @override
  String get connectingYourStripeAccount => 'Stripe fiókjának csatlakoztatása';

  @override
  String get stripeOnboardingInstructions =>
      'Kérjük, fejezze be a Stripe bevezetési folyamatot a böngészőjében. Ez az oldal automatikusan frissül a befejezés után.';

  @override
  String get failedTryAgain => 'Sikertelen? Próbálja újra';

  @override
  String get illDoItLater => 'Később megcsinálom';

  @override
  String get successfullyConnected => 'Sikeresen csatlakoztatva!';

  @override
  String get stripeReadyForPayments =>
      'Stripe-fiókja készen áll a kifizetések fogadására. Azonnal elkezdheti a keresést az alkalmazás-eladásaiból.';

  @override
  String get updateStripeDetails => 'Stripe adatok frissítése';

  @override
  String get errorUpdatingStripeDetails => 'Hiba a Stripe adatok frissítésekor! Kérjük, próbálja újra később.';

  @override
  String get updatePayPal => 'PayPal frissítése';

  @override
  String get setUpPayPal => 'PayPal beállítása';

  @override
  String get updatePayPalAccountDetails => 'Frissítse PayPal-fiókja adatait';

  @override
  String get connectPayPalToReceivePayments =>
      'Csatlakoztassa PayPal-fiókját, hogy elkezdhesse fogadni a kifizetéseket az alkalmazásaiért';

  @override
  String get paypalEmail => 'PayPal e-mail';

  @override
  String get paypalMeLink => 'PayPal.me link';

  @override
  String get stripeRecommendation =>
      'Ha a Stripe elérhető az Ön országában, erősen javasoljuk, hogy használja a gyorsabb és egyszerűbb kifizetésekhez.';

  @override
  String get updatePayPalDetails => 'PayPal adatok frissítése';

  @override
  String get savePayPalDetails => 'PayPal adatok mentése';

  @override
  String get pleaseEnterPayPalEmail => 'Kérjük, adja meg PayPal e-mail címét';

  @override
  String get pleaseEnterPayPalMeLink => 'Kérjük, adja meg PayPal.me linkjét';

  @override
  String get doNotIncludeHttpInLink => 'Ne adjon meg http, https vagy www előtagot a linkben';

  @override
  String get pleaseEnterValidPayPalMeLink => 'Kérjük, adjon meg egy érvényes PayPal.me linket';

  @override
  String get pleaseEnterValidEmail => 'Kérjük, adjon meg egy érvényes e-mail címet';

  @override
  String get syncingYourRecordings => 'Felvételek szinkronizálása';

  @override
  String get syncYourRecordings => 'Szinkronizáld a felvételeidet';

  @override
  String get syncNow => 'Szinkronizálás most';

  @override
  String get error => 'Hiba';

  @override
  String get speechSamples => 'Hangminták';

  @override
  String additionalSampleIndex(String index) {
    return 'További minta $index';
  }

  @override
  String durationSeconds(String seconds) {
    return 'Időtartam: $seconds másodperc';
  }

  @override
  String get additionalSpeechSampleRemoved => 'További hangminta eltávolítva';

  @override
  String get consentDataMessage =>
      'A folytatással beszélgetéseit, felvételeit és személyes adatait biztonságosan tároljuk szervereinken. Hangfelvételeit és átiratait harmadik féltől származó AI szolgáltatások dolgozzák fel (beleértve a Deepgramot az átíráshoz és az OpenAI-t az elemzéshez), hogy AI-alapú betekintéseket nyújtsunk Önnek és az alkalmazás összes funkcióját biztosítsuk.';

  @override
  String get tasksEmptyStateMessage => 'Feladat létrehozásához kezdj beszélgetést.';

  @override
  String get clearChatAction => 'Chat törlése';

  @override
  String get enableApps => 'Alkalmazások engedélyezése';

  @override
  String get omiAppName => 'Omi';

  @override
  String get showMore => 'mutass többet ↓';

  @override
  String get showLess => 'mutass kevesebbet ↑';

  @override
  String get loadingYourRecording => 'Felvétel betöltése…';

  @override
  String get photoDiscardedMessage => 'Ez a fotó el lett vetve, mert nem volt jelentős.';

  @override
  String get analyzing => 'Elemzés…';

  @override
  String get searchCountries => 'Országok keresése...';

  @override
  String get checkingAppleWatch => 'Apple Watch ellenőrzése…';

  @override
  String get installOmiOnAppleWatch => 'Telepítse az Omit az\nApple Watch-ra';

  @override
  String get installOmiOnAppleWatchDescription =>
      'Az Apple Watch Omival való használatához először telepítenie kell az Omi alkalmazást az órájára.';

  @override
  String get openOmiOnAppleWatch => 'Nyissa meg az Omit az\nApple Watch-on';

  @override
  String get openOmiOnAppleWatchDescription =>
      'Az Omi alkalmazás telepítve van az Apple Watch-ra. Nyissa meg és érintse meg a Start gombot.';

  @override
  String get openWatchApp => 'Watch alkalmazás megnyitása';

  @override
  String get iveInstalledAndOpenedTheApp => 'Telepítettem és megnyitottam az alkalmazást';

  @override
  String get unableToOpenWatchApp =>
      'Nyisd meg a Watch alkalmazást az iPhone-odon. Keresd meg az Omi-t az Elérhető alkalmazások alatt, és koppints a Telepítés gombra.';

  @override
  String get appleWatchConnectedSuccessfully => 'Apple Watch sikeresen csatlakoztatva!';

  @override
  String get appleWatchNotReachable =>
      'Nem sikerült csatlakozni az Apple Watchodhoz. Nyisd meg az Omi-t az órádon, és próbáld újra.';

  @override
  String errorCheckingConnection(String error) {
    return 'Hiba a kapcsolat ellenőrzésekor: $error';
  }

  @override
  String get muted => 'Némítva';

  @override
  String get processNow => 'Feldolgozás most';

  @override
  String get finishedConversation => 'Beszélgetés befejezve?';

  @override
  String get stopRecordingConfirmation => 'Leállítod a felvételt, és most összefoglalod a beszélgetést?';

  @override
  String get conversationEndsManually => 'A beszélgetés csak manuálisan fejeződik be.';

  @override
  String conversationSummarizedAfterMinutes(int minutes, String suffix) {
    return 'A beszélgetés $minutes perc$suffix csend után összegződik.';
  }

  @override
  String get dontAskAgain => 'Ne kérdezd újra';

  @override
  String get waitingForTranscriptOrPhotos => 'Várakozás átiratra vagy fotókra…';

  @override
  String get noSummaryYet => 'Még nincs összefoglaló';

  @override
  String hints(String text) {
    return 'Tippek: $text';
  }

  @override
  String get testConversationPrompt => 'Beszélgetési prompt tesztelése';

  @override
  String get prompt => 'Prompt';

  @override
  String get result => 'Eredmény:';

  @override
  String get compareTranscripts => 'Átiratok összehasonlítása';

  @override
  String get notHelpful => 'Nem hasznos';

  @override
  String get exportTasksWithOneTap => 'Feladatok exportálása egy érintéssel!';

  @override
  String get inProgress => 'Folyamatban';

  @override
  String get photos => 'Fényképek';

  @override
  String get rawData => 'Nyers adatok';

  @override
  String get content => 'Tartalom';

  @override
  String get noSummary => 'Nincs összefoglaló';

  @override
  String get updateOmiFirmware => 'Omi firmware frissítése';

  @override
  String get anErrorOccurredTryAgain => 'Hiba történt. Kérjük, próbálja újra.';

  @override
  String get welcomeBackSimple => 'Üdv újra';

  @override
  String get addVocabularyDescription =>
      'Adjon hozzá szavakat, amelyeket az Omi-nak fel kell ismernie az átírás során.';

  @override
  String get enterWordsCommaSeparated => 'Adja meg a szavakat (vesszővel elválasztva)';

  @override
  String get whenToReceiveDailySummary => 'Mikor kapja meg a napi összefoglalót';

  @override
  String get checkingNextSevenDays => 'A következő 7 nap ellenőrzése';

  @override
  String failedToDeleteError(String error) {
    return 'A törlés sikertelen: $error';
  }

  @override
  String get developerApiKeys => 'Fejlesztői API kulcsok';

  @override
  String get noApiKeysCreateOne => 'Nincsenek API kulcsok. Hozzon létre egyet a kezdéshez.';

  @override
  String get commandRequired => '⌘ szükséges';

  @override
  String get spaceKey => 'Szóköz';

  @override
  String loadMoreRemaining(String count) {
    return 'Továbbiak betöltése ($count maradt)';
  }

  @override
  String wrappedTopPercentUser(String percentile) {
    return 'Top $percentile% felhasználó';
  }

  @override
  String get wrappedMinutes => 'perc';

  @override
  String get wrappedConversations => 'beszélgetés';

  @override
  String get wrappedDaysActive => 'aktív nap';

  @override
  String get wrappedYouTalkedAbout => 'Erről beszéltél';

  @override
  String get wrappedActionItems => 'Feladatok';

  @override
  String get wrappedTasksCreated => 'létrehozott feladat';

  @override
  String get wrappedCompleted => 'befejezett';

  @override
  String wrappedCompletionRate(String rate) {
    return '$rate% teljesítési arány';
  }

  @override
  String get wrappedYourTopDays => 'Legjobb napjaid';

  @override
  String get wrappedBestMoments => 'Legjobb pillanatok';

  @override
  String get wrappedMyBuddies => 'Barátaim';

  @override
  String get wrappedCouldntStopTalkingAbout => 'Nem tudtam abbahagyni a beszélést';

  @override
  String get wrappedShow => 'SOROZAT';

  @override
  String get wrappedMovie => 'FILM';

  @override
  String get wrappedBook => 'KÖNYV';

  @override
  String get wrappedCelebrity => 'HÍRESSÉG';

  @override
  String get wrappedFood => 'ÉTEL';

  @override
  String get wrappedMovieRecs => 'Filmajánlók barátoknak';

  @override
  String get wrappedBiggest => 'Legnagyobb';

  @override
  String get wrappedStruggle => 'Kihívás';

  @override
  String get wrappedButYouPushedThrough => 'De sikerült 💪';

  @override
  String get wrappedWin => 'Győzelem';

  @override
  String get wrappedYouDidIt => 'Sikerült! 🎉';

  @override
  String get wrappedTopPhrases => 'Top 5 mondat';

  @override
  String get wrappedMins => 'perc';

  @override
  String get wrappedConvos => 'beszélgetés';

  @override
  String get wrappedDays => 'nap';

  @override
  String get wrappedMyBuddiesLabel => 'BARÁTAIM';

  @override
  String get wrappedObsessionsLabel => 'MEGSZÁLLOTTSÁGAIM';

  @override
  String get wrappedStruggleLabel => 'KIHÍVÁS';

  @override
  String get wrappedWinLabel => 'GYŐZELEM';

  @override
  String get wrappedTopPhrasesLabel => 'TOP MONDATOK';

  @override
  String get wrappedLetsHitRewind => 'Tekerjük vissza a';

  @override
  String get wrappedGenerateMyWrapped => 'Wrapped generálása';

  @override
  String get wrappedProcessingDefault => 'Feldolgozás…';

  @override
  String get wrappedCreatingYourStory => 'A 2025-ös\ntörténeted készül…';

  @override
  String get wrappedSomethingWentWrong => 'Valami\nhiba történt';

  @override
  String get wrappedAnErrorOccurred => 'Hiba történt';

  @override
  String get wrappedTryAgain => 'Próbáld újra';

  @override
  String get wrappedNoDataAvailable => 'Nincs elérhető adat';

  @override
  String get wrappedOmiLifeRecap => 'Omi élet összefoglaló';

  @override
  String get wrappedSwipeUpToBegin => 'Húzd felfelé a kezdéshez';

  @override
  String get wrappedShareText => '2025-öm, az Omi által megőrizve ✨ omi.me/wrapped';

  @override
  String get wrappedFailedToShare => 'Megosztás sikertelen. Kérjük, próbáld újra.';

  @override
  String get wrappedFailedToStartGeneration => 'A generálás indítása sikertelen. Kérjük, próbáld újra.';

  @override
  String get wrappedStarting => 'Indítás…';

  @override
  String get wrappedShare => 'Megosztás';

  @override
  String get wrappedShareYourWrapped => 'Oszd meg a Wrapped-ed';

  @override
  String get wrappedMy2025 => '2025-öm';

  @override
  String get wrappedRememberedByOmi => 'az Omi által megőrizve';

  @override
  String get wrappedMostFunDay => 'Legszórakoztatóbb';

  @override
  String get wrappedMostProductiveDay => 'Legproduktívabb';

  @override
  String get wrappedMostIntenseDay => 'Legintenzívebb';

  @override
  String get wrappedFunniestMoment => 'Legviccesebb';

  @override
  String get wrappedMostCringeMoment => 'Legkínosabb';

  @override
  String get wrappedMinutesLabel => 'perc';

  @override
  String get wrappedConversationsLabel => 'beszélgetés';

  @override
  String get wrappedDaysActiveLabel => 'aktív nap';

  @override
  String get wrappedTasksGenerated => 'létrehozott feladat';

  @override
  String get wrappedTasksCompleted => 'befejezett feladat';

  @override
  String get wrappedTopFivePhrases => 'Top 5 kifejezés';

  @override
  String get wrappedAGreatDay => 'Egy nagyszerű nap';

  @override
  String get wrappedGettingItDone => 'Megcsinálni';

  @override
  String get wrappedAChallenge => 'Egy kihívás';

  @override
  String get wrappedAHilariousMoment => 'Egy vicces pillanat';

  @override
  String get wrappedThatAwkwardMoment => 'Az a kínos pillanat';

  @override
  String get wrappedYouHadFunnyMoments => 'Idén vicces pillanataid voltak!';

  @override
  String get wrappedWeveAllBeenThere => 'Mindannyian voltunk már ott!';

  @override
  String get wrappedFriend => 'Barát';

  @override
  String get wrappedYourBuddy => 'A haverod!';

  @override
  String get wrappedNotMentioned => 'Nem említve';

  @override
  String get wrappedTheHardPart => 'A nehéz rész';

  @override
  String get wrappedPersonalGrowth => 'Személyes fejlődés';

  @override
  String get wrappedFunDay => 'Szórakoztató';

  @override
  String get wrappedProductiveDay => 'Produktív';

  @override
  String get wrappedIntenseDay => 'Intenzív';

  @override
  String get wrappedFunnyMomentTitle => 'Vicces pillanat';

  @override
  String get wrappedCringeMomentTitle => 'Kínos pillanat';

  @override
  String get wrappedYouTalkedAboutBadge => 'Erről beszéltél';

  @override
  String get wrappedCompletedLabel => 'Befejezve';

  @override
  String get wrappedMyBuddiesCard => 'Barátaim';

  @override
  String get wrappedBuddiesLabel => 'BARÁTOK';

  @override
  String get wrappedObsessionsLabelUpper => 'MEGSZÁLLOTTSÁGOK';

  @override
  String get wrappedStruggleLabelUpper => 'KÜZDELEM';

  @override
  String get wrappedWinLabelUpper => 'GYŐZELEM';

  @override
  String get wrappedTopPhrasesLabelUpper => 'TOP KIFEJEZÉSEK';

  @override
  String get wrappedYourHeader => 'A te';

  @override
  String get wrappedTopDaysHeader => 'Legjobb napjaid';

  @override
  String get wrappedYourTopDaysBadge => 'A legjobb napjaid';

  @override
  String get wrappedBestHeader => 'Legjobb';

  @override
  String get wrappedMomentsHeader => 'Pillanatok';

  @override
  String get wrappedBestMomentsBadge => 'Legjobb pillanatok';

  @override
  String get wrappedBiggestHeader => 'Legnagyobb';

  @override
  String get wrappedStruggleHeader => 'Küzdelem';

  @override
  String get wrappedWinHeader => 'Győzelem';

  @override
  String get wrappedButYouPushedThroughEmoji => 'De sikerült 💪';

  @override
  String get wrappedYouDidItEmoji => 'Megcsináltad! 🎉';

  @override
  String get wrappedHours => 'óra';

  @override
  String get wrappedActions => 'művelet';

  @override
  String get multipleSpeakersDetected => 'Több beszélő észlelve';

  @override
  String get multipleSpeakersDescription =>
      'Úgy tűnik, hogy több beszélő van a felvételen. Győződjön meg róla, hogy csendes helyen van, és próbálja újra.';

  @override
  String get invalidRecordingDetected => 'Érvénytelen felvétel észlelve';

  @override
  String get notEnoughSpeechDescription => 'Nem észleltünk elég beszédet. Kérjük, beszéljen többet és próbálja újra.';

  @override
  String get speechDurationDescription =>
      'Győződjön meg róla, hogy legalább 5 másodpercig és legfeljebb 90 másodpercig beszél.';

  @override
  String get connectionLostDescription =>
      'A kapcsolat megszakadt. Kérjük, ellenőrizze az internetkapcsolatát és próbálja újra.';

  @override
  String get howToTakeGoodSample => 'Hogyan készítsünk jó mintát?';

  @override
  String get goodSampleInstructions =>
      '1. Győződjön meg róla, hogy csendes helyen van.\n2. Beszéljen tisztán és természetesen.\n3. Győződjön meg róla, hogy készüléke természetes helyzetben van a nyakán.\n\nHa elkészült, mindig javíthatja vagy újra elkészítheti.';

  @override
  String get noDeviceConnectedUseMic => 'Nincs csatlakoztatott eszköz. A telefon mikrofonját használjuk.';

  @override
  String get doItAgain => 'Csináld újra';

  @override
  String get listenToSpeechProfile => 'Hallgasd meg a hangprofilomat ➡️';

  @override
  String get recognizingOthers => 'Mások felismerése 👀';

  @override
  String get keepGoingGreat => 'Csak így tovább, remekül megy';

  @override
  String get somethingWentWrongTryAgain => 'Valami hiba történt! Kérjük, próbálja újra később.';

  @override
  String get uploadingVoiceProfile => 'Hangprofil feltöltése….';

  @override
  String get memorizingYourVoice => 'Hangja megjegyzése…';

  @override
  String get personalizingExperience => 'Élményének személyre szabása…';

  @override
  String get keepSpeakingUntil100 => 'Beszéljen tovább, amíg el nem éri a 100%-ot.';

  @override
  String get greatJobAlmostThere => 'Remek munka, már majdnem kész';

  @override
  String get soCloseJustLittleMore => 'Olyan közel, már csak egy kicsit';

  @override
  String get notificationFrequency => 'Értesítések gyakorisága';

  @override
  String get controlNotificationFrequency => 'Szabályozza, milyen gyakran küld Önnek proaktív értesítéseket az Omi.';

  @override
  String get yourScore => 'Az Ön pontszáma';

  @override
  String get dailyScoreBreakdown => 'Napi pontszám részletei';

  @override
  String get todaysScore => 'Mai pontszám';

  @override
  String get tasksCompleted => 'Befejezett feladatok';

  @override
  String get completionRate => 'Befejezési arány';

  @override
  String get howItWorks => 'Hogyan működik';

  @override
  String get dailyScoreExplanation =>
      'A napi pontszáma a feladatok befejezésén alapul. Fejezze be feladatait a pontszám javításához!';

  @override
  String get notificationFrequencyDescription =>
      'Szabályozd, milyen gyakran küld az Omi proaktív értesítéseket és emlékeztetőket.';

  @override
  String get sliderOff => 'Ki';

  @override
  String get sliderMax => 'Max.';

  @override
  String summaryGeneratedFor(String date) {
    return 'Összefoglaló elkészült: $date';
  }

  @override
  String get failedToGenerateSummary =>
      'Nem sikerült összefoglalót generálni. Győződj meg róla, hogy vannak beszélgetések arra a napra.';

  @override
  String get recap => 'Összefoglaló';

  @override
  String deleteQuoted(String name) {
    return '\"$name\" törlése';
  }

  @override
  String moveConversationsTo(int count) {
    return '$count beszélgetés áthelyezése ide:';
  }

  @override
  String get noFolder => 'Nincs mappa';

  @override
  String get removeFromAllFolders => 'Eltávolítás az összes mappából';

  @override
  String get searchAppsPlaceholder => 'Keresés 1500+ alkalmazásban';

  @override
  String get filters => 'Szűrők';

  @override
  String get frequencyOff => 'Ki';

  @override
  String get frequencyMinimal => 'Minimális';

  @override
  String get frequencyLow => 'Alacsony';

  @override
  String get frequencyBalanced => 'Kiegyensúlyozott';

  @override
  String get frequencyHigh => 'Magas';

  @override
  String get frequencyMaximum => 'Maximális';

  @override
  String get frequencyDescOff => 'Nincsenek proaktív értesítések';

  @override
  String get frequencyDescMinimal => 'Csak sürgős dolgok, naponta kb. 1–3';

  @override
  String get frequencyDescLow => 'Csak fontos dolgok, naponta kb. 3–5';

  @override
  String get frequencyDescBalanced => 'Hasznos javaslatok, naponta kb. 5–8';

  @override
  String get frequencyDescHigh => 'Több javaslat, naponta kb. 6–9';

  @override
  String get frequencyDescMaximum => 'Minden hasznos kapcsolat, legfeljebb napi 9';

  @override
  String get clearChatQuestion => 'Csevegés törlése?';

  @override
  String get syncingMessages => 'Üzenetek szinkronizálása a szerverrel…';

  @override
  String get chatAppsTitle => 'Chat alkalmazások';

  @override
  String get selectApp => 'Alkalmazás kiválasztása';

  @override
  String get noChatAppsEnabled =>
      'Nincs engedélyezett chat alkalmazás.\nKoppintson az \"Alkalmazások engedélyezése\" gombra a hozzáadáshoz.';

  @override
  String get disable => 'Letiltás';

  @override
  String get photoLibrary => 'Fotótár';

  @override
  String get chooseFile => 'Fájl kiválasztása';

  @override
  String get connectAiAssistantsToYourData => 'AI asszisztensek csatlakoztatása az adataidhoz';

  @override
  String get oAuth => 'OAuth';

  @override
  String get trackYourGoalsOnHomepage => 'Személyes célok követése a kezdőlapon';

  @override
  String get deleteRecording => 'Felvétel törlése';

  @override
  String get thisCannotBeUndone => 'Ez nem vonható vissza.';

  @override
  String get sdCard => 'SD Card';

  @override
  String get fromSd => 'SD-ről';

  @override
  String get limitless => 'Limitless';

  @override
  String get syncingStatus => 'Szinkronizálás';

  @override
  String get failedStatus => 'Sikertelen';

  @override
  String etaLabel(String time) {
    return 'ETA: $time';
  }

  @override
  String get phone => 'Telefon';

  @override
  String get cancelSync => 'Szinkronizálás megszakítása';

  @override
  String get cancelSyncMessage => 'A már letöltött adatok mentésre kerülnek. Később folytathatod.';

  @override
  String get syncCancelled => 'Szinkronizálás megszakítva';

  @override
  String get deleteProcessedFiles => 'Feldolgozott fájlok törlése';

  @override
  String get processedFilesDeleted => 'Feldolgozott fájlok törölve';

  @override
  String get deviceNotResponding => 'Az eszköz nem válaszol. Kérlek, próbáld újra.';

  @override
  String get sdCardProcessing => 'SD Card Processing';

  @override
  String sdCardProcessingMessage(int count) {
    return '$count felvétel feldolgozása. A fájlok törlésre kerülnek az SD kártyáról utána.';
  }

  @override
  String get process => 'Feldolgozás';

  @override
  String get processingFailed => 'Feldolgozás sikertelen';

  @override
  String get downloadingFromSdCard => 'Letöltés az SD kártyáról';

  @override
  String conversationsCreated(int count) {
    return '$count beszélgetés létrehozva';
  }

  @override
  String get internetRequired => 'Internet required';

  @override
  String get processAudio => 'Hang feldolgozása';

  @override
  String get start => 'Indítás';

  @override
  String get noRecordings => 'Nincsenek felvételek';

  @override
  String get audioFromOmiWillAppearHere => 'Az Omi eszközödről származó hanganyag itt fog megjelenni';

  @override
  String get deleteProcessed => 'Feldolgozottak törlése';

  @override
  String get tryDifferentFilter => 'Próbáljon más szűrőt';

  @override
  String get recordings => 'Felvételek';

  @override
  String get enableRemindersAccess =>
      'Kérjük, engedélyezze az Emlékeztetők hozzáférést a Beállításokban az Apple Emlékeztetők használatához';

  @override
  String todayAtTime(String time) {
    return 'Ma $time-kor';
  }

  @override
  String yesterdayAtTime(String time) {
    return 'Tegnap $time-kor';
  }

  @override
  String get lessThanAMinute => 'Kevesebb mint egy perc';

  @override
  String estimatedMinutes(int count) {
    return '~$count perc';
  }

  @override
  String estimatedHours(int count) {
    return '~$count óra';
  }

  @override
  String estimatedTimeRemaining(String time) {
    return 'Becsült: $time hátralévő';
  }

  @override
  String get summarizingConversation => 'Beszélgetés összefoglalása…\nEz néhány másodpercig tarthat';

  @override
  String get resummarizingConversation => 'Beszélgetés újraösszefoglalása…\nEz néhány másodpercig tarthat';

  @override
  String get nothingInterestingRetry => 'Nem találtunk semmi érdekeset,\nszeretnéd újra próbálni?';

  @override
  String get noSummaryForConversation => 'Nincs elérhető összefoglaló\nehhez a beszélgetéshez.';

  @override
  String get unknownLocation => 'Ismeretlen hely';

  @override
  String get couldNotLoadMap => 'A térkép nem tölthető be';

  @override
  String get triggerConversationIntegration => 'Beszélgetés-létrehozási integráció indítása';

  @override
  String get webhookUrlNotSet => 'Webhook URL nincs beállítva';

  @override
  String get setWebhookUrlInSettings => 'Kérjük, állítsd be a webhook URL-t a fejlesztői beállításokban.';

  @override
  String get sendWebUrl => 'Web URL küldése';

  @override
  String get sendTranscript => 'Átirat küldése';

  @override
  String get sendSummary => 'Összefoglaló küldése';

  @override
  String get debugModeDetected => 'Hibakeresési mód észlelve';

  @override
  String get performanceReduced => 'A teljesítmény csökkenhet';

  @override
  String autoClosingInSeconds(int seconds) {
    return 'Automatikus bezárás $seconds másodperc múlva';
  }

  @override
  String get modelRequired => 'Modell szükséges';

  @override
  String get downloadWhisperModel => 'Tölts le egy whisper modellt az eszközön történő átírás használatához';

  @override
  String get deviceNotCompatible => 'Az eszközöd nem kompatibilis az eszközön történő átírással';

  @override
  String get deviceRequirements => 'Készüléke nem felel meg az eszközön történő átírás követelményeinek.';

  @override
  String get willLikelyCrash => 'Az engedélyezés valószínűleg az alkalmazás összeomlását vagy lefagyását okozza.';

  @override
  String get transcriptionSlowerLessAccurate => 'Az átírás jelentősen lassabb és kevésbé pontos lesz.';

  @override
  String get proceedAnyway => 'Folytatás mindenképp';

  @override
  String get olderDeviceDetected => 'Régebbi eszköz észlelve';

  @override
  String get onDeviceSlower => 'Az eszközön történő átírás lassabb lehet ezen a készüléken.';

  @override
  String get batteryUsageHigher => 'Az akkumulátorhasználat magasabb lesz, mint a felhő átírás esetén.';

  @override
  String get considerOmiCloud => 'Fontold meg az Omi Cloud használatát a jobb teljesítmény érdekében.';

  @override
  String get highResourceUsage => 'Magas erőforrás-használat';

  @override
  String get onDeviceIntensive => 'Az eszközön történő átírás nagy számítási kapacitást igényel.';

  @override
  String get batteryDrainIncrease => 'Az akkumulátor-fogyasztás jelentősen megnő.';

  @override
  String get deviceMayWarmUp => 'Az eszköz felmelegedhet hosszabb használat során.';

  @override
  String get speedAccuracyLower => 'A sebesség és pontosság alacsonyabb lehet, mint a felhőmodellekkel.';

  @override
  String get cloudProvider => 'Felhő szolgáltató';

  @override
  String get viewUsage => 'Használat megtekintése';

  @override
  String get localProcessingInfo =>
      'A hang helyben kerül feldolgozásra. Offline működik, több adatvédelmet biztosít, de több akkumulátort fogyaszt.';

  @override
  String get model => 'Modell';

  @override
  String get performanceWarning => 'Teljesítmény figyelmeztetés';

  @override
  String get largeModelWarning =>
      'Ez a modell nagy méretű, és mobileszközökön összeomolhat az alkalmazás, vagy nagyon lassan futhat.\n\nA \"small\" vagy \"base\" ajánlott.';

  @override
  String get usingNativeIosSpeech => 'Natív iOS beszédfelismerés használata';

  @override
  String get noModelDownloadRequired =>
      'Készüléke natív beszédfelismerő motorja lesz használva. Nincs szükség modell letöltésére.';

  @override
  String get modelReady => 'Modell kész';

  @override
  String get redownload => 'Újratöltés';

  @override
  String get doNotCloseApp => 'Kérjük, ne zárd be az alkalmazást.';

  @override
  String get downloading => 'Letöltés…';

  @override
  String get downloadModel => 'Modell letöltése';

  @override
  String estimatedSize(String size) {
    return 'Becsült méret: ~$size MB';
  }

  @override
  String availableSpace(String space) {
    return 'Szabad hely: $space';
  }

  @override
  String get notEnoughSpace => 'Figyelmeztetés: Nincs elég hely!';

  @override
  String get download => 'Letöltés';

  @override
  String downloadError(String error) {
    return 'Letöltési hiba: $error';
  }

  @override
  String get cancelled => 'Megszakítva';

  @override
  String get deviceNotCompatibleTitle => 'Eszköz nem kompatibilis';

  @override
  String get deviceNotMeetRequirements => 'Az eszközöd nem felel meg az eszközön történő átírás követelményeinek.';

  @override
  String get transcriptionSlowerOnDevice => 'Az eszközön történő átírás lassabb lehet ezen az eszközön.';

  @override
  String get computationallyIntensive => 'Az eszközön történő átírás számításigényes.';

  @override
  String get batteryDrainSignificantly => 'Az akkumulátor-lemerülés jelentősen növekedni fog.';

  @override
  String get audioProcessedLocally =>
      'A hang helyileg kerül feldolgozásra. Offline működik, privátabb, de több akkumulátort használ.';

  @override
  String get languageLabel => 'Nyelv';

  @override
  String get modelLabel => 'Modell';

  @override
  String get modelTooLargeWarning =>
      'Ez a modell nagy, és az alkalmazás összeomlását vagy nagyon lassú működését okozhatja mobileszközökön.\n\nA small vagy base ajánlott.';

  @override
  String get nativeEngineNoDownload =>
      'Az eszközöd natív beszédmotorja lesz használva. Nem szükséges modell letöltése.';

  @override
  String modelReadyWithName(String model) {
    return 'Modell kész ($model)';
  }

  @override
  String get reDownload => 'Újra letöltés';

  @override
  String downloadingModelProgress(String model, String received, String total) {
    return '$model letöltése: $received / $total MB';
  }

  @override
  String preparingModel(String model) {
    return '$model előkészítése…';
  }

  @override
  String downloadErrorWithMessage(String error) {
    return 'Letöltési hiba: $error';
  }

  @override
  String estimatedSizeWithValue(String size) {
    return 'Becsült méret: ~$size MB';
  }

  @override
  String availableSpaceWithValue(String space) {
    return 'Elérhető hely: $space';
  }

  @override
  String get omiTranscriptionOptimized =>
      'Az Omi élő átírása valós idejű beszélgetésekhez készült, és jelöli, ki mit mondott.';

  @override
  String get reset => 'Visszaállítás';

  @override
  String get useTemplateFrom => 'Sablon használata innen';

  @override
  String get selectProviderTemplate => 'Szolgáltató sablon kiválasztása…';

  @override
  String get quicklyPopulateResponse => 'Gyors kitöltés ismert szolgáltató válaszformátummal';

  @override
  String get quicklyPopulateRequest => 'Gyors kitöltés ismert szolgáltató kérésformátummal';

  @override
  String get invalidJsonError => 'Érvénytelen JSON';

  @override
  String downloadModelWithName(String model) {
    return 'Modell letöltése ($model)';
  }

  @override
  String modelNameWithFile(String model) {
    return 'Modell: $model';
  }

  @override
  String get device => 'Eszköz';

  @override
  String get chatAssistantsTitle => 'Chat asszisztensek';

  @override
  String get permissionReadConversations => 'Beszélgetések olvasása';

  @override
  String get permissionReadMemories => 'Emlékek olvasása';

  @override
  String get permissionReadTasks => 'Feladatok olvasása';

  @override
  String get permissionCreateConversations => 'Beszélgetések létrehozása';

  @override
  String get permissionCreateMemories => 'Emlékek létrehozása';

  @override
  String get permissionTypeAccess => 'Hozzáférés';

  @override
  String get permissionTypeCreate => 'Létrehozás';

  @override
  String get permissionTypeTrigger => 'Indító';

  @override
  String get permissionDescReadConversations => 'Ez az alkalmazás hozzáférhet a beszélgetéseidhez.';

  @override
  String get permissionDescReadMemories => 'Ez az alkalmazás hozzáférhet az emlékeidhez.';

  @override
  String get permissionDescReadTasks => 'Ez az alkalmazás hozzáférhet a feladataidhoz.';

  @override
  String get permissionDescCreateConversations => 'Ez az alkalmazás új beszélgetéseket hozhat létre.';

  @override
  String get permissionDescCreateMemories => 'Ez az alkalmazás új emlékeket hozhat létre.';

  @override
  String get realtimeListening => 'Valós idejű hallgatás';

  @override
  String get setupCompleted => 'Befejezve';

  @override
  String get pleaseSelectRating => 'Kérlek válassz értékelést';

  @override
  String get writeReviewOptional => 'Írj véleményt (opcionális)';

  @override
  String get setupQuestionsIntro => 'Segíts nekünk fejleszteni az Omit néhány kérdés megválaszolásával.  🫶 💜';

  @override
  String get setupQuestionProfession => '1. Mi a foglalkozásod?';

  @override
  String get setupQuestionUsage => '2. Hol tervezed használni az Omi-t?';

  @override
  String get setupQuestionAge => '3. Hány éves vagy?';

  @override
  String get setupAnswerAllQuestions => 'Még nem válaszoltál minden kérdésre! 🥺';

  @override
  String get setupSkipHelp => 'Kihagyás, nem akarok segíteni :C';

  @override
  String get professionEntrepreneur => 'Vállalkozó';

  @override
  String get professionSoftwareEngineer => 'Szoftverfejlesztő';

  @override
  String get professionProductManager => 'Termékmenedzser';

  @override
  String get professionExecutive => 'Vezető';

  @override
  String get professionSales => 'Értékesítő';

  @override
  String get professionStudent => 'Diák';

  @override
  String get usageAtWork => 'Munkahelyen';

  @override
  String get usageIrlEvents => 'Személyes események';

  @override
  String get usageOnline => 'Online';

  @override
  String get usageSocialSettings => 'Társas helyzetekben';

  @override
  String get usageEverywhere => 'Mindenhol';

  @override
  String get customBackendUrlTitle => 'Egyéni háttérszerver URL';

  @override
  String get backendUrlLabel => 'Háttérszerver URL';

  @override
  String get saveUrlButton => 'URL mentése';

  @override
  String get enterBackendUrlError => 'Kérjük, adja meg a háttérszerver URL-jét';

  @override
  String get urlMustEndWithSlashError => 'Az URL-nek \"/\" karakterrel kell végződnie';

  @override
  String get invalidUrlError => 'Kérjük, adjon meg érvényes URL-t';

  @override
  String get backendUrlSavedSuccess => 'Háttérszerver URL sikeresen mentve!';

  @override
  String get signInTitle => 'Bejelentkezés';

  @override
  String get signInButton => 'Bejelentkezés';

  @override
  String get enterEmailError => 'Kérjük, adja meg e-mail címét';

  @override
  String get invalidEmailError => 'Kérjük, adjon meg érvényes e-mail címet';

  @override
  String get enterPasswordError => 'Kérjük, adja meg jelszavát';

  @override
  String get passwordMinLengthError => 'A jelszónak legalább 8 karakternek kell lennie';

  @override
  String get signInSuccess => 'Sikeres bejelentkezés!';

  @override
  String get alreadyHaveAccountLogin => 'Már van fiókja? Jelentkezzen be';

  @override
  String get emailLabel => 'E-mail';

  @override
  String get passwordLabel => 'Jelszó';

  @override
  String get createAccountTitle => 'Fiók létrehozása';

  @override
  String get nameLabel => 'Név';

  @override
  String get repeatPasswordLabel => 'Jelszó ismétlése';

  @override
  String get signUpButton => 'Regisztráció';

  @override
  String get enterNameError => 'Kérjük, adja meg nevét';

  @override
  String get passwordsDoNotMatch => 'A jelszavak nem egyeznek';

  @override
  String get signUpSuccess => 'Sikeres regisztráció!';

  @override
  String get loadingKnowledgeGraph => 'Tudásgráf betöltése…';

  @override
  String get noKnowledgeGraphYet => 'Még nincs tudásgráf';

  @override
  String get buildingKnowledgeGraphFromMemories => 'Tudásgráf építése az emlékekből…';

  @override
  String get knowledgeGraphWillBuildAutomatically =>
      'A tudásgráfja automatikusan felépül, amikor új emlékeket hoz létre.';

  @override
  String get buildGraphButton => 'Gráf építése';

  @override
  String get checkOutMyMemoryGraph => 'Nézd meg a memória gráfomat!';

  @override
  String get getButton => 'Letöltés';

  @override
  String openingApp(String appName) {
    return '$appName megnyitása…';
  }

  @override
  String get writeSomething => 'Írjon valamit';

  @override
  String get submitReply => 'Válasz küldése';

  @override
  String get editYourReply => 'Válasz szerkesztése';

  @override
  String get replyToReview => 'Válasz az értékelésre';

  @override
  String get rateAndReviewThisApp => 'Értékeld és írd meg véleményed erről az alkalmazásról';

  @override
  String get noChangesInReview => 'Nincs változás az értékelésben a frissítéshez.';

  @override
  String get cantRateWithoutInternet => 'Nem lehet értékelni internetkapcsolat nélkül.';

  @override
  String get appAnalytics => 'Alkalmazás elemzés';

  @override
  String get learnMoreLink => 'tudj meg többet';

  @override
  String get moneyEarned => 'Keresett pénz';

  @override
  String get writeYourReply => 'Írja meg válaszát…';

  @override
  String get replySentSuccessfully => 'Válasz sikeresen elküldve';

  @override
  String failedToSendReply(String error) {
    return 'Nem sikerült elküldeni a választ: $error';
  }

  @override
  String get send => 'Küldés';

  @override
  String starFilter(int count) {
    return '$count csillag';
  }

  @override
  String get noReviewsFound => 'Nem találhatók értékelések';

  @override
  String get editReply => 'Válasz szerkesztése';

  @override
  String get reply => 'Válasz';

  @override
  String starFilterLabel(int count) {
    return '$count csillag';
  }

  @override
  String get sharePublicLink => 'Nyilvános link megosztása';

  @override
  String get connectedKnowledgeData => 'Csatlakoztatott tudásadatok';

  @override
  String get enterName => 'Név megadása';

  @override
  String get goal => 'CÉL';

  @override
  String get tapToTrackThisGoal => 'Érintse meg a cél követéséhez';

  @override
  String get tapToSetAGoal => 'Érintse meg egy cél beállításához';

  @override
  String get processedConversations => 'Feldolgozott beszélgetések';

  @override
  String get updatedConversations => 'Frissített beszélgetések';

  @override
  String get newConversations => 'Új beszélgetések';

  @override
  String get summaryTemplate => 'Összefoglaló sablon';

  @override
  String get suggestedTemplates => 'Javasolt sablonok';

  @override
  String get otherTemplates => 'Egyéb sablonok';

  @override
  String get availableTemplates => 'Elérhető sablonok';

  @override
  String get getCreative => 'Légy kreatív';

  @override
  String get defaultLabel => 'Alapértelmezett';

  @override
  String get lastUsedLabel => 'Utoljára használt';

  @override
  String get setDefaultApp => 'Alapértelmezett alkalmazás beállítása';

  @override
  String setDefaultAppContent(String appName) {
    return 'Beállítja a(z) $appName alkalmazást alapértelmezett összefoglaló alkalmazásként?\n\nEz az alkalmazás automatikusan használva lesz minden jövőbeli beszélgetés összefoglalásához.';
  }

  @override
  String get setDefaultButton => 'Beállítás alapértelmezettként';

  @override
  String setAsDefaultSuccess(String appName) {
    return 'A(z) $appName beállítva alapértelmezett összefoglaló alkalmazásként';
  }

  @override
  String get createCustomTemplate => 'Egyéni sablon létrehozása';

  @override
  String get allTemplates => 'Összes sablon';

  @override
  String failedToInstallApp(String appName) {
    return 'A(z) $appName telepítése sikertelen. Kérjük, próbálja újra.';
  }

  @override
  String errorInstallingApp(String appName, String error) {
    return 'Hiba a(z) $appName telepítésekor: $error';
  }

  @override
  String tagSpeaker(int speakerId) {
    return 'Beszélő címkézése $speakerId';
  }

  @override
  String get personNameAlreadyExists => 'Ez a név már létezik';

  @override
  String get selectYouFromList => 'Válaszd ki magad a listáról';

  @override
  String get enterPersonsName => 'Személy nevének megadása';

  @override
  String get addPerson => 'Személy hozzáadása';

  @override
  String tagOtherSegmentsFromSpeaker(int selected, int total) {
    return 'Más szegmensek címkézése ettől a beszélőtől ($selected/$total)';
  }

  @override
  String get tagOtherSegments => 'Más szegmensek címkézése';

  @override
  String get managePeople => 'Személyek kezelése';

  @override
  String get shareViaSms => 'Megosztás SMS-ben';

  @override
  String get selectContactsToShareSummary => 'Válasszon névjegyeket a beszélgetés összefoglalójának megosztásához';

  @override
  String get searchContactsHint => 'Névjegyek keresése';

  @override
  String contactsSelectedCount(int count) {
    return '$count kiválasztva';
  }

  @override
  String get clearAllSelection => 'Összes törlése';

  @override
  String get selectContactsToShare => 'Válasszon névjegyeket a megosztáshoz';

  @override
  String shareWithContactCount(int count) {
    return 'Megosztás $count névjeggyel';
  }

  @override
  String shareWithContactsCount(int count) {
    return 'Megosztás $count névjeggyel';
  }

  @override
  String get contactsPermissionRequired => 'Névjegyengedély szükséges';

  @override
  String get contactsPermissionRequiredForSms => 'Az SMS-ben való megosztáshoz névjegyengedély szükséges';

  @override
  String get grantContactsPermissionForSms => 'Kérjük, adja meg a névjegyengedélyt az SMS-ben való megosztáshoz';

  @override
  String get noContactsWithPhoneNumbers => 'Nem találhatók telefonszámmal rendelkező névjegyek';

  @override
  String get noContactsMatchSearch => 'Nincs a keresésnek megfelelő névjegy';

  @override
  String get failedToLoadContacts => 'A névjegyek betöltése sikertelen';

  @override
  String get failedToPrepareConversationForSharing =>
      'A beszélgetés előkészítése a megosztáshoz sikertelen. Kérjük, próbálja újra.';

  @override
  String get couldNotOpenSmsApp => 'Az SMS alkalmazás nem nyitható meg. Kérjük, próbálja újra.';

  @override
  String heresWhatWeDiscussed(String link) {
    return 'Íme, amiről épp beszéltünk: $link';
  }

  @override
  String itemCopiedToClipboard(String item) {
    return '$item másolva a vágólapra';
  }

  @override
  String connectingToDeviceName(String deviceName) {
    return 'Csatlakozás a következőhöz: $deviceName';
  }

  @override
  String connectToDeviceName(String deviceName) {
    return 'Csatlakozás a következőhöz: $deviceName';
  }

  @override
  String get recordingDetails => 'Felvétel részletei';

  @override
  String get storageLocationSdCard => 'SD kártya';

  @override
  String get storageLocationLimitlessPendant => 'Limitless Pendant';

  @override
  String get storageLocationPhone => 'Telefon';

  @override
  String get storageLocationPhoneMemory => 'Telefon (memória)';

  @override
  String storedOnDevice(String deviceName) {
    return 'Tárolva: $deviceName';
  }

  @override
  String get transferring => 'Átvitel folyamatban…';

  @override
  String get transferRequired => 'Átvitel szükséges';

  @override
  String get downloadingAudioFromSdCard => 'Hanganyag letöltése az eszközöd SD kártyájáról';

  @override
  String get transferRequiredDescription =>
      'Ez a felvétel az eszközöd SD kártyáján van tárolva. Vidd át a telefonodra a lejátszáshoz vagy megosztáshoz.';

  @override
  String get cancelTransfer => 'Átvitel megszakítása';

  @override
  String get transferToPhone => 'Átvitel telefonra';

  @override
  String get privateAndSecureOnDevice => 'Ezen a telefonon mentve';

  @override
  String get recordingInfo => 'Felvétel információ';

  @override
  String get transferInProgress => 'Átvitel folyamatban…';

  @override
  String get shareRecording => 'Felvétel megosztása';

  @override
  String get deleteRecordingConfirmation => 'Ez nem vonható vissza.';

  @override
  String get recordingIdLabel => 'Felvétel azonosító';

  @override
  String get dateTimeLabel => 'Dátum és idő';

  @override
  String get durationLabel => 'Időtartam';

  @override
  String get audioFormatLabel => 'Hangformátum';

  @override
  String get storageLocationLabel => 'Tárolási hely';

  @override
  String get estimatedSizeLabel => 'Becsült méret';

  @override
  String get deviceModelLabel => 'Eszköz modell';

  @override
  String get deviceIdLabel => 'Eszköz azonosító';

  @override
  String get statusLabel => 'Állapot';

  @override
  String get statusProcessed => 'Feldolgozva';

  @override
  String get statusUnprocessed => 'Feldolgozatlan';

  @override
  String get transferCompleteMessage => 'Átvitel befejezve! Most már lejátszhatod ezt a felvételt.';

  @override
  String transferFailedMessage(String error) {
    return 'Átvitel sikertelen: $error';
  }

  @override
  String get transferCancelled => 'Átvitel megszakítva';

  @override
  String get bluetoothSyncEnabled => 'Bluetooth szinkronizálás engedélyezve';

  @override
  String get bluetooth => 'Bluetooth';

  @override
  String get bleSpeed => '~30 KB/s BLE-n keresztül';

  @override
  String get bluetoothMethodDescription =>
      'Szabványos Bluetooth Low Energy kapcsolatot használ. Lassabb, de nem befolyásolja a WiFi kapcsolatot.';

  @override
  String get selected => 'Kiválasztva';

  @override
  String get selectOption => 'Kiválasztás';

  @override
  String get lowBatteryAlertTitle => 'Alacsony akkumulátor figyelmeztetés';

  @override
  String lowBatteryAlertBody(int level) {
    return 'Az akkumulátorod $level%-on van. Ideje feltölteni! 🔋';
  }

  @override
  String get batteryFullyChargedTitle => 'Az Omi teljesen feltöltődött';

  @override
  String get batteryFullyChargedBody => 'Az Omi eszköz teljesen feltöltődött. Leválaszthatod!';

  @override
  String get deviceDisconnectedNotificationTitle => 'Az Omi eszköz lecsatlakozott';

  @override
  String get deviceDisconnectedNotificationBody => 'Kérjük, csatlakozzon újra az Omi használatának folytatásához.';

  @override
  String get firmwareUpdateAvailable => 'Firmware frissítés elérhető';

  @override
  String firmwareUpdateAvailableDescription(String version) {
    return 'Új firmware frissítés ($version) érhető el az Omi eszközéhez. Szeretné most frissíteni?';
  }

  @override
  String get later => 'Később';

  @override
  String get appDeletedSuccessfully => 'Az alkalmazás sikeresen törölve';

  @override
  String get appDeleteFailed => 'Nem sikerült törölni az alkalmazást. Kérjük, próbáld újra később.';

  @override
  String get appVisibilityChangedSuccessfully =>
      'Az alkalmazás láthatósága sikeresen megváltozott. Néhány percig eltarthat, amíg érvénybe lép.';

  @override
  String get errorActivatingAppIntegration =>
      'Hiba az alkalmazás aktiválásakor. Ha integrációs alkalmazásról van szó, győződj meg róla, hogy a beállítás befejeződött.';

  @override
  String get errorUpdatingAppStatus => 'Hiba történt az alkalmazás állapotának frissítése közben.';

  @override
  String get calculatingETA => 'Számítás…';

  @override
  String aboutMinutesRemaining(int minutes) {
    return 'Hozzávetőleg $minutes perc van hátra';
  }

  @override
  String get aboutAMinuteRemaining => 'Hozzávetőleg egy perc van hátra';

  @override
  String get almostDone => 'Majdnem kész…';

  @override
  String get omiSays => 'Omi says';

  @override
  String get analyzingYourData => 'Adataid elemzése…';

  @override
  String migratingToProtection(String level) {
    return 'Migráció $level védelemre…';
  }

  @override
  String get noDataToMigrateFinalizing => 'Nincs áttelepítendő adat. Befejezés…';

  @override
  String migratingItemsProgress(String itemType, int percentage) {
    return 'Migrating $itemType… $percentage%';
  }

  @override
  String get allObjectsMigratedFinalizing => 'Minden elem migrálva. Befejezés…';

  @override
  String get migrationErrorOccurred => 'Hiba történt az áttelepítés során. Kérlek, próbáld újra.';

  @override
  String get migrationComplete => 'Áttelepítés befejezve!';

  @override
  String dataProtectedWithSettings(String level) {
    return 'Az adataid mostantól védettek az új $level beállításokkal.';
  }

  @override
  String get chatsLowercase => 'csevegések';

  @override
  String get dataLowercase => 'adatok';

  @override
  String get fallNotificationTitle => 'Jaj';

  @override
  String get fallNotificationBody => 'Elesett?';

  @override
  String get importantConversationTitle => 'Fontos beszélgetés';

  @override
  String get importantConversationBody =>
      'Most volt egy fontos beszélgetésed. Érintsd meg az összefoglaló megosztásához.';

  @override
  String get templateName => 'Sablon neve';

  @override
  String get templateNameHint => 'pl. Értekezlet-feladatkinyerő';

  @override
  String get nameMustBeAtLeast3Characters => 'A névnek legalább 3 karakterből kell állnia';

  @override
  String get conversationPromptHint => 'pl. Nyerje ki a feladatokat, döntéseket és fő tanulságokat a beszélgetésből.';

  @override
  String get pleaseEnterAppPrompt => 'Kérjük, adjon meg egy promptot az alkalmazásához';

  @override
  String get promptMustBeAtLeast10Characters => 'A promptnak legalább 10 karakterből kell állnia';

  @override
  String get anyoneCanDiscoverTemplate => 'Bárki felfedezheti a sablonját';

  @override
  String get onlyYouCanUseTemplate => 'Csak Ön használhatja ezt a sablont';

  @override
  String get generatingDescription => 'Leírás generálása…';

  @override
  String get creatingAppIcon => 'Alkalmazás ikon létrehozása…';

  @override
  String get installingApp => 'Alkalmazás telepítése…';

  @override
  String get appCreatedAndInstalled => 'Alkalmazás létrehozva és telepítve!';

  @override
  String get appCreatedSuccessfully => 'Alkalmazás sikeresen létrehozva!';

  @override
  String get failedToCreateApp => 'Nem sikerült létrehozni az alkalmazást. Kérjük, próbálja újra.';

  @override
  String get addAppSelectCoreCapability => 'Válasszon még egy alapvető képességet az alkalmazásához';

  @override
  String get addAppSelectPaymentPlan => 'Válasszon fizetési tervet és adjon meg árat az alkalmazáshoz';

  @override
  String get addAppSelectCapability => 'Válasszon legalább egy képességet az alkalmazásához';

  @override
  String get addAppSelectLogo => 'Válasszon logót az alkalmazásához';

  @override
  String get addAppEnterChatPrompt => 'Adjon meg chat promptot az alkalmazásához';

  @override
  String get addAppEnterConversationPrompt => 'Adjon meg beszélgetés promptot az alkalmazásához';

  @override
  String get addAppSelectTriggerEvent => 'Válasszon kiváltó eseményt az alkalmazásához';

  @override
  String get addAppEnterWebhookUrl => 'Adjon meg webhook URL-t az alkalmazásához';

  @override
  String get addAppSelectCategory => 'Válasszon kategóriát az alkalmazásához';

  @override
  String get addAppFillRequiredFields => 'Töltse ki helyesen az összes kötelező mezőt';

  @override
  String get addAppUpdatedSuccess => 'Alkalmazás sikeresen frissítve 🚀';

  @override
  String get addAppUpdateFailed => 'Frissítés sikertelen. Próbálja később';

  @override
  String get addAppSubmittedSuccess => 'Alkalmazás sikeresen elküldve 🚀';

  @override
  String addAppErrorOpeningFilePicker(String message) {
    return 'Hiba a fájlválasztó megnyitásakor: $message';
  }

  @override
  String addAppErrorSelectingImage(String error) {
    return 'Hiba a kép kiválasztásakor: $error';
  }

  @override
  String get addAppPhotosPermissionDenied => 'Fotó engedély megtagadva. Engedélyezze a fotó hozzáférést';

  @override
  String get addAppErrorSelectingImageRetry => 'Hiba a kép kiválasztásakor. Próbálja újra.';

  @override
  String addAppErrorSelectingThumbnail(String error) {
    return 'Hiba a miniatűr kiválasztásakor: $error';
  }

  @override
  String get addAppErrorSelectingThumbnailRetry => 'Hiba a miniatűr kiválasztásakor. Próbálja újra.';

  @override
  String get addAppCapabilityConflictWithPersona => 'Más képességek nem választhatók a Persona mellett';

  @override
  String get addAppPersonaConflictWithCapabilities => 'A Persona nem választható más képességekkel együtt';

  @override
  String get paymentFailedToFetchCountries => 'Nem sikerült lekérni a támogatott országokat. Próbálja később.';

  @override
  String get paymentFailedToSetDefault => 'Nem sikerült beállítani az alapértelmezett fizetési módot. Próbálja később.';

  @override
  String get paymentFailedToSavePaypal => 'Nem sikerült menteni a PayPal adatokat. Próbálja később.';

  @override
  String get paypalEmailHint => 'nik@example.com';

  @override
  String get paypalMeLinkHint => 'paypal.me/nik';

  @override
  String get paymentMethodStripe => 'Stripe';

  @override
  String get paymentMethodPayPal => 'PayPal';

  @override
  String get paymentStatusActive => 'Aktív';

  @override
  String get paymentStatusConnected => 'Csatlakoztatva';

  @override
  String get paymentStatusNotConnected => 'Nincs csatlakoztatva';

  @override
  String get paymentAppCost => 'Alkalmazás ára';

  @override
  String get paymentEnterValidAmount => 'Adjon meg érvényes összeget';

  @override
  String get paymentEnterAmountGreaterThanZero => 'Adjon meg 0-nál nagyobb összeget';

  @override
  String get paymentPlan => 'Fizetési terv';

  @override
  String get paymentNoneSelected => 'Nincs kiválasztva';

  @override
  String get aiGenPleaseEnterDescription => 'Kérjük, adj meg egy leírást az alkalmazásodhoz';

  @override
  String get aiGenCreatingAppIcon => 'Alkalmazás ikon létrehozása…';

  @override
  String aiGenErrorOccurredWithDetails(String message) {
    return 'Hiba történt: $message';
  }

  @override
  String get aiGenAppCreatedSuccessfully => 'Alkalmazás sikeresen létrehozva!';

  @override
  String get aiGenFailedToCreateApp => 'Nem sikerült létrehozni az alkalmazást';

  @override
  String get aiGenErrorWhileCreatingApp => 'Hiba történt az alkalmazás létrehozása közben';

  @override
  String get aiGenFailedToGenerateApp => 'Nem sikerült generálni az alkalmazást. Kérjük, próbáld újra.';

  @override
  String get aiGenFailedToRegenerateIcon => 'Nem sikerült újragenerálni az ikont';

  @override
  String get aiGenPleaseGenerateAppFirst => 'Kérjük, először generálj egy alkalmazást';

  @override
  String get nextButton => 'Következő';

  @override
  String get connectOmiDevice => 'Omi eszköz csatlakoztatása';

  @override
  String planSwitchingDescriptionWithTitle(String title) {
    return 'You\'re switching your Unlimited Plan to the $title.';
  }

  @override
  String get planUpgradeScheduledMessage =>
      'Frissítés ütemezve! A havi csomagod a számlázási időszak végéig folytatódik, majd automatikusan átvált évesre.';

  @override
  String get couldNotSchedulePlanChange => 'A csomagváltás ütemezése sikertelen. Kérlek, próbáld újra.';

  @override
  String get subscriptionReactivatedDefault =>
      'Az előfizetésed újra aktiválva! Most nincs díj - a jelenlegi időszak végén leszel számlázva.';

  @override
  String get subscriptionSuccessfulCharged => 'Sikeres előfizetés! A számlázás megtörtént az új számlázási időszakra.';

  @override
  String get couldNotProcessSubscription => 'Az előfizetés feldolgozása sikertelen. Kérlek, próbáld újra.';

  @override
  String get couldNotLaunchUpgradePage => 'A frissítési oldal megnyitása sikertelen. Kérlek, próbáld újra.';

  @override
  String get transcriptionJsonPlaceholder => 'Illeszd be a JSON konfigurációdat ide…';

  @override
  String get transcriptionSourceOmi => 'Omi';

  @override
  String get pricePlaceholder => '0.00';

  @override
  String importErrorOpeningFilePicker(String message) {
    return 'Hiba a fájlválasztó megnyitásakor: $message';
  }

  @override
  String importErrorGeneric(String error) {
    return 'Hiba: $error';
  }

  @override
  String get mergeConversationsSuccessTitle => 'Beszélgetések sikeresen összevonva';

  @override
  String mergeConversationsSuccessBody(int count) {
    return '$count beszélgetés sikeresen összevonva';
  }

  @override
  String get actionItemReminderTitle => 'Omi emlékeztető';

  @override
  String deviceDisconnectedTitle(String deviceName) {
    return '$deviceName lecsatlakoztatva';
  }

  @override
  String deviceDisconnectedBody(String deviceName) {
    return 'Kérjük, csatlakozzon újra a $deviceName további használatához.';
  }

  @override
  String get onboardingSignIn => 'Bejelentkezés';

  @override
  String get onboardingYourName => 'A neved';

  @override
  String get onboardingLanguage => 'Nyelv';

  @override
  String get onboardingPermissions => 'Engedélyek';

  @override
  String get onboardingComplete => 'Kész';

  @override
  String get onboardingWelcomeToOmi => 'Üdvözöl az Omi';

  @override
  String get onboardingTellUsAboutYourself => 'Mesélj magadról';

  @override
  String get onboardingYoureAllSet => 'Készen állsz';

  @override
  String get searchTranscriptOrSummary => 'Keresés az átiratban vagy összefoglalóban';

  @override
  String get appNotAvailable => 'Hoppá! Úgy tűnik, a keresett alkalmazás nem érhető el.';

  @override
  String get failedToConnectTodoist => 'Nem sikerült csatlakozni a Todoisthoz';

  @override
  String get failedToConnectAsana => 'Nem sikerült csatlakozni az Asanához';

  @override
  String get failedToConnectGoogleTasks => 'Nem sikerült csatlakozni a Google Taskshoz';

  @override
  String get failedToConnectClickUp => 'Nem sikerült csatlakozni a ClickUphoz';

  @override
  String failedToConnectServiceWithError(String serviceName, String error) {
    return 'Nem sikerült csatlakozni a(z) $serviceName szolgáltatáshoz: $error';
  }

  @override
  String get successfullyConnectedTodoist => 'Sikeresen csatlakozva a Todoisthoz!';

  @override
  String get failedToConnectTodoistRetry => 'Nem sikerült csatlakozni a Todoisthoz. Kérjük, próbálja újra.';

  @override
  String get successfullyConnectedAsana => 'Sikeresen csatlakozva az Asanához!';

  @override
  String get failedToConnectAsanaRetry => 'Nem sikerült csatlakozni az Asanához. Kérjük, próbálja újra.';

  @override
  String get successfullyConnectedGoogleTasks => 'Sikeresen csatlakozva a Google Taskshoz!';

  @override
  String get failedToConnectGoogleTasksRetry => 'Nem sikerült csatlakozni a Google Taskshoz. Kérjük, próbálja újra.';

  @override
  String get successfullyConnectedClickUp => 'Sikeresen csatlakozva a ClickUphoz!';

  @override
  String get failedToConnectClickUpRetry => 'Nem sikerült csatlakozni a ClickUphoz. Kérjük, próbálja újra.';

  @override
  String get successfullyConnectedNotion => 'Sikeresen csatlakozva a Notionhöz!';

  @override
  String get failedToRefreshNotionStatus => 'Nem sikerült frissíteni a Notion kapcsolat állapotát.';

  @override
  String get successfullyConnectedGoogle => 'Sikeresen csatlakozva a Google-höz!';

  @override
  String get failedToRefreshGoogleStatus => 'Nem sikerült frissíteni a Google kapcsolat állapotát.';

  @override
  String get successfullyConnectedWhoop => 'Sikeresen csatlakozva a Whoophoz!';

  @override
  String get failedToRefreshWhoopStatus => 'Nem sikerült frissíteni a Whoop kapcsolat állapotát.';

  @override
  String get successfullyConnectedGitHub => 'Sikeresen csatlakozva a GitHubhoz!';

  @override
  String get failedToRefreshGitHubStatus => 'Nem sikerült frissíteni a GitHub kapcsolat állapotát.';

  @override
  String get authFailedToSignInWithGoogle => 'Nem sikerült bejelentkezni a Google-lel, kérjük próbálja újra.';

  @override
  String get authenticationFailed => 'A hitelesítés sikertelen. Kérjük, próbálja újra.';

  @override
  String get authFailedToSignInWithApple => 'Nem sikerült bejelentkezni az Apple-lel, kérjük próbálja újra.';

  @override
  String get authAppleSignInFailedUseGoogle =>
      'Az Apple-bejelentkezés nem sikerült. Próbáld újra, vagy folytasd a Google-lel.';

  @override
  String get authFailedToRetrieveToken => 'Nem sikerült lekérni a Firebase tokent, kérjük próbálja újra.';

  @override
  String get authUnexpectedErrorFirebase => 'Váratlan hiba a bejelentkezés során, Firebase hiba, kérjük próbálja újra.';

  @override
  String get authUnexpectedError => 'Váratlan hiba a bejelentkezés során, kérjük próbálja újra';

  @override
  String get accountSignInMethods => 'Bejelentkezési módok';

  @override
  String get accountAddSignInMethod => 'Bejelentkezési mód hozzáadása';

  @override
  String get accountAddSignInMethodDetails =>
      'Adj hozzá egy bejelentkezési módot ehhez az Omi-fiókhoz. A csomagod, a felvételeid és az integrációid továbbra is ehhez a fiókhoz tartoznak.';

  @override
  String get accountSignInConflictTitle => 'Ez a bejelentkezési mód egy másik fiókhoz tartozik';

  @override
  String get accountSignInConflictDetails =>
      'Továbbra is ebbe a fiókba vagy bejelentkezve. Minden Omi-fiók megőrzi a saját csomagját, felvételeit és integrációit.';

  @override
  String get accountSignInMethodAdded => 'Bejelentkezési mód hozzáadva';

  @override
  String get authFailedToLinkGoogle => 'Nem sikerült a Google-lel összekapcsolni, kérjük próbálja újra.';

  @override
  String get authFailedToLinkApple => 'Nem sikerült az Apple-lel összekapcsolni, kérjük próbálja újra.';

  @override
  String get onboardingBluetoothRequired => 'Bluetooth-engedély szükséges az eszközhöz való csatlakozáshoz.';

  @override
  String get onboardingBluetoothDeniedSystemPrefs =>
      'Bluetooth-engedély megtagadva. Kérjük, adja meg az engedélyt a Rendszerbeállításokban.';

  @override
  String onboardingBluetoothStatusCheckPrefs(String status) {
    return 'Bluetooth-engedély állapota: $status. Kérjük, ellenőrizze a Rendszerbeállításokat.';
  }

  @override
  String onboardingFailedCheckBluetooth(String error) {
    return 'Bluetooth-engedély ellenőrzése sikertelen: $error';
  }

  @override
  String get onboardingNotificationDeniedSystemPrefs =>
      'Értesítési engedély megtagadva. Kérjük, adja meg az engedélyt a Rendszerbeállításokban.';

  @override
  String get onboardingNotificationDeniedNotifications =>
      'Értesítési engedély megtagadva. Kérjük, adja meg az engedélyt a Rendszerbeállítások > Értesítések menüpontban.';

  @override
  String onboardingNotificationStatusCheckPrefs(String status) {
    return 'Értesítési engedély állapota: $status. Kérjük, ellenőrizze a Rendszerbeállításokat.';
  }

  @override
  String onboardingFailedCheckNotification(String error) {
    return 'Értesítési engedély ellenőrzése sikertelen: $error';
  }

  @override
  String get onboardingLocationGrantInSettings =>
      'Kérjük, adja meg a helymeghatározási engedélyt a Beállítások > Adatvédelem és biztonság > Helyszolgáltatások menüpontban';

  @override
  String get onboardingMicrophoneRequired => 'Mikrofon-engedély szükséges a felvételhez.';

  @override
  String get onboardingMicrophoneDenied =>
      'Mikrofon-engedély megtagadva. Kérjük, adja meg az engedélyt a Rendszerbeállítások > Adatvédelem és biztonság > Mikrofon menüpontban.';

  @override
  String onboardingMicrophoneStatusCheckPrefs(String status) {
    return 'Mikrofon-engedély állapota: $status. Kérjük, ellenőrizze a Rendszerbeállításokat.';
  }

  @override
  String onboardingFailedCheckMicrophone(String error) {
    return 'Mikrofon-engedély ellenőrzése sikertelen: $error';
  }

  @override
  String get onboardingScreenCaptureRequired => 'Képernyőrögzítési engedély szükséges a rendszerhang rögzítéséhez.';

  @override
  String get onboardingScreenCaptureDenied =>
      'Képernyőrögzítési engedély megtagadva. Kérjük, adja meg az engedélyt a Rendszerbeállítások > Adatvédelem és biztonság > Képernyőfelvétel menüpontban.';

  @override
  String onboardingScreenCaptureStatusCheckPrefs(String status) {
    return 'Képernyőrögzítési engedély állapota: $status. Kérjük, ellenőrizze a Rendszerbeállításokat.';
  }

  @override
  String onboardingFailedCheckScreenCapture(String error) {
    return 'Képernyőrögzítési engedély ellenőrzése sikertelen: $error';
  }

  @override
  String get onboardingAccessibilityRequired =>
      'Akadálymentesítési engedély szükséges a böngészőtalálkozók észleléséhez.';

  @override
  String onboardingAccessibilityStatusCheckPrefs(String status) {
    return 'Akadálymentesítési engedély állapota: $status. Kérjük, ellenőrizze a Rendszerbeállításokat.';
  }

  @override
  String onboardingFailedCheckAccessibility(String error) {
    return 'Akadálymentesítési engedély ellenőrzése sikertelen: $error';
  }

  @override
  String get msgCameraNotAvailable => 'A kamerarögzítés nem érhető el ezen a platformon';

  @override
  String get msgCameraPermissionDenied =>
      'Kamera engedély megtagadva. Kérjük, engedélyezze a kamerához való hozzáférést';

  @override
  String msgCameraAccessError(String error) {
    return 'Hiba a kamera elérésekor: $error';
  }

  @override
  String get msgPhotoError => 'Hiba a fénykép készítésekor. Kérjük, próbálja újra.';

  @override
  String get msgMaxImagesLimit => 'Legfeljebb 4 képet választhat ki';

  @override
  String msgFilePickerError(String error) {
    return 'Hiba a fájlválasztó megnyitásakor: $error';
  }

  @override
  String msgSelectImagesError(String error) {
    return 'Hiba a képek kiválasztásakor: $error';
  }

  @override
  String get msgPhotosPermissionDenied =>
      'Fényképek engedély megtagadva. Kérjük, engedélyezze a fényképekhez való hozzáférést a képek kiválasztásához';

  @override
  String get msgSelectImagesGenericError => 'Hiba a képek kiválasztásakor. Kérjük, próbálja újra.';

  @override
  String get msgMaxFilesLimit => 'Legfeljebb 4 fájlt választhat ki';

  @override
  String msgSelectFilesError(String error) {
    return 'Hiba a fájlok kiválasztásakor: $error';
  }

  @override
  String get msgSelectFilesGenericError => 'Hiba a fájlok kiválasztásakor. Kérjük, próbálja újra.';

  @override
  String get msgUploadFileFailed => 'A fájl feltöltése sikertelen, kérjük próbálja újra később';

  @override
  String get msgReadingMemories => 'Emlékeid olvasása…';

  @override
  String get msgLearningMemories => 'Tanulás az emlékeidből…';

  @override
  String get msgUploadAttachedFileFailed => 'A csatolt fájl feltöltése sikertelen.';

  @override
  String captureRecordingError(String error) {
    return 'Hiba történt a felvétel során: $error';
  }

  @override
  String captureRecordingStoppedDisplayIssue(String reason) {
    return 'A felvétel leállt: $reason. Lehet, hogy újra kell csatlakoztatnia a külső kijelzőket vagy újra kell indítania a felvételt.';
  }

  @override
  String get captureMicrophonePermissionRequired => 'Mikrofon engedély szükséges';

  @override
  String get captureMicrophonePermissionInSystemPreferences => 'Adja meg a mikrofon engedélyt a Rendszerbeállításokban';

  @override
  String get captureScreenRecordingPermissionRequired => 'Képernyőfelvétel engedély szükséges';

  @override
  String get captureDisplayDetectionFailed => 'A kijelző észlelése sikertelen. A felvétel leállt.';

  @override
  String get devModeInvalidAudioBytesWebhookUrl => 'Érvénytelen hangbájtok webhook URL';

  @override
  String get devModeInvalidRealtimeTranscriptWebhookUrl => 'Érvénytelen valós idejű átírat webhook URL';

  @override
  String get devModeInvalidConversationCreatedWebhookUrl => 'Érvénytelen létrehozott beszélgetés webhook URL';

  @override
  String get devModeInvalidDaySummaryWebhookUrl => 'Érvénytelen napi összefoglaló webhook URL';

  @override
  String get devModeSettingsSaved => 'Beállítások mentve!';

  @override
  String get voiceFailedToTranscribe => 'Nem sikerült átírni a hangot';

  @override
  String get pdfTranscriptExport => 'Átirat exportálása';

  @override
  String get pdfConversationExport => 'Beszélgetés exportálása';

  @override
  String pdfTitleLabel(String title) {
    return 'Cím: $title';
  }

  @override
  String get conversationNewIndicator => 'Új';

  @override
  String conversationPhotosCount(int count) {
    return '$count fotó';
  }

  @override
  String get mergingStatus => 'Egyesítés…';

  @override
  String timeSecsSingular(int count) {
    return '$count mp';
  }

  @override
  String timeSecsPlural(int count) {
    return '$count mp';
  }

  @override
  String timeMinSingular(int count) {
    return '$count perc';
  }

  @override
  String timeMinsPlural(int count) {
    return '$count perc';
  }

  @override
  String timeMinsAndSecs(int mins, int secs) {
    return '$mins perc $secs mp';
  }

  @override
  String timeHourSingular(int count) {
    return '$count óra';
  }

  @override
  String timeHoursPlural(int count) {
    return '$count óra';
  }

  @override
  String timeHoursAndMins(int hours, int mins) {
    return '$hours óra $mins perc';
  }

  @override
  String timeDaySingular(int count) {
    return '$count nap';
  }

  @override
  String timeDaysPlural(int count) {
    return '$count nap';
  }

  @override
  String timeDaysAndHours(int days, int hours) {
    return '$days nap $hours óra';
  }

  @override
  String timeCompactSecs(int count) {
    return '${count}mp';
  }

  @override
  String timeCompactMins(int count) {
    return '${count}p';
  }

  @override
  String timeCompactMinsAndSecs(int mins, int secs) {
    return '${mins}p ${secs}mp';
  }

  @override
  String timeCompactHours(int count) {
    return '$countó';
  }

  @override
  String timeCompactHoursAndMins(int hours, int mins) {
    return '$hoursó ${mins}p';
  }

  @override
  String get moveToFolder => 'Áthelyezés mappába';

  @override
  String get noFoldersAvailable => 'Nincsenek elérhető mappák';

  @override
  String get newFolder => 'Új mappa';

  @override
  String get color => 'Szín';

  @override
  String get waitingForDevice => 'Várakozás az eszközre…';

  @override
  String get saySomething => 'Mondj valamit…';

  @override
  String get initialisingSystemAudio => 'Rendszerhang inicializálása';

  @override
  String get stopRecording => 'Felvétel leállítása';

  @override
  String get continueRecording => 'Felvétel folytatása';

  @override
  String get initialisingRecorder => 'Felvevő inicializálása';

  @override
  String get pauseRecording => 'Felvétel szüneteltetése';

  @override
  String get resumeRecording => 'Felvétel folytatása';

  @override
  String get noDailyRecapsYet => 'Még nincsenek napi összefoglalók';

  @override
  String get dailyRecapsDescription => 'A napi összefoglalói itt jelennek meg, amint elkészülnek';

  @override
  String largeTimeGapDetected(String gap) {
    return 'Nagy időeltérés észlelve ($gap)';
  }

  @override
  String largeTimeGapsDetected(String gaps) {
    return 'Nagy időeltérések észlelve ($gaps)';
  }

  @override
  String get appleHealthNotAvailable => 'Az Apple Health nem érhető el ezen az eszközön';

  @override
  String get downloadAudio => 'Hang letöltése';

  @override
  String get audioDownloadSuccess => 'Hang sikeresen letöltve';

  @override
  String get audioDownloadFailed => 'Hang letöltése sikertelen';

  @override
  String get downloadingAudio => 'Hang letöltése…';

  @override
  String get shareAudio => 'Hang megosztása';

  @override
  String get preparingAudio => 'Hang előkészítése';

  @override
  String get gettingAudioFiles => 'Hangfájlok lekérése…';

  @override
  String get downloadingAudioProgress => 'Hang letöltése';

  @override
  String get processingAudio => 'Hang feldolgozása';

  @override
  String get combiningAudioFiles => 'Hangfájlok egyesítése…';

  @override
  String get audioReady => 'Hang kész';

  @override
  String get openingShareSheet => 'Megosztási lap megnyitása…';

  @override
  String get audioShareFailed => 'Megosztás sikertelen';

  @override
  String get dailyRecaps => 'Napi Összefoglalók';

  @override
  String get removeFilter => 'Szűrő Eltávolítása';

  @override
  String get categoryConversationAnalysis => 'Beszélgetéselemzés';

  @override
  String get categoryHealth => 'Egészség';

  @override
  String get categoryEducation => 'Oktatás';

  @override
  String get categoryCommunication => 'Kommunikáció';

  @override
  String get categoryEmotionalSupport => 'Érzelmi támogatás';

  @override
  String get categoryProductivity => 'Termelékenység';

  @override
  String get categoryEntertainment => 'Szórakozás';

  @override
  String get categoryFinancial => 'Pénzügyek';

  @override
  String get categoryTravel => 'Utazás';

  @override
  String get categorySafety => 'Biztonság';

  @override
  String get categoryShopping => 'Vásárlás';

  @override
  String get categorySocial => 'Közösségi';

  @override
  String get categoryNews => 'Hírek';

  @override
  String get categoryUtilities => 'Eszközök';

  @override
  String get categoryOther => 'Egyéb';

  @override
  String get capabilityChat => 'Csevegés';

  @override
  String get capabilityConversations => 'Beszélgetések';

  @override
  String get capabilityExternalIntegration => 'Külső integráció';

  @override
  String get capabilityNotification => 'Értesítés';

  @override
  String get triggerAudioBytes => 'Hang bájtok';

  @override
  String get triggerConversationCreation => 'Beszélgetés létrehozása';

  @override
  String get triggerTranscriptProcessed => 'Átirat feldolgozva';

  @override
  String get actionCreateConversations => 'Beszélgetések létrehozása';

  @override
  String get actionCreateMemories => 'Emlékek létrehozása';

  @override
  String get actionReadConversations => 'Beszélgetések olvasása';

  @override
  String get actionReadMemories => 'Emlékek olvasása';

  @override
  String get actionReadTasks => 'Feladatok olvasása';

  @override
  String get scopeUserName => 'Felhasználónév';

  @override
  String get scopeUserFacts => 'Felhasználói adatok';

  @override
  String get scopeUserConversations => 'Felhasználói beszélgetések';

  @override
  String get scopeUserChat => 'Felhasználói chat';

  @override
  String get capabilitySummary => 'Összefoglaló';

  @override
  String get capabilityFeatured => 'Kiemelt';

  @override
  String get capabilityTasks => 'Feladatok';

  @override
  String get capabilityIntegrations => 'Integrációk';

  @override
  String get categoryProductivityLifestyle => 'Termelékenység és életmód';

  @override
  String get categorySocialEntertainment => 'Közösségi és szórakozás';

  @override
  String get categoryProductivityTools => 'Termelékenységi eszközök';

  @override
  String get categoryPersonalWellness => 'Személyes jólét';

  @override
  String get rating => 'Értékelés';

  @override
  String get categories => 'Kategóriák';

  @override
  String get sortBy => 'Rendezés';

  @override
  String get highestRating => 'Legmagasabb értékelés';

  @override
  String get lowestRating => 'Legalacsonyabb értékelés';

  @override
  String get resetFilters => 'Szűrők visszaállítása';

  @override
  String get applyFilters => 'Szűrők alkalmazása';

  @override
  String get mostInstalls => 'Legtöbb telepítés';

  @override
  String get couldNotOpenUrl => 'Az URL nem nyitható meg. Kérjük, próbálja újra.';

  @override
  String get newTask => 'Új feladat';

  @override
  String get viewAll => 'Összes megtekintése';

  @override
  String get expand => 'Kibontás';

  @override
  String get addTask => 'Feladat hozzáadása';

  @override
  String get addMcpServer => 'MCP szerver hozzáadása';

  @override
  String get connectExternalAiTools => 'Külső AI eszközök csatlakoztatása';

  @override
  String get mcpServerUrl => 'MCP Server URL';

  @override
  String mcpServerConnected(int count) {
    return '$count eszköz sikeresen csatlakoztatva';
  }

  @override
  String get mcpSignInNeeded => 'Ehhez a kapcsolathoz újra be kell jelentkezni.';

  @override
  String get mcpConnectionFailed => 'Nem sikerült csatlakozni az MCP szerverhez';

  @override
  String get authorizingMcpServer => 'Engedélyezés…';

  @override
  String get whereDidYouHearAboutOmi => 'Hogyan találtál ránk?';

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
  String get friendWordOfMouth => 'Barát';

  @override
  String get otherSource => 'Egyéb';

  @override
  String get pleaseSpecify => 'Kérjük, pontosítsd';

  @override
  String get event => 'Esemény';

  @override
  String get coworker => 'Munkatárs';

  @override
  String get linkedIn => 'LinkedIn';

  @override
  String get appStore => 'App Store';

  @override
  String get googleSearch => 'Google Search';

  @override
  String get audioPlaybackUnavailable => 'A hangfájl nem érhető el lejátszásra';

  @override
  String get audioPlaybackFailed => 'Nem sikerült lejátszani a hangot. A fájl sérült vagy hiányzik.';

  @override
  String get connectionGuide => 'Csatlakozási útmutató';

  @override
  String get iveDoneThis => 'Megcsináltam';

  @override
  String get pairNewDevice => 'Új eszköz párosítása';

  @override
  String get dontSeeYourDevice => 'Nem látja az eszközét?';

  @override
  String get reportAnIssue => 'Probléma jelentése';

  @override
  String get pairingTitleOmi => 'Kapcsolja be az Omi-t';

  @override
  String get pairingDescOmi =>
      'Tartsd nyomva a gombot, amíg az Omi rezegni nem kezd. A piros fény azt jelenti, hogy be van kapcsolva és párosításra kész.';

  @override
  String get pairingTitleOmiDevkit => 'Állítsa Omi DevKit-et párosítási módba';

  @override
  String get pairingDescOmiDevkit =>
      'Nyomja meg a gombot egyszer a bekapcsoláshoz. A LED lilán villog párosítási módban.';

  @override
  String get pairingTitleOmiGlass => 'Kapcsolja be az Omi Glass-t';

  @override
  String get pairingDescOmiGlass => 'Tartsa nyomva az oldalgombot 3 másodpercig a bekapcsoláshoz.';

  @override
  String get pairingTitlePlaudNote => 'Állítsa Plaud Note-ot párosítási módba';

  @override
  String get pairingDescPlaudNote =>
      'Tartsa nyomva az oldalgombot 2 másodpercig. A piros LED villogni kezd, amikor párosításra kész.';

  @override
  String get pairingTitleBee => 'Állítsa Bee-t párosítási módba';

  @override
  String get pairingDescBee => 'Nyomja meg a gombot 5-ször egymás után. A fény kéken és zölden villogni kezd.';

  @override
  String get pairingTitleLimitless => 'Állítsa Limitless-t párosítási módba';

  @override
  String get pairingDescLimitless =>
      'Amikor bármilyen fény látható, nyomja meg egyszer, majd tartsa nyomva, amíg az eszköz rózsaszín fényt nem mutat, majd engedje el.';

  @override
  String get pairingTitleFriendPendant => 'Állítsa Friend Pendant-et párosítási módba';

  @override
  String get pairingDescFriendPendant =>
      'Nyomja meg a gombot a medálon a bekapcsoláshoz. Automatikusan párosítási módba lép.';

  @override
  String get pairingTitleFieldy => 'Állítsa Fieldy-t párosítási módba';

  @override
  String get pairingDescFieldy => 'Tartsa nyomva az eszközt, amíg a fény meg nem jelenik a bekapcsoláshoz.';

  @override
  String get pairingTitleAppleWatch => 'Apple Watch csatlakoztatása';

  @override
  String get pairingDescAppleWatch =>
      'Telepítse és nyissa meg az Omi alkalmazást Apple Watch-ján, majd koppintson a Csatlakozás gombra az alkalmazásban.';

  @override
  String get pairingTitleNeoOne => 'Állítsa Neo One-t párosítási módba';

  @override
  String get pairingDescNeoOne =>
      'Tartsa nyomva a bekapcsoló gombot, amíg a LED villogni nem kezd. Az eszköz felfedezhető lesz.';

  @override
  String get downloadingFromDevice => 'Letöltés az eszközről';

  @override
  String get reconnectingToInternet => 'Újracsatlakozás az internethez…';

  @override
  String uploadingToCloud(int current, int total) {
    return '$current/$total feltöltése';
  }

  @override
  String get processingOnServer => 'Feldolgozás a szerveren…';

  @override
  String processingOnServerProgress(int current, int total) {
    return 'Feldolgozás… $current/$total szegmens';
  }

  @override
  String get processedStatus => 'Feldolgozva';

  @override
  String get corruptedStatus => 'Sérült';

  @override
  String nPending(int count) {
    return '$count függőben';
  }

  @override
  String nProcessed(int count) {
    return '$count feldolgozva';
  }

  @override
  String get synced => 'Szinkronizálva';

  @override
  String get noPendingRecordings => 'Nincsenek függőben lévő felvételek';

  @override
  String get noProcessedRecordings => 'Még nincsenek feldolgozott felvételek';

  @override
  String get pending => 'Függőben';

  @override
  String whatsNewInVersion(String version) {
    return 'Újdonságok a $version verzióban';
  }

  @override
  String get addToYourTaskList => 'Hozzáadás a feladatlistádhoz?';

  @override
  String get failedToCreateShareLink => 'Nem sikerült megosztási linket létrehozni';

  @override
  String get deleteGoal => 'Cél törlése';

  @override
  String get deviceUpToDate => 'Az eszköze naprakész';

  @override
  String get wifiConfiguration => 'WiFi konfiguráció';

  @override
  String get wifiConfigurationSubtitle => 'Adja meg WiFi hitelesítő adatait, hogy az eszköz letölthesse a firmware-t.';

  @override
  String get networkNameSsid => 'Hálózat neve (SSID)';

  @override
  String get enterWifiNetworkName => 'Adja meg a WiFi hálózat nevét';

  @override
  String get enterWifiPassword => 'Adja meg a WiFi jelszót';

  @override
  String get appIconLabel => 'App Icon';

  @override
  String get onboardingWhatIKnowAboutYouTitle => 'Ezt tudom rólad';

  @override
  String get onboardingWhatIKnowAboutYouDescription => 'Ez a térkép frissül, ahogy az Omi tanul a beszélgetéseidből.';

  @override
  String get apiEnvironment => 'API környezet';

  @override
  String get production => 'Éles';

  @override
  String get staging => 'Tesztkörnyezet';

  @override
  String get switchRequiresRestart => 'A váltás az alkalmazás újraindítását igényli';

  @override
  String get switchApiConfirmTitle => 'API környezet váltása';

  @override
  String switchApiConfirmBody(String environment) {
    return 'Váltás erre: $environment? A módosítások érvényesítéséhez be kell zárnod és újra kell nyitnod az alkalmazást.';
  }

  @override
  String get switchAndRestart => 'Váltás';

  @override
  String get stagingDisclaimer =>
      'A tesztkörnyezet instabil lehet, teljesítménye változó, és az adatok elveszhetnek. Csak tesztelésre.';

  @override
  String get apiEnvSavedRestartRequired => 'Mentve. Zárd be és nyisd újra az alkalmazást a módosítások alkalmazásához.';

  @override
  String get shared => 'Megosztott';

  @override
  String get onlyYouCanSeeConversation => 'Csak Ön láthatja ezt a beszélgetést';

  @override
  String get anyoneWithLinkCanView => 'Bárki megtekintheti, akinek megvan a link';

  @override
  String get tasksCleanTodayTitle => 'Törlöd a mai feladatokat?';

  @override
  String get tasksCleanTodayMessage => 'Ez csak a határidőket távolítja el';

  @override
  String get tasksOverdue => 'Lejárt';

  @override
  String get phoneCallsWithOmi => 'Hivasok az Omival';

  @override
  String get phoneCallsSubtitle => 'Hivjon valos ideju atirassal';

  @override
  String get phoneSetupStep1Title => 'Ellenorizze telefonszamat';

  @override
  String get phoneSetupStep1Subtitle => 'Felhivjuk a megerositeshez';

  @override
  String get phoneSetupStep2Title => 'Adjon meg egy ellenorzo kodot';

  @override
  String get phoneSetupStep2Subtitle => 'Egy rovid kod, amit a hivas soran ad meg';

  @override
  String get phoneSetupStep3Title => 'Kezdjen el hivni nevjegyeit';

  @override
  String get phoneSetupStep3Subtitle => 'Beepitett elo atirassal';

  @override
  String get phoneGetStarted => 'Kezdes';

  @override
  String get callRecordingConsentDisclaimer => 'A hivasrogzites hozzajarulast igenyelhet az On joghatosagaban';

  @override
  String get enterYourNumber => 'Adja meg a szamat';

  @override
  String get phoneNumberCallerIdHint => 'Ellenorzes utan ez lesz a hivo azonositoja';

  @override
  String get phoneNumberHint => 'Telefonszam';

  @override
  String get failedToStartVerification => 'Nem sikerult elindatani az ellenorzest';

  @override
  String get phoneContinue => 'Folytatas';

  @override
  String get verifyYourNumber => 'Ellenorizze a szamat';

  @override
  String get answerTheCallFrom => 'Fogadja a hivast innen';

  @override
  String get onTheCallEnterThisCode => 'A hivas soran adja meg ezt a kodot';

  @override
  String get followTheVoiceInstructions => 'Kovesse a hangutasitasokat';

  @override
  String get statusCalling => 'Hivas…';

  @override
  String get statusCallInProgress => 'Hivas folyamatban';

  @override
  String get statusVerifiedLabel => 'Ellenorizve';

  @override
  String get statusCallMissed => 'Nem fogadott hivas';

  @override
  String get statusTimedOut => 'Idotullepes';

  @override
  String get phoneTryAgain => 'Ujraproba';

  @override
  String get phonePageTitle => 'Telefon';

  @override
  String get phoneContactsTab => 'Nevjegyek';

  @override
  String get phoneKeypadTab => 'Billentyuzet';

  @override
  String get grantContactsAccess => 'Adjon hozzaferest a nevjegyeihez';

  @override
  String get phoneAllow => 'Engedelyezes';

  @override
  String get phoneSearchHint => 'Kereses';

  @override
  String get phoneNoContactsFound => 'Nem talalhato nevjegy';

  @override
  String get phoneEnterNumber => 'Szam megadasa';

  @override
  String get failedToStartCall => 'Nem sikerult elindatani a hivast';

  @override
  String get callStateConnecting => 'Csatlakozas…';

  @override
  String get callStateRinging => 'Csenges…';

  @override
  String get callStateEnded => 'Hivas befejezve';

  @override
  String get callStateFailed => 'Hivas sikertelen';

  @override
  String get transcriptPlaceholder => 'Az atiras itt jelenik meg…';

  @override
  String get phoneUnmute => 'Nemitas feloldasa';

  @override
  String get phoneMute => 'Nemitas';

  @override
  String get phoneSpeaker => 'Hangszoro';

  @override
  String get phoneEndCall => 'Befejezes';

  @override
  String get phoneCallSettingsTitle => 'Hivasbeallitasok';

  @override
  String get showPhoneCallButtonTitle => 'Telefonhívás gomb megjelenítése';

  @override
  String get showPhoneCallButtonDesc => 'Telefonhívás gomb megjelenítése a főképernyőn';

  @override
  String get yourVerifiedNumbers => 'Ellenorzott szamai';

  @override
  String get verifiedNumbersDescription => 'Amikor hivja valakit, ezt a szamot latjak';

  @override
  String get noVerifiedNumbers => 'Nincsenek ellenorzott szamok';

  @override
  String deletePhoneNumberConfirm(String phoneNumber) {
    return '$phoneNumber torlese?';
  }

  @override
  String get deletePhoneNumberWarning => 'Ujra ellenoriznie kell a hivasokhoz';

  @override
  String get phoneDeleteButton => 'Torles';

  @override
  String verifiedMinutesAgo(int minutes) {
    return '$minutes perce ellenorizve';
  }

  @override
  String verifiedHoursAgo(int hours) {
    return '$hours oraja ellenorizve';
  }

  @override
  String verifiedDaysAgo(int days) {
    return '$days napja ellenorizve';
  }

  @override
  String verifiedOnDate(String date) {
    return 'Ellenorizve: $date';
  }

  @override
  String get verifiedFallback => 'Ellenorizve';

  @override
  String get callAlreadyInProgress => 'Egy hivas mar folyamatban van';

  @override
  String get failedToGetCallToken => 'Nem sikerult megszerezni a tokent. Eloszor ellenorizze a szamat.';

  @override
  String get failedToInitializeCallService => 'Nem sikerult inicializalni a hivasszolgaltatast';

  @override
  String get speakerLabelYou => 'On';

  @override
  String get speakerLabelUnknown => 'Ismeretlen';

  @override
  String get showDailyScoreOnHomepage => 'Napi pontszám megjelenítése a főoldalon';

  @override
  String get showTasksOnHomepage => 'Feladatok megjelenítése a főoldalon';

  @override
  String get phoneCallsUnlimitedOnly => 'Telefonhívások az Omi-n keresztül';

  @override
  String get phoneCallsUpsellSubtitle =>
      'Hívjon az Omi-n keresztül, és kapjon valós idejű átírást, automatikus összefoglalókat és még többet.';

  @override
  String get phoneCallsUpsellFeature1 => 'Minden hívás valós idejű átírása';

  @override
  String get phoneCallsUpsellFeature2 => 'Automatikus hívás-összefoglalók és feladatok';

  @override
  String get phoneCallsUpsellFeature3 => 'A címzettek a valódi számodat látják, nem egy véletlent';

  @override
  String get phoneCallsUpgradeButton => 'Váltás Korlátlanra';

  @override
  String get phoneCallsMaybeLater => 'Talán később';

  @override
  String get deleteSynced => 'Szinkronizáltak törlése';

  @override
  String get deletePending => 'Függőben lévők törlése';

  @override
  String get deleteAll => 'Összes törlése';

  @override
  String nFiles(int count) {
    return '$count felvétel';
  }

  @override
  String get manageStorage => 'Tárhely kezelése';

  @override
  String get phoneKeypad => 'Billentyűzet';

  @override
  String get phoneHideKeypad => 'Billentyűzet elrejtése';

  @override
  String get fairUsePolicy => 'Méltányos használat';

  @override
  String get fairUseLoadError => 'Nem sikerült betölteni a méltányos használat állapotát. Kérjük, próbálja újra.';

  @override
  String get fairUseStatusNormal => 'Használata a normális határokon belül van.';

  @override
  String get fairUseStageNormal => 'Normál';

  @override
  String get fairUseStageWarning => 'Figyelmeztetés';

  @override
  String get fairUseStageThrottle => 'Korlátozott';

  @override
  String get fairUseStageRestrict => 'Letiltva';

  @override
  String get fairUseSpeechUsage => 'Beszédhasználat';

  @override
  String get fairUseToday => 'Ma';

  @override
  String get fairUse3Day => '3 napos gördülő';

  @override
  String get fairUseWeekly => 'Heti gördülő';

  @override
  String get fairUseAboutTitle => 'A méltányos használatról';

  @override
  String get fairUseAboutBody =>
      'Az Omi személyes beszélgetésekhez, megbeszélésekhez és élő interakciókhoz készült. A használat mérése a beszélgetésben eltöltött idő alapján történik, nem a kapcsolódási idő alapján. Ha a használatod messze meghaladja a szokásos személyes használatot, előbb figyelmeztetést kapsz. A folyamatos, intenzív használat lassíthatja vagy korlátozhatja az átírást.';

  @override
  String fairUseCaseRefCopied(String caseRef) {
    return '$caseRef másolva';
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
  String get transcriptionPaused => 'Felvétel, újrakapcsolódás';

  @override
  String get transcriptionPausedReconnecting => 'A felvétel folytatódik — újrakapcsolódás az átíráshoz…';

  @override
  String fairUseBannerStatus(String status) {
    return 'Méltányos használat: $status';
  }

  @override
  String get improveConnectionTitle => 'Kapcsolat javítása';

  @override
  String get improveConnectionContent =>
      'Javítottuk, hogyan marad az Omi csatlakozva az eszközödhöz. Az aktiváláshoz menj az Eszközinfo oldalra, koppints az \"Eszköz leválasztása\" gombra, majd párosítsd újra az eszközödet.';

  @override
  String get improveConnectionAction => 'Értem';

  @override
  String clockSkewWarning(int minutes) {
    return 'Az eszköz órája ~$minutes perccel eltér. Ellenőrizze a dátum- és időbeállításokat.';
  }

  @override
  String get omisStorage => 'Omi tárhelye';

  @override
  String get phoneStorage => 'Telefon tárhelye';

  @override
  String get cloudStorage => 'Felhő tárhely';

  @override
  String get howSyncingWorks => 'Hogyan működik a szinkronizálás';

  @override
  String get noSyncedRecordings => 'Még nincsenek szinkronizált felvételek';

  @override
  String get recordingsSyncAutomatically => 'A felvételek automatikusan szinkronizálódnak — nincs teendő.';

  @override
  String get filesDownloadedUploadedNextTime => 'A már letöltött fájlok legközelebb feltöltődnek.';

  @override
  String nConversationsCreated(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count beszélgetés létrehozva',
      one: '1 beszélgetés létrehozva',
    );
    return '$_temp0';
  }

  @override
  String get tapToView => 'Koppintson a megtekintéshez';

  @override
  String get syncFailed => 'Szinkronizálás sikertelen';

  @override
  String get keepSyncing => 'Szinkronizálás folytatása';

  @override
  String get cancelSyncQuestion => 'Szinkronizálás megszakítása?';

  @override
  String get phoneStorageDesc =>
      'Amikor az Omi újra csatlakozik, a felvételek automatikusan átkerülnek a telefonjára feltöltés előtt.';

  @override
  String get cloudStorageDesc =>
      'Feltöltés után a felvételei feldolgozásra és átírásra kerülnek. A beszélgetések egy percen belül elérhetők lesznek.';

  @override
  String get tipKeepPhoneNearby => 'Tartsa a telefonját a közelben a gyorsabb szinkronizáláshoz';

  @override
  String get tipStableInternet => 'Stabil internet gyorsítja a felhőbe feltöltést';

  @override
  String get tipAutoSync => 'A felvételek automatikusan szinkronizálódnak';

  @override
  String get storageSection => 'Tárhely';

  @override
  String get permissions => 'Engedélyek';

  @override
  String get permissionEnabled => 'Engedélyezve';

  @override
  String get permissionEnable => 'Engedélyezés';

  @override
  String get permissionsPageDescription =>
      'Az Omi ezekkel csatlakozik az eszközödhöz, rögzít hangot, a háttérben is működik, emlékeztetőket küld, és rögzíti, hol zajlottak a beszélgetések.';

  @override
  String get permissionsRequiredDescription =>
      'Az Omi néhány engedélyre van szüksége a megfelelő működéshez. Kérjük, add meg őket a folytatáshoz.';

  @override
  String get permissionsSetupTitle => 'Szerezd meg a legjobb élményt';

  @override
  String get permissionsChangeAnytime => 'Ezeket bármikor módosíthatod a Beállítások > Engedélyek menüben';

  @override
  String get location => 'Helyzet';

  @override
  String get microphone => 'Mikrofon';

  @override
  String get whyAreYouCanceling => 'Miért mondod le?';

  @override
  String get cancelReasonSubtitle => 'El tudod mondani, miért távozol?';

  @override
  String get cancelReasonTooExpensive => 'Túl drága';

  @override
  String get cancelReasonNotUsing => 'Nem használom eleget';

  @override
  String get cancelReasonMissingFeatures => 'Hiányzó funkciók';

  @override
  String get cancelReasonAudioQuality => 'Hang/átírási minőség';

  @override
  String get cancelReasonBatteryDrain => 'Akkumerülési aggodalmak';

  @override
  String get cancelReasonFoundAlternative => 'Találtam alternatívát';

  @override
  String get cancelReasonOther => 'Egyéb';

  @override
  String get tellUsMore => 'Mondj el többet (opcionális)';

  @override
  String get cancelReasonDetailHint => 'Minden visszajelzést értékelünk…';

  @override
  String get justAMoment => 'Egy pillanat, kérlek';

  @override
  String get cancelConsequencesSubtitle =>
      'Erősen javasoljuk, hogy a lemondás helyett fedezd fel a többi lehetőségedet.';

  @override
  String cancelBillingPeriodInfo(String date) {
    return 'A csomagod aktív marad $date-ig. Ezután az ingyenes verzióra leszel átállítva korlátozott funkciókkal.';
  }

  @override
  String cancelTrialNotice(String date) {
    return 'Az ingyenes próbaidőszakod $date-ig tart. Addig nem fizetsz semmit.';
  }

  @override
  String get keepMyTrial => 'Próbaidőszak megtartása';

  @override
  String get ifYouCancel => 'Ha lemondod:';

  @override
  String get cancelConsequenceNoAccess => 'A felhőalapú átírás az ingyenes csomag havi óráira korlátozódik.';

  @override
  String get cancelConsequenceBattery => 'Az ingyenes felhőórák után támogatott telefonon írhatsz át.';

  @override
  String get cancelConsequenceSpeakers => 'Nem ismeri fel a többi embert a hangjuk alapján.';

  @override
  String get confirmAndCancel => 'Megerősítés és lemondás';

  @override
  String get cancelConsequencePhoneCalls => 'Nincs valós idejű telefonhívás átírás';

  @override
  String get feedbackTitleTooExpensive => 'Milyen ár lenne megfelelő számodra?';

  @override
  String get feedbackTitleMissingFeatures => 'Milyen funkciók hiányoznak?';

  @override
  String get feedbackTitleAudioQuality => 'Milyen problémákat tapasztaltál?';

  @override
  String get feedbackTitleBatteryDrain => 'Mesélj az akkuproblémákról';

  @override
  String get feedbackTitleFoundAlternative => 'Mire váltasz?';

  @override
  String get feedbackTitleNotUsing => 'Mi késztetne arra, hogy többet használd az Omit?';

  @override
  String get feedbackSubtitleTooExpensive => 'Visszajelzésed segít megtalálni a megfelelő egyensúlyt.';

  @override
  String get feedbackSubtitleMissingFeatures => 'Mindig építünk — ez segít a prioritások meghatározásában.';

  @override
  String get feedbackSubtitleAudioQuality => 'Szeretnénk megérteni, mi ment rosszul.';

  @override
  String get feedbackSubtitleBatteryDrain => 'Ez segít hardvercsapatunknak fejlődni.';

  @override
  String get feedbackSubtitleFoundAlternative => 'Szeretnénk tudni, mi ragadta meg a figyelmedet.';

  @override
  String get feedbackSubtitleNotUsing => 'Szeretnénk hasznosabbá tenni az Omit számodra.';

  @override
  String get deviceDiagnostics => 'Eszközdiagnosztika';

  @override
  String get signalStrength => 'Jelerősség';

  @override
  String get connectionUptime => 'Üzemidő';

  @override
  String get reconnections => 'Újracsatlakozások';

  @override
  String get disconnectHistory => 'Lecsatlakozási előzmények';

  @override
  String get noDisconnectsRecorded => 'Nincs rögzített lecsatlakozás';

  @override
  String get diagnostics => 'Diagnosztika';

  @override
  String get waitingForData => 'Adatokra várakozás…';

  @override
  String get liveRssiOverTime => 'Élő RSSI az idő függvényében';

  @override
  String get noRssiDataYet => 'Még nincs RSSI adat';

  @override
  String get collectingData => 'Adatgyűjtés…';

  @override
  String get cleanDisconnect => 'Tiszta lecsatlakozás';

  @override
  String get connectionTimeout => 'Kapcsolat időtúllépés';

  @override
  String get remoteDeviceTerminated => 'A távoli eszköz megszakította a kapcsolatot';

  @override
  String get pairedToAnotherPhone => 'Másik telefonhoz párosítva';

  @override
  String get linkKeyMismatch => 'Kapcsolati kulcs eltérés';

  @override
  String get connectionFailed => 'Sikertelen kapcsolódás';

  @override
  String get appClosed => 'Alkalmazás bezárva';

  @override
  String get manualDisconnect => 'Kézi lecsatlakozás';

  @override
  String lastNEvents(int count) {
    return 'Utolsó $count esemény';
  }

  @override
  String get signal => 'Jel';

  @override
  String get battery => 'Akkumulátor';

  @override
  String get excellent => 'Kiváló';

  @override
  String get good => 'Jó';

  @override
  String get fair => 'Elfogadható';

  @override
  String get weak => 'Gyenge';

  @override
  String gattError(String code) {
    return 'GATT hiba ($code)';
  }

  @override
  String get batteryHistory => 'Akkumulátor';

  @override
  String get noBatteryDataYet => 'Még nincsenek akkumulátor adatok';

  @override
  String get day => 'Nap';

  @override
  String get week => 'Hét';

  @override
  String get rollbackToStableFirmware => 'Visszaállítás stabil firmware-re';

  @override
  String get rollbackConfirmTitle => 'Firmware visszaállítása?';

  @override
  String rollbackConfirmMessage(String version) {
    return 'Ez lecseréli a jelenlegi firmware-t a legújabb stabil verzióra ($version). Az eszköz a frissítés után újraindul.';
  }

  @override
  String get stableFirmware => 'Stabil firmware';

  @override
  String get fetchingStableFirmware => 'Legújabb stabil firmware lekérése…';

  @override
  String get noStableFirmwareFound => 'Nem található stabil firmware verzió az eszközéhez.';

  @override
  String get installStableFirmware => 'Stabil firmware telepítése';

  @override
  String get alreadyOnStableFirmware => 'Már a legújabb stabil verzión van.';

  @override
  String audioSavedLocally(String duration) {
    return '$duration hang helyben mentve';
  }

  @override
  String uploadingAudioForTranscription(String duration) {
    return '$duration hanganyag feltöltése átíráshoz…';
  }

  @override
  String audioUploadRetrying(String duration) {
    return 'Feltöltés újrapróbálása… $duration hanganyag a telefonodon maradt';
  }

  @override
  String audioUploadFailedTapRetry(String duration) {
    return 'A feltöltés sikertelen — $duration hanganyag a telefonodon maradt. Koppints az újrapróbálkozáshoz.';
  }

  @override
  String audioUploadFailedKeptLocal(String duration) {
    return 'A feltöltés sikertelen — $duration hanganyag a telefonodon maradt.';
  }

  @override
  String get listeningTranscriptWillAppear => 'Figyelek… itt jelenik meg az átirat.';

  @override
  String get recordingOfflineTranscriptWillCatchUp => 'Offline felvétel — az átirat frissül, amint újra online leszel.';

  @override
  String get transcriptionUnavailableRecordingSaved =>
      'Az átírás nem érhető el — a felvétel folytatódik, és a hanganyag mentésre kerül.';

  @override
  String get captureNoAudioFromPendant => 'Nincs hang a medálból';

  @override
  String get capturing => 'Rögzítés';

  @override
  String get capturingPhotos => 'Fotók rögzítése';

  @override
  String get willSyncAutomatically => 'automatikusan szinkronizálódik';

  @override
  String get enableLocationTitle => 'Helymeghatározás engedélyezése';

  @override
  String get enableLocationDescription =>
      'A helymeghatározási engedély szükséges a közeli Bluetooth-eszközök megtalálásához.';

  @override
  String get voiceRecordingFound => 'Felvétel találva';

  @override
  String get transcriptionConnecting => 'Átírás csatlakoztatása…';

  @override
  String get transcriptionReconnecting => 'Átírás újracsatlakoztatása…';

  @override
  String get transcriptionUnavailable => 'Átírás nem elérhető';

  @override
  String get audioOutput => 'Hangkimenet';

  @override
  String get firmwareWarningTitle => 'Fontos: Olvassa el a frissítés előtt';

  @override
  String get firmwareFormatWarning =>
      'Ez a firmware formázni fogja az SD-kártyát. Kérjük, győződjön meg arról, hogy minden offline adat szinkronizálva van a frissítés előtt.\n\nHa a verzió telepítése után villogó piros fényt lát, ne aggódjon. Egyszerűen csatlakoztassa az eszközt az alkalmazáshoz, és kékre kell váltania. A piros fény azt jelenti, hogy az eszköz órája még nem lett szinkronizálva.';

  @override
  String get continueAnyway => 'Folytatás';

  @override
  String get tasksClearCompleted => 'Befejezettek törlése';

  @override
  String get tasksSelectAll => 'Az összes kijelölése';

  @override
  String tasksDeleteSelected(int count) {
    return '$count feladat törlése';
  }

  @override
  String get tasksMarkComplete => 'Befejezettként megjelölve';

  @override
  String get appleHealthManageNote =>
      'Az Omi az Apple HealthKit keretrendszerén keresztül fér hozzá az Apple Healthhez. A hozzáférést bármikor visszavonhatod az iOS beállításaiból.';

  @override
  String get appleHealthConnectCta => 'Csatlakozás az Apple Healthhez';

  @override
  String get appleHealthDisconnectCta => 'Apple Health leválasztása';

  @override
  String get appleHealthConnectedBadge => 'Csatlakoztatva';

  @override
  String get appleHealthFeatureChatTitle => 'Beszélj az egészségedről';

  @override
  String get appleHealthFeatureChatDesc => 'Kérdezd az Omit a lépéseidről, alvásodról, pulzusodról és edzéseidről.';

  @override
  String get appleHealthFeatureReadOnlyTitle => 'Csak olvasási hozzáférés';

  @override
  String get appleHealthFeatureReadOnlyDesc => 'Az Omi soha nem ír az Apple Healthbe, és nem módosítja az adataidat.';

  @override
  String get appleHealthFeatureSecureTitle => 'Biztonságos szinkronizálás';

  @override
  String get appleHealthFeatureSecureDesc => 'Apple Health-adataid bizalmasan szinkronizálódnak az Omi-fiókoddal.';

  @override
  String get appleHealthDeniedTitle => 'Apple Health-hozzáférés megtagadva';

  @override
  String get appleHealthDeniedBody =>
      'Az Ominak nincs engedélye az Apple Health-adataid olvasására. Engedélyezd: iOS Beállítások → Adatvédelem és biztonság → Health → Omi.';

  @override
  String get deleteFlowReasonTitle => 'Miért távozol?';

  @override
  String get deleteFlowReasonSubtitle => 'A visszajelzésed segít nekünk, hogy az Omi mindenki számára jobb legyen.';

  @override
  String get deleteReasonPrivacy => 'Adatvédelmi aggályok';

  @override
  String get deleteReasonNotUsing => 'Nem használom elég gyakran';

  @override
  String get deleteReasonMissingFeatures => 'Hiányoznak a funkciók, amikre szükségem van';

  @override
  String get deleteReasonTechnicalIssues => 'Túl sok műszaki probléma';

  @override
  String get deleteReasonFoundAlternative => 'Mást használok';

  @override
  String get deleteReasonTakingBreak => 'Csak szünetet tartok';

  @override
  String get deleteReasonOther => 'Egyéb';

  @override
  String get deletePauseInsteadTitle => 'Inkább szünetelteted az Omi használatát?';

  @override
  String get deletePauseInsteadSubtitle => 'Állítsd le a felvételt, és őrizz meg mindent. Bármikor visszatérhetsz.';

  @override
  String get deletePauseRecordingLine => 'A felvétel leáll. Amíg távol vagy, semmi új nem kerül rögzítésre.';

  @override
  String get deletePauseKeepLine => 'Emlékeid, beszélgetéseid és alkalmazásaid pontosan úgy maradnak, ahogy vannak.';

  @override
  String get deletePauseReturnLine =>
      'Bejelentkezve maradsz. Bármikor folytathatod a felvételt. Az előfizetésed változatlanul folytatódik.';

  @override
  String get pauseOmiButton => 'Omi szüneteltetése';

  @override
  String get continueDeletingButton => 'Törlés folytatása';

  @override
  String get deleteFlowFeedbackTitle => 'Mesélj többet';

  @override
  String get deleteFlowFeedbackSubtitle => 'Mi tette volna használhatóvá az Omit számodra?';

  @override
  String get deleteFlowFeedbackHint => 'Nem kötelező — a gondolataid segítenek nekünk jobb terméket építeni.';

  @override
  String get deleteFlowConfirmTitle => 'Törlöd a fiókodat?';

  @override
  String get deleteFlowConfirmSubtitle => 'Ez nem vonható vissza, még az ügyfélszolgálat által sem.';

  @override
  String get deleteConsequenceSubscription => 'Minden aktív előfizetés megszűnik.';

  @override
  String get deleteConsequenceNoRecovery => 'A fiókod nem állítható vissza — még az ügyfélszolgálat által sem.';

  @override
  String deletePendingRecordingsWarning(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count felvétel feldolgozása még folyamatban van. Ha most törlöd őket, elveszíted őket.',
      one: '1 felvétel feldolgozása még folyamatban van. Ha most törlöd, elveszíted.',
    );
    return '$_temp0';
  }

  @override
  String deleteGracePeriodNotice(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: 'A fiókod visszaállításához $days napon belül jelentkezz be újra.',
      one: 'A fiókod visszaállításához 1 napon belül jelentkezz be újra.',
    );
    return '$_temp0';
  }

  @override
  String get deleteTypeToConfirm => 'Írd be a DELETE szót a megerősítéshez';

  @override
  String get deleteConfirmationWord => 'DELETE';

  @override
  String get deleteAccountPermanently => 'Fiók végleges törlése';

  @override
  String get keepMyAccount => 'Fiókom megtartása';

  @override
  String get deleteAccountFailed => 'Nem sikerült törölni a fiókodat. Próbáld újra.';

  @override
  String get planUpdate => 'Csomag frissítés';

  @override
  String get upgradeYourPlan => 'Frissítsd a csomagodat';

  @override
  String get youAreOnAPaidPlan => 'Fizetős csomagod van.';

  @override
  String get chatTitle => 'Csevegés';

  @override
  String get chatMessages => 'üzenet';

  @override
  String get unlimitedChatThisMonth => 'Korlátlan csevegés ebben a hónapban';

  @override
  String chatUsedOfLimitCompute(String used, String limit) {
    return '$used / $limit számítási keret felhasználva';
  }

  @override
  String chatUsedOfLimitMessages(String used, String limit) {
    return '$used / $limit üzenet felhasználva ebben a hónapban';
  }

  @override
  String chatUsageProgress(String used, String limit) {
    return '$used / $limit felhasználva';
  }

  @override
  String get chatLimitReachedUpgrade => 'Csevegési korlát elérve. Frissítsen több üzenetért.';

  @override
  String get chatLimitReachedTitle => 'Csevegési korlát elérve';

  @override
  String chatUsageDescription(String used, String limitDisplay, String plan) {
    return 'Felhasznált $used / $limitDisplay a $plan csomagban.';
  }

  @override
  String resetsInDays(int count) {
    return 'Visszaáll $count nap múlva';
  }

  @override
  String resetsInHours(int count) {
    return 'Visszaáll $count óra múlva';
  }

  @override
  String get resetsSoon => 'Hamarosan visszaáll';

  @override
  String get upgradePlan => 'Csomag frissítése';

  @override
  String get billingMonthly => 'Havi';

  @override
  String get billingYearly => 'Éves';

  @override
  String savePercent(int percent) {
    return '~$percent% megtakarítás';
  }

  @override
  String get popular => 'Népszerű';

  @override
  String get currentPlan => 'Jelenlegi';

  @override
  String neoSubtitle(int count) {
    return '$count kérdés havonta';
  }

  @override
  String operatorSubtitle(int count) {
    return '$count kérdés havonta';
  }

  @override
  String chatUsageCost(String used, String limit) {
    return 'Chat: $used / $limit felhasználva ebben a hónapban';
  }

  @override
  String chatUsageCostNoLimit(String used) {
    return 'Chat: $used felhasználva ebben a hónapban';
  }

  @override
  String chatUsageMessages(String used, String limit) {
    return 'Chat: $used / $limit üzenet ebben a hónapban';
  }

  @override
  String chatUsageMessagesNoLimit(String used) {
    return 'Chat: $used üzenet ebben a hónapban';
  }

  @override
  String get chatQuotaSubtitle => 'AI chat messages used with Omi this month.';

  @override
  String get chatQuotaExceededReply =>
      'Elérted a havi limitedet. Frissíts, hogy korlátozás nélkül folytasd a csevegést az Omival.';

  @override
  String get voiceResponseAudio => 'Omi válaszának felolvasása';

  @override
  String get voiceResponseMode => 'Hangválasz';

  @override
  String get voiceResponseModeTitle => 'Mikor szólaljon meg a válasz';

  @override
  String get voiceResponseOff => 'Ki';

  @override
  String get voiceResponseHeadphonesOnly => 'Csak fülhallgató';

  @override
  String get voiceResponseAlways => 'Mindig';

  @override
  String get agreeAndContinue => 'Elfogadom és folytatom';

  @override
  String get startVoiceRecording => 'Hangfelvétel indítása';

  @override
  String get startCallRecording => 'Hívásfelvétel indítása';

  @override
  String get mindMap => 'Mind Map';

  @override
  String get voiceMode => 'Hangmód';

  @override
  String get quickActionAskOmi => 'Kérdezz meg bármit Omitól';

  @override
  String get record => 'Felvétel';

  @override
  String get stop => 'Leállítás';

  @override
  String get recordWithPhoneMic => 'Felvétel a telefon mikrofonjával';

  @override
  String get recordWithPhoneMicSubtitle => 'Rögzítés és átírás ennek a telefonnak a mikrofonjával';

  @override
  String get phoneCall => 'Telefonhívás';

  @override
  String get phoneCallSubtitle => 'Hívás rögzítése élő átirattal';

  @override
  String get searchActionItems => 'Feladatok keresése';

  @override
  String get selectActionItems => 'Több kijelölése';

  @override
  String chooseExportDestination(int count) {
    return '$count elem exportálása ide…';
  }

  @override
  String get bulkExportInProgress => 'Exportálás…';

  @override
  String bulkExportSuccess(int count, String platform) {
    return '$count exportálva ide: $platform';
  }

  @override
  String bulkExportPartial(int success, int total, String platform) {
    return '$success/$total exportálva ide: $platform';
  }

  @override
  String get showCompletedTasks => 'Befejezettek megjelenítése';

  @override
  String get hideCompletedTasks => 'Befejezettek elrejtése';

  @override
  String get selectAllTasksMenu => 'Összes kijelölése';

  @override
  String get connectTaskAppToExport => 'Csatlakoztasson egy feladatalkalmazást a Beállításokban az exportáláshoz';

  @override
  String get connectAction => 'Csatlakoztatás';

  @override
  String get deselectAllTasksMenu => 'Összes kijelölés törlése';

  @override
  String get bulkExportAlreadyExported => 'Az összes kiválasztott feladat már exportálva van';

  @override
  String get bulkDeleteFailed => 'A feladatokat nem sikerült törölni. Kérjük, próbáld újra.';

  @override
  String get deleteRecap => 'Összefoglaló törlése';

  @override
  String get deleteRecapConfirmTitle => 'Törlöd ezt az összefoglalót?';

  @override
  String get deleteRecapConfirmBody =>
      'Az összefoglaló véglegesen eltávolításra kerül. Az adott nap eredeti beszélgetései érintetlenek maradnak.';

  @override
  String get deleteRecapAction => 'Törlés';

  @override
  String get recapDeletedSnackbar => 'Összefoglaló törölve';

  @override
  String get recapDeleteFailed => 'Nem sikerült törölni az összefoglalót. Próbáld újra később.';

  @override
  String get syncStatusBackedUp => 'Mentve';

  @override
  String get syncStatusBackingUp => 'Szinkronizálás…';

  @override
  String get syncStatusWaiting => 'Szinkronizálásra vár';

  @override
  String get syncStatusAutoUploadOff => 'Automatikus feltöltés kikapcsolva';

  @override
  String get autoUploadOffCustomStt =>
      'Az automatikus feltöltés ki van kapcsolva, mert saját átírási szolgáltatót használsz. A „Szinkronizálás” elküldi ezeket a felvételeket az Omi-nak.';

  @override
  String get autoUploadOffAutoSync =>
      'Az automatikus feltöltés ki van kapcsolva, mert az „Automatikus szinkronizálás” ki van kapcsolva. A „Szinkronizálás” elküldi ezeket a felvételeket az Omi-nak.';

  @override
  String get syncStatusRetrying => 'A feldolgozás sikertelen — újrapróbálkozás';

  @override
  String get syncStatusFailed => 'A feltöltés sikertelen';

  @override
  String get syncStatusFileUnavailable => 'A fájl nem érhető el';

  @override
  String get noRecordingsYet => 'Még nincs felvétel';

  @override
  String get syncInProgress => 'Szinkronizálás folyamatban';

  @override
  String get syncStatusUploaded => 'Feltöltve · feldolgozás az Omin';

  @override
  String get deleteWhileProcessingTitle => 'Még feldolgozás alatt';

  @override
  String get deleteWhileProcessingMessage =>
      'Ez a felvétel már fel van töltve, és az Omi feldolgozza. Az itteni törlés eltávolítja a telefonon lévő másolatot. Ha a feldolgozás sikertelen, az Omi erről a telefonról nem tudja újrapróbálni.';

  @override
  String get syncCardAllBackedUp => 'Minden felvétel szinkronizálva';

  @override
  String syncCardReadyCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count felvétel készen áll a szinkronizálásra',
      one: '1 felvétel készen áll a szinkronizálásra',
    );
    return '$_temp0';
  }

  @override
  String get syncCardProcessing => 'Feldolgozás az Omiban…';

  @override
  String get syncCardWaitingInternet => 'Internetkapcsolatra várva';

  @override
  String syncCardNeedsAttention(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count felvétel figyelmet igényel',
      one: '1 felvétel figyelmet igényel',
    );
    return '$_temp0';
  }

  @override
  String get syncFlowIntro =>
      'A felvételek az eszközödről erre a telefonra kerülnek át, és helyben tárolódnak, majd feltöltődnek az Omi szerverére, ahol leiratot készít belőlük, és beszélgetésekké alakítja őket.';

  @override
  String get syncStepUpload => 'Szinkronizálás';

  @override
  String get syncStepUploadDesc => 'A felvételed az Omi szerverére kerül';

  @override
  String get syncStepProcess => 'Átírás';

  @override
  String get syncStepProcessDesc => 'Az Omi a hangból beszélgetést készít';

  @override
  String get syncStepBackedUp => 'A beszélgetés kész';

  @override
  String get syncStepBackedUpDesc => 'A Beszélgetések között találod';

  @override
  String get syncFailureFootnote =>
      'Ha a feldolgozás sikertelen, a felvételt a következő szinkronizálásnál automatikusan újrapróbáljuk.';

  @override
  String get syncStatusConversationCreated => 'Beszélgetés létrehozva';

  @override
  String get syncCardUploadingTitle => 'Feltöltés az Omira';

  @override
  String get syncCardDownloadingTitle => 'Letöltés az eszközödről';

  @override
  String syncCardDownloadPercent(int percent) {
    return '$percent%';
  }

  @override
  String syncCardDownloadPercentSpeed(int percent, String speed) {
    return '$percent% · $speed KB/s';
  }

  @override
  String get syncStatusOnDevice => 'Az eszközödön';

  @override
  String get syncStatusDownloadingFromDevice => 'Letöltés az eszközödről';

  @override
  String get noSyncedRecordingsYet => 'Még nincsenek szinkronizált felvételek';

  @override
  String get morePaymentMethodsComingSoon => 'Hamarosan további fizetési módok';

  @override
  String get syncProcessingBackgroundHint => 'Ez a háttérben folytatódik — elhagyhatja ezt a képernyőt.';

  @override
  String get syncCardRateLimited =>
      'Elérted a méltányos használati korlátot — a szinkronizálás automatikusan folytatódik';

  @override
  String get syncCardThrottlePaused => 'A szinkronizálás rövid időre szünetel — automatikusan folytatódik';

  @override
  String get syncCardBackendBusy => 'A feltöltések egyelőre szünetelnek';

  @override
  String get syncCardPausedOnPhone => 'A hanganyagod ezen a telefonon van mentve.';

  @override
  String get unableToDetermineFirmwareVersion => 'A jelenlegi firmware verziója nem határozható meg';

  @override
  String get applyCodeToCurrentPlan => 'Alkalmazás a jelenlegi csomagra';

  @override
  String get monthlyProCodeOnly => 'Ez a kód a havi Omi Pro előfizetéshez használható.';

  @override
  String subscriptionCodeResult(String result) {
    String _temp0 = intl.Intl.selectLogic(
      result,
      {
        'applied': 'A kódot alkalmaztuk a jelenlegi csomagodra.',
        'refused': 'Ez a kód nem alkalmazható. Ellenőrizd a kódot és a szükséges csomagot.',
        'conflict': 'A kódot már felhasználták, vagy a csomagod már kedvezményes.',
        'rateLimited': 'Túl sok próbálkozás. Várj, és próbáld újra később.',
        'other': 'Nem sikerült alkalmazni a kódot. Próbáld újra.',
      },
    );
    return '$_temp0';
  }

  @override
  String get promoCode => 'Promóciós kód';

  @override
  String get enterPromoCode => 'Adja meg a promóciós kódot';

  @override
  String get invalidPromotionCode => 'Érvénytelen promóciós kód.';

  @override
  String get backgroundModeTitle => 'Háttérmód';

  @override
  String get backgroundModeDescription =>
      'Tartsd az Omi-t felvételen akkor is, amikor az alkalmazás teljesen be van zárva.';

  @override
  String get backgroundModeUnavailable =>
      'A Háttér mód nem érhető el, mert nincs csatlakoztatva kompatibilis eszköz. A funkció használatához csatlakoztass egy Omi, OpenGlass vagy Friend Pendant eszközt.';

  @override
  String get regenerateRecap => 'Összegzés újragenerálása';

  @override
  String get recapRegeneratedSnackbar => 'Összegzés újragenerálva';

  @override
  String get recapRegenerateFailed => 'Nem sikerült újragenerálni az összegzést. Próbáld újra később.';

  @override
  String get recapRegenerateCooldown => 'Kérlek, várj néhány másodpercet az újragenerálás előtt.';

  @override
  String get recapRegenerateNoConversations => 'Erre a napra nincsenek összegezhető beszélgetések.';

  @override
  String get syncCustomSttWarningTitle => 'A szinkronizálás az Omi átiratát használja';

  @override
  String get syncCustomSttWarningMessage =>
      'Saját átírási szolgáltatót használsz. Ezek a felvételek szinkronizáláskor az Omi szerverein kerülnek átírásra, és beleszámítanak a csomagod átírási keretébe.';

  @override
  String get transcribeLaterTitle => 'Átírás később';

  @override
  String get transcribeLaterDescription =>
      'Rögzíts most, és írd át, amikor szeretnéd. Addig a hang a telefonodon marad.';

  @override
  String get transcribeLaterNote =>
      'A telefon mikrofonjával, valamint Omi és Limitless eszközökkel működik. A hang a telefonodon marad, amíg el nem döntöd, hogy feltöltöd.';

  @override
  String get transcribeLaterStorageFull =>
      'Kevés a szabad hely a telefonodon, ezért a felvétel szünetel. Szabadíts fel helyet, vagy töltsd fel a felvételeidet, és a rögzítés automatikusan folytatódik.';

  @override
  String get recordingMode => 'Felvételi mód';

  @override
  String get captureModeLater => 'Később';

  @override
  String get captureModeLiveDescription => 'Átírás valós időben, miközben beszélsz.';

  @override
  String get captureModeLaterDescription => 'Mentsd el a hangot most, és írd át, amikor csak akarod.';

  @override
  String get unmute => 'Némítás feloldása';

  @override
  String get newRecording => 'Új felvétel';

  @override
  String get transcribeLaterPaused => 'Szüneteltetve – nem rögzít hangot';

  @override
  String get memoryThisDevice => 'Ez az eszköz';

  @override
  String get memoryThisIphone => 'Ez az iPhone';

  @override
  String get memoryThisPhone => 'Ez a telefon';

  @override
  String get memoryProvenanceMac => 'Mac';

  @override
  String get memoryProvenanceIphone => 'iPhone';

  @override
  String get memoryProvenanceAndroid => 'Android';

  @override
  String get deviceTutorial => 'Az Omi használata';

  @override
  String get deviceOnboardingAskQuestionTitle => 'Tegyél fel kérdést az Ominak';

  @override
  String get deviceOnboardingAskQuestionSubtitle =>
      'Nyomd meg egyszer a gombot, mondd el a kérdésed, majd nyomd meg újra, ha végeztél';

  @override
  String get deviceOnboardingProcessingQuestion => 'Gondolkodom…';

  @override
  String get deviceOnboardingListening => 'Hallgatom…';

  @override
  String get deviceOnboardingTurnOffTitle => 'Kikapcsolás';

  @override
  String get deviceOnboardingTurnOnTitle => 'Bekapcsolás';

  @override
  String get deviceOnboardingTurnOffSubtitle => 'Tartsd nyomva a gombot 3 másodpercig';

  @override
  String get deviceOnboardingTurnOnSubtitle => 'Nyomd meg a gombot a visszakapcsoláshoz';

  @override
  String get deviceOnboardingHoldButtonHint => 'Tartsd határozottan nyomva a gombot, amíg a fény ki nem alszik';

  @override
  String get deviceOnboardingStatusConnected => 'Csatlakoztatva';

  @override
  String get deviceOnboardingStatusConnectedDone => 'Csatlakoztatva!';

  @override
  String get deviceOnboardingStatusDisconnected => 'Leválasztva';

  @override
  String get deviceOnboardingStatusTurningOff => 'Kikapcsolás…';

  @override
  String get deviceRecordingAfterSetup => 'A beállítás után az Omi gomb kétszeri megnyomásával indul a felvétel.';

  @override
  String get deviceRecordingAutomatic => 'Mindig bekapcsolva';

  @override
  String get deviceRecordingAutomaticHint => 'Az Omi automatikusan rögzít.';

  @override
  String get deviceRecordingChoiceFailed =>
      'Nem tudtuk megerősíteni, hogy az Omi rögzít-e. Ellenőrizd a kapcsolatot, és próbáld újra.';

  @override
  String get deviceRecordingChoiceTitle => 'Mikor rögzítsen az Omi?';

  @override
  String get deviceRecordingOnDemand => 'Igény szerint';

  @override
  String get deviceRecordingOnDemandHint =>
      'Ha a telefon csatlakozik, nyomd meg kétszer az Omi gombját a felvétel indításához vagy szüneteltetéséhez.';

  @override
  String get deviceOnboardingDoubleTapTitle => 'Dupla koppintás testreszabása';

  @override
  String get deviceOnboardingEndConversation => 'Beszélgetés befejezése';

  @override
  String get deviceOnboardingEndConversationDesc => 'Elmenti ezt a beszélgetést, és újat indít';

  @override
  String get deviceOnboardingMuteUnmute => 'Némítás / Feloldás';

  @override
  String get deviceOnboardingMuteUnmuteDesc => 'Mikrofon be- vagy kikapcsolása';

  @override
  String get deviceOnboardingStarConversation => 'Folyamatban lévő beszélgetés csillagozása';

  @override
  String get deviceOnboardingStarConversationDesc => 'Beszélgetés megjelölése fontosként';

  @override
  String get deviceOnboardingSingleTapHint => 'Ez egyszeri koppintás volt – próbálj meg gyorsan kétszer koppintani!';

  @override
  String get deviceOnboardingTryDoubleTap => 'Próbáld ki most! Koppints duplán az Omira';

  @override
  String get deviceOnboardingContinue => 'Folytatás';

  @override
  String get deviceOnboardingFinish => 'Befejezés';

  @override
  String get deviceOnboardingIntroTitle => 'Ismerd meg az Omidat';

  @override
  String get deviceOnboardingIntroSubtitle => 'Rövid, gyakorlati bemutató.';

  @override
  String get deviceOnboardingIntroDuration => 'Kb. 2 perc';

  @override
  String quoteJumpToTime(String duration) {
    return 'Ugrás ide: $duration';
  }

  @override
  String get quoteShowSources => 'Források megjelenítése';

  @override
  String get jumpToLatestMessage => 'Ugrás a legújabb üzenethez';

  @override
  String get latest => 'Legújabb';

  @override
  String get flashFirmware => 'Firmware flashelése';

  @override
  String get pendantRecordingTitle => 'Felvétel a medálon';

  @override
  String get pendantRecordingNote =>
      'A medálod önállóan rögzít. A felvételek a telefonodra szinkronizálódnak, amíg az alkalmazás nyitva van.';

  @override
  String get pendantSyncingRecordings => 'Felvételek szinkronizálása a medálodról…';

  @override
  String pendantMinutesStored(int minutes) {
    return '~$minutes perc tárolva';
  }

  @override
  String get pendantStorageAlmostFull =>
      'A medál tárhelye majdnem megtelt — tartsd nyitva az alkalmazást a szinkronizáláshoz.';

  @override
  String get connectRayBanMeta => 'Ray-Ban Meta csatlakoztatása';

  @override
  String get raybanMetaSetupDescription =>
      'Használja a Ray-Ban Meta szemüvegét Omi rögzítőeszközként beszélgetésekhez és vizuális kontextushoz. Az Omi megnyitja a Meta AI alkalmazást a szemüveg összekapcsolásához.';

  @override
  String get raybanMetaOpenMetaAI => 'Csatlakozás a Meta AI-n keresztül';

  @override
  String get raybanMetaWaitingForMetaAI => 'Fejezze be a csatlakozást a Meta AI alkalmazásban, majd térjen vissza ide.';

  @override
  String get raybanMetaCheckAgain => 'Ellenőrzés újra';

  @override
  String get raybanMetaAllowCamera => 'Kamera engedélyezése a szemüvegen';

  @override
  String get raybanMetaCameraExplanation =>
      'Az Omi a szemüveg kameráját használja fényképek hozzáadásához a beszélgetésekhez. Ezt kihagyhatja, és csak hangot használhat.';

  @override
  String get raybanMetaSkipForNow => 'Kihagyás egyelőre';

  @override
  String get raybanMetaAudioOnlyTitle => 'Ray-Ban Meta csak hang mód';

  @override
  String get raybanMetaAudioOnlyExplanation =>
      'Az Omi ezen verziója Bluetooth-on keresztül tudja használni a szemüveg mikrofonját. A fényképek rögzítéséhez az Omi Meta fejlesztői változata szükséges.';

  @override
  String get raybanMetaMusicPauseNote => 'A telefonon lévő zene szünetel, amíg a szemüveg mikrofonja használatban van.';

  @override
  String get raybanMetaContinue => 'Folytatás';

  @override
  String get raybanMetaCapturePhoto => 'Fénykép készítése';

  @override
  String get raybanMetaPhotoRequested => 'Fénykép kérve — meg fog jelenni a beszélgetésében.';

  @override
  String get raybanMetaMicrophoneReady => 'Mikrofon készen áll';

  @override
  String get raybanMetaImageCaptureReady => 'Képrögzítés készen áll';

  @override
  String get raybanMetaImageCaptureUnavailable => 'Nem érhető el csak hang módban';

  @override
  String get raybanMetaCamera => 'Kamera';

  @override
  String errorConnectingRayBanMeta(String error) {
    return 'Hiba a Ray-Ban Meta csatlakoztatásakor: $error';
  }

  @override
  String get deviceStorageTitle => 'Eszköz tárhelye';

  @override
  String deviceStoragePercentFull(int percent) {
    return '$percent% megtelt';
  }

  @override
  String deviceStorageUsedOfTotal(String used, String total) {
    return '$used / $total felhasználva';
  }

  @override
  String deviceStorageFree(String free) {
    return '$free szabad';
  }

  @override
  String get deviceStorageNearlyFull => 'Az eszköz majdnem tele van — szinkronizáljon a hely felszabadításához.';

  @override
  String get phoneMicOfflineFallbackMessage => 'Nincs kapcsolat – helyben rögzítjük. Átírjuk, amint újra online vagy.';

  @override
  String get dataEncryptedBanner =>
      'Az adataid alapértelmezés szerint erős titkosítással védettek, és te döntöd el, hogyan tárolják és használják őket.';

  @override
  String get sttModelAccuracy => 'Pontosság';

  @override
  String get whisperModelSizeBase => 'Alap';

  @override
  String get cloudTranscription => 'Felhő átírás';

  @override
  String get sttProviderDeepgram => 'Deepgram';

  @override
  String get deleteOnDeviceModel => 'Modell törlése';

  @override
  String get deleteOnDeviceModelConfirm => 'Törlöd ezt a modellt?';

  @override
  String get onDeviceModelDownloaded => 'Letöltve';

  @override
  String get sttModelFaster => 'Gyorsabb';

  @override
  String get sttFilterAuto => 'Automatikus';

  @override
  String get sttModelHigher => 'Magasabb';

  @override
  String get whisperModelSizeLarge => 'Nagy';

  @override
  String get sttModelLower => 'Alacsonyabb';

  @override
  String get whisperModelSizeMedium => 'Közepes';

  @override
  String get onDeviceModelDeleted => 'Modell törölve';

  @override
  String get onDeviceModelDownloadFailed => 'A modell letöltése nem sikerült';

  @override
  String get onDeviceModelDownloadFailedDesc => 'A Whisper modell letöltése nem sikerült. Próbáld újra.';

  @override
  String get onDeviceModelDownloadSuccess => 'Modell letöltve';

  @override
  String get onDeviceModelDownloadSuccessDesc => 'A Whisper modell letöltése sikerült';

  @override
  String get onDeviceModelSize => 'Modell mérete';

  @override
  String get sttNone => 'Nincs';

  @override
  String get onDeviceTranscription => 'Eszközön történő átírás';

  @override
  String get onDeviceTranscriptionDesc => 'Az átírás helyileg történik az eszközödön';

  @override
  String get sttModelSlower => 'Lassabb';

  @override
  String get whisperModelSizeSmall => 'Kicsi';

  @override
  String get sttProviderSoniox => 'Soniox';

  @override
  String get speechToTextProvider => 'Beszéd-szöveg szolgáltató';

  @override
  String get speechToTextProviderDesc => 'Válaszd ki az átíráshoz használt szolgáltatást';

  @override
  String get sttProviderSpeechmatics => 'Speechmatics';

  @override
  String get sttModelSpeed => 'Sebesség';

  @override
  String get whisperModelSizeTiny => 'Apró';

  @override
  String get transcriptionLanguage => 'Átírás nyelve';

  @override
  String get transcriptionLanguageDesc => 'Válaszd ki a beszédátírás nyelvét';

  @override
  String get whisperModel => 'Whisper modell';

  @override
  String get whisperModelDesc => 'Válaszd ki a modellt az eszközön történő átíráshoz';

  @override
  String get downgradeToFreemiumTitle => 'Visszaváltasz az ingyenes csomagra?';

  @override
  String get downgradeLimitationsHeading => 'A következő korlátozásokkal kell számolnod:';

  @override
  String get downgradeLimitBattery => '7-szeres akkumulátorfogyasztás';

  @override
  String get downgradeLimitQuality => '30%-kal gyengébb átírási minőség';

  @override
  String get downgradeLimitDelay => '5-7 másodperces késleltetés';

  @override
  String get downgradeLimitSpeakers => 'A beszélők nem azonosíthatók';

  @override
  String get downgradeAnyway => 'Váltás mindenképp';

  @override
  String get googleCalendarNotConnected => 'A Google naptár nincs csatlakoztatva';

  @override
  String get googleCalendarConnectPrompt =>
      'Csatlakoztasd a Google naptáradat, hogy a beszélgetéseket naptáreseményekhez kapcsolhasd.';

  @override
  String linkedToEvent(String title) {
    return 'Összekapcsolva ezzel: „$title”';
  }

  @override
  String get failedToLinkCalendarEvent => 'A naptáresemény összekapcsolása nem sikerült';

  @override
  String get thanksForYourFeedback => 'Köszönjük a visszajelzést!';

  @override
  String get copyMessage => 'Üzenet másolása';

  @override
  String get searchSettings => 'Beállítások keresése';

  @override
  String get errorLoadingAudio => 'Hiba a hang betöltésekor';

  @override
  String get rayBanMetaMicPickerTitle => 'Válaszd ki a Ray-Ban Meta mikrofonját';

  @override
  String get rayBanMetaMicPickerDescription =>
      'Válaszd ki a szemüveg Bluetooth-mikrofonját. A zene szünetel, amíg az Omi használja.';

  @override
  String get rayBanMetaMicPickerEmpty =>
      'Nem található Bluetooth-mikrofon. Csatlakoztasd a szemüveget az iPhone Beállításokban, majd próbáld újra.';

  @override
  String get rayBanMetaMicPickerLoadError =>
      'A Bluetooth-mikrofonokat nem sikerült betölteni. Ellenőrizd, hogy a Bluetooth be van-e kapcsolva, majd próbáld újra.';

  @override
  String get rayBanMetaMicPickerConnectError =>
      'Nem sikerült csatlakozni ehhez a mikrofonhoz. Ellenőrizd, hogy csatlakoztatva van-e az iPhone Beállításokban.';

  @override
  String get syncStatusTooOld => 'Túl régi a szinkronizáláshoz — az Omi nem tudja elfogadni';

  @override
  String get planSheetChooseYourPlan => 'Válaszd ki a hozzád illő csomagot.';

  @override
  String get availableOnMacMobileWeb => 'Elérhető Macen, mobilon és weben';

  @override
  String get popularBadge => 'NÉPSZERŰ';

  @override
  String get worksOnDesktop => 'Működik asztali gépen';

  @override
  String get noDesktopAccess => 'Nem működik asztali gépen';

  @override
  String annualBillingSummary(int months, String price) {
    return '$months hónap / $price';
  }

  @override
  String monthsFreeBadge(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count hónap ingyen',
      one: '1 hónap ingyen',
    );
    return '$_temp0';
  }

  @override
  String get freemiumLimitsIntro =>
      'Az Omi ingyenes, de az ingyenes verziónak vannak korlátai, amelyek befolyásolják az élményt:';

  @override
  String get downgradeLimitDelayNotRealTime => '5–7 másodperces késleltetés (nem valós idejű)';

  @override
  String get downgradeToFreemiumAction => 'Váltás az ingyenes verzióra';

  @override
  String get getFreeUnlimitedAccess => 'Szerezd meg ingyen az Omi Pro-t';

  @override
  String get shareDataForTraining => 'Adatmegosztás tanításhoz';

  @override
  String get yourRequestUnderReview => 'A kérelmedet vizsgáljuk';

  @override
  String get accountCutoverUpdateRequiredTitle => 'Frissítés szükséges';

  @override
  String get accountCutoverUpdateRequiredMessage =>
      'Telepítse a legújabb Omi alkalmazást a fiókmigráció utáni folytatáshoz.';

  @override
  String get accountCutoverMigrationInProgressTitle => 'Migráció folyamatban';

  @override
  String get accountCutoverMigrationInProgressMessage =>
      'A fiókja migrálás alatt áll. A termékfunkciók szünetelnek a migráció befejezéséig.';

  @override
  String get accountCutoverMigrationRollbackMessage =>
      'A fiókja karbantartás alatt áll a migráció visszavonása után. Egyes újabb adatok elkülönítve maradhatnak.';

  @override
  String get accountCutoverOpenStore => 'Áruház megnyitása';

  @override
  String chatScopeAbout(String title) {
    return 'Erről: $title';
  }

  @override
  String get askAboutThisConversation => 'Kérdezz erről';

  @override
  String get sendRawAudioToOmi => 'Nyers hang küldése az Ominak';

  @override
  String get sendRawAudioToOmiDescription =>
      'Ha kikapcsolod, a szolgáltatód átiratával együtt már nem küldjük el az élő hang másolatát. A hangban feltett kérdések és más funkciók továbbra is küldhetnek hangot az Ominak.';

  @override
  String get findDevice => 'Keresés';

  @override
  String get diagnosticsShareFailed => 'A diagnosztika megosztása nem sikerült. Próbáld újra.';

  @override
  String get appDisabledTitle => 'Ez az alkalmazás le van tiltva, és nem telepíthető.';

  @override
  String get appDisabledWebhookFailures =>
      'A végpontja 72 órán át folyamatosan hibázott, ezért a kézbesítések leálltak.';

  @override
  String get appDisabledGeneric => 'Az Omi tiltotta le.';

  @override
  String get appDisabledOwnerHint =>
      'Először javítsd ki a végpontot — az újraengedélyezés minden beállított URL-t újra ellenőriz.';

  @override
  String get appReEnable => 'Újraengedélyezés';

  @override
  String get appReEnableFailedTitle => 'Az újraengedélyezés nem sikerült';

  @override
  String get appReEnableFailedBody => 'Ezt az alkalmazást nem sikerült újraengedélyezni. Próbáld újra.';

  @override
  String appDisabledOn(String date) {
    return 'Letiltva ekkor: $date.';
  }

  @override
  String appDisabledLastError(String error) {
    return 'Utolsó hiba: $error.';
  }

  @override
  String get prerecordedTranscript => 'Előre rögzített';

  @override
  String get pendantRecordingSyncBlocked =>
      'A Pendant még mindig felvételt készít, ezért a tárolt hang nem vihető át. Nyomd meg a Pendant gombját a felvétel leállításához, majd szinkronizálj újra.';

  @override
  String get pendantFullSyncBlocked =>
      'A Pendant tárhelye megtelt, és még mindig felvételi módban van, ezért a tárolt hang nem vihető át. Nyomja meg a Pendant gombját a felvétel leállításához, majd szinkronizáljon újra.';

  @override
  String speechProfileOwnerTitle(String name) {
    return '$name hangprofilja';
  }

  @override
  String get play => 'Lejátszás';

  @override
  String get redo => 'Újrafelvétel';

  @override
  String get answerWithYourVoice => 'Válaszolj szóban:';

  @override
  String get speechProfileTopicLocation => 'Hol élsz?';

  @override
  String get speechProfileTopicWork => 'Mivel foglalkozol?';

  @override
  String get speechProfileTopicGoal => 'Mi a hosszú távú célod?';

  @override
  String get transcriptionNoAudio => 'Az átírás nem kap hangot';

  @override
  String get tapPlusToStartRecording => 'Koppints a felvétel gombra a felvétel indításához';

  @override
  String get chatBlockTask => 'Feladat';

  @override
  String get chatBlockGoal => 'Cél';

  @override
  String get chatBlockConversation => 'Beszélgetés';

  @override
  String get chatBlockMemory => 'Emlék';

  @override
  String get chatBlockPerson => 'Személy';

  @override
  String get chatBlockUndone => 'Visszavonva';

  @override
  String get chatBlockUndoFailed => 'Nem sikerült visszavonni a módosítást';

  @override
  String get chatBlockQuestion => 'Kérdés';

  @override
  String get chatBlockOpenInGoals => 'Megnyitás a Célokban';

  @override
  String get chatBlockOpenConversation => 'Beszélgetés megnyitása';

  @override
  String get chatBlockOpenInMemories => 'Megnyitás az Emlékekben';

  @override
  String get chatBlockUnavailable => 'Már nem érhető el';

  @override
  String get chatBlockRecommendedNextSteps => 'Javasolt következő lépések';

  @override
  String get couldNotLoadMemories => 'Nem sikerült betölteni az emlékeket';

  @override
  String get couldNotLoadKnowledgeGraph => 'Nem sikerült betölteni a tudásgráfot';

  @override
  String get speechToTextUnavailableDesc =>
      'A beszéd szöveggé alakítása jelenleg nem érhető el. Ellenőrizd az internetkapcsolatot és az eszköz beszédfelismerési beállításait, majd próbáld újra.';

  @override
  String get speechProfileEnrollmentPrompt =>
      'Hogy az Omi tudja, melyik hang a tiéd — beszélj bármiről körülbelül 5 másodpercig.';

  @override
  String get home => 'Kezdőlap';

  @override
  String get failedToUpdateBaselineStatus => 'Nem sikerült frissíteni ezt az emléket. Próbáld újra.';

  @override
  String get unstarConversation => 'Csillag eltávolítása a beszélgetésről';

  @override
  String get moreOptions => 'További lehetőségek';

  @override
  String get filterByDate => 'Szűrés dátum szerint';

  @override
  String get memoryGraph => 'Emlékgráf';

  @override
  String voiceRecognitionStatus(String status) {
    String _temp0 = intl.Intl.selectLogic(
      status,
      {
        'ready': 'A hang készen áll a felismerésre',
        'saved_sample_awaiting_embedding': 'Minta mentve, a hang feldolgozása még szükséges',
        'not_learned': 'A hang nincs megtanulva',
        'other': 'A hang állapota ismeretlen',
      },
    );
    return '$_temp0';
  }

  @override
  String get tagSpeakerIncludingLaterSpeech => 'Jelöld meg ennek a beszélőnek a későbbi beszédét is';

  @override
  String get updateSummaryWithNewNames => 'Összefoglaló frissítése az új nevekkel';

  @override
  String get syncStatusUnsupportedAudio => 'A hang nem olvasható — nem szinkronizálható';

  @override
  String chatStarterPrompt(String kind) {
    String _temp0 = intl.Intl.selectLogic(
      kind,
      {
        'capabilities': 'Mit tudsz tenni értem?',
        'goal': 'Segíts kitűzni egy célt',
        'activity': 'Foglald össze a legutóbbi tevékenységeimet',
        'improve': 'Hogyan fejlődhetek?',
        'other': '',
      },
    );
    return '$_temp0';
  }

  @override
  String get nextWeek => 'Jövő héten';

  @override
  String get clearSearch => 'Keresés törlése';

  @override
  String get filterBySpeaker => 'Szűrés beszélő szerint';

  @override
  String get notNow => 'Most nem';

  @override
  String get discard => 'Elvetés';

  @override
  String get keepEditing => 'Szerkesztés folytatása';

  @override
  String get discardChangesTitle => 'Elveti a módosításokat?';

  @override
  String get discardChangesMessage => 'A nem mentett módosítások elvesznek.';

  @override
  String get pause => 'Szünet';

  @override
  String deleteConversationsTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Törlöd a(z) $count beszélgetést?',
      one: 'Törlöd az 1 beszélgetést?',
    );
    return '$_temp0';
  }

  @override
  String get deleteConversationsMessage =>
      'A kapcsolódó feladatok, hangfelvételek és emlékek is törlődnek. Az általad írt vagy szerkesztett emlékek megmaradnak.';

  @override
  String conversationsDeletedCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count beszélgetés törölve',
      one: '1 beszélgetés törölve',
    );
    return '$_temp0';
  }

  @override
  String conversationsMovedCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count beszélgetés áthelyezve',
      one: '1 beszélgetés áthelyezve',
    );
    return '$_temp0';
  }

  @override
  String get failedToMoveConversations => 'Nem sikerült áthelyezni a beszélgetéseket';

  @override
  String discardedConversationTitle(String duration) {
    return 'Elvetve · $duration';
  }

  @override
  String get noConversationsHeroMessage =>
      'A rögzített beszélgetések itt jelennek meg. Az elsőhöz koppints a felvétel gombra a Kezdőlapon.';

  @override
  String get conversationMap => 'Beszélgetéstérkép';

  @override
  String conversationCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count beszélgetés',
      one: '1 beszélgetés',
    );
    return '$_temp0';
  }

  @override
  String taskCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count feladat',
      one: '1 feladat',
    );
    return '$_temp0';
  }

  @override
  String get skipBack10Seconds => 'Vissza 10 másodpercet';

  @override
  String get skipForward10Seconds => 'Előre 10 másodpercet';

  @override
  String get failedToShareRecap => 'Nem sikerült megosztani az összefoglalót';

  @override
  String get captureOfflineBuffering => 'Offline, pufferelés';

  @override
  String captureOfflineBufferingFor(int minutes) {
    return 'Offline, pufferelés · $minutes perc';
  }

  @override
  String get memoryDetailsTitle => 'Emlék';

  @override
  String get editMemoryTitle => 'Emlék szerkesztése';

  @override
  String get newMemoryTitle => 'Új emlék';

  @override
  String get memoryReadOnlyHint => 'Ez az emlék előzményként van megőrizve, és nem szerkeszthető.';

  @override
  String get openConversation => 'Beszélgetés megnyitása';

  @override
  String get memoryGraphTitle => 'Emléktérkép';

  @override
  String get memoryReviewTitle => 'Amit ma megtudtam';

  @override
  String get memoryReviewRight => 'Helyes';

  @override
  String get memoryReviewWrong => 'Helytelen';

  @override
  String get memoryReviewFix => 'Javítás';

  @override
  String get memoryReviewConfirmed => 'Megerősítve.';

  @override
  String get memoryReviewDropped => 'Eltávolítva az emlékeid közül.';

  @override
  String get memoryReviewUpdated => 'Frissítve.';

  @override
  String get memoryReviewSaveFailed => 'Nem sikerült menteni, próbáld újra';

  @override
  String get indentTask => 'Behúzás';

  @override
  String get outdentTask => 'Behúzás csökkentése';

  @override
  String get goalDeleted => 'Cél törölve';

  @override
  String get sharedTasksAcceptFailed =>
      'Nem sikerült elfogadni a feladatokat. Lehet, hogy már elfogadtad ezt a megosztást.';

  @override
  String get pausePlayback => 'Szünet';

  @override
  String get deleteSample => 'Minta törlése';

  @override
  String get deletePersonTitle => 'Törlöd a személyt?';

  @override
  String get deletePersonLabel => 'Személy törlése';

  @override
  String get noPeopleYet => 'Még nincsenek személyek';

  @override
  String deleteTasksTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Törölsz $count feladatot?',
      one: 'Törölsz 1 feladatot?',
    );
    return '$_temp0';
  }

  @override
  String tasksCountLabel(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count feladat',
      one: '1 feladat',
    );
    return '$_temp0';
  }

  @override
  String homeUnresolvedTasks(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count elintézetlen feladatod van',
      one: '1 elintézetlen feladatod van',
    );
    return '$_temp0';
  }

  @override
  String sharedTasksAdded(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count feladat hozzáadva a listádhoz',
      one: '1 feladat hozzáadva a listádhoz',
    );
    return '$_temp0';
  }

  @override
  String sharedTasksAddButton(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count feladat hozzáadása',
      one: '1 feladat hozzáadása',
    );
    return '$_temp0';
  }

  @override
  String sharedTasksTitle(String name, int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count feladatot',
      one: '1 feladatot',
    );
    return '$name megosztott $_temp0';
  }

  @override
  String exportedToPlatform(String platform) {
    return 'Exportálva ide: $platform';
  }

  @override
  String taskDueDate(String date) {
    return 'Határidő: $date';
  }

  @override
  String get linkEvent => 'Esemény összekapcsolása';

  @override
  String get noCalendarEventsNearby => 'Ebben az időpontban nem található naptáresemény.';

  @override
  String get suggestedEvent => 'Javasolt';

  @override
  String get openInGoogleCalendar => 'Megnyitás a Google Naptárban';

  @override
  String get shareWithAttendees => 'Megosztás a résztvevőkkel';

  @override
  String get unlinkCalendarEvent => 'Naptáresemény leválasztása';

  @override
  String meetingNotesSubject(String title) {
    return 'Jegyzetek: $title';
  }

  @override
  String get previousResult => 'Előző találat';

  @override
  String get nextResult => 'Következő találat';

  @override
  String get playFromHere => 'Lejátszás innen';

  @override
  String get shareConversationQuestion => 'Megosztod a beszélgetést?';

  @override
  String get conversationTasksEmptyMessage => 'A beszélgetés feladatai itt jelennek meg.';

  @override
  String get noPendingTasks => 'Nincs függő feladat';

  @override
  String nCompleted(int count) {
    return '$count kész';
  }

  @override
  String get identifySpeaker => 'Beszélő azonosítása';

  @override
  String get couldNotLoadCheckout =>
      'Nem sikerült betölteni a fizetési oldalt. Ellenőrizd a kapcsolatot, és próbáld újra.';

  @override
  String get phoneFreeCallLimitReached => 'Elérted a havi ingyenes hívások korlátját. A jövő hónapban visszaáll.';

  @override
  String get couldNotLoadImportHistory => 'Nem sikerült betölteni az importálási előzményeket';

  @override
  String get phoneCallButton => 'Hívás';

  @override
  String get searchContacts => 'Névjegyek keresése';

  @override
  String get phoneContactsAccessTitle => 'Névjegyekhez való hozzáférés engedélyezése';

  @override
  String get phoneSelectCountryTitle => 'Ország kiválasztása';

  @override
  String get phoneNoVerifiedNumbersTitle => 'Nincs ellenőrzött szám';

  @override
  String get phoneNoVerifiedNumbersMessage => 'Ellenőrizd a számodat, hogy az Omin keresztül telefonálhass.';

  @override
  String get phoneDeleteNumberFailed => 'Nem sikerült törölni ezt a számot';

  @override
  String get forgetDeviceConfirmTitle => 'Elfelejted az eszközt?';

  @override
  String get forgetDeviceConfirmMessage => 'Az Omi nem csatlakozik többé ehhez az eszközhöz.';

  @override
  String get deviceForgottenMessage => 'Eszköz elfelejtve';

  @override
  String get unpairDeviceConfirmTitle => 'Megszünteted az eszköz párosítását?';

  @override
  String get rollBack => 'Visszaállítás';

  @override
  String dataRateKbps(String rate) {
    return '$rate kbps';
  }

  @override
  String get diagnosticsExportTitle => 'Omi eszközdiagnosztika';

  @override
  String get diagnosticsFailBadge => 'Sikertelen';

  @override
  String diagnosticsReconnectedIn(String duration) {
    return 'újracsatlakozva $duration alatt';
  }

  @override
  String timeCompactDays(int count) {
    return '${count}n';
  }

  @override
  String durationAgo(String duration) {
    return '$duration ezelőtt';
  }

  @override
  String get sttLanguageFollowsPrimary => 'Az elsődleges nyelvedet követi';

  @override
  String get creatorPayouts => 'Alkotói kifizetések';

  @override
  String get sttLanguageOverride => 'Felülírás';

  @override
  String get sttUsePrimaryLanguage => 'Elsődleges nyelv használata';

  @override
  String sttPrimaryLanguageUnsupported(String language, String fallback) {
    return 'Ez a szolgáltató nem támogatja a(z) $language nyelvet, ezért ezt használja: $fallback.';
  }

  @override
  String deviceRamBelowMinimum(String ram) {
    return 'Észlelt RAM: $ram GB. Ajánlott minimum: 4 GB.';
  }

  @override
  String olderIphoneModelDetected(String model) {
    return 'Észlelt modell: $model (régebbi, mint az iPhone XS). Az eszközön történő felismerés lassabb lehet.';
  }

  @override
  String get copyLogs => 'Naplók másolása';

  @override
  String get openProviderDocs => 'Dokumentáció megnyitása';

  @override
  String get getApiKey => 'API-kulcs beszerzése';

  @override
  String get showApiKey => 'API-kulcs megjelenítése';

  @override
  String get hideApiKey => 'API-kulcs elrejtése';

  @override
  String removeVocabularyWord(String word) {
    return '$word eltávolítása';
  }

  @override
  String vocabularyWordCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count szó',
      one: '1 szó',
    );
    return '$_temp0';
  }

  @override
  String phoneFreeCallsRemaining(int remaining, int limit) {
    return 'Ebben a hónapban $remaining ingyenes hívás maradt ($limit közül)';
  }

  @override
  String phoneFreeCallsRemainingWithMax(int remaining, int limit, int minutes) {
    return 'Ebben a hónapban $remaining ingyenes hívás maradt ($limit közül) · egyenként legfeljebb $minutes perc';
  }

  @override
  String get appCreators => 'Alkalmazáskészítők';

  @override
  String get homeScreen => 'Kezdőképernyő';

  @override
  String get phoneCalls => 'Telefonhívások';

  @override
  String get vadGate => 'VAD Gate';

  @override
  String get vadGateDescription => 'A költségek csökkentése érdekében az átírás előtt kihagyja a néma hangokat.';

  @override
  String get flashCustomFirmware => 'Egyéni firmware telepítése';

  @override
  String get flashCustomFirmwareDescription => 'Egyéni firmware-verziók telepítése';

  @override
  String get selectFirmwareZip => 'Firmware ZIP-fájl kiválasztása';

  @override
  String get customFirmwareWarning =>
      'Az egyéni firmware használhatatlanná teheti az eszközt. Győződj meg róla, hogy érvényes Omi firmware-verzióról van szó, és ne bontsd a kapcsolatot frissítés közben.';

  @override
  String get firmwareFlashed => 'Firmware telepítve';

  @override
  String get deviceWillRestart => 'Az eszköz újraindul.';

  @override
  String get exportFailedTryAgain => 'Az exportálás nem sikerült. Próbáld újra.';

  @override
  String firmwareFlashTarget(String deviceName) {
    return 'Eszköz: $deviceName';
  }

  @override
  String get keepSubscription => 'Előfizetés megtartása';

  @override
  String get couldNotLoadPage => 'Az oldal nem tölthető be. Ellenőrizd a kapcsolatot, és próbáld újra.';

  @override
  String leaveFlowStepOf(int current, int total) {
    return '$current. lépés / $total';
  }

  @override
  String get sharedTasksLinkExpired => 'Ezek a megosztott feladatok nem találhatók, vagy a link lejárt.';

  @override
  String get sharedTasksUnknownSender => 'Valaki';

  @override
  String get allow => 'Engedélyezés';

  @override
  String get permissionAllowed => 'Engedélyezve';

  @override
  String get permissionBlockedHint => 'Ki van kapcsolva a Beállításokban. A használathoz engedélyezze ott.';

  @override
  String get useDifferentAccount => 'Másik fiók használata';

  @override
  String onboardingStepOf(int current, int total) {
    return '$current. lépés / $total';
  }

  @override
  String get onboardingCompleteMessage =>
      'Hagyd az Omit pár napig futni. A beszélgetéseid, emlékeid és teendőid kezdenek majd megtelni.';

  @override
  String get cantFindDeviceHint =>
      'Nem találod az eszközt? Ellenőrizd, hogy be van-e kapcsolva és a telefon közelében van-e, majd keress újra.';

  @override
  String get scanAgain => 'Újrakeresés';

  @override
  String get howToPair => 'Párosítás módja';

  @override
  String get contactSupportAction => 'Kapcsolatfelvétel az ügyfélszolgálattal';

  @override
  String deviceOfflineWakeHint(String deviceName) {
    return 'A(z) $deviceName offline. Nyomd meg a gombját az ébresztéshez, majd próbáld újra.';
  }

  @override
  String batteryLevelSemantics(int level) {
    return 'Akkumulátor $level%';
  }

  @override
  String get updateOmiGlassFirmware => 'OmiGlass firmware frissítése';

  @override
  String get deviceConnecting => 'Csatlakozás…';

  @override
  String get recordOptionsTip => 'Tipp: telefonhívás rögzítéséhez koppints a felvétel gomb nyilára.';

  @override
  String get firmwareUpdateFailedTitle => 'A frissítés nem sikerült';

  @override
  String get firmwareUpdateFailedMessage =>
      'A frissítés nem fejeződött be. Az eszközöd továbbra is a jelenlegi firmware-t használja, és biztonságosan használható. Tartsd feltöltve és a telefon közelében, majd próbáld újra.';

  @override
  String get firmwareDownloadFailedMessage =>
      'A frissítést nem sikerült letölteni, az eszköz nem változott. Ellenőrizd az internetkapcsolatot, majd próbáld újra.';

  @override
  String get firmwareBatteryUnavailable =>
      'Az akkumulátor töltöttsége még nem érhető el. Várj egy kicsit, és csatlakozz újra, ha ez nem változik.';

  @override
  String firmwareBatteryTooLow(int level) {
    return 'Az akkumulátor $level%-on áll. Frissítés előtt töltsd legalább 30%-ra.';
  }

  @override
  String get startUpdate => 'Frissítés indítása';

  @override
  String get otaNotSupported => 'Ez a firmware nem frissíthető Wi-Fi-n keresztül.';

  @override
  String otaConnectFailed(String deviceName) {
    return 'Nem sikerült csatlakozni ehhez: $deviceName. Tartsd bekapcsolva és a közelben, majd próbáld újra.';
  }

  @override
  String get otaUpdateUnavailable => 'Ez a frissítés most nem érhető el. Próbáld újra később.';

  @override
  String get otaStarting => 'Frissítés indítása…';

  @override
  String get otaStartFailed =>
      'Nem sikerült elindítani a frissítést. Ellenőrizd a Wi-Fi nevét és jelszavát, majd próbáld újra.';

  @override
  String otaRebooting(String deviceName) {
    return 'A(z) $deviceName újraindul az új firmware-rel.';
  }

  @override
  String get otaUpdateCancelled => 'Frissítés megszakítva';

  @override
  String get cancelUpdate => 'Frissítés megszakítása';

  @override
  String get otaKeepNearby =>
      'A frissítés alatt tartsd bekapcsolva és a közelben az eszközt, és ne zárd be az alkalmazást.';

  @override
  String get otaWifiConnecting => 'Csatlakozás a Wi-Fi-hez…';

  @override
  String get otaWifiConnected => 'Csatlakozva a Wi-Fi-hez';

  @override
  String get otaWifiFailed => 'Nem sikerült csatlakozni a Wi-Fi-hez. Ellenőrizd a hálózat nevét és jelszavát.';

  @override
  String get otaDownloadFailed => 'A firmware letöltése nem sikerült. Ellenőrizd a Wi-Fi-kapcsolatot, és próbáld újra.';

  @override
  String get otaInstallFailed => 'A telepítés nem sikerült. Az eszköz továbbra is a jelenlegi firmware-t használja.';

  @override
  String otaUpdatedMessage(String deviceName) {
    return 'A(z) $deviceName frissült, és magától újraindul.';
  }

  @override
  String get showPassword => 'Jelszó megjelenítése';

  @override
  String get hidePassword => 'Jelszó elrejtése';

  @override
  String get appNotFoundOrRemoved => 'Ez az alkalmazás már nem érhető el';

  @override
  String get startupFailedTitle => 'Az Omi nem tudott elindulni';

  @override
  String get startupFailedMessage =>
      'Hiba történt az Omi indítása közben. Ellenőrizd a kapcsolatot, majd próbáld újra.';

  @override
  String get startupFailedConfigMessage =>
      'Az Omi ezen verziójában konfigurációs probléma van. Ez nem az eszközöd hibája. Vedd fel a kapcsolatot az ügyfélszolgálattal, és add meg az alábbi részleteket.';

  @override
  String get discardRecordingTitle => 'Elveti a felvételt?';

  @override
  String get discardRecordingMessage => 'A hangmintád még nincs elmentve. Ha most kilépsz, törlődik.';

  @override
  String get keepRecording => 'Felvétel folytatása';

  @override
  String get view => 'Megtekintés';

  @override
  String appDataAccessTitle(String appName) {
    return 'Engedélyezed a hozzáférést a(z) $appName számára?';
  }

  @override
  String appDataAccessMessage(String appName) {
    return 'A(z) $appName a fejlesztője szerverén megkapja a beszélgetéseidet, emlékeidet és felvételeidet. Az Omi nem felel azért, hogyan használják ott ezeket az adatokat.';
  }

  @override
  String appDisabledNamed(String appName) {
    return '$appName letiltva';
  }

  @override
  String appRatingCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count értékelés',
      one: '1 értékelés',
    );
    return '$_temp0';
  }

  @override
  String previewImageLabel(int index, int total) {
    return '$index. képernyőkép / $total';
  }

  @override
  String chatWithApp(String appName) {
    return 'Csevegés: $appName';
  }

  @override
  String appSettingsLabel(String appName) {
    return '$appName beállításai';
  }

  @override
  String get appOptions => 'Alkalmazásbeállítások';

  @override
  String get cancelSubscriptionKeepAccessMessage => 'A hozzáférés a jelenlegi számlázási időszak végéig megmarad.';

  @override
  String get chatSendMessage => 'Üzenet küldése';

  @override
  String get chatAddAttachment => 'Melléklet hozzáadása';

  @override
  String get removeAttachment => 'Melléklet eltávolítása';

  @override
  String get chatRemoveSelectedText => 'Idézett szöveg eltávolítása';

  @override
  String get chatOfflineHint => 'Offline vagy. Üzenetek küldéséhez csatlakozz újra.';

  @override
  String get chatReplyFailed => 'Az Omi nem tudott válaszolni. Ellenőrizd a kapcsolatot, és próbáld újra.';

  @override
  String disableAppNamed(String appName) {
    return '$appName letiltása';
  }

  @override
  String get whatWentWrong => 'Mi volt a gond?';

  @override
  String get selectAReason => 'Válassz okot';

  @override
  String get submit => 'Küldés';

  @override
  String get feedbackReasonTooVerbose => 'Túl bőbeszédű';

  @override
  String get feedbackReasonIncorrect => 'Hibás vagy kitalált';

  @override
  String get feedbackReasonNotHelpful => 'Nem hasznos vagy nem releváns';

  @override
  String get feedbackReasonIgnoredInstructions => 'Nem követte az utasításokat';

  @override
  String get additionalFeedbackOptional => 'További visszajelzés (nem kötelező)';

  @override
  String get helpful => 'Hasznos';

  @override
  String daySummaryForDate(String date) {
    return 'Napi összefoglaló · $date';
  }

  @override
  String get chatStarterYesterday => 'Mit csináltam tegnap?';

  @override
  String get chatStarterDoDifferently => 'Mit csinálhatnék ma másképp?';

  @override
  String get chatStarterTeachMe => 'Tudnál tanítani valami újat?';

  @override
  String get thinking => 'Gondolkodik';

  @override
  String get couldNotLoadWhatsNew => 'Nem sikerült betölteni az újdonságokat';

  @override
  String get githubRepositoryUrl => 'GitHub-tároló URL-je';

  @override
  String get githubRepositoryUrlHint => 'Hivatkozás az alkalmazás forráskód-tárolójára';

  @override
  String get triggerEvents => 'Kiváltó események';

  @override
  String get noAppsInCategoryYet => 'Ebben a kategóriában még nincs alkalmazás';

  @override
  String get scopes => 'Hatókörök';

  @override
  String get aiAppGeneratorBannerTitle => 'Készíts alkalmazást MI-vel egyetlen koppintással';

  @override
  String get refreshManifest => 'Manifest frissítése';

  @override
  String versionLabel(String version) {
    return '$version verzió';
  }

  @override
  String appUsersCount(int count) {
    return '$count+ felhasználó';
  }

  @override
  String get discovery => 'Felfedezés';

  @override
  String get chatBlockShowMore => 'Több megjelenítése';

  @override
  String get chatBlockShowLess => 'Kevesebb megjelenítése';

  @override
  String get triggerEvent => 'Kiváltó esemény';

  @override
  String get webhookUrl => 'Webhook URL';

  @override
  String get appHomeUrl => 'Alkalmazás kezdőlapjának URL-je';

  @override
  String get authUrl => 'Hitelesítési URL';

  @override
  String get setupCompletedUrl => 'Beállítás befejezése URL';

  @override
  String get chatToolsManifestUrl => 'Csevegőeszközök manifesztjének URL-je';

  @override
  String get invalidWebhookUrlError => 'Adj meg egy érvényes webhook URL-t';

  @override
  String get githubRepositoryUrlRequired => 'A GitHub-tároló URL-je kötelező';

  @override
  String get removeScreenshot => 'Képernyőkép eltávolítása';

  @override
  String get addScreenshot => 'Képernyőkép hozzáadása';

  @override
  String get aiGenRegenerateIcon => 'Ikon újragenerálása';

  @override
  String categoryAppCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count alkalmazás',
      one: '1 alkalmazás',
    );
    return '$_temp0';
  }

  @override
  String get generateDescription => 'Leírás generálása';

  @override
  String get selectImageFileTitle => 'Válasszon képfájlt';

  @override
  String get selectThumbnailImageTitle => 'Válasszon bélyegképet';

  @override
  String get appIdNotFoundError => 'Az alkalmazás azonosítója nem található';

  @override
  String get manifestRefreshedSuccess => 'A manifest sikeresen frissült';

  @override
  String get manifestRefreshFailed => 'A manifest frissítése sikertelen';

  @override
  String get captureRecordingsSheetTitle => 'A beszélgetés felvételei';

  @override
  String get captureRecordingSeparate => 'Leválasztás…';

  @override
  String get captureRecordingSeparateTitle => 'Leválasztod ezt a felvételt?';

  @override
  String captureRecordingSeparateMessage(String recording) {
    return 'A(z) $recording külön beszélgetésként jelenik meg, és többé nem kerül ehhez az eseményhez.';
  }

  @override
  String get captureRecordingSeparateConfirm => 'Leválasztás';

  @override
  String get captureRecordingSeparateFailed => 'Nem sikerült leválasztani. Próbáld újra.';

  @override
  String get captureRecordingOpenFailed => 'Nem sikerült megnyitni ezt a felvételt.';

  @override
  String get captureRecordingViewing => 'Ezt a felvételt nézed';

  @override
  String captureRecordedBy(String devices) {
    return 'Rögzítette: $devices';
  }

  @override
  String get captureSourceDesktop => 'Számítógép';

  @override
  String get renameConversation => 'Átnevezés';

  @override
  String captureRecordingsCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count felvétel',
      one: '1 felvétel',
    );
    return '$_temp0';
  }

  @override
  String get captureSourcePendant => 'Medál';

  @override
  String get conversationDeveloperTools => 'Fejlesztői eszközök a beszélgetésekben';

  @override
  String get conversationDeveloperToolsDescription =>
      'A beszélgetés menüjében jelenjen meg a Beszélgetésazonosító másolása és a Prompt tesztelése';

  @override
  String participantsSummary(String name, int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count másik',
      many: '$count másik',
      few: '$count másik',
      one: '1 másik',
    );
    return '$name + $_temp0';
  }

  @override
  String get recordingAndTranscription => 'Felvétel és átírás';

  @override
  String get notificationsAndDisplay => 'Értesítések és megjelenítés';

  @override
  String get helpAndAbout => 'Súgó és névjegy';

  @override
  String get speakerTagPromptTitle => 'Segíts az Ominak felismerni a hangokat';

  @override
  String get speakerTagPromptIsThisYou => 'Te voltál ez?';

  @override
  String speakerTagPromptIsThisPerson(String name) {
    return 'Ez $name?';
  }

  @override
  String get speakerTagPromptWhoIsThis => 'Ki ez?';

  @override
  String get speakerTagPromptThatsMe => 'Ez én vagyok';

  @override
  String get speakerTagPromptNotMe => 'Nem én vagyok';

  @override
  String get speakerTagPromptSomeoneNew => 'Valaki új';

  @override
  String get speakerTagPromptDontKnow => 'Valaki, akit nem ismerek';

  @override
  String get speakerTagPromptNotSure => 'Nem tudom';

  @override
  String get speakerTagPromptPlayClip => 'Részlet lejátszása';

  @override
  String get speakerTagPromptSaveVoicesTitle => 'Az általad megnevezett emberek hangjának megjegyzése';

  @override
  String get speakerTagPromptSaveVoicesBody =>
      'Az Omi egy rövid hangmintát tárol, hogy legközelebb felismerje őket. Ezt bármikor módosíthatod a Beállításokban.';

  @override
  String get speakerTagPromptThanks => 'Köszönjük! Az Omi egyre jobban fogja felismerni a hangokat.';

  @override
  String get speakerTagPromptNameHint => 'A neve';

  @override
  String get speakerTagPromptClipUnavailable => 'Nem sikerült lejátszani a részletet';

  @override
  String get speakerTagPromptAnswerFailed => 'Nem sikerült menteni. Próbáld újra.';

  @override
  String get voiceSettingsAskToTag => 'Kérjen meg a hangok megjelölésére';

  @override
  String get voiceSettingsAskToTagSubtitle => 'Az Omi időnként megkérdezi, ki beszélt a legutóbbi beszélgetéseidben';

  @override
  String get voiceSettingsSaveOthersSubtitle =>
      'Ha megnevezel valakit, az Omi egy rövid hangmintát tárol, hogy legközelebb felismerje';

  @override
  String get leaveBlank => 'Hagyd üresen';

  @override
  String get mcpOAuthSetup =>
      'A claude.ai oldalon adjon hozzá egy egyéni összekötőt, és illessze be a szerver URL-címét. Ha a Claude speciális OAuth Client ID-t kér, használja az alábbi értéket, és hagyja üresen a titkot — soha ne használja az MCP API-kulcsot OAuth-titokként.';

  @override
  String get claudeCode => 'Claude Code';

  @override
  String get addToClaudeCodeConfig => 'Hozzáadás a ~/.claude.json fájlhoz';

  @override
  String get claudeDesktopConnectorSetup =>
      'A Claude Desktop → Settings → Connectors oldalon adjon hozzá egy egyéni összekötőt, és illessze be a szerver URL-címét. Ha a Claude speciális OAuth Client ID-t kér, használja az alábbi értéket, és hagyja üresen a titkot — soha ne használja az MCP API-kulcsot OAuth-titokként.';

  @override
  String get transcriptionUnavailableRecordingContinues =>
      'Átiratok nem érhetők el, a felvétel folytatódik az eszközön, és később feldolgozásra kerül';

  @override
  String transcriptionsPendingFraction(int pending, int total) {
    return 'Függő átiratok $pending/$total';
  }

  @override
  String get captureSourceCall => 'Hívás';

  @override
  String get captureSourcePhoneMic => 'Telefon mikrofonja';

  @override
  String captureStatusWithSource(String status, String source) {
    return '$status · $source';
  }

  @override
  String get resume => 'Folytatás';

  @override
  String get finish => 'Befejezés';

  @override
  String get pendantPausedResumesWhenYouFinish => 'Medál szüneteltetve · a befejezés után folytatódik';

  @override
  String get pendantIsListeningTitle => 'A medálod figyel';

  @override
  String get oneSourceAtATime => 'Az Omi egyszerre csak egy forrásból rögzít.';

  @override
  String get recordWithPhoneInstead => 'Rögzítés inkább a telefonnal';

  @override
  String get pendantPausesUntilYouFinish => 'A medál szünetel, amíg be nem fejezed';

  @override
  String get pendantPausesDuringCall => 'A medál szünetel a hívás alatt';

  @override
  String get keepUsingPendant => 'Maradok a medálnál';

  @override
  String get recordWith => 'Rögzítés ezzel';

  @override
  String get moreWaysToRecord => 'További rögzítési módok';

  @override
  String get openCall => 'Hívás megnyitása';

  @override
  String get captureRecoveryBannerTitle => 'Az Omi nem küld hangot';

  @override
  String get phoneRecordingBlockedByPendantBatch =>
      'Állítsa le a Transcribe Later módot a medálján, mielőtt telefonnal rögzítene.';

  @override
  String get captureNotTranscribing => 'Nincs átírás';

  @override
  String get captureAudioSavedTranscribesLater => 'Hang mentve, később lesz átírva';

  @override
  String get captureBannerTryReconnect => 'Próbálja újra a csatlakozást';

  @override
  String get captureBannerRetrySync => 'Szinkronizálás újrapróbálása';

  @override
  String get captureWedgeBleExplanation =>
      'Az Omi eszközzel létesített Bluetooth-kapcsolat megakadt, így a hang nem jut el az alkalmazásba. Az Omi tovább rögzít az eszközön, és a kapcsolat helyreállása után szinkronizál. Az újrapróbálás újra létrehozza a kapcsolatot; ha továbbra is sikertelen, ellenőrizze az eszközt a Beállítások > Eszköz alatt.';

  @override
  String get captureConnecting => 'Csatlakozás…';

  @override
  String get captureNoAudioDetail => 'A medál csatlakoztatva, de egyetlen hang sem ér el a telefonjára';

  @override
  String get captureIngressNeedsReconnect => 'A hang nem ér el az appba — csatlakoztasd újra az Omit';

  @override
  String get captureIngressNeedsReconnectExplanation =>
      'Az app már nem tud hangot fogadni az Omi eszköztől, és nem sikerült automatikusan helyreállítania a kapcsolatot. Válaszd le és csatlakoztasd újra az eszközt — az eszközbeállításokban, vagy kikapcsolással majd bekapcsolással. Az eszközön mentett hang később szinkronizálódik.';

  @override
  String get captureStillRecording => 'A felvétel folytatódik';

  @override
  String get captureMicInUseElsewhere => 'A mikrofont egy másik app használja';

  @override
  String get captureMicInterruptedDetail =>
      'Egy hívás vagy egy másik app lefoglalta a mikrofont, ezért az Omi most nem hall. Az Omi magától folytatja, amint a mikrofon felszabadul. Minden, amit eddig rögzített, biztonságban van.';

  @override
  String get captureCustomSttUnreachableDetail =>
      'Az egyéni beszédfelismerő szolgáltatásod nem érhető el. Az Omi ezen a telefonon tárolja a hangot, és elküldi, amint a szolgáltatás újra elérhető. Semmi nem vész el.';

  @override
  String get captureStarting => 'Indítás…';

  @override
  String get capturePhoneStorageFull => 'A telefon tárhelye megtelt';

  @override
  String get captureStorageAlmostFull => 'A tárhely majdnem megtelt';

  @override
  String participantsSummaryUncounted(String name) {
    return '$name és mások';
  }

  @override
  String get deviceOnboardingVoiceReplyTitle => 'Hallgasd meg Omi válaszait';

  @override
  String get deviceOnboardingVoiceReplySample => 'Rendben. A következő megbeszélésed húsz perc múlva kezdődik.';

  @override
  String get deviceOnboardingAllSetTitle => 'Minden készen áll';

  @override
  String get deviceOnboardingAllSetSubtitle => 'Koppints egy sorra az ellenőrzéshez vagy módosításhoz.';

  @override
  String get deviceOnboardingAllSetSinglePressBadge => '1×';

  @override
  String get deviceOnboardingAllSetDoublePressBadge => '2×';

  @override
  String get deviceOnboardingVoiceReplySubtitle => 'Ha a gombbal kérdez, a Omi fel tudja olvasni a választ.';

  @override
  String get deviceOnboardingVoiceReplyPreviewIdle => 'Hallgassa meg utolsó válaszát';

  @override
  String get deviceOnboardingVoiceReplyPreviewPlaying => 'Az utolsó válasz lejátszása...';

  @override
  String deviceOnboardingVoiceReplyPreviewThroughDevice(String device) {
    return '$device számon keresztül';
  }

  @override
  String get deviceOnboardingVoiceReplyPreviewThroughPhoneSpeaker => 'A telefon hangszóróján keresztül';

  @override
  String get deviceOnboardingVoiceReplyPreviewThroughCurrentOutput => 'Az aktuális hangkimeneten keresztül';

  @override
  String get deviceOnboardingVoiceReplyOffDescription => 'A válaszok a képernyőn maradnak. Semmit sem beszélnek.';

  @override
  String get deviceOnboardingVoiceReplyHeadphonesDescription =>
      'Privát. Csak a AirPods, Bluetooth vagy vezetékes fejhallgatón keresztül beszél.';

  @override
  String get deviceOnboardingVoiceReplyAlwaysDescription =>
      'A telefon hangszóróját használja, ha nincs fejhallgató csatlakoztatva.';

  @override
  String get deviceOnboardingVoiceReplyStatusOff =>
      'Omi néma marad. A válaszok továbbra is megjelennek az alkalmazásban.';

  @override
  String deviceOnboardingVoiceReplyStatusHeadphonesConnected(String device) {
    return '$device csatlakoztatva. Omi fog itt beszélni.';
  }

  @override
  String get deviceOnboardingVoiceReplyStatusHeadphonesDisconnected =>
      'Nincs csatlakoztatva fejhallgató. Omi néma marad, amíg nem csatlakoztat néhányat.';

  @override
  String deviceOnboardingVoiceReplyStatusAlwaysHeadphones(String device) {
    return 'Lejátszás a $device számon keresztül.';
  }

  @override
  String get deviceOnboardingVoiceReplyStatusAlwaysSpeaker => 'Hangosan játszik le a telefon hangszóróján keresztül.';

  @override
  String deviceOnboardingVoiceReplySettingsHint(String settings, String voiceResponse) {
    return 'Ezt bármikor módosíthatja a $settings › $voiceResponse számon';
  }

  @override
  String deviceOnboardingAllSetReplayHint(String settings, String deviceSettings, String deviceTutorial) {
    return 'A körutat bármikor újra lejátszhatja a következő számon: $settings › $deviceSettings › $deviceTutorial';
  }

  @override
  String get deviceOnboardingVoiceReplyGenericHeadphones => 'Fejhallgató';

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
  String get usageMinutes => 'perc';

  @override
  String get usageWords => 'Words';

  @override
  String get usageTasks => 'Feladatok';

  @override
  String get usageMonth => 'Ez a hónap';

  @override
  String get usageYear => 'Ez az év';

  @override
  String get usageAll => 'Minden idők';

  @override
  String get usageNow => 'now';

  @override
  String get usageChatThisMonth => 'Chat this month';

  @override
  String get appearance => 'Megjelenés';

  @override
  String get appearanceSystem => 'Rendszer';

  @override
  String get appearanceLight => 'Világos';

  @override
  String get appearanceDark => 'Sötét';

  @override
  String get chatDiscardRecording => 'Elvetés';

  @override
  String get voiceQuestionNoSpeech => 'Nem értettem — próbáld újra';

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
  String get searchPeople => 'Személyek keresése';

  @override
  String addQueryAsNewPerson(String query) {
    return '„$query” hozzáadása új személyként';
  }

  @override
  String showAllPeople(int count) {
    return 'Az összes ($count) személy megjelenítése';
  }

  @override
  String chatGreeting(String name) {
    return 'Szia $name, kérdezz bármit';
  }

  @override
  String get activity => 'Tevékenység';

  @override
  String get places => 'Helyek';

  @override
  String get recaps => 'Összefoglalók';

  @override
  String get recent => 'Legutóbbiak';

  @override
  String get searchPartialFailure => 'Néhány találatot nem sikerült betölteni';

  @override
  String get peopleSearchPlaceholder => 'Személyek keresése';

  @override
  String get peopleNotHeardYet => 'Még nem hallott';

  @override
  String get peopleRecent => 'Legutóbbiak';

  @override
  String get deletePeopleMessage =>
      'Ez eltávolítja a hangmintáikat, és nem vonható vissza. A korábbi beszélgetésekben elhangzott mondataik névtelen beszélőkké válnak.';

  @override
  String get personTalkTime => 'Beszédidő';

  @override
  String get personLastHeard => 'Utoljára hallott';

  @override
  String deletePeopleTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count személy törlése?',
      one: '1 személy törlése?',
    );
    return '$_temp0';
  }

  @override
  String get peopleFilterNeedsVoice => 'Hang szükséges';

  @override
  String peopleCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count személy',
      one: '1 személy',
    );
    return '$_temp0';
  }

  @override
  String get noMatchingPeople => 'Nincs egyező személy';

  @override
  String get deselectAll => 'Kijelölés megszüntetése';

  @override
  String get voiceRecognitionSettings => 'Hangfelismerés';

  @override
  String get greetingMorning => 'Jó reggelt';

  @override
  String get greetingAfternoon => 'Jó napot';

  @override
  String get greetingEvening => 'Jó estét';

  @override
  String greetingWithName(String greeting, String name) {
    return '$greeting, $name';
  }

  @override
  String get whatDoYouWantToKnow => 'Mit szeretnél tudni?';

  @override
  String get askSuggestDecide => 'Mit döntöttem ma?';

  @override
  String get askSuggestOwe => 'Mivel tartozom még másoknak?';

  @override
  String get askSuggestNotice => 'Mit vett észre az Omi?';

  @override
  String get pastChats => 'Korábbi csevegések';

  @override
  String get newChat => 'Új csevegés';

  @override
  String get startFresh => 'Kezdj tiszta lappal';

  @override
  String get noPastChats => 'Az Omival folytatott csevegéseid itt jelennek meg.';

  @override
  String get deleteChatQuestion => 'Törlöd ezt a csevegést?';

  @override
  String get deleteChatMessage => 'Véglegesen eltűnik a korábbi csevegések közül.';

  @override
  String get deleteChat => 'Csevegés törlése';

  @override
  String get appsAskWith => 'Kérdezd az Omit ezzel';

  @override
  String conversationsTodayCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count beszélgetés ma.',
      one: '1 beszélgetés ma.',
      zero: 'Ma nem volt beszélgetés.',
    );
    return '$_temp0';
  }

  @override
  String get meetingScreenshotsTitle => 'Mi volt a képernyőn';

  @override
  String get meetingScreenshotFallbackCaption => 'Képernyőkép erről a megbeszélésről';

  @override
  String get deleteMeetingScreenshotTitle => 'Törli a képernyőképet?';

  @override
  String get deleteMeetingScreenshotMessage =>
      'A képernyőkép törlődik a megbeszélés jegyzetéből. Ez nem vonható vissza.';

  @override
  String get conversationSummaryFailed => 'Az összefoglaló nem sikerült';

  @override
  String get reconnectionsRecent => 'Újracsatlakozások (elmúlt 7 nap)';

  @override
  String get failedConnections => 'Sikertelen kapcsolatok';

  @override
  String get failedConnectionsRecent => 'Sikertelen kapcsolatok (elmúlt 7 nap)';

  @override
  String diagnosticsCountSincePairing(int count) {
    return '$count a párosítás óta';
  }

  @override
  String get peopleFilterLowConfidence => 'Alacsony megbízhatóság';

  @override
  String get peopleFilterPinned => 'Kitűzött';

  @override
  String peoplePinnedCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count kitűzött',
      one: '1 kitűzött',
    );
    return '$_temp0';
  }

  @override
  String get confidenceConfirmed => 'Megerősítve';

  @override
  String get confidenceLikely => 'Valószínű';

  @override
  String get confidenceUnverified => 'Ellenőrizetlen';

  @override
  String confidenceMeterLabel(String level) {
    return 'Megbízhatóság: $level';
  }

  @override
  String confidenceReasonLabeled(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count alkalommal megcímkézted',
      one: 'Egyszer megcímkézted',
    );
    return '$_temp0';
  }

  @override
  String confidenceReasonPicked(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Kiválasztva $count javaslatnál',
      one: 'Kiválasztva 1 javaslatnál',
    );
    return '$_temp0';
  }

  @override
  String confidenceReasonAutoConfirmed(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count automatikus címkét megerősítettél',
      one: '1 automatikus címkét megerősítettél',
    );
    return '$_temp0';
  }

  @override
  String get confidenceReasonAutoOnly => 'Automatikusan címkézve, még nincs megerősítve';

  @override
  String get confidenceReasonNeverConfirmed => 'Sosem megerősítve';

  @override
  String get confidenceReasonCorrected => 'Javítottad az egyezését';

  @override
  String get confidenceReasonVoiceReady => 'hangminta mentve';

  @override
  String get confidenceReasonNeedsVoice => 'még nincs hangminta';

  @override
  String get confidenceReasonNotHeard => 'még nem hallható';

  @override
  String get confidenceSheetTitle => 'Megbízhatóság';

  @override
  String confidenceSummaryConfirmed(String name) {
    return 'Omi felismeri $name hangját, és te megerősítetted.';
  }

  @override
  String confidenceSummaryLikely(String name) {
    return 'Omi általában felismeri $name hangját, de csak néhányszor erősítetted meg.';
  }

  @override
  String confidenceSummaryUnverified(String name) {
    return 'Még nem jelölted meg és nem erősítetted meg $name nevét, ezért Omi nem biztos benne, hogy ismeri a hangját.';
  }

  @override
  String get confidenceEvidenceHeader => 'Bizonyíték';

  @override
  String evidenceManualLabels(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Általad megcímkézve $count beszélgetésben',
      one: 'Általad megcímkézve 1 beszélgetésben',
    );
    return '$_temp0';
  }

  @override
  String evidenceCardConfirms(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Igen $count javaslatnál',
      one: 'Igen 1 javaslatnál',
    );
    return '$_temp0';
  }

  @override
  String evidenceCardPicks(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Kiválasztva $count javaslatnál',
      one: 'Kiválasztva 1 javaslatnál',
    );
    return '$_temp0';
  }

  @override
  String evidenceAutoConfirmed(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count automatikus címke megerősítve',
      one: '1 automatikus címke megerősítve',
    );
    return '$_temp0';
  }

  @override
  String evidenceAutoCorrected(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count automatikus címkét valaki másra módosítottál',
      one: '1 automatikus címkét valaki másra módosítottál',
    );
    return '$_temp0';
  }

  @override
  String evidenceAutoUnconfirmed(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count automatikus címke még nincs megerősítve',
      one: '1 automatikus címke még nincs megerősítve',
    );
    return '$_temp0';
  }

  @override
  String get evidenceVoiceReady => 'Hangminta kész';

  @override
  String get evidenceNoVoice => 'Még nincs hangminta';

  @override
  String get evidenceNotHeard => 'Még nem szerepelt beszélgetésben';

  @override
  String get evidenceNothing => 'Még nem címkézted meg és nem erősítetted meg';

  @override
  String get effectCountsALot => 'Sokat segít';

  @override
  String get effectCounts => 'Segít';

  @override
  String get effectCountsALittle => 'Kicsit segít';

  @override
  String get effectBarelyCounts => 'Alig segít';

  @override
  String get effectCountsAgainst => 'Árt';

  @override
  String get effectNeeded => 'Szükséges a Megerősítve szinthez';

  @override
  String get confidenceToReachConfirmed => 'A Megerősítve szint eléréséhez';

  @override
  String confidenceNextVoice(String name) {
    return 'Ominak $name hangmintájára is szüksége van. Címkézd meg úgy, hogy a Hangok megjegyzése be van kapcsolva.';
  }

  @override
  String confidenceIsConfirmed(String name) {
    return '$name státusza: Megerősítve. Nincs más teendőd.';
  }

  @override
  String get confidenceFootnote =>
      'A címkéid és megerősítéseid számítanak a legtöbbet. Az automatikus címkék keveset érnek, amíg meg nem erősíted őket.';

  @override
  String get personWhyConfidence => 'Miért?';

  @override
  String pinPersonTitle(String name) {
    return '$name kitűzése';
  }

  @override
  String get pinAction => 'Kitűzés';

  @override
  String get unpinAction => 'Kitűzés megszüntetése';

  @override
  String personPinnedToast(String name) {
    return '$name kitűzve';
  }

  @override
  String personUnpinnedToast(String name) {
    return '$name kitűzése megszüntetve';
  }

  @override
  String whyConfidenceMenu(String level) {
    return 'Miért: $level?';
  }

  @override
  String deletePersonNamedTitle(String name) {
    return 'Törlöd $name személyt?';
  }

  @override
  String deletePinnedPersonMessage(String name) {
    return '$name ki van tűzve. A hangmintái törlődnek, Omi nem ismeri fel többé, a korábbi átiratokban pedig névtelen beszélőként jelenik meg. Ez nem vonható vissza.';
  }

  @override
  String deleteNamedPerson(String name) {
    return '$name törlése';
  }

  @override
  String cleanUpUnsureCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count személy, akikben Omi nem biztos',
      one: '1 személy, akiben Omi nem biztos',
    );
    return '$_temp0';
  }

  @override
  String get cleanUpBannerBody => 'Többnyire félrehallott nevek. Nézd át őket, és töröld, amelyek nem valódiak.';

  @override
  String get reviewAction => 'Áttekintés';

  @override
  String get cleanUpTitle => 'Takarítás';

  @override
  String cleanUpLead(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          'Omi nem biztos ebben a $count személyben. A legtöbb az átiratokból félrehallott név. Vedd ki a pipát annál, akit meg akarsz tartani.',
      one: 'Omi nem biztos ebben a személyben. Vedd ki a pipát, ha meg akarod tartani.',
    );
    return '$_temp0';
  }

  @override
  String get cleanUpPinnedNote => 'A kitűzött személyek sosem kerülnek be a takarításba.';

  @override
  String deletePeopleCountAction(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count személy törlése',
      one: '1 személy törlése',
    );
    return '$_temp0';
  }

  @override
  String peopleDeletedToast(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count személy törölve',
      one: '1 személy törölve',
    );
    return '$_temp0';
  }

  @override
  String get cleanUpNothingTitle => 'Nincs mit takarítani';

  @override
  String get cleanUpNothingMessage => 'Omi jelenleg senkiben sem bizonytalan.';

  @override
  String get selectAllSkipsPinned =>
      'Az Összes kijelölése kihagyja a kitűzött személyeket. Töröld őket egyenként az oldalukról.';

  @override
  String get pinnedNotSelectable => 'Kitűzött, nem választható';

  @override
  String get ignoredVoicesTitle => 'Mellőzött hangok';

  @override
  String get ignoredVoicesSubtitle => 'TV, podcastok és más hangok, amelyeket „nem személy”-ként jelöltél';

  @override
  String get ignoredVoicesEmpty => 'Nincsenek mellőzött hangok';

  @override
  String get restoreAction => 'Visszaállítás';

  @override
  String get voiceRestoredToast => 'Omi újra rákérdezhet erre a hangra';

  @override
  String get speakerTagPromptSomeoneElse => 'Valaki más…';

  @override
  String get speakerTagPromptNotAPerson => 'Nem személy';

  @override
  String get speakerTagPromptNotSureAction => 'Nem tudom';

  @override
  String get speakerTagPromptThatsMeAction => 'Én vagyok';

  @override
  String get speakerTagPromptClosestVoices => 'Legközelebbi hangok';

  @override
  String get speakerTagPromptRecentPeople => 'Akikkel mostanában beszéltél';

  @override
  String get voiceMatchClose => 'Erős egyezés';

  @override
  String get voiceMatchPossible => 'Lehetséges egyezés';

  @override
  String get voiceMatchWeak => 'Gyenge egyezés';

  @override
  String voiceMatchMeterLabel(String level) {
    return 'Hangegyezés: $level';
  }

  @override
  String get speakerTagPromptHintIdentify => 'A válaszod segít Omi-nak legközelebb felismerni ezt a hangot.';

  @override
  String get speakerTagPromptHintOwner => 'A válaszod csak a lejátszott részletet jelöli meg.';

  @override
  String speakerTagPromptSavedAs(String name) {
    return 'Mentve mint $name';
  }

  @override
  String get speakerTagPromptSavedAsYou => 'Mentve mint te';

  @override
  String get speakerTagPromptIgnoredNote => 'Omi nem kérdez rá többé erre a hangra';

  @override
  String speakerTagPromptLabeledToast(String name) {
    return 'Címke: $name';
  }

  @override
  String get speakerTagPromptLabeledYouToast => 'Címke: te';

  @override
  String get speakerTagPromptNotAPersonToast => 'Megjelölve nem személyként';

  @override
  String get speakerTagPromptRejectedToast => 'Címke eltávolítva';

  @override
  String get whoIsItTitle => 'Ki ez?';

  @override
  String get newPersonEllipsis => 'Új személy…';

  @override
  String addNamedPersonAction(String name) {
    return '„$name” hozzáadása';
  }

  @override
  String get everyoneHeader => 'Mindenki';

  @override
  String speakerSuggestionChip(String name) {
    return '$name?';
  }

  @override
  String get speakerSuggestionAppliesToSpeaker => 'Ennek a beszélőnek minden sorára vonatkozik';

  @override
  String get collapseAction => 'Összecsukás';

  @override
  String get speakerTagPromptNotMeAction => 'Nem én vagyok';

  @override
  String confidenceNextLabels(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Címkézd meg őket még $count beszélgetésben.',
      one: 'Címkézd meg őket még 1 beszélgetésben.',
    );
    return '$_temp0';
  }

  @override
  String siriShortcutsSetupHint(String askPhrase, String questionPhrase) {
    return 'Kapcsolja be az Omi alkalmazást a Parancsikonok → Siri menüben. Mondja ki: „$askPhrase” vagy „$questionPhrase”, majd tegye fel kérdését.';
  }

  @override
  String siriShortcutsSearchHint(String searchPhrase) {
    return ' Elmondhatja azt is: „$searchPhrase for what I did today”.';
  }

  @override
  String get updateOmi => 'Omi frissítése';

  @override
  String updateVersionReady(String version) {
    return '$version verzió készen áll';
  }

  @override
  String updateReadyToast(String version) {
    return 'Omi $version készen áll';
  }

  @override
  String get updateAvailableTitle => 'Frissítés érhető el';

  @override
  String get updateAvailableMessage => 'Elkészült az Omi új verziója, javításokkal és fejlesztésekkel.';

  @override
  String get updateRequiredTitle => 'Frissítés szükséges';

  @override
  String get updateRequiredMessage =>
      'Az Omi ezen verziója már nem támogatott. Frissítsen a felvétel és a szinkronizálás folytatásához.';

  @override
  String get exportingAllData =>
      'Az adatai exportálása folyamatban… Tartsa nyitva az Omi-t; a nagy fiókok több percet is igénybe vehetnek.';

  @override
  String transcriptSpeakerCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count beszélő',
      one: '1 beszélő',
    );
    return '$_temp0';
  }

  @override
  String get autoRemoveSyncedCopiesTitle => 'Szinkronizált másolatok automatikus törlése';

  @override
  String autoRemoveSyncedCopiesDays(int days) {
    return 'A szinkronizált másolatok $days nap után törlődnek';
  }

  @override
  String autoRemoveSyncedCopiesDescription(int days) {
    return 'Törli a helyi másolatokat a szinkronizálás után $days nappal. A felhőbeli másolatok megmaradnak.';
  }

  @override
  String speakerLabelLinesLabeled(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count sor megjelölve',
      one: '1 sor megjelölve',
    );
    return '$_temp0';
  }

  @override
  String speakerLabelVoiceStatus(String state) {
    String _temp0 = intl.Intl.selectLogic(
      state,
      {
        'learned': 'Hang megtanulva',
        'pending': 'Hang tanulása…',
        'disabled': 'A hang mentése ki van kapcsolva',
        'other': 'A hang még nincs megtanulva',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerLabelVoiceDetail(String state, String name) {
    String _temp0 = intl.Intl.selectLogic(
      state,
      {
        'learned': 'Az Omi legközelebb felismeri őt: $name.',
        'pending': 'Ez néhány másodpercig tart.',
        'disabled': 'Kapcsold be a hangok mentését a Beállításokban, hogy az Omi felismerhesse őt: $name.',
        'other': 'Az Ominak több tiszta beszédre van szüksége tőle: $name, és tovább próbálkozik.',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerLabelEarlierMatches(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count korábbi beszélgetésben megtalálható',
      one: '1 korábbi beszélgetésben megtalálható',
    );
    return '$_temp0';
  }

  @override
  String speakerLabelText(String part, String name) {
    String _temp0 = intl.Intl.selectLogic(
      part,
      {
        'likely': 'Valószínű',
        'soundsLike': '$name hangjához hasonlít',
        'notPerson': 'Nem $name',
        'alsoTitle': 'Ő is $name?',
        'alsoBody': 'Az Omi ugyanezt a hangot megtalálta korábbi beszélgetésekben.',
        'confirmed': 'Megerősítetted ezt a címkét',
        'other': 'Áttekintés',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerLabelTalkTime(String duration) {
    return '$duration ebből a hangból';
  }

  @override
  String get findDeviceNoneTitle => 'Nem találtuk meg az Omi-t';

  @override
  String get findDeviceNoneMessage => 'Kapcsold be, és tartsd a telefonod közelében.';

  @override
  String get startupFailedDetails => 'Részletek';

  @override
  String get couldNotLoadApiKeys => 'Nem sikerült betölteni az API-kulcsokat.';

  @override
  String get speakerTagPromptNoAction => 'Nem…';

  @override
  String get diagnosticsRightNow => 'Jelenleg';

  @override
  String get diagnosticsLast7Days => 'Elmúlt 7 nap';

  @override
  String get diagnosticsConnectedFor => 'Csatlakozva';

  @override
  String get diagnosticsVerdictReconnects => 'Magától újracsatlakozik';

  @override
  String diagnosticsVerdictReconnectsDetail(String duration) {
    return 'Rövid kiesések, minden alkalommal kb. $duration alatt visszaáll';
  }

  @override
  String get diagnosticsVerdictNoDrops => 'Ezen a héten nem volt kiesés';

  @override
  String get diagnosticsVerdictTrouble => 'Csatlakozási problémák';

  @override
  String diagnosticsVerdictTroubleDetail(int count) {
    return 'Sikertelen kapcsolatok az elmúlt 24 órában: $count';
  }

  @override
  String get diagnosticsDrops => 'Kiesések';

  @override
  String diagnosticsDropsPerHour(int count) {
    return 'kb. $count óránként';
  }

  @override
  String get diagnosticsLongestGap => 'Leghosszabb kiesés';

  @override
  String diagnosticsSincePairingSummary(int drops, int failed) {
    return 'Párosítás óta: $drops újracsatlakozás, $failed sikertelen csatlakozás.';
  }

  @override
  String diagnosticsLastDuration(String duration) {
    return 'Utolsó $duration';
  }

  @override
  String get chatReplyOffline => 'Nem sikerült csatlakozni. Ellenőrizd a kapcsolatot, és próbáld újra.';

  @override
  String get chatReplyServerError => 'Valami hiba történt a mi oldalunkon. Kérlek, próbáld újra.';

  @override
  String get chatReplyTimeout => 'A válasz túl sokáig tartott. Kérlek, próbáld újra.';

  @override
  String get chatReplyNotSignedIn => 'Nem vagy bejelentkezve. Jelentkezz be, és próbáld újra.';

  @override
  String get chatAppsLoadFailed => 'Nem sikerült betölteni a csevegőalkalmazásokat. Kérlek, próbáld újra.';

  @override
  String get assistantVoiceSettingsTitle => 'Hang';

  @override
  String get assistantVoice => 'Asszisztens hangja';

  @override
  String get voiceSharedAcrossDevices => 'A választott hang megosztott a mobil és az asztali verzió között.';

  @override
  String get readChatRepliesAloud => 'Chatválaszok felolvasása hangosan';

  @override
  String get readChatRepliesAloudDescription => 'Csak akkor szólal meg, ha a Hangválasz engedi.';

  @override
  String get voicePreviewSample => 'Szia, Omi vagyok. Ez az én hangom.';

  @override
  String get peopleStatsIncomplete => 'A számok hiányosak lehetnek.';

  @override
  String get previousDay => 'Előző nap';

  @override
  String get nextDay => 'Következő nap';

  @override
  String noTasksOnDate(Object date) {
    return 'Nincsenek feladatok ezen a napon: $date';
  }

  @override
  String get reprocessingConversationProgress => 'A beszélgetés újrafeldolgozása…';

  @override
  String get conversationReprocessed => 'A beszélgetés frissítve';

  @override
  String get loadingTranscript => 'Átirat betöltése…';

  @override
  String get transcriptLoadFailed => 'Nem sikerült betölteni az átiratot.';

  @override
  String get processingConversationProgress => 'A beszélgetés feldolgozása…';

  @override
  String get conversationProcessingFailedMessage => 'Ezt a beszélgetést nem sikerült feldolgozni.';

  @override
  String get waitForReprocessing => 'Várd meg, amíg az újrafeldolgozás befejeződik.';

  @override
  String get unnamedSpeakerLabel => 'Beszélő';

  @override
  String get unresolvedSpeakersNotice => 'A beszélőcímkék nem biztos, hogy egyeznek a beszélgetés felvételei között.';

  @override
  String get unresolvedSpeakersTitle => 'A beszélőcímkékről';

  @override
  String get unresolvedSpeakersMessage =>
      'Omi nem tudta elkülöníteni a többi hangot a felvételek között. Koppintson egy beszélőcímkére, hogy megnevezze, ki beszél.';

  @override
  String get nameSpeakerTitle => 'Beszélő elnevezése';

  @override
  String get playbackPreparingAudio => 'Hang előkészítése…';

  @override
  String get playbackBackToCurrent => 'Vissza az aktuálishoz';

  @override
  String get playbackAudioUnavailable => 'A hang nem érhető el';

  @override
  String get playbackAudioLoadFailed => 'A hang nem tölthető be';

  @override
  String get playbackAudioNetworkFailed => 'Ellenőrizze a kapcsolatot';

  @override
  String get dismiss => 'Elrejtés';

  @override
  String get showOnLockScreen => 'Megjelenítés a zárolási képernyőn';

  @override
  String get accountDeletionInProgressSignInAgain =>
      'Ez a fiók törlés alatt áll. Jelentkezz be egy másik fiókkal, vagy várj néhány percet, és próbáld újra.';

  @override
  String get onboardingSetupTitle => 'Az Omi beállítása';

  @override
  String get onboardingSetupSubtitle => 'Adj egy pillanatot az Ominak a testreszabásra';

  @override
  String get onboardingSetupStepWorkspace => 'A munkaterületed előkészítése';

  @override
  String get onboardingSetupStepLanguage => 'Az átírás hangolása a nyelvedhez';

  @override
  String get onboardingSetupStepMemory => 'A memóriád beállítása';

  @override
  String get onboardingSetupStepDevices => 'Az eszközeid csatlakoztatása';

  @override
  String get onboardingSetupStepPersonalize => 'Az élményed személyre szabása';

  @override
  String get onboardingRatingPromptTitle => 'Tetszik az Omi?';

  @override
  String get onboardingRatingPromptYes => 'Igen';

  @override
  String get onboardingRatingPromptNo => 'Nem';

  @override
  String get partialRecording => 'Részleges felvétel';

  @override
  String get importTranscriptFiles => 'Átiratfájlok';

  @override
  String get importTranscriptFilesDescription =>
      'Válassz SRT, VTT vagy TXT átiratokat, vagy egy őket tartalmazó ZIP-fájlt';

  @override
  String get importTooManyAttempts => 'Jelenleg túl sok az importálás. Próbálja újra később.';

  @override
  String get importFileTooLarge => 'Ez a fájl túl nagy az importáláshoz.';

  @override
  String get importUnsupportedFileType => 'Ez a fájltípus nem importálható.';

  @override
  String get reviewTitle => 'Áttekintés';

  @override
  String get reviewEntryTitle => 'Kérdések neked';

  @override
  String reviewRemaining(int count) {
    return '$count maradt';
  }

  @override
  String get reviewQuestionSpeaker => 'Ki mondta ezt?';

  @override
  String reviewQuestionSamePerson(String name) {
    return 'Ugyanaz a személy, mint „$name”?';
  }

  @override
  String get reviewSpellingContext => 'A beszélgetés kontextusa';

  @override
  String get reviewQuestionSpelling => 'Hogyan írják ezt?';

  @override
  String get reviewPlayClip => 'Klip lejátszása';

  @override
  String get reviewStopClip => 'Klip leállítása';

  @override
  String get reviewOpenDetailsHint => 'Megnyitja a részleteket';

  @override
  String get reviewAnswerMe => 'Én';

  @override
  String get reviewAnswerOther => 'Egyéb';

  @override
  String get reviewAddTask => 'Feladat hozzáadása';

  @override
  String get reviewAnswerFailed => 'A válaszod mentése nem sikerült. Próbáld újra.';

  @override
  String reviewAnswersConversations(int count) {
    return 'Ez a válasz $count beszélgetést címkéz';
  }

  @override
  String get reviewUnknownSpeaker => 'Ismeretlen beszélő';

  @override
  String get reviewNewPersonName => 'A nevük';

  @override
  String get reviewSomeoneElse => 'Valaki más…';

  @override
  String get reviewConfirm => 'Megerősítés';

  @override
  String reviewConfirmPerson(String name) {
    return '$name megerősítése';
  }

  @override
  String get reviewNotSure => 'Nem tudom';

  @override
  String get reviewOpenConversation => 'Beszélgetés';

  @override
  String get reviewTaskField => 'Feladat';

  @override
  String get reviewDue => 'Határidő';

  @override
  String get reviewNoDate => 'Nincs';

  @override
  String get reviewProject => 'Projekt';

  @override
  String get reviewReasonAlreadyDone => 'Már kész';

  @override
  String get reviewReasonNotMine => 'Nem az enyém';

  @override
  String get reviewReasonNotUseful => 'Nem hasznos';

  @override
  String get reviewYesMerge => 'Igen, egyesítés';

  @override
  String reviewConversationCount(int count) {
    return 'Beszélgetések: $count';
  }

  @override
  String get reviewSpellingCustom => 'Beírom';

  @override
  String get reviewLoadFailed => 'A kérdéseid betöltése nem sikerült.';

  @override
  String get reviewCaughtUpTitle => 'Nincs mire válaszolni';

  @override
  String get reviewCaughtUpBody => 'Az Omi csak akkor kérdez itt, ha szüksége van rád.';

  @override
  String get reviewRecentChanges => 'Legutóbbi módosítások';

  @override
  String get reviewChangeAfter => 'Utána';

  @override
  String get reviewChangeBefore => 'Előtte';

  @override
  String get reviewChangeRemoved => 'Eltávolítva az aktív listáról';

  @override
  String get reviewChangesIntro =>
      'Mit módosított az Omi magától az elmúlt 30 napban. Vond vissza, ami rossznak tűnik.';

  @override
  String get reviewChangeUndone => 'Visszavonva. Az Omi ezt nem fogja magától megismételni.';

  @override
  String get reviewChangeFailed => 'A módosítás frissítése nem sikerült. Próbáld újra.';

  @override
  String get reviewChangesLoadFailed => 'A legutóbbi módosítások betöltése nem sikerült.';

  @override
  String get reviewNoChangesTitle => 'Még nincs módosítás';

  @override
  String get reviewNoChangesBody => 'Amikor az Omi rendezi a jegyzeteidet, a módosítások itt jelennek meg.';

  @override
  String get reviewChangesSectionTerms => 'Nevek és kifejezések';

  @override
  String get reviewChangesSectionTitles => 'Címek és összefoglalók';

  @override
  String get reviewChangesSectionOther => 'Egyéb módosítások';

  @override
  String get reviewChangeUndoAll => 'Összes visszavonása';

  @override
  String get reviewChangeViewConversation => 'Beszélgetés megtekintése';

  @override
  String reviewChangesUndoPartial(int failed, int total) {
    return 'Nem sikerült visszavonni: $failed/$total. Próbáld újra.';
  }

  @override
  String get reviewShowMore => 'Továbbiak';

  @override
  String get entityKeptCurrent => 'Az Omi tartja naprakészen';

  @override
  String get entityNotRight => 'Nem pontos?';

  @override
  String get entityCorrectionTitle => 'Mi nem pontos?';

  @override
  String get entityCorrectionHint => 'Mondd meg az Ominak, mit javítson';

  @override
  String get entityCorrectionSaved => 'Köszönjük. Az Omi kijavítja.';

  @override
  String get entityCorrectionFailed => 'A javítás elküldése nem sikerült. Próbáld újra.';

  @override
  String get entityLoadFailed => 'Az oldal betöltése nem sikerült.';

  @override
  String get entityProject => 'Projekt';

  @override
  String get entityProjects => 'Projektek';

  @override
  String get entityDecisions => 'Döntések';

  @override
  String get entityOpenTasks => 'Nyitott feladatok';

  @override
  String get entityOpenThreads => 'Nyitott témák';

  @override
  String entityWaitingOn(String name) {
    return 'Várakozás rá: $name';
  }

  @override
  String entityDue(String date) {
    return 'Határidő: $date';
  }

  @override
  String get entityWhatOmiKnows => 'Mit tud az Omi';

  @override
  String get entityRecentConversations => 'Legutóbbi beszélgetések';

  @override
  String get tasksNoProject => 'Nincs projekt';

  @override
  String get tasksGroupByProject => 'Csoportosítás projekt szerint';

  @override
  String get tasksGroupByDate => 'Csoportosítás dátum szerint';

  @override
  String get dreamReportTitle => 'Dream-jelentés';

  @override
  String get dreamReportLiveBanner =>
      'A Dream ezeket a módosításokat magától alkalmazza. Bármelyiket visszavonhatod a Legutóbbi módosítások oldalon.';

  @override
  String get dreamReportRunNow => 'Futtatás most';

  @override
  String get dreamReportRunLimit => 'Mára nem maradt kézi futtatás';

  @override
  String get dreamReportRunInProgress => 'Már fut egy menet. Próbáld újra egy perc múlva.';

  @override
  String get dreamReportRunFailed => 'A Dream futtatása nem sikerült. Próbáld újra.';

  @override
  String get dreamReportIdle => 'Még nincs mit átnézni.';

  @override
  String get dreamReportLoadFailed => 'A Dream-jelentés betöltése nem sikerült.';

  @override
  String get dreamReportEmptyTitle => 'Még nem volt futás';

  @override
  String get dreamReportEmptyBody =>
      'A Dream a háttérben lefuttat egy ellenőrző kört, amint új tevékenység gyűlik össze, vagy akárhányszor megérinted a Futtatás most gombot.';

  @override
  String get dreamReportScheduled => 'Ütemezett';

  @override
  String get dreamReportManual => 'Kézi';

  @override
  String dreamReportFailed(String error) {
    return 'Sikertelen ($error)';
  }

  @override
  String get dreamReportTimedOut => 'Elérte az időkorlátot, és leállt';

  @override
  String get dreamReportNothingFound => 'Nincs javítanivaló';

  @override
  String get dreamReportWouldFix => 'Javítana';

  @override
  String get dreamReportFixed => 'Javítva';

  @override
  String get dreamReportWouldAsk => 'Megkérdezne';

  @override
  String get dreamReportWouldSuggestTasks => 'Feladatokat javasolna';

  @override
  String get dreamReportLearnedWords => 'Megtanult szavak';

  @override
  String get dreamReportDeletedItem => 'Törölt elem';

  @override
  String dreamReportRunsLeft(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Ma még $count kézi futtatás maradt',
      one: 'Ma még 1 kézi futtatás maradt',
    );
    return '$_temp0';
  }

  @override
  String dreamReportFound(int fixes, int asks) {
    String _temp0 = intl.Intl.pluralLogic(
      fixes,
      locale: localeName,
      other: '$fixes javítás',
      one: '1 javítás',
    );
    String _temp1 = intl.Intl.pluralLogic(
      asks,
      locale: localeName,
      other: '$asks javaslat',
      one: '1 javaslat',
    );
    return '$_temp0 · $_temp1';
  }

  @override
  String get speakerTagPromptExcerptSaved => 'Válasz mentve ehhez a részlethez.';

  @override
  String get pinPersonDescription =>
      'A kitűzött személyek a Személyek listád tetején maradnak, és a Takarítás nem távolítja el őket.';

  @override
  String get chatAppsProblemFailed => 'Valami hiba történt. Próbáld újra.';

  @override
  String chatAppsIsConnected(String app) {
    return 'A(z) $app csatlakoztatva';
  }

  @override
  String get chatAppsRefreshFailed => 'Nem sikerült frissíteni. Az utoljára látott állapot látható.';

  @override
  String chatAppsReadOnlyBanner(String app) {
    return 'Csak olvasható. Válaszolj Ominak a(z) $app alkalmazásban.';
  }

  @override
  String get chatAppsWaitlistConfirmed => 'Köszönjük. A WhatsApp itt jelenik meg, amint elkészül.';

  @override
  String get chatAppsUseTelegramForNow => 'Egyelőre Telegram használata';

  @override
  String chatAppsCouldNotOpen(String app) {
    return 'Nem sikerült megnyitni: $app. Ellenőrizd, hogy telepítve van-e, és próbáld újra.';
  }

  @override
  String get chatAppsTryPromise => 'Mit ígértem tegnap Samnek?';

  @override
  String get chatAppsDoesSave => 'Elmenti az emlékeket és kezeli a feladataidat';

  @override
  String get chatAppsOnTheList => 'Listán vagy';

  @override
  String get chatAppsNoChatsTitle => 'Még nincsenek csevegések';

  @override
  String chatAppsInChannel(String app) {
    return 'Itt: $app';
  }

  @override
  String get chatAppsConnectTelegramMessage => 'Omi megnyitja a Telegramot egy privát linkkel, amely csak a tiéd.';

  @override
  String get chatAppsOpenMessages => 'Üzenetek megnyitása';

  @override
  String chatAppsDisconnectTitle(String app) {
    return 'Leválasztod a(z) $app alkalmazást?';
  }

  @override
  String get chatAppsPrivateMemoriesSubtitle =>
      'Az egészség, a pénz és minden, amit privátnak jelöltél, kimarad a csevegőalkalmazásokból.';

  @override
  String get chatAppsConnectIMessageMessage =>
      'Küldj Ominak egy üzenetet arról a számról, amelyet használni szeretnél. Az abban lévő kód összekapcsolja a számot a fiókoddal.';

  @override
  String get chatAppsWhatsAppMessage =>
      'Azon dolgozunk, hogy Omi a WhatsAppban is elérhető legyen. Itt jelenik meg, amint elkészül.';

  @override
  String chatAppsNoChatsMessage(String app) {
    return 'Az Omival a(z) $app alkalmazásban folytatott csevegéseid itt jelennek meg.';
  }

  @override
  String get chatAppsViewChats => 'Csevegések megtekintése';

  @override
  String chatAppsDisconnectMessage(String app) {
    return 'Omi nem válaszol többé a(z) $app alkalmazásban, és törli a hozzá tárolt csevegési előzményeket. A(z) $app alkalmazásban már meglévő üzenetek ott maradnak.';
  }

  @override
  String chatAppsReadOnlyFooter(String app) {
    return 'Ezek a csevegések itt csak olvashatók. Válaszolj a(z) $app alkalmazásban.';
  }

  @override
  String get chatAppsAddToContacts => 'Omi hozzáadása a Névjegyekhez';

  @override
  String get chatAppsProPerkContext => 'Omi minden alkalmazásban emlékszik a kontextusra';

  @override
  String get chatAppsWhatsAppMeantime =>
      'A Telegram és az iMessage már most működik, ugyanazokkal az emlékekkel és feladatokkal.';

  @override
  String get chatAppsComingLater => 'Később érkezik';

  @override
  String get chatAppsProblemRateLimited => 'Túl sok próbálkozás. Várj egy percet, és próbáld újra.';

  @override
  String get chatAppsMessage => 'Üzenet';

  @override
  String chatAppsOpenApp(String app) {
    return '$app megnyitása';
  }

  @override
  String get chatAppsTelegramSubtitle => 'Beállítás két koppintással';

  @override
  String get chatAppsLoadFailedTitle => 'Nem sikerült betölteni a csevegőalkalmazásokat';

  @override
  String get chatAppsInsights => 'Omi meglátásai';

  @override
  String chatAppsShowInAppOff(String app) {
    return 'Ki: csak a(z) $app alkalmazásban látod őket.';
  }

  @override
  String get chatAppsProPerkText => 'Írj Ominak Telegramról és iMessage-ből';

  @override
  String get chatAppsVoiceNotesSubtitle => 'Küldj egy hangüzenetet, és Omi válaszol rá.';

  @override
  String get chatAppsPartOfPro => 'A csevegőalkalmazások a Omi Pro részei';

  @override
  String get chatAppsMessagesApp => 'Üzenetek';

  @override
  String get chatAppsTelegramOtherDevice => 'Telegram másik eszközön?';

  @override
  String get chatAppsHeroMessage =>
      'Kérdezz a napodról, mentsd el az emlékeket és kezeld a feladataidat Telegramból vagy iMessage-ből. A csevegéseid abban az alkalmazásban maradnak, amelyet használsz, Omi pedig mindenhol emlékszik, miről beszélgettetek.';

  @override
  String get chatAppsTryRemind => 'Emlékeztess, hogy vasárnap felhívjam anyát';

  @override
  String get chatAppsChannelsTitle => 'Csevegőalkalmazások';

  @override
  String get chatAppsDoesAnswer => 'Válaszol a beszélgetéseiddel és emlékeiddel kapcsolatos kérdésekre';

  @override
  String chatAppsChannelChats(String app) {
    return '$app-csevegések';
  }

  @override
  String get chatAppsIncludedWithPro => 'AZ OMI PRO RÉSZE';

  @override
  String get chatAppsLink => 'Link';

  @override
  String get chatAppsNeverMessagesOthers => 'Soha nem ír üzenetet más embereknek helyetted';

  @override
  String get chatAppsNotConnectedTitle => 'Nincs csatlakoztatva';

  @override
  String get chatAppsTelegramPrivacyNote =>
      'Az Omival folytatott csevegéseidet a Telegram is tárolja. Omi csak neked válaszol, soha másoknak, és bármikor leválaszthatod.';

  @override
  String get chatAppsProblemOffline => 'Offline vagy. Ellenőrizd a kapcsolatot, és próbáld újra.';

  @override
  String get chatAppsIMessageSubtitle => 'Írj Ominak a telefonszámodról';

  @override
  String get chatAppsPrivateMemories => 'Privát emlékek megtartása az alkalmazásban';

  @override
  String get chatAppsConnectTelegramTitle => 'Telegram csatlakoztatása';

  @override
  String get chatAppsInsightsSubtitle => 'Engedd, hogy Omi itt küldjön összefoglalót vagy meglátást.';

  @override
  String get chatAppsTelegramWaiting => 'Várakozás arra, hogy az Indításra koppints a Telegramban…';

  @override
  String get chatAppsEntrySubtitle => 'Beszélgess Omival a mindennap használt alkalmazásaidból.';

  @override
  String chatAppsConnectedAs(String handle) {
    return 'Csatlakoztatva mint $handle';
  }

  @override
  String get chatAppsProPerkSave => 'Mentsd az emlékeket és kezeld a feladatokat közvetlenül a csevegésből';

  @override
  String get chatAppsConnectIMessageTitle => 'Írj Ominak a csatlakozáshoz';

  @override
  String get chatAppsWaitingMessage =>
      'Küldd el az üzenetet az Üzenetek alkalmazásban. Ez a képernyő azonnal frissül, amint Omi megkapja.';

  @override
  String get chatAppsShowInApp => 'Csevegések megjelenítése az Omi alkalmazásban';

  @override
  String get chatAppsCodeExpiredMessage => 'Kérj új kódot, és küldd el az Üzenetek alkalmazásból.';

  @override
  String get chatAppsNoMessages => 'Nincsenek üzenetek';

  @override
  String get chatAppsHeroTitle => 'Csevegj Omival ott, ahol amúgy is csevegsz';

  @override
  String get chatAppsEntryRowSubtitle => 'Telegram, iMessage és más';

  @override
  String chatAppsCodeExpiresIn(String time) {
    return 'A kód lejár: $time';
  }

  @override
  String get chatAppsNotConnectedMessage => 'Ezt a csevegőalkalmazást leválasztották.';

  @override
  String get chatAppsRepliesOnlyNote => 'Omi csak neked válaszol. Soha nem ír elsőként.';

  @override
  String chatAppsDisconnectFooter(String app) {
    return 'A leválasztás törli az előzményeket, amelyeket Omi a(z) $app alkalmazáshoz tárol.';
  }

  @override
  String chatAppsReplyThereAnytime(String app) {
    return 'Írj Ominak a(z) $app alkalmazásban bármikor.';
  }

  @override
  String get chatAppsTryAsking => 'Próbáld ezt megkérdezni';

  @override
  String get chatAppsTelegramStepReturn => 'Gyere vissza ide. Megerősítjük, hogy sikerült.';

  @override
  String get chatAppsDoesFiles => 'Fájlokat, fényképeket és hangüzeneteket küld és fogad';

  @override
  String get chatAppsTryWeek => 'Foglald össze a hetemet három sorban';

  @override
  String chatAppsChannelFooter(String app) {
    return 'A(z) $app csevegéseid a(z) $app alkalmazásban maradnak. Omi így is tudja, miről beszélgettetek az alkalmazásban és a többi csevegőalkalmazásodban.';
  }

  @override
  String get chatAppsWhatsAppTitle => 'Hamarosan jön a WhatsApp';

  @override
  String get chatAppsCodeExpiredTitle => 'Ez a kód lejárt';

  @override
  String get chatAppsProblemUnavailable => 'A csevegőalkalmazások még nem érhetők el a fiókodhoz.';

  @override
  String get chatAppsWhatOmiDoes => 'Mit csinál Omi a csevegőalkalmazásokban';

  @override
  String get chatAppsVoiceNotes => 'Hangüzenetek';

  @override
  String get chatAppsNotAvailableYet => 'Még nem érhető el';

  @override
  String get chatAppsOpenMessagesAgain => 'Üzenetek újranyitása';

  @override
  String chatAppsConnectedOn(String date) {
    return 'Csatlakoztatva: $date';
  }

  @override
  String get chatAppsWaitingTitle => 'Várakozás az üzenetedre';

  @override
  String get chatAppsEntryTitle => 'Csevegés Omival';

  @override
  String get chatAppsTelegramStepOpen => 'Koppints lent a Telegram megnyitása gombra';

  @override
  String get chatAppsShowInAppOn => 'Be: az Omi alkalmazásban csak olvasható csevegésként jelennek meg.';

  @override
  String chatAppsDisconnectChannel(String app) {
    return '$app leválasztása';
  }

  @override
  String get chatAppsTelegramStepStart => 'Koppints az Indítás gombra az Omival folytatott csevegésedben';

  @override
  String get chatAppsLocked => 'Omi Pro szükséges';

  @override
  String chatAppsIMessageBody(String code) {
    return 'Szia Omi, összekapcsolási kód: $code';
  }

  @override
  String chatAppsChatIn(String app) {
    return 'Csevegés itt: $app';
  }

  @override
  String get chatAppsContactsApp => 'Névjegyek';

  @override
  String get chatAppsCodeNote => 'A kód egyszer használható, és 10 perc múlva lejár.';

  @override
  String get chatAppsMoreComing => 'További alkalmazások érkeznek.';

  @override
  String get chatAppsInTheMeantime => 'Addig is';

  @override
  String get chatAppsGetNewCode => 'Új kód kérése';

  @override
  String get chatAppsNotifyMe => 'Értesítést kérek';

  @override
  String get chatAppsPrefilled => 'Előre kitöltve';

  @override
  String chatAppsTextThisTo(String address) {
    return 'Nem nyílt meg? Küldd el ezt erre a számra: $address';
  }

  @override
  String get chatAppsLinkExpired => 'Ez a link lejárt. Koppints a Telegram megnyitása gombra egy újért.';

  @override
  String chatAppsIMessageTo(String address) {
    return 'Címzett: Omi · $address';
  }

  @override
  String get chatAppsOmiPro => 'OMI PRO';

  @override
  String reviewProposalCloseTask(String task) {
    return 'Késznek jelölöd ezt: „$task”?';
  }

  @override
  String reviewProposalRetireTask(String task) {
    return 'Eltávolítod a(z) „$task” feladatot?';
  }

  @override
  String reviewProposalMergePeople(String name, String other) {
    return '„$name” ugyanaz a személy, mint „$other”?';
  }

  @override
  String get reviewProposalMergeMemories => 'Összevonsz két ismétlődő emléket?';

  @override
  String get reviewProposalMemory => 'Frissíted ezt az emléket?';

  @override
  String reviewProposalEntitySummary(String name) {
    return 'Frissíted „$name” összefoglalóját?';
  }

  @override
  String get reviewProposalGeneric => 'Alkalmazod ezt a javasolt javítást?';

  @override
  String get reviewProposalApply => 'Alkalmaz';

  @override
  String get reviewProposalSuggested => 'Javasolt';

  @override
  String get reviewQuestionOutOfDate => 'Ez a kérdés már nem aktuális, ezért semmi sem változott.';

  @override
  String get reviewProposalConflict => 'Ez megváltozott, mióta a Dream javasolta, így semmi sem lett alkalmazva.';

  @override
  String itemLinkListTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count elem',
      one: '1 elem',
      zero: 'Nincsenek elemek',
    );
    return '$_temp0';
  }

  @override
  String get paywallRecommended => 'Ajánlott';

  @override
  String get paywallNoPlans => 'Plans aren\'t available right now. Try again in a minute.';

  @override
  String get paywallOtherPlans => 'Összes csomag megtekintése';

  @override
  String get paywallComparePlans => 'Csomagok megtekintése';

  @override
  String get paywallYourPlan => 'Az Ön csomagja';

  @override
  String get paywallNotNow => 'Most nem';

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
  String get firstCaptureOmi => 'Van Omim';

  @override
  String get firstCapturePhone => 'This Phone';

  @override
  String get firstCaptureWatch => 'Apple Watch';

  @override
  String get firstCaptureConnectTitle => 'Omi csatlakoztatása';

  @override
  String get firstCaptureConnectDescription => 'Párosítsa az Omi-t, és egész nap rögzíti a beszélgetéseit, szabadon.';

  @override
  String get firstCaptureConnect => 'Omi-m csatlakoztatása';

  @override
  String get firstCaptureNoDevice => 'Még nincs Omi-m';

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
      'Ellenőrizd, hogy az Omi fel van-e töltve, és a fénye piros-e. Tartsd a telefonod közelében, és próbáld újra.';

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
  String get paywallOutlineHeadline => 'Soha többé ne maradj le egyetlen szóról sem.';

  @override
  String billingRecurringPrice(String price, String interval) {
    String _temp0 = intl.Intl.selectLogic(
      interval,
      {
        'year': '/év',
        'other': '/hónap',
      },
    );
    return '$price$_temp0';
  }

  @override
  String billingTrialPrice(int days, String price, String interval) {
    String _temp0 = intl.Intl.selectLogic(
      interval,
      {
        'year': '/év',
        'other': '/hónap',
      },
    );
    return '$days nap ingyen, utána $price$_temp0';
  }

  @override
  String get paywallTrialBrand => 'Omi Pro';

  @override
  String get paywallPhoneCallsHeadline => 'Rögzítse telefonhívásait az Omival';

  @override
  String get paywallTrialHeadline => 'Így működik az ingyenes próbaidőszakod.';

  @override
  String get paywallTrialSlideSummariesTitle => 'Unlimited összefoglalók, Pro-val mindig elérhetők';

  @override
  String get paywallTrialSlideSummariesBody =>
      'Minden beszélgetésből tiszta összefoglaló készül a következő lépésekkel, így semmi sem marad ki.';

  @override
  String get paywallTrialSlideTranscriptionTitle => 'Kategóriájában legjobb átírás';

  @override
  String get paywallTrialChipDetails => 'Több részletet rögzít';

  @override
  String get paywallTrialChipSpeakers => 'Megkülönbözteti a beszélőket';

  @override
  String get paywallTrialChipNoise => 'Zajos szobákban is működik';

  @override
  String get paywallTrialChipAccents => 'Kezeli az akcentusokat';

  @override
  String get paywallTrialChipJargon => 'Ismeri a szakzsargont és a neveket';

  @override
  String get paywallTrialSlideSpeakersTitle => 'Beszélők nevei, automatikusan felismerve';

  @override
  String get paywallTrialSlideAskTitle => 'Havi 1000 kérdés, minden beszélgetésről';

  @override
  String get paywallTrialBubbleFollowUp => 'Készíts egy követő e-mailt ebből a megbeszélésből.';

  @override
  String get paywallTrialBubbleConflicts => 'Van valami ellentmondás azzal, amit John mondott kedden?';

  @override
  String get paywallTrialBubbleBlockers => 'Találj bármit, ami lelassíthat minket.';

  @override
  String get paywallTrialSlideAppsTitle => 'Működik a kedvenc alkalmazásaiddal';

  @override
  String get paywallTrialTodayTitle => 'Ma';

  @override
  String get paywallTrialTodayBody => 'Minden fel van oldva a Pro-ban.';

  @override
  String paywallTrialFreeDaysTitle(int days) {
    return '+ $days nap ingyen';
  }

  @override
  String paywallTrialFreeDaysBody(int days) {
    return '$days nap Omi Pro, tőlünk.';
  }

  @override
  String paywallTrialInDaysTitle(int days) {
    return '$days nap múlva';
  }

  @override
  String get paywallTrialEndsBody => 'A próbaidőszak lejár. Terhelésre kerül a számlád, hacsak nem mondod le.';

  @override
  String get paywallTrialFeatureModels => 'A legújabb AI modellek';

  @override
  String get paywallTrialProofLabel => 'Mit mondanak mások';

  @override
  String get paywallTrialFeatureAsk => 'Havi 1000 kérdés az Ominak';

  @override
  String get paywallTrialBilledMonthly => 'Havi számlázás';

  @override
  String get paywallTrialBilledYearly => 'Éves számlázás';

  @override
  String paywallTrialCta(String price) {
    return 'Kezdd el $price-ért';
  }

  @override
  String get paywallTrialCodeHint => 'Van Omi Pro kódod? Add meg a következő képernyőn.';

  @override
  String get paywallTrialCancelNote => 'Bármikor lemondható. Nincsenek díjak, nincsenek büntetések.';

  @override
  String get paywallMonthlyFallbackTitle => 'Még nem állsz készen egy egész évre?';

  @override
  String paywallMonthlyFallbackTrialBody(int days, String price) {
    return 'Kezdd inkább havi csomaggal. Ugyanúgy $days nap ingyen, utána havi $price. Bármikor lemondható.';
  }

  @override
  String get paywallMonthlyFallbackTrialCta => 'Havi csomag kipróbálása ingyen';

  @override
  String paywallTrialStarted(int days) {
    return 'Elindult az Omi Pro $days napos ingyenes próbaverziója.';
  }

  @override
  String get paywallCancelAnytime => 'Bármikor lemondható.';

  @override
  String get connectAnAgent => 'Ügynök csatlakoztatása';

  @override
  String syncCardSyncingAmount(String amount) {
    return '$amount hang szinkronizálása';
  }

  @override
  String get syncCardSyncingTitle => 'Felvételek szinkronizálása';

  @override
  String syncStepDownloadingAmount(String done, String total) {
    return 'Letöltés az Omiról · $done / $total';
  }

  @override
  String syncStepUploadingAmount(String done, String total) {
    return 'Feltöltés · $done / $total';
  }

  @override
  String syncCardReadyAmount(String amount) {
    return '$amount készen áll a szinkronizálásra';
  }

  @override
  String get syncDetailsTitle => 'Szinkronizálás részletei';

  @override
  String get syncDetailsRightNow => 'Jelenleg';

  @override
  String get syncDetailsYourOmi => 'Az Omid';

  @override
  String get syncDetailsTransferSpeed => 'Átviteli sebesség';

  @override
  String get syncDetailsWaitingOnOmi => 'Az Omira vár';

  @override
  String get syncDetailsWaitingOnPhone => 'Ezen a telefonon vár';

  @override
  String get syncDetailsTranscribing => 'Átirat készül';

  @override
  String get syncDetailsAudioFiles => 'Hangfájlok';

  @override
  String get syncDetailsUploadedFilesAwaitingResults => 'Eredményre váró feltöltött fájlok';

  @override
  String get syncDetailsCopy => 'Részletek másolása az ügyfélszolgálatnak';

  @override
  String get chatAppsChannelPlanRequired => 'Elérhető az Omi Pro csomagban';

  @override
  String chatAppsAtCapacity(String app) {
    return 'A(z) $app megtelt';
  }

  @override
  String get chatAppsJoinWaitlist => 'Feliratkozás a várólistára';

  @override
  String get chatAppsOnWaitlist => 'Fent vagy a várólistán';

  @override
  String get chatAppsWaitlistJoined => 'Fent vagy a várólistán. Szólunk, ha lesz hely.';

  @override
  String onboardingActCongratsTitle(String name) {
    return 'Minden kész, $name';
  }

  @override
  String get onboardingActDemoSummary =>
      'Ebéd Sammel, aki júniusban Lisszabonba költözik. Péntekig el akarod küldeni a prezentációt a csapatnak, és hazafelé tejet venni.';

  @override
  String get onboardingActDemoTask1 => 'Péntekig elküldeni a prezentációt a csapatnak';

  @override
  String get onboardingActDemoTask2 => 'Hazafelé tejet venni';

  @override
  String get onboardingActDemoTitle => 'Ebéd Sammel';

  @override
  String get onboardingActDictateBody => 'Mondd a magad módján. A többit az Omi intézi.';

  @override
  String get onboardingActDictateBodyOmi => 'Csak beszélj. Az Omid figyel.';

  @override
  String get onboardingActDictateExample =>
      'Most ebédeltem Sammel, júniusban Lisszabonba költözik! Emlékeztess, hogy péntekig küldjem el a prezentációt a csapatnak, és hazafelé vegyek tejet.';

  @override
  String get onboardingActDictateHint => 'Ha végeztél, koppints a pipára';

  @override
  String get onboardingActDictateTitle => 'Meséld el az Ominak a napod';

  @override
  String get onboardingActIntro => 'Próbáljuk ki az Omit.';

  @override
  String get onboardingActJustNow => 'Épp most';

  @override
  String get onboardingActMicAllow => 'Mikrofon engedélyezése';

  @override
  String get onboardingActMicBody => 'Hogy az Omi halljon, amikor beszélsz hozzá.';

  @override
  String get onboardingActMicFallbackBody => 'Az Omi még nem küld hangot. Egyelőre használd a telefonodat.';

  @override
  String get onboardingActMicTitle => 'Az Ominak kell a mikrofonod';

  @override
  String get onboardingActNoAudioOmi => 'Nem halljuk az Omit. Ellenőrizd, hogy be van-e kapcsolva és közel van-e.';

  @override
  String get onboardingActNoAudioPhone => 'Még nem hallunk. Próbálj kicsit hangosabban beszélni.';

  @override
  String get onboardingActNotesLabel => 'A napod röviden';

  @override
  String get onboardingActPhoneMic => 'Telefon mikrofonja';

  @override
  String get onboardingActRateTitle => 'Tetszik eddig az Omi?';

  @override
  String get onboardingActRemembers => 'Az Omi emlékszik helyetted';

  @override
  String get onboardingActSavedToTasks => 'Mentve a teendőid közé';

  @override
  String get onboardingActTasksLabel => 'Az Omi kiszúrta a teendőidet';

  @override
  String get onboardingActWriting => 'Összefoglalás…';

  @override
  String get onboardingActYourWords => 'Ezt mondtad';

  @override
  String get onboardingConnectOmi => 'Omi csatlakoztatása';

  @override
  String get onboardingConnectTapToConnect => 'Koppints az Omidra a csatlakozáshoz.';

  @override
  String get waitingRoomTitle => 'A kezdéshez szükséged lesz egy Omira';

  @override
  String get waitingRoomBody =>
      'Ez egy kis medál, amit viselsz. A beszélgetéseidből összefoglalókat és feladatokat készít.';

  @override
  String get waitingRoomOrderedTitle => 'Úton van az Omid';

  @override
  String get waitingRoomOrderedBody => 'Ha megérkezik, gyere vissza ide, és csatlakoztasd. Körülbelül egy perc.';

  @override
  String get waitingRoomArrived => 'Megérkezett az Omim';

  @override
  String get waitingRoomStepOrdered => 'Megrendelve';

  @override
  String get waitingRoomTrackOrder => 'Rendelés követése';

  @override
  String get waitingRoomTrackOrderDetail => 'Jelentkezz be azzal az e-mail-címmel, amellyel rendeltél';

  @override
  String get onboardingNoOmiYet => 'Még nincs meg az Omid?';

  @override
  String get onboardingOmiNotOrdered => 'Még nem rendeltem';

  @override
  String get onboardingOmiOrdered => 'Már megrendeltem';

  @override
  String get onboardingPermissionTapToFix => 'Koppints a javításhoz';

  @override
  String get onTheWayTitle => 'Úton';

  @override
  String get onTheWayAlmostReady => 'Majdnem kész';

  @override
  String onTheWayRecordingCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count felvétel',
      one: '1 felvétel',
    );
    return '$_temp0';
  }

  @override
  String get activityEmpty => 'Még nincs tevékenység';

  @override
  String get activityNewSemantics => 'Tevékenység, új elemek';

  @override
  String get activityLoadFailed => 'Nem sikerült betölteni az összes tevékenységet';

  @override
  String get activityNewItem => 'Új';

  @override
  String get activityNeedsAttention => 'Figyelmet igényel';

  @override
  String get activityRetryAll => 'Összes újrapróbálása';

  @override
  String get activityAttentionStorageUnknownTitle => 'A tárhely ellenőrzése nem sikerült';

  @override
  String get activityAttentionStorageSubtitle => 'A felvételek szünetelnek';

  @override
  String get activityAttentionUploadStalledTitle => 'A feltöltés elakadt';

  @override
  String activityAttentionUploadRecordings(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count felvétel várakozik',
      one: '1 felvétel várakozik',
    );
    return '$_temp0';
  }

  @override
  String get attentionRerunNotes => 'Jegyzetek újragenerálása';

  @override
  String get attentionSummaryFailed => 'Ezt a beszélgetést nem sikerült összefoglalni';

  @override
  String get activityAttentionSemantics => 'Tevékenység, figyelmet igényel';

  @override
  String connectAgentLastUsed(String time) {
    return 'Utoljára használva: $time';
  }

  @override
  String get connectAgentDevelopers => 'MCP- és API-kulcsok fejlesztőknek';

  @override
  String get connectAgentLoadFailed => 'Nem sikerült betölteni a kapcsolataidat.';

  @override
  String get connectAgentActionFailed => 'Hiba történt. Próbáld újra.';

  @override
  String get connectChatGptTitle => 'ChatGPT csatlakoztatása';

  @override
  String get connectChatGptStepApprove => 'Koppints a „Csatlakozás” gombra, majd jelentkezz be az Omiba';

  @override
  String get connectChatGptStepSend => 'Küldd el az üzenetet, amit megírtunk neked';

  @override
  String get openChatGpt => 'ChatGPT megnyitása';

  @override
  String get chatGptConnectedEverywhere => 'Csatlakoztatva telefonon és számítógépen';

  @override
  String get tryAskingChatGpt => 'Próbáld megkérdezni a ChatGPT-t';

  @override
  String get tryAskingChatGptFooter => 'Koppints egyre, és a ChatGPT kitöltve nyílik meg vele.';

  @override
  String get chatGptExampleMeetings => 'Mibe egyeztem bele a tegnapi megbeszéléseken?';

  @override
  String get chatGptExampleTasks => 'Készíts a nyitott Omi-feladataimból tervet erre a hétre.';

  @override
  String get chatGptExampleGoals => 'Mit tud az Omi a céljaimról?';

  @override
  String get disconnectChatGpt => 'ChatGPT leválasztása';

  @override
  String get disconnectChatGptQuestion => 'Leválasztod a ChatGPT-t?';

  @override
  String get disconnectChatGptMessage =>
      'A ChatGPT többé nem fogja tudni olvasni az Omi-emlékeidet, -beszélgetéseidet és -feladataidat.';

  @override
  String connectAgentNamed(String name) {
    return '$name csatlakoztatása';
  }

  @override
  String connectAgentKeyCreated(String name) {
    return '„$name” kulcs létrehozva';
  }

  @override
  String get connectAgentPrepareFailed =>
      'Nem sikerült létrehozni a kulcsot. Ellenőrizd a kapcsolatot, és próbáld újra.';

  @override
  String get copyPrompt => 'Prompt másolása';

  @override
  String revokeAgentKeyQuestion(String name) {
    return 'Visszavonod a(z) $name kulcsát?';
  }

  @override
  String revokeAgentKeyMessage(String name) {
    return 'A(z) $name azonnal elveszíti a hozzáférést az Omi-memóriádhoz.';
  }

  @override
  String get reconnect => 'Újracsatlakozás';

  @override
  String get chatGptNeedsReconnect => 'Több hozzáférésre van szükség. Csatlakoztasd újra a javításhoz.';

  @override
  String get summaryNotSummarizedYet => 'Még nincs összefoglalva';

  @override
  String get summaryEmptyStateBody => 'Az Omi áttekintéssé, kulcspontokká és teendőkké alakíthatja ezt a beszélgetést.';

  @override
  String get summaryWithOmi => 'Összefoglalás az Omival';

  @override
  String summaryWithTemplate(String name) {
    return 'Összefoglalás ezzel: $name';
  }

  @override
  String get summaryUseDifferentTemplate => 'Másik sablon használata';

  @override
  String get summaryFromTheTranscript => 'Az átiratból';

  @override
  String get summaryReadFullTranscript => 'Teljes átirat olvasása';

  @override
  String get summarySheetTitle => 'Összefoglalás ezzel:';

  @override
  String get summaryOmiTemplateSubtitle => 'Áttekintés, kulcspontok és teendők';

  @override
  String get summaryYourTemplates => 'Saját sablonok';

  @override
  String get summarySuggestedTemplates => 'Javasolt ehhez a beszélgetéshez';

  @override
  String get summaryBrowseTemplates => 'Sablonok böngészése';

  @override
  String get summaryCreateYourOwn => 'Saját létrehozása';

  @override
  String get summaryUseForNewConversations => 'Legyen ez az alapértelmezett';

  @override
  String get summaryTemplatesLoadFailed => 'Nem sikerült betölteni a sablonjaidat. Az Omi továbbra is működik.';

  @override
  String get summaryNoTemplatesYet => 'Még nem adtál hozzá sablont. Böngéssz közülük, vagy készíts sajátot.';

  @override
  String summarySummarizingWith(String name) {
    return 'Összefoglalás ezzel: $name…';
  }

  @override
  String summaryTemplateFailedTitle(String name) {
    return '$name: nem sikerült befejezni';
  }

  @override
  String get summaryTemplateFailedBody => 'A sablon nem adott vissza összefoglalót ehhez a beszélgetéshez.';

  @override
  String get summaryWithOmiInstead => 'Összefoglalás inkább az Omival';

  @override
  String get summaryBusyTitle => 'Feldolgozás folyamatban';

  @override
  String get summaryBusyBody =>
      'Az Omi már dolgozik ezen a beszélgetésen. Az összefoglaló itt jelenik meg, amikor elkészül.';

  @override
  String get summaryTranscriptionPendingTitle => 'Még nincs átírva';

  @override
  String get summaryTranscriptionPendingBody => 'Az összefoglaló akkor jelenik meg, amikor az átirat elkészül.';

  @override
  String get summaryCheckAgain => 'Újbóli ellenőrzés';

  @override
  String get summaryLimitTitle => 'Elérted az összefoglalók korlátját';

  @override
  String get summaryLimitBody => 'Az elmúlt órában több összefoglalót is újrageneráltál. Próbáld újra később.';

  @override
  String get summaryFailedTitle => 'Nem sikerült összefoglalni';

  @override
  String get summaryProviderQuota => 'Töltsd fel az egyenlegedet az AI-szolgáltatódnál, vagy ellenőrizd a kvótádat.';

  @override
  String get summaryProviderRateLimit => 'Az AI-szolgáltatód korlátozza a kérések gyakoriságát. Próbáld meg később.';

  @override
  String get summaryProviderInvalidKey => 'Frissítsd az AI-szolgáltatód API-kulcsát a beállításokban.';

  @override
  String get summaryFailedBody => 'Hiba történt a beszélgetés összefoglalása közben.';

  @override
  String get noContentToDisplay => 'Nincs megjeleníthető tartalom';

  @override
  String get processingTakingLonger => 'Még folyamatban — ez tovább tart a szokásosnál.';

  @override
  String get onDeviceAtCapTitle => 'Elérte a havi keretet';

  @override
  String get onDeviceAtCapBody =>
      'Az Omi továbbra is rögzít. Válaszd ki, hogyan legyen átírva a hónap hátralévő része.';

  @override
  String onDeviceLiveHoursReturn(String date) {
    return 'A használat $date napján nullázódik.';
  }

  @override
  String get onDeviceTranscribeOnPhone => 'Átírás ezen a telefonon';

  @override
  String get onDeviceIncluded => 'Benne van';

  @override
  String get onDeviceOptionChargingBody => 'A telefon töltése közben fut.';

  @override
  String get onDeviceUpgradeBody => 'Válts Omi Pro-ra a beszélők elkülönítéséhez és a nagyobb pontosságért';

  @override
  String get onDeviceAtCapFooter => 'Egyik esetben sem vész el semmi. Ezt itt módosíthatod: Beállítások › Átírás.';

  @override
  String onDeviceStepOf(int step, int total) {
    return '$step/$total. lépés';
  }

  @override
  String get onDeviceSetupBody =>
      'Az Omi egyszer tölti le a beszédmodellt. Utána a felvételek itt, a helyszínen válnak szöveggé, anélkül hogy beleszámítanának a használatba.';

  @override
  String get onDeviceSpeechModel => 'Beszédmodell';

  @override
  String onDeviceMegabytes(String size) {
    return '$size MB';
  }

  @override
  String onDeviceDownloadingWifi(int percent) {
    return 'Letöltés Wi-Fin · $percent%';
  }

  @override
  String onDeviceDownloadingPercent(int percent) {
    return 'Letöltés · $percent%';
  }

  @override
  String onDeviceTimeLeft(String time) {
    return 'Kb. $time van hátra';
  }

  @override
  String get onDeviceWaitingForWifi => 'Várakozás Wi-Fire';

  @override
  String get onDeviceDownloadFailed => 'A letöltés nem fejeződött be';

  @override
  String get onDeviceModelNotDownloaded => 'Nincs letöltve';

  @override
  String onDeviceModelInstalled(String size) {
    return 'Telepítve · $size';
  }

  @override
  String get onDeviceModelUnsupported => 'Ezen a telefonon még nem érhető el';

  @override
  String get onDeviceSetupKeepRecording => 'A letöltés alatt is folytathatod a rögzítést. Semmi sem vár erre.';

  @override
  String get onDeviceSetupAudioStays => 'A hang a telefonodon marad, amíg át nem írják.';

  @override
  String get onDeviceWifiOnly => 'Letöltés csak Wi-Fin';

  @override
  String get onDeviceDownloadModel => 'Beszédmodell letöltése';

  @override
  String get onDeviceScheduleTitle => 'Átírás ideje';

  @override
  String get onDeviceScheduleHeadline => 'Mikor írjon át az Omi?';

  @override
  String get onDeviceScheduleBody => 'Ezt bármikor módosíthatja.';

  @override
  String get onDeviceScheduleCharging => 'Töltés közben';

  @override
  String get onDeviceScheduleChargingBody =>
      'Az átiratok a töltő csatlakoztatása után jelennek meg, általában éjszaka.';

  @override
  String get onDeviceBatteryAlmostNone => 'Akkumulátor: szinte semmi';

  @override
  String get onDeviceScheduleHours => 'Néhány óránként';

  @override
  String get onDeviceScheduleHoursBody =>
      'Rövid szakaszokban, akkumulátorról pótolja a lemaradást, így az átiratok ritkán késnek néhány óránál többet.';

  @override
  String onDeviceBatteryPerDay(int percent) {
    return 'Akkumulátor: kb. napi $percent%';
  }

  @override
  String get onDeviceScheduleLive => 'Beszéd közben';

  @override
  String get onDeviceScheduleLiveBody => 'Rendszeresen átír, amíg az Omi nyitva van.';

  @override
  String onDeviceBatteryPerHour(int percent) {
    return 'Akkumulátor: kb. $percent% beszélgetésóránként';
  }

  @override
  String onDeviceQueueWaiting(String duration) {
    return '$duration vár átírásra';
  }

  @override
  String get onDeviceQueueChargingBody =>
      'Amint töltőre teszed a telefont, elkészülnek. A rögzítés a szokásos módon folytatódik.';

  @override
  String get onDeviceQueueHoursBody =>
      'Az Omi néhány óránként pótolja a lemaradást. A rögzítés a szokásos módon folytatódik.';

  @override
  String get onDeviceQueueLowBatteryBody =>
      'Töltőre vár, mert alacsony az akkumulátor töltöttsége. A rögzítés a szokásos módon folytatódik.';

  @override
  String get onDeviceTranscribeNow => 'Átírás most';

  @override
  String get onDeviceUsesBattery => 'Akkumulátort használ';

  @override
  String get onDeviceTranscribing => 'Átírás…';

  @override
  String get onDeviceWaitingForCharger => 'Töltőre vár';

  @override
  String get onDeviceWaitingToTranscribe => 'Átírásra vár';

  @override
  String get onDeviceWaitingForSetup => 'Mentve, beállításra vár';

  @override
  String get onDeviceTranscribedOnIphone => 'Átírva ezen az iPhone-on';

  @override
  String get onDeviceTranscribedOnPhone => 'Átírva ezen a telefonon';

  @override
  String get onDeviceTranscribedSummarizedOnIphone => 'Átírva és összefoglalva ezen az iPhone-on';

  @override
  String get onDeviceSummarizedByCloud => 'Összefoglalta: Omi Cloud';

  @override
  String get onDeviceWhyPhoneTitle => 'Miért a telefonodon készült';

  @override
  String get onDeviceWhyLiveHoursUsed => 'Elérte a havi keretet, ezért az Omi a telefonján írta át.';

  @override
  String get onDeviceWhySavingLiveHours => 'Úgy döntött, hogy ezen a telefonon írja át, hogy kímélje a használatot.';

  @override
  String get onDeviceWhySummaryOnPhone => 'Az összefoglaló is ezen az iPhone-on készült.';

  @override
  String get onDeviceWhyNoSummary =>
      'Az eszközön készült átiratokhoz ki vannak kapcsolva az összefoglalók, ezért nincs összefoglaló.';

  @override
  String get onDeviceWhyCloudTitle => 'Miért az Omi Cloud készítette ezt az összefoglalót';

  @override
  String get onDeviceWhyCloudIphone =>
      'Ez az iPhone önállóan nem tud összefoglalni (ehhez iPhone 15 Pro vagy újabb kell). Az átirat a telefonodon készült, és csak a szövegét küldtük el az Ominak összefoglalásra. Nem számít bele a használatba.';

  @override
  String get onDeviceWhyCloudPhone =>
      'Ez a telefon önállóan nem tud összefoglalni. Az átirat a telefonodon készült, és csak a szövegét küldtük el az Ominak összefoglalásra. Nem számít bele a használatba.';

  @override
  String get onDeviceRedoWithCloud => 'Újra az Omi Clouddal';

  @override
  String get onDeviceRedoHint => 'Válts Omi Pro-ra a beszélők elkülönítéséhez és a nagyobb pontosságért';

  @override
  String get onDeviceKeepEverything => 'Az eszközön készült átiratok összefoglalóinak kihagyása';

  @override
  String get onDeviceKeepEverythingSubtitle =>
      'Az eszközön készült átiratokhoz nem készül automatikus összefoglaló. Az Omi továbbra is kaphat hangot élő átíráskor és felhőszinkronizáláskor, szöveget pedig csevegéskor, szerkesztéskor vagy a beállítás kikapcsolása után.';

  @override
  String get onDeviceAfterLiveHours => 'Amikor eléri a keretét';

  @override
  String get onDeviceWhen => 'Mikor';

  @override
  String get onDeviceSummaries => 'Összefoglalók';

  @override
  String get onDeviceSummariesOnIphone => 'Ezen az iPhone-on';

  @override
  String get onDeviceSummariesCloud => 'Omi Clouddal';

  @override
  String get onDeviceSaveLiveHours => 'Mindig ezen a telefonon írja át';

  @override
  String get onDeviceSaveLiveHoursSubtitle => 'Kíméli a használatot. Nincs beszélőfelirat.';

  @override
  String get onDeviceOnThisPhone => 'Ezen a telefonon';

  @override
  String get onDeviceAudioWaiting => 'Telefonon váró hang';

  @override
  String get onDeviceRemoveModel => 'Beszédmodell eltávolítása';

  @override
  String get onDeviceRemoveModelTitle => 'Eltávolítod a beszédmodellt?';

  @override
  String get onDeviceRemoveModelMessage =>
      'A felvételek ezen a telefonon várnak, amíg újra le nem tölti, vagy a használat nullázódik.';

  @override
  String get onDeviceRemove => 'Eltávolítás';

  @override
  String get onDeviceFinishSetupTitle => 'Fejezd be a beállítást az átiratok megtekintéséhez';

  @override
  String get onDeviceFinishSetupBody =>
      'Elérte a havi keretet. Az Omi továbbra is rögzít és ment hangot a telefonján. Töltse le a beszédmodellt, és behozza a lemaradást.';

  @override
  String onDeviceDownloadSize(String size) {
    return '$size letöltés';
  }

  @override
  String get onDeviceUnsupportedBody =>
      'Ez a telefon még nem tudja futtatni a beszédmodellt. A hang mentve marad, amíg a használat nullázódik, vagy amíg nem frissít.';

  @override
  String get onDeviceEntrySubtitle => 'Ha eléri a keretét, írja át ezen a telefonon';

  @override
  String onDeviceMeterLineShort(int percent, String reset) {
    return '$percent% felhasználva · $reset';
  }

  @override
  String onDeviceMeterLineHours(int percent, int hours, String reset) {
    return '$percent% felhasználva · körülbelül $hours óra felvétel maradt · $reset';
  }

  @override
  String get onDeviceGetMoreUsage => 'Szerezzen több használatot';

  @override
  String onDeviceGettingSpeechReady(int percent) {
    return 'A beszéd előkészítése · $percent%';
  }

  @override
  String heldAudioRecordingTitle(String time) {
    return 'Felvétel, $time';
  }

  @override
  String heldAudioRecordingSubtitle(String duration) {
    return '$duration · Átírásra vár';
  }

  @override
  String get heldAudioLiveTitle => 'A felhős átírás szünetel';

  @override
  String get heldAudioLiveBody => 'Elérte a havi keretet. Az Omi továbbra is rögzít.';

  @override
  String heldAudioRecordedSinceLimit(int minutes) {
    return '$minutes perc rögzítve a keret elérése óta';
  }

  @override
  String heldAudioWaiting(String duration) {
    return '$duration várakozik';
  }

  @override
  String heldAudioCardTitle(String duration) {
    return '$duration vár átírásra';
  }

  @override
  String heldAudioAndMore(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'és még $count',
      one: 'és még 1',
    );
    return '$_temp0';
  }

  @override
  String get heldAudioRecovering => 'A várakozó felvételeid átírása folyamatban';

  @override
  String get processingPaused => 'A feldolgozás szünetel. Elérted az e havi keretet.';

  @override
  String get processingStored => 'A felvételeid későbbre el vannak mentve.';

  @override
  String processingEstimate(String duration, String percent) {
    return '$duration, $percent% ennek a hónapnak az idejéből.';
  }

  @override
  String get processingNewestFirst =>
      'Először a legújabb felvételeket dolgozzuk fel a rendelkezésre álló keretig. A többi tovább várakozik.';

  @override
  String get processingProgress => 'A várakozó felvételeid feldolgozása…';

  @override
  String get waitingForTranscriptionAllowance => 'Várakozás az elérhető átírási keretre';

  @override
  String get processingDeferred => 'Feldolgozásra vár';

  @override
  String processingCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count beszélgetés várakozik',
      one: '1 beszélgetés várakozik',
    );
    return '$_temp0';
  }

  @override
  String playbackPartialAudioSaved(String saved, String total) {
    return '$saved / $total hang elmentve';
  }

  @override
  String get activityAttentionLinkStalledSubtitle => 'Az Omi tovább rögzít';

  @override
  String get episodeNow => 'Most';

  @override
  String episodeLiveFor(String duration) {
    return 'Élő · $duration';
  }

  @override
  String episodeMomentsCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count pillanat',
      one: '1 pillanat',
    );
    return '$_temp0';
  }

  @override
  String get episodeMoments => 'Pillanatok';

  @override
  String get episodeFollowUps => 'Következő lépések';

  @override
  String get episodeOpenTranscript => 'Átirat megnyitása';

  @override
  String get episodeSoFar => 'Eddig';

  @override
  String get episodeUpdatedJustNow => 'Épp most frissült · teljes jegyzet a végén';

  @override
  String episodeUpdatedMinutesAgo(int minutes) {
    return '$minutes perce frissült · teljes jegyzet a végén';
  }

  @override
  String get episodeNotesUnavailable => 'A folyamatos jegyzetek nem frissülnek. Egyelőre tekintsd meg az átiratot.';

  @override
  String episodeCaptureFor(String duration) {
    return 'Rögzítés · $duration';
  }

  @override
  String get episodePrevious => 'Előző epizód';

  @override
  String captureChunksPending(int pending) {
    return 'Várakozó részek: $pending';
  }

  @override
  String get episodeNotesSoon => 'A jegyzetek a beszélgetés első perceit követően jelennek meg.';

  @override
  String get episodeWrapUpNow => 'Lezárás most';

  @override
  String get episodeWrapsUpHint => 'Az Omi lezárja, amikor továbblépsz';

  @override
  String episodeTaskCaptured(String text) {
    return 'Feladat észlelve: $text';
  }

  @override
  String episodeReminderCaptured(String text) {
    return 'Emlékeztető észlelve: $text';
  }

  @override
  String episodeTaskSaved(String text) {
    return 'Feladat mentve: $text';
  }

  @override
  String episodeAddingFromOmi(String duration) {
    return '$duration hozzáadása az Omiról';
  }

  @override
  String get episodeListeningNow => 'Most figyel';

  @override
  String get deviceHeardToday => 'Ma hallott';

  @override
  String get deviceToSync => 'szinkronizálandó';

  @override
  String get deviceRightNow => 'Most';

  @override
  String deviceLiveEpisode(String duration) {
    return 'Élő epizód · $duration';
  }

  @override
  String get deviceCatchingUp => 'Felzárkózás';

  @override
  String deviceCatchingUpProgress(int done, int total) {
    return '$done/$total perc';
  }

  @override
  String get deviceControls => 'Vezérlők';

  @override
  String homeBackgroundLine(String items) {
    return 'Továbbá: $items';
  }

  @override
  String get deviceOnboardingPressButtonTitle => 'Nyomd meg az Omi gombját';

  @override
  String get deviceOnboardingPressButtonSubtitle => 'Egy rövid nyomás. Aztán kérdezz bármit.';

  @override
  String get deviceOnboardingAskNowTitle => 'Tedd fel a kérdésed';

  @override
  String get deviceOnboardingAskNowSubtitle => 'Mondd ki hangosan. Az Omi figyel.';

  @override
  String get deviceOnboardingPressAgainHint => 'Kész? Nyomd meg újra a gombot a küldéshez.';

  @override
  String trialUpsellTitle(int days) {
    return 'Próbáld ki az Omi Prót $days napig ingyen';
  }

  @override
  String get trialUpsellCardNote => 'Az indításhoz adj meg egy kártyát. Ma nem fizetsz semmit.';

  @override
  String trialUpsellRenewalTerms(int days) {
    return '$days nap után a fizetős előfizetés az alábbi áron indul, hacsak nem mondod le előtte. Lemondás: Beállítások > Előfizetés és használat.';
  }

  @override
  String trialUpsellClaim(int days) {
    return 'Kérem a $days napos próbát';
  }

  @override
  String settingsUpgradeTrialSubtitle(int days) {
    return 'Indítsd el a $days napos ingyenes próbát';
  }

  @override
  String get pairingPowerOnTitle => 'Kapcsold be az Omi-t';

  @override
  String get pairingPowerOnSubtitle => 'Nyomd meg egyszer a gombot, és tartsd a telefon közelében.';

  @override
  String get walkthroughBackgroundRecordingNote => 'Ennyi. Az Omi a háttérben tovább rögzíti a beszélgetéseidet.';

  @override
  String get noThanks => 'Nem, köszönöm';

  @override
  String get recapInTheBackground => 'A háttérben';

  @override
  String retentionOfferAccept(int percent) {
    return 'Maradj $percent% kedvezménnyel';
  }

  @override
  String retentionOfferBody(String price, int months) {
    return 'Maradj, és fizess havi $price összeget a következő $months hónapban.';
  }

  @override
  String retentionOfferApplied(int percent, int months) {
    return 'Kész. $percent% kedvezmény a következő $months hónapban.';
  }

  @override
  String get othersSpeakerLabel => 'Mások';

  @override
  String get livePreviewListening => 'Listening… words appear here as you speak.';

  @override
  String get livePreviewStarting => 'Starting live preview…';

  @override
  String get openLoopAnswerDone => 'Kész';

  @override
  String get openLoopAnswerRemind => 'Emlékeztessen később';

  @override
  String get openLoopAnswerDrop => 'Eldobás';

  @override
  String get syncRejectionInvalidDate => 'Érvénytelen felvételi dátum';

  @override
  String get syncDeleteKeptUploading => 'Néhány rész még feltöltés alatt van, és meg lett tartva';

  @override
  String get syncRejectionServer => 'A kiszolgáló elutasította';

  @override
  String get syncRejectionTooLarge => 'Túl nagy';

  @override
  String get syncCardUploadsPaused => 'A feltöltések rövid szünetben vannak. Automatikusan folytatódnak.';

  @override
  String episodeContinues(Object title) {
    return '„$title” folytatása';
  }

  @override
  String episodeLiveSince(Object time) {
    return '· $time óta';
  }

  @override
  String get episodeNotesStartWithTranscript => 'A jegyzetek a végleges átirat megérkezésekor indulnak.';

  @override
  String livePreviewBehind(Object duration) {
    return 'A végleges átirat kb. $duration késésben van';
  }

  @override
  String get livePreviewCatchingUp => 'A végleges átirat felzárkózik';

  @override
  String get livePreviewNoEngineBody => 'A szavaid egy-két perccel azután jelennek meg itt, hogy kimondtad őket.';

  @override
  String get livePreviewOnPhoneDivider => 'Épp most, ezen a telefonon';

  @override
  String get livePreviewTurnOnLiveText => 'Élő szöveg bekapcsolása';

  @override
  String get onTheWayUploadsByItself => 'Önmagától feltöltődik. Ahogy megérkezik, úgy készülnek el a beszélgetések.';

  @override
  String get onTheWayUploadsWhenOnline =>
      'Önmagától feltöltődik, amint újra online vagy. Ahogy megérkezik, úgy készülnek el a beszélgetések.';

  @override
  String get onTheWayDayUploading => 'Feltöltés alatt';

  @override
  String get onTheWayDayNext => 'Következik';

  @override
  String get onTheWayDayQueued => 'Várakozik';

  @override
  String get onTheWayNoDate => 'Dátum nélkül';

  @override
  String get onTheWayFootnote =>
      'A sikertelen felvételek a háttérben újra és újra próbálkoznak. Amit nem tudunk átírni, arról automatikusan értesítést kapunk.';

  @override
  String deleteLocalRecordingsWarning(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          '$count felvétel még nincs feltöltve. Ha most törlöd őket, elveszíted őket — hagyd nyitva az alkalmazást a feltöltés befejezéséig.',
      one:
          '1 felvétel még nincs feltöltve. Ha most törlöd, elveszíted — hagyd nyitva az alkalmazást a feltöltés befejezéséig.',
    );
    return '$_temp0';
  }

  @override
  String get deleteConfirmGraceSubtitle => 'Mielőtt távozol, nézd meg, mi történik az adataiddal.';

  @override
  String get deletePauseConfirmation => 'Az Omi szünetel. Bármikor folytathatod a felvételt.';

  @override
  String deleteProcessingKept(int count, int days) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count felvétel feldolgozása még folyamatban van. A fiókodban maradnak még ',
      one: '1 felvétel feldolgozása még folyamatban van. A fiókodban marad még ',
    );
    String _temp1 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: '$days napig.',
      one: '1 napig.',
    );
    return '$_temp0$_temp1';
  }

  @override
  String deleteDataErasedAfterDays(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: 'Emlékeid és beszélgetéseid $days nap múlva törlődnek.',
      one: 'Emlékeid és beszélgetéseid 1 nap múlva törlődnek.',
    );
    return '$_temp0';
  }

  @override
  String get deleteAppsDisconnectImmediately => 'Az alkalmazásaid és integrációid azonnal lecsatlakoznak.';

  @override
  String get deleteSubscriptionImmediately => 'Az előfizetésed azonnal lemondásra kerül.';

  @override
  String get deleteRestoreTitle => 'A fiókod törlése folyamatban van';

  @override
  String get deleteRestoreSubtitle => 'Meggondoltad magad? Állítsd vissza a fiókodat, mielőtt töröljük.';

  @override
  String get deleteRestoreKeepData => 'Állítsd vissza emlékeidet és beszélgetéseidet.';

  @override
  String get deleteRestoreBillingNotice =>
      'Az előfizetésed továbbra is lemondott marad. A visszaállítás után csatlakoztasd újra az alkalmazásokat és integrációkat.';

  @override
  String deleteRestoreDaysRemaining(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: '$days napod maradt a fiókod visszaállítására.',
      one: '1 napod maradt a fiókod visszaállítására.',
    );
    return '$_temp0';
  }

  @override
  String get deleteRestoreButton => 'Fiókom visszaállítása';

  @override
  String get deleteFinishButton => 'Törlés befejezése';

  @override
  String get deleteFinishNowButton => 'Fiókom törlése most';

  @override
  String get deleteFinishNowWarning =>
      'Ezzel véget ér a visszaállítási időszak. Fiókodat és a hozzá tartozó felvételeket véglegesen töröljük.';

  @override
  String get deleteRestoreLessThanDayRemaining => 'Kevesebb mint egy napod maradt a fiókod visszaállítására.';

  @override
  String get deleteFinishNowTitle => 'Törlöd a fiókodat?';

  @override
  String get syncHealthAlerts => 'Szinkronizálási állapotriasztások';

  @override
  String get syncHealthAlertsDescription =>
      'Figyelmeztetés, ha az Omi több mint egy napja nem szinkronizált felvételeket';

  @override
  String get syncStallAlertTitle => 'Az Omi nem szinkronizál';

  @override
  String syncStallAlertBody(int hours) {
    return 'Több mint $hours órája nem szinkronizálódott felvétel az Omidról. Nyisd meg az Omit az eszköz kapcsolatának ellenőrzéséhez.';
  }

  @override
  String get activityAttentionSyncStalledTitle => 'Az Omi nem szinkronizál';

  @override
  String activityAttentionSyncStalledSubtitle(int hours) {
    return 'Több mint $hours órája nem szinkronizálódott felvétel';
  }

  @override
  String get yearlySwitchTitle => 'Váltás éves fizetésre';

  @override
  String yearlySwitchRowSavings(String amount) {
    return 'Évi $amount megtakarítás';
  }

  @override
  String yearlySwitchHomeTitle(String amount) {
    return 'Évi $amount megtakarítás éves fizetéssel';
  }

  @override
  String yearlySwitchFirstYearHeadline(String monthly) {
    return 'Éves: $monthly/hó az első évben';
  }

  @override
  String yearlySwitchFirstYearBilled(String price, String yearly) {
    return 'Éves számlázás: az első év $price, utána évi $yearly';
  }

  @override
  String get yearlySwitchHomeSubtitle => 'Ugyanaz a csomag, évente egyszer fizetve';

  @override
  String get yearlySwitchPlanLabel => 'Csomag';

  @override
  String yearlySwitchPlanValue(String plan, String price) {
    return '$plan, évi $price';
  }

  @override
  String get yearlySwitchFirstYearLabel => 'Első év';

  @override
  String yearlySwitchFirstYearValue(String monthly, String price) {
    return '$monthly/hó, évi $price';
  }

  @override
  String get yearlySwitchDueToday => 'Ma fizetendő';

  @override
  String get yearlySwitchRenews => 'Megújul';

  @override
  String yearlySwitchRenewsAt(String date, String price) {
    return '$date, $price';
  }

  @override
  String get yearlySwitchCreditNote => 'Tartalmazza a hónap hátralévő részének jóváírását.';

  @override
  String get yearlySwitchDeclined => 'A fizetést elutasították. Továbbra is havonta fizet.';

  @override
  String get yearlySwitchFailed => 'A váltás nem sikerült. Továbbra is havonta fizet.';

  @override
  String get yearlySwitchPreviewFailed => 'Nem sikerült betölteni az árat.';

  @override
  String get yearlySwitchUnavailable => 'Az éves fizetés jelenleg nem érhető el az Ön csomagjához.';

  @override
  String get yearlySwitchDoneTitle => 'Mostantól évente fizet';

  @override
  String yearlySwitchDoneBody(String amount, String date) {
    return 'Ma terhelve: $amount. Megújul: $date.';
  }

  @override
  String chatAppsWaitingMessageIn(String app) {
    return 'Küldd el az üzenetet az $app alkalmazásban. Ez a képernyő azonnal frissül, amint Omi megkapja.';
  }

  @override
  String chatAppsCodeExpiredMessageIn(String app) {
    return 'Kérj új kódot, és küldd el az $app alkalmazásból.';
  }

  @override
  String get episodeWritingNotes => 'Jegyzetek írása…';

  @override
  String get homeStepTranscribing => 'Átírás folyamatban…';

  @override
  String get episodeWritingNotesDetail => 'Először befejezzük az átiratot. Elhagyhatod ezt az oldalt.';

  @override
  String episodeCoversUpTo(Object time) {
    return '$time-ig · teljes jegyzetek a végén';
  }

  @override
  String liveTranscribedUpTo(Object time) {
    return 'Átírva eddig: $time';
  }

  @override
  String liveAudioSaved(Object duration) {
    return '$duration mentve';
  }

  @override
  String get liveAudioSavedDetail => 'A beszélők és a végleges átirat feltöltés közben itt jelennek meg.';

  @override
  String get searchNoiseFilter => 'Rövid klipek';

  @override
  String reviewChangeConversationCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count beszélgetés',
      one: '1 beszélgetés',
    );
    return '$_temp0';
  }

  @override
  String reviewChangePlaceCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count helyen',
      one: '1 helyen',
    );
    return '$_temp0';
  }

  @override
  String reviewChangeShowAll(int count) {
    return 'Mind a(z) $count megjelenítése';
  }

  @override
  String get reviewChangeSeeEvidence => 'Bizonyíték megtekintése';

  @override
  String get reviewChangeViewTask => 'Feladat megtekintése';

  @override
  String get dreamReportShadowBanner =>
      'Előnézeti mód: a Dream megmutatja, mit módosítana, de a fiókodban még semmi sem változik.';

  @override
  String dreamReportStats(int records, int tokens) {
    return '$records elem beolvasva · $tokens token';
  }

  @override
  String get dreamReportFeedback => 'Jelentve az Omi csapatnak';

  @override
  String dreamReportPasses(int count, int limit) {
    return '$count/$limit futás ma';
  }

  @override
  String dreamReportQueued(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count módosítás vár',
      one: '1 módosítás vár',
      zero: 'Nincs várakozó módosítás',
    );
    return '$_temp0';
  }

  @override
  String dreamReportDropped(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count régebbi módosítás kihagyva',
      one: '1 régebbi módosítás kihagyva',
    );
    return '$_temp0';
  }

  @override
  String dreamReportPrivacyHeld(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count jelentés visszatartva adatvédelmi okból',
      one: '1 jelentés visszatartva adatvédelmi okból',
    );
    return '$_temp0';
  }

  @override
  String get syncStepLabelDownload => 'Omi → telefon';

  @override
  String get syncStepLabelUpload => 'Feltöltés';

  @override
  String get syncStepLabelTranscribe => 'Átirat';

  @override
  String get syncDetailsForSupport => 'Az ügyfélszolgálatnak';

  @override
  String get episodeOnDeviceNotesFootnote =>
      'A telefonodon készülnek, miközben beszélsz. A teljes jegyzetek a végleges átirattal együtt érkeznek.';

  @override
  String get episodeOnThisPhone => 'Ezen a telefonon';

  @override
  String get livePreviewNoEngineTitle => 'Biztonságosan rögzít';

  @override
  String get onTheWayDetailsForSupport => 'Részletek az ügyfélszolgálatnak';

  @override
  String homeNoiseFoldHidden(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count rövid felvétel elrejtve',
      one: '1 rövid felvétel elrejtve',
    );
    return '$_temp0';
  }

  @override
  String get homeNoiseFoldShow => 'Megjelenítés';

  @override
  String homeNoiseFoldHide(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count rövid felvétel elrejtése',
      one: '1 rövid felvétel elrejtése',
    );
    return '$_temp0';
  }

  @override
  String get speakerWholeRecording => 'Alkalmazás a teljes felvételre';

  @override
  String get speakerSelectionChanged => 'A beszélő megváltozott. Válaszd ki újra a sorokat.';

  @override
  String speakerRenameIssue(String reason) {
    String _temp0 = intl.Intl.selectLogic(
      reason,
      {
        'limit': 'A felvétel túl nagy. Válasszon kevesebb sort egy beszélgetésből.',
        'partial': 'Néhány sort mentettünk. Válassza ki a többit, és próbálja újra.',
        'other': 'Néhány sort mentettünk. Válassza ki a többit, és próbálja újra.',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerRecordingCoverage(String state, int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count sor átnevezve csak az elérhető beszélgetésekben.',
      one: '1 sor átnevezve csak az elérhető beszélgetésekben.',
    );
    String _temp1 = intl.Intl.selectLogic(
      state,
      {
        'scope': 'A hang további sorai (a felvétel lefedettsége nem igazolt)',
        'other': '$_temp0',
      },
    );
    return '$_temp1';
  }

  @override
  String get episodeFinishingUp => 'Befejezés…';

  @override
  String get buildAndShareApp => 'Építsd meg és oszd meg egyedi alkalmazásodat';

  @override
  String get membersAndCounting => '8000+ tag és számuk folyamatosan nő.';

  @override
  String get privacyIntro =>
      'Az Omi-nál elkötelezettek vagyunk az adatvédelem iránt. Ez az oldal lehetővé teszi az adataid tárolásának és felhasználásának szabályozását.';

  @override
  String get dataProtectionDesc =>
      'Az adataid alapértelmezetten erős titkosítással védettek. Tekintsd át a beállításaidat és a jövőbeli adatvédelmi lehetőségeket alább.';

  @override
  String get transcriptionConfig => 'STT szolgáltató beállítása';

  @override
  String get importDataConfig => 'Adatok importálása más forrásokból';

  @override
  String get understandingSubtitle => 'A beszélgetéseidből megértett szavak.';

  @override
  String get rememberingSubtitle => 'Számodra megjegyzett tények és részletek.';

  @override
  String get debugLogsDesc => 'Segít a problémák diagnosztizálásában';

  @override
  String get deleteKnowledgeGraphMessage =>
      'Ez törli az összes származtatott tudásgráf adatot (csomópontok és kapcsolatok). Az eredeti emlékeid biztonságban maradnak. A gráf idővel vagy a következő kérésre újjáépül.';

  @override
  String get deleteKnowledgeGraphDesc => 'Összes csomópont és kapcsolat törlése';

  @override
  String get enhanceTranscriptAccuracyDesc =>
      'Ahogy a modellünk fejlődik, jobb átírási eredményeket tudunk biztosítani a felvételeidhez.';

  @override
  String get bestInClassTranscription => 'Legjobb átírás a kategóriában, zéró beállítással';

  @override
  String get optimizedForConversation => 'Beszélgetésre optimalizált';

  @override
  String get highAccuracy => 'Nagy pontosság';

  @override
  String get privacyFirst => 'Adatvédelem az első';

  @override
  String get keepGoing => 'Csak így tovább, nagyszerűen csinálod';

  @override
  String get personalGrowthJourney => 'Személyes növekedési utazásod AI-val, amely minden szavadra figyel.';

  @override
  String get memoryAllowUse => 'Használat engedélyezése';

  @override
  String get memoryDontUse => 'Ne használd';

  @override
  String get alwaysInContext => 'Mindig a kontextusban';

  @override
  String get firmwareBatteryAbove15 => 'Akkumulátor 15% felett';

  @override
  String get configureSttProvider => 'STT szolgáltató konfigurálása';

  @override
  String get clearAllNodesAndConnections => 'Összes csomópont és kapcsolat törlése';

  @override
  String get welcomeToOmiDescription =>
      'Üdvözöljük az Omi-ban! Az AI társad készen áll, hogy segítsen a beszélgetésekben, feladatokban és még sok másban.';

  @override
  String get conversationsProcessedAutomatically => 'A beszélgetések automatikusan feldolgozásra kerülnek';

  @override
  String get getInsightsInstantly => 'Szerezzen betekintéseket és összefoglalókat azonnal';

  @override
  String get dailyScoreDescription => 'Egy pontszám, amely segít jobban\na végrehajtásra összpontosítani.';

  @override
  String get startConversation => 'Kezdjen el beszélgetni, és hagyja, hogy a varázslat kezdetét vegye';

  @override
  String get wearableAiCompanion => 'Hordható AI társ';

  @override
  String get organizeAndControlMemories => 'Szervezd és irányítsd az emlékezetedet';

  @override
  String get setAllMemoriesToPrivate => 'Minden emlékezet beállítása privát láthatóságra';

  @override
  String get setAllMemoriesToPublic => 'Minden emlékezet beállítása nyilvános láthatóságra';

  @override
  String get selectPreferredLanguageForBestExperience => 'Válassza ki a preferált nyelvét a legjobb Omi élményért';

  @override
  String get enableFeaturesForBestExperience => 'Engedélyezze a funkciókat a legjobb Omi élményért az eszközén.';

  @override
  String get deliveryTimeDescription => 'Mikor kapja meg a napi összefoglalót';

  @override
  String get configureSTTProvider => 'STT szolgáltató konfigurálása';

  @override
  String get setConversationEndDescription => 'Állítsa be, mikor érjenek véget automatikusan a beszélgetések';

  @override
  String get clearNodesDescription => 'Összes csomópont és kapcsolat törlése';

  @override
  String get deleteKnowledgeGraphWarning =>
      'Ez törli az összes származtatott tudásgráf adatot. Az eredeti emlékei biztonságban maradnak.';

  @override
  String get createAndShareYourApp => 'Hozza létre és ossza meg alkalmazását';

  @override
  String get e2eeDescription =>
      'A végpontok közötti titkosítás a magánélet aranystandardja. Ha engedélyezve van, az adatait az eszközén titkosítjuk, mielőtt elküldenénk a szervereinkre. Ez azt jelenti, hogy senki, még az Omi sem férhet hozzá a tartalmához.';

  @override
  String get secureEncryptionDescription =>
      'Az adatait egy Önnek egyedi kulccsal titkosítjuk a szervereink, amelyek a Google Cloudon vannak. Ez azt jelenti, hogy a nyers tartalma senkinek sem hozzáférhető, beleértve az Omi személyzetét vagy a Google-t, közvetlenül az adatbázisból.';

  @override
  String get e2eeCardDescription =>
      'Engedélyezze a maximális biztonságot, ahol csak ön férhet hozzá adataihoz. Érintse meg a további információkért.';

  @override
  String get yourOmiUnleashed => 'Az Omi-ja, szabadjára engedve. Váljon korlátlanná a végtelen lehetőségekért.';

  @override
  String get privacyIntroText =>
      'Az Ominál nagyon komolyan vesszük az adatvédelmet. Átláthatóak szeretnénk lenni az általunk gyűjtött adatokról és azok felhasználásáról. Íme, amit tudnia kell:';

  @override
  String get commitmentText =>
      'Elkötelezettek vagyunk amellett, hogy az általunk gyűjtött adatokat csak arra használjuk, hogy az Omi jobb termék legyen az Ön számára. Adatainak védelme és bizalma kiemelten fontos számunkra.';

  @override
  String get thankYouText =>
      'Köszönjük, hogy az Omi értékes felhasználója. Ha kérdése vagy aggálya van, forduljon hozzánk a team@basedhardware.com címen.';

  @override
  String get knowledgeGraphDeleteDescription =>
      'Ez törli az összes származtatott tudásgráf adatot (csomópontokat és kapcsolatokat). Az eredeti emlékei biztonságban maradnak. A gráf idővel vagy a következő kérésnél újraépül.';

  @override
  String get howPeopleWorks =>
      'Ha létrehoz egy személyt, elmehet egy beszélgetés átiratához, és hozzárendelheti a megfelelő szegmenseket, így az Omi képes lesz felismerni az ő beszédét is!';

  @override
  String get buildAndShareYourCustomApp => 'Építsd és oszd meg egyedi alkalmazásod';

  @override
  String get onboardingChooseYourPreference => 'Válaszd ki a preferenciádat';

  @override
  String get onboardingGrantRequiredAccess => 'Szükséges hozzáférés megadása';

  @override
  String get apiEnvironmentDescription => 'Válassza ki a csatlakozási szervert';

  @override
  String get phoneCallsUpsellFeature4 => 'Hívásai privátok és biztonságosak maradnak';

  @override
  String get omisStorageDesc =>
      'Amikor az Omi nincs csatlakoztatva a telefonjához, a hangot helyileg tárolja a beépített memóriájában. Soha nem veszít el egy felvételt sem.';

  @override
  String get permissionsSetupDescription => 'Engedélyezz néhány jogosultságot, hogy az Omi varázsolhasson.';

  @override
  String get architectSubtitle => 'Haladó AI — ezernyi chat + ügynök automatizáció';

  @override
  String syncCardProgressOf(int current, int total) {
    return '$current / $total';
  }

  @override
  String get newestFirst => 'Legújabbak elöl';

  @override
  String get backgroundModeNote => 'Egyelőre csak Omi eszközökkel működik, és folyamatosan fejlesztjük.';

  @override
  String conversationsNotCapturedCount(int count) {
    return 'Nincs rögzítve ($count)';
  }

  @override
  String get speakerTagPromptSubtitle => 'Gyors ellenőrzés az elmúlt két nap hangjairól';

  @override
  String transcriptionsPendingCount(int count) {
    return 'Függő átiratok $count';
  }

  @override
  String get captureRecoveryBanner => 'Az Omi nem küld hangot — koppintson az újracsatlakozáshoz';

  @override
  String get capturePendantDisconnectedDetail =>
      'A medál elvesztette a kapcsolatot ezzel a telefonnal. Az Omi magától újracsatlakozik, amikor a medál be van kapcsolva és a közelben van. Minden, amit eddig rögzített, biztonságban van.';

  @override
  String get capturePendantDisconnectedShort => 'Az Omi magától újracsatlakozik';

  @override
  String pinPersonSubtitle(String name) {
    return '$name marad a lista elején, és számíthatsz rá a beszélgetéseidben';
  }

  @override
  String get pinPersonHonestLine => 'Az Omi rákérdez, mielőtt hasonló hangokat párosítana.';

  @override
  String speakerTagPromptHintConfirm(String name) {
    return 'Az Igen növeli $name megbízhatóságát.';
  }

  @override
  String get localCopiesSection => 'Helyi másolatok';

  @override
  String get forYou => 'Önnek';

  @override
  String get stopThese => 'Ezek leállítása';

  @override
  String get addToTasks => 'Hozzáadás a feladatokhoz';

  @override
  String get showInTranscript => 'Megjelenítés az átiratban';

  @override
  String tentativeTaskDueDate(String date) {
    return 'Határidő körülbelül: $date';
  }

  @override
  String tentativeTaskDueDateSemantics(String date) {
    return 'Várható határidő: $date';
  }

  @override
  String get openTask => 'Feladat megnyitása';

  @override
  String get completeTask => 'Feladat befejezése';

  @override
  String get reopenTask => 'Feladat újranyitása';

  @override
  String get addingToTasks => 'Hozzáadás a feladatokhoz…';

  @override
  String get taskAddedToTasks => 'Feladat létrehozva';

  @override
  String get completedStatus => 'Befejezve';

  @override
  String get notCompletedStatus => 'Függőben';

  @override
  String get referralAffiliate => 'Partnerprogram';

  @override
  String get referralCampaignTerms =>
      'A barátok 10% kedvezményt kapnak az Omi eszközökre. Az első 2 különböző barát vásárlása 2 hónap Pro-t, a következő 3 különböző barát vásárlása további 3 hónapot ad. Legfeljebb 5 barát, összesen 5 hónap.';

  @override
  String referralMilestone(int months, int count, int target) {
    return '$months hónap Pro · $count/$target vásárlás';
  }

  @override
  String get referralClaim => 'Jutalom igénylése';

  @override
  String referralClaimed(int months) {
    return '$months Pro-hónap igényelve';
  }

  @override
  String get referralRewardPending => 'A jutalom a fizetős előfizetés végéig megmarad.';

  @override
  String get referralCampaignTitle => 'Ajánld az Omit. Szerezz ingyen Pro-t.';

  @override
  String get referralCampaignSubtitle => 'Nekik 10% kedvezmény az Omiból. Neked akár 5 hónap Pro.';

  @override
  String get referralShareInvite => 'Meghívó megosztása';

  @override
  String get referralYourRewards => 'Jutalmaid';

  @override
  String get referralRewardFirstTitle => '2 hónap Pro';

  @override
  String get referralRewardFirstDetail => 'Ha 2 barátod megveszi az Omit';

  @override
  String get referralRewardSecondTitle => 'Még 3 hónap';

  @override
  String get referralRewardSecondDetail => 'Ha még 3 barátod vásárol';

  @override
  String get referralClaimShort => 'Beváltás';

  @override
  String get paymentDeclinedTitle => 'A kártyáját elutasították';

  @override
  String paymentDeclinedMonthlyMessage(String plan, String price) {
    return 'Frissítse a kártyát, vagy kapja vissza a(z) $plan csomagot havi $price áron';
  }

  @override
  String paymentDeclinedAutoMonthlyMessage(String yearly, String date, String monthly, String settings) {
    return 'A(z) $yearly összegű éves fizetésed nem sikerült. $date napján vagy később átállítunk a havi csomagra, havi $monthly áron. Frissítsd a kártyádat, ha az éves csomagnál maradnál, vagy mondd le itt: $settings.';
  }

  @override
  String get monthlyMoveTitle => 'Mostantól a havi csomagot használod';

  @override
  String monthlyMoveMessage(String date, String price, String settings, String email) {
    return '$date napján $price összeget terheltünk, a csomag havonta megújul. Lemondás: $settings. Visszatérítésért írj a(z) $email címre.';
  }

  @override
  String get trialChargeDeclinedMessage => 'Az Omi-csomagja nem indult el. Frissítse a kártyáját a bekapcsoláshoz.';

  @override
  String paymentDeclinedKeepPlanMessage(String plan) {
    return 'Frissítse a kártyát a(z) $plan megtartásához';
  }

  @override
  String paymentDeclinedMessage(Object plan) {
    return 'Frissítse a kártyát a(z) $plan visszaállításához';
  }

  @override
  String get hasLinkedTasksLabel => 'Kapcsolódó feladatokat tartalmaz';

  @override
  String get hasTasksFilter => 'Feladatokkal';

  @override
  String firmwareUpdateNotInstalledMessage(String version) {
    return 'The update didn\'t install. Your pendant is still on $version. Please try again.';
  }

  @override
  String firmwareUpdateNotInstalledCv1Message(String version) {
    return 'A frissítés nem települt. A medál továbbra is működik a jelenlegi firmware-rel ($version). A frissítés újrapróbálása helyett kérjük, fordulj az ügyfélszolgálathoz.';
  }

  @override
  String get firmwareUpdateUnconfirmedMessage =>
      'Couldn\'t confirm the update. Your pendant hasn\'t reconnected yet. Keep it nearby and check its firmware version before trying again.';

  @override
  String get firmwareUpdateUnconfirmedTitle => 'Update Not Confirmed';

  @override
  String get firmwareVerifyingInstallation => 'Confirming installation… This may take up to 3 minutes.';

  @override
  String get monthlySwitchTitle => 'Váltás havi fizetésre';

  @override
  String monthlySwitchPlanValue(String plan, String price) {
    return '$plan, havi $price';
  }

  @override
  String monthlySwitchNote(String yearly) {
    return 'A kifizetetlen $yearly összegű éves díj helyett. Havonta megújul. Bármikor lemondható.';
  }

  @override
  String get monthlySwitchDeclined => 'A fizetést elutasították. A csomagja nem változott.';

  @override
  String get monthlySwitchUnavailable => 'A váltás most nem érhető el. Inkább frissítse a kártyát.';

  @override
  String get monthlySwitchDoneTitle => 'Mostantól havonta fizet';

  @override
  String monthlySwitchDoneBody(String price) {
    return 'Ma kifizetve: $price. Havonta megújul.';
  }

  @override
  String get processingDeleteScopeChanged => 'A feldolgozási lista megváltozott. Ellenőrizd, és próbáld újra.';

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
      other: '$limitString ingyenes perc',
      one: '$limitString ingyenes perc',
    );
    return '$usedString/$_temp0 felhasználva';
  }

  @override
  String freeMinutesResets(String date) {
    return 'Újraindul: $date';
  }

  @override
  String get freeCapBody => 'Az ingyenes felhőalapú átírás szünetel.';

  @override
  String get omiProPlanName => 'Omi Pro';

  @override
  String get freeCapProUnlimited => 'Korlátlan felhőalapú átírás';

  @override
  String get freeCapProAccuracy => 'Legjobb pontosság';

  @override
  String get freeCapProWaiting => 'Átírja a várakozó felvételeidet';

  @override
  String get planChoiceRowTitle => 'Válaszd ki, hogyan folytatódjon az átírás';

  @override
  String get planChoiceRowSubtitle => 'Omi Pro vagy ezen a telefonon';

  @override
  String get freeCapPhoneSubtitle => 'Ingyenes. Bekapcsolva marad, amíg vissza nem váltasz.';

  @override
  String get transcribingOnThisPhone => 'Átírás ezen a telefonon';

  @override
  String get getPro => 'Pro beszerzése';

  @override
  String get unlock => 'Feloldás';

  @override
  String get transcribeWith => 'Átírás ezzel';

  @override
  String get omiCloud => 'Omi felhő';

  @override
  String get thisPhone => 'Ez a telefon';

  @override
  String get onDeviceReady => 'Kész';

  @override
  String cloudMinutesLeft(int left, int limit, String date) {
    return '$left/$limit perc maradt · újraindul: $date';
  }

  @override
  String cloudMinutesAvailable(int minutes) {
    return '$minutes felhőperc érhető el';
  }

  @override
  String get switchBack => 'Visszaváltás';

  @override
  String get setUpThisPhone => 'Telefon beállítása';

  @override
  String get speechRecognition => 'Beszédfelismerés';

  @override
  String get audioStaysOnPhone => 'A hang a telefonodon marad';

  @override
  String onDeviceModelDownloadSize(int size) {
    return '$size MB letöltés';
  }

  @override
  String get downloadNow => 'Letöltés most';

  @override
  String get onWifiLater => 'Később Wi-Fin';

  @override
  String get conversationWritingSummary => 'Összefoglaló írása…';

  @override
  String get onTheWayServerWork => 'A szerver által jelzett munka';

  @override
  String get finishNothingToProcess => 'Még nincs mit feldolgozni.';

  @override
  String get finishStillProcessing => 'Még feldolgozás alatt. Megjelenik a Kezdőlapon.';

  @override
  String get finishBackToHome => 'Vissza a Kezdőlapra';

  @override
  String get conversationSummaryWhenItEnds => 'Összefoglaló, amikor ez a beszélgetés véget ér';

  @override
  String get deviceUploadsWaitingOnServer => 'Feltöltések várakoznak a szerveren';

  @override
  String get syncSectionUploaded => 'Feltöltve';

  @override
  String get deviceUploadsWaitingOnServerSubtitle => 'A hanganyagod biztonságban van az eszközödön vagy telefonodon';

  @override
  String conversationSummaryThrough(String time) {
    return 'Összefoglaló ekkorig: $time';
  }

  @override
  String get conversationRecentTranscript => 'Legutóbbi átirat';

  @override
  String get finishAlreadySaved => 'Már elmentve. A Kezdőlapon találod.';

  @override
  String get finishAudioNotReceived => 'A hanganyag még úton van.';

  @override
  String get finishFailedOffline => 'Nem sikerült. A hanganyagod biztonságban van.';

  @override
  String get finishFailed => 'Nem sikerült. A hanganyagod biztonságban van.';

  @override
  String get micBlockedCannotRecord => 'A felvételhez engedélyezd a mikrofont.';

  @override
  String get couldNotStartRecording => 'Nem sikerült elindítani a felvételt.';

  @override
  String get restorePurchasesFailed => 'Nem sikerült ellenőrizni a csomagodat.';

  @override
  String get firmwareCheckFailed => 'Nem sikerült ellenőrizni a frissítéseket.';

  @override
  String get conversationStillPublic => 'Még mindig linkkel van megosztva.';

  @override
  String get goalSaveFailed => 'Nem sikerült elmenteni a célodat.';

  @override
  String get goalDeleteFailed => 'Nem sikerült törölni. A cél visszaállt.';

  @override
  String get goalsLoadFailed => 'Nem sikerült betölteni a céljaidat.';

  @override
  String get missingTargetEndedRecording => 'Ez a felvétel befejeződött.';

  @override
  String get missingTargetMemory => 'Ez az emlék már nincs meg.';

  @override
  String get missingTargetTask => 'Ez a feladat már nincs meg.';

  @override
  String get missingTargetConversation => 'Nem sikerült megnyitni ezt a beszélgetést.';

  @override
  String get couldNotRefreshConversations => 'Nem sikerült frissíteni.';

  @override
  String get connectDeviceForOfflineSync => 'A szinkronizáláshoz csatlakoztasd az Omit.';

  @override
  String get useDifferentAccountMessage => 'Kijelentkezel, és a telefon Omi-beállításai alaphelyzetbe állnak.';

  @override
  String get rayBanMetaNotFoundAfterSetup => 'A szemüveg nem található. Be van kapcsolva?';

  @override
  String get couldNotMoveTask => 'Nem sikerült áthelyezni a feladatot.';

  @override
  String lockedTasksKept(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Törölve. $count zárolt feladat megmaradt.',
      one: 'Törölve. 1 zárolt feladat megmaradt.',
    );
    return '$_temp0';
  }

  @override
  String get settingNotSaved => 'Nem sikerült menteni a módosítást.';

  @override
  String get couldNotLoadNotificationSettings => 'Nem sikerült betölteni a beállításaidat.';

  @override
  String get waitForOmiToFinish => 'Várd meg, amíg az Omi befejezi.';

  @override
  String get voiceNoteTooShort => 'Túl rövid. Tartsd lenyomva a felvételhez.';

  @override
  String get submitAppMissingFields => 'A beküldéshez adj meg nevet, leírást, képet, kategóriát és képességet.';

  @override
  String get appSetupNotFinished => 'A beállítás még nem fejeződött be.';

  @override
  String get finishNothingKeptTitle => 'Nincs mit megtartani';

  @override
  String get submitAppFinishDetails => 'A beküldéshez fejezd be a fenti képesség- és árazási részleteket.';

  @override
  String get finishNothingNew => 'Még nincs semmi új.';

  @override
  String get takingLongerThanUsual => 'Szokásosnál tovább tart. Hamarosan a Kezdőlapon lesz.';

  @override
  String get couldNotCheckOnIt => 'Nem sikerült ellenőrizni. Próbáld újra.';

  @override
  String get upgradeToOpenThisOne => 'A megnyitásához válts magasabb csomagra.';

  @override
  String get missingTargetConversationGone => 'Ez a beszélgetés törölve lett.';

  @override
  String get cantConnectRightNow => 'Most nem lehet csatlakozni.';

  @override
  String get loadOlderFailed => 'Nem sikerült betölteni a régebbieket. Koppints az újrapróbálkozáshoz.';

  @override
  String listeningWithDuration(String duration) {
    return 'Figyel · $duration';
  }

  @override
  String get conversationLiveNoEdits => 'Módosítás előtt várd meg, míg véget ér.';

  @override
  String get finishedSummaryReady => 'Az összefoglaló kész';

  @override
  String get writingSummaryStatus => 'Összefoglaló írása…';

  @override
  String get stillWorkingOnIt => 'Még dolgozunk rajta.';

  @override
  String get deviceReadyToUse => 'Használatra kész';

  @override
  String get firmwareUpdateFirmwareTooOld =>
      'Az eszköz firmware-e túl régi ehhez a frissítéshez. Az eszköz frissítéséhez kérjen segítséget az ügyfélszolgálattól.';

  @override
  String get firmwareUpdateAppRequired =>
      'Ehhez a firmware-frissítéshez az Omi alkalmazás újabb verziója szükséges. Frissítse az alkalmazást az alkalmazásboltban, majd ellenőrizze újra.';

  @override
  String get quietPayerTitle => '5 napja nincs felvétel';

  @override
  String get quietPayerMessage => 'Nézd meg az Omidat.';

  @override
  String get quietPayerCheck => 'Megnézem';

  @override
  String get playManageSubscription => 'Előfizetés kezelése';

  @override
  String get playBilledByGoogle => 'A számlázás a Google Playen keresztül történik';

  @override
  String get playPurchasePending => 'A fizetés függőben van. Az Omi Pro akkor indul, amikor a Google Play megerősíti.';

  @override
  String get playRestoreOtherSignIn =>
      'Az Omi Pro egy másik fiókhoz tartozik. Jelentkezz be a vásárláshoz használt fiókkal, vagy keresd az ügyfélszolgálatot.';

  @override
  String get playRestoreUnavailable =>
      'Nem sikerült ellenőrizni a vásárlást. Próbáld újra, vagy keresd az ügyfélszolgálatot.';

  @override
  String get playRestoreSwitch => 'Fiókváltás';

  @override
  String get playRestoreSupport => 'Kapcsolatfelvétel az ügyfélszolgálattal';

  @override
  String get playPurchaseOtherAccount => 'Ez a Google Play-vásárlás egy másik Omi-fiókhoz tartozik.';

  @override
  String get playPurchaseNotConfirmed => 'Még nem tudtuk megerősíteni a vásárlást. Automatikusan újrapróbáljuk.';

  @override
  String get playRenewalTerms =>
      'Lemondásig automatikusan megújul a feltüntetett áron. Bármikor kezelheted vagy lemondhatod a Google Playen.';

  @override
  String get playPaidAppUnavailable => 'Androidon nem érhető el';

  @override
  String get pageNotAvailableInApp => 'Ez az oldal nem érhető el az alkalmazásban.';

  @override
  String get shopOrderPlacedCheckEmail => 'A rendelés leadva. A visszaigazolást az e-mailjeidben találod.';

  @override
  String get prepaidCodeOnlyEntry => 'Előre fizetett kód beváltása';

  @override
  String get prepaidCodeOnlyDiscountError => 'Itt csak teljes egészében előre fizetett kódok válthatók be.';

  @override
  String get prepaidCodeEntry => 'Van kódod?';

  @override
  String get prepaidCodeTitle => 'Kód beváltása';

  @override
  String get prepaidCodeFieldHint => 'Add meg a kódodat';

  @override
  String get prepaidCodeRedeem => 'Beváltás';

  @override
  String get prepaidCodeRedeemed => 'Kód beváltva';

  @override
  String prepaidCodeResult(String reason) {
    String _temp0 = intl.Intl.selectLogic(
      reason,
      {
        'invalid': 'Ez a kód érvénytelen. Ellenőrizd, és próbáld újra.',
        'used': 'Ezt a kódot már felhasználták.',
        'expired': 'Ez a kód lejárt.',
        'hasPlan': 'Már van csomagod. A kódodat nem használtuk fel. Váltsd be, amikor a csomagod lejár.',
        'notPrepaid': 'Ez a kód itt nem váltható be. Használd, amikor csomagot választasz.',
        'notEligible': 'Ez a kód ezen a fiókon nem használható.',
        'rateLimited': 'Túl sok próbálkozás. Próbáld újra később.',
        'other': 'Hiba történt. Próbáld újra.',
      },
    );
    return '$_temp0';
  }

  @override
  String get playStripeBilledOnWeb => 'Számlázás az omi.me-n keresztül. Itt bármikor lemondhatod.';

  @override
  String get playStripeBilledOnWebShort => 'Számlázás az omi.me-n keresztül.';

  @override
  String playStripePlanPaused(String plan) {
    return 'A(z) $plan csomagod szünetel.';
  }

  @override
  String get firmwareNewestSupportedForDevice => 'Az eszközödön már a legújabb támogatott firmware-verzió fut';

  @override
  String get firmwareSyncRecordingsFirstTitle => 'Először szinkronizáld a felvételeidet';

  @override
  String get firmwareSyncRecordingsFirstMessage =>
      'Néhány felvétel még az eszközödön van. Várd meg, amíg a telefonodra szinkronizálásuk befejeződik, majd indítsd el a frissítést.';

  @override
  String get deleteFromServerTitle => 'Törlés mindenhonnan?';

  @override
  String get deleteFromServerMessage =>
      'Ez a felvétel fel van töltve, de még nincs átírva. A törlés az Omi szerverein lévő példányt is véglegesen eltávolítja, így soha nem lesz átírva. Ez nem vonható vissza.';

  @override
  String get deletedRecordingAlreadyTranscribed => 'Már át lett írva. Az eltávolításhoz töröld a beszélgetését.';

  @override
  String get deletedRecordingWillBeProcessed =>
      'A felvétel feldolgozása folytatódik. A beszélgetést törölheted, miután megjelent.';

  @override
  String get deleteRecordingKeepsConversation =>
      'Az itteni törlés eltávolítja a másolatot a telefonról. A már átírt felvételekhez tartozó beszélgetések megmaradnak.';

  @override
  String get batteryRestartToRefresh => 'Indítsa újra az Omit a frissítéshez';

  @override
  String get transcriptHoldLineHint => 'Tartsd lenyomva a sort, hogy elnevezd a beszélőt.';

  @override
  String get experimentalDesign => 'Kísérleti dizájn';

  @override
  String get experimentalDesignDescription => 'Próbáld ki az új dizájnt a kiadás előtt.';

  @override
  String get endConversationShort => 'Befejezés';

  @override
  String get storageUploadedTitle => 'Már feltöltve';

  @override
  String get storageUploadedSubtitle => 'Átírva. A telefonon lévő másolat törlésével semmi nem vész el.';

  @override
  String get storageFreeUpSpace => 'Hely felszabadítása';

  @override
  String get storageNotUploadedTitle => 'Még nincs feltöltve';

  @override
  String get storageNotUploadedWarning => 'A törlés véglegesen eltávolítja ezt a hanganyagot.';

  @override
  String get storageDeleteEverything => 'Összes törlése';

  @override
  String storageFreeUpTitle(String duration) {
    return '$duration felszabadítása?';
  }

  @override
  String get storageFreeUpMessage =>
      'Törli a már átírt hanganyag ezen a telefonon tárolt másolatát. A beszélgetéseid megmaradnak.';

  @override
  String get storageDeletePendingMessage =>
      'Ez a hanganyag nincs feltöltve, ezért nem lehet helyreállítani. A törlés alatt a szinkronizálás szünetel.';

  @override
  String storageDeleteAllTitle(String duration) {
    return 'Teljes $duration hanganyag törlése?';
  }

  @override
  String storageDeleteAllMessage(String duration) {
    return 'Ebből $duration nincs feltöltve, és nem lehet helyreállítani. A törlés alatt a szinkronizálás szünetel.';
  }

  @override
  String get storageDeleteAllUploadedMessage =>
      'Törli az összes, ezen a telefonon tárolt felvételt. A beszélgetéseid megmaradnak.';

  @override
  String get storageClearStopping => 'Szinkronizálás leállítása…';

  @override
  String storageClearDeleting(String progress) {
    return 'Törlés… $progress';
  }

  @override
  String get storageClearVerifying => 'Ellenőrzés, mi maradt hátra…';

  @override
  String storageClearDone(String duration) {
    return '$duration törölve';
  }

  @override
  String storageClearPartial(String deleted, String remaining) {
    return '$deleted törölve. $remaining törlése nem sikerült.';
  }

  @override
  String storageClearOmiUnreachable(String duration) {
    return '$duration még az Omi eszközödön van. Csatlakoztasd, és próbáld újra.';
  }

  @override
  String get storageClearFailed => 'A törlés nem sikerült. Próbáld újra.';

  @override
  String get syncDetailsBeingChecked => 'Mentett beszélgetések biztonsági másolatai';

  @override
  String get consentPromisesTitle => 'A beszélgetéseid a tieid maradnak';

  @override
  String get consentPromiseEncrypted => 'Átvitel és tárolás közben is titkosítva.';

  @override
  String get consentPromiseOpenSource => 'Az Omi nyílt forráskódú, így bárki ellenőrizheti, mit csinál.';

  @override
  String get consentPromiseDeleteAnytime => 'Bármikor törölhetsz bármelyik beszélgetést vagy az összes adatodat.';

  @override
  String get consentPromiseNoTraining => 'MI-partnereink nem tanítják a modelljeiket a beszélgetéseiddel.';

  @override
  String get permissionPrimingBlocked => 'Ez ki van kapcsolva a Beállításokban. Használatához kapcsold be ott.';

  @override
  String get permissionPrimingNotificationsTitle => 'Értesülj a teendőidről, amint elkészülnek';

  @override
  String get permissionPrimingNotificationsBody =>
      'Az Omi beszélgetés-összefoglalókat, feladatemlékeztetőket és az alkalmazásaidból érkező válaszokat küld. Ezt bármikor módosíthatod a Beállításokban.';

  @override
  String get permissionPrimingNotificationsCta => 'Értesítések engedélyezése';

  @override
  String get permissionPrimingNotificationsSample => 'Beszélgetés Sammel: 3 elküldendő teendő';

  @override
  String get permissionPrimingLocationTitle => 'Jegyezd meg, hol történtek a dolgok';

  @override
  String get permissionPrimingLocationBody =>
      'Az Omi a helyadataidat használja annak rögzítésére, hol zajlottak a beszélgetések, és arra, hogy a chatben helyi válaszokat adjon (pl. időjárás, közeli helyek) MI és webes keresés segítségével. Ezt bármikor módosíthatod a Beállításokban.';

  @override
  String get permissionPrimingLocationCta => 'Helyhozzáférés engedélyezése';

  @override
  String get permissionPrimingLocationSample => 'Kávé Sammel · Belváros';

  @override
  String get permissionPrimingBackgroundTitle => 'Hagyd, hogy az Omi a háttérben is működjön';

  @override
  String get pairingHavingTrouble => 'Gond van?';

  @override
  String get pairingHoldCloseTitle => 'Tartsd az Omit a telefonod közelében';

  @override
  String get pairingLookingForOmi => 'Omi keresése…';

  @override
  String get pairingConnecting => 'Kapcsolódás…';

  @override
  String get pairingConnected => 'Csatlakoztatva';

  @override
  String get pairingClosedCheckLight => 'Nincs fény? Nyomd meg egyszer a gombot a bekapcsoláshoz.';

  @override
  String get pairingClosedCheckCharge => 'Még mindig nincs fény? Töltsd néhány percig.';

  @override
  String get pairingClosedCheckNear => 'Tartsd az eszközt a telefonod mellé, majd próbáld újra.';

  @override
  String get pairingPickerClosed => 'Nincs eszköz kiválasztva.';

  @override
  String get pairingReadyTitle => 'Az Omi készen áll';

  @override
  String get firstMemoryListeningDevice => 'Hallgatás az Omin keresztül';

  @override
  String get firstMemoryListeningPhone => 'Hallgatás a telefonodon keresztül';

  @override
  String get firstMemoryMicrophoneNeeded => 'Az Ominek szüksége van a mikrofonodra, hogy halljon téged.';

  @override
  String get firstMemoryAllowMicrophone => 'Mikrofon engedélyezése';

  @override
  String get firstMemoryCouldNotStart => 'Az Omi nem tudta elkezdeni a hallgatást. Ezt most kihagyhatod.';

  @override
  String get firstMemoryFreeTalkTitle => 'Mesélj az Ominek a hetedről';

  @override
  String get firstMemoryFreeTalkDevice => 'Csak beszélj. Az Omid már hallgat, nem kell gombot nyomnod.';

  @override
  String get firstMemoryFreeTalkPhone => 'Csak beszélj. Egyelőre az Omi a telefonodon keresztül hallgat.';

  @override
  String get firstMemoryFreeTalkHints => 'Például: min dolgozol, mit csinálsz szívesen, vagy kivel találkozol a héten.';

  @override
  String get firstMemoryTranscriptPlaceholder => 'Beszéd közben itt jelennek meg a szavaid.';

  @override
  String get pairingAddDevice => 'Eszköz hozzáadása';

  @override
  String get pairingAddDeviceHint =>
      'Kapcsold be az eszközt, tartsd a telefonod közelében, majd koppints az Eszköz hozzáadása gombra.';

  @override
  String get pairingLookingForDevice => 'Eszköz keresése…';

  @override
  String get pairingConnectFailed =>
      'Nem sikerült csatlakozni. Ellenőrizd, hogy pirosan világít-e, és a telefonod mellett van-e, vagy válassz másik eszközt.';

  @override
  String get pairingPickerUnavailable => 'Nem sikerült elindítani a csatlakozást. Próbáld újra egy kis idő múlva.';

  @override
  String get pairingSetupFailed =>
      'A beállítás nem fejeződött be. Tartsd az eszközt a telefonod közelében, és próbáld újra.';

  @override
  String get deviceOnboardingSkipStep => 'Lépés kihagyása';

  @override
  String get voiceProfileNotesOnTheWay => 'A jegyzeteid úton vannak a Főoldalra';

  @override
  String get voiceProfileRecordingInProgress =>
      'Az Omi éppen beszélgetést rögzít. Nyisd meg a Kezdőlap tetején, koppints a „Beszélgetés befejezése” gombra, majd térj vissza, hogy megtanítsd az Ominak a hangodat.';

  @override
  String playbackSkipBack(String seconds) {
    return 'Ugrás vissza $seconds másodpercet';
  }

  @override
  String playbackSkipForward(String seconds) {
    return 'Ugrás előre $seconds másodpercet';
  }

  @override
  String speakerTalkTime(String duration) {
    return 'Beszédidő $duration';
  }

  @override
  String speakerClipPlay(String time) {
    return 'Részlet lejátszása itt: $time';
  }

  @override
  String get speakerClipStop => 'Részlet leállítása';

  @override
  String playbackSpeedChange(String speed) {
    return 'Sebesség módosítása erre: $speed';
  }

  @override
  String get deviceCatchUpFromOmi => 'az Omidról';

  @override
  String get deviceNotUploading => 'Nem töltődik fel';

  @override
  String get deviceSafeOnPhone => 'biztonságban ezen a telefonon';

  @override
  String deviceUploadingQueue(String duration) {
    return '$duration feltöltése';
  }

  @override
  String get onTheWayMovingFromOmi =>
      'Hang átvitele az Omidról erre a telefonra. A beszélgetések az átvitel közben egészülnek ki.';

  @override
  String get uploadsNotGoingThrough => 'A feltöltések nem sikerülnek';

  @override
  String uploadsSafeOnPhone(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count felvétel biztonságban van ezen a telefonon. Az Omi automatikusan újra próbálkozik.',
      one: '1 felvétel biztonságban van ezen a telefonon. Az Omi automatikusan újra próbálkozik.',
    );
    return '$_temp0';
  }

  @override
  String get syncDetailsCouldNotUpload => 'Nem sikerült feltölteni';

  @override
  String get localAudioKeepRecent => 'Elmúlt 7 nap';

  @override
  String get localAudioKeepAlways => 'Mindig';

  @override
  String get localAudioKeepRecentSubtitle => 'A legutóbbi beszélgetések azonnal lejátszhatók. Legfeljebb 2 GB.';

  @override
  String get localAudioKeepAlwaysSubtitle => 'Minden felvétel ezen a telefonon marad.';

  @override
  String get syncCardNoNewRecordings => 'Nincs új szinkronizálandó felvétel';

  @override
  String get deviceAlsoCatchingUp => 'átvitel az Omidról';

  @override
  String localAudioKeepDays(int days) {
    return '$days nap';
  }

  @override
  String get localAudioKeepUntilDeleted => 'Törlésig';

  @override
  String get localAudioKeepCurrentSubtitle => 'Ez a jelenlegi beállításod. Módosításhoz válassz egy lehetőséget alább.';

  @override
  String get localAudioKeepRecentConfirmTitle => 'Csak az elmúlt 7 napot tartsuk meg?';

  @override
  String get localAudioKeepRecentConfirmMessage =>
      'A 7 napnál régebbi hangfelvételek törlődnek erről a telefonról. A beszélgetéseid megmaradnak, és az Omi felhőben tárolt hangjai is ott maradnak.';

  @override
  String get localAudioKeepRecentConfirmAction => 'Régebbi hangfelvételek törlése';

  @override
  String homeLockedTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count felvétel várakozik',
      one: '1 felvétel várakozik',
    );
    return '$_temp0';
  }

  @override
  String get homeLockedSubtitle => 'Biztonságban tárolva · olvasáshoz oldd fel';

  @override
  String get homeLockedSubtitleNoPlans => 'Biztonságban · a feldolgozás szünetel';

  @override
  String homeOlderNotesTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count régebbi jegyzet',
      one: '1 régebbi jegyzet',
    );
    return '$_temp0';
  }

  @override
  String get homeOlderNotesSubtitle => '30 napnál régebbi · nincs törölve';

  @override
  String get olderNotesTitle => '30 napnál régebbi';

  @override
  String get olderNotesPlan =>
      'Az ingyenes csomag az elmúlt 30 nap jegyzeteit mutatja. A Pro újra megmutatja a régebbieket.';

  @override
  String get freeHistoryNoticeTitle => 'A régebbi jegyzetekhez Pro kell majd';

  @override
  String freeHistoryNoticeBody(String date, int days, String page) {
    return 'Kezdőnap: $date. Ettől kezdve az ingyenes csomag az elmúlt $days nap jegyzeteit mutatja. A régebbi jegyzetek rejtve lesznek, nem törlődnek. A Pro újra megmutatja mindet. Bármikor exportálhatsz mindent a Beállításokban, itt: $page.';
  }

  @override
  String olderNotesSafe(String page) {
    return 'Semmi sem törlődött. Mindent exportálhatsz a Beállításokban, itt: $page.';
  }

  @override
  String get homeTakingLonger => 'Szokásosnál tovább tart';

  @override
  String get homeFinishingOpensWhenReady => 'Megnyílik, amint elkészül';

  @override
  String get activityOnThisPhone => 'Ezen a telefonon';

  @override
  String activityUnlinkedRecordings(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          'Nem tudtuk megállapítani, hogy melyik fiókkal készült $count felvétel ezen a telefonon. A felvételek a telefonon maradnak.',
      many:
          'Nem tudtuk megállapítani, hogy melyik fiókkal készült $count felvétel ezen a telefonon. A felvételek a telefonon maradnak.',
      few:
          'Nem tudtuk megállapítani, hogy melyik fiókkal készült $count felvétel ezen a telefonon. A felvételek a telefonon maradnak.',
      one:
          'Nem tudtuk megállapítani, hogy melyik fiókkal készült $count felvétel ezen a telefonon. A felvétel a telefonon marad.',
    );
    return '$_temp0';
  }

  @override
  String activityOnThisPhoneSummary(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count felvétel, csak ezen a telefonon tárolva',
      one: '1 felvétel, csak ezen a telefonon tárolva',
    );
    return '$_temp0';
  }

  @override
  String get activityTranscribeAll => 'Összes felvétel átírása';

  @override
  String homeRowCouldNotFinish(String title) {
    return 'Nem sikerült befejezni: „$title”';
  }

  @override
  String get homeRowCouldNotFinishUntitled => 'Nem sikerült befejezni egy beszélgetést';

  @override
  String get homeRecordingCouldNotSend => 'Nem sikerült elküldeni egy felvételt';

  @override
  String get cancelCheckMyOmi => 'Omim ellenőrzése';

  @override
  String get firstMemoryKeepTalking => 'Beszélj tovább…';

  @override
  String get firstMemoryGotYourVoice => 'Felismertük a hangod';

  @override
  String paywallTrialPerMonth(String price) {
    return '$price/hó';
  }

  @override
  String paywallTrialSavePercent(int percent) {
    return 'Takaríts meg $percent%-ot';
  }

  @override
  String get deviceOnboardingEndConversationSaved => 'Mentve. Új beszélgetés indult.';

  @override
  String get deviceOnboardingDoubleTapMute => 'Némítás / Feloldás';

  @override
  String get pairingWakeStepPress => 'Tartsd nyomva a gombot, amíg az Omi rezegni nem kezd.';

  @override
  String get pairingWakeStepLight =>
      'Keresd a piros fényt, amely folyamatosan világíthat vagy villoghat. A piros fény azt jelenti, hogy az eszköz be van kapcsolva és párosításra kész. Már pirosan világít? Akkor készen állsz.';

  @override
  String get pairingWakeStepClose => 'Tartsd a telefonod mellett, majd koppints a Folytatás gombra.';

  @override
  String get pairingChooseDifferentDevice => 'Másik eszköz választása';

  @override
  String get pairingStillConnecting =>
      'Még mindig csatlakozik… Ellenőrizd, hogy pirosan világít-e, és közvetlenül a telefonod mellett van-e.';

  @override
  String get pairingSwitchingDevice => 'A kapcsolat bontása…';

  @override
  String get pairingHelpTitle => 'Segítség a párosításhoz';

  @override
  String get pairingHelpLightTitle => 'Mit jelent a fény';

  @override
  String get pairingHelpLightRed => 'Piros: bekapcsolva, párosításra kész';

  @override
  String get pairingHelpLightBlinking => 'Villogó piros: bekapcsolva, és arra vár, hogy a telefon beállítsa az óráját';

  @override
  String get pairingHelpLightBlue => 'Kék: csatlakoztatva a telefonodhoz';

  @override
  String get pairingHelpLightOff =>
      'Nem világít: ki van kapcsolva, vagy lemerült az akkumulátor. Töltsd néhány percig.';

  @override
  String get pairingHelpPowerTitle => 'Be- és kikapcsolás';

  @override
  String get pairingHelpTurnOn => 'Bekapcsolás: tartsd nyomva a gombot, amíg az Omi rezegni nem kezd.';

  @override
  String get pairingHelpTurnOff => 'Kikapcsolás: tartsd nyomva a gombot 3 másodpercig.';

  @override
  String get pairingHelpWaitAfterOff => 'Most kapcsoltad ki? Várj néhány másodpercet, mielőtt újra bekapcsolod.';

  @override
  String get pairingHelpStillTitle => 'Még mindig nem csatlakozik?';

  @override
  String get pairingHelpKeepClose => 'Tartsd az Omit közvetlenül a telefonod mellett, bekapcsolt Bluetooth-szal.';

  @override
  String get pairingHelpRestart => 'Kapcsold ki, majd be az Omit, és próbáld újra.';

  @override
  String get pairingHelpOtherDevices => 'Másik eszközt használsz? Nézd meg az összes támogatott eszközt';

  @override
  String get connectClaudeTitle => 'Claude csatlakoztatása';

  @override
  String get connectClaudeStepCopy => 'Lemásoljuk az Omi szerverhivatkozását';

  @override
  String get connectClaudeStepAdd => 'Illeszd be egy egyéni csatlakozóba';

  @override
  String get connectClaudeStepApprove => 'Koppints a Hozzáadás, majd a Csatlakozás gombra, és jelentkezz be az Omiba';

  @override
  String get connectClaudeStepRoutine => 'Add meg az Omi nevet, és illeszd be, amit kimásoltunk';

  @override
  String get connectClaudeStepApi => 'Koppints az API, majd a Létrehozás gombra';

  @override
  String get connectClaudeStepToken => 'Másold ki a tokent, gyere vissza, és illeszd be';

  @override
  String get connectClaudePasteEmpty => 'Nincs mit beilleszteni. Előbb másold ki a Claude-ban.';

  @override
  String get connectClaudeTokenMissing => 'Ez nem a token. Másold ki a Claude-ban, és illeszd be ide.';

  @override
  String get connectClaudeRejected =>
      'A Claude nem fogadta el ezt a tokent. Hozz létre újat a Claude-ban, és illeszd be.';

  @override
  String get connectClaudeStepLink => 'Koppints a Kész gombra, másold ki az API-linket, gyere vissza, és illeszd be';

  @override
  String get connectClaudeLinkMissing => 'Ez nem az API-link. Másold ki a Claude-ban, és illeszd be ide.';

  @override
  String get connectClaudeOpen => 'Hivatkozás másolása és Claude megnyitása';

  @override
  String get disconnectClaude => 'Claude leválasztása';

  @override
  String get disconnectClaudeQuestion => 'Leválasztod a Claude-ot?';

  @override
  String get disconnectClaudeMessage =>
      'A Claude ezután nem fér hozzá az Omi-emlékeidhez, beszélgetéseidhez és feladataidhoz.';

  @override
  String connectClaudeClientIdHint(String clientId) {
    return 'Ha a Claude OAuth Client ID-t kér, add meg ezt: $clientId, a Client Secret mezőt pedig hagyd üresen.';
  }

  @override
  String get connectAiPromptGearHint =>
      'Bármikor csatlakoztasd a ChatGPT-t, a Claude-ot vagy az ügynökeidet a Beállításokban.';

  @override
  String get recapNotifyTitle => 'Elkészült a napi összefoglalód';

  @override
  String get recapNotifyBody =>
      'Az Omi összefoglalja a napodat: a legfontosabb eseményeket, döntéseket és feladatokat. Kapcsold be az értesítéseket, hogy minden összefoglalót azonnal megkapj, amint elkészült.';

  @override
  String get recapNotifyAllow => 'Értesítések bekapcsolása';

  @override
  String get livePreviewLiveTextReason => 'Nézd, ahogy a szavaid megjelennek beszéd közben.';

  @override
  String paywallTrialFirstChargeOn(String date) {
    return 'Ha ma kezded, az első terhelés kb. $date';
  }

  @override
  String get storageDeleteFromPhone => 'Törlés erről a telefonról';

  @override
  String get storageDeleteFromOmi => 'Törlés az Omi eszközödről';

  @override
  String storageDeletePhoneTitle(String duration) {
    return '$duration törlése erről a telefonról?';
  }

  @override
  String storageDeleteOmiTitle(String duration) {
    return '$duration törlése az Omi eszközödről?';
  }

  @override
  String get pairingYourDevices => 'Eszközeid';

  @override
  String get pairingYourDevicesHint => 'Koppints arra az eszközre, amelyet csatlakoztatni szeretnél.';

  @override
  String get pairingDeviceNearby => 'Közelben';

  @override
  String get pairingDeviceNotNearby => 'Nincs a közelben';

  @override
  String get pairingDeviceChecking => 'Ellenőrzés…';

  @override
  String get pairingDeviceCurrent => 'Jelenlegi eszköz';

  @override
  String get pairingDeviceCouldNotConnect => 'Nem sikerült csatlakozni';

  @override
  String get pairingDeviceOptions => 'További eszközlehetőségek';

  @override
  String get pairingRemoveDevice => 'Eltávolítás az Omiból';

  @override
  String get pairingRemoveDeviceFailed =>
      'Nem sikerült eltávolítani ezt az eszközt. Próbáld újra, vagy távolítsd el itt: Beállítások > Omi > Kiegészítők.';

  @override
  String get pairingPairNewDevice => 'Új eszköz párosítása';

  @override
  String get pairingNewDeviceHint =>
      'Már csatlakoztattad korábban? Válaszd ki fent. Új eszköz esetén kapcsold be, és tartsd a telefonod közelében.';

  @override
  String get voiceSetupTitle => 'Tanítsd meg Ominek a hangok felismerését';

  @override
  String voiceSetupProgress(int done, int total) {
    return '$done/$total kész';
  }

  @override
  String get voiceSetupReadyTitle => 'A hangfelismerés be van kapcsolva';

  @override
  String voiceSetupReadyCount(int count, int total) {
    return 'Az Omi által felismert hangok: $count/$total';
  }

  @override
  String get voiceSetupOwnVoice => 'A hangod';

  @override
  String get voiceSetupOwnVoiceDone => 'Omi felismeri a hangodat';

  @override
  String get voiceSetupOwnVoiceTodo => 'Így Omi nem téveszt össze senki mással';

  @override
  String get voiceSetupCloudAudio => 'Felhőbeli hang';

  @override
  String get voiceSetupCloudAudioDone => 'A felvételek mentésre kerülnek, hogy Omi tanulhasson belőlük';

  @override
  String get voiceSetupCloudAudioTodo => 'Omi a mentett felvételekből tanulja meg az egyes hangokat';

  @override
  String get voiceSetupRemember => 'Jegyezd meg azoknak a hangját, akiket megnevezel';

  @override
  String get voiceSetupRememberDone => 'Omi rövid hangmintát őriz meg minden megnevezett személyről';

  @override
  String get voiceSetupRememberTodo => 'Omi rövid hangmintát őriz meg, amikor megnevezel valakit';

  @override
  String get voiceSetupTurnOn => 'Bekapcsolás';

  @override
  String get voiceSetupTeach => 'Tanítsd Omit';

  @override
  String voiceBlockerRememberDetail(String name) {
    return 'Kapcsold be, hogy Omi legközelebb felismerje $name hangját.';
  }

  @override
  String get voiceBlockerCloudTitle => 'A felhőbeli hang ki van kapcsolva';

  @override
  String voiceBlockerCloudDetail(String name) {
    return 'Omi a mentett felvételekből tanulja meg a hangokat. Kapcsold be a felhőbeli hangot, hogy felismerje $name hangját.';
  }

  @override
  String get voiceNotSaved => 'A hang nem lett mentve';

  @override
  String get personVoiceSection => 'Hang';

  @override
  String personVoiceRecognized(String name) {
    return 'Omi felismeri $name hangját';
  }

  @override
  String personVoiceLearning(String name) {
    return 'Omi éppen $name hangját tanulja…';
  }

  @override
  String get personVoiceNoSample => 'Még nincs hangminta';

  @override
  String personVoiceNoSampleDetail(String name) {
    return 'Jelöld meg a $name nevű személyt egy beszélgetésben, és Omi megőriz róla egy rövid hangmintát.';
  }

  @override
  String personVoiceNeedsSeconds(int seconds, String name) {
    return 'Még körülbelül $seconds s tiszta beszéd $name részéről elég lesz.';
  }

  @override
  String confidenceNextVoiceSetup(String name) {
    return 'Ominak $name hangmintájára is szüksége van. Előbb fejezd be a hang beállítását a Személyek oldalon.';
  }

  @override
  String confidenceNextVoiceLabel(String name) {
    return 'Ominak $name hangmintájára is szüksége van. Nevezd meg egy beszélgetésben.';
  }

  @override
  String peopleDeletePartial(int deleted, int total) {
    return 'Nem sikerült mindenkit törölni: $deleted/$total törölve. Próbáld újra a többivel.';
  }

  @override
  String get voiceProfileEndToTeach =>
      'Omi éppen egy beszélgetést rögzít. Fejezd be, és Omi a szokásos módon menti, majd figyelni kezdi a hangodat.';

  @override
  String get voiceProfileEndAndTeach => 'Beszélgetés befejezése és tanítás';

  @override
  String get voiceProfileOmiPaused => 'Az Omi szünetel. Folytasd a felvételt, hogy megtanítsd az Ominak a hangodat.';

  @override
  String get voiceProfileCouldNotResume => 'Nem sikerült folytatni a felvételt. Próbáld újra.';

  @override
  String get voiceProfileCouldNotEnd => 'Nem sikerült befejezni a beszélgetést. Próbáld újra.';

  @override
  String get voiceSetupReadyEmpty => 'Nevezz meg valakit egy beszélgetésben, és Omi megtanulja felismerni a hangját';

  @override
  String get storageOnThisPhone => 'Ezen a telefonon';

  @override
  String get storageOnYourOmi => 'Az Omi eszközödön';

  @override
  String storageOnPhoneAndOmi(String phone, String device) {
    return 'Ezen a telefonon $phone · Az Omi eszközödön $device';
  }

  @override
  String storageDeletePendingTitle(String duration) {
    return '$duration hanganyag törlése?';
  }

  @override
  String phoneKeptAudioTitle(String duration) {
    return '$duration a telefonodon';
  }

  @override
  String get phoneKeptAudioSubtitle =>
      'Az Omi ezt a telefonodon tartotta. A telefonod töltés közben ingyenesen átiratozza.';

  @override
  String get phoneKeptAudioTranscribing => 'Átírás ezen a telefonon…';

  @override
  String get phoneKeptAudioSettingUp => 'Telefonos átírás előkészítése';

  @override
  String get phoneKeptAudioWaitingForWifi => 'Csatlakozz Wi-Fi-hez a telefonos átírás beállításához';

  @override
  String get phoneKeptAudioUnsupported =>
      'Ez a telefon nem tud átiratot készíteni az eszközön. Frissíts Omi Pro-ra a felhőben történő átirathoz.';

  @override
  String get processOnPhoneNow => 'Átirat készítése ezen a telefonon';

  @override
  String get useThisMonthsMinutes => 'E havi percek felhasználása';

  @override
  String get phoneKeptUploadStarted => 'Feltöltés e havi percekkel';

  @override
  String cloudHeldAudioTitle(String duration) {
    return '$duration várakozik';
  }

  @override
  String get heldAudioWaitingTitle => 'Feldolgozásra vár';

  @override
  String get heldAudioWaitingStatus => 'Feldolgozásra vár';

  @override
  String get heldAudioKeptNotice => 'Elmentve a telefonodon. A szervereinken 60 napig tárolva marad.';

  @override
  String get heldAudioUpgradeToProcess => 'Frissíts az azonnali feldolgozásért';

  @override
  String get cloudHeldAudioBody => 'Az azonnali feldolgozás e havi perceket használ, a legújabb felvételekkel kezdve.';

  @override
  String get cloudHeldAudioProcessing => 'Feldolgozás';

  @override
  String heldProcessStarted(String duration) {
    return '$duration feldolgozása';
  }

  @override
  String heldProcessPartial(String processed, String left) {
    return '$processed feldolgozása. $left nem fért bele az e havi percekbe.';
  }

  @override
  String get heldProcessNoMinutes => 'Nem maradt több perc erre a hónapra';

  @override
  String get heldProcessNothingWaiting => 'Nincs feldolgozásra váró felvétel';

  @override
  String get onDeviceChargingOnly => 'Letöltés csak töltés közben';

  @override
  String get onDeviceModelChoice => 'Modell';

  @override
  String get onDeviceModelChoiceBody =>
      'A modellek különböző nyelveket támogatnak. Csak a használt modell töltődik le.';

  @override
  String get onDeviceModelAuto => 'Automatikus';

  @override
  String onDeviceModelAutoValue(String model) {
    return 'Automatikus ($model)';
  }

  @override
  String onDeviceModelAutoBody(String model) {
    return 'A modellt a leiratozás nyelve alapján választja ki. Nálad a $model modell van használatban.';
  }

  @override
  String get onDeviceModelParakeetBody =>
      '25 európai nyelv, köztük az angol, a spanyol, a francia, a német, az olasz, a portugál, a lengyel, a holland, az orosz és az ukrán.';

  @override
  String get onDeviceModelSenseVoiceBody => 'Kínai, kantoni, japán, koreai és angol.';

  @override
  String get onDeviceModelWhisperSmallBody =>
      'Közel 100 nyelv. Akkor használd, ha a többi modell nem támogatja a nyelvedet.';

  @override
  String get onDeviceModelWhisperBaseBody => 'Közel 100 nyelv. Kisebb és gyorsabb, de kevésbé pontos.';

  @override
  String get onDeviceModelLowMemory =>
      'Ezen a telefonon kevesebb mint 6 GB memória van, ezért a nagyobb modellek helyett a Whisper base modellt használja.';

  @override
  String get onDeviceModelSwitchTitle => 'Beszédmodell váltása?';

  @override
  String onDeviceModelSwitchMessage(String model, String size) {
    return 'A jelenlegi modell törlődik erről a telefonról, és letöltődik a(z) $model ($size) modell.';
  }

  @override
  String get onDeviceModelSwitch => 'Váltás';

  @override
  String get firmwareBatteryNeedsCharger =>
      'A frissítéshez helyezze az Omi eszközt a töltőjére. Az akkumulátor kijelzett értéke elavult lehet.';

  @override
  String get pairingDeviceStillConnecting => 'Még csatlakozik · tartsd a telefonod közelében';

  @override
  String get pairingDeviceTapToRetry => 'Koppints az újrapróbáláshoz';

  @override
  String get pairingStopConnecting => 'Csatlakozás leállítása';

  @override
  String pairingNotNearbyCount(int count) {
    return 'Nincs a közelben ($count)';
  }

  @override
  String get recapRecordedTitle => 'Rögzítve';

  @override
  String get recapRecordedExplainer => 'Az összefoglaló beszélgetéseiben rögzített beszéd.';

  @override
  String get recapScreenTimeTitle => 'Képernyőidő';

  @override
  String get recapScreenTimeExplainer => 'Az Omi for Macből. Az 5 percnél hosszabb szünetek nem számítanak bele.';

  @override
  String get recapNoMemories => 'Nincsenek új emlékek ebben az összefoglalóban.';

  @override
  String get recapNoTasks => 'Nincsenek új feladatok ebben az összefoglalóban.';

  @override
  String get newOwnerOfferTitle => 'Mielőtt elmész';

  @override
  String get newOwnerOfferSubtitle => 'Szerezd meg az Omi Pro első évét egyszeri, új tulajdonosoknak szóló áron.';

  @override
  String get newOwnerOfferPeriod => 'az első évre';

  @override
  String newOwnerOfferThen(String regular) {
    return 'Utána $regular/év. Bármikor lemondható.';
  }

  @override
  String newOwnerOfferEnds(String date) {
    return 'Az ajánlat vége: $date';
  }

  @override
  String get newOwnerOfferCta => 'Kérem az ajánlatot';

  @override
  String newOwnerOfferFinePrint(String price, String regular) {
    return 'Ma $price kerül terhelésre. Megújul $regular/év áron, hacsak nem mondod le: Beállítások > Előfizetés és használat.';
  }

  @override
  String newOwnerOfferRowMinutesMeta(String price, String date) {
    return 'A Pro első éve $price áron, eddig: $date';
  }

  @override
  String get newOwnerOfferLastDayTitle => 'Utolsó nap az új tulajdonosi áron';

  @override
  String newOwnerOfferLastDayMeta(String price, String date) {
    return 'A Pro első éve $price áron, az ajánlat vége: $date';
  }

  @override
  String get connectAgentAdd => 'Ügynök hozzáadása';

  @override
  String get connectAgentAddTitle => 'Ügynök hozzáadása';

  @override
  String get connectAgentAddHint => 'Claude Code, Codex, a segédem…';

  @override
  String get connectAgentAddNameEmpty => 'Adj meg egy nevet az ügynöknek.';

  @override
  String connectAgentAddNameTooLong(int max) {
    return 'Használj legfeljebb $max karaktert.';
  }

  @override
  String get connectAgentAddNameReserved => 'Olyan nevet használj, amelynek nem része a „(Omi app)”.';

  @override
  String connectAgentAddNameTaken(String name) {
    return 'Már csatlakoztattál egy $name nevű ügynököt. Inkább nyisd meg a listáról.';
  }

  @override
  String get connectAgentKeyCopiedNote =>
      'Kulcs másolva. Csak az ügynöked titkos széfjébe illeszd be, majd töröld a vágólap tartalmát.';

  @override
  String get connectAgentCopyKeyQuestion => 'Maga a kulcs másolása?';

  @override
  String connectAgentCopyKeyMessage(String name) {
    return 'Bárki, aki birtokolja ezt a kulcsot, elolvashatja az Omi-emlékeidet és a beszélgetéseidet, amíg vissza nem vonod. Csak a(z) $name titkos széfjébe illeszd be, soha ne chatbe.';
  }

  @override
  String get connectAgentCopyKey => 'Kulcs másolása';

  @override
  String get connectAgentKeyWhat => 'Kulcs';

  @override
  String disconnectAgentQuestion(String name) {
    return 'Kapcsolatbontás: $name?';
  }

  @override
  String get connectMuseStepPrompt => 'Illeszd be a promptot a Muse-ba';

  @override
  String get connectMuseStepClientId => 'Add meg az Omi ügyfélazonosítóját';

  @override
  String get connectMuseStepApprove => 'Nyisd meg a linket és jelentkezz be az Omiba';

  @override
  String get connectMuseCopyClientId => 'Ügyfélazonosító másolása';

  @override
  String get connectMuseClientIdWhat => 'Ügyfélazonosító';

  @override
  String get homeAgentCardTitle => 'Csatlakoztasd a már használt AI-eszközeidet az Omihoz';

  @override
  String get onboardingAiToolsTitle => 'Melyik MI-t használod?';

  @override
  String get onboardingAiToolsOther => 'Egyéb';

  @override
  String get moreAgents => 'További ügynökök';

  @override
  String get moreApps => 'További alkalmazások';

  @override
  String get connectAgentAgents => 'Ügynökök';

  @override
  String get connectAgentWaitingToConnect => 'Kapcsolódásra vár';

  @override
  String get connectAgentLinkOnce => 'A link csak egyszer működik, és 1 óra múlva lejár.';

  @override
  String get connectAgentNewLinkShort => 'Új link';

  @override
  String get onboardingAiToolsNone => 'Nem használok AI-eszközöket';

  @override
  String get onboardingAiToolsPick => 'Válassz egyet, hogy csatlakoztasd az Omihoz.';

  @override
  String get deviceLinkNotConnected => 'Nincs csatlakoztatva';

  @override
  String deviceLinkNotConnectedSince(String time) {
    return '$time óta nincs csatlakoztatva';
  }

  @override
  String deviceLinkNotNearby(String device) {
    return '$device nincs a közelben';
  }

  @override
  String get deviceLinkNotNearbyHint => 'Hozd közelebb, vagy ellenőrizd, hogy fel van-e töltve';

  @override
  String get yourDaysTitle => 'Napjaid';

  @override
  String get yourDaysPreviousWeek => 'Előző hét';

  @override
  String get yourDaysNextWeek => 'Következő hét';

  @override
  String get yourDaysPreviousMonth => 'Előző hónap';

  @override
  String get yourDaysNextMonth => 'Következő hónap';

  @override
  String get yourDaysLoadFailed => 'Nem sikerült betölteni a napjaidat';

  @override
  String get yourDaysCountsPartial => 'Előfordulhat, hogy néhány beszélgetés hiányzik ezekből a számadatokból';

  @override
  String get yourDaysAskAboutWeek => 'Kérdezz erről a hétről';

  @override
  String get yourDaysTodaySoFar => 'Ma eddig';

  @override
  String yourDaysRecapTonight(String time) {
    return 'összefoglaló ma este $time-kor';
  }

  @override
  String get yourDaysNoRecapYet => 'Még nincs összefoglaló';

  @override
  String get yourDaysWriteRecap => 'Összefoglaló írása';

  @override
  String get yourDaysWriting => 'Írás…';

  @override
  String get yourDaysNothingRecorded => 'Nem készült felvétel';

  @override
  String get yourDaysLight => 'Kevés';

  @override
  String get yourDaysBusy => 'Sok';

  @override
  String yourDaysDayCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count nap',
      one: '1 nap',
    );
    return '$_temp0';
  }

  @override
  String get yourDaysSummarize => 'Ezen napok összefoglalása';

  @override
  String get yourDaysAsk => 'Kérdezz róluk';

  @override
  String get yourDaysSeeConversations => 'Beszélgetések megtekintése';

  @override
  String yourDaysSummarizePrompt(String range) {
    return 'Foglald össze a napjaimat ($range): mi történt, mit döntöttem el, és mi maradt még nyitva.';
  }

  @override
  String get activityLogTitle => 'Tevékenységnapló';

  @override
  String get activityLogChangesTitle => 'Omi által végrehajtott módosítások';

  @override
  String get activityLogHistoryTitle => 'Feldolgozási előzmények';

  @override
  String get activityLogHistoryEmpty => 'Nincs megjeleníthető elem';

  @override
  String get activityLogAllChanges => 'Összes módosítás';

  @override
  String activityLogTidiedPeople(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Rendbe tett $count személyt',
      one: 'Rendbe tett 1 személyt',
    );
    return '$_temp0';
  }

  @override
  String activityLogChangedMemories(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Frissített $count emléket',
      one: 'Frissített 1 emléket',
    );
    return '$_temp0';
  }

  @override
  String activityLogChangedTasks(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Frissített $count feladatot',
      one: 'Frissített 1 feladatot',
    );
    return '$_temp0';
  }

  @override
  String activityLogFixedTerms(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Kijavított $count helyesírást',
      one: 'Kijavított 1 helyesírást',
    );
    return '$_temp0';
  }

  @override
  String activityLogChangedConversations(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Frissített $count beszélgetést',
      one: 'Frissített 1 beszélgetést',
    );
    return '$_temp0';
  }

  @override
  String activityLogMadeChanges(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Végrehajtott $count módosítást',
      one: 'Végrehajtott 1 módosítást',
    );
    return '$_temp0';
  }

  @override
  String dayPageRecordingAt(String time) {
    return 'Felvétel · $time';
  }

  @override
  String dayPageDreamPeople(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'A Dream $count személyt rendbe tett',
      one: 'A Dream 1 személyt rendbe tett',
    );
    return '$_temp0';
  }

  @override
  String dayPageDreamChanges(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'A Dream $count módosítást hajtott végre',
      one: 'A Dream 1 módosítást hajtott végre',
    );
    return '$_temp0';
  }

  @override
  String phoneOnlyCardTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count felvétel csak ezen a telefonon',
      one: '1 felvétel csak ezen a telefonon',
    );
    return '$_temp0';
  }

  @override
  String phoneOnlySendBefore(String date) {
    return 'Elküldés $date előtt';
  }

  @override
  String get phoneOnlyTapToTryAgain => 'Koppints az újrapróbálkozáshoz';

  @override
  String get phoneOnlyRecordingPaused => 'Felvétel szünetel';

  @override
  String get phoneOnlySheetTitle => 'Csak ezen a telefonon';

  @override
  String get phoneOnlySheetBody => 'Az Omi legfeljebb 60 napos hanganyagot tud átírni.';

  @override
  String phoneOnlyDaysLeft(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count nap maradt',
      one: '1 nap maradt',
      zero: 'Utolsó nap',
    );
    return '$_temp0';
  }

  @override
  String get phoneOnlyTranscribeAll => 'Összes átírása';

  @override
  String get phoneOnlyTranscribeBoth => 'Mindkettő átírása';

  @override
  String get phoneOnlyRemindLater => 'Emlékeztess 3 nap múlva';

  @override
  String get phoneOnlySaveAudio => 'Hang mentése';

  @override
  String get phoneOnlySaveAll => 'Összes mentése';

  @override
  String get phoneOnlySaveFailed => 'A hang mentése sikertelen.';

  @override
  String get phoneOnlyTooOld => 'Túl régi az átíráshoz';

  @override
  String get yourDaysAskWeekDraft => 'Foglald össze ezt a hetet';

  @override
  String get yourDaysAskDaysDraft => 'Foglald össze ezeket a napokat';

  @override
  String activityLogMoreChanges(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '+$count további',
      one: '+1 további',
    );
    return '$_temp0';
  }

  @override
  String get connectAgentIntroTitle => 'Kapcsold össze az Omit az AI-ügynökeiddel';

  @override
  String get onboardingAiToolsMemoryTitle => 'Adj memóriát az AI-dnak';

  @override
  String get onboardingAgentExample1 => 'Priya csütörtökig kéri a Halvorsen-számlát. Előkészítsem?';

  @override
  String get onboardingAgentExample2 => 'Marcus kedd 10-re kéri az árazási hívást. Küldjek meghívót?';

  @override
  String get onboardingAgentExample3 => 'Dana szerint a hosszabbítás a bevezetés javításán múlik. Írjak választ?';

  @override
  String get onboardingAgentExample4 => 'Lena szerint Asheville-ben lesz a csapatprogram. Átfoglaljam a szállást?';

  @override
  String get onboardingAgentExample5 => 'Joonnak az Acme-hívás előtt kell a biztonsági kérdőív. Nekilássak?';

  @override
  String get onboardingAgentExample6 =>
      'Ines szerint a vezetőség bevétel helyett lemorzsolódási adatokat kér. Átdolgozzam?';

  @override
  String get onboardingAgentExample7 => 'Tom szerdára tette a négyszemköztit. Előtte kéri az ütemterv vázlatát.';

  @override
  String get onboardingAgentExample8 => 'Kenji 14-éig öt jelöltre szűkítené az interjúlistát. Állítsam össze?';

  @override
  String get onboardingAgentExample9 => 'A hívás utánra ígértél választ Bennek a próba árazásáról. Írjak vázlatot?';

  @override
  String get onboardingAgentExample10 => 'Rosa csapata a hétfői egyeztetés előtt írásban kéri az átállási tervet.';

  @override
  String get onboardingAgentExample11 => 'Mia szülinapja szombaton lesz. Említett egy kék dzsekit. Megkeressem?';

  @override
  String get onboardingAgentExample12 => 'A nagyi júniusban lesz 90. Emlékeztesselek, hogy azon a héten felhívd?';

  @override
  String get onboardingAgentExample13 => 'Jonah a piros robotépítő készletet kéri szülinapjára. Keressek egyet?';

  @override
  String get onboardingAgentExample14 => 'Keiko fellépése csütörtökön 18-kor lesz. Áttegyem a 18 órás hívásod?';

  @override
  String get onboardingAgentExample15 => 'Ravi testvére pénteken jön. Adjak vacsoraötleteket négy főre?';

  @override
  String get onboardingAgentExample16 => '14-én lesz az évfordulótok. Mondtad, hogy Maren lemezjátszót szeretne.';

  @override
  String get onboardingAgentExample17 => 'Hana elkérte a kovászod receptjét. Elküldjem neki?';

  @override
  String get onboardingAgentExample18 => 'Anyukád áprilisban lesz 60. Elkezdjem tervezni a kiotói utat?';

  @override
  String get onboardingAgentExample19 => 'Megígérted Noornak az íd ünnepi fotókat. Megosszam őket most?';

  @override
  String get onboardingAgentExample20 => 'Dev pénteken 9:40-kor száll le. Mondtad, hogy érte mész. Beírjam?';

  @override
  String get onboardingAgentExample21 => 'A vízszerelő kedden 8 és 12 között jön. Foglaljam le a délelőttöt?';

  @override
  String get onboardingAgentExample22 => 'A szerelő szerint a fék márciusig esedékes, 640 dollárért. Emlékeztesselek?';

  @override
  String get onboardingAgentExample23 =>
      'Okafor tanárnő szerint hétfőig kell leadni a kirándulási lapot. Emlékeztesselek?';

  @override
  String get onboardingAgentExample24 => 'A bérbeadó febr. 1-től 1850 dollárt kér. Megnézzem az értesítés dátumát?';

  @override
  String get onboardingAgentExample25 => 'Mondtad, hogy elfogyott a tojás és a zabtej. Felírjam mindkettőt?';

  @override
  String get onboardingAgentExample26 => 'Az ügyintéző szerint májusban lejár az útleveled. Indítsam a megújítást?';

  @override
  String get onboardingAgentExample27 =>
      'A zongoraóra csütörtökönként 16:15-re kerül. Igazítsam hozzá, mikor mész Mayáért?';

  @override
  String get onboardingAgentExample28 =>
      'Az állatorvos szerint Biscuit oltása márc. 3-án esedékes. Foglaljak időpontot?';

  @override
  String get onboardingAgentExample29 => 'Az engedélyiroda péntekenként 16-kor zár. Inkább csütörtökön mennél?';

  @override
  String get onboardingAgentExample30 => 'A könyvelőd jan. 31-ig kéri a bizonylatokat. Hozzak létre nekik mappát?';

  @override
  String get onboardingAgentExample31 => 'Mondtad, hogy portugálul tanulnál. Szánjunk rá napi 10 percet?';

  @override
  String get onboardingAgentExample32 => 'A Fifth Avenue-i ramenéttermet tartod a legjobbnak a városban. Elmentettem.';

  @override
  String get onboardingAgentExample33 => 'Ezen a héten háromszor említetted a maratont. Készítsek edzéstervet?';

  @override
  String get onboardingAgentExample34 => 'Hárman ajánlották ugyanazt a könyvet Kiotóról. Az olvasólistádra tettem.';

  @override
  String get onboardingAgentExample35 => 'Mondtad, hogy visszahívod apukádat. Foglaljak rá vasárnap 20 percet?';

  @override
  String get onboardingAgentExample36 => 'Elmentettem a hazafelé kitalált ötletedet egy kis könyvtárról az előtérben.';

  @override
  String get onboardingAgentExample37 => 'Csütörtökön kérdeznéd Mayát az állásról. Írjak hozzá jegyzetet?';

  @override
  String get onboardingAgentExample38 => 'Az előadásból kiemeltem három fő gondolatot és a kérdésedet. Küldjem?';

  @override
  String get onboardingAgentExample39 => 'Vacsoránál azt mondtad, Lisszabon 2019-ben volt, nem 2018-ban. Utánanézzek?';

  @override
  String get onboardingAgentExample40 => 'Séta közben megígérted Jennek a receptet. Elküldjem most?';

  @override
  String get onboardingAgentExample41 => 'A lányod háromszor kérdezett a Holdról. Írjak neki egyszerű választ?';

  @override
  String get onboardingAgentExample42 => 'A kivitelezőt úgy hívtad: „a furgonos fickó”. Kéred a számát?';

  @override
  String get onboardingAgentExample43 => 'A folyosón mondtad: „Csütörtökön nézzük át újra a keretet.” Beírjam?';

  @override
  String get onboardingAgentExample44 => 'Úgy volt, szombaton futsz 5 km-t. Még áll? Emlékeztesselek 6:30-kor?';

  @override
  String get onboardingAgentExample45 => 'Anának mondtad, hogy elmarad a berlini út. Lemondjam a szállásfoglalást?';

  @override
  String get onboardingAgentExample46 => 'Mondtad, hogy 10-kor zár a thai étterem. 9:40 van. Odaszóljak?';

  @override
  String get onboardingAgentExample47 => 'Mondtad, hogy hervad a bazsalikom. Emlékeztesselek a locsolásra?';

  @override
  String get homeListeningHintMessage =>
      'Beszélj úgy, mint máskor. Pár perccel azután, hogy befejezed, megjelenik egy összefoglaló.';

  @override
  String get homeSampleConversationTitle => 'Az első napod az Omival';

  @override
  String get homeSampleConversationLabel => 'Minta';

  @override
  String get homeSampleConversationSummary =>
      'A fogorvosi rendelőnek át kell tennie a csütörtöki fogkőeltávolításodat. Péntek 10 órát ajánlották, és megtartják, ha szerdáig visszahívod őket.';

  @override
  String get homeSampleConversationTask => 'Szerdáig hívd fel a fogorvosi rendelőt, és erősítsd meg a péntek 10 órát';

  @override
  String get homeSampleConversationLine1 =>
      'Jó napot, a fogorvosi rendelőből hívom. Át kell tennünk a csütörtöki fogkőeltávolítását.';

  @override
  String get homeSampleConversationLine2 => 'A péntek jó lehet. Megnézem, és visszahívom.';

  @override
  String get homeSampleConversationLine3 => 'Rendben. Péntek 10 óra szabad. Hívjon szerdáig, és megtartjuk.';

  @override
  String phoneOnlySavePreparing(int done, int total) {
    final intl.NumberFormat doneNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String doneString = doneNumberFormat.format(done);
    final intl.NumberFormat totalNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String totalString = totalNumberFormat.format(total);

    return 'Előkészítés: $doneString/$totalString';
  }

  @override
  String phoneOnlySavePartial(int saved, int total, int failed) {
    final intl.NumberFormat savedNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String savedString = savedNumberFormat.format(saved);
    final intl.NumberFormat totalNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String totalString = totalNumberFormat.format(total);
    final intl.NumberFormat failedNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String failedString = failedNumberFormat.format(failed);

    return '$savedString/$totalString fájl mentve. Nem sikerült beolvasni: $failedString.';
  }

  @override
  String phoneOnlySaveNoSpace(int gigabytes) {
    final intl.NumberFormat gigabytesNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String gigabytesString = gigabytesNumberFormat.format(gigabytes);

    return 'Nincs elég szabad hely. A hang mentéséhez körülbelül $gigabytesString GB szabad hely kell.';
  }

  @override
  String phoneOnlySaveUnmatchedTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count felvétel nem társítható a fiókodhoz',
      one: '1 felvétel nem társítható a fiókodhoz',
    );
    return '$_temp0';
  }

  @override
  String phoneOnlySaveUnmatchedMessage(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Lehet, hogy egy másik fióktól származnak, amelyet ezen a telefonon használtak.',
      one: 'Lehet, hogy egy másik fióktól származik, amelyet ezen a telefonon használtak.',
    );
    return '$_temp0';
  }

  @override
  String get phoneOnlyDownloadAll => 'Összes letöltése';

  @override
  String get captureCheckSttKey => 'API-kulcs ellenőrzése';

  @override
  String get captureSttAudioRefused => 'A hang egy részének nincs átirata';

  @override
  String get capturePhoneWarm => 'Telefon meleg, szünet';

  @override
  String cancelOfferMoreDaysBody(int days, String date) {
    return 'Kérj még $days ingyenes napot. A próbaidőszakod most $date-ig tart.';
  }

  @override
  String cancelOfferMoreDaysAccept(int days) {
    return 'Kérek még $days ingyenes napot';
  }

  @override
  String cancelOfferMoreDaysApplied(String date) {
    return 'Kész. Az ingyenes próbaidőszakod most $date-ig tart.';
  }

  @override
  String cancelOfferPerMonthFirstYear(String price) {
    return '$price/hó az első évben';
  }

  @override
  String cancelOfferPerMonthNextYear(String price) {
    return '$price/hó a következő évben';
  }

  @override
  String cancelOfferBilledYearly(String amount, String date, String renewal) {
    return 'Éves számlázás: $amount, időpont: $date, utána évi $renewal. Ma semmit nem terhelünk.';
  }

  @override
  String cancelOfferSwitchToYearly(String amount, String date, String renewal) {
    return 'Az előfizetésed éves lesz. Éves számlázás: $amount, időpont: $date, utána évi $renewal. Ma semmit nem terhelünk.';
  }

  @override
  String cancelOfferStayPerMonth(String price) {
    return 'Maradok $price/hó áron';
  }

  @override
  String cancelOfferBilledApplied(String amount, String date) {
    return 'Kész. Terhelés: $amount, időpont: $date.';
  }

  @override
  String cancelOfferConfirmTitle(String amount, String date) {
    return '$amount terhelése: $date';
  }

  @override
  String cancelOfferConfirmBody(String price, String renewal) {
    return 'Ez $price/hó egy évig, utána évi $renewal. Ma semmit nem terhelünk.';
  }

  @override
  String cancelOfferConfirmSwitchBody(String price, String renewal) {
    return 'Az előfizetésed éves lesz. Ez $price/hó egy évig, utána évi $renewal. Ma semmit nem terhelünk.';
  }

  @override
  String get cancelOfferConfirmKeep => 'Megtartom az előfizetésem';

  @override
  String get cancelTrialTitle30 => '30 nap ingyen';

  @override
  String get cancelTrialTitle45 => 'További 15 nap ingyen';

  @override
  String get cancelTrialSub30 => 'Egy hét gyorsan elszalad. Az egész hónap a mi ajándékunk.';

  @override
  String get cancelTrialSub45 => 'Még nem biztos benne? Ne siessen, a mi ajándékunk.';

  @override
  String get cancelTrialBadge => 'Egyszeri ajánlat';

  @override
  String get cancelTrialWas7 => '7 nap';

  @override
  String get cancelTrialWas30 => '30 nap';

  @override
  String get cancelTrialFree30 => '30 nap\ningyen';

  @override
  String get cancelTrialFree45 => '45 nap\ningyen';

  @override
  String get cancelTrialUnit => 'Omi Pro';

  @override
  String get cancelTrialToday => 'Ma \$0';

  @override
  String get cancelTrialTodayBody => 'A Pro minden funkciója elérhető marad.';

  @override
  String get cancelTrialReminder => 'Nincs meglepetés';

  @override
  String get cancelTrialReminderBody => '3 nappal a vége előtt emlékeztetjük.';

  @override
  String cancelTrialTermsYear(String date, String price) {
    return 'Ingyenes eddig: $date, utána $price évente. Előtte bármikor lemondható.';
  }

  @override
  String cancelTrialTermsMonth(String date, String price) {
    return 'Ingyenes eddig: $date, utána $price havonta. Előtte bármikor lemondható.';
  }

  @override
  String get cancelTrialAccept30 => '30 ingyenes nap igénylése';

  @override
  String get cancelTrialAccept45 => 'További 15 ingyenes nap igénylése';

  @override
  String cancelPaidTitleMonth(String price) {
    return 'A következő hónap $price-ért';
  }

  @override
  String get cancelPaidTitleYear => 'A következő év felét mi fizetjük';

  @override
  String get cancelPaidSubtitle => 'Maradj az Omi Pro előfizetője, és tartsd meg minden előnyödet.';

  @override
  String cancelPaidAcceptMonth(String price) {
    return 'Kérek egy hónapot $price-ért';
  }

  @override
  String get cancelPaidAcceptYear => 'Kérek 6 ingyenes hónapot';

  @override
  String get cancelPaidFreeYear => '6 hónap\ningyen';

  @override
  String get cancelPaidUnitYear => 'a következő előfizetési évben';

  @override
  String get cancelPaidUnitMonth => 'egy teljes hónapnyi Omi Próért';

  @override
  String cancelPaidTodayYear(String date) {
    return 'Az előfizetésed $date napjáig érvényes.';
  }

  @override
  String cancelPaidTodayMonth(String price, String date) {
    return 'A kedvezményes hónap ára $price, kezdete $date.';
  }

  @override
  String get cancelPaidFact => 'Minden elérhető marad';

  @override
  String get cancelPaidFactBody => 'Tartsd meg az Omi Pro összes funkcióját.';

  @override
  String cancelPaidTermsMonth(String price, String date, String renewal, String renewalDate) {
    return 'Az első díj $price, a terhelés napja $date. Utána havi $renewal, a kezdőnap $renewalDate. Bármikor lemondhatod.';
  }

  @override
  String cancelPaidTermsYear(String price, String date, String renewal, String renewalDate) {
    return 'Az éves díj $price, a terhelés napja $date. Utána évi $renewal, a kezdőnap $renewalDate. Bármikor lemondhatod.';
  }

  @override
  String get deviceCalendarTitle => 'Eszköznaptár';

  @override
  String get deviceCalendarConnectBody =>
      'Szinkronizáld az eszköz naptárait a megbeszélés-jegyzetekhez és a csevegéshez.';

  @override
  String get deviceCalendarAccessOff => 'A naptárhoz való hozzáférés ki van kapcsolva. Kapcsold be a Beállításokban.';

  @override
  String get deviceCalendarNoCalendars => 'Nincs naptár ezen az eszközön.';

  @override
  String get deviceCalendarOnThisDevice => 'Ezen az eszközön';

  @override
  String get deviceCalendarSynced => 'Naptár szinkronizálva';

  @override
  String get paywallTrialMonthlyNoTrial => 'Nincs ingyenes próbaidőszak';

  @override
  String paywallTrialChargedToday(String price) {
    return '$price, terhelés ma';
  }

  @override
  String get paywallPlanHeadline => 'Ezt kapod az Omi Próval.';

  @override
  String get syncWaitingAutoRetry =>
      'A hanganyagod el van mentve ezen a telefonon. Az Omi továbbra is megpróbálja automatikusan feltölteni.';

  @override
  String get syncBackupChecking => 'Az Omi ellenőrzi, hogy a szerver megkapta-e az élőben rögzített összes hangot.';

  @override
  String syncDeleteWholeRecording(int count) {
    return 'Ez törli a felvétel összes $count hangfájlját.';
  }

  @override
  String syncPhonePending(String duration) {
    return '$duration ezen a telefonon megerősített átirat nélkül';
  }

  @override
  String get syncReviewRecordings => 'Felvételek áttekintése';

  @override
  String syncPhoneReviewBody(String duration) {
    return 'Elküldöd ${duration}nyi felvételt erről a telefonról az Ominak átirat készítéséhez? Ez felhőperceket használ fel.';
  }

  @override
  String get syncSendToCloud => 'Küldés a felhőbe';

  @override
  String get syncKeepOnPhone => 'Megtartás a telefonon';

  @override
  String get syncPhoneReviewFailed =>
      'Ezek a felvételek jelenleg nem érhetők el felhőbeli átirathoz. Kérlek, próbáld újra később.';

  @override
  String get checkingRecording => 'Felvétel ellenőrzése…';

  @override
  String get noFailedRecordings => 'Nincsenek sikertelen felvételek';

  @override
  String get reprocessShort => 'Újrafeldolgozás';

  @override
  String chatSourcesCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count forrás',
      one: '1 forrás',
    );
    return '$_temp0';
  }

  @override
  String get taskProjects => 'Projektek';

  @override
  String get taskProjectUnknown => 'A projekt nem érhető el';

  @override
  String get taskProjectNew => 'Új projekt';

  @override
  String get taskProjectRename => 'Projekt átnevezése';

  @override
  String get taskProjectArchive => 'Projekt archiválása';

  @override
  String get taskProjectRestore => 'Projekt visszaállítása';

  @override
  String get taskProjectAnchor => 'Válassz egy hozzá nem rendelt feladatot a projekt elindításához.';

  @override
  String get taskProjectName => 'Projekt neve';

  @override
  String get taskProjectMove => 'Áthelyezés projektbe';

  @override
  String get taskProjectError => 'A projekt frissítése nem sikerült. Próbáld újra.';

  @override
  String get taskProjectLoadError => 'A projektek betöltése nem sikerült.';

  @override
  String get taskProjectPartial =>
      'Néhány feladatot nem sikerült áthelyezni. Ellenőrizd, hogy a projekt és a feladatok ugyanahhoz a célhoz tartoznak.';

  @override
  String get taskProjectArchived => 'Archiválva';

  @override
  String get taskProjectMismatch => 'Válassz egy nyitott projektet ugyanazzal a céllal.';

  @override
  String taskProjectAuto(String name) {
    return 'Hozzáadva ide: $name';
  }

  @override
  String get taskProjectCreateFailed =>
      'Az új projekt létrehozása nem sikerült. Lehet, hogy ehhez a feladathoz már tartozik projekt.';

  @override
  String get projectCreateAction => 'Projekt létrehozása';

  @override
  String get projectFirstTask => 'Első feladat';

  @override
  String get projectChooseTask => 'Meglévő feladat kiválasztása';

  @override
  String get projectNoProjects => 'Még nincsenek projektek';

  @override
  String get projectEmptyHint => 'Csoportosítsd a kapcsolódó feladatokat egy projektbe, hogy együtt maradjanak.';

  @override
  String get projectAlreadyExists => 'Ilyen nevű projekt már létezik.';

  @override
  String get projectArchivedHint => 'Feladatok hozzáadása előtt állítsd vissza ezt a projektet.';

  @override
  String get projectSavedTaskRetry => 'A feladat mentve. Próbáld újra a projekt létrehozásának befejezéséhez.';

  @override
  String get projectUseTask => 'Használd ezt a feladatot';

  @override
  String get projectChooseTitle => 'Feladat kiválasztása';

  @override
  String get projectCreatedFeedback => 'Projekt létrehozva';

  @override
  String get taskProjectPickerTitle => 'Projekt';

  @override
  String get syncDetailsWaitingToUpload => 'Feltöltésre vár';

  @override
  String get syncDetailsOnDeviceOnly => 'Csak az eszközön';

  @override
  String get dreamReportExplainer =>
      'A Dream rendbe teszi a fiókodat a háttérben. Kijavítja az elírásokat és a félrehallott neveket a beszélgetéseidben, összefésüli a duplikátumokat, és azokat a témákat, amelyekről beszélsz, emlékekké és javasolt feladatokká alakítja.';

  @override
  String get dreamReportPassExplainer =>
      'Minden futás egy ellenőrző kör: egyetlen áttekintés arról, mi változott a fiókodban az előző kör óta. A Dream által végrehajtott bármilyen módosítást visszavonhatsz a Legutóbbi változásokban.';

  @override
  String get googleTasksDueDateOnly =>
      'A feladataid szinkronizálódnak a Google Tasks-fiókoddal. A Google Tasks megtartja a határidőt, de az időpontot nem, ezért az Omi saját emlékeztetői így is az általad beállított időpontban figyelmeztetnek.';

  @override
  String get phoneRecordingsPickerTitle => 'Felvételek az eszközön';

  @override
  String get phoneRecordingsPickerHint =>
      'Válaszd ki a felvételeket, amelyeket a felhőben kell átírni. Megerősítésig semmi nem kerül elküldésre.';

  @override
  String get phoneRecordingsSearch => 'Keresés nap vagy idő szerint';

  @override
  String get phoneRecordingFromOmi => 'Omi-ról';

  @override
  String phoneRecordingsSelected(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count felvétel kijelölve',
      one: '1 felvétel kijelölve',
    );
    return '$_temp0';
  }

  @override
  String phoneRecordingsSendDuration(String duration) {
    return '$duration küldése a felhőbe';
  }

  @override
  String phoneRecordingsSendTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Elküldjük a $count felvételt a felhőbe?',
      one: 'Elküldjük az 1 felvételt a felhőbe?',
    );
    return '$_temp0';
  }

  @override
  String get storageSavedBackupsTitle => 'Mentett beszélgetések biztonsági mentései';

  @override
  String get storageSavedBackupsSubtitle =>
      'A beszélgetéseid már el vannak mentve. A telefonos másolatok törlése helyet szabadít fel, de az eszközön készült átirat által kihagyott rövid kimaradt részek nem lesznek helyreállíthatók.';

  @override
  String get storageDeleteBackups => 'Biztonsági mentések törlése erről a telefonról';

  @override
  String storageDeleteBackupsTitle(String duration) {
    return 'Töröljük a beszélgetések biztonsági mentéseit ($duration)?';
  }

  @override
  String get storageDeleteBackupsMessage =>
      'A mentett beszélgetések megmaradnak. Az eszközön készült átirat által kihagyott rövid kimaradt részek ezután nem lesznek helyreállíthatók ezekből a másolatokból. A szinkronizálás szünetel a törlés alatt.';

  @override
  String storageDeleteAllBackupsNote(String duration) {
    return 'Emellett a mentett beszélgetések biztonsági mentéseit is törli ($duration). Az eszközön készült átirat által kihagyott rövid kimaradt részek nem lesznek utólag helyreállíthatók.';
  }

  @override
  String get diagnosticsHistoryUnavailable => 'A kapcsolatelőzmények nem érhetők el';

  @override
  String get beeAudioKeyTitle => 'Bee hangkulcs';

  @override
  String get beeAudioKeyIntro =>
      'A Bee 0.6.1-es és újabb firmware titkosítja a hangot. Az Omi ezen a telefonon fejti vissza a karkötőd kulcsával. Az a karkötő, amelynek már van kulcsa, nem fogad el újat, ezért az Omi-nak arra a kulcsra van szüksége, amelyet a karkötő már használ. Kérd le a Bee-bejelentkezéseddel, vagy illeszd be, ha megvan. A kulcsot csak egyszer kell lekérni, utána újra felhasználható.';

  @override
  String get beeAudioKeyStoredNone => 'Ehhez a karkötőhöz nincs mentett kulcs';

  @override
  String get beeAudioKeyStoredToken => 'Mentve: teljes Bee-kulcstoken';

  @override
  String get beeAudioKeyStoredBareKey => 'Mentve: 16 bájtos hangkulcs';

  @override
  String beeAudioKeyLastConnection(String status) {
    return 'Utolsó kapcsolat: $status';
  }

  @override
  String get beeAudioKeyFetchTitle => 'Kulcs lekérése Bee-bejelentkezéssel';

  @override
  String get beeAudioKeyFetchBody =>
      'Az Omi ugyanazokat a kéréseket küldi, mint a Bee alkalmazás. Illeszd be a munkamenet-tokent (az x-bee-token fejlécet egy Bee alkalmazásbeli kérésből) és a helyreállítási kifejezést, vagy ugyanannak a kérésnek az x-bee-proof és x-bee-secret értékét. Ezek csak a Bee szervereire jutnak el, és nem kerülnek mentésre. Csak a lekért kulcs marad meg, a telefon biztonságos tárhelyén.';

  @override
  String get beeAudioKeyConnectFirst =>
      'Először csatlakoztasd a karkötőt, hogy az Omi kiolvashassa az eszközazonosítóját.';

  @override
  String get beeAudioKeySessionTokenLabel => 'Munkamenet-token (x-bee-token)';

  @override
  String get beeAudioKeyPassphraseLabel => 'Helyreállítási kifejezés';

  @override
  String get beeAudioKeyOrProofSecret => 'Vagy a helyreállítási kifejezés helyett:';

  @override
  String get beeAudioKeyProofLabel => 'Igazolás (x-bee-proof)';

  @override
  String get beeAudioKeySecretLabel => 'Titok (x-bee-secret)';

  @override
  String get beeAudioKeyFetchButton => 'Kulcs lekérése';

  @override
  String get beeAudioKeyFetching => 'Lekérés...';

  @override
  String get beeAudioKeyPasteTitle => 'Meglévő kulcs beillesztése';

  @override
  String get beeAudioKeyPasteBody =>
      'Illeszd be a 16 bájtos hangkulcsot vagy a teljes, 108 bájtos Bee-kulcstokent hex vagy base64 formátumban. Egy teljes kulcstelepítési keret is működik, a kezdő 18 C0 automatikusan eltávolításra kerül.';

  @override
  String get beeAudioKeyPasteLabel => 'Kulcs vagy kulcstoken';

  @override
  String get beeAudioKeyInvalid =>
      '16 bájtos kulcs vagy 108 bájtos Bee-kulcstoken szükséges hex vagy base64 formátumban.';

  @override
  String get beeAudioKeyWrongBracelet => 'Ezt a kulcstokent egy másik karkötőhöz állították ki.';

  @override
  String get beeAudioKeySave => 'Kulcs mentése';

  @override
  String get beeAudioKeyReplace => 'Kulcs cseréje';

  @override
  String get beeAudioKeyCopy => 'Kulcs másolása';

  @override
  String get beeAudioKeyRemove => 'Kulcs eltávolítása';

  @override
  String get beeAudioKeyRemoveTitle => 'Eltávolítod a Bee hangkulcsot?';

  @override
  String get beeAudioKeyRemoveBody =>
      'Az Omi nem tudja visszafejteni ennek a karkötőnek a hangját, amíg újra hozzá nem adod a kulcsot. A karkötőn lévő kulcs nem változik. Ha meg szeretnéd tartani a kulcsot, előbb másold ki.';

  @override
  String get beeAudioKeySaved => 'Kulcs mentve. A használatához bontsd, majd állítsd helyre a karkötő kapcsolatát.';

  @override
  String get beeAudioKeyCopied => 'Kulcs másolva. Tartsd biztonságos, privát helyen.';

  @override
  String get beeAudioKeySaveFailed => 'Nem sikerült menteni a kulcsot.';

  @override
  String get beeAudioKeyFetchFailed => 'Nem sikerült lekérni a kulcsot. Próbáld újra.';

  @override
  String get beeFetchSessionRejected => 'A Bee nem fogadta el a munkamenet-tokent. Másolj egy újat, és próbáld újra.';

  @override
  String get beeFetchRecoveryNotFound => 'A Bee nem adott vissza helyreállítási kulcsot ehhez a fiókhoz.';

  @override
  String get beeFetchWrongPassphrase =>
      'A helyreállítási kifejezés nem egyezik. Ellenőrizd a szavakat, és próbáld újra.';

  @override
  String get beeFetchCredentialsRejected => 'A Bee nem fogadta el az igazolást és a titkot.';

  @override
  String get beeFetchUnreadableResponse => 'A Bee válasza nem tartalmazott kulcstokent ehhez a karkötőhöz.';

  @override
  String get beeFetchNetwork => 'Nem sikerült elérni a Bee szervereit. Ellenőrizd a kapcsolatot, és próbáld újra.';

  @override
  String get beeFetchServerError => 'A Bee szervere hibát adott vissza. Próbáld újra később.';

  @override
  String get beeEncryptionReady => 'A titkosított hang működik.';

  @override
  String get beeEncryptionAwaitingAudio => 'A kulcs beállítva. Várakozás a karkötő hangjára a megerősítéshez.';

  @override
  String get beeEncryptionOpus => 'A karkötő Opus hangot küld, amelyet az Omi Bee esetén még nem dekódol.';

  @override
  String get beeEncryptionNoSecureIds => 'A karkötő nem válaszolt a biztonságos azonosító kérésére.';

  @override
  String get beeEncryptionSealedNoKey =>
      'A karkötőnek már van kulcsa. Kérd le vagy illeszd be itt, majd csatlakozz újra.';

  @override
  String get beeEncryptionNeedsFullToken =>
      'A karkötőnek még nincs kulcsa, és a teljes, 108 bájtos Bee-kulcstokenre van szüksége. Kérd le a Bee-bejelentkezéseddel.';

  @override
  String get beeEncryptionInstallNoReply => 'A karkötő nem válaszolt a kulcs telepítésére.';

  @override
  String get beeEncryptionInstallRejected => 'A karkötő elutasította a kulcstokent.';

  @override
  String get beeEncryptionNoSessionNonce => 'A karkötő nem küldött munkamenet-nonce-ot.';

  @override
  String get beeEncryptionKeyDoesNotDecrypt =>
      'Hang érkezik, de nem fejthető vissza. A mentett kulcs valószínűleg nem ehhez a karkötőhöz tartozik.';

  @override
  String get beeEncryptionSetupFailed =>
      'A titkosított hang beállítása sikertelen. Csatlakozz újra, és próbáld meg ismét.';

  @override
  String beeFirmwareNeedsKey(String name, String version) {
    return 'A(z) $name eszközöd a v$version firmware-t futtatja, amely titkosítja a hangot.\n\nAz Omi akkor tudja dekódolni, ha megvan a karkötő hangkulcsa: nyisd meg az Eszköz beállításai menüt, koppints a Bee hangkulcs elemre, kérd le a kulcsot a Bee-bejelentkezéseddel, vagy illessz be egy meglévőt, majd csatlakozz újra.\n\nAmíg nincs kulcs hozzáadva, a hangrögzítés nem működik ezzel a firmware-rel.';
  }

  @override
  String get beeAudioKeyCopyTitle => 'Kimásolod a kulcsot?';

  @override
  String get beeAudioKeyCopyBody =>
      'Bárki, akinél ez a kulcs van, visszafejtheti a karkötőd hangját, és más alkalmazások is olvashatják a vágólapot. Azonnal illeszd be egy privát helyre. Az Omi 1 perc múlva törli a vágólapot.';

  @override
  String get restoreNoPlanHint =>
      'Nem található aktív csomag. A vásárlásod tartalmazta a Pro-t? A rendelésed e-mailjében keresd meg a linket vagy a kódot.';

  @override
  String get restoreEnterCode => 'Kód megadása';

  @override
  String get shopifyClaimUsed => 'Ezt az ajánlatot már igénybe vették.';

  @override
  String get shopifyClaimHasPlan => 'Már van aktív csomagod.';

  @override
  String get shopifyClaimRevoked => 'Ez az ajánlat már nem érhető el.';

  @override
  String get shopifyClaimInvalid => 'Ez a link érvénytelen. Keresd meg az eredeti linket a rendelésed e-mailjében.';

  @override
  String get shopifyClaimFailed => 'Nem sikerült igénybe venni az Omi Pro-t. Kérlek, próbáld újra.';

  @override
  String shopifyClaimSuccess(String date) {
    return 'Az Omi Pro aktív eddig: $date.';
  }

  @override
  String get playRestoreOtherSignInTitle => 'Megtaláltuk az Omi Pro-odat';

  @override
  String get playRestoreUnavailableTitle => 'A visszaállítás nem fejeződött be';

  @override
  String get summaryReadingTranscript => 'Átirat olvasása…';

  @override
  String get summaryGeneratingTitle => 'Cím generálása…';

  @override
  String get summarySafeToLeave => 'A háttérben fut · nyugodtan elhagyhatod';

  @override
  String get summaryStageTranscriptReady => 'Átirat kész';

  @override
  String get summaryStageTitleAndActionItems => 'Cím és teendők';

  @override
  String get freePlanPhoneOnlyDesc =>
      'Az ingyenes csomagod a telefonodon készíti az átiratot. Frissíts a felhőben történő átirathoz.';

  @override
  String get cloudHeldAudioBodyFree =>
      'Minden megnyomáskor egy felvétel összefoglaló nélkül, a hónaphoz tartozó percek felhasználásával átirattá alakul.';

  @override
  String get phoneKeptAudioLinkedSubtitle =>
      'Ez a hang mentett beszélgetésekhez tartozik, ezért a telefonod nem tud átiratot készíteni róla. Frissíts Omi Pro-ra a felhőben történő átirathoz.';

  @override
  String phoneKeptAudioMixedSubtitle(String freeAmount, String linkedAmount) {
    return 'A telefonod töltés közben ingyenesen átiratozza ezt: $freeAmount. A másik rész, $linkedAmount, mentett beszélgetésekhez tartozik, és Omi Pro kell hozzá.';
  }

  @override
  String get continueOnThisPhone => 'Folytatás ezen a telefonon';

  @override
  String cloudTranscriptionEndsOn(String date) {
    return 'A felhőbeli átiratkészítés vége: $date';
  }

  @override
  String cloudTranscriptionThrough(String date) {
    return 'A felhőbeli átiratkészítés eddig: $date';
  }

  @override
  String get cloudWindowPaywallBody =>
      'Az Omi Pro-val azonnali felhőbeli átiratokat kapsz. Ellenkező esetben az Omi korlátlan, ingyenes, az eszközön végzett átiratkészítésre vált — automatikusan éjszaka, amíg a telefonod töltődik, vagy bármikor igény szerint (az akkumulátort használja).';

  @override
  String cloudWindowPaywallUnsupportedBody(String date) {
    return 'Ez a telefon nem tud átiratot készíteni az eszközön. Frissíts Omi Pro-ra, hogy $date után is folytathasd az átiratkészítést.';
  }

  @override
  String get phoneHelpUnsupportedTitle => 'Miért nem tud ez a telefon átiratot készíteni';

  @override
  String get phoneHelpAndroid17Body =>
      'Az offline átiratkészítés az Android 17 rendszeren ideiglenesen szünetel az összeomlások elkerülése érdekében. A felvételeid biztonságban maradnak a telefonodon — vagy frissíts Omi Pro-ra az azonnali felhőbeli átiratokért.';

  @override
  String get phoneHelpProcessorBody =>
      'Az eszközön végzett átiratkészítés támogatott 64 bites telefonprocesszort igényel. A felvételeid biztonságban maradnak a telefonodon — vagy frissíts Omi Pro-ra az azonnali felhőbeli átiratokért.';

  @override
  String get phoneHelpUnavailableBody =>
      'Az eszközön végzett átiratkészítés még nem érhető el ennél a telefonnál vagy nyelvnél. A felvételeid biztonságban maradnak a telefonodon — vagy frissíts Omi Pro-ra az azonnali felhőbeli átiratokért.';

  @override
  String get phoneHelpLinkedTitle => 'Miért nem tud a telefonod ezt átiratozni';

  @override
  String get phoneHelpLinkedBody =>
      'Ez a hang további beszédanyag a már a felhőben mentett beszélgetésekhez. A telefonodon történő átiratkészítése duplikált beszélgetéseket hozna létre. Frissíts Omi Pro-ra, hogy az automatikusan a mentett beszélgetéseiddel egyesüljön.';

  @override
  String get phoneHelpHowTitle => 'Hogyan működik a telefonos átiratkészítés';

  @override
  String get phoneHelpChargingTitle => 'Ingyenes éjszaka, töltés közben';

  @override
  String get phoneHelpChargingBody =>
      'Az Omi a megtartott felvételeket automatikusan átiratozza töltés közben (a beszédmodell letöltéséhez egyszer kell Wi-Fi).';

  @override
  String get phoneHelpOnDemandTitle => 'Igény szerint, bármikor';

  @override
  String phoneHelpOnDemandBody(String button) {
    return 'Koppints a(z) $button gombra az azonnali feldolgozáshoz (az akkumulátort használja).';
  }

  @override
  String get phoneHelpProTitle => 'Azonnali az Omi Pro-val';

  @override
  String get phoneHelpProBody =>
      'Frissíts valós idejű felhőbeli átiratokért és beszélőcímkékért, töltőre várakozás nélkül.';

  @override
  String leadAgentNeedsSetup(String name) {
    return '$name még nem állította be a hangot. Másold le ezt a promptot, és illeszd be $name számára, hogy válaszolhasson a medálgombra.';
  }

  @override
  String get leadAgentCopySetupPrompt => 'Hangbeállítási prompt másolása';

  @override
  String leadAgentSentTo(String name) {
    return 'Elküldve: $name';
  }

  @override
  String leadAgentSentDelivered(String name) {
    return 'Elküldve: $name · Kézbesítve';
  }

  @override
  String leadAgentSentQueued(String name) {
    return 'Elküldve: $name · Sorban áll';
  }

  @override
  String get personaSourcesTitle => 'Hagyd, hogy a personád privát adatokat használjon?';

  @override
  String get personaSourcesPublishTitle => 'Nyilvánossá teszed a personádat?';

  @override
  String personaSourcesPublicBody(String name) {
    return '„$name” nyilvános. Akik vele csevegnek, mindent megtudhatnak abból, amit használ.';
  }

  @override
  String get personaSourcesNow => 'Jelenleg ez a privát emlékeidet és a közelmúltbeli beszélgetéseidet is jelentheti.';

  @override
  String personaSourcesPublishBody(String name) {
    return 'Ha „$name” nyilvános lesz, azok, akik vele csevegnek, mindent megtudhatnak abból, amit használ. Válaszd ki, hogy ez mi lesz.';
  }

  @override
  String get personaSourcesPublicOnly => 'Csak nyilvános adatok használata';

  @override
  String get personaSourcesPublicOnlyDetail =>
      'Csak a nyilvánosnak jelölt emlékek és a csatlakoztatott X-bejegyzéseid. Az Omi ennek megfelelően újraírja a personádat és a leírását.';

  @override
  String get personaSourcesAllow => 'Privát adatok engedélyezése';

  @override
  String get personaSourcesAllowDetail =>
      'Emellett a privát emlékeid és a közelmúltbeli beszélgetéseid is. Mások megtudhatják, mi van bennük.';

  @override
  String get personaSourcesLater =>
      'Amíg nem döntesz, semmi nem változik. Ezt megválaszolhatod vagy megváltoztathatod a Beállításokban, az Adatok és adatvédelem résznél.';

  @override
  String get personaSourcesChangeLater =>
      'Ezt később megváltoztathatod a Beállításokban, az Adatok és adatvédelem résznél.';

  @override
  String get personaSourcesSavedPublicOnly => 'Mentve. Az Omi újraírja a personádat.';

  @override
  String get personaSourcesSavedAllowed => 'Mentve. A personád használhat privát adatokat.';

  @override
  String get personaSourcesSetting => 'Nyilvános persona';

  @override
  String get personaSourcesSettingDetail => 'Mit tanulhatnak mások a personádból';

  @override
  String get personaSourcesStatePublicOnly => 'Csak nyilvános emlékeket és X-bejegyzéseket használ';

  @override
  String get personaSourcesStateAllowed => 'Privát emlékeket és beszélgetéseket használhat';

  @override
  String get personaSourcesStateUnanswered => 'Még nincs kiválasztva. Közelmúltbeli beszélgetéseket használhat';

  @override
  String get freshNoOmiGetOne => 'Nincs még Omid? Szerezz be egyet';

  @override
  String get freshKickerPrivacy => 'Adatvédelem';

  @override
  String get freshDataEncrypted => 'Titkosítva';

  @override
  String get freshDataEncryptedDetail => 'Átvitel és tárolás közben is';

  @override
  String get freshDataOpenSource => 'Nyílt forráskódú';

  @override
  String get freshDataOpenSourceDetail => 'Bárki ellenőrizheti, mit csinál';

  @override
  String get freshDataDelete => 'Bármikor törölhető';

  @override
  String get freshDataDeleteDetail => 'Bármelyik beszélgetés vagy az összes adatod';

  @override
  String get freshKickerImportant => 'Fontos';

  @override
  String get freshPermissionsTitle => 'Kapcsold be az értesítéseket és a helymeghatározást';

  @override
  String get freshPermissionsNoteIphone => 'Az iPhone-od mindkettőre külön rákérdez.';

  @override
  String get freshPermissionsNotePhone => 'A telefonod mindkettőre külön rákérdez.';

  @override
  String get freshSampleNotification => 'Beszélgetés Sammel: 3 teendő';

  @override
  String get freshSamplePlace => 'Kávé Sammel';

  @override
  String get freshSamplePlaceDetail => 'Belváros · 10:30';

  @override
  String get freshNotificationsOffTitle => 'Az értesítések ki vannak kapcsolva';

  @override
  String get freshNotificationsOffBody => 'Nem kapsz értesítést, ha az összefoglalók vagy feladatok készek.';

  @override
  String get freshLocationOffTitle => 'A helymeghatározás ki van kapcsolva';

  @override
  String get freshLocationOffBody => 'A beszélgetéseidnél nem látszik majd, hol zajlottak.';

  @override
  String get freshTurnOnInSettings => 'Bekapcsolás a beállításokban';

  @override
  String get freshContinueWithout => 'Mégis folytatom';

  @override
  String get freshMoreLanguages => 'További nyelvek';

  @override
  String get freshRedLightReady => 'A piros fény azt jelenti, hogy készen áll a csatlakozásra.';

  @override
  String get freshKickerTour => 'Bemutató';

  @override
  String get freshTourBody => 'Gyors, gyakorlati bemutató. Körülbelül 2 perc.';

  @override
  String get freshKickerAsk => 'Kérdezz';

  @override
  String get freshAskTitle => 'Az Omi válaszol a kérdéseidre';

  @override
  String get freshOneShortPress => 'Egy rövid megnyomás';

  @override
  String get freshAskOutLoud => 'Kérdezz bármit hangosan';

  @override
  String get freshPressAgain => 'Nyomd meg újra a gombot, ha végeztél';

  @override
  String get freshVoiceOffDetail => 'A válaszok csak a képernyőn jelennek meg';

  @override
  String get freshVoiceHeadphonesDetail => 'Privát, csak te hallod';

  @override
  String get freshVoiceAlwaysDetail => 'A telefon hangszórója, ha nincs fejhallgató';

  @override
  String get freshKickerPower => 'Be- és kikapcsolás';

  @override
  String get freshTurnOffTitle => 'Kapcsold ki az Omi-t';

  @override
  String get freshTurnOffDetail => 'A fény kialszik, és az Omi kikapcsol';

  @override
  String get freshTurnOnTitle => 'Kapcsold be újra az Omi-t';

  @override
  String get freshTurnOnPress => 'Nyomd meg egyszer a gombot';

  @override
  String get freshTurnOnDetail => 'Az Omi rezeg, és újra elkezd felvenni';

  @override
  String get freshLightBlue => 'Kék';

  @override
  String get freshLightRed => 'Piros';

  @override
  String get freshLightNone => 'Nincs fény';

  @override
  String get freshLightReady => 'Csatlakozásra kész';

  @override
  String get freshDoubleTapTitle => 'Válaszd ki, mit tegyen a dupla koppintás';

  @override
  String get freshMuteDetail => 'Szüneteltesd a felvételt, ha magánszférára vágysz';

  @override
  String get freshEndDetail => 'Mentsd el, és kezdj újat';

  @override
  String get freshStarDetail => 'Jelöld meg fontosként';

  @override
  String get freshAskSummary => 'Nyomd meg, beszélj, nyomd meg újra';

  @override
  String get freshVoiceAnswers => 'Hangos válaszok';

  @override
  String get freshHoldButton => 'Tartsd nyomva a gombot';

  @override
  String get freshReplay => 'A bemutatót bármikor újranézheted a beállításokban.';

  @override
  String get freshKickerFirstRecording => 'Első felvétel';

  @override
  String get freshWorkTitle => 'Mivel foglalkozol?';

  @override
  String get freshWorkFounder => 'Alapító';

  @override
  String get freshWorkManager => 'Vezető';

  @override
  String get freshWorkEngineer => 'Mérnök';

  @override
  String get freshWhyTitle => 'Miért az Omi?';

  @override
  String get freshChooseAny => 'Többet is választhatsz';

  @override
  String get freshWhyMeetings => 'Megbeszélések';

  @override
  String get freshWhyStudying => 'Tanulás';

  @override
  String get freshKickerOneQuestion => 'Egy kérdés';

  @override
  String get freshKickerAiTools => 'AI-eszközök';

  @override
  String get freshAiToolsTitle => 'Adj fület az AI-odnak';

  @override
  String freshAiToolsConnect(String app) {
    return '$app csatlakoztatása';
  }

  @override
  String get freshKickerAlmostThere => 'Mindjárt kész';

  @override
  String get freshUseOnMac => 'Használd az Omit a Maceden';

  @override
  String get freshWhileYouWait => 'Amíg vársz';

  @override
  String get freshTrialReminder => 'Emlékeztetünk, mielőtt lejár a próbaidőszakod.';

  @override
  String get doubleTapAskOmi => 'Kérdezd meg Omit (egyszeri koppintás kikapcsolva)';

  @override
  String get memoryOnlyYouCanSee => 'Only you can see this';

  @override
  String get summaryEditChanged =>
      'Az összefoglaló megváltozott, ezért a módosításod nem lett mentve. Koppints duplán az összefoglalóra a szöveged megtekintéséhez.';

  @override
  String taskAppNotDefault(String appName) {
    return 'A választásod mentve, de a(z) $appName még nem kapja meg a feladataidat.';
  }

  @override
  String get chooseAList => 'Choose a list';

  @override
  String otaUnconfirmed(Object deviceName) {
    return 'A(z) $deviceName nem erősítette meg, hogy a frissítés befejeződött. Várj egy kicsit, majd próbáld újra a verzió ellenőrzéséhez.';
  }

  @override
  String get omiStillPaused => 'Az Omi még mindig szünetel';

  @override
  String get phoneCallNumberInvalid =>
      'Ez a telefonszám nem tűnik helyesnek. Ellenőrizd, vagy add hozzá az országkódot.';

  @override
  String get planChangedNowMessage => 'Az új csomagod már aktív.';

  @override
  String get planChangedAfterTrialMessage =>
      'Az ingyenes próbaidőszaked folytatódik. Az új csomagod akkor indul, amikor az véget ér.';

  @override
  String get planChangeScheduledMonthlyMessage =>
      'Váltás ütemezve! Az éves csomagod a számlázási időszakod végéig folytatódik, utána automatikusan havira vált.';

  @override
  String get transcriptLineChanged =>
      'Ez a sor megváltozott, miközben szerkesztetted. Nyisd meg újra, hogy kijavíthasd.';

  @override
  String get aiGenIconFailedSendAgain =>
      'Az alkalmazásod kész, de az ikonja nem sikerült. Küldd el újra a promptot, hogy csak az ikont próbálja újra.';

  @override
  String get summaryTranscriptionFailedTitle => 'Átirat készítése nem sikerült';

  @override
  String get tasksLoadFailed => 'Nem sikerült betölteni a feladataidat.';

  @override
  String get couldNotLoadTask => 'Nem sikerült betölteni ezt a feladatot';

  @override
  String get homeLockedProcess => 'Koppints a feldolgozáshoz';

  @override
  String get processingLimitReached => 'A havi korlát elérve';

  @override
  String processingConfirmTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Feldolgozol $count felvételt?',
      one: 'Feldolgozol $count felvételt?',
    );
    return '$_temp0';
  }

  @override
  String processingAboutMinutes(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Kb. $count perc',
      one: 'Kb. $count perc',
    );
    return '$_temp0';
  }

  @override
  String processingAboutHours(num count, String hours) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Kb. $hours óra',
      one: 'Kb. $hours óra',
    );
    return '$_temp0';
  }

  @override
  String get waitingForSound => 'Várakozás a hangra';

  @override
  String get agentHandoffNotDelivered => 'Nincs kézbesítve';

  @override
  String get agentHandoffUnconfirmedTitle => 'Nincs megerősítve';

  @override
  String agentHandoffUnconfirmed(String name) {
    return 'Lehet, hogy már megkapta: $name. Mielőtt újra kérnéd, nézd meg itt: $name.';
  }

  @override
  String agentHandoffAtLimit(String name) {
    return '$name elérte a korlátját';
  }

  @override
  String agentHandoffNotConnected(String name) {
    return '$name nincs csatlakoztatva';
  }

  @override
  String get agentHandoffDeclined => 'Nincs elküldve. Az Omi ezt nem tudja maga megtenni.';

  @override
  String get agentHandoffEarlierMessages => 'A legutóbbi csevegésüzenetek is elküldésre kerülnek.';

  @override
  String get agentHandoffIncluded => 'Egy későbbi kérésbe került.';

  @override
  String get agentHandoffAsksOnce => 'Legközelebb az Omi azonnal elküldi, szükség esetén a legutóbbi üzenetekkel.';

  @override
  String agentHandoffTakesButton(String name) {
    return 'Az Omi helyett $name válaszol a medálgombra is. Ezt az Integrációk alatt módosíthatod.';
  }

  @override
  String get pendantButtonTitle => 'Medálgomb';

  @override
  String get pendantButtonOmiDetail => 'Válaszol a medálgombra';

  @override
  String pendantButtonPressOnce(String name) {
    return 'Nyomd meg egyszer, hogy beszélj vele: $name';
  }

  @override
  String get pendantButtonNeedsSetup => 'Hangbeállítás szükséges';

  @override
  String get pendantButtonSendTest => 'Teszt küldése';

  @override
  String get pendantButtonTestDelivered => 'Kézbesítve';

  @override
  String pendantButtonTestDeliveredIn(int latencyMs) {
    return 'Kézbesítve $latencyMs ms alatt';
  }

  @override
  String get pendantButtonTestNotConfigured => 'A hang beérkező fiókja még nincs beállítva';

  @override
  String get pendantButtonTestNotListening => 'Az ügynök most nem hallgat';

  @override
  String get pendantButtonTestWakeUnavailable => 'Az ébresztőszolgáltatás nem érhető el — próbáld újra';

  @override
  String get pendantButtonTestTimeout => 'Időtúllépés a webhookra várakozva';

  @override
  String get pendantButtonTestUrlRejected => 'A webhook URL elutasítva';

  @override
  String pendantButtonTestStatus(String code) {
    return 'A webhook ezt adta vissza: $code';
  }

  @override
  String get pendantButtonTestRateLimited => 'Túl sok teszt. Várj egy percet, és próbáld újra.';

  @override
  String get pendantButtonTestFailed => 'A tesztet nem sikerült elküldeni. Próbáld újra.';

  @override
  String get updatePaymentMethod => 'Fizetési mód frissítése';

  @override
  String storageDeleteAllUnconfirmedNote(String duration) {
    return 'A megerősített biztonsági mentés nélküli hang ($duration) véglegesen elveszhet.';
  }

  @override
  String get exportIncomplete => 'Omi nem tudta belefoglalni az összes adatodat. Egy fájl sem lett megosztva.';

  @override
  String get exportSaveFailed =>
      'Az exportálást nem sikerült menteni ezen az eszközön. Ellenőrizd az elérhető tárhelyet, és próbáld újra.';

  @override
  String get syncInvalidFile => 'Omi nem tudott ilyen formátumú fájlt feltölteni. Segítségért fordulj a támogatáshoz.';

  @override
  String get transcriptReadUnavailable => 'Az átiratot most nem tudjuk betölteni.';

  @override
  String get connectDotStepPaste => 'Illeszd be a másolt üzenetet a Dotodba';

  @override
  String get connectDotSetUp => 'Beállítás a Dotban';

  @override
  String homeOfflineUpdated(String time) {
    return 'Offline · Frissítve: $time';
  }

  @override
  String homeCouldNotRefreshUpdated(String time) {
    return 'Nem sikerült frissíteni · Frissítve: $time';
  }

  @override
  String homeLastUpdated(String time) {
    return 'Utoljára frissítve: $time';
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
  String get batteryAfterFirstCharge => 'Az akkumulátor az első töltés után jelenik meg (~20–30 perc)';

  @override
  String get batteryChargingFirstReading => 'Akkumulátor töltés alatt · leolvasás ~20–30 perc múlva';

  @override
  String get batteryFirstChargeFullLabel => 'Teljes töltés';

  @override
  String get batteryFirstChargeFullValue => 'Körülbelül 45–60 perc';

  @override
  String get batteryFirstChargeReliableLabel => 'Megbízható leolvasás';

  @override
  String get batteryFirstChargeReliableValue => 'Körülbelül 20–30 perc a töltőn';

  @override
  String get batteryFirstChargeSheetBody =>
      'Az Omi akkumulátorszázaléka az első töltés után válik megbízhatóvá. Addig elrejtjük, hogy ne láss pontatlan számot.';

  @override
  String get batteryFirstChargeSheetTitle => 'Akkumulátor leolvasása';

  @override
  String get batteryFirstChargeUnplugTip =>
      'Töltés közben a leolvasás rejtve maradhat, amíg egy pillanatra le nem veszed az Omit a töltőről.';

  @override
  String get pairingEmptyBlue => 'Kék fény? Válaszd le az Omit a másik telefonodról.';

  @override
  String get pairingEmptyRed => 'A piros fény egyenletesen ég vagy villog? Tartsd az Omit az iPhone-od közelében.';

  @override
  String get pairingEmptyWake =>
      'Nem világít? Nyomd meg egyszer az Omi gombját. Még mindig nem kapcsol be? Töltsd fel.';

  @override
  String get useLocationInChat => 'Helyadatok használata a chatben';

  @override
  String get useLocationInChatDesc =>
      'Ha megosztod a helyadataidat az Omi chatjével és a webes kereséssel, helyi válaszokat kaphatsz, például az időjárásról és a közeli helyekről.';

  @override
  String get pairingTurnBluetoothOn => 'Bluetooth bekapcsolása';

  @override
  String get pairingAndroidBluetoothOff => 'A Bluetooth ki van kapcsolva. Kapcsold be az Omi megtalálásához.';

  @override
  String get pairingBluetoothWaiting => 'Az Omi elkezdi a keresést, amint a Bluetooth készen áll.';

  @override
  String get pairingBluetoothUnavailable => 'Ellenőrizd a telefon Bluetooth-beállításait, és próbáld újra.';

  @override
  String get pairingNearbyDevices => 'Közeli eszközök engedélyezése';

  @override
  String get pairingNearbyReason =>
      'Az Ominak erre az engedélyre van szüksége, hogy megtalálja a viselhető eszközödet és csatlakozzon hozzá.';

  @override
  String get pairingLocationReason =>
      'Az Android ezen verziójának helyhozzáférésre van szüksége az Omi megtalálásához.';

  @override
  String get pairingNearbySettings =>
      'A Beállításokban koppints az Engedélyek elemre, és engedélyezd a közeli eszközöket az Omi számára.';

  @override
  String get pairingLocationSettings =>
      'A Beállításokban koppints az Engedélyek elemre, és engedélyezd a helyhozzáférést az Omi számára az alkalmazás használata közben.';

  @override
  String get pairingBluetoothOffTitle => 'Bluetooth bekapcsolása';

  @override
  String get pairingBluetoothWaitingTitle => 'Várakozás a Bluetoothra';

  @override
  String get pairingBluetoothUnavailableTitle => 'A Bluetooth nem érhető el';

  @override
  String get setupGetOmiDevice => 'Omi beszerzése';

  @override
  String get pairingErrorTryAgain => 'Nem sikerült csatlakozni. Próbáljuk újra.';
}
