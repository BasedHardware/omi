// ignore: unused_import
import 'package:intl/intl.dart' as intl;
import 'app_localizations.dart';

// ignore_for_file: type=lint

/// The translations for Slovenian (`sl`).
class AppLocalizationsSl extends AppLocalizations {
  AppLocalizationsSl([String locale = 'sl']) : super(locale);

  @override
  String get chunkTimelineSharing => 'Deli poročila o zanesljivosti snemanja';

  @override
  String get chunkTimelineSharingDescription =>
      'Podpori Omi pošljite čase snemanja, stanje nalaganja in stanje naprave, da lahko razišče manjkajoče posnetke. Poročila ne vsebujejo zvoka ali prepisov.';

  @override
  String get sessionExpiredSignInAgain => 'Seja je potekla — znova se prijavite.';

  @override
  String get appTitle => 'Omi';

  @override
  String get conversationTab => 'Pogovor';

  @override
  String get transcriptTab => 'Prepis';

  @override
  String get actionItemsTab => 'Naloge';

  @override
  String get deleteConversationTitle => 'Izbriši pogovor?';

  @override
  String get conversationDeleteCloudWarning =>
      'Kopije v oblaku se izbrišejo iz vašega računa in vseh sinhroniziranih naprav. Po izteku časa za razveljavitev je izbris dokončen.';

  @override
  String get deleteConversationMessage =>
      'Izbrišejo se tudi povezane naloge, zvočni posnetki in spomini. Spomini, ki ste jih napisali ali uredili, ostanejo.';

  @override
  String get confirm => 'Potrdi';

  @override
  String get cancel => 'Prekliči';

  @override
  String get ok => 'V redu';

  @override
  String get delete => 'Izbriši';

  @override
  String get add => 'Dodaj';

  @override
  String get update => 'Posodobi';

  @override
  String get save => 'Shrani';

  @override
  String get edit => 'Uredi';

  @override
  String get close => 'Zapri';

  @override
  String get clear => 'Počisti';

  @override
  String get copyTranscript => 'Kopiraj prepis';

  @override
  String get copySummary => 'Kopiraj povzetek';

  @override
  String get copyConversationId => 'Kopiraj ID pogovora';

  @override
  String get conversationIdCopied => 'ID pogovora je bil kopiran v odložišče';

  @override
  String get testPrompt => 'Testiraj poziv';

  @override
  String get reprocessConversation => 'Ponovno obdelaj pogovor';

  @override
  String get deleteConversation => 'Izbriši pogovor';

  @override
  String get contentCopied => 'Vsebina kopirana v odložišče';

  @override
  String get failedToUpdateStarred => 'Posodobitev označene postavke je spodletela.';

  @override
  String get conversationUrlNotShared => 'URL pogovora ni bilo mogoče deliti.';

  @override
  String get errorProcessingConversation => 'Napaka pri obdelavi pogovora. Prosimo, poskusite ponovno pozneje.';

  @override
  String get noInternetConnection => 'Ni internetne povezave';

  @override
  String get unableToDeleteConversation => 'Pogovora ni mogoče izbrisati';

  @override
  String get somethingWentWrong => 'Kaj se je storilo narobe! Prosimo, poskusite ponovno pozneje.';

  @override
  String get copyErrorMessage => 'Kopiraj sporočilo o napaki';

  @override
  String get errorCopied => 'Sporočilo o napaki je kopirano v odložišče';

  @override
  String get remaining => 'Preostalo';

  @override
  String get loading => 'Nalaganje…';

  @override
  String get loadingDuration => 'Nalaganje trajanja…';

  @override
  String secondsCount(int count) {
    return '$count sekund';
  }

  @override
  String get people => 'Ljudje';

  @override
  String get addNewPerson => 'Dodaj novo osebo';

  @override
  String get editPerson => 'Uredi osebo';

  @override
  String get createPersonHint => 'Ustvari novo osebo in nauči Omi, da prepozna tudi njihov glas!';

  @override
  String get speechProfile => 'Glasovni profil';

  @override
  String sampleNumber(int number) {
    return 'Vzorec $number';
  }

  @override
  String get settings => 'Nastavitve';

  @override
  String get language => 'Jezik';

  @override
  String get selectLanguage => 'Izberi jezik';

  @override
  String get deleting => 'Brisanje…';

  @override
  String get pleaseCompleteAuthentication =>
      'Prosimo, dokončajte avtentifikacijo v brskalniku. Ko ste končali, se vrnite v aplikacijo.';

  @override
  String get failedToStartAuthentication => 'Avtentifikacija se ni mogla začeti';

  @override
  String get importStarted => 'Uvoz je začet! Obveščeni boste, ko bo zaključen.';

  @override
  String get failedToStartImport => 'Uvoz se ni mogel začeti. Prosimo, poskusite ponovno.';

  @override
  String get couldNotAccessFile => 'Izbrane datoteke ni bilo mogoče dostopiti';

  @override
  String get askOmi => 'Vprašaj Omi';

  @override
  String get done => 'Gotovo';

  @override
  String get disconnected => 'Odklopljeno';

  @override
  String get searching => 'Iskanje';

  @override
  String get connectDevice => 'Poveži napravo';

  @override
  String get monthlyLimitReached => 'Dosegli ste mesečno omejitev.';

  @override
  String get checkUsage => 'Preverite uporabo';

  @override
  String get syncingRecordings => 'Sinhroniziranje posnetkov';

  @override
  String get recordingsToSync => 'Posnetki za sinhroniziranje';

  @override
  String get allCaughtUp => 'Vsi ujeti';

  @override
  String get sync => 'Sinhroniziraj';

  @override
  String get pendantUpToDate => 'Obesek je posodobljen';

  @override
  String get allRecordingsSynced => 'Vsi posnetki so sinhronizirani';

  @override
  String get syncingInProgress => 'Sinhroniziranje je v teku';

  @override
  String get readyToSync => 'Pripravljen za sinhroniziranje';

  @override
  String get tapSyncToStart => 'Dotakni se sinhroniziranja za začetek';

  @override
  String get pendantStopQuestionTitle => 'Zakaj ste prenehali nositi obesek?';

  @override
  String get pendantStopReasonUncomfortable => 'Neprijetno za nošenje';

  @override
  String get pendantStopReasonHabit => 'Pozabljam ga ali pa mi ni uspelo vzpostaviti navade';

  @override
  String get pendantStopReasonCharging => 'Polnjenje je neprijetno';

  @override
  String get pendantStopReasonValue => 'Ni dovolj uporaben';

  @override
  String get pendantStopReasonDevice => 'Težava z napravo';

  @override
  String get pendantStopReasonOther => 'Drugo';

  @override
  String get pendantStopOptionalNote => 'Dodaj opombo (neobvezno)';

  @override
  String get pendantStopSendNote => 'Pošlji opombo';

  @override
  String get pendantStopQuestionThanks => 'Hvala za vaše povratne informacije';

  @override
  String get pendantNotConnected => 'Obesek ni priključen. Povežite se za sinhroniziranje.';

  @override
  String get everythingSynced => 'Vse je že sinhronizirano.';

  @override
  String get recordingsNotSynced => 'Imate posnetke, ki še niso sinhronizirani.';

  @override
  String get syncingBackground => 'Posnetke boste nadaljovali s sinhroniziranjem v ozadju.';

  @override
  String get noConversationsYet => 'Še ni pogovorov';

  @override
  String get noStarredConversations => 'Ni označenih pogovorov';

  @override
  String get starConversationHint => 'Če želite označiti pogovor, ga odprite in se dotaknite ikone zvezde v glavi.';

  @override
  String get searchConversations => 'Iskanje pogovorov';

  @override
  String selectedCount(int count) {
    return '$count izbrano';
  }

  @override
  String get merge => 'Združi';

  @override
  String get mergeConversations => 'Združi pogovore';

  @override
  String mergeConversationsMessage(int count) {
    return 'To bo združilo $count pogovorov v enega. Izvirni pogovori bodo izbrisani in jih ne bo mogoče obnoviti.';
  }

  @override
  String get mergingInBackground => 'Združevanje v ozadju. To lahko traja malo.';

  @override
  String get failedToStartMerge => 'Združevanje se ni moglo začeti';

  @override
  String get askAnything => 'Vprašaj kaj koli';

  @override
  String get noMessagesYet => 'Še ni sporočil!\nZakaj ne bi začeli pogovora?';

  @override
  String get deletingMessages => 'Brisanje vaših sporočil iz Ominega pomnenja…';

  @override
  String get messageCopied => '✨ Sporočilo kopirano v odložišče';

  @override
  String get cannotReportOwnMessage => 'Ne morete prijaviti svojih lastnih sporočil.';

  @override
  String get reportMessage => 'Prijavite sporočilo';

  @override
  String get reportMessageConfirm => 'Prijavim to sporočilo?';

  @override
  String get messageReported => 'Sporočilo je bilo uspešno prijavljeno.';

  @override
  String get thankYouFeedback => 'Hvala za vaše povratne informacije!';

  @override
  String get clearChat => 'Počisti klepet';

  @override
  String get clearChatConfirm => 'Vsa sporočila v tem klepetu bodo izbrisana. Tega ni mogoče razveljaviti.';

  @override
  String get maxFilesLimit => 'Hkrati lahko naložite samo 4 datoteke';

  @override
  String get chatWithOmi => 'Klepetaj z Omi';

  @override
  String get apps => 'Aplikacije';

  @override
  String get noAppsFound => 'Nobena aplikacija ni bila najdena';

  @override
  String get tryAdjustingSearch => 'Poskusite prilagoditi iskanje ali filtre';

  @override
  String get createYourOwnApp => 'Ustvari svojo aplikacijo';

  @override
  String get searchApps => 'Iskanje aplikacij';

  @override
  String get myApps => 'Ustvarjeno od mene';

  @override
  String get installedApps => 'Nameščene aplikacije';

  @override
  String get unableToFetchApps =>
      'Aplikacij ni bilo mogoče pridobiti :(\n\nProsimo, preverite internetno povezavo in poskusite ponovno.';

  @override
  String get aboutOmi => 'O Omi';

  @override
  String get privacyPolicy => 'Politika zasebnosti';

  @override
  String get visitWebsite => 'Obiščite spletno mesto';

  @override
  String get helpOrInquiries => 'Pomoč ali vprašanja?';

  @override
  String get joinCommunity => 'Pridružite se skupnosti!';

  @override
  String get deleteAccountTitle => 'Izbriši račun';

  @override
  String get deleteAccountConfirm => 'Ali ste prepričani, da želite izbrisati svoj račun?';

  @override
  String get cannotBeUndone => 'To ne može biti razveljaviti.';

  @override
  String get allDataErased => 'Vaši spomini in pogovori bodo izbrisani.';

  @override
  String get appsDisconnected => 'Vaše aplikacije in integracije bodo prekinjene.';

  @override
  String get exportBeforeDelete =>
      'Podatke lahko izvozite pred brisanjem računa, vendar jih po brisanju ni mogoče obnoviti.';

  @override
  String get deleteAccountCheckbox =>
      'Razumem, da je brisanje računa trajno in da bodo vsi podatki, vključno s spomini in pogovori, izginuli in jih ni mogoče obnoviti.';

  @override
  String get areYouSure => 'Ali ste prepričani?';

  @override
  String get deleteAccountFinal =>
      'To dejanje je nepovratno in bo trajno izbrisalo vaš račun in vse povezane podatke. Ali ste prepričani, da želite nadaljevati?';

  @override
  String get deleteNow => 'Izbriši zdaj';

  @override
  String get goBack => 'Pojdi nazaj';

  @override
  String get checkBoxToConfirm => 'Potrdite polje, da potrdite, da je brisanje računa trajno in nepovratno.';

  @override
  String get profile => 'Profil';

  @override
  String get name => 'Ime';

  @override
  String get email => 'E-pošta';

  @override
  String get customVocabulary => 'Prilagojena besedila';

  @override
  String get identifyingOthers => 'Identifikacija drugih';

  @override
  String get paymentMethods => 'Načini plačila';

  @override
  String get conversationDisplay => 'Prikaz pogovora';

  @override
  String get dataPrivacy => 'Zasebnost podatkov';

  @override
  String get userId => 'ID uporabnika';

  @override
  String get notSet => 'Ni nastavljeno';

  @override
  String get userIdCopied => 'ID uporabnika je kopiran v odložišče';

  @override
  String get systemDefault => 'Privzeto sistemsko';

  @override
  String get planAndUsage => 'Načrt in uporaba';

  @override
  String get offlineSync => 'Sinhroniziranje brez povezave';

  @override
  String get autoSync => 'Samodejna sinhronizacija';

  @override
  String get autoSyncDescription => 'Samodejno sinhroniziraj posnetke brez povezave, ko se naprava poveže';

  @override
  String get omiButtonActions => 'Dejanja gumba Omi';

  @override
  String get deviceSettings => 'Nastavitve naprave';

  @override
  String get integrations => 'Integracije';

  @override
  String get suggestFeature => 'Predlagaj funkcijo';

  @override
  String get helpCenter => 'Центр помоћи';

  @override
  String get developerSettings => 'Nastavitve razvojnika';

  @override
  String get getOmiForMac => 'Prenesite Omi za Mac';

  @override
  String get referralProgram => 'Program priporočil';

  @override
  String get signOut => 'Odjava';

  @override
  String get appAndDeviceCopied => 'Podrobnosti aplikacije in naprave so kopirane';

  @override
  String get wrapped2025 => 'Wrapped 2025';

  @override
  String get yourPrivacyYourControl => 'Vaša zasebnost, vaš nadzor';

  @override
  String get learnMore => 'Izvedite več…';

  @override
  String get dataProtectionLevel => 'Raven zaščite podatkov';

  @override
  String get appAccess => 'Dostop aplikacije';

  @override
  String get appAccessDesc =>
      'Naslednje aplikacije lahko dostopajo do vaših podatkov. Dotaknite se aplikacije za upravljanje njenih dovoljenj.';

  @override
  String get noAppsExternalAccess => 'Nobena nameščena aplikacija nima zunanjega dostopa do vaših podatkov.';

  @override
  String get deviceName => 'Ime naprave';

  @override
  String get deviceId => 'ID naprave';

  @override
  String get firmware => 'Firmware';

  @override
  String get sdCardSync => 'Sinhroniziranje SD kartice';

  @override
  String get hardwareRevision => 'Revizija strojne opreme';

  @override
  String get modelNumber => 'Številka modela';

  @override
  String get manufacturer => 'Proizvajalec';

  @override
  String get doubleTap => 'Dvojni dotik';

  @override
  String get ledBrightness => 'Svetlost LED';

  @override
  String get micGain => 'Povečanje mikrofona';

  @override
  String get disconnect => 'Odkloči';

  @override
  String get forgetDevice => 'Pozabi napravo';

  @override
  String get chargingIssues => 'Težave s polnjenjem';

  @override
  String get disconnectDevice => 'Odkloči napravo';

  @override
  String get unpairDevice => 'Prekinji povezavo naprave';

  @override
  String get unpairAndForget => 'Prekinji povezavo in pozabi napravo';

  @override
  String get deviceDisconnectedMessage => 'Vaš Omi je bil odklopljen 😔';

  @override
  String get deviceUnpairedMessage =>
      'Naprava je preklopljena. Pojdite v Nastavitve > Bluetooth in pozabite napravo, da dokončate preklapljanje.';

  @override
  String get unpairDialogTitle => 'Prekinji povezavo naprave';

  @override
  String get unpairDialogMessage =>
      'To bo prekinilo povezavo naprave, da se jo lahko poveže z drugim telefonom. Trebat ćete ići na Postavke > Bluetooth i zaboraviti uređaj da završite proces.';

  @override
  String get deviceLastKnownLocation => 'Zadnja znana lokacija';

  @override
  String get deviceApproximateLocation => 'Približna zadnja lokacija';

  @override
  String deviceLastSeenWhen(String when) {
    return 'Nazadnje videno $when';
  }

  @override
  String get deviceLastSeenJustNow => 'Nazadnje videno pravkar';

  @override
  String deviceLocationSavedWhen(String when) {
    return 'Lokacija shranjena $when, pred odklopom';
  }

  @override
  String get openInMaps => 'Odpri v Zemljevidih';

  @override
  String get deviceSaveLastLocation => 'Shrani zadnjo lokacijo';

  @override
  String get deviceSaveLastLocationDesc =>
      'Omogočite dostop do lokacije, da boste naslednjič videli, kje se naprava odklopi.';

  @override
  String get deviceNotConnected => 'Naprava ni priključena';

  @override
  String get connectDeviceMessage => 'Povežite svojo Omi napravo za dostop\ndo nastavitev naprave in prilagoditve';

  @override
  String get deviceInfoSection => 'Informacije o napravi';

  @override
  String get customizationSection => 'Prilagoditev';

  @override
  String get hardwareSection => 'Strojna oprema';

  @override
  String get v2Undetected => 'Sinhronizacija brez povezave ni na voljo';

  @override
  String get v2UndetectedMessage =>
      'Sinhronizacija brez povezave zahteva povezano napravo Omi s pomnilnikom na kartici SD. Vaša trenutna naprava tega ne podpira.';

  @override
  String get endConversation => 'Končaj pogovor';

  @override
  String get pauseResume => 'Pause/Resume';

  @override
  String get starConversation => 'Označi pogovor';

  @override
  String get doubleTapAction => 'Dejanje dvojnega dotika';

  @override
  String get endAndProcess => 'Končaj in obdelaj pogovor';

  @override
  String get pauseResumeRecording => 'Pause/Resume snemanje';

  @override
  String get starOngoing => 'Označi potekajući pogovor';

  @override
  String get off => 'Izključeno';

  @override
  String get max => 'Maks';

  @override
  String get mute => 'Utišaj';

  @override
  String get quiet => 'Tiho';

  @override
  String get normal => 'Normalno';

  @override
  String get high => 'Visoko';

  @override
  String get micGainDescMuted => 'Mikrofon je utišan';

  @override
  String get micGainDescLow => 'Zelo tiho - za glasne okolice';

  @override
  String get micGainDescModerate => 'Tiho - za zmerno hrupa';

  @override
  String get micGainDescNeutral => 'Nevtralno - uravnoteženo snemanje';

  @override
  String get micGainDescSlightlyBoosted => 'Rahlo povečano - normalna uporaba';

  @override
  String get micGainDescBoosted => 'Povečano - za tihna okolica';

  @override
  String get micGainDescHigh => 'Visoko - za oddaljene ali mehke glasove';

  @override
  String get micGainDescVeryHigh => 'Zelo visoko - za zelo tiho virom';

  @override
  String get micGainDescMax => 'Največje - uporabljajte previdno';

  @override
  String get developerSettingsTitle => 'Nastavitve razvojnika';

  @override
  String get saving => 'Shranjevanje…';

  @override
  String get beta => 'BETA';

  @override
  String get transcription => 'Transkripcija';

  @override
  String get conversationTimeout => 'Časovna omejitev pogovora';

  @override
  String get conversationTimeoutConfig => 'Kako dolgo Omi čaka v tišini, preden konča pogovor';

  @override
  String get importData => 'Uvozite podatke';

  @override
  String get debugDiagnostics => 'Razhroščevanje in diagnostika';

  @override
  String get endpointUrl => 'URL končne točke';

  @override
  String get noApiKeys => 'Še ni ključev API';

  @override
  String get createKeyToStart => 'Ustvarite ključ za začetek';

  @override
  String get createKey => 'Ustvari ključ';

  @override
  String get docs => 'Dokumenti';

  @override
  String get yourOmiInsights => 'Vaši Omi uvidi';

  @override
  String get today => 'Danes';

  @override
  String get thisMonth => 'Ta mesec';

  @override
  String get thisYear => 'To leto';

  @override
  String get allTime => 'Ves čas';

  @override
  String get noActivityYet => 'Ni aktivnosti';

  @override
  String get startConversationToSeeInsights => 'Začnite pogovor z Omi\nda vidite svoje uvide v uporabi tukaj.';

  @override
  String get listening => 'Poslušanje';

  @override
  String get listeningSubtitle => 'Skupni čas, ko je Omi aktivno poslušal.';

  @override
  String get understanding => 'Razumevanje';

  @override
  String get providing => 'Zagotavljanje';

  @override
  String get providingSubtitle => 'Naloge in opombe, samodejno zajete.';

  @override
  String get remembering => 'Pomnjenje';

  @override
  String get unlimitedPlan => 'Omi Pro';

  @override
  String get managePlan => 'Upravljajte načrt';

  @override
  String cancelAtPeriodEnd(String date) {
    return 'Vaš načrt bo preklican na $date.';
  }

  @override
  String get basicPlan => 'Brezplačni načrt';

  @override
  String usageLimitMessage(String used, int limit) {
    return '$used od $limit minut porabljenega';
  }

  @override
  String get upgrade => 'Nadgradi';

  @override
  String get upgradeToUnlimited => 'Nadgradi na Omi Pro';

  @override
  String basicPlanDesc(int limit) {
    return 'Vaš načrt vključuje $limit brezplačnih minut na mesec. Nadgrajeno za neomejeno.';
  }

  @override
  String get shareStatsMessage => 'Delim Omi statistiko! (omi.me - vaš vedno dostopen AI pomočnik)';

  @override
  String get sharePeriodToday => 'Danes je Omi:';

  @override
  String get sharePeriodMonth => 'Ta mesec je Omi:';

  @override
  String get sharePeriodYear => 'To leto je Omi:';

  @override
  String get sharePeriodAllTime => 'Doslej je Omi:';

  @override
  String shareStatsListened(String minutes) {
    return '🎧 Poslušal $minutes minut';
  }

  @override
  String shareStatsWords(String words) {
    return '🧠 Razumel $words besed';
  }

  @override
  String shareStatsInsights(String count) {
    return '✨ Zagotovil $count uvidov';
  }

  @override
  String shareStatsMemories(String count) {
    return '📚 Spomniti se $count spominov';
  }

  @override
  String get debugLogs => 'Dnevniki razhroščevanja';

  @override
  String get debugLogsAutoDelete => 'Samodejno briše po 3 dneh.';

  @override
  String get noLogFilesFound => 'Nobena dnevniška datoteka ni bila najdena.';

  @override
  String get omiDebugLog => 'Omi dnevnik razhroščevanja';

  @override
  String get logShared => 'Dnevnik deljen';

  @override
  String get selectLogFile => 'Izberite dnevniško datoteko';

  @override
  String get shareLogs => 'Delite dnevnike';

  @override
  String get debugLogCleared => 'Dnevnik razhroščevanja je počišten';

  @override
  String get exportStarted => 'Izvoz je začet. To lahko traja nekaj sekund…';

  @override
  String get exportAllData => 'Izvozi vse podatke';

  @override
  String get exportDataDesc => 'Izvozi pogovore v datoteko JSON';

  @override
  String get exportedConversations => 'Izvoženi pogovori iz Omi';

  @override
  String get exportShared => 'Izvoz deljen';

  @override
  String get deleteKnowledgeGraphTitle => 'Izbriši graf znanja?';

  @override
  String get knowledgeGraphDeleted => 'Graf znanja je izbrisan';

  @override
  String deleteGraphFailed(String error) {
    return 'Brisanje grafa je spodletelo: $error';
  }

  @override
  String get deleteKnowledgeGraph => 'Izbriši graf znanja';

  @override
  String get mcp => 'MCP';

  @override
  String get mcpServer => 'MCP strežnik';

  @override
  String get mcpServerDesc => 'Povežite AI pomočnike s svojimi podatki';

  @override
  String get serverUrl => 'URL strežnika';

  @override
  String get urlCopied => 'URL kopiran';

  @override
  String get apiKeyAuth => 'Avtentifikacija ključa API';

  @override
  String get header => 'Glava';

  @override
  String get authorizationBearer => 'Avtorizacija: Bearer <key>';

  @override
  String get oauth => 'OAuth';

  @override
  String get clientId => 'ID odjemalca';

  @override
  String get clientSecret => 'Skrivnost odjemalca';

  @override
  String get useMcpApiKey => 'Uporabite svoj ključ MCP API';

  @override
  String get webhooks => 'Webhooks';

  @override
  String get conversationEvents => 'Dogodki pogovora';

  @override
  String get newConversationCreated => 'Nov pogovor je ustvarjen';

  @override
  String get realtimeTranscript => 'Pravi čas prepisa';

  @override
  String get transcriptReceived => 'Prepis je prejeti';

  @override
  String get audioBytes => 'Avdio bajti';

  @override
  String get audioDataReceived => 'Avdio podatki prejeti';

  @override
  String get intervalSeconds => 'Interval (sekund)';

  @override
  String get daySummary => 'Povzetek dneva';

  @override
  String get summaryGenerated => 'Povzetek je generiran';

  @override
  String get claudeDesktop => 'Claude Desktop';

  @override
  String get copyConfig => 'Kopiraj konfigurацију';

  @override
  String get configCopied => 'Konfiguracija kopirana v odložišče';

  @override
  String get listeningMins => 'Poslušanje (min)';

  @override
  String get understandingWords => 'Razumevanje (besed)';

  @override
  String get insights => 'Uvidi';

  @override
  String get memories => 'Spomin';

  @override
  String minsUsedThisMonth(String used, int limit) {
    return '$used od $limit min porabljenega ta mesec';
  }

  @override
  String get visibility => 'Vidljivost';

  @override
  String get visibilitySubtitle => 'Nadzor, kateri pogovori se pojavljajo na vaši seznamu';

  @override
  String get showShortConversations => 'Prikaži kratke pogovore';

  @override
  String get showShortConversationsDesc => 'Prikaži pogovore krajše od praga';

  @override
  String get showDiscardedConversations => 'Prikaži filtrirane pogovore';

  @override
  String get showDiscardedConversationsDesc =>
      'Vključi filtrirane pogovore in pogovore s hrupom v ozadju na domovskem zaslonu';

  @override
  String get shortConversationThreshold => 'Prag kratke pogovora';

  @override
  String get shortConversationThresholdSubtitle => 'Pogovori krajši od tega bodo skriti, razen če je omogočeno zgoraj';

  @override
  String get durationThreshold => 'Prag trajanja';

  @override
  String get durationThresholdDesc => 'Skrij pogovore krajše od tega';

  @override
  String minLabel(int count) {
    return '$count min';
  }

  @override
  String get customVocabularyTitle => 'Prilagojena besedila';

  @override
  String get addWords => 'Dodaj besede';

  @override
  String get addWordsDesc => 'Imena, pogoji ali neobičajne besede';

  @override
  String get vocabularyHint => 'Omi, Callie, OpenAI';

  @override
  String get connect => 'Povežite';

  @override
  String get comingSoon => 'Kmalu';

  @override
  String get integrationsFooter => 'Povežite svoje aplikacije za prikaz podatkov in metrike v klepetu.';

  @override
  String get completeAuthInBrowser =>
      'Prosimo, dokončajte avtentifikacijo v brskalniku. Ko ste končali, se vrnite v aplikacijo.';

  @override
  String failedToStartAuth(String appName) {
    return 'Avtentifikacija $appName se ni mogla začeti';
  }

  @override
  String disconnectAppTitle(String appName) {
    return 'Prekini $appName?';
  }

  @override
  String disconnectAppMessage(String appName) {
    return '$appName lahko kadar koli znova povežete.';
  }

  @override
  String disconnectedFrom(String appName) {
    return 'Odklopljeno iz $appName';
  }

  @override
  String get failedToDisconnect => 'Odklapljanje je spodletelo';

  @override
  String connectTo(String appName) {
    return 'Povežite se s $appName';
  }

  @override
  String authAccessMessage(String appName) {
    return 'Dovoljiti morate Omi dostop do podatkov $appName. To bo odpro vaš brskalnik za avtentifikacijo.';
  }

  @override
  String get continueAction => 'Nadaljuj';

  @override
  String get languageTitle => 'Jezik';

  @override
  String get primaryLanguage => 'Primarni jezik';

  @override
  String get automaticTranslation => 'Samodejni prevod';

  @override
  String get detectLanguages => 'Zaznaj 10+ jezikov';

  @override
  String get authorizeSavingRecordings => 'Avtoriziraj shranjevanje posnetkov';

  @override
  String get thanksForAuthorizing => 'Hvala, ker ste avtorizirali!';

  @override
  String get needYourPermission => 'Potrebujemo vašo dovoljenje';

  @override
  String get alreadyGavePermission =>
      'Že ste nam dali dovoljenje za shranjevanje vaših posnetkov. Tu je opomnik, zakaj ga potrebujemo:';

  @override
  String get wouldLikePermission => 'Radi bi vaše dovoljenje za shranjevanje vaših glasovnih posnetkov. Evo zakaj:';

  @override
  String get improveSpeechProfile => 'Izboljšaj svoj profil govora';

  @override
  String get improveSpeechProfileDesc =>
      'Posnetke uporabljamo za dodatno usposabljanje in izboljšanje vašega osebnega profila govora.';

  @override
  String get trainFamilyProfiles => 'Profilov usposabljanja za prijatelje in družino';

  @override
  String get trainFamilyProfilesDesc =>
      'Vaši posnetki nam pomagajo prepoznati in ustvariti profile za vaše prijatelje in družino.';

  @override
  String get enhanceTranscriptAccuracy => 'Izboljšaj natančnost prepisa';

  @override
  String get legalNotice =>
      'Pravno obvestilo: Zakonitost snemanja in shranjevanja podatkov govora se lahko razlikuje glede na vašo lokacijo in kako uporabljate to funkcijo. Vaša odgovornost je, da zagotovite skladnost z lokalnimi zakoni in predpisi.';

  @override
  String get alreadyAuthorized => 'Že avtorizirano';

  @override
  String get authorize => 'Avtoriziraj';

  @override
  String get revokeAuthorization => 'Prekliči avtorizacijo';

  @override
  String get authorizationSuccessful => 'Avtorizacija je bila uspešna!';

  @override
  String get failedToAuthorize => 'Avtorizacija ni uspela. Poskusite znova.';

  @override
  String get authorizationRevoked => 'Avtorizacija je bila preklicana.';

  @override
  String get recordingsDeleted => 'Posnetki so izbrisani.';

  @override
  String get failedToRevoke => 'Preklicanje avtorizacije ni uspelo. Poskusite znova.';

  @override
  String get permissionRevokedTitle => 'Dovoljenka je bila preklicana';

  @override
  String get permissionRevokedMessage => 'Ali želite, da izbrišemo tudi vse vaše obstoječe posnetke?';

  @override
  String get yes => 'Da';

  @override
  String get editName => 'Uredi ime';

  @override
  String get howShouldOmiCallYou => 'Kako te mora Omi oslovljati?';

  @override
  String get enterYourName => 'Vnesite svoje ime';

  @override
  String get nameCannotBeEmpty => 'Ime ne sme biti prazno';

  @override
  String get nameUpdatedSuccessfully => 'Ime je bilo uspešno posodobljeno!';

  @override
  String calendarReadSelectionHelp(String calendar) {
    return 'Beri izbrane koledarje. Novi dogodki uporabljajo $calendar.';
  }

  @override
  String get calendarSettings => 'Nastavitve koledarja';

  @override
  String get calendarProviders => 'Ponudniki koledarjev';

  @override
  String get macOsCalendar => 'Koledar macOS';

  @override
  String get connectMacOsCalendar => 'Povežite svoj lokalni koledar macOS';

  @override
  String get googleCalendar => 'Google Koledar';

  @override
  String get syncGoogleAccount => 'Sinhroniziraj z Google Accounts';

  @override
  String get showMeetingsMenuBar => 'Pokaži prihajajo sestanke v menijski vrstici';

  @override
  String get showMeetingsMenuBarDesc =>
      'Prikaži svoj naslednji sestanek in čas do njegovega začetka v menijski vrstici macOS';

  @override
  String get showEventsNoParticipants => 'Pokaži dogodke brez udeležencev';

  @override
  String get showEventsNoParticipantsDesc =>
      'Če je omogočeno, »Prihajajo« prikazuje dogodke brez udeležencev ali video povezave.';

  @override
  String get yourMeetings => 'Vaši sestanki';

  @override
  String get refresh => 'Osveži';

  @override
  String get noUpcomingMeetings => 'Ni prihajajočih sestankov';

  @override
  String get checkingNextDays => 'Preverjam naslednjih 30 dni';

  @override
  String get tomorrow => 'Jutri';

  @override
  String get googleCalendarComingSoon => 'Integracija Google Koledarja - kmalu!';

  @override
  String connectedAsUser(String userId) {
    return 'Povezan kot uporabnik: $userId';
  }

  @override
  String get defaultWorkspace => 'Privzeto delovni prostor';

  @override
  String get tasksCreatedInWorkspace => 'Naloge bodo ustvarjene v tem delovnem prostoru';

  @override
  String get defaultProjectOptional => 'Privzeti projekt (neobavezno)';

  @override
  String get leaveUnselectedTasks => 'Pustite neizbranega za ustvarjanje nalog brez projekta';

  @override
  String get noProjectsInWorkspace => 'V tem delovnem prostoru ni projektov';

  @override
  String get conversationTimeoutDesc => 'Izberite, kako dolgo čakati v tišini, preden se pogovor avtomatično konča:';

  @override
  String get timeout2Minutes => '2 minuti';

  @override
  String get timeout2MinutesDesc => 'Konči pogovor po 2 minutah tišine';

  @override
  String get timeout5Minutes => '5 minut';

  @override
  String get timeout5MinutesDesc => 'Konči pogovor po 5 minutah tišine';

  @override
  String get timeout10Minutes => '10 minut';

  @override
  String get timeout10MinutesDesc => 'Konči pogovor po 10 minutah tišine';

  @override
  String get timeout30Minutes => '30 minut';

  @override
  String get timeout30MinutesDesc => 'Konči pogovor po 30 minutah tišine';

  @override
  String get timeout4Hours => '4 ure';

  @override
  String get timeout4HoursDesc => 'Konči pogovor po 4 urah tišine';

  @override
  String get conversationEndAfterHours => 'Pogovori se bodo končali po 4 urah tišine';

  @override
  String conversationEndAfterMinutes(int minutes) {
    return 'Pogovori se bodo končali po $minutes minuti(-ah) tišine';
  }

  @override
  String get tellUsPrimaryLanguage => 'Povejte nam svoj primarni jezik';

  @override
  String get languageForTranscription => 'Omi to jezik uporablja za transkripcije, povzetke in spomine.';

  @override
  String get singleLanguageModeInfo => 'Način enega jezika je omogočen. Prevajanje je onemogočeno za večjo natančnost.';

  @override
  String get searchLanguageHint => 'Poiščite jezik po imenu ali kodi';

  @override
  String get noLanguagesFound => 'Ni najdenih jezikov';

  @override
  String get skip => 'Preskoči';

  @override
  String languageSetTo(String language) {
    return 'Jezik je nastavljen na $language';
  }

  @override
  String get failedToSetLanguage => 'Nastavitev jezika ni uspela';

  @override
  String appSettings(String appName) {
    return '$appName Nastavitve';
  }

  @override
  String disconnectFromApp(String appName) {
    return 'Prekinite z $appName?';
  }

  @override
  String disconnectFromAppDesc(String appName) {
    return 'To bo odstranilo vašo avtentikacijo za $appName. Za ponovno uporabo se boste morali znova povežati.';
  }

  @override
  String connectedToApp(String appName) {
    return 'Povezano z $appName';
  }

  @override
  String get account => 'Račun';

  @override
  String actionItemsSyncedTo(String appName) {
    return 'Vaše naloge bodo sinhronizirane z vašim računom $appName';
  }

  @override
  String get defaultSpace => 'Privzor prostor';

  @override
  String get selectSpaceInWorkspace => 'Izberite prostor v delovnem prostoru';

  @override
  String get noSpacesInWorkspace => 'V tem delovnem prostoru ni prostorov';

  @override
  String get defaultList => 'Privzet seznam';

  @override
  String get tasksAddedToList => 'Naloge bodo dodane v ta seznam';

  @override
  String get noListsInSpace => 'V tem prostoru ni seznamov';

  @override
  String failedToLoadRepos(String error) {
    return 'Nalaganje skladišč ni uspelo: $error';
  }

  @override
  String get defaultRepoSaved => 'Privzeto skladišče je bilo shranjeno';

  @override
  String get failedToSaveDefaultRepo => 'Shranjevanje privzetega skladišča ni uspelo';

  @override
  String get defaultRepository => 'Privzeto skladišče';

  @override
  String get selectDefaultRepoDesc =>
      'Izberite privzeto skladišče za ustvarjanje težav. Pri ustvarjanju težav še vedno lahko določite drugo skladišče.';

  @override
  String get noReposFound => 'Ni najdenih skladišč';

  @override
  String get private => 'Zasebno';

  @override
  String updatedDate(String date) {
    return 'Posodobljeno $date';
  }

  @override
  String get yesterday => 'Včeraj';

  @override
  String daysAgo(int count) {
    return 'pred $count dnevi';
  }

  @override
  String get oneWeekAgo => 'pred 1 tednom';

  @override
  String weeksAgo(int count) {
    return 'pred $count tedni';
  }

  @override
  String get oneMonthAgo => 'pred 1 mesecem';

  @override
  String monthsAgo(int count) {
    return 'pred $count meseci';
  }

  @override
  String get issuesCreatedInRepo => 'Težave bodo ustvarjene v vašem privzetem skladišču';

  @override
  String get taskIntegrations => 'Integracije nalog';

  @override
  String get configureSettings => 'Nastavite nastavitve';

  @override
  String get completeAuthBrowser =>
      'Prosimo dokončajte avtentikacijo v brskalniku. Ko je to storjeno, se vrnite v aplikacijo.';

  @override
  String failedToStartAppAuth(String appName) {
    return 'Začetek avtentikacije $appName ni uspel';
  }

  @override
  String connectToAppTitle(String appName) {
    return 'Povežite se z $appName';
  }

  @override
  String authorizeOmiForTasks(String appName) {
    return 'Avtorizirati moramo Omi, da ustvari naloge v vašem $appName računu. To bo odprlo brskalnik za avtentikacijo.';
  }

  @override
  String get continueButton => 'Nadaljuj';

  @override
  String appIntegration(String appName) {
    return '$appName Integracija';
  }

  @override
  String integrationComingSoon(String appName) {
    return '$appName še ni podprt.';
  }

  @override
  String get gotIt => 'Razumem';

  @override
  String get tasksExportedOneApp => 'Naloge je mogoče izvoziti v eno aplikacijo naenkrat.';

  @override
  String get completeYourUpgrade => 'Dokončajte nadgradnjo';

  @override
  String get importConfiguration => 'Uvozite nastavitve';

  @override
  String get exportConfiguration => 'Izvozite nastavitve';

  @override
  String get bringYourOwn => 'Prinesite svoje';

  @override
  String get payYourSttProvider => 'Omi je brezplačen. Ponudniku transkripcije plačate neposredno vi.';

  @override
  String get omiUnlimited => 'Omi Unlimited';

  @override
  String get hostRequired => 'Potreben je gostitelj';

  @override
  String get validPortRequired => 'Potreben je veljaven port';

  @override
  String get validWebsocketUrlRequired => 'Potreben je veljaven WebSocket URL (wss://)';

  @override
  String get apiUrlRequired => 'Potreben je API URL';

  @override
  String get apiKeyRequired => 'Potreben je API ključ';

  @override
  String get invalidJsonConfig => 'Neveljavna JSON konfiguracija';

  @override
  String errorSaving(String error) {
    return 'Napaka pri shranjevanju: $error';
  }

  @override
  String get configCopiedToClipboard => 'Konfiguracija je bila kopirana v odložišče';

  @override
  String get pasteJsonConfig => 'Prilepite vašo JSON konfiguraciji spodaj:';

  @override
  String get addApiKeyAfterImport => 'Po uvozu boste morali dodati svoj API ključ';

  @override
  String get paste => 'Prilepite';

  @override
  String get import => 'Uvozite';

  @override
  String get invalidProviderInConfig => 'Neveljavni ponudnik v konfiguraciji';

  @override
  String importedConfig(String providerName) {
    return 'Uvozena $providerName konfiguracija';
  }

  @override
  String invalidJson(String error) {
    return 'Neveljavni JSON: $error';
  }

  @override
  String get provider => 'Ponudnik';

  @override
  String get live => 'Neposredno';

  @override
  String get onDevice => 'Na napravi';

  @override
  String get apiUrl => 'API URL';

  @override
  String get enterSttHttpEndpoint => 'Vnesite svoj STT HTTP končni točki';

  @override
  String get websocketUrl => 'WebSocket URL';

  @override
  String get enterLiveSttWebsocket => 'Vnesite svoj neposredni STT WebSocket končni točki';

  @override
  String get apiKey => 'API ključ';

  @override
  String get enterApiKey => 'Vnesite svoj API ključ';

  @override
  String get storedLocallyNeverShared => 'Ključ API se shrani v ta telefon in pošlje vašemu ponudniku prepisovanja.';

  @override
  String get host => 'Gostitelj';

  @override
  String get port => 'Port';

  @override
  String get advanced => 'Napredne';

  @override
  String get configuration => 'Konfiguracija';

  @override
  String get requestConfiguration => 'Konfiguriraj zahtevo';

  @override
  String get responseSchema => 'Shema odgovora';

  @override
  String get modified => 'Spremenjeno';

  @override
  String get resetRequestConfig => 'Resetuj zahtevo na privzeto';

  @override
  String get logs => 'Dnevniki';

  @override
  String get logsCopied => 'Dnevniki so kopirani';

  @override
  String get noLogsYet => 'Dnevnikov še ni. Posnemite nekaj, da vidite zahteve za vašega ponudnika transkripcije.';

  @override
  String deviceUsesCodec(String device, String reason) {
    return '$device snema v obliki, ki je ta ponudnik ne more prebrati ($reason), zato se namesto tega uporabi transkripcija Omi.';
  }

  @override
  String get omiTranscription => 'Omi Transkripcija';

  @override
  String get instantSpeakerLabels => 'Takojšnje oznake govorcev';

  @override
  String get languageTranslation => 'Prevajanje v 100+ jezikov';

  @override
  String get autoLanguageDetection => 'Samodejno zaznavanje jezika';

  @override
  String get saveChanges => 'Shrani spremembe';

  @override
  String get resetToDefault => 'Resetuj na privzeto';

  @override
  String get viewTemplate => 'Ogled predloge';

  @override
  String get trySomethingLike => 'Poskusite kaj podobnega…';

  @override
  String get tryIt => 'Poskusite';

  @override
  String get creatingPlan => 'Ustvarjam načrt';

  @override
  String get developingLogic => 'Razvijam logiko';

  @override
  String get designingApp => 'Oblikujem aplikacijo';

  @override
  String get generatingIconStep => 'Generiram ikono';

  @override
  String get finalTouches => 'Končni dotiki';

  @override
  String get processing => 'Obdelava';

  @override
  String get features => 'Lastnosti';

  @override
  String get creatingYourApp => 'Ustvarjam vašo aplikacijo…';

  @override
  String get generatingIcon => 'Generiram ikono…';

  @override
  String get whatShouldWeMake => 'Kaj bi morali narediti?';

  @override
  String get appName => 'Ime aplikacije';

  @override
  String get description => 'Opis';

  @override
  String get publicLabel => 'Javno';

  @override
  String get privateLabel => 'Zasebno';

  @override
  String get free => 'Brezplačno';

  @override
  String get perMonth => '/ Mesec';

  @override
  String get tailoredConversationSummaries => 'Prilagojeni povzetki pogovorov';

  @override
  String get customChatbotPersonality => 'Prilagojena osebnost chatbota';

  @override
  String get makePublic => 'Objavi javno';

  @override
  String get anyoneCanDiscover => 'Kdorkoli lahko odkrije vašo aplikacijo';

  @override
  String get onlyYouCanUse => 'Samo vi lahko uporabljate to aplikacijo';

  @override
  String get paidApp => 'Plačana aplikacija';

  @override
  String get usersPayToUse => 'Uporabniki plačajo za uporabo vaše aplikacije';

  @override
  String get freeForEveryone => 'Brezplačno za vse';

  @override
  String get perMonthLabel => '/ mesec';

  @override
  String get creating => 'Ustvarjanje…';

  @override
  String get createApp => 'Ustvari aplikacijo';

  @override
  String get searchingForDevices => 'Iščem naprave';

  @override
  String devicesFoundNearby(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'naprave',
      one: 'naprava',
    );
    return '$count $_temp0 v bližini';
  }

  @override
  String get pairingSuccessful => 'Povezava je vzpostavljena!';

  @override
  String errorConnectingAppleWatch(String error) {
    return 'Napaka pri povezovanju na Apple Watch: $error';
  }

  @override
  String get dontShowAgain => 'Ne prikaži več';

  @override
  String get iUnderstand => 'Razumem';

  @override
  String get enableBluetooth => 'Omogočite Bluetooth';

  @override
  String get bluetoothNeeded =>
      'Omi potrebuje Bluetooth za povezavo z vašo nosljivo napravo. Prosimo omogočite Bluetooth in poskusite znova.';

  @override
  String get contactSupport => 'Stopite v kontakt s podporo?';

  @override
  String get connectLater => 'Povežite se kasneje';

  @override
  String get grantPermissions => 'Dodelite dovoljenke';

  @override
  String get backgroundActivity => 'Aktivnost v ozadju';

  @override
  String get backgroundActivityDesc =>
      'Omi lahko nadaljuje s snemanjem, ko je zaslon izklopljen ali ko uporabljaš drugo aplikacijo.';

  @override
  String get locationAccess => 'Dostop do lokacije';

  @override
  String get locationAccessDesc => 'Da lahko Omi zabeleži, kje so potekali vaši pogovori.';

  @override
  String get notifications => 'Obvestila';

  @override
  String get notificationsDesc =>
      'Da vam Omi lahko pošilja povzetke pogovorov, opomnike za opravila in odgovore iz vaših aplikacij.';

  @override
  String get locationServiceDisabled => 'Storitev lokacije je onemogočena';

  @override
  String get locationServiceDisabledDesc =>
      'Lokacijske storitve so v tej napravi izklopljene. Vklopite jih v Nastavitvah.';

  @override
  String get backgroundLocationDenied => 'Dostop do lokacije v ozadju je zavrnjen';

  @override
  String get backgroundLocationDeniedDesc =>
      'Prosimo, pojdite v nastavitve naprave in nastavite dovoljenka za lokacijo na »Vedno dovoli«';

  @override
  String get lovingOmi => 'Vam je všeč Omi?';

  @override
  String get maybeLater => 'Morda pozneje';

  @override
  String get speechProfileIntro => 'Omi mora spoznati vaše cilje in vaš glas. Pozneje ga boste lahko spremenili.';

  @override
  String get getStarted => 'Začnite';

  @override
  String get allDone => 'Vse je storjeno!';

  @override
  String get skipThisQuestion => 'Preskoči to vprašanje';

  @override
  String get skipForNow => 'Preskoči za zdaj';

  @override
  String get connectionError => 'Napaka povezave';

  @override
  String get connectionErrorDesc =>
      'Povezava na strežnik ni uspela. Prosimo preverite internet povezavo in poskusite znova.';

  @override
  String get invalidRecordingMultipleSpeakers => 'Zaznana neveljavna snemka';

  @override
  String get multipleSpeakersDesc =>
      'Videti je, da so v snemki večje govorca. Prosimo prepričajte se, da ste na tihem mestu in poskusite znova.';

  @override
  String get discardedOnlyRecording => 'That recording was too short or empty to keep.';

  @override
  String get tooShortDesc => 'Zaznano ni dovolj govora. Prosimo govorite več in poskusite znova.';

  @override
  String get invalidRecordingDesc => 'Prosimo prepričajte se, da govorite najmanj 5 sekund in ne več kot 90.';

  @override
  String get areYouThere => 'Ali ste tam?';

  @override
  String get noSpeechDesc => 'Nismo mogli zaznati govora. Prosimo govorite najmanj 10 sekund in ne več kot 3 minute.';

  @override
  String get connectionLost => 'Povezava je prekinjena';

  @override
  String get connectionLostDesc =>
      'Povezava je bila prekinjena. Prosimo preverite internet povezavo in poskusite znova.';

  @override
  String get tryAgain => 'Poskusite znova';

  @override
  String get connectOmiOmiGlass => 'Povežite Omi / OmiGlass';

  @override
  String get continueWithoutDevice => 'Nadaljujte brez naprave';

  @override
  String get permissionsRequired => 'Potrebne so dovoljenke';

  @override
  String get permissionsRequiredDesc =>
      'Ta aplikacija potrebuje dovoljenke Bluetooth in lokacije za pravilno delovanje. Prosimo omogočite jih v nastavitvah.';

  @override
  String get openSettings => 'Odpri nastavitve';

  @override
  String get whatsYourName => 'Kako se imenujete?';

  @override
  String get speakTranscribeSummarize => 'Ti govoriš. Omi dela zapiske.';

  @override
  String get signInWithApple => 'Prijavite se s Apple';

  @override
  String get signInWithGoogle => 'Prijavite se z Google';

  @override
  String get byContinuingAgree => 'Z nadaljanjem se strinjate z našimi ';

  @override
  String get termsOfUse => 'Pogoji uporabe';

  @override
  String get omiYourAiCompanion => 'Omi – Vaš AI spremljevalec';

  @override
  String get captureEveryMoment => 'Omi snema vaše pogovore in za vas napiše\npovzetek in opravila.';

  @override
  String get appleWatchSetup => 'Namestitev Apple Watch';

  @override
  String get permissionRequestedExclaim => 'Nazaj na Apple Watch';

  @override
  String get microphonePermission => 'Dovoli Omi, da te sliši';

  @override
  String get permissionGrantedNow => 'Odpri Omi na Apple Watch in tapni Nadaljuj tukaj.';

  @override
  String get needMicrophonePermission =>
      'Omi potrebuje dostop do mikrofona za snemanje pogovorov. Tapni Nadaljuj, nato pa na iPhonu izberi, ali želiš dovoliti dostop. Če se Omi zapre na uri, ga znova odpri.';

  @override
  String get grantPermissionButton => 'Nadaljuj';

  @override
  String get needHelp => 'Potrebujete pomoč?';

  @override
  String get troubleshootingSteps =>
      'Namesti in odpri Omi na uri. Če želiš snemati, dovoli dostop do mikrofona. Če se aplikacija zapre, jo znova odpri. Nato tapni Nadaljuj na iPhonu.';

  @override
  String get recordingStartedSuccessfully => 'Snemanje je uspešno začeto!';

  @override
  String get permissionNotGrantedYet =>
      'Omi še vedno potrebuje dostop do mikrofona. Preveri nastavitve in nato znova odpri Omi na uri.';

  @override
  String get errorRequestingPermission => 'Dostopa do mikrofona nismo mogli zahtevati. Poskusi znova.';

  @override
  String get errorStartingRecording => 'Povezave z Apple Watch nismo mogli preveriti. Poskusi znova.';

  @override
  String get selectPrimaryLanguage => 'Izberite svoj primarni jezik';

  @override
  String get languageBenefits => 'Omi bo zapisal, kar poveš, in ustvaril povzetke in spomine v tem jeziku.';

  @override
  String get whatsYourPrimaryLanguage => 'Kaj je vaš primarni jezik?';

  @override
  String get selectYourLanguage => 'Izberite svoj jezik';

  @override
  String get actionItemsTitle => 'Naloge';

  @override
  String get actionItemsDescription => 'Tapnite za urejanje • Dolgo tapnite za izbiro • Plzite za dejanja';

  @override
  String get tabToDo => 'Za narediti';

  @override
  String get tabDone => 'Opravljeno';

  @override
  String get tabOld => 'Staro';

  @override
  String get emptyTodoMessage => '🎉 Vse napravljeno!\nNi čakajočih nalog';

  @override
  String get emptyDoneMessage => 'Ni še opravljenih postavk';

  @override
  String get emptyOldMessage => '✅ Ni starih nalog';

  @override
  String get noItems => 'Ni postavk';

  @override
  String get actionItemMarkedIncomplete => 'Naloga je označena kot nedokončana';

  @override
  String get actionItemCompleted => 'Naloga je dokončana';

  @override
  String get deleteActionItemTitle => 'Izbriši nalogo';

  @override
  String get deleteActionItemMessage => 'Izbrišem to nalogo?';

  @override
  String get deleteSelectedItemsTitle => 'Izbriši izbrane postavke';

  @override
  String deleteSelectedItemsMessage(int count, String s) {
    return 'Izbrišem $count izbranih nalog$s?';
  }

  @override
  String actionItemDeletedResult(String description) {
    return 'Naloga \"$description\" je izbrisana';
  }

  @override
  String itemsDeletedResult(int count, String s) {
    return '$count nalog$s izbrisanih';
  }

  @override
  String get failedToDeleteItem => 'Brisanje naloge ni uspelo';

  @override
  String get failedToDeleteItems => 'Brisanje postavk ni uspelo';

  @override
  String get failedToDeleteSomeItems => 'Brisanje nekaterih postavk ni uspelo';

  @override
  String get welcomeActionItemsTitle => 'Pripravljeni na naloge';

  @override
  String get welcomeActionItemsDescription =>
      'Vaša umetna inteligenca bo samodejno izluščila naloge iz pogovorov. Pojavile se bodo tukaj, ko bodo ustvarjene.';

  @override
  String get autoExtractionFeature => 'Samodejno izluščeno iz pogovorov';

  @override
  String get editSwipeFeature => 'Tapnite za urejanje, plzite za končanje ali brisanje';

  @override
  String itemsSelected(int count) {
    return '$count izbrano';
  }

  @override
  String get selectAll => 'Izberite vse';

  @override
  String get deleteSelected => 'Izbriši izbrane';

  @override
  String get searchMemories => 'Poiščite spomine';

  @override
  String get memoryDeleted => 'Spomin je izbrisan';

  @override
  String get memoryHistoryPartial => 'Del zgodovine spominov ni na voljo. Prikazana je doslej prejeta zgodovina.';

  @override
  String get memoryHistory => 'Zgodovina';

  @override
  String get recordingWithYourPhone => 'Snemanje s telefonom';

  @override
  String get wrapUp => 'Zaključi';

  @override
  String get recordingDiscarded => 'Posnetek zavržen';

  @override
  String get undo => 'Razveljavi';

  @override
  String get noMemoriesYet => 'Še niso spomine';

  @override
  String get noAutoMemories => 'Nema samodejno izluščenih spomnov';

  @override
  String get noManualMemories => 'Nema ročno dodanih spomnov';

  @override
  String get noMemoriesInCategories => 'Nema spomnov v teh kategorijah';

  @override
  String get noMemoriesFound => 'Ni najdenih spomnov';

  @override
  String get addFirstMemory => 'Dodajte svoj prvi spomin';

  @override
  String get clearMemoryTitle => 'Počisti Omijevo spominno';

  @override
  String get clearMemoryMessage => 'Vsi vaši spomini bodo izbrisani. Tega ni mogoče razveljaviti.';

  @override
  String get clearMemoryButton => 'Počisti spomin';

  @override
  String get memoryClearedSuccess => 'Omijevo spomin o vas je bila počiščena';

  @override
  String get noMemoriesToDelete => 'Nema spomnov za brisanje';

  @override
  String get createMemoryTooltip => 'Ustvari novi spomin';

  @override
  String get createActionItemTooltip => 'Ustvari novo nalogo';

  @override
  String get memoryManagement => 'Upravljanje spomnov';

  @override
  String get filterMemories => 'Filtriraj spomine';

  @override
  String totalMemoriesCount(int count) {
    return 'Imate $count skupno spomnov';
  }

  @override
  String get publicMemories => 'Javni spomine';

  @override
  String get privateMemories => 'Zasebni spomine';

  @override
  String get makeAllPrivate => 'Naredi vse spomine zasebne';

  @override
  String get makeAllPublic => 'Naredi vse spomine javne';

  @override
  String get deleteAllMemories => 'Izbriši vse spomine';

  @override
  String get allMemoriesPrivateResult => 'Vsi spomine so zdaj zasebni';

  @override
  String get allMemoriesPublicResult => 'Vsi spomine so zdaj javni';

  @override
  String get newMemory => '✨ Novi spomin';

  @override
  String get editMemory => '✏️ Uredi spomin';

  @override
  String get pinAsBaseline => 'Pripni kot osnovo';

  @override
  String get unpinAsBaseline => 'Odpni z osnove';

  @override
  String get baselineMemory => 'Osnovni spomin';

  @override
  String get memoryContentHint => 'Raje imam jutranje sestanke.';

  @override
  String get failedToSaveMemory => 'Shranjevanje ni uspelo. Prosimo preverite vašo povezavo.';

  @override
  String get saveMemory => 'Shrani spomin';

  @override
  String get retry => 'Poskusite znova';

  @override
  String get createActionItem => 'Ustvari nalogo';

  @override
  String get editActionItem => 'Uredi nalogo';

  @override
  String get actionItemDescriptionHint => 'Kaj je treba storiti?';

  @override
  String get actionItemDescriptionEmpty => 'Opis naloge ne sme biti prazen.';

  @override
  String get actionItemUpdated => 'Naloga je posodobljena';

  @override
  String get failedToUpdateActionItem => 'Posodobitev naloge ni uspela';

  @override
  String get actionItemCreated => 'Naloga je ustvarjena';

  @override
  String get failedToCreateActionItem => 'Ustvarjanje naloge ni uspelo';

  @override
  String get dueDate => 'Rok';

  @override
  String get time => 'Čas';

  @override
  String get addDueDate => 'Dodaj rok';

  @override
  String get pressDoneToSave => 'Pritisnite konec za shranjevanje';

  @override
  String get pressDoneToCreate => 'Pritisnite konec za ustvarjanje';

  @override
  String get filterAll => 'Vsi';

  @override
  String get filterSystem => 'O vas';

  @override
  String get filterInteresting => 'Spoznanja';

  @override
  String get filterManual => 'Ročno';

  @override
  String get completed => 'Završeno';

  @override
  String get markComplete => 'Označi kot završeno';

  @override
  String get actionItemDeleted => 'Naloga je izbrisana';

  @override
  String get failedToDeleteActionItem => 'Brisanje naloge ni uspelo';

  @override
  String get deleteActionItemConfirmTitle => 'Izbriši nalogo';

  @override
  String get deleteActionItemConfirmMessage => 'Izbrišem to nalogo?';

  @override
  String get appLanguage => 'Jezik aplikacije';

  @override
  String get appInterfaceSectionTitle => 'Vmesnik aplikacije';

  @override
  String get speechTranscriptionSectionTitle => 'Govor in transkripcija';

  @override
  String get languageSettingsHelperText =>
      'Jezik aplikacije spreminja menije in gumbe. Primarni jezik vpliva na to, kako se prepišejo vaši posnetki.';

  @override
  String get translationNotice => 'Obvestilo o prevodu';

  @override
  String get translationNoticeMessage =>
      'Omi prevaja pogovore v svoj primarni jezik. Posodobite ga kadar koli v Nastavitve → Profili.';

  @override
  String get pleaseCheckInternetConnection => 'Prosimo preverite internet povezavo in poskusite znova';

  @override
  String get pleaseSelectReason => 'Prosimo izberite razlog';

  @override
  String get tellUsMoreWhatWentWrong => 'Povejte nam več o tem, kaj je šlo narobe…';

  @override
  String get selectText => 'Izberite besedilo';

  @override
  String maximumGoalsAllowed(int count) {
    return 'Omogočeno je največ $count ciljev';
  }

  @override
  String get conversationCannotBeMerged => 'Ta pogovor ne moremo spojiti (zaklenjen ali že spajanje)';

  @override
  String get pleaseEnterFolderName => 'Prosimo vnesite ime mape';

  @override
  String get failedToCreateFolder => 'Ustvarjanje mape ni uspelo';

  @override
  String get failedToUpdateFolder => 'Posodobljenje mape ni uspelo';

  @override
  String get folderName => 'Ime mape';

  @override
  String get descriptionOptional => 'Opis (izbirno)';

  @override
  String get failedToDeleteFolder => 'Brisanje mape je spodletelo';

  @override
  String get editFolder => 'Uredi mapo';

  @override
  String get deleteFolder => 'Izbriši mapo';

  @override
  String get transcriptCopiedToClipboard => 'Prepis je kopiran v odložišče';

  @override
  String get summaryCopiedToClipboard => 'Povzetek je kopiran v odložišče';

  @override
  String get conversationUrlCouldNotBeShared => 'URL pogovora ni bilo mogoče deliti.';

  @override
  String get urlCopiedToClipboard => 'URL je kopiran v odložišče';

  @override
  String get exportTranscript => 'Izvozi prepis';

  @override
  String get exportSummary => 'Izvozi povzetek';

  @override
  String get exportButton => 'Izvozi';

  @override
  String get actionItemsCopiedToClipboard => 'Naloge so kopirane v odložišče';

  @override
  String get summarize => 'Povzemi';

  @override
  String get generateSummary => 'Ustvari povzetek';

  @override
  String get conversationNotFoundOrDeleted => 'Pogovor ni bil najden ali je bil izbrisan';

  @override
  String get deleteMemory => 'Izbriši spomin';

  @override
  String get thisActionCannotBeUndone => 'Tega ni mogoče razveljaviti.';

  @override
  String memoriesCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count spominov',
      one: '1 spomin',
      zero: '0 spominov',
    );
    return '$_temp0';
  }

  @override
  String get noMemoriesInCategory => 'V tej kategoriji ni še spominov';

  @override
  String get addYourFirstMemory => 'Dodaj svoj prvi spomin';

  @override
  String get firmwareDisconnectUsb => 'Odklopite USB';

  @override
  String get firmwareUsbWarning => 'Povezava USB med posodobitvami lahko poškoduje vašo napravo.';

  @override
  String get firmwareBatteryRequirement => 'Baterija nad 30%';

  @override
  String get firmwareEnsureBattery => 'Zagotovite, da ima vaša naprava 30% baterije.';

  @override
  String get firmwareStableConnection => 'Stabilna povezava';

  @override
  String get firmwareConnectWifi => 'Povežite se z WiFi ali mobilno mrežo.';

  @override
  String failedToStartUpdate(String error) {
    return 'Pričetek posodobitve je spodletel: $error';
  }

  @override
  String get beforeUpdateMakeSure => 'Pred posodobitvijo se prepričajte:';

  @override
  String get confirmed => 'Potrjeno!';

  @override
  String get release => 'Izpust';

  @override
  String get slideToUpdate => 'Drsni za posodobitev';

  @override
  String copiedToClipboard(String title) {
    return '$title je kopiran v odložišče';
  }

  @override
  String get batteryLevel => 'Raven baterije';

  @override
  String get charging => 'Polnjenje';

  @override
  String get productUpdate => 'Posodobitev proizvoda';

  @override
  String get offline => 'Brez povezave';

  @override
  String get available => 'Dostopno';

  @override
  String get unpairDeviceDialogTitle => 'Nepovežite napravo';

  @override
  String get unpairDeviceDialogMessage =>
      'To bo nepovezalo napravo, da jo je mogoče povezati z drugim telefonom. Pojdite na Nastavitve > Bluetooth in pozabite napravo, da dokončate postopek.';

  @override
  String get unpair => 'Nepoveži';

  @override
  String get unpairAndForgetDevice => 'Nepoveži in pozabi napravo';

  @override
  String get unknownDevice => 'Neznano';

  @override
  String get unknown => 'Neznano';

  @override
  String get productName => 'Ime proizvoda';

  @override
  String get serialNumber => 'Serijska številka';

  @override
  String get connected => 'Povezano';

  @override
  String get privacyPolicyTitle => 'Politika zasebnosti';

  @override
  String get omiSttProvider => 'Omi';

  @override
  String labelCopied(String label) {
    return '$label je kopiran';
  }

  @override
  String get noApiKeysYet => 'Še ni API ključev';

  @override
  String get createKeyToGetStarted => 'Ustvarite ključ, da začnete';

  @override
  String get setWhenConversationsAutoEnd => 'Kako dolgo Omi čaka v tišini, preden konča pogovor';

  @override
  String get importDataFromOtherSources => 'Uvozite podatke iz drugih virov';

  @override
  String get debugAndDiagnostics => 'Odpravljanje napak in diagnostika';

  @override
  String get autoDeletesAfter3Days => 'Samodejno izbris po 3 dneh.';

  @override
  String get helpsDiagnoseIssues => 'Pomaga pri diagnosticiranju težav';

  @override
  String get exportStartedMessage => 'Izvoz je začet. To lahko traja nekaj sekund…';

  @override
  String get exportConversationsToJson => 'Izvozite pogovore v datoteko JSON';

  @override
  String get knowledgeGraphDeletedSuccess => 'Grafikon znanja je uspešno izbrisan';

  @override
  String failedToDeleteGraph(String error) {
    return 'Brisanje grafikona je spodletelo: $error';
  }

  @override
  String get connectAiAssistantsToData => 'Povežite AI asistente s svojimi podatki';

  @override
  String get realTimeTranscript => 'Prepis v realnem času';

  @override
  String get experimental => 'Eksperimentalno';

  @override
  String get transcriptionDiagnostics => 'Diagnostika transkripcije';

  @override
  String get detailedDiagnosticMessages => 'Podrobna diagnostična sporočila';

  @override
  String get followUpQuestions => 'Nadaljujoča vprašanja';

  @override
  String get suggestQuestionsAfterConversations => 'Predlagaj vprašanja po pogovorih';

  @override
  String get goalTracker => 'Sledilnik ciljev';

  @override
  String get trackPersonalGoalsOnHomepage => 'Sledite svojim osebnim ciljem na domači strani';

  @override
  String get actionItemDescriptionCannotBeEmpty => 'Opis naloge ne sme biti prazen';

  @override
  String get saved => 'Shranjeno';

  @override
  String get overdue => 'Zamujeno';

  @override
  String get failedToUpdateDueDate => 'Posodabljanje datuma roka je spodletelo';

  @override
  String get markIncomplete => 'Označi kot nepopolno';

  @override
  String get editDueDate => 'Uredi rok';

  @override
  String get setDueDate => 'Nastavi rok';

  @override
  String get clearDueDate => 'Počisti rok';

  @override
  String get failedToClearDueDate => 'Počiščevanje roka je spodletelo';

  @override
  String get mondayAbbr => 'Pon';

  @override
  String get tuesdayAbbr => 'Tor';

  @override
  String get wednesdayAbbr => 'Sre';

  @override
  String get thursdayAbbr => 'Čet';

  @override
  String get fridayAbbr => 'Pet';

  @override
  String get saturdayAbbr => 'Sob';

  @override
  String get sundayAbbr => 'Ned';

  @override
  String get howDoesItWork => 'Kako deluje?';

  @override
  String get sdCardSyncDescription => 'Sinhronizacija SD kartice bo uvozila vaše spomine s SD kartice v aplikacijo';

  @override
  String get checksForAudioFiles => 'Preveri zvočne datoteke na SD kartici';

  @override
  String get omiSyncsAudioFiles => 'Omi nato sinhronizira zvočne datoteke s strežnikom';

  @override
  String get serverProcessesAudio => 'Strežnik obdela zvočne datoteke in ustvari spomine';

  @override
  String get youreAllSet => 'Vse je pripravljeno!';

  @override
  String get startUsingOmi => 'Začni uporabljati Omi';

  @override
  String get back => 'Nazaj';

  @override
  String get keyboardShortcuts => 'Bližnjice na tipkovnici';

  @override
  String get toggleControlBar => 'Preklopi kontrolno vrstico';

  @override
  String get pressKeys => 'Pritisni tipke…';

  @override
  String get cmdRequired => '⌘ obavezno';

  @override
  String get invalidKey => 'Neveljavna tipka';

  @override
  String get space => 'Presledek';

  @override
  String get search => 'Iskanje';

  @override
  String get searchPlaceholder => 'Iskanje';

  @override
  String get untitledConversation => 'Neimenovan pogovor';

  @override
  String countRemaining(String count) {
    return '$count ostane';
  }

  @override
  String get addGoal => 'Dodaj cilj';

  @override
  String get editGoal => 'Uredi cilj';

  @override
  String get icon => 'Ikona';

  @override
  String get goalTitle => 'Naslov cilja';

  @override
  String get current => 'Trenutno';

  @override
  String get target => 'Cilj';

  @override
  String get saveGoal => 'Shrani';

  @override
  String get goals => 'Cilji';

  @override
  String get tapToAddGoal => 'Dotakni se, da dodaš cilj';

  @override
  String welcomeBack(String name) {
    return 'Dobrodošel nazaj, $name';
  }

  @override
  String get yourConversations => 'Vaši pogovori';

  @override
  String get reviewAndManageConversations => 'Preglejte in upravljajte svoje zajete pogovore';

  @override
  String get useMobileAppToCapture => 'Uporabite mobilno aplikacijo, da zajamete zvok';

  @override
  String get showAll => 'Prikaži vse';

  @override
  String get noTasksForToday => 'Danes ni nalog.\nPoprosi Omi za več nalog ali jih ustvari ročno.';

  @override
  String get dailyScore => 'DNEVNA OCENA';

  @override
  String get searchResults => 'Rezultati iskanja';

  @override
  String get actionItems => 'Naloge';

  @override
  String get tasksToday => 'Danes';

  @override
  String get tasksTomorrow => 'Jutri';

  @override
  String get tasksNoDeadline => 'Brez roka';

  @override
  String get tasksLater => 'Kasneje';

  @override
  String get loadingTasks => 'Naloge se nalagajo…';

  @override
  String get tasks => 'Naloge';

  @override
  String get swipeTasksToIndent => 'Povlecite naloge, da jih preuredite, vlečite med kategorije';

  @override
  String get create => 'Ustvari';

  @override
  String get noTasksYet => 'Še ni nalog';

  @override
  String get tasksFromConversationsWillAppear =>
      'Naloge iz svojih pogovorov se bodo pojavile tukaj.\nKlikni Ustvari, da jo dodaš ročno.';

  @override
  String get monthJan => 'Jan';

  @override
  String get monthFeb => 'Feb';

  @override
  String get monthMar => 'Mar';

  @override
  String get monthApr => 'Apr';

  @override
  String get monthMay => 'Maj';

  @override
  String get monthJun => 'Jun';

  @override
  String get monthJul => 'Jul';

  @override
  String get monthAug => 'Avg';

  @override
  String get monthSep => 'Sep';

  @override
  String get monthOct => 'Okt';

  @override
  String get monthNov => 'Nov';

  @override
  String get monthDec => 'Dec';

  @override
  String get timePM => 'PM';

  @override
  String get timeAM => 'AM';

  @override
  String get actionItemUpdatedSuccessfully => 'Naloga je bila uspešno posodobljena';

  @override
  String get actionItemCreatedSuccessfully => 'Naloga je bila uspešno ustvarjena';

  @override
  String get actionItemDeletedSuccessfully => 'Naloga je bila uspešno izbrisana';

  @override
  String get deleteActionItem => 'Izbriši nalogo';

  @override
  String get deleteActionItemConfirmation => 'Izbrišem to nalogo? Tega ni mogoče razveljaviti.';

  @override
  String get enterActionItemDescription => 'Vnesite opis naloge';

  @override
  String get markAsCompleted => 'Označi kot dokončano';

  @override
  String get setDueDateAndTime => 'Nastavi rok in čas';

  @override
  String get reloadingApps => 'Aplikacije se ponovno nalagajo…';

  @override
  String get loadingApps => 'Aplikacije se nalagajo…';

  @override
  String get browseInstallCreateApps => 'Brskajte, namestite in ustvarite aplikacije';

  @override
  String get all => 'Vse';

  @override
  String get open => 'Odpri';

  @override
  String get install => 'Namesti';

  @override
  String get noAppsAvailable => 'Ni dostopnih aplikacij';

  @override
  String get unableToLoadApps => 'Ni mogoče naložiti aplikacij';

  @override
  String get tryAdjustingSearchTermsOrFilters => 'Poskusite prilagoditi iskalne izraze ali filtre';

  @override
  String get checkBackLaterForNewApps => 'Kasneje se vrnite za nove aplikacije';

  @override
  String get pleaseCheckInternetConnectionAndTryAgain => 'Preverite svojo internetno povezavo in poskusite znova';

  @override
  String get createNewApp => 'Ustvari novo aplikacijo';

  @override
  String get buildSubmitCustomOmiApp => 'Zgradite in pošljite svojo prilagojeno Omi aplikacijo';

  @override
  String get submittingYourApp => 'Vaša aplikacija se pošilja…';

  @override
  String get preparingFormForYou => 'Obrazec se pripravlja za vas…';

  @override
  String get appDetails => 'Podrobnosti aplikacije';

  @override
  String get paymentDetails => 'Podrobnosti plačila';

  @override
  String get previewAndScreenshots => 'Predogled in slike zaslona';

  @override
  String get appCapabilities => 'Zmožnosti aplikacije';

  @override
  String get aiPrompts => 'AI pozivi';

  @override
  String get chatPrompt => 'Poziv za klepet';

  @override
  String get chatPromptPlaceholder =>
      'Vsi ste odličan aplikacija, vaša naloga je odgovarjati na vprašanja uporabnika in jih narediti srečne…';

  @override
  String get conversationPrompt => 'Poziv za pogovor';

  @override
  String get conversationPromptPlaceholder => 'Vsi ste odličan aplikacija, dobili boste prepis in povzetek pogovora…';

  @override
  String get notificationScopes => 'Obsegi obvestil';

  @override
  String get appPrivacyAndTerms => 'Zasebnost in pogoji aplikacije';

  @override
  String get makeMyAppPublic => 'Naredi svojo aplikacijo javno';

  @override
  String get submitAppTermsAgreement =>
      'S predložitvijo te aplikacije se strinjam s pogoji storitve in politiko zasebnosti Omi AI';

  @override
  String get submitApp => 'Pošlji aplikacijo';

  @override
  String get needHelpGettingStarted => 'Potrebuješ pomoč za začetek?';

  @override
  String get clickHereForAppBuildingGuides => 'Klikni tukaj za vodnike za gradnjo aplikacij in dokumentacijo';

  @override
  String get submitAppQuestion => 'Pošlji aplikacijo?';

  @override
  String get submitAppPublicDescription =>
      'Vaša aplikacija bo pregledana in narejena javna. Lahko jo začnete uporabljati takoj, tudi med pregledom!';

  @override
  String get submitAppPrivateDescription =>
      'Vaša aplikacija bo pregledana in vam bo dostopna zasebno. Lahko jo začnete uporabljati takoj, tudi med pregledom!';

  @override
  String get startEarning => 'Začni zaslužavati! 💰';

  @override
  String get connectStripeOrPayPal => 'Povežite Stripe ali PayPal, da sprejmete plačila za svojo aplikacijo.';

  @override
  String get connectNow => 'Povežite se zdaj';

  @override
  String get installsCount => 'Namestitve';

  @override
  String get uninstallApp => 'Odnamesti aplikacijo';

  @override
  String get subscribe => 'Naroči se';

  @override
  String get dataAccessNotice => 'Obvestilo o dostopu do podatkov';

  @override
  String get dataAccessWarning =>
      'Ta aplikacija bo dostopala do vaših podatkov. Omi AI ni odgovoren za to, kako so vaši podatki uporabljeni, spremenjeni ali izbrisani s stran te aplikacije';

  @override
  String get installApp => 'Namesti aplikacijo';

  @override
  String get betaTesterNotice => 'Ste beta tester te aplikacije. Še ni javna. Javna bo, ko bo odobrena.';

  @override
  String get appUnderReviewOwner => 'Vaša aplikacija je v pregledu in vidna samo vam. Javna bo, ko bo odobrena.';

  @override
  String get appRejectedNotice =>
      'Vaša aplikacija je bila zavrnjena. Prosimo, posodobite podrobnosti aplikacije in ponovno predložite v pregled.';

  @override
  String get setupSteps => 'Koraki nastavitve';

  @override
  String get setupInstructions => 'Navodila za nastavitev';

  @override
  String get integrationInstructions => 'Navodila za integracijo';

  @override
  String get preview => 'Predogled';

  @override
  String get aboutTheApp => 'O aplikaciji';

  @override
  String get chatPersonality => 'Osebnost klepeta';

  @override
  String get ratingsAndReviews => 'Ocene in ocene';

  @override
  String get noRatings => 'brez ocen';

  @override
  String ratingsCount(String count) {
    return '$count+ ocen';
  }

  @override
  String get errorActivatingApp => 'Napaka pri aktiviranju aplikacije';

  @override
  String get integrationSetupRequired =>
      'Če je to integracijska aplikacija, se prepričajte, da je nastavitev dokončana.';

  @override
  String get installed => 'Nameščeno';

  @override
  String get appIdLabel => 'ID aplikacije';

  @override
  String get appNameLabel => 'Ime aplikacije';

  @override
  String get appNamePlaceholder => 'Moja odlična aplikacija';

  @override
  String get pleaseEnterAppName => 'Prosimo, vnesite ime aplikacije';

  @override
  String get categoryLabel => 'Kategorija';

  @override
  String get selectCategory => 'Izberite kategorijo';

  @override
  String get descriptionLabel => 'Opis';

  @override
  String get appDescriptionPlaceholder =>
      'Moja odlična aplikacija je odličen aplikacija, ki počne čudovite stvari. To je najboljša aplikacija vseh časov!';

  @override
  String get pleaseProvideValidDescription => 'Prosimo, navedite veljaven opis';

  @override
  String get appPricingLabel => 'Cena aplikacije';

  @override
  String get noneSelected => 'Nič ni izbrano';

  @override
  String get appIdCopiedToClipboard => 'ID aplikacije je kopiran v odložišče';

  @override
  String get appCategoryModalTitle => 'Kategorija aplikacije';

  @override
  String get pricingFree => 'Brezplačno';

  @override
  String get pricingPaid => 'Plačano';

  @override
  String get loadingCapabilities => 'Zmožnosti se nalagajo…';

  @override
  String get filterInstalled => 'Nameščeno';

  @override
  String get filterMyApps => 'Moje aplikacije';

  @override
  String get clearSelection => 'Počisti izbor';

  @override
  String get filterCategory => 'Kategorija';

  @override
  String get rating4PlusStars => '4+ zvezde';

  @override
  String get rating3PlusStars => '3+ zvezde';

  @override
  String get rating2PlusStars => '2+ zvezde';

  @override
  String get rating1PlusStars => '1+ zvezdica';

  @override
  String get filterRating => 'Ocena';

  @override
  String get filterCapabilities => 'Zmožnosti';

  @override
  String get noNotificationScopesAvailable => 'Ni dostopnih obsegov obvestil';

  @override
  String get popularApps => 'Priljubljene aplikacije';

  @override
  String get pleaseProvidePrompt => 'Prosimo, navedite poziv';

  @override
  String chatWithAppName(String appName) {
    return 'Pogovori se s $appName';
  }

  @override
  String get defaultAiAssistant => 'Privzeti AI pomočnik';

  @override
  String get readyToChat => '✨ Pripravljen za klepet!';

  @override
  String get connectionNeeded => '🌐 Potrebna je povezava';

  @override
  String get checkInternetConnection => 'Prosimo, preverite svojo internetno povezavo';

  @override
  String get wasThisHelpful => 'Je bilo to koristno?';

  @override
  String get thankYouForFeedback => 'Hvala za vašo povratno informacijo!';

  @override
  String get maxFilesUploadError => 'Naenkrat lahko naložite samo 4 datoteke';

  @override
  String get attachedFiles => '📎 Priložene datoteke';

  @override
  String get takePhoto => 'Fotkaj';

  @override
  String get captureWithCamera => 'Zajemi s kamero';

  @override
  String get selectImages => 'Izberite slike';

  @override
  String get chooseFromGallery => 'Izberite iz galerije';

  @override
  String get selectFile => 'Izberite datoteko';

  @override
  String get chooseAnyFileType => 'Izberite kateri koli tip datoteke';

  @override
  String get cannotReportOwnMessages => 'Svoje sporočila ne morete prijaviti';

  @override
  String get messageReportedSuccessfully => '✅ Sporočilo je bilo uspešno prijavljeno';

  @override
  String get confirmReportMessage => 'Prijavim to sporočilo?';

  @override
  String get selectChatAssistant => 'Izberite pomočnika za klepet';

  @override
  String get enableMoreApps => 'Omogoči več aplikacij';

  @override
  String get chatCleared => 'Klepet je počišten';

  @override
  String get clearChatTitle => 'Počisti klepet?';

  @override
  String get confirmClearChat => 'Počistim ta klepet? Tega ni mogoče razveljaviti.';

  @override
  String get copy => 'Kopiraj';

  @override
  String get share => 'Deli';

  @override
  String get report => 'Prijavi';

  @override
  String get microphonePermissionRequired => 'Dovoljenj za mikrofon je potrebno za klice';

  @override
  String get microphonePermissionDenied =>
      'Dovoljenj za mikrofon je zavrnjeno. Prosimo, dajte dovoljenje v Sistemskih nastavitvah > Zasebnost in varnost > Mikrofon.';

  @override
  String failedToCheckMicrophonePermission(String error) {
    return 'Preverjanje dovoljenj za mikrofon je spodletelo: $error';
  }

  @override
  String get failedToTranscribeAudio => 'Transkripcija zvoka je spodletela';

  @override
  String get transcribing => 'Prepisovanje…';

  @override
  String get discardedConversation => 'Zavrnjen pogovor';

  @override
  String get at => 'ob';

  @override
  String get from => 'od';

  @override
  String get copied => 'Kopirano';

  @override
  String get copyLink => 'Kopiraj povezavo';

  @override
  String get hideTranscript => 'Skrij prepis';

  @override
  String get viewTranscript => 'Oglejte si prepis';

  @override
  String get conversationDetails => 'Podrobnosti pogovora';

  @override
  String get transcript => 'Prepis';

  @override
  String segmentsCount(int count) {
    return '$count segmentov';
  }

  @override
  String get noTranscriptAvailable => 'Prepis ni na voljo';

  @override
  String get noTranscriptMessage => 'Ta pogovor nima prepisa.';

  @override
  String get conversationUrlCouldNotBeGenerated => 'URL pogovora ni bilo mogoče ustvariti.';

  @override
  String get failedToGenerateConversationLink => 'Ustvarjanje povezave pogovora je spodletelo';

  @override
  String get failedToGenerateShareLink => 'Ustvarjanje povezave za deljenje je spodletelo';

  @override
  String get reloadingConversations => 'Pogovori se ponovno nalagajo…';

  @override
  String get user => 'Uporabnik';

  @override
  String get starred => 'Označeni z zvezdico';

  @override
  String get date => 'Datum';

  @override
  String get noResultsFound => 'Ni rezultatov';

  @override
  String get tryAdjustingSearchTerms => 'Poskusite prilagoditi iskalne izraze';

  @override
  String get starConversationsToFindQuickly => 'Označite pogovore z zvezdico, da jih hitro najdete tukaj';

  @override
  String noConversationsOnDate(String date) {
    return 'Nič pogovorov na $date';
  }

  @override
  String get trySelectingDifferentDate => 'Poskusite izbrati drugačen datum';

  @override
  String get conversations => 'Pogovori';

  @override
  String get chat => 'Klepet';

  @override
  String get actions => 'Dejanja';

  @override
  String get syncAvailable => 'Sinhronizacija je dostopna';

  @override
  String get referAFriend => 'Priporočite prijatelja';

  @override
  String get help => 'Pomoč';

  @override
  String get pro => 'Pro';

  @override
  String get upgradeToPro => 'Nadgradi na Omi Pro';

  @override
  String get getOmiDevice => 'Pridobi napravo Omi';

  @override
  String get loadingMemories => 'Spomin se nalagajo…';

  @override
  String get allMemories => 'Vsi spomini';

  @override
  String get aboutYou => 'O tebi';

  @override
  String get manual => 'Ročno';

  @override
  String get loadingYourMemories => 'Vaši spomini se nalagajo…';

  @override
  String get createYourFirstMemory => 'Ustvari svoj prvi spomin, da začneš';

  @override
  String get tryAdjustingFilter => 'Poskusite prilagoditi iskanje ali filter';

  @override
  String get whatWouldYouLikeToRemember => 'Kaj bi se rad spomnил?';

  @override
  String get category => 'Kategorija';

  @override
  String get public => 'Javno';

  @override
  String get transcriptEditLimitReached => 'Ta prepis je dosegel omejitev urejanj. Vaša sprememba ni bila shranjena.';

  @override
  String get failedToSaveCheckConnection => 'Shranjevanje je spodletelo. Prosimo, preverite svojo povezavo.';

  @override
  String get createMemory => 'Ustvari spomin';

  @override
  String get deleteMemoryConfirmation => 'Izbrišem ta spomin? Tega ni mogoče razveljaviti.';

  @override
  String get makePrivate => 'Naredi zasebno';

  @override
  String get total => 'Skupno';

  @override
  String get makeAllMemoriesPrivate => 'Naredi vse spomine zasebne';

  @override
  String get makeAllMemoriesPublic => 'Naredi vse spomine javne';

  @override
  String get permanentlyRemoveAllMemories => 'Trajno odstrani vse spomine iz Omi';

  @override
  String get allMemoriesAreNowPrivate => 'Vsi spomini so zdaj zasebni';

  @override
  String get allMemoriesAreNowPublic => 'Vsi spomini so zdaj javni';

  @override
  String get clearOmisMemory => 'Počisti Omijin spomin';

  @override
  String clearMemoryConfirmation(int count) {
    return 'Vsi spomini ($count) bodo izbrisani. Tega ni mogoče razveljaviti.';
  }

  @override
  String get omisMemoryCleared => 'Omijin spomin o tebi je bil počišten';

  @override
  String get welcomeToOmi => 'Dobrodošli v Omi';

  @override
  String get continueWithApple => 'Nadaljuj s pomočjo Apple';

  @override
  String get continueWithGoogle => 'Nadaljuj s Google';

  @override
  String get byContinuingYouAgree => 'Z nadaljevanjem se strinjate z našimi ';

  @override
  String get termsOfService => 'Pogoji storitve';

  @override
  String get and => ' in ';

  @override
  String get dataAndPrivacy => 'Podatki in zasebnost';

  @override
  String get secureAuthViaAppleId => 'Varno avtentifikacijo prek Apple ID';

  @override
  String get secureAuthViaGoogleAccount => 'Varno avtentifikacijo prek Google računa';

  @override
  String get whatWeCollect => 'Kaj zbiramo';

  @override
  String get dataCollectionMessage =>
      'Z nadaljevanjem bodo vaši pogovori, posnetki in osebni podatki varno shranjeni na naših strežnikih, da bi vam omogočili rezultate na osnovi umetne inteligence in vse funkcije aplikacije.';

  @override
  String get dataProtection => 'Zaščita podatkov';

  @override
  String get yourDataIsProtected => 'Vaši podatki so zaščiteni in vodeni s strani našega ';

  @override
  String get pleaseSelectYourPrimaryLanguage => 'Prosimo, izberite svoj primarni jezik';

  @override
  String get chooseYourLanguage => 'Izberite svoj jezik';

  @override
  String get searchLanguages => 'Iskanje jezikov';

  @override
  String get selectALanguage => 'Izberite jezik';

  @override
  String get tryDifferentSearchTerm => 'Poskusite z drugim iskalnim izrazom';

  @override
  String get pleaseEnterYourName => 'Prosimo, vnesite svoje ime';

  @override
  String get nameMustBeAtLeast2Characters => 'Ime mora imeti najmanj 2 znaka';

  @override
  String get tellUsHowYouWouldLikeToBeAddressed =>
      'Povejte nam, kako vas želite nagovarjati. To pomaga pri personalizaciji vaše izkušnje z Omi.';

  @override
  String charactersCount(int count) {
    return '$count znakov';
  }

  @override
  String get microphoneAccess => 'Dostop do mikrofona';

  @override
  String get recordAudioConversations => 'Snemanje audio pogovorov';

  @override
  String get screenRecording => 'Snemanje zaslona';

  @override
  String get captureSystemAudioFromMeetings => 'Zajemanje sistemskega zvoka s srečanj';

  @override
  String get screenRecordingDescription =>
      'Omi potrebuje dovoljenježe za snemanje zaslona, da bi zajel sistemski zvok iz vaših srečanj v brskalnikih.';

  @override
  String get accessibility => 'Dostopnost';

  @override
  String get detectBrowserBasedMeetings => 'Zaznavanje srečanj v brskalniku';

  @override
  String get accessibilityDescription =>
      'Omi potrebuje dovoljenje za dostopnost za zaznavanje, ko se pridružite srečanjem Zoom, Meet ali Teams v vašem brskalniku.';

  @override
  String get pleaseWait => 'Prosimo, počakajte…';

  @override
  String get joinTheCommunity => 'Pridružite se skupnosti!';

  @override
  String get loadingProfile => 'Nalaganje profila…';

  @override
  String get profileSettings => 'Nastavitve profila';

  @override
  String get noEmailSet => 'Ni nastavljene e-pošte';

  @override
  String get userIdCopiedToClipboard => 'ID uporabnika kopiran v odložišče';

  @override
  String get yourInformation => 'Vaši podatki';

  @override
  String get setYourName => 'Nastavite svoje ime';

  @override
  String get changeYourName => 'Spremenite svoje ime';

  @override
  String get voiceAndPeople => 'Glas in ljudje';

  @override
  String get teachOmiYourVoice => 'Naučite Omi vašega glasu';

  @override
  String get tellOmiWhoSaidIt => 'Povejte Omi, kdo je to rekel 🗣️';

  @override
  String get payment => 'Plačilo';

  @override
  String get addOrChangeYourPaymentMethod => 'Dodajte ali spremenite svoj način plačila';

  @override
  String get preferences => 'Preference';

  @override
  String get helpImproveOmiBySharing => 'Pomagajte izboljšati Omi z deljenjem anonimizirane analitike';

  @override
  String get deleteAccount => 'Izbris računa';

  @override
  String get deleteYourAccountAndAllData => 'Izbrišite svoj račun in vse podatke';

  @override
  String get clearLogs => 'Briši dnevnike';

  @override
  String get debugLogsCleared => 'Dnevniki za odpravljanje napak so izbrisani';

  @override
  String get exportConversations => 'Izvoz pogovorov';

  @override
  String get exportAllConversationsToJson => 'Izvozite vse svoje pogovore v JSON datoteko.';

  @override
  String get conversationsExportStarted => 'Izvoz pogovorov je začet. To lahko traja nekaj sekund, prosimo počakajte.';

  @override
  String get mcpDescription =>
      'Če želite Omi povezati z drugimi aplikacijami za branje, iskanje in upravljanje vaših spomin in pogovorov. Ustvarite ključ, da bi se začeli.';

  @override
  String get apiKeys => 'Ključi API';

  @override
  String errorLabel(String error) {
    return 'Napaka: $error';
  }

  @override
  String get noApiKeysFound => 'Nobenih ključev API ni zajetih. Ustvarite enega, da bi se začeli.';

  @override
  String get advancedSettings => 'Napredne nastavitve';

  @override
  String get triggersWhenNewConversationCreated => 'Se sproži, ko je ustvarjen nov pogovor.';

  @override
  String get triggersWhenNewTranscriptReceived => 'Se sproži, ko je prejeta nova prepis.';

  @override
  String get realtimeAudioBytes => 'Realčasni audio bajti';

  @override
  String get triggersWhenAudioBytesReceived => 'Se sproži, ko so prejeti audio bajti.';

  @override
  String get everyXSeconds => 'Vsako x sekund';

  @override
  String get triggersWhenDaySummaryGenerated => 'Se sproži, ko je generiran povzetek dneva.';

  @override
  String get tryLatestExperimentalFeatures => 'Poskusite najnovejše eksperimentalne funkcije Omi tima.';

  @override
  String get transcriptionServiceDiagnosticStatus => 'Diagnostični status storitve prepisa';

  @override
  String get enableDetailedDiagnosticMessages => 'Omogočite podrobna diagnostična sporočila iz storitve prepisa';

  @override
  String get autoCreateAndTagNewSpeakers => 'Samodejna ustvaritev in označevanje novih govorcev';

  @override
  String get automaticallyCreateNewPerson => 'Samodejno ustvarite novo osebo, ko je ime zaznano v prepisu.';

  @override
  String get pilotFeatures => 'Pilot funkcije';

  @override
  String get pilotFeaturesDescription => 'Te funkcije so poskusi in nobena podpora ni zagotovljena.';

  @override
  String get suggestFollowUpQuestion => 'Predlagaj vprašanje za nadaljevanje';

  @override
  String get saveSettings => 'Shrani nastavitve';

  @override
  String get syncingDeveloperSettings => 'Usklajujem nastavitve razvijalca…';

  @override
  String get summary => 'Povzetek';

  @override
  String get auto => 'Samodejno';

  @override
  String get noSummaryForApp =>
      'Za to aplikacijo ni dostopnega povzetka. Poskusite z drugo aplikacijo za boljše rezultate.';

  @override
  String get tryAnotherApp => 'Poskusite drugo aplikacijo';

  @override
  String generatedBy(String appName) {
    return 'Generirano s strani $appName';
  }

  @override
  String get overview => 'Pregled';

  @override
  String get otherAppResults => 'Rezultati drugih aplikacij';

  @override
  String get unknownApp => 'Neznana aplikacija';

  @override
  String get noSummaryAvailable => 'Povzetek ni dostopen';

  @override
  String get conversationNoSummaryYet => 'Ta pogovor še nima povzetka.';

  @override
  String get chooseSummarizationApp => 'Izberite aplikacijo za povzetke';

  @override
  String setAsDefaultSummarizationApp(String appName) {
    return '$appName je nastavljena kot privzeta aplikacija za povzetke';
  }

  @override
  String get letOmiChooseAutomatically => 'Pusti Omi, da samodejno izbere najboljšo aplikacijo';

  @override
  String get deleteConversationConfirmation => 'Izbrišem ta pogovor? Tega ni mogoče razveljaviti.';

  @override
  String get conversationDeleted => 'Pogovor je izbrisan';

  @override
  String get generatingLink => 'Generiranje povezave…';

  @override
  String get editConversation => 'Uredite pogovor';

  @override
  String get conversationLinkCopiedToClipboard => 'Povezava pogovora je kopirana v odložišče';

  @override
  String get conversationTranscriptCopiedToClipboard => 'Prepis pogovora je kopiran v odložišče';

  @override
  String get editConversationDialogTitle => 'Uredi pogovor';

  @override
  String get changeTheConversationTitle => 'Spremenite naslov pogovora';

  @override
  String get conversationTitle => 'Naslov pogovora';

  @override
  String get enterConversationTitle => 'Vnesite naslov pogovora…';

  @override
  String get conversationTitleUpdatedSuccessfully => 'Naslov pogovora je uspešno posodobljen';

  @override
  String get failedToUpdateConversationTitle => 'Neuspešna posodobitev naslova pogovora';

  @override
  String get errorUpdatingConversationTitle => 'Napaka pri posodabljanju naslova pogovora';

  @override
  String get settingUp => 'Nastavljam…';

  @override
  String get startYourFirstRecording => 'Začni svoj prvi posnetek';

  @override
  String get preparingSystemAudioCapture => 'Priprava zajemanja sistemskega zvoka';

  @override
  String get reconnecting => 'Ponovno povezovanje…';

  @override
  String get recordingActive => 'Snemanje je aktivno';

  @override
  String get startRecording => 'Začni snemanje';

  @override
  String resumingInCountdown(String countdown) {
    return 'Nadaljujem v ${countdown}s…';
  }

  @override
  String get tapPlayToResume => 'Tapnite predvajanje za nadaljevanje';

  @override
  String get listeningForAudio => 'Poslušanje zvoka…';

  @override
  String get preparingAudioCapture => 'Priprava zajemanja zvoka';

  @override
  String get clickToBeginRecording => 'Kliknite za začetek snemanja';

  @override
  String get translated => 'prevod';

  @override
  String get liveTranscript => 'Živi prepis';

  @override
  String segmentsSingular(String count) {
    return '$count segment';
  }

  @override
  String segmentsPlural(String count) {
    return '$count segmenti';
  }

  @override
  String get paused => 'Ustavljeno';

  @override
  String get initializing => 'Inicializacija…';

  @override
  String get recording => 'Snemanje';

  @override
  String microphoneChangedResumingIn(String countdown) {
    return 'Mikrofon se je spremenil. Nadaljujem v ${countdown}s';
  }

  @override
  String get clickPlayToResumeOrStop => 'Kliknite predvajanje za nadaljevanje ali stop za konec';

  @override
  String get settingUpSystemAudioCapture => 'Nastavljanje zajemanja sistemskega zvoka';

  @override
  String get clickToBeginRecordingSystemAudio => 'Kliknite za začetek snemanja sistemskega zvoka';

  @override
  String get you => 'Ti';

  @override
  String speakerWithId(String speakerId) {
    return 'Govorec $speakerId';
  }

  @override
  String get translatedByOmi => 'prevod s strani Omi';

  @override
  String get backToConversations => 'Nazaj na pogovore';

  @override
  String get systemAudio => 'Sistem';

  @override
  String get mic => 'Mikrofon';

  @override
  String audioInputSetTo(String deviceName) {
    return 'Audio vhod je nastavljen na $deviceName';
  }

  @override
  String errorSwitchingAudioDevice(String error) {
    return 'Napaka pri preklopu audio naprave: $error';
  }

  @override
  String get selectAudioInput => 'Izberite audio vhod';

  @override
  String get loadingDevices => 'Nalaganje naprav…';

  @override
  String get settingsHeader => 'NASTAVITVE';

  @override
  String get plansAndBilling => 'Načrti in obračun';

  @override
  String get calendarIntegration => 'Integracija koledarja';

  @override
  String get dailySummary => 'Dnevni povzetek';

  @override
  String get developer => 'Razvijalec';

  @override
  String get about => 'O nas';

  @override
  String get selectTime => 'Izberite čas';

  @override
  String get accountGroup => 'Račun';

  @override
  String get signOutQuestion => 'Odjava?';

  @override
  String get signOutConfirmation =>
      'Za ogled pogovorov se boste morali znova prijaviti. Seznanjena naprava in nastavitve aplikacije ostanejo v tem telefonu.';

  @override
  String get customVocabularyHeader => 'VLASTNI BESEDNJAK';

  @override
  String get addWordsDescription => 'Dodajte besede, ki bi jih Omi moral prepoznati med prepisom.';

  @override
  String get enterWordsHint => 'Vnesite besede (ločene z vejicami)';

  @override
  String get dailySummaryHeader => 'DNEVNI POVZETEK';

  @override
  String get dailySummaryTitle => 'Dnevni povzetek';

  @override
  String get dailySummaryDescription =>
      'Pridobite osebni povzetek pogovorov vašega dneva, dostavljenega kot obvestilo.';

  @override
  String get deliveryTime => 'Čas dostave';

  @override
  String get subscription => 'Naročnina';

  @override
  String get viewPlansAndUsage => 'Oglejte si načrte in uporabo';

  @override
  String get viewPlansDescription => 'Upravljajte s svojo naročnino in si oglejte statistiko uporabe';

  @override
  String get addOrChangePaymentMethod => 'Dodajte ali spremenite svoj način plačila';

  @override
  String get displayOptions => 'Možnosti prikaza';

  @override
  String get showMeetingsInMenuBar => 'Prikaži srečanja v menijski vrstici';

  @override
  String get displayUpcomingMeetingsDescription => 'Prikaži prihajajočegai srečanja v menijski vrstici';

  @override
  String get showEventsWithoutParticipants => 'Prikaži dogodke brez udeležencev';

  @override
  String get includePersonalEventsDescription => 'Vključi osebne dogodke brez udeležencev';

  @override
  String get upcomingMeetings => 'Prihajajočega srečanja';

  @override
  String get checkingNext7Days => 'Preverjam naslednjih 7 dni';

  @override
  String get shortcuts => 'Bljižnice';

  @override
  String get shortcutChangeInstruction => 'Kliknite na bljižnico, da jo spremenite. Pritisnite Escape za preklic.';

  @override
  String get importDataDescription => 'Uvozite podatke iz drugih virov';

  @override
  String get exportConversationsDescription => 'Izvozite pogovore v JSON';

  @override
  String get exportingConversations => 'Izvažam pogovore…';

  @override
  String get deleteKnowledgeGraphQuestion => 'Izbriši graf znanja?';

  @override
  String get connectOmiWithAI => 'Povežite Omi s pomočniki umetne inteligence';

  @override
  String get noAPIKeys => 'Nobenih ključev API. Ustvarite enega, da bi se začeli.';

  @override
  String get autoCreateWhenDetected => 'Samodejna ustvaritev pri zaznavi imena';

  @override
  String get trackPersonalGoals => 'Sledite osebnim ciljem na domači strani';

  @override
  String get endpointURL => 'Končna točka URL';

  @override
  String get links => 'Povezave';

  @override
  String get discordMemberCount => '8000+ članov na Discordu';

  @override
  String get userInformation => 'Informacije o uporabniku';

  @override
  String get capabilities => 'Zmogljivosti';

  @override
  String get previewScreenshots => 'Predogled zaslonskih posnetkov';

  @override
  String get holdOnPreparingForm => 'Počakajte, pripravljamo obrazec za vas';

  @override
  String get bySubmittingYouAgreeToOmi => 'Z oddajo se strinjate z Omi ';

  @override
  String get termsAndPrivacyPolicy => 'Pogoji in politika zasebnosti';

  @override
  String get helpsDiagnoseIssuesAutoDeletes => 'Pomaga pri diagnostiki težav. Samodejno se briše čez 3 dni.';

  @override
  String get manageYourApp => 'Upravljajte svojo aplikacijo';

  @override
  String get updatingYourApp => 'Posodabljam vašo aplikacijo';

  @override
  String get fetchingYourAppDetails => 'Pridobivam podatke vaše aplikacije';

  @override
  String get updateAppQuestion => 'Posodobi aplikacijo?';

  @override
  String get updateAppConfirmation => 'Spremembe bodo objavljene, ko jih pregleda naša ekipa.';

  @override
  String get updateApp => 'Posodobi aplikacijo';

  @override
  String get createAndSubmitNewApp => 'Ustvarite in oddajte novo aplikacijo';

  @override
  String appsCount(String count) {
    return 'Aplikacije ($count)';
  }

  @override
  String privateAppsCount(String count) {
    return 'Zasebne aplikacije ($count)';
  }

  @override
  String publicAppsCount(String count) {
    return 'Javne aplikacije ($count)';
  }

  @override
  String get no => 'Ne';

  @override
  String get subscriptionCancelledSuccessfully =>
      'Naročnina je uspešno preklicana. Ostane aktivna do konca trenutnega obračunskega obdobja.';

  @override
  String get failedToCancelSubscription => 'Neuspešno preklicanje naročnine. Prosimo, poskusite znova.';

  @override
  String get invalidPaymentUrl => 'Neveljavna URL plačila';

  @override
  String get permissionsAndTriggers => 'Dovoljenja in sprožilci';

  @override
  String get chatFeatures => 'Funkcije klepeta';

  @override
  String get uninstall => 'Odvzemi';

  @override
  String get installs => 'NAMESTITVE';

  @override
  String get priceLabel => 'CENA';

  @override
  String get updatedLabel => 'POSODOBLJENO';

  @override
  String get createdLabel => 'USTVARJENO';

  @override
  String get featuredLabel => 'ZNAČILNO';

  @override
  String get cancelSubscriptionQuestion => 'Preklici naročnino?';

  @override
  String get cancelSubscriptionConfirmation =>
      'Nadaljeval boste imeti dostop do konca trenutnega obračunskega obdobja.';

  @override
  String get cancelSubscriptionButton => 'Preklici naročnino';

  @override
  String get cancelling => 'Prekličem…';

  @override
  String get betaTesterMessage => 'Ste beta tester te aplikacije. Še ni javna. Javna bo, ko bo potrjena.';

  @override
  String get appUnderReviewMessage => 'Vaša aplikacija je v pregledu in vidna samo vam. Javna bo, ko bo potrjena.';

  @override
  String get appRejectedMessage =>
      'Vaša aplikacija je bila zavrnjene. Prosimo, posodobite podrobnosti aplikacije in ponovno oddajte v pregled.';

  @override
  String get invalidIntegrationUrl => 'Neveljavna URL integracije';

  @override
  String get tapToComplete => 'Tapnite za dokončanje';

  @override
  String get invalidSetupInstructionsUrl => 'Neveljavna URL navodil za nastavljanje';

  @override
  String get pushToTalk => 'Potisni za govor';

  @override
  String get summaryPrompt => 'Povzetek';

  @override
  String get pleaseSelectARating => 'Prosimo, izberite oceno';

  @override
  String get reviewAddedSuccessfully => 'Pregledni je uspešno dodan 🚀';

  @override
  String get reviewUpdatedSuccessfully => 'Pregledni je uspešno posodobljen 🚀';

  @override
  String get failedToSubmitReview => 'Neuspešna oddaja preogledu. Prosimo, poskusite znova.';

  @override
  String get addYourReview => 'Dodajte svoj pregled';

  @override
  String get editYourReview => 'Uredi svoj pregled';

  @override
  String get writeAReviewOptional => 'Napišite pregled (izbirno)';

  @override
  String get submitReview => 'Oddaj pregled';

  @override
  String get updateReview => 'Posodobi pregled';

  @override
  String get yourReview => 'Vaš pregled';

  @override
  String get anonymousUser => 'Anonimni uporabnik';

  @override
  String get issueActivatingApp => 'Prišlo je do težave pri aktiviranju te aplikacije. Prosimo, poskusite znova.';

  @override
  String get dataAccessNoticeDescription =>
      'Ta aplikacija bo dostopala do vaših podatkov. Omi AI ni odgovorna za to, kako vaši podatki se uporabljajo, spreminjajo ali brišejo s te aplikacije';

  @override
  String get copyUrl => 'Kopiraj URL';

  @override
  String get txtFormat => 'TXT';

  @override
  String get pdfFormat => 'PDF';

  @override
  String get weekdayMon => 'Pon';

  @override
  String get weekdayTue => 'Tor';

  @override
  String get weekdayWed => 'Sre';

  @override
  String get weekdayThu => 'Čet';

  @override
  String get weekdayFri => 'Pet';

  @override
  String get weekdaySat => 'Sob';

  @override
  String get weekdaySun => 'Ned';

  @override
  String serviceIntegrationComingSoon(String serviceName) {
    return 'Integracija $serviceName je v pripravljivanju';
  }

  @override
  String alreadyExportedTo(String platform) {
    return 'Že izvozeno na $platform';
  }

  @override
  String get anotherPlatform => 'drugo platformo';

  @override
  String pleaseAuthenticateWithService(String serviceName) {
    return 'Prosimo, se prijavite s $serviceName v Nastavitve > Integracije nalog';
  }

  @override
  String addingToService(String serviceName) {
    return 'Dodajam v $serviceName…';
  }

  @override
  String addedToService(String serviceName) {
    return 'Dodano v $serviceName';
  }

  @override
  String failedToAddToService(String serviceName) {
    return 'Neuspešna dodaja v $serviceName';
  }

  @override
  String get permissionDeniedForAppleReminders => 'Dovoljenje zavrnjeno za Apple Reminders';

  @override
  String failedToCreateApiKey(String error) {
    return 'Neuspešna ustvaritev ključa API ponudnika: $error';
  }

  @override
  String get createAKey => 'Ustvari ključ';

  @override
  String get apiKeyRevokedSuccessfully => 'Ključ API je bil uspešno preklican';

  @override
  String failedToRevokeApiKey(String error) {
    return 'Neuspešen preklic ključa API: $error';
  }

  @override
  String get omiApiKeys => 'Omi ključi API';

  @override
  String get apiKeysDescription =>
      'Ključi API se uporabljajo za avtentifikacijo, ko vaša aplikacija komunicira s strežnikom Omi. Omogočajo vaši aplikaciji, da varno ustvari spomine in dostopa do drugih storitev Omi.';

  @override
  String get aboutOmiApiKeys => 'O Omi ključih API';

  @override
  String get yourNewKey => 'Vaš novi ključ:';

  @override
  String get copyToClipboard => 'Kopiraj v odložišče';

  @override
  String get pleaseCopyKeyNow => 'Prosimo, ga kopirajte zdaj in ga napišite nekje varno. ';

  @override
  String get willNotSeeAgain => 'Ne boste ga mogli videti znova.';

  @override
  String get revokeKey => 'Preklici ključ';

  @override
  String get revokeApiKeyQuestion => 'Preklici ključ API?';

  @override
  String get revokeApiKeyWarning =>
      'Aplikacije, ki uporabljajo ta ključ, izgubijo dostop do API-ja. Tega ni mogoče razveljaviti.';

  @override
  String get revoke => 'Preklici';

  @override
  String get whatWouldYouLikeToCreate => 'Kaj bi radi ustvarili?';

  @override
  String get createAnApp => 'Ustvari aplikacijo';

  @override
  String get itemApp => 'Aplikacija';

  @override
  String keepItemPublic(String item) {
    return 'Ohrani $item javno';
  }

  @override
  String makeItemPublicQuestion(String item) {
    return 'Spremi $item javno?';
  }

  @override
  String makeItemPrivateQuestion(String item) {
    return 'Spremi $item zasebno?';
  }

  @override
  String makeItemPublicExplanation(String item) {
    return 'Če spremenite $item javno, ga lahko uporabljajo vsi';
  }

  @override
  String makeItemPrivateExplanation(String item) {
    return 'Če spremenite $item zasebno, bo prenehala delovati za vse in bo vidna samo vam';
  }

  @override
  String get manageApp => 'Upravljajte aplikacijo';

  @override
  String deleteItemTitle(String item) {
    return 'Izbriši $item';
  }

  @override
  String deleteItemQuestion(String item) {
    return 'Izbriši $item?';
  }

  @override
  String deleteItemConfirmation(String item) {
    return '$item bo izbrisana. Tega ni mogoče razveljaviti.';
  }

  @override
  String get revokeKeyQuestion => 'Preklici ključ?';

  @override
  String revokeKeyConfirmation(String keyName) {
    return 'Vse, kar uporablja \"$keyName\", izgubi dostop. Tega ni mogoče razveljaviti.';
  }

  @override
  String get createNewKey => 'Ustvari novi ključ';

  @override
  String get keyNameHint => 'npr. Claude Desktop';

  @override
  String get pleaseEnterAName => 'Prosimo, vnesite ime.';

  @override
  String failedToCreateKeyWithError(String error) {
    return 'Neuspešna ustvaritev ključa: $error';
  }

  @override
  String get failedToCreateKeyTryAgain => 'Neuspešna ustvaritev ključa. Prosimo, poskusite znova.';

  @override
  String get keyCreated => 'Ključ je ustvaren';

  @override
  String get keyCreatedMessage =>
      'Vaš novi ključ je bil ustvaren. Prosimo, ga kopirajte zdaj. Ne boste ga mogli videti znova.';

  @override
  String get keyWord => 'Ključ';

  @override
  String get externalAppAccess => 'Dostop zunanje aplikacije';

  @override
  String get externalAppAccessDescription =>
      'Naslednje nameščene aplikacije imajo zunanje integracije in imajo dostop do vaših podatkov, kot so pogovori in spomine.';

  @override
  String get noExternalAppsHaveAccess => 'Nobena zunanja aplikacija nima dostopa do vaših podatkov.';

  @override
  String get maximumSecurityE2ee => 'Največja varnost (E2EE)';

  @override
  String get importantTradeoffs => 'Pomembni kompromisi:';

  @override
  String get e2eeTradeoff1 => '• Nekatere funkcije, kot so eksterne integracije aplikacij, so morda onemogočene.';

  @override
  String get e2eeTradeoff2 => '• Če izgubite geslo, vaših podatkov ni mogoče obnoviti.';

  @override
  String get featureComingSoon => 'Ta funkcija bo kmalu dostopna!';

  @override
  String get migrationInProgressMessage => 'Selitev je v teku. Ravni zaščite ne morete spremeniti, dokler se ne konča.';

  @override
  String get migrationFailed => 'Selitev ni uspela';

  @override
  String migratingFromTo(String source, String target) {
    return 'Selitev iz $source v $target';
  }

  @override
  String objectsCount(String processed, String total) {
    return '$processed / $total predmetov';
  }

  @override
  String get secureEncryption => 'Varno šifriranje';

  @override
  String get endToEndEncryption => 'Šifriranje od konca do konca';

  @override
  String get dataAlwaysEncrypted => 'Ne glede na raven so vaši podatki vedno šifrirani v mirovanju in med prenosom.';

  @override
  String get readOnlyScope => 'Samo branje';

  @override
  String get fullAccessScope => 'Polni dostop';

  @override
  String get readScope => 'Branje';

  @override
  String get writeScope => 'Pisanje';

  @override
  String get apiKeyCreated => 'Ključ API je ustvaren!';

  @override
  String get saveKeyWarning => 'Shranite ta ključ zdaj! Ga ne boste mogli videti znova.';

  @override
  String get yourApiKey => 'VAŠ KLJUČ API';

  @override
  String get tapToCopy => 'Tapnite za kopiranje';

  @override
  String get copyKey => 'Kopiraj ključ';

  @override
  String get createApiKey => 'Ustvari ključ API';

  @override
  String get accessDataProgrammatically => 'Dostopajte do podatkov programsko';

  @override
  String get keyNameLabel => 'IME KLJUČA';

  @override
  String get keyNamePlaceholder => 'npr. Moja integracija aplikacije';

  @override
  String get permissionsLabel => 'DOVOLJENJA';

  @override
  String get permissionsInfoNote => 'R = Branje, W = Pisanje. Privzeto samo za branje, če ničesar ni izbrano.';

  @override
  String get developerApi => 'API razvijalca';

  @override
  String get createAKeyToGetStarted => 'Ustvari ključ, da bi se začeli';

  @override
  String errorWithMessage(String error) {
    return 'Napaka: $error';
  }

  @override
  String get omiTraining => 'Omi usposabljanja';

  @override
  String get trainingDataProgram => 'Program podatkov usposabljanja';

  @override
  String get getOmiUnlimitedFree =>
      'Pridobite Omi Pro brezplačno z deljenjem podatkov za usposabljanje modelov umetne inteligence.';

  @override
  String get trainingDataBullets =>
      '• Vaši podatki pomagajo izboljšati modele umetne inteligence\n• Delijo se samo nesobčutljivi podatki';

  @override
  String get learnMoreAtOmiTraining => 'Več o tem na omi.me/training';

  @override
  String get agreeToContributeData =>
      'Razumem in se strinjam, da prispevam podatke za usposabljanje umetne inteligence';

  @override
  String get submitRequest => 'Oddaj zahtevo';

  @override
  String get thankYouRequestUnderReview => 'Hvala! Vaša zahteva je v pregledu. Obvestili vas bomo, ko bo potrjena.';

  @override
  String planRemainsActiveUntil(String date) {
    return 'Vaš načrt ostane aktiven do $date. Po tem boste izgubili dostop do svojih neomejenih funkcij.';
  }

  @override
  String get confirmCancellation => 'Potrdite prekliciranje';

  @override
  String get keepMyPlan => 'Obdrži moj načrt';

  @override
  String get subscriptionSetToCancel => 'Vaša naročnina je nastavljena za prekliciranje na koncu obdobja.';

  @override
  String get switchedToOnDevice => 'Prešli na prepis na napravi';

  @override
  String get couldNotSwitchToFreePlan => 'Ni mogoče preklopiti na brezplačni načrt. Prosimo, poskusite ponovno.';

  @override
  String get couldNotLoadPlans => 'Ni mogoče naložiti razpoložljivih načrtov. Prosimo, poskusite ponovno.';

  @override
  String get selectedPlanNotAvailable => 'Izbrani načrt ni na voljo. Prosimo, poskusite ponovno.';

  @override
  String get upgradeToAnnualPlan => 'Nadgradnja na letni načrt';

  @override
  String get importantBillingInfo => 'Pomembne informacije o naročnini:';

  @override
  String get monthlyPlanContinues => 'Vaš trenutni mesečni načrt se bo nadaljeval do konca vašega obračunskega obdobja';

  @override
  String get paymentMethodCharged =>
      'Vaša obstoječa način plačila bo samodejno napolnjena, ko se bo vaš mesečni načrt končal';

  @override
  String get annualSubscriptionStarts => 'Vaša 12-mesečna letna naročnina se bo samodejno začela po obračunu';

  @override
  String get thirteenMonthsCoverage => 'Boste dobili skupno 13 mesecev pokritja (trenutni mesec + 12 mesecev letnega)';

  @override
  String get confirmUpgrade => 'Potrdite nadgradnjo';

  @override
  String get confirmPlanChange => 'Potrdite spremembo načrta';

  @override
  String get confirmAndProceed => 'Potrdite in nadaljujte';

  @override
  String get upgradeScheduled => 'Nadgradnja je razporejena';

  @override
  String get changePlan => 'Spremenite načrt';

  @override
  String get upgradeAlreadyScheduled => 'Vaša nadgradnja na letni načrt je že razporejena';

  @override
  String get youAreOnUnlimitedPlan => 'Ste na načrtu Unlimited.';

  @override
  String planEndedOn(String date) {
    return 'Vaš načrt se je končal $date.\nPrekvalificira se sedaj - obračunani boste takoj za novo obračunsko obdobje.';
  }

  @override
  String yourPlanEndsOn(String plan, String date) {
    return 'Vaš načrt $plan se konča $date.';
  }

  @override
  String resubscribeNowNoChargeUntil(String date) {
    return 'Prekvalificira se sedaj, da obdržite prednosti - brez napolnitve do $date.';
  }

  @override
  String planSetToCancelOn(String date) {
    return 'Vaš načrt je nastavljen na preklic $date.\nPrekvalificira se sedaj, da obdržite prednosti - brez napolnitve do $date.';
  }

  @override
  String get annualPlanStartsAutomatically =>
      'Vaš letni načrt se bo samodejno začel, ko se bo vaš mesečni načrt končal.';

  @override
  String yourPlanWillRenewOn(String plan, String date) {
    return 'Vaš načrt $plan se bo obnovil $date.';
  }

  @override
  String planRenewsOn(String date) {
    return 'Vaš načrt se obnavlja $date.';
  }

  @override
  String get unlimitedConversations => 'Neomejeni pogovori';

  @override
  String get askOmiAnything => 'Vprašajte Omi kaj koli o svojem življenju';

  @override
  String get unlockOmiInfiniteMemory => 'Neomejeni spomini';

  @override
  String get youreOnAnnualPlan => 'Ste na letnem načrtu';

  @override
  String get alreadyBestValuePlan => 'Že imate najboljši načrt z največjo vrednostjo. Nobenih sprememb ni potrebnih.';

  @override
  String get unableToLoadPlans => 'Načrtov ni mogoče naložiti';

  @override
  String get checkConnectionTryAgain => 'Preverite povezavo in poskusite znova.';

  @override
  String get useFreePlan => 'Uporabite brezplačni načrt';

  @override
  String get continueText => 'Nadaljujte';

  @override
  String get checkoutExistingSubscription => 'Naročnino že imate. Namesto nove upravljajte obstoječo naročnino.';

  @override
  String get resubscribeFirstToChangePlans => 'Najprej se ponovno naročite, da zamenjate načrt.';

  @override
  String get resubscribe => 'Ponovno se prijavite';

  @override
  String get couldNotOpenPaymentSettings => 'Ni mogoče odpreti nastavitev plačila. Prosimo, poskusite ponovno.';

  @override
  String get managePaymentMethod => 'Upravljajte način plačila';

  @override
  String get cancelSubscription => 'Prekličite naročnino';

  @override
  String endsOnDate(String date) {
    return 'Konča se $date';
  }

  @override
  String get active => 'Aktivno';

  @override
  String get freePlan => 'Brezplačni načrt';

  @override
  String get configure => 'Nastavite';

  @override
  String get privacyInformation => 'Informacije o zasebnosti';

  @override
  String get yourPrivacyMattersToUs => 'Vaša zasebnost nam je važna';

  @override
  String get whatWeTrack => 'Kaj sledimo';

  @override
  String get anonymityAndPrivacy => 'Anonimnost in zasebnost';

  @override
  String get optInAndOptOutOptions => 'Možnosti vključevanja in izključevanja';

  @override
  String get ourCommitment => 'Naše zavezanosti';

  @override
  String get password => 'Geslo';

  @override
  String get saveCredentials => 'Shranite poverilnice';

  @override
  String get clearCredentials => 'Počistite poverilnice';

  @override
  String summaryGeneratedForDate(String date) {
    return 'Povzetek je bil ustvarjen za $date';
  }

  @override
  String get failedToGenerateSummaryCheckConversations =>
      'Ni mogoče ustvariti povzetka. Prepričajte se, da imate pogovore za ta dan.';

  @override
  String get summaryNotFound => 'Povzetek ni najden';

  @override
  String get yourDaysJourney => 'Vaša dnevna pot';

  @override
  String get highlights => 'Osvetljeni trenutki';

  @override
  String get unresolvedQuestions => 'Nerešena vprašanja';

  @override
  String get decisions => 'Odločitve';

  @override
  String get learnings => 'Učenja';

  @override
  String get autoDeletesAfterThreeDays => 'Samodejno briše po 3 dneh.';

  @override
  String get knowledgeGraphDeletedSuccessfully => 'Graf znanja je bil uspešno izbrisan';

  @override
  String get exportStartedMayTakeFewSeconds => 'Izvoz se je začel. To lahko traja nekaj sekund…';

  @override
  String get configureDailySummaryDigest => 'Nastavite svoj dnevni povzetek nalog';

  @override
  String accessesDataTypes(String dataTypes) {
    return 'Dostopa $dataTypes';
  }

  @override
  String triggeredByType(String triggerType) {
    return 'sproženo z $triggerType';
  }

  @override
  String accessesAndTriggeredBy(String accessDescription, String triggerDescription) {
    return '$accessDescription in je $triggerDescription.';
  }

  @override
  String isTriggeredBy(String triggerDescription) {
    return 'Je $triggerDescription.';
  }

  @override
  String get noSpecificDataAccessConfigured => 'Noben specifičen dostop do podatkov ni nastavljen.';

  @override
  String get minutes => 'minut';

  @override
  String get omiHas => 'Omi ima:';

  @override
  String get premiumMinutesUsed => 'Premium minute so bile uporabljene.';

  @override
  String get setupOnDevice => 'Nastavite na napravah';

  @override
  String get forUnlimitedFreeTranscription => 'za neomejeno brezplačno prepis.';

  @override
  String premiumMinsLeft(int count) {
    return '$count premium minut ostane.';
  }

  @override
  String get alwaysAvailable => 'vedno na voljo.';

  @override
  String get importHistory => 'Zgodovina uvoza';

  @override
  String get noImportsYet => 'Še ni uvoženega';

  @override
  String get selectZipFileToImport => 'Izberite .zip datoteko za uvoz!';

  @override
  String get otherDevicesComingSoon => 'Druge naprave kmalu';

  @override
  String get deleteAllLimitlessConversations => 'Izbrisati vse pogovore Limitless?';

  @override
  String get deleteAllLimitlessWarning =>
      'Vsi pogovori, uvoženi iz Limitless, bodo izbrisani. Tega ni mogoče razveljaviti.';

  @override
  String deletedLimitlessConversations(int count) {
    return 'Izbrisano $count Limitless pogovorov';
  }

  @override
  String get failedToDeleteConversations => 'Ni mogoče izbrisati pogovorov';

  @override
  String get deleteImportedData => 'Izbrisati uvožene podatke';

  @override
  String get statusPending => 'V čakanju';

  @override
  String get statusProcessing => 'Obdelava';

  @override
  String get statusCompleted => 'Zaključeno';

  @override
  String get statusFailed => 'Ni uspelo';

  @override
  String nConversations(int count) {
    return '$count pogovorov';
  }

  @override
  String get pleaseEnterName => 'Prosimo, vnesite ime';

  @override
  String get nameMustBeBetweenCharacters => 'Ime mora biti med 2 in 40 znaki';

  @override
  String get deleteSampleQuestion => 'Izbrisati vzorec?';

  @override
  String deleteSampleConfirmation(String name) {
    return 'Glasovni vzorec osebe $name bo odstranjen. Tega ni mogoče razveljaviti.';
  }

  @override
  String get confirmDeletion => 'Potrdite brisanje';

  @override
  String deletePersonConfirmation(String name) {
    return 'S tem odstranite glasovne vzorce osebe $name, dejanja ni mogoče razveljaviti. Izjave v preteklih pogovorih postanejo neimenovani govorci.';
  }

  @override
  String get howItWorksTitle => 'Kako deluje?';

  @override
  String get tapToDelete => 'Tapnite za brisanje';

  @override
  String get newTag => 'NOVO';

  @override
  String get needHelpChatWithUs => 'Potrebna pomoč? Klepetajte z nami';

  @override
  String get localStorageEnabled => 'Lokalno shranjevanje je omogočeno';

  @override
  String get localStorageDisabled => 'Lokalno shranjevanje je onemogočeno';

  @override
  String failedToUpdateSettings(String error) {
    return 'Ni mogoče posodobiti nastavitve: $error';
  }

  @override
  String get privacyNotice => 'Obvestilo o zasebnosti';

  @override
  String get recordingsMayCaptureOthers =>
      'Posnetki lahko zajamejo glasove drugih. Preden omogočite, se prepričajte, da imate soglasje vseh udeležencev.';

  @override
  String get enable => 'Omogočite';

  @override
  String get storeAudioOnPhone => 'Hrani zvok v telefonu';

  @override
  String get on => 'Vključeno';

  @override
  String get storeAudioDescription =>
      'Nedavni pogovori se takoj predvajajo iz telefona. Omi hrani zadnjih 7 dni, do 2 GB, in vedno hrani zvok, ki še ni bil naložen. Izberite »Vedno«, da hranite vse.';

  @override
  String get cloudStorageEnabled => 'Oblačno shranjevanje je omogočeno';

  @override
  String get cloudStorageDisabled => 'Oblačno shranjevanje je onemogočeno';

  @override
  String get enableCloudStorage => 'Omogočite oblačno shranjevanje';

  @override
  String get storeAudioOnCloud => 'Shranite avdio v oblak';

  @override
  String get cloudStorageDialogMessage =>
      'Vaši posnetki v realnem času bodo shranjeni v zasebnem oblačnem shranjevanju, medtem ko govorite.';

  @override
  String get storeAudioCloudDescription =>
      'Vaše posnetke naloži sproti, medtem ko govorite, da jih boste lahko kasneje predvajali.';

  @override
  String get downloadingFirmware => 'Prenos vdelane programske opreme';

  @override
  String get installingFirmware => 'Namestitev vdelane programske opreme';

  @override
  String get firmwareUpdateWarning =>
      'Ne zaprite aplikacije in ne izklapljajte naprave. To bi lahko pokvarilo vašo napravo.';

  @override
  String get firmwareUpdated => 'Vdelana programska oprema je posodobljena';

  @override
  String restartDeviceToComplete(Object deviceName) {
    return 'Prosimo, ponovno zaženite $deviceName, da dokončate posodobitev.';
  }

  @override
  String get yourDeviceIsUpToDate => 'Vaša naprava je posodobljena';

  @override
  String get currentVersion => 'Trenutna različica';

  @override
  String get latestVersion => 'Najnovejša različica';

  @override
  String get whatsNew => 'Kaj je novo';

  @override
  String get installUpdate => 'Namestite posodobitev';

  @override
  String get updateNow => 'Posodobite zdaj';

  @override
  String get updateGuide => 'Vodnik za posodobitev';

  @override
  String get checkingForUpdates => 'Preverjanje posodobitev';

  @override
  String get checkingFirmwareVersion => 'Preverjanje različice vdelane programske opreme…';

  @override
  String get firmwareUpdate => 'Posodobitev vdelane programske opreme';

  @override
  String get payments => 'Plačila';

  @override
  String get connectPaymentMethodInfo =>
      'Spodaj povežite način plačila, da začnete prejemati izplate za svoje aplikacije.';

  @override
  String get selectedPaymentMethod => 'Izbrani način plačila';

  @override
  String get availablePaymentMethods => 'Razpoložljivi načini plačila';

  @override
  String get activeStatus => 'Aktivno';

  @override
  String get connectedStatus => 'Povezano';

  @override
  String get notConnectedStatus => 'Ni povezano';

  @override
  String get setActive => 'Nastavite kot aktivno';

  @override
  String get getPaidThroughStripe => 'Prejemajte plačila za prodajo aplikacij prek Stripe';

  @override
  String get monthlyPayouts => 'Mesečne izplate';

  @override
  String get monthlyPayoutsDescription =>
      'Prejemajte mesečna plačila neposredno na vaš račun, ko dosežete 10 \$ zaslužka';

  @override
  String get secureAndReliable => 'Varno in zanesljivo';

  @override
  String get stripeSecureDescription => 'Stripe zagotavlja varni in pravočasni prenos vaših prihodkov iz aplikacij';

  @override
  String get selectYourCountry => 'Izberite svojo državo';

  @override
  String get countrySelectionPermanent => 'Izbira države je trajna in je ne morete spremeniti kasneje.';

  @override
  String get byClickingConnectNow => 'Z klikom na \"Povežite zdaj\" se strinjate s';

  @override
  String get stripeConnectedAccountAgreement => 'Stripe Connected Account Agreement';

  @override
  String get errorConnectingToStripe => 'Napaka pri povezovanju s Stripe! Prosimo, poskusite ponovno kasneje.';

  @override
  String get connectingYourStripeAccount => 'Povezovanje vašega Stripe računa';

  @override
  String get stripeOnboardingInstructions =>
      'Prosimo, dokončajte Stripe onboarding proces v vašem brskalniku. Ta stran se bo samodejno posodobila, ko bo končano.';

  @override
  String get failedTryAgain => 'Ni uspelo? Poskusite ponovno';

  @override
  String get illDoItLater => 'To bom naredil kasneje';

  @override
  String get successfullyConnected => 'Uspešno povezano!';

  @override
  String get stripeReadyForPayments =>
      'Vaš Stripe račun je sedaj pripravljen za prejemanje plačil. Takoj lahko začnete zaslužiti s prodajo aplikacije.';

  @override
  String get updateStripeDetails => 'Posodobite podatke Stripe';

  @override
  String get errorUpdatingStripeDetails =>
      'Napaka pri posodabljanju podatkov Stripe! Prosimo, poskusite ponovno kasneje.';

  @override
  String get updatePayPal => 'Posodobite PayPal';

  @override
  String get setUpPayPal => 'Nastavite PayPal';

  @override
  String get updatePayPalAccountDetails => 'Posodobite podatke vašega PayPal računa';

  @override
  String get connectPayPalToReceivePayments =>
      'Povežite svoj PayPal račun, da začnete prejemati plačila za svoje aplikacije';

  @override
  String get paypalEmail => 'PayPal email';

  @override
  String get paypalMeLink => 'PayPal.me povezava';

  @override
  String get stripeRecommendation =>
      'Če je Stripe dostopen v vaši državi, vam toplo priporočamo, da ga uporabljate za hitrejše in enostavnejše izplate.';

  @override
  String get updatePayPalDetails => 'Posodobite PayPal podrobnosti';

  @override
  String get savePayPalDetails => 'Shranite PayPal podrobnosti';

  @override
  String get pleaseEnterPayPalEmail => 'Prosimo, vnesite svoj PayPal email';

  @override
  String get pleaseEnterPayPalMeLink => 'Prosimo, vnesite svojo PayPal.me povezavo';

  @override
  String get doNotIncludeHttpInLink => 'Ne vključujte http ali https ali www v povezavo';

  @override
  String get pleaseEnterValidPayPalMeLink => 'Prosimo, vnesite veljavno PayPal.me povezavo';

  @override
  String get pleaseEnterValidEmail => 'Prosimo, vnesite veljaven e-poštni naslov';

  @override
  String get syncingYourRecordings => 'Sinhronizacija vaših posnetkov';

  @override
  String get syncYourRecordings => 'Sinhronizujte svoje posnetke';

  @override
  String get syncNow => 'Sinhronizujte zdaj';

  @override
  String get error => 'Napaka';

  @override
  String get speechSamples => 'Govorne vzorce';

  @override
  String additionalSampleIndex(String index) {
    return 'Dodatni vzorec $index';
  }

  @override
  String durationSeconds(String seconds) {
    return 'Trajanje: $seconds sekund';
  }

  @override
  String get additionalSpeechSampleRemoved => 'Dodatni govori vzorec je bil odstranjen';

  @override
  String get consentDataMessage =>
      'Z nadaljevanjem bodo vaši pogovori, posnetki in osebni podatki varno shranjeni na naših strežnikih. Vaši zvočni posnetki in prepisi se obdelujejo s storitvami umetne inteligence tretjih oseb (vključno z Deepgram za prepis in OpenAI za analizo), da vam zagotovimo vpoglede, ki jih poganja umetna inteligenca, in omogočimo vse funkcije aplikacije.';

  @override
  String get tasksEmptyStateMessage => 'Začnite pogovor, da ustvarite nalogo.';

  @override
  String get clearChatAction => 'Počistite klepet';

  @override
  String get enableApps => 'Omogočite aplikacije';

  @override
  String get omiAppName => 'Omi';

  @override
  String get showMore => 'prikaži več ↓';

  @override
  String get showLess => 'prikaži manj ↑';

  @override
  String get loadingYourRecording => 'Nalaganje vašega posnetka…';

  @override
  String get photoDiscardedMessage => 'Ta fotografija je bila zavržena, ker ni bila pomembna.';

  @override
  String get analyzing => 'Analiza…';

  @override
  String get searchCountries => 'Iskanje držav';

  @override
  String get checkingAppleWatch => 'Preverjanje Apple Watch…';

  @override
  String get installOmiOnAppleWatch => 'Namestite Omi na vaš\nApple Watch';

  @override
  String get installOmiOnAppleWatchDescription =>
      'Za uporabo vašega Apple Watch z Omijem morali najprej namestiti aplikacijo Omi na uro.';

  @override
  String get openOmiOnAppleWatch => 'Odprite Omi na vašem\nApple Watch';

  @override
  String get openOmiOnAppleWatchDescription =>
      'Aplikacija Omi je nameščena na vašem Apple Watch. Odprite jo in tapnite Začni.';

  @override
  String get openWatchApp => 'Odprite Watch aplikacijo';

  @override
  String get iveInstalledAndOpenedTheApp => 'Namestil sem in odprli aplikacijo';

  @override
  String get unableToOpenWatchApp =>
      'Odpri aplikacijo Watch na iPhonu. Poišči Omi med razpoložljivimi aplikacijami in tapni Namesti.';

  @override
  String get appleWatchConnectedSuccessfully => 'Apple Watch je bil uspešno povezan!';

  @override
  String get appleWatchNotReachable =>
      'Povezave z Apple Watch ni bilo mogoče vzpostaviti. Odpri Omi na uri in poskusi znova.';

  @override
  String errorCheckingConnection(String error) {
    return 'Napaka pri preverjanju povezave: $error';
  }

  @override
  String get muted => 'Utišano';

  @override
  String get processNow => 'Obdelaj zdaj';

  @override
  String get finishedConversation => 'Zaključen pogovor?';

  @override
  String get stopRecordingConfirmation => 'Ustavim snemanje in zdaj povzamem pogovor?';

  @override
  String get conversationEndsManually => 'Pogovor se bo končal samo ročno.';

  @override
  String conversationSummarizedAfterMinutes(int minutes, String suffix) {
    return 'Pogovor se je povzet po $minutes minuti$suffix brez govora.';
  }

  @override
  String get dontAskAgain => 'Prosim, ne vprašajte me več';

  @override
  String get waitingForTranscriptOrPhotos => 'Čakanje na prepis ali fotografije…';

  @override
  String get noSummaryYet => 'Povzetek še ni na voljo';

  @override
  String hints(String text) {
    return 'Namigi: $text';
  }

  @override
  String get testConversationPrompt => 'Testirajte poziv pogovora';

  @override
  String get prompt => 'Poziv';

  @override
  String get result => 'Rezultat:';

  @override
  String get compareTranscripts => 'Primerjaj prepisve';

  @override
  String get notHelpful => 'Ni bilo koristno';

  @override
  String get exportTasksWithOneTap => 'Izvozite naloge z enim tapom!';

  @override
  String get inProgress => 'V teku';

  @override
  String get photos => 'Fotografije';

  @override
  String get rawData => 'Surovi podatki';

  @override
  String get content => 'Vsebina';

  @override
  String get noSummary => 'Brez povzetka';

  @override
  String get updateOmiFirmware => 'Posodobite Omi vdelano programsko opremo';

  @override
  String get anErrorOccurredTryAgain => 'Prišlo je do napake. Prosimo, poskusite ponovno.';

  @override
  String get welcomeBackSimple => 'Dobrodošli nazaj';

  @override
  String get addVocabularyDescription => 'Dodajte besede, ki bi jih Omi moral prepoznati med prepisom.';

  @override
  String get enterWordsCommaSeparated => 'Vnesite besede (ločene z vejico)';

  @override
  String get whenToReceiveDailySummary => 'Kdaj prejeti dnevni povzetek';

  @override
  String get checkingNextSevenDays => 'Preverjanje naslednjih 7 dni';

  @override
  String failedToDeleteError(String error) {
    return 'Ni mogoče izbrisati: $error';
  }

  @override
  String get developerApiKeys => 'Ključi razvijalca API';

  @override
  String get noApiKeysCreateOne => 'Ni ključev API. Ustvarite enega za začetek.';

  @override
  String get commandRequired => '⌘ zahtevano';

  @override
  String get spaceKey => 'Presledek';

  @override
  String loadMoreRemaining(String count) {
    return 'Naložite več ($count ostane)';
  }

  @override
  String wrappedTopPercentUser(String percentile) {
    return 'Uporabnik top $percentile%';
  }

  @override
  String get wrappedMinutes => 'minut';

  @override
  String get wrappedConversations => 'pogovori';

  @override
  String get wrappedDaysActive => 'dni aktivnosti';

  @override
  String get wrappedYouTalkedAbout => 'O čem ste govorili';

  @override
  String get wrappedActionItems => 'Naloge';

  @override
  String get wrappedTasksCreated => 'nalog ustvarjenih';

  @override
  String get wrappedCompleted => 'zaključenih';

  @override
  String wrappedCompletionRate(String rate) {
    return '$rate% stotnjaak zaključka';
  }

  @override
  String get wrappedYourTopDays => 'Vaši top dnevi';

  @override
  String get wrappedBestMoments => 'Najboljši trenutki';

  @override
  String get wrappedMyBuddies => 'Moji prijatelji';

  @override
  String get wrappedCouldntStopTalkingAbout => 'Niso mogli prenehati govoriti o';

  @override
  String get wrappedShow => 'PREDSTAVA';

  @override
  String get wrappedMovie => 'FILM';

  @override
  String get wrappedBook => 'KNJIGA';

  @override
  String get wrappedCelebrity => 'SLAVNI OSEBI';

  @override
  String get wrappedFood => 'HRANa';

  @override
  String get wrappedMovieRecs => 'Filmske priporočilne za prijatelje';

  @override
  String get wrappedBiggest => 'Največji';

  @override
  String get wrappedStruggle => 'Boj';

  @override
  String get wrappedButYouPushedThrough => 'Ampak si se prebil 💪';

  @override
  String get wrappedWin => 'Zmaga';

  @override
  String get wrappedYouDidIt => 'Naredil si to! 🎉';

  @override
  String get wrappedTopPhrases => 'Top 5 fraz';

  @override
  String get wrappedMins => 'minut';

  @override
  String get wrappedConvos => 'pogovorov';

  @override
  String get wrappedDays => 'dni';

  @override
  String get wrappedMyBuddiesLabel => 'MOJI PRIJATELJI';

  @override
  String get wrappedObsessionsLabel => 'OBSESIJE';

  @override
  String get wrappedStruggleLabel => 'BOJ';

  @override
  String get wrappedWinLabel => 'ZMAGA';

  @override
  String get wrappedTopPhrasesLabel => 'TOP FRAZE';

  @override
  String get wrappedLetsHitRewind => 'Gremo na ponovni zagon';

  @override
  String get wrappedGenerateMyWrapped => 'Generiraj moj wrapped';

  @override
  String get wrappedProcessingDefault => 'Obdelava…';

  @override
  String get wrappedCreatingYourStory => 'Ustvarjanje vaše\n2025 zgodbe…';

  @override
  String get wrappedSomethingWentWrong => 'Nekaj\nje šlo narobe';

  @override
  String get wrappedAnErrorOccurred => 'Prišlo je do napake';

  @override
  String get wrappedTryAgain => 'Poskusite ponovno';

  @override
  String get wrappedNoDataAvailable => 'Ni razpoložljivih podatkov';

  @override
  String get wrappedOmiLifeRecap => 'Omi povzetek življenja';

  @override
  String get wrappedSwipeUpToBegin => 'Potisnite navzgor za začetek';

  @override
  String get wrappedShareText => 'Moje 2025, zapomnjena po Omi ✨ omi.me/wrapped';

  @override
  String get wrappedFailedToShare => 'Ni mogoče deliti. Prosimo, poskusite ponovno.';

  @override
  String get wrappedFailedToStartGeneration => 'Ni mogoče začeti generiranja. Prosimo, poskusite ponovno.';

  @override
  String get wrappedStarting => 'Začenjanje…';

  @override
  String get wrappedShare => 'Delite';

  @override
  String get wrappedShareYourWrapped => 'Delite svoj wrapped';

  @override
  String get wrappedMy2025 => 'Moje 2025';

  @override
  String get wrappedRememberedByOmi => 'zapomnjena po Omi';

  @override
  String get wrappedMostFunDay => 'Najbolj zabavno';

  @override
  String get wrappedMostProductiveDay => 'Najbolj produktivno';

  @override
  String get wrappedMostIntenseDay => 'Najbolj intenzivno';

  @override
  String get wrappedFunniestMoment => 'Najbolj smešno';

  @override
  String get wrappedMostCringeMoment => 'Najbolj okorno';

  @override
  String get wrappedMinutesLabel => 'minut';

  @override
  String get wrappedConversationsLabel => 'pogovori';

  @override
  String get wrappedDaysActiveLabel => 'dni aktivnosti';

  @override
  String get wrappedTasksGenerated => 'nalog generiranih';

  @override
  String get wrappedTasksCompleted => 'nalog zaključenih';

  @override
  String get wrappedTopFivePhrases => 'Top 5 fraz';

  @override
  String get wrappedAGreatDay => 'Odličen dan';

  @override
  String get wrappedGettingItDone => 'Narediti stvari';

  @override
  String get wrappedAChallenge => 'Izziv';

  @override
  String get wrappedAHilariousMoment => 'Smešen trenutek';

  @override
  String get wrappedThatAwkwardMoment => 'Tisti okorno trenutek';

  @override
  String get wrappedYouHadFunnyMoments => 'Imeli ste nekaj smešnih trenutkov to leto!';

  @override
  String get wrappedWeveAllBeenThere => 'Vsi smo tam bili!';

  @override
  String get wrappedFriend => 'Prijatelj';

  @override
  String get wrappedYourBuddy => 'Tvoj prijatelj!';

  @override
  String get wrappedNotMentioned => 'Ni omenjena';

  @override
  String get wrappedTheHardPart => 'Težek del';

  @override
  String get wrappedPersonalGrowth => 'Osebnostna rast';

  @override
  String get wrappedFunDay => 'Zabavno';

  @override
  String get wrappedProductiveDay => 'Produktivno';

  @override
  String get wrappedIntenseDay => 'Intenzivno';

  @override
  String get wrappedFunnyMomentTitle => 'Smešen trenutek';

  @override
  String get wrappedCringeMomentTitle => 'Okorna trenutek';

  @override
  String get wrappedYouTalkedAboutBadge => 'O čem ste govorili';

  @override
  String get wrappedCompletedLabel => 'Zaključeno';

  @override
  String get wrappedMyBuddiesCard => 'Moji prijatelji';

  @override
  String get wrappedBuddiesLabel => 'PRIJATELJI';

  @override
  String get wrappedObsessionsLabelUpper => 'OBSESIJE';

  @override
  String get wrappedStruggleLabelUpper => 'BOJ';

  @override
  String get wrappedWinLabelUpper => 'ZMAGA';

  @override
  String get wrappedTopPhrasesLabelUpper => 'TOP FRAZE';

  @override
  String get wrappedYourHeader => 'Vaš';

  @override
  String get wrappedTopDaysHeader => 'Top dnevi';

  @override
  String get wrappedYourTopDaysBadge => 'Vaši top dnevi';

  @override
  String get wrappedBestHeader => 'Najboljši';

  @override
  String get wrappedMomentsHeader => 'trenutki';

  @override
  String get wrappedBestMomentsBadge => 'Najboljši trenutki';

  @override
  String get wrappedBiggestHeader => 'Največji';

  @override
  String get wrappedStruggleHeader => 'Boj';

  @override
  String get wrappedWinHeader => 'Zmaga';

  @override
  String get wrappedButYouPushedThroughEmoji => 'Ampak si se prebil 💪';

  @override
  String get wrappedYouDidItEmoji => 'Naredil si to! 🎉';

  @override
  String get wrappedHours => 'ur';

  @override
  String get wrappedActions => 'akcij';

  @override
  String get multipleSpeakersDetected => 'Zaznani več govorcev';

  @override
  String get multipleSpeakersDescription =>
      'Zdi se, da so v posnetku govorci. Prosimo, prepričajte se, da ste na mirnem mestu in poskusite ponovno.';

  @override
  String get invalidRecordingDetected => 'Zaznana neveljavna snemanja';

  @override
  String get notEnoughSpeechDescription => 'Zaznano je premalo govora. Prosimo, govorite več in poskusite ponovno.';

  @override
  String get speechDurationDescription => 'Prepričajte se, da govorite najmanj 5 sekund in ne več kot 90.';

  @override
  String get connectionLostDescription =>
      'Povezava je bila prekinjena. Preverite svojo internetno povezavo in poskusite znova.';

  @override
  String get howToTakeGoodSample => 'Kako narediti dobro vzorec?';

  @override
  String get goodSampleInstructions =>
      '1. Prepričajte se, da ste na mirnem mestu.\n2. Govorite jasno in naravno.\n3. Prepričajte se, da je naprava v naravnem položaju, na vratu.\n\nKo je ustvarjena, jo lahko kadar koli izboljšate ali ponovno naredite.';

  @override
  String get noDeviceConnectedUseMic => 'Nobena naprava ni povezana. Uporabil bom mikrofon telefona.';

  @override
  String get doItAgain => 'Naredite še enkrat';

  @override
  String get listenToSpeechProfile => 'Poslušajte svoj profil govora ➡️';

  @override
  String get recognizingOthers => 'Prepoznavanje drugih 👀';

  @override
  String get keepGoingGreat => 'Nadaljujte, odlično vam gre';

  @override
  String get somethingWentWrongTryAgain => 'Nekaj je šlo narobe! Poskusite še enkrat kasneje.';

  @override
  String get uploadingVoiceProfile => 'Nalagam vaš profil glasu….';

  @override
  String get memorizingYourVoice => 'Memoriziram vaš glas…';

  @override
  String get personalizingExperience => 'Osebljujem vašo izkušnjo…';

  @override
  String get keepSpeakingUntil100 => 'Govorite, dokler ne dosežete 100%.';

  @override
  String get greatJobAlmostThere => 'Odličen rezultat, skoraj ste že tam';

  @override
  String get soCloseJustLittleMore => 'Tako blizu, samo malo več';

  @override
  String get notificationFrequency => 'Pogostost obvestil';

  @override
  String get controlNotificationFrequency => 'Kontrolirajte, kako pogosto Omi pošilja proaktivna obvestila.';

  @override
  String get yourScore => 'Vaš rezultat';

  @override
  String get dailyScoreBreakdown => 'Razčlen dnevnega rezultata';

  @override
  String get todaysScore => 'Dannešnji rezultat';

  @override
  String get tasksCompleted => 'Opravljene naloge';

  @override
  String get completionRate => 'Stopnja dokončanja';

  @override
  String get howItWorks => 'Kako deluje';

  @override
  String get dailyScoreExplanation =>
      'Vaš dnevni rezultat temelji na opravljanju nalog. Opravite svoje naloge, da izboljšate svoj rezultat!';

  @override
  String get notificationFrequencyDescription =>
      'Kontrolirajte, kako pogosto Omi pošilja proaktivna obvestila in opomniki.';

  @override
  String get sliderOff => 'Izključeno';

  @override
  String get sliderMax => 'Maksimalno';

  @override
  String summaryGeneratedFor(String date) {
    return 'Povzetek ustvarjen za $date';
  }

  @override
  String get failedToGenerateSummary => 'Napaka pri ustvarjanju povzetka. Prepričajte se, da imate pogovore za ta dan.';

  @override
  String get recap => 'Povzetek';

  @override
  String deleteQuoted(String name) {
    return 'Izbriši \"$name\"';
  }

  @override
  String moveConversationsTo(int count) {
    return 'Premakni $count pogovorov v:';
  }

  @override
  String get noFolder => 'Brez mape';

  @override
  String get removeFromAllFolders => 'Odstrani iz vseh map';

  @override
  String get searchAppsPlaceholder => 'Iskanje 1500+ aplikacij';

  @override
  String get filters => 'Filtri';

  @override
  String get frequencyOff => 'Izključeno';

  @override
  String get frequencyMinimal => 'Minimalno';

  @override
  String get frequencyLow => 'Nizko';

  @override
  String get frequencyBalanced => 'Uravnoteženo';

  @override
  String get frequencyHigh => 'Visoko';

  @override
  String get frequencyMaximum => 'Maksimalno';

  @override
  String get frequencyDescOff => 'Brez proaktivnih obvestil';

  @override
  String get frequencyDescMinimal => 'Samo nujne stvari, približno 1–3 na dan';

  @override
  String get frequencyDescLow => 'Samo pomembne stvari, približno 3–5 na dan';

  @override
  String get frequencyDescBalanced => 'Koristni predlogi, približno 5–8 na dan';

  @override
  String get frequencyDescHigh => 'Več predlogov, približno 6–9 na dan';

  @override
  String get frequencyDescMaximum => 'Vsaka koristna povezava, do 9 na dan';

  @override
  String get clearChatQuestion => 'Počistiti pogovor?';

  @override
  String get syncingMessages => 'Sinhroniziram sporočila s strežnikom…';

  @override
  String get chatAppsTitle => 'Aplikacije za klepet';

  @override
  String get selectApp => 'Izberite aplikacijo';

  @override
  String get noChatAppsEnabled =>
      'Nobena aplikacija za klepet ni omogočena.\nTapnite \"Omogoči aplikacije\", da jih dodate.';

  @override
  String get disable => 'Onemogući';

  @override
  String get photoLibrary => 'Knjižnica fotografij';

  @override
  String get chooseFile => 'Izberite datoteko';

  @override
  String get connectAiAssistantsToYourData => 'Povežite AI asistente s svojimi podatki';

  @override
  String get oAuth => 'OAuth';

  @override
  String get trackYourGoalsOnHomepage => 'Spremljajte svoje osebne cilje na domačni strani';

  @override
  String get deleteRecording => 'Izbriši snemanje';

  @override
  String get thisCannotBeUndone => 'Tega ni mogoče razveljaviti.';

  @override
  String get sdCard => 'SD kartica';

  @override
  String get fromSd => 'Iz SD';

  @override
  String get limitless => 'Limitless';

  @override
  String get syncingStatus => 'Sinhronizacija';

  @override
  String get failedStatus => 'Neuspešno';

  @override
  String etaLabel(String time) {
    return 'Predviden čas: $time';
  }

  @override
  String get phone => 'Telefon';

  @override
  String get cancelSync => 'Prekliči sinhronizacijo';

  @override
  String get cancelSyncMessage => 'Podatki, ki so že preneseni, bodo shranjeni. Pozneje lahko nadaljujete.';

  @override
  String get syncCancelled => 'Sinhronizacija preklicana';

  @override
  String get deleteProcessedFiles => 'Izbriši obdelane datoteke';

  @override
  String get processedFilesDeleted => 'Obdelane datoteke izbrisane';

  @override
  String get deviceNotResponding => 'Naprava se ni odzvala. Poskusite znova.';

  @override
  String get sdCardProcessing => 'Obdelava SD kartice';

  @override
  String sdCardProcessingMessage(int count) {
    return 'Obdelava $count snemanja/snemanj. Datoteke bodo odstranjene iz SD kartice.';
  }

  @override
  String get process => 'Obdelaj';

  @override
  String get processingFailed => 'Obdelava neuspešna';

  @override
  String get downloadingFromSdCard => 'Prenašanje iz SD kartice';

  @override
  String conversationsCreated(int count) {
    return '$count pogovorov ustvarjeno';
  }

  @override
  String get internetRequired => 'Potrebna je internetna povezava';

  @override
  String get processAudio => 'Obdelaj zvok';

  @override
  String get start => 'Začni';

  @override
  String get noRecordings => 'Nobenih snemanj';

  @override
  String get audioFromOmiWillAppearHere => 'Zvok iz vaše naprave Omi se bo pojavil tukaj';

  @override
  String get deleteProcessed => 'Izbriši obdelane';

  @override
  String get tryDifferentFilter => 'Poskusite drugi filter';

  @override
  String get recordings => 'Snemanja';

  @override
  String get enableRemindersAccess =>
      'Prosim, omogočite dostop do spomnnikov v nastavitvah, da uporabite Apple Reminders';

  @override
  String todayAtTime(String time) {
    return 'Danes ob $time';
  }

  @override
  String yesterdayAtTime(String time) {
    return 'Včeraj ob $time';
  }

  @override
  String get lessThanAMinute => 'Manj kot minuto';

  @override
  String estimatedMinutes(int count) {
    return '~$count minuto/minut';
  }

  @override
  String estimatedHours(int count) {
    return '~$count uro/ur';
  }

  @override
  String estimatedTimeRemaining(String time) {
    return 'Predviden čas: $time preostane';
  }

  @override
  String get summarizingConversation => 'Sumariziranje pogovora…\nTo lahko traja nekaj sekund';

  @override
  String get resummarizingConversation => 'Ponovno sumariziranje pogovora…\nTo lahko traja nekaj sekund';

  @override
  String get nothingInterestingRetry => 'Nič zanimivega ni bilo najdeno,\nželite poskusiti znova?';

  @override
  String get noSummaryForConversation => 'Povzetek ni dostopen\nza ta pogovor.';

  @override
  String get unknownLocation => 'Neznana lokacija';

  @override
  String get couldNotLoadMap => 'Ni bilo mogoče naložiti zemljevida';

  @override
  String get triggerConversationIntegration => 'Sprožite integracijo ustvarjenega pogovora';

  @override
  String get webhookUrlNotSet => 'Spletni naslov webhook ni nastavljen';

  @override
  String get setWebhookUrlInSettings =>
      'Prosim, nastavite spletni naslov webhook v nastavitvah razvijalca, da uporabite to funkcijo.';

  @override
  String get sendWebUrl => 'Pošlji spletni naslov';

  @override
  String get sendTranscript => 'Pošlji prepis';

  @override
  String get sendSummary => 'Pošlji povzetek';

  @override
  String get debugModeDetected => 'Zaznan način razhroščevanja';

  @override
  String get performanceReduced => 'Zmogljivost je zmanjšana 5-10x. Uporabite način izdaje.';

  @override
  String autoClosingInSeconds(int seconds) {
    return 'Samodejno zapiranje v ${seconds}s';
  }

  @override
  String get modelRequired => 'Potreben je model';

  @override
  String get downloadWhisperModel => 'Prosim, prenesite model Whisper, preden ga shranite.';

  @override
  String get deviceNotCompatible => 'Naprava ni združljiva';

  @override
  String get deviceRequirements => 'Vaša naprava ne izpolnjuje zahtev za transkripcijo na napravi.';

  @override
  String get willLikelyCrash => 'Omogočanje tega bo verjetno povzročilo, da se aplikacija sesede ali zmrzne.';

  @override
  String get transcriptionSlowerLessAccurate => 'Transkripcija bo bistveno počasnejša in manj natančna.';

  @override
  String get proceedAnyway => 'Vseeno nadaljujte';

  @override
  String get olderDeviceDetected => 'Zaznana starejša naprava';

  @override
  String get onDeviceSlower => 'Transkripcija na napravi je lahko počasnejša na tej napravi.';

  @override
  String get batteryUsageHigher => 'Poraba baterije bo višja kot pri oblačni transkripciji.';

  @override
  String get considerOmiCloud => 'Razmislite o uporabi Omi Cloud za boljšo zmogljivost.';

  @override
  String get highResourceUsage => 'Visoka poraba virov';

  @override
  String get onDeviceIntensive => 'Transkripcija na napravi je računsko intenzivna.';

  @override
  String get batteryDrainIncrease => 'Poraba baterije se bo significantly povečala.';

  @override
  String get deviceMayWarmUp => 'Naprava se lahko ogreje med daljšo uporabo.';

  @override
  String get speedAccuracyLower => 'Hitrost in natančnost sta lahko nižji od modelov v oblaku.';

  @override
  String get cloudProvider => 'Ponudnik oblaka';

  @override
  String get viewUsage => 'Poglej uporabo';

  @override
  String get localProcessingInfo =>
      'Zvok se obdeluje lokalno. Deluje brez interneta, bolj zasebno, vendar porabi več baterije.';

  @override
  String get model => 'Model';

  @override
  String get performanceWarning => 'Opozorilo zmogljivosti';

  @override
  String get largeModelWarning =>
      'Ta model je velik in lahko sesede aplikacijo ali se izvaja zelo počasi na mobilnih napravah.\n\nPriporočljivi so \"mali\" ali \"osnovni\" modeli.';

  @override
  String get usingNativeIosSpeech => 'Uporaba nativnega prepoznavanja govora iOS';

  @override
  String get noModelDownloadRequired => 'Uporabljena bo nativna govorica naprave. Prenos modela ni potreben.';

  @override
  String get modelReady => 'Model je pripravljen';

  @override
  String get redownload => 'Ponovno prenesite';

  @override
  String get doNotCloseApp => 'Prosim, ne zaprite aplikacije.';

  @override
  String get downloading => 'Prenašanje…';

  @override
  String get downloadModel => 'Prenesite model';

  @override
  String estimatedSize(String size) {
    return 'Predvidena velikost: ~$size MB';
  }

  @override
  String availableSpace(String space) {
    return 'Razpoložljiv prostor: $space';
  }

  @override
  String get notEnoughSpace => 'Opozorilo: Ni dovolj prostora!';

  @override
  String get download => 'Prenesite';

  @override
  String downloadError(String error) {
    return 'Napaka pri prenosu: $error';
  }

  @override
  String get cancelled => 'Preklicano';

  @override
  String get deviceNotCompatibleTitle => 'Naprava ni združljiva';

  @override
  String get deviceNotMeetRequirements => 'Vaša naprava ne izpolnjuje zahtev za transkripcijo na napravi.';

  @override
  String get transcriptionSlowerOnDevice => 'Transkripcija na napravi je lahko počasnejša na tej napravi.';

  @override
  String get computationallyIntensive => 'Transkripcija na napravi je računsko intenzivna.';

  @override
  String get batteryDrainSignificantly => 'Poraba baterije se bo significantly povečala.';

  @override
  String get audioProcessedLocally =>
      'Zvok se obdeluje lokalno. Deluje brez interneta, bolj zasebno, vendar porabi več baterije.';

  @override
  String get languageLabel => 'Jezik';

  @override
  String get modelLabel => 'Model';

  @override
  String get modelTooLargeWarning =>
      'Ta model je velik in lahko sesede aplikacijo ali se izvaja zelo počasi na mobilnih napravah.\n\nPriporočljivi so \"mali\" ali \"osnovni\" modeli.';

  @override
  String get nativeEngineNoDownload => 'Uporabljena bo nativna govorica naprave. Prenos modela ni potreben.';

  @override
  String modelReadyWithName(String model) {
    return 'Model je pripravljen ($model)';
  }

  @override
  String get reDownload => 'Ponovno prenesite';

  @override
  String downloadingModelProgress(String model, String received, String total) {
    return 'Prenašanje $model: $received / $total MB';
  }

  @override
  String preparingModel(String model) {
    return 'Pripravljanje $model…';
  }

  @override
  String downloadErrorWithMessage(String error) {
    return 'Napaka pri prenosu: $error';
  }

  @override
  String estimatedSizeWithValue(String size) {
    return 'Predvidena velikost: ~$size MB';
  }

  @override
  String availableSpaceWithValue(String space) {
    return 'Razpoložljiv prostor: $space';
  }

  @override
  String get omiTranscriptionOptimized =>
      'Prepis v živo v Omi je ustvarjen za pogovore v realnem času in označi, kdo je kaj rekel.';

  @override
  String get reset => 'Ponastavite';

  @override
  String get useTemplateFrom => 'Uporabite predlogo od';

  @override
  String get selectProviderTemplate => 'Izberite predlogo ponudnika…';

  @override
  String get quicklyPopulateResponse => 'Hitro izpolnite z znano obliko odgovora ponudnika';

  @override
  String get quicklyPopulateRequest => 'Hitro izpolnite z znano obliko zahtevka ponudnika';

  @override
  String get invalidJsonError => 'Neveljavna JSON';

  @override
  String downloadModelWithName(String model) {
    return 'Prenesite model ($model)';
  }

  @override
  String modelNameWithFile(String model) {
    return 'Model: $model';
  }

  @override
  String get device => 'Naprava';

  @override
  String get chatAssistantsTitle => 'Klepetalni asistenti';

  @override
  String get permissionReadConversations => 'Preberi pogovore';

  @override
  String get permissionReadMemories => 'Preberi spomine';

  @override
  String get permissionReadTasks => 'Preberi naloge';

  @override
  String get permissionCreateConversations => 'Ustvari pogovore';

  @override
  String get permissionCreateMemories => 'Ustvari spomine';

  @override
  String get permissionTypeAccess => 'Dostop';

  @override
  String get permissionTypeCreate => 'Ustvari';

  @override
  String get permissionTypeTrigger => 'Sprožilec';

  @override
  String get permissionDescReadConversations => 'Ta aplikacija ima dostop do vaših pogovorov.';

  @override
  String get permissionDescReadMemories => 'Ta aplikacija ima dostop do vaših spominov.';

  @override
  String get permissionDescReadTasks => 'Ta aplikacija ima dostop do vaših nalog.';

  @override
  String get permissionDescCreateConversations => 'Ta aplikacija lahko ustvari nove pogovore.';

  @override
  String get permissionDescCreateMemories => 'Ta aplikacija lahko ustvari nove spomine.';

  @override
  String get realtimeListening => 'Poslušanje v realnem času';

  @override
  String get setupCompleted => 'Dokončano';

  @override
  String get pleaseSelectRating => 'Prosim, izberite oceno';

  @override
  String get writeReviewOptional => 'Napišite oceno (neobvezno)';

  @override
  String get setupQuestionsIntro => 'Pomagajte nam izboljšati Omi z odgovori na nekaj vprašanj.  🫶 💜';

  @override
  String get setupQuestionProfession => '1. Kaj počneš?';

  @override
  String get setupQuestionUsage => '2. Kje nameravate uporabljati svoj Omi?';

  @override
  String get setupQuestionAge => '3. Kakšna je vaša starostna skupino?';

  @override
  String get setupAnswerAllQuestions => 'Niste odgovorili na vsa vprašanja! 🥺';

  @override
  String get setupSkipHelp => 'Preskoči, ne želim pomagati :C';

  @override
  String get professionEntrepreneur => 'Podjetnik';

  @override
  String get professionSoftwareEngineer => 'Inženir programske opreme';

  @override
  String get professionProductManager => 'Vodja proizvodov';

  @override
  String get professionExecutive => 'Direktor';

  @override
  String get professionSales => 'Prodaja';

  @override
  String get professionStudent => 'Študent';

  @override
  String get usageAtWork => 'Na delu';

  @override
  String get usageIrlEvents => 'Osebni dogodki';

  @override
  String get usageOnline => 'Spletno';

  @override
  String get usageSocialSettings => 'V družabnih nastavitvah';

  @override
  String get usageEverywhere => 'Povsod';

  @override
  String get customBackendUrlTitle => 'Prilagojeni URL hrbta';

  @override
  String get backendUrlLabel => 'URL hrbta';

  @override
  String get saveUrlButton => 'Shrani URL';

  @override
  String get enterBackendUrlError => 'Prosim, vnesite URL hrbta';

  @override
  String get urlMustEndWithSlashError => 'URL se mora končati z \"/\"';

  @override
  String get invalidUrlError => 'Prosim, vnesite veljaven URL';

  @override
  String get backendUrlSavedSuccess => 'URL hrbta je bil uspešno shranjen!';

  @override
  String get signInTitle => 'Prijava';

  @override
  String get signInButton => 'Prijava';

  @override
  String get enterEmailError => 'Prosim, vnesite svojo e-pošto';

  @override
  String get invalidEmailError => 'Prosim, vnesite veljavno e-pošto';

  @override
  String get enterPasswordError => 'Prosim, vnesite svojo geslo';

  @override
  String get passwordMinLengthError => 'Geslo mora biti dolgo najmanj 8 znakov';

  @override
  String get signInSuccess => 'Prijava uspešna!';

  @override
  String get alreadyHaveAccountLogin => 'Ste že registrirani? Prijavite se';

  @override
  String get emailLabel => 'E-pošta';

  @override
  String get passwordLabel => 'Geslo';

  @override
  String get createAccountTitle => 'Ustvari račun';

  @override
  String get nameLabel => 'Ime';

  @override
  String get repeatPasswordLabel => 'Ponovite geslo';

  @override
  String get signUpButton => 'Registracija';

  @override
  String get enterNameError => 'Prosim, vnesite svoje ime';

  @override
  String get passwordsDoNotMatch => 'Gesli se ne ujemata';

  @override
  String get signUpSuccess => 'Registracija uspešna!';

  @override
  String get loadingKnowledgeGraph => 'Nalagam grafikon znanja…';

  @override
  String get noKnowledgeGraphYet => 'Grafikon znanja še ni ustvarjen';

  @override
  String get buildingKnowledgeGraphFromMemories => 'Gradim vaš grafikon znanja iz spominov…';

  @override
  String get knowledgeGraphWillBuildAutomatically =>
      'Vaš grafikon znanja se bo samodejno gradil, ko boste ustvarjali nove spomine.';

  @override
  String get buildGraphButton => 'Zgradite grafikon';

  @override
  String get checkOutMyMemoryGraph => 'Oglejte si moj grafikon spominov!';

  @override
  String get getButton => 'Pridobi';

  @override
  String openingApp(String appName) {
    return 'Odpiram $appName…';
  }

  @override
  String get writeSomething => 'Napišite kaj';

  @override
  String get submitReply => 'Pošlji odgovor';

  @override
  String get editYourReply => 'Uredite svoj odgovor';

  @override
  String get replyToReview => 'Odgovori na oceno';

  @override
  String get rateAndReviewThisApp => 'Ocenite in preglejte to aplikacijo';

  @override
  String get noChangesInReview => 'Ni sprememb v oceni za posodobitev.';

  @override
  String get cantRateWithoutInternet => 'Aplikacije ni mogoče oceniti brez internetne povezave.';

  @override
  String get appAnalytics => 'Analitika aplikacije';

  @override
  String get learnMoreLink => 'več informacij';

  @override
  String get moneyEarned => 'Zasluženi denar';

  @override
  String get writeYourReply => 'Napišite svoj odgovor…';

  @override
  String get replySentSuccessfully => 'Odgovor je uspešno poslan';

  @override
  String failedToSendReply(String error) {
    return 'Napaka pri pošiljanju odgovora: $error';
  }

  @override
  String get send => 'Pošlji';

  @override
  String starFilter(int count) {
    return '$count zvezda';
  }

  @override
  String get noReviewsFound => 'Nobene ocene ni bilo najdeno';

  @override
  String get editReply => 'Uredi odgovor';

  @override
  String get reply => 'Odgovori';

  @override
  String starFilterLabel(int count) {
    return '$count zvezda';
  }

  @override
  String get sharePublicLink => 'Deli javno povezavo';

  @override
  String get connectedKnowledgeData => 'Povezani podatki znanja';

  @override
  String get enterName => 'Vnesite ime';

  @override
  String get goal => 'CILJ';

  @override
  String get tapToTrackThisGoal => 'Tapnite, da spremljate ta cilj';

  @override
  String get tapToSetAGoal => 'Tapnite, da nastavite cilj';

  @override
  String get processedConversations => 'Obdelani pogovori';

  @override
  String get updatedConversations => 'Posodobljeni pogovori';

  @override
  String get newConversations => 'Novi pogovori';

  @override
  String get summaryTemplate => 'Predloga povzetka';

  @override
  String get suggestedTemplates => 'Predlagane predloge';

  @override
  String get otherTemplates => 'Druge predloge';

  @override
  String get availableTemplates => 'Razpoložljive predloge';

  @override
  String get getCreative => 'Bodite ustvarjalni';

  @override
  String get defaultLabel => 'Privzeto';

  @override
  String get lastUsedLabel => 'Zadnja uporaba';

  @override
  String get setDefaultApp => 'Nastavite privzeto aplikacijo';

  @override
  String setDefaultAppContent(String appName) {
    return 'Nastavite $appName kot privzeto aplikacijo za povzemanje?\n\nTa aplikacija bo samodejno uporabljena za vse prihodnje povzetke pogovorov.';
  }

  @override
  String get setDefaultButton => 'Nastavi privzeto';

  @override
  String setAsDefaultSuccess(String appName) {
    return '$appName je nastavljena kot privzeta aplikacija za povzemanje';
  }

  @override
  String get createCustomTemplate => 'Ustvarite prilagojeno predlogo';

  @override
  String get allTemplates => 'Vse predloge';

  @override
  String failedToInstallApp(String appName) {
    return 'Napaka pri namestitvi $appName. Poskusite znova.';
  }

  @override
  String errorInstallingApp(String appName, String error) {
    return 'Napaka pri namestitvi $appName: $error';
  }

  @override
  String tagSpeaker(int speakerId) {
    return 'Označite govorца $speakerId';
  }

  @override
  String get personNameAlreadyExists => 'Oseba s tem imenom že obstaja.';

  @override
  String get selectYouFromList => 'Če se želite označiti, prosim izberite \"Vi\" s seznama.';

  @override
  String get enterPersonsName => 'Vnesite ime osebe';

  @override
  String get addPerson => 'Dodaj osebo';

  @override
  String tagOtherSegmentsFromSpeaker(int selected, int total) {
    return 'Označite druge segmente tega govorça ($selected/$total)';
  }

  @override
  String get tagOtherSegments => 'Označite druge segmente';

  @override
  String get managePeople => 'Upravljajte osebe';

  @override
  String get shareViaSms => 'Deli prek SMS-a';

  @override
  String get selectContactsToShareSummary => 'Izberite stike, s katerimi želite deliti povzetek pogovora';

  @override
  String get searchContactsHint => 'Iskanje stikov';

  @override
  String contactsSelectedCount(int count) {
    return '$count izbranih';
  }

  @override
  String get clearAllSelection => 'Počisti vse';

  @override
  String get selectContactsToShare => 'Izberite stike, s katerimi želite deliti';

  @override
  String shareWithContactCount(int count) {
    return 'Deli z $count stikom';
  }

  @override
  String shareWithContactsCount(int count) {
    return 'Deli z $count stiki';
  }

  @override
  String get contactsPermissionRequired => 'Dovoljena dostopa do stikov';

  @override
  String get contactsPermissionRequiredForSms => 'Dovoljenje dostopa do stikov je potrebno za deljenje prek SMS-a';

  @override
  String get grantContactsPermissionForSms => 'Prosim, dodelite dovoljenje dostopa do stikov, da delite prek SMS-a';

  @override
  String get noContactsWithPhoneNumbers => 'Nobenih stikov s telefonskimi številkami ni bilo najdeno';

  @override
  String get noContactsMatchSearch => 'Noben stik se ne ujema z iskanjem';

  @override
  String get failedToLoadContacts => 'Napaka pri nalaganju stikov';

  @override
  String get failedToPrepareConversationForSharing => 'Napaka pri pripravi pogovora za deljenje. Poskusite znova.';

  @override
  String get couldNotOpenSmsApp => 'SMS aplikacije ni bilo mogoče odpreti. Poskusite znova.';

  @override
  String heresWhatWeDiscussed(String link) {
    return 'Tukaj je, kaj smo pravkar razpravljali: $link';
  }

  @override
  String itemCopiedToClipboard(String item) {
    return '$item kopiran v odložišče';
  }

  @override
  String connectingToDeviceName(String deviceName) {
    return 'Povezovanje z $deviceName';
  }

  @override
  String connectToDeviceName(String deviceName) {
    return 'Povežite se z $deviceName';
  }

  @override
  String get recordingDetails => 'Podrobnosti snemanja';

  @override
  String get storageLocationSdCard => 'SD kartica';

  @override
  String get storageLocationLimitlessPendant => 'Limitless Pendant';

  @override
  String get storageLocationPhone => 'Telefon';

  @override
  String get storageLocationPhoneMemory => 'Telefon (spomin)';

  @override
  String storedOnDevice(String deviceName) {
    return 'Shranjeno na $deviceName';
  }

  @override
  String get transferring => 'Prenašanje…';

  @override
  String get transferRequired => 'Prenos je potreben';

  @override
  String get downloadingAudioFromSdCard => 'Prenašanje zvoka iz SD kartice vaše naprave';

  @override
  String get transferRequiredDescription =>
      'To snemanje je shranjeno na SD kartici vaše naprave. Prenesete ga na telefon, da ga lahko predvajate ali delite.';

  @override
  String get cancelTransfer => 'Prekliči prenos';

  @override
  String get transferToPhone => 'Prenesi na telefon';

  @override
  String get privateAndSecureOnDevice => 'Shranjeno v tem telefonu';

  @override
  String get recordingInfo => 'Informacije o snemanju';

  @override
  String get transferInProgress => 'Prenos v teku…';

  @override
  String get shareRecording => 'Deli Snemanje';

  @override
  String get deleteRecordingConfirmation => 'Tega ni mogoče razveljaviti.';

  @override
  String get recordingIdLabel => 'ID Snemanja';

  @override
  String get dateTimeLabel => 'Datum in Čas';

  @override
  String get durationLabel => 'Trajanje';

  @override
  String get audioFormatLabel => 'Format Zvoka';

  @override
  String get storageLocationLabel => 'Lokacija Shranjenja';

  @override
  String get estimatedSizeLabel => 'Ocenjena Velikost';

  @override
  String get deviceModelLabel => 'Model Naprave';

  @override
  String get deviceIdLabel => 'ID Naprave';

  @override
  String get statusLabel => 'Stanje';

  @override
  String get statusProcessed => 'Obdelano';

  @override
  String get statusUnprocessed => 'Neobdelano';

  @override
  String get transferCompleteMessage => 'Prenos je končan! Sedaj lahko predvajate to snemanje.';

  @override
  String transferFailedMessage(String error) {
    return 'Prenos ni uspel: $error';
  }

  @override
  String get transferCancelled => 'Prenos je preklican';

  @override
  String get bluetoothSyncEnabled => 'Bluetooth sinhronizacija je omogočena';

  @override
  String get bluetooth => 'Bluetooth';

  @override
  String get bleSpeed => '~30 KB/s prek BLE';

  @override
  String get bluetoothMethodDescription =>
      'Uporablja standardno Bluetooth Low Energy povezavo. Počasneje, vendar ne vpliva na vašo WiFi povezavo.';

  @override
  String get selected => 'Izbrano';

  @override
  String get selectOption => 'Izberi';

  @override
  String get lowBatteryAlertTitle => 'Opozorilo o Nizki Bateriji';

  @override
  String lowBatteryAlertBody(int level) {
    return 'Vaša baterija je na $level%. Čas je za polnjenje! 🔋';
  }

  @override
  String get batteryFullyChargedTitle => 'Omi je popolnoma napolnjen';

  @override
  String get batteryFullyChargedBody => 'Vaša naprava Omi je popolnoma napolnjena. Lahko jo odklopite!';

  @override
  String get deviceDisconnectedNotificationTitle => 'Vaša Naprava Omi je Odklopljena';

  @override
  String get deviceDisconnectedNotificationBody => 'Prosimo, ponovno se povežite, da nadaljujete z uporabo Omi.';

  @override
  String get firmwareUpdateAvailable => 'Posodobitev Vdelane Programske Opreme je Dostopna';

  @override
  String firmwareUpdateAvailableDescription(String version) {
    return 'Nova posodobitev vdelane programske opreme ($version) je dostopna za vaš naprav Omi. Ali želite posodobiti zdaj?';
  }

  @override
  String get later => 'Kasneje';

  @override
  String get appDeletedSuccessfully => 'Aplikacija je bila uspešno izbrisana';

  @override
  String get appDeleteFailed => 'Brisanje aplikacije ni uspelo. Prosimo, poskusite ponovno pozneje.';

  @override
  String get appVisibilityChangedSuccessfully =>
      'Vidnost aplikacije se je uspešno spremenila. Morda bo potrebnih nekaj minut, da se to odraži.';

  @override
  String get errorActivatingAppIntegration =>
      'Napaka pri aktivaciji aplikacije. Če je to integrativna aplikacija, se prepričajte, da je nastavitev končana.';

  @override
  String get errorUpdatingAppStatus => 'Prišlo je do napake pri posodabljanju statusa aplikacije.';

  @override
  String get calculatingETA => 'Izračunavanje…';

  @override
  String aboutMinutesRemaining(int minutes) {
    return 'Približno $minutes minut preostane';
  }

  @override
  String get aboutAMinuteRemaining => 'Približno minuta preostane';

  @override
  String get almostDone => 'Skoraj končano…';

  @override
  String get omiSays => 'Omi pravi';

  @override
  String get analyzingYourData => 'Analiza vaših podatkov…';

  @override
  String migratingToProtection(String level) {
    return 'Migracija na zaščito $level…';
  }

  @override
  String get noDataToMigrateFinalizing => 'Ni podatkov za migriranje. Zaključevanje…';

  @override
  String migratingItemsProgress(String itemType, int percentage) {
    return 'Migriranje $itemType… $percentage%';
  }

  @override
  String get allObjectsMigratedFinalizing => 'Vsi predmeti so migrirani. Zaključevanje…';

  @override
  String get migrationErrorOccurred => 'Med migracijo je prišlo do napake. Prosimo, poskusite ponovno.';

  @override
  String get migrationComplete => 'Migracija je končana!';

  @override
  String dataProtectedWithSettings(String level) {
    return 'Vaši podatki so zdaj zaščiteni z novimi $level nastavitvami.';
  }

  @override
  String get chatsLowercase => 'pogovori';

  @override
  String get dataLowercase => 'podatki';

  @override
  String get fallNotificationTitle => 'Avv';

  @override
  String get fallNotificationBody => 'Ali ste padli?';

  @override
  String get importantConversationTitle => 'Pomemben Pogovor';

  @override
  String get importantConversationBody => 'Pravkar ste imeli pomemben pogovor. Tapnite, da delite povzetek z drugimi.';

  @override
  String get templateName => 'Ime Predloge';

  @override
  String get templateNameHint => 'npr. Izluščevalnik nalog s sestankov';

  @override
  String get nameMustBeAtLeast3Characters => 'Ime mora biti dolgo najmanj 3 znake';

  @override
  String get conversationPromptHint =>
      'npr. Izluščite naloge, sprejete odločitve in ključne ugotovitve iz podanega pogovora.';

  @override
  String get pleaseEnterAppPrompt => 'Prosimo, vnesite nalogo za vašo aplikacijo';

  @override
  String get promptMustBeAtLeast10Characters => 'Naloga mora biti dolga najmanj 10 znakov';

  @override
  String get anyoneCanDiscoverTemplate => 'Kdor koli lahko odkrije vašo predlogo';

  @override
  String get onlyYouCanUseTemplate => 'Samo vi lahko uporabite to predlogo';

  @override
  String get generatingDescription => 'Ustvarjanje opisa…';

  @override
  String get creatingAppIcon => 'Ustvarjanje ikone aplikacije…';

  @override
  String get installingApp => 'Namestitev aplikacije…';

  @override
  String get appCreatedAndInstalled => 'Aplikacija je ustvarjena in nameščena!';

  @override
  String get appCreatedSuccessfully => 'Aplikacija je bila uspešno ustvarjena!';

  @override
  String get failedToCreateApp => 'Ustvarjanje aplikacije ni uspelo. Prosimo, poskusite ponovno.';

  @override
  String get addAppSelectCoreCapability =>
      'Prosimo, izberite eno dodatno temeljno sposobnost za vašo aplikacijo, da nadaljujete';

  @override
  String get addAppSelectPaymentPlan => 'Prosimo, izberite načrt plačila in vnesite ceno za vašo aplikacijo';

  @override
  String get addAppSelectCapability => 'Prosimo, izberite vsaj eno sposobnost za vašo aplikacijo';

  @override
  String get addAppSelectLogo => 'Prosimo, izberite logotip za vašo aplikacijo';

  @override
  String get addAppEnterChatPrompt => 'Prosimo, vnesite nalogo za klepet za vašo aplikacijo';

  @override
  String get addAppEnterConversationPrompt => 'Prosimo, vnesite nalogo za pogovor za vašo aplikacijo';

  @override
  String get addAppSelectTriggerEvent => 'Prosimo, izberite sprožilni dogodek za vašo aplikacijo';

  @override
  String get addAppEnterWebhookUrl => 'Prosimo, vnesite URL webhoka za vašo aplikacijo';

  @override
  String get addAppSelectCategory => 'Prosimo, izberite kategorijo za vašo aplikacijo';

  @override
  String get addAppFillRequiredFields => 'Prosimo, pravilno izpolnite vsa zahtevana polja';

  @override
  String get addAppUpdatedSuccess => 'Aplikacija je bila uspešno posodobljena 🚀';

  @override
  String get addAppUpdateFailed => 'Posodobljanje aplikacije ni uspelo. Prosimo, poskusite ponovno pozneje';

  @override
  String get addAppSubmittedSuccess => 'Aplikacija je bila uspešno poslana 🚀';

  @override
  String addAppErrorOpeningFilePicker(String message) {
    return 'Napaka pri odpiranju izbirnika datotek: $message';
  }

  @override
  String addAppErrorSelectingImage(String error) {
    return 'Napaka pri izbiri slike: $error';
  }

  @override
  String get addAppPhotosPermissionDenied =>
      'Dovoljenje za dostop do fotografij je zavrnjeno. Prosimo, dovolite dostop do fotografij, da izberete sliko';

  @override
  String get addAppErrorSelectingImageRetry => 'Napaka pri izbiri slike. Prosimo, poskusite ponovno.';

  @override
  String addAppErrorSelectingThumbnail(String error) {
    return 'Napaka pri izbiri sličice: $error';
  }

  @override
  String get addAppErrorSelectingThumbnailRetry => 'Napaka pri izbiri sličice. Prosimo, poskusite ponovno.';

  @override
  String get addAppCapabilityConflictWithPersona => 'Ostalih sposobnosti ni mogoče izbrati s osebnostjo';

  @override
  String get addAppPersonaConflictWithCapabilities => 'Osebnosti ni mogoče izbrati z drugimi sposobnostmi';

  @override
  String get paymentFailedToFetchCountries =>
      'Pridobivanje podprtih držav ni uspelo. Prosimo, poskusite ponovno pozneje.';

  @override
  String get paymentFailedToSetDefault =>
      'Nastavitev privzete metode plačila ni uspela. Prosimo, poskusite ponovno pozneje.';

  @override
  String get paymentFailedToSavePaypal => 'Shranjevanje podatkov PayPal ni uspelo. Prosimo, poskusite ponovno pozneje.';

  @override
  String get paypalEmailHint => 'nik@example.com';

  @override
  String get paypalMeLinkHint => 'paypal.me/nik';

  @override
  String get paymentMethodStripe => 'Stripe';

  @override
  String get paymentMethodPayPal => 'PayPal';

  @override
  String get paymentStatusActive => 'Aktivna';

  @override
  String get paymentStatusConnected => 'Povezana';

  @override
  String get paymentStatusNotConnected => 'Ni Povezana';

  @override
  String get paymentAppCost => 'Cena Aplikacije';

  @override
  String get paymentEnterValidAmount => 'Prosimo, vnesite veljaven znesek';

  @override
  String get paymentEnterAmountGreaterThanZero => 'Prosimo, vnesite znesek večji od 0';

  @override
  String get paymentPlan => 'Načrt Plačila';

  @override
  String get paymentNoneSelected => 'Nobena Ni Izbrana';

  @override
  String get aiGenPleaseEnterDescription => 'Prosimo, vnesite opis za vašo aplikacijo';

  @override
  String get aiGenCreatingAppIcon => 'Ustvarjanje ikone aplikacije…';

  @override
  String aiGenErrorOccurredWithDetails(String message) {
    return 'Prišlo je do napake: $message';
  }

  @override
  String get aiGenAppCreatedSuccessfully => 'Aplikacija je bila uspešno ustvarjena!';

  @override
  String get aiGenFailedToCreateApp => 'Ustvarjanje aplikacije ni uspelo';

  @override
  String get aiGenErrorWhileCreatingApp => 'Med ustvarjanjem aplikacije je prišlo do napake';

  @override
  String get aiGenFailedToGenerateApp => 'Ustvarjanje aplikacije ni uspelo. Prosimo, poskusite ponovno.';

  @override
  String get aiGenFailedToRegenerateIcon => 'Ponovno ustvarjanje ikone ni uspelo';

  @override
  String get aiGenPleaseGenerateAppFirst => 'Prosimo, najprej ustvarite aplikacijo';

  @override
  String get nextButton => 'Naprej';

  @override
  String get connectOmiDevice => 'Povežite Napravo Omi';

  @override
  String planSwitchingDescriptionWithTitle(String title) {
    return 'Svoj Neomejeni načrt spreminjate v $title.';
  }

  @override
  String get planUpgradeScheduledMessage =>
      'Nadgradnja je zakazana! Vaš mesečni načrt se nadaljuje do konca vašega obračunskega obdobja, nato pa se samodejno spremeni na letni.';

  @override
  String get couldNotSchedulePlanChange => 'Spremembe načrta ni bilo mogoče zakazati. Prosimo, poskusite ponovno.';

  @override
  String get subscriptionReactivatedDefault =>
      'Vaša naročnina je bila ponovno aktivirana! Brez doplačila zdaj - zaračunani boste ob koncu vašega trenutnega obdobja.';

  @override
  String get subscriptionSuccessfulCharged => 'Naročnina je uspešna! Za novo obračunsko obdobje ste bili zaračunani.';

  @override
  String get couldNotProcessSubscription => 'Naročnine ni bilo mogoče obdelati. Prosimo, poskusite ponovno.';

  @override
  String get couldNotLaunchUpgradePage => 'Strani za nadgradnjo ni bilo mogoče zagnati. Prosimo, poskusite ponovno.';

  @override
  String get transcriptionJsonPlaceholder => 'Sem prilepite vašo JSON konfiguracijsko datoteko…';

  @override
  String get transcriptionSourceOmi => 'Omi';

  @override
  String get pricePlaceholder => '0.00';

  @override
  String importErrorOpeningFilePicker(String message) {
    return 'Napaka pri odpiranju izbirnika datotek: $message';
  }

  @override
  String importErrorGeneric(String error) {
    return 'Napaka: $error';
  }

  @override
  String get mergeConversationsSuccessTitle => 'Pogovori so bili uspešno Zusammenfasst';

  @override
  String mergeConversationsSuccessBody(int count) {
    return '$count pogovorov je bilo uspešno zbivanja';
  }

  @override
  String get actionItemReminderTitle => 'Opomnik Omi';

  @override
  String deviceDisconnectedTitle(String deviceName) {
    return '$deviceName je Odklopljena';
  }

  @override
  String deviceDisconnectedBody(String deviceName) {
    return 'Prosimo, ponovno se povežite, da nadaljujete z uporabo $deviceName.';
  }

  @override
  String get onboardingSignIn => 'Prijava';

  @override
  String get onboardingYourName => 'Vaše Ime';

  @override
  String get onboardingLanguage => 'Jezik';

  @override
  String get onboardingPermissions => 'Dovoljenja';

  @override
  String get onboardingComplete => 'Končaj';

  @override
  String get onboardingWelcomeToOmi => 'Dobrodošli v Omi';

  @override
  String get onboardingTellUsAboutYourself => 'Povejte nam o sebi';

  @override
  String get onboardingYoureAllSet => 'Vse ste pripravljeni';

  @override
  String get searchTranscriptOrSummary => 'Poišči prepis ali povzetek';

  @override
  String get appNotAvailable => 'Ojej! Izgleda, da aplikacija, ki jo iščete, ni dostopna.';

  @override
  String get failedToConnectTodoist => 'Povezava s Todoist ni uspela';

  @override
  String get failedToConnectAsana => 'Povezava s Asana ni uspela';

  @override
  String get failedToConnectGoogleTasks => 'Povezava s Google Tasks ni uspela';

  @override
  String get failedToConnectClickUp => 'Povezava s ClickUp ni uspela';

  @override
  String failedToConnectServiceWithError(String serviceName, String error) {
    return 'Povezava s $serviceName ni uspela: $error';
  }

  @override
  String get successfullyConnectedTodoist => 'Uspešno povezani s Todoist!';

  @override
  String get failedToConnectTodoistRetry => 'Povezava s Todoist ni uspela. Prosimo, poskusite ponovno.';

  @override
  String get successfullyConnectedAsana => 'Uspešno povezani s Asana!';

  @override
  String get failedToConnectAsanaRetry => 'Povezava s Asana ni uspela. Prosimo, poskusite ponovno.';

  @override
  String get successfullyConnectedGoogleTasks => 'Uspešno povezani s Google Tasks!';

  @override
  String get failedToConnectGoogleTasksRetry => 'Povezava s Google Tasks ni uspela. Prosimo, poskusite ponovno.';

  @override
  String get successfullyConnectedClickUp => 'Uspešno povezani s ClickUp!';

  @override
  String get failedToConnectClickUpRetry => 'Povezava s ClickUp ni uspela. Prosimo, poskusite ponovno.';

  @override
  String get successfullyConnectedNotion => 'Uspešno povezani s Notion!';

  @override
  String get failedToRefreshNotionStatus => 'Osveževanje stanja Notion povezave ni uspelo.';

  @override
  String get successfullyConnectedGoogle => 'Uspešno povezani s Google!';

  @override
  String get failedToRefreshGoogleStatus => 'Osveževanje stanja Google povezave ni uspelo.';

  @override
  String get successfullyConnectedWhoop => 'Uspešno povezani s Whoop!';

  @override
  String get failedToRefreshWhoopStatus => 'Osveževanje stanja Whoop povezave ni uspelo.';

  @override
  String get successfullyConnectedGitHub => 'Uspešno povezani s GitHub!';

  @override
  String get failedToRefreshGitHubStatus => 'Osveževanje stanja GitHub povezave ni uspelo.';

  @override
  String get authFailedToSignInWithGoogle => 'Prijava s Google ni uspela, prosimo, poskusite ponovno.';

  @override
  String get authenticationFailed => 'Avtentifikacija ni uspela. Prosimo, poskusite ponovno.';

  @override
  String get authFailedToSignInWithApple => 'Prijava s Apple ni uspela, prosimo, poskusite ponovno.';

  @override
  String get authAppleSignInFailedUseGoogle => 'Prijava z Applom ni uspela. Poskusite znova ali nadaljujte z Googlom.';

  @override
  String get authFailedToRetrieveToken => 'Pridobivanje Firebase žetona ni uspelo, prosimo, poskusite ponovno.';

  @override
  String get authUnexpectedErrorFirebase =>
      'Nepričakana napaka pri prijavi, napaka Firebase, prosimo, poskusite ponovno.';

  @override
  String get authUnexpectedError => 'Nepričakana napaka pri prijavi, prosimo, poskusite ponovno';

  @override
  String get accountSignInMethods => 'Načini prijave';

  @override
  String get accountAddSignInMethod => 'Dodaj način prijave';

  @override
  String get accountAddSignInMethodDetails =>
      'Dodajte način prijave v ta račun Omi. Vaš paket, posnetki in integracije ostanejo v tem računu.';

  @override
  String get accountSignInConflictTitle => 'Ta način prijave pripada drugemu računu';

  @override
  String get accountSignInConflictDetails =>
      'Še vedno ste v tem računu. Vsak račun Omi obdrži svoj paket, posnetke in integracije.';

  @override
  String get accountSignInMethodAdded => 'Način prijave je dodan';

  @override
  String get authFailedToLinkGoogle => 'Povezovanje s Google ni uspelo, prosimo, poskusite ponovno.';

  @override
  String get authFailedToLinkApple => 'Povezovanje s Apple ni uspelo, prosimo, poskusite ponovno.';

  @override
  String get onboardingBluetoothRequired => 'Dovoljenječe za Bluetooth je potrebno za povezavo z napravo.';

  @override
  String get onboardingBluetoothDeniedSystemPrefs =>
      'Dovoljenječe za Bluetooth je zavrnjeno. Prosimo, dovolite dostop v Sistemskih Preferencah.';

  @override
  String onboardingBluetoothStatusCheckPrefs(String status) {
    return 'Stanje dovoljenja za Bluetooth: $status. Prosimo, preverite Sistemske Preference.';
  }

  @override
  String onboardingFailedCheckBluetooth(String error) {
    return 'Preverjanje dovoljenja za Bluetooth ni uspelo: $error';
  }

  @override
  String get onboardingNotificationDeniedSystemPrefs =>
      'Dovoljenječe za Obvestila je zavrnjeno. Prosimo, dovolite dostop v Sistemskih Preferencah.';

  @override
  String get onboardingNotificationDeniedNotifications =>
      'Dovoljenječe za Obvestila je zavrnjeno. Prosimo, dovolite dostop v Sistemskih Preferencah > Obvestila.';

  @override
  String onboardingNotificationStatusCheckPrefs(String status) {
    return 'Stanje dovoljenja za Obvestila: $status. Prosimo, preverite Sistemske Preference.';
  }

  @override
  String onboardingFailedCheckNotification(String error) {
    return 'Preverjanje dovoljenja za Obvestila ni uspelo: $error';
  }

  @override
  String get onboardingLocationGrantInSettings =>
      'Prosimo, dovolite dovoljenječe za lokacijo v Nastavitve > Zasebnost in Varnost > Storitve Lokacije';

  @override
  String get onboardingMicrophoneRequired => 'Dovoljenječe za Mikrofon je potrebno za snemanje.';

  @override
  String get onboardingMicrophoneDenied =>
      'Dovoljenječe za Mikrofon je zavrnjeno. Prosimo, dovolite dostop v Sistemskih Preferencah > Zasebnost in Varnost > Mikrofon.';

  @override
  String onboardingMicrophoneStatusCheckPrefs(String status) {
    return 'Stanje dovoljenja za Mikrofon: $status. Prosimo, preverite Sistemske Preference.';
  }

  @override
  String onboardingFailedCheckMicrophone(String error) {
    return 'Preverjanje dovoljenja za Mikrofon ni uspelo: $error';
  }

  @override
  String get onboardingScreenCaptureRequired =>
      'Dovoljenječe za Zajem Zaslona je potrebno za snemanje sistemskega zvoka.';

  @override
  String get onboardingScreenCaptureDenied =>
      'Dovoljenječe za Zajem Zaslona je zavrnjeno. Prosimo, dovolite dostop v Sistemskih Preferencah > Zasebnost in Varnost > Snemanje Zaslona.';

  @override
  String onboardingScreenCaptureStatusCheckPrefs(String status) {
    return 'Stanje dovoljenja za Zajem Zaslona: $status. Prosimo, preverite Sistemske Preference.';
  }

  @override
  String onboardingFailedCheckScreenCapture(String error) {
    return 'Preverjanje dovoljenja za Zajem Zaslona ni uspelo: $error';
  }

  @override
  String get onboardingAccessibilityRequired =>
      'Dovoljenječe za Dostopnost je potrebno za zaznavanje brskalniških sestankov.';

  @override
  String onboardingAccessibilityStatusCheckPrefs(String status) {
    return 'Stanje dovoljenja za Dostopnost: $status. Prosimo, preverite Sistemske Preference.';
  }

  @override
  String onboardingFailedCheckAccessibility(String error) {
    return 'Preverjanje dovoljenja za Dostopnost ni uspelo: $error';
  }

  @override
  String get msgCameraNotAvailable => 'Prikaz Kamere ni dostopen na tej platformi';

  @override
  String get msgCameraPermissionDenied => 'Dovoljenječe za Kamero je zavrnjeno. Prosimo, dovolite dostop do kamere';

  @override
  String msgCameraAccessError(String error) {
    return 'Napaka pri dostopu do kamere: $error';
  }

  @override
  String get msgPhotoError => 'Napaka pri zajemu slike. Prosimo, poskusite ponovno.';

  @override
  String get msgMaxImagesLimit => 'Izberete lahko samo do 4 slike';

  @override
  String msgFilePickerError(String error) {
    return 'Napaka pri odpiranju izbirnika datotek: $error';
  }

  @override
  String msgSelectImagesError(String error) {
    return 'Napaka pri izbiri slik: $error';
  }

  @override
  String get msgPhotosPermissionDenied =>
      'Dovoljenječe za Fotografije je zavrnjeno. Prosimo, dovolite dostop do fotografij, da izberete slike';

  @override
  String get msgSelectImagesGenericError => 'Napaka pri izbiri slik. Prosimo, poskusite ponovno.';

  @override
  String get msgMaxFilesLimit => 'Izberete lahko samo do 4 datotek';

  @override
  String msgSelectFilesError(String error) {
    return 'Napaka pri izbiri datotek: $error';
  }

  @override
  String get msgSelectFilesGenericError => 'Napaka pri izbiri datotek. Prosimo, poskusite ponovno.';

  @override
  String get msgUploadFileFailed => 'Nalaganje datoteke ni uspelo, prosimo, poskusite ponovno pozneje';

  @override
  String get msgReadingMemories => 'Branje vaših spominov…';

  @override
  String get msgLearningMemories => 'Učenje iz vaših spominov…';

  @override
  String get msgUploadAttachedFileFailed => 'Nalaganje priložene datoteke ni uspelo.';

  @override
  String captureRecordingError(String error) {
    return 'Med snemanjem je prišlo do napake: $error';
  }

  @override
  String captureRecordingStoppedDisplayIssue(String reason) {
    return 'Snemanje je zaustavljeno: $reason. Morda boste morali ponovno povezati zunanje zaslone ali ponovno zagnati snemanje.';
  }

  @override
  String get captureMicrophonePermissionRequired => 'Potrebno je dovoljenječe za Mikrofon';

  @override
  String get captureMicrophonePermissionInSystemPreferences =>
      'Dodelite dovoljenječe za Mikrofon v Sistemskih Preferencah';

  @override
  String get captureScreenRecordingPermissionRequired => 'Potrebno je dovoljenječe za Snemanje Zaslona';

  @override
  String get captureDisplayDetectionFailed => 'Zaznava zaslona ni uspela. Snemanje je zaustavljeno.';

  @override
  String get devModeInvalidAudioBytesWebhookUrl => 'Neveljaven URL webohoka za Zvočne Bajte';

  @override
  String get devModeInvalidRealtimeTranscriptWebhookUrl => 'Neveljaven URL webohoka za Prepis v Realnem Času';

  @override
  String get devModeInvalidConversationCreatedWebhookUrl => 'Neveljaven URL webohoka za Ustvari Pogovor';

  @override
  String get devModeInvalidDaySummaryWebhookUrl => 'Neveljaven URL webohoka za Povzetek Dneva';

  @override
  String get devModeSettingsSaved => 'Nastavitve so shranjene!';

  @override
  String get voiceFailedToTranscribe => 'Prepis zvoka ni uspel';

  @override
  String get pdfTranscriptExport => 'Izvoz Prepisа';

  @override
  String get pdfConversationExport => 'Izvoz Pogovora';

  @override
  String pdfTitleLabel(String title) {
    return 'Naslov: $title';
  }

  @override
  String get conversationNewIndicator => 'Novo';

  @override
  String conversationPhotosCount(int count) {
    return '$count fotografij';
  }

  @override
  String get mergingStatus => 'Zbivanje…';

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
    return '$count ura';
  }

  @override
  String timeHoursPlural(int count) {
    return '$count ur';
  }

  @override
  String timeHoursAndMins(int hours, int mins) {
    return '$hours ur $mins min';
  }

  @override
  String timeDaySingular(int count) {
    return '$count dan';
  }

  @override
  String timeDaysPlural(int count) {
    return '$count dni';
  }

  @override
  String timeDaysAndHours(int days, int hours) {
    return '$days dni $hours ur';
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
  String get moveToFolder => 'Premakni v Mapo';

  @override
  String get noFoldersAvailable => 'Nobena mapa ni dostopna';

  @override
  String get newFolder => 'Nova Mapa';

  @override
  String get color => 'Barva';

  @override
  String get waitingForDevice => 'Čakanje na napravo…';

  @override
  String get saySomething => 'Povejte kaj…';

  @override
  String get initialisingSystemAudio => 'Inicijalizacija Sistemskega Zvoka';

  @override
  String get stopRecording => 'Ustavi Snemanje';

  @override
  String get continueRecording => 'Nadaljuj Snemanje';

  @override
  String get initialisingRecorder => 'Inicijalizacija Snemalnika';

  @override
  String get pauseRecording => 'Pauzira Snemanje';

  @override
  String get resumeRecording => 'Nadaljuj Snemanje';

  @override
  String get noDailyRecapsYet => 'Še ni dnevnih povzetkov';

  @override
  String get dailyRecapsDescription => 'Vaši dnevni povzetki se bodo pojavili tukaj, ko bodo ustvarjeni';

  @override
  String largeTimeGapDetected(String gap) {
    return 'Zaznana velika časovna vrzel ($gap)';
  }

  @override
  String largeTimeGapsDetected(String gaps) {
    return 'Zaznane velike časovne vrzeli ($gaps)';
  }

  @override
  String get appleHealthNotAvailable => 'Apple Health ni dostopen na tej napravi';

  @override
  String get downloadAudio => 'Preznesi Zvok';

  @override
  String get audioDownloadSuccess => 'Zvok je bil uspešno presnesen';

  @override
  String get audioDownloadFailed => 'Presnos zvoka ni uspel';

  @override
  String get downloadingAudio => 'Presnos zvoka…';

  @override
  String get shareAudio => 'Deli Zvok';

  @override
  String get preparingAudio => 'Priprava Zvoka';

  @override
  String get gettingAudioFiles => 'Pridobivanje zvočnih datotek…';

  @override
  String get downloadingAudioProgress => 'Presnos Zvoka';

  @override
  String get processingAudio => 'Obdelava Zvoka';

  @override
  String get combiningAudioFiles => 'Kombiniranje zvočnih datotek…';

  @override
  String get audioReady => 'Zvok je Pripravljen';

  @override
  String get openingShareSheet => 'Odpiranje lista za delovanje…';

  @override
  String get audioShareFailed => 'Delovanje Ni Uspelo';

  @override
  String get dailyRecaps => 'Dnevni Povzetki';

  @override
  String get removeFilter => 'Odstrani Filter';

  @override
  String get categoryConversationAnalysis => 'Analiza Pogovora';

  @override
  String get categoryHealth => 'Zdravje';

  @override
  String get categoryEducation => 'Izobraževanje';

  @override
  String get categoryCommunication => 'Komunikacija';

  @override
  String get categoryEmotionalSupport => 'Čustvena Podpora';

  @override
  String get categoryProductivity => 'Produktivnost';

  @override
  String get categoryEntertainment => 'Zabava';

  @override
  String get categoryFinancial => 'Finančno';

  @override
  String get categoryTravel => 'Potovanja';

  @override
  String get categorySafety => 'Varnost';

  @override
  String get categoryShopping => 'Nakupovanje';

  @override
  String get categorySocial => 'Socialno';

  @override
  String get categoryNews => 'Novice';

  @override
  String get categoryUtilities => 'Utilities';

  @override
  String get categoryOther => 'Drugo';

  @override
  String get capabilityChat => 'Klepet';

  @override
  String get capabilityConversations => 'Pogovori';

  @override
  String get capabilityExternalIntegration => 'Zunanja Integracija';

  @override
  String get capabilityNotification => 'Obvestilo';

  @override
  String get triggerAudioBytes => 'Zvočni Bajti';

  @override
  String get triggerConversationCreation => 'Ustvarjanje Pogovora';

  @override
  String get triggerTranscriptProcessed => 'Prepis je Obdelan';

  @override
  String get actionCreateConversations => 'Ustvari pogovore';

  @override
  String get actionCreateMemories => 'Ustvari spominе';

  @override
  String get actionReadConversations => 'Preberi pogovore';

  @override
  String get actionReadMemories => 'Preberi spomine';

  @override
  String get actionReadTasks => 'Preberi naloge';

  @override
  String get scopeUserName => 'Ime Uporabnika';

  @override
  String get scopeUserFacts => 'Dejstva o Uporabniku';

  @override
  String get scopeUserConversations => 'Pogovori Uporabnika';

  @override
  String get scopeUserChat => 'Klepet Uporabnika';

  @override
  String get capabilitySummary => 'Povzetek';

  @override
  String get capabilityFeatured => 'Predstavljene';

  @override
  String get capabilityTasks => 'Naloge';

  @override
  String get capabilityIntegrations => 'Integracije';

  @override
  String get categoryProductivityLifestyle => 'Produktivnost in Način Življenja';

  @override
  String get categorySocialEntertainment => 'Socialno in Zabava';

  @override
  String get categoryProductivityTools => 'Produktivnost in Orodja';

  @override
  String get categoryPersonalWellness => 'Osebno in stil';

  @override
  String get rating => 'Ocena';

  @override
  String get categories => 'Kategorije';

  @override
  String get sortBy => 'Razvrsti po';

  @override
  String get highestRating => 'Najvišja ocena';

  @override
  String get lowestRating => 'Najnižja ocena';

  @override
  String get resetFilters => 'Ponastavi filtre';

  @override
  String get applyFilters => 'Uporabi filtre';

  @override
  String get mostInstalls => 'Največ namestitev';

  @override
  String get couldNotOpenUrl => 'Spletne povezave ni bilo mogoče odpreti. Poskusi znova.';

  @override
  String get newTask => 'Nova opravila';

  @override
  String get viewAll => 'Prikaži vse';

  @override
  String get expand => 'Razširi';

  @override
  String get addTask => 'Dodaj opravilo';

  @override
  String get addMcpServer => 'Dodaj MCP strežnik';

  @override
  String get connectExternalAiTools => 'Poveži zunanje AI orodja';

  @override
  String get mcpServerUrl => 'URL MCP strežnika';

  @override
  String mcpServerConnected(int count) {
    return '$count orodja uspešno povezana';
  }

  @override
  String get mcpSignInNeeded => 'Za to povezavo je potrebna nova prijava.';

  @override
  String get mcpConnectionFailed => 'Napaka pri povezavi na MCP strežnik';

  @override
  String get authorizingMcpServer => 'Preverjam …';

  @override
  String get whereDidYouHearAboutOmi => 'Kako si spoznal Omi?';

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
  String get friendWordOfMouth => 'Prijatelj';

  @override
  String get otherSource => 'Drugo';

  @override
  String get pleaseSpecify => 'Prosimo, pojasni';

  @override
  String get event => 'Dogodek';

  @override
  String get coworker => 'Sodelavec';

  @override
  String get linkedIn => 'LinkedIn';

  @override
  String get appStore => 'App Store';

  @override
  String get googleSearch => 'Google iskanje';

  @override
  String get audioPlaybackUnavailable => 'Avdio datoteka ni dostopna za predvajanje';

  @override
  String get audioPlaybackFailed => 'Avdio ni bilo mogoče predvajati. Datoteka je morda pokvarjena ali manjka.';

  @override
  String get connectionGuide => 'Vodnik za povezovanje';

  @override
  String get iveDoneThis => 'To sem storil';

  @override
  String get pairNewDevice => 'Poveži novo napravo';

  @override
  String get dontSeeYourDevice => 'Ne vidiš svoje naprave?';

  @override
  String get reportAnIssue => 'Prijavi težavo';

  @override
  String get pairingTitleOmi => 'Vključi Omi';

  @override
  String get pairingDescOmi =>
      'Pritisnite gumb in ga držite, dokler Omi ne zavibrira. Rdeča lučka pomeni, da je naprava vklopljena in pripravljena za seznanitev.';

  @override
  String get pairingTitleOmiDevkit => 'Postavi Omi DevKit v način pariranja';

  @override
  String get pairingDescOmiDevkit =>
      'Pritisni gumb enkrat, da ga vključiš. LED bo migal vijolično, ko je v načinu pariranja.';

  @override
  String get pairingTitleOmiGlass => 'Vključi Omi Glass';

  @override
  String get pairingDescOmiGlass => 'Vključi z drženjem bočnega gumba 3 sekunde.';

  @override
  String get pairingTitlePlaudNote => 'Postavi Plaud Note v način pariranja';

  @override
  String get pairingDescPlaudNote =>
      'Drži in pritisni bočni gumb 2 sekundi. Rdeči LED bo migal, ko je pripravljena za pariranje.';

  @override
  String get pairingTitleBee => 'Postavi Bee v način pariranja';

  @override
  String get pairingDescBee => 'Pritisni gumb 5-krat neprekinjeno. Luč bo začela migati modro in zeleno.';

  @override
  String get pairingTitleLimitless => 'Postavi Limitless v način pariranja';

  @override
  String get pairingDescLimitless =>
      'Ko je vidna kakšna luč, pritisni enkrat, nato pa drži, dokler naprava ne pokaže rožnate luči, nato spusti.';

  @override
  String get pairingTitleFriendPendant => 'Postavi Friend Pendant v način pariranja';

  @override
  String get pairingDescFriendPendant =>
      'Pritisni gumb na obesku, da ga vključiš. Avtomatsko bo vstopil v način pariranja.';

  @override
  String get pairingTitleFieldy => 'Postavi Fieldy v način pariranja';

  @override
  String get pairingDescFieldy => 'Drži in pritisni napravo, dokler se ne pojavi luč, da jo vključiš.';

  @override
  String get pairingTitleAppleWatch => 'Poveži Apple Watch';

  @override
  String get pairingDescAppleWatch => 'Namesti in odpri Omi aplikacijo na Apple Watch, nato v aplikaciji tapni Poveži.';

  @override
  String get pairingTitleNeoOne => 'Postavi Neo One v način pariranja';

  @override
  String get pairingDescNeoOne =>
      'Drži in pritisni gumb za napajanje, dokler LED ne začne migati. Naprava bo vidna za odkrivanje.';

  @override
  String get downloadingFromDevice => 'Prenašam z naprave';

  @override
  String get reconnectingToInternet => 'Ponovno se povezujem z internetom …';

  @override
  String uploadingToCloud(int current, int total) {
    return 'Nalagam $current od $total';
  }

  @override
  String get processingOnServer => 'Obdelava na strežniku …';

  @override
  String processingOnServerProgress(int current, int total) {
    return 'Obdelava … $current/$total odsekov';
  }

  @override
  String get processedStatus => 'Obdelano';

  @override
  String get corruptedStatus => 'Poškodovano';

  @override
  String nPending(int count) {
    return '$count čakajočih';
  }

  @override
  String nProcessed(int count) {
    return '$count obdelanih';
  }

  @override
  String get synced => 'Sinhronizirano';

  @override
  String get noPendingRecordings => 'Ni čakajočih posnetkov';

  @override
  String get noProcessedRecordings => 'Še ni obdelanih posnetkov';

  @override
  String get pending => 'Čakajoče';

  @override
  String whatsNewInVersion(String version) {
    return 'Kaj je novega v $version';
  }

  @override
  String get addToYourTaskList => 'Dodaj na svoj seznam opravil?';

  @override
  String get failedToCreateShareLink => 'Napaka pri ustvarjanju povezave za deljenje';

  @override
  String get deleteGoal => 'Izbriši cilj';

  @override
  String get deviceUpToDate => 'Tvoja naprava je posodobljena';

  @override
  String get wifiConfiguration => 'Konfiguracija WiFi';

  @override
  String get wifiConfigurationSubtitle =>
      'Vneseuvoje WiFi poverilnice, da bo naprava mogla prenesti vdelano programsko opremo.';

  @override
  String get networkNameSsid => 'Ime omrežja (SSID)';

  @override
  String get enterWifiNetworkName => 'Vneseime WiFi omrežja';

  @override
  String get enterWifiPassword => 'Vnesi geslo WiFi';

  @override
  String get appIconLabel => 'Ikona aplikacije';

  @override
  String get onboardingWhatIKnowAboutYouTitle => 'Tukaj je, kaj vem o tebi';

  @override
  String get onboardingWhatIKnowAboutYouDescription => 'Ta zemljevid se posodablja, ko se Omi uči iz tvojih pogovorov.';

  @override
  String get apiEnvironment => 'API okolje';

  @override
  String get production => 'Produkcija';

  @override
  String get staging => 'Testiranje';

  @override
  String get switchRequiresRestart => 'Preklapljanje zahteva ponovno zagon aplikacije';

  @override
  String get switchApiConfirmTitle => 'Preklopi API okolje';

  @override
  String switchApiConfirmBody(String environment) {
    return 'Preklopi na $environment? Aplikacijo bo treba zapreti in znova odpreti, da se spremembe uveljavijo.';
  }

  @override
  String get switchAndRestart => 'Preklopi';

  @override
  String get stagingDisclaimer =>
      'Testiranje je lahko polno napak, zmogljivost je nestabilna, podatki pa se lahko izgubijo. Uporabi samo za preskušanje.';

  @override
  String get apiEnvSavedRestartRequired => 'Shranjeno. Zatvori in ponovno odpri aplikacijo, da se uporabijo spremembe.';

  @override
  String get shared => 'Deljeno';

  @override
  String get onlyYouCanSeeConversation => 'Samo ti lahko vidiš ta pogovor';

  @override
  String get anyoneWithLinkCanView => 'Kdor koli s povezavo ga lahko vidi';

  @override
  String get tasksCleanTodayTitle => 'Počisti današnja opravila?';

  @override
  String get tasksCleanTodayMessage => 'To bo zgolj odstranilo rok';

  @override
  String get tasksOverdue => 'Zamujeno';

  @override
  String get phoneCallsWithOmi => 'Telefonski klici z Omi';

  @override
  String get phoneCallsSubtitle => 'Kliči z živim prepisovanjem';

  @override
  String get phoneSetupStep1Title => 'Preveri svojo telefonsko številko';

  @override
  String get phoneSetupStep1Subtitle => 'Pokličemo te, da potrdimo, da je tvoja';

  @override
  String get phoneSetupStep2Title => 'Vnesi verifikacijsko kodo';

  @override
  String get phoneSetupStep2Subtitle => 'Kratka koda, ki jo vneseš med klicem';

  @override
  String get phoneSetupStep3Title => 'Začni kličati svoje stike';

  @override
  String get phoneSetupStep3Subtitle => 'Z vgrajenim živim prepisovanjem';

  @override
  String get phoneGetStarted => 'Začni';

  @override
  String get callRecordingConsentDisclaimer => 'Snemanje klicev je morda treba odobriti v tvoji državi';

  @override
  String get enterYourNumber => 'Vnesi svojo številko';

  @override
  String get phoneNumberCallerIdHint => 'Po preverjanju postane ta podana tvoj ID klicatelja';

  @override
  String get phoneNumberHint => 'Telefonska številka';

  @override
  String get failedToStartVerification => 'Napaka pri zagonu preverjanja';

  @override
  String get phoneContinue => 'Naprej';

  @override
  String get verifyYourNumber => 'Preveri svojo številko';

  @override
  String get answerTheCallFrom => 'Odgovori klicu od';

  @override
  String get onTheCallEnterThisCode => 'Med klicem vnesi to kodo';

  @override
  String get followTheVoiceInstructions => 'Sledi glasovnim navodilom';

  @override
  String get statusCalling => 'Kličem …';

  @override
  String get statusCallInProgress => 'Klic je v teku';

  @override
  String get statusVerifiedLabel => 'Preverjeno';

  @override
  String get statusCallMissed => 'Klic je bil zameškan';

  @override
  String get statusTimedOut => 'Čas je potekel';

  @override
  String get phoneTryAgain => 'Poskusi znova';

  @override
  String get phonePageTitle => 'Telefon';

  @override
  String get phoneContactsTab => 'Stiki';

  @override
  String get phoneKeypadTab => 'Tipkovnica';

  @override
  String get grantContactsAccess => 'Odobri dostop do tvojih stikov';

  @override
  String get phoneAllow => 'Odobri';

  @override
  String get phoneSearchHint => 'Iskanje';

  @override
  String get phoneNoContactsFound => 'Stiki niso bili najdeni';

  @override
  String get phoneEnterNumber => 'Vnesi številko';

  @override
  String get failedToStartCall => 'Napaka pri zagonu klica';

  @override
  String get callStateConnecting => 'Povezujem …';

  @override
  String get callStateRinging => 'Zvoni …';

  @override
  String get callStateEnded => 'Klic je končan';

  @override
  String get callStateFailed => 'Klic je spodletel';

  @override
  String get transcriptPlaceholder => 'Prepis se bo pojavil tukaj …';

  @override
  String get phoneUnmute => 'Omogući zvok';

  @override
  String get phoneMute => 'Utišaj';

  @override
  String get phoneSpeaker => 'Zvočnik';

  @override
  String get phoneEndCall => 'Konec';

  @override
  String get phoneCallSettingsTitle => 'Nastavitve telefonskih klicev';

  @override
  String get showPhoneCallButtonTitle => 'Pokaži gumb za klic';

  @override
  String get showPhoneCallButtonDesc => 'Prikaži gumb za telefonski klic na domačem zaslonu';

  @override
  String get yourVerifiedNumbers => 'Tvoje preverjene številke';

  @override
  String get verifiedNumbersDescription => 'Ko nekoga pokličeš, bo videl to številko na svojem telefonu';

  @override
  String get noVerifiedNumbers => 'Nima preverjenih številk';

  @override
  String deletePhoneNumberConfirm(String phoneNumber) {
    return 'Izbriši $phoneNumber?';
  }

  @override
  String get deletePhoneNumberWarning => 'Ponovno bo treba preverjati, da bi kličal';

  @override
  String get phoneDeleteButton => 'Izbriši';

  @override
  String verifiedMinutesAgo(int minutes) {
    return 'Preverjeno pred ${minutes}m';
  }

  @override
  String verifiedHoursAgo(int hours) {
    return 'Preverjeno pred ${hours}h';
  }

  @override
  String verifiedDaysAgo(int days) {
    return 'Preverjeno pred ${days}d';
  }

  @override
  String verifiedOnDate(String date) {
    return 'Preverjeno dne $date';
  }

  @override
  String get verifiedFallback => 'Preverjeno';

  @override
  String get callAlreadyInProgress => 'Klic je že v teku';

  @override
  String get failedToGetCallToken => 'Napaka pri pridobitvi žetona za klic. Najprej preveri svojo telefonsko številko.';

  @override
  String get failedToInitializeCallService => 'Napaka pri inicializaciji storitve klicev';

  @override
  String get speakerLabelYou => 'Ti';

  @override
  String get speakerLabelUnknown => 'Neznano';

  @override
  String get showDailyScoreOnHomepage => 'Prikaži dnevno oceno na domači strani';

  @override
  String get showTasksOnHomepage => 'Prikaži opravila na domači strani';

  @override
  String get phoneCallsUnlimitedOnly => 'Telefonski klici prek Omi';

  @override
  String get phoneCallsUpsellSubtitle =>
      'Kliči prek Omi in prejmi živo prepisovanje, samodejne povzetke in več. Na voljo izključno za naročnike načrta Unlimited.';

  @override
  String get phoneCallsUpsellFeature1 => 'Živo prepisovanje vsakega klica';

  @override
  String get phoneCallsUpsellFeature2 => 'Samodejni povzetki klicev in naloge';

  @override
  String get phoneCallsUpsellFeature3 => 'Prejemniki vidijo tvojo pravo številko, ne naključno';

  @override
  String get phoneCallsUpgradeButton => 'Nadgradi na Unlimited';

  @override
  String get phoneCallsMaybeLater => 'Mogoče kasneje';

  @override
  String get deleteSynced => 'Izbriši sinhronizirano';

  @override
  String get deletePending => 'Izbriši čakajoče';

  @override
  String get deleteAll => 'Izbriši vse';

  @override
  String nFiles(int count) {
    return '$count posnetkov';
  }

  @override
  String get manageStorage => 'Upravljaj shramba';

  @override
  String get phoneKeypad => 'Tipkovnica';

  @override
  String get phoneHideKeypad => 'Skrij tipkovnico';

  @override
  String get fairUsePolicy => 'Poštena raba';

  @override
  String get fairUseLoadError => 'Napaka pri nalaganju statusa poštene rabe. Prosimo poskusi znova.';

  @override
  String get fairUseStatusNormal => 'Tvoja poraba je v normalnih mejah.';

  @override
  String get fairUseStageNormal => 'Normalno';

  @override
  String get fairUseStageWarning => 'Opozorilo';

  @override
  String get fairUseStageThrottle => 'Omejeno';

  @override
  String get fairUseStageRestrict => 'Omejeno';

  @override
  String get fairUseSpeechUsage => 'Poraba govora';

  @override
  String get fairUseToday => 'Danes';

  @override
  String get fairUse3Day => '3-dnevni rolling';

  @override
  String get fairUseWeekly => 'Tedenski rolling';

  @override
  String get fairUseAboutTitle => 'O pošteni rabi';

  @override
  String get fairUseAboutBody =>
      'Omi je zasnovan za osebne pogovore, sestanke in žive interakcije. Poraba se meri po času govorjenja, ne po času povezave. Če je vaša poraba precej nad običajno osebno rabo, boste najprej prejeli opozorilo. Nadaljnja intenzivna raba lahko upočasni ali omeji transkripcijo.';

  @override
  String fairUseCaseRefCopied(String caseRef) {
    return '$caseRef kopiran';
  }

  @override
  String get fairUseDailyTranscription => 'Dnevno prepisovanje';

  @override
  String fairUseBudgetUsed(String used, String limit) {
    return '${used}m / ${limit}m';
  }

  @override
  String get fairUseBudgetExhausted => 'Dosežena dnevna meja prepisovanja';

  @override
  String fairUseBudgetResetsAt(String time) {
    return 'Ponastavi ob $time';
  }

  @override
  String get transcriptionPaused => 'Snemam, ponovno se povezujem';

  @override
  String get transcriptionPausedReconnecting => 'Še vedno snemam — ponovno se povezujem s prepisovanjem …';

  @override
  String fairUseBannerStatus(String status) {
    return 'Poštena raba: $status';
  }

  @override
  String get improveConnectionTitle => 'Izboljšaj povezavo';

  @override
  String get improveConnectionContent =>
      'Izboljšali smo, kako se Omi ostane povezana z tvojo napravo. Če želiš to aktivirati, pojdi na stran Podatki naprave, tapni \"Prekini napravo\" in nato ponovno poveži svojo napravo.';

  @override
  String get improveConnectionAction => 'Razumem';

  @override
  String clockSkewWarning(int minutes) {
    return 'Ura na tvoji napravi je napačna za ~$minutes min. Preveridatum in čas.';
  }

  @override
  String get omisStorage => 'Omi-jeva shramba';

  @override
  String get phoneStorage => 'Shramba telefona';

  @override
  String get cloudStorage => 'Oblačna shramba';

  @override
  String get howSyncingWorks => 'Kako sinhronizacija deluje';

  @override
  String get noSyncedRecordings => 'Še ni sinhronizirano';

  @override
  String get recordingsSyncAutomatically => 'Posnetki se sinhronizirajo samodejno — ne potrebuješ ničesar početi.';

  @override
  String get filesDownloadedUploadedNextTime => 'Datoteke, ki so že prejete, bodo naložene naslednjič.';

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
  String get tapToView => 'Tapni za prikaz';

  @override
  String get syncFailed => 'Sinhronizacija je spodletela';

  @override
  String get keepSyncing => 'Nadaljuj s sinhronizacijo';

  @override
  String get cancelSyncQuestion => 'Prekini sinhronizacijo?';

  @override
  String get phoneStorageDesc =>
      'Ko se Omi znova poveži, se posnetki avtomatično prenesejo na tvoj telefon kot začasno skladišče, preden se naložijo.';

  @override
  String get cloudStorageDesc =>
      'Ko se naložijo, so tvoji posnetki obdelani in prepisani. Pogovori bodo na voljo v minuti.';

  @override
  String get tipKeepPhoneNearby => 'Drži svoj telefon blizu za hitrejšo sinhronizacijo';

  @override
  String get tipStableInternet => 'Stabilno interneto hitrejše nalaganje v oblak';

  @override
  String get tipAutoSync => 'Posnetki se sinhronizirajo samodejno';

  @override
  String get storageSection => 'Shramba';

  @override
  String get permissions => 'Dovoljenja';

  @override
  String get permissionEnabled => 'Omogočeno';

  @override
  String get permissionEnable => 'Omogoči';

  @override
  String get permissionsPageDescription =>
      'Omi to uporablja za povezavo z vašo napravo, snemanje zvoka, delovanje v ozadju, pošiljanje opomnikov in beleženje, kje so potekali pogovori.';

  @override
  String get permissionsRequiredDescription =>
      'Omi potrebuje nekaj dovoljenj za pravilno delovanje. Prosimo, da jih odobriš, da nadaljuješ.';

  @override
  String get permissionsSetupTitle => 'Pridobi najboljšo izkušnjo';

  @override
  String get permissionsChangeAnytime => 'Ta dovoljenja lahko kadarkoli spremenišv Nastavitve > Dovoljenja';

  @override
  String get location => 'Lokacija';

  @override
  String get microphone => 'Mikrofon';

  @override
  String get whyAreYouCanceling => 'Zakaj prekinjam?';

  @override
  String get cancelReasonSubtitle => 'Ali nam lahko povieš, zakaj odharjaš?';

  @override
  String get cancelReasonTooExpensive => 'Premalo';

  @override
  String get cancelReasonNotUsing => 'Nimam dovolj';

  @override
  String get cancelReasonMissingFeatures => 'Manjkajo značilnosti';

  @override
  String get cancelReasonAudioQuality => 'Kakovost avdija/prepisovanja';

  @override
  String get cancelReasonBatteryDrain => 'Skrbi glede polnjenja baterije';

  @override
  String get cancelReasonFoundAlternative => 'Našel sem alternativo';

  @override
  String get cancelReasonOther => 'Drugo';

  @override
  String get tellUsMore => 'Povej nam več (izbirno)';

  @override
  String get cancelReasonDetailHint => 'Cenimo vsak povratni odgovor …';

  @override
  String get justAMoment => 'Počakaj malo';

  @override
  String get cancelConsequencesSubtitle => 'Toplo priporočamo, da raziščeš druge možnosti namesto preklica.';

  @override
  String cancelBillingPeriodInfo(String date) {
    return 'Tvoj načrt bo ostal aktiven do $date. Nato boš premeščen na brezplačno različico z omejenimi možnostmi.';
  }

  @override
  String cancelTrialNotice(String date) {
    return 'Vaše brezplačno preizkusno obdobje traja do $date. Do takrat ne plačate ničesar.';
  }

  @override
  String get keepMyTrial => 'Obdrži preizkus';

  @override
  String get ifYouCancel => 'Če prekličeš:';

  @override
  String get cancelConsequenceNoAccess => 'Prepis v oblaku je omejen na mesečne ure brezplačnega paketa.';

  @override
  String get cancelConsequenceBattery => 'Po brezplačnih urah v oblaku lahko prepisujete na podprtem telefonu.';

  @override
  String get cancelConsequenceSpeakers => 'Ne more prepoznati drugih ljudi po glasu.';

  @override
  String get confirmAndCancel => 'Potrdi in prekliči';

  @override
  String get cancelConsequencePhoneCalls => 'Ni živega prepisovanja telefonskih klicev';

  @override
  String get feedbackTitleTooExpensive => 'Kakšna cena bi ti ustrezala?';

  @override
  String get feedbackTitleMissingFeatures => 'Katere značilnosti ti manjkajo?';

  @override
  String get feedbackTitleAudioQuality => 'Kakšne težave si izkusil?';

  @override
  String get feedbackTitleBatteryDrain => 'Povej nam o težavah z baterijo';

  @override
  String get feedbackTitleFoundAlternative => 'Na kaj se prebavljaš?';

  @override
  String get feedbackTitleNotUsing => 'Kaj bi te spodbudilo, da bi več uporabljal Omi?';

  @override
  String get feedbackSubtitleTooExpensive => 'Tvoj povratni odgovor nam pomaga najti pravo ravnovesje.';

  @override
  String get feedbackSubtitleMissingFeatures => 'Vedno gradimo — to nam pomaga pri prioritizaciji.';

  @override
  String get feedbackSubtitleAudioQuality => 'Rad bi razumel, kaj je šlo narobe.';

  @override
  String get feedbackSubtitleBatteryDrain => 'To pomaga našemu strojniškemu timu pri izboljšavah.';

  @override
  String get feedbackSubtitleFoundAlternative => 'Rad bi izvedel, kaj te je pritegnilo.';

  @override
  String get feedbackSubtitleNotUsing => 'Želimo narediti Omi bolj uporabnega zate.';

  @override
  String get deviceDiagnostics => 'Diagnostika naprave';

  @override
  String get signalStrength => 'Moč signala';

  @override
  String get connectionUptime => 'Čas delovanja';

  @override
  String get reconnections => 'Ponovno povezave';

  @override
  String get disconnectHistory => 'Zgodovina prekinjenih povezav';

  @override
  String get noDisconnectsRecorded => 'Ni zabeleženih prekinjenih povezav';

  @override
  String get diagnostics => 'Diagnostika';

  @override
  String get waitingForData => 'Čakam na podatke …';

  @override
  String get liveRssiOverTime => 'Živo RSSI v času';

  @override
  String get noRssiDataYet => 'Še nima podatkov RSSI';

  @override
  String get collectingData => 'Zbiram podatke …';

  @override
  String get cleanDisconnect => 'Čista prekinitev';

  @override
  String get connectionTimeout => 'Časovna omejitev povezave';

  @override
  String get remoteDeviceTerminated => 'Oddaljena naprava je prekinjena';

  @override
  String get pairedToAnotherPhone => 'Povezano z drugim telefonom';

  @override
  String get linkKeyMismatch => 'Neusklajenost ključa povezave';

  @override
  String get connectionFailed => 'Napaka pri povezavi';

  @override
  String get appClosed => 'Aplikacija je zaprta';

  @override
  String get manualDisconnect => 'Ročna prekinitev';

  @override
  String lastNEvents(int count) {
    return 'Zadnji $count dogodkov';
  }

  @override
  String get signal => 'Signal';

  @override
  String get battery => 'Baterija';

  @override
  String get excellent => 'Odličen';

  @override
  String get good => 'Dobro';

  @override
  String get fair => 'Pošteno';

  @override
  String get weak => 'Šibko';

  @override
  String gattError(String code) {
    return 'Napaka GATT ($code)';
  }

  @override
  String get batteryHistory => 'Baterija';

  @override
  String get noBatteryDataYet => 'Še ni podatkov o bateriji';

  @override
  String get day => 'Dan';

  @override
  String get week => 'Teden';

  @override
  String get rollbackToStableFirmware => 'Povrni na stabilno vdelano programsko opremo';

  @override
  String get rollbackConfirmTitle => 'Povrni vdelano programsko opremo?';

  @override
  String rollbackConfirmMessage(String version) {
    return 'To bo zamenjalo tvojo trenutno vdelano programsko opremo z najnovejšo stabilno različico ($version). Naprava se bo ponovno zagnala po posodobitvi.';
  }

  @override
  String get stableFirmware => 'Stabilna vdelana programska oprema';

  @override
  String get fetchingStableFirmware => 'Pridobivam najnovejšo stabilno vdelano programsko opremo …';

  @override
  String get noStableFirmwareFound =>
      'Ni bilo mogoče najti stabilne različice vdelane programske opreme za tvojo napravo.';

  @override
  String get installStableFirmware => 'Namesti stabilno vdelano programsko opremo';

  @override
  String get alreadyOnStableFirmware => 'Že si na najnovejši stabilni različici.';

  @override
  String audioSavedLocally(String duration) {
    return '$duration avdija shranjenega lokalno';
  }

  @override
  String uploadingAudioForTranscription(String duration) {
    return 'Nalaganje zvoka v dolžini $duration za prepis…';
  }

  @override
  String audioUploadRetrying(String duration) {
    return 'Ponovni poskus nalaganja… zvok v dolžini $duration je shranjen v vašem telefonu';
  }

  @override
  String audioUploadFailedTapRetry(String duration) {
    return 'Nalaganje ni uspelo — zvok v dolžini $duration je shranjen v vašem telefonu. Tapnite za ponovni poskus.';
  }

  @override
  String audioUploadFailedKeptLocal(String duration) {
    return 'Nalaganje ni uspelo — zvok v dolžini $duration je shranjen v vašem telefonu.';
  }

  @override
  String get listeningTranscriptWillAppear => 'Poslušam… tukaj se bo prikazal prepis.';

  @override
  String get recordingOfflineTranscriptWillCatchUp =>
      'Snemanje brez povezave — prepis bo dohitel, ko boste spet na spletu.';

  @override
  String get transcriptionUnavailableRecordingSaved =>
      'Prepis ni na voljo — snemanje se nadaljuje in vaš zvok se shranjuje.';

  @override
  String get captureNoAudioFromPendant => 'Ni zvoka iz obeska';

  @override
  String get capturing => 'Zajemanje';

  @override
  String get capturingPhotos => 'Zajemanje fotografij';

  @override
  String get willSyncAutomatically => 'se bo samodejno sinhroniziral';

  @override
  String get enableLocationTitle => 'Omogoči lokacijo';

  @override
  String get enableLocationDescription => 'Dovoljenje za lokacijo je potrebno za iskanje bližnjih Bluetooth naprav.';

  @override
  String get voiceRecordingFound => 'Posnetek je bil najden';

  @override
  String get transcriptionConnecting => 'Povezujem prepisovanje …';

  @override
  String get transcriptionReconnecting => 'Ponovno se povezujem s prepisovanjem …';

  @override
  String get transcriptionUnavailable => 'Prepisovanje ni na voljo';

  @override
  String get audioOutput => 'Avdio izhod';

  @override
  String get firmwareWarningTitle => 'Pomembno: Preberite pred posodobitvijo';

  @override
  String get firmwareFormatWarning =>
      'Ta vdelana programska oprema bo formatirala kartico SD. Pred nadgradnjo se prepričajte, da so vsi podatki brez povezave sinhronizirani.\n\nČe po namestitvi te različice vidite utripajočo rdečo lučko, ne skrbite. Preprosto povežite napravo z aplikacijo in morala bi postati modra. Rdeča lučka pomeni, da ura naprave še ni bila sinhronizirana.';

  @override
  String get continueAnyway => 'Nadaljuj';

  @override
  String get tasksClearCompleted => 'Počisti dokončane';

  @override
  String get tasksSelectAll => 'Izberi vse';

  @override
  String tasksDeleteSelected(int count) {
    return 'Izbriši $count nalogo(e)';
  }

  @override
  String get tasksMarkComplete => 'Označeno kot dokončano';

  @override
  String get appleHealthManageNote =>
      'Omi dostopa do Apple Health prek Applovega ogrodja HealthKit. Dostop lahko kadar koli prekličete v nastavitvah iOS.';

  @override
  String get appleHealthConnectCta => 'Poveži z Apple Health';

  @override
  String get appleHealthDisconnectCta => 'Prekini povezavo z Apple Health';

  @override
  String get appleHealthConnectedBadge => 'Povezano';

  @override
  String get appleHealthFeatureChatTitle => 'Pogovarjajte se o svojem zdravju';

  @override
  String get appleHealthFeatureChatDesc => 'Vprašajte Omi o vaših korakih, spanju, srčnem utripu in treningih.';

  @override
  String get appleHealthFeatureReadOnlyTitle => 'Dostop samo za branje';

  @override
  String get appleHealthFeatureReadOnlyDesc => 'Omi nikoli ne piše v Apple Health in ne spreminja vaših podatkov.';

  @override
  String get appleHealthFeatureSecureTitle => 'Varna sinhronizacija';

  @override
  String get appleHealthFeatureSecureDesc => 'Vaši podatki Apple Health se zasebno sinhronizirajo z računom Omi.';

  @override
  String get appleHealthDeniedTitle => 'Dostop do Apple Health zavrnjen';

  @override
  String get appleHealthDeniedBody =>
      'Omi nima dovoljenja za branje vaših podatkov Apple Health. Omogočite ga v Nastavitvah iOS → Zasebnost in varnost → Health → Omi.';

  @override
  String get deleteFlowReasonTitle => 'Zakaj odhajate?';

  @override
  String get deleteFlowReasonSubtitle => 'Vaše povratne informacije nam pomagajo izboljšati Omi za vse.';

  @override
  String get deleteReasonPrivacy => 'Skrbi glede zasebnosti';

  @override
  String get deleteReasonNotUsing => 'Ne uporabljam dovolj pogosto';

  @override
  String get deleteReasonMissingFeatures => 'Manjkajo funkcije, ki jih potrebujem';

  @override
  String get deleteReasonTechnicalIssues => 'Preveč tehničnih težav';

  @override
  String get deleteReasonFoundAlternative => 'Uporabljam nekaj drugega';

  @override
  String get deleteReasonTakingBreak => 'Samo si vzamem premor';

  @override
  String get deleteReasonOther => 'Drugo';

  @override
  String get deletePauseInsteadTitle => 'Začasno ustavite Omi namesto izbrisa?';

  @override
  String get deletePauseInsteadSubtitle => 'Ustavite snemanje in obdržite vse. Vrnite se kadar koli.';

  @override
  String get deletePauseRecordingLine => 'Snemanje se bo ustavilo. Med vašo odsotnostjo se ne bo zajemalo nič novega.';

  @override
  String get deletePauseKeepLine => 'Vaši spomini, pogovori in aplikacije ostanejo nespremenjeni.';

  @override
  String get deletePauseReturnLine =>
      'Ostanete prijavljeni. Snemanje lahko kadar koli nadaljujete. Vaša naročnina ostane nespremenjena.';

  @override
  String get pauseOmiButton => 'Začasno ustavi Omi';

  @override
  String get continueDeletingButton => 'Nadaljuj brisanje';

  @override
  String get deleteFlowFeedbackTitle => 'Povejte nam več';

  @override
  String get deleteFlowFeedbackSubtitle => 'Kaj bi povzročilo, da bi Omi deloval za vas?';

  @override
  String get deleteFlowFeedbackHint => 'Neobvezno — vaše misli nam pomagajo zgraditi boljši izdelek.';

  @override
  String get deleteFlowConfirmTitle => 'Želite izbrisati svoj račun?';

  @override
  String get deleteFlowConfirmSubtitle => 'Tega ni mogoče razveljaviti, niti s pomočjo podpore.';

  @override
  String get deleteConsequenceSubscription => 'Kakršna koli aktivna naročnina bo preklicana.';

  @override
  String get deleteConsequenceNoRecovery => 'Vašega računa ni mogoče obnoviti — niti s strani podpore.';

  @override
  String deletePendingRecordingsWarning(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Še vedno se obdeluje $count posnetkov. Če jih zdaj izbrišete, jih boste izgubili.',
      one: 'Še vedno se obdeluje 1 posnetek. Če ga zdaj izbrišete, ga boste izgubili.',
    );
    return '$_temp0';
  }

  @override
  String deleteGracePeriodNotice(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: 'Za obnovitev računa se znova prijavite v $days dneh.',
      one: 'Za obnovitev računa se znova prijavite v 1 dnevu.',
    );
    return '$_temp0';
  }

  @override
  String get deleteTypeToConfirm => 'Vnesite DELETE za potrditev';

  @override
  String get deleteConfirmationWord => 'DELETE';

  @override
  String get deleteAccountPermanently => 'Trajno izbriši račun';

  @override
  String get keepMyAccount => 'Obdrži moj račun';

  @override
  String get deleteAccountFailed => 'Vašega računa ni bilo mogoče izbrisati. Poskusite znova.';

  @override
  String get planUpdate => 'Posodobitev načrta';

  @override
  String get upgradeYourPlan => 'Nadgradite svoj načrt';

  @override
  String get youAreOnAPaidPlan => 'Imate plačljiv načrt.';

  @override
  String get chatTitle => 'Klepet';

  @override
  String get chatMessages => 'sporočil';

  @override
  String get unlimitedChatThisMonth => 'Neomejeno število sporočil ta mesec';

  @override
  String chatUsedOfLimitCompute(String used, String limit) {
    return '$used od $limit proračuna porabljeno';
  }

  @override
  String chatUsedOfLimitMessages(String used, String limit) {
    return '$used od $limit sporočil porabljenih ta mesec';
  }

  @override
  String chatUsageProgress(String used, String limit) {
    return '$used / $limit porabljeno';
  }

  @override
  String get chatLimitReachedUpgrade => 'Dosežena omejitev klepeta. Nadgradite za več sporočil.';

  @override
  String get chatLimitReachedTitle => 'Dosežena omejitev klepeta';

  @override
  String chatUsageDescription(String used, String limitDisplay, String plan) {
    return 'Porabili ste $used od $limitDisplay na načrtu $plan.';
  }

  @override
  String resetsInDays(int count) {
    return 'Ponastavitev čez $count dni';
  }

  @override
  String resetsInHours(int count) {
    return 'Ponastavitev čez $count ur';
  }

  @override
  String get resetsSoon => 'Kmalu se ponastavi';

  @override
  String get upgradePlan => 'Nadgradi načrt';

  @override
  String get billingMonthly => 'Mesečno';

  @override
  String get billingYearly => 'Letno';

  @override
  String savePercent(int percent) {
    return 'Prihranite ~$percent%';
  }

  @override
  String get popular => 'Priljubljeno';

  @override
  String get currentPlan => 'Trenutni';

  @override
  String neoSubtitle(int count) {
    return '$count vprašanj na mesec';
  }

  @override
  String operatorSubtitle(int count) {
    return '$count vprašanj na mesec';
  }

  @override
  String chatUsageCost(String used, String limit) {
    return 'Klepet: $used / $limit porabljeno ta mesec';
  }

  @override
  String chatUsageCostNoLimit(String used) {
    return 'Klepet: $used porabljeno ta mesec';
  }

  @override
  String chatUsageMessages(String used, String limit) {
    return 'Klepet: $used / $limit sporočil ta mesec';
  }

  @override
  String chatUsageMessagesNoLimit(String used) {
    return 'Klepet: $used sporočil ta mesec';
  }

  @override
  String get chatQuotaSubtitle => 'AI chat messages used with Omi this month.';

  @override
  String get chatQuotaExceededReply =>
      'Dosegli ste svojo mesečno omejitev. Nadgradite, da nadaljujete pogovor z Omi brez omejitev.';

  @override
  String get voiceResponseAudio => 'Preberi odgovor Omi na glas';

  @override
  String get voiceResponseMode => 'Glasovni odgovor';

  @override
  String get voiceResponseModeTitle => 'Kdaj prebrati odgovore';

  @override
  String get voiceResponseOff => 'Izklop';

  @override
  String get voiceResponseHeadphonesOnly => 'Samo slušalke';

  @override
  String get voiceResponseAlways => 'Vedno';

  @override
  String get agreeAndContinue => 'Strinjam se in nadaljuj';

  @override
  String get startVoiceRecording => 'Začni glasovno snemanje';

  @override
  String get startCallRecording => 'Začni snemanje klica';

  @override
  String get mindMap => 'Mind Map';

  @override
  String get voiceMode => 'Glasovni način';

  @override
  String get quickActionAskOmi => 'Vprašajte Omi karkoli';

  @override
  String get record => 'Posnemi';

  @override
  String get stop => 'Ustavi';

  @override
  String get recordWithPhoneMic => 'Snemaj s telefonskim mikrofonom';

  @override
  String get recordWithPhoneMicSubtitle => 'Snemanje in prepisovanje z mikrofonom tega telefona';

  @override
  String get phoneCall => 'Telefonski klic';

  @override
  String get phoneCallSubtitle => 'Posnemite klic s prepisom v živo';

  @override
  String get searchActionItems => 'Iskanje nalog';

  @override
  String get selectActionItems => 'Izberi več';

  @override
  String chooseExportDestination(int count) {
    return 'Izvozi $count element(ov) v…';
  }

  @override
  String get bulkExportInProgress => 'Izvažanje…';

  @override
  String bulkExportSuccess(int count, String platform) {
    return 'Izvoženo $count v $platform';
  }

  @override
  String bulkExportPartial(int success, int total, String platform) {
    return 'Izvoženo $success od $total v $platform';
  }

  @override
  String get showCompletedTasks => 'Prikaži dokončane';

  @override
  String get hideCompletedTasks => 'Skrij dokončane';

  @override
  String get selectAllTasksMenu => 'Izberi vse';

  @override
  String get connectTaskAppToExport => 'Povežite aplikacijo za naloge v Nastavitvah za izvoz';

  @override
  String get connectAction => 'Poveži';

  @override
  String get deselectAllTasksMenu => 'Prekliči izbor vseh';

  @override
  String get bulkExportAlreadyExported => 'Vse izbrane naloge so že izvožene';

  @override
  String get bulkDeleteFailed => 'Nalog ni bilo mogoče izbrisati. Poskusite znova.';

  @override
  String get deleteRecap => 'Izbriši povzetek';

  @override
  String get deleteRecapConfirmTitle => 'Izbrišem ta povzetek?';

  @override
  String get deleteRecapConfirmBody =>
      'Ta povzetek bo trajno odstranjen. Izvirni pogovori tega dne ostanejo nespremenjeni.';

  @override
  String get deleteRecapAction => 'Izbriši';

  @override
  String get recapDeletedSnackbar => 'Povzetek izbrisan';

  @override
  String get recapDeleteFailed => 'Povzetka ni bilo mogoče izbrisati. Poskusite znova pozneje.';

  @override
  String get syncStatusBackedUp => 'Varnostno kopirano';

  @override
  String get syncStatusBackingUp => 'Sinhronizacija…';

  @override
  String get syncStatusWaiting => 'Čaka na sinhronizacijo';

  @override
  String get syncStatusAutoUploadOff => 'Samodejno nalaganje izklopljeno';

  @override
  String get autoUploadOffCustomStt =>
      'Samodejno nalaganje je izklopljeno, ker uporabljate svojega ponudnika prepisa. »Sinhroniziraj« pošlje te posnetke v Omi.';

  @override
  String get autoUploadOffAutoSync =>
      'Samodejno nalaganje je izklopljeno, ker je možnost »Samodejna sinhronizacija« izklopljena. »Sinhroniziraj« pošlje te posnetke v Omi.';

  @override
  String get syncStatusRetrying => 'Obdelava ni uspela — vnovični poskus';

  @override
  String get syncStatusFailed => 'Nalaganje ni uspelo';

  @override
  String get syncStatusFileUnavailable => 'Datoteka ni na voljo';

  @override
  String get noRecordingsYet => 'Še ni posnetkov';

  @override
  String get syncInProgress => 'Sinhronizacija poteka';

  @override
  String get syncStatusUploaded => 'Naloženo · obdelava v Omi';

  @override
  String get deleteWhileProcessingTitle => 'Še poteka obdelava';

  @override
  String get deleteWhileProcessingMessage =>
      'Ta posnetek je že naložen in ga Omi obdeluje. Brisanje tukaj odstrani kopijo v telefonu. Če obdelava ne uspe, Omi ne bo mogel znova poskusiti iz tega telefona.';

  @override
  String get syncCardAllBackedUp => 'Vsi posnetki sinhronizirani';

  @override
  String syncCardReadyCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count posnetkov pripravljenih za sinhronizacijo',
      few: '$count posnetki pripravljeni za sinhronizacijo',
      two: '$count posnetka pripravljena za sinhronizacijo',
      one: '1 posnetek pripravljen za sinhronizacijo',
    );
    return '$_temp0';
  }

  @override
  String get syncCardProcessing => 'Obdelava v Omi…';

  @override
  String get syncCardWaitingInternet => 'Čakanje na internet';

  @override
  String syncCardNeedsAttention(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count posnetkov potrebuje pozornost',
      few: '$count posnetki potrebujejo pozornost',
      two: '$count posnetka potrebujeta pozornost',
      one: '$count posnetek potrebuje pozornost',
    );
    return '$_temp0';
  }

  @override
  String get syncFlowIntro =>
      'Posnetki se prenesejo iz vaše naprave v ta telefon in shranijo lokalno, nato pa naložijo na strežnik Omi, kjer se prepišejo in pretvorijo v pogovore.';

  @override
  String get syncStepUpload => 'Sinhronizacija';

  @override
  String get syncStepUploadDesc => 'Vaš posnetek se pošlje na Omijev strežnik';

  @override
  String get syncStepProcess => 'Prepis';

  @override
  String get syncStepProcessDesc => 'Omi spremeni zvok v pogovor';

  @override
  String get syncStepBackedUp => 'Pogovor pripravljen';

  @override
  String get syncStepBackedUpDesc => 'Najdeš ga pod Pogovori';

  @override
  String get syncFailureFootnote => 'Če obdelava ne uspe, se posnetek samodejno ponovi pri naslednji sinhronizaciji.';

  @override
  String get syncStatusConversationCreated => 'Pogovor ustvarjen';

  @override
  String get syncCardUploadingTitle => 'Nalaganje v Omi';

  @override
  String get syncCardDownloadingTitle => 'Prenašanje iz vaše naprave';

  @override
  String syncCardDownloadPercent(int percent) {
    return '$percent%';
  }

  @override
  String syncCardDownloadPercentSpeed(int percent, String speed) {
    return '$percent% · $speed KB/s';
  }

  @override
  String get syncStatusOnDevice => 'V vaši napravi';

  @override
  String get syncStatusDownloadingFromDevice => 'Prenašanje iz vaše naprave';

  @override
  String get noSyncedRecordingsYet => 'Sinhroniziranih posnetkov še ni';

  @override
  String get morePaymentMethodsComingSoon => 'Kmalu več načinov plačila';

  @override
  String get syncProcessingBackgroundHint => 'To se nadaljuje v ozadju — ta zaslon lahko zapustite.';

  @override
  String get syncCardRateLimited => 'Dosežena je meja poštene uporabe — sinhronizacija se bo samodejno nadaljevala';

  @override
  String get syncCardThrottlePaused => 'Sinhronizacija je za kratek čas ustavljena — samodejno se bo nadaljevala';

  @override
  String get syncCardBackendBusy => 'Nalaganje je za zdaj zaustavljeno';

  @override
  String get syncCardPausedOnPhone => 'Vaš zvok je shranjen v tem telefonu.';

  @override
  String get unableToDetermineFirmwareVersion => 'Trenutne različice vdelane programske opreme ni mogoče določiti';

  @override
  String get applyCodeToCurrentPlan => 'Uporabi za trenutni paket';

  @override
  String get monthlyProCodeOnly => 'Ta koda je za mesečno naročnino na Omi Pro.';

  @override
  String subscriptionCodeResult(String result) {
    String _temp0 = intl.Intl.selectLogic(
      result,
      {
        'applied': 'Koda je uporabljena za vaš trenutni paket.',
        'refused': 'Te kode ni mogoče uporabiti. Preverite kodo in zahtevani paket.',
        'conflict': 'Koda je že uporabljena ali pa vaš paket že ima popust.',
        'rateLimited': 'Preveč poskusov. Počakajte in poskusite pozneje.',
        'other': 'Kode ni bilo mogoče uporabiti. Poskusite znova.',
      },
    );
    return '$_temp0';
  }

  @override
  String get promoCode => 'Promocijska koda';

  @override
  String get enterPromoCode => 'Vnesite promocijsko kodo';

  @override
  String get invalidPromotionCode => 'Neveljavna promocijska koda.';

  @override
  String get backgroundModeTitle => 'Način v ozadju';

  @override
  String get backgroundModeDescription => 'Ohranite snemanje Omi tudi ko je aplikacija popolnoma zaprta.';

  @override
  String get backgroundModeUnavailable =>
      'Način v ozadju ni na voljo, ker ni povezana nobena združljiva naprava. Za uporabo te funkcije povežite napravo Omi, OpenGlass ali Friend Pendant.';

  @override
  String get regenerateRecap => 'Ponovno ustvari povzetek';

  @override
  String get recapRegeneratedSnackbar => 'Povzetek ponovno ustvarjen';

  @override
  String get recapRegenerateFailed => 'Povzetka ni bilo mogoče ponovno ustvariti. Poskusite pozneje.';

  @override
  String get recapRegenerateCooldown => 'Pred ponovnim ustvarjanjem počakajte nekaj sekund.';

  @override
  String get recapRegenerateNoConversations => 'Za ta dan ni pogovorov za povzemanje.';

  @override
  String get syncCustomSttWarningTitle => 'Sinhronizacija uporablja prepis Omi';

  @override
  String get syncCustomSttWarningMessage =>
      'Uporabljate svojega ponudnika prepisa. Sinhronizacija teh posnetkov jih prepiše na strežnikih Omi in se štejejo v omejitev prepisa vašega paketa.';

  @override
  String get transcribeLaterTitle => 'Prepiši pozneje';

  @override
  String get transcribeLaterDescription =>
      'Snemajte zdaj, prepišite, ko želite. Do takrat zvok ostane v vašem telefonu.';

  @override
  String get transcribeLaterNote =>
      'Deluje z mikrofonom telefona ter napravami Omi in Limitless. Zvok ostane v vašem telefonu, dokler ga ne naložite sami.';

  @override
  String get transcribeLaterStorageFull =>
      'V telefonu primanjkuje prostora, zato je snemanje začasno ustavljeno. Sprostite prostor ali naložite posnetke in samodejno se bo nadaljevalo.';

  @override
  String get recordingMode => 'Način snemanja';

  @override
  String get captureModeLater => 'Pozneje';

  @override
  String get captureModeLiveDescription => 'Prepisujte v realnem času, medtem ko govorite.';

  @override
  String get captureModeLaterDescription => 'Shranite zvok zdaj in ga prepišite, kadar koli želite.';

  @override
  String get unmute => 'Vklopi zvok';

  @override
  String get newRecording => 'Novo snemanje';

  @override
  String get transcribeLaterPaused => 'Premor – zvok se ne snema';

  @override
  String get memoryThisDevice => 'Ta naprava';

  @override
  String get memoryThisIphone => 'Ta iPhone';

  @override
  String get memoryThisPhone => 'Ta telefon';

  @override
  String get memoryProvenanceMac => 'Mac';

  @override
  String get memoryProvenanceIphone => 'iPhone';

  @override
  String get memoryProvenanceAndroid => 'Android';

  @override
  String get deviceTutorial => 'Kako uporabljati Omi';

  @override
  String get deviceOnboardingAskQuestionTitle => 'Vprašajte Omi';

  @override
  String get deviceOnboardingAskQuestionSubtitle =>
      'Enkrat pritisnite gumb, izgovorite vprašanje in ko končate, znova pritisnite';

  @override
  String get deviceOnboardingProcessingQuestion => 'Razmišljam…';

  @override
  String get deviceOnboardingListening => 'Poslušam …';

  @override
  String get deviceOnboardingTurnOffTitle => 'Izklop';

  @override
  String get deviceOnboardingTurnOnTitle => 'Vklop';

  @override
  String get deviceOnboardingTurnOffSubtitle => 'Pridržite gumb 3 sekunde';

  @override
  String get deviceOnboardingTurnOnSubtitle => 'Pritisnite gumb, da napravo znova vklopite';

  @override
  String get deviceOnboardingHoldButtonHint => 'Trdno pridržite gumb, dokler lučka ne ugasne';

  @override
  String get deviceOnboardingStatusConnected => 'Povezano';

  @override
  String get deviceOnboardingStatusConnectedDone => 'Povezano!';

  @override
  String get deviceOnboardingStatusDisconnected => 'Prekinjeno';

  @override
  String get deviceOnboardingStatusTurningOff => 'Izklapljam …';

  @override
  String get deviceRecordingAfterSetup => 'Po nastavitvi dvakrat pritisni gumb Omi za začetek snemanja.';

  @override
  String get deviceRecordingAutomatic => 'Vedno vklopljeno';

  @override
  String get deviceRecordingAutomaticHint => 'Omi snema samodejno.';

  @override
  String get deviceRecordingChoiceFailed => 'Nismo mogli potrditi, ali Omi snema. Preveri povezavo in poskusi znova.';

  @override
  String get deviceRecordingChoiceTitle => 'Kdaj naj Omi snema?';

  @override
  String get deviceRecordingOnDemand => 'Po potrebi';

  @override
  String get deviceRecordingOnDemandHint =>
      'Ko je telefon povezan, dvakrat pritisnite gumb na napravi Omi za začetek ali premor snemanja.';

  @override
  String get deviceOnboardingDoubleTapTitle => 'Prilagodite dvojni tap';

  @override
  String get deviceOnboardingEndConversation => 'Končaj pogovor';

  @override
  String get deviceOnboardingEndConversationDesc => 'Shrani ta pogovor in začne novega';

  @override
  String get deviceOnboardingMuteUnmute => 'Utišaj / Vklopi zvok';

  @override
  String get deviceOnboardingMuteUnmuteDesc => 'Vklopi ali izklopi mikrofon';

  @override
  String get deviceOnboardingStarConversation => 'Označi pogovor z zvezdico';

  @override
  String get deviceOnboardingStarConversationDesc => 'Označite pogovor kot pomemben';

  @override
  String get deviceOnboardingSingleTapHint => 'To je bil enojni tap – poskusite hitro tapniti dvakrat!';

  @override
  String get deviceOnboardingTryDoubleTap => 'Poskusite zdaj! Dvakrat tapnite Omi';

  @override
  String get deviceOnboardingContinue => 'Naprej';

  @override
  String get deviceOnboardingFinish => 'Končaj';

  @override
  String get deviceOnboardingIntroTitle => 'Spoznajte svoj Omi';

  @override
  String get deviceOnboardingIntroSubtitle => 'Kratek praktični vodič.';

  @override
  String get deviceOnboardingIntroDuration => 'Približno 2 minuti';

  @override
  String quoteJumpToTime(String duration) {
    return 'Skoči na $duration';
  }

  @override
  String get quoteShowSources => 'Pokaži vire';

  @override
  String get jumpToLatestMessage => 'Skoči na najnovejše sporočilo';

  @override
  String get latest => 'Najnovejše';

  @override
  String get flashFirmware => 'Namesti vdelano programsko opremo';

  @override
  String get pendantRecordingTitle => 'Snemanje na obesku';

  @override
  String get pendantRecordingNote =>
      'Vaš obesek snema samostojno. Posnetki se sinhronizirajo s telefonom, dokler je aplikacija odprta.';

  @override
  String get pendantSyncingRecordings => 'Sinhronizacija posnetkov z vašega obeska…';

  @override
  String pendantMinutesStored(int minutes) {
    return '~$minutes min shranjeno';
  }

  @override
  String get pendantStorageAlmostFull =>
      'Pomnilnik obeska je skoraj poln — pustite aplikacijo odprto za sinhronizacijo.';

  @override
  String get connectRayBanMeta => 'Povežite Ray-Ban Meta';

  @override
  String get raybanMetaSetupDescription =>
      'Uporabite očala Ray-Ban Meta kot napravo za zajem Omi za pogovore in vizualni kontekst. Omi bo odprl aplikacijo Meta AI za povezavo vaših očal.';

  @override
  String get raybanMetaOpenMetaAI => 'Povežite prek Meta AI';

  @override
  String get raybanMetaWaitingForMetaAI => 'Dokončajte povezovanje v aplikaciji Meta AI, nato se vrnite sem.';

  @override
  String get raybanMetaCheckAgain => 'Preverite znova';

  @override
  String get raybanMetaAllowCamera => 'Dovolite kamero na očalih';

  @override
  String get raybanMetaCameraExplanation =>
      'Omi uporablja kamero vaših očal za dodajanje fotografij k vašim pogovorom. To lahko preskočite in uporabljate samo zvok.';

  @override
  String get raybanMetaSkipForNow => 'Preskoči za zdaj';

  @override
  String get raybanMetaAudioOnlyTitle => 'Način samo za zvok Ray-Ban Meta';

  @override
  String get raybanMetaAudioOnlyExplanation =>
      'Ta različica Omi lahko uporablja mikrofon vaših očal prek Bluetooth. Zajem fotografij zahteva Meta razvijalsko različico Omi.';

  @override
  String get raybanMetaMusicPauseNote => 'Glasba na vašem telefonu se ustavi, medtem ko je mikrofon očal v uporabi.';

  @override
  String get raybanMetaContinue => 'Nadaljujte';

  @override
  String get raybanMetaCapturePhoto => 'Zajemi fotografijo';

  @override
  String get raybanMetaPhotoRequested => 'Fotografija zahtevana — pojavila se bo v vašem pogovoru.';

  @override
  String get raybanMetaMicrophoneReady => 'Mikrofon pripravljen';

  @override
  String get raybanMetaImageCaptureReady => 'Zajem slike pripravljen';

  @override
  String get raybanMetaImageCaptureUnavailable => 'Ni na voljo v načinu samo za zvok';

  @override
  String get raybanMetaCamera => 'Kamera';

  @override
  String errorConnectingRayBanMeta(String error) {
    return 'Napaka pri povezovanju z Ray-Ban Meta: $error';
  }

  @override
  String get deviceStorageTitle => 'Shramba naprave';

  @override
  String deviceStoragePercentFull(int percent) {
    return '$percent% zasedeno';
  }

  @override
  String deviceStorageUsedOfTotal(String used, String total) {
    return '$used od $total porabljeno';
  }

  @override
  String deviceStorageFree(String free) {
    return '$free prosto';
  }

  @override
  String get deviceStorageNearlyFull => 'Naprava je skoraj polna — sinhronizirajte za sprostitev prostora.';

  @override
  String get phoneMicOfflineFallbackMessage =>
      'Ni povezave – snemanje poteka lokalno. Prepis bo opravljen, ko boste spet povezani.';

  @override
  String get dataEncryptedBanner =>
      'Vaši podatki so privzeto zaščiteni z močnim šifriranjem, vi pa nadzorujete, kako so shranjeni in uporabljeni.';

  @override
  String get sttModelAccuracy => 'Natančnost';

  @override
  String get whisperModelSizeBase => 'Osnovni';

  @override
  String get cloudTranscription => 'Prepis v oblaku';

  @override
  String get sttProviderDeepgram => 'Deepgram';

  @override
  String get deleteOnDeviceModel => 'Izbriši model';

  @override
  String get deleteOnDeviceModelConfirm => 'Izbrišem ta model?';

  @override
  String get onDeviceModelDownloaded => 'Preneseno';

  @override
  String get sttModelFaster => 'Hitreje';

  @override
  String get sttFilterAuto => 'Samodejno';

  @override
  String get sttModelHigher => 'Višja';

  @override
  String get whisperModelSizeLarge => 'Velik';

  @override
  String get sttModelLower => 'Nižja';

  @override
  String get whisperModelSizeMedium => 'Srednji';

  @override
  String get onDeviceModelDeleted => 'Model je izbrisan';

  @override
  String get onDeviceModelDownloadFailed => 'Prenos modela ni uspel';

  @override
  String get onDeviceModelDownloadFailedDesc => 'Modela Whisper ni bilo mogoče prenesti. Poskusite znova.';

  @override
  String get onDeviceModelDownloadSuccess => 'Model je prenesen';

  @override
  String get onDeviceModelDownloadSuccessDesc => 'Model Whisper je bil uspešno prenesen';

  @override
  String get onDeviceModelSize => 'Velikost modela';

  @override
  String get sttNone => 'Brez';

  @override
  String get onDeviceTranscription => 'Prepis na napravi';

  @override
  String get onDeviceTranscriptionDesc => 'Prepis se obdeluje lokalno na vaši napravi';

  @override
  String get sttModelSlower => 'Počasneje';

  @override
  String get whisperModelSizeSmall => 'Majhen';

  @override
  String get sttProviderSoniox => 'Soniox';

  @override
  String get speechToTextProvider => 'Ponudnik pretvorbe govora v besedilo';

  @override
  String get speechToTextProviderDesc => 'Izberite storitev, ki se uporablja za prepis';

  @override
  String get sttProviderSpeechmatics => 'Speechmatics';

  @override
  String get sttModelSpeed => 'Hitrost';

  @override
  String get whisperModelSizeTiny => 'Najmanjši';

  @override
  String get transcriptionLanguage => 'Jezik prepisa';

  @override
  String get transcriptionLanguageDesc => 'Izberite jezik za prepis govora';

  @override
  String get whisperModel => 'Model Whisper';

  @override
  String get whisperModelDesc => 'Izberite model za prepis na napravi';

  @override
  String get downgradeToFreemiumTitle => 'Preklop na brezplačni paket?';

  @override
  String get downgradeLimitationsHeading => 'Soočili se boste s temi omejitvami:';

  @override
  String get downgradeLimitBattery => '7-krat večja poraba baterije';

  @override
  String get downgradeLimitQuality => '30 % slabša kakovost prepisa';

  @override
  String get downgradeLimitDelay => 'Zakasnitev 5–7 sekund';

  @override
  String get downgradeLimitSpeakers => 'Govorcev ni mogoče prepoznati';

  @override
  String get downgradeAnyway => 'Vseeno preklopi';

  @override
  String get googleCalendarNotConnected => 'Google Koledar ni povezan';

  @override
  String get googleCalendarConnectPrompt =>
      'Povežite Google Koledar, da boste pogovore lahko povezali s koledarskimi dogodki.';

  @override
  String linkedToEvent(String title) {
    return 'Povezano z »$title«';
  }

  @override
  String get failedToLinkCalendarEvent => 'Povezovanje s koledarskim dogodkom ni uspelo';

  @override
  String get thanksForYourFeedback => 'Hvala za povratno informacijo!';

  @override
  String get copyMessage => 'Kopiraj sporočilo';

  @override
  String get searchSettings => 'Iskanje po nastavitvah';

  @override
  String get errorLoadingAudio => 'Napaka pri nalaganju zvoka';

  @override
  String get rayBanMetaMicPickerTitle => 'Izberite mikrofon Ray-Ban Meta';

  @override
  String get rayBanMetaMicPickerDescription =>
      'Izberite Bluetooth mikrofon očal. Glasba se začasno ustavi, ko ga uporablja Omi.';

  @override
  String get rayBanMetaMicPickerEmpty =>
      'Ni bilo mogoče najti mikrofonov Bluetooth. Povežite očala v nastavitvah iPhona in poskusite znova.';

  @override
  String get rayBanMetaMicPickerLoadError =>
      'Mikrofonov Bluetooth ni bilo mogoče naložiti. Preverite, ali je Bluetooth vklopljen, in poskusite znova.';

  @override
  String get rayBanMetaMicPickerConnectError =>
      'S tem mikrofonom se ni bilo mogoče povezati. Prepričajte se, da je povezan v nastavitvah iPhona.';

  @override
  String get syncStatusTooOld => 'Prestaro za sinhronizacijo — Omi ga ne more sprejeti';

  @override
  String get planSheetChooseYourPlan => 'Izberite paket, ki vam ustreza.';

  @override
  String get availableOnMacMobileWeb => 'Na voljo na Macu, mobilnem in spletu';

  @override
  String get popularBadge => 'PRILJUBLJENO';

  @override
  String get worksOnDesktop => 'Deluje na računalniku';

  @override
  String get noDesktopAccess => 'Ne deluje na računalniku';

  @override
  String annualBillingSummary(int months, String price) {
    return '$months mesecev / $price';
  }

  @override
  String monthsFreeBadge(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count mesecev brezplačno',
      few: '$count mesece brezplačno',
      two: '$count meseca brezplačno',
      one: '$count mesec brezplačno',
    );
    return '$_temp0';
  }

  @override
  String get freemiumLimitsIntro =>
      'Omi je brezplačen, vendar ima brezplačna različica omejitve, ki vplivajo na vašo izkušnjo:';

  @override
  String get downgradeLimitDelayNotRealTime => 'Zamik 5–7 sekund (ne v realnem času)';

  @override
  String get downgradeToFreemiumAction => 'Preklopi na brezplačno različico';

  @override
  String get getFreeUnlimitedAccess => 'Pridobite Omi Pro brezplačno';

  @override
  String get shareDataForTraining => 'Deli podatke za učenje';

  @override
  String get yourRequestUnderReview => 'Vaša zahteva je v pregledu';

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
  String get askAboutThisConversation => 'Vprašaj o tem';

  @override
  String get sendRawAudioToOmi => 'Pošiljaj neobdelan zvok v Omi';

  @override
  String get sendRawAudioToOmiDescription =>
      'Če to izklopite, se kopija zvoka v živo ne bo več pošiljala skupaj s prepisom vašega ponudnika. Glasovna vprašanja in druge funkcije lahko še vedno pošiljajo zvok v Omi.';

  @override
  String get findDevice => 'Poišči';

  @override
  String get diagnosticsShareFailed => 'Diagnostike ni bilo mogoče deliti. Poskusi znova.';

  @override
  String get appDisabledTitle => 'Ta aplikacija je onemogočena in je ni mogoče namestiti.';

  @override
  String get appDisabledWebhookFailures =>
      'Njena končna točka je odpovedovala 72 ur zapored, zato je bila dostava ustavljena.';

  @override
  String get appDisabledGeneric => 'Onemogočila jo je Omi.';

  @override
  String get appDisabledOwnerHint =>
      'Najprej popravi končno točko — ponovna omogočitev znova preveri vsak nastavljen URL.';

  @override
  String get appReEnable => 'Znova omogoči';

  @override
  String get appReEnableFailedTitle => 'Ponovna omogočitev ni uspela';

  @override
  String get appReEnableFailedBody => 'Te aplikacije ni bilo mogoče znova omogočiti. Poskusi znova.';

  @override
  String appDisabledOn(String date) {
    return 'Onemogočeno $date.';
  }

  @override
  String appDisabledLastError(String error) {
    return 'Zadnja napaka: $error.';
  }

  @override
  String get prerecordedTranscript => 'Vnaprej posneto';

  @override
  String get pendantRecordingSyncBlocked =>
      'Pendant še vedno snema, zato shranjenega zvoka ni mogoče prenesti. Pritisnite gumb na Pendantu, da ustavite snemanje, nato znova sinhronizirajte.';

  @override
  String get pendantFullSyncBlocked =>
      'Pomnilnik Pendanta je poln in je še vedno v načinu snemanja, zato shranjenega zvoka ni mogoče prenesti. Pritisnite gumb na Pendantu, da ustavite snemanje, nato znova sinhronizirajte.';

  @override
  String speechProfileOwnerTitle(String name) {
    return 'Glasovni profil: $name';
  }

  @override
  String get play => 'Predvajaj';

  @override
  String get redo => 'Posnemi znova';

  @override
  String get answerWithYourVoice => 'Odgovorite z glasom:';

  @override
  String get speechProfileTopicLocation => 'Kje živite?';

  @override
  String get speechProfileTopicWork => 'Kaj delate?';

  @override
  String get speechProfileTopicGoal => 'Kaj je vaš dolgoročni cilj?';

  @override
  String get transcriptionNoAudio => 'Transkripcija ne prejema zvoka';

  @override
  String get tapPlusToStartRecording => 'Tapnite gumb za snemanje za začetek snemanja';

  @override
  String get chatBlockTask => 'Opravilo';

  @override
  String get chatBlockGoal => 'Cilj';

  @override
  String get chatBlockConversation => 'Pogovor';

  @override
  String get chatBlockMemory => 'Spomin';

  @override
  String get chatBlockPerson => 'Oseba';

  @override
  String get chatBlockUndone => 'Razveljavljeno';

  @override
  String get chatBlockUndoFailed => 'Te spremembe ni bilo mogoče razveljaviti';

  @override
  String get chatBlockQuestion => 'Vprašanje';

  @override
  String get chatBlockOpenInGoals => 'Odpri v Ciljih';

  @override
  String get chatBlockOpenConversation => 'Odpri pogovor';

  @override
  String get chatBlockOpenInMemories => 'Odpri v Spominih';

  @override
  String get chatBlockUnavailable => 'Ni več na voljo';

  @override
  String get chatBlockRecommendedNextSteps => 'Priporočeni naslednji koraki';

  @override
  String get couldNotLoadMemories => 'Spominov ni bilo mogoče naložiti';

  @override
  String get couldNotLoadKnowledgeGraph => 'Grafa znanja ni bilo mogoče naložiti';

  @override
  String get speechToTextUnavailableDesc =>
      'Pretvorba govora v besedilo trenutno ni na voljo. Preverite internetno povezavo in nastavitve prepoznavanja govora v napravi ter poskusite znova.';

  @override
  String get speechProfileEnrollmentPrompt =>
      'Da bo Omi vedel, kateri glas je vaš — govorite o čemer koli približno 5 sekund.';

  @override
  String get home => 'Domov';

  @override
  String get failedToUpdateBaselineStatus => 'Tega spomina ni bilo mogoče posodobiti. Poskusite znova.';

  @override
  String get unstarConversation => 'Odstrani zvezdico s pogovora';

  @override
  String get moreOptions => 'Več možnosti';

  @override
  String get filterByDate => 'Filtriraj po datumu';

  @override
  String get memoryGraph => 'Graf spominov';

  @override
  String voiceRecognitionStatus(String status) {
    String _temp0 = intl.Intl.selectLogic(
      status,
      {
        'ready': 'Glas je pripravljen za prepoznavanje',
        'saved_sample_awaiting_embedding': 'Vzorec shranjen, potrebna je še obdelava glasu',
        'not_learned': 'Glas ni naučen',
        'other': 'Stanje glasu ni znano',
      },
    );
    return '$_temp0';
  }

  @override
  String get tagSpeakerIncludingLaterSpeech => 'Označi tudi poznejši govor tega govorca';

  @override
  String get updateSummaryWithNewNames => 'Posodobi povzetek z novimi imeni';

  @override
  String get syncStatusUnsupportedAudio => 'Zvoka ni bilo mogoče prebrati — sinhronizacija ni mogoča';

  @override
  String chatStarterPrompt(String kind) {
    String _temp0 = intl.Intl.selectLogic(
      kind,
      {
        'capabilities': 'Kaj lahko narediš zame?',
        'goal': 'Pomagaj mi postaviti cilj',
        'activity': 'Povzemi moje nedavne dejavnosti',
        'improve': 'Kako lahko napredujem?',
        'other': '',
      },
    );
    return '$_temp0';
  }

  @override
  String get nextWeek => 'Naslednji teden';

  @override
  String get clearSearch => 'Počisti iskanje';

  @override
  String get filterBySpeaker => 'Filtriraj po govorcu';

  @override
  String get notNow => 'Ne zdaj';

  @override
  String get discard => 'Zavrzi';

  @override
  String get keepEditing => 'Nadaljuj z urejanjem';

  @override
  String get discardChangesTitle => 'Želite zavreči spremembe?';

  @override
  String get discardChangesMessage => 'Neshranjene spremembe bodo izgubljene.';

  @override
  String get pause => 'Premor';

  @override
  String deleteConversationsTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Izbrišem pogovore ($count)?',
      one: 'Izbrišem 1 pogovor?',
    );
    return '$_temp0';
  }

  @override
  String get deleteConversationsMessage =>
      'Izbrišejo se tudi povezane naloge, zvočni posnetki in spomini. Spomini, ki ste jih napisali ali uredili, ostanejo.';

  @override
  String conversationsDeletedCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Izbrisani pogovori: $count',
      one: '1 pogovor izbrisan',
    );
    return '$_temp0';
  }

  @override
  String conversationsMovedCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Premaknjeni pogovori: $count',
      one: '1 pogovor premaknjen',
    );
    return '$_temp0';
  }

  @override
  String get failedToMoveConversations => 'Pogovorov ni bilo mogoče premakniti';

  @override
  String discardedConversationTitle(String duration) {
    return 'Zavrženo · $duration';
  }

  @override
  String get noConversationsHeroMessage =>
      'Posneti pogovori se prikažejo tukaj. Za prvi posnetek tapnite gumb za snemanje na začetnem zaslonu.';

  @override
  String get conversationMap => 'Zemljevid pogovorov';

  @override
  String conversationCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Pogovori: $count',
      one: '1 pogovor',
    );
    return '$_temp0';
  }

  @override
  String taskCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Naloge: $count',
      one: '1 naloga',
    );
    return '$_temp0';
  }

  @override
  String get skipBack10Seconds => 'Nazaj 10 sekund';

  @override
  String get skipForward10Seconds => 'Naprej 10 sekund';

  @override
  String get failedToShareRecap => 'Povzetka ni bilo mogoče deliti';

  @override
  String get captureOfflineBuffering => 'Brez povezave, medpomnjenje';

  @override
  String captureOfflineBufferingFor(int minutes) {
    return 'Brez povezave, medpomnjenje · $minutes min';
  }

  @override
  String get memoryDetailsTitle => 'Spomin';

  @override
  String get editMemoryTitle => 'Uredi spomin';

  @override
  String get newMemoryTitle => 'Nov spomin';

  @override
  String get memoryReadOnlyHint => 'Ta spomin je shranjen kot zgodovina in ga ni mogoče urejati.';

  @override
  String get openConversation => 'Odpri pogovor';

  @override
  String get memoryGraphTitle => 'Graf spominov';

  @override
  String get memoryReviewTitle => 'Kaj sem se danes naučil';

  @override
  String get memoryReviewRight => 'Drži';

  @override
  String get memoryReviewWrong => 'Ne drži';

  @override
  String get memoryReviewFix => 'Popravi';

  @override
  String get memoryReviewConfirmed => 'Potrjeno.';

  @override
  String get memoryReviewDropped => 'Odstranjeno iz vaših spominov.';

  @override
  String get memoryReviewUpdated => 'Posodobljeno.';

  @override
  String get memoryReviewSaveFailed => 'Shranjevanje ni uspelo, poskusite znova';

  @override
  String get indentTask => 'Zamik';

  @override
  String get outdentTask => 'Zmanjšaj zamik';

  @override
  String get goalDeleted => 'Cilj izbrisan';

  @override
  String get sharedTasksAcceptFailed => 'Teh opravil ni bilo mogoče sprejeti. Morda ste to deljenje že sprejeli.';

  @override
  String get pausePlayback => 'Premor';

  @override
  String get deleteSample => 'Izbriši vzorec';

  @override
  String get deletePersonTitle => 'Izbrišem osebo?';

  @override
  String get deletePersonLabel => 'Izbriši osebo';

  @override
  String get noPeopleYet => 'Še ni oseb';

  @override
  String deleteTasksTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Izbrišem opravila ($count)?',
      one: 'Izbrišem 1 opravilo?',
    );
    return '$_temp0';
  }

  @override
  String tasksCountLabel(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Opravil: $count',
      one: '1 opravilo',
    );
    return '$_temp0';
  }

  @override
  String homeUnresolvedTasks(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Nedokončana opravila: $count',
      one: 'Imate 1 nedokončano opravilo',
    );
    return '$_temp0';
  }

  @override
  String sharedTasksAdded(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Na seznam dodana opravila: $count',
      one: 'Na seznam je dodano 1 opravilo',
    );
    return '$_temp0';
  }

  @override
  String sharedTasksAddButton(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Dodaj opravila ($count)',
      one: 'Dodaj 1 opravilo',
    );
    return '$_temp0';
  }

  @override
  String sharedTasksTitle(String name, int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'opravila ($count)',
      one: '1 opravilo',
    );
    return '$name deli $_temp0';
  }

  @override
  String exportedToPlatform(String platform) {
    return 'Izvoženo v $platform';
  }

  @override
  String taskDueDate(String date) {
    return 'Rok: $date';
  }

  @override
  String get linkEvent => 'Poveži dogodek';

  @override
  String get noCalendarEventsNearby => 'Okoli tega časa ni bilo najdenih dogodkov v koledarju.';

  @override
  String get suggestedEvent => 'Predlagano';

  @override
  String get openInGoogleCalendar => 'Odpri v Google Koledarju';

  @override
  String get shareWithAttendees => 'Deli z udeleženci';

  @override
  String get unlinkCalendarEvent => 'Odstrani povezavo z dogodkom';

  @override
  String meetingNotesSubject(String title) {
    return 'Zapiski: $title';
  }

  @override
  String get previousResult => 'Prejšnji rezultat';

  @override
  String get nextResult => 'Naslednji rezultat';

  @override
  String get playFromHere => 'Predvajaj od tu';

  @override
  String get shareConversationQuestion => 'Deli pogovor?';

  @override
  String get conversationTasksEmptyMessage => 'Opravila iz tega pogovora bodo prikazana tukaj.';

  @override
  String get noPendingTasks => 'Ni čakajočih opravil';

  @override
  String nCompleted(int count) {
    return 'Dokončano: $count';
  }

  @override
  String get identifySpeaker => 'Določi govorca';

  @override
  String get couldNotLoadCheckout =>
      'Strani za plačilo ni bilo mogoče naložiti. Preverite povezavo in poskusite znova.';

  @override
  String get phoneFreeCallLimitReached =>
      'Dosežena je mesečna omejitev brezplačnih klicev. Ponastavi se naslednji mesec.';

  @override
  String get couldNotLoadImportHistory => 'Zgodovine uvoza ni bilo mogoče naložiti';

  @override
  String get phoneCallButton => 'Pokliči';

  @override
  String get searchContacts => 'Iskanje stikov';

  @override
  String get phoneContactsAccessTitle => 'Dovoli dostop do stikov';

  @override
  String get phoneSelectCountryTitle => 'Izberite državo';

  @override
  String get phoneNoVerifiedNumbersTitle => 'Ni potrjenih številk';

  @override
  String get phoneNoVerifiedNumbersMessage => 'Potrdite svojo številko za klicanje prek Omi.';

  @override
  String get phoneDeleteNumberFailed => 'Številke ni bilo mogoče izbrisati';

  @override
  String get forgetDeviceConfirmTitle => 'Pozabim napravo?';

  @override
  String get forgetDeviceConfirmMessage => 'Omi se ne bo več povezoval s to napravo.';

  @override
  String get deviceForgottenMessage => 'Naprava pozabljena';

  @override
  String get unpairDeviceConfirmTitle => 'Prekličem seznanitev naprave?';

  @override
  String get rollBack => 'Povrni';

  @override
  String dataRateKbps(String rate) {
    return '$rate kbps';
  }

  @override
  String get diagnosticsExportTitle => 'Diagnostika naprave Omi';

  @override
  String get diagnosticsFailBadge => 'Neuspešno';

  @override
  String diagnosticsReconnectedIn(String duration) {
    return 'ponovno povezano v $duration';
  }

  @override
  String timeCompactDays(int count) {
    return '${count}d';
  }

  @override
  String durationAgo(String duration) {
    return 'pred $duration';
  }

  @override
  String get sttLanguageFollowsPrimary => 'Sledi vašemu primarnemu jeziku';

  @override
  String get creatorPayouts => 'Izplačila ustvarjalcem';

  @override
  String get sttLanguageOverride => 'Spremeni';

  @override
  String get sttUsePrimaryLanguage => 'Uporabi primarni jezik';

  @override
  String sttPrimaryLanguageUnsupported(String language, String fallback) {
    return 'Ta ponudnik ne podpira jezika $language, zato uporablja $fallback.';
  }

  @override
  String deviceRamBelowMinimum(String ram) {
    return 'Zaznan RAM: $ram GB. Priporočeni minimum: 4 GB.';
  }

  @override
  String olderIphoneModelDetected(String model) {
    return 'Zaznan model: $model (starejši od iPhone XS). Prepoznavanje v napravi je lahko počasnejše.';
  }

  @override
  String get copyLogs => 'Kopiraj dnevnike';

  @override
  String get openProviderDocs => 'Odpri dokumentacijo';

  @override
  String get getApiKey => 'Pridobi ključ API';

  @override
  String get showApiKey => 'Pokaži ključ API';

  @override
  String get hideApiKey => 'Skrij ključ API';

  @override
  String removeVocabularyWord(String word) {
    return 'Odstrani $word';
  }

  @override
  String vocabularyWordCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count besed',
      one: '1 beseda',
    );
    return '$_temp0';
  }

  @override
  String phoneFreeCallsRemaining(int remaining, int limit) {
    return 'Ta mesec je ostalo $remaining od $limit brezplačnih klicev';
  }

  @override
  String phoneFreeCallsRemainingWithMax(int remaining, int limit, int minutes) {
    return 'Ta mesec je ostalo $remaining od $limit brezplačnih klicev · do $minutes min vsak';
  }

  @override
  String get appCreators => 'Ustvarjalci aplikacij';

  @override
  String get homeScreen => 'Domači zaslon';

  @override
  String get phoneCalls => 'Telefonski klici';

  @override
  String get vadGate => 'VAD Gate';

  @override
  String get vadGateDescription => 'Pred transkripcijo preskoči tihi zvok, da zniža stroške.';

  @override
  String get flashCustomFirmware => 'Namesti prilagojeno vdelano programsko opremo';

  @override
  String get flashCustomFirmwareDescription => 'Namestite prilagojene različice vdelane programske opreme';

  @override
  String get selectFirmwareZip => 'Izberite datoteko ZIP z vdelano programsko opremo';

  @override
  String get customFirmwareWarning =>
      'Prilagojena vdelana programska oprema lahko trajno poškoduje napravo. Prepričajte se, da gre za veljavno različico za Omi, in med posodobitvijo ne prekinjajte povezave.';

  @override
  String get firmwareFlashed => 'Vdelana programska oprema nameščena';

  @override
  String get deviceWillRestart => 'Naprava se bo znova zagnala.';

  @override
  String get exportFailedTryAgain => 'Izvoz ni uspel. Poskusite znova.';

  @override
  String firmwareFlashTarget(String deviceName) {
    return 'Naprava: $deviceName';
  }

  @override
  String get keepSubscription => 'Obdrži naročnino';

  @override
  String get couldNotLoadPage => 'Strani ni bilo mogoče naložiti. Preverite povezavo in poskusite znova.';

  @override
  String leaveFlowStepOf(int current, int total) {
    return 'Korak $current od $total';
  }

  @override
  String get sharedTasksLinkExpired => 'Teh deljenih nalog ni bilo mogoče najti ali pa je povezava potekla.';

  @override
  String get sharedTasksUnknownSender => 'Nekdo';

  @override
  String get allow => 'Dovoli';

  @override
  String get permissionAllowed => 'Dovoljeno';

  @override
  String get permissionBlockedHint => 'Izklopljeno v Nastavitvah. Dovolite to tam, da boste to lahko uporabljali.';

  @override
  String get useDifferentAccount => 'Uporabi drug račun';

  @override
  String onboardingStepOf(int current, int total) {
    return 'Korak $current od $total';
  }

  @override
  String get onboardingCompleteMessage =>
      'Omi naj nekaj dni teče. Vaši pogovori, spomini in opravila se bodo začeli polniti.';

  @override
  String get cantFindDeviceHint =>
      'Ne najdete naprave? Preverite, ali je vklopljena in blizu telefona, nato znova iščite.';

  @override
  String get scanAgain => 'Išči znova';

  @override
  String get howToPair => 'Kako seznaniti';

  @override
  String get contactSupportAction => 'Obrni se na podporo';

  @override
  String deviceOfflineWakeHint(String deviceName) {
    return '$deviceName ni povezan. Pritisnite njegov gumb, da ga zbudite, in poskusite znova.';
  }

  @override
  String batteryLevelSemantics(int level) {
    return 'Baterija $level %';
  }

  @override
  String get updateOmiGlassFirmware => 'Posodobi strojno programsko opremo OmiGlass';

  @override
  String get deviceConnecting => 'Povezovanje…';

  @override
  String get recordOptionsTip => 'Namig: tapnite puščico na gumbu za snemanje, da posnamete telefonski klic.';

  @override
  String get firmwareUpdateFailedTitle => 'Posodobitev ni uspela';

  @override
  String get firmwareUpdateFailedMessage =>
      'Posodobitev se ni dokončala. Naprava ima še vedno trenutno strojno programsko opremo in je varna za uporabo. Imejte jo napolnjeno in blizu telefona ter poskusite znova.';

  @override
  String get firmwareDownloadFailedMessage =>
      'Posodobitve ni bilo mogoče prenesti in naprava ni bila spremenjena. Preverite internetno povezavo in poskusite znova.';

  @override
  String get firmwareBatteryUnavailable =>
      'Raven baterije še ni na voljo. Počakajte trenutek in se znova povežite, če se stanje ne spremeni.';

  @override
  String firmwareBatteryTooLow(int level) {
    return 'Baterija je na $level %. Pred posodobitvijo napolnite napravo na vsaj 30 %.';
  }

  @override
  String get startUpdate => 'Začni posodobitev';

  @override
  String get otaNotSupported => 'Te strojne programske opreme ni mogoče posodobiti prek Wi-Fi.';

  @override
  String otaConnectFailed(String deviceName) {
    return 'Povezave z napravo $deviceName ni bilo mogoče vzpostaviti. Naj bo vklopljena in blizu, nato poskusite znova.';
  }

  @override
  String get otaUpdateUnavailable => 'Ta posodobitev trenutno ni na voljo. Poskusite pozneje.';

  @override
  String get otaStarting => 'Zaganjanje posodobitve…';

  @override
  String get otaStartFailed => 'Posodobitve ni bilo mogoče zagnati. Preverite ime in geslo Wi-Fi ter poskusite znova.';

  @override
  String otaRebooting(String deviceName) {
    return '$deviceName se znova zaganja z novo strojno programsko opremo.';
  }

  @override
  String get otaUpdateCancelled => 'Posodobitev preklicana';

  @override
  String get cancelUpdate => 'Prekliči posodobitev';

  @override
  String get otaKeepNearby => 'Med posodobitvijo naj bo naprava vklopljena in blizu, aplikacije pa ne zaprite.';

  @override
  String get otaWifiConnecting => 'Povezovanje z Wi-Fi…';

  @override
  String get otaWifiConnected => 'Povezano z Wi-Fi';

  @override
  String get otaWifiFailed => 'Povezava z Wi-Fi ni uspela. Preverite ime omrežja in geslo.';

  @override
  String get otaDownloadFailed =>
      'Prenos strojne programske opreme ni uspel. Preverite povezavo Wi-Fi in poskusite znova.';

  @override
  String get otaInstallFailed => 'Namestitev ni uspela. Naprava ima še vedno trenutno strojno programsko opremo.';

  @override
  String otaUpdatedMessage(String deviceName) {
    return '$deviceName je posodobljena in se bo sama znova zagnala.';
  }

  @override
  String get showPassword => 'Pokaži geslo';

  @override
  String get hidePassword => 'Skrij geslo';

  @override
  String get appNotFoundOrRemoved => 'Ta aplikacija ni več na voljo';

  @override
  String get startupFailedTitle => 'Omi se ni uspel zagnati';

  @override
  String get startupFailedMessage => 'Med zagonom Omi je prišlo do napake. Preverite povezavo in nato poskusite znova.';

  @override
  String get startupFailedConfigMessage =>
      'Ta različica Omi ima težavo s konfiguracijo. Ne gre za težavo z vašo napravo. Obrnite se na podporo in priložite spodnje podrobnosti.';

  @override
  String get discardRecordingTitle => 'Želite zavreči snemanje?';

  @override
  String get discardRecordingMessage => 'Vaš glasovni vzorec še ni shranjen. Če zdaj zapustite, bo zavržen.';

  @override
  String get keepRecording => 'Nadaljuj s snemanjem';

  @override
  String get view => 'Prikaži';

  @override
  String appDataAccessTitle(String appName) {
    return 'Dovolim dostop aplikaciji $appName?';
  }

  @override
  String appDataAccessMessage(String appName) {
    return '$appName bo prejemal vaše pogovore, spomine in posnetke na strežnik svojega razvijalca. Omi ni odgovoren za to, kako se ti podatki tam uporabljajo.';
  }

  @override
  String appDisabledNamed(String appName) {
    return '$appName je onemogočena';
  }

  @override
  String appRatingCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count ocen',
      one: '1 ocena',
    );
    return '$_temp0';
  }

  @override
  String previewImageLabel(int index, int total) {
    return 'Posnetek zaslona $index od $total';
  }

  @override
  String chatWithApp(String appName) {
    return 'Klepet z $appName';
  }

  @override
  String appSettingsLabel(String appName) {
    return 'Nastavitve $appName';
  }

  @override
  String get appOptions => 'Možnosti aplikacije';

  @override
  String get cancelSubscriptionKeepAccessMessage => 'Dostop boste ohranili do konca trenutnega obračunskega obdobja.';

  @override
  String get chatSendMessage => 'Pošlji sporočilo';

  @override
  String get chatAddAttachment => 'Dodaj prilogo';

  @override
  String get removeAttachment => 'Odstrani prilogo';

  @override
  String get chatRemoveSelectedText => 'Odstrani citirano besedilo';

  @override
  String get chatOfflineHint => 'Niste povezani. Za pošiljanje sporočil se znova povežite.';

  @override
  String get chatReplyFailed => 'Omi ni mogel odgovoriti. Preverite povezavo in poskusite znova.';

  @override
  String disableAppNamed(String appName) {
    return 'Onemogoči $appName';
  }

  @override
  String get whatWentWrong => 'Kaj je šlo narobe?';

  @override
  String get selectAReason => 'Izberite razlog';

  @override
  String get submit => 'Pošlji';

  @override
  String get feedbackReasonTooVerbose => 'Preveč gostobesedno';

  @override
  String get feedbackReasonIncorrect => 'Napačno ali izmišljeno';

  @override
  String get feedbackReasonNotHelpful => 'Ni koristno ali ni relevantno';

  @override
  String get feedbackReasonIgnoredInstructions => 'Ni upošteval navodil';

  @override
  String get additionalFeedbackOptional => 'Dodatne povratne informacije (neobvezno)';

  @override
  String get helpful => 'Koristno';

  @override
  String daySummaryForDate(String date) {
    return 'Povzetek dneva · $date';
  }

  @override
  String get chatStarterYesterday => 'Kaj sem počel včeraj?';

  @override
  String get chatStarterDoDifferently => 'Kaj bi lahko danes naredil drugače?';

  @override
  String get chatStarterTeachMe => 'Me lahko naučiš kaj novega?';

  @override
  String get thinking => 'Razmišljam';

  @override
  String get couldNotLoadWhatsNew => 'Novosti ni bilo mogoče naložiti';

  @override
  String get githubRepositoryUrl => 'URL repozitorija GitHub';

  @override
  String get githubRepositoryUrlHint => 'Povezava do repozitorija izvorne kode aplikacije';

  @override
  String get triggerEvents => 'Sprožilni dogodki';

  @override
  String get noAppsInCategoryYet => 'V tej kategoriji še ni aplikacij';

  @override
  String get scopes => 'Obsegi';

  @override
  String get aiAppGeneratorBannerTitle => 'Ustvarite aplikacijo z UI z enim dotikom';

  @override
  String get refreshManifest => 'Osveži manifest';

  @override
  String versionLabel(String version) {
    return 'Različica $version';
  }

  @override
  String appUsersCount(int count) {
    return '$count+ uporabnikov';
  }

  @override
  String get discovery => 'Odkritje';

  @override
  String get chatBlockShowMore => 'Pokaži več';

  @override
  String get chatBlockShowLess => 'Pokaži manj';

  @override
  String get triggerEvent => 'Sprožilni dogodek';

  @override
  String get webhookUrl => 'URL spletnega kavlja';

  @override
  String get appHomeUrl => 'URL domače strani aplikacije';

  @override
  String get authUrl => 'URL za preverjanje pristnosti';

  @override
  String get setupCompletedUrl => 'URL dokončane nastavitve';

  @override
  String get chatToolsManifestUrl => 'URL manifesta orodij za klepet';

  @override
  String get invalidWebhookUrlError => 'Vnesite veljaven URL spletnega kavlja';

  @override
  String get githubRepositoryUrlRequired => 'URL repozitorija GitHub je obvezen';

  @override
  String get removeScreenshot => 'Odstrani posnetek zaslona';

  @override
  String get addScreenshot => 'Dodaj posnetek zaslona';

  @override
  String get aiGenRegenerateIcon => 'Znova ustvari ikono';

  @override
  String categoryAppCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Aplikacije: $count',
      one: '1 aplikacija',
    );
    return '$_temp0';
  }

  @override
  String get generateDescription => 'Ustvari opis';

  @override
  String get selectImageFileTitle => 'Izberite slikovno datoteko';

  @override
  String get selectThumbnailImageTitle => 'Izberite sličico';

  @override
  String get appIdNotFoundError => 'ID aplikacije ni bil najden';

  @override
  String get manifestRefreshedSuccess => 'Manifest je bil uspešno osvežen';

  @override
  String get manifestRefreshFailed => 'Osveževanje manifesta ni uspelo';

  @override
  String get captureRecordingsSheetTitle => 'Posnetki tega pogovora';

  @override
  String get captureRecordingSeparate => 'Loči…';

  @override
  String get captureRecordingSeparateTitle => 'Ločim ta posnetek?';

  @override
  String captureRecordingSeparateMessage(String recording) {
    return '$recording bo prikazan kot samostojen pogovor in ne bo več združen s tem dogodkom.';
  }

  @override
  String get captureRecordingSeparateConfirm => 'Loči';

  @override
  String get captureRecordingSeparateFailed => 'Ločevanje ni uspelo. Poskusite znova.';

  @override
  String get captureRecordingOpenFailed => 'Tega posnetka ni bilo mogoče odpreti.';

  @override
  String get captureRecordingViewing => 'Ogledujete si ta posnetek';

  @override
  String captureRecordedBy(String devices) {
    return 'Posnel: $devices';
  }

  @override
  String get captureSourceDesktop => 'Računalnik';

  @override
  String get renameConversation => 'Preimenuj';

  @override
  String captureRecordingsCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Posnetkov: $count',
      one: '1 posnetek',
    );
    return '$_temp0';
  }

  @override
  String get captureSourcePendant => 'Obesek';

  @override
  String get conversationDeveloperTools => 'Razvijalska orodja v pogovorih';

  @override
  String get conversationDeveloperToolsDescription => 'Pokaži Kopiraj ID pogovora in Preizkusi poziv v meniju pogovora';

  @override
  String participantsSummary(String name, int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'še $count',
      many: 'še $count',
      few: 'še $count',
      one: 'še 1',
    );
    return '$name + $_temp0';
  }

  @override
  String get recordingAndTranscription => 'Snemanje in transkripcija';

  @override
  String get notificationsAndDisplay => 'Obvestila in prikaz';

  @override
  String get helpAndAbout => 'Pomoč in o aplikaciji';

  @override
  String get speakerTagPromptTitle => 'Pomagajte Omiju prepoznavati glasove';

  @override
  String get speakerTagPromptIsThisYou => 'Ste bili to vi?';

  @override
  String speakerTagPromptIsThisPerson(String name) {
    return 'Je to $name?';
  }

  @override
  String get speakerTagPromptWhoIsThis => 'Kdo je to?';

  @override
  String get speakerTagPromptThatsMe => 'To sem jaz';

  @override
  String get speakerTagPromptNotMe => 'Nisem jaz';

  @override
  String get speakerTagPromptSomeoneNew => 'Nekdo nov';

  @override
  String get speakerTagPromptDontKnow => 'Nekdo, ki ga ne poznam';

  @override
  String get speakerTagPromptNotSure => 'Nisem prepričan';

  @override
  String get speakerTagPromptPlayClip => 'Predvajaj posnetek';

  @override
  String get speakerTagPromptSaveVoicesTitle => 'Zapomni si glasove oseb, ki jih poimenuješ';

  @override
  String get speakerTagPromptSaveVoicesBody =>
      'Omi shrani kratek vzorec glasu, da jih naslednjič prepozna. To lahko kadar koli spremenite v Nastavitvah.';

  @override
  String get speakerTagPromptThanks => 'Hvala! Omi bo glasove prepoznaval vedno bolje.';

  @override
  String get speakerTagPromptNameHint => 'Ime osebe';

  @override
  String get speakerTagPromptClipUnavailable => 'Posnetka ni bilo mogoče predvajati';

  @override
  String get speakerTagPromptAnswerFailed => 'Shranjevanje ni uspelo. Poskusite znova.';

  @override
  String get voiceSettingsAskToTag => 'Prosi me za označevanje glasov';

  @override
  String get voiceSettingsAskToTagSubtitle => 'Občasno vas Omi vpraša, kdo je govoril v vaših nedavnih pogovorih';

  @override
  String get voiceSettingsSaveOthersSubtitle =>
      'Ko nekoga poimenujete, Omi shrani kratek vzorec glasu, da ga naslednjič prepozna';

  @override
  String get leaveBlank => 'Pustite prazno';

  @override
  String get mcpOAuthSetup =>
      'Na claude.ai dodajte prirojeni konektor in prilepite URL strežnika. Če Claude zahteva napredni OAuth Client ID, uporabite spodnjo vrednost in pustite skrivnost prazno — nikoli ne uporabljajte svojega MCP API ključa kot OAuth skrivnost.';

  @override
  String get claudeCode => 'Claude Code';

  @override
  String get addToClaudeCodeConfig => 'Dodaj v ~/.claude.json';

  @override
  String get claudeDesktopConnectorSetup =>
      'Na Claude Desktop → Settings → Connectors dodajte prirojeni konektor in prilepite URL strežnika. Če Claude zahteva napredni OAuth Client ID, uporabite spodnjo vrednost in pustite skrivnost prazno — nikoli ne uporabljajte svojega MCP API ključa kot OAuth skrivnost.';

  @override
  String get transcriptionUnavailableRecordingContinues =>
      'Transkripcije niso na voljo, snemanje se nadaljuje v napravi in bo obdelano pozneje';

  @override
  String transcriptionsPendingFraction(int pending, int total) {
    return 'Transkripcije v čakanju $pending/$total';
  }

  @override
  String get captureSourceCall => 'Klic';

  @override
  String get captureSourcePhoneMic => 'Mikrofon telefona';

  @override
  String captureStatusWithSource(String status, String source) {
    return '$status · $source';
  }

  @override
  String get resume => 'Nadaljuj';

  @override
  String get finish => 'Končaj';

  @override
  String get pendantPausedResumesWhenYouFinish => 'Obesek je ustavljen · nadaljuje, ko končate';

  @override
  String get pendantIsListeningTitle => 'Vaš obesek posluša';

  @override
  String get oneSourceAtATime => 'Omi snema samo iz enega vira hkrati.';

  @override
  String get recordWithPhoneInstead => 'Raje snemaj s telefonom';

  @override
  String get pendantPausesUntilYouFinish => 'Obesek je ustavljen, dokler ne končate';

  @override
  String get pendantPausesDuringCall => 'Obesek je med klicem ustavljen';

  @override
  String get keepUsingPendant => 'Še naprej uporabljaj obesek';

  @override
  String get recordWith => 'Snemaj z';

  @override
  String get moreWaysToRecord => 'Več načinov snemanja';

  @override
  String get openCall => 'Odpri klic';

  @override
  String get captureRecoveryBannerTitle => 'Omi ne pošilja zvoka';

  @override
  String get phoneRecordingBlockedByPendantBatch => 'Pred snemanjem s telefonom ustavite Transcribe Later na obesku.';

  @override
  String get captureNotTranscribing => 'Ni prepisa';

  @override
  String get captureAudioSavedTranscribesLater => 'Zvok shranjen, prepis pozneje';

  @override
  String get captureBannerTryReconnect => 'Poskusi znova povezati';

  @override
  String get captureBannerRetrySync => 'Ponovi sinhronizacijo';

  @override
  String get captureWedgeBleExplanation =>
      'Bluetooth-povezava z vašim Omijem se je ustavila, zato zvok ne prihaja v aplikacijo. Omi še naprej snema na napravi in se sinhronizira, ko se povezava obnovi. Ponovni poskus ponovno vzpostavi povezavo; če še naprej ne uspeva, preverite napravo v Nastavitve > Naprava.';

  @override
  String get captureConnecting => 'Povezovanje…';

  @override
  String get captureNoAudioDetail => 'Obesek je povezan, vendar do vašega telefona ne prihaja noben zvok';

  @override
  String get captureIngressNeedsReconnect => 'Zvok ne dosega aplikacije — znova priključite Omi';

  @override
  String get captureIngressNeedsReconnectExplanation =>
      'Aplikacija ne more več prejemati zvoka iz naprave Omi in ni uspela samodejno obnoviti povezave. Izklopite in znova priključite napravo — v nastavitvah naprave ali z izklopom in vklopom. Zvok, shranjen v napravi, se bo sinhroniziral pozneje.';

  @override
  String get captureStillRecording => 'Snemanje se nadaljuje';

  @override
  String get captureMicInUseElsewhere => 'Mikrofon uporablja druga aplikacija';

  @override
  String get captureMicInterruptedDetail =>
      'Klic ali druga aplikacija je prevzela mikrofon, zato Omi trenutno ne sliši. Omi bo sam nadaljeval, ko bo mikrofon prost. Vse, kar je bilo posneto prej, je varno.';

  @override
  String get captureCustomSttUnreachableDetail =>
      'Vaša storitev za pretvorbo govora v besedilo ni dosegljiva. Omi hrani zvok v tem telefonu in ga pošlje, ko bo storitev spet na voljo. Nič se ne izgubi.';

  @override
  String get captureStarting => 'Zaganjanje…';

  @override
  String get capturePhoneStorageFull => 'Pomnilnik telefona je poln';

  @override
  String get captureStorageAlmostFull => 'Pomnilnik je skoraj poln';

  @override
  String participantsSummaryUncounted(String name) {
    return '$name in drugi';
  }

  @override
  String get deviceOnboardingVoiceReplyTitle => 'Poslušajte Omijeve odgovore';

  @override
  String get deviceOnboardingVoiceReplySample => 'Razumem. Vaš naslednji sestanek se začne čez dvajset minut.';

  @override
  String get deviceOnboardingAllSetTitle => 'Vse je pripravljeno';

  @override
  String get deviceOnboardingAllSetSubtitle => 'Tapnite vrstico, da jo pregledate ali spremenite.';

  @override
  String get deviceOnboardingAllSetSinglePressBadge => '1×';

  @override
  String get deviceOnboardingAllSetDoublePressBadge => '2×';

  @override
  String get deviceOnboardingVoiceReplySubtitle => 'Ko vprašate z gumbom, lahko Omi glasno prebere svoj odgovor.';

  @override
  String get deviceOnboardingVoiceReplyPreviewIdle => 'Poslušaj svoj zadnji odgovor';

  @override
  String get deviceOnboardingVoiceReplyPreviewPlaying => 'Predvajam vaš zadnji odgovor ...';

  @override
  String deviceOnboardingVoiceReplyPreviewThroughDevice(String device) {
    return 'Prek $device';
  }

  @override
  String get deviceOnboardingVoiceReplyPreviewThroughPhoneSpeaker => 'Preko zvočnika telefona';

  @override
  String get deviceOnboardingVoiceReplyPreviewThroughCurrentOutput => 'Prek trenutnega zvočnega izhoda';

  @override
  String get deviceOnboardingVoiceReplyOffDescription => 'Odgovori ostanejo na zaslonu. Nič se ne govori.';

  @override
  String get deviceOnboardingVoiceReplyHeadphonesDescription =>
      'Zasebno. Govori samo prek AirPods, Bluetooth ali žičnih slušalk.';

  @override
  String get deviceOnboardingVoiceReplyAlwaysDescription => 'Uporablja zvočnik telefona, ko niso priključene slušalke.';

  @override
  String get deviceOnboardingVoiceReplyStatusOff => 'Omi bo molčal. Odgovori so še vedno prikazani v aplikaciji.';

  @override
  String deviceOnboardingVoiceReplyStatusHeadphonesConnected(String device) {
    return '$device povezan. Omi bo govoril tukaj.';
  }

  @override
  String get deviceOnboardingVoiceReplyStatusHeadphonesDisconnected =>
      'Slušalke niso priključene. Omi ostane tiho, dokler jih ne povežete.';

  @override
  String deviceOnboardingVoiceReplyStatusAlwaysHeadphones(String device) {
    return 'Igra prek $device.';
  }

  @override
  String get deviceOnboardingVoiceReplyStatusAlwaysSpeaker => 'Predvaja na glas prek zvočnika telefona.';

  @override
  String deviceOnboardingVoiceReplySettingsHint(String settings, String voiceResponse) {
    return 'To lahko kadar koli spremenite v $settings › $voiceResponse';
  }

  @override
  String deviceOnboardingAllSetReplayHint(String settings, String deviceSettings, String deviceTutorial) {
    return 'Predvajajte to turnejo kadar koli v $settings › $deviceSettings › $deviceTutorial';
  }

  @override
  String get deviceOnboardingVoiceReplyGenericHeadphones => 'Slušalke';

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
  String get usageTasks => 'Naloge';

  @override
  String get usageMonth => 'Ta mesec';

  @override
  String get usageYear => 'To leto';

  @override
  String get usageAll => 'Ves čas';

  @override
  String get usageNow => 'now';

  @override
  String get usageChatThisMonth => 'Chat this month';

  @override
  String get appearance => 'Videz';

  @override
  String get appearanceSystem => 'Sistem';

  @override
  String get appearanceLight => 'Svetlo';

  @override
  String get appearanceDark => 'Temno';

  @override
  String get chatDiscardRecording => 'Zavrzi';

  @override
  String get voiceQuestionNoSpeech => 'Nisem razumel — poskusite znova';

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
  String get searchPeople => 'Iskanje oseb';

  @override
  String addQueryAsNewPerson(String query) {
    return 'Dodaj \"$query\" kot novo osebo';
  }

  @override
  String showAllPeople(int count) {
    return 'Pokaži vse osebe ($count)';
  }

  @override
  String chatGreeting(String name) {
    return 'Živjo $name, vprašaj karkoli';
  }

  @override
  String get activity => 'Dejavnost';

  @override
  String get places => 'Kraji';

  @override
  String get recaps => 'Povzetki';

  @override
  String get recent => 'Nedavno';

  @override
  String get searchPartialFailure => 'Nekaterih rezultatov ni bilo mogoče naložiti';

  @override
  String get peopleSearchPlaceholder => 'Iskanje oseb';

  @override
  String get peopleNotHeardYet => 'Še ni slišano';

  @override
  String get peopleRecent => 'Nedavne';

  @override
  String get deletePeopleMessage =>
      'S tem odstranite njihove glasovne vzorce, dejanja ni mogoče razveljaviti. Njihove izjave v preteklih pogovorih postanejo neimenovani govorci.';

  @override
  String get personTalkTime => 'Čas govorjenja';

  @override
  String get personLastHeard => 'Nazadnje slišano';

  @override
  String deletePeopleTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Izbrišem osebe: $count?',
      one: 'Izbrišem 1 osebo?',
    );
    return '$_temp0';
  }

  @override
  String get peopleFilterNeedsVoice => 'Potreben glas';

  @override
  String peopleCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Oseb: $count',
      one: '1 oseba',
    );
    return '$_temp0';
  }

  @override
  String get noMatchingPeople => 'Ni ujemajočih se oseb';

  @override
  String get deselectAll => 'Prekliči izbor vseh';

  @override
  String get voiceRecognitionSettings => 'Prepoznavanje glasu';

  @override
  String get greetingMorning => 'Dobro jutro';

  @override
  String get greetingAfternoon => 'Dober dan';

  @override
  String get greetingEvening => 'Dober večer';

  @override
  String greetingWithName(String greeting, String name) {
    return '$greeting, $name';
  }

  @override
  String get whatDoYouWantToKnow => 'Kaj želite izvedeti?';

  @override
  String get askSuggestDecide => 'Kaj sem danes odločil?';

  @override
  String get askSuggestOwe => 'Kaj sem ljudem še dolžan?';

  @override
  String get askSuggestNotice => 'Kaj je opazil Omi?';

  @override
  String get pastChats => 'Prejšnji klepeti';

  @override
  String get newChat => 'Nov klepet';

  @override
  String get startFresh => 'Začni znova';

  @override
  String get noPastChats => 'Tu se prikažejo vaši klepeti z Omijem.';

  @override
  String get deleteChatQuestion => 'Izbrišem ta klepet?';

  @override
  String get deleteChatMessage => 'Iz prejšnjih klepetov bo za vedno izginil.';

  @override
  String get deleteChat => 'Izbriši klepet';

  @override
  String get appsAskWith => 'Vprašajte Omi z';

  @override
  String conversationsTodayCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count pogovorov danes.',
      one: '1 pogovor danes.',
      zero: 'Danes ni pogovorov.',
    );
    return '$_temp0';
  }

  @override
  String get meetingScreenshotsTitle => 'Kaj je bilo na zaslonu';

  @override
  String get meetingScreenshotFallbackCaption => 'Posnetek zaslona s tega sestanka';

  @override
  String get deleteMeetingScreenshotTitle => 'Izbrišem posnetek zaslona?';

  @override
  String get deleteMeetingScreenshotMessage =>
      'S tem boste posnetek zaslona odstranili iz zapiska tega sestanka. Tega ni mogoče razveljaviti.';

  @override
  String get conversationSummaryFailed => 'Povzetek ni uspel';

  @override
  String get reconnectionsRecent => 'Ponovne povezave (zadnjih 7 dni)';

  @override
  String get failedConnections => 'Neuspešne povezave';

  @override
  String get failedConnectionsRecent => 'Neuspešne povezave (zadnjih 7 dni)';

  @override
  String diagnosticsCountSincePairing(int count) {
    return '$count od seznanitve';
  }

  @override
  String get peopleFilterLowConfidence => 'Nizka zanesljivost';

  @override
  String get peopleFilterPinned => 'Pripeti';

  @override
  String peoplePinnedCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Pripetih: $count',
      one: '1 pripet',
    );
    return '$_temp0';
  }

  @override
  String get confidenceConfirmed => 'Potrjeno';

  @override
  String get confidenceLikely => 'Verjetno';

  @override
  String get confidenceUnverified => 'Nepreverjeno';

  @override
  String confidenceMeterLabel(String level) {
    return 'Zanesljivost: $level';
  }

  @override
  String confidenceReasonLabeled(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Označili ste $count-krat',
      one: 'Označili ste enkrat',
    );
    return '$_temp0';
  }

  @override
  String confidenceReasonPicked(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Izbrano v predlogih: $count',
      one: 'Izbrano v 1 predlogu',
    );
    return '$_temp0';
  }

  @override
  String confidenceReasonAutoConfirmed(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Potrdili ste $count samodejnih oznak',
      one: 'Potrdili ste 1 samodejno oznako',
    );
    return '$_temp0';
  }

  @override
  String get confidenceReasonAutoOnly => 'Samodejno označeno, še ni potrjeno';

  @override
  String get confidenceReasonNeverConfirmed => 'Nikoli potrjeno';

  @override
  String get confidenceReasonCorrected => 'Ujemanje ste popravili';

  @override
  String get confidenceReasonVoiceReady => 'glas shranjen';

  @override
  String get confidenceReasonNeedsVoice => 'še ni vzorca glasu';

  @override
  String get confidenceReasonNotHeard => 'še ni slišan';

  @override
  String get confidenceSheetTitle => 'Zanesljivost';

  @override
  String confidenceSummaryConfirmed(String name) {
    return 'Omi prepozna glas osebe $name, vi pa ste to potrdili.';
  }

  @override
  String confidenceSummaryLikely(String name) {
    return 'Omi običajno prepozna glas osebe $name, vendar ste ga potrdili le nekajkrat.';
  }

  @override
  String confidenceSummaryUnverified(String name) {
    return 'Osebe $name še niste označili ali potrdili, zato Omi ni prepričan, ali pozna glas te osebe.';
  }

  @override
  String get confidenceEvidenceHeader => 'Dokazi';

  @override
  String evidenceManualLabels(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Označili ste v pogovorih: $count',
      one: 'Označili ste v 1 pogovoru',
    );
    return '$_temp0';
  }

  @override
  String evidenceCardConfirms(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Da pri predlogih: $count',
      one: 'Da pri 1 predlogu',
    );
    return '$_temp0';
  }

  @override
  String evidenceCardPicks(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Izbrano v predlogih: $count',
      one: 'Izbrano v 1 predlogu',
    );
    return '$_temp0';
  }

  @override
  String evidenceAutoConfirmed(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Potrdili ste $count samodejnih oznak',
      one: 'Potrdili ste 1 samodejno oznako',
    );
    return '$_temp0';
  }

  @override
  String evidenceAutoCorrected(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Samodejnih oznak ste spremenili na drugo osebo: $count',
      one: '1 samodejno oznako ste spremenili na drugo osebo',
    );
    return '$_temp0';
  }

  @override
  String evidenceAutoUnconfirmed(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Samodejnih oznak še ni potrjenih: $count',
      one: '1 samodejna oznaka še ni potrjena',
    );
    return '$_temp0';
  }

  @override
  String get evidenceVoiceReady => 'Glasovni vzorec je pripravljen';

  @override
  String get evidenceNoVoice => 'Še ni glasovnega vzorca';

  @override
  String get evidenceNotHeard => 'Še ni slišan v pogovoru';

  @override
  String get evidenceNothing => 'Te osebe še niste označili ali potrdili';

  @override
  String get effectCountsALot => 'Zelo pomaga';

  @override
  String get effectCounts => 'Pomaga';

  @override
  String get effectCountsALittle => 'Malo pomaga';

  @override
  String get effectBarelyCounts => 'Komaj pomaga';

  @override
  String get effectCountsAgainst => 'Škodi';

  @override
  String get effectNeeded => 'Potrebno za raven Potrjeno';

  @override
  String get confidenceToReachConfirmed => 'Za raven Potrjeno';

  @override
  String confidenceNextVoice(String name) {
    return 'Omi potrebuje tudi glasovni vzorec osebe $name. Označite jo z vklopljeno možnostjo Zapomni si glasove.';
  }

  @override
  String confidenceIsConfirmed(String name) {
    return '$name: Potrjeno. Ničesar drugega ni treba storiti.';
  }

  @override
  String get confidenceFootnote =>
      'Oznake in potrditve, ki jih naredite vi, štejejo najbolj. Samodejne oznake štejejo malo, dokler jih ne potrdite.';

  @override
  String get personWhyConfidence => 'Zakaj?';

  @override
  String pinPersonTitle(String name) {
    return 'Pripni osebo $name';
  }

  @override
  String get pinAction => 'Pripni';

  @override
  String get unpinAction => 'Odpni';

  @override
  String personPinnedToast(String name) {
    return 'Oseba $name pripeta';
  }

  @override
  String personUnpinnedToast(String name) {
    return 'Oseba $name odpeta';
  }

  @override
  String whyConfidenceMenu(String level) {
    return 'Zakaj: $level?';
  }

  @override
  String deletePersonNamedTitle(String name) {
    return 'Izbrišem osebo $name?';
  }

  @override
  String deletePinnedPersonMessage(String name) {
    return 'Oseba $name je pripeta. Njeni glasovni vzorci bodo odstranjeni, Omi je ne bo več prepoznal, pretekli prepisi pa jo bodo prikazali kot neimenovanega govorca. Tega ni mogoče razveljaviti.';
  }

  @override
  String deleteNamedPerson(String name) {
    return 'Izbriši osebo $name';
  }

  @override
  String cleanUpUnsureCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Oseb, pri katerih Omi ni prepričan: $count',
      one: '1 oseba, pri kateri Omi ni prepričan',
    );
    return '$_temp0';
  }

  @override
  String get cleanUpBannerBody =>
      'Večinoma napačno slišana imena. Preglejte jih in odstranite tista, ki niso resnična.';

  @override
  String get reviewAction => 'Preglej';

  @override
  String get cleanUpTitle => 'Počisti';

  @override
  String cleanUpLead(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          'Omi ni prepričan glede teh oseb ($count). Večinoma so to napačno slišana imena iz prepisov. Odznačite vse, ki jih želite obdržati.',
      one: 'Omi ni prepričan glede te osebe. Odznačite jo, če jo želite obdržati.',
    );
    return '$_temp0';
  }

  @override
  String get cleanUpPinnedNote => 'Pripete osebe niso nikoli vključene v čiščenje.';

  @override
  String deletePeopleCountAction(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Izbriši osebe: $count',
      one: 'Izbriši 1 osebo',
    );
    return '$_temp0';
  }

  @override
  String peopleDeletedToast(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Izbrisanih oseb: $count',
      one: '1 oseba izbrisana',
    );
    return '$_temp0';
  }

  @override
  String get cleanUpNothingTitle => 'Ni kaj počistiti';

  @override
  String get cleanUpNothingMessage => 'Omi trenutno ni negotov glede nikogar.';

  @override
  String get selectAllSkipsPinned => 'Izberi vse preskoči pripete osebe. Izbrišite jih posamično na njihovi strani.';

  @override
  String get pinnedNotSelectable => 'Pripeto, ni mogoče izbrati';

  @override
  String get ignoredVoicesTitle => 'Prezrti glasovi';

  @override
  String get ignoredVoicesSubtitle => 'TV, podkasti in drugi glasovi, ki ste jih označili kot Ni oseba';

  @override
  String get ignoredVoicesEmpty => 'Ni prezrtih glasov';

  @override
  String get restoreAction => 'Obnovi';

  @override
  String get voiceRestoredToast => 'Omi vas bo morda znova vprašal o tem glasu';

  @override
  String get speakerTagPromptSomeoneElse => 'Nekdo drug…';

  @override
  String get speakerTagPromptNotAPerson => 'Ni oseba';

  @override
  String get speakerTagPromptNotSureAction => 'Nisem prepričan';

  @override
  String get speakerTagPromptThatsMeAction => 'To sem jaz';

  @override
  String get speakerTagPromptClosestVoices => 'Najbližji glasovi';

  @override
  String get speakerTagPromptRecentPeople => 'Ljudje, s katerimi ste se nedavno pogovarjali';

  @override
  String get voiceMatchClose => 'Tesno ujemanje';

  @override
  String get voiceMatchPossible => 'Možno ujemanje';

  @override
  String get voiceMatchWeak => 'Šibko ujemanje';

  @override
  String voiceMatchMeterLabel(String level) {
    return 'Ujemanje glasu: $level';
  }

  @override
  String get speakerTagPromptHintIdentify => 'Vaš odgovor bo Omiju pomagal prepoznati ta glas naslednjič.';

  @override
  String get speakerTagPromptHintOwner => 'Vaš odgovor označi samo predvajani odlomek.';

  @override
  String speakerTagPromptSavedAs(String name) {
    return 'Shranjeno kot $name';
  }

  @override
  String get speakerTagPromptSavedAsYou => 'Shranjeno kot vi';

  @override
  String get speakerTagPromptIgnoredNote => 'Omi vas o tem glasu ne bo več spraševal';

  @override
  String speakerTagPromptLabeledToast(String name) {
    return 'Označeno kot $name';
  }

  @override
  String get speakerTagPromptLabeledYouToast => 'Označeno kot vi';

  @override
  String get speakerTagPromptNotAPersonToast => 'Označeno kot ni oseba';

  @override
  String get speakerTagPromptRejectedToast => 'Oznaka odstranjena';

  @override
  String get whoIsItTitle => 'Kdo je to?';

  @override
  String get newPersonEllipsis => 'Nova oseba…';

  @override
  String addNamedPersonAction(String name) {
    return 'Dodaj „$name“';
  }

  @override
  String get everyoneHeader => 'Vsi';

  @override
  String speakerSuggestionChip(String name) {
    return '$name?';
  }

  @override
  String get speakerSuggestionAppliesToSpeaker => 'Velja za vse vrstice tega govorca';

  @override
  String get collapseAction => 'Strni';

  @override
  String get speakerTagPromptNotMeAction => 'Nisem jaz';

  @override
  String confidenceNextLabels(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Označite jih še v $count pogovorih.',
      one: 'Označite jih še v 1 pogovoru.',
    );
    return '$_temp0';
  }

  @override
  String siriShortcutsSetupHint(String askPhrase, String questionPhrase) {
    return 'Vklopite Omi v Bližnjice → Siri. Recite «$askPhrase» ali «$questionPhrase» in nato postavite svoje vprašanje.';
  }

  @override
  String siriShortcutsSearchHint(String searchPhrase) {
    return ' Lahko rečete tudi «$searchPhrase for what I did today».';
  }

  @override
  String get updateOmi => 'Posodobi Omi';

  @override
  String updateVersionReady(String version) {
    return 'Različica $version je pripravljena';
  }

  @override
  String updateReadyToast(String version) {
    return 'Omi $version je pripravljen';
  }

  @override
  String get updateAvailableTitle => 'Na voljo je posodobitev';

  @override
  String get updateAvailableMessage => 'Nova različica aplikacije Omi je pripravljena, s popravki in izboljšavami.';

  @override
  String get updateRequiredTitle => 'Potrebna je posodobitev';

  @override
  String get updateRequiredMessage =>
      'Ta različica aplikacije Omi ni več podprta. Posodobite jo, da boste lahko še naprej snemali in sinhronizirali.';

  @override
  String get exportingAllData =>
      'Izvažanje vaših podatkov… Omi naj ostane odprt; pri velikih računih lahko traja nekaj minut.';

  @override
  String transcriptSpeakerCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Govorci: $count',
      one: '1 govorec',
    );
    return '$_temp0';
  }

  @override
  String get autoRemoveSyncedCopiesTitle => 'Samodejno odstrani sinhronizirane kopije';

  @override
  String autoRemoveSyncedCopiesDays(int days) {
    return 'Sinhronizirane kopije se izbrišejo po $days dneh';
  }

  @override
  String autoRemoveSyncedCopiesDescription(int days) {
    return 'Izbriše lokalne kopije $days dni po sinhronizaciji. Oblačne kopije ostanejo ohranjene.';
  }

  @override
  String speakerLabelLinesLabeled(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Označene vrstice: $count',
      one: 'Označena 1 vrstica',
    );
    return '$_temp0';
  }

  @override
  String speakerLabelVoiceStatus(String state) {
    String _temp0 = intl.Intl.selectLogic(
      state,
      {
        'learned': 'Glas je naučen',
        'pending': 'Učenje glasu…',
        'disabled': 'Shranjevanje glasu je izklopljeno',
        'other': 'Glas še ni naučen',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerLabelVoiceDetail(String state, String name) {
    String _temp0 = intl.Intl.selectLogic(
      state,
      {
        'learned': 'Omi bo osebo $name prepoznal prihodnjič.',
        'pending': 'To traja nekaj sekund.',
        'disabled': 'V nastavitvah vklopite shranjevanje glasov, da bo Omi lahko prepoznal osebo $name.',
        'other': 'Omi potrebuje več jasnega govora osebe $name in bo poskušal še naprej.',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerLabelEarlierMatches(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Najden v prejšnjih pogovorih: $count',
      one: 'Najden v 1 prejšnjem pogovoru',
    );
    return '$_temp0';
  }

  @override
  String speakerLabelText(String part, String name) {
    String _temp0 = intl.Intl.selectLogic(
      part,
      {
        'likely': 'Verjetno',
        'soundsLike': 'Zveni kot $name',
        'notPerson': 'Ni $name',
        'alsoTitle': 'Je to tudi $name?',
        'alsoBody': 'Omi je našel isti glas v prejšnjih pogovorih.',
        'confirmed': 'Potrdili ste to oznako',
        'other': 'Preglej',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerLabelTalkTime(String duration) {
    return '$duration tega glasu';
  }

  @override
  String get findDeviceNoneTitle => 'Nismo našli tvojega Omi';

  @override
  String get findDeviceNoneMessage => 'Vklopite ga in ga držite blizu telefona.';

  @override
  String get startupFailedDetails => 'Podrobnosti';

  @override
  String get couldNotLoadApiKeys => 'Ključev API ni bilo mogoče naložiti.';

  @override
  String get speakerTagPromptNoAction => 'Ne…';

  @override
  String get diagnosticsRightNow => 'Trenutno';

  @override
  String get diagnosticsLast7Days => 'Zadnjih 7 dni';

  @override
  String get diagnosticsConnectedFor => 'Povezano';

  @override
  String get diagnosticsVerdictReconnects => 'Samodejno se ponovno poveže';

  @override
  String diagnosticsVerdictReconnectsDetail(String duration) {
    return 'Kratki izpadi, vsakič nazaj v približno $duration';
  }

  @override
  String get diagnosticsVerdictNoDrops => 'Ta teden brez izpadov';

  @override
  String get diagnosticsVerdictTrouble => 'Težave s povezovanjem';

  @override
  String diagnosticsVerdictTroubleDetail(int count) {
    return 'Neuspešne povezave v zadnjih 24 urah: $count';
  }

  @override
  String get diagnosticsDrops => 'Izpadi';

  @override
  String diagnosticsDropsPerHour(int count) {
    return 'približno $count na uro';
  }

  @override
  String get diagnosticsLongestGap => 'Najdaljši premor';

  @override
  String diagnosticsSincePairingSummary(int drops, int failed) {
    return 'Od seznanitve: $drops ponovnih povezav, $failed neuspelih povezav.';
  }

  @override
  String diagnosticsLastDuration(String duration) {
    return 'Zadnjih $duration';
  }

  @override
  String get chatReplyOffline => 'Povezava ni uspela. Preverite povezavo in poskusite znova.';

  @override
  String get chatReplyServerError => 'Na naši strani je šlo nekaj narobe. Poskusite znova.';

  @override
  String get chatReplyTimeout => 'Odgovor je trajal predolgo. Poskusite znova.';

  @override
  String get chatReplyNotSignedIn => 'Niste prijavljeni. Prijavite se in poskusite znova.';

  @override
  String get chatAppsLoadFailed => 'Aplikacij za klepet ni bilo mogoče naložiti. Poskusite znova.';

  @override
  String get assistantVoiceSettingsTitle => 'Glas';

  @override
  String get assistantVoice => 'Glas pomočnika';

  @override
  String get voiceSharedAcrossDevices => 'Vaša izbira glasu je skupna mobilni in namizni aplikaciji.';

  @override
  String get readChatRepliesAloud => 'Naglas beri odgovore klepeta';

  @override
  String get readChatRepliesAloudDescription => 'Govori le, ko to dovoli \"Glasovni odgovor\".';

  @override
  String get voicePreviewSample => 'Živjo, sem Omi. To je moj glas.';

  @override
  String get peopleStatsIncomplete => 'Števila so lahko nepopolna.';

  @override
  String get previousDay => 'Prejšnji dan';

  @override
  String get nextDay => 'Naslednji dan';

  @override
  String noTasksOnDate(Object date) {
    return 'Ni opravil za $date';
  }

  @override
  String get reprocessingConversationProgress => 'Ponovna obdelava pogovora…';

  @override
  String get conversationReprocessed => 'Pogovor posodobljen';

  @override
  String get loadingTranscript => 'Nalaganje prepisa…';

  @override
  String get transcriptLoadFailed => 'Prepisa ni bilo mogoče naložiti.';

  @override
  String get processingConversationProgress => 'Obdelava pogovora…';

  @override
  String get conversationProcessingFailedMessage => 'Tega pogovora ni bilo mogoče obdelati.';

  @override
  String get waitForReprocessing => 'Počakajte, da se ponovna obdelava konča.';

  @override
  String get unnamedSpeakerLabel => 'Govorec';

  @override
  String get unresolvedSpeakersNotice => 'Oznake govorcev se morda ne ujemajo med posnetki tega pogovora.';

  @override
  String get unresolvedSpeakersTitle => 'O oznakah govorcev';

  @override
  String get unresolvedSpeakersMessage =>
      'Omi ni mogel ločiti drugih glasov med posnetki. Tapnite oznako govorca, da poimenujete, kdo govori.';

  @override
  String get nameSpeakerTitle => 'Poimenujte govorca';

  @override
  String get playbackPreparingAudio => 'Pripravljanje zvoka…';

  @override
  String get playbackBackToCurrent => 'Nazaj na trenutno';

  @override
  String get playbackAudioUnavailable => 'Zvok ni na voljo';

  @override
  String get playbackAudioLoadFailed => 'Zvoka ni bilo mogoče naložiti';

  @override
  String get playbackAudioNetworkFailed => 'Preverite povezavo';

  @override
  String get dismiss => 'Skrij';

  @override
  String get showOnLockScreen => 'Prikaži na zaklenjenem zaslonu';

  @override
  String get accountDeletionInProgressSignInAgain =>
      'Ta račun se briše. Prijavite se z drugim računom ali počakajte nekaj minut in poskusite znova.';

  @override
  String get onboardingSetupTitle => 'Nastavljamo vaš Omi';

  @override
  String get onboardingSetupSubtitle => 'Daj Omiju trenutek za prilagoditev';

  @override
  String get onboardingSetupStepWorkspace => 'Pripravljamo vaš delovni prostor';

  @override
  String get onboardingSetupStepLanguage => 'Prilagajamo prepis vašemu jeziku';

  @override
  String get onboardingSetupStepMemory => 'Nastavljamo vaš spomin';

  @override
  String get onboardingSetupStepDevices => 'Povezujemo vaše naprave';

  @override
  String get onboardingSetupStepPersonalize => 'Prilagajamo vašo izkušnjo';

  @override
  String get onboardingRatingPromptTitle => 'Vam je Omi všeč?';

  @override
  String get onboardingRatingPromptYes => 'Da';

  @override
  String get onboardingRatingPromptNo => 'Ne';

  @override
  String get partialRecording => 'Delni posnetek';

  @override
  String get importTranscriptFiles => 'Datoteke prepisov';

  @override
  String get importTranscriptFilesDescription => 'Izberite prepise SRT, VTT ali TXT ali datoteko ZIP z njimi';

  @override
  String get importTooManyAttempts => 'Trenutno je preveč uvozov. Poskusite znova pozneje.';

  @override
  String get importFileTooLarge => 'Ta datoteka je prevelika za uvoz.';

  @override
  String get importUnsupportedFileType => 'Te vrste datoteke ni mogoče uvoziti.';

  @override
  String get reviewTitle => 'Pregled';

  @override
  String get reviewEntryTitle => 'Vprašanja za vas';

  @override
  String reviewRemaining(int count) {
    return 'Še $count';
  }

  @override
  String get reviewQuestionSpeaker => 'Kdo je to rekel?';

  @override
  String reviewQuestionSamePerson(String name) {
    return 'Ista oseba kot »$name«?';
  }

  @override
  String get reviewSpellingContext => 'Kontekst pogovora';

  @override
  String get reviewQuestionSpelling => 'Kako se to piše?';

  @override
  String get reviewPlayClip => 'Predvajaj posnetek';

  @override
  String get reviewStopClip => 'Ustavi posnetek';

  @override
  String get reviewOpenDetailsHint => 'Odpre podrobnosti';

  @override
  String get reviewAnswerMe => 'Jaz';

  @override
  String get reviewAnswerOther => 'Drugo';

  @override
  String get reviewAddTask => 'Dodaj nalogo';

  @override
  String get reviewAnswerFailed => 'Odgovora ni bilo mogoče shraniti. Poskusite znova.';

  @override
  String reviewAnswersConversations(int count) {
    return 'Ta odgovor označi pogovore: $count';
  }

  @override
  String get reviewUnknownSpeaker => 'Neznan govorec';

  @override
  String get reviewNewPersonName => 'Njihovo ime';

  @override
  String get reviewSomeoneElse => 'Nekdo drug …';

  @override
  String get reviewConfirm => 'Potrdi';

  @override
  String reviewConfirmPerson(String name) {
    return 'Potrdi: $name';
  }

  @override
  String get reviewNotSure => 'Nisem prepričan';

  @override
  String get reviewOpenConversation => 'Pogovor';

  @override
  String get reviewTaskField => 'Naloga';

  @override
  String get reviewDue => 'Rok';

  @override
  String get reviewNoDate => 'Brez';

  @override
  String get reviewProject => 'Projekt';

  @override
  String get reviewReasonAlreadyDone => 'Že opravljeno';

  @override
  String get reviewReasonNotMine => 'Ni moja';

  @override
  String get reviewReasonNotUseful => 'Ni uporabno';

  @override
  String get reviewYesMerge => 'Da, združi';

  @override
  String reviewConversationCount(int count) {
    return 'Pogovori: $count';
  }

  @override
  String get reviewSpellingCustom => 'Vpišite';

  @override
  String get reviewLoadFailed => 'Vaših vprašanj ni bilo mogoče naložiti.';

  @override
  String get reviewCaughtUpTitle => 'Ni nič za odgovoriti';

  @override
  String get reviewCaughtUpBody => 'Omi bo tukaj spraševal le, kadar vas bo potreboval.';

  @override
  String get reviewRecentChanges => 'Nedavne spremembe';

  @override
  String get reviewChangeAfter => 'Potem';

  @override
  String get reviewChangeBefore => 'Prej';

  @override
  String get reviewChangeRemoved => 'Odstranjeno z aktivnega seznama';

  @override
  String get reviewChangesIntro => 'Kaj je Omi sam spremenil v zadnjih 30 dneh. Razveljavite vse, kar se zdi napačno.';

  @override
  String get reviewChangeUndone => 'Razveljavljeno. Omi tega ne bo ponovil sam.';

  @override
  String get reviewChangeFailed => 'Te spremembe ni bilo mogoče posodobiti. Poskusite znova.';

  @override
  String get reviewChangesLoadFailed => 'Nedavnih sprememb ni bilo mogoče naložiti.';

  @override
  String get reviewNoChangesTitle => 'Še ni sprememb';

  @override
  String get reviewNoChangesBody => 'Ko bo Omi uredil vaše zapiske, se bodo spremembe pojavile tukaj.';

  @override
  String get reviewChangesSectionTerms => 'Imena in izrazi';

  @override
  String get reviewChangesSectionTitles => 'Naslovi in povzetki';

  @override
  String get reviewChangesSectionOther => 'Druge spremembe';

  @override
  String get reviewChangeUndoAll => 'Razveljavi vse';

  @override
  String get reviewChangeViewConversation => 'Prikaži pogovor';

  @override
  String reviewChangesUndoPartial(int failed, int total) {
    return 'Razveljavitev $failed od $total ni uspela. Poskusite znova.';
  }

  @override
  String get reviewShowMore => 'Pokaži več';

  @override
  String get entityKeptCurrent => 'Posodablja Omi';

  @override
  String get entityNotRight => 'Ni prav?';

  @override
  String get entityCorrectionTitle => 'Kaj ni prav?';

  @override
  String get entityCorrectionHint => 'Povejte Omiju, kaj naj popravi';

  @override
  String get entityCorrectionSaved => 'Hvala. Omi bo to popravil.';

  @override
  String get entityCorrectionFailed => 'Popravka ni bilo mogoče poslati. Poskusite znova.';

  @override
  String get entityLoadFailed => 'Te strani ni bilo mogoče naložiti.';

  @override
  String get entityProject => 'Projekt';

  @override
  String get entityProjects => 'Projekti';

  @override
  String get entityDecisions => 'Odločitve';

  @override
  String get entityOpenTasks => 'Odprte naloge';

  @override
  String get entityOpenThreads => 'Odprte teme';

  @override
  String entityWaitingOn(String name) {
    return 'Čakamo na: $name';
  }

  @override
  String entityDue(String date) {
    return 'Rok: $date';
  }

  @override
  String get entityWhatOmiKnows => 'Kaj Omi ve';

  @override
  String get entityRecentConversations => 'Nedavni pogovori';

  @override
  String get tasksNoProject => 'Brez projekta';

  @override
  String get tasksGroupByProject => 'Združi po projektu';

  @override
  String get tasksGroupByDate => 'Združi po datumu';

  @override
  String get dreamReportTitle => 'Poročilo Dream';

  @override
  String get dreamReportLiveBanner => 'Dream te spremembe uporabi sam. Vsako lahko razveljavite v Nedavnih spremembah.';

  @override
  String get dreamReportRunNow => 'Zaženi zdaj';

  @override
  String get dreamReportRunLimit => 'Danes ni več ročnih zagonov';

  @override
  String get dreamReportRunInProgress => 'Tek že poteka. Poskusite znova čez minuto.';

  @override
  String get dreamReportRunFailed => 'Dream ni bilo mogoče zagnati. Poskusite znova.';

  @override
  String get dreamReportIdle => 'Zaenkrat ni nič novega za pregled.';

  @override
  String get dreamReportLoadFailed => 'Poročila Dream ni bilo mogoče naložiti.';

  @override
  String get dreamReportEmptyTitle => 'Še ni tekov';

  @override
  String get dreamReportEmptyBody =>
      'Dream izvede prehod v ozadju, ko se nabere dovolj nove dejavnosti, ali kadar se dotaknete Zaženi zdaj.';

  @override
  String get dreamReportScheduled => 'Načrtovano';

  @override
  String get dreamReportManual => 'Ročno';

  @override
  String dreamReportFailed(String error) {
    return 'Ni uspelo ($error)';
  }

  @override
  String get dreamReportTimedOut => 'Ustavljeno ob časovni omejitvi';

  @override
  String get dreamReportNothingFound => 'Nič za popraviti';

  @override
  String get dreamReportWouldFix => 'Bi popravil';

  @override
  String get dreamReportFixed => 'Popravljeno';

  @override
  String get dreamReportWouldAsk => 'Bi vas vprašal';

  @override
  String get dreamReportWouldSuggestTasks => 'Bi predlagal opravila';

  @override
  String get dreamReportLearnedWords => 'Naučene besede';

  @override
  String get dreamReportDeletedItem => 'Izbrisan element';

  @override
  String dreamReportRunsLeft(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Danes je ostalo $count ročnih zagonov',
      one: 'Danes je ostal 1 ročni zagon',
    );
    return '$_temp0';
  }

  @override
  String dreamReportFound(int fixes, int asks) {
    String _temp0 = intl.Intl.pluralLogic(
      fixes,
      locale: localeName,
      other: '$fixes popravkov',
      one: '1 popravek',
    );
    String _temp1 = intl.Intl.pluralLogic(
      asks,
      locale: localeName,
      other: '$asks predlogov',
      one: '1 predlog',
    );
    return '$_temp0 · $_temp1';
  }

  @override
  String get speakerTagPromptExcerptSaved => 'Odgovor shranjen za ta odlomek.';

  @override
  String get pinPersonDescription => 'Pripete osebe ostanejo na vrhu vašega seznama Ljudje in jih ne odstrani Počisti.';

  @override
  String get chatAppsProblemFailed => 'Nekaj je šlo narobe. Poskusite znova.';

  @override
  String chatAppsIsConnected(String app) {
    return '$app je povezan';
  }

  @override
  String get chatAppsRefreshFailed => 'Osvežitev ni uspela. Prikazujemo zadnje znane podatke.';

  @override
  String chatAppsReadOnlyBanner(String app) {
    return 'Samo za branje. Omiju odgovorite v aplikaciji $app.';
  }

  @override
  String get chatAppsWaitlistConfirmed => 'Hvala. WhatsApp se bo pojavil tukaj, ko bo pripravljen.';

  @override
  String get chatAppsUseTelegramForNow => 'Za zdaj uporabi Telegram';

  @override
  String chatAppsCouldNotOpen(String app) {
    return 'Aplikacije $app ni bilo mogoče odpreti. Preverite, ali je nameščena, in poskusite znova.';
  }

  @override
  String get chatAppsTryPromise => 'Kaj sem včeraj obljubil Samu?';

  @override
  String get chatAppsDoesSave => 'Shranjuje spomine in upravlja vaša opravila';

  @override
  String get chatAppsOnTheList => 'Na seznamu';

  @override
  String get chatAppsNoChatsTitle => 'Še ni klepetov';

  @override
  String chatAppsInChannel(String app) {
    return 'V aplikaciji $app';
  }

  @override
  String get chatAppsConnectTelegramMessage => 'Omi bo odprl Telegram z zasebno povezavo, ki je samo za vas.';

  @override
  String get chatAppsOpenMessages => 'Odpri Sporočila';

  @override
  String chatAppsDisconnectTitle(String app) {
    return 'Želite prekiniti povezavo z $app?';
  }

  @override
  String get chatAppsPrivateMemoriesSubtitle =>
      'Zdravje, denar in vse, kar ste označili kot zasebno, ostane zunaj klepetalnih aplikacij.';

  @override
  String get chatAppsConnectIMessageMessage =>
      'Pošljite Omi eno sporočilo s številke, ki jo želite uporabljati. Koda v njem poveže to številko z vašim računom.';

  @override
  String get chatAppsWhatsAppMessage =>
      'Delamo na tem, da Omi pride v WhatsApp. Ko bo pripravljen, se bo pojavil tukaj.';

  @override
  String chatAppsNoChatsMessage(String app) {
    return 'Klepeti z Omi v aplikaciji $app se prikažejo tukaj.';
  }

  @override
  String get chatAppsViewChats => 'Prikaži klepete';

  @override
  String chatAppsDisconnectMessage(String app) {
    return 'Omi ne bo več odgovarjal v aplikaciji $app in bo izbrisal zgodovino klepetov, ki jo hrani zanjo. Sporočila, ki so že v aplikaciji $app, ostanejo tam.';
  }

  @override
  String chatAppsReadOnlyFooter(String app) {
    return 'Ti klepeti so tu samo za branje. Odgovorite v aplikaciji $app.';
  }

  @override
  String get chatAppsAddToContacts => 'Dodaj Omi med stike';

  @override
  String get chatAppsProPerkContext => 'Omi si zapomni kontekst v vseh aplikacijah';

  @override
  String get chatAppsWhatsAppMeantime => 'Telegram in iMessage že delujeta, z enakimi spomini in opravili.';

  @override
  String get chatAppsComingLater => 'Kmalu';

  @override
  String get chatAppsProblemRateLimited => 'Preveč poskusov. Počakajte minuto in poskusite znova.';

  @override
  String get chatAppsMessage => 'Sporočilo';

  @override
  String chatAppsOpenApp(String app) {
    return 'Odpri $app';
  }

  @override
  String get chatAppsTelegramSubtitle => 'Nastavitev z dvema dotikoma';

  @override
  String get chatAppsLoadFailedTitle => 'Klepetalnih aplikacij ni bilo mogoče naložiti';

  @override
  String get chatAppsInsights => 'Vpogledi od Omi';

  @override
  String chatAppsShowInAppOff(String app) {
    return 'Izklopljeno: vidite jih samo v aplikaciji $app.';
  }

  @override
  String get chatAppsProPerkText => 'Pišite Omi iz Telegrama in iMessagea';

  @override
  String get chatAppsVoiceNotesSubtitle => 'Pošljite glasovno sporočilo in Omi bo odgovoril.';

  @override
  String get chatAppsPartOfPro => 'Klepetalne aplikacije so del paketa Omi Pro';

  @override
  String get chatAppsMessagesApp => 'Sporočila';

  @override
  String get chatAppsTelegramOtherDevice => 'Telegram na drugi napravi?';

  @override
  String get chatAppsHeroMessage =>
      'Vprašajte o svojem dnevu, shranjujte spomine in upravljajte opravila iz Telegrama ali iMessagea. Vaši klepeti ostanejo v aplikaciji, ki jo uporabljate, Omi pa si zapomni, o čem ste se pogovarjali, povsod.';

  @override
  String get chatAppsTryRemind => 'Opomni me, naj v nedeljo pokličem mamo';

  @override
  String get chatAppsChannelsTitle => 'Klepetalne aplikacije';

  @override
  String get chatAppsDoesAnswer => 'Odgovarja na vprašanja o vaših pogovorih in spominih';

  @override
  String chatAppsChannelChats(String app) {
    return 'Klepeti v aplikaciji $app';
  }

  @override
  String get chatAppsIncludedWithPro => 'VKLJUČENO V OMI PRO';

  @override
  String get chatAppsLink => 'Povezava';

  @override
  String get chatAppsNeverMessagesOthers => 'Nikoli ne piše drugim namesto vas';

  @override
  String get chatAppsNotConnectedTitle => 'Ni povezano';

  @override
  String get chatAppsTelegramPrivacyNote =>
      'Vaše klepete z Omi hrani tudi Telegram. Omi odgovarja samo vam, nikoli drugim, povezavo pa lahko kadar koli prekinete.';

  @override
  String get chatAppsProblemOffline => 'Ste brez povezave. Preverite povezavo in poskusite znova.';

  @override
  String get chatAppsIMessageSubtitle => 'Pošljite Omi sporočilo s svoje telefonske številke';

  @override
  String get chatAppsPrivateMemories => 'Zasebne spomine obdrži v aplikaciji';

  @override
  String get chatAppsConnectTelegramTitle => 'Poveži Telegram';

  @override
  String get chatAppsInsightsSubtitle => 'Naj vam Omi tu pošlje povzetek ali vpogled.';

  @override
  String get chatAppsTelegramWaiting => 'Čakamo, da v Telegramu tapnete Začni …';

  @override
  String get chatAppsEntrySubtitle => 'Pogovarjajte se z Omi v aplikacijah, ki jih vsak dan že uporabljate.';

  @override
  String chatAppsConnectedAs(String handle) {
    return 'Povezano kot $handle';
  }

  @override
  String get chatAppsProPerkSave => 'Shranjujte spomine in upravljajte opravila kar iz klepeta';

  @override
  String get chatAppsConnectIMessageTitle => 'Pošljite sporočilo za povezavo';

  @override
  String get chatAppsWaitingMessage =>
      'Pošljite sporočilo v aplikaciji Sporočila. Ta zaslon se posodobi, takoj ko ga Omi prejme.';

  @override
  String get chatAppsShowInApp => 'Prikaži te klepete v aplikaciji Omi';

  @override
  String get chatAppsCodeExpiredMessage => 'Pridobite novo kodo in jo pošljite iz aplikacije Sporočila.';

  @override
  String get chatAppsNoMessages => 'Ni sporočil';

  @override
  String get chatAppsHeroTitle => 'Klepetajte z Omi tam, kjer že klepetate';

  @override
  String get chatAppsEntryRowSubtitle => 'Telegram, iMessage in več';

  @override
  String chatAppsCodeExpiresIn(String time) {
    return 'Koda poteče čez $time';
  }

  @override
  String get chatAppsNotConnectedMessage => 'Povezava s to klepetalno aplikacijo je bila prekinjena.';

  @override
  String get chatAppsRepliesOnlyNote => 'Omi odgovarja samo vam. Nikoli ne piše prvi.';

  @override
  String chatAppsDisconnectFooter(String app) {
    return 'Ko prekinete povezavo, se izbriše zgodovina, ki jo Omi hrani za $app.';
  }

  @override
  String chatAppsReplyThereAnytime(String app) {
    return 'Kadar koli pišite Omi v aplikaciji $app.';
  }

  @override
  String get chatAppsTryAsking => 'Poskusite vprašati';

  @override
  String get chatAppsTelegramStepReturn => 'Vrnite se sem. Potrdili bomo, da je delovalo.';

  @override
  String get chatAppsDoesFiles => 'Pošilja in prejema datoteke, fotografije in glasovna sporočila';

  @override
  String get chatAppsTryWeek => 'Povzemi moj teden v treh vrsticah';

  @override
  String chatAppsChannelFooter(String app) {
    return 'Vaši klepeti v aplikaciji $app ostanejo v aplikaciji $app. Omi še vedno ve, o čem ste se pogovarjali v aplikaciji in v drugih klepetalnih aplikacijah.';
  }

  @override
  String get chatAppsWhatsAppTitle => 'WhatsApp prihaja';

  @override
  String get chatAppsCodeExpiredTitle => 'Ta koda je potekla';

  @override
  String get chatAppsProblemUnavailable => 'Klepetalne aplikacije za vaš račun še niso na voljo.';

  @override
  String get chatAppsWhatOmiDoes => 'Kaj Omi počne v klepetalnih aplikacijah';

  @override
  String get chatAppsVoiceNotes => 'Glasovna sporočila';

  @override
  String get chatAppsNotAvailableYet => 'Še ni na voljo';

  @override
  String get chatAppsOpenMessagesAgain => 'Ponovno odpri Sporočila';

  @override
  String chatAppsConnectedOn(String date) {
    return 'Povezano $date';
  }

  @override
  String get chatAppsWaitingTitle => 'Čakamo na vaše sporočilo';

  @override
  String get chatAppsEntryTitle => 'Klepet z Omi';

  @override
  String get chatAppsTelegramStepOpen => 'Spodaj tapnite Odpri Telegram';

  @override
  String get chatAppsShowInAppOn => 'Vklopljeno: v aplikaciji Omi se prikažejo kot klepeti samo za branje.';

  @override
  String chatAppsDisconnectChannel(String app) {
    return 'Prekini povezavo z $app';
  }

  @override
  String get chatAppsTelegramStepStart => 'V klepetu z Omi tapnite Začni';

  @override
  String get chatAppsLocked => 'Zahteva Omi Pro';

  @override
  String chatAppsIMessageBody(String code) {
    return 'Živjo Omi, koda za povezavo $code';
  }

  @override
  String chatAppsChatIn(String app) {
    return 'Klepet v aplikaciji $app';
  }

  @override
  String get chatAppsContactsApp => 'Stiki';

  @override
  String get chatAppsCodeNote => 'Koda deluje samo enkrat in poteče čez 10 minut.';

  @override
  String get chatAppsMoreComing => 'Prihajajo še druge aplikacije.';

  @override
  String get chatAppsInTheMeantime => 'Medtem';

  @override
  String get chatAppsGetNewCode => 'Pridobi novo kodo';

  @override
  String get chatAppsNotifyMe => 'Obvesti me';

  @override
  String get chatAppsPrefilled => 'Že izpolnjeno';

  @override
  String chatAppsTextThisTo(String address) {
    return 'Se ni odprlo? Pošljite to na $address';
  }

  @override
  String get chatAppsLinkExpired => 'Povezava je potekla. Tapnite Odpri Telegram za novo.';

  @override
  String chatAppsIMessageTo(String address) {
    return 'Za: Omi · $address';
  }

  @override
  String get chatAppsOmiPro => 'OMI PRO';

  @override
  String reviewProposalCloseTask(String task) {
    return 'Označim »$task« kot opravljeno?';
  }

  @override
  String reviewProposalRetireTask(String task) {
    return 'Odstranim opravilo »$task«?';
  }

  @override
  String reviewProposalMergePeople(String name, String other) {
    return 'Ali je »$name« ista oseba kot »$other«?';
  }

  @override
  String get reviewProposalMergeMemories => 'Združim dva podvojena spomina?';

  @override
  String get reviewProposalMemory => 'Posodobim ta spomin?';

  @override
  String reviewProposalEntitySummary(String name) {
    return 'Posodobim povzetek za »$name«?';
  }

  @override
  String get reviewProposalGeneric => 'Uporabim ta predlagani popravek?';

  @override
  String get reviewProposalApply => 'Uporabi';

  @override
  String get reviewProposalSuggested => 'Predlagano';

  @override
  String get reviewQuestionOutOfDate => 'To vprašanje je zastarelo, zato se ni nič spremenilo.';

  @override
  String get reviewProposalConflict =>
      'To se je spremenilo, odkar je Dream to predlagal, zato ni bilo nič uporabljeno.';

  @override
  String itemLinkListTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count postavk',
      one: '1 postavka',
      zero: 'Ni postavk',
    );
    return '$_temp0';
  }

  @override
  String get paywallRecommended => 'Priporočeno';

  @override
  String get paywallNoPlans => 'Plans aren\'t available right now. Try again in a minute.';

  @override
  String get paywallOtherPlans => 'Oglejte si vse načrte';

  @override
  String get paywallComparePlans => 'Ogled paketov';

  @override
  String get paywallYourPlan => 'Vaš načrt';

  @override
  String get paywallNotNow => 'Ne zdaj';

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
  String get firstCaptureOmi => 'Imam Omi';

  @override
  String get firstCapturePhone => 'This Phone';

  @override
  String get firstCaptureWatch => 'Apple Watch';

  @override
  String get firstCaptureConnectTitle => 'Poveži svoj Omi';

  @override
  String get firstCaptureConnectDescription => 'Seznani svoj Omi in ta bo cel dan prostoročno zajemal tvoje pogovore.';

  @override
  String get firstCaptureConnect => 'Poveži moj Omi';

  @override
  String get firstCaptureNoDevice => 'Še nimam Omija';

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
      'Preveri, ali je tvoj Omi napolnjen in ali lučka sveti rdeče. Drži ga blizu telefona in poskusi znova.';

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
  String get paywallOutlineHeadline => 'Nikoli več ne zamudite niti besede.';

  @override
  String billingRecurringPrice(String price, String interval) {
    String _temp0 = intl.Intl.selectLogic(
      interval,
      {
        'year': '/leto',
        'other': '/mesec',
      },
    );
    return '$price$_temp0';
  }

  @override
  String billingTrialPrice(int days, String price, String interval) {
    String _temp0 = intl.Intl.selectLogic(
      interval,
      {
        'year': '/leto',
        'other': '/mesec',
      },
    );
    return '$days dni brezplačno, nato $price$_temp0';
  }

  @override
  String get paywallTrialBrand => 'Omi Pro';

  @override
  String get paywallPhoneCallsHeadline => 'Snemajte svoje telefonske klice z Omi';

  @override
  String get paywallTrialHeadline => 'Tako deluje vaša brezplačna preizkusna doba.';

  @override
  String get paywallTrialSlideSummariesTitle => 'Neomejeni povzetki, vedno odprti s Pro';

  @override
  String get paywallTrialSlideSummariesBody =>
      'Vsak pogovor postane jasen povzetek z naslednjimi koraki, da nič ne uide.';

  @override
  String get paywallTrialSlideTranscriptionTitle => 'Najboljša transkripcija v svojem razredu';

  @override
  String get paywallTrialChipDetails => 'Zajame več podrobnosti';

  @override
  String get paywallTrialChipSpeakers => 'Razlikuje govorce';

  @override
  String get paywallTrialChipNoise => 'Deluje v hrupnih prostorih';

  @override
  String get paywallTrialChipAccents => 'Obravnava naglase';

  @override
  String get paywallTrialChipJargon => 'Pozna vaš žargon in imena';

  @override
  String get paywallTrialSlideSpeakersTitle => 'Imena govorcev, samodejno zaznana';

  @override
  String get paywallTrialSlideAskTitle => '1.000 vprašanj na mesec, v vseh pogovorih';

  @override
  String get paywallTrialBubbleFollowUp => 'Pripravite nadaljevalno e-pošto s tega sestanka.';

  @override
  String get paywallTrialBubbleConflicts => 'Kakršna koli neskladja s tem, kar je John rekel v torek?';

  @override
  String get paywallTrialBubbleBlockers => 'Poiščite vse, kar bi nas lahko upočasnilo.';

  @override
  String get paywallTrialSlideAppsTitle => 'Deluje z vašimi najljubšimi aplikacijami';

  @override
  String get paywallTrialTodayTitle => 'Danes';

  @override
  String get paywallTrialTodayBody => 'Vse v Pro je odklenjeno.';

  @override
  String paywallTrialFreeDaysTitle(int days) {
    return '+ $days dni brezplačno';
  }

  @override
  String paywallTrialFreeDaysBody(int days) {
    return '$days dni Omi Pro, na naš račun.';
  }

  @override
  String paywallTrialInDaysTitle(int days) {
    return 'Čez $days dni';
  }

  @override
  String get paywallTrialEndsBody => 'Preizkusna doba se izteče. Brez preklica vam bomo zaračunali.';

  @override
  String get paywallTrialFeatureModels => 'Najnovejši modeli umetne inteligence';

  @override
  String get paywallTrialProofLabel => 'Kaj pravijo ljudje';

  @override
  String get paywallTrialFeatureAsk => '1.000 vprašanj za Omi na mesec';

  @override
  String get paywallTrialBilledMonthly => 'Mesečno zaračunavanje';

  @override
  String get paywallTrialBilledYearly => 'Letno zaračunavanje';

  @override
  String paywallTrialCta(String price) {
    return 'Začnite za $price';
  }

  @override
  String get paywallTrialCodeHint => 'Imate kodo Omi Pro? Vnesite jo na naslednjem zaslonu.';

  @override
  String get paywallTrialCancelNote => 'Prekličite kadar koli. Brez stroškov, brez kazni.';

  @override
  String get paywallMonthlyFallbackTitle => 'Celo leto je za zdaj preveč?';

  @override
  String paywallMonthlyFallbackTrialBody(int days, String price) {
    return 'Začnite z mesečnim paketom. Enakih $days dni brezplačno, nato $price na mesec. Prekličite kadar koli.';
  }

  @override
  String get paywallMonthlyFallbackTrialCta => 'Preizkusite mesečni brezplačno';

  @override
  String paywallTrialStarted(int days) {
    return 'Vaša $days-dnevna brezplačna preizkusna različica Omi Pro se je začela.';
  }

  @override
  String get paywallCancelAnytime => 'Prekličite kadar koli.';

  @override
  String get connectAnAgent => 'Poveži agenta';

  @override
  String syncCardSyncingAmount(String amount) {
    return 'Sinhronizacija $amount zvoka';
  }

  @override
  String get syncCardSyncingTitle => 'Sinhronizacija posnetkov';

  @override
  String syncStepDownloadingAmount(String done, String total) {
    return 'Prenos iz naprave Omi · $done od $total';
  }

  @override
  String syncStepUploadingAmount(String done, String total) {
    return 'Nalaganje · $done od $total';
  }

  @override
  String syncCardReadyAmount(String amount) {
    return '$amount pripravljeno za sinhronizacijo';
  }

  @override
  String get syncDetailsTitle => 'Podrobnosti sinhronizacije';

  @override
  String get syncDetailsRightNow => 'Trenutno';

  @override
  String get syncDetailsYourOmi => 'Vaš Omi';

  @override
  String get syncDetailsTransferSpeed => 'Hitrost prenosa';

  @override
  String get syncDetailsWaitingOnOmi => 'Čaka na Omi';

  @override
  String get syncDetailsWaitingOnPhone => 'Čaka na tem telefonu';

  @override
  String get syncDetailsTranscribing => 'Prepisovanje';

  @override
  String get syncDetailsAudioFiles => 'Zvočne datoteke';

  @override
  String get syncDetailsUploadedFilesAwaitingResults => 'Naložene datoteke, ki čakajo na rezultate';

  @override
  String get syncDetailsCopy => 'Kopiraj podrobnosti za podporo';

  @override
  String get chatAppsChannelPlanRequired => 'Na voljo v paketu Omi Pro';

  @override
  String chatAppsAtCapacity(String app) {
    return '$app je zaseden';
  }

  @override
  String get chatAppsJoinWaitlist => 'Pridruži se čakalnemu seznamu';

  @override
  String get chatAppsOnWaitlist => 'Ste na čakalnem seznamu';

  @override
  String get chatAppsWaitlistJoined => 'Ste na čakalnem seznamu. Sporočili vam bomo, ko bo prostor.';

  @override
  String onboardingActCongratsTitle(String name) {
    return 'Vse je pripravljeno, $name';
  }

  @override
  String get onboardingActDemoSummary =>
      'Kosilo s Samom, ki se junija seli v Lizbono. Do petka želite ekipi poslati predstavitev in na poti domov kupiti mleko.';

  @override
  String get onboardingActDemoTask1 => 'Do petka poslati predstavitev ekipi';

  @override
  String get onboardingActDemoTask2 => 'Na poti domov kupiti mleko';

  @override
  String get onboardingActDemoTitle => 'Kosilo s Sam';

  @override
  String get onboardingActDictateBody => 'Povejte po svoje. Za ostalo poskrbi Omi.';

  @override
  String get onboardingActDictateBodyOmi => 'Samo govorite. Vaš Omi posluša.';

  @override
  String get onboardingActDictateExample =>
      'Pravkar sem kosil s Sam, junija se seli v Lizbono! Opomni me, naj do petka pošljem predstavitev ekipi in na poti domov kupim mleko.';

  @override
  String get onboardingActDictateHint => 'Ko končate, tapnite kljukico';

  @override
  String get onboardingActDictateTitle => 'Povejte Omiju o svojem dnevu';

  @override
  String get onboardingActIntro => 'Preizkusimo Omi.';

  @override
  String get onboardingActJustNow => 'Pravkar';

  @override
  String get onboardingActMicAllow => 'Dovoli mikrofon';

  @override
  String get onboardingActMicBody => 'Da vas Omi sliši, ko mu govorite.';

  @override
  String get onboardingActMicFallbackBody => 'Omi še ne pošilja zvoka. Za zdaj uporabite telefon.';

  @override
  String get onboardingActMicTitle => 'Omi potrebuje mikrofon';

  @override
  String get onboardingActNoAudioOmi => 'Omija ne slišimo. Preverite, ali je vklopljen in blizu.';

  @override
  String get onboardingActNoAudioPhone => 'Še vas ne slišimo. Poskusite govoriti malo glasneje.';

  @override
  String get onboardingActNotesLabel => 'Vaš dan na kratko';

  @override
  String get onboardingActPhoneMic => 'Mikrofon telefona';

  @override
  String get onboardingActRateTitle => 'Vam je Omi všeč?';

  @override
  String get onboardingActRemembers => 'Omi si zapomni namesto vas';

  @override
  String get onboardingActSavedToTasks => 'Shranjeno med vaša opravila';

  @override
  String get onboardingActTasksLabel => 'Omi je ujel vaša opravila';

  @override
  String get onboardingActWriting => 'Povzemamo…';

  @override
  String get onboardingActYourWords => 'To ste povedali';

  @override
  String get onboardingConnectOmi => 'Povežite Omi';

  @override
  String get onboardingConnectTapToConnect => 'Tapnite svoj Omi za povezavo.';

  @override
  String get waitingRoomTitle => 'Za začetek potrebujete Omi';

  @override
  String get waitingRoomBody => 'To je majhen obesek, ki ga nosite. Vaše pogovore spremeni v povzetke in naloge.';

  @override
  String get waitingRoomOrderedTitle => 'Vaš Omi je na poti';

  @override
  String get waitingRoomOrderedBody => 'Ko prispe, se vrnite sem in ga povežite. Traja približno minuto.';

  @override
  String get waitingRoomArrived => 'Moj Omi je prispel';

  @override
  String get waitingRoomStepOrdered => 'Naročeno';

  @override
  String get waitingRoomTrackOrder => 'Sledi naročilu';

  @override
  String get waitingRoomTrackOrderDetail => 'Prijavite se z e-pošto, s katero ste naročili';

  @override
  String get onboardingNoOmiYet => 'Še nimate Omi?';

  @override
  String get onboardingOmiNotOrdered => 'Še ni naročeno';

  @override
  String get onboardingOmiOrdered => 'Že naročeno';

  @override
  String get onboardingPermissionTapToFix => 'Tapnite za popravilo';

  @override
  String get onTheWayTitle => 'Na poti';

  @override
  String get onTheWayAlmostReady => 'Skoraj pripravljeno';

  @override
  String onTheWayRecordingCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Posnetkov: $count',
      one: '1 posnetek',
    );
    return '$_temp0';
  }

  @override
  String get activityEmpty => 'Še ni dejavnosti';

  @override
  String get activityNewSemantics => 'Dejavnost, novi elementi';

  @override
  String get activityLoadFailed => 'Ni bilo mogoče naložiti vse vaše dejavnosti';

  @override
  String get activityNewItem => 'Novo';

  @override
  String get activityNeedsAttention => 'Potrebna je pozornost';

  @override
  String get activityRetryAll => 'Poskusi vse znova';

  @override
  String get activityAttentionStorageUnknownTitle => 'Shrambe ni mogoče preveriti';

  @override
  String get activityAttentionStorageSubtitle => 'Posnetki so pavzirani';

  @override
  String get activityAttentionUploadStalledTitle => 'Nalaganje se je ustavilo';

  @override
  String activityAttentionUploadRecordings(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Čaka $count posnetkov',
      one: 'Čaka 1 posnetek',
    );
    return '$_temp0';
  }

  @override
  String get attentionRerunNotes => 'Znova ustvari zapiske';

  @override
  String get attentionSummaryFailed => 'Tega pogovora ni bilo mogoče povzeti';

  @override
  String get activityAttentionSemantics => 'Dejavnost, zahteva pozornost';

  @override
  String connectAgentLastUsed(String time) {
    return 'Nazadnje uporabljeno: $time';
  }

  @override
  String get connectAgentDevelopers => 'Ključi MCP in API za razvijalce';

  @override
  String get connectAgentLoadFailed => 'Vaših povezav ni bilo mogoče naložiti.';

  @override
  String get connectAgentActionFailed => 'Prišlo je do napake. Poskusite znova.';

  @override
  String get connectChatGptTitle => 'Povežite ChatGPT';

  @override
  String get connectChatGptStepApprove => 'Tapnite »Poveži«, nato se prijavite v Omi';

  @override
  String get connectChatGptStepSend => 'Pošlji sporočilo, ki smo ga napisali zate';

  @override
  String get openChatGpt => 'Odpri ChatGPT';

  @override
  String get chatGptConnectedEverywhere => 'Povezano v telefonu in računalniku';

  @override
  String get tryAskingChatGpt => 'Poskusite vprašati ChatGPT';

  @override
  String get tryAskingChatGptFooter => 'Tapnite eno, da odprete ChatGPT z že izpolnjenim vprašanjem.';

  @override
  String get chatGptExampleMeetings => 'S čim sem se strinjal na včerajšnjih sestankih?';

  @override
  String get chatGptExampleTasks => 'Spremeni moje odprte naloge v Omi v načrt za ta teden.';

  @override
  String get chatGptExampleGoals => 'Kaj Omi ve o mojih ciljih?';

  @override
  String get disconnectChatGpt => 'Odklopi ChatGPT';

  @override
  String get disconnectChatGptQuestion => 'Odklopim ChatGPT?';

  @override
  String get disconnectChatGptMessage => 'ChatGPT ne bo mogel več brati vaših spominov, pogovorov ali nalog v Omi.';

  @override
  String connectAgentNamed(String name) {
    return 'Povežite $name';
  }

  @override
  String connectAgentKeyCreated(String name) {
    return 'Ključ »$name« je ustvarjen';
  }

  @override
  String get connectAgentPrepareFailed => 'Ključa ni bilo mogoče ustvariti. Preverite povezavo in poskusite znova.';

  @override
  String get copyPrompt => 'Kopiraj poziv';

  @override
  String revokeAgentKeyQuestion(String name) {
    return 'Prekličem ključ za $name?';
  }

  @override
  String revokeAgentKeyMessage(String name) {
    return '$name takoj izgubi dostop do vašega spomina Omi.';
  }

  @override
  String get reconnect => 'Znova poveži';

  @override
  String get chatGptNeedsReconnect => 'Potreben je dodatni dostop. Znova poveži za popravilo.';

  @override
  String get summaryNotSummarizedYet => 'Še ni povzeto';

  @override
  String get summaryEmptyStateBody => 'Omi lahko ta pogovor pretvori v pregled, ključne točke in naloge.';

  @override
  String get summaryWithOmi => 'Povzemi z Omi';

  @override
  String summaryWithTemplate(String name) {
    return 'Povzemi z $name';
  }

  @override
  String get summaryUseDifferentTemplate => 'Uporabi drugo predlogo';

  @override
  String get summaryFromTheTranscript => 'Iz prepisa';

  @override
  String get summaryReadFullTranscript => 'Preberi celoten prepis';

  @override
  String get summarySheetTitle => 'Povzemi z';

  @override
  String get summaryOmiTemplateSubtitle => 'Pregled, ključne točke in naloge';

  @override
  String get summaryYourTemplates => 'Vaše predloge';

  @override
  String get summarySuggestedTemplates => 'Predlagano za ta pogovor';

  @override
  String get summaryBrowseTemplates => 'Prebrskaj predloge';

  @override
  String get summaryCreateYourOwn => 'Ustvari svojo';

  @override
  String get summaryUseForNewConversations => 'Nastavi kot privzeto';

  @override
  String get summaryTemplatesLoadFailed => 'Vaših predlog ni bilo mogoče naložiti. Omi še vedno deluje.';

  @override
  String get summaryNoTemplatesYet => 'Dodali še niste nobene predloge. Prebrskajte nekaj ali ustvarite svojo.';

  @override
  String summarySummarizingWith(String name) {
    return 'Povzemanje z $name…';
  }

  @override
  String summaryTemplateFailedTitle(String name) {
    return '$name ni mogel dokončati';
  }

  @override
  String get summaryTemplateFailedBody => 'Predloga za ta pogovor ni vrnila povzetka.';

  @override
  String get summaryWithOmiInstead => 'Raje povzemi z Omi';

  @override
  String get summaryBusyTitle => 'Obdelava še poteka';

  @override
  String get summaryBusyBody => 'Omi že obdeluje ta pogovor. Povzetek se bo prikazal tukaj, ko bo končan.';

  @override
  String get summaryTranscriptionPendingTitle => 'Še ni prepisano';

  @override
  String get summaryTranscriptionPendingBody => 'Povzetek se bo prikazal, ko bo prepis pripravljen.';

  @override
  String get summaryCheckAgain => 'Preveri znova';

  @override
  String get summaryLimitTitle => 'Dosežena omejitev povzetkov';

  @override
  String get summaryLimitBody => 'V zadnji uri ste večkrat znova ustvarili povzetke. Poskusite znova pozneje.';

  @override
  String get summaryFailedTitle => 'Povzemanje ni uspelo';

  @override
  String get summaryProviderQuota => 'Dopolnite dobroimetje pri ponudniku UI ali preverite kvoto.';

  @override
  String get summaryProviderRateLimit => 'Vaš ponudnik UI omejuje pogostost zahtev. Poskusite znova pozneje.';

  @override
  String get summaryProviderInvalidKey => 'V nastavitvah posodobite ključ API svojega ponudnika UI.';

  @override
  String get summaryFailedBody => 'Pri povzemanju tega pogovora je prišlo do napake.';

  @override
  String get noContentToDisplay => 'Ni vsebine za prikaz';

  @override
  String get processingTakingLonger => 'Še poteka — traja dlje kot običajno.';

  @override
  String get onDeviceAtCapTitle => 'Dosegli ste omejitev tega meseca';

  @override
  String get onDeviceAtCapBody => 'Omi še vedno snema. Izberite, kako bo prepisan preostanek meseca.';

  @override
  String onDeviceLiveHoursReturn(String date) {
    return 'Vaša poraba se ponastavi $date.';
  }

  @override
  String get onDeviceTranscribeOnPhone => 'Prepiši na tem telefonu';

  @override
  String get onDeviceIncluded => 'Vključeno';

  @override
  String get onDeviceOptionChargingBody => 'Deluje, medtem ko se telefon polni.';

  @override
  String get onDeviceUpgradeBody => 'Nadgradite na Omi Pro za ločevanje govorcev in večjo natančnost';

  @override
  String get onDeviceAtCapFooter => 'Nič se ne izgubi. To lahko spremenite v Nastavitve › Transkripcija.';

  @override
  String onDeviceStepOf(int step, int total) {
    return 'Korak $step od $total';
  }

  @override
  String get onDeviceSetupBody =>
      'Omi enkrat prenese govorni model. Nato se posnetki spremenijo v besedilo kar tukaj, ne da bi se šteli v porabo.';

  @override
  String get onDeviceSpeechModel => 'Govorni model';

  @override
  String onDeviceMegabytes(String size) {
    return '$size MB';
  }

  @override
  String onDeviceDownloadingWifi(int percent) {
    return 'Prenašanje prek Wi-Fi · $percent %';
  }

  @override
  String onDeviceDownloadingPercent(int percent) {
    return 'Prenašanje · $percent %';
  }

  @override
  String onDeviceTimeLeft(String time) {
    return 'Še približno $time';
  }

  @override
  String get onDeviceWaitingForWifi => 'Čakanje na Wi-Fi';

  @override
  String get onDeviceDownloadFailed => 'Prenos ni bil dokončan';

  @override
  String get onDeviceModelNotDownloaded => 'Ni preneseno';

  @override
  String onDeviceModelInstalled(String size) {
    return 'Nameščeno · $size';
  }

  @override
  String get onDeviceModelUnsupported => 'Na tem telefonu še ni na voljo';

  @override
  String get onDeviceSetupKeepRecording => 'Med prenosom lahko še naprej snemate. Nič ne čaka na to.';

  @override
  String get onDeviceSetupAudioStays => 'Zvok ostane na vašem telefonu, dokler ni prepisan.';

  @override
  String get onDeviceWifiOnly => 'Prenašaj samo prek Wi-Fi';

  @override
  String get onDeviceDownloadModel => 'Prenesi govorni model';

  @override
  String get onDeviceScheduleTitle => 'Kdaj prepisovati';

  @override
  String get onDeviceScheduleHeadline => 'Kdaj naj Omi prepisuje?';

  @override
  String get onDeviceScheduleBody => 'To lahko kadar koli spremenite.';

  @override
  String get onDeviceScheduleCharging => 'Med polnjenjem';

  @override
  String get onDeviceScheduleChargingBody => 'Prepisi se pokažejo, ko telefon priključite, običajno čez noč.';

  @override
  String get onDeviceBatteryAlmostNone => 'Baterija: skoraj nič';

  @override
  String get onDeviceScheduleHours => 'Vsakih nekaj ur';

  @override
  String get onDeviceScheduleHoursBody =>
      'Na bateriji dohiteva v kratkih sunkih, zato prepisi redko zamujajo več kot nekaj ur.';

  @override
  String onDeviceBatteryPerDay(int percent) {
    return 'Baterija: približno $percent % na dan';
  }

  @override
  String get onDeviceScheduleLive => 'Med pogovorom';

  @override
  String get onDeviceScheduleLiveBody => 'Redno prepisuje, ko je Omi odprt.';

  @override
  String onDeviceBatteryPerHour(int percent) {
    return 'Baterija: približno $percent % na uro pogovora';
  }

  @override
  String onDeviceQueueWaiting(String duration) {
    return '$duration čaka na prepis';
  }

  @override
  String get onDeviceQueueChargingBody =>
      'Pripravljeni bodo, ko telefon priključite na polnilnik. Snemanje poteka normalno.';

  @override
  String get onDeviceQueueHoursBody => 'Omi dohiteva vsakih nekaj ur. Snemanje poteka normalno.';

  @override
  String get onDeviceQueueLowBatteryBody =>
      'Čakanje na polnilnik, ker je baterija skoraj prazna. Snemanje poteka normalno.';

  @override
  String get onDeviceTranscribeNow => 'Prepiši zdaj';

  @override
  String get onDeviceUsesBattery => 'Porablja baterijo';

  @override
  String get onDeviceTranscribing => 'Prepisovanje…';

  @override
  String get onDeviceWaitingForCharger => 'Čakanje na polnilnik';

  @override
  String get onDeviceWaitingToTranscribe => 'Čaka na prepis';

  @override
  String get onDeviceWaitingForSetup => 'Shranjeno, čaka na nastavitev';

  @override
  String get onDeviceTranscribedOnIphone => 'Prepisano na tem iPhonu';

  @override
  String get onDeviceTranscribedOnPhone => 'Prepisano na tem telefonu';

  @override
  String get onDeviceTranscribedSummarizedOnIphone => 'Prepisano in povzeto na tem iPhonu';

  @override
  String get onDeviceSummarizedByCloud => 'Povzel Omi Cloud';

  @override
  String get onDeviceWhyPhoneTitle => 'Zakaj je bilo to narejeno na vašem telefonu';

  @override
  String get onDeviceWhyLiveHoursUsed => 'Dosegli ste omejitev tega meseca, zato je Omi to prepisal na vašem telefonu.';

  @override
  String get onDeviceWhySavingLiveHours => 'Odločili ste se za prepis na tem telefonu, da prihranite porabo.';

  @override
  String get onDeviceWhySummaryOnPhone => 'Tudi povzetek je bil napisan na tem iPhonu.';

  @override
  String get onDeviceWhyNoSummary => 'Povzetki prepisov, ustvarjenih v napravi, so izklopljeni, zato ni povzetka.';

  @override
  String get onDeviceWhyCloudTitle => 'Zakaj je ta povzetek napisal Omi Cloud';

  @override
  String get onDeviceWhyCloudIphone =>
      'Ta iPhone ne zmore sam povzemati (za to potrebujete iPhone 15 Pro ali novejšega). Prepis je bil narejen na vašem telefonu, v Omi pa je bilo za povzetek poslano samo njegovo besedilo. To se ne šteje v porabo.';

  @override
  String get onDeviceWhyCloudPhone =>
      'Ta telefon ne zmore sam povzemati. Prepis je bil narejen na vašem telefonu, v Omi pa je bilo za povzetek poslano samo njegovo besedilo. To se ne šteje v porabo.';

  @override
  String get onDeviceRedoWithCloud => 'Ponovi z Omi Cloud';

  @override
  String get onDeviceRedoHint => 'Nadgradite na Omi Pro za ločevanje govorcev in večjo natančnost';

  @override
  String get onDeviceKeepEverything => 'Preskoči povzetke prepisov, ustvarjenih v napravi';

  @override
  String get onDeviceKeepEverythingSubtitle =>
      'Za prepise v napravi se povzetki ne ustvarijo samodejno. Omi lahko še vedno prejme zvok pri prepisovanju v živo in sinhronizaciji z oblakom, besedilo pa med klepetom, urejanjem ali po izklopu te nastavitve.';

  @override
  String get onDeviceAfterLiveHours => 'Ko dosežete omejitev';

  @override
  String get onDeviceWhen => 'Kdaj';

  @override
  String get onDeviceSummaries => 'Povzetki';

  @override
  String get onDeviceSummariesOnIphone => 'Na tem iPhonu';

  @override
  String get onDeviceSummariesCloud => 'Prek Omi Cloud';

  @override
  String get onDeviceSaveLiveHours => 'Vedno prepisuj na tem telefonu';

  @override
  String get onDeviceSaveLiveHoursSubtitle => 'Prihrani porabo. Brez oznak govorcev.';

  @override
  String get onDeviceOnThisPhone => 'Na tem telefonu';

  @override
  String get onDeviceAudioWaiting => 'Zvok, ki čaka na telefonu';

  @override
  String get onDeviceRemoveModel => 'Odstrani govorni model';

  @override
  String get onDeviceRemoveModelTitle => 'Odstranim govorni model?';

  @override
  String get onDeviceRemoveModelMessage =>
      'Posnetki bodo na tem telefonu počakali, dokler ga ne prenesete znova ali se poraba ne ponastavi.';

  @override
  String get onDeviceRemove => 'Odstrani';

  @override
  String get onDeviceFinishSetupTitle => 'Dokončajte nastavitev za ogled prepisov';

  @override
  String get onDeviceFinishSetupBody =>
      'Dosegli ste omejitev tega meseca. Omi še vedno snema in shranjuje zvok na vašem telefonu. Prenesite govorni model in bo ujel zaostanek.';

  @override
  String onDeviceDownloadSize(String size) {
    return 'Prenos $size';
  }

  @override
  String get onDeviceUnsupportedBody =>
      'Ta telefon še ne more zagnati govornega modela. Zvok ostane shranjen, dokler se poraba ne ponastavi ali ne nadgradite.';

  @override
  String get onDeviceEntrySubtitle => 'Ko dosežete omejitev, prepisujte na tem telefonu';

  @override
  String onDeviceMeterLineShort(int percent, String reset) {
    return '$percent% porabljeno · $reset';
  }

  @override
  String onDeviceMeterLineHours(int percent, int hours, String reset) {
    return '$percent% porabljeno · ostane približno $hours ur snemanja · $reset';
  }

  @override
  String get onDeviceGetMoreUsage => 'Pridobite več uporabe';

  @override
  String onDeviceGettingSpeechReady(int percent) {
    return 'Priprava govora · $percent %';
  }

  @override
  String heldAudioRecordingTitle(String time) {
    return 'Posnetek, $time';
  }

  @override
  String heldAudioRecordingSubtitle(String duration) {
    return '$duration · Čaka na prepis';
  }

  @override
  String get heldAudioLiveTitle => 'Prepis v oblaku je zaustavljen';

  @override
  String get heldAudioLiveBody => 'Dosegli ste omejitev za ta mesec. Omi še naprej snema.';

  @override
  String heldAudioRecordedSinceLimit(int minutes) {
    return '$minutes min posneto po omejitvi';
  }

  @override
  String heldAudioWaiting(String duration) {
    return '$duration čaka';
  }

  @override
  String heldAudioCardTitle(String duration) {
    return '$duration čaka na prepis';
  }

  @override
  String heldAudioAndMore(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'in še $count',
      one: 'in še 1',
    );
    return '$_temp0';
  }

  @override
  String get heldAudioRecovering => 'Prepisujemo vaše čakajoče posnetke';

  @override
  String get processingPaused => 'Obdelava je začasno ustavljena. Dosegli ste omejitev za ta mesec.';

  @override
  String get processingStored => 'Vaši posnetki so shranjeni za pozneje.';

  @override
  String processingEstimate(String duration, String percent) {
    return '$duration, $percent % časa za ta mesec.';
  }

  @override
  String get processingNewestFirst =>
      'Najprej bomo obdelali najnovejše posnetke do razpoložljive kvote. Ostali bodo še naprej čakali.';

  @override
  String get processingProgress => 'Obdelovanje vaših čakajočih posnetkov…';

  @override
  String get waitingForTranscriptionAllowance => 'Čakanje na razpoložljivo kvoto za prepis';

  @override
  String get processingDeferred => 'Čaka na obdelavo';

  @override
  String processingCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count pogovorov čaka',
      one: '1 pogovor čaka',
    );
    return '$_temp0';
  }

  @override
  String playbackPartialAudioSaved(String saved, String total) {
    return 'Shranjeno $saved od $total zvoka';
  }

  @override
  String get activityAttentionLinkStalledSubtitle => 'Omi še vedno snema';

  @override
  String get episodeNow => 'Zdaj';

  @override
  String episodeLiveFor(String duration) {
    return 'V živo · $duration';
  }

  @override
  String episodeMomentsCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count trenutkov',
      one: '1 trenutek',
    );
    return '$_temp0';
  }

  @override
  String get episodeMoments => 'Trenutki';

  @override
  String get episodeFollowUps => 'Nadaljnji koraki';

  @override
  String get episodeOpenTranscript => 'Odpri prepis';

  @override
  String get episodeSoFar => 'Do zdaj';

  @override
  String get episodeUpdatedJustNow => 'Posodobljeno pravkar · celotni zapiski na koncu';

  @override
  String episodeUpdatedMinutesAgo(int minutes) {
    return 'Posodobljeno pred $minutes min · celotni zapiski na koncu';
  }

  @override
  String get episodeNotesUnavailable => 'Sprotni zapiski se ne posodabljajo. Za zdaj si oglejte prepis.';

  @override
  String episodeCaptureFor(String duration) {
    return 'Snemanje · $duration';
  }

  @override
  String get episodePrevious => 'Prejšnja epizoda';

  @override
  String captureChunksPending(int pending) {
    return 'Čakajoči deli: $pending';
  }

  @override
  String get episodeNotesSoon => 'Zapiski se prikažejo po prvih minutah pogovora.';

  @override
  String get episodeWrapUpNow => 'Zaključi zdaj';

  @override
  String get episodeWrapsUpHint => 'Omi to zaključi, ko greste naprej';

  @override
  String episodeTaskCaptured(String text) {
    return 'Zaznana naloga: $text';
  }

  @override
  String episodeReminderCaptured(String text) {
    return 'Zaznan opomnik: $text';
  }

  @override
  String episodeTaskSaved(String text) {
    return 'Naloga shranjena: $text';
  }

  @override
  String episodeAddingFromOmi(String duration) {
    return 'dodajanje $duration z vašega Omija';
  }

  @override
  String get episodeListeningNow => 'Posluša zdaj';

  @override
  String get deviceHeardToday => 'Slišano danes';

  @override
  String get deviceToSync => 'za sinhronizacijo';

  @override
  String get deviceRightNow => 'Prav zdaj';

  @override
  String deviceLiveEpisode(String duration) {
    return 'Epizoda v živo · $duration';
  }

  @override
  String get deviceCatchingUp => 'Dohiteva';

  @override
  String deviceCatchingUpProgress(int done, int total) {
    return '$done od $total min';
  }

  @override
  String get deviceControls => 'Kontrolniki';

  @override
  String homeBackgroundLine(String items) {
    return 'Tudi: $items';
  }

  @override
  String get deviceOnboardingPressButtonTitle => 'Pritisni gumb na Omiju';

  @override
  String get deviceOnboardingPressButtonSubtitle => 'En kratek pritisk. Nato vprašaj karkoli.';

  @override
  String get deviceOnboardingAskNowTitle => 'Zastavi vprašanje';

  @override
  String get deviceOnboardingAskNowSubtitle => 'Povej na glas. Omi posluša.';

  @override
  String get deviceOnboardingPressAgainHint => 'Končano? Pritisni gumb še enkrat za pošiljanje.';

  @override
  String trialUpsellTitle(int days) {
    return 'Preizkusi Omi Pro brezplačno $days dni';
  }

  @override
  String get trialUpsellCardNote => 'Za začetek dodaj kartico. Danes ne plačaš nič.';

  @override
  String trialUpsellRenewalTerms(int days) {
    return 'Po $days dneh se začne plačljivi načrt po spodnji ceni, razen če prej prekličeš. Prekliči v »Nastavitve > Načrt in uporaba«.';
  }

  @override
  String trialUpsellClaim(int days) {
    return 'Vzemi $days-dnevni preizkus';
  }

  @override
  String settingsUpgradeTrialSubtitle(int days) {
    return 'Začni $days-dnevni brezplačni preizkus';
  }

  @override
  String get pairingPowerOnTitle => 'Vklopi svoj Omi';

  @override
  String get pairingPowerOnSubtitle => 'Enkrat pritisni gumb in ga imej blizu telefona.';

  @override
  String get walkthroughBackgroundRecordingNote => 'To je to. Omi bo še naprej snemal tvoje pogovore v ozadju.';

  @override
  String get noThanks => 'Ne, hvala';

  @override
  String get recapInTheBackground => 'V ozadju';

  @override
  String retentionOfferAccept(int percent) {
    return 'Ostani s $percent % popustom';
  }

  @override
  String retentionOfferBody(String price, int months) {
    return 'Ostanite in plačujte $price na mesec naslednje $months mesece.';
  }

  @override
  String retentionOfferApplied(int percent, int months) {
    return 'Končano. $percent % popusta naslednje $months mesece.';
  }

  @override
  String get othersSpeakerLabel => 'Drugi';

  @override
  String get livePreviewListening => 'Listening… words appear here as you speak.';

  @override
  String get livePreviewStarting => 'Starting live preview…';

  @override
  String get openLoopAnswerDone => 'Končano';

  @override
  String get openLoopAnswerRemind => 'Spomni me pozneje';

  @override
  String get openLoopAnswerDrop => 'Opusti';

  @override
  String get syncRejectionInvalidDate => 'Neveljaven datum snemanja';

  @override
  String get syncDeleteKeptUploading => 'Nekateri deli se še nalagajo in so bili ohranjeni';

  @override
  String get syncRejectionServer => 'Zavrnjeno s strani strežnika';

  @override
  String get syncRejectionTooLarge => 'Preveliko';

  @override
  String get syncCardUploadsPaused => 'Nalaganje je za trenutek zaustavljeno. Samodejno se bo nadaljevalo.';

  @override
  String episodeContinues(Object title) {
    return 'Nadaljevanje „$title“';
  }

  @override
  String episodeLiveSince(Object time) {
    return '· od $time';
  }

  @override
  String get episodeNotesStartWithTranscript => 'Opombe se začnejo, ko prispe končni prepis.';

  @override
  String livePreviewBehind(Object duration) {
    return 'Končni prepis za približno $duration zadaj';
  }

  @override
  String get livePreviewCatchingUp => 'Končni prepis dohiteva';

  @override
  String get livePreviewNoEngineBody => 'Tvoje besede se tu pokažejo eno do dve minuti po izreku.';

  @override
  String get livePreviewOnPhoneDivider => 'Pravkar, na tem telefonu';

  @override
  String get livePreviewTurnOnLiveText => 'Vklopi besedilo v živo';

  @override
  String get onTheWayUploadsByItself => 'Nalaga se samodejno. Pogovori se dopolnjujejo, ko posnetki prihajajo.';

  @override
  String get onTheWayUploadsWhenOnline =>
      'Nalaga se samodejno, ko boste spet povezani. Pogovori se dopolnjujejo, ko posnetki prihajajo.';

  @override
  String get onTheWayDayUploading => 'Nalaganje';

  @override
  String get onTheWayDayNext => 'Naslednji';

  @override
  String get onTheWayDayQueued => 'V čakalni vrsti';

  @override
  String get onTheWayNoDate => 'Brez datuma';

  @override
  String get onTheWayFootnote =>
      'Posnetki, katerih nalaganje spodleti, se v ozadju poskušajo znova. Vse, česar ne moremo transkribirati, nam bo samodejno sporočeno.';

  @override
  String deleteLocalRecordingsWarning(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          '$count posnetki še niso naloženi. Če jih zdaj izbrišete, jih boste izgubili — pustite aplikacijo odprto, da se nalaganje dokonča.',
      one:
          '1 posnetek še ni naložen. Če ga zdaj izbrišete, ga boste izgubili — pustite aplikacijo odprto, da se nalaganje dokonča.',
    );
    return '$_temp0';
  }

  @override
  String get deleteConfirmGraceSubtitle => 'Preden odidete, preverite, kaj se bo zgodilo z vašimi podatki.';

  @override
  String get deletePauseConfirmation => 'Omi je začasno ustavljen. Snemanje lahko kadar koli nadaljujete.';

  @override
  String deleteProcessingKept(int count, int days) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Obdelava $count posnetkov še poteka. V vašem računu bodo shranjeni še ',
      one: '1 posnetek se še obdeluje. V vašem računu bo shranjen še ',
    );
    String _temp1 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: '$days dni.',
      one: '1 dan.',
    );
    return '$_temp0$_temp1';
  }

  @override
  String deleteDataErasedAfterDays(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: 'Vaši spomini in pogovori bodo izbrisani po $days dneh.',
      one: 'Vaši spomini in pogovori bodo izbrisani po 1 dnevu.',
    );
    return '$_temp0';
  }

  @override
  String get deleteAppsDisconnectImmediately => 'Vaše aplikacije in integracije bodo takoj prekinjene.';

  @override
  String get deleteSubscriptionImmediately => 'Vaša naročnina bo takoj preklicana.';

  @override
  String get deleteRestoreTitle => 'Vaš račun čaka na izbris';

  @override
  String get deleteRestoreSubtitle => 'Ste si premislili? Obnovite račun, preden bo izbrisan.';

  @override
  String get deleteRestoreKeepData => 'Obnovite svoje spomine in pogovore.';

  @override
  String get deleteRestoreBillingNotice =>
      'Vaša naročnina ostane preklicana. Po obnovitvi znova povežite aplikacije in integracije.';

  @override
  String deleteRestoreDaysRemaining(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: 'Za obnovitev računa imate še $days dni.',
      one: 'Za obnovitev računa imate še 1 dan.',
    );
    return '$_temp0';
  }

  @override
  String get deleteRestoreButton => 'Obnovi moj račun';

  @override
  String get deleteFinishButton => 'Dokončaj brisanje';

  @override
  String get deleteFinishNowButton => 'Zdaj izbriši moj račun';

  @override
  String get deleteFinishNowWarning =>
      'S tem se konča obdobje za obnovitev. Vaš račun in posnetki bodo trajno izbrisani.';

  @override
  String get deleteRestoreLessThanDayRemaining => 'Za obnovitev računa imate še manj kot 1 dan.';

  @override
  String get deleteFinishNowTitle => 'Izbriši račun?';

  @override
  String get syncHealthAlerts => 'Opozorila o stanju sinhronizacije';

  @override
  String get syncHealthAlertsDescription => 'Opozori me, če Omi več kot dan ni sinhroniziral posnetkov';

  @override
  String get syncStallAlertTitle => 'Omi se ne sinhronizira';

  @override
  String syncStallAlertBody(int hours) {
    return 'Več kot $hours ur ni bilo sinhroniziranih posnetkov z vašega Omi. Odprite Omi in preverite povezavo naprave.';
  }

  @override
  String get activityAttentionSyncStalledTitle => 'Omi se ne sinhronizira';

  @override
  String activityAttentionSyncStalledSubtitle(int hours) {
    return 'Več kot $hours ur ni bilo sinhroniziranih posnetkov';
  }

  @override
  String get yearlySwitchTitle => 'Preklopi na letno';

  @override
  String yearlySwitchRowSavings(String amount) {
    return 'Prihranite $amount na leto';
  }

  @override
  String yearlySwitchHomeTitle(String amount) {
    return 'Prihranite $amount na leto z letnim plačilom';
  }

  @override
  String yearlySwitchFirstYearHeadline(String monthly) {
    return 'Letno: $monthly/mes. prvo leto';
  }

  @override
  String yearlySwitchFirstYearBilled(String price, String yearly) {
    return 'Obračun letno: $price za prvo leto, nato $yearly na leto';
  }

  @override
  String get yearlySwitchHomeSubtitle => 'Isti paket, plačilo enkrat na leto';

  @override
  String get yearlySwitchPlanLabel => 'Paket';

  @override
  String yearlySwitchPlanValue(String plan, String price) {
    return '$plan, $price na leto';
  }

  @override
  String get yearlySwitchFirstYearLabel => 'Prvo leto';

  @override
  String yearlySwitchFirstYearValue(String monthly, String price) {
    return '$monthly/mes., $price letno';
  }

  @override
  String get yearlySwitchDueToday => 'Za plačilo danes';

  @override
  String get yearlySwitchRenews => 'Podaljšanje';

  @override
  String yearlySwitchRenewsAt(String date, String price) {
    return '$date za $price';
  }

  @override
  String get yearlySwitchCreditNote => 'Vključuje dobropis za preostanek tega meseca.';

  @override
  String get yearlySwitchDeclined => 'Plačilo je bilo zavrnjeno. Še vedno plačujete mesečno.';

  @override
  String get yearlySwitchFailed => 'Preklop ni uspel. Še vedno plačujete mesečno.';

  @override
  String get yearlySwitchPreviewFailed => 'Cene ni bilo mogoče naložiti.';

  @override
  String get yearlySwitchUnavailable => 'Letno plačilo za vaš paket trenutno ni na voljo.';

  @override
  String get yearlySwitchDoneTitle => 'Zdaj plačujete letno';

  @override
  String yearlySwitchDoneBody(String amount, String date) {
    return 'Danes zaračunano $amount. Podaljšanje $date.';
  }

  @override
  String chatAppsWaitingMessageIn(String app) {
    return 'Pošljite sporočilo v aplikaciji $app. Ta zaslon se posodobi, takoj ko ga Omi prejme.';
  }

  @override
  String chatAppsCodeExpiredMessageIn(String app) {
    return 'Pridobite novo kodo in jo pošljite iz aplikacije $app.';
  }

  @override
  String get episodeWritingNotes => 'Pišemo zapiske…';

  @override
  String get homeStepTranscribing => 'Prepisujemo…';

  @override
  String get episodeWritingNotesDetail => 'Najprej dokončujemo prepis. To stran lahko zapustite.';

  @override
  String episodeCoversUpTo(Object time) {
    return 'Do $time · popolni zapiski ob koncu';
  }

  @override
  String liveTranscribedUpTo(Object time) {
    return 'Prepisano do $time';
  }

  @override
  String liveAudioSaved(Object duration) {
    return 'Shranjeno $duration';
  }

  @override
  String get liveAudioSavedDetail => 'Govorci in končni prepis se bodo tukaj prikazali med nalaganjem.';

  @override
  String get searchNoiseFilter => 'Kratki posnetki';

  @override
  String reviewChangeConversationCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Pogovori: $count',
      one: '1 pogovor',
    );
    return '$_temp0';
  }

  @override
  String reviewChangePlaceCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Mesta: $count',
      one: '1 mesto',
    );
    return '$_temp0';
  }

  @override
  String reviewChangeShowAll(int count) {
    return 'Prikaži vse ($count)';
  }

  @override
  String get reviewChangeSeeEvidence => 'Prikaži dokaze';

  @override
  String get reviewChangeViewTask => 'Prikaži opravilo';

  @override
  String get dreamReportShadowBanner =>
      'Način predogleda: Dream prikaže, kaj bi spremenil, vendar se v vašem računu zaenkrat nič ne spremeni.';

  @override
  String dreamReportStats(int records, int tokens) {
    return 'Prebranih elementov: $records · žetonov: $tokens';
  }

  @override
  String get dreamReportFeedback => 'Sporočeno ekipi Omi';

  @override
  String dreamReportPasses(int count, int limit) {
    return 'Danes $count od $limit tekov';
  }

  @override
  String dreamReportQueued(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count sprememb čaka',
      one: '1 sprememba čaka',
      zero: 'Ni čakajočih sprememb',
    );
    return '$_temp0';
  }

  @override
  String dreamReportDropped(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count starejših sprememb preskočenih',
      one: '1 starejša sprememba preskočena',
    );
    return '$_temp0';
  }

  @override
  String dreamReportPrivacyHeld(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count poročil zadržanih zaradi zasebnosti',
      one: '1 poročilo zadržano zaradi zasebnosti',
    );
    return '$_temp0';
  }

  @override
  String get syncStepLabelDownload => 'Omi → telefon';

  @override
  String get syncStepLabelUpload => 'Nalaganje';

  @override
  String get syncStepLabelTranscribe => 'Prepis';

  @override
  String get syncDetailsForSupport => 'Za podporo';

  @override
  String get episodeOnDeviceNotesFootnote =>
      'Nastajajo na tvojem telefonu, medtem ko govoriš. Popolne opombe pridejo s končnim prepisom.';

  @override
  String get episodeOnThisPhone => 'V tem telefonu';

  @override
  String get livePreviewNoEngineTitle => 'Varno snema';

  @override
  String get onTheWayDetailsForSupport => 'Podrobnosti za podporo';

  @override
  String homeNoiseFoldHidden(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count kratkih posnetkov skritih',
      one: '1 kratek posnetek skrit',
    );
    return '$_temp0';
  }

  @override
  String get homeNoiseFoldShow => 'Prikaži';

  @override
  String homeNoiseFoldHide(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Skrij $count kratkih posnetkov',
      one: 'Skrij 1 kratek posnetek',
    );
    return '$_temp0';
  }

  @override
  String get speakerWholeRecording => 'Uporabi za celoten posnetek';

  @override
  String get speakerSelectionChanged => 'Govorec se je spremenil. Znova izberite vrstice.';

  @override
  String speakerRenameIssue(String reason) {
    String _temp0 = intl.Intl.selectLogic(
      reason,
      {
        'limit': 'Posnetek je prevelik. Izberite manj vrstic v enem pogovoru.',
        'partial': 'Nekatere vrstice so shranjene. Izberite preostale in poskusite znova.',
        'other': 'Nekatere vrstice so shranjene. Izberite preostale in poskusite znova.',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerRecordingCoverage(String state, int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Preimenovanih $count vrstic samo v razpoložljivih pogovorih.',
      one: 'Preimenovanih 1 vrstic samo v razpoložljivih pogovorih.',
    );
    String _temp1 = intl.Intl.selectLogic(
      state,
      {
        'scope': 'Druge vrstice tega glasu (obseg posnetka ni potrjen)',
        'other': '$_temp0',
      },
    );
    return '$_temp1';
  }

  @override
  String get episodeFinishingUp => 'Zaključevanje…';

  @override
  String get buildAndShareApp => 'Ustvari in deli svojo prilagojeno aplikacijo';

  @override
  String get membersAndCounting => '8000+ članov in več.';

  @override
  String get privacyIntro =>
      'Pri Omi smo zavezani zaščiti vaše zasebnosti. Ta stran vam omogoči nadzor nad tem, kako se vaši podatki shranjevajo in uporabljajo.';

  @override
  String get dataProtectionDesc =>
      'Vaši podatki so privzeto zaščiteni s krepko enkripcijo. Preglejte svoje nastavitve in prihodnje možnosti zasebnosti spodaj.';

  @override
  String get transcriptionConfig => 'Nastavite ponudnika STT';

  @override
  String get importDataConfig => 'Uvozite podatke iz drugih virov';

  @override
  String get understandingSubtitle => 'Besede razumene iz vaših pogovorov.';

  @override
  String get rememberingSubtitle => 'Dejstva in podrobnosti, ki se jih za vas spomnijo.';

  @override
  String get debugLogsDesc => 'Pomaga pri diagnostiki težav';

  @override
  String get deleteKnowledgeGraphMessage =>
      'To bo izbrisalo vse izpeljane podatke grafa znanja (vozlišča in povezave). Vaši izvirni spomin ostanejo varni. Graf se bo sčasoma ponovno zgrajen ali ob naslednji zahtevi.';

  @override
  String get deleteKnowledgeGraphDesc => 'Očisti vsa vozlišča in povezave';

  @override
  String get enhanceTranscriptAccuracyDesc =>
      'Ko se naš model izboljša, lahko zagotovimo boljše rezultate transkripcije za vaše posnetke.';

  @override
  String get bestInClassTranscription => 'Najboljša transkripcija brez nastavitve';

  @override
  String get optimizedForConversation => 'Optimizirana za pogovor';

  @override
  String get highAccuracy => 'Visoka natančnost';

  @override
  String get privacyFirst => 'Zasebnost na prvem mestu';

  @override
  String get keepGoing => 'Nadaljujte, odličko se vam dogaja';

  @override
  String get personalGrowthJourney => 'Vaša osebna pot rasti z AI, ki je pozorna na vsako vaše besedo.';

  @override
  String get memoryAllowUse => 'Dovoli uporabo';

  @override
  String get memoryDontUse => 'Ne uporabljaj';

  @override
  String get alwaysInContext => 'Vedno v kontekstu';

  @override
  String get firmwareBatteryAbove15 => 'Baterija nad 15%';

  @override
  String get configureSttProvider => 'Nastavite ponudnika STT';

  @override
  String get clearAllNodesAndConnections => 'Počisti vse vozlišča in povezave';

  @override
  String get welcomeToOmiDescription =>
      'Dobrodošli v Omi! Vaš AI spremljevalec je pripravljen, da vam pomaga s pogovori, nalogami in še več.';

  @override
  String get conversationsProcessedAutomatically => 'Pogovori se obdelajo samodejno';

  @override
  String get getInsightsInstantly => 'Takoj prejmi vpoglede in povzetke';

  @override
  String get dailyScoreDescription => 'Ocena, ki ti pomaga bolje\nosredotočiti se na izvajanje.';

  @override
  String get startConversation => 'Začni pogovor in pusti čaradi, da se dogaja';

  @override
  String get wearableAiCompanion => 'Nošljiv AI spremljevalec';

  @override
  String get organizeAndControlMemories => 'Organizirajte in nadzorujte svoje spomine';

  @override
  String get setAllMemoriesToPrivate => 'Nastavi vse spomine na zasebno vidljivost';

  @override
  String get setAllMemoriesToPublic => 'Nastavi vse spomine na javno vidljivost';

  @override
  String get selectPreferredLanguageForBestExperience => 'Izberite svoj izbrani jezik za najboljšo izkušnjo z Omi';

  @override
  String get enableFeaturesForBestExperience => 'Omogočite funkcije za najboljšo izkušnjo z Omi na vaši napravi.';

  @override
  String get deliveryTimeDescription => 'Kdaj prejeti dnevni povzetek';

  @override
  String get configureSTTProvider => 'Konfigurirajte ponudnika STT';

  @override
  String get setConversationEndDescription => 'Nastavite, kdaj se pogovori samodejno končajo';

  @override
  String get clearNodesDescription => 'Izbrišite vse vozlišče in povezave';

  @override
  String get deleteKnowledgeGraphWarning =>
      'To bo izbrisalo vse izpeljane podatke grafa znanja. Vaši prvotni spomini ostajajo varni.';

  @override
  String get createAndShareYourApp => 'Ustvarite in delite svojo aplikacijo';

  @override
  String get e2eeDescription =>
      'Šifriranje od konca do konca je zlati standard za zasebnost. Ko je omogočeno, se vaši podatki šifrirajo na vaši napravi, preden se pošljejo na naše strežnike. To pomeni, da nihče, niti Omi, ne more dostopati do vaše vsebine.';

  @override
  String get secureEncryptionDescription =>
      'Vaši podatki so šifrirani s ključem, ki je edinstven za vas na naših strežnikih, gostovanih na Google Cloud. To pomeni, da je vaša surova vsebina nedostopna komurkoli, vključno z osebjem Omi ali Google, neposredno iz baze podatkov.';

  @override
  String get e2eeCardDescription =>
      'Omogočite za največjo varnost, kjer samo vi lahko dostopate do vaših podatkov. Tapnite, da se več naučite.';

  @override
  String get yourOmiUnleashed => 'Vaš Omi, osvobođen. Pojdite na unlimited za neskončne možnosti.';

  @override
  String get privacyIntroText =>
      'V Omi zelo resno jemljemo vašo zasebnost. Želimo biti transparentni o podatkih, ki jih zbiramo, in kako jih uporabljamo za izboljšanje našega izdelka za vas. Tukaj je, kaj morate vedeti:';

  @override
  String get commitmentText =>
      'Zavezani smo, da podatke, ki jih zbiramo, uporabljamo samo za izboljšanje Omija za vas. Vaša zasebnost in zaupanje sta nam največje.';

  @override
  String get thankYouText =>
      'Hvala, ker ste dragoceni uporabnik Omija. Če imate vprašanja ali pomisleke, se lahko obrnete na nas na team@basedhardware.com.';

  @override
  String get knowledgeGraphDeleteDescription =>
      'To bo izbrisalo vse izpeljane podatke grafa znanja (vozlišča in povezave). Vaša originalna spomina bodo ostala varna. Graf bo ponovno zgrajen s časom ali ob naslednji zahtevi.';

  @override
  String get howPeopleWorks =>
      'Ko je oseba ustvarjena, lahko greste na prepis pogovora in jim dodelite njihove pripadajoče segmente, na ta način bo Omi sposoben prepoznati tudi njihov govor!';

  @override
  String get buildAndShareYourCustomApp => 'Sestavi in deli svojo prilagojeno aplikacijo';

  @override
  String get onboardingChooseYourPreference => 'Izberite svojo preference';

  @override
  String get onboardingGrantRequiredAccess => 'Dodelite potreben dostop';

  @override
  String get apiEnvironmentDescription => 'Izberi, s katerim zaledjem se želiš povezati';

  @override
  String get phoneCallsUpsellFeature4 => 'Tvoji klici so zasebni in varni';

  @override
  String get omisStorageDesc =>
      'Ko se tvoj Omi ne poveži s tvojim telefonom, shranja avdio lokalno v svoji vgrajeni pomnilnik. Nikoli ne izgubiš posnetka.';

  @override
  String get permissionsSetupDescription => 'Omogoči nekaj dovoljenj, da Omi deluje s polno zmogljivostjo.';

  @override
  String get architectSubtitle => 'Napreden AI — tisoče pogovorov + agentna avtomatizacija';

  @override
  String syncCardProgressOf(int current, int total) {
    return '$current od $total';
  }

  @override
  String get newestFirst => 'Najprej najnovejši';

  @override
  String get backgroundModeNote => 'Zaenkrat deluje le z napravami Omi in se nenehno izboljšuje.';

  @override
  String conversationsNotCapturedCount(int count) {
    return 'Ni posneto ($count)';
  }

  @override
  String get speakerTagPromptSubtitle => 'Hiter pregled glasov iz zadnjih dveh dni';

  @override
  String transcriptionsPendingCount(int count) {
    return 'Transkripcije v čakanju $count';
  }

  @override
  String get captureRecoveryBanner => 'Omi ne pošilja zvoka — tapnite za ponovno povezavo';

  @override
  String get capturePendantDisconnectedDetail =>
      'Obesek je izgubil povezavo s tem telefonom. Omi se bo sam znova povezal, ko bo obesek vklopljen in v bližini. Vse, kar je bilo posneto prej, je varno.';

  @override
  String get capturePendantDisconnectedShort => 'Omi se bo sam znova povezal';

  @override
  String pinPersonSubtitle(String name) {
    return 'Obdrži osebo $name in jo pričakuj v svojih pogovorih';
  }

  @override
  String get pinPersonHonestLine => 'Omi vpraša, preden poveže podobne glasove.';

  @override
  String speakerTagPromptHintConfirm(String name) {
    return 'Da poveča zanesljivost osebe $name.';
  }

  @override
  String get localCopiesSection => 'Lokalne kopije';

  @override
  String get forYou => 'Za vas';

  @override
  String get stopThese => 'Ustavi te';

  @override
  String get addToTasks => 'Dodaj med opravila';

  @override
  String get showInTranscript => 'Pokaži prepis';

  @override
  String tentativeTaskDueDate(String date) {
    return 'Rok približno $date';
  }

  @override
  String tentativeTaskDueDateSemantics(String date) {
    return 'Predvideni rok $date';
  }

  @override
  String get openTask => 'Odpri opravilo';

  @override
  String get completeTask => 'Dokončaj opravilo';

  @override
  String get reopenTask => 'Znova odpri opravilo';

  @override
  String get addingToTasks => 'Dodajanje med opravila';

  @override
  String get taskAddedToTasks => 'Naloga je ustvarjena';

  @override
  String get completedStatus => 'Završeno';

  @override
  String get notCompletedStatus => 'Čakajoče';

  @override
  String get referralAffiliate => 'Partnerski program';

  @override
  String get referralCampaignTerms =>
      'Prijatelji dobijo 10% popusta na naprave Omi. Nakupi prvih 2 različnih prijateljev odkleneta 2 meseca Pro, nakupi naslednjih 3 različnih prijateljev še 3. Največ 5 prijateljev in skupaj 5 mesecev.';

  @override
  String referralMilestone(int months, int count, int target) {
    return '$months mesecev Pro · $count/$target nakupov';
  }

  @override
  String get referralClaim => 'Prevzemi nagrado';

  @override
  String referralClaimed(int months) {
    return 'Prevzetih $months mesecev Pro';
  }

  @override
  String get referralRewardPending => 'Nagrada je shranjena do konca plačane naročnine.';

  @override
  String get referralCampaignTitle => 'Priporočite Omi. Pridobite Pro brezplačno.';

  @override
  String get referralCampaignSubtitle => 'Zanje 10 % popusta na Omi. Zate do 5 mesecev Pro.';

  @override
  String get referralShareInvite => 'Deli povabilo';

  @override
  String get referralYourRewards => 'Tvoje nagrade';

  @override
  String get referralRewardFirstTitle => '2 meseca Pro';

  @override
  String get referralRewardFirstDetail => 'Ko 2 prijatelja kupita Omi';

  @override
  String get referralRewardSecondTitle => 'Še 3 mesece';

  @override
  String get referralRewardSecondDetail => 'Ko kupijo še 3 prijatelji';

  @override
  String get referralClaimShort => 'Prevzemi';

  @override
  String get paymentDeclinedTitle => 'Vaša kartica je bila zavrnjena';

  @override
  String paymentDeclinedMonthlyMessage(String plan, String price) {
    return 'Posodobite kartico ali znova dobite $plan za $price na mesec';
  }

  @override
  String paymentDeclinedAutoMonthlyMessage(String yearly, String date, String monthly, String settings) {
    return 'Vaše letno plačilo $yearly ni uspelo. $date ali pozneje vas bomo prestavili na mesečni paket za $monthly na mesec. Posodobite kartico, če želite ostati pri letnem, ali prekličite v $settings.';
  }

  @override
  String get monthlyMoveTitle => 'Zdaj imate mesečni paket';

  @override
  String monthlyMoveMessage(String date, String price, String settings, String email) {
    return '$date je bilo zaračunano $price, paket se obnavlja mesečno. Prekličite v $settings. Za vračilo pišite na $email.';
  }

  @override
  String get trialChargeDeclinedMessage => 'Vaš paket Omi se ni začel. Posodobite kartico, da ga vklopite.';

  @override
  String paymentDeclinedKeepPlanMessage(String plan) {
    return 'Posodobite kartico, da obdržite $plan';
  }

  @override
  String paymentDeclinedMessage(Object plan) {
    return 'Posodobite kartico, da znova dobite $plan';
  }

  @override
  String get hasLinkedTasksLabel => 'Ima povezane naloge';

  @override
  String get hasTasksFilter => 'Z nalogami';

  @override
  String firmwareUpdateNotInstalledMessage(String version) {
    return 'The update didn\'t install. Your pendant is still on $version. Please try again.';
  }

  @override
  String firmwareUpdateNotInstalledCv1Message(String version) {
    return 'Posodobitev se ni namestila. Obesek še naprej deluje s trenutno vdelano programsko opremo ($version). Namesto ponovnega poskusa posodobitve se obrnite na podporo.';
  }

  @override
  String get firmwareUpdateUnconfirmedMessage =>
      'Couldn\'t confirm the update. Your pendant hasn\'t reconnected yet. Keep it nearby and check its firmware version before trying again.';

  @override
  String get firmwareUpdateUnconfirmedTitle => 'Update Not Confirmed';

  @override
  String get firmwareVerifyingInstallation => 'Confirming installation… This may take up to 3 minutes.';

  @override
  String get monthlySwitchTitle => 'Preklopi na mesečno';

  @override
  String monthlySwitchPlanValue(String plan, String price) {
    return '$plan, $price na mesec';
  }

  @override
  String monthlySwitchNote(String yearly) {
    return 'Nadomesti neplačano letno bremenitev $yearly. Obnavlja se mesečno. Prekličite kadar koli.';
  }

  @override
  String get monthlySwitchDeclined => 'Plačilo je bilo zavrnjeno. Vaš paket se ni spremenil.';

  @override
  String get monthlySwitchUnavailable => 'Preklop trenutno ni na voljo. Namesto tega posodobite kartico.';

  @override
  String get monthlySwitchDoneTitle => 'Zdaj plačujete mesečno';

  @override
  String monthlySwitchDoneBody(String price) {
    return 'Danes plačano $price. Obnavlja se mesečno.';
  }

  @override
  String get processingDeleteScopeChanged => 'Seznam obdelave se je spremenil. Preglejte ga in poskusite znova.';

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
      other: '$limitString brezplačnih minut',
      one: '$limitString brezplačne minute',
    );
    return 'Porabljenih $usedString od $_temp0';
  }

  @override
  String freeMinutesResets(String date) {
    return 'Ponastavitev $date';
  }

  @override
  String get freeCapBody => 'Brezplačno prepisovanje v oblaku je začasno ustavljeno.';

  @override
  String get omiProPlanName => 'Omi Pro';

  @override
  String get freeCapProUnlimited => 'Neomejeno prepisovanje v oblaku';

  @override
  String get freeCapProAccuracy => 'Najboljša natančnost';

  @override
  String get freeCapProWaiting => 'Prepiše vaše čakajoče posnetke';

  @override
  String get planChoiceRowTitle => 'Izberite, kako nadaljevati s prepisovanjem';

  @override
  String get planChoiceRowSubtitle => 'Omi Pro ali na tem telefonu';

  @override
  String get freeCapPhoneSubtitle => 'Brezplačno. Ostane vklopljeno, dokler ne preklopite nazaj.';

  @override
  String get transcribingOnThisPhone => 'Prepisovanje na tem telefonu';

  @override
  String get getPro => 'Pridobite Pro';

  @override
  String get unlock => 'Odkleni';

  @override
  String get transcribeWith => 'Prepisuj z';

  @override
  String get omiCloud => 'Oblak Omi';

  @override
  String get thisPhone => 'Ta telefon';

  @override
  String get onDeviceReady => 'Pripravljeno';

  @override
  String cloudMinutesLeft(int left, int limit, String date) {
    return 'Preostalo $left od $limit min · ponastavitev $date';
  }

  @override
  String cloudMinutesAvailable(int minutes) {
    return 'Na voljo $minutes minut v oblaku';
  }

  @override
  String get switchBack => 'Preklopi nazaj';

  @override
  String get setUpThisPhone => 'Nastavite ta telefon';

  @override
  String get speechRecognition => 'Prepoznavanje govora';

  @override
  String get audioStaysOnPhone => 'Zvok ostane na telefonu';

  @override
  String onDeviceModelDownloadSize(int size) {
    return 'Prenos $size MB';
  }

  @override
  String get downloadNow => 'Prenesi zdaj';

  @override
  String get onWifiLater => 'Pozneje prek Wi-Fi';

  @override
  String get conversationWritingSummary => 'Pišemo vaš povzetek…';

  @override
  String get onTheWayServerWork => 'Delo, ki ga poroča strežnik';

  @override
  String get finishNothingToProcess => 'Še ni ničesar za obdelavo.';

  @override
  String get finishStillProcessing => 'Še v obdelavi. Prikazalo se bo na začetni strani.';

  @override
  String get finishBackToHome => 'Nazaj na začetno';

  @override
  String get conversationSummaryWhenItEnds => 'Povzetek, ko se ta pogovor konča';

  @override
  String get deviceUploadsWaitingOnServer => 'Nalaganja, ki čakajo na strežniku';

  @override
  String get syncSectionUploaded => 'Naloženo';

  @override
  String get deviceUploadsWaitingOnServerSubtitle => 'Vaš zvok je varen v vaši napravi ali telefonu';

  @override
  String conversationSummaryThrough(String time) {
    return 'Povzetek do $time';
  }

  @override
  String get conversationRecentTranscript => 'Nedavni prepis';

  @override
  String get finishAlreadySaved => 'Že shranjeno. Najdete ga v zavihku Domov.';

  @override
  String get finishAudioNotReceived => 'Zvok je še na poti.';

  @override
  String get finishFailedOffline => 'Ni uspelo. Vaš zvok je varen.';

  @override
  String get finishFailed => 'Ni uspelo. Vaš zvok je varen.';

  @override
  String get micBlockedCannotRecord => 'Za snemanje dovolite dostop do mikrofona.';

  @override
  String get couldNotStartRecording => 'Snemanja ni bilo mogoče začeti.';

  @override
  String get restorePurchasesFailed => 'Vašega paketa ni bilo mogoče preveriti.';

  @override
  String get firmwareCheckFailed => 'Posodobitev ni bilo mogoče preveriti.';

  @override
  String get conversationStillPublic => 'Še vedno je v skupni rabi prek povezave.';

  @override
  String get goalSaveFailed => 'Cilja ni bilo mogoče shraniti.';

  @override
  String get goalDeleteFailed => 'Brisanje ni uspelo. Cilj je bil obnovljen.';

  @override
  String get goalsLoadFailed => 'Vaših ciljev ni bilo mogoče naložiti.';

  @override
  String get missingTargetEndedRecording => 'Snemanje se je že končalo.';

  @override
  String get missingTargetMemory => 'Tisti spomin ni več na voljo.';

  @override
  String get missingTargetTask => 'Tista naloga ni več na voljo.';

  @override
  String get missingTargetConversation => 'Tega pogovora ni bilo mogoče odpreti.';

  @override
  String get couldNotRefreshConversations => 'Ni bilo mogoče osvežiti.';

  @override
  String get connectDeviceForOfflineSync => 'Za sinhronizacijo povežite napravo Omi.';

  @override
  String get useDifferentAccountMessage => 'Odjavljeni boste, nastavitve Omi na tem telefonu pa bodo ponastavljene.';

  @override
  String get rayBanMetaNotFoundAfterSetup => 'Očal ni bilo mogoče najti. Ali so vklopljena?';

  @override
  String get couldNotMoveTask => 'Naloge ni bilo mogoče premakniti.';

  @override
  String lockedTasksKept(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Izbrisano. Zaklenjene naloge so ostale ohranjene: $count.',
      one: 'Izbrisano. 1 zaklenjena naloga je ostala ohranjena.',
    );
    return '$_temp0';
  }

  @override
  String get settingNotSaved => 'Te spremembe ni bilo mogoče shraniti.';

  @override
  String get couldNotLoadNotificationSettings => 'Vaših nastavitev ni bilo mogoče naložiti.';

  @override
  String get waitForOmiToFinish => 'Počakajte, da Omi konča.';

  @override
  String get voiceNoteTooShort => 'Prekratko. Pridržite za snemanje.';

  @override
  String get submitAppMissingFields => 'Za oddajo dodajte ime, opis, sliko, kategorijo in zmožnost.';

  @override
  String get appSetupNotFinished => 'Nastavitev še ni končana.';

  @override
  String get finishNothingKeptTitle => 'Nič za ohraniti';

  @override
  String get submitAppFinishDetails => 'Za oddajo dopolnite zgornje podatke o zmožnosti in cenah.';

  @override
  String get finishNothingNew => 'Za zdaj nič novega.';

  @override
  String get takingLongerThanUsual => 'Traja dlje kot običajno. Prikazal se bo v zavihku Domov.';

  @override
  String get couldNotCheckOnIt => 'Ni bilo mogoče preveriti. Poskusite znova.';

  @override
  String get upgradeToOpenThisOne => 'Za odpiranje tega pogovora nadgradite svoj paket.';

  @override
  String get missingTargetConversationGone => 'Ta pogovor je bil izbrisan.';

  @override
  String get cantConnectRightNow => 'Trenutno ni mogoče vzpostaviti povezave.';

  @override
  String get loadOlderFailed => 'Starejših elementov ni bilo mogoče naložiti. Tapnite za poskus znova.';

  @override
  String listeningWithDuration(String duration) {
    return 'Poslušanje · $duration';
  }

  @override
  String get conversationLiveNoEdits => 'Počakajte, da se konča, nato ga spremenite.';

  @override
  String get finishedSummaryReady => 'Povzetek je pripravljen';

  @override
  String get writingSummaryStatus => 'Povzetek se zapisuje…';

  @override
  String get stillWorkingOnIt => 'Še vedno poteka obdelava.';

  @override
  String get deviceReadyToUse => 'Pripravljen za uporabo';

  @override
  String get firmwareUpdateFirmwareTooOld =>
      'Vdelana programska oprema vaše naprave je prestara za to posodobitev. Za pomoč pri posodobitvi naprave se obrnite na podporo.';

  @override
  String get firmwareUpdateAppRequired =>
      'Ta posodobitev vdelane programske opreme zahteva novejšo aplikacijo Omi. Posodobite aplikacijo v trgovini z aplikacijami in nato znova preverite.';

  @override
  String get quietPayerTitle => 'Ni posnetkov že 5 dni';

  @override
  String get quietPayerMessage => 'Preverite svoj Omi.';

  @override
  String get quietPayerCheck => 'Preveri';

  @override
  String get playManageSubscription => 'Upravljaj naročnino';

  @override
  String get playBilledByGoogle => 'Obračunano prek Google Play';

  @override
  String get playPurchasePending => 'Plačilo je v teku. Omi Pro se začne, ko ga Google Play potrdi.';

  @override
  String get playRestoreOtherSignIn =>
      'Vaš Omi Pro je v drugem računu. Prijavite se z računom, uporabljenim za nakup, ali se obrnite na podporo.';

  @override
  String get playRestoreUnavailable => 'Nakupa ni bilo mogoče preveriti. Poskusite znova ali se obrnite na podporo.';

  @override
  String get playRestoreSwitch => 'Zamenjaj račun';

  @override
  String get playRestoreSupport => 'Obrni se na podporo';

  @override
  String get playPurchaseOtherAccount => 'Ta nakup v Google Play pripada drugemu računu Omi.';

  @override
  String get playPurchaseNotConfirmed => 'Nakupa še nismo mogli potrditi. Samodejno bomo poskusili znova.';

  @override
  String get playRenewalTerms =>
      'Samodejno se podaljšuje po prikazani ceni, dokler ne prekličete. Upravljajte ali prekličite kadar koli v Google Play.';

  @override
  String get playPaidAppUnavailable => 'Ni na voljo v Androidu';

  @override
  String get pageNotAvailableInApp => 'Ta stran v aplikaciji ni na voljo.';

  @override
  String get shopOrderPlacedCheckEmail => 'Naročilo je oddano. Potrditev boste našli v e-pošti.';

  @override
  String get prepaidCodeOnlyEntry => 'Unovči predplačniško kodo';

  @override
  String get prepaidCodeOnlyDiscountError => 'Tukaj je mogoče unovčiti samo v celoti vnaprej plačane kode.';

  @override
  String get prepaidCodeEntry => 'Imate kodo?';

  @override
  String get prepaidCodeTitle => 'Unovči kodo';

  @override
  String get prepaidCodeFieldHint => 'Vnesite svojo kodo';

  @override
  String get prepaidCodeRedeem => 'Unovči';

  @override
  String get prepaidCodeRedeemed => 'Koda unovčena';

  @override
  String prepaidCodeResult(String reason) {
    String _temp0 = intl.Intl.selectLogic(
      reason,
      {
        'invalid': 'Ta koda ni veljavna. Preverite jo in poskusite znova.',
        'used': 'Ta koda je že bila uporabljena.',
        'expired': 'Tej kodi je potekla veljavnost.',
        'hasPlan': 'Že imate paket. Vaša koda ni bila uporabljena. Unovčite jo, ko se vaš paket konča.',
        'notPrepaid': 'Te kode ni mogoče unovčiti tukaj. Uporabite jo, ko izberete paket.',
        'notEligible': 'Te kode ni mogoče uporabiti v tem računu.',
        'rateLimited': 'Preveč poskusov. Poskusite pozneje.',
        'other': 'Prišlo je do napake. Poskusite znova.',
      },
    );
    return '$_temp0';
  }

  @override
  String get playStripeBilledOnWeb => 'Obračunano prek omi.me. Prekličite tukaj kadar koli.';

  @override
  String get playStripeBilledOnWebShort => 'Obračunano prek omi.me.';

  @override
  String playStripePlanPaused(String plan) {
    return 'Vaš paket $plan je začasno ustavljen.';
  }

  @override
  String get firmwareNewestSupportedForDevice => 'Vaša naprava že uporablja najnovejšo podprto različico firmwareja';

  @override
  String get firmwareSyncRecordingsFirstTitle => 'Najprej sinhronizirajte posnetke';

  @override
  String get firmwareSyncRecordingsFirstMessage =>
      'Nekateri posnetki so še na vaši napravi. Počakajte, da se dokonča sinhroniziranje s telefonom, nato pa začnite posodobitev.';

  @override
  String get deleteFromServerTitle => 'Izbrišem povsod?';

  @override
  String get deleteFromServerMessage =>
      'Ta posnetek je naložen, vendar še ni prepisan. Z brisanjem se trajno izbriše tudi kopija na Omijevih strežnikih, zato ne bo nikoli prepisan. Tega ni mogoče razveljaviti.';

  @override
  String get deletedRecordingAlreadyTranscribed => 'Že prepisano. Če ga želite odstraniti, izbrišite njegov pogovor.';

  @override
  String get deletedRecordingWillBeProcessed =>
      'Obdelava tega posnetka se bo nadaljevala. Pogovor lahko izbrišeš, ko se prikaže.';

  @override
  String get deleteRecordingKeepsConversation =>
      'Brisanje tukaj odstrani kopijo s telefona. Pogovori že prepisanih posnetkov se ohranijo.';

  @override
  String get batteryRestartToRefresh => 'Ponovno zaženite Omi, da osvežite podatke';

  @override
  String get transcriptHoldLineHint => 'Pritisnite in pridržite vrstico, da poimenujete, kdo govori.';

  @override
  String get experimentalDesign => 'Poskusni dizajn';

  @override
  String get experimentalDesignDescription => 'Preizkusite novi videz pred izidom.';

  @override
  String get endConversationShort => 'Končaj';

  @override
  String get storageUploadedTitle => 'Že naloženo';

  @override
  String get storageUploadedSubtitle => 'Prepisano. Z odstranitvijo kopije na telefonu ne izgubite ničesar.';

  @override
  String get storageFreeUpSpace => 'Sprosti prostor';

  @override
  String get storageNotUploadedTitle => 'Še ni naloženo';

  @override
  String get storageNotUploadedWarning => 'Z brisanjem se ta zvok trajno izgubi.';

  @override
  String get storageDeleteEverything => 'Izbriši vse';

  @override
  String storageFreeUpTitle(String duration) {
    return 'Sprosti $duration?';
  }

  @override
  String get storageFreeUpMessage =>
      'Odstrani kopijo že prepisanega zvoka na tem telefonu. Vaši pogovori ostanejo ohranjeni.';

  @override
  String get storageDeletePendingMessage =>
      'Ta zvok ni naložen, zato ga ni mogoče obnoviti. Med brisanjem se sinhronizacija zaustavi.';

  @override
  String storageDeleteAllTitle(String duration) {
    return 'Izbriši vseh $duration zvoka?';
  }

  @override
  String storageDeleteAllMessage(String duration) {
    return 'Vključuje $duration zvoka, ki ni naložen in ga ni mogoče obnoviti. Med brisanjem se sinhronizacija zaustavi.';
  }

  @override
  String get storageDeleteAllUploadedMessage =>
      'Odstrani vse posnetke, shranjene na tem telefonu. Vaši pogovori ostanejo ohranjeni.';

  @override
  String get storageClearStopping => 'Ustavljanje sinhronizacije…';

  @override
  String storageClearDeleting(String progress) {
    return 'Brisanje… $progress';
  }

  @override
  String get storageClearVerifying => 'Preverjanje, kaj je ostalo…';

  @override
  String storageClearDone(String duration) {
    return 'Izbrisano $duration';
  }

  @override
  String storageClearPartial(String deleted, String remaining) {
    return 'Izbrisano $deleted. $remaining ni bilo mogoče izbrisati.';
  }

  @override
  String storageClearOmiUnreachable(String duration) {
    return '$duration je še vedno na vašem Omi. Povežite ga in poskusite znova.';
  }

  @override
  String get storageClearFailed => 'Brisanje ni uspelo. Poskusite znova.';

  @override
  String get syncDetailsBeingChecked => 'Varnostne kopije shranjenih pogovorov';

  @override
  String get consentPromisesTitle => 'Vaši pogovori ostanejo vaši';

  @override
  String get consentPromiseEncrypted => 'Šifrirano med prenosom in shranjevanjem.';

  @override
  String get consentPromiseOpenSource => 'Omi je odprtokoden, zato lahko vsak preveri, kaj počne.';

  @override
  String get consentPromiseDeleteAnytime => 'Kadar koli izbrišite kateri koli pogovor ali vse svoje podatke.';

  @override
  String get consentPromiseNoTraining =>
      'Naši partnerji za umetno inteligenco svojih modelov ne učijo na vaših pogovorih.';

  @override
  String get permissionPrimingBlocked => 'To je izklopljeno v nastavitvah. Tam to vklopite, da ga lahko uporabljate.';

  @override
  String get permissionPrimingNotificationsTitle => 'Obvestila o nadaljnjih korakih prejmite takoj, ko so pripravljena';

  @override
  String get permissionPrimingNotificationsBody =>
      'Omi pošilja povzetke pogovorov, opomnike za opravila in odgovore iz vaših aplikacij. To lahko kadar koli spremenite v nastavitvah.';

  @override
  String get permissionPrimingNotificationsCta => 'Dovoli obvestila';

  @override
  String get permissionPrimingNotificationsSample => 'Vaš klepet s Samom: 3 nadaljnji koraki za pošiljanje';

  @override
  String get permissionPrimingLocationTitle => 'Zapomnite si, kje so se stvari zgodile';

  @override
  String get permissionPrimingLocationBody =>
      'Omi uporablja vašo lokacijo za beleženje, kje so potekali pogovori, in za podajanje lokalnih odgovorov v klepetu (npr. vreme in bližnji kraji) z uporabo UI in spletnega iskanja. To lahko kadar koli spremenite v Nastavitvah.';

  @override
  String get permissionPrimingLocationCta => 'Dovoli dostop do lokacije';

  @override
  String get permissionPrimingLocationSample => 'Kava s Samom · Središče mesta';

  @override
  String get permissionPrimingBackgroundTitle => 'Omi naj deluje tudi v ozadju';

  @override
  String get pairingHavingTrouble => 'Imate težave?';

  @override
  String get pairingHoldCloseTitle => 'Približajte Omi telefonu';

  @override
  String get pairingLookingForOmi => 'Iskanje naprave Omi …';

  @override
  String get pairingConnecting => 'Povezovanje …';

  @override
  String get pairingConnected => 'Povezano';

  @override
  String get pairingClosedCheckLight => 'Ni lučke? Enkrat pritisnite gumb, da ga vklopite.';

  @override
  String get pairingClosedCheckCharge => 'Še vedno ni lučke? Polnite ga nekaj minut.';

  @override
  String get pairingClosedCheckNear => 'Pridržite napravo ob telefonu in poskusite znova.';

  @override
  String get pairingPickerClosed => 'Nobena naprava ni izbrana.';

  @override
  String get pairingReadyTitle => 'Vaša naprava Omi je pripravljena';

  @override
  String get firstMemoryListeningDevice => 'Poslušanje prek naprave Omi';

  @override
  String get firstMemoryListeningPhone => 'Poslušanje prek telefona';

  @override
  String get firstMemoryMicrophoneNeeded => 'Omi potrebuje dostop do mikrofona, da vas lahko sliši.';

  @override
  String get firstMemoryAllowMicrophone => 'Dovoli mikrofon';

  @override
  String get firstMemoryCouldNotStart => 'Omi ni mogel začeti poslušati. Za zdaj lahko ta korak preskočite.';

  @override
  String get firstMemoryFreeTalkTitle => 'Povejte Omi, kakšen je bil vaš teden';

  @override
  String get firstMemoryFreeTalkDevice =>
      'Samo govorite. Vaša naprava Omi že posluša, zato vam ni treba pritisniti nobenega gumba.';

  @override
  String get firstMemoryFreeTalkPhone => 'Samo govorite. Za zdaj Omi posluša prek telefona.';

  @override
  String get firstMemoryFreeTalkHints =>
      'Na primer: na čem delate, kaj radi počnete v prostem času ali koga boste videli ta teden.';

  @override
  String get firstMemoryTranscriptPlaceholder => 'Med govorom se bodo vaše besede prikazale tukaj.';

  @override
  String get pairingAddDevice => 'Dodaj napravo';

  @override
  String get pairingAddDeviceHint => 'Vklopite napravo in jo približajte telefonu, nato tapnite »Dodaj napravo«.';

  @override
  String get pairingLookingForDevice => 'Iskanje naprave …';

  @override
  String get pairingConnectFailed =>
      'Povezava ni uspela. Preverite, ali lučka sveti rdeče in ali je naprava ob telefonu, ali pa izberite drugo napravo.';

  @override
  String get pairingPickerUnavailable => 'Povezovanja nismo mogli začeti. Poskusi znova čez trenutek.';

  @override
  String get pairingSetupFailed => 'Nastavitev ni bila dokončana. Naprava naj bo blizu telefona, nato poskusite znova.';

  @override
  String get deviceOnboardingSkipStep => 'Preskoči ta korak';

  @override
  String get voiceProfileNotesOnTheWay => 'Vaši zapiski so na poti na začetni zaslon';

  @override
  String get voiceProfileRecordingInProgress =>
      'Omi trenutno snema pogovor. Odprite ga na vrhu zaslona Domov in tapnite »Končaj pogovor«, nato se vrnite in Omi naučite prepoznati svoj glas.';

  @override
  String playbackSkipBack(String seconds) {
    return 'Nazaj za $seconds sekund';
  }

  @override
  String playbackSkipForward(String seconds) {
    return 'Naprej za $seconds sekund';
  }

  @override
  String speakerTalkTime(String duration) {
    return 'Čas govora $duration';
  }

  @override
  String speakerClipPlay(String time) {
    return 'Predvajaj izsek pri $time';
  }

  @override
  String get speakerClipStop => 'Ustavi izsek';

  @override
  String playbackSpeedChange(String speed) {
    return 'Spremeni hitrost na $speed';
  }

  @override
  String get deviceCatchUpFromOmi => 'iz naprave Omi';

  @override
  String get deviceNotUploading => 'Nalaganje ni mogoče';

  @override
  String get deviceSafeOnPhone => 'varno shranjeno v tem telefonu';

  @override
  String deviceUploadingQueue(String duration) {
    return '$duration se nalaga';
  }

  @override
  String get onTheWayMovingFromOmi =>
      'Zvok se prenaša iz naprave Omi v ta telefon. Pogovori se bodo prikazovali sproti, ko prispejo.';

  @override
  String get uploadsNotGoingThrough => 'Nalaganje ne deluje';

  @override
  String uploadsSafeOnPhone(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Posnetki so varno shranjeni v tem telefonu. Število posnetkov: $count. Omi samodejno poskuša znova.',
      one: '1 posnetek je varno shranjen v tem telefonu. Omi samodejno poskuša znova.',
    );
    return '$_temp0';
  }

  @override
  String get syncDetailsCouldNotUpload => 'Nalaganje ni uspelo';

  @override
  String get localAudioKeepRecent => 'Zadnjih 7 dni';

  @override
  String get localAudioKeepAlways => 'Vedno';

  @override
  String get localAudioKeepRecentSubtitle => 'Nedavni pogovori se predvajajo takoj. Do 2 GB.';

  @override
  String get localAudioKeepAlwaysSubtitle => 'Vsi posnetki ostanejo v tem telefonu.';

  @override
  String get syncCardNoNewRecordings => 'Ni novih posnetkov za sinhronizacijo';

  @override
  String get deviceAlsoCatchingUp => 'prenaša se tudi iz naprave Omi';

  @override
  String localAudioKeepDays(int days) {
    return '$days dni';
  }

  @override
  String get localAudioKeepUntilDeleted => 'Do izbrisa';

  @override
  String get localAudioKeepCurrentSubtitle =>
      'Vaša trenutna nastavitev. Spremenite jo tako, da izberete eno od spodnjih možnosti.';

  @override
  String get localAudioKeepRecentConfirmTitle => 'Želite obdržati samo zadnjih 7 dni?';

  @override
  String get localAudioKeepRecentConfirmMessage =>
      'Zvok, starejši od 7 dni, bo odstranjen iz tega telefona. Pogovori bodo ostali, prav tako zvok, ki ga Omi hrani v oblaku.';

  @override
  String get localAudioKeepRecentConfirmAction => 'Odstrani starejši zvok';

  @override
  String homeLockedTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Čakajoči posnetki: $count',
      one: '1 čakajoči posnetek',
    );
    return '$_temp0';
  }

  @override
  String get homeLockedSubtitle => 'Varno shranjeno · odklenite za branje';

  @override
  String get homeLockedSubtitleNoPlans => 'Varno shranjeno · obdelava prekinjena';

  @override
  String homeOlderNotesTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Starejši zapiski: $count',
      one: '1 starejši zapisek',
    );
    return '$_temp0';
  }

  @override
  String get homeOlderNotesSubtitle => 'Starejše od 30 dni · ni izbrisano';

  @override
  String get olderNotesTitle => 'Starejše od 30 dni';

  @override
  String get olderNotesPlan => 'Brezplačni paket prikazuje zapiske zadnjih 30 dni. Pro znova prikaže starejše.';

  @override
  String get freeHistoryNoticeTitle => 'Za starejše zapiske bo potreben Pro';

  @override
  String freeHistoryNoticeBody(String date, int days, String page) {
    return 'Začetek: $date. Od takrat brezplačni paket prikazuje zapiske zadnjih $days dni. Starejši zapiski so skriti, ne izbrisani. Pro znova prikaže vse. Vse lahko kadar koli izvozite v nastavitvah, v razdelku »$page«.';
  }

  @override
  String olderNotesSafe(String page) {
    return 'Nič ni izbrisano. Vse lahko izvozite v nastavitvah, v razdelku »$page«.';
  }

  @override
  String get homeTakingLonger => 'Traja dlje kot običajno';

  @override
  String get homeFinishingOpensWhenReady => 'Odpre se takoj, ko bo pripravljen';

  @override
  String get activityOnThisPhone => 'Na tem telefonu';

  @override
  String activityUnlinkedRecordings(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          'Ni bilo mogoče ugotoviti, s katerim računom je nastalo $count posnetkov v tem telefonu. Ostanejo v telefonu.',
      many:
          'Ni bilo mogoče ugotoviti, s katerim računom je nastalo $count posnetkov v tem telefonu. Ostanejo v telefonu.',
      few:
          'Ni bilo mogoče ugotoviti, s katerim računom so nastali $count posnetki v tem telefonu. Ostanejo v telefonu.',
      one: 'Ni bilo mogoče ugotoviti, s katerim računom je nastal $count posnetek v tem telefonu. Ostane v telefonu.',
    );
    return '$_temp0';
  }

  @override
  String activityOnThisPhoneSummary(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count posnetkov, shranjenih samo na tem telefonu',
      one: '1 posnetek, shranjen samo na tem telefonu',
    );
    return '$_temp0';
  }

  @override
  String get activityTranscribeAll => 'Prepiši vse';

  @override
  String homeRowCouldNotFinish(String title) {
    return 'Ni bilo mogoče dokončati „$title“';
  }

  @override
  String get homeRowCouldNotFinishUntitled => 'Pogovora ni bilo mogoče dokončati';

  @override
  String get homeRecordingCouldNotSend => 'Posnetka ni bilo mogoče poslati';

  @override
  String get cancelCheckMyOmi => 'Preveri moj Omi';

  @override
  String get firstMemoryKeepTalking => 'Nadaljuj z govorom…';

  @override
  String get firstMemoryGotYourVoice => 'Tvoj glas je prepoznan';

  @override
  String paywallTrialPerMonth(String price) {
    return '$price/mes.';
  }

  @override
  String paywallTrialSavePercent(int percent) {
    return 'Prihraniš $percent%';
  }

  @override
  String get deviceOnboardingEndConversationSaved => 'Shranjeno. Začel se je nov pogovor.';

  @override
  String get deviceOnboardingDoubleTapMute => 'Utišaj / Vklopi zvok';

  @override
  String get pairingWakeStepPress => 'Pritisnite gumb in ga držite, dokler Omi ne zavibrira.';

  @override
  String get pairingWakeStepLight =>
      'Poiščite rdečo lučko, ki sveti neprekinjeno ali utripa. Rdeča pomeni, da je naprava vklopljena in pripravljena za seznanitev. Je že rdeča? Vse je pripravljeno.';

  @override
  String get pairingWakeStepClose => 'Držite jo ob telefonu, nato tapnite Nadaljuj.';

  @override
  String get pairingChooseDifferentDevice => 'Izberi drugo napravo';

  @override
  String get pairingStillConnecting =>
      'Še vedno se povezuje… Preverite, ali lučka sveti rdeče in ali je naprava tik ob telefonu.';

  @override
  String get pairingSwitchingDevice => 'Prekinjam to povezavo…';

  @override
  String get pairingHelpTitle => 'Pomoč pri seznanjanju';

  @override
  String get pairingHelpLightTitle => 'Kaj pomeni lučka';

  @override
  String get pairingHelpLightRed => 'Rdeča: vklopljena in pripravljena za seznanitev';

  @override
  String get pairingHelpLightBlinking => 'Utripajoča rdeča: vklopljena in čaka, da telefon nastavi uro';

  @override
  String get pairingHelpLightBlue => 'Modra: povezana s telefonom';

  @override
  String get pairingHelpLightOff =>
      'Brez lučke: naprava je izklopljena ali je baterija prazna. Polnite jo nekaj minut.';

  @override
  String get pairingHelpPowerTitle => 'Vklop in izklop';

  @override
  String get pairingHelpTurnOn => 'Vklop: pritisnite gumb in ga držite, dokler Omi ne zavibrira.';

  @override
  String get pairingHelpTurnOff => 'Izklop: držite gumb 3 sekunde.';

  @override
  String get pairingHelpWaitAfterOff => 'Ste jo pravkar izklopili? Pred ponovnim vklopom počakajte nekaj sekund.';

  @override
  String get pairingHelpStillTitle => 'Se še vedno ne poveže?';

  @override
  String get pairingHelpKeepClose => 'Omi držite tik ob telefonu, pri čemer naj bo Bluetooth vklopljen.';

  @override
  String get pairingHelpRestart => 'Izklopite in znova vklopite Omi, nato poskusite znova.';

  @override
  String get pairingHelpOtherDevices => 'Uporabljate drugo napravo? Oglejte si vse podprte naprave';

  @override
  String get connectClaudeTitle => 'Poveži Claude';

  @override
  String get connectClaudeStepCopy => 'Kopiramo povezavo do strežnika Omi';

  @override
  String get connectClaudeStepAdd => 'Prilepi jo v povezovalnik po meri';

  @override
  String get connectClaudeStepApprove => 'Tapni Dodaj, nato Poveži in se prijavi v Omi';

  @override
  String get connectClaudeStepRoutine => 'Poimenuj ga Omi in prilepi, kar smo kopirali';

  @override
  String get connectClaudeStepApi => 'Tapni API, nato Ustvari';

  @override
  String get connectClaudeStepToken => 'Kopiraj žeton, vrni se in ga prilepi';

  @override
  String get connectClaudePasteEmpty => 'Ni kaj prilepiti. Najprej kopiraj v Claudu.';

  @override
  String get connectClaudeTokenMissing => 'To ni žeton. Kopiraj ga v Claudu in ga prilepi sem.';

  @override
  String get connectClaudeRejected => 'Claude tega žetona ni sprejel. V Claudu ustvari novega in ga prilepi.';

  @override
  String get connectClaudeStepLink => 'Tapni Končano, kopiraj povezavo API, vrni se in jo prilepi';

  @override
  String get connectClaudeLinkMissing => 'To ni povezava API. Kopiraj jo v Claudu in jo prilepi sem.';

  @override
  String get connectClaudeOpen => 'Kopiraj povezavo in odpri Claude';

  @override
  String get disconnectClaude => 'Odklopi Claude';

  @override
  String get disconnectClaudeQuestion => 'Odklopim Claude?';

  @override
  String get disconnectClaudeMessage =>
      'Claude ne bo več mogel dostopati do tvojih spominov, pogovorov ali nalog v Omi.';

  @override
  String connectClaudeClientIdHint(String clientId) {
    return 'Če Claude zahteva OAuth Client ID, vnesi $clientId, polje za skrivni ključ odjemalca pa pusti prazno.';
  }

  @override
  String get connectAiPromptGearHint => 'ChatGPT, Claude ali svoje agente lahko povežeš kadar koli v Nastavitvah.';

  @override
  String get recapNotifyTitle => 'Dnevni povzetek je pripravljen';

  @override
  String get recapNotifyBody =>
      'Omi povzame tvoj dan: najpomembnejše trenutke, odločitve in naloge. Vklopi obvestila, da boš vsak povzetek dobil takoj, ko bo pripravljen.';

  @override
  String get recapNotifyAllow => 'Vklopi obvestila';

  @override
  String get livePreviewLiveTextReason => 'Poglejte, kako se vaše besede prikazujejo, medtem ko govorite.';

  @override
  String paywallTrialFirstChargeOn(String date) {
    return 'Če začnete danes, prva bremenitev okoli $date';
  }

  @override
  String get storageDeleteFromPhone => 'Izbriši s tega telefona';

  @override
  String get storageDeleteFromOmi => 'Izbriši z vašega Omi';

  @override
  String storageDeletePhoneTitle(String duration) {
    return 'Izbriši $duration s tega telefona?';
  }

  @override
  String storageDeleteOmiTitle(String duration) {
    return 'Izbriši $duration z vašega Omi?';
  }

  @override
  String get pairingYourDevices => 'Vaše naprave';

  @override
  String get pairingYourDevicesHint => 'Tapnite napravo, ki jo želite povezati.';

  @override
  String get pairingDeviceNearby => 'V bližini';

  @override
  String get pairingDeviceNotNearby => 'Ni v bližini';

  @override
  String get pairingDeviceChecking => 'Preverjanje…';

  @override
  String get pairingDeviceCurrent => 'Trenutna naprava';

  @override
  String get pairingDeviceCouldNotConnect => 'Povezava ni uspela';

  @override
  String get pairingDeviceOptions => 'Možnosti naprave';

  @override
  String get pairingRemoveDevice => 'Odstrani iz Omi';

  @override
  String get pairingRemoveDeviceFailed =>
      'Te naprave ni bilo mogoče odstraniti. Poskusite znova ali jo odstranite v Nastavitve > Omi > Dodatki.';

  @override
  String get pairingPairNewDevice => 'Seznani novo napravo';

  @override
  String get pairingNewDeviceHint =>
      'Naprava že povezana? Izberi jo zgoraj. Novo napravo vklopi in jo drži blizu telefona.';

  @override
  String get voiceSetupTitle => 'Naučite Omi prepoznavati glasove';

  @override
  String voiceSetupProgress(int done, int total) {
    return '$done/$total končano';
  }

  @override
  String get voiceSetupReadyTitle => 'Prepoznavanje glasu je vklopljeno';

  @override
  String voiceSetupReadyCount(int count, int total) {
    return 'Glasovi, ki jih Omi prepozna: $count/$total';
  }

  @override
  String get voiceSetupOwnVoice => 'Vaš glas';

  @override
  String get voiceSetupOwnVoiceDone => 'Omi prepozna vaš glas';

  @override
  String get voiceSetupOwnVoiceTodo => 'Tako vas Omi nikoli ne bo zamenjal za koga drugega';

  @override
  String get voiceSetupCloudAudio => 'Zvok v oblaku';

  @override
  String get voiceSetupCloudAudioDone => 'Posnetki se shranjujejo, da se Omi lahko uči iz njih';

  @override
  String get voiceSetupCloudAudioTodo => 'Omi se glasove uči iz shranjenih posnetkov';

  @override
  String get voiceSetupRemember => 'Zapomnite si glasove oseb, ki jih označite';

  @override
  String get voiceSetupRememberDone => 'Omi shrani kratek vzorec glasu vsake osebe, ki jo označite';

  @override
  String get voiceSetupRememberTodo => 'Omi shrani kratek vzorec glasu, ko nekoga označite';

  @override
  String get voiceSetupTurnOn => 'Vklopite';

  @override
  String get voiceSetupTeach => 'Naučite Omi';

  @override
  String voiceBlockerRememberDetail(String name) {
    return 'Vklopite shranjevanje glasov, da bo Omi naslednjič prepoznal osebo $name.';
  }

  @override
  String get voiceBlockerCloudTitle => 'Zvok v oblaku je izklopljen';

  @override
  String voiceBlockerCloudDetail(String name) {
    return 'Omi se glasove uči iz shranjenih posnetkov. Vklopite zvok v oblaku, da bo Omi prepoznal osebo $name.';
  }

  @override
  String get voiceNotSaved => 'Glas ni shranjen';

  @override
  String get personVoiceSection => 'Glas';

  @override
  String personVoiceRecognized(String name) {
    return 'Omi prepozna glas osebe $name';
  }

  @override
  String personVoiceLearning(String name) {
    return 'Omi se uči glasu osebe $name…';
  }

  @override
  String get personVoiceNoSample => 'Še ni vzorca glasu';

  @override
  String personVoiceNoSampleDetail(String name) {
    return 'Označite osebo $name v pogovoru in Omi bo shranil kratek vzorec njenega glasu.';
  }

  @override
  String personVoiceNeedsSeconds(int seconds, String name) {
    return 'Še približno $seconds s razločnega govora od $name bo dovolj.';
  }

  @override
  String confidenceNextVoiceSetup(String name) {
    return 'Omi potrebuje tudi vzorec glasu osebe $name. Najprej dokončajte nastavitev glasu na strani Osebe.';
  }

  @override
  String confidenceNextVoiceLabel(String name) {
    return 'Omi potrebuje tudi vzorec glasu osebe $name. Označite jo v pogovoru.';
  }

  @override
  String peopleDeletePartial(int deleted, int total) {
    return 'Vseh ni bilo mogoče izbrisati: izbrisanih $deleted/$total. Poskusite znova izbrisati preostale.';
  }

  @override
  String get voiceProfileEndToTeach =>
      'Omi trenutno snema pogovor. Končajte ga in Omi ga bo kot običajno shranil, nato pa prisluhnil vašemu glasu.';

  @override
  String get voiceProfileEndAndTeach => 'Končajte pogovor in naučite Omi';

  @override
  String get voiceProfileOmiPaused =>
      'Vaš Omi je začasno ustavljen. Nadaljujte snemanje, da Omi naučite svojega glasu.';

  @override
  String get voiceProfileCouldNotResume => 'Snemanja ni bilo mogoče nadaljevati. Poskusite znova.';

  @override
  String get voiceProfileCouldNotEnd => 'Pogovora ni bilo mogoče končati. Poskusite znova.';

  @override
  String get voiceSetupReadyEmpty => 'V pogovoru izgovorite ime nekoga in Omi se bo naučil prepoznati glas te osebe';

  @override
  String get storageOnThisPhone => 'Na tem telefonu';

  @override
  String get storageOnYourOmi => 'Na vašem Omi';

  @override
  String storageOnPhoneAndOmi(String phone, String device) {
    return 'Na tem telefonu $phone · Na vašem Omi $device';
  }

  @override
  String storageDeletePendingTitle(String duration) {
    return 'Izbriši $duration zvoka?';
  }

  @override
  String phoneKeptAudioTitle(String duration) {
    return '$duration v telefonu';
  }

  @override
  String get phoneKeptAudioSubtitle =>
      'Omi je to shranil v vašem telefonu. Vaš telefon to brezplačno prepisuje med polnjenjem.';

  @override
  String get phoneKeptAudioTranscribing => 'Prepisovanje v tem telefonu…';

  @override
  String get phoneKeptAudioSettingUp => 'Pripravljanje prepisa v telefonu';

  @override
  String get phoneKeptAudioWaitingForWifi => 'Povežite se z Wi-Fi, da nastavite prepisovanje v telefonu';

  @override
  String get phoneKeptAudioUnsupported =>
      'Ta telefon ne more prepisovati na napravi. Nadgradite na Omi Pro za prepis v oblaku.';

  @override
  String get processOnPhoneNow => 'Prepiši na tem telefonu';

  @override
  String get useThisMonthsMinutes => 'Uporabi minute za ta mesec';

  @override
  String get phoneKeptUploadStarted => 'Nalaganje z uporabo minut za ta mesec';

  @override
  String cloudHeldAudioTitle(String duration) {
    return '$duration čaka';
  }

  @override
  String get heldAudioWaitingTitle => 'Čaka na obdelavo';

  @override
  String get heldAudioWaitingStatus => 'Čaka na obdelavo';

  @override
  String get heldAudioKeptNotice => 'Shranjeno v vašem telefonu. Naši strežniki ga hranijo 60 dni.';

  @override
  String get heldAudioUpgradeToProcess => 'Nadgradite za takojšnjo obdelavo';

  @override
  String get cloudHeldAudioBody => 'Obdelava zdaj porabi minute za ta mesec, najprej najnovejše posnetke.';

  @override
  String get cloudHeldAudioProcessing => 'Obdelava';

  @override
  String heldProcessStarted(String duration) {
    return 'Obdelava $duration';
  }

  @override
  String heldProcessPartial(String processed, String left) {
    return 'Obdelava $processed. Za $left je zmanjkalo minut za ta mesec.';
  }

  @override
  String get heldProcessNoMinutes => 'Za ta mesec ni več minut';

  @override
  String get heldProcessNothingWaiting => 'Nič ne čaka na obdelavo';

  @override
  String get onDeviceChargingOnly => 'Prenesi samo med polnjenjem';

  @override
  String get onDeviceModelChoice => 'Model';

  @override
  String get onDeviceModelChoiceBody => 'Vsak model podpira različne jezike. Prenese se samo model, ki ga uporabljaš.';

  @override
  String get onDeviceModelAuto => 'Samodejno';

  @override
  String onDeviceModelAutoValue(String model) {
    return 'Samodejno ($model)';
  }

  @override
  String onDeviceModelAutoBody(String model) {
    return 'Izbere model za jezik tvoje transkripcije. Uporabljaš $model.';
  }

  @override
  String get onDeviceModelParakeetBody =>
      '25 evropskih jezikov, vključno z angleščino, španščino, francoščino, nemščino, italijanščino, portugalščino, poljščino, nizozemščino, ruščino in ukrajinščino.';

  @override
  String get onDeviceModelSenseVoiceBody => 'Kitajščina, kantonščina, japonščina, korejščina in angleščina.';

  @override
  String get onDeviceModelWhisperSmallBody =>
      'Skoraj 100 jezikov. Uporabi ta model, če drugi ne podpirajo tvojega jezika.';

  @override
  String get onDeviceModelWhisperBaseBody => 'Skoraj 100 jezikov. Manjši in hitrejši, vendar manj natančen.';

  @override
  String get onDeviceModelLowMemory =>
      'Ta telefon ima manj kot 6 GB pomnilnika, zato uporablja Whisper base namesto večjih modelov.';

  @override
  String get onDeviceModelSwitchTitle => 'Zamenjam govorni model?';

  @override
  String onDeviceModelSwitchMessage(String model, String size) {
    return 'Trenutni model bo izbrisan s tega telefona, prenesen pa bo $model ($size).';
  }

  @override
  String get onDeviceModelSwitch => 'Zamenjaj';

  @override
  String get firmwareBatteryNeedsCharger =>
      'Za posodobitev postavite Omi na polnilnik. Podatek o bateriji je morda zastarel.';

  @override
  String get pairingDeviceStillConnecting => 'Povezovanje še poteka · držite napravo poleg telefona';

  @override
  String get pairingDeviceTapToRetry => 'Tapnite za ponovni poskus';

  @override
  String get pairingStopConnecting => 'Ustavite povezovanje';

  @override
  String pairingNotNearbyCount(int count) {
    return 'Ni v bližini ($count)';
  }

  @override
  String get recapRecordedTitle => 'Čas snemanja';

  @override
  String get recapRecordedExplainer => 'Govor, posnet v pogovorih tega povzetka.';

  @override
  String get recapScreenTimeTitle => 'Čas pred zaslonom';

  @override
  String get recapScreenTimeExplainer => 'Iz Omi za Mac. Premori, daljši od 5 minut, niso upoštevani.';

  @override
  String get recapNoMemories => 'V tem povzetku ni novih spominov.';

  @override
  String get recapNoTasks => 'V tem povzetku ni novih nalog.';

  @override
  String get newOwnerOfferTitle => 'Preden odideš';

  @override
  String get newOwnerOfferSubtitle => 'Pridobi prvo leto Omi Pro po enkratni ceni za nove lastnike.';

  @override
  String get newOwnerOfferPeriod => 'za prvo leto';

  @override
  String newOwnerOfferThen(String regular) {
    return 'Nato $regular/leto. Prekliči kadar koli.';
  }

  @override
  String newOwnerOfferEnds(String date) {
    return 'Ponudba se konča $date';
  }

  @override
  String get newOwnerOfferCta => 'Izkoristi ponudbo';

  @override
  String newOwnerOfferFinePrint(String price, String regular) {
    return 'Danes bo bremenjeno $price. Naročnina se podaljša po $regular/leto, razen če prekličeš v »Nastavitve > Načrt in uporaba«.';
  }

  @override
  String newOwnerOfferRowMinutesMeta(String price, String date) {
    return 'Prvo leto Pro za $price do $date';
  }

  @override
  String get newOwnerOfferLastDayTitle => 'Zadnji dan cene za nove lastnike';

  @override
  String newOwnerOfferLastDayMeta(String price, String date) {
    return 'Cena $price za prvo leto Pro se konča $date';
  }

  @override
  String get connectAgentAdd => 'Dodaj agenta';

  @override
  String get connectAgentAddTitle => 'Dodaj agenta';

  @override
  String get connectAgentAddHint => 'Claude Code, Codex, moj pomočnik …';

  @override
  String get connectAgentAddNameEmpty => 'Vnesite ime za agenta.';

  @override
  String connectAgentAddNameTooLong(int max) {
    return 'Uporabite največ $max znakov.';
  }

  @override
  String get connectAgentAddNameReserved => 'Uporabite ime brez »(Omi app)«.';

  @override
  String connectAgentAddNameTaken(String name) {
    return 'Agent z imenom $name je že povezan. Raje ga odprite s seznama.';
  }

  @override
  String get connectAgentKeyCopiedNote =>
      'Ključ kopiran. Prilepite ga samo v skrivni trezor vašega agenta, nato pa počistite odložišče.';

  @override
  String get connectAgentCopyKeyQuestion => 'Kopirati sam ključ?';

  @override
  String connectAgentCopyKeyMessage(String name) {
    return 'Kdokoli s tem ključem lahko bere vaše spomine in pogovore v Omi, dokler ga ne prekličete. Prilepite ga samo v skrivni trezor agenta $name, nikoli v pogovor.';
  }

  @override
  String get connectAgentCopyKey => 'Kopiraj ključ';

  @override
  String get connectAgentKeyWhat => 'Ključ';

  @override
  String disconnectAgentQuestion(String name) {
    return 'Odklopiti $name?';
  }

  @override
  String get connectMuseStepPrompt => 'Prilepite poziv v Muse';

  @override
  String get connectMuseStepClientId => 'Vnesite ID odjemalca Omi';

  @override
  String get connectMuseStepApprove => 'Odprite povezavo in se prijavite v Omi';

  @override
  String get connectMuseCopyClientId => 'Kopiraj ID odjemalca';

  @override
  String get connectMuseClientIdWhat => 'ID odjemalca';

  @override
  String get homeAgentCardTitle => 'Povežite z Omi orodja AI, ki jih že uporabljate';

  @override
  String get onboardingAiToolsTitle => 'Kateri AI uporabljate?';

  @override
  String get onboardingAiToolsOther => 'Drugo';

  @override
  String get moreAgents => 'Več agentov';

  @override
  String get moreApps => 'Več aplikacij';

  @override
  String get connectAgentAgents => 'Agenti';

  @override
  String get connectAgentWaitingToConnect => 'Čakanje na povezavo';

  @override
  String get connectAgentLinkOnce => 'Povezava deluje samo enkrat in poteče čez 1 uro.';

  @override
  String get connectAgentNewLinkShort => 'Nova povezava';

  @override
  String get onboardingAiToolsNone => 'Ne uporabljam orodij AI';

  @override
  String get onboardingAiToolsPick => 'Izberite eno, da ga povežete z Omi.';

  @override
  String get deviceLinkNotConnected => 'Ni priključen';

  @override
  String deviceLinkNotConnectedSince(String time) {
    return 'Ni priključen od $time';
  }

  @override
  String deviceLinkNotNearby(String device) {
    return '$device ni v bližini';
  }

  @override
  String get deviceLinkNotNearbyHint => 'Približajte ga ali preverite, ali je napolnjen';

  @override
  String get yourDaysTitle => 'Vaši dnevi';

  @override
  String get yourDaysPreviousWeek => 'Prejšnji teden';

  @override
  String get yourDaysNextWeek => 'Naslednji teden';

  @override
  String get yourDaysPreviousMonth => 'Prejšnji mesec';

  @override
  String get yourDaysNextMonth => 'Naslednji mesec';

  @override
  String get yourDaysLoadFailed => 'Vaših dni ni bilo mogoče naložiti';

  @override
  String get yourDaysCountsPartial => 'Nekateri pogovori morda manjkajo v teh številkah';

  @override
  String get yourDaysAskAboutWeek => 'Vprašaj o tem tednu';

  @override
  String get yourDaysTodaySoFar => 'Danes za zdaj';

  @override
  String yourDaysRecapTonight(String time) {
    return 'povzetek danes zvečer ob $time';
  }

  @override
  String get yourDaysNoRecapYet => 'Še brez povzetka';

  @override
  String get yourDaysWriteRecap => 'Napiši povzetek';

  @override
  String get yourDaysWriting => 'Pisanje…';

  @override
  String get yourDaysNothingRecorded => 'Nič ni posneto';

  @override
  String get yourDaysLight => 'Malo';

  @override
  String get yourDaysBusy => 'Veliko';

  @override
  String yourDaysDayCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Dni: $count',
      one: '1 dan',
    );
    return '$_temp0';
  }

  @override
  String get yourDaysSummarize => 'Povzemi te dneve';

  @override
  String get yourDaysAsk => 'Vprašaj o njih';

  @override
  String get yourDaysSeeConversations => 'Poglej pogovore';

  @override
  String yourDaysSummarizePrompt(String range) {
    return 'Povzemi moje dneve ($range): kaj se je zgodilo, katere odločitve so padle in kaj je še odprto.';
  }

  @override
  String get activityLogTitle => 'Dnevnik aktivnosti';

  @override
  String get activityLogChangesTitle => 'Spremembe, ki jih je naredil Omi';

  @override
  String get activityLogHistoryTitle => 'Zgodovina obdelave';

  @override
  String get activityLogHistoryEmpty => 'Nič za prikaz';

  @override
  String get activityLogAllChanges => 'Vse spremembe';

  @override
  String activityLogTidiedPeople(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Počiščene osebe: $count',
      one: 'Počiščena 1 oseba',
    );
    return '$_temp0';
  }

  @override
  String activityLogChangedMemories(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Posodobljeni spomini: $count',
      one: 'Posodobljen 1 spomin',
    );
    return '$_temp0';
  }

  @override
  String activityLogChangedTasks(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Posodobljene naloge: $count',
      one: 'Posodobljena 1 naloga',
    );
    return '$_temp0';
  }

  @override
  String activityLogFixedTerms(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Popravljena črkovanja: $count',
      one: 'Popravljeno 1 črkovanje',
    );
    return '$_temp0';
  }

  @override
  String activityLogChangedConversations(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Posodobljeni pogovori: $count',
      one: 'Posodobljen 1 pogovor',
    );
    return '$_temp0';
  }

  @override
  String activityLogMadeChanges(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Narejene spremembe: $count',
      one: 'Narejena 1 sprememba',
    );
    return '$_temp0';
  }

  @override
  String dayPageRecordingAt(String time) {
    return 'Snemanje · $time';
  }

  @override
  String dayPageDreamPeople(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Dream je počistil osebe: $count',
      one: 'Dream je počistil 1 osebo',
    );
    return '$_temp0';
  }

  @override
  String dayPageDreamChanges(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Dream je naredil spremembe: $count',
      one: 'Dream je naredil 1 spremembo',
    );
    return '$_temp0';
  }

  @override
  String phoneOnlyCardTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Posnetki samo na tem telefonu: $count',
      one: 'Samo 1 posnetek na tem telefonu',
    );
    return '$_temp0';
  }

  @override
  String phoneOnlySendBefore(String date) {
    return 'Pošlji pred $date';
  }

  @override
  String get phoneOnlyTapToTryAgain => 'Tapnite za ponoven poskus';

  @override
  String get phoneOnlyRecordingPaused => 'Snemanje v premoru';

  @override
  String get phoneOnlySheetTitle => 'Samo na tem telefonu';

  @override
  String get phoneOnlySheetBody => 'Omi lahko prepiše zvok, star do 60 dni.';

  @override
  String phoneOnlyDaysLeft(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Preostalih dni: $count',
      one: 'Še 1 dan',
      zero: 'Zadnji dan',
    );
    return '$_temp0';
  }

  @override
  String get phoneOnlyTranscribeAll => 'Prepiši vse';

  @override
  String get phoneOnlyTranscribeBoth => 'Prepiši oba';

  @override
  String get phoneOnlyRemindLater => 'Opomni me čez 3 dneve';

  @override
  String get phoneOnlySaveAudio => 'Shrani zvok';

  @override
  String get phoneOnlySaveAll => 'Shrani vse';

  @override
  String get phoneOnlySaveFailed => 'Shranjevanje zvoka ni uspelo.';

  @override
  String get phoneOnlyTooOld => 'Prestar za prepis';

  @override
  String get yourDaysAskWeekDraft => 'Povzemi ta teden';

  @override
  String get yourDaysAskDaysDraft => 'Povzemi te dneve';

  @override
  String activityLogMoreChanges(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'še $count',
      one: 'še 1',
    );
    return '$_temp0';
  }

  @override
  String get connectAgentIntroTitle => 'Povežite Omi s svojimi agenti umetne inteligence';

  @override
  String get onboardingAiToolsMemoryTitle => 'Dajte svoji umetni inteligenci spomin';

  @override
  String get onboardingAgentExample1 => 'Priya želi račun za Halvorsen do četrtka. Naj ga pripravim?';

  @override
  String get onboardingAgentExample2 => 'Marko želi v torek ob 10. govoriti o cenah. Pošljem vabilo?';

  @override
  String get onboardingAgentExample3 => 'Dana pravi, da je podaljšanje odvisno od popravka uvajanja. Sestavim odgovor?';

  @override
  String get onboardingAgentExample4 => 'Lena pravi, da bo srečanje ekipe v Ashevillu. Naj zamenjam hotel?';

  @override
  String get onboardingAgentExample5 => 'Joon rabi varnostni vprašalnik pred klicem z Acme. Ga začnem izpolnjevati?';

  @override
  String get onboardingAgentExample6 => 'Ines pravi, da uprava želi podatke o odhodih strank, ne prihodkih. Predelam?';

  @override
  String get onboardingAgentExample7 => 'Tom je vajin sestanek prestavil na sredo. Prej želi osnutek načrta.';

  @override
  String get onboardingAgentExample8 => 'Kenji želi do 14. na seznamu za razgovor le pet imen. Jih izberem?';

  @override
  String get onboardingAgentExample9 => 'Ben po klicu čaka na vaš odgovor o ceni pilotnega projekta. Ga sestavim?';

  @override
  String get onboardingAgentExample10 => 'Rosina ekipa pred ponedeljkovim pregledom rabi pisni načrt migracije.';

  @override
  String get onboardingAgentExample11 => 'Mia ima v soboto rojstni dan. Omenila je modro jakno. Jo poiščem?';

  @override
  String get onboardingAgentExample12 => 'Babica bo junija stara 90 let. Naj vas tisti teden spomnim na klic?';

  @override
  String get onboardingAgentExample13 => 'Jonah za rojstni dan želi komplet za izdelavo rdečega robota. Ga poiščem?';

  @override
  String get onboardingAgentExample14 => 'Keiko nastopa v četrtek ob 18. Naj prestavim vaš klic ob isti uri?';

  @override
  String get onboardingAgentExample15 => 'Ravijeva sestra pride v petek. Želite ideje za večerjo za štiri?';

  @override
  String get onboardingAgentExample16 => 'Obletnico imate 14. Omenili ste, da si Maren želi gramofon.';

  @override
  String get onboardingAgentExample17 => 'Hana želi vaš recept za droži. Ga pošljem?';

  @override
  String get onboardingAgentExample18 => 'Mama bo aprila stara 60 let. Naj začnem načrtovati pot v Kjoto?';

  @override
  String get onboardingAgentExample19 => 'Noor ste obljubili fotografije z bajrama. Jih pošljem zdaj?';

  @override
  String get onboardingAgentExample20 => 'Dev pristane v petek ob 9.40. Naj v koledar dodam, da ga greste iskat?';

  @override
  String get onboardingAgentExample21 => 'Vodovodar pride v torek med 8. in 12. Naj rezerviram dopoldne?';

  @override
  String get onboardingAgentExample22 =>
      'Mehanik pravi, da bo menjava zavor stala 640 \$ in je rok marec. Vas spomnim?';

  @override
  String get onboardingAgentExample23 =>
      'Ga. Okafor pravi, da je rok za oddajo obrazca za izlet v ponedeljek. Vas spomnim?';

  @override
  String get onboardingAgentExample24 => 'Najemnina s 1. 2. naraste na 1.850 \$. Preverim datum obvestila?';

  @override
  String get onboardingAgentExample25 => 'Zmanjkalo vam je jajc in ovsenega mleka. Oboje dodam na seznam?';

  @override
  String get onboardingAgentExample26 => 'Uradnik pravi, da vam potni list poteče maja. Začnem postopek za novega?';

  @override
  String get onboardingAgentExample27 => 'Ura klavirja bo odslej ob četrtkih ob 16.15. Prilagodim ure prevzemov Maye?';

  @override
  String get onboardingAgentExample28 => 'Biscuit mora na cepljenje 3. marca. Rezerviram termin?';

  @override
  String get onboardingAgentExample29 => 'Urad za dovoljenja se ob petkih zapre ob 16. Greste raje v četrtek?';

  @override
  String get onboardingAgentExample30 => 'Računovodja želi potrdila do 31. januarja. Ustvarim mapo?';

  @override
  String get onboardingAgentExample31 => 'Omenili ste učenje portugalščine. Bi ji namenili 10 minut na dan?';

  @override
  String get onboardingAgentExample32 => 'Ramen na Peti ulici je po vašem najboljši v mestu. Lokacija je shranjena.';

  @override
  String get onboardingAgentExample33 => 'Ta teden ste trikrat omenili maraton. Želite načrt treninga?';

  @override
  String get onboardingAgentExample34 => 'Trije so priporočili isto knjigo o Kjotu. Zdaj je na vašem bralnem seznamu.';

  @override
  String get onboardingAgentExample35 => 'Očeta morate poklicati nazaj. Rezerviram 20 minut v nedeljo?';

  @override
  String get onboardingAgentExample36 => 'Vaša ideja s poti domov je shranjena: majhna knjižnica v avli.';

  @override
  String get onboardingAgentExample37 => 'V četrtek želite Mayo vprašati o službi. Pripravim zapiske za pogovor?';

  @override
  String get onboardingAgentExample38 => 'Povzetek predavanja: tri glavne ideje in vaše vprašanje. Ga želite?';

  @override
  String get onboardingAgentExample39 => 'Pri večerji ste rekli, da je bila Lizbona leta 2019, ne 2018. Preverim?';

  @override
  String get onboardingAgentExample40 => 'Med sprehodom ste Jen obljubili recept. Ga pošljem zdaj?';

  @override
  String get onboardingAgentExample41 => 'Hči je trikrat vprašala o Luni. Želite odgovor, primeren zanjo?';

  @override
  String get onboardingAgentExample42 => 'Izvajalcu pravite »tisti s kombijem«. Želite njegovo številko?';

  @override
  String get onboardingAgentExample43 => 'Na hodniku ste rekli: »Proračun še enkrat v četrtek.« Dodam v koledar?';

  @override
  String get onboardingAgentExample44 => 'V soboto naj bi tekli 5 km. Še velja? Vas spomnim ob 6.30?';

  @override
  String get onboardingAgentExample45 => 'Ani ste povedali, da odpade pot v Berlin. Sprostim rezervacijo hotela?';

  @override
  String get onboardingAgentExample46 => 'Tajska restavracija se zapre ob 22. Zdaj je 21.40. Naj pokličem?';

  @override
  String get onboardingAgentExample47 => 'Omenili ste, da bazilika vene. Nastavim opomnik za zalivanje?';

  @override
  String get homeListeningHintMessage => 'Govorite kot običajno. Povzetek se prikaže nekaj minut po tem, ko končate.';

  @override
  String get homeSampleConversationTitle => 'Vaš prvi dan z Omijem';

  @override
  String get homeSampleConversationLabel => 'Primer';

  @override
  String get homeSampleConversationSummary =>
      'Zobna ambulanta mora prestaviti vaše čiščenje zob s četrtka. Ponudili so petek ob 10 in ga bodo zadržali, če jih pokličete do srede.';

  @override
  String get homeSampleConversationTask => 'Do srede poklicati zobno ambulanto in potrditi petek ob 10';

  @override
  String get homeSampleConversationLine1 =>
      'Pozdravljeni, kličemo iz zobne ambulante. Prestaviti moramo vaše čiščenje zob v četrtek.';

  @override
  String get homeSampleConversationLine2 => 'Petek bi lahko ustrezal. Preverim in vas pokličem nazaj.';

  @override
  String get homeSampleConversationLine3 => 'Velja. Petek ob 10 je prost. Pokličite do srede in ga zadržimo.';

  @override
  String phoneOnlySavePreparing(int done, int total) {
    final intl.NumberFormat doneNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String doneString = doneNumberFormat.format(done);
    final intl.NumberFormat totalNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String totalString = totalNumberFormat.format(total);

    return 'Pripravljanje $doneString od $totalString';
  }

  @override
  String phoneOnlySavePartial(int saved, int total, int failed) {
    final intl.NumberFormat savedNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String savedString = savedNumberFormat.format(saved);
    final intl.NumberFormat totalNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String totalString = totalNumberFormat.format(total);
    final intl.NumberFormat failedNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String failedString = failedNumberFormat.format(failed);

    return 'Shranjeno: $savedString od $totalString datotek. Ni bilo mogoče prebrati: $failedString.';
  }

  @override
  String phoneOnlySaveNoSpace(int gigabytes) {
    final intl.NumberFormat gigabytesNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String gigabytesString = gigabytesNumberFormat.format(gigabytes);

    return 'Ni dovolj prostora. Za shranjevanje tega zvoka potrebujete približno $gigabytesString GB.';
  }

  @override
  String phoneOnlySaveUnmatchedTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Posnetki, ki jih ni mogoče povezati z vašim računom: $count',
      one: 'Posnetka ni mogoče povezati z vašim računom',
    );
    return '$_temp0';
  }

  @override
  String phoneOnlySaveUnmatchedMessage(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Morda so iz drugega računa, ki je bil uporabljen v tem telefonu.',
      one: 'Morda je iz drugega računa, ki je bil uporabljen v tem telefonu.',
    );
    return '$_temp0';
  }

  @override
  String get phoneOnlyDownloadAll => 'Prenesite vse';

  @override
  String get captureCheckSttKey => 'Preverite ključ API';

  @override
  String get captureSttAudioRefused => 'Del zvoka ni prepisan';

  @override
  String get capturePhoneWarm => 'Telefon se segreva, premor';

  @override
  String cancelOfferMoreDaysBody(int days, String date) {
    return 'Pridobite še $days dni brezplačno. Vaše preizkusno obdobje zdaj traja do $date.';
  }

  @override
  String cancelOfferMoreDaysAccept(int days) {
    return 'Pridobite še $days dni brezplačno';
  }

  @override
  String cancelOfferMoreDaysApplied(String date) {
    return 'Končano. Vaše brezplačno preizkusno obdobje zdaj traja do $date.';
  }

  @override
  String cancelOfferPerMonthFirstYear(String price) {
    return '$price/mes. prvo leto';
  }

  @override
  String cancelOfferPerMonthNextYear(String price) {
    return '$price/mes. naslednje leto';
  }

  @override
  String cancelOfferBilledYearly(String amount, String date, String renewal) {
    return 'Letno obračunavanje: $amount dne $date, nato $renewal na leto. Danes se ne zaračuna nič.';
  }

  @override
  String cancelOfferSwitchToYearly(String amount, String date, String renewal) {
    return 'Vaš načrt preide na letno plačilo. Letno obračunavanje: $amount dne $date, nato $renewal na leto. Danes se ne zaračuna nič.';
  }

  @override
  String cancelOfferStayPerMonth(String price) {
    return 'Ostanite za $price/mes.';
  }

  @override
  String cancelOfferBilledApplied(String amount, String date) {
    return 'Končano. Zaračunali vam bomo $amount dne $date.';
  }

  @override
  String cancelOfferConfirmTitle(String amount, String date) {
    return '$amount bo zaračunano $date';
  }

  @override
  String cancelOfferConfirmBody(String price, String renewal) {
    return 'To je $price/mes. za eno leto, nato $renewal na leto. Danes se ne zaračuna nič.';
  }

  @override
  String cancelOfferConfirmSwitchBody(String price, String renewal) {
    return 'Vaš načrt preide na letno plačilo. To je $price/mes. za eno leto, nato $renewal na leto. Danes se ne zaračuna nič.';
  }

  @override
  String get cancelOfferConfirmKeep => 'Obdrži moj načrt';

  @override
  String get cancelTrialTitle30 => 'Vzemite 30 dni brezplačno';

  @override
  String get cancelTrialTitle45 => 'Vzemite še 15 dni brezplačno';

  @override
  String get cancelTrialSub30 => 'Teden hitro mine. Ves mesec častimo mi.';

  @override
  String get cancelTrialSub45 => 'Še niste prepričani? Vzemite si čas, častimo mi.';

  @override
  String get cancelTrialBadge => 'Enkratna ponudba';

  @override
  String get cancelTrialWas7 => '7 dni';

  @override
  String get cancelTrialWas30 => '30 dni';

  @override
  String get cancelTrialFree30 => '30 dni\nbrezplačno';

  @override
  String get cancelTrialFree45 => '45 dni\nbrezplačno';

  @override
  String get cancelTrialUnit => 'Omi Pro';

  @override
  String get cancelTrialToday => 'Danes \$0';

  @override
  String get cancelTrialTodayBody => 'Vse v Pro ostane odklenjeno.';

  @override
  String get cancelTrialReminder => 'Brez presenečenj';

  @override
  String get cancelTrialReminderBody => 'Opomnili vas bomo 3 dni pred koncem.';

  @override
  String cancelTrialTermsYear(String date, String price) {
    return 'Brezplačno do $date, nato $price na leto. Do takrat lahko kadar koli prekličete.';
  }

  @override
  String cancelTrialTermsMonth(String date, String price) {
    return 'Brezplačno do $date, nato $price na mesec. Do takrat lahko kadar koli prekličete.';
  }

  @override
  String get cancelTrialAccept30 => 'Prevzemi 30 brezplačnih dni';

  @override
  String get cancelTrialAccept45 => 'Prevzemi še 15 brezplačnih dni';

  @override
  String cancelPaidTitleMonth(String price) {
    return 'Naslednji mesec za $price';
  }

  @override
  String get cancelPaidTitleYear => 'Plačamo polovico naslednjega leta';

  @override
  String get cancelPaidSubtitle => 'Ostanite pri Omi Pro in ohranite vse svoje ugodnosti.';

  @override
  String cancelPaidAcceptMonth(String price) {
    return 'Pridobite mesec za $price';
  }

  @override
  String get cancelPaidAcceptYear => 'Pridobite 6 mesecev brezplačno';

  @override
  String get cancelPaidFreeYear => '6 mesecev\nbrezplačno';

  @override
  String get cancelPaidUnitYear => 'v naslednjem letu naročnine';

  @override
  String get cancelPaidUnitMonth => 'za cel mesec uporabe Omi Pro';

  @override
  String cancelPaidTodayYear(String date) {
    return 'Naročnino imate plačano do $date.';
  }

  @override
  String cancelPaidTodayMonth(String price, String date) {
    return 'Vaš mesec za $price se začne $date.';
  }

  @override
  String get cancelPaidFact => 'Vse ostane na voljo';

  @override
  String get cancelPaidFactBody => 'Ohranite vse funkcije Omi Pro.';

  @override
  String cancelPaidTermsMonth(String price, String date, String renewal, String renewalDate) {
    return '$price plačate $date, nato $renewal na mesec od $renewalDate. Prekličete lahko kadar koli.';
  }

  @override
  String cancelPaidTermsYear(String price, String date, String renewal, String renewalDate) {
    return '$price za leto plačate $date, nato $renewal na leto od $renewalDate. Prekličete lahko kadar koli.';
  }

  @override
  String get deviceCalendarTitle => 'Koledar naprave';

  @override
  String get deviceCalendarConnectBody => 'Sinhronizirajte koledarje s te naprave za zapiske s sestankov in klepet.';

  @override
  String get deviceCalendarAccessOff => 'Dostop do koledarja je izklopljen. Vklopite ga v nastavitvah.';

  @override
  String get deviceCalendarNoCalendars => 'Na tej napravi ni koledarjev.';

  @override
  String get deviceCalendarOnThisDevice => 'Na tej napravi';

  @override
  String get deviceCalendarSynced => 'Koledar je sinhroniziran';

  @override
  String get paywallTrialMonthlyNoTrial => 'Brez brezplačnega preizkusa';

  @override
  String paywallTrialChargedToday(String price) {
    return '$price, bremenitev danes';
  }

  @override
  String get paywallPlanHeadline => 'To dobite z Omi Pro.';

  @override
  String get syncWaitingAutoRetry =>
      'Vaš zvok je shranjen na tem telefonu. Omi ga bo še naprej poskušal samodejno naložiti.';

  @override
  String get syncBackupChecking => 'Omi preverja, ali je strežnik prejel ves zvok, posnet v živo.';

  @override
  String syncDeleteWholeRecording(int count) {
    return 'To bo izbrisalo vseh $count zvočnih datotek v tem posnetku.';
  }

  @override
  String syncPhonePending(String duration) {
    return '$duration na tem telefonu brez potrjene transkripcije';
  }

  @override
  String get syncReviewRecordings => 'Preglej posnetke';

  @override
  String syncPhoneReviewBody(String duration) {
    return 'Pošlji $duration posnetkov s tega telefona v Omi za transkripcijo? To porabi minute v oblaku.';
  }

  @override
  String get syncSendToCloud => 'Pošlji v oblak';

  @override
  String get syncKeepOnPhone => 'Obdrži na telefonu';

  @override
  String get syncPhoneReviewFailed =>
      'Ti posnetki trenutno niso na voljo za transkripcijo v oblaku. Prosimo, poskusite ponovno pozneje.';

  @override
  String get checkingRecording => 'Preverjanje snemanja…';

  @override
  String get noFailedRecordings => 'Ni neuspešnih posnetkov';

  @override
  String get reprocessShort => 'Ponovno obdelaj';

  @override
  String chatSourcesCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count virov',
      one: '1 vir',
    );
    return '$_temp0';
  }

  @override
  String get taskProjects => 'Projekti';

  @override
  String get taskProjectUnknown => 'Projekt ni na voljo';

  @override
  String get taskProjectNew => 'Nov projekt';

  @override
  String get taskProjectRename => 'Preimenuj projekt';

  @override
  String get taskProjectArchive => 'Arhiviraj projekt';

  @override
  String get taskProjectRestore => 'Obnovi projekt';

  @override
  String get taskProjectAnchor => 'Izberi nedodeljeno nalogo, da začneš ta projekt.';

  @override
  String get taskProjectName => 'Ime projekta';

  @override
  String get taskProjectMove => 'Premakni v projekt';

  @override
  String get taskProjectError => 'Posodobitev projekta je spodletela. Poskusite znova.';

  @override
  String get taskProjectLoadError => 'Nalaganje projektov je spodletelo.';

  @override
  String get taskProjectPartial =>
      'Nekaterih nalog ni bilo mogoče premakniti. Preverite, ali imajo projekt in naloge isti cilj.';

  @override
  String get taskProjectArchived => 'Arhiviran';

  @override
  String get taskProjectMismatch => 'Izberi odprt projekt z istim ciljem.';

  @override
  String taskProjectAuto(String name) {
    return 'Dodana v $name';
  }

  @override
  String get taskProjectCreateFailed => 'Novega projekta ni bilo mogoče ustvariti. Ta naloga morda že ima projekt.';

  @override
  String get projectCreateAction => 'Ustvari projekt';

  @override
  String get projectFirstTask => 'Prva naloga';

  @override
  String get projectChooseTask => 'Izberi obstoječo nalogo';

  @override
  String get projectNoProjects => 'Ni še projektov';

  @override
  String get projectEmptyHint => 'Sorodne naloge združite v projekt, da ostanejo skupaj.';

  @override
  String get projectAlreadyExists => 'Projekt s tem imenom že obstaja.';

  @override
  String get projectArchivedHint => 'Pred dodajanjem nalog obnovite ta projekt.';

  @override
  String get projectSavedTaskRetry => 'Naloga je shranjena. Poskusite znova, da dokončate ustvarjanje projekta.';

  @override
  String get projectUseTask => 'Uporabi to nalogo';

  @override
  String get projectChooseTitle => 'Izberi nalogo';

  @override
  String get projectCreatedFeedback => 'Projekt je ustvarjen';

  @override
  String get taskProjectPickerTitle => 'Projekt';

  @override
  String get syncDetailsWaitingToUpload => 'Čaka na nalaganje';

  @override
  String get syncDetailsOnDeviceOnly => 'Le na napravi';

  @override
  String get dreamReportExplainer =>
      'Dream pospravlja vaš račun v ozadju. Popravlja tipkarske napake in napačno slišana imena v vaših pogovorih, združuje dvojnike in to, o čem govorite, pretvarja v spomine in predlagane naloge.';

  @override
  String get dreamReportPassExplainer =>
      'Vsak zagon je en prehod: en pregled tega, kaj se je spremenilo v vašem računu od zadnjega. Vsako spremembo, ki jo naredi Dream, lahko razveljavite v Nedavnih spremembah.';

  @override
  String get googleTasksDueDateOnly =>
      'Vaše naloge se sinhronizirajo z vašim računom Google Tasks. Google Tasks ohrani datum zapadlosti, ne pa časa, zato vas lastni opomniki Omi še naprej opozorijo ob času, ki ste ga nastavili.';

  @override
  String get phoneRecordingsPickerTitle => 'Posnetki v napravi';

  @override
  String get phoneRecordingsPickerHint => 'Izberite posnetke za prepis v oblaku. Dokler ne potrdite, se nič ne pošlje.';

  @override
  String get phoneRecordingsSearch => 'Iskanje po dnevu ali času';

  @override
  String get phoneRecordingFromOmi => 'Z Omi';

  @override
  String phoneRecordingsSelected(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Izbranih posnetkov: $count',
      one: 'Izbran 1 posnetek',
    );
    return '$_temp0';
  }

  @override
  String phoneRecordingsSendDuration(String duration) {
    return 'Pošlji $duration v oblak';
  }

  @override
  String phoneRecordingsSendTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Pošlji posnetke ($count) v oblak?',
      one: 'Pošlji 1 posnetek v oblak?',
    );
    return '$_temp0';
  }

  @override
  String get storageSavedBackupsTitle => 'Shranjene varnostne kopije pogovorov';

  @override
  String get storageSavedBackupsSubtitle =>
      'Vaši pogovori so že shranjeni. Z brisanjem teh kopij v telefonu sprostite prostor, a kratkih presledkov, ki jih prepis v napravi ni zajel, ni več mogoče obnoviti.';

  @override
  String get storageDeleteBackups => 'Izbriši varnostne kopije s tega telefona';

  @override
  String storageDeleteBackupsTitle(String duration) {
    return 'Izbriši varnostne kopije pogovorov ($duration)?';
  }

  @override
  String get storageDeleteBackupsMessage =>
      'Shranjeni pogovori ostanejo. Kratkih presledkov, ki jih prepis v napravi ni zajel, iz teh kopij kasneje ni več mogoče obnoviti. Med brisanjem se sinhronizacija začasno ustavi.';

  @override
  String storageDeleteAllBackupsNote(String duration) {
    return 'Izbriše tudi shranjene varnostne kopije pogovorov ($duration). Kratkih presledkov, ki jih prepis v napravi ni zajel, kasneje ni več mogoče obnoviti.';
  }

  @override
  String get diagnosticsHistoryUnavailable => 'Zgodovina povezav ni na voljo';

  @override
  String get beeAudioKeyTitle => 'Zvočni ključ Bee';

  @override
  String get beeAudioKeyIntro =>
      'Vdelana programska oprema Bee 0.6.1 in novejša šifrira zvok. Omi ga dešifrira v tem telefonu s ključem vaše zapestnice. Zapestnica, ki že ima ključ, novega ne sprejme, zato Omi potrebuje ključ, ki ga zapestnica že uporablja. Pridobite ga s prijavo v Bee ali ga prilepite, če ga imate. Ključ je treba pridobiti le enkrat, nato se znova uporablja.';

  @override
  String get beeAudioKeyStoredNone => 'Za to zapestnico ni shranjenega ključa';

  @override
  String get beeAudioKeyStoredToken => 'Shranjeno: celoten žeton ključa Bee';

  @override
  String get beeAudioKeyStoredBareKey => 'Shranjeno: 16-bajtni zvočni ključ';

  @override
  String beeAudioKeyLastConnection(String status) {
    return 'Zadnja povezava: $status';
  }

  @override
  String get beeAudioKeyFetchTitle => 'Pridobite ključ s prijavo v Bee';

  @override
  String get beeAudioKeyFetchBody =>
      'Omi pošilja enake zahteve kot aplikacija Bee. Prilepite žeton seje (glavo x-bee-token iz zahteve aplikacije Bee) in obnovitveno geslo ali vrednosti x-bee-proof in x-bee-secret iz iste zahteve. Pošljejo se samo strežnikom Bee in se ne shranijo. Ohrani se le pridobljeni ključ, v varni shrambi tega telefona.';

  @override
  String get beeAudioKeyConnectFirst => 'Najprej povežite zapestnico, da lahko Omi prebere njen ID naprave.';

  @override
  String get beeAudioKeySessionTokenLabel => 'Žeton seje (x-bee-token)';

  @override
  String get beeAudioKeyPassphraseLabel => 'Obnovitveno geslo';

  @override
  String get beeAudioKeyOrProofSecret => 'Ali namesto obnovitvenega gesla:';

  @override
  String get beeAudioKeyProofLabel => 'Dokaz (x-bee-proof)';

  @override
  String get beeAudioKeySecretLabel => 'Skrivnost (x-bee-secret)';

  @override
  String get beeAudioKeyFetchButton => 'Pridobi ključ';

  @override
  String get beeAudioKeyFetching => 'Pridobivanje...';

  @override
  String get beeAudioKeyPasteTitle => 'Prilepite ključ, ki ga že imate';

  @override
  String get beeAudioKeyPasteBody =>
      'Prilepite 16-bajtni zvočni ključ ali celoten 108-bajtni žeton ključa Bee v obliki hex ali base64. Deluje tudi celoten okvir za namestitev ključa, začetni 18 C0 se odstrani samodejno.';

  @override
  String get beeAudioKeyPasteLabel => 'Ključ ali žeton ključa';

  @override
  String get beeAudioKeyInvalid =>
      'Pričakovan je 16-bajtni ključ ali 108-bajtni žeton ključa Bee v obliki hex ali base64.';

  @override
  String get beeAudioKeyWrongBracelet => 'Ta žeton ključa je bil izdan za drugo zapestnico.';

  @override
  String get beeAudioKeySave => 'Shrani ključ';

  @override
  String get beeAudioKeyReplace => 'Zamenjaj ključ';

  @override
  String get beeAudioKeyCopy => 'Kopiraj ključ';

  @override
  String get beeAudioKeyRemove => 'Odstrani ključ';

  @override
  String get beeAudioKeyRemoveTitle => 'Želite odstraniti zvočni ključ Bee?';

  @override
  String get beeAudioKeyRemoveBody =>
      'Omi ne bo mogel dešifrirati zvoka s te zapestnice, dokler znova ne dodate ključa. Ključ na zapestnici se ne spremeni. Če želite ključ obdržati, ga najprej kopirajte.';

  @override
  String get beeAudioKeySaved =>
      'Ključ je shranjen. Za uporabo prekinite povezavo z zapestnico in jo znova vzpostavite.';

  @override
  String get beeAudioKeyCopied => 'Ključ je kopiran. Shranite ga na zasebno mesto.';

  @override
  String get beeAudioKeySaveFailed => 'Ključa ni bilo mogoče shraniti.';

  @override
  String get beeAudioKeyFetchFailed => 'Ključa ni bilo mogoče pridobiti. Poskusite znova.';

  @override
  String get beeFetchSessionRejected => 'Bee ni sprejel žetona seje. Kopirajte novega in poskusite znova.';

  @override
  String get beeFetchRecoveryNotFound => 'Bee za ta račun ni vrnil obnovitvenega ključa.';

  @override
  String get beeFetchWrongPassphrase => 'Obnovitveno geslo se ne ujema. Preverite besede in poskusite znova.';

  @override
  String get beeFetchCredentialsRejected => 'Bee ni sprejel dokaza in skrivnosti.';

  @override
  String get beeFetchUnreadableResponse => 'Odgovor Bee ni vseboval žetona ključa za to zapestnico.';

  @override
  String get beeFetchNetwork => 'Strežnikov Bee ni bilo mogoče doseči. Preverite povezavo in poskusite znova.';

  @override
  String get beeFetchServerError => 'Strežnik Bee je vrnil napako. Poskusite znova pozneje.';

  @override
  String get beeEncryptionReady => 'Šifriran zvok deluje.';

  @override
  String get beeEncryptionAwaitingAudio => 'Ključ je nastavljen. Čakam na zvok z zapestnice, da ga potrdi.';

  @override
  String get beeEncryptionOpus => 'Zapestnica pošilja zvok Opus, ki ga Omi iz Bee še ne dekodira.';

  @override
  String get beeEncryptionNoSecureIds => 'Zapestnica se ni odzvala na zahtevo za varni ID.';

  @override
  String get beeEncryptionSealedNoKey =>
      'Zapestnica že ima ključ. Pridobite ali prilepite ga tukaj, nato se znova povežite.';

  @override
  String get beeEncryptionNeedsFullToken =>
      'Zapestnica še nima ključa in potrebuje celoten 108-bajtni žeton ključa Bee. Pridobite ga s prijavo v Bee.';

  @override
  String get beeEncryptionInstallNoReply => 'Zapestnica se ni odzvala na namestitev ključa.';

  @override
  String get beeEncryptionInstallRejected => 'Zapestnica je zavrnila žeton ključa.';

  @override
  String get beeEncryptionNoSessionNonce => 'Zapestnica ni poslala enkratnika seje (nonce).';

  @override
  String get beeEncryptionKeyDoesNotDecrypt =>
      'Zvok prihaja, vendar se ne dešifrira. Shranjeni ključ verjetno ni od te zapestnice.';

  @override
  String get beeEncryptionSetupFailed => 'Nastavitev šifriranega zvoka ni uspela. Znova se povežite za nov poskus.';

  @override
  String beeFirmwareNeedsKey(String name, String version) {
    return 'Vaša naprava $name uporablja vdelano programsko opremo v$version, ki šifrira zvok.\n\nOmi ga lahko dekodira, ko ima zvočni ključ zapestnice: odprite Nastavitve naprave, tapnite Zvočni ključ Bee, pridobite ključ s prijavo v Bee ali prilepite ključ, ki ga že imate, nato se znova povežite.\n\nDokler ključ ni dodan, snemanje zvoka s to programsko opremo ne bo delovalo.';
  }

  @override
  String get beeAudioKeyCopyTitle => 'Želite kopirati ključ?';

  @override
  String get beeAudioKeyCopyBody =>
      'Kdorkoli ima ta ključ, lahko dešifrira zvok z vaše zapestnice, druge aplikacije pa lahko berejo odložišče. Takoj ga prilepite na zasebno mesto. Omi izprazni odložišče po 1 minuti.';

  @override
  String get restoreNoPlanHint =>
      'Ni najdenega aktivnega paketa. Ali vaš nakup vključuje Pro? Povezavo ali kodo poiščite v e-pošti z naročilom.';

  @override
  String get restoreEnterCode => 'Vnesite kodo';

  @override
  String get shopifyClaimUsed => 'Ta ponudba je bila že uveljavljena.';

  @override
  String get shopifyClaimHasPlan => 'Že imate aktivni paket.';

  @override
  String get shopifyClaimRevoked => 'Ta ponudba ni več na voljo.';

  @override
  String get shopifyClaimInvalid => 'Ta povezava ni veljavna. Izvirno povezavo poiščite v e-pošti z naročilom.';

  @override
  String get shopifyClaimFailed => 'Omi Pro ni bilo mogoče uveljaviti. Prosimo, poskusite ponovno.';

  @override
  String shopifyClaimSuccess(String date) {
    return 'Omi Pro je aktiven do $date.';
  }

  @override
  String get playRestoreOtherSignInTitle => 'Našli smo vaš Omi Pro';

  @override
  String get playRestoreUnavailableTitle => 'Obnovitev ni bila dokončana';

  @override
  String get summaryReadingTranscript => 'Branje prepisa…';

  @override
  String get summaryGeneratingTitle => 'Ustvarjanje naslova…';

  @override
  String get summarySafeToLeave => 'Deluje v ozadju · mirno lahko odidete';

  @override
  String get summaryStageTranscriptReady => 'Prepis je pripravljen';

  @override
  String get summaryStageTitleAndActionItems => 'Naslov in naloge';

  @override
  String get freePlanPhoneOnlyDesc => 'Vaš brezplačni paket prepisuje v telefonu. Nadgradite za prepis v oblaku.';

  @override
  String get cloudHeldAudioBodyFree =>
      'Vsak pritisk pretvori en posnetek v prepis, brez povzetka, in porabi minute tekočega meseca.';

  @override
  String get phoneKeptAudioLinkedSubtitle =>
      'Ta zvok pripada shranjenim pogovorom, zato ga vaš telefon ne more prepisati. Nadgradite na Omi Pro za prepis v oblaku.';

  @override
  String phoneKeptAudioMixedSubtitle(String freeAmount, String linkedAmount) {
    return 'Vaš telefon brezplačno prepisuje $freeAmount med polnjenjem. Preostali $linkedAmount pripadajo shranjenim pogovorom in potrebujejo Omi Pro.';
  }

  @override
  String get continueOnThisPhone => 'Nadaljuj na tem telefonu';

  @override
  String cloudTranscriptionEndsOn(String date) {
    return 'Prepis v oblaku se konča $date';
  }

  @override
  String cloudTranscriptionThrough(String date) {
    return 'Prepis v oblaku do $date';
  }

  @override
  String get cloudWindowPaywallBody =>
      'Ohranite takojšnje prepise v oblaku z Omi Pro. Sicer Omi preide na neomejen brezplačen prepis na napravi — samodejno čez noč med polnjenjem telefona ali na zahtevo kadar koli (porablja baterijo).';

  @override
  String cloudWindowPaywallUnsupportedBody(String date) {
    return 'Ta telefon ne more prepisovati na napravi. Nadgradite na Omi Pro, da lahko prepisujete še po $date.';
  }

  @override
  String get phoneHelpUnsupportedTitle => 'Zakaj ta telefon ne more prepisovati';

  @override
  String get phoneHelpAndroid17Body =>
      'Prepis brez povezave je v Androidu 17 začasno ustavljen, da se preprečijo zrušitve. Vaši posnetki ostanejo varno v telefonu — ali nadgradite na Omi Pro za takojšen prepis v oblaku.';

  @override
  String get phoneHelpProcessorBody =>
      'Prepis na napravi zahteva podprt 64-bitni procesor telefona. Vaši posnetki ostanejo varno v telefonu — ali nadgradite na Omi Pro za takojšen prepis v oblaku.';

  @override
  String get phoneHelpUnavailableBody =>
      'Prepis na napravi za ta telefon ali jezik še ni na voljo. Vaši posnetki ostanejo varno v telefonu — ali nadgradite na Omi Pro za takojšen prepis v oblaku.';

  @override
  String get phoneHelpLinkedTitle => 'Zakaj tega vaš telefon ne more prepisati';

  @override
  String get phoneHelpLinkedBody =>
      'Ta zvok je dodaten govor za pogovore, že shranjene v oblaku. Njegovo prepisovanje v telefonu bi ustvarilo podvojene pogovore. Nadgradite na Omi Pro, da se samodejno združi z vašimi shranjenimi pogovori.';

  @override
  String get phoneHelpHowTitle => 'Kako deluje prepis v telefonu';

  @override
  String get phoneHelpChargingTitle => 'Brezplačno čez noč med polnjenjem';

  @override
  String get phoneHelpChargingBody =>
      'Omi samodejno prepisuje shranjene posnetke, ko je telefon priklopljen na polnilnik (enkrat potrebuje Wi-Fi za prenos govornega modela).';

  @override
  String get phoneHelpOnDemandTitle => 'Na zahtevo kadar koli';

  @override
  String phoneHelpOnDemandBody(String button) {
    return 'Dotaknite se $button za takojšnjo obdelavo (porablja baterijo).';
  }

  @override
  String get phoneHelpProTitle => 'Takoj z Omi Pro';

  @override
  String get phoneHelpProBody =>
      'Nadgradite za prepise v oblaku v realnem času in oznake govorcev brez čakanja na polnilnik.';

  @override
  String leadAgentNeedsSetup(String name) {
    return '$name še nima nastavljenega glasu. Kopirajte ta poziv in ga prilepite v pogovor z $name, da bo agent lahko odgovarjal na gumb na pendantu.';
  }

  @override
  String get leadAgentCopySetupPrompt => 'Kopiraj navodilo za nastavitev glasu';

  @override
  String leadAgentSentTo(String name) {
    return 'Poslano agentu $name';
  }

  @override
  String leadAgentSentDelivered(String name) {
    return 'Poslano agentu $name · Dostavljeno';
  }

  @override
  String leadAgentSentQueued(String name) {
    return 'Poslano agentu $name · V čakalni vrsti';
  }

  @override
  String get personaSourcesTitle => 'Naj vaša persona uporablja zasebne podatke?';

  @override
  String get personaSourcesPublishTitle => 'Ali naj bo vaša persona javna?';

  @override
  String personaSourcesPublicBody(String name) {
    return '„$name“ je javna. Ljudje, ki se z njo pogovarjajo, se lahko naučijo iz vsega, kar uporablja.';
  }

  @override
  String get personaSourcesNow => 'Trenutno lahko to vključuje vaše zasebne spomine in nedavne pogovore.';

  @override
  String personaSourcesPublishBody(String name) {
    return 'Ko bo „$name“ javna, se bodo ljudje, ki se z njo pogovarjajo, lahko učili iz vsega, kar uporablja. Izberite, kaj bo to.';
  }

  @override
  String get personaSourcesPublicOnly => 'Uporabi samo javne podatke';

  @override
  String get personaSourcesPublicOnlyDetail =>
      'Samo spomini, označeni kot javni, in vaše povezane objave na X. Omi ustrezno prepiše vašo persono in njen opis.';

  @override
  String get personaSourcesAllow => 'Dovoli zasebne podatke';

  @override
  String get personaSourcesAllowDetail =>
      'Tudi vaše zasebne spomine in nedavne pogovore. Drugi ljudje lahko izvedo, kaj je v njih.';

  @override
  String get personaSourcesLater =>
      'Dokler ne izberete, se nič ne spremeni. Odgovorite ali to spremenite v Nastavitvah, v razdelku Podatki in zasebnost.';

  @override
  String get personaSourcesChangeLater => 'To lahko pozneje spremenite v Nastavitvah, v razdelku Podatki in zasebnost.';

  @override
  String get personaSourcesSavedPublicOnly => 'Shranjeno. Omi prepisuje vašo persono.';

  @override
  String get personaSourcesSavedAllowed => 'Shranjeno. Vaša persona lahko uporablja zasebne podatke.';

  @override
  String get personaSourcesSetting => 'Javna persona';

  @override
  String get personaSourcesSettingDetail => 'Česa se ljudje lahko naučijo iz vaše persone';

  @override
  String get personaSourcesStatePublicOnly => 'Uporablja samo javne spomine in objave na X';

  @override
  String get personaSourcesStateAllowed => 'Lahko uporablja zasebne spomine in pogovore';

  @override
  String get personaSourcesStateUnanswered => 'Še ni izbrano. Lahko uporablja nedavne pogovore';

  @override
  String get freshNoOmiGetOne => 'Še nimate Omija? Naročite ga';

  @override
  String get freshKickerPrivacy => 'Zasebnost';

  @override
  String get freshDataEncrypted => 'Šifrirano';

  @override
  String get freshDataEncryptedDetail => 'Med prenosom in v shrambi';

  @override
  String get freshDataOpenSource => 'Odprta koda';

  @override
  String get freshDataOpenSourceDetail => 'Vsak lahko preveri, kaj počne';

  @override
  String get freshDataDelete => 'Izbris kadar koli';

  @override
  String get freshDataDeleteDetail => 'Posamezen pogovor ali vsi podatki';

  @override
  String get freshKickerImportant => 'Pomembno';

  @override
  String get freshPermissionsTitle => 'Vklopite obvestila in lokacijo';

  @override
  String get freshPermissionsNoteIphone => 'iPhone vas bo vprašal za vsako posebej.';

  @override
  String get freshPermissionsNotePhone => 'Telefon vas bo vprašal za vsako posebej.';

  @override
  String get freshSampleNotification => 'Pogovor s Samom: 3 naloge';

  @override
  String get freshSamplePlace => 'Kava s Samom';

  @override
  String get freshSamplePlaceDetail => 'Center · 10.30';

  @override
  String get freshNotificationsOffTitle => 'Obvestila so izklopljena';

  @override
  String get freshNotificationsOffBody => 'Opozoril ne boš prejel, ko bodo povzetki ali naloge pripravljeni.';

  @override
  String get freshLocationOffTitle => 'Lokacija je izklopljena';

  @override
  String get freshLocationOffBody => 'Pri pogovorih ne bo prikazano, kje so potekali.';

  @override
  String get freshTurnOnInSettings => 'Vklopi v nastavitvah';

  @override
  String get freshContinueWithout => 'Vseeno nadaljuj';

  @override
  String get freshMoreLanguages => 'Več jezikov';

  @override
  String get freshRedLightReady => 'Rdeča lučka pomeni, da je Omi pripravljen na povezavo.';

  @override
  String get freshKickerTour => 'Predstavitev';

  @override
  String get freshTourBody => 'Kratek praktični vodič. Približno 2 minuti.';

  @override
  String get freshKickerAsk => 'Vprašajte';

  @override
  String get freshAskTitle => 'Omi lahko odgovarja na vaša vprašanja';

  @override
  String get freshOneShortPress => 'En kratek pritisk';

  @override
  String get freshAskOutLoud => 'Na glas vprašajte kar koli';

  @override
  String get freshPressAgain => 'Ko končate, znova pritisnite gumb';

  @override
  String get freshVoiceOffDetail => 'Odgovori ostanejo na zaslonu';

  @override
  String get freshVoiceHeadphonesDetail => 'Zasebno, samo v vaših ušesih';

  @override
  String get freshVoiceAlwaysDetail => 'Zvočnik telefona, ko ni slušalk';

  @override
  String get freshKickerPower => 'Vklop in izklop';

  @override
  String get freshTurnOffTitle => 'Izklopi svoj Omi';

  @override
  String get freshTurnOffDetail => 'Lučka ugasne in Omi se izklopi';

  @override
  String get freshTurnOnTitle => 'Znova vklopi svoj Omi';

  @override
  String get freshTurnOnPress => 'Enkrat pritisnite gumb';

  @override
  String get freshTurnOnDetail => 'Omi zavibrira in znova začne snemati';

  @override
  String get freshLightBlue => 'Modra';

  @override
  String get freshLightRed => 'Rdeča';

  @override
  String get freshLightNone => 'Brez lučke';

  @override
  String get freshLightReady => 'Pripravljen na povezavo';

  @override
  String get freshDoubleTapTitle => 'Izberite, kaj naredi dvojni dotik';

  @override
  String get freshMuteDetail => 'Začasno ustavite snemanje, ko želite zasebnost';

  @override
  String get freshEndDetail => 'Shranite ga in začnite novega';

  @override
  String get freshStarDetail => 'Označite ga kot pomembnega';

  @override
  String get freshAskSummary => 'Pritisnite, govorite, znova pritisnite';

  @override
  String get freshVoiceAnswers => 'Glasovni odgovori';

  @override
  String get freshHoldButton => 'Držite gumb';

  @override
  String get freshReplay => 'Predstavitev lahko kadar koli ponovite v nastavitvah.';

  @override
  String get freshKickerFirstRecording => 'Prvi posnetek';

  @override
  String get freshWorkTitle => 'S čim se ukvarjate?';

  @override
  String get freshWorkFounder => 'Ustanovitelj';

  @override
  String get freshWorkManager => 'Vodja';

  @override
  String get freshWorkEngineer => 'Inženir';

  @override
  String get freshWhyTitle => 'Zakaj Omi?';

  @override
  String get freshChooseAny => 'Izberete lahko več možnosti';

  @override
  String get freshWhyMeetings => 'Sestanki';

  @override
  String get freshWhyStudying => 'Študij';

  @override
  String get freshKickerOneQuestion => 'Eno vprašanje';

  @override
  String get freshKickerAiTools => 'Orodja UI';

  @override
  String get freshAiToolsTitle => 'Naj vaša UI tudi sliši';

  @override
  String freshAiToolsConnect(String app) {
    return 'Poveži $app';
  }

  @override
  String get freshKickerAlmostThere => 'Skoraj končano';

  @override
  String get freshUseOnMac => 'Uporabljajte Omi na Macu';

  @override
  String get freshWhileYouWait => 'Medtem ko čakate';

  @override
  String get freshTrialReminder => 'Opomnili vas bomo, preden se preizkusno obdobje konča.';

  @override
  String get doubleTapAskOmi => 'Vprašaj Omi (enojni tap izklopljen)';

  @override
  String get memoryOnlyYouCanSee => 'Only you can see this';

  @override
  String get summaryEditChanged =>
      'Povzetek se je spremenil, zato vaša sprememba ni shranjena. Dvakrat se dotaknite povzetka, da vidite svoje besedilo.';

  @override
  String taskAppNotDefault(String appName) {
    return 'Vaša izbira je shranjena, vendar $appName še ne prejema vaših opravil.';
  }

  @override
  String get chooseAList => 'Choose a list';

  @override
  String otaUnconfirmed(Object deviceName) {
    return '$deviceName ni potrdil, da je posodobitev končana. Počakajte trenutek in poskusite znova, da preverite različico.';
  }

  @override
  String get omiStillPaused => 'Omi je še vedno začasno ustavljen';

  @override
  String get phoneCallNumberInvalid =>
      'Ta telefonska številka ni videti pravilna. Preverite jo ali dodajte kodo države.';

  @override
  String get planChangedNowMessage => 'Vaš novi paket je zdaj aktiven.';

  @override
  String get planChangedAfterTrialMessage =>
      'Brezplačno preizkusno obdobje se nadaljuje. Vaš novi paket začne veljati, ko se ta konča.';

  @override
  String get planChangeScheduledMonthlyMessage =>
      'Sprememba je načrtovana! Vaš letni paket velja do konca obračunskega obdobja, nato pa samodejno preide na mesečni.';

  @override
  String get transcriptLineChanged => 'Ta vrstica se je med urejanjem spremenila. Da jo popravite, jo znova odprite.';

  @override
  String get aiGenIconFailedSendAgain =>
      'Vaša aplikacija je pripravljena, ikona pa ni bila ustvarjena. Znova pošljite poziv za ponovni poskus samo ikone.';

  @override
  String get summaryTranscriptionFailedTitle => 'Prepisovanje ni uspelo';

  @override
  String get tasksLoadFailed => 'Vaših nalog ni bilo mogoče naložiti.';

  @override
  String get couldNotLoadTask => 'Te naloge ni bilo mogoče naložiti';

  @override
  String get homeLockedProcess => 'Tapnite za obdelavo';

  @override
  String get processingLimitReached => 'Mesečna omejitev dosežena';

  @override
  String processingConfirmTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Obdelati posnetke ($count)?',
      one: 'Obdelati $count posnetek?',
    );
    return '$_temp0';
  }

  @override
  String processingAboutMinutes(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Približno $count min',
      one: 'Približno $count minuta',
    );
    return '$_temp0';
  }

  @override
  String processingAboutHours(num count, String hours) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Približno $hours h',
      one: 'Približno $hours ura',
    );
    return '$_temp0';
  }

  @override
  String get waitingForSound => 'Čakanje na zvok';

  @override
  String get agentHandoffNotDelivered => 'Ni dostavljeno';

  @override
  String get agentHandoffUnconfirmedTitle => 'Ni potrjeno';

  @override
  String agentHandoffUnconfirmed(String name) {
    return '$name je to morda že prejel. Preveri $name, preden znova prosiš.';
  }

  @override
  String agentHandoffAtLimit(String name) {
    return '$name je dosegel omejitev';
  }

  @override
  String agentHandoffNotConnected(String name) {
    return '$name ni povezan';
  }

  @override
  String get agentHandoffDeclined => 'Ni poslano. Omi tega ne more narediti sam.';

  @override
  String get agentHandoffEarlierMessages => 'Pošljejo se tudi nedavna sporočila iz klepeta.';

  @override
  String get agentHandoffIncluded => 'Vključeno v poznejšo zahtevo.';

  @override
  String get agentHandoffAsksOnce => 'Naslednjič Omi pošlje takoj, po potrebi z nedavnimi sporočili.';

  @override
  String agentHandoffTakesButton(String name) {
    return '$name bo namesto Omi odgovarjal tudi na gumb na pendantu. To lahko spremeniš v razdelku Integracije.';
  }

  @override
  String get pendantButtonTitle => 'Gumb na pendantu';

  @override
  String get pendantButtonOmiDetail => 'Odgovarja na gumb na pendantu';

  @override
  String pendantButtonPressOnce(String name) {
    return 'Pritisni enkrat za pogovor z $name';
  }

  @override
  String get pendantButtonNeedsSetup => 'Zahteva nastavitev glasu';

  @override
  String get pendantButtonSendTest => 'Pošlji test';

  @override
  String get pendantButtonTestDelivered => 'Dostavljeno';

  @override
  String pendantButtonTestDeliveredIn(int latencyMs) {
    return 'Dostavljeno v $latencyMs ms';
  }

  @override
  String get pendantButtonTestNotConfigured => 'Glasovni predal še ni nastavljen';

  @override
  String get pendantButtonTestNotListening => 'Agent trenutno ne posluša';

  @override
  String get pendantButtonTestWakeUnavailable => 'Storitev zbujanja ni na voljo — poskusite znova';

  @override
  String get pendantButtonTestTimeout => 'Potekel čas čakanja na webhook';

  @override
  String get pendantButtonTestUrlRejected => 'Zavrnjen URL webhooka';

  @override
  String pendantButtonTestStatus(String code) {
    return 'Webhook je vrnil $code';
  }

  @override
  String get pendantButtonTestRateLimited => 'Preveč testov. Počakajte minuto in poskusite znova.';

  @override
  String get pendantButtonTestFailed => 'Pošiljanje testa ni uspelo. Poskusite znova.';

  @override
  String get updatePaymentMethod => 'Posodobi način plačila';

  @override
  String storageDeleteAllUnconfirmedNote(String duration) {
    return 'Zvok brez potrjene varnostne kopije ($duration) je lahko trajno izgubljen.';
  }

  @override
  String get exportIncomplete => 'Omi ni uspelo vključiti vseh vaših podatkov. Nobena datoteka ni bila deljena.';

  @override
  String get exportSaveFailed =>
      'Izvoza ni bilo mogoče shraniti na tej napravi. Preverite razpoložljivi prostor za shranjevanje in poskusite ponovno.';

  @override
  String get syncInvalidFile => 'Omi ni uspelo naložiti datoteke v tem formatu. Za pomoč kontaktirajte podporo.';

  @override
  String get transcriptReadUnavailable => 'Trenutno ne moremo naložiti tega prepisa.';

  @override
  String get connectDotStepPaste => 'Prilepite kopirano sporočilo v svoj Dot';

  @override
  String get connectDotSetUp => 'Nastavi v aplikaciji Dot';

  @override
  String homeOfflineUpdated(String time) {
    return 'Brez povezave · Posodobljeno $time';
  }

  @override
  String homeCouldNotRefreshUpdated(String time) {
    return 'Ni mogoče osvežiti · Posodobljeno $time';
  }

  @override
  String homeLastUpdated(String time) {
    return 'Zadnja posodobitev $time';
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
  String get batteryAfterFirstCharge => 'Baterija se prikaže po prvem polnjenju (~20–30 min)';

  @override
  String get batteryChargingFirstReading => 'Baterija se polni · odčitek čez ~20–30 min';

  @override
  String get batteryFirstChargeFullLabel => 'Popolno polnjenje';

  @override
  String get batteryFirstChargeFullValue => 'Približno 45–60 minut';

  @override
  String get batteryFirstChargeReliableLabel => 'Zanesljiv odčitek';

  @override
  String get batteryFirstChargeReliableValue => 'Približno 20–30 minut na polnilniku';

  @override
  String get batteryFirstChargeSheetBody =>
      'Delež baterije vašega Omi-ja postane zanesljiv po prvem polnjenju. Do takrat ga skrivamo, da ne vidite netočne številke.';

  @override
  String get batteryFirstChargeSheetTitle => 'Odčitek baterije';

  @override
  String get batteryFirstChargeUnplugTip =>
      'Med polnjenjem odčitek lahko ostane skrit, dokler Omi na kratko ne odstranite s polnilnika.';

  @override
  String get pairingEmptyBlue => 'Modra luč? Odklopite Omi od drugega telefona.';

  @override
  String get pairingEmptyRed => 'Stalna ali utripajoča rdeča luč? Držite Omi blizu iPhona.';

  @override
  String get pairingEmptyWake => 'Ni luči? Enkrat pritisnite gumb na Omi. Še vedno ugasnjeno? Napolnite obesek.';

  @override
  String get useLocationInChat => 'Uporabi lokacijo v klepetu';

  @override
  String get useLocationInChatDesc =>
      'Delite svojo lokacijo s klepetom Omi in spletnim iskanjem za lokalne odgovore, kot so vreme in bližnji kraji.';

  @override
  String get pairingTurnBluetoothOn => 'Vklopite Bluetooth';

  @override
  String get pairingAndroidBluetoothOff => 'Bluetooth je izklopljen. Vklopite ga, da najdete svoj Omi.';

  @override
  String get pairingBluetoothWaiting => 'Omi bo začel iskati, takoj ko bo Bluetooth pripravljen.';

  @override
  String get pairingBluetoothUnavailable => 'Preverite nastavitve Bluetooth v telefonu in poskusite znova.';

  @override
  String get pairingNearbyDevices => 'Dovolite naprave v bližini';

  @override
  String get pairingNearbyReason => 'Omi potrebuje to dovoljenje, da poišče vašo nosljivo napravo in se z njo poveže.';

  @override
  String get pairingLocationReason => 'Ta različica Androida potrebuje dostop do lokacije, da najde vaš Omi.';

  @override
  String get pairingNearbySettings =>
      'V Nastavitvah tapnite Dovoljenja in dovolite aplikaciji Omi dostop do naprav v bližini.';

  @override
  String get pairingLocationSettings =>
      'V Nastavitvah tapnite Dovoljenja in dovolite aplikaciji Omi dostop do lokacije med uporabo aplikacije.';

  @override
  String get pairingBluetoothOffTitle => 'Vklopite Bluetooth';

  @override
  String get pairingBluetoothWaitingTitle => 'Čakanje na Bluetooth';

  @override
  String get pairingBluetoothUnavailableTitle => 'Bluetooth ni na voljo';

  @override
  String get setupGetOmiDevice => 'Kupi Omi';

  @override
  String get pairingErrorTryAgain => 'Nismo se mogli povezati. Poskusimo še enkrat.';
}
