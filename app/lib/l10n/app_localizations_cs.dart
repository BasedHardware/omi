// ignore: unused_import
import 'package:intl/intl.dart' as intl;
import 'app_localizations.dart';

// ignore_for_file: type=lint

/// The translations for Czech (`cs`).
class AppLocalizationsCs extends AppLocalizations {
  AppLocalizationsCs([String locale = 'cs']) : super(locale);

  @override
  String get chunkTimelineSharing => 'Sdílet zprávy o spolehlivosti nahrávání';

  @override
  String get chunkTimelineSharingDescription =>
      'Odesílejte podpoře Omi časy nahrávání, stav nahrávání na server a stav zařízení, aby mohla prověřit chybějící nahrávky. Hlášení neobsahují zvuk ani přepisy.';

  @override
  String get sessionExpiredSignInAgain => 'Platnost relace vypršela — přihlaste se znovu.';

  @override
  String get appTitle => 'Omi';

  @override
  String get conversationTab => 'Konverzace';

  @override
  String get transcriptTab => 'Přepis';

  @override
  String get actionItemsTab => 'Úkoly';

  @override
  String get deleteConversationTitle => 'Smazat konverzaci?';

  @override
  String get conversationDeleteCloudWarning =>
      'Cloudové kopie se smažou z vašeho účtu a všech synchronizovaných zařízení. Jakmile vyprší čas na vrácení akce, smazání je trvalé.';

  @override
  String get deleteConversationMessage =>
      'Smažou se i související úkoly, nahrávky a vzpomínky. Vzpomínky, které jste napsali nebo upravili, zůstanou.';

  @override
  String get confirm => 'Potvrdit';

  @override
  String get cancel => 'Zrušit';

  @override
  String get ok => 'OK';

  @override
  String get delete => 'Smazat';

  @override
  String get add => 'Přidat';

  @override
  String get update => 'Aktualizovat';

  @override
  String get save => 'Uložit';

  @override
  String get edit => 'Upravit';

  @override
  String get close => 'Zavřít';

  @override
  String get clear => 'Vymazat';

  @override
  String get copyTranscript => 'Kopírovat přepis';

  @override
  String get copySummary => 'Kopírovat shrnutí';

  @override
  String get copyConversationId => 'Kopírovat ID konverzace';

  @override
  String get conversationIdCopied => 'ID konverzace zkopírováno do schránky';

  @override
  String get testPrompt => 'Testovat výzvu';

  @override
  String get reprocessConversation => 'Znovu zpracovat konverzaci';

  @override
  String get deleteConversation => 'Smazat konverzaci';

  @override
  String get contentCopied => 'Obsah zkopírován do schránky';

  @override
  String get failedToUpdateStarred => 'Nepodařilo se aktualizovat stav oblíbených.';

  @override
  String get conversationUrlNotShared => 'URL konverzace nelze sdílet.';

  @override
  String get errorProcessingConversation => 'Chyba při zpracování konverzace. Zkuste to prosím později.';

  @override
  String get noInternetConnection => 'Žádné připojení k internetu';

  @override
  String get unableToDeleteConversation => 'Nelze smazat konverzaci';

  @override
  String get somethingWentWrong => 'Něco se pokazilo! Zkuste to prosím později.';

  @override
  String get copyErrorMessage => 'Kopírovat chybovou zprávu';

  @override
  String get errorCopied => 'Chybová zpráva zkopírována do schránky';

  @override
  String get remaining => 'Zbývá';

  @override
  String get loading => 'Načítání…';

  @override
  String get loadingDuration => 'Načítání délky…';

  @override
  String secondsCount(int count) {
    return '$count sekund';
  }

  @override
  String get people => 'Lidé';

  @override
  String get addNewPerson => 'Přidat novou osobu';

  @override
  String get editPerson => 'Upravit osobu';

  @override
  String get createPersonHint => 'Vytvořte novou osobu a naučte Omi rozpoznat i její řeč!';

  @override
  String get speechProfile => 'Hlasový profil';

  @override
  String sampleNumber(int number) {
    return 'Vzorek $number';
  }

  @override
  String get settings => 'Nastavení';

  @override
  String get language => 'Jazyk';

  @override
  String get selectLanguage => 'Vybrat jazyk';

  @override
  String get deleting => 'Mazání…';

  @override
  String get pleaseCompleteAuthentication =>
      'Dokončete prosím ověření v prohlížeči. Jakmile budete hotovi, vraťte se do aplikace.';

  @override
  String get failedToStartAuthentication => 'Nepodařilo se spustit ověření';

  @override
  String get importStarted => 'Import byl zahájen! Budete informováni, až bude dokončen.';

  @override
  String get failedToStartImport => 'Nepodařilo se spustit import. Zkuste to prosím znovu.';

  @override
  String get couldNotAccessFile => 'K vybranému souboru se nepodařilo získat přístup';

  @override
  String get askOmi => 'Zeptat se Omi';

  @override
  String get done => 'Hotovo';

  @override
  String get disconnected => 'Odpojeno';

  @override
  String get searching => 'Vyhledávání';

  @override
  String get connectDevice => 'Připojit zařízení';

  @override
  String get monthlyLimitReached => 'Dosáhli jste měsíčního limitu.';

  @override
  String get checkUsage => 'Zkontrolovat využití';

  @override
  String get syncingRecordings => 'Synchronizace nahrávek';

  @override
  String get recordingsToSync => 'Nahrávky k synchronizaci';

  @override
  String get allCaughtUp => 'Vše je aktuální';

  @override
  String get sync => 'Synchronizovat';

  @override
  String get pendantUpToDate => 'Přívěsek je aktuální';

  @override
  String get allRecordingsSynced => 'Všechny nahrávky jsou synchronizovány';

  @override
  String get syncingInProgress => 'Probíhá synchronizace';

  @override
  String get readyToSync => 'Připraveno k synchronizaci';

  @override
  String get tapSyncToStart => 'Klepněte na Synchronizovat';

  @override
  String get pendantStopQuestionTitle => 'Proč jste přestali nosit svůj přívěsek?';

  @override
  String get pendantStopReasonUncomfortable => 'Nepohodlné na nošení';

  @override
  String get pendantStopReasonHabit => 'Zapomínal(a) jsem nebo jsem si na to nikdy nezvykl(a)';

  @override
  String get pendantStopReasonCharging => 'Nabíjení je otravné';

  @override
  String get pendantStopReasonValue => 'Není dost užitečný';

  @override
  String get pendantStopReasonDevice => 'Problém se zařízením';

  @override
  String get pendantStopReasonOther => 'Jiné';

  @override
  String get pendantStopOptionalNote => 'Přidejte poznámku (nepovinné)';

  @override
  String get pendantStopSendNote => 'Odeslat poznámku';

  @override
  String get pendantStopQuestionThanks => 'Děkujeme, že jste sdíleli svou zpětnou vazbu';

  @override
  String get pendantNotConnected => 'Přívěsek není připojen. Připojte jej pro synchronizaci.';

  @override
  String get everythingSynced => 'Vše je již synchronizováno.';

  @override
  String get recordingsNotSynced => 'Máte nahrávky, které ještě nejsou synchronizovány.';

  @override
  String get syncingBackground => 'Budeme pokračovat v synchronizaci vašich nahrávek na pozadí.';

  @override
  String get noConversationsYet => 'Zatím žádné konverzace';

  @override
  String get noStarredConversations => 'Žádné konverzace s hvězdičkou';

  @override
  String get starConversationHint =>
      'Chcete-li konverzaci označit hvězdičkou, otevřete ji a klepněte na ikonu hvězdičky v záhlaví.';

  @override
  String get searchConversations => 'Hledat konverzace';

  @override
  String selectedCount(int count) {
    return 'Vybráno: $count';
  }

  @override
  String get merge => 'Sloučit';

  @override
  String get mergeConversations => 'Sloučit konverzace';

  @override
  String mergeConversationsMessage(int count) {
    return 'Tím se spojí $count konverzací do jedné. Původní konverzace budou smazány a nepůjde je obnovit.';
  }

  @override
  String get mergingInBackground => 'Slučování na pozadí. Může to chvíli trvat.';

  @override
  String get failedToStartMerge => 'Nepodařilo se spustit sloučení';

  @override
  String get askAnything => 'Zeptejte se na cokoliv';

  @override
  String get noMessagesYet => 'Zatím žádné zprávy!\nProč nezačít konverzaci?';

  @override
  String get deletingMessages => 'Mazání vašich zpráv z paměti Omi…';

  @override
  String get messageCopied => '✨ Zpráva zkopírována do schránky';

  @override
  String get cannotReportOwnMessage => 'Nemůžete nahlásit vlastní zprávy.';

  @override
  String get reportMessage => 'Nahlásit zprávu';

  @override
  String get reportMessageConfirm => 'Nahlásit tuto zprávu?';

  @override
  String get messageReported => 'Zpráva úspěšně nahlášena.';

  @override
  String get thankYouFeedback => 'Děkujeme za vaši zpětnou vazbu!';

  @override
  String get clearChat => 'Vymazat chat';

  @override
  String get clearChatConfirm => 'Všechny zprávy v tomto chatu budou smazány. Tuto akci nelze vrátit zpět.';

  @override
  String get maxFilesLimit => 'Najednou můžete nahrát pouze 4 soubory';

  @override
  String get chatWithOmi => 'Chat s Omi';

  @override
  String get apps => 'Aplikace';

  @override
  String get noAppsFound => 'Nebyly nalezeny žádné aplikace';

  @override
  String get tryAdjustingSearch => 'Zkuste upravit vyhledávání nebo filtry';

  @override
  String get createYourOwnApp => 'Vytvořte si vlastní aplikaci';

  @override
  String get searchApps => 'Hledat aplikace';

  @override
  String get myApps => 'Vytvořeno mnou';

  @override
  String get installedApps => 'Nainstalované aplikace';

  @override
  String get unableToFetchApps =>
      'Nelze načíst aplikace :(\n\nZkontrolujte prosím připojení k internetu a zkuste to znovu.';

  @override
  String get aboutOmi => 'O Omi';

  @override
  String get privacyPolicy => 'Zásadami ochrany osobních údajů';

  @override
  String get visitWebsite => 'Navštívit web';

  @override
  String get helpOrInquiries => 'Pomoc nebo dotazy?';

  @override
  String get joinCommunity => 'Připojte se ke komunitě!';

  @override
  String get deleteAccountTitle => 'Smazat účet';

  @override
  String get deleteAccountConfirm => 'Opravdu chcete smazat svůj účet?';

  @override
  String get cannotBeUndone => 'Toto nelze vrátit zpět.';

  @override
  String get allDataErased => 'Vaše vzpomínky a konverzace budou vymazány.';

  @override
  String get appsDisconnected => 'Vaše aplikace a integrace budou odpojeny.';

  @override
  String get exportBeforeDelete => 'Před smazáním účtu si můžete exportovat data, ale po smazání je nelze obnovit.';

  @override
  String get deleteAccountCheckbox =>
      'Rozumím tomu, že smazání mého účtu je trvalé a všechna data včetně vzpomínek a konverzací budou ztracena a nelze je obnovit.';

  @override
  String get areYouSure => 'Jste si jisti?';

  @override
  String get deleteAccountFinal =>
      'Tato akce je nevratná a trvale smaže váš účet a všechna související data. Opravdu chcete pokračovat?';

  @override
  String get deleteNow => 'Smazat nyní';

  @override
  String get goBack => 'Zpět';

  @override
  String get checkBoxToConfirm =>
      'Zaškrtněte políčko pro potvrzení, že rozumíte tomu, že smazání účtu je trvalé a nevratné.';

  @override
  String get profile => 'Profil';

  @override
  String get name => 'Jméno';

  @override
  String get email => 'E-mail';

  @override
  String get customVocabulary => 'Vlastní Slovník';

  @override
  String get identifyingOthers => 'Identifikace Ostatních';

  @override
  String get paymentMethods => 'Platební Metody';

  @override
  String get conversationDisplay => 'Zobrazení Konverzací';

  @override
  String get dataPrivacy => 'Soukromí Dat';

  @override
  String get userId => 'ID Uživatele';

  @override
  String get notSet => 'Nenastaveno';

  @override
  String get userIdCopied => 'ID uživatele zkopírováno do schránky';

  @override
  String get systemDefault => 'Výchozí systém';

  @override
  String get planAndUsage => 'Plán a využití';

  @override
  String get offlineSync => 'Offline synchronizace';

  @override
  String get autoSync => 'Automatická synchronizace';

  @override
  String get autoSyncDescription => 'Automaticky synchronizovat offline nahrávky při připojení zařízení';

  @override
  String get omiButtonActions => 'Akce tlačítka Omi';

  @override
  String get deviceSettings => 'Nastavení zařízení';

  @override
  String get integrations => 'Integrace';

  @override
  String get suggestFeature => 'Navrhnout funkci';

  @override
  String get helpCenter => 'Centrum nápovědy';

  @override
  String get developerSettings => 'Vývojářské nastavení';

  @override
  String get getOmiForMac => 'Získat Omi pro Mac';

  @override
  String get referralProgram => 'Doporučovací program';

  @override
  String get signOut => 'Odhlásit Se';

  @override
  String get appAndDeviceCopied => 'Podrobnosti o aplikaci a zařízení zkopírovány';

  @override
  String get wrapped2025 => 'Shrnutí 2025';

  @override
  String get yourPrivacyYourControl => 'Vaše soukromí, vaše kontrola';

  @override
  String get learnMore => 'Dozvědět se více…';

  @override
  String get dataProtectionLevel => 'Úroveň ochrany dat';

  @override
  String get appAccess => 'Přístup aplikací';

  @override
  String get appAccessDesc =>
      'Následující aplikace mají přístup k vašim datům. Klepnutím na aplikaci spravujete její oprávnění.';

  @override
  String get noAppsExternalAccess => 'Žádné nainstalované aplikace nemají externí přístup k vašim datům.';

  @override
  String get deviceName => 'Název zařízení';

  @override
  String get deviceId => 'ID zařízení';

  @override
  String get firmware => 'Firmware';

  @override
  String get sdCardSync => 'Synchronizace SD karty';

  @override
  String get hardwareRevision => 'Revize hardwaru';

  @override
  String get modelNumber => 'Číslo modelu';

  @override
  String get manufacturer => 'Výrobce';

  @override
  String get doubleTap => 'Dvojité klepnutí';

  @override
  String get ledBrightness => 'Jas LED';

  @override
  String get micGain => 'Zesílení mikrofonu';

  @override
  String get disconnect => 'Odpojit';

  @override
  String get forgetDevice => 'Zapomenout zařízení';

  @override
  String get chargingIssues => 'Problémy s nabíjením';

  @override
  String get disconnectDevice => 'Odpojit zařízení';

  @override
  String get unpairDevice => 'Zrušit párování zařízení';

  @override
  String get unpairAndForget => 'Zrušit párování a zapomenout zařízení';

  @override
  String get deviceDisconnectedMessage => 'Vaše Omi bylo odpojeno 😔';

  @override
  String get deviceUnpairedMessage =>
      'Párování zařízení zrušeno. Přejděte do Nastavení > Bluetooth a zapomeňte zařízení pro dokončení zrušení párování.';

  @override
  String get unpairDialogTitle => 'Zrušit párování zařízení';

  @override
  String get unpairDialogMessage =>
      'Tím se zruší párování zařízení, aby mohlo být připojeno k jinému telefonu. Budete muset přejít do Nastavení > Bluetooth a zapomenout zařízení pro dokončení procesu.';

  @override
  String get deviceLastKnownLocation => 'Poslední známá poloha';

  @override
  String get deviceApproximateLocation => 'Přibližná poslední poloha';

  @override
  String deviceLastSeenWhen(String when) {
    return 'Naposledy viděno $when';
  }

  @override
  String get deviceLastSeenJustNow => 'Naposledy viděno právě teď';

  @override
  String deviceLocationSavedWhen(String when) {
    return 'Poloha uložena $when, před odpojením zařízení';
  }

  @override
  String get openInMaps => 'Otevřít v Mapách';

  @override
  String get deviceSaveLastLocation => 'Uložit poslední polohu';

  @override
  String get deviceSaveLastLocationDesc =>
      'Povolte přístup k poloze, abyste příště viděli, kde se vaše zařízení odpojí.';

  @override
  String get deviceNotConnected => 'Zařízení není připojeno';

  @override
  String get connectDeviceMessage => 'Připojte své zařízení Omi pro přístup\nk nastavením a přizpůsobení zařízení';

  @override
  String get deviceInfoSection => 'Informace o zařízení';

  @override
  String get customizationSection => 'Přizpůsobení';

  @override
  String get hardwareSection => 'Hardware';

  @override
  String get v2Undetected => 'Offline synchronizace není k dispozici';

  @override
  String get v2UndetectedMessage =>
      'Offline synchronizace vyžaduje připojené zařízení Omi s úložištěm na SD kartě. Vaše aktuální zařízení ji nepodporuje.';

  @override
  String get endConversation => 'Ukončit konverzaci';

  @override
  String get pauseResume => 'Pozastavit/Obnovit';

  @override
  String get starConversation => 'Označit konverzaci hvězdičkou';

  @override
  String get doubleTapAction => 'Akce dvojitého klepnutí';

  @override
  String get endAndProcess => 'Ukončit a zpracovat konverzaci';

  @override
  String get pauseResumeRecording => 'Pozastavit/Obnovit nahrávání';

  @override
  String get starOngoing => 'Označit probíhající konverzaci hvězdičkou';

  @override
  String get off => 'Vyp';

  @override
  String get max => 'Maximum';

  @override
  String get mute => 'Ztlumit';

  @override
  String get quiet => 'Tiché';

  @override
  String get normal => 'Normální';

  @override
  String get high => 'Vysoké';

  @override
  String get micGainDescMuted => 'Mikrofon je ztlumený';

  @override
  String get micGainDescLow => 'Velmi tiché - pro hlučná prostředí';

  @override
  String get micGainDescModerate => 'Tiché - pro mírný hluk';

  @override
  String get micGainDescNeutral => 'Neutrální - vyvážené nahrávání';

  @override
  String get micGainDescSlightlyBoosted => 'Mírně zesílené - běžné použití';

  @override
  String get micGainDescBoosted => 'Zesílené - pro tichá prostředí';

  @override
  String get micGainDescHigh => 'Vysoké - pro vzdálené nebo tiché hlasy';

  @override
  String get micGainDescVeryHigh => 'Velmi vysoké - pro velmi tiché zdroje';

  @override
  String get micGainDescMax => 'Maximum - používejte opatrně';

  @override
  String get developerSettingsTitle => 'Nastavení pro vývojáře';

  @override
  String get saving => 'Ukládání…';

  @override
  String get beta => 'BETA';

  @override
  String get transcription => 'Přepis';

  @override
  String get conversationTimeout => 'Časový limit konverzace';

  @override
  String get conversationTimeoutConfig => 'Jak dlouho Omi čeká na tichu, než konverzaci ukončí';

  @override
  String get importData => 'Importovat data';

  @override
  String get debugDiagnostics => 'Ladění a diagnostika';

  @override
  String get endpointUrl => 'URL koncového bodu';

  @override
  String get noApiKeys => 'Zatím žádné API klíče';

  @override
  String get createKeyToStart => 'Vytvořte klíč pro začátek';

  @override
  String get createKey => 'Vytvořit Klíč';

  @override
  String get docs => 'Dokumentace';

  @override
  String get yourOmiInsights => 'Vaše přehledy Omi';

  @override
  String get today => 'Dnes';

  @override
  String get thisMonth => 'Tento měsíc';

  @override
  String get thisYear => 'Letos';

  @override
  String get allTime => 'Vždy';

  @override
  String get noActivityYet => 'Zatím žádná aktivita';

  @override
  String get startConversationToSeeInsights => 'Začněte konverzaci s Omi,\nabyste zde viděli své přehledy využití.';

  @override
  String get listening => 'Naslouchání';

  @override
  String get listeningSubtitle => 'Celková doba, po kterou Omi aktivně naslouchalo.';

  @override
  String get understanding => 'Porozumění';

  @override
  String get providing => 'Poskytování';

  @override
  String get providingSubtitle => 'Úkoly a poznámky automaticky zachycené.';

  @override
  String get remembering => 'Zapamatování';

  @override
  String get unlimitedPlan => 'Omi Pro';

  @override
  String get managePlan => 'Spravovat plán';

  @override
  String cancelAtPeriodEnd(String date) {
    return 'Váš plán bude zrušen dne $date.';
  }

  @override
  String get basicPlan => 'Bezplatný plán';

  @override
  String usageLimitMessage(String used, int limit) {
    return 'Využito $used z $limit min';
  }

  @override
  String get upgrade => 'Upgradovat';

  @override
  String get upgradeToUnlimited => 'Upgrade na Omi Pro';

  @override
  String basicPlanDesc(int limit) {
    return 'Váš plán zahrnuje $limit bezplatných minut měsíčně. Upgradujte pro neomezený přístup.';
  }

  @override
  String get shareStatsMessage => 'Sdílím své statistiky Omi! (omi.me - váš AI asistent, který je vždy online)';

  @override
  String get sharePeriodToday => 'Dnes Omi:';

  @override
  String get sharePeriodMonth => 'Tento měsíc Omi:';

  @override
  String get sharePeriodYear => 'Letos Omi:';

  @override
  String get sharePeriodAllTime => 'Dosud Omi:';

  @override
  String shareStatsListened(String minutes) {
    return '🎧 Naslouchalo $minutes minut';
  }

  @override
  String shareStatsWords(String words) {
    return '🧠 Porozumělo $words slovům';
  }

  @override
  String shareStatsInsights(String count) {
    return '✨ Poskytlo $count přehledů';
  }

  @override
  String shareStatsMemories(String count) {
    return '📚 Zapamatovalo si $count vzpomínek';
  }

  @override
  String get debugLogs => 'Protokoly ladění';

  @override
  String get debugLogsAutoDelete => 'Automaticky se smažou po 3 dnech.';

  @override
  String get noLogFilesFound => 'Nebyly nalezeny žádné soubory protokolu.';

  @override
  String get omiDebugLog => 'Protokol ladění Omi';

  @override
  String get logShared => 'Protokol sdílen';

  @override
  String get selectLogFile => 'Vybrat soubor protokolu';

  @override
  String get shareLogs => 'Sdílet protokoly';

  @override
  String get debugLogCleared => 'Protokol ladění vymazán';

  @override
  String get exportStarted => 'Export zahájen. Může to trvat několik sekund…';

  @override
  String get exportAllData => 'Exportovat všechna data';

  @override
  String get exportDataDesc => 'Exportovat konverzace do souboru JSON';

  @override
  String get exportedConversations => 'Exportované konverzace z Omi';

  @override
  String get exportShared => 'Export sdílen';

  @override
  String get deleteKnowledgeGraphTitle => 'Smazat graf znalostí?';

  @override
  String get knowledgeGraphDeleted => 'Graf znalostí smazán';

  @override
  String deleteGraphFailed(String error) {
    return 'Smazání grafu se nezdařilo: $error';
  }

  @override
  String get deleteKnowledgeGraph => 'Smazat graf znalostí';

  @override
  String get mcp => 'MCP';

  @override
  String get mcpServer => 'Server MCP';

  @override
  String get mcpServerDesc => 'Připojit AI asistenty k vašim datům';

  @override
  String get serverUrl => 'URL serveru';

  @override
  String get urlCopied => 'URL zkopírována';

  @override
  String get apiKeyAuth => 'Ověření API klíčem';

  @override
  String get header => 'Záhlaví';

  @override
  String get authorizationBearer => 'Authorization: Bearer <klíč>';

  @override
  String get oauth => 'OAuth';

  @override
  String get clientId => 'ID klienta';

  @override
  String get clientSecret => 'Tajný klíč klienta';

  @override
  String get useMcpApiKey => 'Použijte svůj MCP API klíč';

  @override
  String get webhooks => 'Webhooky';

  @override
  String get conversationEvents => 'Události konverzace';

  @override
  String get newConversationCreated => 'Vytvořena nová konverzace';

  @override
  String get realtimeTranscript => 'Přepis v reálném čase';

  @override
  String get transcriptReceived => 'Přepis přijat';

  @override
  String get audioBytes => 'Audio bajty';

  @override
  String get audioDataReceived => 'Audio data přijata';

  @override
  String get intervalSeconds => 'Interval (sekundy)';

  @override
  String get daySummary => 'Denní souhrn';

  @override
  String get summaryGenerated => 'Souhrn vygenerován';

  @override
  String get claudeDesktop => 'Claude Desktop';

  @override
  String get copyConfig => 'Kopírovat konfiguraci';

  @override
  String get configCopied => 'Konfigurace zkopírována do schránky';

  @override
  String get listeningMins => 'Naslouchání (min)';

  @override
  String get understandingWords => 'Porozumění (slova)';

  @override
  String get insights => 'Postřehy';

  @override
  String get memories => 'Vzpomínky';

  @override
  String minsUsedThisMonth(String used, int limit) {
    return 'Tento měsíc využito $used z $limit min';
  }

  @override
  String get visibility => 'Viditelnost';

  @override
  String get visibilitySubtitle => 'Kontrolujte, které konverzace se zobrazují ve vašem seznamu';

  @override
  String get showShortConversations => 'Zobrazit krátké konverzace';

  @override
  String get showShortConversationsDesc => 'Zobrazit konverzace kratší než prahová hodnota';

  @override
  String get showDiscardedConversations => 'Zobrazit filtrované konverzace';

  @override
  String get showDiscardedConversationsDesc =>
      'Zahrnout filtrované konverzace a konverzace s hlukem na pozadí na domovské obrazovce';

  @override
  String get shortConversationThreshold => 'Prahová hodnota krátkých konverzací';

  @override
  String get shortConversationThresholdSubtitle =>
      'Konverzace kratší než tato hodnota budou skryty, pokud nejsou výše povoleny';

  @override
  String get durationThreshold => 'Prahová hodnota trvání';

  @override
  String get durationThresholdDesc => 'Skrýt konverzace kratší než tato hodnota';

  @override
  String minLabel(int count) {
    return '$count min';
  }

  @override
  String get customVocabularyTitle => 'Vlastní slovník';

  @override
  String get addWords => 'Přidat slova';

  @override
  String get addWordsDesc => 'Jména, výrazy nebo neobvyklá slova';

  @override
  String get vocabularyHint => 'Omi, Callie, OpenAI';

  @override
  String get connect => 'Připojit';

  @override
  String get comingSoon => 'Již brzy';

  @override
  String get integrationsFooter => 'Připojte své aplikace k zobrazení dat a metrik v chatu.';

  @override
  String get completeAuthInBrowser =>
      'Dokončete prosím ověření v prohlížeči. Jakmile budete hotovi, vraťte se do aplikace.';

  @override
  String failedToStartAuth(String appName) {
    return 'Nepodařilo se spustit ověření $appName';
  }

  @override
  String disconnectAppTitle(String appName) {
    return 'Odpojit $appName?';
  }

  @override
  String disconnectAppMessage(String appName) {
    return '$appName můžete kdykoli znovu připojit.';
  }

  @override
  String disconnectedFrom(String appName) {
    return 'Odpojeno od $appName';
  }

  @override
  String get failedToDisconnect => 'Nepodařilo se odpojit';

  @override
  String connectTo(String appName) {
    return 'Připojit k $appName';
  }

  @override
  String authAccessMessage(String appName) {
    return 'Budete muset autorizovat Omi pro přístup k vašim datům $appName. Tím se otevře váš prohlížeč pro ověření.';
  }

  @override
  String get continueAction => 'Pokračovat';

  @override
  String get languageTitle => 'Jazyk';

  @override
  String get primaryLanguage => 'Hlavní jazyk';

  @override
  String get automaticTranslation => 'Automatický překlad';

  @override
  String get detectLanguages => 'Detekovat 10+ jazyků';

  @override
  String get authorizeSavingRecordings => 'Autorizovat ukládání nahrávek';

  @override
  String get thanksForAuthorizing => 'Děkujeme za autorizaci!';

  @override
  String get needYourPermission => 'Potřebujeme vaše povolení';

  @override
  String get alreadyGavePermission =>
      'Již jste nám dali povolení k ukládání vašich nahrávek. Zde je připomenutí, proč to potřebujeme:';

  @override
  String get wouldLikePermission => 'Rádi bychom vaše povolení k ukládání vašich hlasových nahrávek. Zde je proč:';

  @override
  String get improveSpeechProfile => 'Vylepšit váš hlasový profil';

  @override
  String get improveSpeechProfileDesc =>
      'Nahrávky používáme k dalšímu trénování a vylepšování vašeho osobního hlasového profilu.';

  @override
  String get trainFamilyProfiles => 'Trénovat profily pro přátele a rodinu';

  @override
  String get trainFamilyProfilesDesc =>
      'Vaše nahrávky nám pomáhají rozpoznat a vytvářet profily pro vaše přátele a rodinu.';

  @override
  String get enhanceTranscriptAccuracy => 'Zvýšit přesnost přepisu';

  @override
  String get legalNotice =>
      'Právní upozornění: Legálnost nahrávání a ukládání hlasových dat se může lišit v závislosti na vaší lokalitě a způsobu použití této funkce. Je vaší odpovědností zajistit dodržování místních zákonů a předpisů.';

  @override
  String get alreadyAuthorized => 'Již autorizováno';

  @override
  String get authorize => 'Autorizovat';

  @override
  String get revokeAuthorization => 'Zrušit autorizaci';

  @override
  String get authorizationSuccessful => 'Autorizace úspěšná!';

  @override
  String get failedToAuthorize => 'Autorizace se nezdařila. Zkuste to prosím znovu.';

  @override
  String get authorizationRevoked => 'Autorizace zrušena.';

  @override
  String get recordingsDeleted => 'Nahrávky smazány.';

  @override
  String get failedToRevoke => 'Zrušení autorizace se nezdařilo. Zkuste to prosím znovu.';

  @override
  String get permissionRevokedTitle => 'Povolení zrušeno';

  @override
  String get permissionRevokedMessage => 'Chcete, abychom odstranili také všechny vaše existující nahrávky?';

  @override
  String get yes => 'Ano';

  @override
  String get editName => 'Upravit jméno';

  @override
  String get howShouldOmiCallYou => 'Jak vás má Omi oslovovat?';

  @override
  String get enterYourName => 'Zadejte své jméno';

  @override
  String get nameCannotBeEmpty => 'Jméno nemůže být prázdné';

  @override
  String get nameUpdatedSuccessfully => 'Jméno úspěšně aktualizováno!';

  @override
  String calendarReadSelectionHelp(String calendar) {
    return 'Číst vybrané kalendáře. Nové události používají $calendar.';
  }

  @override
  String get calendarSettings => 'Nastavení kalendáře';

  @override
  String get calendarProviders => 'Poskytovatelé kalendáře';

  @override
  String get macOsCalendar => 'Kalendář macOS';

  @override
  String get connectMacOsCalendar => 'Připojit váš místní kalendář macOS';

  @override
  String get googleCalendar => 'Kalendář Google';

  @override
  String get syncGoogleAccount => 'Synchronizovat s vaším účtem Google';

  @override
  String get showMeetingsMenuBar => 'Zobrazit nadcházející schůzky v menu baru';

  @override
  String get showMeetingsMenuBarDesc => 'Zobrazit vaši další schůzku a čas do jejího začátku v menu baru macOS';

  @override
  String get showEventsNoParticipants => 'Zobrazit události bez účastníků';

  @override
  String get showEventsNoParticipantsDesc =>
      'Pokud je povoleno, Již brzy zobrazuje události bez účastníků nebo video odkazu.';

  @override
  String get yourMeetings => 'Vaše schůzky';

  @override
  String get refresh => 'Obnovit';

  @override
  String get noUpcomingMeetings => 'Žádné nadcházející schůzky';

  @override
  String get checkingNextDays => 'Kontrola dalších 30 dnů';

  @override
  String get tomorrow => 'Zítra';

  @override
  String get googleCalendarComingSoon => 'Integrace s Kalendářem Google již brzy!';

  @override
  String connectedAsUser(String userId) {
    return 'Připojeno jako uživatel: $userId';
  }

  @override
  String get defaultWorkspace => 'Výchozí pracovní prostor';

  @override
  String get tasksCreatedInWorkspace => 'Úkoly budou vytvořeny v tomto pracovním prostoru';

  @override
  String get defaultProjectOptional => 'Výchozí projekt (volitelné)';

  @override
  String get leaveUnselectedTasks => 'Ponechte nevybrané pro vytváření úkolů bez projektu';

  @override
  String get noProjectsInWorkspace => 'V tomto pracovním prostoru nebyly nalezeny žádné projekty';

  @override
  String get conversationTimeoutDesc => 'Vyberte, jak dlouho čekat v tichosti před automatickým ukončením konverzace:';

  @override
  String get timeout2Minutes => '2 minuty';

  @override
  String get timeout2MinutesDesc => 'Ukončit konverzaci po 2 minutách ticha';

  @override
  String get timeout5Minutes => '5 minut';

  @override
  String get timeout5MinutesDesc => 'Ukončit konverzaci po 5 minutách ticha';

  @override
  String get timeout10Minutes => '10 minut';

  @override
  String get timeout10MinutesDesc => 'Ukončit konverzaci po 10 minutách ticha';

  @override
  String get timeout30Minutes => '30 minut';

  @override
  String get timeout30MinutesDesc => 'Ukončit konverzaci po 30 minutách ticha';

  @override
  String get timeout4Hours => '4 hodiny';

  @override
  String get timeout4HoursDesc => 'Ukončit konverzaci po 4 hodinách ticha';

  @override
  String get conversationEndAfterHours => 'Konverzace nyní skončí po 4 hodinách ticha';

  @override
  String conversationEndAfterMinutes(int minutes) {
    return 'Konverzace nyní skončí po $minutes minutě/minutách ticha';
  }

  @override
  String get tellUsPrimaryLanguage => 'Řekněte nám svůj primární jazyk';

  @override
  String get languageForTranscription => 'Omi tento jazyk používá pro přepis, shrnutí a vzpomínky.';

  @override
  String get singleLanguageModeInfo => 'Režim jednoho jazyka je povolen. Překlad je zakázán pro vyšší přesnost.';

  @override
  String get searchLanguageHint => 'Hledat jazyk podle názvu nebo kódu';

  @override
  String get noLanguagesFound => 'Nebyly nalezeny žádné jazyky';

  @override
  String get skip => 'Přeskočit';

  @override
  String languageSetTo(String language) {
    return 'Jazyk nastaven na $language';
  }

  @override
  String get failedToSetLanguage => 'Nastavení jazyka se nezdařilo';

  @override
  String appSettings(String appName) {
    return 'Nastavení $appName';
  }

  @override
  String disconnectFromApp(String appName) {
    return 'Odpojit od $appName?';
  }

  @override
  String disconnectFromAppDesc(String appName) {
    return 'Tím se odstraní vaše ověření $appName. Pro opětovné použití se budete muset znovu připojit.';
  }

  @override
  String connectedToApp(String appName) {
    return 'Připojeno k $appName';
  }

  @override
  String get account => 'Účet';

  @override
  String actionItemsSyncedTo(String appName) {
    return 'Vaše úkoly budou synchronizovány s vaším účtem $appName';
  }

  @override
  String get defaultSpace => 'Výchozí prostor';

  @override
  String get selectSpaceInWorkspace => 'Vyberte prostor ve vašem pracovním prostoru';

  @override
  String get noSpacesInWorkspace => 'V tomto pracovním prostoru nebyly nalezeny žádné prostory';

  @override
  String get defaultList => 'Výchozí seznam';

  @override
  String get tasksAddedToList => 'Úkoly budou přidány do tohoto seznamu';

  @override
  String get noListsInSpace => 'V tomto prostoru nebyly nalezeny žádné seznamy';

  @override
  String failedToLoadRepos(String error) {
    return 'Načtení repozitářů se nezdařilo: $error';
  }

  @override
  String get defaultRepoSaved => 'Výchozí repozitář uložen';

  @override
  String get failedToSaveDefaultRepo => 'Uložení výchozího repozitáře se nezdařilo';

  @override
  String get defaultRepository => 'Výchozí repozitář';

  @override
  String get selectDefaultRepoDesc =>
      'Vyberte výchozí repozitář pro vytváření problémů. Při vytváření problémů můžete stále specifikovat jiný repozitář.';

  @override
  String get noReposFound => 'Nenalezeny žádné repozitáře';

  @override
  String get private => 'Soukromé';

  @override
  String updatedDate(String date) {
    return 'Aktualizováno $date';
  }

  @override
  String get yesterday => 'Včera';

  @override
  String daysAgo(int count) {
    return 'před $count dny';
  }

  @override
  String get oneWeekAgo => 'před 1 týdnem';

  @override
  String weeksAgo(int count) {
    return 'před $count týdny';
  }

  @override
  String get oneMonthAgo => 'před 1 měsícem';

  @override
  String monthsAgo(int count) {
    return 'před $count měsíci';
  }

  @override
  String get issuesCreatedInRepo => 'Problémy budou vytvořeny ve vašem výchozím repozitáři';

  @override
  String get taskIntegrations => 'Integrace úkolů';

  @override
  String get configureSettings => 'Nakonfigurovat nastavení';

  @override
  String get completeAuthBrowser =>
      'Dokončete prosím ověření v prohlížeči. Jakmile budete hotovi, vraťte se do aplikace.';

  @override
  String failedToStartAppAuth(String appName) {
    return 'Spuštění ověření $appName se nezdařilo';
  }

  @override
  String connectToAppTitle(String appName) {
    return 'Připojit k $appName';
  }

  @override
  String authorizeOmiForTasks(String appName) {
    return 'Budete muset autorizovat Omi k vytváření úkolů ve vašem účtu $appName. Tím se otevře váš prohlížeč pro ověření.';
  }

  @override
  String get continueButton => 'Pokračovat';

  @override
  String appIntegration(String appName) {
    return 'Integrace $appName';
  }

  @override
  String integrationComingSoon(String appName) {
    return 'Aplikace $appName zatím není podporována.';
  }

  @override
  String get gotIt => 'Rozumím';

  @override
  String get tasksExportedOneApp => 'Úkoly lze exportovat do jedné aplikace najednou.';

  @override
  String get completeYourUpgrade => 'Dokončete svůj upgrade';

  @override
  String get importConfiguration => 'Importovat konfiguraci';

  @override
  String get exportConfiguration => 'Exportovat konfiguraci';

  @override
  String get bringYourOwn => 'Přineste si vlastní';

  @override
  String get payYourSttProvider => 'V Omi zdarma. Poskytovateli přepisu platíte přímo.';

  @override
  String get omiUnlimited => 'Omi Unlimited';

  @override
  String get hostRequired => 'Host je povinný';

  @override
  String get validPortRequired => 'Je vyžadován platný port';

  @override
  String get validWebsocketUrlRequired => 'Je vyžadována platná URL WebSocket (wss://)';

  @override
  String get apiUrlRequired => 'URL API je povinná';

  @override
  String get apiKeyRequired => 'API klíč je povinný';

  @override
  String get invalidJsonConfig => 'Neplatná konfigurace JSON';

  @override
  String errorSaving(String error) {
    return 'Chyba při ukládání: $error';
  }

  @override
  String get configCopiedToClipboard => 'Konfigurace zkopírována do schránky';

  @override
  String get pasteJsonConfig => 'Vložte níže svou konfiguraci JSON:';

  @override
  String get addApiKeyAfterImport => 'Po importu budete muset přidat svůj vlastní API klíč';

  @override
  String get paste => 'Vložit';

  @override
  String get import => 'Importovat';

  @override
  String get invalidProviderInConfig => 'Neplatný poskytovatel v konfiguraci';

  @override
  String importedConfig(String providerName) {
    return 'Importována konfigurace $providerName';
  }

  @override
  String invalidJson(String error) {
    return 'Neplatný JSON: $error';
  }

  @override
  String get provider => 'Poskytovatel';

  @override
  String get live => 'Živě';

  @override
  String get onDevice => 'Na zařízení';

  @override
  String get apiUrl => 'URL API';

  @override
  String get enterSttHttpEndpoint => 'Zadejte koncový bod HTTP vašeho STT';

  @override
  String get websocketUrl => 'URL WebSocket';

  @override
  String get enterLiveSttWebsocket => 'Zadejte WebSocket koncový bod vašeho živého STT';

  @override
  String get apiKey => 'API klíč';

  @override
  String get enterApiKey => 'Zadejte svůj API klíč';

  @override
  String get storedLocallyNeverShared =>
      'Klíč API je uložen v tomto telefonu a odesílá se vašemu poskytovateli přepisu.';

  @override
  String get host => 'Hostitel';

  @override
  String get port => 'Port';

  @override
  String get advanced => 'Pokročilé';

  @override
  String get configuration => 'Konfigurace';

  @override
  String get requestConfiguration => 'Konfigurace požadavku';

  @override
  String get responseSchema => 'Schéma odpovědi';

  @override
  String get modified => 'Upraveno';

  @override
  String get resetRequestConfig => 'Obnovit výchozí konfiguraci požadavku';

  @override
  String get logs => 'Protokoly';

  @override
  String get logsCopied => 'Protokoly zkopírovány';

  @override
  String get noLogsYet => 'Zatím žádné protokoly. Nahrajte něco a uvidíte požadavky vašemu poskytovateli přepisu.';

  @override
  String deviceUsesCodec(String device, String reason) {
    return '$device nahrává ve formátu, který tento poskytovatel nedokáže číst ($reason), proto se místo něj použije přepis Omi.';
  }

  @override
  String get omiTranscription => 'Přepis Omi';

  @override
  String get instantSpeakerLabels => 'Okamžité štítky mluvčích';

  @override
  String get languageTranslation => 'Překlad 100+ jazyků';

  @override
  String get autoLanguageDetection => 'Automatická detekce jazyka';

  @override
  String get saveChanges => 'Uložit změny';

  @override
  String get resetToDefault => 'Obnovit výchozí';

  @override
  String get viewTemplate => 'Zobrazit šablonu';

  @override
  String get trySomethingLike => 'Zkuste něco jako…';

  @override
  String get tryIt => 'Vyzkoušejte to';

  @override
  String get creatingPlan => 'Vytváření plánu';

  @override
  String get developingLogic => 'Vývoj logiky';

  @override
  String get designingApp => 'Navrhování aplikace';

  @override
  String get generatingIconStep => 'Generování ikony';

  @override
  String get finalTouches => 'Závěrečné úpravy';

  @override
  String get processing => 'Zpracování';

  @override
  String get features => 'Funkce';

  @override
  String get creatingYourApp => 'Vytváření vaší aplikace…';

  @override
  String get generatingIcon => 'Generování ikony…';

  @override
  String get whatShouldWeMake => 'Co bychom měli vytvořit?';

  @override
  String get appName => 'App Name';

  @override
  String get description => 'Popis';

  @override
  String get publicLabel => 'Veřejné';

  @override
  String get privateLabel => 'Soukromé';

  @override
  String get free => 'Zdarma';

  @override
  String get perMonth => '/ Měsíc';

  @override
  String get tailoredConversationSummaries => 'Přizpůsobená shrnutí konverzací';

  @override
  String get customChatbotPersonality => 'Vlastní osobnost chatbota';

  @override
  String get makePublic => 'Zveřejnit';

  @override
  String get anyoneCanDiscover => 'Kdokoli může objevit vaši aplikaci';

  @override
  String get onlyYouCanUse => 'Pouze vy můžete používat tuto aplikaci';

  @override
  String get paidApp => 'Placená aplikace';

  @override
  String get usersPayToUse => 'Uživatelé platí za použití vaší aplikace';

  @override
  String get freeForEveryone => 'Zdarma pro všechny';

  @override
  String get perMonthLabel => '/ měsíc';

  @override
  String get creating => 'Vytváření…';

  @override
  String get createApp => 'Vytvořit aplikaci';

  @override
  String get searchingForDevices => 'Hledání zařízení';

  @override
  String devicesFoundNearby(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'zařízení',
      one: 'zařízení',
    );
    return '$count $_temp0 poblíž';
  }

  @override
  String get pairingSuccessful => 'Jste připojeni!';

  @override
  String errorConnectingAppleWatch(String error) {
    return 'Chyba při připojování k Apple Watch: $error';
  }

  @override
  String get dontShowAgain => 'Znovu nezobrazovat';

  @override
  String get iUnderstand => 'Rozumím';

  @override
  String get enableBluetooth => 'Povolit Bluetooth';

  @override
  String get bluetoothNeeded =>
      'Omi potřebuje Bluetooth pro připojení k vašemu nositelného zařízení. Povolte prosím Bluetooth a zkuste to znovu.';

  @override
  String get contactSupport => 'Kontaktovat podporu?';

  @override
  String get connectLater => 'Připojit později';

  @override
  String get grantPermissions => 'Udělit oprávnění';

  @override
  String get backgroundActivity => 'Aktivita na pozadí';

  @override
  String get backgroundActivityDesc =>
      'Omi může pokračovat v nahrávání, i když máte vypnutou obrazovku nebo používáte jinou aplikaci.';

  @override
  String get locationAccess => 'Přístup k poloze';

  @override
  String get locationAccessDesc => 'Aby Omi mohl zaznamenat, kde vaše konverzace probíhaly.';

  @override
  String get notifications => 'Oznámení';

  @override
  String get notificationsDesc =>
      'Aby vám Omi mohl posílat shrnutí konverzací, připomínky úkolů a odpovědi z vašich aplikací.';

  @override
  String get locationServiceDisabled => 'Služba určování polohy zakázána';

  @override
  String get locationServiceDisabledDesc => 'Polohové služby jsou na tomto zařízení vypnuté. Zapněte je v Nastavení.';

  @override
  String get backgroundLocationDenied => 'Přístup k poloze na pozadí odepřen';

  @override
  String get backgroundLocationDeniedDesc =>
      'Přejděte do nastavení zařízení a nastavte oprávnění k poloze na \"Vždy povolit\"';

  @override
  String get lovingOmi => 'Líbí se vám Omi?';

  @override
  String get maybeLater => 'Možná později';

  @override
  String get speechProfileIntro => 'Omi potřebuje poznat vaše cíle a váš hlas. Později to budete moci upravit.';

  @override
  String get getStarted => 'Začít';

  @override
  String get allDone => 'Vše hotovo!';

  @override
  String get skipThisQuestion => 'Přeskočit tuto otázku';

  @override
  String get skipForNow => 'Přeskočit';

  @override
  String get connectionError => 'Chyba připojení';

  @override
  String get connectionErrorDesc =>
      'Nepodařilo se připojit k serveru. Zkontrolujte prosím připojení k internetu a zkuste to znovu.';

  @override
  String get invalidRecordingMultipleSpeakers => 'Detekována neplatná nahrávka';

  @override
  String get multipleSpeakersDesc =>
      'Zdá se, že v nahrávce je více mluvčích. Ujistěte se prosím, že jste na tichém místě, a zkuste to znovu.';

  @override
  String get discardedOnlyRecording => 'That recording was too short or empty to keep.';

  @override
  String get tooShortDesc => 'Není detekován dostatek řeči. Mluvte prosím více a zkuste to znovu.';

  @override
  String get invalidRecordingDesc => 'Ujistěte se prosím, že mluvíte alespoň 5 sekund a ne více než 90.';

  @override
  String get areYouThere => 'Jste tam?';

  @override
  String get noSpeechDesc =>
      'Nemohli jsme detekovat žádnou řeč. Ujistěte se prosím, že mluvíte alespoň 10 sekund a ne více než 3 minuty.';

  @override
  String get connectionLost => 'Spojení ztraceno';

  @override
  String get connectionLostDesc =>
      'Spojení bylo přerušeno. Zkontrolujte prosím připojení k internetu a zkuste to znovu.';

  @override
  String get tryAgain => 'Zkusit znovu';

  @override
  String get connectOmiOmiGlass => 'Připojit Omi / OmiGlass';

  @override
  String get continueWithoutDevice => 'Pokračovat bez zařízení';

  @override
  String get permissionsRequired => 'Vyžadována oprávnění';

  @override
  String get permissionsRequiredDesc =>
      'Tato aplikace potřebuje oprávnění Bluetooth a Poloha, aby fungovala správně. Povolte je prosím v nastavení.';

  @override
  String get openSettings => 'Otevřít nastavení';

  @override
  String get whatsYourName => 'Jak se jmenujete?';

  @override
  String get speakTranscribeSummarize => 'Vy mluvíte. Omi si dělá poznámky.';

  @override
  String get signInWithApple => 'Přihlásit se přes Apple';

  @override
  String get signInWithGoogle => 'Přihlásit se přes Google';

  @override
  String get byContinuingAgree => 'Pokračováním souhlasíte s našimi ';

  @override
  String get termsOfUse => 'Podmínkami použití';

  @override
  String get omiYourAiCompanion => 'Omi – Váš AI společník';

  @override
  String get captureEveryMoment => 'Omi nahrává vaše konverzace a za vás\nsepíše shrnutí a úkoly.';

  @override
  String get appleWatchSetup => 'Nastavení Apple Watch';

  @override
  String get permissionRequestedExclaim => 'Zpět na vaše Apple Watch';

  @override
  String get microphonePermission => 'Nechte Omi, ať vás slyší';

  @override
  String get permissionGrantedNow => 'Otevřete Omi na Apple Watch a potom zde klepněte na Pokračovat.';

  @override
  String get needMicrophonePermission =>
      'Omi potřebuje přístup k mikrofonu, aby nahrával konverzace. Klepněte na Pokračovat a potom zvolte, zda přístup na vašem iPhonu povolíte. Pokud se Omi na hodinkách zavře, otevřete ho znovu.';

  @override
  String get grantPermissionButton => 'Pokračovat';

  @override
  String get needHelp => 'Potřebujete pomoc?';

  @override
  String get troubleshootingSteps =>
      'Nainstalujte a otevřete Omi na hodinkách. Pokud chcete nahrávat, povolte přístup k mikrofonu. Pokud se aplikace zavře, otevřete ji znovu. Pak na iPhonu klepněte na Pokračovat.';

  @override
  String get recordingStartedSuccessfully => 'Nahrávání úspěšně zahájeno!';

  @override
  String get permissionNotGrantedYet =>
      'Omi stále potřebuje přístup k mikrofonu. Zkontrolujte nastavení a potom otevřete Omi na hodinkách znovu.';

  @override
  String get errorRequestingPermission => 'Nepodařilo se nám požádat o přístup k mikrofonu. Zkuste to znovu.';

  @override
  String get errorStartingRecording => 'Nepodařilo se nám zkontrolovat připojení k vašim Apple Watch. Zkuste to znovu.';

  @override
  String get selectPrimaryLanguage => 'Vyberte svůj primární jazyk';

  @override
  String get languageBenefits => 'Omi si zapíše, co říkáte, a vytvoří v tomto jazyce shrnutí a vzpomínky.';

  @override
  String get whatsYourPrimaryLanguage => 'Jaký je váš primární jazyk?';

  @override
  String get selectYourLanguage => 'Vyberte svůj jazyk';

  @override
  String get actionItemsTitle => 'Úkoly';

  @override
  String get actionItemsDescription => 'Klepněte pro úpravu • Dlouze stiskněte pro výběr • Přejeďte pro akce';

  @override
  String get tabToDo => 'K provedení';

  @override
  String get tabDone => 'Hotovo';

  @override
  String get tabOld => 'Staré';

  @override
  String get emptyTodoMessage => '🎉 Vše máte hotové!\nŽádné nevyřízené úkoly';

  @override
  String get emptyDoneMessage => 'Zatím žádné dokončené položky';

  @override
  String get emptyOldMessage => '✅ Žádné staré úkoly';

  @override
  String get noItems => 'Žádné položky';

  @override
  String get actionItemMarkedIncomplete => 'Úkol označen jako nedokončený';

  @override
  String get actionItemCompleted => 'Úkol dokončen';

  @override
  String get deleteActionItemTitle => 'Smazat úkol';

  @override
  String get deleteActionItemMessage => 'Smazat tento úkol?';

  @override
  String get deleteSelectedItemsTitle => 'Smazat vybrané položky';

  @override
  String deleteSelectedItemsMessage(int count, String s) {
    return 'Smazat vybrané úkoly ($count)$s?';
  }

  @override
  String actionItemDeletedResult(String description) {
    return 'Úkol \"$description\" smazán';
  }

  @override
  String itemsDeletedResult(int count, String s) {
    return 'Smazáno $count úkol$s';
  }

  @override
  String get failedToDeleteItem => 'Smazání úkolu se nezdařilo';

  @override
  String get failedToDeleteItems => 'Smazání položek se nezdařilo';

  @override
  String get failedToDeleteSomeItems => 'Smazání některých položek se nezdařilo';

  @override
  String get welcomeActionItemsTitle => 'Připraveno na úkoly';

  @override
  String get welcomeActionItemsDescription =>
      'Vaše AI automaticky vytáhne úkoly z vašich konverzací. Objeví se zde, když budou vytvořeny.';

  @override
  String get autoExtractionFeature => 'Automaticky extrahováno z konverzací';

  @override
  String get editSwipeFeature => 'Klepněte pro úpravu, přejeďte pro dokončení nebo smazání';

  @override
  String itemsSelected(int count) {
    return 'Vybráno: $count';
  }

  @override
  String get selectAll => 'Vybrat vše';

  @override
  String get deleteSelected => 'Smazat vybrané';

  @override
  String get searchMemories => 'Hledat vzpomínky';

  @override
  String get memoryDeleted => 'Vzpomínka smazána';

  @override
  String get memoryHistoryPartial => 'Část historie vzpomínek není dostupná. Zobrazuje se dosud přijatá historie.';

  @override
  String get memoryHistory => 'Historie';

  @override
  String get recordingWithYourPhone => 'Nahrává se telefonem';

  @override
  String get wrapUp => 'Uzavřít';

  @override
  String get recordingDiscarded => 'Nahrávka zahozena';

  @override
  String get undo => 'Vrátit zpět';

  @override
  String get noMemoriesYet => 'Zatím žádné vzpomínky';

  @override
  String get noAutoMemories => 'Zatím žádné automaticky extrahované vzpomínky';

  @override
  String get noManualMemories => 'Zatím žádné manuální vzpomínky';

  @override
  String get noMemoriesInCategories => 'Žádné vzpomínky v těchto kategoriích';

  @override
  String get noMemoriesFound => 'Nenalezeny žádné vzpomínky';

  @override
  String get addFirstMemory => 'Přidat první vzpomínku';

  @override
  String get clearMemoryTitle => 'Vymazat paměť Omi';

  @override
  String get clearMemoryMessage => 'Všechny vaše vzpomínky budou smazány. Tuto akci nelze vrátit zpět.';

  @override
  String get clearMemoryButton => 'Vymazat paměť';

  @override
  String get memoryClearedSuccess => 'Paměť Omi o vás byla vymazána';

  @override
  String get noMemoriesToDelete => 'Žádné vzpomínky ke smazání';

  @override
  String get createMemoryTooltip => 'Vytvořit novou vzpomínku';

  @override
  String get createActionItemTooltip => 'Vytvořit nový úkol';

  @override
  String get memoryManagement => 'Správa vzpomínek';

  @override
  String get filterMemories => 'Filtrovat vzpomínky';

  @override
  String totalMemoriesCount(int count) {
    return 'Máte celkem $count vzpomínek';
  }

  @override
  String get publicMemories => 'Veřejné vzpomínky';

  @override
  String get privateMemories => 'Soukromé vzpomínky';

  @override
  String get makeAllPrivate => 'Nastavit všechny vzpomínky jako soukromé';

  @override
  String get makeAllPublic => 'Nastavit všechny vzpomínky jako veřejné';

  @override
  String get deleteAllMemories => 'Smazat všechny vzpomínky';

  @override
  String get allMemoriesPrivateResult => 'Všechny vzpomínky jsou nyní soukromé';

  @override
  String get allMemoriesPublicResult => 'Všechny vzpomínky jsou nyní veřejné';

  @override
  String get newMemory => '✨ Nová vzpomínka';

  @override
  String get editMemory => '✏️ Upravit vzpomínku';

  @override
  String get pinAsBaseline => 'Připnout jako základ';

  @override
  String get unpinAsBaseline => 'Odepnout ze základu';

  @override
  String get baselineMemory => 'Základní paměť';

  @override
  String get memoryContentHint => 'Dávám přednost ranním schůzkám.';

  @override
  String get failedToSaveMemory => 'Uložení se nezdařilo. Zkontrolujte prosím připojení.';

  @override
  String get saveMemory => 'Uložit vzpomínku';

  @override
  String get retry => 'Opakovat';

  @override
  String get createActionItem => 'Vytvořit úkol';

  @override
  String get editActionItem => 'Upravit úkol';

  @override
  String get actionItemDescriptionHint => 'Co je třeba udělat?';

  @override
  String get actionItemDescriptionEmpty => 'Popis úkolu nemůže být prázdný.';

  @override
  String get actionItemUpdated => 'Úkol aktualizován';

  @override
  String get failedToUpdateActionItem => 'Aktualizace úkolu selhala';

  @override
  String get actionItemCreated => 'Úkol vytvořen';

  @override
  String get failedToCreateActionItem => 'Vytvoření úkolu selhalo';

  @override
  String get dueDate => 'Termín';

  @override
  String get time => 'Čas';

  @override
  String get addDueDate => 'Přidat termín dokončení';

  @override
  String get pressDoneToSave => 'Stiskněte hotovo pro uložení';

  @override
  String get pressDoneToCreate => 'Stiskněte hotovo pro vytvoření';

  @override
  String get filterAll => 'Vše';

  @override
  String get filterSystem => 'O vás';

  @override
  String get filterInteresting => 'Přehledy';

  @override
  String get filterManual => 'Manuální';

  @override
  String get completed => 'Dokončeno';

  @override
  String get markComplete => 'Označit jako dokončené';

  @override
  String get actionItemDeleted => 'Úkol smazán';

  @override
  String get failedToDeleteActionItem => 'Smazání úkolu selhalo';

  @override
  String get deleteActionItemConfirmTitle => 'Smazat úkol';

  @override
  String get deleteActionItemConfirmMessage => 'Smazat tento úkol?';

  @override
  String get appLanguage => 'Jazyk aplikace';

  @override
  String get appInterfaceSectionTitle => 'Rozhraní aplikace';

  @override
  String get speechTranscriptionSectionTitle => 'Řeč a přepis';

  @override
  String get languageSettingsHelperText =>
      'Jazyk aplikace mění nabídky a tlačítka. Hlavní jazyk ovlivňuje, jak jsou vaše nahrávky přepisovány.';

  @override
  String get translationNotice => 'Oznámení o překladu';

  @override
  String get translationNoticeMessage =>
      'Omi překládá konverzace do vašeho hlavního jazyka. Aktualizujte to kdykoli v Nastavení → Profily.';

  @override
  String get pleaseCheckInternetConnection => 'Zkontrolujte prosím připojení k internetu a zkuste to znovu';

  @override
  String get pleaseSelectReason => 'Vyberte prosím důvod';

  @override
  String get tellUsMoreWhatWentWrong => 'Řekněte nám více o tom, co se pokazilo…';

  @override
  String get selectText => 'Vybrat text';

  @override
  String maximumGoalsAllowed(int count) {
    return 'Maximum $count cílů povoleno';
  }

  @override
  String get conversationCannotBeMerged => 'Tuto konverzaci nelze sloučit (zamčena nebo se již slučuje)';

  @override
  String get pleaseEnterFolderName => 'Zadejte prosím název složky';

  @override
  String get failedToCreateFolder => 'Vytvoření složky selhalo';

  @override
  String get failedToUpdateFolder => 'Aktualizace složky selhala';

  @override
  String get folderName => 'Název složky';

  @override
  String get descriptionOptional => 'Popis (volitelný)';

  @override
  String get failedToDeleteFolder => 'Odstranění složky selhalo';

  @override
  String get editFolder => 'Upravit složku';

  @override
  String get deleteFolder => 'Smazat složku';

  @override
  String get transcriptCopiedToClipboard => 'Přepis zkopírován do schránky';

  @override
  String get summaryCopiedToClipboard => 'Souhrn zkopírován do schránky';

  @override
  String get conversationUrlCouldNotBeShared => 'URL konverzace se nepodařilo sdílet.';

  @override
  String get urlCopiedToClipboard => 'URL zkopírována do schránky';

  @override
  String get exportTranscript => 'Exportovat přepis';

  @override
  String get exportSummary => 'Exportovat souhrn';

  @override
  String get exportButton => 'Exportovat';

  @override
  String get actionItemsCopiedToClipboard => 'Úkoly zkopírovány do schránky';

  @override
  String get summarize => 'Shrnout';

  @override
  String get generateSummary => 'Vygenerovat shrnutí';

  @override
  String get conversationNotFoundOrDeleted => 'Konverzace nenalezena nebo byla smazána';

  @override
  String get deleteMemory => 'Smazat vzpomínku';

  @override
  String get thisActionCannotBeUndone => 'Tuto akci nelze vrátit zpět.';

  @override
  String memoriesCount(int count) {
    return '$count vzpomínek';
  }

  @override
  String get noMemoriesInCategory => 'V této kategorii ještě nejsou žádné vzpomínky';

  @override
  String get addYourFirstMemory => 'Přidejte svou první vzpomínku';

  @override
  String get firmwareDisconnectUsb => 'Odpojte USB';

  @override
  String get firmwareUsbWarning => 'Připojení USB během aktualizací může poškodit vaše zařízení.';

  @override
  String get firmwareBatteryRequirement => 'Baterie nad 30%';

  @override
  String get firmwareEnsureBattery => 'Ujistěte se, že vaše zařízení má 30% baterie.';

  @override
  String get firmwareStableConnection => 'Stabilní připojení';

  @override
  String get firmwareConnectWifi => 'Připojte se k WiFi nebo mobilním datům.';

  @override
  String failedToStartUpdate(String error) {
    return 'Nepodařilo se spustit aktualizaci: $error';
  }

  @override
  String get beforeUpdateMakeSure => 'Před aktualizací se ujistěte:';

  @override
  String get confirmed => 'Potvrzeno!';

  @override
  String get release => 'Uvolnit';

  @override
  String get slideToUpdate => 'Přejeďte pro aktualizaci';

  @override
  String copiedToClipboard(String title) {
    return '$title zkopírováno do schránky';
  }

  @override
  String get batteryLevel => 'Stav baterie';

  @override
  String get charging => 'Nabíjení';

  @override
  String get productUpdate => 'Aktualizace produktu';

  @override
  String get offline => 'Offline';

  @override
  String get available => 'K dispozici';

  @override
  String get unpairDeviceDialogTitle => 'Zrušit párování zařízení';

  @override
  String get unpairDeviceDialogMessage =>
      'Tím se zruší párování zařízení, aby se mohlo připojit k jinému telefonu. Budete muset přejít do Nastavení > Bluetooth a zapomenout zařízení pro dokončení procesu.';

  @override
  String get unpair => 'Zrušit párování';

  @override
  String get unpairAndForgetDevice => 'Zrušit párování a zapomenout zařízení';

  @override
  String get unknownDevice => 'Neznámé';

  @override
  String get unknown => 'Neznámé';

  @override
  String get productName => 'Název produktu';

  @override
  String get serialNumber => 'Sériové číslo';

  @override
  String get connected => 'Připojeno';

  @override
  String get privacyPolicyTitle => 'Zásady ochrany osobních údajů';

  @override
  String get omiSttProvider => 'Omi';

  @override
  String labelCopied(String label) {
    return '$label zkopírováno';
  }

  @override
  String get noApiKeysYet => 'Zatím žádné API klíče. Vytvořte jeden pro integraci s vaší aplikací.';

  @override
  String get createKeyToGetStarted => 'Vytvořte klíč pro začátek';

  @override
  String get setWhenConversationsAutoEnd => 'Jak dlouho Omi čeká na tichu, než konverzaci ukončí';

  @override
  String get importDataFromOtherSources => 'Import dat z jiných zdrojů';

  @override
  String get debugAndDiagnostics => 'Ladění a diagnostika';

  @override
  String get autoDeletesAfter3Days => 'Automatické smazání po 3 dnech';

  @override
  String get helpsDiagnoseIssues => 'Pomáhá diagnostikovat problémy';

  @override
  String get exportStartedMessage => 'Export zahájen. Může to trvat několik sekund…';

  @override
  String get exportConversationsToJson => 'Exportovat konverzace do souboru JSON';

  @override
  String get knowledgeGraphDeletedSuccess => 'Graf znalostí byl úspěšně smazán';

  @override
  String failedToDeleteGraph(String error) {
    return 'Nepodařilo se smazat graf: $error';
  }

  @override
  String get connectAiAssistantsToData => 'Připojte AI asistenty k vašim datům';

  @override
  String get realTimeTranscript => 'Přepis v reálném čase';

  @override
  String get experimental => 'Experimentální';

  @override
  String get transcriptionDiagnostics => 'Diagnostika přepisu';

  @override
  String get detailedDiagnosticMessages => 'Podrobné diagnostické zprávy';

  @override
  String get followUpQuestions => 'Následné otázky';

  @override
  String get suggestQuestionsAfterConversations => 'Navrhovat otázky po konverzacích';

  @override
  String get goalTracker => 'Sledování cílů';

  @override
  String get trackPersonalGoalsOnHomepage => 'Sledujte své osobní cíle na domovské stránce';

  @override
  String get actionItemDescriptionCannotBeEmpty => 'Popis úkolu nesmí být prázdný';

  @override
  String get saved => 'Uloženo';

  @override
  String get overdue => 'Po termínu';

  @override
  String get failedToUpdateDueDate => 'Nepodařilo se aktualizovat termín';

  @override
  String get markIncomplete => 'Označit jako nedokončené';

  @override
  String get editDueDate => 'Upravit termín';

  @override
  String get setDueDate => 'Nastavit termín';

  @override
  String get clearDueDate => 'Vymazat termín';

  @override
  String get failedToClearDueDate => 'Nepodařilo se vymazat termín';

  @override
  String get mondayAbbr => 'Po';

  @override
  String get tuesdayAbbr => 'Út';

  @override
  String get wednesdayAbbr => 'St';

  @override
  String get thursdayAbbr => 'Čt';

  @override
  String get fridayAbbr => 'Pá';

  @override
  String get saturdayAbbr => 'So';

  @override
  String get sundayAbbr => 'Ne';

  @override
  String get howDoesItWork => 'Jak to funguje?';

  @override
  String get sdCardSyncDescription => 'Synchronizace SD karty importuje vaše vzpomínky z SD karty do aplikace';

  @override
  String get checksForAudioFiles => 'Kontroluje zvukové soubory na SD kartě';

  @override
  String get omiSyncsAudioFiles => 'Omi poté synchronizuje zvukové soubory se serverem';

  @override
  String get serverProcessesAudio => 'Server zpracovává zvukové soubory a vytváří vzpomínky';

  @override
  String get youreAllSet => 'Vše je připraveno!';

  @override
  String get startUsingOmi => 'Začít používat Omi';

  @override
  String get back => 'Zpět';

  @override
  String get keyboardShortcuts => 'Klávesové Zkratky';

  @override
  String get toggleControlBar => 'Přepnout ovládací panel';

  @override
  String get pressKeys => 'Stiskněte klávesy…';

  @override
  String get cmdRequired => '⌘ vyžadováno';

  @override
  String get invalidKey => 'Neplatná klávesa';

  @override
  String get space => 'Mezerník';

  @override
  String get search => 'Hledat';

  @override
  String get searchPlaceholder => 'Hledat';

  @override
  String get untitledConversation => 'Konverzace bez názvu';

  @override
  String countRemaining(String count) {
    return '$count zbývá';
  }

  @override
  String get addGoal => 'Přidat cíl';

  @override
  String get editGoal => 'Upravit cíl';

  @override
  String get icon => 'Ikona';

  @override
  String get goalTitle => 'Název cíle';

  @override
  String get current => 'Aktuální';

  @override
  String get target => 'Cíl';

  @override
  String get saveGoal => 'Uložit';

  @override
  String get goals => 'Cíle';

  @override
  String get tapToAddGoal => 'Klepnutím přidejte cíl';

  @override
  String welcomeBack(String name) {
    return 'Vítejte zpět, $name';
  }

  @override
  String get yourConversations => 'Vaše konverzace';

  @override
  String get reviewAndManageConversations => 'Prohlížejte a spravujte své zachycené konverzace';

  @override
  String get useMobileAppToCapture => 'Použijte mobilní aplikaci k zachycení zvuku';

  @override
  String get showAll => 'Zobrazit vše →';

  @override
  String get noTasksForToday => 'Žádné úkoly pro dnešek.\nZeptejte se Omi na další úkoly nebo je vytvořte ručně.';

  @override
  String get dailyScore => 'DENNÍ SKÓRE';

  @override
  String get searchResults => 'Výsledky vyhledávání';

  @override
  String get actionItems => 'Úkoly';

  @override
  String get tasksToday => 'Dnes';

  @override
  String get tasksTomorrow => 'Zítra';

  @override
  String get tasksNoDeadline => 'Bez termínu';

  @override
  String get tasksLater => 'Později';

  @override
  String get loadingTasks => 'Načítání úkolů…';

  @override
  String get tasks => 'Úkoly';

  @override
  String get swipeTasksToIndent => 'Přejeďte prstem pro odsazení úkolů, přetáhněte mezi kategoriemi';

  @override
  String get create => 'Vytvořit';

  @override
  String get noTasksYet => 'Zatím žádné úkoly';

  @override
  String get tasksFromConversationsWillAppear =>
      'Úkoly z vašich konverzací se zde zobrazí.\nKliknutím na Vytvořit přidáte jeden ručně.';

  @override
  String get monthJan => 'Led';

  @override
  String get monthFeb => 'Úno';

  @override
  String get monthMar => 'Bře';

  @override
  String get monthApr => 'Dub';

  @override
  String get monthMay => 'Kvě';

  @override
  String get monthJun => 'Čer';

  @override
  String get monthJul => 'Čvc';

  @override
  String get monthAug => 'Srp';

  @override
  String get monthSep => 'Zář';

  @override
  String get monthOct => 'Říj';

  @override
  String get monthNov => 'List';

  @override
  String get monthDec => 'Pro';

  @override
  String get timePM => 'odp.';

  @override
  String get timeAM => 'dop.';

  @override
  String get actionItemUpdatedSuccessfully => 'Úkol byl úspěšně aktualizován';

  @override
  String get actionItemCreatedSuccessfully => 'Úkol byl úspěšně vytvořen';

  @override
  String get actionItemDeletedSuccessfully => 'Úkol byl úspěšně smazán';

  @override
  String get deleteActionItem => 'Smazat úkol';

  @override
  String get deleteActionItemConfirmation => 'Smazat tento úkol? Tuto akci nelze vrátit zpět.';

  @override
  String get enterActionItemDescription => 'Zadejte popis úkolu';

  @override
  String get markAsCompleted => 'Označit jako dokončené';

  @override
  String get setDueDateAndTime => 'Nastavit termín a čas';

  @override
  String get reloadingApps => 'Znovu načítání aplikací…';

  @override
  String get loadingApps => 'Načítání aplikací…';

  @override
  String get browseInstallCreateApps => 'Procházejte, instalujte a vytvářejte aplikace';

  @override
  String get all => 'Vše';

  @override
  String get open => 'Otevřít';

  @override
  String get install => 'Instalovat';

  @override
  String get noAppsAvailable => 'Nejsou k dispozici žádné aplikace';

  @override
  String get unableToLoadApps => 'Nelze načíst aplikace';

  @override
  String get tryAdjustingSearchTermsOrFilters => 'Zkuste upravit hledané výrazy nebo filtry';

  @override
  String get checkBackLaterForNewApps => 'Zkontrolujte později nové aplikace';

  @override
  String get pleaseCheckInternetConnectionAndTryAgain => 'Zkontrolujte prosím připojení k internetu a zkuste to znovu';

  @override
  String get createNewApp => 'Vytvořit novou aplikaci';

  @override
  String get buildSubmitCustomOmiApp => 'Vytvořte a odešlete svou vlastní Omi aplikaci';

  @override
  String get submittingYourApp => 'Odesílání vaší aplikace…';

  @override
  String get preparingFormForYou => 'Příprava formuláře pro vás…';

  @override
  String get appDetails => 'Podrobnosti aplikace';

  @override
  String get paymentDetails => 'Platební údaje';

  @override
  String get previewAndScreenshots => 'Náhled a snímky obrazovky';

  @override
  String get appCapabilities => 'Možnosti aplikace';

  @override
  String get aiPrompts => 'AI výzvy';

  @override
  String get chatPrompt => 'Výzva chatu';

  @override
  String get chatPromptPlaceholder =>
      'Jste úžasná aplikace, vaším úkolem je reagovat na dotazy uživatelů a dát jim dobrý pocit…';

  @override
  String get conversationPrompt => 'Výzva konverzace';

  @override
  String get conversationPromptPlaceholder => 'Jste úžasná aplikace, dostanete přepis a shrnutí konverzace…';

  @override
  String get notificationScopes => 'Rozsahy oznámení';

  @override
  String get appPrivacyAndTerms => 'Ochrana soukromí a podmínky aplikace';

  @override
  String get makeMyAppPublic => 'Zveřejnit mou aplikaci';

  @override
  String get submitAppTermsAgreement =>
      'Odesláním této aplikace souhlasím se Smluvními podmínkami a Zásadami ochrany osobních údajů Omi AI';

  @override
  String get submitApp => 'Odeslat aplikaci';

  @override
  String get needHelpGettingStarted => 'Potřebujete pomoc se začátkem?';

  @override
  String get clickHereForAppBuildingGuides => 'Klikněte zde pro návody k vytváření aplikací a dokumentaci';

  @override
  String get submitAppQuestion => 'Odeslat aplikaci?';

  @override
  String get submitAppPublicDescription =>
      'Vaše aplikace bude zkontrolována a zveřejněna. Můžete ji začít používat okamžitě, i během kontroly!';

  @override
  String get submitAppPrivateDescription =>
      'Vaše aplikace bude zkontrolována a zpřístupněna vám soukromě. Můžete ji začít používat okamžitě, i během kontroly!';

  @override
  String get startEarning => 'Začněte vydělávat! 💰';

  @override
  String get connectStripeOrPayPal => 'Připojte Stripe nebo PayPal, abyste mohli přijímat platby za svou aplikaci.';

  @override
  String get connectNow => 'Připojit nyní';

  @override
  String get installsCount => 'Instalace';

  @override
  String get uninstallApp => 'Odinstalovat aplikaci';

  @override
  String get subscribe => 'Přihlásit se k odběru';

  @override
  String get dataAccessNotice => 'Upozornění na přístup k datům';

  @override
  String get dataAccessWarning =>
      'Tato aplikace bude mít přístup k vašim datům. Omi AI nenese odpovědnost za to, jak jsou vaše data touto aplikací používána, upravována nebo mazána';

  @override
  String get installApp => 'Nainstalovat aplikaci';

  @override
  String get betaTesterNotice => 'Jste beta tester této aplikace. Ještě není veřejná. Stane se veřejnou po schválení.';

  @override
  String get appUnderReviewOwner =>
      'Vaše aplikace je v recenzi a viditelná pouze pro vás. Stane se veřejnou po schválení.';

  @override
  String get appRejectedNotice =>
      'Vaše aplikace byla zamítnuta. Aktualizujte prosím detaily aplikace a znovu ji odešlete k recenzi.';

  @override
  String get setupSteps => 'Kroky nastavení';

  @override
  String get setupInstructions => 'Pokyny k nastavení';

  @override
  String get integrationInstructions => 'Pokyny k integraci';

  @override
  String get preview => 'Náhled';

  @override
  String get aboutTheApp => 'O aplikaci';

  @override
  String get chatPersonality => 'Osobnost chatu';

  @override
  String get ratingsAndReviews => 'Hodnocení a recenze';

  @override
  String get noRatings => 'žádná hodnocení';

  @override
  String ratingsCount(String count) {
    return '$count+ hodnocení';
  }

  @override
  String get errorActivatingApp => 'Chyba při aktivaci aplikace';

  @override
  String get integrationSetupRequired =>
      'Pokud se jedná o integrační aplikaci, ujistěte se, že je nastavení dokončeno.';

  @override
  String get installed => 'Nainstalováno';

  @override
  String get appIdLabel => 'ID aplikace';

  @override
  String get appNameLabel => 'Název aplikace';

  @override
  String get appNamePlaceholder => 'Má úžasná aplikace';

  @override
  String get pleaseEnterAppName => 'Zadejte prosím název aplikace';

  @override
  String get categoryLabel => 'Kategorie';

  @override
  String get selectCategory => 'Vyberte kategorii';

  @override
  String get descriptionLabel => 'Popis';

  @override
  String get appDescriptionPlaceholder =>
      'Má úžasná aplikace je skvělá aplikace, která dělá úžasné věci. Je to nejlepší aplikace!';

  @override
  String get pleaseProvideValidDescription => 'Zadejte prosím platný popis';

  @override
  String get appPricingLabel => 'Cena aplikace';

  @override
  String get noneSelected => 'Nic nevybráno';

  @override
  String get appIdCopiedToClipboard => 'ID aplikace zkopírováno do schránky';

  @override
  String get appCategoryModalTitle => 'Kategorie aplikace';

  @override
  String get pricingFree => 'Zdarma';

  @override
  String get pricingPaid => 'Placené';

  @override
  String get loadingCapabilities => 'Načítání funkcí…';

  @override
  String get filterInstalled => 'Nainstalováno';

  @override
  String get filterMyApps => 'Moje aplikace';

  @override
  String get clearSelection => 'Vymazat výběr';

  @override
  String get filterCategory => 'Kategorie';

  @override
  String get rating4PlusStars => '4+ hvězdiček';

  @override
  String get rating3PlusStars => '3+ hvězdiček';

  @override
  String get rating2PlusStars => '2+ hvězdiček';

  @override
  String get rating1PlusStars => '1+ hvězdička';

  @override
  String get filterRating => 'Hodnocení';

  @override
  String get filterCapabilities => 'Funkce';

  @override
  String get noNotificationScopesAvailable => 'Nejsou k dispozici žádné rozsahy oznámení';

  @override
  String get popularApps => 'Oblíbené aplikace';

  @override
  String get pleaseProvidePrompt => 'Zadejte prosím výzvu';

  @override
  String chatWithAppName(String appName) {
    return 'Chat s $appName';
  }

  @override
  String get defaultAiAssistant => 'Výchozí AI asistent';

  @override
  String get readyToChat => '✨ Připraven k chatu!';

  @override
  String get connectionNeeded => '🌐 Vyžadováno připojení';

  @override
  String get checkInternetConnection => 'Zkontrolujte prosím své připojení k internetu';

  @override
  String get wasThisHelpful => 'Bylo to užitečné?';

  @override
  String get thankYouForFeedback => 'Děkujeme za zpětnou vazbu!';

  @override
  String get maxFilesUploadError => 'Můžete nahrát pouze 4 soubory najednou';

  @override
  String get attachedFiles => '📎 Připojené soubory';

  @override
  String get takePhoto => 'Vyfotit';

  @override
  String get captureWithCamera => 'Zachytit kamerou';

  @override
  String get selectImages => 'Vybrat obrázky';

  @override
  String get chooseFromGallery => 'Vybrat z galerie';

  @override
  String get selectFile => 'Vybrat soubor';

  @override
  String get chooseAnyFileType => 'Vybrat jakýkoli typ souboru';

  @override
  String get cannotReportOwnMessages => 'Nemůžete nahlásit vlastní zprávy';

  @override
  String get messageReportedSuccessfully => '✅ Zpráva úspěšně nahlášena';

  @override
  String get confirmReportMessage => 'Nahlásit tuto zprávu?';

  @override
  String get selectChatAssistant => 'Vybrat chatovacího asistenta';

  @override
  String get enableMoreApps => 'Povolit více aplikací';

  @override
  String get chatCleared => 'Chat vymazán';

  @override
  String get clearChatTitle => 'Vymazat chat?';

  @override
  String get confirmClearChat => 'Vymazat tento chat? Tuto akci nelze vrátit zpět.';

  @override
  String get copy => 'Kopírovat';

  @override
  String get share => 'Sdílet';

  @override
  String get report => 'Nahlásit';

  @override
  String get microphonePermissionRequired => 'Pro hlasový záznam je vyžadováno oprávnění k mikrofonu.';

  @override
  String get microphonePermissionDenied =>
      'Oprávnění k mikrofonu bylo zamítnuto. Udělte prosím oprávnění v Předvolby systému > Soukromí a zabezpečení > Mikrofon.';

  @override
  String failedToCheckMicrophonePermission(String error) {
    return 'Nepodařilo se zkontrolovat oprávnění k mikrofonu: $error';
  }

  @override
  String get failedToTranscribeAudio => 'Nepodařilo se přepsat zvuk';

  @override
  String get transcribing => 'Přepisování…';

  @override
  String get discardedConversation => 'Zahozená konverzace';

  @override
  String get at => 'v';

  @override
  String get from => 'od';

  @override
  String get copied => 'Zkopírováno';

  @override
  String get copyLink => 'Kopírovat odkaz';

  @override
  String get hideTranscript => 'Skrýt přepis';

  @override
  String get viewTranscript => 'Zobrazit přepis';

  @override
  String get conversationDetails => 'Detaily konverzace';

  @override
  String get transcript => 'Přepis';

  @override
  String segmentsCount(int count) {
    return '$count segmentů';
  }

  @override
  String get noTranscriptAvailable => 'Přepis není k dispozici';

  @override
  String get noTranscriptMessage => 'Tato konverzace nemá přepis.';

  @override
  String get conversationUrlCouldNotBeGenerated => 'URL konverzace nelze vygenerovat.';

  @override
  String get failedToGenerateConversationLink => 'Nepodařilo se vygenerovat odkaz na konverzaci';

  @override
  String get failedToGenerateShareLink => 'Nepodařilo se vygenerovat odkaz ke sdílení';

  @override
  String get reloadingConversations => 'Načítání konverzací…';

  @override
  String get user => 'Uživatel';

  @override
  String get starred => 'S hvězdičkou';

  @override
  String get date => 'Datum';

  @override
  String get noResultsFound => 'Nenalezeny žádné výsledky';

  @override
  String get tryAdjustingSearchTerms => 'Zkuste upravit vyhledávací výrazy';

  @override
  String get starConversationsToFindQuickly => 'Označte konverzace hvězdičkou, abyste je zde rychle našli';

  @override
  String noConversationsOnDate(String date) {
    return 'Žádné konverzace dne $date';
  }

  @override
  String get trySelectingDifferentDate => 'Zkuste vybrat jiné datum';

  @override
  String get conversations => 'Konverzace';

  @override
  String get chat => 'Chat';

  @override
  String get actions => 'Akce';

  @override
  String get syncAvailable => 'Synchronizace k dispozici';

  @override
  String get referAFriend => 'Doporučit příteli';

  @override
  String get help => 'Nápověda';

  @override
  String get pro => 'Pro';

  @override
  String get upgradeToPro => 'Upgrade na Omi Pro';

  @override
  String get getOmiDevice => 'Získat zařízení Omi';

  @override
  String get loadingMemories => 'Načítání vzpomínek…';

  @override
  String get allMemories => 'Všechny vzpomínky';

  @override
  String get aboutYou => 'O tobě';

  @override
  String get manual => 'Ruční';

  @override
  String get loadingYourMemories => 'Načítání vašich vzpomínek…';

  @override
  String get createYourFirstMemory => 'Vytvořte svou první vzpomínku a začněte';

  @override
  String get tryAdjustingFilter => 'Zkuste upravit vyhledávání nebo filtr';

  @override
  String get whatWouldYouLikeToRemember => 'Co si chcete zapamatovat?';

  @override
  String get category => 'Kategorie';

  @override
  String get public => 'Veřejné';

  @override
  String get transcriptEditLimitReached => 'Tento přepis dosáhl limitu úprav. Vaše změna nebyla uložena.';

  @override
  String get failedToSaveCheckConnection => 'Uložení se nezdařilo. Zkontrolujte připojení.';

  @override
  String get createMemory => 'Vytvořit vzpomínku';

  @override
  String get deleteMemoryConfirmation => 'Smazat tuto vzpomínku? Tuto akci nelze vrátit zpět.';

  @override
  String get makePrivate => 'Nastavit jako soukromé';

  @override
  String get total => 'Celkem';

  @override
  String get makeAllMemoriesPrivate => 'Nastavit všechny vzpomínky jako soukromé';

  @override
  String get makeAllMemoriesPublic => 'Nastavit všechny vzpomínky jako veřejné';

  @override
  String get permanentlyRemoveAllMemories => 'Trvale odstranit všechny vzpomínky z Omi';

  @override
  String get allMemoriesAreNowPrivate => 'Všechny vzpomínky jsou nyní soukromé';

  @override
  String get allMemoriesAreNowPublic => 'Všechny vzpomínky jsou nyní veřejné';

  @override
  String get clearOmisMemory => 'Vymazat paměť Omi';

  @override
  String clearMemoryConfirmation(int count) {
    return 'Všechny vzpomínky ($count) budou smazány. Tuto akci nelze vrátit zpět.';
  }

  @override
  String get omisMemoryCleared => 'Paměť Omi o vás byla vymazána';

  @override
  String get welcomeToOmi => 'Vítejte v Omi';

  @override
  String get continueWithApple => 'Pokračovat s Apple';

  @override
  String get continueWithGoogle => 'Pokračovat s Google';

  @override
  String get byContinuingYouAgree => 'Pokračováním souhlasíte s našimi ';

  @override
  String get termsOfService => 'Podmínkami služby';

  @override
  String get and => ' a ';

  @override
  String get dataAndPrivacy => 'Data a soukromí';

  @override
  String get secureAuthViaAppleId => 'Bezpečné ověření přes Apple ID';

  @override
  String get secureAuthViaGoogleAccount => 'Bezpečné ověření přes účet Google';

  @override
  String get whatWeCollect => 'Co sbíráme';

  @override
  String get dataCollectionMessage =>
      'Pokračováním budou vaše konverzace, nahrávky a osobní údaje bezpečně uloženy na našich serverech, aby poskytly přehledy založené na AI a umožnily všechny funkce aplikace.';

  @override
  String get dataProtection => 'Ochrana dat';

  @override
  String get yourDataIsProtected => 'Vaše data jsou chráněna a řídí se našimi ';

  @override
  String get pleaseSelectYourPrimaryLanguage => 'Prosím vyberte svůj primární jazyk';

  @override
  String get chooseYourLanguage => 'Vyberte svůj jazyk';

  @override
  String get searchLanguages => 'Hledat jazyky';

  @override
  String get selectALanguage => 'Vyberte jazyk';

  @override
  String get tryDifferentSearchTerm => 'Zkuste jiný výraz pro vyhledávání';

  @override
  String get pleaseEnterYourName => 'Prosím zadejte své jméno';

  @override
  String get nameMustBeAtLeast2Characters => 'Jméno musí mít alespoň 2 znaky';

  @override
  String get tellUsHowYouWouldLikeToBeAddressed =>
      'Řekněte nám, jak byste chtěli být oslovováni. To pomáhá personalizovat váš Omi zážitek.';

  @override
  String charactersCount(int count) {
    return '$count znaků';
  }

  @override
  String get microphoneAccess => 'Přístup k mikrofonu';

  @override
  String get recordAudioConversations => 'Nahrávat audio konverzace';

  @override
  String get screenRecording => 'Záznam obrazovky';

  @override
  String get captureSystemAudioFromMeetings => 'Zachytit systémový zvuk ze schůzek';

  @override
  String get screenRecordingDescription =>
      'Omi potřebuje oprávnění k záznamu obrazovky pro zachycení systémového zvuku z vašich schůzek v prohlížeči.';

  @override
  String get accessibility => 'Přístupnost';

  @override
  String get detectBrowserBasedMeetings => 'Detekovat schůzky v prohlížeči';

  @override
  String get accessibilityDescription =>
      'Omi potřebuje oprávnění k přístupnosti pro detekci, kdy se připojujete ke schůzkám Zoom, Meet nebo Teams ve vašem prohlížeči.';

  @override
  String get pleaseWait => 'Prosím čekejte…';

  @override
  String get joinTheCommunity => 'Připojte se ke komunitě!';

  @override
  String get loadingProfile => 'Načítání profilu…';

  @override
  String get profileSettings => 'Nastavení profilu';

  @override
  String get noEmailSet => 'Email není nastaven';

  @override
  String get userIdCopiedToClipboard => 'ID uživatele zkopírováno';

  @override
  String get yourInformation => 'Vaše Informace';

  @override
  String get setYourName => 'Nastavit své jméno';

  @override
  String get changeYourName => 'Změnit své jméno';

  @override
  String get voiceAndPeople => 'Hlas a Lidé';

  @override
  String get teachOmiYourVoice => 'Naučit Omi svůj hlas';

  @override
  String get tellOmiWhoSaidIt => 'Řekněte Omi, kdo to řekl 🗣️';

  @override
  String get payment => 'Platba';

  @override
  String get addOrChangeYourPaymentMethod => 'Přidat nebo změnit platební metodu';

  @override
  String get preferences => 'Předvolby';

  @override
  String get helpImproveOmiBySharing => 'Pomozte vylepšit Omi sdílením anonymizovaných analytických dat';

  @override
  String get deleteAccount => 'Smazat Účet';

  @override
  String get deleteYourAccountAndAllData => 'Smazat účet a všechna data';

  @override
  String get clearLogs => 'Vymazat protokoly';

  @override
  String get debugLogsCleared => 'Protokoly ladění vymazány';

  @override
  String get exportConversations => 'Exportovat konverzace';

  @override
  String get exportAllConversationsToJson => 'Exportujte všechny své konverzace do souboru JSON.';

  @override
  String get conversationsExportStarted => 'Export konverzací zahájen. Může to trvat několik sekund, počkejte prosím.';

  @override
  String get mcpDescription =>
      'Pro připojení Omi k dalším aplikacím pro čtení, vyhledávání a správu vašich vzpomínek a konverzací. Začněte vytvořením klíče.';

  @override
  String get apiKeys => 'API klíče';

  @override
  String errorLabel(String error) {
    return 'Chyba: $error';
  }

  @override
  String get noApiKeysFound => 'Nebyly nalezeny žádné API klíče. Začněte vytvořením jednoho.';

  @override
  String get advancedSettings => 'Pokročilé nastavení';

  @override
  String get triggersWhenNewConversationCreated => 'Spouští se při vytvoření nové konverzace.';

  @override
  String get triggersWhenNewTranscriptReceived => 'Spouští se při příjmu nového přepisu.';

  @override
  String get realtimeAudioBytes => 'Zvukové bajty v reálném čase';

  @override
  String get triggersWhenAudioBytesReceived => 'Spouští se při příjmu zvukových bajtů.';

  @override
  String get everyXSeconds => 'Každých x sekund';

  @override
  String get triggersWhenDaySummaryGenerated => 'Spouští se při vygenerování denního souhrnu.';

  @override
  String get tryLatestExperimentalFeatures => 'Vyzkoušejte nejnovější experimentální funkce od týmu Omi.';

  @override
  String get transcriptionServiceDiagnosticStatus => 'Diagnostický stav služby přepisu';

  @override
  String get enableDetailedDiagnosticMessages => 'Povolit podrobné diagnostické zprávy ze služby přepisu';

  @override
  String get autoCreateAndTagNewSpeakers => 'Automaticky vytvářet a označovat nové mluvčí';

  @override
  String get automaticallyCreateNewPerson => 'Automaticky vytvořit novou osobu, když je v přepisu detekováno jméno.';

  @override
  String get pilotFeatures => 'Pilotní funkce';

  @override
  String get pilotFeaturesDescription => 'Tyto funkce jsou testy a není zaručena podpora.';

  @override
  String get suggestFollowUpQuestion => 'Navrhnout následnou otázku';

  @override
  String get saveSettings => 'Uložit Nastavení';

  @override
  String get syncingDeveloperSettings => 'Synchronizace vývojářského nastavení…';

  @override
  String get summary => 'Souhrn';

  @override
  String get auto => 'Automaticky';

  @override
  String get noSummaryForApp => 'Pro tuto aplikaci není k dispozici shrnutí. Zkuste jinou aplikaci pro lepší výsledky.';

  @override
  String get tryAnotherApp => 'Zkusit jinou aplikaci';

  @override
  String generatedBy(String appName) {
    return 'Vygenerováno aplikací $appName';
  }

  @override
  String get overview => 'Přehled';

  @override
  String get otherAppResults => 'Výsledky z jiných aplikací';

  @override
  String get unknownApp => 'Neznámá aplikace';

  @override
  String get noSummaryAvailable => 'Není k dispozici žádný souhrn';

  @override
  String get conversationNoSummaryYet => 'Tato konverzace ještě nemá souhrn.';

  @override
  String get chooseSummarizationApp => 'Vybrat aplikaci pro souhrn';

  @override
  String setAsDefaultSummarizationApp(String appName) {
    return 'Aplikace $appName nastavena jako výchozí aplikace pro souhrn';
  }

  @override
  String get letOmiChooseAutomatically => 'Nechte Omi automaticky vybrat nejlepší aplikaci';

  @override
  String get deleteConversationConfirmation => 'Smazat tuto konverzaci? Tuto akci nelze vrátit zpět.';

  @override
  String get conversationDeleted => 'Konverzace smazána';

  @override
  String get generatingLink => 'Generování odkazu…';

  @override
  String get editConversation => 'Upravit konverzaci';

  @override
  String get conversationLinkCopiedToClipboard => 'Odkaz na konverzaci zkopírován do schránky';

  @override
  String get conversationTranscriptCopiedToClipboard => 'Přepis konverzace zkopírován do schránky';

  @override
  String get editConversationDialogTitle => 'Upravit konverzaci';

  @override
  String get changeTheConversationTitle => 'Změnit název konverzace';

  @override
  String get conversationTitle => 'Název konverzace';

  @override
  String get enterConversationTitle => 'Zadejte název konverzace…';

  @override
  String get conversationTitleUpdatedSuccessfully => 'Název konverzace úspěšně aktualizován';

  @override
  String get failedToUpdateConversationTitle => 'Nepodařilo se aktualizovat název konverzace';

  @override
  String get errorUpdatingConversationTitle => 'Chyba při aktualizaci názvu konverzace';

  @override
  String get settingUp => 'Nastavování…';

  @override
  String get startYourFirstRecording => 'Zahajte svůj první záznam';

  @override
  String get preparingSystemAudioCapture => 'Příprava záznamu systémového zvuku';

  @override
  String get reconnecting => 'Opětovné připojování…';

  @override
  String get recordingActive => 'Záznam aktivní';

  @override
  String get startRecording => 'Spustit záznam';

  @override
  String resumingInCountdown(String countdown) {
    return 'Pokračování za ${countdown}s…';
  }

  @override
  String get tapPlayToResume => 'Klepněte na přehrát pro pokračování';

  @override
  String get listeningForAudio => 'Poslouchání zvuku…';

  @override
  String get preparingAudioCapture => 'Příprava záznamu zvuku';

  @override
  String get clickToBeginRecording => 'Klikněte pro zahájení záznamu';

  @override
  String get translated => 'přeloženo';

  @override
  String get liveTranscript => 'Živý přepis';

  @override
  String segmentsSingular(String count) {
    return '$count segment';
  }

  @override
  String segmentsPlural(String count) {
    return '$count segmentů';
  }

  @override
  String get paused => 'Pozastaveno';

  @override
  String get initializing => 'Inicializace…';

  @override
  String get recording => 'Nahrávání';

  @override
  String microphoneChangedResumingIn(String countdown) {
    return 'Mikrofon změněn. Pokračování za ${countdown}s';
  }

  @override
  String get clickPlayToResumeOrStop => 'Klikněte na přehrát pro pokračování nebo zastavit pro dokončení';

  @override
  String get settingUpSystemAudioCapture => 'Nastavení záznamu systémového zvuku';

  @override
  String get clickToBeginRecordingSystemAudio => 'Klikněte pro zahájení záznamu systémového zvuku';

  @override
  String get you => 'Vy';

  @override
  String speakerWithId(String speakerId) {
    return 'Mluvčí $speakerId';
  }

  @override
  String get translatedByOmi => 'přeloženo pomocí Omi';

  @override
  String get backToConversations => 'Zpět na Konverzace';

  @override
  String get systemAudio => 'Systém';

  @override
  String get mic => 'Mikrofon';

  @override
  String audioInputSetTo(String deviceName) {
    return 'Vstup zvuku nastaven na $deviceName';
  }

  @override
  String errorSwitchingAudioDevice(String error) {
    return 'Chyba při přepínání zvukového zařízení: $error';
  }

  @override
  String get selectAudioInput => 'Vyberte vstup zvuku';

  @override
  String get loadingDevices => 'Načítání zařízení…';

  @override
  String get settingsHeader => 'NASTAVENÍ';

  @override
  String get plansAndBilling => 'Plány a Fakturace';

  @override
  String get calendarIntegration => 'Integrace Kalendáře';

  @override
  String get dailySummary => 'Denní shrnutí';

  @override
  String get developer => 'Vývojář';

  @override
  String get about => 'O aplikaci';

  @override
  String get selectTime => 'Vybrat čas';

  @override
  String get accountGroup => 'Účet';

  @override
  String get signOutQuestion => 'Odhlásit se?';

  @override
  String get signOutConfirmation =>
      'Pro zobrazení konverzací se budete muset znovu přihlásit. Spárované zařízení a předvolby aplikace v tomto telefonu zůstanou.';

  @override
  String get customVocabularyHeader => 'VLASTNÍ SLOVNÍK';

  @override
  String get addWordsDescription => 'Přidejte slova, která má Omi rozpoznávat během přepisu.';

  @override
  String get enterWordsHint => 'Zadejte slova (oddělená čárkami)';

  @override
  String get dailySummaryHeader => 'DENNÍ SOUHRN';

  @override
  String get dailySummaryTitle => 'Denní Souhrn';

  @override
  String get dailySummaryDescription => 'Získejte personalizované shrnutí konverzací dne jako oznámení.';

  @override
  String get deliveryTime => 'Čas doručení';

  @override
  String get subscription => 'Předplatné';

  @override
  String get viewPlansAndUsage => 'Zobrazit Plány a Využití';

  @override
  String get viewPlansDescription => 'Spravujte své předplatné a prohlédněte si statistiky využití';

  @override
  String get addOrChangePaymentMethod => 'Přidejte nebo změňte svou platební metodu';

  @override
  String get displayOptions => 'Možnosti zobrazení';

  @override
  String get showMeetingsInMenuBar => 'Zobrazit schůzky v řádku nabídek';

  @override
  String get displayUpcomingMeetingsDescription => 'Zobrazit nadcházející schůzky v řádku nabídek';

  @override
  String get showEventsWithoutParticipants => 'Zobrazit události bez účastníků';

  @override
  String get includePersonalEventsDescription => 'Zahrnout osobní události bez účastníků';

  @override
  String get upcomingMeetings => 'Nadcházející schůzky';

  @override
  String get checkingNext7Days => 'Kontrola následujících 7 dní';

  @override
  String get shortcuts => 'Klávesové zkratky';

  @override
  String get shortcutChangeInstruction => 'Klikněte na zkratku a změňte ji. Stisknutím Escape zrušíte.';

  @override
  String get importDataDescription => 'Importovat data z jiných zdrojů';

  @override
  String get exportConversationsDescription => 'Exportovat konverzace do JSON';

  @override
  String get exportingConversations => 'Exportování konverzací…';

  @override
  String get deleteKnowledgeGraphQuestion => 'Smazat graf znalostí?';

  @override
  String get connectOmiWithAI => 'Připojte Omi k AI asistentům';

  @override
  String get noAPIKeys => 'Žádné klíče API. Vytvořte jeden, abyste mohli začít.';

  @override
  String get autoCreateWhenDetected => 'Automaticky vytvořit při detekci jména';

  @override
  String get trackPersonalGoals => 'Sledovat osobní cíle na domovské stránce';

  @override
  String get endpointURL => 'URL koncového bodu';

  @override
  String get links => 'Odkazy';

  @override
  String get discordMemberCount => 'Více než 8000 členů na Discordu';

  @override
  String get userInformation => 'Informace o uživateli';

  @override
  String get capabilities => 'Schopnosti';

  @override
  String get previewScreenshots => 'Náhled snímků obrazovky';

  @override
  String get holdOnPreparingForm => 'Počkejte, připravujeme pro vás formulář';

  @override
  String get bySubmittingYouAgreeToOmi => 'Odesláním souhlasíte s Omi ';

  @override
  String get termsAndPrivacyPolicy => 'Podmínky a Zásady ochrany osobních údajů';

  @override
  String get helpsDiagnoseIssuesAutoDeletes => 'Pomáhá diagnostikovat problémy. Automaticky maže po 3 dnech.';

  @override
  String get manageYourApp => 'Správa vaší aplikace';

  @override
  String get updatingYourApp => 'Aktualizace vaší aplikace';

  @override
  String get fetchingYourAppDetails => 'Načítání podrobností vaší aplikace';

  @override
  String get updateAppQuestion => 'Aktualizovat aplikaci?';

  @override
  String get updateAppConfirmation => 'Změny se projeví po kontrole naším týmem.';

  @override
  String get updateApp => 'Aktualizovat aplikaci';

  @override
  String get createAndSubmitNewApp => 'Vytvořte a odešlete novou aplikaci';

  @override
  String appsCount(String count) {
    return 'Aplikace ($count)';
  }

  @override
  String privateAppsCount(String count) {
    return 'Soukromé aplikace ($count)';
  }

  @override
  String publicAppsCount(String count) {
    return 'Veřejné aplikace ($count)';
  }

  @override
  String get no => 'Ne';

  @override
  String get subscriptionCancelledSuccessfully =>
      'Předplatné bylo úspěšně zrušeno. Zůstane aktivní do konce aktuálního fakturačního období.';

  @override
  String get failedToCancelSubscription => 'Zrušení předplatného se nezdařilo. Zkuste to prosím znovu.';

  @override
  String get invalidPaymentUrl => 'Neplatná adresa URL platby';

  @override
  String get permissionsAndTriggers => 'Oprávnění a spouštěče';

  @override
  String get chatFeatures => 'Funkce chatu';

  @override
  String get uninstall => 'Odinstalovat';

  @override
  String get installs => 'INSTALACE';

  @override
  String get priceLabel => 'CENA';

  @override
  String get updatedLabel => 'AKTUALIZOVÁNO';

  @override
  String get createdLabel => 'VYTVOŘENO';

  @override
  String get featuredLabel => 'DOPORUČENÉ';

  @override
  String get cancelSubscriptionQuestion => 'Zrušit předplatné?';

  @override
  String get cancelSubscriptionConfirmation => 'Budete mít přístup do konce aktuálního fakturačního období.';

  @override
  String get cancelSubscriptionButton => 'Zrušit předplatné';

  @override
  String get cancelling => 'Rušení…';

  @override
  String get betaTesterMessage => 'Jste beta tester této aplikace. Zatím není veřejná. Bude veřejná po schválení.';

  @override
  String get appUnderReviewMessage =>
      'Vaše aplikace je v procesu kontroly a viditelná pouze pro vás. Bude veřejná po schválení.';

  @override
  String get appRejectedMessage => 'Vaše aplikace byla zamítnuta. Aktualizujte údaje a znovu odešlete ke kontrole.';

  @override
  String get invalidIntegrationUrl => 'Neplatná URL integrace';

  @override
  String get tapToComplete => 'Klepněte pro dokončení';

  @override
  String get invalidSetupInstructionsUrl => 'Neplatná URL pokynů k nastavení';

  @override
  String get pushToTalk => 'Stiskni a mluv';

  @override
  String get summaryPrompt => 'Výzva pro shrnutí';

  @override
  String get pleaseSelectARating => 'Vyberte prosím hodnocení';

  @override
  String get reviewAddedSuccessfully => 'Recenze úspěšně přidána 🚀';

  @override
  String get reviewUpdatedSuccessfully => 'Recenze úspěšně aktualizována 🚀';

  @override
  String get failedToSubmitReview => 'Odeslání recenze se nezdařilo. Zkuste to prosím znovu.';

  @override
  String get addYourReview => 'Přidejte svou recenzi';

  @override
  String get editYourReview => 'Upravte svou recenzi';

  @override
  String get writeAReviewOptional => 'Napište recenzi (volitelné)';

  @override
  String get submitReview => 'Odeslat recenzi';

  @override
  String get updateReview => 'Aktualizovat recenzi';

  @override
  String get yourReview => 'Vaše recenze';

  @override
  String get anonymousUser => 'Anonymní uživatel';

  @override
  String get issueActivatingApp => 'Při aktivaci této aplikace došlo k problému. Zkuste to prosím znovu.';

  @override
  String get dataAccessNoticeDescription =>
      'Tato aplikace bude mít přístup k vašim datům. Omi AI nenese odpovědnost za to, jak jsou vaše data používána třetími stranami.';

  @override
  String get copyUrl => 'Kopírovat URL';

  @override
  String get txtFormat => 'TXT';

  @override
  String get pdfFormat => 'PDF';

  @override
  String get weekdayMon => 'Po';

  @override
  String get weekdayTue => 'Út';

  @override
  String get weekdayWed => 'St';

  @override
  String get weekdayThu => 'Čt';

  @override
  String get weekdayFri => 'Pá';

  @override
  String get weekdaySat => 'So';

  @override
  String get weekdaySun => 'Ne';

  @override
  String serviceIntegrationComingSoon(String serviceName) {
    return 'Integrace s $serviceName již brzy';
  }

  @override
  String alreadyExportedTo(String platform) {
    return 'Již exportováno do $platform';
  }

  @override
  String get anotherPlatform => 'jinou platformu';

  @override
  String pleaseAuthenticateWithService(String serviceName) {
    return 'Prosím ověřte se pomocí $serviceName v Nastavení > Integrace úkolů';
  }

  @override
  String addingToService(String serviceName) {
    return 'Přidávání do $serviceName…';
  }

  @override
  String addedToService(String serviceName) {
    return 'Přidáno do $serviceName';
  }

  @override
  String failedToAddToService(String serviceName) {
    return 'Nepodařilo se přidat do $serviceName';
  }

  @override
  String get permissionDeniedForAppleReminders => 'Oprávnění pro Apple Reminders bylo zamítnuto';

  @override
  String failedToCreateApiKey(String error) {
    return 'Nepodařilo se vytvořit API klíč poskytovatele: $error';
  }

  @override
  String get createAKey => 'Vytvořit klíč';

  @override
  String get apiKeyRevokedSuccessfully => 'API klíč byl úspěšně odvolán';

  @override
  String failedToRevokeApiKey(String error) {
    return 'Nepodařilo se odvolat API klíč: $error';
  }

  @override
  String get omiApiKeys => 'Omi API klíče';

  @override
  String get apiKeysDescription =>
      'API klíče se používají pro ověření, když vaše aplikace komunikuje se serverem Omi. Umožňují vaší aplikaci vytvářet vzpomínky a bezpečně přistupovat k dalším službám Omi.';

  @override
  String get aboutOmiApiKeys => 'O Omi API klíčích';

  @override
  String get yourNewKey => 'Váš nový klíč:';

  @override
  String get copyToClipboard => 'Kopírovat do schránky';

  @override
  String get pleaseCopyKeyNow => 'Prosím zkopírujte si ho nyní a zapište si ho na bezpečné místo. ';

  @override
  String get willNotSeeAgain => 'Nebudete jej moci znovu zobrazit.';

  @override
  String get revokeKey => 'Odvolat klíč';

  @override
  String get revokeApiKeyQuestion => 'Odvolat API klíč?';

  @override
  String get revokeApiKeyWarning =>
      'Aplikace používající tento klíč ztratí přístup k API. Tuto akci nelze vrátit zpět.';

  @override
  String get revoke => 'Odvolat';

  @override
  String get whatWouldYouLikeToCreate => 'Co byste chtěli vytvořit?';

  @override
  String get createAnApp => 'Vytvořit aplikaci';

  @override
  String get itemApp => 'Aplikace';

  @override
  String keepItemPublic(String item) {
    return 'Ponechat $item veřejnou';
  }

  @override
  String makeItemPublicQuestion(String item) {
    return 'Zveřejnit $item?';
  }

  @override
  String makeItemPrivateQuestion(String item) {
    return 'Zneveřejnit $item?';
  }

  @override
  String makeItemPublicExplanation(String item) {
    return 'Pokud zveřejníte $item, může ji používat kdokoli';
  }

  @override
  String makeItemPrivateExplanation(String item) {
    return 'Pokud nyní zneveřejníte $item, přestane fungovat pro všechny a bude viditelná pouze pro vás';
  }

  @override
  String get manageApp => 'Spravovat aplikaci';

  @override
  String deleteItemTitle(String item) {
    return 'Smazat $item';
  }

  @override
  String deleteItemQuestion(String item) {
    return 'Smazat $item?';
  }

  @override
  String deleteItemConfirmation(String item) {
    return 'Smazání této $item nelze vrátit zpět.';
  }

  @override
  String get revokeKeyQuestion => 'Odvolat klíč?';

  @override
  String revokeKeyConfirmation(String keyName) {
    return 'Vše, co používá \"$keyName\", ztratí přístup. Tuto akci nelze vrátit zpět.';
  }

  @override
  String get createNewKey => 'Vytvořit nový klíč';

  @override
  String get keyNameHint => 'např. Claude Desktop';

  @override
  String get pleaseEnterAName => 'Prosím zadejte název.';

  @override
  String failedToCreateKeyWithError(String error) {
    return 'Nepodařilo se vytvořit klíč: $error';
  }

  @override
  String get failedToCreateKeyTryAgain => 'Nepodařilo se vytvořit klíč. Zkuste to prosím znovu.';

  @override
  String get keyCreated => 'Klíč vytvořen';

  @override
  String get keyCreatedMessage => 'Váš nový klíč byl vytvořen. Prosím zkopírujte si ho nyní. Již ho neuvidíte.';

  @override
  String get keyWord => 'Klíč';

  @override
  String get externalAppAccess => 'Přístup externích aplikací';

  @override
  String get externalAppAccessDescription =>
      'Následující nainstalované aplikace mají externí integrace a mohou přistupovat k vašim datům, jako jsou konverzace a vzpomínky.';

  @override
  String get noExternalAppsHaveAccess => 'Žádné externí aplikace nemají přístup k vašim datům.';

  @override
  String get maximumSecurityE2ee => 'Maximální zabezpečení (E2EE)';

  @override
  String get importantTradeoffs => 'Důležité kompromisy:';

  @override
  String get e2eeTradeoff1 => '• Některé funkce jako integrace externích aplikací mohou být zakázány.';

  @override
  String get e2eeTradeoff2 => '• Pokud ztratíte heslo, vaše data nelze obnovit.';

  @override
  String get featureComingSoon => 'Tato funkce bude brzy k dispozici!';

  @override
  String get migrationInProgressMessage => 'Migrace probíhá. Úroveň ochrany nelze změnit, dokud nebude dokončena.';

  @override
  String get migrationFailed => 'Migrace selhala';

  @override
  String migratingFromTo(String source, String target) {
    return 'Migrace z $source na $target';
  }

  @override
  String objectsCount(String processed, String total) {
    return '$processed / $total objektů';
  }

  @override
  String get secureEncryption => 'Bezpečné šifrování';

  @override
  String get endToEndEncryption => 'End-to-end šifrování';

  @override
  String get dataAlwaysEncrypted => 'Bez ohledu na úroveň jsou vaše data vždy šifrována v klidu i při přenosu.';

  @override
  String get readOnlyScope => 'Pouze pro čtení';

  @override
  String get fullAccessScope => 'Plný přístup';

  @override
  String get readScope => 'Čtení';

  @override
  String get writeScope => 'Zápis';

  @override
  String get apiKeyCreated => 'API klíč vytvořen!';

  @override
  String get saveKeyWarning => 'Uložte si tento klíč nyní! Znovu ho neuvidíte.';

  @override
  String get yourApiKey => 'VÁŠ API KLÍČ';

  @override
  String get tapToCopy => 'Klepnutím zkopírujete';

  @override
  String get copyKey => 'Kopírovat klíč';

  @override
  String get createApiKey => 'Vytvořit API klíč';

  @override
  String get accessDataProgrammatically => 'Programově přistupujte ke svým datům';

  @override
  String get keyNameLabel => 'NÁZEV KLÍČE';

  @override
  String get keyNamePlaceholder => 'např. Moje integrace aplikace';

  @override
  String get permissionsLabel => 'OPRÁVNĚNÍ';

  @override
  String get permissionsInfoNote => 'R = Čtení, W = Zápis. Výchozí je pouze pro čtení, pokud není nic vybráno.';

  @override
  String get developerApi => 'Vývojářské API';

  @override
  String get createAKeyToGetStarted => 'Vytvořte klíč pro začátek';

  @override
  String errorWithMessage(String error) {
    return 'Chyba: $error';
  }

  @override
  String get omiTraining => 'Omi Trénink';

  @override
  String get trainingDataProgram => 'Program trénovacích dat';

  @override
  String get getOmiUnlimitedFree => 'Získejte Omi Pro zdarma přispěním vašich dat k trénování AI modelů.';

  @override
  String get trainingDataBullets => '• Vaše data pomáhají zlepšovat modely AI\n• Sdílena jsou pouze nescitlivá data';

  @override
  String get learnMoreAtOmiTraining => 'Zjistěte více na omi.me/training';

  @override
  String get agreeToContributeData => 'Rozumím a souhlasím s přispěním mých dat pro trénování AI';

  @override
  String get submitRequest => 'Odeslat žádost';

  @override
  String get thankYouRequestUnderReview => 'Děkujeme! Vaše žádost se posuzuje. Budeme vás informovat po schválení.';

  @override
  String planRemainsActiveUntil(String date) {
    return 'Váš plán zůstane aktivní do $date. Poté ztratíte přístup k neomezeným funkcím.';
  }

  @override
  String get confirmCancellation => 'Potvrdit zrušení';

  @override
  String get keepMyPlan => 'Ponechat můj plán';

  @override
  String get subscriptionSetToCancel => 'Vaše předplatné je nastaveno na zrušení na konci období.';

  @override
  String get switchedToOnDevice => 'Přepnuto na přepis na zařízení';

  @override
  String get couldNotSwitchToFreePlan => 'Nelze přepnout na bezplatný plán. Zkuste to prosím znovu.';

  @override
  String get couldNotLoadPlans => 'Nelze načíst dostupné plány. Zkuste to prosím znovu.';

  @override
  String get selectedPlanNotAvailable => 'Vybraný plán není k dispozici. Zkuste to prosím znovu.';

  @override
  String get upgradeToAnnualPlan => 'Upgradovat na roční plán';

  @override
  String get importantBillingInfo => 'Důležité informace o fakturaci:';

  @override
  String get monthlyPlanContinues => 'Váš aktuální měsíční plán bude pokračovat do konce fakturačního období';

  @override
  String get paymentMethodCharged =>
      'Vaše stávající platební metoda bude automaticky účtována po skončení měsíčního plánu';

  @override
  String get annualSubscriptionStarts => 'Vaše 12měsíční roční předplatné začne automaticky po zaúčtování';

  @override
  String get thirteenMonthsCoverage => 'Získáte celkem 13 měsíců pokrytí (aktuální měsíc + 12 měsíců ročně)';

  @override
  String get confirmUpgrade => 'Potvrdit upgrade';

  @override
  String get confirmPlanChange => 'Potvrdit změnu plánu';

  @override
  String get confirmAndProceed => 'Potvrdit a pokračovat';

  @override
  String get upgradeScheduled => 'Upgrade naplánován';

  @override
  String get changePlan => 'Změnit plán';

  @override
  String get upgradeAlreadyScheduled => 'Váš upgrade na roční plán je již naplánován';

  @override
  String get youAreOnUnlimitedPlan => 'Jste na plánu Unlimited.';

  @override
  String planEndedOn(String date) {
    return 'Váš plán skončil $date.\nZnovu se přihlaste nyní - budete okamžitě účtováni za nové fakturační období.';
  }

  @override
  String yourPlanEndsOn(String plan, String date) {
    return 'Váš plán $plan končí $date.';
  }

  @override
  String resubscribeNowNoChargeUntil(String date) {
    return 'Znovu se přihlaste nyní, abyste si zachovali výhody - bez poplatku do $date.';
  }

  @override
  String planSetToCancelOn(String date) {
    return 'Váš plán je nastaven na zrušení $date.\nZnovu se přihlaste nyní, abyste si zachovali výhody - bez poplatku do $date.';
  }

  @override
  String get annualPlanStartsAutomatically => 'Váš roční plán začne automaticky, když skončí váš měsíční plán.';

  @override
  String yourPlanWillRenewOn(String plan, String date) {
    return 'Váš plán $plan se obnoví $date.';
  }

  @override
  String planRenewsOn(String date) {
    return 'Váš plán se obnovuje $date.';
  }

  @override
  String get unlimitedConversations => 'Neomezené konverzace';

  @override
  String get askOmiAnything => 'Zeptejte se Omi na cokoli o svém životě';

  @override
  String get unlockOmiInfiniteMemory => 'Neomezené vzpomínky';

  @override
  String get youreOnAnnualPlan => 'Jste na ročním plánu';

  @override
  String get alreadyBestValuePlan => 'Již máte plán s nejlepší hodnotou. Nejsou potřeba žádné změny.';

  @override
  String get unableToLoadPlans => 'Nepodařilo se načíst plány';

  @override
  String get checkConnectionTryAgain => 'Zkontrolujte připojení a zkuste to znovu.';

  @override
  String get useFreePlan => 'Použít bezplatný plán';

  @override
  String get continueText => 'Pokračovat';

  @override
  String get checkoutExistingSubscription => 'Předplatné již máte. Místo nového předplatného spravujte to stávající.';

  @override
  String get resubscribeFirstToChangePlans => 'Chcete-li změnit plán, nejprve se znovu přihlaste.';

  @override
  String get resubscribe => 'Znovu se přihlásit';

  @override
  String get couldNotOpenPaymentSettings => 'Nelze otevřít nastavení platby. Zkuste to prosím znovu.';

  @override
  String get managePaymentMethod => 'Spravovat platební metodu';

  @override
  String get cancelSubscription => 'Zrušit předplatné';

  @override
  String endsOnDate(String date) {
    return 'Končí $date';
  }

  @override
  String get active => 'Aktivní';

  @override
  String get freePlan => 'Bezplatný plán';

  @override
  String get configure => 'Konfigurovat';

  @override
  String get privacyInformation => 'Informace o soukromí';

  @override
  String get yourPrivacyMattersToUs => 'Na vašem soukromí nám záleží';

  @override
  String get whatWeTrack => 'Co sledujeme';

  @override
  String get anonymityAndPrivacy => 'Anonymita a soukromí';

  @override
  String get optInAndOptOutOptions => 'Možnosti přihlášení a odhlášení';

  @override
  String get ourCommitment => 'Náš závazek';

  @override
  String get password => 'Heslo';

  @override
  String get saveCredentials => 'Uložit přihlašovací údaje';

  @override
  String get clearCredentials => 'Vymazat přihlašovací údaje';

  @override
  String summaryGeneratedForDate(String date) {
    return 'Shrnutí vygenerováno pro $date';
  }

  @override
  String get failedToGenerateSummaryCheckConversations =>
      'Nepodařilo se vygenerovat shrnutí. Ujistěte se, že máte konverzace pro daný den.';

  @override
  String get summaryNotFound => 'Shrnutí nenalezeno';

  @override
  String get yourDaysJourney => 'Vaše denní cesta';

  @override
  String get highlights => 'Zajímavosti';

  @override
  String get unresolvedQuestions => 'Nevyřešené otázky';

  @override
  String get decisions => 'Rozhodnutí';

  @override
  String get learnings => 'Poznatky';

  @override
  String get autoDeletesAfterThreeDays => 'Automaticky smazáno po 3 dnech.';

  @override
  String get knowledgeGraphDeletedSuccessfully => 'Graf znalostí úspěšně smazán';

  @override
  String get exportStartedMayTakeFewSeconds => 'Export zahájen. Může to trvat několik sekund…';

  @override
  String get configureDailySummaryDigest => 'Nastavte si denní přehled úkolů';

  @override
  String accessesDataTypes(String dataTypes) {
    return 'Přistupuje k $dataTypes';
  }

  @override
  String triggeredByType(String triggerType) {
    return 'spuštěno $triggerType';
  }

  @override
  String accessesAndTriggeredBy(String accessDescription, String triggerDescription) {
    return '$accessDescription a je $triggerDescription.';
  }

  @override
  String isTriggeredBy(String triggerDescription) {
    return 'Je $triggerDescription.';
  }

  @override
  String get noSpecificDataAccessConfigured => 'Není nakonfigurován žádný specifický přístup k datům.';

  @override
  String get minutes => 'minut';

  @override
  String get omiHas => 'Omi má:';

  @override
  String get premiumMinutesUsed => 'Prémiové minuty vyčerpány.';

  @override
  String get setupOnDevice => 'Nastavit na zařízení';

  @override
  String get forUnlimitedFreeTranscription => 'pro neomezenou bezplatnou transkripci.';

  @override
  String premiumMinsLeft(int count) {
    return 'Zbývá $count prémiových minut.';
  }

  @override
  String get alwaysAvailable => 'vždy k dispozici.';

  @override
  String get importHistory => 'Historie importu';

  @override
  String get noImportsYet => 'Zatím žádné importy';

  @override
  String get selectZipFileToImport => 'Vyberte soubor .zip pro import!';

  @override
  String get otherDevicesComingSoon => 'Další zařízení již brzy';

  @override
  String get deleteAllLimitlessConversations => 'Smazat všechny konverzace z Limitless?';

  @override
  String get deleteAllLimitlessWarning =>
      'Všechny konverzace importované z Limitless budou smazány. Tuto akci nelze vrátit zpět.';

  @override
  String deletedLimitlessConversations(int count) {
    return 'Smazáno $count konverzací z Limitless';
  }

  @override
  String get failedToDeleteConversations => 'Nepodařilo se smazat konverzace';

  @override
  String get deleteImportedData => 'Smazat importovaná data';

  @override
  String get statusPending => 'Čeká';

  @override
  String get statusProcessing => 'Zpracovává se';

  @override
  String get statusCompleted => 'Dokončeno';

  @override
  String get statusFailed => 'Selhalo';

  @override
  String nConversations(int count) {
    return '$count konverzací';
  }

  @override
  String get pleaseEnterName => 'Prosím zadejte jméno';

  @override
  String get nameMustBeBetweenCharacters => 'Jméno musí mít 2 až 40 znaků';

  @override
  String get deleteSampleQuestion => 'Smazat vzorek?';

  @override
  String deleteSampleConfirmation(String name) {
    return 'Hlasový vzorek osoby $name bude odstraněn. Tuto akci nelze vrátit zpět.';
  }

  @override
  String get confirmDeletion => 'Potvrdit smazání';

  @override
  String deletePersonConfirmation(String name) {
    return 'Tím se odstraní hlasové vzorky osoby $name a nelze to vrátit zpět. Repliky v minulých konverzacích se stanou nepojmenovanými mluvčími.';
  }

  @override
  String get howItWorksTitle => 'Jak to funguje?';

  @override
  String get tapToDelete => 'Klepněte pro smazání';

  @override
  String get newTag => 'NOVÉ';

  @override
  String get needHelpChatWithUs => 'Potřebujete pomoc? Napište nám';

  @override
  String get localStorageEnabled => 'Místní úložiště povoleno';

  @override
  String get localStorageDisabled => 'Místní úložiště zakázáno';

  @override
  String failedToUpdateSettings(String error) {
    return 'Nepodařilo se aktualizovat nastavení: $error';
  }

  @override
  String get privacyNotice => 'Oznámení o ochraně soukromí';

  @override
  String get recordingsMayCaptureOthers =>
      'Nahrávky mohou zachytit hlasy ostatních. Před povolením se ujistěte, že máte souhlas všech účastníků.';

  @override
  String get enable => 'Povolit';

  @override
  String get storeAudioOnPhone => 'Uchovávat zvuk v telefonu';

  @override
  String get on => 'Zap';

  @override
  String get storeAudioDescription =>
      'Nedávné konverzace se okamžitě přehrávají z telefonu. Omi uchovává posledních 7 dní, až 2 GB, a vždy uchová zvuk, který ještě nebyl nahrán. Pokud chcete uchovávat vše, vyberte „Vždy“.';

  @override
  String get cloudStorageEnabled => 'Cloudové úložiště povoleno';

  @override
  String get cloudStorageDisabled => 'Cloudové úložiště zakázáno';

  @override
  String get enableCloudStorage => 'Povolit cloudové úložiště';

  @override
  String get storeAudioOnCloud => 'Ukládat zvuk do cloudu';

  @override
  String get cloudStorageDialogMessage =>
      'Vaše nahrávky v reálném čase budou ukládány do soukromého cloudového úložiště, zatímco mluvíte.';

  @override
  String get storeAudioCloudDescription => 'Nahrávky se nahrávají během mluvení, abyste je mohli později přehrát.';

  @override
  String get downloadingFirmware => 'Stahování firmwaru';

  @override
  String get installingFirmware => 'Instalace firmwaru';

  @override
  String get firmwareUpdateWarning =>
      'Nezavírejte aplikaci ani nevypínejte zařízení. Mohlo by to poškodit vaše zařízení.';

  @override
  String get firmwareUpdated => 'Firmware aktualizován';

  @override
  String restartDeviceToComplete(Object deviceName) {
    return 'Pro dokončení aktualizace restartujte $deviceName.';
  }

  @override
  String get yourDeviceIsUpToDate => 'Vaše zařízení je aktuální';

  @override
  String get currentVersion => 'Aktuální verze';

  @override
  String get latestVersion => 'Nejnovější verze';

  @override
  String get whatsNew => 'Co je nového';

  @override
  String get installUpdate => 'Nainstalovat aktualizaci';

  @override
  String get updateNow => 'Aktualizovat nyní';

  @override
  String get updateGuide => 'Průvodce aktualizací';

  @override
  String get checkingForUpdates => 'Kontrola aktualizací';

  @override
  String get checkingFirmwareVersion => 'Kontrola verze firmwaru…';

  @override
  String get firmwareUpdate => 'Aktualizace firmwaru';

  @override
  String get payments => 'Platby';

  @override
  String get connectPaymentMethodInfo => 'Připojte níže platební metodu a začněte přijímat platby za své aplikace.';

  @override
  String get selectedPaymentMethod => 'Vybraná platební metoda';

  @override
  String get availablePaymentMethods => 'Dostupné platební metody';

  @override
  String get activeStatus => 'Aktivní';

  @override
  String get connectedStatus => 'Připojeno';

  @override
  String get notConnectedStatus => 'Nepřipojeno';

  @override
  String get setActive => 'Nastavit jako aktivní';

  @override
  String get getPaidThroughStripe => 'Získejte platby za prodej aplikací přes Stripe';

  @override
  String get monthlyPayouts => 'Měsíční výplaty';

  @override
  String get monthlyPayoutsDescription => 'Dostávejte měsíční platby přímo na účet, když dosáhnete výdělku 10 \$';

  @override
  String get secureAndReliable => 'Bezpečné a spolehlivé';

  @override
  String get stripeSecureDescription => 'Stripe zajišťuje bezpečné a včasné převody příjmů z vaší aplikace';

  @override
  String get selectYourCountry => 'Vyberte svou zemi';

  @override
  String get countrySelectionPermanent => 'Výběr země je trvalý a nelze jej později změnit.';

  @override
  String get byClickingConnectNow => 'Kliknutím na \"Připojit nyní\" souhlasíte s';

  @override
  String get stripeConnectedAccountAgreement => 'Smlouva o propojeném účtu Stripe';

  @override
  String get errorConnectingToStripe => 'Chyba při připojování k Stripe! Zkuste to prosím později.';

  @override
  String get connectingYourStripeAccount => 'Připojování vašeho účtu Stripe';

  @override
  String get stripeOnboardingInstructions =>
      'Dokončete prosím proces registrace Stripe ve vašem prohlížeči. Tato stránka se automaticky aktualizuje po dokončení.';

  @override
  String get failedTryAgain => 'Selhalo? Zkusit znovu';

  @override
  String get illDoItLater => 'Udělám to později';

  @override
  String get successfullyConnected => 'Úspěšně připojeno!';

  @override
  String get stripeReadyForPayments =>
      'Váš účet Stripe je nyní připraven přijímat platby. Můžete začít vydělávat z prodeje aplikací ihned.';

  @override
  String get updateStripeDetails => 'Aktualizovat údaje Stripe';

  @override
  String get errorUpdatingStripeDetails => 'Chyba při aktualizaci údajů Stripe! Zkuste to prosím později.';

  @override
  String get updatePayPal => 'Aktualizovat PayPal';

  @override
  String get setUpPayPal => 'Nastavit PayPal';

  @override
  String get updatePayPalAccountDetails => 'Aktualizujte údaje svého účtu PayPal';

  @override
  String get connectPayPalToReceivePayments => 'Připojte svůj účet PayPal a začněte přijímat platby za své aplikace';

  @override
  String get paypalEmail => 'E-mail PayPal';

  @override
  String get paypalMeLink => 'Odkaz PayPal.me';

  @override
  String get stripeRecommendation =>
      'Pokud je Stripe k dispozici ve vaší zemi, důrazně doporučujeme jej používat pro rychlejší a snadnější výplaty.';

  @override
  String get updatePayPalDetails => 'Aktualizovat údaje PayPal';

  @override
  String get savePayPalDetails => 'Uložit údaje PayPal';

  @override
  String get pleaseEnterPayPalEmail => 'Zadejte prosím svůj e-mail PayPal';

  @override
  String get pleaseEnterPayPalMeLink => 'Zadejte prosím svůj odkaz PayPal.me';

  @override
  String get doNotIncludeHttpInLink => 'Nezahrnujte http nebo https nebo www do odkazu';

  @override
  String get pleaseEnterValidPayPalMeLink => 'Zadejte prosím platný odkaz PayPal.me';

  @override
  String get pleaseEnterValidEmail => 'Zadejte prosím platnou e-mailovou adresu';

  @override
  String get syncingYourRecordings => 'Synchronizace vašich nahrávek';

  @override
  String get syncYourRecordings => 'Synchronizujte své nahrávky';

  @override
  String get syncNow => 'Synchronizovat nyní';

  @override
  String get error => 'Chyba';

  @override
  String get speechSamples => 'Hlasové vzorky';

  @override
  String additionalSampleIndex(String index) {
    return 'Další vzorek $index';
  }

  @override
  String durationSeconds(String seconds) {
    return 'Délka: $seconds sekund';
  }

  @override
  String get additionalSpeechSampleRemoved => 'Další hlasový vzorek byl odstraněn';

  @override
  String get consentDataMessage =>
      'Pokračováním budou vaše konverzace, nahrávky a osobní údaje bezpečně uloženy na našich serverech. Vaše audio nahrávky a přepisy jsou zpracovávány AI službami třetích stran (včetně Deepgram pro přepis a OpenAI pro analýzu), aby vám poskytly poznatky založené na AI a umožnily všechny funkce aplikace.';

  @override
  String get tasksEmptyStateMessage => 'Začněte konverzaci a vytvořte úkol.';

  @override
  String get clearChatAction => 'Vymazat chat';

  @override
  String get enableApps => 'Povolit aplikace';

  @override
  String get omiAppName => 'Omi';

  @override
  String get showMore => 'zobrazit více ↓';

  @override
  String get showLess => 'zobrazit méně ↑';

  @override
  String get loadingYourRecording => 'Načítání nahrávky…';

  @override
  String get photoDiscardedMessage => 'Tato fotografie byla zahozena, protože nebyla významná.';

  @override
  String get analyzing => 'Analyzování…';

  @override
  String get searchCountries => 'Hledat země...';

  @override
  String get checkingAppleWatch => 'Kontrola Apple Watch…';

  @override
  String get installOmiOnAppleWatch => 'Nainstalujte Omi na\nApple Watch';

  @override
  String get installOmiOnAppleWatchDescription =>
      'Chcete-li používat Apple Watch s Omi, musíte nejprve nainstalovat aplikaci Omi na hodinky.';

  @override
  String get openOmiOnAppleWatch => 'Otevřete Omi na\nApple Watch';

  @override
  String get openOmiOnAppleWatchDescription =>
      'Aplikace Omi je nainstalována na vašem Apple Watch. Otevřete ji a klepněte na Start.';

  @override
  String get openWatchApp => 'Otevřít aplikaci Watch';

  @override
  String get iveInstalledAndOpenedTheApp => 'Nainstaloval(a) jsem a otevřel(a) aplikaci';

  @override
  String get unableToOpenWatchApp =>
      'Otevřete aplikaci Watch na iPhonu. Najděte Omi v sekci Dostupné aplikace a klepněte na Instalovat.';

  @override
  String get appleWatchConnectedSuccessfully => 'Apple Watch úspěšně připojeny!';

  @override
  String get appleWatchNotReachable =>
      'Nepodařilo se nám připojit k vašim Apple Watch. Otevřete Omi na hodinkách a zkuste to znovu.';

  @override
  String errorCheckingConnection(String error) {
    return 'Chyba při kontrole připojení: $error';
  }

  @override
  String get muted => 'Ztlumeno';

  @override
  String get processNow => 'Zpracovat nyní';

  @override
  String get finishedConversation => 'Dokončená konverzace?';

  @override
  String get stopRecordingConfirmation => 'Zastavit nahrávání a shrnout konverzaci hned teď?';

  @override
  String get conversationEndsManually => 'Konverzace skončí pouze ručně.';

  @override
  String conversationSummarizedAfterMinutes(int minutes, String suffix) {
    return 'Konverzace je shrnuta po $minutes minut$suffix bez řeči.';
  }

  @override
  String get dontAskAgain => 'Neptej se mě znovu';

  @override
  String get waitingForTranscriptOrPhotos => 'Čekání na přepis nebo fotografie…';

  @override
  String get noSummaryYet => 'Zatím žádné shrnutí';

  @override
  String hints(String text) {
    return 'Tipy: $text';
  }

  @override
  String get testConversationPrompt => 'Test výzvy konverzace';

  @override
  String get prompt => 'Výzva';

  @override
  String get result => 'Výsledek:';

  @override
  String get compareTranscripts => 'Porovnat přepisy';

  @override
  String get notHelpful => 'Nebylo užitečné';

  @override
  String get exportTasksWithOneTap => 'Exportujte úkoly jedním klepnutím!';

  @override
  String get inProgress => 'Probíhá';

  @override
  String get photos => 'Fotky';

  @override
  String get rawData => 'Nezpracovaná data';

  @override
  String get content => 'Obsah';

  @override
  String get noSummary => 'Žádný souhrn';

  @override
  String get updateOmiFirmware => 'Aktualizovat firmware Omi';

  @override
  String get anErrorOccurredTryAgain => 'Došlo k chybě. Zkuste to prosím znovu.';

  @override
  String get welcomeBackSimple => 'Vítejte zpět';

  @override
  String get addVocabularyDescription => 'Přidejte slova, která má Omi rozpoznat během přepisu.';

  @override
  String get enterWordsCommaSeparated => 'Zadejte slova (oddělená čárkou)';

  @override
  String get whenToReceiveDailySummary => 'Kdy obdržet denní shrnutí';

  @override
  String get checkingNextSevenDays => 'Kontrola následujících 7 dnů';

  @override
  String failedToDeleteError(String error) {
    return 'Smazání se nezdařilo: $error';
  }

  @override
  String get developerApiKeys => 'Vývojářské API klíče';

  @override
  String get noApiKeysCreateOne => 'Žádné API klíče. Vytvořte jeden pro začátek.';

  @override
  String get commandRequired => '⌘ je vyžadováno';

  @override
  String get spaceKey => 'Mezerník';

  @override
  String loadMoreRemaining(String count) {
    return 'Načíst více ($count zbývá)';
  }

  @override
  String wrappedTopPercentUser(String percentile) {
    return 'Top $percentile% uživatel';
  }

  @override
  String get wrappedMinutes => 'minut';

  @override
  String get wrappedConversations => 'konverzací';

  @override
  String get wrappedDaysActive => 'aktivních dnů';

  @override
  String get wrappedYouTalkedAbout => 'Mluvili jste o';

  @override
  String get wrappedActionItems => 'Úkoly';

  @override
  String get wrappedTasksCreated => 'vytvořených úkolů';

  @override
  String get wrappedCompleted => 'dokončeno';

  @override
  String wrappedCompletionRate(String rate) {
    return '$rate% míra dokončení';
  }

  @override
  String get wrappedYourTopDays => 'Vaše nejlepší dny';

  @override
  String get wrappedBestMoments => 'Nejlepší momenty';

  @override
  String get wrappedMyBuddies => 'Moji kamarádi';

  @override
  String get wrappedCouldntStopTalkingAbout => 'Nemohl jsem přestat mluvit o';

  @override
  String get wrappedShow => 'SERIÁL';

  @override
  String get wrappedMovie => 'FILM';

  @override
  String get wrappedBook => 'KNIHA';

  @override
  String get wrappedCelebrity => 'CELEBRITA';

  @override
  String get wrappedFood => 'JÍDLO';

  @override
  String get wrappedMovieRecs => 'Filmová doporučení pro přátele';

  @override
  String get wrappedBiggest => 'Největší';

  @override
  String get wrappedStruggle => 'Výzva';

  @override
  String get wrappedButYouPushedThrough => 'Ale zvládli jste to 💪';

  @override
  String get wrappedWin => 'Výhra';

  @override
  String get wrappedYouDidIt => 'Dokázali jste to! 🎉';

  @override
  String get wrappedTopPhrases => 'Top 5 frází';

  @override
  String get wrappedMins => 'min';

  @override
  String get wrappedConvos => 'konverzací';

  @override
  String get wrappedDays => 'dnů';

  @override
  String get wrappedMyBuddiesLabel => 'MOJI KAMARÁDI';

  @override
  String get wrappedObsessionsLabel => 'POSEDLOSTI';

  @override
  String get wrappedStruggleLabel => 'VÝZVA';

  @override
  String get wrappedWinLabel => 'VÝHRA';

  @override
  String get wrappedTopPhrasesLabel => 'TOP FRÁZE';

  @override
  String get wrappedLetsHitRewind => 'Přetočme zpět tvůj';

  @override
  String get wrappedGenerateMyWrapped => 'Vygenerovat můj Wrapped';

  @override
  String get wrappedProcessingDefault => 'Zpracování…';

  @override
  String get wrappedCreatingYourStory => 'Vytváříme tvůj\npříběh roku 2025…';

  @override
  String get wrappedSomethingWentWrong => 'Něco se\npokazilo';

  @override
  String get wrappedAnErrorOccurred => 'Došlo k chybě';

  @override
  String get wrappedTryAgain => 'Zkusit znovu';

  @override
  String get wrappedNoDataAvailable => 'Žádná data nejsou k dispozici';

  @override
  String get wrappedOmiLifeRecap => 'Omi shrnutí života';

  @override
  String get wrappedSwipeUpToBegin => 'Přejeď nahoru pro začátek';

  @override
  String get wrappedShareText => 'Můj rok 2025, zachycený Omi ✨ omi.me/wrapped';

  @override
  String get wrappedFailedToShare => 'Sdílení se nezdařilo. Zkuste to prosím znovu.';

  @override
  String get wrappedFailedToStartGeneration => 'Spuštění generování se nezdařilo. Zkuste to prosím znovu.';

  @override
  String get wrappedStarting => 'Spouštím…';

  @override
  String get wrappedShare => 'Sdílet';

  @override
  String get wrappedShareYourWrapped => 'Sdílej svůj Wrapped';

  @override
  String get wrappedMy2025 => 'Můj 2025';

  @override
  String get wrappedRememberedByOmi => 'zachycený Omi';

  @override
  String get wrappedMostFunDay => 'Nejzábavnější';

  @override
  String get wrappedMostProductiveDay => 'Nejproduktivnější';

  @override
  String get wrappedMostIntenseDay => 'Nejintenzivnější';

  @override
  String get wrappedFunniestMoment => 'Nejvtipnější';

  @override
  String get wrappedMostCringeMoment => 'Nejtrapnější';

  @override
  String get wrappedMinutesLabel => 'minut';

  @override
  String get wrappedConversationsLabel => 'konverzací';

  @override
  String get wrappedDaysActiveLabel => 'aktivních dnů';

  @override
  String get wrappedTasksGenerated => 'vytvořených úkolů';

  @override
  String get wrappedTasksCompleted => 'dokončených úkolů';

  @override
  String get wrappedTopFivePhrases => 'Top 5 frází';

  @override
  String get wrappedAGreatDay => 'Skvělý den';

  @override
  String get wrappedGettingItDone => 'Dostat to hotové';

  @override
  String get wrappedAChallenge => 'Výzva';

  @override
  String get wrappedAHilariousMoment => 'Vtipný moment';

  @override
  String get wrappedThatAwkwardMoment => 'Ten trapný moment';

  @override
  String get wrappedYouHadFunnyMoments => 'Letos jsi měl/a vtipné chvíle!';

  @override
  String get wrappedWeveAllBeenThere => 'Všichni jsme tam byli!';

  @override
  String get wrappedFriend => 'Přítel';

  @override
  String get wrappedYourBuddy => 'Tvůj kamarád!';

  @override
  String get wrappedNotMentioned => 'Nezmíněno';

  @override
  String get wrappedTheHardPart => 'Těžká část';

  @override
  String get wrappedPersonalGrowth => 'Osobní růst';

  @override
  String get wrappedFunDay => 'Zábavný';

  @override
  String get wrappedProductiveDay => 'Produktivní';

  @override
  String get wrappedIntenseDay => 'Intenzivní';

  @override
  String get wrappedFunnyMomentTitle => 'Vtipný moment';

  @override
  String get wrappedCringeMomentTitle => 'Trapný moment';

  @override
  String get wrappedYouTalkedAboutBadge => 'Mluvil/a jsi o';

  @override
  String get wrappedCompletedLabel => 'Dokončeno';

  @override
  String get wrappedMyBuddiesCard => 'Moji kamarádi';

  @override
  String get wrappedBuddiesLabel => 'KAMARÁDI';

  @override
  String get wrappedObsessionsLabelUpper => 'POSEDLOSTI';

  @override
  String get wrappedStruggleLabelUpper => 'BOJ';

  @override
  String get wrappedWinLabelUpper => 'VÝHRA';

  @override
  String get wrappedTopPhrasesLabelUpper => 'TOP FRÁZE';

  @override
  String get wrappedYourHeader => 'Tvoje';

  @override
  String get wrappedTopDaysHeader => 'Nejlepší dny';

  @override
  String get wrappedYourTopDaysBadge => 'Tvoje nejlepší dny';

  @override
  String get wrappedBestHeader => 'Nejlepší';

  @override
  String get wrappedMomentsHeader => 'Momenty';

  @override
  String get wrappedBestMomentsBadge => 'Nejlepší momenty';

  @override
  String get wrappedBiggestHeader => 'Největší';

  @override
  String get wrappedStruggleHeader => 'Boj';

  @override
  String get wrappedWinHeader => 'Výhra';

  @override
  String get wrappedButYouPushedThroughEmoji => 'Ale zvládl/a jsi to 💪';

  @override
  String get wrappedYouDidItEmoji => 'Dokázal/a jsi to! 🎉';

  @override
  String get wrappedHours => 'hodin';

  @override
  String get wrappedActions => 'akcí';

  @override
  String get multipleSpeakersDetected => 'Bylo detekováno více mluvčích';

  @override
  String get multipleSpeakersDescription =>
      'Zdá se, že v nahrávce je více mluvčích. Ujistěte se, že jste na tichém místě a zkuste to znovu.';

  @override
  String get invalidRecordingDetected => 'Byla detekována neplatná nahrávka';

  @override
  String get notEnoughSpeechDescription => 'Nebylo detekováno dostatek řeči. Mluvte více a zkuste to znovu.';

  @override
  String get speechDurationDescription => 'Ujistěte se, že mluvíte alespoň 5 sekund a ne více než 90.';

  @override
  String get connectionLostDescription =>
      'Připojení bylo přerušeno. Zkontrolujte své internetové připojení a zkuste to znovu.';

  @override
  String get howToTakeGoodSample => 'Jak pořídit dobrý vzorek?';

  @override
  String get goodSampleInstructions =>
      '1. Ujistěte se, že jste na tichém místě.\n2. Mluvte jasně a přirozeně.\n3. Ujistěte se, že je vaše zařízení v přirozené poloze na krku.\n\nJakmile je vytvořen, můžete jej vždy vylepšit nebo udělat znovu.';

  @override
  String get noDeviceConnectedUseMic => 'Žádné připojené zařízení. Bude použit mikrofon telefonu.';

  @override
  String get doItAgain => 'Udělat znovu';

  @override
  String get listenToSpeechProfile => 'Poslechnout můj hlasový profil ➡️';

  @override
  String get recognizingOthers => 'Rozpoznávání ostatních 👀';

  @override
  String get keepGoingGreat => 'Pokračuj, jde ti to skvěle';

  @override
  String get somethingWentWrongTryAgain => 'Něco se pokazilo! Zkuste to prosím znovu později.';

  @override
  String get uploadingVoiceProfile => 'Nahrávání vašeho hlasového profilu….';

  @override
  String get memorizingYourVoice => 'Ukládání vašeho hlasu…';

  @override
  String get personalizingExperience => 'Přizpůsobování vašeho zážitku…';

  @override
  String get keepSpeakingUntil100 => 'Mluvte dál, dokud nedosáhnete 100%.';

  @override
  String get greatJobAlmostThere => 'Skvělá práce, už jste skoro tam';

  @override
  String get soCloseJustLittleMore => 'Tak blízko, jen ještě trochu';

  @override
  String get notificationFrequency => 'Frekvence oznámení';

  @override
  String get controlNotificationFrequency => 'Ovládejte, jak často vám Omi posílá proaktivní oznámení.';

  @override
  String get yourScore => 'Vaše skóre';

  @override
  String get dailyScoreBreakdown => 'Rozpis denního skóre';

  @override
  String get todaysScore => 'Dnešní skóre';

  @override
  String get tasksCompleted => 'Dokončené úkoly';

  @override
  String get completionRate => 'Míra dokončení';

  @override
  String get howItWorks => 'Jak to funguje';

  @override
  String get dailyScoreExplanation =>
      'Vaše denní skóre je založeno na plnění úkolů. Dokončete své úkoly pro zlepšení skóre!';

  @override
  String get notificationFrequencyDescription =>
      'Ovládejte, jak často vám Omi zasílá proaktivní oznámení a připomínky.';

  @override
  String get sliderOff => 'Vyp.';

  @override
  String get sliderMax => 'Max.';

  @override
  String summaryGeneratedFor(String date) {
    return 'Shrnutí vygenerováno pro $date';
  }

  @override
  String get failedToGenerateSummary =>
      'Nepodařilo se vygenerovat shrnutí. Ujistěte se, že máte konverzace pro tento den.';

  @override
  String get recap => 'Rekapitulace';

  @override
  String deleteQuoted(String name) {
    return 'Smazat \"$name\"';
  }

  @override
  String moveConversationsTo(int count) {
    return 'Přesunout $count konverzací do:';
  }

  @override
  String get noFolder => 'Bez složky';

  @override
  String get removeFromAllFolders => 'Odebrat ze všech složek';

  @override
  String get searchAppsPlaceholder => 'Hledat v 1500+ aplikacích';

  @override
  String get filters => 'Filtry';

  @override
  String get frequencyOff => 'Vypnuto';

  @override
  String get frequencyMinimal => 'Minimální';

  @override
  String get frequencyLow => 'Nízká';

  @override
  String get frequencyBalanced => 'Vyvážená';

  @override
  String get frequencyHigh => 'Vysoká';

  @override
  String get frequencyMaximum => 'Maximální';

  @override
  String get frequencyDescOff => 'Žádná proaktivní upozornění';

  @override
  String get frequencyDescMinimal => 'Jen naléhavé věci, asi 1–3 denně';

  @override
  String get frequencyDescLow => 'Jen důležité věci, asi 3–5 denně';

  @override
  String get frequencyDescBalanced => 'Užitečné návrhy, asi 5–8 denně';

  @override
  String get frequencyDescHigh => 'Více návrhů, asi 6–9 denně';

  @override
  String get frequencyDescMaximum => 'Každé užitečné propojení, až 9 denně';

  @override
  String get clearChatQuestion => 'Vymazat chat?';

  @override
  String get syncingMessages => 'Synchronizace zpráv se serverem…';

  @override
  String get chatAppsTitle => 'Chat aplikace';

  @override
  String get selectApp => 'Vybrat aplikaci';

  @override
  String get noChatAppsEnabled => 'Žádné chat aplikace nejsou povoleny.\nKlepněte na \"Povolit aplikace\" pro přidání.';

  @override
  String get disable => 'Zakázat';

  @override
  String get photoLibrary => 'Knihovna fotek';

  @override
  String get chooseFile => 'Vybrat soubor';

  @override
  String get connectAiAssistantsToYourData => 'Připojte AI asistenty k vašim datům';

  @override
  String get oAuth => 'OAuth';

  @override
  String get trackYourGoalsOnHomepage => 'Sledujte své osobní cíle na domovské stránce';

  @override
  String get deleteRecording => 'Smazat nahrávku';

  @override
  String get thisCannotBeUndone => 'Tuto akci nelze vrátit zpět.';

  @override
  String get sdCard => 'SD karta';

  @override
  String get fromSd => 'Z SD';

  @override
  String get limitless => 'Limitless';

  @override
  String get syncingStatus => 'Synchronizace';

  @override
  String get failedStatus => 'Selhalo';

  @override
  String etaLabel(String time) {
    return 'Odhadovaný čas: $time';
  }

  @override
  String get phone => 'Telefon';

  @override
  String get cancelSync => 'Zrušit synchronizaci';

  @override
  String get cancelSyncMessage => 'Již stažená data budou uložena. Můžete pokračovat později.';

  @override
  String get syncCancelled => 'Synchronizace zrušena';

  @override
  String get deleteProcessedFiles => 'Smazat zpracované soubory';

  @override
  String get processedFilesDeleted => 'Zpracované soubory smazány';

  @override
  String get deviceNotResponding => 'Zařízení neodpovídá. Zkuste to prosím znovu.';

  @override
  String get sdCardProcessing => 'Zpracování SD karty';

  @override
  String sdCardProcessingMessage(int count) {
    return 'Zpracovávání $count nahrávek. Soubory budou poté odstraněny z SD karty.';
  }

  @override
  String get process => 'Zpracovat';

  @override
  String get processingFailed => 'Zpracování selhalo';

  @override
  String get downloadingFromSdCard => 'Stahování z SD karty';

  @override
  String conversationsCreated(int count) {
    return 'Vytvořeno $count konverzací';
  }

  @override
  String get internetRequired => 'Vyžadováno připojení k internetu';

  @override
  String get processAudio => 'Zpracovat zvuk';

  @override
  String get start => 'Spustit';

  @override
  String get noRecordings => 'Žádné nahrávky';

  @override
  String get audioFromOmiWillAppearHere => 'Zvuk z vašeho zařízení Omi se zobrazí zde';

  @override
  String get deleteProcessed => 'Smazat zpracované';

  @override
  String get tryDifferentFilter => 'Zkuste jiný filtr';

  @override
  String get recordings => 'Nahrávky';

  @override
  String get enableRemindersAccess => 'Pro použití Apple Připomínek povolte přístup k Připomínkám v Nastavení';

  @override
  String todayAtTime(String time) {
    return 'Dnes v $time';
  }

  @override
  String yesterdayAtTime(String time) {
    return 'Včera v $time';
  }

  @override
  String get lessThanAMinute => 'Méně než minuta';

  @override
  String estimatedMinutes(int count) {
    return '~$count minut(a)';
  }

  @override
  String estimatedHours(int count) {
    return '~$count hodin(a)';
  }

  @override
  String estimatedTimeRemaining(String time) {
    return 'Odhad: zbývá $time';
  }

  @override
  String get summarizingConversation => 'Shrnutí konverzace…\nMůže to trvat několik sekund';

  @override
  String get resummarizingConversation => 'Opětovné shrnutí konverzace…\nMůže to trvat několik sekund';

  @override
  String get nothingInterestingRetry => 'Nic zajímavého nenalezeno,\nchcete to zkusit znovu?';

  @override
  String get noSummaryForConversation => 'Pro tuto konverzaci\nnení k dispozici shrnutí.';

  @override
  String get unknownLocation => 'Neznámá poloha';

  @override
  String get couldNotLoadMap => 'Mapu se nepodařilo načíst';

  @override
  String get triggerConversationIntegration => 'Spustit integraci vytvoření konverzace';

  @override
  String get webhookUrlNotSet => 'URL webhooku není nastavena';

  @override
  String get setWebhookUrlInSettings => 'Pro použití této funkce nastavte URL webhooku v nastavení vývojáře.';

  @override
  String get sendWebUrl => 'Odeslat webovou URL';

  @override
  String get sendTranscript => 'Odeslat přepis';

  @override
  String get sendSummary => 'Odeslat shrnutí';

  @override
  String get debugModeDetected => 'Zjištěn režim ladění';

  @override
  String get performanceReduced => 'Výkon snížen 5-10x. Použijte režim Release.';

  @override
  String autoClosingInSeconds(int seconds) {
    return 'Automatické zavření za ${seconds}s';
  }

  @override
  String get modelRequired => 'Vyžadován model';

  @override
  String get downloadWhisperModel => 'Před uložením prosím stáhněte model Whisper.';

  @override
  String get deviceNotCompatible => 'Zařízení není kompatibilní';

  @override
  String get deviceRequirements => 'Vaše zařízení nesplňuje požadavky pro přepis na zařízení.';

  @override
  String get willLikelyCrash => 'Povolení pravděpodobně způsobí pád nebo zamrznutí aplikace.';

  @override
  String get transcriptionSlowerLessAccurate => 'Přepis bude výrazně pomalejší a méně přesný.';

  @override
  String get proceedAnyway => 'Přesto pokračovat';

  @override
  String get olderDeviceDetected => 'Zjištěno starší zařízení';

  @override
  String get onDeviceSlower => 'Přepis na zařízení může být na tomto zařízení pomalejší.';

  @override
  String get batteryUsageHigher => 'Spotřeba baterie bude vyšší než u cloudového přepisu.';

  @override
  String get considerOmiCloud => 'Zvažte použití Omi Cloud pro lepší výkon.';

  @override
  String get highResourceUsage => 'Vysoká spotřeba prostředků';

  @override
  String get onDeviceIntensive => 'Přepis na zařízení je výpočetně náročný.';

  @override
  String get batteryDrainIncrease => 'Spotřeba baterie se výrazně zvýší.';

  @override
  String get deviceMayWarmUp => 'Zařízení se může při delším používání zahřát.';

  @override
  String get speedAccuracyLower => 'Rychlost a přesnost mohou být nižší než u cloudových modelů.';

  @override
  String get cloudProvider => 'Cloudový poskytovatel';

  @override
  String get viewUsage => 'Zobrazit využití';

  @override
  String get localProcessingInfo =>
      'Zvuk je zpracováván lokálně. Funguje offline, je soukromější, ale spotřebovává více baterie.';

  @override
  String get model => 'Model';

  @override
  String get performanceWarning => 'Varování o výkonu';

  @override
  String get largeModelWarning =>
      'Tento model je velký a může způsobit pád aplikace nebo velmi pomalý běh na mobilních zařízeních.\n\nDoporučuje se \"small\" nebo \"base\".';

  @override
  String get usingNativeIosSpeech => 'Používání nativního rozpoznávání řeči iOS';

  @override
  String get noModelDownloadRequired => 'Bude použit nativní hlasový modul vašeho zařízení. Není nutné stahovat model.';

  @override
  String get modelReady => 'Model připraven';

  @override
  String get redownload => 'Stáhnout znovu';

  @override
  String get doNotCloseApp => 'Prosím nezavírejte aplikaci.';

  @override
  String get downloading => 'Stahování…';

  @override
  String get downloadModel => 'Stáhnout model';

  @override
  String estimatedSize(String size) {
    return 'Odhadovaná velikost: ~$size MB';
  }

  @override
  String availableSpace(String space) {
    return 'Dostupné místo: $space';
  }

  @override
  String get notEnoughSpace => 'Varování: Nedostatek místa!';

  @override
  String get download => 'Stáhnout';

  @override
  String downloadError(String error) {
    return 'Chyba stahování: $error';
  }

  @override
  String get cancelled => 'Zrušeno';

  @override
  String get deviceNotCompatibleTitle => 'Zařízení není kompatibilní';

  @override
  String get deviceNotMeetRequirements => 'Vaše zařízení nesplňuje požadavky pro přepis na zařízení.';

  @override
  String get transcriptionSlowerOnDevice => 'Přepis na zařízení může být na tomto zařízení pomalejší.';

  @override
  String get computationallyIntensive => 'Přepis na zařízení je výpočetně náročný.';

  @override
  String get batteryDrainSignificantly => 'Vybíjení baterie se výrazně zvýší.';

  @override
  String get audioProcessedLocally =>
      'Zvuk je zpracováván lokálně. Funguje offline, je soukromější, ale spotřebovává více baterie.';

  @override
  String get languageLabel => 'Jazyk';

  @override
  String get modelLabel => 'Model';

  @override
  String get modelTooLargeWarning =>
      'Tento model je velký a může způsobit pád aplikace nebo velmi pomalý běh na mobilních zařízeních.\n\nDoporučuje se small nebo base.';

  @override
  String get nativeEngineNoDownload => 'Bude použit nativní hlasový engine vašeho zařízení. Není nutné stahovat model.';

  @override
  String modelReadyWithName(String model) {
    return 'Model připraven ($model)';
  }

  @override
  String get reDownload => 'Znovu stáhnout';

  @override
  String downloadingModelProgress(String model, String received, String total) {
    return 'Stahování $model: $received / $total MB';
  }

  @override
  String preparingModel(String model) {
    return 'Příprava $model…';
  }

  @override
  String downloadErrorWithMessage(String error) {
    return 'Chyba stahování: $error';
  }

  @override
  String estimatedSizeWithValue(String size) {
    return 'Odhadovaná velikost: ~$size MB';
  }

  @override
  String availableSpaceWithValue(String space) {
    return 'Dostupné místo: $space';
  }

  @override
  String get omiTranscriptionOptimized =>
      'Živý přepis Omi je navržený pro konverzace v reálném čase a označuje, kdo co řekl.';

  @override
  String get reset => 'Resetovat';

  @override
  String get useTemplateFrom => 'Použít šablonu od';

  @override
  String get selectProviderTemplate => 'Vyberte šablonu poskytovatele…';

  @override
  String get quicklyPopulateResponse => 'Rychle vyplnit známým formátem odpovědi poskytovatele';

  @override
  String get quicklyPopulateRequest => 'Rychle vyplnit známým formátem požadavku poskytovatele';

  @override
  String get invalidJsonError => 'Neplatný JSON';

  @override
  String downloadModelWithName(String model) {
    return 'Stáhnout model ($model)';
  }

  @override
  String modelNameWithFile(String model) {
    return 'Model: $model';
  }

  @override
  String get device => 'Zařízení';

  @override
  String get chatAssistantsTitle => 'Chat asistenti';

  @override
  String get permissionReadConversations => 'Číst konverzace';

  @override
  String get permissionReadMemories => 'Číst vzpomínky';

  @override
  String get permissionReadTasks => 'Číst úkoly';

  @override
  String get permissionCreateConversations => 'Vytvářet konverzace';

  @override
  String get permissionCreateMemories => 'Vytvářet vzpomínky';

  @override
  String get permissionTypeAccess => 'Přístup';

  @override
  String get permissionTypeCreate => 'Vytvořit';

  @override
  String get permissionTypeTrigger => 'Spouštěč';

  @override
  String get permissionDescReadConversations => 'Tato aplikace může přistupovat k vašim konverzacím.';

  @override
  String get permissionDescReadMemories => 'Tato aplikace může přistupovat k vašim vzpomínkám.';

  @override
  String get permissionDescReadTasks => 'Tato aplikace může přistupovat k vašim úkolům.';

  @override
  String get permissionDescCreateConversations => 'Tato aplikace může vytvářet nové konverzace.';

  @override
  String get permissionDescCreateMemories => 'Tato aplikace může vytvářet nové vzpomínky.';

  @override
  String get realtimeListening => 'Poslech v reálném čase';

  @override
  String get setupCompleted => 'Dokončeno';

  @override
  String get pleaseSelectRating => 'Prosím vyberte hodnocení';

  @override
  String get writeReviewOptional => 'Napsat recenzi (volitelné)';

  @override
  String get setupQuestionsIntro => 'Pomozte nám vylepšit Omi odpověďmi na pár otázek. 🫶 💜';

  @override
  String get setupQuestionProfession => '1. Čím se zabýváte?';

  @override
  String get setupQuestionUsage => '2. Kde plánujete Omi používat?';

  @override
  String get setupQuestionAge => '3. Jaká je vaše věková kategorie?';

  @override
  String get setupAnswerAllQuestions => 'Ještě jste neodpověděli na všechny otázky! 🥺';

  @override
  String get setupSkipHelp => 'Přeskočit, nechci pomáhat :C';

  @override
  String get professionEntrepreneur => 'Podnikatel';

  @override
  String get professionSoftwareEngineer => 'Softwarový inženýr';

  @override
  String get professionProductManager => 'Produktový manažer';

  @override
  String get professionExecutive => 'Manažer';

  @override
  String get professionSales => 'Obchod';

  @override
  String get professionStudent => 'Student';

  @override
  String get usageAtWork => 'V práci';

  @override
  String get usageIrlEvents => 'Na akcích';

  @override
  String get usageOnline => 'Online';

  @override
  String get usageSocialSettings => 'Ve společnosti';

  @override
  String get usageEverywhere => 'Všude';

  @override
  String get customBackendUrlTitle => 'Vlastní URL serveru';

  @override
  String get backendUrlLabel => 'URL serveru';

  @override
  String get saveUrlButton => 'Uložit URL';

  @override
  String get enterBackendUrlError => 'Zadejte prosím URL serveru';

  @override
  String get urlMustEndWithSlashError => 'URL musí končit \"/\"';

  @override
  String get invalidUrlError => 'Zadejte prosím platnou URL';

  @override
  String get backendUrlSavedSuccess => 'URL serveru byla úspěšně uložena!';

  @override
  String get signInTitle => 'Přihlásit se';

  @override
  String get signInButton => 'Přihlásit se';

  @override
  String get enterEmailError => 'Zadejte prosím svůj e-mail';

  @override
  String get invalidEmailError => 'Zadejte prosím platný e-mail';

  @override
  String get enterPasswordError => 'Zadejte prosím své heslo';

  @override
  String get passwordMinLengthError => 'Heslo musí mít alespoň 8 znaků';

  @override
  String get signInSuccess => 'Přihlášení úspěšné!';

  @override
  String get alreadyHaveAccountLogin => 'Máte již účet? Přihlaste se';

  @override
  String get emailLabel => 'E-mail';

  @override
  String get passwordLabel => 'Heslo';

  @override
  String get createAccountTitle => 'Vytvořit účet';

  @override
  String get nameLabel => 'Jméno';

  @override
  String get repeatPasswordLabel => 'Zopakujte heslo';

  @override
  String get signUpButton => 'Registrovat se';

  @override
  String get enterNameError => 'Zadejte prosím své jméno';

  @override
  String get passwordsDoNotMatch => 'Hesla se neshodují';

  @override
  String get signUpSuccess => 'Registrace úspěšná!';

  @override
  String get loadingKnowledgeGraph => 'Načítání znalostního grafu…';

  @override
  String get noKnowledgeGraphYet => 'Zatím žádný znalostní graf';

  @override
  String get buildingKnowledgeGraphFromMemories => 'Vytváření znalostního grafu ze vzpomínek…';

  @override
  String get knowledgeGraphWillBuildAutomatically =>
      'Váš znalostní graf se vytvoří automaticky, jakmile vytvoříte nové vzpomínky.';

  @override
  String get buildGraphButton => 'Vytvořit graf';

  @override
  String get checkOutMyMemoryGraph => 'Podívejte se na můj graf paměti!';

  @override
  String get getButton => 'Získat';

  @override
  String openingApp(String appName) {
    return 'Otevírám $appName…';
  }

  @override
  String get writeSomething => 'Napište něco';

  @override
  String get submitReply => 'Odeslat odpověď';

  @override
  String get editYourReply => 'Upravit odpověď';

  @override
  String get replyToReview => 'Odpovědět na recenzi';

  @override
  String get rateAndReviewThisApp => 'Ohodnoťte a recenzujte tuto aplikaci';

  @override
  String get noChangesInReview => 'Žádné změny v recenzi k aktualizaci.';

  @override
  String get cantRateWithoutInternet => 'Nelze hodnotit aplikaci bez připojení k internetu.';

  @override
  String get appAnalytics => 'Analytika aplikace';

  @override
  String get learnMoreLink => 'zjistit více';

  @override
  String get moneyEarned => 'Vyděláno';

  @override
  String get writeYourReply => 'Napište svou odpověď…';

  @override
  String get replySentSuccessfully => 'Odpověď byla úspěšně odeslána';

  @override
  String failedToSendReply(String error) {
    return 'Nepodařilo se odeslat odpověď: $error';
  }

  @override
  String get send => 'Odeslat';

  @override
  String starFilter(int count) {
    return '$count hvězda';
  }

  @override
  String get noReviewsFound => 'Nebyly nalezeny žádné recenze';

  @override
  String get editReply => 'Upravit odpověď';

  @override
  String get reply => 'Odpověď';

  @override
  String starFilterLabel(int count) {
    return '$count hvězda';
  }

  @override
  String get sharePublicLink => 'Sdílet veřejný odkaz';

  @override
  String get connectedKnowledgeData => 'Připojená znalostní data';

  @override
  String get enterName => 'Zadejte jméno';

  @override
  String get goal => 'CÍL';

  @override
  String get tapToTrackThisGoal => 'Klepnutím začnete sledovat tento cíl';

  @override
  String get tapToSetAGoal => 'Klepnutím nastavte cíl';

  @override
  String get processedConversations => 'Zpracované konverzace';

  @override
  String get updatedConversations => 'Aktualizované konverzace';

  @override
  String get newConversations => 'Nové konverzace';

  @override
  String get summaryTemplate => 'Šablona souhrnu';

  @override
  String get suggestedTemplates => 'Navrhované šablony';

  @override
  String get otherTemplates => 'Ostatní šablony';

  @override
  String get availableTemplates => 'Dostupné šablony';

  @override
  String get getCreative => 'Buďte kreativní';

  @override
  String get defaultLabel => 'Výchozí';

  @override
  String get lastUsedLabel => 'Naposledy použito';

  @override
  String get setDefaultApp => 'Nastavit výchozí aplikaci';

  @override
  String setDefaultAppContent(String appName) {
    return 'Nastavit $appName jako výchozí aplikaci pro shrnutí?\n\nTato aplikace bude automaticky použita pro všechna budoucí shrnutí konverzací.';
  }

  @override
  String get setDefaultButton => 'Nastavit výchozí';

  @override
  String setAsDefaultSuccess(String appName) {
    return '$appName nastavena jako výchozí aplikace pro shrnutí';
  }

  @override
  String get createCustomTemplate => 'Vytvořit vlastní šablonu';

  @override
  String get allTemplates => 'Všechny šablony';

  @override
  String failedToInstallApp(String appName) {
    return 'Nepodařilo se nainstalovat $appName. Zkuste to prosím znovu.';
  }

  @override
  String errorInstallingApp(String appName, String error) {
    return 'Chyba při instalaci $appName: $error';
  }

  @override
  String tagSpeaker(int speakerId) {
    return 'Označit mluvčího $speakerId';
  }

  @override
  String get personNameAlreadyExists => 'Osoba s tímto jménem již existuje.';

  @override
  String get selectYouFromList => 'Pro označení sebe vyberte prosím \"Vy\" ze seznamu.';

  @override
  String get enterPersonsName => 'Zadejte jméno osoby';

  @override
  String get addPerson => 'Přidat osobu';

  @override
  String tagOtherSegmentsFromSpeaker(int selected, int total) {
    return 'Označit ostatní segmenty od tohoto mluvčího ($selected/$total)';
  }

  @override
  String get tagOtherSegments => 'Označit ostatní segmenty';

  @override
  String get managePeople => 'Správa osob';

  @override
  String get shareViaSms => 'Sdílet přes SMS';

  @override
  String get selectContactsToShareSummary => 'Vyberte kontakty pro sdílení shrnutí konverzace';

  @override
  String get searchContactsHint => 'Hledat kontakty';

  @override
  String contactsSelectedCount(int count) {
    return '$count vybráno';
  }

  @override
  String get clearAllSelection => 'Vymazat vše';

  @override
  String get selectContactsToShare => 'Vyberte kontakty ke sdílení';

  @override
  String shareWithContactCount(int count) {
    return 'Sdílet s $count kontaktem';
  }

  @override
  String shareWithContactsCount(int count) {
    return 'Sdílet s $count kontakty';
  }

  @override
  String get contactsPermissionRequired => 'Vyžadováno oprávnění ke kontaktům';

  @override
  String get contactsPermissionRequiredForSms => 'Pro sdílení přes SMS je vyžadováno oprávnění ke kontaktům';

  @override
  String get grantContactsPermissionForSms => 'Pro sdílení přes SMS prosím udělte oprávnění ke kontaktům';

  @override
  String get noContactsWithPhoneNumbers => 'Nebyly nalezeny kontakty s telefonními čísly';

  @override
  String get noContactsMatchSearch => 'Žádné kontakty neodpovídají vašemu hledání';

  @override
  String get failedToLoadContacts => 'Nepodařilo se načíst kontakty';

  @override
  String get failedToPrepareConversationForSharing =>
      'Nepodařilo se připravit konverzaci ke sdílení. Zkuste to prosím znovu.';

  @override
  String get couldNotOpenSmsApp => 'Nepodařilo se otevřít aplikaci SMS. Zkuste to prosím znovu.';

  @override
  String heresWhatWeDiscussed(String link) {
    return 'Tady je to, o čem jsme mluvili: $link';
  }

  @override
  String itemCopiedToClipboard(String item) {
    return '$item zkopírováno do schránky';
  }

  @override
  String connectingToDeviceName(String deviceName) {
    return 'Připojování k $deviceName';
  }

  @override
  String connectToDeviceName(String deviceName) {
    return 'Připojit k $deviceName';
  }

  @override
  String get recordingDetails => 'Podrobnosti nahrávky';

  @override
  String get storageLocationSdCard => 'SD karta';

  @override
  String get storageLocationLimitlessPendant => 'Limitless Pendant';

  @override
  String get storageLocationPhone => 'Telefon';

  @override
  String get storageLocationPhoneMemory => 'Telefon (paměť)';

  @override
  String storedOnDevice(String deviceName) {
    return 'Uloženo na $deviceName';
  }

  @override
  String get transferring => 'Přenášení…';

  @override
  String get transferRequired => 'Vyžadován přenos';

  @override
  String get downloadingAudioFromSdCard => 'Stahování zvuku z SD karty vašeho zařízení';

  @override
  String get transferRequiredDescription =>
      'Tato nahrávka je uložena na SD kartě vašeho zařízení. Přeneste ji do telefonu pro přehrání.';

  @override
  String get cancelTransfer => 'Zrušit přenos';

  @override
  String get transferToPhone => 'Přenést do telefonu';

  @override
  String get privateAndSecureOnDevice => 'Uloženo v tomto telefonu';

  @override
  String get recordingInfo => 'Informace o nahrávce';

  @override
  String get transferInProgress => 'Probíhá přenos…';

  @override
  String get shareRecording => 'Sdílet nahrávku';

  @override
  String get deleteRecordingConfirmation => 'Tuto akci nelze vrátit zpět.';

  @override
  String get recordingIdLabel => 'ID nahrávky';

  @override
  String get dateTimeLabel => 'Datum a čas';

  @override
  String get durationLabel => 'Délka';

  @override
  String get audioFormatLabel => 'Formát zvuku';

  @override
  String get storageLocationLabel => 'Umístění úložiště';

  @override
  String get estimatedSizeLabel => 'Odhadovaná velikost';

  @override
  String get deviceModelLabel => 'Model zařízení';

  @override
  String get deviceIdLabel => 'ID zařízení';

  @override
  String get statusLabel => 'Stav';

  @override
  String get statusProcessed => 'Zpracováno';

  @override
  String get statusUnprocessed => 'Nezpracováno';

  @override
  String get transferCompleteMessage => 'Přenos dokončen! Nyní můžete tuto nahrávku přehrát.';

  @override
  String transferFailedMessage(String error) {
    return 'Přenos selhal: $error';
  }

  @override
  String get transferCancelled => 'Přenos zrušen';

  @override
  String get bluetoothSyncEnabled => 'Synchronizace Bluetooth povolena';

  @override
  String get bluetooth => 'Bluetooth';

  @override
  String get bleSpeed => '~30 KB/s přes BLE';

  @override
  String get bluetoothMethodDescription =>
      'Používá standardní Bluetooth Low Energy připojení. Pomalejší, ale neovlivňuje WiFi připojení.';

  @override
  String get selected => 'Vybráno';

  @override
  String get selectOption => 'Vybrat';

  @override
  String get lowBatteryAlertTitle => 'Upozornění na vybitou baterii';

  @override
  String lowBatteryAlertBody(int level) {
    return 'Vaše baterie je na $level%. Je čas ji dobít! 🔋';
  }

  @override
  String get batteryFullyChargedTitle => 'Omi je plně nabitý';

  @override
  String get batteryFullyChargedBody => 'Vaše zařízení Omi je plně nabité. Můžete jej odpojit!';

  @override
  String get deviceDisconnectedNotificationTitle => 'Vaše zařízení Omi bylo odpojeno';

  @override
  String get deviceDisconnectedNotificationBody =>
      'Prosím, znovu se připojte, abyste mohli pokračovat v používání Omi.';

  @override
  String get firmwareUpdateAvailable => 'K dispozici je aktualizace firmwaru';

  @override
  String firmwareUpdateAvailableDescription(String version) {
    return 'Pro vaše zařízení Omi je k dispozici nová aktualizace firmwaru ($version). Chcete aktualizovat nyní?';
  }

  @override
  String get later => 'Později';

  @override
  String get appDeletedSuccessfully => 'Aplikace byla úspěšně smazána';

  @override
  String get appDeleteFailed => 'Nepodařilo se smazat aplikaci. Zkuste to prosím později.';

  @override
  String get appVisibilityChangedSuccessfully =>
      'Viditelnost aplikace byla úspěšně změněna. Může to trvat několik minut.';

  @override
  String get errorActivatingAppIntegration =>
      'Chyba při aktivaci aplikace. Pokud jde o integrační aplikaci, ujistěte se, že je nastavení dokončeno.';

  @override
  String get errorUpdatingAppStatus => 'Při aktualizaci stavu aplikace došlo k chybě.';

  @override
  String get calculatingETA => 'Vypočítávám…';

  @override
  String aboutMinutesRemaining(int minutes) {
    return 'Zbývá přibližně $minutes minut';
  }

  @override
  String get aboutAMinuteRemaining => 'Zbývá přibližně minuta';

  @override
  String get almostDone => 'Téměř hotovo…';

  @override
  String get omiSays => 'Omi říká';

  @override
  String get analyzingYourData => 'Analyzuji vaše data…';

  @override
  String migratingToProtection(String level) {
    return 'Přecházení na ochranu $level…';
  }

  @override
  String get noDataToMigrateFinalizing => 'Žádná data k přenosu. Dokončování…';

  @override
  String migratingItemsProgress(String itemType, int percentage) {
    return 'Přenášení $itemType… $percentage %';
  }

  @override
  String get allObjectsMigratedFinalizing => 'Všechny objekty přeneseny. Dokončování…';

  @override
  String get migrationErrorOccurred => 'Během přenosu došlo k chybě. Zkuste to prosím znovu.';

  @override
  String get migrationComplete => 'Přenos dokončen!';

  @override
  String dataProtectedWithSettings(String level) {
    return 'Vaše data jsou nyní chráněna novým nastavením $level.';
  }

  @override
  String get chatsLowercase => 'chaty';

  @override
  String get dataLowercase => 'data';

  @override
  String get fallNotificationTitle => 'Au';

  @override
  String get fallNotificationBody => 'Upadli jste?';

  @override
  String get importantConversationTitle => 'Důležitá konverzace';

  @override
  String get importantConversationBody => 'Právě jste měli důležitý rozhovor. Klepnutím sdílejte shrnutí s ostatními.';

  @override
  String get templateName => 'Název šablony';

  @override
  String get templateNameHint => 'např. Extraktor úkolů ze schůzky';

  @override
  String get nameMustBeAtLeast3Characters => 'Název musí mít alespoň 3 znaky';

  @override
  String get conversationPromptHint =>
      'např. Extrahujte úkoly, přijatá rozhodnutí a klíčové poznatky z poskytnuté konverzace.';

  @override
  String get pleaseEnterAppPrompt => 'Zadejte prosím výzvu pro vaši aplikaci';

  @override
  String get promptMustBeAtLeast10Characters => 'Výzva musí mít alespoň 10 znaků';

  @override
  String get anyoneCanDiscoverTemplate => 'Kdokoli může objevit vaši šablonu';

  @override
  String get onlyYouCanUseTemplate => 'Pouze vy můžete používat tuto šablonu';

  @override
  String get generatingDescription => 'Generování popisu…';

  @override
  String get creatingAppIcon => 'Vytváření ikony aplikace…';

  @override
  String get installingApp => 'Instalace aplikace…';

  @override
  String get appCreatedAndInstalled => 'Aplikace vytvořena a nainstalována!';

  @override
  String get appCreatedSuccessfully => 'Aplikace úspěšně vytvořena!';

  @override
  String get failedToCreateApp => 'Nepodařilo se vytvořit aplikaci. Zkuste to prosím znovu.';

  @override
  String get addAppSelectCoreCapability => 'Vyberte další základní schopnost pro vaši aplikaci';

  @override
  String get addAppSelectPaymentPlan => 'Vyberte platební plán a zadejte cenu aplikace';

  @override
  String get addAppSelectCapability => 'Vyberte alespoň jednu schopnost pro vaši aplikaci';

  @override
  String get addAppSelectLogo => 'Vyberte logo pro vaši aplikaci';

  @override
  String get addAppEnterChatPrompt => 'Zadejte chatovou výzvu pro vaši aplikaci';

  @override
  String get addAppEnterConversationPrompt => 'Zadejte konverzační výzvu pro vaši aplikaci';

  @override
  String get addAppSelectTriggerEvent => 'Vyberte spouštěcí událost pro vaši aplikaci';

  @override
  String get addAppEnterWebhookUrl => 'Zadejte webhook URL pro vaši aplikaci';

  @override
  String get addAppSelectCategory => 'Vyberte kategorii pro vaši aplikaci';

  @override
  String get addAppFillRequiredFields => 'Vyplňte správně všechna povinná pole';

  @override
  String get addAppUpdatedSuccess => 'Aplikace úspěšně aktualizována 🚀';

  @override
  String get addAppUpdateFailed => 'Aktualizace se nezdařila. Zkuste to později';

  @override
  String get addAppSubmittedSuccess => 'Aplikace úspěšně odeslána 🚀';

  @override
  String addAppErrorOpeningFilePicker(String message) {
    return 'Chyba při otevírání výběru souborů: $message';
  }

  @override
  String addAppErrorSelectingImage(String error) {
    return 'Chyba při výběru obrázku: $error';
  }

  @override
  String get addAppPhotosPermissionDenied => 'Přístup k fotkám zamítnut. Povolte přístup k fotkám';

  @override
  String get addAppErrorSelectingImageRetry => 'Chyba při výběru obrázku. Zkuste to znovu.';

  @override
  String addAppErrorSelectingThumbnail(String error) {
    return 'Chyba při výběru náhledu: $error';
  }

  @override
  String get addAppErrorSelectingThumbnailRetry => 'Chyba při výběru náhledu. Zkuste to znovu.';

  @override
  String get addAppCapabilityConflictWithPersona => 'Jiné schopnosti nelze vybrat s Personou';

  @override
  String get addAppPersonaConflictWithCapabilities => 'Personu nelze vybrat s jinými schopnostmi';

  @override
  String get paymentFailedToFetchCountries => 'Nepodařilo se načíst podporované země. Zkuste to později.';

  @override
  String get paymentFailedToSetDefault => 'Nepodařilo se nastavit výchozí platební metodu. Zkuste to později.';

  @override
  String get paymentFailedToSavePaypal => 'Nepodařilo se uložit PayPal údaje. Zkuste to později.';

  @override
  String get paypalEmailHint => 'nik@example.com';

  @override
  String get paypalMeLinkHint => 'paypal.me/nik';

  @override
  String get paymentMethodStripe => 'Stripe';

  @override
  String get paymentMethodPayPal => 'PayPal';

  @override
  String get paymentStatusActive => 'Aktivní';

  @override
  String get paymentStatusConnected => 'Připojeno';

  @override
  String get paymentStatusNotConnected => 'Nepřipojeno';

  @override
  String get paymentAppCost => 'Cena aplikace';

  @override
  String get paymentEnterValidAmount => 'Zadejte platnou částku';

  @override
  String get paymentEnterAmountGreaterThanZero => 'Zadejte částku větší než 0';

  @override
  String get paymentPlan => 'Platební plán';

  @override
  String get paymentNoneSelected => 'Nic nevybráno';

  @override
  String get aiGenPleaseEnterDescription => 'Zadejte prosím popis vaší aplikace';

  @override
  String get aiGenCreatingAppIcon => 'Vytvářím ikonu aplikace…';

  @override
  String aiGenErrorOccurredWithDetails(String message) {
    return 'Došlo k chybě: $message';
  }

  @override
  String get aiGenAppCreatedSuccessfully => 'Aplikace byla úspěšně vytvořena!';

  @override
  String get aiGenFailedToCreateApp => 'Nepodařilo se vytvořit aplikaci';

  @override
  String get aiGenErrorWhileCreatingApp => 'Při vytváření aplikace došlo k chybě';

  @override
  String get aiGenFailedToGenerateApp => 'Nepodařilo se vygenerovat aplikaci. Zkuste to prosím znovu.';

  @override
  String get aiGenFailedToRegenerateIcon => 'Nepodařilo se znovu vygenerovat ikonu';

  @override
  String get aiGenPleaseGenerateAppFirst => 'Nejprve prosím vygenerujte aplikaci';

  @override
  String get nextButton => 'Další';

  @override
  String get connectOmiDevice => 'Připojit zařízení Omi';

  @override
  String planSwitchingDescriptionWithTitle(String title) {
    return 'Měníte svůj plán Unlimited na $title.';
  }

  @override
  String get planUpgradeScheduledMessage =>
      'Upgrade naplánován! Váš měsíční plán pokračuje do konce fakturačního období.';

  @override
  String get couldNotSchedulePlanChange => 'Nepodařilo se naplánovat změnu plánu. Zkuste to prosím znovu.';

  @override
  String get subscriptionReactivatedDefault =>
      'Vaše předplatné bylo obnoveno! Nyní nebude účtován žádný poplatek - fakturováno bude na konci fakturačního období.';

  @override
  String get subscriptionSuccessfulCharged => 'Předplatné úspěšné! Byli jste účtováni za nové fakturační období.';

  @override
  String get couldNotProcessSubscription => 'Nepodařilo se zpracovat předplatné. Zkuste to prosím znovu.';

  @override
  String get couldNotLaunchUpgradePage => 'Nepodařilo se otevřít stránku upgradu. Zkuste to prosím znovu.';

  @override
  String get transcriptionJsonPlaceholder => 'Vložte sem svou JSON konfiguraci…';

  @override
  String get transcriptionSourceOmi => 'Omi';

  @override
  String get pricePlaceholder => '0,00';

  @override
  String importErrorOpeningFilePicker(String message) {
    return 'Chyba při otevírání výběru souborů: $message';
  }

  @override
  String importErrorGeneric(String error) {
    return 'Chyba: $error';
  }

  @override
  String get mergeConversationsSuccessTitle => 'Konverzace úspěšně sloučeny';

  @override
  String mergeConversationsSuccessBody(int count) {
    return '$count konverzací bylo úspěšně sloučeno';
  }

  @override
  String get actionItemReminderTitle => 'Připomínka Omi';

  @override
  String deviceDisconnectedTitle(String deviceName) {
    return '$deviceName odpojeno';
  }

  @override
  String deviceDisconnectedBody(String deviceName) {
    return 'Prosím, znovu se připojte, abyste mohli pokračovat v používání vašeho $deviceName.';
  }

  @override
  String get onboardingSignIn => 'Přihlásit se';

  @override
  String get onboardingYourName => 'Vaše jméno';

  @override
  String get onboardingLanguage => 'Jazyk';

  @override
  String get onboardingPermissions => 'Oprávnění';

  @override
  String get onboardingComplete => 'Hotovo';

  @override
  String get onboardingWelcomeToOmi => 'Vítejte v Omi';

  @override
  String get onboardingTellUsAboutYourself => 'Řekněte nám o sobě';

  @override
  String get onboardingYoureAllSet => 'Vše je připraveno';

  @override
  String get searchTranscriptOrSummary => 'Hledat v přepisu nebo shrnutí';

  @override
  String get appNotAvailable => 'Jejda! Zdá se, že aplikace, kterou hledáte, není k dispozici.';

  @override
  String get failedToConnectTodoist => 'Připojení k Todoist se nezdařilo';

  @override
  String get failedToConnectAsana => 'Připojení k Asana se nezdařilo';

  @override
  String get failedToConnectGoogleTasks => 'Připojení k Google Tasks se nezdařilo';

  @override
  String get failedToConnectClickUp => 'Připojení k ClickUp se nezdařilo';

  @override
  String failedToConnectServiceWithError(String serviceName, String error) {
    return 'Připojení k $serviceName se nezdařilo: $error';
  }

  @override
  String get successfullyConnectedTodoist => 'Úspěšně připojeno k Todoist!';

  @override
  String get failedToConnectTodoistRetry => 'Připojení k Todoist se nezdařilo. Zkuste to prosím znovu.';

  @override
  String get successfullyConnectedAsana => 'Úspěšně připojeno k Asana!';

  @override
  String get failedToConnectAsanaRetry => 'Připojení k Asana se nezdařilo. Zkuste to prosím znovu.';

  @override
  String get successfullyConnectedGoogleTasks => 'Úspěšně připojeno k Google Tasks!';

  @override
  String get failedToConnectGoogleTasksRetry => 'Připojení k Google Tasks se nezdařilo. Zkuste to prosím znovu.';

  @override
  String get successfullyConnectedClickUp => 'Úspěšně připojeno k ClickUp!';

  @override
  String get failedToConnectClickUpRetry => 'Připojení k ClickUp se nezdařilo. Zkuste to prosím znovu.';

  @override
  String get successfullyConnectedNotion => 'Úspěšně připojeno k Notion!';

  @override
  String get failedToRefreshNotionStatus => 'Aktualizace stavu připojení Notion se nezdařila.';

  @override
  String get successfullyConnectedGoogle => 'Úspěšně připojeno k Google!';

  @override
  String get failedToRefreshGoogleStatus => 'Aktualizace stavu připojení Google se nezdařila.';

  @override
  String get successfullyConnectedWhoop => 'Úspěšně připojeno k Whoop!';

  @override
  String get failedToRefreshWhoopStatus => 'Aktualizace stavu připojení Whoop se nezdařila.';

  @override
  String get successfullyConnectedGitHub => 'Úspěšně připojeno k GitHub!';

  @override
  String get failedToRefreshGitHubStatus => 'Aktualizace stavu připojení GitHub se nezdařila.';

  @override
  String get authFailedToSignInWithGoogle => 'Přihlášení přes Google se nezdařilo, zkuste to prosím znovu.';

  @override
  String get authenticationFailed => 'Ověření se nezdařilo. Zkuste to prosím znovu.';

  @override
  String get authFailedToSignInWithApple => 'Přihlášení přes Apple se nezdařilo, zkuste to prosím znovu.';

  @override
  String get authAppleSignInFailedUseGoogle =>
      'Přihlášení přes Apple se nezdařilo. Zkuste to znovu nebo pokračujte přes Google.';

  @override
  String get authFailedToRetrieveToken => 'Nepodařilo se získat Firebase token, zkuste to prosím znovu.';

  @override
  String get authUnexpectedErrorFirebase =>
      'Neočekávaná chyba při přihlašování, chyba Firebase, zkuste to prosím znovu.';

  @override
  String get authUnexpectedError => 'Neočekávaná chyba při přihlašování, zkuste to prosím znovu';

  @override
  String get accountSignInMethods => 'Způsoby přihlášení';

  @override
  String get accountAddSignInMethod => 'Přidat způsob přihlášení';

  @override
  String get accountAddSignInMethodDetails =>
      'Přidejte způsob přihlášení k tomuto účtu Omi. Tarif, nahrávky a integrace zůstanou u tohoto účtu.';

  @override
  String get accountSignInConflictTitle => 'Tento způsob přihlášení je spojen s jiným účtem';

  @override
  String get accountSignInConflictDetails =>
      'Stále jste přihlášeni k tomuto účtu. Každý účet Omi si zachovává svůj tarif, nahrávky a integrace.';

  @override
  String get accountSignInMethodAdded => 'Způsob přihlášení byl přidán';

  @override
  String get authFailedToLinkGoogle => 'Propojení s Google se nezdařilo, zkuste to prosím znovu.';

  @override
  String get authFailedToLinkApple => 'Propojení s Apple se nezdařilo, zkuste to prosím znovu.';

  @override
  String get onboardingBluetoothRequired => 'K připojení k zařízení je vyžadováno oprávnění Bluetooth.';

  @override
  String get onboardingBluetoothDeniedSystemPrefs =>
      'Oprávnění Bluetooth bylo zamítnuto. Udělte prosím oprávnění v Předvolbách systému.';

  @override
  String onboardingBluetoothStatusCheckPrefs(String status) {
    return 'Stav oprávnění Bluetooth: $status. Zkontrolujte prosím Předvolby systému.';
  }

  @override
  String onboardingFailedCheckBluetooth(String error) {
    return 'Nepodařilo se zkontrolovat oprávnění Bluetooth: $error';
  }

  @override
  String get onboardingNotificationDeniedSystemPrefs =>
      'Oprávnění pro oznámení bylo zamítnuto. Udělte prosím oprávnění v Předvolbách systému.';

  @override
  String get onboardingNotificationDeniedNotifications =>
      'Oprávnění pro oznámení bylo zamítnuto. Udělte prosím oprávnění v Předvolbách systému > Oznámení.';

  @override
  String onboardingNotificationStatusCheckPrefs(String status) {
    return 'Stav oprávnění pro oznámení: $status. Zkontrolujte prosím Předvolby systému.';
  }

  @override
  String onboardingFailedCheckNotification(String error) {
    return 'Nepodařilo se zkontrolovat oprávnění pro oznámení: $error';
  }

  @override
  String get onboardingLocationGrantInSettings =>
      'Udělte prosím oprávnění k poloze v Nastavení > Soukromí a zabezpečení > Polohové služby';

  @override
  String get onboardingMicrophoneRequired => 'K nahrávání je vyžadováno oprávnění mikrofonu.';

  @override
  String get onboardingMicrophoneDenied =>
      'Oprávnění mikrofonu bylo zamítnuto. Udělte prosím oprávnění v Předvolbách systému > Soukromí a zabezpečení > Mikrofon.';

  @override
  String onboardingMicrophoneStatusCheckPrefs(String status) {
    return 'Stav oprávnění mikrofonu: $status. Zkontrolujte prosím Předvolby systému.';
  }

  @override
  String onboardingFailedCheckMicrophone(String error) {
    return 'Nepodařilo se zkontrolovat oprávnění mikrofonu: $error';
  }

  @override
  String get onboardingScreenCaptureRequired =>
      'K nahrávání systémového zvuku je vyžadováno oprávnění pro snímání obrazovky.';

  @override
  String get onboardingScreenCaptureDenied =>
      'Oprávnění pro snímání obrazovky bylo zamítnuto. Udělte prosím oprávnění v Předvolbách systému > Soukromí a zabezpečení > Nahrávání obrazovky.';

  @override
  String onboardingScreenCaptureStatusCheckPrefs(String status) {
    return 'Stav oprávnění pro snímání obrazovky: $status. Zkontrolujte prosím Předvolby systému.';
  }

  @override
  String onboardingFailedCheckScreenCapture(String error) {
    return 'Nepodařilo se zkontrolovat oprávnění pro snímání obrazovky: $error';
  }

  @override
  String get onboardingAccessibilityRequired => 'K detekci schůzek v prohlížeči je vyžadováno oprávnění přístupnosti.';

  @override
  String onboardingAccessibilityStatusCheckPrefs(String status) {
    return 'Stav oprávnění přístupnosti: $status. Zkontrolujte prosím Předvolby systému.';
  }

  @override
  String onboardingFailedCheckAccessibility(String error) {
    return 'Nepodařilo se zkontrolovat oprávnění přístupnosti: $error';
  }

  @override
  String get msgCameraNotAvailable => 'Snímání fotoaparátem není na této platformě k dispozici';

  @override
  String get msgCameraPermissionDenied =>
      'Oprávnění k fotoaparátu bylo zamítnuto. Povolte prosím přístup k fotoaparátu';

  @override
  String msgCameraAccessError(String error) {
    return 'Chyba při přístupu k fotoaparátu: $error';
  }

  @override
  String get msgPhotoError => 'Chyba při pořizování fotografie. Zkuste to prosím znovu.';

  @override
  String get msgMaxImagesLimit => 'Můžete vybrat maximálně 4 obrázky';

  @override
  String msgFilePickerError(String error) {
    return 'Chyba při otevírání výběru souborů: $error';
  }

  @override
  String msgSelectImagesError(String error) {
    return 'Chyba při výběru obrázků: $error';
  }

  @override
  String get msgPhotosPermissionDenied =>
      'Oprávnění k fotografiím bylo zamítnuto. Povolte prosím přístup k fotografiím pro výběr obrázků';

  @override
  String get msgSelectImagesGenericError => 'Chyba při výběru obrázků. Zkuste to prosím znovu.';

  @override
  String get msgMaxFilesLimit => 'Můžete vybrat maximálně 4 soubory';

  @override
  String msgSelectFilesError(String error) {
    return 'Chyba při výběru souborů: $error';
  }

  @override
  String get msgSelectFilesGenericError => 'Chyba při výběru souborů. Zkuste to prosím znovu.';

  @override
  String get msgUploadFileFailed => 'Nahrávání souboru se nezdařilo, zkuste to prosím později';

  @override
  String get msgReadingMemories => 'Čtení vašich vzpomínek…';

  @override
  String get msgLearningMemories => 'Učení se z vašich vzpomínek…';

  @override
  String get msgUploadAttachedFileFailed => 'Nahrání přiloženého souboru se nezdařilo.';

  @override
  String captureRecordingError(String error) {
    return 'Při nahrávání došlo k chybě: $error';
  }

  @override
  String captureRecordingStoppedDisplayIssue(String reason) {
    return 'Nahrávání zastaveno: $reason. Možná budete muset znovu připojit externí displeje nebo restartovat nahrávání.';
  }

  @override
  String get captureMicrophonePermissionRequired => 'Vyžadováno oprávnění k mikrofonu';

  @override
  String get captureMicrophonePermissionInSystemPreferences => 'Udělte oprávnění k mikrofonu v Předvolbách systému';

  @override
  String get captureScreenRecordingPermissionRequired => 'Vyžadováno oprávnění k nahrávání obrazovky';

  @override
  String get captureDisplayDetectionFailed => 'Detekce displeje selhala. Nahrávání zastaveno.';

  @override
  String get devModeInvalidAudioBytesWebhookUrl => 'Neplatná URL adresa webhooku pro audio bajty';

  @override
  String get devModeInvalidRealtimeTranscriptWebhookUrl => 'Neplatná URL adresa webhooku pro přepis v reálném čase';

  @override
  String get devModeInvalidConversationCreatedWebhookUrl => 'Neplatná URL adresa webhooku pro vytvořenou konverzaci';

  @override
  String get devModeInvalidDaySummaryWebhookUrl => 'Neplatná URL adresa webhooku pro denní shrnutí';

  @override
  String get devModeSettingsSaved => 'Nastavení uloženo!';

  @override
  String get voiceFailedToTranscribe => 'Nepodařilo se přepsat zvuk';

  @override
  String get pdfTranscriptExport => 'Export přepisu';

  @override
  String get pdfConversationExport => 'Export konverzace';

  @override
  String pdfTitleLabel(String title) {
    return 'Název: $title';
  }

  @override
  String get conversationNewIndicator => 'Nové';

  @override
  String conversationPhotosCount(int count) {
    return '$count fotek';
  }

  @override
  String get mergingStatus => 'Slučování…';

  @override
  String timeSecsSingular(int count) {
    return '$count sek';
  }

  @override
  String timeSecsPlural(int count) {
    return '$count sek';
  }

  @override
  String timeMinSingular(int count) {
    return '$count min';
  }

  @override
  String timeMinsPlural(int count) {
    return '$count min';
  }

  @override
  String timeMinsAndSecs(int mins, int secs) {
    return '$mins min $secs sek';
  }

  @override
  String timeHourSingular(int count) {
    return '$count hodina';
  }

  @override
  String timeHoursPlural(int count) {
    return '$count hodin';
  }

  @override
  String timeHoursAndMins(int hours, int mins) {
    return '$hours hodin $mins min';
  }

  @override
  String timeDaySingular(int count) {
    return '$count den';
  }

  @override
  String timeDaysPlural(int count) {
    return '$count dní';
  }

  @override
  String timeDaysAndHours(int days, int hours) {
    return '$days dní $hours hodin';
  }

  @override
  String timeCompactSecs(int count) {
    return '${count}s';
  }

  @override
  String timeCompactMins(int count) {
    return '${count}m';
  }

  @override
  String timeCompactMinsAndSecs(int mins, int secs) {
    return '${mins}m ${secs}s';
  }

  @override
  String timeCompactHours(int count) {
    return '${count}h';
  }

  @override
  String timeCompactHoursAndMins(int hours, int mins) {
    return '${hours}h ${mins}m';
  }

  @override
  String get moveToFolder => 'Přesunout do složky';

  @override
  String get noFoldersAvailable => 'Žádné složky nejsou k dispozici';

  @override
  String get newFolder => 'Nová složka';

  @override
  String get color => 'Barva';

  @override
  String get waitingForDevice => 'Čekání na zařízení…';

  @override
  String get saySomething => 'Řekněte něco…';

  @override
  String get initialisingSystemAudio => 'Inicializace systémového zvuku';

  @override
  String get stopRecording => 'Zastavit nahrávání';

  @override
  String get continueRecording => 'Pokračovat v nahrávání';

  @override
  String get initialisingRecorder => 'Inicializace záznamníku';

  @override
  String get pauseRecording => 'Pozastavit nahrávání';

  @override
  String get resumeRecording => 'Obnovit nahrávání';

  @override
  String get noDailyRecapsYet => 'Zatím žádné denní přehledy';

  @override
  String get dailyRecapsDescription => 'Vaše denní přehledy se zde zobrazí po vygenerování';

  @override
  String largeTimeGapDetected(String gap) {
    return 'Zjištěna velká časová mezera ($gap)';
  }

  @override
  String largeTimeGapsDetected(String gaps) {
    return 'Zjištěny velké časové mezery ($gaps)';
  }

  @override
  String get appleHealthNotAvailable => 'Apple Health není na tomto zařízení k dispozici';

  @override
  String get downloadAudio => 'Stáhnout zvuk';

  @override
  String get audioDownloadSuccess => 'Zvuk byl úspěšně stažen';

  @override
  String get audioDownloadFailed => 'Stažení zvuku se nezdařilo';

  @override
  String get downloadingAudio => 'Stahování zvuku…';

  @override
  String get shareAudio => 'Sdílet zvuk';

  @override
  String get preparingAudio => 'Příprava zvuku';

  @override
  String get gettingAudioFiles => 'Získávání zvukových souborů…';

  @override
  String get downloadingAudioProgress => 'Stahování zvuku';

  @override
  String get processingAudio => 'Zpracování zvuku';

  @override
  String get combiningAudioFiles => 'Kombinování zvukových souborů…';

  @override
  String get audioReady => 'Zvuk je připraven';

  @override
  String get openingShareSheet => 'Otevírání listu sdílení…';

  @override
  String get audioShareFailed => 'Sdílení se nezdařilo';

  @override
  String get dailyRecaps => 'Denní Souhrny';

  @override
  String get removeFilter => 'Odstranit Filtr';

  @override
  String get categoryConversationAnalysis => 'Analýza konverzací';

  @override
  String get categoryHealth => 'Zdraví';

  @override
  String get categoryEducation => 'Vzdělávání';

  @override
  String get categoryCommunication => 'Komunikace';

  @override
  String get categoryEmotionalSupport => 'Emoční podpora';

  @override
  String get categoryProductivity => 'Produktivita';

  @override
  String get categoryEntertainment => 'Zábava';

  @override
  String get categoryFinancial => 'Finance';

  @override
  String get categoryTravel => 'Cestování';

  @override
  String get categorySafety => 'Bezpečnost';

  @override
  String get categoryShopping => 'Nakupování';

  @override
  String get categorySocial => 'Sociální';

  @override
  String get categoryNews => 'Zprávy';

  @override
  String get categoryUtilities => 'Nástroje';

  @override
  String get categoryOther => 'Ostatní';

  @override
  String get capabilityChat => 'Chat';

  @override
  String get capabilityConversations => 'Konverzace';

  @override
  String get capabilityExternalIntegration => 'Externí integrace';

  @override
  String get capabilityNotification => 'Oznámení';

  @override
  String get triggerAudioBytes => 'Audio bajty';

  @override
  String get triggerConversationCreation => 'Vytvoření konverzace';

  @override
  String get triggerTranscriptProcessed => 'Přepis zpracován';

  @override
  String get actionCreateConversations => 'Vytvořit konverzace';

  @override
  String get actionCreateMemories => 'Vytvořit vzpomínky';

  @override
  String get actionReadConversations => 'Číst konverzace';

  @override
  String get actionReadMemories => 'Číst vzpomínky';

  @override
  String get actionReadTasks => 'Číst úkoly';

  @override
  String get scopeUserName => 'Uživatelské jméno';

  @override
  String get scopeUserFacts => 'Fakta o uživateli';

  @override
  String get scopeUserConversations => 'Konverzace uživatele';

  @override
  String get scopeUserChat => 'Chat uživatele';

  @override
  String get capabilitySummary => 'Souhrn';

  @override
  String get capabilityFeatured => 'Doporučené';

  @override
  String get capabilityTasks => 'Úkoly';

  @override
  String get capabilityIntegrations => 'Integrace';

  @override
  String get categoryProductivityLifestyle => 'Produktivita a životní styl';

  @override
  String get categorySocialEntertainment => 'Sociální a zábava';

  @override
  String get categoryProductivityTools => 'Nástroje produktivity';

  @override
  String get categoryPersonalWellness => 'Osobní pohoda';

  @override
  String get rating => 'Hodnocení';

  @override
  String get categories => 'Kategorie';

  @override
  String get sortBy => 'Řadit';

  @override
  String get highestRating => 'Nejvyšší hodnocení';

  @override
  String get lowestRating => 'Nejnižší hodnocení';

  @override
  String get resetFilters => 'Resetovat filtry';

  @override
  String get applyFilters => 'Použít filtry';

  @override
  String get mostInstalls => 'Nejvíce instalací';

  @override
  String get couldNotOpenUrl => 'Nepodařilo se otevřít URL. Zkuste to prosím znovu.';

  @override
  String get newTask => 'Nový úkol';

  @override
  String get viewAll => 'Zobrazit vše';

  @override
  String get expand => 'Rozbalit';

  @override
  String get addTask => 'Přidat úkol';

  @override
  String get addMcpServer => 'Přidat MCP server';

  @override
  String get connectExternalAiTools => 'Připojit externí AI nástroje';

  @override
  String get mcpServerUrl => 'MCP Server URL';

  @override
  String mcpServerConnected(int count) {
    return 'Úspěšně připojeno $count nástrojů';
  }

  @override
  String get mcpSignInNeeded => 'Toto připojení vyžaduje nové přihlášení.';

  @override
  String get mcpConnectionFailed => 'Nepodařilo se připojit k MCP serveru';

  @override
  String get authorizingMcpServer => 'Autorizace…';

  @override
  String get whereDidYouHearAboutOmi => 'Jak jste nás našli?';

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
  String get friendWordOfMouth => 'Přítel';

  @override
  String get otherSource => 'Jiné';

  @override
  String get pleaseSpecify => 'Upřesněte prosím';

  @override
  String get event => 'Událost';

  @override
  String get coworker => 'Kolega';

  @override
  String get linkedIn => 'LinkedIn';

  @override
  String get appStore => 'App Store';

  @override
  String get googleSearch => 'Google Search';

  @override
  String get audioPlaybackUnavailable => 'Zvukový soubor není k dispozici pro přehrávání';

  @override
  String get audioPlaybackFailed => 'Nelze přehrát zvuk. Soubor může být poškozený nebo chybět.';

  @override
  String get connectionGuide => 'Průvodce připojením';

  @override
  String get iveDoneThis => 'Hotovo';

  @override
  String get pairNewDevice => 'Spárovat nové zařízení';

  @override
  String get dontSeeYourDevice => 'Nevidíte své zařízení?';

  @override
  String get reportAnIssue => 'Nahlásit problém';

  @override
  String get pairingTitleOmi => 'Zapněte Omi';

  @override
  String get pairingDescOmi =>
      'Stiskněte tlačítko, dokud Omi nezavibruje. Červené světlo znamená, že je zapnutý a připravený ke spárování.';

  @override
  String get pairingTitleOmiDevkit => 'Přepněte Omi DevKit do režimu párování';

  @override
  String get pairingDescOmiDevkit =>
      'Stiskněte tlačítko jednou pro zapnutí. LED bude blikat fialově v režimu párování.';

  @override
  String get pairingTitleOmiGlass => 'Zapněte Omi Glass';

  @override
  String get pairingDescOmiGlass => 'Stiskněte a podržte boční tlačítko po dobu 3 sekund pro zapnutí.';

  @override
  String get pairingTitlePlaudNote => 'Přepněte Plaud Note do režimu párování';

  @override
  String get pairingDescPlaudNote =>
      'Stiskněte a podržte boční tlačítko po dobu 2 sekund. Červená LED bude blikat, když je připraveno k párování.';

  @override
  String get pairingTitleBee => 'Přepněte Bee do režimu párování';

  @override
  String get pairingDescBee => 'Stiskněte tlačítko 5krát za sebou. Kontrolka začne blikat modře a zeleně.';

  @override
  String get pairingTitleLimitless => 'Přepněte Limitless do režimu párování';

  @override
  String get pairingDescLimitless =>
      'Když svítí jakýkoli indikátor, stiskněte jednou a poté stiskněte a podržte, dokud zařízení neukáže růžové světlo, poté uvolněte.';

  @override
  String get pairingTitleFriendPendant => 'Přepněte Friend Pendant do režimu párování';

  @override
  String get pairingDescFriendPendant =>
      'Stiskněte tlačítko na přívěsku pro zapnutí. Automaticky přejde do režimu párování.';

  @override
  String get pairingTitleFieldy => 'Přepněte Fieldy do režimu párování';

  @override
  String get pairingDescFieldy => 'Stiskněte a podržte zařízení, dokud se nerozsvítí kontrolka pro zapnutí.';

  @override
  String get pairingTitleAppleWatch => 'Připojte Apple Watch';

  @override
  String get pairingDescAppleWatch =>
      'Nainstalujte a otevřete aplikaci Omi na Apple Watch, poté klepněte na Připojit v aplikaci.';

  @override
  String get pairingTitleNeoOne => 'Přepněte Neo One do režimu párování';

  @override
  String get pairingDescNeoOne =>
      'Stiskněte a podržte tlačítko napájení, dokud LED nezabliká. Zařízení bude viditelné.';

  @override
  String get downloadingFromDevice => 'Stahování ze zařízení';

  @override
  String get reconnectingToInternet => 'Opětovné připojování k internetu…';

  @override
  String uploadingToCloud(int current, int total) {
    return 'Nahrávání $current z $total';
  }

  @override
  String get processingOnServer => 'Zpracování na serveru…';

  @override
  String processingOnServerProgress(int current, int total) {
    return 'Zpracování… $current/$total segmentů';
  }

  @override
  String get processedStatus => 'Zpracováno';

  @override
  String get corruptedStatus => 'Poškozeno';

  @override
  String nPending(int count) {
    return '$count čekajících';
  }

  @override
  String nProcessed(int count) {
    return '$count zpracovaných';
  }

  @override
  String get synced => 'Synchronizováno';

  @override
  String get noPendingRecordings => 'Žádné čekající nahrávky';

  @override
  String get noProcessedRecordings => 'Zatím žádné zpracované nahrávky';

  @override
  String get pending => 'Čekající';

  @override
  String whatsNewInVersion(String version) {
    return 'Co je nového ve $version';
  }

  @override
  String get addToYourTaskList => 'Přidat do seznamu úkolů?';

  @override
  String get failedToCreateShareLink => 'Nepodařilo se vytvořit odkaz ke sdílení';

  @override
  String get deleteGoal => 'Smazat cíl';

  @override
  String get deviceUpToDate => 'Vaše zařízení je aktuální';

  @override
  String get wifiConfiguration => 'Konfigurace WiFi';

  @override
  String get wifiConfigurationSubtitle => 'Zadejte přihlašovací údaje WiFi, aby zařízení mohlo stáhnout firmware.';

  @override
  String get networkNameSsid => 'Název sítě (SSID)';

  @override
  String get enterWifiNetworkName => 'Zadejte název WiFi sítě';

  @override
  String get enterWifiPassword => 'Zadejte heslo WiFi';

  @override
  String get appIconLabel => 'App Icon';

  @override
  String get onboardingWhatIKnowAboutYouTitle => 'Toto o vás vím';

  @override
  String get onboardingWhatIKnowAboutYouDescription => 'Tato mapa se aktualizuje, jak se Omi učí z vašich konverzací.';

  @override
  String get apiEnvironment => 'Prostředí API';

  @override
  String get production => 'Produkce';

  @override
  String get staging => 'Testovací prostředí';

  @override
  String get switchRequiresRestart => 'Přepnutí vyžaduje restart aplikace';

  @override
  String get switchApiConfirmTitle => 'Přepnout prostředí API';

  @override
  String switchApiConfirmBody(String environment) {
    return 'Přepnout na $environment? Budete muset zavřít a znovu otevřít aplikaci, aby se změny projevily.';
  }

  @override
  String get switchAndRestart => 'Přepnout';

  @override
  String get stagingDisclaimer =>
      'Testovací prostředí může být nestabilní, mít nekonzistentní výkon a data mohou být ztracena. Pouze pro testování.';

  @override
  String get apiEnvSavedRestartRequired => 'Uloženo. Zavřete a znovu otevřete aplikaci pro použití změn.';

  @override
  String get shared => 'Sdíleno';

  @override
  String get onlyYouCanSeeConversation => 'Tuto konverzaci můžete vidět pouze vy';

  @override
  String get anyoneWithLinkCanView => 'Kdokoli s odkazem může zobrazit';

  @override
  String get tasksCleanTodayTitle => 'Vyčistit dnešní úkoly?';

  @override
  String get tasksCleanTodayMessage => 'Tímto se odstraní pouze termíny';

  @override
  String get tasksOverdue => 'Po termínu';

  @override
  String get phoneCallsWithOmi => 'Hovory s Omi';

  @override
  String get phoneCallsSubtitle => 'Volejte s prepisem v realnem case';

  @override
  String get phoneSetupStep1Title => 'Overte sve telefonni cislo';

  @override
  String get phoneSetupStep1Subtitle => 'Zavolame vam pro potvrzeni';

  @override
  String get phoneSetupStep2Title => 'Zadejte overovaci kod';

  @override
  String get phoneSetupStep2Subtitle => 'Kratky kod, ktery zadate pri hovoru';

  @override
  String get phoneSetupStep3Title => 'Zacnete volat svym kontaktum';

  @override
  String get phoneSetupStep3Subtitle => 'S vestavenym zivym prepisem';

  @override
  String get phoneGetStarted => 'Zacit';

  @override
  String get callRecordingConsentDisclaimer => 'Nahravani hovoru muze vyzadovat souhlas ve vasi jurisdikci';

  @override
  String get enterYourNumber => 'Zadejte sve cislo';

  @override
  String get phoneNumberCallerIdHint => 'Po overeni se toto stane vasim ID volajiciho';

  @override
  String get phoneNumberHint => 'Telefonni cislo';

  @override
  String get failedToStartVerification => 'Nepodarilo se zahajit overeni';

  @override
  String get phoneContinue => 'Pokracovat';

  @override
  String get verifyYourNumber => 'Overte sve cislo';

  @override
  String get answerTheCallFrom => 'Prijmete hovor od';

  @override
  String get onTheCallEnterThisCode => 'Behem hovoru zadejte tento kod';

  @override
  String get followTheVoiceInstructions => 'Postupujte podle hlasovych pokunu';

  @override
  String get statusCalling => 'Volani…';

  @override
  String get statusCallInProgress => 'Hovor probiha';

  @override
  String get statusVerifiedLabel => 'Overeno';

  @override
  String get statusCallMissed => 'Zmeskany hovor';

  @override
  String get statusTimedOut => 'Cas vyprsel';

  @override
  String get phoneTryAgain => 'Zkusit znovu';

  @override
  String get phonePageTitle => 'Telefon';

  @override
  String get phoneContactsTab => 'Kontakty';

  @override
  String get phoneKeypadTab => 'Klavesnice';

  @override
  String get grantContactsAccess => 'Povolte pristup ke kontaktum';

  @override
  String get phoneAllow => 'Povolit';

  @override
  String get phoneSearchHint => 'Hledat';

  @override
  String get phoneNoContactsFound => 'Zadne kontakty nenalezeny';

  @override
  String get phoneEnterNumber => 'Zadejte cislo';

  @override
  String get failedToStartCall => 'Nepodarilo se zahajit hovor';

  @override
  String get callStateConnecting => 'Pripojovani…';

  @override
  String get callStateRinging => 'Zvoneni…';

  @override
  String get callStateEnded => 'Hovor ukoncen';

  @override
  String get callStateFailed => 'Hovor selhal';

  @override
  String get transcriptPlaceholder => 'Prepis se zobrazi zde…';

  @override
  String get phoneUnmute => 'Zrusit ztlumeni';

  @override
  String get phoneMute => 'Ztlumit';

  @override
  String get phoneSpeaker => 'Reproduktor';

  @override
  String get phoneEndCall => 'Ukoncit';

  @override
  String get phoneCallSettingsTitle => 'Nastaveni hovoru';

  @override
  String get showPhoneCallButtonTitle => 'Zobrazit tlačítko telefonního hovoru';

  @override
  String get showPhoneCallButtonDesc => 'Zobrazit tlačítko telefonního hovoru na domovské obrazovce';

  @override
  String get yourVerifiedNumbers => 'Vase overena cisla';

  @override
  String get verifiedNumbersDescription => 'Kdyz nekomu zavolate, uvidi toto cislo na svem telefonu';

  @override
  String get noVerifiedNumbers => 'Zadna overena cisla';

  @override
  String deletePhoneNumberConfirm(String phoneNumber) {
    return 'Smazat $phoneNumber?';
  }

  @override
  String get deletePhoneNumberWarning => 'Pro volani budete muset znovu overit';

  @override
  String get phoneDeleteButton => 'Smazat';

  @override
  String verifiedMinutesAgo(int minutes) {
    return 'Overeno pred ${minutes}m';
  }

  @override
  String verifiedHoursAgo(int hours) {
    return 'Overeno pred ${hours}h';
  }

  @override
  String verifiedDaysAgo(int days) {
    return 'Overeno pred ${days}d';
  }

  @override
  String verifiedOnDate(String date) {
    return 'Overeno $date';
  }

  @override
  String get verifiedFallback => 'Overeno';

  @override
  String get callAlreadyInProgress => 'Hovor jiz probiha';

  @override
  String get failedToGetCallToken => 'Nepodarilo se ziskat token. Nejprve overte sve cislo.';

  @override
  String get failedToInitializeCallService => 'Nepodarilo se inicializovat sluzbu hovoru';

  @override
  String get speakerLabelYou => 'Vy';

  @override
  String get speakerLabelUnknown => 'Neznamy';

  @override
  String get showDailyScoreOnHomepage => 'Zobrazit denní skóre na domovské stránce';

  @override
  String get showTasksOnHomepage => 'Zobrazit úkoly na domovské stránce';

  @override
  String get phoneCallsUnlimitedOnly => 'Telefonní hovory přes Omi';

  @override
  String get phoneCallsUpsellSubtitle =>
      'Volejte přes Omi a získejte přepis v reálném čase, automatické shrnutí a další.';

  @override
  String get phoneCallsUpsellFeature1 => 'Přepis každého hovoru v reálném čase';

  @override
  String get phoneCallsUpsellFeature2 => 'Automatické shrnutí hovorů a úkoly';

  @override
  String get phoneCallsUpsellFeature3 => 'Příjemci vidí vaše skutečné číslo, ne náhodné';

  @override
  String get phoneCallsUpgradeButton => 'Upgradovat na Neomezený';

  @override
  String get phoneCallsMaybeLater => 'Možná později';

  @override
  String get deleteSynced => 'Smazat synchronizované';

  @override
  String get deletePending => 'Smazat čekající';

  @override
  String get deleteAll => 'Smazat vše';

  @override
  String nFiles(int count) {
    return '$count nahrávek';
  }

  @override
  String get manageStorage => 'Správa úložiště';

  @override
  String get phoneKeypad => 'Klávesnice';

  @override
  String get phoneHideKeypad => 'Skrýt klávesnici';

  @override
  String get fairUsePolicy => 'Spravedlivé používání';

  @override
  String get fairUseLoadError => 'Nepodařilo se načíst stav spravedlivého používání. Zkuste to prosím znovu.';

  @override
  String get fairUseStatusNormal => 'Vaše používání je v normálních mezích.';

  @override
  String get fairUseStageNormal => 'Normální';

  @override
  String get fairUseStageWarning => 'Upozornění';

  @override
  String get fairUseStageThrottle => 'Omezeno';

  @override
  String get fairUseStageRestrict => 'Zakázáno';

  @override
  String get fairUseSpeechUsage => 'Využití řeči';

  @override
  String get fairUseToday => 'Dnes';

  @override
  String get fairUse3Day => '3denní období';

  @override
  String get fairUseWeekly => 'Týdenní období';

  @override
  String get fairUseAboutTitle => 'O spravedlivém používání';

  @override
  String get fairUseAboutBody =>
      'Omi je navrženo pro osobní konverzace, schůzky a živé interakce. Využití se měří podle času strávenému mluvením, ne podle času připojení. Pokud je vaše využití výrazně nad běžným osobním použitím, nejprve dostanete upozornění. Trvalé intenzivní používání může přepis zpomalit nebo omezit.';

  @override
  String fairUseCaseRefCopied(String caseRef) {
    return '$caseRef zkopírováno';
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
  String get transcriptionPaused => 'Nahrávání, připojování';

  @override
  String get transcriptionPausedReconnecting => 'Stále se nahrává — připojování k přepisu…';

  @override
  String fairUseBannerStatus(String status) {
    return 'Spravedlivé užívání: $status';
  }

  @override
  String get improveConnectionTitle => 'Zlepšit připojení';

  @override
  String get improveConnectionContent =>
      'Vylepšili jsme způsob, jakým Omi zůstává připojeno k vašemu zařízení. Pro aktivaci přejděte na stránku Informace o zařízení, klepněte na \"Odpojit zařízení\" a poté zařízení znovu spárujte.';

  @override
  String get improveConnectionAction => 'Rozumím';

  @override
  String clockSkewWarning(int minutes) {
    return 'Hodiny vašeho zařízení se liší o ~$minutes min. Zkontrolujte nastavení data a času.';
  }

  @override
  String get omisStorage => 'Úložiště Omi';

  @override
  String get phoneStorage => 'Úložiště telefonu';

  @override
  String get cloudStorage => 'Cloudové úložiště';

  @override
  String get howSyncingWorks => 'Jak synchronizace funguje';

  @override
  String get noSyncedRecordings => 'Zatím žádné synchronizované nahrávky';

  @override
  String get recordingsSyncAutomatically => 'Nahrávky se synchronizují automaticky — není nutná žádná akce.';

  @override
  String get filesDownloadedUploadedNextTime => 'Již stažené soubory budou nahrány příště.';

  @override
  String nConversationsCreated(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count konverzací vytvořeno',
      one: '1 konverzace vytvořena',
    );
    return '$_temp0';
  }

  @override
  String get tapToView => 'Klepněte pro zobrazení';

  @override
  String get syncFailed => 'Synchronizace selhala';

  @override
  String get keepSyncing => 'Pokračovat v synchronizaci';

  @override
  String get cancelSyncQuestion => 'Zrušit synchronizaci?';

  @override
  String get phoneStorageDesc =>
      'Když se Omi znovu připojí, nahrávky se automaticky přenesou do telefonu jako dočasné úložiště před nahráním.';

  @override
  String get cloudStorageDesc =>
      'Po nahrání jsou vaše nahrávky zpracovány a přepsány. Konverzace budou dostupné během minuty.';

  @override
  String get tipKeepPhoneNearby => 'Mějte telefon poblíž pro rychlejší synchronizaci';

  @override
  String get tipStableInternet => 'Stabilní internet urychluje nahrávání do cloudu';

  @override
  String get tipAutoSync => 'Nahrávky se synchronizují automaticky';

  @override
  String get storageSection => 'Úložiště';

  @override
  String get permissions => 'Oprávnění';

  @override
  String get permissionEnabled => 'Povoleno';

  @override
  String get permissionEnable => 'Povolit';

  @override
  String get permissionsPageDescription =>
      'Omi tato oprávnění používá k připojení k zařízení, nahrávání zvuku, práci na pozadí, odesílání připomínek a zaznamenávání míst, kde konverzace proběhly.';

  @override
  String get permissionsRequiredDescription =>
      'Omi potřebuje několik oprávnění, aby správně fungoval. Prosím, udělte je pro pokračování.';

  @override
  String get permissionsSetupTitle => 'Získejte nejlepší zážitek';

  @override
  String get permissionsChangeAnytime => 'Toto můžete kdykoli změnit v Nastavení > Oprávnění';

  @override
  String get location => 'Poloha';

  @override
  String get microphone => 'Mikrofon';

  @override
  String get whyAreYouCanceling => 'Proč rušíte?';

  @override
  String get cancelReasonSubtitle => 'Můžete nám říct, proč odcházíte?';

  @override
  String get cancelReasonTooExpensive => 'Příliš drahé';

  @override
  String get cancelReasonNotUsing => 'Nepoužívám to dostatečně';

  @override
  String get cancelReasonMissingFeatures => 'Chybějící funkce';

  @override
  String get cancelReasonAudioQuality => 'Kvalita zvuku/přepisu';

  @override
  String get cancelReasonBatteryDrain => 'Obavy z vybíjení baterie';

  @override
  String get cancelReasonFoundAlternative => 'Našel jsem alternativu';

  @override
  String get cancelReasonOther => 'Jiné';

  @override
  String get tellUsMore => 'Řekněte nám více (volitelné)';

  @override
  String get cancelReasonDetailHint => 'Oceníme jakoukoli zpětnou vazbu…';

  @override
  String get justAMoment => 'Moment, prosím';

  @override
  String get cancelConsequencesSubtitle => 'Důrazně doporučujeme prozkoumat vaše další možnosti místo zrušení.';

  @override
  String cancelBillingPeriodInfo(String date) {
    return 'Váš plán zůstane aktivní do $date. Poté budete přesunut na bezplatnou verzi s omezenými funkcemi.';
  }

  @override
  String cancelTrialNotice(String date) {
    return 'Vaše bezplatná zkušební verze běží do $date. Do té doby nic neplatíte.';
  }

  @override
  String get keepMyTrial => 'Ponechat zkušební verzi';

  @override
  String get ifYouCancel => 'Pokud zrušíte:';

  @override
  String get cancelConsequenceNoAccess => 'Přepis v cloudu je omezen na měsíční hodiny bezplatného tarifu.';

  @override
  String get cancelConsequenceBattery =>
      'Po vyčerpání bezplatných cloudových hodin můžete přepisovat na podporovaném telefonu.';

  @override
  String get cancelConsequenceSpeakers => 'Nerozpozná ostatní lidi podle hlasu.';

  @override
  String get confirmAndCancel => 'Potvrdit a zrušit';

  @override
  String get cancelConsequencePhoneCalls => 'Žádný přepis telefonních hovorů v reálném čase';

  @override
  String get feedbackTitleTooExpensive => 'Jaká cena by vám vyhovovala?';

  @override
  String get feedbackTitleMissingFeatures => 'Jaké funkce vám chybí?';

  @override
  String get feedbackTitleAudioQuality => 'Jaké problémy jste zaznamenal?';

  @override
  String get feedbackTitleBatteryDrain => 'Řekněte nám o problémech s baterií';

  @override
  String get feedbackTitleFoundAlternative => 'Na co přecházíte?';

  @override
  String get feedbackTitleNotUsing => 'Co by vás přimělo používat Omi více?';

  @override
  String get feedbackSubtitleTooExpensive => 'Vaše zpětná vazba nám pomáhá najít správnou rovnováhu.';

  @override
  String get feedbackSubtitleMissingFeatures => 'Stále stavíme — to nám pomáhá stanovit priority.';

  @override
  String get feedbackSubtitleAudioQuality => 'Rádi bychom pochopili, co se pokazilo.';

  @override
  String get feedbackSubtitleBatteryDrain => 'To pomáhá našemu hardwarovému týmu se zlepšit.';

  @override
  String get feedbackSubtitleFoundAlternative => 'Rádi bychom se dozvěděli, co vás zaujalo.';

  @override
  String get feedbackSubtitleNotUsing => 'Chceme, aby byl Omi pro vás užitečnější.';

  @override
  String get deviceDiagnostics => 'Diagnostika zařízení';

  @override
  String get signalStrength => 'Síla signálu';

  @override
  String get connectionUptime => 'Doba provozu';

  @override
  String get reconnections => 'Opětovná připojení';

  @override
  String get disconnectHistory => 'Historie odpojení';

  @override
  String get noDisconnectsRecorded => 'Žádná odpojení nebyla zaznamenána';

  @override
  String get diagnostics => 'Diagnostika';

  @override
  String get waitingForData => 'Čekání na data…';

  @override
  String get liveRssiOverTime => 'RSSI v reálném čase';

  @override
  String get noRssiDataYet => 'Zatím žádná data RSSI';

  @override
  String get collectingData => 'Sbírání dat…';

  @override
  String get cleanDisconnect => 'Čisté odpojení';

  @override
  String get connectionTimeout => 'Vypršel časový limit připojení';

  @override
  String get remoteDeviceTerminated => 'Vzdálené zařízení ukončilo spojení';

  @override
  String get pairedToAnotherPhone => 'Spárováno s jiným telefonem';

  @override
  String get linkKeyMismatch => 'Neshoda klíče propojení';

  @override
  String get connectionFailed => 'Připojení selhalo';

  @override
  String get appClosed => 'Aplikace zavřena';

  @override
  String get manualDisconnect => 'Ruční odpojení';

  @override
  String lastNEvents(int count) {
    return 'Posledních $count událostí';
  }

  @override
  String get signal => 'Signál';

  @override
  String get battery => 'Baterie';

  @override
  String get excellent => 'Vynikající';

  @override
  String get good => 'Dobré';

  @override
  String get fair => 'Uspokojivé';

  @override
  String get weak => 'Slabé';

  @override
  String gattError(String code) {
    return 'Chyba GATT ($code)';
  }

  @override
  String get batteryHistory => 'Baterie';

  @override
  String get noBatteryDataYet => 'Zatím žádná data o baterii';

  @override
  String get day => 'Den';

  @override
  String get week => 'Týden';

  @override
  String get rollbackToStableFirmware => 'Vrátit se na stabilní firmware';

  @override
  String get rollbackConfirmTitle => 'Vrátit firmware?';

  @override
  String rollbackConfirmMessage(String version) {
    return 'Tím se nahradí aktuální firmware nejnovější stabilní verzí ($version). Po aktualizaci se zařízení restartuje.';
  }

  @override
  String get stableFirmware => 'Stabilní firmware';

  @override
  String get fetchingStableFirmware => 'Načítání nejnovějšího stabilního firmwaru…';

  @override
  String get noStableFirmwareFound => 'Nepodařilo se najít stabilní verzi firmwaru pro vaše zařízení.';

  @override
  String get installStableFirmware => 'Nainstalovat stabilní firmware';

  @override
  String get alreadyOnStableFirmware => 'Již máte nejnovější stabilní verzi.';

  @override
  String audioSavedLocally(String duration) {
    return '$duration zvuku uloženo lokálně';
  }

  @override
  String uploadingAudioForTranscription(String duration) {
    return 'Odesílání zvuku o délce $duration k přepisu…';
  }

  @override
  String audioUploadRetrying(String duration) {
    return 'Opakuji odeslání… zvuk o délce $duration zůstává ve vašem telefonu';
  }

  @override
  String audioUploadFailedTapRetry(String duration) {
    return 'Odeslání se nezdařilo — zvuk o délce $duration zůstává ve vašem telefonu. Klepnutím to zkusíte znovu.';
  }

  @override
  String audioUploadFailedKeptLocal(String duration) {
    return 'Odeslání se nezdařilo — zvuk o délce $duration zůstává ve vašem telefonu.';
  }

  @override
  String get listeningTranscriptWillAppear => 'Poslouchám… zde se zobrazí přepis.';

  @override
  String get recordingOfflineTranscriptWillCatchUp => 'Nahrává se offline — přepis se doplní, až budete znovu online.';

  @override
  String get transcriptionUnavailableRecordingSaved =>
      'Přepis není k dispozici — nahrávání pokračuje a váš zvuk se ukládá.';

  @override
  String get captureNoAudioFromPendant => 'Žádný zvuk z přívěsku';

  @override
  String get capturing => 'Záznam';

  @override
  String get capturingPhotos => 'Pořizování fotek';

  @override
  String get willSyncAutomatically => 'synchronizuje se automaticky';

  @override
  String get enableLocationTitle => 'Povolit polohu';

  @override
  String get enableLocationDescription => 'Oprávnění k poloze je potřebné pro nalezení blízkých Bluetooth zařízení.';

  @override
  String get voiceRecordingFound => 'Nalezena nahrávka';

  @override
  String get transcriptionConnecting => 'Připojování přepisu…';

  @override
  String get transcriptionReconnecting => 'Opětovné připojování přepisu…';

  @override
  String get transcriptionUnavailable => 'Přepis není dostupný';

  @override
  String get audioOutput => 'Zvukový výstup';

  @override
  String get firmwareWarningTitle => 'Důležité: Přečtěte si před aktualizací';

  @override
  String get firmwareFormatWarning =>
      'Tento firmware naformátuje SD kartu. Před aktualizací se prosím ujistěte, že jsou všechna offline data synchronizována.\n\nPokud po instalaci této verze uvidíte blikající červené světlo, nedělejte si starosti. Jednoduše připojte zařízení k aplikaci a mělo by se rozsvítit modře. Červené světlo znamená, že hodiny zařízení ještě nebyly synchronizovány.';

  @override
  String get continueAnyway => 'Pokračovat';

  @override
  String get tasksClearCompleted => 'Vymazat dokončené';

  @override
  String get tasksSelectAll => 'Vybrat vše';

  @override
  String tasksDeleteSelected(int count) {
    return 'Smazat $count úkol(y)';
  }

  @override
  String get tasksMarkComplete => 'Označeno jako dokončené';

  @override
  String get appleHealthManageNote =>
      'Omi přistupuje k Apple Health prostřednictvím frameworku HealthKit od Applu. Přístup můžete kdykoli odvolat v Nastavení iOS.';

  @override
  String get appleHealthConnectCta => 'Připojit k Apple Health';

  @override
  String get appleHealthDisconnectCta => 'Odpojit Apple Health';

  @override
  String get appleHealthConnectedBadge => 'Připojeno';

  @override
  String get appleHealthFeatureChatTitle => 'Mluvte o svém zdraví';

  @override
  String get appleHealthFeatureChatDesc => 'Zeptejte se Omi na své kroky, spánek, tepovou frekvenci a tréninky.';

  @override
  String get appleHealthFeatureReadOnlyTitle => 'Přístup pouze pro čtení';

  @override
  String get appleHealthFeatureReadOnlyDesc => 'Omi nikdy nezapisuje do Apple Health ani neupravuje vaše data.';

  @override
  String get appleHealthFeatureSecureTitle => 'Bezpečná synchronizace';

  @override
  String get appleHealthFeatureSecureDesc => 'Vaše data z Apple Health se soukromě synchronizují s účtem Omi.';

  @override
  String get appleHealthDeniedTitle => 'Přístup k Apple Health zamítnut';

  @override
  String get appleHealthDeniedBody =>
      'Omi nemá oprávnění číst vaše data z Apple Health. Povolte ho v Nastavení iOS → Soukromí a zabezpečení → Health → Omi.';

  @override
  String get deleteFlowReasonTitle => 'Proč odcházíte?';

  @override
  String get deleteFlowReasonSubtitle => 'Vaše zpětná vazba nám pomáhá zlepšovat Omi pro všechny.';

  @override
  String get deleteReasonPrivacy => 'Obavy o soukromí';

  @override
  String get deleteReasonNotUsing => 'Nepoužívám to dost často';

  @override
  String get deleteReasonMissingFeatures => 'Chybí funkce, které potřebuji';

  @override
  String get deleteReasonTechnicalIssues => 'Příliš mnoho technických problémů';

  @override
  String get deleteReasonFoundAlternative => 'Používám něco jiného';

  @override
  String get deleteReasonTakingBreak => 'Jen si dávám pauzu';

  @override
  String get deleteReasonOther => 'Jiné';

  @override
  String get deletePauseInsteadTitle => 'Pozastavit Omi místo smazání?';

  @override
  String get deletePauseInsteadSubtitle => 'Zastavte nahrávání a vše si ponechte. Vraťte se kdykoli.';

  @override
  String get deletePauseRecordingLine => 'Nahrávání se zastaví. Během vaší nepřítomnosti se nic nového nezaznamená.';

  @override
  String get deletePauseKeepLine => 'Vaše vzpomínky, konverzace a aplikace zůstanou přesně tak, jak jsou.';

  @override
  String get deletePauseReturnLine =>
      'Zůstanete přihlášeni. Nahrávání můžete kdykoli obnovit. Vaše předplatné bude pokračovat beze změny.';

  @override
  String get pauseOmiButton => 'Pozastavit Omi';

  @override
  String get continueDeletingButton => 'Pokračovat v mazání';

  @override
  String get deleteFlowFeedbackTitle => 'Řekněte nám více';

  @override
  String get deleteFlowFeedbackSubtitle => 'Co by udělalo Omi pro vás použitelným?';

  @override
  String get deleteFlowFeedbackHint => 'Nepovinné — vaše myšlenky nám pomáhají vytvořit lepší produkt.';

  @override
  String get deleteFlowConfirmTitle => 'Smazat váš účet?';

  @override
  String get deleteFlowConfirmSubtitle => 'Tuto akci nelze vrátit, ani s pomocí podpory.';

  @override
  String get deleteConsequenceSubscription => 'Jakékoli aktivní předplatné bude zrušeno.';

  @override
  String get deleteConsequenceNoRecovery => 'Váš účet nelze obnovit — ani podporou.';

  @override
  String deletePendingRecordingsWarning(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count záznamů se stále zpracovává. Pokud je teď smažete, ztratíte je.',
      one: 'Jeden záznam se stále zpracovává. Pokud ho teď smažete, ztratíte ho.',
    );
    return '$_temp0';
  }

  @override
  String deleteGracePeriodNotice(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: 'Přihlaste se znovu do $days dnů a obnovte svůj účet.',
      one: 'Přihlaste se znovu do 1 dne a obnovte svůj účet.',
    );
    return '$_temp0';
  }

  @override
  String get deleteTypeToConfirm => 'Pro potvrzení napište DELETE';

  @override
  String get deleteConfirmationWord => 'DELETE';

  @override
  String get deleteAccountPermanently => 'Trvale smazat účet';

  @override
  String get keepMyAccount => 'Ponechat můj účet';

  @override
  String get deleteAccountFailed => 'Váš účet se nepodařilo smazat. Zkuste to znovu.';

  @override
  String get planUpdate => 'Aktualizace plánu';

  @override
  String get upgradeYourPlan => 'Upgradujte svůj plán';

  @override
  String get youAreOnAPaidPlan => 'Máte placený plán.';

  @override
  String get chatTitle => 'Chat';

  @override
  String get chatMessages => 'zpráv';

  @override
  String get unlimitedChatThisMonth => 'Neomezené chatové zprávy tento měsíc';

  @override
  String chatUsedOfLimitCompute(String used, String limit) {
    return '$used z $limit výpočetního rozpočtu využito';
  }

  @override
  String chatUsedOfLimitMessages(String used, String limit) {
    return '$used z $limit zpráv využito tento měsíc';
  }

  @override
  String chatUsageProgress(String used, String limit) {
    return '$used / $limit využito';
  }

  @override
  String get chatLimitReachedUpgrade => 'Dosažen limit chatu. Upgradujte pro více zpráv.';

  @override
  String get chatLimitReachedTitle => 'Dosažen limit chatu';

  @override
  String chatUsageDescription(String used, String limitDisplay, String plan) {
    return 'Využili jste $used z $limitDisplay na plánu $plan.';
  }

  @override
  String resetsInDays(int count) {
    return 'Obnoví se za $count dní';
  }

  @override
  String resetsInHours(int count) {
    return 'Obnoví se za $count hodin';
  }

  @override
  String get resetsSoon => 'Brzy se obnoví';

  @override
  String get upgradePlan => 'Upgradovat plán';

  @override
  String get billingMonthly => 'Měsíční';

  @override
  String get billingYearly => 'Roční';

  @override
  String savePercent(int percent) {
    return 'Ušetřete ~$percent%';
  }

  @override
  String get popular => 'Oblíbené';

  @override
  String get currentPlan => 'Aktuální';

  @override
  String neoSubtitle(int count) {
    return '$count dotazů měsíčně';
  }

  @override
  String operatorSubtitle(int count) {
    return '$count dotazů měsíčně';
  }

  @override
  String chatUsageCost(String used, String limit) {
    return 'Chat: $used / $limit využito tento měsíc';
  }

  @override
  String chatUsageCostNoLimit(String used) {
    return 'Chat: $used využito tento měsíc';
  }

  @override
  String chatUsageMessages(String used, String limit) {
    return 'Chat: $used / $limit zpráv tento měsíc';
  }

  @override
  String chatUsageMessagesNoLimit(String used) {
    return 'Chat: $used zpráv tento měsíc';
  }

  @override
  String get chatQuotaSubtitle => 'AI chat messages used with Omi this month.';

  @override
  String get chatQuotaExceededReply =>
      'Dosáhli jste svého měsíčního limitu. Upgradujte, abyste mohli pokračovat v chatu s Omi bez omezení.';

  @override
  String get voiceResponseAudio => 'Přečíst odpověď Omi nahlas';

  @override
  String get voiceResponseMode => 'Hlasová odpověď';

  @override
  String get voiceResponseModeTitle => 'Kdy vyslovit odpovědi';

  @override
  String get voiceResponseOff => 'Vypnuto';

  @override
  String get voiceResponseHeadphonesOnly => 'Pouze sluchátka';

  @override
  String get voiceResponseAlways => 'Vždy';

  @override
  String get agreeAndContinue => 'Souhlasím a pokračovat';

  @override
  String get startVoiceRecording => 'Zahájit hlasový záznam';

  @override
  String get startCallRecording => 'Zahájit nahrávání hovoru';

  @override
  String get mindMap => 'Mind Map';

  @override
  String get voiceMode => 'Hlasový režim';

  @override
  String get quickActionAskOmi => 'Zeptejte se Omi na cokoliv';

  @override
  String get record => 'Nahrát';

  @override
  String get stop => 'Zastavit';

  @override
  String get recordWithPhoneMic => 'Nahrát mikrofonem telefonu';

  @override
  String get recordWithPhoneMicSubtitle => 'Nahrávejte a přepisujte pomocí mikrofonu tohoto telefonu';

  @override
  String get phoneCall => 'Telefonní hovor';

  @override
  String get phoneCallSubtitle => 'Nahrávejte hovor s živým přepisem';

  @override
  String get searchActionItems => 'Hledat úkoly';

  @override
  String get selectActionItems => 'Vybrat více';

  @override
  String chooseExportDestination(int count) {
    return 'Exportovat $count položek do…';
  }

  @override
  String get bulkExportInProgress => 'Exportování…';

  @override
  String bulkExportSuccess(int count, String platform) {
    return 'Exportováno $count do $platform';
  }

  @override
  String bulkExportPartial(int success, int total, String platform) {
    return 'Exportováno $success z $total do $platform';
  }

  @override
  String get showCompletedTasks => 'Zobrazit dokončené';

  @override
  String get hideCompletedTasks => 'Skrýt dokončené';

  @override
  String get selectAllTasksMenu => 'Vybrat vše';

  @override
  String get connectTaskAppToExport => 'Pro export připojte aplikaci úkolů v Nastavení';

  @override
  String get connectAction => 'Připojit';

  @override
  String get deselectAllTasksMenu => 'Zrušit výběr všech';

  @override
  String get bulkExportAlreadyExported => 'Všechny vybrané úkoly už byly exportovány';

  @override
  String get bulkDeleteFailed => 'Úkoly se nepodařilo smazat. Zkuste to prosím znovu.';

  @override
  String get deleteRecap => 'Smazat shrnutí';

  @override
  String get deleteRecapConfirmTitle => 'Smazat toto shrnutí?';

  @override
  String get deleteRecapConfirmBody =>
      'Shrnutí bude trvale odstraněno. Původní konverzace z toho dne nebudou ovlivněny.';

  @override
  String get deleteRecapAction => 'Smazat';

  @override
  String get recapDeletedSnackbar => 'Shrnutí smazáno';

  @override
  String get recapDeleteFailed => 'Shrnutí se nepodařilo smazat. Zkuste to znovu později.';

  @override
  String get syncStatusBackedUp => 'Zálohováno';

  @override
  String get syncStatusBackingUp => 'Synchronizace…';

  @override
  String get syncStatusWaiting => 'Čeká na synchronizaci';

  @override
  String get syncStatusAutoUploadOff => 'Automatické nahrávání vypnuto';

  @override
  String get autoUploadOffCustomStt =>
      'Automatické nahrávání je vypnuté, protože používáte vlastního poskytovatele přepisu. „Synchronizovat“ odešle tyto nahrávky do Omi.';

  @override
  String get autoUploadOffAutoSync =>
      'Automatické nahrávání je vypnuté, protože je vypnutá volba „Automatická synchronizace“. „Synchronizovat“ odešle tyto nahrávky do Omi.';

  @override
  String get syncStatusRetrying => 'Zpracování selhalo — opakuji';

  @override
  String get syncStatusFailed => 'Odeslání se nezdařilo';

  @override
  String get syncStatusFileUnavailable => 'Soubor není k dispozici';

  @override
  String get noRecordingsYet => 'Zatím žádné nahrávky';

  @override
  String get syncInProgress => 'Probíhá synchronizace';

  @override
  String get syncStatusUploaded => 'Nahráno · zpracovává se v Omi';

  @override
  String get deleteWhileProcessingTitle => 'Stále se zpracovává';

  @override
  String get deleteWhileProcessingMessage =>
      'Tento záznam je už nahraný a Omi ho zpracovává. Smazáním zde odstraníte kopii v telefonu. Pokud zpracování selže, Omi to z tohoto telefonu nebude moct zkusit znovu.';

  @override
  String get syncCardAllBackedUp => 'Všechny nahrávky synchronizovány';

  @override
  String syncCardReadyCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count nahrávek připravených k synchronizaci',
      many: '$count nahrávky připravené k synchronizaci',
      few: '$count nahrávky připravené k synchronizaci',
      one: '1 nahrávka připravená k synchronizaci',
    );
    return '$_temp0';
  }

  @override
  String get syncCardProcessing => 'Zpracování v Omi…';

  @override
  String get syncCardWaitingInternet => 'Čekání na internet';

  @override
  String syncCardNeedsAttention(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count nahrávek vyžaduje pozornost',
      many: '$count nahrávek vyžaduje pozornost',
      few: '$count nahrávky vyžadují pozornost',
      one: '1 nahrávka vyžaduje pozornost',
    );
    return '$_temp0';
  }

  @override
  String get syncFlowIntro =>
      'Nahrávky se přenášejí z vašeho zařízení do tohoto telefonu a ukládají se místně, poté se nahrávají na server Omi, kde se přepisují a mění v konverzace.';

  @override
  String get syncStepUpload => 'Synchronizace';

  @override
  String get syncStepUploadDesc => 'Vaše nahrávka se odesílá na server Omi';

  @override
  String get syncStepProcess => 'Přepis';

  @override
  String get syncStepProcessDesc => 'Omi promění zvuk v konverzaci';

  @override
  String get syncStepBackedUp => 'Konverzace je hotová';

  @override
  String get syncStepBackedUpDesc => 'Najdete ji v Konverzace';

  @override
  String get syncFailureFootnote =>
      'Pokud zpracování selže, nahrávka se při příští synchronizaci automaticky zopakuje.';

  @override
  String get syncStatusConversationCreated => 'Konverzace vytvořena';

  @override
  String get syncCardUploadingTitle => 'Nahrávání do Omi';

  @override
  String get syncCardDownloadingTitle => 'Stahování z vašeho zařízení';

  @override
  String syncCardDownloadPercent(int percent) {
    return '$percent%';
  }

  @override
  String syncCardDownloadPercentSpeed(int percent, String speed) {
    return '$percent% · $speed KB/s';
  }

  @override
  String get syncStatusOnDevice => 'Ve vašem zařízení';

  @override
  String get syncStatusDownloadingFromDevice => 'Stahování z vašeho zařízení';

  @override
  String get noSyncedRecordingsYet => 'Zatím žádné synchronizované nahrávky';

  @override
  String get morePaymentMethodsComingSoon => 'Brzy přibudou další platební metody';

  @override
  String get syncProcessingBackgroundHint => 'Pokračuje to na pozadí — tuto obrazovku můžete opustit.';

  @override
  String get syncCardRateLimited => 'Byl dosažen limit férového využití — synchronizace bude automaticky pokračovat';

  @override
  String get syncCardThrottlePaused => 'Synchronizace je krátce pozastavena — automaticky se obnoví';

  @override
  String get syncCardBackendBusy => 'Odesílání je zatím pozastaveno';

  @override
  String get syncCardPausedOnPhone => 'Váš zvuk je uložený v tomto telefonu.';

  @override
  String get unableToDetermineFirmwareVersion => 'Nelze určit aktuální verzi firmwaru';

  @override
  String get applyCodeToCurrentPlan => 'Použít na aktuální tarif';

  @override
  String get monthlyProCodeOnly => 'Tento kód je určen pro měsíční tarif Omi Pro.';

  @override
  String subscriptionCodeResult(String result) {
    String _temp0 = intl.Intl.selectLogic(
      result,
      {
        'applied': 'Kód byl použit na váš aktuální tarif.',
        'refused': 'Tento kód nelze použít. Zkontrolujte kód a požadovaný tarif.',
        'conflict': 'Kód již byl použit nebo váš tarif již má slevu.',
        'rateLimited': 'Příliš mnoho pokusů. Počkejte a zkuste to později.',
        'other': 'Kód se nepodařilo použít. Zkuste to znovu.',
      },
    );
    return '$_temp0';
  }

  @override
  String get promoCode => 'Promo kód';

  @override
  String get enterPromoCode => 'Zadejte promo kód';

  @override
  String get invalidPromotionCode => 'Neplatný promo kód.';

  @override
  String get backgroundModeTitle => 'Režim na pozadí';

  @override
  String get backgroundModeDescription => 'Udržujte nahrávání Omi, i když je aplikace úplně zavřená.';

  @override
  String get backgroundModeUnavailable =>
      'Režim na pozadí není k dispozici, protože není připojeno žádné kompatibilní zařízení. Pro použití této funkce připojte zařízení Omi, OpenGlass nebo Friend Pendant.';

  @override
  String get regenerateRecap => 'Znovu vygenerovat shrnutí';

  @override
  String get recapRegeneratedSnackbar => 'Shrnutí bylo znovu vygenerováno';

  @override
  String get recapRegenerateFailed => 'Shrnutí se nepodařilo znovu vygenerovat. Zkuste to později.';

  @override
  String get recapRegenerateCooldown => 'Před opětovným generováním prosím počkejte několik sekund.';

  @override
  String get recapRegenerateNoConversations => 'Pro tento den nejsou žádné konverzace k shrnutí.';

  @override
  String get syncCustomSttWarningTitle => 'Synchronizace používá přepis Omi';

  @override
  String get syncCustomSttWarningMessage =>
      'Používáte vlastního poskytovatele přepisu. Synchronizace těchto nahrávek je přepíše na serverech Omi a započítají se do limitu přepisu vašeho tarifu.';

  @override
  String get transcribeLaterTitle => 'Přepsat později';

  @override
  String get transcribeLaterDescription =>
      'Nahrávejte teď, přepisujte, kdy budete chtít. Do té doby zůstává zvuk v telefonu.';

  @override
  String get transcribeLaterNote =>
      'Funguje s mikrofonem telefonu a se zařízeními Omi a Limitless. Zvuk zůstává v telefonu, dokud se ho nerozhodnete odeslat.';

  @override
  String get transcribeLaterStorageFull =>
      'V telefonu dochází místo, proto je nahrávání pozastaveno. Uvolněte místo nebo odešlete své nahrávky a nahrávání se automaticky obnoví.';

  @override
  String get recordingMode => 'Režim nahrávání';

  @override
  String get captureModeLater => 'Později';

  @override
  String get captureModeLiveDescription => 'Přepis v reálném čase, jak mluvíte.';

  @override
  String get captureModeLaterDescription => 'Uložte zvuk nyní a přepište jej, kdykoli budete chtít.';

  @override
  String get unmute => 'Zapnout zvuk';

  @override
  String get newRecording => 'Nová nahrávka';

  @override
  String get transcribeLaterPaused => 'Pozastaveno — zvuk se nenahrává';

  @override
  String get memoryThisDevice => 'Toto zařízení';

  @override
  String get memoryThisIphone => 'Tento iPhone';

  @override
  String get memoryThisPhone => 'Tento telefon';

  @override
  String get memoryProvenanceMac => 'Mac';

  @override
  String get memoryProvenanceIphone => 'iPhone';

  @override
  String get memoryProvenanceAndroid => 'Android';

  @override
  String get deviceTutorial => 'Jak používat Omi';

  @override
  String get deviceOnboardingAskQuestionTitle => 'Zeptejte se Omi';

  @override
  String get deviceOnboardingAskQuestionSubtitle =>
      'Jednou stiskněte tlačítko, položte otázku a po dokončení stiskněte znovu';

  @override
  String get deviceOnboardingProcessingQuestion => 'Přemýšlím…';

  @override
  String get deviceOnboardingListening => 'Poslouchám…';

  @override
  String get deviceOnboardingTurnOffTitle => 'Vypnutí';

  @override
  String get deviceOnboardingTurnOnTitle => 'Zapnutí';

  @override
  String get deviceOnboardingTurnOffSubtitle => 'Podržte tlačítko po dobu 3 sekund';

  @override
  String get deviceOnboardingTurnOnSubtitle => 'Stisknutím tlačítka zařízení znovu zapnete';

  @override
  String get deviceOnboardingHoldButtonHint => 'Pevně držte tlačítko, dokud kontrolka nezhasne';

  @override
  String get deviceOnboardingStatusConnected => 'Připojeno';

  @override
  String get deviceOnboardingStatusConnectedDone => 'Připojeno!';

  @override
  String get deviceOnboardingStatusDisconnected => 'Odpojeno';

  @override
  String get deviceOnboardingStatusTurningOff => 'Vypínám…';

  @override
  String get deviceRecordingAfterSetup => 'Po nastavení spustíte nahrávání dvojím stisknutím tlačítka Omi.';

  @override
  String get deviceRecordingAutomatic => 'Vždy';

  @override
  String get deviceRecordingAutomaticHint => 'Omi nahrává automaticky.';

  @override
  String get deviceRecordingChoiceFailed =>
      'Nepodařilo se potvrdit, zda Omi nahrává. Zkontrolujte připojení a zkuste to znovu.';

  @override
  String get deviceRecordingChoiceTitle => 'Kdy má Omi nahrávat?';

  @override
  String get deviceRecordingOnDemand => 'Na vyžádání';

  @override
  String get deviceRecordingOnDemandHint =>
      'Když je telefon připojený, dvojím stisknutím tlačítka na Omi spustíte nebo pozastavíte nahrávání.';

  @override
  String get deviceOnboardingDoubleTapTitle => 'Nastavení dvojitého klepnutí';

  @override
  String get deviceOnboardingEndConversation => 'Ukončit konverzaci';

  @override
  String get deviceOnboardingEndConversationDesc => 'Uloží tuto konverzaci a začne novou';

  @override
  String get deviceOnboardingMuteUnmute => 'Ztlumit / Zrušit ztlumení';

  @override
  String get deviceOnboardingMuteUnmuteDesc => 'Zapnout nebo vypnout mikrofon';

  @override
  String get deviceOnboardingStarConversation => 'Označit probíhající konverzaci hvězdičkou';

  @override
  String get deviceOnboardingStarConversationDesc => 'Označit konverzaci jako důležitou';

  @override
  String get deviceOnboardingSingleTapHint => 'To bylo jen jedno klepnutí – zkuste klepnout dvakrát rychle za sebou!';

  @override
  String get deviceOnboardingTryDoubleTap => 'Vyzkoušejte to! Dvakrát klepněte na své Omi';

  @override
  String get deviceOnboardingContinue => 'Pokračovat';

  @override
  String get deviceOnboardingFinish => 'Dokončit';

  @override
  String get deviceOnboardingIntroTitle => 'Poznejte svůj Omi';

  @override
  String get deviceOnboardingIntroSubtitle => 'Krátký praktický průvodce.';

  @override
  String get deviceOnboardingIntroDuration => 'Zhruba 2 minuty';

  @override
  String quoteJumpToTime(String duration) {
    return 'Přejít na $duration';
  }

  @override
  String get quoteShowSources => 'Zobrazit zdroje';

  @override
  String get jumpToLatestMessage => 'Přejít na nejnovější zprávu';

  @override
  String get latest => 'Nejnovější';

  @override
  String get flashFirmware => 'Nahrát firmware';

  @override
  String get pendantRecordingTitle => 'Nahrávání na přívěsku';

  @override
  String get pendantRecordingNote =>
      'Váš přívěsek nahrává samostatně. Nahrávky se synchronizují s telefonem, dokud je aplikace otevřená.';

  @override
  String get pendantSyncingRecordings => 'Synchronizace nahrávek z přívěsku…';

  @override
  String pendantMinutesStored(int minutes) {
    return '~$minutes min uloženo';
  }

  @override
  String get pendantStorageAlmostFull =>
      'Úložiště přívěsku je téměř plné — nechte aplikaci otevřenou, aby proběhla synchronizace.';

  @override
  String get connectRayBanMeta => 'Připojit Ray-Ban Meta';

  @override
  String get raybanMetaSetupDescription =>
      'Použijte své brýle Ray-Ban Meta jako záznamové zařízení Omi pro konverzace a vizuální kontext. Omi otevře aplikaci Meta AI pro propojení vašich brýlí.';

  @override
  String get raybanMetaOpenMetaAI => 'Připojit přes Meta AI';

  @override
  String get raybanMetaWaitingForMetaAI => 'Dokončete připojení v aplikaci Meta AI a poté se vraťte sem.';

  @override
  String get raybanMetaCheckAgain => 'Zkontrolovat znovu';

  @override
  String get raybanMetaAllowCamera => 'Povolit fotoaparát na brýlích';

  @override
  String get raybanMetaCameraExplanation =>
      'Omi používá fotoaparát vašich brýlí k přidávání fotek do vašich konverzací. Toto můžete přeskočit a používat pouze zvuk.';

  @override
  String get raybanMetaSkipForNow => 'Zatím přeskočit';

  @override
  String get raybanMetaAudioOnlyTitle => 'Režim pouze zvuk pro Ray-Ban Meta';

  @override
  String get raybanMetaAudioOnlyExplanation =>
      'Tato verze Omi umí používat mikrofon vašich brýlí přes Bluetooth. Pořizování fotek vyžaduje vývojářskou verzi Omi od Meta.';

  @override
  String get raybanMetaMusicPauseNote => 'Hudba ve vašem telefonu se pozastaví, když se používá mikrofon brýlí.';

  @override
  String get raybanMetaContinue => 'Pokračovat';

  @override
  String get raybanMetaCapturePhoto => 'Pořídit fotku';

  @override
  String get raybanMetaPhotoRequested => 'Fotka vyžádána — objeví se ve vaší konverzaci.';

  @override
  String get raybanMetaMicrophoneReady => 'Mikrofon připraven';

  @override
  String get raybanMetaImageCaptureReady => 'Zachytávání obrazu připraveno';

  @override
  String get raybanMetaImageCaptureUnavailable => 'Nedostupné v režimu pouze zvuk';

  @override
  String get raybanMetaCamera => 'Fotoaparát';

  @override
  String errorConnectingRayBanMeta(String error) {
    return 'Chyba při připojování k Ray-Ban Meta: $error';
  }

  @override
  String get deviceStorageTitle => 'Úložiště zařízení';

  @override
  String deviceStoragePercentFull(int percent) {
    return '$percent% zaplněno';
  }

  @override
  String deviceStorageUsedOfTotal(String used, String total) {
    return '$used z $total využito';
  }

  @override
  String deviceStorageFree(String free) {
    return '$free volných';
  }

  @override
  String get deviceStorageNearlyFull => 'Zařízení je téměř plné — synchronizujte pro uvolnění místa.';

  @override
  String get phoneMicOfflineFallbackMessage =>
      'Bez připojení – nahrává se lokálně. Přepíše se, až budete znovu online.';

  @override
  String get dataEncryptedBanner =>
      'Vaše data jsou ve výchozím nastavení zabezpečena silným šifrováním a vy máte kontrolu nad tím, jak jsou ukládána a používána.';

  @override
  String get sttModelAccuracy => 'Přesnost';

  @override
  String get whisperModelSizeBase => 'Základní';

  @override
  String get cloudTranscription => 'Cloudový přepis';

  @override
  String get sttProviderDeepgram => 'Deepgram';

  @override
  String get deleteOnDeviceModel => 'Smazat model';

  @override
  String get deleteOnDeviceModelConfirm => 'Smazat tento model?';

  @override
  String get onDeviceModelDownloaded => 'Staženo';

  @override
  String get sttModelFaster => 'Rychlejší';

  @override
  String get sttFilterAuto => 'Automaticky';

  @override
  String get sttModelHigher => 'Vyšší';

  @override
  String get whisperModelSizeLarge => 'Velký';

  @override
  String get sttModelLower => 'Nižší';

  @override
  String get whisperModelSizeMedium => 'Střední';

  @override
  String get onDeviceModelDeleted => 'Model smazán';

  @override
  String get onDeviceModelDownloadFailed => 'Stažení modelu se nezdařilo';

  @override
  String get onDeviceModelDownloadFailedDesc => 'Model Whisper se nepodařilo stáhnout. Zkuste to prosím znovu.';

  @override
  String get onDeviceModelDownloadSuccess => 'Model stažen';

  @override
  String get onDeviceModelDownloadSuccessDesc => 'Model Whisper byl úspěšně stažen';

  @override
  String get onDeviceModelSize => 'Velikost modelu';

  @override
  String get sttNone => 'Žádný';

  @override
  String get onDeviceTranscription => 'Přepis v zařízení';

  @override
  String get onDeviceTranscriptionDesc => 'Přepis se zpracovává lokálně ve vašem zařízení';

  @override
  String get sttModelSlower => 'Pomalejší';

  @override
  String get whisperModelSizeSmall => 'Malý';

  @override
  String get sttProviderSoniox => 'Soniox';

  @override
  String get speechToTextProvider => 'Poskytovatel převodu řeči na text';

  @override
  String get speechToTextProviderDesc => 'Vyberte službu používanou pro přepis';

  @override
  String get sttProviderSpeechmatics => 'Speechmatics';

  @override
  String get sttModelSpeed => 'Rychlost';

  @override
  String get whisperModelSizeTiny => 'Nejmenší';

  @override
  String get transcriptionLanguage => 'Jazyk přepisu';

  @override
  String get transcriptionLanguageDesc => 'Vyberte jazyk pro přepis řeči';

  @override
  String get whisperModel => 'Model Whisper';

  @override
  String get whisperModelDesc => 'Vyberte model pro přepis v zařízení';

  @override
  String get downgradeToFreemiumTitle => 'Přejít na bezplatný plán?';

  @override
  String get downgradeLimitationsHeading => 'Setkáte se s těmito omezeními:';

  @override
  String get downgradeLimitBattery => '7× vyšší spotřeba baterie';

  @override
  String get downgradeLimitQuality => 'O 30 % nižší kvalita přepisu';

  @override
  String get downgradeLimitDelay => 'Zpoždění 5–7 sekund';

  @override
  String get downgradeLimitSpeakers => 'Nelze rozpoznat řečníky';

  @override
  String get downgradeAnyway => 'Přesto přejít níž';

  @override
  String get googleCalendarNotConnected => 'Kalendář Google není připojen';

  @override
  String get googleCalendarConnectPrompt =>
      'Připojte Kalendář Google, abyste mohli propojovat konverzace s událostmi v kalendáři.';

  @override
  String linkedToEvent(String title) {
    return 'Propojeno s „$title“';
  }

  @override
  String get failedToLinkCalendarEvent => 'Propojení s událostí v kalendáři se nezdařilo';

  @override
  String get thanksForYourFeedback => 'Děkujeme za zpětnou vazbu!';

  @override
  String get copyMessage => 'Kopírovat zprávu';

  @override
  String get searchSettings => 'Hledat v nastavení';

  @override
  String get errorLoadingAudio => 'Chyba při načítání zvuku';

  @override
  String get rayBanMetaMicPickerTitle => 'Vyberte mikrofon Ray-Ban Meta';

  @override
  String get rayBanMetaMicPickerDescription =>
      'Vyberte Bluetooth mikrofon brýlí. Při jeho používání aplikací Omi se hudba pozastaví.';

  @override
  String get rayBanMetaMicPickerEmpty =>
      'Nebyly nalezeny žádné Bluetooth mikrofony. Připojte brýle v Nastavení iPhonu a zkuste to znovu.';

  @override
  String get rayBanMetaMicPickerLoadError =>
      'Bluetooth mikrofony se nepodařilo načíst. Zkontrolujte, zda je Bluetooth zapnutý, a zkuste to znovu.';

  @override
  String get rayBanMetaMicPickerConnectError =>
      'K tomuto mikrofonu se nepodařilo připojit. Ověřte, že je připojený v Nastavení iPhonu.';

  @override
  String get syncStatusTooOld => 'Příliš staré na synchronizaci — Omi ho nemůže přijmout';

  @override
  String get planSheetChooseYourPlan => 'Vyberte si plán, který vám vyhovuje.';

  @override
  String get availableOnMacMobileWeb => 'Dostupné na Macu, mobilu a webu';

  @override
  String get popularBadge => 'OBLÍBENÉ';

  @override
  String get worksOnDesktop => 'Funguje na počítači';

  @override
  String get noDesktopAccess => 'Nefunguje na počítači';

  @override
  String annualBillingSummary(int months, String price) {
    return '$months měsíců / $price';
  }

  @override
  String monthsFreeBadge(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count měsíců zdarma',
      many: '$count měsíce zdarma',
      few: '$count měsíce zdarma',
      one: '$count měsíc zdarma',
    );
    return '$_temp0';
  }

  @override
  String get freemiumLimitsIntro => 'Omi je zdarma, ale bezplatná verze má omezení, která ovlivňují váš zážitek:';

  @override
  String get downgradeLimitDelayNotRealTime => 'Zpoždění 5–7 sekund (ne v reálném čase)';

  @override
  String get downgradeToFreemiumAction => 'Přejít na bezplatnou verzi';

  @override
  String get getFreeUnlimitedAccess => 'Získejte Omi Pro zdarma';

  @override
  String get shareDataForTraining => 'Sdílet data pro trénování';

  @override
  String get yourRequestUnderReview => 'Vaše žádost se posuzuje';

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
    return 'O: $title';
  }

  @override
  String get askAboutThisConversation => 'Zeptat se na toto';

  @override
  String get sendRawAudioToOmi => 'Odesílat nezpracovaný zvuk do Omi';

  @override
  String get sendRawAudioToOmiDescription =>
      'Vypnutím zastavíte odesílání kopie živého zvuku spolu s přepisem od svého poskytovatele. Hlasové dotazy a další funkce mohou do Omi dál odesílat zvuk.';

  @override
  String get findDevice => 'Najít';

  @override
  String get diagnosticsShareFailed => 'Diagnostiku se nepodařilo sdílet. Zkus to znovu.';

  @override
  String get appDisabledTitle => 'Tato aplikace je vypnutá a nelze ji nainstalovat.';

  @override
  String get appDisabledWebhookFailures => 'Její endpoint selhával 72 hodin v kuse, proto bylo doručování zastaveno.';

  @override
  String get appDisabledGeneric => 'Vypnula ji Omi.';

  @override
  String get appDisabledOwnerHint =>
      'Nejprve oprav endpoint — při opětovném zapnutí se znovu ověří každá nastavená URL.';

  @override
  String get appReEnable => 'Znovu zapnout';

  @override
  String get appReEnableFailedTitle => 'Nepodařilo se znovu zapnout';

  @override
  String get appReEnableFailedBody => 'Tuto aplikaci se nepodařilo znovu zapnout. Zkus to znovu.';

  @override
  String appDisabledOn(String date) {
    return 'Vypnuto $date.';
  }

  @override
  String appDisabledLastError(String error) {
    return 'Poslední chyba: $error.';
  }

  @override
  String get prerecordedTranscript => 'Předem nahráno';

  @override
  String get pendantRecordingSyncBlocked =>
      'Pendant stále nahrává, takže uložený zvuk nelze přenést. Stisknutím tlačítka na Pendantu nahrávání zastavte a poté synchronizujte znovu.';

  @override
  String get pendantFullSyncBlocked =>
      'Úložiště Pendantu je plné a stále je v režimu nahrávání, takže uložený zvuk nelze přenést. Stisknutím tlačítka na Pendantu zastavte nahrávání a poté znovu synchronizujte.';

  @override
  String speechProfileOwnerTitle(String name) {
    return 'Hlasový profil: $name';
  }

  @override
  String get play => 'Přehrát';

  @override
  String get redo => 'Nahrát znovu';

  @override
  String get answerWithYourVoice => 'Odpovězte hlasem:';

  @override
  String get speechProfileTopicLocation => 'Kde bydlíte?';

  @override
  String get speechProfileTopicWork => 'Čím se živíte?';

  @override
  String get speechProfileTopicGoal => 'Jaký je váš dlouhodobý cíl?';

  @override
  String get transcriptionNoAudio => 'Transkripce nepřijímá zvuk';

  @override
  String get tapPlusToStartRecording => 'Klepnutím na tlačítko nahrávání začnete nahrávat';

  @override
  String get chatBlockTask => 'Úkol';

  @override
  String get chatBlockGoal => 'Cíl';

  @override
  String get chatBlockConversation => 'Konverzace';

  @override
  String get chatBlockMemory => 'Vzpomínka';

  @override
  String get chatBlockPerson => 'Osoba';

  @override
  String get chatBlockUndone => 'Vráceno zpět';

  @override
  String get chatBlockUndoFailed => 'Tuto změnu se nepodařilo vrátit';

  @override
  String get chatBlockQuestion => 'Otázka';

  @override
  String get chatBlockOpenInGoals => 'Otevřít v Cílech';

  @override
  String get chatBlockOpenConversation => 'Otevřít konverzaci';

  @override
  String get chatBlockOpenInMemories => 'Otevřít ve Vzpomínkách';

  @override
  String get chatBlockUnavailable => 'Již není k dispozici';

  @override
  String get chatBlockRecommendedNextSteps => 'Doporučené další kroky';

  @override
  String get couldNotLoadMemories => 'Nepodařilo se načíst vzpomínky';

  @override
  String get couldNotLoadKnowledgeGraph => 'Nepodařilo se načíst graf znalostí';

  @override
  String get speechToTextUnavailableDesc =>
      'Převod řeči na text momentálně není dostupný. Zkontrolujte připojení k internetu a nastavení rozpoznávání řeči v zařízení a zkuste to znovu.';

  @override
  String get speechProfileEnrollmentPrompt => 'Aby Omi věděl, který hlas je váš — mluvte asi 5 sekund o čemkoli.';

  @override
  String get home => 'Domů';

  @override
  String get failedToUpdateBaselineStatus => 'Tuto vzpomínku se nepodařilo aktualizovat. Zkuste to znovu.';

  @override
  String get unstarConversation => 'Odebrat hvězdu z konverzace';

  @override
  String get moreOptions => 'Další možnosti';

  @override
  String get filterByDate => 'Filtrovat podle data';

  @override
  String get memoryGraph => 'Graf vzpomínek';

  @override
  String voiceRecognitionStatus(String status) {
    String _temp0 = intl.Intl.selectLogic(
      status,
      {
        'ready': 'Hlas je připraven k rozpoznání',
        'saved_sample_awaiting_embedding': 'Vzorek uložen, čeká na zpracování hlasu',
        'not_learned': 'Hlas nebyl naučen',
        'other': 'Stav hlasu není znám',
      },
    );
    return '$_temp0';
  }

  @override
  String get tagSpeakerIncludingLaterSpeech => 'Označit i pozdější řeč tohoto mluvčího';

  @override
  String get updateSummaryWithNewNames => 'Aktualizovat souhrn s novými jmény';

  @override
  String get syncStatusUnsupportedAudio => 'Zvuk nelze přečíst — synchronizace není možná';

  @override
  String chatStarterPrompt(String kind) {
    String _temp0 = intl.Intl.selectLogic(
      kind,
      {
        'capabilities': 'Co pro mě můžeš udělat?',
        'goal': 'Pomoz mi stanovit cíl',
        'activity': 'Shrň mé nedávné aktivity',
        'improve': 'Jak se mohu zlepšit?',
        'other': '',
      },
    );
    return '$_temp0';
  }

  @override
  String get nextWeek => 'Příští týden';

  @override
  String get clearSearch => 'Vymazat hledání';

  @override
  String get filterBySpeaker => 'Filtrovat podle mluvčího';

  @override
  String get notNow => 'Teď ne';

  @override
  String get discard => 'Zahodit';

  @override
  String get keepEditing => 'Pokračovat v úpravách';

  @override
  String get discardChangesTitle => 'Zahodit změny?';

  @override
  String get discardChangesMessage => 'Neuložené změny budou ztraceny.';

  @override
  String get pause => 'Pozastavit';

  @override
  String deleteConversationsTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Smazat konverzace ($count)?',
      one: 'Smazat 1 konverzaci?',
    );
    return '$_temp0';
  }

  @override
  String get deleteConversationsMessage =>
      'Smažou se i související úkoly, nahrávky a vzpomínky. Vzpomínky, které jste napsali nebo upravili, zůstanou.';

  @override
  String conversationsDeletedCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Smazáno konverzací: $count',
      one: '1 konverzace smazána',
    );
    return '$_temp0';
  }

  @override
  String conversationsMovedCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Přesunuto konverzací: $count',
      one: 'Přesunuta 1 konverzace',
    );
    return '$_temp0';
  }

  @override
  String get failedToMoveConversations => 'Konverzace se nepodařilo přesunout';

  @override
  String discardedConversationTitle(String duration) {
    return 'Zahozeno · $duration';
  }

  @override
  String get noConversationsHeroMessage =>
      'Nahrané konverzace se zobrazí tady. První nahrajete klepnutím na tlačítko nahrávání na domovské obrazovce.';

  @override
  String get conversationMap => 'Mapa konverzací';

  @override
  String conversationCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Konverzace: $count',
      one: '1 konverzace',
    );
    return '$_temp0';
  }

  @override
  String taskCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Úkoly: $count',
      one: '1 úkol',
    );
    return '$_temp0';
  }

  @override
  String get skipBack10Seconds => 'Zpět o 10 sekund';

  @override
  String get skipForward10Seconds => 'Vpřed o 10 sekund';

  @override
  String get failedToShareRecap => 'Souhrn se nepodařilo sdílet';

  @override
  String get captureOfflineBuffering => 'Offline, ukládání do vyrovnávací paměti';

  @override
  String captureOfflineBufferingFor(int minutes) {
    return 'Offline, ukládání do vyrovnávací paměti · $minutes min';
  }

  @override
  String get memoryDetailsTitle => 'Vzpomínka';

  @override
  String get editMemoryTitle => 'Upravit vzpomínku';

  @override
  String get newMemoryTitle => 'Nová vzpomínka';

  @override
  String get memoryReadOnlyHint => 'Tato vzpomínka je uchována jako historie a nelze ji upravit.';

  @override
  String get openConversation => 'Otevřít konverzaci';

  @override
  String get memoryGraphTitle => 'Graf vzpomínek';

  @override
  String get memoryReviewTitle => 'Co jsem se dnes dozvěděl';

  @override
  String get memoryReviewRight => 'Správně';

  @override
  String get memoryReviewWrong => 'Špatně';

  @override
  String get memoryReviewFix => 'Opravit';

  @override
  String get memoryReviewConfirmed => 'Potvrzeno.';

  @override
  String get memoryReviewDropped => 'Odebráno z vašich vzpomínek.';

  @override
  String get memoryReviewUpdated => 'Aktualizováno.';

  @override
  String get memoryReviewSaveFailed => 'Uložení se nezdařilo, zkuste to znovu';

  @override
  String get indentTask => 'Odsadit';

  @override
  String get outdentTask => 'Zrušit odsazení';

  @override
  String get goalDeleted => 'Cíl smazán';

  @override
  String get sharedTasksAcceptFailed => 'Úkoly se nepodařilo přijmout. Možná jste toto sdílení už přijali.';

  @override
  String get pausePlayback => 'Pozastavit';

  @override
  String get deleteSample => 'Smazat vzorek';

  @override
  String get deletePersonTitle => 'Smazat osobu?';

  @override
  String get deletePersonLabel => 'Smazat osobu';

  @override
  String get noPeopleYet => 'Zatím žádné osoby';

  @override
  String deleteTasksTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Smazat úkoly ($count)?',
      one: 'Smazat 1 úkol?',
    );
    return '$_temp0';
  }

  @override
  String tasksCountLabel(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Úkolů: $count',
      one: '1 úkol',
    );
    return '$_temp0';
  }

  @override
  String homeUnresolvedTasks(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Nedokončené úkoly: $count',
      one: 'Máte 1 nedokončený úkol',
    );
    return '$_temp0';
  }

  @override
  String sharedTasksAdded(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Do seznamu přibyly úkoly: $count',
      one: 'Do seznamu přibyl 1 úkol',
    );
    return '$_temp0';
  }

  @override
  String sharedTasksAddButton(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Přidat úkoly ($count)',
      one: 'Přidat 1 úkol',
    );
    return '$_temp0';
  }

  @override
  String sharedTasksTitle(String name, int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'úkoly ($count)',
      one: '1 úkol',
    );
    return '$name sdílí $_temp0';
  }

  @override
  String exportedToPlatform(String platform) {
    return 'Exportováno do $platform';
  }

  @override
  String taskDueDate(String date) {
    return 'Termín: $date';
  }

  @override
  String get linkEvent => 'Propojit událost';

  @override
  String get noCalendarEventsNearby => 'Kolem této doby nebyly nalezeny žádné události v kalendáři.';

  @override
  String get suggestedEvent => 'Navrženo';

  @override
  String get openInGoogleCalendar => 'Otevřít v Kalendáři Google';

  @override
  String get shareWithAttendees => 'Sdílet s účastníky';

  @override
  String get unlinkCalendarEvent => 'Zrušit propojení události';

  @override
  String meetingNotesSubject(String title) {
    return 'Poznámky: $title';
  }

  @override
  String get previousResult => 'Předchozí výsledek';

  @override
  String get nextResult => 'Další výsledek';

  @override
  String get playFromHere => 'Přehrát odsud';

  @override
  String get shareConversationQuestion => 'Sdílet konverzaci?';

  @override
  String get conversationTasksEmptyMessage => 'Úkoly z této konverzace se zobrazí zde.';

  @override
  String get noPendingTasks => 'Žádné čekající úkoly';

  @override
  String nCompleted(int count) {
    return 'Dokončeno: $count';
  }

  @override
  String get identifySpeaker => 'Určit mluvčího';

  @override
  String get couldNotLoadCheckout => 'Stránku pokladny se nepodařilo načíst. Zkontrolujte připojení a zkuste to znovu.';

  @override
  String get phoneFreeCallLimitReached => 'Měsíční limit bezplatných hovorů je vyčerpán. Obnoví se příští měsíc.';

  @override
  String get couldNotLoadImportHistory => 'Historii importů se nepodařilo načíst';

  @override
  String get phoneCallButton => 'Volat';

  @override
  String get searchContacts => 'Hledat kontakty';

  @override
  String get phoneContactsAccessTitle => 'Povolit přístup ke kontaktům';

  @override
  String get phoneSelectCountryTitle => 'Vyberte zemi';

  @override
  String get phoneNoVerifiedNumbersTitle => 'Žádná ověřená čísla';

  @override
  String get phoneNoVerifiedNumbersMessage => 'Ověřte své číslo, abyste mohli volat přes Omi.';

  @override
  String get phoneDeleteNumberFailed => 'Toto číslo se nepodařilo smazat';

  @override
  String get forgetDeviceConfirmTitle => 'Zapomenout zařízení?';

  @override
  String get forgetDeviceConfirmMessage => 'Omi se přestane k tomuto zařízení připojovat.';

  @override
  String get deviceForgottenMessage => 'Zařízení zapomenuto';

  @override
  String get unpairDeviceConfirmTitle => 'Zrušit spárování zařízení?';

  @override
  String get rollBack => 'Vrátit zpět';

  @override
  String dataRateKbps(String rate) {
    return '$rate kbps';
  }

  @override
  String get diagnosticsExportTitle => 'Diagnostika zařízení Omi';

  @override
  String get diagnosticsFailBadge => 'Selhalo';

  @override
  String diagnosticsReconnectedIn(String duration) {
    return 'znovu připojeno za $duration';
  }

  @override
  String timeCompactDays(int count) {
    return '${count}d';
  }

  @override
  String durationAgo(String duration) {
    return 'před $duration';
  }

  @override
  String get sttLanguageFollowsPrimary => 'Řídí se vaším hlavním jazykem';

  @override
  String get creatorPayouts => 'Výplaty tvůrcům';

  @override
  String get sttLanguageOverride => 'Přepsat';

  @override
  String get sttUsePrimaryLanguage => 'Použít hlavní jazyk';

  @override
  String sttPrimaryLanguageUnsupported(String language, String fallback) {
    return 'Tento poskytovatel nepodporuje $language, proto používá $fallback.';
  }

  @override
  String deviceRamBelowMinimum(String ram) {
    return 'Zjištěná RAM: $ram GB. Doporučené minimum: 4 GB.';
  }

  @override
  String olderIphoneModelDetected(String model) {
    return 'Zjištěný model: $model (starší než iPhone XS). Rozpoznávání v zařízení může být pomalejší.';
  }

  @override
  String get copyLogs => 'Kopírovat protokoly';

  @override
  String get openProviderDocs => 'Otevřít dokumentaci';

  @override
  String get getApiKey => 'Získat klíč API';

  @override
  String get showApiKey => 'Zobrazit klíč API';

  @override
  String get hideApiKey => 'Skrýt klíč API';

  @override
  String removeVocabularyWord(String word) {
    return 'Odebrat $word';
  }

  @override
  String vocabularyWordCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count slov',
      one: '1 slovo',
    );
    return '$_temp0';
  }

  @override
  String phoneFreeCallsRemaining(int remaining, int limit) {
    return 'Zbývá $remaining z $limit bezplatných hovorů tento měsíc';
  }

  @override
  String phoneFreeCallsRemainingWithMax(int remaining, int limit, int minutes) {
    return 'Zbývá $remaining z $limit bezplatných hovorů tento měsíc · každý až $minutes min';
  }

  @override
  String get appCreators => 'Tvůrci aplikací';

  @override
  String get homeScreen => 'Domovská obrazovka';

  @override
  String get phoneCalls => 'Telefonní hovory';

  @override
  String get vadGate => 'VAD Gate';

  @override
  String get vadGateDescription => 'Přeskakuje tiché audio před přepisem, aby snížil náklady.';

  @override
  String get flashCustomFirmware => 'Nahrát vlastní firmware';

  @override
  String get flashCustomFirmwareDescription => 'Nahrávejte vlastní sestavení firmwaru';

  @override
  String get selectFirmwareZip => 'Vyberte soubor ZIP s firmwarem';

  @override
  String get customFirmwareWarning =>
      'Vlastní firmware může zařízení nevratně poškodit. Ujistěte se, že jde o platné sestavení firmwaru Omi, a během aktualizace zařízení neodpojujte.';

  @override
  String get firmwareFlashed => 'Firmware nahrán';

  @override
  String get deviceWillRestart => 'Zařízení se restartuje.';

  @override
  String get exportFailedTryAgain => 'Export se nezdařil. Zkuste to znovu.';

  @override
  String firmwareFlashTarget(String deviceName) {
    return 'Zařízení: $deviceName';
  }

  @override
  String get keepSubscription => 'Ponechat předplatné';

  @override
  String get couldNotLoadPage => 'Stránku se nepodařilo načíst. Zkontrolujte připojení a zkuste to znovu.';

  @override
  String leaveFlowStepOf(int current, int total) {
    return 'Krok $current z $total';
  }

  @override
  String get sharedTasksLinkExpired => 'Tyto sdílené úkoly nebyly nalezeny nebo platnost odkazu vypršela.';

  @override
  String get sharedTasksUnknownSender => 'Někdo';

  @override
  String get allow => 'Povolit';

  @override
  String get permissionAllowed => 'Povoleno';

  @override
  String get permissionBlockedHint => 'Vypnuto v Nastavení. Povolte to tam, abyste to mohli používat.';

  @override
  String get useDifferentAccount => 'Použít jiný účet';

  @override
  String onboardingStepOf(int current, int total) {
    return 'Krok $current z $total';
  }

  @override
  String get onboardingCompleteMessage =>
      'Nechte Omi běžet pár dní. Vaše konverzace, vzpomínky a úkoly se začnou plnit.';

  @override
  String get cantFindDeviceHint =>
      'Nemůžete najít zařízení? Ujistěte se, že je zapnuté a blízko telefonu, a vyhledejte znovu.';

  @override
  String get scanAgain => 'Vyhledat znovu';

  @override
  String get howToPair => 'Jak spárovat';

  @override
  String get contactSupportAction => 'Kontaktovat podporu';

  @override
  String deviceOfflineWakeHint(String deviceName) {
    return '$deviceName je offline. Stiskněte jeho tlačítko, aby se probudilo, a zkuste to znovu.';
  }

  @override
  String batteryLevelSemantics(int level) {
    return 'Baterie $level %';
  }

  @override
  String get updateOmiGlassFirmware => 'Aktualizovat firmware OmiGlass';

  @override
  String get deviceConnecting => 'Připojování…';

  @override
  String get recordOptionsTip => 'Tip: klepnutím na šipku na tlačítku nahrávání nahrajete telefonní hovor.';

  @override
  String get firmwareUpdateFailedTitle => 'Aktualizace se nezdařila';

  @override
  String get firmwareUpdateFailedMessage =>
      'Aktualizace nebyla dokončena. Zařízení má stále současný firmware a je bezpečné ho používat. Nabijte ho, mějte ho u telefonu a zkuste to znovu.';

  @override
  String get firmwareDownloadFailedMessage =>
      'Aktualizaci se nepodařilo stáhnout a zařízení se nezměnilo. Zkontrolujte připojení k internetu a zkuste to znovu.';

  @override
  String get firmwareBatteryUnavailable =>
      'Úroveň baterie zatím není k dispozici. Chvíli počkejte, a pokud se nic nezmění, zařízení znovu připojte.';

  @override
  String firmwareBatteryTooLow(int level) {
    return 'Baterie je na $level %. Před aktualizací nabijte zařízení alespoň na 30 %.';
  }

  @override
  String get startUpdate => 'Spustit aktualizaci';

  @override
  String get otaNotSupported => 'Tento firmware nelze aktualizovat přes Wi-Fi.';

  @override
  String otaConnectFailed(String deviceName) {
    return 'K zařízení $deviceName se nepodařilo připojit. Nechte ho zapnuté a poblíž a zkuste to znovu.';
  }

  @override
  String get otaUpdateUnavailable => 'Tato aktualizace teď není k dispozici. Zkuste to později.';

  @override
  String get otaStarting => 'Spouštění aktualizace…';

  @override
  String get otaStartFailed => 'Aktualizaci se nepodařilo spustit. Zkontrolujte název a heslo Wi-Fi a zkuste to znovu.';

  @override
  String otaRebooting(String deviceName) {
    return '$deviceName se restartuje s novým firmwarem.';
  }

  @override
  String get otaUpdateCancelled => 'Aktualizace byla zrušena';

  @override
  String get cancelUpdate => 'Zrušit aktualizaci';

  @override
  String get otaKeepNearby => 'Během aktualizace nechte zařízení zapnuté a poblíž a nezavírejte aplikaci.';

  @override
  String get otaWifiConnecting => 'Připojování k Wi-Fi…';

  @override
  String get otaWifiConnected => 'Připojeno k Wi-Fi';

  @override
  String get otaWifiFailed => 'K Wi-Fi se nepodařilo připojit. Zkontrolujte název sítě a heslo.';

  @override
  String get otaDownloadFailed => 'Stažení firmwaru se nezdařilo. Zkontrolujte připojení Wi-Fi a zkuste to znovu.';

  @override
  String get otaInstallFailed => 'Instalace se nezdařila. Zařízení má stále současný firmware.';

  @override
  String otaUpdatedMessage(String deviceName) {
    return '$deviceName je aktualizováno a samo se restartuje.';
  }

  @override
  String get showPassword => 'Zobrazit heslo';

  @override
  String get hidePassword => 'Skrýt heslo';

  @override
  String get appNotFoundOrRemoved => 'Tato aplikace již není k dispozici';

  @override
  String get startupFailedTitle => 'Omi se nepodařilo spustit';

  @override
  String get startupFailedMessage => 'Při spouštění Omi se něco pokazilo. Zkontrolujte připojení a zkuste to znovu.';

  @override
  String get startupFailedConfigMessage =>
      'Tato verze Omi má problém s konfigurací. Nejedná se o problém s vaším zařízením. Kontaktujte podporu a uveďte podrobnosti níže.';

  @override
  String get discardRecordingTitle => 'Zahodit nahrávání?';

  @override
  String get discardRecordingMessage => 'Váš hlasový vzorek ještě není uložen. Pokud nyní odejdete, bude zahozen.';

  @override
  String get keepRecording => 'Pokračovat v nahrávání';

  @override
  String get view => 'Zobrazit';

  @override
  String appDataAccessTitle(String appName) {
    return 'Povolit přístup aplikaci $appName?';
  }

  @override
  String appDataAccessMessage(String appName) {
    return '$appName bude dostávat vaše konverzace, vzpomínky a nahrávky na server svého vývojáře. Omi neodpovídá za to, jak se tam s těmito daty nakládá.';
  }

  @override
  String appDisabledNamed(String appName) {
    return '$appName je vypnuta';
  }

  @override
  String appRatingCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count hodnocení',
      one: '1 hodnocení',
    );
    return '$_temp0';
  }

  @override
  String previewImageLabel(int index, int total) {
    return 'Snímek obrazovky $index z $total';
  }

  @override
  String chatWithApp(String appName) {
    return 'Chatovat s $appName';
  }

  @override
  String appSettingsLabel(String appName) {
    return 'Nastavení $appName';
  }

  @override
  String get appOptions => 'Možnosti aplikace';

  @override
  String get cancelSubscriptionKeepAccessMessage => 'Přístup vám zůstane do konce aktuálního zúčtovacího období.';

  @override
  String get chatSendMessage => 'Odeslat zprávu';

  @override
  String get chatAddAttachment => 'Přidat přílohu';

  @override
  String get removeAttachment => 'Odebrat přílohu';

  @override
  String get chatRemoveSelectedText => 'Odebrat citovaný text';

  @override
  String get chatOfflineHint => 'Jste offline. Pro odesílání zpráv se znovu připojte.';

  @override
  String get chatReplyFailed => 'Omi nemohl odpovědět. Zkontrolujte připojení a zkuste to znovu.';

  @override
  String disableAppNamed(String appName) {
    return 'Vypnout $appName';
  }

  @override
  String get whatWentWrong => 'Co se nepovedlo?';

  @override
  String get selectAReason => 'Vyberte důvod';

  @override
  String get submit => 'Odeslat';

  @override
  String get feedbackReasonTooVerbose => 'Příliš rozvláčné';

  @override
  String get feedbackReasonIncorrect => 'Nesprávné nebo smyšlené';

  @override
  String get feedbackReasonNotHelpful => 'Neužitečné nebo mimo téma';

  @override
  String get feedbackReasonIgnoredInstructions => 'Nedodržel pokyny';

  @override
  String get additionalFeedbackOptional => 'Další zpětná vazba (volitelné)';

  @override
  String get helpful => 'Užitečné';

  @override
  String daySummaryForDate(String date) {
    return 'Shrnutí dne · $date';
  }

  @override
  String get chatStarterYesterday => 'Co jsem dělal včera?';

  @override
  String get chatStarterDoDifferently => 'Co bych dnes mohl udělat jinak?';

  @override
  String get chatStarterTeachMe => 'Můžeš mě naučit něco nového?';

  @override
  String get thinking => 'Přemýšlím';

  @override
  String get couldNotLoadWhatsNew => 'Novinky se nepodařilo načíst';

  @override
  String get githubRepositoryUrl => 'URL repozitáře na GitHubu';

  @override
  String get githubRepositoryUrlHint => 'Odkaz na repozitář se zdrojovým kódem aplikace';

  @override
  String get triggerEvents => 'Spouštěcí události';

  @override
  String get noAppsInCategoryYet => 'V této kategorii zatím nejsou žádné aplikace';

  @override
  String get scopes => 'Rozsahy';

  @override
  String get aiAppGeneratorBannerTitle => 'Vytvořte aplikaci pomocí AI jedním klepnutím';

  @override
  String get refreshManifest => 'Obnovit manifest';

  @override
  String versionLabel(String version) {
    return 'Verze $version';
  }

  @override
  String appUsersCount(int count) {
    return '$count+ uživatelů';
  }

  @override
  String get discovery => 'Objev';

  @override
  String get chatBlockShowMore => 'Zobrazit více';

  @override
  String get chatBlockShowLess => 'Zobrazit méně';

  @override
  String get triggerEvent => 'Spouštěcí událost';

  @override
  String get webhookUrl => 'URL webhooku';

  @override
  String get appHomeUrl => 'URL domovské stránky aplikace';

  @override
  String get authUrl => 'URL ověření';

  @override
  String get setupCompletedUrl => 'URL dokončení nastavení';

  @override
  String get chatToolsManifestUrl => 'URL manifestu nástrojů chatu';

  @override
  String get invalidWebhookUrlError => 'Zadejte platnou URL webhooku';

  @override
  String get githubRepositoryUrlRequired => 'URL repozitáře GitHub je povinná';

  @override
  String get removeScreenshot => 'Odebrat snímek obrazovky';

  @override
  String get addScreenshot => 'Přidat snímek obrazovky';

  @override
  String get aiGenRegenerateIcon => 'Znovu vygenerovat ikonu';

  @override
  String categoryAppCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Aplikace: $count',
      one: '1 aplikace',
    );
    return '$_temp0';
  }

  @override
  String get generateDescription => 'Vygenerovat popis';

  @override
  String get selectImageFileTitle => 'Vyberte soubor obrázku';

  @override
  String get selectThumbnailImageTitle => 'Vyberte miniaturu obrázku';

  @override
  String get appIdNotFoundError => 'ID aplikace nebylo nalezeno';

  @override
  String get manifestRefreshedSuccess => 'Manifest byl úspěšně obnoven';

  @override
  String get manifestRefreshFailed => 'Nepodařilo se obnovit manifest';

  @override
  String get captureRecordingsSheetTitle => 'Nahrávky této konverzace';

  @override
  String get captureRecordingSeparate => 'Oddělit…';

  @override
  String get captureRecordingSeparateTitle => 'Oddělit tuto nahrávku?';

  @override
  String captureRecordingSeparateMessage(String recording) {
    return '$recording se zobrazí jako samostatná konverzace a s touto událostí už nebude seskupena.';
  }

  @override
  String get captureRecordingSeparateConfirm => 'Oddělit';

  @override
  String get captureRecordingSeparateFailed => 'Oddělení se nezdařilo. Zkuste to znovu.';

  @override
  String get captureRecordingOpenFailed => 'Tuto nahrávku nelze otevřít.';

  @override
  String get captureRecordingViewing => 'Prohlížíte tuto nahrávku';

  @override
  String captureRecordedBy(String devices) {
    return 'Nahráno: $devices';
  }

  @override
  String get captureSourceDesktop => 'Počítač';

  @override
  String get renameConversation => 'Přejmenovat';

  @override
  String captureRecordingsCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Nahrávek: $count',
      one: '1 nahrávka',
    );
    return '$_temp0';
  }

  @override
  String get captureSourcePendant => 'Přívěsek';

  @override
  String get conversationDeveloperTools => 'Vývojářské nástroje v konverzacích';

  @override
  String get conversationDeveloperToolsDescription =>
      'Zobrazit Kopírovat ID konverzace a Otestovat prompt v nabídce konverzace';

  @override
  String participantsSummary(String name, int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count dalších',
      many: '$count dalších',
      few: '$count další',
      one: '1 další',
    );
    return '$name + $_temp0';
  }

  @override
  String get recordingAndTranscription => 'Nahrávání a přepis';

  @override
  String get notificationsAndDisplay => 'Oznámení a zobrazení';

  @override
  String get helpAndAbout => 'Nápověda a o aplikaci';

  @override
  String get speakerTagPromptTitle => 'Pomozte Omi rozpoznávat hlasy';

  @override
  String get speakerTagPromptIsThisYou => 'Byli jste to vy?';

  @override
  String speakerTagPromptIsThisPerson(String name) {
    return 'Je to $name?';
  }

  @override
  String get speakerTagPromptWhoIsThis => 'Kdo je to?';

  @override
  String get speakerTagPromptThatsMe => 'To jsem já';

  @override
  String get speakerTagPromptNotMe => 'Nejsem to já';

  @override
  String get speakerTagPromptSomeoneNew => 'Někdo nový';

  @override
  String get speakerTagPromptDontKnow => 'Někdo, koho neznám';

  @override
  String get speakerTagPromptNotSure => 'Nejsem si jistý';

  @override
  String get speakerTagPromptPlayClip => 'Přehrát ukázku';

  @override
  String get speakerTagPromptSaveVoicesTitle => 'Pamatovat si hlasy lidí, které pojmenujete';

  @override
  String get speakerTagPromptSaveVoicesBody =>
      'Omi si uchová krátkou ukázku hlasu, aby je příště poznal. Můžete to kdykoli změnit v Nastavení.';

  @override
  String get speakerTagPromptThanks => 'Díky! Omi bude hlasy rozpoznávat čím dál lépe.';

  @override
  String get speakerTagPromptNameHint => 'Jméno';

  @override
  String get speakerTagPromptClipUnavailable => 'Tuto ukázku nelze přehrát';

  @override
  String get speakerTagPromptAnswerFailed => 'Nepodařilo se uložit. Zkuste to prosím znovu.';

  @override
  String get voiceSettingsAskToTag => 'Žádat mě o označení hlasů';

  @override
  String get voiceSettingsAskToTagSubtitle => 'Omi se občas zeptá, kdo mluvil ve vašich nedávných konverzacích';

  @override
  String get voiceSettingsSaveOthersSubtitle =>
      'Když někoho pojmenujete, Omi si uchová krátkou ukázku hlasu, aby ho příště poznal';

  @override
  String get leaveBlank => 'Nechte prázdné';

  @override
  String get mcpOAuthSetup =>
      'Na claude.ai přidejte vlastní konektor a vložte URL serveru. Pokud Claude požádá o pokročilé OAuth Client ID, použijte hodnotu níže a nechte tajný klíč prázdný — nikdy nepoužívejte svůj MCP API klíč jako OAuth secret.';

  @override
  String get claudeCode => 'Claude Code';

  @override
  String get addToClaudeCodeConfig => 'Přidat do ~/.claude.json';

  @override
  String get claudeDesktopConnectorSetup =>
      'Na Claude Desktop → Settings → Connectors přidejte vlastní konektor a vložte URL serveru. Pokud Claude požádá o pokročilé OAuth Client ID, použijte hodnotu níže a nechte tajný klíč prázdný — nikdy nepoužívejte svůj MCP API klíč jako OAuth secret.';

  @override
  String get transcriptionUnavailableRecordingContinues =>
      'Přepisy nejsou k dispozici, nahrávání pokračuje v zařízení a později se zpracuje';

  @override
  String transcriptionsPendingFraction(int pending, int total) {
    return 'Čekající přepisy $pending/$total';
  }

  @override
  String get captureSourceCall => 'Hovor';

  @override
  String get captureSourcePhoneMic => 'Mikrofon telefonu';

  @override
  String captureStatusWithSource(String status, String source) {
    return '$status · $source';
  }

  @override
  String get resume => 'Pokračovat';

  @override
  String get finish => 'Dokončit';

  @override
  String get pendantPausedResumesWhenYouFinish => 'Přívěsek pozastaven · po dokončení pokračuje';

  @override
  String get pendantIsListeningTitle => 'Váš přívěsek poslouchá';

  @override
  String get oneSourceAtATime => 'Omi nahrává vždy jen z jednoho zdroje.';

  @override
  String get recordWithPhoneInstead => 'Nahrávat raději telefonem';

  @override
  String get pendantPausesUntilYouFinish => 'Přívěsek se pozastaví, dokud neskončíte';

  @override
  String get pendantPausesDuringCall => 'Přívěsek se během hovoru pozastaví';

  @override
  String get keepUsingPendant => 'Dál používat přívěsek';

  @override
  String get recordWith => 'Nahrát pomocí';

  @override
  String get moreWaysToRecord => 'Další způsoby nahrávání';

  @override
  String get openCall => 'Otevřít hovor';

  @override
  String get captureRecoveryBannerTitle => 'Omi neodesílá zvuk';

  @override
  String get phoneRecordingBlockedByPendantBatch =>
      'Před nahráváním telefonem zastavte na přívěsku režim Transcribe Later.';

  @override
  String get captureNotTranscribing => 'Nepřepisuje se';

  @override
  String get captureAudioSavedTranscribesLater => 'Zvuk uložen, přepíše se později';

  @override
  String get captureBannerTryReconnect => 'Zkusit znovu připojit';

  @override
  String get captureBannerRetrySync => 'Zopakovat synchronizaci';

  @override
  String get captureWedgeBleExplanation =>
      'Bluetooth spojení s vaším zařízením Omi se zaseklo, takže zvuk se do aplikace nedostává. Omi na zařízení dál nahrává a po obnovení spojení se synchronizuje. Opakování pokusu spojení znovu naváže; pokud to dál nefunguje, zkontrolujte zařízení v Nastavení > Zařízení.';

  @override
  String get captureConnecting => 'Připojování…';

  @override
  String get captureNoAudioDetail => 'Přívěsek je připojen, ale žádný zvuk nedochází do vašeho telefonu';

  @override
  String get captureIngressNeedsReconnect => 'Zvuk se do aplikace nedostává — znovu připojte Omi';

  @override
  String get captureIngressNeedsReconnectExplanation =>
      'Aplikace už nedokáže přijímat zvuk ze zařízení Omi a nepodařilo se jí spojení automaticky obnovit. Odpojte a znovu připojte zařízení — v nastavení zařízení nebo jeho vypnutím a zapnutím. Zvuk uložený v zařízení se synchronizuje později.';

  @override
  String get captureStillRecording => 'Stále se nahrává';

  @override
  String get captureMicInUseElsewhere => 'Mikrofon používá jiná aplikace';

  @override
  String get captureMicInterruptedDetail =>
      'Hovor nebo jiná aplikace převzala mikrofon, takže Omi teď neslyší. Omi bude pokračovat sám, jakmile se mikrofon uvolní. Vše nahrané předtím je v bezpečí.';

  @override
  String get captureCustomSttUnreachableDetail =>
      'Vaše vlastní služba převodu řeči na text není dostupná. Omi uchovává zvuk v tomto telefonu a odešle ho, až bude služba opět k dispozici. Nic se neztratí.';

  @override
  String get captureStarting => 'Spouštění…';

  @override
  String get capturePhoneStorageFull => 'Úložiště telefonu je plné';

  @override
  String get captureStorageAlmostFull => 'Úložiště je téměř plné';

  @override
  String participantsSummaryUncounted(String name) {
    return '$name a další';
  }

  @override
  String get deviceOnboardingVoiceReplyTitle => 'Poslechněte si odpovědi Omi';

  @override
  String get deviceOnboardingVoiceReplySample => 'Mám to. Vaše další schůzka začíná za dvacet minut.';

  @override
  String get deviceOnboardingAllSetTitle => 'Vše je připraveno';

  @override
  String get deviceOnboardingAllSetSubtitle => 'Klepnutím na řádek ho zkontrolujete nebo změníte.';

  @override
  String get deviceOnboardingAllSetSinglePressBadge => '1×';

  @override
  String get deviceOnboardingAllSetDoublePressBadge => '2×';

  @override
  String get deviceOnboardingVoiceReplySubtitle =>
      'Když se zeptáte pomocí tlačítka, Omi může svou odpověď přečíst nahlas.';

  @override
  String get deviceOnboardingVoiceReplyPreviewIdle => 'Poslechněte si svou poslední odpověď';

  @override
  String get deviceOnboardingVoiceReplyPreviewPlaying => 'Přehrávání vaší poslední odpovědi...';

  @override
  String deviceOnboardingVoiceReplyPreviewThroughDevice(String device) {
    return 'Prostřednictvím $device';
  }

  @override
  String get deviceOnboardingVoiceReplyPreviewThroughPhoneSpeaker => 'Prostřednictvím reproduktoru telefonu';

  @override
  String get deviceOnboardingVoiceReplyPreviewThroughCurrentOutput => 'Prostřednictvím aktuálního audio výstupu';

  @override
  String get deviceOnboardingVoiceReplyOffDescription => 'Odpovědi zůstávají na obrazovce. Nic se nemluví.';

  @override
  String get deviceOnboardingVoiceReplyHeadphonesDescription =>
      'Soukromé. Mluví pouze prostřednictvím AirPods, Bluetooth nebo kabelových sluchátek.';

  @override
  String get deviceOnboardingVoiceReplyAlwaysDescription =>
      'Používá reproduktor telefonu, když nejsou připojena sluchátka.';

  @override
  String get deviceOnboardingVoiceReplyStatusOff => 'Číslo Omi zůstane tiché. Odpovědi se stále zobrazují v aplikaci.';

  @override
  String deviceOnboardingVoiceReplyStatusHeadphonesConnected(String device) {
    return '$device připojeno. Zde bude mluvit Omi.';
  }

  @override
  String get deviceOnboardingVoiceReplyStatusHeadphonesDisconnected =>
      'Nejsou připojena žádná sluchátka. Číslo Omi zůstane tiché, dokud nějaké nepřipojíte.';

  @override
  String deviceOnboardingVoiceReplyStatusAlwaysHeadphones(String device) {
    return 'Hraje přes $device.';
  }

  @override
  String get deviceOnboardingVoiceReplyStatusAlwaysSpeaker => 'Přehrává nahlas přes reproduktor telefonu.';

  @override
  String deviceOnboardingVoiceReplySettingsHint(String settings, String voiceResponse) {
    return 'Toto můžete kdykoli změnit na $settings › $voiceResponse';
  }

  @override
  String deviceOnboardingAllSetReplayHint(String settings, String deviceSettings, String deviceTutorial) {
    return 'Přehrajte si tuto prohlídku kdykoli na čísle $settings › $deviceSettings › $deviceTutorial';
  }

  @override
  String get deviceOnboardingVoiceReplyGenericHeadphones => 'Sluchátka';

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
  String get usageMinutes => 'minut';

  @override
  String get usageWords => 'Words';

  @override
  String get usageTasks => 'Úkoly';

  @override
  String get usageMonth => 'Tento měsíc';

  @override
  String get usageYear => 'Letos';

  @override
  String get usageAll => 'Vždy';

  @override
  String get usageNow => 'now';

  @override
  String get usageChatThisMonth => 'Chat this month';

  @override
  String get appearance => 'Vzhled';

  @override
  String get appearanceSystem => 'Systém';

  @override
  String get appearanceLight => 'Světlý';

  @override
  String get appearanceDark => 'Tmavý';

  @override
  String get chatDiscardRecording => 'Zahodit';

  @override
  String get voiceQuestionNoSpeech => 'Nerozuměl jsem — zkuste to znovu';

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
  String get searchPeople => 'Hledat osoby';

  @override
  String addQueryAsNewPerson(String query) {
    return 'Přidat „$query“ jako novou osobu';
  }

  @override
  String showAllPeople(int count) {
    return 'Zobrazit všechny osoby ($count)';
  }

  @override
  String chatGreeting(String name) {
    return 'Ahoj $name, zeptej se na cokoli';
  }

  @override
  String get activity => 'Aktivita';

  @override
  String get places => 'Místa';

  @override
  String get recaps => 'Shrnutí';

  @override
  String get recent => 'Nedávné';

  @override
  String get searchPartialFailure => 'Některé výsledky se nepodařilo načíst';

  @override
  String get peopleSearchPlaceholder => 'Hledat lidi';

  @override
  String get peopleNotHeardYet => 'Zatím neslyšeni';

  @override
  String get peopleRecent => 'Nedávní';

  @override
  String get deletePeopleMessage =>
      'Tím se odstraní jejich hlasové vzorky a nelze to vrátit zpět. Jejich repliky v minulých konverzacích se stanou nepojmenovanými mluvčími.';

  @override
  String get personTalkTime => 'Doba mluvení';

  @override
  String get personLastHeard => 'Naposledy slyšen';

  @override
  String deletePeopleTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Smazat lidi: $count?',
      one: 'Smazat 1 člověka?',
    );
    return '$_temp0';
  }

  @override
  String get peopleFilterNeedsVoice => 'Chybí hlas';

  @override
  String peopleCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Počet osob: $count',
      one: '1 osoba',
    );
    return '$_temp0';
  }

  @override
  String get noMatchingPeople => 'Žádné odpovídající osoby';

  @override
  String get deselectAll => 'Zrušit výběr';

  @override
  String get voiceRecognitionSettings => 'Rozpoznávání hlasu';

  @override
  String get greetingMorning => 'Dobré ráno';

  @override
  String get greetingAfternoon => 'Dobré odpoledne';

  @override
  String get greetingEvening => 'Dobrý večer';

  @override
  String greetingWithName(String greeting, String name) {
    return '$greeting, $name';
  }

  @override
  String get whatDoYouWantToKnow => 'Co chcete vědět?';

  @override
  String get askSuggestDecide => 'Co jsem dnes rozhodl?';

  @override
  String get askSuggestOwe => 'Co ještě dlužím lidem?';

  @override
  String get askSuggestNotice => 'Čeho si Omi všiml?';

  @override
  String get pastChats => 'Předchozí chaty';

  @override
  String get newChat => 'Nový chat';

  @override
  String get startFresh => 'Začít znovu';

  @override
  String get noPastChats => 'Tady se zobrazí vaše chaty s Omi.';

  @override
  String get deleteChatQuestion => 'Smazat tento chat?';

  @override
  String get deleteChatMessage => 'Z předchozích chatů zmizí natrvalo.';

  @override
  String get deleteChat => 'Smazat chat';

  @override
  String get appsAskWith => 'Ptejte se Omi s';

  @override
  String conversationsTodayCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count rozhovorů dnes.',
      one: '1 rozhovor dnes.',
      zero: 'Dnes žádné rozhovory.',
    );
    return '$_temp0';
  }

  @override
  String get meetingScreenshotsTitle => 'Co bylo na obrazovce';

  @override
  String get meetingScreenshotFallbackCaption => 'Snímek obrazovky z této schůzky';

  @override
  String get deleteMeetingScreenshotTitle => 'Smazat snímek obrazovky?';

  @override
  String get deleteMeetingScreenshotMessage =>
      'Snímek obrazovky bude odebrán z poznámky této schůzky. Tuto akci nelze vrátit.';

  @override
  String get conversationSummaryFailed => 'Shrnutí se nepodařilo';

  @override
  String get reconnectionsRecent => 'Opětovná připojení (posledních 7 dní)';

  @override
  String get failedConnections => 'Neúspěšná připojení';

  @override
  String get failedConnectionsRecent => 'Neúspěšná připojení (posledních 7 dní)';

  @override
  String diagnosticsCountSincePairing(int count) {
    return '$count od spárování';
  }

  @override
  String get peopleFilterLowConfidence => 'Nízká jistota';

  @override
  String get peopleFilterPinned => 'Připnuté';

  @override
  String peoplePinnedCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Připnuto: $count',
      one: '1 připnutá',
    );
    return '$_temp0';
  }

  @override
  String get confidenceConfirmed => 'Potvrzená';

  @override
  String get confidenceLikely => 'Pravděpodobná';

  @override
  String get confidenceUnverified => 'Neověřená';

  @override
  String confidenceMeterLabel(String level) {
    return 'Jistota: $level';
  }

  @override
  String confidenceReasonLabeled(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Označili jste $count×',
      one: 'Označili jste jednou',
    );
    return '$_temp0';
  }

  @override
  String confidenceReasonPicked(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Vybráno v $count návrzích',
      one: 'Vybráno v 1 návrhu',
    );
    return '$_temp0';
  }

  @override
  String confidenceReasonAutoConfirmed(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Potvrdili jste $count automatických označení',
      one: 'Potvrdili jste 1 automatické označení',
    );
    return '$_temp0';
  }

  @override
  String get confidenceReasonAutoOnly => 'Označeno automaticky, zatím nepotvrzeno';

  @override
  String get confidenceReasonNeverConfirmed => 'Nikdy nepotvrzeno';

  @override
  String get confidenceReasonCorrected => 'Přiřazení jste opravili';

  @override
  String get confidenceReasonVoiceReady => 'hlas uložen';

  @override
  String get confidenceReasonNeedsVoice => 'zatím chybí hlasový vzorek';

  @override
  String get confidenceReasonNotHeard => 'zatím neslyšeno';

  @override
  String get confidenceSheetTitle => 'Jistota';

  @override
  String confidenceSummaryConfirmed(String name) {
    return 'Omi rozpoznává hlas osoby $name a vy jste to potvrdili.';
  }

  @override
  String confidenceSummaryLikely(String name) {
    return 'Omi hlas osoby $name obvykle pozná, ale potvrdili jste ho jen několikrát.';
  }

  @override
  String confidenceSummaryUnverified(String name) {
    return 'Osobu $name zatím nemáte označenou ani potvrzenou, takže si Omi není jisté, zda zná jejich hlas.';
  }

  @override
  String get confidenceEvidenceHeader => 'Podklady';

  @override
  String evidenceManualLabels(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Označeno vámi v $count konverzacích',
      one: 'Označeno vámi v 1 konverzaci',
    );
    return '$_temp0';
  }

  @override
  String evidenceCardConfirms(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Ano u $count návrhů',
      one: 'Ano u 1 návrhu',
    );
    return '$_temp0';
  }

  @override
  String evidenceCardPicks(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Vybráno v $count návrzích',
      one: 'Vybráno v 1 návrhu',
    );
    return '$_temp0';
  }

  @override
  String evidenceAutoConfirmed(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Potvrdili jste $count automatických označení',
      one: 'Potvrdili jste 1 automatické označení',
    );
    return '$_temp0';
  }

  @override
  String evidenceAutoCorrected(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Změnili jste $count automatických označení na jinou osobu',
      one: 'Změnili jste 1 automatické označení na jinou osobu',
    );
    return '$_temp0';
  }

  @override
  String evidenceAutoUnconfirmed(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count automatických označení zatím nepotvrzeno',
      one: '1 automatické označení zatím nepotvrzeno',
    );
    return '$_temp0';
  }

  @override
  String get evidenceVoiceReady => 'Hlasový vzorek je připraven';

  @override
  String get evidenceNoVoice => 'Zatím žádný hlasový vzorek';

  @override
  String get evidenceNotHeard => 'Zatím neslyšeno v konverzaci';

  @override
  String get evidenceNothing => 'Zatím jste je neoznačili ani nepotvrdili';

  @override
  String get effectCountsALot => 'Hodně pomáhá';

  @override
  String get effectCounts => 'Pomáhá';

  @override
  String get effectCountsALittle => 'Trochu pomáhá';

  @override
  String get effectBarelyCounts => 'Skoro nepomáhá';

  @override
  String get effectCountsAgainst => 'Škodí';

  @override
  String get effectNeeded => 'Potřeba pro „Potvrzená“';

  @override
  String get confidenceToReachConfirmed => 'Jak dosáhnout stavu Potvrzená';

  @override
  String confidenceNextVoice(String name) {
    return 'Omi potřebuje také hlasový vzorek osoby $name. Označte ji se zapnutou funkcí „Pamatovat si hlasy“.';
  }

  @override
  String confidenceIsConfirmed(String name) {
    return '$name je ve stavu Potvrzená. Nemusíte dělat nic dalšího.';
  }

  @override
  String get confidenceFootnote =>
      'Vaše označení a potvrzení mají největší váhu. Automatická označení mají malou váhu, dokud je nepotvrdíte.';

  @override
  String get personWhyConfidence => 'Proč?';

  @override
  String pinPersonTitle(String name) {
    return 'Připnout osobu $name';
  }

  @override
  String get pinAction => 'Připnout';

  @override
  String get unpinAction => 'Odepnout';

  @override
  String personPinnedToast(String name) {
    return 'Osoba $name připnuta';
  }

  @override
  String personUnpinnedToast(String name) {
    return 'Osoba $name odepnuta';
  }

  @override
  String whyConfidenceMenu(String level) {
    return 'Proč $level?';
  }

  @override
  String deletePersonNamedTitle(String name) {
    return 'Smazat osobu $name?';
  }

  @override
  String deletePinnedPersonMessage(String name) {
    return 'Osoba $name je připnutá. Její hlasové vzorky se odstraní, Omi ji přestane rozpoznávat a v dřívějších přepisech se zobrazí jako nepojmenovaný mluvčí. Tuto akci nelze vrátit zpět.';
  }

  @override
  String deleteNamedPerson(String name) {
    return 'Smazat osobu $name';
  }

  @override
  String cleanUpUnsureCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Osoby, u kterých si Omi není jisté: $count',
      one: '1 osoba, u které si Omi není jisté',
    );
    return '$_temp0';
  }

  @override
  String get cleanUpBannerBody => 'Většinou špatně slyšená jména. Projděte je a odstraňte ta, která nejsou skutečná.';

  @override
  String get reviewAction => 'Zkontrolovat';

  @override
  String get cleanUpTitle => 'Vyčištění';

  @override
  String cleanUpLead(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          'Omi si není jisté u těchto osob ($count). Většinou jde o jména špatně slyšená z přepisů. Zrušte zaškrtnutí u těch, které chcete ponechat.',
      one: 'Omi si není jisté u této osoby. Zrušte zaškrtnutí, pokud ji chcete ponechat.',
    );
    return '$_temp0';
  }

  @override
  String get cleanUpPinnedNote => 'Připnuté osoby se do vyčištění nikdy nezahrnují.';

  @override
  String deletePeopleCountAction(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Smazat osoby ($count)',
      one: 'Smazat 1 osobu',
    );
    return '$_temp0';
  }

  @override
  String peopleDeletedToast(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Smazané osoby: $count',
      one: '1 osoba smazána',
    );
    return '$_temp0';
  }

  @override
  String get cleanUpNothingTitle => 'Není co čistit';

  @override
  String get cleanUpNothingMessage => 'Omi si teď není u nikoho nejisté.';

  @override
  String get selectAllSkipsPinned => 'Vybrat vše přeskočí připnuté osoby. Smažte je jednotlivě na jejich stránce.';

  @override
  String get pinnedNotSelectable => 'Připnuto, nelze vybrat';

  @override
  String get ignoredVoicesTitle => 'Ignorované hlasy';

  @override
  String get ignoredVoicesSubtitle => 'TV, podcasty a další hlasy, které jste označili jako „Není osoba“';

  @override
  String get ignoredVoicesEmpty => 'Žádné ignorované hlasy';

  @override
  String get restoreAction => 'Obnovit';

  @override
  String get voiceRestoredToast => 'Omi se na tento hlas může znovu zeptat';

  @override
  String get speakerTagPromptSomeoneElse => 'Někdo jiný…';

  @override
  String get speakerTagPromptNotAPerson => 'Není osoba';

  @override
  String get speakerTagPromptNotSureAction => 'Nevím';

  @override
  String get speakerTagPromptThatsMeAction => 'To jsem já';

  @override
  String get speakerTagPromptClosestVoices => 'Nejbližší hlasy';

  @override
  String get speakerTagPromptRecentPeople => 'Lidé, se kterými jste nedávno mluvili';

  @override
  String get voiceMatchClose => 'Blízká shoda';

  @override
  String get voiceMatchPossible => 'Možná shoda';

  @override
  String get voiceMatchWeak => 'Slabá shoda';

  @override
  String voiceMatchMeterLabel(String level) {
    return 'Shoda hlasu: $level';
  }

  @override
  String get speakerTagPromptHintIdentify => 'Vaše odpověď pomůže Omi příště poznat tento hlas.';

  @override
  String get speakerTagPromptHintOwner => 'Vaše odpověď označí pouze přehrané úryvky.';

  @override
  String speakerTagPromptSavedAs(String name) {
    return 'Uloženo jako $name';
  }

  @override
  String get speakerTagPromptSavedAsYou => 'Uloženo jako váš hlas';

  @override
  String get speakerTagPromptIgnoredNote => 'Omi se na tento hlas už nebude ptát';

  @override
  String speakerTagPromptLabeledToast(String name) {
    return 'Označeno jako $name';
  }

  @override
  String get speakerTagPromptLabeledYouToast => 'Označeno jako vy';

  @override
  String get speakerTagPromptNotAPersonToast => 'Označeno jako není osoba';

  @override
  String get speakerTagPromptRejectedToast => 'Označení odstraněno';

  @override
  String get whoIsItTitle => 'Kdo to je?';

  @override
  String get newPersonEllipsis => 'Nová osoba…';

  @override
  String addNamedPersonAction(String name) {
    return 'Přidat „$name“';
  }

  @override
  String get everyoneHeader => 'Všichni';

  @override
  String speakerSuggestionChip(String name) {
    return '$name?';
  }

  @override
  String get speakerSuggestionAppliesToSpeaker => 'Platí pro každý řádek tohoto mluvčího';

  @override
  String get collapseAction => 'Sbalit';

  @override
  String get speakerTagPromptNotMeAction => 'Nejsem to já';

  @override
  String confidenceNextLabels(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Označte je ještě v $count konverzacích.',
      one: 'Označte je ještě v 1 konverzaci.',
    );
    return '$_temp0';
  }

  @override
  String siriShortcutsSetupHint(String askPhrase, String questionPhrase) {
    return 'Zapněte Omi v Zkratkách → Siri. Řekněte „$askPhrase“ nebo „$questionPhrase“ a pak položte svou otázku.';
  }

  @override
  String siriShortcutsSearchHint(String searchPhrase) {
    return ' Můžete také říct „$searchPhrase for what I did today“.';
  }

  @override
  String get updateOmi => 'Aktualizovat Omi';

  @override
  String updateVersionReady(String version) {
    return 'Verze $version je připravena';
  }

  @override
  String updateReadyToast(String version) {
    return 'Omi $version je připraven';
  }

  @override
  String get updateAvailableTitle => 'Je k dispozici aktualizace';

  @override
  String get updateAvailableMessage => 'Nová verze Omi je připravená, s opravami a vylepšeními.';

  @override
  String get updateRequiredTitle => 'Vyžaduje se aktualizace';

  @override
  String get updateRequiredMessage =>
      'Tato verze Omi už není podporovaná. Aktualizujte ji, abyste mohli dál nahrávat a synchronizovat.';

  @override
  String get exportingAllData =>
      'Exportují se vaše data… Nechejte Omi otevřené; u velkých účtů to může trvat několik minut.';

  @override
  String transcriptSpeakerCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Mluvčí: $count',
      one: '1 mluvčí',
    );
    return '$_temp0';
  }

  @override
  String get autoRemoveSyncedCopiesTitle => 'Automaticky odstranit synchronizované kopie';

  @override
  String autoRemoveSyncedCopiesDays(int days) {
    return 'Synchronizované kopie se odstraní po $days dnech';
  }

  @override
  String autoRemoveSyncedCopiesDescription(int days) {
    return 'Odstraní místní kopie $days dní po synchronizaci. Cloudové kopie zůstávají zachovány.';
  }

  @override
  String speakerLabelLinesLabeled(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Označeno řádků: $count',
      one: 'Označen 1 řádek',
    );
    return '$_temp0';
  }

  @override
  String speakerLabelVoiceStatus(String state) {
    String _temp0 = intl.Intl.selectLogic(
      state,
      {
        'learned': 'Hlas naučen',
        'pending': 'Učení hlasu…',
        'disabled': 'Ukládání hlasu je vypnuté',
        'other': 'Hlas zatím není naučen',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerLabelVoiceDetail(String state, String name) {
    String _temp0 = intl.Intl.selectLogic(
      state,
      {
        'learned': 'Omi příště pozná osobu $name.',
        'pending': 'Potrvá to několik sekund.',
        'disabled': 'Zapněte v Nastavení ukládání hlasů, aby Omi mohl poznat osobu $name.',
        'other': 'Omi potřebuje více zřetelné řeči od osoby $name a bude to zkoušet dál.',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerLabelEarlierMatches(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Nalezen v dřívějších rozhovorech: $count',
      one: 'Nalezen v 1 dřívějším rozhovoru',
    );
    return '$_temp0';
  }

  @override
  String speakerLabelText(String part, String name) {
    String _temp0 = intl.Intl.selectLogic(
      part,
      {
        'likely': 'Pravděpodobně',
        'soundsLike': 'Zní jako $name',
        'notPerson': 'Není $name',
        'alsoTitle': 'Je to také $name?',
        'alsoBody': 'Omi našel stejný hlas v dřívějších rozhovorech.',
        'confirmed': 'Tento štítek jste potvrdili',
        'other': 'Zkontrolovat',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerLabelTalkTime(String duration) {
    return '$duration tohoto hlasu';
  }

  @override
  String get findDeviceNoneTitle => 'Nepodařilo se najít váš Omi';

  @override
  String get findDeviceNoneMessage => 'Zapněte ho a podržte ho u telefonu.';

  @override
  String get startupFailedDetails => 'Podrobnosti';

  @override
  String get couldNotLoadApiKeys => 'Klíče API se nepodařilo načíst.';

  @override
  String get speakerTagPromptNoAction => 'Ne…';

  @override
  String get diagnosticsRightNow => 'Právě teď';

  @override
  String get diagnosticsLast7Days => 'Posledních 7 dní';

  @override
  String get diagnosticsConnectedFor => 'Připojeno';

  @override
  String get diagnosticsVerdictReconnects => 'Znovu se připojuje samo';

  @override
  String diagnosticsVerdictReconnectsDetail(String duration) {
    return 'Krátké výpadky, pokaždé zpět asi za $duration';
  }

  @override
  String get diagnosticsVerdictNoDrops => 'Tento týden žádné výpadky';

  @override
  String get diagnosticsVerdictTrouble => 'Potíže s připojením';

  @override
  String diagnosticsVerdictTroubleDetail(int count) {
    return 'Neúspěšná připojení za posledních 24 hodin: $count';
  }

  @override
  String get diagnosticsDrops => 'Výpadky';

  @override
  String diagnosticsDropsPerHour(int count) {
    return 'asi $count za hodinu';
  }

  @override
  String get diagnosticsLongestGap => 'Nejdelší výpadek';

  @override
  String diagnosticsSincePairingSummary(int drops, int failed) {
    return 'Od spárování: $drops opětovných připojení, $failed neúspěšných připojení.';
  }

  @override
  String diagnosticsLastDuration(String duration) {
    return 'Posledních $duration';
  }

  @override
  String get chatReplyOffline => 'Nelze se připojit. Zkontrolujte připojení a zkuste to znovu.';

  @override
  String get chatReplyServerError => 'Něco se pokazilo na naší straně. Zkuste to prosím znovu.';

  @override
  String get chatReplyTimeout => 'Odpověď trvala příliš dlouho. Zkuste to prosím znovu.';

  @override
  String get chatReplyNotSignedIn => 'Nejste přihlášeni. Přihlaste se a zkuste to znovu.';

  @override
  String get chatAppsLoadFailed => 'Chatovací aplikace se nepodařilo načíst. Zkuste to prosím znovu.';

  @override
  String get assistantVoiceSettingsTitle => 'Hlas';

  @override
  String get assistantVoice => 'Hlas asistenta';

  @override
  String get voiceSharedAcrossDevices => 'Váš výběr hlasu je sdílen mezi mobilní a desktopovou aplikací.';

  @override
  String get readChatRepliesAloud => 'Číst odpovědi chatu nahlas';

  @override
  String get readChatRepliesAloudDescription => 'Mluví pouze tehdy, když to povolí \"Hlasová odpověď\".';

  @override
  String get voicePreviewSample => 'Ahoj, jsem Omi. Tohle je můj hlas.';

  @override
  String get peopleStatsIncomplete => 'Počty mohou být neúplné.';

  @override
  String get previousDay => 'Předchozí den';

  @override
  String get nextDay => 'Následující den';

  @override
  String noTasksOnDate(Object date) {
    return 'Žádné úkoly na $date';
  }

  @override
  String get reprocessingConversationProgress => 'Konverzace se znovu zpracovává…';

  @override
  String get conversationReprocessed => 'Konverzace aktualizována';

  @override
  String get loadingTranscript => 'Načítání přepisu…';

  @override
  String get transcriptLoadFailed => 'Přepis se nepodařilo načíst.';

  @override
  String get processingConversationProgress => 'Konverzace se zpracovává…';

  @override
  String get conversationProcessingFailedMessage => 'Tuto konverzaci se nepodařilo zpracovat.';

  @override
  String get waitForReprocessing => 'Počkejte na dokončení opětovného zpracování.';

  @override
  String get unnamedSpeakerLabel => 'Mluvčí';

  @override
  String get unresolvedSpeakersNotice => 'Označení mluvčích se napříč nahrávkami v této konverzaci nemusí shodovat.';

  @override
  String get unresolvedSpeakersTitle => 'O popiscích mluvčích';

  @override
  String get unresolvedSpeakersMessage =>
      'Omi nedokázalo napříč nahrávkami rozeznat ostatní hlasy. Klepnutím na popisek mluvčího pojmenujete, kdo mluví.';

  @override
  String get nameSpeakerTitle => 'Pojmenovat mluvčího';

  @override
  String get playbackPreparingAudio => 'Připravuje se zvuk…';

  @override
  String get playbackBackToCurrent => 'Zpět na aktuální';

  @override
  String get playbackAudioUnavailable => 'Zvuk není k dispozici';

  @override
  String get playbackAudioLoadFailed => 'Zvuk se nepodařilo načíst';

  @override
  String get playbackAudioNetworkFailed => 'Zkontrolujte připojení';

  @override
  String get dismiss => 'Skrýt';

  @override
  String get showOnLockScreen => 'Zobrazit na zamčené obrazovce';

  @override
  String get accountDeletionInProgressSignInAgain =>
      'Tento účet se maže. Přihlaste se jiným účtem, nebo počkejte několik minut a zkuste to znovu.';

  @override
  String get onboardingSetupTitle => 'Nastavujeme váš Omi';

  @override
  String get onboardingSetupSubtitle => 'Dejte Omi chvilku na přizpůsobení';

  @override
  String get onboardingSetupStepWorkspace => 'Připravujeme váš pracovní prostor';

  @override
  String get onboardingSetupStepLanguage => 'Ladíme přepis na váš jazyk';

  @override
  String get onboardingSetupStepMemory => 'Nastavujeme vaši paměť';

  @override
  String get onboardingSetupStepDevices => 'Připojujeme vaše zařízení';

  @override
  String get onboardingSetupStepPersonalize => 'Přizpůsobujeme váš zážitek';

  @override
  String get onboardingRatingPromptTitle => 'Líbí se vám Omi?';

  @override
  String get onboardingRatingPromptYes => 'Ano';

  @override
  String get onboardingRatingPromptNo => 'Ne';

  @override
  String get partialRecording => 'Částečná nahrávka';

  @override
  String get importTranscriptFiles => 'Soubory přepisů';

  @override
  String get importTranscriptFilesDescription => 'Vyberte přepisy SRT, VTT nebo TXT, nebo jejich ZIP';

  @override
  String get importTooManyAttempts => 'Právě probíhá příliš mnoho importů. Zkuste to později.';

  @override
  String get importFileTooLarge => 'Tento soubor je příliš velký na import.';

  @override
  String get importUnsupportedFileType => 'Tento typ souboru nelze importovat.';

  @override
  String get reviewTitle => 'Kontrola';

  @override
  String get reviewEntryTitle => 'Otázky pro vás';

  @override
  String reviewRemaining(int count) {
    return 'Zbývá $count';
  }

  @override
  String get reviewQuestionSpeaker => 'Kdo to řekl?';

  @override
  String reviewQuestionSamePerson(String name) {
    return 'Je to stejná osoba jako „$name“?';
  }

  @override
  String get reviewSpellingContext => 'Kontext konverzace';

  @override
  String get reviewQuestionSpelling => 'Jak se to píše?';

  @override
  String get reviewPlayClip => 'Přehrát úryvek';

  @override
  String get reviewStopClip => 'Zastavit úryvek';

  @override
  String get reviewOpenDetailsHint => 'Otevře podrobnosti';

  @override
  String get reviewAnswerMe => 'Já';

  @override
  String get reviewAnswerOther => 'Jiné';

  @override
  String get reviewAddTask => 'Přidat úkol';

  @override
  String get reviewAnswerFailed => 'Odpověď se nepodařilo uložit. Zkuste to znovu.';

  @override
  String reviewAnswersConversations(int count) {
    return 'Tato odpověď označí konverzace: $count';
  }

  @override
  String get reviewUnknownSpeaker => 'Neznámý mluvčí';

  @override
  String get reviewNewPersonName => 'Jejich jméno';

  @override
  String get reviewSomeoneElse => 'Někdo jiný…';

  @override
  String get reviewConfirm => 'Potvrdit';

  @override
  String reviewConfirmPerson(String name) {
    return 'Potvrdit: $name';
  }

  @override
  String get reviewNotSure => 'Nevím jistě';

  @override
  String get reviewOpenConversation => 'Konverzace';

  @override
  String get reviewTaskField => 'Úkol';

  @override
  String get reviewDue => 'Termín';

  @override
  String get reviewNoDate => 'Žádný';

  @override
  String get reviewProject => 'Projekt';

  @override
  String get reviewReasonAlreadyDone => 'Už hotovo';

  @override
  String get reviewReasonNotMine => 'Není můj';

  @override
  String get reviewReasonNotUseful => 'Není užitečné';

  @override
  String get reviewYesMerge => 'Ano, sloučit';

  @override
  String reviewConversationCount(int count) {
    return 'Konverzace: $count';
  }

  @override
  String get reviewSpellingCustom => 'Zadat ručně';

  @override
  String get reviewLoadFailed => 'Vaše otázky se nepodařilo načíst.';

  @override
  String get reviewCaughtUpTitle => 'Není na co odpovídat';

  @override
  String get reviewCaughtUpBody => 'Omi se zde zeptá, jen když vás bude potřebovat.';

  @override
  String get reviewRecentChanges => 'Nedávné změny';

  @override
  String get reviewChangeAfter => 'Po';

  @override
  String get reviewChangeBefore => 'Před';

  @override
  String get reviewChangeRemoved => 'Odebráno z aktivního seznamu';

  @override
  String get reviewChangesIntro => 'Co Omi změnilo samo za posledních 30 dní. Vraťte zpět vše, co vypadá špatně.';

  @override
  String get reviewChangeUndone => 'Vráceno zpět. Omi to samo znovu neudělá.';

  @override
  String get reviewChangeFailed => 'Tuto změnu se nepodařilo aktualizovat. Zkuste to znovu.';

  @override
  String get reviewChangesLoadFailed => 'Nedávné změny se nepodařilo načíst.';

  @override
  String get reviewNoChangesTitle => 'Zatím žádné změny';

  @override
  String get reviewNoChangesBody => 'Až Omi uklidí vaše poznámky, změny se objeví zde.';

  @override
  String get reviewChangesSectionTerms => 'Jména a pojmy';

  @override
  String get reviewChangesSectionTitles => 'Názvy a shrnutí';

  @override
  String get reviewChangesSectionOther => 'Další změny';

  @override
  String get reviewChangeUndoAll => 'Vrátit vše';

  @override
  String get reviewChangeViewConversation => 'Zobrazit konverzaci';

  @override
  String reviewChangesUndoPartial(int failed, int total) {
    return 'Nepodařilo se vrátit $failed z $total. Zkuste to znovu.';
  }

  @override
  String get reviewShowMore => 'Zobrazit více';

  @override
  String get entityKeptCurrent => 'Udržuje aktuální Omi';

  @override
  String get entityNotRight => 'Není to správně?';

  @override
  String get entityCorrectionTitle => 'Co není správně?';

  @override
  String get entityCorrectionHint => 'Řekněte Omi, co opravit';

  @override
  String get entityCorrectionSaved => 'Díky. Omi to opraví.';

  @override
  String get entityCorrectionFailed => 'Opravu se nepodařilo odeslat. Zkuste to znovu.';

  @override
  String get entityLoadFailed => 'Tuto stránku se nepodařilo načíst.';

  @override
  String get entityProject => 'Projekt';

  @override
  String get entityProjects => 'Projekty';

  @override
  String get entityDecisions => 'Rozhodnutí';

  @override
  String get entityOpenTasks => 'Otevřené úkoly';

  @override
  String get entityOpenThreads => 'Otevřená témata';

  @override
  String entityWaitingOn(String name) {
    return 'Čeká se na: $name';
  }

  @override
  String entityDue(String date) {
    return 'Termín: $date';
  }

  @override
  String get entityWhatOmiKnows => 'Co Omi ví';

  @override
  String get entityRecentConversations => 'Nedávné konverzace';

  @override
  String get tasksNoProject => 'Bez projektu';

  @override
  String get tasksGroupByProject => 'Seskupit podle projektu';

  @override
  String get tasksGroupByDate => 'Seskupit podle data';

  @override
  String get dreamReportTitle => 'Zpráva Dream';

  @override
  String get dreamReportLiveBanner =>
      'Dream tyto změny provádí sám. Libovolnou z nich můžete vrátit v Nedávných změnách.';

  @override
  String get dreamReportRunNow => 'Spustit hned';

  @override
  String get dreamReportRunLimit => 'Dnes už nezbývají žádná ruční spuštění';

  @override
  String get dreamReportRunInProgress => 'Průchod už běží. Zkuste to znovu za minutu.';

  @override
  String get dreamReportRunFailed => 'Dream se nepodařilo spustit. Zkuste to znovu.';

  @override
  String get dreamReportIdle => 'Zatím není co nového zkontrolovat.';

  @override
  String get dreamReportLoadFailed => 'Zprávu Dream se nepodařilo načíst.';

  @override
  String get dreamReportEmptyTitle => 'Zatím žádné průchody';

  @override
  String get dreamReportEmptyBody =>
      'Dream spustí průchod na pozadí, jakmile se nahromadí nová aktivita, nebo vždy, když klepnete na Spustit nyní.';

  @override
  String get dreamReportScheduled => 'Naplánováno';

  @override
  String get dreamReportManual => 'Ručně';

  @override
  String dreamReportFailed(String error) {
    return 'Selhalo ($error)';
  }

  @override
  String get dreamReportTimedOut => 'Zastaveno na časovém limitu';

  @override
  String get dreamReportNothingFound => 'Není co opravovat';

  @override
  String get dreamReportWouldFix => 'Opravil by';

  @override
  String get dreamReportFixed => 'Opraveno';

  @override
  String get dreamReportWouldAsk => 'Zeptal by se vás';

  @override
  String get dreamReportWouldSuggestTasks => 'Navrhl by úkoly';

  @override
  String get dreamReportLearnedWords => 'Naučená slova';

  @override
  String get dreamReportDeletedItem => 'Smazaná položka';

  @override
  String dreamReportRunsLeft(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Dnes zbývá $count ručních spuštění',
      one: 'Dnes zbývá 1 ruční spuštění',
    );
    return '$_temp0';
  }

  @override
  String dreamReportFound(int fixes, int asks) {
    String _temp0 = intl.Intl.pluralLogic(
      fixes,
      locale: localeName,
      other: '$fixes oprav',
      one: '1 oprava',
    );
    String _temp1 = intl.Intl.pluralLogic(
      asks,
      locale: localeName,
      other: '$asks návrhů',
      one: '1 návrh',
    );
    return '$_temp0 · $_temp1';
  }

  @override
  String get speakerTagPromptExcerptSaved => 'Odpověď uložena pro tento úryvek.';

  @override
  String get pinPersonDescription => 'Připnuté osoby zůstávají nahoře v seznamu Lidé a Vyčištění je neodstraní.';

  @override
  String get chatAppsProblemFailed => 'Něco se pokazilo. Zkus to znovu.';

  @override
  String chatAppsIsConnected(String app) {
    return '$app je připojeno';
  }

  @override
  String get chatAppsRefreshFailed => 'Obnovení se nezdařilo. Zobrazujeme poslední známá data.';

  @override
  String chatAppsReadOnlyBanner(String app) {
    return 'Jen pro čtení. Omi odpovídej v $app.';
  }

  @override
  String get chatAppsWaitlistConfirmed => 'Díky. Až bude WhatsApp připraven, objeví se tady.';

  @override
  String get chatAppsUseTelegramForNow => 'Zatím použít Telegram';

  @override
  String chatAppsCouldNotOpen(String app) {
    return 'Aplikaci $app se nepodařilo otevřít. Zkontroluj, že je nainstalovaná, a zkus to znovu.';
  }

  @override
  String get chatAppsTryPromise => 'Co jsem včera slíbil Samovi?';

  @override
  String get chatAppsDoesSave => 'Ukládá vzpomínky a spravuje tvoje úkoly';

  @override
  String get chatAppsOnTheList => 'Na seznamu';

  @override
  String get chatAppsNoChatsTitle => 'Zatím žádné chaty';

  @override
  String chatAppsInChannel(String app) {
    return 'V $app';
  }

  @override
  String get chatAppsConnectTelegramMessage => 'Omi otevře Telegram se soukromým odkazem, který je jen pro tebe.';

  @override
  String get chatAppsOpenMessages => 'Otevřít Zprávy';

  @override
  String chatAppsDisconnectTitle(String app) {
    return 'Odpojit $app?';
  }

  @override
  String get chatAppsPrivateMemoriesSubtitle =>
      'Zdraví, peníze a vše, co jsi označil jako soukromé, zůstává mimo chatovací aplikace.';

  @override
  String get chatAppsConnectIMessageMessage =>
      'Pošli Omi jednu zprávu z čísla, které chceš používat. Kód v ní propojí toto číslo s tvým účtem.';

  @override
  String get chatAppsWhatsAppMessage =>
      'Pracujeme na tom, aby Omi fungoval i ve WhatsAppu. Až bude hotovo, objeví se tady.';

  @override
  String chatAppsNoChatsMessage(String app) {
    return 'Chaty, které s Omi vedeš v $app, se zobrazí tady.';
  }

  @override
  String get chatAppsViewChats => 'Zobrazit chaty';

  @override
  String chatAppsDisconnectMessage(String app) {
    return 'Omi přestane odpovídat v $app a smaže historii chatu, kterou pro něj uchovává. Zprávy, které už v $app jsou, tam zůstanou.';
  }

  @override
  String chatAppsReadOnlyFooter(String app) {
    return 'Tyto chaty jsou tady jen pro čtení. Odpovídej v $app.';
  }

  @override
  String get chatAppsAddToContacts => 'Přidat Omi do Kontaktů';

  @override
  String get chatAppsProPerkContext => 'Omi si pamatuje kontext napříč všemi aplikacemi';

  @override
  String get chatAppsWhatsAppMeantime => 'Telegram a iMessage fungují už dnes, se stejnými vzpomínkami a úkoly.';

  @override
  String get chatAppsComingLater => 'Později';

  @override
  String get chatAppsProblemRateLimited => 'Příliš mnoho pokusů. Počkej minutu a zkus to znovu.';

  @override
  String get chatAppsMessage => 'Zpráva';

  @override
  String chatAppsOpenApp(String app) {
    return 'Otevřít $app';
  }

  @override
  String get chatAppsTelegramSubtitle => 'Nastavení na dvě klepnutí';

  @override
  String get chatAppsLoadFailedTitle => 'Chatovací aplikace se nepodařilo načíst';

  @override
  String get chatAppsInsights => 'Postřehy od Omi';

  @override
  String chatAppsShowInAppOff(String app) {
    return 'Vypnuto: vidíš je jen v $app.';
  }

  @override
  String get chatAppsProPerkText => 'Piš Omi z Telegramu a iMessage';

  @override
  String get chatAppsVoiceNotesSubtitle => 'Pošli hlasovou zprávu a Omi na ni odpoví.';

  @override
  String get chatAppsPartOfPro => 'Chatovací aplikace jsou součástí Omi Pro';

  @override
  String get chatAppsMessagesApp => 'Zprávy';

  @override
  String get chatAppsTelegramOtherDevice => 'Telegram na jiném zařízení?';

  @override
  String get chatAppsHeroMessage =>
      'Ptej se na svůj den, ukládej vzpomínky a spravuj úkoly z Telegramu nebo iMessage. Tvoje chaty zůstávají v aplikaci, kterou používáš, a Omi si pamatuje, o čem jste mluvili, všude.';

  @override
  String get chatAppsTryRemind => 'Připomeň mi, že mám v neděli zavolat mamce';

  @override
  String get chatAppsChannelsTitle => 'Chatovací aplikace';

  @override
  String get chatAppsDoesAnswer => 'Odpovídá na otázky o tvých konverzacích a vzpomínkách';

  @override
  String chatAppsChannelChats(String app) {
    return 'Chaty v $app';
  }

  @override
  String get chatAppsIncludedWithPro => 'V CENĚ OMI PRO';

  @override
  String get chatAppsLink => 'Odkaz';

  @override
  String get chatAppsNeverMessagesOthers => 'Nikdy za tebe nepíše jiným lidem';

  @override
  String get chatAppsNotConnectedTitle => 'Nepřipojeno';

  @override
  String get chatAppsTelegramPrivacyNote =>
      'Tvoje chaty s Omi ukládá také Telegram. Omi odpovídá jen tobě, nikdy jiným lidem, a můžeš ho kdykoli odpojit.';

  @override
  String get chatAppsProblemOffline => 'Jsi offline. Zkontroluj připojení a zkus to znovu.';

  @override
  String get chatAppsIMessageSubtitle => 'Piš Omi ze svého telefonního čísla';

  @override
  String get chatAppsPrivateMemories => 'Nechat soukromé vzpomínky v aplikaci';

  @override
  String get chatAppsConnectTelegramTitle => 'Připojit Telegram';

  @override
  String get chatAppsInsightsSubtitle => 'Nech Omi, ať ti tady pošle shrnutí nebo postřeh.';

  @override
  String get chatAppsTelegramWaiting => 'Čekáme, až v Telegramu klepneš na Spustit…';

  @override
  String get chatAppsEntrySubtitle => 'Mluv s Omi v aplikacích, které používáš každý den.';

  @override
  String chatAppsConnectedAs(String handle) {
    return 'Připojeno jako $handle';
  }

  @override
  String get chatAppsProPerkSave => 'Ukládej vzpomínky a spravuj úkoly přímo z chatu';

  @override
  String get chatAppsConnectIMessageTitle => 'Napiš Omi pro připojení';

  @override
  String get chatAppsWaitingMessage =>
      'Pošli zprávu v aplikaci Zprávy. Tato obrazovka se aktualizuje, jakmile ji Omi dostane.';

  @override
  String get chatAppsShowInApp => 'Zobrazovat tyto chaty v aplikaci Omi';

  @override
  String get chatAppsCodeExpiredMessage => 'Získej nový kód a pošli ho ze Zpráv.';

  @override
  String get chatAppsNoMessages => 'Žádné zprávy';

  @override
  String get chatAppsHeroTitle => 'Chatuj s Omi tam, kde už chatuješ';

  @override
  String get chatAppsEntryRowSubtitle => 'Telegram, iMessage a další';

  @override
  String chatAppsCodeExpiresIn(String time) {
    return 'Kód vyprší za $time';
  }

  @override
  String get chatAppsNotConnectedMessage => 'Tato chatovací aplikace byla odpojena.';

  @override
  String get chatAppsRepliesOnlyNote => 'Omi odpovídá jen tobě. Nikdy nepíše první.';

  @override
  String chatAppsDisconnectFooter(String app) {
    return 'Odpojením se smaže historie, kterou Omi uchovává pro $app.';
  }

  @override
  String chatAppsReplyThereAnytime(String app) {
    return 'Piš Omi v aplikaci $app kdykoli.';
  }

  @override
  String get chatAppsTryAsking => 'Zkus se zeptat';

  @override
  String get chatAppsTelegramStepReturn => 'Vrať se sem. Potvrdíme, že to vyšlo.';

  @override
  String get chatAppsDoesFiles => 'Posílá a přijímá soubory, fotky a hlasové zprávy';

  @override
  String get chatAppsTryWeek => 'Shrň můj týden do tří řádků';

  @override
  String chatAppsChannelFooter(String app) {
    return 'Tvoje chaty z $app zůstávají v $app. Omi přesto ví, o čem jste mluvili v aplikaci i v tvých dalších chatovacích aplikacích.';
  }

  @override
  String get chatAppsWhatsAppTitle => 'WhatsApp už brzy';

  @override
  String get chatAppsCodeExpiredTitle => 'Platnost kódu vypršela';

  @override
  String get chatAppsProblemUnavailable => 'Chatovací aplikace zatím nejsou pro tvůj účet dostupné.';

  @override
  String get chatAppsWhatOmiDoes => 'Co Omi dělá v chatovacích aplikacích';

  @override
  String get chatAppsVoiceNotes => 'Hlasové zprávy';

  @override
  String get chatAppsNotAvailableYet => 'Zatím není k dispozici';

  @override
  String get chatAppsOpenMessagesAgain => 'Znovu otevřít Zprávy';

  @override
  String chatAppsConnectedOn(String date) {
    return 'Připojeno $date';
  }

  @override
  String get chatAppsWaitingTitle => 'Čekáme na tvoji zprávu';

  @override
  String get chatAppsEntryTitle => 'Chatuj s Omi';

  @override
  String get chatAppsTelegramStepOpen => 'Klepni níže na Otevřít Telegram';

  @override
  String get chatAppsShowInAppOn => 'Zapnuto: zobrazí se v aplikaci Omi jako chaty jen pro čtení.';

  @override
  String chatAppsDisconnectChannel(String app) {
    return 'Odpojit $app';
  }

  @override
  String get chatAppsTelegramStepStart => 'V chatu s Omi klepni na Spustit';

  @override
  String get chatAppsLocked => 'Vyžaduje Omi Pro';

  @override
  String chatAppsIMessageBody(String code) {
    return 'Ahoj Omi, kód propojení $code';
  }

  @override
  String chatAppsChatIn(String app) {
    return 'Chat v $app';
  }

  @override
  String get chatAppsContactsApp => 'Kontakty';

  @override
  String get chatAppsCodeNote => 'Kód funguje jednou a platnost mu vyprší za 10 minut.';

  @override
  String get chatAppsMoreComing => 'Další aplikace přijdou.';

  @override
  String get chatAppsInTheMeantime => 'Zatím';

  @override
  String get chatAppsGetNewCode => 'Získat nový kód';

  @override
  String get chatAppsNotifyMe => 'Dej mi vědět';

  @override
  String get chatAppsPrefilled => 'Předvyplněno';

  @override
  String chatAppsTextThisTo(String address) {
    return 'Neotevřelo se to? Pošli tohle na $address';
  }

  @override
  String get chatAppsLinkExpired => 'Platnost odkazu vypršela. Klepni na Otevřít Telegram pro nový.';

  @override
  String chatAppsIMessageTo(String address) {
    return 'Komu: Omi · $address';
  }

  @override
  String get chatAppsOmiPro => 'OMI PRO';

  @override
  String reviewProposalCloseTask(String task) {
    return 'Označit „$task“ jako hotové?';
  }

  @override
  String reviewProposalRetireTask(String task) {
    return 'Odstranit úkol „$task“?';
  }

  @override
  String reviewProposalMergePeople(String name, String other) {
    return 'Je „$name“ stejná osoba jako „$other“?';
  }

  @override
  String get reviewProposalMergeMemories => 'Sloučit dvě duplicitní vzpomínky?';

  @override
  String get reviewProposalMemory => 'Aktualizovat tuto vzpomínku?';

  @override
  String reviewProposalEntitySummary(String name) {
    return 'Aktualizovat shrnutí pro „$name“?';
  }

  @override
  String get reviewProposalGeneric => 'Použít tuto navrženou opravu?';

  @override
  String get reviewProposalApply => 'Použít';

  @override
  String get reviewProposalSuggested => 'Navrženo';

  @override
  String get reviewQuestionOutOfDate => 'Tato otázka je zastaralá, takže se nic nezměnilo.';

  @override
  String get reviewProposalConflict => 'Od návrhu Dream se to změnilo, takže se nic nepoužilo.';

  @override
  String itemLinkListTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count položek',
      one: '1 položka',
      zero: 'Žádné položky',
    );
    return '$_temp0';
  }

  @override
  String get paywallRecommended => 'Doporučeno';

  @override
  String get paywallNoPlans => 'Plans aren\'t available right now. Try again in a minute.';

  @override
  String get paywallOtherPlans => 'Zobrazit všechny plány';

  @override
  String get paywallComparePlans => 'Zobrazit tarify';

  @override
  String get paywallYourPlan => 'Váš plán';

  @override
  String get paywallNotNow => 'Teď ne';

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
  String get firstCaptureOmi => 'Mám Omi';

  @override
  String get firstCapturePhone => 'This Phone';

  @override
  String get firstCaptureWatch => 'Apple Watch';

  @override
  String get firstCaptureConnectTitle => 'Připojte svůj Omi';

  @override
  String get firstCaptureConnectDescription => 'Spárujte Omi a bude nahrávat vaše konverzace hands-free po celý den.';

  @override
  String get firstCaptureConnect => 'Připojit můj Omi';

  @override
  String get firstCaptureNoDevice => 'Ještě nemám Omi';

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
      'Zkontrolujte, že je váš Omi nabitý a že jeho kontrolka svítí červeně. Držte ho blízko telefonu a zkuste to znovu.';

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
  String get paywallOutlineHeadline => 'Už vám neunikne ani slovo.';

  @override
  String billingRecurringPrice(String price, String interval) {
    String _temp0 = intl.Intl.selectLogic(
      interval,
      {
        'year': '/rok',
        'other': '/měsíc',
      },
    );
    return '$price$_temp0';
  }

  @override
  String billingTrialPrice(int days, String price, String interval) {
    String _temp0 = intl.Intl.selectLogic(
      interval,
      {
        'year': '/rok',
        'other': '/měsíc',
      },
    );
    return '$days dní zdarma, poté $price$_temp0';
  }

  @override
  String get paywallTrialBrand => 'Omi Pro';

  @override
  String get paywallPhoneCallsHeadline => 'Nahrávejte své telefonní hovory s Omi';

  @override
  String get paywallTrialHeadline => 'Takto funguje vaše bezplatná zkušební verze.';

  @override
  String get paywallTrialSlideSummariesTitle => 'Neomezené souhrny, vždy přístupné s Pro';

  @override
  String get paywallTrialSlideSummariesBody =>
      'Každá konverzace se stane přehledným souhrnem s dalšími kroky, takže nic neunikne.';

  @override
  String get paywallTrialSlideTranscriptionTitle => 'Nejlepší transkripce ve své třídě';

  @override
  String get paywallTrialChipDetails => 'Zachytí více detailů';

  @override
  String get paywallTrialChipSpeakers => 'Rozpozná mluvčí';

  @override
  String get paywallTrialChipNoise => 'Funguje v hlučných místnostech';

  @override
  String get paywallTrialChipAccents => 'Zvládá akcenty';

  @override
  String get paywallTrialChipJargon => 'Zná váš žargon a jména';

  @override
  String get paywallTrialSlideSpeakersTitle => 'Jména mluvčích, detekována automaticky';

  @override
  String get paywallTrialSlideAskTitle => '1 000 otázek měsíčně napříč všemi konverzacemi';

  @override
  String get paywallTrialBubbleFollowUp => 'Navrhněte následný e-mail z této schůzky.';

  @override
  String get paywallTrialBubbleConflicts => 'Nějaké rozpory s tím, co řekl John v úterý?';

  @override
  String get paywallTrialBubbleBlockers => 'Najděte cokoli, co by nás mohlo zpomalit.';

  @override
  String get paywallTrialSlideAppsTitle => 'Funguje s vašimi oblíbenými aplikacemi';

  @override
  String get paywallTrialTodayTitle => 'Dnes';

  @override
  String get paywallTrialTodayBody => 'Vše v Pro je odemčeno.';

  @override
  String paywallTrialFreeDaysTitle(int days) {
    return '+ $days dní zdarma';
  }

  @override
  String paywallTrialFreeDaysBody(int days) {
    return '$days dní Omi Pro, na nás.';
  }

  @override
  String paywallTrialInDaysTitle(int days) {
    return 'Za $days dní';
  }

  @override
  String get paywallTrialEndsBody => 'Zkušební verze končí. Budete účtováni, pokud nezrušíte.';

  @override
  String get paywallTrialFeatureModels => 'Nejnovější modely AI';

  @override
  String get paywallTrialProofLabel => 'Co říkají lidé';

  @override
  String get paywallTrialFeatureAsk => '1 000 otázek pro Omi měsíčně';

  @override
  String get paywallTrialBilledMonthly => 'Účtováno měsíčně';

  @override
  String get paywallTrialBilledYearly => 'Účtováno ročně';

  @override
  String paywallTrialCta(String price) {
    return 'Začněte za $price';
  }

  @override
  String get paywallTrialCodeHint => 'Máte kód Omi Pro? Zadejte ho na další obrazovce.';

  @override
  String get paywallTrialCancelNote => 'Zrušte kdykoli. Žádné poplatky, žádné sankce.';

  @override
  String get paywallMonthlyFallbackTitle => 'Celý rok je zatím moc?';

  @override
  String paywallMonthlyFallbackTrialBody(int days, String price) {
    return 'Začněte s měsíčním plánem. Stejných $days dní zdarma, poté $price měsíčně. Zrušte kdykoli.';
  }

  @override
  String get paywallMonthlyFallbackTrialCta => 'Vyzkoušet měsíční zdarma';

  @override
  String paywallTrialStarted(int days) {
    return 'Vaše ${days}denní bezplatná zkušební verze Omi Pro byla spuštěna.';
  }

  @override
  String get paywallCancelAnytime => 'Zrušte kdykoli.';

  @override
  String get connectAnAgent => 'Připojit agenta';

  @override
  String syncCardSyncingAmount(String amount) {
    return 'Synchronizace $amount zvuku';
  }

  @override
  String get syncCardSyncingTitle => 'Synchronizace nahrávek';

  @override
  String syncStepDownloadingAmount(String done, String total) {
    return 'Stahování z Omi · $done z $total';
  }

  @override
  String syncStepUploadingAmount(String done, String total) {
    return 'Nahrávání · $done z $total';
  }

  @override
  String syncCardReadyAmount(String amount) {
    return '$amount připraveno k synchronizaci';
  }

  @override
  String get syncDetailsTitle => 'Podrobnosti synchronizace';

  @override
  String get syncDetailsRightNow => 'Právě teď';

  @override
  String get syncDetailsYourOmi => 'Váš Omi';

  @override
  String get syncDetailsTransferSpeed => 'Rychlost přenosu';

  @override
  String get syncDetailsWaitingOnOmi => 'Čeká na Omi';

  @override
  String get syncDetailsWaitingOnPhone => 'Čeká v tomto telefonu';

  @override
  String get syncDetailsTranscribing => 'Přepisuje se';

  @override
  String get syncDetailsAudioFiles => 'Zvukové soubory';

  @override
  String get syncDetailsUploadedFilesAwaitingResults => 'Nahrané soubory čekající na výsledky';

  @override
  String get syncDetailsCopy => 'Zkopírovat podrobnosti pro podporu';

  @override
  String get chatAppsChannelPlanRequired => 'K dispozici v Omi Pro';

  @override
  String chatAppsAtCapacity(String app) {
    return '$app je plně obsazen';
  }

  @override
  String get chatAppsJoinWaitlist => 'Připojit se k čekací listině';

  @override
  String get chatAppsOnWaitlist => 'Jste na čekací listině';

  @override
  String get chatAppsWaitlistJoined => 'Jste na čekací listině. Dáme vám vědět, až bude místo.';

  @override
  String onboardingActCongratsTitle(String name) {
    return 'Vše je připraveno, $name';
  }

  @override
  String get onboardingActDemoSummary =>
      'Oběd se Sam, která se v červnu stěhuje do Lisabonu. Chcete do pátku poslat týmu prezentaci a cestou domů koupit mléko.';

  @override
  String get onboardingActDemoTask1 => 'Poslat prezentaci týmu do pátku';

  @override
  String get onboardingActDemoTask2 => 'Koupit cestou domů mléko';

  @override
  String get onboardingActDemoTitle => 'Oběd se Sam';

  @override
  String get onboardingActDictateBody => 'Řekněte to po svém. Zbytek zařídí Omi.';

  @override
  String get onboardingActDictateBodyOmi => 'Prostě mluvte. Vaše Omi poslouchá.';

  @override
  String get onboardingActDictateExample =>
      'Právě jsem obědval se Sam, v červnu se stěhuje do Lisabonu! Připomeň mi poslat prezentaci týmu do pátku a koupit cestou domů mléko.';

  @override
  String get onboardingActDictateHint => 'Až budete hotovi, klepněte na fajfku';

  @override
  String get onboardingActDictateTitle => 'Řekněte Omi o svém dni';

  @override
  String get onboardingActIntro => 'Vyzkoušejme Omi.';

  @override
  String get onboardingActJustNow => 'Právě teď';

  @override
  String get onboardingActMicAllow => 'Povolit mikrofon';

  @override
  String get onboardingActMicBody => 'Aby vás Omi slyšel, když na něj mluvíte.';

  @override
  String get onboardingActMicFallbackBody => 'Omi zatím neposílá zvuk. Zatím použijte telefon.';

  @override
  String get onboardingActMicTitle => 'Omi potřebuje mikrofon';

  @override
  String get onboardingActNoAudioOmi => 'Omi neslyšíme. Zkontrolujte, že je zapnuté a blízko.';

  @override
  String get onboardingActNoAudioPhone => 'Zatím vás neslyšíme. Zkuste mluvit trochu hlasitěji.';

  @override
  String get onboardingActNotesLabel => 'Váš den ve zkratce';

  @override
  String get onboardingActPhoneMic => 'Mikrofon telefonu';

  @override
  String get onboardingActRateTitle => 'Líbí se vám zatím Omi?';

  @override
  String get onboardingActRemembers => 'Omi si to pamatuje, abyste nemuseli vy';

  @override
  String get onboardingActSavedToTasks => 'Uloženo do vašich úkolů';

  @override
  String get onboardingActTasksLabel => 'Omi zachytil vaše úkoly';

  @override
  String get onboardingActWriting => 'Shrnujeme…';

  @override
  String get onboardingActYourWords => 'Tohle jste řekli';

  @override
  String get onboardingConnectOmi => 'Připojte Omi';

  @override
  String get onboardingConnectTapToConnect => 'Klepnutím na Omi se připojíte.';

  @override
  String get waitingRoomTitle => 'Na začátek potřebujete Omi';

  @override
  String get waitingRoomBody => 'Je to malý přívěsek, který nosíte. Mění vaše rozhovory na souhrny a úkoly.';

  @override
  String get waitingRoomOrderedTitle => 'Váš Omi je na cestě';

  @override
  String get waitingRoomOrderedBody => 'Až dorazí, vraťte se sem a připojte ho. Zabere to asi minutu.';

  @override
  String get waitingRoomArrived => 'Můj Omi dorazil';

  @override
  String get waitingRoomStepOrdered => 'Objednáno';

  @override
  String get waitingRoomTrackOrder => 'Sledovat objednávku';

  @override
  String get waitingRoomTrackOrderDetail => 'Přihlaste se e-mailem použitým při objednávce';

  @override
  String get onboardingNoOmiYet => 'Ještě nemáte Omi?';

  @override
  String get onboardingOmiNotOrdered => 'Ještě není objednaný';

  @override
  String get onboardingOmiOrdered => 'Už je objednaný';

  @override
  String get onboardingPermissionTapToFix => 'Klepnutím opravíte';

  @override
  String get onTheWayTitle => 'Na cestě';

  @override
  String get onTheWayAlmostReady => 'Téměř hotovo';

  @override
  String onTheWayRecordingCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Nahrávek: $count',
      one: '1 nahrávka',
    );
    return '$_temp0';
  }

  @override
  String get activityEmpty => 'Zatím žádná aktivita';

  @override
  String get activityNewSemantics => 'Aktivita, nové položky';

  @override
  String get activityLoadFailed => 'Nepodařilo se načíst celou vaši aktivitu';

  @override
  String get activityNewItem => 'Nové';

  @override
  String get activityNeedsAttention => 'Vyžaduje pozornost';

  @override
  String get activityRetryAll => 'Zkusit vše znovu';

  @override
  String get activityAttentionStorageUnknownTitle => 'Úložiště se nepodařilo zkontrolovat';

  @override
  String get activityAttentionStorageSubtitle => 'Nahrávky pozastaveny';

  @override
  String get activityAttentionUploadStalledTitle => 'Odesílání pozastaveno';

  @override
  String activityAttentionUploadRecordings(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Čeká $count nahrávek',
      one: 'Čeká 1 nahrávka',
    );
    return '$_temp0';
  }

  @override
  String get attentionRerunNotes => 'Znovu vytvořit poznámky';

  @override
  String get attentionSummaryFailed => 'Tuto konverzaci se nepodařilo shrnout';

  @override
  String get activityAttentionSemantics => 'Aktivita, vyžaduje pozornost';

  @override
  String connectAgentLastUsed(String time) {
    return 'Naposledy použito $time';
  }

  @override
  String get connectAgentDevelopers => 'MCP a API klíče pro vývojáře';

  @override
  String get connectAgentLoadFailed => 'Vaše připojení se nepodařilo načíst.';

  @override
  String get connectAgentActionFailed => 'Něco se pokazilo. Zkuste to znovu.';

  @override
  String get connectChatGptTitle => 'Připojit ChatGPT';

  @override
  String get connectChatGptStepApprove => 'Klepněte na „Připojit“ a přihlaste se do Omi';

  @override
  String get connectChatGptStepSend => 'Odešlete zprávu, kterou jsme za vás napsali';

  @override
  String get openChatGpt => 'Otevřít ChatGPT';

  @override
  String get chatGptConnectedEverywhere => 'Připojeno v telefonu i počítači';

  @override
  String get tryAskingChatGpt => 'Zkuste se zeptat ChatGPT';

  @override
  String get tryAskingChatGptFooter => 'Klepnutím na otázku otevřete ChatGPT s již vyplněným textem.';

  @override
  String get chatGptExampleMeetings => 'S čím jsem souhlasil na včerejších schůzkách?';

  @override
  String get chatGptExampleTasks => 'Udělej z mých otevřených úkolů v Omi plán na tento týden.';

  @override
  String get chatGptExampleGoals => 'Co Omi ví o mých cílech?';

  @override
  String get disconnectChatGpt => 'Odpojit ChatGPT';

  @override
  String get disconnectChatGptQuestion => 'Odpojit ChatGPT?';

  @override
  String get disconnectChatGptMessage => 'ChatGPT už nebude moci číst vaše vzpomínky, konverzace ani úkoly v Omi.';

  @override
  String connectAgentNamed(String name) {
    return 'Připojit $name';
  }

  @override
  String connectAgentKeyCreated(String name) {
    return 'Klíč „$name“ byl vytvořen';
  }

  @override
  String get connectAgentPrepareFailed => 'Klíč se nepodařilo vytvořit. Zkontrolujte připojení a zkuste to znovu.';

  @override
  String get copyPrompt => 'Kopírovat prompt';

  @override
  String revokeAgentKeyQuestion(String name) {
    return 'Odvolat klíč pro $name?';
  }

  @override
  String revokeAgentKeyMessage(String name) {
    return '$name okamžitě ztratí přístup k vaší paměti Omi.';
  }

  @override
  String get reconnect => 'Znovu připojit';

  @override
  String get chatGptNeedsReconnect => 'Potřebuje větší přístup. Připojte znovu a opravte to.';

  @override
  String get summaryNotSummarizedYet => 'Zatím neshrnuto';

  @override
  String get summaryEmptyStateBody => 'Omi může tuto konverzaci proměnit v přehled, klíčové body a úkoly.';

  @override
  String get summaryWithOmi => 'Shrnout pomocí Omi';

  @override
  String summaryWithTemplate(String name) {
    return 'Shrnout pomocí $name';
  }

  @override
  String get summaryUseDifferentTemplate => 'Použít jinou šablonu';

  @override
  String get summaryFromTheTranscript => 'Z přepisu';

  @override
  String get summaryReadFullTranscript => 'Číst celý přepis';

  @override
  String get summarySheetTitle => 'Shrnout pomocí';

  @override
  String get summaryOmiTemplateSubtitle => 'Přehled, klíčové body a úkoly';

  @override
  String get summaryYourTemplates => 'Vaše šablony';

  @override
  String get summarySuggestedTemplates => 'Navrženo pro tuto konverzaci';

  @override
  String get summaryBrowseTemplates => 'Procházet šablony';

  @override
  String get summaryCreateYourOwn => 'Vytvořit vlastní';

  @override
  String get summaryUseForNewConversations => 'Nastavit jako výchozí';

  @override
  String get summaryTemplatesLoadFailed => 'Vaše šablony se nepodařilo načíst. Omi stále funguje.';

  @override
  String get summaryNoTemplatesYet =>
      'Zatím jste nepřidali žádné šablony. Projděte si některé nebo si vytvořte vlastní.';

  @override
  String summarySummarizingWith(String name) {
    return 'Shrnování pomocí $name…';
  }

  @override
  String summaryTemplateFailedTitle(String name) {
    return '$name nemohl dokončit';
  }

  @override
  String get summaryTemplateFailedBody => 'Šablona pro tuto konverzaci nevrátila shrnutí.';

  @override
  String get summaryWithOmiInstead => 'Raději shrnout pomocí Omi';

  @override
  String get summaryBusyTitle => 'Stále se zpracovává';

  @override
  String get summaryBusyBody => 'Omi už na této konverzaci pracuje. Shrnutí se zde zobrazí, až bude hotové.';

  @override
  String get summaryTranscriptionPendingTitle => 'Zatím nepřepsáno';

  @override
  String get summaryTranscriptionPendingBody => 'Shrnutí se zobrazí, až bude přepis hotový.';

  @override
  String get summaryCheckAgain => 'Zkontrolovat znovu';

  @override
  String get summaryLimitTitle => 'Dosažen limit shrnutí';

  @override
  String get summaryLimitBody => 'Za poslední hodinu jste několikrát znovu vygenerovali shrnutí. Zkuste to později.';

  @override
  String get summaryFailedTitle => 'Shrnutí se nezdařilo';

  @override
  String get summaryProviderQuota => 'Dobijte kredit u svého poskytovatele AI nebo zkontrolujte kvótu.';

  @override
  String get summaryProviderRateLimit =>
      'Váš poskytovatel AI omezuje počet požadavků za určitou dobu. Zkuste to později.';

  @override
  String get summaryProviderInvalidKey => 'Aktualizujte klíč API svého poskytovatele AI v nastavení.';

  @override
  String get summaryFailedBody => 'Při shrnování této konverzace se něco pokazilo.';

  @override
  String get noContentToDisplay => 'Žádný obsah k zobrazení';

  @override
  String get processingTakingLonger => 'Stále probíhá — trvá to déle než obvykle.';

  @override
  String get onDeviceAtCapTitle => 'Dosáhli jste limitu tohoto měsíce';

  @override
  String get onDeviceAtCapBody => 'Omi stále nahrává. Vyberte, jak se bude přepisovat zbytek měsíce.';

  @override
  String onDeviceLiveHoursReturn(String date) {
    return 'Vaše využití se obnoví $date.';
  }

  @override
  String get onDeviceTranscribeOnPhone => 'Přepisovat v tomto telefonu';

  @override
  String get onDeviceIncluded => 'V ceně';

  @override
  String get onDeviceOptionChargingBody => 'Běží, když se telefon nabíjí.';

  @override
  String get onDeviceUpgradeBody => 'Přejděte na Omi Pro pro rozlišení mluvčích a vyšší přesnost';

  @override
  String get onDeviceAtCapFooter => 'V obou případech se nic neztratí. Změnit to můžete v Nastavení › Přepis.';

  @override
  String onDeviceStepOf(int step, int total) {
    return 'Krok $step z $total';
  }

  @override
  String get onDeviceSetupBody =>
      'Omi jednou stáhne řečový model. Potom se vaše nahrávky převádějí na text přímo zde a nezapočítávají se do využití.';

  @override
  String get onDeviceSpeechModel => 'Řečový model';

  @override
  String onDeviceMegabytes(String size) {
    return '$size MB';
  }

  @override
  String onDeviceDownloadingWifi(int percent) {
    return 'Stahování přes Wi-Fi · $percent %';
  }

  @override
  String onDeviceDownloadingPercent(int percent) {
    return 'Stahování · $percent %';
  }

  @override
  String onDeviceTimeLeft(String time) {
    return 'Zbývá asi $time';
  }

  @override
  String get onDeviceWaitingForWifi => 'Čeká se na Wi-Fi';

  @override
  String get onDeviceDownloadFailed => 'Stahování nebylo dokončeno';

  @override
  String get onDeviceModelNotDownloaded => 'Nestaženo';

  @override
  String onDeviceModelInstalled(String size) {
    return 'Nainstalováno · $size';
  }

  @override
  String get onDeviceModelUnsupported => 'V tomto telefonu zatím není k dispozici';

  @override
  String get onDeviceSetupKeepRecording => 'Během stahování klidně nahrávejte dál. Nic na to nečeká.';

  @override
  String get onDeviceSetupAudioStays => 'Zvuk zůstane ve vašem telefonu, dokud nebude přepsán.';

  @override
  String get onDeviceWifiOnly => 'Stahovat jen přes Wi-Fi';

  @override
  String get onDeviceDownloadModel => 'Stáhnout řečový model';

  @override
  String get onDeviceScheduleTitle => 'Kdy přepisovat';

  @override
  String get onDeviceScheduleHeadline => 'Kdy má Omi přepisovat?';

  @override
  String get onDeviceScheduleBody => 'Toto můžete kdykoli změnit.';

  @override
  String get onDeviceScheduleCharging => 'Při nabíjení';

  @override
  String get onDeviceScheduleChargingBody => 'Přepisy se objeví po připojení k nabíječce, obvykle přes noc.';

  @override
  String get onDeviceBatteryAlmostNone => 'Baterie: téměř žádná spotřeba';

  @override
  String get onDeviceScheduleHours => 'Každých pár hodin';

  @override
  String get onDeviceScheduleHoursBody =>
      'Dohání v krátkých dávkách na baterii, takže přepisy jen zřídka zaostávají o víc než pár hodin.';

  @override
  String onDeviceBatteryPerDay(int percent) {
    return 'Baterie: asi $percent % denně';
  }

  @override
  String get onDeviceScheduleLive => 'Během mluvení';

  @override
  String get onDeviceScheduleLiveBody => 'Pravidelně přepisuje, když je Omi otevřené.';

  @override
  String onDeviceBatteryPerHour(int percent) {
    return 'Baterie: asi $percent % za hodinu konverzace';
  }

  @override
  String onDeviceQueueWaiting(String duration) {
    return '$duration čeká na přepis';
  }

  @override
  String get onDeviceQueueChargingBody =>
      'Budou hotové po připojení telefonu k nabíječce. Nahrávání pokračuje normálně.';

  @override
  String get onDeviceQueueHoursBody => 'Omi vše dožene každých pár hodin. Nahrávání pokračuje normálně.';

  @override
  String get onDeviceQueueLowBatteryBody => 'Kvůli slabé baterii se čeká na nabíječku. Nahrávání pokračuje normálně.';

  @override
  String get onDeviceTranscribeNow => 'Přepsat nyní';

  @override
  String get onDeviceUsesBattery => 'Spotřebovává baterii';

  @override
  String get onDeviceTranscribing => 'Přepisuje se…';

  @override
  String get onDeviceWaitingForCharger => 'Čeká na nabíječku';

  @override
  String get onDeviceWaitingToTranscribe => 'Čeká na přepis';

  @override
  String get onDeviceWaitingForSetup => 'Uloženo, čeká na nastavení';

  @override
  String get onDeviceTranscribedOnIphone => 'Přepsáno v tomto iPhonu';

  @override
  String get onDeviceTranscribedOnPhone => 'Přepsáno v tomto telefonu';

  @override
  String get onDeviceTranscribedSummarizedOnIphone => 'Přepsáno a shrnuto v tomto iPhonu';

  @override
  String get onDeviceSummarizedByCloud => 'Shrnuto službou Omi Cloud';

  @override
  String get onDeviceWhyPhoneTitle => 'Proč to proběhlo ve vašem telefonu';

  @override
  String get onDeviceWhyLiveHoursUsed => 'Dosáhli jste limitu tohoto měsíce, proto to Omi přepsal na vašem telefonu.';

  @override
  String get onDeviceWhySavingLiveHours => 'Rozhodli jste se přepisovat na tomto telefonu, abyste ušetřili využití.';

  @override
  String get onDeviceWhySummaryOnPhone => 'Souhrn byl také vytvořen v tomto iPhonu.';

  @override
  String get onDeviceWhyNoSummary => 'Souhrny přepisů vytvořených v zařízení jsou vypnuté, proto tu souhrn není.';

  @override
  String get onDeviceWhyCloudTitle => 'Proč tento souhrn vytvořil Omi Cloud';

  @override
  String get onDeviceWhyCloudIphone =>
      'Tento iPhone neumí shrnovat sám (vyžaduje to iPhone 15 Pro nebo novější). Přepis vznikl ve vašem telefonu a ke shrnutí byl do Omi odeslán pouze jeho text. Nezapočítává se to do vašeho využití.';

  @override
  String get onDeviceWhyCloudPhone =>
      'Tento telefon neumí shrnovat sám. Přepis vznikl ve vašem telefonu a ke shrnutí byl do Omi odeslán pouze jeho text. Nezapočítává se to do vašeho využití.';

  @override
  String get onDeviceRedoWithCloud => 'Zpracovat znovu v Omi Cloud';

  @override
  String get onDeviceRedoHint => 'Přejděte na Omi Pro pro rozlišení mluvčích a vyšší přesnost';

  @override
  String get onDeviceKeepEverything => 'Vynechat souhrny přepisů vytvořených v zařízení';

  @override
  String get onDeviceKeepEverythingSubtitle =>
      'Pro přepisy vytvořené v zařízení se automaticky nevytvářejí souhrny. Omi může dál přijímat zvuk při živém přepisu a synchronizaci s cloudem a text při chatování, úpravách nebo po vypnutí této volby.';

  @override
  String get onDeviceAfterLiveHours => 'Když dosáhnete svého limitu';

  @override
  String get onDeviceWhen => 'Kdy';

  @override
  String get onDeviceSummaries => 'Souhrny';

  @override
  String get onDeviceSummariesOnIphone => 'V tomto iPhonu';

  @override
  String get onDeviceSummariesCloud => 'Pomocí Omi Cloud';

  @override
  String get onDeviceSaveLiveHours => 'Vždy přepisovat na tomto telefonu';

  @override
  String get onDeviceSaveLiveHoursSubtitle => 'Šetří využití. Bez označení mluvčích.';

  @override
  String get onDeviceOnThisPhone => 'V tomto telefonu';

  @override
  String get onDeviceAudioWaiting => 'Zvuk čekající v telefonu';

  @override
  String get onDeviceRemoveModel => 'Odstranit řečový model';

  @override
  String get onDeviceRemoveModelTitle => 'Odstranit řečový model?';

  @override
  String get onDeviceRemoveModelMessage =>
      'Nahrávky počkají na tomto telefonu, dokud ho znovu nestáhnete nebo se využití neobnoví.';

  @override
  String get onDeviceRemove => 'Odstranit';

  @override
  String get onDeviceFinishSetupTitle => 'Dokončete nastavení a uvidíte své přepisy';

  @override
  String get onDeviceFinishSetupBody =>
      'Dosáhli jste limitu tohoto měsíce. Omi stále nahrává a ukládá zvuk na vašem telefonu. Stáhněte řečový model a dožene to.';

  @override
  String onDeviceDownloadSize(String size) {
    return 'Ke stažení $size';
  }

  @override
  String get onDeviceUnsupportedBody =>
      'Tento telefon zatím neumí spustit řečový model. Zvuk zůstane uložený, dokud se využití neobnoví nebo neupgradujete.';

  @override
  String get onDeviceEntrySubtitle => 'Když dosáhnete limitu, přepisujte na tomto telefonu';

  @override
  String onDeviceMeterLineShort(int percent, String reset) {
    return '$percent% využito · $reset';
  }

  @override
  String onDeviceMeterLineHours(int percent, int hours, String reset) {
    return '$percent% využito · zbývá asi $hours hodin nahrávání · $reset';
  }

  @override
  String get onDeviceGetMoreUsage => 'Získejte více využití';

  @override
  String onDeviceGettingSpeechReady(int percent) {
    return 'Příprava řeči · $percent %';
  }

  @override
  String heldAudioRecordingTitle(String time) {
    return 'Nahrávka, $time';
  }

  @override
  String heldAudioRecordingSubtitle(String duration) {
    return '$duration · Čeká na přepis';
  }

  @override
  String get heldAudioLiveTitle => 'Přepis v cloudu je pozastaven';

  @override
  String get heldAudioLiveBody => 'Dosáhli jste limitu pro tento měsíc. Omi dál nahrává.';

  @override
  String heldAudioRecordedSinceLimit(int minutes) {
    return '$minutes min nahráno od limitu';
  }

  @override
  String heldAudioWaiting(String duration) {
    return '$duration čeká';
  }

  @override
  String heldAudioCardTitle(String duration) {
    return '$duration čeká na přepis';
  }

  @override
  String heldAudioAndMore(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'a $count dalších',
      one: 'a 1 další',
    );
    return '$_temp0';
  }

  @override
  String get heldAudioRecovering => 'Přepisujeme vaše čekající nahrávky';

  @override
  String get processingPaused => 'Zpracování pozastaveno. Dosáhli jste limitu pro tento měsíc.';

  @override
  String get processingStored => 'Vaše nahrávky jsou uloženy na později.';

  @override
  String processingEstimate(String duration, String percent) {
    return '$duration, $percent % měsíčního času.';
  }

  @override
  String get processingNewestFirst =>
      'Nejprve zpracujeme nejnovější nahrávky do výše dostupného limitu. Zbytek zůstane čekat.';

  @override
  String get processingProgress => 'Zpracovávání čekajících nahrávek…';

  @override
  String get waitingForTranscriptionAllowance => 'Čeká se na dostupný limit přepisu';

  @override
  String get processingDeferred => 'Čeká na zpracování';

  @override
  String processingCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count čekajících konverzací',
      one: '1 čekající konverzace',
    );
    return '$_temp0';
  }

  @override
  String playbackPartialAudioSaved(String saved, String total) {
    return 'Uloženo $saved z $total zvuku';
  }

  @override
  String get activityAttentionLinkStalledSubtitle => 'Omi stále nahrává';

  @override
  String get episodeNow => 'Teď';

  @override
  String episodeLiveFor(String duration) {
    return 'Živě · $duration';
  }

  @override
  String episodeMomentsCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count okamžiků',
      one: '1 okamžik',
    );
    return '$_temp0';
  }

  @override
  String get episodeMoments => 'Okamžiky';

  @override
  String get episodeFollowUps => 'Další kroky';

  @override
  String get episodeOpenTranscript => 'Otevřít přepis';

  @override
  String get episodeSoFar => 'Zatím';

  @override
  String get episodeUpdatedJustNow => 'Aktualizováno právě teď · úplné poznámky na konci';

  @override
  String episodeUpdatedMinutesAgo(int minutes) {
    return 'Aktualizováno před $minutes min · úplné poznámky na konci';
  }

  @override
  String get episodeNotesUnavailable => 'Průběžné poznámky se neaktualizují. Zatím si zobrazte přepis.';

  @override
  String episodeCaptureFor(String duration) {
    return 'Nahrávání · $duration';
  }

  @override
  String get episodePrevious => 'Předchozí epizoda';

  @override
  String captureChunksPending(int pending) {
    return 'Čekající části: $pending';
  }

  @override
  String get episodeNotesSoon => 'Poznámky se objeví po prvních minutách hovoru.';

  @override
  String get episodeWrapUpNow => 'Uzavřít teď';

  @override
  String get episodeWrapsUpHint => 'Omi to uzavře, až přejdete k něčemu jinému';

  @override
  String episodeTaskCaptured(String text) {
    return 'Zachycený úkol: $text';
  }

  @override
  String episodeReminderCaptured(String text) {
    return 'Zachycená připomínka: $text';
  }

  @override
  String episodeTaskSaved(String text) {
    return 'Úkol uložen: $text';
  }

  @override
  String episodeAddingFromOmi(String duration) {
    return 'přidává se $duration z vašeho Omi';
  }

  @override
  String get episodeListeningNow => 'Teď poslouchá';

  @override
  String get deviceHeardToday => 'Slyšeno dnes';

  @override
  String get deviceToSync => 'k synchronizaci';

  @override
  String get deviceRightNow => 'Právě teď';

  @override
  String deviceLiveEpisode(String duration) {
    return 'Živá epizoda · $duration';
  }

  @override
  String get deviceCatchingUp => 'Dohání';

  @override
  String deviceCatchingUpProgress(int done, int total) {
    return '$done z $total min';
  }

  @override
  String get deviceControls => 'Ovládání';

  @override
  String homeBackgroundLine(String items) {
    return 'Také: $items';
  }

  @override
  String get deviceOnboardingPressButtonTitle => 'Stiskněte tlačítko na Omi';

  @override
  String get deviceOnboardingPressButtonSubtitle => 'Jedno krátké stisknutí. Pak se zeptejte na cokoli.';

  @override
  String get deviceOnboardingAskNowTitle => 'Položte otázku';

  @override
  String get deviceOnboardingAskNowSubtitle => 'Řekněte to nahlas. Omi poslouchá.';

  @override
  String get deviceOnboardingPressAgainHint => 'Hotovo? Stiskněte tlačítko znovu pro odeslání.';

  @override
  String trialUpsellTitle(int days) {
    return 'Vyzkoušejte Omi Pro zdarma na $days dní';
  }

  @override
  String get trialUpsellCardNote => 'Pro začátek přidejte kartu. Dnes nic neplatíte.';

  @override
  String trialUpsellRenewalTerms(int days) {
    return 'Po $days dnech začne placený plán za cenu níže, pokud předtím nezrušíte. Zrušit můžete v „Nastavení > Plán a využití“.';
  }

  @override
  String trialUpsellClaim(int days) {
    return 'Chci zkušební období $days dní';
  }

  @override
  String settingsUpgradeTrialSubtitle(int days) {
    return 'Začněte zkušební období $days dní zdarma';
  }

  @override
  String get pairingPowerOnTitle => 'Zapněte svůj Omi';

  @override
  String get pairingPowerOnSubtitle => 'Jednou stiskněte tlačítko a držte ho u telefonu.';

  @override
  String get walkthroughBackgroundRecordingNote => 'To je vše. Omi bude dál nahrávat vaše rozhovory na pozadí.';

  @override
  String get noThanks => 'Ne, díky';

  @override
  String get recapInTheBackground => 'Na pozadí';

  @override
  String retentionOfferAccept(int percent) {
    return 'Zůstat se slevou $percent %';
  }

  @override
  String retentionOfferBody(String price, int months) {
    return 'Zůstaňte a plaťte $price měsíčně po dobu dalších $months měsíců.';
  }

  @override
  String retentionOfferApplied(int percent, int months) {
    return 'Hotovo. Sleva $percent % na dalších $months měsíců.';
  }

  @override
  String get othersSpeakerLabel => 'Ostatní';

  @override
  String get livePreviewListening => 'Listening… words appear here as you speak.';

  @override
  String get livePreviewStarting => 'Starting live preview…';

  @override
  String get openLoopAnswerDone => 'Hotovo';

  @override
  String get openLoopAnswerRemind => 'Připomenout později';

  @override
  String get openLoopAnswerDrop => 'Zahodit';

  @override
  String get syncRejectionInvalidDate => 'Neplatné datum nahrávky';

  @override
  String get syncDeleteKeptUploading => 'Některé části se stále nahrávají a byly ponechány';

  @override
  String get syncRejectionServer => 'Server odmítl';

  @override
  String get syncRejectionTooLarge => 'Příliš velké';

  @override
  String get syncCardUploadsPaused => 'Nahrávání bylo na chvíli pozastaveno. Bude automaticky pokračovat.';

  @override
  String episodeContinues(Object title) {
    return 'Pokračování „$title”';
  }

  @override
  String episodeLiveSince(Object time) {
    return '· od $time';
  }

  @override
  String get episodeNotesStartWithTranscript => 'Poznámky začnou, až dorazí konečný přepis.';

  @override
  String livePreviewBehind(Object duration) {
    return 'Konečný přepis má zpoždění přibližně $duration';
  }

  @override
  String get livePreviewCatchingUp => 'Konečný přepis dohání';

  @override
  String get livePreviewNoEngineBody => 'Tvé slova se zde zobrazí jednu až dvě minuty po vyslovení.';

  @override
  String get livePreviewOnPhoneDivider => 'Právě teď, na tomto telefonu';

  @override
  String get livePreviewTurnOnLiveText => 'Zapnout živý text';

  @override
  String get onTheWayUploadsByItself => 'Nahrává se samo. Konverzace se doplňují, jakmile nahrávky dorazí.';

  @override
  String get onTheWayUploadsWhenOnline =>
      'Nahrává se samo, až budete zase online. Konverzace se doplňují, jakmile nahrávky dorazí.';

  @override
  String get onTheWayDayUploading => 'Nahrává se';

  @override
  String get onTheWayDayNext => 'Další';

  @override
  String get onTheWayDayQueued => 'Ve frontě';

  @override
  String get onTheWayNoDate => 'Bez data';

  @override
  String get onTheWayFootnote =>
      'Nahrávky, které se nepodaří nahrát, se na pozadí odesílají znovu a znovu. Cokoli, co nedokážeme přepsat, se nám hlásí automaticky.';

  @override
  String deleteLocalRecordingsWarning(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          '$count záznamů ještě nebylo nahráno. Pokud je teď smažete, ztratíte je — nechte aplikaci otevřenou, aby se nahrávání dokončilo.',
      one:
          'Jeden záznam ještě nebyl nahrán. Pokud ho teď smažete, ztratíte ho — nechte aplikaci otevřenou, aby se nahrávání dokončilo.',
    );
    return '$_temp0';
  }

  @override
  String get deleteConfirmGraceSubtitle => 'Než odejdete, přečtěte si, co se stane s vašimi daty.';

  @override
  String get deletePauseConfirmation => 'Omi je pozastaveno. Nahrávání můžete kdykoli obnovit.';

  @override
  String deleteProcessingKept(int count, int days) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count nahrávek se stále zpracovává. Zůstanou uložené ve vašem účtu ještě ',
      one: '1 nahrávka se stále zpracovává. Zůstane uložená ve vašem účtu ještě ',
    );
    String _temp1 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: '$days dní.',
      one: '1 den.',
    );
    return '$_temp0$_temp1';
  }

  @override
  String deleteDataErasedAfterDays(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: 'Vaše vzpomínky a konverzace budou smazány za $days dnů.',
      one: 'Vaše vzpomínky a konverzace budou smazány za 1 den.',
    );
    return '$_temp0';
  }

  @override
  String get deleteAppsDisconnectImmediately => 'Vaše aplikace a integrace se okamžitě odpojí.';

  @override
  String get deleteSubscriptionImmediately => 'Vaše předplatné bude okamžitě zrušeno.';

  @override
  String get deleteRestoreTitle => 'Váš účet čeká na smazání';

  @override
  String get deleteRestoreSubtitle => 'Rozmysleli jste si to? Obnovte svůj účet, než bude smazán.';

  @override
  String get deleteRestoreKeepData => 'Obnovte své vzpomínky a konverzace.';

  @override
  String get deleteRestoreBillingNotice =>
      'Vaše předplatné zůstane zrušené. Po obnovení znovu připojte aplikace a integrace.';

  @override
  String deleteRestoreDaysRemaining(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: 'Zbývá vám $days dní na obnovení vašeho účtu.',
      one: 'Zbývá vám 1 den na obnovení vašeho účtu.',
    );
    return '$_temp0';
  }

  @override
  String get deleteRestoreButton => 'Obnovit můj účet';

  @override
  String get deleteFinishButton => 'Dokončit mazání';

  @override
  String get deleteFinishNowButton => 'Smazat můj účet hned';

  @override
  String get deleteFinishNowWarning => 'Tím skončí lhůta pro obnovení. Váš účet i jeho záznamy budou trvale smazány.';

  @override
  String get deleteRestoreLessThanDayRemaining => 'Zbývá vám méně než den na obnovení vašeho účtu.';

  @override
  String get deleteFinishNowTitle => 'Smazat váš účet?';

  @override
  String get syncHealthAlerts => 'Upozornění na stav synchronizace';

  @override
  String get syncHealthAlertsDescription => 'Upozornit, když Omi déle než den nesynchronizuje nahrávky';

  @override
  String get syncStallAlertTitle => 'Omi se nesynchronizuje';

  @override
  String syncStallAlertBody(int hours) {
    return 'Více než $hours hodin se z vašeho Omi nesynchronizovaly žádné nahrávky. Otevřete Omi a zkontrolujte připojení zařízení.';
  }

  @override
  String get activityAttentionSyncStalledTitle => 'Omi se nesynchronizuje';

  @override
  String activityAttentionSyncStalledSubtitle(int hours) {
    return 'Více než $hours hodin bez synchronizovaných nahrávek';
  }

  @override
  String get yearlySwitchTitle => 'Přejít na roční';

  @override
  String yearlySwitchRowSavings(String amount) {
    return 'Ušetřete $amount ročně';
  }

  @override
  String yearlySwitchHomeTitle(String amount) {
    return 'Ušetřete $amount ročně s roční platbou';
  }

  @override
  String yearlySwitchFirstYearHeadline(String monthly) {
    return 'Ročně: $monthly/měs. první rok';
  }

  @override
  String yearlySwitchFirstYearBilled(String price, String yearly) {
    return 'Účtováno ročně: $price za první rok, pak $yearly ročně';
  }

  @override
  String get yearlySwitchHomeSubtitle => 'Stejný plán, platba jednou ročně';

  @override
  String get yearlySwitchPlanLabel => 'Plán';

  @override
  String yearlySwitchPlanValue(String plan, String price) {
    return '$plan, $price ročně';
  }

  @override
  String get yearlySwitchFirstYearLabel => 'První rok';

  @override
  String yearlySwitchFirstYearValue(String monthly, String price) {
    return '$monthly/měs., $price ročně';
  }

  @override
  String get yearlySwitchDueToday => 'K úhradě dnes';

  @override
  String get yearlySwitchRenews => 'Obnovení';

  @override
  String yearlySwitchRenewsAt(String date, String price) {
    return '$date za $price';
  }

  @override
  String get yearlySwitchCreditNote => 'Zahrnuje kredit za zbytek tohoto měsíce.';

  @override
  String get yearlySwitchDeclined => 'Platba byla zamítnuta. Dál platíte měsíčně.';

  @override
  String get yearlySwitchFailed => 'Přechod se nezdařil. Dál platíte měsíčně.';

  @override
  String get yearlySwitchPreviewFailed => 'Cenu se nepodařilo načíst.';

  @override
  String get yearlySwitchUnavailable => 'Roční platba teď pro váš plán není dostupná.';

  @override
  String get yearlySwitchDoneTitle => 'Teď platíte ročně';

  @override
  String yearlySwitchDoneBody(String amount, String date) {
    return 'Dnes účtováno $amount. Obnovení $date.';
  }

  @override
  String chatAppsWaitingMessageIn(String app) {
    return 'Pošli zprávu v aplikaci $app. Tato obrazovka se aktualizuje, jakmile ji Omi dostane.';
  }

  @override
  String chatAppsCodeExpiredMessageIn(String app) {
    return 'Získej nový kód a pošli ho z aplikace $app.';
  }

  @override
  String get episodeWritingNotes => 'Píšeme poznámky…';

  @override
  String get homeStepTranscribing => 'Přepisujeme…';

  @override
  String get episodeWritingNotesDetail => 'Nejprve dokončujeme přepis. Tuto stránku můžete opustit.';

  @override
  String episodeCoversUpTo(Object time) {
    return 'Pokrývá do $time · úplné poznámky po dokončení';
  }

  @override
  String liveTranscribedUpTo(Object time) {
    return 'Přepsáno do $time';
  }

  @override
  String liveAudioSaved(Object duration) {
    return 'Uloženo $duration';
  }

  @override
  String get liveAudioSavedDetail => 'Mluvčí a konečný přepis se zde objeví během nahrávání.';

  @override
  String get searchNoiseFilter => 'Krátké klipy';

  @override
  String reviewChangeConversationCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Konverzací: $count',
      one: '1 konverzace',
    );
    return '$_temp0';
  }

  @override
  String reviewChangePlaceCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Míst: $count',
      one: '1 místo',
    );
    return '$_temp0';
  }

  @override
  String reviewChangeShowAll(int count) {
    return 'Zobrazit vše ($count)';
  }

  @override
  String get reviewChangeSeeEvidence => 'Zobrazit důkazy';

  @override
  String get reviewChangeViewTask => 'Zobrazit úkol';

  @override
  String get dreamReportShadowBanner =>
      'Režim náhledu: Dream ukazuje, co by změnil, ale ve vašem účtu se zatím nic nemění.';

  @override
  String dreamReportStats(int records, int tokens) {
    return 'Přečteno položek: $records · tokenů: $tokens';
  }

  @override
  String get dreamReportFeedback => 'Nahlášeno týmu Omi';

  @override
  String dreamReportPasses(int count, int limit) {
    return 'Dnes $count z $limit průchodů';
  }

  @override
  String dreamReportQueued(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count změn čeká',
      one: '1 změna čeká',
      zero: 'Žádné čekající změny',
    );
    return '$_temp0';
  }

  @override
  String dreamReportDropped(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count starších změn přeskočeno',
      one: '1 starší změna přeskočena',
    );
    return '$_temp0';
  }

  @override
  String dreamReportPrivacyHeld(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count hlášení zadrženo z důvodu soukromí',
      one: '1 hlášení zadrženo z důvodu soukromí',
    );
    return '$_temp0';
  }

  @override
  String get syncStepLabelDownload => 'Omi → telefon';

  @override
  String get syncStepLabelUpload => 'Nahrání';

  @override
  String get syncStepLabelTranscribe => 'Přepis';

  @override
  String get syncDetailsForSupport => 'Pro podporu';

  @override
  String get episodeOnDeviceNotesFootnote =>
      'Vytváří se na tvém telefonu, zatímco mluvíš. Kompletní poznámky dorazí s konečným přepisem.';

  @override
  String get episodeOnThisPhone => 'V tomto telefonu';

  @override
  String get livePreviewNoEngineTitle => 'Bezpečně nahrává';

  @override
  String get onTheWayDetailsForSupport => 'Podrobnosti pro podporu';

  @override
  String homeNoiseFoldHidden(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Skryto krátkých nahrávek: $count',
      one: 'Skrytá 1 krátká nahrávka',
    );
    return '$_temp0';
  }

  @override
  String get homeNoiseFoldShow => 'Zobrazit';

  @override
  String homeNoiseFoldHide(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Skrýt krátké nahrávky: $count',
      one: 'Skrýt 1 krátkou nahrávku',
    );
    return '$_temp0';
  }

  @override
  String get speakerWholeRecording => 'Použít na celou nahrávku';

  @override
  String get speakerSelectionChanged => 'Mluvčí se změnil. Vyberte řádky znovu.';

  @override
  String speakerRenameIssue(String reason) {
    String _temp0 = intl.Intl.selectLogic(
      reason,
      {
        'limit': 'Nahrávka je příliš velká. Vyberte méně řádků v jedné konverzaci.',
        'partial': 'Některé řádky byly uloženy. Vyberte zbývající a zkuste to znovu.',
        'other': 'Některé řádky byly uloženy. Vyberte zbývající a zkuste to znovu.',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerRecordingCoverage(String state, int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Přejmenováno $count řádků pouze v dostupných konverzacích.',
      one: 'Přejmenováno 1 řádků pouze v dostupných konverzacích.',
    );
    String _temp1 = intl.Intl.selectLogic(
      state,
      {
        'scope': 'Další řádky tohoto hlasu (rozsah nahrávky není potvrzen)',
        'other': '$_temp0',
      },
    );
    return '$_temp1';
  }

  @override
  String get episodeFinishingUp => 'Dokončování…';

  @override
  String get buildAndShareApp => 'Vytvořte a sdílejte vlastní aplikaci';

  @override
  String get membersAndCounting => '8000+ členů a stále přibývá.';

  @override
  String get privacyIntro =>
      'V Omi se zavazujeme chránit vaše soukromí. Tato stránka vám umožňuje kontrolovat, jak jsou vaše data ukládána a používána.';

  @override
  String get dataProtectionDesc =>
      'Vaše data jsou standardně zabezpečena silným šifrováním. Níže si prohlédněte svá nastavení a budoucí možnosti ochrany soukromí.';

  @override
  String get transcriptionConfig => 'Nakonfigurovat poskytovatele STT';

  @override
  String get importDataConfig => 'Importovat data z jiných zdrojů';

  @override
  String get understandingSubtitle => 'Slova pochopená z vašich konverzací.';

  @override
  String get rememberingSubtitle => 'Fakta a detaily zapamatované pro vás.';

  @override
  String get debugLogsDesc => 'Pomáhá diagnostikovat problémy';

  @override
  String get deleteKnowledgeGraphMessage =>
      'Tím se smažou všechna odvozená data grafu znalostí (uzly a spojení). Vaše původní vzpomínky zůstanou v bezpečí. Graf bude v průběhu času znovu vytvořen nebo při dalším požadavku.';

  @override
  String get deleteKnowledgeGraphDesc => 'Vymazat všechny uzly a spojení';

  @override
  String get enhanceTranscriptAccuracyDesc =>
      'S vylepšením našeho modelu můžeme pro vaše nahrávky poskytovat lepší výsledky přepisu.';

  @override
  String get bestInClassTranscription => 'Nejlepší přepis ve své třídě bez nutnosti nastavení';

  @override
  String get optimizedForConversation => 'Optimalizováno pro konverzaci';

  @override
  String get highAccuracy => 'Vysoká přesnost';

  @override
  String get privacyFirst => 'Soukromí na prvním místě';

  @override
  String get keepGoing => 'Pokračujte dál, jde vám to skvěle';

  @override
  String get personalGrowthJourney => 'Vaše cesta osobního růstu s AI, které naslouchá každému vašemu slovu.';

  @override
  String get memoryAllowUse => 'Povolit použití';

  @override
  String get memoryDontUse => 'Nepoužívat';

  @override
  String get alwaysInContext => 'Vždy v kontextu';

  @override
  String get firmwareBatteryAbove15 => 'Baterie nad 15%';

  @override
  String get configureSttProvider => 'Konfigurace poskytovatele STT';

  @override
  String get clearAllNodesAndConnections => 'Vymazat všechny uzly a spojení';

  @override
  String get welcomeToOmiDescription =>
      'Vítejte v Omi! Váš AI společník je připraven vám pomoci s rozhovory, úkoly a mnoho dalšího.';

  @override
  String get conversationsProcessedAutomatically => 'Konverzace se zpracovávají automaticky';

  @override
  String get getInsightsInstantly => 'Získejte poznatky a souhrny okamžitě';

  @override
  String get dailyScoreDescription => 'Skóre, které vám pomůže\nlépe se soustředit na plnění.';

  @override
  String get startConversation => 'Začněte konverzaci a nechte kouzlo začít';

  @override
  String get wearableAiCompanion => 'Nositelný AI společník';

  @override
  String get organizeAndControlMemories => 'Organizujte a ovládejte své vzpomínky';

  @override
  String get setAllMemoriesToPrivate => 'Nastavit všechny vzpomínky na soukromou viditelnost';

  @override
  String get setAllMemoriesToPublic => 'Nastavit všechny vzpomínky na veřejnou viditelnost';

  @override
  String get selectPreferredLanguageForBestExperience => 'Vyberte si preferovaný jazyk pro nejlepší Omi zážitek';

  @override
  String get enableFeaturesForBestExperience => 'Povolte funkce pro nejlepší Omi zážitek na vašem zařízení.';

  @override
  String get deliveryTimeDescription => 'Kdy přijímat denní souhrn';

  @override
  String get configureSTTProvider => 'Nakonfigurovat poskytovatele STT';

  @override
  String get setConversationEndDescription => 'Nastavte, kdy konverzace automaticky končí';

  @override
  String get clearNodesDescription => 'Vymazat všechny uzly a připojení';

  @override
  String get deleteKnowledgeGraphWarning =>
      'Tím se smažou všechna odvozená data grafu znalostí. Vaše původní vzpomínky zůstanou v bezpečí.';

  @override
  String get createAndShareYourApp => 'Vytvořte a sdílejte svou aplikaci';

  @override
  String get e2eeDescription =>
      'End-to-end šifrování je zlatý standard ochrany soukromí. Když je povoleno, vaše data jsou šifrována na vašem zařízení před odesláním na naše servery. To znamená, že nikdo, ani Omi, nemůže přistupovat k vašemu obsahu.';

  @override
  String get secureEncryptionDescription =>
      'Vaše data jsou šifrována klíčem jedinečným pro vás na našich serverech hostovaných v Google Cloud. To znamená, že váš surový obsah je nepřístupný nikomu, včetně zaměstnanců Omi nebo Google, přímo z databáze.';

  @override
  String get e2eeCardDescription =>
      'Povolte pro maximální zabezpečení, kde pouze vy máte přístup k vašim datům. Klepnutím se dozvíte více.';

  @override
  String get yourOmiUnleashed => 'Váš Omi, uvolněný. Přejděte na neomezený pro nekonečné možnosti.';

  @override
  String get privacyIntroText =>
      'V Omi bereme vaše soukromí velmi vážně. Chceme být transparentní ohledně dat, která shromažďujeme a jak je používáme ke zlepšení produktu. Zde je to, co potřebujete vědět:';

  @override
  String get commitmentText =>
      'Zavazujeme se používat shromážděná data pouze k tomu, abychom z Omi udělali lepší produkt. Vaše soukromí a důvěra jsou pro nás prvořadé.';

  @override
  String get thankYouText =>
      'Děkujeme, že jste váženým uživatelem Omi. Máte-li jakékoli dotazy nebo obavy, neváhejte nás kontaktovat na team@basedhardware.com.';

  @override
  String get knowledgeGraphDeleteDescription =>
      'Tímto se odstraní všechna odvozená data grafu znalostí (uzly a spojení). Vaše původní vzpomínky zůstanou v bezpečí. Graf bude postupně obnoven nebo při dalším požadavku.';

  @override
  String get howPeopleWorks =>
      'Jakmile je osoba vytvořena, můžete přejít k přepisu konverzace a přiřadit jim odpovídající segmenty, tak Omi bude moci rozpoznat i jejich řeč!';

  @override
  String get buildAndShareYourCustomApp => 'Vytvořte a sdílejte svou vlastní aplikaci';

  @override
  String get onboardingChooseYourPreference => 'Vyberte si preference';

  @override
  String get onboardingGrantRequiredAccess => 'Udělit požadovaný přístup';

  @override
  String get apiEnvironmentDescription => 'Vyberte, ke kterému serveru se připojit';

  @override
  String get phoneCallsUpsellFeature4 => 'Vaše hovory zůstávají soukromé a bezpečné';

  @override
  String get omisStorageDesc =>
      'Když váš Omi není připojen k telefonu, ukládá zvuk lokálně ve své vestavěné paměti. Nikdy neztratíte nahrávku.';

  @override
  String get permissionsSetupDescription => 'Povolte několik oprávnění, aby Omi mohl fungovat naplno.';

  @override
  String get architectSubtitle => 'AI pro pokročilé — tisíce chatů + agentní automatizace';

  @override
  String syncCardProgressOf(int current, int total) {
    return '$current z $total';
  }

  @override
  String get newestFirst => 'Nejnovější první';

  @override
  String get backgroundModeNote => 'Zatím funguje pouze se zařízeními Omi a průběžně se vylepšuje.';

  @override
  String conversationsNotCapturedCount(int count) {
    return 'Nezaznamenáno ($count)';
  }

  @override
  String get speakerTagPromptSubtitle => 'Rychlá kontrola hlasů z posledních dvou dnů';

  @override
  String transcriptionsPendingCount(int count) {
    return 'Čekající přepisy $count';
  }

  @override
  String get captureRecoveryBanner => 'Omi neodesílá zvuk — klepnutím se znovu připojte';

  @override
  String get capturePendantDisconnectedDetail =>
      'Přívěsek ztratil spojení s tímto telefonem. Omi se znovu připojí sám, až bude přívěsek zapnutý a poblíž. Vše nahrané předtím je v bezpečí.';

  @override
  String get capturePendantDisconnectedShort => 'Omi se znovu připojí sám';

  @override
  String pinPersonSubtitle(String name) {
    return 'Ponechat osobu $name a počítat s ní ve vašich konverzacích';
  }

  @override
  String get pinPersonHonestLine => 'Omi se zeptá, než přiřadí podobné hlasy.';

  @override
  String speakerTagPromptHintConfirm(String name) {
    return 'Ano zvýší jistotu u osoby $name.';
  }

  @override
  String get localCopiesSection => 'Místní kopie';

  @override
  String get forYou => 'Pro vás';

  @override
  String get stopThese => 'Zastavit tyto';

  @override
  String get addToTasks => 'Přidat do úkolů';

  @override
  String get showInTranscript => 'Zobrazit přepis';

  @override
  String tentativeTaskDueDate(String date) {
    return 'Termín přibližně $date';
  }

  @override
  String tentativeTaskDueDateSemantics(String date) {
    return 'Předběžný termín $date';
  }

  @override
  String get openTask => 'Otevřít úkol';

  @override
  String get completeTask => 'Dokončit úkol';

  @override
  String get reopenTask => 'Znovu otevřít úkol';

  @override
  String get addingToTasks => 'Přidává se do úkolů';

  @override
  String get taskAddedToTasks => 'Úkol vytvořen';

  @override
  String get completedStatus => 'Dokončeno';

  @override
  String get notCompletedStatus => 'Čekající';

  @override
  String get referralAffiliate => 'Partnerský program';

  @override
  String get referralCampaignTerms =>
      'Přátelé získají 10% slevu na zařízení Omi. Nákupy prvních 2 různých přátel odemknou 2 měsíce Pro, nákupy dalších 3 různých přátel další 3 měsíce. Nejvýše 5 přátel a celkem 5 měsíců.';

  @override
  String referralMilestone(int months, int count, int target) {
    return '$months měsíců Pro · $count/$target nákupů';
  }

  @override
  String get referralClaim => 'Vyzvednout odměnu';

  @override
  String referralClaimed(int months) {
    return 'Vyzvednuto $months měsíců Pro';
  }

  @override
  String get referralRewardPending => 'Odměna je uložená do konce placeného předplatného.';

  @override
  String get referralCampaignTitle => 'Doporučte Omi. Získejte Pro zdarma.';

  @override
  String get referralCampaignSubtitle => 'Pro ně 10% sleva na Omi. Pro tebe až 5 měsíců Pro.';

  @override
  String get referralShareInvite => 'Sdílet pozvánku';

  @override
  String get referralYourRewards => 'Tvoje odměny';

  @override
  String get referralRewardFirstTitle => '2 měsíce Pro';

  @override
  String get referralRewardFirstDetail => 'Když si 2 přátelé koupí Omi';

  @override
  String get referralRewardSecondTitle => 'Další 3 měsíce';

  @override
  String get referralRewardSecondDetail => 'Když si koupí další 3 přátelé';

  @override
  String get referralClaimShort => 'Získat';

  @override
  String get paymentDeclinedTitle => 'Vaše karta byla zamítnuta';

  @override
  String paymentDeclinedMonthlyMessage(String plan, String price) {
    return 'Aktualizujte kartu, nebo obnovte $plan za $price měsíčně';
  }

  @override
  String paymentDeclinedAutoMonthlyMessage(String yearly, String date, String monthly, String settings) {
    return 'Vaše roční platba $yearly neprošla. $date nebo později vás převedeme na měsíční tarif za $monthly měsíčně. Aktualizujte kartu, chcete-li zůstat u ročního, nebo předplatné zrušte v $settings.';
  }

  @override
  String get monthlyMoveTitle => 'Nyní máte měsíční tarif';

  @override
  String monthlyMoveMessage(String date, String price, String settings, String email) {
    return '$date bylo strženo $price a tarif se obnovuje měsíčně. Zrušit jej můžete v $settings. O vrácení peněz napište na $email.';
  }

  @override
  String get trialChargeDeclinedMessage => 'Váš plán Omi nezačal. Aktualizujte kartu a zapněte ho.';

  @override
  String paymentDeclinedKeepPlanMessage(String plan) {
    return 'Aktualizujte kartu, abyste si ponechali $plan';
  }

  @override
  String paymentDeclinedMessage(Object plan) {
    return 'Aktualizujte kartu a obnovte $plan';
  }

  @override
  String get hasLinkedTasksLabel => 'Má propojené úkoly';

  @override
  String get hasTasksFilter => 'S úkoly';

  @override
  String firmwareUpdateNotInstalledMessage(String version) {
    return 'The update didn\'t install. Your pendant is still on $version. Please try again.';
  }

  @override
  String firmwareUpdateNotInstalledCv1Message(String version) {
    return 'Aktualizace se nenainstalovala. Přívěsek dál funguje na současném firmwaru ($version). Místo opakování aktualizace prosím kontaktujte podporu.';
  }

  @override
  String get firmwareUpdateUnconfirmedMessage =>
      'Couldn\'t confirm the update. Your pendant hasn\'t reconnected yet. Keep it nearby and check its firmware version before trying again.';

  @override
  String get firmwareUpdateUnconfirmedTitle => 'Update Not Confirmed';

  @override
  String get firmwareVerifyingInstallation => 'Confirming installation… This may take up to 3 minutes.';

  @override
  String get monthlySwitchTitle => 'Přejít na měsíční';

  @override
  String monthlySwitchPlanValue(String plan, String price) {
    return '$plan, $price měsíčně';
  }

  @override
  String monthlySwitchNote(String yearly) {
    return 'Nahrazuje nezaplacenou roční platbu $yearly. Obnovuje se měsíčně. Zrušit můžete kdykoli.';
  }

  @override
  String get monthlySwitchDeclined => 'Platba byla zamítnuta. Váš plán se nezměnil.';

  @override
  String get monthlySwitchUnavailable => 'Přechod teď není dostupný. Aktualizujte místo toho kartu.';

  @override
  String get monthlySwitchDoneTitle => 'Teď platíte měsíčně';

  @override
  String monthlySwitchDoneBody(String price) {
    return 'Dnes zaplaceno $price. Obnovuje se měsíčně.';
  }

  @override
  String get processingDeleteScopeChanged => 'Seznam zpracování se změnil. Zkontrolujte jej a zkuste to znovu.';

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
      other: '$limitString bezplatných minut',
      one: '$limitString bezplatné minuty',
    );
    return 'Využito $usedString z $_temp0';
  }

  @override
  String freeMinutesResets(String date) {
    return 'Obnoví se $date';
  }

  @override
  String get freeCapBody => 'Bezplatný přepis v cloudu je pozastaven.';

  @override
  String get omiProPlanName => 'Omi Pro';

  @override
  String get freeCapProUnlimited => 'Neomezený přepis v cloudu';

  @override
  String get freeCapProAccuracy => 'Nejvyšší přesnost';

  @override
  String get freeCapProWaiting => 'Přepíše vaše čekající nahrávky';

  @override
  String get planChoiceRowTitle => 'Vyberte, jak pokračovat v přepisu';

  @override
  String get planChoiceRowSubtitle => 'Omi Pro nebo na tomto telefonu';

  @override
  String get freeCapPhoneSubtitle => 'Zdarma. Zůstane zapnuté, dokud se nepřepnete zpět.';

  @override
  String get transcribingOnThisPhone => 'Přepis v tomto telefonu';

  @override
  String get getPro => 'Získat Pro';

  @override
  String get unlock => 'Odemknout';

  @override
  String get transcribeWith => 'Přepisovat pomocí';

  @override
  String get omiCloud => 'Cloud Omi';

  @override
  String get thisPhone => 'Tento telefon';

  @override
  String get onDeviceReady => 'Připraveno';

  @override
  String cloudMinutesLeft(int left, int limit, String date) {
    return 'Zbývá $left z $limit min · obnoví se $date';
  }

  @override
  String cloudMinutesAvailable(int minutes) {
    return 'K dispozici $minutes cloudových minut';
  }

  @override
  String get switchBack => 'Přepnout zpět';

  @override
  String get setUpThisPhone => 'Nastavit tento telefon';

  @override
  String get speechRecognition => 'Rozpoznávání řeči';

  @override
  String get audioStaysOnPhone => 'Zvuk zůstává v telefonu';

  @override
  String onDeviceModelDownloadSize(int size) {
    return 'Stažení $size MB';
  }

  @override
  String get downloadNow => 'Stáhnout nyní';

  @override
  String get onWifiLater => 'Později přes Wi-Fi';

  @override
  String get conversationWritingSummary => 'Píšeme vaše shrnutí…';

  @override
  String get onTheWayServerWork => 'Práce hlášená serverem';

  @override
  String get finishNothingToProcess => 'Zatím není co zpracovat.';

  @override
  String get finishStillProcessing => 'Stále se zpracovává. Objeví se na domovské stránce.';

  @override
  String get finishBackToHome => 'Zpět domů';

  @override
  String get conversationSummaryWhenItEnds => 'Shrnutí po skončení tohoto rozhovoru';

  @override
  String get deviceUploadsWaitingOnServer => 'Nahrávky čekající na serveru';

  @override
  String get syncSectionUploaded => 'Nahráno';

  @override
  String get deviceUploadsWaitingOnServerSubtitle => 'Váš zvuk je v bezpečí na vašem zařízení nebo telefonu';

  @override
  String conversationSummaryThrough(String time) {
    return 'Shrnutí do $time';
  }

  @override
  String get conversationRecentTranscript => 'Nejnovější přepis';

  @override
  String get finishAlreadySaved => 'Už je uloženo. Najdete ho v sekci Domů.';

  @override
  String get finishAudioNotReceived => 'Zvuk je ještě na cestě.';

  @override
  String get finishFailedOffline => 'Nepodařilo se to odeslat. Váš zvuk je v bezpečí.';

  @override
  String get finishFailed => 'Nepodařilo se to odeslat. Váš zvuk je v bezpečí.';

  @override
  String get micBlockedCannotRecord => 'Pro nahrávání povolte mikrofon.';

  @override
  String get couldNotStartRecording => 'Nahrávání se nepodařilo spustit.';

  @override
  String get restorePurchasesFailed => 'Nepodařilo se zkontrolovat váš plán.';

  @override
  String get firmwareCheckFailed => 'Nepodařilo se zkontrolovat aktualizace.';

  @override
  String get conversationStillPublic => 'Stále je sdíleno odkazem.';

  @override
  String get goalSaveFailed => 'Cíl se nepodařilo uložit.';

  @override
  String get goalDeleteFailed => 'Smazání se nezdařilo. Cíl byl obnoven.';

  @override
  String get goalsLoadFailed => 'Cíle se nepodařilo načíst.';

  @override
  String get missingTargetEndedRecording => 'Toto nahrávání už skončilo.';

  @override
  String get missingTargetMemory => 'Tato vzpomínka už neexistuje.';

  @override
  String get missingTargetTask => 'Tento úkol už neexistuje.';

  @override
  String get missingTargetConversation => 'Tuto konverzaci se nepodařilo otevřít.';

  @override
  String get couldNotRefreshConversations => 'Nepodařilo se obnovit.';

  @override
  String get connectDeviceForOfflineSync => 'Pro synchronizaci připojte své Omi.';

  @override
  String get useDifferentAccountMessage => 'Budete odhlášeni a nastavení Omi na tomto telefonu bude resetováno.';

  @override
  String get rayBanMetaNotFoundAfterSetup => 'Brýle nebyly nalezeny. Jsou zapnuté?';

  @override
  String get couldNotMoveTask => 'Úkol se nepodařilo přesunout.';

  @override
  String lockedTasksKept(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Smazáno. $count uzamčených úkolů zůstalo zachováno.',
      one: 'Smazáno. 1 uzamčený úkol zůstal zachován.',
    );
    return '$_temp0';
  }

  @override
  String get settingNotSaved => 'Změnu se nepodařilo uložit.';

  @override
  String get couldNotLoadNotificationSettings => 'Nastavení se nepodařilo načíst.';

  @override
  String get waitForOmiToFinish => 'Počkejte, až Omi dokončí.';

  @override
  String get voiceNoteTooShort => 'Příliš krátké. Nahrávejte podržením.';

  @override
  String get submitAppMissingFields => 'Pro odeslání přidejte název, popis, obrázek, kategorii a schopnost.';

  @override
  String get appSetupNotFinished => 'Nastavení ještě není dokončeno.';

  @override
  String get finishNothingKeptTitle => 'Není co ponechat';

  @override
  String get submitAppFinishDetails => 'Pro odeslání doplňte výše uvedené údaje o schopnosti a cenách.';

  @override
  String get finishNothingNew => 'Zatím není nic nového.';

  @override
  String get takingLongerThanUsual => 'Trvá to déle než obvykle. Bude to ve sekci Domů.';

  @override
  String get couldNotCheckOnIt => 'Nepodařilo se to zkontrolovat. Zkuste to znovu.';

  @override
  String get upgradeToOpenThisOne => 'Pro otevření upgradujte svůj plán.';

  @override
  String get missingTargetConversationGone => 'Tato konverzace byla smazána.';

  @override
  String get cantConnectRightNow => 'Právě teď se nelze připojit.';

  @override
  String get loadOlderFailed => 'Starší položky se nepodařilo načíst. Klepnutím to zkusíte znovu.';

  @override
  String listeningWithDuration(String duration) {
    return 'Poslouchám · $duration';
  }

  @override
  String get conversationLiveNoEdits => 'Počkejte s úpravou, až skončí.';

  @override
  String get finishedSummaryReady => 'Shrnutí je připraveno';

  @override
  String get writingSummaryStatus => 'Vytváří se shrnutí…';

  @override
  String get stillWorkingOnIt => 'Stále na tom pracujeme.';

  @override
  String get deviceReadyToUse => 'Připraveno k použití';

  @override
  String get firmwareUpdateFirmwareTooOld =>
      'Firmware vašeho zařízení je pro tuto aktualizaci příliš starý. Obraťte se na podporu, která vám s aktualizací zařízení pomůže.';

  @override
  String get firmwareUpdateAppRequired =>
      'Tato aktualizace firmwaru vyžaduje novější verzi aplikace Omi. Aktualizujte aplikaci v obchodě s aplikacemi a poté proveďte kontrolu znovu.';

  @override
  String get quietPayerTitle => 'Žádné nahrávky za 5 dní';

  @override
  String get quietPayerMessage => 'Zkontrolujte svůj Omi.';

  @override
  String get quietPayerCheck => 'Zkontrolovat';

  @override
  String get playManageSubscription => 'Spravovat předplatné';

  @override
  String get playBilledByGoogle => 'Účtováno přes Google Play';

  @override
  String get playPurchasePending => 'Platba čeká na vyřízení. Omi Pro začne, jakmile ji Google Play potvrdí.';

  @override
  String get playRestoreOtherSignIn =>
      'Omi Pro máte na jiném účtu. Přihlaste se účtem použitým při nákupu nebo kontaktujte podporu.';

  @override
  String get playRestoreUnavailable => 'Nákup se nepodařilo ověřit. Zkuste to znovu nebo kontaktujte podporu.';

  @override
  String get playRestoreSwitch => 'Přepnout účet';

  @override
  String get playRestoreSupport => 'Kontaktovat podporu';

  @override
  String get playPurchaseOtherAccount => 'Tento nákup v Google Play patří jinému účtu Omi.';

  @override
  String get playPurchaseNotConfirmed => 'Nákup se zatím nepodařilo potvrdit. Zkusíme to znovu automaticky.';

  @override
  String get playRenewalTerms =>
      'Automaticky se obnovuje za uvedenou cenu, dokud ho nezrušíte. Spravovat nebo zrušit ho můžete kdykoli v Google Play.';

  @override
  String get playPaidAppUnavailable => 'Na Androidu není k dispozici';

  @override
  String get pageNotAvailableInApp => 'Tato stránka není v aplikaci dostupná.';

  @override
  String get shopOrderPlacedCheckEmail => 'Objednávka byla odeslána. Potvrzení najdete v e-mailu.';

  @override
  String get prepaidCodeOnlyEntry => 'Uplatnit předplacený kód';

  @override
  String get prepaidCodeOnlyDiscountError => 'Zde lze uplatnit pouze plně předplacené kódy.';

  @override
  String get prepaidCodeEntry => 'Máte kód?';

  @override
  String get prepaidCodeTitle => 'Uplatnit kód';

  @override
  String get prepaidCodeFieldHint => 'Zadejte svůj kód';

  @override
  String get prepaidCodeRedeem => 'Uplatnit';

  @override
  String get prepaidCodeRedeemed => 'Kód uplatněn';

  @override
  String prepaidCodeResult(String reason) {
    String _temp0 = intl.Intl.selectLogic(
      reason,
      {
        'invalid': 'Tento kód není platný. Zkontrolujte ho a zkuste to znovu.',
        'used': 'Tento kód už byl použit.',
        'expired': 'Platnost tohoto kódu vypršela.',
        'hasPlan': 'Už máte plán. Váš kód nebyl použit. Uplatněte ho, až váš plán skončí.',
        'notPrepaid': 'Tento kód zde nelze uplatnit. Použijte ho při výběru plánu.',
        'notEligible': 'Tento kód nelze použít v tomto účtu.',
        'rateLimited': 'Příliš mnoho pokusů. Zkuste to později.',
        'other': 'Něco se pokazilo. Zkuste to znovu.',
      },
    );
    return '$_temp0';
  }

  @override
  String get playStripeBilledOnWeb => 'Účtováno přes omi.me. Zrušit můžete kdykoli zde.';

  @override
  String get playStripeBilledOnWebShort => 'Účtováno přes omi.me.';

  @override
  String playStripePlanPaused(String plan) {
    return 'Váš tarif $plan je pozastaven.';
  }

  @override
  String get firmwareNewestSupportedForDevice => 'Vaše zařízení už používá nejnovější podporovanou verzi firmwaru';

  @override
  String get firmwareSyncRecordingsFirstTitle => 'Nejprve synchronizujte své nahrávky';

  @override
  String get firmwareSyncRecordingsFirstMessage =>
      'Některé nahrávky jsou stále ve vašem zařízení. Počkejte, až se synchronizují do telefonu, a potom spusťte aktualizaci.';

  @override
  String get deleteFromServerTitle => 'Smazat všude?';

  @override
  String get deleteFromServerMessage =>
      'Tento záznam je nahraný, ale ještě nebyl přepsán. Smazáním se trvale vymaže i kopie na serverech Omi, takže nikdy nebude přepsán. Tuto akci nelze vrátit zpět.';

  @override
  String get deletedRecordingAlreadyTranscribed => 'Už byl přepsán. Chcete-li ho odstranit, smažte jeho konverzaci.';

  @override
  String get deletedRecordingWillBeProcessed =>
      'Zpracování tohoto záznamu bude pokračovat. Konverzaci můžete smazat, až se objeví.';

  @override
  String get deleteRecordingKeepsConversation =>
      'Smazáním zde odstraníte kopii z telefonu. Konverzace již přepsaných záznamů zůstanou zachovány.';

  @override
  String get batteryRestartToRefresh => 'Restartujte Omi pro obnovení údaje';

  @override
  String get transcriptHoldLineHint => 'Podržením řádku pojmenujete, kdo mluví.';

  @override
  String get experimentalDesign => 'Experimentální design';

  @override
  String get experimentalDesignDescription => 'Vyzkoušejte nový design před vydáním.';

  @override
  String get endConversationShort => 'Ukončit';

  @override
  String get storageUploadedTitle => 'Již nahráno';

  @override
  String get storageUploadedSubtitle => 'Již přepsáno. Smazáním kopie v telefonu nic neztratíte.';

  @override
  String get storageFreeUpSpace => 'Uvolnit prostor';

  @override
  String get storageNotUploadedTitle => 'Zatím nenahráno';

  @override
  String get storageNotUploadedWarning => 'Smazáním se tento zvuk nenávratně ztratí.';

  @override
  String get storageDeleteEverything => 'Smazat vše';

  @override
  String storageFreeUpTitle(String duration) {
    return 'Uvolnit $duration?';
  }

  @override
  String get storageFreeUpMessage => 'Smaže kopii již přepsaného zvuku v tomto telefonu. Vaše konverzace zůstanou.';

  @override
  String get storageDeletePendingMessage =>
      'Tento zvuk nebyl nahrán, takže jej nelze obnovit. Během mazání se synchronizace pozastaví.';

  @override
  String storageDeleteAllTitle(String duration) {
    return 'Smazat celých $duration zvuku?';
  }

  @override
  String storageDeleteAllMessage(String duration) {
    return 'Zahrnuje $duration, které nebylo nahráno a nelze jej obnovit. Během mazání se synchronizace pozastaví.';
  }

  @override
  String get storageDeleteAllUploadedMessage =>
      'Smaže všechny nahrávky uložené v tomto telefonu. Vaše konverzace zůstanou.';

  @override
  String get storageClearStopping => 'Zastavování synchronizace…';

  @override
  String storageClearDeleting(String progress) {
    return 'Mazání… $progress';
  }

  @override
  String get storageClearVerifying => 'Kontrola, co zbývá…';

  @override
  String storageClearDone(String duration) {
    return 'Smazáno $duration';
  }

  @override
  String storageClearPartial(String deleted, String remaining) {
    return 'Smazáno $deleted. $remaining se nepodařilo smazat.';
  }

  @override
  String storageClearOmiUnreachable(String duration) {
    return '$duration je stále na vašem Omi. Připojte jej a zkuste to znovu.';
  }

  @override
  String get storageClearFailed => 'Smazání se nepodařilo. Zkuste to znovu.';

  @override
  String get syncDetailsBeingChecked => 'Záložní kopie uložených konverzací';

  @override
  String get consentPromisesTitle => 'Vaše konverzace zůstávají vaše';

  @override
  String get consentPromiseEncrypted => 'Šifrují se při přenosu i při uložení.';

  @override
  String get consentPromiseOpenSource => 'Omi je open source, takže si každý může ověřit, co dělá.';

  @override
  String get consentPromiseDeleteAnytime => 'Kdykoli smažte jakoukoli konverzaci nebo všechna svá data.';

  @override
  String get consentPromiseNoTraining => 'Naši AI partneři netrénují své modely na vašich konverzacích.';

  @override
  String get permissionPrimingBlocked => 'Toto je vypnuté v Nastavení. Chcete-li to používat, zapněte to tam.';

  @override
  String get permissionPrimingNotificationsTitle => 'Dostávejte následná připomenutí hned, jak budou připravena';

  @override
  String get permissionPrimingNotificationsBody =>
      'Omi posílá souhrny konverzací, připomenutí úkolů a odpovědi z vašich aplikací. Toto můžete kdykoli změnit v Nastavení.';

  @override
  String get permissionPrimingNotificationsCta => 'Povolit oznámení';

  @override
  String get permissionPrimingNotificationsSample => 'Váš chat se Sam: 3 následné zprávy k odeslání';

  @override
  String get permissionPrimingLocationTitle => 'Pamatujte si, kde se co stalo';

  @override
  String get permissionPrimingLocationBody =>
      'Omi používá vaši polohu k zaznamenání, kde konverzace proběhly, a k poskytování místních odpovědí v chatu (například počasí a okolní místa) pomocí AI a vyhledávání na webu. Toto můžete kdykoli změnit v Nastavení.';

  @override
  String get permissionPrimingLocationCta => 'Povolit přístup k poloze';

  @override
  String get permissionPrimingLocationSample => 'Káva se Sam · Centrum';

  @override
  String get permissionPrimingBackgroundTitle => 'Nechte Omi běžet na pozadí';

  @override
  String get pairingHavingTrouble => 'Máte potíže?';

  @override
  String get pairingHoldCloseTitle => 'Podržte Omi blízko telefonu';

  @override
  String get pairingLookingForOmi => 'Hledání zařízení Omi…';

  @override
  String get pairingConnecting => 'Připojování…';

  @override
  String get pairingConnected => 'Připojeno';

  @override
  String get pairingClosedCheckLight => 'Nesvítí? Jednou stiskněte tlačítko a zapněte ho.';

  @override
  String get pairingClosedCheckCharge => 'Pořád nesvítí? Nabíjejte ho pár minut.';

  @override
  String get pairingClosedCheckNear => 'Přidržte zařízení u telefonu a zkuste to znovu.';

  @override
  String get pairingPickerClosed => 'Není vybráno žádné zařízení.';

  @override
  String get pairingReadyTitle => 'Váš Omi je připraven';

  @override
  String get firstMemoryListeningDevice => 'Naslouchá přes zařízení Omi';

  @override
  String get firstMemoryListeningPhone => 'Naslouchá přes telefon';

  @override
  String get firstMemoryMicrophoneNeeded => 'Omi potřebuje váš mikrofon, aby vás slyšel.';

  @override
  String get firstMemoryAllowMicrophone => 'Povolit mikrofon';

  @override
  String get firstMemoryCouldNotStart => 'Omi nemohl začít naslouchat. Zatím to můžete přeskočit.';

  @override
  String get firstMemoryFreeTalkTitle => 'Řekněte Omi něco o svém týdnu';

  @override
  String get firstMemoryFreeTalkDevice => 'Prostě mluvte. Váš Omi už naslouchá, žádná tlačítka nejsou potřeba.';

  @override
  String get firstMemoryFreeTalkPhone => 'Prostě mluvte. Omi zatím naslouchá přes váš telefon.';

  @override
  String get firstMemoryFreeTalkHints =>
      'Například: na čem pracujete, co rádi děláte ve volném čase nebo koho tento týden uvidíte.';

  @override
  String get firstMemoryTranscriptPlaceholder => 'Vaše slova se tu budou zobrazovat, když budete mluvit.';

  @override
  String get pairingAddDevice => 'Přidat zařízení';

  @override
  String get pairingAddDeviceHint =>
      'Zapněte zařízení a podržte ho blízko telefonu, potom klepněte na „Přidat zařízení“.';

  @override
  String get pairingLookingForDevice => 'Hledání vašeho zařízení…';

  @override
  String get pairingConnectFailed =>
      'Připojení se nezdařilo. Zkontrolujte, zda svítí červeně a je vedle telefonu, nebo vyberte jiné zařízení.';

  @override
  String get pairingPickerUnavailable => 'Nepodařilo se nám zahájit připojování. Zkuste to za chvíli znovu.';

  @override
  String get pairingSetupFailed => 'Nastavení nebylo dokončeno. Nechte zařízení blízko telefonu a zkuste to znovu.';

  @override
  String get deviceOnboardingSkipStep => 'Přeskočit tento krok';

  @override
  String get voiceProfileNotesOnTheWay => 'Vaše poznámky míří na Domů';

  @override
  String get voiceProfileRecordingInProgress =>
      'Omi právě nahrává konverzaci. Otevřete ji nahoře na obrazovce Domů a klepněte na „Ukončit konverzaci“, pak se vraťte, abyste Omi naučili svůj hlas.';

  @override
  String playbackSkipBack(String seconds) {
    return 'Zpět o $seconds sekund';
  }

  @override
  String playbackSkipForward(String seconds) {
    return 'Vpřed o $seconds sekund';
  }

  @override
  String speakerTalkTime(String duration) {
    return 'Doba mluvení $duration';
  }

  @override
  String speakerClipPlay(String time) {
    return 'Přehrát ukázku v $time';
  }

  @override
  String get speakerClipStop => 'Zastavit ukázku';

  @override
  String playbackSpeedChange(String speed) {
    return 'Změnit rychlost na $speed';
  }

  @override
  String get deviceCatchUpFromOmi => 'z vašeho Omi';

  @override
  String get deviceNotUploading => 'Neodesílá se';

  @override
  String get deviceSafeOnPhone => 'bezpečně v tomto telefonu';

  @override
  String deviceUploadingQueue(String duration) {
    return 'Nahrává se $duration';
  }

  @override
  String get onTheWayMovingFromOmi =>
      'Přenáší se zvuk z vašeho Omi do tohoto telefonu. Konverzace se budou zobrazovat, jakmile dorazí.';

  @override
  String get uploadsNotGoingThrough => 'Nahrávání se nedaří';

  @override
  String uploadsSafeOnPhone(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Nahrávky jsou bezpečně v tomto telefonu. Počet nahrávek: $count. Omi to dál zkouší automaticky.',
      one: '1 nahrávka je bezpečně v tomto telefonu. Omi to dál zkouší automaticky.',
    );
    return '$_temp0';
  }

  @override
  String get syncDetailsCouldNotUpload => 'Nepodařilo se nahrát';

  @override
  String get localAudioKeepRecent => 'Posledních 7 dní';

  @override
  String get localAudioKeepAlways => 'Vždy';

  @override
  String get localAudioKeepRecentSubtitle => 'Nedávné konverzace se přehrávají okamžitě. Až 2 GB.';

  @override
  String get localAudioKeepAlwaysSubtitle => 'Každá nahrávka zůstane v tomto telefonu.';

  @override
  String get syncCardNoNewRecordings => 'Žádné nové nahrávky k synchronizaci';

  @override
  String get deviceAlsoCatchingUp => 'také se přenáší z vašeho Omi';

  @override
  String localAudioKeepDays(int days) {
    return '$days dní';
  }

  @override
  String get localAudioKeepUntilDeleted => 'Do smazání';

  @override
  String get localAudioKeepCurrentSubtitle => 'Vaše aktuální nastavení. Změníte ho výběrem možnosti níže.';

  @override
  String get localAudioKeepRecentConfirmTitle => 'Uchovávat jen posledních 7 dní?';

  @override
  String get localAudioKeepRecentConfirmMessage =>
      'Zvuk starší než 7 dní bude z tohoto telefonu odstraněn. Vaše konverzace zůstanou a zůstanou i kopie zvuku, které Omi uchovává v cloudu.';

  @override
  String get localAudioKeepRecentConfirmAction => 'Odstranit starší zvuk';

  @override
  String homeLockedTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count nahrávek čeká',
      one: '1 nahrávka čeká',
    );
    return '$_temp0';
  }

  @override
  String get homeLockedSubtitle => 'Bezpečně uloženo · odemkněte pro čtení';

  @override
  String get homeLockedSubtitleNoPlans => 'Bezpečně uloženo · zpracování pozastaveno';

  @override
  String homeOlderNotesTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Starší poznámky: $count',
      one: '1 starší poznámka',
    );
    return '$_temp0';
  }

  @override
  String get homeOlderNotesSubtitle => 'Starší než 30 dní · nesmazáno';

  @override
  String get olderNotesTitle => 'Starší než 30 dní';

  @override
  String get olderNotesPlan => 'Bezplatný tarif zobrazuje poznámky za posledních 30 dní. Pro znovu zobrazí i starší.';

  @override
  String get freeHistoryNoticeTitle => 'Starší poznámky budou vyžadovat Pro';

  @override
  String freeHistoryNoticeBody(String date, int days, String page) {
    return 'Od $date zobrazuje bezplatný tarif poznámky za posledních $days dní. Starší poznámky jsou skryté, ne smazané. Pro je znovu zobrazí všechny. Vše můžete kdykoli exportovat v Nastavení, v části $page.';
  }

  @override
  String olderNotesSafe(String page) {
    return 'Nic není smazáno. Vše můžete exportovat v Nastavení, v části $page.';
  }

  @override
  String get homeTakingLonger => 'Trvá to déle než obvykle';

  @override
  String get homeFinishingOpensWhenReady => 'Otevře se, jakmile bude připravena';

  @override
  String get activityOnThisPhone => 'V tomto telefonu';

  @override
  String activityUnlinkedRecordings(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Neznáme účet, ze kterého bylo na tomto telefonu pořízeno $count nahrávek. Zůstávají v telefonu.',
      many: 'Neznáme účet, ze kterého bylo na tomto telefonu pořízeno $count nahrávek. Zůstávají v telefonu.',
      few: 'Neznáme účet, ze kterého byly na tomto telefonu pořízeny $count nahrávky. Zůstávají v telefonu.',
      one: 'Neznáme účet, ze kterého byla na tomto telefonu pořízena $count nahrávka. Zůstává v telefonu.',
    );
    return '$_temp0';
  }

  @override
  String activityOnThisPhoneSummary(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count nahrávek, uložených jen v tomto telefonu',
      one: '1 nahrávka, uložená jen v tomto telefonu',
    );
    return '$_temp0';
  }

  @override
  String get activityTranscribeAll => 'Přepsat vše';

  @override
  String homeRowCouldNotFinish(String title) {
    return 'Nepodařilo se dokončit „$title“';
  }

  @override
  String get homeRowCouldNotFinishUntitled => 'Nepodařilo se dokončit konverzaci';

  @override
  String get homeRecordingCouldNotSend => 'Nahrávku se nepodařilo odeslat';

  @override
  String get cancelCheckMyOmi => 'Zkontrolovat můj Omi';

  @override
  String get firstMemoryKeepTalking => 'Pokračujte v mluvení…';

  @override
  String get firstMemoryGotYourVoice => 'Rozpoznali jsme váš hlas';

  @override
  String paywallTrialPerMonth(String price) {
    return '$price/měs.';
  }

  @override
  String paywallTrialSavePercent(int percent) {
    return 'Ušetřete $percent%';
  }

  @override
  String get deviceOnboardingEndConversationSaved => 'Uloženo. Začala nová konverzace.';

  @override
  String get deviceOnboardingDoubleTapMute => 'Ztlumit / Zrušit ztlumení';

  @override
  String get pairingWakeStepPress => 'Stiskněte tlačítko, dokud Omi nezavibruje.';

  @override
  String get pairingWakeStepLight =>
      'Hledejte červené světlo, které může svítit nepřetržitě nebo blikat. Červená znamená, že je zařízení zapnuté a připravené ke spárování. Už svítí červeně? Máte hotovo.';

  @override
  String get pairingWakeStepClose => 'Držte ho vedle telefonu a klepněte na Pokračovat.';

  @override
  String get pairingChooseDifferentDevice => 'Vybrat jiné zařízení';

  @override
  String get pairingStillConnecting => 'Stále se připojuje… Zkontrolujte, zda svítí červeně a je hned vedle telefonu.';

  @override
  String get pairingSwitchingDevice => 'Ukončujeme toto připojení…';

  @override
  String get pairingHelpTitle => 'Nápověda ke spárování';

  @override
  String get pairingHelpLightTitle => 'Co znamená světlo';

  @override
  String get pairingHelpLightRed => 'Červená: zapnuto a připraveno ke spárování';

  @override
  String get pairingHelpLightBlinking => 'Blikající červená: zapnuto, čeká se na nastavení hodin telefonem';

  @override
  String get pairingHelpLightBlue => 'Modrá: připojeno k telefonu';

  @override
  String get pairingHelpLightOff =>
      'Bez světla: zařízení je vypnuté nebo má vybitou baterii. Několik minut ho nabíjejte.';

  @override
  String get pairingHelpPowerTitle => 'Zapnutí a vypnutí';

  @override
  String get pairingHelpTurnOn => 'Zapnutí: stiskněte tlačítko, dokud Omi nezavibruje.';

  @override
  String get pairingHelpTurnOff => 'Vypnutí: podržte tlačítko 3 sekundy.';

  @override
  String get pairingHelpWaitAfterOff => 'Právě jste ho vypnuli? Před opětovným zapnutím několik sekund počkejte.';

  @override
  String get pairingHelpStillTitle => 'Stále se nedaří připojit?';

  @override
  String get pairingHelpKeepClose => 'Držte Omi hned vedle telefonu a zapněte Bluetooth.';

  @override
  String get pairingHelpRestart => 'Vypněte a znovu zapněte Omi a pak to zkuste znovu.';

  @override
  String get pairingHelpOtherDevices => 'Používáte jiné zařízení? Zobrazit všechna podporovaná zařízení';

  @override
  String get connectClaudeTitle => 'Připojit Claude';

  @override
  String get connectClaudeStepCopy => 'Zkopírujeme odkaz na server Omi';

  @override
  String get connectClaudeStepAdd => 'Vložte ho do vlastního konektoru';

  @override
  String get connectClaudeStepApprove => 'Klepněte na „Přidat“, potom na „Připojit“ a přihlaste se do Omi';

  @override
  String get connectClaudeStepRoutine => 'Zadejte název Omi a vložte, co jsme zkopírovali';

  @override
  String get connectClaudeStepApi => 'Klepněte na API a potom na „Vytvořit“';

  @override
  String get connectClaudeStepToken => 'Zkopírujte token, vraťte se a vložte ho';

  @override
  String get connectClaudePasteEmpty => 'Není co vložit. Nejdřív to zkopírujte v Claude.';

  @override
  String get connectClaudeTokenMissing => 'To není token. Zkopírujte ho v Claude a vložte ho sem.';

  @override
  String get connectClaudeRejected => 'Claude tento token nepřijal. Vytvořte v Claude nový a vložte ho.';

  @override
  String get connectClaudeStepLink => 'Klepněte na „Hotovo“, zkopírujte odkaz API, vraťte se a vložte ho';

  @override
  String get connectClaudeLinkMissing => 'To není odkaz API. Zkopírujte ho v Claude a vložte ho sem.';

  @override
  String get connectClaudeOpen => 'Zkopírovat odkaz a otevřít Claude';

  @override
  String get disconnectClaude => 'Odpojit Claude';

  @override
  String get disconnectClaudeQuestion => 'Odpojit Claude?';

  @override
  String get disconnectClaudeMessage => 'Claude už nebude moct číst vaše vzpomínky, konverzace ani úkoly v Omi.';

  @override
  String connectClaudeClientIdHint(String clientId) {
    return 'Pokud Claude požádá o OAuth Client ID, zadejte $clientId a tajný klíč klienta nechte prázdný.';
  }

  @override
  String get connectAiPromptGearHint => 'ChatGPT, Claude nebo své agenty můžete připojit kdykoli v Nastavení.';

  @override
  String get recapNotifyTitle => 'Váš denní přehled je připraven';

  @override
  String get recapNotifyBody =>
      'Omi shrnuje váš den: nejdůležitější okamžiky, rozhodnutí a úkoly. Zapněte si oznámení, abyste měli každé shrnutí k dispozici hned, jakmile bude připravené.';

  @override
  String get recapNotifyAllow => 'Zapnout oznámení';

  @override
  String get livePreviewLiveTextReason => 'Sledujte, jak se vaše slova objevují, když mluvíte.';

  @override
  String paywallTrialFirstChargeOn(String date) {
    return 'Pokud začnete dnes, první platba kolem $date';
  }

  @override
  String get storageDeleteFromPhone => 'Smazat z tohoto telefonu';

  @override
  String get storageDeleteFromOmi => 'Smazat z vašeho Omi';

  @override
  String storageDeletePhoneTitle(String duration) {
    return 'Smazat $duration z tohoto telefonu?';
  }

  @override
  String storageDeleteOmiTitle(String duration) {
    return 'Smazat $duration z vašeho Omi?';
  }

  @override
  String get pairingYourDevices => 'Vaše zařízení';

  @override
  String get pairingYourDevicesHint => 'Klepněte na zařízení, které chcete připojit.';

  @override
  String get pairingDeviceNearby => 'Nablízku';

  @override
  String get pairingDeviceNotNearby => 'Není nablízku';

  @override
  String get pairingDeviceChecking => 'Kontrola…';

  @override
  String get pairingDeviceCurrent => 'Aktuální zařízení';

  @override
  String get pairingDeviceCouldNotConnect => 'Nepodařilo se připojit';

  @override
  String get pairingDeviceOptions => 'Možnosti zařízení';

  @override
  String get pairingRemoveDevice => 'Odebrat z Omi';

  @override
  String get pairingRemoveDeviceFailed =>
      'Toto zařízení se nepodařilo odebrat. Zkuste to znovu nebo ho odeberte v Nastavení > Omi > Příslušenství.';

  @override
  String get pairingPairNewDevice => 'Spárovat nové zařízení';

  @override
  String get pairingNewDeviceHint =>
      'Už jste zařízení dříve připojovali? Vyberte ho výše. U nového zařízení ho zapněte a držte ho blízko telefonu.';

  @override
  String get voiceSetupTitle => 'Naučte Omi rozpoznávat hlasy';

  @override
  String voiceSetupProgress(int done, int total) {
    return 'Hotovo: $done/$total';
  }

  @override
  String get voiceSetupReadyTitle => 'Rozpoznávání hlasu je zapnuté';

  @override
  String voiceSetupReadyCount(int count, int total) {
    return 'Hlasy, které Omi rozpozná: $count/$total';
  }

  @override
  String get voiceSetupOwnVoice => 'Váš hlas';

  @override
  String get voiceSetupOwnVoiceDone => 'Omi zná váš hlas';

  @override
  String get voiceSetupOwnVoiceTodo => 'Aby si vás Omi nespletl s někým jiným';

  @override
  String get voiceSetupCloudAudio => 'Zvuk v cloudu';

  @override
  String get voiceSetupCloudAudioDone => 'Nahrávky se ukládají, aby se z nich Omi mohl učit';

  @override
  String get voiceSetupCloudAudioTodo => 'Omi se učí každý hlas z uložených nahrávek';

  @override
  String get voiceSetupRemember => 'Pamatovat si hlasy lidí, které pojmenujete';

  @override
  String get voiceSetupRememberDone => 'Omi uchovává krátký vzorek hlasu každého člověka, kterého pojmenujete';

  @override
  String get voiceSetupRememberTodo => 'Omi uchovává krátký vzorek, když někoho pojmenujete';

  @override
  String get voiceSetupTurnOn => 'Zapnout';

  @override
  String get voiceSetupTeach => 'Naučit Omi';

  @override
  String voiceBlockerRememberDetail(String name) {
    return 'Zapněte to, aby Omi příště rozpoznal $name.';
  }

  @override
  String get voiceBlockerCloudTitle => 'Zvuk v cloudu je vypnutý';

  @override
  String voiceBlockerCloudDetail(String name) {
    return 'Omi se učí hlasy z uložených nahrávek. Zapněte zvuk v cloudu, aby mohl rozpoznat $name.';
  }

  @override
  String get voiceNotSaved => 'Hlas nebyl uložen';

  @override
  String get personVoiceSection => 'Hlas';

  @override
  String personVoiceRecognized(String name) {
    return 'Omi rozpozná hlas osoby $name';
  }

  @override
  String personVoiceLearning(String name) {
    return 'Omi se učí hlas osoby $name…';
  }

  @override
  String get personVoiceNoSample => 'Zatím žádný vzorek hlasu';

  @override
  String personVoiceNoSampleDetail(String name) {
    return 'Označte $name v konverzaci a Omi uchová krátký vzorek hlasu.';
  }

  @override
  String personVoiceNeedsSeconds(int seconds, String name) {
    return 'Ještě asi $seconds s čisté řeči od $name a bude to stačit.';
  }

  @override
  String confidenceNextVoiceSetup(String name) {
    return 'Omi potřebuje také vzorek hlasu osoby $name. Nejdřív dokončete nastavení hlasu v sekci Lidé.';
  }

  @override
  String confidenceNextVoiceLabel(String name) {
    return 'Omi potřebuje také vzorek hlasu osoby $name. Označte ji v konverzaci.';
  }

  @override
  String peopleDeletePartial(int deleted, int total) {
    return 'Nepodařilo se smazat všechny: smazáno $deleted/$total. Zkuste znovu smazat zbytek.';
  }

  @override
  String get voiceProfileEndToTeach =>
      'Omi právě nahrává konverzaci. Ukončete ji a Omi ji jako obvykle uloží a pak začne poslouchat váš hlas.';

  @override
  String get voiceProfileEndAndTeach => 'Ukončit konverzaci a učit';

  @override
  String get voiceProfileOmiPaused => 'Váš Omi je pozastaven. Obnovte nahrávání, abyste Omi naučili svůj hlas.';

  @override
  String get voiceProfileCouldNotResume => 'Nahrávání se nepodařilo obnovit. Zkuste to znovu.';

  @override
  String get voiceProfileCouldNotEnd => 'Konverzaci se nepodařilo ukončit. Zkuste to znovu.';

  @override
  String get voiceSetupReadyEmpty => 'Během konverzace vyslovte něčí jméno a Omi se naučí daný hlas';

  @override
  String get storageOnThisPhone => 'V tomto telefonu';

  @override
  String get storageOnYourOmi => 'Na vašem Omi';

  @override
  String storageOnPhoneAndOmi(String phone, String device) {
    return 'V tomto telefonu $phone · Na vašem Omi $device';
  }

  @override
  String storageDeletePendingTitle(String duration) {
    return 'Smazat $duration zvuku?';
  }

  @override
  String phoneKeptAudioTitle(String duration) {
    return '$duration ve vašem telefonu';
  }

  @override
  String get phoneKeptAudioSubtitle =>
      'Omi to ponechal na vašem telefonu. Váš telefon ho přepisuje zdarma, když se nabíjí.';

  @override
  String get phoneKeptAudioTranscribing => 'Probíhá přepis v tomto telefonu…';

  @override
  String get phoneKeptAudioSettingUp => 'Připravuje se přepis v telefonu';

  @override
  String get phoneKeptAudioWaitingForWifi => 'Připojte se k Wi-Fi a nastavte přepis v telefonu';

  @override
  String get phoneKeptAudioUnsupported =>
      'Tento telefon neumí přepisovat na zařízení. Upgradujte na Omi Pro pro přepis v cloudu.';

  @override
  String get processOnPhoneNow => 'Přepsat na tomto telefonu';

  @override
  String get useThisMonthsMinutes => 'Použít minuty na tento měsíc';

  @override
  String get phoneKeptUploadStarted => 'Nahrávání s využitím minut na tento měsíc';

  @override
  String cloudHeldAudioTitle(String duration) {
    return '$duration čeká';
  }

  @override
  String get heldAudioWaitingTitle => 'Čeká na zpracování';

  @override
  String get heldAudioWaitingStatus => 'Čeká na zpracování';

  @override
  String get heldAudioKeptNotice => 'Uloženo ve vašem telefonu. Naše servery ji uchovávají 60 dní.';

  @override
  String get heldAudioUpgradeToProcess => 'Upgradujte pro okamžité zpracování';

  @override
  String get cloudHeldAudioBody => 'Zpracování nyní využije minuty na tento měsíc, nejnovější nahrávky jako první.';

  @override
  String get cloudHeldAudioProcessing => 'Zpracovává se';

  @override
  String heldProcessStarted(String duration) {
    return 'Zpracovává se $duration';
  }

  @override
  String heldProcessPartial(String processed, String left) {
    return 'Zpracovává se $processed. Na $left už minuty na tento měsíc nestačí.';
  }

  @override
  String get heldProcessNoMinutes => 'Na tento měsíc už nezbývají žádné minuty';

  @override
  String get heldProcessNothingWaiting => 'Nic nečeká na zpracování';

  @override
  String get onDeviceChargingOnly => 'Stahovat jen při nabíjení';

  @override
  String get onDeviceModelChoice => 'Model';

  @override
  String get onDeviceModelChoiceBody => 'Každý model podporuje jiné jazyky. Stáhne se jen ten, který používáte.';

  @override
  String get onDeviceModelAuto => 'Automaticky';

  @override
  String onDeviceModelAutoValue(String model) {
    return 'Automaticky ($model)';
  }

  @override
  String onDeviceModelAutoBody(String model) {
    return 'Vybere model podle jazyka přepisu. Používáte $model.';
  }

  @override
  String get onDeviceModelParakeetBody =>
      '25 evropských jazyků včetně angličtiny, španělštiny, francouzštiny, němčiny, italštiny, portugalštiny, polštiny, nizozemštiny, ruštiny a ukrajinštiny.';

  @override
  String get onDeviceModelSenseVoiceBody => 'Čínština, kantonština, japonština, korejština a angličtina.';

  @override
  String get onDeviceModelWhisperSmallBody =>
      'Téměř 100 jazyků. Použijte ho, pokud ostatní modely váš jazyk nepodporují.';

  @override
  String get onDeviceModelWhisperBaseBody => 'Téměř 100 jazyků. Menší a rychlejší, ale méně přesný.';

  @override
  String get onDeviceModelLowMemory =>
      'Tento telefon má méně než 6 GB paměti, proto používá Whisper base místo větších modelů.';

  @override
  String get onDeviceModelSwitchTitle => 'Přepnout model pro rozpoznávání řeči?';

  @override
  String onDeviceModelSwitchMessage(String model, String size) {
    return 'Současný model bude z tohoto telefonu smazán a stáhne se $model ($size).';
  }

  @override
  String get onDeviceModelSwitch => 'Přepnout';

  @override
  String get firmwareBatteryNeedsCharger =>
      'Pro aktualizaci položte Omi na nabíječku. Údaj o baterii může být zastaralý.';

  @override
  String get pairingDeviceStillConnecting => 'Stále se připojuje · držte zařízení u telefonu';

  @override
  String get pairingDeviceTapToRetry => 'Klepnutím to zkusíte znovu';

  @override
  String get pairingStopConnecting => 'Zastavit připojování';

  @override
  String pairingNotNearbyCount(int count) {
    return 'Mimo dosah ($count)';
  }

  @override
  String get recapRecordedTitle => 'Nahráno';

  @override
  String get recapRecordedExplainer => 'Řeč nahraná v konverzacích tohoto souhrnu.';

  @override
  String get recapScreenTimeTitle => 'Čas u obrazovky';

  @override
  String get recapScreenTimeExplainer => 'Z Omi pro Mac. Přestávky delší než 5 minut se nezapočítávají.';

  @override
  String get recapNoMemories => 'Žádné nové vzpomínky v tomto souhrnu.';

  @override
  String get recapNoTasks => 'Žádné nové úkoly v tomto souhrnu.';

  @override
  String get newOwnerOfferTitle => 'Než odejdete';

  @override
  String get newOwnerOfferSubtitle => 'Získejte první rok Omi Pro za jednorázovou cenu pro nové majitele.';

  @override
  String get newOwnerOfferPeriod => 'za první rok';

  @override
  String newOwnerOfferThen(String regular) {
    return 'Poté $regular/rok. Zrušte kdykoli.';
  }

  @override
  String newOwnerOfferEnds(String date) {
    return 'Nabídka končí $date';
  }

  @override
  String get newOwnerOfferCta => 'Využít nabídku';

  @override
  String newOwnerOfferFinePrint(String price, String regular) {
    return 'Dnes bude strženo $price. Předplatné se obnoví za $regular/rok, pokud ho nezrušíte v „Nastavení > Plán a využití“.';
  }

  @override
  String newOwnerOfferRowMinutesMeta(String price, String date) {
    return 'První rok Pro za $price do $date';
  }

  @override
  String get newOwnerOfferLastDayTitle => 'Poslední den ceny pro nové majitele';

  @override
  String newOwnerOfferLastDayMeta(String price, String date) {
    return 'Cena $price za první rok Pro končí $date';
  }

  @override
  String get connectAgentAdd => 'Přidat agenta';

  @override
  String get connectAgentAddTitle => 'Přidat agenta';

  @override
  String get connectAgentAddHint => 'Claude Code, Codex, můj asistent…';

  @override
  String get connectAgentAddNameEmpty => 'Zadejte název agenta.';

  @override
  String connectAgentAddNameTooLong(int max) {
    return 'Použijte $max znaků nebo méně.';
  }

  @override
  String get connectAgentAddNameReserved => 'Použijte název bez „(Omi app)“.';

  @override
  String connectAgentAddNameTaken(String name) {
    return 'Agenta s názvem $name už máte připojeného. Otevřete ho raději ze seznamu.';
  }

  @override
  String get connectAgentKeyCopiedNote =>
      'Klíč byl zkopírován. Vložte ho jen do trezoru tajemství vašeho agenta a poté vymažte schránku.';

  @override
  String get connectAgentCopyKeyQuestion => 'Zkopírovat samotný klíč?';

  @override
  String connectAgentCopyKeyMessage(String name) {
    return 'Kdokoli s tímto klíčem může číst vaše vzpomínky a konverzace v Omi, dokud ho neodvoláte. Vložte ho jen do trezoru tajemství agenta $name, nikdy do chatu.';
  }

  @override
  String get connectAgentCopyKey => 'Kopírovat klíč';

  @override
  String get connectAgentKeyWhat => 'Klíč';

  @override
  String disconnectAgentQuestion(String name) {
    return 'Odpojit $name?';
  }

  @override
  String get connectMuseStepPrompt => 'Vložte výzvu do Muse';

  @override
  String get connectMuseStepClientId => 'Zadejte ID klienta Omi';

  @override
  String get connectMuseStepApprove => 'Otevřete odkaz a přihlaste se do Omi';

  @override
  String get connectMuseCopyClientId => 'Kopírovat ID klienta';

  @override
  String get connectMuseClientIdWhat => 'ID klienta';

  @override
  String get homeAgentCardTitle => 'Připojit k Omi AI nástroje, které už používáte';

  @override
  String get onboardingAiToolsTitle => 'Jakou AI používáte?';

  @override
  String get onboardingAiToolsOther => 'Jiné';

  @override
  String get moreAgents => 'Další agenti';

  @override
  String get moreApps => 'Další aplikace';

  @override
  String get connectAgentAgents => 'Agenti';

  @override
  String get connectAgentWaitingToConnect => 'Čeká na připojení';

  @override
  String get connectAgentLinkOnce => 'Odkaz funguje pouze jednou a jeho platnost vyprší po 1 hodině.';

  @override
  String get connectAgentNewLinkShort => 'Nový odkaz';

  @override
  String get onboardingAiToolsNone => 'Nepoužívám AI nástroje';

  @override
  String get onboardingAiToolsPick => 'Vyberte jeden a připojte jej k Omi.';

  @override
  String get deviceLinkNotConnected => 'Nepřipojeno';

  @override
  String deviceLinkNotConnectedSince(String time) {
    return 'Nepřipojeno od $time';
  }

  @override
  String deviceLinkNotNearby(String device) {
    return '$device není poblíž';
  }

  @override
  String get deviceLinkNotNearbyHint => 'Přibližte jej nebo zkontrolujte, zda je nabitý';

  @override
  String get yourDaysTitle => 'Vaše dny';

  @override
  String get yourDaysPreviousWeek => 'Předchozí týden';

  @override
  String get yourDaysNextWeek => 'Další týden';

  @override
  String get yourDaysPreviousMonth => 'Předchozí měsíc';

  @override
  String get yourDaysNextMonth => 'Další měsíc';

  @override
  String get yourDaysLoadFailed => 'Nepodařilo se načíst vaše dny';

  @override
  String get yourDaysCountsPartial => 'V těchto počtech mohou chybět některé konverzace';

  @override
  String get yourDaysAskAboutWeek => 'Zeptat se na tento týden';

  @override
  String get yourDaysTodaySoFar => 'Dnes zatím';

  @override
  String yourDaysRecapTonight(String time) {
    return 'souhrn dnes večer v $time';
  }

  @override
  String get yourDaysNoRecapYet => 'Zatím bez souhrnu';

  @override
  String get yourDaysWriteRecap => 'Napsat souhrn';

  @override
  String get yourDaysWriting => 'Zapisuje se…';

  @override
  String get yourDaysNothingRecorded => 'Nic nenahráno';

  @override
  String get yourDaysLight => 'Málo';

  @override
  String get yourDaysBusy => 'Hodně';

  @override
  String yourDaysDayCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count dny',
      one: '1 den',
    );
    return '$_temp0';
  }

  @override
  String get yourDaysSummarize => 'Shrnout tyto dny';

  @override
  String get yourDaysAsk => 'Zeptat se na ně';

  @override
  String get yourDaysSeeConversations => 'Zobrazit konverzace';

  @override
  String yourDaysSummarizePrompt(String range) {
    return 'Shrň mé dny ($range): co se stalo, jaká rozhodnutí padla a co ještě zůstává otevřené.';
  }

  @override
  String get activityLogTitle => 'Záznam aktivit';

  @override
  String get activityLogChangesTitle => 'Změny od Omi';

  @override
  String get activityLogHistoryTitle => 'Historie zpracování';

  @override
  String get activityLogHistoryEmpty => 'Nic k zobrazení';

  @override
  String get activityLogAllChanges => 'Všechny změny';

  @override
  String activityLogTidiedPeople(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Urovnáno $count osob',
      one: 'Urovnána 1 osoba',
    );
    return '$_temp0';
  }

  @override
  String activityLogChangedMemories(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Aktualizováno $count vzpomínek',
      one: 'Aktualizována 1 vzpomínka',
    );
    return '$_temp0';
  }

  @override
  String activityLogChangedTasks(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Aktualizováno $count úkolů',
      one: 'Aktualizován 1 úkol',
    );
    return '$_temp0';
  }

  @override
  String activityLogFixedTerms(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Opraveno $count pravopisů',
      one: 'Opraven 1 pravopis',
    );
    return '$_temp0';
  }

  @override
  String activityLogChangedConversations(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Aktualizováno $count konverzací',
      one: 'Aktualizována 1 konverzace',
    );
    return '$_temp0';
  }

  @override
  String activityLogMadeChanges(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Provedeno $count změn',
      one: 'Provedena 1 změna',
    );
    return '$_temp0';
  }

  @override
  String dayPageRecordingAt(String time) {
    return 'Nahrávka · $time';
  }

  @override
  String dayPageDreamPeople(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Dream urovnal $count osob',
      one: 'Dream urovnal 1 osobu',
    );
    return '$_temp0';
  }

  @override
  String dayPageDreamChanges(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Dream provedl $count změn',
      one: 'Dream provedl 1 změnu',
    );
    return '$_temp0';
  }

  @override
  String phoneOnlyCardTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count nahrávek jen v tomto telefonu',
      one: '1 nahrávka jen v tomto telefonu',
    );
    return '$_temp0';
  }

  @override
  String phoneOnlySendBefore(String date) {
    return 'Odeslat do $date';
  }

  @override
  String get phoneOnlyTapToTryAgain => 'Klepnutím to zkusíte znovu';

  @override
  String get phoneOnlyRecordingPaused => 'Nahrávání pozastaveno';

  @override
  String get phoneOnlySheetTitle => 'Jen v tomto telefonu';

  @override
  String get phoneOnlySheetBody => 'Omi dokáže přepsat zvuk až 60 dní po nahrání.';

  @override
  String phoneOnlyDaysLeft(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Zbývá $count dní',
      one: 'Zbývá 1 den',
      zero: 'Poslední den',
    );
    return '$_temp0';
  }

  @override
  String get phoneOnlyTranscribeAll => 'Přepsat vše';

  @override
  String get phoneOnlyTranscribeBoth => 'Přepsat obě';

  @override
  String get phoneOnlyRemindLater => 'Připomenout za 3 dny';

  @override
  String get phoneOnlySaveAudio => 'Uložit zvuk';

  @override
  String get phoneOnlySaveAll => 'Uložit vše';

  @override
  String get phoneOnlySaveFailed => 'Uložení zvuku se nezdařilo.';

  @override
  String get phoneOnlyTooOld => 'Příliš staré pro přepis';

  @override
  String get yourDaysAskWeekDraft => 'Shrň tento týden';

  @override
  String get yourDaysAskDaysDraft => 'Shrň tyto dny';

  @override
  String activityLogMoreChanges(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '+$count dalších',
      one: '+1 další',
    );
    return '$_temp0';
  }

  @override
  String get connectAgentIntroTitle => 'Propojte Omi se svými AI agenty';

  @override
  String get onboardingAiToolsMemoryTitle => 'Dejte své AI paměť';

  @override
  String get onboardingAgentExample1 => 'Priya chce fakturu pro Halvorsena do čtvrtka. Připravit ji?';

  @override
  String get onboardingAgentExample2 => 'Marcus chce hovor o cenách v úterý v 10. Poslat pozvánku?';

  @override
  String get onboardingAgentExample3 => 'Podle Dany prodloužení závisí na opravě onboardingu. Napsat koncept odpovědi?';

  @override
  String get onboardingAgentExample4 => 'Podle Leny se výjezd přesunul do Asheville. Změnit rezervaci hotelu?';

  @override
  String get onboardingAgentExample5 => 'Joon chce bezpečnostní dotazník před hovorem s Acme. Začít ho vyplňovat?';

  @override
  String get onboardingAgentExample6 =>
      'Podle Ines chce rada údaje o odchodu klientů, ne o tržbách. Přepracovat přehled?';

  @override
  String get onboardingAgentExample7 => 'Tom přesunul váš rozhovor na středu. Nejdřív chce návrh plánu vývoje.';

  @override
  String get onboardingAgentExample8 => 'Kenji chce do 14. vybrat pět lidí na pohovor. Zúžit seznam?';

  @override
  String get onboardingAgentExample9 => 'Ben po hovoru čeká slíbenou odpověď k ceně pilotu. Připravit návrh?';

  @override
  String get onboardingAgentExample10 => 'Rosin tým chce písemný plán migrace před pondělní kontrolou.';

  @override
  String get onboardingAgentExample11 => 'Mia má v sobotu narozeniny a zmínila modrou bundu. Najít ji?';

  @override
  String get onboardingAgentExample12 => 'Babičce bude v červnu 90. Připomenout vám, ať jí ten týden zavoláte?';

  @override
  String get onboardingAgentExample13 => 'Jonah chce k narozeninám červenou stavebnici robota. Najít ji?';

  @override
  String get onboardingAgentExample14 => 'Keiko vystupuje ve čtvrtek v 18:00. Přesunout váš hovor v 18:00?';

  @override
  String get onboardingAgentExample15 => 'Raviho sestra přijede v pátek. Navrhnout večeři pro čtyři?';

  @override
  String get onboardingAgentExample16 => 'Výročí máte 14. a Maren si podle vás přeje gramofon.';

  @override
  String get onboardingAgentExample17 => 'Hana požádala o váš recept na kvásek. Poslat jí ho?';

  @override
  String get onboardingAgentExample18 => 'Mamince bude v dubnu 60. Začít plánovat cestu do Kjóta?';

  @override
  String get onboardingAgentExample19 => 'Noor čeká na slíbené fotky ze svátku Íd. Sdílet je teď?';

  @override
  String get onboardingAgentExample20 => 'Dev přiletí v pátek v 9:40 a máte ho vyzvednout. Přidat do kalendáře?';

  @override
  String get onboardingAgentExample21 => 'Instalatér přijde v úterý mezi 8 a 12. Zablokovat dopoledne?';

  @override
  String get onboardingAgentExample22 => 'Podle mechanika výměna brzd do března vyjde na 640 \$. Přidat připomínku?';

  @override
  String get onboardingAgentExample23 => 'Paní Okaforová chce formulář na výlet do pondělí. Připomenout?';

  @override
  String get onboardingAgentExample24 =>
      'Podle pronajímatele nájem od 1. 2. stoupne na 1 850 \$. Ověřit datum oznámení?';

  @override
  String get onboardingAgentExample25 => 'Došla vám vejce i ovesné mléko. Přidat obojí na nákupní seznam?';

  @override
  String get onboardingAgentExample26 => 'Podle úředníka vám pas vyprší v květnu. Začít vyřizovat nový?';

  @override
  String get onboardingAgentExample27 => 'Klavír se přesouvá na čtvrtky v 16:15. Posunout vyzvedávání Mayi?';

  @override
  String get onboardingAgentExample28 => 'Podle veterináře má Biscuit očkování 3. března. Objednat ho?';

  @override
  String get onboardingAgentExample29 => 'Úřad pro povolení zavírá v pátek v 16:00. Zajít tam ve čtvrtek?';

  @override
  String get onboardingAgentExample30 => 'Účetní chce účtenky do 31. ledna. Založit na ně složku?';

  @override
  String get onboardingAgentExample31 => 'Chcete se učit portugalsky. Vyhradit si 10 minut denně?';

  @override
  String get onboardingAgentExample32 => 'Podle vás mají na Páté nejlepší ramen ve městě. Místo je uložené.';

  @override
  String get onboardingAgentExample33 => 'Tenhle týden už od vás zazněl maraton třikrát. Chcete tréninkový plán?';

  @override
  String get onboardingAgentExample34 => 'Tři lidé doporučili stejnou knihu o Kjótu. Už ji máte v seznamu četby.';

  @override
  String get onboardingAgentExample35 => 'Máte zavolat tátovi zpátky. Vyhradit v neděli 20 minut?';

  @override
  String get onboardingAgentExample36 => 'Nápad z cesty domů je uložený: knihovnička do vestibulu.';

  @override
  String get onboardingAgentExample37 => 'Ve čtvrtek se chcete zeptat Mayi na práci. Připravit podklady?';

  @override
  String get onboardingAgentExample38 => 'Shrnutí přednášky: tři hlavní myšlenky a vaše otázka. Poslat?';

  @override
  String get onboardingAgentExample39 => 'U večeře podle vás vyšel Lisabon na rok 2019, ne 2018. Ověřit to?';

  @override
  String get onboardingAgentExample40 => 'Na procházce jste Jen slíbili recept. Poslat ho teď?';

  @override
  String get onboardingAgentExample41 => 'Dcera se už třikrát ptala na Měsíc. Připravit odpověď pro děti?';

  @override
  String get onboardingAgentExample42 => 'Řemeslník je podle vás „ten chlap s dodávkou“. Chcete jeho číslo?';

  @override
  String get onboardingAgentExample43 => 'Na chodbě zaznělo „Ve čtvrtek znovu probereme rozpočet“. Zapsat?';

  @override
  String get onboardingAgentExample44 => 'Platí sobotní běh na 5 km? Připomenout v 6:30?';

  @override
  String get onboardingAgentExample45 => 'Podle toho, co zaznělo Aně, se do Berlína nejede. Uvolnit rezervaci hotelu?';

  @override
  String get onboardingAgentExample46 => 'Thajská restaurace zavírá ve 22:00. Je 21:40. Zavolat tam předem?';

  @override
  String get onboardingAgentExample47 => 'Zmínili jste, že bazalka vadne. Připomenout zalévání?';

  @override
  String get homeListeningHintMessage => 'Mluvte jako obvykle. Shrnutí se objeví pár minut poté, co skončíte.';

  @override
  String get homeSampleConversationTitle => 'Váš první den s Omi';

  @override
  String get homeSampleConversationLabel => 'Ukázka';

  @override
  String get homeSampleConversationSummary =>
      'Zubní ordinace musí přesunout vaše čištění ze čtvrtka. Nabídli pátek v 10 a podrží ho, když jim do středy zavoláte.';

  @override
  String get homeSampleConversationTask => 'Zavolat do zubní ordinace do středy a potvrdit pátek v 10';

  @override
  String get homeSampleConversationLine1 => 'Dobrý den, tady zubní ordinace. Musíme přesunout vaše čištění ve čtvrtek.';

  @override
  String get homeSampleConversationLine2 => 'Pátek by mohl jít. Podívám se a zavolám vám zpátky.';

  @override
  String get homeSampleConversationLine3 => 'Dobře. Pátek v 10 je volný. Zavolejte do středy a podržíme ho.';

  @override
  String phoneOnlySavePreparing(int done, int total) {
    final intl.NumberFormat doneNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String doneString = doneNumberFormat.format(done);
    final intl.NumberFormat totalNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String totalString = totalNumberFormat.format(total);

    return 'Příprava $doneString z $totalString';
  }

  @override
  String phoneOnlySavePartial(int saved, int total, int failed) {
    final intl.NumberFormat savedNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String savedString = savedNumberFormat.format(saved);
    final intl.NumberFormat totalNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String totalString = totalNumberFormat.format(total);
    final intl.NumberFormat failedNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String failedString = failedNumberFormat.format(failed);

    return 'Uloženo: $savedString z $totalString souborů. Nepodařilo se přečíst: $failedString.';
  }

  @override
  String phoneOnlySaveNoSpace(int gigabytes) {
    final intl.NumberFormat gigabytesNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String gigabytesString = gigabytesNumberFormat.format(gigabytes);

    return 'Nedostatek volného místa. K uložení tohoto zvuku je potřeba asi $gigabytesString GB.';
  }

  @override
  String phoneOnlySaveUnmatchedTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Nahrávky, které nelze přiřadit k vašemu účtu: $count',
      one: '1 nahrávku nelze přiřadit k vašemu účtu',
    );
    return '$_temp0';
  }

  @override
  String phoneOnlySaveUnmatchedMessage(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Mohou pocházet z jiného účtu používaného v tomto telefonu.',
      one: 'Může pocházet z jiného účtu používaného v tomto telefonu.',
    );
    return '$_temp0';
  }

  @override
  String get phoneOnlyDownloadAll => 'Stáhnout vše';

  @override
  String get captureCheckSttKey => 'Zkontrolovat klíč API';

  @override
  String get captureSttAudioRefused => 'Část zvuku bez přepisu';

  @override
  String get capturePhoneWarm => 'Telefon se zahřál, pauza';

  @override
  String cancelOfferMoreDaysBody(int days, String date) {
    return 'Získejte $days dní navíc zdarma. Vaše zkušební verze teď běží do $date.';
  }

  @override
  String cancelOfferMoreDaysAccept(int days) {
    return 'Získat $days dní navíc zdarma';
  }

  @override
  String cancelOfferMoreDaysApplied(String date) {
    return 'Hotovo. Vaše bezplatná zkušební verze teď běží do $date.';
  }

  @override
  String cancelOfferPerMonthFirstYear(String price) {
    return '$price/měs. první rok';
  }

  @override
  String cancelOfferPerMonthNextYear(String price) {
    return '$price/měs. další rok';
  }

  @override
  String cancelOfferBilledYearly(String amount, String date, String renewal) {
    return 'Účtováno ročně: $amount dne $date, poté $renewal ročně. Dnes se nic neúčtuje.';
  }

  @override
  String cancelOfferSwitchToYearly(String amount, String date, String renewal) {
    return 'Váš plán se mění na roční. Účtováno ročně: $amount dne $date, poté $renewal ročně. Dnes se nic neúčtuje.';
  }

  @override
  String cancelOfferStayPerMonth(String price) {
    return 'Zůstat za $price/měs.';
  }

  @override
  String cancelOfferBilledApplied(String amount, String date) {
    return 'Hotovo. Částka $amount vám bude účtována $date.';
  }

  @override
  String cancelOfferConfirmTitle(String amount, String date) {
    return '$amount bude naúčtováno $date';
  }

  @override
  String cancelOfferConfirmBody(String price, String renewal) {
    return 'To je $price/měs. po dobu roku, poté $renewal ročně. Dnes se nic neúčtuje.';
  }

  @override
  String cancelOfferConfirmSwitchBody(String price, String renewal) {
    return 'Váš plán se mění na roční. To je $price/měs. po dobu roku, poté $renewal ročně. Dnes se nic neúčtuje.';
  }

  @override
  String get cancelOfferConfirmKeep => 'Ponechat můj plán';

  @override
  String get cancelTrialTitle30 => 'Získejte 30 dní zdarma';

  @override
  String get cancelTrialTitle45 => 'Získejte dalších 15 dní zdarma';

  @override
  String get cancelTrialSub30 => 'Týden uteče rychle. Celý měsíc je na nás.';

  @override
  String get cancelTrialSub45 => 'Ještě si nejste jistí? Nespěchejte, je to na nás.';

  @override
  String get cancelTrialBadge => 'Jednorázová nabídka';

  @override
  String get cancelTrialWas7 => '7 dní';

  @override
  String get cancelTrialWas30 => '30 dní';

  @override
  String get cancelTrialFree30 => '30 dní\nzdarma';

  @override
  String get cancelTrialFree45 => '45 dní\nzdarma';

  @override
  String get cancelTrialUnit => 'Omi Pro';

  @override
  String get cancelTrialToday => 'Dnes \$0';

  @override
  String get cancelTrialTodayBody => 'Vše v Pro zůstává odemčené.';

  @override
  String get cancelTrialReminder => 'Žádná překvapení';

  @override
  String get cancelTrialReminderBody => 'Připomeneme se 3 dny před koncem.';

  @override
  String cancelTrialTermsYear(String date, String price) {
    return 'Zdarma do $date, poté $price ročně. Do té doby můžete kdykoli zrušit.';
  }

  @override
  String cancelTrialTermsMonth(String date, String price) {
    return 'Zdarma do $date, poté $price měsíčně. Do té doby můžete kdykoli zrušit.';
  }

  @override
  String get cancelTrialAccept30 => 'Získat 30 dní zdarma';

  @override
  String get cancelTrialAccept45 => 'Získat dalších 15 dní zdarma';

  @override
  String cancelPaidTitleMonth(String price) {
    return 'Další měsíc za $price';
  }

  @override
  String get cancelPaidTitleYear => 'Polovinu dalšího roku zaplatíme za vás';

  @override
  String get cancelPaidSubtitle => 'Zůstaňte u Omi Pro a ponechte si vše, co máte.';

  @override
  String cancelPaidAcceptMonth(String price) {
    return 'Získat měsíc za $price';
  }

  @override
  String get cancelPaidAcceptYear => 'Získat 6 měsíců zdarma';

  @override
  String get cancelPaidFreeYear => '6 měsíců\nzdarma';

  @override
  String get cancelPaidUnitYear => 'v dalším roce předplatného';

  @override
  String get cancelPaidUnitMonth => 'za celý měsíc s Omi Pro';

  @override
  String cancelPaidTodayYear(String date) {
    return 'Předplatné máte zaplacené do $date.';
  }

  @override
  String cancelPaidTodayMonth(String price, String date) {
    return 'Váš měsíc za $price začne $date.';
  }

  @override
  String get cancelPaidFact => 'Vše zůstane dostupné';

  @override
  String get cancelPaidFactBody => 'Ponechte si všechny funkce Omi Pro.';

  @override
  String cancelPaidTermsMonth(String price, String date, String renewal, String renewalDate) {
    return '$price dne $date, poté $renewal měsíčně od $renewalDate. Zrušit můžete kdykoli.';
  }

  @override
  String cancelPaidTermsYear(String price, String date, String renewal, String renewalDate) {
    return '$price za rok dne $date, poté $renewal ročně od $renewalDate. Zrušit můžete kdykoli.';
  }

  @override
  String get deviceCalendarTitle => 'Kalendář zařízení';

  @override
  String get deviceCalendarConnectBody => 'Synchronizujte kalendáře z tohoto zařízení pro poznámky ze schůzek a chat.';

  @override
  String get deviceCalendarAccessOff => 'Přístup ke kalendáři je vypnutý. Zapněte jej v Nastavení.';

  @override
  String get deviceCalendarNoCalendars => 'Na tomto zařízení nejsou žádné kalendáře.';

  @override
  String get deviceCalendarOnThisDevice => 'V tomto zařízení';

  @override
  String get deviceCalendarSynced => 'Kalendář synchronizován';

  @override
  String get paywallTrialMonthlyNoTrial => 'Bez zkušební verze zdarma';

  @override
  String paywallTrialChargedToday(String price) {
    return '$price, účtováno dnes';
  }

  @override
  String get paywallPlanHeadline => 'Tohle získáte s Omi Pro.';

  @override
  String get syncWaitingAutoRetry =>
      'Vaše audio je uloženo v tomto telefonu. Omi ho bude dál zkoušet nahrát automaticky.';

  @override
  String get syncBackupChecking => 'Omi ověřuje, zda server přijal veškeré audio zaznamenané naživo.';

  @override
  String syncDeleteWholeRecording(int count) {
    return 'Tím se smažou všechny zvukové soubory v této nahrávce ($count).';
  }

  @override
  String syncPhonePending(String duration) {
    return '$duration v tomto telefonu bez potvrzeného přepisu';
  }

  @override
  String get syncReviewRecordings => 'Zkontrolovat nahrávky';

  @override
  String syncPhoneReviewBody(String duration) {
    return 'Odeslat $duration nahrávek z tohoto telefonu do Omi k přepisu? Tím se využijí minuty v cloudu.';
  }

  @override
  String get syncSendToCloud => 'Odeslat do cloudu';

  @override
  String get syncKeepOnPhone => 'Ponechat v telefonu';

  @override
  String get syncPhoneReviewFailed =>
      'Tyto nahrávky nejsou momentálně k dispozici pro přepis v cloudu. Zkuste to prosím později.';

  @override
  String get checkingRecording => 'Kontrola nahrávky…';

  @override
  String get noFailedRecordings => 'Žádné neúspěšné nahrávky';

  @override
  String get reprocessShort => 'Znovu zpracovat';

  @override
  String chatSourcesCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Zdroje: $count',
      one: '1 zdroj',
    );
    return '$_temp0';
  }

  @override
  String get taskProjects => 'Projekty';

  @override
  String get taskProjectUnknown => 'Projekt není k dispozici';

  @override
  String get taskProjectNew => 'Nový projekt';

  @override
  String get taskProjectRename => 'Přejmenovat projekt';

  @override
  String get taskProjectArchive => 'Archivovat projekt';

  @override
  String get taskProjectRestore => 'Obnovit projekt';

  @override
  String get taskProjectAnchor => 'Pro zahájení tohoto projektu vyberte nepřiřazený úkol.';

  @override
  String get taskProjectName => 'Název projektu';

  @override
  String get taskProjectMove => 'Přesunout do projektu';

  @override
  String get taskProjectError => 'Projekt se nepodařilo aktualizovat. Zkuste to znovu.';

  @override
  String get taskProjectLoadError => 'Projekty se nepodařilo načíst.';

  @override
  String get taskProjectPartial =>
      'Některé úkoly se nepodařilo přesunout. Zkontrolujte, zda projekt a úkoly mají stejný cíl.';

  @override
  String get taskProjectArchived => 'Archivováno';

  @override
  String get taskProjectMismatch => 'Vyberte otevřený projekt se stejným cílem.';

  @override
  String taskProjectAuto(String name) {
    return 'Přidáno do $name';
  }

  @override
  String get taskProjectCreateFailed => 'Nový projekt se nepodařilo vytvořit. Tento úkol už možná má projekt.';

  @override
  String get projectCreateAction => 'Vytvořit projekt';

  @override
  String get projectFirstTask => 'První úkol';

  @override
  String get projectChooseTask => 'Zvolit existující úkol';

  @override
  String get projectNoProjects => 'Zatím žádné projekty';

  @override
  String get projectEmptyHint => 'Související úkoly seskupte do projektu, abyste je měli pohromadě.';

  @override
  String get projectAlreadyExists => 'Projekt s tímto názvem již existuje.';

  @override
  String get projectArchivedHint => 'Před přidáním úkolů tento projekt obnovte.';

  @override
  String get projectSavedTaskRetry => 'Úkol byl uložen. Zkuste to znovu a dokončete vytvoření projektu.';

  @override
  String get projectUseTask => 'Použít tento úkol';

  @override
  String get projectChooseTitle => 'Zvolit úkol';

  @override
  String get projectCreatedFeedback => 'Projekt vytvořen';

  @override
  String get taskProjectPickerTitle => 'Projekt';

  @override
  String get syncDetailsWaitingToUpload => 'Čeká na nahrání';

  @override
  String get syncDetailsOnDeviceOnly => 'Pouze v zařízení';

  @override
  String get dreamReportExplainer =>
      'Dream uklízí váš účet na pozadí. Opravuje překlepy a špatně vyslechnutá jména ve vašich konverzacích, slučuje duplicity a přeměňuje to, o čem mluvíte, na vzpomínky a navrhované úkoly.';

  @override
  String get dreamReportPassExplainer =>
      'Každé spuštění je jeden průchod: jedna kontrola toho, co se ve vašem účtu změnilo od posledního průchodu. Jakoukoli změnu, kterou Dream provede, můžete vrátit v Nedávných změnách.';

  @override
  String get googleTasksDueDateOnly =>
      'Vaše úkoly se synchronizují s vaším účtem Google Tasks. Google Tasks uchovává datum splnění, ale ne čas, takže vás vlastní připomínky Omi i nadále upozorňují v čase, který jste nastavili.';

  @override
  String get phoneRecordingsPickerTitle => 'Nahrávky v zařízení';

  @override
  String get phoneRecordingsPickerHint => 'Vyberte nahrávky k přepisu v cloudu. Dokud nepotvrdíte, nic se nepošle.';

  @override
  String get phoneRecordingsSearch => 'Hledat podle dne nebo času';

  @override
  String get phoneRecordingFromOmi => 'Z Omi';

  @override
  String phoneRecordingsSelected(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Vybráno $count nahrávek',
      one: 'Vybrána 1 nahrávka',
    );
    return '$_temp0';
  }

  @override
  String phoneRecordingsSendDuration(String duration) {
    return 'Odeslat $duration do cloudu';
  }

  @override
  String phoneRecordingsSendTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Odeslat $count nahrávek do cloudu?',
      one: 'Odeslat 1 nahrávku do cloudu?',
    );
    return '$_temp0';
  }

  @override
  String get storageSavedBackupsTitle => 'Uložené zálohy konverzací';

  @override
  String get storageSavedBackupsSubtitle =>
      'Vaše konverzace jsou už uložené. Smazáním těchto kopií v telefonu uvolníte místo, ale krátké mezery, které přepis v zařízení nezachytil, už nebude možné obnovit.';

  @override
  String get storageDeleteBackups => 'Smazat zálohy z tohoto telefonu';

  @override
  String storageDeleteBackupsTitle(String duration) {
    return 'Smazat $duration záloh konverzací?';
  }

  @override
  String get storageDeleteBackupsMessage =>
      'Vaše uložené konverzace zůstanou. Krátké mezery, které přepis v zařízení nezachytil, už pak z těchto kopií nebude možné obnovit. Během mazání se synchronizace pozastaví.';

  @override
  String storageDeleteAllBackupsNote(String duration) {
    return 'Také smaže $duration záloh uložených konverzací. Krátké mezery, které přepis v zařízení nezachytil, už nebude možné obnovit.';
  }

  @override
  String get diagnosticsHistoryUnavailable => 'Historie připojení není k dispozici';

  @override
  String get beeAudioKeyTitle => 'Zvukový klíč Bee';

  @override
  String get beeAudioKeyIntro =>
      'Firmware Bee 0.6.1 a novější šifruje zvuk. Omi ho dešifruje v tomto telefonu pomocí klíče vašeho náramku. Náramek, který už klíč má, nový nepřijme, proto Omi potřebuje klíč, který náramek už používá. Získejte ho přihlášením k Bee, nebo ho vložte, pokud ho máte. Klíč stačí získat jednou a potom se používá znovu.';

  @override
  String get beeAudioKeyStoredNone => 'Pro tento náramek není uložen žádný klíč';

  @override
  String get beeAudioKeyStoredToken => 'Uloženo: úplný token klíče Bee';

  @override
  String get beeAudioKeyStoredBareKey => 'Uloženo: 16bajtový zvukový klíč';

  @override
  String beeAudioKeyLastConnection(String status) {
    return 'Poslední připojení: $status';
  }

  @override
  String get beeAudioKeyFetchTitle => 'Získat klíč přihlášením k Bee';

  @override
  String get beeAudioKeyFetchBody =>
      'Omi posílá stejné požadavky jako aplikace Bee. Vložte token relace (hlavičku x-bee-token z požadavku aplikace Bee) a frázi pro obnovení, nebo hodnoty x-bee-proof a x-bee-secret ze stejného požadavku. Odesílají se pouze na servery Bee a neukládají se. Uchová se jen získaný klíč, v zabezpečeném úložišti tohoto telefonu.';

  @override
  String get beeAudioKeyConnectFirst => 'Nejprve připojte náramek, aby Omi mohl přečíst jeho ID zařízení.';

  @override
  String get beeAudioKeySessionTokenLabel => 'Token relace (x-bee-token)';

  @override
  String get beeAudioKeyPassphraseLabel => 'Fráze pro obnovení';

  @override
  String get beeAudioKeyOrProofSecret => 'Nebo místo fráze pro obnovení:';

  @override
  String get beeAudioKeyProofLabel => 'Důkaz (x-bee-proof)';

  @override
  String get beeAudioKeySecretLabel => 'Tajný klíč (x-bee-secret)';

  @override
  String get beeAudioKeyFetchButton => 'Získat klíč';

  @override
  String get beeAudioKeyFetching => 'Získávání...';

  @override
  String get beeAudioKeyPasteTitle => 'Vložte klíč, který už máte';

  @override
  String get beeAudioKeyPasteBody =>
      'Vložte 16bajtový zvukový klíč nebo úplný 108bajtový token klíče Bee ve formátu hex nebo base64. Funguje i celý rámec instalace klíče, počáteční 18 C0 se odstraní automaticky.';

  @override
  String get beeAudioKeyPasteLabel => 'Klíč nebo token klíče';

  @override
  String get beeAudioKeyInvalid =>
      'Očekává se 16bajtový klíč nebo 108bajtový token klíče Bee ve formátu hex nebo base64.';

  @override
  String get beeAudioKeyWrongBracelet => 'Tento token klíče byl vydán pro jiný náramek.';

  @override
  String get beeAudioKeySave => 'Uložit klíč';

  @override
  String get beeAudioKeyReplace => 'Nahradit klíč';

  @override
  String get beeAudioKeyCopy => 'Kopírovat klíč';

  @override
  String get beeAudioKeyRemove => 'Odebrat klíč';

  @override
  String get beeAudioKeyRemoveTitle => 'Odebrat zvukový klíč Bee?';

  @override
  String get beeAudioKeyRemoveBody =>
      'Omi nebude moci dešifrovat zvuk z tohoto náramku, dokud klíč znovu nepřidáte. Klíč v náramku se nemění. Pokud si klíč chcete ponechat, nejprve ho zkopírujte.';

  @override
  String get beeAudioKeySaved => 'Klíč uložen. Chcete-li ho použít, odpojte náramek a znovu ho připojte.';

  @override
  String get beeAudioKeyCopied => 'Klíč zkopírován. Uložte ho na soukromé místo.';

  @override
  String get beeAudioKeySaveFailed => 'Klíč se nepodařilo uložit.';

  @override
  String get beeAudioKeyFetchFailed => 'Klíč se nepodařilo získat. Zkuste to znovu.';

  @override
  String get beeFetchSessionRejected => 'Bee nepřijal token relace. Zkopírujte nový a zkuste to znovu.';

  @override
  String get beeFetchRecoveryNotFound => 'Bee pro tento účet nevrátil klíč pro obnovení.';

  @override
  String get beeFetchWrongPassphrase => 'Fráze pro obnovení nesouhlasí. Zkontrolujte slova a zkuste to znovu.';

  @override
  String get beeFetchCredentialsRejected => 'Bee nepřijal důkaz a tajný klíč.';

  @override
  String get beeFetchUnreadableResponse => 'Odpověď Bee neobsahovala token klíče pro tento náramek.';

  @override
  String get beeFetchNetwork => 'Nelze se spojit se servery Bee. Zkontrolujte připojení a zkuste to znovu.';

  @override
  String get beeFetchServerError => 'Server Bee vrátil chybu. Zkuste to později.';

  @override
  String get beeEncryptionReady => 'Šifrovaný zvuk funguje.';

  @override
  String get beeEncryptionAwaitingAudio => 'Klíč je nastaven. Čeká se na zvuk z náramku, který ho potvrdí.';

  @override
  String get beeEncryptionOpus => 'Náramek posílá zvuk Opus, který Omi z Bee zatím nedekóduje.';

  @override
  String get beeEncryptionNoSecureIds => 'Náramek neodpověděl na požadavek na zabezpečené ID.';

  @override
  String get beeEncryptionSealedNoKey => 'Náramek už má klíč. Získejte ho nebo ho sem vložte a pak se znovu připojte.';

  @override
  String get beeEncryptionNeedsFullToken =>
      'Náramek zatím nemá klíč a potřebuje úplný 108bajtový token klíče Bee. Získejte ho přihlášením k Bee.';

  @override
  String get beeEncryptionInstallNoReply => 'Náramek neodpověděl na instalaci klíče.';

  @override
  String get beeEncryptionInstallRejected => 'Náramek odmítl token klíče.';

  @override
  String get beeEncryptionNoSessionNonce => 'Náramek neposlal nonce relace.';

  @override
  String get beeEncryptionKeyDoesNotDecrypt =>
      'Zvuk přichází, ale nedešifruje se. Uložený klíč pravděpodobně nepatří tomuto náramku.';

  @override
  String get beeEncryptionSetupFailed =>
      'Nastavení šifrovaného zvuku se nezdařilo. Znovu se připojte a zkuste to znovu.';

  @override
  String beeFirmwareNeedsKey(String name, String version) {
    return 'Váš $name používá firmware v$version, který šifruje zvuk.\n\nOmi ho dokáže dekódovat, jakmile bude mít zvukový klíč náramku: otevřete Nastavení zařízení, klepněte na Zvukový klíč Bee, získejte klíč přihlášením k Bee nebo vložte klíč, který už máte, a pak se znovu připojte.\n\nDokud nebude klíč přidán, záznam zvuku s tímto firmwarem nebude fungovat.';
  }

  @override
  String get beeAudioKeyCopyTitle => 'Zkopírovat klíč?';

  @override
  String get beeAudioKeyCopyBody =>
      'Kdokoli s tímto klíčem může dešifrovat zvuk z vašeho náramku a ostatní aplikace mohou číst schránku. Hned ho vložte na soukromé místo. Omi schránku vymaže po 1 minutě.';

  @override
  String get restoreNoPlanHint =>
      'Žádný aktivní plán nebyl nalezen. Zahrnuje váš nákup Pro? Odkaz nebo kód najdete v e-mailu s objednávkou.';

  @override
  String get restoreEnterCode => 'Zadat kód';

  @override
  String get shopifyClaimUsed => 'Tato nabídka již byla využita.';

  @override
  String get shopifyClaimHasPlan => 'Již máte aktivní plán.';

  @override
  String get shopifyClaimRevoked => 'Tato nabídka již není dostupná.';

  @override
  String get shopifyClaimInvalid => 'Tento odkaz je neplatný. Původní odkaz najdete v e-mailu s objednávkou.';

  @override
  String get shopifyClaimFailed => 'Nepodařilo se uplatnit Omi Pro. Zkuste to prosím znovu.';

  @override
  String shopifyClaimSuccess(String date) {
    return 'Omi Pro je aktivní do $date.';
  }

  @override
  String get playRestoreOtherSignInTitle => 'Našli jsme vaše Omi Pro';

  @override
  String get playRestoreUnavailableTitle => 'Obnovení nebylo dokončeno';

  @override
  String get summaryReadingTranscript => 'Čtení přepisu…';

  @override
  String get summaryGeneratingTitle => 'Generování názvu…';

  @override
  String get summarySafeToLeave => 'Běží na pozadí · můžete klidně odejít';

  @override
  String get summaryStageTranscriptReady => 'Přepis je připraven';

  @override
  String get summaryStageTitleAndActionItems => 'Název a úkoly';

  @override
  String get freePlanPhoneOnlyDesc => 'Váš bezplatný plán přepisuje na vašem telefonu. Upgradujte pro přepis v cloudu.';

  @override
  String get cloudHeldAudioBodyFree =>
      'Každé stisknutí převede jednu nahrávku na přepis, bez shrnutí, a použije minuty z tohoto měsíce.';

  @override
  String get phoneKeptAudioLinkedSubtitle =>
      'Tento zvuk patří k uloženým konverzacím, takže jej váš telefon neumí přepsat. Upgradujte na Omi Pro pro přepis v cloudu.';

  @override
  String phoneKeptAudioMixedSubtitle(String freeAmount, String linkedAmount) {
    return 'Váš telefon zdarma přepisuje $freeAmount, když se nabíjí. Zbývajících $linkedAmount patří k uloženým konverzacím a vyžaduje Omi Pro.';
  }

  @override
  String get continueOnThisPhone => 'Pokračovat na tomto telefonu';

  @override
  String cloudTranscriptionEndsOn(String date) {
    return 'Přepis v cloudu končí $date';
  }

  @override
  String cloudTranscriptionThrough(String date) {
    return 'Přepis v cloudu do $date';
  }

  @override
  String get cloudWindowPaywallBody =>
      'S Omi Pro si ponecháte okamžité přepisy v cloudu. Jinak Omi přejde na neomezený bezplatný přepis na zařízení — automaticky přes noc, když se váš telefon nabíjí, nebo na vyžádání kdykoli (spotřebovává baterii).';

  @override
  String cloudWindowPaywallUnsupportedBody(String date) {
    return 'Tento telefon neumí přepisovat na zařízení. Upgradujte na Omi Pro, abyste mohli přepisovat i po $date.';
  }

  @override
  String get phoneHelpUnsupportedTitle => 'Proč tento telefon neumí přepisovat';

  @override
  String get phoneHelpAndroid17Body =>
      'Offline přepis je na Androidu 17 dočasně pozastaven, aby se předešlo pádům. Vaše nahrávky zůstávají v bezpečí ve vašem telefonu — nebo upgradujte na Omi Pro pro okamžitý přepis v cloudu.';

  @override
  String get phoneHelpProcessorBody =>
      'Přepis na zařízení vyžaduje podporovaný 64bitový procesor telefonu. Vaše nahrávky zůstávají v bezpečí ve vašem telefonu — nebo upgradujte na Omi Pro pro okamžitý přepis v cloudu.';

  @override
  String get phoneHelpUnavailableBody =>
      'Přepis na zařízení zatím není pro tento telefon ani jazyk k dispozici. Vaše nahrávky zůstávají v bezpečí ve vašem telefonu — nebo upgradujte na Omi Pro pro okamžitý přepis v cloudu.';

  @override
  String get phoneHelpLinkedTitle => 'Proč to váš telefon neumí přepsat';

  @override
  String get phoneHelpLinkedBody =>
      'Tento zvuk je doplňková řeč ke konverzacím, které jsou již uloženy v cloudu. Jeho přepsání v telefonu by vytvořilo duplicitní konverzace. Upgradujte na Omi Pro pro automatické sloučení do vašich uložených konverzací.';

  @override
  String get phoneHelpHowTitle => 'Jak funguje přepis na telefonu';

  @override
  String get phoneHelpChargingTitle => 'Zdarma přes noc při nabíjení';

  @override
  String get phoneHelpChargingBody =>
      'Omi automaticky přepisuje uložené nahrávky, když je telefon připojen k nabíječce (jednou je potřeba Wi-Fi ke stažení řečového modelu).';

  @override
  String get phoneHelpOnDemandTitle => 'Na vyžádání kdykoli';

  @override
  String phoneHelpOnDemandBody(String button) {
    return 'Klepnutím na $button spustíte okamžité zpracování (spotřebovává baterii).';
  }

  @override
  String get phoneHelpProTitle => 'Okamžitě s Omi Pro';

  @override
  String get phoneHelpProBody =>
      'Upgradujte pro přepisy v cloudu v reálném čase a štítky mluvčích bez čekání na nabíječku.';

  @override
  String leadAgentNeedsSetup(String name) {
    return '$name zatím nemá nastavený hlas. Zkopírujte tuto výzvu a vložte ji agentovi $name, aby mohl odpovídat na tlačítko přívěsku.';
  }

  @override
  String get leadAgentCopySetupPrompt => 'Kopírovat výzvu pro nastavení hlasu';

  @override
  String leadAgentSentTo(String name) {
    return 'Odesláno agentovi $name';
  }

  @override
  String leadAgentSentDelivered(String name) {
    return 'Odesláno agentovi $name · Doručeno';
  }

  @override
  String leadAgentSentQueued(String name) {
    return 'Odesláno agentovi $name · Ve frontě';
  }

  @override
  String get personaSourcesTitle => 'Povolit personě používat soukromá data?';

  @override
  String get personaSourcesPublishTitle => 'Zveřejnit personu?';

  @override
  String personaSourcesPublicBody(String name) {
    return '„$name“ je veřejná. Lidé, kteří s ní chatují, se mohou poučit ze všeho, co používá.';
  }

  @override
  String get personaSourcesNow => 'Právě teď to může zahrnovat vaše soukromé vzpomínky a nedávné konverzace.';

  @override
  String personaSourcesPublishBody(String name) {
    return 'Jakmile bude „$name“ veřejná, lidé, kteří s ní chatují, se budou moct poučit ze všeho, co používá. Zvolte, co to bude.';
  }

  @override
  String get personaSourcesPublicOnly => 'Používat jen veřejná data';

  @override
  String get personaSourcesPublicOnlyDetail =>
      'Jen vzpomínky nastavené jako veřejné a vaše příspěvky na X. Omi podle toho přepíše vaši personu a její popis.';

  @override
  String get personaSourcesAllow => 'Povolit soukromá data';

  @override
  String get personaSourcesAllowDetail =>
      'A také vaše soukromé vzpomínky a nedávné konverzace. Jiní lidé se mohou dozvědět, co obsahují.';

  @override
  String get personaSourcesLater =>
      'Dokud se nerozhodnete, nic se nezmění. Odpovědět nebo to změnit můžete v Nastavení v sekci Data a soukromí.';

  @override
  String get personaSourcesChangeLater => 'Změnit to můžete později v Nastavení v sekci Data a soukromí.';

  @override
  String get personaSourcesSavedPublicOnly => 'Uloženo. Omi přepisuje vaši personu.';

  @override
  String get personaSourcesSavedAllowed => 'Uloženo. Vaše persona může používat soukromá data.';

  @override
  String get personaSourcesSetting => 'Veřejná persona';

  @override
  String get personaSourcesSettingDetail => 'Co se lidé mohou z vaší persony dovědět';

  @override
  String get personaSourcesStatePublicOnly => 'Používá jen veřejné vzpomínky a příspěvky na X';

  @override
  String get personaSourcesStateAllowed => 'Může používat soukromé vzpomínky a konverzace';

  @override
  String get personaSourcesStateUnanswered => 'Zatím nevybráno. Může používat nedávné konverzace';

  @override
  String get freshNoOmiGetOne => 'Nemáte Omi? Pořiďte si ho';

  @override
  String get freshKickerPrivacy => 'Soukromí';

  @override
  String get freshDataEncrypted => 'Šifrováno';

  @override
  String get freshDataEncryptedDetail => 'Při přenosu i uložení';

  @override
  String get freshDataOpenSource => 'Otevřený kód';

  @override
  String get freshDataOpenSourceDetail => 'Každý si může ověřit, co dělá';

  @override
  String get freshDataDelete => 'Smažte kdykoli';

  @override
  String get freshDataDeleteDetail => 'Jakoukoli konverzaci nebo všechna data';

  @override
  String get freshKickerImportant => 'Důležité';

  @override
  String get freshPermissionsTitle => 'Zapněte oznámení a polohu';

  @override
  String get freshPermissionsNoteIphone => 'iPhone se vás zeptá na každé zvlášť.';

  @override
  String get freshPermissionsNotePhone => 'Telefon se vás zeptá na každé zvlášť.';

  @override
  String get freshSampleNotification => 'Rozhovor se Samem: 3 navazující úkoly';

  @override
  String get freshSamplePlace => 'Káva se Samem';

  @override
  String get freshSamplePlaceDetail => 'Centrum · 10:30';

  @override
  String get freshNotificationsOffTitle => 'Oznámení jsou vypnutá';

  @override
  String get freshNotificationsOffBody => 'Nedostanete upozornění, až budou shrnutí nebo úkoly hotové.';

  @override
  String get freshLocationOffTitle => 'Poloha je vypnutá';

  @override
  String get freshLocationOffBody => 'U konverzací neuvidíte, kde proběhly.';

  @override
  String get freshTurnOnInSettings => 'Zapnout v Nastavení';

  @override
  String get freshContinueWithout => 'Přesto pokračovat';

  @override
  String get freshMoreLanguages => 'Další jazyky';

  @override
  String get freshRedLightReady => 'Červené světlo znamená, že je připraveno k připojení.';

  @override
  String get freshKickerTour => 'Prohlídka';

  @override
  String get freshTourBody => 'Rychlá praktická prohlídka. Asi 2 minuty.';

  @override
  String get freshKickerAsk => 'Zeptejte se';

  @override
  String get freshAskTitle => 'Omi umí odpovídat na vaše otázky';

  @override
  String get freshOneShortPress => 'Jedno krátké stisknutí';

  @override
  String get freshAskOutLoud => 'Zeptejte se nahlas na cokoli';

  @override
  String get freshPressAgain => 'Až domluvíte, stiskněte tlačítko znovu';

  @override
  String get freshVoiceOffDetail => 'Odpovědi zůstanou na obrazovce';

  @override
  String get freshVoiceHeadphonesDetail => 'Soukromě, jen do vašich uší';

  @override
  String get freshVoiceAlwaysDetail => 'Reproduktor telefonu, když nemáte sluchátka';

  @override
  String get freshKickerPower => 'Zapnutí a vypnutí';

  @override
  String get freshTurnOffTitle => 'Vypněte svůj Omi';

  @override
  String get freshTurnOffDetail => 'Světlo zhasne a Omi se vypne';

  @override
  String get freshTurnOnTitle => 'Znovu zapněte svůj Omi';

  @override
  String get freshTurnOnPress => 'Stiskněte tlačítko jednou';

  @override
  String get freshTurnOnDetail => 'Omi zavibruje a začne znovu nahrávat';

  @override
  String get freshLightBlue => 'Modrá';

  @override
  String get freshLightRed => 'Červená';

  @override
  String get freshLightNone => 'Nesvítí';

  @override
  String get freshLightReady => 'Připraveno k připojení';

  @override
  String get freshDoubleTapTitle => 'Vyberte, co udělá dvojité klepnutí';

  @override
  String get freshMuteDetail => 'Pozastavte nahrávání, když chcete soukromí';

  @override
  String get freshEndDetail => 'Uložte ji a začněte novou';

  @override
  String get freshStarDetail => 'Označte ji jako důležitou';

  @override
  String get freshAskSummary => 'Stiskněte, mluvte, znovu stiskněte';

  @override
  String get freshVoiceAnswers => 'Hlasové odpovědi';

  @override
  String get freshHoldButton => 'Podržte tlačítko';

  @override
  String get freshReplay => 'Prohlídku si můžete kdykoli zopakovat v Nastavení.';

  @override
  String get freshKickerFirstRecording => 'První nahrávka';

  @override
  String get freshWorkTitle => 'Co děláte?';

  @override
  String get freshWorkFounder => 'Zakladatel';

  @override
  String get freshWorkManager => 'Manažer';

  @override
  String get freshWorkEngineer => 'Inženýr';

  @override
  String get freshWhyTitle => 'Proč Omi?';

  @override
  String get freshChooseAny => 'Můžete vybrat více možností';

  @override
  String get freshWhyMeetings => 'Schůzky';

  @override
  String get freshWhyStudying => 'Studium';

  @override
  String get freshKickerOneQuestion => 'Jedna otázka';

  @override
  String get freshKickerAiTools => 'AI nástroje';

  @override
  String get freshAiToolsTitle => 'Ať vaše AI také slyší';

  @override
  String freshAiToolsConnect(String app) {
    return 'Připojit $app';
  }

  @override
  String get freshKickerAlmostThere => 'Už to skoro je';

  @override
  String get freshUseOnMac => 'Používejte Omi na Macu';

  @override
  String get freshWhileYouWait => 'Zatímco čekáte';

  @override
  String get freshTrialReminder => 'Než zkušební období skončí, připomeneme vám to.';

  @override
  String get doubleTapAskOmi => 'Zeptat se Omi (jedno klepnutí vypnuto)';

  @override
  String get memoryOnlyYouCanSee => 'Only you can see this';

  @override
  String get summaryEditChanged =>
      'Souhrn se změnil, takže vaše úprava nebyla uložena. Dvojitým klepnutím na souhrn zobrazíte svůj text.';

  @override
  String taskAppNotDefault(String appName) {
    return 'Vaše volba je uložená, ale $appName zatím nedostává vaše úkoly.';
  }

  @override
  String get chooseAList => 'Choose a list';

  @override
  String otaUnconfirmed(Object deviceName) {
    return '$deviceName nepotvrdil dokončení aktualizace. Chvíli počkejte a pak to zkuste znovu, abyste ověřili verzi.';
  }

  @override
  String get omiStillPaused => 'Omi je stále pozastaven';

  @override
  String get phoneCallNumberInvalid =>
      'Toto telefonní číslo nevypadá správně. Zkontrolujte ho, nebo přidejte kód země.';

  @override
  String get planChangedNowMessage => 'Váš nový tarif je nyní aktivní.';

  @override
  String get planChangedAfterTrialMessage => 'Vaše bezplatná zkušební verze pokračuje. Nový tarif začne, až skončí.';

  @override
  String get planChangeScheduledMonthlyMessage =>
      'Změna naplánována! Váš roční tarif pokračuje do konce fakturačního období a poté se automaticky přepne na měsíční.';

  @override
  String get transcriptLineChanged => 'Tento řádek se mezitím změnil. Otevřete ho znovu a opravte ho.';

  @override
  String get aiGenIconFailedSendAgain =>
      'Vaše aplikace je hotová, ale její ikonu se nepodařilo vytvořit. Odešlete výzvu znovu, zopakuje se jen ikona.';

  @override
  String get summaryTranscriptionFailedTitle => 'Přepis se nezdařil';

  @override
  String get tasksLoadFailed => 'Nepodařilo se načíst vaše úkoly.';

  @override
  String get couldNotLoadTask => 'Úkol se nepodařilo načíst';

  @override
  String get homeLockedProcess => 'Klepnutím zpracujete';

  @override
  String get processingLimitReached => 'Dosažen měsíční limit';

  @override
  String processingConfirmTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Zpracovat $count nahrávky?',
      one: 'Zpracovat $count nahrávku?',
    );
    return '$_temp0';
  }

  @override
  String processingAboutMinutes(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Asi $count minut',
      one: 'Asi $count minuta',
    );
    return '$_temp0';
  }

  @override
  String processingAboutHours(num count, String hours) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Asi $hours hodiny',
      one: 'Asi $hours hodina',
    );
    return '$_temp0';
  }

  @override
  String get waitingForSound => 'Čekání na zvuk';

  @override
  String get agentHandoffNotDelivered => 'Nedoručeno';

  @override
  String get agentHandoffUnconfirmedTitle => 'Nepotvrzeno';

  @override
  String agentHandoffUnconfirmed(String name) {
    return '$name to už možná má. Než požádáte znovu, podívejte se do $name.';
  }

  @override
  String agentHandoffAtLimit(String name) {
    return '$name dosáhl limitu';
  }

  @override
  String agentHandoffNotConnected(String name) {
    return '$name není připojen';
  }

  @override
  String get agentHandoffDeclined => 'Neodesláno. Omi to sám udělat nemůže.';

  @override
  String get agentHandoffEarlierMessages => 'Odešlou se i nedávné zprávy z chatu.';

  @override
  String get agentHandoffIncluded => 'Zahrnuto do pozdějšího požadavku.';

  @override
  String get agentHandoffAsksOnce => 'Příště Omi odešle rovnou, v případě potřeby i s nedávnými zprávami.';

  @override
  String agentHandoffTakesButton(String name) {
    return '$name bude místo Omi odpovídat i na tlačítko vašeho přívěsku. Změnit to můžete v části Integrace.';
  }

  @override
  String get pendantButtonTitle => 'Tlačítko přívěsku';

  @override
  String get pendantButtonOmiDetail => 'Odpovídá na tlačítko vašeho přívěsku';

  @override
  String pendantButtonPressOnce(String name) {
    return 'Stiskněte jednou a mluvte s $name';
  }

  @override
  String get pendantButtonNeedsSetup => 'Vyžaduje nastavení hlasu';

  @override
  String get pendantButtonSendTest => 'Odeslat test';

  @override
  String get pendantButtonTestDelivered => 'Doručeno';

  @override
  String pendantButtonTestDeliveredIn(int latencyMs) {
    return 'Doručeno za $latencyMs ms';
  }

  @override
  String get pendantButtonTestNotConfigured => 'Hlasová schránka zatím není nastavená';

  @override
  String get pendantButtonTestNotListening => 'Agent teď nenaslouchá';

  @override
  String get pendantButtonTestWakeUnavailable => 'Služba pro probuzení není dostupná — zkuste to znovu';

  @override
  String get pendantButtonTestTimeout => 'Vypršel časový limit čekání na webhook';

  @override
  String get pendantButtonTestUrlRejected => 'Odmítnuta URL adresa webhooku';

  @override
  String pendantButtonTestStatus(String code) {
    return 'Webhook vrátil kód $code';
  }

  @override
  String get pendantButtonTestRateLimited => 'Příliš mnoho testů. Počkejte minutu a zkuste to znovu.';

  @override
  String get pendantButtonTestFailed => 'Test se nepodařilo odeslat. Zkuste to znovu.';

  @override
  String get updatePaymentMethod => 'Aktualizovat platební metodu';

  @override
  String storageDeleteAllUnconfirmedNote(String duration) {
    return 'Zvuk bez potvrzené zálohy ($duration) může být trvale ztracen.';
  }

  @override
  String get exportIncomplete => 'Omi nemohl zahrnout všechna vaše data. Nebyl sdílen žádný soubor.';

  @override
  String get exportSaveFailed =>
      'Export se na tomto zařízení nepodařilo uložit. Zkontrolujte dostupné úložiště a zkuste to prosím znovu.';

  @override
  String get syncInvalidFile => 'Omi nemohl nahrát soubor v tomto formátu. Pro pomoc kontaktujte podporu.';

  @override
  String get transcriptReadUnavailable => 'Tento přepis momentálně nemůžeme načíst.';

  @override
  String get connectDotStepPaste => 'Vložte zkopírovanou zprávu do svého Dotu.';

  @override
  String get connectDotSetUp => 'Nastavit v Dotu';

  @override
  String homeOfflineUpdated(String time) {
    return 'Offline · Aktualizováno $time';
  }

  @override
  String homeCouldNotRefreshUpdated(String time) {
    return 'Obnovení se nezdařilo · Aktualizováno $time';
  }

  @override
  String homeLastUpdated(String time) {
    return 'Naposledy aktualizováno $time';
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
  String get batteryAfterFirstCharge => 'Baterie se zobrazí po prvním nabití (~20–30 min)';

  @override
  String get batteryChargingFirstReading => 'Nabíjení baterie · odečet za ~20–30 min';

  @override
  String get batteryFirstChargeFullLabel => 'Plné nabití';

  @override
  String get batteryFirstChargeFullValue => 'Zhruba 45–60 minut';

  @override
  String get batteryFirstChargeReliableLabel => 'Spolehlivý odečet';

  @override
  String get batteryFirstChargeReliableValue => 'Zhruba 20–30 minut na nabíječce';

  @override
  String get batteryFirstChargeSheetBody =>
      'Procento nabití baterie vašeho Omi se po prvním nabití stane spolehlivým. Do té doby ho skrýváme, abyste neviděli nepřesnou hodnotu.';

  @override
  String get batteryFirstChargeSheetTitle => 'Odečet baterie';

  @override
  String get batteryFirstChargeUnplugTip =>
      'Během nabíjení může odečet zůstat skrytý, dokud Omi na chvíli nesundáte z nabíječky.';

  @override
  String get pairingEmptyBlue => 'Modré světlo? Odpojte Omi od svého druhého telefonu.';

  @override
  String get pairingEmptyRed => 'Stálé nebo blikající červené světlo? Držte Omi blízko vašeho iPhonu.';

  @override
  String get pairingEmptyWake => 'Žádné světlo? Jednou stiskněte tlačítko na Omi. Stále zhasnuté? Nabijte ho.';

  @override
  String get useLocationInChat => 'Používat polohu v chatu';

  @override
  String get useLocationInChatDesc =>
      'Sdílejte svou polohu s chatem Omi a vyhledáváním na webu pro místní odpovědi, jako je počasí a okolní místa.';

  @override
  String get pairingTurnBluetoothOn => 'Zapnout Bluetooth';

  @override
  String get pairingAndroidBluetoothOff => 'Bluetooth je vypnuté. Zapněte ho, abyste našli svůj Omi.';

  @override
  String get pairingBluetoothWaiting => 'Omi začne hledat, jakmile bude Bluetooth připraven.';

  @override
  String get pairingBluetoothUnavailable => 'Zkontrolujte nastavení Bluetooth v telefonu a zkuste to znovu.';

  @override
  String get pairingNearbyDevices => 'Povolit zařízení v okolí';

  @override
  String get pairingNearbyReason =>
      'Omi potřebuje toto oprávnění k nalezení vašeho nositelného zařízení a připojení k němu.';

  @override
  String get pairingLocationReason => 'Tato verze Androidu potřebuje přístup k poloze, aby našla váš Omi.';

  @override
  String get pairingNearbySettings => 'V Nastavení klepněte na Oprávnění a povolte zařízení v okolí pro Omi.';

  @override
  String get pairingLocationSettings =>
      'V Nastavení klepněte na Oprávnění a povolte polohu pro Omi při používání aplikace.';

  @override
  String get pairingBluetoothOffTitle => 'Zapnout Bluetooth';

  @override
  String get pairingBluetoothWaitingTitle => 'Čekání na Bluetooth';

  @override
  String get pairingBluetoothUnavailableTitle => 'Bluetooth není k dispozici';

  @override
  String get setupGetOmiDevice => 'Pořiďte si Omi';

  @override
  String get pairingErrorTryAgain => 'Nepodařilo se nám připojit. Zkusme to znovu.';
}
