// ignore: unused_import
import 'package:intl/intl.dart' as intl;
import 'app_localizations.dart';

// ignore_for_file: type=lint

/// The translations for Dutch Flemish (`nl`).
class AppLocalizationsNl extends AppLocalizations {
  AppLocalizationsNl([String locale = 'nl']) : super(locale);

  @override
  String get chunkTimelineSharing => 'Rapporten over opnamebetrouwbaarheid delen';

  @override
  String get chunkTimelineSharingDescription =>
      'Stuur opnametijden, de uploadstatus en de toestand van het apparaat naar Omi-ondersteuning om ontbrekende opnamen te onderzoeken. Rapporten bevatten geen audio of transcripties.';

  @override
  String get sessionExpiredSignInAgain => 'De sessie is verlopen — log opnieuw in.';

  @override
  String get appTitle => 'Omi';

  @override
  String get conversationTab => 'Gesprek';

  @override
  String get transcriptTab => 'Transcriptie';

  @override
  String get actionItemsTab => 'Taken';

  @override
  String get deleteConversationTitle => 'Gesprek verwijderen?';

  @override
  String get conversationDeleteCloudWarning =>
      'De cloudkopieën worden uit je account en van alle gesynchroniseerde apparaten verwijderd. Zodra de tijd om dit ongedaan te maken voorbij is, is de verwijdering definitief.';

  @override
  String get deleteConversationMessage =>
      'Ook bijbehorende taken, audio en herinneringen worden gewist. Zelf geschreven of bewerkte herinneringen blijven.';

  @override
  String get confirm => 'Bevestigen';

  @override
  String get cancel => 'Annuleren';

  @override
  String get ok => 'OK';

  @override
  String get delete => 'Verwijderen';

  @override
  String get add => 'Toevoegen';

  @override
  String get update => 'Bijwerken';

  @override
  String get save => 'Opslaan';

  @override
  String get edit => 'Bewerken';

  @override
  String get close => 'Sluiten';

  @override
  String get clear => 'Wissen';

  @override
  String get copyTranscript => 'Kopieer transcript';

  @override
  String get copySummary => 'Kopieer samenvatting';

  @override
  String get copyConversationId => 'Gesprek-ID kopiëren';

  @override
  String get conversationIdCopied => 'Gesprek-ID gekopieerd naar klembord';

  @override
  String get testPrompt => 'Prompt testen';

  @override
  String get reprocessConversation => 'Gesprek opnieuw verwerken';

  @override
  String get deleteConversation => 'Gesprek verwijderen';

  @override
  String get contentCopied => 'Inhoud gekopieerd naar klembord';

  @override
  String get failedToUpdateStarred => 'Kan favorietenstatus niet bijwerken.';

  @override
  String get conversationUrlNotShared => 'Gesprek-URL kon niet worden gedeeld.';

  @override
  String get errorProcessingConversation => 'Fout bij het verwerken van gesprek. Probeer het later opnieuw.';

  @override
  String get noInternetConnection => 'Geen internetverbinding';

  @override
  String get unableToDeleteConversation => 'Kan gesprek niet verwijderen';

  @override
  String get somethingWentWrong => 'Er is iets misgegaan! Probeer het later opnieuw.';

  @override
  String get copyErrorMessage => 'Foutmelding kopiëren';

  @override
  String get errorCopied => 'Foutmelding gekopieerd naar klembord';

  @override
  String get remaining => 'Resterend';

  @override
  String get loading => 'Laden…';

  @override
  String get loadingDuration => 'Duur laden…';

  @override
  String secondsCount(int count) {
    return '$count seconden';
  }

  @override
  String get people => 'Mensen';

  @override
  String get addNewPerson => 'Nieuwe persoon toevoegen';

  @override
  String get editPerson => 'Persoon bewerken';

  @override
  String get createPersonHint => 'Maak een nieuwe persoon aan en train Omi om hun stem te herkennen!';

  @override
  String get speechProfile => 'Stemprofiel';

  @override
  String sampleNumber(int number) {
    return 'Monster $number';
  }

  @override
  String get settings => 'Instellingen';

  @override
  String get language => 'Taal';

  @override
  String get selectLanguage => 'Selecteer taal';

  @override
  String get deleting => 'Verwijderen…';

  @override
  String get pleaseCompleteAuthentication => 'Voltooi de authenticatie in je browser. Keer daarna terug naar de app.';

  @override
  String get failedToStartAuthentication => 'Kan authenticatie niet starten';

  @override
  String get importStarted => 'Import gestart! Je krijgt een melding wanneer het klaar is.';

  @override
  String get failedToStartImport => 'Kan import niet starten. Probeer het opnieuw.';

  @override
  String get couldNotAccessFile => 'Kan het geselecteerde bestand niet openen';

  @override
  String get askOmi => 'Vraag Omi';

  @override
  String get done => 'Klaar';

  @override
  String get disconnected => 'Verbroken';

  @override
  String get searching => 'Zoeken';

  @override
  String get connectDevice => 'Apparaat verbinden';

  @override
  String get monthlyLimitReached => 'Je hebt je maandelijkse limiet bereikt.';

  @override
  String get checkUsage => 'Verbruik controleren';

  @override
  String get syncingRecordings => 'Opnames synchroniseren';

  @override
  String get recordingsToSync => 'Opnames om te synchroniseren';

  @override
  String get allCaughtUp => 'Alles is bijgewerkt';

  @override
  String get sync => 'Synchroniseren';

  @override
  String get pendantUpToDate => 'Hanger is up-to-date';

  @override
  String get allRecordingsSynced => 'Alle opnames zijn gesynchroniseerd';

  @override
  String get syncingInProgress => 'Synchronisatie bezig';

  @override
  String get readyToSync => 'Klaar om te synchroniseren';

  @override
  String get tapSyncToStart => 'Tik op Synchroniseren om te starten';

  @override
  String get pendantStopQuestionTitle => 'Waarom ben je gestopt met het dragen van je hanger?';

  @override
  String get pendantStopReasonUncomfortable => 'Niet prettig om te dragen';

  @override
  String get pendantStopReasonHabit => 'Ik vergat het of het werd nooit een gewoonte';

  @override
  String get pendantStopReasonCharging => 'Opladen is een gedoe';

  @override
  String get pendantStopReasonValue => 'Niet nuttig genoeg';

  @override
  String get pendantStopReasonDevice => 'Een probleem met het apparaat';

  @override
  String get pendantStopReasonOther => 'Anders';

  @override
  String get pendantStopOptionalNote => 'Notitie toevoegen (optioneel)';

  @override
  String get pendantStopSendNote => 'Notitie verzenden';

  @override
  String get pendantStopQuestionThanks => 'Bedankt voor het delen van je feedback';

  @override
  String get pendantNotConnected => 'Hanger niet verbonden. Verbind om te synchroniseren.';

  @override
  String get everythingSynced => 'Alles is al gesynchroniseerd.';

  @override
  String get recordingsNotSynced => 'Je hebt opnames die nog niet zijn gesynchroniseerd.';

  @override
  String get syncingBackground => 'We blijven je opnames op de achtergrond synchroniseren.';

  @override
  String get noConversationsYet => 'Nog geen gesprekken';

  @override
  String get noStarredConversations => 'Geen gesprekken met ster';

  @override
  String get starConversationHint =>
      'Om een gesprek als favoriet te markeren, open het en tik op het stericoon in de header.';

  @override
  String get searchConversations => 'Zoek gesprekken';

  @override
  String selectedCount(int count) {
    return '$count geselecteerd';
  }

  @override
  String get merge => 'Samenvoegen';

  @override
  String get mergeConversations => 'Gesprekken samenvoegen';

  @override
  String mergeConversationsMessage(int count) {
    return 'Dit combineert $count gesprekken tot één. De oorspronkelijke gesprekken worden verwijderd en kunnen niet worden hersteld.';
  }

  @override
  String get mergingInBackground => 'Samenvoegen op de achtergrond. Dit kan even duren.';

  @override
  String get failedToStartMerge => 'Kan samenvoegen niet starten';

  @override
  String get askAnything => 'Vraag wat je wilt';

  @override
  String get noMessagesYet => 'Nog geen berichten!\nWaarom begin je geen gesprek?';

  @override
  String get deletingMessages => 'Uw berichten verwijderen uit het geheugen van Omi…';

  @override
  String get messageCopied => '✨ Bericht gekopieerd naar klembord';

  @override
  String get cannotReportOwnMessage => 'Je kunt je eigen berichten niet rapporteren.';

  @override
  String get reportMessage => 'Bericht melden';

  @override
  String get reportMessageConfirm => 'Dit bericht melden?';

  @override
  String get messageReported => 'Bericht succesvol gerapporteerd.';

  @override
  String get thankYouFeedback => 'Bedankt voor je feedback!';

  @override
  String get clearChat => 'Chat wissen';

  @override
  String get clearChatConfirm => 'Alle berichten in deze chat worden verwijderd. Dit kan niet ongedaan worden gemaakt.';

  @override
  String get maxFilesLimit => 'Je kunt maximaal 4 bestanden tegelijk uploaden';

  @override
  String get chatWithOmi => 'Chat met Omi';

  @override
  String get apps => 'Apps';

  @override
  String get noAppsFound => 'Geen apps gevonden';

  @override
  String get tryAdjustingSearch => 'Probeer je zoekopdracht of filters aan te passen';

  @override
  String get createYourOwnApp => 'Maak je eigen app';

  @override
  String get searchApps => 'Apps zoeken';

  @override
  String get myApps => 'Door mij gemaakt';

  @override
  String get installedApps => 'Geïnstalleerde apps';

  @override
  String get unableToFetchApps =>
      'Kan apps niet ophalen :(\n\nControleer je internetverbinding en probeer het opnieuw.';

  @override
  String get aboutOmi => 'Over Omi';

  @override
  String get privacyPolicy => 'Privacybeleid';

  @override
  String get visitWebsite => 'Bezoek website';

  @override
  String get helpOrInquiries => 'Hulp of vragen?';

  @override
  String get joinCommunity => 'Word lid van de community!';

  @override
  String get deleteAccountTitle => 'Account verwijderen';

  @override
  String get deleteAccountConfirm => 'Weet je zeker dat je je account wilt verwijderen?';

  @override
  String get cannotBeUndone => 'Dit kan niet ongedaan worden gemaakt.';

  @override
  String get allDataErased => 'Je herinneringen en gesprekken worden gewist.';

  @override
  String get appsDisconnected => 'Je apps en integraties worden losgekoppeld.';

  @override
  String get exportBeforeDelete =>
      'Je kunt je gegevens exporteren voordat je je account verwijdert, maar eenmaal verwijderd kan het niet worden hersteld.';

  @override
  String get deleteAccountCheckbox =>
      'Ik begrijp dat het verwijderen van mijn account permanent is en alle gegevens, inclusief herinneringen en gesprekken, verloren gaan en niet kunnen worden hersteld.';

  @override
  String get areYouSure => 'Weet je het zeker?';

  @override
  String get deleteAccountFinal =>
      'Deze actie is onomkeerbaar en verwijdert permanent je account en alle bijbehorende gegevens. Weet je zeker dat je wilt doorgaan?';

  @override
  String get deleteNow => 'Nu verwijderen';

  @override
  String get goBack => 'Terug';

  @override
  String get checkBoxToConfirm =>
      'Vink het vakje aan om te bevestigen dat je begrijpt dat het verwijderen van je account permanent en onomkeerbaar is.';

  @override
  String get profile => 'Profiel';

  @override
  String get name => 'Naam';

  @override
  String get email => 'E-mail';

  @override
  String get customVocabulary => 'Aangepaste Woordenschat';

  @override
  String get identifyingOthers => 'Identificatie van Anderen';

  @override
  String get paymentMethods => 'Betaalmethoden';

  @override
  String get conversationDisplay => 'Gespreksweergave';

  @override
  String get dataPrivacy => 'Gegevensprivacy';

  @override
  String get userId => 'Gebruikers-ID';

  @override
  String get notSet => 'Niet ingesteld';

  @override
  String get userIdCopied => 'Gebruikers-ID gekopieerd naar klembord';

  @override
  String get systemDefault => 'Systeemstandaard';

  @override
  String get planAndUsage => 'Abonnement en gebruik';

  @override
  String get offlineSync => 'Offline synchronisatie';

  @override
  String get autoSync => 'Automatisch synchroniseren';

  @override
  String get autoSyncDescription => 'Synchroniseer offline-opnamen automatisch wanneer je apparaat verbinding maakt';

  @override
  String get omiButtonActions => 'Omi-knopacties';

  @override
  String get deviceSettings => 'Apparaatinstellingen';

  @override
  String get integrations => 'Integraties';

  @override
  String get suggestFeature => 'Een functie voorstellen';

  @override
  String get helpCenter => 'Helpcentrum';

  @override
  String get developerSettings => 'Ontwikkelaarsinstellingen';

  @override
  String get getOmiForMac => 'Omi voor Mac downloaden';

  @override
  String get referralProgram => 'Doorverwijsprogramma';

  @override
  String get signOut => 'Uitloggen';

  @override
  String get appAndDeviceCopied => 'App- en apparaatgegevens gekopieerd';

  @override
  String get wrapped2025 => 'Terugblik 2025';

  @override
  String get yourPrivacyYourControl => 'Jouw privacy, jouw controle';

  @override
  String get learnMore => 'Meer informatie…';

  @override
  String get dataProtectionLevel => 'Gegevensbeschermingsniveau';

  @override
  String get appAccess => 'App-toegang';

  @override
  String get appAccessDesc =>
      'De volgende apps hebben toegang tot je gegevens. Tik op een app om de machtigingen te beheren.';

  @override
  String get noAppsExternalAccess => 'Geen geïnstalleerde apps hebben externe toegang tot je gegevens.';

  @override
  String get deviceName => 'Apparaatnaam';

  @override
  String get deviceId => 'Apparaat-ID';

  @override
  String get firmware => 'Firmware';

  @override
  String get sdCardSync => 'SD-kaart synchronisatie';

  @override
  String get hardwareRevision => 'Hardwarerevisie';

  @override
  String get modelNumber => 'Modelnummer';

  @override
  String get manufacturer => 'Fabrikant';

  @override
  String get doubleTap => 'Dubbel tikken';

  @override
  String get ledBrightness => 'LED-helderheid';

  @override
  String get micGain => 'Microfoonversterking';

  @override
  String get disconnect => 'Loskoppelen';

  @override
  String get forgetDevice => 'Apparaat vergeten';

  @override
  String get chargingIssues => 'Oplaadproblemen';

  @override
  String get disconnectDevice => 'Apparaat loskoppelen';

  @override
  String get unpairDevice => 'Apparaat ontkoppelen';

  @override
  String get unpairAndForget => 'Apparaat ontkoppelen en vergeten';

  @override
  String get deviceDisconnectedMessage => 'Je Omi is losgekoppeld 😔';

  @override
  String get deviceUnpairedMessage =>
      'Apparaat ontkoppeld. Ga naar Instellingen > Bluetooth en vergeet het apparaat om het ontkoppelen te voltooien.';

  @override
  String get unpairDialogTitle => 'Apparaat ontkoppelen';

  @override
  String get unpairDialogMessage =>
      'Dit ontkoppelt het apparaat zodat het met een andere telefoon kan worden verbonden. Je moet naar Instellingen > Bluetooth gaan en het apparaat vergeten om het proces te voltooien.';

  @override
  String get deviceLastKnownLocation => 'Laatst bekende locatie';

  @override
  String get deviceApproximateLocation => 'Geschatte laatste locatie';

  @override
  String deviceLastSeenWhen(String when) {
    return 'Laatst gezien $when';
  }

  @override
  String get deviceLastSeenJustNow => 'Zojuist gezien';

  @override
  String deviceLocationSavedWhen(String when) {
    return 'Locatie opgeslagen $when, voordat de verbinding verbroken werd';
  }

  @override
  String get openInMaps => 'Openen in Kaarten';

  @override
  String get deviceSaveLastLocation => 'Laatste locatie opslaan';

  @override
  String get deviceSaveLastLocationDesc =>
      'Sta locatietoegang toe om te zien waar je apparaat de volgende keer de verbinding verliest.';

  @override
  String get deviceNotConnected => 'Apparaat niet verbonden';

  @override
  String get connectDeviceMessage =>
      'Verbind je Omi-apparaat om toegang te krijgen tot\napparaatinstellingen en aanpassingen';

  @override
  String get deviceInfoSection => 'Apparaatinformatie';

  @override
  String get customizationSection => 'Aanpassingen';

  @override
  String get hardwareSection => 'Hardware';

  @override
  String get v2Undetected => 'Offline synchronisatie niet beschikbaar';

  @override
  String get v2UndetectedMessage =>
      'Offline synchronisatie vereist een verbonden Omi-apparaat met SD-kaartopslag. Je huidige apparaat ondersteunt dit niet.';

  @override
  String get endConversation => 'Gesprek beëindigen';

  @override
  String get pauseResume => 'Pauzeren/Hervatten';

  @override
  String get starConversation => 'Gesprek als favoriet markeren';

  @override
  String get doubleTapAction => 'Dubbel tikken actie';

  @override
  String get endAndProcess => 'Gesprek beëindigen en verwerken';

  @override
  String get pauseResumeRecording => 'Opname pauzeren/hervatten';

  @override
  String get starOngoing => 'Lopend gesprek als favoriet markeren';

  @override
  String get off => 'Uit';

  @override
  String get max => 'Max';

  @override
  String get mute => 'Dempen';

  @override
  String get quiet => 'Stil';

  @override
  String get normal => 'Normaal';

  @override
  String get high => 'Hoog';

  @override
  String get micGainDescMuted => 'Microfoon is gedempt';

  @override
  String get micGainDescLow => 'Zeer stil - voor luidruchtige omgevingen';

  @override
  String get micGainDescModerate => 'Stil - voor matig geluid';

  @override
  String get micGainDescNeutral => 'Neutraal - gebalanceerde opname';

  @override
  String get micGainDescSlightlyBoosted => 'Licht versterkt - normaal gebruik';

  @override
  String get micGainDescBoosted => 'Versterkt - voor stille omgevingen';

  @override
  String get micGainDescHigh => 'Hoog - voor verre of zachte stemmen';

  @override
  String get micGainDescVeryHigh => 'Zeer hoog - voor zeer stille bronnen';

  @override
  String get micGainDescMax => 'Maximum - gebruik met voorzichtigheid';

  @override
  String get developerSettingsTitle => 'Ontwikkelaarsinstellingen';

  @override
  String get saving => 'Opslaan…';

  @override
  String get beta => 'BETA';

  @override
  String get transcription => 'Transcriptie';

  @override
  String get conversationTimeout => 'Gesprekstime-out';

  @override
  String get conversationTimeoutConfig => 'Hoelang Omi in stilte wacht voordat een gesprek eindigt';

  @override
  String get importData => 'Gegevens importeren';

  @override
  String get debugDiagnostics => 'Debug en diagnostiek';

  @override
  String get endpointUrl => 'Eindpunt-URL';

  @override
  String get noApiKeys => 'Nog geen API-sleutels';

  @override
  String get createKeyToStart => 'Maak een sleutel aan om te beginnen';

  @override
  String get createKey => 'Sleutel Maken';

  @override
  String get docs => 'Documentatie';

  @override
  String get yourOmiInsights => 'Je Omi-inzichten';

  @override
  String get today => 'Vandaag';

  @override
  String get thisMonth => 'Deze maand';

  @override
  String get thisYear => 'Dit jaar';

  @override
  String get allTime => 'Altijd';

  @override
  String get noActivityYet => 'Nog geen activiteit';

  @override
  String get startConversationToSeeInsights => 'Start een gesprek met Omi\nom je gebruiksinzichten hier te zien.';

  @override
  String get listening => 'Luisteren';

  @override
  String get listeningSubtitle => 'Totale tijd dat Omi actief heeft geluisterd.';

  @override
  String get understanding => 'Begrijpen';

  @override
  String get providing => 'Leveren';

  @override
  String get providingSubtitle => 'Taken en notities, automatisch vastgelegd.';

  @override
  String get remembering => 'Onthouden';

  @override
  String get unlimitedPlan => 'Omi Pro';

  @override
  String get managePlan => 'Abonnement beheren';

  @override
  String cancelAtPeriodEnd(String date) {
    return 'Je abonnement wordt geannuleerd op $date.';
  }

  @override
  String get basicPlan => 'Gratis abonnement';

  @override
  String usageLimitMessage(String used, int limit) {
    return '$used van $limit min gebruikt';
  }

  @override
  String get upgrade => 'Upgraden';

  @override
  String get upgradeToUnlimited => 'Upgraden naar Omi Pro';

  @override
  String basicPlanDesc(int limit) {
    return 'Je abonnement bevat $limit gratis minuten per maand. Upgrade naar onbeperkt.';
  }

  @override
  String get shareStatsMessage => 'Ik deel mijn Omi-statistieken! (omi.me - je altijd-aan AI-assistent)';

  @override
  String get sharePeriodToday => 'Vandaag heeft Omi:';

  @override
  String get sharePeriodMonth => 'Deze maand heeft Omi:';

  @override
  String get sharePeriodYear => 'Dit jaar heeft Omi:';

  @override
  String get sharePeriodAllTime => 'Tot nu toe heeft Omi:';

  @override
  String shareStatsListened(String minutes) {
    return '🎧 $minutes minuten geluisterd';
  }

  @override
  String shareStatsWords(String words) {
    return '🧠 $words woorden begrepen';
  }

  @override
  String shareStatsInsights(String count) {
    return '✨ $count inzichten gegeven';
  }

  @override
  String shareStatsMemories(String count) {
    return '📚 $count herinneringen onthouden';
  }

  @override
  String get debugLogs => 'Debuglogboeken';

  @override
  String get debugLogsAutoDelete => 'Automatisch verwijderd na 3 dagen.';

  @override
  String get noLogFilesFound => 'Geen logbestanden gevonden.';

  @override
  String get omiDebugLog => 'Omi debug-log';

  @override
  String get logShared => 'Log gedeeld';

  @override
  String get selectLogFile => 'Logbestand selecteren';

  @override
  String get shareLogs => 'Logboeken delen';

  @override
  String get debugLogCleared => 'Debug-log gewist';

  @override
  String get exportStarted => 'Export gestart. Dit kan enkele seconden duren…';

  @override
  String get exportAllData => 'Alle gegevens exporteren';

  @override
  String get exportDataDesc => 'Gesprekken exporteren naar een JSON-bestand';

  @override
  String get exportedConversations => 'Geëxporteerde gesprekken van Omi';

  @override
  String get exportShared => 'Export gedeeld';

  @override
  String get deleteKnowledgeGraphTitle => 'Kennisgraaf verwijderen?';

  @override
  String get knowledgeGraphDeleted => 'Kennisgraaf verwijderd';

  @override
  String deleteGraphFailed(String error) {
    return 'Verwijderen graaf mislukt: $error';
  }

  @override
  String get deleteKnowledgeGraph => 'Kennisgraaf verwijderen';

  @override
  String get mcp => 'MCP';

  @override
  String get mcpServer => 'MCP-server';

  @override
  String get mcpServerDesc => 'AI-assistenten verbinden met je gegevens';

  @override
  String get serverUrl => 'Server-URL';

  @override
  String get urlCopied => 'URL gekopieerd';

  @override
  String get apiKeyAuth => 'API-sleutel authenticatie';

  @override
  String get header => 'Koptekst';

  @override
  String get authorizationBearer => 'Authorization: Bearer <sleutel>';

  @override
  String get oauth => 'OAuth';

  @override
  String get clientId => 'Client-ID';

  @override
  String get clientSecret => 'Client-geheim';

  @override
  String get useMcpApiKey => 'Gebruik je MCP API-sleutel';

  @override
  String get webhooks => 'Webhooks';

  @override
  String get conversationEvents => 'Gespreksgebeurtenissen';

  @override
  String get newConversationCreated => 'Nieuw gesprek aangemaakt';

  @override
  String get realtimeTranscript => 'Realtime transcriptie';

  @override
  String get transcriptReceived => 'Transcript ontvangen';

  @override
  String get audioBytes => 'Audiobytes';

  @override
  String get audioDataReceived => 'Audiogegevens ontvangen';

  @override
  String get intervalSeconds => 'Interval (seconden)';

  @override
  String get daySummary => 'Dagsamenvatting';

  @override
  String get summaryGenerated => 'Samenvatting gegenereerd';

  @override
  String get claudeDesktop => 'Claude Desktop';

  @override
  String get copyConfig => 'Configuratie kopiëren';

  @override
  String get configCopied => 'Configuratie gekopieerd naar klembord';

  @override
  String get listeningMins => 'Luisteren (min)';

  @override
  String get understandingWords => 'Begrijpen (woorden)';

  @override
  String get insights => 'Inzichten';

  @override
  String get memories => 'Herinneringen';

  @override
  String minsUsedThisMonth(String used, int limit) {
    return '$used van $limit min gebruikt deze maand';
  }

  @override
  String get visibility => 'Zichtbaarheid';

  @override
  String get visibilitySubtitle => 'Bepaal welke gesprekken in je lijst verschijnen';

  @override
  String get showShortConversations => 'Korte gesprekken tonen';

  @override
  String get showShortConversationsDesc => 'Gesprekken korter dan de drempel weergeven';

  @override
  String get showDiscardedConversations => 'Gefilterde gesprekken tonen';

  @override
  String get showDiscardedConversationsDesc =>
      'Toon gefilterde gesprekken en gesprekken met achtergrondruis op het startscherm';

  @override
  String get shortConversationThreshold => 'Drempel voor korte gesprekken';

  @override
  String get shortConversationThresholdSubtitle =>
      'Gesprekken korter dan dit worden verborgen tenzij hierboven ingeschakeld';

  @override
  String get durationThreshold => 'Duurdrempel';

  @override
  String get durationThresholdDesc => 'Gesprekken korter dan dit verbergen';

  @override
  String minLabel(int count) {
    return '$count min';
  }

  @override
  String get customVocabularyTitle => 'Aangepaste woordenlijst';

  @override
  String get addWords => 'Woorden toevoegen';

  @override
  String get addWordsDesc => 'Namen, termen of ongewone woorden';

  @override
  String get vocabularyHint => 'Omi, Callie, OpenAI';

  @override
  String get connect => 'Verbinden';

  @override
  String get comingSoon => 'Binnenkort beschikbaar';

  @override
  String get integrationsFooter => 'Verbind je apps om gegevens en statistieken in de chat te bekijken.';

  @override
  String get completeAuthInBrowser => 'Voltooi de authenticatie in je browser. Keer daarna terug naar de app.';

  @override
  String failedToStartAuth(String appName) {
    return 'Kan $appName-authenticatie niet starten';
  }

  @override
  String disconnectAppTitle(String appName) {
    return '$appName loskoppelen?';
  }

  @override
  String disconnectAppMessage(String appName) {
    return 'Je kunt $appName altijd opnieuw verbinden.';
  }

  @override
  String disconnectedFrom(String appName) {
    return 'Losgekoppeld van $appName';
  }

  @override
  String get failedToDisconnect => 'Loskoppelen mislukt';

  @override
  String connectTo(String appName) {
    return 'Verbinden met $appName';
  }

  @override
  String authAccessMessage(String appName) {
    return 'Je moet Omi autoriseren om toegang te krijgen tot je $appName-gegevens. Dit opent je browser voor authenticatie.';
  }

  @override
  String get continueAction => 'Doorgaan';

  @override
  String get languageTitle => 'Taal';

  @override
  String get primaryLanguage => 'Primaire taal';

  @override
  String get automaticTranslation => 'Automatische vertaling';

  @override
  String get detectLanguages => 'Detecteer 10+ talen';

  @override
  String get authorizeSavingRecordings => 'Opnames opslaan autoriseren';

  @override
  String get thanksForAuthorizing => 'Bedankt voor het autoriseren!';

  @override
  String get needYourPermission => 'We hebben je toestemming nodig';

  @override
  String get alreadyGavePermission =>
      'Je hebt ons al toestemming gegeven om je opnames op te slaan. Hier is een herinnering waarom we het nodig hebben:';

  @override
  String get wouldLikePermission => 'We willen graag je toestemming om je spraakopnames op te slaan. Dit is waarom:';

  @override
  String get improveSpeechProfile => 'Verbeter je spraakprofiel';

  @override
  String get improveSpeechProfileDesc =>
      'We gebruiken opnames om je persoonlijke spraakprofiel verder te trainen en te verbeteren.';

  @override
  String get trainFamilyProfiles => 'Train profielen voor vrienden en familie';

  @override
  String get trainFamilyProfilesDesc =>
      'Je opnames helpen ons om profielen voor je vrienden en familie te herkennen en aan te maken.';

  @override
  String get enhanceTranscriptAccuracy => 'Verbeter transcriptnauwkeurigheid';

  @override
  String get legalNotice =>
      'Juridische kennisgeving: De legaliteit van het opnemen en opslaan van spraakgegevens kan variëren afhankelijk van je locatie en hoe je deze functie gebruikt. Het is jouw verantwoordelijkheid om naleving van lokale wet- en regelgeving te waarborgen.';

  @override
  String get alreadyAuthorized => 'Al geautoriseerd';

  @override
  String get authorize => 'Autoriseren';

  @override
  String get revokeAuthorization => 'Autorisatie intrekken';

  @override
  String get authorizationSuccessful => 'Autorisatie succesvol!';

  @override
  String get failedToAuthorize => 'Autorisatie mislukt. Probeer het opnieuw.';

  @override
  String get authorizationRevoked => 'Autorisatie ingetrokken.';

  @override
  String get recordingsDeleted => 'Opnames verwijderd.';

  @override
  String get failedToRevoke => 'Autorisatie intrekken mislukt. Probeer het opnieuw.';

  @override
  String get permissionRevokedTitle => 'Toestemming ingetrokken';

  @override
  String get permissionRevokedMessage => 'Wil je dat we ook al je bestaande opnames verwijderen?';

  @override
  String get yes => 'Ja';

  @override
  String get editName => 'Naam bewerken';

  @override
  String get howShouldOmiCallYou => 'Hoe moet Omi je noemen?';

  @override
  String get enterYourName => 'Voer uw naam in';

  @override
  String get nameCannotBeEmpty => 'Naam mag niet leeg zijn';

  @override
  String get nameUpdatedSuccessfully => 'Naam succesvol bijgewerkt!';

  @override
  String calendarReadSelectionHelp(String calendar) {
    return 'Geselecteerde agenda’s lezen. Nieuwe afspraken gebruiken $calendar.';
  }

  @override
  String get calendarSettings => 'Agenda-instellingen';

  @override
  String get calendarProviders => 'Agenda-providers';

  @override
  String get macOsCalendar => 'macOS-agenda';

  @override
  String get connectMacOsCalendar => 'Verbind je lokale macOS-agenda';

  @override
  String get googleCalendar => 'Google Agenda';

  @override
  String get syncGoogleAccount => 'Synchroniseer met je Google-account';

  @override
  String get showMeetingsMenuBar => 'Toon aankomende vergaderingen in menubalk';

  @override
  String get showMeetingsMenuBarDesc => 'Toon je volgende vergadering en tijd tot deze begint in de macOS-menubalk';

  @override
  String get showEventsNoParticipants => 'Evenementen zonder deelnemers tonen';

  @override
  String get showEventsNoParticipantsDesc =>
      'Wanneer ingeschakeld, toont Binnenkort evenementen zonder deelnemers of videolink.';

  @override
  String get yourMeetings => 'Je vergaderingen';

  @override
  String get refresh => 'Vernieuwen';

  @override
  String get noUpcomingMeetings => 'Geen aankomende vergaderingen';

  @override
  String get checkingNextDays => 'Volgende 30 dagen controleren';

  @override
  String get tomorrow => 'Morgen';

  @override
  String get googleCalendarComingSoon => 'Google Agenda-integratie komt binnenkort!';

  @override
  String connectedAsUser(String userId) {
    return 'Verbonden als gebruiker: $userId';
  }

  @override
  String get defaultWorkspace => 'Standaard werkruimte';

  @override
  String get tasksCreatedInWorkspace => 'Taken worden aangemaakt in deze werkruimte';

  @override
  String get defaultProjectOptional => 'Standaardproject (optioneel)';

  @override
  String get leaveUnselectedTasks => 'Laat niet geselecteerd om taken zonder project aan te maken';

  @override
  String get noProjectsInWorkspace => 'Geen projecten gevonden in deze werkruimte';

  @override
  String get conversationTimeoutDesc =>
      'Kies hoe lang te wachten in stilte voordat een gesprek automatisch wordt beëindigd:';

  @override
  String get timeout2Minutes => '2 minuten';

  @override
  String get timeout2MinutesDesc => 'Gesprek beëindigen na 2 minuten stilte';

  @override
  String get timeout5Minutes => '5 minuten';

  @override
  String get timeout5MinutesDesc => 'Gesprek beëindigen na 5 minuten stilte';

  @override
  String get timeout10Minutes => '10 minuten';

  @override
  String get timeout10MinutesDesc => 'Gesprek beëindigen na 10 minuten stilte';

  @override
  String get timeout30Minutes => '30 minuten';

  @override
  String get timeout30MinutesDesc => 'Gesprek beëindigen na 30 minuten stilte';

  @override
  String get timeout4Hours => '4 uur';

  @override
  String get timeout4HoursDesc => 'Gesprek beëindigen na 4 uur stilte';

  @override
  String get conversationEndAfterHours => 'Gesprekken eindigen nu na 4 uur stilte';

  @override
  String conversationEndAfterMinutes(int minutes) {
    return 'Gesprekken eindigen nu na $minutes minuut/minuten stilte';
  }

  @override
  String get tellUsPrimaryLanguage => 'Vertel ons je primaire taal';

  @override
  String get languageForTranscription => 'Omi gebruikt deze taal voor transcripties, samenvattingen en herinneringen.';

  @override
  String get singleLanguageModeInfo =>
      'Enkeltaalmodus is ingeschakeld. Vertaling is uitgeschakeld voor hogere nauwkeurigheid.';

  @override
  String get searchLanguageHint => 'Zoek taal op naam of code';

  @override
  String get noLanguagesFound => 'Geen talen gevonden';

  @override
  String get skip => 'Overslaan';

  @override
  String languageSetTo(String language) {
    return 'Taal ingesteld op $language';
  }

  @override
  String get failedToSetLanguage => 'Kan taal niet instellen';

  @override
  String appSettings(String appName) {
    return '$appName-instellingen';
  }

  @override
  String disconnectFromApp(String appName) {
    return 'Loskoppelen van $appName?';
  }

  @override
  String disconnectFromAppDesc(String appName) {
    return 'Dit verwijdert je $appName-authenticatie. Je moet opnieuw verbinden om het weer te gebruiken.';
  }

  @override
  String connectedToApp(String appName) {
    return 'Verbonden met $appName';
  }

  @override
  String get account => 'Account';

  @override
  String actionItemsSyncedTo(String appName) {
    return 'Je taken worden gesynchroniseerd met je $appName-account';
  }

  @override
  String get defaultSpace => 'Standaardruimte';

  @override
  String get selectSpaceInWorkspace => 'Selecteer een ruimte in je werkruimte';

  @override
  String get noSpacesInWorkspace => 'Geen ruimtes gevonden in deze werkruimte';

  @override
  String get defaultList => 'Standaardlijst';

  @override
  String get tasksAddedToList => 'Taken worden toegevoegd aan deze lijst';

  @override
  String get noListsInSpace => 'Geen lijsten gevonden in deze ruimte';

  @override
  String failedToLoadRepos(String error) {
    return 'Laden van repositories mislukt: $error';
  }

  @override
  String get defaultRepoSaved => 'Standaard repository opgeslagen';

  @override
  String get failedToSaveDefaultRepo => 'Opslaan van standaard repository mislukt';

  @override
  String get defaultRepository => 'Standaard repository';

  @override
  String get selectDefaultRepoDesc =>
      'Selecteer een standaard repository voor het aanmaken van issues. Je kunt nog steeds een andere repository opgeven bij het aanmaken van issues.';

  @override
  String get noReposFound => 'Geen repositories gevonden';

  @override
  String get private => 'Privé';

  @override
  String updatedDate(String date) {
    return 'Bijgewerkt $date';
  }

  @override
  String get yesterday => 'Gisteren';

  @override
  String daysAgo(int count) {
    return '$count dagen geleden';
  }

  @override
  String get oneWeekAgo => '1 week geleden';

  @override
  String weeksAgo(int count) {
    return '$count weken geleden';
  }

  @override
  String get oneMonthAgo => '1 maand geleden';

  @override
  String monthsAgo(int count) {
    return '$count maanden geleden';
  }

  @override
  String get issuesCreatedInRepo => 'Issues worden aangemaakt in je standaard repository';

  @override
  String get taskIntegrations => 'Taakintegraties';

  @override
  String get configureSettings => 'Instellingen configureren';

  @override
  String get completeAuthBrowser => 'Voltooi de authenticatie in je browser. Keer daarna terug naar de app.';

  @override
  String failedToStartAppAuth(String appName) {
    return 'Kan $appName-authenticatie niet starten';
  }

  @override
  String connectToAppTitle(String appName) {
    return 'Verbinden met $appName';
  }

  @override
  String authorizeOmiForTasks(String appName) {
    return 'Je moet Omi autoriseren om taken aan te maken in je $appName-account. Dit opent je browser voor authenticatie.';
  }

  @override
  String get continueButton => 'Doorgaan';

  @override
  String appIntegration(String appName) {
    return '$appName-integratie';
  }

  @override
  String integrationComingSoon(String appName) {
    return '$appName wordt nog niet ondersteund.';
  }

  @override
  String get gotIt => 'Begrepen';

  @override
  String get tasksExportedOneApp => 'Taken kunnen naar één app tegelijk worden geëxporteerd.';

  @override
  String get completeYourUpgrade => 'Voltooi je upgrade';

  @override
  String get importConfiguration => 'Configuratie importeren';

  @override
  String get exportConfiguration => 'Configuratie exporteren';

  @override
  String get bringYourOwn => 'Breng je eigen mee';

  @override
  String get payYourSttProvider => 'Gratis in Omi. Je betaalt je transcriptieprovider rechtstreeks.';

  @override
  String get omiUnlimited => 'Omi Onbeperkt';

  @override
  String get hostRequired => 'Host is vereist';

  @override
  String get validPortRequired => 'Geldige poort is vereist';

  @override
  String get validWebsocketUrlRequired => 'Geldige WebSocket-URL is vereist (wss://)';

  @override
  String get apiUrlRequired => 'API-URL is vereist';

  @override
  String get apiKeyRequired => 'API-sleutel is vereist';

  @override
  String get invalidJsonConfig => 'Ongeldige JSON-configuratie';

  @override
  String errorSaving(String error) {
    return 'Fout bij opslaan: $error';
  }

  @override
  String get configCopiedToClipboard => 'Configuratie gekopieerd naar klembord';

  @override
  String get pasteJsonConfig => 'Plak je JSON-configuratie hieronder:';

  @override
  String get addApiKeyAfterImport => 'Je moet je eigen API-sleutel toevoegen na het importeren';

  @override
  String get paste => 'Plakken';

  @override
  String get import => 'Importeren';

  @override
  String get invalidProviderInConfig => 'Ongeldige provider in configuratie';

  @override
  String importedConfig(String providerName) {
    return '$providerName-configuratie geïmporteerd';
  }

  @override
  String invalidJson(String error) {
    return 'Ongeldige JSON: $error';
  }

  @override
  String get provider => 'Provider';

  @override
  String get live => 'Live';

  @override
  String get onDevice => 'Op apparaat';

  @override
  String get apiUrl => 'API-URL';

  @override
  String get enterSttHttpEndpoint => 'Voer je STT HTTP-endpoint in';

  @override
  String get websocketUrl => 'WebSocket-URL';

  @override
  String get enterLiveSttWebsocket => 'Voer je live STT WebSocket-endpoint in';

  @override
  String get apiKey => 'API-sleutel';

  @override
  String get enterApiKey => 'Voer je API-sleutel in';

  @override
  String get storedLocallyNeverShared =>
      'De API-sleutel wordt op deze telefoon opgeslagen en naar je transcriptieprovider gestuurd.';

  @override
  String get host => 'Host';

  @override
  String get port => 'Poort';

  @override
  String get advanced => 'Geavanceerd';

  @override
  String get configuration => 'Configuratie';

  @override
  String get requestConfiguration => 'Verzoek configuratie';

  @override
  String get responseSchema => 'Response schema';

  @override
  String get modified => 'Aangepast';

  @override
  String get resetRequestConfig => 'Verzoekconfiguratie resetten naar standaard';

  @override
  String get logs => 'Logboeken';

  @override
  String get logsCopied => 'Logboeken gekopieerd';

  @override
  String get noLogsYet => 'Nog geen logs. Neem iets op om verzoeken naar je transcriptieprovider te zien.';

  @override
  String deviceUsesCodec(String device, String reason) {
    return '$device neemt op in een formaat dat deze provider niet kan lezen ($reason), dus wordt in plaats daarvan de transcriptie van Omi gebruikt.';
  }

  @override
  String get omiTranscription => 'Omi-transcriptie';

  @override
  String get instantSpeakerLabels => 'Directe sprekerslabels';

  @override
  String get languageTranslation => '100+ taalvertaling';

  @override
  String get autoLanguageDetection => 'Automatische taaldetectie';

  @override
  String get saveChanges => 'Wijzigingen opslaan';

  @override
  String get resetToDefault => 'Terugzetten naar standaard';

  @override
  String get viewTemplate => 'Template bekijken';

  @override
  String get trySomethingLike => 'Probeer iets als…';

  @override
  String get tryIt => 'Probeer het';

  @override
  String get creatingPlan => 'Plan maken';

  @override
  String get developingLogic => 'Logica ontwikkelen';

  @override
  String get designingApp => 'App ontwerpen';

  @override
  String get generatingIconStep => 'Icoon genereren';

  @override
  String get finalTouches => 'Laatste aanpassingen';

  @override
  String get processing => 'Verwerken';

  @override
  String get features => 'Functies';

  @override
  String get creatingYourApp => 'Je app maken…';

  @override
  String get generatingIcon => 'Icoon genereren…';

  @override
  String get whatShouldWeMake => 'Wat zullen we maken?';

  @override
  String get appName => 'App Name';

  @override
  String get description => 'Beschrijving';

  @override
  String get publicLabel => 'Openbaar';

  @override
  String get privateLabel => 'Privé';

  @override
  String get free => 'Gratis';

  @override
  String get perMonth => '/ Maand';

  @override
  String get tailoredConversationSummaries => 'Op maat gemaakte gesprekssamenvattingen';

  @override
  String get customChatbotPersonality => 'Aangepaste chatbot-persoonlijkheid';

  @override
  String get makePublic => 'Openbaar maken';

  @override
  String get anyoneCanDiscover => 'Iedereen kan je app ontdekken';

  @override
  String get onlyYouCanUse => 'Alleen jij kunt deze app gebruiken';

  @override
  String get paidApp => 'Betaalde app';

  @override
  String get usersPayToUse => 'Gebruikers betalen om je app te gebruiken';

  @override
  String get freeForEveryone => 'Gratis voor iedereen';

  @override
  String get perMonthLabel => '/ maand';

  @override
  String get creating => 'Maken…';

  @override
  String get createApp => 'App maken';

  @override
  String get searchingForDevices => 'Zoeken naar apparaten';

  @override
  String devicesFoundNearby(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'apparaten',
      one: 'apparaat',
    );
    return '$count $_temp0 in de buurt';
  }

  @override
  String get pairingSuccessful => 'Je bent verbonden!';

  @override
  String errorConnectingAppleWatch(String error) {
    return 'Fout bij verbinden met Apple Watch: $error';
  }

  @override
  String get dontShowAgain => 'Niet meer weergeven';

  @override
  String get iUnderstand => 'Ik begrijp het';

  @override
  String get enableBluetooth => 'Bluetooth inschakelen';

  @override
  String get bluetoothNeeded =>
      'Omi heeft Bluetooth nodig om verbinding te maken met je wearable. Schakel Bluetooth in en probeer het opnieuw.';

  @override
  String get contactSupport => 'Contact opnemen met support?';

  @override
  String get connectLater => 'Later verbinden';

  @override
  String get grantPermissions => 'Machtigingen verlenen';

  @override
  String get backgroundActivity => 'Achtergrondactiviteit';

  @override
  String get backgroundActivityDesc =>
      'Omi kan blijven opnemen wanneer je scherm uit staat of je een andere app gebruikt.';

  @override
  String get locationAccess => 'Locatietoegang';

  @override
  String get locationAccessDesc => 'Zodat Omi kan vastleggen waar je gesprekken plaatsvonden.';

  @override
  String get notifications => 'Meldingen';

  @override
  String get notificationsDesc =>
      'Zodat Omi je gespreksamenvattingen, taakherinneringen en antwoorden van je apps kan sturen.';

  @override
  String get locationServiceDisabled => 'Locatieservice uitgeschakeld';

  @override
  String get locationServiceDisabledDesc =>
      'Locatievoorzieningen staan uit op dit apparaat. Zet ze aan in Instellingen.';

  @override
  String get backgroundLocationDenied => 'Achtergrondlocatietoegang geweigerd';

  @override
  String get backgroundLocationDeniedDesc =>
      'Ga naar apparaatinstellingen en stel locatiemachtiging in op \"Altijd toestaan\"';

  @override
  String get lovingOmi => 'Ben je blij met Omi?';

  @override
  String get maybeLater => 'Misschien later';

  @override
  String get speechProfileIntro => 'Omi moet je doelen en je stem leren. Je kunt het later aanpassen.';

  @override
  String get getStarted => 'Aan de slag';

  @override
  String get allDone => 'Helemaal klaar!';

  @override
  String get skipThisQuestion => 'Sla deze vraag over';

  @override
  String get skipForNow => 'Nu overslaan';

  @override
  String get connectionError => 'Verbindingsfout';

  @override
  String get connectionErrorDesc =>
      'Kan geen verbinding maken met de server. Controleer je internetverbinding en probeer het opnieuw.';

  @override
  String get invalidRecordingMultipleSpeakers => 'Ongeldige opname gedetecteerd';

  @override
  String get multipleSpeakersDesc =>
      'Het lijkt erop dat er meerdere sprekers in de opname zijn. Zorg ervoor dat je op een rustige locatie bent en probeer het opnieuw.';

  @override
  String get discardedOnlyRecording => 'That recording was too short or empty to keep.';

  @override
  String get tooShortDesc => 'Er is niet genoeg spraak gedetecteerd. Spreek meer en probeer het opnieuw.';

  @override
  String get invalidRecordingDesc => 'Zorg ervoor dat je minimaal 5 seconden en niet meer dan 90 seconden spreekt.';

  @override
  String get areYouThere => 'Ben je er nog?';

  @override
  String get noSpeechDesc =>
      'We konden geen spraak detecteren. Zorg ervoor dat je minimaal 10 seconden en niet meer dan 3 minuten spreekt.';

  @override
  String get connectionLost => 'Verbinding verbroken';

  @override
  String get connectionLostDesc =>
      'De verbinding is onderbroken. Controleer je internetverbinding en probeer het opnieuw.';

  @override
  String get tryAgain => 'Opnieuw proberen';

  @override
  String get connectOmiOmiGlass => 'Omi / OmiGlass verbinden';

  @override
  String get continueWithoutDevice => 'Doorgaan zonder apparaat';

  @override
  String get permissionsRequired => 'Machtigingen vereist';

  @override
  String get permissionsRequiredDesc =>
      'Deze app heeft Bluetooth- en locatiemachtigingen nodig om correct te functioneren. Schakel deze in via de instellingen.';

  @override
  String get openSettings => 'Instellingen openen';

  @override
  String get whatsYourName => 'Wat is je naam?';

  @override
  String get speakTranscribeSummarize => 'Jij praat. Omi maakt notities.';

  @override
  String get signInWithApple => 'Inloggen met Apple';

  @override
  String get signInWithGoogle => 'Inloggen met Google';

  @override
  String get byContinuingAgree => 'Door verder te gaan, ga je akkoord met ons ';

  @override
  String get termsOfUse => 'Gebruiksvoorwaarden';

  @override
  String get omiYourAiCompanion => 'Omi – Je AI-metgezel';

  @override
  String get captureEveryMoment => 'Omi neemt je gesprekken op en schrijft\nvoor jou de samenvatting en to-do\'s.';

  @override
  String get appleWatchSetup => 'Apple Watch instellen';

  @override
  String get permissionRequestedExclaim => 'Terug naar je Apple Watch';

  @override
  String get microphonePermission => 'Laat Omi je horen';

  @override
  String get permissionGrantedNow => 'Open Omi op je Apple Watch en tik daarna hier op \'Doorgaan\'.';

  @override
  String get needMicrophonePermission =>
      'Omi heeft toegang tot de microfoon nodig om gesprekken op te nemen. Tik op \'Doorgaan\', kies daarna of je toegang op je iPhone wilt toestaan. Als Omi op je horloge wordt gesloten, open het dan weer.';

  @override
  String get grantPermissionButton => 'Doorgaan';

  @override
  String get needHelp => 'Hulp nodig?';

  @override
  String get troubleshootingSteps =>
      'Installeer en open Omi op je horloge. Sta microfoontoegang toe als je wilt opnemen. Als de app wordt gesloten, open hem dan opnieuw. Tik daarna op je iPhone op \'Doorgaan\'.';

  @override
  String get recordingStartedSuccessfully => 'Opname succesvol gestart!';

  @override
  String get permissionNotGrantedYet =>
      'Omi heeft nog steeds toegang tot de microfoon nodig. Controleer je instellingen en open Omi daarna opnieuw op je horloge.';

  @override
  String get errorRequestingPermission => 'We konden niet om microfoontoegang vragen. Probeer het opnieuw.';

  @override
  String get errorStartingRecording =>
      'We konden de verbinding met je Apple Watch niet controleren. Probeer het opnieuw.';

  @override
  String get selectPrimaryLanguage => 'Selecteer je primaire taal';

  @override
  String get languageBenefits => 'Omi schrijft op wat je zegt en maakt samenvattingen en herinneringen in deze taal.';

  @override
  String get whatsYourPrimaryLanguage => 'Wat is je primaire taal?';

  @override
  String get selectYourLanguage => 'Selecteer je taal';

  @override
  String get actionItemsTitle => 'Taken';

  @override
  String get actionItemsDescription => 'Tik om te bewerken • Lang indrukken om te selecteren • Veeg voor acties';

  @override
  String get tabToDo => 'Te doen';

  @override
  String get tabDone => 'Klaar';

  @override
  String get tabOld => 'Oud';

  @override
  String get emptyTodoMessage => '🎉 Alles bijgewerkt!\nGeen openstaande taken';

  @override
  String get emptyDoneMessage => 'Nog geen voltooide items';

  @override
  String get emptyOldMessage => '✅ Geen oude taken';

  @override
  String get noItems => 'Geen items';

  @override
  String get actionItemMarkedIncomplete => 'Taak gemarkeerd als niet voltooid';

  @override
  String get actionItemCompleted => 'Taak voltooid';

  @override
  String get deleteActionItemTitle => 'Taak verwijderen';

  @override
  String get deleteActionItemMessage => 'Deze taak verwijderen?';

  @override
  String get deleteSelectedItemsTitle => 'Geselecteerde items verwijderen';

  @override
  String deleteSelectedItemsMessage(int count, String s) {
    return '$count geselecteerde ta(a)k(en)$s verwijderen?';
  }

  @override
  String actionItemDeletedResult(String description) {
    return 'Taak \"$description\" verwijderd';
  }

  @override
  String itemsDeletedResult(int count, String s) {
    return '$count ta(a)k(en)$s verwijderd';
  }

  @override
  String get failedToDeleteItem => 'Kan taak niet verwijderen';

  @override
  String get failedToDeleteItems => 'Kan items niet verwijderen';

  @override
  String get failedToDeleteSomeItems => 'Kan sommige items niet verwijderen';

  @override
  String get welcomeActionItemsTitle => 'Klaar voor taken';

  @override
  String get welcomeActionItemsDescription =>
      'Je AI haalt automatisch taken uit je gesprekken. Ze verschijnen hier wanneer ze zijn aangemaakt.';

  @override
  String get autoExtractionFeature => 'Automatisch geëxtraheerd uit gesprekken';

  @override
  String get editSwipeFeature => 'Tik om te bewerken, veeg om te voltooien of te verwijderen';

  @override
  String itemsSelected(int count) {
    return '$count geselecteerd';
  }

  @override
  String get selectAll => 'Alles selecteren';

  @override
  String get deleteSelected => 'Geselecteerde verwijderen';

  @override
  String get searchMemories => 'Herinneringen zoeken';

  @override
  String get memoryDeleted => 'Herinnering verwijderd';

  @override
  String get memoryHistoryPartial =>
      'Een deel van de herinneringsgeschiedenis is niet beschikbaar. De tot nu toe ontvangen geschiedenis wordt getoond.';

  @override
  String get memoryHistory => 'Geschiedenis';

  @override
  String get recordingWithYourPhone => 'Opnemen met je telefoon';

  @override
  String get wrapUp => 'Afronden';

  @override
  String get recordingDiscarded => 'Opname verwijderd';

  @override
  String get undo => 'Ongedaan maken';

  @override
  String get noMemoriesYet => 'Nog geen herinneringen';

  @override
  String get noAutoMemories => 'Nog geen automatisch geëxtraheerde herinneringen';

  @override
  String get noManualMemories => 'Nog geen handmatige herinneringen';

  @override
  String get noMemoriesInCategories => 'Geen herinneringen in deze categorieën';

  @override
  String get noMemoriesFound => 'Geen herinneringen gevonden';

  @override
  String get addFirstMemory => 'Voeg je eerste herinnering toe';

  @override
  String get clearMemoryTitle => 'Omi\'s geheugen wissen';

  @override
  String get clearMemoryMessage => 'Al je herinneringen worden verwijderd. Dit kan niet ongedaan worden gemaakt.';

  @override
  String get clearMemoryButton => 'Geheugen wissen';

  @override
  String get memoryClearedSuccess => 'Omi\'s geheugen over jou is gewist';

  @override
  String get noMemoriesToDelete => 'Geen herinneringen om te verwijderen';

  @override
  String get createMemoryTooltip => 'Nieuwe herinnering maken';

  @override
  String get createActionItemTooltip => 'Nieuwe taak maken';

  @override
  String get memoryManagement => 'Geheugenbeheer';

  @override
  String get filterMemories => 'Herinneringen filteren';

  @override
  String totalMemoriesCount(int count) {
    return 'Je hebt $count herinneringen in totaal';
  }

  @override
  String get publicMemories => 'Openbare herinneringen';

  @override
  String get privateMemories => 'Privé herinneringen';

  @override
  String get makeAllPrivate => 'Alle herinneringen privé maken';

  @override
  String get makeAllPublic => 'Alle herinneringen openbaar maken';

  @override
  String get deleteAllMemories => 'Alle herinneringen verwijderen';

  @override
  String get allMemoriesPrivateResult => 'Alle herinneringen zijn nu privé';

  @override
  String get allMemoriesPublicResult => 'Alle herinneringen zijn nu openbaar';

  @override
  String get newMemory => '✨ Nieuw geheugen';

  @override
  String get editMemory => '✏️ Geheugen bewerken';

  @override
  String get pinAsBaseline => 'Vastzetten als basis';

  @override
  String get unpinAsBaseline => 'Losmaken van basis';

  @override
  String get baselineMemory => 'Basisherinnering';

  @override
  String get memoryContentHint => 'Ik heb liever vergaderingen in de ochtend.';

  @override
  String get failedToSaveMemory => 'Opslaan mislukt. Controleer je verbinding.';

  @override
  String get saveMemory => 'Herinnering opslaan';

  @override
  String get retry => 'Opnieuw proberen';

  @override
  String get createActionItem => 'Taak aanmaken';

  @override
  String get editActionItem => 'Taak bewerken';

  @override
  String get actionItemDescriptionHint => 'Wat moet er gedaan worden?';

  @override
  String get actionItemDescriptionEmpty => 'Taakbeschrijving mag niet leeg zijn.';

  @override
  String get actionItemUpdated => 'Taak bijgewerkt';

  @override
  String get failedToUpdateActionItem => 'Taak bijwerken mislukt';

  @override
  String get actionItemCreated => 'Taak aangemaakt';

  @override
  String get failedToCreateActionItem => 'Taak aanmaken mislukt';

  @override
  String get dueDate => 'Vervaldatum';

  @override
  String get time => 'Tijd';

  @override
  String get addDueDate => 'Vervaldatum toevoegen';

  @override
  String get pressDoneToSave => 'Druk op Klaar om op te slaan';

  @override
  String get pressDoneToCreate => 'Druk op Klaar om aan te maken';

  @override
  String get filterAll => 'Alle';

  @override
  String get filterSystem => 'Over jou';

  @override
  String get filterInteresting => 'Inzichten';

  @override
  String get filterManual => 'Handmatig';

  @override
  String get completed => 'Voltooid';

  @override
  String get markComplete => 'Markeren als voltooid';

  @override
  String get actionItemDeleted => 'Taak verwijderd';

  @override
  String get failedToDeleteActionItem => 'Taak verwijderen mislukt';

  @override
  String get deleteActionItemConfirmTitle => 'Taak verwijderen';

  @override
  String get deleteActionItemConfirmMessage => 'Deze taak verwijderen?';

  @override
  String get appLanguage => 'App-taal';

  @override
  String get appInterfaceSectionTitle => 'App-interface';

  @override
  String get speechTranscriptionSectionTitle => 'Spraak & transcriptie';

  @override
  String get languageSettingsHelperText =>
      'App-taal verandert menu\'s en knoppen. Primaire taal bepaalt hoe je opnames worden getranscribeerd.';

  @override
  String get translationNotice => 'Vertaalbericht';

  @override
  String get translationNoticeMessage =>
      'Omi vertaalt gesprekken naar uw primaire taal. Update deze op elk moment in Instellingen → Profielen.';

  @override
  String get pleaseCheckInternetConnection => 'Controleer uw internetverbinding en probeer het opnieuw';

  @override
  String get pleaseSelectReason => 'Selecteer een reden';

  @override
  String get tellUsMoreWhatWentWrong => 'Vertel ons meer over wat er fout ging…';

  @override
  String get selectText => 'Tekst selecteren';

  @override
  String maximumGoalsAllowed(int count) {
    return 'Maximaal $count doelen toegestaan';
  }

  @override
  String get conversationCannotBeMerged =>
      'Dit gesprek kan niet worden samengevoegd (vergrendeld of al aan het samenvoegen)';

  @override
  String get pleaseEnterFolderName => 'Voer een mapnaam in';

  @override
  String get failedToCreateFolder => 'Kan map niet aanmaken';

  @override
  String get failedToUpdateFolder => 'Kan map niet bijwerken';

  @override
  String get folderName => 'Mapnaam';

  @override
  String get descriptionOptional => 'Beschrijving (optioneel)';

  @override
  String get failedToDeleteFolder => 'Kan map niet verwijderen';

  @override
  String get editFolder => 'Map bewerken';

  @override
  String get deleteFolder => 'Map verwijderen';

  @override
  String get transcriptCopiedToClipboard => 'Transcriptie gekopieerd naar klembord';

  @override
  String get summaryCopiedToClipboard => 'Samenvatting gekopieerd naar klembord';

  @override
  String get conversationUrlCouldNotBeShared => 'Gesprek-URL kon niet worden gedeeld.';

  @override
  String get urlCopiedToClipboard => 'URL gekopieerd naar klembord';

  @override
  String get exportTranscript => 'Transcriptie exporteren';

  @override
  String get exportSummary => 'Samenvatting exporteren';

  @override
  String get exportButton => 'Exporteren';

  @override
  String get actionItemsCopiedToClipboard => 'Taken gekopieerd naar klembord';

  @override
  String get summarize => 'Samenvatten';

  @override
  String get generateSummary => 'Samenvatting genereren';

  @override
  String get conversationNotFoundOrDeleted => 'Gesprek niet gevonden of is verwijderd';

  @override
  String get deleteMemory => 'Geheugen verwijderen';

  @override
  String get thisActionCannotBeUndone => 'Dit kan niet ongedaan worden gemaakt.';

  @override
  String memoriesCount(int count) {
    return '$count herinneringen';
  }

  @override
  String get noMemoriesInCategory => 'Nog geen herinneringen in deze categorie';

  @override
  String get addYourFirstMemory => 'Voeg je eerste herinnering toe';

  @override
  String get firmwareDisconnectUsb => 'USB ontkoppelen';

  @override
  String get firmwareUsbWarning => 'USB-verbinding tijdens updates kan uw apparaat beschadigen.';

  @override
  String get firmwareBatteryRequirement => 'Batterij boven 30%';

  @override
  String get firmwareEnsureBattery => 'Zorg ervoor dat uw apparaat 30% batterij heeft.';

  @override
  String get firmwareStableConnection => 'Stabiele verbinding';

  @override
  String get firmwareConnectWifi => 'Verbind met WiFi of mobiel netwerk.';

  @override
  String failedToStartUpdate(String error) {
    return 'Kan update niet starten: $error';
  }

  @override
  String get beforeUpdateMakeSure => 'Voordat u update, zorg ervoor:';

  @override
  String get confirmed => 'Bevestigd!';

  @override
  String get release => 'Loslaten';

  @override
  String get slideToUpdate => 'Schuif om bij te werken';

  @override
  String copiedToClipboard(String title) {
    return '$title gekopieerd naar klembord';
  }

  @override
  String get batteryLevel => 'Batterijniveau';

  @override
  String get charging => 'Opladen';

  @override
  String get productUpdate => 'Productupdate';

  @override
  String get offline => 'Offline';

  @override
  String get available => 'Beschikbaar';

  @override
  String get unpairDeviceDialogTitle => 'Apparaat ontkoppelen';

  @override
  String get unpairDeviceDialogMessage =>
      'Dit zal het apparaat ontkoppelen zodat het kan worden verbonden met een andere telefoon. U moet naar Instellingen > Bluetooth gaan en het apparaat vergeten om het proces te voltooien.';

  @override
  String get unpair => 'Ontkoppelen';

  @override
  String get unpairAndForgetDevice => 'Ontkoppelen en apparaat vergeten';

  @override
  String get unknownDevice => 'Onbekend';

  @override
  String get unknown => 'Onbekend';

  @override
  String get productName => 'Productnaam';

  @override
  String get serialNumber => 'Serienummer';

  @override
  String get connected => 'Verbonden';

  @override
  String get privacyPolicyTitle => 'Privacybeleid';

  @override
  String get omiSttProvider => 'Omi';

  @override
  String labelCopied(String label) {
    return '$label gekopieerd';
  }

  @override
  String get noApiKeysYet => 'Nog geen API-sleutels. Maak er een aan om te integreren met uw app.';

  @override
  String get createKeyToGetStarted => 'Maak een sleutel aan om te beginnen';

  @override
  String get setWhenConversationsAutoEnd => 'Hoelang Omi in stilte wacht voordat een gesprek eindigt';

  @override
  String get importDataFromOtherSources => 'Gegevens importeren uit andere bronnen';

  @override
  String get debugAndDiagnostics => 'Debug & Diagnostiek';

  @override
  String get autoDeletesAfter3Days => 'Wordt automatisch verwijderd na 3 dagen';

  @override
  String get helpsDiagnoseIssues => 'Helpt problemen diagnosticeren';

  @override
  String get exportStartedMessage => 'Export gestart. Dit kan enkele seconden duren…';

  @override
  String get exportConversationsToJson => 'Gesprekken exporteren naar een JSON-bestand';

  @override
  String get knowledgeGraphDeletedSuccess => 'Kennisgraaf succesvol verwijderd';

  @override
  String failedToDeleteGraph(String error) {
    return 'Kon graaf niet verwijderen: $error';
  }

  @override
  String get connectAiAssistantsToData => 'Verbind AI-assistenten met je gegevens';

  @override
  String get realTimeTranscript => 'Realtime transcriptie';

  @override
  String get experimental => 'Experimenteel';

  @override
  String get transcriptionDiagnostics => 'Transcriptie-diagnostics';

  @override
  String get detailedDiagnosticMessages => 'Gedetailleerde diagnostische berichten';

  @override
  String get followUpQuestions => 'Vervolgvragen';

  @override
  String get suggestQuestionsAfterConversations => 'Vragen voorstellen na gesprekken';

  @override
  String get goalTracker => 'Doel-tracker';

  @override
  String get trackPersonalGoalsOnHomepage => 'Volg je persoonlijke doelen op de startpagina';

  @override
  String get actionItemDescriptionCannotBeEmpty => 'Taakomschrijving mag niet leeg zijn';

  @override
  String get saved => 'Opgeslagen';

  @override
  String get overdue => 'Achterstallig';

  @override
  String get failedToUpdateDueDate => 'Kan vervaldatum niet bijwerken';

  @override
  String get markIncomplete => 'Markeren als onvolledig';

  @override
  String get editDueDate => 'Vervaldatum bewerken';

  @override
  String get setDueDate => 'Vervaldatum instellen';

  @override
  String get clearDueDate => 'Vervaldatum wissen';

  @override
  String get failedToClearDueDate => 'Kan vervaldatum niet wissen';

  @override
  String get mondayAbbr => 'Ma';

  @override
  String get tuesdayAbbr => 'Di';

  @override
  String get wednesdayAbbr => 'Wo';

  @override
  String get thursdayAbbr => 'Do';

  @override
  String get fridayAbbr => 'Vr';

  @override
  String get saturdayAbbr => 'Za';

  @override
  String get sundayAbbr => 'Zo';

  @override
  String get howDoesItWork => 'Hoe werkt het?';

  @override
  String get sdCardSyncDescription => 'SD-kaartsynchronisatie importeert je herinneringen van de SD-kaart naar de app';

  @override
  String get checksForAudioFiles => 'Controleert op audiobestanden op de SD-kaart';

  @override
  String get omiSyncsAudioFiles => 'Omi synchroniseert vervolgens de audiobestanden met de server';

  @override
  String get serverProcessesAudio => 'De server verwerkt de audiobestanden en creëert herinneringen';

  @override
  String get youreAllSet => 'Je bent klaar!';

  @override
  String get startUsingOmi => 'Begin met Omi';

  @override
  String get back => 'Terug';

  @override
  String get keyboardShortcuts => 'Sneltoetsen';

  @override
  String get toggleControlBar => 'Schakel bedieningsbalk';

  @override
  String get pressKeys => 'Druk op toetsen…';

  @override
  String get cmdRequired => '⌘ vereist';

  @override
  String get invalidKey => 'Ongeldige toets';

  @override
  String get space => 'Spatie';

  @override
  String get search => 'Zoeken';

  @override
  String get searchPlaceholder => 'Zoeken';

  @override
  String get untitledConversation => 'Naamloos gesprek';

  @override
  String countRemaining(String count) {
    return '$count resterend';
  }

  @override
  String get addGoal => 'Doel toevoegen';

  @override
  String get editGoal => 'Doel bewerken';

  @override
  String get icon => 'Pictogram';

  @override
  String get goalTitle => 'Doeltitel';

  @override
  String get current => 'Huidig';

  @override
  String get target => 'Doel';

  @override
  String get saveGoal => 'Opslaan';

  @override
  String get goals => 'Doelen';

  @override
  String get tapToAddGoal => 'Tik om een doel toe te voegen';

  @override
  String welcomeBack(String name) {
    return 'Welkom terug, $name';
  }

  @override
  String get yourConversations => 'Je gesprekken';

  @override
  String get reviewAndManageConversations => 'Bekijk en beheer je opgenomen gesprekken';

  @override
  String get useMobileAppToCapture => 'Gebruik je mobiele app om audio vast te leggen';

  @override
  String get showAll => 'Alles tonen →';

  @override
  String get noTasksForToday => 'Geen taken voor vandaag.\nVraag Omi om meer taken of maak ze handmatig aan.';

  @override
  String get dailyScore => 'DAGELIJKSE SCORE';

  @override
  String get searchResults => 'Zoekresultaten';

  @override
  String get actionItems => 'Taken';

  @override
  String get tasksToday => 'Vandaag';

  @override
  String get tasksTomorrow => 'Morgen';

  @override
  String get tasksNoDeadline => 'Geen deadline';

  @override
  String get tasksLater => 'Later';

  @override
  String get loadingTasks => 'Taken laden…';

  @override
  String get tasks => 'Taken';

  @override
  String get swipeTasksToIndent => 'Veeg taken om in te springen, sleep tussen categorieën';

  @override
  String get create => 'Aanmaken';

  @override
  String get noTasksYet => 'Nog geen taken';

  @override
  String get tasksFromConversationsWillAppear =>
      'Taken uit je gesprekken verschijnen hier.\nKlik op Aanmaken om er handmatig een toe te voegen.';

  @override
  String get monthJan => 'Jan';

  @override
  String get monthFeb => 'Feb';

  @override
  String get monthMar => 'Mrt';

  @override
  String get monthApr => 'Apr';

  @override
  String get monthMay => 'Mei';

  @override
  String get monthJun => 'Jun';

  @override
  String get monthJul => 'Jul';

  @override
  String get monthAug => 'Aug';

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
  String get actionItemUpdatedSuccessfully => 'Taak succesvol bijgewerkt';

  @override
  String get actionItemCreatedSuccessfully => 'Taak succesvol aangemaakt';

  @override
  String get actionItemDeletedSuccessfully => 'Taak succesvol verwijderd';

  @override
  String get deleteActionItem => 'Taak verwijderen';

  @override
  String get deleteActionItemConfirmation => 'Deze taak verwijderen? Dit kan niet ongedaan worden gemaakt.';

  @override
  String get enterActionItemDescription => 'Voer taakbeschrijving in';

  @override
  String get markAsCompleted => 'Markeren als voltooid';

  @override
  String get setDueDateAndTime => 'Vervaldatum en tijd instellen';

  @override
  String get reloadingApps => 'Apps opnieuw laden…';

  @override
  String get loadingApps => 'Apps laden…';

  @override
  String get browseInstallCreateApps => 'Blader, installeer en maak apps';

  @override
  String get all => 'Alles';

  @override
  String get open => 'Openen';

  @override
  String get install => 'Installeren';

  @override
  String get noAppsAvailable => 'Geen apps beschikbaar';

  @override
  String get unableToLoadApps => 'Kan apps niet laden';

  @override
  String get tryAdjustingSearchTermsOrFilters => 'Probeer je zoektermen of filters aan te passen';

  @override
  String get checkBackLaterForNewApps => 'Kom later terug voor nieuwe apps';

  @override
  String get pleaseCheckInternetConnectionAndTryAgain => 'Controleer je internetverbinding en probeer opnieuw';

  @override
  String get createNewApp => 'Nieuwe app maken';

  @override
  String get buildSubmitCustomOmiApp => 'Bouw en dien je aangepaste Omi-app in';

  @override
  String get submittingYourApp => 'Je app wordt ingediend…';

  @override
  String get preparingFormForYou => 'Het formulier wordt voor je voorbereid…';

  @override
  String get appDetails => 'App-gegevens';

  @override
  String get paymentDetails => 'Betalingsgegevens';

  @override
  String get previewAndScreenshots => 'Voorbeeld en schermafbeeldingen';

  @override
  String get appCapabilities => 'App-mogelijkheden';

  @override
  String get aiPrompts => 'AI-prompts';

  @override
  String get chatPrompt => 'Chat-prompt';

  @override
  String get chatPromptPlaceholder =>
      'Je bent een geweldige app, je taak is om te reageren op gebruikersvragen en hen zich goed te laten voelen…';

  @override
  String get conversationPrompt => 'Gespreksprompt';

  @override
  String get conversationPromptPlaceholder =>
      'Je bent een geweldige app, je krijgt een transcriptie en samenvatting van een gesprek…';

  @override
  String get notificationScopes => 'Meldingsbereiken';

  @override
  String get appPrivacyAndTerms => 'App-privacy en -voorwaarden';

  @override
  String get makeMyAppPublic => 'Mijn app openbaar maken';

  @override
  String get submitAppTermsAgreement =>
      'Door deze app in te dienen, ga ik akkoord met de Servicevoorwaarden en het Privacybeleid van Omi AI';

  @override
  String get submitApp => 'App indienen';

  @override
  String get needHelpGettingStarted => 'Hulp nodig om te beginnen?';

  @override
  String get clickHereForAppBuildingGuides => 'Klik hier voor app-bouwgidsen en documentatie';

  @override
  String get submitAppQuestion => 'App indienen?';

  @override
  String get submitAppPublicDescription =>
      'Je app wordt beoordeeld en openbaar gemaakt. Je kunt het onmiddellijk gebruiken, zelfs tijdens de beoordeling!';

  @override
  String get submitAppPrivateDescription =>
      'Je app wordt beoordeeld en privé beschikbaar gemaakt voor jou. Je kunt het onmiddellijk gebruiken, zelfs tijdens de beoordeling!';

  @override
  String get startEarning => 'Begin met verdienen! 💰';

  @override
  String get connectStripeOrPayPal => 'Verbind Stripe of PayPal om betalingen voor je app te ontvangen.';

  @override
  String get connectNow => 'Nu verbinden';

  @override
  String get installsCount => 'Installaties';

  @override
  String get uninstallApp => 'App verwijderen';

  @override
  String get subscribe => 'Abonneren';

  @override
  String get dataAccessNotice => 'Melding gegevenstoegang';

  @override
  String get dataAccessWarning =>
      'Deze app heeft toegang tot uw gegevens. Omi AI is niet verantwoordelijk voor hoe uw gegevens worden gebruikt, gewijzigd of verwijderd door deze app';

  @override
  String get installApp => 'App installeren';

  @override
  String get betaTesterNotice =>
      'U bent een bètatester voor deze app. Het is nog niet openbaar. Het wordt openbaar zodra het is goedgekeurd.';

  @override
  String get appUnderReviewOwner =>
      'Uw app wordt beoordeeld en is alleen zichtbaar voor u. Het wordt openbaar zodra het is goedgekeurd.';

  @override
  String get appRejectedNotice =>
      'Uw app is afgewezen. Werk de app-details bij en dien deze opnieuw in ter beoordeling.';

  @override
  String get setupSteps => 'Installatiestappen';

  @override
  String get setupInstructions => 'Installatie-instructies';

  @override
  String get integrationInstructions => 'Integratie-instructies';

  @override
  String get preview => 'Voorbeeld';

  @override
  String get aboutTheApp => 'Over de app';

  @override
  String get chatPersonality => 'Chatpersoonlijkheid';

  @override
  String get ratingsAndReviews => 'Beoordelingen en recensies';

  @override
  String get noRatings => 'geen beoordelingen';

  @override
  String ratingsCount(String count) {
    return '$count+ beoordelingen';
  }

  @override
  String get errorActivatingApp => 'Fout bij activeren van de app';

  @override
  String get integrationSetupRequired =>
      'Als dit een integratie-app is, zorg er dan voor dat de installatie is voltooid.';

  @override
  String get installed => 'Geïnstalleerd';

  @override
  String get appIdLabel => 'App-ID';

  @override
  String get appNameLabel => 'App-naam';

  @override
  String get appNamePlaceholder => 'Mijn geweldige app';

  @override
  String get pleaseEnterAppName => 'Voer de app-naam in';

  @override
  String get categoryLabel => 'Categorie';

  @override
  String get selectCategory => 'Selecteer categorie';

  @override
  String get descriptionLabel => 'Beschrijving';

  @override
  String get appDescriptionPlaceholder =>
      'Mijn geweldige app is een geweldige app die geweldige dingen doet. Het is de beste app ooit!';

  @override
  String get pleaseProvideValidDescription => 'Geef een geldige beschrijving op';

  @override
  String get appPricingLabel => 'App-prijzen';

  @override
  String get noneSelected => 'Geen geselecteerd';

  @override
  String get appIdCopiedToClipboard => 'App-ID gekopieerd naar klembord';

  @override
  String get appCategoryModalTitle => 'App-categorie';

  @override
  String get pricingFree => 'Gratis';

  @override
  String get pricingPaid => 'Betaald';

  @override
  String get loadingCapabilities => 'Functies laden…';

  @override
  String get filterInstalled => 'Geïnstalleerd';

  @override
  String get filterMyApps => 'Mijn apps';

  @override
  String get clearSelection => 'Selectie wissen';

  @override
  String get filterCategory => 'Categorie';

  @override
  String get rating4PlusStars => '4+ sterren';

  @override
  String get rating3PlusStars => '3+ sterren';

  @override
  String get rating2PlusStars => '2+ sterren';

  @override
  String get rating1PlusStars => '1+ ster';

  @override
  String get filterRating => 'Beoordeling';

  @override
  String get filterCapabilities => 'Functies';

  @override
  String get noNotificationScopesAvailable => 'Geen meldingsbereiken beschikbaar';

  @override
  String get popularApps => 'Populaire apps';

  @override
  String get pleaseProvidePrompt => 'Geef een prompt op';

  @override
  String chatWithAppName(String appName) {
    return 'Chat met $appName';
  }

  @override
  String get defaultAiAssistant => 'Standaard AI-assistent';

  @override
  String get readyToChat => '✨ Klaar om te chatten!';

  @override
  String get connectionNeeded => '🌐 Verbinding nodig';

  @override
  String get checkInternetConnection => 'Controleer uw internetverbinding';

  @override
  String get wasThisHelpful => 'Was dit nuttig?';

  @override
  String get thankYouForFeedback => 'Bedankt voor uw feedback!';

  @override
  String get maxFilesUploadError => 'U kunt slechts 4 bestanden tegelijk uploaden';

  @override
  String get attachedFiles => '📎 Bijgevoegde bestanden';

  @override
  String get takePhoto => 'Foto maken';

  @override
  String get captureWithCamera => 'Opnemen met camera';

  @override
  String get selectImages => 'Selecteer afbeeldingen';

  @override
  String get chooseFromGallery => 'Kies uit galerij';

  @override
  String get selectFile => 'Selecteer een bestand';

  @override
  String get chooseAnyFileType => 'Kies elk bestandstype';

  @override
  String get cannotReportOwnMessages => 'U kunt uw eigen berichten niet melden';

  @override
  String get messageReportedSuccessfully => '✅ Bericht succesvol gemeld';

  @override
  String get confirmReportMessage => 'Dit bericht melden?';

  @override
  String get selectChatAssistant => 'Selecteer chat-assistent';

  @override
  String get enableMoreApps => 'Meer apps inschakelen';

  @override
  String get chatCleared => 'Chat gewist';

  @override
  String get clearChatTitle => 'Chat wissen?';

  @override
  String get confirmClearChat => 'Deze chat wissen? Dit kan niet ongedaan worden gemaakt.';

  @override
  String get copy => 'Kopiëren';

  @override
  String get share => 'Delen';

  @override
  String get report => 'Melden';

  @override
  String get microphonePermissionRequired => 'Microfoontoegang is vereist voor spraakopname.';

  @override
  String get microphonePermissionDenied =>
      'Microfoontoegang geweigerd. Verleen toestemming in Systeemvoorkeuren > Privacy & beveiliging > Microfoon.';

  @override
  String failedToCheckMicrophonePermission(String error) {
    return 'Controleren microfoontoegang mislukt: $error';
  }

  @override
  String get failedToTranscribeAudio => 'Audio transcriberen mislukt';

  @override
  String get transcribing => 'Transcriberen…';

  @override
  String get discardedConversation => 'Verwijderd gesprek';

  @override
  String get at => 'om';

  @override
  String get from => 'van';

  @override
  String get copied => 'Gekopieerd';

  @override
  String get copyLink => 'Link kopiëren';

  @override
  String get hideTranscript => 'Transcript verbergen';

  @override
  String get viewTranscript => 'Transcript bekijken';

  @override
  String get conversationDetails => 'Gespreksdetails';

  @override
  String get transcript => 'Transcriptie';

  @override
  String segmentsCount(int count) {
    return '$count segmenten';
  }

  @override
  String get noTranscriptAvailable => 'Geen transcript beschikbaar';

  @override
  String get noTranscriptMessage => 'Dit gesprek heeft geen transcript.';

  @override
  String get conversationUrlCouldNotBeGenerated => 'Gesprek-URL kon niet worden gegenereerd.';

  @override
  String get failedToGenerateConversationLink => 'Kan geen gesprekslink genereren';

  @override
  String get failedToGenerateShareLink => 'Kan geen deellink genereren';

  @override
  String get reloadingConversations => 'Gesprekken opnieuw laden…';

  @override
  String get user => 'Gebruiker';

  @override
  String get starred => 'Met ster';

  @override
  String get date => 'Datum';

  @override
  String get noResultsFound => 'Geen resultaten gevonden';

  @override
  String get tryAdjustingSearchTerms => 'Probeer je zoektermen aan te passen';

  @override
  String get starConversationsToFindQuickly => 'Geef gesprekken een ster om ze hier snel te vinden';

  @override
  String noConversationsOnDate(String date) {
    return 'Geen gesprekken op $date';
  }

  @override
  String get trySelectingDifferentDate => 'Probeer een andere datum te selecteren';

  @override
  String get conversations => 'Gesprekken';

  @override
  String get chat => 'Chat';

  @override
  String get actions => 'Acties';

  @override
  String get syncAvailable => 'Synchronisatie beschikbaar';

  @override
  String get referAFriend => 'Verwijs een vriend';

  @override
  String get help => 'Hulp';

  @override
  String get pro => 'Pro';

  @override
  String get upgradeToPro => 'Upgraden naar Omi Pro';

  @override
  String get getOmiDevice => 'Omi apparaat aanschaffen';

  @override
  String get loadingMemories => 'Herinneringen laden…';

  @override
  String get allMemories => 'Alle herinneringen';

  @override
  String get aboutYou => 'Over jou';

  @override
  String get manual => 'Handmatig';

  @override
  String get loadingYourMemories => 'Je herinneringen laden…';

  @override
  String get createYourFirstMemory => 'Maak je eerste herinnering om te beginnen';

  @override
  String get tryAdjustingFilter => 'Probeer je zoekopdracht of filter aan te passen';

  @override
  String get whatWouldYouLikeToRemember => 'Wat wil je onthouden?';

  @override
  String get category => 'Categorie';

  @override
  String get public => 'Openbaar';

  @override
  String get transcriptEditLimitReached =>
      'Dit transcript heeft de bewerkingslimiet bereikt. Je wijziging is niet opgeslagen.';

  @override
  String get failedToSaveCheckConnection => 'Opslaan mislukt. Controleer je verbinding.';

  @override
  String get createMemory => 'Geheugen maken';

  @override
  String get deleteMemoryConfirmation => 'Deze herinnering verwijderen? Dit kan niet ongedaan worden gemaakt.';

  @override
  String get makePrivate => 'Privé maken';

  @override
  String get total => 'Totaal';

  @override
  String get makeAllMemoriesPrivate => 'Alle herinneringen privé maken';

  @override
  String get makeAllMemoriesPublic => 'Alle herinneringen openbaar maken';

  @override
  String get permanentlyRemoveAllMemories => 'Alle herinneringen permanent verwijderen uit Omi';

  @override
  String get allMemoriesAreNowPrivate => 'Alle herinneringen zijn nu privé';

  @override
  String get allMemoriesAreNowPublic => 'Alle herinneringen zijn nu openbaar';

  @override
  String get clearOmisMemory => 'Omi\'s geheugen wissen';

  @override
  String clearMemoryConfirmation(int count) {
    return 'Alle $count herinneringen worden verwijderd. Dit kan niet ongedaan worden gemaakt.';
  }

  @override
  String get omisMemoryCleared => 'Omi\'s geheugen over jou is gewist';

  @override
  String get welcomeToOmi => 'Welkom bij Omi';

  @override
  String get continueWithApple => 'Doorgaan met Apple';

  @override
  String get continueWithGoogle => 'Doorgaan met Google';

  @override
  String get byContinuingYouAgree => 'Door door te gaan, ga je akkoord met onze ';

  @override
  String get termsOfService => 'Servicevoorwaarden';

  @override
  String get and => ' en ';

  @override
  String get dataAndPrivacy => 'Data en privacy';

  @override
  String get secureAuthViaAppleId => 'Veilige authenticatie via Apple ID';

  @override
  String get secureAuthViaGoogleAccount => 'Veilige authenticatie via Google-account';

  @override
  String get whatWeCollect => 'Wat we verzamelen';

  @override
  String get dataCollectionMessage =>
      'Door door te gaan, worden je gesprekken, opnames en persoonlijke informatie veilig opgeslagen op onze servers om AI-gedreven inzichten te bieden en alle app-functies mogelijk te maken.';

  @override
  String get dataProtection => 'Gegevensbescherming';

  @override
  String get yourDataIsProtected => 'Je gegevens zijn beschermd en worden beheerst door ons ';

  @override
  String get pleaseSelectYourPrimaryLanguage => 'Selecteer uw primaire taal';

  @override
  String get chooseYourLanguage => 'Kies uw taal';

  @override
  String get searchLanguages => 'Zoek talen';

  @override
  String get selectALanguage => 'Selecteer een taal';

  @override
  String get tryDifferentSearchTerm => 'Probeer een andere zoekterm';

  @override
  String get pleaseEnterYourName => 'Voer uw naam in';

  @override
  String get nameMustBeAtLeast2Characters => 'Naam moet minstens 2 tekens bevatten';

  @override
  String get tellUsHowYouWouldLikeToBeAddressed =>
      'Vertel ons hoe u aangesproken wilt worden. Dit helpt uw Omi-ervaring te personaliseren.';

  @override
  String charactersCount(int count) {
    return '$count tekens';
  }

  @override
  String get microphoneAccess => 'Microfoontoegang';

  @override
  String get recordAudioConversations => 'Audiogesprekken opnemen';

  @override
  String get screenRecording => 'Schermopname';

  @override
  String get captureSystemAudioFromMeetings => 'Systeemaudio van vergaderingen vastleggen';

  @override
  String get screenRecordingDescription =>
      'Omi heeft toestemming voor schermopname nodig om systeemaudio van uw browsergebaseerde vergaderingen vast te leggen.';

  @override
  String get accessibility => 'Toegankelijkheid';

  @override
  String get detectBrowserBasedMeetings => 'Browsergebaseerde vergaderingen detecteren';

  @override
  String get accessibilityDescription =>
      'Omi heeft toegankelijkheidstoestemming nodig om te detecteren wanneer u deelneemt aan Zoom-, Meet- of Teams-vergaderingen in uw browser.';

  @override
  String get pleaseWait => 'Even geduld…';

  @override
  String get joinTheCommunity => 'Word lid van de community!';

  @override
  String get loadingProfile => 'Profiel laden…';

  @override
  String get profileSettings => 'Profielinstellingen';

  @override
  String get noEmailSet => 'Geen e-mail ingesteld';

  @override
  String get userIdCopiedToClipboard => 'Gebruikers-ID gekopieerd';

  @override
  String get yourInformation => 'Uw Informatie';

  @override
  String get setYourName => 'Stel uw naam in';

  @override
  String get changeYourName => 'Wijzig uw naam';

  @override
  String get voiceAndPeople => 'Stem & Mensen';

  @override
  String get teachOmiYourVoice => 'Leer Omi uw stem';

  @override
  String get tellOmiWhoSaidIt => 'Vertel Omi wie het zei 🗣️';

  @override
  String get payment => 'Betaling';

  @override
  String get addOrChangeYourPaymentMethod => 'Betalingsmethode toevoegen of wijzigen';

  @override
  String get preferences => 'Voorkeuren';

  @override
  String get helpImproveOmiBySharing => 'Help Omi te verbeteren door geanonimiseerde analysegegevens te delen';

  @override
  String get deleteAccount => 'Account Verwijderen';

  @override
  String get deleteYourAccountAndAllData => 'Verwijder uw account en alle gegevens';

  @override
  String get clearLogs => 'Logboeken wissen';

  @override
  String get debugLogsCleared => 'Debuglogboeken gewist';

  @override
  String get exportConversations => 'Gesprekken exporteren';

  @override
  String get exportAllConversationsToJson => 'Exporteer al uw gesprekken naar een JSON-bestand.';

  @override
  String get conversationsExportStarted => 'Export van gesprekken gestart. Dit kan enkele seconden duren, even geduld.';

  @override
  String get mcpDescription =>
      'Om Omi te verbinden met andere applicaties om uw herinneringen en gesprekken te lezen, te zoeken en te beheren. Maak een sleutel om te beginnen.';

  @override
  String get apiKeys => 'API-sleutels';

  @override
  String errorLabel(String error) {
    return 'Fout: $error';
  }

  @override
  String get noApiKeysFound => 'Geen API-sleutels gevonden. Maak er een om te beginnen.';

  @override
  String get advancedSettings => 'Geavanceerde instellingen';

  @override
  String get triggersWhenNewConversationCreated => 'Wordt geactiveerd wanneer een nieuw gesprek wordt aangemaakt.';

  @override
  String get triggersWhenNewTranscriptReceived => 'Wordt geactiveerd wanneer een nieuwe transcriptie wordt ontvangen.';

  @override
  String get realtimeAudioBytes => 'Realtime audiobytes';

  @override
  String get triggersWhenAudioBytesReceived => 'Wordt geactiveerd wanneer audiobytes worden ontvangen.';

  @override
  String get everyXSeconds => 'Elke x seconden';

  @override
  String get triggersWhenDaySummaryGenerated => 'Wordt geactiveerd wanneer de dagsamenvatting wordt gegenereerd.';

  @override
  String get tryLatestExperimentalFeatures => 'Probeer de nieuwste experimentele functies van het Omi-team.';

  @override
  String get transcriptionServiceDiagnosticStatus => 'Diagnostische status van transcriptieservice';

  @override
  String get enableDetailedDiagnosticMessages =>
      'Gedetailleerde diagnostische berichten van de transcriptieservice inschakelen';

  @override
  String get autoCreateAndTagNewSpeakers => 'Nieuwe sprekers automatisch aanmaken en taggen';

  @override
  String get automaticallyCreateNewPerson =>
      'Maak automatisch een nieuwe persoon aan wanneer een naam wordt gedetecteerd in de transcriptie.';

  @override
  String get pilotFeatures => 'Pilotfuncties';

  @override
  String get pilotFeaturesDescription => 'Deze functies zijn tests en er wordt geen ondersteuning gegarandeerd.';

  @override
  String get suggestFollowUpQuestion => 'Vervolgvraag voorstellen';

  @override
  String get saveSettings => 'Instellingen Opslaan';

  @override
  String get syncingDeveloperSettings => 'Ontwikkelaarsinstellingen synchroniseren…';

  @override
  String get summary => 'Samenvatting';

  @override
  String get auto => 'Automatisch';

  @override
  String get noSummaryForApp =>
      'Geen samenvatting beschikbaar voor deze app. Probeer een andere app voor betere resultaten.';

  @override
  String get tryAnotherApp => 'Probeer een andere app';

  @override
  String generatedBy(String appName) {
    return 'Gegenereerd door $appName';
  }

  @override
  String get overview => 'Overzicht';

  @override
  String get otherAppResults => 'Resultaten van andere apps';

  @override
  String get unknownApp => 'Onbekende app';

  @override
  String get noSummaryAvailable => 'Geen samenvatting beschikbaar';

  @override
  String get conversationNoSummaryYet => 'Dit gesprek heeft nog geen samenvatting.';

  @override
  String get chooseSummarizationApp => 'Kies samenvattingsapp';

  @override
  String setAsDefaultSummarizationApp(String appName) {
    return '$appName ingesteld als standaard samenvattingsapp';
  }

  @override
  String get letOmiChooseAutomatically => 'Laat Omi automatisch de beste app kiezen';

  @override
  String get deleteConversationConfirmation => 'Dit gesprek verwijderen? Dit kan niet ongedaan worden gemaakt.';

  @override
  String get conversationDeleted => 'Gesprek verwijderd';

  @override
  String get generatingLink => 'Link wordt gegenereerd…';

  @override
  String get editConversation => 'Gesprek bewerken';

  @override
  String get conversationLinkCopiedToClipboard => 'Gesprekslink gekopieerd naar klembord';

  @override
  String get conversationTranscriptCopiedToClipboard => 'Gesprekstranscript gekopieerd naar klembord';

  @override
  String get editConversationDialogTitle => 'Gesprek bewerken';

  @override
  String get changeTheConversationTitle => 'Gesprekstitel wijzigen';

  @override
  String get conversationTitle => 'Gesprekstitel';

  @override
  String get enterConversationTitle => 'Voer gesprekstitel in…';

  @override
  String get conversationTitleUpdatedSuccessfully => 'Gesprekstitel succesvol bijgewerkt';

  @override
  String get failedToUpdateConversationTitle => 'Kan gesprekstitel niet bijwerken';

  @override
  String get errorUpdatingConversationTitle => 'Fout bij bijwerken van gesprekstitel';

  @override
  String get settingUp => 'Instellen…';

  @override
  String get startYourFirstRecording => 'Start uw eerste opname';

  @override
  String get preparingSystemAudioCapture => 'Systeemaudio-opname voorbereiden';

  @override
  String get reconnecting => 'Opnieuw verbinden…';

  @override
  String get recordingActive => 'Opname actief';

  @override
  String get startRecording => 'Opname starten';

  @override
  String resumingInCountdown(String countdown) {
    return 'Hervatten over ${countdown}s…';
  }

  @override
  String get tapPlayToResume => 'Tik op afspelen om te hervatten';

  @override
  String get listeningForAudio => 'Luisteren naar audio…';

  @override
  String get preparingAudioCapture => 'Audio-opname voorbereiden';

  @override
  String get clickToBeginRecording => 'Klik om opname te starten';

  @override
  String get translated => 'vertaald';

  @override
  String get liveTranscript => 'Live transcriptie';

  @override
  String segmentsSingular(String count) {
    return '$count segment';
  }

  @override
  String segmentsPlural(String count) {
    return '$count segmenten';
  }

  @override
  String get paused => 'Gepauzeerd';

  @override
  String get initializing => 'Initialiseren…';

  @override
  String get recording => 'Opnemen';

  @override
  String microphoneChangedResumingIn(String countdown) {
    return 'Microfoon gewijzigd. Hervatten over ${countdown}s';
  }

  @override
  String get clickPlayToResumeOrStop => 'Klik op afspelen om te hervatten of stop om te voltooien';

  @override
  String get settingUpSystemAudioCapture => 'Systeemaudio-opname instellen';

  @override
  String get clickToBeginRecordingSystemAudio => 'Klik om systeemaudio-opname te starten';

  @override
  String get you => 'Jij';

  @override
  String speakerWithId(String speakerId) {
    return 'Spreker $speakerId';
  }

  @override
  String get translatedByOmi => 'vertaald door Omi';

  @override
  String get backToConversations => 'Terug naar gesprekken';

  @override
  String get systemAudio => 'Systeem';

  @override
  String get mic => 'Microfoon';

  @override
  String audioInputSetTo(String deviceName) {
    return 'Audio-ingang ingesteld op $deviceName';
  }

  @override
  String errorSwitchingAudioDevice(String error) {
    return 'Fout bij wisselen van audio-apparaat: $error';
  }

  @override
  String get selectAudioInput => 'Selecteer audio-ingang';

  @override
  String get loadingDevices => 'Apparaten laden…';

  @override
  String get settingsHeader => 'INSTELLINGEN';

  @override
  String get plansAndBilling => 'Plannen & Facturering';

  @override
  String get calendarIntegration => 'Agenda-integratie';

  @override
  String get dailySummary => 'Dagelijkse samenvatting';

  @override
  String get developer => 'Ontwikkelaar';

  @override
  String get about => 'Over';

  @override
  String get selectTime => 'Tijd selecteren';

  @override
  String get accountGroup => 'Account';

  @override
  String get signOutQuestion => 'Uitloggen?';

  @override
  String get signOutConfirmation =>
      'Je moet opnieuw inloggen om je gesprekken te zien. Je gekoppelde apparaat en app-voorkeuren blijven op deze telefoon.';

  @override
  String get customVocabularyHeader => 'AANGEPASTE WOORDENSCHAT';

  @override
  String get addWordsDescription => 'Voeg woorden toe die Omi moet herkennen tijdens transcriptie.';

  @override
  String get enterWordsHint => 'Voer woorden in (kommagescheiden)';

  @override
  String get dailySummaryHeader => 'DAGELIJKSE SAMENVATTING';

  @override
  String get dailySummaryTitle => 'Dagelijkse Samenvatting';

  @override
  String get dailySummaryDescription =>
      'Ontvang een gepersonaliseerde samenvatting van je dagelijkse gesprekken als melding.';

  @override
  String get deliveryTime => 'Bezorgtijd';

  @override
  String get subscription => 'Abonnement';

  @override
  String get viewPlansAndUsage => 'Bekijk Plannen & Gebruik';

  @override
  String get viewPlansDescription => 'Beheer je abonnement en bekijk gebruiksstatistieken';

  @override
  String get addOrChangePaymentMethod => 'Voeg toe of wijzig je betaalmethode';

  @override
  String get displayOptions => 'Weergaveopties';

  @override
  String get showMeetingsInMenuBar => 'Vergaderingen weergeven in menubalk';

  @override
  String get displayUpcomingMeetingsDescription => 'Aankomende vergaderingen weergeven in menubalk';

  @override
  String get showEventsWithoutParticipants => 'Evenementen zonder deelnemers weergeven';

  @override
  String get includePersonalEventsDescription => 'Persoonlijke evenementen zonder deelnemers opnemen';

  @override
  String get upcomingMeetings => 'Aankomende vergaderingen';

  @override
  String get checkingNext7Days => 'Controleren van de komende 7 dagen';

  @override
  String get shortcuts => 'Sneltoetsen';

  @override
  String get shortcutChangeInstruction => 'Klik op een sneltoets om deze te wijzigen. Druk op Escape om te annuleren.';

  @override
  String get importDataDescription => 'Gegevens importeren uit andere bronnen';

  @override
  String get exportConversationsDescription => 'Gesprekken exporteren naar JSON';

  @override
  String get exportingConversations => 'Gesprekken exporteren…';

  @override
  String get deleteKnowledgeGraphQuestion => 'Kennisgrafiek verwijderen?';

  @override
  String get connectOmiWithAI => 'Verbind Omi met AI-assistenten';

  @override
  String get noAPIKeys => 'Geen API-sleutels. Maak er een aan om te beginnen.';

  @override
  String get autoCreateWhenDetected => 'Automatisch aanmaken wanneer naam wordt gedetecteerd';

  @override
  String get trackPersonalGoals => 'Persoonlijke doelen volgen op de homepage';

  @override
  String get endpointURL => 'Eindpunt-URL';

  @override
  String get links => 'Links';

  @override
  String get discordMemberCount => 'Meer dan 8000 leden op Discord';

  @override
  String get userInformation => 'Gebruikersinformatie';

  @override
  String get capabilities => 'Mogelijkheden';

  @override
  String get previewScreenshots => 'Voorbeeld schermafbeeldingen';

  @override
  String get holdOnPreparingForm => 'Even geduld, we bereiden het formulier voor u voor';

  @override
  String get bySubmittingYouAgreeToOmi => 'Door in te dienen, gaat u akkoord met Omi ';

  @override
  String get termsAndPrivacyPolicy => 'Voorwaarden en Privacybeleid';

  @override
  String get helpsDiagnoseIssuesAutoDeletes =>
      'Helpt bij het diagnosticeren van problemen. Wordt na 3 dagen automatisch verwijderd.';

  @override
  String get manageYourApp => 'Beheer uw app';

  @override
  String get updatingYourApp => 'Uw app bijwerken';

  @override
  String get fetchingYourAppDetails => 'App-details ophalen';

  @override
  String get updateAppQuestion => 'App bijwerken?';

  @override
  String get updateAppConfirmation => 'De wijzigingen worden doorgevoerd na beoordeling door ons team.';

  @override
  String get updateApp => 'App bijwerken';

  @override
  String get createAndSubmitNewApp => 'Maak en dien een nieuwe app in';

  @override
  String appsCount(String count) {
    return 'Apps ($count)';
  }

  @override
  String privateAppsCount(String count) {
    return 'Privé-apps ($count)';
  }

  @override
  String publicAppsCount(String count) {
    return 'Openbare apps ($count)';
  }

  @override
  String get no => 'Nee';

  @override
  String get subscriptionCancelledSuccessfully =>
      'Abonnement succesvol geannuleerd. Het blijft actief tot het einde van de huidige factureringsperiode.';

  @override
  String get failedToCancelSubscription => 'Annuleren van abonnement mislukt. Probeer het opnieuw.';

  @override
  String get invalidPaymentUrl => 'Ongeldige betalings-URL';

  @override
  String get permissionsAndTriggers => 'Machtigingen & triggers';

  @override
  String get chatFeatures => 'Chat-functies';

  @override
  String get uninstall => 'Verwijderen';

  @override
  String get installs => 'INSTALLATIES';

  @override
  String get priceLabel => 'PRIJS';

  @override
  String get updatedLabel => 'BIJGEWERKT';

  @override
  String get createdLabel => 'AANGEMAAKT';

  @override
  String get featuredLabel => 'UITGELICHT';

  @override
  String get cancelSubscriptionQuestion => 'Abonnement annuleren?';

  @override
  String get cancelSubscriptionConfirmation => 'U behoudt toegang tot het einde van uw huidige factureringsperiode.';

  @override
  String get cancelSubscriptionButton => 'Abonnement annuleren';

  @override
  String get cancelling => 'Annuleren…';

  @override
  String get betaTesterMessage =>
      'U bent een bètatester voor deze app. Deze is nog niet openbaar. Deze wordt openbaar na goedkeuring.';

  @override
  String get appUnderReviewMessage =>
      'Uw app wordt beoordeeld en is alleen voor u zichtbaar. Deze wordt openbaar na goedkeuring.';

  @override
  String get appRejectedMessage => 'Uw app is afgewezen. Werk de gegevens bij en dien opnieuw in ter beoordeling.';

  @override
  String get invalidIntegrationUrl => 'Ongeldige integratie-URL';

  @override
  String get tapToComplete => 'Tik om te voltooien';

  @override
  String get invalidSetupInstructionsUrl => 'Ongeldige URL voor installatie-instructies';

  @override
  String get pushToTalk => 'Druk om te praten';

  @override
  String get summaryPrompt => 'Samenvattingsprompt';

  @override
  String get pleaseSelectARating => 'Selecteer een beoordeling';

  @override
  String get reviewAddedSuccessfully => 'Recensie succesvol toegevoegd 🚀';

  @override
  String get reviewUpdatedSuccessfully => 'Recensie succesvol bijgewerkt 🚀';

  @override
  String get failedToSubmitReview => 'Verzenden van recensie mislukt. Probeer het opnieuw.';

  @override
  String get addYourReview => 'Voeg uw beoordeling toe';

  @override
  String get editYourReview => 'Bewerk uw beoordeling';

  @override
  String get writeAReviewOptional => 'Schrijf een beoordeling (optioneel)';

  @override
  String get submitReview => 'Beoordeling verzenden';

  @override
  String get updateReview => 'Beoordeling bijwerken';

  @override
  String get yourReview => 'Uw beoordeling';

  @override
  String get anonymousUser => 'Anonieme gebruiker';

  @override
  String get issueActivatingApp => 'Er is een probleem opgetreden bij het activeren van deze app. Probeer het opnieuw.';

  @override
  String get dataAccessNoticeDescription =>
      'Deze app krijgt toegang tot je gegevens. Omi AI is niet verantwoordelijk voor hoe je gegevens worden gebruikt, gewijzigd of verwijderd door deze app';

  @override
  String get copyUrl => 'URL kopiëren';

  @override
  String get txtFormat => 'TXT';

  @override
  String get pdfFormat => 'PDF';

  @override
  String get weekdayMon => 'Ma';

  @override
  String get weekdayTue => 'Di';

  @override
  String get weekdayWed => 'Wo';

  @override
  String get weekdayThu => 'Do';

  @override
  String get weekdayFri => 'Vr';

  @override
  String get weekdaySat => 'Za';

  @override
  String get weekdaySun => 'Zo';

  @override
  String serviceIntegrationComingSoon(String serviceName) {
    return '$serviceName-integratie binnenkort beschikbaar';
  }

  @override
  String alreadyExportedTo(String platform) {
    return 'Al geëxporteerd naar $platform';
  }

  @override
  String get anotherPlatform => 'een ander platform';

  @override
  String pleaseAuthenticateWithService(String serviceName) {
    return 'Authenticeer a.u.b. met $serviceName in Instellingen > Taakintegraties';
  }

  @override
  String addingToService(String serviceName) {
    return 'Toevoegen aan $serviceName…';
  }

  @override
  String addedToService(String serviceName) {
    return 'Toegevoegd aan $serviceName';
  }

  @override
  String failedToAddToService(String serviceName) {
    return 'Toevoegen aan $serviceName mislukt';
  }

  @override
  String get permissionDeniedForAppleReminders => 'Toestemming geweigerd voor Apple Herinneringen';

  @override
  String failedToCreateApiKey(String error) {
    return 'Kan provider API-sleutel niet maken: $error';
  }

  @override
  String get createAKey => 'Sleutel maken';

  @override
  String get apiKeyRevokedSuccessfully => 'API-sleutel succesvol ingetrokken';

  @override
  String failedToRevokeApiKey(String error) {
    return 'Kan API-sleutel niet intrekken: $error';
  }

  @override
  String get omiApiKeys => 'Omi API-sleutels';

  @override
  String get apiKeysDescription =>
      'API-sleutels worden gebruikt voor authenticatie wanneer uw app communiceert met de Omi-server. Ze stellen uw applicatie in staat om herinneringen te maken en veilig toegang te krijgen tot andere Omi-services.';

  @override
  String get aboutOmiApiKeys => 'Over Omi API-sleutels';

  @override
  String get yourNewKey => 'Uw nieuwe sleutel:';

  @override
  String get copyToClipboard => 'Kopiëren naar klembord';

  @override
  String get pleaseCopyKeyNow => 'Kopieer het nu en schrijf het ergens veilig op. ';

  @override
  String get willNotSeeAgain => 'U zult het niet meer kunnen zien.';

  @override
  String get revokeKey => 'Sleutel intrekken';

  @override
  String get revokeApiKeyQuestion => 'API-sleutel intrekken?';

  @override
  String get revokeApiKeyWarning =>
      'Apps die deze sleutel gebruiken, verliezen toegang tot de API. Dit kan niet ongedaan worden gemaakt.';

  @override
  String get revoke => 'Intrekken';

  @override
  String get whatWouldYouLikeToCreate => 'Wat wilt u maken?';

  @override
  String get createAnApp => 'Een app maken';

  @override
  String get itemApp => 'App';

  @override
  String keepItemPublic(String item) {
    return '$item openbaar houden';
  }

  @override
  String makeItemPublicQuestion(String item) {
    return '$item openbaar maken?';
  }

  @override
  String makeItemPrivateQuestion(String item) {
    return '$item privé maken?';
  }

  @override
  String makeItemPublicExplanation(String item) {
    return 'Als u $item openbaar maakt, kan het door iedereen worden gebruikt';
  }

  @override
  String makeItemPrivateExplanation(String item) {
    return 'Als u $item nu privé maakt, werkt het voor niemand meer en is het alleen voor u zichtbaar';
  }

  @override
  String get manageApp => 'App beheren';

  @override
  String deleteItemTitle(String item) {
    return '$item verwijderen';
  }

  @override
  String deleteItemQuestion(String item) {
    return '$item verwijderen?';
  }

  @override
  String deleteItemConfirmation(String item) {
    return '$item wordt verwijderd. Dit kan niet ongedaan worden gemaakt.';
  }

  @override
  String get revokeKeyQuestion => 'Sleutel intrekken?';

  @override
  String revokeKeyConfirmation(String keyName) {
    return 'Alles wat \"$keyName\" gebruikt, verliest toegang. Dit kan niet ongedaan worden gemaakt.';
  }

  @override
  String get createNewKey => 'Nieuwe sleutel maken';

  @override
  String get keyNameHint => 'bijv. Claude Desktop';

  @override
  String get pleaseEnterAName => 'Voer een naam in.';

  @override
  String failedToCreateKeyWithError(String error) {
    return 'Sleutel maken mislukt: $error';
  }

  @override
  String get failedToCreateKeyTryAgain => 'Sleutel maken mislukt. Probeer het opnieuw.';

  @override
  String get keyCreated => 'Sleutel aangemaakt';

  @override
  String get keyCreatedMessage => 'Uw nieuwe sleutel is aangemaakt. Kopieer deze nu. U kunt deze niet meer zien.';

  @override
  String get keyWord => 'Sleutel';

  @override
  String get externalAppAccess => 'Externe app-toegang';

  @override
  String get externalAppAccessDescription =>
      'De volgende geïnstalleerde apps hebben externe integraties en kunnen toegang krijgen tot uw gegevens, zoals gesprekken en herinneringen.';

  @override
  String get noExternalAppsHaveAccess => 'Geen externe apps hebben toegang tot uw gegevens.';

  @override
  String get maximumSecurityE2ee => 'Maximale beveiliging (E2EE)';

  @override
  String get importantTradeoffs => 'Belangrijke afwegingen:';

  @override
  String get e2eeTradeoff1 => '• Sommige functies zoals externe app-integraties kunnen worden uitgeschakeld.';

  @override
  String get e2eeTradeoff2 => '• Als u uw wachtwoord verliest, kunnen uw gegevens niet worden hersteld.';

  @override
  String get featureComingSoon => 'Deze functie komt binnenkort!';

  @override
  String get migrationInProgressMessage =>
      'Migratie bezig. U kunt het beveiligingsniveau niet wijzigen totdat deze is voltooid.';

  @override
  String get migrationFailed => 'Migratie mislukt';

  @override
  String migratingFromTo(String source, String target) {
    return 'Migreren van $source naar $target';
  }

  @override
  String objectsCount(String processed, String total) {
    return '$processed / $total objecten';
  }

  @override
  String get secureEncryption => 'Veilige versleuteling';

  @override
  String get endToEndEncryption => 'End-to-end-encryptie';

  @override
  String get dataAlwaysEncrypted =>
      'Ongeacht het niveau zijn uw gegevens altijd versleuteld in rust en tijdens overdracht.';

  @override
  String get readOnlyScope => 'Alleen lezen';

  @override
  String get fullAccessScope => 'Volledige toegang';

  @override
  String get readScope => 'Lezen';

  @override
  String get writeScope => 'Schrijven';

  @override
  String get apiKeyCreated => 'API-sleutel aangemaakt!';

  @override
  String get saveKeyWarning => 'Sla deze sleutel nu op! U kunt hem niet meer zien.';

  @override
  String get yourApiKey => 'UW API-SLEUTEL';

  @override
  String get tapToCopy => 'Tik om te kopiëren';

  @override
  String get copyKey => 'Sleutel kopiëren';

  @override
  String get createApiKey => 'API-sleutel maken';

  @override
  String get accessDataProgrammatically => 'Toegang tot uw gegevens via programmering';

  @override
  String get keyNameLabel => 'SLEUTELNAAM';

  @override
  String get keyNamePlaceholder => 'bijv., Mijn app-integratie';

  @override
  String get permissionsLabel => 'MACHTIGINGEN';

  @override
  String get permissionsInfoNote => 'R = Lezen, W = Schrijven. Standaard alleen lezen als niets is geselecteerd.';

  @override
  String get developerApi => 'Ontwikkelaar-API';

  @override
  String get createAKeyToGetStarted => 'Maak een sleutel om te beginnen';

  @override
  String errorWithMessage(String error) {
    return 'Fout: $error';
  }

  @override
  String get omiTraining => 'Omi Training';

  @override
  String get trainingDataProgram => 'Trainingsdataprogramma';

  @override
  String get getOmiUnlimitedFree =>
      'Krijg Omi Pro gratis door uw gegevens bij te dragen voor het trainen van AI-modellen.';

  @override
  String get trainingDataBullets =>
      '• Je gegevens helpen AI-modellen verbeteren\n• Alleen niet-gevoelige gegevens worden gedeeld';

  @override
  String get learnMoreAtOmiTraining => 'Meer informatie op omi.me/training';

  @override
  String get agreeToContributeData => 'Ik begrijp en ga akkoord met het bijdragen van mijn gegevens voor AI-training';

  @override
  String get submitRequest => 'Verzoek indienen';

  @override
  String get thankYouRequestUnderReview =>
      'Bedankt! Uw verzoek wordt beoordeeld. We laten u weten wanneer het is goedgekeurd.';

  @override
  String planRemainsActiveUntil(String date) {
    return 'Uw plan blijft actief tot $date. Daarna verliest u de toegang tot uw onbeperkte functies.';
  }

  @override
  String get confirmCancellation => 'Annulering bevestigen';

  @override
  String get keepMyPlan => 'Mijn plan behouden';

  @override
  String get subscriptionSetToCancel => 'Uw abonnement wordt aan het einde van de periode geannuleerd.';

  @override
  String get switchedToOnDevice => 'Overgeschakeld naar transcriptie op apparaat';

  @override
  String get couldNotSwitchToFreePlan => 'Kon niet overschakelen naar gratis abonnement. Probeer het opnieuw.';

  @override
  String get couldNotLoadPlans => 'Kon beschikbare abonnementen niet laden. Probeer het opnieuw.';

  @override
  String get selectedPlanNotAvailable => 'Geselecteerd abonnement is niet beschikbaar. Probeer het opnieuw.';

  @override
  String get upgradeToAnnualPlan => 'Upgraden naar jaarabonnement';

  @override
  String get importantBillingInfo => 'Belangrijke factureringsinformatie:';

  @override
  String get monthlyPlanContinues => 'Uw huidige maandabonnement loopt door tot het einde van uw factureringsperiode';

  @override
  String get paymentMethodCharged =>
      'Uw bestaande betaalmethode wordt automatisch belast wanneer uw maandabonnement eindigt';

  @override
  String get annualSubscriptionStarts => 'Uw 12-maanden jaarabonnement start automatisch na de betaling';

  @override
  String get thirteenMonthsCoverage => 'U krijgt in totaal 13 maanden dekking (huidige maand + 12 maanden jaarlijks)';

  @override
  String get confirmUpgrade => 'Upgrade bevestigen';

  @override
  String get confirmPlanChange => 'Planwijziging bevestigen';

  @override
  String get confirmAndProceed => 'Bevestigen en doorgaan';

  @override
  String get upgradeScheduled => 'Upgrade gepland';

  @override
  String get changePlan => 'Plan wijzigen';

  @override
  String get upgradeAlreadyScheduled => 'Uw upgrade naar het jaarabonnement is al gepland';

  @override
  String get youAreOnUnlimitedPlan => 'U bent op het Unlimited-abonnement.';

  @override
  String planEndedOn(String date) {
    return 'Uw plan eindigde op $date.\nAbonneer nu opnieuw - u wordt direct belast voor een nieuwe factureringsperiode.';
  }

  @override
  String yourPlanEndsOn(String plan, String date) {
    return 'Je $plan-abonnement eindigt op $date.';
  }

  @override
  String resubscribeNowNoChargeUntil(String date) {
    return 'Abonneer nu opnieuw om uw voordelen te behouden - geen kosten tot $date.';
  }

  @override
  String planSetToCancelOn(String date) {
    return 'Uw plan wordt geannuleerd op $date.\nAbonneer nu opnieuw om uw voordelen te behouden - geen kosten tot $date.';
  }

  @override
  String get annualPlanStartsAutomatically => 'Uw jaarabonnement start automatisch wanneer uw maandabonnement eindigt.';

  @override
  String yourPlanWillRenewOn(String plan, String date) {
    return 'Je $plan-abonnement wordt verlengd op $date.';
  }

  @override
  String planRenewsOn(String date) {
    return 'Uw plan wordt verlengd op $date.';
  }

  @override
  String get unlimitedConversations => 'Onbeperkte gesprekken';

  @override
  String get askOmiAnything => 'Vraag Omi alles over uw leven';

  @override
  String get unlockOmiInfiniteMemory => 'Onbeperkte herinneringen';

  @override
  String get youreOnAnnualPlan => 'U bent op het jaarabonnement';

  @override
  String get alreadyBestValuePlan => 'U heeft al het beste abonnement qua waarde. Geen wijzigingen nodig.';

  @override
  String get unableToLoadPlans => 'Kan plannen niet laden';

  @override
  String get checkConnectionTryAgain => 'Controleer je verbinding en probeer het opnieuw.';

  @override
  String get useFreePlan => 'Gratis abonnement gebruiken';

  @override
  String get continueText => 'Doorgaan';

  @override
  String get checkoutExistingSubscription =>
      'Je hebt al een abonnement. Beheer je huidige abonnement in plaats van een nieuw te starten.';

  @override
  String get resubscribeFirstToChangePlans => 'Abonneer je eerst opnieuw om van abonnement te wisselen.';

  @override
  String get resubscribe => 'Opnieuw abonneren';

  @override
  String get couldNotOpenPaymentSettings => 'Kon betalingsinstellingen niet openen. Probeer het opnieuw.';

  @override
  String get managePaymentMethod => 'Betalingsmethode beheren';

  @override
  String get cancelSubscription => 'Abonnement opzeggen';

  @override
  String endsOnDate(String date) {
    return 'Eindigt op $date';
  }

  @override
  String get active => 'Actief';

  @override
  String get freePlan => 'Gratis abonnement';

  @override
  String get configure => 'Configureren';

  @override
  String get privacyInformation => 'Privacyinformatie';

  @override
  String get yourPrivacyMattersToUs => 'Uw privacy is belangrijk voor ons';

  @override
  String get whatWeTrack => 'Wat we bijhouden';

  @override
  String get anonymityAndPrivacy => 'Anonimiteit en privacy';

  @override
  String get optInAndOptOutOptions => 'Opt-in en opt-out opties';

  @override
  String get ourCommitment => 'Onze toezegging';

  @override
  String get password => 'Wachtwoord';

  @override
  String get saveCredentials => 'Inloggegevens opslaan';

  @override
  String get clearCredentials => 'Inloggegevens wissen';

  @override
  String summaryGeneratedForDate(String date) {
    return 'Samenvatting gegenereerd voor $date';
  }

  @override
  String get failedToGenerateSummaryCheckConversations =>
      'Kon samenvatting niet genereren. Zorg ervoor dat u gesprekken heeft voor die dag.';

  @override
  String get summaryNotFound => 'Samenvatting niet gevonden';

  @override
  String get yourDaysJourney => 'Uw dagreis';

  @override
  String get highlights => 'Hoogtepunten';

  @override
  String get unresolvedQuestions => 'Onopgeloste vragen';

  @override
  String get decisions => 'Beslissingen';

  @override
  String get learnings => 'Inzichten';

  @override
  String get autoDeletesAfterThreeDays => 'Automatisch verwijderd na 3 dagen.';

  @override
  String get knowledgeGraphDeletedSuccessfully => 'Kennisgrafiek succesvol verwijderd';

  @override
  String get exportStartedMayTakeFewSeconds => 'Export gestart. Dit kan enkele seconden duren…';

  @override
  String get configureDailySummaryDigest => 'Configureer je dagelijkse takenoverzicht';

  @override
  String accessesDataTypes(String dataTypes) {
    return 'Toegang tot $dataTypes';
  }

  @override
  String triggeredByType(String triggerType) {
    return 'getriggerd door $triggerType';
  }

  @override
  String accessesAndTriggeredBy(String accessDescription, String triggerDescription) {
    return '$accessDescription en is $triggerDescription.';
  }

  @override
  String isTriggeredBy(String triggerDescription) {
    return 'Wordt $triggerDescription geactiveerd.';
  }

  @override
  String get noSpecificDataAccessConfigured => 'Geen specifieke gegevenstoegang geconfigureerd.';

  @override
  String get minutes => 'minuten';

  @override
  String get omiHas => 'Omi heeft:';

  @override
  String get premiumMinutesUsed => 'Premium minuten gebruikt.';

  @override
  String get setupOnDevice => 'Instellen op apparaat';

  @override
  String get forUnlimitedFreeTranscription => 'voor onbeperkte gratis transcriptie.';

  @override
  String premiumMinsLeft(int count) {
    return '$count premium minuten over.';
  }

  @override
  String get alwaysAvailable => 'altijd beschikbaar.';

  @override
  String get importHistory => 'Importgeschiedenis';

  @override
  String get noImportsYet => 'Nog geen imports';

  @override
  String get selectZipFileToImport => 'Selecteer het .zip-bestand om te importeren!';

  @override
  String get otherDevicesComingSoon => 'Andere apparaten binnenkort';

  @override
  String get deleteAllLimitlessConversations => 'Alle Limitless-gesprekken verwijderen?';

  @override
  String get deleteAllLimitlessWarning =>
      'Alle gesprekken die uit Limitless zijn geïmporteerd, worden verwijderd. Dit kan niet ongedaan worden gemaakt.';

  @override
  String deletedLimitlessConversations(int count) {
    return '$count Limitless-gesprekken verwijderd';
  }

  @override
  String get failedToDeleteConversations => 'Gesprekken verwijderen mislukt';

  @override
  String get deleteImportedData => 'Geïmporteerde gegevens verwijderen';

  @override
  String get statusPending => 'In behandeling';

  @override
  String get statusProcessing => 'Verwerken';

  @override
  String get statusCompleted => 'Voltooid';

  @override
  String get statusFailed => 'Mislukt';

  @override
  String nConversations(int count) {
    return '$count gesprekken';
  }

  @override
  String get pleaseEnterName => 'Voer een naam in';

  @override
  String get nameMustBeBetweenCharacters => 'Naam moet tussen 2 en 40 tekens zijn';

  @override
  String get deleteSampleQuestion => 'Voorbeeld verwijderen?';

  @override
  String deleteSampleConfirmation(String name) {
    return 'De stemsample van $name wordt verwijderd. Dit kan niet ongedaan worden gemaakt.';
  }

  @override
  String get confirmDeletion => 'Verwijdering bevestigen';

  @override
  String deletePersonConfirmation(String name) {
    return 'Hiermee worden de stemsamples van $name verwijderd. Dit kan niet ongedaan worden gemaakt. De uitspraken in eerdere gesprekken worden naamloze sprekers.';
  }

  @override
  String get howItWorksTitle => 'Hoe werkt het?';

  @override
  String get tapToDelete => 'Tik om te verwijderen';

  @override
  String get newTag => 'NIEUW';

  @override
  String get needHelpChatWithUs => 'Hulp nodig? Chat met ons';

  @override
  String get localStorageEnabled => 'Lokale opslag ingeschakeld';

  @override
  String get localStorageDisabled => 'Lokale opslag uitgeschakeld';

  @override
  String failedToUpdateSettings(String error) {
    return 'Instellingen bijwerken mislukt: $error';
  }

  @override
  String get privacyNotice => 'Privacyverklaring';

  @override
  String get recordingsMayCaptureOthers =>
      'Opnames kunnen de stemmen van anderen vastleggen. Zorg ervoor dat u toestemming hebt van alle deelnemers voordat u inschakelt.';

  @override
  String get enable => 'Inschakelen';

  @override
  String get storeAudioOnPhone => 'Audio op telefoon bewaren';

  @override
  String get on => 'Aan';

  @override
  String get storeAudioDescription =>
      'Recente gesprekken worden meteen vanaf je telefoon afgespeeld. Omi bewaart de opnamen van de afgelopen 7 dagen, tot 2 GB, en bewaart audio die nog niet is geüpload altijd. Kies ‘Altijd’ om alles te bewaren.';

  @override
  String get cloudStorageEnabled => 'Cloudopslag ingeschakeld';

  @override
  String get cloudStorageDisabled => 'Cloudopslag uitgeschakeld';

  @override
  String get enableCloudStorage => 'Cloudopslag inschakelen';

  @override
  String get storeAudioOnCloud => 'Audio opslaan in de cloud';

  @override
  String get cloudStorageDialogMessage =>
      'Uw realtime opnames worden opgeslagen in privé cloudopslag terwijl u spreekt.';

  @override
  String get storeAudioCloudDescription => 'Uploadt je opnames terwijl je spreekt, zodat je ze later kunt afspelen.';

  @override
  String get downloadingFirmware => 'Firmware downloaden';

  @override
  String get installingFirmware => 'Firmware installeren';

  @override
  String get firmwareUpdateWarning =>
      'Sluit de app niet en schakel het apparaat niet uit. Dit kan uw apparaat beschadigen.';

  @override
  String get firmwareUpdated => 'Firmware bijgewerkt';

  @override
  String restartDeviceToComplete(Object deviceName) {
    return 'Start uw $deviceName opnieuw op om de update te voltooien.';
  }

  @override
  String get yourDeviceIsUpToDate => 'Uw apparaat is up-to-date';

  @override
  String get currentVersion => 'Huidige versie';

  @override
  String get latestVersion => 'Nieuwste versie';

  @override
  String get whatsNew => 'Wat is nieuw';

  @override
  String get installUpdate => 'Update installeren';

  @override
  String get updateNow => 'Nu bijwerken';

  @override
  String get updateGuide => 'Update-handleiding';

  @override
  String get checkingForUpdates => 'Controleren op updates';

  @override
  String get checkingFirmwareVersion => 'Firmware-versie controleren…';

  @override
  String get firmwareUpdate => 'Firmware-update';

  @override
  String get payments => 'Betalingen';

  @override
  String get connectPaymentMethodInfo =>
      'Verbind hieronder een betaalmethode om uitbetalingen voor uw apps te ontvangen.';

  @override
  String get selectedPaymentMethod => 'Geselecteerde betaalmethode';

  @override
  String get availablePaymentMethods => 'Beschikbare betaalmethoden';

  @override
  String get activeStatus => 'Actief';

  @override
  String get connectedStatus => 'Verbonden';

  @override
  String get notConnectedStatus => 'Niet verbonden';

  @override
  String get setActive => 'Instellen als actief';

  @override
  String get getPaidThroughStripe => 'Ontvang betalingen voor uw app-verkopen via Stripe';

  @override
  String get monthlyPayouts => 'Maandelijkse uitbetalingen';

  @override
  String get monthlyPayoutsDescription =>
      'Ontvang maandelijkse betalingen rechtstreeks op uw rekening wanneer u \$10 aan inkomsten bereikt';

  @override
  String get secureAndReliable => 'Veilig en betrouwbaar';

  @override
  String get stripeSecureDescription => 'Stripe zorgt voor veilige en tijdige overdrachten van uw app-inkomsten';

  @override
  String get selectYourCountry => 'Selecteer uw land';

  @override
  String get countrySelectionPermanent => 'Uw landselectie is permanent en kan later niet worden gewijzigd.';

  @override
  String get byClickingConnectNow => 'Door op \"Nu verbinden\" te klikken gaat u akkoord met';

  @override
  String get stripeConnectedAccountAgreement => 'Stripe Connected Account-overeenkomst';

  @override
  String get errorConnectingToStripe => 'Fout bij verbinden met Stripe! Probeer het later opnieuw.';

  @override
  String get connectingYourStripeAccount => 'Uw Stripe-account verbinden';

  @override
  String get stripeOnboardingInstructions =>
      'Voltooi het Stripe-onboardingproces in uw browser. Deze pagina wordt automatisch bijgewerkt zodra het proces is voltooid.';

  @override
  String get failedTryAgain => 'Mislukt? Probeer opnieuw';

  @override
  String get illDoItLater => 'Ik doe het later';

  @override
  String get successfullyConnected => 'Succesvol verbonden!';

  @override
  String get stripeReadyForPayments =>
      'Uw Stripe-account is nu klaar om betalingen te ontvangen. U kunt direct beginnen met verdienen aan uw app-verkopen.';

  @override
  String get updateStripeDetails => 'Stripe-gegevens bijwerken';

  @override
  String get errorUpdatingStripeDetails => 'Fout bij het bijwerken van Stripe-gegevens! Probeer het later opnieuw.';

  @override
  String get updatePayPal => 'PayPal bijwerken';

  @override
  String get setUpPayPal => 'PayPal instellen';

  @override
  String get updatePayPalAccountDetails => 'Werk uw PayPal-accountgegevens bij';

  @override
  String get connectPayPalToReceivePayments => 'Verbind uw PayPal-account om betalingen voor uw apps te ontvangen';

  @override
  String get paypalEmail => 'PayPal-e-mail';

  @override
  String get paypalMeLink => 'PayPal.me-link';

  @override
  String get stripeRecommendation =>
      'Als Stripe beschikbaar is in uw land, raden we het ten zeerste aan voor snellere en gemakkelijkere uitbetalingen.';

  @override
  String get updatePayPalDetails => 'PayPal-gegevens bijwerken';

  @override
  String get savePayPalDetails => 'PayPal-gegevens opslaan';

  @override
  String get pleaseEnterPayPalEmail => 'Voer uw PayPal-e-mailadres in';

  @override
  String get pleaseEnterPayPalMeLink => 'Voer uw PayPal.me-link in';

  @override
  String get doNotIncludeHttpInLink => 'Neem geen http, https of www op in de link';

  @override
  String get pleaseEnterValidPayPalMeLink => 'Voer een geldige PayPal.me-link in';

  @override
  String get pleaseEnterValidEmail => 'Voer een geldig e-mailadres in';

  @override
  String get syncingYourRecordings => 'Je opnames synchroniseren';

  @override
  String get syncYourRecordings => 'Synchroniseer je opnames';

  @override
  String get syncNow => 'Nu synchroniseren';

  @override
  String get error => 'Fout';

  @override
  String get speechSamples => 'Spraakvoorbeelden';

  @override
  String additionalSampleIndex(String index) {
    return 'Extra voorbeeld $index';
  }

  @override
  String durationSeconds(String seconds) {
    return 'Duur: $seconds seconden';
  }

  @override
  String get additionalSpeechSampleRemoved => 'Extra spraakvoorbeeld verwijderd';

  @override
  String get consentDataMessage =>
      'Door verder te gaan worden uw gesprekken, opnames en persoonlijke informatie veilig opgeslagen op onze servers. Uw audio-opnames en transcripties worden verwerkt door AI-diensten van derden (waaronder Deepgram voor transcriptie en OpenAI voor analyse) om u AI-gestuurde inzichten te bieden en alle app-functies mogelijk te maken.';

  @override
  String get tasksEmptyStateMessage => 'Begin een gesprek om een taak aan te maken.';

  @override
  String get clearChatAction => 'Chat wissen';

  @override
  String get enableApps => 'Apps inschakelen';

  @override
  String get omiAppName => 'Omi';

  @override
  String get showMore => 'toon meer ↓';

  @override
  String get showLess => 'toon minder ↑';

  @override
  String get loadingYourRecording => 'Uw opname laden…';

  @override
  String get photoDiscardedMessage => 'Deze foto is verwijderd omdat deze niet significant was.';

  @override
  String get analyzing => 'Analyseren…';

  @override
  String get searchCountries => 'Landen zoeken...';

  @override
  String get checkingAppleWatch => 'Apple Watch controleren…';

  @override
  String get installOmiOnAppleWatch => 'Installeer Omi op je\nApple Watch';

  @override
  String get installOmiOnAppleWatchDescription =>
      'Om je Apple Watch met Omi te gebruiken, moet je eerst de Omi-app op je horloge installeren.';

  @override
  String get openOmiOnAppleWatch => 'Open Omi op je\nApple Watch';

  @override
  String get openOmiOnAppleWatchDescription =>
      'De Omi-app is geïnstalleerd op je Apple Watch. Open deze en tik op Start om te beginnen.';

  @override
  String get openWatchApp => 'Watch-app openen';

  @override
  String get iveInstalledAndOpenedTheApp => 'Ik heb de app geïnstalleerd en geopend';

  @override
  String get unableToOpenWatchApp =>
      'Open de Watch-app op je iPhone. Zoek Omi onder \'Beschikbare apps\' en tik op \'Installeren\'.';

  @override
  String get appleWatchConnectedSuccessfully => 'Apple Watch succesvol verbonden!';

  @override
  String get appleWatchNotReachable =>
      'We konden geen verbinding maken met je Apple Watch. Open Omi op je horloge en probeer het opnieuw.';

  @override
  String errorCheckingConnection(String error) {
    return 'Fout bij controleren verbinding: $error';
  }

  @override
  String get muted => 'Gedempt';

  @override
  String get processNow => 'Nu verwerken';

  @override
  String get finishedConversation => 'Gesprek beëindigd?';

  @override
  String get stopRecordingConfirmation => 'Opname stoppen en het gesprek nu samenvatten?';

  @override
  String get conversationEndsManually => 'Het gesprek eindigt alleen handmatig.';

  @override
  String conversationSummarizedAfterMinutes(int minutes, String suffix) {
    return 'Het gesprek wordt samengevat na $minutes minuut$suffix stilte.';
  }

  @override
  String get dontAskAgain => 'Niet opnieuw vragen';

  @override
  String get waitingForTranscriptOrPhotos => 'Wachten op transcriptie of foto\'s…';

  @override
  String get noSummaryYet => 'Nog geen samenvatting';

  @override
  String hints(String text) {
    return 'Tips: $text';
  }

  @override
  String get testConversationPrompt => 'Test een gespreks-prompt';

  @override
  String get prompt => 'Prompt';

  @override
  String get result => 'Resultaat:';

  @override
  String get compareTranscripts => 'Transcripties vergelijken';

  @override
  String get notHelpful => 'Niet nuttig';

  @override
  String get exportTasksWithOneTap => 'Exporteer taken met één tik!';

  @override
  String get inProgress => 'Bezig';

  @override
  String get photos => 'Foto\'s';

  @override
  String get rawData => 'Ruwe gegevens';

  @override
  String get content => 'Inhoud';

  @override
  String get noSummary => 'Geen samenvatting';

  @override
  String get updateOmiFirmware => 'Omi-firmware bijwerken';

  @override
  String get anErrorOccurredTryAgain => 'Er is een fout opgetreden. Probeer het opnieuw.';

  @override
  String get welcomeBackSimple => 'Welkom terug';

  @override
  String get addVocabularyDescription => 'Voeg woorden toe die Omi moet herkennen tijdens transcriptie.';

  @override
  String get enterWordsCommaSeparated => 'Voer woorden in (gescheiden door komma)';

  @override
  String get whenToReceiveDailySummary => 'Wanneer je dagelijkse samenvatting ontvangen';

  @override
  String get checkingNextSevenDays => 'De komende 7 dagen controleren';

  @override
  String failedToDeleteError(String error) {
    return 'Verwijderen mislukt: $error';
  }

  @override
  String get developerApiKeys => 'Ontwikkelaar API-sleutels';

  @override
  String get noApiKeysCreateOne => 'Geen API-sleutels. Maak er een aan om te beginnen.';

  @override
  String get commandRequired => '⌘ vereist';

  @override
  String get spaceKey => 'Spatie';

  @override
  String loadMoreRemaining(String count) {
    return 'Meer laden ($count over)';
  }

  @override
  String wrappedTopPercentUser(String percentile) {
    return 'Top $percentile% gebruiker';
  }

  @override
  String get wrappedMinutes => 'minuten';

  @override
  String get wrappedConversations => 'gesprekken';

  @override
  String get wrappedDaysActive => 'actieve dagen';

  @override
  String get wrappedYouTalkedAbout => 'Je sprak over';

  @override
  String get wrappedActionItems => 'Taken';

  @override
  String get wrappedTasksCreated => 'aangemaakte taken';

  @override
  String get wrappedCompleted => 'voltooid';

  @override
  String wrappedCompletionRate(String rate) {
    return '$rate% voltooiingspercentage';
  }

  @override
  String get wrappedYourTopDays => 'Je beste dagen';

  @override
  String get wrappedBestMoments => 'Beste momenten';

  @override
  String get wrappedMyBuddies => 'Mijn vrienden';

  @override
  String get wrappedCouldntStopTalkingAbout => 'Kon niet stoppen met praten over';

  @override
  String get wrappedShow => 'SERIE';

  @override
  String get wrappedMovie => 'FILM';

  @override
  String get wrappedBook => 'BOEK';

  @override
  String get wrappedCelebrity => 'BEROEMDHEID';

  @override
  String get wrappedFood => 'ETEN';

  @override
  String get wrappedMovieRecs => 'Filmaanbevelingen voor vrienden';

  @override
  String get wrappedBiggest => 'Grootste';

  @override
  String get wrappedStruggle => 'Uitdaging';

  @override
  String get wrappedButYouPushedThrough => 'Maar je hebt het gehaald 💪';

  @override
  String get wrappedWin => 'Overwinning';

  @override
  String get wrappedYouDidIt => 'Je hebt het gedaan! 🎉';

  @override
  String get wrappedTopPhrases => 'Top 5 zinnen';

  @override
  String get wrappedMins => 'min';

  @override
  String get wrappedConvos => 'gesprekken';

  @override
  String get wrappedDays => 'dagen';

  @override
  String get wrappedMyBuddiesLabel => 'MIJN VRIENDEN';

  @override
  String get wrappedObsessionsLabel => 'OBSESSIES';

  @override
  String get wrappedStruggleLabel => 'UITDAGING';

  @override
  String get wrappedWinLabel => 'OVERWINNING';

  @override
  String get wrappedTopPhrasesLabel => 'TOP ZINNEN';

  @override
  String get wrappedLetsHitRewind => 'Laten we terugspoelen naar je';

  @override
  String get wrappedGenerateMyWrapped => 'Genereer mijn Wrapped';

  @override
  String get wrappedProcessingDefault => 'Verwerken…';

  @override
  String get wrappedCreatingYourStory => 'Je 2025\nverhaal maken…';

  @override
  String get wrappedSomethingWentWrong => 'Er ging iets\nmis';

  @override
  String get wrappedAnErrorOccurred => 'Er is een fout opgetreden';

  @override
  String get wrappedTryAgain => 'Opnieuw proberen';

  @override
  String get wrappedNoDataAvailable => 'Geen gegevens beschikbaar';

  @override
  String get wrappedOmiLifeRecap => 'Omi levenssamenvatting';

  @override
  String get wrappedSwipeUpToBegin => 'Veeg omhoog om te beginnen';

  @override
  String get wrappedShareText => 'Mijn 2025, onthouden door Omi ✨ omi.me/wrapped';

  @override
  String get wrappedFailedToShare => 'Delen mislukt. Probeer het opnieuw.';

  @override
  String get wrappedFailedToStartGeneration => 'Starten van generatie mislukt. Probeer het opnieuw.';

  @override
  String get wrappedStarting => 'Starten…';

  @override
  String get wrappedShare => 'Delen';

  @override
  String get wrappedShareYourWrapped => 'Deel je Wrapped';

  @override
  String get wrappedMy2025 => 'Mijn 2025';

  @override
  String get wrappedRememberedByOmi => 'onthouden door Omi';

  @override
  String get wrappedMostFunDay => 'Leukste';

  @override
  String get wrappedMostProductiveDay => 'Meest productief';

  @override
  String get wrappedMostIntenseDay => 'Meest intens';

  @override
  String get wrappedFunniestMoment => 'Grappigste';

  @override
  String get wrappedMostCringeMoment => 'Meest gênant';

  @override
  String get wrappedMinutesLabel => 'minuten';

  @override
  String get wrappedConversationsLabel => 'gesprekken';

  @override
  String get wrappedDaysActiveLabel => 'actieve dagen';

  @override
  String get wrappedTasksGenerated => 'taken gegenereerd';

  @override
  String get wrappedTasksCompleted => 'taken voltooid';

  @override
  String get wrappedTopFivePhrases => 'Top 5 zinnen';

  @override
  String get wrappedAGreatDay => 'Een geweldige dag';

  @override
  String get wrappedGettingItDone => 'Het gedaan krijgen';

  @override
  String get wrappedAChallenge => 'Een uitdaging';

  @override
  String get wrappedAHilariousMoment => 'Een hilarisch moment';

  @override
  String get wrappedThatAwkwardMoment => 'Dat ongemakkelijke moment';

  @override
  String get wrappedYouHadFunnyMoments => 'Je had grappige momenten dit jaar!';

  @override
  String get wrappedWeveAllBeenThere => 'We zijn er allemaal geweest!';

  @override
  String get wrappedFriend => 'Vriend';

  @override
  String get wrappedYourBuddy => 'Je maat!';

  @override
  String get wrappedNotMentioned => 'Niet genoemd';

  @override
  String get wrappedTheHardPart => 'Het moeilijke deel';

  @override
  String get wrappedPersonalGrowth => 'Persoonlijke groei';

  @override
  String get wrappedFunDay => 'Leuk';

  @override
  String get wrappedProductiveDay => 'Productief';

  @override
  String get wrappedIntenseDay => 'Intens';

  @override
  String get wrappedFunnyMomentTitle => 'Grappig moment';

  @override
  String get wrappedCringeMomentTitle => 'Gênant moment';

  @override
  String get wrappedYouTalkedAboutBadge => 'Je praatte over';

  @override
  String get wrappedCompletedLabel => 'Voltooid';

  @override
  String get wrappedMyBuddiesCard => 'Mijn vrienden';

  @override
  String get wrappedBuddiesLabel => 'VRIENDEN';

  @override
  String get wrappedObsessionsLabelUpper => 'OBSESSIES';

  @override
  String get wrappedStruggleLabelUpper => 'STRIJD';

  @override
  String get wrappedWinLabelUpper => 'OVERWINNING';

  @override
  String get wrappedTopPhrasesLabelUpper => 'TOP ZINNEN';

  @override
  String get wrappedYourHeader => 'Je';

  @override
  String get wrappedTopDaysHeader => 'Beste dagen';

  @override
  String get wrappedYourTopDaysBadge => 'Je beste dagen';

  @override
  String get wrappedBestHeader => 'Beste';

  @override
  String get wrappedMomentsHeader => 'Momenten';

  @override
  String get wrappedBestMomentsBadge => 'Beste momenten';

  @override
  String get wrappedBiggestHeader => 'Grootste';

  @override
  String get wrappedStruggleHeader => 'Strijd';

  @override
  String get wrappedWinHeader => 'Overwinning';

  @override
  String get wrappedButYouPushedThroughEmoji => 'Maar je hebt het gered 💪';

  @override
  String get wrappedYouDidItEmoji => 'Je hebt het gedaan! 🎉';

  @override
  String get wrappedHours => 'uren';

  @override
  String get wrappedActions => 'acties';

  @override
  String get multipleSpeakersDetected => 'Meerdere sprekers gedetecteerd';

  @override
  String get multipleSpeakersDescription =>
      'Het lijkt erop dat er meerdere sprekers in de opname zijn. Zorg ervoor dat je op een rustige plek bent en probeer het opnieuw.';

  @override
  String get invalidRecordingDetected => 'Ongeldige opname gedetecteerd';

  @override
  String get notEnoughSpeechDescription =>
      'Er is niet genoeg spraak gedetecteerd. Spreek alsjeblieft meer en probeer het opnieuw.';

  @override
  String get speechDurationDescription => 'Zorg ervoor dat je minimaal 5 seconden en maximaal 90 seconden spreekt.';

  @override
  String get connectionLostDescription =>
      'De verbinding werd onderbroken. Controleer je internetverbinding en probeer het opnieuw.';

  @override
  String get howToTakeGoodSample => 'Hoe maak je een goed voorbeeld?';

  @override
  String get goodSampleInstructions =>
      '1. Zorg ervoor dat je op een rustige plek bent.\n2. Spreek duidelijk en natuurlijk.\n3. Zorg ervoor dat je apparaat in zijn natuurlijke positie op je nek zit.\n\nNa het maken kun je het altijd verbeteren of opnieuw doen.';

  @override
  String get noDeviceConnectedUseMic => 'Geen apparaat verbonden. De telefoonmicrofoon wordt gebruikt.';

  @override
  String get doItAgain => 'Opnieuw doen';

  @override
  String get listenToSpeechProfile => 'Luister naar mijn stemprofiel ➡️';

  @override
  String get recognizingOthers => 'Anderen herkennen 👀';

  @override
  String get keepGoingGreat => 'Ga zo door, je doet het geweldig';

  @override
  String get somethingWentWrongTryAgain => 'Er is iets misgegaan! Probeer het later opnieuw.';

  @override
  String get uploadingVoiceProfile => 'Je stemprofiel wordt geüpload….';

  @override
  String get memorizingYourVoice => 'Je stem wordt onthouden…';

  @override
  String get personalizingExperience => 'Je ervaring wordt gepersonaliseerd…';

  @override
  String get keepSpeakingUntil100 => 'Blijf praten tot je 100% bereikt.';

  @override
  String get greatJobAlmostThere => 'Goed bezig, je bent er bijna';

  @override
  String get soCloseJustLittleMore => 'Zo dichtbij, nog even';

  @override
  String get notificationFrequency => 'Meldingsfrequentie';

  @override
  String get controlNotificationFrequency => 'Bepaal hoe vaak Omi u proactieve meldingen stuurt.';

  @override
  String get yourScore => 'Jouw score';

  @override
  String get dailyScoreBreakdown => 'Dagelijkse score overzicht';

  @override
  String get todaysScore => 'Score van vandaag';

  @override
  String get tasksCompleted => 'Taken voltooid';

  @override
  String get completionRate => 'Voltooiingspercentage';

  @override
  String get howItWorks => 'Hoe het werkt';

  @override
  String get dailyScoreExplanation =>
      'Je dagelijkse score is gebaseerd op taakvoltooiing. Voltooi je taken om je score te verbeteren!';

  @override
  String get notificationFrequencyDescription => 'Bepaal hoe vaak Omi je proactieve meldingen en herinneringen stuurt.';

  @override
  String get sliderOff => 'Uit';

  @override
  String get sliderMax => 'Max.';

  @override
  String summaryGeneratedFor(String date) {
    return 'Samenvatting gegenereerd voor $date';
  }

  @override
  String get failedToGenerateSummary =>
      'Kon samenvatting niet genereren. Zorg ervoor dat je gesprekken hebt voor die dag.';

  @override
  String get recap => 'Samenvatting';

  @override
  String deleteQuoted(String name) {
    return '\"$name\" verwijderen';
  }

  @override
  String moveConversationsTo(int count) {
    return '$count gesprekken verplaatsen naar:';
  }

  @override
  String get noFolder => 'Geen map';

  @override
  String get removeFromAllFolders => 'Uit alle mappen verwijderen';

  @override
  String get searchAppsPlaceholder => 'Zoek in 1500+ apps';

  @override
  String get filters => 'Filters';

  @override
  String get frequencyOff => 'Uit';

  @override
  String get frequencyMinimal => 'Minimaal';

  @override
  String get frequencyLow => 'Laag';

  @override
  String get frequencyBalanced => 'Gebalanceerd';

  @override
  String get frequencyHigh => 'Hoog';

  @override
  String get frequencyMaximum => 'Maximum';

  @override
  String get frequencyDescOff => 'Geen proactieve meldingen';

  @override
  String get frequencyDescMinimal => 'Alleen dringende zaken, ongeveer 1–3 per dag';

  @override
  String get frequencyDescLow => 'Alleen belangrijke zaken, ongeveer 3–5 per dag';

  @override
  String get frequencyDescBalanced => 'Nuttige suggesties, ongeveer 5–8 per dag';

  @override
  String get frequencyDescHigh => 'Meer suggesties, ongeveer 6–9 per dag';

  @override
  String get frequencyDescMaximum => 'Elk nuttig verband, tot 9 per dag';

  @override
  String get clearChatQuestion => 'Chat wissen?';

  @override
  String get syncingMessages => 'Berichten synchroniseren met de server…';

  @override
  String get chatAppsTitle => 'Chat-apps';

  @override
  String get selectApp => 'App selecteren';

  @override
  String get noChatAppsEnabled => 'Geen chat-apps ingeschakeld.\nTik op \"Apps inschakelen\" om toe te voegen.';

  @override
  String get disable => 'Uitschakelen';

  @override
  String get photoLibrary => 'Fotobibliotheek';

  @override
  String get chooseFile => 'Bestand kiezen';

  @override
  String get connectAiAssistantsToYourData => 'Verbind AI-assistenten met je gegevens';

  @override
  String get oAuth => 'OAuth';

  @override
  String get trackYourGoalsOnHomepage => 'Volg je persoonlijke doelen op de startpagina';

  @override
  String get deleteRecording => 'Opname verwijderen';

  @override
  String get thisCannotBeUndone => 'Dit kan niet ongedaan worden gemaakt.';

  @override
  String get sdCard => 'SD-kaart';

  @override
  String get fromSd => 'Van SD';

  @override
  String get limitless => 'Limitless';

  @override
  String get syncingStatus => 'Synchroniseren';

  @override
  String get failedStatus => 'Mislukt';

  @override
  String etaLabel(String time) {
    return 'ETA: $time';
  }

  @override
  String get phone => 'Telefoon';

  @override
  String get cancelSync => 'Synchronisatie annuleren';

  @override
  String get cancelSyncMessage => 'Reeds gedownloade gegevens worden opgeslagen. Je kunt later hervatten.';

  @override
  String get syncCancelled => 'Synchronisatie geannuleerd';

  @override
  String get deleteProcessedFiles => 'Verwerkte bestanden verwijderen';

  @override
  String get processedFilesDeleted => 'Verwerkte bestanden verwijderd';

  @override
  String get deviceNotResponding => 'Apparaat reageerde niet. Probeer opnieuw.';

  @override
  String get sdCardProcessing => 'SD-kaart verwerking';

  @override
  String sdCardProcessingMessage(int count) {
    return '$count opname(s) verwerken. Bestanden worden na verwerking van de SD-kaart verwijderd.';
  }

  @override
  String get process => 'Verwerken';

  @override
  String get processingFailed => 'Verwerking mislukt';

  @override
  String get downloadingFromSdCard => 'Downloaden van SD-kaart';

  @override
  String conversationsCreated(int count) {
    return '$count gesprekken aangemaakt';
  }

  @override
  String get internetRequired => 'Internet vereist';

  @override
  String get processAudio => 'Audio verwerken';

  @override
  String get start => 'Starten';

  @override
  String get noRecordings => 'Geen opnames';

  @override
  String get audioFromOmiWillAppearHere => 'Audio van je Omi-apparaat verschijnt hier';

  @override
  String get deleteProcessed => 'Verwerkte verwijderen';

  @override
  String get tryDifferentFilter => 'Probeer een ander filter';

  @override
  String get recordings => 'Opnames';

  @override
  String get enableRemindersAccess =>
      'Schakel toegang tot Herinneringen in via Instellingen om Apple Herinneringen te gebruiken';

  @override
  String todayAtTime(String time) {
    return 'Vandaag om $time';
  }

  @override
  String yesterdayAtTime(String time) {
    return 'Gisteren om $time';
  }

  @override
  String get lessThanAMinute => 'Minder dan een minuut';

  @override
  String estimatedMinutes(int count) {
    return '~$count minuut/minuten';
  }

  @override
  String estimatedHours(int count) {
    return '~$count uur';
  }

  @override
  String estimatedTimeRemaining(String time) {
    return 'Geschat: $time resterend';
  }

  @override
  String get summarizingConversation => 'Gesprek samenvatten…\nDit kan enkele seconden duren';

  @override
  String get resummarizingConversation => 'Gesprek opnieuw samenvatten…\nDit kan enkele seconden duren';

  @override
  String get nothingInterestingRetry => 'Niets interessants gevonden,\nwil je het opnieuw proberen?';

  @override
  String get noSummaryForConversation => 'Geen samenvatting beschikbaar\nvoor dit gesprek.';

  @override
  String get unknownLocation => 'Onbekende locatie';

  @override
  String get couldNotLoadMap => 'Kaart kon niet worden geladen';

  @override
  String get triggerConversationIntegration => 'Gesprek aanmaak-integratie activeren';

  @override
  String get webhookUrlNotSet => 'Webhook URL niet ingesteld';

  @override
  String get setWebhookUrlInSettings =>
      'Stel de webhook URL in bij ontwikkelaarsinstellingen om deze functie te gebruiken.';

  @override
  String get sendWebUrl => 'Verstuur web-URL';

  @override
  String get sendTranscript => 'Verstuur transcript';

  @override
  String get sendSummary => 'Verstuur samenvatting';

  @override
  String get debugModeDetected => 'Debug-modus gedetecteerd';

  @override
  String get performanceReduced => 'Prestaties kunnen verminderd zijn';

  @override
  String autoClosingInSeconds(int seconds) {
    return 'Sluit automatisch over $seconds seconden';
  }

  @override
  String get modelRequired => 'Model vereist';

  @override
  String get downloadWhisperModel => 'Download een whisper-model om on-device transcriptie te gebruiken';

  @override
  String get deviceNotCompatible => 'Je apparaat is niet compatibel met on-device transcriptie';

  @override
  String get deviceRequirements => 'Je apparaat voldoet niet aan de vereisten voor on-device transcriptie.';

  @override
  String get willLikelyCrash => 'Dit inschakelen zal waarschijnlijk de app laten crashen of vastlopen.';

  @override
  String get transcriptionSlowerLessAccurate => 'Transcriptie zal aanzienlijk langzamer en minder nauwkeurig zijn.';

  @override
  String get proceedAnyway => 'Toch doorgaan';

  @override
  String get olderDeviceDetected => 'Ouder apparaat gedetecteerd';

  @override
  String get onDeviceSlower => 'On-device transcriptie kan trager zijn op dit apparaat.';

  @override
  String get batteryUsageHigher => 'Batterijverbruik zal hoger zijn dan cloud transcriptie.';

  @override
  String get considerOmiCloud => 'Overweeg Omi Cloud te gebruiken voor betere prestaties.';

  @override
  String get highResourceUsage => 'Hoog bronnengebruik';

  @override
  String get onDeviceIntensive => 'On-device transcriptie is rekenintensief.';

  @override
  String get batteryDrainIncrease => 'Het batterijverbruik zal aanzienlijk toenemen.';

  @override
  String get deviceMayWarmUp => 'Apparaat kan warm worden tijdens langdurig gebruik.';

  @override
  String get speedAccuracyLower => 'Snelheid en nauwkeurigheid kunnen lager zijn dan Cloud-modellen.';

  @override
  String get cloudProvider => 'Cloud-provider';

  @override
  String get viewUsage => 'Bekijk gebruik';

  @override
  String get localProcessingInfo =>
      'Audio wordt lokaal verwerkt. Werkt offline, meer privacy, maar gebruikt meer batterij.';

  @override
  String get model => 'Model';

  @override
  String get performanceWarning => 'Prestatiewaarschuwing';

  @override
  String get largeModelWarning =>
      'Dit model is groot en kan de app laten crashen of zeer traag draaien op mobiele apparaten.\n\n\"small\" of \"base\" wordt aanbevolen.';

  @override
  String get usingNativeIosSpeech => 'Gebruik van native iOS spraakherkenning';

  @override
  String get noModelDownloadRequired =>
      'De native spraakengine van je apparaat wordt gebruikt. Geen modeldownload vereist.';

  @override
  String get modelReady => 'Model gereed';

  @override
  String get redownload => 'Opnieuw downloaden';

  @override
  String get doNotCloseApp => 'Sluit de app niet.';

  @override
  String get downloading => 'Downloaden…';

  @override
  String get downloadModel => 'Model downloaden';

  @override
  String estimatedSize(String size) {
    return 'Geschatte grootte: ~$size MB';
  }

  @override
  String availableSpace(String space) {
    return 'Beschikbare ruimte: $space';
  }

  @override
  String get notEnoughSpace => 'Waarschuwing: Niet genoeg ruimte!';

  @override
  String get download => 'Downloaden';

  @override
  String downloadError(String error) {
    return 'Downloadfout: $error';
  }

  @override
  String get cancelled => 'Geannuleerd';

  @override
  String get deviceNotCompatibleTitle => 'Apparaat niet compatibel';

  @override
  String get deviceNotMeetRequirements => 'Je apparaat voldoet niet aan de vereisten voor on-device transcriptie.';

  @override
  String get transcriptionSlowerOnDevice => 'On-device transcriptie kan langzamer zijn op dit apparaat.';

  @override
  String get computationallyIntensive => 'On-device transcriptie is rekenintensief.';

  @override
  String get batteryDrainSignificantly => 'Batterijverbruik zal aanzienlijk toenemen.';

  @override
  String get audioProcessedLocally =>
      'Audio wordt lokaal verwerkt. Werkt offline, meer privacy, maar gebruikt meer batterij.';

  @override
  String get languageLabel => 'Taal';

  @override
  String get modelLabel => 'Model';

  @override
  String get modelTooLargeWarning =>
      'Dit model is groot en kan de app laten crashen of zeer langzaam werken op mobiele apparaten.\n\nsmall of base wordt aanbevolen.';

  @override
  String get nativeEngineNoDownload =>
      'De native spraakengine van je apparaat wordt gebruikt. Geen model download nodig.';

  @override
  String modelReadyWithName(String model) {
    return 'Model gereed ($model)';
  }

  @override
  String get reDownload => 'Opnieuw downloaden';

  @override
  String downloadingModelProgress(String model, String received, String total) {
    return '$model downloaden: $received / $total MB';
  }

  @override
  String preparingModel(String model) {
    return '$model voorbereiden…';
  }

  @override
  String downloadErrorWithMessage(String error) {
    return 'Downloadfout: $error';
  }

  @override
  String estimatedSizeWithValue(String size) {
    return 'Geschatte grootte: ~$size MB';
  }

  @override
  String availableSpaceWithValue(String space) {
    return 'Beschikbare ruimte: $space';
  }

  @override
  String get omiTranscriptionOptimized =>
      'De live transcriptie van Omi is gemaakt voor realtime gesprekken en laat zien wie wat zei.';

  @override
  String get reset => 'Resetten';

  @override
  String get useTemplateFrom => 'Gebruik sjabloon van';

  @override
  String get selectProviderTemplate => 'Selecteer een provider sjabloon…';

  @override
  String get quicklyPopulateResponse => 'Snel invullen met bekend provider antwoordformaat';

  @override
  String get quicklyPopulateRequest => 'Snel invullen met bekend provider verzoekformaat';

  @override
  String get invalidJsonError => 'Ongeldige JSON';

  @override
  String downloadModelWithName(String model) {
    return 'Model downloaden ($model)';
  }

  @override
  String modelNameWithFile(String model) {
    return 'Model: $model';
  }

  @override
  String get device => 'Apparaat';

  @override
  String get chatAssistantsTitle => 'Chat-assistenten';

  @override
  String get permissionReadConversations => 'Gesprekken lezen';

  @override
  String get permissionReadMemories => 'Herinneringen lezen';

  @override
  String get permissionReadTasks => 'Taken lezen';

  @override
  String get permissionCreateConversations => 'Gesprekken maken';

  @override
  String get permissionCreateMemories => 'Herinneringen maken';

  @override
  String get permissionTypeAccess => 'Toegang';

  @override
  String get permissionTypeCreate => 'Maken';

  @override
  String get permissionTypeTrigger => 'Trigger';

  @override
  String get permissionDescReadConversations => 'Deze app heeft toegang tot je gesprekken.';

  @override
  String get permissionDescReadMemories => 'Deze app heeft toegang tot je herinneringen.';

  @override
  String get permissionDescReadTasks => 'Deze app heeft toegang tot je taken.';

  @override
  String get permissionDescCreateConversations => 'Deze app kan nieuwe gesprekken maken.';

  @override
  String get permissionDescCreateMemories => 'Deze app kan nieuwe herinneringen maken.';

  @override
  String get realtimeListening => 'Realtime luisteren';

  @override
  String get setupCompleted => 'Voltooid';

  @override
  String get pleaseSelectRating => 'Selecteer een beoordeling';

  @override
  String get writeReviewOptional => 'Schrijf een recensie (optioneel)';

  @override
  String get setupQuestionsIntro => 'Help ons Omi te verbeteren door een paar vragen te beantwoorden. 🫶 💜';

  @override
  String get setupQuestionProfession => '1. Wat doe je voor werk?';

  @override
  String get setupQuestionUsage => '2. Waar ben je van plan je Omi te gebruiken?';

  @override
  String get setupQuestionAge => '3. Wat is je leeftijdscategorie?';

  @override
  String get setupAnswerAllQuestions => 'Je hebt nog niet alle vragen beantwoord! 🥺';

  @override
  String get setupSkipHelp => 'Overslaan, ik wil niet helpen :C';

  @override
  String get professionEntrepreneur => 'Ondernemer';

  @override
  String get professionSoftwareEngineer => 'Software-ontwikkelaar';

  @override
  String get professionProductManager => 'Productmanager';

  @override
  String get professionExecutive => 'Directeur';

  @override
  String get professionSales => 'Verkoop';

  @override
  String get professionStudent => 'Student';

  @override
  String get usageAtWork => 'Op het werk';

  @override
  String get usageIrlEvents => 'Bij evenementen';

  @override
  String get usageOnline => 'Online';

  @override
  String get usageSocialSettings => 'In sociale omgevingen';

  @override
  String get usageEverywhere => 'Overal';

  @override
  String get customBackendUrlTitle => 'Aangepaste backend-URL';

  @override
  String get backendUrlLabel => 'Backend-URL';

  @override
  String get saveUrlButton => 'URL opslaan';

  @override
  String get enterBackendUrlError => 'Voer de backend-URL in';

  @override
  String get urlMustEndWithSlashError => 'URL moet eindigen met \"/\"';

  @override
  String get invalidUrlError => 'Voer een geldige URL in';

  @override
  String get backendUrlSavedSuccess => 'Backend-URL succesvol opgeslagen!';

  @override
  String get signInTitle => 'Inloggen';

  @override
  String get signInButton => 'Inloggen';

  @override
  String get enterEmailError => 'Voer uw e-mailadres in';

  @override
  String get invalidEmailError => 'Voer een geldig e-mailadres in';

  @override
  String get enterPasswordError => 'Voer uw wachtwoord in';

  @override
  String get passwordMinLengthError => 'Wachtwoord moet minimaal 8 tekens zijn';

  @override
  String get signInSuccess => 'Inloggen gelukt!';

  @override
  String get alreadyHaveAccountLogin => 'Heeft u al een account? Log in';

  @override
  String get emailLabel => 'E-mail';

  @override
  String get passwordLabel => 'Wachtwoord';

  @override
  String get createAccountTitle => 'Account aanmaken';

  @override
  String get nameLabel => 'Naam';

  @override
  String get repeatPasswordLabel => 'Wachtwoord herhalen';

  @override
  String get signUpButton => 'Registreren';

  @override
  String get enterNameError => 'Voer uw naam in';

  @override
  String get passwordsDoNotMatch => 'Wachtwoorden komen niet overeen';

  @override
  String get signUpSuccess => 'Registratie gelukt!';

  @override
  String get loadingKnowledgeGraph => 'Kennisgrafiek laden…';

  @override
  String get noKnowledgeGraphYet => 'Nog geen kennisgrafiek';

  @override
  String get buildingKnowledgeGraphFromMemories => 'Kennisgrafiek opbouwen vanuit herinneringen…';

  @override
  String get knowledgeGraphWillBuildAutomatically =>
      'Uw kennisgrafiek wordt automatisch opgebouwd wanneer u nieuwe herinneringen maakt.';

  @override
  String get buildGraphButton => 'Grafiek bouwen';

  @override
  String get checkOutMyMemoryGraph => 'Bekijk mijn geheugengrafiek!';

  @override
  String get getButton => 'Download';

  @override
  String openingApp(String appName) {
    return '$appName openen…';
  }

  @override
  String get writeSomething => 'Schrijf iets';

  @override
  String get submitReply => 'Antwoord verzenden';

  @override
  String get editYourReply => 'Antwoord bewerken';

  @override
  String get replyToReview => 'Reageer op review';

  @override
  String get rateAndReviewThisApp => 'Beoordeel en recenseer deze app';

  @override
  String get noChangesInReview => 'Geen wijzigingen in de recensie om bij te werken.';

  @override
  String get cantRateWithoutInternet => 'Kan app niet beoordelen zonder internetverbinding.';

  @override
  String get appAnalytics => 'App-analyse';

  @override
  String get learnMoreLink => 'meer informatie';

  @override
  String get moneyEarned => 'Verdiend geld';

  @override
  String get writeYourReply => 'Schrijf je reactie…';

  @override
  String get replySentSuccessfully => 'Reactie succesvol verzonden';

  @override
  String failedToSendReply(String error) {
    return 'Reactie verzenden mislukt: $error';
  }

  @override
  String get send => 'Verzenden';

  @override
  String starFilter(int count) {
    return '$count ster';
  }

  @override
  String get noReviewsFound => 'Geen recensies gevonden';

  @override
  String get editReply => 'Reactie bewerken';

  @override
  String get reply => 'Reageren';

  @override
  String starFilterLabel(int count) {
    return '$count ster';
  }

  @override
  String get sharePublicLink => 'Openbare link delen';

  @override
  String get connectedKnowledgeData => 'Verbonden kennisgegevens';

  @override
  String get enterName => 'Voer naam in';

  @override
  String get goal => 'DOEL';

  @override
  String get tapToTrackThisGoal => 'Tik om dit doel te volgen';

  @override
  String get tapToSetAGoal => 'Tik om een doel in te stellen';

  @override
  String get processedConversations => 'Verwerkte gesprekken';

  @override
  String get updatedConversations => 'Bijgewerkte gesprekken';

  @override
  String get newConversations => 'Nieuwe gesprekken';

  @override
  String get summaryTemplate => 'Samenvattingssjabloon';

  @override
  String get suggestedTemplates => 'Voorgestelde sjablonen';

  @override
  String get otherTemplates => 'Andere sjablonen';

  @override
  String get availableTemplates => 'Beschikbare sjablonen';

  @override
  String get getCreative => 'Wees creatief';

  @override
  String get defaultLabel => 'Standaard';

  @override
  String get lastUsedLabel => 'Laatst gebruikt';

  @override
  String get setDefaultApp => 'Standaardapp instellen';

  @override
  String setDefaultAppContent(String appName) {
    return '$appName instellen als je standaard samenvattingsapp?\n\nDeze app wordt automatisch gebruikt voor alle toekomstige gesprekssamenvattingen.';
  }

  @override
  String get setDefaultButton => 'Als standaard instellen';

  @override
  String setAsDefaultSuccess(String appName) {
    return '$appName ingesteld als standaard samenvattingsapp';
  }

  @override
  String get createCustomTemplate => 'Aangepast sjabloon maken';

  @override
  String get allTemplates => 'Alle sjablonen';

  @override
  String failedToInstallApp(String appName) {
    return 'Installatie van $appName mislukt. Probeer het opnieuw.';
  }

  @override
  String errorInstallingApp(String appName, String error) {
    return 'Fout bij installeren van $appName: $error';
  }

  @override
  String tagSpeaker(int speakerId) {
    return 'Spreker $speakerId taggen';
  }

  @override
  String get personNameAlreadyExists => 'Er bestaat al een persoon met deze naam.';

  @override
  String get selectYouFromList => 'Om jezelf te taggen, selecteer \"Jij\" uit de lijst.';

  @override
  String get enterPersonsName => 'Voer naam van persoon in';

  @override
  String get addPerson => 'Persoon toevoegen';

  @override
  String tagOtherSegmentsFromSpeaker(int selected, int total) {
    return 'Andere segmenten van deze spreker taggen ($selected/$total)';
  }

  @override
  String get tagOtherSegments => 'Andere segmenten taggen';

  @override
  String get managePeople => 'Personen beheren';

  @override
  String get shareViaSms => 'Delen via SMS';

  @override
  String get selectContactsToShareSummary => 'Selecteer contacten om je gesprekssamenvatting te delen';

  @override
  String get searchContactsHint => 'Contacten zoeken';

  @override
  String contactsSelectedCount(int count) {
    return '$count geselecteerd';
  }

  @override
  String get clearAllSelection => 'Alles wissen';

  @override
  String get selectContactsToShare => 'Selecteer contacten om te delen';

  @override
  String shareWithContactCount(int count) {
    return 'Delen met $count contact';
  }

  @override
  String shareWithContactsCount(int count) {
    return 'Delen met $count contacten';
  }

  @override
  String get contactsPermissionRequired => 'Contactentoestemming vereist';

  @override
  String get contactsPermissionRequiredForSms => 'Contactentoestemming is vereist om via SMS te delen';

  @override
  String get grantContactsPermissionForSms => 'Geef contactentoestemming om via SMS te delen';

  @override
  String get noContactsWithPhoneNumbers => 'Geen contacten met telefoonnummers gevonden';

  @override
  String get noContactsMatchSearch => 'Geen contacten komen overeen met uw zoekopdracht';

  @override
  String get failedToLoadContacts => 'Kan contacten niet laden';

  @override
  String get failedToPrepareConversationForSharing => 'Kan gesprek niet voorbereiden om te delen. Probeer het opnieuw.';

  @override
  String get couldNotOpenSmsApp => 'Kan SMS-app niet openen. Probeer het opnieuw.';

  @override
  String heresWhatWeDiscussed(String link) {
    return 'Hier is waar we net over spraken: $link';
  }

  @override
  String itemCopiedToClipboard(String item) {
    return '$item gekopieerd naar klembord';
  }

  @override
  String connectingToDeviceName(String deviceName) {
    return 'Verbinden met $deviceName';
  }

  @override
  String connectToDeviceName(String deviceName) {
    return 'Verbinden met $deviceName';
  }

  @override
  String get recordingDetails => 'Opnamegegevens';

  @override
  String get storageLocationSdCard => 'SD-kaart';

  @override
  String get storageLocationLimitlessPendant => 'Limitless Pendant';

  @override
  String get storageLocationPhone => 'Telefoon';

  @override
  String get storageLocationPhoneMemory => 'Telefoon (Geheugen)';

  @override
  String storedOnDevice(String deviceName) {
    return 'Opgeslagen op $deviceName';
  }

  @override
  String get transferring => 'Bezig met overdragen…';

  @override
  String get transferRequired => 'Overdracht vereist';

  @override
  String get downloadingAudioFromSdCard => 'Audio downloaden van de SD-kaart van je apparaat';

  @override
  String get transferRequiredDescription =>
      'Deze opname staat op de SD-kaart van je apparaat. Zet deze over naar je telefoon om af te spelen of te delen.';

  @override
  String get cancelTransfer => 'Overdracht annuleren';

  @override
  String get transferToPhone => 'Overdragen naar telefoon';

  @override
  String get privateAndSecureOnDevice => 'Opgeslagen op deze telefoon';

  @override
  String get recordingInfo => 'Opname-informatie';

  @override
  String get transferInProgress => 'Overdracht bezig…';

  @override
  String get shareRecording => 'Opname delen';

  @override
  String get deleteRecordingConfirmation => 'Dit kan niet ongedaan worden gemaakt.';

  @override
  String get recordingIdLabel => 'Opname-ID';

  @override
  String get dateTimeLabel => 'Datum & Tijd';

  @override
  String get durationLabel => 'Duur';

  @override
  String get audioFormatLabel => 'Audioformaat';

  @override
  String get storageLocationLabel => 'Opslaglocatie';

  @override
  String get estimatedSizeLabel => 'Geschatte grootte';

  @override
  String get deviceModelLabel => 'Apparaatmodel';

  @override
  String get deviceIdLabel => 'Apparaat-ID';

  @override
  String get statusLabel => 'Status';

  @override
  String get statusProcessed => 'Verwerkt';

  @override
  String get statusUnprocessed => 'Niet verwerkt';

  @override
  String get transferCompleteMessage => 'Overdracht voltooid! Je kunt deze opname nu afspelen.';

  @override
  String transferFailedMessage(String error) {
    return 'Overdracht mislukt: $error';
  }

  @override
  String get transferCancelled => 'Overdracht geannuleerd';

  @override
  String get bluetoothSyncEnabled => 'Bluetooth-synchronisatie ingeschakeld';

  @override
  String get bluetooth => 'Bluetooth';

  @override
  String get bleSpeed => '~30 KB/s via BLE';

  @override
  String get bluetoothMethodDescription =>
      'Gebruikt standaard Bluetooth Low Energy-verbinding. Langzamer maar beïnvloedt je WiFi-verbinding niet.';

  @override
  String get selected => 'Geselecteerd';

  @override
  String get selectOption => 'Selecteren';

  @override
  String get lowBatteryAlertTitle => 'Waarschuwing lage batterij';

  @override
  String lowBatteryAlertBody(int level) {
    return 'Je batterij staat op $level%. Tijd om op te laden! 🔋';
  }

  @override
  String get batteryFullyChargedTitle => 'Omi is volledig opgeladen';

  @override
  String get batteryFullyChargedBody => 'Uw Omi-apparaat is volledig opgeladen. U kunt het loskoppelen!';

  @override
  String get deviceDisconnectedNotificationTitle => 'Uw Omi-apparaat is losgekoppeld';

  @override
  String get deviceDisconnectedNotificationBody => 'Verbind opnieuw om Omi te blijven gebruiken.';

  @override
  String get firmwareUpdateAvailable => 'Firmware-update beschikbaar';

  @override
  String firmwareUpdateAvailableDescription(String version) {
    return 'Er is een nieuwe firmware-update ($version) beschikbaar voor uw Omi-apparaat. Wilt u nu bijwerken?';
  }

  @override
  String get later => 'Later';

  @override
  String get appDeletedSuccessfully => 'App succesvol verwijderd';

  @override
  String get appDeleteFailed => 'Kan app niet verwijderen. Probeer het later opnieuw.';

  @override
  String get appVisibilityChangedSuccessfully =>
      'Zichtbaarheid van app succesvol gewijzigd. Het kan enkele minuten duren voordat dit zichtbaar is.';

  @override
  String get errorActivatingAppIntegration =>
      'Fout bij het activeren van de app. Als het een integratie-app is, zorg ervoor dat de installatie is voltooid.';

  @override
  String get errorUpdatingAppStatus => 'Er is een fout opgetreden bij het bijwerken van de app-status.';

  @override
  String get calculatingETA => 'Berekenen…';

  @override
  String aboutMinutesRemaining(int minutes) {
    return 'Ongeveer $minutes minuten resterend';
  }

  @override
  String get aboutAMinuteRemaining => 'Ongeveer een minuut resterend';

  @override
  String get almostDone => 'Bijna klaar…';

  @override
  String get omiSays => 'Omi zegt';

  @override
  String get analyzingYourData => 'Je gegevens analyseren…';

  @override
  String migratingToProtection(String level) {
    return 'Migreren naar $level beveiliging…';
  }

  @override
  String get noDataToMigrateFinalizing => 'Geen gegevens om te migreren. Afronden…';

  @override
  String migratingItemsProgress(String itemType, int percentage) {
    return '$itemType migreren… $percentage%';
  }

  @override
  String get allObjectsMigratedFinalizing => 'Alle objecten gemigreerd. Afronden…';

  @override
  String get migrationErrorOccurred => 'Er is een fout opgetreden tijdens de migratie. Probeer opnieuw.';

  @override
  String get migrationComplete => 'Migratie voltooid!';

  @override
  String dataProtectedWithSettings(String level) {
    return 'Je gegevens zijn nu beschermd met de nieuwe $level instellingen.';
  }

  @override
  String get chatsLowercase => 'chats';

  @override
  String get dataLowercase => 'gegevens';

  @override
  String get fallNotificationTitle => 'Au';

  @override
  String get fallNotificationBody => 'Ben je gevallen?';

  @override
  String get importantConversationTitle => 'Belangrijk gesprek';

  @override
  String get importantConversationBody => 'Je hebt net een belangrijk gesprek gehad. Tik om de samenvatting te delen.';

  @override
  String get templateName => 'Sjabloonnaam';

  @override
  String get templateNameHint => 'bijv. Vergadertaken-extractor';

  @override
  String get nameMustBeAtLeast3Characters => 'Naam moet minimaal 3 tekens zijn';

  @override
  String get conversationPromptHint => 'bijv., Haal taken, genomen beslissingen en belangrijke punten uit het gesprek.';

  @override
  String get pleaseEnterAppPrompt => 'Voer een prompt in voor uw app';

  @override
  String get promptMustBeAtLeast10Characters => 'Prompt moet minimaal 10 tekens zijn';

  @override
  String get anyoneCanDiscoverTemplate => 'Iedereen kan uw sjabloon ontdekken';

  @override
  String get onlyYouCanUseTemplate => 'Alleen u kunt deze sjabloon gebruiken';

  @override
  String get generatingDescription => 'Beschrijving genereren…';

  @override
  String get creatingAppIcon => 'App-pictogram maken…';

  @override
  String get installingApp => 'App installeren…';

  @override
  String get appCreatedAndInstalled => 'App gemaakt en geïnstalleerd!';

  @override
  String get appCreatedSuccessfully => 'App succesvol gemaakt!';

  @override
  String get failedToCreateApp => 'Kan app niet maken. Probeer het opnieuw.';

  @override
  String get addAppSelectCoreCapability => 'Selecteer nog een kernfunctie voor uw app';

  @override
  String get addAppSelectPaymentPlan => 'Selecteer een betalingsplan en voer een prijs in voor uw app';

  @override
  String get addAppSelectCapability => 'Selecteer minstens één functie voor uw app';

  @override
  String get addAppSelectLogo => 'Selecteer een logo voor uw app';

  @override
  String get addAppEnterChatPrompt => 'Voer een chatprompt in voor uw app';

  @override
  String get addAppEnterConversationPrompt => 'Voer een gespreksprompt in voor uw app';

  @override
  String get addAppSelectTriggerEvent => 'Selecteer een triggergebeurtenis voor uw app';

  @override
  String get addAppEnterWebhookUrl => 'Voer een webhook-URL in voor uw app';

  @override
  String get addAppSelectCategory => 'Selecteer een categorie voor uw app';

  @override
  String get addAppFillRequiredFields => 'Vul alle verplichte velden correct in';

  @override
  String get addAppUpdatedSuccess => 'App succesvol bijgewerkt 🚀';

  @override
  String get addAppUpdateFailed => 'Bijwerken mislukt. Probeer het later opnieuw';

  @override
  String get addAppSubmittedSuccess => 'App succesvol ingediend 🚀';

  @override
  String addAppErrorOpeningFilePicker(String message) {
    return 'Fout bij openen bestandskiezer: $message';
  }

  @override
  String addAppErrorSelectingImage(String error) {
    return 'Fout bij selecteren afbeelding: $error';
  }

  @override
  String get addAppPhotosPermissionDenied => 'Fototoegang geweigerd. Geef toegang tot foto\'s';

  @override
  String get addAppErrorSelectingImageRetry => 'Fout bij selecteren afbeelding. Probeer opnieuw.';

  @override
  String addAppErrorSelectingThumbnail(String error) {
    return 'Fout bij selecteren miniatuur: $error';
  }

  @override
  String get addAppErrorSelectingThumbnailRetry => 'Fout bij selecteren miniatuur. Probeer opnieuw.';

  @override
  String get addAppCapabilityConflictWithPersona => 'Andere functies kunnen niet worden geselecteerd met Persona';

  @override
  String get addAppPersonaConflictWithCapabilities => 'Persona kan niet worden geselecteerd met andere functies';

  @override
  String get paymentFailedToFetchCountries => 'Ophalen van ondersteunde landen mislukt. Probeer het later opnieuw.';

  @override
  String get paymentFailedToSetDefault => 'Instellen standaard betaalmethode mislukt. Probeer het later opnieuw.';

  @override
  String get paymentFailedToSavePaypal => 'Opslaan PayPal-gegevens mislukt. Probeer het later opnieuw.';

  @override
  String get paypalEmailHint => 'nik@example.com';

  @override
  String get paypalMeLinkHint => 'paypal.me/nik';

  @override
  String get paymentMethodStripe => 'Stripe';

  @override
  String get paymentMethodPayPal => 'PayPal';

  @override
  String get paymentStatusActive => 'Actief';

  @override
  String get paymentStatusConnected => 'Verbonden';

  @override
  String get paymentStatusNotConnected => 'Niet verbonden';

  @override
  String get paymentAppCost => 'App-kosten';

  @override
  String get paymentEnterValidAmount => 'Voer een geldig bedrag in';

  @override
  String get paymentEnterAmountGreaterThanZero => 'Voer een bedrag groter dan 0 in';

  @override
  String get paymentPlan => 'Betalingsplan';

  @override
  String get paymentNoneSelected => 'Geen geselecteerd';

  @override
  String get aiGenPleaseEnterDescription => 'Voer een beschrijving in voor je app';

  @override
  String get aiGenCreatingAppIcon => 'App-pictogram maken…';

  @override
  String aiGenErrorOccurredWithDetails(String message) {
    return 'Er is een fout opgetreden: $message';
  }

  @override
  String get aiGenAppCreatedSuccessfully => 'App succesvol aangemaakt!';

  @override
  String get aiGenFailedToCreateApp => 'Kan app niet aanmaken';

  @override
  String get aiGenErrorWhileCreatingApp => 'Er is een fout opgetreden bij het aanmaken van de app';

  @override
  String get aiGenFailedToGenerateApp => 'Kan app niet genereren. Probeer het opnieuw.';

  @override
  String get aiGenFailedToRegenerateIcon => 'Kan pictogram niet opnieuw genereren';

  @override
  String get aiGenPleaseGenerateAppFirst => 'Genereer eerst een app';

  @override
  String get nextButton => 'Volgende';

  @override
  String get connectOmiDevice => 'Omi-apparaat verbinden';

  @override
  String planSwitchingDescriptionWithTitle(String title) {
    return 'Je schakelt je Onbeperkt Plan over naar het $title.';
  }

  @override
  String get planUpgradeScheduledMessage =>
      'Upgrade gepland! Je maandelijkse abonnement loopt door tot het einde van je factureringsperiode en schakelt dan automatisch over naar jaarlijks.';

  @override
  String get couldNotSchedulePlanChange => 'Kon planwijziging niet plannen. Probeer opnieuw.';

  @override
  String get subscriptionReactivatedDefault =>
      'Je abonnement is opnieuw geactiveerd! Geen kosten nu - je wordt gefactureerd aan het einde van je huidige periode.';

  @override
  String get subscriptionSuccessfulCharged =>
      'Abonnement succesvol! Je bent gefactureerd voor de nieuwe factureringsperiode.';

  @override
  String get couldNotProcessSubscription => 'Kon abonnement niet verwerken. Probeer opnieuw.';

  @override
  String get couldNotLaunchUpgradePage => 'Kon upgradepagina niet openen. Probeer opnieuw.';

  @override
  String get transcriptionJsonPlaceholder => 'Plak hier je JSON-configuratie…';

  @override
  String get transcriptionSourceOmi => 'Omi';

  @override
  String get pricePlaceholder => '0,00';

  @override
  String importErrorOpeningFilePicker(String message) {
    return 'Fout bij openen bestandskiezer: $message';
  }

  @override
  String importErrorGeneric(String error) {
    return 'Fout: $error';
  }

  @override
  String get mergeConversationsSuccessTitle => 'Gesprekken succesvol samengevoegd';

  @override
  String mergeConversationsSuccessBody(int count) {
    return '$count gesprekken zijn succesvol samengevoegd';
  }

  @override
  String get actionItemReminderTitle => 'Omi-herinnering';

  @override
  String deviceDisconnectedTitle(String deviceName) {
    return '$deviceName losgekoppeld';
  }

  @override
  String deviceDisconnectedBody(String deviceName) {
    return 'Maak opnieuw verbinding om uw $deviceName te blijven gebruiken.';
  }

  @override
  String get onboardingSignIn => 'Inloggen';

  @override
  String get onboardingYourName => 'Je naam';

  @override
  String get onboardingLanguage => 'Taal';

  @override
  String get onboardingPermissions => 'Machtigingen';

  @override
  String get onboardingComplete => 'Voltooid';

  @override
  String get onboardingWelcomeToOmi => 'Welkom bij Omi';

  @override
  String get onboardingTellUsAboutYourself => 'Vertel ons over jezelf';

  @override
  String get onboardingYoureAllSet => 'Je bent klaar';

  @override
  String get searchTranscriptOrSummary => 'Zoeken in transcript of samenvatting';

  @override
  String get appNotAvailable => 'Oeps! Het lijkt erop dat de app die je zoekt niet beschikbaar is.';

  @override
  String get failedToConnectTodoist => 'Verbinding met Todoist mislukt';

  @override
  String get failedToConnectAsana => 'Verbinding met Asana mislukt';

  @override
  String get failedToConnectGoogleTasks => 'Verbinding met Google Tasks mislukt';

  @override
  String get failedToConnectClickUp => 'Verbinding met ClickUp mislukt';

  @override
  String failedToConnectServiceWithError(String serviceName, String error) {
    return 'Verbinding met $serviceName mislukt: $error';
  }

  @override
  String get successfullyConnectedTodoist => 'Succesvol verbonden met Todoist!';

  @override
  String get failedToConnectTodoistRetry => 'Verbinding met Todoist mislukt. Probeer het opnieuw.';

  @override
  String get successfullyConnectedAsana => 'Succesvol verbonden met Asana!';

  @override
  String get failedToConnectAsanaRetry => 'Verbinding met Asana mislukt. Probeer het opnieuw.';

  @override
  String get successfullyConnectedGoogleTasks => 'Succesvol verbonden met Google Tasks!';

  @override
  String get failedToConnectGoogleTasksRetry => 'Verbinding met Google Tasks mislukt. Probeer het opnieuw.';

  @override
  String get successfullyConnectedClickUp => 'Succesvol verbonden met ClickUp!';

  @override
  String get failedToConnectClickUpRetry => 'Verbinding met ClickUp mislukt. Probeer het opnieuw.';

  @override
  String get successfullyConnectedNotion => 'Succesvol verbonden met Notion!';

  @override
  String get failedToRefreshNotionStatus => 'Kan de Notion-verbindingsstatus niet vernieuwen.';

  @override
  String get successfullyConnectedGoogle => 'Succesvol verbonden met Google!';

  @override
  String get failedToRefreshGoogleStatus => 'Kan de Google-verbindingsstatus niet vernieuwen.';

  @override
  String get successfullyConnectedWhoop => 'Succesvol verbonden met Whoop!';

  @override
  String get failedToRefreshWhoopStatus => 'Kan de Whoop-verbindingsstatus niet vernieuwen.';

  @override
  String get successfullyConnectedGitHub => 'Succesvol verbonden met GitHub!';

  @override
  String get failedToRefreshGitHubStatus => 'Kan de GitHub-verbindingsstatus niet vernieuwen.';

  @override
  String get authFailedToSignInWithGoogle => 'Aanmelden met Google mislukt, probeer het opnieuw.';

  @override
  String get authenticationFailed => 'Authenticatie mislukt. Probeer het opnieuw.';

  @override
  String get authFailedToSignInWithApple => 'Aanmelden met Apple mislukt, probeer het opnieuw.';

  @override
  String get authAppleSignInFailedUseGoogle =>
      'Inloggen met Apple is niet gelukt. Probeer het opnieuw of ga verder met Google.';

  @override
  String get authFailedToRetrieveToken => 'Kon Firebase-token niet ophalen, probeer het opnieuw.';

  @override
  String get authUnexpectedErrorFirebase => 'Onverwachte fout bij aanmelden, Firebase-fout, probeer het opnieuw.';

  @override
  String get authUnexpectedError => 'Onverwachte fout bij aanmelden, probeer het opnieuw';

  @override
  String get accountSignInMethods => 'Inlogmethoden';

  @override
  String get accountAddSignInMethod => 'Inlogmethode toevoegen';

  @override
  String get accountAddSignInMethodDetails =>
      'Voeg een manier toe om in te loggen op dit Omi-account. Je abonnement, opnamen en koppelingen blijven bij dit account.';

  @override
  String get accountSignInConflictTitle => 'Deze inlogmethode hoort bij een ander account';

  @override
  String get accountSignInConflictDetails =>
      'Je bent nog steeds ingelogd op dit account. Elk Omi-account behoudt zijn eigen abonnement, opnamen en koppelingen.';

  @override
  String get accountSignInMethodAdded => 'Inlogmethode toegevoegd';

  @override
  String get authFailedToLinkGoogle => 'Koppelen met Google mislukt, probeer het opnieuw.';

  @override
  String get authFailedToLinkApple => 'Koppelen met Apple mislukt, probeer het opnieuw.';

  @override
  String get onboardingBluetoothRequired => 'Bluetooth-toestemming is vereist om verbinding te maken met uw apparaat.';

  @override
  String get onboardingBluetoothDeniedSystemPrefs =>
      'Bluetooth-toestemming geweigerd. Verleen toestemming in Systeemvoorkeuren.';

  @override
  String onboardingBluetoothStatusCheckPrefs(String status) {
    return 'Bluetooth-toestemmingsstatus: $status. Controleer Systeemvoorkeuren.';
  }

  @override
  String onboardingFailedCheckBluetooth(String error) {
    return 'Kan Bluetooth-toestemming niet controleren: $error';
  }

  @override
  String get onboardingNotificationDeniedSystemPrefs =>
      'Meldingstoestemming geweigerd. Verleen toestemming in Systeemvoorkeuren.';

  @override
  String get onboardingNotificationDeniedNotifications =>
      'Meldingstoestemming geweigerd. Verleen toestemming in Systeemvoorkeuren > Meldingen.';

  @override
  String onboardingNotificationStatusCheckPrefs(String status) {
    return 'Meldingstoestemmingsstatus: $status. Controleer Systeemvoorkeuren.';
  }

  @override
  String onboardingFailedCheckNotification(String error) {
    return 'Kan meldingstoestemming niet controleren: $error';
  }

  @override
  String get onboardingLocationGrantInSettings =>
      'Verleen locatietoestemming in Instellingen > Privacy en beveiliging > Locatievoorzieningen';

  @override
  String get onboardingMicrophoneRequired => 'Microfoontoestemming is vereist voor opname.';

  @override
  String get onboardingMicrophoneDenied =>
      'Microfoontoestemming geweigerd. Verleen toestemming in Systeemvoorkeuren > Privacy en beveiliging > Microfoon.';

  @override
  String onboardingMicrophoneStatusCheckPrefs(String status) {
    return 'Microfoontoestemmingsstatus: $status. Controleer Systeemvoorkeuren.';
  }

  @override
  String onboardingFailedCheckMicrophone(String error) {
    return 'Kan microfoontoestemming niet controleren: $error';
  }

  @override
  String get onboardingScreenCaptureRequired => 'Schermopnametoestemming is vereist voor systeemaudio-opname.';

  @override
  String get onboardingScreenCaptureDenied =>
      'Schermopnametoestemming geweigerd. Verleen toestemming in Systeemvoorkeuren > Privacy en beveiliging > Schermopname.';

  @override
  String onboardingScreenCaptureStatusCheckPrefs(String status) {
    return 'Schermopnametoestemmingsstatus: $status. Controleer Systeemvoorkeuren.';
  }

  @override
  String onboardingFailedCheckScreenCapture(String error) {
    return 'Kan schermopnametoestemming niet controleren: $error';
  }

  @override
  String get onboardingAccessibilityRequired =>
      'Toegankelijkheidstoestemming is vereist voor het detecteren van browservergaderingen.';

  @override
  String onboardingAccessibilityStatusCheckPrefs(String status) {
    return 'Toegankelijkheidstoestemmingsstatus: $status. Controleer Systeemvoorkeuren.';
  }

  @override
  String onboardingFailedCheckAccessibility(String error) {
    return 'Kan toegankelijkheidstoestemming niet controleren: $error';
  }

  @override
  String get msgCameraNotAvailable => 'Camera-opname is niet beschikbaar op dit platform';

  @override
  String get msgCameraPermissionDenied => 'Cameratoestemming geweigerd. Geef alstublieft toegang tot de camera';

  @override
  String msgCameraAccessError(String error) {
    return 'Fout bij toegang tot camera: $error';
  }

  @override
  String get msgPhotoError => 'Fout bij het maken van foto. Probeer het opnieuw.';

  @override
  String get msgMaxImagesLimit => 'U kunt maximaal 4 afbeeldingen selecteren';

  @override
  String msgFilePickerError(String error) {
    return 'Fout bij openen bestandskiezer: $error';
  }

  @override
  String msgSelectImagesError(String error) {
    return 'Fout bij selecteren van afbeeldingen: $error';
  }

  @override
  String get msgPhotosPermissionDenied =>
      'Fototoestemming geweigerd. Geef alstublieft toegang tot foto\'s om afbeeldingen te selecteren';

  @override
  String get msgSelectImagesGenericError => 'Fout bij selecteren van afbeeldingen. Probeer het opnieuw.';

  @override
  String get msgMaxFilesLimit => 'U kunt maximaal 4 bestanden selecteren';

  @override
  String msgSelectFilesError(String error) {
    return 'Fout bij selecteren van bestanden: $error';
  }

  @override
  String get msgSelectFilesGenericError => 'Fout bij selecteren van bestanden. Probeer het opnieuw.';

  @override
  String get msgUploadFileFailed => 'Bestand uploaden mislukt, probeer het later opnieuw';

  @override
  String get msgReadingMemories => 'Je herinneringen lezen…';

  @override
  String get msgLearningMemories => 'Leren van je herinneringen…';

  @override
  String get msgUploadAttachedFileFailed => 'Uploaden van bijgevoegd bestand mislukt.';

  @override
  String captureRecordingError(String error) {
    return 'Er is een fout opgetreden tijdens de opname: $error';
  }

  @override
  String captureRecordingStoppedDisplayIssue(String reason) {
    return 'Opname gestopt: $reason. Mogelijk moet u externe beeldschermen opnieuw aansluiten of de opname opnieuw starten.';
  }

  @override
  String get captureMicrophonePermissionRequired => 'Microfoontoestemming vereist';

  @override
  String get captureMicrophonePermissionInSystemPreferences => 'Geef microfoontoestemming in Systeemvoorkeuren';

  @override
  String get captureScreenRecordingPermissionRequired => 'Schermopnametoestemming vereist';

  @override
  String get captureDisplayDetectionFailed => 'Schermdetectie mislukt. Opname gestopt.';

  @override
  String get devModeInvalidAudioBytesWebhookUrl => 'Ongeldige webhook-URL voor audiobytes';

  @override
  String get devModeInvalidRealtimeTranscriptWebhookUrl => 'Ongeldige webhook-URL voor realtime-transcriptie';

  @override
  String get devModeInvalidConversationCreatedWebhookUrl => 'Ongeldige webhook-URL voor aangemaakte conversatie';

  @override
  String get devModeInvalidDaySummaryWebhookUrl => 'Ongeldige webhook-URL voor dagsamenvatting';

  @override
  String get devModeSettingsSaved => 'Instellingen opgeslagen!';

  @override
  String get voiceFailedToTranscribe => 'Audiotranscriptie mislukt';

  @override
  String get pdfTranscriptExport => 'Transcript exporteren';

  @override
  String get pdfConversationExport => 'Gesprek exporteren';

  @override
  String pdfTitleLabel(String title) {
    return 'Titel: $title';
  }

  @override
  String get conversationNewIndicator => 'Nieuw';

  @override
  String conversationPhotosCount(int count) {
    return '$count foto\'s';
  }

  @override
  String get mergingStatus => 'Samenvoegen…';

  @override
  String timeSecsSingular(int count) {
    return '$count sec';
  }

  @override
  String timeSecsPlural(int count) {
    return '$count sec';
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
    return '$mins min $secs sec';
  }

  @override
  String timeHourSingular(int count) {
    return '$count uur';
  }

  @override
  String timeHoursPlural(int count) {
    return '$count uur';
  }

  @override
  String timeHoursAndMins(int hours, int mins) {
    return '$hours uur $mins min';
  }

  @override
  String timeDaySingular(int count) {
    return '$count dag';
  }

  @override
  String timeDaysPlural(int count) {
    return '$count dagen';
  }

  @override
  String timeDaysAndHours(int days, int hours) {
    return '$days dagen $hours uur';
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
    return '${count}u';
  }

  @override
  String timeCompactHoursAndMins(int hours, int mins) {
    return '${hours}u ${mins}m';
  }

  @override
  String get moveToFolder => 'Verplaatsen naar map';

  @override
  String get noFoldersAvailable => 'Geen mappen beschikbaar';

  @override
  String get newFolder => 'Nieuwe map';

  @override
  String get color => 'Kleur';

  @override
  String get waitingForDevice => 'Wachten op apparaat…';

  @override
  String get saySomething => 'Zeg iets…';

  @override
  String get initialisingSystemAudio => 'Systeemaudio initialiseren';

  @override
  String get stopRecording => 'Opname stoppen';

  @override
  String get continueRecording => 'Opname voortzetten';

  @override
  String get initialisingRecorder => 'Recorder initialiseren';

  @override
  String get pauseRecording => 'Opname pauzeren';

  @override
  String get resumeRecording => 'Opname hervatten';

  @override
  String get noDailyRecapsYet => 'Nog geen dagelijkse samenvattingen';

  @override
  String get dailyRecapsDescription => 'Uw dagelijkse samenvattingen verschijnen hier zodra ze zijn gegenereerd';

  @override
  String largeTimeGapDetected(String gap) {
    return 'Groot tijdsverschil gedetecteerd ($gap)';
  }

  @override
  String largeTimeGapsDetected(String gaps) {
    return 'Grote tijdsverschillen gedetecteerd ($gaps)';
  }

  @override
  String get appleHealthNotAvailable => 'Apple Health is niet beschikbaar op dit apparaat';

  @override
  String get downloadAudio => 'Audio downloaden';

  @override
  String get audioDownloadSuccess => 'Audio succesvol gedownload';

  @override
  String get audioDownloadFailed => 'Audio downloaden mislukt';

  @override
  String get downloadingAudio => 'Audio downloaden…';

  @override
  String get shareAudio => 'Audio delen';

  @override
  String get preparingAudio => 'Audio voorbereiden';

  @override
  String get gettingAudioFiles => 'Audiobestanden ophalen…';

  @override
  String get downloadingAudioProgress => 'Audio downloaden';

  @override
  String get processingAudio => 'Audio verwerken';

  @override
  String get combiningAudioFiles => 'Audiobestanden combineren…';

  @override
  String get audioReady => 'Audio klaar';

  @override
  String get openingShareSheet => 'Deelvenster openen…';

  @override
  String get audioShareFailed => 'Delen mislukt';

  @override
  String get dailyRecaps => 'Dagelijkse Samenvattingen';

  @override
  String get removeFilter => 'Filter Verwijderen';

  @override
  String get categoryConversationAnalysis => 'Gesprekanalyse';

  @override
  String get categoryHealth => 'Gezondheid';

  @override
  String get categoryEducation => 'Onderwijs';

  @override
  String get categoryCommunication => 'Communicatie';

  @override
  String get categoryEmotionalSupport => 'Emotionele ondersteuning';

  @override
  String get categoryProductivity => 'Productiviteit';

  @override
  String get categoryEntertainment => 'Entertainment';

  @override
  String get categoryFinancial => 'Financiën';

  @override
  String get categoryTravel => 'Reizen';

  @override
  String get categorySafety => 'Veiligheid';

  @override
  String get categoryShopping => 'Winkelen';

  @override
  String get categorySocial => 'Sociaal';

  @override
  String get categoryNews => 'Nieuws';

  @override
  String get categoryUtilities => 'Hulpmiddelen';

  @override
  String get categoryOther => 'Overig';

  @override
  String get capabilityChat => 'Chat';

  @override
  String get capabilityConversations => 'Gesprekken';

  @override
  String get capabilityExternalIntegration => 'Externe integratie';

  @override
  String get capabilityNotification => 'Melding';

  @override
  String get triggerAudioBytes => 'Audiobytes';

  @override
  String get triggerConversationCreation => 'Gesprek aanmaken';

  @override
  String get triggerTranscriptProcessed => 'Transcript verwerkt';

  @override
  String get actionCreateConversations => 'Gesprekken aanmaken';

  @override
  String get actionCreateMemories => 'Herinneringen aanmaken';

  @override
  String get actionReadConversations => 'Gesprekken lezen';

  @override
  String get actionReadMemories => 'Herinneringen lezen';

  @override
  String get actionReadTasks => 'Taken lezen';

  @override
  String get scopeUserName => 'Gebruikersnaam';

  @override
  String get scopeUserFacts => 'Gebruikersgegevens';

  @override
  String get scopeUserConversations => 'Gebruikersgesprekken';

  @override
  String get scopeUserChat => 'Gebruikerschat';

  @override
  String get capabilitySummary => 'Samenvatting';

  @override
  String get capabilityFeatured => 'Uitgelicht';

  @override
  String get capabilityTasks => 'Taken';

  @override
  String get capabilityIntegrations => 'Integraties';

  @override
  String get categoryProductivityLifestyle => 'Productiviteit & levensstijl';

  @override
  String get categorySocialEntertainment => 'Sociaal & entertainment';

  @override
  String get categoryProductivityTools => 'Productiviteitstools';

  @override
  String get categoryPersonalWellness => 'Persoonlijk welzijn';

  @override
  String get rating => 'Beoordeling';

  @override
  String get categories => 'Categorieën';

  @override
  String get sortBy => 'Sorteren';

  @override
  String get highestRating => 'Hoogste beoordeling';

  @override
  String get lowestRating => 'Laagste beoordeling';

  @override
  String get resetFilters => 'Filters resetten';

  @override
  String get applyFilters => 'Filters toepassen';

  @override
  String get mostInstalls => 'Meeste installaties';

  @override
  String get couldNotOpenUrl => 'Kan de URL niet openen. Probeer het opnieuw.';

  @override
  String get newTask => 'Nieuwe taak';

  @override
  String get viewAll => 'Alles bekijken';

  @override
  String get expand => 'Uitvouwen';

  @override
  String get addTask => 'Taak toevoegen';

  @override
  String get addMcpServer => 'MCP-server toevoegen';

  @override
  String get connectExternalAiTools => 'Externe AI-tools verbinden';

  @override
  String get mcpServerUrl => 'MCP Server URL';

  @override
  String mcpServerConnected(int count) {
    return '$count tools succesvol verbonden';
  }

  @override
  String get mcpSignInNeeded => 'Voor deze verbinding moet je opnieuw inloggen.';

  @override
  String get mcpConnectionFailed => 'Kan geen verbinding maken met MCP-server';

  @override
  String get authorizingMcpServer => 'Autoriseren…';

  @override
  String get whereDidYouHearAboutOmi => 'Hoe heb je ons gevonden?';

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
  String get friendWordOfMouth => 'Vriend';

  @override
  String get otherSource => 'Anders';

  @override
  String get pleaseSpecify => 'Geef aan';

  @override
  String get event => 'Evenement';

  @override
  String get coworker => 'Collega';

  @override
  String get linkedIn => 'LinkedIn';

  @override
  String get appStore => 'App Store';

  @override
  String get googleSearch => 'Google Search';

  @override
  String get audioPlaybackUnavailable => 'Audiobestand is niet beschikbaar voor afspelen';

  @override
  String get audioPlaybackFailed => 'Kan audio niet afspelen. Het bestand is mogelijk beschadigd of ontbreekt.';

  @override
  String get connectionGuide => 'Verbindingshandleiding';

  @override
  String get iveDoneThis => 'Dit heb ik gedaan';

  @override
  String get pairNewDevice => 'Nieuw apparaat koppelen';

  @override
  String get dontSeeYourDevice => 'Zie je je apparaat niet?';

  @override
  String get reportAnIssue => 'Een probleem melden';

  @override
  String get pairingTitleOmi => 'Zet Omi aan';

  @override
  String get pairingDescOmi =>
      'Houd de knop ingedrukt tot Omi trilt. Een rood lampje betekent dat het apparaat aanstaat en klaar is om te koppelen.';

  @override
  String get pairingTitleOmiDevkit => 'Zet Omi DevKit in koppelingsmodus';

  @override
  String get pairingDescOmiDevkit =>
      'Druk eenmaal op de knop om in te schakelen. De LED knippert paars in koppelingsmodus.';

  @override
  String get pairingTitleOmiGlass => 'Zet Omi Glass aan';

  @override
  String get pairingDescOmiGlass => 'Houd de zijknop 3 seconden ingedrukt om in te schakelen.';

  @override
  String get pairingTitlePlaudNote => 'Zet Plaud Note in koppelingsmodus';

  @override
  String get pairingDescPlaudNote =>
      'Houd de zijknop 2 seconden ingedrukt. De rode LED knippert wanneer het klaar is om te koppelen.';

  @override
  String get pairingTitleBee => 'Zet Bee in koppelingsmodus';

  @override
  String get pairingDescBee => 'Druk 5 keer achter elkaar op de knop. Het lampje gaat blauw en groen knipperen.';

  @override
  String get pairingTitleLimitless => 'Zet Limitless in koppelingsmodus';

  @override
  String get pairingDescLimitless =>
      'Wanneer een lampje brandt, druk eenmaal en houd dan ingedrukt totdat het apparaat een roze licht toont, laat dan los.';

  @override
  String get pairingTitleFriendPendant => 'Zet Friend Pendant in koppelingsmodus';

  @override
  String get pairingDescFriendPendant =>
      'Druk op de knop op de hanger om deze in te schakelen. Het gaat automatisch naar de koppelingsmodus.';

  @override
  String get pairingTitleFieldy => 'Zet Fieldy in koppelingsmodus';

  @override
  String get pairingDescFieldy => 'Houd het apparaat ingedrukt totdat het lampje verschijnt om het in te schakelen.';

  @override
  String get pairingTitleAppleWatch => 'Verbind Apple Watch';

  @override
  String get pairingDescAppleWatch =>
      'Installeer en open de Omi-app op je Apple Watch en tik vervolgens op Verbinden in de app.';

  @override
  String get pairingTitleNeoOne => 'Zet Neo One in koppelingsmodus';

  @override
  String get pairingDescNeoOne =>
      'Houd de aan-/uitknop ingedrukt totdat de LED knippert. Het apparaat is dan vindbaar.';

  @override
  String get downloadingFromDevice => 'Downloaden van apparaat';

  @override
  String get reconnectingToInternet => 'Opnieuw verbinden met internet…';

  @override
  String uploadingToCloud(int current, int total) {
    return '$current van $total uploaden';
  }

  @override
  String get processingOnServer => 'Verwerken op de server…';

  @override
  String processingOnServerProgress(int current, int total) {
    return 'Verwerken… $current/$total segmenten';
  }

  @override
  String get processedStatus => 'Verwerkt';

  @override
  String get corruptedStatus => 'Beschadigd';

  @override
  String nPending(int count) {
    return '$count in afwachting';
  }

  @override
  String nProcessed(int count) {
    return '$count verwerkt';
  }

  @override
  String get synced => 'Gesynchroniseerd';

  @override
  String get noPendingRecordings => 'Geen wachtende opnames';

  @override
  String get noProcessedRecordings => 'Nog geen verwerkte opnames';

  @override
  String get pending => 'In afwachting';

  @override
  String whatsNewInVersion(String version) {
    return 'Nieuw in $version';
  }

  @override
  String get addToYourTaskList => 'Toevoegen aan je takenlijst?';

  @override
  String get failedToCreateShareLink => 'Kan deellink niet aanmaken';

  @override
  String get deleteGoal => 'Doel verwijderen';

  @override
  String get deviceUpToDate => 'Uw apparaat is up-to-date';

  @override
  String get wifiConfiguration => 'WiFi-configuratie';

  @override
  String get wifiConfigurationSubtitle => 'Voer uw WiFi-gegevens in zodat het apparaat de firmware kan downloaden.';

  @override
  String get networkNameSsid => 'Netwerknaam (SSID)';

  @override
  String get enterWifiNetworkName => 'Voer de WiFi-netwerknaam in';

  @override
  String get enterWifiPassword => 'Voer het WiFi-wachtwoord in';

  @override
  String get appIconLabel => 'App Icon';

  @override
  String get onboardingWhatIKnowAboutYouTitle => 'Dit weet ik over jou';

  @override
  String get onboardingWhatIKnowAboutYouDescription =>
      'Deze kaart wordt bijgewerkt naarmate Omi leert van je gesprekken.';

  @override
  String get apiEnvironment => 'API-omgeving';

  @override
  String get production => 'Productie';

  @override
  String get staging => 'Testomgeving';

  @override
  String get switchRequiresRestart => 'Wisselen vereist herstart van de app';

  @override
  String get switchApiConfirmTitle => 'API-omgeving wisselen';

  @override
  String switchApiConfirmBody(String environment) {
    return 'Overschakelen naar $environment? Je moet de app sluiten en opnieuw openen om de wijzigingen door te voeren.';
  }

  @override
  String get switchAndRestart => 'Wisselen';

  @override
  String get stagingDisclaimer =>
      'De testomgeving kan onstabiel zijn, inconsistente prestaties hebben en gegevens kunnen verloren gaan. Alleen voor testen.';

  @override
  String get apiEnvSavedRestartRequired =>
      'Opgeslagen. Sluit de app en open deze opnieuw om de wijzigingen toe te passen.';

  @override
  String get shared => 'Gedeeld';

  @override
  String get onlyYouCanSeeConversation => 'Alleen jij kunt dit gesprek zien';

  @override
  String get anyoneWithLinkCanView => 'Iedereen met de link kan bekijken';

  @override
  String get tasksCleanTodayTitle => 'Taken van vandaag opschonen?';

  @override
  String get tasksCleanTodayMessage => 'Hiermee worden alleen deadlines verwijderd';

  @override
  String get tasksOverdue => 'Achterstallig';

  @override
  String get phoneCallsWithOmi => 'Bellen met Omi';

  @override
  String get phoneCallsSubtitle => 'Bel met realtime transcriptie';

  @override
  String get phoneSetupStep1Title => 'Verifieer uw telefoonnummer';

  @override
  String get phoneSetupStep1Subtitle => 'We bellen u ter bevestiging';

  @override
  String get phoneSetupStep2Title => 'Voer een verificatiecode in';

  @override
  String get phoneSetupStep2Subtitle => 'Een korte code die u invoert tijdens het gesprek';

  @override
  String get phoneSetupStep3Title => 'Begin uw contacten te bellen';

  @override
  String get phoneSetupStep3Subtitle => 'Met ingebouwde live transcriptie';

  @override
  String get phoneGetStarted => 'Aan de slag';

  @override
  String get callRecordingConsentDisclaimer => 'Gespreksopname kan toestemming vereisen in uw rechtsgebied';

  @override
  String get enterYourNumber => 'Voer uw nummer in';

  @override
  String get phoneNumberCallerIdHint => 'Na verificatie wordt dit uw beller-ID';

  @override
  String get phoneNumberHint => 'Telefoonnummer';

  @override
  String get failedToStartVerification => 'Kan verificatie niet starten';

  @override
  String get phoneContinue => 'Doorgaan';

  @override
  String get verifyYourNumber => 'Verifieer uw nummer';

  @override
  String get answerTheCallFrom => 'Beantwoord het gesprek van';

  @override
  String get onTheCallEnterThisCode => 'Voer tijdens het gesprek deze code in';

  @override
  String get followTheVoiceInstructions => 'Volg de spraakinstructies';

  @override
  String get statusCalling => 'Bellen…';

  @override
  String get statusCallInProgress => 'Gesprek gaande';

  @override
  String get statusVerifiedLabel => 'Geverifieerd';

  @override
  String get statusCallMissed => 'Gemist gesprek';

  @override
  String get statusTimedOut => 'Tijd verstreken';

  @override
  String get phoneTryAgain => 'Opnieuw proberen';

  @override
  String get phonePageTitle => 'Telefoon';

  @override
  String get phoneContactsTab => 'Contacten';

  @override
  String get phoneKeypadTab => 'Toetsenbord';

  @override
  String get grantContactsAccess => 'Geef toegang tot uw contacten';

  @override
  String get phoneAllow => 'Toestaan';

  @override
  String get phoneSearchHint => 'Zoeken';

  @override
  String get phoneNoContactsFound => 'Geen contacten gevonden';

  @override
  String get phoneEnterNumber => 'Voer nummer in';

  @override
  String get failedToStartCall => 'Kan gesprek niet starten';

  @override
  String get callStateConnecting => 'Verbinden…';

  @override
  String get callStateRinging => 'Gaat over…';

  @override
  String get callStateEnded => 'Gesprek beeindigd';

  @override
  String get callStateFailed => 'Gesprek mislukt';

  @override
  String get transcriptPlaceholder => 'Transcriptie verschijnt hier…';

  @override
  String get phoneUnmute => 'Demping opheffen';

  @override
  String get phoneMute => 'Dempen';

  @override
  String get phoneSpeaker => 'Luidspreker';

  @override
  String get phoneEndCall => 'Einde';

  @override
  String get phoneCallSettingsTitle => 'Gespreksinstellingen';

  @override
  String get showPhoneCallButtonTitle => 'Toon belknop';

  @override
  String get showPhoneCallButtonDesc => 'Toon de telefoonbelknop op het startscherm';

  @override
  String get yourVerifiedNumbers => 'Uw geverifieerde nummers';

  @override
  String get verifiedNumbersDescription => 'Wanneer u iemand belt, zien zij dit nummer';

  @override
  String get noVerifiedNumbers => 'Geen geverifieerde nummers';

  @override
  String deletePhoneNumberConfirm(String phoneNumber) {
    return '$phoneNumber verwijderen?';
  }

  @override
  String get deletePhoneNumberWarning => 'U moet opnieuw verifieren om te bellen';

  @override
  String get phoneDeleteButton => 'Verwijderen';

  @override
  String verifiedMinutesAgo(int minutes) {
    return '${minutes}min geleden geverifieerd';
  }

  @override
  String verifiedHoursAgo(int hours) {
    return '${hours}u geleden geverifieerd';
  }

  @override
  String verifiedDaysAgo(int days) {
    return '${days}d geleden geverifieerd';
  }

  @override
  String verifiedOnDate(String date) {
    return 'Geverifieerd op $date';
  }

  @override
  String get verifiedFallback => 'Geverifieerd';

  @override
  String get callAlreadyInProgress => 'Er is al een gesprek gaande';

  @override
  String get failedToGetCallToken => 'Kan token niet ophalen. Verifieer eerst uw nummer.';

  @override
  String get failedToInitializeCallService => 'Kan belservice niet initialiseren';

  @override
  String get speakerLabelYou => 'U';

  @override
  String get speakerLabelUnknown => 'Onbekend';

  @override
  String get showDailyScoreOnHomepage => 'Dagelijkse score weergeven op startpagina';

  @override
  String get showTasksOnHomepage => 'Taken weergeven op startpagina';

  @override
  String get phoneCallsUnlimitedOnly => 'Telefoongesprekken via Omi';

  @override
  String get phoneCallsUpsellSubtitle =>
      'Bel via Omi en krijg realtime transcriptie, automatische samenvattingen en meer.';

  @override
  String get phoneCallsUpsellFeature1 => 'Realtime transcriptie van elk gesprek';

  @override
  String get phoneCallsUpsellFeature2 => 'Automatische gesprekssamenvattingen en taken';

  @override
  String get phoneCallsUpsellFeature3 => 'Ontvangers zien je echte nummer, niet een willekeurig';

  @override
  String get phoneCallsUpgradeButton => 'Upgraden naar Onbeperkt';

  @override
  String get phoneCallsMaybeLater => 'Misschien later';

  @override
  String get deleteSynced => 'Gesynchroniseerde verwijderen';

  @override
  String get deletePending => 'Wachtende verwijderen';

  @override
  String get deleteAll => 'Alles verwijderen';

  @override
  String nFiles(int count) {
    return '$count opnames';
  }

  @override
  String get manageStorage => 'Opslag beheren';

  @override
  String get phoneKeypad => 'Toetsenbord';

  @override
  String get phoneHideKeypad => 'Toetsenbord verbergen';

  @override
  String get fairUsePolicy => 'Redelijk gebruik';

  @override
  String get fairUseLoadError => 'Kan de status van redelijk gebruik niet laden. Probeer het opnieuw.';

  @override
  String get fairUseStatusNormal => 'Uw gebruik is binnen de normale grenzen.';

  @override
  String get fairUseStageNormal => 'Normaal';

  @override
  String get fairUseStageWarning => 'Waarschuwing';

  @override
  String get fairUseStageThrottle => 'Beperkt';

  @override
  String get fairUseStageRestrict => 'Geblokkeerd';

  @override
  String get fairUseSpeechUsage => 'Spraakgebruik';

  @override
  String get fairUseToday => 'Vandaag';

  @override
  String get fairUse3Day => '3-daags voortschrijdend';

  @override
  String get fairUseWeekly => 'Wekelijks voortschrijdend';

  @override
  String get fairUseAboutTitle => 'Over redelijk gebruik';

  @override
  String get fairUseAboutBody =>
      'Omi is ontworpen voor persoonlijke gesprekken, vergaderingen en live interacties. Het gebruik wordt gemeten aan de hand van de tijd dat er gesproken wordt, niet aan de hand van de verbindingstijd. Als je gebruik ver boven normaal persoonlijk gebruik ligt, krijg je eerst een waarschuwing. Aanhoudend zwaar gebruik kan de transcriptie vertragen of beperken.';

  @override
  String fairUseCaseRefCopied(String caseRef) {
    return '$caseRef gekopieerd';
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
  String get transcriptionPaused => 'Opname, opnieuw verbinden';

  @override
  String get transcriptionPausedReconnecting => 'Neemt nog steeds op — opnieuw verbinden met transcriptie…';

  @override
  String fairUseBannerStatus(String status) {
    return 'Eerlijk gebruik: $status';
  }

  @override
  String get improveConnectionTitle => 'Verbinding verbeteren';

  @override
  String get improveConnectionContent =>
      'We hebben verbeterd hoe Omi verbonden blijft met je apparaat. Om dit te activeren, ga naar de Apparaatinfo-pagina, tik op \"Apparaat loskoppelen\" en koppel je apparaat opnieuw.';

  @override
  String get improveConnectionAction => 'Begrepen';

  @override
  String clockSkewWarning(int minutes) {
    return 'De klok van je apparaat wijkt ~$minutes min. af. Controleer je datum- en tijdinstellingen.';
  }

  @override
  String get omisStorage => 'Omi\'s opslag';

  @override
  String get phoneStorage => 'Telefoonopslag';

  @override
  String get cloudStorage => 'Cloudopslag';

  @override
  String get howSyncingWorks => 'Hoe synchronisatie werkt';

  @override
  String get noSyncedRecordings => 'Nog geen gesynchroniseerde opnames';

  @override
  String get recordingsSyncAutomatically => 'Opnames worden automatisch gesynchroniseerd — geen actie nodig.';

  @override
  String get filesDownloadedUploadedNextTime => 'Reeds gedownloade bestanden worden de volgende keer geüpload.';

  @override
  String nConversationsCreated(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count gesprekken aangemaakt',
      one: '1 gesprek aangemaakt',
    );
    return '$_temp0';
  }

  @override
  String get tapToView => 'Tik om te bekijken';

  @override
  String get syncFailed => 'Synchronisatie mislukt';

  @override
  String get keepSyncing => 'Doorgaan met synchroniseren';

  @override
  String get cancelSyncQuestion => 'Synchronisatie annuleren?';

  @override
  String get phoneStorageDesc =>
      'Wanneer Omi opnieuw verbinding maakt, worden opnames automatisch naar uw telefoon overgebracht voor het uploaden.';

  @override
  String get cloudStorageDesc =>
      'Na het uploaden worden uw opnames verwerkt en getranscribeerd. Gesprekken zijn binnen een minuut beschikbaar.';

  @override
  String get tipKeepPhoneNearby => 'Houd uw telefoon dichtbij voor snellere synchronisatie';

  @override
  String get tipStableInternet => 'Stabiel internet versnelt cloud-uploads';

  @override
  String get tipAutoSync => 'Opnames worden automatisch gesynchroniseerd';

  @override
  String get storageSection => 'Opslag';

  @override
  String get permissions => 'Machtigingen';

  @override
  String get permissionEnabled => 'Ingeschakeld';

  @override
  String get permissionEnable => 'Inschakelen';

  @override
  String get permissionsPageDescription =>
      'Omi gebruikt deze om verbinding te maken met je apparaat, audio op te nemen, op de achtergrond te blijven werken, herinneringen te sturen en bij te houden waar gesprekken plaatsvonden.';

  @override
  String get permissionsRequiredDescription =>
      'Omi heeft een aantal machtigingen nodig om goed te werken. Verleen ze alsjeblieft om door te gaan.';

  @override
  String get permissionsSetupTitle => 'Krijg de beste ervaring';

  @override
  String get permissionsChangeAnytime => 'Je kunt deze op elk moment wijzigen in Instellingen > Machtigingen';

  @override
  String get location => 'Locatie';

  @override
  String get microphone => 'Microfoon';

  @override
  String get whyAreYouCanceling => 'Waarom annuleer je?';

  @override
  String get cancelReasonSubtitle => 'Kun je ons vertellen waarom je vertrekt?';

  @override
  String get cancelReasonTooExpensive => 'Te duur';

  @override
  String get cancelReasonNotUsing => 'Gebruik het niet genoeg';

  @override
  String get cancelReasonMissingFeatures => 'Ontbrekende functies';

  @override
  String get cancelReasonAudioQuality => 'Audio-/transcriptiekwaliteit';

  @override
  String get cancelReasonBatteryDrain => 'Zorgen over batterijverbruik';

  @override
  String get cancelReasonFoundAlternative => 'Een alternatief gevonden';

  @override
  String get cancelReasonOther => 'Anders';

  @override
  String get tellUsMore => 'Vertel ons meer (optioneel)';

  @override
  String get cancelReasonDetailHint => 'We waarderen alle feedback…';

  @override
  String get justAMoment => 'Een moment, alsjeblieft';

  @override
  String get cancelConsequencesSubtitle =>
      'We raden je sterk aan om je andere opties te verkennen in plaats van te annuleren.';

  @override
  String cancelBillingPeriodInfo(String date) {
    return 'Je abonnement blijft actief tot $date. Daarna word je overgezet naar de gratis versie met beperkte functies.';
  }

  @override
  String cancelTrialNotice(String date) {
    return 'Je gratis proefperiode loopt tot $date. Tot die tijd betaal je niets.';
  }

  @override
  String get keepMyTrial => 'Proefperiode houden';

  @override
  String get ifYouCancel => 'Als je annuleert:';

  @override
  String get cancelConsequenceNoAccess =>
      'Transcriptie in de cloud is beperkt tot de maandelijkse uren van het gratis abonnement.';

  @override
  String get cancelConsequenceBattery => 'Na je gratis clouduren kun je transcriberen op een ondersteunde telefoon.';

  @override
  String get cancelConsequenceSpeakers => 'Kan andere mensen niet aan hun stem herkennen.';

  @override
  String get confirmAndCancel => 'Bevestigen en annuleren';

  @override
  String get cancelConsequencePhoneCalls => 'Geen realtime telefoongesprek transcriptie';

  @override
  String get feedbackTitleTooExpensive => 'Welke prijs zou voor jou werken?';

  @override
  String get feedbackTitleMissingFeatures => 'Welke functies mis je?';

  @override
  String get feedbackTitleAudioQuality => 'Welke problemen heb je ervaren?';

  @override
  String get feedbackTitleBatteryDrain => 'Vertel ons over de batterijproblemen';

  @override
  String get feedbackTitleFoundAlternative => 'Waarnaar stap je over?';

  @override
  String get feedbackTitleNotUsing => 'Wat zou je Omi meer laten gebruiken?';

  @override
  String get feedbackSubtitleTooExpensive => 'Je feedback helpt ons de juiste balans te vinden.';

  @override
  String get feedbackSubtitleMissingFeatures => 'We bouwen altijd — dit helpt ons prioriteiten te stellen.';

  @override
  String get feedbackSubtitleAudioQuality => 'We willen graag begrijpen wat er mis ging.';

  @override
  String get feedbackSubtitleBatteryDrain => 'Dit helpt ons hardwareteam verbeteren.';

  @override
  String get feedbackSubtitleFoundAlternative => 'We horen graag wat je aandacht trok.';

  @override
  String get feedbackSubtitleNotUsing => 'We willen Omi nuttiger maken voor je.';

  @override
  String get deviceDiagnostics => 'Apparaatdiagnostiek';

  @override
  String get signalStrength => 'Signaalsterkte';

  @override
  String get connectionUptime => 'Uptime';

  @override
  String get reconnections => 'Herverbindingen';

  @override
  String get disconnectHistory => 'Ontkoppelingsgeschiedenis';

  @override
  String get noDisconnectsRecorded => 'Geen ontkoppelingen geregistreerd';

  @override
  String get diagnostics => 'Diagnostiek';

  @override
  String get waitingForData => 'Wachten op gegevens…';

  @override
  String get liveRssiOverTime => 'Live RSSI in de tijd';

  @override
  String get noRssiDataYet => 'Nog geen RSSI-gegevens';

  @override
  String get collectingData => 'Gegevens verzamelen…';

  @override
  String get cleanDisconnect => 'Schone ontkoppeling';

  @override
  String get connectionTimeout => 'Verbindingstime-out';

  @override
  String get remoteDeviceTerminated => 'Extern apparaat heeft de verbinding verbroken';

  @override
  String get pairedToAnotherPhone => 'Gekoppeld aan een andere telefoon';

  @override
  String get linkKeyMismatch => 'Koppelingssleutel komt niet overeen';

  @override
  String get connectionFailed => 'Verbinding mislukt';

  @override
  String get appClosed => 'App gesloten';

  @override
  String get manualDisconnect => 'Handmatige ontkoppeling';

  @override
  String lastNEvents(int count) {
    return 'Laatste $count gebeurtenissen';
  }

  @override
  String get signal => 'Signaal';

  @override
  String get battery => 'Batterij';

  @override
  String get excellent => 'Uitstekend';

  @override
  String get good => 'Goed';

  @override
  String get fair => 'Redelijk';

  @override
  String get weak => 'Zwak';

  @override
  String gattError(String code) {
    return 'GATT-fout ($code)';
  }

  @override
  String get batteryHistory => 'Batterij';

  @override
  String get noBatteryDataYet => 'Nog geen batterijgegevens';

  @override
  String get day => 'Dag';

  @override
  String get week => 'Week';

  @override
  String get rollbackToStableFirmware => 'Terugkeren naar stabiele firmware';

  @override
  String get rollbackConfirmTitle => 'Firmware terugzetten?';

  @override
  String rollbackConfirmMessage(String version) {
    return 'Dit vervangt uw huidige firmware door de laatste stabiele versie ($version). Uw apparaat wordt opnieuw opgestart na de update.';
  }

  @override
  String get stableFirmware => 'Stabiele firmware';

  @override
  String get fetchingStableFirmware => 'Laatste stabiele firmware ophalen…';

  @override
  String get noStableFirmwareFound => 'Kan geen stabiele firmwareversie vinden voor uw apparaat.';

  @override
  String get installStableFirmware => 'Stabiele firmware installeren';

  @override
  String get alreadyOnStableFirmware => 'U gebruikt al de laatste stabiele versie.';

  @override
  String audioSavedLocally(String duration) {
    return '$duration audio lokaal opgeslagen';
  }

  @override
  String uploadingAudioForTranscription(String duration) {
    return '$duration audio uploaden voor transcriptie…';
  }

  @override
  String audioUploadRetrying(String duration) {
    return 'Upload opnieuw proberen… $duration audio bewaard op je telefoon';
  }

  @override
  String audioUploadFailedTapRetry(String duration) {
    return 'Uploaden mislukt — $duration audio bewaard op je telefoon. Tik om het opnieuw te proberen.';
  }

  @override
  String audioUploadFailedKeptLocal(String duration) {
    return 'Uploaden mislukt — $duration audio bewaard op je telefoon.';
  }

  @override
  String get listeningTranscriptWillAppear => 'Luisteren… hier verschijnt een transcript.';

  @override
  String get recordingOfflineTranscriptWillCatchUp =>
      'Offline opnemen — het transcript haalt de achterstand in zodra je weer online bent.';

  @override
  String get transcriptionUnavailableRecordingSaved =>
      'Transcriptie is niet beschikbaar — de opname gaat door en je audio wordt bewaard.';

  @override
  String get captureNoAudioFromPendant => 'Geen audio van hanger';

  @override
  String get capturing => 'Bezig met vastleggen';

  @override
  String get capturingPhotos => 'Foto\'s vastleggen';

  @override
  String get willSyncAutomatically => 'wordt automatisch gesynchroniseerd';

  @override
  String get enableLocationTitle => 'Locatie inschakelen';

  @override
  String get enableLocationDescription => 'Locatietoestemming is nodig om Bluetooth-apparaten in de buurt te vinden.';

  @override
  String get voiceRecordingFound => 'Opname gevonden';

  @override
  String get transcriptionConnecting => 'Transcriptie verbinden…';

  @override
  String get transcriptionReconnecting => 'Transcriptie opnieuw verbinden…';

  @override
  String get transcriptionUnavailable => 'Transcriptie niet beschikbaar';

  @override
  String get audioOutput => 'Audio-uitvoer';

  @override
  String get firmwareWarningTitle => 'Belangrijk: Lees voor het updaten';

  @override
  String get firmwareFormatWarning =>
      'Deze firmware zal de SD-kaart formatteren. Zorg ervoor dat alle offline gegevens gesynchroniseerd zijn voor de upgrade.\n\nAls u na het installeren van deze versie een knipperend rood lampje ziet, maak u geen zorgen. Verbind het apparaat gewoon met de app en het zou blauw moeten worden. Het rode lampje betekent dat de klok van het apparaat nog niet is gesynchroniseerd.';

  @override
  String get continueAnyway => 'Doorgaan';

  @override
  String get tasksClearCompleted => 'Verwijder voltooide';

  @override
  String get tasksSelectAll => 'Alles selecteren';

  @override
  String tasksDeleteSelected(int count) {
    return '$count taak/taken verwijderen';
  }

  @override
  String get tasksMarkComplete => 'Gemarkeerd als voltooid';

  @override
  String get appleHealthManageNote =>
      'Omi heeft toegang tot Apple Health via Apple\'s HealthKit-framework. Je kunt de toegang op elk moment intrekken in de iOS-instellingen.';

  @override
  String get appleHealthConnectCta => 'Verbinden met Apple Health';

  @override
  String get appleHealthDisconnectCta => 'Apple Health loskoppelen';

  @override
  String get appleHealthConnectedBadge => 'Verbonden';

  @override
  String get appleHealthFeatureChatTitle => 'Chat over je gezondheid';

  @override
  String get appleHealthFeatureChatDesc => 'Vraag Omi over je stappen, slaap, hartslag en workouts.';

  @override
  String get appleHealthFeatureReadOnlyTitle => 'Alleen-lezen toegang';

  @override
  String get appleHealthFeatureReadOnlyDesc => 'Omi schrijft nooit naar Apple Health en wijzigt je gegevens niet.';

  @override
  String get appleHealthFeatureSecureTitle => 'Veilige synchronisatie';

  @override
  String get appleHealthFeatureSecureDesc => 'Je Apple Health-gegevens synchroniseren privé naar je Omi-account.';

  @override
  String get appleHealthDeniedTitle => 'Apple Health-toegang geweigerd';

  @override
  String get appleHealthDeniedBody =>
      'Omi heeft geen toestemming om je Apple Health-gegevens te lezen. Schakel het in via iOS-instellingen → Privacy en beveiliging → Gezondheid → Omi.';

  @override
  String get deleteFlowReasonTitle => 'Waarom vertrek je?';

  @override
  String get deleteFlowReasonSubtitle => 'Jouw feedback helpt ons Omi voor iedereen te verbeteren.';

  @override
  String get deleteReasonPrivacy => 'Privacyzorgen';

  @override
  String get deleteReasonNotUsing => 'Ik gebruik het niet genoeg';

  @override
  String get deleteReasonMissingFeatures => 'Functies die ik nodig heb ontbreken';

  @override
  String get deleteReasonTechnicalIssues => 'Te veel technische problemen';

  @override
  String get deleteReasonFoundAlternative => 'Ik gebruik iets anders';

  @override
  String get deleteReasonTakingBreak => 'Ik neem gewoon een pauze';

  @override
  String get deleteReasonOther => 'Anders';

  @override
  String get deletePauseInsteadTitle => 'Omi pauzeren?';

  @override
  String get deletePauseInsteadSubtitle => 'Stop met opnemen en bewaar alles. Kom op elk moment terug.';

  @override
  String get deletePauseRecordingLine => 'Opnemen stopt. Terwijl je weg bent, wordt er niets nieuws opgenomen.';

  @override
  String get deletePauseKeepLine => 'Je herinneringen, gesprekken en apps blijven precies zoals ze zijn.';

  @override
  String get deletePauseReturnLine =>
      'Je blijft ingelogd. Hervat het opnemen wanneer je wilt. Je abonnement blijft ongewijzigd.';

  @override
  String get pauseOmiButton => 'Omi pauzeren';

  @override
  String get continueDeletingButton => 'Doorgaan met verwijderen';

  @override
  String get deleteFlowFeedbackTitle => 'Vertel ons meer';

  @override
  String get deleteFlowFeedbackSubtitle => 'Wat zou Omi voor jou hebben laten werken?';

  @override
  String get deleteFlowFeedbackHint => 'Optioneel — jouw inzichten helpen ons een beter product te bouwen.';

  @override
  String get deleteFlowConfirmTitle => 'Je account verwijderen?';

  @override
  String get deleteFlowConfirmSubtitle => 'Dit kan niet ongedaan worden gemaakt, ook niet door support.';

  @override
  String get deleteConsequenceSubscription => 'Een actief abonnement wordt geannuleerd.';

  @override
  String get deleteConsequenceNoRecovery => 'Je account kan niet worden hersteld — zelfs niet door support.';

  @override
  String deletePendingRecordingsWarning(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Er worden nog $count opnames verwerkt. Als je nu verwijdert, raak je ze kwijt.',
      one: 'Er wordt nog 1 opname verwerkt. Als je nu verwijdert, raak je die kwijt.',
    );
    return '$_temp0';
  }

  @override
  String deleteGracePeriodNotice(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: 'Log binnen $days dagen opnieuw in om je account te herstellen.',
      one: 'Log binnen 1 dag opnieuw in om je account te herstellen.',
    );
    return '$_temp0';
  }

  @override
  String get deleteTypeToConfirm => 'Typ DELETE om te bevestigen';

  @override
  String get deleteConfirmationWord => 'DELETE';

  @override
  String get deleteAccountPermanently => 'Account definitief verwijderen';

  @override
  String get keepMyAccount => 'Mijn account behouden';

  @override
  String get deleteAccountFailed => 'Je account kon niet worden verwijderd. Probeer het opnieuw.';

  @override
  String get planUpdate => 'Abonnement bijwerken';

  @override
  String get upgradeYourPlan => 'Upgrade je abonnement';

  @override
  String get youAreOnAPaidPlan => 'Je hebt een betaald abonnement.';

  @override
  String get chatTitle => 'Chat';

  @override
  String get chatMessages => 'berichten';

  @override
  String get unlimitedChatThisMonth => 'Onbeperkte chatberichten deze maand';

  @override
  String chatUsedOfLimitCompute(String used, String limit) {
    return '$used van $limit rekenbudget gebruikt';
  }

  @override
  String chatUsedOfLimitMessages(String used, String limit) {
    return '$used van $limit berichten gebruikt deze maand';
  }

  @override
  String chatUsageProgress(String used, String limit) {
    return '$used / $limit gebruikt';
  }

  @override
  String get chatLimitReachedUpgrade => 'Chatlimiet bereikt. Upgrade voor meer berichten.';

  @override
  String get chatLimitReachedTitle => 'Chatlimiet bereikt';

  @override
  String chatUsageDescription(String used, String limitDisplay, String plan) {
    return 'Je hebt $used van je $limitDisplay op het $plan-plan gebruikt.';
  }

  @override
  String resetsInDays(int count) {
    return 'Reset over $count dagen';
  }

  @override
  String resetsInHours(int count) {
    return 'Reset over $count uur';
  }

  @override
  String get resetsSoon => 'Reset binnenkort';

  @override
  String get upgradePlan => 'Plan upgraden';

  @override
  String get billingMonthly => 'Maandelijks';

  @override
  String get billingYearly => 'Jaarlijks';

  @override
  String savePercent(int percent) {
    return 'Bespaar ~$percent%';
  }

  @override
  String get popular => 'Populair';

  @override
  String get currentPlan => 'Huidig';

  @override
  String neoSubtitle(int count) {
    return '$count vragen per maand';
  }

  @override
  String operatorSubtitle(int count) {
    return '$count vragen per maand';
  }

  @override
  String chatUsageCost(String used, String limit) {
    return 'Chat: $used / $limit gebruikt deze maand';
  }

  @override
  String chatUsageCostNoLimit(String used) {
    return 'Chat: $used gebruikt deze maand';
  }

  @override
  String chatUsageMessages(String used, String limit) {
    return 'Chat: $used / $limit berichten deze maand';
  }

  @override
  String chatUsageMessagesNoLimit(String used) {
    return 'Chat: $used berichten deze maand';
  }

  @override
  String get chatQuotaSubtitle => 'AI chat messages used with Omi this month.';

  @override
  String get chatQuotaExceededReply =>
      'Je hebt je maandelijkse limiet bereikt. Upgrade om zonder beperkingen met Omi te blijven chatten.';

  @override
  String get voiceResponseAudio => 'Lees Omi\'s antwoord voor';

  @override
  String get voiceResponseMode => 'Spraakantwoord';

  @override
  String get voiceResponseModeTitle => 'Wanneer antwoorden worden voorgelezen';

  @override
  String get voiceResponseOff => 'Uit';

  @override
  String get voiceResponseHeadphonesOnly => 'Alleen koptelefoon';

  @override
  String get voiceResponseAlways => 'Altijd';

  @override
  String get agreeAndContinue => 'Akkoord en doorgaan';

  @override
  String get startVoiceRecording => 'Spraakopname starten';

  @override
  String get startCallRecording => 'Gespreksopname starten';

  @override
  String get mindMap => 'Mind Map';

  @override
  String get voiceMode => 'Spraakmodus';

  @override
  String get quickActionAskOmi => 'Vraag Omi van alles';

  @override
  String get record => 'Opnemen';

  @override
  String get stop => 'Stop';

  @override
  String get recordWithPhoneMic => 'Opnemen met telefoonmicrofoon';

  @override
  String get recordWithPhoneMicSubtitle => 'Opnemen en transcriberen met de microfoon van deze telefoon';

  @override
  String get phoneCall => 'Telefoongesprek';

  @override
  String get phoneCallSubtitle => 'Neem een gesprek op met live transcriptie';

  @override
  String get searchActionItems => 'Taken zoeken';

  @override
  String get selectActionItems => 'Meerdere selecteren';

  @override
  String chooseExportDestination(int count) {
    return '$count item(s) exporteren naar…';
  }

  @override
  String get bulkExportInProgress => 'Exporteren…';

  @override
  String bulkExportSuccess(int count, String platform) {
    return '$count geëxporteerd naar $platform';
  }

  @override
  String bulkExportPartial(int success, int total, String platform) {
    return '$success van $total geëxporteerd naar $platform';
  }

  @override
  String get showCompletedTasks => 'Voltooide tonen';

  @override
  String get hideCompletedTasks => 'Voltooide verbergen';

  @override
  String get selectAllTasksMenu => 'Alles selecteren';

  @override
  String get connectTaskAppToExport => 'Verbind een taken-app in Instellingen om te exporteren';

  @override
  String get connectAction => 'Verbinden';

  @override
  String get deselectAllTasksMenu => 'Alles deselecteren';

  @override
  String get bulkExportAlreadyExported => 'Alle geselecteerde taken zijn al geëxporteerd';

  @override
  String get bulkDeleteFailed => 'Taken konden niet worden verwijderd. Probeer het opnieuw.';

  @override
  String get deleteRecap => 'Samenvatting verwijderen';

  @override
  String get deleteRecapConfirmTitle => 'Deze samenvatting verwijderen?';

  @override
  String get deleteRecapConfirmBody =>
      'Deze samenvatting wordt permanent verwijderd. De oorspronkelijke gesprekken van die dag blijven behouden.';

  @override
  String get deleteRecapAction => 'Verwijderen';

  @override
  String get recapDeletedSnackbar => 'Samenvatting verwijderd';

  @override
  String get recapDeleteFailed => 'Kan de samenvatting niet verwijderen. Probeer het later opnieuw.';

  @override
  String get syncStatusBackedUp => 'Geback-upt';

  @override
  String get syncStatusBackingUp => 'Synchroniseren…';

  @override
  String get syncStatusWaiting => 'Wacht op synchronisatie';

  @override
  String get syncStatusAutoUploadOff => 'Automatisch uploaden staat uit';

  @override
  String get autoUploadOffCustomStt =>
      'Automatisch uploaden staat uit omdat je je eigen transcriptieprovider gebruikt. ‘Synchroniseren’ stuurt deze opnames naar Omi.';

  @override
  String get autoUploadOffAutoSync =>
      'Automatisch uploaden staat uit omdat ‘Automatisch synchroniseren’ uit staat. ‘Synchroniseren’ stuurt deze opnames naar Omi.';

  @override
  String get syncStatusRetrying => 'Verwerken mislukt — opnieuw proberen';

  @override
  String get syncStatusFailed => 'Uploaden mislukt';

  @override
  String get syncStatusFileUnavailable => 'Bestand niet beschikbaar';

  @override
  String get noRecordingsYet => 'Nog geen opnames';

  @override
  String get syncInProgress => 'Synchronisatie bezig';

  @override
  String get syncStatusUploaded => 'Geüpload · wordt verwerkt op Omi';

  @override
  String get deleteWhileProcessingTitle => 'Nog bezig met verwerken';

  @override
  String get deleteWhileProcessingMessage =>
      'Deze opname is al geüpload en Omi verwerkt hem. Hier verwijderen wist de kopie op de telefoon. Als de verwerking mislukt, kan Omi het niet opnieuw proberen vanaf deze telefoon.';

  @override
  String get syncCardAllBackedUp => 'Alle opnames gesynchroniseerd';

  @override
  String syncCardReadyCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count opnames klaar om te synchroniseren',
      one: '1 opname klaar om te synchroniseren',
    );
    return '$_temp0';
  }

  @override
  String get syncCardProcessing => 'Verwerken bij Omi…';

  @override
  String get syncCardWaitingInternet => 'Wachten op internet';

  @override
  String syncCardNeedsAttention(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count opnamen vragen aandacht',
      one: '1 opname vraagt aandacht',
    );
    return '$_temp0';
  }

  @override
  String get syncFlowIntro =>
      'Opnamen worden van je apparaat naar deze telefoon overgezet en lokaal opgeslagen en vervolgens geüpload naar de server van Omi, waar ze worden getranscribeerd en omgezet in gesprekken.';

  @override
  String get syncStepUpload => 'Synchroniseren';

  @override
  String get syncStepUploadDesc => 'Je opname wordt naar Omi\'s server gestuurd';

  @override
  String get syncStepProcess => 'Transcriberen';

  @override
  String get syncStepProcessDesc => 'Omi maakt van de audio een gesprek';

  @override
  String get syncStepBackedUp => 'Gesprek klaar';

  @override
  String get syncStepBackedUpDesc => 'Te vinden onder Gesprekken';

  @override
  String get syncFailureFootnote =>
      'Als de verwerking mislukt, wordt de opname automatisch opnieuw geprobeerd bij de volgende synchronisatie.';

  @override
  String get syncStatusConversationCreated => 'Gesprek aangemaakt';

  @override
  String get syncCardUploadingTitle => 'Uploaden naar Omi';

  @override
  String get syncCardDownloadingTitle => 'Downloaden van je apparaat';

  @override
  String syncCardDownloadPercent(int percent) {
    return '$percent%';
  }

  @override
  String syncCardDownloadPercentSpeed(int percent, String speed) {
    return '$percent% · $speed KB/s';
  }

  @override
  String get syncStatusOnDevice => 'Op je apparaat';

  @override
  String get syncStatusDownloadingFromDevice => 'Downloaden van je apparaat';

  @override
  String get noSyncedRecordingsYet => 'Nog geen gesynchroniseerde opnames';

  @override
  String get morePaymentMethodsComingSoon => 'Meer betaalmethoden binnenkort';

  @override
  String get syncProcessingBackgroundHint => 'Dit gaat op de achtergrond door — je kunt dit scherm verlaten.';

  @override
  String get syncCardRateLimited => 'Gebruikslimiet bereikt — synchronisatie wordt automatisch hervat';

  @override
  String get syncCardThrottlePaused => 'Synchronisatie kort gepauzeerd — deze wordt automatisch hervat';

  @override
  String get syncCardBackendBusy => 'Uploads voorlopig gepauzeerd';

  @override
  String get syncCardPausedOnPhone => 'Je audio staat opgeslagen op deze telefoon.';

  @override
  String get unableToDetermineFirmwareVersion => 'Kan de huidige firmwareversie niet bepalen';

  @override
  String get applyCodeToCurrentPlan => 'Toepassen op huidig abonnement';

  @override
  String get monthlyProCodeOnly => 'Deze code is voor het maandabonnement van Omi Pro.';

  @override
  String subscriptionCodeResult(String result) {
    String _temp0 = intl.Intl.selectLogic(
      result,
      {
        'applied': 'Code toegepast op je huidige abonnement.',
        'refused': 'Deze code kan niet worden toegepast. Controleer de code en het vereiste abonnement.',
        'conflict': 'Code al gebruikt, of je abonnement heeft al korting.',
        'rateLimited': 'Te veel pogingen. Wacht en probeer het later opnieuw.',
        'other': 'Code kon niet worden toegepast. Probeer het opnieuw.',
      },
    );
    return '$_temp0';
  }

  @override
  String get promoCode => 'Promotiecode';

  @override
  String get enterPromoCode => 'Voer promotiecode in';

  @override
  String get invalidPromotionCode => 'Ongeldige promotiecode.';

  @override
  String get backgroundModeTitle => 'Achtergrondmodus';

  @override
  String get backgroundModeDescription => 'Houd je Omi aan het opnemen, zelfs wanneer de app volledig gesloten is.';

  @override
  String get backgroundModeUnavailable =>
      'Achtergrondmodus is niet beschikbaar omdat er geen compatibel apparaat is verbonden. Verbind een Omi-, OpenGlass- of Friend Pendant-apparaat om deze functie te gebruiken.';

  @override
  String get regenerateRecap => 'Samenvatting opnieuw genereren';

  @override
  String get recapRegeneratedSnackbar => 'Samenvatting opnieuw gegenereerd';

  @override
  String get recapRegenerateFailed => 'Kon de samenvatting niet opnieuw genereren. Probeer het later opnieuw.';

  @override
  String get recapRegenerateCooldown => 'Wacht een paar seconden voordat je opnieuw genereert.';

  @override
  String get recapRegenerateNoConversations => 'Geen gesprekken om voor deze dag samen te vatten.';

  @override
  String get syncCustomSttWarningTitle => 'Synchroniseren gebruikt Omi-transcriptie';

  @override
  String get syncCustomSttWarningMessage =>
      'Je gebruikt je eigen transcriptieprovider. Door deze opnames te synchroniseren worden ze op de servers van Omi getranscribeerd en tellen ze mee voor de transcriptielimiet van je abonnement.';

  @override
  String get transcribeLaterTitle => 'Later transcriberen';

  @override
  String get transcribeLaterDescription =>
      'Neem nu op en transcribeer wanneer je wilt. Tot dan blijft de audio op je telefoon.';

  @override
  String get transcribeLaterNote =>
      'Werkt met de telefoonmicrofoon en met Omi- en Limitless-apparaten. Je audio blijft op je telefoon totdat je hem zelf uploadt.';

  @override
  String get transcribeLaterStorageFull =>
      'Je telefoon heeft weinig opslagruimte, dus de opname is gepauzeerd. Maak ruimte vrij of upload je opnames, dan gaat het automatisch verder.';

  @override
  String get recordingMode => 'Opnamemodus';

  @override
  String get captureModeLater => 'Later';

  @override
  String get captureModeLiveDescription => 'Transcribeer in realtime terwijl je praat.';

  @override
  String get captureModeLaterDescription => 'Sla audio nu op en transcribeer wanneer je wilt.';

  @override
  String get unmute => 'Dempen opheffen';

  @override
  String get newRecording => 'Nieuwe opname';

  @override
  String get transcribeLaterPaused => 'Gepauzeerd — audio wordt niet opgenomen';

  @override
  String get memoryThisDevice => 'Dit apparaat';

  @override
  String get memoryThisIphone => 'Deze iPhone';

  @override
  String get memoryThisPhone => 'Deze telefoon';

  @override
  String get memoryProvenanceMac => 'Mac';

  @override
  String get memoryProvenanceIphone => 'iPhone';

  @override
  String get memoryProvenanceAndroid => 'Android';

  @override
  String get deviceTutorial => 'Hoe je Omi gebruikt';

  @override
  String get deviceOnboardingAskQuestionTitle => 'Stel Omi een vraag';

  @override
  String get deviceOnboardingAskQuestionSubtitle =>
      'Druk eenmaal op de knop, stel je vraag en druk nogmaals als je klaar bent';

  @override
  String get deviceOnboardingProcessingQuestion => 'Bezig met denken…';

  @override
  String get deviceOnboardingListening => 'Aan het luisteren…';

  @override
  String get deviceOnboardingTurnOffTitle => 'Uitzetten';

  @override
  String get deviceOnboardingTurnOnTitle => 'Aanzetten';

  @override
  String get deviceOnboardingTurnOffSubtitle => 'Houd de knop 3 seconden ingedrukt';

  @override
  String get deviceOnboardingTurnOnSubtitle => 'Druk op de knop om hem weer aan te zetten';

  @override
  String get deviceOnboardingHoldButtonHint => 'Houd de knop stevig ingedrukt tot het lampje uitgaat';

  @override
  String get deviceOnboardingStatusConnected => 'Verbonden';

  @override
  String get deviceOnboardingStatusConnectedDone => 'Verbonden!';

  @override
  String get deviceOnboardingStatusDisconnected => 'Niet verbonden';

  @override
  String get deviceOnboardingStatusTurningOff => 'Aan het uitzetten…';

  @override
  String get deviceRecordingAfterSetup => 'Druk na het instellen twee keer op Omi om de opname te starten.';

  @override
  String get deviceRecordingAutomatic => 'Altijd aan';

  @override
  String get deviceRecordingAutomaticHint => 'Omi neemt automatisch op.';

  @override
  String get deviceRecordingChoiceFailed =>
      'We konden niet bevestigen of Omi aan het opnemen is. Controleer je verbinding en probeer het opnieuw.';

  @override
  String get deviceRecordingChoiceTitle => 'Wanneer moet Omi opnemen?';

  @override
  String get deviceRecordingOnDemand => 'Op verzoek';

  @override
  String get deviceRecordingOnDemandHint =>
      'Druk met je telefoon verbonden twee keer op de knop van Omi om de opname te starten of te pauzeren.';

  @override
  String get deviceOnboardingDoubleTapTitle => 'Dubbeltik aanpassen';

  @override
  String get deviceOnboardingEndConversation => 'Gesprek beëindigen';

  @override
  String get deviceOnboardingEndConversationDesc => 'Slaat dit gesprek op en start een nieuw gesprek';

  @override
  String get deviceOnboardingMuteUnmute => 'Dempen / Dempen opheffen';

  @override
  String get deviceOnboardingMuteUnmuteDesc => 'Microfoon aan- of uitzetten';

  @override
  String get deviceOnboardingStarConversation => 'Lopend gesprek markeren';

  @override
  String get deviceOnboardingStarConversationDesc => 'Gesprek als belangrijk markeren';

  @override
  String get deviceOnboardingSingleTapHint => 'Dat was één tik — probeer twee keer snel te tikken!';

  @override
  String get deviceOnboardingTryDoubleTap => 'Probeer het nu! Dubbeltik op je Omi';

  @override
  String get deviceOnboardingContinue => 'Doorgaan';

  @override
  String get deviceOnboardingFinish => 'Voltooien';

  @override
  String get deviceOnboardingIntroTitle => 'Maak kennis met je Omi';

  @override
  String get deviceOnboardingIntroSubtitle => 'Een korte praktische rondleiding.';

  @override
  String get deviceOnboardingIntroDuration => 'Ongeveer 2 minuten';

  @override
  String quoteJumpToTime(String duration) {
    return 'Ga naar $duration';
  }

  @override
  String get quoteShowSources => 'Bronnen tonen';

  @override
  String get jumpToLatestMessage => 'Naar nieuwste bericht springen';

  @override
  String get latest => 'Nieuwste';

  @override
  String get flashFirmware => 'Firmware flashen';

  @override
  String get pendantRecordingTitle => 'Opnemen op de hanger';

  @override
  String get pendantRecordingNote =>
      'Je hanger neemt zelfstandig op. Opnames worden met je telefoon gesynchroniseerd zolang de app open staat.';

  @override
  String get pendantSyncingRecordings => 'Opnames van je hanger synchroniseren…';

  @override
  String pendantMinutesStored(int minutes) {
    return '~$minutes min opgeslagen';
  }

  @override
  String get pendantStorageAlmostFull =>
      'De opslag van de hanger is bijna vol — houd de app open om te synchroniseren.';

  @override
  String get connectRayBanMeta => 'Ray-Ban Meta verbinden';

  @override
  String get raybanMetaSetupDescription =>
      'Gebruik je Ray-Ban Meta-bril als je Omi-opnameapparaat voor gesprekken en visuele context. Omi opent de Meta AI-app om je bril te koppelen.';

  @override
  String get raybanMetaOpenMetaAI => 'Verbinden via Meta AI';

  @override
  String get raybanMetaWaitingForMetaAI => 'Voltooi het verbinden in de Meta AI-app en kom daarna terug.';

  @override
  String get raybanMetaCheckAgain => 'Opnieuw controleren';

  @override
  String get raybanMetaAllowCamera => 'Camera op bril toestaan';

  @override
  String get raybanMetaCameraExplanation =>
      'Omi gebruikt de camera van je bril om foto\'s aan je gesprekken toe te voegen. Je kunt dit overslaan en alleen audio gebruiken.';

  @override
  String get raybanMetaSkipForNow => 'Nu overslaan';

  @override
  String get raybanMetaAudioOnlyTitle => 'Ray-Ban Meta alleen-audiomodus';

  @override
  String get raybanMetaAudioOnlyExplanation =>
      'Deze versie van Omi kan de microfoon van je bril gebruiken via Bluetooth. Voor het maken van foto\'s is de Meta-ontwikkelaarsversie van Omi nodig.';

  @override
  String get raybanMetaMusicPauseNote =>
      'Muziek op je telefoon wordt gepauzeerd terwijl de microfoon van de bril in gebruik is.';

  @override
  String get raybanMetaContinue => 'Doorgaan';

  @override
  String get raybanMetaCapturePhoto => 'Foto maken';

  @override
  String get raybanMetaPhotoRequested => 'Foto aangevraagd — deze verschijnt in je gesprek.';

  @override
  String get raybanMetaMicrophoneReady => 'Microfoon gereed';

  @override
  String get raybanMetaImageCaptureReady => 'Beeldopname gereed';

  @override
  String get raybanMetaImageCaptureUnavailable => 'Niet beschikbaar in alleen-audiomodus';

  @override
  String get raybanMetaCamera => 'Camera';

  @override
  String errorConnectingRayBanMeta(String error) {
    return 'Fout bij verbinden met Ray-Ban Meta: $error';
  }

  @override
  String get deviceStorageTitle => 'Apparaatopslag';

  @override
  String deviceStoragePercentFull(int percent) {
    return '$percent% vol';
  }

  @override
  String deviceStorageUsedOfTotal(String used, String total) {
    return '$used van $total gebruikt';
  }

  @override
  String deviceStorageFree(String free) {
    return '$free vrij';
  }

  @override
  String get deviceStorageNearlyFull => 'Apparaat bijna vol — synchroniseer om ruimte vrij te maken.';

  @override
  String get phoneMicOfflineFallbackMessage =>
      'Geen verbinding — er wordt lokaal opgenomen. Het wordt getranscribeerd zodra je weer online bent.';

  @override
  String get dataEncryptedBanner =>
      'Je gegevens zijn standaard beveiligd met sterke versleuteling, en jij bepaalt hoe ze worden opgeslagen en gebruikt.';

  @override
  String get sttModelAccuracy => 'Nauwkeurigheid';

  @override
  String get whisperModelSizeBase => 'Basis';

  @override
  String get cloudTranscription => 'Cloud transcriptie';

  @override
  String get sttProviderDeepgram => 'Deepgram';

  @override
  String get deleteOnDeviceModel => 'Model verwijderen';

  @override
  String get deleteOnDeviceModelConfirm => 'Dit model verwijderen?';

  @override
  String get onDeviceModelDownloaded => 'Gedownload';

  @override
  String get sttModelFaster => 'Sneller';

  @override
  String get sttFilterAuto => 'Automatisch';

  @override
  String get sttModelHigher => 'Hoger';

  @override
  String get whisperModelSizeLarge => 'Groot';

  @override
  String get sttModelLower => 'Lager';

  @override
  String get whisperModelSizeMedium => 'Gemiddeld';

  @override
  String get onDeviceModelDeleted => 'Model verwijderd';

  @override
  String get onDeviceModelDownloadFailed => 'Downloaden van model mislukt';

  @override
  String get onDeviceModelDownloadFailedDesc => 'Het Whisper-model kon niet worden gedownload. Probeer het opnieuw.';

  @override
  String get onDeviceModelDownloadSuccess => 'Model gedownload';

  @override
  String get onDeviceModelDownloadSuccessDesc => 'Whisper-model succesvol gedownload';

  @override
  String get onDeviceModelSize => 'Modelgrootte';

  @override
  String get sttNone => 'Geen';

  @override
  String get onDeviceTranscription => 'On-device transcriptie';

  @override
  String get onDeviceTranscriptionDesc => 'Transcriptie wordt lokaal op je apparaat verwerkt';

  @override
  String get sttModelSlower => 'Langzamer';

  @override
  String get whisperModelSizeSmall => 'Klein';

  @override
  String get sttProviderSoniox => 'Soniox';

  @override
  String get speechToTextProvider => 'Spraak-naar-tekst provider';

  @override
  String get speechToTextProviderDesc => 'Selecteer de dienst voor transcriptie';

  @override
  String get sttProviderSpeechmatics => 'Speechmatics';

  @override
  String get sttModelSpeed => 'Snelheid';

  @override
  String get whisperModelSizeTiny => 'Heel klein';

  @override
  String get transcriptionLanguage => 'Transcriptietaal';

  @override
  String get transcriptionLanguageDesc => 'Selecteer de taal voor spraaktranscriptie';

  @override
  String get whisperModel => 'Whisper-model';

  @override
  String get whisperModelDesc => 'Selecteer het model voor on-device transcriptie';

  @override
  String get downgradeToFreemiumTitle => 'Downgraden naar Freemium?';

  @override
  String get downgradeLimitationsHeading => 'Je krijgt te maken met deze beperkingen:';

  @override
  String get downgradeLimitBattery => '7x meer batterijverbruik';

  @override
  String get downgradeLimitQuality => '30% lagere transcriptiekwaliteit';

  @override
  String get downgradeLimitDelay => '5-7 seconden vertraging';

  @override
  String get downgradeLimitSpeakers => 'Kan sprekers niet herkennen';

  @override
  String get downgradeAnyway => 'Toch downgraden';

  @override
  String get googleCalendarNotConnected => 'Google Agenda niet verbonden';

  @override
  String get googleCalendarConnectPrompt => 'Verbind je Google Agenda om gesprekken aan agenda-items te koppelen.';

  @override
  String linkedToEvent(String title) {
    return 'Gekoppeld aan “$title”';
  }

  @override
  String get failedToLinkCalendarEvent => 'Koppelen van agenda-item mislukt';

  @override
  String get thanksForYourFeedback => 'Bedankt voor je feedback!';

  @override
  String get copyMessage => 'Bericht kopiëren';

  @override
  String get searchSettings => 'Instellingen zoeken';

  @override
  String get errorLoadingAudio => 'Fout bij laden van audio';

  @override
  String get rayBanMetaMicPickerTitle => 'Kies je Ray-Ban Meta-microfoon';

  @override
  String get rayBanMetaMicPickerDescription =>
      'Selecteer de Bluetooth-microfoon van je bril. Muziek wordt gepauzeerd terwijl Omi deze gebruikt.';

  @override
  String get rayBanMetaMicPickerEmpty =>
      'Geen Bluetooth-microfoons gevonden. Verbind je bril in de iPhone-instellingen en probeer het opnieuw.';

  @override
  String get rayBanMetaMicPickerLoadError =>
      'Bluetooth-microfoons konden niet worden geladen. Controleer of Bluetooth aanstaat en probeer het opnieuw.';

  @override
  String get rayBanMetaMicPickerConnectError =>
      'Kan geen verbinding maken met die microfoon. Controleer of deze verbonden is in de iPhone-instellingen.';

  @override
  String get syncStatusTooOld => 'Te oud om te synchroniseren — Omi kan deze niet accepteren';

  @override
  String get planSheetChooseYourPlan => 'Kies het abonnement dat bij je past.';

  @override
  String get availableOnMacMobileWeb => 'Beschikbaar op Mac, mobiel en web';

  @override
  String get popularBadge => 'POPULAIR';

  @override
  String get worksOnDesktop => 'Werkt op desktop';

  @override
  String get noDesktopAccess => 'Werkt niet op desktop';

  @override
  String annualBillingSummary(int months, String price) {
    return '$months maanden / $price';
  }

  @override
  String monthsFreeBadge(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count maanden gratis',
      one: '1 maand gratis',
    );
    return '$_temp0';
  }

  @override
  String get freemiumLimitsIntro =>
      'Omi is gratis, maar de gratis versie heeft beperkingen die je ervaring beïnvloeden:';

  @override
  String get downgradeLimitDelayNotRealTime => '5-7 seconden vertraging (niet realtime)';

  @override
  String get downgradeToFreemiumAction => 'Overstappen naar de gratis versie';

  @override
  String get getFreeUnlimitedAccess => 'Krijg Omi Pro gratis';

  @override
  String get shareDataForTraining => 'Gegevens delen voor training';

  @override
  String get yourRequestUnderReview => 'Je aanvraag wordt beoordeeld';

  @override
  String get accountCutoverUpdateRequiredTitle => 'Update vereist';

  @override
  String get accountCutoverUpdateRequiredMessage =>
      'Installeer de nieuwste Omi-app om door te gaan na de accountmigratie.';

  @override
  String get accountCutoverMigrationInProgressTitle => 'Migratie bezig';

  @override
  String get accountCutoverMigrationInProgressMessage =>
      'Je account wordt gemigreerd. Productfuncties zijn gepauzeerd tot de migratie klaar is.';

  @override
  String get accountCutoverMigrationRollbackMessage =>
      'Je account is in onderhoud na een migratie-rollback. Nieuwere data kan geïsoleerd zijn.';

  @override
  String get accountCutoverOpenStore => 'Store openen';

  @override
  String chatScopeAbout(String title) {
    return 'Over: $title';
  }

  @override
  String get askAboutThisConversation => 'Hiernaar vragen';

  @override
  String get sendRawAudioToOmi => 'Onbewerkte audio naar Omi sturen';

  @override
  String get sendRawAudioToOmiDescription =>
      'Als je dit uitschakelt, wordt er geen kopie van de live audio meer meegestuurd met het transcript van je provider. Gesproken vragen en andere functies kunnen nog steeds audio naar Omi sturen.';

  @override
  String get findDevice => 'Zoeken';

  @override
  String get diagnosticsShareFailed => 'Kon de diagnostiek niet delen. Probeer het opnieuw.';

  @override
  String get appDisabledTitle => 'Deze app is uitgeschakeld en kan niet worden geïnstalleerd.';

  @override
  String get appDisabledWebhookFailures => 'Het endpoint faalde 72 uur achter elkaar, daarom is de bezorging gestopt.';

  @override
  String get appDisabledGeneric => 'De app is door Omi uitgeschakeld.';

  @override
  String get appDisabledOwnerHint =>
      'Repareer eerst het endpoint — bij het opnieuw inschakelen wordt elke ingestelde URL opnieuw gecontroleerd.';

  @override
  String get appReEnable => 'Opnieuw inschakelen';

  @override
  String get appReEnableFailedTitle => 'Opnieuw inschakelen mislukt';

  @override
  String get appReEnableFailedBody => 'Deze app kon niet opnieuw worden ingeschakeld. Probeer het opnieuw.';

  @override
  String appDisabledOn(String date) {
    return 'Uitgeschakeld op $date.';
  }

  @override
  String appDisabledLastError(String error) {
    return 'Laatste fout: $error.';
  }

  @override
  String get prerecordedTranscript => 'Vooraf opgenomen';

  @override
  String get pendantRecordingSyncBlocked =>
      'Je Pendant is nog aan het opnemen, dus de opgeslagen audio kan niet worden overgezet. Druk op de knop van de Pendant om de opname te stoppen en synchroniseer opnieuw.';

  @override
  String get pendantFullSyncBlocked =>
      'De opslag van je Pendant is vol en hij staat nog in de opnamemodus, dus de opgeslagen audio kan niet worden overgedragen. Druk op de knop van de Pendant om de opname te stoppen en synchroniseer daarna opnieuw.';

  @override
  String speechProfileOwnerTitle(String name) {
    return 'Stemprofiel van $name';
  }

  @override
  String get play => 'Afspelen';

  @override
  String get redo => 'Opnieuw opnemen';

  @override
  String get answerWithYourVoice => 'Antwoord met je stem:';

  @override
  String get speechProfileTopicLocation => 'Waar woon je?';

  @override
  String get speechProfileTopicWork => 'Wat doe je voor werk?';

  @override
  String get speechProfileTopicGoal => 'Wat is je langetermijndoel?';

  @override
  String get transcriptionNoAudio => 'Transcriptie ontvangt geen audio';

  @override
  String get tapPlusToStartRecording => 'Tik op de opnameknop om de opname te starten';

  @override
  String get chatBlockTask => 'Taak';

  @override
  String get chatBlockGoal => 'Doel';

  @override
  String get chatBlockConversation => 'Gesprek';

  @override
  String get chatBlockMemory => 'Herinnering';

  @override
  String get chatBlockPerson => 'Persoon';

  @override
  String get chatBlockUndone => 'Ongedaan gemaakt';

  @override
  String get chatBlockUndoFailed => 'Deze wijziging kon niet ongedaan worden gemaakt';

  @override
  String get chatBlockQuestion => 'Vraag';

  @override
  String get chatBlockOpenInGoals => 'Openen in Doelen';

  @override
  String get chatBlockOpenConversation => 'Gesprek openen';

  @override
  String get chatBlockOpenInMemories => 'Openen in Herinneringen';

  @override
  String get chatBlockUnavailable => 'Niet langer beschikbaar';

  @override
  String get chatBlockRecommendedNextSteps => 'Aanbevolen volgende stappen';

  @override
  String get couldNotLoadMemories => 'Herinneringen konden niet worden geladen';

  @override
  String get couldNotLoadKnowledgeGraph => 'Kennisgrafiek kon niet worden geladen';

  @override
  String get speechToTextUnavailableDesc =>
      'Spraak naar tekst is momenteel niet beschikbaar. Controleer je internetverbinding en de instellingen voor spraakherkenning op je apparaat en probeer het opnieuw.';

  @override
  String get speechProfileEnrollmentPrompt =>
      'Zodat Omi weet welke stem van jou is — praat ongeveer 5 seconden over wat je maar wilt.';

  @override
  String get home => 'Home';

  @override
  String get failedToUpdateBaselineStatus => 'Kan deze herinnering niet bijwerken. Probeer het opnieuw.';

  @override
  String get unstarConversation => 'Ster van gesprek verwijderen';

  @override
  String get moreOptions => 'Meer opties';

  @override
  String get filterByDate => 'Filteren op datum';

  @override
  String get memoryGraph => 'Herinneringengrafiek';

  @override
  String voiceRecognitionStatus(String status) {
    String _temp0 = intl.Intl.selectLogic(
      status,
      {
        'ready': 'Stem klaar voor herkenning',
        'saved_sample_awaiting_embedding': 'Fragment opgeslagen; stemverwerking nog nodig',
        'not_learned': 'Stem niet geleerd',
        'other': 'Stemstatus onbekend',
      },
    );
    return '$_temp0';
  }

  @override
  String get tagSpeakerIncludingLaterSpeech => 'Ook latere spraak van deze spreker taggen';

  @override
  String get updateSummaryWithNewNames => 'Samenvatting bijwerken met nieuwe namen';

  @override
  String get syncStatusUnsupportedAudio => 'Audio niet leesbaar — kan niet worden gesynchroniseerd';

  @override
  String chatStarterPrompt(String kind) {
    String _temp0 = intl.Intl.selectLogic(
      kind,
      {
        'capabilities': 'Wat kun je voor me doen?',
        'goal': 'Help me een doel te stellen',
        'activity': 'Vat mijn recente activiteiten samen',
        'improve': 'Hoe kan ik me verbeteren?',
        'other': '',
      },
    );
    return '$_temp0';
  }

  @override
  String get nextWeek => 'Volgende week';

  @override
  String get clearSearch => 'Zoekopdracht wissen';

  @override
  String get filterBySpeaker => 'Filteren op spreker';

  @override
  String get notNow => 'Niet nu';

  @override
  String get discard => 'Verwerpen';

  @override
  String get keepEditing => 'Verder bewerken';

  @override
  String get discardChangesTitle => 'Wijzigingen verwerpen?';

  @override
  String get discardChangesMessage => 'Je niet-opgeslagen wijzigingen gaan verloren.';

  @override
  String get pause => 'Pauzeren';

  @override
  String deleteConversationsTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count gesprekken verwijderen?',
      one: '1 gesprek verwijderen?',
    );
    return '$_temp0';
  }

  @override
  String get deleteConversationsMessage =>
      'Ook bijbehorende taken, audio en herinneringen worden gewist. Zelf geschreven of bewerkte herinneringen blijven.';

  @override
  String conversationsDeletedCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count gesprekken verwijderd',
      one: '1 gesprek verwijderd',
    );
    return '$_temp0';
  }

  @override
  String conversationsMovedCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count gesprekken verplaatst',
      one: '1 gesprek verplaatst',
    );
    return '$_temp0';
  }

  @override
  String get failedToMoveConversations => 'Kan de gesprekken niet verplaatsen';

  @override
  String discardedConversationTitle(String duration) {
    return 'Verworpen · $duration';
  }

  @override
  String get noConversationsHeroMessage =>
      'Gesprekken die je opneemt verschijnen hier. Tik op Home op de opnameknop om je eerste op te nemen.';

  @override
  String get conversationMap => 'Gesprekskaart';

  @override
  String conversationCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count gesprekken',
      one: '1 gesprek',
    );
    return '$_temp0';
  }

  @override
  String taskCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count taken',
      one: '1 taak',
    );
    return '$_temp0';
  }

  @override
  String get skipBack10Seconds => '10 seconden terug';

  @override
  String get skipForward10Seconds => '10 seconden vooruit';

  @override
  String get failedToShareRecap => 'Kan de samenvatting niet delen';

  @override
  String get captureOfflineBuffering => 'Offline, bufferen';

  @override
  String captureOfflineBufferingFor(int minutes) {
    return 'Offline, bufferen · $minutes min';
  }

  @override
  String get memoryDetailsTitle => 'Herinnering';

  @override
  String get editMemoryTitle => 'Herinnering bewerken';

  @override
  String get newMemoryTitle => 'Nieuwe herinnering';

  @override
  String get memoryReadOnlyHint => 'Deze herinnering wordt bewaard als geschiedenis en kan niet worden bewerkt.';

  @override
  String get openConversation => 'Gesprek openen';

  @override
  String get memoryGraphTitle => 'Herinneringsgrafiek';

  @override
  String get memoryReviewTitle => 'Wat ik vandaag heb geleerd';

  @override
  String get memoryReviewRight => 'Klopt';

  @override
  String get memoryReviewWrong => 'Klopt niet';

  @override
  String get memoryReviewFix => 'Corrigeren';

  @override
  String get memoryReviewConfirmed => 'Bevestigd.';

  @override
  String get memoryReviewDropped => 'Verwijderd uit je herinneringen.';

  @override
  String get memoryReviewUpdated => 'Bijgewerkt.';

  @override
  String get memoryReviewSaveFailed => 'Opslaan mislukt, probeer het opnieuw';

  @override
  String get indentTask => 'Inspringen';

  @override
  String get outdentTask => 'Uitspringen';

  @override
  String get goalDeleted => 'Doel verwijderd';

  @override
  String get sharedTasksAcceptFailed =>
      'Deze taken konden niet worden geaccepteerd. Misschien heb je deze deling al geaccepteerd.';

  @override
  String get pausePlayback => 'Pauzeren';

  @override
  String get deleteSample => 'Sample verwijderen';

  @override
  String get deletePersonTitle => 'Persoon verwijderen?';

  @override
  String get deletePersonLabel => 'Persoon verwijderen';

  @override
  String get noPeopleYet => 'Nog geen personen';

  @override
  String deleteTasksTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count taken verwijderen?',
      one: '1 taak verwijderen?',
    );
    return '$_temp0';
  }

  @override
  String tasksCountLabel(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count taken',
      one: '1 taak',
    );
    return '$_temp0';
  }

  @override
  String homeUnresolvedTasks(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Je hebt $count openstaande taken',
      one: 'Je hebt 1 openstaande taak',
    );
    return '$_temp0';
  }

  @override
  String sharedTasksAdded(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count taken aan je lijst toegevoegd',
      one: '1 taak aan je lijst toegevoegd',
    );
    return '$_temp0';
  }

  @override
  String sharedTasksAddButton(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count taken toevoegen',
      one: '1 taak toevoegen',
    );
    return '$_temp0';
  }

  @override
  String sharedTasksTitle(String name, int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count taken gedeeld',
      one: '1 taak gedeeld',
    );
    return '$name heeft $_temp0';
  }

  @override
  String exportedToPlatform(String platform) {
    return 'Geëxporteerd naar $platform';
  }

  @override
  String taskDueDate(String date) {
    return 'Deadline $date';
  }

  @override
  String get linkEvent => 'Afspraak koppelen';

  @override
  String get noCalendarEventsNearby => 'Geen agenda-afspraken gevonden rond dit tijdstip.';

  @override
  String get suggestedEvent => 'Voorgesteld';

  @override
  String get openInGoogleCalendar => 'Openen in Google Agenda';

  @override
  String get shareWithAttendees => 'Delen met deelnemers';

  @override
  String get unlinkCalendarEvent => 'Afspraak ontkoppelen';

  @override
  String meetingNotesSubject(String title) {
    return 'Notities: $title';
  }

  @override
  String get previousResult => 'Vorig resultaat';

  @override
  String get nextResult => 'Volgend resultaat';

  @override
  String get playFromHere => 'Hier afspelen';

  @override
  String get shareConversationQuestion => 'Gesprek delen?';

  @override
  String get conversationTasksEmptyMessage => 'Taken uit dit gesprek verschijnen hier.';

  @override
  String get noPendingTasks => 'Geen openstaande taken';

  @override
  String nCompleted(int count) {
    return '$count voltooid';
  }

  @override
  String get identifySpeaker => 'Spreker toewijzen';

  @override
  String get couldNotLoadCheckout =>
      'De betaalpagina kon niet worden geladen. Controleer je verbinding en probeer het opnieuw.';

  @override
  String get phoneFreeCallLimitReached =>
      'Maandelijkse limiet voor gratis gesprekken bereikt. Deze wordt volgende maand gereset.';

  @override
  String get couldNotLoadImportHistory => 'Importgeschiedenis kon niet worden geladen';

  @override
  String get phoneCallButton => 'Bellen';

  @override
  String get searchContacts => 'Contacten zoeken';

  @override
  String get phoneContactsAccessTitle => 'Toegang tot contacten toestaan';

  @override
  String get phoneSelectCountryTitle => 'Land kiezen';

  @override
  String get phoneNoVerifiedNumbersTitle => 'Geen geverifieerde nummers';

  @override
  String get phoneNoVerifiedNumbersMessage => 'Verifieer je nummer om via Omi te bellen.';

  @override
  String get phoneDeleteNumberFailed => 'Dit nummer kon niet worden verwijderd';

  @override
  String get forgetDeviceConfirmTitle => 'Apparaat vergeten?';

  @override
  String get forgetDeviceConfirmMessage => 'Omi maakt geen verbinding meer met dit apparaat.';

  @override
  String get deviceForgottenMessage => 'Apparaat vergeten';

  @override
  String get unpairDeviceConfirmTitle => 'Apparaat ontkoppelen?';

  @override
  String get rollBack => 'Terugzetten';

  @override
  String dataRateKbps(String rate) {
    return '$rate kbps';
  }

  @override
  String get diagnosticsExportTitle => 'Omi-apparaatdiagnostiek';

  @override
  String get diagnosticsFailBadge => 'Mislukt';

  @override
  String diagnosticsReconnectedIn(String duration) {
    return 'opnieuw verbonden na $duration';
  }

  @override
  String timeCompactDays(int count) {
    return '${count}d';
  }

  @override
  String durationAgo(String duration) {
    return '$duration geleden';
  }

  @override
  String get sttLanguageFollowsPrimary => 'Volgt je primaire taal';

  @override
  String get creatorPayouts => 'Uitbetalingen voor makers';

  @override
  String get sttLanguageOverride => 'Overschrijven';

  @override
  String get sttUsePrimaryLanguage => 'Primaire taal gebruiken';

  @override
  String sttPrimaryLanguageUnsupported(String language, String fallback) {
    return 'Deze provider ondersteunt $language niet en gebruikt daarom $fallback.';
  }

  @override
  String deviceRamBelowMinimum(String ram) {
    return 'Gedetecteerd RAM: $ram GB. Aanbevolen minimum: 4 GB.';
  }

  @override
  String olderIphoneModelDetected(String model) {
    return 'Gedetecteerd model: $model (ouder dan iPhone XS). Herkenning op het apparaat kan trager zijn.';
  }

  @override
  String get copyLogs => 'Logs kopiëren';

  @override
  String get openProviderDocs => 'Documentatie openen';

  @override
  String get getApiKey => 'API-sleutel ophalen';

  @override
  String get showApiKey => 'API-sleutel tonen';

  @override
  String get hideApiKey => 'API-sleutel verbergen';

  @override
  String removeVocabularyWord(String word) {
    return '$word verwijderen';
  }

  @override
  String vocabularyWordCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count woorden',
      one: '1 woord',
    );
    return '$_temp0';
  }

  @override
  String phoneFreeCallsRemaining(int remaining, int limit) {
    return 'Nog $remaining van $limit gratis gesprekken deze maand';
  }

  @override
  String phoneFreeCallsRemainingWithMax(int remaining, int limit, int minutes) {
    return 'Nog $remaining van $limit gratis gesprekken deze maand · tot $minutes min per gesprek';
  }

  @override
  String get appCreators => 'App-makers';

  @override
  String get homeScreen => 'Startscherm';

  @override
  String get phoneCalls => 'Telefoongesprekken';

  @override
  String get vadGate => 'VAD Gate';

  @override
  String get vadGateDescription => 'Slaat stille audio over voordat er wordt getranscribeerd, om kosten te besparen.';

  @override
  String get flashCustomFirmware => 'Aangepaste firmware flashen';

  @override
  String get flashCustomFirmwareDescription => 'Aangepaste firmwarebuilds flashen';

  @override
  String get selectFirmwareZip => 'Selecteer het firmware-ZIP-bestand';

  @override
  String get customFirmwareWarning =>
      'Aangepaste firmware kan je apparaat onbruikbaar maken. Controleer of dit een geldige Omi-firmwarebuild is en verbreek de verbinding niet tijdens de update.';

  @override
  String get firmwareFlashed => 'Firmware geflasht';

  @override
  String get deviceWillRestart => 'Je apparaat wordt opnieuw opgestart.';

  @override
  String get exportFailedTryAgain => 'Exporteren mislukt. Probeer het opnieuw.';

  @override
  String firmwareFlashTarget(String deviceName) {
    return 'Apparaat: $deviceName';
  }

  @override
  String get keepSubscription => 'Abonnement behouden';

  @override
  String get couldNotLoadPage =>
      'Deze pagina kon niet worden geladen. Controleer je verbinding en probeer het opnieuw.';

  @override
  String leaveFlowStepOf(int current, int total) {
    return 'Stap $current van $total';
  }

  @override
  String get sharedTasksLinkExpired => 'Deze gedeelde taken zijn niet gevonden of de link is verlopen.';

  @override
  String get sharedTasksUnknownSender => 'Iemand';

  @override
  String get allow => 'Toestaan';

  @override
  String get permissionAllowed => 'Toegestaan';

  @override
  String get permissionBlockedHint => 'Uitgeschakeld in Instellingen. Sta het daar toe om dit te gebruiken.';

  @override
  String get useDifferentAccount => 'Ander account gebruiken';

  @override
  String onboardingStepOf(int current, int total) {
    return 'Stap $current van $total';
  }

  @override
  String get onboardingCompleteMessage =>
      'Laat Omi een paar dagen draaien. Je gesprekken, herinneringen en to-do\'s komen dan vanzelf binnen.';

  @override
  String get cantFindDeviceHint =>
      'Kun je je apparaat niet vinden? Zorg dat het aan staat en dicht bij je telefoon is en zoek opnieuw.';

  @override
  String get scanAgain => 'Opnieuw zoeken';

  @override
  String get howToPair => 'Zo koppel je';

  @override
  String get contactSupportAction => 'Contact opnemen met support';

  @override
  String deviceOfflineWakeHint(String deviceName) {
    return '$deviceName is offline. Druk op de knop om het te activeren en probeer het opnieuw.';
  }

  @override
  String batteryLevelSemantics(int level) {
    return 'Batterij $level%';
  }

  @override
  String get updateOmiGlassFirmware => 'OmiGlass-firmware bijwerken';

  @override
  String get deviceConnecting => 'Verbinden…';

  @override
  String get recordOptionsTip => 'Tip: tik op de pijl op de opnameknop om een telefoongesprek op te nemen.';

  @override
  String get firmwareUpdateFailedTitle => 'Update mislukt';

  @override
  String get firmwareUpdateFailedMessage =>
      'De update is niet voltooid. Je apparaat draait nog op de huidige firmware en is veilig te gebruiken. Houd het opgeladen en dicht bij je telefoon en probeer het opnieuw.';

  @override
  String get firmwareDownloadFailedMessage =>
      'De update kon niet worden gedownload en je apparaat is niet gewijzigd. Controleer je internetverbinding en probeer het opnieuw.';

  @override
  String get firmwareBatteryUnavailable =>
      'Het batterijniveau is nog niet beschikbaar. Wacht even en verbind opnieuw als dit zo blijft.';

  @override
  String firmwareBatteryTooLow(int level) {
    return 'De batterij staat op $level%. Laad je apparaat op tot minstens 30% voordat je bijwerkt.';
  }

  @override
  String get startUpdate => 'Update starten';

  @override
  String get otaNotSupported => 'Deze firmware kan niet via wifi worden bijgewerkt.';

  @override
  String otaConnectFailed(String deviceName) {
    return 'Kan geen verbinding maken met $deviceName. Houd het aan en in de buurt en probeer het opnieuw.';
  }

  @override
  String get otaUpdateUnavailable => 'Deze update is nu niet beschikbaar. Probeer het later opnieuw.';

  @override
  String get otaStarting => 'Update wordt gestart…';

  @override
  String get otaStartFailed =>
      'Kan de update niet starten. Controleer de wifinaam en het wachtwoord en probeer het opnieuw.';

  @override
  String otaRebooting(String deviceName) {
    return '$deviceName start opnieuw op met de nieuwe firmware.';
  }

  @override
  String get otaUpdateCancelled => 'Update geannuleerd';

  @override
  String get cancelUpdate => 'Update annuleren';

  @override
  String get otaKeepNearby => 'Houd je apparaat tijdens de update aan en in de buurt, en sluit de app niet.';

  @override
  String get otaWifiConnecting => 'Verbinden met wifi…';

  @override
  String get otaWifiConnected => 'Verbonden met wifi';

  @override
  String get otaWifiFailed => 'Kan geen verbinding maken met wifi. Controleer de netwerknaam en het wachtwoord.';

  @override
  String get otaDownloadFailed =>
      'Het downloaden van de firmware is mislukt. Controleer de wifiverbinding en probeer het opnieuw.';

  @override
  String get otaInstallFailed => 'Installatie mislukt. Je apparaat draait nog op de huidige firmware.';

  @override
  String otaUpdatedMessage(String deviceName) {
    return '$deviceName is bijgewerkt en start vanzelf opnieuw op.';
  }

  @override
  String get showPassword => 'Wachtwoord tonen';

  @override
  String get hidePassword => 'Wachtwoord verbergen';

  @override
  String get appNotFoundOrRemoved => 'Deze app is niet meer beschikbaar';

  @override
  String get startupFailedTitle => 'Omi kon niet starten';

  @override
  String get startupFailedMessage =>
      'Er is iets misgegaan tijdens het opstarten van Omi. Controleer je verbinding en probeer het opnieuw.';

  @override
  String get startupFailedConfigMessage =>
      'Deze build van Omi heeft een configuratieprobleem. Het ligt niet aan je apparaat. Neem contact op met support en voeg de onderstaande details toe.';

  @override
  String get discardRecordingTitle => 'Opname verwerpen?';

  @override
  String get discardRecordingMessage =>
      'Je spraakmonster is nog niet opgeslagen. Als je nu weggaat, wordt het verwijderd.';

  @override
  String get keepRecording => 'Verder opnemen';

  @override
  String get view => 'Bekijken';

  @override
  String appDataAccessTitle(String appName) {
    return '$appName toegang geven?';
  }

  @override
  String appDataAccessMessage(String appName) {
    return '$appName ontvangt je gesprekken, herinneringen en opnames op de server van de ontwikkelaar. Omi is niet verantwoordelijk voor hoe die gegevens daar worden gebruikt.';
  }

  @override
  String appDisabledNamed(String appName) {
    return '$appName uitgeschakeld';
  }

  @override
  String appRatingCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count beoordelingen',
      one: '1 beoordeling',
    );
    return '$_temp0';
  }

  @override
  String previewImageLabel(int index, int total) {
    return 'Screenshot $index van $total';
  }

  @override
  String chatWithApp(String appName) {
    return 'Chatten met $appName';
  }

  @override
  String appSettingsLabel(String appName) {
    return 'Instellingen van $appName';
  }

  @override
  String get appOptions => 'App-opties';

  @override
  String get cancelSubscriptionKeepAccessMessage => 'Je houdt toegang tot het einde van de huidige factuurperiode.';

  @override
  String get chatSendMessage => 'Bericht versturen';

  @override
  String get chatAddAttachment => 'Bijlage toevoegen';

  @override
  String get removeAttachment => 'Bijlage verwijderen';

  @override
  String get chatRemoveSelectedText => 'Geciteerde tekst verwijderen';

  @override
  String get chatOfflineHint => 'Je bent offline. Maak opnieuw verbinding om berichten te versturen.';

  @override
  String get chatReplyFailed => 'Omi kon niet antwoorden. Controleer je verbinding en probeer het opnieuw.';

  @override
  String disableAppNamed(String appName) {
    return '$appName uitschakelen';
  }

  @override
  String get whatWentWrong => 'Wat ging er mis?';

  @override
  String get selectAReason => 'Kies een reden';

  @override
  String get submit => 'Versturen';

  @override
  String get feedbackReasonTooVerbose => 'Te langdradig';

  @override
  String get feedbackReasonIncorrect => 'Onjuist of verzonnen';

  @override
  String get feedbackReasonNotHelpful => 'Niet nuttig of niet relevant';

  @override
  String get feedbackReasonIgnoredInstructions => 'Volgde de instructies niet';

  @override
  String get additionalFeedbackOptional => 'Aanvullende feedback (optioneel)';

  @override
  String get helpful => 'Nuttig';

  @override
  String daySummaryForDate(String date) {
    return 'Dagoverzicht · $date';
  }

  @override
  String get chatStarterYesterday => 'Wat heb ik gisteren gedaan?';

  @override
  String get chatStarterDoDifferently => 'Wat kan ik vandaag anders doen?';

  @override
  String get chatStarterTeachMe => 'Kun je me iets nieuws leren?';

  @override
  String get thinking => 'Aan het nadenken';

  @override
  String get couldNotLoadWhatsNew => 'Kan de nieuwe functies niet laden';

  @override
  String get githubRepositoryUrl => 'URL van GitHub-repository';

  @override
  String get githubRepositoryUrlHint => 'Link naar de broncode-repository van je app';

  @override
  String get triggerEvents => 'Triggergebeurtenissen';

  @override
  String get noAppsInCategoryYet => 'Nog geen apps in deze categorie';

  @override
  String get scopes => 'Scopes';

  @override
  String get aiAppGeneratorBannerTitle => 'Maak met één tik een app met AI';

  @override
  String get refreshManifest => 'Manifest vernieuwen';

  @override
  String versionLabel(String version) {
    return 'Versie $version';
  }

  @override
  String appUsersCount(int count) {
    return '$count+ gebruikers';
  }

  @override
  String get discovery => 'Ontdekking';

  @override
  String get chatBlockShowMore => 'Meer tonen';

  @override
  String get chatBlockShowLess => 'Minder tonen';

  @override
  String get triggerEvent => 'Triggergebeurtenis';

  @override
  String get webhookUrl => 'Webhook-URL';

  @override
  String get appHomeUrl => 'Startpagina-URL van de app';

  @override
  String get authUrl => 'Authenticatie-URL';

  @override
  String get setupCompletedUrl => 'URL voor voltooide installatie';

  @override
  String get chatToolsManifestUrl => 'URL van chattoolsmanifest';

  @override
  String get invalidWebhookUrlError => 'Voer een geldige webhook-URL in';

  @override
  String get githubRepositoryUrlRequired => 'GitHub-repository-URL is verplicht';

  @override
  String get removeScreenshot => 'Screenshot verwijderen';

  @override
  String get addScreenshot => 'Screenshot toevoegen';

  @override
  String get aiGenRegenerateIcon => 'Pictogram opnieuw genereren';

  @override
  String categoryAppCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count apps',
      one: '1 app',
    );
    return '$_temp0';
  }

  @override
  String get generateDescription => 'Beschrijving genereren';

  @override
  String get selectImageFileTitle => 'Selecteer een afbeeldingsbestand';

  @override
  String get selectThumbnailImageTitle => 'Selecteer een miniatuurafbeelding';

  @override
  String get appIdNotFoundError => 'App-ID niet gevonden';

  @override
  String get manifestRefreshedSuccess => 'Manifest succesvol vernieuwd';

  @override
  String get manifestRefreshFailed => 'Manifest vernieuwen mislukt';

  @override
  String get captureRecordingsSheetTitle => 'Opnamen van dit gesprek';

  @override
  String get captureRecordingSeparate => 'Scheiden…';

  @override
  String get captureRecordingSeparateTitle => 'Deze opname scheiden?';

  @override
  String captureRecordingSeparateMessage(String recording) {
    return '$recording wordt als apart gesprek getoond en niet opnieuw met deze gebeurtenis gegroepeerd.';
  }

  @override
  String get captureRecordingSeparateConfirm => 'Scheiden';

  @override
  String get captureRecordingSeparateFailed => 'Scheiden mislukt. Probeer het opnieuw.';

  @override
  String get captureRecordingOpenFailed => 'Kan deze opname niet openen.';

  @override
  String get captureRecordingViewing => 'Je bekijkt deze opname';

  @override
  String captureRecordedBy(String devices) {
    return 'Opgenomen door $devices';
  }

  @override
  String get captureSourceDesktop => 'Computer';

  @override
  String get renameConversation => 'Naam wijzigen';

  @override
  String captureRecordingsCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count opnamen',
      one: '1 opname',
    );
    return '$_temp0';
  }

  @override
  String get captureSourcePendant => 'Hanger';

  @override
  String get conversationDeveloperTools => 'Ontwikkelaarstools in gesprekken';

  @override
  String get conversationDeveloperToolsDescription =>
      'Toon Gesprek-ID kopiëren en Prompt testen in het menu van een gesprek';

  @override
  String participantsSummary(String name, int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count anderen',
      many: '$count anderen',
      few: '$count anderen',
      one: '1 ander',
    );
    return '$name + $_temp0';
  }

  @override
  String get recordingAndTranscription => 'Opname en transcriptie';

  @override
  String get notificationsAndDisplay => 'Meldingen en weergave';

  @override
  String get helpAndAbout => 'Help en over';

  @override
  String get speakerTagPromptTitle => 'Help Omi stemmen te herkennen';

  @override
  String get speakerTagPromptIsThisYou => 'Was jij dit?';

  @override
  String speakerTagPromptIsThisPerson(String name) {
    return 'Is dit $name?';
  }

  @override
  String get speakerTagPromptWhoIsThis => 'Wie is dit?';

  @override
  String get speakerTagPromptThatsMe => 'Dat ben ik';

  @override
  String get speakerTagPromptNotMe => 'Niet ik';

  @override
  String get speakerTagPromptSomeoneNew => 'Iemand nieuws';

  @override
  String get speakerTagPromptDontKnow => 'Iemand die ik niet ken';

  @override
  String get speakerTagPromptNotSure => 'Weet ik niet';

  @override
  String get speakerTagPromptPlayClip => 'Fragment afspelen';

  @override
  String get speakerTagPromptSaveVoicesTitle => 'Stemmen onthouden van mensen die je een naam geeft';

  @override
  String get speakerTagPromptSaveVoicesBody =>
      'Omi bewaart een kort stemfragment om ze de volgende keer te herkennen. Je kunt dit altijd wijzigen in Instellingen.';

  @override
  String get speakerTagPromptThanks => 'Bedankt! Omi wordt beter in het herkennen van stemmen.';

  @override
  String get speakerTagPromptNameHint => 'Naam';

  @override
  String get speakerTagPromptClipUnavailable => 'Kan dit fragment niet afspelen';

  @override
  String get speakerTagPromptAnswerFailed => 'Opslaan mislukt. Probeer het opnieuw.';

  @override
  String get voiceSettingsAskToTag => 'Vraag me stemmen te taggen';

  @override
  String get voiceSettingsAskToTagSubtitle => 'Af en toe vraagt Omi wie er sprak in je recente gesprekken';

  @override
  String get voiceSettingsSaveOthersSubtitle =>
      'Als je iemand een naam geeft, bewaart Omi een kort stemfragment om diegene de volgende keer te herkennen';

  @override
  String get leaveBlank => 'Leeg laten';

  @override
  String get mcpOAuthSetup =>
      'Voeg op claude.ai een aangepaste connector toe en plak de server-URL. Als Claude om een geavanceerde OAuth Client ID vraagt, gebruik dan de waarde hieronder en laat het geheim leeg — gebruik je MCP API-sleutel nooit als OAuth-geheim.';

  @override
  String get claudeCode => 'Claude Code';

  @override
  String get addToClaudeCodeConfig => 'Toevoegen aan ~/.claude.json';

  @override
  String get claudeDesktopConnectorSetup =>
      'Voeg op Claude Desktop → Settings → Connectors een aangepaste connector toe en plak de server-URL. Als Claude om een geavanceerde OAuth Client ID vraagt, gebruik dan de waarde hieronder en laat het geheim leeg — gebruik je MCP API-sleutel nooit als OAuth-geheim.';

  @override
  String get transcriptionUnavailableRecordingContinues =>
      'Transcripties zijn niet beschikbaar, de opname gaat door op het apparaat en wordt later verwerkt';

  @override
  String transcriptionsPendingFraction(int pending, int total) {
    return 'Transcripties in behandeling $pending/$total';
  }

  @override
  String get captureSourceCall => 'Gesprek';

  @override
  String get captureSourcePhoneMic => 'Telefoonmicrofoon';

  @override
  String captureStatusWithSource(String status, String source) {
    return '$status · $source';
  }

  @override
  String get resume => 'Hervatten';

  @override
  String get finish => 'Afronden';

  @override
  String get pendantPausedResumesWhenYouFinish => 'Hanger gepauzeerd · gaat verder als je klaar bent';

  @override
  String get pendantIsListeningTitle => 'Je hanger luistert';

  @override
  String get oneSourceAtATime => 'Omi neemt steeds van één bron tegelijk op.';

  @override
  String get recordWithPhoneInstead => 'In plaats daarvan met telefoon opnemen';

  @override
  String get pendantPausesUntilYouFinish => 'Hanger pauzeert tot je klaar bent';

  @override
  String get pendantPausesDuringCall => 'Hanger pauzeert tijdens het gesprek';

  @override
  String get keepUsingPendant => 'Hanger blijven gebruiken';

  @override
  String get recordWith => 'Opnemen met';

  @override
  String get moreWaysToRecord => 'Meer manieren om op te nemen';

  @override
  String get openCall => 'Gesprek openen';

  @override
  String get captureRecoveryBannerTitle => 'Omi verzendt geen audio';

  @override
  String get phoneRecordingBlockedByPendantBatch =>
      'Stop Transcribe Later op je hanger voordat je met je telefoon opneemt.';

  @override
  String get captureNotTranscribing => 'Geen transcriptie';

  @override
  String get captureAudioSavedTranscribesLater => 'Audio opgeslagen, later getranscribeerd';

  @override
  String get captureBannerTryReconnect => 'Opnieuw proberen te verbinden';

  @override
  String get captureBannerRetrySync => 'Synchronisatie opnieuw proberen';

  @override
  String get captureWedgeBleExplanation =>
      'De Bluetooth-verbinding met je Omi is vastgelopen, dus audio komt de app niet meer binnen. Omi blijft opnemen op het apparaat en synchroniseert zodra de verbinding herstelt. Opnieuw proberen herstelt de verbinding; als het blijft mislukken, controleer je apparaat onder Instellingen > Apparaat.';

  @override
  String get captureConnecting => 'Verbinden…';

  @override
  String get captureNoAudioDetail => 'De hanger is verbonden, maar er bereikt geen audio je telefoon';

  @override
  String get captureIngressNeedsReconnect => 'Audio bereikt de app niet — verbind je Omi opnieuw';

  @override
  String get captureIngressNeedsReconnectExplanation =>
      'De app kan geen audio meer ontvangen van het Omi-apparaat en kon de verbinding niet automatisch herstellen. Koppel het apparaat los en opnieuw — via de apparaatinstellingen of door het uit en weer aan te zetten. Audio die op het apparaat is opgeslagen, wordt later gesynchroniseerd.';

  @override
  String get captureStillRecording => 'Neemt nog op';

  @override
  String get captureMicInUseElsewhere => 'Microfoon in gebruik door andere app';

  @override
  String get captureMicInterruptedDetail =>
      'Een gesprek of andere app gebruikt de microfoon, dus Omi kan nu niet luisteren. Omi gaat vanzelf verder zodra de microfoon vrij is. Alles wat eerder is opgenomen, is veilig.';

  @override
  String get captureCustomSttUnreachableDetail =>
      'Je eigen spraak-naar-tekstdienst is niet bereikbaar. Omi bewaart de audio op deze telefoon en verstuurt die zodra de dienst terug is. Er gaat niets verloren.';

  @override
  String get captureStarting => 'Starten…';

  @override
  String get capturePhoneStorageFull => 'Telefoonopslag vol';

  @override
  String get captureStorageAlmostFull => 'Opslag bijna vol';

  @override
  String participantsSummaryUncounted(String name) {
    return '$name en anderen';
  }

  @override
  String get deviceOnboardingVoiceReplyTitle => 'Luister naar Omi\'s antwoorden';

  @override
  String get deviceOnboardingVoiceReplySample => 'Begrepen. Je volgende vergadering begint over twintig minuten.';

  @override
  String get deviceOnboardingAllSetTitle => 'Alles is ingesteld';

  @override
  String get deviceOnboardingAllSetSubtitle => 'Tik op een rij om deze te bekijken of te wijzigen.';

  @override
  String get deviceOnboardingAllSetSinglePressBadge => '1×';

  @override
  String get deviceOnboardingAllSetDoublePressBadge => '2×';

  @override
  String get deviceOnboardingVoiceReplySubtitle =>
      'Wanneer u met de knop vraagt, kan Omi het antwoord hardop voorlezen.';

  @override
  String get deviceOnboardingVoiceReplyPreviewIdle => 'Luister naar je laatste antwoord';

  @override
  String get deviceOnboardingVoiceReplyPreviewPlaying => 'Je laatste antwoord afspelen...';

  @override
  String deviceOnboardingVoiceReplyPreviewThroughDevice(String device) {
    return 'Via $device';
  }

  @override
  String get deviceOnboardingVoiceReplyPreviewThroughPhoneSpeaker => 'Via de telefoonluidspreker';

  @override
  String get deviceOnboardingVoiceReplyPreviewThroughCurrentOutput => 'Via de huidige audio-uitvoer';

  @override
  String get deviceOnboardingVoiceReplyOffDescription => 'Antwoorden blijven op het scherm. Er wordt niets gesproken.';

  @override
  String get deviceOnboardingVoiceReplyHeadphonesDescription =>
      'Privé. Spreekt alleen via AirPods, Bluetooth of bedrade hoofdtelefoons.';

  @override
  String get deviceOnboardingVoiceReplyAlwaysDescription =>
      'Gebruikt de telefoonluidspreker als er geen hoofdtelefoon is aangesloten.';

  @override
  String get deviceOnboardingVoiceReplyStatusOff => 'Omi blijft stil. Antwoorden verschijnen nog steeds in de app.';

  @override
  String deviceOnboardingVoiceReplyStatusHeadphonesConnected(String device) {
    return '$device aangesloten. Omi zal hier spreken.';
  }

  @override
  String get deviceOnboardingVoiceReplyStatusHeadphonesDisconnected =>
      'Geen hoofdtelefoon aangesloten. Omi blijft stil totdat u er een paar aansluit.';

  @override
  String deviceOnboardingVoiceReplyStatusAlwaysHeadphones(String device) {
    return 'Speelt via $device.';
  }

  @override
  String get deviceOnboardingVoiceReplyStatusAlwaysSpeaker =>
      'Wordt hardop afgespeeld via de luidspreker van de telefoon.';

  @override
  String deviceOnboardingVoiceReplySettingsHint(String settings, String voiceResponse) {
    return 'Je kunt dit op elk moment wijzigen via $settings ›$voiceResponse';
  }

  @override
  String deviceOnboardingAllSetReplayHint(String settings, String deviceSettings, String deviceTutorial) {
    return 'Speel deze tour op elk gewenst moment opnieuw af in $settings › $deviceSettings › $deviceTutorial';
  }

  @override
  String get deviceOnboardingVoiceReplyGenericHeadphones => 'Koptelefoon';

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
  String get usageMinutes => 'minuten';

  @override
  String get usageWords => 'Words';

  @override
  String get usageTasks => 'Taken';

  @override
  String get usageMonth => 'Deze maand';

  @override
  String get usageYear => 'Dit jaar';

  @override
  String get usageAll => 'Altijd';

  @override
  String get usageNow => 'now';

  @override
  String get usageChatThisMonth => 'Chat this month';

  @override
  String get appearance => 'Uiterlijk';

  @override
  String get appearanceSystem => 'Systeem';

  @override
  String get appearanceLight => 'Licht';

  @override
  String get appearanceDark => 'Donker';

  @override
  String get chatDiscardRecording => 'Verwerpen';

  @override
  String get voiceQuestionNoSpeech => 'Dat heb ik niet verstaan — probeer het opnieuw';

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
  String get feedbackGiveFeedback => 'Feedback geven';

  @override
  String get feedbackAllGood => 'Alles goed';

  @override
  String get feedbackChatWithUs => 'Meer te melden? Chat met ons';

  @override
  String get feedbackReasonSummaryInaccurate => 'Niet nauwkeurig';

  @override
  String get feedbackReasonSummaryIncomplete => 'Onvolledig';

  @override
  String get feedbackReasonSummaryIrrelevant => 'Niet relevant';

  @override
  String get feedbackReasonSummaryWrongContext => 'Verkeerde context';

  @override
  String get feedbackReasonSummaryOther => 'Iets anders';

  @override
  String get feedbackReasonRecordingMissingAudio => 'Audio ontbreekt';

  @override
  String get feedbackReasonRecordingPoorTranscription => 'Slechte transcriptie';

  @override
  String get feedbackReasonRecordingWrongSpeaker => 'Verkeerde spreker';

  @override
  String get feedbackReasonRecordingDelayedOrStuck => 'Vertraagd of vastgelopen';

  @override
  String get feedbackReasonRecordingFragmentedOrDuplicated => 'Gefragmenteerd of gedupliceerd';

  @override
  String get feedbackReasonRecordingOther => 'Iets anders';

  @override
  String get searchPeople => 'Personen zoeken';

  @override
  String addQueryAsNewPerson(String query) {
    return '\"$query\" toevoegen als nieuwe persoon';
  }

  @override
  String showAllPeople(int count) {
    return 'Alle $count personen weergeven';
  }

  @override
  String chatGreeting(String name) {
    return 'Hoi $name, vraag maar raak';
  }

  @override
  String get activity => 'Activiteit';

  @override
  String get places => 'Plaatsen';

  @override
  String get recaps => 'Samenvattingen';

  @override
  String get recent => 'Recent';

  @override
  String get searchPartialFailure => 'Sommige resultaten konden niet worden geladen';

  @override
  String get peopleSearchPlaceholder => 'Zoek mensen';

  @override
  String get peopleNotHeardYet => 'Nog niet gehoord';

  @override
  String get peopleRecent => 'Recent';

  @override
  String get deletePeopleMessage =>
      'Hiermee worden hun stemsamples verwijderd. Dit kan niet ongedaan worden gemaakt. Hun uitspraken in eerdere gesprekken worden naamloze sprekers.';

  @override
  String get personTalkTime => 'Spreektijd';

  @override
  String get personLastHeard => 'Laatst gehoord';

  @override
  String deletePeopleTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count personen verwijderen?',
      one: '1 persoon verwijderen?',
    );
    return '$_temp0';
  }

  @override
  String get peopleFilterNeedsVoice => 'Stem nodig';

  @override
  String peopleCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count personen',
      one: '1 persoon',
    );
    return '$_temp0';
  }

  @override
  String get noMatchingPeople => 'Geen Overeenkomende Personen';

  @override
  String get deselectAll => 'Alles Deselecteren';

  @override
  String get voiceRecognitionSettings => 'Stemherkenning';

  @override
  String get greetingMorning => 'Goedemorgen';

  @override
  String get greetingAfternoon => 'Goedemiddag';

  @override
  String get greetingEvening => 'Goedenavond';

  @override
  String greetingWithName(String greeting, String name) {
    return '$greeting, $name';
  }

  @override
  String get whatDoYouWantToKnow => 'Wat wil je weten?';

  @override
  String get askSuggestDecide => 'Wat heb ik vandaag besloten?';

  @override
  String get askSuggestOwe => 'Wat ben ik mensen nog verschuldigd?';

  @override
  String get askSuggestNotice => 'Wat viel Omi op?';

  @override
  String get pastChats => 'Eerdere chats';

  @override
  String get newChat => 'Nieuwe chat';

  @override
  String get startFresh => 'Opnieuw beginnen';

  @override
  String get noPastChats => 'Je chats met Omi verschijnen hier.';

  @override
  String get deleteChatQuestion => 'Deze chat verwijderen?';

  @override
  String get deleteChatMessage => 'Hij verdwijnt voorgoed uit eerdere chats.';

  @override
  String get deleteChat => 'Chat verwijderen';

  @override
  String get appsAskWith => 'Omi vragen met';

  @override
  String conversationsTodayCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count gesprekken vandaag.',
      one: '1 gesprek vandaag.',
      zero: 'Vandaag geen gesprekken.',
    );
    return '$_temp0';
  }

  @override
  String get meetingScreenshotsTitle => 'Wat er op het scherm stond';

  @override
  String get meetingScreenshotFallbackCaption => 'Schermafbeelding van deze vergadering';

  @override
  String get deleteMeetingScreenshotTitle => 'Schermafbeelding verwijderen?';

  @override
  String get deleteMeetingScreenshotMessage =>
      'Hiermee wordt de schermafbeelding uit de notitie van deze vergadering verwijderd. Dit kan niet ongedaan worden gemaakt.';

  @override
  String get conversationSummaryFailed => 'Samenvatting mislukt';

  @override
  String get reconnectionsRecent => 'Herverbindingen (laatste 7 dagen)';

  @override
  String get failedConnections => 'Mislukte verbindingen';

  @override
  String get failedConnectionsRecent => 'Mislukte verbindingen (laatste 7 dagen)';

  @override
  String diagnosticsCountSincePairing(int count) {
    return '$count sinds koppeling';
  }

  @override
  String get peopleFilterLowConfidence => 'Lage zekerheid';

  @override
  String get peopleFilterPinned => 'Vastgezet';

  @override
  String peoplePinnedCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count vastgezet',
      one: '1 vastgezet',
    );
    return '$_temp0';
  }

  @override
  String get confidenceConfirmed => 'Bevestigd';

  @override
  String get confidenceLikely => 'Waarschijnlijk';

  @override
  String get confidenceUnverified => 'Niet geverifieerd';

  @override
  String confidenceMeterLabel(String level) {
    return 'Zekerheid: $level';
  }

  @override
  String confidenceReasonLabeled(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Je hebt $count keer gelabeld',
      one: 'Je hebt één keer gelabeld',
    );
    return '$_temp0';
  }

  @override
  String confidenceReasonPicked(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Gekozen in $count suggesties',
      one: 'Gekozen in 1 suggestie',
    );
    return '$_temp0';
  }

  @override
  String confidenceReasonAutoConfirmed(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Je hebt $count automatische labels bevestigd',
      one: 'Je hebt 1 automatisch label bevestigd',
    );
    return '$_temp0';
  }

  @override
  String get confidenceReasonAutoOnly => 'Automatisch gelabeld, nog niet bevestigd';

  @override
  String get confidenceReasonNeverConfirmed => 'Nooit bevestigd';

  @override
  String get confidenceReasonCorrected => 'Je hebt de match gecorrigeerd';

  @override
  String get confidenceReasonVoiceReady => 'stem opgeslagen';

  @override
  String get confidenceReasonNeedsVoice => 'nog geen stemvoorbeeld';

  @override
  String get confidenceReasonNotHeard => 'nog niet gehoord';

  @override
  String get confidenceSheetTitle => 'Zekerheid';

  @override
  String confidenceSummaryConfirmed(String name) {
    return 'Omi herkent de stem van $name, en je hebt dat bevestigd.';
  }

  @override
  String confidenceSummaryLikely(String name) {
    return 'Omi herkent de stem van $name meestal, maar je hebt het maar een paar keer bevestigd.';
  }

  @override
  String confidenceSummaryUnverified(String name) {
    return 'Je hebt $name nog niet gelabeld of bevestigd, dus Omi weet niet zeker of het hun stem kent.';
  }

  @override
  String get confidenceEvidenceHeader => 'Bewijs';

  @override
  String evidenceManualLabels(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Door jou gelabeld in $count gesprekken',
      one: 'Door jou gelabeld in 1 gesprek',
    );
    return '$_temp0';
  }

  @override
  String evidenceCardConfirms(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Ja op $count suggesties',
      one: 'Ja op 1 suggestie',
    );
    return '$_temp0';
  }

  @override
  String evidenceCardPicks(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Gekozen in $count suggesties',
      one: 'Gekozen in 1 suggestie',
    );
    return '$_temp0';
  }

  @override
  String evidenceAutoConfirmed(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Je hebt $count automatische labels bevestigd',
      one: 'Je hebt 1 automatisch label bevestigd',
    );
    return '$_temp0';
  }

  @override
  String evidenceAutoCorrected(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Je hebt $count automatische labels naar iemand anders veranderd',
      one: 'Je hebt 1 automatisch label naar iemand anders veranderd',
    );
    return '$_temp0';
  }

  @override
  String evidenceAutoUnconfirmed(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count automatische labels nog niet bevestigd',
      one: '1 automatisch label nog niet bevestigd',
    );
    return '$_temp0';
  }

  @override
  String get evidenceVoiceReady => 'Stemvoorbeeld klaar';

  @override
  String get evidenceNoVoice => 'Nog geen stemvoorbeeld';

  @override
  String get evidenceNotHeard => 'Nog niet gehoord in een gesprek';

  @override
  String get evidenceNothing => 'Je hebt deze persoon nog niet gelabeld of bevestigd';

  @override
  String get effectCountsALot => 'Helpt veel';

  @override
  String get effectCounts => 'Helpt';

  @override
  String get effectCountsALittle => 'Helpt een beetje';

  @override
  String get effectBarelyCounts => 'Helpt nauwelijks';

  @override
  String get effectCountsAgainst => 'Schaadt';

  @override
  String get effectNeeded => 'Nodig voor Bevestigd';

  @override
  String get confidenceToReachConfirmed => 'Om Bevestigd te bereiken';

  @override
  String confidenceNextVoice(String name) {
    return 'Omi heeft ook een stemvoorbeeld van $name nodig. Label deze persoon met “Stemmen onthouden” aan.';
  }

  @override
  String confidenceIsConfirmed(String name) {
    return '$name is bevestigd. Je hoeft verder niets te doen.';
  }

  @override
  String get confidenceFootnote =>
      'Labels en bevestigingen van jou tellen het zwaarst. Automatische labels tellen weinig tot je ze bevestigt.';

  @override
  String get personWhyConfidence => 'Waarom?';

  @override
  String pinPersonTitle(String name) {
    return '$name vastzetten';
  }

  @override
  String get pinAction => 'Vastzetten';

  @override
  String get unpinAction => 'Losmaken';

  @override
  String personPinnedToast(String name) {
    return '$name vastgezet';
  }

  @override
  String personUnpinnedToast(String name) {
    return '$name losgemaakt';
  }

  @override
  String whyConfidenceMenu(String level) {
    return 'Waarom $level?';
  }

  @override
  String deletePersonNamedTitle(String name) {
    return '$name verwijderen?';
  }

  @override
  String deletePinnedPersonMessage(String name) {
    return '$name is vastgezet. De stemvoorbeelden worden verwijderd, Omi herkent deze persoon niet meer en in eerdere transcripties verschijnt die als een naamloze spreker. Dit kan niet ongedaan worden gemaakt.';
  }

  @override
  String deleteNamedPerson(String name) {
    return '$name verwijderen';
  }

  @override
  String cleanUpUnsureCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count mensen waarvan Omi het niet zeker weet',
      one: '1 persoon waarvan Omi het niet zeker weet',
    );
    return '$_temp0';
  }

  @override
  String get cleanUpBannerBody =>
      'Meestal verkeerd verstane namen. Bekijk ze en verwijder de namen die niet echt zijn.';

  @override
  String get reviewAction => 'Bekijken';

  @override
  String get cleanUpTitle => 'Opruimen';

  @override
  String cleanUpLead(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          'Omi weet het niet zeker bij deze $count mensen. De meeste zijn namen die verkeerd zijn verstaan in transcripties. Vink uit wie je wilt behouden.',
      one: 'Omi weet het niet zeker bij deze persoon. Vink uit om te behouden.',
    );
    return '$_temp0';
  }

  @override
  String get cleanUpPinnedNote => 'Vastgezette mensen worden nooit meegenomen bij Opruimen.';

  @override
  String deletePeopleCountAction(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count mensen verwijderen',
      one: '1 persoon verwijderen',
    );
    return '$_temp0';
  }

  @override
  String peopleDeletedToast(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count mensen verwijderd',
      one: '1 persoon verwijderd',
    );
    return '$_temp0';
  }

  @override
  String get cleanUpNothingTitle => 'Niets om op te ruimen';

  @override
  String get cleanUpNothingMessage => 'Omi is op dit moment over niemand onzeker.';

  @override
  String get selectAllSkipsPinned =>
      'Alles selecteren slaat vastgezette mensen over. Verwijder ze één voor één vanaf hun pagina.';

  @override
  String get pinnedNotSelectable => 'Vastgezet, niet te selecteren';

  @override
  String get ignoredVoicesTitle => 'Genegeerde stemmen';

  @override
  String get ignoredVoicesSubtitle => 'Tv, podcasts en andere stemmen die je hebt gemarkeerd als “Geen persoon”';

  @override
  String get ignoredVoicesEmpty => 'Geen genegeerde stemmen';

  @override
  String get restoreAction => 'Herstellen';

  @override
  String get voiceRestoredToast => 'Omi kan opnieuw naar deze stem vragen';

  @override
  String get speakerTagPromptSomeoneElse => 'Iemand anders…';

  @override
  String get speakerTagPromptNotAPerson => 'Geen persoon';

  @override
  String get speakerTagPromptNotSureAction => 'Weet ik niet';

  @override
  String get speakerTagPromptThatsMeAction => 'Dat ben ik';

  @override
  String get speakerTagPromptClosestVoices => 'Dichtstbijzijnde stemmen';

  @override
  String get speakerTagPromptRecentPeople => 'Mensen met wie je recent hebt gepraat';

  @override
  String get voiceMatchClose => 'Sterke match';

  @override
  String get voiceMatchPossible => 'Mogelijke match';

  @override
  String get voiceMatchWeak => 'Zwakke match';

  @override
  String voiceMatchMeterLabel(String level) {
    return 'Stemmatch: $level';
  }

  @override
  String get speakerTagPromptHintIdentify => 'Je antwoord helpt Omi deze stem de volgende keer te herkennen.';

  @override
  String get speakerTagPromptHintOwner => 'Je antwoord labelt alleen het afgespeelde fragment.';

  @override
  String speakerTagPromptSavedAs(String name) {
    return 'Opgeslagen als $name';
  }

  @override
  String get speakerTagPromptSavedAsYou => 'Opgeslagen als jij';

  @override
  String get speakerTagPromptIgnoredNote => 'Omi vraagt niet meer naar deze stem';

  @override
  String speakerTagPromptLabeledToast(String name) {
    return 'Gelabeld als $name';
  }

  @override
  String get speakerTagPromptLabeledYouToast => 'Gelabeld als jij';

  @override
  String get speakerTagPromptNotAPersonToast => 'Gemarkeerd als geen persoon';

  @override
  String get speakerTagPromptRejectedToast => 'Label verwijderd';

  @override
  String get whoIsItTitle => 'Wie is het?';

  @override
  String get newPersonEllipsis => 'Nieuwe persoon…';

  @override
  String addNamedPersonAction(String name) {
    return 'Voeg “$name” toe';
  }

  @override
  String get everyoneHeader => 'Iedereen';

  @override
  String speakerSuggestionChip(String name) {
    return '$name?';
  }

  @override
  String get speakerSuggestionAppliesToSpeaker => 'Geldt voor elke regel van deze spreker';

  @override
  String get collapseAction => 'Samenvouwen';

  @override
  String get speakerTagPromptNotMeAction => 'Niet ik';

  @override
  String confidenceNextLabels(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Label ze in nog $count gesprekken.',
      one: 'Label ze in nog 1 gesprek.',
    );
    return '$_temp0';
  }

  @override
  String siriShortcutsSetupHint(String askPhrase, String questionPhrase) {
    return 'Zet Omi aan in Sneltoetsen → Siri. Zeg “$askPhrase” of “$questionPhrase” en stel daarna je vraag.';
  }

  @override
  String siriShortcutsSearchHint(String searchPhrase) {
    return ' Je kunt ook “$searchPhrase for what I did today” zeggen.';
  }

  @override
  String get updateOmi => 'Werk Omi bij';

  @override
  String updateVersionReady(String version) {
    return 'Versie $version is klaar';
  }

  @override
  String updateReadyToast(String version) {
    return 'Omi $version is klaar';
  }

  @override
  String get updateAvailableTitle => 'Update beschikbaar';

  @override
  String get updateAvailableMessage => 'Er staat een nieuwe versie van Omi klaar, met oplossingen en verbeteringen.';

  @override
  String get updateRequiredTitle => 'Update vereist';

  @override
  String get updateRequiredMessage =>
      'Deze versie van Omi wordt niet meer ondersteund. Update om te blijven opnemen en synchroniseren.';

  @override
  String get exportingAllData =>
      'Je gegevens worden geëxporteerd… Houd Omi open; grote accounts kunnen enkele minuten duren.';

  @override
  String transcriptSpeakerCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count sprekers',
      one: '1 spreker',
    );
    return '$_temp0';
  }

  @override
  String get autoRemoveSyncedCopiesTitle => 'Gesynchroniseerde kopieën automatisch verwijderen';

  @override
  String autoRemoveSyncedCopiesDays(int days) {
    return 'Gesynchroniseerde kopieën worden na $days dagen verwijderd';
  }

  @override
  String autoRemoveSyncedCopiesDescription(int days) {
    return 'Verwijdert lokale kopieën $days dagen na synchronisatie. Cloudkopieën blijven bewaard.';
  }

  @override
  String speakerLabelLinesLabeled(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count regels gelabeld',
      one: '1 regel gelabeld',
    );
    return '$_temp0';
  }

  @override
  String speakerLabelVoiceStatus(String state) {
    String _temp0 = intl.Intl.selectLogic(
      state,
      {
        'learned': 'Stem geleerd',
        'pending': 'Stem leren…',
        'disabled': 'Stem opslaan staat uit',
        'other': 'Stem nog niet geleerd',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerLabelVoiceDetail(String state, String name) {
    String _temp0 = intl.Intl.selectLogic(
      state,
      {
        'learned': 'Omi herkent $name de volgende keer.',
        'pending': 'Dit duurt een paar seconden.',
        'disabled': 'Zet stemmen opslaan aan in Instellingen zodat Omi $name kan herkennen.',
        'other': 'Omi heeft meer duidelijke spraak van $name nodig en blijft het proberen.',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerLabelEarlierMatches(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Gevonden in $count eerdere gesprekken',
      one: 'Gevonden in 1 eerder gesprek',
    );
    return '$_temp0';
  }

  @override
  String speakerLabelText(String part, String name) {
    String _temp0 = intl.Intl.selectLogic(
      part,
      {
        'likely': 'Waarschijnlijk',
        'soundsLike': 'Klinkt als $name',
        'notPerson': 'Niet $name',
        'alsoTitle': 'Is dit ook $name?',
        'alsoBody': 'Omi heeft dezelfde stem in eerdere gesprekken gevonden.',
        'confirmed': 'Je hebt dit label bevestigd',
        'other': 'Bekijken',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerLabelTalkTime(String duration) {
    return '$duration van deze stem';
  }

  @override
  String get findDeviceNoneTitle => 'We konden je Omi niet vinden';

  @override
  String get findDeviceNoneMessage => 'Zet hem aan en houd hem bij je telefoon.';

  @override
  String get startupFailedDetails => 'Details';

  @override
  String get couldNotLoadApiKeys => 'API-sleutels konden niet worden geladen.';

  @override
  String get speakerTagPromptNoAction => 'Nee…';

  @override
  String get diagnosticsRightNow => 'Op dit moment';

  @override
  String get diagnosticsLast7Days => 'Laatste 7 dagen';

  @override
  String get diagnosticsConnectedFor => 'Verbonden sinds';

  @override
  String get diagnosticsVerdictReconnects => 'Maakt zelf opnieuw verbinding';

  @override
  String diagnosticsVerdictReconnectsDetail(String duration) {
    return 'Korte onderbrekingen, elke keer na ongeveer $duration terug';
  }

  @override
  String get diagnosticsVerdictNoDrops => 'Geen onderbrekingen deze week';

  @override
  String get diagnosticsVerdictTrouble => 'Problemen met verbinden';

  @override
  String diagnosticsVerdictTroubleDetail(int count) {
    return 'Mislukte verbindingen in de afgelopen 24 uur: $count';
  }

  @override
  String get diagnosticsDrops => 'Onderbrekingen';

  @override
  String diagnosticsDropsPerHour(int count) {
    return 'ongeveer $count per uur';
  }

  @override
  String get diagnosticsLongestGap => 'Langste onderbreking';

  @override
  String diagnosticsSincePairingSummary(int drops, int failed) {
    return 'Sinds koppelen: $drops herverbindingen, $failed mislukte verbindingen.';
  }

  @override
  String diagnosticsLastDuration(String duration) {
    return 'Laatste $duration';
  }

  @override
  String get chatReplyOffline => 'Kan geen verbinding maken. Controleer je verbinding en probeer het opnieuw.';

  @override
  String get chatReplyServerError => 'Er is iets misgegaan aan onze kant. Probeer het opnieuw.';

  @override
  String get chatReplyTimeout => 'De reactie duurde te lang. Probeer het opnieuw.';

  @override
  String get chatReplyNotSignedIn => 'Je bent niet ingelogd. Log in en probeer het opnieuw.';

  @override
  String get chatAppsLoadFailed => 'Chat-apps konden niet worden geladen. Probeer het opnieuw.';

  @override
  String get assistantVoiceSettingsTitle => 'Stem';

  @override
  String get assistantVoice => 'Stem van assistent';

  @override
  String get voiceSharedAcrossDevices => 'Je stemkeuze wordt gedeeld tussen mobiel en desktop.';

  @override
  String get readChatRepliesAloud => 'Chatantwoorden hardop voorlezen';

  @override
  String get readChatRepliesAloudDescription => 'Spreekt alleen als Spraakantwoord dit toestaat.';

  @override
  String get voicePreviewSample => 'Hoi, ik ben Omi. Dit is mijn stem.';

  @override
  String get peopleStatsIncomplete => 'De aantallen zijn mogelijk onvolledig.';

  @override
  String get previousDay => 'Vorige dag';

  @override
  String get nextDay => 'Volgende dag';

  @override
  String noTasksOnDate(Object date) {
    return 'Geen taken op $date';
  }

  @override
  String get reprocessingConversationProgress => 'Gesprek wordt opnieuw verwerkt…';

  @override
  String get conversationReprocessed => 'Gesprek bijgewerkt';

  @override
  String get loadingTranscript => 'Transcript laden…';

  @override
  String get transcriptLoadFailed => 'Kan het transcript niet laden.';

  @override
  String get processingConversationProgress => 'Gesprek wordt verwerkt…';

  @override
  String get conversationProcessingFailedMessage => 'Dit gesprek kon niet worden verwerkt.';

  @override
  String get waitForReprocessing => 'Wacht tot het opnieuw verwerken klaar is.';

  @override
  String get unnamedSpeakerLabel => 'Spreker';

  @override
  String get unresolvedSpeakersNotice => 'Sprekerlabels komen mogelijk niet overeen tussen de opnames in dit gesprek.';

  @override
  String get unresolvedSpeakersTitle => 'Over sprekerlabels';

  @override
  String get unresolvedSpeakersMessage =>
      'Omi kon de andere stemmen niet uit elkaar houden over opnames heen. Tik op een sprekerlabel om te benoemen wie er spreekt.';

  @override
  String get nameSpeakerTitle => 'Spreker benoemen';

  @override
  String get playbackPreparingAudio => 'Audio wordt voorbereid…';

  @override
  String get playbackBackToCurrent => 'Terug naar huidige';

  @override
  String get playbackAudioUnavailable => 'Audio niet beschikbaar';

  @override
  String get playbackAudioLoadFailed => 'Audio kon niet worden geladen';

  @override
  String get playbackAudioNetworkFailed => 'Controleer verbinding';

  @override
  String get dismiss => 'Verbergen';

  @override
  String get showOnLockScreen => 'Toon op vergrendelscherm';

  @override
  String get accountDeletionInProgressSignInAgain =>
      'Dit account wordt verwijderd. Log in met een ander account, of wacht een paar minuten en probeer het opnieuw.';

  @override
  String get onboardingSetupTitle => 'Je Omi wordt ingesteld';

  @override
  String get onboardingSetupSubtitle => 'Geef Omi even de tijd om te personaliseren';

  @override
  String get onboardingSetupStepWorkspace => 'Je werkruimte wordt voorbereid';

  @override
  String get onboardingSetupStepLanguage => 'Transcriptie wordt afgestemd op jouw taal';

  @override
  String get onboardingSetupStepMemory => 'Je geheugen wordt ingesteld';

  @override
  String get onboardingSetupStepDevices => 'Je apparaten worden verbonden';

  @override
  String get onboardingSetupStepPersonalize => 'Je ervaring wordt gepersonaliseerd';

  @override
  String get onboardingRatingPromptTitle => 'Bevalt Omi je?';

  @override
  String get onboardingRatingPromptYes => 'Ja';

  @override
  String get onboardingRatingPromptNo => 'Nee';

  @override
  String get partialRecording => 'Gedeeltelijke opname';

  @override
  String get importTranscriptFiles => 'Transcriptiebestanden';

  @override
  String get importTranscriptFilesDescription =>
      'Selecteer SRT-, VTT- of TXT-transcripties, of een ZIP met deze bestanden';

  @override
  String get importTooManyAttempts => 'Te veel imports op dit moment. Probeer het later opnieuw.';

  @override
  String get importFileTooLarge => 'Dit bestand is te groot om te importeren.';

  @override
  String get importUnsupportedFileType => 'Dit bestandstype kan niet worden geïmporteerd.';

  @override
  String get reviewTitle => 'Beoordeling';

  @override
  String get reviewEntryTitle => 'Vragen voor jou';

  @override
  String reviewRemaining(int count) {
    return 'Nog $count';
  }

  @override
  String get reviewQuestionSpeaker => 'Wie zei dit?';

  @override
  String reviewQuestionSamePerson(String name) {
    return 'Dezelfde persoon als “$name”?';
  }

  @override
  String get reviewSpellingContext => 'Gesprekscontext';

  @override
  String get reviewQuestionSpelling => 'Hoe schrijf je dit?';

  @override
  String get reviewPlayClip => 'Fragment afspelen';

  @override
  String get reviewStopClip => 'Fragment stoppen';

  @override
  String get reviewOpenDetailsHint => 'Opent details';

  @override
  String get reviewAnswerMe => 'Ik';

  @override
  String get reviewAnswerOther => 'Anders';

  @override
  String get reviewAddTask => 'Taak toevoegen';

  @override
  String get reviewAnswerFailed => 'Je antwoord kon niet worden opgeslagen. Probeer het opnieuw.';

  @override
  String reviewAnswersConversations(int count) {
    return 'Dit antwoord labelt $count gesprekken';
  }

  @override
  String get reviewUnknownSpeaker => 'Onbekende spreker';

  @override
  String get reviewNewPersonName => 'Hun naam';

  @override
  String get reviewSomeoneElse => 'Iemand anders…';

  @override
  String get reviewConfirm => 'Bevestigen';

  @override
  String reviewConfirmPerson(String name) {
    return '$name bevestigen';
  }

  @override
  String get reviewNotSure => 'Weet ik niet';

  @override
  String get reviewOpenConversation => 'Gesprek';

  @override
  String get reviewTaskField => 'Taak';

  @override
  String get reviewDue => 'Deadline';

  @override
  String get reviewNoDate => 'Geen';

  @override
  String get reviewProject => 'Project';

  @override
  String get reviewReasonAlreadyDone => 'Al gedaan';

  @override
  String get reviewReasonNotMine => 'Niet van mij';

  @override
  String get reviewReasonNotUseful => 'Niet nuttig';

  @override
  String get reviewYesMerge => 'Ja, samenvoegen';

  @override
  String reviewConversationCount(int count) {
    return 'Gesprekken: $count';
  }

  @override
  String get reviewSpellingCustom => 'Typ het';

  @override
  String get reviewLoadFailed => 'Je vragen konden niet worden geladen.';

  @override
  String get reviewCaughtUpTitle => 'Niets om te beantwoorden';

  @override
  String get reviewCaughtUpBody => 'Omi vraagt hier alleen iets als het je nodig heeft.';

  @override
  String get reviewRecentChanges => 'Recente wijzigingen';

  @override
  String get reviewChangeAfter => 'Na';

  @override
  String get reviewChangeBefore => 'Voor';

  @override
  String get reviewChangeRemoved => 'Verwijderd uit de actieve lijst';

  @override
  String get reviewChangesIntro =>
      'Wat Omi de afgelopen 30 dagen zelf heeft gewijzigd. Maak alles ongedaan wat niet klopt.';

  @override
  String get reviewChangeUndone => 'Ongedaan gemaakt. Omi doet dit niet uit zichzelf opnieuw.';

  @override
  String get reviewChangeFailed => 'Deze wijziging kon niet worden bijgewerkt. Probeer het opnieuw.';

  @override
  String get reviewChangesLoadFailed => 'Recente wijzigingen konden niet worden geladen.';

  @override
  String get reviewNoChangesTitle => 'Nog geen wijzigingen';

  @override
  String get reviewNoChangesBody => 'Als Omi je notities opruimt, verschijnen de wijzigingen hier.';

  @override
  String get reviewChangesSectionTerms => 'Namen en termen';

  @override
  String get reviewChangesSectionTitles => 'Titels en samenvattingen';

  @override
  String get reviewChangesSectionOther => 'Overige wijzigingen';

  @override
  String get reviewChangeUndoAll => 'Alles ongedaan maken';

  @override
  String get reviewChangeViewConversation => 'Gesprek bekijken';

  @override
  String reviewChangesUndoPartial(int failed, int total) {
    return '$failed van $total konden niet ongedaan worden gemaakt. Probeer het opnieuw.';
  }

  @override
  String get reviewShowMore => 'Meer tonen';

  @override
  String get entityKeptCurrent => 'Actueel gehouden door Omi';

  @override
  String get entityNotRight => 'Klopt dit niet?';

  @override
  String get entityCorrectionTitle => 'Wat klopt er niet?';

  @override
  String get entityCorrectionHint => 'Vertel Omi wat er moet worden aangepast';

  @override
  String get entityCorrectionSaved => 'Bedankt. Omi past het aan.';

  @override
  String get entityCorrectionFailed => 'Je correctie kon niet worden verzonden. Probeer het opnieuw.';

  @override
  String get entityLoadFailed => 'Deze pagina kon niet worden geladen.';

  @override
  String get entityProject => 'Project';

  @override
  String get entityProjects => 'Projecten';

  @override
  String get entityDecisions => 'Besluiten';

  @override
  String get entityOpenTasks => 'Open taken';

  @override
  String get entityOpenThreads => 'Open onderwerpen';

  @override
  String entityWaitingOn(String name) {
    return 'Wachten op $name';
  }

  @override
  String entityDue(String date) {
    return 'Deadline $date';
  }

  @override
  String get entityWhatOmiKnows => 'Wat Omi weet';

  @override
  String get entityRecentConversations => 'Recente gesprekken';

  @override
  String get tasksNoProject => 'Geen project';

  @override
  String get tasksGroupByProject => 'Groeperen op project';

  @override
  String get tasksGroupByDate => 'Groeperen op datum';

  @override
  String get dreamReportTitle => 'Dream-rapport';

  @override
  String get dreamReportLiveBanner => 'Dream past deze wijzigingen zelf toe. Maak ze ongedaan in Recente wijzigingen.';

  @override
  String get dreamReportRunNow => 'Nu uitvoeren';

  @override
  String get dreamReportRunLimit => 'Geen handmatige runs meer vandaag';

  @override
  String get dreamReportRunInProgress => 'Er loopt al een ronde. Probeer het over een minuut opnieuw.';

  @override
  String get dreamReportRunFailed => 'Dream kon niet worden uitgevoerd. Probeer het opnieuw.';

  @override
  String get dreamReportIdle => 'Nog niets nieuws om te bekijken.';

  @override
  String get dreamReportLoadFailed => 'Het Dream-rapport kon niet worden geladen.';

  @override
  String get dreamReportEmptyTitle => 'Nog geen rondes';

  @override
  String get dreamReportEmptyBody =>
      'Dream voert op de achtergrond een ronde uit zodra er nieuwe activiteit is opgebouwd, of telkens als je op Nu uitvoeren tikt.';

  @override
  String get dreamReportScheduled => 'Gepland';

  @override
  String get dreamReportManual => 'Handmatig';

  @override
  String dreamReportFailed(String error) {
    return 'Mislukt ($error)';
  }

  @override
  String get dreamReportTimedOut => 'Gestopt bij de tijdslimiet';

  @override
  String get dreamReportNothingFound => 'Niets te herstellen';

  @override
  String get dreamReportWouldFix => 'Zou herstellen';

  @override
  String get dreamReportFixed => 'Hersteld';

  @override
  String get dreamReportWouldAsk => 'Zou je vragen';

  @override
  String get dreamReportWouldSuggestTasks => 'Zou taken voorstellen';

  @override
  String get dreamReportLearnedWords => 'Geleerde woorden';

  @override
  String get dreamReportDeletedItem => 'Verwijderd item';

  @override
  String dreamReportRunsLeft(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Nog $count handmatige runs vandaag',
      one: 'Nog 1 handmatige run vandaag',
    );
    return '$_temp0';
  }

  @override
  String dreamReportFound(int fixes, int asks) {
    String _temp0 = intl.Intl.pluralLogic(
      fixes,
      locale: localeName,
      other: '$fixes oplossingen',
      one: '1 oplossing',
    );
    String _temp1 = intl.Intl.pluralLogic(
      asks,
      locale: localeName,
      other: '$asks suggesties',
      one: '1 suggestie',
    );
    return '$_temp0 · $_temp1';
  }

  @override
  String get speakerTagPromptExcerptSaved => 'Antwoord opgeslagen voor dit fragment.';

  @override
  String get pinPersonDescription =>
      'Vastgezette mensen blijven bovenaan je lijst met mensen staan en worden niet verwijderd door Opruimen.';

  @override
  String get chatAppsProblemFailed => 'Er ging iets mis. Probeer het opnieuw.';

  @override
  String chatAppsIsConnected(String app) {
    return '$app is verbonden';
  }

  @override
  String get chatAppsRefreshFailed => 'Verversen mislukt. We tonen wat we het laatst zagen.';

  @override
  String chatAppsReadOnlyBanner(String app) {
    return 'Alleen-lezen. Antwoord Omi in $app.';
  }

  @override
  String get chatAppsWaitlistConfirmed => 'Bedankt. WhatsApp verschijnt hier zodra het klaar is.';

  @override
  String get chatAppsUseTelegramForNow => 'Gebruik voorlopig Telegram';

  @override
  String chatAppsCouldNotOpen(String app) {
    return 'Kan $app niet openen. Controleer of de app is geïnstalleerd en probeer het opnieuw.';
  }

  @override
  String get chatAppsTryPromise => 'Wat heb ik gisteren aan Sam beloofd?';

  @override
  String get chatAppsDoesSave => 'Bewaart herinneringen en beheert je taken';

  @override
  String get chatAppsOnTheList => 'Op de lijst';

  @override
  String get chatAppsNoChatsTitle => 'Nog geen chats';

  @override
  String chatAppsInChannel(String app) {
    return 'In $app';
  }

  @override
  String get chatAppsConnectTelegramMessage => 'Omi opent Telegram met een privélink die alleen voor jou is.';

  @override
  String get chatAppsOpenMessages => 'Open Berichten';

  @override
  String chatAppsDisconnectTitle(String app) {
    return '$app ontkoppelen?';
  }

  @override
  String get chatAppsPrivateMemoriesSubtitle =>
      'Gezondheid, geld en alles wat je als privé hebt gemarkeerd, blijft buiten chat-apps.';

  @override
  String get chatAppsConnectIMessageMessage =>
      'Stuur Omi één bericht vanaf het nummer dat je wilt gebruiken. De code erin koppelt dat nummer aan je account.';

  @override
  String get chatAppsWhatsAppMessage =>
      'We werken eraan om Omi naar WhatsApp te brengen. Het verschijnt hier zodra het klaar is.';

  @override
  String chatAppsNoChatsMessage(String app) {
    return 'Chats die je met Omi hebt in $app verschijnen hier.';
  }

  @override
  String get chatAppsViewChats => 'Bekijk chats';

  @override
  String chatAppsDisconnectMessage(String app) {
    return 'Omi stopt met antwoorden in $app en verwijdert de chatgeschiedenis die het ervoor bewaart. Berichten die al in $app staan, blijven daar.';
  }

  @override
  String chatAppsReadOnlyFooter(String app) {
    return 'Deze chats zijn hier alleen-lezen. Antwoord in $app.';
  }

  @override
  String get chatAppsAddToContacts => 'Omi toevoegen aan Contacten';

  @override
  String get chatAppsProPerkContext => 'Omi onthoudt de context in elke app';

  @override
  String get chatAppsWhatsAppMeantime => 'Telegram en iMessage werken nu al, met dezelfde herinneringen en taken.';

  @override
  String get chatAppsComingLater => 'Komt later';

  @override
  String get chatAppsProblemRateLimited => 'Te veel pogingen. Wacht een minuut en probeer het opnieuw.';

  @override
  String get chatAppsMessage => 'Bericht';

  @override
  String chatAppsOpenApp(String app) {
    return 'Open $app';
  }

  @override
  String get chatAppsTelegramSubtitle => 'In twee tikken ingesteld';

  @override
  String get chatAppsLoadFailedTitle => 'Kan chat-apps niet laden';

  @override
  String get chatAppsInsights => 'Inzichten van Omi';

  @override
  String chatAppsShowInAppOff(String app) {
    return 'Uit: je ziet ze alleen in $app.';
  }

  @override
  String get chatAppsProPerkText => 'Stuur Omi een bericht via Telegram en iMessage';

  @override
  String get chatAppsVoiceNotesSubtitle => 'Stuur een spraakbericht en Omi antwoordt erop.';

  @override
  String get chatAppsPartOfPro => 'Chat-apps zijn onderdeel van Omi Pro';

  @override
  String get chatAppsMessagesApp => 'Berichten';

  @override
  String get chatAppsTelegramOtherDevice => 'Telegram op een ander apparaat?';

  @override
  String get chatAppsHeroMessage =>
      'Vraag naar je dag, bewaar herinneringen en beheer taken vanuit Telegram of iMessage. Je chats blijven in de app die je gebruikt, en Omi onthoudt overal waar je het over had.';

  @override
  String get chatAppsTryRemind => 'Herinner me eraan om zondag mama te bellen';

  @override
  String get chatAppsChannelsTitle => 'Chat-apps';

  @override
  String get chatAppsDoesAnswer => 'Beantwoordt vragen over je gesprekken en herinneringen';

  @override
  String chatAppsChannelChats(String app) {
    return '$app-chats';
  }

  @override
  String get chatAppsIncludedWithPro => 'INBEGREPEN BIJ OMI PRO';

  @override
  String get chatAppsLink => 'Link';

  @override
  String get chatAppsNeverMessagesOthers => 'Stuurt nooit namens jou berichten naar anderen';

  @override
  String get chatAppsNotConnectedTitle => 'Niet verbonden';

  @override
  String get chatAppsTelegramPrivacyNote =>
      'Je chats met Omi worden ook door Telegram opgeslagen. Omi antwoordt alleen jou, nooit andere mensen, en je kunt de verbinding op elk moment verbreken.';

  @override
  String get chatAppsProblemOffline => 'Je bent offline. Controleer je verbinding en probeer het opnieuw.';

  @override
  String get chatAppsIMessageSubtitle => 'Stuur Omi een bericht vanaf je telefoonnummer';

  @override
  String get chatAppsPrivateMemories => 'Houd privéherinneringen in de app';

  @override
  String get chatAppsConnectTelegramTitle => 'Telegram verbinden';

  @override
  String get chatAppsInsightsSubtitle => 'Laat Omi je hier een samenvatting of inzicht sturen.';

  @override
  String get chatAppsTelegramWaiting => 'Wachten tot je in Telegram op Start tikt…';

  @override
  String get chatAppsEntrySubtitle => 'Praat met Omi in de apps die je elke dag al gebruikt.';

  @override
  String chatAppsConnectedAs(String handle) {
    return 'Verbonden als $handle';
  }

  @override
  String get chatAppsProPerkSave => 'Bewaar herinneringen en beheer taken direct vanuit de chat';

  @override
  String get chatAppsConnectIMessageTitle => 'Stuur Omi een bericht om te verbinden';

  @override
  String get chatAppsWaitingMessage =>
      'Stuur het bericht in Berichten. Dit scherm wordt bijgewerkt zodra Omi het ontvangt.';

  @override
  String get chatAppsShowInApp => 'Toon deze chats in de Omi-app';

  @override
  String get chatAppsCodeExpiredMessage => 'Vraag een nieuwe code aan en stuur die vanuit Berichten.';

  @override
  String get chatAppsNoMessages => 'Geen berichten';

  @override
  String get chatAppsHeroTitle => 'Chat met Omi waar je al chat';

  @override
  String get chatAppsEntryRowSubtitle => 'Telegram, iMessage en meer';

  @override
  String chatAppsCodeExpiresIn(String time) {
    return 'Code verloopt over $time';
  }

  @override
  String get chatAppsNotConnectedMessage => 'Deze chat-app is ontkoppeld.';

  @override
  String get chatAppsRepliesOnlyNote => 'Omi antwoordt alleen jou. Omi stuurt nooit als eerste een bericht.';

  @override
  String chatAppsDisconnectFooter(String app) {
    return 'Bij ontkoppelen wordt de geschiedenis verwijderd die Omi voor $app bewaart.';
  }

  @override
  String chatAppsReplyThereAnytime(String app) {
    return 'Stuur Omi op elk moment een bericht in $app.';
  }

  @override
  String get chatAppsTryAsking => 'Probeer te vragen';

  @override
  String get chatAppsTelegramStepReturn => 'Kom hier terug. We bevestigen dat het gelukt is.';

  @override
  String get chatAppsDoesFiles => 'Verstuurt en ontvangt bestanden, foto\'s en spraakberichten';

  @override
  String get chatAppsTryWeek => 'Vat mijn week samen in drie regels';

  @override
  String chatAppsChannelFooter(String app) {
    return 'Je $app-chats blijven in $app. Omi weet nog steeds waar je het over had in de app en in je andere chat-apps.';
  }

  @override
  String get chatAppsWhatsAppTitle => 'WhatsApp komt eraan';

  @override
  String get chatAppsCodeExpiredTitle => 'Deze code is verlopen';

  @override
  String get chatAppsProblemUnavailable => 'Chat-apps zijn nog niet beschikbaar voor je account.';

  @override
  String get chatAppsWhatOmiDoes => 'Wat Omi doet in chat-apps';

  @override
  String get chatAppsVoiceNotes => 'Spraakberichten';

  @override
  String get chatAppsNotAvailableYet => 'Nog niet beschikbaar';

  @override
  String get chatAppsOpenMessagesAgain => 'Open Berichten opnieuw';

  @override
  String chatAppsConnectedOn(String date) {
    return 'Verbonden op $date';
  }

  @override
  String get chatAppsWaitingTitle => 'Wachten op je bericht';

  @override
  String get chatAppsEntryTitle => 'Chat met Omi';

  @override
  String get chatAppsTelegramStepOpen => 'Tik hieronder op Open Telegram';

  @override
  String get chatAppsShowInAppOn => 'Aan: ze verschijnen in de Omi-app als chats die je alleen kunt lezen.';

  @override
  String chatAppsDisconnectChannel(String app) {
    return '$app ontkoppelen';
  }

  @override
  String get chatAppsTelegramStepStart => 'Tik op Start in je chat met Omi';

  @override
  String get chatAppsLocked => 'Vereist Omi Pro';

  @override
  String chatAppsIMessageBody(String code) {
    return 'Hoi Omi, koppelcode $code';
  }

  @override
  String chatAppsChatIn(String app) {
    return 'Chat in $app';
  }

  @override
  String get chatAppsContactsApp => 'Contacten';

  @override
  String get chatAppsCodeNote => 'De code werkt één keer en verloopt na 10 minuten.';

  @override
  String get chatAppsMoreComing => 'Er komen meer apps.';

  @override
  String get chatAppsInTheMeantime => 'Intussen';

  @override
  String get chatAppsGetNewCode => 'Nieuwe code aanvragen';

  @override
  String get chatAppsNotifyMe => 'Houd me op de hoogte';

  @override
  String get chatAppsPrefilled => 'Vooraf ingevuld';

  @override
  String chatAppsTextThisTo(String address) {
    return 'Niet geopend? Stuur dit naar $address';
  }

  @override
  String get chatAppsLinkExpired => 'Die link is verlopen. Tik op Open Telegram voor een nieuwe.';

  @override
  String chatAppsIMessageTo(String address) {
    return 'Aan: Omi · $address';
  }

  @override
  String get chatAppsOmiPro => 'OMI PRO';

  @override
  String reviewProposalCloseTask(String task) {
    return '“$task” als klaar markeren?';
  }

  @override
  String reviewProposalRetireTask(String task) {
    return 'De taak “$task” verwijderen?';
  }

  @override
  String reviewProposalMergePeople(String name, String other) {
    return 'Is “$name” dezelfde persoon als “$other”?';
  }

  @override
  String get reviewProposalMergeMemories => 'Twee dubbele herinneringen samenvoegen?';

  @override
  String get reviewProposalMemory => 'Deze herinnering bijwerken?';

  @override
  String reviewProposalEntitySummary(String name) {
    return 'De samenvatting van “$name” bijwerken?';
  }

  @override
  String get reviewProposalGeneric => 'Deze voorgestelde correctie toepassen?';

  @override
  String get reviewProposalApply => 'Toepassen';

  @override
  String get reviewProposalSuggested => 'Voorgesteld';

  @override
  String get reviewQuestionOutOfDate => 'Deze vraag is verouderd, dus er is niets gewijzigd.';

  @override
  String get reviewProposalConflict => 'Dit is veranderd sinds Dream het voorstelde, dus er is niets toegepast.';

  @override
  String itemLinkListTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count items',
      one: '1 item',
      zero: 'Geen items',
    );
    return '$_temp0';
  }

  @override
  String get paywallRecommended => 'Aanbevolen';

  @override
  String get paywallNoPlans => 'Plans aren\'t available right now. Try again in a minute.';

  @override
  String get paywallOtherPlans => 'Alle abonnementen';

  @override
  String get paywallComparePlans => 'Bekijk abonnementen';

  @override
  String get paywallYourPlan => 'Je abonnement';

  @override
  String get paywallNotNow => 'Niet nu';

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
  String get firstCaptureOmi => 'Ik heb een Omi';

  @override
  String get firstCapturePhone => 'This Phone';

  @override
  String get firstCaptureWatch => 'Apple Watch';

  @override
  String get firstCaptureConnectTitle => 'Verbind je Omi';

  @override
  String get firstCaptureConnectDescription => 'Koppel je Omi en leg de hele dag handsfree gesprekken vast.';

  @override
  String get firstCaptureConnect => 'Verbind mijn Omi';

  @override
  String get firstCaptureNoDevice => 'Ik heb nog geen Omi';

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
      'Controleer of je Omi is opgeladen en het licht rood is. Houd hem dicht bij je telefoon en probeer het opnieuw.';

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
  String get paywallOutlineHeadline => 'Mis nooit meer een woord.';

  @override
  String billingRecurringPrice(String price, String interval) {
    String _temp0 = intl.Intl.selectLogic(
      interval,
      {
        'year': '/jaar',
        'other': '/maand',
      },
    );
    return '$price$_temp0';
  }

  @override
  String billingTrialPrice(int days, String price, String interval) {
    String _temp0 = intl.Intl.selectLogic(
      interval,
      {
        'year': '/jaar',
        'other': '/maand',
      },
    );
    return '$days dagen gratis, daarna $price$_temp0';
  }

  @override
  String get paywallTrialBrand => 'Omi Pro';

  @override
  String get paywallPhoneCallsHeadline => 'Neem je telefoongesprekken op met Omi';

  @override
  String get paywallTrialHeadline => 'Zo werkt je gratis proefperiode.';

  @override
  String get paywallTrialSlideSummariesTitle => 'Unlimited samenvattingen, altijd open met Pro';

  @override
  String get paywallTrialSlideSummariesBody =>
      'Elk gesprek wordt een duidelijke samenvatting met vervolgstappen, zodat niets je ontgaat.';

  @override
  String get paywallTrialSlideTranscriptionTitle => 'Beste transcriptie in zijn klasse';

  @override
  String get paywallTrialChipDetails => 'Vangt meer details op';

  @override
  String get paywallTrialChipSpeakers => 'Onderscheidt sprekers';

  @override
  String get paywallTrialChipNoise => 'Werkt in rumoerige ruimtes';

  @override
  String get paywallTrialChipAccents => 'Verwerkt accenten';

  @override
  String get paywallTrialChipJargon => 'Kent je jargon en namen';

  @override
  String get paywallTrialSlideSpeakersTitle => 'Sprekersnamen, automatisch gedetecteerd';

  @override
  String get paywallTrialSlideAskTitle => '1.000 vragen per maand, over al je gesprekken';

  @override
  String get paywallTrialBubbleFollowUp => 'Stel een follow-up e-mail op van deze vergadering.';

  @override
  String get paywallTrialBubbleConflicts => 'Zijn er conflicten met wat John dinsdag zei?';

  @override
  String get paywallTrialBubbleBlockers => 'Vind alles wat ons kan vertragen.';

  @override
  String get paywallTrialSlideAppsTitle => 'Werkt met je favoriete apps';

  @override
  String get paywallTrialTodayTitle => 'Vandaag';

  @override
  String get paywallTrialTodayBody => 'Alles in Pro is ontgrendeld.';

  @override
  String paywallTrialFreeDaysTitle(int days) {
    return '+ $days dagen gratis';
  }

  @override
  String paywallTrialFreeDaysBody(int days) {
    return '$days dagen Omi Pro, van ons.';
  }

  @override
  String paywallTrialInDaysTitle(int days) {
    return 'Over $days dagen';
  }

  @override
  String get paywallTrialEndsBody => 'Proefperiode eindigt. Je wordt gefactureerd, tenzij je annuleert.';

  @override
  String get paywallTrialFeatureModels => 'De nieuwste AI-modellen';

  @override
  String get paywallTrialProofLabel => 'Wat mensen zeggen';

  @override
  String get paywallTrialFeatureAsk => '1.000 vragen aan Omi per maand';

  @override
  String get paywallTrialBilledMonthly => 'Maandelijks gefactureerd';

  @override
  String get paywallTrialBilledYearly => 'Jaarlijks gefactureerd';

  @override
  String paywallTrialCta(String price) {
    return 'Start voor $price';
  }

  @override
  String get paywallTrialCodeHint => 'Heb je een Omi Pro-code? Voer die in op het volgende scherm.';

  @override
  String get paywallTrialCancelNote => 'Annuleer op elk moment. Geen kosten, geen boetes.';

  @override
  String get paywallMonthlyFallbackTitle => 'Nog niet klaar voor een heel jaar?';

  @override
  String paywallMonthlyFallbackTrialBody(int days, String price) {
    return 'Begin dan maandelijks. Dezelfde $days dagen gratis, daarna $price per maand. Altijd opzegbaar.';
  }

  @override
  String get paywallMonthlyFallbackTrialCta => 'Probeer maandelijks gratis';

  @override
  String paywallTrialStarted(int days) {
    return 'Je $days dagen gratis proefperiode van Omi Pro is gestart.';
  }

  @override
  String get paywallCancelAnytime => 'Opzeggen kan altijd.';

  @override
  String get connectAnAgent => 'Een agent koppelen';

  @override
  String syncCardSyncingAmount(String amount) {
    return '$amount audio synchroniseren';
  }

  @override
  String get syncCardSyncingTitle => 'Opnamen synchroniseren';

  @override
  String syncStepDownloadingAmount(String done, String total) {
    return 'Downloaden van je Omi · $done van $total';
  }

  @override
  String syncStepUploadingAmount(String done, String total) {
    return 'Uploaden · $done van $total';
  }

  @override
  String syncCardReadyAmount(String amount) {
    return '$amount klaar om te synchroniseren';
  }

  @override
  String get syncDetailsTitle => 'Synchronisatiedetails';

  @override
  String get syncDetailsRightNow => 'Op dit moment';

  @override
  String get syncDetailsYourOmi => 'Je Omi';

  @override
  String get syncDetailsTransferSpeed => 'Overdrachtssnelheid';

  @override
  String get syncDetailsWaitingOnOmi => 'Wacht op je Omi';

  @override
  String get syncDetailsWaitingOnPhone => 'Wacht op deze telefoon';

  @override
  String get syncDetailsTranscribing => 'Wordt uitgeschreven';

  @override
  String get syncDetailsAudioFiles => 'Audiobestanden';

  @override
  String get syncDetailsUploadedFilesAwaitingResults =>
      'Geüploade bestanden waarvan de resultaten nog niet binnen zijn';

  @override
  String get syncDetailsCopy => 'Details kopiëren voor support';

  @override
  String get chatAppsChannelPlanRequired => 'Beschikbaar met Omi Pro';

  @override
  String chatAppsAtCapacity(String app) {
    return '$app zit vol';
  }

  @override
  String get chatAppsJoinWaitlist => 'Op de wachtlijst';

  @override
  String get chatAppsOnWaitlist => 'Je staat op de wachtlijst';

  @override
  String get chatAppsWaitlistJoined => 'Je staat op de wachtlijst. We laten het je weten zodra er plek is.';

  @override
  String onboardingActCongratsTitle(String name) {
    return 'Je bent klaar, $name';
  }

  @override
  String get onboardingActDemoSummary =>
      'Lunch met Sam, die in juni naar Lissabon verhuist. Je wilt de presentatie vóór vrijdag naar je team sturen en op weg naar huis melk halen.';

  @override
  String get onboardingActDemoTask1 => 'Presentatie vóór vrijdag naar het team sturen';

  @override
  String get onboardingActDemoTask2 => 'Op weg naar huis melk halen';

  @override
  String get onboardingActDemoTitle => 'Lunch met Sam';

  @override
  String get onboardingActDictateBody => 'Zeg het op jouw manier. Omi doet de rest.';

  @override
  String get onboardingActDictateBodyOmi => 'Praat gewoon. Je Omi luistert.';

  @override
  String get onboardingActDictateExample =>
      'Net geluncht met Sam, ze verhuist in juni naar Lissabon! Herinner me eraan de presentatie vóór vrijdag naar het team te sturen en op weg naar huis melk te halen.';

  @override
  String get onboardingActDictateHint => 'Tik op het vinkje als je klaar bent';

  @override
  String get onboardingActDictateTitle => 'Vertel Omi over je dag';

  @override
  String get onboardingActIntro => 'Probeer Omi eens.';

  @override
  String get onboardingActJustNow => 'Zojuist';

  @override
  String get onboardingActMicAllow => 'Microfoon toestaan';

  @override
  String get onboardingActMicBody => 'Zodat Omi je hoort als je tegen hem praat.';

  @override
  String get onboardingActMicFallbackBody => 'Je Omi stuurt nog geen geluid. Gebruik voorlopig je telefoon.';

  @override
  String get onboardingActMicTitle => 'Omi heeft je microfoon nodig';

  @override
  String get onboardingActNoAudioOmi => 'We horen je Omi niet. Controleer of hij aan staat en dichtbij is.';

  @override
  String get onboardingActNoAudioPhone => 'We horen je nog niet. Probeer iets harder te praten.';

  @override
  String get onboardingActNotesLabel => 'Je dag, samengevat';

  @override
  String get onboardingActPhoneMic => 'Telefoonmicrofoon';

  @override
  String get onboardingActRateTitle => 'Bevalt Omi tot nu toe?';

  @override
  String get onboardingActRemembers => 'Omi onthoudt het, zodat jij dat niet hoeft';

  @override
  String get onboardingActSavedToTasks => 'Opgeslagen in je taken';

  @override
  String get onboardingActTasksLabel => 'Omi heeft je to-do\'s opgepikt';

  @override
  String get onboardingActWriting => 'Samenvatten…';

  @override
  String get onboardingActYourWords => 'Dit zei je';

  @override
  String get onboardingConnectOmi => 'Omi verbinden';

  @override
  String get onboardingConnectTapToConnect => 'Tik op je Omi om te verbinden.';

  @override
  String get waitingRoomTitle => 'Je hebt een Omi nodig om te beginnen';

  @override
  String get waitingRoomBody =>
      'Het is een kleine hanger die je draagt. Die maakt van je gesprekken samenvattingen en taken.';

  @override
  String get waitingRoomOrderedTitle => 'Je Omi is onderweg';

  @override
  String get waitingRoomOrderedBody => 'Kom hier terug als hij er is en verbind hem. Het duurt ongeveer een minuut.';

  @override
  String get waitingRoomArrived => 'Mijn Omi is er';

  @override
  String get waitingRoomStepOrdered => 'Besteld';

  @override
  String get waitingRoomTrackOrder => 'Bestelling volgen';

  @override
  String get waitingRoomTrackOrderDetail => 'Log in met het e-mailadres van je bestelling';

  @override
  String get onboardingNoOmiYet => 'Heb je je Omi nog niet?';

  @override
  String get onboardingOmiNotOrdered => 'Nog niet besteld';

  @override
  String get onboardingOmiOrdered => 'Ik heb hem besteld';

  @override
  String get onboardingPermissionTapToFix => 'Tik om te herstellen';

  @override
  String get onTheWayTitle => 'Onderweg';

  @override
  String get onTheWayAlmostReady => 'Bijna klaar';

  @override
  String onTheWayRecordingCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count opnamen',
      one: '1 opname',
    );
    return '$_temp0';
  }

  @override
  String get activityEmpty => 'Nog geen activiteit';

  @override
  String get activityNewSemantics => 'Activiteit, nieuwe items';

  @override
  String get activityLoadFailed => 'Niet al je activiteit kon worden geladen';

  @override
  String get activityNewItem => 'Nieuw';

  @override
  String get activityNeedsAttention => 'Vraagt aandacht';

  @override
  String get activityRetryAll => 'Alles opnieuw proberen';

  @override
  String get activityAttentionStorageUnknownTitle => 'Opslag kon niet worden gecontroleerd';

  @override
  String get activityAttentionStorageSubtitle => 'Opnames gepauzeerd';

  @override
  String get activityAttentionUploadStalledTitle => 'Upload vastgelopen';

  @override
  String activityAttentionUploadRecordings(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count opnames wachten',
      one: '1 opname wacht',
    );
    return '$_temp0';
  }

  @override
  String get attentionRerunNotes => 'Notities opnieuw genereren';

  @override
  String get attentionSummaryFailed => 'Dit gesprek kon niet worden samengevat';

  @override
  String get activityAttentionSemantics => 'Activiteit, aandacht nodig';

  @override
  String connectAgentLastUsed(String time) {
    return 'Laatst gebruikt $time';
  }

  @override
  String get connectAgentDevelopers => 'MCP- en API-sleutels voor ontwikkelaars';

  @override
  String get connectAgentLoadFailed => 'Kan je verbindingen niet laden.';

  @override
  String get connectAgentActionFailed => 'Er ging iets mis. Probeer het opnieuw.';

  @override
  String get connectChatGptTitle => 'ChatGPT verbinden';

  @override
  String get connectChatGptStepApprove => 'Tik op \"Verbinden\" en log daarna in bij Omi';

  @override
  String get connectChatGptStepSend => 'Verstuur het bericht dat we voor je hebben getypt';

  @override
  String get openChatGpt => 'ChatGPT openen';

  @override
  String get chatGptConnectedEverywhere => 'Verbonden op telefoon en computer';

  @override
  String get tryAskingChatGpt => 'Vraag ChatGPT bijvoorbeeld';

  @override
  String get tryAskingChatGptFooter => 'Tik op een vraag om ChatGPT te openen met die vraag al ingevuld.';

  @override
  String get chatGptExampleMeetings => 'Waarmee heb ik ingestemd in de vergaderingen van gisteren?';

  @override
  String get chatGptExampleTasks => 'Maak van mijn openstaande Omi-taken een plan voor deze week.';

  @override
  String get chatGptExampleGoals => 'Wat weet Omi over mijn doelen?';

  @override
  String get disconnectChatGpt => 'ChatGPT loskoppelen';

  @override
  String get disconnectChatGptQuestion => 'ChatGPT loskoppelen?';

  @override
  String get disconnectChatGptMessage => 'ChatGPT kan je Omi-herinneringen, -gesprekken en -taken dan niet meer lezen.';

  @override
  String connectAgentNamed(String name) {
    return '$name verbinden';
  }

  @override
  String connectAgentKeyCreated(String name) {
    return 'Sleutel ‘$name’ aangemaakt';
  }

  @override
  String get connectAgentPrepareFailed => 'Kan de sleutel niet maken. Controleer je verbinding en probeer het opnieuw.';

  @override
  String get copyPrompt => 'Prompt kopiëren';

  @override
  String revokeAgentKeyQuestion(String name) {
    return 'Sleutel van $name intrekken?';
  }

  @override
  String revokeAgentKeyMessage(String name) {
    return '$name verliest direct de toegang tot je Omi-geheugen.';
  }

  @override
  String get reconnect => 'Opnieuw verbinden';

  @override
  String get chatGptNeedsReconnect => 'Meer toegang nodig. Opnieuw verbinden om dit op te lossen.';

  @override
  String get summaryNotSummarizedYet => 'Nog niet samengevat';

  @override
  String get summaryEmptyStateBody => 'Omi kan dit gesprek omzetten in een overzicht, kernpunten en actiepunten.';

  @override
  String get summaryWithOmi => 'Samenvatten met Omi';

  @override
  String summaryWithTemplate(String name) {
    return 'Samenvatten met $name';
  }

  @override
  String get summaryUseDifferentTemplate => 'Andere sjabloon gebruiken';

  @override
  String get summaryFromTheTranscript => 'Uit het transcript';

  @override
  String get summaryReadFullTranscript => 'Volledig transcript lezen';

  @override
  String get summarySheetTitle => 'Samenvatten met';

  @override
  String get summaryOmiTemplateSubtitle => 'Overzicht, kernpunten en actiepunten';

  @override
  String get summaryYourTemplates => 'Jouw sjablonen';

  @override
  String get summarySuggestedTemplates => 'Voorgesteld voor dit gesprek';

  @override
  String get summaryBrowseTemplates => 'Sjablonen bekijken';

  @override
  String get summaryCreateYourOwn => 'Zelf maken';

  @override
  String get summaryUseForNewConversations => 'Als standaard instellen';

  @override
  String get summaryTemplatesLoadFailed => 'Je sjablonen konden niet worden geladen. Omi werkt nog steeds.';

  @override
  String get summaryNoTemplatesYet => 'Je hebt nog geen sjablonen toegevoegd. Bekijk er een paar of maak er zelf een.';

  @override
  String summarySummarizingWith(String name) {
    return 'Samenvatten met $name…';
  }

  @override
  String summaryTemplateFailedTitle(String name) {
    return '$name kon niet worden voltooid';
  }

  @override
  String get summaryTemplateFailedBody => 'De sjabloon heeft geen samenvatting voor dit gesprek opgeleverd.';

  @override
  String get summaryWithOmiInstead => 'In plaats daarvan samenvatten met Omi';

  @override
  String get summaryBusyTitle => 'Wordt nog verwerkt';

  @override
  String get summaryBusyBody => 'Omi is al met dit gesprek bezig. De samenvatting verschijnt hier zodra deze klaar is.';

  @override
  String get summaryTranscriptionPendingTitle => 'Nog niet getranscribeerd';

  @override
  String get summaryTranscriptionPendingBody => 'De samenvatting verschijnt zodra het transcript klaar is.';

  @override
  String get summaryCheckAgain => 'Opnieuw controleren';

  @override
  String get summaryLimitTitle => 'Limiet voor samenvattingen bereikt';

  @override
  String get summaryLimitBody =>
      'Je hebt het afgelopen uur meerdere samenvattingen opnieuw gegenereerd. Probeer het later opnieuw.';

  @override
  String get summaryFailedTitle => 'Samenvatten mislukt';

  @override
  String get summaryProviderQuota => 'Waardeer je tegoed bij je AI-aanbieder op of controleer je quotum.';

  @override
  String get summaryProviderRateLimit =>
      'Je AI-aanbieder beperkt hoe vaak je verzoeken kunt versturen. Probeer het later opnieuw.';

  @override
  String get summaryProviderInvalidKey => 'Werk de API-sleutel van je AI-aanbieder bij in Instellingen.';

  @override
  String get summaryFailedBody => 'Er ging iets mis bij het samenvatten van dit gesprek.';

  @override
  String get noContentToDisplay => 'Geen inhoud om weer te geven';

  @override
  String get processingTakingLonger => 'Nog bezig — dit duurt langer dan normaal.';

  @override
  String get onDeviceAtCapTitle => 'Je hebt de limiet van deze maand bereikt';

  @override
  String get onDeviceAtCapBody => 'Omi neemt nog steeds op. Kies hoe de rest van deze maand wordt getranscribeerd.';

  @override
  String onDeviceLiveHoursReturn(String date) {
    return 'Je gebruik wordt gereset op $date.';
  }

  @override
  String get onDeviceTranscribeOnPhone => 'Transcriberen op deze telefoon';

  @override
  String get onDeviceIncluded => 'Inbegrepen';

  @override
  String get onDeviceOptionChargingBody => 'Draait terwijl je telefoon oplaadt.';

  @override
  String get onDeviceUpgradeBody => 'Upgrade naar Omi Pro voor sprekeronderscheiding en hogere nauwkeurigheid';

  @override
  String get onDeviceAtCapFooter =>
      'Er gaat hoe dan ook niets verloren. Je kunt dit wijzigen in Instellingen › Transcriptie.';

  @override
  String onDeviceStepOf(int step, int total) {
    return 'Stap $step van $total';
  }

  @override
  String get onDeviceSetupBody =>
      'Omi downloadt een spraakmodel één keer. Daarna worden je opnamen hier omgezet in tekst, zonder mee te tellen voor je gebruik.';

  @override
  String get onDeviceSpeechModel => 'Spraakmodel';

  @override
  String onDeviceMegabytes(String size) {
    return '$size MB';
  }

  @override
  String onDeviceDownloadingWifi(int percent) {
    return 'Downloaden via Wi-Fi · $percent%';
  }

  @override
  String onDeviceDownloadingPercent(int percent) {
    return 'Downloaden · $percent%';
  }

  @override
  String onDeviceTimeLeft(String time) {
    return 'Nog ongeveer $time';
  }

  @override
  String get onDeviceWaitingForWifi => 'Wachten op Wi-Fi';

  @override
  String get onDeviceDownloadFailed => 'Download niet voltooid';

  @override
  String get onDeviceModelNotDownloaded => 'Niet gedownload';

  @override
  String onDeviceModelInstalled(String size) {
    return 'Geïnstalleerd · $size';
  }

  @override
  String get onDeviceModelUnsupported => 'Nog niet beschikbaar op deze telefoon';

  @override
  String get onDeviceSetupKeepRecording => 'Blijf gewoon opnemen tijdens het downloaden. Niets wacht hierop.';

  @override
  String get onDeviceSetupAudioStays => 'Audio blijft op je telefoon tot het is getranscribeerd.';

  @override
  String get onDeviceWifiOnly => 'Alleen downloaden via Wi-Fi';

  @override
  String get onDeviceDownloadModel => 'Spraakmodel downloaden';

  @override
  String get onDeviceScheduleTitle => 'Wanneer transcriberen';

  @override
  String get onDeviceScheduleHeadline => 'Wanneer moet Omi transcriberen?';

  @override
  String get onDeviceScheduleBody => 'Je kunt dit op elk moment wijzigen.';

  @override
  String get onDeviceScheduleCharging => 'Tijdens het opladen';

  @override
  String get onDeviceScheduleChargingBody =>
      'Transcripties verschijnen nadat je de lader aansluit, meestal \'s nachts.';

  @override
  String get onDeviceBatteryAlmostNone => 'Batterij: vrijwel niets';

  @override
  String get onDeviceScheduleHours => 'Om de paar uur';

  @override
  String get onDeviceScheduleHoursBody =>
      'Werkt de achterstand in korte rondes op batterij weg, dus transcripties lopen zelden meer dan een paar uur achter.';

  @override
  String onDeviceBatteryPerDay(int percent) {
    return 'Batterij: ongeveer $percent% per dag';
  }

  @override
  String get onDeviceScheduleLive => 'Terwijl je praat';

  @override
  String get onDeviceScheduleLiveBody => 'Transcribeert regelmatig terwijl Omi open is.';

  @override
  String onDeviceBatteryPerHour(int percent) {
    return 'Batterij: ongeveer $percent% per uur gesprek';
  }

  @override
  String onDeviceQueueWaiting(String duration) {
    return '$duration wacht op transcriptie';
  }

  @override
  String get onDeviceQueueChargingBody =>
      'Ze zijn klaar nadat je je telefoon aan de lader hebt gelegd. Opnemen gaat gewoon door.';

  @override
  String get onDeviceQueueHoursBody => 'Omi werkt de achterstand om de paar uur weg. Opnemen gaat gewoon door.';

  @override
  String get onDeviceQueueLowBatteryBody =>
      'Wacht op een lader omdat de batterij bijna leeg is. Opnemen gaat gewoon door.';

  @override
  String get onDeviceTranscribeNow => 'Nu transcriberen';

  @override
  String get onDeviceUsesBattery => 'Gebruikt batterij';

  @override
  String get onDeviceTranscribing => 'Transcriberen…';

  @override
  String get onDeviceWaitingForCharger => 'Wacht op lader';

  @override
  String get onDeviceWaitingToTranscribe => 'Wacht op transcriptie';

  @override
  String get onDeviceWaitingForSetup => 'Opgeslagen, wacht op installatie';

  @override
  String get onDeviceTranscribedOnIphone => 'Getranscribeerd op deze iPhone';

  @override
  String get onDeviceTranscribedOnPhone => 'Getranscribeerd op deze telefoon';

  @override
  String get onDeviceTranscribedSummarizedOnIphone => 'Getranscribeerd en samengevat op deze iPhone';

  @override
  String get onDeviceSummarizedByCloud => 'Samengevat door Omi Cloud';

  @override
  String get onDeviceWhyPhoneTitle => 'Waarom dit op je telefoon is gedaan';

  @override
  String get onDeviceWhyLiveHoursUsed =>
      'Je hebt de limiet van deze maand bereikt, dus Omi heeft dit op je telefoon getranscribeerd.';

  @override
  String get onDeviceWhySavingLiveHours =>
      'Je koos ervoor om op deze telefoon te transcriberen om gebruik te besparen.';

  @override
  String get onDeviceWhySummaryOnPhone => 'De samenvatting is ook op deze iPhone geschreven.';

  @override
  String get onDeviceWhyNoSummary =>
      'Er is geen samenvatting omdat samenvattingen voor transcripties op het apparaat zijn uitgeschakeld.';

  @override
  String get onDeviceWhyCloudTitle => 'Waarom Omi Cloud deze samenvatting schreef';

  @override
  String get onDeviceWhyCloudIphone =>
      'Deze iPhone kan niet zelf samenvatten (daarvoor is een iPhone 15 Pro of nieuwer nodig). De transcriptie is op je telefoon gemaakt en alleen de tekst is naar Omi gestuurd om samen te vatten. Het telt niet mee voor je gebruik.';

  @override
  String get onDeviceWhyCloudPhone =>
      'Deze telefoon kan niet zelf samenvatten. De transcriptie is op je telefoon gemaakt en alleen de tekst is naar Omi gestuurd om samen te vatten. Het telt niet mee voor je gebruik.';

  @override
  String get onDeviceRedoWithCloud => 'Opnieuw met Omi Cloud';

  @override
  String get onDeviceRedoHint => 'Upgrade naar Omi Pro voor sprekeronderscheiding en hogere nauwkeurigheid';

  @override
  String get onDeviceKeepEverything => 'Sla samenvattingen over voor transcripties die op het apparaat zijn gemaakt';

  @override
  String get onDeviceKeepEverythingSubtitle =>
      'Transcripties op het apparaat krijgen geen automatische samenvatting. Omi kan nog steeds audio ontvangen bij livetranscriptie en cloudsynchronisatie, en tekst wanneer je chat, iets bewerkt of deze instelling uitzet.';

  @override
  String get onDeviceAfterLiveHours => 'Wanneer je je limiet bereikt';

  @override
  String get onDeviceWhen => 'Wanneer';

  @override
  String get onDeviceSummaries => 'Samenvattingen';

  @override
  String get onDeviceSummariesOnIphone => 'Op deze iPhone';

  @override
  String get onDeviceSummariesCloud => 'Door Omi Cloud';

  @override
  String get onDeviceSaveLiveHours => 'Altijd transcriberen op deze telefoon';

  @override
  String get onDeviceSaveLiveHoursSubtitle => 'Bespaart je gebruik. Geen sprekerslabels.';

  @override
  String get onDeviceOnThisPhone => 'Op deze telefoon';

  @override
  String get onDeviceAudioWaiting => 'Wachtende audio op telefoon';

  @override
  String get onDeviceRemoveModel => 'Spraakmodel verwijderen';

  @override
  String get onDeviceRemoveModelTitle => 'Spraakmodel verwijderen?';

  @override
  String get onDeviceRemoveModelMessage =>
      'Opnamen wachten op deze telefoon tot je het opnieuw downloadt of je gebruik wordt gereset.';

  @override
  String get onDeviceRemove => 'Verwijderen';

  @override
  String get onDeviceFinishSetupTitle => 'Rond de installatie af om je transcripties te zien';

  @override
  String get onDeviceFinishSetupBody =>
      'Je hebt de limiet van deze maand bereikt. Omi neemt nog steeds op en bewaart audio op je telefoon. Download het spraakmodel en het haalt de achterstand in.';

  @override
  String onDeviceDownloadSize(String size) {
    return 'Download van $size';
  }

  @override
  String get onDeviceUnsupportedBody =>
      'Deze telefoon kan het spraakmodel nog niet draaien. Audio blijft bewaard tot je gebruik wordt gereset of je upgradet.';

  @override
  String get onDeviceEntrySubtitle => 'Transcribeer op deze telefoon wanneer je je limiet bereikt';

  @override
  String onDeviceMeterLineShort(int percent, String reset) {
    return '$percent% gebruikt · $reset';
  }

  @override
  String onDeviceMeterLineHours(int percent, int hours, String reset) {
    return '$percent% gebruikt · nog ongeveer $hours uur opname · $reset';
  }

  @override
  String get onDeviceGetMoreUsage => 'Krijg meer gebruik';

  @override
  String onDeviceGettingSpeechReady(int percent) {
    return 'Spraak voorbereiden · $percent%';
  }

  @override
  String heldAudioRecordingTitle(String time) {
    return 'Opname, $time';
  }

  @override
  String heldAudioRecordingSubtitle(String duration) {
    return '$duration · Wacht op transcriptie';
  }

  @override
  String get heldAudioLiveTitle => 'Cloudtranscriptie gepauzeerd';

  @override
  String get heldAudioLiveBody => 'Je hebt de limiet van deze maand bereikt. Omi blijft opnemen.';

  @override
  String heldAudioRecordedSinceLimit(int minutes) {
    return '$minutes min opgenomen sinds de limiet';
  }

  @override
  String heldAudioWaiting(String duration) {
    return '$duration in de wacht';
  }

  @override
  String heldAudioCardTitle(String duration) {
    return '$duration wacht op transcriptie';
  }

  @override
  String heldAudioAndMore(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'en nog $count',
      one: 'en nog 1',
    );
    return '$_temp0';
  }

  @override
  String get heldAudioRecovering => 'Je wachtende opnamen worden getranscribeerd';

  @override
  String get processingPaused => 'Verwerking gepauzeerd. Je hebt de limiet van deze maand bereikt.';

  @override
  String get processingStored => 'Je opnames worden bewaard voor later.';

  @override
  String processingEstimate(String duration, String percent) {
    return '$duration, $percent% van de tijd van deze maand.';
  }

  @override
  String get processingNewestFirst =>
      'We verwerken eerst de nieuwste opnamen, tot het beschikbare tegoed op is. De rest blijft wachten.';

  @override
  String get processingProgress => 'Je wachtende opnamen worden verwerkt…';

  @override
  String get waitingForTranscriptionAllowance => 'Wachten op beschikbare transcriptieruimte';

  @override
  String get processingDeferred => 'Wacht op verwerking';

  @override
  String processingCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count gesprekken wachten',
      one: '1 gesprek wacht',
    );
    return '$_temp0';
  }

  @override
  String playbackPartialAudioSaved(String saved, String total) {
    return '$saved van $total audio opgeslagen';
  }

  @override
  String get activityAttentionLinkStalledSubtitle => 'Omi neemt nog steeds op';

  @override
  String get episodeNow => 'Nu';

  @override
  String episodeLiveFor(String duration) {
    return 'Live · $duration';
  }

  @override
  String episodeMomentsCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count momenten',
      one: '1 moment',
    );
    return '$_temp0';
  }

  @override
  String get episodeMoments => 'Momenten';

  @override
  String get episodeFollowUps => 'Vervolgstappen';

  @override
  String get episodeOpenTranscript => 'Transcriptie openen';

  @override
  String get episodeSoFar => 'Tot nu toe';

  @override
  String get episodeUpdatedJustNow => 'Zojuist bijgewerkt · volledige notities aan het eind';

  @override
  String episodeUpdatedMinutesAgo(int minutes) {
    return '$minutes min geleden bijgewerkt · volledige notities aan het eind';
  }

  @override
  String get episodeNotesUnavailable => 'De live notities worden niet bijgewerkt. Bekijk voorlopig het transcript.';

  @override
  String episodeCaptureFor(String duration) {
    return 'Opnemen · $duration';
  }

  @override
  String get episodePrevious => 'Vorige aflevering';

  @override
  String captureChunksPending(int pending) {
    return 'Wachtende fragmenten: $pending';
  }

  @override
  String get episodeNotesSoon => 'Notities verschijnen na de eerste minuten van het gesprek.';

  @override
  String get episodeWrapUpNow => 'Nu afronden';

  @override
  String get episodeWrapsUpHint => 'Omi rondt dit af als je verdergaat';

  @override
  String episodeTaskCaptured(String text) {
    return 'Taak opgemerkt: $text';
  }

  @override
  String episodeReminderCaptured(String text) {
    return 'Herinnering opgemerkt: $text';
  }

  @override
  String episodeTaskSaved(String text) {
    return 'Taak opgeslagen: $text';
  }

  @override
  String episodeAddingFromOmi(String duration) {
    return '$duration van je Omi wordt toegevoegd';
  }

  @override
  String get episodeListeningNow => 'Luistert nu';

  @override
  String get deviceHeardToday => 'Vandaag gehoord';

  @override
  String get deviceToSync => 'te synchroniseren';

  @override
  String get deviceRightNow => 'Op dit moment';

  @override
  String deviceLiveEpisode(String duration) {
    return 'Live-episode · $duration';
  }

  @override
  String get deviceCatchingUp => 'Inhalen';

  @override
  String deviceCatchingUpProgress(int done, int total) {
    return '$done van $total min';
  }

  @override
  String get deviceControls => 'Bediening';

  @override
  String homeBackgroundLine(String items) {
    return 'Ook: $items';
  }

  @override
  String get deviceOnboardingPressButtonTitle => 'Druk op de knop van je Omi';

  @override
  String get deviceOnboardingPressButtonSubtitle => 'Eén korte druk. Vraag daarna wat je wilt.';

  @override
  String get deviceOnboardingAskNowTitle => 'Stel je vraag';

  @override
  String get deviceOnboardingAskNowSubtitle => 'Zeg het hardop. Omi luistert.';

  @override
  String get deviceOnboardingPressAgainHint => 'Klaar? Druk nogmaals op de knop om te versturen.';

  @override
  String trialUpsellTitle(int days) {
    return 'Probeer Omi Pro $days dagen gratis';
  }

  @override
  String get trialUpsellCardNote => 'Voeg een kaart toe om te starten. Vandaag betaal je niets.';

  @override
  String trialUpsellRenewalTerms(int days) {
    return 'Na $days dagen start je betaalde abonnement tegen de prijs hieronder, tenzij je eerder opzegt. Opzeggen via Instellingen > Abonnement en gebruik.';
  }

  @override
  String trialUpsellClaim(int days) {
    return 'Mijn proefperiode van $days dagen';
  }

  @override
  String settingsUpgradeTrialSubtitle(int days) {
    return 'Start je gratis proefperiode van $days dagen';
  }

  @override
  String get pairingPowerOnTitle => 'Zet je Omi aan';

  @override
  String get pairingPowerOnSubtitle => 'Druk één keer op de knop en houd hem bij je telefoon.';

  @override
  String get walkthroughBackgroundRecordingNote => 'Dat is alles. Omi blijft je gesprekken op de achtergrond opnemen.';

  @override
  String get noThanks => 'Nee, bedankt';

  @override
  String get recapInTheBackground => 'Op de achtergrond';

  @override
  String retentionOfferAccept(int percent) {
    return 'Blijf met $percent% korting';
  }

  @override
  String retentionOfferBody(String price, int months) {
    return 'Blijf en betaal $price per maand de komende $months maanden.';
  }

  @override
  String retentionOfferApplied(int percent, int months) {
    return 'Klaar. $percent% korting de komende $months maanden.';
  }

  @override
  String get othersSpeakerLabel => 'Anderen';

  @override
  String get livePreviewListening => 'Listening… words appear here as you speak.';

  @override
  String get livePreviewStarting => 'Starting live preview…';

  @override
  String get openLoopAnswerDone => 'Klaar';

  @override
  String get openLoopAnswerRemind => 'Herinner me later';

  @override
  String get openLoopAnswerDrop => 'Negeren';

  @override
  String get syncRejectionInvalidDate => 'Ongeldige opnamedatum';

  @override
  String get syncDeleteKeptUploading => 'Sommige delen worden nog geüpload en zijn bewaard';

  @override
  String get syncRejectionServer => 'Afgewezen door de server';

  @override
  String get syncRejectionTooLarge => 'Te groot';

  @override
  String get syncCardUploadsPaused => 'Uploads zijn even gepauzeerd. Ze worden automatisch hervat.';

  @override
  String episodeContinues(Object title) {
    return 'Vervolgt “$title”';
  }

  @override
  String episodeLiveSince(Object time) {
    return '· sinds $time';
  }

  @override
  String get episodeNotesStartWithTranscript => 'Notities beginnen wanneer de definitieve transcriptie binnenkomt.';

  @override
  String livePreviewBehind(Object duration) {
    return 'Definitieve transcriptie ongeveer $duration achter';
  }

  @override
  String get livePreviewCatchingUp => 'Definitieve transcriptie loopt bij';

  @override
  String get livePreviewNoEngineBody => 'Je woorden verschijnen hier een à twee minuten nadat je ze hebt gezegd.';

  @override
  String get livePreviewOnPhoneDivider => 'Zojuist, op deze telefoon';

  @override
  String get livePreviewTurnOnLiveText => 'Live-tekst inschakelen';

  @override
  String get onTheWayUploadsByItself => 'Uploadt vanzelf. Gesprekken verschijnen zodra de opnames binnenkomen.';

  @override
  String get onTheWayUploadsWhenOnline =>
      'Uploadt vanzelf zodra je weer online bent. Gesprekken verschijnen zodra de opnames binnenkomen.';

  @override
  String get onTheWayDayUploading => 'Wordt geüpload';

  @override
  String get onTheWayDayNext => 'Hierna';

  @override
  String get onTheWayDayQueued => 'In de wachtrij';

  @override
  String get onTheWayNoDate => 'Geen datum';

  @override
  String get onTheWayFootnote =>
      'Opnames die mislukken, blijven op de achtergrond opnieuw proberen. Alles wat we niet kunnen transcriberen, wordt automatisch aan ons gemeld.';

  @override
  String deleteLocalRecordingsWarning(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          '$count opnames zijn nog niet geüpload. Als je nu verwijdert, raak je ze kwijt — laat de app openstaan totdat het uploaden is voltooid.',
      one:
          '1 opname is nog niet geüpload. Als je nu verwijdert, raak je die kwijt — laat de app openstaan totdat het uploaden is voltooid.',
    );
    return '$_temp0';
  }

  @override
  String get deleteConfirmGraceSubtitle => 'Bekijk wat er met je gegevens gebeurt voordat je vertrekt.';

  @override
  String get deletePauseConfirmation => 'Omi is gepauzeerd. Hervat het opnemen wanneer je wilt.';

  @override
  String deleteProcessingKept(int count, int days) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count opnames worden nog verwerkt. Deze worden nog ',
      one: '1 opname wordt nog verwerkt. Deze wordt nog ',
    );
    String _temp1 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: '$days dagen in je account bewaard.',
      one: '1 dag in je account bewaard.',
    );
    return '$_temp0$_temp1';
  }

  @override
  String deleteDataErasedAfterDays(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: 'Je herinneringen en gesprekken worden na $days dagen gewist.',
      one: 'Je herinneringen en gesprekken worden na 1 dag gewist.',
    );
    return '$_temp0';
  }

  @override
  String get deleteAppsDisconnectImmediately => 'Je apps en integraties worden meteen losgekoppeld.';

  @override
  String get deleteSubscriptionImmediately => 'Je abonnement wordt meteen opgezegd.';

  @override
  String get deleteRestoreTitle => 'Je account staat klaar om te worden verwijderd';

  @override
  String get deleteRestoreSubtitle => 'Van gedachten veranderd? Herstel je account voordat het wordt gewist.';

  @override
  String get deleteRestoreKeepData => 'Herstel je herinneringen en gesprekken.';

  @override
  String get deleteRestoreBillingNotice =>
      'Je abonnement blijft opgezegd. Koppel apps en integraties opnieuw nadat je je account hebt hersteld.';

  @override
  String deleteRestoreDaysRemaining(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: 'Je hebt nog $days dagen om je account te herstellen.',
      one: 'Je hebt nog 1 dag om je account te herstellen.',
    );
    return '$_temp0';
  }

  @override
  String get deleteRestoreButton => 'Mijn account herstellen';

  @override
  String get deleteFinishButton => 'Verwijderen afronden';

  @override
  String get deleteFinishNowButton => 'Mijn account nu wissen';

  @override
  String get deleteFinishNowWarning =>
      'Hiermee eindigt de herstelperiode. Je account en opnames worden definitief gewist.';

  @override
  String get deleteRestoreLessThanDayRemaining => 'Je hebt nog minder dan een dag om je account te herstellen.';

  @override
  String get deleteFinishNowTitle => 'Je account wissen?';

  @override
  String get syncHealthAlerts => 'Waarschuwingen over synchronisatiestatus';

  @override
  String get syncHealthAlertsDescription => 'Waarschuw als Omi langer dan een dag geen opnames heeft gesynchroniseerd';

  @override
  String get syncStallAlertTitle => 'Omi synchroniseert niet';

  @override
  String syncStallAlertBody(int hours) {
    return 'Al meer dan $hours uur zijn er geen opnames van je Omi gesynchroniseerd. Open Omi om de verbinding van je apparaat te controleren.';
  }

  @override
  String get activityAttentionSyncStalledTitle => 'Omi synchroniseert niet';

  @override
  String activityAttentionSyncStalledSubtitle(int hours) {
    return 'Al meer dan $hours uur geen gesynchroniseerde opnames';
  }

  @override
  String get yearlySwitchTitle => 'Overstappen naar jaarlijks';

  @override
  String yearlySwitchRowSavings(String amount) {
    return 'Bespaar $amount per jaar';
  }

  @override
  String yearlySwitchHomeTitle(String amount) {
    return 'Bespaar $amount per jaar met jaarlijks betalen';
  }

  @override
  String yearlySwitchFirstYearHeadline(String monthly) {
    return 'Jaarlijks: $monthly/mnd het eerste jaar';
  }

  @override
  String yearlySwitchFirstYearBilled(String price, String yearly) {
    return 'Jaarlijks gefactureerd: $price het eerste jaar, daarna $yearly per jaar';
  }

  @override
  String get yearlySwitchHomeSubtitle => 'Hetzelfde abonnement, één keer per jaar betaald';

  @override
  String get yearlySwitchPlanLabel => 'Abonnement';

  @override
  String yearlySwitchPlanValue(String plan, String price) {
    return '$plan, $price per jaar';
  }

  @override
  String get yearlySwitchFirstYearLabel => 'Eerste jaar';

  @override
  String yearlySwitchFirstYearValue(String monthly, String price) {
    return '$monthly/mnd, $price per jaar';
  }

  @override
  String get yearlySwitchDueToday => 'Vandaag te betalen';

  @override
  String get yearlySwitchRenews => 'Verlengt';

  @override
  String yearlySwitchRenewsAt(String date, String price) {
    return '$date voor $price';
  }

  @override
  String get yearlySwitchCreditNote => 'Inclusief tegoed voor de rest van deze maand.';

  @override
  String get yearlySwitchDeclined => 'Betaling geweigerd. Je betaalt nog steeds maandelijks.';

  @override
  String get yearlySwitchFailed => 'Overstappen is niet gelukt. Je betaalt nog steeds maandelijks.';

  @override
  String get yearlySwitchPreviewFailed => 'Je prijs kon niet worden geladen.';

  @override
  String get yearlySwitchUnavailable => 'Jaarlijks betalen is nu niet beschikbaar voor je abonnement.';

  @override
  String get yearlySwitchDoneTitle => 'Je betaalt nu jaarlijks';

  @override
  String yearlySwitchDoneBody(String amount, String date) {
    return 'Vandaag $amount afgeschreven. Verlengt op $date.';
  }

  @override
  String chatAppsWaitingMessageIn(String app) {
    return 'Stuur het bericht in $app. Dit scherm wordt bijgewerkt zodra Omi het ontvangt.';
  }

  @override
  String chatAppsCodeExpiredMessageIn(String app) {
    return 'Vraag een nieuwe code aan en stuur die vanuit $app.';
  }

  @override
  String get episodeWritingNotes => 'Notities schrijven…';

  @override
  String get homeStepTranscribing => 'Transcriberen…';

  @override
  String get episodeWritingNotesDetail => 'Eerst maken we het transcript af. Je kunt deze pagina verlaten.';

  @override
  String episodeCoversUpTo(Object time) {
    return 'Tot $time · volledige notities aan het eind';
  }

  @override
  String liveTranscribedUpTo(Object time) {
    return 'Getranscribeerd tot $time';
  }

  @override
  String liveAudioSaved(Object duration) {
    return '$duration opgeslagen';
  }

  @override
  String get liveAudioSavedDetail => 'Sprekers en het definitieve transcript verschijnen hier tijdens het uploaden.';

  @override
  String get searchNoiseFilter => 'Korte clips';

  @override
  String reviewChangeConversationCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count gesprekken',
      one: '1 gesprek',
    );
    return '$_temp0';
  }

  @override
  String reviewChangePlaceCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count plekken',
      one: '1 plek',
    );
    return '$_temp0';
  }

  @override
  String reviewChangeShowAll(int count) {
    return 'Alle $count tonen';
  }

  @override
  String get reviewChangeSeeEvidence => 'Bewijs bekijken';

  @override
  String get reviewChangeViewTask => 'Taak bekijken';

  @override
  String get dreamReportShadowBanner =>
      'Voorbeeldmodus: Dream laat zien wat het zou wijzigen, maar er verandert nog niets in je account.';

  @override
  String dreamReportStats(int records, int tokens) {
    return '$records items gelezen · $tokens tokens';
  }

  @override
  String get dreamReportFeedback => 'Gemeld aan het Omi-team';

  @override
  String dreamReportPasses(int count, int limit) {
    return '$count van $limit rondes vandaag';
  }

  @override
  String dreamReportQueued(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count wijzigingen in de wachtrij',
      one: '1 wijziging in de wachtrij',
      zero: 'Geen wijzigingen in de wachtrij',
    );
    return '$_temp0';
  }

  @override
  String dreamReportDropped(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count oudere wijzigingen overgeslagen',
      one: '1 oudere wijziging overgeslagen',
    );
    return '$_temp0';
  }

  @override
  String dreamReportPrivacyHeld(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count meldingen achtergehouden vanwege privacy',
      one: '1 melding achtergehouden vanwege privacy',
    );
    return '$_temp0';
  }

  @override
  String get syncStepLabelDownload => 'Omi → telefoon';

  @override
  String get syncStepLabelUpload => 'Uploaden';

  @override
  String get syncStepLabelTranscribe => 'Transcriberen';

  @override
  String get syncDetailsForSupport => 'Voor support';

  @override
  String get episodeOnDeviceNotesFootnote =>
      'Opgesteld op je telefoon terwijl je praat. De volledige notities komen met de definitieve transcriptie.';

  @override
  String get episodeOnThisPhone => 'Op deze telefoon';

  @override
  String get livePreviewNoEngineTitle => 'Neemt veilig op';

  @override
  String get onTheWayDetailsForSupport => 'Details voor support';

  @override
  String homeNoiseFoldHidden(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count korte clips verborgen',
      one: '1 korte clip verborgen',
    );
    return '$_temp0';
  }

  @override
  String get homeNoiseFoldShow => 'Tonen';

  @override
  String homeNoiseFoldHide(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Verberg $count korte clips',
      one: 'Verberg 1 korte clip',
    );
    return '$_temp0';
  }

  @override
  String get speakerWholeRecording => 'Toepassen op de hele opname';

  @override
  String get speakerSelectionChanged => 'De spreker is gewijzigd. Selecteer de regels opnieuw.';

  @override
  String speakerRenameIssue(String reason) {
    String _temp0 = intl.Intl.selectLogic(
      reason,
      {
        'limit': 'De opname is te groot. Selecteer minder regels in één gesprek.',
        'partial': 'Sommige regels zijn opgeslagen. Selecteer de overige en probeer het opnieuw.',
        'other': 'Sommige regels zijn opgeslagen. Selecteer de overige en probeer het opnieuw.',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerRecordingCoverage(String state, int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count regels alleen in de beschikbare gesprekken hernoemd.',
      one: '1 regels alleen in de beschikbare gesprekken hernoemd.',
    );
    String _temp1 = intl.Intl.selectLogic(
      state,
      {
        'scope': 'Andere regels van deze stem (bereik van opname onbevestigd)',
        'other': '$_temp0',
      },
    );
    return '$_temp1';
  }

  @override
  String get episodeFinishingUp => 'Afronden…';

  @override
  String get buildAndShareApp => 'Bouw en deel je aangepaste app';

  @override
  String get membersAndCounting => '8000+ leden en groeiend.';

  @override
  String get privacyIntro =>
      'Bij Omi zijn we toegewijd aan het beschermen van je privacy. Deze pagina stelt je in staat om te bepalen hoe je gegevens worden opgeslagen en gebruikt.';

  @override
  String get dataProtectionDesc =>
      'Je gegevens zijn standaard beveiligd met sterke encryptie. Bekijk hieronder je instellingen en toekomstige privacy-opties.';

  @override
  String get transcriptionConfig => 'STT-provider configureren';

  @override
  String get importDataConfig => 'Gegevens importeren uit andere bronnen';

  @override
  String get understandingSubtitle => 'Woorden begrepen uit je gesprekken.';

  @override
  String get rememberingSubtitle => 'Feiten en details voor je onthouden.';

  @override
  String get debugLogsDesc => 'Helpt bij het diagnosticeren van problemen';

  @override
  String get deleteKnowledgeGraphMessage =>
      'Dit verwijdert alle afgeleide kennisgraafgegevens (knooppunten en verbindingen). Je originele herinneringen blijven veilig. De graaf wordt na verloop van tijd of bij het volgende verzoek opnieuw opgebouwd.';

  @override
  String get deleteKnowledgeGraphDesc => 'Alle knooppunten en verbindingen wissen';

  @override
  String get enhanceTranscriptAccuracyDesc =>
      'Naarmate ons model verbetert, kunnen we betere transcriptieresultaten voor je opnames bieden.';

  @override
  String get bestInClassTranscription => 'Beste transcriptie zonder configuratie';

  @override
  String get optimizedForConversation => 'Geoptimaliseerd voor gesprekken';

  @override
  String get highAccuracy => 'Hoge nauwkeurigheid';

  @override
  String get privacyFirst => 'Privacy eerst';

  @override
  String get keepGoing => 'Ga zo door, je doet het geweldig';

  @override
  String get personalGrowthJourney => 'Jouw persoonlijke groeireis met AI die naar elk woord luistert.';

  @override
  String get memoryAllowUse => 'Gebruik toestaan';

  @override
  String get memoryDontUse => 'Niet gebruiken';

  @override
  String get alwaysInContext => 'Altijd in context';

  @override
  String get firmwareBatteryAbove15 => 'Batterij boven 15%';

  @override
  String get configureSttProvider => 'STT-provider configureren';

  @override
  String get clearAllNodesAndConnections => 'Alle knooppunten en verbindingen wissen';

  @override
  String get welcomeToOmiDescription =>
      'Welkom bij Omi! Je AI-metgezel is klaar om je te helpen met gesprekken, taken en meer.';

  @override
  String get conversationsProcessedAutomatically => 'Gesprekken worden automatisch verwerkt';

  @override
  String get getInsightsInstantly => 'Krijg direct inzichten en samenvattingen';

  @override
  String get dailyScoreDescription => 'Een score om je te helpen\nbeter te focussen op uitvoering.';

  @override
  String get startConversation => 'Begin een gesprek en laat de magie beginnen';

  @override
  String get wearableAiCompanion => 'Draagbare AI-metgezel';

  @override
  String get organizeAndControlMemories => 'Organiseer en beheer je herinneringen';

  @override
  String get setAllMemoriesToPrivate => 'Alle herinneringen op privé zetten';

  @override
  String get setAllMemoriesToPublic => 'Alle herinneringen op openbaar zetten';

  @override
  String get selectPreferredLanguageForBestExperience => 'Selecteer uw voorkeurstaal voor de beste Omi-ervaring';

  @override
  String get enableFeaturesForBestExperience => 'Schakel functies in voor de beste Omi-ervaring op uw apparaat.';

  @override
  String get deliveryTimeDescription => 'Wanneer je dagelijkse samenvatting ontvangen';

  @override
  String get configureSTTProvider => 'STT-provider configureren';

  @override
  String get setConversationEndDescription => 'Instellen wanneer gesprekken automatisch eindigen';

  @override
  String get clearNodesDescription => 'Wis alle knooppunten en verbindingen';

  @override
  String get deleteKnowledgeGraphWarning =>
      'Dit verwijdert alle afgeleide kennisgrafiekgegevens. Uw originele herinneringen blijven veilig.';

  @override
  String get createAndShareYourApp => 'Maak en deel uw app';

  @override
  String get e2eeDescription =>
      'End-to-end-encryptie is de gouden standaard voor privacy. Wanneer ingeschakeld, worden uw gegevens op uw apparaat versleuteld voordat ze naar onze servers worden verzonden. Dit betekent dat niemand, zelfs Omi niet, toegang heeft tot uw inhoud.';

  @override
  String get secureEncryptionDescription =>
      'Uw gegevens worden versleuteld met een voor u unieke sleutel op onze servers, gehost op Google Cloud. Dit betekent dat uw ruwe inhoud ontoegankelijk is voor iedereen, inclusief Omi-medewerkers of Google, rechtstreeks vanuit de database.';

  @override
  String get e2eeCardDescription =>
      'Schakel in voor maximale beveiliging waarbij alleen u toegang heeft tot uw gegevens. Tik om meer te weten te komen.';

  @override
  String get yourOmiUnleashed => 'Uw Omi, ontketend. Ga unlimited voor eindeloze mogelijkheden.';

  @override
  String get privacyIntroText =>
      'Bij Omi nemen we uw privacy zeer serieus. We willen transparant zijn over de gegevens die we verzamelen en hoe we deze gebruiken. Dit moet u weten:';

  @override
  String get commitmentText =>
      'We zijn toegewijd om de verzamelde gegevens alleen te gebruiken om Omi een beter product voor u te maken. Uw privacy en vertrouwen zijn van het grootste belang voor ons.';

  @override
  String get thankYouText =>
      'Bedankt dat u een gewaardeerde gebruiker van Omi bent. Als u vragen of zorgen heeft, neem dan gerust contact met ons op via team@basedhardware.com.';

  @override
  String get knowledgeGraphDeleteDescription =>
      'Dit verwijdert alle afgeleide kennisgraafgegevens (knooppunten en verbindingen). Uw originele herinneringen blijven veilig. De grafiek wordt in de loop van de tijd of bij het volgende verzoek opnieuw opgebouwd.';

  @override
  String get howPeopleWorks =>
      'Zodra een persoon is aangemaakt, kun je naar een gesprekstranscriptie gaan en de bijbehorende segmenten toewijzen, zo kan Omi ook hun spraak herkennen!';

  @override
  String get buildAndShareYourCustomApp => 'Bouw en deel je aangepaste app';

  @override
  String get onboardingChooseYourPreference => 'Kies je voorkeur';

  @override
  String get onboardingGrantRequiredAccess => 'Verleen de vereiste toegang';

  @override
  String get apiEnvironmentDescription => 'Kies met welke server verbinding wordt gemaakt';

  @override
  String get phoneCallsUpsellFeature4 => 'Je gesprekken blijven privé en veilig';

  @override
  String get omisStorageDesc =>
      'Wanneer uw Omi niet verbonden is met uw telefoon, slaat het audio lokaal op in het ingebouwde geheugen. U verliest nooit een opname.';

  @override
  String get permissionsSetupDescription => 'Schakel een paar machtigingen in zodat Omi zijn magie kan doen.';

  @override
  String get architectSubtitle => 'Geavanceerde AI — duizenden chats + agentautomatisering';

  @override
  String syncCardProgressOf(int current, int total) {
    return '$current van $total';
  }

  @override
  String get newestFirst => 'Nieuwste eerst';

  @override
  String get backgroundModeNote => 'Werkt voorlopig alleen met Omi-apparaten en wordt voortdurend verbeterd.';

  @override
  String conversationsNotCapturedCount(int count) {
    return 'Niet opgenomen ($count)';
  }

  @override
  String get speakerTagPromptSubtitle => 'Een snelle check van stemmen uit de afgelopen twee dagen';

  @override
  String transcriptionsPendingCount(int count) {
    return 'Transcripties in behandeling $count';
  }

  @override
  String get captureRecoveryBanner => 'Omi verzendt geen audio — tik om opnieuw verbinding te maken';

  @override
  String get capturePendantDisconnectedDetail =>
      'Je hanger heeft de verbinding met deze telefoon verloren. Omi maakt vanzelf opnieuw verbinding zodra de hanger aan staat en in de buurt is. Alles wat eerder is opgenomen, is veilig.';

  @override
  String get capturePendantDisconnectedShort => 'Omi maakt vanzelf opnieuw verbinding';

  @override
  String pinPersonSubtitle(String name) {
    return 'Bewaar $name en verwacht deze persoon in je gesprekken';
  }

  @override
  String get pinPersonHonestLine => 'Omi vraagt het eerst voordat vergelijkbare stemmen worden gekoppeld.';

  @override
  String speakerTagPromptHintConfirm(String name) {
    return 'Ja verhoogt de zekerheid over $name.';
  }

  @override
  String get localCopiesSection => 'Lokale kopieën';

  @override
  String get forYou => 'Voor jou';

  @override
  String get stopThese => 'Deze stoppen';

  @override
  String get addToTasks => 'Toevoegen aan Taken';

  @override
  String get showInTranscript => 'In transcript tonen';

  @override
  String tentativeTaskDueDate(String date) {
    return 'Vervaldatum rond $date';
  }

  @override
  String tentativeTaskDueDateSemantics(String date) {
    return 'Voorlopige vervaldatum $date';
  }

  @override
  String get openTask => 'Taak openen';

  @override
  String get completeTask => 'Taak voltooien';

  @override
  String get reopenTask => 'Taak heropenen';

  @override
  String get addingToTasks => 'Toevoegen aan Taken…';

  @override
  String get taskAddedToTasks => 'Taak aangemaakt';

  @override
  String get completedStatus => 'Voltooid';

  @override
  String get notCompletedStatus => 'In afwachting';

  @override
  String get referralAffiliate => 'Partnerprogramma';

  @override
  String get referralCampaignTerms =>
      'Vrienden krijgen 10% korting op Omi-apparaten. Aankopen van de eerste 2 verschillende vrienden ontgrendelen 2 maanden Pro, aankopen van de volgende 3 verschillende vrienden nog 3 maanden. Maximaal 5 vrienden en 5 maanden.';

  @override
  String referralMilestone(int months, int count, int target) {
    return '$months maanden Pro · $count/$target aankopen';
  }

  @override
  String get referralClaim => 'Beloning claimen';

  @override
  String referralClaimed(int months) {
    return '$months Pro-maanden geclaimd';
  }

  @override
  String get referralRewardPending => 'Je beloning blijft bewaard tot je betaalde abonnement eindigt.';

  @override
  String get referralCampaignTitle => 'Beveel Omi aan. Krijg gratis Pro.';

  @override
  String get referralCampaignSubtitle => '10% korting op Omi voor hen. Tot 5 maanden Pro voor jou.';

  @override
  String get referralShareInvite => 'Uitnodiging delen';

  @override
  String get referralYourRewards => 'Jouw beloningen';

  @override
  String get referralRewardFirstTitle => '2 maanden Pro';

  @override
  String get referralRewardFirstDetail => 'Als 2 vrienden Omi kopen';

  @override
  String get referralRewardSecondTitle => 'Nog 3 maanden';

  @override
  String get referralRewardSecondDetail => 'Als nog 3 vrienden kopen';

  @override
  String get referralClaimShort => 'Claimen';

  @override
  String get paymentDeclinedTitle => 'Uw kaart is geweigerd';

  @override
  String paymentDeclinedMonthlyMessage(String plan, String price) {
    return 'Werk je kaart bij of krijg $plan terug voor $price per maand';
  }

  @override
  String paymentDeclinedAutoMonthlyMessage(String yearly, String date, String monthly, String settings) {
    return 'Je jaarbetaling van $yearly is niet gelukt. Op of na $date zetten we je over naar het maandabonnement voor $monthly per maand. Werk je kaart bij om je jaarabonnement te houden, of zeg op via $settings.';
  }

  @override
  String get monthlyMoveTitle => 'Je hebt nu het maandabonnement';

  @override
  String monthlyMoveMessage(String date, String price, String settings, String email) {
    return 'Op $date is $price afgeschreven en het abonnement wordt maandelijks verlengd. Zeg op via $settings. Mail voor een terugbetaling naar $email.';
  }

  @override
  String get trialChargeDeclinedMessage => 'Je Omi-abonnement is niet gestart. Werk je kaart bij om het aan te zetten.';

  @override
  String paymentDeclinedKeepPlanMessage(String plan) {
    return 'Werk je kaart bij om $plan te behouden';
  }

  @override
  String paymentDeclinedMessage(Object plan) {
    return 'Werk je kaart bij om $plan terug te krijgen';
  }

  @override
  String get hasLinkedTasksLabel => 'Bevat gekoppelde taken';

  @override
  String get hasTasksFilter => 'Met taken';

  @override
  String firmwareUpdateNotInstalledMessage(String version) {
    return 'The update didn\'t install. Your pendant is still on $version. Please try again.';
  }

  @override
  String firmwareUpdateNotInstalledCv1Message(String version) {
    return 'De update is niet geïnstalleerd. Je hanger werkt nog steeds op de huidige firmware ($version). Neem contact op met support in plaats van de update opnieuw te proberen.';
  }

  @override
  String get firmwareUpdateUnconfirmedMessage =>
      'Couldn\'t confirm the update. Your pendant hasn\'t reconnected yet. Keep it nearby and check its firmware version before trying again.';

  @override
  String get firmwareUpdateUnconfirmedTitle => 'Update Not Confirmed';

  @override
  String get firmwareVerifyingInstallation => 'Confirming installation… This may take up to 3 minutes.';

  @override
  String get monthlySwitchTitle => 'Overstappen naar maandelijks';

  @override
  String monthlySwitchPlanValue(String plan, String price) {
    return '$plan, $price per maand';
  }

  @override
  String monthlySwitchNote(String yearly) {
    return 'Vervangt de onbetaalde jaarlijkse betaling van $yearly. Verlengt maandelijks. Altijd opzegbaar.';
  }

  @override
  String get monthlySwitchDeclined => 'Betaling geweigerd. Je abonnement is niet gewijzigd.';

  @override
  String get monthlySwitchUnavailable => 'Overstappen kan nu niet. Werk in plaats daarvan je kaart bij.';

  @override
  String get monthlySwitchDoneTitle => 'Je betaalt nu maandelijks';

  @override
  String monthlySwitchDoneBody(String price) {
    return '$price vandaag betaald. Verlengt maandelijks.';
  }

  @override
  String get processingDeleteScopeChanged =>
      'De verwerkingslijst is gewijzigd. Controleer de lijst en probeer het opnieuw.';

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
      other: '$limitString gratis minuten',
      one: '$limitString gratis minuut',
    );
    return '$usedString van $_temp0 gebruikt';
  }

  @override
  String freeMinutesResets(String date) {
    return 'Reset op $date';
  }

  @override
  String get freeCapBody => 'Je gratis transcriptie in de cloud is gepauzeerd.';

  @override
  String get omiProPlanName => 'Omi Pro';

  @override
  String get freeCapProUnlimited => 'Onbeperkte cloudtranscriptie';

  @override
  String get freeCapProAccuracy => 'Beste nauwkeurigheid';

  @override
  String get freeCapProWaiting => 'Transcribeert je wachtende opnames';

  @override
  String get planChoiceRowTitle => 'Kies hoe je verder wilt transcriberen';

  @override
  String get planChoiceRowSubtitle => 'Omi Pro of op deze telefoon';

  @override
  String get freeCapPhoneSubtitle => 'Gratis. Blijft aan tot je terugschakelt.';

  @override
  String get transcribingOnThisPhone => 'Transcriberen op deze telefoon';

  @override
  String get getPro => 'Pro nemen';

  @override
  String get unlock => 'Ontgrendelen';

  @override
  String get transcribeWith => 'Transcriberen met';

  @override
  String get omiCloud => 'Omi-cloud';

  @override
  String get thisPhone => 'Deze telefoon';

  @override
  String get onDeviceReady => 'Klaar';

  @override
  String cloudMinutesLeft(int left, int limit, String date) {
    return 'Nog $left van $limit min · reset op $date';
  }

  @override
  String cloudMinutesAvailable(int minutes) {
    return '$minutes cloudminuten beschikbaar';
  }

  @override
  String get switchBack => 'Terugschakelen';

  @override
  String get setUpThisPhone => 'Deze telefoon instellen';

  @override
  String get speechRecognition => 'Spraakherkenning';

  @override
  String get audioStaysOnPhone => 'Audio blijft op je telefoon';

  @override
  String onDeviceModelDownloadSize(int size) {
    return '$size MB downloaden';
  }

  @override
  String get downloadNow => 'Nu downloaden';

  @override
  String get onWifiLater => 'Later via wifi';

  @override
  String get conversationWritingSummary => 'Je samenvatting wordt geschreven…';

  @override
  String get onTheWayServerWork => 'Door de server gemeld werk';

  @override
  String get finishNothingToProcess => 'Nog niets om te verwerken.';

  @override
  String get finishStillProcessing => 'Wordt nog verwerkt. Het verschijnt op Home.';

  @override
  String get finishBackToHome => 'Terug naar Home';

  @override
  String get conversationSummaryWhenItEnds => 'Samenvatting wanneer dit gesprek eindigt';

  @override
  String get deviceUploadsWaitingOnServer => 'Uploads die op de server wachten';

  @override
  String get syncSectionUploaded => 'Geüpload';

  @override
  String get deviceUploadsWaitingOnServerSubtitle => 'Je audio is veilig op je apparaat of telefoon';

  @override
  String conversationSummaryThrough(String time) {
    return 'Samenvatting tot $time';
  }

  @override
  String get conversationRecentTranscript => 'Recente transcriptie';

  @override
  String get finishAlreadySaved => 'Al opgeslagen. Deze staat op Start.';

  @override
  String get finishAudioNotReceived => 'De audio is nog onderweg.';

  @override
  String get finishFailedOffline => 'Het is niet gelukt. Je audio is veilig.';

  @override
  String get finishFailed => 'Het is niet gelukt. Je audio is veilig.';

  @override
  String get micBlockedCannotRecord => 'Geef de microfoon toegang om op te nemen.';

  @override
  String get couldNotStartRecording => 'Kon de opname niet starten.';

  @override
  String get restorePurchasesFailed => 'Kon je abonnement niet controleren.';

  @override
  String get firmwareCheckFailed => 'Kon niet controleren op updates.';

  @override
  String get conversationStillPublic => 'Deze is nog via een link gedeeld.';

  @override
  String get goalSaveFailed => 'Kon je doel niet opslaan.';

  @override
  String get goalDeleteFailed => 'Verwijderen mislukt. Doel is teruggezet.';

  @override
  String get goalsLoadFailed => 'Kon je doelen niet laden.';

  @override
  String get missingTargetEndedRecording => 'Die opname is afgelopen.';

  @override
  String get missingTargetMemory => 'Die herinnering bestaat niet meer.';

  @override
  String get missingTargetTask => 'Die taak bestaat niet meer.';

  @override
  String get missingTargetConversation => 'Kon dit gesprek niet openen.';

  @override
  String get couldNotRefreshConversations => 'Kon niet vernieuwen.';

  @override
  String get connectDeviceForOfflineSync => 'Verbind je Omi om te synchroniseren.';

  @override
  String get useDifferentAccountMessage => 'Je wordt uitgelogd en de Omi-instellingen op deze telefoon worden gereset.';

  @override
  String get rayBanMetaNotFoundAfterSetup => 'Bril niet gevonden. Staat hij aan?';

  @override
  String get couldNotMoveTask => 'Kon de taak niet verplaatsen.';

  @override
  String lockedTasksKept(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Verwijderd. $count vergrendelde taken zijn behouden.',
      one: 'Verwijderd. 1 vergrendelde taak is behouden.',
    );
    return '$_temp0';
  }

  @override
  String get settingNotSaved => 'Kon die wijziging niet opslaan.';

  @override
  String get couldNotLoadNotificationSettings => 'Kon je instellingen niet laden.';

  @override
  String get waitForOmiToFinish => 'Wacht tot Omi klaar is.';

  @override
  String get voiceNoteTooShort => 'Te kort. Houd ingedrukt om op te nemen.';

  @override
  String get submitAppMissingFields =>
      'Voeg een naam, beschrijving, afbeelding, categorie en vaardigheid toe om in te dienen.';

  @override
  String get appSetupNotFinished => 'Het instellen is nog niet afgerond.';

  @override
  String get finishNothingKeptTitle => 'Niets om te bewaren';

  @override
  String get submitAppFinishDetails => 'Vul hierboven de vaardigheids- en prijsdetails in om in te dienen.';

  @override
  String get finishNothingNew => 'Nog niets nieuws.';

  @override
  String get takingLongerThanUsual => 'Dit duurt langer dan gebruikelijk. Het staat straks op Start.';

  @override
  String get couldNotCheckOnIt => 'Kon de status niet controleren. Probeer het opnieuw.';

  @override
  String get upgradeToOpenThisOne => 'Upgrade om deze te openen.';

  @override
  String get missingTargetConversationGone => 'Dit gesprek is verwijderd.';

  @override
  String get cantConnectRightNow => 'Kan nu geen verbinding maken.';

  @override
  String get loadOlderFailed => 'Kon oudere items niet laden. Tik om opnieuw te proberen.';

  @override
  String listeningWithDuration(String duration) {
    return 'Luisteren · $duration';
  }

  @override
  String get conversationLiveNoEdits => 'Wacht tot het afgelopen is om het te wijzigen.';

  @override
  String get finishedSummaryReady => 'Samenvatting klaar';

  @override
  String get writingSummaryStatus => 'Samenvatting wordt geschreven…';

  @override
  String get stillWorkingOnIt => 'Er wordt nog aan gewerkt.';

  @override
  String get deviceReadyToUse => 'Klaar voor gebruik';

  @override
  String get firmwareUpdateFirmwareTooOld =>
      'De firmware van je apparaat is te oud voor deze update. Neem contact op met de ondersteuning voor hulp bij het bijwerken van je apparaat.';

  @override
  String get firmwareUpdateAppRequired =>
      'Voor deze firmware-update is een nieuwere Omi-app nodig. Werk de app bij via je appwinkel en controleer daarna opnieuw.';

  @override
  String get quietPayerTitle => 'Al 5 dagen geen opnames';

  @override
  String get quietPayerMessage => 'Controleer je Omi.';

  @override
  String get quietPayerCheck => 'Controleren';

  @override
  String get playManageSubscription => 'Abonnement beheren';

  @override
  String get playBilledByGoogle => 'Gefactureerd via Google Play';

  @override
  String get playPurchasePending => 'Je betaling is in behandeling. Omi Pro start zodra Google Play die bevestigt.';

  @override
  String get playRestoreOtherSignIn =>
      'Je Omi Pro staat op een ander account. Log in met het account waarmee je het hebt gekocht of neem contact op met support.';

  @override
  String get playRestoreUnavailable =>
      'We konden je aankoop niet verifiëren. Probeer het opnieuw of neem contact op met support.';

  @override
  String get playRestoreSwitch => 'Van account wisselen';

  @override
  String get playRestoreSupport => 'Contact opnemen met support';

  @override
  String get playPurchaseOtherAccount => 'Deze Google Play-aankoop hoort bij een ander Omi-account.';

  @override
  String get playPurchaseNotConfirmed =>
      'We konden je aankoop nog niet bevestigen. We proberen het automatisch opnieuw.';

  @override
  String get playRenewalTerms =>
      'Wordt automatisch verlengd tegen de getoonde prijs tot je opzegt. Beheer of zeg op wanneer je wilt in Google Play.';

  @override
  String get playPaidAppUnavailable => 'Niet beschikbaar op Android';

  @override
  String get pageNotAvailableInApp => 'Deze pagina is niet beschikbaar in de app.';

  @override
  String get shopOrderPlacedCheckEmail => 'Bestelling geplaatst. Je bevestiging staat in je e-mail.';

  @override
  String get prepaidCodeOnlyEntry => 'Een vooruitbetaalde code inwisselen';

  @override
  String get prepaidCodeOnlyDiscountError => 'Hier kunnen alleen volledig vooruitbetaalde codes worden ingewisseld.';

  @override
  String get prepaidCodeEntry => 'Heb je een code?';

  @override
  String get prepaidCodeTitle => 'Code inwisselen';

  @override
  String get prepaidCodeFieldHint => 'Voer je code in';

  @override
  String get prepaidCodeRedeem => 'Inwisselen';

  @override
  String get prepaidCodeRedeemed => 'Code ingewisseld';

  @override
  String prepaidCodeResult(String reason) {
    String _temp0 = intl.Intl.selectLogic(
      reason,
      {
        'invalid': 'Deze code is ongeldig. Controleer hem en probeer het opnieuw.',
        'used': 'Deze code is al gebruikt.',
        'expired': 'Deze code is verlopen.',
        'hasPlan': 'Je hebt al een abonnement. Je code is niet gebruikt. Wissel hem in als je abonnement afloopt.',
        'notPrepaid': 'Deze code kan hier niet worden ingewisseld. Gebruik hem wanneer je een abonnement kiest.',
        'notEligible': 'Deze code kan niet op dit account worden gebruikt.',
        'rateLimited': 'Te veel pogingen. Probeer het later opnieuw.',
        'other': 'Er ging iets mis. Probeer het opnieuw.',
      },
    );
    return '$_temp0';
  }

  @override
  String get playStripeBilledOnWeb => 'Gefactureerd via omi.me. Annuleer hier op elk moment.';

  @override
  String get playStripeBilledOnWebShort => 'Gefactureerd via omi.me.';

  @override
  String playStripePlanPaused(String plan) {
    return 'Je $plan-abonnement is gepauzeerd.';
  }

  @override
  String get firmwareNewestSupportedForDevice => 'Je apparaat heeft al de nieuwste ondersteunde firmwareversie';

  @override
  String get firmwareSyncRecordingsFirstTitle => 'Synchroniseer eerst je opnames';

  @override
  String get firmwareSyncRecordingsFirstMessage =>
      'Sommige opnames staan nog op je apparaat. Laat ze eerst volledig synchroniseren naar je telefoon en start daarna de update.';

  @override
  String get deleteFromServerTitle => 'Overal verwijderen?';

  @override
  String get deleteFromServerMessage =>
      'Deze opname is geüpload maar nog niet getranscribeerd. Als je hem verwijdert, wordt ook de kopie op de servers van Omi definitief gewist, zodat hij nooit wordt getranscribeerd. Dit kan niet ongedaan worden gemaakt.';

  @override
  String get deletedRecordingAlreadyTranscribed =>
      'Al getranscribeerd. Verwijder het bijbehorende gesprek om het te verwijderen.';

  @override
  String get deletedRecordingWillBeProcessed =>
      'Deze opname wordt nog verwerkt. Je kunt het gesprek verwijderen zodra het verschijnt.';

  @override
  String get deleteRecordingKeepsConversation =>
      'Als je hier verwijdert, verdwijnt de kopie van je telefoon. Gesprekken van opnamen die al zijn getranscribeerd, blijven bewaard.';

  @override
  String get batteryRestartToRefresh => 'Start Omi opnieuw op om te vernieuwen';

  @override
  String get transcriptHoldLineHint => 'Houd een regel ingedrukt om de spreker een naam te geven.';

  @override
  String get experimentalDesign => 'Experimenteel ontwerp';

  @override
  String get experimentalDesignDescription => 'Probeer het nieuwe ontwerp voordat het wordt uitgebracht.';

  @override
  String get endConversationShort => 'Beëindig';

  @override
  String get storageUploadedTitle => 'Al geüpload';

  @override
  String get storageUploadedSubtitle => 'Getranscribeerd. Je verliest niets als je de telefoonkopie verwijdert.';

  @override
  String get storageFreeUpSpace => 'Ruimte vrijmaken';

  @override
  String get storageNotUploadedTitle => 'Nog niet geüpload';

  @override
  String get storageNotUploadedWarning => 'Als je dit verwijdert, ben je deze audio definitief kwijt.';

  @override
  String get storageDeleteEverything => 'Alles verwijderen';

  @override
  String storageFreeUpTitle(String duration) {
    return '$duration vrijmaken?';
  }

  @override
  String get storageFreeUpMessage =>
      'Verwijdert de telefoonkopie van audio die al is getranscribeerd. Je gesprekken blijven behouden.';

  @override
  String get storageDeletePendingMessage =>
      'Deze audio is niet geüpload en kan niet worden hersteld. Tijdens het verwijderen wordt de synchronisatie gepauzeerd.';

  @override
  String storageDeleteAllTitle(String duration) {
    return 'Alle $duration audio verwijderen?';
  }

  @override
  String storageDeleteAllMessage(String duration) {
    return 'Bevat $duration die niet is geüpload en niet kan worden hersteld. Tijdens het verwijderen wordt de synchronisatie gepauzeerd.';
  }

  @override
  String get storageDeleteAllUploadedMessage =>
      'Verwijdert elke opname die op deze telefoon staat. Je gesprekken blijven behouden.';

  @override
  String get storageClearStopping => 'Synchronisatie wordt gestopt…';

  @override
  String storageClearDeleting(String progress) {
    return 'Verwijderen… $progress';
  }

  @override
  String get storageClearVerifying => 'Controleren wat er nog over is…';

  @override
  String storageClearDone(String duration) {
    return '$duration verwijderd';
  }

  @override
  String storageClearPartial(String deleted, String remaining) {
    return '$deleted verwijderd. $remaining kon niet worden verwijderd.';
  }

  @override
  String storageClearOmiUnreachable(String duration) {
    return '$duration staat nog op je Omi. Sluit de Omi aan en probeer het opnieuw.';
  }

  @override
  String get storageClearFailed => 'Verwijderen is niet gelukt. Probeer het opnieuw.';

  @override
  String get syncDetailsBeingChecked => 'Back-ups van opgeslagen gesprekken';

  @override
  String get consentPromisesTitle => 'Je gesprekken blijven van jou';

  @override
  String get consentPromiseEncrypted => 'Versleuteld tijdens verzending en opslag.';

  @override
  String get consentPromiseOpenSource => 'Omi is opensource, dus iedereen kan controleren wat de app doet.';

  @override
  String get consentPromiseDeleteAnytime => 'Verwijder op elk moment een gesprek of al je gegevens.';

  @override
  String get consentPromiseNoTraining => 'Onze AI-partners trainen hun modellen niet met je gesprekken.';

  @override
  String get permissionPrimingBlocked => 'Dit staat uit in Instellingen. Zet het daar aan om het te gebruiken.';

  @override
  String get permissionPrimingNotificationsTitle => 'Ontvang je vervolgacties zodra ze klaar zijn';

  @override
  String get permissionPrimingNotificationsBody =>
      'Omi stuurt gesprekssamenvattingen, taakherinneringen en antwoorden uit je apps. Je kunt dit op elk moment wijzigen in Instellingen.';

  @override
  String get permissionPrimingNotificationsCta => 'Meldingen toestaan';

  @override
  String get permissionPrimingNotificationsSample => 'Je gesprek met Sam: 3 vervolgacties om te versturen';

  @override
  String get permissionPrimingLocationTitle => 'Onthoud waar dingen zijn gebeurd';

  @override
  String get permissionPrimingLocationBody =>
      'Omi gebruikt je locatie om bij te houden waar gesprekken plaatsvonden en om met AI en zoeken op internet lokale antwoorden te geven in de chat (zoals weer en plekken in de buurt). Je kunt dit altijd wijzigen in Instellingen.';

  @override
  String get permissionPrimingLocationCta => 'Locatie toestaan';

  @override
  String get permissionPrimingLocationSample => 'Koffie met Sam · Centrum';

  @override
  String get permissionPrimingBackgroundTitle => 'Laat Omi op de achtergrond werken';

  @override
  String get pairingHavingTrouble => 'Problemen?';

  @override
  String get pairingHoldCloseTitle => 'Houd Omi dicht bij je telefoon';

  @override
  String get pairingLookingForOmi => 'Je Omi zoeken…';

  @override
  String get pairingConnecting => 'Verbinden…';

  @override
  String get pairingConnected => 'Verbonden';

  @override
  String get pairingClosedCheckLight => 'Geen lampje? Druk één keer op de knop om hem aan te zetten.';

  @override
  String get pairingClosedCheckCharge => 'Nog steeds geen lampje? Laad hem een paar minuten op.';

  @override
  String get pairingClosedCheckNear => 'Houd je apparaat naast je telefoon en probeer het opnieuw.';

  @override
  String get pairingPickerClosed => 'Geen apparaat geselecteerd.';

  @override
  String get pairingReadyTitle => 'Je Omi is klaar';

  @override
  String get firstMemoryListeningDevice => 'Luistert via je Omi';

  @override
  String get firstMemoryListeningPhone => 'Luistert via je telefoon';

  @override
  String get firstMemoryMicrophoneNeeded => 'Omi heeft je microfoon nodig om je te horen.';

  @override
  String get firstMemoryAllowMicrophone => 'Microfoon toestaan';

  @override
  String get firstMemoryCouldNotStart => 'Omi kon niet beginnen met luisteren. Je kunt dit voorlopig overslaan.';

  @override
  String get firstMemoryFreeTalkTitle => 'Vertel Omi over je week';

  @override
  String get firstMemoryFreeTalkDevice => 'Praat gewoon. Je Omi luistert al, je hoeft niet op knoppen te drukken.';

  @override
  String get firstMemoryFreeTalkPhone => 'Praat gewoon. Voorlopig luistert Omi via je telefoon.';

  @override
  String get firstMemoryFreeTalkHints => 'Bijvoorbeeld: waar je aan werkt, wat je graag doet of wie je deze week ziet.';

  @override
  String get firstMemoryTranscriptPlaceholder => 'Je woorden verschijnen hier terwijl je praat.';

  @override
  String get pairingAddDevice => 'Apparaat toevoegen';

  @override
  String get pairingAddDeviceHint =>
      'Zet je apparaat aan en houd het dicht bij je telefoon. Tik daarna op Apparaat toevoegen.';

  @override
  String get pairingLookingForDevice => 'Je apparaat zoeken…';

  @override
  String get pairingConnectFailed =>
      'Kan geen verbinding maken. Controleer of het lampje rood is en het apparaat naast je telefoon ligt, of kies een ander apparaat.';

  @override
  String get pairingPickerUnavailable =>
      'We konden niet beginnen met verbinden. Probeer het over een ogenblik opnieuw.';

  @override
  String get pairingSetupFailed =>
      'De installatie is niet afgerond. Houd je apparaat dicht bij je telefoon en probeer het opnieuw.';

  @override
  String get deviceOnboardingSkipStep => 'Deze stap overslaan';

  @override
  String get voiceProfileNotesOnTheWay => 'Je notities zijn onderweg naar Home';

  @override
  String get voiceProfileRecordingInProgress =>
      'Omi neemt momenteel een gesprek op. Open het bovenaan Home, tik op ‘Gesprek beëindigen’ en kom daarna terug om Omi je stem te leren.';

  @override
  String playbackSkipBack(String seconds) {
    return '$seconds seconden terug';
  }

  @override
  String playbackSkipForward(String seconds) {
    return '$seconds seconden vooruit';
  }

  @override
  String speakerTalkTime(String duration) {
    return 'Spreektijd $duration';
  }

  @override
  String speakerClipPlay(String time) {
    return 'Fragment afspelen vanaf $time';
  }

  @override
  String get speakerClipStop => 'Fragment stoppen';

  @override
  String playbackSpeedChange(String speed) {
    return 'Snelheid wijzigen naar $speed';
  }

  @override
  String get deviceCatchUpFromOmi => 'vanaf je Omi';

  @override
  String get deviceNotUploading => 'Wordt niet geüpload';

  @override
  String get deviceSafeOnPhone => 'veilig op deze telefoon';

  @override
  String deviceUploadingQueue(String duration) {
    return '$duration wordt geüpload';
  }

  @override
  String get onTheWayMovingFromOmi =>
      'Audio wordt van je Omi naar deze telefoon verplaatst. Gesprekken worden aangevuld zodra de audio binnenkomt.';

  @override
  String get uploadsNotGoingThrough => 'Uploads komen niet door';

  @override
  String uploadsSafeOnPhone(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count opnamen staan veilig op deze telefoon. Omi blijft het automatisch proberen.',
      one: '1 opname staat veilig op deze telefoon. Omi blijft het automatisch proberen.',
    );
    return '$_temp0';
  }

  @override
  String get syncDetailsCouldNotUpload => 'Kon niet uploaden';

  @override
  String get localAudioKeepRecent => 'Afgelopen 7 dagen';

  @override
  String get localAudioKeepAlways => 'Altijd';

  @override
  String get localAudioKeepRecentSubtitle => 'Recente gesprekken worden meteen afgespeeld. Tot 2 GB.';

  @override
  String get localAudioKeepAlwaysSubtitle => 'Elke opname blijft op deze telefoon staan.';

  @override
  String get syncCardNoNewRecordings => 'Geen nieuwe opnamen om te synchroniseren';

  @override
  String get deviceAlsoCatchingUp => 'wordt ook vanaf je Omi overgezet';

  @override
  String localAudioKeepDays(int days) {
    return '$days dagen';
  }

  @override
  String get localAudioKeepUntilDeleted => 'Tot je het verwijdert';

  @override
  String get localAudioKeepCurrentSubtitle => 'Je huidige instelling. Kies hieronder een optie om deze te wijzigen.';

  @override
  String get localAudioKeepRecentConfirmTitle => 'Alleen de afgelopen 7 dagen bewaren?';

  @override
  String get localAudioKeepRecentConfirmMessage =>
      'Audio ouder dan 7 dagen wordt van deze telefoon verwijderd. Je gesprekken blijven bewaard en audio die Omi in de cloud bewaart, blijft daar staan.';

  @override
  String get localAudioKeepRecentConfirmAction => 'Oudere audio verwijderen';

  @override
  String homeLockedTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count opnames wachten',
      one: '1 opname wacht',
    );
    return '$_temp0';
  }

  @override
  String get homeLockedSubtitle => 'Veilig bewaard · ontgrendel om te lezen';

  @override
  String get homeLockedSubtitleNoPlans => 'Veilig bewaard · verwerking gepauzeerd';

  @override
  String homeOlderNotesTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count oudere notities',
      one: '1 oudere notitie',
    );
    return '$_temp0';
  }

  @override
  String get homeOlderNotesSubtitle => 'Meer dan 30 dagen oud · niet verwijderd';

  @override
  String get olderNotesTitle => 'Ouder dan 30 dagen';

  @override
  String get olderNotesPlan =>
      'Het gratis abonnement toont notities van de afgelopen 30 dagen. Pro toont de oudere weer.';

  @override
  String get freeHistoryNoticeTitle => 'Voor oudere notities is Pro nodig';

  @override
  String freeHistoryNoticeBody(String date, int days, String page) {
    return 'Vanaf $date toont het gratis abonnement notities van de afgelopen $days dagen. Oudere notities worden verborgen, niet verwijderd. Pro toont ze allemaal weer. Je kunt altijd alles exporteren in Instellingen, onder $page.';
  }

  @override
  String olderNotesSafe(String page) {
    return 'Er is niets verwijderd. Je kunt alles exporteren in Instellingen, onder $page.';
  }

  @override
  String get homeTakingLonger => 'Duurt langer dan gebruikelijk';

  @override
  String get homeFinishingOpensWhenReady => 'Wordt geopend zodra het klaar is';

  @override
  String get activityOnThisPhone => 'Op deze telefoon';

  @override
  String activityUnlinkedRecordings(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          'We konden $count opnamen op deze telefoon niet aan een account koppelen. De opnamen blijven op deze telefoon.',
      many:
          'We konden $count opnamen op deze telefoon niet aan een account koppelen. De opnamen blijven op deze telefoon.',
      few:
          'We konden $count opnamen op deze telefoon niet aan een account koppelen. De opnamen blijven op deze telefoon.',
      one: 'We konden $count opname op deze telefoon niet aan een account koppelen. De opname blijft op deze telefoon.',
    );
    return '$_temp0';
  }

  @override
  String activityOnThisPhoneSummary(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count opnames, alleen op deze telefoon bewaard',
      one: '1 opname, alleen op deze telefoon bewaard',
    );
    return '$_temp0';
  }

  @override
  String get activityTranscribeAll => 'Alles transcriberen';

  @override
  String homeRowCouldNotFinish(String title) {
    return 'Kon ‘$title’ niet voltooien';
  }

  @override
  String get homeRowCouldNotFinishUntitled => 'Een gesprek kon niet worden voltooid';

  @override
  String get homeRecordingCouldNotSend => 'Een opname kon niet worden verzonden';

  @override
  String get cancelCheckMyOmi => 'Mijn Omi controleren';

  @override
  String get firstMemoryKeepTalking => 'Blijf praten…';

  @override
  String get firstMemoryGotYourVoice => 'Je stem herkend';

  @override
  String paywallTrialPerMonth(String price) {
    return '$price/mnd';
  }

  @override
  String paywallTrialSavePercent(int percent) {
    return 'Bespaar $percent%';
  }

  @override
  String get deviceOnboardingEndConversationSaved => 'Opgeslagen. Nieuw gesprek gestart.';

  @override
  String get deviceOnboardingDoubleTapMute => 'Dempen / Dempen opheffen';

  @override
  String get pairingWakeStepPress => 'Houd de knop ingedrukt tot Omi trilt.';

  @override
  String get pairingWakeStepLight =>
      'Let op een rood lampje, dat continu brandt of knippert. Rood betekent dat het apparaat aanstaat en klaar is om te koppelen. Al rood? Dan ben je klaar.';

  @override
  String get pairingWakeStepClose => 'Houd het naast je telefoon en tik op Doorgaan.';

  @override
  String get pairingChooseDifferentDevice => 'Ander apparaat kiezen';

  @override
  String get pairingStillConnecting =>
      'Nog steeds bezig met verbinden… Controleer of het lampje rood is en het apparaat direct naast je telefoon ligt.';

  @override
  String get pairingSwitchingDevice => 'Deze verbinding wordt verbroken…';

  @override
  String get pairingHelpTitle => 'Hulp bij koppelen';

  @override
  String get pairingHelpLightTitle => 'Wat het lampje betekent';

  @override
  String get pairingHelpLightRed => 'Rood: aan en klaar om te koppelen';

  @override
  String get pairingHelpLightBlinking => 'Knipperend rood: aan en wacht tot je telefoon de klok instelt';

  @override
  String get pairingHelpLightBlue => 'Blauw: verbonden met je telefoon';

  @override
  String get pairingHelpLightOff =>
      'Geen lampje: uitgeschakeld of de batterij is leeg. Laad het apparaat een paar minuten op.';

  @override
  String get pairingHelpPowerTitle => 'In- en uitschakelen';

  @override
  String get pairingHelpTurnOn => 'Inschakelen: houd de knop ingedrukt tot Omi trilt.';

  @override
  String get pairingHelpTurnOff => 'Uitschakelen: houd de knop 3 seconden ingedrukt.';

  @override
  String get pairingHelpWaitAfterOff => 'Net uitgeschakeld? Wacht een paar seconden voordat je het weer inschakelt.';

  @override
  String get pairingHelpStillTitle => 'Nog steeds geen verbinding?';

  @override
  String get pairingHelpKeepClose => 'Houd Omi direct naast je telefoon en zet Bluetooth aan.';

  @override
  String get pairingHelpRestart => 'Schakel Omi uit en weer in en probeer het opnieuw.';

  @override
  String get pairingHelpOtherDevices => 'Gebruik je een ander apparaat? Bekijk alle ondersteunde apparaten';

  @override
  String get connectClaudeTitle => 'Claude koppelen';

  @override
  String get connectClaudeStepCopy => 'We kopiëren de serverlink van Omi';

  @override
  String get connectClaudeStepAdd => 'Plak de link in een aangepaste connector';

  @override
  String get connectClaudeStepApprove => 'Tik op Toevoegen, daarna op Verbinden en log in bij Omi';

  @override
  String get connectClaudeStepRoutine => 'Noem het Omi en plak wat we hebben gekopieerd';

  @override
  String get connectClaudeStepApi => 'Tik op API en daarna op Maken';

  @override
  String get connectClaudeStepToken => 'Kopieer het token, kom terug en plak het';

  @override
  String get connectClaudePasteEmpty => 'Er is niets om te plakken. Kopieer het eerst in Claude.';

  @override
  String get connectClaudeTokenMissing => 'Dat is niet het token. Kopieer het in Claude en plak het hier.';

  @override
  String get connectClaudeRejected => 'Claude accepteerde dat token niet. Maak een nieuw token in Claude en plak het.';

  @override
  String get connectClaudeStepLink => 'Tik op Klaar, kopieer de API-link, kom terug en plak hem';

  @override
  String get connectClaudeLinkMissing => 'Dat is niet de API-link. Kopieer hem in Claude en plak hem hier.';

  @override
  String get connectClaudeOpen => 'Link kopiëren en Claude openen';

  @override
  String get disconnectClaude => 'Claude ontkoppelen';

  @override
  String get disconnectClaudeQuestion => 'Claude ontkoppelen?';

  @override
  String get disconnectClaudeMessage => 'Claude kan je Omi-herinneringen, gesprekken en taken dan niet meer lezen.';

  @override
  String connectClaudeClientIdHint(String clientId) {
    return 'Vraagt Claude om een OAuth-client-ID? Vul dan $clientId in en laat het clientgeheim leeg.';
  }

  @override
  String get connectAiPromptGearHint => 'Koppel ChatGPT, Claude of je agents op elk moment via Instellingen.';

  @override
  String get recapNotifyTitle => 'Je dagelijkse overzicht is klaar';

  @override
  String get recapNotifyBody =>
      'Omi vat je dag samen: de hoogtepunten, beslissingen en taken. Zet meldingen aan om elke samenvatting te ontvangen zodra die klaar is.';

  @override
  String get recapNotifyAllow => 'Meldingen inschakelen';

  @override
  String get livePreviewLiveTextReason => 'Zie je woorden verschijnen terwijl je praat.';

  @override
  String paywallTrialFirstChargeOn(String date) {
    return 'Als je vandaag begint, eerste afschrijving rond $date';
  }

  @override
  String get storageDeleteFromPhone => 'Verwijderen van deze telefoon';

  @override
  String get storageDeleteFromOmi => 'Verwijderen van je Omi-apparaat';

  @override
  String storageDeletePhoneTitle(String duration) {
    return '$duration van deze telefoon verwijderen?';
  }

  @override
  String storageDeleteOmiTitle(String duration) {
    return '$duration van je Omi-apparaat verwijderen?';
  }

  @override
  String get pairingYourDevices => 'Je apparaten';

  @override
  String get pairingYourDevicesHint => 'Tik op het apparaat dat je wilt verbinden.';

  @override
  String get pairingDeviceNearby => 'In de buurt';

  @override
  String get pairingDeviceNotNearby => 'Niet in de buurt';

  @override
  String get pairingDeviceChecking => 'Controleren…';

  @override
  String get pairingDeviceCurrent => 'Huidig apparaat';

  @override
  String get pairingDeviceCouldNotConnect => 'Kan geen verbinding maken';

  @override
  String get pairingDeviceOptions => 'Apparaatopties';

  @override
  String get pairingRemoveDevice => 'Verwijderen uit Omi';

  @override
  String get pairingRemoveDeviceFailed =>
      'Dit apparaat kan niet worden verwijderd. Probeer het opnieuw of verwijder het via Instellingen > Omi > Accessoires.';

  @override
  String get pairingPairNewDevice => 'Nieuw apparaat koppelen';

  @override
  String get pairingNewDeviceHint =>
      'Al eerder verbonden? Kies het hierboven. Voor een nieuw apparaat: zet het aan en houd het dicht bij je telefoon.';

  @override
  String get voiceSetupTitle => 'Leer Omi stemmen herkennen';

  @override
  String voiceSetupProgress(int done, int total) {
    return '$done/$total voltooid';
  }

  @override
  String get voiceSetupReadyTitle => 'Stemherkenning staat aan';

  @override
  String voiceSetupReadyCount(int count, int total) {
    return 'Stemmen die Omi herkent: $count/$total';
  }

  @override
  String get voiceSetupOwnVoice => 'Je stem';

  @override
  String get voiceSetupOwnVoiceDone => 'Omi kent je stem';

  @override
  String get voiceSetupOwnVoiceTodo => 'Zo verwart Omi je nooit met iemand anders';

  @override
  String get voiceSetupCloudAudio => 'Audio in de cloud';

  @override
  String get voiceSetupCloudAudioDone => 'Opnamen worden opgeslagen, zodat Omi ervan kan leren';

  @override
  String get voiceSetupCloudAudioTodo => 'Omi leert elke stem van opgeslagen opnamen';

  @override
  String get voiceSetupRemember => 'Stemmen onthouden van mensen die je een naam geeft';

  @override
  String get voiceSetupRememberDone => 'Omi bewaart een kort stemfragment van iedereen die je een naam geeft';

  @override
  String get voiceSetupRememberTodo => 'Omi bewaart een kort stemfragment wanneer je iemand een naam geeft';

  @override
  String get voiceSetupTurnOn => 'Aanzetten';

  @override
  String get voiceSetupTeach => 'Leer Omi';

  @override
  String voiceBlockerRememberDetail(String name) {
    return 'Zet dit aan, zodat Omi $name de volgende keer kan herkennen.';
  }

  @override
  String get voiceBlockerCloudTitle => 'Audio in de cloud staat uit';

  @override
  String voiceBlockerCloudDetail(String name) {
    return 'Omi leert stemmen van opgeslagen opnamen. Zet audio in de cloud aan, zodat Omi $name kan herkennen.';
  }

  @override
  String get voiceNotSaved => 'Stem niet opgeslagen';

  @override
  String get personVoiceSection => 'Stem';

  @override
  String personVoiceRecognized(String name) {
    return 'Omi herkent de stem van $name';
  }

  @override
  String personVoiceLearning(String name) {
    return 'Omi leert de stem van $name…';
  }

  @override
  String get personVoiceNoSample => 'Nog geen stemfragment';

  @override
  String personVoiceNoSampleDetail(String name) {
    return 'Label $name in een gesprek en Omi bewaart een kort stemfragment.';
  }

  @override
  String personVoiceNeedsSeconds(int seconds, String name) {
    return 'Nog ongeveer $seconds s duidelijke spraak van $name is genoeg.';
  }

  @override
  String confidenceNextVoiceSetup(String name) {
    return 'Omi heeft ook een stemfragment van $name nodig. Rond eerst de steminstellingen bij Mensen af.';
  }

  @override
  String confidenceNextVoiceLabel(String name) {
    return 'Omi heeft ook een stemfragment van $name nodig. Label die persoon in een gesprek.';
  }

  @override
  String peopleDeletePartial(int deleted, int total) {
    return 'Niet iedereen kon worden verwijderd: $deleted/$total verwijderd. Probeer het opnieuw voor de rest.';
  }

  @override
  String get voiceProfileEndToTeach =>
      'Omi neemt nu een gesprek op. Beëindig het; Omi slaat het zoals gewoonlijk op en luistert daarna naar je stem.';

  @override
  String get voiceProfileEndAndTeach => 'Gesprek beëindigen en leren';

  @override
  String get voiceProfileOmiPaused => 'Je Omi staat op pauze. Hervat de opname om Omi je stem te leren.';

  @override
  String get voiceProfileCouldNotResume => 'De opname kon niet worden hervat. Probeer het opnieuw.';

  @override
  String get voiceProfileCouldNotEnd => 'Het gesprek kon niet worden beëindigd. Probeer het opnieuw.';

  @override
  String get voiceSetupReadyEmpty => 'Noem iemand in een gesprek, dan leert Omi de stem van die persoon herkennen';

  @override
  String get storageOnThisPhone => 'Op deze telefoon';

  @override
  String get storageOnYourOmi => 'Op je Omi';

  @override
  String storageOnPhoneAndOmi(String phone, String device) {
    return 'Op deze telefoon $phone · Op je Omi $device';
  }

  @override
  String storageDeletePendingTitle(String duration) {
    return '$duration audio verwijderen?';
  }

  @override
  String phoneKeptAudioTitle(String duration) {
    return '$duration op je telefoon';
  }

  @override
  String get phoneKeptAudioSubtitle =>
      'Omi heeft dit op je telefoon bewaard. Je telefoon transcribeert het gratis terwijl hij oplaadt.';

  @override
  String get phoneKeptAudioTranscribing => 'Bezig met transcriberen op deze telefoon…';

  @override
  String get phoneKeptAudioSettingUp => 'Transcriptie op je telefoon voorbereiden';

  @override
  String get phoneKeptAudioWaitingForWifi => 'Maak verbinding met wifi om transcriptie op je telefoon in te stellen';

  @override
  String get phoneKeptAudioUnsupported =>
      'Deze telefoon kan niet transcriberen op het apparaat. Upgrade naar Omi Pro voor transcriptie in de cloud.';

  @override
  String get processOnPhoneNow => 'Transcriberen op deze telefoon';

  @override
  String get useThisMonthsMinutes => 'Minuten van deze maand gebruiken';

  @override
  String get phoneKeptUploadStarted => 'Uploaden met de minuten van deze maand';

  @override
  String cloudHeldAudioTitle(String duration) {
    return '$duration in de wachtrij';
  }

  @override
  String get heldAudioWaitingTitle => 'Wacht op verwerking';

  @override
  String get heldAudioWaitingStatus => 'Wacht op verwerking';

  @override
  String get heldAudioKeptNotice => 'Opgeslagen op je telefoon. Onze servers bewaren hem 60 dagen.';

  @override
  String get heldAudioUpgradeToProcess => 'Upgrade om nu te verwerken';

  @override
  String get cloudHeldAudioBody =>
      'Nu verwerken gebruikt de minuten van deze maand, te beginnen met de nieuwste opnames.';

  @override
  String get cloudHeldAudioProcessing => 'Wordt verwerkt';

  @override
  String heldProcessStarted(String duration) {
    return '$duration wordt verwerkt';
  }

  @override
  String heldProcessPartial(String processed, String left) {
    return '$processed wordt verwerkt. $left paste niet binnen de minuten van deze maand.';
  }

  @override
  String get heldProcessNoMinutes => 'Geen minuten meer deze maand';

  @override
  String get heldProcessNothingWaiting => 'Er staat niets klaar om te verwerken';

  @override
  String get onDeviceChargingOnly => 'Alleen downloaden tijdens het opladen';

  @override
  String get onDeviceModelChoice => 'Model';

  @override
  String get onDeviceModelChoiceBody =>
      'Elk model ondersteunt andere talen. Alleen het model dat je gebruikt, wordt gedownload.';

  @override
  String get onDeviceModelAuto => 'Automatisch';

  @override
  String onDeviceModelAutoValue(String model) {
    return 'Automatisch ($model)';
  }

  @override
  String onDeviceModelAutoBody(String model) {
    return 'Kiest het model voor de taal van je transcriptie. Je gebruikt $model.';
  }

  @override
  String get onDeviceModelParakeetBody =>
      '25 Europese talen, waaronder Engels, Spaans, Frans, Duits, Italiaans, Portugees, Pools, Nederlands, Russisch en Oekraïens.';

  @override
  String get onDeviceModelSenseVoiceBody => 'Chinees, Kantonees, Japans, Koreaans en Engels.';

  @override
  String get onDeviceModelWhisperSmallBody =>
      'Bijna 100 talen. Gebruik dit model als de andere modellen jouw taal niet ondersteunen.';

  @override
  String get onDeviceModelWhisperBaseBody => 'Bijna 100 talen. Kleiner en sneller, maar minder nauwkeurig.';

  @override
  String get onDeviceModelLowMemory =>
      'Deze telefoon heeft minder dan 6 GB geheugen en gebruikt daarom Whisper base in plaats van de grotere modellen.';

  @override
  String get onDeviceModelSwitchTitle => 'Spraakmodel wijzigen?';

  @override
  String onDeviceModelSwitchMessage(String model, String size) {
    return 'Het huidige model wordt van deze telefoon verwijderd en $model ($size) wordt gedownload.';
  }

  @override
  String get onDeviceModelSwitch => 'Wijzigen';

  @override
  String get firmwareBatteryNeedsCharger =>
      'Zet Omi op de oplader om bij te werken. De batterijstatus is mogelijk verouderd.';

  @override
  String get pairingDeviceStillConnecting => 'Nog steeds aan het verbinden · houd hem bij je telefoon';

  @override
  String get pairingDeviceTapToRetry => 'Tik om opnieuw te proberen';

  @override
  String get pairingStopConnecting => 'Stop met verbinden';

  @override
  String pairingNotNearbyCount(int count) {
    return 'Niet in de buurt ($count)';
  }

  @override
  String get recapRecordedTitle => 'Opgenomen';

  @override
  String get recapRecordedExplainer => 'Opgenomen spraak in de gesprekken van deze samenvatting.';

  @override
  String get recapScreenTimeTitle => 'Schermtijd';

  @override
  String get recapScreenTimeExplainer => 'Van Omi voor Mac. Pauzes langer dan 5 minuten worden niet meegeteld.';

  @override
  String get recapNoMemories => 'Geen nieuwe herinneringen in deze samenvatting.';

  @override
  String get recapNoTasks => 'Geen nieuwe taken in deze samenvatting.';

  @override
  String get newOwnerOfferTitle => 'Voordat je gaat';

  @override
  String get newOwnerOfferSubtitle => 'Krijg je eerste jaar Omi Pro voor een eenmalige prijs voor nieuwe eigenaren.';

  @override
  String get newOwnerOfferPeriod => 'het eerste jaar';

  @override
  String newOwnerOfferThen(String regular) {
    return 'Daarna $regular/jaar. Opzeggen kan altijd.';
  }

  @override
  String newOwnerOfferEnds(String date) {
    return 'Aanbieding eindigt op $date';
  }

  @override
  String get newOwnerOfferCta => 'Pak de aanbieding';

  @override
  String newOwnerOfferFinePrint(String price, String regular) {
    return 'Vandaag wordt $price afgeschreven. Wordt verlengd voor $regular/jaar, tenzij je opzegt via Instellingen > Abonnement en gebruik.';
  }

  @override
  String newOwnerOfferRowMinutesMeta(String price, String date) {
    return 'Eerste jaar Pro voor $price tot $date';
  }

  @override
  String get newOwnerOfferLastDayTitle => 'Laatste dag van je prijs voor nieuwe eigenaren';

  @override
  String newOwnerOfferLastDayMeta(String price, String date) {
    return 'Je aanbieding van $price voor het eerste jaar Pro eindigt op $date';
  }

  @override
  String get connectAgentAdd => 'Agent toevoegen';

  @override
  String get connectAgentAddTitle => 'Agent toevoegen';

  @override
  String get connectAgentAddHint => 'Claude Code, Codex, mijn assistent…';

  @override
  String get connectAgentAddNameEmpty => 'Voer een naam voor de agent in.';

  @override
  String connectAgentAddNameTooLong(int max) {
    return 'Gebruik $max tekens of minder.';
  }

  @override
  String get connectAgentAddNameReserved => 'Gebruik een naam zonder “(Omi app)”.';

  @override
  String connectAgentAddNameTaken(String name) {
    return 'Je hebt al een agent genaamd $name verbonden. Open die in plaats daarvan vanuit de lijst.';
  }

  @override
  String get connectAgentKeyCopiedNote =>
      'Sleutel gekopieerd. Plak hem alleen in de geheime kluis van je agent en maak daarna je klembord leeg.';

  @override
  String get connectAgentCopyKeyQuestion => 'De sleutel zelf kopiëren?';

  @override
  String connectAgentCopyKeyMessage(String name) {
    return 'Iedereen met deze sleutel kan je Omi-herinneringen en gesprekken lezen totdat je hem intrekt. Plak hem alleen in de geheime kluis van $name, nooit in een chat.';
  }

  @override
  String get connectAgentCopyKey => 'Sleutel kopiëren';

  @override
  String get connectAgentKeyWhat => 'Sleutel';

  @override
  String disconnectAgentQuestion(String name) {
    return '$name verbreken?';
  }

  @override
  String get connectMuseStepPrompt => 'Plak de prompt in Muse';

  @override
  String get connectMuseStepClientId => 'Voer de client-ID van Omi in';

  @override
  String get connectMuseStepApprove => 'Open de link en meld je aan bij Omi';

  @override
  String get connectMuseCopyClientId => 'Client-ID kopiëren';

  @override
  String get connectMuseClientIdWhat => 'Client-ID';

  @override
  String get homeAgentCardTitle => 'Verbind de AI-tools die je al gebruikt met Omi';

  @override
  String get onboardingAiToolsTitle => 'Welke AI gebruik je?';

  @override
  String get onboardingAiToolsOther => 'Overig';

  @override
  String get moreAgents => 'Meer agenten';

  @override
  String get moreApps => 'Meer apps';

  @override
  String get connectAgentAgents => 'Agenten';

  @override
  String get connectAgentWaitingToConnect => 'Wacht op verbinding';

  @override
  String get connectAgentLinkOnce => 'De link werkt één keer en verloopt na 1 uur.';

  @override
  String get connectAgentNewLinkShort => 'Nieuwe link';

  @override
  String get onboardingAiToolsNone => 'Ik gebruik geen AI-tools';

  @override
  String get onboardingAiToolsPick => 'Kies er één om deze te verbinden met Omi.';

  @override
  String get deviceLinkNotConnected => 'Niet verbonden';

  @override
  String deviceLinkNotConnectedSince(String time) {
    return 'Niet verbonden sinds $time';
  }

  @override
  String deviceLinkNotNearby(String device) {
    return '$device is niet in de buurt';
  }

  @override
  String get deviceLinkNotNearbyHint => 'Breng het dichtbij of controleer of het is opgeladen';

  @override
  String get yourDaysTitle => 'Jouw dagen';

  @override
  String get yourDaysPreviousWeek => 'Vorige week';

  @override
  String get yourDaysNextWeek => 'Volgende week';

  @override
  String get yourDaysPreviousMonth => 'Vorige maand';

  @override
  String get yourDaysNextMonth => 'Volgende maand';

  @override
  String get yourDaysLoadFailed => 'Kon jouw dagen niet laden';

  @override
  String get yourDaysCountsPartial => 'In deze tellingen ontbreken mogelijk enkele gesprekken';

  @override
  String get yourDaysAskAboutWeek => 'Vraag over deze week';

  @override
  String get yourDaysTodaySoFar => 'Vandaag tot nu toe';

  @override
  String yourDaysRecapTonight(String time) {
    return 'samenvatting vanavond om $time';
  }

  @override
  String get yourDaysNoRecapYet => 'Nog geen samenvatting';

  @override
  String get yourDaysWriteRecap => 'Samenvatting schrijven';

  @override
  String get yourDaysWriting => 'Schrijven…';

  @override
  String get yourDaysNothingRecorded => 'Niets opgenomen';

  @override
  String get yourDaysLight => 'Weinig';

  @override
  String get yourDaysBusy => 'Veel';

  @override
  String yourDaysDayCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count dagen',
      one: '1 dag',
    );
    return '$_temp0';
  }

  @override
  String get yourDaysSummarize => 'Vat deze dagen samen';

  @override
  String get yourDaysAsk => 'Vraag ernaar';

  @override
  String get yourDaysSeeConversations => 'Gesprekken bekijken';

  @override
  String yourDaysSummarizePrompt(String range) {
    return 'Vat mijn dagen samen ($range): wat er gebeurde, wat ik besloot en wat nog openstaat.';
  }

  @override
  String get activityLogTitle => 'Activiteitenlog';

  @override
  String get activityLogChangesTitle => 'Wijzigingen door Omi';

  @override
  String get activityLogHistoryTitle => 'Verwerkingsgeschiedenis';

  @override
  String get activityLogHistoryEmpty => 'Niets te tonen';

  @override
  String get activityLogAllChanges => 'Alle wijzigingen';

  @override
  String activityLogTidiedPeople(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count personen opgeschoond',
      one: '1 persoon opgeschoond',
    );
    return '$_temp0';
  }

  @override
  String activityLogChangedMemories(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count herinneringen bijgewerkt',
      one: '1 herinnering bijgewerkt',
    );
    return '$_temp0';
  }

  @override
  String activityLogChangedTasks(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count taken bijgewerkt',
      one: '1 taak bijgewerkt',
    );
    return '$_temp0';
  }

  @override
  String activityLogFixedTerms(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count spellingen gecorrigeerd',
      one: '1 spelling gecorrigeerd',
    );
    return '$_temp0';
  }

  @override
  String activityLogChangedConversations(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count gesprekken bijgewerkt',
      one: '1 gesprek bijgewerkt',
    );
    return '$_temp0';
  }

  @override
  String activityLogMadeChanges(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count wijzigingen uitgevoerd',
      one: '1 wijziging uitgevoerd',
    );
    return '$_temp0';
  }

  @override
  String dayPageRecordingAt(String time) {
    return 'Opname · $time';
  }

  @override
  String dayPageDreamPeople(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Dream heeft $count personen opgeschoond',
      one: 'Dream heeft 1 persoon opgeschoond',
    );
    return '$_temp0';
  }

  @override
  String dayPageDreamChanges(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Dream heeft $count wijzigingen uitgevoerd',
      one: 'Dream heeft 1 wijziging uitgevoerd',
    );
    return '$_temp0';
  }

  @override
  String phoneOnlyCardTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count opnames alleen op deze telefoon',
      one: '1 opname alleen op deze telefoon',
    );
    return '$_temp0';
  }

  @override
  String phoneOnlySendBefore(String date) {
    return 'Versturen vóór $date';
  }

  @override
  String get phoneOnlyTapToTryAgain => 'Tik om het opnieuw te proberen';

  @override
  String get phoneOnlyRecordingPaused => 'Opname gepauzeerd';

  @override
  String get phoneOnlySheetTitle => 'Alleen op deze telefoon';

  @override
  String get phoneOnlySheetBody => 'Omi kan audio tot 60 dagen oud transcriberen.';

  @override
  String phoneOnlyDaysLeft(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Nog $count dagen',
      one: 'Nog 1 dag',
      zero: 'Laatste dag',
    );
    return '$_temp0';
  }

  @override
  String get phoneOnlyTranscribeAll => 'Alles transcriberen';

  @override
  String get phoneOnlyTranscribeBoth => 'Beide transcriberen';

  @override
  String get phoneOnlyRemindLater => 'Herinner mij over 3 dagen';

  @override
  String get phoneOnlySaveAudio => 'Audio opslaan';

  @override
  String get phoneOnlySaveAll => 'Alles opslaan';

  @override
  String get phoneOnlySaveFailed => 'Kan de audio niet opslaan.';

  @override
  String get phoneOnlyTooOld => 'Te oud om te transcriberen';

  @override
  String get yourDaysAskWeekDraft => 'Vat deze week samen';

  @override
  String get yourDaysAskDaysDraft => 'Vat deze dagen samen';

  @override
  String activityLogMoreChanges(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '+$count meer',
      one: '+1 meer',
    );
    return '$_temp0';
  }

  @override
  String get connectAgentIntroTitle => 'Verbind Omi met je AI-agenten';

  @override
  String get onboardingAiToolsMemoryTitle => 'Geef je AI een geheugen';

  @override
  String get onboardingAgentExample1 => 'Priya wil de Halvorsen-factuur uiterlijk donderdag. Zal ik die opstellen?';

  @override
  String get onboardingAgentExample2 => 'Marcus wil dinsdag om 10 uur de prijzen bespreken. Uitnodiging sturen?';

  @override
  String get onboardingAgentExample3 => 'Volgens Dana hangt verlenging af van de onboardingfix. Antwoord opstellen?';

  @override
  String get onboardingAgentExample4 => 'Lena zegt dat het teamuitje naar Asheville is verplaatst. Hotel omboeken?';

  @override
  String get onboardingAgentExample5 => 'Joon wil de beveiligingsvragenlijst vóór het Acme-gesprek. Beginnen?';

  @override
  String get onboardingAgentExample6 => 'Het bestuur wil klantverloop zien in plaats van omzet. Rapport aanpassen?';

  @override
  String get onboardingAgentExample7 => 'Tom verzet jullie 1-op-1 naar woensdag en wil vooraf de conceptroadmap.';

  @override
  String get onboardingAgentExample8 => 'Kenji wil uiterlijk de 14e vijf kandidaten overhouden. Zal ik selecteren?';

  @override
  String get onboardingAgentExample9 => 'Je zou Ben na het gesprek antwoorden over de pilotprijs. Concept maken?';

  @override
  String get onboardingAgentExample10 =>
      'Rosa’s team wil vóór de bespreking van maandag een schriftelijk migratieplan.';

  @override
  String get onboardingAgentExample11 => 'Mia is zaterdag jarig. Ze noemde een blauwe jas. Zal ik die zoeken?';

  @override
  String get onboardingAgentExample12 => 'Oma wordt in juni 90. Zal ik je eraan herinneren haar die week te bellen?';

  @override
  String get onboardingAgentExample13 => 'Jonah wil voor zijn verjaardag die rode robotbouwset. Zal ik die zoeken?';

  @override
  String get onboardingAgentExample14 => 'Keiko treedt donderdag om 18.00 uur op. Zal ik je gesprek verzetten?';

  @override
  String get onboardingAgentExample15 =>
      'Ravi’s zus komt vrijdag langs. Zal ik iets bedenken om met z’n vieren te eten?';

  @override
  String get onboardingAgentExample16 => 'Jullie jubileum is de 14e. Je zei dat Maren een platenspeler wil.';

  @override
  String get onboardingAgentExample17 => 'Hana vroeg om je recept voor zuurdesemstarter. Zal ik het sturen?';

  @override
  String get onboardingAgentExample18 => 'Je moeder wordt in april 60. Zal ik een reis naar Kyoto gaan plannen?';

  @override
  String get onboardingAgentExample19 => 'Je hebt Noor de foto’s van Eid beloofd. Zal ik ze nu delen?';

  @override
  String get onboardingAgentExample20 => 'Dev landt vrijdag om 9.40 uur. Je zou hem ophalen. In je agenda zetten?';

  @override
  String get onboardingAgentExample21 => 'De loodgieter komt dinsdag tussen 8 en 12 uur. Die ochtend vrijhouden?';

  @override
  String get onboardingAgentExample22 =>
      'De garage zegt dat de remmen vóór maart vervangen moeten zijn. \$ 640. Herinnering instellen?';

  @override
  String get onboardingAgentExample23 =>
      'Mevrouw Okafor wil het excursieformulier uiterlijk maandag. Je eraan herinneren?';

  @override
  String get onboardingAgentExample24 => 'Je huur gaat op 1 februari naar \$ 1.850. Datum van de kennisgeving checken?';

  @override
  String get onboardingAgentExample25 => 'Je zei dat de eieren en havermelk op zijn. Allebei op je lijstje zetten?';

  @override
  String get onboardingAgentExample26 => 'Je paspoort verloopt in mei. Zal ik de verlenging in gang zetten?';

  @override
  String get onboardingAgentExample27 => 'Pianoles gaat naar donderdag om 16.15 uur. Maya’s ophaaltijden aanpassen?';

  @override
  String get onboardingAgentExample28 => 'Volgens de dierenarts moet Biscuit op 3 maart een prik. Afspraak maken?';

  @override
  String get onboardingAgentExample29 => 'Het vergunningenloket sluit vrijdag om 16.00 uur. Donderdag gaan?';

  @override
  String get onboardingAgentExample30 => 'Je boekhouder wil de bonnen uiterlijk 31 januari. Zal ik een map aanmaken?';

  @override
  String get onboardingAgentExample31 => 'Je zei dat je Portugees wilt leren. Tien minuten per dag inplannen?';

  @override
  String get onboardingAgentExample32 =>
      'Jij vond de ramenzaak op 5th Avenue de beste van de stad. Ik heb ’m opgeslagen.';

  @override
  String get onboardingAgentExample33 => 'Je noemde de marathon deze week al drie keer. Wil je een trainingsschema?';

  @override
  String get onboardingAgentExample34 => 'Drie mensen tipten hetzelfde Kyoto-boek. Het staat op je leeslijst.';

  @override
  String get onboardingAgentExample35 => 'Je zou je vader terugbellen. Zal ik zondag 20 minuten vrijhouden?';

  @override
  String get onboardingAgentExample36 => 'Ik heb je idee van onderweg opgeslagen, een minibieb voor de hal.';

  @override
  String get onboardingAgentExample37 => 'Je wilt Maya donderdag naar die baan vragen. Zal ik wat punten voorbereiden?';

  @override
  String get onboardingAgentExample38 => 'Je collegesamenvatting bevat drie kernpunten en je vraag. Wil je ’m zien?';

  @override
  String get onboardingAgentExample39 => 'Aan tafel zei je dat Lissabon in 2019 was, niet in 2018. Even checken?';

  @override
  String get onboardingAgentExample40 => 'Tijdens de wandeling beloofde je Jen het recept. Zal ik het nu sturen?';

  @override
  String get onboardingAgentExample41 => 'Je dochter vroeg drie keer naar de maan. Wil je een antwoord voor kinderen?';

  @override
  String get onboardingAgentExample42 => 'Je noemde de aannemer ‘die man met het busje’. Wil je zijn nummer?';

  @override
  String get onboardingAgentExample43 =>
      'Op de gang zei je ‘donderdag weer naar het budget kijken’. In je agenda zetten?';

  @override
  String get onboardingAgentExample44 => 'Je zou zaterdag 5 km lopen. Gaat het door? Herinnering om 6.30 uur?';

  @override
  String get onboardingAgentExample45 =>
      'Je zei tegen Ana dat Berlijn niet doorgaat. Zal ik de hotelreservering annuleren?';

  @override
  String get onboardingAgentExample46 => 'De Thai sluit om tien uur. Het is 21.40 uur. Zal ik alvast bellen?';

  @override
  String get onboardingAgentExample47 => 'Je zei dat de basilicum slap hangt. Zal ik je herinneren water te geven?';

  @override
  String get homeListeningHintMessage =>
      'Praat zoals altijd. Een samenvatting verschijnt een paar minuten nadat je klaar bent.';

  @override
  String get homeSampleConversationTitle => 'Je eerste dag met Omi';

  @override
  String get homeSampleConversationLabel => 'Voorbeeld';

  @override
  String get homeSampleConversationSummary =>
      'De tandartspraktijk moet je gebitsreiniging van donderdag verzetten. Ze boden vrijdag om 10 uur aan en houden die vrij als je voor woensdag terugbelt.';

  @override
  String get homeSampleConversationTask => 'Bel de tandartspraktijk voor woensdag om vrijdag 10 uur te bevestigen';

  @override
  String get homeSampleConversationLine1 =>
      'Hallo, u spreekt met de tandartspraktijk. We moeten uw gebitsreiniging van donderdag verzetten.';

  @override
  String get homeSampleConversationLine2 => 'Vrijdag zou kunnen. Ik kijk het na en bel u terug.';

  @override
  String get homeSampleConversationLine3 =>
      'Prima. Vrijdag om 10 uur is vrij. Bel ons voor woensdag, dan houden we die voor u vrij.';

  @override
  String phoneOnlySavePreparing(int done, int total) {
    final intl.NumberFormat doneNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String doneString = doneNumberFormat.format(done);
    final intl.NumberFormat totalNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String totalString = totalNumberFormat.format(total);

    return 'Voorbereiden $doneString van $totalString';
  }

  @override
  String phoneOnlySavePartial(int saved, int total, int failed) {
    final intl.NumberFormat savedNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String savedString = savedNumberFormat.format(saved);
    final intl.NumberFormat totalNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String totalString = totalNumberFormat.format(total);
    final intl.NumberFormat failedNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String failedString = failedNumberFormat.format(failed);

    return '$savedString van $totalString bestanden opgeslagen. $failedString konden niet worden gelezen.';
  }

  @override
  String phoneOnlySaveNoSpace(int gigabytes) {
    final intl.NumberFormat gigabytesNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String gigabytesString = gigabytesNumberFormat.format(gigabytes);

    return 'Niet genoeg vrije ruimte. Voor het opslaan van deze audio is ongeveer $gigabytesString GB nodig.';
  }

  @override
  String phoneOnlySaveUnmatchedTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count opnamen kunnen niet aan je account worden gekoppeld',
      one: '1 opname kan niet aan je account worden gekoppeld',
    );
    return '$_temp0';
  }

  @override
  String phoneOnlySaveUnmatchedMessage(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Deze komen mogelijk van een ander account dat op deze telefoon is gebruikt.',
      one: 'Deze komt mogelijk van een ander account dat op deze telefoon is gebruikt.',
    );
    return '$_temp0';
  }

  @override
  String get phoneOnlyDownloadAll => 'Alles downloaden';

  @override
  String get captureCheckSttKey => 'API-sleutel controleren';

  @override
  String get captureSttAudioRefused => 'Deel van de audio niet getranscribeerd';

  @override
  String get capturePhoneWarm => 'Telefoon warm, gepauzeerd';

  @override
  String cancelOfferMoreDaysBody(int days, String date) {
    return 'Krijg $days extra dagen gratis. Je proefperiode loopt nu tot $date.';
  }

  @override
  String cancelOfferMoreDaysAccept(int days) {
    return 'Krijg $days extra dagen gratis';
  }

  @override
  String cancelOfferMoreDaysApplied(String date) {
    return 'Klaar. Je gratis proefperiode loopt nu tot $date.';
  }

  @override
  String cancelOfferPerMonthFirstYear(String price) {
    return '$price/mnd in je eerste jaar';
  }

  @override
  String cancelOfferPerMonthNextYear(String price) {
    return '$price/mnd in je volgende jaar';
  }

  @override
  String cancelOfferBilledYearly(String amount, String date, String renewal) {
    return 'Jaarlijks gefactureerd: $amount op $date, daarna $renewal per jaar. Vandaag wordt er niets afgeschreven.';
  }

  @override
  String cancelOfferSwitchToYearly(String amount, String date, String renewal) {
    return 'Je abonnement wordt jaarlijks. Jaarlijks gefactureerd: $amount op $date, daarna $renewal per jaar. Vandaag wordt er niets afgeschreven.';
  }

  @override
  String cancelOfferStayPerMonth(String price) {
    return 'Blijf voor $price/mnd';
  }

  @override
  String cancelOfferBilledApplied(String amount, String date) {
    return 'Klaar. $amount wordt afgeschreven op $date.';
  }

  @override
  String cancelOfferConfirmTitle(String amount, String date) {
    return '$amount, gefactureerd op $date';
  }

  @override
  String cancelOfferConfirmBody(String price, String renewal) {
    return 'Dat is $price/mnd voor een jaar, daarna $renewal per jaar. Vandaag wordt er niets afgeschreven.';
  }

  @override
  String cancelOfferConfirmSwitchBody(String price, String renewal) {
    return 'Je abonnement wordt jaarlijks. Dat is $price/mnd voor een jaar, daarna $renewal per jaar. Vandaag wordt er niets afgeschreven.';
  }

  @override
  String get cancelOfferConfirmKeep => 'Mijn abonnement behouden';

  @override
  String get cancelTrialTitle30 => '30 dagen gratis';

  @override
  String get cancelTrialTitle45 => 'Nog 15 dagen gratis';

  @override
  String get cancelTrialSub30 => 'Een week vliegt voorbij. De hele maand is van ons.';

  @override
  String get cancelTrialSub45 => 'Nog niet zeker? Neem de tijd, wij trakteren.';

  @override
  String get cancelTrialBadge => 'Eenmalig aanbod';

  @override
  String get cancelTrialWas7 => '7 dagen';

  @override
  String get cancelTrialWas30 => '30 dagen';

  @override
  String get cancelTrialFree30 => '30 dagen\ngratis';

  @override
  String get cancelTrialFree45 => '45 dagen\ngratis';

  @override
  String get cancelTrialUnit => 'Omi Pro';

  @override
  String get cancelTrialToday => 'Vandaag \$0';

  @override
  String get cancelTrialTodayBody => 'Alles in Pro blijft ontgrendeld.';

  @override
  String get cancelTrialReminder => 'Geen verrassingen';

  @override
  String get cancelTrialReminderBody => 'We herinneren je er 3 dagen voor het einde aan.';

  @override
  String cancelTrialTermsYear(String date, String price) {
    return 'Gratis tot $date, daarna $price per jaar. Zeg op wanneer je wilt vóór die datum.';
  }

  @override
  String cancelTrialTermsMonth(String date, String price) {
    return 'Gratis tot $date, daarna $price per maand. Zeg op wanneer je wilt vóór die datum.';
  }

  @override
  String get cancelTrialAccept30 => 'Claim 30 gratis dagen';

  @override
  String get cancelTrialAccept45 => 'Claim nog 15 gratis dagen';

  @override
  String cancelPaidTitleMonth(String price) {
    return 'Je volgende maand voor $price';
  }

  @override
  String get cancelPaidTitleYear => 'Wij betalen de helft van je volgende jaar';

  @override
  String get cancelPaidSubtitle => 'Blijf bij Omi Pro en behoud alles wat je hebt.';

  @override
  String cancelPaidAcceptMonth(String price) {
    return 'Een maand voor $price nemen';
  }

  @override
  String get cancelPaidAcceptYear => '6 maanden gratis krijgen';

  @override
  String get cancelPaidFreeYear => '6 maanden\ngratis';

  @override
  String get cancelPaidUnitYear => 'in je volgende abonnementsjaar';

  @override
  String get cancelPaidUnitMonth => 'voor een volle maand Omi Pro';

  @override
  String cancelPaidTodayYear(String date) {
    return 'Je hebt betaald tot $date.';
  }

  @override
  String cancelPaidTodayMonth(String price, String date) {
    return 'Je maand voor $price begint op $date.';
  }

  @override
  String get cancelPaidFact => 'Alles blijft beschikbaar';

  @override
  String get cancelPaidFactBody => 'Behoud alle functies van Omi Pro.';

  @override
  String cancelPaidTermsMonth(String price, String date, String renewal, String renewalDate) {
    return '$price op $date, daarna $renewal per maand vanaf $renewalDate. Je kunt altijd opzeggen.';
  }

  @override
  String cancelPaidTermsYear(String price, String date, String renewal, String renewalDate) {
    return '$price voor het jaar op $date, daarna $renewal per jaar vanaf $renewalDate. Je kunt altijd opzeggen.';
  }

  @override
  String get deviceCalendarTitle => 'Apparaatagenda';

  @override
  String get deviceCalendarConnectBody => 'Synchroniseer agenda\'s van dit apparaat voor vergadernotities en chat.';

  @override
  String get deviceCalendarAccessOff => 'Agendatoegang staat uit. Zet deze aan in Instellingen.';

  @override
  String get deviceCalendarNoCalendars => 'Geen agenda\'s op dit apparaat.';

  @override
  String get deviceCalendarOnThisDevice => 'Op dit apparaat';

  @override
  String get deviceCalendarSynced => 'Agenda gesynchroniseerd';

  @override
  String get paywallTrialMonthlyNoTrial => 'Geen gratis proefperiode';

  @override
  String paywallTrialChargedToday(String price) {
    return '$price, vandaag afgeschreven';
  }

  @override
  String get paywallPlanHeadline => 'Dit krijg je met Omi Pro.';

  @override
  String get syncWaitingAutoRetry =>
      'Je audio is opgeslagen op deze telefoon. Omi blijft proberen het automatisch te uploaden.';

  @override
  String get syncBackupChecking => 'Omi controleert of de server alle live opgenomen audio heeft ontvangen.';

  @override
  String syncDeleteWholeRecording(int count) {
    return 'Hiermee worden alle $count audiobestanden in deze opname verwijderd.';
  }

  @override
  String syncPhonePending(String duration) {
    return '$duration op deze telefoon zonder bevestigde transcriptie';
  }

  @override
  String get syncReviewRecordings => 'Opnames beoordelen';

  @override
  String syncPhoneReviewBody(String duration) {
    return 'Wil je $duration aan opnames van deze telefoon naar Omi sturen voor transcriptie? Dit gebruikt cloudminuten.';
  }

  @override
  String get syncSendToCloud => 'Naar cloud verzenden';

  @override
  String get syncKeepOnPhone => 'Op telefoon houden';

  @override
  String get syncPhoneReviewFailed =>
      'Deze opnames zijn nu niet beschikbaar voor cloudtranscriptie. Probeer het later opnieuw.';

  @override
  String get checkingRecording => 'Opname wordt gecontroleerd…';

  @override
  String get noFailedRecordings => 'Geen mislukte opnames';

  @override
  String get reprocessShort => 'Opnieuw verwerken';

  @override
  String chatSourcesCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count bronnen',
      one: '1 bron',
    );
    return '$_temp0';
  }

  @override
  String get taskProjects => 'Projecten';

  @override
  String get taskProjectUnknown => 'Project niet beschikbaar';

  @override
  String get taskProjectNew => 'Nieuw project';

  @override
  String get taskProjectRename => 'Project hernoemen';

  @override
  String get taskProjectArchive => 'Project archiveren';

  @override
  String get taskProjectRestore => 'Project herstellen';

  @override
  String get taskProjectAnchor => 'Kies een niet-toegewezen taak om dit project te starten.';

  @override
  String get taskProjectName => 'Projectnaam';

  @override
  String get taskProjectMove => 'Verplaats naar project';

  @override
  String get taskProjectError => 'Kan het project niet bijwerken. Probeer het opnieuw.';

  @override
  String get taskProjectLoadError => 'Kan de projecten niet laden.';

  @override
  String get taskProjectPartial =>
      'Sommige taken konden niet worden verplaatst. Controleer of het project en de taken hetzelfde doel delen.';

  @override
  String get taskProjectArchived => 'Gearchiveerd';

  @override
  String get taskProjectMismatch => 'Kies een open project met hetzelfde doel.';

  @override
  String taskProjectAuto(String name) {
    return 'Toegevoegd aan $name';
  }

  @override
  String get taskProjectCreateFailed => 'Kan geen nieuw project maken. Deze taak heeft mogelijk al een project.';

  @override
  String get projectCreateAction => 'Project maken';

  @override
  String get projectFirstTask => 'Eerste taak';

  @override
  String get projectChooseTask => 'Kies een bestaande taak';

  @override
  String get projectNoProjects => 'Nog geen projecten';

  @override
  String get projectEmptyHint => 'Groepeer gerelateerde taken in een project om ze bij elkaar te houden.';

  @override
  String get projectAlreadyExists => 'Er bestaat al een project met deze naam.';

  @override
  String get projectArchivedHint => 'Herstel dit project voordat je taken toevoegt.';

  @override
  String get projectSavedTaskRetry => 'Taak opgeslagen. Probeer het opnieuw om het maken van het project af te ronden.';

  @override
  String get projectUseTask => 'Deze taak gebruiken';

  @override
  String get projectChooseTitle => 'Kies een taak';

  @override
  String get projectCreatedFeedback => 'Project gemaakt';

  @override
  String get taskProjectPickerTitle => 'Project';

  @override
  String get syncDetailsWaitingToUpload => 'Wacht op upload';

  @override
  String get syncDetailsOnDeviceOnly => 'Alleen op apparaat';

  @override
  String get dreamReportExplainer =>
      'Dream ruimt je account op de achtergrond op. Het corrigeert typfouten en verkeerd gehoorde namen in je gesprekken, voegt duplicaten samen en zet wat je bespreekt om in herinneringen en voorgestelde taken.';

  @override
  String get dreamReportPassExplainer =>
      'Elke uitvoering is een ronde: één controle van wat er sinds de vorige keer in je account is gewijzigd. Je kunt elke wijziging die Dream aanbrengt ongedaan maken in Recente wijzigingen.';

  @override
  String get googleTasksDueDateOnly =>
      'Je taken worden gesynchroniseerd met je Google Tasks-account. Google Tasks bewaart alleen de vervaldatum, niet de tijd, dus de eigen herinneringen van Omi waarschuwen je alsnog op de door jou ingestelde tijd.';

  @override
  String get phoneRecordingsPickerTitle => 'Opnames op je apparaat';

  @override
  String get phoneRecordingsPickerHint =>
      'Kies de opnames om in de cloud te transcriberen. Er wordt niets verzonden totdat je bevestigt.';

  @override
  String get phoneRecordingsSearch => 'Zoeken op dag of tijd';

  @override
  String get phoneRecordingFromOmi => 'Van Omi';

  @override
  String phoneRecordingsSelected(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count opnames geselecteerd',
      one: '1 opname geselecteerd',
    );
    return '$_temp0';
  }

  @override
  String phoneRecordingsSendDuration(String duration) {
    return 'Verstuur $duration naar de cloud';
  }

  @override
  String phoneRecordingsSendTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count opnames naar de cloud versturen?',
      one: '1 opname naar de cloud versturen?',
    );
    return '$_temp0';
  }

  @override
  String get storageSavedBackupsTitle => 'Back-ups van opgeslagen gesprekken';

  @override
  String get storageSavedBackupsSubtitle =>
      'Je gesprekken zijn al opgeslagen. Als je deze telefoonkopieën verwijdert, maak je ruimte vrij, maar korte hiaten die de transcriptie op het apparaat heeft gemist, kunnen niet worden hersteld.';

  @override
  String get storageDeleteBackups => 'Back-ups van deze telefoon verwijderen';

  @override
  String storageDeleteBackupsTitle(String duration) {
    return '$duration aan gespreksback-ups verwijderen?';
  }

  @override
  String get storageDeleteBackupsMessage =>
      'Je opgeslagen gesprekken blijven behouden. Korte hiaten die de transcriptie op het apparaat heeft gemist, kunnen daarna niet meer uit deze kopieën worden hersteld. Tijdens het verwijderen wordt synchronisatie gepauzeerd.';

  @override
  String storageDeleteAllBackupsNote(String duration) {
    return 'Hiermee worden ook $duration aan back-ups van opgeslagen gesprekken verwijderd. Korte hiaten die de transcriptie op het apparaat heeft gemist, kunnen daarna niet meer worden hersteld.';
  }

  @override
  String get diagnosticsHistoryUnavailable => 'Verbindingsgeschiedenis niet beschikbaar';

  @override
  String get beeAudioKeyTitle => 'Bee-audiosleutel';

  @override
  String get beeAudioKeyIntro =>
      'Bee-firmware 0.6.1 en nieuwer versleutelt audio. Omi ontsleutelt die op deze telefoon met de sleutel van je armband. Een armband die al een sleutel heeft, accepteert geen nieuwe, dus Omi heeft de sleutel nodig die de armband al gebruikt. Haal hem op met je Bee-login of plak hem als je hem hebt. Een sleutel hoeft maar één keer opgehaald te worden en wordt daarna hergebruikt.';

  @override
  String get beeAudioKeyStoredNone => 'Geen sleutel opgeslagen voor deze armband';

  @override
  String get beeAudioKeyStoredToken => 'Opgeslagen: volledig Bee-sleuteltoken';

  @override
  String get beeAudioKeyStoredBareKey => 'Opgeslagen: audiosleutel van 16 bytes';

  @override
  String beeAudioKeyLastConnection(String status) {
    return 'Laatste verbinding: $status';
  }

  @override
  String get beeAudioKeyFetchTitle => 'Sleutel ophalen met je Bee-login';

  @override
  String get beeAudioKeyFetchBody =>
      'Omi doet dezelfde verzoeken als de Bee-app. Plak je sessietoken (de x-bee-token-header uit een verzoek van de Bee-app) en je herstelzin, of de waarden x-bee-proof en x-bee-secret uit hetzelfde verzoek. Ze gaan alleen naar de servers van Bee en worden niet opgeslagen. Alleen de opgehaalde sleutel wordt bewaard, in de beveiligde opslag van deze telefoon.';

  @override
  String get beeAudioKeyConnectFirst => 'Verbind eerst de armband zodat Omi de apparaat-ID kan uitlezen.';

  @override
  String get beeAudioKeySessionTokenLabel => 'Sessietoken (x-bee-token)';

  @override
  String get beeAudioKeyPassphraseLabel => 'Herstelzin';

  @override
  String get beeAudioKeyOrProofSecret => 'Of, in plaats van de herstelzin:';

  @override
  String get beeAudioKeyProofLabel => 'Bewijs (x-bee-proof)';

  @override
  String get beeAudioKeySecretLabel => 'Geheim (x-bee-secret)';

  @override
  String get beeAudioKeyFetchButton => 'Sleutel ophalen';

  @override
  String get beeAudioKeyFetching => 'Ophalen...';

  @override
  String get beeAudioKeyPasteTitle => 'Plak een sleutel die je al hebt';

  @override
  String get beeAudioKeyPasteBody =>
      'Plak de audiosleutel van 16 bytes of het volledige Bee-sleuteltoken van 108 bytes, als hex of base64. Een volledig sleutelinstallatieframe werkt ook, de voorloop 18 C0 wordt automatisch verwijderd.';

  @override
  String get beeAudioKeyPasteLabel => 'Sleutel of sleuteltoken';

  @override
  String get beeAudioKeyInvalid =>
      'Verwacht een sleutel van 16 bytes of een Bee-sleuteltoken van 108 bytes, als hex of base64.';

  @override
  String get beeAudioKeyWrongBracelet => 'Dit sleuteltoken is uitgegeven voor een andere armband.';

  @override
  String get beeAudioKeySave => 'Sleutel opslaan';

  @override
  String get beeAudioKeyReplace => 'Sleutel vervangen';

  @override
  String get beeAudioKeyCopy => 'Sleutel kopiëren';

  @override
  String get beeAudioKeyRemove => 'Sleutel verwijderen';

  @override
  String get beeAudioKeyRemoveTitle => 'Bee-audiosleutel verwijderen?';

  @override
  String get beeAudioKeyRemoveBody =>
      'Omi kan audio van deze armband pas weer ontsleutelen als je de sleutel opnieuw toevoegt. De sleutel op de armband verandert niet. Kopieer de sleutel eerst als je hem wilt bewaren.';

  @override
  String get beeAudioKeySaved =>
      'Sleutel opgeslagen. Verbreek de verbinding met de armband en maak opnieuw verbinding om hem te gebruiken.';

  @override
  String get beeAudioKeyCopied => 'Sleutel gekopieerd. Bewaar hem op een privéplek.';

  @override
  String get beeAudioKeySaveFailed => 'Kan de sleutel niet opslaan.';

  @override
  String get beeAudioKeyFetchFailed => 'Kan de sleutel niet ophalen. Probeer het opnieuw.';

  @override
  String get beeFetchSessionRejected =>
      'Bee heeft het sessietoken niet geaccepteerd. Kopieer een nieuw token en probeer het opnieuw.';

  @override
  String get beeFetchRecoveryNotFound => 'Bee heeft geen herstelsleutel voor dit account teruggegeven.';

  @override
  String get beeFetchWrongPassphrase => 'De herstelzin klopt niet. Controleer de woorden en probeer het opnieuw.';

  @override
  String get beeFetchCredentialsRejected => 'Bee heeft het bewijs en geheim niet geaccepteerd.';

  @override
  String get beeFetchUnreadableResponse => 'Het antwoord van Bee bevatte geen sleuteltoken voor deze armband.';

  @override
  String get beeFetchNetwork =>
      'Kan de servers van Bee niet bereiken. Controleer je verbinding en probeer het opnieuw.';

  @override
  String get beeFetchServerError => 'De server van Bee gaf een fout. Probeer het later opnieuw.';

  @override
  String get beeEncryptionReady => 'Versleutelde audio werkt.';

  @override
  String get beeEncryptionAwaitingAudio => 'Sleutel ingesteld. Wachten op audio van de armband om hem te bevestigen.';

  @override
  String get beeEncryptionOpus => 'De armband stuurt Opus-audio, die Omi van Bee nog niet decodeert.';

  @override
  String get beeEncryptionNoSecureIds => 'De armband reageerde niet op het verzoek om een beveiligde ID.';

  @override
  String get beeEncryptionSealedNoKey =>
      'De armband heeft al een sleutel. Haal hem hier op of plak hem, en maak daarna opnieuw verbinding.';

  @override
  String get beeEncryptionNeedsFullToken =>
      'De armband heeft nog geen sleutel en heeft het volledige Bee-sleuteltoken van 108 bytes nodig. Haal het op met je Bee-login.';

  @override
  String get beeEncryptionInstallNoReply => 'De armband reageerde niet op de sleutelinstallatie.';

  @override
  String get beeEncryptionInstallRejected => 'De armband heeft het sleuteltoken geweigerd.';

  @override
  String get beeEncryptionNoSessionNonce => 'De armband heeft geen sessie-nonce gestuurd.';

  @override
  String get beeEncryptionKeyDoesNotDecrypt =>
      'Er komt audio binnen, maar die wordt niet ontsleuteld. De opgeslagen sleutel is waarschijnlijk niet van deze armband.';

  @override
  String get beeEncryptionSetupFailed =>
      'Instellen van versleutelde audio is mislukt. Maak opnieuw verbinding om het nog eens te proberen.';

  @override
  String beeFirmwareNeedsKey(String name, String version) {
    return 'Je $name draait firmware v$version, die de audio versleutelt.\n\nOmi kan die decoderen zodra het de audiosleutel van de armband heeft: open Apparaatinstellingen, tik op Bee-audiosleutel, haal de sleutel op met je Bee-login of plak een sleutel die je al hebt, en maak daarna opnieuw verbinding.\n\nZolang er geen sleutel is toegevoegd, werkt audio-opname niet met deze firmware.';
  }

  @override
  String get beeAudioKeyCopyTitle => 'Sleutel kopiëren?';

  @override
  String get beeAudioKeyCopyBody =>
      'Iedereen met deze sleutel kan de audio van je armband ontsleutelen, en andere apps kunnen het klembord lezen. Plak hem meteen op een privéplek. Omi wist het klembord na 1 minuut.';

  @override
  String get restoreNoPlanHint =>
      'Geen actief plan gevonden. Bevat je aankoop Pro? Kijk in je bestel-e-mail voor een link of code.';

  @override
  String get restoreEnterCode => 'Code invoeren';

  @override
  String get shopifyClaimUsed => 'Dit aanbod is al ingewisseld.';

  @override
  String get shopifyClaimHasPlan => 'Je hebt al een actief plan.';

  @override
  String get shopifyClaimRevoked => 'Dit aanbod is niet meer beschikbaar.';

  @override
  String get shopifyClaimInvalid => 'Deze link is ongeldig. Kijk in je bestel-e-mail voor de originele link.';

  @override
  String get shopifyClaimFailed => 'Het activeren van Omi Pro is niet gelukt. Probeer het opnieuw.';

  @override
  String shopifyClaimSuccess(String date) {
    return 'Omi Pro is actief tot $date.';
  }

  @override
  String get playRestoreOtherSignInTitle => 'We hebben je Omi Pro gevonden';

  @override
  String get playRestoreUnavailableTitle => 'Herstellen is niet voltooid';

  @override
  String get summaryReadingTranscript => 'Transcript lezen…';

  @override
  String get summaryGeneratingTitle => 'Titel genereren…';

  @override
  String get summarySafeToLeave => 'Draait op de achtergrond · je kunt veilig weggaan';

  @override
  String get summaryStageTranscriptReady => 'Transcript klaar';

  @override
  String get summaryStageTitleAndActionItems => 'Titel en actiepunten';

  @override
  String get freePlanPhoneOnlyDesc =>
      'Je gratis abonnement transcribeert op je telefoon. Upgrade om in de cloud te transcriberen.';

  @override
  String get cloudHeldAudioBodyFree =>
      'Elke druk zet één opname om in een transcript, zonder samenvatting, met de minuten van deze maand.';

  @override
  String get phoneKeptAudioLinkedSubtitle =>
      'Deze audio hoort bij opgeslagen gesprekken, dus je telefoon kan het niet transcriberen. Upgrade naar Omi Pro voor transcriptie in de cloud.';

  @override
  String phoneKeptAudioMixedSubtitle(String freeAmount, String linkedAmount) {
    return 'Je telefoon transcribeert $freeAmount gratis terwijl hij oplaadt. De overige $linkedAmount hoort bij opgeslagen gesprekken en heeft Omi Pro nodig.';
  }

  @override
  String get continueOnThisPhone => 'Ga verder op deze telefoon';

  @override
  String cloudTranscriptionEndsOn(String date) {
    return 'Cloudtranscriptie eindigt op $date';
  }

  @override
  String cloudTranscriptionThrough(String date) {
    return 'Cloudtranscriptie t/m $date';
  }

  @override
  String get cloudWindowPaywallBody =>
      'Behoud directe cloudtranscripten met Omi Pro. Anders schakelt Omi naar onbeperkt gratis transcriptie op het apparaat — automatisch \'s nachts terwijl je telefoon oplaadt, of op elk moment op aanvraag (gebruikt batterij).';

  @override
  String cloudWindowPaywallUnsupportedBody(String date) {
    return 'Deze telefoon kan niet transcriberen op het apparaat. Upgrade naar Omi Pro om na $date door te blijven transcriberen.';
  }

  @override
  String get phoneHelpUnsupportedTitle => 'Waarom deze telefoon niet kan transcriberen';

  @override
  String get phoneHelpAndroid17Body =>
      'Offline transcriptie is tijdelijk gepauzeerd op Android 17 om crashes te voorkomen. Je opnames blijven veilig op je telefoon — of upgrade naar Omi Pro voor directe transcriptie in de cloud.';

  @override
  String get phoneHelpProcessorBody =>
      'Transcriptie op het apparaat vereist een ondersteunde 64-bit telefoonprocessor. Je opnames blijven veilig op je telefoon — of upgrade naar Omi Pro voor directe transcriptie in de cloud.';

  @override
  String get phoneHelpUnavailableBody =>
      'Transcriptie op het apparaat is nog niet beschikbaar voor deze telefoon of taal. Je opnames blijven veilig op je telefoon — of upgrade naar Omi Pro voor directe transcriptie in de cloud.';

  @override
  String get phoneHelpLinkedTitle => 'Waarom je telefoon dit niet kan transcriberen';

  @override
  String get phoneHelpLinkedBody =>
      'Deze audio is extra spraak bij gesprekken die al in de cloud zijn opgeslagen. Transcriberen op je telefoon zou dubbele gesprekken creëren. Upgrade naar Omi Pro om het automatisch samen te voegen met je opgeslagen gesprekken.';

  @override
  String get phoneHelpHowTitle => 'Hoe transcriptie op je telefoon werkt';

  @override
  String get phoneHelpChargingTitle => 'Gratis \'s nachts tijdens het opladen';

  @override
  String get phoneHelpChargingBody =>
      'Omi transcribeert bewaarde opnames automatisch terwijl de telefoon is aangesloten (heeft eenmalig wifi nodig om het spraakmodel te downloaden).';

  @override
  String get phoneHelpOnDemandTitle => 'Op elk moment op aanvraag';

  @override
  String phoneHelpOnDemandBody(String button) {
    return 'Tik op $button om direct te verwerken (gebruikt batterij).';
  }

  @override
  String get phoneHelpProTitle => 'Direct met Omi Pro';

  @override
  String get phoneHelpProBody =>
      'Upgrade voor realtime cloudtranscripten en sprekerlabels, zonder te wachten tot je telefoon oplaadt.';

  @override
  String leadAgentNeedsSetup(String name) {
    return '$name heeft de stem nog niet ingesteld. Kopieer deze prompt en plak die bij $name, zodat het je hangerknop kan beantwoorden.';
  }

  @override
  String get leadAgentCopySetupPrompt => 'Prompt voor stemconfiguratie kopiëren';

  @override
  String leadAgentSentTo(String name) {
    return 'Verzonden naar $name';
  }

  @override
  String leadAgentSentDelivered(String name) {
    return 'Verzonden naar $name · Bezorgd';
  }

  @override
  String leadAgentSentQueued(String name) {
    return 'Verzonden naar $name · In wachtrij';
  }

  @override
  String get personaSourcesTitle => 'Je persona privégegevens laten gebruiken?';

  @override
  String get personaSourcesPublishTitle => 'Je persona openbaar maken?';

  @override
  String personaSourcesPublicBody(String name) {
    return '‘$name’ is openbaar. Mensen die ermee chatten kunnen leren van alles wat het gebruikt.';
  }

  @override
  String get personaSourcesNow => 'Op dit moment kan dat je privéherinneringen en recente gesprekken bevatten.';

  @override
  String personaSourcesPublishBody(String name) {
    return 'Zodra ‘$name’ openbaar is, kunnen mensen die ermee chatten leren van alles wat het gebruikt. Kies wat dat is.';
  }

  @override
  String get personaSourcesPublicOnly => 'Alleen openbare gegevens gebruiken';

  @override
  String get personaSourcesPublicOnlyDetail =>
      'Alleen herinneringen die als openbaar zijn ingesteld en je gekoppelde X-posts. Omi herschrijft je persona en de beschrijving ervan om daarop aan te sluiten.';

  @override
  String get personaSourcesAllow => 'Privégegevens toestaan';

  @override
  String get personaSourcesAllowDetail =>
      'Ook je privéherinneringen en recente gesprekken. Anderen kunnen erachter komen wat erin staat.';

  @override
  String get personaSourcesLater =>
      'Er verandert niets totdat je kiest. Je kunt dit beantwoorden of wijzigen in Instellingen, onder Data en privacy.';

  @override
  String get personaSourcesChangeLater => 'Je kunt dit later wijzigen in Instellingen, onder Data en privacy.';

  @override
  String get personaSourcesSavedPublicOnly => 'Opgeslagen. Omi herschrijft je persona.';

  @override
  String get personaSourcesSavedAllowed => 'Opgeslagen. Je persona kan privégegevens gebruiken.';

  @override
  String get personaSourcesSetting => 'Openbare persona';

  @override
  String get personaSourcesSettingDetail => 'Wat mensen van je persona kunnen leren';

  @override
  String get personaSourcesStatePublicOnly => 'Gebruikt alleen openbare herinneringen en X-posts';

  @override
  String get personaSourcesStateAllowed => 'Kan privéherinneringen en gesprekken gebruiken';

  @override
  String get personaSourcesStateUnanswered => 'Nog niet gekozen. Kan recente gesprekken gebruiken';

  @override
  String get freshNoOmiGetOne => 'Nog geen Omi? Bestel er een';

  @override
  String get freshKickerPrivacy => 'Privacy';

  @override
  String get freshDataEncrypted => 'Versleuteld';

  @override
  String get freshDataEncryptedDetail => 'Tijdens verzending en opslag';

  @override
  String get freshDataOpenSource => 'Open source';

  @override
  String get freshDataOpenSourceDetail => 'Iedereen kan nagaan wat het doet';

  @override
  String get freshDataDelete => 'Altijd te verwijderen';

  @override
  String get freshDataDeleteDetail => 'Elk gesprek, of al je gegevens';

  @override
  String get freshKickerImportant => 'Belangrijk';

  @override
  String get freshPermissionsTitle => 'Zet meldingen en locatie aan';

  @override
  String get freshPermissionsNoteIphone => 'Je iPhone vraagt voor beide apart toestemming.';

  @override
  String get freshPermissionsNotePhone => 'Je telefoon vraagt voor beide apart toestemming.';

  @override
  String get freshSampleNotification => 'Gesprek met Sam: 3 vervolgacties';

  @override
  String get freshSamplePlace => 'Koffie met Sam';

  @override
  String get freshSamplePlaceDetail => 'Centrum · 10:30';

  @override
  String get freshNotificationsOffTitle => 'Meldingen staan uit';

  @override
  String get freshNotificationsOffBody => 'Je krijgt geen meldingen wanneer samenvattingen of taken klaar zijn.';

  @override
  String get freshLocationOffTitle => 'Locatie staat uit';

  @override
  String get freshLocationOffBody => 'Bij je gesprekken zie je niet waar ze plaatsvonden.';

  @override
  String get freshTurnOnInSettings => 'Aanzetten in Instellingen';

  @override
  String get freshContinueWithout => 'Toch doorgaan';

  @override
  String get freshMoreLanguages => 'Meer talen';

  @override
  String get freshRedLightReady => 'Een rood lampje betekent klaar om te verbinden.';

  @override
  String get freshKickerTour => 'Rondleiding';

  @override
  String get freshTourBody => 'Een korte praktische rondleiding. Ongeveer 2 minuten.';

  @override
  String get freshKickerAsk => 'Vragen';

  @override
  String get freshAskTitle => 'Omi kan je vragen beantwoorden';

  @override
  String get freshOneShortPress => 'Eén korte druk';

  @override
  String get freshAskOutLoud => 'Stel hardop een vraag';

  @override
  String get freshPressAgain => 'Druk nog een keer op de knop als je klaar bent';

  @override
  String get freshVoiceOffDetail => 'Antwoorden blijven op het scherm';

  @override
  String get freshVoiceHeadphonesDetail => 'Privé, alleen in je oren';

  @override
  String get freshVoiceAlwaysDetail => 'Telefoonluidspreker als er geen hoofdtelefoon is';

  @override
  String get freshKickerPower => 'Aan en uit';

  @override
  String get freshTurnOffTitle => 'Zet je Omi uit';

  @override
  String get freshTurnOffDetail => 'Het lampje gaat uit en Omi schakelt uit';

  @override
  String get freshTurnOnTitle => 'Zet je Omi weer aan';

  @override
  String get freshTurnOnPress => 'Druk één keer op de knop';

  @override
  String get freshTurnOnDetail => 'Omi trilt en begint weer met opnemen';

  @override
  String get freshLightBlue => 'Blauw';

  @override
  String get freshLightRed => 'Rood';

  @override
  String get freshLightNone => 'Geen lampje';

  @override
  String get freshLightReady => 'Klaar om te verbinden';

  @override
  String get freshDoubleTapTitle => 'Kies wat een dubbeltik doet';

  @override
  String get freshMuteDetail => 'Pauzeer de opname als je privacy wilt';

  @override
  String get freshEndDetail => 'Sla het op en begin een nieuw gesprek';

  @override
  String get freshStarDetail => 'Markeer het als belangrijk';

  @override
  String get freshAskSummary => 'Druk, praat, druk opnieuw';

  @override
  String get freshVoiceAnswers => 'Gesproken antwoorden';

  @override
  String get freshHoldButton => 'Houd de knop ingedrukt';

  @override
  String get freshReplay => 'Bekijk deze rondleiding altijd opnieuw via Instellingen.';

  @override
  String get freshKickerFirstRecording => 'Eerste opname';

  @override
  String get freshWorkTitle => 'Wat voor werk doe je?';

  @override
  String get freshWorkFounder => 'Oprichter';

  @override
  String get freshWorkManager => 'Manager';

  @override
  String get freshWorkEngineer => 'Engineer';

  @override
  String get freshWhyTitle => 'Waarom Omi?';

  @override
  String get freshChooseAny => 'Kies er een of meer';

  @override
  String get freshWhyMeetings => 'Vergaderingen';

  @override
  String get freshWhyStudying => 'Studeren';

  @override
  String get freshKickerOneQuestion => 'Eén vraag';

  @override
  String get freshKickerAiTools => 'AI-tools';

  @override
  String get freshAiToolsTitle => 'Geef je AI oren';

  @override
  String freshAiToolsConnect(String app) {
    return 'Verbind $app';
  }

  @override
  String get freshKickerAlmostThere => 'Bijna klaar';

  @override
  String get freshUseOnMac => 'Gebruik Omi op je Mac';

  @override
  String get freshWhileYouWait => 'Terwijl je wacht';

  @override
  String get freshTrialReminder => 'We herinneren je eraan voordat je proefperiode afloopt.';

  @override
  String get doubleTapAskOmi => 'Vraag Omi (enkele tik uitgeschakeld)';

  @override
  String get memoryOnlyYouCanSee => 'Only you can see this';

  @override
  String get summaryEditChanged =>
      'De samenvatting is gewijzigd, dus je bewerking is niet opgeslagen. Dubbeltik op de samenvatting om je tekst te zien.';

  @override
  String taskAppNotDefault(String appName) {
    return 'Je keuze is opgeslagen, maar $appName ontvangt je taken nog niet.';
  }

  @override
  String get chooseAList => 'Choose a list';

  @override
  String otaUnconfirmed(Object deviceName) {
    return '$deviceName heeft niet bevestigd dat de update klaar is. Wacht even en probeer het opnieuw om de versie te controleren.';
  }

  @override
  String get omiStillPaused => 'Omi staat nog op pauze';

  @override
  String get phoneCallNumberInvalid =>
      'Dit telefoonnummer lijkt niet te kloppen. Controleer het of voeg de landcode toe.';

  @override
  String get planChangedNowMessage => 'Je nieuwe abonnement is nu actief.';

  @override
  String get planChangedAfterTrialMessage =>
      'Je gratis proefperiode loopt gewoon door. Je nieuwe abonnement start wanneer deze eindigt.';

  @override
  String get planChangeScheduledMonthlyMessage =>
      'Wijziging gepland! Je jaarabonnement loopt door tot het einde van je factuurperiode en schakelt daarna automatisch over op maandelijks.';

  @override
  String get transcriptLineChanged =>
      'Deze regel is gewijzigd terwijl je hem aan het bewerken was. Open hem opnieuw om hem te corrigeren.';

  @override
  String get aiGenIconFailedSendAgain =>
      'Je app is klaar, maar het pictogram is niet gelukt. Stuur je prompt opnieuw om alleen het pictogram opnieuw te proberen.';

  @override
  String get summaryTranscriptionFailedTitle => 'Transcriberen mislukt';

  @override
  String get tasksLoadFailed => 'Kan je taken niet laden.';

  @override
  String get couldNotLoadTask => 'Kan deze taak niet laden';

  @override
  String get homeLockedProcess => 'Tik om te verwerken';

  @override
  String get processingLimitReached => 'Maandlimiet bereikt';

  @override
  String processingConfirmTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count opnames verwerken?',
      one: '$count opname verwerken?',
    );
    return '$_temp0';
  }

  @override
  String processingAboutMinutes(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Ongeveer $count minuten',
      one: 'Ongeveer $count minuut',
    );
    return '$_temp0';
  }

  @override
  String processingAboutHours(num count, String hours) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Ongeveer $hours uur',
      one: 'Ongeveer $hours uur',
    );
    return '$_temp0';
  }

  @override
  String get waitingForSound => 'Wachten op geluid';

  @override
  String get agentHandoffNotDelivered => 'Niet bezorgd';

  @override
  String get agentHandoffUnconfirmedTitle => 'Niet bevestigd';

  @override
  String agentHandoffUnconfirmed(String name) {
    return '$name heeft dit misschien al. Kijk in $name voordat je het opnieuw vraagt.';
  }

  @override
  String agentHandoffAtLimit(String name) {
    return '$name heeft de limiet bereikt';
  }

  @override
  String agentHandoffNotConnected(String name) {
    return '$name is niet gekoppeld';
  }

  @override
  String get agentHandoffDeclined => 'Niet verzonden. Omi kan dit niet zelf doen.';

  @override
  String get agentHandoffEarlierMessages => 'Recente chatberichten gaan mee.';

  @override
  String get agentHandoffIncluded => 'Opgenomen in een later verzoek.';

  @override
  String get agentHandoffAsksOnce => 'Volgende keer verstuurt Omi direct, zo nodig met recente berichten.';

  @override
  String agentHandoffTakesButton(String name) {
    return '$name antwoordt dan ook op je hangerknop in plaats van Omi. Je kunt dit wijzigen bij Integraties.';
  }

  @override
  String get pendantButtonTitle => 'Hangerknop';

  @override
  String get pendantButtonOmiDetail => 'Antwoordt op je hangerknop';

  @override
  String pendantButtonPressOnce(String name) {
    return 'Druk één keer om met $name te praten';
  }

  @override
  String get pendantButtonNeedsSetup => 'Heeft stemconfiguratie nodig';

  @override
  String get pendantButtonSendTest => 'Test versturen';

  @override
  String get pendantButtonTestDelivered => 'Afgeleverd';

  @override
  String pendantButtonTestDeliveredIn(int latencyMs) {
    return 'Afgeleverd in $latencyMs ms';
  }

  @override
  String get pendantButtonTestNotConfigured => 'Stem-inbox nog niet ingesteld';

  @override
  String get pendantButtonTestNotListening => 'Agent luistert nu niet';

  @override
  String get pendantButtonTestWakeUnavailable => 'Wake-service onbeschikbaar — probeer het opnieuw';

  @override
  String get pendantButtonTestTimeout => 'Time-out bij wachten op webhook';

  @override
  String get pendantButtonTestUrlRejected => 'Webhook-URL geweigerd';

  @override
  String pendantButtonTestStatus(String code) {
    return 'Webhook gaf $code terug';
  }

  @override
  String get pendantButtonTestRateLimited => 'Te veel tests. Wacht een minuut en probeer het opnieuw.';

  @override
  String get pendantButtonTestFailed => 'Kon de test niet versturen. Probeer het opnieuw.';

  @override
  String get updatePaymentMethod => 'Betaalmethode bijwerken';

  @override
  String storageDeleteAllUnconfirmedNote(String duration) {
    return 'Audio zonder een bevestigde back-up ($duration) kan definitief verloren gaan.';
  }

  @override
  String get exportIncomplete => 'Omi kon niet al je gegevens meenemen. Er is geen bestand gedeeld.';

  @override
  String get exportSaveFailed =>
      'Kan de export niet opslaan op dit apparaat. Controleer de beschikbare opslag en probeer het opnieuw.';

  @override
  String get syncInvalidFile =>
      'Omi kon een bestand in dit formaat niet uploaden. Neem voor hulp contact op met de ondersteuning.';

  @override
  String get transcriptReadUnavailable => 'We kunnen deze transcriptie nu niet laden.';

  @override
  String get connectDotStepPaste => 'Plak het gekopieerde bericht in je Dot';

  @override
  String get connectDotSetUp => 'Instellen in Dot';

  @override
  String homeOfflineUpdated(String time) {
    return 'Offline · Bijgewerkt $time';
  }

  @override
  String homeCouldNotRefreshUpdated(String time) {
    return 'Kan niet vernieuwen · Bijgewerkt $time';
  }

  @override
  String homeLastUpdated(String time) {
    return 'Laatst bijgewerkt $time';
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
  String get batteryAfterFirstCharge => 'Batterij wordt na de eerste lading weergegeven (~20–30 min)';

  @override
  String get batteryChargingFirstReading => 'Batterij wordt opgeladen · meting over ~20–30 min';

  @override
  String get batteryFirstChargeFullLabel => 'Volledig opladen';

  @override
  String get batteryFirstChargeFullValue => 'Ongeveer 45–60 minuten';

  @override
  String get batteryFirstChargeReliableLabel => 'Betrouwbare meting';

  @override
  String get batteryFirstChargeReliableValue => 'Ongeveer 20–30 minuten op de lader';

  @override
  String get batteryFirstChargeSheetBody =>
      'Het batterijpercentage van je Omi wordt betrouwbaar na de eerste lading. Tot die tijd verbergen we het, zodat je geen onnauwkeurig getal ziet.';

  @override
  String get batteryFirstChargeSheetTitle => 'Batterijmeting';

  @override
  String get batteryFirstChargeUnplugTip =>
      'Tijdens het opladen kan de meting verborgen blijven totdat je Omi kort van de lader haalt.';

  @override
  String get pairingEmptyBlue => 'Blauw licht? Koppel Omi los van je andere telefoon.';

  @override
  String get pairingEmptyRed => 'Constant of knipperend rood licht? Houd Omi dicht bij je iPhone.';

  @override
  String get pairingEmptyWake => 'Geen licht? Druk één keer op de knop van Omi. Nog steeds uit? Laad hem op.';

  @override
  String get useLocationInChat => 'Locatie gebruiken in chat';

  @override
  String get useLocationInChatDesc =>
      'Deel je locatie met de chat van Omi en zoeken op internet voor lokale antwoorden zoals weer en plekken in de buurt.';

  @override
  String get pairingTurnBluetoothOn => 'Bluetooth inschakelen';

  @override
  String get pairingAndroidBluetoothOff => 'Bluetooth is uitgeschakeld. Schakel het in om je Omi te vinden.';

  @override
  String get pairingBluetoothWaiting => 'Omi gaat zoeken zodra Bluetooth klaar is.';

  @override
  String get pairingBluetoothUnavailable =>
      'Controleer de Bluetooth-instellingen van je telefoon en probeer het opnieuw.';

  @override
  String get pairingNearbyDevices => 'Apparaten in de buurt toestaan';

  @override
  String get pairingNearbyReason =>
      'Omi heeft deze toestemming nodig om je draagbare apparaat te vinden en er verbinding mee te maken.';

  @override
  String get pairingLocationReason => 'Deze versie van Android heeft locatietoegang nodig om je Omi te vinden.';

  @override
  String get pairingNearbySettings => 'Tik in Instellingen op Machtigingen en sta Apparaten in de buurt toe voor Omi.';

  @override
  String get pairingLocationSettings =>
      'Tik in Instellingen op Machtigingen en sta Locatie voor Omi toe terwijl je de app gebruikt.';

  @override
  String get pairingBluetoothOffTitle => 'Bluetooth inschakelen';

  @override
  String get pairingBluetoothWaitingTitle => 'Wachten op Bluetooth';

  @override
  String get pairingBluetoothUnavailableTitle => 'Bluetooth niet beschikbaar';

  @override
  String get setupGetOmiDevice => 'Haal een Omi';

  @override
  String get pairingErrorTryAgain => 'We konden geen verbinding maken. Laten we het opnieuw proberen.';
}
