// ignore: unused_import
import 'package:intl/intl.dart' as intl;
import 'app_localizations.dart';

// ignore_for_file: type=lint

/// The translations for Croatian (`hr`).
class AppLocalizationsHr extends AppLocalizations {
  AppLocalizationsHr([String locale = 'hr']) : super(locale);

  @override
  String get chunkTimelineSharing => 'Dijelite izvješća o pouzdanosti snimanja';

  @override
  String get chunkTimelineSharingDescription =>
      'Pošaljite vrijeme snimanja, status prijenosa i stanje uređaja podršci za Omi radi provjere nestalih snimki. Izvješća ne sadrže zvuk ni prijepise.';

  @override
  String get sessionExpiredSignInAgain => 'Sesija je istekla — prijavite se ponovno.';

  @override
  String get appTitle => 'Omi';

  @override
  String get conversationTab => 'Razgovor';

  @override
  String get transcriptTab => 'Transkripcija';

  @override
  String get actionItemsTab => 'Zadaci';

  @override
  String get deleteConversationTitle => 'Obrisati razgovor?';

  @override
  String get conversationDeleteCloudWarning =>
      'Kopije u oblaku brišu se s vašeg računa i svih sinkroniziranih uređaja. Brisanje je trajno nakon isteka vremena za poništavanje.';

  @override
  String get deleteConversationMessage =>
      'Brišu se i povezani zadaci, audiosnimke i uspomene. Uspomene koje ste napisali ili uredili ostaju.';

  @override
  String get confirm => 'Potvrdi';

  @override
  String get cancel => 'Otkaži';

  @override
  String get ok => 'U redu';

  @override
  String get delete => 'Obriši';

  @override
  String get add => 'Dodaj';

  @override
  String get update => 'Ažuriraj';

  @override
  String get save => 'Spremi';

  @override
  String get edit => 'Uredi';

  @override
  String get close => 'Zatvori';

  @override
  String get clear => 'Obriši';

  @override
  String get copyTranscript => 'Kopiraj transkripciju';

  @override
  String get copySummary => 'Kopiraj sažetak';

  @override
  String get copyConversationId => 'Kopiraj ID razgovora';

  @override
  String get conversationIdCopied => 'ID razgovora kopiran u međuspremnik';

  @override
  String get testPrompt => 'Testiraj upit';

  @override
  String get reprocessConversation => 'Ponovno obradi razgovor';

  @override
  String get deleteConversation => 'Obriši razgovor';

  @override
  String get contentCopied => 'Sadržaj kopiran u međuspremnik';

  @override
  String get failedToUpdateStarred => 'Nije moguće ažurirati status zvjezdice.';

  @override
  String get conversationUrlNotShared => 'URL razgovora nije moguće podijeliti.';

  @override
  String get errorProcessingConversation => 'Greška pri obradi razgovora. Pokušaj kasnije.';

  @override
  String get noInternetConnection => 'Nema internetske veze';

  @override
  String get unableToDeleteConversation => 'Nije moguće obrisati razgovor';

  @override
  String get somethingWentWrong => 'Nešto je pošlo po zlu! Pokušaj kasnije.';

  @override
  String get copyErrorMessage => 'Kopiraj poruku greške';

  @override
  String get errorCopied => 'Poruka greške kopirana u međuspremnik';

  @override
  String get remaining => 'Preostalo';

  @override
  String get loading => 'Učitavanje…';

  @override
  String get loadingDuration => 'Učitavanje trajanja…';

  @override
  String secondsCount(int count) {
    return '$count sekundi';
  }

  @override
  String get people => 'Osobe';

  @override
  String get addNewPerson => 'Dodaj novu osobu';

  @override
  String get editPerson => 'Uredi osobu';

  @override
  String get createPersonHint => 'Kreiraj novu osobu i nauči Omi da prepoznaje i njihov govor!';

  @override
  String get speechProfile => 'Glasovni profil';

  @override
  String sampleNumber(int number) {
    return 'Uzorak $number';
  }

  @override
  String get settings => 'Postavke';

  @override
  String get language => 'Jezik';

  @override
  String get selectLanguage => 'Odaberi jezik';

  @override
  String get deleting => 'Brisanje…';

  @override
  String get pleaseCompleteAuthentication =>
      'Završi autentifikaciju u svom pregledniku. Kada završiš, vrati se u aplikaciju.';

  @override
  String get failedToStartAuthentication => 'Nije moguće započeti autentifikaciju';

  @override
  String get importStarted => 'Uvoz je započeo! Bit ćeš obaviješten/a kada je gotov.';

  @override
  String get failedToStartImport => 'Nije moguće započeti uvoz. Pokušaj ponovno.';

  @override
  String get couldNotAccessFile => 'Nije moguće pristupiti odabranoj datoteci';

  @override
  String get askOmi => 'Pitaj Omi';

  @override
  String get done => 'Gotovo';

  @override
  String get disconnected => 'Odspojena';

  @override
  String get searching => 'Pretraga';

  @override
  String get connectDevice => 'Spoji uređaj';

  @override
  String get monthlyLimitReached => 'Dosegao si mjesečnu granicu.';

  @override
  String get checkUsage => 'Provjeri korištenje';

  @override
  String get syncingRecordings => 'Sinkronizacija snimaka';

  @override
  String get recordingsToSync => 'Snimci za sinkronizaciju';

  @override
  String get allCaughtUp => 'Sve je u redu';

  @override
  String get sync => 'Sinkroniziraj';

  @override
  String get pendantUpToDate => 'Privjesak je ažuran';

  @override
  String get allRecordingsSynced => 'Svi su snimci sinkronizirani';

  @override
  String get syncingInProgress => 'Sinkronizacija je u tijeku';

  @override
  String get readyToSync => 'Spremno za sinkronizaciju';

  @override
  String get tapSyncToStart => 'Dodirnite Sinkroniziraj za početak';

  @override
  String get pendantStopQuestionTitle => 'Zašto više ne nosiš privjesak?';

  @override
  String get pendantStopReasonUncomfortable => 'Neugodno za nošenje';

  @override
  String get pendantStopReasonHabit => 'Zaboravljam ga ili se navika nikad nije razvila';

  @override
  String get pendantStopReasonCharging => 'Punjenje je zamorno';

  @override
  String get pendantStopReasonValue => 'Nije dovoljno koristan';

  @override
  String get pendantStopReasonDevice => 'Problem s uređajem';

  @override
  String get pendantStopReasonOther => 'Ostalo';

  @override
  String get pendantStopOptionalNote => 'Dodaj bilješku (neobavezno)';

  @override
  String get pendantStopSendNote => 'Pošalji bilješku';

  @override
  String get pendantStopQuestionThanks => 'Hvala što dijeliš povratnu informaciju';

  @override
  String get pendantNotConnected => 'Privjesak nije spojen. Spoji se za sinkronizaciju.';

  @override
  String get everythingSynced => 'Sve je već sinkronizirano.';

  @override
  String get recordingsNotSynced => 'Imaš snimke koje nisu sinkronizirane.';

  @override
  String get syncingBackground => 'Nastavit ćemo sinkronizirati tvoje snimke u pozadini.';

  @override
  String get noConversationsYet => 'Nema razgovora još';

  @override
  String get noStarredConversations => 'Nema zvjezdanih razgovora';

  @override
  String get starConversationHint =>
      'Ako želiš označiti razgovor zvjezdicom, otvori ga i dodirnite ikonu zvjezdice u zaglavlju.';

  @override
  String get searchConversations => 'Pretraži razgovore';

  @override
  String selectedCount(int count) {
    return '$count odabrano';
  }

  @override
  String get merge => 'Spoji';

  @override
  String get mergeConversations => 'Spoji razgovore';

  @override
  String mergeConversationsMessage(int count) {
    return 'Ovo će kombinirati $count razgovora u jedan. Izvorni razgovori bit će izbrisani i ne mogu se vratiti.';
  }

  @override
  String get mergingInBackground => 'Spajanje u pozadini. Ovo može potrajati.';

  @override
  String get failedToStartMerge => 'Nije moguće započeti spajanje';

  @override
  String get askAnything => 'Pitaj bilo što';

  @override
  String get noMessagesYet => 'Nema poruka još!\nZašto ne započneš razgovor?';

  @override
  String get deletingMessages => 'Brisanje tvojih poruka iz Omi memorije…';

  @override
  String get messageCopied => '✨ Poruka kopirana u međuspremnik';

  @override
  String get cannotReportOwnMessage => 'Ne možeš prijaviti svoje poruke.';

  @override
  String get reportMessage => 'Prijavi poruku';

  @override
  String get reportMessageConfirm => 'Prijaviti ovu poruku?';

  @override
  String get messageReported => 'Poruka je uspješno prijavljena.';

  @override
  String get thankYouFeedback => 'Hvala na povratnoj informaciji!';

  @override
  String get clearChat => 'Obriši razgovor';

  @override
  String get clearChatConfirm => 'Sve poruke u ovom razgovoru bit će obrisane. Ovo se ne može poništiti.';

  @override
  String get maxFilesLimit => 'Možeš prenijeti samo 4 datoteke odjednom';

  @override
  String get chatWithOmi => 'Razgovaraj s Omi';

  @override
  String get apps => 'Aplikacije';

  @override
  String get noAppsFound => 'Nema pronađenih aplikacija';

  @override
  String get tryAdjustingSearch => 'Pokušaj prilagoditi pretragu ili filtere';

  @override
  String get createYourOwnApp => 'Kreiraj vlastitu aplikaciju';

  @override
  String get searchApps => 'Pretraži aplikacije';

  @override
  String get myApps => 'Moje kreacije';

  @override
  String get installedApps => 'Instalirane aplikacije';

  @override
  String get unableToFetchApps => 'Nije moguće preuzeti aplikacije :(\n\nProvjeri internetsku vezu i pokušaj ponovno.';

  @override
  String get aboutOmi => 'O Omi';

  @override
  String get privacyPolicy => 'Politika privatnosti';

  @override
  String get visitWebsite => 'Posjetite web stranicu';

  @override
  String get helpOrInquiries => 'Trebate pomoć ili imate pitanja?';

  @override
  String get joinCommunity => 'Pridruži se zajednici!';

  @override
  String get deleteAccountTitle => 'Obriši račun';

  @override
  String get deleteAccountConfirm => 'Jesi li siguran/a da želiš obrisati svoj račun?';

  @override
  String get cannotBeUndone => 'Ovo se ne može poništiti.';

  @override
  String get allDataErased => 'Vaše uspomene i razgovori bit će izbrisani.';

  @override
  String get appsDisconnected => 'Vaše aplikacije i integracije bit će odspojene.';

  @override
  String get exportBeforeDelete =>
      'Možeš izvesti podatke prije brisanja računa, ali nakon što budeš obrisao/a, ne mogu se vratiti.';

  @override
  String get deleteAccountCheckbox =>
      'Razumijem da je brisanje mog računa trajno i svi podaci, uključujući uspomene i razgovore, bit će trajno izbrisani i ne mogu se vratiti.';

  @override
  String get areYouSure => 'Jesi li siguran/a?';

  @override
  String get deleteAccountFinal =>
      'Ova radnja je nepovratna i trajno će obrisati tvoj račun i sve povezane podatke. Jesi li siguran/a da želiš nastaviti?';

  @override
  String get deleteNow => 'Obriši sada';

  @override
  String get goBack => 'Vrati se';

  @override
  String get checkBoxToConfirm =>
      'Potvrdi polje kako bi potvrdio/a da razumiješ da je brisanje tvog računa trajno i nepovratno.';

  @override
  String get profile => 'Profil';

  @override
  String get name => 'Ime';

  @override
  String get email => 'E-pošta';

  @override
  String get customVocabulary => 'Prilagođeni rječnik';

  @override
  String get identifyingOthers => 'Prepoznavanje ostalih';

  @override
  String get paymentMethods => 'Načini plaćanja';

  @override
  String get conversationDisplay => 'Prikaz razgovora';

  @override
  String get dataPrivacy => 'Privatnost podataka';

  @override
  String get userId => 'ID korisnika';

  @override
  String get notSet => 'Nije postavljeno';

  @override
  String get userIdCopied => 'ID korisnika kopiran u međuspremnik';

  @override
  String get systemDefault => 'Zadana vrijednost sustava';

  @override
  String get planAndUsage => 'Plan i korištenje';

  @override
  String get offlineSync => 'Offline sinkronizacija';

  @override
  String get autoSync => 'Automatska sinkronizacija';

  @override
  String get autoSyncDescription => 'Automatski sinkroniziraj izvanmrežne snimke kada se uređaj poveže';

  @override
  String get omiButtonActions => 'Radnje gumba Omi';

  @override
  String get deviceSettings => 'Postavke uređaja';

  @override
  String get integrations => 'Integracije';

  @override
  String get suggestFeature => 'Predloži značajku';

  @override
  String get helpCenter => 'Centar za pomoć';

  @override
  String get developerSettings => 'Razvojne postavke';

  @override
  String get getOmiForMac => 'Preuzmi Omi za Mac';

  @override
  String get referralProgram => 'Program preporuke';

  @override
  String get signOut => 'Odjavi se';

  @override
  String get appAndDeviceCopied => 'Detalji aplikacije i uređaja kopirani';

  @override
  String get wrapped2025 => 'Wrapped 2025';

  @override
  String get yourPrivacyYourControl => 'Tvoja privatnost, tvoja kontrola';

  @override
  String get learnMore => 'Saznaj više…';

  @override
  String get dataProtectionLevel => 'Razina zaštite podataka';

  @override
  String get appAccess => 'Pristup aplikacije';

  @override
  String get appAccessDesc =>
      'Sljedeće aplikacije mogu pristupiti tvojim podacima. Dodirnite aplikaciju za upravljanje dozvolama.';

  @override
  String get noAppsExternalAccess => 'Nijedna instalirana aplikacija nema vanjski pristup tvojim podacima.';

  @override
  String get deviceName => 'Ime uređaja';

  @override
  String get deviceId => 'ID uređaja';

  @override
  String get firmware => 'Firmware';

  @override
  String get sdCardSync => 'Sinkronizacija SD kartice';

  @override
  String get hardwareRevision => 'Verzija hardvera';

  @override
  String get modelNumber => 'Broj modela';

  @override
  String get manufacturer => 'Proizvodač';

  @override
  String get doubleTap => 'Dvostruki dodir';

  @override
  String get ledBrightness => 'Svjetlina LED-a';

  @override
  String get micGain => 'Pojačanje mikrofona';

  @override
  String get disconnect => 'Odspoji';

  @override
  String get forgetDevice => 'Zaboravi uređaj';

  @override
  String get chargingIssues => 'Problemi s punjenjem';

  @override
  String get disconnectDevice => 'Odspoji uređaj';

  @override
  String get unpairDevice => 'Ukloni uređaj';

  @override
  String get unpairAndForget => 'Ukloni i zaboravi uređaj';

  @override
  String get deviceDisconnectedMessage => 'Tvoj Omi je odspojen 😔';

  @override
  String get deviceUnpairedMessage =>
      'Uređaj je uklonjen. Idi na Postavke > Bluetooth i zaboravi uređaj kako bi završio uklanjanje.';

  @override
  String get unpairDialogTitle => 'Ukloni uređaj';

  @override
  String get unpairDialogMessage =>
      'Ovo će ukloniti uređaj kako bi se mogao spajati na drugi telefon. Trebat će ti ići na Postavke > Bluetooth i zaboraviti uređaj kako bi završio proces.';

  @override
  String get deviceLastKnownLocation => 'Zadnja poznata lokacija';

  @override
  String get deviceApproximateLocation => 'Približna zadnja lokacija';

  @override
  String deviceLastSeenWhen(String when) {
    return 'Zadnji put viđeno $when';
  }

  @override
  String get deviceLastSeenJustNow => 'Zadnji put viđeno upravo sada';

  @override
  String deviceLocationSavedWhen(String when) {
    return 'Lokacija spremljena $when, prije odspajanja';
  }

  @override
  String get openInMaps => 'Otvori u kartama';

  @override
  String get deviceSaveLastLocation => 'Spremi zadnju lokaciju';

  @override
  String get deviceSaveLastLocationDesc =>
      'Omogući pristup lokaciji da vidiš gdje će se tvoj uređaj sljedeći put odspojiti.';

  @override
  String get deviceNotConnected => 'Uređaj nije spojen';

  @override
  String get connectDeviceMessage => 'Spoji svoj Omi uređaj za pristup\npostavkama uređaja i prilagodbi';

  @override
  String get deviceInfoSection => 'Informacije o uređaju';

  @override
  String get customizationSection => 'Prilagodba';

  @override
  String get hardwareSection => 'Hardver';

  @override
  String get v2Undetected => 'Offline sinkronizacija nije dostupna';

  @override
  String get v2UndetectedMessage =>
      'Offline sinkronizacija zahtijeva povezani Omi uređaj s pohranom na SD kartici. Tvoj trenutni uređaj to ne podržava.';

  @override
  String get endConversation => 'Završi razgovor';

  @override
  String get pauseResume => 'Pauziraj/Nastavi';

  @override
  String get starConversation => 'Označi razgovor zvjezdicom';

  @override
  String get doubleTapAction => 'Radnja dvostrukog dodira';

  @override
  String get endAndProcess => 'Završi i obradi razgovor';

  @override
  String get pauseResumeRecording => 'Pauziraj/Nastavi snimanje';

  @override
  String get starOngoing => 'Označi trenutni razgovor zvjezdicom';

  @override
  String get off => 'Isključeno';

  @override
  String get max => 'Maks';

  @override
  String get mute => 'Isključi zvuk';

  @override
  String get quiet => 'Tiho';

  @override
  String get normal => 'Normalno';

  @override
  String get high => 'Visoko';

  @override
  String get micGainDescMuted => 'Mikrofon je isključen';

  @override
  String get micGainDescLow => 'Vrlo tiho - za glasne okoline';

  @override
  String get micGainDescModerate => 'Tiho - za umjerenu buku';

  @override
  String get micGainDescNeutral => 'Neutralno - balansirano snimanje';

  @override
  String get micGainDescSlightlyBoosted => 'Blago pojačano - normalna upotreba';

  @override
  String get micGainDescBoosted => 'Pojačano - za tihe okoline';

  @override
  String get micGainDescHigh => 'Visoko - za udaljene ili tihe glasove';

  @override
  String get micGainDescVeryHigh => 'Vrlo visoko - za vrlo tihe izvore';

  @override
  String get micGainDescMax => 'Maksimalno - koristi s oprezom';

  @override
  String get developerSettingsTitle => 'Razvojne postavke';

  @override
  String get saving => 'Spremanje…';

  @override
  String get beta => 'BETA';

  @override
  String get transcription => 'Transkripcija';

  @override
  String get conversationTimeout => 'Vremensko ograničenje razgovora';

  @override
  String get conversationTimeoutConfig => 'Koliko dugo Omi čeka u tišini prije nego što završi razgovor';

  @override
  String get importData => 'Uvezi podatke';

  @override
  String get debugDiagnostics => 'Otklanjanje grešaka i dijagnostika';

  @override
  String get endpointUrl => 'URL krajnje točke';

  @override
  String get noApiKeys => 'Nema API ključeva još';

  @override
  String get createKeyToStart => 'Kreiraj ključ za početak';

  @override
  String get createKey => 'Kreiraj ključ';

  @override
  String get docs => 'Dokumentacija';

  @override
  String get yourOmiInsights => 'Tvoji Omi uvidi';

  @override
  String get today => 'Danas';

  @override
  String get thisMonth => 'Ovaj mjesec';

  @override
  String get thisYear => 'Ova godina';

  @override
  String get allTime => 'Sve vrijeme';

  @override
  String get noActivityYet => 'Nema aktivnosti još';

  @override
  String get startConversationToSeeInsights => 'Započni razgovor s Omi\nda vidiš svoje uvide o korištenju ovdje.';

  @override
  String get listening => 'Slušanje';

  @override
  String get listeningSubtitle => 'Ukupno vrijeme koje je Omi aktivno slušao.';

  @override
  String get understanding => 'Razumijevanje';

  @override
  String get providing => 'Pružanje';

  @override
  String get providingSubtitle => 'Zadaci i bilješke, automatski zabilježeni.';

  @override
  String get remembering => 'Pamćenje';

  @override
  String get unlimitedPlan => 'Omi Pro';

  @override
  String get managePlan => 'Upravljaj planom';

  @override
  String cancelAtPeriodEnd(String date) {
    return 'Tvoj plan će biti otkazan $date.';
  }

  @override
  String get basicPlan => 'Besplatni plan';

  @override
  String usageLimitMessage(String used, int limit) {
    return '$used od $limit min iskorišteno';
  }

  @override
  String get upgrade => 'Nadogradi';

  @override
  String get upgradeToUnlimited => 'Nadogradi na Omi Pro';

  @override
  String basicPlanDesc(int limit) {
    return 'Tvoj plan uključuje $limit besplatnih minuta po mjesecu. Nadogradi se na neograničeno.';
  }

  @override
  String get shareStatsMessage =>
      'Dijeljenje mojih Omi statistike! (omi.me - tvoj AI asistent koji je uvijek dostupan)';

  @override
  String get sharePeriodToday => 'Danas, Omi je:';

  @override
  String get sharePeriodMonth => 'Ovaj mjesec, Omi je:';

  @override
  String get sharePeriodYear => 'Ove godine, Omi je:';

  @override
  String get sharePeriodAllTime => 'Do sada, Omi je:';

  @override
  String shareStatsListened(String minutes) {
    return '🎧 Slušao $minutes minuta';
  }

  @override
  String shareStatsWords(String words) {
    return '🧠 Razumio $words riječi';
  }

  @override
  String shareStatsInsights(String count) {
    return '✨ Dao $count uvida';
  }

  @override
  String shareStatsMemories(String count) {
    return '📚 Zapamtio $count uspomena';
  }

  @override
  String get debugLogs => 'Zapisnici otklanjanja grešaka';

  @override
  String get debugLogsAutoDelete => 'Automatski se briše nakon 3 dana.';

  @override
  String get noLogFilesFound => 'Nema pronađenih datoteka zapisnika.';

  @override
  String get omiDebugLog => 'Omi zapisnik otklanjanja grešaka';

  @override
  String get logShared => 'Zapisnik je dijeljen';

  @override
  String get selectLogFile => 'Odaberi datoteku zapisnika';

  @override
  String get shareLogs => 'Dijeli zapisnike';

  @override
  String get debugLogCleared => 'Zapisnik otklanjanja grešaka je obrisan';

  @override
  String get exportStarted => 'Izvoz je započeo. Ovo može potrajati nekoliko sekundi…';

  @override
  String get exportAllData => 'Izvezi sve podatke';

  @override
  String get exportDataDesc => 'Izvezi razgovore u JSON datoteku';

  @override
  String get exportedConversations => 'Izvezeni razgovori iz Omi';

  @override
  String get exportShared => 'Izvoz je dijeljen';

  @override
  String get deleteKnowledgeGraphTitle => 'Obrisati graf znanja?';

  @override
  String get knowledgeGraphDeleted => 'Graf znanja je obrisan';

  @override
  String deleteGraphFailed(String error) {
    return 'Nije moguće obrisati graf: $error';
  }

  @override
  String get deleteKnowledgeGraph => 'Obriši graf znanja';

  @override
  String get mcp => 'MCP';

  @override
  String get mcpServer => 'MCPServer';

  @override
  String get mcpServerDesc => 'Spoji AI asistente tvojim podacima';

  @override
  String get serverUrl => 'URL servera';

  @override
  String get urlCopied => 'URL kopiran';

  @override
  String get apiKeyAuth => 'API ključ autentifikacije';

  @override
  String get header => 'Zaglavlje';

  @override
  String get authorizationBearer => 'Authorization: Bearer <key>';

  @override
  String get oauth => 'OAuth';

  @override
  String get clientId => 'ID klijenta';

  @override
  String get clientSecret => 'Tajni ključ klijenta';

  @override
  String get useMcpApiKey => 'Koristi svoj MCP API ključ';

  @override
  String get webhooks => 'Webhooks';

  @override
  String get conversationEvents => 'Događaji razgovora';

  @override
  String get newConversationCreated => 'Novi razgovor kreiran';

  @override
  String get realtimeTranscript => 'Transkripcija u stvarnom vremenu';

  @override
  String get transcriptReceived => 'Transkripcija primljena';

  @override
  String get audioBytes => 'Audio bajtovi';

  @override
  String get audioDataReceived => 'Audio podaci primljeni';

  @override
  String get intervalSeconds => 'Interval (sekunde)';

  @override
  String get daySummary => 'Sažetak dana';

  @override
  String get summaryGenerated => 'Sažetak generiran';

  @override
  String get claudeDesktop => 'Claude Desktop';

  @override
  String get copyConfig => 'Kopiraj konfiguraciju';

  @override
  String get configCopied => 'Konfiguracija kopirana u međuspremnik';

  @override
  String get listeningMins => 'Slušanje (min)';

  @override
  String get understandingWords => 'Razumijevanje (riječi)';

  @override
  String get insights => 'Uvidi';

  @override
  String get memories => 'Uspomene';

  @override
  String minsUsedThisMonth(String used, int limit) {
    return '$used od $limit min korišteno ovaj mjesec';
  }

  @override
  String get visibility => 'Vidljivost';

  @override
  String get visibilitySubtitle => 'Kontroliraj koji razgovori se pojavljuju u tvojoj listi';

  @override
  String get showShortConversations => 'Prikaži kratke razgovore';

  @override
  String get showShortConversationsDesc => 'Prikaži razgovore kraće od praga';

  @override
  String get showDiscardedConversations => 'Prikaži filtrirane razgovore';

  @override
  String get showDiscardedConversationsDesc =>
      'Uključi filtrirane razgovore i razgovore s pozadinskom bukom na početni zaslon';

  @override
  String get shortConversationThreshold => 'Prag kratkog razgovora';

  @override
  String get shortConversationThresholdSubtitle =>
      'Razgovori kraći od toga će biti skriveni osim ako nisu omogućeni gore';

  @override
  String get durationThreshold => 'Prag trajanja';

  @override
  String get durationThresholdDesc => 'Skrij razgovore kraće od toga';

  @override
  String minLabel(int count) {
    return '$count min';
  }

  @override
  String get customVocabularyTitle => 'Prilagođeni rječnik';

  @override
  String get addWords => 'Dodaj riječi';

  @override
  String get addWordsDesc => 'Imena, izrazi ili neobične riječi';

  @override
  String get vocabularyHint => 'Omi, Callie, OpenAI';

  @override
  String get connect => 'Spoji';

  @override
  String get comingSoon => 'Dolazak uskoro';

  @override
  String get integrationsFooter => 'Spoji tvoje aplikacije kako bi vidio podatke i metrike u razgovoru.';

  @override
  String get completeAuthInBrowser => 'Završi autentifikaciju u svom pregledniku. Kada završiš, vrati se u aplikaciju.';

  @override
  String failedToStartAuth(String appName) {
    return 'Nije moguće započeti autentifikaciju za $appName';
  }

  @override
  String disconnectAppTitle(String appName) {
    return 'Odspoji $appName?';
  }

  @override
  String disconnectAppMessage(String appName) {
    return '$appName možete ponovno povezati bilo kada.';
  }

  @override
  String disconnectedFrom(String appName) {
    return 'Odspojen/a od $appName';
  }

  @override
  String get failedToDisconnect => 'Nije moguće odspojiti se';

  @override
  String connectTo(String appName) {
    return 'Spoji se na $appName';
  }

  @override
  String authAccessMessage(String appName) {
    return 'Trebat će ti autorizirati Omi da pristupi tvojim $appName podacima. Ovo će otvoriti tvoj preglednik za autentifikaciju.';
  }

  @override
  String get continueAction => 'Nastavi';

  @override
  String get languageTitle => 'Jezik';

  @override
  String get primaryLanguage => 'Primarni jezik';

  @override
  String get automaticTranslation => 'Automatski prijevod';

  @override
  String get detectLanguages => 'Detektiraj 10+ jezika';

  @override
  String get authorizeSavingRecordings => 'Autoriziraj spremanje snimaka';

  @override
  String get thanksForAuthorizing => 'Hvala što si autorizirao/a!';

  @override
  String get needYourPermission => 'Trebamo tvoju dozvolu';

  @override
  String get alreadyGavePermission =>
      'Već si nam dao/dala dozvolu da spremi tvoje snimke. Evo podsjetnika zašto trebamo:';

  @override
  String get wouldLikePermission => 'Željeli bi tvoju dozvolu da spremi tvoje snimke glasa. Evo zašto:';

  @override
  String get improveSpeechProfile => 'Poboljšaj svoj profil govora';

  @override
  String get improveSpeechProfileDesc =>
      'Koristimo snimke da dodatno treniramo i poboljšamo tvoj osobni profil govora.';

  @override
  String get trainFamilyProfiles => 'Treniraj profile za prijatelje i obitelj';

  @override
  String get trainFamilyProfilesDesc =>
      'Tvoji snimci nam pomažu da prepoznamo i kreiramo profile za tvoje prijatelje i obitelj.';

  @override
  String get enhanceTranscriptAccuracy => 'Poboljšaj točnost transkripcije';

  @override
  String get legalNotice =>
      'Pravna napomena: Zakonitost snimanja i spremanja podataka o glasu može varirati ovisno o tvojoj lokaciji i kako koristiš ovu funkciju. Tvoja je odgovornost osigurati sukladnost s lokalnim zakonima i propisima.';

  @override
  String get alreadyAuthorized => 'Već autoriziran/a';

  @override
  String get authorize => 'Autoriziraj';

  @override
  String get revokeAuthorization => 'Opozovi autorizaciju';

  @override
  String get authorizationSuccessful => 'Autorizacija je uspješna!';

  @override
  String get failedToAuthorize => 'Autorizacija nije uspjela. Pokušajte ponovno.';

  @override
  String get authorizationRevoked => 'Autorizacija opozvana.';

  @override
  String get recordingsDeleted => 'Snimke obrisane.';

  @override
  String get failedToRevoke => 'Opozivanje autorizacije nije uspjelo. Pokušajte ponovno.';

  @override
  String get permissionRevokedTitle => 'Dozvola Opozvana';

  @override
  String get permissionRevokedMessage => 'Želite li da obriš sve vaše postojeće snimke?';

  @override
  String get yes => 'Da';

  @override
  String get editName => 'Uredi Ime';

  @override
  String get howShouldOmiCallYou => 'Kako vas Omi trebao/trebala zvati?';

  @override
  String get enterYourName => 'Unesite svoje ime';

  @override
  String get nameCannotBeEmpty => 'Ime ne može biti prazno';

  @override
  String get nameUpdatedSuccessfully => 'Ime uspješno ažurirano!';

  @override
  String calendarReadSelectionHelp(String calendar) {
    return 'Čitaj odabrane kalendare. Novi događaji koriste $calendar.';
  }

  @override
  String get calendarSettings => 'Postavke kalendara';

  @override
  String get calendarProviders => 'Pružatelji Kalendara';

  @override
  String get macOsCalendar => 'macOS Kalendar';

  @override
  String get connectMacOsCalendar => 'Povežite svoj lokalni macOS kalendar';

  @override
  String get googleCalendar => 'Google Calendar';

  @override
  String get syncGoogleAccount => 'Sinkronizirajte se sa vašim Google računom';

  @override
  String get showMeetingsMenuBar => 'Prikaži nadolazeće sastanke u traci izbornika';

  @override
  String get showMeetingsMenuBarDesc =>
      'Prikazuje vaš sljedeći sastanak i vrijeme do njegovog početka u macOS traci izbornika';

  @override
  String get showEventsNoParticipants => 'Prikaži događaje bez sudionika';

  @override
  String get showEventsNoParticipantsDesc =>
      'Kada je omogućeno, Coming Up prikazuje događaje bez sudionika ili video veze.';

  @override
  String get yourMeetings => 'Vaši Sastanci';

  @override
  String get refresh => 'Osvježi';

  @override
  String get noUpcomingMeetings => 'Nema nadolazećih sastanaka';

  @override
  String get checkingNextDays => 'Provjera sljedećih 30 dana';

  @override
  String get tomorrow => 'Sutra';

  @override
  String get googleCalendarComingSoon => 'Integracija Google Calendara dolazi uskoro!';

  @override
  String connectedAsUser(String userId) {
    return 'Prijavljen kao korisnik: $userId';
  }

  @override
  String get defaultWorkspace => 'Zadana Radna Površina';

  @override
  String get tasksCreatedInWorkspace => 'Zadaci će biti stvoreni u ovoj radnoj površini';

  @override
  String get defaultProjectOptional => 'Zadani Projekt (Neobavezno)';

  @override
  String get leaveUnselectedTasks => 'Ostavite neodabrano da stvorite zadatke bez projekta';

  @override
  String get noProjectsInWorkspace => 'Nema pronađenih projekata u ovoj radnoj površini';

  @override
  String get conversationTimeoutDesc => 'Odaberite koliko dugo čekati u tišini prije automatskog završetka razgovora:';

  @override
  String get timeout2Minutes => '2 minute';

  @override
  String get timeout2MinutesDesc => 'Završi razgovor nakon 2 minute tišine';

  @override
  String get timeout5Minutes => '5 minuta';

  @override
  String get timeout5MinutesDesc => 'Završi razgovor nakon 5 minuta tišine';

  @override
  String get timeout10Minutes => '10 minuta';

  @override
  String get timeout10MinutesDesc => 'Završi razgovor nakon 10 minuta tišine';

  @override
  String get timeout30Minutes => '30 minuta';

  @override
  String get timeout30MinutesDesc => 'Završi razgovor nakon 30 minuta tišine';

  @override
  String get timeout4Hours => '4 sata';

  @override
  String get timeout4HoursDesc => 'Završi razgovor nakon 4 sata tišine';

  @override
  String get conversationEndAfterHours => 'Razgovori će se sada završiti nakon 4 sata tišine';

  @override
  String conversationEndAfterMinutes(int minutes) {
    return 'Razgovori će se sada završiti nakon $minutes minute(a) tišine';
  }

  @override
  String get tellUsPrimaryLanguage => 'Recite nam gdje je vaš primarni jezik';

  @override
  String get languageForTranscription => 'Omi koristi ovaj jezik za transkripciju, sažetke i uspomene.';

  @override
  String get singleLanguageModeInfo => 'Jednojezični način je omogućen. Prijevod je onemogućen za veću točnost.';

  @override
  String get searchLanguageHint => 'Pretraži jezik po imenu ili kodu';

  @override
  String get noLanguagesFound => 'Nema pronađenih jezika';

  @override
  String get skip => 'Preskoči';

  @override
  String languageSetTo(String language) {
    return 'Jezik postavljen na $language';
  }

  @override
  String get failedToSetLanguage => 'Postavljanje jezika nije uspjelo';

  @override
  String appSettings(String appName) {
    return 'Postavke $appName';
  }

  @override
  String disconnectFromApp(String appName) {
    return 'Prekini vezu sa $appName?';
  }

  @override
  String disconnectFromAppDesc(String appName) {
    return 'Ovo će ukloniti vašu $appName autentifikaciju. Trebat ćete se ponovno povezati da je koristite.';
  }

  @override
  String connectedToApp(String appName) {
    return 'Povezano sa $appName';
  }

  @override
  String get account => 'Račun';

  @override
  String actionItemsSyncedTo(String appName) {
    return 'Vaši zadaci bit će sinkronizirani s vašim $appName računom';
  }

  @override
  String get defaultSpace => 'Zadana Površina';

  @override
  String get selectSpaceInWorkspace => 'Odaberite površinu u vašoj radnoj površini';

  @override
  String get noSpacesInWorkspace => 'Nema pronađenih površina u ovoj radnoj površini';

  @override
  String get defaultList => 'Zadana Lista';

  @override
  String get tasksAddedToList => 'Zadaci će biti dodani na ovu listu';

  @override
  String get noListsInSpace => 'Nema pronađenih lista u ovoj površini';

  @override
  String failedToLoadRepos(String error) {
    return 'Učitavanje spremišta nije uspjelo: $error';
  }

  @override
  String get defaultRepoSaved => 'Zadano spremište je spremljeno';

  @override
  String get failedToSaveDefaultRepo => 'Spremanje zadanog spremišta nije uspjelo';

  @override
  String get defaultRepository => 'Zadano Spremište';

  @override
  String get selectDefaultRepoDesc =>
      'Odaberite zadano spremište za stvaranje problema. Ipak možete navesti različito spremište pri stvaranju problema.';

  @override
  String get noReposFound => 'Nema pronađenih spremišta';

  @override
  String get private => 'Privatno';

  @override
  String updatedDate(String date) {
    return 'Ažurirano $date';
  }

  @override
  String get yesterday => ' Yesterday';

  @override
  String daysAgo(int count) {
    return 'Prije $count dana';
  }

  @override
  String get oneWeekAgo => 'Prije 1 tjedna';

  @override
  String weeksAgo(int count) {
    return 'Prije $count tjedana';
  }

  @override
  String get oneMonthAgo => 'Prije 1 mjeseca';

  @override
  String monthsAgo(int count) {
    return 'Prije $count mjeseci';
  }

  @override
  String get issuesCreatedInRepo => 'Problemi će biti stvoreni u vašem zadanom spremištu';

  @override
  String get taskIntegrations => 'Integracije Zadataka';

  @override
  String get configureSettings => 'Konfiguriranje Postavki';

  @override
  String get completeAuthBrowser =>
      'Molimo dovršite autentifikaciju u svojem pregledniku. Kada završite, vratite se u aplikaciju.';

  @override
  String failedToStartAppAuth(String appName) {
    return 'Pokretanje $appName autentifikacije nije uspjelo';
  }

  @override
  String connectToAppTitle(String appName) {
    return 'Povežite se na $appName';
  }

  @override
  String authorizeOmiForTasks(String appName) {
    return 'Trebat ćete autorizirati Omi da stvara zadatke u vašem $appName računu. Ovo će otvoriti vaš preglednik za autentifikaciju.';
  }

  @override
  String get continueButton => 'Nastavi';

  @override
  String appIntegration(String appName) {
    return '$appName Integracija';
  }

  @override
  String integrationComingSoon(String appName) {
    return '$appName još nije podržan.';
  }

  @override
  String get gotIt => 'Razumijem';

  @override
  String get tasksExportedOneApp => 'Zadaci se mogu izvoziti na jednu aplikaciju istovremeno.';

  @override
  String get completeYourUpgrade => 'Dovršite Svoje Nadogradnje';

  @override
  String get importConfiguration => 'Uvezi Konfiguraciju';

  @override
  String get exportConfiguration => 'Izvezi konfiguraciju';

  @override
  String get bringYourOwn => 'Donesi svoje';

  @override
  String get payYourSttProvider => 'Besplatno u Omi-ju. Pružatelju transkripcije plaćaš izravno.';

  @override
  String get omiUnlimited => 'Omi Unlimited';

  @override
  String get hostRequired => 'Domaćin je obavezan';

  @override
  String get validPortRequired => 'Validan port je obavezan';

  @override
  String get validWebsocketUrlRequired => 'Validan WebSocket URL je obavezan (wss://)';

  @override
  String get apiUrlRequired => 'API URL je obavezan';

  @override
  String get apiKeyRequired => 'API ključ je obavezan';

  @override
  String get invalidJsonConfig => 'Neispravna JSON konfiguracija';

  @override
  String errorSaving(String error) {
    return 'Greška pri spremanju: $error';
  }

  @override
  String get configCopiedToClipboard => 'Konfiguracija kopirana u međuspremnik';

  @override
  String get pasteJsonConfig => 'Zalijepite vašu JSON konfiguraciju ispod:';

  @override
  String get addApiKeyAfterImport => 'Trebat ćete dodati svoj vlastiti API ključ nakon uvoza';

  @override
  String get paste => 'Zalijepi';

  @override
  String get import => 'Uvezi';

  @override
  String get invalidProviderInConfig => 'Nevalidan pružatelj u konfiguraciji';

  @override
  String importedConfig(String providerName) {
    return 'Uvezena $providerName konfiguracija';
  }

  @override
  String invalidJson(String error) {
    return 'Neispravni JSON: $error';
  }

  @override
  String get provider => 'Pružatelj';

  @override
  String get live => 'Uživo';

  @override
  String get onDevice => 'Na Uređaju';

  @override
  String get apiUrl => 'API URL';

  @override
  String get enterSttHttpEndpoint => 'Unesite svoju STT HTTP krajnju točku';

  @override
  String get websocketUrl => 'WebSocket URL';

  @override
  String get enterLiveSttWebsocket => 'Unesite svoju live STT WebSocket krajnju točku';

  @override
  String get apiKey => 'API ključ';

  @override
  String get enterApiKey => 'Unesite svoj API ključ';

  @override
  String get storedLocallyNeverShared =>
      'API ključ sprema se na ovaj telefon i šalje vašem pružatelju usluge prijepisa.';

  @override
  String get host => 'Domaćin';

  @override
  String get port => 'Port';

  @override
  String get advanced => 'Napredne';

  @override
  String get configuration => 'Konfiguracija';

  @override
  String get requestConfiguration => 'Konfiguracija Zahtjeva';

  @override
  String get responseSchema => 'Shema Odgovora';

  @override
  String get modified => 'Izmijenjeno';

  @override
  String get resetRequestConfig => 'Resetiraj konfiguraciju zahtjeva na zadanu';

  @override
  String get logs => 'Zapisnici';

  @override
  String get logsCopied => 'Zapisnici kopirani';

  @override
  String get noLogsYet => 'Još nema zapisnika. Snimite nešto da vidite zahtjeve tvojem pružatelju transkripcije.';

  @override
  String deviceUsesCodec(String device, String reason) {
    return '$device snima u formatu koji ovaj pružatelj ne može čitati ($reason), pa će se umjesto toga koristiti Omi-jeva transkripcija.';
  }

  @override
  String get omiTranscription => 'Omi Transkripcija';

  @override
  String get instantSpeakerLabels => 'Instant oznake govornika';

  @override
  String get languageTranslation => 'Prijevod za 100+ jezika';

  @override
  String get autoLanguageDetection => 'Automatska detekcija jezika';

  @override
  String get saveChanges => 'Spremi Izmjene';

  @override
  String get resetToDefault => 'Resetiraj na zadanu';

  @override
  String get viewTemplate => 'Prikaži Predložak';

  @override
  String get trySomethingLike => 'Pokušajte nešto poput…';

  @override
  String get tryIt => 'Pokušaj';

  @override
  String get creatingPlan => 'Stvaranje plana';

  @override
  String get developingLogic => 'Razvoj logike';

  @override
  String get designingApp => 'Dizajniranje aplikacije';

  @override
  String get generatingIconStep => 'Stvaranje ikone';

  @override
  String get finalTouches => 'Završni dodaci';

  @override
  String get processing => 'Obrada';

  @override
  String get features => 'Mogućnosti';

  @override
  String get creatingYourApp => 'Stvaranje vaše aplikacije…';

  @override
  String get generatingIcon => 'Stvaranje ikone…';

  @override
  String get whatShouldWeMake => 'Što bismo trebali napraviti?';

  @override
  String get appName => 'Naziv Aplikacije';

  @override
  String get description => 'Opis';

  @override
  String get publicLabel => 'Javno';

  @override
  String get privateLabel => 'Privatno';

  @override
  String get free => 'Besplatno';

  @override
  String get perMonth => '/ Mjesec';

  @override
  String get tailoredConversationSummaries => 'Prilagođeni Sažetci Razgovora';

  @override
  String get customChatbotPersonality => 'Prilagođena Ličnost Chatbota';

  @override
  String get makePublic => 'Učini Javnim';

  @override
  String get anyoneCanDiscover => 'Svako može otkriti vašu aplikaciju';

  @override
  String get onlyYouCanUse => 'Samo vi možete koristiti ovu aplikaciju';

  @override
  String get paidApp => 'Plaćena aplikacija';

  @override
  String get usersPayToUse => 'Korisnici plaćaju da koriste vašu aplikaciju';

  @override
  String get freeForEveryone => 'Besplatno za sve';

  @override
  String get perMonthLabel => '/ mjesec';

  @override
  String get creating => 'Stvaranje…';

  @override
  String get createApp => 'Stvori Aplikaciju';

  @override
  String get searchingForDevices => 'Pretraživanje uređaja';

  @override
  String devicesFoundNearby(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'uređaja',
      one: 'uređaj',
    );
    return '$count $_temp0 u blizini';
  }

  @override
  String get pairingSuccessful => 'Povezani ste!';

  @override
  String errorConnectingAppleWatch(String error) {
    return 'Greška pri povezivanju sa Apple Watch: $error';
  }

  @override
  String get dontShowAgain => 'Nemoj pokazati ponovno';

  @override
  String get iUnderstand => 'Razumijem';

  @override
  String get enableBluetooth => 'Omogući Bluetooth';

  @override
  String get bluetoothNeeded =>
      'Omi trebaju Bluetooth da bi se spojio na tvoj prijenosni uređaj. Molimo omogući Bluetooth i pokušaj ponovno.';

  @override
  String get contactSupport => 'Kontaktiraj Podršku?';

  @override
  String get connectLater => 'Poveži se Kasnije';

  @override
  String get grantPermissions => 'Dozvoli Dozvole';

  @override
  String get backgroundActivity => 'Aktivnost u pozadini';

  @override
  String get backgroundActivityDesc =>
      'Omi može nastaviti snimati kad je zaslon isključen ili koristiš drugu aplikaciju.';

  @override
  String get locationAccess => 'Pristup Lokaciji';

  @override
  String get locationAccessDesc => 'Kako bi Omi mogao zabilježiti gdje su se vaši razgovori odvijali.';

  @override
  String get notifications => 'Obavijesti';

  @override
  String get notificationsDesc =>
      'Kako bi vam Omi mogao slati sažetke razgovora, podsjetnike za zadatke i odgovore iz vaših aplikacija.';

  @override
  String get locationServiceDisabled => 'Usluga Lokacije Onemogućena';

  @override
  String get locationServiceDisabledDesc => 'Usluge lokacije isključene su na ovom uređaju. Uključite ih u Postavkama.';

  @override
  String get backgroundLocationDenied => 'Pristup Pozadinkskoj Lokaciji Odbijen';

  @override
  String get backgroundLocationDeniedDesc =>
      'Molimo idi na postavke uređaja i postavi dozvolu lokacije na \"Uvijek Dozvoli\"';

  @override
  String get lovingOmi => 'Sviđa ti se Omi?';

  @override
  String get maybeLater => 'Možda kasnije';

  @override
  String get speechProfileIntro => 'Omi trebalo nauči tvoje ciljeve i tvoj glas. Moći ćeš ga later promijeniti.';

  @override
  String get getStarted => 'Počni';

  @override
  String get allDone => 'Sve gotovo!';

  @override
  String get skipThisQuestion => 'Preskoči ovo pitanje';

  @override
  String get skipForNow => 'Preskoči za sada';

  @override
  String get connectionError => 'Greška Veze';

  @override
  String get connectionErrorDesc =>
      'Povezivanje sa poslužiteljem nije uspjelo. Molimo provjeri svoju internetsku vezu i pokušaj ponovno.';

  @override
  String get invalidRecordingMultipleSpeakers => 'Nevaljana snimka otkrivena';

  @override
  String get multipleSpeakersDesc =>
      'Čini se da ima više govornika u snimci. Molimo uvjeri se da si na tihem mjestu i pokušaj ponovno.';

  @override
  String get discardedOnlyRecording => 'That recording was too short or empty to keep.';

  @override
  String get tooShortDesc => 'Nema dovoljno otkrivenog govora. Molimo govori više i pokušaj ponovno.';

  @override
  String get invalidRecordingDesc => 'Molimo uvjeri se da govorisš najmanje 5 sekundi i ne više od 90.';

  @override
  String get areYouThere => 'Jesi li tu?';

  @override
  String get noSpeechDesc =>
      'Nismo mogli otkriti nikakav govor. Molimo govori najmanje 10 sekundi i ne više od 3 minute.';

  @override
  String get connectionLost => 'Veza Izgubljena';

  @override
  String get connectionLostDesc => 'Veza je prekinuta. Molimo provjeri svoju internetsku vezu i pokušaj ponovno.';

  @override
  String get tryAgain => 'Pokušaj Ponovno';

  @override
  String get connectOmiOmiGlass => 'Poveži Omi / OmiGlass';

  @override
  String get continueWithoutDevice => 'Nastavi Bez Uređaja';

  @override
  String get permissionsRequired => 'Dozvole Obavezne';

  @override
  String get permissionsRequiredDesc =>
      'Ova aplikacija trebanju Bluetooth i Lokacija dozvole da bi ispravno funkcionirala. Molimo omogući ih u postavkama.';

  @override
  String get openSettings => 'Otvori Postavke';

  @override
  String get whatsYourName => 'Koje je tvoje ime?';

  @override
  String get speakTranscribeSummarize => 'Ti razgovaraš. Omi vodi bilješke.';

  @override
  String get signInWithApple => 'Prijavi se sa Apple';

  @override
  String get signInWithGoogle => 'Prijavi se sa Google';

  @override
  String get byContinuingAgree => 'Nastavljanjem, slažeš se sa našim ';

  @override
  String get termsOfUse => 'Uvjetima Korištenja';

  @override
  String get omiYourAiCompanion => 'Omi – Tvoj AI Pratilac';

  @override
  String get captureEveryMoment => 'Omi snima vaše razgovore i za vas piše\nsažetak i zadatke.';

  @override
  String get appleWatchSetup => 'Postava Apple Watch';

  @override
  String get permissionRequestedExclaim => 'Vrati se na svoj Apple Watch';

  @override
  String get microphonePermission => 'Dopusti Omi da te čuje';

  @override
  String get permissionGrantedNow => 'Otvori Omi na svom Apple Watchu, a zatim ovdje dodirni Nastavi.';

  @override
  String get needMicrophonePermission =>
      'Omi treba pristup mikrofonu za snimanje razgovora. Dodirni Nastavi, a zatim odaberi hoćeš li dopustiti pristup na svom iPhoneu. Ako se Omi zatvori na satu, otvori ga ponovno.';

  @override
  String get grantPermissionButton => 'Nastavi';

  @override
  String get needHelp => 'Trebam Pomoć?';

  @override
  String get troubleshootingSteps =>
      'Instaliraj i otvori Omi na satu. Dopusti pristup mikrofonu ako želiš snimati. Ako se aplikacija zatvori, otvori je ponovno. Zatim dodirni Nastavi na iPhoneu.';

  @override
  String get recordingStartedSuccessfully => 'Snimanje je uspješno započeto!';

  @override
  String get permissionNotGrantedYet =>
      'Omi i dalje treba pristup mikrofonu. Provjeri svoje postavke, a zatim ponovno otvori Omi na satu.';

  @override
  String get errorRequestingPermission => 'Nismo mogli zatražiti pristup mikrofonu. Pokušaj ponovno.';

  @override
  String get errorStartingRecording => 'Nismo mogli provjeriti vezu s tvojim Apple Watchom. Pokušaj ponovno.';

  @override
  String get selectPrimaryLanguage => 'Odaberite svoj primarni jezik';

  @override
  String get languageBenefits => 'Omi će zapisati što kažeš i stvoriti sažetke i uspomene na ovom jeziku.';

  @override
  String get whatsYourPrimaryLanguage => 'Koji je tvoj primarni jezik?';

  @override
  String get selectYourLanguage => 'Odaberite svoj jezik';

  @override
  String get actionItemsTitle => 'Zadaci';

  @override
  String get actionItemsDescription => 'Dodirni za uređivanje • Dugi pritisak za odabir • Klizi za akcije';

  @override
  String get tabToDo => 'Za Napraviti';

  @override
  String get tabDone => 'Gotovo';

  @override
  String get tabOld => 'Staro';

  @override
  String get emptyTodoMessage => '🎉 Sve je gotovo!\nNema zadataka na čekanju';

  @override
  String get emptyDoneMessage => 'Nema dovršenih stavki još';

  @override
  String get emptyOldMessage => '✅ Nema starih zadataka';

  @override
  String get noItems => 'Nema stavki';

  @override
  String get actionItemMarkedIncomplete => 'Zadatak označen kao nedovršen';

  @override
  String get actionItemCompleted => 'Zadatak dovršen';

  @override
  String get deleteActionItemTitle => 'Obriši zadatak';

  @override
  String get deleteActionItemMessage => 'Obrisati ovaj zadatak?';

  @override
  String get deleteSelectedItemsTitle => 'Obriši Odabrane Stavke';

  @override
  String deleteSelectedItemsMessage(int count, String s) {
    return 'Obrisati $count odabranih zadataka$s?';
  }

  @override
  String actionItemDeletedResult(String description) {
    return 'Zadatak \"$description\" obrisan';
  }

  @override
  String itemsDeletedResult(int count, String s) {
    return '$count zadataka$s obrisano';
  }

  @override
  String get failedToDeleteItem => 'Brisanje zadatka nije uspjelo';

  @override
  String get failedToDeleteItems => 'Brisanje stavki nije uspjelo';

  @override
  String get failedToDeleteSomeItems => 'Brisanje nekih stavki nije uspjelo';

  @override
  String get welcomeActionItemsTitle => 'Spreman/a za zadatke';

  @override
  String get welcomeActionItemsDescription =>
      'Tvoj AI će automatski izdvojiti zadatke iz tvojih razgovora. Pojavit će se ovdje kada budu stvoreni.';

  @override
  String get autoExtractionFeature => 'Automatski ekstrahirano iz razgovora';

  @override
  String get editSwipeFeature => 'Dodirni za uređivanje, klizi za dovršavanje ili brisanje';

  @override
  String itemsSelected(int count) {
    return '$count odabrano';
  }

  @override
  String get selectAll => 'Odaberite sve';

  @override
  String get deleteSelected => 'Obriši odabrane';

  @override
  String get searchMemories => 'Pretraži uspomene';

  @override
  String get memoryDeleted => 'Uspomena Obrisana';

  @override
  String get memoryHistoryPartial => 'Dio povijesti sjećanja nije dostupan. Prikazuje se dosad primljena povijest.';

  @override
  String get memoryHistory => 'Povijest';

  @override
  String get recordingWithYourPhone => 'Snima se telefonom';

  @override
  String get wrapUp => 'Završi';

  @override
  String get recordingDiscarded => 'Snimka odbačena';

  @override
  String get undo => 'Vrati Unazad';

  @override
  String get noMemoriesYet => 'Nema uspomena još';

  @override
  String get noAutoMemories => 'Nema automatski ekstrahiranih uspomena još';

  @override
  String get noManualMemories => 'Nema ručno stvorenih uspomena još';

  @override
  String get noMemoriesInCategories => 'Nema uspomena u ovim kategorijama';

  @override
  String get noMemoriesFound => 'Nema pronađenih uspomena';

  @override
  String get addFirstMemory => 'Dodaj svoju prvu uspomenu';

  @override
  String get clearMemoryTitle => 'Očisti Omijinu Uspomenu';

  @override
  String get clearMemoryMessage => 'Sve vaše uspomene bit će obrisane. Ovo se ne može poništiti.';

  @override
  String get clearMemoryButton => 'Očisti Uspomenu';

  @override
  String get memoryClearedSuccess => 'Omijina uspomena o tebi je očišćena';

  @override
  String get noMemoriesToDelete => 'Nema uspomena za brisanje';

  @override
  String get createMemoryTooltip => 'Stvori novu uspomenu';

  @override
  String get createActionItemTooltip => 'Stvori novi zadatak';

  @override
  String get memoryManagement => 'Upravljanje Uspomenama';

  @override
  String get filterMemories => 'Filtriraj Uspomene';

  @override
  String totalMemoriesCount(int count) {
    return 'Imaš $count ukupno uspomena';
  }

  @override
  String get publicMemories => 'Javne uspomene';

  @override
  String get privateMemories => 'Privatne uspomene';

  @override
  String get makeAllPrivate => 'Učini Sve Uspomene Privatne';

  @override
  String get makeAllPublic => 'Učini Sve Uspomene Javne';

  @override
  String get deleteAllMemories => 'Obriši Sve Uspomene';

  @override
  String get allMemoriesPrivateResult => 'Sve uspomene su sada privatne';

  @override
  String get allMemoriesPublicResult => 'Sve uspomene su sada javne';

  @override
  String get newMemory => '✨ Nova Uspomena';

  @override
  String get editMemory => '✏️ Uredi Uspomenu';

  @override
  String get pinAsBaseline => 'Prikvači kao osnovu';

  @override
  String get unpinAsBaseline => 'Otkvači s osnove';

  @override
  String get baselineMemory => 'Osnovna memorija';

  @override
  String get memoryContentHint => 'Više volim jutarnje sastanke.';

  @override
  String get failedToSaveMemory => 'Spremanje nije uspjelo. Molimo provjeri svoju vezu.';

  @override
  String get saveMemory => 'Spremi Uspomenu';

  @override
  String get retry => 'Pokušaj ponovno';

  @override
  String get createActionItem => 'Stvori zadatak';

  @override
  String get editActionItem => 'Uredi zadatak';

  @override
  String get actionItemDescriptionHint => 'Što trebamo napraviti?';

  @override
  String get actionItemDescriptionEmpty => 'Opis zadatka ne može biti prazan.';

  @override
  String get actionItemUpdated => 'Zadatak ažuriran';

  @override
  String get failedToUpdateActionItem => 'Ažuriranje zadatka nije uspjelo';

  @override
  String get actionItemCreated => 'Zadatak stvoren';

  @override
  String get failedToCreateActionItem => 'Stvaranje zadatka nije uspjelo';

  @override
  String get dueDate => 'Datum Dospijeća';

  @override
  String get time => 'Vrijeme';

  @override
  String get addDueDate => 'Dodaj datum dospijeća';

  @override
  String get pressDoneToSave => 'Pritisni Done za spremanje';

  @override
  String get pressDoneToCreate => 'Pritisni Done za stvaranje';

  @override
  String get filterAll => 'Sve';

  @override
  String get filterSystem => 'O Tebi';

  @override
  String get filterInteresting => 'Uvidi';

  @override
  String get filterManual => 'Ručno';

  @override
  String get completed => 'Dovršeno';

  @override
  String get markComplete => 'Označi kao Dovršeno';

  @override
  String get actionItemDeleted => 'Zadatak obrisan';

  @override
  String get failedToDeleteActionItem => 'Brisanje zadatka nije uspjelo';

  @override
  String get deleteActionItemConfirmTitle => 'Obriši zadatak';

  @override
  String get deleteActionItemConfirmMessage => 'Obrisati ovaj zadatak?';

  @override
  String get appLanguage => 'Jezik Aplikacije';

  @override
  String get appInterfaceSectionTitle => 'Sučelje aplikacije';

  @override
  String get speechTranscriptionSectionTitle => 'Govor i transkripcija';

  @override
  String get languageSettingsHelperText =>
      'Jezik aplikacije mijenja izbornike i gumbe. Primarni jezik utječe na to kako se vaše snimke transkribiraju.';

  @override
  String get translationNotice => 'Obavijest o Prijevodu';

  @override
  String get translationNoticeMessage =>
      'Omi prevodi razgovore u tvoj primarni jezik. Ažuriraj ga bilo kada u Postavkama → Profili.';

  @override
  String get pleaseCheckInternetConnection => 'Molimo provjeri svoju internetsku vezu i pokušaj ponovno';

  @override
  String get pleaseSelectReason => 'Molimo odaberi razlog';

  @override
  String get tellUsMoreWhatWentWrong => 'Recite nam više o tome što se događa…';

  @override
  String get selectText => 'Odaberite Tekst';

  @override
  String maximumGoalsAllowed(int count) {
    return 'Maksimalno $count ciljeva dopušteno';
  }

  @override
  String get conversationCannotBeMerged => 'Ovaj razgovor se ne može spojiti (zaključan ili već se spaja)';

  @override
  String get pleaseEnterFolderName => 'Molimo unesite naziv mape';

  @override
  String get failedToCreateFolder => 'Stvaranje mape nije uspjelo';

  @override
  String get failedToUpdateFolder => 'Ažuriranje mape nije uspjelo';

  @override
  String get folderName => 'Naziv mape';

  @override
  String get descriptionOptional => 'Opis (opcionalno)';

  @override
  String get failedToDeleteFolder => 'Greška pri brisanju mape';

  @override
  String get editFolder => 'Uredi mapu';

  @override
  String get deleteFolder => 'Obriši mapu';

  @override
  String get transcriptCopiedToClipboard => 'Transkript kopiran u međuspremnik';

  @override
  String get summaryCopiedToClipboard => 'Sažetak kopiran u međuspremnik';

  @override
  String get conversationUrlCouldNotBeShared => 'URL razgovora nije moguće podijeliti.';

  @override
  String get urlCopiedToClipboard => 'URL kopiran u međuspremnik';

  @override
  String get exportTranscript => 'Preuzmi transkript';

  @override
  String get exportSummary => 'Preuzmi sažetak';

  @override
  String get exportButton => 'Preuzmi';

  @override
  String get actionItemsCopiedToClipboard => 'Zadaci kopirani u međuspremnik';

  @override
  String get summarize => 'Sažmi';

  @override
  String get generateSummary => 'Generiraj sažetak';

  @override
  String get conversationNotFoundOrDeleted => 'Razgovor nije pronađen ili je obrisan';

  @override
  String get deleteMemory => 'Obriši uspomenu';

  @override
  String get thisActionCannotBeUndone => 'Ovo se ne može poništiti.';

  @override
  String memoriesCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count uspomena',
      one: '1 uspomena',
      zero: '0 uspomena',
    );
    return '$_temp0';
  }

  @override
  String get noMemoriesInCategory => 'U ovoj kategoriji još nema uspomena';

  @override
  String get addYourFirstMemory => 'Dodaj svoju prvu uspomenu';

  @override
  String get firmwareDisconnectUsb => 'Isključi USB';

  @override
  String get firmwareUsbWarning => 'USB veza tijekom ažuriranja može oštetiti vaš uređaj.';

  @override
  String get firmwareBatteryRequirement => 'Baterija iznad 30%';

  @override
  String get firmwareEnsureBattery => 'Osigurajte da vaš uređaj ima 30% baterije.';

  @override
  String get firmwareStableConnection => 'Stabilna veza';

  @override
  String get firmwareConnectWifi => 'Priključite se na WiFi ili mobilnu mrežu.';

  @override
  String failedToStartUpdate(String error) {
    return 'Greška pri pokretanju ažuriranja: $error';
  }

  @override
  String get beforeUpdateMakeSure => 'Prije ažuriranja, osigurajte:';

  @override
  String get confirmed => 'Potvrđeno!';

  @override
  String get release => 'Izdanje';

  @override
  String get slideToUpdate => 'Klizi za ažuriranje';

  @override
  String copiedToClipboard(String title) {
    return '$title kopiran u međuspremnik';
  }

  @override
  String get batteryLevel => 'Razina baterije';

  @override
  String get charging => 'Punjenje';

  @override
  String get productUpdate => 'Ažuriranje proizvoda';

  @override
  String get offline => 'Bez veze';

  @override
  String get available => 'Dostupno';

  @override
  String get unpairDeviceDialogTitle => 'Ukloni uređaj';

  @override
  String get unpairDeviceDialogMessage =>
      'Ovo će ukloniti uređaj kako bi se mogao povezati sa drugim telefonom. Trebate otići na Postavke > Bluetooth i zaboraviti uređaj kako biste završili postupak.';

  @override
  String get unpair => 'Ukloni';

  @override
  String get unpairAndForgetDevice => 'Ukloni i zaboravi uređaj';

  @override
  String get unknownDevice => 'Nepoznato';

  @override
  String get unknown => 'Nepoznato';

  @override
  String get productName => 'Naziv proizvoda';

  @override
  String get serialNumber => 'Serijski broj';

  @override
  String get connected => 'Povezano';

  @override
  String get privacyPolicyTitle => 'Politika privatnosti';

  @override
  String get omiSttProvider => 'Omi';

  @override
  String labelCopied(String label) {
    return '$label kopiran';
  }

  @override
  String get noApiKeysYet => 'Još nema API ključeva';

  @override
  String get createKeyToGetStarted => 'Kreiraj ključ za početak';

  @override
  String get setWhenConversationsAutoEnd => 'Koliko dugo Omi čeka u tišini prije nego što završi razgovor';

  @override
  String get importDataFromOtherSources => 'Uvezite podatke iz drugih izvora';

  @override
  String get debugAndDiagnostics => 'Otklanjanje grešaka i dijagnostika';

  @override
  String get autoDeletesAfter3Days => 'Automatski se briše nakon 3 dana.';

  @override
  String get helpsDiagnoseIssues => 'Pomaže pri dijagnozi problema';

  @override
  String get exportStartedMessage => 'Preuzimanje započeto. Ovo može potrajati nekoliko sekundi…';

  @override
  String get exportConversationsToJson => 'Preuzmi razgovore u JSON datoteku';

  @override
  String get knowledgeGraphDeletedSuccess => 'Grafikon znanja uspješno obrisan';

  @override
  String failedToDeleteGraph(String error) {
    return 'Greška pri brisanju grafa: $error';
  }

  @override
  String get connectAiAssistantsToData => 'Poveži AI asistente sa tvojim podacima';

  @override
  String get realTimeTranscript => 'Transkript u stvarnom vremenu';

  @override
  String get experimental => 'Eksperimentalno';

  @override
  String get transcriptionDiagnostics => 'Dijagnostika transkripcije';

  @override
  String get detailedDiagnosticMessages => 'Detaljne dijagnostičke poruke';

  @override
  String get followUpQuestions => 'Pitanja za praćenje';

  @override
  String get suggestQuestionsAfterConversations => 'Predloži pitanja nakon razgovora';

  @override
  String get goalTracker => 'Praćenje ciljeva';

  @override
  String get trackPersonalGoalsOnHomepage => 'Prati svoje osobne ciljeve na početnoj stranici';

  @override
  String get actionItemDescriptionCannotBeEmpty => 'Opis zadatka ne može biti prazan';

  @override
  String get saved => 'Spremljeno';

  @override
  String get overdue => 'Zakašnjelo';

  @override
  String get failedToUpdateDueDate => 'Greška pri ažuriranju datuma dospijeća';

  @override
  String get markIncomplete => 'Označi kao nezavršeno';

  @override
  String get editDueDate => 'Uredi datum dospijeća';

  @override
  String get setDueDate => 'Postavi datum dospijeća';

  @override
  String get clearDueDate => 'Obriši datum dospijeća';

  @override
  String get failedToClearDueDate => 'Greška pri brisanju datuma dospijeća';

  @override
  String get mondayAbbr => 'Pon';

  @override
  String get tuesdayAbbr => 'Uto';

  @override
  String get wednesdayAbbr => 'Sri';

  @override
  String get thursdayAbbr => 'Čet';

  @override
  String get fridayAbbr => 'Pet';

  @override
  String get saturdayAbbr => 'Sub';

  @override
  String get sundayAbbr => 'Ned';

  @override
  String get howDoesItWork => 'Kako funkcionira?';

  @override
  String get sdCardSyncDescription => 'SD kartična sinkronizacija će uvesti tvoje uspomene sa SD kartice u aplikaciju';

  @override
  String get checksForAudioFiles => 'Provjerava audio datoteke na SD kartici';

  @override
  String get omiSyncsAudioFiles => 'Omi zatim sinkronizira audio datoteke sa serverom';

  @override
  String get serverProcessesAudio => 'Server obrađuje audio datoteke i kreira uspomene';

  @override
  String get youreAllSet => 'Sve je spremno!';

  @override
  String get startUsingOmi => 'Počni koristiti Omi';

  @override
  String get back => 'Nazad';

  @override
  String get keyboardShortcuts => 'Prečice na tipkovnici';

  @override
  String get toggleControlBar => 'Prikazi/sakrij traku kontrola';

  @override
  String get pressKeys => 'Pritisni tipke…';

  @override
  String get cmdRequired => '⌘ obavezno';

  @override
  String get invalidKey => 'Nevaljana tipka';

  @override
  String get space => 'Razmak';

  @override
  String get search => 'Pretraga';

  @override
  String get searchPlaceholder => 'Pretraži';

  @override
  String get untitledConversation => 'Razgovor bez naziva';

  @override
  String countRemaining(String count) {
    return '$count preostalo';
  }

  @override
  String get addGoal => 'Dodaj cilj';

  @override
  String get editGoal => 'Uredi cilj';

  @override
  String get icon => 'Ikona';

  @override
  String get goalTitle => 'Naziv cilja';

  @override
  String get current => 'Trenutni';

  @override
  String get target => 'Cilj';

  @override
  String get saveGoal => 'Spremi';

  @override
  String get goals => 'Ciljevi';

  @override
  String get tapToAddGoal => 'Dodirnite da dodate cilj';

  @override
  String welcomeBack(String name) {
    return 'Dobrodošao nazad, $name';
  }

  @override
  String get yourConversations => 'Tvoji razgovori';

  @override
  String get reviewAndManageConversations => 'Pregledi i upravljaj svojimi zapisanim razgovorima';

  @override
  String get useMobileAppToCapture => 'Koristi mobilnu aplikaciju za bilježenje zvuka';

  @override
  String get showAll => 'Prikaži sve';

  @override
  String get noTasksForToday => 'Nema zadataka za danas.\nZatraži od Omi više zadataka ili kreiraj ručno.';

  @override
  String get dailyScore => 'DNEVNA OCJENA';

  @override
  String get searchResults => 'Rezultati pretrage';

  @override
  String get actionItems => 'Zadaci';

  @override
  String get tasksToday => 'Danas';

  @override
  String get tasksTomorrow => 'Sutra';

  @override
  String get tasksNoDeadline => 'Nema roka';

  @override
  String get tasksLater => 'Kasnije';

  @override
  String get loadingTasks => 'Učitavanje zadataka…';

  @override
  String get tasks => 'Zadaci';

  @override
  String get swipeTasksToIndent => 'Povlači zadatke da ih uvučeš, vuci između kategorija';

  @override
  String get create => 'Kreiraj';

  @override
  String get noTasksYet => 'Nema zadataka';

  @override
  String get tasksFromConversationsWillAppear =>
      'Zadaci iz tvojih razgovora će se pojaviti ovdje.\nKlikni Kreiraj kako bi ručno dodao jedan.';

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
  String get actionItemUpdatedSuccessfully => 'Zadatak uspješno ažuriran';

  @override
  String get actionItemCreatedSuccessfully => 'Zadatak uspješno stvoren';

  @override
  String get actionItemDeletedSuccessfully => 'Zadatak uspješno obrisan';

  @override
  String get deleteActionItem => 'Obriši zadatak';

  @override
  String get deleteActionItemConfirmation => 'Obrisati ovaj zadatak? Ovo se ne može poništiti.';

  @override
  String get enterActionItemDescription => 'Unesite opis zadatka';

  @override
  String get markAsCompleted => 'Označi kao dovršeno';

  @override
  String get setDueDateAndTime => 'Postavi datum i vrijeme dospijeća';

  @override
  String get reloadingApps => 'Ponovno učitavanje aplikacija…';

  @override
  String get loadingApps => 'Učitavanje aplikacija…';

  @override
  String get browseInstallCreateApps => 'Pregledaj, instaliraj i kreiraj aplikacije';

  @override
  String get all => 'Sve';

  @override
  String get open => 'Otvori';

  @override
  String get install => 'Instaliraj';

  @override
  String get noAppsAvailable => 'Nema dostupnih aplikacija';

  @override
  String get unableToLoadApps => 'Nije moguće učitati aplikacije';

  @override
  String get tryAdjustingSearchTermsOrFilters => 'Pokušajte prilagoditi pojmove pretrage ili filtre';

  @override
  String get checkBackLaterForNewApps => 'Vratite se kasnije za nove aplikacije';

  @override
  String get pleaseCheckInternetConnectionAndTryAgain => 'Provjerite vašu internetsku vezu i pokušajte ponovno';

  @override
  String get createNewApp => 'Kreiraj novu aplikaciju';

  @override
  String get buildSubmitCustomOmiApp => 'Kreiraj i podnesi svoju prilagođenu Omi aplikaciju';

  @override
  String get submittingYourApp => 'Podnošenje aplikacije…';

  @override
  String get preparingFormForYou => 'Priprema obrasca za vas…';

  @override
  String get appDetails => 'Detalji aplikacije';

  @override
  String get paymentDetails => 'Detalji uplate';

  @override
  String get previewAndScreenshots => 'Pregled i snimke ekrana';

  @override
  String get appCapabilities => 'Mogućnosti aplikacije';

  @override
  String get aiPrompts => 'AI upiti';

  @override
  String get chatPrompt => 'Upit za razgovor';

  @override
  String get chatPromptPlaceholder =>
      'Ti si odličnih aplikacija, tvoj zadatak je odgovori na upite korisnika i učini ga sretnima…';

  @override
  String get conversationPrompt => 'Upit za razgovor';

  @override
  String get conversationPromptPlaceholder =>
      'Ti si odličnih aplikacija, bit će ti dati transkript i sažetak razgovora…';

  @override
  String get notificationScopes => 'Dosezi obavijesti';

  @override
  String get appPrivacyAndTerms => 'Privatnost i uvjeti aplikacije';

  @override
  String get makeMyAppPublic => 'Učini moju aplikaciju javnom';

  @override
  String get submitAppTermsAgreement =>
      'Podnošenjem ove aplikacije, slažem se sa Omi AI Uvjetima korištenja i Politikom privatnosti';

  @override
  String get submitApp => 'Podnesi aplikaciju';

  @override
  String get needHelpGettingStarted => 'Trebate pomoć za početak?';

  @override
  String get clickHereForAppBuildingGuides => 'Kliknite ovdje za vodiče i dokumentaciju za izgradnju aplikacija';

  @override
  String get submitAppQuestion => 'Podnesti aplikaciju?';

  @override
  String get submitAppPublicDescription =>
      'Vaša aplikacija će biti pregledana i učinjena javnom. Možete je početi koristiti odmah, čak i tijekom pregleda!';

  @override
  String get submitAppPrivateDescription =>
      'Vaša aplikacija će biti pregledana i učinjena dostupnom vam privatno. Možete je početi koristiti odmah, čak i tijekom pregleda!';

  @override
  String get startEarning => 'Počni zaraditi! 💰';

  @override
  String get connectStripeOrPayPal => 'Poveži Stripe ili PayPal kako bi primio naknade za tvoju aplikaciju.';

  @override
  String get connectNow => 'Poveži sada';

  @override
  String get installsCount => 'Instalacije';

  @override
  String get uninstallApp => 'Deinstaliraj aplikaciju';

  @override
  String get subscribe => 'Pretplati se';

  @override
  String get dataAccessNotice => 'Obavijest o pristupu podacima';

  @override
  String get dataAccessWarning =>
      'Ova aplikacija će pristupiti tvojim podacima. Omi AI nije odgovorna za način na koji se tvoji podaci koriste, mijenjaju ili brišu od strane ove aplikacije';

  @override
  String get installApp => 'Instaliraj aplikaciju';

  @override
  String get betaTesterNotice =>
      'Vi ste beta tester za ovu aplikaciju. Još nije javna. Bit će javna nakon što bude odobrena.';

  @override
  String get appUnderReviewOwner =>
      'Vaša aplikacija je na pregledu i vidljiva samo vama. Bit će javna nakon što bude odobrena.';

  @override
  String get appRejectedNotice =>
      'Vaša aplikacija je odbijena. Molimo ažurirajte detalje aplikacije i ponovno podnesi za pregled.';

  @override
  String get setupSteps => 'Koraci postavljanja';

  @override
  String get setupInstructions => 'Upute za postavljanje';

  @override
  String get integrationInstructions => 'Upute za integraciju';

  @override
  String get preview => 'Pregled';

  @override
  String get aboutTheApp => 'O aplikaciji';

  @override
  String get chatPersonality => 'Osobnost razgovora';

  @override
  String get ratingsAndReviews => 'Ocjene i recenzije';

  @override
  String get noRatings => 'bez ocjena';

  @override
  String ratingsCount(String count) {
    return '$count+ ocjena';
  }

  @override
  String get errorActivatingApp => 'Greška pri aktivaciji aplikacije';

  @override
  String get integrationSetupRequired =>
      'Ako je ovo aplikacija za integraciju, provjerite da je postavljanje dovršeno.';

  @override
  String get installed => 'Instalirano';

  @override
  String get appIdLabel => 'ID aplikacije';

  @override
  String get appNameLabel => 'Naziv aplikacije';

  @override
  String get appNamePlaceholder => 'Moja odličnih aplikacija';

  @override
  String get pleaseEnterAppName => 'Molimo unesite naziv aplikacije';

  @override
  String get categoryLabel => 'Kategorija';

  @override
  String get selectCategory => 'Odaberi kategoriju';

  @override
  String get descriptionLabel => 'Opis';

  @override
  String get appDescriptionPlaceholder =>
      'Moja odličnih aplikacija je odličnih aplikacija koja radi zadivljujuće stvari. To je najbolja aplikacija ikada!';

  @override
  String get pleaseProvideValidDescription => 'Molimo navedite validan opis';

  @override
  String get appPricingLabel => 'Cijena aplikacije';

  @override
  String get noneSelected => 'Ništa odabrano';

  @override
  String get appIdCopiedToClipboard => 'ID aplikacije kopiran u međuspremnik';

  @override
  String get appCategoryModalTitle => 'Kategorija aplikacije';

  @override
  String get pricingFree => 'Besplatno';

  @override
  String get pricingPaid => 'Plaćeno';

  @override
  String get loadingCapabilities => 'Učitavanje mogućnosti…';

  @override
  String get filterInstalled => 'Instalirano';

  @override
  String get filterMyApps => 'Moje aplikacije';

  @override
  String get clearSelection => 'Obriši odabir';

  @override
  String get filterCategory => 'Kategorija';

  @override
  String get rating4PlusStars => '4+ zvjezdice';

  @override
  String get rating3PlusStars => '3+ zvjezdice';

  @override
  String get rating2PlusStars => '2+ zvjezdice';

  @override
  String get rating1PlusStars => '1+ zvjezdice';

  @override
  String get filterRating => 'Ocjena';

  @override
  String get filterCapabilities => 'Mogućnosti';

  @override
  String get noNotificationScopesAvailable => 'Nema dostupnih dosega obavijesti';

  @override
  String get popularApps => 'Popularne aplikacije';

  @override
  String get pleaseProvidePrompt => 'Molimo navedite upit';

  @override
  String chatWithAppName(String appName) {
    return 'Razgovori sa $appName';
  }

  @override
  String get defaultAiAssistant => 'Zadana AI asistentka';

  @override
  String get readyToChat => '✨ Spreman za razgovor!';

  @override
  String get connectionNeeded => '🌐 Veza je potrebna';

  @override
  String get checkInternetConnection => 'Molimo provjerite vašu internetsku vezu';

  @override
  String get wasThisHelpful => 'Je li ovo bilo od pomoći?';

  @override
  String get thankYouForFeedback => 'Hvala na vašoj povratnoj informaciji!';

  @override
  String get maxFilesUploadError => 'Možete učitati samo 4 datoteke odjednom';

  @override
  String get attachedFiles => '📎 Priložene datoteke';

  @override
  String get takePhoto => 'Fotografiraj';

  @override
  String get captureWithCamera => 'Uhvati kamerom';

  @override
  String get selectImages => 'Odaberi slike';

  @override
  String get chooseFromGallery => 'Odaberi iz galerije';

  @override
  String get selectFile => 'Odaberi datoteku';

  @override
  String get chooseAnyFileType => 'Odaberi bilo koju vrstu datoteke';

  @override
  String get cannotReportOwnMessages => 'Ne možete prijaviti vlastite poruke';

  @override
  String get messageReportedSuccessfully => '✅ Poruka uspješno prijavljena';

  @override
  String get confirmReportMessage => 'Prijaviti ovu poruku?';

  @override
  String get selectChatAssistant => 'Odaberi Chat asistenta';

  @override
  String get enableMoreApps => 'Aktiviraj više aplikacija';

  @override
  String get chatCleared => 'Razgovor obrisan';

  @override
  String get clearChatTitle => 'Obriši razgovor?';

  @override
  String get confirmClearChat => 'Očistiti ovaj razgovor? Ovo se ne može poništiti.';

  @override
  String get copy => 'Kopiraj';

  @override
  String get share => 'Dijeli';

  @override
  String get report => 'Prijavi';

  @override
  String get microphonePermissionRequired => 'Dozvola za mikrofon je potrebna za pozive';

  @override
  String get microphonePermissionDenied =>
      'Dozvola za mikrofon odbijena. Molimo dodjeli dozvolu u Postavke sustava > Privatnost i sigurnost > Mikrofon.';

  @override
  String failedToCheckMicrophonePermission(String error) {
    return 'Greška pri provjeri dozvole za mikrofon: $error';
  }

  @override
  String get failedToTranscribeAudio => 'Greška pri transkripciji zvuka';

  @override
  String get transcribing => 'Transkripcija u tijeku…';

  @override
  String get discardedConversation => 'Odbačeni razgovor';

  @override
  String get at => 'u';

  @override
  String get from => 'od';

  @override
  String get copied => 'Kopirano';

  @override
  String get copyLink => 'Kopiraj poveznicu';

  @override
  String get hideTranscript => 'Sakrij transkript';

  @override
  String get viewTranscript => 'Prikaži transkript';

  @override
  String get conversationDetails => 'Detalji razgovora';

  @override
  String get transcript => 'Transkript';

  @override
  String segmentsCount(int count) {
    return '$count segmenata';
  }

  @override
  String get noTranscriptAvailable => 'Nema dostupnog transkripta';

  @override
  String get noTranscriptMessage => 'Ovaj razgovor nema transkript.';

  @override
  String get conversationUrlCouldNotBeGenerated => 'URL razgovora nije moguće generirati.';

  @override
  String get failedToGenerateConversationLink => 'Greška pri generiranju veze razgovora';

  @override
  String get failedToGenerateShareLink => 'Greška pri generiranju veze za dijeljenje';

  @override
  String get reloadingConversations => 'Ponovno učitavanje razgovora…';

  @override
  String get user => 'Korisnik';

  @override
  String get starred => 'Označeno zvijezdom';

  @override
  String get date => 'Datum';

  @override
  String get noResultsFound => 'Nema pronađenih rezultata';

  @override
  String get tryAdjustingSearchTerms => 'Pokušajte prilagoditi pojmove pretrage';

  @override
  String get starConversationsToFindQuickly => 'Označi razgovore zvijezdom kako bi ih brzo pronašao ovdje';

  @override
  String noConversationsOnDate(String date) {
    return 'Nema razgovora na datum $date';
  }

  @override
  String get trySelectingDifferentDate => 'Pokušajte odabrati drugi datum';

  @override
  String get conversations => 'Razgovori';

  @override
  String get chat => 'Razgovor';

  @override
  String get actions => 'Radnje';

  @override
  String get syncAvailable => 'Sinkronizacija dostupna';

  @override
  String get referAFriend => 'Preporuči prijatelja';

  @override
  String get help => 'Pomoć';

  @override
  String get pro => 'Pro';

  @override
  String get upgradeToPro => 'Nadogradi na Omi Pro';

  @override
  String get getOmiDevice => 'Pribili Omi uređaj';

  @override
  String get loadingMemories => 'Učitavanje uspomena…';

  @override
  String get allMemories => 'Sve uspomene';

  @override
  String get aboutYou => 'O tebi';

  @override
  String get manual => 'Ručno';

  @override
  String get loadingYourMemories => 'Učitavanje tvojih uspomena…';

  @override
  String get createYourFirstMemory => 'Kreiraj svoju prvu uspomenu za početak';

  @override
  String get tryAdjustingFilter => 'Pokušajte prilagoditi pretragu ili filter';

  @override
  String get whatWouldYouLikeToRemember => 'Što bi htio zapamtiti?';

  @override
  String get category => 'Kategorija';

  @override
  String get public => 'Javno';

  @override
  String get transcriptEditLimitReached =>
      'Ovaj je transkript dosegnuo ograničenje izmjena. Vaša promjena nije spremljena.';

  @override
  String get failedToSaveCheckConnection => 'Greška pri spremanju. Molimo provjerite vašu vezu.';

  @override
  String get createMemory => 'Kreiraj uspomenu';

  @override
  String get deleteMemoryConfirmation => 'Obrisati ovu uspomenu? Ovo se ne može poništiti.';

  @override
  String get makePrivate => 'Učini privatnom';

  @override
  String get total => 'Ukupno';

  @override
  String get makeAllMemoriesPrivate => 'Učini sve uspomene privatnima';

  @override
  String get makeAllMemoriesPublic => 'Učini sve uspomene javnima';

  @override
  String get permanentlyRemoveAllMemories => 'Trajno ukloni sve uspomene iz Omi-ja';

  @override
  String get allMemoriesAreNowPrivate => 'Sve uspomene su sada privatne';

  @override
  String get allMemoriesAreNowPublic => 'Sve uspomene su sada javne';

  @override
  String get clearOmisMemory => 'Obriši Omi-jevu memoriju';

  @override
  String clearMemoryConfirmation(int count) {
    return 'Sve uspomene ($count) bit će obrisane. Ovo se ne može poništiti.';
  }

  @override
  String get omisMemoryCleared => 'Omi-jeva memorija o tebi je obrisana';

  @override
  String get welcomeToOmi => 'Dobrodošao u Omi';

  @override
  String get continueWithApple => 'Nastavi sa Apple ID-om';

  @override
  String get continueWithGoogle => 'Nastavi s Google-om';

  @override
  String get byContinuingYouAgree => 'Nastavljanjem se slažete s našim ';

  @override
  String get termsOfService => 'Uvjetima korištenja';

  @override
  String get and => ' i ';

  @override
  String get dataAndPrivacy => 'Zaštita podataka i privatnost';

  @override
  String get secureAuthViaAppleId => 'Sigurna autentifikacija putem Apple ID-a';

  @override
  String get secureAuthViaGoogleAccount => 'Sigurna autentifikacija putem Google računa';

  @override
  String get whatWeCollect => 'Što prikupljamo';

  @override
  String get dataCollectionMessage =>
      'Nastavljanjem će vaši razgovori, snimke i osobni podaci biti sigurno pohranjeni na našim poslužiteljima kako bi vam pružili AI-pogonske uvide i omogućili sve značajke aplikacije.';

  @override
  String get dataProtection => 'Zaštita podataka';

  @override
  String get yourDataIsProtected => 'Vaši podaci su zaštićeni i uređeni prema našim ';

  @override
  String get pleaseSelectYourPrimaryLanguage => 'Molimo odaberite svoj primarni jezik';

  @override
  String get chooseYourLanguage => 'Odaberite jezik';

  @override
  String get searchLanguages => 'Pretraži jezike';

  @override
  String get selectALanguage => 'Odaberite jezik';

  @override
  String get tryDifferentSearchTerm => 'Pokušajte s drugom traženjem';

  @override
  String get pleaseEnterYourName => 'Molimo unesite svoje ime';

  @override
  String get nameMustBeAtLeast2Characters => 'Ime mora biti najmanje 2 znaka';

  @override
  String get tellUsHowYouWouldLikeToBeAddressed =>
      'Recite nam kako biste voljeli biti obraćeni. To pomaže personalizirati vaše Omi iskustvo.';

  @override
  String charactersCount(int count) {
    return '$count znakova';
  }

  @override
  String get microphoneAccess => 'Pristup mikrofonu';

  @override
  String get recordAudioConversations => 'Snimanje audio razgovora';

  @override
  String get screenRecording => 'Snimanje zaslona';

  @override
  String get captureSystemAudioFromMeetings => 'Hvatanje sistemskog zvuka s sastanaka';

  @override
  String get screenRecordingDescription =>
      'Omi trebam dozvolu za snimanje zaslona kako bi hvatao sistemski zvuk s vaših mrežnih sastanaka.';

  @override
  String get accessibility => 'Pristupačnost';

  @override
  String get detectBrowserBasedMeetings => 'Otkrivanje mrežnih sastanaka';

  @override
  String get accessibilityDescription =>
      'Omi trebam dozvolu za pristupačnost kako bi otkrio kada se pridružite Zoom, Meet ili Teams sastancima u vašem pregledniku.';

  @override
  String get pleaseWait => 'Molimo pričekajte…';

  @override
  String get joinTheCommunity => 'Pridružite se zajednici!';

  @override
  String get loadingProfile => 'Učitavanje profila…';

  @override
  String get profileSettings => 'Postavke profila';

  @override
  String get noEmailSet => 'Nema postavljene e-pošte';

  @override
  String get userIdCopiedToClipboard => 'Korisnički ID kopiran u međuspremnik';

  @override
  String get yourInformation => 'Vaši podaci';

  @override
  String get setYourName => 'Postavite svoje ime';

  @override
  String get changeYourName => 'Promijenite svoje ime';

  @override
  String get voiceAndPeople => 'Glas i osobe';

  @override
  String get teachOmiYourVoice => 'Učite Omi vaš glas';

  @override
  String get tellOmiWhoSaidIt => 'Recite Omi tko je to rekao 🗣️';

  @override
  String get payment => 'Plaćanje';

  @override
  String get addOrChangeYourPaymentMethod => 'Dodajte ili promijenite svoju metodu plaćanja';

  @override
  String get preferences => 'Preferences';

  @override
  String get helpImproveOmiBySharing => 'Pomozite poboljšati Omi dijeljenjem anonimizirane analitike';

  @override
  String get deleteAccount => 'Izbriši račun';

  @override
  String get deleteYourAccountAndAllData => 'Izbrišite svoj račun i sve podatke';

  @override
  String get clearLogs => 'Obriši zapisnike';

  @override
  String get debugLogsCleared => 'Zapisnici za otklanjanje grešaka izbrisani';

  @override
  String get exportConversations => 'Izvezi razgovore';

  @override
  String get exportAllConversationsToJson => 'Izvezite sve svoje razgovore u JSON datoteku.';

  @override
  String get conversationsExportStarted =>
      'Izvoz razgovora započet. To može potrajati nekoliko sekundi, molimo pričekajte.';

  @override
  String get mcpDescription =>
      'Za povezivanje Omi-ja s drugim aplikacijama kako bi čitao, pretraživao i upravljao vašim uspomenama i razgovorima. Kreirajte ključ kako bi započeli.';

  @override
  String get apiKeys => 'API ključevi';

  @override
  String errorLabel(String error) {
    return 'Greška: $error';
  }

  @override
  String get noApiKeysFound => 'Nema pronađenih API ključeva. Kreirajte jedan da biste započeli.';

  @override
  String get advancedSettings => 'Napredne postavke';

  @override
  String get triggersWhenNewConversationCreated => 'Aktivira se kada se kreira novi razgovor.';

  @override
  String get triggersWhenNewTranscriptReceived => 'Aktivira se kada se primi nova transkripcija.';

  @override
  String get realtimeAudioBytes => 'Zvučni bajti u stvarnom vremenu';

  @override
  String get triggersWhenAudioBytesReceived => 'Aktivira se kada se primaju zvučni bajti.';

  @override
  String get everyXSeconds => 'Svakih x sekundi';

  @override
  String get triggersWhenDaySummaryGenerated => 'Aktivira se kada se generiše dnevni sažetak.';

  @override
  String get tryLatestExperimentalFeatures => 'Pokušajte najnovije eksperimentalne značajke iz Omi tima.';

  @override
  String get transcriptionServiceDiagnosticStatus => 'Status dijagnostike usluge transkripcije';

  @override
  String get enableDetailedDiagnosticMessages => 'Omogućite detaljne poruke dijagnostike iz usluge transkripcije';

  @override
  String get autoCreateAndTagNewSpeakers => 'Automatski kreiraj i označi nove govornike';

  @override
  String get automaticallyCreateNewPerson => 'Automatski kreirajte novu osobu kada se detektuje ime u transkripciji.';

  @override
  String get pilotFeatures => 'Pilot značajke';

  @override
  String get pilotFeaturesDescription => 'Ove značajke su testovi i nije zajamčena nikakva podrška.';

  @override
  String get suggestFollowUpQuestion => 'Predloži pitanje za nastavak';

  @override
  String get saveSettings => 'Spremi postavke';

  @override
  String get syncingDeveloperSettings => 'Sinkronizovanje postavki razvojnog programera…';

  @override
  String get summary => 'Sažetak';

  @override
  String get auto => 'Automatski';

  @override
  String get noSummaryForApp =>
      'Nema dostupnog sažetka za ovu aplikaciju. Pokušajte s drugom aplikacijom za bolje rezultate.';

  @override
  String get tryAnotherApp => 'Pokušaj drugu aplikaciju';

  @override
  String generatedBy(String appName) {
    return 'Generirano od $appName';
  }

  @override
  String get overview => 'Pregled';

  @override
  String get otherAppResults => 'Rezultati ostalih aplikacija';

  @override
  String get unknownApp => 'Nepoznata aplikacija';

  @override
  String get noSummaryAvailable => 'Nema dostupnog sažetka';

  @override
  String get conversationNoSummaryYet => 'Ovaj razgovor još nema sažetak.';

  @override
  String get chooseSummarizationApp => 'Odaberite aplikaciju za sažimanje';

  @override
  String setAsDefaultSummarizationApp(String appName) {
    return '$appName postavljen kao zadana aplikacija za sažimanje';
  }

  @override
  String get letOmiChooseAutomatically => 'Neka Omi automatski odabere najbolju aplikaciju';

  @override
  String get deleteConversationConfirmation => 'Obrisati ovaj razgovor? Ovo se ne može poništiti.';

  @override
  String get conversationDeleted => 'Razgovor izbrisan';

  @override
  String get generatingLink => 'Generiranje linka…';

  @override
  String get editConversation => 'Uredi razgovor';

  @override
  String get conversationLinkCopiedToClipboard => 'Link razgovora kopiran u međuspremnik';

  @override
  String get conversationTranscriptCopiedToClipboard => 'Transkripcija razgovora kopirana u međuspremnik';

  @override
  String get editConversationDialogTitle => 'Uredi razgovor';

  @override
  String get changeTheConversationTitle => 'Promijenite naslov razgovora';

  @override
  String get conversationTitle => 'Naslov razgovora';

  @override
  String get enterConversationTitle => 'Unesite naslov razgovora…';

  @override
  String get conversationTitleUpdatedSuccessfully => 'Naslov razgovora uspješno ažuriran';

  @override
  String get failedToUpdateConversationTitle => 'Neuspješno ažuriranje naslova razgovora';

  @override
  String get errorUpdatingConversationTitle => 'Greška pri ažuriranju naslova razgovora';

  @override
  String get settingUp => 'Postavljanje…';

  @override
  String get startYourFirstRecording => 'Započnite s vašim prvim snimanjem';

  @override
  String get preparingSystemAudioCapture => 'Priprema hvatanja sistemskog zvuka';

  @override
  String get reconnecting => 'Ponovno povezivanje…';

  @override
  String get recordingActive => 'Snimanje aktivno';

  @override
  String get startRecording => 'Započni snimanje';

  @override
  String resumingInCountdown(String countdown) {
    return 'Nastavlja se u ${countdown}s…';
  }

  @override
  String get tapPlayToResume => 'Dodirnite play kako bi nastavili';

  @override
  String get listeningForAudio => 'Slušam zvuk…';

  @override
  String get preparingAudioCapture => 'Priprema hvatanja zvuka';

  @override
  String get clickToBeginRecording => 'Kliknite kako bi započeli snimanje';

  @override
  String get translated => 'prevedeno';

  @override
  String get liveTranscript => 'Uživna transkripcija';

  @override
  String segmentsSingular(String count) {
    return '$count segment';
  }

  @override
  String segmentsPlural(String count) {
    return '$count segmenata';
  }

  @override
  String get paused => 'Pauziran';

  @override
  String get initializing => 'Inicijalizacija…';

  @override
  String get recording => 'Snimanje';

  @override
  String microphoneChangedResumingIn(String countdown) {
    return 'Mikrofon promijenjen. Nastavlja se u ${countdown}s';
  }

  @override
  String get clickPlayToResumeOrStop => 'Kliknite play kako bi nastavili ili stop kako bi završili';

  @override
  String get settingUpSystemAudioCapture => 'Postavljanje hvatanja sistemskog zvuka';

  @override
  String get clickToBeginRecordingSystemAudio => 'Kliknite kako bi započeli snimanje sistemskog zvuka';

  @override
  String get you => 'Vi';

  @override
  String speakerWithId(String speakerId) {
    return 'Govornik $speakerId';
  }

  @override
  String get translatedByOmi => 'prevedeno od Omi';

  @override
  String get backToConversations => 'Natrag na razgovore';

  @override
  String get systemAudio => 'Sustav';

  @override
  String get mic => 'Mikrofon';

  @override
  String audioInputSetTo(String deviceName) {
    return 'Zvučni ulaz postavljen na $deviceName';
  }

  @override
  String errorSwitchingAudioDevice(String error) {
    return 'Greška pri prebacivanju audio uređaja: $error';
  }

  @override
  String get selectAudioInput => 'Odaberite zvučni ulaz';

  @override
  String get loadingDevices => 'Učitavanje uređaja…';

  @override
  String get settingsHeader => 'POSTAVKE';

  @override
  String get plansAndBilling => 'Planovi i naplate';

  @override
  String get calendarIntegration => 'Integracija kalendara';

  @override
  String get dailySummary => 'Dnevni sažetak';

  @override
  String get developer => 'Razvojni programer';

  @override
  String get about => 'O aplikaciji';

  @override
  String get selectTime => 'Odaberite vrijeme';

  @override
  String get accountGroup => 'Račun';

  @override
  String get signOutQuestion => 'Odjava?';

  @override
  String get signOutConfirmation =>
      'Morat ćete se ponovno prijaviti da biste vidjeli razgovore. Upareni uređaj i postavke aplikacije ostaju na ovom telefonu.';

  @override
  String get customVocabularyHeader => 'PRILAGOĐENI RJEČNIK';

  @override
  String get addWordsDescription => 'Dodajte riječi koje bi Omi trebao prepoznati tijekom transkripcije.';

  @override
  String get enterWordsHint => 'Unesite riječi (odvojene zarezom)';

  @override
  String get dailySummaryHeader => 'DNEVNI SAŽETAK';

  @override
  String get dailySummaryTitle => 'Dnevni sažetak';

  @override
  String get dailySummaryDescription =>
      'Dobijte personalizirani sažetak razgovora vašeg dana dostavljen kao obavijest.';

  @override
  String get deliveryTime => 'Vrijeme dostave';

  @override
  String get subscription => 'Pretplata';

  @override
  String get viewPlansAndUsage => 'Pogledajte planove i korištenje';

  @override
  String get viewPlansDescription => 'Upravljajte svojom pretplatom i pogledajte statistiku korištenja';

  @override
  String get addOrChangePaymentMethod => 'Dodajte ili promijenite svoju metodu plaćanja';

  @override
  String get displayOptions => 'Mogućnosti prikaza';

  @override
  String get showMeetingsInMenuBar => 'Prikaži sastanke na menubar-u';

  @override
  String get displayUpcomingMeetingsDescription => 'Prikaži nadolazeće sastanke na menubar-u';

  @override
  String get showEventsWithoutParticipants => 'Prikaži događaje bez sudionika';

  @override
  String get includePersonalEventsDescription => 'Uključi osobne događaje bez prisutnih osoba';

  @override
  String get upcomingMeetings => 'Nadolazeći sastanci';

  @override
  String get checkingNext7Days => 'Provjera sljedećih 7 dana';

  @override
  String get shortcuts => 'Prečaci';

  @override
  String get shortcutChangeInstruction =>
      'Kliknite na prečac kako bi ga promijenili. Pritisnite Escape kako bi odustali.';

  @override
  String get importDataDescription => 'Uvezite podatke iz drugih izvora';

  @override
  String get exportConversationsDescription => 'Izvezite razgovore u JSON';

  @override
  String get exportingConversations => 'Izvoz razgovora…';

  @override
  String get deleteKnowledgeGraphQuestion => 'Obriši graf znanja?';

  @override
  String get connectOmiWithAI => 'Povežite Omi-ja s AI asistentima';

  @override
  String get noAPIKeys => 'Nema API ključeva. Kreirajte jedan da biste započeli.';

  @override
  String get autoCreateWhenDetected => 'Automatski kreiraj kada se detektuje ime';

  @override
  String get trackPersonalGoals => 'Pratite osobne ciljeve na početnoj stranici';

  @override
  String get endpointURL => 'URL krajnje točke';

  @override
  String get links => 'Linkovi';

  @override
  String get discordMemberCount => '8000+ članova na Discordu';

  @override
  String get userInformation => 'Informacije o korisniku';

  @override
  String get capabilities => 'Mogućnosti';

  @override
  String get previewScreenshots => 'Pregledajte snimke zaslona';

  @override
  String get holdOnPreparingForm => 'Sačekajte, pripremamo obrazac za vas';

  @override
  String get bySubmittingYouAgreeToOmi => 'Slanjem se slažete s Omi ';

  @override
  String get termsAndPrivacyPolicy => 'Uvjeti korištenja i política privatnosti';

  @override
  String get helpsDiagnoseIssuesAutoDeletes => 'Pomaže dijagnosticirati probleme. Automatski se briše nakon 3 dana.';

  @override
  String get manageYourApp => 'Upravljajte svojom aplikacijom';

  @override
  String get updatingYourApp => 'Ažuriranje vaše aplikacije';

  @override
  String get fetchingYourAppDetails => 'Dohvaćanje detalja vaše aplikacije';

  @override
  String get updateAppQuestion => 'Ažurirati aplikaciju?';

  @override
  String get updateAppConfirmation => 'Promjene će biti objavljene nakon što ih pregleda naš tim.';

  @override
  String get updateApp => 'Ažurira aplikaciju';

  @override
  String get createAndSubmitNewApp => 'Kreirajte i pošaljite novu aplikaciju';

  @override
  String appsCount(String count) {
    return 'Aplikacije ($count)';
  }

  @override
  String privateAppsCount(String count) {
    return 'Privatne aplikacije ($count)';
  }

  @override
  String publicAppsCount(String count) {
    return 'Javne aplikacije ($count)';
  }

  @override
  String get no => 'Ne';

  @override
  String get subscriptionCancelledSuccessfully =>
      'Pretplata uspješno otkazana. Ostaje aktivna do kraja trenutnog razdoblja naplate.';

  @override
  String get failedToCancelSubscription => 'Neuspješno otkazivanje pretplate. Molimo pokušajte ponovno.';

  @override
  String get invalidPaymentUrl => 'Nevaljani URL za plaćanje';

  @override
  String get permissionsAndTriggers => 'Dozvole i okidači';

  @override
  String get chatFeatures => 'Značajke razgovora';

  @override
  String get uninstall => 'Deinstaliraj';

  @override
  String get installs => 'INSTALACIJE';

  @override
  String get priceLabel => 'CIJENA';

  @override
  String get updatedLabel => 'AŽURIRANO';

  @override
  String get createdLabel => 'KREIRANO';

  @override
  String get featuredLabel => 'ISTAKNUTU';

  @override
  String get cancelSubscriptionQuestion => 'Otkazati pretplatu?';

  @override
  String get cancelSubscriptionConfirmation =>
      'Nastavit ćete imati pristup do kraja vašeg trenutnog razdoblja naplate.';

  @override
  String get cancelSubscriptionButton => 'Otkaži pretplatu';

  @override
  String get cancelling => 'Otkazivanje…';

  @override
  String get betaTesterMessage =>
      'Ste beta tester za ovu aplikaciju. Nije još javna. Bit će javna nakon što bude odobrena.';

  @override
  String get appUnderReviewMessage =>
      'Vaša aplikacija je na pregledu i vidljiva je samo vama. Bit će javna nakon što bude odobrena.';

  @override
  String get appRejectedMessage =>
      'Vaša aplikacija je odbijena. Molimo ažurirajte detalje aplikacije i ponovno pošaljite na pregled.';

  @override
  String get invalidIntegrationUrl => 'Nevaljani URL integracije';

  @override
  String get tapToComplete => 'Dodirnite kako bi završili';

  @override
  String get invalidSetupInstructionsUrl => 'Nevaljani URL za upute za postavljanje';

  @override
  String get pushToTalk => 'Pritisni za govor';

  @override
  String get summaryPrompt => 'Poziv za sažetak';

  @override
  String get pleaseSelectARating => 'Molimo odaberite ocjenu';

  @override
  String get reviewAddedSuccessfully => 'Recenzija uspješno dodana 🚀';

  @override
  String get reviewUpdatedSuccessfully => 'Recenzija uspješno ažurirana 🚀';

  @override
  String get failedToSubmitReview => 'Neuspješna prijava recenzije. Molimo pokušajte ponovno.';

  @override
  String get addYourReview => 'Dodajte svoju recenziju';

  @override
  String get editYourReview => 'Uredite svoju recenziju';

  @override
  String get writeAReviewOptional => 'Napišite recenziju (izbjenji)';

  @override
  String get submitReview => 'Pošalji recenziju';

  @override
  String get updateReview => 'Ažurira recenziju';

  @override
  String get yourReview => 'Vaša recenzija';

  @override
  String get anonymousUser => 'Anonimni korisnik';

  @override
  String get issueActivatingApp => 'Došlo je do problema pri aktiviranju ove aplikacije. Molimo pokušajte ponovno.';

  @override
  String get dataAccessNoticeDescription =>
      'Ova aplikacija će pristupiti vašim podacima. Omi AI nije odgovorna za kako se vaši podaci koriste, mijenjaju ili brišu od strane ove aplikacije';

  @override
  String get copyUrl => 'Kopira URL';

  @override
  String get txtFormat => 'TXT';

  @override
  String get pdfFormat => 'PDF';

  @override
  String get weekdayMon => 'Pon';

  @override
  String get weekdayTue => 'Uto';

  @override
  String get weekdayWed => 'Sri';

  @override
  String get weekdayThu => 'Čet';

  @override
  String get weekdayFri => 'Pet';

  @override
  String get weekdaySat => 'Sub';

  @override
  String get weekdaySun => 'Ned';

  @override
  String serviceIntegrationComingSoon(String serviceName) {
    return '$serviceName integracija uskoro stiže';
  }

  @override
  String alreadyExportedTo(String platform) {
    return 'Već izvezeno na $platform';
  }

  @override
  String get anotherPlatform => 'drugu platformu';

  @override
  String pleaseAuthenticateWithService(String serviceName) {
    return 'Molimo autentificirajte se s $serviceName u Postavke > Integracije zadataka';
  }

  @override
  String addingToService(String serviceName) {
    return 'Dodavanje u $serviceName…';
  }

  @override
  String addedToService(String serviceName) {
    return 'Dodano u $serviceName';
  }

  @override
  String failedToAddToService(String serviceName) {
    return 'Neuspješno dodavanje u $serviceName';
  }

  @override
  String get permissionDeniedForAppleReminders => 'Dozvola odbijena za Apple podsjetnike';

  @override
  String failedToCreateApiKey(String error) {
    return 'Neuspješna kreiranja ključa API davatelja: $error';
  }

  @override
  String get createAKey => 'Kreirajte ključ';

  @override
  String get apiKeyRevokedSuccessfully => 'API ključ uspješno opozvan';

  @override
  String failedToRevokeApiKey(String error) {
    return 'Neuspješna opozvana API ključa: $error';
  }

  @override
  String get omiApiKeys => 'Omi API ključevi';

  @override
  String get apiKeysDescription =>
      'API ključevi se koriste za autentifikaciju kada vaša aplikacija komunicira s Omi poslužiteljem. Omogućavaju vašoj aplikaciji da sigurno kreira uspomene i pristupa drugim Omi uslugama.';

  @override
  String get aboutOmiApiKeys => 'O Omi API ključevima';

  @override
  String get yourNewKey => 'Vaš novi ključ:';

  @override
  String get copyToClipboard => 'Kopira u međuspremnik';

  @override
  String get pleaseCopyKeyNow => 'Molimo kopira ga sada i zapišite ga negdje sigurno. ';

  @override
  String get willNotSeeAgain => 'Nećete ga moći vidjeti ponovno.';

  @override
  String get revokeKey => 'Opozovi ključ';

  @override
  String get revokeApiKeyQuestion => 'Opozovi API ključ?';

  @override
  String get revokeApiKeyWarning => 'Aplikacije koje koriste ovaj ključ gube pristup API-ju. Ovo se ne može poništiti.';

  @override
  String get revoke => 'Opozovi';

  @override
  String get whatWouldYouLikeToCreate => 'Što biste voljeli kreirati?';

  @override
  String get createAnApp => 'Kreirajte aplikaciju';

  @override
  String get itemApp => 'Aplikacija';

  @override
  String keepItemPublic(String item) {
    return 'Čuvaj $item javno';
  }

  @override
  String makeItemPublicQuestion(String item) {
    return 'Učini $item javnim?';
  }

  @override
  String makeItemPrivateQuestion(String item) {
    return 'Učini $item privatnim?';
  }

  @override
  String makeItemPublicExplanation(String item) {
    return 'Ako učinite $item javnim, može ga koristiti svatko';
  }

  @override
  String makeItemPrivateExplanation(String item) {
    return 'Ako učinite $item privatnim sada, prestati će raditi za sve i biti će vidljiv samo vama';
  }

  @override
  String get manageApp => 'Upravljaj aplikacijom';

  @override
  String deleteItemTitle(String item) {
    return 'Obriši $item';
  }

  @override
  String deleteItemQuestion(String item) {
    return 'Obriši $item?';
  }

  @override
  String deleteItemConfirmation(String item) {
    return '$item će biti obrisana. Ovo se ne može poništiti.';
  }

  @override
  String get revokeKeyQuestion => 'Opozovi ključ?';

  @override
  String revokeKeyConfirmation(String keyName) {
    return 'Sve što koristi \"$keyName\" gubi pristup. Ovo se ne može poništiti.';
  }

  @override
  String get createNewKey => 'Kreirajte novi ključ';

  @override
  String get keyNameHint => 'npr. Claude Desktop';

  @override
  String get pleaseEnterAName => 'Molimo unesite naziv.';

  @override
  String failedToCreateKeyWithError(String error) {
    return 'Neuspješna kreiranja ključa: $error';
  }

  @override
  String get failedToCreateKeyTryAgain => 'Neuspješna kreiranja ključa. Molimo pokušajte ponovno.';

  @override
  String get keyCreated => 'Ključ kreiran';

  @override
  String get keyCreatedMessage => 'Vaš novi ključ je kreiran. Molimo kopira ga sada. Nećete ga moći vidjeti ponovno.';

  @override
  String get keyWord => 'Ključ';

  @override
  String get externalAppAccess => 'Pristup vanjskoj aplikaciji';

  @override
  String get externalAppAccessDescription =>
      'Sljedeće instalirane aplikacije imaju eksterne integracije i mogu pristupiti vašim podacima, kao što su razgovori i uspomene.';

  @override
  String get noExternalAppsHaveAccess => 'Nema vanjskih aplikacija koje imaju pristup vašim podacima.';

  @override
  String get maximumSecurityE2ee => 'Maksimalna sigurnost (E2EE)';

  @override
  String get importantTradeoffs => 'Važni kompromisi:';

  @override
  String get e2eeTradeoff1 => '• Neke značajke kao što su vanjske integracije aplikacija mogu biti onemogućene.';

  @override
  String get e2eeTradeoff2 => '• Ako izgubite svoju lozinku, vaši podaci se ne mogu oporaviti.';

  @override
  String get featureComingSoon => 'Ova značajka uskoro stiže!';

  @override
  String get migrationInProgressMessage =>
      'Migracija je u tijeku. Ne možete promijeniti razinu zaštite dok se ne završi.';

  @override
  String get migrationFailed => 'Migracija neuspješna';

  @override
  String migratingFromTo(String source, String target) {
    return 'Migracija s $source na $target';
  }

  @override
  String objectsCount(String processed, String total) {
    return '$processed / $total objekata';
  }

  @override
  String get secureEncryption => 'Sigurna šifriranje';

  @override
  String get endToEndEncryption => 'Šifriranje od kraja do kraja';

  @override
  String get dataAlwaysEncrypted =>
      'Bez obzira na razinu, vaši podaci su uvijek šifrirani tijekom mirovanju i putovanja.';

  @override
  String get readOnlyScope => 'Samo čitanje';

  @override
  String get fullAccessScope => 'Puni pristup';

  @override
  String get readScope => 'Čitanje';

  @override
  String get writeScope => 'Pisanje';

  @override
  String get apiKeyCreated => 'API ključ kreiran!';

  @override
  String get saveKeyWarning => 'Spremi ovaj ključ sada! Nećete ga moći vidjeti ponovno.';

  @override
  String get yourApiKey => 'VAŠ API KLJUČ';

  @override
  String get tapToCopy => 'Dodirnite kako bi kopirali';

  @override
  String get copyKey => 'Kopira ključ';

  @override
  String get createApiKey => 'Kreirajte API ključ';

  @override
  String get accessDataProgrammatically => 'Pristupite podacima programski';

  @override
  String get keyNameLabel => 'NAZIV KLJUČA';

  @override
  String get keyNamePlaceholder => 'npr. Moja integracija aplikacije';

  @override
  String get permissionsLabel => 'DOZVOLE';

  @override
  String get permissionsInfoNote =>
      'R = Čitanje, W = Pisanje. Zadana vrijednost je samo čitanje ako ništa nije odabrano.';

  @override
  String get developerApi => 'API za razvojne programere';

  @override
  String get createAKeyToGetStarted => 'Kreirajte ključ kako bi započeli';

  @override
  String errorWithMessage(String error) {
    return 'Greška: $error';
  }

  @override
  String get omiTraining => 'Omi obuka';

  @override
  String get trainingDataProgram => 'Program za podatke o obukama';

  @override
  String get getOmiUnlimitedFree => 'Dobijte Omi Pro besplatno doprinoseći svoje podatke za obuku AI modela.';

  @override
  String get trainingDataBullets => '• Vaši podaci pomažu poboljšati AI modele\n• Dijele se samo neosjetljivi podaci';

  @override
  String get learnMoreAtOmiTraining => 'Saznajte više na omi.me/training';

  @override
  String get agreeToContributeData => 'Razumijem i slažem se doprinijeti svoje podatke za AI obuku';

  @override
  String get submitRequest => 'Pošalji zahtjev';

  @override
  String get thankYouRequestUnderReview =>
      'Hvala vam! Vaš zahtjev je na pregledu. Obavijestit ćemo vas nakon što bude odobren.';

  @override
  String planRemainsActiveUntil(String date) {
    return 'Vaš plan ostaje aktivan do $date. Nakon toga, izgubite pristup neograničenim značajkama.';
  }

  @override
  String get confirmCancellation => 'Potvrdi otkazivanje';

  @override
  String get keepMyPlan => 'Čuva moj plan';

  @override
  String get subscriptionSetToCancel => 'Vaša pretplata je postavljena na otkazivanje na kraju razdoblja.';

  @override
  String get switchedToOnDevice => 'Prebačeno na transkripciju na uređaju';

  @override
  String get couldNotSwitchToFreePlan => 'Nije moguće prebaciti se na besplatni plan. Pokušajte ponovno.';

  @override
  String get couldNotLoadPlans => 'Nije moguće učitati dostupne planove. Pokušajte ponovno.';

  @override
  String get selectedPlanNotAvailable => 'Odabrani plan nije dostupan. Pokušajte ponovno.';

  @override
  String get upgradeToAnnualPlan => 'Nadograđivanje na godišnji plan';

  @override
  String get importantBillingInfo => 'Važne informacije o naplati:';

  @override
  String get monthlyPlanContinues => 'Vaš trenutni mjesečni plan će nastaviti do kraja vašeg razdoblja naplate';

  @override
  String get paymentMethodCharged =>
      'Vašoj postojećoj metodi plaćanja će biti automatski naplaćena kada se mjesečni plan završi';

  @override
  String get annualSubscriptionStarts => 'Vaša 12-mjesečna godišnja pretplata će se automatski pokrenuti nakon naplate';

  @override
  String get thirteenMonthsCoverage =>
      'Dobit ćete ukupno 13 mjeseci pokrivanja (trenutni mjesec + 12 mjeseci godišnje)';

  @override
  String get confirmUpgrade => 'Potvrdi nadogradnju';

  @override
  String get confirmPlanChange => 'Potvrdi promjenu plana';

  @override
  String get confirmAndProceed => 'Potvrdi i nastavi';

  @override
  String get upgradeScheduled => 'Nadogradnja zakazana';

  @override
  String get changePlan => 'Promijeni plan';

  @override
  String get upgradeAlreadyScheduled => 'Vaša nadogradnja na godišnji plan je već zakazana';

  @override
  String get youAreOnUnlimitedPlan => 'Nalazite se na Unlimited planu.';

  @override
  String planEndedOn(String date) {
    return 'Vaš plan je završio $date.\nPrenazovite se sada - bit će vam odmah naplaćeno novo razdoblje naplate.';
  }

  @override
  String yourPlanEndsOn(String plan, String date) {
    return 'Tvoj $plan plan završava $date.';
  }

  @override
  String resubscribeNowNoChargeUntil(String date) {
    return 'Prenazovite se sada kako biste zadržali svoju korist - bez naplate do $date.';
  }

  @override
  String planSetToCancelOn(String date) {
    return 'Vaš plan je postavljen da se otkaže $date.\nPrenazovite se sada kako biste zadržali svoju korist - bez naplate do $date.';
  }

  @override
  String get annualPlanStartsAutomatically =>
      'Vaš godišnji plan će se automatski pokrenuti kada se mjesečni plan završi.';

  @override
  String yourPlanWillRenewOn(String plan, String date) {
    return 'Tvoj $plan plan će se obnoviti $date.';
  }

  @override
  String planRenewsOn(String date) {
    return 'Vaš plan se obnavljja $date.';
  }

  @override
  String get unlimitedConversations => 'Neograničeni razgovori';

  @override
  String get askOmiAnything => 'Pitajte Omija bilo što o svojoj životu';

  @override
  String get unlockOmiInfiniteMemory => 'Neograničene uspomene';

  @override
  String get youreOnAnnualPlan => 'Nalazite se na godišnjem planu';

  @override
  String get alreadyBestValuePlan => 'Već imate plan s najboljom vrijednosti. Nema potrebe za promjenama.';

  @override
  String get unableToLoadPlans => 'Nije moguće učitati planove';

  @override
  String get checkConnectionTryAgain => 'Provjerite vezu i pokušajte ponovno.';

  @override
  String get useFreePlan => 'Koristi besplatni plan';

  @override
  String get continueText => 'Nastavi';

  @override
  String get checkoutExistingSubscription =>
      'Već imate pretplatu. Upravljajte postojećom pretplatom umjesto pokretanja nove.';

  @override
  String get resubscribeFirstToChangePlans => 'Prvo se ponovno pretplati da promijeniš plan.';

  @override
  String get resubscribe => 'Ponovo se pretplati';

  @override
  String get couldNotOpenPaymentSettings => 'Nije moguće otvoriti postavke plaćanja. Pokušajte ponovno.';

  @override
  String get managePaymentMethod => 'Upravljaj metodom plaćanja';

  @override
  String get cancelSubscription => 'Otkaži pretplatu';

  @override
  String endsOnDate(String date) {
    return 'Završava $date';
  }

  @override
  String get active => 'Aktivna';

  @override
  String get freePlan => 'Besplatni plan';

  @override
  String get configure => 'Konfigurira';

  @override
  String get privacyInformation => 'Informacije o privatnosti';

  @override
  String get yourPrivacyMattersToUs => 'Vaša privatnost je nama važna';

  @override
  String get whatWeTrack => 'Što pratimo';

  @override
  String get anonymityAndPrivacy => 'Anonimnost i privatnost';

  @override
  String get optInAndOptOutOptions => 'Opcije pristanka i odustajanja';

  @override
  String get ourCommitment => 'Naš pristup';

  @override
  String get password => 'Lozinka';

  @override
  String get saveCredentials => 'Spremi vjerodajnice';

  @override
  String get clearCredentials => 'Briši vjerodajnice';

  @override
  String summaryGeneratedForDate(String date) {
    return 'Sažetak je generiran za $date';
  }

  @override
  String get failedToGenerateSummaryCheckConversations =>
      'Nije moguće generirati sažetak. Provjerite da li imate razgovore za taj dan.';

  @override
  String get summaryNotFound => 'Sažetak nije pronađen';

  @override
  String get yourDaysJourney => 'Putovanje vašeg dana';

  @override
  String get highlights => 'Ključni trenutci';

  @override
  String get unresolvedQuestions => 'Neriješena pitanja';

  @override
  String get decisions => 'Odluke';

  @override
  String get learnings => 'Nauci';

  @override
  String get autoDeletesAfterThreeDays => 'Automatski se briše nakon 3 dana.';

  @override
  String get knowledgeGraphDeletedSuccessfully => 'Grafikon znanja je uspješno obrisan';

  @override
  String get exportStartedMayTakeFewSeconds => 'Izvoz je počeo. To može potrajati nekoliko sekundi…';

  @override
  String get configureDailySummaryDigest => 'Konfigurirajte svoj dnevni sažetak zadataka';

  @override
  String accessesDataTypes(String dataTypes) {
    return 'Pristupa $dataTypes';
  }

  @override
  String triggeredByType(String triggerType) {
    return 'okidano sa $triggerType';
  }

  @override
  String accessesAndTriggeredBy(String accessDescription, String triggerDescription) {
    return '$accessDescription i okidano je $triggerDescription.';
  }

  @override
  String isTriggeredBy(String triggerDescription) {
    return 'Je $triggerDescription.';
  }

  @override
  String get noSpecificDataAccessConfigured => 'Nema konfiguriranog pristupa određenim podacima.';

  @override
  String get minutes => 'minuta';

  @override
  String get omiHas => 'Omi ima:';

  @override
  String get premiumMinutesUsed => 'Korištene premium minute.';

  @override
  String get setupOnDevice => 'Postavi na uređaju';

  @override
  String get forUnlimitedFreeTranscription => 'za neograničenu besplatnu transkripciju.';

  @override
  String premiumMinsLeft(int count) {
    return '$count premium minuta preostalo.';
  }

  @override
  String get alwaysAvailable => 'uvijek dostupno.';

  @override
  String get importHistory => 'Povijest uvoza';

  @override
  String get noImportsYet => 'Nema uvoza do sada';

  @override
  String get selectZipFileToImport => 'Odaberite .zip datoteku za uvoz!';

  @override
  String get otherDevicesComingSoon => 'Ostali uređaji uskoro dolaze';

  @override
  String get deleteAllLimitlessConversations => 'Obrisati sve Limitless razgovore?';

  @override
  String get deleteAllLimitlessWarning =>
      'Svi razgovori uvezeni iz Limitlessa bit će obrisani. Ovo se ne može poništiti.';

  @override
  String deletedLimitlessConversations(int count) {
    return 'Obrisano $count Limitless razgovora';
  }

  @override
  String get failedToDeleteConversations => 'Nije moguće obrisati razgovore';

  @override
  String get deleteImportedData => 'Obriši uvezene podatke';

  @override
  String get statusPending => 'Čekanje';

  @override
  String get statusProcessing => 'Obrada';

  @override
  String get statusCompleted => 'Dovršeno';

  @override
  String get statusFailed => 'Neuspješno';

  @override
  String nConversations(int count) {
    return '$count razgovora';
  }

  @override
  String get pleaseEnterName => 'Molimo unesite ime';

  @override
  String get nameMustBeBetweenCharacters => 'Ime mora biti između 2 i 40 znakova';

  @override
  String get deleteSampleQuestion => 'Obrisati uzorak?';

  @override
  String deleteSampleConfirmation(String name) {
    return 'Uzorak glasa osobe $name bit će uklonjen. Ovo se ne može poništiti.';
  }

  @override
  String get confirmDeletion => 'Potvrdi brisanje';

  @override
  String deletePersonConfirmation(String name) {
    return 'Ovo uklanja uzorke glasa osobe $name i ne može se poništiti. Replike u prošlim razgovorima postaju neimenovani govornici.';
  }

  @override
  String get howItWorksTitle => 'Kako funkcionira?';

  @override
  String get tapToDelete => 'Dodirnite za brisanje';

  @override
  String get newTag => 'NOVO';

  @override
  String get needHelpChatWithUs => 'Trebate pomoć? Razgovarajte s nama';

  @override
  String get localStorageEnabled => 'Lokalno pohranjivanje je omogućeno';

  @override
  String get localStorageDisabled => 'Lokalno pohranjivanje je onemogućeno';

  @override
  String failedToUpdateSettings(String error) {
    return 'Nije moguće ažurirati postavke: $error';
  }

  @override
  String get privacyNotice => 'Obavijest o privatnosti';

  @override
  String get recordingsMayCaptureOthers =>
      'Snimanja mogu hvatiti glasove drugih. Provjerite da li imate pristanak svih sudionika prije omogućavanja.';

  @override
  String get enable => 'Omogući';

  @override
  String get storeAudioOnPhone => 'Zadrži audio na telefonu';

  @override
  String get on => 'Uključeno';

  @override
  String get storeAudioDescription =>
      'Nedavni razgovori odmah se reproduciraju s telefona. Omi čuva snimke za posljednjih 7 dana, do 2 GB, i uvijek čuva audio koji još nije prenesen. Odaberite Uvijek da biste sačuvali sve.';

  @override
  String get cloudStorageEnabled => 'Pohrana u oblaku je omogućena';

  @override
  String get cloudStorageDisabled => 'Pohrana u oblaku je onemogućena';

  @override
  String get enableCloudStorage => 'Omogući pohranu u oblaku';

  @override
  String get storeAudioOnCloud => 'Pohrani audio u oblak';

  @override
  String get cloudStorageDialogMessage =>
      'Vaša snimanja u realnom vremenu će biti pohranjena u privatnu pohranu u oblaku dok govorite.';

  @override
  String get storeAudioCloudDescription =>
      'Prenosi vaša snimanja dok govorite kako biste ih kasnije mogli reproducirati.';

  @override
  String get downloadingFirmware => 'Preuzimanje firmvera';

  @override
  String get installingFirmware => 'Instalacija firmvera';

  @override
  String get firmwareUpdateWarning =>
      'Nemojte zatvarati aplikaciju ili isključivati uređaj. Ovo bi moglo oštetiti vaš uređaj.';

  @override
  String get firmwareUpdated => 'Firmver je ažuriran';

  @override
  String restartDeviceToComplete(Object deviceName) {
    return 'Molimo ponovno pokrenite vaš $deviceName kako biste dovršili ažuriranje.';
  }

  @override
  String get yourDeviceIsUpToDate => 'Vaš uređaj je ažuran';

  @override
  String get currentVersion => 'Trenutna verzija';

  @override
  String get latestVersion => 'Najnovija verzija';

  @override
  String get whatsNew => 'Što je novo';

  @override
  String get installUpdate => 'Instaliraj ažuriranje';

  @override
  String get updateNow => 'Ažuriraj sada';

  @override
  String get updateGuide => 'Vodič za ažuriranje';

  @override
  String get checkingForUpdates => 'Provjera ažuriranja';

  @override
  String get checkingFirmwareVersion => 'Provjera verzije firmvera…';

  @override
  String get firmwareUpdate => 'Ažuriranje firmvera';

  @override
  String get payments => 'Plaćanja';

  @override
  String get connectPaymentMethodInfo =>
      'Povežite metodu plaćanja dolje kako biste počeli primati isplate za vaše aplikacije.';

  @override
  String get selectedPaymentMethod => 'Odabrana metoda plaćanja';

  @override
  String get availablePaymentMethods => 'Dostupne metode plaćanja';

  @override
  String get activeStatus => 'Aktivna';

  @override
  String get connectedStatus => 'Povezano';

  @override
  String get notConnectedStatus => 'Nije povezano';

  @override
  String get setActive => 'Postavi kao aktivnu';

  @override
  String get getPaidThroughStripe => 'Dobijte plaćenu za prodaju aplikacije putem Stripea';

  @override
  String get monthlyPayouts => 'Mjesečne isplate';

  @override
  String get monthlyPayoutsDescription =>
      'Primajte mjesečna plaćanja izravno na svoj račun kada dostignete \$10 u zarađenoj';

  @override
  String get secureAndReliable => 'Sigurno i pouzdano';

  @override
  String get stripeSecureDescription => 'Stripe osigurava sigurne i pravovremene transfera vašeg prihoda od aplikacije';

  @override
  String get selectYourCountry => 'Odaberite svoju zemlju';

  @override
  String get countrySelectionPermanent => 'Odabir zemlje je trajno i ne može se promijeniti kasnije.';

  @override
  String get byClickingConnectNow => 'Klikom na \"Povežite se sada\" slažete se s';

  @override
  String get stripeConnectedAccountAgreement => 'Stripe Connected Account Agreement';

  @override
  String get errorConnectingToStripe => 'Greška pri povezivanju s Stripem! Pokušajte ponovno kasnije.';

  @override
  String get connectingYourStripeAccount => 'Povezivanje vašeg Stripe računa';

  @override
  String get stripeOnboardingInstructions =>
      'Molimo dovršite Stripe onboarding proces u vašem pregledniku. Ova se stranica automatski ažurira nakon što završite.';

  @override
  String get failedTryAgain => 'Neuspješno? Pokušajte ponovno';

  @override
  String get illDoItLater => 'Učinit ću to kasnije';

  @override
  String get successfullyConnected => 'Uspješno povezano!';

  @override
  String get stripeReadyForPayments =>
      'Vaš Stripe račun je sada spreman za primanje plaćanja. Možete odmah početi zarađivati od prodaje svoje aplikacije.';

  @override
  String get updateStripeDetails => 'Ažuriraj Stripe detalje';

  @override
  String get errorUpdatingStripeDetails => 'Greška pri ažuriranju Stripe detalja! Pokušajte ponovno kasnije.';

  @override
  String get updatePayPal => 'Ažuriraj PayPal';

  @override
  String get setUpPayPal => 'Postavi PayPal';

  @override
  String get updatePayPalAccountDetails => 'Ažurirajte detalje vašeg PayPal računa';

  @override
  String get connectPayPalToReceivePayments =>
      'Povežite svoj PayPal račun kako biste počeli primati plaćanja za vaše aplikacije';

  @override
  String get paypalEmail => 'PayPal email';

  @override
  String get paypalMeLink => 'PayPal.me veza';

  @override
  String get stripeRecommendation =>
      'Ako je Stripe dostupan u vašoj zemlji, preporučujemo vam da ga koristite za brže i lakše isplate.';

  @override
  String get updatePayPalDetails => 'Ažuriraj PayPal detalje';

  @override
  String get savePayPalDetails => 'Spremi PayPal detalje';

  @override
  String get pleaseEnterPayPalEmail => 'Molimo unesite vašu PayPal email adresu';

  @override
  String get pleaseEnterPayPalMeLink => 'Molimo unesite vašu PayPal.me vezu';

  @override
  String get doNotIncludeHttpInLink => 'Nemojte uključivati http ili https ili www u vezu';

  @override
  String get pleaseEnterValidPayPalMeLink => 'Molimo unesite valjanu PayPal.me vezu';

  @override
  String get pleaseEnterValidEmail => 'Molimo unesite valjanu email adresu';

  @override
  String get syncingYourRecordings => 'Sinhronizacija vašeg snimanja';

  @override
  String get syncYourRecordings => 'Sinhronizirajte vaša snimanja';

  @override
  String get syncNow => 'Sinhroniziraj sada';

  @override
  String get error => 'Greška';

  @override
  String get speechSamples => 'Uzorci govora';

  @override
  String additionalSampleIndex(String index) {
    return 'Dodatni uzorak $index';
  }

  @override
  String durationSeconds(String seconds) {
    return 'Trajanje: $seconds sekundi';
  }

  @override
  String get additionalSpeechSampleRemoved => 'Dodatni uzorak govora je uklonjen';

  @override
  String get consentDataMessage =>
      'Nastavljanjem, vaši razgovori, snimke i osobni podaci bit će sigurno pohranjeni na našim poslužiteljima. Vaši audio zapisi i transkripti obrađuju se od strane AI usluga trećih strana (uključujući Deepgram za transkripciju i OpenAI za analizu) kako bi vam pružili uvide pokretane umjetnom inteligencijom i omogućili sve značajke aplikacije.';

  @override
  String get tasksEmptyStateMessage => 'Započnite razgovor da biste stvorili zadatak.';

  @override
  String get clearChatAction => 'Očisti razgovor';

  @override
  String get enableApps => 'Omogući aplikacije';

  @override
  String get omiAppName => 'Omi';

  @override
  String get showMore => 'prikaži više ↓';

  @override
  String get showLess => 'prikaži manje ↑';

  @override
  String get loadingYourRecording => 'Učitavanje vašeg snimanja…';

  @override
  String get photoDiscardedMessage => 'Ova fotografija je odbačena jer nije bila značajna.';

  @override
  String get analyzing => 'Analiza…';

  @override
  String get searchCountries => 'Pretraži zemlje';

  @override
  String get checkingAppleWatch => 'Provjera Apple Watcha…';

  @override
  String get installOmiOnAppleWatch => 'Instalirajte Omi na vaš\nApple Watch';

  @override
  String get installOmiOnAppleWatchDescription =>
      'Kako biste koristili Apple Watch sa Omijem, morate prvo instalirati Omi aplikaciju na vaš sat.';

  @override
  String get openOmiOnAppleWatch => 'Otvorite Omi na vaš\nApple Watch';

  @override
  String get openOmiOnAppleWatchDescription =>
      'Omi aplikacija je instalirana na vaš Apple Watch. Otvorite je i dodirnite Start kako biste počeli.';

  @override
  String get openWatchApp => 'Otvori Watch aplikaciju';

  @override
  String get iveInstalledAndOpenedTheApp => 'Instalirao/la sam i otvorio/la aplikaciju';

  @override
  String get unableToOpenWatchApp =>
      'Otvori aplikaciju Watch na svom iPhoneu. Pronađi Omi pod Dostupne aplikacije i dodirni Instaliraj.';

  @override
  String get appleWatchConnectedSuccessfully => 'Apple Watch je uspješno povezan!';

  @override
  String get appleWatchNotReachable =>
      'Nismo se mogli povezati s tvojim Apple Watchom. Otvori Omi na satu i pokušaj ponovno.';

  @override
  String errorCheckingConnection(String error) {
    return 'Greška pri provjeri veze: $error';
  }

  @override
  String get muted => 'Utišano';

  @override
  String get processNow => 'Obradi sada';

  @override
  String get finishedConversation => 'Završen razgovor?';

  @override
  String get stopRecordingConfirmation => 'Zaustaviti snimanje i sada sažeti razgovor?';

  @override
  String get conversationEndsManually => 'Razgovor će završiti samo ručno.';

  @override
  String conversationSummarizedAfterMinutes(int minutes, String suffix) {
    return 'Razgovor je sažet nakon $minutes minut$suffix bez govora.';
  }

  @override
  String get dontAskAgain => 'Nemoj me pitati ponovno';

  @override
  String get waitingForTranscriptOrPhotos => 'Čekanje na transkripciju ili fotografije…';

  @override
  String get noSummaryYet => 'Nema sažetka do sada';

  @override
  String hints(String text) {
    return 'Savjeti: $text';
  }

  @override
  String get testConversationPrompt => 'Testiraj upitu razgovora';

  @override
  String get prompt => 'Upit';

  @override
  String get result => 'Rezultat:';

  @override
  String get compareTranscripts => 'Usporedi transkripcije';

  @override
  String get notHelpful => 'Nije od pomoći';

  @override
  String get exportTasksWithOneTap => 'Izvezi zadatke s jednim dodirom!';

  @override
  String get inProgress => 'U tijeku';

  @override
  String get photos => 'Fotografije';

  @override
  String get rawData => 'Siroviti podaci';

  @override
  String get content => 'Sadržaj';

  @override
  String get noSummary => 'Nema sažetka';

  @override
  String get updateOmiFirmware => 'Ažuriraj Omi firmver';

  @override
  String get anErrorOccurredTryAgain => 'Došlo je do greške. Pokušajte ponovno.';

  @override
  String get welcomeBackSimple => 'Dobrodošli natrag';

  @override
  String get addVocabularyDescription => 'Dodajte riječi koje Omi treba prepoznati tijekom transkripcije.';

  @override
  String get enterWordsCommaSeparated => 'Unesite riječi (odvojene zarezima)';

  @override
  String get whenToReceiveDailySummary => 'Kada primiti dnevni sažetak';

  @override
  String get checkingNextSevenDays => 'Provjera sljedećih 7 dana';

  @override
  String failedToDeleteError(String error) {
    return 'Nije moguće obrisati: $error';
  }

  @override
  String get developerApiKeys => 'Ključi razvojnog API-ja';

  @override
  String get noApiKeysCreateOne => 'Nema API ključeva. Kreirajte jedan kako biste počeli.';

  @override
  String get commandRequired => '⌘ obavezno';

  @override
  String get spaceKey => 'Razmak';

  @override
  String loadMoreRemaining(String count) {
    return 'Učitaj više ($count preostalo)';
  }

  @override
  String wrappedTopPercentUser(String percentile) {
    return 'Top $percentile% korisnik';
  }

  @override
  String get wrappedMinutes => 'minuta';

  @override
  String get wrappedConversations => 'razgovora';

  @override
  String get wrappedDaysActive => 'dana aktivnosti';

  @override
  String get wrappedYouTalkedAbout => 'Govorili ste o';

  @override
  String get wrappedActionItems => 'Zadaci';

  @override
  String get wrappedTasksCreated => 'kreiranih zadataka';

  @override
  String get wrappedCompleted => 'dovršeno';

  @override
  String wrappedCompletionRate(String rate) {
    return '$rate% stopa dovršenosti';
  }

  @override
  String get wrappedYourTopDays => 'Vaši najbolji dani';

  @override
  String get wrappedBestMoments => 'Najbolji trenutci';

  @override
  String get wrappedMyBuddies => 'Moji prijatelji';

  @override
  String get wrappedCouldntStopTalkingAbout => 'Nisu mogli smisliti stajem govoriti o';

  @override
  String get wrappedShow => 'EMISIJA';

  @override
  String get wrappedMovie => 'FILM';

  @override
  String get wrappedBook => 'KNJIGA';

  @override
  String get wrappedCelebrity => 'ZVIJEZDA';

  @override
  String get wrappedFood => 'HRANA';

  @override
  String get wrappedMovieRecs => 'Preporuke filmova za prijatelje';

  @override
  String get wrappedBiggest => 'Najveći';

  @override
  String get wrappedStruggle => 'Borba';

  @override
  String get wrappedButYouPushedThrough => 'Ali prkosili ste 💪';

  @override
  String get wrappedWin => 'Pobjeda';

  @override
  String get wrappedYouDidIt => 'Učinio si to! 🎉';

  @override
  String get wrappedTopPhrases => 'Top 5 fraza';

  @override
  String get wrappedMins => 'min';

  @override
  String get wrappedConvos => 'razg';

  @override
  String get wrappedDays => 'dana';

  @override
  String get wrappedMyBuddiesLabel => 'MOJI PRIJATELJI';

  @override
  String get wrappedObsessionsLabel => 'OPSJEDNUTOSTI';

  @override
  String get wrappedStruggleLabel => 'BORBA';

  @override
  String get wrappedWinLabel => 'POBJEDA';

  @override
  String get wrappedTopPhrasesLabel => 'TOP FRAZE';

  @override
  String get wrappedLetsHitRewind => 'Vratimo se na vaš';

  @override
  String get wrappedGenerateMyWrapped => 'Generiraj moj Wrapped';

  @override
  String get wrappedProcessingDefault => 'Obrada…';

  @override
  String get wrappedCreatingYourStory => 'Kreiranje vaše\n2025 priče…';

  @override
  String get wrappedSomethingWentWrong => 'Nešto je pošlo\nnaopako';

  @override
  String get wrappedAnErrorOccurred => 'Došlo je do greške';

  @override
  String get wrappedTryAgain => 'Pokušaj ponovno';

  @override
  String get wrappedNoDataAvailable => 'Nema dostupnih podataka';

  @override
  String get wrappedOmiLifeRecap => 'Omi životni pregled';

  @override
  String get wrappedSwipeUpToBegin => 'Swipenite gore za početak';

  @override
  String get wrappedShareText => 'Moj 2025, zapamćen od Omija ✨ omi.me/wrapped';

  @override
  String get wrappedFailedToShare => 'Nije moguće dijeliti. Pokušajte ponovno.';

  @override
  String get wrappedFailedToStartGeneration => 'Nije moguće pokrenuti generiranje. Pokušajte ponovno.';

  @override
  String get wrappedStarting => 'Pokretanje…';

  @override
  String get wrappedShare => 'Dijeliti';

  @override
  String get wrappedShareYourWrapped => 'Dijelite svoj Wrapped';

  @override
  String get wrappedMy2025 => 'Moj 2025';

  @override
  String get wrappedRememberedByOmi => 'zapamćen od Omija';

  @override
  String get wrappedMostFunDay => 'Najzabavniji';

  @override
  String get wrappedMostProductiveDay => 'Najprodukivniji';

  @override
  String get wrappedMostIntenseDay => 'Najintenzivniji';

  @override
  String get wrappedFunniestMoment => 'Najsmješniji';

  @override
  String get wrappedMostCringeMoment => 'Najbolji cringe trenutak';

  @override
  String get wrappedMinutesLabel => 'minuta';

  @override
  String get wrappedConversationsLabel => 'razgovora';

  @override
  String get wrappedDaysActiveLabel => 'dana aktivnosti';

  @override
  String get wrappedTasksGenerated => 'generirani zadaci';

  @override
  String get wrappedTasksCompleted => 'dovršeni zadaci';

  @override
  String get wrappedTopFivePhrases => 'Top 5 fraza';

  @override
  String get wrappedAGreatDay => 'Odličan dan';

  @override
  String get wrappedGettingItDone => 'Dobivanje toga';

  @override
  String get wrappedAChallenge => 'Izazov';

  @override
  String get wrappedAHilariousMoment => 'Smiješan trenutak';

  @override
  String get wrappedThatAwkwardMoment => 'Taj neugodni trenutak';

  @override
  String get wrappedYouHadFunnyMoments => 'Imali ste nekoliko smiješnih trenutaka ove godine!';

  @override
  String get wrappedWeveAllBeenThere => 'Svi smo bili tamo!';

  @override
  String get wrappedFriend => 'Prijatelj';

  @override
  String get wrappedYourBuddy => 'Vaš prijatelj!';

  @override
  String get wrappedNotMentioned => 'Nije spomenuto';

  @override
  String get wrappedTheHardPart => 'Teški dio';

  @override
  String get wrappedPersonalGrowth => 'Osobni rast';

  @override
  String get wrappedFunDay => 'Zabava';

  @override
  String get wrappedProductiveDay => 'Produktivno';

  @override
  String get wrappedIntenseDay => 'Intenzivno';

  @override
  String get wrappedFunnyMomentTitle => 'Smiješan trenutak';

  @override
  String get wrappedCringeMomentTitle => 'Cringe trenutak';

  @override
  String get wrappedYouTalkedAboutBadge => 'Govorili ste o';

  @override
  String get wrappedCompletedLabel => 'Dovršeno';

  @override
  String get wrappedMyBuddiesCard => 'Moji prijatelji';

  @override
  String get wrappedBuddiesLabel => 'PRIJATELJI';

  @override
  String get wrappedObsessionsLabelUpper => 'OPSJEDNUTOSTI';

  @override
  String get wrappedStruggleLabelUpper => 'BORBA';

  @override
  String get wrappedWinLabelUpper => 'POBJEDA';

  @override
  String get wrappedTopPhrasesLabelUpper => 'TOP FRAZE';

  @override
  String get wrappedYourHeader => 'Vaš';

  @override
  String get wrappedTopDaysHeader => 'Najbolji dani';

  @override
  String get wrappedYourTopDaysBadge => 'Vaši najbolji dani';

  @override
  String get wrappedBestHeader => 'Najbolji';

  @override
  String get wrappedMomentsHeader => 'Trenutci';

  @override
  String get wrappedBestMomentsBadge => 'Najbolji trenutci';

  @override
  String get wrappedBiggestHeader => 'Najveći';

  @override
  String get wrappedStruggleHeader => 'Borba';

  @override
  String get wrappedWinHeader => 'Pobjeda';

  @override
  String get wrappedButYouPushedThroughEmoji => 'Ali prkosili ste 💪';

  @override
  String get wrappedYouDidItEmoji => 'Učinio si to! 🎉';

  @override
  String get wrappedHours => 'sati';

  @override
  String get wrappedActions => 'radnje';

  @override
  String get multipleSpeakersDetected => 'Detektirano više govornika';

  @override
  String get multipleSpeakersDescription =>
      'Čini se da u snimanju ima više govornika. Provjerite da li ste na tihoj lokaciji i pokušajte ponovno.';

  @override
  String get invalidRecordingDetected => 'Detektirano nije valjano snimanje';

  @override
  String get notEnoughSpeechDescription => 'Nije dovoljno govora detektirano. Govorite više i pokušajte ponovno.';

  @override
  String get speechDurationDescription => 'Molimo osigurajte da govorite najmanje 5 sekundi i ne više od 90.';

  @override
  String get connectionLostDescription =>
      'Veza je prekinuta. Molimo provjerite vašu internetsku vezu i pokušajte ponovno.';

  @override
  String get howToTakeGoodSample => 'Kako snimiti dobar primjer?';

  @override
  String get goodSampleInstructions =>
      '1. Osigurajte da ste na tiskom mjestu.\n2. Govorite jasno i prirodno.\n3. Osigurajte da je vaš uređaj u prirodnoj poziciji, na vašoj vratu.\n\nKad je kreiran, uvijek ga možete poboljšati ili ponoviti.';

  @override
  String get noDeviceConnectedUseMic => 'Nema povezanog uređaja. Koristit će se mikrofon telefona.';

  @override
  String get doItAgain => 'Pokušajte ponovno';

  @override
  String get listenToSpeechProfile => 'Slušajte moj profil govora ➡️';

  @override
  String get recognizingOthers => 'Prepoznavanje drugih 👀';

  @override
  String get keepGoingGreat => 'Nastavite, odličan ste';

  @override
  String get somethingWentWrongTryAgain => 'Nešto je pošlo po zlu! Molimo pokušajte ponovno kasnije.';

  @override
  String get uploadingVoiceProfile => 'Učitavanje vašeg profila glasa….';

  @override
  String get memorizingYourVoice => 'Memoriziranje vašeg glasa…';

  @override
  String get personalizingExperience => 'Prilagođavanje vašeg iskustva…';

  @override
  String get keepSpeakingUntil100 => 'Govorite dok ne postignete 100%.';

  @override
  String get greatJobAlmostThere => 'Odličan posao, gotovo ste tu';

  @override
  String get soCloseJustLittleMore => 'Vrlo blizu, trebate samo malo više';

  @override
  String get notificationFrequency => 'Učestalost obavijesti';

  @override
  String get controlNotificationFrequency => 'Kontrolirajte kako često vam Omi šalje proaktivne obavijesti.';

  @override
  String get yourScore => 'Vaš rezultat';

  @override
  String get dailyScoreBreakdown => 'Dnevni pregled rezultata';

  @override
  String get todaysScore => 'Današnji rezultat';

  @override
  String get tasksCompleted => 'Završeni zadaci';

  @override
  String get completionRate => 'Stopa završetka';

  @override
  String get howItWorks => 'Kako funkcionira';

  @override
  String get dailyScoreExplanation =>
      'Vaš dnevni rezultat temelji se na završetku zadataka. Završite svoje zadatke da poboljšate svoj rezultat!';

  @override
  String get notificationFrequencyDescription =>
      'Kontrolirajte kako često vam Omi šalje proaktivne obavijesti i podsjetnika.';

  @override
  String get sliderOff => 'Isključeno';

  @override
  String get sliderMax => 'Maksimalno';

  @override
  String summaryGeneratedFor(String date) {
    return 'Sažetak generiran za $date';
  }

  @override
  String get failedToGenerateSummary => 'Neuspješno je generiranje sažetka. Osigurajte da imate razgovore za taj dan.';

  @override
  String get recap => 'Pregled';

  @override
  String deleteQuoted(String name) {
    return 'Izbrisati \"$name\"';
  }

  @override
  String moveConversationsTo(int count) {
    return 'Premjestiti $count razgovora u:';
  }

  @override
  String get noFolder => 'Nema mape';

  @override
  String get removeFromAllFolders => 'Ukloniti iz svih mapa';

  @override
  String get searchAppsPlaceholder => 'Pretraživanje 1500+ aplikacija';

  @override
  String get filters => 'Filtri';

  @override
  String get frequencyOff => 'Isključeno';

  @override
  String get frequencyMinimal => 'Minimalno';

  @override
  String get frequencyLow => 'Nisko';

  @override
  String get frequencyBalanced => 'Balansirano';

  @override
  String get frequencyHigh => 'Visoko';

  @override
  String get frequencyMaximum => 'Maksimalno';

  @override
  String get frequencyDescOff => 'Bez proaktivnih obavijesti';

  @override
  String get frequencyDescMinimal => 'Samo hitno, otprilike 1–3 dnevno';

  @override
  String get frequencyDescLow => 'Samo važne stvari, otprilike 3–5 dnevno';

  @override
  String get frequencyDescBalanced => 'Korisni prijedlozi, otprilike 5–8 dnevno';

  @override
  String get frequencyDescHigh => 'Više prijedloga, otprilike 6–9 dnevno';

  @override
  String get frequencyDescMaximum => 'Svaka korisna veza, do 9 dnevno';

  @override
  String get clearChatQuestion => 'Obrisati razgovor?';

  @override
  String get syncingMessages => 'Sinkronizacija poruka sa serverom…';

  @override
  String get chatAppsTitle => 'Aplikacije za razgovor';

  @override
  String get selectApp => 'Odaberite aplikaciju';

  @override
  String get noChatAppsEnabled =>
      'Nema omogućenih aplikacija za razgovor.\nTapnite \"Omogući aplikacije\" da dodate neke.';

  @override
  String get disable => 'Onemogući';

  @override
  String get photoLibrary => 'Biblioteka fotografija';

  @override
  String get chooseFile => 'Odaberite datoteku';

  @override
  String get connectAiAssistantsToYourData => 'Povežite AI asistente sa vašim podacima';

  @override
  String get oAuth => 'OAuth';

  @override
  String get trackYourGoalsOnHomepage => 'Pratite svoje osobne ciljeve na početnoj stranici';

  @override
  String get deleteRecording => 'Izbrisati snimku';

  @override
  String get thisCannotBeUndone => 'Ovo se ne može poništiti.';

  @override
  String get sdCard => 'SD kartica';

  @override
  String get fromSd => 'Sa SD kartice';

  @override
  String get limitless => 'Limitless';

  @override
  String get syncingStatus => 'Sinkronizacija';

  @override
  String get failedStatus => 'Neuspješno';

  @override
  String etaLabel(String time) {
    return 'ETA: $time';
  }

  @override
  String get phone => 'Telefon';

  @override
  String get cancelSync => 'Otkaži sinkronizaciju';

  @override
  String get cancelSyncMessage => 'Podatci koji su već preuzeti će biti spremljeni. Možete nastaviti kasnije.';

  @override
  String get syncCancelled => 'Sinkronizacija otkazana';

  @override
  String get deleteProcessedFiles => 'Izbrisati obrađene datoteke';

  @override
  String get processedFilesDeleted => 'Obrađene datoteke obrisane';

  @override
  String get deviceNotResponding => 'Uređaj nije odgovorio. Molimo pokušajte ponovno.';

  @override
  String get sdCardProcessing => 'Obrada SD kartice';

  @override
  String sdCardProcessingMessage(int count) {
    return 'Obrada $count snimke(a). Datoteke će biti uklonjene sa SD kartice nakon toga.';
  }

  @override
  String get process => 'Obrada';

  @override
  String get processingFailed => 'Obrada neuspješna';

  @override
  String get downloadingFromSdCard => 'Preuzimanje sa SD kartice';

  @override
  String conversationsCreated(int count) {
    return '$count razgovora kreiran(o)';
  }

  @override
  String get internetRequired => 'Potreban internet';

  @override
  String get processAudio => 'Obrada zvuka';

  @override
  String get start => 'Početak';

  @override
  String get noRecordings => 'Nema snimki';

  @override
  String get audioFromOmiWillAppearHere => 'Zvuk sa vašeg Omi uređaja će se pojaviti ovdje';

  @override
  String get deleteProcessed => 'Izbrisati obrađene';

  @override
  String get tryDifferentFilter => 'Pokušajte drugi filter';

  @override
  String get recordings => 'Snimke';

  @override
  String get enableRemindersAccess =>
      'Molimo omogućite pristup podsjetnicima u postavkama da koristite Apple podsjetnika';

  @override
  String todayAtTime(String time) {
    return 'Danas u $time';
  }

  @override
  String yesterdayAtTime(String time) {
    return 'Jučer u $time';
  }

  @override
  String get lessThanAMinute => 'Manje od minute';

  @override
  String estimatedMinutes(int count) {
    return '~$count minut(a)';
  }

  @override
  String estimatedHours(int count) {
    return '~$count sat(a)';
  }

  @override
  String estimatedTimeRemaining(String time) {
    return 'Procijenjeno: $time preostaje';
  }

  @override
  String get summarizingConversation => 'Sažimanje razgovora…\nOvo može potrajati nekoliko sekundi';

  @override
  String get resummarizingConversation => 'Ponovno sažimanje razgovora…\nOvo može potrajati nekoliko sekundi';

  @override
  String get nothingInterestingRetry => 'Ništa zanimljivo pronađeno,\nželite li pokušati ponovno?';

  @override
  String get noSummaryForConversation => 'Sažetak nije dostupan\nza ovaj razgovor.';

  @override
  String get unknownLocation => 'Nepoznata lokacija';

  @override
  String get couldNotLoadMap => 'Nije se mogla učitati mapa';

  @override
  String get triggerConversationIntegration => 'Pokrenite integraciju kreiranja razgovora';

  @override
  String get webhookUrlNotSet => 'URL webhook-a nije postavljen';

  @override
  String get setWebhookUrlInSettings => 'Molimo postavite URL webhook-a u postavke razvoja da koristite ovu značajku.';

  @override
  String get sendWebUrl => 'Pošalji web URL';

  @override
  String get sendTranscript => 'Pošalji transkripciju';

  @override
  String get sendSummary => 'Pošalji sažetak';

  @override
  String get debugModeDetected => 'Detektiran način rada za otklanjanje grešaka';

  @override
  String get performanceReduced => 'Performanse smanjene 5-10 puta. Koristite način rada za izdavanje.';

  @override
  String autoClosingInSeconds(int seconds) {
    return 'Automatsko zatvaranje za ${seconds}s';
  }

  @override
  String get modelRequired => 'Potreban model';

  @override
  String get downloadWhisperModel => 'Molimo preuzmite Whisper model prije spremanja.';

  @override
  String get deviceNotCompatible => 'Uređaj nije kompatibilan';

  @override
  String get deviceRequirements => 'Vaš uređaj ne zadovoljava zahtjeve za transkripciju na uređaju.';

  @override
  String get willLikelyCrash => 'Omogućavanje ovoga vjerojatno će uzrokovati pad ili zamrzavanje aplikacije.';

  @override
  String get transcriptionSlowerLessAccurate => 'Transkripcija će biti značajno sporija i manje točna.';

  @override
  String get proceedAnyway => 'Nastavi svejedno';

  @override
  String get olderDeviceDetected => 'Detektiran stariji uređaj';

  @override
  String get onDeviceSlower => 'Transkripcija na uređaju može biti sporija na ovom uređaju.';

  @override
  String get batteryUsageHigher => 'Potrošnja baterije bit će veća nego u transkripciji na oblaku.';

  @override
  String get considerOmiCloud => 'Razmotriti korištenje Omi Cloud-a za bolje performanse.';

  @override
  String get highResourceUsage => 'Visoka potrošnja resursa';

  @override
  String get onDeviceIntensive => 'Transkripcija na uređaju je računski intenzivna.';

  @override
  String get batteryDrainIncrease => 'Istekovanje baterije će se značajno povećati.';

  @override
  String get deviceMayWarmUp => 'Uređaj može zagrijati se tijekom duže upotrebe.';

  @override
  String get speedAccuracyLower => 'Brzina i točnost mogu biti manje nego kod Cloud modela.';

  @override
  String get cloudProvider => 'Pružatelj usluga u oblaku';

  @override
  String get viewUsage => 'Prikaži upotrebu';

  @override
  String get localProcessingInfo => 'Zvuk se obrađuje lokalno. Radi bez veze, privatnije, ali koristi više baterije.';

  @override
  String get model => 'Model';

  @override
  String get performanceWarning => 'Upozorenje o performansama';

  @override
  String get largeModelWarning =>
      'Ovaj model je velik i može srušiti aplikaciju ili biti vrlo spora na mobilnim uređajima.\n\n\"small\" ili \"base\" se preporučuju.';

  @override
  String get usingNativeIosSpeech => 'Korištenje nativnog iOS prepoznavanja govora';

  @override
  String get noModelDownloadRequired => 'Koristit će se motor govora vašeg uređaja. Preuzimanje modela nije potrebno.';

  @override
  String get modelReady => 'Model je spreman';

  @override
  String get redownload => 'Ponovno preuzmi';

  @override
  String get doNotCloseApp => 'Molimo ne zatvarajte aplikaciju.';

  @override
  String get downloading => 'Preuzimanje…';

  @override
  String get downloadModel => 'Preuzmi model';

  @override
  String estimatedSize(String size) {
    return 'Procijenjana veličina: ~$size MB';
  }

  @override
  String availableSpace(String space) {
    return 'Dostupno prostora: $space';
  }

  @override
  String get notEnoughSpace => 'Upozorenje: Nema dovoljno prostora!';

  @override
  String get download => 'Preuzmi';

  @override
  String downloadError(String error) {
    return 'Greška preuzimanja: $error';
  }

  @override
  String get cancelled => 'Otkazano';

  @override
  String get deviceNotCompatibleTitle => 'Uređaj nije kompatibilan';

  @override
  String get deviceNotMeetRequirements => 'Vaš uređaj ne zadovoljava zahtjeve za transkripciju na uređaju.';

  @override
  String get transcriptionSlowerOnDevice => 'Transkripcija na uređaju može biti sporija na ovom uređaju.';

  @override
  String get computationallyIntensive => 'Transkripcija na uređaju je računski intenzivna.';

  @override
  String get batteryDrainSignificantly => 'Istekovanje baterije će se značajno povećati.';

  @override
  String get audioProcessedLocally => 'Zvuk se obrađuje lokalno. Radi bez veze, privatnije, ali koristi više baterije.';

  @override
  String get languageLabel => 'Jezik';

  @override
  String get modelLabel => 'Model';

  @override
  String get modelTooLargeWarning =>
      'Ovaj model je velik i može srušiti aplikaciju ili biti vrlo spora na mobilnim uređajima.\n\n\"small\" ili \"base\" se preporučuju.';

  @override
  String get nativeEngineNoDownload => 'Koristit će se motor govora vašeg uređaja. Preuzimanje modela nije potrebno.';

  @override
  String modelReadyWithName(String model) {
    return 'Model je spreman ($model)';
  }

  @override
  String get reDownload => 'Ponovno preuzmi';

  @override
  String downloadingModelProgress(String model, String received, String total) {
    return 'Preuzimanje $model: $received / $total MB';
  }

  @override
  String preparingModel(String model) {
    return 'Pripremanje $model…';
  }

  @override
  String downloadErrorWithMessage(String error) {
    return 'Greška preuzimanja: $error';
  }

  @override
  String estimatedSizeWithValue(String size) {
    return 'Procijenjana veličina: ~$size MB';
  }

  @override
  String availableSpaceWithValue(String space) {
    return 'Dostupno prostora: $space';
  }

  @override
  String get omiTranscriptionOptimized =>
      'Omi transkripcija uživo izrađena je za razgovore u stvarnom vremenu i označava tko je što rekao.';

  @override
  String get reset => 'Resetiraj';

  @override
  String get useTemplateFrom => 'Koristi predložak od';

  @override
  String get selectProviderTemplate => 'Odaberite predložak pružatelja…';

  @override
  String get quicklyPopulateResponse => 'Brzo popunite sa poznatim formatom odgovora pružatelja';

  @override
  String get quicklyPopulateRequest => 'Brzo popunite sa poznatim formatom zahtjeva pružatelja';

  @override
  String get invalidJsonError => 'Neispravan JSON';

  @override
  String downloadModelWithName(String model) {
    return 'Preuzmi model ($model)';
  }

  @override
  String modelNameWithFile(String model) {
    return 'Model: $model';
  }

  @override
  String get device => 'Uređaj';

  @override
  String get chatAssistantsTitle => 'Asistenti za razgovor';

  @override
  String get permissionReadConversations => 'Čitaj razgovore';

  @override
  String get permissionReadMemories => 'Čitaj uspomene';

  @override
  String get permissionReadTasks => 'Čitaj zadatke';

  @override
  String get permissionCreateConversations => 'Kreiraj razgovore';

  @override
  String get permissionCreateMemories => 'Kreiraj uspomene';

  @override
  String get permissionTypeAccess => 'Pristup';

  @override
  String get permissionTypeCreate => 'Kreiraj';

  @override
  String get permissionTypeTrigger => 'Pokrenuti';

  @override
  String get permissionDescReadConversations => 'Ova aplikacija može pristupiti vašim razgovorima.';

  @override
  String get permissionDescReadMemories => 'Ova aplikacija može pristupiti vašim uspomenama.';

  @override
  String get permissionDescReadTasks => 'Ova aplikacija može pristupiti vašim zadacima.';

  @override
  String get permissionDescCreateConversations => 'Ova aplikacija može kreirati nove razgovore.';

  @override
  String get permissionDescCreateMemories => 'Ova aplikacija može kreirati nove uspomene.';

  @override
  String get realtimeListening => 'Slušanje u realnom vremenu';

  @override
  String get setupCompleted => 'Dovršeno';

  @override
  String get pleaseSelectRating => 'Molimo odaberite ocjenu';

  @override
  String get writeReviewOptional => 'Napišite recenziju (opciono)';

  @override
  String get setupQuestionsIntro => 'Pomoći nam poboljšati Omi odgovarajući na nekoliko pitanja. 🫶 💜';

  @override
  String get setupQuestionProfession => '1. Što radite?';

  @override
  String get setupQuestionUsage => '2. Gdje planirate koristiti svoj Omi?';

  @override
  String get setupQuestionAge => '3. Koji je vaš raspon godina?';

  @override
  String get setupAnswerAllQuestions => 'Niste odgovorili na sva pitanja! 🥺';

  @override
  String get setupSkipHelp => 'Preskoči, ne želim pomoći :C';

  @override
  String get professionEntrepreneur => 'Poduzetnik';

  @override
  String get professionSoftwareEngineer => 'Softverski inženjer';

  @override
  String get professionProductManager => 'Upravitelj proizvoda';

  @override
  String get professionExecutive => 'Izvršitelj';

  @override
  String get professionSales => 'Prodaja';

  @override
  String get professionStudent => 'Student';

  @override
  String get usageAtWork => 'Na radu';

  @override
  String get usageIrlEvents => 'IRL događaji';

  @override
  String get usageOnline => 'Online';

  @override
  String get usageSocialSettings => 'U društvenim okruženjima';

  @override
  String get usageEverywhere => 'Svugdje';

  @override
  String get customBackendUrlTitle => 'Prilagođeni URL pozadinskog sustava';

  @override
  String get backendUrlLabel => 'URL pozadinskog sustava';

  @override
  String get saveUrlButton => 'Spremi URL';

  @override
  String get enterBackendUrlError => 'Molimo unesite URL pozadinskog sustava';

  @override
  String get urlMustEndWithSlashError => 'URL mora završiti sa \"/\"';

  @override
  String get invalidUrlError => 'Molimo unesite valjani URL';

  @override
  String get backendUrlSavedSuccess => 'URL pozadinskog sustava je uspješno spremljen!';

  @override
  String get signInTitle => 'Prijava';

  @override
  String get signInButton => 'Prijava';

  @override
  String get enterEmailError => 'Molimo unesite vašu e-poštu';

  @override
  String get invalidEmailError => 'Molimo unesite valjanu e-poštu';

  @override
  String get enterPasswordError => 'Molimo unesite vašu lozinku';

  @override
  String get passwordMinLengthError => 'Lozinka mora biti najmanje 8 znakova duga';

  @override
  String get signInSuccess => 'Prijava je uspješna!';

  @override
  String get alreadyHaveAccountLogin => 'Već imate račun? Prijavite se';

  @override
  String get emailLabel => 'E-pošta';

  @override
  String get passwordLabel => 'Lozinka';

  @override
  String get createAccountTitle => 'Kreiraj račun';

  @override
  String get nameLabel => 'Ime';

  @override
  String get repeatPasswordLabel => 'Ponovite lozinku';

  @override
  String get signUpButton => 'Registracija';

  @override
  String get enterNameError => 'Molimo unesite vaše ime';

  @override
  String get passwordsDoNotMatch => 'Lozinke se ne poklapaju';

  @override
  String get signUpSuccess => 'Registracija je uspješna!';

  @override
  String get loadingKnowledgeGraph => 'Učitavanje grafa znanja…';

  @override
  String get noKnowledgeGraphYet => 'Nema grafa znanja još';

  @override
  String get buildingKnowledgeGraphFromMemories => 'Gradnja vašeg grafa znanja iz uspomena…';

  @override
  String get knowledgeGraphWillBuildAutomatically =>
      'Vaš graf znanja će se automatski graditi kako kreirate nove uspomene.';

  @override
  String get buildGraphButton => 'Gradi graf';

  @override
  String get checkOutMyMemoryGraph => 'Pogledajte moj graf uspomena!';

  @override
  String get getButton => 'Preuzmi';

  @override
  String openingApp(String appName) {
    return 'Otvaranje $appName…';
  }

  @override
  String get writeSomething => 'Napišite nešto';

  @override
  String get submitReply => 'Pošalji odgovor';

  @override
  String get editYourReply => 'Uredite svoj odgovor';

  @override
  String get replyToReview => 'Odgovori na recenziju';

  @override
  String get rateAndReviewThisApp => 'Ocijenite i pregledajte ovu aplikaciju';

  @override
  String get noChangesInReview => 'Nema promjena u recenziji za ažuriranje.';

  @override
  String get cantRateWithoutInternet => 'Nije moguće ocijeniti aplikaciju bez internetske veze.';

  @override
  String get appAnalytics => 'Analitika aplikacije';

  @override
  String get learnMoreLink => 'saznajte više';

  @override
  String get moneyEarned => 'Zaradjena sredstva';

  @override
  String get writeYourReply => 'Napišite svoj odgovor…';

  @override
  String get replySentSuccessfully => 'Odgovor je uspješno poslan';

  @override
  String failedToSendReply(String error) {
    return 'Neuspješno slanje odgovora: $error';
  }

  @override
  String get send => 'Pošalji';

  @override
  String starFilter(int count) {
    return '$count zvijezda';
  }

  @override
  String get noReviewsFound => 'Nema pronađenih recenzija';

  @override
  String get editReply => 'Uredi odgovor';

  @override
  String get reply => 'Odgovori';

  @override
  String starFilterLabel(int count) {
    return '$count zvijezda';
  }

  @override
  String get sharePublicLink => 'Dijeli javnu vezu';

  @override
  String get connectedKnowledgeData => 'Povezani podaci znanja';

  @override
  String get enterName => 'Unesite ime';

  @override
  String get goal => 'CILJ';

  @override
  String get tapToTrackThisGoal => 'Tapnite da pratite ovaj cilj';

  @override
  String get tapToSetAGoal => 'Tapnite da postavite cilj';

  @override
  String get processedConversations => 'Obrađeni razgovori';

  @override
  String get updatedConversations => 'Ažurirani razgovori';

  @override
  String get newConversations => 'Novi razgovori';

  @override
  String get summaryTemplate => 'Predložak sažetka';

  @override
  String get suggestedTemplates => 'Prijedloženi predlošci';

  @override
  String get otherTemplates => 'Ostali predlošci';

  @override
  String get availableTemplates => 'Dostupni predlošci';

  @override
  String get getCreative => 'Budite kreativni';

  @override
  String get defaultLabel => 'Zadano';

  @override
  String get lastUsedLabel => 'Zadnje korišteno';

  @override
  String get setDefaultApp => 'Postavi zadanu aplikaciju';

  @override
  String setDefaultAppContent(String appName) {
    return 'Postavi $appName kao zadanu aplikaciju za sažimanje?\n\nOva aplikacija će biti automatski korištena za sve budućne sažetke razgovora.';
  }

  @override
  String get setDefaultButton => 'Postavi zadanu';

  @override
  String setAsDefaultSuccess(String appName) {
    return '$appName postavljen kao zadana aplikacija za sažimanje';
  }

  @override
  String get createCustomTemplate => 'Kreiraj prilagođeni predložak';

  @override
  String get allTemplates => 'Svi predlošci';

  @override
  String failedToInstallApp(String appName) {
    return 'Neuspješna instalacija $appName. Molimo pokušajte ponovno.';
  }

  @override
  String errorInstallingApp(String appName, String error) {
    return 'Greška pri instalaciji $appName: $error';
  }

  @override
  String tagSpeaker(int speakerId) {
    return 'Označi govornika $speakerId';
  }

  @override
  String get personNameAlreadyExists => 'Osoba s tim imenom već postoji.';

  @override
  String get selectYouFromList => 'Da označite sebe, molimo odaberite \"Vi\" sa popisa.';

  @override
  String get enterPersonsName => 'Unesite ime osobe';

  @override
  String get addPerson => 'Dodaj osobu';

  @override
  String tagOtherSegmentsFromSpeaker(int selected, int total) {
    return 'Označi druge segmente od ovog govornika ($selected/$total)';
  }

  @override
  String get tagOtherSegments => 'Označi druge segmente';

  @override
  String get managePeople => 'Upravljajte ljudima';

  @override
  String get shareViaSms => 'Dijeli putem SMS-a';

  @override
  String get selectContactsToShareSummary => 'Odaberite kontakte sa kojima ćete podijeliti sažetak razgovora';

  @override
  String get searchContactsHint => 'Pretraživanje kontakata';

  @override
  String contactsSelectedCount(int count) {
    return '$count odabrano';
  }

  @override
  String get clearAllSelection => 'Očisti sve';

  @override
  String get selectContactsToShare => 'Odaberite kontakte za dijeljenje';

  @override
  String shareWithContactCount(int count) {
    return 'Dijeli sa $count kontaktom';
  }

  @override
  String shareWithContactsCount(int count) {
    return 'Dijeli sa $count kontakata';
  }

  @override
  String get contactsPermissionRequired => 'Potrebna dozvola za kontakte';

  @override
  String get contactsPermissionRequiredForSms => 'Dozvola za kontakte je potrebna za dijeljenje putem SMS-a';

  @override
  String get grantContactsPermissionForSms => 'Molimo dodijelite dozvolu za kontakte za dijeljenje putem SMS-a';

  @override
  String get noContactsWithPhoneNumbers => 'Nema pronađenih kontakata sa brojevima telefona';

  @override
  String get noContactsMatchSearch => 'Nema kontakata koji se poklapaju sa vašom pretragom';

  @override
  String get failedToLoadContacts => 'Neuspješno učitavanje kontakata';

  @override
  String get failedToPrepareConversationForSharing =>
      'Neuspješno pripremanje razgovora za dijeljenje. Molimo pokušajte ponovno.';

  @override
  String get couldNotOpenSmsApp => 'Nije se mogla otvoriti aplikacija za SMS. Molimo pokušajte ponovno.';

  @override
  String heresWhatWeDiscussed(String link) {
    return 'Evo o čemu smo razgovarali: $link';
  }

  @override
  String itemCopiedToClipboard(String item) {
    return '$item kopiran u međumemoriju';
  }

  @override
  String connectingToDeviceName(String deviceName) {
    return 'Povezivanje sa $deviceName';
  }

  @override
  String connectToDeviceName(String deviceName) {
    return 'Povežite se na $deviceName';
  }

  @override
  String get recordingDetails => 'Detalji snimke';

  @override
  String get storageLocationSdCard => 'SD kartica';

  @override
  String get storageLocationLimitlessPendant => 'Limitless privjesak';

  @override
  String get storageLocationPhone => 'Telefon';

  @override
  String get storageLocationPhoneMemory => 'Telefon (memorija)';

  @override
  String storedOnDevice(String deviceName) {
    return 'Spremljeno na $deviceName';
  }

  @override
  String get transferring => 'Prijenos…';

  @override
  String get transferRequired => 'Potreban prijenos';

  @override
  String get downloadingAudioFromSdCard => 'Preuzimanje zvuka sa SD kartice vašeg uređaja';

  @override
  String get transferRequiredDescription =>
      'Ova snimka je spremljena na SD kartici vašeg uređaja. Prenesite je na telefon kako biste je reproducirali ili podijelili.';

  @override
  String get cancelTransfer => 'Otkaži prijenos';

  @override
  String get transferToPhone => 'Prijenos na telefon';

  @override
  String get privateAndSecureOnDevice => 'Spremljeno na ovom telefonu';

  @override
  String get recordingInfo => 'Informacije o snimanju';

  @override
  String get transferInProgress => 'Prijenos u tijeku…';

  @override
  String get shareRecording => 'Dijeli Snimku';

  @override
  String get deleteRecordingConfirmation => 'Ovo se ne može poništiti.';

  @override
  String get recordingIdLabel => 'ID Snimke';

  @override
  String get dateTimeLabel => 'Datum i Vrijeme';

  @override
  String get durationLabel => 'Trajanje';

  @override
  String get audioFormatLabel => 'Format Zvuka';

  @override
  String get storageLocationLabel => 'Lokacija Pohrane';

  @override
  String get estimatedSizeLabel => 'Procijenjena Veličina';

  @override
  String get deviceModelLabel => 'Model Uređaja';

  @override
  String get deviceIdLabel => 'ID Uređaja';

  @override
  String get statusLabel => 'Status';

  @override
  String get statusProcessed => 'Obrađeno';

  @override
  String get statusUnprocessed => 'Neobrađeno';

  @override
  String get transferCompleteMessage => 'Prijenos je završen! Sada možete reproducirati ovu snimku.';

  @override
  String transferFailedMessage(String error) {
    return 'Prijenos nije uspio: $error';
  }

  @override
  String get transferCancelled => 'Prijenos je otkazan';

  @override
  String get bluetoothSyncEnabled => 'Bluetooth Sinhronizacija Omogućena';

  @override
  String get bluetooth => 'Bluetooth';

  @override
  String get bleSpeed => '~30 KB/s putem BLE';

  @override
  String get bluetoothMethodDescription =>
      'Koristi standardnu vezu Bluetooth Low Energy. Sporije, ali ne utječe na vašu WiFi vezu.';

  @override
  String get selected => 'Odabrano';

  @override
  String get selectOption => 'Odaberi';

  @override
  String get lowBatteryAlertTitle => 'Upozorenje o Niskoj Bateriji';

  @override
  String lowBatteryAlertBody(int level) {
    return 'Vaša baterija je na $level%. Vrijeme je za punjenje! 🔋';
  }

  @override
  String get batteryFullyChargedTitle => 'Omi je potpuno napunjen';

  @override
  String get batteryFullyChargedBody => 'Vaš Omi uređaj je potpuno napunjen. Možete ga iskopčati!';

  @override
  String get deviceDisconnectedNotificationTitle => 'Vaš Omi Uređaj Je Odspoj';

  @override
  String get deviceDisconnectedNotificationBody =>
      'Molim vas da se ponovno povežete da biste nastavili koristiti vaš Omi.';

  @override
  String get firmwareUpdateAvailable => 'Dostupna Je Ažuriranja Firmwarea';

  @override
  String firmwareUpdateAvailableDescription(String version) {
    return 'Novo ažuriranje firmwarea ($version) je dostupno za vaš Omi uređaj. Želite li ažurirati sada?';
  }

  @override
  String get later => 'Kasnije';

  @override
  String get appDeletedSuccessfully => 'Aplikacija je uspješno obrisana';

  @override
  String get appDeleteFailed => 'Brisanje aplikacije nije uspjelo. Molim vas pokušajte kasnije.';

  @override
  String get appVisibilityChangedSuccessfully =>
      'Vidljivost aplikacije je uspješno promijenjena. Mogu biti potrebne nekoliko minuta da se reflektira.';

  @override
  String get errorActivatingAppIntegration =>
      'Greška pri aktiviranju aplikacije. Ako je to integracyjska aplikacija, provjerite je li postav dovršen.';

  @override
  String get errorUpdatingAppStatus => 'Došlo je do greške pri ažuriranju statusa aplikacije.';

  @override
  String get calculatingETA => 'Izračunavanje…';

  @override
  String aboutMinutesRemaining(int minutes) {
    return 'Otprilike $minutes minuta preostalo';
  }

  @override
  String get aboutAMinuteRemaining => 'Otprilike minutu preostalo';

  @override
  String get almostDone => 'Gotovo je…';

  @override
  String get omiSays => 'Omi kaže';

  @override
  String get analyzingYourData => 'Analiziranje tvojih podataka…';

  @override
  String migratingToProtection(String level) {
    return 'Migracija na $level zaštitu…';
  }

  @override
  String get noDataToMigrateFinalizing => 'Nema podataka za migraciju. Završavanje…';

  @override
  String migratingItemsProgress(String itemType, int percentage) {
    return 'Migracija $itemType… $percentage%';
  }

  @override
  String get allObjectsMigratedFinalizing => 'Svi objekti su migrirani. Završavanje…';

  @override
  String get migrationErrorOccurred => 'Došlo je do greške tijekom migracije. Molim vas pokušajte ponovno.';

  @override
  String get migrationComplete => 'Migracija je završena!';

  @override
  String dataProtectedWithSettings(String level) {
    return 'Tvoji podaci su sada zaštićeni novim $level postavama.';
  }

  @override
  String get chatsLowercase => 'razgovori';

  @override
  String get dataLowercase => 'podaci';

  @override
  String get fallNotificationTitle => 'Autš';

  @override
  String get fallNotificationBody => 'Jeste li pali?';

  @override
  String get importantConversationTitle => 'Važan Razgovor';

  @override
  String get importantConversationBody =>
      'Upravo ste imali važan razgovor. Dodirnite da biste podijelili sažetak s drugima.';

  @override
  String get templateName => 'Naziv Predloška';

  @override
  String get templateNameHint => 'npr. Ekstraktor zadataka sa sastanka';

  @override
  String get nameMustBeAtLeast3Characters => 'Naziv mora biti najmanje 3 znaka';

  @override
  String get conversationPromptHint =>
      'npr. Izdvojite zadatke, donesene odluke i ključne zaključke iz priloženog razgovora.';

  @override
  String get pleaseEnterAppPrompt => 'Molim vas unesite promptu za vašu aplikaciju';

  @override
  String get promptMustBeAtLeast10Characters => 'Promptu mora biti najmanje 10 znakova';

  @override
  String get anyoneCanDiscoverTemplate => 'Bilo tko može otkriti vaš predložak';

  @override
  String get onlyYouCanUseTemplate => 'Samo vi možete koristiti ovaj predložak';

  @override
  String get generatingDescription => 'Generiranje opisa…';

  @override
  String get creatingAppIcon => 'Stvaranje ikone aplikacije…';

  @override
  String get installingApp => 'Instalacija aplikacije…';

  @override
  String get appCreatedAndInstalled => 'Aplikacija je stvorena i instalirana!';

  @override
  String get appCreatedSuccessfully => 'Aplikacija je uspješno stvorena!';

  @override
  String get failedToCreateApp => 'Stvaranje aplikacije nije uspjelo. Molim vas pokušajte ponovno.';

  @override
  String get addAppSelectCoreCapability =>
      'Molim vas odaberite još jednu osnovnu mogućnost za vašu aplikaciju da biste nastavili';

  @override
  String get addAppSelectPaymentPlan => 'Molim vas odaberite plan plaćanja i unesite cijenu za vašu aplikaciju';

  @override
  String get addAppSelectCapability => 'Molim vas odaberite najmanje jednu mogućnost za vašu aplikaciju';

  @override
  String get addAppSelectLogo => 'Molim vas odaberite logo za vašu aplikaciju';

  @override
  String get addAppEnterChatPrompt => 'Molim vas unesite chat prompt za vašu aplikaciju';

  @override
  String get addAppEnterConversationPrompt => 'Molim vas unesite conversation prompt za vašu aplikaciju';

  @override
  String get addAppSelectTriggerEvent => 'Molim vas odaberite trigger event za vašu aplikaciju';

  @override
  String get addAppEnterWebhookUrl => 'Molim vas unesite webhook URL za vašu aplikaciju';

  @override
  String get addAppSelectCategory => 'Molim vas odaberite kategoriju za vašu aplikaciju';

  @override
  String get addAppFillRequiredFields => 'Molim vas ispunite sve obavezna polja ispravno';

  @override
  String get addAppUpdatedSuccess => 'Aplikacija je uspješno ažurirana 🚀';

  @override
  String get addAppUpdateFailed => 'Ažuriranje aplikacije nije uspjelo. Molim vas pokušajte kasnije';

  @override
  String get addAppSubmittedSuccess => 'Aplikacija je uspješno poslana 🚀';

  @override
  String addAppErrorOpeningFilePicker(String message) {
    return 'Greška pri otvaranju biraču datoteka: $message';
  }

  @override
  String addAppErrorSelectingImage(String error) {
    return 'Greška pri odabiru slike: $error';
  }

  @override
  String get addAppPhotosPermissionDenied =>
      'Dozvola za fotografije odbijena. Molim vas dopustite pristup fotografijama za odabir slike';

  @override
  String get addAppErrorSelectingImageRetry => 'Greška pri odabiru slike. Molim vas pokušajte ponovno.';

  @override
  String addAppErrorSelectingThumbnail(String error) {
    return 'Greška pri odabiru minijature: $error';
  }

  @override
  String get addAppErrorSelectingThumbnailRetry => 'Greška pri odabiru minijature. Molim vas pokušajte ponovno.';

  @override
  String get addAppCapabilityConflictWithPersona => 'Ostale mogućnosti se ne mogu odabrati sa Persona';

  @override
  String get addAppPersonaConflictWithCapabilities => 'Persona se ne može odabrati sa ostalim mogućnostima';

  @override
  String get paymentFailedToFetchCountries => 'Dohvaćanje podržanih zemalja nije uspjelo. Molim vas pokušajte kasnije.';

  @override
  String get paymentFailedToSetDefault =>
      'Postavljanje zadane metode plaćanja nije uspjelo. Molim vas pokušajte kasnije.';

  @override
  String get paymentFailedToSavePaypal => 'Spremanje PayPal podataka nije uspjelo. Molim vas pokušajte kasnije.';

  @override
  String get paypalEmailHint => 'nik@example.com';

  @override
  String get paypalMeLinkHint => 'paypal.me/nik';

  @override
  String get paymentMethodStripe => 'Stripe';

  @override
  String get paymentMethodPayPal => 'PayPal';

  @override
  String get paymentStatusActive => 'Aktivno';

  @override
  String get paymentStatusConnected => 'Povezano';

  @override
  String get paymentStatusNotConnected => 'Nije Povezano';

  @override
  String get paymentAppCost => 'Cijena Aplikacije';

  @override
  String get paymentEnterValidAmount => 'Molim vas unesite valjanu količinu';

  @override
  String get paymentEnterAmountGreaterThanZero => 'Molim vas unesite količinu veću od 0';

  @override
  String get paymentPlan => 'Plan Plaćanja';

  @override
  String get paymentNoneSelected => 'Ništa Nije Odabrano';

  @override
  String get aiGenPleaseEnterDescription => 'Molim vas unesite opis za vašu aplikaciju';

  @override
  String get aiGenCreatingAppIcon => 'Stvaranje ikone aplikacije…';

  @override
  String aiGenErrorOccurredWithDetails(String message) {
    return 'Došlo je do greške: $message';
  }

  @override
  String get aiGenAppCreatedSuccessfully => 'Aplikacija je uspješno stvorena!';

  @override
  String get aiGenFailedToCreateApp => 'Stvaranje aplikacije nije uspjelo';

  @override
  String get aiGenErrorWhileCreatingApp => 'Došlo je do greške pri stvaranju aplikacije';

  @override
  String get aiGenFailedToGenerateApp => 'Generiranje aplikacije nije uspjelo. Molim vas pokušajte ponovno.';

  @override
  String get aiGenFailedToRegenerateIcon => 'Regeneriranje ikone nije uspjelo';

  @override
  String get aiGenPleaseGenerateAppFirst => 'Molim vas prvo generirajte aplikaciju';

  @override
  String get nextButton => 'Dalje';

  @override
  String get connectOmiDevice => 'Povežite Omi Uređaj';

  @override
  String planSwitchingDescriptionWithTitle(String title) {
    return 'Prebacujete svoj Unlimited Plan na $title.';
  }

  @override
  String get planUpgradeScheduledMessage =>
      'Ažuriranje je zakazano! Vaš mjesečni plan se nastavlja do kraja vašeg razdoblja naplate, zatim se automatski prebacuje na godišnji.';

  @override
  String get couldNotSchedulePlanChange => 'Zakazivanje promjene plana nije uspjelo. Molim vas pokušajte ponovno.';

  @override
  String get subscriptionReactivatedDefault =>
      'Vaša pretplata je reaktivirana! Nema naplate sada - bit ćete naplaćeni na kraju vašeg trenutnog razdoblja.';

  @override
  String get subscriptionSuccessfulCharged => 'Pretplata je uspješna! Naplaćeni ste za novo razdoblje naplate.';

  @override
  String get couldNotProcessSubscription => 'Obrada pretplate nije uspjela. Molim vas pokušajte ponovno.';

  @override
  String get couldNotLaunchUpgradePage => 'Pokretanje stranice ažuriranja nije uspjelo. Molim vas pokušajte ponovno.';

  @override
  String get transcriptionJsonPlaceholder => 'Zalijepite vašu JSON konfiguraciju ovdje…';

  @override
  String get transcriptionSourceOmi => 'Omi';

  @override
  String get pricePlaceholder => '0.00';

  @override
  String importErrorOpeningFilePicker(String message) {
    return 'Greška pri otvaranju biraču datoteka: $message';
  }

  @override
  String importErrorGeneric(String error) {
    return 'Greška: $error';
  }

  @override
  String get mergeConversationsSuccessTitle => 'Razgovori su Uspješno Spojeni';

  @override
  String mergeConversationsSuccessBody(int count) {
    return '$count razgovora je uspješno spojeno';
  }

  @override
  String get actionItemReminderTitle => 'Omi Podsjetnik';

  @override
  String deviceDisconnectedTitle(String deviceName) {
    return '$deviceName Odspoj';
  }

  @override
  String deviceDisconnectedBody(String deviceName) {
    return 'Molim vas ponovno se povežite da biste nastavili koristiti vaš $deviceName.';
  }

  @override
  String get onboardingSignIn => 'Prijava';

  @override
  String get onboardingYourName => 'Vaše Ime';

  @override
  String get onboardingLanguage => 'Jezik';

  @override
  String get onboardingPermissions => 'Dozvole';

  @override
  String get onboardingComplete => 'Dovršeno';

  @override
  String get onboardingWelcomeToOmi => 'Dobrodošli na Omi';

  @override
  String get onboardingTellUsAboutYourself => 'Recite nam nešto o sebi';

  @override
  String get onboardingYoureAllSet => 'Sve je spremno';

  @override
  String get searchTranscriptOrSummary => 'Pretražite transkripciju ili sažetak';

  @override
  String get appNotAvailable => 'Ups! Čini se da aplikacija koju tražite nije dostupna.';

  @override
  String get failedToConnectTodoist => 'Povezivanje na Todoist nije uspjelo';

  @override
  String get failedToConnectAsana => 'Povezivanje na Asana nije uspjelo';

  @override
  String get failedToConnectGoogleTasks => 'Povezivanje na Google Tasks nije uspjelo';

  @override
  String get failedToConnectClickUp => 'Povezivanje na ClickUp nije uspjelo';

  @override
  String failedToConnectServiceWithError(String serviceName, String error) {
    return 'Povezivanje na $serviceName nije uspjelo: $error';
  }

  @override
  String get successfullyConnectedTodoist => 'Uspješno ste se povezali na Todoist!';

  @override
  String get failedToConnectTodoistRetry => 'Povezivanje na Todoist nije uspjelo. Molim vas pokušajte ponovno.';

  @override
  String get successfullyConnectedAsana => 'Uspješno ste se povezali na Asana!';

  @override
  String get failedToConnectAsanaRetry => 'Povezivanje na Asana nije uspjelo. Molim vas pokušajte ponovno.';

  @override
  String get successfullyConnectedGoogleTasks => 'Uspješno ste se povezali na Google Tasks!';

  @override
  String get failedToConnectGoogleTasksRetry =>
      'Povezivanje na Google Tasks nije uspjelo. Molim vas pokušajte ponovno.';

  @override
  String get successfullyConnectedClickUp => 'Uspješno ste se povezali na ClickUp!';

  @override
  String get failedToConnectClickUpRetry => 'Povezivanje na ClickUp nije uspjelo. Molim vas pokušajte ponovno.';

  @override
  String get successfullyConnectedNotion => 'Uspješno ste se povezali na Notion!';

  @override
  String get failedToRefreshNotionStatus => 'Osvježavanje statusa Notion veze nije uspjelo.';

  @override
  String get successfullyConnectedGoogle => 'Uspješno ste se povezali na Google!';

  @override
  String get failedToRefreshGoogleStatus => 'Osvježavanje statusa Google veze nije uspjelo.';

  @override
  String get successfullyConnectedWhoop => 'Uspješno ste se povezali na Whoop!';

  @override
  String get failedToRefreshWhoopStatus => 'Osvježavanje statusa Whoop veze nije uspjelo.';

  @override
  String get successfullyConnectedGitHub => 'Uspješno ste se povezali na GitHub!';

  @override
  String get failedToRefreshGitHubStatus => 'Osvježavanje statusa GitHub veze nije uspjelo.';

  @override
  String get authFailedToSignInWithGoogle => 'Prijava s Google-om nije uspjela, molim vas pokušajte ponovno.';

  @override
  String get authenticationFailed => 'Autentifikacija nije uspjela. Molim vas pokušajte ponovno.';

  @override
  String get authFailedToSignInWithApple => 'Prijava s Apple-om nije uspjela, molim vas pokušajte ponovno.';

  @override
  String get authAppleSignInFailedUseGoogle =>
      'Prijava putem Applea nije uspjela. Pokušajte ponovno ili nastavite s Googleom.';

  @override
  String get authFailedToRetrieveToken => 'Dohvaćanje firebase tokena nije uspjelo, molim vas pokušajte ponovno.';

  @override
  String get authUnexpectedErrorFirebase =>
      'Neočekivana greška pri prijavi, Firebase greška, molim vas pokušajte ponovno.';

  @override
  String get authUnexpectedError => 'Neočekivana greška pri prijavi, molim vas pokušajte ponovno';

  @override
  String get accountSignInMethods => 'Načini prijave';

  @override
  String get accountAddSignInMethod => 'Dodaj način prijave';

  @override
  String get accountAddSignInMethodDetails =>
      'Dodajte način prijave na ovaj Omi račun. Vaš paket, snimke i integracije ostaju na ovom računu.';

  @override
  String get accountSignInConflictTitle => 'Ovaj način prijave povezan je s drugim računom';

  @override
  String get accountSignInConflictDetails =>
      'I dalje ste prijavljeni na ovaj račun. Svaki Omi račun zadržava svoj paket, snimke i integracije.';

  @override
  String get accountSignInMethodAdded => 'Način prijave dodan je';

  @override
  String get authFailedToLinkGoogle => 'Povezivanje s Google-om nije uspjelo, molim vas pokušajte ponovno.';

  @override
  String get authFailedToLinkApple => 'Povezivanje s Apple-om nije uspjelo, molim vas pokušajte ponovno.';

  @override
  String get onboardingBluetoothRequired => 'Dozvola za Bluetooth je obavezna za povezivanje s vašim uređajem.';

  @override
  String get onboardingBluetoothDeniedSystemPrefs =>
      'Dozvola za Bluetooth je odbijena. Molim vas dodijelite dozvolu u Sistemskim Postavama.';

  @override
  String onboardingBluetoothStatusCheckPrefs(String status) {
    return 'Status dozvole za Bluetooth: $status. Molim vas provjerite Sistemske Postavke.';
  }

  @override
  String onboardingFailedCheckBluetooth(String error) {
    return 'Provjera dozvole za Bluetooth nije uspjela: $error';
  }

  @override
  String get onboardingNotificationDeniedSystemPrefs =>
      'Dozvola za Notifikacije je odbijena. Molim vas dodijelite dozvolu u Sistemskim Postavama.';

  @override
  String get onboardingNotificationDeniedNotifications =>
      'Dozvola za Notifikacije je odbijena. Molim vas dodijelite dozvolu u Sistemskim Postavama > Notifikacije.';

  @override
  String onboardingNotificationStatusCheckPrefs(String status) {
    return 'Status dozvole za Notifikacije: $status. Molim vas provjerite Sistemske Postavke.';
  }

  @override
  String onboardingFailedCheckNotification(String error) {
    return 'Provjera dozvole za Notifikacije nije uspjela: $error';
  }

  @override
  String get onboardingLocationGrantInSettings =>
      'Molim vas dodijelite dozvolu za lokaciju u Postavke > Privatnost i Sigurnost > Usluge Lokacije';

  @override
  String get onboardingMicrophoneRequired => 'Dozvola za Mikrofon je obavezna za snimanje.';

  @override
  String get onboardingMicrophoneDenied =>
      'Dozvola za Mikrofon je odbijena. Molim vas dodijelite dozvolu u Sistemskim Postavama > Privatnost i Sigurnost > Mikrofon.';

  @override
  String onboardingMicrophoneStatusCheckPrefs(String status) {
    return 'Status dozvole za Mikrofon: $status. Molim vas provjerite Sistemske Postavke.';
  }

  @override
  String onboardingFailedCheckMicrophone(String error) {
    return 'Provjera dozvole za Mikrofon nije uspjela: $error';
  }

  @override
  String get onboardingScreenCaptureRequired => 'Dozvola za Snimanje Zaslona je obavezna za snimanje sustavnog zvuka.';

  @override
  String get onboardingScreenCaptureDenied =>
      'Dozvola za Snimanje Zaslona je odbijena. Molim vas dodijelite dozvolu u Sistemskim Postavama > Privatnost i Sigurnost > Snimanje Zaslona.';

  @override
  String onboardingScreenCaptureStatusCheckPrefs(String status) {
    return 'Status dozvole za Snimanje Zaslona: $status. Molim vas provjerite Sistemske Postavke.';
  }

  @override
  String onboardingFailedCheckScreenCapture(String error) {
    return 'Provjera dozvole za Snimanje Zaslona nije uspjela: $error';
  }

  @override
  String get onboardingAccessibilityRequired =>
      'Dozvola za Pristupačnost je obavezna za detektiranje susreta u pregledniku.';

  @override
  String onboardingAccessibilityStatusCheckPrefs(String status) {
    return 'Status dozvole za Pristupačnost: $status. Molim vas provjerite Sistemske Postavke.';
  }

  @override
  String onboardingFailedCheckAccessibility(String error) {
    return 'Provjera dozvole za Pristupačnost nije uspjela: $error';
  }

  @override
  String get msgCameraNotAvailable => 'Snimanje kamerom nije dostupno na ovoj platformi';

  @override
  String get msgCameraPermissionDenied => 'Dozvola za Kameru je odbijena. Molim vas dopustite pristup kameri';

  @override
  String msgCameraAccessError(String error) {
    return 'Greška pri pristupu kameri: $error';
  }

  @override
  String get msgPhotoError => 'Greška pri snimanju fotografije. Molim vas pokušajte ponovno.';

  @override
  String get msgMaxImagesLimit => 'Možete odabrati samo do 4 slike';

  @override
  String msgFilePickerError(String error) {
    return 'Greška pri otvaranju biraču datoteka: $error';
  }

  @override
  String msgSelectImagesError(String error) {
    return 'Greška pri odabiru slika: $error';
  }

  @override
  String get msgPhotosPermissionDenied =>
      'Dozvola za Fotografije je odbijena. Molim vas dopustite pristup fotografijama za odabir slika';

  @override
  String get msgSelectImagesGenericError => 'Greška pri odabiru slika. Molim vas pokušajte ponovno.';

  @override
  String get msgMaxFilesLimit => 'Možete odabrati samo do 4 datoteke';

  @override
  String msgSelectFilesError(String error) {
    return 'Greška pri odabiru datoteka: $error';
  }

  @override
  String get msgSelectFilesGenericError => 'Greška pri odabiru datoteka. Molim vas pokušajte ponovno.';

  @override
  String get msgUploadFileFailed => 'Učitavanje datoteke nije uspjelo, molim vas pokušajte kasnije';

  @override
  String get msgReadingMemories => 'Čitanje tvojih uspomena…';

  @override
  String get msgLearningMemories => 'Učenje iz tvojih uspomena…';

  @override
  String get msgUploadAttachedFileFailed => 'Učitavanje priložene datoteke nije uspjelo.';

  @override
  String captureRecordingError(String error) {
    return 'Greška tijekom snimanja: $error';
  }

  @override
  String captureRecordingStoppedDisplayIssue(String reason) {
    return 'Snimanje je zaustavljeno: $reason. Možda trebate ponovno povezati vanjske zaslone ili ponovno pokrenuti snimanje.';
  }

  @override
  String get captureMicrophonePermissionRequired => 'Dozvola za Mikrofon je obavezna';

  @override
  String get captureMicrophonePermissionInSystemPreferences => 'Dodijelite dozvolu za Mikrofon u Sistemskim Postavama';

  @override
  String get captureScreenRecordingPermissionRequired => 'Dozvola za Snimanje Zaslona je obavezna';

  @override
  String get captureDisplayDetectionFailed => 'Detektiranje zaslona nije uspjelo. Snimanje je zaustavljeno.';

  @override
  String get devModeInvalidAudioBytesWebhookUrl => 'Nevaljani audio bytes webhook URL';

  @override
  String get devModeInvalidRealtimeTranscriptWebhookUrl => 'Nevaljani realtime transcript webhook URL';

  @override
  String get devModeInvalidConversationCreatedWebhookUrl => 'Nevaljani conversation created webhook URL';

  @override
  String get devModeInvalidDaySummaryWebhookUrl => 'Nevaljani day summary webhook URL';

  @override
  String get devModeSettingsSaved => 'Postavke su spremljene!';

  @override
  String get voiceFailedToTranscribe => 'Transkripcija zvuka nije uspjela';

  @override
  String get pdfTranscriptExport => 'Izvoz Transkripcije';

  @override
  String get pdfConversationExport => 'Izvoz Razgovora';

  @override
  String pdfTitleLabel(String title) {
    return 'Naslov: $title';
  }

  @override
  String get conversationNewIndicator => 'Novo';

  @override
  String conversationPhotosCount(int count) {
    return '$count slika';
  }

  @override
  String get mergingStatus => 'Spajanje…';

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
    return '$count sat';
  }

  @override
  String timeHoursPlural(int count) {
    return '$count sati';
  }

  @override
  String timeHoursAndMins(int hours, int mins) {
    return '$hours sati $mins min';
  }

  @override
  String timeDaySingular(int count) {
    return '$count dan';
  }

  @override
  String timeDaysPlural(int count) {
    return '$count dana';
  }

  @override
  String timeDaysAndHours(int days, int hours) {
    return '$days dana $hours sati';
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
  String get moveToFolder => 'Premjesti u Mapu';

  @override
  String get noFoldersAvailable => 'Nema dostupnih mapa';

  @override
  String get newFolder => 'Nova Mapa';

  @override
  String get color => 'Boja';

  @override
  String get waitingForDevice => 'Čekanje na uređaj…';

  @override
  String get saySomething => 'Recite nešto…';

  @override
  String get initialisingSystemAudio => 'Inicijaliziranje Sustavnog Zvuka';

  @override
  String get stopRecording => 'Zaustavi Snimanje';

  @override
  String get continueRecording => 'Nastavi Snimanje';

  @override
  String get initialisingRecorder => 'Inicijaliziranje Snimača';

  @override
  String get pauseRecording => 'Pauziraj Snimanje';

  @override
  String get resumeRecording => 'Nastavi Snimanje';

  @override
  String get noDailyRecapsYet => 'Nema dnevnih sažetaka';

  @override
  String get dailyRecapsDescription => 'Tvoji dnevni sažetci će se pojaviti ovdje nakon što budu generirani';

  @override
  String largeTimeGapDetected(String gap) {
    return 'Otkrivena velika vremenski razmak ($gap)';
  }

  @override
  String largeTimeGapsDetected(String gaps) {
    return 'Otkriveni veliki vremenski razmaci ($gaps)';
  }

  @override
  String get appleHealthNotAvailable => 'Apple Health nije dostupan na ovom uređaju';

  @override
  String get downloadAudio => 'Preuzmi Zvuk';

  @override
  String get audioDownloadSuccess => 'Zvuk je uspješno preuzet';

  @override
  String get audioDownloadFailed => 'Preuzimanje zvuka nije uspjelo';

  @override
  String get downloadingAudio => 'Preuzimanje zvuka…';

  @override
  String get shareAudio => 'Dijeli Zvuk';

  @override
  String get preparingAudio => 'Priprema Zvuka';

  @override
  String get gettingAudioFiles => 'Dohvaćanje audio datoteka…';

  @override
  String get downloadingAudioProgress => 'Preuzimanje Zvuka';

  @override
  String get processingAudio => 'Obrada Zvuka';

  @override
  String get combiningAudioFiles => 'Kombiniranje audio datoteka…';

  @override
  String get audioReady => 'Zvuk je Spreman';

  @override
  String get openingShareSheet => 'Otvaranje lista za dijeljenje…';

  @override
  String get audioShareFailed => 'Dijeljenje nije uspjelo';

  @override
  String get dailyRecaps => 'Dnevni Sažetci';

  @override
  String get removeFilter => 'Ukloni Filter';

  @override
  String get categoryConversationAnalysis => 'Analiza Razgovora';

  @override
  String get categoryHealth => 'Zdravlje';

  @override
  String get categoryEducation => 'Obrazovanje';

  @override
  String get categoryCommunication => 'Komunikacija';

  @override
  String get categoryEmotionalSupport => 'Emocionalna Podrška';

  @override
  String get categoryProductivity => 'Produktivnost';

  @override
  String get categoryEntertainment => 'Zabava';

  @override
  String get categoryFinancial => 'Financijski';

  @override
  String get categoryTravel => 'Putovanja';

  @override
  String get categorySafety => 'Sigurnost';

  @override
  String get categoryShopping => 'Kupovine';

  @override
  String get categorySocial => 'Društveno';

  @override
  String get categoryNews => 'Vijesti';

  @override
  String get categoryUtilities => 'Uslužni Programi';

  @override
  String get categoryOther => 'Ostalo';

  @override
  String get capabilityChat => 'Chat';

  @override
  String get capabilityConversations => 'Razgovori';

  @override
  String get capabilityExternalIntegration => 'Vanjska Integracija';

  @override
  String get capabilityNotification => 'Notifikacija';

  @override
  String get triggerAudioBytes => 'Audio Bytes';

  @override
  String get triggerConversationCreation => 'Stvaranje Razgovora';

  @override
  String get triggerTranscriptProcessed => 'Transkripcija Obrađena';

  @override
  String get actionCreateConversations => 'Kreiraj razgovore';

  @override
  String get actionCreateMemories => 'Kreiraj uspomene';

  @override
  String get actionReadConversations => 'Čitaj razgovore';

  @override
  String get actionReadMemories => 'Čitaj uspomene';

  @override
  String get actionReadTasks => 'Čitaj zadatke';

  @override
  String get scopeUserName => 'Korisničko Ime';

  @override
  String get scopeUserFacts => 'Korisničke Činjenice';

  @override
  String get scopeUserConversations => 'Korisničke Razgovore';

  @override
  String get scopeUserChat => 'Korisnički Chat';

  @override
  String get capabilitySummary => 'Sažetak';

  @override
  String get capabilityFeatured => 'Istaknuto';

  @override
  String get capabilityTasks => 'Zadaci';

  @override
  String get capabilityIntegrations => 'Integracije';

  @override
  String get categoryProductivityLifestyle => 'Produktivnost i Stil Života';

  @override
  String get categorySocialEntertainment => 'Društveno i Zabava';

  @override
  String get categoryProductivityTools => 'Produktivnost i Alati';

  @override
  String get categoryPersonalWellness => 'Osobni život i lifestyle';

  @override
  String get rating => 'Ocjena';

  @override
  String get categories => 'Kategorije';

  @override
  String get sortBy => 'Sortiranje';

  @override
  String get highestRating => 'Najviša ocjena';

  @override
  String get lowestRating => 'Najniža ocjena';

  @override
  String get resetFilters => 'Resetiraj filtere';

  @override
  String get applyFilters => 'Primijeni filtere';

  @override
  String get mostInstalls => 'Većina instalacija';

  @override
  String get couldNotOpenUrl => 'Nije moguće otvoriti URL. Pokušajte ponovno.';

  @override
  String get newTask => 'Novi zadatak';

  @override
  String get viewAll => 'Prikaži sve';

  @override
  String get expand => 'Proširi';

  @override
  String get addTask => 'Dodaj zadatak';

  @override
  String get addMcpServer => 'Dodaj MCP server';

  @override
  String get connectExternalAiTools => 'Povežite vanjske AI alate';

  @override
  String get mcpServerUrl => 'MCP server URL';

  @override
  String mcpServerConnected(int count) {
    return '$count alata uspješno povezano';
  }

  @override
  String get mcpSignInNeeded => 'Za ovu vezu potrebna je nova prijava.';

  @override
  String get mcpConnectionFailed => 'Nije uspjelo povezivanje s MCP serverom';

  @override
  String get authorizingMcpServer => 'Autorizacija…';

  @override
  String get whereDidYouHearAboutOmi => 'Kako ste čuli za nas?';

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
  String get otherSource => 'Ostalo';

  @override
  String get pleaseSpecify => 'Molimo specificirajte';

  @override
  String get event => 'Događaj';

  @override
  String get coworker => 'Kolega';

  @override
  String get linkedIn => 'LinkedIn';

  @override
  String get appStore => 'App Store';

  @override
  String get googleSearch => 'Google pretraga';

  @override
  String get audioPlaybackUnavailable => 'Audio datoteka nije dostupna za reprodukciju';

  @override
  String get audioPlaybackFailed => 'Nije moguće reproducirati audio. Datoteka može biti oštećena ili nedostaje.';

  @override
  String get connectionGuide => 'Vodič za povezivanje';

  @override
  String get iveDoneThis => 'Već sam to učinio/a';

  @override
  String get pairNewDevice => 'Upari novi uređaj';

  @override
  String get dontSeeYourDevice => 'Vidite li svoj uređaj?';

  @override
  String get reportAnIssue => 'Prijavite problem';

  @override
  String get pairingTitleOmi => 'Uključite Omi';

  @override
  String get pairingDescOmi =>
      'Drži gumb dok Omi ne zavibrira. Crveno svjetlo znači da je uređaj uključen i spreman za uparivanje.';

  @override
  String get pairingTitleOmiDevkit => 'Stavite Omi DevKit u modus uparivanja';

  @override
  String get pairingDescOmiDevkit =>
      'Pritisnite gumb jednom da uključite. LED će bljeskati ljubičasto kada je u modu uparivanja.';

  @override
  String get pairingTitleOmiGlass => 'Uključite Omi Glass';

  @override
  String get pairingDescOmiGlass => 'Uključite pritiskanjem bočne tipke 3 sekunde.';

  @override
  String get pairingTitlePlaudNote => 'Stavite Plaud Note u modus uparivanja';

  @override
  String get pairingDescPlaudNote =>
      'Dugo pritisnite bočnu tipku 2 sekunde. Crveni LED će bljeskati kada je spreman za uparavanje.';

  @override
  String get pairingTitleBee => 'Stavite Bee u modus uparivanja';

  @override
  String get pairingDescBee => 'Pritisnite gumb 5 puta uzastopno. Svjetlo će početi bljeskati plavo i zeleno.';

  @override
  String get pairingTitleLimitless => 'Stavite Limitless u modus uparivanja';

  @override
  String get pairingDescLimitless =>
      'Kada je bilo koje svjetlo vidljivo, pritisnite jednom, zatim pritisnite i držite dok uređaj ne pokaže ružičasto svjetlo, zatim otpustite.';

  @override
  String get pairingTitleFriendPendant => 'Stavite Friend Pendant u modus uparivanja';

  @override
  String get pairingDescFriendPendant =>
      'Pritisnite gumb na privjesku da ga uključite. Automatski će ući u modus uparivanja.';

  @override
  String get pairingTitleFieldy => 'Stavite Fieldy u modus uparivanja';

  @override
  String get pairingDescFieldy => 'Dugo pritisnite uređaj dok se ne pojavi svjetlo da ga uključite.';

  @override
  String get pairingTitleAppleWatch => 'Povežite Apple Watch';

  @override
  String get pairingDescAppleWatch =>
      'Instalirajte i otvorite Omi aplikaciju na vašem Apple Watchu, zatim dodirnite Poveži u aplikaciji.';

  @override
  String get pairingTitleNeoOne => 'Stavite Neo One u modus uparivanja';

  @override
  String get pairingDescNeoOne =>
      'Pritisnite i držite gumb za napajanje dok LED ne počne bljeskati. Uređaj će biti vidljiv.';

  @override
  String get downloadingFromDevice => 'Preuzimanje s uređaja';

  @override
  String get reconnectingToInternet => 'Ponovno povezivanje na internet…';

  @override
  String uploadingToCloud(int current, int total) {
    return 'Učitavanje $current od $total';
  }

  @override
  String get processingOnServer => 'Obrada na serveru…';

  @override
  String processingOnServerProgress(int current, int total) {
    return 'Obrada… $current/$total segmenata';
  }

  @override
  String get processedStatus => 'Obrađeno';

  @override
  String get corruptedStatus => 'Oštećeno';

  @override
  String nPending(int count) {
    return '$count na čekanju';
  }

  @override
  String nProcessed(int count) {
    return '$count obrađeno';
  }

  @override
  String get synced => 'Sinhronizovano';

  @override
  String get noPendingRecordings => 'Nema snimki na čekanju';

  @override
  String get noProcessedRecordings => 'Nema obrađenih snimki';

  @override
  String get pending => 'Na čekanju';

  @override
  String whatsNewInVersion(String version) {
    return 'Što je novo u verziji $version';
  }

  @override
  String get addToYourTaskList => 'Dodati na listu zadataka?';

  @override
  String get failedToCreateShareLink => 'Nije uspjelo stvaranje veze za dijeljenje';

  @override
  String get deleteGoal => 'Obriši cilj';

  @override
  String get deviceUpToDate => 'Vaš uređaj je ažuran';

  @override
  String get wifiConfiguration => 'Konfiguracija WiFi-ja';

  @override
  String get wifiConfigurationSubtitle => 'Unesite vaše WiFi kredencijale kako bi uređaj mogao preuzeti firmware.';

  @override
  String get networkNameSsid => 'Naziv mreže (SSID)';

  @override
  String get enterWifiNetworkName => 'Unesite naziv WiFi mreže';

  @override
  String get enterWifiPassword => 'Unesite WiFi lozinku';

  @override
  String get appIconLabel => 'Ikona aplikacije';

  @override
  String get onboardingWhatIKnowAboutYouTitle => 'Evo što znam o vama';

  @override
  String get onboardingWhatIKnowAboutYouDescription => 'Ova mapa se ažurira dok Omi uči iz vaših razgovora.';

  @override
  String get apiEnvironment => 'API okruženje';

  @override
  String get production => 'Produkcija';

  @override
  String get staging => 'Staging';

  @override
  String get switchRequiresRestart => 'Prebacivanje zahtijeva ponovno pokretanje aplikacije';

  @override
  String get switchApiConfirmTitle => 'Prebacite API okruženje';

  @override
  String switchApiConfirmBody(String environment) {
    return 'Prebaciti na $environment? Trebat će zatvoriti i ponovno otvoriti aplikaciju kako bi promjene stupiле na snagu.';
  }

  @override
  String get switchAndRestart => 'Prebaci';

  @override
  String get stagingDisclaimer =>
      'Staging može biti nestabilan, imati nekonzistentne performanse, a podaci mogu biti izgubljeni. Koristite samo za testiranje.';

  @override
  String get apiEnvSavedRestartRequired => 'Spremljeno. Zatvorite i ponovno otvorite aplikaciju da biste primijenili.';

  @override
  String get shared => 'Dijeljeno';

  @override
  String get onlyYouCanSeeConversation => 'Samo vi možete vidjeti ovaj razgovor';

  @override
  String get anyoneWithLinkCanView => 'Bilo tko s vezom može vidjeti';

  @override
  String get tasksCleanTodayTitle => 'Očistiti današnje zadatke?';

  @override
  String get tasksCleanTodayMessage => 'Ovo će ukloniti samo rokove';

  @override
  String get tasksOverdue => 'Isteklo';

  @override
  String get phoneCallsWithOmi => 'Telefonski razgovori s Omi';

  @override
  String get phoneCallsSubtitle => 'Pravite pozive s prijenosom u stvarnom vremenu';

  @override
  String get phoneSetupStep1Title => 'Provjerite svoj telefonski broj';

  @override
  String get phoneSetupStep1Subtitle => 'Pozivat ćemo vas da potvrdimo da je vaš';

  @override
  String get phoneSetupStep2Title => 'Unesite kod za provjeru';

  @override
  String get phoneSetupStep2Subtitle => 'Kratki kod koji ćete unijeti tijekom poziva';

  @override
  String get phoneSetupStep3Title => 'Započnite pozivati svoje kontakte';

  @override
  String get phoneSetupStep3Subtitle => 'S ugrađenim prijenosom u stvarnom vremenu';

  @override
  String get phoneGetStarted => 'Početak';

  @override
  String get callRecordingConsentDisclaimer => 'Snimanje poziva može zahtijevati pristanak u vašoj nadležnosti';

  @override
  String get enterYourNumber => 'Unesite svoj broj';

  @override
  String get phoneNumberCallerIdHint => 'Kada se provjeri, ovo postaje vaš ID pozivatelja';

  @override
  String get phoneNumberHint => 'Telefonski broj';

  @override
  String get failedToStartVerification => 'Nije uspjelo započeti provjeru';

  @override
  String get phoneContinue => 'Nastavi';

  @override
  String get verifyYourNumber => 'Provjerite svoj broj';

  @override
  String get answerTheCallFrom => 'Odgovorite na poziv od';

  @override
  String get onTheCallEnterThisCode => 'Tijekom poziva, unesite ovaj kod';

  @override
  String get followTheVoiceInstructions => 'Slijedite glasovne upute';

  @override
  String get statusCalling => 'Pozivanje…';

  @override
  String get statusCallInProgress => 'Poziv je u tijeku';

  @override
  String get statusVerifiedLabel => 'Potvrđeno';

  @override
  String get statusCallMissed => 'Poziv propušten';

  @override
  String get statusTimedOut => 'Isteklo vrijeme';

  @override
  String get phoneTryAgain => 'Pokušajte ponovno';

  @override
  String get phonePageTitle => 'Telefon';

  @override
  String get phoneContactsTab => 'Kontakti';

  @override
  String get phoneKeypadTab => 'Brojčana tipka';

  @override
  String get grantContactsAccess => 'Dodijelite pristup vašim kontaktima';

  @override
  String get phoneAllow => 'Dozvoli';

  @override
  String get phoneSearchHint => 'Pretraga';

  @override
  String get phoneNoContactsFound => 'Nema pronađenih kontakata';

  @override
  String get phoneEnterNumber => 'Unesite broj';

  @override
  String get failedToStartCall => 'Nije uspjelo započeti poziv';

  @override
  String get callStateConnecting => 'Povezivanje…';

  @override
  String get callStateRinging => 'Zvonenje…';

  @override
  String get callStateEnded => 'Poziv je završen';

  @override
  String get callStateFailed => 'Poziv nije uspio';

  @override
  String get transcriptPlaceholder => 'Transkripcija će se pojaviti ovdje…';

  @override
  String get phoneUnmute => 'Uključi zvuk';

  @override
  String get phoneMute => 'Isključi zvuk';

  @override
  String get phoneSpeaker => 'Zvučnik';

  @override
  String get phoneEndCall => 'Završi';

  @override
  String get phoneCallSettingsTitle => 'Postavke telefonskih poziva';

  @override
  String get showPhoneCallButtonTitle => 'Prikaži gumb za poziv';

  @override
  String get showPhoneCallButtonDesc => 'Prikaži gumb za telefonski poziv na početnom zaslonu';

  @override
  String get yourVerifiedNumbers => 'Vaši potvrđeni brojevi';

  @override
  String get verifiedNumbersDescription => 'Kada pozovete nekoga, on/ona će vidjeti ovaj broj na svom telefonu';

  @override
  String get noVerifiedNumbers => 'Nema potvrđenih brojeva';

  @override
  String deletePhoneNumberConfirm(String phoneNumber) {
    return 'Obrisati $phoneNumber?';
  }

  @override
  String get deletePhoneNumberWarning => 'Trebat će ponovno provjeriti kako biste mogli pozivati';

  @override
  String get phoneDeleteButton => 'Obriši';

  @override
  String verifiedMinutesAgo(int minutes) {
    return 'Potvrđeno prije ${minutes}m';
  }

  @override
  String verifiedHoursAgo(int hours) {
    return 'Potvrđeno prije ${hours}h';
  }

  @override
  String verifiedDaysAgo(int days) {
    return 'Potvrđeno prije ${days}d';
  }

  @override
  String verifiedOnDate(String date) {
    return 'Potvrđeno $date';
  }

  @override
  String get verifiedFallback => 'Potvrđeno';

  @override
  String get callAlreadyInProgress => 'Poziv je već u tijeku';

  @override
  String get failedToGetCallToken => 'Nije uspjelo dohvaćanje tokena za poziv. Prvo provjerite svoj telefonski broj.';

  @override
  String get failedToInitializeCallService => 'Nije uspjelo inicijaliziranje servisa poziva';

  @override
  String get speakerLabelYou => 'Vi';

  @override
  String get speakerLabelUnknown => 'Nepoznato';

  @override
  String get showDailyScoreOnHomepage => 'Prikaži dnevnu ocjenu na početnoj stranici';

  @override
  String get showTasksOnHomepage => 'Prikaži zadatke na početnoj stranici';

  @override
  String get phoneCallsUnlimitedOnly => 'Telefonski razgovori putem Omi';

  @override
  String get phoneCallsUpsellSubtitle =>
      'Pravite pozive kroz Omi i dobijte prenos u stvarnom vremenu, automatske sažetke i još mnogo toga. Dostupno isključivo za pretplatnike Unlimited plana.';

  @override
  String get phoneCallsUpsellFeature1 => 'Prenos svakog poziva u stvarnom vremenu';

  @override
  String get phoneCallsUpsellFeature2 => 'Automatski sažeci poziva i zadaci';

  @override
  String get phoneCallsUpsellFeature3 => 'Primatelji vide vaš pravi broj, ne nasumičan';

  @override
  String get phoneCallsUpgradeButton => 'Nadogradi na Unlimited';

  @override
  String get phoneCallsMaybeLater => 'Možda kasnije';

  @override
  String get deleteSynced => 'Obriši sinhronizovano';

  @override
  String get deletePending => 'Obriši na čekanju';

  @override
  String get deleteAll => 'Obriši sve';

  @override
  String nFiles(int count) {
    return '$count snimki';
  }

  @override
  String get manageStorage => 'Upravljanje pohranom';

  @override
  String get phoneKeypad => 'Brojčana tipka';

  @override
  String get phoneHideKeypad => 'Sakrij brojčanu tipku';

  @override
  String get fairUsePolicy => 'Poštena upotreba';

  @override
  String get fairUseLoadError => 'Nije moguće učitati status poštene upotrebe. Pokušajte ponovno.';

  @override
  String get fairUseStatusNormal => 'Vaša upotreba je unutar normalnih granica.';

  @override
  String get fairUseStageNormal => 'Normalno';

  @override
  String get fairUseStageWarning => 'Upozorenje';

  @override
  String get fairUseStageThrottle => 'Ograničeno';

  @override
  String get fairUseStageRestrict => 'Ograničeno';

  @override
  String get fairUseSpeechUsage => 'Upotreba govora';

  @override
  String get fairUseToday => 'Danas';

  @override
  String get fairUse3Day => '3-dnevno klizno';

  @override
  String get fairUseWeekly => 'Tjedno klizno';

  @override
  String get fairUseAboutTitle => 'O poštenoj upotrebi';

  @override
  String get fairUseAboutBody =>
      'Omi je namijenjen osobnim razgovorima, sastancima i interakcijama uživo. Upotreba se mjeri vremenom provedenim u govoru, a ne vremenom povezanosti. Ako je tvoja upotreba znatno iznad uobičajene osobne upotrebe, prvo ćeš dobiti upozorenje. Stalna intenzivna upotreba može usporiti ili ograničiti transkripciju.';

  @override
  String fairUseCaseRefCopied(String caseRef) {
    return '$caseRef kopiran';
  }

  @override
  String get fairUseDailyTranscription => 'Dnevni prenos';

  @override
  String fairUseBudgetUsed(String used, String limit) {
    return '${used}m / ${limit}m';
  }

  @override
  String get fairUseBudgetExhausted => 'Dostignut je dnevni limit prenosa';

  @override
  String fairUseBudgetResetsAt(String time) {
    return 'Resetira se $time';
  }

  @override
  String get transcriptionPaused => 'Snimanje, ponovno povezivanje';

  @override
  String get transcriptionPausedReconnecting => 'Još uvijek snimanje — ponovno povezivanje na prenos…';

  @override
  String fairUseBannerStatus(String status) {
    return 'Poštena upotreba: $status';
  }

  @override
  String get improveConnectionTitle => 'Poboljšajte povezivanje';

  @override
  String get improveConnectionContent =>
      'Poboljšali smo kako Omi ostaje povezan s vašim uređajem. Da biste ovo aktivirali, molimo idite na stranicu Informacije o uređaju, dodirnite \"Odvoji uređaj\", a zatim ponovno upari uređaj.';

  @override
  String get improveConnectionAction => 'Razumijem';

  @override
  String clockSkewWarning(int minutes) {
    return 'Sat na vašem uređaju je pomaknut za ~$minutes min. Provjerite postavke datuma i vremena.';
  }

  @override
  String get omisStorage => 'Pohrana Omi-ja';

  @override
  String get phoneStorage => 'Pohrana telefona';

  @override
  String get cloudStorage => 'Pohrana u oblaku';

  @override
  String get howSyncingWorks => 'Kako sinhronizacija radi';

  @override
  String get noSyncedRecordings => 'Nema sinhronizovanih snimki';

  @override
  String get recordingsSyncAutomatically => 'Snimke se sinhroniziraju automatski — nije potrebna nikakva akcija.';

  @override
  String get filesDownloadedUploadedNextTime => 'Datoteke koje su već preuzete bit će učitane sljedeće vrijeme.';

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
  String get tapToView => 'Dodirnite za pregled';

  @override
  String get syncFailed => 'Sinhronizacija nije uspjela';

  @override
  String get keepSyncing => 'Nastavi sinhronizaciju';

  @override
  String get cancelSyncQuestion => 'Poništiti sinhronizaciju?';

  @override
  String get phoneStorageDesc =>
      'Kada se Omi ponovno poveže, snimke se automatski prebacuju na vaš telefon kao privremeno skladište prije učitavanja.';

  @override
  String get cloudStorageDesc =>
      'Kada se učitaju, snimke se obrađuju i prenose. Razgovori će biti dostupni u roku minute.';

  @override
  String get tipKeepPhoneNearby => 'Čuvajte telefon blizu za bržu sinhronizaciju';

  @override
  String get tipStableInternet => 'Stabilan internet ubrzava učitavanje u oblak';

  @override
  String get tipAutoSync => 'Snimke se sinhroniziraju automatski';

  @override
  String get storageSection => 'Pohrana';

  @override
  String get permissions => 'Dozvole';

  @override
  String get permissionEnabled => 'Omogućeno';

  @override
  String get permissionEnable => 'Omogući';

  @override
  String get permissionsPageDescription =>
      'Omi ih koristi za povezivanje s uređajem, snimanje zvuka, rad u pozadini, slanje podsjetnika i bilježenje mjesta na kojima su se razgovori odvijali.';

  @override
  String get permissionsRequiredDescription =>
      'Omi trebaju nekoliko dozvola da bi radio pravilno. Molimo dodijelite ih kako biste nastavili.';

  @override
  String get permissionsSetupTitle => 'Uživajte u najboljem iskustvu';

  @override
  String get permissionsChangeAnytime => 'Možete te dozvole promijeniti bilo kada u Postavke > Dozvole';

  @override
  String get location => 'Lokacija';

  @override
  String get microphone => 'Mikrofon';

  @override
  String get whyAreYouCanceling => 'Zašto otkazujete?';

  @override
  String get cancelReasonSubtitle => 'Možete li nam reći zašto odlazite?';

  @override
  String get cancelReasonTooExpensive => 'Previše skupo';

  @override
  String get cancelReasonNotUsing => 'Ne koristim ga dovoljno';

  @override
  String get cancelReasonMissingFeatures => 'Nedostaju mogućnosti';

  @override
  String get cancelReasonAudioQuality => 'Kvaliteta audio-a/prenosa';

  @override
  String get cancelReasonBatteryDrain => 'Zabrinutost zbog trošenja baterije';

  @override
  String get cancelReasonFoundAlternative => 'Pronašao/la sam alternativu';

  @override
  String get cancelReasonOther => 'Ostalo';

  @override
  String get tellUsMore => 'Recite nam više (izbjeć)';

  @override
  String get cancelReasonDetailHint => 'Cijenimo bilo koju povratnu informaciju…';

  @override
  String get justAMoment => 'Molimo čekajte';

  @override
  String get cancelConsequencesSubtitle =>
      'Toplo vam preporučujemo da istražite svoje ostale opcije umjesto otkazivanja.';

  @override
  String cancelBillingPeriodInfo(String date) {
    return 'Vaš plan ostaje aktivan do $date. Nakon toga, prebačeni ćete na besplatnu verziju s ograničenim mogućnostima.';
  }

  @override
  String cancelTrialNotice(String date) {
    return 'Vaše besplatno probno razdoblje traje do $date. Do tada ne plaćate ništa.';
  }

  @override
  String get keepMyTrial => 'Zadrži probno razdoblje';

  @override
  String get ifYouCancel => 'Ako otkazujete:';

  @override
  String get cancelConsequenceNoAccess => 'Transkripcija u oblaku ograničena je na mjesečne sate besplatnog plana.';

  @override
  String get cancelConsequenceBattery => 'Nakon besplatnih sati u oblaku možete transkribirati na podržanom telefonu.';

  @override
  String get cancelConsequenceSpeakers => 'Ne može prepoznati druge ljude po glasu.';

  @override
  String get confirmAndCancel => 'Potvrdi i otkaži';

  @override
  String get cancelConsequencePhoneCalls => 'Nema prenosa telefonskih poziva u stvarnom vremenu';

  @override
  String get feedbackTitleTooExpensive => 'Koja bi cijena bila prihvatljiva?';

  @override
  String get feedbackTitleMissingFeatures => 'Koje mogućnosti vam nedostaju?';

  @override
  String get feedbackTitleAudioQuality => 'Koja problema ste iskusili?';

  @override
  String get feedbackTitleBatteryDrain => 'Recite nam o problemima s baterijom';

  @override
  String get feedbackTitleFoundAlternative => 'Na što prelazite?';

  @override
  String get feedbackTitleNotUsing => 'Što bi vas učinilo da više koristite Omi?';

  @override
  String get feedbackSubtitleTooExpensive => 'Vaša povratna informacija nam pomaže da pronađemo pravi balans.';

  @override
  String get feedbackSubtitleMissingFeatures => 'Uvijek gradimo — ovo nam pomaže da postavimo prioritete.';

  @override
  String get feedbackSubtitleAudioQuality => 'Voljeli bismo razumjeti što je pošlo po zlu.';

  @override
  String get feedbackSubtitleBatteryDrain => 'Ovo pomaže našem hardverskom timu da se poboljša.';

  @override
  String get feedbackSubtitleFoundAlternative => 'Voljeli bismo saznati što vas je zainteresiralo.';

  @override
  String get feedbackSubtitleNotUsing => 'Želimo učiniti Omi korisnijim za vas.';

  @override
  String get deviceDiagnostics => 'Dijagnostika uređaja';

  @override
  String get signalStrength => 'Snaga signala';

  @override
  String get connectionUptime => 'Vrijeme rada';

  @override
  String get reconnections => 'Ponovno povezivanja';

  @override
  String get disconnectHistory => 'Povijest prekida';

  @override
  String get noDisconnectsRecorded => 'Nema zabilježenih prekida';

  @override
  String get diagnostics => 'Dijagnostika';

  @override
  String get waitingForData => 'Čekanje podataka…';

  @override
  String get liveRssiOverTime => 'Live RSSI tijekom vremena';

  @override
  String get noRssiDataYet => 'Nema RSSI podataka';

  @override
  String get collectingData => 'Prikupljanje podataka…';

  @override
  String get cleanDisconnect => 'Čist prekid';

  @override
  String get connectionTimeout => 'Isteklo vrijeme povezivanja';

  @override
  String get remoteDeviceTerminated => 'Udaljeni uređaj prekinuo';

  @override
  String get pairedToAnotherPhone => 'Uparen s drugim telefonom';

  @override
  String get linkKeyMismatch => 'Neusklađenost ključa veze';

  @override
  String get connectionFailed => 'Povezivanje nije uspjelo';

  @override
  String get appClosed => 'Aplikacija zatvorena';

  @override
  String get manualDisconnect => 'Ručni prekid';

  @override
  String lastNEvents(int count) {
    return 'Posljednjih $count događaja';
  }

  @override
  String get signal => 'Signal';

  @override
  String get battery => 'Baterija';

  @override
  String get excellent => 'Odličan';

  @override
  String get good => 'Dobar';

  @override
  String get fair => 'Zadovoljavajući';

  @override
  String get weak => 'Slab';

  @override
  String gattError(String code) {
    return 'GATT greška ($code)';
  }

  @override
  String get batteryHistory => 'Baterija';

  @override
  String get noBatteryDataYet => 'Još nema podataka o bateriji';

  @override
  String get day => 'Dan';

  @override
  String get week => 'Tjedan';

  @override
  String get rollbackToStableFirmware => 'Vrati se na stabilni firmware';

  @override
  String get rollbackConfirmTitle => 'Vratiti se na firmware?';

  @override
  String rollbackConfirmMessage(String version) {
    return 'Ovo će zamijeniti vaš trenutni firmware s najnovijom stabilnom verzijom ($version). Vaš uređaj će se ponovno pokrenuti nakon ažuriranja.';
  }

  @override
  String get stableFirmware => 'Stabilni firmware';

  @override
  String get fetchingStableFirmware => 'Dohvaćanje najnovijeg stabilnog firmware-a…';

  @override
  String get noStableFirmwareFound => 'Nije moguće pronaći stabilnu verziju firmware-a za vaš uređaj.';

  @override
  String get installStableFirmware => 'Instaliraj stabilni firmware';

  @override
  String get alreadyOnStableFirmware => 'Već ste na najnovijoj stabilnoj verziji.';

  @override
  String audioSavedLocally(String duration) {
    return '$duration audio pohranjeno lokalno';
  }

  @override
  String uploadingAudioForTranscription(String duration) {
    return 'Prijenos zvuka trajanja $duration za transkripciju…';
  }

  @override
  String audioUploadRetrying(String duration) {
    return 'Ponovni pokušaj prijenosa… zvuk trajanja $duration spremljen je na vašem telefonu';
  }

  @override
  String audioUploadFailedTapRetry(String duration) {
    return 'Prijenos nije uspio — zvuk trajanja $duration spremljen je na vašem telefonu. Dodirnite za ponovni pokušaj.';
  }

  @override
  String audioUploadFailedKeptLocal(String duration) {
    return 'Prijenos nije uspio — zvuk trajanja $duration spremljen je na vašem telefonu.';
  }

  @override
  String get listeningTranscriptWillAppear => 'Slušam… ovdje će se pojaviti transkript.';

  @override
  String get recordingOfflineTranscriptWillCatchUp =>
      'Snimanje izvan mreže — transkript će se ažurirati kada ponovno budete na mreži.';

  @override
  String get transcriptionUnavailableRecordingSaved =>
      'Transkripcija nije dostupna — snimanje se nastavlja i vaš zvuk je spremljen.';

  @override
  String get captureNoAudioFromPendant => 'Nema zvuka s privjeska';

  @override
  String get capturing => 'Snimanje';

  @override
  String get capturingPhotos => 'Snimanje fotografija';

  @override
  String get willSyncAutomatically => 'bit će sinhronizovano automatski';

  @override
  String get enableLocationTitle => 'Omogući lokaciju';

  @override
  String get enableLocationDescription => 'Dozvola lokacije je potrebna kako bi se pronašli obliski Bluetooth uređaji.';

  @override
  String get voiceRecordingFound => 'Snimka pronađena';

  @override
  String get transcriptionConnecting => 'Povezivanje prenosa…';

  @override
  String get transcriptionReconnecting => 'Ponovno povezivanje prenosa…';

  @override
  String get transcriptionUnavailable => 'Prenos nije dostupan';

  @override
  String get audioOutput => 'Izlaz audio-a';

  @override
  String get firmwareWarningTitle => 'Važno: Pročitajte prije ažuriranja';

  @override
  String get firmwareFormatWarning =>
      'Ovaj firmware će formatirati SD karticu. Molimo osigurajte da su svi offline podaci sinkronizirani prije nadogradnje.\n\nAko vidite trepćuće crveno svjetlo nakon instaliranja ove verzije, ne brinite. Jednostavno povežite uređaj s aplikacijom i trebao bi postati plav. Crveno svjetlo znači da sat uređaja još nije sinkroniziran.';

  @override
  String get continueAnyway => 'Nastavi';

  @override
  String get tasksClearCompleted => 'Obriši završene';

  @override
  String get tasksSelectAll => 'Odaberi sve';

  @override
  String tasksDeleteSelected(int count) {
    return 'Obriši $count zadatak(e)';
  }

  @override
  String get tasksMarkComplete => 'Označeno kao završeno';

  @override
  String get appleHealthManageNote =>
      'Omi pristupa Apple Health-u putem Appleovog HealthKit okvira. Pristup možete opozvati u bilo kojem trenutku u iOS postavkama.';

  @override
  String get appleHealthConnectCta => 'Poveži s Apple Health';

  @override
  String get appleHealthDisconnectCta => 'Prekini vezu s Apple Health';

  @override
  String get appleHealthConnectedBadge => 'Povezano';

  @override
  String get appleHealthFeatureChatTitle => 'Razgovarajte o svom zdravlju';

  @override
  String get appleHealthFeatureChatDesc => 'Pitajte Omi o svojim koracima, snu, otkucajima srca i treninzima.';

  @override
  String get appleHealthFeatureReadOnlyTitle => 'Pristup samo za čitanje';

  @override
  String get appleHealthFeatureReadOnlyDesc => 'Omi nikada ne piše u Apple Health niti mijenja vaše podatke.';

  @override
  String get appleHealthFeatureSecureTitle => 'Sigurna sinkronizacija';

  @override
  String get appleHealthFeatureSecureDesc => 'Vaši Apple Health podaci sinkroniziraju se privatno s Omi računom.';

  @override
  String get appleHealthDeniedTitle => 'Pristup Apple Health-u odbijen';

  @override
  String get appleHealthDeniedBody =>
      'Omi nema dozvolu za čitanje vaših Apple Health podataka. Omogućite ga u iOS Postavke → Privatnost i sigurnost → Health → Omi.';

  @override
  String get deleteFlowReasonTitle => 'Zašto odlazite?';

  @override
  String get deleteFlowReasonSubtitle => 'Vaše povratne informacije pomažu nam poboljšati Omi za sve.';

  @override
  String get deleteReasonPrivacy => 'Brige o privatnosti';

  @override
  String get deleteReasonNotUsing => 'Ne koristim dovoljno često';

  @override
  String get deleteReasonMissingFeatures => 'Nedostaju značajke koje trebam';

  @override
  String get deleteReasonTechnicalIssues => 'Previše tehničkih problema';

  @override
  String get deleteReasonFoundAlternative => 'Koristim nešto drugo';

  @override
  String get deleteReasonTakingBreak => 'Samo uzimam pauzu';

  @override
  String get deleteReasonOther => 'Ostalo';

  @override
  String get deletePauseInsteadTitle => 'Umjesto toga pauzirati Omi?';

  @override
  String get deletePauseInsteadSubtitle => 'Zaustavite snimanje i sačuvajte sve. Vratite se kad god želite.';

  @override
  String get deletePauseRecordingLine => 'Snimanje će se zaustaviti. Dok vas nema, ništa se novo neće snimati.';

  @override
  String get deletePauseKeepLine => 'Vaše uspomene, razgovori i aplikacije ostat će točno onakvi kakvi jesu.';

  @override
  String get deletePauseReturnLine =>
      'Ostat ćete prijavljeni. Snimanje možete nastaviti kad god želite. Pretplata se nastavlja bez promjena.';

  @override
  String get pauseOmiButton => 'Pauziraj Omi';

  @override
  String get continueDeletingButton => 'Nastavi brisanje';

  @override
  String get deleteFlowFeedbackTitle => 'Recite nam više';

  @override
  String get deleteFlowFeedbackSubtitle => 'Što bi Omi učinilo prikladnim za vas?';

  @override
  String get deleteFlowFeedbackHint => 'Neobavezno — vaše misli pomažu nam izgraditi bolji proizvod.';

  @override
  String get deleteFlowConfirmTitle => 'Izbrisati vaš račun?';

  @override
  String get deleteFlowConfirmSubtitle => 'Ovo se ne može poništiti, čak ni uz pomoć podrške.';

  @override
  String get deleteConsequenceSubscription => 'Bilo koja aktivna pretplata bit će otkazana.';

  @override
  String get deleteConsequenceNoRecovery => 'Vaš račun nije moguće vratiti — čak ni preko podrške.';

  @override
  String deletePendingRecordingsWarning(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Još se obrađuju $count snimke. Ako ih sada izbrišete, izgubit ćete ih.',
      one: 'Još se obrađuje 1 snimka. Ako je sada izbrišete, izgubit ćete je.',
    );
    return '$_temp0';
  }

  @override
  String deleteGracePeriodNotice(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: 'Ponovno se prijavite u roku od $days dana da biste vratili račun.',
      one: 'Ponovno se prijavite u roku od 1 dana da biste vratili račun.',
    );
    return '$_temp0';
  }

  @override
  String get deleteTypeToConfirm => 'Upišite DELETE za potvrdu';

  @override
  String get deleteConfirmationWord => 'DELETE';

  @override
  String get deleteAccountPermanently => 'Trajno izbriši račun';

  @override
  String get keepMyAccount => 'Zadrži moj račun';

  @override
  String get deleteAccountFailed => 'Brisanje vašeg računa nije uspjelo. Pokušajte ponovno.';

  @override
  String get planUpdate => 'Ažuriranje plana';

  @override
  String get upgradeYourPlan => 'Nadogradite svoj plan';

  @override
  String get youAreOnAPaidPlan => 'Na plaćenom ste planu.';

  @override
  String get chatTitle => 'Chat';

  @override
  String get chatMessages => 'poruka';

  @override
  String get unlimitedChatThisMonth => 'Neograničene poruke ovog mjeseca';

  @override
  String chatUsedOfLimitCompute(String used, String limit) {
    return '$used od $limit proračuna korišteno';
  }

  @override
  String chatUsedOfLimitMessages(String used, String limit) {
    return '$used od $limit poruka korišteno ovog mjeseca';
  }

  @override
  String chatUsageProgress(String used, String limit) {
    return '$used / $limit korišteno';
  }

  @override
  String get chatLimitReachedUpgrade => 'Dostignut limit chata. Nadogradite za više poruka.';

  @override
  String get chatLimitReachedTitle => 'Dostignut limit chata';

  @override
  String chatUsageDescription(String used, String limitDisplay, String plan) {
    return 'Koristili ste $used od $limitDisplay na planu $plan.';
  }

  @override
  String resetsInDays(int count) {
    return 'Resetira se za $count dana';
  }

  @override
  String resetsInHours(int count) {
    return 'Resetira se za $count sati';
  }

  @override
  String get resetsSoon => 'Uskoro se resetira';

  @override
  String get upgradePlan => 'Nadogradi plan';

  @override
  String get billingMonthly => 'Mjesečno';

  @override
  String get billingYearly => 'Godišnje';

  @override
  String savePercent(int percent) {
    return 'Uštedite ~$percent%';
  }

  @override
  String get popular => 'Popularno';

  @override
  String get currentPlan => 'Trenutni';

  @override
  String neoSubtitle(int count) {
    return '$count pitanja mjesečno';
  }

  @override
  String operatorSubtitle(int count) {
    return '$count pitanja mjesečno';
  }

  @override
  String chatUsageCost(String used, String limit) {
    return 'Chat: $used / $limit iskorišteno ovog mjeseca';
  }

  @override
  String chatUsageCostNoLimit(String used) {
    return 'Chat: $used iskorišteno ovog mjeseca';
  }

  @override
  String chatUsageMessages(String used, String limit) {
    return 'Chat: $used / $limit poruka ovog mjeseca';
  }

  @override
  String chatUsageMessagesNoLimit(String used) {
    return 'Chat: $used poruka ovog mjeseca';
  }

  @override
  String get chatQuotaSubtitle => 'AI chat messages used with Omi this month.';

  @override
  String get chatQuotaExceededReply =>
      'Dosegli ste svoj mjesečni limit. Nadogradite da nastavite razgovarati s Omi bez ograničenja.';

  @override
  String get voiceResponseAudio => 'Pročitaj Omijev odgovor naglas';

  @override
  String get voiceResponseMode => 'Glasovni odgovor';

  @override
  String get voiceResponseModeTitle => 'Kada izgovarati odgovore';

  @override
  String get voiceResponseOff => 'Isključeno';

  @override
  String get voiceResponseHeadphonesOnly => 'Samo slušalice';

  @override
  String get voiceResponseAlways => 'Uvijek';

  @override
  String get agreeAndContinue => 'Slažem se i nastavi';

  @override
  String get startVoiceRecording => 'Pokreni glasovno snimanje';

  @override
  String get startCallRecording => 'Pokreni snimanje poziva';

  @override
  String get mindMap => 'Mind Map';

  @override
  String get voiceMode => 'Glasovni način';

  @override
  String get quickActionAskOmi => 'Pitajte Omi bilo što';

  @override
  String get record => 'Snimi';

  @override
  String get stop => 'Zaustavi';

  @override
  String get recordWithPhoneMic => 'Snimaj telefonskim mikrofonom';

  @override
  String get recordWithPhoneMicSubtitle => 'Snimajte i transkribirajte mikrofonom ovog telefona';

  @override
  String get phoneCall => 'Telefonski poziv';

  @override
  String get phoneCallSubtitle => 'Snimajte poziv s transkripcijom uživo';

  @override
  String get searchActionItems => 'Pretraži zadatke';

  @override
  String get selectActionItems => 'Odaberi više';

  @override
  String chooseExportDestination(int count) {
    return 'Izvezi $count stavku/i u…';
  }

  @override
  String get bulkExportInProgress => 'Izvoz u tijeku…';

  @override
  String bulkExportSuccess(int count, String platform) {
    return 'Izvezeno $count u $platform';
  }

  @override
  String bulkExportPartial(int success, int total, String platform) {
    return 'Izvezeno $success od $total u $platform';
  }

  @override
  String get showCompletedTasks => 'Prikaži dovršene';

  @override
  String get hideCompletedTasks => 'Sakrij dovršene';

  @override
  String get selectAllTasksMenu => 'Odaberi sve';

  @override
  String get connectTaskAppToExport => 'Povežite aplikaciju za zadatke u Postavkama za izvoz';

  @override
  String get connectAction => 'Poveži';

  @override
  String get deselectAllTasksMenu => 'Poništi odabir svih';

  @override
  String get bulkExportAlreadyExported => 'Svi odabrani zadaci već su izvezeni';

  @override
  String get bulkDeleteFailed => 'Zadatke nije bilo moguće izbrisati. Pokušajte ponovno.';

  @override
  String get deleteRecap => 'Izbriši pregled';

  @override
  String get deleteRecapConfirmTitle => 'Izbrisati ovaj pregled?';

  @override
  String get deleteRecapConfirmBody =>
      'Ovaj pregled bit će trajno uklonjen. Izvorni razgovori toga dana nisu pogođeni.';

  @override
  String get deleteRecapAction => 'Izbriši';

  @override
  String get recapDeletedSnackbar => 'Pregled izbrisan';

  @override
  String get recapDeleteFailed => 'Pregled nije moguće izbrisati. Pokušajte ponovno kasnije.';

  @override
  String get syncStatusBackedUp => 'Sigurnosno kopirano';

  @override
  String get syncStatusBackingUp => 'Sinkronizacija…';

  @override
  String get syncStatusWaiting => 'Čeka sinkronizaciju';

  @override
  String get syncStatusAutoUploadOff => 'Automatski prijenos isključen';

  @override
  String get autoUploadOffCustomStt =>
      'Automatski prijenos je isključen jer koristite vlastiti pružatelj transkripcije. „Sinkroniziraj“ šalje ove snimke u Omi.';

  @override
  String get autoUploadOffAutoSync =>
      'Automatski prijenos je isključen jer je opcija „Automatska sinkronizacija“ isključena. „Sinkroniziraj“ šalje ove snimke u Omi.';

  @override
  String get syncStatusRetrying => 'Obrada nije uspjela — ponovni pokušaj';

  @override
  String get syncStatusFailed => 'Prijenos nije uspio';

  @override
  String get syncStatusFileUnavailable => 'Datoteka nije dostupna';

  @override
  String get noRecordingsYet => 'Još nema snimaka';

  @override
  String get syncInProgress => 'Sinkronizacija u tijeku';

  @override
  String get syncStatusUploaded => 'Učitano · obrađuje se na Omi';

  @override
  String get deleteWhileProcessingTitle => 'Još se obrađuje';

  @override
  String get deleteWhileProcessingMessage =>
      'Ova je snimka već prenesena i Omi je obrađuje. Brisanje ovdje uklanja kopiju s telefona. Ako obrada ne uspije, Omi neće moći ponovno pokušati s ovog telefona.';

  @override
  String get syncCardAllBackedUp => 'Sve snimke sinkronizirane';

  @override
  String syncCardReadyCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count snimaka spremno za sinkronizaciju',
      few: '$count snimke spremne za sinkronizaciju',
      one: '1 snimka spremna za sinkronizaciju',
    );
    return '$_temp0';
  }

  @override
  String get syncCardProcessing => 'Obrada u Omi…';

  @override
  String get syncCardWaitingInternet => 'Čekanje interneta';

  @override
  String syncCardNeedsAttention(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count snimaka zahtijeva pažnju',
      few: '$count snimke zahtijevaju pažnju',
      one: '$count snimka zahtijeva pažnju',
    );
    return '$_temp0';
  }

  @override
  String get syncFlowIntro =>
      'Snimke se prenose s vašeg uređaja na ovaj telefon i pohranjuju lokalno, a zatim učitavaju na Omijev poslužitelj gdje se transkribiraju i pretvaraju u razgovore.';

  @override
  String get syncStepUpload => 'Sinkronizacija';

  @override
  String get syncStepUploadDesc => 'Vaša snimka šalje se na Omijev poslužitelj';

  @override
  String get syncStepProcess => 'Transkripcija';

  @override
  String get syncStepProcessDesc => 'Omi pretvara zvuk u razgovor';

  @override
  String get syncStepBackedUp => 'Razgovor je spreman';

  @override
  String get syncStepBackedUpDesc => 'Pronađi ga u Razgovori';

  @override
  String get syncFailureFootnote => 'Ako obrada ne uspije, snimka se automatski ponavlja pri sljedećoj sinkronizaciji.';

  @override
  String get syncStatusConversationCreated => 'Razgovor stvoren';

  @override
  String get syncCardUploadingTitle => 'Slanje u Omi';

  @override
  String get syncCardDownloadingTitle => 'Preuzimanje s vašeg uređaja';

  @override
  String syncCardDownloadPercent(int percent) {
    return '$percent%';
  }

  @override
  String syncCardDownloadPercentSpeed(int percent, String speed) {
    return '$percent% · $speed KB/s';
  }

  @override
  String get syncStatusOnDevice => 'Na vašem uređaju';

  @override
  String get syncStatusDownloadingFromDevice => 'Preuzimanje s vašeg uređaja';

  @override
  String get noSyncedRecordingsYet => 'Još nema sinkroniziranih snimaka';

  @override
  String get morePaymentMethodsComingSoon => 'Uskoro stižu novi načini plaćanja';

  @override
  String get syncProcessingBackgroundHint => 'Ovo se nastavlja u pozadini — možete napustiti ovaj zaslon.';

  @override
  String get syncCardRateLimited =>
      'Dostignuto je ograničenje poštene upotrebe — sinkronizacija će se automatski nastaviti';

  @override
  String get syncCardThrottlePaused => 'Sinkronizacija je nakratko pauzirana — nastavit će se automatski';

  @override
  String get syncCardBackendBusy => 'Prijenos je zasad pauziran';

  @override
  String get syncCardPausedOnPhone => 'Vaš zvuk spremljen je na ovom telefonu.';

  @override
  String get unableToDetermineFirmwareVersion => 'Nije moguće utvrditi trenutnu verziju firmvera';

  @override
  String get applyCodeToCurrentPlan => 'Primijeni na trenutačni plan';

  @override
  String get monthlyProCodeOnly => 'Ovaj je kod za mjesečni plan Omi Pro.';

  @override
  String subscriptionCodeResult(String result) {
    String _temp0 = intl.Intl.selectLogic(
      result,
      {
        'applied': 'Kod je primijenjen na vaš trenutačni plan.',
        'refused': 'Ovaj kod nije moguće primijeniti. Provjerite kod i potreban plan.',
        'conflict': 'Kod je već iskorišten ili vaš plan već ima popust.',
        'rateLimited': 'Previše pokušaja. Pričekajte i pokušajte kasnije.',
        'other': 'Kod nije moguće primijeniti. Pokušajte ponovno.',
      },
    );
    return '$_temp0';
  }

  @override
  String get promoCode => 'Promo kod';

  @override
  String get enterPromoCode => 'Unesite promo kod';

  @override
  String get invalidPromotionCode => 'Nevažeći promo kod.';

  @override
  String get backgroundModeTitle => 'Pozadinski način rada';

  @override
  String get backgroundModeDescription => 'Zadržite Omi snimanje čak i kada je aplikacija potpuno zatvorena.';

  @override
  String get backgroundModeUnavailable =>
      'Pozadinski način nije dostupan jer nije povezan kompatibilan uređaj. Povežite Omi, OpenGlass ili Friend Pendant uređaj da biste koristili ovu značajku.';

  @override
  String get regenerateRecap => 'Ponovno generiraj sažetak';

  @override
  String get recapRegeneratedSnackbar => 'Sažetak je ponovno generiran';

  @override
  String get recapRegenerateFailed => 'Nije bilo moguće ponovno generirati sažetak. Pokušajte kasnije.';

  @override
  String get recapRegenerateCooldown => 'Pričekajte nekoliko sekundi prije ponovnog generiranja.';

  @override
  String get recapRegenerateNoConversations => 'Nema razgovora za sažimanje za ovaj dan.';

  @override
  String get syncCustomSttWarningTitle => 'Sinkronizacija koristi Omi transkripciju';

  @override
  String get syncCustomSttWarningMessage =>
      'Koristite vlastiti pružatelj transkripcije. Sinkronizacija ovih snimaka transkribira ih na Omijevim poslužiteljima i broje se u ograničenje transkripcije vašeg plana.';

  @override
  String get transcribeLaterTitle => 'Transkribiraj poslije';

  @override
  String get transcribeLaterDescription =>
      'Snimajte sada, transkribirajte kada želite. Do tada zvuk ostaje na vašem telefonu.';

  @override
  String get transcribeLaterNote =>
      'Radi s mikrofonom telefona te Omi i Limitless uređajima. Zvuk ostaje na tvom telefonu dok ga ne odlučiš prenijeti.';

  @override
  String get transcribeLaterStorageFull =>
      'Telefonu ponestaje prostora pa je snimanje pauzirano. Oslobodi prostor ili prenesi snimke i snimanje će se automatski nastaviti.';

  @override
  String get recordingMode => 'Način snimanja';

  @override
  String get captureModeLater => 'Kasnije';

  @override
  String get captureModeLiveDescription => 'Transkribiraj u stvarnom vremenu dok govoriš.';

  @override
  String get captureModeLaterDescription => 'Spremi zvuk sada i transkribiraj kad god želiš.';

  @override
  String get unmute => 'Uključi zvuk';

  @override
  String get newRecording => 'Novo snimanje';

  @override
  String get transcribeLaterPaused => 'Pauzirano — zvuk se ne snima';

  @override
  String get memoryThisDevice => 'Ovaj uređaj';

  @override
  String get memoryThisIphone => 'Ovaj iPhone';

  @override
  String get memoryThisPhone => 'Ovaj telefon';

  @override
  String get memoryProvenanceMac => 'Mac';

  @override
  String get memoryProvenanceIphone => 'iPhone';

  @override
  String get memoryProvenanceAndroid => 'Android';

  @override
  String get deviceTutorial => 'Kako koristiti Omi';

  @override
  String get deviceOnboardingAskQuestionTitle => 'Postavite Omiju pitanje';

  @override
  String get deviceOnboardingAskQuestionSubtitle =>
      'Jednom pritisnite gumb, izgovorite pitanje pa ponovno pritisnite kada završite';

  @override
  String get deviceOnboardingProcessingQuestion => 'Razmišljam…';

  @override
  String get deviceOnboardingListening => 'Slušanje…';

  @override
  String get deviceOnboardingTurnOffTitle => 'Isključivanje';

  @override
  String get deviceOnboardingTurnOnTitle => 'Uključivanje';

  @override
  String get deviceOnboardingTurnOffSubtitle => 'Držite gumb 3 sekunde';

  @override
  String get deviceOnboardingTurnOnSubtitle => 'Pritisnite gumb za ponovno uključivanje';

  @override
  String get deviceOnboardingHoldButtonHint => 'Čvrsto držite gumb dok se svjetlo ne ugasi';

  @override
  String get deviceOnboardingStatusConnected => 'Povezano';

  @override
  String get deviceOnboardingStatusConnectedDone => 'Povezano!';

  @override
  String get deviceOnboardingStatusDisconnected => 'Nije povezano';

  @override
  String get deviceOnboardingStatusTurningOff => 'Isključivanje…';

  @override
  String get deviceRecordingAfterSetup =>
      'Nakon postavljanja dvaput pritisnite tipku na uređaju Omi za početak snimanja.';

  @override
  String get deviceRecordingAutomatic => 'Uvijek uključeno';

  @override
  String get deviceRecordingAutomaticHint => 'Omi snima automatski.';

  @override
  String get deviceRecordingChoiceFailed =>
      'Nismo mogli potvrditi snima li Omi. Provjeri svoju vezu i pokušaj ponovno.';

  @override
  String get deviceRecordingChoiceTitle => 'Kada Omi treba snimati?';

  @override
  String get deviceRecordingOnDemand => 'Po potrebi';

  @override
  String get deviceRecordingOnDemandHint =>
      'Kad je telefon povezan, dvaput pritisnite tipku na uređaju Omi za pokretanje ili pauziranje snimanja.';

  @override
  String get deviceOnboardingDoubleTapTitle => 'Prilagodite dvostruki dodir';

  @override
  String get deviceOnboardingEndConversation => 'Završi razgovor';

  @override
  String get deviceOnboardingEndConversationDesc => 'Sprema ovaj razgovor i započinje novi';

  @override
  String get deviceOnboardingMuteUnmute => 'Isključi / uključi zvuk';

  @override
  String get deviceOnboardingMuteUnmuteDesc => 'Uključi ili isključi mikrofon';

  @override
  String get deviceOnboardingStarConversation => 'Označi tekući razgovor zvjezdicom';

  @override
  String get deviceOnboardingStarConversationDesc => 'Označi razgovor kao važan';

  @override
  String get deviceOnboardingSingleTapHint => 'To je bio jedan dodir – pokušajte brzo dodirnuti dvaput!';

  @override
  String get deviceOnboardingTryDoubleTap => 'Pokušajte sada! Dvaput dodirnite svoj Omi';

  @override
  String get deviceOnboardingContinue => 'Nastavi';

  @override
  String get deviceOnboardingFinish => 'Završi';

  @override
  String get deviceOnboardingIntroTitle => 'Upoznajte svoj Omi';

  @override
  String get deviceOnboardingIntroSubtitle => 'Kratki praktični vodič.';

  @override
  String get deviceOnboardingIntroDuration => 'Oko 2 minute';

  @override
  String quoteJumpToTime(String duration) {
    return 'Idi na $duration';
  }

  @override
  String get quoteShowSources => 'Prikaži izvore';

  @override
  String get jumpToLatestMessage => 'Idi na najnoviju poruku';

  @override
  String get latest => 'Najnovije';

  @override
  String get flashFirmware => 'Instaliraj firmver';

  @override
  String get pendantRecordingTitle => 'Snimanje na privjesku';

  @override
  String get pendantRecordingNote =>
      'Tvoj privjesak snima samostalno. Snimke se sinkroniziraju s telefonom dok je aplikacija otvorena.';

  @override
  String get pendantSyncingRecordings => 'Sinkronizacija snimaka s tvog privjeska…';

  @override
  String pendantMinutesStored(int minutes) {
    return '~$minutes min pohranjeno';
  }

  @override
  String get pendantStorageAlmostFull =>
      'Pohrana privjeska gotovo je puna — drži aplikaciju otvorenom radi sinkronizacije.';

  @override
  String get connectRayBanMeta => 'Poveži Ray-Ban Meta';

  @override
  String get raybanMetaSetupDescription =>
      'Koristite svoje Ray-Ban Meta naočale kao Omi uređaj za snimanje razgovora i vizualnog konteksta. Omi će otvoriti aplikaciju Meta AI za povezivanje vaših naočala.';

  @override
  String get raybanMetaOpenMetaAI => 'Poveži putem Meta AI';

  @override
  String get raybanMetaWaitingForMetaAI => 'Dovršite povezivanje u aplikaciji Meta AI, a zatim se vratite ovamo.';

  @override
  String get raybanMetaCheckAgain => 'Provjeri ponovno';

  @override
  String get raybanMetaAllowCamera => 'Dopusti kameru na naočalama';

  @override
  String get raybanMetaCameraExplanation =>
      'Omi koristi kameru vaših naočala za dodavanje fotografija u vaše razgovore. Ovaj korak možete preskočiti i koristiti samo zvuk.';

  @override
  String get raybanMetaSkipForNow => 'Preskoči za sada';

  @override
  String get raybanMetaAudioOnlyTitle => 'Ray-Ban Meta način rada samo sa zvukom';

  @override
  String get raybanMetaAudioOnlyExplanation =>
      'Ova verzija Omija može koristiti mikrofon vaših naočala putem Bluetooth veze. Za snimanje fotografija potrebna je Meta razvojna verzija Omija.';

  @override
  String get raybanMetaMusicPauseNote => 'Glazba na vašem telefonu pauzira se dok je mikrofon naočala u upotrebi.';

  @override
  String get raybanMetaContinue => 'Nastavi';

  @override
  String get raybanMetaCapturePhoto => 'Snimi fotografiju';

  @override
  String get raybanMetaPhotoRequested => 'Fotografija zatražena — pojavit će se u vašem razgovoru.';

  @override
  String get raybanMetaMicrophoneReady => 'Mikrofon spreman';

  @override
  String get raybanMetaImageCaptureReady => 'Snimanje slike spremno';

  @override
  String get raybanMetaImageCaptureUnavailable => 'Nedostupno u načinu rada samo sa zvukom';

  @override
  String get raybanMetaCamera => 'Kamera';

  @override
  String errorConnectingRayBanMeta(String error) {
    return 'Pogreška pri povezivanju s Ray-Ban Meta: $error';
  }

  @override
  String get deviceStorageTitle => 'Pohrana uređaja';

  @override
  String deviceStoragePercentFull(int percent) {
    return '$percent% popunjeno';
  }

  @override
  String deviceStorageUsedOfTotal(String used, String total) {
    return '$used od $total iskorišteno';
  }

  @override
  String deviceStorageFree(String free) {
    return '$free slobodno';
  }

  @override
  String get deviceStorageNearlyFull => 'Uređaj je gotovo pun — sinkronizirajte kako biste oslobodili prostor.';

  @override
  String get phoneMicOfflineFallbackMessage =>
      'Nema veze — snima se lokalno. Bit će transkribirano kad ponovno budeš na mreži.';

  @override
  String get dataEncryptedBanner =>
      'Vaši su podaci prema zadanim postavkama zaštićeni snažnom enkripcijom, a vi kontrolirate kako se pohranjuju i koriste.';

  @override
  String get sttModelAccuracy => 'Točnost';

  @override
  String get whisperModelSizeBase => 'Osnovni';

  @override
  String get cloudTranscription => 'Transkripcija u oblaku';

  @override
  String get sttProviderDeepgram => 'Deepgram';

  @override
  String get deleteOnDeviceModel => 'Obriši model';

  @override
  String get deleteOnDeviceModelConfirm => 'Obrisati ovaj model?';

  @override
  String get onDeviceModelDownloaded => 'Preuzeto';

  @override
  String get sttModelFaster => 'Brže';

  @override
  String get sttFilterAuto => 'Automatski';

  @override
  String get sttModelHigher => 'Više';

  @override
  String get whisperModelSizeLarge => 'Veliki';

  @override
  String get sttModelLower => 'Niže';

  @override
  String get whisperModelSizeMedium => 'Srednji';

  @override
  String get onDeviceModelDeleted => 'Model obrisan';

  @override
  String get onDeviceModelDownloadFailed => 'Preuzimanje modela nije uspjelo';

  @override
  String get onDeviceModelDownloadFailedDesc => 'Preuzimanje Whisper modela nije uspjelo. Pokušajte ponovno.';

  @override
  String get onDeviceModelDownloadSuccess => 'Model preuzet';

  @override
  String get onDeviceModelDownloadSuccessDesc => 'Whisper model uspješno je preuzet';

  @override
  String get onDeviceModelSize => 'Veličina modela';

  @override
  String get sttNone => 'Nijedan';

  @override
  String get onDeviceTranscription => 'Transkripcija na uređaju';

  @override
  String get onDeviceTranscriptionDesc => 'Transkripcija se obrađuje lokalno na vašem uređaju';

  @override
  String get sttModelSlower => 'Sporije';

  @override
  String get whisperModelSizeSmall => 'Mali';

  @override
  String get sttProviderSoniox => 'Soniox';

  @override
  String get speechToTextProvider => 'Pružatelj usluge govora u tekst';

  @override
  String get speechToTextProviderDesc => 'Odaberite uslugu koja se koristi za transkripciju';

  @override
  String get sttProviderSpeechmatics => 'Speechmatics';

  @override
  String get sttModelSpeed => 'Brzina';

  @override
  String get whisperModelSizeTiny => 'Sićušni';

  @override
  String get transcriptionLanguage => 'Jezik transkripcije';

  @override
  String get transcriptionLanguageDesc => 'Odaberite jezik za transkripciju govora';

  @override
  String get whisperModel => 'Whisper model';

  @override
  String get whisperModelDesc => 'Odaberite model za transkripciju na uređaju';

  @override
  String get downgradeToFreemiumTitle => 'Prijeći na besplatni plan?';

  @override
  String get downgradeLimitationsHeading => 'Susrest ćete se sa sljedećim ograničenjima:';

  @override
  String get downgradeLimitBattery => '7x veća potrošnja baterije';

  @override
  String get downgradeLimitQuality => '30% slabija kvaliteta transkripcije';

  @override
  String get downgradeLimitDelay => 'Kašnjenje od 5-7 sekundi';

  @override
  String get downgradeLimitSpeakers => 'Nije moguće prepoznati govornike';

  @override
  String get downgradeAnyway => 'Ipak prijeđi na niži plan';

  @override
  String get googleCalendarNotConnected => 'Google Calendar nije povezan';

  @override
  String get googleCalendarConnectPrompt =>
      'Povežite svoj Google Calendar kako biste razgovore povezali s događajima u kalendaru.';

  @override
  String linkedToEvent(String title) {
    return 'Povezano s „$title”';
  }

  @override
  String get failedToLinkCalendarEvent => 'Povezivanje s događajem u kalendaru nije uspjelo';

  @override
  String get thanksForYourFeedback => 'Hvala na povratnoj informaciji!';

  @override
  String get copyMessage => 'Kopiraj poruku';

  @override
  String get searchSettings => 'Pretraži postavke';

  @override
  String get errorLoadingAudio => 'Greška pri učitavanju zvuka';

  @override
  String get rayBanMetaMicPickerTitle => 'Odaberite mikrofon Ray-Ban Meta';

  @override
  String get rayBanMetaMicPickerDescription =>
      'Odaberite Bluetooth mikrofon naočala. Glazba se pauzira dok ga Omi koristi.';

  @override
  String get rayBanMetaMicPickerEmpty =>
      'Nije pronađen nijedan Bluetooth mikrofon. Povežite naočale u postavkama iPhonea pa pokušajte ponovno.';

  @override
  String get rayBanMetaMicPickerLoadError =>
      'Bluetooth mikrofoni nisu se mogli učitati. Provjerite je li Bluetooth uključen pa pokušajte ponovno.';

  @override
  String get rayBanMetaMicPickerConnectError =>
      'Povezivanje s tim mikrofonom nije uspjelo. Provjerite je li povezan u postavkama iPhonea.';

  @override
  String get syncStatusTooOld => 'Prestaro za sinkronizaciju — Omi ga ne može prihvatiti';

  @override
  String get planSheetChooseYourPlan => 'Odaberite plan koji vam odgovara.';

  @override
  String get availableOnMacMobileWeb => 'Dostupno na Macu, mobitelu i webu';

  @override
  String get popularBadge => 'POPULARNO';

  @override
  String get worksOnDesktop => 'Radi na računalu';

  @override
  String get noDesktopAccess => 'Ne radi na računalu';

  @override
  String annualBillingSummary(int months, String price) {
    return '$months mjeseci / $price';
  }

  @override
  String monthsFreeBadge(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count mjeseci besplatno',
      few: '$count mjeseca besplatno',
      one: '$count mjesec besplatno',
    );
    return '$_temp0';
  }

  @override
  String get freemiumLimitsIntro =>
      'Omi je besplatan, ali besplatna inačica ima ograničenja koja utječu na vaše iskustvo:';

  @override
  String get downgradeLimitDelayNotRealTime => 'Kašnjenje od 5-7 sekundi (nije u stvarnom vremenu)';

  @override
  String get downgradeToFreemiumAction => 'Prijeđite na besplatnu inačicu';

  @override
  String get getFreeUnlimitedAccess => 'Dobijte Omi Pro besplatno';

  @override
  String get shareDataForTraining => 'Podijelite podatke za treniranje';

  @override
  String get yourRequestUnderReview => 'Vaš je zahtjev u pregledu';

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
  String get askAboutThisConversation => 'Pitaj o ovome';

  @override
  String get sendRawAudioToOmi => 'Šalji neobrađeni zvuk u Omi';

  @override
  String get sendRawAudioToOmiDescription =>
      'Ako ovo isključite, kopija zvuka uživo više se neće slati uz prijepis vašeg davatelja usluge. Glasovna pitanja i druge značajke i dalje mogu slati zvuk servisu Omi.';

  @override
  String get findDevice => 'Pronađi';

  @override
  String get diagnosticsShareFailed => 'Dijagnostiku nije bilo moguće podijeliti. Pokušaj ponovno.';

  @override
  String get appDisabledTitle => 'Ova je aplikacija onemogućena i ne može se instalirati.';

  @override
  String get appDisabledWebhookFailures =>
      'Njezina krajnja točka nije radila 72 sata zaredom pa je isporuka zaustavljena.';

  @override
  String get appDisabledGeneric => 'Onemogućila ju je Omi.';

  @override
  String get appDisabledOwnerHint =>
      'Najprije popravi krajnju točku — ponovno omogućivanje iznova provjerava svaki konfigurirani URL.';

  @override
  String get appReEnable => 'Ponovno omogući';

  @override
  String get appReEnableFailedTitle => 'Ponovno omogućivanje nije uspjelo';

  @override
  String get appReEnableFailedBody => 'Ovu aplikaciju nije bilo moguće ponovno omogućiti. Pokušaj ponovno.';

  @override
  String appDisabledOn(String date) {
    return 'Onemogućeno $date.';
  }

  @override
  String appDisabledLastError(String error) {
    return 'Posljednja pogreška: $error.';
  }

  @override
  String get prerecordedTranscript => 'Unaprijed snimljeno';

  @override
  String get pendantRecordingSyncBlocked =>
      'Pendant još uvijek snima pa se pohranjeni zvuk ne može prenijeti. Pritisnite gumb na Pendantu da zaustavite snimanje, a zatim ponovno sinkronizirajte.';

  @override
  String get pendantFullSyncBlocked =>
      'Pohrana Pendanta je puna i još je u načinu snimanja, pa se pohranjeni zvuk ne može prenijeti. Pritisnite gumb na Pendantu da zaustavite snimanje, a zatim ponovno sinkronizirajte.';

  @override
  String speechProfileOwnerTitle(String name) {
    return 'Glasovni profil: $name';
  }

  @override
  String get play => 'Reproduciraj';

  @override
  String get redo => 'Snimi ponovno';

  @override
  String get answerWithYourVoice => 'Odgovorite glasom:';

  @override
  String get speechProfileTopicLocation => 'Gdje živite?';

  @override
  String get speechProfileTopicWork => 'Čime se bavite?';

  @override
  String get speechProfileTopicGoal => 'Koji je vaš dugoročni cilj?';

  @override
  String get transcriptionNoAudio => 'Transkripcija ne prima zvuk';

  @override
  String get tapPlusToStartRecording => 'Dodirnite gumb za snimanje za početak snimanja';

  @override
  String get chatBlockTask => 'Zadatak';

  @override
  String get chatBlockGoal => 'Cilj';

  @override
  String get chatBlockConversation => 'Razgovor';

  @override
  String get chatBlockMemory => 'Sjećanje';

  @override
  String get chatBlockPerson => 'Osoba';

  @override
  String get chatBlockUndone => 'Poništeno';

  @override
  String get chatBlockUndoFailed => 'Ova promjena nije se mogla poništiti';

  @override
  String get chatBlockQuestion => 'Pitanje';

  @override
  String get chatBlockOpenInGoals => 'Otvori u Ciljevima';

  @override
  String get chatBlockOpenConversation => 'Otvori razgovor';

  @override
  String get chatBlockOpenInMemories => 'Otvori u Sjećanjima';

  @override
  String get chatBlockUnavailable => 'Više nije dostupno';

  @override
  String get chatBlockRecommendedNextSteps => 'Preporučeni sljedeći koraci';

  @override
  String get couldNotLoadMemories => 'Nije moguće učitati uspomene';

  @override
  String get couldNotLoadKnowledgeGraph => 'Nije moguće učitati graf znanja';

  @override
  String get speechToTextUnavailableDesc =>
      'Pretvaranje govora u tekst trenutačno nije dostupno. Provjerite internetsku vezu i postavke prepoznavanja govora na uređaju pa pokušajte ponovno.';

  @override
  String get speechProfileEnrollmentPrompt => 'Kako bi Omi znao koji je vaš glas — govorite oko 5 sekundi o bilo čemu.';

  @override
  String get home => 'Početna';

  @override
  String get failedToUpdateBaselineStatus => 'Nije moguće ažurirati ovu uspomenu. Pokušajte ponovo.';

  @override
  String get unstarConversation => 'Ukloni zvjezdicu s razgovora';

  @override
  String get moreOptions => 'Više opcija';

  @override
  String get filterByDate => 'Filtriraj po datumu';

  @override
  String get memoryGraph => 'Graf sjećanja';

  @override
  String voiceRecognitionStatus(String status) {
    String _temp0 = intl.Intl.selectLogic(
      status,
      {
        'ready': 'Glas je spreman za prepoznavanje',
        'saved_sample_awaiting_embedding': 'Uzorak je spremljen, čeka obradu glasa',
        'not_learned': 'Glas nije naučen',
        'other': 'Status glasa nije poznat',
      },
    );
    return '$_temp0';
  }

  @override
  String get tagSpeakerIncludingLaterSpeech => 'Označi i kasniji govor ovog govornika';

  @override
  String get updateSummaryWithNewNames => 'Ažuriraj sažetak s novim imenima';

  @override
  String get syncStatusUnsupportedAudio => 'Zvuk se ne može pročitati — sinkronizacija nije moguća';

  @override
  String chatStarterPrompt(String kind) {
    String _temp0 = intl.Intl.selectLogic(
      kind,
      {
        'capabilities': 'Što možeš učiniti za mene?',
        'goal': 'Pomozi mi postaviti cilj',
        'activity': 'Sažmi moje nedavne aktivnosti',
        'improve': 'Kako mogu napredovati?',
        'other': '',
      },
    );
    return '$_temp0';
  }

  @override
  String get nextWeek => 'Sljedeći tjedan';

  @override
  String get clearSearch => 'Očisti pretragu';

  @override
  String get filterBySpeaker => 'Filtriraj po govorniku';

  @override
  String get notNow => 'Ne sada';

  @override
  String get discard => 'Odbaci';

  @override
  String get keepEditing => 'Nastavi uređivati';

  @override
  String get discardChangesTitle => 'Odbaciti promjene?';

  @override
  String get discardChangesMessage => 'Vaše nespremljene promjene bit će izgubljene.';

  @override
  String get pause => 'Pauza';

  @override
  String deleteConversationsTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Izbrisati razgovore ($count)?',
      one: 'Izbrisati 1 razgovor?',
    );
    return '$_temp0';
  }

  @override
  String get deleteConversationsMessage =>
      'Brišu se i povezani zadaci, audiosnimke i uspomene. Uspomene koje ste napisali ili uredili ostaju.';

  @override
  String conversationsDeletedCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Izbrisano razgovora: $count',
      one: '1 razgovor izbrisan',
    );
    return '$_temp0';
  }

  @override
  String conversationsMovedCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Premješteno razgovora: $count',
      one: 'Premješten 1 razgovor',
    );
    return '$_temp0';
  }

  @override
  String get failedToMoveConversations => 'Premještanje razgovora nije uspjelo';

  @override
  String discardedConversationTitle(String duration) {
    return 'Odbačeno · $duration';
  }

  @override
  String get noConversationsHeroMessage =>
      'Razgovori koje snimite pojavljuju se ovdje. Dodirnite gumb za snimanje na početnoj za snimanje prvog.';

  @override
  String get conversationMap => 'Karta razgovora';

  @override
  String conversationCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Razgovora: $count',
      one: '1 razgovor',
    );
    return '$_temp0';
  }

  @override
  String taskCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Zadataka: $count',
      one: '1 zadatak',
    );
    return '$_temp0';
  }

  @override
  String get skipBack10Seconds => 'Natrag 10 sekundi';

  @override
  String get skipForward10Seconds => 'Naprijed 10 sekundi';

  @override
  String get failedToShareRecap => 'Dijeljenje sažetka nije uspjelo';

  @override
  String get captureOfflineBuffering => 'Izvan mreže, međuspremanje';

  @override
  String captureOfflineBufferingFor(int minutes) {
    return 'Izvan mreže, međuspremanje · $minutes min';
  }

  @override
  String get memoryDetailsTitle => 'Sjećanje';

  @override
  String get editMemoryTitle => 'Uredi sjećanje';

  @override
  String get newMemoryTitle => 'Novo sjećanje';

  @override
  String get memoryReadOnlyHint => 'Ovo sjećanje čuva se kao povijest i ne može se uređivati.';

  @override
  String get openConversation => 'Otvori razgovor';

  @override
  String get memoryGraphTitle => 'Graf sjećanja';

  @override
  String get memoryReviewTitle => 'Što sam danas naučio';

  @override
  String get memoryReviewRight => 'Točno';

  @override
  String get memoryReviewWrong => 'Netočno';

  @override
  String get memoryReviewFix => 'Ispravi';

  @override
  String get memoryReviewConfirmed => 'Potvrđeno.';

  @override
  String get memoryReviewDropped => 'Uklonjeno iz tvojih uspomena.';

  @override
  String get memoryReviewUpdated => 'Ažurirano.';

  @override
  String get memoryReviewSaveFailed => 'Spremanje nije uspjelo, pokušajte ponovno';

  @override
  String get indentTask => 'Uvuci';

  @override
  String get outdentTask => 'Izvuci';

  @override
  String get goalDeleted => 'Cilj je izbrisan';

  @override
  String get sharedTasksAcceptFailed => 'Nije moguće prihvatiti ove zadatke. Možda ste već prihvatili ovo dijeljenje.';

  @override
  String get pausePlayback => 'Pauza';

  @override
  String get deleteSample => 'Izbriši uzorak';

  @override
  String get deletePersonTitle => 'Izbrisati osobu?';

  @override
  String get deletePersonLabel => 'Izbriši osobu';

  @override
  String get noPeopleYet => 'Još nema osoba';

  @override
  String deleteTasksTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Izbrisati zadatke ($count)?',
      one: 'Izbrisati 1 zadatak?',
    );
    return '$_temp0';
  }

  @override
  String tasksCountLabel(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Zadataka: $count',
      one: '1 zadatak',
    );
    return '$_temp0';
  }

  @override
  String homeUnresolvedTasks(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Nedovršeni zadaci: $count',
      one: 'Imate 1 nedovršen zadatak',
    );
    return '$_temp0';
  }

  @override
  String sharedTasksAdded(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Dodano zadataka na vaš popis: $count',
      one: 'Dodan je 1 zadatak na vaš popis',
    );
    return '$_temp0';
  }

  @override
  String sharedTasksAddButton(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Dodaj zadatke ($count)',
      one: 'Dodaj 1 zadatak',
    );
    return '$_temp0';
  }

  @override
  String sharedTasksTitle(String name, int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'zadatke ($count)',
      one: '1 zadatak',
    );
    return '$name je podijelio/la $_temp0';
  }

  @override
  String exportedToPlatform(String platform) {
    return 'Izvezeno u $platform';
  }

  @override
  String taskDueDate(String date) {
    return 'Rok: $date';
  }

  @override
  String get linkEvent => 'Poveži događaj';

  @override
  String get noCalendarEventsNearby => 'Oko ovog vremena nema događaja u kalendaru.';

  @override
  String get suggestedEvent => 'Predloženo';

  @override
  String get openInGoogleCalendar => 'Otvori u Google kalendaru';

  @override
  String get shareWithAttendees => 'Podijeli sa sudionicima';

  @override
  String get unlinkCalendarEvent => 'Ukloni vezu s događajem';

  @override
  String meetingNotesSubject(String title) {
    return 'Bilješke: $title';
  }

  @override
  String get previousResult => 'Prethodni rezultat';

  @override
  String get nextResult => 'Sljedeći rezultat';

  @override
  String get playFromHere => 'Reproduciraj odavde';

  @override
  String get shareConversationQuestion => 'Podijeliti razgovor?';

  @override
  String get conversationTasksEmptyMessage => 'Zadaci iz ovog razgovora pojavit će se ovdje.';

  @override
  String get noPendingTasks => 'Nema zadataka na čekanju';

  @override
  String nCompleted(int count) {
    return 'Dovršeno: $count';
  }

  @override
  String get identifySpeaker => 'Označi govornika';

  @override
  String get couldNotLoadCheckout => 'Stranica za plaćanje nije se mogla učitati. Provjerite vezu i pokušajte ponovno.';

  @override
  String get phoneFreeCallLimitReached =>
      'Dosegnuto je mjesečno ograničenje besplatnih poziva. Resetira se sljedeći mjesec.';

  @override
  String get couldNotLoadImportHistory => 'Povijest uvoza nije se mogla učitati';

  @override
  String get phoneCallButton => 'Nazovi';

  @override
  String get searchContacts => 'Pretraži kontakte';

  @override
  String get phoneContactsAccessTitle => 'Dopusti pristup kontaktima';

  @override
  String get phoneSelectCountryTitle => 'Odaberi državu';

  @override
  String get phoneNoVerifiedNumbersTitle => 'Nema potvrđenih brojeva';

  @override
  String get phoneNoVerifiedNumbersMessage => 'Potvrdite svoj broj za pozive putem Omija.';

  @override
  String get phoneDeleteNumberFailed => 'Broj nije moguće izbrisati';

  @override
  String get forgetDeviceConfirmTitle => 'Zaboraviti uređaj?';

  @override
  String get forgetDeviceConfirmMessage => 'Omi se više neće povezivati s ovim uređajem.';

  @override
  String get deviceForgottenMessage => 'Uređaj je zaboravljen';

  @override
  String get unpairDeviceConfirmTitle => 'Poništiti uparivanje uređaja?';

  @override
  String get rollBack => 'Vrati';

  @override
  String dataRateKbps(String rate) {
    return '$rate kbps';
  }

  @override
  String get diagnosticsExportTitle => 'Dijagnostika Omi uređaja';

  @override
  String get diagnosticsFailBadge => 'Neuspjelo';

  @override
  String diagnosticsReconnectedIn(String duration) {
    return 'ponovno povezano za $duration';
  }

  @override
  String timeCompactDays(int count) {
    return '${count}d';
  }

  @override
  String durationAgo(String duration) {
    return 'prije $duration';
  }

  @override
  String get sttLanguageFollowsPrimary => 'Prati vaš primarni jezik';

  @override
  String get creatorPayouts => 'Isplate kreatorima';

  @override
  String get sttLanguageOverride => 'Promijeni';

  @override
  String get sttUsePrimaryLanguage => 'Koristi primarni jezik';

  @override
  String sttPrimaryLanguageUnsupported(String language, String fallback) {
    return 'Ovaj pružatelj ne podržava $language, pa koristi $fallback.';
  }

  @override
  String deviceRamBelowMinimum(String ram) {
    return 'Otkriveni RAM: $ram GB. Preporučeni minimum: 4 GB.';
  }

  @override
  String olderIphoneModelDetected(String model) {
    return 'Otkriveni model: $model (stariji od iPhone XS). Prepoznavanje na uređaju može biti sporije.';
  }

  @override
  String get copyLogs => 'Kopiraj zapisnike';

  @override
  String get openProviderDocs => 'Otvori dokumentaciju';

  @override
  String get getApiKey => 'Nabavi API ključ';

  @override
  String get showApiKey => 'Prikaži API ključ';

  @override
  String get hideApiKey => 'Sakrij API ključ';

  @override
  String removeVocabularyWord(String word) {
    return 'Ukloni $word';
  }

  @override
  String vocabularyWordCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count riječi',
      one: '1 riječ',
    );
    return '$_temp0';
  }

  @override
  String phoneFreeCallsRemaining(int remaining, int limit) {
    return 'Preostalo $remaining od $limit besplatnih poziva ovog mjeseca';
  }

  @override
  String phoneFreeCallsRemainingWithMax(int remaining, int limit, int minutes) {
    return 'Preostalo $remaining od $limit besplatnih poziva ovog mjeseca · do $minutes min svaki';
  }

  @override
  String get appCreators => 'Kreatori aplikacija';

  @override
  String get homeScreen => 'Početni zaslon';

  @override
  String get phoneCalls => 'Telefonski pozivi';

  @override
  String get vadGate => 'VAD Gate';

  @override
  String get vadGateDescription => 'Preskače tihi zvuk prije transkripcije radi smanjenja troškova.';

  @override
  String get flashCustomFirmware => 'Instaliraj prilagođeni firmver';

  @override
  String get flashCustomFirmwareDescription => 'Instalirajte prilagođene verzije firmvera';

  @override
  String get selectFirmwareZip => 'Odaberite ZIP datoteku firmvera';

  @override
  String get customFirmwareWarning =>
      'Prilagođeni firmver može trajno oštetiti uređaj. Provjerite je li ovo ispravna verzija Omi firmvera i ne prekidajte vezu tijekom ažuriranja.';

  @override
  String get firmwareFlashed => 'Firmver je instaliran';

  @override
  String get deviceWillRestart => 'Uređaj će se ponovno pokrenuti.';

  @override
  String get exportFailedTryAgain => 'Izvoz nije uspio. Pokušajte ponovno.';

  @override
  String firmwareFlashTarget(String deviceName) {
    return 'Uređaj: $deviceName';
  }

  @override
  String get keepSubscription => 'Zadrži pretplatu';

  @override
  String get couldNotLoadPage => 'Stranicu nije moguće učitati. Provjerite vezu i pokušajte ponovno.';

  @override
  String leaveFlowStepOf(int current, int total) {
    return 'Korak $current od $total';
  }

  @override
  String get sharedTasksLinkExpired => 'Ovi zajednički zadaci nisu pronađeni ili je poveznica istekla.';

  @override
  String get sharedTasksUnknownSender => 'Netko';

  @override
  String get allow => 'Dopusti';

  @override
  String get permissionAllowed => 'Dopušteno';

  @override
  String get permissionBlockedHint => 'Isključeno u Postavkama. Dopustite to tamo da biste ovo koristili.';

  @override
  String get useDifferentAccount => 'Koristi drugi račun';

  @override
  String onboardingStepOf(int current, int total) {
    return 'Korak $current od $total';
  }

  @override
  String get onboardingCompleteMessage =>
      'Ostavite Omi da radi nekoliko dana. Vaši razgovori, uspomene i zadaci počet će se popunjavati.';

  @override
  String get cantFindDeviceHint =>
      'Ne možete pronaći uređaj? Provjerite je li uključen i blizu telefona pa ponovno pretražite.';

  @override
  String get scanAgain => 'Ponovno pretraži';

  @override
  String get howToPair => 'Kako upariti';

  @override
  String get contactSupportAction => 'Kontaktiraj podršku';

  @override
  String deviceOfflineWakeHint(String deviceName) {
    return '$deviceName nije na mreži. Pritisnite njegovu tipku da ga probudite pa pokušajte ponovno.';
  }

  @override
  String batteryLevelSemantics(int level) {
    return 'Baterija $level %';
  }

  @override
  String get updateOmiGlassFirmware => 'Ažuriraj OmiGlass firmver';

  @override
  String get deviceConnecting => 'Povezivanje…';

  @override
  String get recordOptionsTip => 'Savjet: dodirnite strelicu na gumbu za snimanje da biste snimili telefonski poziv.';

  @override
  String get firmwareUpdateFailedTitle => 'Ažuriranje nije uspjelo';

  @override
  String get firmwareUpdateFailedMessage =>
      'Ažuriranje nije dovršeno. Uređaj je i dalje na trenutačnom firmveru i siguran je za upotrebu. Držite ga napunjenim i blizu telefona pa pokušajte ponovno.';

  @override
  String get firmwareDownloadFailedMessage =>
      'Ažuriranje se nije moglo preuzeti i uređaj nije promijenjen. Provjerite internetsku vezu pa pokušajte ponovno.';

  @override
  String get firmwareBatteryUnavailable =>
      'Razina baterije još nije dostupna. Pričekajte trenutak i ponovno se povežite ako se stanje ne promijeni.';

  @override
  String firmwareBatteryTooLow(int level) {
    return 'Baterija je na $level %. Prije ažuriranja napunite uređaj na najmanje 30 %.';
  }

  @override
  String get startUpdate => 'Pokreni ažuriranje';

  @override
  String get otaNotSupported => 'Ovaj firmver ne može se ažurirati putem Wi-Fi mreže.';

  @override
  String otaConnectFailed(String deviceName) {
    return 'Povezivanje s uređajem $deviceName nije uspjelo. Držite ga uključenim i blizu pa pokušajte ponovno.';
  }

  @override
  String get otaUpdateUnavailable => 'Ovo ažuriranje trenutačno nije dostupno. Pokušajte kasnije.';

  @override
  String get otaStarting => 'Pokretanje ažuriranja…';

  @override
  String get otaStartFailed =>
      'Ažuriranje nije moguće pokrenuti. Provjerite naziv i lozinku Wi-Fi mreže pa pokušajte ponovno.';

  @override
  String otaRebooting(String deviceName) {
    return '$deviceName se ponovno pokreće s novim firmverom.';
  }

  @override
  String get otaUpdateCancelled => 'Ažuriranje je otkazano';

  @override
  String get cancelUpdate => 'Otkaži ažuriranje';

  @override
  String get otaKeepNearby => 'Tijekom ažuriranja držite uređaj uključenim i blizu i ne zatvarajte aplikaciju.';

  @override
  String get otaWifiConnecting => 'Povezivanje s Wi-Fi mrežom…';

  @override
  String get otaWifiConnected => 'Povezano s Wi-Fi mrežom';

  @override
  String get otaWifiFailed => 'Povezivanje s Wi-Fi mrežom nije uspjelo. Provjerite naziv mreže i lozinku.';

  @override
  String get otaDownloadFailed => 'Preuzimanje firmvera nije uspjelo. Provjerite Wi-Fi vezu i pokušajte ponovno.';

  @override
  String get otaInstallFailed => 'Instalacija nije uspjela. Uređaj je i dalje na trenutačnom firmveru.';

  @override
  String otaUpdatedMessage(String deviceName) {
    return '$deviceName je ažuriran i sam će se ponovno pokrenuti.';
  }

  @override
  String get showPassword => 'Prikaži lozinku';

  @override
  String get hidePassword => 'Sakrij lozinku';

  @override
  String get appNotFoundOrRemoved => 'Ova aplikacija više nije dostupna';

  @override
  String get startupFailedTitle => 'Omi se nije uspio pokrenuti';

  @override
  String get startupFailedMessage =>
      'Nešto je pošlo po zlu tijekom pokretanja Omija. Provjerite vezu, a zatim pokušajte ponovno.';

  @override
  String get startupFailedConfigMessage =>
      'Ova verzija Omija ima problem s konfiguracijom. Nije riječ o problemu s vašim uređajem. Kontaktirajte podršku i priložite detalje u nastavku.';

  @override
  String get discardRecordingTitle => 'Odbaciti snimanje?';

  @override
  String get discardRecordingMessage => 'Vaš uzorak glasa još nije spremljen. Ako sada izađete, bit će odbačen.';

  @override
  String get keepRecording => 'Nastavi snimanje';

  @override
  String get view => 'Prikaži';

  @override
  String appDataAccessTitle(String appName) {
    return 'Dopustiti pristup aplikaciji $appName?';
  }

  @override
  String appDataAccessMessage(String appName) {
    return '$appName će primati vaše razgovore, uspomene i snimke na poslužitelju svog razvojnog programera. Omi nije odgovoran za to kako se ti podaci ondje koriste.';
  }

  @override
  String appDisabledNamed(String appName) {
    return '$appName je onemogućena';
  }

  @override
  String appRatingCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count ocjena',
      one: '1 ocjena',
    );
    return '$_temp0';
  }

  @override
  String previewImageLabel(int index, int total) {
    return 'Snimka zaslona $index od $total';
  }

  @override
  String chatWithApp(String appName) {
    return 'Razgovor s $appName';
  }

  @override
  String appSettingsLabel(String appName) {
    return 'Postavke aplikacije $appName';
  }

  @override
  String get appOptions => 'Opcije aplikacije';

  @override
  String get cancelSubscriptionKeepAccessMessage => 'Pristup ćete zadržati do kraja trenutačnog obračunskog razdoblja.';

  @override
  String get chatSendMessage => 'Pošalji poruku';

  @override
  String get chatAddAttachment => 'Dodaj privitak';

  @override
  String get removeAttachment => 'Ukloni privitak';

  @override
  String get chatRemoveSelectedText => 'Ukloni citirani tekst';

  @override
  String get chatOfflineHint => 'Niste na mreži. Ponovno se povežite da biste slali poruke.';

  @override
  String get chatReplyFailed => 'Omi nije mogao odgovoriti. Provjerite vezu i pokušajte ponovno.';

  @override
  String disableAppNamed(String appName) {
    return 'Onemogući $appName';
  }

  @override
  String get whatWentWrong => 'Što nije u redu?';

  @override
  String get selectAReason => 'Odaberite razlog';

  @override
  String get submit => 'Pošalji';

  @override
  String get feedbackReasonTooVerbose => 'Previše opširno';

  @override
  String get feedbackReasonIncorrect => 'Netočno ili izmišljeno';

  @override
  String get feedbackReasonNotHelpful => 'Nekorisno ili nevažno';

  @override
  String get feedbackReasonIgnoredInstructions => 'Nije slijedio upute';

  @override
  String get additionalFeedbackOptional => 'Dodatne povratne informacije (neobavezno)';

  @override
  String get helpful => 'Korisno';

  @override
  String daySummaryForDate(String date) {
    return 'Sažetak dana · $date';
  }

  @override
  String get chatStarterYesterday => 'Što sam radio jučer?';

  @override
  String get chatStarterDoDifferently => 'Što bih danas mogao učiniti drugačije?';

  @override
  String get chatStarterTeachMe => 'Možeš li me naučiti nešto novo?';

  @override
  String get thinking => 'Razmišljam';

  @override
  String get couldNotLoadWhatsNew => 'Nije moguće učitati novosti';

  @override
  String get githubRepositoryUrl => 'URL GitHub repozitorija';

  @override
  String get githubRepositoryUrlHint => 'Poveznica na repozitorij izvornog koda aplikacije';

  @override
  String get triggerEvents => 'Okidački događaji';

  @override
  String get noAppsInCategoryYet => 'Još nema aplikacija u ovoj kategoriji';

  @override
  String get scopes => 'Opsezi';

  @override
  String get aiAppGeneratorBannerTitle => 'Izradite aplikaciju pomoću AI-ja jednim dodirom';

  @override
  String get refreshManifest => 'Osvježi manifest';

  @override
  String versionLabel(String version) {
    return 'Verzija $version';
  }

  @override
  String appUsersCount(int count) {
    return '$count+ korisnika';
  }

  @override
  String get discovery => 'Otkriće';

  @override
  String get chatBlockShowMore => 'Prikaži više';

  @override
  String get chatBlockShowLess => 'Prikaži manje';

  @override
  String get triggerEvent => 'Događaj okidača';

  @override
  String get webhookUrl => 'URL webhooka';

  @override
  String get appHomeUrl => 'URL početne stranice aplikacije';

  @override
  String get authUrl => 'URL za autentifikaciju';

  @override
  String get setupCompletedUrl => 'URL dovršetka postavljanja';

  @override
  String get chatToolsManifestUrl => 'URL manifesta alata za chat';

  @override
  String get invalidWebhookUrlError => 'Unesite valjani URL webhooka';

  @override
  String get githubRepositoryUrlRequired => 'URL GitHub repozitorija je obavezan';

  @override
  String get removeScreenshot => 'Ukloni snimku zaslona';

  @override
  String get addScreenshot => 'Dodaj snimku zaslona';

  @override
  String get aiGenRegenerateIcon => 'Ponovno generiraj ikonu';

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
  String get generateDescription => 'Generiraj opis';

  @override
  String get selectImageFileTitle => 'Odaberite datoteku slike';

  @override
  String get selectThumbnailImageTitle => 'Odaberite sličicu';

  @override
  String get appIdNotFoundError => 'ID aplikacije nije pronađen';

  @override
  String get manifestRefreshedSuccess => 'Manifest je uspješno osvježen';

  @override
  String get manifestRefreshFailed => 'Osvježavanje manifesta nije uspjelo';

  @override
  String get captureRecordingsSheetTitle => 'Snimke ovog razgovora';

  @override
  String get captureRecordingSeparate => 'Odvoji…';

  @override
  String get captureRecordingSeparateTitle => 'Odvojiti ovu snimku?';

  @override
  String captureRecordingSeparateMessage(String recording) {
    return '$recording prikazivat će se kao zaseban razgovor i više se neće grupirati s ovim događajem.';
  }

  @override
  String get captureRecordingSeparateConfirm => 'Odvoji';

  @override
  String get captureRecordingSeparateFailed => 'Odvajanje nije uspjelo. Pokušajte ponovno.';

  @override
  String get captureRecordingOpenFailed => 'Nije moguće otvoriti ovu snimku.';

  @override
  String get captureRecordingViewing => 'Pregledavate ovu snimku';

  @override
  String captureRecordedBy(String devices) {
    return 'Snimio: $devices';
  }

  @override
  String get captureSourceDesktop => 'Računalo';

  @override
  String get renameConversation => 'Preimenuj';

  @override
  String captureRecordingsCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Snimki: $count',
      one: '1 snimka',
    );
    return '$_temp0';
  }

  @override
  String get captureSourcePendant => 'Privjesak';

  @override
  String get conversationDeveloperTools => 'Alati za razvojne programere u razgovorima';

  @override
  String get conversationDeveloperToolsDescription =>
      'Prikaži Kopiraj ID razgovora i Testiraj upit u izborniku razgovora';

  @override
  String participantsSummary(String name, int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'još $count',
      many: 'još $count',
      few: 'još $count',
      one: 'još 1',
    );
    return '$name + $_temp0';
  }

  @override
  String get recordingAndTranscription => 'Snimanje i transkripcija';

  @override
  String get notificationsAndDisplay => 'Obavijesti i prikaz';

  @override
  String get helpAndAbout => 'Pomoć i o aplikaciji';

  @override
  String get speakerTagPromptTitle => 'Pomozite Omiju prepoznavati glasove';

  @override
  String get speakerTagPromptIsThisYou => 'Jeste li ovo bili vi?';

  @override
  String speakerTagPromptIsThisPerson(String name) {
    return 'Je li ovo $name?';
  }

  @override
  String get speakerTagPromptWhoIsThis => 'Tko je ovo?';

  @override
  String get speakerTagPromptThatsMe => 'To sam ja';

  @override
  String get speakerTagPromptNotMe => 'Nisam ja';

  @override
  String get speakerTagPromptSomeoneNew => 'Netko novi';

  @override
  String get speakerTagPromptDontKnow => 'Netko koga ne poznajem';

  @override
  String get speakerTagPromptNotSure => 'Nisam siguran';

  @override
  String get speakerTagPromptPlayClip => 'Reproduciraj isječak';

  @override
  String get speakerTagPromptSaveVoicesTitle => 'Zapamti glasove osoba koje imenuješ';

  @override
  String get speakerTagPromptSaveVoicesBody =>
      'Omi čuva kratak uzorak glasa kako bi ih sljedeći put prepoznao. To možete promijeniti bilo kada u Postavkama.';

  @override
  String get speakerTagPromptThanks => 'Hvala! Omi će sve bolje prepoznavati glasove.';

  @override
  String get speakerTagPromptNameHint => 'Ime osobe';

  @override
  String get speakerTagPromptClipUnavailable => 'Nije moguće reproducirati ovaj isječak';

  @override
  String get speakerTagPromptAnswerFailed => 'Spremanje nije uspjelo. Pokušajte ponovno.';

  @override
  String get voiceSettingsAskToTag => 'Traži od mene da označim glasove';

  @override
  String get voiceSettingsAskToTagSubtitle => 'Povremeno Omi pita tko je govorio u vašim nedavnim razgovorima';

  @override
  String get voiceSettingsSaveOthersSubtitle =>
      'Kada nekoga imenujete, Omi čuva kratak uzorak glasa kako bi ga sljedeći put prepoznao';

  @override
  String get leaveBlank => 'Ostavite prazno';

  @override
  String get mcpOAuthSetup =>
      'Na claude.ai dodajte prilagođeni konektor i zalijepite URL poslužitelja. Ako Claude zatraži napredni OAuth Client ID, koristite vrijednost ispod i ostavite tajnu praznom — nikada nemojte koristiti svoj MCP API ključ kao OAuth tajnu.';

  @override
  String get claudeCode => 'Claude Code';

  @override
  String get addToClaudeCodeConfig => 'Dodaj u ~/.claude.json';

  @override
  String get claudeDesktopConnectorSetup =>
      'Na Claude Desktop → Settings → Connectors dodajte prilagođeni konektor i zalijepite URL poslužitelja. Ako Claude zatraži napredni OAuth Client ID, koristite vrijednost ispod i ostavite tajnu praznom — nikada nemojte koristiti svoj MCP API ključ kao OAuth tajnu.';

  @override
  String get transcriptionUnavailableRecordingContinues =>
      'Transkripcije nisu dostupne, snimanje se nastavlja na uređaju i obradit će se kasnije';

  @override
  String transcriptionsPendingFraction(int pending, int total) {
    return 'Transkripcije na čekanju $pending/$total';
  }

  @override
  String get captureSourceCall => 'Poziv';

  @override
  String get captureSourcePhoneMic => 'Mikrofon telefona';

  @override
  String captureStatusWithSource(String status, String source) {
    return '$status · $source';
  }

  @override
  String get resume => 'Nastavi';

  @override
  String get finish => 'Završi';

  @override
  String get pendantPausedResumesWhenYouFinish => 'Privjesak pauziran · nastavlja kad završite';

  @override
  String get pendantIsListeningTitle => 'Vaš privjesak sluša';

  @override
  String get oneSourceAtATime => 'Omi snima samo iz jednog izvora odjednom.';

  @override
  String get recordWithPhoneInstead => 'Umjesto toga snimaj telefonom';

  @override
  String get pendantPausesUntilYouFinish => 'Privjesak je pauziran dok ne završite';

  @override
  String get pendantPausesDuringCall => 'Privjesak je pauziran tijekom poziva';

  @override
  String get keepUsingPendant => 'Nastavi s privjeskom';

  @override
  String get recordWith => 'Snimaj pomoću';

  @override
  String get moreWaysToRecord => 'Više načina snimanja';

  @override
  String get openCall => 'Otvori poziv';

  @override
  String get captureRecoveryBannerTitle => 'Omi ne šalje zvuk';

  @override
  String get phoneRecordingBlockedByPendantBatch =>
      'Zaustavite Transcribe Later na privjesku prije snimanja telefonom.';

  @override
  String get captureNotTranscribing => 'Nema transkripcije';

  @override
  String get captureAudioSavedTranscribesLater => 'Zvuk je spremljen, transkripcija kasnije';

  @override
  String get captureBannerTryReconnect => 'Pokušaj ponovno povezati';

  @override
  String get captureBannerRetrySync => 'Pokušaj ponovno sinkronizirati';

  @override
  String get captureWedgeBleExplanation =>
      'Bluetooth veza s vašim Omijem je zastala, pa zvuk ne dolazi do aplikacije. Omi nastavlja snimati na uređaju i sinkronizirat će se kada se veza oporavi. Ponovni pokušaj ponovno uspostavlja vezu; ako i dalje ne uspijeva, provjerite uređaj u Postavke > Uređaj.';

  @override
  String get captureConnecting => 'Povezivanje…';

  @override
  String get captureNoAudioDetail => 'Privjesak je povezan, ali zvuk ne dolazi do vašeg telefona';

  @override
  String get captureIngressNeedsReconnect => 'Audio ne stiže do aplikacije — ponovno povežite Omi';

  @override
  String get captureIngressNeedsReconnectExplanation =>
      'Aplikacija više ne može primati audio s Omi uređaja i nije uspjela automatski vratiti vezu. Isključite i ponovo povežite uređaj — iz postavki uređaja ili ga isključite i uključite. Audio spremljen na uređaju sinkronizirat će se kasnije.';

  @override
  String get captureStillRecording => 'Snimanje se nastavlja';

  @override
  String get captureMicInUseElsewhere => 'Mikrofon koristi druga aplikacija';

  @override
  String get captureMicInterruptedDetail =>
      'Poziv ili druga aplikacija preuzela je mikrofon, pa Omi trenutačno ne čuje. Omi će sam nastaviti kad mikrofon bude slobodan. Sve dosad snimljeno je sigurno.';

  @override
  String get captureCustomSttUnreachableDetail =>
      'Vaša prilagođena usluga pretvorbe govora u tekst nije dostupna. Omi čuva zvuk na ovom telefonu i poslat će ga kad se usluga vrati. Ništa se ne gubi.';

  @override
  String get captureStarting => 'Pokretanje…';

  @override
  String get capturePhoneStorageFull => 'Pohrana telefona je puna';

  @override
  String get captureStorageAlmostFull => 'Pohrana je gotovo puna';

  @override
  String participantsSummaryUncounted(String name) {
    return '$name i drugi';
  }

  @override
  String get deviceOnboardingVoiceReplyTitle => 'Poslušajte Omijeve odgovore';

  @override
  String get deviceOnboardingVoiceReplySample => 'U redu. Vaš sljedeći sastanak počinje za dvadeset minuta.';

  @override
  String get deviceOnboardingAllSetTitle => 'Sve je spremno';

  @override
  String get deviceOnboardingAllSetSubtitle => 'Dodirnite redak da biste ga pregledali ili promijenili.';

  @override
  String get deviceOnboardingAllSetSinglePressBadge => '1×';

  @override
  String get deviceOnboardingAllSetDoublePressBadge => '2×';

  @override
  String get deviceOnboardingVoiceReplySubtitle => 'Kada pitate pomoću gumba, Omi može pročitati svoj odgovor naglas.';

  @override
  String get deviceOnboardingVoiceReplyPreviewIdle => 'Čuj svoj posljednji odgovor';

  @override
  String get deviceOnboardingVoiceReplyPreviewPlaying => 'Reprodukcija vašeg posljednjeg odgovora...';

  @override
  String deviceOnboardingVoiceReplyPreviewThroughDevice(String device) {
    return 'Preko $device';
  }

  @override
  String get deviceOnboardingVoiceReplyPreviewThroughPhoneSpeaker => 'Preko zvučnika telefona';

  @override
  String get deviceOnboardingVoiceReplyPreviewThroughCurrentOutput => 'Kroz trenutni audio izlaz';

  @override
  String get deviceOnboardingVoiceReplyOffDescription => 'Odgovori ostaju na ekranu. Ništa se ne govori.';

  @override
  String get deviceOnboardingVoiceReplyHeadphonesDescription =>
      'Privatno. Razgovara samo putem AirPods, Bluetooth ili žičnih slušalica.';

  @override
  String get deviceOnboardingVoiceReplyAlwaysDescription => 'Koristi zvučnik telefona kada nisu spojene slušalice.';

  @override
  String get deviceOnboardingVoiceReplyStatusOff => 'Omi će šutjeti. Odgovori se i dalje pojavljuju u aplikaciji.';

  @override
  String deviceOnboardingVoiceReplyStatusHeadphonesConnected(String device) {
    return '$device povezan. Ovdje će govoriti Omi.';
  }

  @override
  String get deviceOnboardingVoiceReplyStatusHeadphonesDisconnected =>
      'Nisu spojene slušalice. Omi ostaje tih dok ne povežete neke.';

  @override
  String deviceOnboardingVoiceReplyStatusAlwaysHeadphones(String device) {
    return 'Igra preko $device.';
  }

  @override
  String get deviceOnboardingVoiceReplyStatusAlwaysSpeaker => 'Reproducira se naglas preko zvučnika telefona.';

  @override
  String deviceOnboardingVoiceReplySettingsHint(String settings, String voiceResponse) {
    return 'Ovo možete promijeniti bilo kada u $settings › $voiceResponse';
  }

  @override
  String deviceOnboardingAllSetReplayHint(String settings, String deviceSettings, String deviceTutorial) {
    return 'Ponovite ovaj obilazak bilo kada u $settings › $deviceSettings › $deviceTutorial';
  }

  @override
  String get deviceOnboardingVoiceReplyGenericHeadphones => 'Slušalice';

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
  String get usageMinutes => 'minuta';

  @override
  String get usageWords => 'Words';

  @override
  String get usageTasks => 'Zadaci';

  @override
  String get usageMonth => 'Ovaj mjesec';

  @override
  String get usageYear => 'Ova godina';

  @override
  String get usageAll => 'Sve vrijeme';

  @override
  String get usageNow => 'now';

  @override
  String get usageChatThisMonth => 'Chat this month';

  @override
  String get appearance => 'Izgled';

  @override
  String get appearanceSystem => 'Sustav';

  @override
  String get appearanceLight => 'Svijetlo';

  @override
  String get appearanceDark => 'Tamno';

  @override
  String get chatDiscardRecording => 'Odbaci';

  @override
  String get voiceQuestionNoSpeech => 'Nisam razumio — pokušajte ponovno';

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
  String get searchPeople => 'Pretraži osobe';

  @override
  String addQueryAsNewPerson(String query) {
    return 'Dodaj \"$query\" kao novu osobu';
  }

  @override
  String showAllPeople(int count) {
    return 'Prikaži sve osobe ($count)';
  }

  @override
  String chatGreeting(String name) {
    return 'Bok $name, pitaj bilo što';
  }

  @override
  String get activity => 'Aktivnost';

  @override
  String get places => 'Mjesta';

  @override
  String get recaps => 'Sažeci';

  @override
  String get recent => 'Nedavno';

  @override
  String get searchPartialFailure => 'Neki rezultati nisu se mogli učitati';

  @override
  String get peopleSearchPlaceholder => 'Pretraži osobe';

  @override
  String get peopleNotHeardYet => 'Još nije čuto';

  @override
  String get peopleRecent => 'Nedavno';

  @override
  String get deletePeopleMessage =>
      'Ovo uklanja njihove uzorke glasa i ne može se poništiti. Njihove replike u prošlim razgovorima postaju neimenovani govornici.';

  @override
  String get personTalkTime => 'Vrijeme govora';

  @override
  String get personLastHeard => 'Zadnji put čuto';

  @override
  String deletePeopleTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Izbrisati osobe: $count?',
      one: 'Izbrisati 1 osobu?',
    );
    return '$_temp0';
  }

  @override
  String get peopleFilterNeedsVoice => 'Potreban glas';

  @override
  String peopleCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Osoba: $count',
      one: '1 osoba',
    );
    return '$_temp0';
  }

  @override
  String get noMatchingPeople => 'Nema odgovarajućih osoba';

  @override
  String get deselectAll => 'Poništi odabir svega';

  @override
  String get voiceRecognitionSettings => 'Prepoznavanje glasa';

  @override
  String get greetingMorning => 'Dobro jutro';

  @override
  String get greetingAfternoon => 'Dobar dan';

  @override
  String get greetingEvening => 'Dobra večer';

  @override
  String greetingWithName(String greeting, String name) {
    return '$greeting, $name';
  }

  @override
  String get whatDoYouWantToKnow => 'Što želite znati?';

  @override
  String get askSuggestDecide => 'Što sam danas odlučio?';

  @override
  String get askSuggestOwe => 'Što još dugujem ljudima?';

  @override
  String get askSuggestNotice => 'Što je Omi primijetio?';

  @override
  String get pastChats => 'Prethodni razgovori';

  @override
  String get newChat => 'Novi razgovor';

  @override
  String get startFresh => 'Počni ispočetka';

  @override
  String get noPastChats => 'Vaši razgovori s Omijem pojavljuju se ovdje.';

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
  String get meetingScreenshotsTitle => 'Što je bilo na zaslonu';

  @override
  String get meetingScreenshotFallbackCaption => 'Snimka zaslona s ovog sastanka';

  @override
  String get deleteMeetingScreenshotTitle => 'Izbrisati snimku zaslona?';

  @override
  String get deleteMeetingScreenshotMessage =>
      'Ovo uklanja snimku zaslona iz bilješke ovog sastanka. Radnja se ne može poništiti.';

  @override
  String get conversationSummaryFailed => 'Sažetak nije uspio';

  @override
  String get reconnectionsRecent => 'Ponovna povezivanja (posljednjih 7 dana)';

  @override
  String get failedConnections => 'Neuspješne veze';

  @override
  String get failedConnectionsRecent => 'Neuspješne veze (posljednjih 7 dana)';

  @override
  String diagnosticsCountSincePairing(int count) {
    return '$count od uparivanja';
  }

  @override
  String get peopleFilterLowConfidence => 'Niska pouzdanost';

  @override
  String get peopleFilterPinned => 'Prikvačeno';

  @override
  String peoplePinnedCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count prikvačeno',
      one: '1 prikvačeno',
    );
    return '$_temp0';
  }

  @override
  String get confidenceConfirmed => 'Potvrđeno';

  @override
  String get confidenceLikely => 'Vjerojatno';

  @override
  String get confidenceUnverified => 'Neprovjereno';

  @override
  String confidenceMeterLabel(String level) {
    return 'Pouzdanost: $level';
  }

  @override
  String confidenceReasonLabeled(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Ručno označeno $count puta',
      one: 'Ručno označeno jednom',
    );
    return '$_temp0';
  }

  @override
  String confidenceReasonPicked(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Odabrano u prijedlozima: $count',
      one: 'Odabrano u 1 prijedlogu',
    );
    return '$_temp0';
  }

  @override
  String confidenceReasonAutoConfirmed(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Potvrđeno je automatskih oznaka: $count',
      one: 'Potvrđena je 1 automatska oznaka',
    );
    return '$_temp0';
  }

  @override
  String get confidenceReasonAutoOnly => 'Automatski označeno, još nije potvrđeno';

  @override
  String get confidenceReasonNeverConfirmed => 'Nikad potvrđeno';

  @override
  String get confidenceReasonCorrected => 'Podudaranje je ručno ispravljeno';

  @override
  String get confidenceReasonVoiceReady => 'glas spremljen';

  @override
  String get confidenceReasonNeedsVoice => 'još nema uzorka glasa';

  @override
  String get confidenceReasonNotHeard => 'još nije čuto';

  @override
  String get confidenceSheetTitle => 'Pouzdanost';

  @override
  String confidenceSummaryConfirmed(String name) {
    return 'Omi prepoznaje glas osobe $name, a glas je potvrđen.';
  }

  @override
  String confidenceSummaryLikely(String name) {
    return 'Omi obično prepoznaje glas osobe $name, ali je potvrđen tek nekoliko puta.';
  }

  @override
  String confidenceSummaryUnverified(String name) {
    return 'Još nisi označio ni potvrdio osobu $name, pa Omi nije siguran da prepoznaje njihov glas.';
  }

  @override
  String get confidenceEvidenceHeader => 'Dokazi';

  @override
  String evidenceManualLabels(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Ručno označeno u $count razgovora',
      one: 'Ručno označeno u 1 razgovoru',
    );
    return '$_temp0';
  }

  @override
  String evidenceCardConfirms(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Da na $count prijedloga',
      one: 'Da na 1 prijedlog',
    );
    return '$_temp0';
  }

  @override
  String evidenceCardPicks(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Odabrano u prijedlozima: $count',
      one: 'Odabrano u 1 prijedlogu',
    );
    return '$_temp0';
  }

  @override
  String evidenceAutoConfirmed(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Potvrđeno je automatskih oznaka: $count',
      one: 'Potvrđena je 1 automatska oznaka',
    );
    return '$_temp0';
  }

  @override
  String evidenceAutoCorrected(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Promijenjeno je automatskih oznaka na nekog drugog: $count',
      one: 'Promijenjena je 1 automatska oznaka na nekog drugog',
    );
    return '$_temp0';
  }

  @override
  String evidenceAutoUnconfirmed(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count automatskih oznaka još nije potvrđeno',
      one: '1 automatska oznaka još nije potvrđena',
    );
    return '$_temp0';
  }

  @override
  String get evidenceVoiceReady => 'Uzorak glasa spreman';

  @override
  String get evidenceNoVoice => 'Još nema uzorka glasa';

  @override
  String get evidenceNotHeard => 'Još nije čuto u razgovoru';

  @override
  String get evidenceNothing => 'Još nema tvojih oznaka ni potvrda';

  @override
  String get effectCountsALot => 'Puno pomaže';

  @override
  String get effectCounts => 'Pomaže';

  @override
  String get effectCountsALittle => 'Malo pomaže';

  @override
  String get effectBarelyCounts => 'Jedva pomaže';

  @override
  String get effectCountsAgainst => 'Šteti';

  @override
  String get effectNeeded => 'Potrebno za Potvrđeno';

  @override
  String get confidenceToReachConfirmed => 'Za dostizanje statusa Potvrđeno';

  @override
  String confidenceNextVoice(String name) {
    return 'Omi treba i uzorak glasa osobe $name. Označi je uz uključeno „Zapamti glasove”.';
  }

  @override
  String confidenceIsConfirmed(String name) {
    return '$name je Potvrđeno. Ne trebaš ništa više raditi.';
  }

  @override
  String get confidenceFootnote =>
      'Najviše vrijede tvoje oznake i potvrde. Automatske oznake malo vrijede dok ih ne potvrdiš.';

  @override
  String get personWhyConfidence => 'Zašto?';

  @override
  String pinPersonTitle(String name) {
    return 'Prikvači $name';
  }

  @override
  String get pinAction => 'Prikvači';

  @override
  String get unpinAction => 'Otkvači';

  @override
  String personPinnedToast(String name) {
    return 'Prikvačeno: $name';
  }

  @override
  String personUnpinnedToast(String name) {
    return 'Otkvačeno: $name';
  }

  @override
  String whyConfidenceMenu(String level) {
    return 'Zašto $level?';
  }

  @override
  String deletePersonNamedTitle(String name) {
    return 'Obrisati $name?';
  }

  @override
  String deletePinnedPersonMessage(String name) {
    return 'Osoba $name je prikvačena. Njezini uzorci glasa bit će uklonjeni, Omi je više neće prepoznavati, a u prošlim transkriptima prikazivat će se kao govornik bez imena. Ovo se ne može poništiti.';
  }

  @override
  String deleteNamedPerson(String name) {
    return 'Obriši $name';
  }

  @override
  String cleanUpUnsureCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Osobe u koje Omi nije siguran: $count',
      one: '1 osoba u koju Omi nije siguran',
    );
    return '$_temp0';
  }

  @override
  String get cleanUpBannerBody => 'Uglavnom krivo čuta imena. Pregledaj ih i ukloni ona koja nisu stvarna.';

  @override
  String get reviewAction => 'Pregledaj';

  @override
  String get cleanUpTitle => 'Čišćenje';

  @override
  String cleanUpLead(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          'Omi nije siguran u ovih $count osoba. Većinom su to krivo čuta imena iz transkripata. Odznači one koje želiš zadržati.',
      one: 'Omi nije siguran u ovu osobu. Odznači je da je zadržiš.',
    );
    return '$_temp0';
  }

  @override
  String get cleanUpPinnedNote => 'Prikvačene osobe nikad nisu uključene u čišćenje.';

  @override
  String deletePeopleCountAction(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Obriši osoba: $count',
      one: 'Obriši 1 osobu',
    );
    return '$_temp0';
  }

  @override
  String peopleDeletedToast(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Obrisano osoba: $count',
      one: '1 osoba obrisana',
    );
    return '$_temp0';
  }

  @override
  String get cleanUpNothingTitle => 'Nema se što čistiti';

  @override
  String get cleanUpNothingMessage => 'Omi trenutno nema nedoumica ni oko koga.';

  @override
  String get selectAllSkipsPinned =>
      '„Odaberi sve” preskače prikvačene osobe. Obriši ih jednu po jednu na njihovoj stranici.';

  @override
  String get pinnedNotSelectable => 'Prikvačeno, ne može se odabrati';

  @override
  String get ignoredVoicesTitle => 'Zanemareni glasovi';

  @override
  String get ignoredVoicesSubtitle => 'TV, podcasti i drugi glasovi označeni kao „Nije osoba”';

  @override
  String get ignoredVoicesEmpty => 'Nema zanemarenih glasova';

  @override
  String get restoreAction => 'Vrati';

  @override
  String get voiceRestoredToast => 'Omi bi opet mogao pitati o ovom glasu';

  @override
  String get speakerTagPromptSomeoneElse => 'Netko drugi…';

  @override
  String get speakerTagPromptNotAPerson => 'Nije osoba';

  @override
  String get speakerTagPromptNotSureAction => 'Ne znam';

  @override
  String get speakerTagPromptThatsMeAction => 'To sam ja';

  @override
  String get speakerTagPromptClosestVoices => 'Najbliži glasovi';

  @override
  String get speakerTagPromptRecentPeople => 'Osobe iz nedavnih razgovora';

  @override
  String get voiceMatchClose => 'Blisko podudaranje';

  @override
  String get voiceMatchPossible => 'Moguće podudaranje';

  @override
  String get voiceMatchWeak => 'Slabo podudaranje';

  @override
  String voiceMatchMeterLabel(String level) {
    return 'Podudaranje glasa: $level';
  }

  @override
  String get speakerTagPromptHintIdentify => 'Tvoj odgovor pomaže Omi-ju da sljedeći put prepozna ovaj glas.';

  @override
  String get speakerTagPromptHintOwner => 'Vaš odgovor označava samo reproducirani isječak.';

  @override
  String speakerTagPromptSavedAs(String name) {
    return 'Spremljeno kao $name';
  }

  @override
  String get speakerTagPromptSavedAsYou => 'Spremljeno kao ti';

  @override
  String get speakerTagPromptIgnoredNote => 'Omi više neće pitati o ovom glasu';

  @override
  String speakerTagPromptLabeledToast(String name) {
    return 'Označeno kao $name';
  }

  @override
  String get speakerTagPromptLabeledYouToast => 'Označeno kao ti';

  @override
  String get speakerTagPromptNotAPersonToast => 'Označeno kao „nije osoba”';

  @override
  String get speakerTagPromptRejectedToast => 'Oznaka uklonjena';

  @override
  String get whoIsItTitle => 'Tko je to?';

  @override
  String get newPersonEllipsis => 'Nova osoba…';

  @override
  String addNamedPersonAction(String name) {
    return 'Dodaj „$name”';
  }

  @override
  String get everyoneHeader => 'Svi';

  @override
  String speakerSuggestionChip(String name) {
    return '$name?';
  }

  @override
  String get speakerSuggestionAppliesToSpeaker => 'Primjenjuje se na sve retke ovog govornika';

  @override
  String get collapseAction => 'Sažmi';

  @override
  String get speakerTagPromptNotMeAction => 'Nisam ja';

  @override
  String confidenceNextLabels(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Označite ih u još $count razgovora.',
      one: 'Označite ih u još 1 razgovoru.',
    );
    return '$_temp0';
  }

  @override
  String siriShortcutsSetupHint(String askPhrase, String questionPhrase) {
    return 'Uključite Omi u Prečacima → Siri. Recite „$askPhrase“ ili „$questionPhrase“, a zatim postavite pitanje.';
  }

  @override
  String siriShortcutsSearchHint(String searchPhrase) {
    return ' Možete reći i „$searchPhrase for what I did today“.';
  }

  @override
  String get updateOmi => 'Ažuriraj Omi';

  @override
  String updateVersionReady(String version) {
    return 'Verzija $version je spremna';
  }

  @override
  String updateReadyToast(String version) {
    return 'Omi $version je spreman';
  }

  @override
  String get updateAvailableTitle => 'Dostupno je ažuriranje';

  @override
  String get updateAvailableMessage => 'Nova verzija Omija je spremna, s ispravcima i poboljšanjima.';

  @override
  String get updateRequiredTitle => 'Potrebno je ažuriranje';

  @override
  String get updateRequiredMessage =>
      'Ova verzija Omija više nije podržana. Ažurirajte kako biste nastavili snimati i sinkronizirati.';

  @override
  String get exportingAllData =>
      'Izvoz vaših podataka… Držite Omi otvorenim; veliki računi mogu potrajati nekoliko minuta.';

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
  String get autoRemoveSyncedCopiesTitle => 'Automatski ukloni sinkronizirane kopije';

  @override
  String autoRemoveSyncedCopiesDays(int days) {
    return 'Sinkronizirane kopije brišu se nakon $days dana';
  }

  @override
  String autoRemoveSyncedCopiesDescription(int days) {
    return 'Briše lokalne kopije $days dana nakon sinkronizacije. Oblačne kopije se zadržavaju.';
  }

  @override
  String speakerLabelLinesLabeled(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Označeno redaka: $count',
      one: 'Označen 1 redak',
    );
    return '$_temp0';
  }

  @override
  String speakerLabelVoiceStatus(String state) {
    String _temp0 = intl.Intl.selectLogic(
      state,
      {
        'learned': 'Glas je naučen',
        'pending': 'Učenje glasa…',
        'disabled': 'Spremanje glasa je isključeno',
        'other': 'Glas još nije naučen',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerLabelVoiceDetail(String state, String name) {
    String _temp0 = intl.Intl.selectLogic(
      state,
      {
        'learned': 'Omi će prepoznati osobu $name sljedeći put.',
        'pending': 'To traje nekoliko sekundi.',
        'disabled': 'Uključite spremanje glasova u postavkama kako bi Omi mogao prepoznati osobu $name.',
        'other': 'Omi treba više jasnog govora osobe $name i nastavit će pokušavati.',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerLabelEarlierMatches(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Pronađen u ranijim razgovorima: $count',
      one: 'Pronađen u 1 ranijem razgovoru',
    );
    return '$_temp0';
  }

  @override
  String speakerLabelText(String part, String name) {
    String _temp0 = intl.Intl.selectLogic(
      part,
      {
        'likely': 'Vjerojatno',
        'soundsLike': 'Zvuči kao $name',
        'notPerson': 'Nije $name',
        'alsoTitle': 'Je li ovo također $name?',
        'alsoBody': 'Omi je pronašao isti glas u ranijim razgovorima.',
        'confirmed': 'Potvrdili ste ovu oznaku',
        'other': 'Pregledaj',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerLabelTalkTime(String duration) {
    return '$duration ovog glasa';
  }

  @override
  String get findDeviceNoneTitle => 'Nismo mogli pronaći tvoj Omi';

  @override
  String get findDeviceNoneMessage => 'Uključite ga i držite blizu telefona.';

  @override
  String get startupFailedDetails => 'Detalji';

  @override
  String get couldNotLoadApiKeys => 'Učitavanje API ključeva nije uspjelo.';

  @override
  String get speakerTagPromptNoAction => 'Ne…';

  @override
  String get diagnosticsRightNow => 'Trenutačno';

  @override
  String get diagnosticsLast7Days => 'Posljednjih 7 dana';

  @override
  String get diagnosticsConnectedFor => 'Povezano';

  @override
  String get diagnosticsVerdictReconnects => 'Samo se ponovno povezuje';

  @override
  String diagnosticsVerdictReconnectsDetail(String duration) {
    return 'Kratki prekidi, svaki put se vrati za otprilike $duration';
  }

  @override
  String get diagnosticsVerdictNoDrops => 'Bez prekida ovaj tjedan';

  @override
  String get diagnosticsVerdictTrouble => 'Problemi s povezivanjem';

  @override
  String diagnosticsVerdictTroubleDetail(int count) {
    return 'Neuspješne veze u posljednja 24 sata: $count';
  }

  @override
  String get diagnosticsDrops => 'Prekidi';

  @override
  String diagnosticsDropsPerHour(int count) {
    return 'otprilike $count na sat';
  }

  @override
  String get diagnosticsLongestGap => 'Najdulji prekid';

  @override
  String diagnosticsSincePairingSummary(int drops, int failed) {
    return 'Od uparivanja: $drops ponovnih povezivanja, $failed neuspjelih povezivanja.';
  }

  @override
  String diagnosticsLastDuration(String duration) {
    return 'Posljednjih $duration';
  }

  @override
  String get chatReplyOffline => 'Nije moguće povezivanje. Provjerite vezu i pokušajte ponovno.';

  @override
  String get chatReplyServerError => 'Nešto je pošlo po zlu s naše strane. Pokušajte ponovno.';

  @override
  String get chatReplyTimeout => 'Odgovor je predugo trajao. Pokušajte ponovno.';

  @override
  String get chatReplyNotSignedIn => 'Niste prijavljeni. Prijavite se i pokušajte ponovno.';

  @override
  String get chatAppsLoadFailed => 'Nije moguće učitati aplikacije za razgovor. Pokušajte ponovno.';

  @override
  String get assistantVoiceSettingsTitle => 'Glas';

  @override
  String get assistantVoice => 'Glas asistenta';

  @override
  String get voiceSharedAcrossDevices => 'Vaš odabir glasa dijeli se između mobilne i desktop aplikacije.';

  @override
  String get readChatRepliesAloud => 'Čitaj odgovore iz chata naglas';

  @override
  String get readChatRepliesAloudDescription => 'Govori samo kada to dopusti \"Glasovni odgovor\".';

  @override
  String get voicePreviewSample => 'Bok, ja sam Omi. Ovo je moj glas.';

  @override
  String get peopleStatsIncomplete => 'Brojevi možda nisu potpuni.';

  @override
  String get previousDay => 'Prethodni dan';

  @override
  String get nextDay => 'Sljedeći dan';

  @override
  String noTasksOnDate(Object date) {
    return 'Nema zadataka za $date';
  }

  @override
  String get reprocessingConversationProgress => 'Ponovna obrada razgovora…';

  @override
  String get conversationReprocessed => 'Razgovor je ažuriran';

  @override
  String get loadingTranscript => 'Učitavanje transkripta…';

  @override
  String get transcriptLoadFailed => 'Nije moguće učitati transkript.';

  @override
  String get processingConversationProgress => 'Obrada razgovora…';

  @override
  String get conversationProcessingFailedMessage => 'Ovaj razgovor nije moguće obraditi.';

  @override
  String get waitForReprocessing => 'Pričekajte da se ponovna obrada završi.';

  @override
  String get unnamedSpeakerLabel => 'Govornik';

  @override
  String get unresolvedSpeakersNotice => 'Oznake govornika možda se ne podudaraju među snimkama u ovom razgovoru.';

  @override
  String get unresolvedSpeakersTitle => 'O oznakama govornika';

  @override
  String get unresolvedSpeakersMessage =>
      'Omi nije mogao razlikovati ostale glasove kroz snimke. Dodirnite oznaku govornika da imenujete tko govori.';

  @override
  String get nameSpeakerTitle => 'Imenuj govornika';

  @override
  String get playbackPreparingAudio => 'Priprema zvuka…';

  @override
  String get playbackBackToCurrent => 'Natrag na trenutno';

  @override
  String get playbackAudioUnavailable => 'Zvuk nije dostupan';

  @override
  String get playbackAudioLoadFailed => 'Zvuk nije moguće učitati';

  @override
  String get playbackAudioNetworkFailed => 'Provjerite vezu';

  @override
  String get dismiss => 'Sakrij';

  @override
  String get showOnLockScreen => 'Prikaži na zaključanom zaslonu';

  @override
  String get accountDeletionInProgressSignInAgain =>
      'Ovaj račun se briše. Prijavite se drugim računom ili pričekajte nekoliko minuta i pokušajte ponovno.';

  @override
  String get onboardingSetupTitle => 'Postavljamo tvoj Omi';

  @override
  String get onboardingSetupSubtitle => 'Daj Omiju trenutak da se prilagodi';

  @override
  String get onboardingSetupStepWorkspace => 'Pripremamo tvoj radni prostor';

  @override
  String get onboardingSetupStepLanguage => 'Prilagođavamo transkripciju tvom jeziku';

  @override
  String get onboardingSetupStepMemory => 'Postavljamo tvoju memoriju';

  @override
  String get onboardingSetupStepDevices => 'Povezujemo tvoje uređaje';

  @override
  String get onboardingSetupStepPersonalize => 'Personaliziramo tvoje iskustvo';

  @override
  String get onboardingRatingPromptTitle => 'Uživate li u Omi?';

  @override
  String get onboardingRatingPromptYes => 'Da';

  @override
  String get onboardingRatingPromptNo => 'Ne';

  @override
  String get partialRecording => 'Djelomična snimka';

  @override
  String get importTranscriptFiles => 'Datoteke transkripata';

  @override
  String get importTranscriptFilesDescription => 'Odaberite SRT, VTT ili TXT transkripte ili ZIP s njima';

  @override
  String get importTooManyAttempts => 'Trenutačno ima previše uvoza. Pokušajte ponovno kasnije.';

  @override
  String get importFileTooLarge => 'Ova je datoteka prevelika za uvoz.';

  @override
  String get importUnsupportedFileType => 'Ova vrsta datoteke ne može se uvesti.';

  @override
  String get reviewTitle => 'Pregled';

  @override
  String get reviewEntryTitle => 'Pitanja za vas';

  @override
  String reviewRemaining(int count) {
    return 'Preostalo: $count';
  }

  @override
  String get reviewQuestionSpeaker => 'Tko je ovo rekao?';

  @override
  String reviewQuestionSamePerson(String name) {
    return 'Ista osoba kao „$name“?';
  }

  @override
  String get reviewSpellingContext => 'Kontekst razgovora';

  @override
  String get reviewQuestionSpelling => 'Kako se ovo piše?';

  @override
  String get reviewPlayClip => 'Reproduciraj isječak';

  @override
  String get reviewStopClip => 'Zaustavi isječak';

  @override
  String get reviewOpenDetailsHint => 'Otvara detalje';

  @override
  String get reviewAnswerMe => 'Ja';

  @override
  String get reviewAnswerOther => 'Ostalo';

  @override
  String get reviewAddTask => 'Dodaj zadatak';

  @override
  String get reviewAnswerFailed => 'Odgovor nije moguće spremiti. Pokušajte ponovno.';

  @override
  String reviewAnswersConversations(int count) {
    return 'Ovaj odgovor označava razgovora: $count';
  }

  @override
  String get reviewUnknownSpeaker => 'Nepoznati govornik';

  @override
  String get reviewNewPersonName => 'Njihovo ime';

  @override
  String get reviewSomeoneElse => 'Netko drugi…';

  @override
  String get reviewConfirm => 'Potvrdi';

  @override
  String reviewConfirmPerson(String name) {
    return 'Potvrdi $name';
  }

  @override
  String get reviewNotSure => 'Nisam siguran';

  @override
  String get reviewOpenConversation => 'Razgovor';

  @override
  String get reviewTaskField => 'Zadatak';

  @override
  String get reviewDue => 'Rok';

  @override
  String get reviewNoDate => 'Nema';

  @override
  String get reviewProject => 'Projekt';

  @override
  String get reviewReasonAlreadyDone => 'Već učinjeno';

  @override
  String get reviewReasonNotMine => 'Nije moje';

  @override
  String get reviewReasonNotUseful => 'Nije korisno';

  @override
  String get reviewYesMerge => 'Da, spoji';

  @override
  String reviewConversationCount(int count) {
    return 'Razgovori: $count';
  }

  @override
  String get reviewSpellingCustom => 'Upiši';

  @override
  String get reviewLoadFailed => 'Vaša pitanja nije moguće učitati.';

  @override
  String get reviewCaughtUpTitle => 'Nema na što odgovoriti';

  @override
  String get reviewCaughtUpBody => 'Omi će ovdje pitati samo kad vas zatreba.';

  @override
  String get reviewRecentChanges => 'Nedavne promjene';

  @override
  String get reviewChangeAfter => 'Poslije';

  @override
  String get reviewChangeBefore => 'Prije';

  @override
  String get reviewChangeRemoved => 'Uklonjeno s aktivnog popisa';

  @override
  String get reviewChangesIntro => 'Što je Omi sam promijenio u posljednjih 30 dana. Poništite sve što izgleda krivo.';

  @override
  String get reviewChangeUndone => 'Poništeno. Omi to neće ponoviti sam.';

  @override
  String get reviewChangeFailed => 'Ovu promjenu nije moguće ažurirati. Pokušajte ponovno.';

  @override
  String get reviewChangesLoadFailed => 'Nedavne promjene nije moguće učitati.';

  @override
  String get reviewNoChangesTitle => 'Još nema promjena';

  @override
  String get reviewNoChangesBody => 'Kad Omi sredi vaše bilješke, promjene će se pojaviti ovdje.';

  @override
  String get reviewChangesSectionTerms => 'Imena i pojmovi';

  @override
  String get reviewChangesSectionTitles => 'Naslovi i sažeci';

  @override
  String get reviewChangesSectionOther => 'Ostale promjene';

  @override
  String get reviewChangeUndoAll => 'Poništi sve';

  @override
  String get reviewChangeViewConversation => 'Prikaži razgovor';

  @override
  String reviewChangesUndoPartial(int failed, int total) {
    return 'Nije uspjelo poništavanje $failed od $total. Pokušajte ponovno.';
  }

  @override
  String get reviewShowMore => 'Prikaži više';

  @override
  String get entityKeptCurrent => 'Omi održava ažurnim';

  @override
  String get entityNotRight => 'Nije točno?';

  @override
  String get entityCorrectionTitle => 'Što nije točno?';

  @override
  String get entityCorrectionHint => 'Recite Omiju što treba ispraviti';

  @override
  String get entityCorrectionSaved => 'Hvala. Omi će to ispraviti.';

  @override
  String get entityCorrectionFailed => 'Ispravak nije moguće poslati. Pokušajte ponovno.';

  @override
  String get entityLoadFailed => 'Ovu stranicu nije moguće učitati.';

  @override
  String get entityProject => 'Projekt';

  @override
  String get entityProjects => 'Projekti';

  @override
  String get entityDecisions => 'Odluke';

  @override
  String get entityOpenTasks => 'Otvoreni zadaci';

  @override
  String get entityOpenThreads => 'Otvorene teme';

  @override
  String entityWaitingOn(String name) {
    return 'Čeka se $name';
  }

  @override
  String entityDue(String date) {
    return 'Rok: $date';
  }

  @override
  String get entityWhatOmiKnows => 'Što Omi zna';

  @override
  String get entityRecentConversations => 'Nedavni razgovori';

  @override
  String get tasksNoProject => 'Bez projekta';

  @override
  String get tasksGroupByProject => 'Grupiraj po projektu';

  @override
  String get tasksGroupByDate => 'Grupiraj po datumu';

  @override
  String get dreamReportTitle => 'Dream izvješće';

  @override
  String get dreamReportLiveBanner =>
      'Dream sam primjenjuje ove promjene. Svaku možete poništiti u Nedavnim promjenama.';

  @override
  String get dreamReportRunNow => 'Pokreni sada';

  @override
  String get dreamReportRunLimit => 'Danas nema više ručnih pokretanja';

  @override
  String get dreamReportRunInProgress => 'Prolaz je već u tijeku. Pokušajte ponovno za minutu.';

  @override
  String get dreamReportRunFailed => 'Dream nije moguće pokrenuti. Pokušajte ponovno.';

  @override
  String get dreamReportIdle => 'Zasad nema ničeg novog za pregled.';

  @override
  String get dreamReportLoadFailed => 'Dream izvješće nije moguće učitati.';

  @override
  String get dreamReportEmptyTitle => 'Još nema prolaza';

  @override
  String get dreamReportEmptyBody =>
      'Dream provodi prolaz u pozadini kad se nakupi dovoljno nove aktivnosti, ili svaki put kad dodirneš Pokreni sada.';

  @override
  String get dreamReportScheduled => 'Zakazano';

  @override
  String get dreamReportManual => 'Ručno';

  @override
  String dreamReportFailed(String error) {
    return 'Nije uspjelo ($error)';
  }

  @override
  String get dreamReportTimedOut => 'Zaustavljeno na vremenskom ograničenju';

  @override
  String get dreamReportNothingFound => 'Nema što ispraviti';

  @override
  String get dreamReportWouldFix => 'Ispravio bi';

  @override
  String get dreamReportFixed => 'Ispravljeno';

  @override
  String get dreamReportWouldAsk => 'Pitao bi vas';

  @override
  String get dreamReportWouldSuggestTasks => 'Predložio bi zadatke';

  @override
  String get dreamReportLearnedWords => 'Naučene riječi';

  @override
  String get dreamReportDeletedItem => 'Izbrisana stavka';

  @override
  String dreamReportRunsLeft(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Danas je ostalo $count ručnih pokretanja',
      one: 'Danas je ostalo 1 ručno pokretanje',
    );
    return '$_temp0';
  }

  @override
  String dreamReportFound(int fixes, int asks) {
    String _temp0 = intl.Intl.pluralLogic(
      fixes,
      locale: localeName,
      other: '$fixes ispravaka',
      one: '1 ispravak',
    );
    String _temp1 = intl.Intl.pluralLogic(
      asks,
      locale: localeName,
      other: '$asks prijedloga',
      one: '1 prijedlog',
    );
    return '$_temp0 · $_temp1';
  }

  @override
  String get speakerTagPromptExcerptSaved => 'Odgovor je spremljen za ovaj isječak.';

  @override
  String get pinPersonDescription => 'Prikvačene osobe ostaju na vrhu tvojeg popisa Osoba i ne uklanja ih Čišćenje.';

  @override
  String get chatAppsProblemFailed => 'Nešto je pošlo po zlu. Pokušaj ponovno.';

  @override
  String chatAppsIsConnected(String app) {
    return '$app je povezan';
  }

  @override
  String get chatAppsRefreshFailed => 'Osvježavanje nije uspjelo. Prikazuje se zadnje poznato stanje.';

  @override
  String chatAppsReadOnlyBanner(String app) {
    return 'Samo za čitanje. Odgovori Omiju u aplikaciji $app.';
  }

  @override
  String get chatAppsWaitlistConfirmed => 'Hvala. WhatsApp će se pojaviti ovdje kad bude spreman.';

  @override
  String get chatAppsUseTelegramForNow => 'Za sada koristi Telegram';

  @override
  String chatAppsCouldNotOpen(String app) {
    return 'Nije moguće otvoriti $app. Provjeri je li instalirana i pokušaj ponovno.';
  }

  @override
  String get chatAppsTryPromise => 'Što sam jučer obećao Samu?';

  @override
  String get chatAppsDoesSave => 'Sprema uspomene i upravlja tvojim zadacima';

  @override
  String get chatAppsOnTheList => 'Na popisu';

  @override
  String get chatAppsNoChatsTitle => 'Još nema razgovora';

  @override
  String chatAppsInChannel(String app) {
    return 'U aplikaciji $app';
  }

  @override
  String get chatAppsConnectTelegramMessage => 'Omi će otvoriti Telegram s privatnom poveznicom koja je samo za tebe.';

  @override
  String get chatAppsOpenMessages => 'Otvori Poruke';

  @override
  String chatAppsDisconnectTitle(String app) {
    return 'Prekinuti vezu s aplikacijom $app?';
  }

  @override
  String get chatAppsPrivateMemoriesSubtitle =>
      'Zdravlje, novac i sve što si označio privatnim ostaje izvan aplikacija za chat.';

  @override
  String get chatAppsConnectIMessageMessage =>
      'Pošalji Omiju jednu poruku s broja koji želiš koristiti. Kôd u njoj povezuje taj broj s tvojim računom.';

  @override
  String get chatAppsWhatsAppMessage => 'Radimo na dolasku Omija na WhatsApp. Pojavit će se ovdje kad bude spreman.';

  @override
  String chatAppsNoChatsMessage(String app) {
    return 'Razgovori koje imaš s Omijem u aplikaciji $app pojavljuju se ovdje.';
  }

  @override
  String get chatAppsViewChats => 'Prikaži razgovore';

  @override
  String chatAppsDisconnectMessage(String app) {
    return 'Omi će prestati odgovarati u aplikaciji $app i obrisat će povijest razgovora koju čuva za nju. Poruke koje su već u aplikaciji $app ostaju tamo.';
  }

  @override
  String chatAppsReadOnlyFooter(String app) {
    return 'Ovi su razgovori ovdje samo za čitanje. Odgovori u aplikaciji $app.';
  }

  @override
  String get chatAppsAddToContacts => 'Dodaj Omija u Kontakte';

  @override
  String get chatAppsProPerkContext => 'Omi pamti kontekst u svakoj aplikaciji';

  @override
  String get chatAppsWhatsAppMeantime => 'Telegram i iMessage rade već danas, s istim uspomenama i zadacima.';

  @override
  String get chatAppsComingLater => 'Stiže kasnije';

  @override
  String get chatAppsProblemRateLimited => 'Previše pokušaja. Pričekaj minutu i pokušaj ponovno.';

  @override
  String get chatAppsMessage => 'Poruka';

  @override
  String chatAppsOpenApp(String app) {
    return 'Otvori $app';
  }

  @override
  String get chatAppsTelegramSubtitle => 'Postavljanje u dva dodira';

  @override
  String get chatAppsLoadFailedTitle => 'Nije moguće učitati aplikacije za chat';

  @override
  String get chatAppsInsights => 'Uvidi od Omija';

  @override
  String chatAppsShowInAppOff(String app) {
    return 'Isključeno: vidiš ih samo u aplikaciji $app.';
  }

  @override
  String get chatAppsProPerkText => 'Piši Omiju iz Telegrama i iMessagea';

  @override
  String get chatAppsVoiceNotesSubtitle => 'Pošalji glasovnu bilješku i Omi će odgovoriti na nju.';

  @override
  String get chatAppsPartOfPro => 'Aplikacije za chat dio su Omi Pro plana';

  @override
  String get chatAppsMessagesApp => 'Poruke';

  @override
  String get chatAppsTelegramOtherDevice => 'Telegram na drugom uređaju?';

  @override
  String get chatAppsHeroMessage =>
      'Pitaj o svom danu, spremaj uspomene i upravljaj zadacima iz Telegrama ili iMessagea. Tvoji razgovori ostaju u aplikaciji koju koristiš, a Omi pamti što ste razgovarali posvuda.';

  @override
  String get chatAppsTryRemind => 'Podsjeti me da u nedjelju nazovem mamu';

  @override
  String get chatAppsChannelsTitle => 'Aplikacije za chat';

  @override
  String get chatAppsDoesAnswer => 'Odgovara na pitanja o tvojim razgovorima i uspomenama';

  @override
  String chatAppsChannelChats(String app) {
    return 'Razgovori u aplikaciji $app';
  }

  @override
  String get chatAppsIncludedWithPro => 'UKLJUČENO U OMI PRO';

  @override
  String get chatAppsLink => 'Poveznica';

  @override
  String get chatAppsNeverMessagesOthers => 'Nikad ne piše drugim ljudima umjesto tebe';

  @override
  String get chatAppsNotConnectedTitle => 'Nije povezano';

  @override
  String get chatAppsTelegramPrivacyNote =>
      'Telegram također pohranjuje tvoje razgovore s Omijem. Omi odgovara samo tebi, nikad drugim ljudima, a vezu možeš prekinuti bilo kada.';

  @override
  String get chatAppsProblemOffline => 'Izvan mreže si. Provjeri vezu i pokušaj ponovno.';

  @override
  String get chatAppsIMessageSubtitle => 'Piši Omiju sa svog broja telefona';

  @override
  String get chatAppsPrivateMemories => 'Zadrži privatne uspomene u aplikaciji';

  @override
  String get chatAppsConnectTelegramTitle => 'Poveži Telegram';

  @override
  String get chatAppsInsightsSubtitle => 'Dopusti Omiju da ti ovdje šalje sažetak ili uvid.';

  @override
  String get chatAppsTelegramWaiting => 'Čekamo da dodirneš Pokreni u Telegramu…';

  @override
  String get chatAppsEntrySubtitle => 'Razgovaraj s Omijem iz aplikacija koje koristiš svaki dan.';

  @override
  String chatAppsConnectedAs(String handle) {
    return 'Povezano kao $handle';
  }

  @override
  String get chatAppsProPerkSave => 'Spremaj uspomene i upravljaj zadacima izravno iz chata';

  @override
  String get chatAppsConnectIMessageTitle => 'Pošalji poruku Omiju za povezivanje';

  @override
  String get chatAppsWaitingMessage => 'Pošalji poruku u aplikaciji Poruke. Ovaj se zaslon ažurira čim je Omi primi.';

  @override
  String get chatAppsShowInApp => 'Prikaži ove razgovore u aplikaciji Omi';

  @override
  String get chatAppsCodeExpiredMessage => 'Dohvati novi kôd i pošalji ga iz aplikacije Poruke.';

  @override
  String get chatAppsNoMessages => 'Nema poruka';

  @override
  String get chatAppsHeroTitle => 'Razgovaraj s Omijem tamo gdje već razgovaraš';

  @override
  String get chatAppsEntryRowSubtitle => 'Telegram, iMessage i više';

  @override
  String chatAppsCodeExpiresIn(String time) {
    return 'Kôd istječe za $time';
  }

  @override
  String get chatAppsNotConnectedMessage => 'Veza s ovom aplikacijom za chat je prekinuta.';

  @override
  String get chatAppsRepliesOnlyNote => 'Omi odgovara samo tebi. Nikad ne piše prvi.';

  @override
  String chatAppsDisconnectFooter(String app) {
    return 'Prekidom veze briše se povijest koju Omi čuva za aplikaciju $app.';
  }

  @override
  String chatAppsReplyThereAnytime(String app) {
    return 'Piši Omiju u aplikaciji $app kad god želiš.';
  }

  @override
  String get chatAppsTryAsking => 'Probaj pitati';

  @override
  String get chatAppsTelegramStepReturn => 'Vrati se ovamo. Potvrdit ćemo da je uspjelo.';

  @override
  String get chatAppsDoesFiles => 'Šalje i prima datoteke, fotografije i glasovne bilješke';

  @override
  String get chatAppsTryWeek => 'Sažmi moj tjedan u tri retka';

  @override
  String chatAppsChannelFooter(String app) {
    return 'Tvoji razgovori u aplikaciji $app ostaju u aplikaciji $app. Omi i dalje zna što ste razgovarali u toj aplikaciji i u tvojim drugim aplikacijama za chat.';
  }

  @override
  String get chatAppsWhatsAppTitle => 'WhatsApp stiže uskoro';

  @override
  String get chatAppsCodeExpiredTitle => 'Ovaj je kôd istekao';

  @override
  String get chatAppsProblemUnavailable => 'Aplikacije za chat još nisu dostupne za tvoj račun.';

  @override
  String get chatAppsWhatOmiDoes => 'Što Omi radi u aplikacijama za chat';

  @override
  String get chatAppsVoiceNotes => 'Glasovne bilješke';

  @override
  String get chatAppsNotAvailableYet => 'Još nije dostupno';

  @override
  String get chatAppsOpenMessagesAgain => 'Ponovno otvori Poruke';

  @override
  String chatAppsConnectedOn(String date) {
    return 'Povezano $date';
  }

  @override
  String get chatAppsWaitingTitle => 'Čekamo tvoju poruku';

  @override
  String get chatAppsEntryTitle => 'Chat s Omijem';

  @override
  String get chatAppsTelegramStepOpen => 'Dodirni Otvori Telegram u nastavku';

  @override
  String get chatAppsShowInAppOn => 'Uključeno: pojavljuju se u aplikaciji Omi kao razgovori samo za čitanje.';

  @override
  String chatAppsDisconnectChannel(String app) {
    return 'Prekini vezu s aplikacijom $app';
  }

  @override
  String get chatAppsTelegramStepStart => 'Dodirni Pokreni u chatu s Omijem';

  @override
  String get chatAppsLocked => 'Zahtijeva Omi Pro';

  @override
  String chatAppsIMessageBody(String code) {
    return 'Bok Omi, kôd za povezivanje $code';
  }

  @override
  String chatAppsChatIn(String app) {
    return 'Razgovor u aplikaciji $app';
  }

  @override
  String get chatAppsContactsApp => 'Kontakti';

  @override
  String get chatAppsCodeNote => 'Kôd vrijedi samo jednom i istječe za 10 minuta.';

  @override
  String get chatAppsMoreComing => 'Stižu i druge aplikacije.';

  @override
  String get chatAppsInTheMeantime => 'U međuvremenu';

  @override
  String get chatAppsGetNewCode => 'Dohvati novi kôd';

  @override
  String get chatAppsNotifyMe => 'Obavijesti me';

  @override
  String get chatAppsPrefilled => 'Unaprijed ispunjeno';

  @override
  String chatAppsTextThisTo(String address) {
    return 'Nije se otvorilo? Pošalji ovo na $address';
  }

  @override
  String get chatAppsLinkExpired => 'Ta je poveznica istekla. Dodirni Otvori Telegram za novu.';

  @override
  String chatAppsIMessageTo(String address) {
    return 'Za: Omi · $address';
  }

  @override
  String get chatAppsOmiPro => 'OMI PRO';

  @override
  String reviewProposalCloseTask(String task) {
    return 'Označiti „$task” kao dovršeno?';
  }

  @override
  String reviewProposalRetireTask(String task) {
    return 'Ukloniti zadatak „$task”?';
  }

  @override
  String reviewProposalMergePeople(String name, String other) {
    return 'Je li „$name” ista osoba kao „$other”?';
  }

  @override
  String get reviewProposalMergeMemories => 'Spojiti dva duplicirana sjećanja?';

  @override
  String get reviewProposalMemory => 'Ažurirati ovo sjećanje?';

  @override
  String reviewProposalEntitySummary(String name) {
    return 'Ažurirati sažetak za „$name”?';
  }

  @override
  String get reviewProposalGeneric => 'Primijeniti ovaj predloženi ispravak?';

  @override
  String get reviewProposalApply => 'Primijeni';

  @override
  String get reviewProposalSuggested => 'Predloženo';

  @override
  String get reviewQuestionOutOfDate => 'Ovo je pitanje zastarjelo, pa ništa nije promijenjeno.';

  @override
  String get reviewProposalConflict => 'Ovo se promijenilo otkako je Dream to predložio, pa ništa nije primijenjeno.';

  @override
  String itemLinkListTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count stavki',
      one: '1 stavka',
      zero: 'Nema stavki',
    );
    return '$_temp0';
  }

  @override
  String get paywallRecommended => 'Preporučeno';

  @override
  String get paywallNoPlans => 'Plans aren\'t available right now. Try again in a minute.';

  @override
  String get paywallOtherPlans => 'Pogledajte sve planove';

  @override
  String get paywallComparePlans => 'Pogledaj planove';

  @override
  String get paywallYourPlan => 'Vaš plan';

  @override
  String get paywallNotNow => 'Ne sada';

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
  String get firstCaptureConnectTitle => 'Povežite svoj Omi';

  @override
  String get firstCaptureConnectDescription => 'Uparite svoj Omi i on će cijeli dan snimati vaše razgovore bez ruku.';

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
      'Provjeri je li tvoj Omi napunjen i je li mu svjetlo crveno. Drži ga blizu telefona i pokušaj ponovno.';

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
  String get paywallOutlineHeadline => 'Nikad više ne propustite ni riječ.';

  @override
  String billingRecurringPrice(String price, String interval) {
    String _temp0 = intl.Intl.selectLogic(
      interval,
      {
        'year': '/godina',
        'other': '/mjesec',
      },
    );
    return '$price$_temp0';
  }

  @override
  String billingTrialPrice(int days, String price, String interval) {
    String _temp0 = intl.Intl.selectLogic(
      interval,
      {
        'year': '/godina',
        'other': '/mjesec',
      },
    );
    return '$days dana besplatno, zatim $price$_temp0';
  }

  @override
  String get paywallTrialBrand => 'Omi Pro';

  @override
  String get paywallPhoneCallsHeadline => 'Snimajte svoje telefonske razgovore uz Omi';

  @override
  String get paywallTrialHeadline => 'Evo kako radi vaša besplatna proba.';

  @override
  String get paywallTrialSlideSummariesTitle => 'Neograničeni sažeci, uvijek otvoreni uz Pro';

  @override
  String get paywallTrialSlideSummariesBody =>
      'Svaki razgovor postaje jasan sažetak sa sljedećim koracima, tako da ništa ne promakne.';

  @override
  String get paywallTrialSlideTranscriptionTitle => 'Vrhunska transkripcija';

  @override
  String get paywallTrialChipDetails => 'Bilježi više detalja';

  @override
  String get paywallTrialChipSpeakers => 'Razlikuje govornike';

  @override
  String get paywallTrialChipNoise => 'Radi u bučnim prostorijama';

  @override
  String get paywallTrialChipAccents => 'Prepoznaje naglaske';

  @override
  String get paywallTrialChipJargon => 'Poznaje vaš žargon i imena';

  @override
  String get paywallTrialSlideSpeakersTitle => 'Imena govornika, automatski prepoznata';

  @override
  String get paywallTrialSlideAskTitle => '1.000 pitanja mjesečno, kroz sve razgovore';

  @override
  String get paywallTrialBubbleFollowUp => 'Napišite follow-up e-mail s ovog sastanka.';

  @override
  String get paywallTrialBubbleConflicts => 'Ima li neslaganja s onim što je John rekao u utorak?';

  @override
  String get paywallTrialBubbleBlockers => 'Pronađite sve što bi nas moglo usporiti.';

  @override
  String get paywallTrialSlideAppsTitle => 'Radi s vašim omiljenim aplikacijama';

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
  String get paywallTrialEndsBody => 'Proba završava. Bit će vam naplaćeno osim ako ne otkažete.';

  @override
  String get paywallTrialFeatureModels => 'Najnoviji AI modeli';

  @override
  String get paywallTrialProofLabel => 'Što ljudi kažu';

  @override
  String get paywallTrialFeatureAsk => '1.000 pitanja za Omi mjesečno';

  @override
  String get paywallTrialBilledMonthly => 'Naplaćuje se mjesečno';

  @override
  String get paywallTrialBilledYearly => 'Naplaćuje se godišnje';

  @override
  String paywallTrialCta(String price) {
    return 'Započnite za $price';
  }

  @override
  String get paywallTrialCodeHint => 'Imate Omi Pro kod? Unesite ga na sljedećem zaslonu.';

  @override
  String get paywallTrialCancelNote => 'Otkažite bilo kada. Bez naknada, bez kazni.';

  @override
  String get paywallMonthlyFallbackTitle => 'Još niste spremni za cijelu godinu?';

  @override
  String paywallMonthlyFallbackTrialBody(int days, String price) {
    return 'Počnite s mjesečnim planom. Istih $days dana besplatno, zatim $price mjesečno. Otkažite bilo kada.';
  }

  @override
  String get paywallMonthlyFallbackTrialCta => 'Isprobajte mjesečni besplatno';

  @override
  String paywallTrialStarted(int days) {
    return 'Vaše $days-dnevno besplatno probno razdoblje Omi Pro je započelo.';
  }

  @override
  String get paywallCancelAnytime => 'Otkažite bilo kada.';

  @override
  String get connectAnAgent => 'Povežite agenta';

  @override
  String syncCardSyncingAmount(String amount) {
    return 'Sinkronizacija $amount zvuka';
  }

  @override
  String get syncCardSyncingTitle => 'Sinkronizacija snimaka';

  @override
  String syncStepDownloadingAmount(String done, String total) {
    return 'Preuzimanje s uređaja Omi · $done od $total';
  }

  @override
  String syncStepUploadingAmount(String done, String total) {
    return 'Slanje · $done od $total';
  }

  @override
  String syncCardReadyAmount(String amount) {
    return '$amount spremno za sinkronizaciju';
  }

  @override
  String get syncDetailsTitle => 'Detalji sinkronizacije';

  @override
  String get syncDetailsRightNow => 'Trenutno';

  @override
  String get syncDetailsYourOmi => 'Vaš Omi';

  @override
  String get syncDetailsTransferSpeed => 'Brzina prijenosa';

  @override
  String get syncDetailsWaitingOnOmi => 'Čeka na Omi';

  @override
  String get syncDetailsWaitingOnPhone => 'Čeka na ovom telefonu';

  @override
  String get syncDetailsTranscribing => 'Transkripcija u tijeku';

  @override
  String get syncDetailsAudioFiles => 'Audio datoteke';

  @override
  String get syncDetailsUploadedFilesAwaitingResults => 'Prenesene datoteke koje čekaju rezultate';

  @override
  String get syncDetailsCopy => 'Kopiraj detalje za podršku';

  @override
  String get chatAppsChannelPlanRequired => 'Dostupno uz Omi Pro';

  @override
  String chatAppsAtCapacity(String app) {
    return '$app je popunjen';
  }

  @override
  String get chatAppsJoinWaitlist => 'Pridruži se listi čekanja';

  @override
  String get chatAppsOnWaitlist => 'Na listi čekanja ste';

  @override
  String get chatAppsWaitlistJoined => 'Na listi čekanja ste. Javit ćemo vam kad bude mjesta.';

  @override
  String onboardingActCongratsTitle(String name) {
    return 'Sve je spremno, $name';
  }

  @override
  String get onboardingActDemoSummary =>
      'Ručak sa Sam, koja se u lipnju seli u Lisabon. Želite poslati prezentaciju timu do petka i kupiti mlijeko na putu kući.';

  @override
  String get onboardingActDemoTask1 => 'Poslati prezentaciju timu do petka';

  @override
  String get onboardingActDemoTask2 => 'Kupiti mlijeko na putu kući';

  @override
  String get onboardingActDemoTitle => 'Ručak sa Sam';

  @override
  String get onboardingActDictateBody => 'Recite to na svoj način. Omi se brine za ostalo.';

  @override
  String get onboardingActDictateBodyOmi => 'Samo pričajte. Vaš Omi sluša.';

  @override
  String get onboardingActDictateExample =>
      'Upravo sam ručao sa Sam, u lipnju se seli u Lisabon! Podsjeti me da pošaljem prezentaciju timu do petka i da kupim mlijeko na putu kući.';

  @override
  String get onboardingActDictateHint => 'Dodirnite kvačicu kad završite';

  @override
  String get onboardingActDictateTitle => 'Ispričajte Omiju svoj dan';

  @override
  String get onboardingActIntro => 'Isprobajmo Omi.';

  @override
  String get onboardingActJustNow => 'Upravo sada';

  @override
  String get onboardingActMicAllow => 'Dopusti mikrofon';

  @override
  String get onboardingActMicBody => 'Da vas Omi čuje kad mu se obratite.';

  @override
  String get onboardingActMicFallbackBody => 'Omi još ne šalje zvuk. Za sada koristite telefon.';

  @override
  String get onboardingActMicTitle => 'Omi treba vaš mikrofon';

  @override
  String get onboardingActNoAudioOmi => 'Ne čujemo Omi. Provjerite je li uključen i blizu.';

  @override
  String get onboardingActNoAudioPhone => 'Još vas ne čujemo. Pokušajte govoriti malo glasnije.';

  @override
  String get onboardingActNotesLabel => 'Vaš dan, ukratko';

  @override
  String get onboardingActPhoneMic => 'Mikrofon telefona';

  @override
  String get onboardingActRateTitle => 'Sviđa li vam se Omi zasad?';

  @override
  String get onboardingActRemembers => 'Omi pamti da vi ne morate';

  @override
  String get onboardingActSavedToTasks => 'Spremljeno u vaše zadatke';

  @override
  String get onboardingActTasksLabel => 'Omi je uhvatio vaše zadatke';

  @override
  String get onboardingActWriting => 'Sažimamo…';

  @override
  String get onboardingActYourWords => 'Evo što ste rekli';

  @override
  String get onboardingConnectOmi => 'Povežite Omi';

  @override
  String get onboardingConnectTapToConnect => 'Dodirnite svoj Omi da biste se povezali.';

  @override
  String get waitingRoomTitle => 'Za početak vam treba Omi';

  @override
  String get waitingRoomBody => 'To je mali privjesak koji nosite. Vaše razgovore pretvara u sažetke i zadatke.';

  @override
  String get waitingRoomOrderedTitle => 'Vaš Omi je na putu';

  @override
  String get waitingRoomOrderedBody => 'Kad stigne, vratite se ovamo i povežite ga. Traje oko minutu.';

  @override
  String get waitingRoomArrived => 'Moj Omi je stigao';

  @override
  String get waitingRoomStepOrdered => 'Naručeno';

  @override
  String get waitingRoomTrackOrder => 'Prati narudžbu';

  @override
  String get waitingRoomTrackOrderDetail => 'Prijavite se e-poštom s kojom ste naručili';

  @override
  String get onboardingNoOmiYet => 'Još nemate Omi?';

  @override
  String get onboardingOmiNotOrdered => 'Još nije naručen';

  @override
  String get onboardingOmiOrdered => 'Već je naručen';

  @override
  String get onboardingPermissionTapToFix => 'Dodirnite za popravak';

  @override
  String get onTheWayTitle => 'Na putu';

  @override
  String get onTheWayAlmostReady => 'Gotovo spremno';

  @override
  String onTheWayRecordingCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Snimaka: $count',
      one: '1 snimka',
    );
    return '$_temp0';
  }

  @override
  String get activityEmpty => 'Još nema aktivnosti';

  @override
  String get activityNewSemantics => 'Aktivnost, nove stavke';

  @override
  String get activityLoadFailed => 'Nismo mogli učitati svu vašu aktivnost';

  @override
  String get activityNewItem => 'Novo';

  @override
  String get activityNeedsAttention => 'Potrebna pažnja';

  @override
  String get activityRetryAll => 'Pokušaj sve ponovno';

  @override
  String get activityAttentionStorageUnknownTitle => 'Pohranu nije moguće provjeriti';

  @override
  String get activityAttentionStorageSubtitle => 'Snimke su pauzirane';

  @override
  String get activityAttentionUploadStalledTitle => 'Prijenos je zastao';

  @override
  String activityAttentionUploadRecordings(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Čeka $count snimki',
      one: 'Čeka 1 snimka',
    );
    return '$_temp0';
  }

  @override
  String get attentionRerunNotes => 'Ponovno izradi bilješke';

  @override
  String get attentionSummaryFailed => 'Ovaj razgovor nije bilo moguće sažeti';

  @override
  String get activityAttentionSemantics => 'Aktivnost, zahtijeva pažnju';

  @override
  String connectAgentLastUsed(String time) {
    return 'Zadnja upotreba: $time';
  }

  @override
  String get connectAgentDevelopers => 'MCP i API ključevi za programere';

  @override
  String get connectAgentLoadFailed => 'Nije moguće učitati vaše veze.';

  @override
  String get connectAgentActionFailed => 'Nešto je pošlo po zlu. Pokušajte ponovno.';

  @override
  String get connectChatGptTitle => 'Poveži ChatGPT';

  @override
  String get connectChatGptStepApprove => 'Dodirnite „Spoji“, zatim se prijavite u Omi';

  @override
  String get connectChatGptStepSend => 'Pošalji poruku koju smo napisali za tebe';

  @override
  String get openChatGpt => 'Otvori ChatGPT';

  @override
  String get chatGptConnectedEverywhere => 'Povezano na telefonu i računalu';

  @override
  String get tryAskingChatGpt => 'Pokušajte pitati ChatGPT';

  @override
  String get tryAskingChatGptFooter => 'Dodirnite jedno da otvorite ChatGPT s već upisanim pitanjem.';

  @override
  String get chatGptExampleMeetings => 'Na što sam pristao na jučerašnjim sastancima?';

  @override
  String get chatGptExampleTasks => 'Pretvori moje otvorene Omi zadatke u plan za ovaj tjedan.';

  @override
  String get chatGptExampleGoals => 'Što Omi zna o mojim ciljevima?';

  @override
  String get disconnectChatGpt => 'Odspoji ChatGPT';

  @override
  String get disconnectChatGptQuestion => 'Odspojiti ChatGPT?';

  @override
  String get disconnectChatGptMessage => 'ChatGPT više neće moći čitati vaše Omi uspomene, razgovore ni zadatke.';

  @override
  String connectAgentNamed(String name) {
    return 'Poveži $name';
  }

  @override
  String connectAgentKeyCreated(String name) {
    return 'Ključ „$name” je izrađen';
  }

  @override
  String get connectAgentPrepareFailed => 'Nije moguće izraditi ključ. Provjerite vezu i pokušajte ponovno.';

  @override
  String get copyPrompt => 'Kopiraj prompt';

  @override
  String revokeAgentKeyQuestion(String name) {
    return 'Opozvati ključ za $name?';
  }

  @override
  String revokeAgentKeyMessage(String name) {
    return '$name odmah gubi pristup vašoj Omi memoriji.';
  }

  @override
  String get reconnect => 'Ponovno poveži';

  @override
  String get chatGptNeedsReconnect => 'Potreban je dodatni pristup. Ponovno poveži za ispravak.';

  @override
  String get summaryNotSummarizedYet => 'Još nije sažeto';

  @override
  String get summaryEmptyStateBody => 'Omi može ovaj razgovor pretvoriti u pregled, ključne točke i zadatke.';

  @override
  String get summaryWithOmi => 'Sažmi s Omi';

  @override
  String summaryWithTemplate(String name) {
    return 'Sažmi s $name';
  }

  @override
  String get summaryUseDifferentTemplate => 'Upotrijebi drugi predložak';

  @override
  String get summaryFromTheTranscript => 'Iz transkripta';

  @override
  String get summaryReadFullTranscript => 'Pročitaj cijeli transkript';

  @override
  String get summarySheetTitle => 'Sažmi s';

  @override
  String get summaryOmiTemplateSubtitle => 'Pregled, ključne točke i zadaci';

  @override
  String get summaryYourTemplates => 'Vaši predlošci';

  @override
  String get summarySuggestedTemplates => 'Predloženo za ovaj razgovor';

  @override
  String get summaryBrowseTemplates => 'Pregledaj predloške';

  @override
  String get summaryCreateYourOwn => 'Izradi vlastiti';

  @override
  String get summaryUseForNewConversations => 'Postavi kao moj zadani';

  @override
  String get summaryTemplatesLoadFailed => 'Nije moguće učitati vaše predloške. Omi i dalje radi.';

  @override
  String get summaryNoTemplatesYet => 'Još niste dodali nijedan predložak. Pregledajte neke ili izradite vlastiti.';

  @override
  String summarySummarizingWith(String name) {
    return 'Sažimanje s $name…';
  }

  @override
  String summaryTemplateFailedTitle(String name) {
    return '$name nije uspio završiti';
  }

  @override
  String get summaryTemplateFailedBody => 'Predložak nije vratio sažetak za ovaj razgovor.';

  @override
  String get summaryWithOmiInstead => 'Ipak sažmi s Omi';

  @override
  String get summaryBusyTitle => 'Obrada je još u tijeku';

  @override
  String get summaryBusyBody => 'Omi već radi na ovom razgovoru. Sažetak će se pojaviti ovdje kad bude gotov.';

  @override
  String get summaryTranscriptionPendingTitle => 'Još nije transkribirano';

  @override
  String get summaryTranscriptionPendingBody => 'Sažetak će se pojaviti kad transkript bude spreman.';

  @override
  String get summaryCheckAgain => 'Provjeri ponovno';

  @override
  String get summaryLimitTitle => 'Dosegnuto je ograničenje sažetaka';

  @override
  String get summaryLimitBody =>
      'U posljednjih sat vremena više ste puta ponovno generirali sažetke. Pokušajte ponovno kasnije.';

  @override
  String get summaryFailedTitle => 'Sažimanje nije uspjelo';

  @override
  String get summaryProviderQuota => 'Nadoplatite račun kod svojeg pružatelja AI usluge ili provjerite kvotu.';

  @override
  String get summaryProviderRateLimit =>
      'Vaš pružatelj AI usluge ograničava učestalost zahtjeva. Pokušajte ponovno kasnije.';

  @override
  String get summaryProviderInvalidKey => 'Ažurirajte API ključ svojeg pružatelja AI usluge u postavkama.';

  @override
  String get summaryFailedBody => 'Došlo je do pogreške pri sažimanju ovog razgovora.';

  @override
  String get noContentToDisplay => 'Nema sadržaja za prikaz';

  @override
  String get processingTakingLonger => 'Još traje — ovo traje duže nego inače.';

  @override
  String get onDeviceAtCapTitle => 'Dostigli ste ograničenje za ovaj mjesec';

  @override
  String get onDeviceAtCapBody => 'Omi i dalje snima. Odaberite kako će se transkribirati ostatak mjeseca.';

  @override
  String onDeviceLiveHoursReturn(String date) {
    return 'Vaše korištenje se resetira $date.';
  }

  @override
  String get onDeviceTranscribeOnPhone => 'Transkribiraj na ovom telefonu';

  @override
  String get onDeviceIncluded => 'Uključeno';

  @override
  String get onDeviceOptionChargingBody => 'Radi dok se telefon puni.';

  @override
  String get onDeviceUpgradeBody => 'Nadogradite na Omi Pro za razdvajanje govornika i veću točnost';

  @override
  String get onDeviceAtCapFooter =>
      'Ništa se ne gubi ni u jednom slučaju. Ovo možete promijeniti u Postavke › Transkripcija.';

  @override
  String onDeviceStepOf(int step, int total) {
    return 'Korak $step od $total';
  }

  @override
  String get onDeviceSetupBody =>
      'Omi jednom preuzima govorni model. Nakon toga se vaše snimke pretvaraju u tekst ovdje, bez uračunavanja u korištenje.';

  @override
  String get onDeviceSpeechModel => 'Govorni model';

  @override
  String onDeviceMegabytes(String size) {
    return '$size MB';
  }

  @override
  String onDeviceDownloadingWifi(int percent) {
    return 'Preuzimanje putem Wi-Fi mreže · $percent %';
  }

  @override
  String onDeviceDownloadingPercent(int percent) {
    return 'Preuzimanje · $percent %';
  }

  @override
  String onDeviceTimeLeft(String time) {
    return 'Još oko $time';
  }

  @override
  String get onDeviceWaitingForWifi => 'Čeka se Wi-Fi';

  @override
  String get onDeviceDownloadFailed => 'Preuzimanje nije dovršeno';

  @override
  String get onDeviceModelNotDownloaded => 'Nije preuzeto';

  @override
  String onDeviceModelInstalled(String size) {
    return 'Instalirano · $size';
  }

  @override
  String get onDeviceModelUnsupported => 'Još nije dostupno na ovom telefonu';

  @override
  String get onDeviceSetupKeepRecording => 'Nastavite snimati dok se preuzima. Ništa ne čeka na ovo.';

  @override
  String get onDeviceSetupAudioStays => 'Zvuk ostaje na vašem telefonu dok se ne transkribira.';

  @override
  String get onDeviceWifiOnly => 'Preuzimaj samo putem Wi-Fi mreže';

  @override
  String get onDeviceDownloadModel => 'Preuzmi govorni model';

  @override
  String get onDeviceScheduleTitle => 'Kada transkribirati';

  @override
  String get onDeviceScheduleHeadline => 'Kada bi Omi trebao transkribirati?';

  @override
  String get onDeviceScheduleBody => 'Ovo možete promijeniti bilo kada.';

  @override
  String get onDeviceScheduleCharging => 'Tijekom punjenja';

  @override
  String get onDeviceScheduleChargingBody =>
      'Transkripti se pojavljuju nakon što priključite telefon, obično preko noći.';

  @override
  String get onDeviceBatteryAlmostNone => 'Baterija: gotovo ništa';

  @override
  String get onDeviceScheduleHours => 'Svakih nekoliko sati';

  @override
  String get onDeviceScheduleHoursBody =>
      'Sustiže zaostatak u kratkim naletima na bateriji, pa transkripti rijetko kasne više od nekoliko sati.';

  @override
  String onDeviceBatteryPerDay(int percent) {
    return 'Baterija: oko $percent % dnevno';
  }

  @override
  String get onDeviceScheduleLive => 'Dok govorite';

  @override
  String get onDeviceScheduleLiveBody => 'Redovito transkribira dok je Omi otvoren.';

  @override
  String onDeviceBatteryPerHour(int percent) {
    return 'Baterija: oko $percent % po satu razgovora';
  }

  @override
  String onDeviceQueueWaiting(String duration) {
    return '$duration čeka transkripciju';
  }

  @override
  String get onDeviceQueueChargingBody => 'Bit će spremni kada priključite telefon. Snimanje se nastavlja normalno.';

  @override
  String get onDeviceQueueHoursBody => 'Omi sustiže zaostatak svakih nekoliko sati. Snimanje se nastavlja normalno.';

  @override
  String get onDeviceQueueLowBatteryBody => 'Čeka se punjač jer je baterija slaba. Snimanje se nastavlja normalno.';

  @override
  String get onDeviceTranscribeNow => 'Transkribiraj sada';

  @override
  String get onDeviceUsesBattery => 'Troši bateriju';

  @override
  String get onDeviceTranscribing => 'Transkribiranje…';

  @override
  String get onDeviceWaitingForCharger => 'Čeka se punjač';

  @override
  String get onDeviceWaitingToTranscribe => 'Čeka transkripciju';

  @override
  String get onDeviceWaitingForSetup => 'Spremljeno, čeka postavljanje';

  @override
  String get onDeviceTranscribedOnIphone => 'Transkribirano na ovom iPhoneu';

  @override
  String get onDeviceTranscribedOnPhone => 'Transkribirano na ovom telefonu';

  @override
  String get onDeviceTranscribedSummarizedOnIphone => 'Transkribirano i sažeto na ovom iPhoneu';

  @override
  String get onDeviceSummarizedByCloud => 'Sažetak izradio Omi Cloud';

  @override
  String get onDeviceWhyPhoneTitle => 'Zašto je ovo napravljeno na vašem telefonu';

  @override
  String get onDeviceWhyLiveHoursUsed =>
      'Dostigli ste ograničenje za ovaj mjesec, pa je Omi ovo transkribirao na vašem telefonu.';

  @override
  String get onDeviceWhySavingLiveHours =>
      'Odabrali ste transkripciju na ovom telefonu kako biste uštedjeli korištenje.';

  @override
  String get onDeviceWhySummaryOnPhone => 'I sažetak je napisan na ovom iPhoneu.';

  @override
  String get onDeviceWhyNoSummary => 'Sažeci za prijepise izrađene na uređaju su isključeni pa nema sažetka.';

  @override
  String get onDeviceWhyCloudTitle => 'Zašto je Omi Cloud napisao ovaj sažetak';

  @override
  String get onDeviceWhyCloudIphone =>
      'Ovaj iPhone ne može sam izraditi sažetak (za to je potreban iPhone 15 Pro ili noviji). Transkript je napravljen na vašem telefonu, a Omiju je za sažetak poslan samo njegov tekst. Ne uračunava se u vaše korištenje.';

  @override
  String get onDeviceWhyCloudPhone =>
      'Ovaj telefon ne može sam izraditi sažetak. Transkript je napravljen na vašem telefonu, a Omiju je za sažetak poslan samo njegov tekst. Ne uračunava se u vaše korištenje.';

  @override
  String get onDeviceRedoWithCloud => 'Ponovi s Omi Cloudom';

  @override
  String get onDeviceRedoHint => 'Nadogradite na Omi Pro za razdvajanje govornika i veću točnost';

  @override
  String get onDeviceKeepEverything => 'Preskoči sažetke prijepisa izrađenih na uređaju';

  @override
  String get onDeviceKeepEverythingSubtitle =>
      'Za prijepise na uređaju ne izrađuju se automatski sažeci. Omi i dalje može primati zvuk pri prijepisu uživo i sinkronizaciji s oblakom, a tekst tijekom čavrljanja, uređivanja ili nakon isključivanja ove postavke.';

  @override
  String get onDeviceAfterLiveHours => 'Kada dosegnete svoje ograničenje';

  @override
  String get onDeviceWhen => 'Kada';

  @override
  String get onDeviceSummaries => 'Sažeci';

  @override
  String get onDeviceSummariesOnIphone => 'Na ovom iPhoneu';

  @override
  String get onDeviceSummariesCloud => 'Putem Omi Clouda';

  @override
  String get onDeviceSaveLiveHours => 'Uvijek transkribiraj na ovom telefonu';

  @override
  String get onDeviceSaveLiveHoursSubtitle => 'Štedi vaše korištenje. Bez oznaka govornika.';

  @override
  String get onDeviceOnThisPhone => 'Na ovom telefonu';

  @override
  String get onDeviceAudioWaiting => 'Zvuk na čekanju na telefonu';

  @override
  String get onDeviceRemoveModel => 'Ukloni govorni model';

  @override
  String get onDeviceRemoveModelTitle => 'Ukloniti govorni model?';

  @override
  String get onDeviceRemoveModelMessage =>
      'Snimke će čekati na ovom telefonu dok ga ponovno ne preuzmete ili se korištenje ne resetira.';

  @override
  String get onDeviceRemove => 'Ukloni';

  @override
  String get onDeviceFinishSetupTitle => 'Dovršite postavljanje da biste vidjeli transkripte';

  @override
  String get onDeviceFinishSetupBody =>
      'Dostigli ste ograničenje za ovaj mjesec. Omi i dalje snima i sprema zvuk na vaš telefon. Preuzmite govorni model i sustići će.';

  @override
  String onDeviceDownloadSize(String size) {
    return 'Preuzimanje od $size';
  }

  @override
  String get onDeviceUnsupportedBody =>
      'Ovaj telefon još ne može pokrenuti govorni model. Zvuk ostaje spremljen dok se korištenje ne resetira ili dok ne nadogradite.';

  @override
  String get onDeviceEntrySubtitle => 'Kada dosegnete ograničenje, transkribirajte na ovom telefonu';

  @override
  String onDeviceMeterLineShort(int percent, String reset) {
    return '$percent% iskorišteno · $reset';
  }

  @override
  String onDeviceMeterLineHours(int percent, int hours, String reset) {
    return '$percent% iskorišteno · preostalo je oko $hours sati snimanja · $reset';
  }

  @override
  String get onDeviceGetMoreUsage => 'Nabavite još korištenja';

  @override
  String onDeviceGettingSpeechReady(int percent) {
    return 'Priprema govora · $percent %';
  }

  @override
  String heldAudioRecordingTitle(String time) {
    return 'Snimka, $time';
  }

  @override
  String heldAudioRecordingSubtitle(String duration) {
    return '$duration · Čeka transkripciju';
  }

  @override
  String get heldAudioLiveTitle => 'Transkripcija u oblaku je pauzirana';

  @override
  String get heldAudioLiveBody => 'Dosegli ste ograničenje za ovaj mjesec. Omi nastavlja snimanje.';

  @override
  String heldAudioRecordedSinceLimit(int minutes) {
    return '$minutes min snimljeno nakon ograničenja';
  }

  @override
  String heldAudioWaiting(String duration) {
    return '$duration na čekanju';
  }

  @override
  String heldAudioCardTitle(String duration) {
    return '$duration čeka transkripciju';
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
  String get heldAudioRecovering => 'Transkribiramo vaše snimke na čekanju';

  @override
  String get processingPaused => 'Obrada je pauzirana. Dosegnuli ste ograničenje za ovaj mjesec.';

  @override
  String get processingStored => 'Tvoje snimke spremljene su za kasnije.';

  @override
  String processingEstimate(String duration, String percent) {
    return '$duration, $percent% vremena za ovaj mjesec.';
  }

  @override
  String get processingNewestFirst =>
      'Prvo ćemo obraditi najnovije snimke do dostupne kvote. Ostale ostaju na čekanju.';

  @override
  String get processingProgress => 'Obrada vaših snimki na čekanju…';

  @override
  String get waitingForTranscriptionAllowance => 'Čeka se dostupna kvota za transkripciju';

  @override
  String get processingDeferred => 'Čeka obradu';

  @override
  String processingCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count razgovora na čekanju',
      one: '1 razgovor na čekanju',
    );
    return '$_temp0';
  }

  @override
  String playbackPartialAudioSaved(String saved, String total) {
    return 'Spremljeno $saved od $total zvuka';
  }

  @override
  String get activityAttentionLinkStalledSubtitle => 'Omi i dalje snima';

  @override
  String get episodeNow => 'Sada';

  @override
  String episodeLiveFor(String duration) {
    return 'Uživo · $duration';
  }

  @override
  String episodeMomentsCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count trenutaka',
      one: '1 trenutak',
    );
    return '$_temp0';
  }

  @override
  String get episodeMoments => 'Trenuci';

  @override
  String get episodeFollowUps => 'Sljedeći koraci';

  @override
  String get episodeOpenTranscript => 'Otvori transkript';

  @override
  String get episodeSoFar => 'Dosad';

  @override
  String get episodeUpdatedJustNow => 'Ažurirano upravo · potpune bilješke na kraju';

  @override
  String episodeUpdatedMinutesAgo(int minutes) {
    return 'Ažurirano prije $minutes min · potpune bilješke na kraju';
  }

  @override
  String get episodeNotesUnavailable => 'Bilješke se ne ažuriraju. Zasad pogledajte transkript.';

  @override
  String episodeCaptureFor(String duration) {
    return 'Snimanje · $duration';
  }

  @override
  String get episodePrevious => 'Prethodna epizoda';

  @override
  String captureChunksPending(int pending) {
    return 'Dijelovi na čekanju: $pending';
  }

  @override
  String get episodeNotesSoon => 'Bilješke se pojavljuju nakon prvih minuta razgovora.';

  @override
  String get episodeWrapUpNow => 'Završi sada';

  @override
  String get episodeWrapsUpHint => 'Omi ovo završava kad prijeđete na nešto drugo';

  @override
  String episodeTaskCaptured(String text) {
    return 'Zadatak zabilježen: $text';
  }

  @override
  String episodeReminderCaptured(String text) {
    return 'Podsjetnik zabilježen: $text';
  }

  @override
  String episodeTaskSaved(String text) {
    return 'Zadatak spremljen: $text';
  }

  @override
  String episodeAddingFromOmi(String duration) {
    return 'dodaje se $duration s vašeg Omija';
  }

  @override
  String get episodeListeningNow => 'Sluša sada';

  @override
  String get deviceHeardToday => 'Čuto danas';

  @override
  String get deviceToSync => 'za sinkronizaciju';

  @override
  String get deviceRightNow => 'Trenutno';

  @override
  String deviceLiveEpisode(String duration) {
    return 'Epizoda uživo · $duration';
  }

  @override
  String get deviceCatchingUp => 'Sustiže';

  @override
  String deviceCatchingUpProgress(int done, int total) {
    return '$done od $total min';
  }

  @override
  String get deviceControls => 'Kontrole';

  @override
  String homeBackgroundLine(String items) {
    return 'Također: $items';
  }

  @override
  String get deviceOnboardingPressButtonTitle => 'Pritisnite gumb na Omiju';

  @override
  String get deviceOnboardingPressButtonSubtitle => 'Jedan kratki pritisak. Zatim pitajte bilo što.';

  @override
  String get deviceOnboardingAskNowTitle => 'Postavite pitanje';

  @override
  String get deviceOnboardingAskNowSubtitle => 'Recite naglas. Omi sluša.';

  @override
  String get deviceOnboardingPressAgainHint => 'Gotovo? Pritisnite gumb ponovno za slanje.';

  @override
  String trialUpsellTitle(int days) {
    return 'Isprobajte Omi Pro besplatno $days dana';
  }

  @override
  String get trialUpsellCardNote => 'Dodajte karticu za početak. Danas ne plaćate ništa.';

  @override
  String trialUpsellRenewalTerms(int days) {
    return 'Nakon $days dana počinje plaćeni plan po cijeni ispod, osim ako ranije ne otkažete. Otkažite u „Postavke > Plan i korištenje”.';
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
  String get pairingPowerOnTitle => 'Uključi svoj Omi';

  @override
  String get pairingPowerOnSubtitle => 'Pritisnite gumb jednom i držite ga blizu telefona.';

  @override
  String get walkthroughBackgroundRecordingNote => 'To je to. Omi će nastaviti snimati vaše razgovore u pozadini.';

  @override
  String get noThanks => 'Ne, hvala';

  @override
  String get recapInTheBackground => 'U pozadini';

  @override
  String retentionOfferAccept(int percent) {
    return 'Ostani uz $percent% popusta';
  }

  @override
  String retentionOfferBody(String price, int months) {
    return 'Ostani i plaćaj $price mjesečno sljedećih $months mjeseca.';
  }

  @override
  String retentionOfferApplied(int percent, int months) {
    return 'Gotovo. $percent% popusta sljedećih $months mjeseca.';
  }

  @override
  String get othersSpeakerLabel => 'Ostali';

  @override
  String get livePreviewListening => 'Listening… words appear here as you speak.';

  @override
  String get livePreviewStarting => 'Starting live preview…';

  @override
  String get openLoopAnswerDone => 'Gotovo';

  @override
  String get openLoopAnswerRemind => 'Podsjeti me kasnije';

  @override
  String get openLoopAnswerDrop => 'Odbaci';

  @override
  String get syncRejectionInvalidDate => 'Nevažeći datum snimanja';

  @override
  String get syncDeleteKeptUploading => 'Neki su se dijelovi još uvijek prijenosu i zadržani su';

  @override
  String get syncRejectionServer => 'Server je odbio';

  @override
  String get syncRejectionTooLarge => 'Preveliko';

  @override
  String get syncCardUploadsPaused => 'Prijenos je kratko pauziran. Nastavit će se automatski.';

  @override
  String episodeContinues(Object title) {
    return 'Nastavlja „$title”';
  }

  @override
  String episodeLiveSince(Object time) {
    return '· od $time';
  }

  @override
  String get episodeNotesStartWithTranscript => 'Bilješke počinju kad stigne konačni transkript.';

  @override
  String livePreviewBehind(Object duration) {
    return 'Konačni transkript kasni oko $duration';
  }

  @override
  String get livePreviewCatchingUp => 'Konačni transkript sustiže';

  @override
  String get livePreviewNoEngineBody => 'Tvoje riječi se ovdje pojavljuju minutu ili dvije nakon što ih izgovoriš.';

  @override
  String get livePreviewOnPhoneDivider => 'Upravo sada, na ovom telefonu';

  @override
  String get livePreviewTurnOnLiveText => 'Uključi tekst uživo';

  @override
  String get onTheWayUploadsByItself => 'Slanje ide samo. Razgovori se dopunjuju kako stigne.';

  @override
  String get onTheWayUploadsWhenOnline =>
      'Slanje ide samo kad ponovno budeš online. Razgovori se dopunjuju kako stigne.';

  @override
  String get onTheWayDayUploading => 'Šalje se';

  @override
  String get onTheWayDayNext => 'Na redu';

  @override
  String get onTheWayDayQueued => 'U redu čekanja';

  @override
  String get onTheWayNoDate => 'Bez datuma';

  @override
  String get onTheWayFootnote =>
      'Snimci koji ne uspiju i dalje se pokušavaju u pozadini. Sve što ne možemo transkribirati automatski nam se prijavljuje.';

  @override
  String deleteLocalRecordingsWarning(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          '$count snimke još nisu prenesene. Ako ih sada izbrišete, izgubit ćete ih — ostavite aplikaciju otvorenom dok se prijenos ne dovrši.',
      one:
          '1 snimka još nije prenesena. Ako je sada izbrišete, izgubit ćete je — ostavite aplikaciju otvorenom dok se prijenos ne dovrši.',
    );
    return '$_temp0';
  }

  @override
  String get deleteConfirmGraceSubtitle => 'Prije odlaska pogledajte što će se dogoditi s vašim podacima.';

  @override
  String get deletePauseConfirmation => 'Omi je pauziran. Snimanje možete nastaviti kad god želite.';

  @override
  String deleteProcessingKept(int count, int days) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count snimaka se još obrađuje. Čuvaju se na tvom računu još ',
      one: '1 snimka se još obrađuje. Čuva se na tvom računu još ',
    );
    String _temp1 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: '$days dana.',
      one: '1 dan.',
    );
    return '$_temp0$_temp1';
  }

  @override
  String deleteDataErasedAfterDays(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: 'Vaše uspomene i razgovori bit će izbrisani nakon $days dana.',
      one: 'Vaše uspomene i razgovori bit će izbrisani nakon 1 dana.',
    );
    return '$_temp0';
  }

  @override
  String get deleteAppsDisconnectImmediately => 'Vaše aplikacije i integracije odmah će se odspojiti.';

  @override
  String get deleteSubscriptionImmediately => 'Vaša pretplata odmah će se otkazati.';

  @override
  String get deleteRestoreTitle => 'Brisanje vašeg računa je na čekanju';

  @override
  String get deleteRestoreSubtitle => 'Predomislili ste se? Vratite račun prije nego što se izbriše.';

  @override
  String get deleteRestoreKeepData => 'Vratite svoje uspomene i razgovore.';

  @override
  String get deleteRestoreBillingNotice =>
      'Vaša pretplata ostaje otkazana. Nakon vraćanja ponovno povežite aplikacije i integracije.';

  @override
  String deleteRestoreDaysRemaining(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: 'Imaš još $days dana za oporavak svog računa.',
      one: 'Imaš još 1 dan za oporavak svog računa.',
    );
    return '$_temp0';
  }

  @override
  String get deleteRestoreButton => 'Vrati moj račun';

  @override
  String get deleteFinishButton => 'Dovrši brisanje';

  @override
  String get deleteFinishNowButton => 'Izbriši moj račun sada';

  @override
  String get deleteFinishNowWarning =>
      'Time završava razdoblje za vraćanje. Vaš račun i njegove snimke bit će trajno izbrisani.';

  @override
  String get deleteRestoreLessThanDayRemaining => 'Imaš manje od jednog dana za oporavak svog računa.';

  @override
  String get deleteFinishNowTitle => 'Obrisati svoj račun?';

  @override
  String get syncHealthAlerts => 'Upozorenja o stanju sinkronizacije';

  @override
  String get syncHealthAlertsDescription => 'Upozori me ako Omi nije sinkronizirao snimke dulje od jednog dana';

  @override
  String get syncStallAlertTitle => 'Omi se ne sinkronizira';

  @override
  String syncStallAlertBody(int hours) {
    return 'Snimke se nisu sinkronizirale s vašeg Omija dulje od $hours sati. Otvorite Omi da biste provjerili vezu uređaja.';
  }

  @override
  String get activityAttentionSyncStalledTitle => 'Omi se ne sinkronizira';

  @override
  String activityAttentionSyncStalledSubtitle(int hours) {
    return 'Nijedna snimka nije sinkronizirana dulje od $hours sati';
  }

  @override
  String get yearlySwitchTitle => 'Prijeđi na godišnje';

  @override
  String yearlySwitchRowSavings(String amount) {
    return 'Uštedite $amount godišnje';
  }

  @override
  String yearlySwitchHomeTitle(String amount) {
    return 'Uštedite $amount godišnje uz godišnje plaćanje';
  }

  @override
  String yearlySwitchFirstYearHeadline(String monthly) {
    return 'Godišnje: $monthly/mj. prve godine';
  }

  @override
  String yearlySwitchFirstYearBilled(String price, String yearly) {
    return 'Naplata godišnje: $price za prvu godinu, zatim $yearly godišnje';
  }

  @override
  String get yearlySwitchHomeSubtitle => 'Isti plan, plaćanje jednom godišnje';

  @override
  String get yearlySwitchPlanLabel => 'Plan';

  @override
  String yearlySwitchPlanValue(String plan, String price) {
    return '$plan, $price godišnje';
  }

  @override
  String get yearlySwitchFirstYearLabel => 'Prva godina';

  @override
  String yearlySwitchFirstYearValue(String monthly, String price) {
    return '$monthly/mj., $price godišnje';
  }

  @override
  String get yearlySwitchDueToday => 'Za plaćanje danas';

  @override
  String get yearlySwitchRenews => 'Obnavlja se';

  @override
  String yearlySwitchRenewsAt(String date, String price) {
    return '$date po cijeni $price';
  }

  @override
  String get yearlySwitchCreditNote => 'Uključuje kredit za ostatak ovog mjeseca.';

  @override
  String get yearlySwitchDeclined => 'Plaćanje je odbijeno. I dalje plaćate mjesečno.';

  @override
  String get yearlySwitchFailed => 'Prelazak nije uspio. I dalje plaćate mjesečno.';

  @override
  String get yearlySwitchPreviewFailed => 'Cijenu nije moguće učitati.';

  @override
  String get yearlySwitchUnavailable => 'Godišnje plaćanje trenutačno nije dostupno za vaš plan.';

  @override
  String get yearlySwitchDoneTitle => 'Sada plaćate godišnje';

  @override
  String yearlySwitchDoneBody(String amount, String date) {
    return 'Danas naplaćeno $amount. Obnavlja se $date.';
  }

  @override
  String chatAppsWaitingMessageIn(String app) {
    return 'Pošalji poruku u aplikaciji $app. Ovaj se zaslon ažurira čim je Omi primi.';
  }

  @override
  String chatAppsCodeExpiredMessageIn(String app) {
    return 'Dohvati novi kôd i pošalji ga iz aplikacije $app.';
  }

  @override
  String get episodeWritingNotes => 'Pišemo bilješke…';

  @override
  String get homeStepTranscribing => 'Transkribiramo…';

  @override
  String get episodeWritingNotesDetail => 'Najprije dovršavamo transkript. Možete napustiti ovu stranicu.';

  @override
  String episodeCoversUpTo(Object time) {
    return 'Pokriva do $time · potpune bilješke po završetku';
  }

  @override
  String liveTranscribedUpTo(Object time) {
    return 'Transkribirano do $time';
  }

  @override
  String liveAudioSaved(Object duration) {
    return 'Spremljeno $duration';
  }

  @override
  String get liveAudioSavedDetail => 'Govornici i konačni transkript pojavit će se ovdje tijekom prijenosa.';

  @override
  String get searchNoiseFilter => 'Kratki isječci';

  @override
  String reviewChangeConversationCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Razgovora: $count',
      one: '1 razgovor',
    );
    return '$_temp0';
  }

  @override
  String reviewChangePlaceCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Mjesta: $count',
      one: '1 mjesto',
    );
    return '$_temp0';
  }

  @override
  String reviewChangeShowAll(int count) {
    return 'Prikaži sve ($count)';
  }

  @override
  String get reviewChangeSeeEvidence => 'Pogledaj dokaze';

  @override
  String get reviewChangeViewTask => 'Prikaži zadatak';

  @override
  String get dreamReportShadowBanner =>
      'Način pregleda: Dream prikazuje što bi promijenio, ali se u vašem računu zasad ništa ne mijenja.';

  @override
  String dreamReportStats(int records, int tokens) {
    return 'Pročitano stavki: $records · tokena: $tokens';
  }

  @override
  String get dreamReportFeedback => 'Prijavljeno timu Omi';

  @override
  String dreamReportPasses(int count, int limit) {
    return 'Danas $count od $limit prolaza';
  }

  @override
  String dreamReportQueued(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count promjena čeka',
      one: '1 promjena čeka',
      zero: 'Nema promjena na čekanju',
    );
    return '$_temp0';
  }

  @override
  String dreamReportDropped(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count starijih promjena preskočeno',
      one: '1 starija promjena preskočena',
    );
    return '$_temp0';
  }

  @override
  String dreamReportPrivacyHeld(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count izvješća zadržano zbog privatnosti',
      one: '1 izvješće zadržano zbog privatnosti',
    );
    return '$_temp0';
  }

  @override
  String get syncStepLabelDownload => 'Omi → telefon';

  @override
  String get syncStepLabelUpload => 'Slanje';

  @override
  String get syncStepLabelTranscribe => 'Transkripcija';

  @override
  String get syncDetailsForSupport => 'Za podršku';

  @override
  String get episodeOnDeviceNotesFootnote =>
      'Nastaju na tvom telefonu dok pričaš. Potpune bilješke stižu s konačnim transkriptom.';

  @override
  String get episodeOnThisPhone => 'Na ovom telefonu';

  @override
  String get livePreviewNoEngineTitle => 'Sigurno snima';

  @override
  String get onTheWayDetailsForSupport => 'Detalji za podršku';

  @override
  String homeNoiseFoldHidden(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count kratkih isječaka skriveno',
      one: '1 kratki isječak skriven',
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
      other: 'Skrij $count kratkih isječaka',
      one: 'Skrij 1 kratki isječak',
    );
    return '$_temp0';
  }

  @override
  String get speakerWholeRecording => 'Primijeni na cijelu snimku';

  @override
  String get speakerSelectionChanged => 'Govornik se promijenio. Ponovno odaberite retke.';

  @override
  String speakerRenameIssue(String reason) {
    String _temp0 = intl.Intl.selectLogic(
      reason,
      {
        'limit': 'Snimka je prevelika. Odaberite manje redaka u jednom razgovoru.',
        'partial': 'Neki su retci spremljeni. Odaberite preostale i pokušajte ponovno.',
        'other': 'Neki su retci spremljeni. Odaberite preostale i pokušajte ponovno.',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerRecordingCoverage(String state, int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Preimenovano je $count redaka samo u dostupnim razgovorima.',
      one: 'Preimenovano je 1 redaka samo u dostupnim razgovorima.',
    );
    String _temp1 = intl.Intl.selectLogic(
      state,
      {
        'scope': 'Drugi retci ovog glasa (obuhvat snimke nije potvrđen)',
        'other': '$_temp0',
      },
    );
    return '$_temp1';
  }

  @override
  String get episodeFinishingUp => 'Dovršavanje…';

  @override
  String get buildAndShareApp => 'Izgradi i dijeli vlastitu aplikaciju';

  @override
  String get membersAndCounting => '8000+ članova i broj raste.';

  @override
  String get privacyIntro =>
      'U Omi smo posvećeni zaštiti tvoje privatnosti. Ova stranica ti omogućava kontrolu kako se tvoji podaci spremi i koriste.';

  @override
  String get dataProtectionDesc =>
      'Tvoji podaci su zaštićeni po zadanoj postavci snažnom enkripcijom. Pregled svojih postavki i budućih opcija privatnosti ispod.';

  @override
  String get transcriptionConfig => 'Konfiguriraj pružatelja STT-a';

  @override
  String get importDataConfig => 'Uvezi podatke iz drugih izvora';

  @override
  String get understandingSubtitle => 'Riječi razumljene iz tvojih razgovora.';

  @override
  String get rememberingSubtitle => 'Činjenice i detalji zapamćeni za tebe.';

  @override
  String get debugLogsDesc => 'Pomaže u dijagnozi problema';

  @override
  String get deleteKnowledgeGraphMessage =>
      'Ovo će obrisati sve izvedene podatke grafa znanja (čvorove i veze). Tvoje izvorne uspomene će ostati sigurne. Graf će biti ponovno izgrađen s vremenom ili na sljedeći zahtjev.';

  @override
  String get deleteKnowledgeGraphDesc => 'Obriši sve čvorove i veze';

  @override
  String get enhanceTranscriptAccuracyDesc =>
      'Kako se naš model poboljšava, možemo pružiti bolje rezultate transkripcije za tvoje snimke.';

  @override
  String get bestInClassTranscription => 'Najbolja transkripcija sa nultom postavkom';

  @override
  String get optimizedForConversation => 'Optimizirano za razgovor';

  @override
  String get highAccuracy => 'Visoka točnost';

  @override
  String get privacyFirst => 'Privatnost na prvom mjestu';

  @override
  String get keepGoing => 'Nastavi, odličan ti je posao';

  @override
  String get personalGrowthJourney => 'Vaš put osobnog rasta sa AI koji sluša svaku vašu riječ.';

  @override
  String get memoryAllowUse => 'Dopusti korištenje';

  @override
  String get memoryDontUse => 'Nemoj koristiti';

  @override
  String get alwaysInContext => 'Uvijek u kontekstu';

  @override
  String get firmwareBatteryAbove15 => 'Baterija iznad 15%';

  @override
  String get configureSttProvider => 'Konfigurira davatelja STT-a';

  @override
  String get clearAllNodesAndConnections => 'Obriši sve čvorove i veze';

  @override
  String get welcomeToOmiDescription =>
      'Dobrodošao u Omi! Tvoj AI suputnik je spreman da te pomogne sa razgovorima, zadacima i još mnogo toga.';

  @override
  String get conversationsProcessedAutomatically => 'Razgovori se obrađuju automatski';

  @override
  String get getInsightsInstantly => 'Dobij uvide i sažetke odmah';

  @override
  String get dailyScoreDescription => 'Ocjena koja ti pomaže da bolje\nfokusiš se na izvršavanje.';

  @override
  String get startConversation => 'Pokreni razgovor i neka počne magija';

  @override
  String get wearableAiCompanion => 'AI suputnik koji se nosi';

  @override
  String get organizeAndControlMemories => 'Organiziraj i upravljaj svojima uspomenama';

  @override
  String get setAllMemoriesToPrivate => 'Postavi sve uspomene na privatnu vidljivost';

  @override
  String get setAllMemoriesToPublic => 'Postavi sve uspomene na javnu vidljivost';

  @override
  String get selectPreferredLanguageForBestExperience => 'Odaberite željeni jezik za najbolje Omi iskustvo';

  @override
  String get enableFeaturesForBestExperience => 'Omogućite značajke za najbolje Omi iskustvo na vašem uređaju.';

  @override
  String get deliveryTimeDescription => 'Kada primiti svoj dnevni sažetak';

  @override
  String get configureSTTProvider => 'Konfigurirajte STT davatelja';

  @override
  String get setConversationEndDescription => 'Postavite kada se razgovori automatski završavaju';

  @override
  String get clearNodesDescription => 'Obriši sve čvorove i veze';

  @override
  String get deleteKnowledgeGraphWarning =>
      'Ovo će obrisati sve izvedene podatke grafa znanja. Vaše izvorne uspomene ostaju sigurne.';

  @override
  String get createAndShareYourApp => 'Kreirajte i dijelite svoju aplikaciju';

  @override
  String get e2eeDescription =>
      'Šifriranje od kraja do kraja je zlatni standard za privatnost. Kada je omogućeno, vaši podaci se šifriraju na vašem uređaju prije nego što se pošalju našim poslužiteljima. To znači da nitko, čak ni Omi, ne može pristupiti vašem sadržaju.';

  @override
  String get secureEncryptionDescription =>
      'Vaši podaci se šifriraju s ključem jedinstvenim za vas na našim poslužiteljima, hostiranim na Google Cloud-u. To znači da je vaš sadržaj u neobrađenom obliku nedostupan svima, uključujući Omi osoblje ili Google, izravno iz baze podataka.';

  @override
  String get e2eeCardDescription =>
      'Omogućite za maksimalnu sigurnost gdje samo vi možete pristupiti svojim podacima. Dodirnite kako bi saznali više.';

  @override
  String get yourOmiUnleashed => 'Vaš Omi, oslobođen. Idite na unlimited za beskonačne mogućnosti.';

  @override
  String get privacyIntroText =>
      'U Omiju shvaćamo vašu privatnost vrlo ozbiljno. Želimo biti transparentni o podacima koje prikupljamo i kako ih koristimo kako bismo poboljšali naš proizvod za vas. Evo što trebate znati:';

  @override
  String get commitmentText =>
      'Posvećeni smo korištenju podataka koje prikupljamo samo da bi Omi bio bolji proizvod za vas. Vaša privatnost i povjerenje su nam najvažniji.';

  @override
  String get thankYouText =>
      'Hvala vam što ste vrijedni korisnik Omija. Ako imate bilo koja pitanja ili zabrinute, slobodno nam napišite na team@basedhardware.com.';

  @override
  String get knowledgeGraphDeleteDescription =>
      'Ovo će izbrisati sve izvedene podatke grafa znanja (čvorove i veze). Vaša originalna sjećanja će ostati sigurna. Graf će se ponovno izgraditi tijekom vremena ili na sljedeći zahtjev.';

  @override
  String get howPeopleWorks =>
      'Kada se osoba kreira, možete otići na transkripciju razgovora i dodijeliti joj odgovarajuće segmente, na taj način će Omi moći prepoznati i njezin govor!';

  @override
  String get buildAndShareYourCustomApp => 'Izgradite i podijelite svoju prilagođenu aplikaciju';

  @override
  String get onboardingChooseYourPreference => 'Odaberite vašu preferencu';

  @override
  String get onboardingGrantRequiredAccess => 'Dodijelite potreban pristup';

  @override
  String get apiEnvironmentDescription => 'Odaberite kojem backend-u se želite povezati';

  @override
  String get phoneCallsUpsellFeature4 => 'Vaši pozivi ostaju privatni i sigurni';

  @override
  String get omisStorageDesc =>
      'Kada vaš Omi nije povezan s vašim telefonom, on pohranjuje audio lokalno na svojoj ugrađenoj memoriji. Nikad ne gubite snimku.';

  @override
  String get permissionsSetupDescription => 'Omogućite nekoliko dozvola kako bi Omi mogao raditi svoju magiju.';

  @override
  String get architectSubtitle => 'Napredni AI — tisuće razgovora + agentna automatizacija';

  @override
  String syncCardProgressOf(int current, int total) {
    return '$current od $total';
  }

  @override
  String get newestFirst => 'Najnovije prvo';

  @override
  String get backgroundModeNote => 'Zasad radi samo s Omi uređajima i neprestano se poboljšava.';

  @override
  String conversationsNotCapturedCount(int count) {
    return 'Nije snimljeno ($count)';
  }

  @override
  String get speakerTagPromptSubtitle => 'Brza provjera glasova iz posljednja dva dana';

  @override
  String transcriptionsPendingCount(int count) {
    return 'Transkripcije na čekanju $count';
  }

  @override
  String get captureRecoveryBanner => 'Omi ne šalje zvuk — dodirnite za ponovno povezivanje';

  @override
  String get capturePendantDisconnectedDetail =>
      'Privjesak je izgubio vezu s ovim telefonom. Omi će se sam ponovno povezati kad je privjesak uključen i u blizini. Sve dosad snimljeno je sigurno.';

  @override
  String get capturePendantDisconnectedShort => 'Omi će se sam ponovno povezati';

  @override
  String pinPersonSubtitle(String name) {
    return 'Zadrži osobu $name i očekuj je u svojim razgovorima';
  }

  @override
  String get pinPersonHonestLine => 'Omi pita prije nego što upari slične glasove.';

  @override
  String speakerTagPromptHintConfirm(String name) {
    return '„Da” povećava pouzdanost osobe $name.';
  }

  @override
  String get localCopiesSection => 'Lokalne kopije';

  @override
  String get forYou => 'Za vas';

  @override
  String get stopThese => 'Zaustavi ovo';

  @override
  String get addToTasks => 'Dodaj u zadatke';

  @override
  String get showInTranscript => 'Prikaži transkript';

  @override
  String tentativeTaskDueDate(String date) {
    return 'Rok oko $date';
  }

  @override
  String tentativeTaskDueDateSemantics(String date) {
    return 'Okvirni rok $date';
  }

  @override
  String get openTask => 'Otvori zadatak';

  @override
  String get completeTask => 'Dovrši zadatak';

  @override
  String get reopenTask => 'Ponovno otvori zadatak';

  @override
  String get addingToTasks => 'Dodaje se u zadatke';

  @override
  String get taskAddedToTasks => 'Zadatak stvoren';

  @override
  String get completedStatus => 'Dovršeno';

  @override
  String get notCompletedStatus => 'Na čekanju';

  @override
  String get referralAffiliate => 'Partnerski program';

  @override
  String get referralCampaignTerms =>
      'Prijatelji dobivaju 10% popusta na Omi uređaje. Kupnje prva 2 različita prijatelja otključavaju 2 mjeseca Pro, kupnje sljedeća 3 različita prijatelja još 3. Najviše 5 prijatelja i ukupno 5 mjeseci.';

  @override
  String referralMilestone(int months, int count, int target) {
    return '$months mjeseci Pro · $count/$target kupnji';
  }

  @override
  String get referralClaim => 'Preuzmi nagradu';

  @override
  String referralClaimed(int months) {
    return 'Preuzeto $months mjeseci Pro';
  }

  @override
  String get referralRewardPending => 'Nagrada se čuva do kraja plaćene pretplate.';

  @override
  String get referralCampaignTitle => 'Preporučite Omi. Dobijte besplatni Pro.';

  @override
  String get referralCampaignSubtitle => 'Njima 10% popusta na Omi. Tebi do 5 mjeseci Pro.';

  @override
  String get referralShareInvite => 'Podijeli pozivnicu';

  @override
  String get referralYourRewards => 'Tvoje nagrade';

  @override
  String get referralRewardFirstTitle => '2 mjeseca Pro';

  @override
  String get referralRewardFirstDetail => 'Kad 2 prijatelja kupe Omi';

  @override
  String get referralRewardSecondTitle => 'Još 3 mjeseca';

  @override
  String get referralRewardSecondDetail => 'Kad još 3 prijatelja kupe';

  @override
  String get referralClaimShort => 'Preuzmi';

  @override
  String get paymentDeclinedTitle => 'Vaša kartica je odbijena';

  @override
  String paymentDeclinedMonthlyMessage(String plan, String price) {
    return 'Ažurirajte karticu ili vratite $plan za $price mjesečno';
  }

  @override
  String paymentDeclinedAutoMonthlyMessage(String yearly, String date, String monthly, String settings) {
    return 'Vaše godišnje plaćanje od $yearly nije prošlo. $date ili kasnije prebacit ćemo vas na mjesečni plan po cijeni od $monthly mjesečno. Ažurirajte karticu da ostanete na godišnjem ili otkažite u $settings.';
  }

  @override
  String get monthlyMoveTitle => 'Sada ste na mjesečnom planu';

  @override
  String monthlyMoveMessage(String date, String price, String settings, String email) {
    return '$date naplaćeno je $price i plan se obnavlja mjesečno. Otkažite u $settings. Za povrat novca pišite na $email.';
  }

  @override
  String get trialChargeDeclinedMessage => 'Vaš Omi plan nije započeo. Ažurirajte karticu da ga uključite.';

  @override
  String paymentDeclinedKeepPlanMessage(String plan) {
    return 'Ažurirajte karticu kako biste zadržali $plan';
  }

  @override
  String paymentDeclinedMessage(Object plan) {
    return 'Ažurirajte karticu kako biste vratili $plan';
  }

  @override
  String get hasLinkedTasksLabel => 'Ima povezane zadatke';

  @override
  String get hasTasksFilter => 'Sa zadacima';

  @override
  String firmwareUpdateNotInstalledMessage(String version) {
    return 'The update didn\'t install. Your pendant is still on $version. Please try again.';
  }

  @override
  String firmwareUpdateNotInstalledCv1Message(String version) {
    return 'Ažuriranje se nije instaliralo. Vaš privjesak i dalje radi na trenutnom firmveru ($version). Umjesto ponovnog pokušaja ažuriranja obratite se podršci.';
  }

  @override
  String get firmwareUpdateUnconfirmedMessage =>
      'Couldn\'t confirm the update. Your pendant hasn\'t reconnected yet. Keep it nearby and check its firmware version before trying again.';

  @override
  String get firmwareUpdateUnconfirmedTitle => 'Update Not Confirmed';

  @override
  String get firmwareVerifyingInstallation => 'Confirming installation… This may take up to 3 minutes.';

  @override
  String get monthlySwitchTitle => 'Prijeđi na mjesečno';

  @override
  String monthlySwitchPlanValue(String plan, String price) {
    return '$plan, $price mjesečno';
  }

  @override
  String monthlySwitchNote(String yearly) {
    return 'Zamjenjuje neplaćenu godišnju naplatu od $yearly. Obnavlja se mjesečno. Otkažite bilo kada.';
  }

  @override
  String get monthlySwitchDeclined => 'Plaćanje je odbijeno. Vaš plan nije promijenjen.';

  @override
  String get monthlySwitchUnavailable => 'Prelazak trenutačno nije dostupan. Umjesto toga ažurirajte karticu.';

  @override
  String get monthlySwitchDoneTitle => 'Sada plaćate mjesečno';

  @override
  String monthlySwitchDoneBody(String price) {
    return 'Danas plaćeno $price. Obnavlja se mjesečno.';
  }

  @override
  String get processingDeleteScopeChanged => 'Popis obrade se promijenio. Pregledajte ga i pokušajte ponovno.';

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
      other: '$limitString besplatnih minuta',
      one: '$limitString besplatne minute',
    );
    return 'Iskorišteno $usedString od $_temp0';
  }

  @override
  String freeMinutesResets(String date) {
    return 'Obnavlja se $date';
  }

  @override
  String get freeCapBody => 'Besplatna transkripcija u oblaku je pauzirana.';

  @override
  String get omiProPlanName => 'Omi Pro';

  @override
  String get freeCapProUnlimited => 'Neograničena transkripcija u oblaku';

  @override
  String get freeCapProAccuracy => 'Najbolja točnost';

  @override
  String get freeCapProWaiting => 'Transkribira vaše snimke na čekanju';

  @override
  String get planChoiceRowTitle => 'Odaberite kako nastaviti s transkripcijom';

  @override
  String get planChoiceRowSubtitle => 'Omi Pro ili na ovom telefonu';

  @override
  String get freeCapPhoneSubtitle => 'Besplatno. Ostaje uključeno dok se ne vratite.';

  @override
  String get transcribingOnThisPhone => 'Transkripcija na ovom telefonu';

  @override
  String get getPro => 'Nabavite Pro';

  @override
  String get unlock => 'Otključaj';

  @override
  String get transcribeWith => 'Transkribiraj pomoću';

  @override
  String get omiCloud => 'Omi oblak';

  @override
  String get thisPhone => 'Ovaj telefon';

  @override
  String get onDeviceReady => 'Spremno';

  @override
  String cloudMinutesLeft(int left, int limit, String date) {
    return 'Preostalo $left od $limit min · obnavlja se $date';
  }

  @override
  String cloudMinutesAvailable(int minutes) {
    return 'Dostupno $minutes minuta u oblaku';
  }

  @override
  String get switchBack => 'Vrati se';

  @override
  String get setUpThisPhone => 'Postavite ovaj telefon';

  @override
  String get speechRecognition => 'Prepoznavanje govora';

  @override
  String get audioStaysOnPhone => 'Zvuk ostaje na vašem telefonu';

  @override
  String onDeviceModelDownloadSize(int size) {
    return 'Preuzimanje $size MB';
  }

  @override
  String get downloadNow => 'Preuzmi sada';

  @override
  String get onWifiLater => 'Kasnije na Wi-Fi';

  @override
  String get conversationWritingSummary => 'Pišemo vaš sažetak…';

  @override
  String get onTheWayServerWork => 'Rad koji je prijavio poslužitelj';

  @override
  String get finishNothingToProcess => 'Još nema ničega za obradu.';

  @override
  String get finishStillProcessing => 'Još se obrađuje. Pojavit će se na početnoj.';

  @override
  String get finishBackToHome => 'Natrag na početnu';

  @override
  String get conversationSummaryWhenItEnds => 'Sažetak kada ovaj razgovor završi';

  @override
  String get deviceUploadsWaitingOnServer => 'Prijenosi koji čekaju na serveru';

  @override
  String get syncSectionUploaded => 'Preneseno';

  @override
  String get deviceUploadsWaitingOnServerSubtitle => 'Tvoj je audio siguran na tvom uređaju ili telefonu';

  @override
  String conversationSummaryThrough(String time) {
    return 'Sažetak do $time';
  }

  @override
  String get conversationRecentTranscript => 'Nedavna transkripcija';

  @override
  String get finishAlreadySaved => 'Već je spremljeno. Nalazi se na Početnoj.';

  @override
  String get finishAudioNotReceived => 'Audio je još na putu.';

  @override
  String get finishFailedOffline => 'Nije prošlo. Vaš audio je siguran.';

  @override
  String get finishFailed => 'Nije prošlo. Vaš audio je siguran.';

  @override
  String get micBlockedCannotRecord => 'Dozvolite mikrofonu snimanje.';

  @override
  String get couldNotStartRecording => 'Snimanje se nije moglo pokrenuti.';

  @override
  String get restorePurchasesFailed => 'Nismo mogli provjeriti vaš plan.';

  @override
  String get firmwareCheckFailed => 'Nismo mogli provjeriti ažuriranja.';

  @override
  String get conversationStillPublic => 'I dalje je podijeljeno poveznicom.';

  @override
  String get goalSaveFailed => 'Nismo mogli spremiti vaš cilj.';

  @override
  String get goalDeleteFailed => 'Nismo mogli obrisati. Cilj je vraćen.';

  @override
  String get goalsLoadFailed => 'Nismo mogli učitati vaše ciljeve.';

  @override
  String get missingTargetEndedRecording => 'To snimanje je završeno.';

  @override
  String get missingTargetMemory => 'Ta uspomena više ne postoji.';

  @override
  String get missingTargetTask => 'Taj zadatak više ne postoji.';

  @override
  String get missingTargetConversation => 'Nismo mogli otvoriti ovaj razgovor.';

  @override
  String get couldNotRefreshConversations => 'Osvježavanje nije uspjelo.';

  @override
  String get connectDeviceForOfflineSync => 'Povežite svoj Omi za sinkronizaciju.';

  @override
  String get useDifferentAccountMessage => 'Bit ćete odjavljeni, a Omi postavke na ovom telefonu bit će resetirane.';

  @override
  String get rayBanMetaNotFoundAfterSetup => 'Naočale nisu pronađene. Jesu li uključene?';

  @override
  String get couldNotMoveTask => 'Premještanje zadatka nije uspjelo.';

  @override
  String lockedTasksKept(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Obrisano. $count zaključanih zadataka je zadržano.',
      one: 'Obrisano. 1 zaključani zadatak je zadržan.',
    );
    return '$_temp0';
  }

  @override
  String get settingNotSaved => 'Nismo mogli spremiti tu promjenu.';

  @override
  String get couldNotLoadNotificationSettings => 'Nismo mogli učitati vaše postavke.';

  @override
  String get waitForOmiToFinish => 'Pričekajte da Omi završi.';

  @override
  String get voiceNoteTooShort => 'Prekratko. Držite za snimanje.';

  @override
  String get submitAppMissingFields => 'Za slanje dodajte naziv, opis, sliku, kategoriju i mogućnost.';

  @override
  String get appSetupNotFinished => 'Postavljanje još nije završeno.';

  @override
  String get finishNothingKeptTitle => 'Nema ničeg za zadržati';

  @override
  String get submitAppFinishDetails => 'Za slanje dovršite gore podatke o mogućnosti i cijeni.';

  @override
  String get finishNothingNew => 'Još nema ničeg novog.';

  @override
  String get takingLongerThanUsual => 'Traje duže nego obično. Uskoro će biti na Početnoj.';

  @override
  String get couldNotCheckOnIt => 'Nismo mogli provjeriti. Pokušajte ponovno.';

  @override
  String get upgradeToOpenThisOne => 'Nadogradite kako biste otvorili ovaj razgovor.';

  @override
  String get missingTargetConversationGone => 'Taj je razgovor obrisan.';

  @override
  String get cantConnectRightNow => 'Trenutačno se nije moguće povezati.';

  @override
  String get loadOlderFailed => 'Nije bilo moguće učitati starije. Dodirnite za novi pokušaj.';

  @override
  String listeningWithDuration(String duration) {
    return 'Slušanje · $duration';
  }

  @override
  String get conversationLiveNoEdits => 'Pričekajte da završi da biste ga promijenili.';

  @override
  String get finishedSummaryReady => 'Sažetak je gotov';

  @override
  String get writingSummaryStatus => 'Pisanje sažetka…';

  @override
  String get stillWorkingOnIt => 'I dalje radimo na tome.';

  @override
  String get deviceReadyToUse => 'Spremno za upotrebu';

  @override
  String get firmwareUpdateFirmwareTooOld =>
      'Firmver vašeg uređaja prestar je za ovo ažuriranje. Obratite se podršci za pomoć pri ažuriranju uređaja.';

  @override
  String get firmwareUpdateAppRequired =>
      'Ovo ažuriranje firmvera zahtijeva noviju verziju aplikacije Omi. Ažurirajte aplikaciju iz svoje trgovine aplikacija, a zatim ponovno provjerite.';

  @override
  String get quietPayerTitle => 'Nema snimki 5 dana';

  @override
  String get quietPayerMessage => 'Provjerite svoj Omi.';

  @override
  String get quietPayerCheck => 'Provjeri';

  @override
  String get playManageSubscription => 'Upravljaj pretplatom';

  @override
  String get playBilledByGoogle => 'Naplaćuje Google Play';

  @override
  String get playPurchasePending => 'Plaćanje je na čekanju. Omi Pro počinje kad ga Google Play potvrdi.';

  @override
  String get playRestoreOtherSignIn =>
      'Vaš Omi Pro je na drugom računu. Prijavite se računom kojim ste ga kupili ili se obratite podršci.';

  @override
  String get playRestoreUnavailable => 'Nismo mogli potvrditi kupnju. Pokušajte ponovno ili se obratite podršci.';

  @override
  String get playRestoreSwitch => 'Promijeni račun';

  @override
  String get playRestoreSupport => 'Kontaktiraj podršku';

  @override
  String get playPurchaseOtherAccount => 'Ova kupnja na Google Playu pripada drugom Omi računu.';

  @override
  String get playPurchaseNotConfirmed => 'Kupnju još nismo mogli potvrditi. Pokušat ćemo ponovno automatski.';

  @override
  String get playRenewalTerms =>
      'Automatski se obnavlja po prikazanoj cijeni dok ne otkažete. Upravljajte ili otkažite bilo kada na Google Playu.';

  @override
  String get playPaidAppUnavailable => 'Nije dostupno na Androidu';

  @override
  String get pageNotAvailableInApp => 'Ova stranica nije dostupna u aplikaciji.';

  @override
  String get shopOrderPlacedCheckEmail => 'Narudžba je poslana. Potvrdu potražite u e-pošti.';

  @override
  String get prepaidCodeOnlyEntry => 'Iskoristi unaprijed plaćeni kod';

  @override
  String get prepaidCodeOnlyDiscountError => 'Ovdje se mogu iskoristiti samo potpuno unaprijed plaćeni kodovi.';

  @override
  String get prepaidCodeEntry => 'Imate kôd?';

  @override
  String get prepaidCodeTitle => 'Iskoristite kôd';

  @override
  String get prepaidCodeFieldHint => 'Unesite svoj kôd';

  @override
  String get prepaidCodeRedeem => 'Iskoristi';

  @override
  String get prepaidCodeRedeemed => 'Kôd je iskorišten';

  @override
  String prepaidCodeResult(String reason) {
    String _temp0 = intl.Intl.selectLogic(
      reason,
      {
        'invalid': 'Ovaj kôd nije valjan. Provjerite ga i pokušajte ponovno.',
        'used': 'Ovaj kôd je već iskorišten.',
        'expired': 'Ovaj kôd je istekao.',
        'hasPlan': 'Već imate plan. Vaš kôd nije iskorišten. Iskoristite ga kada vam plan istekne.',
        'notPrepaid': 'Ovaj kôd ne može se iskoristiti ovdje. Iskoristite ga kada odaberete plan.',
        'notEligible': 'Ovaj kôd ne može se koristiti na ovom računu.',
        'rateLimited': 'Previše pokušaja. Pokušajte kasnije.',
        'other': 'Nešto nije u redu. Pokušajte ponovno.',
      },
    );
    return '$_temp0';
  }

  @override
  String get playStripeBilledOnWeb => 'Naplaćuje se putem omi.me. Otkažite ovdje bilo kada.';

  @override
  String get playStripeBilledOnWebShort => 'Naplaćuje se putem omi.me.';

  @override
  String playStripePlanPaused(String plan) {
    return 'Vaš plan $plan je pauziran.';
  }

  @override
  String get firmwareNewestSupportedForDevice => 'Tvoj uređaj je već na najnovijoj podržanoj verziji firmvera';

  @override
  String get firmwareSyncRecordingsFirstTitle => 'Prvo sinkroniziraj svoje snimke';

  @override
  String get firmwareSyncRecordingsFirstMessage =>
      'Neke snimke još su na tvojem uređaju. Pričekaj da se sinkroniziraju na tvoj telefon, a zatim pokreni ažuriranje.';

  @override
  String get deleteFromServerTitle => 'Izbrisati posvuda?';

  @override
  String get deleteFromServerMessage =>
      'Ova je snimka prenesena, ali još nije transkribirana. Brisanjem se trajno briše i kopija na Omi poslužiteljima, pa nikada neće biti transkribirana. Ovo se ne može poništiti.';

  @override
  String get deletedRecordingAlreadyTranscribed =>
      'Već je transkribirana. Izbrišite njezin razgovor da biste je uklonili.';

  @override
  String get deletedRecordingWillBeProcessed =>
      'Obrada ove snimke će se nastaviti. Razgovor možeš izbrisati kad se pojavi.';

  @override
  String get deleteRecordingKeepsConversation =>
      'Brisanjem ovdje uklanjaš kopiju s telefona. Razgovori za već transkribirane snimke ostaju.';

  @override
  String get batteryRestartToRefresh => 'Ponovno pokrenite Omi za osvježavanje';

  @override
  String get transcriptHoldLineHint => 'Pritisnite i držite redak da imenujete tko govori.';

  @override
  String get experimentalDesign => 'Eksperimentalni dizajn';

  @override
  String get experimentalDesignDescription => 'Isprobajte novi dizajn prije objave.';

  @override
  String get endConversationShort => 'Završi';

  @override
  String get storageUploadedTitle => 'Već učitano';

  @override
  String get storageUploadedSubtitle => 'Transkribirano. Uklanjanjem kopije s telefona ništa ne gubite.';

  @override
  String get storageFreeUpSpace => 'Oslobodi prostor';

  @override
  String get storageNotUploadedTitle => 'Još nije učitano';

  @override
  String get storageNotUploadedWarning => 'Brisanjem se ovaj audio trajno gubi.';

  @override
  String get storageDeleteEverything => 'Obriši sve';

  @override
  String storageFreeUpTitle(String duration) {
    return 'Osloboditi $duration?';
  }

  @override
  String get storageFreeUpMessage => 'Uklanja kopiju već transkribiranog audia s ovog telefona. Vaši razgovori ostaju.';

  @override
  String get storageDeletePendingMessage =>
      'Ovaj audio nije učitan, pa ga nije moguće vratiti. Sinkronizacija se pauzira dok se briše.';

  @override
  String storageDeleteAllTitle(String duration) {
    return 'Obrisati svih $duration audia?';
  }

  @override
  String storageDeleteAllMessage(String duration) {
    return 'Uključuje $duration koji nije učitan i ne može se vratiti. Sinkronizacija se pauzira dok se briše.';
  }

  @override
  String get storageDeleteAllUploadedMessage =>
      'Uklanja sve snimke pohranjene na ovom telefonu. Vaši razgovori ostaju.';

  @override
  String get storageClearStopping => 'Zaustavljanje sinkronizacije…';

  @override
  String storageClearDeleting(String progress) {
    return 'Brisanje… $progress';
  }

  @override
  String get storageClearVerifying => 'Provjera preostalog…';

  @override
  String storageClearDone(String duration) {
    return 'Obrisano $duration';
  }

  @override
  String storageClearPartial(String deleted, String remaining) {
    return 'Obrisano $deleted. Nije bilo moguće obrisati $remaining.';
  }

  @override
  String storageClearOmiUnreachable(String duration) {
    return '$duration se još nalazi na vašem Omi uređaju. Povežite ga i pokušajte ponovno.';
  }

  @override
  String get storageClearFailed => 'Brisanje nije uspjelo. Pokušajte ponovno.';

  @override
  String get syncDetailsBeingChecked => 'Sigurnosne kopije spremljenih razgovora';

  @override
  String get consentPromisesTitle => 'Vaši razgovori ostaju vaši';

  @override
  String get consentPromiseEncrypted => 'Podaci su šifrirani tijekom prijenosa i pohrane.';

  @override
  String get consentPromiseOpenSource => 'Omi je otvorenog koda, pa svatko može provjeriti što radi.';

  @override
  String get consentPromiseDeleteAnytime =>
      'U bilo kojem trenutku možete obrisati bilo koji razgovor ili sve svoje podatke.';

  @override
  String get consentPromiseNoTraining => 'Naši AI partneri ne treniraju svoje modele na vašim razgovorima.';

  @override
  String get permissionPrimingBlocked =>
      'Ovo je isključeno u postavkama. Uključite ga tamo da biste ga upotrebljavali.';

  @override
  String get permissionPrimingNotificationsTitle => 'Primite obavijesti čim vaši podsjetnici budu spremni';

  @override
  String get permissionPrimingNotificationsBody =>
      'Omi šalje sažetke razgovora, podsjetnike za zadatke i odgovore iz vaših aplikacija. To možete promijeniti u bilo kojem trenutku u postavkama.';

  @override
  String get permissionPrimingNotificationsCta => 'Dopusti obavijesti';

  @override
  String get permissionPrimingNotificationsSample => 'Vaš razgovor sa Samom: 3 podsjetnika za slanje';

  @override
  String get permissionPrimingLocationTitle => 'Zapamtite gdje su se stvari dogodile';

  @override
  String get permissionPrimingLocationBody =>
      'Omi koristi tvoju lokaciju da zabilježi gdje su se odvijali razgovori i da daje lokalne odgovore u chatu (npr. vrijeme i obližnja mjesta) pomoću umjetne inteligencije i pretraživanja weba. To možeš promijeniti u svakom trenutku u Postavkama.';

  @override
  String get permissionPrimingLocationCta => 'Dopusti pristup lokaciji';

  @override
  String get permissionPrimingLocationSample => 'Kava sa Samom · Centar';

  @override
  String get permissionPrimingBackgroundTitle => 'Omogućite Omiju rad u pozadini';

  @override
  String get pairingHavingTrouble => 'Imate poteškoća?';

  @override
  String get pairingHoldCloseTitle => 'Držite Omi blizu telefona';

  @override
  String get pairingLookingForOmi => 'Traženje uređaja Omi…';

  @override
  String get pairingConnecting => 'Povezivanje…';

  @override
  String get pairingConnected => 'Povezano';

  @override
  String get pairingClosedCheckLight => 'Nema svjetla? Pritisnite gumb jednom da ga uključite.';

  @override
  String get pairingClosedCheckCharge => 'I dalje nema svjetla? Punite ga nekoliko minuta.';

  @override
  String get pairingClosedCheckNear => 'Približite uređaj telefonu pa pokušajte ponovno.';

  @override
  String get pairingPickerClosed => 'Nije odabran nijedan uređaj.';

  @override
  String get pairingReadyTitle => 'Vaš Omi je spreman';

  @override
  String get firstMemoryListeningDevice => 'Sluša putem uređaja Omi';

  @override
  String get firstMemoryListeningPhone => 'Sluša putem telefona';

  @override
  String get firstMemoryMicrophoneNeeded => 'Omiju je potreban mikrofon da bi vas čuo.';

  @override
  String get firstMemoryAllowMicrophone => 'Dopusti mikrofon';

  @override
  String get firstMemoryCouldNotStart => 'Omi nije mogao početi slušati. Za sada možete preskočiti ovaj korak.';

  @override
  String get firstMemoryFreeTalkTitle => 'Ispričajte Omiju kako vam je prošao tjedan';

  @override
  String get firstMemoryFreeTalkDevice => 'Samo govorite. Vaš Omi već sluša, bez pritiskanja gumba.';

  @override
  String get firstMemoryFreeTalkPhone => 'Samo govorite. Zasad Omi sluša putem telefona.';

  @override
  String get firstMemoryFreeTalkHints =>
      'Na primjer: na čemu radite, što radite u slobodno vrijeme ili koga ćete vidjeti ovaj tjedan.';

  @override
  String get firstMemoryTranscriptPlaceholder => 'Vaše će se riječi prikazivati ovdje dok govorite.';

  @override
  String get pairingAddDevice => 'Dodaj uređaj';

  @override
  String get pairingAddDeviceHint => 'Uključite uređaj i držite ga blizu telefona, a zatim dodirnite Dodaj uređaj.';

  @override
  String get pairingLookingForDevice => 'Traženje uređaja…';

  @override
  String get pairingConnectFailed =>
      'Povezivanje nije uspjelo. Provjeri svijetli li crveno svjetlo i nalazi li se uređaj uz telefon ili odaberi drugi uređaj.';

  @override
  String get pairingPickerUnavailable => 'Nismo mogli započeti povezivanje. Pokušaj ponovno za tren.';

  @override
  String get pairingSetupFailed => 'Postavljanje nije dovršeno. Držite uređaj blizu telefona i pokušajte ponovno.';

  @override
  String get deviceOnboardingSkipStep => 'Preskoči ovaj korak';

  @override
  String get voiceProfileNotesOnTheWay => 'Vaše bilješke stižu na početni zaslon';

  @override
  String get voiceProfileRecordingInProgress =>
      'Omi trenutačno snima razgovor. Otvorite ga na vrhu zaslona Početna i dodirnite „Završi razgovor”, a zatim se vratite i naučite Omi svom glasu.';

  @override
  String playbackSkipBack(String seconds) {
    return 'Natrag $seconds sekundi';
  }

  @override
  String playbackSkipForward(String seconds) {
    return 'Naprijed $seconds sekundi';
  }

  @override
  String speakerTalkTime(String duration) {
    return 'Vrijeme govora $duration';
  }

  @override
  String speakerClipPlay(String time) {
    return 'Reproduciraj isječak na $time';
  }

  @override
  String get speakerClipStop => 'Zaustavi isječak';

  @override
  String playbackSpeedChange(String speed) {
    return 'Promijeni brzinu na $speed';
  }

  @override
  String get deviceCatchUpFromOmi => 's vašeg uređaja Omi';

  @override
  String get deviceNotUploading => 'Ne prenosi se';

  @override
  String get deviceSafeOnPhone => 'sigurno na ovom telefonu';

  @override
  String deviceUploadingQueue(String duration) {
    return '$duration prenosi se';
  }

  @override
  String get onTheWayMovingFromOmi =>
      'Audio se prenosi s vašeg uređaja Omi na ovaj telefon. Razgovori se popunjavaju kako audio stiže.';

  @override
  String get uploadsNotGoingThrough => 'Prijenos ne uspijeva';

  @override
  String uploadsSafeOnPhone(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Snimke su sigurne na ovom telefonu. Broj snimki: $count. Omi će automatski nastaviti pokušavati.',
      one: '1 snimka sigurna je na ovom telefonu. Omi će automatski nastaviti pokušavati.',
    );
    return '$_temp0';
  }

  @override
  String get syncDetailsCouldNotUpload => 'Prijenos nije uspio';

  @override
  String get localAudioKeepRecent => 'Posljednjih 7 dana';

  @override
  String get localAudioKeepAlways => 'Uvijek';

  @override
  String get localAudioKeepRecentSubtitle => 'Nedavni razgovori odmah se reproduciraju. Do 2 GB.';

  @override
  String get localAudioKeepAlwaysSubtitle => 'Sve snimke ostaju na ovom telefonu.';

  @override
  String get syncCardNoNewRecordings => 'Nema novih snimki za sinkronizaciju';

  @override
  String get deviceAlsoCatchingUp => 'prenosi se s vašeg uređaja Omi';

  @override
  String localAudioKeepDays(int days) {
    return '$days dana';
  }

  @override
  String get localAudioKeepUntilDeleted => 'Dok ih ne obrišete';

  @override
  String get localAudioKeepCurrentSubtitle =>
      'Vaša trenutačna postavka. Odaberite jednu od opcija u nastavku da biste je promijenili.';

  @override
  String get localAudioKeepRecentConfirmTitle => 'Zadržati samo posljednjih 7 dana?';

  @override
  String get localAudioKeepRecentConfirmMessage =>
      'Audio stariji od 7 dana bit će uklonjen s ovog telefona. Vaši razgovori ostaju, kao i audio koji Omi čuva u oblaku.';

  @override
  String get localAudioKeepRecentConfirmAction => 'Ukloni stariji audio';

  @override
  String homeLockedTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count snimaka čeka',
      one: '1 snimka čeka',
    );
    return '$_temp0';
  }

  @override
  String get homeLockedSubtitle => 'Sigurno spremljeno · otključaj za čitanje';

  @override
  String get homeLockedSubtitleNoPlans => 'Na sigurnom · obrada pauzirana';

  @override
  String homeOlderNotesTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Starije bilješke: $count',
      one: '1 starija bilješka',
    );
    return '$_temp0';
  }

  @override
  String get homeOlderNotesSubtitle => 'Starije od 30 dana · nije izbrisano';

  @override
  String get olderNotesTitle => 'Starije od 30 dana';

  @override
  String get olderNotesPlan =>
      'Besplatni plan prikazuje bilješke iz posljednjih 30 dana. Pro ponovno prikazuje starije.';

  @override
  String get freeHistoryNoticeTitle => 'Za starije bilješke trebat će Pro';

  @override
  String freeHistoryNoticeBody(String date, int days, String page) {
    return 'Od $date besplatni plan prikazuje bilješke iz posljednjih $days dana. Starije bilješke su skrivene, a ne izbrisane. Pro ih ponovno prikazuje sve. Sve možete izvesti u bilo kojem trenutku u postavkama, u odjeljku „$page”.';
  }

  @override
  String olderNotesSafe(String page) {
    return 'Ništa nije izbrisano. Sve možete izvesti u postavkama, u odjeljku „$page”.';
  }

  @override
  String get homeTakingLonger => 'Traje dulje nego obično';

  @override
  String get homeFinishingOpensWhenReady => 'Otvorit će se čim bude spreman';

  @override
  String get activityOnThisPhone => 'Na ovom telefonu';

  @override
  String activityUnlinkedRecordings(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Nismo uspjeli utvrditi kojim je računom napravljeno $count snimki na ovom telefonu. Ostaju na telefonu.',
      many: 'Nismo uspjeli utvrditi kojim je računom napravljeno $count snimki na ovom telefonu. Ostaju na telefonu.',
      few: 'Nismo uspjeli utvrditi kojim su računom napravljene $count snimke na ovom telefonu. Ostaju na telefonu.',
      one: 'Nismo uspjeli utvrditi kojim je računom napravljena $count snimka na ovom telefonu. Ostaje na telefonu.',
    );
    return '$_temp0';
  }

  @override
  String activityOnThisPhoneSummary(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count snimki, pohranjeno samo na ovom telefonu',
      one: '1 snimka, pohranjena samo na ovom telefonu',
    );
    return '$_temp0';
  }

  @override
  String get activityTranscribeAll => 'Transkribiraj sve';

  @override
  String homeRowCouldNotFinish(String title) {
    return 'Nije moguće završiti „$title“';
  }

  @override
  String get homeRowCouldNotFinishUntitled => 'Nije moguće završiti razgovor';

  @override
  String get homeRecordingCouldNotSend => 'Snimku nije moguće poslati';

  @override
  String get cancelCheckMyOmi => 'Provjeri moj Omi';

  @override
  String get firstMemoryKeepTalking => 'Nastavi govoriti…';

  @override
  String get firstMemoryGotYourVoice => 'Prepoznali smo tvoj glas';

  @override
  String paywallTrialPerMonth(String price) {
    return '$price/mj';
  }

  @override
  String paywallTrialSavePercent(int percent) {
    return 'Uštedite $percent%';
  }

  @override
  String get deviceOnboardingEndConversationSaved => 'Spremljeno. Novi razgovor je započeo.';

  @override
  String get deviceOnboardingDoubleTapMute => 'Isključi / uključi zvuk';

  @override
  String get pairingWakeStepPress => 'Drži gumb dok Omi ne zavibrira.';

  @override
  String get pairingWakeStepLight =>
      'Potraži crveno svjetlo, koje može stalno svijetliti ili treperiti. Crveno znači da je uređaj uključen i spreman za uparivanje. Već svijetli crveno? Spreman si.';

  @override
  String get pairingWakeStepClose => 'Drži ga uz telefon, a zatim dodirni Nastavi.';

  @override
  String get pairingChooseDifferentDevice => 'Odaberi drugi uređaj';

  @override
  String get pairingStillConnecting =>
      'Povezivanje još traje… Provjeri svijetli li crveno svjetlo i nalazi li se uređaj tik uz telefon.';

  @override
  String get pairingSwitchingDevice => 'Prekidam ovu vezu…';

  @override
  String get pairingHelpTitle => 'Pomoć pri uparivanju';

  @override
  String get pairingHelpLightTitle => 'Što znači svjetlo';

  @override
  String get pairingHelpLightRed => 'Crveno: uključeno i spremno za uparivanje';

  @override
  String get pairingHelpLightBlinking => 'Treperavo crveno: uključeno i čeka da telefon postavi sat';

  @override
  String get pairingHelpLightBlue => 'Plavo: povezano s telefonom';

  @override
  String get pairingHelpLightOff =>
      'Nema svjetla: uređaj je isključen ili je baterija prazna. Puni ga nekoliko minuta.';

  @override
  String get pairingHelpPowerTitle => 'Uključivanje i isključivanje';

  @override
  String get pairingHelpTurnOn => 'Uključivanje: drži gumb dok Omi ne zavibrira.';

  @override
  String get pairingHelpTurnOff => 'Isključivanje: drži gumb 3 sekunde.';

  @override
  String get pairingHelpWaitAfterOff =>
      'Upravo si ga isključio? Pričekaj nekoliko sekundi prije nego što ga ponovno uključiš.';

  @override
  String get pairingHelpStillTitle => 'I dalje se ne povezuje?';

  @override
  String get pairingHelpKeepClose => 'Drži Omi tik uz telefon i uključi Bluetooth.';

  @override
  String get pairingHelpRestart => 'Isključi i ponovno uključi Omi, a zatim pokušaj ponovno.';

  @override
  String get pairingHelpOtherDevices => 'Koristiš drugi uređaj? Pogledaj sve podržane uređaje';

  @override
  String get connectClaudeTitle => 'Poveži Claude';

  @override
  String get connectClaudeStepCopy => 'Kopiramo poveznicu Omi poslužitelja';

  @override
  String get connectClaudeStepAdd => 'Zalijepi je u prilagođeni poveznik';

  @override
  String get connectClaudeStepApprove => 'Dodirni „Dodaj“, zatim „Poveži“ i prijavi se u Omi';

  @override
  String get connectClaudeStepRoutine => 'Nazovi ga Omi i zalijepi ono što smo kopirali';

  @override
  String get connectClaudeStepApi => 'Dodirni „API“, zatim „Izradi“';

  @override
  String get connectClaudeStepToken => 'Kopiraj token, vrati se i zalijepi ga';

  @override
  String get connectClaudePasteEmpty => 'Nema ničega za lijepljenje. Prvo to kopiraj u Claudeu.';

  @override
  String get connectClaudeTokenMissing => 'To nije token. Kopiraj ga u Claudeu i zalijepi ovdje.';

  @override
  String get connectClaudeRejected => 'Claude nije prihvatio taj token. Izradi novi u Claudeu i zalijepi ga.';

  @override
  String get connectClaudeStepLink => 'Dodirni „Gotovo“, kopiraj API vezu, vrati se i zalijepi je';

  @override
  String get connectClaudeLinkMissing => 'To nije API veza. Kopiraj je u Claudeu i zalijepi ovdje.';

  @override
  String get connectClaudeOpen => 'Kopiraj poveznicu i otvori Claude';

  @override
  String get disconnectClaude => 'Odspoji Claude';

  @override
  String get disconnectClaudeQuestion => 'Odspojiti Claude?';

  @override
  String get disconnectClaudeMessage => 'Claude više neće moći čitati tvoje Omi uspomene, razgovore ni zadatke.';

  @override
  String connectClaudeClientIdHint(String clientId) {
    return 'Ako Claude zatraži OAuth Client ID, unesi $clientId i ostavi Client Secret praznim.';
  }

  @override
  String get connectAiPromptGearHint => 'Poveži ChatGPT, Claude ili svoje agente bilo kada u Postavkama.';

  @override
  String get recapNotifyTitle => 'Tvoj dnevni pregled je spreman';

  @override
  String get recapNotifyBody =>
      'Omi sažima tvoj dan: najvažnije trenutke, odluke i zadatke. Uključi obavijesti kako bi dobio svaki sažetak čim bude spreman.';

  @override
  String get recapNotifyAllow => 'Uključi obavijesti';

  @override
  String get livePreviewLiveTextReason => 'Gledaj kako se tvoje riječi pojavljuju dok govoriš.';

  @override
  String paywallTrialFirstChargeOn(String date) {
    return 'Ako počnete danas, prva naplata oko $date';
  }

  @override
  String get storageDeleteFromPhone => 'Obriši s ovog telefona';

  @override
  String get storageDeleteFromOmi => 'Obriši s tvog Omi uređaja';

  @override
  String storageDeletePhoneTitle(String duration) {
    return 'Obrisati $duration s ovog telefona?';
  }

  @override
  String storageDeleteOmiTitle(String duration) {
    return 'Obrisati $duration s tvog Omi uređaja?';
  }

  @override
  String get pairingYourDevices => 'Tvoji uređaji';

  @override
  String get pairingYourDevicesHint => 'Dodirni uređaj koji želiš povezati.';

  @override
  String get pairingDeviceNearby => 'U blizini';

  @override
  String get pairingDeviceNotNearby => 'Nije u blizini';

  @override
  String get pairingDeviceChecking => 'Provjera…';

  @override
  String get pairingDeviceCurrent => 'Trenutačni uređaj';

  @override
  String get pairingDeviceCouldNotConnect => 'Povezivanje nije uspjelo';

  @override
  String get pairingDeviceOptions => 'Opcije uređaja';

  @override
  String get pairingRemoveDevice => 'Ukloni iz aplikacije Omi';

  @override
  String get pairingRemoveDeviceFailed =>
      'Uređaj nije moguće ukloniti. Pokušaj ponovno ili ga ukloni u Postavke > Omi > Dodatna oprema.';

  @override
  String get pairingPairNewDevice => 'Upari novi uređaj';

  @override
  String get pairingNewDeviceHint =>
      'Je li uređaj već bio povezan? Odaberi ga gore. Za novi uređaj uključi ga i drži ga blizu telefona.';

  @override
  String get voiceSetupTitle => 'Nauči Omi prepoznavati glasove';

  @override
  String voiceSetupProgress(int done, int total) {
    return '$done/$total dovršeno';
  }

  @override
  String get voiceSetupReadyTitle => 'Prepoznavanje glasa je uključeno';

  @override
  String voiceSetupReadyCount(int count, int total) {
    return 'Glasovi koje Omi prepoznaje: $count/$total';
  }

  @override
  String get voiceSetupOwnVoice => 'Tvoj glas';

  @override
  String get voiceSetupOwnVoiceDone => 'Omi prepoznaje tvoj glas';

  @override
  String get voiceSetupOwnVoiceTodo => 'Kako te Omi ne bi zamijenio s nekim drugim';

  @override
  String get voiceSetupCloudAudio => 'Zvuk u oblaku';

  @override
  String get voiceSetupCloudAudioDone => 'Snimke se spremaju kako bi Omi mogao učiti iz njih';

  @override
  String get voiceSetupCloudAudioTodo => 'Omi uči svaki glas iz spremljenih snimki';

  @override
  String get voiceSetupRemember => 'Pamti glasove osoba koje imenuješ';

  @override
  String get voiceSetupRememberDone => 'Omi čuva kratak uzorak glasa svake osobe koju imenuješ';

  @override
  String get voiceSetupRememberTodo => 'Omi čuva kratak uzorak kad nekoga imenuješ';

  @override
  String get voiceSetupTurnOn => 'Uključi';

  @override
  String get voiceSetupTeach => 'Nauči Omi';

  @override
  String voiceBlockerRememberDetail(String name) {
    return 'Uključi to kako bi Omi sljedeći put prepoznao $name.';
  }

  @override
  String get voiceBlockerCloudTitle => 'Zvuk u oblaku je isključen';

  @override
  String voiceBlockerCloudDetail(String name) {
    return 'Omi uči glasove iz spremljenih snimki. Uključi zvuk u oblaku kako bi Omi prepoznao $name.';
  }

  @override
  String get voiceNotSaved => 'Glas nije spremljen';

  @override
  String get personVoiceSection => 'Glas';

  @override
  String personVoiceRecognized(String name) {
    return 'Omi prepoznaje glas osobe $name';
  }

  @override
  String personVoiceLearning(String name) {
    return 'Omi upravo uči glas osobe $name…';
  }

  @override
  String get personVoiceNoSample => 'Još nema uzorka glasa';

  @override
  String personVoiceNoSampleDetail(String name) {
    return 'Imenuj $name u razgovoru i Omi će sačuvati kratak uzorak glasa.';
  }

  @override
  String personVoiceNeedsSeconds(int seconds, String name) {
    return 'Još oko $seconds s jasnog govora osobe $name bit će dovoljno.';
  }

  @override
  String confidenceNextVoiceSetup(String name) {
    return 'Omi treba i uzorak glasa osobe $name. Najprije dovrši postavljanje glasa u odjeljku Osobe.';
  }

  @override
  String confidenceNextVoiceLabel(String name) {
    return 'Omi treba i uzorak glasa osobe $name. Imenuj je u razgovoru.';
  }

  @override
  String peopleDeletePartial(int deleted, int total) {
    return 'Nije moguće obrisati sve: $deleted/$total obrisano. Pokušajte ponovno za ostale.';
  }

  @override
  String get voiceProfileEndToTeach =>
      'Omi upravo snima razgovor. Završi ga i Omi će ga spremiti kao i obično, a zatim poslušati tvoj glas.';

  @override
  String get voiceProfileEndAndTeach => 'Završi razgovor i poduči Omi';

  @override
  String get voiceProfileOmiPaused => 'Vaš Omi je pauziran. Nastavite snimanje kako biste Omi naučili svoj glas.';

  @override
  String get voiceProfileCouldNotResume => 'Snimanje nije moguće nastaviti. Pokušaj ponovno.';

  @override
  String get voiceProfileCouldNotEnd => 'Razgovor nije moguće završiti. Pokušaj ponovno.';

  @override
  String get voiceSetupReadyEmpty => 'Navedite ime osobe u razgovoru i Omi će naučiti prepoznavati glas';

  @override
  String get storageOnThisPhone => 'Na ovom telefonu';

  @override
  String get storageOnYourOmi => 'Na vašem Omi uređaju';

  @override
  String storageOnPhoneAndOmi(String phone, String device) {
    return 'Na ovom telefonu $phone · Na vašem Omi uređaju $device';
  }

  @override
  String storageDeletePendingTitle(String duration) {
    return 'Obrisati $duration audia?';
  }

  @override
  String phoneKeptAudioTitle(String duration) {
    return '$duration na tvom telefonu';
  }

  @override
  String get phoneKeptAudioSubtitle =>
      'Omi je ovo zadržao na tvom telefonu. Tvoj telefon ga besplatno transkribira dok se puni.';

  @override
  String get phoneKeptAudioTranscribing => 'Transkribiranje na ovom telefonu…';

  @override
  String get phoneKeptAudioSettingUp => 'Priprema transkribiranja na telefonu';

  @override
  String get phoneKeptAudioWaitingForWifi => 'Poveži se na Wi-Fi za postavljanje transkribiranja na telefonu';

  @override
  String get phoneKeptAudioUnsupported =>
      'Ovaj telefon ne može transkribirati na uređaju. Nadogradi na Omi Pro za transkribiranje u oblaku.';

  @override
  String get processOnPhoneNow => 'Transkribiraj na ovom telefonu';

  @override
  String get useThisMonthsMinutes => 'Iskoristi minute ovog mjeseca';

  @override
  String get phoneKeptUploadStarted => 'Prenosi se uz minute ovog mjeseca';

  @override
  String cloudHeldAudioTitle(String duration) {
    return '$duration na čekanju';
  }

  @override
  String get heldAudioWaitingTitle => 'Čeka obradu';

  @override
  String get heldAudioWaitingStatus => 'Čeka obradu';

  @override
  String get heldAudioKeptNotice => 'Spremljeno na tvom telefonu. Na našim serverima se čuva 60 dana.';

  @override
  String get heldAudioUpgradeToProcess => 'Nadogradi za trenutačnu obradu';

  @override
  String get cloudHeldAudioBody => 'Obrada odmah koristi minute ovog mjeseca, prvo najnovije snimke.';

  @override
  String get cloudHeldAudioProcessing => 'Obrada u tijeku';

  @override
  String heldProcessStarted(String duration) {
    return 'Obrađuje se $duration';
  }

  @override
  String heldProcessPartial(String processed, String left) {
    return 'Obrađuje se $processed. $left nije stalo u minute ovog mjeseca.';
  }

  @override
  String get heldProcessNoMinutes => 'Nema više minuta za ovaj mjesec';

  @override
  String get heldProcessNothingWaiting => 'Ništa ne čeka obradu';

  @override
  String get onDeviceChargingOnly => 'Preuzimaj samo tijekom punjenja';

  @override
  String get onDeviceModelChoice => 'Model';

  @override
  String get onDeviceModelChoiceBody => 'Svaki model podržava različite jezike. Preuzima se samo model koji koristiš.';

  @override
  String get onDeviceModelAuto => 'Automatski';

  @override
  String onDeviceModelAutoValue(String model) {
    return 'Automatski ($model)';
  }

  @override
  String onDeviceModelAutoBody(String model) {
    return 'Odabire model prema jeziku transkripcije. Za tebe se koristi $model.';
  }

  @override
  String get onDeviceModelParakeetBody =>
      '25 europskih jezika, uključujući engleski, španjolski, francuski, njemački, talijanski, portugalski, poljski, nizozemski, ruski i ukrajinski.';

  @override
  String get onDeviceModelSenseVoiceBody => 'Kineski, kantonski, japanski, korejski i engleski.';

  @override
  String get onDeviceModelWhisperSmallBody =>
      'Gotovo 100 jezika. Koristi ga ako ostali modeli ne podržavaju tvoj jezik.';

  @override
  String get onDeviceModelWhisperBaseBody => 'Gotovo 100 jezika. Manji je i brži, ali manje precizan.';

  @override
  String get onDeviceModelLowMemory =>
      'Ovaj telefon ima manje od 6 GB memorije pa koristi Whisper base umjesto većih modela.';

  @override
  String get onDeviceModelSwitchTitle => 'Promijeniti govorni model?';

  @override
  String onDeviceModelSwitchMessage(String model, String size) {
    return 'Trenutačni model izbrisat će se s ovog telefona, a preuzet će se $model ($size).';
  }

  @override
  String get onDeviceModelSwitch => 'Promijeni';

  @override
  String get firmwareBatteryNeedsCharger =>
      'Za ažuriranje postavite Omi na punjač. Očitanje baterije može biti zastarjelo.';

  @override
  String get pairingDeviceStillConnecting => 'Još se spaja · drži ga uz telefon';

  @override
  String get pairingDeviceTapToRetry => 'Dodirni za ponovni pokušaj';

  @override
  String get pairingStopConnecting => 'Zaustavi spajanje';

  @override
  String pairingNotNearbyCount(int count) {
    return 'Nisu u blizini ($count)';
  }

  @override
  String get recapRecordedTitle => 'Snimljeno';

  @override
  String get recapRecordedExplainer => 'Govor snimljen u razgovorima ovog sažetka.';

  @override
  String get recapScreenTimeTitle => 'Vrijeme ekrana';

  @override
  String get recapScreenTimeExplainer => 'Iz aplikacije Omi za Mac. Pauze dulje od 5 minuta ne računaju se.';

  @override
  String get recapNoMemories => 'Nema novih uspomena u ovom sažetku.';

  @override
  String get recapNoTasks => 'Nema novih zadataka u ovom sažetku.';

  @override
  String get newOwnerOfferTitle => 'Prije nego što odete';

  @override
  String get newOwnerOfferSubtitle => 'Uzmite prvu godinu Omi Pro po jednokratnoj cijeni za nove vlasnike.';

  @override
  String get newOwnerOfferPeriod => 'za prvu godinu';

  @override
  String newOwnerOfferThen(String regular) {
    return 'Zatim $regular/godina. Otkažite bilo kada.';
  }

  @override
  String newOwnerOfferEnds(String date) {
    return 'Ponuda istječe $date';
  }

  @override
  String get newOwnerOfferCta => 'Iskoristite ponudu';

  @override
  String newOwnerOfferFinePrint(String price, String regular) {
    return 'Danas se naplaćuje $price. Obnavlja se po cijeni od $regular/godina, osim ako ne otkažete u „Postavke > Plan i korištenje”.';
  }

  @override
  String newOwnerOfferRowMinutesMeta(String price, String date) {
    return 'Prva godina Pro za $price do $date';
  }

  @override
  String get newOwnerOfferLastDayTitle => 'Posljednji dan cijene za nove vlasnike';

  @override
  String newOwnerOfferLastDayMeta(String price, String date) {
    return 'Cijena od $price za prvu godinu Pro istječe $date';
  }

  @override
  String get connectAgentAdd => 'Dodaj agenta';

  @override
  String get connectAgentAddTitle => 'Dodaj agenta';

  @override
  String get connectAgentAddHint => 'Claude Code, Codex, moj asistent…';

  @override
  String get connectAgentAddNameEmpty => 'Unesite ime za agenta.';

  @override
  String connectAgentAddNameTooLong(int max) {
    return 'Koristite najviše $max znakova.';
  }

  @override
  String get connectAgentAddNameReserved => 'Koristite ime bez „(Omi app)“.';

  @override
  String connectAgentAddNameTaken(String name) {
    return 'Već ste povezali agenta pod nazivom $name. Umjesto toga otvorite ga s popisa.';
  }

  @override
  String get connectAgentKeyCopiedNote =>
      'Ključ je kopiran. Zalijepite ga samo u trezor tajni svog agenta, a zatim očistite međuspremnik.';

  @override
  String get connectAgentCopyKeyQuestion => 'Kopirati sam ključ?';

  @override
  String connectAgentCopyKeyMessage(String name) {
    return 'Svatko tko ima ovaj ključ može čitati vaše Omi uspomene i razgovore dok ga ne opozovete. Zalijepite ga samo u trezor tajni agenta $name, nikada u razgovor.';
  }

  @override
  String get connectAgentCopyKey => 'Kopiraj ključ';

  @override
  String get connectAgentKeyWhat => 'Ključ';

  @override
  String disconnectAgentQuestion(String name) {
    return 'Odspojiti $name?';
  }

  @override
  String get connectMuseStepPrompt => 'Zalijepite upit u Muse';

  @override
  String get connectMuseStepClientId => 'Unesite ID klijenta za Omi';

  @override
  String get connectMuseStepApprove => 'Otvorite link i prijavite se u Omi';

  @override
  String get connectMuseCopyClientId => 'Kopiraj ID klijenta';

  @override
  String get connectMuseClientIdWhat => 'ID klijenta';

  @override
  String get homeAgentCardTitle => 'Poveži Omi s AI alatima koje već koristiš';

  @override
  String get onboardingAiToolsTitle => 'Koji AI koristite?';

  @override
  String get onboardingAiToolsOther => 'Ostalo';

  @override
  String get moreAgents => 'Više agenata';

  @override
  String get moreApps => 'Više aplikacija';

  @override
  String get connectAgentAgents => 'Agenti';

  @override
  String get connectAgentWaitingToConnect => 'Čeka povezivanje';

  @override
  String get connectAgentLinkOnce => 'Link radi samo jednom i istječe za 1 sat.';

  @override
  String get connectAgentNewLinkShort => 'Novi link';

  @override
  String get onboardingAiToolsNone => 'Ne koristim AI alate';

  @override
  String get onboardingAiToolsPick => 'Odaberi jedan za povezivanje s Omi.';

  @override
  String get deviceLinkNotConnected => 'Nije spojeno';

  @override
  String deviceLinkNotConnectedSince(String time) {
    return 'Nije spojeno od $time';
  }

  @override
  String deviceLinkNotNearby(String device) {
    return '$device nije u blizini';
  }

  @override
  String get deviceLinkNotNearbyHint => 'Približi ga ili provjeri je li napunjen';

  @override
  String get yourDaysTitle => 'Tvoji dani';

  @override
  String get yourDaysPreviousWeek => 'Prethodni tjedan';

  @override
  String get yourDaysNextWeek => 'Sljedeći tjedan';

  @override
  String get yourDaysPreviousMonth => 'Prethodni mjesec';

  @override
  String get yourDaysNextMonth => 'Sljedeći mjesec';

  @override
  String get yourDaysLoadFailed => 'Nije moguće učitati tvoje dane';

  @override
  String get yourDaysCountsPartial => 'Neki razgovori možda nedostaju u ovim brojevima';

  @override
  String get yourDaysAskAboutWeek => 'Pitaj o ovom tjednu';

  @override
  String get yourDaysTodaySoFar => 'Danas do sada';

  @override
  String yourDaysRecapTonight(String time) {
    return 'sažetak večeras u $time';
  }

  @override
  String get yourDaysNoRecapYet => 'Još nema sažetka';

  @override
  String get yourDaysWriteRecap => 'Napiši sažetak';

  @override
  String get yourDaysWriting => 'Pisanje…';

  @override
  String get yourDaysNothingRecorded => 'Ništa nije snimljeno';

  @override
  String get yourDaysLight => 'Malo';

  @override
  String get yourDaysBusy => 'Puno';

  @override
  String yourDaysDayCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count dana',
      one: '1 dan',
    );
    return '$_temp0';
  }

  @override
  String get yourDaysSummarize => 'Sažmi ove dane';

  @override
  String get yourDaysAsk => 'Pitaj o njima';

  @override
  String get yourDaysSeeConversations => 'Prikaži razgovore';

  @override
  String yourDaysSummarizePrompt(String range) {
    return 'Sažmi moje dane ($range): što se dogodilo, što sam odlučio i što je još otvoreno.';
  }

  @override
  String get activityLogTitle => 'Dnevnik aktivnosti';

  @override
  String get activityLogChangesTitle => 'Promjene koje je Omi napravio';

  @override
  String get activityLogHistoryTitle => 'Povijest obrade';

  @override
  String get activityLogHistoryEmpty => 'Nema ništa za prikazati';

  @override
  String get activityLogAllChanges => 'Sve promjene';

  @override
  String activityLogTidiedPeople(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Pospremio $count osoba',
      one: 'Pospremio 1 osobu',
    );
    return '$_temp0';
  }

  @override
  String activityLogChangedMemories(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Ažurirao $count uspomena',
      one: 'Ažurirao 1 uspomenu',
    );
    return '$_temp0';
  }

  @override
  String activityLogChangedTasks(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Ažurirao $count zadataka',
      one: 'Ažurirao 1 zadatak',
    );
    return '$_temp0';
  }

  @override
  String activityLogFixedTerms(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Ispravio $count pravopisnih pogrešaka',
      one: 'Ispravio 1 pravopisnu pogrešku',
    );
    return '$_temp0';
  }

  @override
  String activityLogChangedConversations(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Ažurirao $count razgovora',
      one: 'Ažurirao 1 razgovor',
    );
    return '$_temp0';
  }

  @override
  String activityLogMadeChanges(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Napravio $count promjena',
      one: 'Napravio 1 promjenu',
    );
    return '$_temp0';
  }

  @override
  String dayPageRecordingAt(String time) {
    return 'Snimka · $time';
  }

  @override
  String dayPageDreamPeople(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Dream je pospremio $count osoba',
      one: 'Dream je pospremio 1 osobu',
    );
    return '$_temp0';
  }

  @override
  String dayPageDreamChanges(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Dream je napravio $count promjena',
      one: 'Dream je napravio 1 promjenu',
    );
    return '$_temp0';
  }

  @override
  String phoneOnlyCardTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count snimki samo na ovom telefonu',
      one: '1 snimka samo na ovom telefonu',
    );
    return '$_temp0';
  }

  @override
  String phoneOnlySendBefore(String date) {
    return 'Pošalji prije $date';
  }

  @override
  String get phoneOnlyTapToTryAgain => 'Dodirni za ponovni pokušaj';

  @override
  String get phoneOnlyRecordingPaused => 'Snimanje pauzirano';

  @override
  String get phoneOnlySheetTitle => 'Samo na ovom telefonu';

  @override
  String get phoneOnlySheetBody => 'Omi može transkribirati zvuk star do 60 dana.';

  @override
  String phoneOnlyDaysLeft(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Još $count dana',
      one: 'Još 1 dan',
      zero: 'Posljednji dan',
    );
    return '$_temp0';
  }

  @override
  String get phoneOnlyTranscribeAll => 'Transkribiraj sve';

  @override
  String get phoneOnlyTranscribeBoth => 'Transkribiraj obje';

  @override
  String get phoneOnlyRemindLater => 'Podsjeti me za 3 dana';

  @override
  String get phoneOnlySaveAudio => 'Spremi audio';

  @override
  String get phoneOnlySaveAll => 'Spremi sve';

  @override
  String get phoneOnlySaveFailed => 'Spremanje audija nije uspjelo.';

  @override
  String get phoneOnlyTooOld => 'Prestaro za transkribiranje';

  @override
  String get yourDaysAskWeekDraft => 'Sažmi ovaj tjedan';

  @override
  String get yourDaysAskDaysDraft => 'Sažmi ove dane';

  @override
  String activityLogMoreChanges(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '+$count više',
      one: '+1 više',
    );
    return '$_temp0';
  }

  @override
  String get connectAgentIntroTitle => 'Povežite Omi sa svojim AI agentima';

  @override
  String get onboardingAiToolsMemoryTitle => 'Daj svom AI asistentu pamćenje';

  @override
  String get onboardingAgentExample1 => 'Priya traži račun za Halvorsen do četvrtka. Da ga pripremim?';

  @override
  String get onboardingAgentExample2 => 'Markus želi razgovor o cijenama u utorak u 10. Da pošaljem pozivnicu?';

  @override
  String get onboardingAgentExample3 => 'Dana kaže da obnova ovisi o popravku uvođenja korisnika. Da sastavim odgovor?';

  @override
  String get onboardingAgentExample4 =>
      'Lena kaže da je timski susret premješten u Asheville. Da promijenim rezervaciju hotela?';

  @override
  String get onboardingAgentExample5 =>
      'Joonu treba sigurnosni upitnik prije poziva s Acmeom. Da ga počnem ispunjavati?';

  @override
  String get onboardingAgentExample6 =>
      'Ines kaže da uprava traži brojke o odlasku klijenata, a ne prihode. Da preradim izvještaj?';

  @override
  String get onboardingAgentExample7 =>
      'Tom je pomaknuo vaš sastanak nasamo na srijedu i prvo traži nacrt plana razvoja.';

  @override
  String get onboardingAgentExample8 => 'Kenji želi pet kandidata za razgovor do 14. Da suzim popis?';

  @override
  String get onboardingAgentExample9 => 'Benu nakon poziva duguješ odgovor o cijeni pilot-projekta. Da ga sastavim?';

  @override
  String get onboardingAgentExample10 => 'Rosin tim treba pisani plan migracije prije pregleda u ponedjeljak.';

  @override
  String get onboardingAgentExample11 => 'Miji je rođendan u subotu. Spomenula je plavu jaknu. Da je potražim?';

  @override
  String get onboardingAgentExample12 => 'Baka u lipnju puni 90. Da te podsjetim da je nazoveš taj tjedan?';

  @override
  String get onboardingAgentExample13 => 'Jonah za rođendan želi set za slaganje crvenog robota. Da ga potražim?';

  @override
  String get onboardingAgentExample14 => 'Keiko nastupa u četvrtak u 18 h. Da pomaknem tvoj poziv u isto vrijeme?';

  @override
  String get onboardingAgentExample15 => 'Ravijeva sestra stiže u petak. Želiš ideje za večeru za četvero?';

  @override
  String get onboardingAgentExample16 => 'Godišnjica vam je 14., a rekli ste da Maren želi gramofon.';

  @override
  String get onboardingAgentExample17 =>
      'Hana je tražila tvoj recept za starter za kiselo tijesto. Da joj ga pošaljem?';

  @override
  String get onboardingAgentExample18 => 'Mama ti u travnju puni 60. Da počnem planirati put u Kyoto?';

  @override
  String get onboardingAgentExample19 => 'Noor čeka slike s Bajrama koje si obećao poslati. Da ih pošaljem sad?';

  @override
  String get onboardingAgentExample20 => 'Dev slijeće u petak u 9:40. Dogovor je da ga pokupiš. Da dodam u kalendar?';

  @override
  String get onboardingAgentExample21 => 'Vodoinstalater dolazi u utorak od 8 do 12. Da ti rezerviram prijepodne?';

  @override
  String get onboardingAgentExample22 =>
      'Mehaničar kaže da kočnice treba srediti do ožujka za 640 \$. Da te podsjetim?';

  @override
  String get onboardingAgentExample23 =>
      'Gđa Okafor kaže da je rok za obrazac za izlet u ponedjeljak. Da te podsjetim?';

  @override
  String get onboardingAgentExample24 =>
      'Najmodavac kaže da najamnina raste na 1.850 \$ od 1. 2. Da provjerim datum obavijesti?';

  @override
  String get onboardingAgentExample25 => 'Kažeš da nema više jaja ni zobenog mlijeka. Da oboje dodam na popis?';

  @override
  String get onboardingAgentExample26 => 'Službenik kaže da ti putovnica istječe u svibnju. Da pokrenem obnovu?';

  @override
  String get onboardingAgentExample27 =>
      'Klavir se prebacuje na četvrtak u 16:15. Da pomaknem vrijeme kad ideš po Mayu?';

  @override
  String get onboardingAgentExample28 => 'Veterinar kaže da Biscuit treba cjepivo 3. ožujka. Da rezerviram termin?';

  @override
  String get onboardingAgentExample29 => 'Ured za dozvole petkom se zatvara u 16 h. Da odeš u četvrtak?';

  @override
  String get onboardingAgentExample30 => 'Računovođa traži račune do 31. siječnja. Da napravim mapu?';

  @override
  String get onboardingAgentExample31 => 'Želiš učiti portugalski. Da ti odvojim 10 minuta dnevno?';

  @override
  String get onboardingAgentExample32 =>
      'Spremio sam ramen restoran na Petoj aveniji koji hvališ kao najbolji u gradu.';

  @override
  String get onboardingAgentExample33 => 'Maraton se ovaj tjedan spomenuo već tri puta. Želiš plan treninga?';

  @override
  String get onboardingAgentExample34 =>
      'Troje ljudi preporučilo je istu knjigu o Kyotu. Na tvom je popisu za čitanje.';

  @override
  String get onboardingAgentExample35 => 'Trebaš uzvratiti poziv tati. Da ti odvojim 20 minuta u nedjelju?';

  @override
  String get onboardingAgentExample36 => 'Spremio sam tvoju ideju s puta kući: mala knjižnica u predvorju.';

  @override
  String get onboardingAgentExample37 => 'U četvrtak želiš pitati Mayu za posao. Da pripremim bilješke?';

  @override
  String get onboardingAgentExample38 => 'Sažetak predavanja sadrži tri glavne ideje i tvoje pitanje. Želiš ga?';

  @override
  String get onboardingAgentExample39 => 'Za večerom kažeš da je Lisabon bio 2019., a ne 2018. Da provjerim?';

  @override
  String get onboardingAgentExample40 => 'Jen u šetnji obećavaš recept. Da joj ga odmah pošaljem?';

  @override
  String get onboardingAgentExample41 => 'Kći te triput pitala za Mjesec. Da joj pripremim jednostavan odgovor?';

  @override
  String get onboardingAgentExample42 => 'Majstora zoveš „onaj s kombijem”. Želiš njegov broj?';

  @override
  String get onboardingAgentExample43 =>
      'U hodniku je palo „pogledajmo opet proračun u četvrtak”. Da upišem u kalendar?';

  @override
  String get onboardingAgentExample44 => 'Trčiš li još onih 5 km u subotu? Da te podsjetim u 6:30?';

  @override
  String get onboardingAgentExample45 =>
      'Rekli ste Ani da je put u Berlin otkazan. Da otkažem privremenu rezervaciju hotela?';

  @override
  String get onboardingAgentExample46 => 'Tajlandski restoran zatvara u 22 h, kažeš. Sad je 21:40. Da ih nazovem?';

  @override
  String get onboardingAgentExample47 => 'Kažeš da bosiljak vene. Da te podsjetim da ga zaliješ?';

  @override
  String get homeListeningHintMessage =>
      'Razgovarajte kao i obično. Sažetak se pojavi nekoliko minuta nakon što završite.';

  @override
  String get homeSampleConversationTitle => 'Vaš prvi dan s Omijem';

  @override
  String get homeSampleConversationLabel => 'Primjer';

  @override
  String get homeSampleConversationSummary =>
      'Stomatološka ordinacija mora pomaknuti vaše čišćenje zubi s četvrtka. Ponudili su petak u 10 i zadržat će termin ako ih nazovete do srijede.';

  @override
  String get homeSampleConversationTask => 'Nazvati stomatološku ordinaciju do srijede i potvrditi petak u 10';

  @override
  String get homeSampleConversationLine1 =>
      'Dobar dan, ovdje stomatološka ordinacija. Moramo pomaknuti vaše čišćenje u četvrtak.';

  @override
  String get homeSampleConversationLine2 => 'Petak bi mogao odgovarati. Provjerit ću i nazvati vas.';

  @override
  String get homeSampleConversationLine3 => 'Može. Petak u 10 je slobodan. Nazovite do srijede i zadržat ćemo ga.';

  @override
  String phoneOnlySavePreparing(int done, int total) {
    final intl.NumberFormat doneNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String doneString = doneNumberFormat.format(done);
    final intl.NumberFormat totalNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String totalString = totalNumberFormat.format(total);

    return 'Priprema $doneString od $totalString';
  }

  @override
  String phoneOnlySavePartial(int saved, int total, int failed) {
    final intl.NumberFormat savedNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String savedString = savedNumberFormat.format(saved);
    final intl.NumberFormat totalNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String totalString = totalNumberFormat.format(total);
    final intl.NumberFormat failedNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String failedString = failedNumberFormat.format(failed);

    return 'Spremljeno: $savedString od $totalString datoteka. Nije moguće pročitati: $failedString.';
  }

  @override
  String phoneOnlySaveNoSpace(int gigabytes) {
    final intl.NumberFormat gigabytesNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String gigabytesString = gigabytesNumberFormat.format(gigabytes);

    return 'Nema dovoljno slobodnog prostora. Za spremanje ovog zvuka potrebno je oko $gigabytesString GB.';
  }

  @override
  String phoneOnlySaveUnmatchedTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Snimke koje nije moguće povezati s vašim računom: $count',
      one: '1 snimku nije moguće povezati s vašim računom',
    );
    return '$_temp0';
  }

  @override
  String phoneOnlySaveUnmatchedMessage(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Možda potječu s drugog računa koji se koristio na ovom telefonu.',
      one: 'Možda potječe s drugog računa koji se koristio na ovom telefonu.',
    );
    return '$_temp0';
  }

  @override
  String get phoneOnlyDownloadAll => 'Preuzmi sve';

  @override
  String get captureCheckSttKey => 'Provjeri API ključ';

  @override
  String get captureSttAudioRefused => 'Dio audia nije transkribiran';

  @override
  String get capturePhoneWarm => 'Telefon topao, pauza';

  @override
  String cancelOfferMoreDaysBody(int days, String date) {
    return 'Uzmite još $days dana besplatno. Vaše probno razdoblje sada traje do $date.';
  }

  @override
  String cancelOfferMoreDaysAccept(int days) {
    return 'Uzmite još $days dana besplatno';
  }

  @override
  String cancelOfferMoreDaysApplied(String date) {
    return 'Gotovo. Vaše besplatno probno razdoblje sada traje do $date.';
  }

  @override
  String cancelOfferPerMonthFirstYear(String price) {
    return '$price/mj. prve godine';
  }

  @override
  String cancelOfferPerMonthNextYear(String price) {
    return '$price/mj. sljedeće godine';
  }

  @override
  String cancelOfferBilledYearly(String amount, String date, String renewal) {
    return 'Godišnja naplata: $amount dana $date, zatim $renewal godišnje. Danas se ništa ne naplaćuje.';
  }

  @override
  String cancelOfferSwitchToYearly(String amount, String date, String renewal) {
    return 'Vaš plan prelazi na godišnji. Godišnja naplata: $amount dana $date, zatim $renewal godišnje. Danas se ništa ne naplaćuje.';
  }

  @override
  String cancelOfferStayPerMonth(String price) {
    return 'Ostanite za $price/mj.';
  }

  @override
  String cancelOfferBilledApplied(String amount, String date) {
    return 'Gotovo. Naplatit ćemo vam $amount dana $date.';
  }

  @override
  String cancelOfferConfirmTitle(String amount, String date) {
    return '$amount bit će naplaćeno $date';
  }

  @override
  String cancelOfferConfirmBody(String price, String renewal) {
    return 'To je $price/mj. tijekom godine, zatim $renewal godišnje. Danas se ništa ne naplaćuje.';
  }

  @override
  String cancelOfferConfirmSwitchBody(String price, String renewal) {
    return 'Vaš plan prelazi na godišnji. To je $price/mj. tijekom godine, zatim $renewal godišnje. Danas se ništa ne naplaćuje.';
  }

  @override
  String get cancelOfferConfirmKeep => 'Zadrži moj plan';

  @override
  String get cancelTrialTitle30 => 'Uzmite 30 dana besplatno';

  @override
  String get cancelTrialTitle45 => 'Uzmite još 15 dana besplatno';

  @override
  String get cancelTrialSub30 => 'Tjedan brzo prođe. Cijeli mjesec je na nas.';

  @override
  String get cancelTrialSub45 => 'Još niste sigurni? Ne žurite, mi častimo.';

  @override
  String get cancelTrialBadge => 'Jednokratna ponuda';

  @override
  String get cancelTrialWas7 => '7 dana';

  @override
  String get cancelTrialWas30 => '30 dana';

  @override
  String get cancelTrialFree30 => '30 dana\nbesplatno';

  @override
  String get cancelTrialFree45 => '45 dana\nbesplatno';

  @override
  String get cancelTrialUnit => 'Omi Pro';

  @override
  String get cancelTrialToday => '\$0 danas';

  @override
  String get cancelTrialTodayBody => 'Sve u Pro ostaje otključano.';

  @override
  String get cancelTrialReminder => 'Bez iznenađenja';

  @override
  String get cancelTrialReminderBody => 'Podsjetit ćemo vas 3 dana prije isteka.';

  @override
  String cancelTrialTermsYear(String date, String price) {
    return 'Besplatno do $date, zatim $price godišnje. Otkažite bilo kada prije toga.';
  }

  @override
  String cancelTrialTermsMonth(String date, String price) {
    return 'Besplatno do $date, zatim $price mjesečno. Otkažite bilo kada prije toga.';
  }

  @override
  String get cancelTrialAccept30 => 'Uzmi 30 besplatnih dana';

  @override
  String get cancelTrialAccept45 => 'Uzmi još 15 besplatnih dana';

  @override
  String cancelPaidTitleMonth(String price) {
    return 'Sljedeći mjesec za $price';
  }

  @override
  String get cancelPaidTitleYear => 'Plaćamo pola sljedeće godine';

  @override
  String get cancelPaidSubtitle => 'Ostanite uz Omi Pro i zadržite sve što imate.';

  @override
  String cancelPaidAcceptMonth(String price) {
    return 'Uzmite mjesec za $price';
  }

  @override
  String get cancelPaidAcceptYear => 'Iskoristite 6 besplatnih mjeseci';

  @override
  String get cancelPaidFreeYear => '6 mjeseci\nbesplatno';

  @override
  String get cancelPaidUnitYear => 'u sljedećoj godini pretplate';

  @override
  String get cancelPaidUnitMonth => 'za cijeli mjesec uz Omi Pro';

  @override
  String cancelPaidTodayYear(String date) {
    return 'Pretplata vam vrijedi do $date.';
  }

  @override
  String cancelPaidTodayMonth(String price, String date) {
    return 'Vaš mjesec za $price počinje $date.';
  }

  @override
  String get cancelPaidFact => 'Sve ostaje dostupno';

  @override
  String get cancelPaidFactBody => 'Zadržite sve značajke aplikacije Omi Pro.';

  @override
  String cancelPaidTermsMonth(String price, String date, String renewal, String renewalDate) {
    return '$price na dan $date, zatim $renewal mjesečno od $renewalDate. Otkažite u bilo kojem trenutku.';
  }

  @override
  String cancelPaidTermsYear(String price, String date, String renewal, String renewalDate) {
    return '$price za godinu na dan $date, zatim $renewal godišnje od $renewalDate. Otkažite u bilo kojem trenutku.';
  }

  @override
  String get deviceCalendarTitle => 'Kalendar uređaja';

  @override
  String get deviceCalendarConnectBody => 'Sinkronizirajte kalendare s ovog uređaja za bilješke sa sastanaka i chat.';

  @override
  String get deviceCalendarAccessOff => 'Pristup kalendaru je isključen. Uključite ga u Postavkama.';

  @override
  String get deviceCalendarNoCalendars => 'Nema kalendara na ovom uređaju.';

  @override
  String get deviceCalendarOnThisDevice => 'Na ovom uređaju';

  @override
  String get deviceCalendarSynced => 'Kalendar je sinkroniziran';

  @override
  String get paywallTrialMonthlyNoTrial => 'Bez besplatnog probnog razdoblja';

  @override
  String paywallTrialChargedToday(String price) {
    return '$price, naplaćuje se danas';
  }

  @override
  String get paywallPlanHeadline => 'Evo što dobivate uz Omi Pro.';

  @override
  String get syncWaitingAutoRetry =>
      'Tvoj audio spremljen je na ovom telefonu. Omi će ga i dalje pokušavati automatski učitati.';

  @override
  String get syncBackupChecking => 'Omi provjerava je li poslužitelj primio sav audio snimljen uživo.';

  @override
  String syncDeleteWholeRecording(int count) {
    return 'Ovo će obrisati sve audio datoteke u ovoj snimci ($count).';
  }

  @override
  String syncPhonePending(String duration) {
    return '$duration na ovom telefonu bez potvrđene transkripcije';
  }

  @override
  String get syncReviewRecordings => 'Pregledaj snimke';

  @override
  String syncPhoneReviewBody(String duration) {
    return 'Poslati $duration snimaka s ovog telefona u Omi za transkripciju? Ovo troši minute u oblaku.';
  }

  @override
  String get syncSendToCloud => 'Pošalji u oblak';

  @override
  String get syncKeepOnPhone => 'Zadrži na telefonu';

  @override
  String get syncPhoneReviewFailed => 'Ovi snimci trenutačno nisu dostupni za transkripciju u oblaku. Pokušaj kasnije.';

  @override
  String get checkingRecording => 'Provjera snimanja…';

  @override
  String get noFailedRecordings => 'Nema neuspješnih snimanja';

  @override
  String get reprocessShort => 'Ponovno obradi';

  @override
  String chatSourcesCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count izvora',
      one: '1 izvor',
    );
    return '$_temp0';
  }

  @override
  String get taskProjects => 'Projekti';

  @override
  String get taskProjectUnknown => 'Projekt nije dostupan';

  @override
  String get taskProjectNew => 'Novi projekt';

  @override
  String get taskProjectRename => 'Preimenuj projekt';

  @override
  String get taskProjectArchive => 'Arhiviraj projekt';

  @override
  String get taskProjectRestore => 'Vrati projekt';

  @override
  String get taskProjectAnchor => 'Odaberi nedodijeljeni zadatak za početak ovog projekta.';

  @override
  String get taskProjectName => 'Naziv projekta';

  @override
  String get taskProjectMove => 'Premjesti u projekt';

  @override
  String get taskProjectError => 'Nije moguće ažurirati projekt. Pokušaj ponovno.';

  @override
  String get taskProjectLoadError => 'Nije moguće učitati projekte.';

  @override
  String get taskProjectPartial =>
      'Neke zadatke nije bilo moguće premjestiti. Provjeri da projekt i zadaci imaju isti cilj.';

  @override
  String get taskProjectArchived => 'Arhivirano';

  @override
  String get taskProjectMismatch => 'Odaberi otvoreni projekt s istim ciljem.';

  @override
  String taskProjectAuto(String name) {
    return 'Dodano u $name';
  }

  @override
  String get taskProjectCreateFailed => 'Nije moguće stvoriti novi projekt. Moguće je da ovaj zadatak već ima projekt.';

  @override
  String get projectCreateAction => 'Kreiraj projekt';

  @override
  String get projectFirstTask => 'Prvi zadatak';

  @override
  String get projectChooseTask => 'Odaberi postojeći zadatak';

  @override
  String get projectNoProjects => 'Još nema projekata';

  @override
  String get projectEmptyHint => 'Grupiraj povezane zadatke u projekt kako bi ostali zajedno.';

  @override
  String get projectAlreadyExists => 'Projekt s ovim nazivom već postoji.';

  @override
  String get projectArchivedHint => 'Obnovi ovaj projekt prije dodavanja zadataka.';

  @override
  String get projectSavedTaskRetry => 'Zadatak je spremljen. Pokušaj ponovno da dovršiš stvaranje projekta.';

  @override
  String get projectUseTask => 'Koristi ovaj zadatak';

  @override
  String get projectChooseTitle => 'Odaberi zadatak';

  @override
  String get projectCreatedFeedback => 'Projekt je kreiran';

  @override
  String get taskProjectPickerTitle => 'Projekt';

  @override
  String get syncDetailsWaitingToUpload => 'Čeka prijenos';

  @override
  String get syncDetailsOnDeviceOnly => 'Samo na uređaju';

  @override
  String get dreamReportExplainer =>
      'Dream sređuje tvoj račun u pozadini. Ispravlja pogreške u kucanju i pogrešno prepoznata imena u tvojim razgovorima, spaja duplikate i pretvara ono o čemu razgovaraš u uspomene i predložene zadatke.';

  @override
  String get dreamReportPassExplainer =>
      'Svako pokretanje je jedan prolaz: jedna provjera onoga što se u tvom računu promijenilo od prošloga. Svaku promjenu koju napravi Dream možeš poništiti u Nedavnim promjenama.';

  @override
  String get googleTasksDueDateOnly =>
      'Tvoji zadaci sinkroniziraju se s tvojim Google Tasks računom. Google Tasks zadržava datum dospijeća, ali ne i vrijeme, pa te vlastiti podsjetnici u Omi-ju i dalje upozoravaju u vrijeme koje postaviš.';

  @override
  String get phoneRecordingsPickerTitle => 'Snimke na uređaju';

  @override
  String get phoneRecordingsPickerHint =>
      'Odaberite snimke za transkribiranje u oblaku. Ništa se ne šalje dok ne potvrdite.';

  @override
  String get phoneRecordingsSearch => 'Pretraži po danu ili vremenu';

  @override
  String get phoneRecordingFromOmi => 'S Omi uređaja';

  @override
  String phoneRecordingsSelected(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Odabrano je $count snimaka',
      one: 'Odabrana je 1 snimka',
    );
    return '$_temp0';
  }

  @override
  String phoneRecordingsSendDuration(String duration) {
    return 'Pošalji $duration u oblak';
  }

  @override
  String phoneRecordingsSendTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Poslati $count snimaka u oblak?',
      one: 'Poslati 1 snimku u oblak?',
    );
    return '$_temp0';
  }

  @override
  String get storageSavedBackupsTitle => 'Sigurnosne kopije spremljenih razgovora';

  @override
  String get storageSavedBackupsSubtitle =>
      'Vaši su razgovori već spremljeni. Brisanje tih kopija s telefona oslobađa prostor, ali kratkih praznina koje je transkripcija na uređaju propustila neće biti moguće vratiti.';

  @override
  String get storageDeleteBackups => 'Obriši sigurnosne kopije s ovog telefona';

  @override
  String storageDeleteBackupsTitle(String duration) {
    return 'Obrisati $duration sigurnosnih kopija razgovora?';
  }

  @override
  String get storageDeleteBackupsMessage =>
      'Spremljeni razgovori ostaju. Kratke praznine koje je transkripcija na uređaju propustila kasnije se neće moći vratiti iz tih kopija. Sinkronizacija se pauzira dok se one brišu.';

  @override
  String storageDeleteAllBackupsNote(String duration) {
    return 'Ovo također briše $duration sigurnosnih kopija spremljenih razgovora. Kratke praznine koje je transkripcija na uređaju propustila kasnije se neće moći vratiti.';
  }

  @override
  String get diagnosticsHistoryUnavailable => 'Povijest veze nije dostupna';

  @override
  String get beeAudioKeyTitle => 'Bee audio ključ';

  @override
  String get beeAudioKeyIntro =>
      'Bee firmware 0.6.1 i noviji šifrira zvuk. Omi ga dešifrira na ovom telefonu ključem tvoje narukvice. Narukvica koja već ima ključ neće prihvatiti novi, pa Omi treba ključ koji ona već koristi. Dohvati ga svojom Bee prijavom ili ga zalijepi ako ga imaš. Ključ treba dohvatiti samo jednom, a zatim se ponovno koristi.';

  @override
  String get beeAudioKeyStoredNone => 'Za ovu narukvicu nije spremljen ključ';

  @override
  String get beeAudioKeyStoredToken => 'Spremljeno: puni Bee token ključa';

  @override
  String get beeAudioKeyStoredBareKey => 'Spremljeno: audio ključ od 16 bajtova';

  @override
  String beeAudioKeyLastConnection(String status) {
    return 'Zadnja veza: $status';
  }

  @override
  String get beeAudioKeyFetchTitle => 'Dohvati ključ Bee prijavom';

  @override
  String get beeAudioKeyFetchBody =>
      'Omi šalje iste zahtjeve kao aplikacija Bee. Zalijepi token sesije (zaglavlje x-bee-token iz zahtjeva aplikacije Bee) i frazu za oporavak, ili vrijednosti x-bee-proof i x-bee-secret iz istog zahtjeva. Šalju se samo na Bee poslužitelje i ne spremaju se. Čuva se samo dohvaćeni ključ, u sigurnoj pohrani ovog telefona.';

  @override
  String get beeAudioKeyConnectFirst => 'Najprije poveži narukvicu kako bi Omi mogao pročitati njezin ID uređaja.';

  @override
  String get beeAudioKeySessionTokenLabel => 'Token sesije (x-bee-token)';

  @override
  String get beeAudioKeyPassphraseLabel => 'Fraza za oporavak';

  @override
  String get beeAudioKeyOrProofSecret => 'Ili, umjesto fraze za oporavak:';

  @override
  String get beeAudioKeyProofLabel => 'Dokaz (x-bee-proof)';

  @override
  String get beeAudioKeySecretLabel => 'Tajna (x-bee-secret)';

  @override
  String get beeAudioKeyFetchButton => 'Dohvati ključ';

  @override
  String get beeAudioKeyFetching => 'Dohvaćanje...';

  @override
  String get beeAudioKeyPasteTitle => 'Zalijepi ključ koji već imaš';

  @override
  String get beeAudioKeyPasteBody =>
      'Zalijepi audio ključ od 16 bajtova ili puni Bee token ključa od 108 bajtova, kao hex ili base64. Može i cijeli okvir za instalaciju ključa, početni 18 C0 uklanja se automatski.';

  @override
  String get beeAudioKeyPasteLabel => 'Ključ ili token ključa';

  @override
  String get beeAudioKeyInvalid =>
      'Očekuje se ključ od 16 bajtova ili Bee token ključa od 108 bajtova, kao hex ili base64.';

  @override
  String get beeAudioKeyWrongBracelet => 'Ovaj token ključa izdan je za drugu narukvicu.';

  @override
  String get beeAudioKeySave => 'Spremi ključ';

  @override
  String get beeAudioKeyReplace => 'Zamijeni ključ';

  @override
  String get beeAudioKeyCopy => 'Kopiraj ključ';

  @override
  String get beeAudioKeyRemove => 'Ukloni ključ';

  @override
  String get beeAudioKeyRemoveTitle => 'Ukloniti Bee audio ključ?';

  @override
  String get beeAudioKeyRemoveBody =>
      'Omi neće moći dešifrirati zvuk s ove narukvice dok ponovno ne dodaš ključ. Ključ na narukvici se ne mijenja. Najprije kopiraj ključ ako ga želiš zadržati.';

  @override
  String get beeAudioKeySaved => 'Ključ je spremljen. Prekini vezu s narukvicom i ponovno je poveži da bi ga koristio.';

  @override
  String get beeAudioKeyCopied => 'Ključ je kopiran. Čuvaj ga na privatnom mjestu.';

  @override
  String get beeAudioKeySaveFailed => 'Ključ nije moguće spremiti.';

  @override
  String get beeAudioKeyFetchFailed => 'Ključ nije moguće dohvatiti. Pokušaj ponovno.';

  @override
  String get beeFetchSessionRejected => 'Bee nije prihvatio token sesije. Kopiraj novi i pokušaj ponovno.';

  @override
  String get beeFetchRecoveryNotFound => 'Bee nije vratio ključ za oporavak za ovaj račun.';

  @override
  String get beeFetchWrongPassphrase => 'Fraza za oporavak se ne podudara. Provjeri riječi i pokušaj ponovno.';

  @override
  String get beeFetchCredentialsRejected => 'Bee nije prihvatio dokaz i tajnu.';

  @override
  String get beeFetchUnreadableResponse => 'Odgovor od Bee nije sadržavao token ključa za ovu narukvicu.';

  @override
  String get beeFetchNetwork => 'Nije moguće doći do Bee poslužitelja. Provjeri vezu i pokušaj ponovno.';

  @override
  String get beeFetchServerError => 'Bee poslužitelj vratio je pogrešku. Pokušaj ponovno kasnije.';

  @override
  String get beeEncryptionReady => 'Šifrirani zvuk radi.';

  @override
  String get beeEncryptionAwaitingAudio => 'Ključ je postavljen. Čeka se zvuk s narukvice da ga potvrdi.';

  @override
  String get beeEncryptionOpus => 'Narukvica šalje Opus zvuk, koji Omi još ne dekodira s Bee uređaja.';

  @override
  String get beeEncryptionNoSecureIds => 'Narukvica nije odgovorila na zahtjev za sigurni ID.';

  @override
  String get beeEncryptionSealedNoKey =>
      'Narukvica već ima ključ. Dohvati ga ili zalijepi ovdje, a zatim se ponovno poveži.';

  @override
  String get beeEncryptionNeedsFullToken =>
      'Narukvica još nema ključ i treba joj puni Bee token ključa od 108 bajtova. Dohvati ga svojom Bee prijavom.';

  @override
  String get beeEncryptionInstallNoReply => 'Narukvica nije odgovorila na instalaciju ključa.';

  @override
  String get beeEncryptionInstallRejected => 'Narukvica je odbila token ključa.';

  @override
  String get beeEncryptionNoSessionNonce => 'Narukvica nije poslala nonce sesije.';

  @override
  String get beeEncryptionKeyDoesNotDecrypt =>
      'Zvuk stiže, ali se ne dešifrira. Spremljeni ključ vjerojatno nije od ove narukvice.';

  @override
  String get beeEncryptionSetupFailed =>
      'Postavljanje šifriranog zvuka nije uspjelo. Ponovno se poveži za novi pokušaj.';

  @override
  String beeFirmwareNeedsKey(String name, String version) {
    return 'Tvoj $name koristi firmware v$version, koji šifrira zvuk.\n\nOmi ga može dekodirati kada dobije audio ključ narukvice: otvori Postavke uređaja, dodirni Bee audio ključ, dohvati ključ svojom Bee prijavom ili zalijepi ključ koji već imaš, a zatim se ponovno poveži.\n\nDok se ne doda ključ, snimanje zvuka neće raditi s ovim firmwareom.';
  }

  @override
  String get beeAudioKeyCopyTitle => 'Kopirati ključ?';

  @override
  String get beeAudioKeyCopyBody =>
      'Svatko tko ima ovaj ključ može dešifrirati zvuk s tvoje narukvice, a druge aplikacije mogu čitati međuspremnik. Odmah ga zalijepi na privatno mjesto. Omi briše međuspremnik nakon 1 minute.';

  @override
  String get restoreNoPlanHint =>
      'Nije pronađen aktivan plan. Uključuje li tvoja kupnja Pro? Potraži link ili kod u e-pošti narudžbe.';

  @override
  String get restoreEnterCode => 'Unesi kod';

  @override
  String get shopifyClaimUsed => 'Ova ponuda je već preuzeta.';

  @override
  String get shopifyClaimHasPlan => 'Već imaš aktivan plan.';

  @override
  String get shopifyClaimRevoked => 'Ova ponuda više nije dostupna.';

  @override
  String get shopifyClaimInvalid => 'Ovaj link nije ispravan. Potraži originalni link u e-pošti narudžbe.';

  @override
  String get shopifyClaimFailed => 'Nije moguće aktivirati Omi Pro. Pokušaj ponovno.';

  @override
  String shopifyClaimSuccess(String date) {
    return 'Omi Pro je aktivan do $date.';
  }

  @override
  String get playRestoreOtherSignInTitle => 'Pronašli smo tvoj Omi Pro';

  @override
  String get playRestoreUnavailableTitle => 'Vraćanje nije dovršeno';

  @override
  String get summaryReadingTranscript => 'Čitanje transkripcije…';

  @override
  String get summaryGeneratingTitle => 'Stvaranje naslova…';

  @override
  String get summarySafeToLeave => 'Radi u pozadini · možeš sigurno izaći';

  @override
  String get summaryStageTranscriptReady => 'Transkripcija spremna';

  @override
  String get summaryStageTitleAndActionItems => 'Naslov i zadaci';

  @override
  String get freePlanPhoneOnlyDesc =>
      'Tvoj besplatni plan transkribira na tvom telefonu. Nadogradi za transkribiranje u oblaku.';

  @override
  String get cloudHeldAudioBodyFree =>
      'Svaki pritisak pretvara jedno snimanje u transkripciju, bez sažetka, koristeći minute ovog mjeseca.';

  @override
  String get phoneKeptAudioLinkedSubtitle =>
      'Ovaj audio pripada spremljenim razgovorima, pa ga tvoj telefon ne može transkribirati. Nadogradi na Omi Pro za transkribiranje u oblaku.';

  @override
  String phoneKeptAudioMixedSubtitle(String freeAmount, String linkedAmount) {
    return 'Tvoj telefon besplatno transkribira $freeAmount dok se puni. Ostalih $linkedAmount pripada spremljenim razgovorima i za njih je potreban Omi Pro.';
  }

  @override
  String get continueOnThisPhone => 'Nastavi na ovom telefonu';

  @override
  String cloudTranscriptionEndsOn(String date) {
    return 'Transkribiranje u oblaku završava $date';
  }

  @override
  String cloudTranscriptionThrough(String date) {
    return 'Transkribiranje u oblaku do $date';
  }

  @override
  String get cloudWindowPaywallBody =>
      'Zadrži trenutačne transkripcije u oblaku s Omi Pro. Inače Omi prelazi na neograničeno besplatno transkribiranje na uređaju — automatski preko noći dok se tvoj telefon puni, ili na zahtjev u svako doba (troši bateriju).';

  @override
  String cloudWindowPaywallUnsupportedBody(String date) {
    return 'Ovaj telefon ne može transkribirati na uređaju. Nadogradi na Omi Pro da nastaviš transkribirati nakon $date.';
  }

  @override
  String get phoneHelpUnsupportedTitle => 'Zašto ovaj telefon ne može transkribirati';

  @override
  String get phoneHelpAndroid17Body =>
      'Transkribiranje bez interneta privremeno je pauzirano na Androidu 17 kako bi se spriječilo rušenje. Tvoje snimke sigurno ostaju na tvom telefonu — ili nadogradi na Omi Pro za trenutačno transkribiranje u oblaku.';

  @override
  String get phoneHelpProcessorBody =>
      'Transkribiranje na uređaju zahtijeva podržan 64-bitni procesor telefona. Tvoje snimke sigurno ostaju na tvom telefonu — ili nadogradi na Omi Pro za trenutačno transkribiranje u oblaku.';

  @override
  String get phoneHelpUnavailableBody =>
      'Transkribiranje na uređaju još nije dostupno za ovaj telefon ili jezik. Tvoje snimke sigurno ostaju na tvom telefonu — ili nadogradi na Omi Pro za trenutačno transkribiranje u oblaku.';

  @override
  String get phoneHelpLinkedTitle => 'Zašto tvoj telefon ne može transkribirati ovo';

  @override
  String get phoneHelpLinkedBody =>
      'Ovaj audio dodatni je govor za razgovore koji su već spremljeni u oblaku. Njegovo transkribiranje na tvom telefonu stvorilo bi duplicirane razgovore. Nadogradi na Omi Pro da ga automatski spojiš sa svojim spremljenim razgovorima.';

  @override
  String get phoneHelpHowTitle => 'Kako radi transkribiranje na telefonu';

  @override
  String get phoneHelpChargingTitle => 'Besplatno preko noći dok se puni';

  @override
  String get phoneHelpChargingBody =>
      'Omi automatski transkribira zadržana snimanja dok je telefon na punjenju (treba Wi-Fi jednom za preuzimanje modela govora).';

  @override
  String get phoneHelpOnDemandTitle => 'Na zahtjev u svako doba';

  @override
  String phoneHelpOnDemandBody(String button) {
    return 'Dodirni $button za trenutačnu obradu (troši bateriju).';
  }

  @override
  String get phoneHelpProTitle => 'Trenutačno s Omi Pro';

  @override
  String get phoneHelpProBody =>
      'Nadogradi za transkripcije u oblaku u stvarnom vremenu i oznake govornika, bez čekanja punjača.';

  @override
  String leadAgentNeedsSetup(String name) {
    return '$name još nije postavio glas. Kopiraj ovaj upit i zalijepi ga agentu $name kako bi mogao odgovoriti na gumb tvog privjeska.';
  }

  @override
  String get leadAgentCopySetupPrompt => 'Kopiraj upit za postavljanje glasa';

  @override
  String leadAgentSentTo(String name) {
    return 'Poslano: $name';
  }

  @override
  String leadAgentSentDelivered(String name) {
    return 'Poslano: $name · Dostavljeno';
  }

  @override
  String leadAgentSentQueued(String name) {
    return 'Poslano: $name · U redu čekanja';
  }

  @override
  String get personaSourcesTitle => 'Dopustiti da tvoja persona koristi privatne podatke?';

  @override
  String get personaSourcesPublishTitle => 'Učiniti tvoju personu javnom?';

  @override
  String personaSourcesPublicBody(String name) {
    return '„$name“ je javna. Osobe koje razgovaraju s njom mogu učiti iz svega što koristi.';
  }

  @override
  String get personaSourcesNow => 'Trenutačno to može uključivati tvoje privatne uspomene i nedavne razgovore.';

  @override
  String personaSourcesPublishBody(String name) {
    return 'Kad „$name“ postane javna, osobe koje razgovaraju s njom moći će učiti iz svega što koristi. Odaberi što će to biti.';
  }

  @override
  String get personaSourcesPublicOnly => 'Koristi samo javne podatke';

  @override
  String get personaSourcesPublicOnlyDetail =>
      'Samo uspomene postavljene kao javne i tvoje povezane objave na X. Omi prepisuje tvoju personu i njezin opis kako bi se prilagodili.';

  @override
  String get personaSourcesAllow => 'Dopusti privatne podatke';

  @override
  String get personaSourcesAllowDetail =>
      'Također tvoje privatne uspomene i nedavne razgovore. Druge osobe mogu saznati što se u njima nalazi.';

  @override
  String get personaSourcesLater =>
      'Ništa se ne mijenja dok ne odabereš. Možeš odgovoriti ili to promijeniti u Postavkama, pod Podaci i privatnost.';

  @override
  String get personaSourcesChangeLater => 'To možeš promijeniti kasnije u Postavkama, pod Podaci i privatnost.';

  @override
  String get personaSourcesSavedPublicOnly => 'Spremljeno. Omi prepisuje tvoju personu.';

  @override
  String get personaSourcesSavedAllowed => 'Spremljeno. Tvoja persona može koristiti privatne podatke.';

  @override
  String get personaSourcesSetting => 'Javna persona';

  @override
  String get personaSourcesSettingDetail => 'Što drugi mogu naučiti iz tvoje persone';

  @override
  String get personaSourcesStatePublicOnly => 'Koristi samo javne uspomene i objave na X';

  @override
  String get personaSourcesStateAllowed => 'Može koristiti privatne uspomene i razgovore';

  @override
  String get personaSourcesStateUnanswered => 'Još nije odabrano. Može koristiti nedavne razgovore';

  @override
  String get freshNoOmiGetOne => 'Nemate Omi? Nabavite ga';

  @override
  String get freshKickerPrivacy => 'Privatnost';

  @override
  String get freshDataEncrypted => 'Šifrirano';

  @override
  String get freshDataEncryptedDetail => 'Tijekom prijenosa i pohrane';

  @override
  String get freshDataOpenSource => 'Otvoreni kod';

  @override
  String get freshDataOpenSourceDetail => 'Svatko može provjeriti što radi';

  @override
  String get freshDataDelete => 'Izbrišite kad god želite';

  @override
  String get freshDataDeleteDetail => 'Bilo koji razgovor ili sve svoje podatke';

  @override
  String get freshKickerImportant => 'Važno';

  @override
  String get freshPermissionsTitle => 'Uključite obavijesti i lokaciju';

  @override
  String get freshPermissionsNoteIphone => 'Vaš iPhone tražit će dopuštenje za svako posebno.';

  @override
  String get freshPermissionsNotePhone => 'Vaš telefon tražit će dopuštenje za svako posebno.';

  @override
  String get freshSampleNotification => 'Razgovor sa Samom: 3 sljedeća koraka';

  @override
  String get freshSamplePlace => 'Kava sa Samom';

  @override
  String get freshSamplePlaceDetail => 'Centar grada · 10:30';

  @override
  String get freshNotificationsOffTitle => 'Obavijesti su isključene';

  @override
  String get freshNotificationsOffBody => 'Nećeš primati obavijesti kad su sažeci ili zadaci spremni.';

  @override
  String get freshLocationOffTitle => 'Lokacija je isključena';

  @override
  String get freshLocationOffBody => 'Uz razgovore se neće vidjeti gdje su se odvili.';

  @override
  String get freshTurnOnInSettings => 'Uključi u postavkama';

  @override
  String get freshContinueWithout => 'Ipak nastavi';

  @override
  String get freshMoreLanguages => 'Više jezika';

  @override
  String get freshRedLightReady => 'Crveno svjetlo znači da je Omi spreman za povezivanje.';

  @override
  String get freshKickerTour => 'Obilazak';

  @override
  String get freshTourBody => 'Kratko upoznavanje kroz praksu. Oko 2 minute.';

  @override
  String get freshKickerAsk => 'Pitajte';

  @override
  String get freshAskTitle => 'Omi može odgovoriti na vaša pitanja';

  @override
  String get freshOneShortPress => 'Jedan kratki pritisak';

  @override
  String get freshAskOutLoud => 'Pitajte naglas bilo što';

  @override
  String get freshPressAgain => 'Ponovno pritisnite gumb kada završite';

  @override
  String get freshVoiceOffDetail => 'Odgovori ostaju na zaslonu';

  @override
  String get freshVoiceHeadphonesDetail => 'Privatno, samo u vašim ušima';

  @override
  String get freshVoiceAlwaysDetail => 'Zvučnik telefona kada nema slušalica';

  @override
  String get freshKickerPower => 'Napajanje';

  @override
  String get freshTurnOffTitle => 'Isključi svoj Omi';

  @override
  String get freshTurnOffDetail => 'Svjetlo se gasi i Omi se isključuje';

  @override
  String get freshTurnOnTitle => 'Ponovno uključi svoj Omi';

  @override
  String get freshTurnOnPress => 'Jednom pritisnite gumb';

  @override
  String get freshTurnOnDetail => 'Omi zavibrira i ponovno počinje snimati';

  @override
  String get freshLightBlue => 'Plavo';

  @override
  String get freshLightRed => 'Crveno';

  @override
  String get freshLightNone => 'Bez svjetla';

  @override
  String get freshLightReady => 'Spreman za povezivanje';

  @override
  String get freshDoubleTapTitle => 'Odaberite što radi dvostruki dodir';

  @override
  String get freshMuteDetail => 'Pauzirajte snimanje kada želite privatnost';

  @override
  String get freshEndDetail => 'Spremite ga i započnite novi';

  @override
  String get freshStarDetail => 'Označite ga kao važan';

  @override
  String get freshAskSummary => 'Pritisnite, govorite, ponovno pritisnite';

  @override
  String get freshVoiceAnswers => 'Glasovni odgovori';

  @override
  String get freshHoldButton => 'Držite gumb';

  @override
  String get freshReplay => 'Obilazak možete ponoviti bilo kada u postavkama.';

  @override
  String get freshKickerFirstRecording => 'Prva snimka';

  @override
  String get freshWorkTitle => 'Čime se bavite?';

  @override
  String get freshWorkFounder => 'Osnivač';

  @override
  String get freshWorkManager => 'Menadžer';

  @override
  String get freshWorkEngineer => 'Inženjer';

  @override
  String get freshWhyTitle => 'Zašto Omi?';

  @override
  String get freshChooseAny => 'Odaberite jedno ili više';

  @override
  String get freshWhyMeetings => 'Sastanci';

  @override
  String get freshWhyStudying => 'Učenje';

  @override
  String get freshKickerOneQuestion => 'Jedno pitanje';

  @override
  String get freshKickerAiTools => 'AI alati';

  @override
  String get freshAiToolsTitle => 'Dajte svom AI-ju uši';

  @override
  String freshAiToolsConnect(String app) {
    return 'Poveži $app';
  }

  @override
  String get freshKickerAlmostThere => 'Još samo malo';

  @override
  String get freshUseOnMac => 'Koristite Omi na Macu';

  @override
  String get freshWhileYouWait => 'Dok čekate';

  @override
  String get freshTrialReminder => 'Podsjetit ćemo vas prije isteka probnog razdoblja.';

  @override
  String get doubleTapAskOmi => 'Pitaj Omi (jedan dodir isključen)';

  @override
  String get memoryOnlyYouCanSee => 'Only you can see this';

  @override
  String get summaryEditChanged =>
      'Sažetak se promijenio pa vaša izmjena nije spremljena. Dvaput dodirnite sažetak da biste vidjeli svoj tekst.';

  @override
  String taskAppNotDefault(String appName) {
    return 'Vaš odabir je spremljen, ali $appName još ne prima vaše zadatke.';
  }

  @override
  String get chooseAList => 'Choose a list';

  @override
  String otaUnconfirmed(Object deviceName) {
    return '$deviceName nije potvrdio da je ažuriranje završeno. Pričekajte malo pa pokušajte ponovno kako biste provjerili verziju.';
  }

  @override
  String get omiStillPaused => 'Omi je još uvijek pauziran';

  @override
  String get phoneCallNumberInvalid =>
      'Ovaj telefonski broj ne izgleda ispravno. Provjeri ga ili dodaj pozivni broj zemlje.';

  @override
  String get planChangedNowMessage => 'Tvoj novi plan je sada aktivan.';

  @override
  String get planChangedAfterTrialMessage =>
      'Tvoje besplatno probno razdoblje se nastavlja. Tvoj novi plan počinje kada ono završi.';

  @override
  String get planChangeScheduledMonthlyMessage =>
      'Promjena je zakazana! Tvoj godišnji plan nastavlja se do kraja razdoblja naplate, a zatim se automatski prelazi na mjesečni.';

  @override
  String get transcriptLineChanged =>
      'Ovaj je redak promijenjen tijekom tvog uređivanja. Otvori ga ponovno da ga ispraviš.';

  @override
  String get aiGenIconFailedSendAgain =>
      'Tvoja je aplikacija spremna, ali izrada njezine ikone nije uspjela. Ponovno pošalji svoj upit da ponovno pokušaš izraditi samo ikonu.';

  @override
  String get summaryTranscriptionFailedTitle => 'Transkripcija nije uspjela';

  @override
  String get tasksLoadFailed => 'Učitavanje tvojih zadataka nije uspjelo.';

  @override
  String get couldNotLoadTask => 'Nije moguće učitati ovaj zadatak';

  @override
  String get homeLockedProcess => 'Dodirni za obradu';

  @override
  String get processingLimitReached => 'Mjesečna granica dosegnuta';

  @override
  String processingConfirmTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Obraditi $count snimki?',
      one: 'Obraditi $count snimku?',
    );
    return '$_temp0';
  }

  @override
  String processingAboutMinutes(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Oko $count min',
      one: 'Oko $count min',
    );
    return '$_temp0';
  }

  @override
  String processingAboutHours(num count, String hours) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Oko $hours h',
      one: 'Oko $hours h',
    );
    return '$_temp0';
  }

  @override
  String get waitingForSound => 'Čekanje na zvuk';

  @override
  String get agentHandoffNotDelivered => 'Nije isporučeno';

  @override
  String get agentHandoffUnconfirmedTitle => 'Nije potvrđeno';

  @override
  String agentHandoffUnconfirmed(String name) {
    return '$name je ovo možda već dobio. Provjeri $name prije nego što ponovno zatražiš.';
  }

  @override
  String agentHandoffAtLimit(String name) {
    return '$name je dosegnuo ograničenje';
  }

  @override
  String agentHandoffNotConnected(String name) {
    return '$name nije povezan';
  }

  @override
  String get agentHandoffDeclined => 'Nije poslano. Omi to ne može učiniti sam.';

  @override
  String get agentHandoffEarlierMessages => 'Šalju se i nedavne poruke iz chata.';

  @override
  String get agentHandoffIncluded => 'Uključeno u kasniji zahtjev.';

  @override
  String get agentHandoffAsksOnce => 'Sljedeći put Omi šalje odmah, po potrebi s nedavnim porukama.';

  @override
  String agentHandoffTakesButton(String name) {
    return '$name će odgovarati i na gumb tvog privjeska umjesto Omija. To možeš promijeniti u odjeljku Integracije.';
  }

  @override
  String get pendantButtonTitle => 'Gumb privjeska';

  @override
  String get pendantButtonOmiDetail => 'Odgovara na gumb tvog privjeska';

  @override
  String pendantButtonPressOnce(String name) {
    return 'Pritisni jednom za razgovor s $name';
  }

  @override
  String get pendantButtonNeedsSetup => 'Potrebno postavljanje glasa';

  @override
  String get pendantButtonSendTest => 'Pošalji test';

  @override
  String get pendantButtonTestDelivered => 'Isporučeno';

  @override
  String pendantButtonTestDeliveredIn(int latencyMs) {
    return 'Isporučeno za $latencyMs ms';
  }

  @override
  String get pendantButtonTestNotConfigured => 'Glasovni inbox još nije postavljen';

  @override
  String get pendantButtonTestNotListening => 'Agent trenutačno ne sluša';

  @override
  String get pendantButtonTestWakeUnavailable => 'Usluga buđenja nije dostupna — pokušaj ponovno';

  @override
  String get pendantButtonTestTimeout => 'Isteklo vrijeme čekanja webhooka';

  @override
  String get pendantButtonTestUrlRejected => 'Webhook URL je odbijen';

  @override
  String pendantButtonTestStatus(String code) {
    return 'Webhook je vratio $code';
  }

  @override
  String get pendantButtonTestRateLimited => 'Previše testova. Pričekaj minutu i pokušaj ponovno.';

  @override
  String get pendantButtonTestFailed => 'Slanje testa nije uspjelo. Pokušaj ponovno.';

  @override
  String get updatePaymentMethod => 'Ažuriraj način plaćanja';

  @override
  String storageDeleteAllUnconfirmedNote(String duration) {
    return 'Audio bez potvrđene sigurnosne kopije ($duration) može se trajno izgubiti.';
  }

  @override
  String get exportIncomplete => 'Omi nije mogao uključiti sve podatke. Nijedna datoteka nije podijeljena.';

  @override
  String get exportSaveFailed =>
      'Nije moguće spremiti izvoz na ovaj uređaj. Provjeri dostupan prostor za pohranu i pokušaj ponovno.';

  @override
  String get syncInvalidFile => 'Omi nije mogao učitati datoteku u ovom formatu. Za pomoć kontaktiraj podršku.';

  @override
  String get transcriptReadUnavailable => 'Trenutačno ne možemo učitati ovu transkripciju.';

  @override
  String get connectDotStepPaste => 'Zalijepi kopiranu poruku u svoj Dot';

  @override
  String get connectDotSetUp => 'Postavi u Dotu';

  @override
  String homeOfflineUpdated(String time) {
    return 'Offline · Ažurirano $time';
  }

  @override
  String homeCouldNotRefreshUpdated(String time) {
    return 'Osvježavanje nije uspjelo · Ažurirano $time';
  }

  @override
  String homeLastUpdated(String time) {
    return 'Zadnje ažuriranje: $time';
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
  String get batteryAfterFirstCharge => 'Baterija se prikazuje nakon prvog punjenja (~20–30 min)';

  @override
  String get batteryChargingFirstReading => 'Baterija se puni · očitanje za ~20–30 min';

  @override
  String get batteryFirstChargeFullLabel => 'Potpuno punjenje';

  @override
  String get batteryFirstChargeFullValue => 'Oko 45–60 minuta';

  @override
  String get batteryFirstChargeReliableLabel => 'Pouzdano očitanje';

  @override
  String get batteryFirstChargeReliableValue => 'Oko 20–30 minuta na punjaču';

  @override
  String get batteryFirstChargeSheetBody =>
      'Postotak baterije tvog Omi postaje pouzdan nakon prvog punjenja. Do tada ga skrivamo da ne vidiš netočan broj.';

  @override
  String get batteryFirstChargeSheetTitle => 'Očitanje baterije';

  @override
  String get batteryFirstChargeUnplugTip =>
      'Tijekom punjenja očitanje može ostati skriveno dok na kratko ne skineš Omi s punjača.';

  @override
  String get pairingEmptyBlue => 'Plavo svjetlo? Odspoji Omi od svog drugog telefona.';

  @override
  String get pairingEmptyRed => 'Stalno ili trepćuće crveno svjetlo? Drži Omi blizu svog iPhonea.';

  @override
  String get pairingEmptyWake => 'Nema svjetla? Pritisni jednom gumb na Omi. Još se ne pali? Napuni ga.';

  @override
  String get useLocationInChat => 'Koristi lokaciju u chatu';

  @override
  String get useLocationInChatDesc =>
      'Podijeli svoju lokaciju s Omi chatom i pretraživanjem weba za lokalne odgovore poput vremena i obližnjih mjesta.';

  @override
  String get pairingTurnBluetoothOn => 'Uključi Bluetooth';

  @override
  String get pairingAndroidBluetoothOff => 'Bluetooth je isključen. Uključi ga da pronađeš svoj Omi.';

  @override
  String get pairingBluetoothWaiting => 'Omi će početi tražiti čim Bluetooth bude spreman.';

  @override
  String get pairingBluetoothUnavailable => 'Provjeri Bluetooth postavke na svom telefonu i pokušaj ponovno.';

  @override
  String get pairingNearbyDevices => 'Omogući uređaje u blizini';

  @override
  String get pairingNearbyReason => 'Omi treba ovu dozvolu da pronađe tvoj nosivi uređaj i poveže se s njim.';

  @override
  String get pairingLocationReason => 'Ova verzija Androida treba pristup lokaciji da pronađe tvoj Omi.';

  @override
  String get pairingNearbySettings => 'U Postavkama dodirni Dozvole i omogući uređaje u blizini za Omi.';

  @override
  String get pairingLocationSettings =>
      'U Postavkama dodirni Dozvole i omogući lokaciju za Omi dok koristiš aplikaciju.';

  @override
  String get pairingBluetoothOffTitle => 'Uključi Bluetooth';

  @override
  String get pairingBluetoothWaitingTitle => 'Čekanje Bluetootha';

  @override
  String get pairingBluetoothUnavailableTitle => 'Bluetooth nije dostupan';

  @override
  String get setupGetOmiDevice => 'Nabavi Omi';

  @override
  String get pairingErrorTryAgain => 'Nismo se mogli povezati. Pokušajmo ponovno.';
}
