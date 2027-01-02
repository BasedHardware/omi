// ignore: unused_import
import 'package:intl/intl.dart' as intl;
import 'app_localizations.dart';

// ignore_for_file: type=lint

/// The translations for Danish (`da`).
class AppLocalizationsDa extends AppLocalizations {
  AppLocalizationsDa([String locale = 'da']) : super(locale);

  @override
  String get chunkTimelineSharing => 'Del rapporter om optagelsernes pålidelighed';

  @override
  String get chunkTimelineSharingDescription =>
      'Send optagelsestider, uploadstatus og enhedens tilstand til Omi-support for at hjælpe med at undersøge manglende optagelser. Rapporterne indeholder hverken lyd eller udskrifter.';

  @override
  String get sessionExpiredSignInAgain => 'Sessionen er udløbet — log ind igen.';

  @override
  String get appTitle => 'Omi';

  @override
  String get conversationTab => 'Samtale';

  @override
  String get transcriptTab => 'Udskrift';

  @override
  String get actionItemsTab => 'Opgaver';

  @override
  String get deleteConversationTitle => 'Slet samtale?';

  @override
  String get conversationDeleteCloudWarning =>
      'Kopier i skyen slettes fra din konto og alle synkroniserede enheder. Sletningen er permanent, når tiden til at fortryde er udløbet.';

  @override
  String get deleteConversationMessage =>
      'Tilknyttede opgaver, lydoptagelser og minder slettes også. Minder, du har skrevet eller redigeret, bevares.';

  @override
  String get confirm => 'Bekræft';

  @override
  String get cancel => 'Annuller';

  @override
  String get ok => 'Ok';

  @override
  String get delete => 'Slet';

  @override
  String get add => 'Tilføj';

  @override
  String get update => 'Opdater';

  @override
  String get save => 'Gem';

  @override
  String get edit => 'Rediger';

  @override
  String get close => 'Luk';

  @override
  String get clear => 'Ryd';

  @override
  String get copyTranscript => 'Kopier transskription';

  @override
  String get copySummary => 'Kopier opsummering';

  @override
  String get copyConversationId => 'Kopiér samtale-ID';

  @override
  String get conversationIdCopied => 'Samtale-ID kopieret til udklipsholder';

  @override
  String get testPrompt => 'Test prompt';

  @override
  String get reprocessConversation => 'Genbehandl samtale';

  @override
  String get deleteConversation => 'Slet samtale';

  @override
  String get contentCopied => 'Indhold kopieret til udklipsholder';

  @override
  String get failedToUpdateStarred => 'Kunne ikke opdatere stjerne-status.';

  @override
  String get conversationUrlNotShared => 'Samtale-URL kunne ikke deles.';

  @override
  String get errorProcessingConversation => 'Fejl under behandling af samtale. Prøv venligst igen senere.';

  @override
  String get noInternetConnection => 'Ingen internetforbindelse';

  @override
  String get unableToDeleteConversation => 'Kan ikke slette samtale';

  @override
  String get somethingWentWrong => 'Noget gik galt! Prøv venligst igen senere.';

  @override
  String get copyErrorMessage => 'Kopier fejlbesked';

  @override
  String get errorCopied => 'Fejlbesked kopieret til udklipsholder';

  @override
  String get remaining => 'Tilbage';

  @override
  String get loading => 'Indlæser…';

  @override
  String get loadingDuration => 'Indlæser varighed…';

  @override
  String secondsCount(int count) {
    return '$count sekunder';
  }

  @override
  String get people => 'Personer';

  @override
  String get addNewPerson => 'Tilføj ny person';

  @override
  String get editPerson => 'Rediger person';

  @override
  String get createPersonHint => 'Opret en ny person og træn Omi til at genkende deres tale også!';

  @override
  String get speechProfile => 'Stemmeprofil';

  @override
  String sampleNumber(int number) {
    return 'Prøve $number';
  }

  @override
  String get settings => 'Indstillinger';

  @override
  String get language => 'Sprog';

  @override
  String get selectLanguage => 'Vælg sprog';

  @override
  String get deleting => 'Sletter…';

  @override
  String get pleaseCompleteAuthentication =>
      'Fuldfør venligst godkendelse i din browser. Når det er færdigt, vend tilbage til appen.';

  @override
  String get failedToStartAuthentication => 'Kunne ikke starte godkendelse';

  @override
  String get importStarted => 'Import startet! Du får besked når den er færdig.';

  @override
  String get failedToStartImport => 'Kunne ikke starte import. Prøv venligst igen.';

  @override
  String get couldNotAccessFile => 'Kunne ikke få adgang til den valgte fil';

  @override
  String get askOmi => 'Spørg Omi';

  @override
  String get done => 'Færdig';

  @override
  String get disconnected => 'Afbrudt';

  @override
  String get searching => 'Søger';

  @override
  String get connectDevice => 'Tilslut enhed';

  @override
  String get monthlyLimitReached => 'Du har nået din månedlige grænse.';

  @override
  String get checkUsage => 'Tjek forbrug';

  @override
  String get syncingRecordings => 'Synkroniserer optagelser';

  @override
  String get recordingsToSync => 'Optagelser til synkronisering';

  @override
  String get allCaughtUp => 'Alt er opdateret';

  @override
  String get sync => 'Synkroniser';

  @override
  String get pendantUpToDate => 'Vedhæng er opdateret';

  @override
  String get allRecordingsSynced => 'Alle optagelser er synkroniseret';

  @override
  String get syncingInProgress => 'Synkronisering i gang';

  @override
  String get readyToSync => 'Klar til synkronisering';

  @override
  String get tapSyncToStart => 'Tryk på Synkroniser for at starte';

  @override
  String get pendantStopQuestionTitle => 'Hvorfor er du holdt op med at bære dit vedhæng?';

  @override
  String get pendantStopReasonUncomfortable => 'Ubehagelig at have på';

  @override
  String get pendantStopReasonHabit => 'Jeg glemte det, eller jeg blev aldrig vant til det';

  @override
  String get pendantStopReasonCharging => 'Det er besværligt at oplade det';

  @override
  String get pendantStopReasonValue => 'Ikke nyttigt nok';

  @override
  String get pendantStopReasonDevice => 'Et problem med enheden';

  @override
  String get pendantStopReasonOther => 'Andet';

  @override
  String get pendantStopOptionalNote => 'Tilføj en note (valgfrit)';

  @override
  String get pendantStopSendNote => 'Send note';

  @override
  String get pendantStopQuestionThanks => 'Tak for at dele din feedback';

  @override
  String get pendantNotConnected => 'Vedhæng ikke tilsluttet. Tilslut for at synkronisere.';

  @override
  String get everythingSynced => 'Alt er allerede synkroniseret.';

  @override
  String get recordingsNotSynced => 'Du har optagelser, der ikke er synkroniseret endnu.';

  @override
  String get syncingBackground => 'Vi fortsætter med at synkronisere dine optagelser i baggrunden.';

  @override
  String get noConversationsYet => 'Ingen samtaler endnu';

  @override
  String get noStarredConversations => 'Ingen stjernemarkerede samtaler';

  @override
  String get starConversationHint =>
      'For at stjernemarkere en samtale skal du åbne den og trykke på stjerneikonet i overskriften.';

  @override
  String get searchConversations => 'Søg samtaler';

  @override
  String selectedCount(int count) {
    return '$count valgt';
  }

  @override
  String get merge => 'Flet';

  @override
  String get mergeConversations => 'Flet samtaler';

  @override
  String mergeConversationsMessage(int count) {
    return 'Dette vil kombinere $count samtaler til én. De oprindelige samtaler bliver slettet og kan ikke gendannes.';
  }

  @override
  String get mergingInBackground => 'Fletter i baggrunden. Dette kan tage et øjeblik.';

  @override
  String get failedToStartMerge => 'Kunne ikke starte fletning';

  @override
  String get askAnything => 'Spørg om hvad som helst';

  @override
  String get noMessagesYet => 'Ingen beskeder endnu!\nHvorfor starter du ikke en samtale?';

  @override
  String get deletingMessages => 'Sletter dine beskeder fra Omis hukommelse…';

  @override
  String get messageCopied => '✨ Besked kopieret til udklipsholder';

  @override
  String get cannotReportOwnMessage => 'Du kan ikke rapportere dine egne beskeder.';

  @override
  String get reportMessage => 'Rapporter besked';

  @override
  String get reportMessageConfirm => 'Rapportér denne besked?';

  @override
  String get messageReported => 'Besked rapporteret.';

  @override
  String get thankYouFeedback => 'Tak for din feedback!';

  @override
  String get clearChat => 'Ryd chat';

  @override
  String get clearChatConfirm => 'Alle beskeder i denne chat slettes. Dette kan ikke fortrydes.';

  @override
  String get maxFilesLimit => 'Du kan kun uploade 4 filer ad gangen';

  @override
  String get chatWithOmi => 'Chat med Omi';

  @override
  String get apps => 'Apps';

  @override
  String get noAppsFound => 'Ingen apps fundet';

  @override
  String get tryAdjustingSearch => 'Prøv at justere din søgning eller filtre';

  @override
  String get createYourOwnApp => 'Opret din egen app';

  @override
  String get searchApps => 'Søg apps';

  @override
  String get myApps => 'Oprettet af mig';

  @override
  String get installedApps => 'Installerede apps';

  @override
  String get unableToFetchApps => 'Kan ikke hente apps :(\n\nTjek venligst din internetforbindelse og prøv igen.';

  @override
  String get aboutOmi => 'Om Omi';

  @override
  String get privacyPolicy => 'Privatlivspolitik';

  @override
  String get visitWebsite => 'Besøg hjemmesiden';

  @override
  String get helpOrInquiries => 'Hjælp eller forespørgsler?';

  @override
  String get joinCommunity => 'Bliv en del af fællesskabet!';

  @override
  String get deleteAccountTitle => 'Slet konto';

  @override
  String get deleteAccountConfirm => 'Er du sikker på, at du vil slette din konto?';

  @override
  String get cannotBeUndone => 'Dette kan ikke fortrydes.';

  @override
  String get allDataErased => 'Dine minder og samtaler bliver slettet.';

  @override
  String get appsDisconnected => 'Dine apps og integrationer bliver afbrudt.';

  @override
  String get exportBeforeDelete =>
      'Du kan eksportere dine data før du sletter din konto, men når den er slettet, kan den ikke gendannes.';

  @override
  String get deleteAccountCheckbox =>
      'Jeg forstår, at sletning af min konto er permanent, og at alle data, inklusive minder og samtaler, vil gå tabt og ikke kan gendannes.';

  @override
  String get areYouSure => 'Er du sikker?';

  @override
  String get deleteAccountFinal =>
      'Denne handling er irreversibel og vil permanent slette din konto og alle tilknyttede data. Er du sikker på, at du vil fortsætte?';

  @override
  String get deleteNow => 'Slet nu';

  @override
  String get goBack => 'Gå tilbage';

  @override
  String get checkBoxToConfirm =>
      'Marker afkrydsningsfeltet for at bekræfte, at du forstår, at sletning af din konto er permanent og irreversibel.';

  @override
  String get profile => 'Profil';

  @override
  String get name => 'Navn';

  @override
  String get email => 'E-mail';

  @override
  String get customVocabulary => 'Brugerdefineret Ordforråd';

  @override
  String get identifyingOthers => 'Identificering af Andre';

  @override
  String get paymentMethods => 'Betalingsmetoder';

  @override
  String get conversationDisplay => 'Samtalevisning';

  @override
  String get dataPrivacy => 'Databeskyttelse';

  @override
  String get userId => 'Bruger-ID';

  @override
  String get notSet => 'Ikke indstillet';

  @override
  String get userIdCopied => 'Bruger-ID kopieret til udklipsholder';

  @override
  String get systemDefault => 'Systemstandard';

  @override
  String get planAndUsage => 'Plan og forbrug';

  @override
  String get offlineSync => 'Offline-synkronisering';

  @override
  String get autoSync => 'Automatisk synkronisering';

  @override
  String get autoSyncDescription => 'Synkroniser offline-optagelser automatisk, når din enhed opretter forbindelse';

  @override
  String get omiButtonActions => 'Omi-knaphandlinger';

  @override
  String get deviceSettings => 'Enhedsindstillinger';

  @override
  String get integrations => 'Integrationer';

  @override
  String get suggestFeature => 'Foreslå en funktion';

  @override
  String get helpCenter => 'Hjælpecenter';

  @override
  String get developerSettings => 'Udviklerindstillinger';

  @override
  String get getOmiForMac => 'Få Omi til Mac';

  @override
  String get referralProgram => 'Henvisningsprogram';

  @override
  String get signOut => 'Log Ud';

  @override
  String get appAndDeviceCopied => 'App- og enhedsdetaljer kopieret';

  @override
  String get wrapped2025 => 'Opsamling 2025';

  @override
  String get yourPrivacyYourControl => 'Dit privatliv, din kontrol';

  @override
  String get learnMore => 'Læs mere…';

  @override
  String get dataProtectionLevel => 'Databeskyttelsesniveau';

  @override
  String get appAccess => 'App-adgang';

  @override
  String get appAccessDesc =>
      'Følgende apps kan få adgang til dine data. Tryk på en app for at administrere dens tilladelser.';

  @override
  String get noAppsExternalAccess => 'Ingen installerede apps har ekstern adgang til dine data.';

  @override
  String get deviceName => 'Enhedsnavn';

  @override
  String get deviceId => 'Enheds-ID';

  @override
  String get firmware => 'Firmware';

  @override
  String get sdCardSync => 'SD-kort synkronisering';

  @override
  String get hardwareRevision => 'Hardware-revision';

  @override
  String get modelNumber => 'Modelnummer';

  @override
  String get manufacturer => 'Producent';

  @override
  String get doubleTap => 'Dobbelttryk';

  @override
  String get ledBrightness => 'LED-lysstyrke';

  @override
  String get micGain => 'Mikrofonforstærkning';

  @override
  String get disconnect => 'Afbryd';

  @override
  String get forgetDevice => 'Glem enhed';

  @override
  String get chargingIssues => 'Opladningsproblemer';

  @override
  String get disconnectDevice => 'Afbryd enhed';

  @override
  String get unpairDevice => 'Afpar enhed';

  @override
  String get unpairAndForget => 'Afpar og glem enhed';

  @override
  String get deviceDisconnectedMessage => 'Din Omi er blevet afbrudt 😔';

  @override
  String get deviceUnpairedMessage =>
      'Enhed afparret. Gå til Indstillinger > Bluetooth og glem enheden for at fuldføre afparringen.';

  @override
  String get unpairDialogTitle => 'Afpar enhed';

  @override
  String get unpairDialogMessage =>
      'Dette vil afparre enheden, så den kan tilsluttes en anden telefon. Du skal gå til Indstillinger > Bluetooth og glemme enheden for at fuldføre processen.';

  @override
  String get deviceLastKnownLocation => 'Sidst kendte placering';

  @override
  String get deviceApproximateLocation => 'Omtrentlig sidste placering';

  @override
  String deviceLastSeenWhen(String when) {
    return 'Sidst set $when';
  }

  @override
  String get deviceLastSeenJustNow => 'Sidst set lige nu';

  @override
  String deviceLocationSavedWhen(String when) {
    return 'Placering gemt $when, før forbindelsen blev afbrudt';
  }

  @override
  String get openInMaps => 'Åbn i Kort';

  @override
  String get deviceSaveLastLocation => 'Gem sidste placering';

  @override
  String get deviceSaveLastLocationDesc =>
      'Giv adgang til placering for at se, hvor din enhed mister forbindelsen næste gang.';

  @override
  String get deviceNotConnected => 'Enhed ikke tilsluttet';

  @override
  String get connectDeviceMessage => 'Tilslut din Omi-enhed for at få adgang til\nenhedsindstillinger og tilpasning';

  @override
  String get deviceInfoSection => 'Enhedsinformation';

  @override
  String get customizationSection => 'Tilpasning';

  @override
  String get hardwareSection => 'Hardware';

  @override
  String get v2Undetected => 'Offlinesynkronisering er ikke tilgængelig';

  @override
  String get v2UndetectedMessage =>
      'Offlinesynkronisering kræver en tilsluttet Omi-enhed med SD-kortlager. Din nuværende enhed understøtter det ikke.';

  @override
  String get endConversation => 'Afslut samtale';

  @override
  String get pauseResume => 'Pause/Genoptag';

  @override
  String get starConversation => 'Stjernemarkér samtale';

  @override
  String get doubleTapAction => 'Dobbelttryk-handling';

  @override
  String get endAndProcess => 'Afslut og behandl samtale';

  @override
  String get pauseResumeRecording => 'Pause/Genoptag optagelse';

  @override
  String get starOngoing => 'Stjernemarkér igangværende samtale';

  @override
  String get off => 'Fra';

  @override
  String get max => 'Maks';

  @override
  String get mute => 'Lydløs';

  @override
  String get quiet => 'Stille';

  @override
  String get normal => 'Normal';

  @override
  String get high => 'Høj';

  @override
  String get micGainDescMuted => 'Mikrofon er lydløs';

  @override
  String get micGainDescLow => 'Meget stille - til høje omgivelser';

  @override
  String get micGainDescModerate => 'Stille - til moderat støj';

  @override
  String get micGainDescNeutral => 'Neutral - afbalanceret optagelse';

  @override
  String get micGainDescSlightlyBoosted => 'Let forstærket - normal brug';

  @override
  String get micGainDescBoosted => 'Forstærket - til stille omgivelser';

  @override
  String get micGainDescHigh => 'Høj - til fjerne eller bløde stemmer';

  @override
  String get micGainDescVeryHigh => 'Meget høj - til meget stille kilder';

  @override
  String get micGainDescMax => 'Maksimum - brug med forsigtighed';

  @override
  String get developerSettingsTitle => 'Udviklerindstillinger';

  @override
  String get saving => 'Gemmer…';

  @override
  String get beta => 'Beta';

  @override
  String get transcription => 'Transskription';

  @override
  String get conversationTimeout => 'Samtale timeout';

  @override
  String get conversationTimeoutConfig => 'Hvor længe Omi venter i stilhed, før en samtale afsluttes';

  @override
  String get importData => 'Importer data';

  @override
  String get debugDiagnostics => 'Debug og diagnostik';

  @override
  String get endpointUrl => 'Slutpunkt-URL';

  @override
  String get noApiKeys => 'Ingen API-nøgler endnu';

  @override
  String get createKeyToStart => 'Opret en nøgle for at komme i gang';

  @override
  String get createKey => 'Opret Nøgle';

  @override
  String get docs => 'Dokumentation';

  @override
  String get yourOmiInsights => 'Dine Omi-indsigter';

  @override
  String get today => 'I dag';

  @override
  String get thisMonth => 'Denne måned';

  @override
  String get thisYear => 'Dette år';

  @override
  String get allTime => 'Altid';

  @override
  String get noActivityYet => 'Ingen aktivitet endnu';

  @override
  String get startConversationToSeeInsights => 'Start en samtale med Omi\nfor at se dine forbrugsindsigter her.';

  @override
  String get listening => 'Lytter';

  @override
  String get listeningSubtitle => 'Samlet tid Omi har lyttet aktivt.';

  @override
  String get understanding => 'Forstår';

  @override
  String get providing => 'Leverer';

  @override
  String get providingSubtitle => 'Opgaver og noter, registreret automatisk.';

  @override
  String get remembering => 'Husker';

  @override
  String get unlimitedPlan => 'Omi Pro';

  @override
  String get managePlan => 'Administrer plan';

  @override
  String cancelAtPeriodEnd(String date) {
    return 'Din plan annulleres den $date.';
  }

  @override
  String get basicPlan => 'Gratis plan';

  @override
  String usageLimitMessage(String used, int limit) {
    return '$used af $limit min brugt';
  }

  @override
  String get upgrade => 'Opgrader';

  @override
  String get upgradeToUnlimited => 'Opgrader til Omi Pro';

  @override
  String basicPlanDesc(int limit) {
    return 'Din plan inkluderer $limit gratis minutter om måneden. Opgrader for at få ubegrænset.';
  }

  @override
  String get shareStatsMessage => 'Deler mine Omi-statistikker! (omi.me - din altid-aktive AI-assistent)';

  @override
  String get sharePeriodToday => 'I dag har Omi:';

  @override
  String get sharePeriodMonth => 'Denne måned har Omi:';

  @override
  String get sharePeriodYear => 'Dette år har Omi:';

  @override
  String get sharePeriodAllTime => 'Indtil videre har Omi:';

  @override
  String shareStatsListened(String minutes) {
    return '🎧 Lyttet i $minutes minutter';
  }

  @override
  String shareStatsWords(String words) {
    return '🧠 Forstået $words ord';
  }

  @override
  String shareStatsInsights(String count) {
    return '✨ Leveret $count indsigter';
  }

  @override
  String shareStatsMemories(String count) {
    return '📚 Husket $count minder';
  }

  @override
  String get debugLogs => 'Fejlfindingslogs';

  @override
  String get debugLogsAutoDelete => 'Slettes automatisk efter 3 dage.';

  @override
  String get noLogFilesFound => 'Ingen logfiler fundet.';

  @override
  String get omiDebugLog => 'Omi debug-log';

  @override
  String get logShared => 'Log delt';

  @override
  String get selectLogFile => 'Vælg logfil';

  @override
  String get shareLogs => 'Del logs';

  @override
  String get debugLogCleared => 'Debug-log ryddet';

  @override
  String get exportStarted => 'Eksport startet. Dette kan tage et par sekunder…';

  @override
  String get exportAllData => 'Eksporter alle data';

  @override
  String get exportDataDesc => 'Eksporter samtaler til en JSON-fil';

  @override
  String get exportedConversations => 'Eksporterede samtaler fra Omi';

  @override
  String get exportShared => 'Eksport delt';

  @override
  String get deleteKnowledgeGraphTitle => 'Slet videngraf?';

  @override
  String get knowledgeGraphDeleted => 'Vidensgraf slettet';

  @override
  String deleteGraphFailed(String error) {
    return 'Kunne ikke slette graf: $error';
  }

  @override
  String get deleteKnowledgeGraph => 'Slet videngraf';

  @override
  String get mcp => 'MCP';

  @override
  String get mcpServer => 'MCP-server';

  @override
  String get mcpServerDesc => 'Forbind AI-assistenter til dine data';

  @override
  String get serverUrl => 'Server-URL';

  @override
  String get urlCopied => 'URL kopieret';

  @override
  String get apiKeyAuth => 'API-nøglegodkendelse';

  @override
  String get header => 'Header';

  @override
  String get authorizationBearer => 'Godkendelse Bearer';

  @override
  String get oauth => 'OAuth';

  @override
  String get clientId => 'Klient-ID';

  @override
  String get clientSecret => 'Klient-hemmelighed';

  @override
  String get useMcpApiKey => 'Brug din MCP API-nøgle';

  @override
  String get webhooks => 'Webhooks';

  @override
  String get conversationEvents => 'Samtalehændelser';

  @override
  String get newConversationCreated => 'Ny samtale oprettet';

  @override
  String get realtimeTranscript => 'Realtidsudskrift';

  @override
  String get transcriptReceived => 'Udskrift modtaget';

  @override
  String get audioBytes => 'Lyd-bytes';

  @override
  String get audioDataReceived => 'Lyddata modtaget';

  @override
  String get intervalSeconds => 'Interval (sekunder)';

  @override
  String get daySummary => 'Dagens resumé';

  @override
  String get summaryGenerated => 'Sammenfatning genereret';

  @override
  String get claudeDesktop => 'Claude Desktop';

  @override
  String get copyConfig => 'Kopier konfiguration';

  @override
  String get configCopied => 'Konfiguration kopieret til udklipsholder';

  @override
  String get listeningMins => 'Lytning (min)';

  @override
  String get understandingWords => 'Forståelse (ord)';

  @override
  String get insights => 'Indsigt';

  @override
  String get memories => 'Minder';

  @override
  String minsUsedThisMonth(String used, int limit) {
    return '$used af $limit min brugt denne måned';
  }

  @override
  String get visibility => 'Synlighed';

  @override
  String get visibilitySubtitle => 'Styr hvilke samtaler der vises i din liste';

  @override
  String get showShortConversations => 'Vis korte samtaler';

  @override
  String get showShortConversationsDesc => 'Vis samtaler kortere end tærsklen';

  @override
  String get showDiscardedConversations => 'Vis filtrerede samtaler';

  @override
  String get showDiscardedConversationsDesc =>
      'Inkluder filtrerede samtaler og samtaler med baggrundsstøj på hjemmeskærmen';

  @override
  String get shortConversationThreshold => 'Kort samtale-tærskel';

  @override
  String get shortConversationThresholdSubtitle =>
      'Samtaler kortere end denne vil blive skjult, medmindre aktiveret ovenfor';

  @override
  String get durationThreshold => 'Varighedstærskel';

  @override
  String get durationThresholdDesc => 'Skjul samtaler kortere end denne';

  @override
  String minLabel(int count) {
    return '$count min';
  }

  @override
  String get customVocabularyTitle => 'Brugerdefineret ordforråd';

  @override
  String get addWords => 'Tilføj ord';

  @override
  String get addWordsDesc => 'Navne, termer eller usædvanlige ord';

  @override
  String get vocabularyHint => 'Ordforråd';

  @override
  String get connect => 'Forbind';

  @override
  String get comingSoon => 'Kommer snart';

  @override
  String get integrationsFooter => 'Forbind dine apps for at se data og målinger i chat.';

  @override
  String get completeAuthInBrowser =>
      'Fuldfør venligst godkendelse i din browser. Når det er færdigt, vend tilbage til appen.';

  @override
  String failedToStartAuth(String appName) {
    return 'Kunne ikke starte $appName-godkendelse';
  }

  @override
  String disconnectAppTitle(String appName) {
    return 'Afbryd $appName?';
  }

  @override
  String disconnectAppMessage(String appName) {
    return 'Du kan altid forbinde $appName igen.';
  }

  @override
  String disconnectedFrom(String appName) {
    return 'Afbrudt fra $appName';
  }

  @override
  String get failedToDisconnect => 'Kunne ikke afbryde';

  @override
  String connectTo(String appName) {
    return 'Tilslut til $appName';
  }

  @override
  String authAccessMessage(String appName) {
    return 'Du skal give Omi tilladelse til at få adgang til dine $appName-data. Dette åbner din browser til godkendelse.';
  }

  @override
  String get continueAction => 'Fortsæt';

  @override
  String get languageTitle => 'Sprog';

  @override
  String get primaryLanguage => 'Primært sprog';

  @override
  String get automaticTranslation => 'Automatisk oversættelse';

  @override
  String get detectLanguages => 'Registrer 10+ sprog';

  @override
  String get authorizeSavingRecordings => 'Godkend lagring af optagelser';

  @override
  String get thanksForAuthorizing => 'Tak for godkendelsen!';

  @override
  String get needYourPermission => 'Vi har brug for din tilladelse';

  @override
  String get alreadyGavePermission =>
      'Du har allerede givet os tilladelse til at gemme dine optagelser. Her er en påmindelse om, hvorfor vi har brug for det:';

  @override
  String get wouldLikePermission =>
      'Vi vil gerne have din tilladelse til at gemme dine stemmeoptagelser. Her er hvorfor:';

  @override
  String get improveSpeechProfile => 'Forbedr din taleprofil';

  @override
  String get improveSpeechProfileDesc =>
      'Vi bruger optagelser til yderligere at træne og forbedre din personlige taleprofil.';

  @override
  String get trainFamilyProfiles => 'Træn profiler for venner og familie';

  @override
  String get trainFamilyProfilesDesc =>
      'Dine optagelser hjælper os med at genkende og oprette profiler for dine venner og familie.';

  @override
  String get enhanceTranscriptAccuracy => 'Forbedr udskriftspræcision';

  @override
  String get legalNotice =>
      'Juridisk meddelelse: Lovligheden af at optage og gemme stemmedata kan variere afhængigt af din placering og hvordan du bruger denne funktion. Det er dit ansvar at sikre overholdelse af lokale love og regler.';

  @override
  String get alreadyAuthorized => 'Allerede godkendt';

  @override
  String get authorize => 'Godkend';

  @override
  String get revokeAuthorization => 'Tilbagekald godkendelse';

  @override
  String get authorizationSuccessful => 'Godkendelse vellykket!';

  @override
  String get failedToAuthorize => 'Kunne ikke godkende. Prøv venligst igen.';

  @override
  String get authorizationRevoked => 'Godkendelse tilbagekaldt.';

  @override
  String get recordingsDeleted => 'Optagelser slettet.';

  @override
  String get failedToRevoke => 'Kunne ikke tilbagekalde godkendelse. Prøv venligst igen.';

  @override
  String get permissionRevokedTitle => 'Tilladelse tilbagekaldt';

  @override
  String get permissionRevokedMessage => 'Vil du have os til også at fjerne alle dine eksisterende optagelser?';

  @override
  String get yes => 'Ja';

  @override
  String get editName => 'Rediger navn';

  @override
  String get howShouldOmiCallYou => 'Hvad skal Omi kalde dig?';

  @override
  String get enterYourName => 'Indtast dit navn';

  @override
  String get nameCannotBeEmpty => 'Navn kan ikke være tomt';

  @override
  String get nameUpdatedSuccessfully => 'Navn opdateret!';

  @override
  String calendarReadSelectionHelp(String calendar) {
    return 'Læs de valgte kalendere. Nye begivenheder bruger $calendar.';
  }

  @override
  String get calendarSettings => 'Kalenderindstillinger';

  @override
  String get calendarProviders => 'Kalenderudbydere';

  @override
  String get macOsCalendar => 'macOS-kalender';

  @override
  String get connectMacOsCalendar => 'Tilslut din lokale macOS-kalender';

  @override
  String get googleCalendar => 'Google Kalender';

  @override
  String get syncGoogleAccount => 'Synkroniser med din Google-konto';

  @override
  String get showMeetingsMenuBar => 'Vis kommende møder i menulinjen';

  @override
  String get showMeetingsMenuBarDesc => 'Vis dit næste møde og tid indtil det starter i macOS-menulinjen';

  @override
  String get showEventsNoParticipants => 'Vis begivenheder uden deltagere';

  @override
  String get showEventsNoParticipantsDesc =>
      'Når aktiveret, viser Kommende begivenheder uden deltagere eller videolink.';

  @override
  String get yourMeetings => 'Dine møder';

  @override
  String get refresh => 'Opdater';

  @override
  String get noUpcomingMeetings => 'Ingen kommende møder';

  @override
  String get checkingNextDays => 'Tjekker de næste 30 dage';

  @override
  String get tomorrow => 'I morgen';

  @override
  String get googleCalendarComingSoon => 'Google Calendar-integration kommer snart!';

  @override
  String connectedAsUser(String userId) {
    return 'Tilsluttet som bruger: $userId';
  }

  @override
  String get defaultWorkspace => 'Standard arbejdsområde';

  @override
  String get tasksCreatedInWorkspace => 'Opgaver oprettes i dette arbejdsområde';

  @override
  String get defaultProjectOptional => 'Standardprojekt (valgfrit)';

  @override
  String get leaveUnselectedTasks => 'Lad være uvalgt for at oprette opgaver uden projekt';

  @override
  String get noProjectsInWorkspace => 'Ingen projekter fundet i dette arbejdsområde';

  @override
  String get conversationTimeoutDesc =>
      'Vælg hvor længe der skal ventes i stilhed før automatisk afslutning af samtale:';

  @override
  String get timeout2Minutes => '2 minutter';

  @override
  String get timeout2MinutesDesc => 'Afslut samtale efter 2 minutters stilhed';

  @override
  String get timeout5Minutes => '5 minutter';

  @override
  String get timeout5MinutesDesc => 'Afslut samtale efter 5 minutters stilhed';

  @override
  String get timeout10Minutes => '10 minutter';

  @override
  String get timeout10MinutesDesc => 'Afslut samtale efter 10 minutters stilhed';

  @override
  String get timeout30Minutes => '30 minutter';

  @override
  String get timeout30MinutesDesc => 'Afslut samtale efter 30 minutters stilhed';

  @override
  String get timeout4Hours => '4 timer';

  @override
  String get timeout4HoursDesc => 'Afslut samtale efter 4 timers stilhed';

  @override
  String get conversationEndAfterHours => 'Samtaler afsluttes nu efter 4 timers stilhed';

  @override
  String conversationEndAfterMinutes(int minutes) {
    return 'Samtaler afsluttes nu efter $minutes minut(ter) i stilhed';
  }

  @override
  String get tellUsPrimaryLanguage => 'Fortæl os dit primære sprog';

  @override
  String get languageForTranscription => 'Omi bruger dette sprog til transskription, resuméer og minder.';

  @override
  String get singleLanguageModeInfo =>
      'Enkeltsprogs-tilstand er aktiveret. Oversættelse er deaktiveret for højere nøjagtighed.';

  @override
  String get searchLanguageHint => 'Søg sprog';

  @override
  String get noLanguagesFound => 'Ingen sprog fundet';

  @override
  String get skip => 'Spring over';

  @override
  String languageSetTo(String language) {
    return 'Sprog indstillet til $language';
  }

  @override
  String get failedToSetLanguage => 'Kunne ikke indstille sprog';

  @override
  String appSettings(String appName) {
    return '$appName-indstillinger';
  }

  @override
  String disconnectFromApp(String appName) {
    return 'Frakobl fra $appName?';
  }

  @override
  String disconnectFromAppDesc(String appName) {
    return 'Dette fjerner din $appName-godkendelse. Du skal oprette forbindelse igen for at bruge den.';
  }

  @override
  String connectedToApp(String appName) {
    return 'Forbundet til $appName';
  }

  @override
  String get account => 'Konto';

  @override
  String actionItemsSyncedTo(String appName) {
    return 'Dine opgaver bliver synkroniseret med din $appName-konto';
  }

  @override
  String get defaultSpace => 'Standardrum';

  @override
  String get selectSpaceInWorkspace => 'Vælg rum i arbejdsområde';

  @override
  String get noSpacesInWorkspace => 'Ingen rum i arbejdsområdet';

  @override
  String get defaultList => 'Standardliste';

  @override
  String get tasksAddedToList => 'Opgaver tilføjet til listen';

  @override
  String get noListsInSpace => 'Ingen lister i rummet';

  @override
  String failedToLoadRepos(String error) {
    return 'Kunne ikke indlæse repositories: $error';
  }

  @override
  String get defaultRepoSaved => 'Standard-repository gemt';

  @override
  String get failedToSaveDefaultRepo => 'Kunne ikke gemme standard-repository';

  @override
  String get defaultRepository => 'Standard-repository';

  @override
  String get selectDefaultRepoDesc => 'Vælg standard-repository til problemer';

  @override
  String get noReposFound => 'Ingen repositories fundet';

  @override
  String get private => 'Privat';

  @override
  String updatedDate(String date) {
    return 'Opdateret $date';
  }

  @override
  String get yesterday => 'I går';

  @override
  String daysAgo(int count) {
    return '$count dage siden';
  }

  @override
  String get oneWeekAgo => 'For en uge siden';

  @override
  String weeksAgo(int count) {
    return '$count uger siden';
  }

  @override
  String get oneMonthAgo => 'For en måned siden';

  @override
  String monthsAgo(int count) {
    return '$count måneder siden';
  }

  @override
  String get issuesCreatedInRepo => 'Problemer oprettet i repository';

  @override
  String get taskIntegrations => 'Opgaveintegrationer';

  @override
  String get configureSettings => 'Konfigurer indstillinger';

  @override
  String get completeAuthBrowser => 'Fuldfør godkendelse i browser';

  @override
  String failedToStartAppAuth(String appName) {
    return 'Kunne ikke starte $appName-godkendelse';
  }

  @override
  String connectToAppTitle(String appName) {
    return 'Forbind til $appName';
  }

  @override
  String authorizeOmiForTasks(String appName) {
    return 'Du skal give Omi tilladelse til at oprette opgaver på din $appName-konto. Dette åbner din browser til godkendelse.';
  }

  @override
  String get continueButton => 'Fortsæt';

  @override
  String appIntegration(String appName) {
    return '$appName-integration';
  }

  @override
  String integrationComingSoon(String appName) {
    return '$appName understøttes endnu ikke.';
  }

  @override
  String get gotIt => 'Forstået';

  @override
  String get tasksExportedOneApp => 'Opgaver eksporteret til én app';

  @override
  String get completeYourUpgrade => 'Fuldfør din opgradering';

  @override
  String get importConfiguration => 'Importér konfiguration';

  @override
  String get exportConfiguration => 'Eksportér konfiguration';

  @override
  String get bringYourOwn => 'Medbring din egen';

  @override
  String get payYourSttProvider => 'Gratis i Omi. Du betaler din transskriptionsudbyder direkte.';

  @override
  String get omiUnlimited => 'Omi Unlimited';

  @override
  String get hostRequired => 'Vært påkrævet';

  @override
  String get validPortRequired => 'Gyldig port påkrævet';

  @override
  String get validWebsocketUrlRequired => 'Gyldig WebSocket-URL påkrævet';

  @override
  String get apiUrlRequired => 'API-URL påkrævet';

  @override
  String get apiKeyRequired => 'API-nøgle påkrævet';

  @override
  String get invalidJsonConfig => 'Ugyldig JSON-konfiguration';

  @override
  String errorSaving(String error) {
    return 'Fejl ved gemning: $error';
  }

  @override
  String get configCopiedToClipboard => 'Configuration copied to clipboard';

  @override
  String get pasteJsonConfig => 'Indsæt JSON-konfiguration';

  @override
  String get addApiKeyAfterImport => 'Tilføj API-nøgle efter import';

  @override
  String get paste => 'Indsæt';

  @override
  String get import => 'Importér';

  @override
  String get invalidProviderInConfig => 'Ugyldig udbyder i konfiguration';

  @override
  String importedConfig(String providerName) {
    return 'Importeret $providerName-konfiguration';
  }

  @override
  String invalidJson(String error) {
    return 'Ugyldig JSON: $error';
  }

  @override
  String get provider => 'Udbyder';

  @override
  String get live => 'Live';

  @override
  String get onDevice => 'På enhed';

  @override
  String get apiUrl => 'API-URL';

  @override
  String get enterSttHttpEndpoint => 'Indtast STT HTTP-slutpunkt';

  @override
  String get websocketUrl => 'WebSocket-URL';

  @override
  String get enterLiveSttWebsocket => 'Indtast live STT WebSocket';

  @override
  String get apiKey => 'API-nøgle';

  @override
  String get enterApiKey => 'Indtast API-nøgle';

  @override
  String get storedLocallyNeverShared =>
      'API-nøglen gemmes på denne telefon og sendes til din transskriptionstjeneste.';

  @override
  String get host => 'Vært';

  @override
  String get port => 'Port';

  @override
  String get advanced => 'Avanceret';

  @override
  String get configuration => 'Konfiguration';

  @override
  String get requestConfiguration => 'Anmod om konfiguration';

  @override
  String get responseSchema => 'Svarskema';

  @override
  String get modified => 'Ændret';

  @override
  String get resetRequestConfig => 'Nulstil anmodningskonfiguration';

  @override
  String get logs => 'Logfiler';

  @override
  String get logsCopied => 'Logfiler kopieret';

  @override
  String get noLogsYet => 'Ingen logs endnu. Optag noget for at se anmodninger til din transskriptionsudbyder.';

  @override
  String deviceUsesCodec(String device, String reason) {
    return '$device optager i et format, som udbyderen ikke kan læse ($reason), så Omis transskription bruges i stedet.';
  }

  @override
  String get omiTranscription => 'Omi-transskription';

  @override
  String get instantSpeakerLabels => 'Øjeblikkelige talermarkører';

  @override
  String get languageTranslation => 'Sprogoversættelse';

  @override
  String get autoLanguageDetection => 'Automatisk sprogregistrering';

  @override
  String get saveChanges => 'Gem ændringer';

  @override
  String get resetToDefault => 'Nulstil til standard';

  @override
  String get viewTemplate => 'Vis skabelon';

  @override
  String get trySomethingLike => 'Prøv noget som';

  @override
  String get tryIt => 'Prøv det';

  @override
  String get creatingPlan => 'Opretter plan';

  @override
  String get developingLogic => 'Udvikler logik';

  @override
  String get designingApp => 'Designer app';

  @override
  String get generatingIconStep => 'Genererer ikon';

  @override
  String get finalTouches => 'Sidste detaljer';

  @override
  String get processing => 'Behandler';

  @override
  String get features => 'Funktioner';

  @override
  String get creatingYourApp => 'Opretter din app';

  @override
  String get generatingIcon => 'Genererer ikon';

  @override
  String get whatShouldWeMake => 'Hvad skal vi lave?';

  @override
  String get appName => 'App Name';

  @override
  String get description => 'Beskrivelse';

  @override
  String get publicLabel => 'Offentlig';

  @override
  String get privateLabel => 'Privat';

  @override
  String get free => 'Gratis';

  @override
  String get perMonth => 'pr. måned';

  @override
  String get tailoredConversationSummaries => 'Skræddersyede samtaleresuméer';

  @override
  String get customChatbotPersonality => 'Tilpasset chatbot-personlighed';

  @override
  String get makePublic => 'Gør offentlig';

  @override
  String get anyoneCanDiscover => 'Alle kan opdage';

  @override
  String get onlyYouCanUse => 'Kun du kan bruge';

  @override
  String get paidApp => 'Betalt app';

  @override
  String get usersPayToUse => 'Brugere betaler for at bruge';

  @override
  String get freeForEveryone => 'Gratis for alle';

  @override
  String get perMonthLabel => 'pr. måned';

  @override
  String get creating => 'Opretter';

  @override
  String get createApp => 'Opret app';

  @override
  String get searchingForDevices => 'Søger efter enheder';

  @override
  String devicesFoundNearby(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'enheder',
      one: 'enhed',
    );
    return '$count $_temp0 i nærheden';
  }

  @override
  String get pairingSuccessful => 'Du er forbundet!';

  @override
  String errorConnectingAppleWatch(String error) {
    return 'Fejl ved forbindelse til Apple Watch: $error';
  }

  @override
  String get dontShowAgain => 'Vis ikke igen';

  @override
  String get iUnderstand => 'Jeg forstår';

  @override
  String get enableBluetooth => 'Aktivér Bluetooth';

  @override
  String get bluetoothNeeded => 'Bluetooth påkrævet';

  @override
  String get contactSupport => 'Kontakt support';

  @override
  String get connectLater => 'Forbind senere';

  @override
  String get grantPermissions => 'Giv tilladelser';

  @override
  String get backgroundActivity => 'Baggrundsaktivitet';

  @override
  String get backgroundActivityDesc =>
      'Omi kan fortsætte med at optage, når din skærm er slukket, eller du bruger en anden app.';

  @override
  String get locationAccess => 'Placeringsadgang';

  @override
  String get locationAccessDesc => 'Så Omi kan notere, hvor dine samtaler fandt sted.';

  @override
  String get notifications => 'Notifikationer';

  @override
  String get notificationsDesc => 'Så Omi kan sende dig samtaleresuméer, opgavepåmindelser og svar fra dine apps.';

  @override
  String get locationServiceDisabled => 'Placeringstjeneste deaktiveret';

  @override
  String get locationServiceDisabledDesc =>
      'Lokalitetstjenester er slået fra på denne enhed. Slå dem til i Indstillinger.';

  @override
  String get backgroundLocationDenied => 'Baggrundsplacering nægtet';

  @override
  String get backgroundLocationDeniedDesc => 'Aktivér venligst baggrundsplacering i indstillinger';

  @override
  String get lovingOmi => 'Elsker du Omi?';

  @override
  String get maybeLater => 'Måske senere';

  @override
  String get speechProfileIntro => 'Omi skal lære dine mål og din stemme. Du kan ændre det senere.';

  @override
  String get getStarted => 'Kom i gang';

  @override
  String get allDone => 'Helt færdig';

  @override
  String get skipThisQuestion => 'Spring dette spørgsmål over';

  @override
  String get skipForNow => 'Spring over for nu';

  @override
  String get connectionError => 'Forbindelsesfejl';

  @override
  String get connectionErrorDesc => 'Kunne ikke oprette forbindelse til enheden';

  @override
  String get invalidRecordingMultipleSpeakers => 'Ugyldig optagelse: Flere talere';

  @override
  String get multipleSpeakersDesc => 'Optagelsen indeholder flere talere';

  @override
  String get discardedOnlyRecording => 'That recording was too short or empty to keep.';

  @override
  String get tooShortDesc => 'Optagelsen er for kort';

  @override
  String get invalidRecordingDesc => 'Ugyldig optagelse';

  @override
  String get areYouThere => 'Er du der?';

  @override
  String get noSpeechDesc => 'Ingen tale registreret';

  @override
  String get connectionLost => 'Forbindelse mistet';

  @override
  String get connectionLostDesc => 'Forbindelsen til enheden blev mistet';

  @override
  String get tryAgain => 'Prøv igen';

  @override
  String get connectOmiOmiGlass => 'Forbind Omi eller Omi Glass';

  @override
  String get continueWithoutDevice => 'Fortsæt uden enhed';

  @override
  String get permissionsRequired => 'Tilladelser påkrævet';

  @override
  String get permissionsRequiredDesc => 'Giv venligst de nødvendige tilladelser';

  @override
  String get openSettings => 'Åbn indstillinger';

  @override
  String get whatsYourName => 'Hvad hedder du?';

  @override
  String get speakTranscribeSummarize => 'Du taler. Omi tager noter.';

  @override
  String get signInWithApple => 'Log ind med Apple';

  @override
  String get signInWithGoogle => 'Log ind med Google';

  @override
  String get byContinuingAgree => 'Ved at fortsætte accepterer du';

  @override
  String get termsOfUse => 'Brugsbetingelser';

  @override
  String get omiYourAiCompanion => 'Omi - Din AI-ledsager';

  @override
  String get captureEveryMoment => 'Omi optager dine samtaler og skriver\nresuméet og opgaverne for dig.';

  @override
  String get appleWatchSetup => 'Apple Watch-opsætning';

  @override
  String get permissionRequestedExclaim => 'Tilbage til dit Apple Watch';

  @override
  String get microphonePermission => 'Lad Omi høre dig';

  @override
  String get permissionGrantedNow => 'Åbn Omi på dit Apple Watch, og tryk Fortsæt her.';

  @override
  String get needMicrophonePermission =>
      'Omi skal bruge adgang til mikrofonen for at optage samtaler. Tryk Fortsæt, og vælg derefter, om du vil tillade adgang på din iPhone. Hvis Omi lukker på dit ur, skal du åbne Omi igen.';

  @override
  String get grantPermissionButton => 'Fortsæt';

  @override
  String get needHelp => 'Brug for hjælp?';

  @override
  String get troubleshootingSteps =>
      'Installér og åbn Omi på dit ur. Giv adgang til mikrofonen, hvis du vil optage. Hvis appen lukker, skal du åbne den igen. Tryk derefter Fortsæt på din iPhone.';

  @override
  String get recordingStartedSuccessfully => 'Optagelse startet';

  @override
  String get permissionNotGrantedYet =>
      'Omi mangler stadig adgang til mikrofonen. Tjek dine indstillinger, og åbn derefter Omi på dit ur igen.';

  @override
  String get errorRequestingPermission => 'Vi kunne ikke anmode om adgang til mikrofonen. Prøv igen.';

  @override
  String get errorStartingRecording => 'Vi kunne ikke tjekke din Apple Watch-forbindelse. Prøv igen.';

  @override
  String get selectPrimaryLanguage => 'Vælg primært sprog';

  @override
  String get languageBenefits => 'Omi skriver ned, hvad du siger, og opretter opsummeringer og minder på dette sprog.';

  @override
  String get whatsYourPrimaryLanguage => 'Hvad er dit primære sprog?';

  @override
  String get selectYourLanguage => 'Vælg dit sprog';

  @override
  String get actionItemsTitle => 'Opgaver';

  @override
  String get actionItemsDescription => 'Administrer dine handlingspunkter';

  @override
  String get tabToDo => 'At gøre';

  @override
  String get tabDone => 'Færdig';

  @override
  String get tabOld => 'Gamle';

  @override
  String get emptyTodoMessage => '🎉 Alt er klaret!\nIngen ventende opgaver';

  @override
  String get emptyDoneMessage => 'Ingen færdige opgaver';

  @override
  String get emptyOldMessage => 'Ingen gamle opgaver';

  @override
  String get noItems => 'Ingen elementer';

  @override
  String get actionItemMarkedIncomplete => 'Opgave markeret som ufuldført';

  @override
  String get actionItemCompleted => 'Opgave fuldført';

  @override
  String get deleteActionItemTitle => 'Slet opgave';

  @override
  String get deleteActionItemMessage => 'Slet denne opgave?';

  @override
  String get deleteSelectedItemsTitle => 'Slet valgte elementer';

  @override
  String deleteSelectedItemsMessage(int count, String s) {
    return 'Slet $count valgte opgave$s?';
  }

  @override
  String actionItemDeletedResult(String description) {
    return 'Opgave \"$description\" slettet';
  }

  @override
  String itemsDeletedResult(int count, String s) {
    return '$count opgave$s slettet';
  }

  @override
  String get failedToDeleteItem => 'Kunne ikke slette opgave';

  @override
  String get failedToDeleteItems => 'Kunne ikke slette elementer';

  @override
  String get failedToDeleteSomeItems => 'Kunne ikke slette nogle elementer';

  @override
  String get welcomeActionItemsTitle => 'Klar til opgaver';

  @override
  String get welcomeActionItemsDescription =>
      'Din AI trækker automatisk opgaver ud af dine samtaler. De vises her, når de er oprettet.';

  @override
  String get autoExtractionFeature => 'Automatisk udtrækning';

  @override
  String get editSwipeFeature => 'Stryg for at redigere';

  @override
  String itemsSelected(int count) {
    return '$count valgt';
  }

  @override
  String get selectAll => 'Vælg alle';

  @override
  String get deleteSelected => 'Slet valgte';

  @override
  String get searchMemories => 'Søg minder';

  @override
  String get memoryDeleted => 'Hukommelse slettet';

  @override
  String get memoryHistoryPartial =>
      'Noget af mindehistorikken er ikke tilgængeligt. Viser den historik, der er modtaget indtil nu.';

  @override
  String get memoryHistory => 'Historik';

  @override
  String get recordingWithYourPhone => 'Optager med din telefon';

  @override
  String get wrapUp => 'Afslut';

  @override
  String get recordingDiscarded => 'Optagelsen er kasseret';

  @override
  String get undo => 'Fortryd';

  @override
  String get noMemoriesYet => 'Ingen minder endnu';

  @override
  String get noAutoMemories => 'Ingen automatiske hukommelser';

  @override
  String get noManualMemories => 'Ingen manuelle hukommelser';

  @override
  String get noMemoriesInCategories => 'Ingen hukommelser i kategorier';

  @override
  String get noMemoriesFound => 'Ingen minder fundet';

  @override
  String get addFirstMemory => 'Tilføj din første hukommelse';

  @override
  String get clearMemoryTitle => 'Ryd hukommelse';

  @override
  String get clearMemoryMessage => 'Alle dine minder slettes. Dette kan ikke fortrydes.';

  @override
  String get clearMemoryButton => 'Ryd hukommelse';

  @override
  String get memoryClearedSuccess => 'Hukommelse ryddet';

  @override
  String get noMemoriesToDelete => 'Ingen minder at slette';

  @override
  String get createMemoryTooltip => 'Opret hukommelse';

  @override
  String get createActionItemTooltip => 'Opret ny opgave';

  @override
  String get memoryManagement => 'Hukommelsesstyring';

  @override
  String get filterMemories => 'Filtrer hukommelser';

  @override
  String totalMemoriesCount(int count) {
    return 'Samlede hukommelser: $count';
  }

  @override
  String get publicMemories => 'Offentlige hukommelser';

  @override
  String get privateMemories => 'Private hukommelser';

  @override
  String get makeAllPrivate => 'Gør alle private';

  @override
  String get makeAllPublic => 'Gør alle offentlige';

  @override
  String get deleteAllMemories => 'Slet alle minder';

  @override
  String get allMemoriesPrivateResult => 'Alle hukommelser er nu private';

  @override
  String get allMemoriesPublicResult => 'Alle hukommelser er nu offentlige';

  @override
  String get newMemory => '✨ Ny hukommelse';

  @override
  String get editMemory => '✏️ Rediger hukommelse';

  @override
  String get pinAsBaseline => 'Fastgør som baseline';

  @override
  String get unpinAsBaseline => 'Frigør fra baseline';

  @override
  String get baselineMemory => 'Baseline-hukommelse';

  @override
  String get memoryContentHint => 'Jeg foretrækker møder om morgenen.';

  @override
  String get failedToSaveMemory => 'Kunne ikke gemme hukommelse';

  @override
  String get saveMemory => 'Gem hukommelse';

  @override
  String get retry => 'Prøv igen';

  @override
  String get createActionItem => 'Opret opgave';

  @override
  String get editActionItem => 'Rediger opgave';

  @override
  String get actionItemDescriptionHint => 'Indtast beskrivelse';

  @override
  String get actionItemDescriptionEmpty => 'Opgavebeskrivelsen kan ikke være tom.';

  @override
  String get actionItemUpdated => 'Opgave opdateret';

  @override
  String get failedToUpdateActionItem => 'Kunne ikke opdatere opgave';

  @override
  String get actionItemCreated => 'Opgave oprettet';

  @override
  String get failedToCreateActionItem => 'Kunne ikke oprette opgave';

  @override
  String get dueDate => 'Forfaldsdato';

  @override
  String get time => 'Tid';

  @override
  String get addDueDate => 'Tilføj forfaldsdato';

  @override
  String get pressDoneToSave => 'Tryk på færdig for at gemme';

  @override
  String get pressDoneToCreate => 'Tryk på færdig for at oprette';

  @override
  String get filterAll => 'Alle';

  @override
  String get filterSystem => 'System';

  @override
  String get filterInteresting => 'Interessant';

  @override
  String get filterManual => 'Manuel';

  @override
  String get completed => 'Fuldført';

  @override
  String get markComplete => 'Marker som fuldført';

  @override
  String get actionItemDeleted => 'Opgave slettet';

  @override
  String get failedToDeleteActionItem => 'Kunne ikke slette opgave';

  @override
  String get deleteActionItemConfirmTitle => 'Slet opgave';

  @override
  String get deleteActionItemConfirmMessage => 'Slet denne opgave?';

  @override
  String get appLanguage => 'App-sprog';

  @override
  String get appInterfaceSectionTitle => 'App-grænseflade';

  @override
  String get speechTranscriptionSectionTitle => 'Tale og transskription';

  @override
  String get languageSettingsHelperText =>
      'App-sprog ændrer menuer og knapper. Primært sprog påvirker, hvordan dine optagelser transskriberes.';

  @override
  String get translationNotice => 'Oversættelsesmeddelelse';

  @override
  String get translationNoticeMessage =>
      'Omi oversætter samtaler til dit primære sprog. Opdater det når som helst i Indstillinger → Profiler.';

  @override
  String get pleaseCheckInternetConnection => 'Tjek venligst din internetforbindelse og prøv igen';

  @override
  String get pleaseSelectReason => 'Vælg venligst en årsag';

  @override
  String get tellUsMoreWhatWentWrong => 'Fortæl os mere om, hvad der gik galt…';

  @override
  String get selectText => 'Vælg tekst';

  @override
  String maximumGoalsAllowed(int count) {
    return 'Maksimum $count mål tilladt';
  }

  @override
  String get conversationCannotBeMerged => 'Denne samtale kan ikke flettes (låst eller allerede ved at flette)';

  @override
  String get pleaseEnterFolderName => 'Indtast venligst et mappenavn';

  @override
  String get failedToCreateFolder => 'Kunne ikke oprette mappe';

  @override
  String get failedToUpdateFolder => 'Kunne ikke opdatere mappe';

  @override
  String get folderName => 'Mappenavn';

  @override
  String get descriptionOptional => 'Beskrivelse (valgfri)';

  @override
  String get failedToDeleteFolder => 'Kunne ikke slette mappe';

  @override
  String get editFolder => 'Rediger mappe';

  @override
  String get deleteFolder => 'Slet mappe';

  @override
  String get transcriptCopiedToClipboard => 'Transskription kopieret til udklipsholder';

  @override
  String get summaryCopiedToClipboard => 'Resumé kopieret til udklipsholder';

  @override
  String get conversationUrlCouldNotBeShared => 'Samtale URL kunne ikke deles.';

  @override
  String get urlCopiedToClipboard => 'URL kopieret til udklipsholder';

  @override
  String get exportTranscript => 'Eksportér transskription';

  @override
  String get exportSummary => 'Eksportér resumé';

  @override
  String get exportButton => 'Eksportér';

  @override
  String get actionItemsCopiedToClipboard => 'Opgaver kopieret til udklipsholder';

  @override
  String get summarize => 'Opsummer';

  @override
  String get generateSummary => 'Generer opsummering';

  @override
  String get conversationNotFoundOrDeleted => 'Samtale ikke fundet eller er blevet slettet';

  @override
  String get deleteMemory => 'Slet hukommelse';

  @override
  String get thisActionCannotBeUndone => 'Dette kan ikke fortrydes.';

  @override
  String memoriesCount(int count) {
    return '$count erindringer';
  }

  @override
  String get noMemoriesInCategory => 'Ingen erindringer i denne kategori endnu';

  @override
  String get addYourFirstMemory => 'Tilføj dit første minde';

  @override
  String get firmwareDisconnectUsb => 'Afbryd USB';

  @override
  String get firmwareUsbWarning => 'USB-forbindelse under opdateringer kan beskadige din enhed.';

  @override
  String get firmwareBatteryRequirement => 'Batteri over 30%';

  @override
  String get firmwareEnsureBattery => 'Sørg for, at din enhed har 30% batteri.';

  @override
  String get firmwareStableConnection => 'Stabil forbindelse';

  @override
  String get firmwareConnectWifi => 'Tilslut til WiFi eller mobildata.';

  @override
  String failedToStartUpdate(String error) {
    return 'Kunne ikke starte opdatering: $error';
  }

  @override
  String get beforeUpdateMakeSure => 'Før opdatering, sørg for:';

  @override
  String get confirmed => 'Bekræftet!';

  @override
  String get release => 'Slip';

  @override
  String get slideToUpdate => 'Glid for at opdatere';

  @override
  String copiedToClipboard(String title) {
    return '$title kopieret til udklipsholder';
  }

  @override
  String get batteryLevel => 'Batteriniveau';

  @override
  String get charging => 'Oplader';

  @override
  String get productUpdate => 'Produktopdatering';

  @override
  String get offline => 'Offline';

  @override
  String get available => 'Tilgængelig';

  @override
  String get unpairDeviceDialogTitle => 'Afpar enhed';

  @override
  String get unpairDeviceDialogMessage =>
      'Dette vil afparre enheden, så den kan forbindes til en anden telefon. Du skal gå til Indstillinger > Bluetooth og glemme enheden for at fuldføre processen.';

  @override
  String get unpair => 'Afpar';

  @override
  String get unpairAndForgetDevice => 'Afpar og glem enhed';

  @override
  String get unknownDevice => 'Ukendt enhed';

  @override
  String get unknown => 'Ukendt';

  @override
  String get productName => 'Produktnavn';

  @override
  String get serialNumber => 'Serienummer';

  @override
  String get connected => 'Forbundet';

  @override
  String get privacyPolicyTitle => 'Fortrolighedspolitik';

  @override
  String get omiSttProvider => 'Omi STT-udbyder';

  @override
  String labelCopied(String label) {
    return '$label kopieret';
  }

  @override
  String get noApiKeysYet => 'Ingen API-nøgler endnu. Opret en for at integrere med din app.';

  @override
  String get createKeyToGetStarted => 'Opret en nøgle for at komme i gang';

  @override
  String get setWhenConversationsAutoEnd => 'Hvor længe Omi venter i stilhed, før en samtale afsluttes';

  @override
  String get importDataFromOtherSources => 'Importer data fra andre kilder';

  @override
  String get debugAndDiagnostics => 'Fejlfinding og diagnostik';

  @override
  String get autoDeletesAfter3Days => 'Slettes automatisk efter 3 dage';

  @override
  String get helpsDiagnoseIssues => 'Hjælper med at diagnosticere problemer';

  @override
  String get exportStartedMessage => 'Eksport startet. Dette kan tage et par sekunder…';

  @override
  String get exportConversationsToJson => 'Eksporter samtaler til en JSON-fil';

  @override
  String get knowledgeGraphDeletedSuccess => 'Vidensgraf slettet succesfuldt';

  @override
  String failedToDeleteGraph(String error) {
    return 'Kunne ikke slette graf: $error';
  }

  @override
  String get connectAiAssistantsToData => 'Forbind AI-assistenter til dine data';

  @override
  String get realTimeTranscript => 'Realtidstranskription';

  @override
  String get experimental => 'Eksperimentel';

  @override
  String get transcriptionDiagnostics => 'Transkriptionsdiagnostik';

  @override
  String get detailedDiagnosticMessages => 'Detaljerede diagnostiske beskeder';

  @override
  String get followUpQuestions => 'Opfølgende spørgsmål';

  @override
  String get suggestQuestionsAfterConversations => 'Foreslå spørgsmål efter samtaler';

  @override
  String get goalTracker => 'Målsporer';

  @override
  String get trackPersonalGoalsOnHomepage => 'Spor dine personlige mål på startsiden';

  @override
  String get actionItemDescriptionCannotBeEmpty => 'Opgavebeskrivelsen kan ikke være tom';

  @override
  String get saved => 'Gemt';

  @override
  String get overdue => 'Forsinket';

  @override
  String get failedToUpdateDueDate => 'Kunne ikke opdatere forfaldsdato';

  @override
  String get markIncomplete => 'Marker som ufuldstændig';

  @override
  String get editDueDate => 'Rediger forfaldsdato';

  @override
  String get setDueDate => 'Indstil forfaldsdato';

  @override
  String get clearDueDate => 'Ryd forfaldsdato';

  @override
  String get failedToClearDueDate => 'Kunne ikke rydde forfaldsdato';

  @override
  String get mondayAbbr => 'Man';

  @override
  String get tuesdayAbbr => 'Tir';

  @override
  String get wednesdayAbbr => 'Ons';

  @override
  String get thursdayAbbr => 'Tor';

  @override
  String get fridayAbbr => 'Fre';

  @override
  String get saturdayAbbr => 'Lør';

  @override
  String get sundayAbbr => 'Søn';

  @override
  String get howDoesItWork => 'Hvordan virker det?';

  @override
  String get sdCardSyncDescription => 'SD-kortsynkronisering vil importere dine minder fra SD-kortet til appen';

  @override
  String get checksForAudioFiles => 'Kontrollerer for lydfiler på SD-kortet';

  @override
  String get omiSyncsAudioFiles => 'Omi synkroniserer derefter lydfilerne med serveren';

  @override
  String get serverProcessesAudio => 'Serveren behandler lydfilerne og opretter minder';

  @override
  String get youreAllSet => 'Du er klar!';

  @override
  String get startUsingOmi => 'Begynd at bruge Omi';

  @override
  String get back => 'Tilbage';

  @override
  String get keyboardShortcuts => 'Tastaturgenveje';

  @override
  String get toggleControlBar => 'Skift kontrolbjælke';

  @override
  String get pressKeys => 'Tryk på taster…';

  @override
  String get cmdRequired => '⌘ påkrævet';

  @override
  String get invalidKey => 'Ugyldig tast';

  @override
  String get space => 'Mellemrum';

  @override
  String get search => 'Søg';

  @override
  String get searchPlaceholder => 'Søg';

  @override
  String get untitledConversation => 'Unavngivet samtale';

  @override
  String countRemaining(String count) {
    return '$count tilbage';
  }

  @override
  String get addGoal => 'Tilføj mål';

  @override
  String get editGoal => 'Rediger mål';

  @override
  String get icon => 'Ikon';

  @override
  String get goalTitle => 'Måltitel';

  @override
  String get current => 'Nuværende';

  @override
  String get target => 'Mål';

  @override
  String get saveGoal => 'Gem';

  @override
  String get goals => 'Mål';

  @override
  String get tapToAddGoal => 'Tryk for at tilføje et mål';

  @override
  String welcomeBack(String name) {
    return 'Velkommen tilbage, $name';
  }

  @override
  String get yourConversations => 'Dine samtaler';

  @override
  String get reviewAndManageConversations => 'Gennemgå og administrer dine optagede samtaler';

  @override
  String get useMobileAppToCapture => 'Brug din mobilapp til at optage lyd';

  @override
  String get showAll => 'Vis alle →';

  @override
  String get noTasksForToday => 'Ingen opgaver for i dag.\nSpørg Omi om flere opgaver eller opret manuelt.';

  @override
  String get dailyScore => 'DAGLIG SCORE';

  @override
  String get searchResults => 'Søgeresultater';

  @override
  String get actionItems => 'Opgaver';

  @override
  String get tasksToday => 'I dag';

  @override
  String get tasksTomorrow => 'I morgen';

  @override
  String get tasksNoDeadline => 'Ingen frist';

  @override
  String get tasksLater => 'Senere';

  @override
  String get loadingTasks => 'Indlæser opgaver…';

  @override
  String get tasks => 'Opgaver';

  @override
  String get swipeTasksToIndent => 'Stryg opgaver for indrykkning, træk mellem kategorier';

  @override
  String get create => 'Opret';

  @override
  String get noTasksYet => 'Ingen opgaver endnu';

  @override
  String get tasksFromConversationsWillAppear =>
      'Opgaver fra dine samtaler vises her.\nKlik på Opret for at tilføje en manuelt.';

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
  String get timePM => 'EM';

  @override
  String get timeAM => 'FM';

  @override
  String get actionItemUpdatedSuccessfully => 'Opgave opdateret succesfuldt';

  @override
  String get actionItemCreatedSuccessfully => 'Opgave oprettet succesfuldt';

  @override
  String get actionItemDeletedSuccessfully => 'Opgave slettet succesfuldt';

  @override
  String get deleteActionItem => 'Slet opgave';

  @override
  String get deleteActionItemConfirmation => 'Slet denne opgave? Dette kan ikke fortrydes.';

  @override
  String get enterActionItemDescription => 'Indtast opgavebeskrivelse';

  @override
  String get markAsCompleted => 'Marker som fuldført';

  @override
  String get setDueDateAndTime => 'Indstil forfaldsdato og tid';

  @override
  String get reloadingApps => 'Genindlæser apps…';

  @override
  String get loadingApps => 'Indlæser apps…';

  @override
  String get browseInstallCreateApps => 'Gennemse, installer og opret apps';

  @override
  String get all => 'Alle';

  @override
  String get open => 'Åbn';

  @override
  String get install => 'Installer';

  @override
  String get noAppsAvailable => 'Ingen apps tilgængelige';

  @override
  String get unableToLoadApps => 'Kan ikke indlæse apps';

  @override
  String get tryAdjustingSearchTermsOrFilters => 'Prøv at justere dine søgetermer eller filtre';

  @override
  String get checkBackLaterForNewApps => 'Tjek tilbage senere for nye apps';

  @override
  String get pleaseCheckInternetConnectionAndTryAgain => 'Tjek venligst din internetforbindelse og prøv igen';

  @override
  String get createNewApp => 'Opret ny app';

  @override
  String get buildSubmitCustomOmiApp => 'Byg og indsend din tilpassede Omi-app';

  @override
  String get submittingYourApp => 'Sender din app…';

  @override
  String get preparingFormForYou => 'Forbereder formularen til dig…';

  @override
  String get appDetails => 'App-detaljer';

  @override
  String get paymentDetails => 'Betalingsoplysninger';

  @override
  String get previewAndScreenshots => 'Forhåndsvisning og skærmbilleder';

  @override
  String get appCapabilities => 'App-funktioner';

  @override
  String get aiPrompts => 'AI-prompter';

  @override
  String get chatPrompt => 'Chat-prompt';

  @override
  String get chatPromptPlaceholder =>
      'Du er en fantastisk app, dit job er at svare på brugerforespørgsler og få dem til at føle sig godt tilpas…';

  @override
  String get conversationPrompt => 'Samtaleprompt';

  @override
  String get conversationPromptPlaceholder =>
      'Du er en fantastisk app, du vil få en transskription og opsummering af en samtale…';

  @override
  String get notificationScopes => 'Notifikationsområder';

  @override
  String get appPrivacyAndTerms => 'App-privatliv og vilkår';

  @override
  String get makeMyAppPublic => 'Gør min app offentlig';

  @override
  String get submitAppTermsAgreement =>
      'Ved at indsende denne app accepterer jeg Omi AI\'s servicevilkår og privatlivspolitik';

  @override
  String get submitApp => 'Indsend app';

  @override
  String get needHelpGettingStarted => 'Har du brug for hjælp til at komme i gang?';

  @override
  String get clickHereForAppBuildingGuides => 'Klik her for app-bygningsvejledninger og dokumentation';

  @override
  String get submitAppQuestion => 'Indsend app?';

  @override
  String get submitAppPublicDescription =>
      'Din app vil blive gennemgået og gjort offentlig. Du kan begynde at bruge den med det samme, selv under gennemgangen!';

  @override
  String get submitAppPrivateDescription =>
      'Din app vil blive gennemgået og gjort tilgængelig for dig privat. Du kan begynde at bruge den med det samme, selv under gennemgangen!';

  @override
  String get startEarning => 'Begynd at tjene! 💰';

  @override
  String get connectStripeOrPayPal => 'Tilslut Stripe eller PayPal for at modtage betalinger for din app.';

  @override
  String get connectNow => 'Tilslut nu';

  @override
  String get installsCount => 'Installationer';

  @override
  String get uninstallApp => 'Afinstaller app';

  @override
  String get subscribe => 'Abonner';

  @override
  String get dataAccessNotice => 'Meddelelse om dataadgang';

  @override
  String get dataAccessWarning =>
      'Denne app vil få adgang til dine data. Omi AI er ikke ansvarlig for, hvordan dine data bruges, ændres eller slettes af denne app';

  @override
  String get installApp => 'Installer app';

  @override
  String get betaTesterNotice =>
      'Du er betatester for denne app. Den er ikke offentlig endnu. Den bliver offentlig, når den er godkendt.';

  @override
  String get appUnderReviewOwner =>
      'Din app er under gennemgang og kun synlig for dig. Den bliver offentlig, når den er godkendt.';

  @override
  String get appRejectedNotice =>
      'Din app er blevet afvist. Opdater venligst app-detaljerne og indsend den igen til gennemgang.';

  @override
  String get setupSteps => 'Opsætningstrin';

  @override
  String get setupInstructions => 'Opsætningsinstruktioner';

  @override
  String get integrationInstructions => 'Integrationsinstruktioner';

  @override
  String get preview => 'Forhåndsvisning';

  @override
  String get aboutTheApp => 'Om appen';

  @override
  String get chatPersonality => 'Chat-personlighed';

  @override
  String get ratingsAndReviews => 'Bedømmelser og anmeldelser';

  @override
  String get noRatings => 'ingen vurderinger';

  @override
  String ratingsCount(String count) {
    return '$count+ vurderinger';
  }

  @override
  String get errorActivatingApp => 'Fejl ved aktivering af app';

  @override
  String get integrationSetupRequired =>
      'Hvis dette er en integrationsapp, skal du sørge for, at opsætningen er fuldført.';

  @override
  String get installed => 'Installeret';

  @override
  String get appIdLabel => 'App-ID';

  @override
  String get appNameLabel => 'Appnavn';

  @override
  String get appNamePlaceholder => 'Min fantastiske app';

  @override
  String get pleaseEnterAppName => 'Indtast venligst appnavn';

  @override
  String get categoryLabel => 'Kategori';

  @override
  String get selectCategory => 'Vælg kategori';

  @override
  String get descriptionLabel => 'Beskrivelse';

  @override
  String get appDescriptionPlaceholder =>
      'Min fantastiske app er en fantastisk app, der gør fantastiske ting. Det er den bedste app nogensinde!';

  @override
  String get pleaseProvideValidDescription => 'Angiv venligst en gyldig beskrivelse';

  @override
  String get appPricingLabel => 'App-priser';

  @override
  String get noneSelected => 'Ingen valgt';

  @override
  String get appIdCopiedToClipboard => 'App-ID kopieret til udklipsholder';

  @override
  String get appCategoryModalTitle => 'App-kategori';

  @override
  String get pricingFree => 'Gratis';

  @override
  String get pricingPaid => 'Betalt';

  @override
  String get loadingCapabilities => 'Indlæser funktioner…';

  @override
  String get filterInstalled => 'Installeret';

  @override
  String get filterMyApps => 'Mine apps';

  @override
  String get clearSelection => 'Ryd valg';

  @override
  String get filterCategory => 'Kategori';

  @override
  String get rating4PlusStars => '4+ stjerner';

  @override
  String get rating3PlusStars => '3+ stjerner';

  @override
  String get rating2PlusStars => '2+ stjerner';

  @override
  String get rating1PlusStars => '1+ stjerner';

  @override
  String get filterRating => 'Bedømmelse';

  @override
  String get filterCapabilities => 'Funktioner';

  @override
  String get noNotificationScopesAvailable => 'Ingen notifikationsområder tilgængelige';

  @override
  String get popularApps => 'Populære apps';

  @override
  String get pleaseProvidePrompt => 'Angiv venligst en prompt';

  @override
  String chatWithAppName(String appName) {
    return 'Chat med $appName';
  }

  @override
  String get defaultAiAssistant => 'Standard AI-assistent';

  @override
  String get readyToChat => '✨ Klar til at chatte!';

  @override
  String get connectionNeeded => '🌐 Forbindelse påkrævet';

  @override
  String get checkInternetConnection => 'Tjek venligst din internetforbindelse';

  @override
  String get wasThisHelpful => 'Var dette nyttigt?';

  @override
  String get thankYouForFeedback => 'Tak for din feedback!';

  @override
  String get maxFilesUploadError => 'Du kan kun uploade 4 filer ad gangen';

  @override
  String get attachedFiles => '📎 Vedhæftede filer';

  @override
  String get takePhoto => 'Tag billede';

  @override
  String get captureWithCamera => 'Optag med kamera';

  @override
  String get selectImages => 'Vælg billeder';

  @override
  String get chooseFromGallery => 'Vælg fra galleri';

  @override
  String get selectFile => 'Vælg en fil';

  @override
  String get chooseAnyFileType => 'Vælg enhver filtype';

  @override
  String get cannotReportOwnMessages => 'Du kan ikke rapportere dine egne beskeder';

  @override
  String get messageReportedSuccessfully => '✅ Besked rapporteret';

  @override
  String get confirmReportMessage => 'Rapportér denne besked?';

  @override
  String get selectChatAssistant => 'Vælg chatassistent';

  @override
  String get enableMoreApps => 'Aktiver flere apps';

  @override
  String get chatCleared => 'Chat ryddet';

  @override
  String get clearChatTitle => 'Ryd chat?';

  @override
  String get confirmClearChat => 'Ryd denne chat? Dette kan ikke fortrydes.';

  @override
  String get copy => 'Kopiér';

  @override
  String get share => 'Del';

  @override
  String get report => 'Rapportér';

  @override
  String get microphonePermissionRequired => 'Mikrofontilladelse er påkrævet til stemmeoptagelse.';

  @override
  String get microphonePermissionDenied =>
      'Mikrofontilladelse nægtet. Giv venligst tilladelse i Systemindstillinger > Privatliv og sikkerhed > Mikrofon.';

  @override
  String failedToCheckMicrophonePermission(String error) {
    return 'Kunne ikke kontrollere mikrofontilladelse: $error';
  }

  @override
  String get failedToTranscribeAudio => 'Kunne ikke transkribere lyd';

  @override
  String get transcribing => 'Transskriberer…';

  @override
  String get discardedConversation => 'Kasseret samtale';

  @override
  String get at => 'kl.';

  @override
  String get from => 'fra';

  @override
  String get copied => 'Kopieret';

  @override
  String get copyLink => 'Kopier link';

  @override
  String get hideTranscript => 'Skjul transskription';

  @override
  String get viewTranscript => 'Vis transskription';

  @override
  String get conversationDetails => 'Samtaledetaljer';

  @override
  String get transcript => 'Transskription';

  @override
  String segmentsCount(int count) {
    return '$count segmenter';
  }

  @override
  String get noTranscriptAvailable => 'Ingen transskription tilgængelig';

  @override
  String get noTranscriptMessage => 'Denne samtale har ingen transskription.';

  @override
  String get conversationUrlCouldNotBeGenerated => 'Samtale-URL kunne ikke genereres.';

  @override
  String get failedToGenerateConversationLink => 'Kunne ikke generere samtalelink';

  @override
  String get failedToGenerateShareLink => 'Kunne ikke generere delingslink';

  @override
  String get reloadingConversations => 'Genindlæser samtaler…';

  @override
  String get user => 'Bruger';

  @override
  String get starred => 'Stjernemarkeret';

  @override
  String get date => 'Dato';

  @override
  String get noResultsFound => 'Ingen resultater fundet';

  @override
  String get tryAdjustingSearchTerms => 'Prøv at justere dine søgeord';

  @override
  String get starConversationsToFindQuickly => 'Stjernemarkér samtaler for at finde dem hurtigt her';

  @override
  String noConversationsOnDate(String date) {
    return 'Ingen samtaler d. $date';
  }

  @override
  String get trySelectingDifferentDate => 'Prøv at vælge en anden dato';

  @override
  String get conversations => 'Samtaler';

  @override
  String get chat => 'Chat';

  @override
  String get actions => 'Handlinger';

  @override
  String get syncAvailable => 'Synkronisering tilgængelig';

  @override
  String get referAFriend => 'Henvis en ven';

  @override
  String get help => 'Hjælp';

  @override
  String get pro => 'Pro';

  @override
  String get upgradeToPro => 'Opgrader til Omi Pro';

  @override
  String get getOmiDevice => 'Få Omi-enhed';

  @override
  String get loadingMemories => 'Indlæser minder…';

  @override
  String get allMemories => 'Alle minder';

  @override
  String get aboutYou => 'Om dig';

  @override
  String get manual => 'Manuel';

  @override
  String get loadingYourMemories => 'Indlæser dine minder…';

  @override
  String get createYourFirstMemory => 'Opret dit første minde for at komme i gang';

  @override
  String get tryAdjustingFilter => 'Prøv at justere din søgning eller filter';

  @override
  String get whatWouldYouLikeToRemember => 'Hvad vil du huske?';

  @override
  String get category => 'Kategori';

  @override
  String get public => 'Offentlig';

  @override
  String get transcriptEditLimitReached =>
      'Denne transskription har nået grænsen for redigeringer. Din ændring blev ikke gemt.';

  @override
  String get failedToSaveCheckConnection => 'Kunne ikke gemme. Tjek din forbindelse.';

  @override
  String get createMemory => 'Opret hukommelse';

  @override
  String get deleteMemoryConfirmation => 'Slet dette minde? Dette kan ikke fortrydes.';

  @override
  String get makePrivate => 'Gør privat';

  @override
  String get total => 'I alt';

  @override
  String get makeAllMemoriesPrivate => 'Gør alle minder private';

  @override
  String get makeAllMemoriesPublic => 'Gør alle minder offentlige';

  @override
  String get permanentlyRemoveAllMemories => 'Fjern permanent alle minder fra Omi';

  @override
  String get allMemoriesAreNowPrivate => 'Alle minder er nu private';

  @override
  String get allMemoriesAreNowPublic => 'Alle minder er nu offentlige';

  @override
  String get clearOmisMemory => 'Ryd Omis hukommelse';

  @override
  String clearMemoryConfirmation(int count) {
    return 'Alle $count minder slettes. Dette kan ikke fortrydes.';
  }

  @override
  String get omisMemoryCleared => 'Omis hukommelse om dig er blevet ryddet';

  @override
  String get welcomeToOmi => 'Velkommen til Omi';

  @override
  String get continueWithApple => 'Fortsæt med Apple';

  @override
  String get continueWithGoogle => 'Fortsæt med Google';

  @override
  String get byContinuingYouAgree => 'Ved at fortsætte accepterer du vores ';

  @override
  String get termsOfService => 'Servicevilkår';

  @override
  String get and => ' og ';

  @override
  String get dataAndPrivacy => 'Data og privatliv';

  @override
  String get secureAuthViaAppleId => 'Sikker godkendelse via Apple ID';

  @override
  String get secureAuthViaGoogleAccount => 'Sikker godkendelse via Google-konto';

  @override
  String get whatWeCollect => 'Hvad vi indsamler';

  @override
  String get dataCollectionMessage =>
      'Ved at fortsætte vil dine samtaler, optagelser og personlige oplysninger blive sikkert gemt på vores servere for at levere AI-drevne indsigter og aktivere alle app-funktioner.';

  @override
  String get dataProtection => 'Databeskyttelse';

  @override
  String get yourDataIsProtected => 'Dine data er beskyttet og styret af vores ';

  @override
  String get pleaseSelectYourPrimaryLanguage => 'Vælg venligst dit primære sprog';

  @override
  String get chooseYourLanguage => 'Vælg dit sprog';

  @override
  String get searchLanguages => 'Søg sprog';

  @override
  String get selectALanguage => 'Vælg et sprog';

  @override
  String get tryDifferentSearchTerm => 'Prøv et andet søgeord';

  @override
  String get pleaseEnterYourName => 'Indtast venligst dit navn';

  @override
  String get nameMustBeAtLeast2Characters => 'Navnet skal være mindst 2 tegn';

  @override
  String get tellUsHowYouWouldLikeToBeAddressed =>
      'Fortæl os, hvordan du gerne vil tiltales. Dette hjælper med at personalisere din Omi-oplevelse.';

  @override
  String charactersCount(int count) {
    return '$count tegn';
  }

  @override
  String get microphoneAccess => 'Mikrofonadgang';

  @override
  String get recordAudioConversations => 'Optag lydsamtaler';

  @override
  String get screenRecording => 'Skærmoptagelse';

  @override
  String get captureSystemAudioFromMeetings => 'Optag systemlyd fra møder';

  @override
  String get screenRecordingDescription =>
      'Omi har brug for skærmoptagelsestilladelse for at optage systemlyd fra dine browserbaserede møder.';

  @override
  String get accessibility => 'Tilgængelighed';

  @override
  String get detectBrowserBasedMeetings => 'Opdage browserbaserede møder';

  @override
  String get accessibilityDescription =>
      'Omi har brug for tilgængelighedstilladelse for at opdage, når du deltager i Zoom-, Meet- eller Teams-møder i din browser.';

  @override
  String get pleaseWait => 'Vent venligst…';

  @override
  String get joinTheCommunity => 'Bliv en del af fællesskabet!';

  @override
  String get loadingProfile => 'Indlæser profil…';

  @override
  String get profileSettings => 'Profilindstillinger';

  @override
  String get noEmailSet => 'Ingen e-mail angivet';

  @override
  String get userIdCopiedToClipboard => 'Bruger-ID kopieret';

  @override
  String get yourInformation => 'Dine Oplysninger';

  @override
  String get setYourName => 'Angiv dit navn';

  @override
  String get changeYourName => 'Skift dit navn';

  @override
  String get voiceAndPeople => 'Stemme og Personer';

  @override
  String get teachOmiYourVoice => 'Lær Omi din stemme';

  @override
  String get tellOmiWhoSaidIt => 'Fortæl Omi hvem der sagde det 🗣️';

  @override
  String get payment => 'Betaling';

  @override
  String get addOrChangeYourPaymentMethod => 'Tilføj eller skift betalingsmetode';

  @override
  String get preferences => 'Præferencer';

  @override
  String get helpImproveOmiBySharing => 'Hjælp med at forbedre Omi ved at dele anonymiserede analysedata';

  @override
  String get deleteAccount => 'Slet Konto';

  @override
  String get deleteYourAccountAndAllData => 'Slet din konto og alle data';

  @override
  String get clearLogs => 'Ryd logs';

  @override
  String get debugLogsCleared => 'Fejlfindingslogfiler ryddet';

  @override
  String get exportConversations => 'Eksporter samtaler';

  @override
  String get exportAllConversationsToJson => 'Eksporter alle dine samtaler til en JSON-fil.';

  @override
  String get conversationsExportStarted =>
      'Eksport af samtaler startet. Dette kan tage et par sekunder, vent venligst.';

  @override
  String get mcpDescription =>
      'For at forbinde Omi med andre applikationer for at læse, søge og administrere dine minder og samtaler. Opret en nøgle for at komme i gang.';

  @override
  String get apiKeys => 'API-nøgler';

  @override
  String errorLabel(String error) {
    return 'Fejl: $error';
  }

  @override
  String get noApiKeysFound => 'Ingen API-nøgler fundet. Opret en for at komme i gang.';

  @override
  String get advancedSettings => 'Avancerede indstillinger';

  @override
  String get triggersWhenNewConversationCreated => 'Udløses, når en ny samtale oprettes.';

  @override
  String get triggersWhenNewTranscriptReceived => 'Udløses, når en ny udskrift modtages.';

  @override
  String get realtimeAudioBytes => 'Realtids-lydbytes';

  @override
  String get triggersWhenAudioBytesReceived => 'Udløses, når lydbytes modtages.';

  @override
  String get everyXSeconds => 'Hvert x sekund';

  @override
  String get triggersWhenDaySummaryGenerated => 'Udløses, når dagens resumé genereres.';

  @override
  String get tryLatestExperimentalFeatures => 'Prøv de nyeste eksperimentelle funktioner fra Omi-teamet.';

  @override
  String get transcriptionServiceDiagnosticStatus => 'Transskriptionstjenestens diagnostiske status';

  @override
  String get enableDetailedDiagnosticMessages =>
      'Aktiver detaljerede diagnostiske meddelelser fra transskriptionstjenesten';

  @override
  String get autoCreateAndTagNewSpeakers => 'Opret og tag nye talere automatisk';

  @override
  String get automaticallyCreateNewPerson => 'Opret automatisk en ny person, når et navn registreres i udskriften.';

  @override
  String get pilotFeatures => 'Pilotfunktioner';

  @override
  String get pilotFeaturesDescription => 'Disse funktioner er tests, og der garanteres ingen support.';

  @override
  String get suggestFollowUpQuestion => 'Foreslå opfølgende spørgsmål';

  @override
  String get saveSettings => 'Gem Indstillinger';

  @override
  String get syncingDeveloperSettings => 'Synkroniserer udviklerindstillinger…';

  @override
  String get summary => 'Resumé';

  @override
  String get auto => 'Automatisk';

  @override
  String get noSummaryForApp => 'Ingen opsummering tilgængelig for denne app. Prøv en anden app for bedre resultater.';

  @override
  String get tryAnotherApp => 'Prøv en anden app';

  @override
  String generatedBy(String appName) {
    return 'Genereret af $appName';
  }

  @override
  String get overview => 'Oversigt';

  @override
  String get otherAppResults => 'Andre app-resultater';

  @override
  String get unknownApp => 'Ukendt app';

  @override
  String get noSummaryAvailable => 'Intet resumé tilgængeligt';

  @override
  String get conversationNoSummaryYet => 'Denne samtale har endnu ikke et resumé.';

  @override
  String get chooseSummarizationApp => 'Vælg resumé-app';

  @override
  String setAsDefaultSummarizationApp(String appName) {
    return '$appName indstillet som standard resumé-app';
  }

  @override
  String get letOmiChooseAutomatically => 'Lad Omi automatisk vælge den bedste app';

  @override
  String get deleteConversationConfirmation => 'Slet denne samtale? Dette kan ikke fortrydes.';

  @override
  String get conversationDeleted => 'Samtale slettet';

  @override
  String get generatingLink => 'Genererer link…';

  @override
  String get editConversation => 'Rediger samtale';

  @override
  String get conversationLinkCopiedToClipboard => 'Samtalelink kopieret til udklipsholder';

  @override
  String get conversationTranscriptCopiedToClipboard => 'Samtaleudskrift kopieret til udklipsholder';

  @override
  String get editConversationDialogTitle => 'Rediger samtale';

  @override
  String get changeTheConversationTitle => 'Skift samtalens titel';

  @override
  String get conversationTitle => 'Samtaletitel';

  @override
  String get enterConversationTitle => 'Indtast samtaletitel…';

  @override
  String get conversationTitleUpdatedSuccessfully => 'Samtaletitel opdateret';

  @override
  String get failedToUpdateConversationTitle => 'Kunne ikke opdatere samtaletitel';

  @override
  String get errorUpdatingConversationTitle => 'Fejl ved opdatering af samtaletitel';

  @override
  String get settingUp => 'Konfigurerer…';

  @override
  String get startYourFirstRecording => 'Start din første optagelse';

  @override
  String get preparingSystemAudioCapture => 'Forbereder systemlydoptagelse';

  @override
  String get reconnecting => 'Genopretter forbindelse…';

  @override
  String get recordingActive => 'Optagelse aktiv';

  @override
  String get startRecording => 'Start optagelse';

  @override
  String resumingInCountdown(String countdown) {
    return 'Genoptager om ${countdown}s…';
  }

  @override
  String get tapPlayToResume => 'Tryk på afspil for at fortsætte';

  @override
  String get listeningForAudio => 'Lytter efter lyd…';

  @override
  String get preparingAudioCapture => 'Forbereder lydoptagelse';

  @override
  String get clickToBeginRecording => 'Klik for at begynde optagelse';

  @override
  String get translated => 'oversat';

  @override
  String get liveTranscript => 'Direkte transskription';

  @override
  String segmentsSingular(String count) {
    return '$count segment';
  }

  @override
  String segmentsPlural(String count) {
    return '$count segmenter';
  }

  @override
  String get paused => 'På pause';

  @override
  String get initializing => 'Initialiserer…';

  @override
  String get recording => 'Optager';

  @override
  String microphoneChangedResumingIn(String countdown) {
    return 'Mikrofon ændret. Genoptager om ${countdown}s';
  }

  @override
  String get clickPlayToResumeOrStop => 'Klik på afspil for at fortsætte eller stop for at afslutte';

  @override
  String get settingUpSystemAudioCapture => 'Konfigurerer systemlydoptagelse';

  @override
  String get clickToBeginRecordingSystemAudio => 'Klik for at begynde optagelse af systemlyd';

  @override
  String get you => 'Dig';

  @override
  String speakerWithId(String speakerId) {
    return 'Taler $speakerId';
  }

  @override
  String get translatedByOmi => 'oversat af Omi';

  @override
  String get backToConversations => 'Tilbage til Samtaler';

  @override
  String get systemAudio => 'Systemlyd';

  @override
  String get mic => 'Mikrofon';

  @override
  String audioInputSetTo(String deviceName) {
    return 'Lydindgang indstillet til $deviceName';
  }

  @override
  String errorSwitchingAudioDevice(String error) {
    return 'Fejl ved skift af lydenhed: $error';
  }

  @override
  String get selectAudioInput => 'Vælg lydindgang';

  @override
  String get loadingDevices => 'Indlæser enheder…';

  @override
  String get settingsHeader => 'INDSTILLINGER';

  @override
  String get plansAndBilling => 'Planer og Fakturering';

  @override
  String get calendarIntegration => 'Kalenderintegration';

  @override
  String get dailySummary => 'Daglig opsummering';

  @override
  String get developer => 'Udvikler';

  @override
  String get about => 'Om';

  @override
  String get selectTime => 'Vælg tid';

  @override
  String get accountGroup => 'Konto';

  @override
  String get signOutQuestion => 'Log ud?';

  @override
  String get signOutConfirmation =>
      'Du skal logge ind igen for at se dine samtaler. Din parrede enhed og dine app-præferencer bliver på denne telefon.';

  @override
  String get customVocabularyHeader => 'BRUGERDEFINERET ORDFORRÅD';

  @override
  String get addWordsDescription => 'Tilføj ord, som Omi skal genkende under transskription.';

  @override
  String get enterWordsHint => 'Indtast ord (kommasepareret)';

  @override
  String get dailySummaryHeader => 'DAGLIG OPSUMMERING';

  @override
  String get dailySummaryTitle => 'Daglig Opsummering';

  @override
  String get dailySummaryDescription => 'Få en personlig opsummering af dagens samtaler leveret som en notifikation.';

  @override
  String get deliveryTime => 'Leveringstid';

  @override
  String get subscription => 'Abonnement';

  @override
  String get viewPlansAndUsage => 'Se Planer og Forbrug';

  @override
  String get viewPlansDescription => 'Administrer dit abonnement og se forbrugsstatistikker';

  @override
  String get addOrChangePaymentMethod => 'Tilføj eller skift din betalingsmetode';

  @override
  String get displayOptions => 'Visningsmuligheder';

  @override
  String get showMeetingsInMenuBar => 'Vis møder i menulinjen';

  @override
  String get displayUpcomingMeetingsDescription => 'Vis kommende møder i menulinjen';

  @override
  String get showEventsWithoutParticipants => 'Vis begivenheder uden deltagere';

  @override
  String get includePersonalEventsDescription => 'Inkluder personlige begivenheder uden deltagere';

  @override
  String get upcomingMeetings => 'Kommende møder';

  @override
  String get checkingNext7Days => 'Kontrollerer de næste 7 dage';

  @override
  String get shortcuts => 'Genveje';

  @override
  String get shortcutChangeInstruction => 'Klik på en genvej for at ændre den. Tryk på Escape for at annullere.';

  @override
  String get importDataDescription => 'Importer data fra andre kilder';

  @override
  String get exportConversationsDescription => 'Eksporter samtaler til JSON';

  @override
  String get exportingConversations => 'Eksporterer samtaler…';

  @override
  String get deleteKnowledgeGraphQuestion => 'Slet vidensgraf?';

  @override
  String get connectOmiWithAI => 'Forbind Omi med AI-assistenter';

  @override
  String get noAPIKeys => 'Ingen API-nøgler. Opret en for at komme i gang.';

  @override
  String get autoCreateWhenDetected => 'Opret automatisk, når navn registreres';

  @override
  String get trackPersonalGoals => 'Spor personlige mål på startsiden';

  @override
  String get endpointURL => 'Endepunkts-URL';

  @override
  String get links => 'Links';

  @override
  String get discordMemberCount => 'Over 8000 medlemmer på Discord';

  @override
  String get userInformation => 'Brugeroplysninger';

  @override
  String get capabilities => 'Funktioner';

  @override
  String get previewScreenshots => 'Forhåndsvisning af skærmbilleder';

  @override
  String get holdOnPreparingForm => 'Vent venligst, vi forbereder formularen til dig';

  @override
  String get bySubmittingYouAgreeToOmi => 'Ved at indsende accepterer du Omi ';

  @override
  String get termsAndPrivacyPolicy => 'Vilkår og Privatlivspolitik';

  @override
  String get helpsDiagnoseIssuesAutoDeletes =>
      'Hjælper med at diagnosticere problemer. Slettes automatisk efter 3 dage.';

  @override
  String get manageYourApp => 'Administrer din app';

  @override
  String get updatingYourApp => 'Opdaterer din app';

  @override
  String get fetchingYourAppDetails => 'Henter dine app-detaljer';

  @override
  String get updateAppQuestion => 'Opdater app?';

  @override
  String get updateAppConfirmation => 'Ændringerne bliver synlige, når vores team har gennemgået dem.';

  @override
  String get updateApp => 'Opdater app';

  @override
  String get createAndSubmitNewApp => 'Opret og indsend en ny app';

  @override
  String appsCount(String count) {
    return '$count apps';
  }

  @override
  String privateAppsCount(String count) {
    return 'Private apps ($count)';
  }

  @override
  String publicAppsCount(String count) {
    return 'Offentlige apps ($count)';
  }

  @override
  String get no => 'Nej';

  @override
  String get subscriptionCancelledSuccessfully =>
      'Abonnement annulleret. Det forbliver aktivt indtil slutningen af den aktuelle faktureringsperiode.';

  @override
  String get failedToCancelSubscription => 'Kunne ikke annullere abonnement. Prøv venligst igen.';

  @override
  String get invalidPaymentUrl => 'Ugyldig betalings-URL';

  @override
  String get permissionsAndTriggers => 'Tilladelser og triggere';

  @override
  String get chatFeatures => 'Chat-funktioner';

  @override
  String get uninstall => 'Afinstaller';

  @override
  String get installs => 'INSTALLATIONER';

  @override
  String get priceLabel => 'PRIS';

  @override
  String get updatedLabel => 'OPDATERET';

  @override
  String get createdLabel => 'OPRETTET';

  @override
  String get featuredLabel => 'FREMHÆVET';

  @override
  String get cancelSubscriptionQuestion => 'Annuller abonnement?';

  @override
  String get cancelSubscriptionConfirmation =>
      'Du vil fortsat have adgang indtil slutningen af din nuværende faktureringsperiode.';

  @override
  String get cancelSubscriptionButton => 'Annuller abonnement';

  @override
  String get cancelling => 'Annullerer…';

  @override
  String get betaTesterMessage =>
      'Du er betatester for denne app. Den er ikke offentlig endnu. Den bliver offentlig efter godkendelse.';

  @override
  String get appUnderReviewMessage =>
      'Din app er under gennemgang og kun synlig for dig. Den bliver offentlig efter godkendelse.';

  @override
  String get appRejectedMessage => 'Din app er blevet afvist. Opdater appdetaljerne og indsend igen til gennemgang.';

  @override
  String get invalidIntegrationUrl => 'Ugyldig integrations-URL';

  @override
  String get tapToComplete => 'Tryk for at fuldføre';

  @override
  String get invalidSetupInstructionsUrl => 'Ugyldig URL til opsætningsinstruktioner';

  @override
  String get pushToTalk => 'Tryk for at tale';

  @override
  String get summaryPrompt => 'Resuméprompt';

  @override
  String get pleaseSelectARating => 'Vælg venligst en vurdering';

  @override
  String get reviewAddedSuccessfully => 'Anmeldelse tilføjet 🚀';

  @override
  String get reviewUpdatedSuccessfully => 'Anmeldelse opdateret 🚀';

  @override
  String get failedToSubmitReview => 'Kunne ikke indsende anmeldelse. Prøv igen.';

  @override
  String get addYourReview => 'Tilføj din anmeldelse';

  @override
  String get editYourReview => 'Rediger din anmeldelse';

  @override
  String get writeAReviewOptional => 'Skriv en anmeldelse (valgfrit)';

  @override
  String get submitReview => 'Indsend anmeldelse';

  @override
  String get updateReview => 'Opdater anmeldelse';

  @override
  String get yourReview => 'Din anmeldelse';

  @override
  String get anonymousUser => 'Anonym bruger';

  @override
  String get issueActivatingApp => 'Der opstod et problem ved aktivering af denne app. Prøv venligst igen.';

  @override
  String get dataAccessNoticeDescription => 'Dataadgangsmeddelelse';

  @override
  String get copyUrl => 'Kopiér URL';

  @override
  String get txtFormat => 'TXT-format';

  @override
  String get pdfFormat => 'PDF-format';

  @override
  String get weekdayMon => 'Man';

  @override
  String get weekdayTue => 'Tir';

  @override
  String get weekdayWed => 'Ons';

  @override
  String get weekdayThu => 'Tor';

  @override
  String get weekdayFri => 'Fre';

  @override
  String get weekdaySat => 'Lør';

  @override
  String get weekdaySun => 'Søn';

  @override
  String serviceIntegrationComingSoon(String serviceName) {
    return '$serviceName-integration kommer snart';
  }

  @override
  String alreadyExportedTo(String platform) {
    return 'Allerede eksporteret til $platform';
  }

  @override
  String get anotherPlatform => 'en anden platform';

  @override
  String pleaseAuthenticateWithService(String serviceName) {
    return 'Log venligst ind med $serviceName i Indstillinger > Opgaveintegrationer';
  }

  @override
  String addingToService(String serviceName) {
    return 'Tilføjer til $serviceName…';
  }

  @override
  String addedToService(String serviceName) {
    return 'Tilføjet til $serviceName';
  }

  @override
  String failedToAddToService(String serviceName) {
    return 'Kunne ikke tilføje til $serviceName';
  }

  @override
  String get permissionDeniedForAppleReminders => 'Tilladelse afvist for Apple Reminders';

  @override
  String failedToCreateApiKey(String error) {
    return 'Kunne ikke oprette udbyderens API-nøgle: $error';
  }

  @override
  String get createAKey => 'Opret en nøgle';

  @override
  String get apiKeyRevokedSuccessfully => 'API-nøgle tilbagekaldt';

  @override
  String failedToRevokeApiKey(String error) {
    return 'Kunne ikke tilbagekalde API-nøgle: $error';
  }

  @override
  String get omiApiKeys => 'Omi API-nøgler';

  @override
  String get apiKeysDescription =>
      'API-nøgler bruges til godkendelse, når din app kommunikerer med Omi-serveren. De gør det muligt for din applikation at oprette minder og få sikker adgang til andre Omi-tjenester.';

  @override
  String get aboutOmiApiKeys => 'Om Omi API-nøgler';

  @override
  String get yourNewKey => 'Din nye nøgle:';

  @override
  String get copyToClipboard => 'Kopiér til udklipsholder';

  @override
  String get pleaseCopyKeyNow => 'Kopiér den nu og skriv den ned et sikkert sted. ';

  @override
  String get willNotSeeAgain => 'Du vil ikke kunne se den igen.';

  @override
  String get revokeKey => 'Tilbagekald nøgle';

  @override
  String get revokeApiKeyQuestion => 'Tilbagekald API-nøgle?';

  @override
  String get revokeApiKeyWarning =>
      'Apps, der bruger denne nøgle, mister adgang til API\'et. Dette kan ikke fortrydes.';

  @override
  String get revoke => 'Tilbagekald';

  @override
  String get whatWouldYouLikeToCreate => 'Hvad vil du gerne oprette?';

  @override
  String get createAnApp => 'Opret en app';

  @override
  String get itemApp => 'App';

  @override
  String keepItemPublic(String item) {
    return 'Behold $item offentlig';
  }

  @override
  String makeItemPublicQuestion(String item) {
    return 'Gør $item offentlig?';
  }

  @override
  String makeItemPrivateQuestion(String item) {
    return 'Gør $item privat?';
  }

  @override
  String makeItemPublicExplanation(String item) {
    return 'Hvis du gør $item offentlig, kan den bruges af alle';
  }

  @override
  String makeItemPrivateExplanation(String item) {
    return 'Hvis du gør $item privat nu, stopper den med at fungere for alle og vil kun være synlig for dig';
  }

  @override
  String get manageApp => 'Administrer app';

  @override
  String deleteItemTitle(String item) {
    return 'Slet $item';
  }

  @override
  String deleteItemQuestion(String item) {
    return 'Slet $item?';
  }

  @override
  String deleteItemConfirmation(String item) {
    return 'Sletning af denne $item kan ikke fortrydes.';
  }

  @override
  String get revokeKeyQuestion => 'Tilbagekald nøgle?';

  @override
  String revokeKeyConfirmation(String keyName) {
    return 'Alt, der bruger \"$keyName\", mister adgang. Dette kan ikke fortrydes.';
  }

  @override
  String get createNewKey => 'Opret ny nøgle';

  @override
  String get keyNameHint => 'f.eks. Claude Desktop';

  @override
  String get pleaseEnterAName => 'Indtast venligst et navn.';

  @override
  String failedToCreateKeyWithError(String error) {
    return 'Kunne ikke oprette nøgle: $error';
  }

  @override
  String get failedToCreateKeyTryAgain => 'Kunne ikke oprette nøgle. Prøv venligst igen.';

  @override
  String get keyCreated => 'Nøgle oprettet';

  @override
  String get keyCreatedMessage =>
      'Din nye nøgle er blevet oprettet. Kopiér den venligst nu. Du vil ikke kunne se den igen.';

  @override
  String get keyWord => 'Nøgle';

  @override
  String get externalAppAccess => 'Ekstern app-adgang';

  @override
  String get externalAppAccessDescription =>
      'Følgende installerede apps har eksterne integrationer og kan få adgang til dine data, såsom samtaler og minder.';

  @override
  String get noExternalAppsHaveAccess => 'Ingen eksterne apps har adgang til dine data.';

  @override
  String get maximumSecurityE2ee => 'Maksimal sikkerhed (E2EE)';

  @override
  String get importantTradeoffs => 'Vigtige kompromiser:';

  @override
  String get e2eeTradeoff1 => '• Nogle funktioner som eksterne app-integrationer kan være deaktiveret.';

  @override
  String get e2eeTradeoff2 => '• Hvis du mister din adgangskode, kan dine data ikke gendannes.';

  @override
  String get featureComingSoon => 'Denne funktion kommer snart!';

  @override
  String get migrationInProgressMessage =>
      'Migrering i gang. Du kan ikke ændre beskyttelsesniveauet, før det er fuldført.';

  @override
  String get migrationFailed => 'Migrering mislykkedes';

  @override
  String migratingFromTo(String source, String target) {
    return 'Migrerer fra $source til $target';
  }

  @override
  String objectsCount(String processed, String total) {
    return '$processed / $total objekter';
  }

  @override
  String get secureEncryption => 'Sikker kryptering';

  @override
  String get endToEndEncryption => 'End-to-end-kryptering';

  @override
  String get dataAlwaysEncrypted => 'Uanset niveau er dine data altid krypteret i hvile og under overførsel.';

  @override
  String get readOnlyScope => 'Kun læsning';

  @override
  String get fullAccessScope => 'Fuld adgang';

  @override
  String get readScope => 'Læsning';

  @override
  String get writeScope => 'Skrivning';

  @override
  String get apiKeyCreated => 'API-nøgle oprettet!';

  @override
  String get saveKeyWarning => 'Gem denne nøgle nu! Du vil ikke kunne se den igen.';

  @override
  String get yourApiKey => 'DIN API-NØGLE';

  @override
  String get tapToCopy => 'Tryk for at kopiere';

  @override
  String get copyKey => 'Kopiér nøgle';

  @override
  String get createApiKey => 'Opret API-nøgle';

  @override
  String get accessDataProgrammatically => 'Få adgang til dine data programmatisk';

  @override
  String get keyNameLabel => 'NØGLENAVN';

  @override
  String get keyNamePlaceholder => 'f.eks. Min app-integration';

  @override
  String get permissionsLabel => 'TILLADELSER';

  @override
  String get permissionsInfoNote => 'R = Læs, W = Skriv. Standard kun læsning, hvis intet er valgt.';

  @override
  String get developerApi => 'Udvikler-API';

  @override
  String get createAKeyToGetStarted => 'Opret en nøgle for at komme i gang';

  @override
  String errorWithMessage(String error) {
    return 'Fejl: $error';
  }

  @override
  String get omiTraining => 'Omi Træning';

  @override
  String get trainingDataProgram => 'Træningsdataprogram';

  @override
  String get getOmiUnlimitedFree => 'Få Omi Pro gratis ved at bidrage med dine data til at træne AI-modeller.';

  @override
  String get trainingDataBullets => '• Dine data hjælper med at forbedre AI-modeller\n• Kun ikke-følsomme data deles';

  @override
  String get learnMoreAtOmiTraining => 'Lær mere på omi.me/training';

  @override
  String get agreeToContributeData => 'Jeg forstår og accepterer at bidrage med mine data til AI-træning';

  @override
  String get submitRequest => 'Send anmodning';

  @override
  String get thankYouRequestUnderReview =>
      'Tak! Din anmodning er under behandling. Vi giver dig besked, når den er godkendt.';

  @override
  String planRemainsActiveUntil(String date) {
    return 'Dit abonnement forbliver aktivt indtil $date. Derefter mister du adgang til dine ubegrænsede funktioner.';
  }

  @override
  String get confirmCancellation => 'Bekræft annullering';

  @override
  String get keepMyPlan => 'Behold mit abonnement';

  @override
  String get subscriptionSetToCancel => 'Dit abonnement er sat til at blive annulleret ved periodens udløb.';

  @override
  String get switchedToOnDevice => 'Skiftet til transskription på enheden';

  @override
  String get couldNotSwitchToFreePlan => 'Kunne ikke skifte til gratis abonnement. Prøv igen.';

  @override
  String get couldNotLoadPlans => 'Kunne ikke indlæse tilgængelige abonnementer. Prøv igen.';

  @override
  String get selectedPlanNotAvailable => 'Det valgte abonnement er ikke tilgængeligt. Prøv igen.';

  @override
  String get upgradeToAnnualPlan => 'Opgrader til årligt abonnement';

  @override
  String get importantBillingInfo => 'Vigtig faktureringsinformation:';

  @override
  String get monthlyPlanContinues =>
      'Dit nuværende månedlige abonnement fortsætter indtil udgangen af din faktureringsperiode';

  @override
  String get paymentMethodCharged =>
      'Din eksisterende betalingsmetode vil automatisk blive opkrævet, når dit månedlige abonnement udløber';

  @override
  String get annualSubscriptionStarts => 'Dit 12-måneders årlige abonnement starter automatisk efter opkrævningen';

  @override
  String get thirteenMonthsCoverage => 'Du får 13 måneders dækning i alt (nuværende måned + 12 måneder årligt)';

  @override
  String get confirmUpgrade => 'Bekræft opgradering';

  @override
  String get confirmPlanChange => 'Bekræft planændring';

  @override
  String get confirmAndProceed => 'Bekræft og fortsæt';

  @override
  String get upgradeScheduled => 'Opgradering planlagt';

  @override
  String get changePlan => 'Skift abonnement';

  @override
  String get upgradeAlreadyScheduled => 'Din opgradering til det årlige abonnement er allerede planlagt';

  @override
  String get youAreOnUnlimitedPlan => 'Du er på det ubegrænsede abonnement.';

  @override
  String planEndedOn(String date) {
    return 'Dit abonnement sluttede $date.\nGentilmeld dig nu - du vil straks blive opkrævet for en ny faktureringsperiode.';
  }

  @override
  String yourPlanEndsOn(String plan, String date) {
    return 'Dit $plan-abonnement slutter $date.';
  }

  @override
  String resubscribeNowNoChargeUntil(String date) {
    return 'Gentilmeld dig nu for at beholde dine fordele - ingen opkrævning indtil $date.';
  }

  @override
  String planSetToCancelOn(String date) {
    return 'Dit abonnement er sat til at blive annulleret $date.\nGentilmeld dig nu for at beholde dine fordele - ingen opkrævning indtil $date.';
  }

  @override
  String get annualPlanStartsAutomatically =>
      'Dit årlige abonnement starter automatisk, når dit månedlige abonnement slutter.';

  @override
  String yourPlanWillRenewOn(String plan, String date) {
    return 'Dit $plan-abonnement fornys $date.';
  }

  @override
  String planRenewsOn(String date) {
    return 'Dit abonnement fornyes $date.';
  }

  @override
  String get unlimitedConversations => 'Ubegrænsede samtaler';

  @override
  String get askOmiAnything => 'Spørg Omi om hvad som helst om dit liv';

  @override
  String get unlockOmiInfiniteMemory => 'Ubegrænsede minder';

  @override
  String get youreOnAnnualPlan => 'Du er på det årlige abonnement';

  @override
  String get alreadyBestValuePlan => 'Du har allerede det bedste abonnement. Ingen ændringer nødvendige.';

  @override
  String get unableToLoadPlans => 'Kunne ikke indlæse planer';

  @override
  String get checkConnectionTryAgain => 'Tjek din forbindelse, og prøv igen.';

  @override
  String get useFreePlan => 'Brug gratis abonnement';

  @override
  String get continueText => 'Fortsæt';

  @override
  String get checkoutExistingSubscription =>
      'Du har allerede et abonnement. Administrer dit nuværende abonnement i stedet for at starte et nyt.';

  @override
  String get resubscribeFirstToChangePlans => 'Gentilmelding først for at skifte abonnement.';

  @override
  String get resubscribe => 'Gentilmeld';

  @override
  String get couldNotOpenPaymentSettings => 'Kunne ikke åbne betalingsindstillinger. Prøv igen.';

  @override
  String get managePaymentMethod => 'Administrer betalingsmetode';

  @override
  String get cancelSubscription => 'Annuller abonnement';

  @override
  String endsOnDate(String date) {
    return 'Slutter $date';
  }

  @override
  String get active => 'Aktiv';

  @override
  String get freePlan => 'Gratis abonnement';

  @override
  String get configure => 'Konfigurer';

  @override
  String get privacyInformation => 'Fortrolighedsoplysninger';

  @override
  String get yourPrivacyMattersToUs => 'Dit privatliv er vigtigt for os';

  @override
  String get whatWeTrack => 'Hvad vi sporer';

  @override
  String get anonymityAndPrivacy => 'Anonymitet og privatliv';

  @override
  String get optInAndOptOutOptions => 'Tilvalg og fravalg';

  @override
  String get ourCommitment => 'Vores forpligtelse';

  @override
  String get password => 'Adgangskode';

  @override
  String get saveCredentials => 'Gem legitimationsoplysninger';

  @override
  String get clearCredentials => 'Ryd legitimationsoplysninger';

  @override
  String summaryGeneratedForDate(String date) {
    return 'Resumé genereret for $date';
  }

  @override
  String get failedToGenerateSummaryCheckConversations =>
      'Kunne ikke generere resumé. Sørg for, at du har samtaler for den dag.';

  @override
  String get summaryNotFound => 'Resumé ikke fundet';

  @override
  String get yourDaysJourney => 'Din dags rejse';

  @override
  String get highlights => 'Højdepunkter';

  @override
  String get unresolvedQuestions => 'Uløste spørgsmål';

  @override
  String get decisions => 'Beslutninger';

  @override
  String get learnings => 'Læringer';

  @override
  String get autoDeletesAfterThreeDays => 'Slettes automatisk efter 3 dage.';

  @override
  String get knowledgeGraphDeletedSuccessfully => 'Videngraf slettet';

  @override
  String get exportStartedMayTakeFewSeconds => 'Eksport startet. Dette kan tage et par sekunder…';

  @override
  String get configureDailySummaryDigest => 'Konfigurer dit daglige opgaveoversigt';

  @override
  String accessesDataTypes(String dataTypes) {
    return 'Adgang til $dataTypes';
  }

  @override
  String triggeredByType(String triggerType) {
    return 'udløst af $triggerType';
  }

  @override
  String accessesAndTriggeredBy(String accessDescription, String triggerDescription) {
    return '$accessDescription og er $triggerDescription.';
  }

  @override
  String isTriggeredBy(String triggerDescription) {
    return 'Er $triggerDescription.';
  }

  @override
  String get noSpecificDataAccessConfigured => 'Ingen specifik dataadgang konfigureret.';

  @override
  String get minutes => 'minutter';

  @override
  String get omiHas => 'Omi har:';

  @override
  String get premiumMinutesUsed => 'Premium minutter brugt.';

  @override
  String get setupOnDevice => 'Opsæt on-device';

  @override
  String get forUnlimitedFreeTranscription => 'for ubegrænset gratis transskription.';

  @override
  String premiumMinsLeft(int count) {
    return '$count premium minutter tilbage.';
  }

  @override
  String get alwaysAvailable => 'altid tilgængeligt.';

  @override
  String get importHistory => 'Importhistorik';

  @override
  String get noImportsYet => 'Ingen importer endnu';

  @override
  String get selectZipFileToImport => 'Vælg .zip-filen til import!';

  @override
  String get otherDevicesComingSoon => 'Andre enheder kommer snart';

  @override
  String get deleteAllLimitlessConversations => 'Slet alle Limitless samtaler?';

  @override
  String get deleteAllLimitlessWarning => 'Alle samtaler importeret fra Limitless slettes. Dette kan ikke fortrydes.';

  @override
  String deletedLimitlessConversations(int count) {
    return 'Slettet $count Limitless samtaler';
  }

  @override
  String get failedToDeleteConversations => 'Kunne ikke slette samtaler';

  @override
  String get deleteImportedData => 'Slet importerede data';

  @override
  String get statusPending => 'Afventer';

  @override
  String get statusProcessing => 'Behandler';

  @override
  String get statusCompleted => 'Fuldført';

  @override
  String get statusFailed => 'Fejlet';

  @override
  String nConversations(int count) {
    return '$count samtaler';
  }

  @override
  String get pleaseEnterName => 'Indtast venligst et navn';

  @override
  String get nameMustBeBetweenCharacters => 'Navnet skal være mellem 2 og 40 tegn';

  @override
  String get deleteSampleQuestion => 'Slet prøve?';

  @override
  String deleteSampleConfirmation(String name) {
    return '${name}s stemmeprøve fjernes. Dette kan ikke fortrydes.';
  }

  @override
  String get confirmDeletion => 'Bekræft sletning';

  @override
  String deletePersonConfirmation(String name) {
    return 'Dette fjerner ${name}s stemmeprøver og kan ikke fortrydes. Replikkerne i tidligere samtaler bliver til unavngivne talere.';
  }

  @override
  String get howItWorksTitle => 'Hvordan virker det?';

  @override
  String get tapToDelete => 'Tryk for at slette';

  @override
  String get newTag => 'NY';

  @override
  String get needHelpChatWithUs => 'Brug for hjælp? Chat med os';

  @override
  String get localStorageEnabled => 'Lokal lagring aktiveret';

  @override
  String get localStorageDisabled => 'Lokal lagring deaktiveret';

  @override
  String failedToUpdateSettings(String error) {
    return 'Kunne ikke opdatere indstillinger: $error';
  }

  @override
  String get privacyNotice => 'Fortrolighedsmeddelelse';

  @override
  String get recordingsMayCaptureOthers =>
      'Optagelser kan optage andres stemmer. Sørg for at have samtykke fra alle deltagere, før du aktiverer.';

  @override
  String get enable => 'Aktiver';

  @override
  String get storeAudioOnPhone => 'Gem lyd på telefonen';

  @override
  String get on => 'Til';

  @override
  String get storeAudioDescription =>
      'Seneste samtaler afspilles med det samme fra din telefon. Omi gemmer de seneste 7 dage, op til 2 GB, og gemmer altid lyd, der endnu ikke er uploadet. Vælg Altid for at gemme alt.';

  @override
  String get cloudStorageEnabled => 'Cloud-lagring aktiveret';

  @override
  String get cloudStorageDisabled => 'Cloud-lagring deaktiveret';

  @override
  String get enableCloudStorage => 'Aktiver cloud-lagring';

  @override
  String get storeAudioOnCloud => 'Gem lyd i skyen';

  @override
  String get cloudStorageDialogMessage => 'Dine optagelser i realtid gemmes i privat cloud-lagring, mens du taler.';

  @override
  String get storeAudioCloudDescription => 'Uploader dine optagelser, mens du taler, så du senere kan afspille dem.';

  @override
  String get downloadingFirmware => 'Downloader firmware';

  @override
  String get installingFirmware => 'Installerer firmware';

  @override
  String get firmwareUpdateWarning => 'Luk ikke appen eller sluk enheden. Dette kan ødelægge din enhed.';

  @override
  String get firmwareUpdated => 'Firmware opdateret';

  @override
  String restartDeviceToComplete(Object deviceName) {
    return 'Genstart venligst din $deviceName for at fuldføre opdateringen.';
  }

  @override
  String get yourDeviceIsUpToDate => 'Din enhed er opdateret';

  @override
  String get currentVersion => 'Nuværende version';

  @override
  String get latestVersion => 'Seneste version';

  @override
  String get whatsNew => 'Hvad er nyt';

  @override
  String get installUpdate => 'Installer opdatering';

  @override
  String get updateNow => 'Opdater nu';

  @override
  String get updateGuide => 'Opdateringsvejledning';

  @override
  String get checkingForUpdates => 'Søger efter opdateringer';

  @override
  String get checkingFirmwareVersion => 'Kontrollerer firmware-version…';

  @override
  String get firmwareUpdate => 'Firmwareopdatering';

  @override
  String get payments => 'Betalinger';

  @override
  String get connectPaymentMethodInfo =>
      'Tilslut en betalingsmetode nedenfor for at begynde at modtage udbetalinger for dine apps.';

  @override
  String get selectedPaymentMethod => 'Valgt betalingsmetode';

  @override
  String get availablePaymentMethods => 'Tilgængelige betalingsmetoder';

  @override
  String get activeStatus => 'Aktiv';

  @override
  String get connectedStatus => 'Forbundet';

  @override
  String get notConnectedStatus => 'Ikke forbundet';

  @override
  String get setActive => 'Sæt aktiv';

  @override
  String get getPaidThroughStripe => 'Få betaling for dine app-salg gennem Stripe';

  @override
  String get monthlyPayouts => 'Månedlige udbetalinger';

  @override
  String get monthlyPayoutsDescription =>
      'Modtag månedlige betalinger direkte til din konto, når du når \$10 i indtjening';

  @override
  String get secureAndReliable => 'Sikker og pålidelig';

  @override
  String get stripeSecureDescription => 'Stripe sikrer sikre og rettidige overførsler af dine app-indtægter';

  @override
  String get selectYourCountry => 'Vælg dit land';

  @override
  String get countrySelectionPermanent => 'Dit landevalg er permanent og kan ikke ændres senere.';

  @override
  String get byClickingConnectNow => 'Ved at klikke på \"Tilslut nu\" accepterer du';

  @override
  String get stripeConnectedAccountAgreement => 'Stripe Connected Account-aftale';

  @override
  String get errorConnectingToStripe => 'Fejl ved tilslutning til Stripe! Prøv venligst igen senere.';

  @override
  String get connectingYourStripeAccount => 'Tilslutter din Stripe-konto';

  @override
  String get stripeOnboardingInstructions =>
      'Fuldfør venligst Stripe-onboarding-processen i din browser. Denne side opdateres automatisk, når den er fuldført.';

  @override
  String get failedTryAgain => 'Mislykkedes? Prøv igen';

  @override
  String get illDoItLater => 'Jeg gør det senere';

  @override
  String get successfullyConnected => 'Succesfuldt forbundet!';

  @override
  String get stripeReadyForPayments =>
      'Din Stripe-konto er nu klar til at modtage betalinger. Du kan begynde at tjene på dine app-salg med det samme.';

  @override
  String get updateStripeDetails => 'Opdater Stripe-detaljer';

  @override
  String get errorUpdatingStripeDetails => 'Fejl ved opdatering af Stripe-detaljer! Prøv venligst igen senere.';

  @override
  String get updatePayPal => 'Opdater PayPal';

  @override
  String get setUpPayPal => 'Konfigurer PayPal';

  @override
  String get updatePayPalAccountDetails => 'Opdater dine PayPal-kontooplysninger';

  @override
  String get connectPayPalToReceivePayments =>
      'Tilslut din PayPal-konto for at begynde at modtage betalinger for dine apps';

  @override
  String get paypalEmail => 'PayPal e-mail';

  @override
  String get paypalMeLink => 'PayPal.me link';

  @override
  String get stripeRecommendation =>
      'Hvis Stripe er tilgængelig i dit land, anbefaler vi stærkt at bruge det til hurtigere og nemmere udbetalinger.';

  @override
  String get updatePayPalDetails => 'Opdater PayPal-detaljer';

  @override
  String get savePayPalDetails => 'Gem PayPal-detaljer';

  @override
  String get pleaseEnterPayPalEmail => 'Indtast venligst din PayPal e-mail';

  @override
  String get pleaseEnterPayPalMeLink => 'Indtast venligst dit PayPal.me link';

  @override
  String get doNotIncludeHttpInLink => 'Inkluder ikke http eller https eller www i linket';

  @override
  String get pleaseEnterValidPayPalMeLink => 'Indtast venligst et gyldigt PayPal.me link';

  @override
  String get pleaseEnterValidEmail => 'Indtast venligst en gyldig e-mailadresse';

  @override
  String get syncingYourRecordings => 'Synkroniserer dine optagelser';

  @override
  String get syncYourRecordings => 'Synkroniser dine optagelser';

  @override
  String get syncNow => 'Synkroniser nu';

  @override
  String get error => 'Fejl';

  @override
  String get speechSamples => 'Stemmeprøver';

  @override
  String additionalSampleIndex(String index) {
    return 'Yderligere prøve $index';
  }

  @override
  String durationSeconds(String seconds) {
    return 'Varighed: $seconds sekunder';
  }

  @override
  String get additionalSpeechSampleRemoved => 'Yderligere stemmeprøve fjernet';

  @override
  String get consentDataMessage =>
      'Ved at fortsætte vil dine samtaler, optagelser og personlige oplysninger blive sikkert gemt på vores servere. Dine lydoptagelser og udskrifter behandles af tredjeparts AI-tjenester (herunder Deepgram til transskription og OpenAI til analyse) for at give dig AI-drevne indsigter og aktivere alle appfunktioner.';

  @override
  String get tasksEmptyStateMessage => 'Start en samtale for at oprette en opgave.';

  @override
  String get clearChatAction => 'Ryd chat';

  @override
  String get enableApps => 'Aktivér apps';

  @override
  String get omiAppName => 'Omi';

  @override
  String get showMore => 'vis mere ↓';

  @override
  String get showLess => 'vis mindre ↑';

  @override
  String get loadingYourRecording => 'Indlæser din optagelse…';

  @override
  String get photoDiscardedMessage => 'Dette foto blev kasseret, da det ikke var betydningsfuldt.';

  @override
  String get analyzing => 'Analyserer…';

  @override
  String get searchCountries => 'Søg lande...';

  @override
  String get checkingAppleWatch => 'Tjekker Apple Watch…';

  @override
  String get installOmiOnAppleWatch => 'Installer Omi på dit\nApple Watch';

  @override
  String get installOmiOnAppleWatchDescription =>
      'For at bruge dit Apple Watch med Omi skal du først installere Omi-appen på dit ur.';

  @override
  String get openOmiOnAppleWatch => 'Åbn Omi på dit\nApple Watch';

  @override
  String get openOmiOnAppleWatchDescription =>
      'Omi-appen er installeret på dit Apple Watch. Åbn den og tryk på Start for at begynde.';

  @override
  String get openWatchApp => 'Åbn Watch-appen';

  @override
  String get iveInstalledAndOpenedTheApp => 'Jeg har installeret og åbnet appen';

  @override
  String get unableToOpenWatchApp =>
      'Åbn Watch-appen på din iPhone. Find Omi under Tilgængelige apps, og tryk Installér.';

  @override
  String get appleWatchConnectedSuccessfully => 'Apple Watch tilsluttet!';

  @override
  String get appleWatchNotReachable =>
      'Vi kunne ikke oprette forbindelse til dit Apple Watch. Åbn Omi på dit ur, og prøv igen.';

  @override
  String errorCheckingConnection(String error) {
    return 'Fejl ved kontrol af forbindelse: $error';
  }

  @override
  String get muted => 'Lydløs';

  @override
  String get processNow => 'Behandl nu';

  @override
  String get finishedConversation => 'Samtale afsluttet?';

  @override
  String get stopRecordingConfirmation => 'Stop optagelsen og opsummer samtalen nu?';

  @override
  String get conversationEndsManually => 'Samtalen afsluttes kun manuelt.';

  @override
  String conversationSummarizedAfterMinutes(int minutes, String suffix) {
    return 'Samtalen opsummeres efter $minutes minut$suffix uden tale.';
  }

  @override
  String get dontAskAgain => 'Spørg mig ikke igen';

  @override
  String get waitingForTranscriptOrPhotos => 'Venter på transskription eller billeder…';

  @override
  String get noSummaryYet => 'Intet resumé endnu';

  @override
  String hints(String text) {
    return 'Tips: $text';
  }

  @override
  String get testConversationPrompt => 'Test en samtale prompt';

  @override
  String get prompt => 'Prompt';

  @override
  String get result => 'Resultat:';

  @override
  String get compareTranscripts => 'Sammenlign transskriptioner';

  @override
  String get notHelpful => 'Ikke nyttigt';

  @override
  String get exportTasksWithOneTap => 'Eksporter opgaver med ét tryk!';

  @override
  String get inProgress => 'I gang';

  @override
  String get photos => 'Fotos';

  @override
  String get rawData => 'Rådata';

  @override
  String get content => 'Indhold';

  @override
  String get noSummary => 'Ingen oversigt';

  @override
  String get updateOmiFirmware => 'Opdater omi-firmware';

  @override
  String get anErrorOccurredTryAgain => 'Der opstod en fejl. Prøv venligst igen.';

  @override
  String get welcomeBackSimple => 'Velkommen tilbage';

  @override
  String get addVocabularyDescription => 'Tilføj ord, som Omi skal genkende under transskription.';

  @override
  String get enterWordsCommaSeparated => 'Indtast ord (adskilt af komma)';

  @override
  String get whenToReceiveDailySummary => 'Hvornår du vil modtage dit daglige resumé';

  @override
  String get checkingNextSevenDays => 'Tjekker de næste 7 dage';

  @override
  String failedToDeleteError(String error) {
    return 'Kunne ikke slette: $error';
  }

  @override
  String get developerApiKeys => 'Udvikler API-nøgler';

  @override
  String get noApiKeysCreateOne => 'Ingen API-nøgler. Opret en for at komme i gang.';

  @override
  String get commandRequired => '⌘ påkrævet';

  @override
  String get spaceKey => 'Mellemrum';

  @override
  String loadMoreRemaining(String count) {
    return 'Indlæs mere ($count tilbage)';
  }

  @override
  String wrappedTopPercentUser(String percentile) {
    return 'Top $percentile% bruger';
  }

  @override
  String get wrappedMinutes => 'minutter';

  @override
  String get wrappedConversations => 'samtaler';

  @override
  String get wrappedDaysActive => 'aktive dage';

  @override
  String get wrappedYouTalkedAbout => 'Du talte om';

  @override
  String get wrappedActionItems => 'Opgaver';

  @override
  String get wrappedTasksCreated => 'oprettede opgaver';

  @override
  String get wrappedCompleted => 'fuldført';

  @override
  String wrappedCompletionRate(String rate) {
    return '$rate% fuldførelsesrate';
  }

  @override
  String get wrappedYourTopDays => 'Dine bedste dage';

  @override
  String get wrappedBestMoments => 'Bedste øjeblikke';

  @override
  String get wrappedMyBuddies => 'Mine venner';

  @override
  String get wrappedCouldntStopTalkingAbout => 'Kunne ikke stoppe med at tale om';

  @override
  String get wrappedShow => 'SERIE';

  @override
  String get wrappedMovie => 'FILM';

  @override
  String get wrappedBook => 'BOG';

  @override
  String get wrappedCelebrity => 'KENDIS';

  @override
  String get wrappedFood => 'MAD';

  @override
  String get wrappedMovieRecs => 'Filmanbefalinger til venner';

  @override
  String get wrappedBiggest => 'Største';

  @override
  String get wrappedStruggle => 'Udfordring';

  @override
  String get wrappedButYouPushedThrough => 'Men du klarede det 💪';

  @override
  String get wrappedWin => 'Sejr';

  @override
  String get wrappedYouDidIt => 'Du klarede det! 🎉';

  @override
  String get wrappedTopPhrases => 'Top 5 sætninger';

  @override
  String get wrappedMins => 'min';

  @override
  String get wrappedConvos => 'samtaler';

  @override
  String get wrappedDays => 'dage';

  @override
  String get wrappedMyBuddiesLabel => 'MINE VENNER';

  @override
  String get wrappedObsessionsLabel => 'OBSESSIONER';

  @override
  String get wrappedStruggleLabel => 'UDFORDRING';

  @override
  String get wrappedWinLabel => 'SEJR';

  @override
  String get wrappedTopPhrasesLabel => 'TOP SÆTNINGER';

  @override
  String get wrappedLetsHitRewind => 'Lad os spole tilbage på din';

  @override
  String get wrappedGenerateMyWrapped => 'Generer min Wrapped';

  @override
  String get wrappedProcessingDefault => 'Behandler…';

  @override
  String get wrappedCreatingYourStory => 'Skaber din\n2025 historie…';

  @override
  String get wrappedSomethingWentWrong => 'Noget gik\ngalt';

  @override
  String get wrappedAnErrorOccurred => 'Der opstod en fejl';

  @override
  String get wrappedTryAgain => 'Prøv igen';

  @override
  String get wrappedNoDataAvailable => 'Ingen data tilgængelig';

  @override
  String get wrappedOmiLifeRecap => 'Omi livsopsummering';

  @override
  String get wrappedSwipeUpToBegin => 'Swipe op for at begynde';

  @override
  String get wrappedShareText => 'Min 2025, husket af Omi ✨ omi.me/wrapped';

  @override
  String get wrappedFailedToShare => 'Deling mislykkedes. Prøv venligst igen.';

  @override
  String get wrappedFailedToStartGeneration => 'Start af generering mislykkedes. Prøv venligst igen.';

  @override
  String get wrappedStarting => 'Starter…';

  @override
  String get wrappedShare => 'Del';

  @override
  String get wrappedShareYourWrapped => 'Del din Wrapped';

  @override
  String get wrappedMy2025 => 'Min 2025';

  @override
  String get wrappedRememberedByOmi => 'husket af Omi';

  @override
  String get wrappedMostFunDay => 'Sjovest';

  @override
  String get wrappedMostProductiveDay => 'Mest produktiv';

  @override
  String get wrappedMostIntenseDay => 'Mest intens';

  @override
  String get wrappedFunniestMoment => 'Sjoveste';

  @override
  String get wrappedMostCringeMoment => 'Mest pinlig';

  @override
  String get wrappedMinutesLabel => 'minutter';

  @override
  String get wrappedConversationsLabel => 'samtaler';

  @override
  String get wrappedDaysActiveLabel => 'aktive dage';

  @override
  String get wrappedTasksGenerated => 'opgaver genereret';

  @override
  String get wrappedTasksCompleted => 'opgaver fuldført';

  @override
  String get wrappedTopFivePhrases => 'Top 5 sætninger';

  @override
  String get wrappedAGreatDay => 'En fantastisk dag';

  @override
  String get wrappedGettingItDone => 'Få det gjort';

  @override
  String get wrappedAChallenge => 'En udfordring';

  @override
  String get wrappedAHilariousMoment => 'Et sjovt øjeblik';

  @override
  String get wrappedThatAwkwardMoment => 'Det pinlige øjeblik';

  @override
  String get wrappedYouHadFunnyMoments => 'Du havde sjove øjeblikke i år!';

  @override
  String get wrappedWeveAllBeenThere => 'Vi har alle været der!';

  @override
  String get wrappedFriend => 'Ven';

  @override
  String get wrappedYourBuddy => 'Din ven!';

  @override
  String get wrappedNotMentioned => 'Ikke nævnt';

  @override
  String get wrappedTheHardPart => 'Den svære del';

  @override
  String get wrappedPersonalGrowth => 'Personlig vækst';

  @override
  String get wrappedFunDay => 'Sjov';

  @override
  String get wrappedProductiveDay => 'Produktiv';

  @override
  String get wrappedIntenseDay => 'Intens';

  @override
  String get wrappedFunnyMomentTitle => 'Sjovt øjeblik';

  @override
  String get wrappedCringeMomentTitle => 'Pinligt øjeblik';

  @override
  String get wrappedYouTalkedAboutBadge => 'Du talte om';

  @override
  String get wrappedCompletedLabel => 'Fuldført';

  @override
  String get wrappedMyBuddiesCard => 'Mine venner';

  @override
  String get wrappedBuddiesLabel => 'VENNER';

  @override
  String get wrappedObsessionsLabelUpper => 'OBSESSIONER';

  @override
  String get wrappedStruggleLabelUpper => 'KAMP';

  @override
  String get wrappedWinLabelUpper => 'SEJR';

  @override
  String get wrappedTopPhrasesLabelUpper => 'TOP SÆTNINGER';

  @override
  String get wrappedYourHeader => 'Dine';

  @override
  String get wrappedTopDaysHeader => 'Bedste dage';

  @override
  String get wrappedYourTopDaysBadge => 'Dine bedste dage';

  @override
  String get wrappedBestHeader => 'Bedste';

  @override
  String get wrappedMomentsHeader => 'Øjeblikke';

  @override
  String get wrappedBestMomentsBadge => 'Bedste øjeblikke';

  @override
  String get wrappedBiggestHeader => 'Største';

  @override
  String get wrappedStruggleHeader => 'Kamp';

  @override
  String get wrappedWinHeader => 'Sejr';

  @override
  String get wrappedButYouPushedThroughEmoji => 'Men du klarede det 💪';

  @override
  String get wrappedYouDidItEmoji => 'Du gjorde det! 🎉';

  @override
  String get wrappedHours => 'timer';

  @override
  String get wrappedActions => 'handlinger';

  @override
  String get multipleSpeakersDetected => 'Flere talere registreret';

  @override
  String get multipleSpeakersDescription =>
      'Det ser ud til, at der er flere talere i optagelsen. Sørg for, at du er et roligt sted, og prøv igen.';

  @override
  String get invalidRecordingDetected => 'Ugyldig optagelse registreret';

  @override
  String get notEnoughSpeechDescription => 'Der er ikke registreret nok tale. Tal venligst mere og prøv igen.';

  @override
  String get speechDurationDescription => 'Sørg for, at du taler i mindst 5 sekunder og ikke mere end 90.';

  @override
  String get connectionLostDescription => 'Forbindelsen blev afbrudt. Tjek din internetforbindelse og prøv igen.';

  @override
  String get howToTakeGoodSample => 'Hvordan tager man en god prøve?';

  @override
  String get goodSampleInstructions =>
      '1. Sørg for, at du er et roligt sted.\n2. Tal tydeligt og naturligt.\n3. Sørg for, at din enhed er i sin naturlige position på din hals.\n\nNår den er oprettet, kan du altid forbedre den eller gøre det igen.';

  @override
  String get noDeviceConnectedUseMic => 'Ingen enhed tilsluttet. Telefonens mikrofon bruges.';

  @override
  String get doItAgain => 'Gør det igen';

  @override
  String get listenToSpeechProfile => 'Lyt til min stemmeprofil ➡️';

  @override
  String get recognizingOthers => 'Genkender andre 👀';

  @override
  String get keepGoingGreat => 'Bliv ved, du klarer det godt';

  @override
  String get somethingWentWrongTryAgain => 'Noget gik galt! Prøv venligst igen senere.';

  @override
  String get uploadingVoiceProfile => 'Uploader din stemmeprofil….';

  @override
  String get memorizingYourVoice => 'Husker din stemme…';

  @override
  String get personalizingExperience => 'Tilpasser din oplevelse…';

  @override
  String get keepSpeakingUntil100 => 'Bliv ved med at tale indtil du når 100%.';

  @override
  String get greatJobAlmostThere => 'Godt arbejde, du er næsten i mål';

  @override
  String get soCloseJustLittleMore => 'Så tæt på, bare lidt mere';

  @override
  String get notificationFrequency => 'Notifikationsfrekvens';

  @override
  String get controlNotificationFrequency => 'Kontroller, hvor ofte Omi sender dig proaktive notifikationer.';

  @override
  String get yourScore => 'Din score';

  @override
  String get dailyScoreBreakdown => 'Daglig score oversigt';

  @override
  String get todaysScore => 'Dagens score';

  @override
  String get tasksCompleted => 'Opgaver fuldført';

  @override
  String get completionRate => 'Fuldførelsesrate';

  @override
  String get howItWorks => 'Sådan fungerer det';

  @override
  String get dailyScoreExplanation =>
      'Din daglige score er baseret på opgavefuldførelse. Fuldfør dine opgaver for at forbedre din score!';

  @override
  String get notificationFrequencyDescription =>
      'Kontroller hvor ofte Omi sender dig proaktive notifikationer og påmindelser.';

  @override
  String get sliderOff => 'Fra';

  @override
  String get sliderMax => 'Maks.';

  @override
  String summaryGeneratedFor(String date) {
    return 'Opsummering genereret for $date';
  }

  @override
  String get failedToGenerateSummary => 'Kunne ikke generere opsummering. Sørg for at du har samtaler for den dag.';

  @override
  String get recap => 'Resumé';

  @override
  String deleteQuoted(String name) {
    return 'Slet \"$name\"';
  }

  @override
  String moveConversationsTo(int count) {
    return 'Flyt $count samtaler til:';
  }

  @override
  String get noFolder => 'Ingen mappe';

  @override
  String get removeFromAllFolders => 'Fjern fra alle mapper';

  @override
  String get searchAppsPlaceholder => 'Søg i 1500+ apps';

  @override
  String get filters => 'Filtre';

  @override
  String get frequencyOff => 'Fra';

  @override
  String get frequencyMinimal => 'Minimal';

  @override
  String get frequencyLow => 'Lav';

  @override
  String get frequencyBalanced => 'Balanceret';

  @override
  String get frequencyHigh => 'Høj';

  @override
  String get frequencyMaximum => 'Maksimal';

  @override
  String get frequencyDescOff => 'Ingen proaktive notifikationer';

  @override
  String get frequencyDescMinimal => 'Kun hastende ting, cirka 1–3 om dagen';

  @override
  String get frequencyDescLow => 'Kun vigtige ting, cirka 3–5 om dagen';

  @override
  String get frequencyDescBalanced => 'Nyttige forslag, cirka 5–8 om dagen';

  @override
  String get frequencyDescHigh => 'Flere forslag, cirka 6–9 om dagen';

  @override
  String get frequencyDescMaximum => 'Enhver nyttig forbindelse, op til 9 om dagen';

  @override
  String get clearChatQuestion => 'Ryd chat?';

  @override
  String get syncingMessages => 'Synkroniserer beskeder med serveren…';

  @override
  String get chatAppsTitle => 'Chat apps';

  @override
  String get selectApp => 'Vælg app';

  @override
  String get noChatAppsEnabled => 'Ingen chat apps aktiveret.\nTryk på \"Aktiver apps\" for at tilføje.';

  @override
  String get disable => 'Deaktiver';

  @override
  String get photoLibrary => 'Billedbibliotek';

  @override
  String get chooseFile => 'Vælg fil';

  @override
  String get connectAiAssistantsToYourData => 'Forbind AI-assistenter til dine data';

  @override
  String get oAuth => 'OAuth';

  @override
  String get trackYourGoalsOnHomepage => 'Følg dine mål på startsiden';

  @override
  String get deleteRecording => 'Slet optagelse';

  @override
  String get thisCannotBeUndone => 'Dette kan ikke fortrydes.';

  @override
  String get sdCard => 'SD-kort';

  @override
  String get fromSd => 'Fra SD';

  @override
  String get limitless => 'Ubegrænset';

  @override
  String get syncingStatus => 'Synkroniserer';

  @override
  String get failedStatus => 'Mislykket';

  @override
  String etaLabel(String time) {
    return 'Estimeret tid: $time';
  }

  @override
  String get phone => 'Telefon';

  @override
  String get cancelSync => 'Annuller synkronisering';

  @override
  String get cancelSyncMessage => 'Allerede downloadede data gemmes. Du kan genoptage senere.';

  @override
  String get syncCancelled => 'Synkronisering annulleret';

  @override
  String get deleteProcessedFiles => 'Slet behandlede filer';

  @override
  String get processedFilesDeleted => 'Behandlede filer slettet';

  @override
  String get deviceNotResponding => 'Enheden reagerer ikke. Prøv venligst igen.';

  @override
  String get sdCardProcessing => 'SD-kort behandles';

  @override
  String sdCardProcessingMessage(int count) {
    return 'Behandler $count optagelse(r). Filer fjernes fra SD-kortet bagefter.';
  }

  @override
  String get process => 'Behandl';

  @override
  String get processingFailed => 'Behandling mislykkedes';

  @override
  String get downloadingFromSdCard => 'Downloader fra SD-kort';

  @override
  String conversationsCreated(int count) {
    return '$count samtaler oprettet';
  }

  @override
  String get internetRequired => 'Internetforbindelse påkrævet';

  @override
  String get processAudio => 'Behandl lyd';

  @override
  String get start => 'Start';

  @override
  String get noRecordings => 'Ingen optagelser';

  @override
  String get audioFromOmiWillAppearHere => 'Lyd fra Omi vises her';

  @override
  String get deleteProcessed => 'Slet behandlede';

  @override
  String get tryDifferentFilter => 'Prøv et andet filter';

  @override
  String get recordings => 'Optagelser';

  @override
  String get enableRemindersAccess =>
      'Aktivér venligst påmindelsesadgang i Indstillinger for at bruge Apple Påmindelser';

  @override
  String todayAtTime(String time) {
    return 'I dag kl. $time';
  }

  @override
  String yesterdayAtTime(String time) {
    return 'I går kl. $time';
  }

  @override
  String get lessThanAMinute => 'Mindre end et minut';

  @override
  String estimatedMinutes(int count) {
    return '~$count minut(ter)';
  }

  @override
  String estimatedHours(int count) {
    return '~$count time(r)';
  }

  @override
  String estimatedTimeRemaining(String time) {
    return 'Anslået: $time tilbage';
  }

  @override
  String get summarizingConversation => 'Opsummerer samtale…\nDette kan tage et par sekunder';

  @override
  String get resummarizingConversation => 'Gen-opsummerer samtale…\nDette kan tage et par sekunder';

  @override
  String get nothingInterestingRetry => 'Intet interessant fundet,\nvil du prøve igen?';

  @override
  String get noSummaryForConversation => 'Ingen opsummering tilgængelig\nfor denne samtale.';

  @override
  String get unknownLocation => 'Ukendt placering';

  @override
  String get couldNotLoadMap => 'Kunne ikke indlæse kort';

  @override
  String get triggerConversationIntegration => 'Udløs samtale oprettet integration';

  @override
  String get webhookUrlNotSet => 'Webhook URL ikke angivet';

  @override
  String get setWebhookUrlInSettings =>
      'Angiv venligst webhook URL i udviklerindstillinger for at bruge denne funktion.';

  @override
  String get sendWebUrl => 'Send web URL';

  @override
  String get sendTranscript => 'Send transskription';

  @override
  String get sendSummary => 'Send opsummering';

  @override
  String get debugModeDetected => 'Fejlretningstilstand registreret';

  @override
  String get performanceReduced => 'Ydeevne reduceret 5-10x. Brug Release-tilstand.';

  @override
  String autoClosingInSeconds(int seconds) {
    return 'Lukker automatisk om ${seconds}s';
  }

  @override
  String get modelRequired => 'Model påkrævet';

  @override
  String get downloadWhisperModel => 'Download venligst en Whisper-model før du gemmer.';

  @override
  String get deviceNotCompatible => 'Enhed ikke kompatibel';

  @override
  String get deviceRequirements => 'Din enhed opfylder ikke kravene til lokal transskription.';

  @override
  String get willLikelyCrash => 'Aktivering vil sandsynligvis få appen til at gå ned eller fryse.';

  @override
  String get transcriptionSlowerLessAccurate => 'Transskription vil være markant langsommere og mindre præcis.';

  @override
  String get proceedAnyway => 'Fortsæt alligevel';

  @override
  String get olderDeviceDetected => 'Ældre enhed registreret';

  @override
  String get onDeviceSlower => 'Lokal transskription kan være langsommere på denne enhed.';

  @override
  String get batteryUsageHigher => 'Batteriforbrug vil være højere end cloud-transskription.';

  @override
  String get considerOmiCloud => 'Overvej at bruge Omi Cloud for bedre ydeevne.';

  @override
  String get highResourceUsage => 'Højt ressourceforbrug';

  @override
  String get onDeviceIntensive => 'Lokal transskription er beregningskrævende.';

  @override
  String get batteryDrainIncrease => 'Batteriforbrug vil stige betydeligt.';

  @override
  String get deviceMayWarmUp => 'Enheden kan blive varm ved længere brug.';

  @override
  String get speedAccuracyLower => 'Hastighed og nøjagtighed kan være lavere end cloud-modeller.';

  @override
  String get cloudProvider => 'Cloud-udbyder';

  @override
  String get viewUsage => 'Se forbrug';

  @override
  String get localProcessingInfo => 'Lyd behandles lokalt. Fungerer offline, mere privat, men bruger mere batteri.';

  @override
  String get model => 'Model';

  @override
  String get performanceWarning => 'Ydelsesadvarsel';

  @override
  String get largeModelWarning =>
      'Denne model er stor og kan få appen til at gå ned eller køre meget langsomt på mobile enheder.\n\n\"small\" eller \"base\" anbefales.';

  @override
  String get usingNativeIosSpeech => 'Bruger indbygget iOS-talegenkendelse';

  @override
  String get noModelDownloadRequired =>
      'Din enheds indbyggede talegenkendelse vil blive brugt. Ingen model-download påkrævet.';

  @override
  String get modelReady => 'Model klar';

  @override
  String get redownload => 'Download igen';

  @override
  String get doNotCloseApp => 'Luk venligst ikke appen.';

  @override
  String get downloading => 'Downloader…';

  @override
  String get downloadModel => 'Download model';

  @override
  String estimatedSize(String size) {
    return 'Anslået størrelse: ~$size MB';
  }

  @override
  String availableSpace(String space) {
    return 'Tilgængelig plads: $space';
  }

  @override
  String get notEnoughSpace => 'Advarsel: Ikke nok plads!';

  @override
  String get download => 'Download';

  @override
  String downloadError(String error) {
    return 'Downloadfejl: $error';
  }

  @override
  String get cancelled => 'Annulleret';

  @override
  String get deviceNotCompatibleTitle => 'Enhed ikke kompatibel';

  @override
  String get deviceNotMeetRequirements => 'Din enhed opfylder ikke kravene til transskription på enheden.';

  @override
  String get transcriptionSlowerOnDevice => 'Transskription på enheden kan være langsommere på denne enhed.';

  @override
  String get computationallyIntensive => 'Transskription på enheden er beregningsintensiv.';

  @override
  String get batteryDrainSignificantly => 'Batteriforbrug vil øges betydeligt.';

  @override
  String get audioProcessedLocally => 'Lyd behandles lokalt. Fungerer offline, mere privat, men bruger mere batteri.';

  @override
  String get languageLabel => 'Sprog';

  @override
  String get modelLabel => 'Model';

  @override
  String get modelTooLargeWarning =>
      'Denne model er stor og kan få appen til at gå ned eller køre meget langsomt på mobile enheder.\n\nsmall eller base anbefales.';

  @override
  String get nativeEngineNoDownload =>
      'Din enheds indbyggede talemotor vil blive brugt. Ingen model-download påkrævet.';

  @override
  String modelReadyWithName(String model) {
    return 'Model klar ($model)';
  }

  @override
  String get reDownload => 'Download igen';

  @override
  String downloadingModelProgress(String model, String received, String total) {
    return 'Downloader $model: $received / $total MB';
  }

  @override
  String preparingModel(String model) {
    return 'Forbereder $model…';
  }

  @override
  String downloadErrorWithMessage(String error) {
    return 'Downloadfejl: $error';
  }

  @override
  String estimatedSizeWithValue(String size) {
    return 'Anslået størrelse: ~$size MB';
  }

  @override
  String availableSpaceWithValue(String space) {
    return 'Tilgængelig plads: $space';
  }

  @override
  String get omiTranscriptionOptimized =>
      'Omis live-transskription er lavet til samtaler i realtid og viser, hvem der sagde hvad.';

  @override
  String get reset => 'Nulstil';

  @override
  String get useTemplateFrom => 'Brug skabelon fra';

  @override
  String get selectProviderTemplate => 'Vælg en udbyders skabelon…';

  @override
  String get quicklyPopulateResponse => 'Udfyld hurtigt med en kendt udbyders svarformat';

  @override
  String get quicklyPopulateRequest => 'Udfyld hurtigt med en kendt udbyders anmodningsformat';

  @override
  String get invalidJsonError => 'Ugyldig JSON';

  @override
  String downloadModelWithName(String model) {
    return 'Download model ($model)';
  }

  @override
  String modelNameWithFile(String model) {
    return 'Model: $model';
  }

  @override
  String get device => 'Enhed';

  @override
  String get chatAssistantsTitle => 'Chat-assistenter';

  @override
  String get permissionReadConversations => 'Læs samtaler';

  @override
  String get permissionReadMemories => 'Læs minder';

  @override
  String get permissionReadTasks => 'Læs opgaver';

  @override
  String get permissionCreateConversations => 'Opret samtaler';

  @override
  String get permissionCreateMemories => 'Opret minder';

  @override
  String get permissionTypeAccess => 'Adgang';

  @override
  String get permissionTypeCreate => 'Opret';

  @override
  String get permissionTypeTrigger => 'Udløser';

  @override
  String get permissionDescReadConversations => 'Denne app kan få adgang til dine samtaler.';

  @override
  String get permissionDescReadMemories => 'Denne app kan få adgang til dine minder.';

  @override
  String get permissionDescReadTasks => 'Denne app kan få adgang til dine opgaver.';

  @override
  String get permissionDescCreateConversations => 'Denne app kan oprette nye samtaler.';

  @override
  String get permissionDescCreateMemories => 'Denne app kan oprette nye minder.';

  @override
  String get realtimeListening => 'Realtidslytning';

  @override
  String get setupCompleted => 'Fuldført';

  @override
  String get pleaseSelectRating => 'Vælg venligst en bedømmelse';

  @override
  String get writeReviewOptional => 'Skriv en anmeldelse (valgfrit)';

  @override
  String get setupQuestionsIntro => 'Lad os lære dig lidt bedre at kende';

  @override
  String get setupQuestionProfession => 'Hvad er dit erhverv?';

  @override
  String get setupQuestionUsage => 'Hvor vil du bruge Omi?';

  @override
  String get setupQuestionAge => 'Hvad er din alder?';

  @override
  String get setupAnswerAllQuestions => 'Besvar venligst alle spørgsmål';

  @override
  String get setupSkipHelp => 'Spring over for nu';

  @override
  String get professionEntrepreneur => 'Iværksætter';

  @override
  String get professionSoftwareEngineer => 'Softwareingeniør';

  @override
  String get professionProductManager => 'Produktchef';

  @override
  String get professionExecutive => 'Direktør';

  @override
  String get professionSales => 'Salg';

  @override
  String get professionStudent => 'Studerende';

  @override
  String get usageAtWork => 'På arbejde';

  @override
  String get usageIrlEvents => 'IRL-begivenheder';

  @override
  String get usageOnline => 'Online';

  @override
  String get usageSocialSettings => 'Sociale sammenhænge';

  @override
  String get usageEverywhere => 'Overalt';

  @override
  String get customBackendUrlTitle => 'Tilpasset backend-URL';

  @override
  String get backendUrlLabel => 'Backend-URL';

  @override
  String get saveUrlButton => 'Gem URL';

  @override
  String get enterBackendUrlError => 'Indtast venligst backend-URL';

  @override
  String get urlMustEndWithSlashError => 'URL skal ende med \"/\"';

  @override
  String get invalidUrlError => 'Indtast venligst en gyldig URL';

  @override
  String get backendUrlSavedSuccess => 'Backend-URL gemt!';

  @override
  String get signInTitle => 'Log ind';

  @override
  String get signInButton => 'Log ind';

  @override
  String get enterEmailError => 'Indtast venligst din e-mail';

  @override
  String get invalidEmailError => 'Indtast venligst en gyldig e-mail';

  @override
  String get enterPasswordError => 'Indtast venligst din adgangskode';

  @override
  String get passwordMinLengthError => 'Adgangskoden skal være mindst 8 tegn';

  @override
  String get signInSuccess => 'Login lykkedes!';

  @override
  String get alreadyHaveAccountLogin => 'Har du allerede en konto? Log ind';

  @override
  String get emailLabel => 'E-mail';

  @override
  String get passwordLabel => 'Adgangskode';

  @override
  String get createAccountTitle => 'Opret konto';

  @override
  String get nameLabel => 'Navn';

  @override
  String get repeatPasswordLabel => 'Gentag adgangskode';

  @override
  String get signUpButton => 'Tilmeld dig';

  @override
  String get enterNameError => 'Indtast venligst dit navn';

  @override
  String get passwordsDoNotMatch => 'Adgangskoderne stemmer ikke overens';

  @override
  String get signUpSuccess => 'Tilmelding gennemført!';

  @override
  String get loadingKnowledgeGraph => 'Indlæser vidensgraf…';

  @override
  String get noKnowledgeGraphYet => 'Ingen vidensgraf endnu';

  @override
  String get buildingKnowledgeGraphFromMemories => 'Opbygger vidensgraf fra minder…';

  @override
  String get knowledgeGraphWillBuildAutomatically =>
      'Din vidensgraf vil blive opbygget automatisk, når du opretter nye minder.';

  @override
  String get buildGraphButton => 'Opbyg graf';

  @override
  String get checkOutMyMemoryGraph => 'Se min hukommelsesgraf!';

  @override
  String get getButton => 'Hent';

  @override
  String openingApp(String appName) {
    return 'Åbner $appName…';
  }

  @override
  String get writeSomething => 'Skriv noget';

  @override
  String get submitReply => 'Send svar';

  @override
  String get editYourReply => 'Rediger dit svar';

  @override
  String get replyToReview => 'Svar på anmeldelse';

  @override
  String get rateAndReviewThisApp => 'Bedøm og anmeld denne app';

  @override
  String get noChangesInReview => 'Ingen ændringer i anmeldelsen at opdatere.';

  @override
  String get cantRateWithoutInternet => 'Kan ikke bedømme app uden internetforbindelse.';

  @override
  String get appAnalytics => 'App-analyse';

  @override
  String get learnMoreLink => 'lær mere';

  @override
  String get moneyEarned => 'Penge tjent';

  @override
  String get writeYourReply => 'Skriv dit svar…';

  @override
  String get replySentSuccessfully => 'Svar sendt';

  @override
  String failedToSendReply(String error) {
    return 'Kunne ikke sende svar: $error';
  }

  @override
  String get send => 'Send';

  @override
  String starFilter(int count) {
    return '$count stjerne';
  }

  @override
  String get noReviewsFound => 'Ingen anmeldelser fundet';

  @override
  String get editReply => 'Rediger svar';

  @override
  String get reply => 'Svar';

  @override
  String starFilterLabel(int count) {
    return '$count stjerne';
  }

  @override
  String get sharePublicLink => 'Del offentligt link';

  @override
  String get connectedKnowledgeData => 'Tilsluttede vidensdata';

  @override
  String get enterName => 'Indtast navn';

  @override
  String get goal => 'MÅL';

  @override
  String get tapToTrackThisGoal => 'Tryk for at spore dette mål';

  @override
  String get tapToSetAGoal => 'Tryk for at sætte et mål';

  @override
  String get processedConversations => 'Behandlede samtaler';

  @override
  String get updatedConversations => 'Opdaterede samtaler';

  @override
  String get newConversations => 'Nye samtaler';

  @override
  String get summaryTemplate => 'Resuméskabelon';

  @override
  String get suggestedTemplates => 'Foreslåede skabeloner';

  @override
  String get otherTemplates => 'Andre skabeloner';

  @override
  String get availableTemplates => 'Tilgængelige skabeloner';

  @override
  String get getCreative => 'Vær kreativ';

  @override
  String get defaultLabel => 'Standard';

  @override
  String get lastUsedLabel => 'Sidst brugt';

  @override
  String get setDefaultApp => 'Angiv standardapp';

  @override
  String setDefaultAppContent(String appName) {
    return 'Angiv $appName som din standardapp til resuméer?\n\nDenne app vil automatisk blive brugt til alle fremtidige samtaleresuméer.';
  }

  @override
  String get setDefaultButton => 'Angiv standard';

  @override
  String setAsDefaultSuccess(String appName) {
    return '$appName angivet som standardapp til resuméer';
  }

  @override
  String get createCustomTemplate => 'Opret brugerdefineret skabelon';

  @override
  String get allTemplates => 'Alle skabeloner';

  @override
  String failedToInstallApp(String appName) {
    return 'Kunne ikke installere $appName. Prøv igen.';
  }

  @override
  String errorInstallingApp(String appName, String error) {
    return 'Fejl ved installation af $appName: $error';
  }

  @override
  String tagSpeaker(int speakerId) {
    return 'Markér taler $speakerId';
  }

  @override
  String get personNameAlreadyExists => 'Dette navn findes allerede';

  @override
  String get selectYouFromList => 'Vælg dig selv fra listen';

  @override
  String get enterPersonsName => 'Indtast personens navn';

  @override
  String get addPerson => 'Tilføj person';

  @override
  String tagOtherSegmentsFromSpeaker(int selected, int total) {
    return 'Markér andre segmenter fra denne taler ($selected/$total)';
  }

  @override
  String get tagOtherSegments => 'Markér andre segmenter';

  @override
  String get managePeople => 'Administrer personer';

  @override
  String get shareViaSms => 'Del via SMS';

  @override
  String get selectContactsToShareSummary => 'Vælg kontakter til at dele dit samtaleresumé';

  @override
  String get searchContactsHint => 'Søg kontakter';

  @override
  String contactsSelectedCount(int count) {
    return '$count valgt';
  }

  @override
  String get clearAllSelection => 'Ryd alt';

  @override
  String get selectContactsToShare => 'Vælg kontakter at dele med';

  @override
  String shareWithContactCount(int count) {
    return 'Del med $count kontakt';
  }

  @override
  String shareWithContactsCount(int count) {
    return 'Del med $count kontakter';
  }

  @override
  String get contactsPermissionRequired => 'Kontakttilladelse påkrævet';

  @override
  String get contactsPermissionRequiredForSms => 'Kontakttilladelse er påkrævet for at dele via SMS';

  @override
  String get grantContactsPermissionForSms => 'Giv venligst kontakttilladelse for at dele via SMS';

  @override
  String get noContactsWithPhoneNumbers => 'Ingen kontakter med telefonnumre fundet';

  @override
  String get noContactsMatchSearch => 'Ingen kontakter matcher din søgning';

  @override
  String get failedToLoadContacts => 'Kunne ikke indlæse kontakter';

  @override
  String get failedToPrepareConversationForSharing => 'Kunne ikke forberede samtalen til deling. Prøv venligst igen.';

  @override
  String get couldNotOpenSmsApp => 'Kunne ikke åbne SMS-appen. Prøv venligst igen.';

  @override
  String heresWhatWeDiscussed(String link) {
    return 'Her er hvad vi lige har diskuteret: $link';
  }

  @override
  String itemCopiedToClipboard(String item) {
    return '$item kopieret til udklipsholder';
  }

  @override
  String connectingToDeviceName(String deviceName) {
    return 'Forbinder til $deviceName';
  }

  @override
  String connectToDeviceName(String deviceName) {
    return 'Forbind til $deviceName';
  }

  @override
  String get recordingDetails => 'Optagelsesdetaljer';

  @override
  String get storageLocationSdCard => 'SD-kort';

  @override
  String get storageLocationLimitlessPendant => 'Limitless Pendant';

  @override
  String get storageLocationPhone => 'Telefon';

  @override
  String get storageLocationPhoneMemory => 'Telefonhukommelse';

  @override
  String storedOnDevice(String deviceName) {
    return 'Gemt på $deviceName';
  }

  @override
  String get transferring => 'Overfører…';

  @override
  String get transferRequired => 'Overførsel påkrævet';

  @override
  String get downloadingAudioFromSdCard => 'Downloader lyd fra SD-kort';

  @override
  String get transferRequiredDescription => 'Overfør optagelser fra din enhed til din telefon';

  @override
  String get cancelTransfer => 'Annuller overførsel';

  @override
  String get transferToPhone => 'Overfør til telefon';

  @override
  String get privateAndSecureOnDevice => 'Gemt på denne telefon';

  @override
  String get recordingInfo => 'Optagelsesinfo';

  @override
  String get transferInProgress => 'Overførsel i gang';

  @override
  String get shareRecording => 'Del optagelse';

  @override
  String get deleteRecordingConfirmation => 'Dette kan ikke fortrydes.';

  @override
  String get recordingIdLabel => 'Optagelses-ID';

  @override
  String get dateTimeLabel => 'Dato og tid';

  @override
  String get durationLabel => 'Varighed';

  @override
  String get audioFormatLabel => 'Lydformat';

  @override
  String get storageLocationLabel => 'Lagerplacering';

  @override
  String get estimatedSizeLabel => 'Estimeret størrelse';

  @override
  String get deviceModelLabel => 'Enhedsmodel';

  @override
  String get deviceIdLabel => 'Enheds-ID';

  @override
  String get statusLabel => 'Status';

  @override
  String get statusProcessed => 'Behandlet';

  @override
  String get statusUnprocessed => 'Ubehandlet';

  @override
  String get transferCompleteMessage => 'Overførsel fuldført! Du kan nu afspille denne optagelse.';

  @override
  String transferFailedMessage(String error) {
    return 'Overførsel mislykkedes: $error';
  }

  @override
  String get transferCancelled => 'Overførsel annulleret';

  @override
  String get bluetoothSyncEnabled => 'Bluetooth-synkronisering aktiveret';

  @override
  String get bluetooth => 'Bluetooth';

  @override
  String get bleSpeed => 'BLE-hastighed';

  @override
  String get bluetoothMethodDescription =>
      'Bruger standard Bluetooth Low Energy forbindelse. Langsommere men påvirker ikke din WiFi-forbindelse.';

  @override
  String get selected => 'Valgt';

  @override
  String get selectOption => 'Vælg';

  @override
  String get lowBatteryAlertTitle => 'Advarsel om lavt batteri';

  @override
  String lowBatteryAlertBody(int level) {
    return 'Dit batteri er på $level%. Tid til at lade op! 🔋';
  }

  @override
  String get batteryFullyChargedTitle => 'Omi er fuldt opladet';

  @override
  String get batteryFullyChargedBody => 'Din Omi-enhed er fuldt opladet. Du kan frakoble den nu!';

  @override
  String get deviceDisconnectedNotificationTitle => 'Din Omi-enhed er afbrudt';

  @override
  String get deviceDisconnectedNotificationBody => 'Tilslut venligst igen for at fortsætte med at bruge din Omi.';

  @override
  String get firmwareUpdateAvailable => 'Firmwareopdatering tilgængelig';

  @override
  String firmwareUpdateAvailableDescription(String version) {
    return 'En ny firmwareopdatering ($version) er tilgængelig til din Omi-enhed. Vil du opdatere nu?';
  }

  @override
  String get later => 'Senere';

  @override
  String get appDeletedSuccessfully => 'App slettet med succes';

  @override
  String get appDeleteFailed => 'Kunne ikke slette app. Prøv venligst igen senere.';

  @override
  String get appVisibilityChangedSuccessfully =>
      'App-synlighed ændret med succes. Det kan tage et par minutter at træde i kraft.';

  @override
  String get errorActivatingAppIntegration =>
      'Fejl ved aktivering af app. Hvis det er en integrationsapp, skal du sikre dig, at opsætningen er fuldført.';

  @override
  String get errorUpdatingAppStatus => 'Der opstod en fejl under opdatering af app-status.';

  @override
  String get calculatingETA => 'Beregner estimeret tid';

  @override
  String aboutMinutesRemaining(int minutes) {
    return 'Ca. $minutes minutter tilbage';
  }

  @override
  String get aboutAMinuteRemaining => 'Ca. et minut tilbage';

  @override
  String get almostDone => 'Næsten færdig';

  @override
  String get omiSays => 'Omi siger';

  @override
  String get analyzingYourData => 'Analyserer dine data';

  @override
  String migratingToProtection(String level) {
    return 'Migrerer til $level-beskyttelse…';
  }

  @override
  String get noDataToMigrateFinalizing => 'Ingen data at migrere, færdiggør';

  @override
  String migratingItemsProgress(String itemType, int percentage) {
    return 'Migrerer $itemType… $percentage%';
  }

  @override
  String get allObjectsMigratedFinalizing => 'Alle objekter migreret, færdiggør';

  @override
  String get migrationErrorOccurred => 'Der opstod en fejl under migreringen';

  @override
  String get migrationComplete => 'Migrering fuldført';

  @override
  String dataProtectedWithSettings(String level) {
    return 'Dine data er nu beskyttet med de nye $level-indstillinger.';
  }

  @override
  String get chatsLowercase => 'samtaler';

  @override
  String get dataLowercase => 'data';

  @override
  String get fallNotificationTitle => 'Fald registreret';

  @override
  String get fallNotificationBody => 'Et fald er blevet registreret. Er du okay?';

  @override
  String get importantConversationTitle => 'Vigtig samtale';

  @override
  String get importantConversationBody => 'Du har lige haft en vigtig samtale. Tryk for at dele resuméet med andre.';

  @override
  String get templateName => 'Skabelonnavn';

  @override
  String get templateNameHint => 'f.eks. Mødeopgave-ekstraktor';

  @override
  String get nameMustBeAtLeast3Characters => 'Navnet skal være mindst 3 tegn';

  @override
  String get conversationPromptHint => 'f.eks. Udtræk opgaver, beslutninger og vigtige pointer fra samtalen.';

  @override
  String get pleaseEnterAppPrompt => 'Indtast venligst en prompt til din app';

  @override
  String get promptMustBeAtLeast10Characters => 'Prompten skal være mindst 10 tegn';

  @override
  String get anyoneCanDiscoverTemplate => 'Alle kan finde din skabelon';

  @override
  String get onlyYouCanUseTemplate => 'Kun du kan bruge denne skabelon';

  @override
  String get generatingDescription => 'Genererer beskrivelse…';

  @override
  String get creatingAppIcon => 'Opretter app-ikon…';

  @override
  String get installingApp => 'Installerer app…';

  @override
  String get appCreatedAndInstalled => 'App oprettet og installeret!';

  @override
  String get appCreatedSuccessfully => 'App oprettet!';

  @override
  String get failedToCreateApp => 'Kunne ikke oprette app. Prøv venligst igen.';

  @override
  String get addAppSelectCoreCapability => 'Vælg endnu en kernefunktion til din app';

  @override
  String get addAppSelectPaymentPlan => 'Vælg en betalingsplan og indtast en pris for din app';

  @override
  String get addAppSelectCapability => 'Vælg mindst én funktion til din app';

  @override
  String get addAppSelectLogo => 'Vælg et logo til din app';

  @override
  String get addAppEnterChatPrompt => 'Indtast en chatprompt til din app';

  @override
  String get addAppEnterConversationPrompt => 'Indtast en samtaleprompt til din app';

  @override
  String get addAppSelectTriggerEvent => 'Vælg en udløserhændelse til din app';

  @override
  String get addAppEnterWebhookUrl => 'Indtast en webhook-URL til din app';

  @override
  String get addAppSelectCategory => 'Vælg en kategori til din app';

  @override
  String get addAppFillRequiredFields => 'Udfyld alle påkrævede felter korrekt';

  @override
  String get addAppUpdatedSuccess => 'App opdateret succesfuldt 🚀';

  @override
  String get addAppUpdateFailed => 'Opdatering mislykkedes. Prøv igen senere';

  @override
  String get addAppSubmittedSuccess => 'App indsendt succesfuldt 🚀';

  @override
  String addAppErrorOpeningFilePicker(String message) {
    return 'Fejl ved åbning af filvælger: $message';
  }

  @override
  String addAppErrorSelectingImage(String error) {
    return 'Fejl ved valg af billede: $error';
  }

  @override
  String get addAppPhotosPermissionDenied => 'Fototilladelse nægtet. Tillad adgang til fotos';

  @override
  String get addAppErrorSelectingImageRetry => 'Fejl ved valg af billede. Prøv igen.';

  @override
  String addAppErrorSelectingThumbnail(String error) {
    return 'Fejl ved valg af miniature: $error';
  }

  @override
  String get addAppErrorSelectingThumbnailRetry => 'Fejl ved valg af miniature. Prøv igen.';

  @override
  String get addAppCapabilityConflictWithPersona => 'Andre funktioner kan ikke vælges med Persona';

  @override
  String get addAppPersonaConflictWithCapabilities => 'Persona kan ikke vælges med andre funktioner';

  @override
  String get paymentFailedToFetchCountries => 'Kunne ikke hente understøttede lande. Prøv igen senere.';

  @override
  String get paymentFailedToSetDefault => 'Kunne ikke indstille standardbetalingsmetode. Prøv igen senere.';

  @override
  String get paymentFailedToSavePaypal => 'Kunne ikke gemme PayPal-oplysninger. Prøv igen senere.';

  @override
  String get paypalEmailHint => 'PayPal e-mail';

  @override
  String get paypalMeLinkHint => 'PayPal.me-link';

  @override
  String get paymentMethodStripe => 'Stripe';

  @override
  String get paymentMethodPayPal => 'PayPal';

  @override
  String get paymentStatusActive => 'Aktiv';

  @override
  String get paymentStatusConnected => 'Tilsluttet';

  @override
  String get paymentStatusNotConnected => 'Ikke tilsluttet';

  @override
  String get paymentAppCost => 'App-pris';

  @override
  String get paymentEnterValidAmount => 'Indtast et gyldigt beløb';

  @override
  String get paymentEnterAmountGreaterThanZero => 'Indtast et beløb større end 0';

  @override
  String get paymentPlan => 'Betalingsplan';

  @override
  String get paymentNoneSelected => 'Ingen valgt';

  @override
  String get aiGenPleaseEnterDescription => 'Indtast venligst en beskrivelse af din app';

  @override
  String get aiGenCreatingAppIcon => 'Opretter app-ikon…';

  @override
  String aiGenErrorOccurredWithDetails(String message) {
    return 'Der opstod en fejl: $message';
  }

  @override
  String get aiGenAppCreatedSuccessfully => 'App oprettet!';

  @override
  String get aiGenFailedToCreateApp => 'Kunne ikke oprette app';

  @override
  String get aiGenErrorWhileCreatingApp => 'Der opstod en fejl under oprettelse af appen';

  @override
  String get aiGenFailedToGenerateApp => 'Kunne ikke generere app. Prøv venligst igen.';

  @override
  String get aiGenFailedToRegenerateIcon => 'Kunne ikke genskabe ikonet';

  @override
  String get aiGenPleaseGenerateAppFirst => 'Generer venligst en app først';

  @override
  String get nextButton => 'Næste';

  @override
  String get connectOmiDevice => 'Forbind Omi-enhed';

  @override
  String planSwitchingDescriptionWithTitle(String title) {
    return 'Du skifter dit Unlimited-abonnement til $title.';
  }

  @override
  String get planUpgradeScheduledMessage =>
      'Din planopgradering er planlagt og træder i kraft ved udgangen af din nuværende faktureringsperiode.';

  @override
  String get couldNotSchedulePlanChange => 'Kunne ikke planlægge abonnementsændring. Prøv venligst igen.';

  @override
  String get subscriptionReactivatedDefault =>
      'Dit abonnement er blevet genaktiveret! Ingen opkrævning nu - du faktureres ved udgangen af din nuværende periode.';

  @override
  String get subscriptionSuccessfulCharged => 'Abonnement opkrævet! Tak for din støtte.';

  @override
  String get couldNotProcessSubscription => 'Kunne ikke behandle abonnement. Prøv venligst igen.';

  @override
  String get couldNotLaunchUpgradePage => 'Kunne ikke åbne opgraderingssiden. Prøv venligst igen.';

  @override
  String get transcriptionJsonPlaceholder => 'Transskription JSON';

  @override
  String get transcriptionSourceOmi => 'Kilde: Omi';

  @override
  String get pricePlaceholder => 'Pris';

  @override
  String importErrorOpeningFilePicker(String message) {
    return 'Fejl ved åbning af filvælger: $message';
  }

  @override
  String importErrorGeneric(String error) {
    return 'Fejl: $error';
  }

  @override
  String get mergeConversationsSuccessTitle => 'Samtaler flettet succesfuldt';

  @override
  String mergeConversationsSuccessBody(int count) {
    return '$count samtaler er blevet flettet';
  }

  @override
  String get actionItemReminderTitle => 'Omi-påmindelse';

  @override
  String deviceDisconnectedTitle(String deviceName) {
    return '$deviceName frakoblet';
  }

  @override
  String deviceDisconnectedBody(String deviceName) {
    return 'Tilslut venligst igen for at fortsætte med at bruge din $deviceName.';
  }

  @override
  String get onboardingSignIn => 'Log ind';

  @override
  String get onboardingYourName => 'Dit navn';

  @override
  String get onboardingLanguage => 'Sprog';

  @override
  String get onboardingPermissions => 'Tilladelser';

  @override
  String get onboardingComplete => 'Færdig';

  @override
  String get onboardingWelcomeToOmi => 'Velkommen til Omi';

  @override
  String get onboardingTellUsAboutYourself => 'Fortæl os om dig selv';

  @override
  String get onboardingYoureAllSet => 'Du er klar';

  @override
  String get searchTranscriptOrSummary => 'Søg i transskription eller resumé';

  @override
  String get appNotAvailable => 'Ups! Det ser ud til, at den app, du leder efter, ikke er tilgængelig.';

  @override
  String get failedToConnectTodoist => 'Kunne ikke oprette forbindelse til Todoist';

  @override
  String get failedToConnectAsana => 'Kunne ikke oprette forbindelse til Asana';

  @override
  String get failedToConnectGoogleTasks => 'Kunne ikke oprette forbindelse til Google Tasks';

  @override
  String get failedToConnectClickUp => 'Kunne ikke oprette forbindelse til ClickUp';

  @override
  String failedToConnectServiceWithError(String serviceName, String error) {
    return 'Kunne ikke oprette forbindelse til $serviceName: $error';
  }

  @override
  String get successfullyConnectedTodoist => 'Forbundet til Todoist!';

  @override
  String get failedToConnectTodoistRetry => 'Kunne ikke oprette forbindelse til Todoist. Prøv venligst igen.';

  @override
  String get successfullyConnectedAsana => 'Forbundet til Asana!';

  @override
  String get failedToConnectAsanaRetry => 'Kunne ikke oprette forbindelse til Asana. Prøv venligst igen.';

  @override
  String get successfullyConnectedGoogleTasks => 'Forbundet til Google Tasks!';

  @override
  String get failedToConnectGoogleTasksRetry => 'Kunne ikke oprette forbindelse til Google Tasks. Prøv venligst igen.';

  @override
  String get successfullyConnectedClickUp => 'Forbundet til ClickUp!';

  @override
  String get failedToConnectClickUpRetry => 'Kunne ikke oprette forbindelse til ClickUp. Prøv venligst igen.';

  @override
  String get successfullyConnectedNotion => 'Forbundet til Notion!';

  @override
  String get failedToRefreshNotionStatus => 'Kunne ikke opdatere Notion-forbindelsesstatus.';

  @override
  String get successfullyConnectedGoogle => 'Forbundet til Google!';

  @override
  String get failedToRefreshGoogleStatus => 'Kunne ikke opdatere Google-forbindelsesstatus.';

  @override
  String get successfullyConnectedWhoop => 'Forbundet til Whoop!';

  @override
  String get failedToRefreshWhoopStatus => 'Kunne ikke opdatere Whoop-forbindelsesstatus.';

  @override
  String get successfullyConnectedGitHub => 'Forbundet til GitHub!';

  @override
  String get failedToRefreshGitHubStatus => 'Kunne ikke opdatere GitHub-forbindelsesstatus.';

  @override
  String get authFailedToSignInWithGoogle => 'Kunne ikke logge ind med Google, prøv venligst igen.';

  @override
  String get authenticationFailed => 'Godkendelse mislykkedes. Prøv venligst igen.';

  @override
  String get authFailedToSignInWithApple => 'Kunne ikke logge ind med Apple, prøv venligst igen.';

  @override
  String get authAppleSignInFailedUseGoogle => 'Log ind med Apple virkede ikke. Prøv igen, eller fortsæt med Google.';

  @override
  String get authFailedToRetrieveToken => 'Kunne ikke hente Firebase-token, prøv venligst igen.';

  @override
  String get authUnexpectedErrorFirebase => 'Uventet fejl under login, Firebase-fejl, prøv venligst igen.';

  @override
  String get authUnexpectedError => 'Uventet fejl under login, prøv venligst igen';

  @override
  String get accountSignInMethods => 'Loginmetoder';

  @override
  String get accountAddSignInMethod => 'Tilføj loginmetode';

  @override
  String get accountAddSignInMethodDetails =>
      'Tilføj en måde at logge ind på denne Omi-konto. Dit abonnement, dine optagelser og dine integrationer bliver på denne konto.';

  @override
  String get accountSignInConflictTitle => 'Denne loginmetode er knyttet til en anden konto';

  @override
  String get accountSignInConflictDetails =>
      'Du er stadig logget ind på denne konto. Hver Omi-konto beholder sit abonnement, sine optagelser og sine integrationer.';

  @override
  String get accountSignInMethodAdded => 'Loginmetode tilføjet';

  @override
  String get authFailedToLinkGoogle => 'Kunne ikke forbinde med Google, prøv venligst igen.';

  @override
  String get authFailedToLinkApple => 'Kunne ikke forbinde med Apple, prøv venligst igen.';

  @override
  String get onboardingBluetoothRequired =>
      'Bluetooth-tilladelse er påkrævet for at oprette forbindelse til din enhed.';

  @override
  String get onboardingBluetoothDeniedSystemPrefs =>
      'Bluetooth-tilladelse afvist. Giv venligst tilladelse i Systemindstillinger.';

  @override
  String onboardingBluetoothStatusCheckPrefs(String status) {
    return 'Bluetooth-tilladelsestatus: $status. Tjek venligst Systemindstillinger.';
  }

  @override
  String onboardingFailedCheckBluetooth(String error) {
    return 'Kunne ikke kontrollere Bluetooth-tilladelse: $error';
  }

  @override
  String get onboardingNotificationDeniedSystemPrefs =>
      'Notifikationstilladelse afvist. Giv venligst tilladelse i Systemindstillinger.';

  @override
  String get onboardingNotificationDeniedNotifications =>
      'Notifikationstilladelse afvist. Giv venligst tilladelse i Systemindstillinger > Notifikationer.';

  @override
  String onboardingNotificationStatusCheckPrefs(String status) {
    return 'Notifikationstilladelsestatus: $status. Tjek venligst Systemindstillinger.';
  }

  @override
  String onboardingFailedCheckNotification(String error) {
    return 'Kunne ikke kontrollere notifikationstilladelse: $error';
  }

  @override
  String get onboardingLocationGrantInSettings =>
      'Giv venligst placeringstilladelse i Indstillinger > Privatliv og sikkerhed > Placeringstjenester';

  @override
  String get onboardingMicrophoneRequired => 'Mikrofontilladelse er påkrævet for optagelse.';

  @override
  String get onboardingMicrophoneDenied =>
      'Mikrofontilladelse afvist. Giv venligst tilladelse i Systemindstillinger > Privatliv og sikkerhed > Mikrofon.';

  @override
  String onboardingMicrophoneStatusCheckPrefs(String status) {
    return 'Mikrofontilladelsestatus: $status. Tjek venligst Systemindstillinger.';
  }

  @override
  String onboardingFailedCheckMicrophone(String error) {
    return 'Kunne ikke kontrollere mikrofontilladelse: $error';
  }

  @override
  String get onboardingScreenCaptureRequired => 'Skærmoptagelsestilladelse er påkrævet for systemlydoptagelse.';

  @override
  String get onboardingScreenCaptureDenied =>
      'Skærmoptagelsestilladelse afvist. Giv venligst tilladelse i Systemindstillinger > Privatliv og sikkerhed > Skærmoptagelse.';

  @override
  String onboardingScreenCaptureStatusCheckPrefs(String status) {
    return 'Skærmoptagelsestilladelsestatus: $status. Tjek venligst Systemindstillinger.';
  }

  @override
  String onboardingFailedCheckScreenCapture(String error) {
    return 'Kunne ikke kontrollere skærmoptagelsestilladelse: $error';
  }

  @override
  String get onboardingAccessibilityRequired => 'Tilgængelighedstilladelse er påkrævet for at registrere browsermøder.';

  @override
  String onboardingAccessibilityStatusCheckPrefs(String status) {
    return 'Tilgængelighedstilladelsestatus: $status. Tjek venligst Systemindstillinger.';
  }

  @override
  String onboardingFailedCheckAccessibility(String error) {
    return 'Kunne ikke kontrollere tilgængelighedstilladelse: $error';
  }

  @override
  String get msgCameraNotAvailable => 'Kameraoptagelse er ikke tilgængelig på denne platform';

  @override
  String get msgCameraPermissionDenied => 'Kameratilladelse nægtet. Tillad venligst adgang til kameraet';

  @override
  String msgCameraAccessError(String error) {
    return 'Fejl ved adgang til kamera: $error';
  }

  @override
  String get msgPhotoError => 'Fejl ved at tage foto. Prøv venligst igen.';

  @override
  String get msgMaxImagesLimit => 'Du kan kun vælge op til 4 billeder';

  @override
  String msgFilePickerError(String error) {
    return 'Fejl ved åbning af filvælger: $error';
  }

  @override
  String msgSelectImagesError(String error) {
    return 'Fejl ved valg af billeder: $error';
  }

  @override
  String get msgPhotosPermissionDenied =>
      'Fototilladelse nægtet. Tillad venligst adgang til fotos for at vælge billeder';

  @override
  String get msgSelectImagesGenericError => 'Fejl ved valg af billeder. Prøv venligst igen.';

  @override
  String get msgMaxFilesLimit => 'Du kan kun vælge op til 4 filer';

  @override
  String msgSelectFilesError(String error) {
    return 'Fejl ved valg af filer: $error';
  }

  @override
  String get msgSelectFilesGenericError => 'Fejl ved valg af filer. Prøv venligst igen.';

  @override
  String get msgUploadFileFailed => 'Kunne ikke uploade fil, prøv venligst igen senere';

  @override
  String get msgReadingMemories => 'Læser dine minder…';

  @override
  String get msgLearningMemories => 'Lærer fra dine minder…';

  @override
  String get msgUploadAttachedFileFailed => 'Kunne ikke uploade den vedhæftede fil.';

  @override
  String captureRecordingError(String error) {
    return 'Der opstod en fejl under optagelsen: $error';
  }

  @override
  String captureRecordingStoppedDisplayIssue(String reason) {
    return 'Optagelse stoppet: $reason. Du skal muligvis tilslutte eksterne skærme igen eller genstarte optagelsen.';
  }

  @override
  String get captureMicrophonePermissionRequired => 'Mikrofontilladelse påkrævet';

  @override
  String get captureMicrophonePermissionInSystemPreferences => 'Giv mikrofontilladelse i Systemindstillinger';

  @override
  String get captureScreenRecordingPermissionRequired => 'Skærmoptagelsestilladelse påkrævet';

  @override
  String get captureDisplayDetectionFailed => 'Skærmregistrering mislykkedes. Optagelse stoppet.';

  @override
  String get devModeInvalidAudioBytesWebhookUrl => 'Ugyldig webhook-URL til lydbytes';

  @override
  String get devModeInvalidRealtimeTranscriptWebhookUrl => 'Ugyldig webhook-URL til realtidstransskription';

  @override
  String get devModeInvalidConversationCreatedWebhookUrl => 'Ugyldig webhook-URL til oprettet samtale';

  @override
  String get devModeInvalidDaySummaryWebhookUrl => 'Ugyldig webhook-URL til daglig opsummering';

  @override
  String get devModeSettingsSaved => 'Indstillinger gemt!';

  @override
  String get voiceFailedToTranscribe => 'Kunne ikke transskribere lyd';

  @override
  String get pdfTranscriptExport => 'Eksport af transskription';

  @override
  String get pdfConversationExport => 'Eksport af samtale';

  @override
  String pdfTitleLabel(String title) {
    return 'Titel: $title';
  }

  @override
  String get conversationNewIndicator => 'Ny';

  @override
  String conversationPhotosCount(int count) {
    return '$count fotos';
  }

  @override
  String get mergingStatus => 'Fletter…';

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
    return '$count time';
  }

  @override
  String timeHoursPlural(int count) {
    return '$count timer';
  }

  @override
  String timeHoursAndMins(int hours, int mins) {
    return '$hours timer $mins min';
  }

  @override
  String timeDaySingular(int count) {
    return '$count dag';
  }

  @override
  String timeDaysPlural(int count) {
    return '$count dage';
  }

  @override
  String timeDaysAndHours(int days, int hours) {
    return '$days dage $hours timer';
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
    return '${count}t';
  }

  @override
  String timeCompactHoursAndMins(int hours, int mins) {
    return '${hours}t ${mins}m';
  }

  @override
  String get moveToFolder => 'Flyt til mappe';

  @override
  String get noFoldersAvailable => 'Ingen mapper tilgængelige';

  @override
  String get newFolder => 'Ny mappe';

  @override
  String get color => 'Farve';

  @override
  String get waitingForDevice => 'Venter på enhed…';

  @override
  String get saySomething => 'Sig noget…';

  @override
  String get initialisingSystemAudio => 'Initialiserer systemlyd';

  @override
  String get stopRecording => 'Stop optagelse';

  @override
  String get continueRecording => 'Fortsæt optagelse';

  @override
  String get initialisingRecorder => 'Initialiserer optager';

  @override
  String get pauseRecording => 'Pause optagelse';

  @override
  String get resumeRecording => 'Genoptag optagelse';

  @override
  String get noDailyRecapsYet => 'Ingen daglige opsamlinger endnu';

  @override
  String get dailyRecapsDescription => 'Dine daglige opsamlinger vises her, når de er genereret';

  @override
  String largeTimeGapDetected(String gap) {
    return 'Stort tidsgab opdaget ($gap)';
  }

  @override
  String largeTimeGapsDetected(String gaps) {
    return 'Store tidsgab opdaget ($gaps)';
  }

  @override
  String get appleHealthNotAvailable => 'Apple Health er ikke tilgængelig på denne enhed';

  @override
  String get downloadAudio => 'Download lyd';

  @override
  String get audioDownloadSuccess => 'Lyd downloadet succesfuldt';

  @override
  String get audioDownloadFailed => 'Kunne ikke downloade lyd';

  @override
  String get downloadingAudio => 'Downloader lyd…';

  @override
  String get shareAudio => 'Del lyd';

  @override
  String get preparingAudio => 'Forbereder lyd';

  @override
  String get gettingAudioFiles => 'Henter lydfiler…';

  @override
  String get downloadingAudioProgress => 'Downloader lyd';

  @override
  String get processingAudio => 'Behandler lyd';

  @override
  String get combiningAudioFiles => 'Kombinerer lydfiler…';

  @override
  String get audioReady => 'Lyd klar';

  @override
  String get openingShareSheet => 'Åbner delingsark…';

  @override
  String get audioShareFailed => 'Deling mislykkedes';

  @override
  String get dailyRecaps => 'Daglige Opsummeringer';

  @override
  String get removeFilter => 'Fjern Filter';

  @override
  String get categoryConversationAnalysis => 'Samtaleanalyse';

  @override
  String get categoryHealth => 'Sundhed';

  @override
  String get categoryEducation => 'Uddannelse';

  @override
  String get categoryCommunication => 'Kommunikation';

  @override
  String get categoryEmotionalSupport => 'Følelsesmæssig støtte';

  @override
  String get categoryProductivity => 'Produktivitet';

  @override
  String get categoryEntertainment => 'Underholdning';

  @override
  String get categoryFinancial => 'Økonomi';

  @override
  String get categoryTravel => 'Rejser';

  @override
  String get categorySafety => 'Sikkerhed';

  @override
  String get categoryShopping => 'Shopping';

  @override
  String get categorySocial => 'Socialt';

  @override
  String get categoryNews => 'Nyheder';

  @override
  String get categoryUtilities => 'Værktøjer';

  @override
  String get categoryOther => 'Andet';

  @override
  String get capabilityChat => 'Chat';

  @override
  String get capabilityConversations => 'Samtaler';

  @override
  String get capabilityExternalIntegration => 'Ekstern integration';

  @override
  String get capabilityNotification => 'Notifikation';

  @override
  String get triggerAudioBytes => 'Lyd-bytes';

  @override
  String get triggerConversationCreation => 'Samtaleoprettelse';

  @override
  String get triggerTranscriptProcessed => 'Transskription behandlet';

  @override
  String get actionCreateConversations => 'Opret samtaler';

  @override
  String get actionCreateMemories => 'Opret minder';

  @override
  String get actionReadConversations => 'Læs samtaler';

  @override
  String get actionReadMemories => 'Læs minder';

  @override
  String get actionReadTasks => 'Læs opgaver';

  @override
  String get scopeUserName => 'Brugernavn';

  @override
  String get scopeUserFacts => 'Brugerfakta';

  @override
  String get scopeUserConversations => 'Brugersamtaler';

  @override
  String get scopeUserChat => 'Brugerchat';

  @override
  String get capabilitySummary => 'Resumé';

  @override
  String get capabilityFeatured => 'Udvalgte';

  @override
  String get capabilityTasks => 'Opgaver';

  @override
  String get capabilityIntegrations => 'Integrationer';

  @override
  String get categoryProductivityLifestyle => 'Produktivitet og livsstil';

  @override
  String get categorySocialEntertainment => 'Socialt og underholdning';

  @override
  String get categoryProductivityTools => 'Produktivitetsværktøjer';

  @override
  String get categoryPersonalWellness => 'Personlig velvære';

  @override
  String get rating => 'Bedømmelse';

  @override
  String get categories => 'Kategorier';

  @override
  String get sortBy => 'Sorter';

  @override
  String get highestRating => 'Højeste bedømmelse';

  @override
  String get lowestRating => 'Laveste bedømmelse';

  @override
  String get resetFilters => 'Nulstil filtre';

  @override
  String get applyFilters => 'Anvend filtre';

  @override
  String get mostInstalls => 'Flest installationer';

  @override
  String get couldNotOpenUrl => 'Kunne ikke åbne URL. Prøv venligst igen.';

  @override
  String get newTask => 'Ny opgave';

  @override
  String get viewAll => 'Vis alle';

  @override
  String get expand => 'Udvid';

  @override
  String get addTask => 'Tilføj opgave';

  @override
  String get addMcpServer => 'Tilføj MCP-server';

  @override
  String get connectExternalAiTools => 'Forbind eksterne AI-værktøjer';

  @override
  String get mcpServerUrl => 'MCP Server URL';

  @override
  String mcpServerConnected(int count) {
    return '$count værktøjer forbundet';
  }

  @override
  String get mcpSignInNeeded => 'Denne forbindelse kræver et nyt login.';

  @override
  String get mcpConnectionFailed => 'Kunne ikke oprette forbindelse til MCP-server';

  @override
  String get authorizingMcpServer => 'Autoriserer…';

  @override
  String get whereDidYouHearAboutOmi => 'Hvordan fandt du os?';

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
  String get friendWordOfMouth => 'Ven';

  @override
  String get otherSource => 'Andet';

  @override
  String get pleaseSpecify => 'Angiv venligst';

  @override
  String get event => 'Begivenhed';

  @override
  String get coworker => 'Kollega';

  @override
  String get linkedIn => 'LinkedIn';

  @override
  String get appStore => 'App Store';

  @override
  String get googleSearch => 'Google Search';

  @override
  String get audioPlaybackUnavailable => 'Lydfilen er ikke tilgængelig til afspilning';

  @override
  String get audioPlaybackFailed => 'Kan ikke afspille lyd. Filen kan være beskadiget eller manglende.';

  @override
  String get connectionGuide => 'Tilslutningsguide';

  @override
  String get iveDoneThis => 'Det har jeg gjort';

  @override
  String get pairNewDevice => 'Par ny enhed';

  @override
  String get dontSeeYourDevice => 'Kan du ikke se din enhed?';

  @override
  String get reportAnIssue => 'Rapportér et problem';

  @override
  String get pairingTitleOmi => 'Tænd Omi';

  @override
  String get pairingDescOmi =>
      'Tryk på knappen, indtil Omi vibrerer. Et rødt lys betyder, at den er tændt og klar til parring.';

  @override
  String get pairingTitleOmiDevkit => 'Sæt Omi DevKit i parringstilstand';

  @override
  String get pairingDescOmiDevkit => 'Tryk på knappen én gang for at tænde. LED\'en blinker lilla i parringstilstand.';

  @override
  String get pairingTitleOmiGlass => 'Tænd Omi Glass';

  @override
  String get pairingDescOmiGlass => 'Tryk og hold sideknappen i 3 sekunder for at tænde.';

  @override
  String get pairingTitlePlaudNote => 'Sæt Plaud Note i parringstilstand';

  @override
  String get pairingDescPlaudNote =>
      'Tryk og hold sideknappen i 2 sekunder. Den røde LED blinker, når den er klar til parring.';

  @override
  String get pairingTitleBee => 'Sæt Bee i parringstilstand';

  @override
  String get pairingDescBee => 'Tryk på knappen 5 gange i træk. Lyset begynder at blinke blåt og grønt.';

  @override
  String get pairingTitleLimitless => 'Sæt Limitless i parringstilstand';

  @override
  String get pairingDescLimitless =>
      'Når et lys er synligt, tryk én gang og tryk derefter og hold, indtil enheden viser et pink lys, slip derefter.';

  @override
  String get pairingTitleFriendPendant => 'Sæt Friend Pendant i parringstilstand';

  @override
  String get pairingDescFriendPendant =>
      'Tryk på knappen på vedhænget for at tænde det. Det går automatisk i parringstilstand.';

  @override
  String get pairingTitleFieldy => 'Sæt Fieldy i parringstilstand';

  @override
  String get pairingDescFieldy => 'Tryk og hold på enheden, indtil lyset vises, for at tænde den.';

  @override
  String get pairingTitleAppleWatch => 'Tilslut Apple Watch';

  @override
  String get pairingDescAppleWatch =>
      'Installer og åbn Omi-appen på dit Apple Watch, tryk derefter på Tilslut i appen.';

  @override
  String get pairingTitleNeoOne => 'Sæt Neo One i parringstilstand';

  @override
  String get pairingDescNeoOne => 'Tryk og hold tænd/sluk-knappen, indtil LED\'en blinker. Enheden vil være synlig.';

  @override
  String get downloadingFromDevice => 'Downloader fra enhed';

  @override
  String get reconnectingToInternet => 'Genopretter forbindelse til internet…';

  @override
  String uploadingToCloud(int current, int total) {
    return 'Uploader $current af $total';
  }

  @override
  String get processingOnServer => 'Behandler på serveren…';

  @override
  String processingOnServerProgress(int current, int total) {
    return 'Behandler… $current/$total segmenter';
  }

  @override
  String get processedStatus => 'Behandlet';

  @override
  String get corruptedStatus => 'Beskadiget';

  @override
  String nPending(int count) {
    return '$count afventende';
  }

  @override
  String nProcessed(int count) {
    return '$count behandlede';
  }

  @override
  String get synced => 'Synkroniseret';

  @override
  String get noPendingRecordings => 'Ingen afventende optagelser';

  @override
  String get noProcessedRecordings => 'Ingen behandlede optagelser endnu';

  @override
  String get pending => 'Afventende';

  @override
  String whatsNewInVersion(String version) {
    return 'Nyheder i $version';
  }

  @override
  String get addToYourTaskList => 'Tilføj til din opgaveliste?';

  @override
  String get failedToCreateShareLink => 'Kunne ikke oprette delingslink';

  @override
  String get deleteGoal => 'Slet mål';

  @override
  String get deviceUpToDate => 'Din enhed er opdateret';

  @override
  String get wifiConfiguration => 'WiFi-konfiguration';

  @override
  String get wifiConfigurationSubtitle => 'Indtast dine WiFi-oplysninger, så enheden kan downloade firmwaren.';

  @override
  String get networkNameSsid => 'Netværksnavn (SSID)';

  @override
  String get enterWifiNetworkName => 'Indtast WiFi-netværksnavn';

  @override
  String get enterWifiPassword => 'Indtast WiFi-adgangskode';

  @override
  String get appIconLabel => 'App Icon';

  @override
  String get onboardingWhatIKnowAboutYouTitle => 'Her er hvad jeg ved om dig';

  @override
  String get onboardingWhatIKnowAboutYouDescription =>
      'Dette kort opdateres, efterhånden som Omi lærer fra dine samtaler.';

  @override
  String get apiEnvironment => 'API-miljø';

  @override
  String get production => 'Produktion';

  @override
  String get staging => 'Testmiljø';

  @override
  String get switchRequiresRestart => 'Skift kræver genstart af appen';

  @override
  String get switchApiConfirmTitle => 'Skift API-miljø';

  @override
  String switchApiConfirmBody(String environment) {
    return 'Skift til $environment? Du skal lukke og genåbne appen for at ændringerne træder i kraft.';
  }

  @override
  String get switchAndRestart => 'Skift';

  @override
  String get stagingDisclaimer =>
      'Testmiljøet kan være ustabilt, have inkonsistent ydeevne, og data kan gå tabt. Kun til test.';

  @override
  String get apiEnvSavedRestartRequired => 'Gemt. Luk og genåbn appen for at anvende ændringerne.';

  @override
  String get shared => 'Delt';

  @override
  String get onlyYouCanSeeConversation => 'Kun du kan se denne samtale';

  @override
  String get anyoneWithLinkCanView => 'Alle med linket kan se';

  @override
  String get tasksCleanTodayTitle => 'Ryd dagens opgaver?';

  @override
  String get tasksCleanTodayMessage => 'Dette fjerner kun deadlines';

  @override
  String get tasksOverdue => 'Forfaldne';

  @override
  String get phoneCallsWithOmi => 'Opkald med Omi';

  @override
  String get phoneCallsSubtitle => 'Foretag opkald med realtidstranskription';

  @override
  String get phoneSetupStep1Title => 'Verificer dit telefonnummer';

  @override
  String get phoneSetupStep1Subtitle => 'Vi ringer dig for at bekraefte';

  @override
  String get phoneSetupStep2Title => 'Indtast en verificeringskode';

  @override
  String get phoneSetupStep2Subtitle => 'En kort kode du indtaster under opkaldet';

  @override
  String get phoneSetupStep3Title => 'Begynd at ringe til dine kontakter';

  @override
  String get phoneSetupStep3Subtitle => 'Med indbygget live transkription';

  @override
  String get phoneGetStarted => 'Kom i gang';

  @override
  String get callRecordingConsentDisclaimer => 'Optagelse af opkald kan kraeve samtykke i din jurisdiktion';

  @override
  String get enterYourNumber => 'Indtast dit nummer';

  @override
  String get phoneNumberCallerIdHint => 'Nar det er verificeret, bliver dette dit opkalds-ID';

  @override
  String get phoneNumberHint => 'Telefonnummer';

  @override
  String get failedToStartVerification => 'Kunne ikke starte verificering';

  @override
  String get phoneContinue => 'Fortsaet';

  @override
  String get verifyYourNumber => 'Verificer dit nummer';

  @override
  String get answerTheCallFrom => 'Besvar opkaldet fra';

  @override
  String get onTheCallEnterThisCode => 'Indtast denne kode under opkaldet';

  @override
  String get followTheVoiceInstructions => 'Folg stemmeinstruktionerne';

  @override
  String get statusCalling => 'Ringer…';

  @override
  String get statusCallInProgress => 'Opkald i gang';

  @override
  String get statusVerifiedLabel => 'Verificeret';

  @override
  String get statusCallMissed => 'Mistet opkald';

  @override
  String get statusTimedOut => 'Tid udlobet';

  @override
  String get phoneTryAgain => 'Prov igen';

  @override
  String get phonePageTitle => 'Telefon';

  @override
  String get phoneContactsTab => 'Kontakter';

  @override
  String get phoneKeypadTab => 'Tastatur';

  @override
  String get grantContactsAccess => 'Giv adgang til dine kontakter';

  @override
  String get phoneAllow => 'Tillad';

  @override
  String get phoneSearchHint => 'Sog';

  @override
  String get phoneNoContactsFound => 'Ingen kontakter fundet';

  @override
  String get phoneEnterNumber => 'Indtast nummer';

  @override
  String get failedToStartCall => 'Kunne ikke starte opkald';

  @override
  String get callStateConnecting => 'Forbinder…';

  @override
  String get callStateRinging => 'Ringer…';

  @override
  String get callStateEnded => 'Opkald afsluttet';

  @override
  String get callStateFailed => 'Opkald mislykkedes';

  @override
  String get transcriptPlaceholder => 'Transkription vises her…';

  @override
  String get phoneUnmute => 'Sla lyd til';

  @override
  String get phoneMute => 'Lydlos';

  @override
  String get phoneSpeaker => 'Hojtaler';

  @override
  String get phoneEndCall => 'Afslut';

  @override
  String get phoneCallSettingsTitle => 'Opkaldsindstillinger';

  @override
  String get showPhoneCallButtonTitle => 'Vis telefonopkaldsknap';

  @override
  String get showPhoneCallButtonDesc => 'Vis knap til telefonopkald på startskærmen';

  @override
  String get yourVerifiedNumbers => 'Dine verificerede numre';

  @override
  String get verifiedNumbersDescription => 'Nar du ringer til nogen, vil de se dette nummer';

  @override
  String get noVerifiedNumbers => 'Ingen verificerede numre';

  @override
  String deletePhoneNumberConfirm(String phoneNumber) {
    return 'Slet $phoneNumber?';
  }

  @override
  String get deletePhoneNumberWarning => 'Du skal verificere igen for at foretage opkald';

  @override
  String get phoneDeleteButton => 'Slet';

  @override
  String verifiedMinutesAgo(int minutes) {
    return 'Verificeret for ${minutes}m siden';
  }

  @override
  String verifiedHoursAgo(int hours) {
    return 'Verificeret for ${hours}t siden';
  }

  @override
  String verifiedDaysAgo(int days) {
    return 'Verificeret for ${days}d siden';
  }

  @override
  String verifiedOnDate(String date) {
    return 'Verificeret den $date';
  }

  @override
  String get verifiedFallback => 'Verificeret';

  @override
  String get callAlreadyInProgress => 'Et opkald er allerede i gang';

  @override
  String get failedToGetCallToken => 'Kunne ikke hente opkaldstoken. Verificer dit nummer forst.';

  @override
  String get failedToInitializeCallService => 'Kunne ikke initialisere opkaldstjenesten';

  @override
  String get speakerLabelYou => 'Dig';

  @override
  String get speakerLabelUnknown => 'Ukendt';

  @override
  String get showDailyScoreOnHomepage => 'Vis daglig score på hjemmesiden';

  @override
  String get showTasksOnHomepage => 'Vis opgaver på hjemmesiden';

  @override
  String get phoneCallsUnlimitedOnly => 'Telefonopkald via Omi';

  @override
  String get phoneCallsUpsellSubtitle =>
      'Foretag opkald via Omi og få transskription i realtid, automatiske resuméer og mere.';

  @override
  String get phoneCallsUpsellFeature1 => 'Transskription i realtid af hvert opkald';

  @override
  String get phoneCallsUpsellFeature2 => 'Automatiske opkaldsresuméer og opgaver';

  @override
  String get phoneCallsUpsellFeature3 => 'Modtagere ser dit rigtige nummer, ikke et tilfældigt';

  @override
  String get phoneCallsUpgradeButton => 'Opgrader til Ubegrænset';

  @override
  String get phoneCallsMaybeLater => 'Måske senere';

  @override
  String get deleteSynced => 'Slet synkroniserede';

  @override
  String get deletePending => 'Slet ventende';

  @override
  String get deleteAll => 'Slet alle';

  @override
  String nFiles(int count) {
    return '$count optagelser';
  }

  @override
  String get manageStorage => 'Administrer lager';

  @override
  String get phoneKeypad => 'Tastatur';

  @override
  String get phoneHideKeypad => 'Skjul tastatur';

  @override
  String get fairUsePolicy => 'Rimelig brug';

  @override
  String get fairUseLoadError => 'Kunne ikke indlæse status for rimelig brug. Prøv venligst igen.';

  @override
  String get fairUseStatusNormal => 'Dit forbrug er inden for normale grænser.';

  @override
  String get fairUseStageNormal => 'Normal';

  @override
  String get fairUseStageWarning => 'Advarsel';

  @override
  String get fairUseStageThrottle => 'Begrænset';

  @override
  String get fairUseStageRestrict => 'Spærret';

  @override
  String get fairUseSpeechUsage => 'Taleforbrug';

  @override
  String get fairUseToday => 'I dag';

  @override
  String get fairUse3Day => '3-dages rullende';

  @override
  String get fairUseWeekly => 'Ugentlig rullende';

  @override
  String get fairUseAboutTitle => 'Om rimelig brug';

  @override
  String get fairUseAboutBody =>
      'Omi er designet til personlige samtaler, møder og live-interaktioner. Forbruget måles ud fra den tid, du taler, ikke forbindelsestid. Hvis dit forbrug ligger langt over normal personlig brug, får du først en advarsel. Fortsat meget brug kan gøre transskriptionen langsommere eller begrænse den.';

  @override
  String fairUseCaseRefCopied(String caseRef) {
    return '$caseRef kopieret';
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
  String get transcriptionPaused => 'Optager, genopretter forbindelse';

  @override
  String get transcriptionPausedReconnecting => 'Optager stadig — genopretter forbindelse til transskription…';

  @override
  String fairUseBannerStatus(String status) {
    return 'Fair brug: $status';
  }

  @override
  String get improveConnectionTitle => 'Forbedre forbindelsen';

  @override
  String get improveConnectionContent =>
      'Vi har forbedret, hvordan Omi forbliver forbundet til din enhed. For at aktivere dette, gå til enhedsinfosiden, tryk på \"Afbryd enhed\", og tilslut din enhed igen.';

  @override
  String get improveConnectionAction => 'Forstået';

  @override
  String clockSkewWarning(int minutes) {
    return 'Dit enheds ur er forskudt ~$minutes min. Tjek dine dato- og tidsindstillinger.';
  }

  @override
  String get omisStorage => 'Omis lager';

  @override
  String get phoneStorage => 'Telefonlager';

  @override
  String get cloudStorage => 'Skylager';

  @override
  String get howSyncingWorks => 'Sådan fungerer synkronisering';

  @override
  String get noSyncedRecordings => 'Ingen synkroniserede optagelser endnu';

  @override
  String get recordingsSyncAutomatically => 'Optagelser synkroniseres automatisk — ingen handling nødvendig.';

  @override
  String get filesDownloadedUploadedNextTime => 'Allerede downloadede filer vil blive uploadet næste gang.';

  @override
  String nConversationsCreated(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count samtaler oprettet',
      one: '1 samtale oprettet',
    );
    return '$_temp0';
  }

  @override
  String get tapToView => 'Tryk for at se';

  @override
  String get syncFailed => 'Synkronisering mislykkedes';

  @override
  String get keepSyncing => 'Fortsæt synkronisering';

  @override
  String get cancelSyncQuestion => 'Annuller synkronisering?';

  @override
  String get phoneStorageDesc =>
      'Når Omi genopretter forbindelsen, overføres optagelser automatisk til din telefon som midlertidig opbevaring før upload.';

  @override
  String get cloudStorageDesc =>
      'Når de er uploadet, behandles og transskriberes dine optagelser. Samtaler vil være tilgængelige inden for et minut.';

  @override
  String get tipKeepPhoneNearby => 'Hold din telefon i nærheden for hurtigere synkronisering';

  @override
  String get tipStableInternet => 'Stabilt internet fremskynder cloud-uploads';

  @override
  String get tipAutoSync => 'Optagelser synkroniseres automatisk';

  @override
  String get storageSection => 'Lager';

  @override
  String get permissions => 'Tilladelser';

  @override
  String get permissionEnabled => 'Aktiveret';

  @override
  String get permissionEnable => 'Aktivér';

  @override
  String get permissionsPageDescription =>
      'Omi bruger disse tilladelser til at forbinde til din enhed, optage lyd, køre i baggrunden, sende påmindelser og notere, hvor samtaler fandt sted.';

  @override
  String get permissionsRequiredDescription =>
      'Omi har brug for nogle tilladelser for at fungere korrekt. Giv dem venligst for at fortsætte.';

  @override
  String get permissionsSetupTitle => 'Få den bedste oplevelse';

  @override
  String get permissionsChangeAnytime => 'Du kan ændre disse når som helst i Indstillinger > Tilladelser';

  @override
  String get location => 'Placering';

  @override
  String get microphone => 'Mikrofon';

  @override
  String get whyAreYouCanceling => 'Hvorfor annullerer du?';

  @override
  String get cancelReasonSubtitle => 'Kan du fortælle os, hvorfor du forlader?';

  @override
  String get cancelReasonTooExpensive => 'For dyrt';

  @override
  String get cancelReasonNotUsing => 'Bruger det ikke nok';

  @override
  String get cancelReasonMissingFeatures => 'Manglende funktioner';

  @override
  String get cancelReasonAudioQuality => 'Lyd-/transskriptionskvalitet';

  @override
  String get cancelReasonBatteryDrain => 'Bekymringer om batteriforbrug';

  @override
  String get cancelReasonFoundAlternative => 'Fandt et alternativ';

  @override
  String get cancelReasonOther => 'Andet';

  @override
  String get tellUsMore => 'Fortæl os mere (valgfrit)';

  @override
  String get cancelReasonDetailHint => 'Vi sætter pris på enhver feedback…';

  @override
  String get justAMoment => 'Et øjeblik, tak';

  @override
  String get cancelConsequencesSubtitle =>
      'Vi anbefaler stærkt at udforske dine andre muligheder i stedet for at annullere.';

  @override
  String cancelBillingPeriodInfo(String date) {
    return 'Din plan forbliver aktiv indtil $date. Derefter vil du blive flyttet til den gratis version med begrænsede funktioner.';
  }

  @override
  String cancelTrialNotice(String date) {
    return 'Din gratis prøveperiode varer til $date. Du betaler ikke noget før da.';
  }

  @override
  String get keepMyTrial => 'Behold min prøveperiode';

  @override
  String get ifYouCancel => 'Hvis du annullerer:';

  @override
  String get cancelConsequenceNoAccess => 'Transskription i skyen er begrænset til gratisplanens månedlige timer.';

  @override
  String get cancelConsequenceBattery =>
      'Når dine gratis timer i skyen er brugt, kan du transskribere på en understøttet telefon.';

  @override
  String get cancelConsequenceSpeakers => 'Kan ikke genkende andre personer på stemmen.';

  @override
  String get confirmAndCancel => 'Bekræft og annuller';

  @override
  String get cancelConsequencePhoneCalls => 'Ingen realtids transskription af telefonopkald';

  @override
  String get feedbackTitleTooExpensive => 'Hvilken pris ville passe dig?';

  @override
  String get feedbackTitleMissingFeatures => 'Hvilke funktioner mangler du?';

  @override
  String get feedbackTitleAudioQuality => 'Hvilke problemer oplevede du?';

  @override
  String get feedbackTitleBatteryDrain => 'Fortæl os om batteriproblemer';

  @override
  String get feedbackTitleFoundAlternative => 'Hvad skifter du til?';

  @override
  String get feedbackTitleNotUsing => 'Hvad ville få dig til at bruge Omi mere?';

  @override
  String get feedbackSubtitleTooExpensive => 'Din feedback hjælper os med at finde den rigtige balance.';

  @override
  String get feedbackSubtitleMissingFeatures => 'Vi bygger altid — dette hjælper os med at prioritere.';

  @override
  String get feedbackSubtitleAudioQuality => 'Vi vil gerne forstå, hvad der gik galt.';

  @override
  String get feedbackSubtitleBatteryDrain => 'Dette hjælper vores hardwareteam med at forbedre sig.';

  @override
  String get feedbackSubtitleFoundAlternative => 'Vi vil gerne vide, hvad der fangede dit øje.';

  @override
  String get feedbackSubtitleNotUsing => 'Vi vil gøre Omi mere nyttig for dig.';

  @override
  String get deviceDiagnostics => 'Enhedsdiagnostik';

  @override
  String get signalStrength => 'Signalstyrke';

  @override
  String get connectionUptime => 'Oppetid';

  @override
  String get reconnections => 'Genforbindelser';

  @override
  String get disconnectHistory => 'Afbrydelseshistorik';

  @override
  String get noDisconnectsRecorded => 'Ingen afbrydelser registreret';

  @override
  String get diagnostics => 'Diagnostik';

  @override
  String get waitingForData => 'Venter på data…';

  @override
  String get liveRssiOverTime => 'Live RSSI over tid';

  @override
  String get noRssiDataYet => 'Ingen RSSI-data endnu';

  @override
  String get collectingData => 'Indsamler data…';

  @override
  String get cleanDisconnect => 'Ren afbrydelse';

  @override
  String get connectionTimeout => 'Forbindelsestimeout';

  @override
  String get remoteDeviceTerminated => 'Fjernenheden afbrød forbindelsen';

  @override
  String get pairedToAnotherPhone => 'Parret med en anden telefon';

  @override
  String get linkKeyMismatch => 'Uoverensstemmelse i forbindelsesnøgle';

  @override
  String get connectionFailed => 'Forbindelse mislykkedes';

  @override
  String get appClosed => 'App lukket';

  @override
  String get manualDisconnect => 'Manuel afbrydelse';

  @override
  String lastNEvents(int count) {
    return 'Sidste $count begivenheder';
  }

  @override
  String get signal => 'Signal';

  @override
  String get battery => 'Batteri';

  @override
  String get excellent => 'Fremragende';

  @override
  String get good => 'God';

  @override
  String get fair => 'Rimelig';

  @override
  String get weak => 'Svag';

  @override
  String gattError(String code) {
    return 'GATT-fejl ($code)';
  }

  @override
  String get batteryHistory => 'Batteri';

  @override
  String get noBatteryDataYet => 'Ingen batteridata endnu';

  @override
  String get day => 'Dag';

  @override
  String get week => 'Uge';

  @override
  String get rollbackToStableFirmware => 'Rul tilbage til stabil firmware';

  @override
  String get rollbackConfirmTitle => 'Rul firmware tilbage?';

  @override
  String rollbackConfirmMessage(String version) {
    return 'Dette vil erstatte din nuværende firmware med den seneste stabile version ($version). Din enhed genstarter efter opdateringen.';
  }

  @override
  String get stableFirmware => 'Stabil firmware';

  @override
  String get fetchingStableFirmware => 'Henter seneste stabile firmware…';

  @override
  String get noStableFirmwareFound => 'Kunne ikke finde en stabil firmwareversion til din enhed.';

  @override
  String get installStableFirmware => 'Installer stabil firmware';

  @override
  String get alreadyOnStableFirmware => 'Du er allerede på den seneste stabile version.';

  @override
  String audioSavedLocally(String duration) {
    return '$duration lyd gemt lokalt';
  }

  @override
  String uploadingAudioForTranscription(String duration) {
    return 'Uploader $duration lyd til transskription…';
  }

  @override
  String audioUploadRetrying(String duration) {
    return 'Prøver upload igen… $duration lyd er gemt på din telefon';
  }

  @override
  String audioUploadFailedTapRetry(String duration) {
    return 'Upload mislykkedes — $duration lyd er gemt på din telefon. Tryk for at prøve igen.';
  }

  @override
  String audioUploadFailedKeptLocal(String duration) {
    return 'Upload mislykkedes — $duration lyd er gemt på din telefon.';
  }

  @override
  String get listeningTranscriptWillAppear => 'Lytter… en transskription vises her.';

  @override
  String get recordingOfflineTranscriptWillCatchUp =>
      'Optager offline — transskriptionen indhenter, når du er online igen.';

  @override
  String get transcriptionUnavailableRecordingSaved =>
      'Transskription er ikke tilgængelig — optagelsen fortsætter, og din lyd gemmes.';

  @override
  String get captureNoAudioFromPendant => 'Ingen lyd fra vedhænget';

  @override
  String get capturing => 'Optager';

  @override
  String get capturingPhotos => 'Tager billeder';

  @override
  String get willSyncAutomatically => 'synkroniseres automatisk';

  @override
  String get enableLocationTitle => 'Aktivér placering';

  @override
  String get enableLocationDescription =>
      'Placeringstilladelse er nødvendig for at finde Bluetooth-enheder i nærheden.';

  @override
  String get voiceRecordingFound => 'Optagelse fundet';

  @override
  String get transcriptionConnecting => 'Forbinder transskription…';

  @override
  String get transcriptionReconnecting => 'Genopretter transskription…';

  @override
  String get transcriptionUnavailable => 'Transskription ikke tilgængelig';

  @override
  String get audioOutput => 'Lydudgang';

  @override
  String get firmwareWarningTitle => 'Vigtigt: Læs inden opdatering';

  @override
  String get firmwareFormatWarning =>
      'Denne firmware vil formatere SD-kortet. Sørg venligst for, at alle offline-data er synkroniseret inden opgradering.\n\nHvis du ser et blinkende rødt lys efter installation af denne version, skal du ikke bekymre dig. Tilslut blot enheden til appen, og den skulle blive blå. Det røde lys betyder, at enhedens ur endnu ikke er synkroniseret.';

  @override
  String get continueAnyway => 'Fortsæt';

  @override
  String get tasksClearCompleted => 'Ryd afsluttede';

  @override
  String get tasksSelectAll => 'Vælg alle';

  @override
  String tasksDeleteSelected(int count) {
    return 'Slet $count opgave(r)';
  }

  @override
  String get tasksMarkComplete => 'Markeret som fuldført';

  @override
  String get appleHealthManageNote =>
      'Omi tilgår Apple Health via Apples HealthKit-framework. Du kan til enhver tid tilbagekalde adgangen i iOS-indstillingerne.';

  @override
  String get appleHealthConnectCta => 'Forbind til Apple Health';

  @override
  String get appleHealthDisconnectCta => 'Afbryd Apple Health';

  @override
  String get appleHealthConnectedBadge => 'Forbundet';

  @override
  String get appleHealthFeatureChatTitle => 'Chat om dit helbred';

  @override
  String get appleHealthFeatureChatDesc => 'Spørg Omi om dine skridt, søvn, puls og træninger.';

  @override
  String get appleHealthFeatureReadOnlyTitle => 'Kun læseadgang';

  @override
  String get appleHealthFeatureReadOnlyDesc => 'Omi skriver aldrig til Apple Health eller ændrer dine data.';

  @override
  String get appleHealthFeatureSecureTitle => 'Sikker synkronisering';

  @override
  String get appleHealthFeatureSecureDesc => 'Dine Apple Health-data synkroniseres privat til din Omi-konto.';

  @override
  String get appleHealthDeniedTitle => 'Adgang til Apple Health nægtet';

  @override
  String get appleHealthDeniedBody =>
      'Omi har ikke tilladelse til at læse dine Apple Health-data. Aktivér det i iOS-indstillinger → Anonymitet og sikkerhed → Health → Omi.';

  @override
  String get deleteFlowReasonTitle => 'Hvorfor forlader du os?';

  @override
  String get deleteFlowReasonSubtitle => 'Din feedback hjælper os med at gøre Omi bedre for alle.';

  @override
  String get deleteReasonPrivacy => 'Bekymringer om privatliv';

  @override
  String get deleteReasonNotUsing => 'Bruger den ikke nok';

  @override
  String get deleteReasonMissingFeatures => 'Mangler funktioner, jeg har brug for';

  @override
  String get deleteReasonTechnicalIssues => 'For mange tekniske problemer';

  @override
  String get deleteReasonFoundAlternative => 'Bruger noget andet';

  @override
  String get deleteReasonTakingBreak => 'Tager bare en pause';

  @override
  String get deleteReasonOther => 'Andet';

  @override
  String get deletePauseInsteadTitle => 'Sæt Omi på pause i stedet?';

  @override
  String get deletePauseInsteadSubtitle => 'Stop optagelsen, og behold alt. Kom tilbage når som helst.';

  @override
  String get deletePauseRecordingLine => 'Optagelsen stopper. Der optages ikke noget nyt, mens du er væk.';

  @override
  String get deletePauseKeepLine => 'Dine minder, samtaler og apps bevares præcis, som de er.';

  @override
  String get deletePauseReturnLine =>
      'Du forbliver logget ind. Du kan genoptage optagelsen når som helst. Dit abonnement fortsætter uændret.';

  @override
  String get pauseOmiButton => 'Sæt Omi på pause';

  @override
  String get continueDeletingButton => 'Fortsæt sletning';

  @override
  String get deleteFlowFeedbackTitle => 'Fortæl os mere';

  @override
  String get deleteFlowFeedbackSubtitle => 'Hvad ville have fået Omi til at fungere for dig?';

  @override
  String get deleteFlowFeedbackHint => 'Valgfrit — dine tanker hjælper os med at bygge et bedre produkt.';

  @override
  String get deleteFlowConfirmTitle => 'Slet din konto?';

  @override
  String get deleteFlowConfirmSubtitle => 'Det kan ikke fortrydes, heller ikke af support.';

  @override
  String get deleteConsequenceSubscription => 'Eventuelle aktive abonnementer annulleres.';

  @override
  String get deleteConsequenceNoRecovery => 'Din konto kan ikke gendannes — ikke engang af supporten.';

  @override
  String deletePendingRecordingsWarning(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count optagelser behandles stadig. Hvis du sletter dem nu, mister du dem.',
      one: 'En optagelse behandles stadig. Hvis du sletter den nu, mister du den.',
    );
    return '$_temp0';
  }

  @override
  String deleteGracePeriodNotice(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: 'Log ind igen inden for $days dage for at gendanne din konto.',
      one: 'Log ind igen inden for 1 dag for at gendanne din konto.',
    );
    return '$_temp0';
  }

  @override
  String get deleteTypeToConfirm => 'Skriv DELETE for at bekræfte';

  @override
  String get deleteConfirmationWord => 'DELETE';

  @override
  String get deleteAccountPermanently => 'Slet konto permanent';

  @override
  String get keepMyAccount => 'Behold min konto';

  @override
  String get deleteAccountFailed => 'Kunne ikke slette din konto. Prøv igen.';

  @override
  String get planUpdate => 'Planopdatering';

  @override
  String get upgradeYourPlan => 'Opgrader din plan';

  @override
  String get youAreOnAPaidPlan => 'Du er på en betalt plan.';

  @override
  String get chatTitle => 'Chat';

  @override
  String get chatMessages => 'beskeder';

  @override
  String get unlimitedChatThisMonth => 'Ubegrænsede chatbeskeder denne måned';

  @override
  String chatUsedOfLimitCompute(String used, String limit) {
    return '$used af $limit beregningsbudget brugt';
  }

  @override
  String chatUsedOfLimitMessages(String used, String limit) {
    return '$used af $limit beskeder brugt denne måned';
  }

  @override
  String chatUsageProgress(String used, String limit) {
    return '$used / $limit brugt';
  }

  @override
  String get chatLimitReachedUpgrade => 'Chatgrænse nået. Opgrader for flere beskeder.';

  @override
  String get chatLimitReachedTitle => 'Chatgrænse nået';

  @override
  String chatUsageDescription(String used, String limitDisplay, String plan) {
    return 'Du har brugt $used af dine $limitDisplay på $plan-planen.';
  }

  @override
  String resetsInDays(int count) {
    return 'Nulstilles om $count dage';
  }

  @override
  String resetsInHours(int count) {
    return 'Nulstilles om $count timer';
  }

  @override
  String get resetsSoon => 'Nulstilles snart';

  @override
  String get upgradePlan => 'Opgrader plan';

  @override
  String get billingMonthly => 'Månedlig';

  @override
  String get billingYearly => 'Årlig';

  @override
  String savePercent(int percent) {
    return 'Spar ~$percent%';
  }

  @override
  String get popular => 'Populært';

  @override
  String get currentPlan => 'Nuværende';

  @override
  String neoSubtitle(int count) {
    return '$count spørgsmål om måneden';
  }

  @override
  String operatorSubtitle(int count) {
    return '$count spørgsmål om måneden';
  }

  @override
  String chatUsageCost(String used, String limit) {
    return 'Chat: $used / $limit brugt denne måned';
  }

  @override
  String chatUsageCostNoLimit(String used) {
    return 'Chat: $used brugt denne måned';
  }

  @override
  String chatUsageMessages(String used, String limit) {
    return 'Chat: $used / $limit beskeder denne måned';
  }

  @override
  String chatUsageMessagesNoLimit(String used) {
    return 'Chat: $used beskeder denne måned';
  }

  @override
  String get chatQuotaSubtitle => 'AI chat messages used with Omi this month.';

  @override
  String get chatQuotaExceededReply =>
      'Du har nået din månedlige grænse. Opgrader for at fortsætte med at chatte med Omi uden begrænsninger.';

  @override
  String get voiceResponseAudio => 'Læs Omis svar højt';

  @override
  String get voiceResponseMode => 'Stemmesvar';

  @override
  String get voiceResponseModeTitle => 'Hvornår svar skal læses';

  @override
  String get voiceResponseOff => 'Fra';

  @override
  String get voiceResponseHeadphonesOnly => 'Kun hovedtelefoner';

  @override
  String get voiceResponseAlways => 'Altid';

  @override
  String get agreeAndContinue => 'Accepter og fortsæt';

  @override
  String get startVoiceRecording => 'Start stemmeoptagelse';

  @override
  String get startCallRecording => 'Start opkaldsoptagelse';

  @override
  String get mindMap => 'Mind Map';

  @override
  String get voiceMode => 'Stemmemodus';

  @override
  String get quickActionAskOmi => 'Spørg Omi om alt';

  @override
  String get record => 'Optag';

  @override
  String get stop => 'Stop';

  @override
  String get recordWithPhoneMic => 'Optag med telefonens mikrofon';

  @override
  String get recordWithPhoneMicSubtitle => 'Optag og transskriber med telefonens mikrofon';

  @override
  String get phoneCall => 'Telefonopkald';

  @override
  String get phoneCallSubtitle => 'Optag et opkald med live-transskription';

  @override
  String get searchActionItems => 'Søg i opgaver';

  @override
  String get selectActionItems => 'Vælg flere';

  @override
  String chooseExportDestination(int count) {
    return 'Eksportér $count element(er) til…';
  }

  @override
  String get bulkExportInProgress => 'Eksporterer…';

  @override
  String bulkExportSuccess(int count, String platform) {
    return 'Eksporterede $count til $platform';
  }

  @override
  String bulkExportPartial(int success, int total, String platform) {
    return 'Eksporterede $success af $total til $platform';
  }

  @override
  String get showCompletedTasks => 'Vis fuldførte';

  @override
  String get hideCompletedTasks => 'Skjul fuldførte';

  @override
  String get selectAllTasksMenu => 'Vælg alle';

  @override
  String get connectTaskAppToExport => 'Forbind en opgaveapp i Indstillinger for at eksportere';

  @override
  String get connectAction => 'Forbind';

  @override
  String get deselectAllTasksMenu => 'Fravælg alle';

  @override
  String get bulkExportAlreadyExported => 'Alle valgte opgaver er allerede eksporteret';

  @override
  String get bulkDeleteFailed => 'Opgaverne kunne ikke slettes. Prøv igen.';

  @override
  String get deleteRecap => 'Slet opsummering';

  @override
  String get deleteRecapConfirmTitle => 'Slet denne opsummering?';

  @override
  String get deleteRecapConfirmBody =>
      'Opsummeringen fjernes permanent. De oprindelige samtaler fra den dag påvirkes ikke.';

  @override
  String get deleteRecapAction => 'Slet';

  @override
  String get recapDeletedSnackbar => 'Opsummering slettet';

  @override
  String get recapDeleteFailed => 'Kunne ikke slette opsummeringen. Prøv igen senere.';

  @override
  String get syncStatusBackedUp => 'Sikkerhedskopieret';

  @override
  String get syncStatusBackingUp => 'Synkroniserer…';

  @override
  String get syncStatusWaiting => 'Venter på synkronisering';

  @override
  String get syncStatusAutoUploadOff => 'Automatisk upload er slået fra';

  @override
  String get autoUploadOffCustomStt =>
      'Automatisk upload er slået fra, fordi du bruger din egen transskriptionsudbyder. “Synkroniser” sender disse optagelser til Omi.';

  @override
  String get autoUploadOffAutoSync =>
      'Automatisk upload er slået fra, fordi “Automatisk synkronisering” er slået fra. “Synkroniser” sender disse optagelser til Omi.';

  @override
  String get syncStatusRetrying => 'Kunne ikke behandles — prøver igen';

  @override
  String get syncStatusFailed => 'Upload mislykkedes';

  @override
  String get syncStatusFileUnavailable => 'Filen er utilgængelig';

  @override
  String get noRecordingsYet => 'Ingen optagelser endnu';

  @override
  String get syncInProgress => 'Synkronisering i gang';

  @override
  String get syncStatusUploaded => 'Uploadet · behandles på Omi';

  @override
  String get deleteWhileProcessingTitle => 'Behandles stadig';

  @override
  String get deleteWhileProcessingMessage =>
      'Denne optagelse er allerede uploadet, og Omi behandler den. Sletning her fjerner telefonens kopi. Hvis behandlingen mislykkes, kan Omi ikke prøve igen fra denne telefon.';

  @override
  String get syncCardAllBackedUp => 'Alle optagelser synkroniseret';

  @override
  String syncCardReadyCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count optagelser klar til synkronisering',
      one: '1 optagelse klar til synkronisering',
    );
    return '$_temp0';
  }

  @override
  String get syncCardProcessing => 'Behandler i Omi…';

  @override
  String get syncCardWaitingInternet => 'Venter på internet';

  @override
  String syncCardNeedsAttention(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count optagelser kræver opmærksomhed',
      one: '1 optagelse kræver opmærksomhed',
    );
    return '$_temp0';
  }

  @override
  String get syncFlowIntro =>
      'Optagelser overføres fra din enhed til denne telefon og gemmes lokalt og uploades derefter til Omis server, hvor de transskriberes og bliver til samtaler.';

  @override
  String get syncStepUpload => 'Synkroniser';

  @override
  String get syncStepUploadDesc => 'Din optagelse sendes til Omis server';

  @override
  String get syncStepProcess => 'Transskriber';

  @override
  String get syncStepProcessDesc => 'Omi gør lyden til en samtale';

  @override
  String get syncStepBackedUp => 'Samtalen er klar';

  @override
  String get syncStepBackedUpDesc => 'Find den under Samtaler';

  @override
  String get syncFailureFootnote =>
      'Hvis behandlingen mislykkes, prøves optagelsen automatisk igen ved næste synkronisering.';

  @override
  String get syncStatusConversationCreated => 'Samtale oprettet';

  @override
  String get syncCardUploadingTitle => 'Uploader til Omi';

  @override
  String get syncCardDownloadingTitle => 'Downloader fra din enhed';

  @override
  String syncCardDownloadPercent(int percent) {
    return '$percent%';
  }

  @override
  String syncCardDownloadPercentSpeed(int percent, String speed) {
    return '$percent% · $speed KB/s';
  }

  @override
  String get syncStatusOnDevice => 'På din enhed';

  @override
  String get syncStatusDownloadingFromDevice => 'Downloader fra din enhed';

  @override
  String get noSyncedRecordingsYet => 'Ingen synkroniserede optagelser endnu';

  @override
  String get morePaymentMethodsComingSoon => 'Flere betalingsmetoder kommer snart';

  @override
  String get syncProcessingBackgroundHint => 'Det fortsætter i baggrunden — du kan forlade denne skærm.';

  @override
  String get syncCardRateLimited => 'Grænsen for rimelig brug er nået — synkroniseringen genoptages automatisk';

  @override
  String get syncCardThrottlePaused => 'Synkronisering er kortvarigt sat på pause — den genoptages automatisk';

  @override
  String get syncCardBackendBusy => 'Uploads er sat på pause indtil videre';

  @override
  String get syncCardPausedOnPhone => 'Din lyd er gemt på denne telefon.';

  @override
  String get unableToDetermineFirmwareVersion => 'Kan ikke fastslå den aktuelle firmware-version';

  @override
  String get applyCodeToCurrentPlan => 'Anvend på nuværende abonnement';

  @override
  String get monthlyProCodeOnly => 'Denne kode er til det månedlige Omi Pro-abonnement.';

  @override
  String subscriptionCodeResult(String result) {
    String _temp0 = intl.Intl.selectLogic(
      result,
      {
        'applied': 'Koden er anvendt på dit nuværende abonnement.',
        'refused': 'Koden kan ikke anvendes. Kontroller koden og det krævede abonnement.',
        'conflict': 'Koden er allerede brugt, eller dit abonnement har allerede rabat.',
        'rateLimited': 'For mange forsøg. Vent og prøv igen senere.',
        'other': 'Koden kunne ikke anvendes. Prøv igen.',
      },
    );
    return '$_temp0';
  }

  @override
  String get promoCode => 'Kampagnekode';

  @override
  String get enterPromoCode => 'Indtast kampagnekode';

  @override
  String get invalidPromotionCode => 'Ugyldig kampagnekode.';

  @override
  String get backgroundModeTitle => 'Baggrundstilstand';

  @override
  String get backgroundModeDescription => 'Hold din Omi i gang med at optage, selv når appen er helt lukket.';

  @override
  String get backgroundModeUnavailable =>
      'Baggrundstilstand er ikke tilgængelig, fordi der ikke er tilsluttet en kompatibel enhed. Tilslut en Omi-, OpenGlass- eller Friend Pendant-enhed for at bruge denne funktion.';

  @override
  String get regenerateRecap => 'Generér resumé igen';

  @override
  String get recapRegeneratedSnackbar => 'Resumé genereret igen';

  @override
  String get recapRegenerateFailed => 'Kunne ikke generere resuméet igen. Prøv igen senere.';

  @override
  String get recapRegenerateCooldown => 'Vent et par sekunder, før du genererer igen.';

  @override
  String get recapRegenerateNoConversations => 'Ingen samtaler at opsummere for denne dag.';

  @override
  String get syncCustomSttWarningTitle => 'Synkronisering bruger Omi-transskription';

  @override
  String get syncCustomSttWarningMessage =>
      'Du bruger din egen transskriptionsudbyder. Synkronisering af disse optagelser transskriberer dem på Omis servere i stedet, og de tæller med i din plans transskriptionsgrænse.';

  @override
  String get transcribeLaterTitle => 'Transskriber senere';

  @override
  String get transcribeLaterDescription =>
      'Optag nu, og transskriber, når du vil. Indtil da bliver lyden på din telefon.';

  @override
  String get transcribeLaterNote =>
      'Fungerer med telefonens mikrofon samt Omi- og Limitless-enheder. Lyden bliver på din telefon, indtil du vælger at uploade den.';

  @override
  String get transcribeLaterStorageFull =>
      'Din telefon er ved at løbe tør for lagerplads, så optagelsen er sat på pause. Frigør plads, eller upload dine optagelser, så fortsætter den automatisk.';

  @override
  String get recordingMode => 'Optagetilstand';

  @override
  String get captureModeLater => 'Senere';

  @override
  String get captureModeLiveDescription => 'Transskriber i realtid, mens du taler.';

  @override
  String get captureModeLaterDescription => 'Gem lyden nu, og transskriber den, når du vil.';

  @override
  String get unmute => 'Slå lyd til';

  @override
  String get newRecording => 'Ny optagelse';

  @override
  String get transcribeLaterPaused => 'Sat på pause — lyden optages ikke';

  @override
  String get memoryThisDevice => 'Denne enhed';

  @override
  String get memoryThisIphone => 'Denne iPhone';

  @override
  String get memoryThisPhone => 'Denne telefon';

  @override
  String get memoryProvenanceMac => 'Mac';

  @override
  String get memoryProvenanceIphone => 'iPhone';

  @override
  String get memoryProvenanceAndroid => 'Android';

  @override
  String get deviceTutorial => 'Sådan bruger du Omi';

  @override
  String get deviceOnboardingAskQuestionTitle => 'Stil Omi et spørgsmål';

  @override
  String get deviceOnboardingAskQuestionSubtitle =>
      'Tryk én gang på knappen, stil dit spørgsmål, og tryk igen, når du er færdig';

  @override
  String get deviceOnboardingProcessingQuestion => 'Tænker…';

  @override
  String get deviceOnboardingListening => 'Lytter…';

  @override
  String get deviceOnboardingTurnOffTitle => 'Sluk';

  @override
  String get deviceOnboardingTurnOnTitle => 'Tænd';

  @override
  String get deviceOnboardingTurnOffSubtitle => 'Hold knappen nede i 3 sekunder';

  @override
  String get deviceOnboardingTurnOnSubtitle => 'Tryk på knappen for at tænde igen';

  @override
  String get deviceOnboardingHoldButtonHint => 'Hold knappen fast nede, indtil lyset slukker';

  @override
  String get deviceOnboardingStatusConnected => 'Forbundet';

  @override
  String get deviceOnboardingStatusConnectedDone => 'Forbundet!';

  @override
  String get deviceOnboardingStatusDisconnected => 'Afbrudt';

  @override
  String get deviceOnboardingStatusTurningOff => 'Slukker…';

  @override
  String get deviceRecordingAfterSetup => 'Tryk to gange på Omi efter opsætningen for at starte optagelsen.';

  @override
  String get deviceRecordingAutomatic => 'Altid slået til';

  @override
  String get deviceRecordingAutomaticHint => 'Omi optager automatisk.';

  @override
  String get deviceRecordingChoiceFailed =>
      'Vi kunne ikke bekræfte, om Omi optager. Tjek din forbindelse, og prøv igen.';

  @override
  String get deviceRecordingChoiceTitle => 'Hvornår skal Omi optage?';

  @override
  String get deviceRecordingOnDemand => 'Efter behov';

  @override
  String get deviceRecordingOnDemandHint =>
      'Når telefonen er tilsluttet, kan du trykke to gange på Omis knap for at starte eller sætte optagelsen på pause.';

  @override
  String get deviceOnboardingDoubleTapTitle => 'Tilpas dobbelttryk';

  @override
  String get deviceOnboardingEndConversation => 'Afslut samtale';

  @override
  String get deviceOnboardingEndConversationDesc => 'Gemmer denne samtale og starter en ny';

  @override
  String get deviceOnboardingMuteUnmute => 'Slå lyd fra / til';

  @override
  String get deviceOnboardingMuteUnmuteDesc => 'Slå mikrofonen til eller fra';

  @override
  String get deviceOnboardingStarConversation => 'Stjernemarkér igangværende samtale';

  @override
  String get deviceOnboardingStarConversationDesc => 'Markér samtalen som vigtig';

  @override
  String get deviceOnboardingSingleTapHint => 'Det var ét enkelt tryk – prøv at trykke to gange hurtigt!';

  @override
  String get deviceOnboardingTryDoubleTap => 'Prøv det nu! Dobbelttryk på din Omi';

  @override
  String get deviceOnboardingContinue => 'Fortsæt';

  @override
  String get deviceOnboardingFinish => 'Afslut';

  @override
  String get deviceOnboardingIntroTitle => 'Lær din Omi at kende';

  @override
  String get deviceOnboardingIntroSubtitle => 'En kort, praktisk rundvisning.';

  @override
  String get deviceOnboardingIntroDuration => 'Ca. 2 minutter';

  @override
  String quoteJumpToTime(String duration) {
    return 'Gå til $duration';
  }

  @override
  String get quoteShowSources => 'Vis kilder';

  @override
  String get jumpToLatestMessage => 'Gå til nyeste besked';

  @override
  String get latest => 'Nyeste';

  @override
  String get flashFirmware => 'Flash firmware';

  @override
  String get pendantRecordingTitle => 'Optager på vedhænget';

  @override
  String get pendantRecordingNote =>
      'Dit vedhæng optager af sig selv. Optagelser synkroniseres til din telefon, mens appen er åben.';

  @override
  String get pendantSyncingRecordings => 'Synkroniserer optagelser fra dit vedhæng…';

  @override
  String pendantMinutesStored(int minutes) {
    return '~$minutes min gemt';
  }

  @override
  String get pendantStorageAlmostFull => 'Vedhængets lager er næsten fuldt — hold appen åben for at synkronisere.';

  @override
  String get connectRayBanMeta => 'Forbind Ray-Ban Meta';

  @override
  String get raybanMetaSetupDescription =>
      'Brug dine Ray-Ban Meta-briller som din Omi-optageenhed til samtaler og visuel kontekst. Omi åbner Meta AI-appen for at forbinde dine briller.';

  @override
  String get raybanMetaOpenMetaAI => 'Forbind via Meta AI';

  @override
  String get raybanMetaWaitingForMetaAI => 'Fuldfør forbindelsen i Meta AI-appen, og kom så tilbage hertil.';

  @override
  String get raybanMetaCheckAgain => 'Tjek igen';

  @override
  String get raybanMetaAllowCamera => 'Tillad kamera på briller';

  @override
  String get raybanMetaCameraExplanation =>
      'Omi bruger dine brillers kamera til at føje billeder til dine samtaler. Du kan springe dette over og kun bruge lyd.';

  @override
  String get raybanMetaSkipForNow => 'Spring over for nu';

  @override
  String get raybanMetaAudioOnlyTitle => 'Ray-Ban Meta kun-lyd-tilstand';

  @override
  String get raybanMetaAudioOnlyExplanation =>
      'Denne version af Omi kan bruge dine brillers mikrofon via Bluetooth. Billedoptagelse kræver Meta-udviklerversionen af Omi.';

  @override
  String get raybanMetaMusicPauseNote => 'Musik på din telefon sættes på pause, mens brillernes mikrofon er i brug.';

  @override
  String get raybanMetaContinue => 'Fortsæt';

  @override
  String get raybanMetaCapturePhoto => 'Tag billede';

  @override
  String get raybanMetaPhotoRequested => 'Billede anmodet — det vises i din samtale.';

  @override
  String get raybanMetaMicrophoneReady => 'Mikrofon klar';

  @override
  String get raybanMetaImageCaptureReady => 'Billedoptagelse klar';

  @override
  String get raybanMetaImageCaptureUnavailable => 'Ikke tilgængelig i kun-lyd-tilstand';

  @override
  String get raybanMetaCamera => 'Kamera';

  @override
  String errorConnectingRayBanMeta(String error) {
    return 'Fejl ved forbindelse til Ray-Ban Meta: $error';
  }

  @override
  String get deviceStorageTitle => 'Enhedens lager';

  @override
  String deviceStoragePercentFull(int percent) {
    return '$percent% fyldt';
  }

  @override
  String deviceStorageUsedOfTotal(String used, String total) {
    return '$used af $total brugt';
  }

  @override
  String deviceStorageFree(String free) {
    return '$free ledig';
  }

  @override
  String get deviceStorageNearlyFull => 'Enheden er næsten fuld — synkronisér for at frigøre plads.';

  @override
  String get phoneMicOfflineFallbackMessage =>
      'Ingen forbindelse – der optages lokalt. Det bliver transskriberet, når du er online igen.';

  @override
  String get dataEncryptedBanner =>
      'Dine data er som standard sikret med stærk kryptering, og du bestemmer, hvordan de opbevares og bruges.';

  @override
  String get sttModelAccuracy => 'Nøjagtighed';

  @override
  String get whisperModelSizeBase => 'Basis';

  @override
  String get cloudTranscription => 'Cloud-transskription';

  @override
  String get sttProviderDeepgram => 'Deepgram';

  @override
  String get deleteOnDeviceModel => 'Slet model';

  @override
  String get deleteOnDeviceModelConfirm => 'Slet denne model?';

  @override
  String get onDeviceModelDownloaded => 'Downloadet';

  @override
  String get sttModelFaster => 'Hurtigere';

  @override
  String get sttFilterAuto => 'Automatisk';

  @override
  String get sttModelHigher => 'Højere';

  @override
  String get whisperModelSizeLarge => 'Stor';

  @override
  String get sttModelLower => 'Lavere';

  @override
  String get whisperModelSizeMedium => 'Mellem';

  @override
  String get onDeviceModelDeleted => 'Model slettet';

  @override
  String get onDeviceModelDownloadFailed => 'Download af model mislykkedes';

  @override
  String get onDeviceModelDownloadFailedDesc => 'Whisper-modellen kunne ikke downloades. Prøv igen.';

  @override
  String get onDeviceModelDownloadSuccess => 'Model downloadet';

  @override
  String get onDeviceModelDownloadSuccessDesc => 'Whisper-modellen blev downloadet';

  @override
  String get onDeviceModelSize => 'Modelstørrelse';

  @override
  String get sttNone => 'Ingen';

  @override
  String get onDeviceTranscription => 'Transskription på enheden';

  @override
  String get onDeviceTranscriptionDesc => 'Transskription behandles lokalt på din enhed';

  @override
  String get sttModelSlower => 'Langsommere';

  @override
  String get whisperModelSizeSmall => 'Lille';

  @override
  String get sttProviderSoniox => 'Soniox';

  @override
  String get speechToTextProvider => 'Tale-til-tekst-udbyder';

  @override
  String get speechToTextProviderDesc => 'Vælg den tjeneste, der bruges til transskription';

  @override
  String get sttProviderSpeechmatics => 'Speechmatics';

  @override
  String get sttModelSpeed => 'Hastighed';

  @override
  String get whisperModelSizeTiny => 'Meget lille';

  @override
  String get transcriptionLanguage => 'Transskriptionssprog';

  @override
  String get transcriptionLanguageDesc => 'Vælg sproget til taletransskription';

  @override
  String get whisperModel => 'Whisper-model';

  @override
  String get whisperModelDesc => 'Vælg model til transskription på enheden';

  @override
  String get downgradeToFreemiumTitle => 'Nedgrader til gratis abonnement?';

  @override
  String get downgradeLimitationsHeading => 'Du vil opleve disse begrænsninger:';

  @override
  String get downgradeLimitBattery => '7 gange højere batteriforbrug';

  @override
  String get downgradeLimitQuality => '30 % dårligere transskriptionskvalitet';

  @override
  String get downgradeLimitDelay => '5-7 sekunders forsinkelse';

  @override
  String get downgradeLimitSpeakers => 'Kan ikke identificere talere';

  @override
  String get downgradeAnyway => 'Nedgrader alligevel';

  @override
  String get googleCalendarNotConnected => 'Google Kalender ikke forbundet';

  @override
  String get googleCalendarConnectPrompt =>
      'Forbind din Google Kalender for at knytte samtaler til kalenderbegivenheder.';

  @override
  String linkedToEvent(String title) {
    return 'Knyttet til »$title«';
  }

  @override
  String get failedToLinkCalendarEvent => 'Kunne ikke tilknytte kalenderbegivenhed';

  @override
  String get thanksForYourFeedback => 'Tak for din feedback!';

  @override
  String get copyMessage => 'Kopiér besked';

  @override
  String get searchSettings => 'Søg i indstillinger';

  @override
  String get errorLoadingAudio => 'Fejl ved indlæsning af lyd';

  @override
  String get rayBanMetaMicPickerTitle => 'Vælg din Ray-Ban Meta-mikrofon';

  @override
  String get rayBanMetaMicPickerDescription =>
      'Vælg Bluetooth-mikrofonen til dine briller. Musik sættes på pause, mens Omi bruger den.';

  @override
  String get rayBanMetaMicPickerEmpty =>
      'Der blev ikke fundet nogen Bluetooth-mikrofoner. Tilslut dine briller i iPhone-indstillinger, og prøv igen.';

  @override
  String get rayBanMetaMicPickerLoadError =>
      'Bluetooth-mikrofonerne kunne ikke indlæses. Kontrollér, at Bluetooth er slået til, og prøv igen.';

  @override
  String get rayBanMetaMicPickerConnectError =>
      'Der kunne ikke oprettes forbindelse til mikrofonen. Sørg for, at den er tilsluttet i iPhone-indstillinger.';

  @override
  String get syncStatusTooOld => 'For gammel til at synkronisere — Omi kan ikke acceptere den';

  @override
  String get planSheetChooseYourPlan => 'Vælg den plan, der passer til dig.';

  @override
  String get availableOnMacMobileWeb => 'Tilgængelig på Mac, mobil og web';

  @override
  String get popularBadge => 'POPULÆR';

  @override
  String get worksOnDesktop => 'Virker på computer';

  @override
  String get noDesktopAccess => 'Virker ikke på computer';

  @override
  String annualBillingSummary(int months, String price) {
    return '$months måneder / $price';
  }

  @override
  String monthsFreeBadge(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count måneder gratis',
      one: '1 måned gratis',
    );
    return '$_temp0';
  }

  @override
  String get freemiumLimitsIntro => 'Omi er gratis, men gratisversionen har begrænsninger, der påvirker din oplevelse:';

  @override
  String get downgradeLimitDelayNotRealTime => '5-7 sekunders forsinkelse (ikke i realtid)';

  @override
  String get downgradeToFreemiumAction => 'Skift til gratisversionen';

  @override
  String get getFreeUnlimitedAccess => 'Få Omi Pro gratis';

  @override
  String get shareDataForTraining => 'Del data til træning';

  @override
  String get yourRequestUnderReview => 'Din anmodning er under behandling';

  @override
  String get accountCutoverUpdateRequiredTitle => 'Opdatering påkrævet';

  @override
  String get accountCutoverUpdateRequiredMessage =>
      'Installer den seneste Omi-app for at fortsætte efter kontomigreringen.';

  @override
  String get accountCutoverMigrationInProgressTitle => 'Migrering i gang';

  @override
  String get accountCutoverMigrationInProgressMessage =>
      'Din konto migreres. Produktfunktioner er sat på pause, indtil migreringen er færdig.';

  @override
  String get accountCutoverMigrationRollbackMessage =>
      'Din konto er under vedligeholdelse efter en migrerings-rollback. Nyere data kan være isoleret.';

  @override
  String get accountCutoverOpenStore => 'Åbn butik';

  @override
  String chatScopeAbout(String title) {
    return 'Om: $title';
  }

  @override
  String get askAboutThisConversation => 'Spørg om dette';

  @override
  String get sendRawAudioToOmi => 'Send rå lyd til Omi';

  @override
  String get sendRawAudioToOmiDescription =>
      'Slår du dette fra, sendes der ikke længere en kopi af lyden i realtid sammen med din udbyders transskription. Stemmespørgsmål og andre funktioner kan stadig sende lyd til Omi.';

  @override
  String get findDevice => 'Find';

  @override
  String get diagnosticsShareFailed => 'Diagnostikken kunne ikke deles. Prøv igen.';

  @override
  String get appDisabledTitle => 'Denne app er deaktiveret og kan ikke installeres.';

  @override
  String get appDisabledWebhookFailures => 'Dens endpoint fejlede 72 timer i træk, så leveringerne blev stoppet.';

  @override
  String get appDisabledGeneric => 'Den blev deaktiveret af Omi.';

  @override
  String get appDisabledOwnerHint => 'Ret endpointet først — genaktivering tjekker hver konfigureret URL igen.';

  @override
  String get appReEnable => 'Genaktivér';

  @override
  String get appReEnableFailedTitle => 'Kunne ikke genaktivere';

  @override
  String get appReEnableFailedBody => 'Denne app kunne ikke genaktiveres. Prøv igen.';

  @override
  String appDisabledOn(String date) {
    return 'Deaktiveret den $date.';
  }

  @override
  String appDisabledLastError(String error) {
    return 'Seneste fejl: $error.';
  }

  @override
  String get prerecordedTranscript => 'Forudoptaget';

  @override
  String get pendantRecordingSyncBlocked =>
      'Din Pendant optager stadig, så den gemte lyd kan ikke overføres. Tryk på Pendantens knap for at stoppe optagelsen, og synkroniser igen.';

  @override
  String get pendantFullSyncBlocked =>
      'Din Pendants lager er fuldt, og den er stadig i optagetilstand, så den gemte lyd kan ikke overføres. Tryk på Pendantens knap for at stoppe optagelsen, og synkroniser derefter igen.';

  @override
  String speechProfileOwnerTitle(String name) {
    return 'Stemmeprofil for $name';
  }

  @override
  String get play => 'Afspil';

  @override
  String get redo => 'Optag igen';

  @override
  String get answerWithYourVoice => 'Svar med din stemme:';

  @override
  String get speechProfileTopicLocation => 'Hvor bor du?';

  @override
  String get speechProfileTopicWork => 'Hvad arbejder du med?';

  @override
  String get speechProfileTopicGoal => 'Hvad er dit langsigtede mål?';

  @override
  String get transcriptionNoAudio => 'Transskription modtager ikke lyd';

  @override
  String get tapPlusToStartRecording => 'Tryk på optageknappen for at starte optagelsen';

  @override
  String get chatBlockTask => 'Opgave';

  @override
  String get chatBlockGoal => 'Mål';

  @override
  String get chatBlockConversation => 'Samtale';

  @override
  String get chatBlockMemory => 'Minde';

  @override
  String get chatBlockPerson => 'Person';

  @override
  String get chatBlockUndone => 'Fortrudt';

  @override
  String get chatBlockUndoFailed => 'Ændringen kunne ikke fortrydes';

  @override
  String get chatBlockQuestion => 'Spørgsmål';

  @override
  String get chatBlockOpenInGoals => 'Åbn i Mål';

  @override
  String get chatBlockOpenConversation => 'Åbn samtale';

  @override
  String get chatBlockOpenInMemories => 'Åbn i Minder';

  @override
  String get chatBlockUnavailable => 'Ikke længere tilgængelig';

  @override
  String get chatBlockRecommendedNextSteps => 'Anbefalede næste trin';

  @override
  String get couldNotLoadMemories => 'Kunne ikke indlæse minder';

  @override
  String get couldNotLoadKnowledgeGraph => 'Kunne ikke indlæse vidensgrafen';

  @override
  String get speechToTextUnavailableDesc =>
      'Tale til tekst er ikke tilgængelig lige nu. Kontrollér din internetforbindelse og enhedens indstillinger for talegenkendelse, og prøv igen.';

  @override
  String get speechProfileEnrollmentPrompt =>
      'Så Omi ved, hvilken stemme der er din — tal om hvad som helst i cirka 5 sekunder.';

  @override
  String get home => 'Hjem';

  @override
  String get failedToUpdateBaselineStatus => 'Kunne ikke opdatere dette minde. Prøv igen.';

  @override
  String get unstarConversation => 'Fjern stjerne fra samtale';

  @override
  String get moreOptions => 'Flere indstillinger';

  @override
  String get filterByDate => 'Filtrer efter dato';

  @override
  String get memoryGraph => 'Hukommelsesgraf';

  @override
  String voiceRecognitionStatus(String status) {
    String _temp0 = intl.Intl.selectLogic(
      status,
      {
        'ready': 'Stemmen er klar til genkendelse',
        'saved_sample_awaiting_embedding': 'Prøve gemt, afventer stemmebehandling',
        'not_learned': 'Stemmen er ikke lært',
        'other': 'Stemmestatus ukendt',
      },
    );
    return '$_temp0';
  }

  @override
  String get tagSpeakerIncludingLaterSpeech => 'Mærk også senere tale fra denne taler';

  @override
  String get updateSummaryWithNewNames => 'Opdater resuméet med de nye navne';

  @override
  String get syncStatusUnsupportedAudio => 'Lyden kunne ikke læses — kan ikke synkroniseres';

  @override
  String chatStarterPrompt(String kind) {
    String _temp0 = intl.Intl.selectLogic(
      kind,
      {
        'capabilities': 'Hvad kan du gøre for mig?',
        'goal': 'Hjælp mig med at sætte et mål',
        'activity': 'Opsummer mine seneste aktiviteter',
        'improve': 'Hvordan kan jeg blive bedre?',
        'other': '',
      },
    );
    return '$_temp0';
  }

  @override
  String get nextWeek => 'Næste uge';

  @override
  String get clearSearch => 'Ryd søgning';

  @override
  String get filterBySpeaker => 'Filtrer efter taler';

  @override
  String get notNow => 'Ikke nu';

  @override
  String get discard => 'Kassér';

  @override
  String get keepEditing => 'Fortsæt redigering';

  @override
  String get discardChangesTitle => 'Kassér ændringer?';

  @override
  String get discardChangesMessage => 'Dine ikke-gemte ændringer går tabt.';

  @override
  String get pause => 'Pause';

  @override
  String deleteConversationsTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Slet $count samtaler?',
      one: 'Slet 1 samtale?',
    );
    return '$_temp0';
  }

  @override
  String get deleteConversationsMessage =>
      'Tilknyttede opgaver, lydoptagelser og minder slettes også. Minder, du har skrevet eller redigeret, bevares.';

  @override
  String conversationsDeletedCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count samtaler slettet',
      one: '1 samtale slettet',
    );
    return '$_temp0';
  }

  @override
  String conversationsMovedCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count samtaler flyttet',
      one: '1 samtale flyttet',
    );
    return '$_temp0';
  }

  @override
  String get failedToMoveConversations => 'Samtalerne kunne ikke flyttes';

  @override
  String discardedConversationTitle(String duration) {
    return 'Kasseret · $duration';
  }

  @override
  String get noConversationsHeroMessage =>
      'Samtaler, du optager, vises her. Tryk på optageknappen på Hjem for at optage din første.';

  @override
  String get conversationMap => 'Samtalekort';

  @override
  String conversationCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count samtaler',
      one: '1 samtale',
    );
    return '$_temp0';
  }

  @override
  String taskCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count opgaver',
      one: '1 opgave',
    );
    return '$_temp0';
  }

  @override
  String get skipBack10Seconds => '10 sekunder tilbage';

  @override
  String get skipForward10Seconds => '10 sekunder frem';

  @override
  String get failedToShareRecap => 'Opsummeringen kunne ikke deles';

  @override
  String get captureOfflineBuffering => 'Offline, bufferlagrer';

  @override
  String captureOfflineBufferingFor(int minutes) {
    return 'Offline, bufferlagrer · $minutes min';
  }

  @override
  String get memoryDetailsTitle => 'Minde';

  @override
  String get editMemoryTitle => 'Rediger minde';

  @override
  String get newMemoryTitle => 'Nyt minde';

  @override
  String get memoryReadOnlyHint => 'Dette minde gemmes som historik og kan ikke redigeres.';

  @override
  String get openConversation => 'Åbn samtale';

  @override
  String get memoryGraphTitle => 'Mindegraf';

  @override
  String get memoryReviewTitle => 'Det har jeg lært i dag';

  @override
  String get memoryReviewRight => 'Rigtigt';

  @override
  String get memoryReviewWrong => 'Forkert';

  @override
  String get memoryReviewFix => 'Ret';

  @override
  String get memoryReviewConfirmed => 'Bekræftet.';

  @override
  String get memoryReviewDropped => 'Fjernet fra dine minder.';

  @override
  String get memoryReviewUpdated => 'Opdateret.';

  @override
  String get memoryReviewSaveFailed => 'Kunne ikke gemme, prøv igen';

  @override
  String get indentTask => 'Indryk';

  @override
  String get outdentTask => 'Ryk ud';

  @override
  String get goalDeleted => 'Mål slettet';

  @override
  String get sharedTasksAcceptFailed =>
      'Opgaverne kunne ikke accepteres. Du har muligvis allerede accepteret denne deling.';

  @override
  String get pausePlayback => 'Pause';

  @override
  String get deleteSample => 'Slet prøve';

  @override
  String get deletePersonTitle => 'Slet person?';

  @override
  String get deletePersonLabel => 'Slet person';

  @override
  String get noPeopleYet => 'Ingen personer endnu';

  @override
  String deleteTasksTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Slet $count opgaver?',
      one: 'Slet 1 opgave?',
    );
    return '$_temp0';
  }

  @override
  String tasksCountLabel(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count opgaver',
      one: '1 opgave',
    );
    return '$_temp0';
  }

  @override
  String homeUnresolvedTasks(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Du har $count uafsluttede opgaver',
      one: 'Du har 1 uafsluttet opgave',
    );
    return '$_temp0';
  }

  @override
  String sharedTasksAdded(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count opgaver føjet til din liste',
      one: '1 opgave føjet til din liste',
    );
    return '$_temp0';
  }

  @override
  String sharedTasksAddButton(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Tilføj $count opgaver',
      one: 'Tilføj 1 opgave',
    );
    return '$_temp0';
  }

  @override
  String sharedTasksTitle(String name, int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count opgaver',
      one: '1 opgave',
    );
    return '$name delte $_temp0';
  }

  @override
  String exportedToPlatform(String platform) {
    return 'Eksporteret til $platform';
  }

  @override
  String taskDueDate(String date) {
    return 'Forfalder $date';
  }

  @override
  String get linkEvent => 'Tilknyt begivenhed';

  @override
  String get noCalendarEventsNearby => 'Der blev ikke fundet nogen kalenderbegivenheder omkring dette tidspunkt.';

  @override
  String get suggestedEvent => 'Foreslået';

  @override
  String get openInGoogleCalendar => 'Åbn i Google Kalender';

  @override
  String get shareWithAttendees => 'Del med deltagere';

  @override
  String get unlinkCalendarEvent => 'Fjern tilknytning til begivenhed';

  @override
  String meetingNotesSubject(String title) {
    return 'Noter: $title';
  }

  @override
  String get previousResult => 'Forrige resultat';

  @override
  String get nextResult => 'Næste resultat';

  @override
  String get playFromHere => 'Afspil herfra';

  @override
  String get shareConversationQuestion => 'Del samtale?';

  @override
  String get conversationTasksEmptyMessage => 'Opgaver fra denne samtale vises her.';

  @override
  String get noPendingTasks => 'Ingen ventende opgaver';

  @override
  String nCompleted(int count) {
    return '$count fuldført';
  }

  @override
  String get identifySpeaker => 'Identificer taler';

  @override
  String get couldNotLoadCheckout => 'Betalingssiden kunne ikke indlæses. Tjek din forbindelse, og prøv igen.';

  @override
  String get phoneFreeCallLimitReached => 'Den månedlige grænse for gratis opkald er nået. Den nulstilles næste måned.';

  @override
  String get couldNotLoadImportHistory => 'Importhistorikken kunne ikke indlæses';

  @override
  String get phoneCallButton => 'Ring op';

  @override
  String get searchContacts => 'Søg i kontakter';

  @override
  String get phoneContactsAccessTitle => 'Tillad adgang til kontakter';

  @override
  String get phoneSelectCountryTitle => 'Vælg land';

  @override
  String get phoneNoVerifiedNumbersTitle => 'Ingen bekræftede numre';

  @override
  String get phoneNoVerifiedNumbersMessage => 'Bekræft dit nummer for at ringe via Omi.';

  @override
  String get phoneDeleteNumberFailed => 'Nummeret kunne ikke slettes';

  @override
  String get forgetDeviceConfirmTitle => 'Glem enhed?';

  @override
  String get forgetDeviceConfirmMessage => 'Omi holder op med at oprette forbindelse til denne enhed.';

  @override
  String get deviceForgottenMessage => 'Enhed glemt';

  @override
  String get unpairDeviceConfirmTitle => 'Ophæv parring af enhed?';

  @override
  String get rollBack => 'Rul tilbage';

  @override
  String dataRateKbps(String rate) {
    return '$rate kbps';
  }

  @override
  String get diagnosticsExportTitle => 'Omi-enhedsdiagnostik';

  @override
  String get diagnosticsFailBadge => 'Mislykket';

  @override
  String diagnosticsReconnectedIn(String duration) {
    return 'genforbundet efter $duration';
  }

  @override
  String timeCompactDays(int count) {
    return '${count}d';
  }

  @override
  String durationAgo(String duration) {
    return '$duration siden';
  }

  @override
  String get sttLanguageFollowsPrimary => 'Følger dit primære sprog';

  @override
  String get creatorPayouts => 'Udbetalinger til skabere';

  @override
  String get sttLanguageOverride => 'Tilsidesæt';

  @override
  String get sttUsePrimaryLanguage => 'Brug primært sprog';

  @override
  String sttPrimaryLanguageUnsupported(String language, String fallback) {
    return 'Denne udbyder understøtter ikke $language, så den bruger $fallback.';
  }

  @override
  String deviceRamBelowMinimum(String ram) {
    return 'Registreret RAM: $ram GB. Anbefalet minimum: 4 GB.';
  }

  @override
  String olderIphoneModelDetected(String model) {
    return 'Registreret model: $model (ældre end iPhone XS). Genkendelse på enheden kan være langsommere.';
  }

  @override
  String get copyLogs => 'Kopiér logfiler';

  @override
  String get openProviderDocs => 'Åbn dokumentation';

  @override
  String get getApiKey => 'Hent API-nøgle';

  @override
  String get showApiKey => 'Vis API-nøgle';

  @override
  String get hideApiKey => 'Skjul API-nøgle';

  @override
  String removeVocabularyWord(String word) {
    return 'Fjern $word';
  }

  @override
  String vocabularyWordCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count ord',
      one: '1 ord',
    );
    return '$_temp0';
  }

  @override
  String phoneFreeCallsRemaining(int remaining, int limit) {
    return '$remaining af $limit gratis opkald tilbage denne måned';
  }

  @override
  String phoneFreeCallsRemainingWithMax(int remaining, int limit, int minutes) {
    return '$remaining af $limit gratis opkald tilbage denne måned · op til $minutes min hver';
  }

  @override
  String get appCreators => 'App-skabere';

  @override
  String get homeScreen => 'Startskærm';

  @override
  String get phoneCalls => 'Telefonopkald';

  @override
  String get vadGate => 'VAD Gate';

  @override
  String get vadGateDescription => 'Springer stille lyd over før transskription for at sænke omkostningerne.';

  @override
  String get flashCustomFirmware => 'Installer brugerdefineret firmware';

  @override
  String get flashCustomFirmwareDescription => 'Installer egne firmware-builds';

  @override
  String get selectFirmwareZip => 'Vælg firmware-ZIP-fil';

  @override
  String get customFirmwareWarning =>
      'Brugerdefineret firmware kan gøre enheden ubrugelig. Sørg for, at det er et gyldigt Omi-firmwarebuild, og afbryd ikke forbindelsen under opdateringen.';

  @override
  String get firmwareFlashed => 'Firmware installeret';

  @override
  String get deviceWillRestart => 'Enheden genstarter.';

  @override
  String get exportFailedTryAgain => 'Eksporten mislykkedes. Prøv igen.';

  @override
  String firmwareFlashTarget(String deviceName) {
    return 'Enhed: $deviceName';
  }

  @override
  String get keepSubscription => 'Behold abonnement';

  @override
  String get couldNotLoadPage => 'Siden kunne ikke indlæses. Tjek din forbindelse, og prøv igen.';

  @override
  String leaveFlowStepOf(int current, int total) {
    return 'Trin $current af $total';
  }

  @override
  String get sharedTasksLinkExpired => 'Disse delte opgaver blev ikke fundet, eller linket er udløbet.';

  @override
  String get sharedTasksUnknownSender => 'Nogen';

  @override
  String get allow => 'Tillad';

  @override
  String get permissionAllowed => 'Tilladt';

  @override
  String get permissionBlockedHint => 'Slået fra i Indstillinger. Tillad det der for at bruge dette.';

  @override
  String get useDifferentAccount => 'Brug en anden konto';

  @override
  String onboardingStepOf(int current, int total) {
    return 'Trin $current af $total';
  }

  @override
  String get onboardingCompleteMessage =>
      'Lad Omi køre i et par dage. Dine samtaler, minder og opgaver begynder at udfylde sig.';

  @override
  String get cantFindDeviceHint =>
      'Kan du ikke finde din enhed? Sørg for, at den er tændt og tæt på din telefon, og søg igen.';

  @override
  String get scanAgain => 'Søg igen';

  @override
  String get howToPair => 'Sådan parrer du';

  @override
  String get contactSupportAction => 'Kontakt support';

  @override
  String deviceOfflineWakeHint(String deviceName) {
    return '$deviceName er offline. Tryk på knappen for at vække den, og prøv igen.';
  }

  @override
  String batteryLevelSemantics(int level) {
    return 'Batteri $level %';
  }

  @override
  String get updateOmiGlassFirmware => 'Opdater OmiGlass-firmware';

  @override
  String get deviceConnecting => 'Opretter forbindelse…';

  @override
  String get recordOptionsTip => 'Tip: tryk på pilen på optageknappen for at optage et telefonopkald.';

  @override
  String get firmwareUpdateFailedTitle => 'Opdateringen mislykkedes';

  @override
  String get firmwareUpdateFailedMessage =>
      'Opdateringen blev ikke færdig. Din enhed kører stadig den nuværende firmware og er sikker at bruge. Hold den opladet og tæt på telefonen, og prøv igen.';

  @override
  String get firmwareDownloadFailedMessage =>
      'Opdateringen kunne ikke hentes, og din enhed er ikke ændret. Tjek din internetforbindelse, og prøv igen.';

  @override
  String get firmwareBatteryUnavailable =>
      'Batteriniveauet er ikke tilgængeligt endnu. Vent et øjeblik, og tilslut igen, hvis det fortsætter.';

  @override
  String firmwareBatteryTooLow(int level) {
    return 'Batteriet er på $level %. Oplad enheden til mindst 30 %, før du opdaterer.';
  }

  @override
  String get startUpdate => 'Start opdatering';

  @override
  String get otaNotSupported => 'Denne firmware kan ikke opdateres via Wi-Fi.';

  @override
  String otaConnectFailed(String deviceName) {
    return 'Kunne ikke oprette forbindelse til $deviceName. Hold den tændt og tæt på, og prøv igen.';
  }

  @override
  String get otaUpdateUnavailable => 'Denne opdatering er ikke tilgængelig lige nu. Prøv igen senere.';

  @override
  String get otaStarting => 'Starter opdatering…';

  @override
  String get otaStartFailed => 'Opdateringen kunne ikke startes. Tjek Wi-Fi-navn og adgangskode, og prøv igen.';

  @override
  String otaRebooting(String deviceName) {
    return '$deviceName genstarter med den nye firmware.';
  }

  @override
  String get otaUpdateCancelled => 'Opdateringen er annulleret';

  @override
  String get cancelUpdate => 'Annuller opdatering';

  @override
  String get otaKeepNearby => 'Hold enheden tændt og tæt på under opdateringen, og luk ikke appen.';

  @override
  String get otaWifiConnecting => 'Opretter forbindelse til Wi-Fi…';

  @override
  String get otaWifiConnected => 'Forbundet til Wi-Fi';

  @override
  String get otaWifiFailed => 'Kunne ikke oprette forbindelse til Wi-Fi. Tjek netværksnavn og adgangskode.';

  @override
  String get otaDownloadFailed => 'Download af firmware mislykkedes. Tjek Wi-Fi-forbindelsen, og prøv igen.';

  @override
  String get otaInstallFailed => 'Installationen mislykkedes. Din enhed kører stadig den nuværende firmware.';

  @override
  String otaUpdatedMessage(String deviceName) {
    return '$deviceName er opdateret og genstarter af sig selv.';
  }

  @override
  String get showPassword => 'Vis adgangskode';

  @override
  String get hidePassword => 'Skjul adgangskode';

  @override
  String get appNotFoundOrRemoved => 'Denne app er ikke længere tilgængelig';

  @override
  String get startupFailedTitle => 'Omi kunne ikke starte';

  @override
  String get startupFailedMessage => 'Noget gik galt, mens Omi startede. Tjek din forbindelse, og prøv derefter igen.';

  @override
  String get startupFailedConfigMessage =>
      'Denne udgave af Omi har et konfigurationsproblem. Det er ikke et problem med din enhed. Kontakt support, og medtag oplysningerne nedenfor.';

  @override
  String get discardRecordingTitle => 'Kassér optagelsen?';

  @override
  String get discardRecordingMessage => 'Din stemmeprøve er ikke gemt endnu. Hvis du forlader nu, bliver den kasseret.';

  @override
  String get keepRecording => 'Fortsæt optagelse';

  @override
  String get view => 'Vis';

  @override
  String appDataAccessTitle(String appName) {
    return 'Giv $appName adgang?';
  }

  @override
  String appDataAccessMessage(String appName) {
    return '$appName modtager dine samtaler, minder og optagelser på udviklerens server. Omi er ikke ansvarlig for, hvordan dataene bruges der.';
  }

  @override
  String appDisabledNamed(String appName) {
    return '$appName er slået fra';
  }

  @override
  String appRatingCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count bedømmelser',
      one: '1 bedømmelse',
    );
    return '$_temp0';
  }

  @override
  String previewImageLabel(int index, int total) {
    return 'Skærmbillede $index af $total';
  }

  @override
  String chatWithApp(String appName) {
    return 'Chat med $appName';
  }

  @override
  String appSettingsLabel(String appName) {
    return 'Indstillinger for $appName';
  }

  @override
  String get appOptions => 'Appindstillinger';

  @override
  String get cancelSubscriptionKeepAccessMessage =>
      'Du beholder adgangen til slutningen af den nuværende faktureringsperiode.';

  @override
  String get chatSendMessage => 'Send besked';

  @override
  String get chatAddAttachment => 'Tilføj vedhæftning';

  @override
  String get removeAttachment => 'Fjern vedhæftning';

  @override
  String get chatRemoveSelectedText => 'Fjern citeret tekst';

  @override
  String get chatOfflineHint => 'Du er offline. Opret forbindelse igen for at sende beskeder.';

  @override
  String get chatReplyFailed => 'Omi kunne ikke svare. Tjek din forbindelse, og prøv igen.';

  @override
  String disableAppNamed(String appName) {
    return 'Slå $appName fra';
  }

  @override
  String get whatWentWrong => 'Hvad gik galt?';

  @override
  String get selectAReason => 'Vælg en årsag';

  @override
  String get submit => 'Send';

  @override
  String get feedbackReasonTooVerbose => 'For omstændeligt';

  @override
  String get feedbackReasonIncorrect => 'Forkert eller opdigtet';

  @override
  String get feedbackReasonNotHelpful => 'Ikke nyttigt eller irrelevant';

  @override
  String get feedbackReasonIgnoredInstructions => 'Fulgte ikke instruktionerne';

  @override
  String get additionalFeedbackOptional => 'Yderligere feedback (valgfrit)';

  @override
  String get helpful => 'Nyttigt';

  @override
  String daySummaryForDate(String date) {
    return 'Dagens resumé · $date';
  }

  @override
  String get chatStarterYesterday => 'Hvad lavede jeg i går?';

  @override
  String get chatStarterDoDifferently => 'Hvad kunne jeg gøre anderledes i dag?';

  @override
  String get chatStarterTeachMe => 'Kan du lære mig noget nyt?';

  @override
  String get thinking => 'Tænker';

  @override
  String get couldNotLoadWhatsNew => 'Kunne ikke indlæse nyhederne';

  @override
  String get githubRepositoryUrl => 'URL til GitHub-repository';

  @override
  String get githubRepositoryUrlHint => 'Link til appens kildekode-repository';

  @override
  String get triggerEvents => 'Udløsende hændelser';

  @override
  String get noAppsInCategoryYet => 'Ingen apps i denne kategori endnu';

  @override
  String get scopes => 'Omfang';

  @override
  String get aiAppGeneratorBannerTitle => 'Byg en app med AI med ét tryk';

  @override
  String get refreshManifest => 'Opdater manifest';

  @override
  String versionLabel(String version) {
    return 'Version $version';
  }

  @override
  String appUsersCount(int count) {
    return '$count+ brugere';
  }

  @override
  String get discovery => 'Opdagelse';

  @override
  String get chatBlockShowMore => 'Vis mere';

  @override
  String get chatBlockShowLess => 'Vis mindre';

  @override
  String get triggerEvent => 'Udløserhændelse';

  @override
  String get webhookUrl => 'Webhook-URL';

  @override
  String get appHomeUrl => 'Appens startside-URL';

  @override
  String get authUrl => 'Godkendelses-URL';

  @override
  String get setupCompletedUrl => 'URL for fuldført opsætning';

  @override
  String get chatToolsManifestUrl => 'URL til chatværktøjsmanifest';

  @override
  String get invalidWebhookUrlError => 'Indtast en gyldig webhook-URL';

  @override
  String get githubRepositoryUrlRequired => 'GitHub-repository-URL er påkrævet';

  @override
  String get removeScreenshot => 'Fjern skærmbillede';

  @override
  String get addScreenshot => 'Tilføj skærmbillede';

  @override
  String get aiGenRegenerateIcon => 'Generér ikon igen';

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
  String get generateDescription => 'Generer beskrivelse';

  @override
  String get selectImageFileTitle => 'Vælg en billedfil';

  @override
  String get selectThumbnailImageTitle => 'Vælg et miniaturebillede';

  @override
  String get appIdNotFoundError => 'App-ID blev ikke fundet';

  @override
  String get manifestRefreshedSuccess => 'Manifest opdateret';

  @override
  String get manifestRefreshFailed => 'Kunne ikke opdatere manifest';

  @override
  String get captureRecordingsSheetTitle => 'Optagelser af denne samtale';

  @override
  String get captureRecordingSeparate => 'Adskil…';

  @override
  String get captureRecordingSeparateTitle => 'Adskil denne optagelse?';

  @override
  String captureRecordingSeparateMessage(String recording) {
    return '$recording vises som sin egen samtale og grupperes ikke med denne begivenhed igen.';
  }

  @override
  String get captureRecordingSeparateConfirm => 'Adskil';

  @override
  String get captureRecordingSeparateFailed => 'Kunne ikke adskille. Prøv igen.';

  @override
  String get captureRecordingOpenFailed => 'Kunne ikke åbne denne optagelse.';

  @override
  String get captureRecordingViewing => 'Du ser denne optagelse';

  @override
  String captureRecordedBy(String devices) {
    return 'Optaget af $devices';
  }

  @override
  String get captureSourceDesktop => 'Computer';

  @override
  String get renameConversation => 'Omdøb';

  @override
  String captureRecordingsCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count optagelser',
      one: '1 optagelse',
    );
    return '$_temp0';
  }

  @override
  String get captureSourcePendant => 'Vedhæng';

  @override
  String get conversationDeveloperTools => 'Udviklerværktøjer i samtaler';

  @override
  String get conversationDeveloperToolsDescription => 'Vis Kopiér samtale-id og Test prompt i samtalens menu';

  @override
  String participantsSummary(String name, int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count andre',
      many: '$count andre',
      few: '$count andre',
      one: '1 anden',
    );
    return '$name + $_temp0';
  }

  @override
  String get recordingAndTranscription => 'Optagelse og transskription';

  @override
  String get notificationsAndDisplay => 'Notifikationer og visning';

  @override
  String get helpAndAbout => 'Hjælp og om';

  @override
  String get speakerTagPromptTitle => 'Hjælp Omi med at genkende stemmer';

  @override
  String get speakerTagPromptIsThisYou => 'Var det dig?';

  @override
  String speakerTagPromptIsThisPerson(String name) {
    return 'Er det $name?';
  }

  @override
  String get speakerTagPromptWhoIsThis => 'Hvem er det?';

  @override
  String get speakerTagPromptThatsMe => 'Det er mig';

  @override
  String get speakerTagPromptNotMe => 'Ikke mig';

  @override
  String get speakerTagPromptSomeoneNew => 'En ny person';

  @override
  String get speakerTagPromptDontKnow => 'En, jeg ikke kender';

  @override
  String get speakerTagPromptNotSure => 'Ikke sikker';

  @override
  String get speakerTagPromptPlayClip => 'Afspil klip';

  @override
  String get speakerTagPromptSaveVoicesTitle => 'Husk stemmer fra personer, du navngiver';

  @override
  String get speakerTagPromptSaveVoicesBody =>
      'Omi gemmer en kort stemmeprøve, så den kan genkende dem næste gang. Du kan ændre det når som helst i Indstillinger.';

  @override
  String get speakerTagPromptThanks => 'Tak! Omi bliver bedre til at genkende stemmer.';

  @override
  String get speakerTagPromptNameHint => 'Personens navn';

  @override
  String get speakerTagPromptClipUnavailable => 'Kunne ikke afspille dette klip';

  @override
  String get speakerTagPromptAnswerFailed => 'Kunne ikke gemme. Prøv igen.';

  @override
  String get voiceSettingsAskToTag => 'Bed mig om at tagge stemmer';

  @override
  String get voiceSettingsAskToTagSubtitle => 'En gang imellem spørger Omi, hvem der talte i dine seneste samtaler';

  @override
  String get voiceSettingsSaveOthersSubtitle =>
      'Når du navngiver nogen, gemmer Omi en kort stemmeprøve, så den kan genkende dem næste gang';

  @override
  String get leaveBlank => 'Lad stå tomt';

  @override
  String get mcpOAuthSetup =>
      'På claude.ai skal du tilføje en brugerdefineret connector og indsætte server-URL\'en. Hvis Claude beder om et avanceret OAuth Client ID, skal du bruge værdien nedenfor og lade hemmeligheden stå tom — brug aldrig din MCP API-nøgle som OAuth-hemmelighed.';

  @override
  String get claudeCode => 'Claude Code';

  @override
  String get addToClaudeCodeConfig => 'Tilføj til ~/.claude.json';

  @override
  String get claudeDesktopConnectorSetup =>
      'På Claude Desktop → Settings → Connectors skal du tilføje en brugerdefineret connector og indsætte server-URL\'en. Hvis Claude beder om et avanceret OAuth Client ID, skal du bruge værdien nedenfor og lade hemmeligheden stå tom — brug aldrig din MCP API-nøgle som OAuth-hemmelighed.';

  @override
  String get transcriptionUnavailableRecordingContinues =>
      'Transskriptioner er utilgængelige, optagelsen fortsætter på enheden og behandles senere';

  @override
  String transcriptionsPendingFraction(int pending, int total) {
    return 'Transskriptioner i kø $pending/$total';
  }

  @override
  String get captureSourceCall => 'Opkald';

  @override
  String get captureSourcePhoneMic => 'Telefonmikrofon';

  @override
  String captureStatusWithSource(String status, String source) {
    return '$status · $source';
  }

  @override
  String get resume => 'Genoptag';

  @override
  String get finish => 'Afslut';

  @override
  String get pendantPausedResumesWhenYouFinish => 'Vedhæng på pause · fortsætter, når du afslutter';

  @override
  String get pendantIsListeningTitle => 'Dit vedhæng lytter';

  @override
  String get oneSourceAtATime => 'Omi optager fra én kilde ad gangen.';

  @override
  String get recordWithPhoneInstead => 'Optag med telefonen i stedet';

  @override
  String get pendantPausesUntilYouFinish => 'Vedhænget holder pause, til du afslutter';

  @override
  String get pendantPausesDuringCall => 'Vedhænget holder pause under opkaldet';

  @override
  String get keepUsingPendant => 'Fortsæt med vedhænget';

  @override
  String get recordWith => 'Optag med';

  @override
  String get moreWaysToRecord => 'Flere måder at optage på';

  @override
  String get openCall => 'Åbn opkald';

  @override
  String get captureRecoveryBannerTitle => 'Omi sender ikke lyd';

  @override
  String get phoneRecordingBlockedByPendantBatch =>
      'Stop Transcribe Later på din pendant, før du optager med telefonen.';

  @override
  String get captureNotTranscribing => 'Transskriberer ikke';

  @override
  String get captureAudioSavedTranscribesLater => 'Lyd gemt, transskriberes senere';

  @override
  String get captureBannerTryReconnect => 'Prøv at forbinde igen';

  @override
  String get captureBannerRetrySync => 'Prøv synkronisering igen';

  @override
  String get captureWedgeBleExplanation =>
      'Bluetooth-forbindelsen til din Omi er gået i stå, så lyden når ikke frem til appen. Omi optager videre på enheden og synkroniseres, når forbindelsen er tilbage. Prøv igen opretter forbindelsen igen; hvis det fortsat fejler, tjek din enhed under Indstillinger > Enhed.';

  @override
  String get captureConnecting => 'Forbinder…';

  @override
  String get captureNoAudioDetail => 'Pendanten er forbundet, men der når ingen lyd din telefon';

  @override
  String get captureIngressNeedsReconnect => 'Lyden når ikke appen — tilslut din Omi igen';

  @override
  String get captureIngressNeedsReconnectExplanation =>
      'Appen kan ikke længere modtage lyd fra Omi-enheden og kunne ikke gendanne forbindelsen automatisk. Frakobl og tilslut enheden igen — fra enhedsindstillingerne eller ved at slå den fra og til. Lyd, der er gemt på enheden, synkroniseres senere.';

  @override
  String get captureStillRecording => 'Optager stadig';

  @override
  String get captureMicInUseElsewhere => 'Mikrofonen bruges af en anden app';

  @override
  String get captureMicInterruptedDetail =>
      'Et opkald eller en anden app har overtaget mikrofonen, så Omi kan ikke høre lige nu. Omi fortsætter af sig selv, når mikrofonen er ledig. Alt optaget før dette er i sikkerhed.';

  @override
  String get captureCustomSttUnreachableDetail =>
      'Din egen tale-til-tekst-tjeneste kan ikke nås. Omi gemmer lyden på denne telefon og sender den, når tjenesten er tilbage. Intet går tabt.';

  @override
  String get captureStarting => 'Starter…';

  @override
  String get capturePhoneStorageFull => 'Telefonens lager er fuldt';

  @override
  String get captureStorageAlmostFull => 'Lageret er næsten fuldt';

  @override
  String participantsSummaryUncounted(String name) {
    return '$name og andre';
  }

  @override
  String get deviceOnboardingVoiceReplyTitle => 'Hør Omis svar';

  @override
  String get deviceOnboardingVoiceReplySample => 'Det er klaret. Dit næste møde begynder om tyve minutter.';

  @override
  String get deviceOnboardingAllSetTitle => 'Du er klar';

  @override
  String get deviceOnboardingAllSetSubtitle => 'Tryk på en række for at gennemgå eller ændre den.';

  @override
  String get deviceOnboardingAllSetSinglePressBadge => '1×';

  @override
  String get deviceOnboardingAllSetDoublePressBadge => '2×';

  @override
  String get deviceOnboardingVoiceReplySubtitle => 'Når du spørger med knappen, kan Omi læse sit svar højt.';

  @override
  String get deviceOnboardingVoiceReplyPreviewIdle => 'Hør dit sidste svar';

  @override
  String get deviceOnboardingVoiceReplyPreviewPlaying => 'Afspiller dit sidste svar...';

  @override
  String deviceOnboardingVoiceReplyPreviewThroughDevice(String device) {
    return 'Gennem $device';
  }

  @override
  String get deviceOnboardingVoiceReplyPreviewThroughPhoneSpeaker => 'Gennem telefonens højttaler';

  @override
  String get deviceOnboardingVoiceReplyPreviewThroughCurrentOutput => 'Gennem den aktuelle lydudgang';

  @override
  String get deviceOnboardingVoiceReplyOffDescription => 'Svarene bliver på skærmen. Der bliver ikke talt noget.';

  @override
  String get deviceOnboardingVoiceReplyHeadphonesDescription =>
      'Privat. Taler kun gennem AirPods, Bluetooth eller kablede hovedtelefoner.';

  @override
  String get deviceOnboardingVoiceReplyAlwaysDescription =>
      'Bruger telefonens højttaler, når der ikke er tilsluttet hovedtelefoner.';

  @override
  String get deviceOnboardingVoiceReplyStatusOff => 'Omi forbliver tavs. Svarene vises stadig i appen.';

  @override
  String deviceOnboardingVoiceReplyStatusHeadphonesConnected(String device) {
    return '$device tilsluttet. Omi vil tale her.';
  }

  @override
  String get deviceOnboardingVoiceReplyStatusHeadphonesDisconnected =>
      'Ingen høretelefoner tilsluttet. Omi forbliver tavs, indtil du tilslutter nogle.';

  @override
  String deviceOnboardingVoiceReplyStatusAlwaysHeadphones(String device) {
    return 'Afspiller gennem $device.';
  }

  @override
  String get deviceOnboardingVoiceReplyStatusAlwaysSpeaker => 'Spiller højt gennem telefonens højttaler.';

  @override
  String deviceOnboardingVoiceReplySettingsHint(String settings, String voiceResponse) {
    return 'Du kan til enhver tid ændre dette i $settings › $voiceResponse';
  }

  @override
  String deviceOnboardingAllSetReplayHint(String settings, String deviceSettings, String deviceTutorial) {
    return 'Gentag denne tur når som helst i $settings › $deviceSettings › $deviceTutorial';
  }

  @override
  String get deviceOnboardingVoiceReplyGenericHeadphones => 'Hovedtelefoner';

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
  String get usageMinutes => 'minutter';

  @override
  String get usageWords => 'Words';

  @override
  String get usageTasks => 'Opgaver';

  @override
  String get usageMonth => 'Denne måned';

  @override
  String get usageYear => 'Dette år';

  @override
  String get usageAll => 'Altid';

  @override
  String get usageNow => 'now';

  @override
  String get usageChatThisMonth => 'Chat this month';

  @override
  String get appearance => 'Udseende';

  @override
  String get appearanceSystem => 'System';

  @override
  String get appearanceLight => 'Lys';

  @override
  String get appearanceDark => 'Mørk';

  @override
  String get chatDiscardRecording => 'Kassér';

  @override
  String get voiceQuestionNoSpeech => 'Jeg fangede det ikke — prøv igen';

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
  String get searchPeople => 'Søg efter personer';

  @override
  String addQueryAsNewPerson(String query) {
    return 'Tilføj \"$query\" som en ny person';
  }

  @override
  String showAllPeople(int count) {
    return 'Vis alle $count personer';
  }

  @override
  String chatGreeting(String name) {
    return 'Hej $name, spørg om hvad som helst';
  }

  @override
  String get activity => 'Aktivitet';

  @override
  String get places => 'Steder';

  @override
  String get recaps => 'Opsummeringer';

  @override
  String get recent => 'Seneste';

  @override
  String get searchPartialFailure => 'Nogle resultater kunne ikke indlæses';

  @override
  String get peopleSearchPlaceholder => 'Søg efter personer';

  @override
  String get peopleNotHeardYet => 'Endnu ikke hørt';

  @override
  String get peopleRecent => 'Seneste';

  @override
  String get deletePeopleMessage =>
      'Dette fjerner deres stemmeprøver og kan ikke fortrydes. Deres replikker i tidligere samtaler bliver til unavngivne talere.';

  @override
  String get personTalkTime => 'Taletid';

  @override
  String get personLastHeard => 'Sidst hørt';

  @override
  String deletePeopleTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Slet $count personer?',
      one: 'Slet 1 person?',
    );
    return '$_temp0';
  }

  @override
  String get peopleFilterNeedsVoice => 'Mangler stemme';

  @override
  String peopleCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count personer',
      one: '1 person',
    );
    return '$_temp0';
  }

  @override
  String get noMatchingPeople => 'Ingen matchende personer';

  @override
  String get deselectAll => 'Fravælg alle';

  @override
  String get voiceRecognitionSettings => 'Stemmegenkendelse';

  @override
  String get greetingMorning => 'Godmorgen';

  @override
  String get greetingAfternoon => 'God eftermiddag';

  @override
  String get greetingEvening => 'Godaften';

  @override
  String greetingWithName(String greeting, String name) {
    return '$greeting, $name';
  }

  @override
  String get whatDoYouWantToKnow => 'Hvad vil du vide?';

  @override
  String get askSuggestDecide => 'Hvad besluttede jeg i dag?';

  @override
  String get askSuggestOwe => 'Hvad skylder jeg stadig folk?';

  @override
  String get askSuggestNotice => 'Hvad lagde Omi mærke til?';

  @override
  String get pastChats => 'Tidligere chats';

  @override
  String get newChat => 'Ny chat';

  @override
  String get startFresh => 'Start forfra';

  @override
  String get noPastChats => 'Dine chats med Omi vises her.';

  @override
  String get deleteChatQuestion => 'Slet denne chat?';

  @override
  String get deleteChatMessage => 'Den forsvinder fra tidligere chats for altid.';

  @override
  String get deleteChat => 'Slet chat';

  @override
  String get appsAskWith => 'Spørg Omi med';

  @override
  String conversationsTodayCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count samtaler i dag.',
      one: '1 samtale i dag.',
      zero: 'Ingen samtaler i dag.',
    );
    return '$_temp0';
  }

  @override
  String get meetingScreenshotsTitle => 'Hvad der var på skærmen';

  @override
  String get meetingScreenshotFallbackCaption => 'Skærmbillede fra dette møde';

  @override
  String get deleteMeetingScreenshotTitle => 'Slet skærmbillede?';

  @override
  String get deleteMeetingScreenshotMessage => 'Dette fjerner skærmbilledet fra mødets note. Det kan ikke fortrydes.';

  @override
  String get conversationSummaryFailed => 'Resuméet mislykkedes';

  @override
  String get reconnectionsRecent => 'Genforbindelser (seneste 7 dage)';

  @override
  String get failedConnections => 'Mislykkede forbindelser';

  @override
  String get failedConnectionsRecent => 'Mislykkede forbindelser (seneste 7 dage)';

  @override
  String diagnosticsCountSincePairing(int count) {
    return '$count siden parring';
  }

  @override
  String get peopleFilterLowConfidence => 'Lav sikkerhed';

  @override
  String get peopleFilterPinned => 'Fastgjorte';

  @override
  String peoplePinnedCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count fastgjorte',
      one: '1 fastgjort',
    );
    return '$_temp0';
  }

  @override
  String get confidenceConfirmed => 'Bekræftet';

  @override
  String get confidenceLikely => 'Sandsynlig';

  @override
  String get confidenceUnverified => 'Ubekræftet';

  @override
  String confidenceMeterLabel(String level) {
    return 'Sikkerhed: $level';
  }

  @override
  String confidenceReasonLabeled(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Du har mærket $count gange',
      one: 'Du har mærket én gang',
    );
    return '$_temp0';
  }

  @override
  String confidenceReasonPicked(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Valgt i $count forslag',
      one: 'Valgt i 1 forslag',
    );
    return '$_temp0';
  }

  @override
  String confidenceReasonAutoConfirmed(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Du har bekræftet $count automatiske mærkninger',
      one: 'Du har bekræftet 1 automatisk mærkning',
    );
    return '$_temp0';
  }

  @override
  String get confidenceReasonAutoOnly => 'Mærket automatisk, endnu ikke bekræftet';

  @override
  String get confidenceReasonNeverConfirmed => 'Aldrig bekræftet';

  @override
  String get confidenceReasonCorrected => 'Du har rettet dens match';

  @override
  String get confidenceReasonVoiceReady => 'stemmeprøve gemt';

  @override
  String get confidenceReasonNeedsVoice => 'ingen stemmeprøve endnu';

  @override
  String get confidenceReasonNotHeard => 'endnu ikke hørt';

  @override
  String get confidenceSheetTitle => 'Sikkerhed';

  @override
  String confidenceSummaryConfirmed(String name) {
    return 'Omi genkender ${name}s stemme, og du har bekræftet det.';
  }

  @override
  String confidenceSummaryLikely(String name) {
    return 'Omi genkender som regel ${name}s stemme, men du har kun bekræftet den nogle få gange.';
  }

  @override
  String confidenceSummaryUnverified(String name) {
    return 'Du har endnu ikke mærket eller bekræftet $name, så Omi er ikke sikker på, at den kender deres stemme.';
  }

  @override
  String get confidenceEvidenceHeader => 'Grundlag';

  @override
  String evidenceManualLabels(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Mærket af dig i $count samtaler',
      one: 'Mærket af dig i 1 samtale',
    );
    return '$_temp0';
  }

  @override
  String evidenceCardConfirms(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Ja til $count forslag',
      one: 'Ja til 1 forslag',
    );
    return '$_temp0';
  }

  @override
  String evidenceCardPicks(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Valgt i $count forslag',
      one: 'Valgt i 1 forslag',
    );
    return '$_temp0';
  }

  @override
  String evidenceAutoConfirmed(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Du har bekræftet $count automatiske mærkninger',
      one: 'Du har bekræftet 1 automatisk mærkning',
    );
    return '$_temp0';
  }

  @override
  String evidenceAutoCorrected(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Du har ændret $count automatiske mærkninger til en anden',
      one: 'Du har ændret 1 automatisk mærkning til en anden',
    );
    return '$_temp0';
  }

  @override
  String evidenceAutoUnconfirmed(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count automatiske mærkninger endnu ikke bekræftet',
      one: '1 automatisk mærkning endnu ikke bekræftet',
    );
    return '$_temp0';
  }

  @override
  String get evidenceVoiceReady => 'Stemmeprøve klar';

  @override
  String get evidenceNoVoice => 'Ingen stemmeprøve endnu';

  @override
  String get evidenceNotHeard => 'Endnu ikke hørt i en samtale';

  @override
  String get evidenceNothing => 'Du har endnu ikke mærket eller bekræftet dem';

  @override
  String get effectCountsALot => 'Hjælper meget';

  @override
  String get effectCounts => 'Hjælper';

  @override
  String get effectCountsALittle => 'Hjælper lidt';

  @override
  String get effectBarelyCounts => 'Hjælper næsten ikke';

  @override
  String get effectCountsAgainst => 'Skader';

  @override
  String get effectNeeded => 'Kræves for Bekræftet';

  @override
  String get confidenceToReachConfirmed => 'Sådan når du Bekræftet';

  @override
  String confidenceNextVoice(String name) {
    return 'Omi har også brug for en stemmeprøve af $name. Mærk dem, mens Husk stemmer er slået til.';
  }

  @override
  String confidenceIsConfirmed(String name) {
    return '$name er Bekræftet. Du behøver ikke gøre mere.';
  }

  @override
  String get confidenceFootnote =>
      'Mærkninger og bekræftelser fra dig tæller mest. Automatiske mærkninger tæller lidt, indtil du bekræfter dem.';

  @override
  String get personWhyConfidence => 'Hvorfor?';

  @override
  String pinPersonTitle(String name) {
    return 'Fastgør $name';
  }

  @override
  String get pinAction => 'Fastgør';

  @override
  String get unpinAction => 'Frigør';

  @override
  String personPinnedToast(String name) {
    return '$name fastgjort';
  }

  @override
  String personUnpinnedToast(String name) {
    return '$name frigjort';
  }

  @override
  String whyConfidenceMenu(String level) {
    return 'Hvorfor $level?';
  }

  @override
  String deletePersonNamedTitle(String name) {
    return 'Slet $name?';
  }

  @override
  String deletePinnedPersonMessage(String name) {
    return '$name er fastgjort. Vedkommendes stemmeprøver fjernes, Omi holder op med at genkende dem, og tidligere transskriptioner viser dem som en unavngiven taler. Det kan ikke fortrydes.';
  }

  @override
  String deleteNamedPerson(String name) {
    return 'Slet $name';
  }

  @override
  String cleanUpUnsureCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count personer, Omi er usikker på',
      one: '1 person, Omi er usikker på',
    );
    return '$_temp0';
  }

  @override
  String get cleanUpBannerBody => 'Mest misforståede navne. Gennemgå dem, og fjern dem, der ikke er ægte.';

  @override
  String get reviewAction => 'Gennemgå';

  @override
  String get cleanUpTitle => 'Ryd op';

  @override
  String cleanUpLead(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          'Omi er usikker på disse $count personer. De fleste er navne, der er misforstået i transskriptioner. Fjern markeringen ved dem, du vil beholde.',
      one: 'Omi er usikker på denne person. Fjern markeringen for at beholde vedkommende.',
    );
    return '$_temp0';
  }

  @override
  String get cleanUpPinnedNote => 'Fastgjorte personer er aldrig med i oprydningen.';

  @override
  String deletePeopleCountAction(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Slet $count personer',
      one: 'Slet 1 person',
    );
    return '$_temp0';
  }

  @override
  String peopleDeletedToast(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count personer slettet',
      one: '1 person slettet',
    );
    return '$_temp0';
  }

  @override
  String get cleanUpNothingTitle => 'Intet at rydde op';

  @override
  String get cleanUpNothingMessage => 'Omi er ikke usikker på nogen lige nu.';

  @override
  String get selectAllSkipsPinned =>
      'Vælg alle springer fastgjorte personer over. Slet dem én ad gangen fra deres side.';

  @override
  String get pinnedNotSelectable => 'Fastgjort, kan ikke vælges';

  @override
  String get ignoredVoicesTitle => 'Ignorerede stemmer';

  @override
  String get ignoredVoicesSubtitle => 'TV, podcasts og andre stemmer, du har markeret som Ikke en person';

  @override
  String get ignoredVoicesEmpty => 'Ingen ignorerede stemmer';

  @override
  String get restoreAction => 'Gendan';

  @override
  String get voiceRestoredToast => 'Omi spørger måske igen om denne stemme';

  @override
  String get speakerTagPromptSomeoneElse => 'En anden…';

  @override
  String get speakerTagPromptNotAPerson => 'Ikke en person';

  @override
  String get speakerTagPromptNotSureAction => 'Ved ikke';

  @override
  String get speakerTagPromptThatsMeAction => 'Det er mig';

  @override
  String get speakerTagPromptClosestVoices => 'Nærmeste stemmer';

  @override
  String get speakerTagPromptRecentPeople => 'Personer, du har talt med for nylig';

  @override
  String get voiceMatchClose => 'Tæt match';

  @override
  String get voiceMatchPossible => 'Muligt match';

  @override
  String get voiceMatchWeak => 'Svagt match';

  @override
  String voiceMatchMeterLabel(String level) {
    return 'Stemmematch: $level';
  }

  @override
  String get speakerTagPromptHintIdentify => 'Dit svar hjælper Omi med at genkende denne stemme næste gang.';

  @override
  String get speakerTagPromptHintOwner => 'Dit svar mærker kun det afspillede uddrag.';

  @override
  String speakerTagPromptSavedAs(String name) {
    return 'Gemt som $name';
  }

  @override
  String get speakerTagPromptSavedAsYou => 'Gemt som dig';

  @override
  String get speakerTagPromptIgnoredNote => 'Omi spørger ikke om denne stemme igen';

  @override
  String speakerTagPromptLabeledToast(String name) {
    return 'Mærket som $name';
  }

  @override
  String get speakerTagPromptLabeledYouToast => 'Mærket som dig';

  @override
  String get speakerTagPromptNotAPersonToast => 'Markeret som ikke en person';

  @override
  String get speakerTagPromptRejectedToast => 'Mærkning fjernet';

  @override
  String get whoIsItTitle => 'Hvem er det?';

  @override
  String get newPersonEllipsis => 'Ny person…';

  @override
  String addNamedPersonAction(String name) {
    return 'Tilføj “$name”';
  }

  @override
  String get everyoneHeader => 'Alle';

  @override
  String speakerSuggestionChip(String name) {
    return '$name?';
  }

  @override
  String get speakerSuggestionAppliesToSpeaker => 'Gælder for alle linjer fra denne taler';

  @override
  String get collapseAction => 'Skjul';

  @override
  String get speakerTagPromptNotMeAction => 'Ikke mig';

  @override
  String confidenceNextLabels(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Mærk dem i $count samtaler mere.',
      one: 'Mærk dem i 1 samtale mere.',
    );
    return '$_temp0';
  }

  @override
  String siriShortcutsSetupHint(String askPhrase, String questionPhrase) {
    return 'Slå Omi til i Genveje → Siri. Sig »$askPhrase« eller »$questionPhrase«, og stil derefter dit spørgsmål.';
  }

  @override
  String siriShortcutsSearchHint(String searchPhrase) {
    return ' Du kan også sige »$searchPhrase for what I did today«.';
  }

  @override
  String get updateOmi => 'Opdater Omi';

  @override
  String updateVersionReady(String version) {
    return 'Version $version er klar';
  }

  @override
  String updateReadyToast(String version) {
    return 'Omi $version er klar';
  }

  @override
  String get updateAvailableTitle => 'Opdatering tilgængelig';

  @override
  String get updateAvailableMessage => 'En ny version af Omi er klar med rettelser og forbedringer.';

  @override
  String get updateRequiredTitle => 'Opdatering påkrævet';

  @override
  String get updateRequiredMessage =>
      'Denne version af Omi understøttes ikke længere. Opdater for at fortsætte med at optage og synkronisere.';

  @override
  String get exportingAllData => 'Eksporterer dine data… Hold Omi åben; store konti kan tage flere minutter.';

  @override
  String transcriptSpeakerCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count talere',
      one: '1 taler',
    );
    return '$_temp0';
  }

  @override
  String get autoRemoveSyncedCopiesTitle => 'Fjern synkroniserede kopier automatisk';

  @override
  String autoRemoveSyncedCopiesDays(int days) {
    return 'Synkroniserede kopier slettes efter $days dage';
  }

  @override
  String autoRemoveSyncedCopiesDescription(int days) {
    return 'Sletter lokale kopier $days dage efter synkronisering. Cloudkopier gemmes.';
  }

  @override
  String speakerLabelLinesLabeled(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Mærkede $count linjer',
      one: 'Mærkede 1 linje',
    );
    return '$_temp0';
  }

  @override
  String speakerLabelVoiceStatus(String state) {
    String _temp0 = intl.Intl.selectLogic(
      state,
      {
        'learned': 'Stemme lært',
        'pending': 'Lærer stemmen…',
        'disabled': 'Lagring af stemmer er slået fra',
        'other': 'Stemmen er ikke lært endnu',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerLabelVoiceDetail(String state, String name) {
    String _temp0 = intl.Intl.selectLogic(
      state,
      {
        'learned': 'Omi genkender $name næste gang.',
        'pending': 'Det tager et par sekunder.',
        'disabled': 'Slå lagring af stemmer til i Indstillinger, så Omi kan genkende $name.',
        'other': 'Omi har brug for mere tydelig tale fra $name og bliver ved med at prøve.',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerLabelEarlierMatches(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Fundet i $count tidligere samtaler',
      one: 'Fundet i 1 tidligere samtale',
    );
    return '$_temp0';
  }

  @override
  String speakerLabelText(String part, String name) {
    String _temp0 = intl.Intl.selectLogic(
      part,
      {
        'likely': 'Sandsynlig',
        'soundsLike': 'Lyder som $name',
        'notPerson': 'Ikke $name',
        'alsoTitle': 'Er det også $name?',
        'alsoBody': 'Omi fandt den samme stemme i tidligere samtaler.',
        'confirmed': 'Du har bekræftet denne etiket',
        'other': 'Gennemgå',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerLabelTalkTime(String duration) {
    return '$duration af denne stemme';
  }

  @override
  String get findDeviceNoneTitle => 'Vi kunne ikke finde din Omi';

  @override
  String get findDeviceNoneMessage => 'Tænd den, og hold den tæt på din telefon.';

  @override
  String get startupFailedDetails => 'Detaljer';

  @override
  String get couldNotLoadApiKeys => 'API-nøglerne kunne ikke indlæses.';

  @override
  String get speakerTagPromptNoAction => 'Nej…';

  @override
  String get diagnosticsRightNow => 'Lige nu';

  @override
  String get diagnosticsLast7Days => 'Seneste 7 dage';

  @override
  String get diagnosticsConnectedFor => 'Forbundet i';

  @override
  String get diagnosticsVerdictReconnects => 'Genforbinder af sig selv';

  @override
  String diagnosticsVerdictReconnectsDetail(String duration) {
    return 'Korte afbrydelser, tilbage efter ca. $duration hver gang';
  }

  @override
  String get diagnosticsVerdictNoDrops => 'Ingen afbrydelser denne uge';

  @override
  String get diagnosticsVerdictTrouble => 'Har problemer med at forbinde';

  @override
  String diagnosticsVerdictTroubleDetail(int count) {
    return 'Mislykkede forbindelser de seneste 24 timer: $count';
  }

  @override
  String get diagnosticsDrops => 'Afbrydelser';

  @override
  String diagnosticsDropsPerHour(int count) {
    return 'ca. $count i timen';
  }

  @override
  String get diagnosticsLongestGap => 'Længste pause';

  @override
  String diagnosticsSincePairingSummary(int drops, int failed) {
    return 'Siden parring: $drops genforbindelser, $failed mislykkede forbindelser.';
  }

  @override
  String diagnosticsLastDuration(String duration) {
    return 'Seneste $duration';
  }

  @override
  String get chatReplyOffline => 'Kan ikke oprette forbindelse. Tjek din forbindelse, og prøv igen.';

  @override
  String get chatReplyServerError => 'Noget gik galt på vores side. Prøv venligst igen.';

  @override
  String get chatReplyTimeout => 'Svaret tog for lang tid. Prøv venligst igen.';

  @override
  String get chatReplyNotSignedIn => 'Du er ikke logget ind. Log ind og prøv igen.';

  @override
  String get chatAppsLoadFailed => 'Kunne ikke indlæse chat-apps. Prøv venligst igen.';

  @override
  String get assistantVoiceSettingsTitle => 'Stemme';

  @override
  String get assistantVoice => 'Assistentstemme';

  @override
  String get voiceSharedAcrossDevices => 'Dit stemmevalg deles mellem mobil og desktop.';

  @override
  String get readChatRepliesAloud => 'Læs chatsvar højt';

  @override
  String get readChatRepliesAloudDescription => 'Taler kun, når \"Talesvar\" tillader det.';

  @override
  String get voicePreviewSample => 'Hej, jeg er Omi. Det her er min stemme.';

  @override
  String get peopleStatsIncomplete => 'Antallene kan være ufuldstændige.';

  @override
  String get previousDay => 'Forrige dag';

  @override
  String get nextDay => 'Næste dag';

  @override
  String noTasksOnDate(Object date) {
    return 'Ingen opgaver den $date';
  }

  @override
  String get reprocessingConversationProgress => 'Samtalen genbehandles…';

  @override
  String get conversationReprocessed => 'Samtalen er opdateret';

  @override
  String get loadingTranscript => 'Indlæser transskription…';

  @override
  String get transcriptLoadFailed => 'Transskriptionen kunne ikke indlæses.';

  @override
  String get processingConversationProgress => 'Behandler samtalen…';

  @override
  String get conversationProcessingFailedMessage => 'Samtalen kunne ikke behandles.';

  @override
  String get waitForReprocessing => 'Vent, til genbehandlingen er færdig.';

  @override
  String get unnamedSpeakerLabel => 'Taler';

  @override
  String get unresolvedSpeakersNotice =>
      'Mærkaterne for talere stemmer muligvis ikke overens på tværs af optagelserne i denne samtale.';

  @override
  String get unresolvedSpeakersTitle => 'Om taler-mærker';

  @override
  String get unresolvedSpeakersMessage =>
      'Omi kunne ikke skelne de andre stemmer på tværs af optagelserne. Tryk på et taler-mærke for at navngive, hvem der taler.';

  @override
  String get nameSpeakerTitle => 'Navngiv taler';

  @override
  String get playbackPreparingAudio => 'Forbereder lyd…';

  @override
  String get playbackBackToCurrent => 'Tilbage til aktuel';

  @override
  String get playbackAudioUnavailable => 'Lyd ikke tilgængelig';

  @override
  String get playbackAudioLoadFailed => 'Lyden kunne ikke indlæses';

  @override
  String get playbackAudioNetworkFailed => 'Tjek forbindelsen';

  @override
  String get dismiss => 'Afvis';

  @override
  String get showOnLockScreen => 'Vis på låseskærmen';

  @override
  String get accountDeletionInProgressSignInAgain =>
      'Denne konto er ved at blive slettet. Log ind med en anden konto, eller vent et par minutter og prøv igen.';

  @override
  String get onboardingSetupTitle => 'Gør din Omi klar';

  @override
  String get onboardingSetupSubtitle => 'Giv Omi et øjeblik til at tilpasse sig';

  @override
  String get onboardingSetupStepWorkspace => 'Forbereder dit arbejdsområde';

  @override
  String get onboardingSetupStepLanguage => 'Tilpasser transskription til dit sprog';

  @override
  String get onboardingSetupStepMemory => 'Sætter din hukommelse op';

  @override
  String get onboardingSetupStepDevices => 'Forbinder dine enheder';

  @override
  String get onboardingSetupStepPersonalize => 'Tilpasser din oplevelse';

  @override
  String get onboardingRatingPromptTitle => 'Kan du lide Omi?';

  @override
  String get onboardingRatingPromptYes => 'Ja';

  @override
  String get onboardingRatingPromptNo => 'Nej';

  @override
  String get partialRecording => 'Delvis optagelse';

  @override
  String get importTranscriptFiles => 'Transskriptionsfiler';

  @override
  String get importTranscriptFilesDescription => 'Vælg SRT-, VTT- eller TXT-transskriptioner eller en ZIP med dem';

  @override
  String get importTooManyAttempts => 'For mange importer lige nu. Prøv igen senere.';

  @override
  String get importFileTooLarge => 'Denne fil er for stor til at blive importeret.';

  @override
  String get importUnsupportedFileType => 'Denne filtype kan ikke importeres.';

  @override
  String get reviewTitle => 'Gennemgang';

  @override
  String get reviewEntryTitle => 'Spørgsmål til dig';

  @override
  String reviewRemaining(int count) {
    return '$count tilbage';
  }

  @override
  String get reviewQuestionSpeaker => 'Hvem sagde det her?';

  @override
  String reviewQuestionSamePerson(String name) {
    return 'Samme person som “$name”?';
  }

  @override
  String get reviewSpellingContext => 'Samtalens kontekst';

  @override
  String get reviewQuestionSpelling => 'Hvordan staves dette?';

  @override
  String get reviewPlayClip => 'Afspil klip';

  @override
  String get reviewStopClip => 'Stop klip';

  @override
  String get reviewOpenDetailsHint => 'Åbner detaljer';

  @override
  String get reviewAnswerMe => 'Mig';

  @override
  String get reviewAnswerOther => 'Andre';

  @override
  String get reviewAddTask => 'Tilføj opgave';

  @override
  String get reviewAnswerFailed => 'Dit svar kunne ikke gemmes. Prøv igen.';

  @override
  String reviewAnswersConversations(int count) {
    return 'Dette svar mærker $count samtaler';
  }

  @override
  String get reviewUnknownSpeaker => 'Ukendt taler';

  @override
  String get reviewNewPersonName => 'Deres navn';

  @override
  String get reviewSomeoneElse => 'En anden…';

  @override
  String get reviewConfirm => 'Bekræft';

  @override
  String reviewConfirmPerson(String name) {
    return 'Bekræft $name';
  }

  @override
  String get reviewNotSure => 'Ikke sikker';

  @override
  String get reviewOpenConversation => 'Samtale';

  @override
  String get reviewTaskField => 'Opgave';

  @override
  String get reviewDue => 'Frist';

  @override
  String get reviewNoDate => 'Ingen';

  @override
  String get reviewProject => 'Projekt';

  @override
  String get reviewReasonAlreadyDone => 'Allerede gjort';

  @override
  String get reviewReasonNotMine => 'Ikke min';

  @override
  String get reviewReasonNotUseful => 'Ikke nyttig';

  @override
  String get reviewYesMerge => 'Ja, flet';

  @override
  String reviewConversationCount(int count) {
    return 'Samtaler: $count';
  }

  @override
  String get reviewSpellingCustom => 'Skriv det';

  @override
  String get reviewLoadFailed => 'Dine spørgsmål kunne ikke indlæses.';

  @override
  String get reviewCaughtUpTitle => 'Intet at svare på';

  @override
  String get reviewCaughtUpBody => 'Omi spørger kun her, når den har brug for dig.';

  @override
  String get reviewRecentChanges => 'Seneste ændringer';

  @override
  String get reviewChangeAfter => 'Efter';

  @override
  String get reviewChangeBefore => 'Før';

  @override
  String get reviewChangeRemoved => 'Fjernet fra den aktive liste';

  @override
  String get reviewChangesIntro =>
      'Hvad Omi har ændret på egen hånd de seneste 30 dage. Fortryd alt, der ser forkert ud.';

  @override
  String get reviewChangeUndone => 'Fortrudt. Omi gør det ikke igen på egen hånd.';

  @override
  String get reviewChangeFailed => 'Ændringen kunne ikke opdateres. Prøv igen.';

  @override
  String get reviewChangesLoadFailed => 'Seneste ændringer kunne ikke indlæses.';

  @override
  String get reviewNoChangesTitle => 'Ingen ændringer endnu';

  @override
  String get reviewNoChangesBody => 'Når Omi rydder op i dine noter, vises ændringerne her.';

  @override
  String get reviewChangesSectionTerms => 'Navne og termer';

  @override
  String get reviewChangesSectionTitles => 'Titler og resuméer';

  @override
  String get reviewChangesSectionOther => 'Andre ændringer';

  @override
  String get reviewChangeUndoAll => 'Fortryd alle';

  @override
  String get reviewChangeViewConversation => 'Vis samtale';

  @override
  String reviewChangesUndoPartial(int failed, int total) {
    return 'Kunne ikke fortryde $failed af $total. Prøv igen.';
  }

  @override
  String get reviewShowMore => 'Vis mere';

  @override
  String get entityKeptCurrent => 'Holdt opdateret af Omi';

  @override
  String get entityNotRight => 'Passer det ikke?';

  @override
  String get entityCorrectionTitle => 'Hvad passer ikke?';

  @override
  String get entityCorrectionHint => 'Fortæl Omi, hvad der skal rettes';

  @override
  String get entityCorrectionSaved => 'Tak. Omi retter det.';

  @override
  String get entityCorrectionFailed => 'Din rettelse kunne ikke sendes. Prøv igen.';

  @override
  String get entityLoadFailed => 'Siden kunne ikke indlæses.';

  @override
  String get entityProject => 'Projekt';

  @override
  String get entityProjects => 'Projekter';

  @override
  String get entityDecisions => 'Beslutninger';

  @override
  String get entityOpenTasks => 'Åbne opgaver';

  @override
  String get entityOpenThreads => 'Åbne tråde';

  @override
  String entityWaitingOn(String name) {
    return 'Venter på $name';
  }

  @override
  String entityDue(String date) {
    return 'Frist $date';
  }

  @override
  String get entityWhatOmiKnows => 'Hvad Omi ved';

  @override
  String get entityRecentConversations => 'Seneste samtaler';

  @override
  String get tasksNoProject => 'Intet projekt';

  @override
  String get tasksGroupByProject => 'Gruppér efter projekt';

  @override
  String get tasksGroupByDate => 'Gruppér efter dato';

  @override
  String get dreamReportTitle => 'Dream-rapport';

  @override
  String get dreamReportLiveBanner => 'Dream anvender disse ændringer selv. Fortryd dem under Seneste ændringer.';

  @override
  String get dreamReportRunNow => 'Kør nu';

  @override
  String get dreamReportRunLimit => 'Ingen manuelle kørsler tilbage i dag';

  @override
  String get dreamReportRunInProgress => 'En kørsel er allerede i gang. Prøv igen om et øjeblik.';

  @override
  String get dreamReportRunFailed => 'Dream kunne ikke køres. Prøv igen.';

  @override
  String get dreamReportIdle => 'Intet nyt at se på endnu.';

  @override
  String get dreamReportLoadFailed => 'Dream-rapporten kunne ikke indlæses.';

  @override
  String get dreamReportEmptyTitle => 'Ingen kørsler endnu';

  @override
  String get dreamReportEmptyBody =>
      'Dream kører et gennemløb i baggrunden, når der har samlet sig nok ny aktivitet, eller når du trykker på Kør nu.';

  @override
  String get dreamReportScheduled => 'Planlagt';

  @override
  String get dreamReportManual => 'Manuel';

  @override
  String dreamReportFailed(String error) {
    return 'Mislykkedes ($error)';
  }

  @override
  String get dreamReportTimedOut => 'Stoppet ved tidsgrænsen';

  @override
  String get dreamReportNothingFound => 'Intet at rette';

  @override
  String get dreamReportWouldFix => 'Ville rette';

  @override
  String get dreamReportFixed => 'Rettet';

  @override
  String get dreamReportWouldAsk => 'Ville spørge dig';

  @override
  String get dreamReportWouldSuggestTasks => 'Ville foreslå opgaver';

  @override
  String get dreamReportLearnedWords => 'Ord, den har lært';

  @override
  String get dreamReportDeletedItem => 'Slettet element';

  @override
  String dreamReportRunsLeft(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count manuelle kørsler tilbage i dag',
      one: '1 manuel kørsel tilbage i dag',
    );
    return '$_temp0';
  }

  @override
  String dreamReportFound(int fixes, int asks) {
    String _temp0 = intl.Intl.pluralLogic(
      fixes,
      locale: localeName,
      other: '$fixes rettelser',
      one: '1 rettelse',
    );
    String _temp1 = intl.Intl.pluralLogic(
      asks,
      locale: localeName,
      other: '$asks forslag',
      one: '1 forslag',
    );
    return '$_temp0 · $_temp1';
  }

  @override
  String get speakerTagPromptExcerptSaved => 'Svaret er gemt for dette uddrag.';

  @override
  String get pinPersonDescription =>
      'Fastgjorte personer ligger øverst på din Personer-liste og fjernes ikke af Ryd op.';

  @override
  String get chatAppsProblemFailed => 'Noget gik galt. Prøv igen.';

  @override
  String chatAppsIsConnected(String app) {
    return '$app er forbundet';
  }

  @override
  String get chatAppsRefreshFailed => 'Kunne ikke opdatere. Viser det, vi sidst så.';

  @override
  String chatAppsReadOnlyBanner(String app) {
    return 'Skrivebeskyttet. Svar til Omi i $app.';
  }

  @override
  String get chatAppsWaitlistConfirmed => 'Tak. WhatsApp dukker op her, når den er klar.';

  @override
  String get chatAppsUseTelegramForNow => 'Brug Telegram indtil videre';

  @override
  String chatAppsCouldNotOpen(String app) {
    return 'Kunne ikke åbne $app. Tjek, at den er installeret, og prøv igen.';
  }

  @override
  String get chatAppsTryPromise => 'Hvad lovede jeg Sam i går?';

  @override
  String get chatAppsDoesSave => 'Gemmer minder og administrerer dine opgaver';

  @override
  String get chatAppsOnTheList => 'På listen';

  @override
  String get chatAppsNoChatsTitle => 'Ingen chats endnu';

  @override
  String chatAppsInChannel(String app) {
    return 'I $app';
  }

  @override
  String get chatAppsConnectTelegramMessage => 'Omi åbner Telegram med et privat link, der kun er til dig.';

  @override
  String get chatAppsOpenMessages => 'Åbn Beskeder';

  @override
  String chatAppsDisconnectTitle(String app) {
    return 'Afbryd $app?';
  }

  @override
  String get chatAppsPrivateMemoriesSubtitle =>
      'Sundhed, penge og alt, hvad du har markeret som privat, holdes ude af chat-apps.';

  @override
  String get chatAppsConnectIMessageMessage =>
      'Send Omi én besked fra det nummer, du vil bruge. Koden i den knytter nummeret til din konto.';

  @override
  String get chatAppsWhatsAppMessage => 'Vi arbejder på at få Omi til WhatsApp. Den dukker op her, når den er klar.';

  @override
  String chatAppsNoChatsMessage(String app) {
    return 'Chats, du har med Omi i $app, vises her.';
  }

  @override
  String get chatAppsViewChats => 'Se chats';

  @override
  String chatAppsDisconnectMessage(String app) {
    return 'Omi holder op med at svare i $app og sletter den chathistorik, den gemmer for den. Beskeder, der allerede er i $app, bliver der.';
  }

  @override
  String chatAppsReadOnlyFooter(String app) {
    return 'Disse chats er skrivebeskyttede her. Svar i $app.';
  }

  @override
  String get chatAppsAddToContacts => 'Føj Omi til Kontakter';

  @override
  String get chatAppsProPerkContext => 'Omi husker kontekst på tværs af alle apps';

  @override
  String get chatAppsWhatsAppMeantime => 'Telegram og iMessage virker i dag, med de samme minder og opgaver.';

  @override
  String get chatAppsComingLater => 'Kommer senere';

  @override
  String get chatAppsProblemRateLimited => 'For mange forsøg. Vent et minut, og prøv igen.';

  @override
  String get chatAppsMessage => 'Besked';

  @override
  String chatAppsOpenApp(String app) {
    return 'Åbn $app';
  }

  @override
  String get chatAppsTelegramSubtitle => 'Sæt op med to tryk';

  @override
  String get chatAppsLoadFailedTitle => 'Kunne ikke indlæse chat-apps';

  @override
  String get chatAppsInsights => 'Indsigter fra Omi';

  @override
  String chatAppsShowInAppOff(String app) {
    return 'Fra: Du kan kun se dem i $app.';
  }

  @override
  String get chatAppsProPerkText => 'Skriv til Omi fra Telegram og iMessage';

  @override
  String get chatAppsVoiceNotesSubtitle => 'Send en talebesked, så svarer Omi på den.';

  @override
  String get chatAppsPartOfPro => 'Chat-apps er en del af Omi Pro';

  @override
  String get chatAppsMessagesApp => 'Beskeder';

  @override
  String get chatAppsTelegramOtherDevice => 'Telegram på en anden enhed?';

  @override
  String get chatAppsHeroMessage =>
      'Spørg om din dag, gem minder og administrer opgaver fra Telegram eller iMessage. Dine chats bliver i den app, du bruger, og Omi husker, hvad I har talt om, overalt.';

  @override
  String get chatAppsTryRemind => 'Mind mig om at ringe til mor på søndag';

  @override
  String get chatAppsChannelsTitle => 'Chat-apps';

  @override
  String get chatAppsDoesAnswer => 'Svarer på spørgsmål om dine samtaler og minder';

  @override
  String chatAppsChannelChats(String app) {
    return '$app-chats';
  }

  @override
  String get chatAppsIncludedWithPro => 'INKLUDERET I OMI PRO';

  @override
  String get chatAppsLink => 'Link';

  @override
  String get chatAppsNeverMessagesOthers => 'Skriver aldrig til andre for dig';

  @override
  String get chatAppsNotConnectedTitle => 'Ikke forbundet';

  @override
  String get chatAppsTelegramPrivacyNote =>
      'Dine chats med Omi gemmes også af Telegram. Omi svarer kun dig, aldrig andre, og du kan afbryde forbindelsen når som helst.';

  @override
  String get chatAppsProblemOffline => 'Du er offline. Tjek din forbindelse, og prøv igen.';

  @override
  String get chatAppsIMessageSubtitle => 'Skriv til Omi fra dit telefonnummer';

  @override
  String get chatAppsPrivateMemories => 'Hold private minder i appen';

  @override
  String get chatAppsConnectTelegramTitle => 'Forbind Telegram';

  @override
  String get chatAppsInsightsSubtitle => 'Lad Omi sende dig et overblik eller en indsigt her.';

  @override
  String get chatAppsTelegramWaiting => 'Venter på, at du trykker på Start i Telegram…';

  @override
  String get chatAppsEntrySubtitle => 'Tal med Omi fra de apps, du bruger hver dag.';

  @override
  String chatAppsConnectedAs(String handle) {
    return 'Forbundet som $handle';
  }

  @override
  String get chatAppsProPerkSave => 'Gem minder og administrer opgaver direkte fra chatten';

  @override
  String get chatAppsConnectIMessageTitle => 'Skriv til Omi for at forbinde';

  @override
  String get chatAppsWaitingMessage => 'Send beskeden i Beskeder. Denne skærm opdateres, så snart Omi modtager den.';

  @override
  String get chatAppsShowInApp => 'Vis disse chats i Omi-appen';

  @override
  String get chatAppsCodeExpiredMessage => 'Få en ny kode, og send den fra Beskeder.';

  @override
  String get chatAppsNoMessages => 'Ingen beskeder';

  @override
  String get chatAppsHeroTitle => 'Chat med Omi, hvor du allerede chatter';

  @override
  String get chatAppsEntryRowSubtitle => 'Telegram, iMessage og mere';

  @override
  String chatAppsCodeExpiresIn(String time) {
    return 'Koden udløber om $time';
  }

  @override
  String get chatAppsNotConnectedMessage => 'Denne chat-app blev afbrudt.';

  @override
  String get chatAppsRepliesOnlyNote => 'Omi svarer kun dig. Omi skriver aldrig først.';

  @override
  String chatAppsDisconnectFooter(String app) {
    return 'Når du afbryder forbindelsen, slettes den historik, Omi gemmer for $app.';
  }

  @override
  String chatAppsReplyThereAnytime(String app) {
    return 'Skriv til Omi i $app når som helst.';
  }

  @override
  String get chatAppsTryAsking => 'Prøv at spørge';

  @override
  String get chatAppsTelegramStepReturn => 'Kom tilbage hertil. Vi bekræfter, at det virkede.';

  @override
  String get chatAppsDoesFiles => 'Sender og modtager filer, billeder og talebeskeder';

  @override
  String get chatAppsTryWeek => 'Opsummer min uge i tre linjer';

  @override
  String chatAppsChannelFooter(String app) {
    return 'Dine $app-chats bliver i $app. Omi ved stadig, hvad I har talt om i appen og i dine andre chat-apps.';
  }

  @override
  String get chatAppsWhatsAppTitle => 'WhatsApp er på vej';

  @override
  String get chatAppsCodeExpiredTitle => 'Denne kode er udløbet';

  @override
  String get chatAppsProblemUnavailable => 'Chat-apps er ikke tilgængelige for din konto endnu.';

  @override
  String get chatAppsWhatOmiDoes => 'Hvad Omi gør i chat-apps';

  @override
  String get chatAppsVoiceNotes => 'Talebeskeder';

  @override
  String get chatAppsNotAvailableYet => 'Ikke tilgængelig endnu';

  @override
  String get chatAppsOpenMessagesAgain => 'Åbn Beskeder igen';

  @override
  String chatAppsConnectedOn(String date) {
    return 'Forbundet $date';
  }

  @override
  String get chatAppsWaitingTitle => 'Venter på din besked';

  @override
  String get chatAppsEntryTitle => 'Chat med Omi';

  @override
  String get chatAppsTelegramStepOpen => 'Tryk på Åbn Telegram nedenfor';

  @override
  String get chatAppsShowInAppOn => 'Til: De vises i Omi-appen som skrivebeskyttede chats.';

  @override
  String chatAppsDisconnectChannel(String app) {
    return 'Afbryd $app';
  }

  @override
  String get chatAppsTelegramStepStart => 'Tryk på Start i din chat med Omi';

  @override
  String get chatAppsLocked => 'Kræver Omi Pro';

  @override
  String chatAppsIMessageBody(String code) {
    return 'Hej Omi, linkkode $code';
  }

  @override
  String chatAppsChatIn(String app) {
    return 'Chat i $app';
  }

  @override
  String get chatAppsContactsApp => 'Kontakter';

  @override
  String get chatAppsCodeNote => 'Koden virker én gang og udløber om 10 minutter.';

  @override
  String get chatAppsMoreComing => 'Flere apps er på vej.';

  @override
  String get chatAppsInTheMeantime => 'Indtil da';

  @override
  String get chatAppsGetNewCode => 'Få ny kode';

  @override
  String get chatAppsNotifyMe => 'Giv mig besked';

  @override
  String get chatAppsPrefilled => 'Udfyldt på forhånd';

  @override
  String chatAppsTextThisTo(String address) {
    return 'Åbnede den ikke? Send dette til $address';
  }

  @override
  String get chatAppsLinkExpired => 'Linket er udløbet. Tryk på Åbn Telegram for at få et nyt.';

  @override
  String chatAppsIMessageTo(String address) {
    return 'Til: Omi · $address';
  }

  @override
  String get chatAppsOmiPro => 'OMI PRO';

  @override
  String reviewProposalCloseTask(String task) {
    return 'Markér “$task” som udført?';
  }

  @override
  String reviewProposalRetireTask(String task) {
    return 'Fjern opgaven “$task”?';
  }

  @override
  String reviewProposalMergePeople(String name, String other) {
    return 'Er “$name” den samme person som “$other”?';
  }

  @override
  String get reviewProposalMergeMemories => 'Flet to dublerede minder?';

  @override
  String get reviewProposalMemory => 'Opdater dette minde?';

  @override
  String reviewProposalEntitySummary(String name) {
    return 'Opdater resuméet for “$name”?';
  }

  @override
  String get reviewProposalGeneric => 'Anvend denne foreslåede rettelse?';

  @override
  String get reviewProposalApply => 'Anvend';

  @override
  String get reviewProposalSuggested => 'Foreslået';

  @override
  String get reviewQuestionOutOfDate => 'Dette spørgsmål er forældet, så intet blev ændret.';

  @override
  String get reviewProposalConflict => 'Dette er ændret, siden Dream foreslog det, så intet blev anvendt.';

  @override
  String itemLinkListTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count elementer',
      one: '1 element',
      zero: 'Ingen elementer',
    );
    return '$_temp0';
  }

  @override
  String get paywallRecommended => 'Anbefalet';

  @override
  String get paywallNoPlans => 'Plans aren\'t available right now. Try again in a minute.';

  @override
  String get paywallOtherPlans => 'Se alle planer';

  @override
  String get paywallComparePlans => 'Se abonnementer';

  @override
  String get paywallYourPlan => 'Din plan';

  @override
  String get paywallNotNow => 'Ikke nu';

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
  String get firstCaptureOmi => 'Jeg har en Omi';

  @override
  String get firstCapturePhone => 'This Phone';

  @override
  String get firstCaptureWatch => 'Apple Watch';

  @override
  String get firstCaptureConnectTitle => 'Tilslut din Omi';

  @override
  String get firstCaptureConnectDescription => 'Par din Omi, og den optager dine samtaler håndfrit, hele dagen.';

  @override
  String get firstCaptureConnect => 'Tilslut min Omi';

  @override
  String get firstCaptureNoDevice => 'Jeg har ikke en Omi endnu';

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
      'Tjek, at din Omi er opladt, og at lyset er rødt. Hold den tæt på din telefon, og prøv igen.';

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
  String get paywallOutlineHeadline => 'Gå aldrig glip af et ord igen.';

  @override
  String billingRecurringPrice(String price, String interval) {
    String _temp0 = intl.Intl.selectLogic(
      interval,
      {
        'year': '/år',
        'other': '/måned',
      },
    );
    return '$price$_temp0';
  }

  @override
  String billingTrialPrice(int days, String price, String interval) {
    String _temp0 = intl.Intl.selectLogic(
      interval,
      {
        'year': '/år',
        'other': '/måned',
      },
    );
    return '$days dage gratis, derefter $price$_temp0';
  }

  @override
  String get paywallTrialBrand => 'Omi Pro';

  @override
  String get paywallPhoneCallsHeadline => 'Optag dine telefonopkald med Omi';

  @override
  String get paywallTrialHeadline => 'Sådan fungerer din gratis prøveperiode.';

  @override
  String get paywallTrialSlideSummariesTitle => 'Ubegrænsede resuméer, altid åbne med Pro';

  @override
  String get paywallTrialSlideSummariesBody =>
      'Hver samtale bliver til et klart resumé med næste skridt, så intet går tabt.';

  @override
  String get paywallTrialSlideTranscriptionTitle => 'Førsteklasses transskription';

  @override
  String get paywallTrialChipDetails => 'Fanger flere detaljer';

  @override
  String get paywallTrialChipSpeakers => 'Skiller talere ad';

  @override
  String get paywallTrialChipNoise => 'Fungerer i støjende omgivelser';

  @override
  String get paywallTrialChipAccents => 'Håndterer accenter';

  @override
  String get paywallTrialChipJargon => 'Kender din fagterminologi og navne';

  @override
  String get paywallTrialSlideSpeakersTitle => 'Talernavne, automatisk registreret';

  @override
  String get paywallTrialSlideAskTitle => '1.000 spørgsmål om måneden, på tværs af alle samtaler';

  @override
  String get paywallTrialBubbleFollowUp => 'Udkast til en opfølgende e-mail fra dette møde.';

  @override
  String get paywallTrialBubbleConflicts => 'Er der nogen uoverensstemmelser med det, John sagde tirsdag?';

  @override
  String get paywallTrialBubbleBlockers => 'Find alt, der kan forsinke os.';

  @override
  String get paywallTrialSlideAppsTitle => 'Fungerer med dine yndlingsapps';

  @override
  String get paywallTrialTodayTitle => 'I dag';

  @override
  String get paywallTrialTodayBody => 'Alt i Pro er låst op.';

  @override
  String paywallTrialFreeDaysTitle(int days) {
    return '+ $days dage gratis';
  }

  @override
  String paywallTrialFreeDaysBody(int days) {
    return '$days dage med Omi Pro, på vores regning.';
  }

  @override
  String paywallTrialInDaysTitle(int days) {
    return 'Om $days dage';
  }

  @override
  String get paywallTrialEndsBody => 'Prøveperiode slutter. Du bliver opkrævet, medmindre du opsiger.';

  @override
  String get paywallTrialFeatureModels => 'De nyeste AI-modeller';

  @override
  String get paywallTrialProofLabel => 'Det siger folk';

  @override
  String get paywallTrialFeatureAsk => '1.000 spørgsmål til Omi om måneden';

  @override
  String get paywallTrialBilledMonthly => 'Faktureres månedligt';

  @override
  String get paywallTrialBilledYearly => 'Faktureres årligt';

  @override
  String paywallTrialCta(String price) {
    return 'Start for $price';
  }

  @override
  String get paywallTrialCodeHint => 'Har du en Omi Pro-kode? Indtast den på næste skærm.';

  @override
  String get paywallTrialCancelNote => 'Opsig når som helst. Ingen gebyrer, ingen straf.';

  @override
  String get paywallMonthlyFallbackTitle => 'Ikke klar til et helt år?';

  @override
  String paywallMonthlyFallbackTrialBody(int days, String price) {
    return 'Start med månedlig i stedet. De samme $days dage gratis, derefter $price om måneden. Opsig når som helst.';
  }

  @override
  String get paywallMonthlyFallbackTrialCta => 'Prøv månedlig gratis';

  @override
  String paywallTrialStarted(int days) {
    return 'Din $days-dages gratis prøveperiode af Omi Pro er startet.';
  }

  @override
  String get paywallCancelAnytime => 'Opsig når som helst.';

  @override
  String get connectAnAgent => 'Tilslut en agent';

  @override
  String syncCardSyncingAmount(String amount) {
    return 'Synkroniserer $amount lyd';
  }

  @override
  String get syncCardSyncingTitle => 'Synkroniserer dine optagelser';

  @override
  String syncStepDownloadingAmount(String done, String total) {
    return 'Henter fra din Omi · $done af $total';
  }

  @override
  String syncStepUploadingAmount(String done, String total) {
    return 'Uploader · $done af $total';
  }

  @override
  String syncCardReadyAmount(String amount) {
    return '$amount klar til synkronisering';
  }

  @override
  String get syncDetailsTitle => 'Synkroniseringsdetaljer';

  @override
  String get syncDetailsRightNow => 'Lige nu';

  @override
  String get syncDetailsYourOmi => 'Din Omi';

  @override
  String get syncDetailsTransferSpeed => 'Overførselshastighed';

  @override
  String get syncDetailsWaitingOnOmi => 'Venter på din Omi';

  @override
  String get syncDetailsWaitingOnPhone => 'Venter på denne telefon';

  @override
  String get syncDetailsTranscribing => 'Transskriberer';

  @override
  String get syncDetailsAudioFiles => 'Lydfiler';

  @override
  String get syncDetailsUploadedFilesAwaitingResults => 'Uploadede filer, der afventer resultater';

  @override
  String get syncDetailsCopy => 'Kopiér detaljer til support';

  @override
  String get chatAppsChannelPlanRequired => 'Tilgængelig med Omi Pro';

  @override
  String chatAppsAtCapacity(String app) {
    return '$app er fuldt';
  }

  @override
  String get chatAppsJoinWaitlist => 'Skriv dig på ventelisten';

  @override
  String get chatAppsOnWaitlist => 'Du er på ventelisten';

  @override
  String get chatAppsWaitlistJoined => 'Du er på ventelisten. Vi giver besked, når der er plads.';

  @override
  String onboardingActCongratsTitle(String name) {
    return 'Du er klar, $name';
  }

  @override
  String get onboardingActDemoSummary =>
      'Frokost med Sam, der flytter til Lissabon i juni. Du vil sende præsentationen til teamet inden fredag og købe mælk på vejen hjem.';

  @override
  String get onboardingActDemoTask1 => 'Send præsentationen til holdet inden fredag';

  @override
  String get onboardingActDemoTask2 => 'Køb mælk på vej hjem';

  @override
  String get onboardingActDemoTitle => 'Frokost med Sam';

  @override
  String get onboardingActDictateBody => 'Sig det på din måde. Omi klarer resten.';

  @override
  String get onboardingActDictateBodyOmi => 'Bare tal. Din Omi lytter.';

  @override
  String get onboardingActDictateExample =>
      'Har lige spist frokost med Sam, hun flytter til Lissabon i juni! Mind mig om at sende præsentationen til holdet inden fredag og købe mælk på vej hjem.';

  @override
  String get onboardingActDictateHint => 'Tryk på fluebenet, når du er færdig';

  @override
  String get onboardingActDictateTitle => 'Fortæl Omi om din dag';

  @override
  String get onboardingActIntro => 'Lad os prøve Omi.';

  @override
  String get onboardingActJustNow => 'Lige nu';

  @override
  String get onboardingActMicAllow => 'Tillad mikrofon';

  @override
  String get onboardingActMicBody => 'Så Omi kan høre dig, når du taler til den.';

  @override
  String get onboardingActMicFallbackBody => 'Din Omi sender ikke lyd endnu. Brug din telefon indtil videre.';

  @override
  String get onboardingActMicTitle => 'Omi skal bruge din mikrofon';

  @override
  String get onboardingActNoAudioOmi => 'Kan ikke høre din Omi. Tjek, at den er tændt og tæt på.';

  @override
  String get onboardingActNoAudioPhone => 'Kan ikke høre dig endnu. Prøv at tale lidt højere.';

  @override
  String get onboardingActNotesLabel => 'Din dag, opsummeret';

  @override
  String get onboardingActPhoneMic => 'Telefonens mikrofon';

  @override
  String get onboardingActRateTitle => 'Kan du lide Omi indtil videre?';

  @override
  String get onboardingActRemembers => 'Omi husker det, så du ikke behøver';

  @override
  String get onboardingActSavedToTasks => 'Gemt i dine opgaver';

  @override
  String get onboardingActTasksLabel => 'Omi fangede dine to-dos';

  @override
  String get onboardingActWriting => 'Opsummerer…';

  @override
  String get onboardingActYourWords => 'Det her sagde du';

  @override
  String get onboardingConnectOmi => 'Forbind Omi';

  @override
  String get onboardingConnectTapToConnect => 'Tryk på din Omi for at forbinde.';

  @override
  String get waitingRoomTitle => 'Du skal bruge en Omi for at komme i gang';

  @override
  String get waitingRoomBody => 'Det er et lille vedhæng, du har på. Det gør dine samtaler til resuméer og opgaver.';

  @override
  String get waitingRoomOrderedTitle => 'Din Omi er på vej';

  @override
  String get waitingRoomOrderedBody =>
      'Når den kommer, så vend tilbage hertil og tilslut den. Det tager cirka et minut.';

  @override
  String get waitingRoomArrived => 'Min Omi er kommet';

  @override
  String get waitingRoomStepOrdered => 'Bestilt';

  @override
  String get waitingRoomTrackOrder => 'Spor ordre';

  @override
  String get waitingRoomTrackOrderDetail => 'Log ind med den e-mail, du bestilte med';

  @override
  String get onboardingNoOmiYet => 'Har du ikke din Omi endnu?';

  @override
  String get onboardingOmiNotOrdered => 'Ikke bestilt endnu';

  @override
  String get onboardingOmiOrdered => 'Jeg har bestilt den';

  @override
  String get onboardingPermissionTapToFix => 'Tryk for at rette';

  @override
  String get onTheWayTitle => 'På vej';

  @override
  String get onTheWayAlmostReady => 'Næsten klar';

  @override
  String onTheWayRecordingCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count optagelser',
      one: '1 optagelse',
    );
    return '$_temp0';
  }

  @override
  String get activityEmpty => 'Ingen aktivitet endnu';

  @override
  String get activityNewSemantics => 'Aktivitet, nye elementer';

  @override
  String get activityLoadFailed => 'Kunne ikke indlæse al din aktivitet';

  @override
  String get activityNewItem => 'Ny';

  @override
  String get activityNeedsAttention => 'Kræver opmærksomhed';

  @override
  String get activityRetryAll => 'Prøv alle igen';

  @override
  String get activityAttentionStorageUnknownTitle => 'Lageret kunne ikke kontrolleres';

  @override
  String get activityAttentionStorageSubtitle => 'Optagelser sat på pause';

  @override
  String get activityAttentionUploadStalledTitle => 'Upload er gået i stå';

  @override
  String activityAttentionUploadRecordings(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count optagelser venter',
      one: '1 optagelse venter',
    );
    return '$_temp0';
  }

  @override
  String get attentionRerunNotes => 'Generér noter igen';

  @override
  String get attentionSummaryFailed => 'Samtalen kunne ikke opsummeres';

  @override
  String get activityAttentionSemantics => 'Aktivitet, kræver opmærksomhed';

  @override
  String connectAgentLastUsed(String time) {
    return 'Sidst brugt $time';
  }

  @override
  String get connectAgentDevelopers => 'MCP- og API-nøgler til udviklere';

  @override
  String get connectAgentLoadFailed => 'Dine forbindelser kunne ikke indlæses.';

  @override
  String get connectAgentActionFailed => 'Noget gik galt. Prøv igen.';

  @override
  String get connectChatGptTitle => 'Forbind ChatGPT';

  @override
  String get connectChatGptStepApprove => 'Tryk på »Forbind«, og log derefter ind på Omi';

  @override
  String get connectChatGptStepSend => 'Send den besked, vi har skrevet for dig';

  @override
  String get openChatGpt => 'Åbn ChatGPT';

  @override
  String get chatGptConnectedEverywhere => 'Forbundet på telefon og computer';

  @override
  String get tryAskingChatGpt => 'Prøv at spørge ChatGPT';

  @override
  String get tryAskingChatGptFooter => 'Tryk på et for at åbne ChatGPT med det udfyldt.';

  @override
  String get chatGptExampleMeetings => 'Hvad sagde jeg ja til på gårsdagens møder?';

  @override
  String get chatGptExampleTasks => 'Lav mine åbne Omi-opgaver om til en plan for denne uge.';

  @override
  String get chatGptExampleGoals => 'Hvad ved Omi om mine mål?';

  @override
  String get disconnectChatGpt => 'Afbryd ChatGPT';

  @override
  String get disconnectChatGptQuestion => 'Afbryd ChatGPT?';

  @override
  String get disconnectChatGptMessage =>
      'ChatGPT vil ikke længere kunne læse dine Omi-minder, -samtaler eller -opgaver.';

  @override
  String connectAgentNamed(String name) {
    return 'Forbind $name';
  }

  @override
  String connectAgentKeyCreated(String name) {
    return 'Nøglen »$name« er oprettet';
  }

  @override
  String get connectAgentPrepareFailed => 'Nøglen kunne ikke oprettes. Tjek din forbindelse, og prøv igen.';

  @override
  String get copyPrompt => 'Kopiér prompt';

  @override
  String revokeAgentKeyQuestion(String name) {
    return 'Tilbagekald nøglen til $name?';
  }

  @override
  String revokeAgentKeyMessage(String name) {
    return '$name mister straks adgangen til din Omi-hukommelse.';
  }

  @override
  String get reconnect => 'Forbind igen';

  @override
  String get chatGptNeedsReconnect => 'Kræver mere adgang. Forbind igen for at rette det.';

  @override
  String get summaryNotSummarizedYet => 'Ikke opsummeret endnu';

  @override
  String get summaryEmptyStateBody => 'Omi kan gøre denne samtale til et overblik, nøglepunkter og opgaver.';

  @override
  String get summaryWithOmi => 'Opsummer med Omi';

  @override
  String summaryWithTemplate(String name) {
    return 'Opsummer med $name';
  }

  @override
  String get summaryUseDifferentTemplate => 'Brug en anden skabelon';

  @override
  String get summaryFromTheTranscript => 'Fra transskriptionen';

  @override
  String get summaryReadFullTranscript => 'Læs hele transskriptionen';

  @override
  String get summarySheetTitle => 'Opsummer med';

  @override
  String get summaryOmiTemplateSubtitle => 'Overblik, nøglepunkter og opgaver';

  @override
  String get summaryYourTemplates => 'Dine skabeloner';

  @override
  String get summarySuggestedTemplates => 'Foreslået til denne samtale';

  @override
  String get summaryBrowseTemplates => 'Gennemse skabeloner';

  @override
  String get summaryCreateYourOwn => 'Opret din egen';

  @override
  String get summaryUseForNewConversations => 'Gør dette til min standard';

  @override
  String get summaryTemplatesLoadFailed => 'Dine skabeloner kunne ikke indlæses. Omi virker stadig.';

  @override
  String get summaryNoTemplatesYet =>
      'Du har ikke tilføjet nogen skabeloner endnu. Gennemse nogle, eller lav din egen.';

  @override
  String summarySummarizingWith(String name) {
    return 'Opsummerer med $name…';
  }

  @override
  String summaryTemplateFailedTitle(String name) {
    return '$name kunne ikke blive færdig';
  }

  @override
  String get summaryTemplateFailedBody => 'Skabelonen returnerede ikke en opsummering for denne samtale.';

  @override
  String get summaryWithOmiInstead => 'Opsummer med Omi i stedet';

  @override
  String get summaryBusyTitle => 'Behandles stadig';

  @override
  String get summaryBusyBody => 'Omi arbejder allerede på denne samtale. Opsummeringen vises her, når den er færdig.';

  @override
  String get summaryTranscriptionPendingTitle => 'Ikke transskriberet endnu';

  @override
  String get summaryTranscriptionPendingBody => 'Opsummeringen vises, når transskriptionen er klar.';

  @override
  String get summaryCheckAgain => 'Tjek igen';

  @override
  String get summaryLimitTitle => 'Grænsen for opsummeringer er nået';

  @override
  String get summaryLimitBody =>
      'Du har genereret flere opsummeringer igen inden for den seneste time. Prøv igen senere.';

  @override
  String get summaryFailedTitle => 'Kunne ikke opsummere';

  @override
  String get summaryProviderQuota => 'Fyld op på kontoen hos din AI-udbyder, eller tjek kvoten.';

  @override
  String get summaryProviderRateLimit =>
      'Din AI-udbyder begrænser, hvor hurtigt du kan sende anmodninger. Prøv igen senere.';

  @override
  String get summaryProviderInvalidKey => 'Opdater din AI-udbyders API-nøgle i indstillingerne.';

  @override
  String get summaryFailedBody => 'Noget gik galt under opsummeringen af denne samtale.';

  @override
  String get noContentToDisplay => 'Intet indhold at vise';

  @override
  String get processingTakingLonger => 'Arbejder stadig — det tager længere end normalt.';

  @override
  String get onDeviceAtCapTitle => 'Du har nået denne måneds grænse';

  @override
  String get onDeviceAtCapBody => 'Omi optager stadig. Vælg, hvordan resten af måneden skal transskriberes.';

  @override
  String onDeviceLiveHoursReturn(String date) {
    return 'Dit forbrug nulstilles $date.';
  }

  @override
  String get onDeviceTranscribeOnPhone => 'Transskribér på denne telefon';

  @override
  String get onDeviceIncluded => 'Inkluderet';

  @override
  String get onDeviceOptionChargingBody => 'Kører, mens telefonen oplader.';

  @override
  String get onDeviceUpgradeBody => 'Opgrader til Omi Pro for taleradskillelse og højere præcision';

  @override
  String get onDeviceAtCapFooter =>
      'Intet går tabt uanset hvad. Du kan ændre det under Indstillinger › Transskription.';

  @override
  String onDeviceStepOf(int step, int total) {
    return 'Trin $step af $total';
  }

  @override
  String get onDeviceSetupBody =>
      'Omi henter en talemodel én gang. Derefter bliver dine optagelser til tekst lige her uden at tælle med i dit forbrug.';

  @override
  String get onDeviceSpeechModel => 'Talemodel';

  @override
  String onDeviceMegabytes(String size) {
    return '$size MB';
  }

  @override
  String onDeviceDownloadingWifi(int percent) {
    return 'Downloader via Wi-Fi · $percent %';
  }

  @override
  String onDeviceDownloadingPercent(int percent) {
    return 'Downloader · $percent %';
  }

  @override
  String onDeviceTimeLeft(String time) {
    return 'Ca. $time tilbage';
  }

  @override
  String get onDeviceWaitingForWifi => 'Venter på Wi-Fi';

  @override
  String get onDeviceDownloadFailed => 'Download blev ikke fuldført';

  @override
  String get onDeviceModelNotDownloaded => 'Ikke downloadet';

  @override
  String onDeviceModelInstalled(String size) {
    return 'Installeret · $size';
  }

  @override
  String get onDeviceModelUnsupported => 'Endnu ikke tilgængelig på denne telefon';

  @override
  String get onDeviceSetupKeepRecording => 'Bliv ved med at optage, mens den downloader. Intet venter på det.';

  @override
  String get onDeviceSetupAudioStays => 'Lyden bliver på din telefon, indtil den er transskriberet.';

  @override
  String get onDeviceWifiOnly => 'Download kun via Wi-Fi';

  @override
  String get onDeviceDownloadModel => 'Download talemodel';

  @override
  String get onDeviceScheduleTitle => 'Hvornår der transskriberes';

  @override
  String get onDeviceScheduleHeadline => 'Hvornår skal Omi transskribere?';

  @override
  String get onDeviceScheduleBody => 'Du kan ændre det når som helst.';

  @override
  String get onDeviceScheduleCharging => 'Under opladning';

  @override
  String get onDeviceScheduleChargingBody =>
      'Transskriptioner vises, når du har sat telefonen til opladning, typisk om natten.';

  @override
  String get onDeviceBatteryAlmostNone => 'Batteri: næsten intet';

  @override
  String get onDeviceScheduleHours => 'Med få timers mellemrum';

  @override
  String get onDeviceScheduleHoursBody =>
      'Indhenter i korte omgange på batteri, så transskriptioner sjældent er mere end et par timer bagud.';

  @override
  String onDeviceBatteryPerDay(int percent) {
    return 'Batteri: ca. $percent % om dagen';
  }

  @override
  String get onDeviceScheduleLive => 'Mens du taler';

  @override
  String get onDeviceScheduleLiveBody => 'Transskriberer regelmæssigt, mens Omi er åben.';

  @override
  String onDeviceBatteryPerHour(int percent) {
    return 'Batteri: ca. $percent % pr. times samtale';
  }

  @override
  String onDeviceQueueWaiting(String duration) {
    return '$duration venter på transskription';
  }

  @override
  String get onDeviceQueueChargingBody =>
      'De er klar, når du sætter telefonen til opladning. Optagelsen fortsætter som normalt.';

  @override
  String get onDeviceQueueHoursBody => 'Omi indhenter med få timers mellemrum. Optagelsen fortsætter som normalt.';

  @override
  String get onDeviceQueueLowBatteryBody =>
      'Venter på en oplader, fordi batteriet er lavt. Optagelsen fortsætter som normalt.';

  @override
  String get onDeviceTranscribeNow => 'Transskribér nu';

  @override
  String get onDeviceUsesBattery => 'Bruger batteri';

  @override
  String get onDeviceTranscribing => 'Transskriberer…';

  @override
  String get onDeviceWaitingForCharger => 'Venter på oplader';

  @override
  String get onDeviceWaitingToTranscribe => 'Venter på transskription';

  @override
  String get onDeviceWaitingForSetup => 'Gemt, venter på opsætning';

  @override
  String get onDeviceTranscribedOnIphone => 'Transskriberet på denne iPhone';

  @override
  String get onDeviceTranscribedOnPhone => 'Transskriberet på denne telefon';

  @override
  String get onDeviceTranscribedSummarizedOnIphone => 'Transskriberet og opsummeret på denne iPhone';

  @override
  String get onDeviceSummarizedByCloud => 'Opsummeret af Omi Cloud';

  @override
  String get onDeviceWhyPhoneTitle => 'Hvorfor det skete på din telefon';

  @override
  String get onDeviceWhyLiveHoursUsed => 'Du nåede denne måneds grænse, så Omi transskriberede dette på din telefon.';

  @override
  String get onDeviceWhySavingLiveHours => 'Du valgte at transskribere på denne telefon for at spare på forbruget.';

  @override
  String get onDeviceWhySummaryOnPhone => 'Resuméet blev også skrevet på denne iPhone.';

  @override
  String get onDeviceWhyNoSummary => 'Der er intet resumé, fordi resuméer af transskriptioner på enheden er slået fra.';

  @override
  String get onDeviceWhyCloudTitle => 'Hvorfor Omi Cloud skrev dette resumé';

  @override
  String get onDeviceWhyCloudIphone =>
      'Denne iPhone kan ikke opsummere selv (det kræver en iPhone 15 Pro eller nyere). Transskriptionen blev lavet på din telefon, og kun teksten blev sendt til Omi til opsummering. Det tæller ikke med i dit forbrug.';

  @override
  String get onDeviceWhyCloudPhone =>
      'Denne telefon kan ikke opsummere selv. Transskriptionen blev lavet på din telefon, og kun teksten blev sendt til Omi til opsummering. Det tæller ikke med i dit forbrug.';

  @override
  String get onDeviceRedoWithCloud => 'Lav igen med Omi Cloud';

  @override
  String get onDeviceRedoHint => 'Opgrader til Omi Pro for taleradskillelse og højere præcision';

  @override
  String get onDeviceKeepEverything => 'Spring resuméer af transskriptioner på enheden over';

  @override
  String get onDeviceKeepEverythingSubtitle =>
      'Der laves ikke automatisk resuméer af transskriptioner på enheden. Omi kan stadig modtage lyd fra livetransskription og synkronisering med skyen samt tekst, når du chatter, redigerer eller slår dette fra.';

  @override
  String get onDeviceAfterLiveHours => 'Når du når din grænse';

  @override
  String get onDeviceWhen => 'Hvornår';

  @override
  String get onDeviceSummaries => 'Resuméer';

  @override
  String get onDeviceSummariesOnIphone => 'På denne iPhone';

  @override
  String get onDeviceSummariesCloud => 'Af Omi Cloud';

  @override
  String get onDeviceSaveLiveHours => 'Transskribér altid på denne telefon';

  @override
  String get onDeviceSaveLiveHoursSubtitle => 'Sparer på dit forbrug. Ingen talemærker.';

  @override
  String get onDeviceOnThisPhone => 'På denne telefon';

  @override
  String get onDeviceAudioWaiting => 'Lyd, der venter på telefonen';

  @override
  String get onDeviceRemoveModel => 'Fjern talemodel';

  @override
  String get onDeviceRemoveModelTitle => 'Fjern talemodel?';

  @override
  String get onDeviceRemoveModelMessage =>
      'Optagelser venter på denne telefon, indtil du henter den igen, eller dit forbrug nulstilles.';

  @override
  String get onDeviceRemove => 'Fjern';

  @override
  String get onDeviceFinishSetupTitle => 'Fuldfør opsætningen for at se dine transskriptioner';

  @override
  String get onDeviceFinishSetupBody =>
      'Du har nået denne måneds grænse. Omi optager og gemmer stadig lyd på din telefon. Hent talemodellen, så indhenter den det forsømte.';

  @override
  String onDeviceDownloadSize(String size) {
    return 'Download på $size';
  }

  @override
  String get onDeviceUnsupportedBody =>
      'Denne telefon kan ikke køre talemodellen endnu. Lyden forbliver gemt, indtil dit forbrug nulstilles, eller du opgraderer.';

  @override
  String get onDeviceEntrySubtitle => 'Når du når grænsen, så transskribér på denne telefon';

  @override
  String onDeviceMeterLineShort(int percent, String reset) {
    return '$percent% brugt · $reset';
  }

  @override
  String onDeviceMeterLineHours(int percent, int hours, String reset) {
    return '$percent% brugt · cirka $hours timers optagelse tilbage · $reset';
  }

  @override
  String get onDeviceGetMoreUsage => 'Få mere forbrug';

  @override
  String onDeviceGettingSpeechReady(int percent) {
    return 'Gør tale klar · $percent %';
  }

  @override
  String heldAudioRecordingTitle(String time) {
    return 'Optagelse, $time';
  }

  @override
  String heldAudioRecordingSubtitle(String duration) {
    return '$duration · Venter på transskription';
  }

  @override
  String get heldAudioLiveTitle => 'Cloud-transskription er sat på pause';

  @override
  String get heldAudioLiveBody => 'Du har nået denne måneds grænse. Omi bliver ved med at optage.';

  @override
  String heldAudioRecordedSinceLimit(int minutes) {
    return '$minutes min optaget siden grænsen';
  }

  @override
  String heldAudioWaiting(String duration) {
    return '$duration venter';
  }

  @override
  String heldAudioCardTitle(String duration) {
    return '$duration venter på transskription';
  }

  @override
  String heldAudioAndMore(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'og $count mere',
      one: 'og 1 mere',
    );
    return '$_temp0';
  }

  @override
  String get heldAudioRecovering => 'Transskriberer dine ventende optagelser';

  @override
  String get processingPaused => 'Behandlingen er sat på pause. Du har nået denne måneds grænse.';

  @override
  String get processingStored => 'Dine optagelser gemmes til senere.';

  @override
  String processingEstimate(String duration, String percent) {
    return '$duration, $percent % af denne måneds tid.';
  }

  @override
  String get processingNewestFirst =>
      'Vi behandler de nyeste optagelser først, så langt kvoten rækker. Resten bliver ved med at vente.';

  @override
  String get processingProgress => 'Behandler dine ventende optagelser…';

  @override
  String get waitingForTranscriptionAllowance => 'Venter på ledig transskriptionskvote';

  @override
  String get processingDeferred => 'Venter på behandling';

  @override
  String processingCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count samtaler venter',
      one: '1 samtale venter',
    );
    return '$_temp0';
  }

  @override
  String playbackPartialAudioSaved(String saved, String total) {
    return '$saved af $total lyd gemt';
  }

  @override
  String get activityAttentionLinkStalledSubtitle => 'Omi optager stadig';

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
      other: '$count øjeblikke',
      one: '1 øjeblik',
    );
    return '$_temp0';
  }

  @override
  String get episodeMoments => 'Øjeblikke';

  @override
  String get episodeFollowUps => 'Opfølgning';

  @override
  String get episodeOpenTranscript => 'Åbn transskription';

  @override
  String get episodeSoFar => 'Indtil videre';

  @override
  String get episodeUpdatedJustNow => 'Opdateret lige nu · fulde noter når det slutter';

  @override
  String episodeUpdatedMinutesAgo(int minutes) {
    return 'Opdateret for $minutes min. siden · fulde noter når det slutter';
  }

  @override
  String get episodeNotesUnavailable => 'Løbende noter opdateres ikke. Se transskriptionen indtil videre.';

  @override
  String episodeCaptureFor(String duration) {
    return 'Optager · $duration';
  }

  @override
  String get episodePrevious => 'Forrige episode';

  @override
  String captureChunksPending(int pending) {
    return 'Afventende dele: $pending';
  }

  @override
  String get episodeNotesSoon => 'Noterne vises efter de første minutters snak.';

  @override
  String get episodeWrapUpNow => 'Afslut nu';

  @override
  String get episodeWrapsUpHint => 'Omi afslutter dette, når du går videre';

  @override
  String episodeTaskCaptured(String text) {
    return 'Opgave fanget: $text';
  }

  @override
  String episodeReminderCaptured(String text) {
    return 'Påmindelse fanget: $text';
  }

  @override
  String episodeTaskSaved(String text) {
    return 'Opgave gemt: $text';
  }

  @override
  String episodeAddingFromOmi(String duration) {
    return 'tilføjer $duration fra din Omi';
  }

  @override
  String get episodeListeningNow => 'Lytter nu';

  @override
  String get deviceHeardToday => 'Hørt i dag';

  @override
  String get deviceToSync => 'mangler synk';

  @override
  String get deviceRightNow => 'Lige nu';

  @override
  String deviceLiveEpisode(String duration) {
    return 'Live-episode · $duration';
  }

  @override
  String get deviceCatchingUp => 'Indhenter';

  @override
  String deviceCatchingUpProgress(int done, int total) {
    return '$done af $total min';
  }

  @override
  String get deviceControls => 'Betjening';

  @override
  String homeBackgroundLine(String items) {
    return 'Også: $items';
  }

  @override
  String get deviceOnboardingPressButtonTitle => 'Tryk på knappen på din Omi';

  @override
  String get deviceOnboardingPressButtonSubtitle => 'Ét kort tryk. Spørg derefter om hvad som helst.';

  @override
  String get deviceOnboardingAskNowTitle => 'Stil dit spørgsmål';

  @override
  String get deviceOnboardingAskNowSubtitle => 'Sig det højt. Omi lytter.';

  @override
  String get deviceOnboardingPressAgainHint => 'Færdig? Tryk på knappen igen for at sende.';

  @override
  String trialUpsellTitle(int days) {
    return 'Prøv Omi Pro gratis i $days dage';
  }

  @override
  String get trialUpsellCardNote => 'Tilføj et kort for at starte. Du betaler intet i dag.';

  @override
  String trialUpsellRenewalTerms(int days) {
    return 'Efter $days dage starter dit betalte abonnement til prisen nedenfor, medmindre du opsiger før. Opsig under Indstillinger > Plan og forbrug.';
  }

  @override
  String trialUpsellClaim(int days) {
    return 'Få min prøveperiode på $days dage';
  }

  @override
  String settingsUpgradeTrialSubtitle(int days) {
    return 'Start din gratis prøveperiode på $days dage';
  }

  @override
  String get pairingPowerOnTitle => 'Tænd for din Omi';

  @override
  String get pairingPowerOnSubtitle => 'Tryk én gang på knappen og hold den tæt på din telefon.';

  @override
  String get walkthroughBackgroundRecordingNote =>
      'Det var det. Omi bliver ved med at optage dine samtaler i baggrunden.';

  @override
  String get noThanks => 'Nej tak';

  @override
  String get recapInTheBackground => 'I baggrunden';

  @override
  String retentionOfferAccept(int percent) {
    return 'Bliv for $percent% rabat';
  }

  @override
  String retentionOfferBody(String price, int months) {
    return 'Bliv og betal $price om måneden de næste $months måneder.';
  }

  @override
  String retentionOfferApplied(int percent, int months) {
    return 'Færdig. $percent% rabat de næste $months måneder.';
  }

  @override
  String get othersSpeakerLabel => 'Andre';

  @override
  String get livePreviewListening => 'Listening… words appear here as you speak.';

  @override
  String get livePreviewStarting => 'Starting live preview…';

  @override
  String get openLoopAnswerDone => 'Færdig';

  @override
  String get openLoopAnswerRemind => 'Mind mig senere';

  @override
  String get openLoopAnswerDrop => 'Drop det';

  @override
  String get syncRejectionInvalidDate => 'Ugyldig optagedato';

  @override
  String get syncDeleteKeptUploading => 'Nogle dele uploades stadig og blev beholdt';

  @override
  String get syncRejectionServer => 'Afvist af serveren';

  @override
  String get syncRejectionTooLarge => 'For stor';

  @override
  String get syncCardUploadsPaused => 'Uploads er sat på pause et øjeblik. De fortsætter automatisk.';

  @override
  String episodeContinues(Object title) {
    return 'Fortsætter ”$title”';
  }

  @override
  String episodeLiveSince(Object time) {
    return '· siden $time';
  }

  @override
  String get episodeNotesStartWithTranscript => 'Noter begynder, når den endelige transskription ankommer.';

  @override
  String livePreviewBehind(Object duration) {
    return 'Endelig transskription ca. $duration bagefter';
  }

  @override
  String get livePreviewCatchingUp => 'Endelig transskription indhenter';

  @override
  String get livePreviewNoEngineBody => 'Dine ord vises her et til to minutter efter, du har sagt dem.';

  @override
  String get livePreviewOnPhoneDivider => 'Lige nu, på denne telefon';

  @override
  String get livePreviewTurnOnLiveText => 'Aktivér live-tekst';

  @override
  String get onTheWayUploadsByItself =>
      'Uploader af sig selv. Samtalerne udfyldes, efterhånden som optagelserne lander.';

  @override
  String get onTheWayUploadsWhenOnline =>
      'Uploader af sig selv, når du er online igen. Samtalerne udfyldes, efterhånden som optagelserne lander.';

  @override
  String get onTheWayDayUploading => 'Uploader';

  @override
  String get onTheWayDayNext => 'Næste';

  @override
  String get onTheWayDayQueued => 'I kø';

  @override
  String get onTheWayNoDate => 'Ingen dato';

  @override
  String get onTheWayFootnote =>
      'Optagelser, der fejler, bliver ved med at prøve igen i baggrunden. Alt, hvad vi ikke kan transskribere, bliver automatisk rapporteret til os.';

  @override
  String deleteLocalRecordingsWarning(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          '$count optagelser er endnu ikke uploadet. Hvis du sletter dem nu, mister du dem — lad appen være åben, så uploaden kan blive færdig.',
      one:
          'En optagelse er endnu ikke uploadet. Hvis du sletter den nu, mister du den — lad appen være åben, så uploaden kan blive færdig.',
    );
    return '$_temp0';
  }

  @override
  String get deleteConfirmGraceSubtitle => 'Se, hvad der sker med dine data, før du forlader appen.';

  @override
  String get deletePauseConfirmation => 'Omi er sat på pause. Du kan genoptage optagelsen når som helst.';

  @override
  String deleteProcessingKept(int count, int days) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count optagelser behandles stadig. De gemmes på din konto i yderligere ',
      one: '1 optagelse behandles stadig. Den gemmes på din konto i yderligere ',
    );
    String _temp1 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: '$days dage.',
      one: '1 dag.',
    );
    return '$_temp0$_temp1';
  }

  @override
  String deleteDataErasedAfterDays(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: 'Dine minder og samtaler slettes efter $days dage.',
      one: 'Dine minder og samtaler slettes efter 1 dag.',
    );
    return '$_temp0';
  }

  @override
  String get deleteAppsDisconnectImmediately => 'Dine apps og integrationer afbrydes med det samme.';

  @override
  String get deleteSubscriptionImmediately => 'Dit abonnement opsiges med det samme.';

  @override
  String get deleteRestoreTitle => 'Din konto afventer sletning';

  @override
  String get deleteRestoreSubtitle => 'Har du skiftet mening? Gendan din konto, før den slettes.';

  @override
  String get deleteRestoreKeepData => 'Gendan dine minder og samtaler.';

  @override
  String get deleteRestoreBillingNotice =>
      'Dit abonnement forbliver opsagt. Tilslut apps og integrationer igen, når kontoen er gendannet.';

  @override
  String deleteRestoreDaysRemaining(int days) {
    String _temp0 = intl.Intl.pluralLogic(
      days,
      locale: localeName,
      other: 'Du har $days dage tilbage til at gendanne din konto.',
      one: 'Du har 1 dag tilbage til at gendanne din konto.',
    );
    return '$_temp0';
  }

  @override
  String get deleteRestoreButton => 'Gendan min konto';

  @override
  String get deleteFinishButton => 'Afslut sletning';

  @override
  String get deleteFinishNowButton => 'Slet min konto nu';

  @override
  String get deleteFinishNowWarning =>
      'Dette afslutter perioden, hvor kontoen kan gendannes. Din konto og dens optagelser slettes permanent.';

  @override
  String get deleteRestoreLessThanDayRemaining => 'Du har mindre end en dag tilbage til at gendanne din konto.';

  @override
  String get deleteFinishNowTitle => 'Slet din konto?';

  @override
  String get syncHealthAlerts => 'Synkroniseringsadvarsler';

  @override
  String get syncHealthAlertsDescription => 'Advar, hvis Omi ikke har synkroniseret optagelser i over et døgn';

  @override
  String get syncStallAlertTitle => 'Omi synkroniserer ikke';

  @override
  String syncStallAlertBody(int hours) {
    return 'Der er ikke synkroniseret optagelser fra din Omi i over $hours timer. Åbn Omi for at tjekke din enheds forbindelse.';
  }

  @override
  String get activityAttentionSyncStalledTitle => 'Omi synkroniserer ikke';

  @override
  String activityAttentionSyncStalledSubtitle(int hours) {
    return 'Ingen optagelser synkroniseret i over $hours timer';
  }

  @override
  String get yearlySwitchTitle => 'Skift til årlig';

  @override
  String yearlySwitchRowSavings(String amount) {
    return 'Spar $amount om året';
  }

  @override
  String yearlySwitchHomeTitle(String amount) {
    return 'Spar $amount om året med årlig betaling';
  }

  @override
  String yearlySwitchFirstYearHeadline(String monthly) {
    return 'Årligt: $monthly/md. det første år';
  }

  @override
  String yearlySwitchFirstYearBilled(String price, String yearly) {
    return 'Faktureres årligt: $price for det første år, derefter $yearly om året';
  }

  @override
  String get yearlySwitchHomeSubtitle => 'Samme abonnement, betalt én gang om året';

  @override
  String get yearlySwitchPlanLabel => 'Abonnement';

  @override
  String yearlySwitchPlanValue(String plan, String price) {
    return '$plan, $price om året';
  }

  @override
  String get yearlySwitchFirstYearLabel => 'Første år';

  @override
  String yearlySwitchFirstYearValue(String monthly, String price) {
    return '$monthly/md., $price årligt';
  }

  @override
  String get yearlySwitchDueToday => 'Betales i dag';

  @override
  String get yearlySwitchRenews => 'Fornyes';

  @override
  String yearlySwitchRenewsAt(String date, String price) {
    return '$date til $price';
  }

  @override
  String get yearlySwitchCreditNote => 'Inkluderer kredit for resten af denne måned.';

  @override
  String get yearlySwitchDeclined => 'Betalingen blev afvist. Du betaler stadig månedligt.';

  @override
  String get yearlySwitchFailed => 'Kunne ikke skifte. Du betaler stadig månedligt.';

  @override
  String get yearlySwitchPreviewFailed => 'Kunne ikke indlæse din pris.';

  @override
  String get yearlySwitchUnavailable => 'Årlig betaling er ikke tilgængelig for dit abonnement lige nu.';

  @override
  String get yearlySwitchDoneTitle => 'Du betaler nu årligt';

  @override
  String yearlySwitchDoneBody(String amount, String date) {
    return '$amount trukket i dag. Fornyes $date.';
  }

  @override
  String chatAppsWaitingMessageIn(String app) {
    return 'Send beskeden i $app. Denne skærm opdateres, så snart Omi modtager den.';
  }

  @override
  String chatAppsCodeExpiredMessageIn(String app) {
    return 'Få en ny kode, og send den fra $app.';
  }

  @override
  String get episodeWritingNotes => 'Skriver noter…';

  @override
  String get homeStepTranscribing => 'Transskriberer…';

  @override
  String get episodeWritingNotesDetail => 'Vi gør først transskriptionen færdig. Du kan godt forlade siden.';

  @override
  String episodeCoversUpTo(Object time) {
    return 'Dækker frem til $time · fulde noter, når det er slut';
  }

  @override
  String liveTranscribedUpTo(Object time) {
    return 'Transskriberet frem til $time';
  }

  @override
  String liveAudioSaved(Object duration) {
    return '$duration gemt';
  }

  @override
  String get liveAudioSavedDetail => 'Talere og den endelige transskription dukker op her under upload.';

  @override
  String get searchNoiseFilter => 'Korte klip';

  @override
  String reviewChangeConversationCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count samtaler',
      one: '1 samtale',
    );
    return '$_temp0';
  }

  @override
  String reviewChangePlaceCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count steder',
      one: '1 sted',
    );
    return '$_temp0';
  }

  @override
  String reviewChangeShowAll(int count) {
    return 'Vis alle $count';
  }

  @override
  String get reviewChangeSeeEvidence => 'Se belæg';

  @override
  String get reviewChangeViewTask => 'Vis opgave';

  @override
  String get dreamReportShadowBanner =>
      'Forhåndsvisning: Dream viser, hvad der ville blive ændret, men intet i din konto ændres endnu.';

  @override
  String dreamReportStats(int records, int tokens) {
    return 'Læste $records elementer · $tokens tokens';
  }

  @override
  String get dreamReportFeedback => 'Rapporteret til Omi-teamet';

  @override
  String dreamReportPasses(int count, int limit) {
    return '$count af $limit kørsler i dag';
  }

  @override
  String dreamReportQueued(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count ændringer venter',
      one: '1 ændring venter',
      zero: 'Ingen ændringer venter',
    );
    return '$_temp0';
  }

  @override
  String dreamReportDropped(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count ældre ændringer sprunget over',
      one: '1 ældre ændring sprunget over',
    );
    return '$_temp0';
  }

  @override
  String dreamReportPrivacyHeld(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count rapporter tilbageholdt af hensyn til privatlivet',
      one: '1 rapport tilbageholdt af hensyn til privatlivet',
    );
    return '$_temp0';
  }

  @override
  String get syncStepLabelDownload => 'Omi → telefon';

  @override
  String get syncStepLabelUpload => 'Upload';

  @override
  String get syncStepLabelTranscribe => 'Transskriber';

  @override
  String get syncDetailsForSupport => 'Til support';

  @override
  String get episodeOnDeviceNotesFootnote =>
      'Udarbejdet på din telefon, mens du taler. De fuldstændige noter kommer med den endelige transskription.';

  @override
  String get episodeOnThisPhone => 'På denne telefon';

  @override
  String get livePreviewNoEngineTitle => 'Optager sikkert';

  @override
  String get onTheWayDetailsForSupport => 'Detaljer til support';

  @override
  String homeNoiseFoldHidden(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count korte klip skjult',
      one: '1 kort klip skjult',
    );
    return '$_temp0';
  }

  @override
  String get homeNoiseFoldShow => 'Vis';

  @override
  String homeNoiseFoldHide(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Skjul $count korte klip',
      one: 'Skjul 1 kort klip',
    );
    return '$_temp0';
  }

  @override
  String get speakerWholeRecording => 'Anvend på hele optagelsen';

  @override
  String get speakerSelectionChanged => 'Taleren er ændret. Vælg linjerne igen.';

  @override
  String speakerRenameIssue(String reason) {
    String _temp0 = intl.Intl.selectLogic(
      reason,
      {
        'limit': 'Optagelsen er for stor. Vælg færre linjer i én samtale.',
        'partial': 'Nogle linjer blev gemt. Vælg de resterende og prøv igen.',
        'other': 'Nogle linjer blev gemt. Vælg de resterende og prøv igen.',
      },
    );
    return '$_temp0';
  }

  @override
  String speakerRecordingCoverage(String state, int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Omdøbte $count linjer kun i de tilgængelige samtaler.',
      one: 'Omdøbte 1 linjer kun i de tilgængelige samtaler.',
    );
    String _temp1 = intl.Intl.selectLogic(
      state,
      {
        'scope': 'Andre linjer med denne stemme (optagelsens omfang er ubekræftet)',
        'other': '$_temp0',
      },
    );
    return '$_temp1';
  }

  @override
  String get episodeFinishingUp => 'Afslutter…';

  @override
  String get buildAndShareApp => 'Byg og del din tilpassede app';

  @override
  String get membersAndCounting => '8000+ medlemmer og tæller.';

  @override
  String get privacyIntro =>
      'Hos Omi er vi forpligtede til at beskytte dit privatliv. Denne side giver dig mulighed for at styre, hvordan dine data gemmes og bruges.';

  @override
  String get dataProtectionDesc =>
      'Dine data er som standard sikret med stærk kryptering. Gennemgå dine indstillinger og fremtidige privatlivsindstillinger nedenfor.';

  @override
  String get transcriptionConfig => 'Konfigurer STT-udbyder';

  @override
  String get importDataConfig => 'Importer data fra andre kilder';

  @override
  String get understandingSubtitle => 'Ord forstået fra dine samtaler.';

  @override
  String get rememberingSubtitle => 'Fakta og detaljer husket for dig.';

  @override
  String get debugLogsDesc => 'Hjælper med at diagnosticere problemer';

  @override
  String get deleteKnowledgeGraphMessage =>
      'Dette vil slette alle afledte videngraf-data (noder og forbindelser). Dine originale minder forbliver sikre. Grafen vil blive genopbygget over tid eller ved næste anmodning.';

  @override
  String get deleteKnowledgeGraphDesc => 'Ryd alle noder og forbindelser';

  @override
  String get enhanceTranscriptAccuracyDesc =>
      'Efterhånden som vores model forbedres, kan vi levere bedre transskriptionsresultater for dine optagelser.';

  @override
  String get bestInClassTranscription => 'Bedste transskription i klassen';

  @override
  String get optimizedForConversation => 'Optimeret til samtale';

  @override
  String get highAccuracy => 'Høj nøjagtighed';

  @override
  String get privacyFirst => 'Privatliv først';

  @override
  String get keepGoing => 'Fortsæt';

  @override
  String get personalGrowthJourney => 'Din personlige vækstrejse med AI, der lytter til hvert ord.';

  @override
  String get memoryAllowUse => 'Tillad brug';

  @override
  String get memoryDontUse => 'Brug ikke';

  @override
  String get alwaysInContext => 'Altid i kontekst';

  @override
  String get firmwareBatteryAbove15 => 'Batteri over 15%';

  @override
  String get configureSttProvider => 'Konfigurer STT-udbyder';

  @override
  String get clearAllNodesAndConnections => 'Ryd alle noder og forbindelser';

  @override
  String get welcomeToOmiDescription =>
      'Velkommen til Omi! Din AI-ledsager er klar til at hjælpe dig med samtaler, opgaver og meget mere.';

  @override
  String get conversationsProcessedAutomatically => 'Samtaler behandles automatisk';

  @override
  String get getInsightsInstantly => 'Få indsigter og resuméer øjeblikkeligt';

  @override
  String get dailyScoreDescription => 'En score til at hjælpe dig\nmed at fokusere på udførelse.';

  @override
  String get startConversation => 'Start en samtale og lad magien begynde';

  @override
  String get wearableAiCompanion => 'Bærbar AI-ledsager';

  @override
  String get organizeAndControlMemories => 'Organiser og kontroller dine minder';

  @override
  String get setAllMemoriesToPrivate => 'Indstil alle minder til privat synlighed';

  @override
  String get setAllMemoriesToPublic => 'Indstil alle minder til offentlig synlighed';

  @override
  String get selectPreferredLanguageForBestExperience => 'Vælg dit foretrukne sprog for den bedste Omi-oplevelse';

  @override
  String get enableFeaturesForBestExperience => 'Aktiver funktioner for den bedste Omi-oplevelse på din enhed.';

  @override
  String get deliveryTimeDescription => 'Hvornår du modtager din daglige opsummering';

  @override
  String get configureSTTProvider => 'Konfigurer STT-udbyder';

  @override
  String get setConversationEndDescription => 'Indstil, hvornår samtaler afsluttes automatisk';

  @override
  String get clearNodesDescription => 'Ryd alle knudepunkter og forbindelser';

  @override
  String get deleteKnowledgeGraphWarning =>
      'Dette vil slette alle afledte vidensgrafsdata. Dine originale minder forbliver sikre.';

  @override
  String get createAndShareYourApp => 'Opret og del din app';

  @override
  String get e2eeDescription =>
      'End-to-end-kryptering er guldstandarden for privatliv. Når det er aktiveret, krypteres dine data på din enhed, før de sendes til vores servere. Det betyder, at ingen, ikke engang Omi, kan få adgang til dit indhold.';

  @override
  String get secureEncryptionDescription =>
      'Dine data er krypteret med en nøgle, der er unik for dig, på vores servere, der er hostet på Google Cloud. Det betyder, at dit rå indhold er utilgængeligt for alle, inklusive Omi-personale eller Google, direkte fra databasen.';

  @override
  String get e2eeCardDescription =>
      'Aktiver for maksimal sikkerhed, hvor kun du kan få adgang til dine data. Tryk for at lære mere.';

  @override
  String get yourOmiUnleashed => 'Din Omi, frigjort. Bliv ubegrænset for uendelige muligheder.';

  @override
  String get privacyIntroText =>
      'Hos Omi tager vi dit privatliv meget alvorligt. Vi ønsker at være transparente om de data, vi indsamler, og hvordan vi bruger dem til at forbedre vores produkt. Her er hvad du skal vide:';

  @override
  String get commitmentText =>
      'Vi er forpligtet til kun at bruge de data, vi indsamler, til at gøre Omi til et bedre produkt for dig. Dit privatliv og din tillid er altafgørende for os.';

  @override
  String get thankYouText =>
      'Tak fordi du er en værdsat bruger af Omi. Hvis du har spørgsmål eller bekymringer, er du velkommen til at kontakte os på team@basedhardware.com.';

  @override
  String get knowledgeGraphDeleteDescription =>
      'Dette vil slette alle afledte videngrafdata (noder og forbindelser). Dine originale minder forbliver sikre. Grafen vil blive genopbygget over tid eller ved næste anmodning.';

  @override
  String get howPeopleWorks =>
      'Når en person er oprettet, kan du gå til en samtaleudskrift og tildele dem deres tilsvarende segmenter, på den måde vil Omi også kunne genkende deres tale!';

  @override
  String get buildAndShareYourCustomApp => 'Byg og del din tilpassede app';

  @override
  String get onboardingChooseYourPreference => 'Vælg din præference';

  @override
  String get onboardingGrantRequiredAccess => 'Giv den nødvendige adgang';

  @override
  String get apiEnvironmentDescription => 'Vælg hvilken server der skal forbindes til';

  @override
  String get phoneCallsUpsellFeature4 => 'Dine opkald forbliver private og sikre';

  @override
  String get omisStorageDesc =>
      'Når din Omi ikke er forbundet til din telefon, gemmer den lyd lokalt i sin indbyggede hukommelse. Du mister aldrig en optagelse.';

  @override
  String get permissionsSetupDescription => 'Aktivér nogle tilladelser, så Omi kan udfolde sin magi.';

  @override
  String get architectSubtitle => 'Avanceret AI — tusindvis af chats + agentautomatisering';

  @override
  String syncCardProgressOf(int current, int total) {
    return '$current af $total';
  }

  @override
  String get newestFirst => 'Nyeste først';

  @override
  String get backgroundModeNote => 'Fungerer indtil videre kun med Omi-enheder og forbedres løbende.';

  @override
  String conversationsNotCapturedCount(int count) {
    return 'Ikke optaget ($count)';
  }

  @override
  String get speakerTagPromptSubtitle => 'Et hurtigt tjek af stemmer fra de sidste to dage';

  @override
  String transcriptionsPendingCount(int count) {
    return 'Transskriptioner i kø $count';
  }

  @override
  String get captureRecoveryBanner => 'Omi sender ikke lyd — tryk for at oprette forbindelse igen';

  @override
  String get capturePendantDisconnectedDetail =>
      'Dit vedhæng mistede forbindelsen til denne telefon. Omi genopretter forbindelsen af sig selv, når vedhænget er tændt og i nærheden. Alt optaget før dette er i sikkerhed.';

  @override
  String get capturePendantDisconnectedShort => 'Omi genopretter forbindelsen af sig selv';

  @override
  String pinPersonSubtitle(String name) {
    return 'Behold $name, og forvent dem i dine samtaler';
  }

  @override
  String get pinPersonHonestLine => 'Omi spørger, før lignende stemmer matches.';

  @override
  String speakerTagPromptHintConfirm(String name) {
    return 'Ja øger sikkerheden for $name.';
  }

  @override
  String get localCopiesSection => 'Lokale kopier';

  @override
  String get forYou => 'Til dig';

  @override
  String get stopThese => 'Stop disse';

  @override
  String get addToTasks => 'Føj til Opgaver';

  @override
  String get showInTranscript => 'Vis transskription';

  @override
  String tentativeTaskDueDate(String date) {
    return 'Frist cirka $date';
  }

  @override
  String tentativeTaskDueDateSemantics(String date) {
    return 'Foreløbig frist $date';
  }

  @override
  String get openTask => 'Åbn opgave';

  @override
  String get completeTask => 'Fuldfør opgave';

  @override
  String get reopenTask => 'Genåbn opgave';

  @override
  String get addingToTasks => 'Føjer til Opgaver';

  @override
  String get taskAddedToTasks => 'Opgave oprettet';

  @override
  String get completedStatus => 'Fuldført';

  @override
  String get notCompletedStatus => 'Afventende';

  @override
  String get referralAffiliate => 'Partnerprogram';

  @override
  String get referralCampaignTerms =>
      'Venner får 10% rabat på Omi-enheder. Køb fra de første 2 forskellige venner giver 2 måneder Pro, køb fra de næste 3 forskellige venner giver 3 mere. Højst 5 venner og 5 måneder i alt.';

  @override
  String referralMilestone(int months, int count, int target) {
    return '$months måneder Pro · $count/$target køb';
  }

  @override
  String get referralClaim => 'Hent belønning';

  @override
  String referralClaimed(int months) {
    return '$months Pro-måneder hentet';
  }

  @override
  String get referralRewardPending => 'Din belønning gemmes til dit betalte abonnement slutter.';

  @override
  String get referralCampaignTitle => 'Anbefal Omi. Få gratis Pro.';

  @override
  String get referralCampaignSubtitle => '10% rabat på Omi til dem. Op til 5 måneders Pro til dig.';

  @override
  String get referralShareInvite => 'Del invitation';

  @override
  String get referralYourRewards => 'Dine belønninger';

  @override
  String get referralRewardFirstTitle => '2 måneders Pro';

  @override
  String get referralRewardFirstDetail => 'Når 2 venner køber Omi';

  @override
  String get referralRewardSecondTitle => '3 måneder mere';

  @override
  String get referralRewardSecondDetail => 'Når 3 venner mere køber';

  @override
  String get referralClaimShort => 'Indløs';

  @override
  String get paymentDeclinedTitle => 'Dit kort blev afvist';

  @override
  String paymentDeclinedMonthlyMessage(String plan, String price) {
    return 'Opdater kortet, eller få $plan tilbage for $price om måneden';
  }

  @override
  String paymentDeclinedAutoMonthlyMessage(String yearly, String date, String monthly, String settings) {
    return 'Din årlige betaling på $yearly gik ikke igennem. Den $date eller senere flytter vi dig til månedsabonnementet til $monthly om måneden. Opdater dit kort for at beholde årsabonnementet, eller opsig i $settings.';
  }

  @override
  String get monthlyMoveTitle => 'Du har nu månedsabonnementet';

  @override
  String monthlyMoveMessage(String date, String price, String settings, String email) {
    return 'Den $date blev $price trukket, og abonnementet fornyes hver måned. Opsig i $settings. Skriv til $email for at få pengene tilbage.';
  }

  @override
  String get trialChargeDeclinedMessage => 'Din Omi-plan startede ikke. Opdater dit kort for at slå den til.';

  @override
  String paymentDeclinedKeepPlanMessage(String plan) {
    return 'Opdater kortet for at beholde $plan';
  }

  @override
  String paymentDeclinedMessage(Object plan) {
    return 'Opdater kortet for at få $plan tilbage';
  }

  @override
  String get hasLinkedTasksLabel => 'Har tilknyttede opgaver';

  @override
  String get hasTasksFilter => 'Med opgaver';

  @override
  String firmwareUpdateNotInstalledMessage(String version) {
    return 'The update didn\'t install. Your pendant is still on $version. Please try again.';
  }

  @override
  String firmwareUpdateNotInstalledCv1Message(String version) {
    return 'Opdateringen blev ikke installeret. Dit vedhæng virker stadig på den nuværende firmware ($version). Kontakt support i stedet for at prøve opdateringen igen.';
  }

  @override
  String get firmwareUpdateUnconfirmedMessage =>
      'Couldn\'t confirm the update. Your pendant hasn\'t reconnected yet. Keep it nearby and check its firmware version before trying again.';

  @override
  String get firmwareUpdateUnconfirmedTitle => 'Update Not Confirmed';

  @override
  String get firmwareVerifyingInstallation => 'Confirming installation… This may take up to 3 minutes.';

  @override
  String get monthlySwitchTitle => 'Skift til månedlig';

  @override
  String monthlySwitchPlanValue(String plan, String price) {
    return '$plan, $price om måneden';
  }

  @override
  String monthlySwitchNote(String yearly) {
    return 'Erstatter den ubetalte årlige betaling på $yearly. Fornyes månedligt. Opsig når som helst.';
  }

  @override
  String get monthlySwitchDeclined => 'Betalingen blev afvist. Dit abonnement er uændret.';

  @override
  String get monthlySwitchUnavailable => 'Skiftet er ikke tilgængeligt lige nu. Opdater kortet i stedet.';

  @override
  String get monthlySwitchDoneTitle => 'Du betaler nu månedligt';

  @override
  String monthlySwitchDoneBody(String price) {
    return '$price betalt i dag. Fornyes månedligt.';
  }

  @override
  String get processingDeleteScopeChanged => 'Listen under behandling er ændret. Gennemgå den, og prøv igen.';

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
      other: '$limitString gratis minutter',
      one: '$limitString gratis minut',
    );
    return '$usedString af $_temp0 brugt';
  }

  @override
  String freeMinutesResets(String date) {
    return 'Nulstilles $date';
  }

  @override
  String get freeCapBody => 'Din gratis transskription i skyen er sat på pause.';

  @override
  String get omiProPlanName => 'Omi Pro';

  @override
  String get freeCapProUnlimited => 'Ubegrænset transskription i skyen';

  @override
  String get freeCapProAccuracy => 'Bedste nøjagtighed';

  @override
  String get freeCapProWaiting => 'Transskriberer dine ventende optagelser';

  @override
  String get planChoiceRowTitle => 'Vælg, hvordan du vil fortsætte med at transskribere';

  @override
  String get planChoiceRowSubtitle => 'Omi Pro eller på denne telefon';

  @override
  String get freeCapPhoneSubtitle => 'Gratis. Forbliver slået til, indtil du skifter tilbage.';

  @override
  String get transcribingOnThisPhone => 'Transskriberer på denne telefon';

  @override
  String get getPro => 'Få Pro';

  @override
  String get unlock => 'Lås op';

  @override
  String get transcribeWith => 'Transskriber med';

  @override
  String get omiCloud => 'Omi-sky';

  @override
  String get thisPhone => 'Denne telefon';

  @override
  String get onDeviceReady => 'Klar';

  @override
  String cloudMinutesLeft(int left, int limit, String date) {
    return '$left af $limit min tilbage · nulstilles $date';
  }

  @override
  String cloudMinutesAvailable(int minutes) {
    return '$minutes skyminutter tilgængelige';
  }

  @override
  String get switchBack => 'Skift tilbage';

  @override
  String get setUpThisPhone => 'Konfigurer denne telefon';

  @override
  String get speechRecognition => 'Talegenkendelse';

  @override
  String get audioStaysOnPhone => 'Lyden bliver på din telefon';

  @override
  String onDeviceModelDownloadSize(int size) {
    return '$size MB download';
  }

  @override
  String get downloadNow => 'Download nu';

  @override
  String get onWifiLater => 'Senere på Wi-Fi';

  @override
  String get conversationWritingSummary => 'Skriver dit resumé…';

  @override
  String get onTheWayServerWork => 'Arbejde rapporteret af serveren';

  @override
  String get finishNothingToProcess => 'Intet at behandle endnu.';

  @override
  String get finishStillProcessing => 'Behandles stadig. Den vises på Hjem.';

  @override
  String get finishBackToHome => 'Tilbage til Hjem';

  @override
  String get conversationSummaryWhenItEnds => 'Resumé, når denne samtale slutter';

  @override
  String get deviceUploadsWaitingOnServer => 'Uploads, der venter på serveren';

  @override
  String get syncSectionUploaded => 'Uploadet';

  @override
  String get deviceUploadsWaitingOnServerSubtitle => 'Din lyd er i sikkerhed på din enhed eller telefon';

  @override
  String conversationSummaryThrough(String time) {
    return 'Opsummering indtil $time';
  }

  @override
  String get conversationRecentTranscript => 'Seneste udskrift';

  @override
  String get finishAlreadySaved => 'Allerede gemt. Den ligger på Hjem.';

  @override
  String get finishAudioNotReceived => 'Lyd er stadig på vej.';

  @override
  String get finishFailedOffline => 'Det lykkedes ikke. Din lyd er i sikkerhed.';

  @override
  String get finishFailed => 'Det lykkedes ikke. Din lyd er i sikkerhed.';

  @override
  String get micBlockedCannotRecord => 'Giv adgang til mikrofonen for at optage.';

  @override
  String get couldNotStartRecording => 'Kunne ikke starte optagelsen.';

  @override
  String get restorePurchasesFailed => 'Kunne ikke tjekke dit abonnement.';

  @override
  String get firmwareCheckFailed => 'Kunne ikke søge efter opdateringer.';

  @override
  String get conversationStillPublic => 'Den er stadig delt via link.';

  @override
  String get goalSaveFailed => 'Kunne ikke gemme dit mål.';

  @override
  String get goalDeleteFailed => 'Kunne ikke slette. Målet er gendannet.';

  @override
  String get goalsLoadFailed => 'Kunne ikke indlæse dine mål.';

  @override
  String get missingTargetEndedRecording => 'Den optagelse er afsluttet.';

  @override
  String get missingTargetMemory => 'Mindet er væk.';

  @override
  String get missingTargetTask => 'Opgaven er væk.';

  @override
  String get missingTargetConversation => 'Kunne ikke åbne denne samtale.';

  @override
  String get couldNotRefreshConversations => 'Kunne ikke opdatere.';

  @override
  String get connectDeviceForOfflineSync => 'Tilslut din Omi for at synkronisere.';

  @override
  String get useDifferentAccountMessage =>
      'Du bliver logget ud, og Omis indstillinger på denne telefon bliver nulstillet.';

  @override
  String get rayBanMetaNotFoundAfterSetup => 'Brillerne blev ikke fundet. Er de tændte?';

  @override
  String get couldNotMoveTask => 'Kunne ikke flytte opgaven.';

  @override
  String lockedTasksKept(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Slettet. $count låste opgaver blev beholdt.',
      one: 'Slettet. 1 låst opgave blev beholdt.',
    );
    return '$_temp0';
  }

  @override
  String get settingNotSaved => 'Kunne ikke gemme ændringen.';

  @override
  String get couldNotLoadNotificationSettings => 'Kunne ikke indlæse dine indstillinger.';

  @override
  String get waitForOmiToFinish => 'Vent til Omi er færdig.';

  @override
  String get voiceNoteTooShort => 'For kort. Hold nede for at optage.';

  @override
  String get submitAppMissingFields => 'Tilføj navn, beskrivelse, billede, kategori og funktion for at indsende.';

  @override
  String get appSetupNotFinished => 'Opsætningen er ikke færdig endnu.';

  @override
  String get finishNothingKeptTitle => 'Intet at gemme';

  @override
  String get submitAppFinishDetails => 'Færdiggør detaljerne om funktion og priser ovenfor for at indsende.';

  @override
  String get finishNothingNew => 'Intet nyt endnu.';

  @override
  String get takingLongerThanUsual => 'Det tager længere tid end normalt. Vi får den på Hjem.';

  @override
  String get couldNotCheckOnIt => 'Kunne ikke tjekke status. Prøv igen.';

  @override
  String get upgradeToOpenThisOne => 'Opgrader for at åbne denne.';

  @override
  String get missingTargetConversationGone => 'Samtalen er slettet.';

  @override
  String get cantConnectRightNow => 'Kan ikke oprette forbindelse lige nu.';

  @override
  String get loadOlderFailed => 'Kunne ikke indlæse ældre. Tryk for at prøve igen.';

  @override
  String listeningWithDuration(String duration) {
    return 'Lytter · $duration';
  }

  @override
  String get conversationLiveNoEdits => 'Vent til den er slut, før du ændrer den.';

  @override
  String get finishedSummaryReady => 'Opsummering klar';

  @override
  String get writingSummaryStatus => 'Skriver opsummering…';

  @override
  String get stillWorkingOnIt => 'Vi arbejder stadig på det.';

  @override
  String get deviceReadyToUse => 'Klar til brug';

  @override
  String get firmwareUpdateFirmwareTooOld =>
      'Din enheds firmware er for gammel til denne opdatering. Kontakt support for at få hjælp til at opdatere din enhed.';

  @override
  String get firmwareUpdateAppRequired =>
      'Denne firmwareopdatering kræver en nyere version af Omi-appen. Opdater appen fra din appbutik, og søg derefter efter opdateringer igen.';

  @override
  String get quietPayerTitle => 'Ingen optagelser i 5 dage';

  @override
  String get quietPayerMessage => 'Tjek din Omi.';

  @override
  String get quietPayerCheck => 'Tjek';

  @override
  String get playManageSubscription => 'Administrer abonnement';

  @override
  String get playBilledByGoogle => 'Faktureres via Google Play';

  @override
  String get playPurchasePending => 'Din betaling afventer. Omi Pro starter, når Google Play bekræfter den.';

  @override
  String get playRestoreOtherSignIn =>
      'Dit Omi Pro er på en anden konto. Log ind med den konto, du brugte til købet, eller kontakt support.';

  @override
  String get playRestoreUnavailable => 'Vi kunne ikke bekræfte dit køb. Prøv igen, eller kontakt support.';

  @override
  String get playRestoreSwitch => 'Skift konto';

  @override
  String get playRestoreSupport => 'Kontakt support';

  @override
  String get playPurchaseOtherAccount => 'Dette Google Play-køb tilhører en anden Omi-konto.';

  @override
  String get playPurchaseNotConfirmed => 'Vi kunne ikke bekræfte købet endnu. Vi prøver igen automatisk.';

  @override
  String get playRenewalTerms =>
      'Fornyes automatisk til den viste pris, indtil du opsiger. Administrer eller opsig når som helst i Google Play.';

  @override
  String get playPaidAppUnavailable => 'Ikke tilgængelig på Android';

  @override
  String get pageNotAvailableInApp => 'Denne side er ikke tilgængelig i appen.';

  @override
  String get shopOrderPlacedCheckEmail => 'Ordren er afgivet. Tjek din e-mail for bekræftelsen.';

  @override
  String get prepaidCodeOnlyEntry => 'Indløs en forudbetalt kode';

  @override
  String get prepaidCodeOnlyDiscountError => 'Kun fuldt forudbetalte koder kan indløses her.';

  @override
  String get prepaidCodeEntry => 'Har du en kode?';

  @override
  String get prepaidCodeTitle => 'Indløs en kode';

  @override
  String get prepaidCodeFieldHint => 'Indtast din kode';

  @override
  String get prepaidCodeRedeem => 'Indløs';

  @override
  String get prepaidCodeRedeemed => 'Koden er indløst';

  @override
  String prepaidCodeResult(String reason) {
    String _temp0 = intl.Intl.selectLogic(
      reason,
      {
        'invalid': 'Denne kode er ikke gyldig. Tjek den og prøv igen.',
        'used': 'Denne kode er allerede brugt.',
        'expired': 'Denne kode er udløbet.',
        'hasPlan': 'Du har allerede en plan. Din kode blev ikke brugt. Indløs den, når din plan slutter.',
        'notPrepaid': 'Denne kode kan ikke indløses her. Brug den, når du vælger en plan.',
        'notEligible': 'Denne kode kan ikke bruges på denne konto.',
        'rateLimited': 'For mange forsøg. Prøv igen senere.',
        'other': 'Noget gik galt. Prøv igen.',
      },
    );
    return '$_temp0';
  }

  @override
  String get playStripeBilledOnWeb => 'Faktureres via omi.me. Opsig her når som helst.';

  @override
  String get playStripeBilledOnWebShort => 'Faktureres via omi.me.';

  @override
  String playStripePlanPaused(String plan) {
    return 'Dit $plan-abonnement er sat på pause.';
  }

  @override
  String get firmwareNewestSupportedForDevice => 'Din enhed kører allerede den nyeste understøttede firmwareversion';

  @override
  String get firmwareSyncRecordingsFirstTitle => 'Synkroniser dine optagelser først';

  @override
  String get firmwareSyncRecordingsFirstMessage =>
      'Nogle optagelser er stadig på din enhed. Lad dem blive færdige med at synkronisere til din telefon, og start derefter opdateringen.';

  @override
  String get deleteFromServerTitle => 'Slet overalt?';

  @override
  String get deleteFromServerMessage =>
      'Denne optagelse er uploadet, men endnu ikke transskriberet. Når du sletter den, slettes kopien på Omis servere også permanent, så den aldrig bliver transskriberet. Dette kan ikke fortrydes.';

  @override
  String get deletedRecordingAlreadyTranscribed => 'Allerede transskriberet. Slet samtalen for at fjerne den.';

  @override
  String get deletedRecordingWillBeProcessed =>
      'Optagelsen bliver stadig behandlet. Du kan slette samtalen, når den vises.';

  @override
  String get deleteRecordingKeepsConversation =>
      'Hvis du sletter her, fjernes kopien fra telefonen. Samtaler for optagelser, der allerede er transskriberet, bevares.';

  @override
  String get batteryRestartToRefresh => 'Genstart Omi for at opdatere værdien';

  @override
  String get transcriptHoldLineHint => 'Tryk og hold på en linje for at navngive den, der taler.';

  @override
  String get experimentalDesign => 'Eksperimentelt design';

  @override
  String get experimentalDesignDescription => 'Prøv det nye design, før det udgives.';

  @override
  String get endConversationShort => 'Afslut';

  @override
  String get storageUploadedTitle => 'Allerede uploadet';

  @override
  String get storageUploadedSubtitle => 'Transskriberet. Du mister intet ved at slette kopien på telefonen.';

  @override
  String get storageFreeUpSpace => 'Frigør plads';

  @override
  String get storageNotUploadedTitle => 'Endnu ikke uploadet';

  @override
  String get storageNotUploadedWarning => 'Hvis du sletter, mister du denne lyd for altid.';

  @override
  String get storageDeleteEverything => 'Slet alt';

  @override
  String storageFreeUpTitle(String duration) {
    return 'Frigør $duration?';
  }

  @override
  String get storageFreeUpMessage =>
      'Fjerner telefonens kopi af lyd, der allerede er transskriberet. Dine samtaler forbliver.';

  @override
  String get storageDeletePendingMessage =>
      'Denne lyd er ikke blevet uploadet, så den kan ikke gendannes. Synkroniseringen sættes på pause, mens den slettes.';

  @override
  String storageDeleteAllTitle(String duration) {
    return 'Slet alle $duration lyd?';
  }

  @override
  String storageDeleteAllMessage(String duration) {
    return 'Omfatter $duration, der ikke er blevet uploadet og ikke kan gendannes. Synkroniseringen sættes på pause, mens den slettes.';
  }

  @override
  String get storageDeleteAllUploadedMessage =>
      'Fjerner alle optagelser, der er gemt på denne telefon. Dine samtaler forbliver.';

  @override
  String get storageClearStopping => 'Stopper synkronisering…';

  @override
  String storageClearDeleting(String progress) {
    return 'Sletter… $progress';
  }

  @override
  String get storageClearVerifying => 'Tjekker, hvad der er tilbage…';

  @override
  String storageClearDone(String duration) {
    return 'Slettede $duration';
  }

  @override
  String storageClearPartial(String deleted, String remaining) {
    return 'Slettede $deleted. $remaining kunne ikke slettes.';
  }

  @override
  String storageClearOmiUnreachable(String duration) {
    return '$duration er stadig på din Omi. Tilslut den, og prøv igen.';
  }

  @override
  String get storageClearFailed => 'Kunne ikke slette. Prøv igen.';

  @override
  String get syncDetailsBeingChecked => 'Sikkerhedskopier af gemte samtaler';

  @override
  String get consentPromisesTitle => 'Dine samtaler forbliver dine';

  @override
  String get consentPromiseEncrypted => 'Krypteret under overførsel og lagring.';

  @override
  String get consentPromiseOpenSource => 'Omi er open source, så alle kan se, hvad appen gør.';

  @override
  String get consentPromiseDeleteAnytime => 'Slet enhver samtale eller alle dine data når som helst.';

  @override
  String get consentPromiseNoTraining => 'Vores AI-partnere træner ikke deres modeller på dine samtaler.';

  @override
  String get permissionPrimingBlocked => 'Dette er slået fra i Indstillinger. Slå det til der for at bruge det.';

  @override
  String get permissionPrimingNotificationsTitle => 'Få dine opfølgninger, så snart de er klar';

  @override
  String get permissionPrimingNotificationsBody =>
      'Omi sender samtaleoversigter, opgavepåmindelser og svar fra dine apps. Du kan ændre dette når som helst i Indstillinger.';

  @override
  String get permissionPrimingNotificationsCta => 'Tillad notifikationer';

  @override
  String get permissionPrimingNotificationsSample => 'Din chat med Sam: 3 opfølgninger, der skal sendes';

  @override
  String get permissionPrimingLocationTitle => 'Husk, hvor tingene skete';

  @override
  String get permissionPrimingLocationBody =>
      'Omi bruger din placering til at notere, hvor samtalerne fandt sted, og til at give lokale svar i chatten (f.eks. vejr og steder i nærheden) med AI og websøgning. Du kan ændre dette når som helst i Indstillinger.';

  @override
  String get permissionPrimingLocationCta => 'Tillad placering';

  @override
  String get permissionPrimingLocationSample => 'Kaffe med Sam · Centrum';

  @override
  String get permissionPrimingBackgroundTitle => 'Hold Omi aktiv i baggrunden';

  @override
  String get pairingHavingTrouble => 'Problemer?';

  @override
  String get pairingHoldCloseTitle => 'Hold Omi tæt på din telefon';

  @override
  String get pairingLookingForOmi => 'Leder efter Omi…';

  @override
  String get pairingConnecting => 'Opretter forbindelse…';

  @override
  String get pairingConnected => 'Forbundet';

  @override
  String get pairingClosedCheckLight => 'Intet lys? Tryk én gang på knappen for at tænde den.';

  @override
  String get pairingClosedCheckCharge => 'Stadig intet lys? Oplad den i et par minutter.';

  @override
  String get pairingClosedCheckNear => 'Hold enheden tæt på telefonen, og prøv igen.';

  @override
  String get pairingPickerClosed => 'Ingen enhed valgt.';

  @override
  String get pairingReadyTitle => 'Din Omi er klar';

  @override
  String get firstMemoryListeningDevice => 'Lytter via din Omi';

  @override
  String get firstMemoryListeningPhone => 'Lytter via din telefon';

  @override
  String get firstMemoryMicrophoneNeeded => 'Omi skal bruge din mikrofon for at kunne høre dig.';

  @override
  String get firstMemoryAllowMicrophone => 'Tillad mikrofon';

  @override
  String get firstMemoryCouldNotStart => 'Omi kunne ikke begynde at lytte. Du kan springe det over indtil videre.';

  @override
  String get firstMemoryFreeTalkTitle => 'Fortæl Omi om din uge';

  @override
  String get firstMemoryFreeTalkDevice => 'Bare tal. Din Omi lytter allerede, så du behøver ikke trykke på noget.';

  @override
  String get firstMemoryFreeTalkPhone => 'Bare tal. Indtil videre lytter Omi via din telefon.';

  @override
  String get firstMemoryFreeTalkHints =>
      'For eksempel: hvad du arbejder på, hvad du laver i fritiden, eller hvem du skal se i denne uge.';

  @override
  String get firstMemoryTranscriptPlaceholder => 'Dine ord vises her, mens du taler.';

  @override
  String get pairingAddDevice => 'Tilføj enhed';

  @override
  String get pairingAddDeviceHint => 'Tænd enheden, og hold den tæt på telefonen. Tryk derefter på Tilføj enhed.';

  @override
  String get pairingLookingForDevice => 'Leder efter din enhed…';

  @override
  String get pairingConnectFailed =>
      'Kunne ikke oprette forbindelse. Tjek, at lyset er rødt, og at enheden er ved siden af din telefon, eller vælg en anden enhed.';

  @override
  String get pairingPickerUnavailable => 'Vi kunne ikke starte forbindelsen. Prøv igen om et øjeblik.';

  @override
  String get pairingSetupFailed => 'Opsætningen blev ikke fuldført. Hold enheden tæt på telefonen, og prøv igen.';

  @override
  String get deviceOnboardingSkipStep => 'Spring dette trin over';

  @override
  String get voiceProfileNotesOnTheWay => 'Dine noter er på vej til Start';

  @override
  String get voiceProfileRecordingInProgress =>
      'Omi optager en samtale lige nu. Åbn den øverst på Hjem, tryk på »Afslut samtale«, og kom så tilbage for at lære Omi din stemme.';

  @override
  String playbackSkipBack(String seconds) {
    return '$seconds sekunder tilbage';
  }

  @override
  String playbackSkipForward(String seconds) {
    return '$seconds sekunder frem';
  }

  @override
  String speakerTalkTime(String duration) {
    return 'Taletid $duration';
  }

  @override
  String speakerClipPlay(String time) {
    return 'Afspil klip ved $time';
  }

  @override
  String get speakerClipStop => 'Stop klip';

  @override
  String playbackSpeedChange(String speed) {
    return 'Skift hastighed til $speed';
  }

  @override
  String get deviceCatchUpFromOmi => 'fra din Omi';

  @override
  String get deviceNotUploading => 'Upload mislykkes';

  @override
  String get deviceSafeOnPhone => 'i sikkerhed på denne telefon';

  @override
  String deviceUploadingQueue(String duration) {
    return 'Uploader $duration';
  }

  @override
  String get onTheWayMovingFromOmi =>
      'Overfører lyd fra din Omi til denne telefon. Samtaler vises, efterhånden som de kommer frem.';

  @override
  String get uploadsNotGoingThrough => 'Uploads går ikke igennem';

  @override
  String uploadsSafeOnPhone(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count optagelser er i sikkerhed på denne telefon. Omi prøver automatisk igen.',
      one: '1 optagelse er i sikkerhed på denne telefon. Omi prøver automatisk igen.',
    );
    return '$_temp0';
  }

  @override
  String get syncDetailsCouldNotUpload => 'Kunne ikke uploade';

  @override
  String get localAudioKeepRecent => 'Seneste 7 dage';

  @override
  String get localAudioKeepAlways => 'Altid';

  @override
  String get localAudioKeepRecentSubtitle => 'Seneste samtaler afspilles med det samme. Op til 2 GB.';

  @override
  String get localAudioKeepAlwaysSubtitle => 'Alle optagelser bliver på denne telefon.';

  @override
  String get syncCardNoNewRecordings => 'Ingen nye optagelser at synkronisere';

  @override
  String get deviceAlsoCatchingUp => 'overføres også fra din Omi';

  @override
  String localAudioKeepDays(int days) {
    return '$days dage';
  }

  @override
  String get localAudioKeepUntilDeleted => 'Indtil du sletter det';

  @override
  String get localAudioKeepCurrentSubtitle => 'Din nuværende indstilling. Vælg en mulighed nedenfor for at ændre den.';

  @override
  String get localAudioKeepRecentConfirmTitle => 'Kun gemme de seneste 7 dage?';

  @override
  String get localAudioKeepRecentConfirmMessage =>
      'Lyd, der er ældre end 7 dage, fjernes fra denne telefon. Dine samtaler bliver, og det samme gør lyd, som Omi opbevarer i skyen.';

  @override
  String get localAudioKeepRecentConfirmAction => 'Fjern ældre lyd';

  @override
  String homeLockedTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count optagelser venter',
      one: '1 optagelse venter',
    );
    return '$_temp0';
  }

  @override
  String get homeLockedSubtitle => 'Gemt sikkert · lås op for at læse';

  @override
  String get homeLockedSubtitleNoPlans => 'Gemt sikkert · behandling sat på pause';

  @override
  String homeOlderNotesTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count ældre noter',
      one: '1 ældre note',
    );
    return '$_temp0';
  }

  @override
  String get homeOlderNotesSubtitle => 'Over 30 dage gammel · ikke slettet';

  @override
  String get olderNotesTitle => 'Ældre end 30 dage';

  @override
  String get olderNotesPlan => 'Gratisplanen viser noter fra de seneste 30 dage. Pro viser de ældre igen.';

  @override
  String get freeHistoryNoticeTitle => 'Ældre noter kræver Pro';

  @override
  String freeHistoryNoticeBody(String date, int days, String page) {
    return 'Fra $date viser gratisplanen noter fra de seneste $days dage. Ældre noter er skjult, ikke slettet. Pro viser dem alle igen. Du kan når som helst eksportere alt i Indstillinger under $page.';
  }

  @override
  String olderNotesSafe(String page) {
    return 'Intet er slettet. Du kan eksportere alt i Indstillinger under $page.';
  }

  @override
  String get homeTakingLonger => 'Tager længere tid end sædvanligt';

  @override
  String get homeFinishingOpensWhenReady => 'Åbner, så snart den er klar';

  @override
  String get activityOnThisPhone => 'På denne telefon';

  @override
  String activityUnlinkedRecordings(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other:
          'Vi kunne ikke afgøre, hvilken konto der lavede $count optagelser på denne telefon. De bliver på telefonen.',
      many:
          'Vi kunne ikke afgøre, hvilken konto der lavede $count optagelser på denne telefon. De bliver på telefonen.',
      few: 'Vi kunne ikke afgøre, hvilken konto der lavede $count optagelser på denne telefon. De bliver på telefonen.',
      one: 'Vi kunne ikke afgøre, hvilken konto der lavede $count optagelse på denne telefon. Den bliver på telefonen.',
    );
    return '$_temp0';
  }

  @override
  String activityOnThisPhoneSummary(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count optagelser, som kun er gemt på denne telefon',
      one: '1 optagelse, som kun er gemt på denne telefon',
    );
    return '$_temp0';
  }

  @override
  String get activityTranscribeAll => 'Transskriber alle';

  @override
  String homeRowCouldNotFinish(String title) {
    return 'Kunne ikke fuldføre ”$title”';
  }

  @override
  String get homeRowCouldNotFinishUntitled => 'En samtale kunne ikke fuldføres';

  @override
  String get homeRecordingCouldNotSend => 'En optagelse kunne ikke sendes';

  @override
  String get cancelCheckMyOmi => 'Tjek min Omi';

  @override
  String get firstMemoryKeepTalking => 'Bliv ved med at tale…';

  @override
  String get firstMemoryGotYourVoice => 'Vi har genkendt din stemme';

  @override
  String paywallTrialPerMonth(String price) {
    return '$price/md.';
  }

  @override
  String paywallTrialSavePercent(int percent) {
    return 'Spar $percent%';
  }

  @override
  String get deviceOnboardingEndConversationSaved => 'Gemt. Ny samtale startet.';

  @override
  String get deviceOnboardingDoubleTapMute => 'Slå lyd fra / til';

  @override
  String get pairingWakeStepPress => 'Tryk på knappen, indtil Omi vibrerer.';

  @override
  String get pairingWakeStepLight =>
      'Se efter et rødt lys, der lyser konstant eller blinker. Rødt betyder, at enheden er tændt og klar til parring. Lyser det allerede rødt? Så er du klar.';

  @override
  String get pairingWakeStepClose => 'Hold den ved siden af din telefon, og tryk derefter på Fortsæt.';

  @override
  String get pairingChooseDifferentDevice => 'Vælg en anden enhed';

  @override
  String get pairingStillConnecting =>
      'Forbinder stadig… Tjek, at lyset er rødt, og at enheden er lige ved siden af din telefon.';

  @override
  String get pairingSwitchingDevice => 'Afslutter denne forbindelse…';

  @override
  String get pairingHelpTitle => 'Hjælp til parring';

  @override
  String get pairingHelpLightTitle => 'Hvad lyset betyder';

  @override
  String get pairingHelpLightRed => 'Rødt: tændt og klar til parring';

  @override
  String get pairingHelpLightBlinking => 'Blinkende rødt: tændt og venter på, at din telefon indstiller dens ur';

  @override
  String get pairingHelpLightBlue => 'Blåt: forbundet til din telefon';

  @override
  String get pairingHelpLightOff => 'Intet lys: slukket, eller batteriet er tomt. Oplad den i et par minutter.';

  @override
  String get pairingHelpPowerTitle => 'Sådan tænder og slukker du';

  @override
  String get pairingHelpTurnOn => 'Tænd: tryk på knappen, indtil Omi vibrerer.';

  @override
  String get pairingHelpTurnOff => 'Sluk: hold knappen nede i 3 sekunder.';

  @override
  String get pairingHelpWaitAfterOff => 'Har du lige slukket den? Vent et par sekunder, før du tænder den igen.';

  @override
  String get pairingHelpStillTitle => 'Forbinder den stadig ikke?';

  @override
  String get pairingHelpKeepClose => 'Hold Omi lige ved siden af din telefon, og slå Bluetooth til.';

  @override
  String get pairingHelpRestart => 'Sluk Omi, og tænd den igen. Prøv derefter igen.';

  @override
  String get pairingHelpOtherDevices => 'Bruger du en anden enhed? Se alle understøttede enheder';

  @override
  String get connectClaudeTitle => 'Tilslut Claude';

  @override
  String get connectClaudeStepCopy => 'Vi kopierer Omis serverlink';

  @override
  String get connectClaudeStepAdd => 'Indsæt det i en brugerdefineret connector';

  @override
  String get connectClaudeStepApprove => 'Tryk på „Tilføj“ og derefter „Tilslut“, og log ind på Omi';

  @override
  String get connectClaudeStepRoutine => 'Kald den Omi, og indsæt det, vi har kopieret';

  @override
  String get connectClaudeStepApi => 'Tryk på API og derefter „Opret“';

  @override
  String get connectClaudeStepToken => 'Kopiér tokenet, kom tilbage, og indsæt det';

  @override
  String get connectClaudePasteEmpty => 'Der er ikke noget at indsætte. Kopiér det først i Claude.';

  @override
  String get connectClaudeTokenMissing => 'Det er ikke tokenet. Kopiér det i Claude, og indsæt det her.';

  @override
  String get connectClaudeRejected => 'Claude accepterede ikke det token. Opret et nyt i Claude, og indsæt det.';

  @override
  String get connectClaudeStepLink => 'Tryk på „Færdig“, kopiér API-linket, kom tilbage, og indsæt det';

  @override
  String get connectClaudeLinkMissing => 'Det er ikke API-linket. Kopiér det i Claude, og indsæt det her.';

  @override
  String get connectClaudeOpen => 'Kopiér link, og åbn Claude';

  @override
  String get disconnectClaude => 'Afbryd forbindelsen til Claude';

  @override
  String get disconnectClaudeQuestion => 'Afbryd forbindelsen til Claude?';

  @override
  String get disconnectClaudeMessage => 'Claude kan ikke længere læse dine Omi-minder, samtaler eller opgaver.';

  @override
  String connectClaudeClientIdHint(String clientId) {
    return 'Hvis Claude beder om et OAuth Client ID, skal du indtaste $clientId og lade klienthemmeligheden stå tom.';
  }

  @override
  String get connectAiPromptGearHint => 'Tilslut ChatGPT, Claude eller dine agenter når som helst under Indstillinger.';

  @override
  String get recapNotifyTitle => 'Din daglige opsummering er klar';

  @override
  String get recapNotifyBody =>
      'Omi opsummerer din dag: højdepunkterne, beslutningerne og opgaverne. Slå notifikationer til, så du får hver opsummering, så snart den er klar.';

  @override
  String get recapNotifyAllow => 'Slå notifikationer til';

  @override
  String get livePreviewLiveTextReason => 'Se dine ord dukke op, mens du taler.';

  @override
  String paywallTrialFirstChargeOn(String date) {
    return 'Starter du i dag, første betaling omkring $date';
  }

  @override
  String get storageDeleteFromPhone => 'Slet fra denne telefon';

  @override
  String get storageDeleteFromOmi => 'Slet fra din Omi';

  @override
  String storageDeletePhoneTitle(String duration) {
    return 'Slet $duration fra denne telefon?';
  }

  @override
  String storageDeleteOmiTitle(String duration) {
    return 'Slet $duration fra din Omi?';
  }

  @override
  String get pairingYourDevices => 'Dine enheder';

  @override
  String get pairingYourDevicesHint => 'Tryk på den enhed, du vil tilslutte.';

  @override
  String get pairingDeviceNearby => 'I nærheden';

  @override
  String get pairingDeviceNotNearby => 'Ikke i nærheden';

  @override
  String get pairingDeviceChecking => 'Kontrollerer…';

  @override
  String get pairingDeviceCurrent => 'Aktuel enhed';

  @override
  String get pairingDeviceCouldNotConnect => 'Kunne ikke tilslutte';

  @override
  String get pairingDeviceOptions => 'Enhedsindstillinger';

  @override
  String get pairingRemoveDevice => 'Fjern fra Omi';

  @override
  String get pairingRemoveDeviceFailed =>
      'Denne enhed kunne ikke fjernes. Prøv igen, eller fjern den under Indstillinger > Omi > Tilbehør.';

  @override
  String get pairingPairNewDevice => 'Par en ny enhed';

  @override
  String get pairingNewDeviceHint =>
      'Har du forbundet den før? Vælg den ovenfor. Til en ny enhed skal du tænde for den og holde den tæt på din telefon.';

  @override
  String get voiceSetupTitle => 'Lær Omi at genkende stemmer';

  @override
  String voiceSetupProgress(int done, int total) {
    return 'Fuldført: $done/$total';
  }

  @override
  String get voiceSetupReadyTitle => 'Stemmegenkendelse er slået til';

  @override
  String voiceSetupReadyCount(int count, int total) {
    return 'Stemmer, Omi genkender: $count/$total';
  }

  @override
  String get voiceSetupOwnVoice => 'Din stemme';

  @override
  String get voiceSetupOwnVoiceDone => 'Omi kender din stemme';

  @override
  String get voiceSetupOwnVoiceTodo => 'Så Omi ikke forveksler dig med en anden';

  @override
  String get voiceSetupCloudAudio => 'Lyd i skyen';

  @override
  String get voiceSetupCloudAudioDone => 'Optagelser gemmes, så Omi kan lære af dem';

  @override
  String get voiceSetupCloudAudioTodo => 'Omi lærer hver stemme fra gemte optagelser';

  @override
  String get voiceSetupRemember => 'Husk stemmer på personer, du navngiver';

  @override
  String get voiceSetupRememberDone => 'Omi gemmer en kort stemmeprøve af hver person, du navngiver';

  @override
  String get voiceSetupRememberTodo => 'Omi gemmer en kort stemmeprøve, når du navngiver en person';

  @override
  String get voiceSetupTurnOn => 'Slå til';

  @override
  String get voiceSetupTeach => 'Lær Omi';

  @override
  String voiceBlockerRememberDetail(String name) {
    return 'Slå det til, så Omi kan genkende $name næste gang.';
  }

  @override
  String get voiceBlockerCloudTitle => 'Lyd i skyen er slået fra';

  @override
  String voiceBlockerCloudDetail(String name) {
    return 'Omi lærer stemmer fra gemte optagelser. Slå lyd i skyen til, så Omi kan genkende $name.';
  }

  @override
  String get voiceNotSaved => 'Stemmen blev ikke gemt';

  @override
  String get personVoiceSection => 'Stemme';

  @override
  String personVoiceRecognized(String name) {
    return 'Omi genkender ${name}s stemme';
  }

  @override
  String personVoiceLearning(String name) {
    return 'Omi lærer ${name}s stemme…';
  }

  @override
  String get personVoiceNoSample => 'Ingen stemmeprøve endnu';

  @override
  String personVoiceNoSampleDetail(String name) {
    return 'Markér $name i en samtale, så gemmer Omi en kort stemmeprøve.';
  }

  @override
  String personVoiceNeedsSeconds(int seconds, String name) {
    return 'Omkring $seconds s mere tydelig tale fra $name er nok.';
  }

  @override
  String confidenceNextVoiceSetup(String name) {
    return 'Omi skal også bruge en stemmeprøve af $name. Færdiggør først stemmeopsætningen under Personer.';
  }

  @override
  String confidenceNextVoiceLabel(String name) {
    return 'Omi skal også bruge en stemmeprøve af $name. Markér personen i en samtale.';
  }

  @override
  String peopleDeletePartial(int deleted, int total) {
    return 'Kunne ikke slette alle: $deleted/$total slettet. Prøv igen for resten.';
  }

  @override
  String get voiceProfileEndToTeach =>
      'Omi optager en samtale lige nu. Afslut den, så gemmer Omi den som normalt og lytter derefter efter din stemme.';

  @override
  String get voiceProfileEndAndTeach => 'Afslut samtale og lær';

  @override
  String get voiceProfileOmiPaused => 'Din Omi er sat på pause. Genoptag optagelse for at lære Omi din stemme.';

  @override
  String get voiceProfileCouldNotResume => 'Optagelsen kunne ikke genoptages. Prøv igen.';

  @override
  String get voiceProfileCouldNotEnd => 'Samtalen kunne ikke afsluttes. Prøv igen.';

  @override
  String get voiceSetupReadyEmpty => 'Nævn en person i en samtale, så lærer Omi stemmen';

  @override
  String get storageOnThisPhone => 'På denne telefon';

  @override
  String get storageOnYourOmi => 'På din Omi';

  @override
  String storageOnPhoneAndOmi(String phone, String device) {
    return 'På denne telefon $phone · På din Omi $device';
  }

  @override
  String storageDeletePendingTitle(String duration) {
    return 'Slet $duration lyd?';
  }

  @override
  String phoneKeptAudioTitle(String duration) {
    return '$duration på din telefon';
  }

  @override
  String get phoneKeptAudioSubtitle =>
      'Omi har gemt dette på din telefon. Din telefon laver transskription af det gratis, mens den oplades.';

  @override
  String get phoneKeptAudioTranscribing => 'Transskriberer på denne telefon…';

  @override
  String get phoneKeptAudioSettingUp => 'Gør transskribering på telefonen klar';

  @override
  String get phoneKeptAudioWaitingForWifi =>
      'Opret forbindelse til Wi-Fi for at konfigurere transskribering på telefonen';

  @override
  String get phoneKeptAudioUnsupported =>
      'Denne telefon kan ikke lave transskription på enheden. Opgrader til Omi Pro for transskription i skyen.';

  @override
  String get processOnPhoneNow => 'Transskribér på denne telefon';

  @override
  String get useThisMonthsMinutes => 'Brug denne måneds minutter';

  @override
  String get phoneKeptUploadStarted => 'Uploader med denne måneds minutter';

  @override
  String cloudHeldAudioTitle(String duration) {
    return '$duration venter';
  }

  @override
  String get heldAudioWaitingTitle => 'Venter på behandling';

  @override
  String get heldAudioWaitingStatus => 'Venter på behandling';

  @override
  String get heldAudioKeptNotice => 'Gemt på din telefon. Vores servere opbevarer den i 60 dage.';

  @override
  String get heldAudioUpgradeToProcess => 'Opgrader for at behandle nu';

  @override
  String get cloudHeldAudioBody => 'Behandl nu bruger denne måneds minutter, med de nyeste optagelser først.';

  @override
  String get cloudHeldAudioProcessing => 'Behandler';

  @override
  String heldProcessStarted(String duration) {
    return 'Behandler $duration';
  }

  @override
  String heldProcessPartial(String processed, String left) {
    return 'Behandler $processed. Denne måneds minutter rakte ikke til $left.';
  }

  @override
  String get heldProcessNoMinutes => 'Ingen minutter tilbage denne måned';

  @override
  String get heldProcessNothingWaiting => 'Intet venter på at blive behandlet';

  @override
  String get onDeviceChargingOnly => 'Download kun under opladning';

  @override
  String get onDeviceModelChoice => 'Model';

  @override
  String get onDeviceModelChoiceBody =>
      'Hver model understøtter forskellige sprog. Kun den model, du bruger, downloades.';

  @override
  String get onDeviceModelAuto => 'Automatisk';

  @override
  String onDeviceModelAutoValue(String model) {
    return 'Automatisk ($model)';
  }

  @override
  String onDeviceModelAutoBody(String model) {
    return 'Vælger modellen til dit transskriptionssprog. Du bruger $model.';
  }

  @override
  String get onDeviceModelParakeetBody =>
      '25 europæiske sprog, herunder engelsk, spansk, fransk, tysk, italiensk, portugisisk, polsk, hollandsk, russisk og ukrainsk.';

  @override
  String get onDeviceModelSenseVoiceBody => 'Kinesisk, kantonesisk, japansk, koreansk og engelsk.';

  @override
  String get onDeviceModelWhisperSmallBody =>
      'Næsten 100 sprog. Brug den, når de andre modeller ikke understøtter dit sprog.';

  @override
  String get onDeviceModelWhisperBaseBody => 'Næsten 100 sprog. Mindre og hurtigere, men mindre præcis.';

  @override
  String get onDeviceModelLowMemory =>
      'Denne telefon har mindre end 6 GB hukommelse og bruger derfor Whisper base i stedet for de større modeller.';

  @override
  String get onDeviceModelSwitchTitle => 'Skift talegenkendelsesmodel?';

  @override
  String onDeviceModelSwitchMessage(String model, String size) {
    return 'Den nuværende model slettes fra denne telefon, og $model ($size) downloades.';
  }

  @override
  String get onDeviceModelSwitch => 'Skift';

  @override
  String get firmwareBatteryNeedsCharger =>
      'Læg Omi på opladeren for at opdatere. Batteriaflæsningen kan være forældet.';

  @override
  String get pairingDeviceStillConnecting => 'Tilslutter stadig · hold den tæt på telefonen';

  @override
  String get pairingDeviceTapToRetry => 'Tryk for at prøve igen';

  @override
  String get pairingStopConnecting => 'Stop tilslutningen';

  @override
  String pairingNotNearbyCount(int count) {
    return 'Ikke i nærheden ($count)';
  }

  @override
  String get recapRecordedTitle => 'Optaget';

  @override
  String get recapRecordedExplainer => 'Tale optaget i dette recaps samtaler.';

  @override
  String get recapScreenTimeTitle => 'Skærmtid';

  @override
  String get recapScreenTimeExplainer => 'Fra Omi til Mac. Pauser over 5 minutter tælles ikke.';

  @override
  String get recapNoMemories => 'Ingen nye minder i dette recap.';

  @override
  String get recapNoTasks => 'Ingen nye opgaver i dette recap.';

  @override
  String get newOwnerOfferTitle => 'Inden du går';

  @override
  String get newOwnerOfferSubtitle => 'Få dit første år med Omi Pro til en engangspris for nye ejere.';

  @override
  String get newOwnerOfferPeriod => 'det første år';

  @override
  String newOwnerOfferThen(String regular) {
    return 'Derefter $regular/år. Opsig når som helst.';
  }

  @override
  String newOwnerOfferEnds(String date) {
    return 'Tilbuddet udløber $date';
  }

  @override
  String get newOwnerOfferCta => 'Få tilbuddet';

  @override
  String newOwnerOfferFinePrint(String price, String regular) {
    return '$price trækkes i dag. Fornyes til $regular/år, medmindre du opsiger under Indstillinger > Plan og forbrug.';
  }

  @override
  String newOwnerOfferRowMinutesMeta(String price, String date) {
    return 'Første år med Pro for $price indtil $date';
  }

  @override
  String get newOwnerOfferLastDayTitle => 'Sidste dag med prisen for nye ejere';

  @override
  String newOwnerOfferLastDayMeta(String price, String date) {
    return 'Tilbuddet på $price for første år med Pro udløber $date';
  }

  @override
  String get connectAgentAdd => 'Tilføj en agent';

  @override
  String get connectAgentAddTitle => 'Tilføj en agent';

  @override
  String get connectAgentAddHint => 'Claude Code, Codex, min assistent…';

  @override
  String get connectAgentAddNameEmpty => 'Indtast et navn til agenten.';

  @override
  String connectAgentAddNameTooLong(int max) {
    return 'Brug $max tegn eller færre.';
  }

  @override
  String get connectAgentAddNameReserved => 'Brug et navn uden ”(Omi app)”.';

  @override
  String connectAgentAddNameTaken(String name) {
    return 'Du har allerede tilsluttet en agent ved navn $name. Åbn den i stedet fra listen.';
  }

  @override
  String get connectAgentKeyCopiedNote =>
      'Nøglen er kopieret. Indsæt den kun i agentens hemmelige boks, og ryd derefter udklipsholderen.';

  @override
  String get connectAgentCopyKeyQuestion => 'Kopiér selve nøglen?';

  @override
  String connectAgentCopyKeyMessage(String name) {
    return 'Alle med denne nøgle kan læse dine Omi-minder og -samtaler, indtil du tilbagekalder den. Indsæt den kun i ${name}s hemmelige boks, aldrig i en chat.';
  }

  @override
  String get connectAgentCopyKey => 'Kopiér nøgle';

  @override
  String get connectAgentKeyWhat => 'Nøgle';

  @override
  String disconnectAgentQuestion(String name) {
    return 'Afbryd forbindelsen til $name?';
  }

  @override
  String get connectMuseStepPrompt => 'Indsæt prompten i Muse';

  @override
  String get connectMuseStepClientId => 'Indtast Omis klient-ID';

  @override
  String get connectMuseStepApprove => 'Åbn linket og log ind på Omi';

  @override
  String get connectMuseCopyClientId => 'Kopiér klient-ID';

  @override
  String get connectMuseClientIdWhat => 'Klient-ID';

  @override
  String get homeAgentCardTitle => 'Forbind de AI-værktøjer, du allerede bruger, til Omi';

  @override
  String get onboardingAiToolsTitle => 'Hvilken AI bruger du?';

  @override
  String get onboardingAiToolsOther => 'Andet';

  @override
  String get moreAgents => 'Flere agenter';

  @override
  String get moreApps => 'Flere apps';

  @override
  String get connectAgentAgents => 'Agenter';

  @override
  String get connectAgentWaitingToConnect => 'Venter på forbindelse';

  @override
  String get connectAgentLinkOnce => 'Linket fungerer én gang og udløber efter 1 time.';

  @override
  String get connectAgentNewLinkShort => 'Nyt link';

  @override
  String get onboardingAiToolsNone => 'Jeg bruger ikke AI-værktøjer';

  @override
  String get onboardingAiToolsPick => 'Vælg ét for at forbinde det til Omi.';

  @override
  String get deviceLinkNotConnected => 'Ikke tilsluttet';

  @override
  String deviceLinkNotConnectedSince(String time) {
    return 'Ikke tilsluttet siden $time';
  }

  @override
  String deviceLinkNotNearby(String device) {
    return '$device er ikke i nærheden';
  }

  @override
  String get deviceLinkNotNearbyHint => 'Bring den tæt på, eller tjek at den er opladet';

  @override
  String get yourDaysTitle => 'Dine dage';

  @override
  String get yourDaysPreviousWeek => 'Forrige uge';

  @override
  String get yourDaysNextWeek => 'Næste uge';

  @override
  String get yourDaysPreviousMonth => 'Forrige måned';

  @override
  String get yourDaysNextMonth => 'Næste måned';

  @override
  String get yourDaysLoadFailed => 'Dine dage kunne ikke indlæses';

  @override
  String get yourDaysCountsPartial => 'Nogle samtaler kan mangle i disse tal';

  @override
  String get yourDaysAskAboutWeek => 'Spørg om denne uge';

  @override
  String get yourDaysTodaySoFar => 'I dag indtil videre';

  @override
  String yourDaysRecapTonight(String time) {
    return 'resumé i aften kl. $time';
  }

  @override
  String get yourDaysNoRecapYet => 'Endnu intet resumé';

  @override
  String get yourDaysWriteRecap => 'Skriv resumé';

  @override
  String get yourDaysWriting => 'Skriver…';

  @override
  String get yourDaysNothingRecorded => 'Intet optaget';

  @override
  String get yourDaysLight => 'Lidt';

  @override
  String get yourDaysBusy => 'Meget';

  @override
  String yourDaysDayCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count dage',
      one: '1 dag',
    );
    return '$_temp0';
  }

  @override
  String get yourDaysSummarize => 'Opsummer disse dage';

  @override
  String get yourDaysAsk => 'Spørg om dem';

  @override
  String get yourDaysSeeConversations => 'Se samtaler';

  @override
  String yourDaysSummarizePrompt(String range) {
    return 'Opsummer mine dage ($range): hvad der skete, hvilke beslutninger jeg traf, og hvad der stadig er uafklaret.';
  }

  @override
  String get activityLogTitle => 'Aktivitetslog';

  @override
  String get activityLogChangesTitle => 'Ændringer fra Omi';

  @override
  String get activityLogHistoryTitle => 'Behandlingshistorik';

  @override
  String get activityLogHistoryEmpty => 'Intet at vise';

  @override
  String get activityLogAllChanges => 'Alle ændringer';

  @override
  String activityLogTidiedPeople(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Ryddede op i $count personer',
      one: 'Ryddede op i 1 person',
    );
    return '$_temp0';
  }

  @override
  String activityLogChangedMemories(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Opdaterede $count minder',
      one: 'Opdaterede 1 minde',
    );
    return '$_temp0';
  }

  @override
  String activityLogChangedTasks(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Opdaterede $count opgaver',
      one: 'Opdaterede 1 opgave',
    );
    return '$_temp0';
  }

  @override
  String activityLogFixedTerms(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Rettede $count stavninger',
      one: 'Rettede 1 stavning',
    );
    return '$_temp0';
  }

  @override
  String activityLogChangedConversations(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Opdaterede $count samtaler',
      one: 'Opdaterede 1 samtale',
    );
    return '$_temp0';
  }

  @override
  String activityLogMadeChanges(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Foretog $count ændringer',
      one: 'Foretog 1 ændring',
    );
    return '$_temp0';
  }

  @override
  String dayPageRecordingAt(String time) {
    return 'Optagelse · $time';
  }

  @override
  String dayPageDreamPeople(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Dream ryddede op i $count personer',
      one: 'Dream ryddede op i 1 person',
    );
    return '$_temp0';
  }

  @override
  String dayPageDreamChanges(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Dream foretog $count ændringer',
      one: 'Dream foretog 1 ændring',
    );
    return '$_temp0';
  }

  @override
  String phoneOnlyCardTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count optagelser kun på denne telefon',
      one: '1 optagelse kun på denne telefon',
    );
    return '$_temp0';
  }

  @override
  String phoneOnlySendBefore(String date) {
    return 'Send inden $date';
  }

  @override
  String get phoneOnlyTapToTryAgain => 'Tryk for at prøve igen';

  @override
  String get phoneOnlyRecordingPaused => 'Optagelse sat på pause';

  @override
  String get phoneOnlySheetTitle => 'Kun på denne telefon';

  @override
  String get phoneOnlySheetBody => 'Omi kan transskribere lyd, der er op til 60 dage gammel.';

  @override
  String phoneOnlyDaysLeft(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count dage tilbage',
      one: '1 dag tilbage',
      zero: 'Sidste dag',
    );
    return '$_temp0';
  }

  @override
  String get phoneOnlyTranscribeAll => 'Transskribér alle';

  @override
  String get phoneOnlyTranscribeBoth => 'Transskribér begge';

  @override
  String get phoneOnlyRemindLater => 'Mind mig om det om 3 dage';

  @override
  String get phoneOnlySaveAudio => 'Gem lyd';

  @override
  String get phoneOnlySaveAll => 'Gem alle';

  @override
  String get phoneOnlySaveFailed => 'Kunne ikke gemme lyden.';

  @override
  String get phoneOnlyTooOld => 'For gammel til at transskribere';

  @override
  String get yourDaysAskWeekDraft => 'Opsummér denne uge';

  @override
  String get yourDaysAskDaysDraft => 'Opsummér disse dage';

  @override
  String activityLogMoreChanges(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '+$count mere',
      one: '+1 mere',
    );
    return '$_temp0';
  }

  @override
  String get connectAgentIntroTitle => 'Forbind Omi med dine AI-agenter';

  @override
  String get onboardingAiToolsMemoryTitle => 'Giv din AI en hukommelse';

  @override
  String get onboardingAgentExample1 => 'Priya vil have Halvorsen-fakturaen senest torsdag. Skal jeg lave et udkast?';

  @override
  String get onboardingAgentExample2 => 'Marcus vil tale om priser tirsdag kl. 10. Skal jeg sende en invitation?';

  @override
  String get onboardingAgentExample3 => 'Dana siger, at fornyelsen kræver bedre onboarding. Skal jeg skrive et svar?';

  @override
  String get onboardingAgentExample4 => 'Lena siger, at teamturen er flyttet til Asheville. Skal jeg ombooke hotellet?';

  @override
  String get onboardingAgentExample5 => 'Joon skal bruge sikkerhedsskemaet før opkaldet med Acme. Skal jeg gå i gang?';

  @override
  String get onboardingAgentExample6 => 'Ines: Bestyrelsen vil se kundefrafald, ikke omsætning. Lav en ny opgørelse?';

  @override
  String get onboardingAgentExample7 =>
      'Tom flyttede jeres 1:1 til onsdag og bad om et udkast til udviklingsplanen først.';

  @override
  String get onboardingAgentExample8 => 'Kenji vil have fem kandidater tilbage senest den 14. Skal jeg vælge dem?';

  @override
  String get onboardingAgentExample9 => 'Du lovede Ben svar om pilotprisen efter opkaldet. Skal jeg lave et udkast?';

  @override
  String get onboardingAgentExample10 => 'Rosas team skal have migrationsplanen på skrift før mandagens gennemgang.';

  @override
  String get onboardingAgentExample11 => 'Mia har fødselsdag lørdag og nævnte en blå jakke. Skal jeg finde den?';

  @override
  String get onboardingAgentExample12 =>
      'Bedstemor fylder 90 i juni. Skal jeg minde dig om at ringe til hende den uge?';

  @override
  String get onboardingAgentExample13 => 'Jonah ønsker sig det røde robotbyggesæt. Skal jeg finde et til fødselsdagen?';

  @override
  String get onboardingAgentExample14 => 'Keiko giver koncert torsdag kl. 18. Skal jeg flytte dit opkald kl. 18?';

  @override
  String get onboardingAgentExample15 => 'Ravis søster kommer på fredag. Vil du have idéer til aftensmad for fire?';

  @override
  String get onboardingAgentExample16 => 'I har årsdag den 14., og du sagde, at Maren ønsker sig en pladespiller.';

  @override
  String get onboardingAgentExample17 => 'Hana bad om din opskrift på surdej. Skal jeg sende den?';

  @override
  String get onboardingAgentExample18 => 'Din mor fylder 60 i april. Skal jeg begynde at planlægge en tur til Kyoto?';

  @override
  String get onboardingAgentExample19 => 'Du lovede Noor billederne fra eid. Skal jeg dele dem nu?';

  @override
  String get onboardingAgentExample20 =>
      'Dev lander fredag kl. 9.40, og du vil hente ham. Skal jeg sætte det i kalenderen?';

  @override
  String get onboardingAgentExample21 => 'VVS’eren kommer tirsdag mellem 8 og 12. Skal jeg reservere formiddagen?';

  @override
  String get onboardingAgentExample22 =>
      'Bremserne koster 640 \$ og skal skiftes inden marts. Skal jeg minde dig om det?';

  @override
  String get onboardingAgentExample23 => 'Frk. Okafor siger, at turblanketten skal afleveres mandag. En påmindelse?';

  @override
  String get onboardingAgentExample24 =>
      'Udlejer hæver lejen til 1.850 \$ fra 1. feb. Skal jeg tjekke datoen for varslet?';

  @override
  String get onboardingAgentExample25 => 'Du er løbet tør for æg og havremælk. Skal jeg sætte begge dele på listen?';

  @override
  String get onboardingAgentExample26 => 'Du fik at vide, at passet udløber i maj. Skal jeg starte fornyelsen?';

  @override
  String get onboardingAgentExample27 =>
      'Klaverundervisningen flyttes til torsdage kl. 16.15. Skal jeg ændre Mayas afhentningstider?';

  @override
  String get onboardingAgentExample28 => 'Biscuit skal vaccineres 3. marts, siger dyrlægen. Skal jeg bestille tid?';

  @override
  String get onboardingAgentExample29 =>
      'Tilladelseskontoret lukker kl. 16 om fredagen. Tage af sted torsdag i stedet?';

  @override
  String get onboardingAgentExample30 => 'Din revisor vil have bilagene senest 31. januar. Skal jeg oprette en mappe?';

  @override
  String get onboardingAgentExample31 => 'Du nævnte, at du vil lære portugisisk. Hvad med 10 minutter om dagen?';

  @override
  String get onboardingAgentExample32 => 'Du sagde, at ramenstedet på 5th var byens bedste. Jeg har gemt det.';

  @override
  String get onboardingAgentExample33 => 'Du har nævnt maraton tre gange i denne uge. Vil du have en træningsplan?';

  @override
  String get onboardingAgentExample34 => 'Tre har anbefalet den samme Kyoto-bog. Den er på din læseliste.';

  @override
  String get onboardingAgentExample35 => 'Du ville ringe tilbage til din far. Skal jeg sætte 20 minutter af på søndag?';

  @override
  String get onboardingAgentExample36 => 'Jeg gemte din idé fra gåturen hjem: et lille bibliotek i foyeren.';

  @override
  String get onboardingAgentExample37 => 'Du vil spørge Maya om jobbet på torsdag. Skal jeg lave nogle noter til dig?';

  @override
  String get onboardingAgentExample38 => 'Tre hovedpointer fra forelæsningen og dit spørgsmål. Vil du have resuméet?';

  @override
  String get onboardingAgentExample39 => 'Ved middagen sagde du Lissabon i 2019, ikke 2018. Skal jeg tjekke det?';

  @override
  String get onboardingAgentExample40 => 'På gåturen lovede du Jen opskriften. Skal jeg sende den nu?';

  @override
  String get onboardingAgentExample41 => 'Din datter spurgte tre gange om månen. Vil du have et svar i børnehøjde?';

  @override
  String get onboardingAgentExample42 => 'Du kaldte håndværkeren »ham med varevognen«. Vil du have hans nummer?';

  @override
  String get onboardingAgentExample43 => 'På gangen sagde du »vi ser på budgettet igen torsdag«. Sæt det i kalenderen?';

  @override
  String get onboardingAgentExample44 => 'Løber du stadig 5 km på lørdag? Skal jeg minde dig om det kl. 6.30?';

  @override
  String get onboardingAgentExample45 => 'Du sagde til Ana, at Berlin-turen er aflyst. Skal jeg frigive hotelværelset?';

  @override
  String get onboardingAgentExample46 => 'Thai-stedet lukker kl. 22, sagde du. Klokken er 21.40. Skal jeg ringe først?';

  @override
  String get onboardingAgentExample47 => 'Du sagde, at basilikummen visner. Skal jeg minde dig om at vande den?';

  @override
  String get homeListeningHintMessage => 'Tal som du plejer. Et resumé vises et par minutter efter, du er færdig.';

  @override
  String get homeSampleConversationTitle => 'Din første dag med Omi';

  @override
  String get homeSampleConversationLabel => 'Eksempel';

  @override
  String get homeSampleConversationSummary =>
      'Tandlægen skal flytte din tandrensning torsdag. De tilbød fredag kl. 10 og holder tiden, hvis du ringer tilbage inden onsdag.';

  @override
  String get homeSampleConversationTask => 'Ring til tandlægen inden onsdag og bekræft fredag kl. 10';

  @override
  String get homeSampleConversationLine1 =>
      'Hej, det er fra tandlægen. Vi bliver nødt til at flytte din tandrensning torsdag.';

  @override
  String get homeSampleConversationLine2 => 'Fredag kunne passe. Jeg tjekker og ringer tilbage.';

  @override
  String get homeSampleConversationLine3 => 'Fint. Fredag kl. 10 er ledig. Ring inden onsdag, så holder vi den.';

  @override
  String phoneOnlySavePreparing(int done, int total) {
    final intl.NumberFormat doneNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String doneString = doneNumberFormat.format(done);
    final intl.NumberFormat totalNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String totalString = totalNumberFormat.format(total);

    return 'Forbereder $doneString af $totalString';
  }

  @override
  String phoneOnlySavePartial(int saved, int total, int failed) {
    final intl.NumberFormat savedNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String savedString = savedNumberFormat.format(saved);
    final intl.NumberFormat totalNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String totalString = totalNumberFormat.format(total);
    final intl.NumberFormat failedNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String failedString = failedNumberFormat.format(failed);

    return 'Gemte $savedString af $totalString filer. $failedString kunne ikke læses.';
  }

  @override
  String phoneOnlySaveNoSpace(int gigabytes) {
    final intl.NumberFormat gigabytesNumberFormat = intl.NumberFormat.decimalPattern(localeName);
    final String gigabytesString = gigabytesNumberFormat.format(gigabytes);

    return 'Ikke nok ledig plads. Det kræver ca. $gigabytesString GB ledig plads at gemme denne lyd.';
  }

  @override
  String phoneOnlySaveUnmatchedTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count optagelser kan ikke knyttes til din konto',
      one: '1 optagelse kan ikke knyttes til din konto',
    );
    return '$_temp0';
  }

  @override
  String phoneOnlySaveUnmatchedMessage(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'De kan stamme fra en anden konto, der er brugt på denne telefon.',
      one: 'Den kan stamme fra en anden konto, der er brugt på denne telefon.',
    );
    return '$_temp0';
  }

  @override
  String get phoneOnlyDownloadAll => 'Download alle';

  @override
  String get captureCheckSttKey => 'Tjek API-nøgle';

  @override
  String get captureSttAudioRefused => 'Noget lyd er ikke transskriberet';

  @override
  String get capturePhoneWarm => 'Telefon varm, holder pause';

  @override
  String cancelOfferMoreDaysBody(int days, String date) {
    return 'Få $days dage mere gratis. Din prøveperiode varer nu til $date.';
  }

  @override
  String cancelOfferMoreDaysAccept(int days) {
    return 'Få $days dage mere gratis';
  }

  @override
  String cancelOfferMoreDaysApplied(String date) {
    return 'Færdig. Din gratis prøveperiode varer nu til $date.';
  }

  @override
  String cancelOfferPerMonthFirstYear(String price) {
    return '$price/md. det første år';
  }

  @override
  String cancelOfferPerMonthNextYear(String price) {
    return '$price/md. det næste år';
  }

  @override
  String cancelOfferBilledYearly(String amount, String date, String renewal) {
    return 'Faktureres årligt: $amount den $date, derefter $renewal om året. Der trækkes intet i dag.';
  }

  @override
  String cancelOfferSwitchToYearly(String amount, String date, String renewal) {
    return 'Din plan skifter til årlig. Faktureres årligt: $amount den $date, derefter $renewal om året. Der trækkes intet i dag.';
  }

  @override
  String cancelOfferStayPerMonth(String price) {
    return 'Bliv for $price/md.';
  }

  @override
  String cancelOfferBilledApplied(String amount, String date) {
    return 'Færdig. Du bliver opkrævet $amount den $date.';
  }

  @override
  String cancelOfferConfirmTitle(String amount, String date) {
    return '$amount opkræves den $date';
  }

  @override
  String cancelOfferConfirmBody(String price, String renewal) {
    return 'Det svarer til $price/md. i et år, derefter $renewal om året. Der trækkes intet i dag.';
  }

  @override
  String cancelOfferConfirmSwitchBody(String price, String renewal) {
    return 'Din plan skifter til årlig. Det svarer til $price/md. i et år, derefter $renewal om året. Der trækkes intet i dag.';
  }

  @override
  String get cancelOfferConfirmKeep => 'Behold min plan';

  @override
  String get cancelTrialTitle30 => 'Få 30 dage gratis';

  @override
  String get cancelTrialTitle45 => 'Få 15 dage mere gratis';

  @override
  String get cancelTrialSub30 => 'En uge går hurtigt. Vi giver hele måneden.';

  @override
  String get cancelTrialSub45 => 'Ikke sikker endnu? Tag dig god tid, vi giver.';

  @override
  String get cancelTrialBadge => 'Engangstilbud';

  @override
  String get cancelTrialWas7 => '7 dage';

  @override
  String get cancelTrialWas30 => '30 dage';

  @override
  String get cancelTrialFree30 => '30 dage\ngratis';

  @override
  String get cancelTrialFree45 => '45 dage\ngratis';

  @override
  String get cancelTrialUnit => 'med Omi Pro';

  @override
  String get cancelTrialToday => '\$0 i dag';

  @override
  String get cancelTrialTodayBody => 'Alt i Pro forbliver låst op.';

  @override
  String get cancelTrialReminder => 'Ingen overraskelser';

  @override
  String get cancelTrialReminderBody => 'Vi minder dig om det 3 dage før, det slutter.';

  @override
  String cancelTrialTermsYear(String date, String price) {
    return 'Gratis indtil $date, derefter $price om året. Annuller når som helst inden da.';
  }

  @override
  String cancelTrialTermsMonth(String date, String price) {
    return 'Gratis indtil $date, derefter $price om måneden. Annuller når som helst inden da.';
  }

  @override
  String get cancelTrialAccept30 => 'Få 30 gratis dage';

  @override
  String get cancelTrialAccept45 => 'Få 15 gratis dage mere';

  @override
  String cancelPaidTitleMonth(String price) {
    return 'Din næste måned for $price';
  }

  @override
  String get cancelPaidTitleYear => 'Vi betaler halvdelen af dit næste år';

  @override
  String get cancelPaidSubtitle => 'Fortsæt med Omi Pro, og behold alt, hvad du har.';

  @override
  String cancelPaidAcceptMonth(String price) {
    return 'Få en måned for $price';
  }

  @override
  String get cancelPaidAcceptYear => 'Få 6 måneder gratis';

  @override
  String get cancelPaidFreeYear => '6 måneder\ngratis';

  @override
  String get cancelPaidUnitYear => 'i dit næste abonnementsår';

  @override
  String get cancelPaidUnitMonth => 'for en hel måned med Omi Pro';

  @override
  String cancelPaidTodayYear(String date) {
    return 'Du har betalt frem til $date.';
  }

  @override
  String cancelPaidTodayMonth(String price, String date) {
    return 'Din måned til $price starter $date.';
  }

  @override
  String get cancelPaidFact => 'Du har stadig adgang til alt';

  @override
  String get cancelPaidFactBody => 'Behold alle funktioner i Omi Pro.';

  @override
  String cancelPaidTermsMonth(String price, String date, String renewal, String renewalDate) {
    return '$price den $date, derefter $renewal om måneden fra $renewalDate. Opsig når som helst.';
  }

  @override
  String cancelPaidTermsYear(String price, String date, String renewal, String renewalDate) {
    return '$price for året den $date, derefter $renewal om året fra $renewalDate. Opsig når som helst.';
  }

  @override
  String get deviceCalendarTitle => 'Enhedskalender';

  @override
  String get deviceCalendarConnectBody => 'Synkroniser kalendere fra denne enhed til mødenoter og chat.';

  @override
  String get deviceCalendarAccessOff => 'Kalenderadgang er slået fra. Slå den til i Indstillinger.';

  @override
  String get deviceCalendarNoCalendars => 'Ingen kalendere på denne enhed.';

  @override
  String get deviceCalendarOnThisDevice => 'På denne enhed';

  @override
  String get deviceCalendarSynced => 'Kalenderen er synkroniseret';

  @override
  String get paywallTrialMonthlyNoTrial => 'Ingen gratis prøveperiode';

  @override
  String paywallTrialChargedToday(String price) {
    return '$price, trækkes i dag';
  }

  @override
  String get paywallPlanHeadline => 'Det får du med Omi Pro.';

  @override
  String get syncWaitingAutoRetry =>
      'Din lyd er gemt på denne telefon. Omi fortsætter med at forsøge at uploade den automatisk.';

  @override
  String get syncBackupChecking => 'Omi tjekker, om serveren har modtaget al den lyd, der blev optaget live.';

  @override
  String syncDeleteWholeRecording(int count) {
    return 'Dette sletter alle $count lydfiler i denne optagelse.';
  }

  @override
  String syncPhonePending(String duration) {
    return '$duration på denne telefon uden bekræftet transskription';
  }

  @override
  String get syncReviewRecordings => 'Gennemgå optagelser';

  @override
  String syncPhoneReviewBody(String duration) {
    return 'Send $duration af optagelserne fra denne telefon til Omi til transskription? Dette bruger minutter i skyen.';
  }

  @override
  String get syncSendToCloud => 'Send til skyen';

  @override
  String get syncKeepOnPhone => 'Behold på telefonen';

  @override
  String get syncPhoneReviewFailed =>
      'Disse optagelser er ikke tilgængelige til transskription i skyen lige nu. Prøv venligst igen senere.';

  @override
  String get checkingRecording => 'Kontrollerer optagelse…';

  @override
  String get noFailedRecordings => 'Ingen mislykkede optagelser';

  @override
  String get reprocessShort => 'Genbehandl';

  @override
  String chatSourcesCount(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count kilder',
      one: '1 kilde',
    );
    return '$_temp0';
  }

  @override
  String get taskProjects => 'Projekter';

  @override
  String get taskProjectUnknown => 'Projektet er ikke tilgængeligt';

  @override
  String get taskProjectNew => 'Nyt projekt';

  @override
  String get taskProjectRename => 'Omdøb projekt';

  @override
  String get taskProjectArchive => 'Arkivér projekt';

  @override
  String get taskProjectRestore => 'Gendan projekt';

  @override
  String get taskProjectAnchor => 'Vælg en ikke-tildelt opgave for at starte dette projekt.';

  @override
  String get taskProjectName => 'Projektnavn';

  @override
  String get taskProjectMove => 'Flyt til projekt';

  @override
  String get taskProjectError => 'Projektet kunne ikke opdateres. Prøv igen.';

  @override
  String get taskProjectLoadError => 'Projekterne kunne ikke indlæses.';

  @override
  String get taskProjectPartial =>
      'Nogle opgaver kunne ikke flyttes. Kontrollér, at projektet og opgaverne har det samme mål.';

  @override
  String get taskProjectArchived => 'Arkiveret';

  @override
  String get taskProjectMismatch => 'Vælg et åbent projekt med det samme mål.';

  @override
  String taskProjectAuto(String name) {
    return 'Føjet til $name';
  }

  @override
  String get taskProjectCreateFailed =>
      'Det nye projekt kunne ikke oprettes. Opgaven har muligvis allerede et projekt.';

  @override
  String get projectCreateAction => 'Opret projekt';

  @override
  String get projectFirstTask => 'Første opgave';

  @override
  String get projectChooseTask => 'Vælg en eksisterende opgave';

  @override
  String get projectNoProjects => 'Ingen projekter endnu';

  @override
  String get projectEmptyHint => 'Gruppér relaterede opgaver i et projekt, så de holdes samlet.';

  @override
  String get projectAlreadyExists => 'Der findes allerede et projekt med dette navn.';

  @override
  String get projectArchivedHint => 'Gendan dette projekt, før du tilføjer opgaver.';

  @override
  String get projectSavedTaskRetry => 'Opgaven er gemt. Prøv igen for at fuldføre oprettelsen af projektet.';

  @override
  String get projectUseTask => 'Brug denne opgave';

  @override
  String get projectChooseTitle => 'Vælg en opgave';

  @override
  String get projectCreatedFeedback => 'Projektet er oprettet';

  @override
  String get taskProjectPickerTitle => 'Projekt';

  @override
  String get syncDetailsWaitingToUpload => 'Venter på at uploade';

  @override
  String get syncDetailsOnDeviceOnly => 'Kun på enheden';

  @override
  String get dreamReportExplainer =>
      'Dream rydder op i din konto i baggrunden. Den retter stavefejl og navne, der er hørt forkert, i dine samtaler, fletter dubletter sammen og omsætter det, du taler om, til minder og foreslåede opgaver.';

  @override
  String get dreamReportPassExplainer =>
      'Hver kørsel er et gennemløb: ét tjek af, hvad der har ændret sig på din konto siden sidste gennemløb. Du kan fortryde enhver ændring, som Dream foretager, under Seneste ændringer.';

  @override
  String get googleTasksDueDateOnly =>
      'Dine opgaver synkroniseres til din Google Tasks-konto. Google Tasks gemmer kun forfaldsdatoen, ikke tidspunktet, så varsler Omis egne påmindelser dig stadig på det tidspunkt, du har angivet.';

  @override
  String get phoneRecordingsPickerTitle => 'Optagelser på enheden';

  @override
  String get phoneRecordingsPickerHint =>
      'Vælg hvilke optagelser, der skal transskriberes i skyen. Der sendes intet, før du bekræfter.';

  @override
  String get phoneRecordingsSearch => 'Søg efter dag eller klokkeslæt';

  @override
  String get phoneRecordingFromOmi => 'Fra Omi';

  @override
  String phoneRecordingsSelected(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: '$count optagelser valgt',
      one: '1 optagelse valgt',
    );
    return '$_temp0';
  }

  @override
  String phoneRecordingsSendDuration(String duration) {
    return 'Send $duration til skyen';
  }

  @override
  String phoneRecordingsSendTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Send $count optagelser til skyen?',
      one: 'Send 1 optagelse til skyen?',
    );
    return '$_temp0';
  }

  @override
  String get storageSavedBackupsTitle => 'Gemte sikkerhedskopier af samtaler';

  @override
  String get storageSavedBackupsSubtitle =>
      'Dine samtaler er allerede gemt. Sletning af disse kopier på telefonen frigør plads, men korte huller, som transskription på enheden missede, kan ikke gendannes.';

  @override
  String get storageDeleteBackups => 'Slet sikkerhedskopier fra denne telefon';

  @override
  String storageDeleteBackupsTitle(String duration) {
    return 'Slet $duration sikkerhedskopier af samtaler?';
  }

  @override
  String get storageDeleteBackupsMessage =>
      'Dine gemte samtaler forsvinder ikke. Korte huller, som transskription på enheden missede, kan ikke gendannes fra disse kopier bagefter. Synkroniseringen sættes på pause, mens de slettes.';

  @override
  String storageDeleteAllBackupsNote(String duration) {
    return 'Sletter også $duration sikkerhedskopier af gemte samtaler. Korte huller, som transskription på enheden missede, kan ikke gendannes bagefter.';
  }

  @override
  String get diagnosticsHistoryUnavailable => 'Forbindelseshistorik er ikke tilgængelig';

  @override
  String get beeAudioKeyTitle => 'Bee-lydnøgle';

  @override
  String get beeAudioKeyIntro =>
      'Bee-firmware 0.6.1 og nyere krypterer lyd. Omi dekrypterer den på denne telefon med dit armbånds nøgle. Et armbånd, der allerede har en nøgle, accepterer ikke en ny, så Omi skal bruge den nøgle, armbåndet allerede bruger. Hent den med dit Bee-login, eller indsæt den, hvis du har den. En nøgle skal kun hentes én gang og genbruges derefter.';

  @override
  String get beeAudioKeyStoredNone => 'Ingen nøgle gemt for dette armbånd';

  @override
  String get beeAudioKeyStoredToken => 'Gemt: fuldt Bee-nøgletoken';

  @override
  String get beeAudioKeyStoredBareKey => 'Gemt: 16-byte lydnøgle';

  @override
  String beeAudioKeyLastConnection(String status) {
    return 'Seneste forbindelse: $status';
  }

  @override
  String get beeAudioKeyFetchTitle => 'Hent nøglen med dit Bee-login';

  @override
  String get beeAudioKeyFetchBody =>
      'Omi sender de samme forespørgsler som Bee-appen. Indsæt dit sessionstoken (x-bee-token-headeren fra en forespørgsel i Bee-appen) og din gendannelsesfrase, eller værdierne x-bee-proof og x-bee-secret fra samme forespørgsel. De sendes kun til Bees servere og gemmes ikke. Kun den hentede nøgle gemmes, i telefonens sikre lager.';

  @override
  String get beeAudioKeyConnectFirst => 'Forbind først armbåndet, så Omi kan læse dets enheds-id.';

  @override
  String get beeAudioKeySessionTokenLabel => 'Sessionstoken (x-bee-token)';

  @override
  String get beeAudioKeyPassphraseLabel => 'Gendannelsesfrase';

  @override
  String get beeAudioKeyOrProofSecret => 'Eller i stedet for gendannelsesfrasen:';

  @override
  String get beeAudioKeyProofLabel => 'Bevis (x-bee-proof)';

  @override
  String get beeAudioKeySecretLabel => 'Hemmelighed (x-bee-secret)';

  @override
  String get beeAudioKeyFetchButton => 'Hent nøgle';

  @override
  String get beeAudioKeyFetching => 'Henter...';

  @override
  String get beeAudioKeyPasteTitle => 'Indsæt en nøgle, du allerede har';

  @override
  String get beeAudioKeyPasteBody =>
      'Indsæt den 16-byte lydnøgle eller det fulde 108-byte Bee-nøgletoken som hex eller base64. En hel nøgleinstallationsramme virker også, det indledende 18 C0 fjernes automatisk.';

  @override
  String get beeAudioKeyPasteLabel => 'Nøgle eller nøgletoken';

  @override
  String get beeAudioKeyInvalid => 'Forventede en 16-byte nøgle eller et 108-byte Bee-nøgletoken som hex eller base64.';

  @override
  String get beeAudioKeyWrongBracelet => 'Dette nøgletoken er udstedt til et andet armbånd.';

  @override
  String get beeAudioKeySave => 'Gem nøgle';

  @override
  String get beeAudioKeyReplace => 'Erstat nøgle';

  @override
  String get beeAudioKeyCopy => 'Kopiér nøgle';

  @override
  String get beeAudioKeyRemove => 'Fjern nøgle';

  @override
  String get beeAudioKeyRemoveTitle => 'Fjern Bee-lydnøglen?';

  @override
  String get beeAudioKeyRemoveBody =>
      'Omi kan ikke dekryptere lyd fra dette armbånd, før du tilføjer nøglen igen. Nøglen på armbåndet ændres ikke. Kopiér nøglen først, hvis du vil beholde den.';

  @override
  String get beeAudioKeySaved => 'Nøglen er gemt. Afbryd og forbind armbåndet igen for at bruge den.';

  @override
  String get beeAudioKeyCopied => 'Nøglen er kopieret. Opbevar den et privat sted.';

  @override
  String get beeAudioKeySaveFailed => 'Nøglen kunne ikke gemmes.';

  @override
  String get beeAudioKeyFetchFailed => 'Nøglen kunne ikke hentes. Prøv igen.';

  @override
  String get beeFetchSessionRejected => 'Bee accepterede ikke sessionstokenet. Kopiér et nyt, og prøv igen.';

  @override
  String get beeFetchRecoveryNotFound => 'Bee returnerede ingen gendannelsesnøgle for denne konto.';

  @override
  String get beeFetchWrongPassphrase => 'Gendannelsesfrasen passede ikke. Tjek ordene, og prøv igen.';

  @override
  String get beeFetchCredentialsRejected => 'Bee accepterede ikke beviset og hemmeligheden.';

  @override
  String get beeFetchUnreadableResponse => 'Bees svar indeholdt intet nøgletoken til dette armbånd.';

  @override
  String get beeFetchNetwork => 'Kunne ikke nå Bees servere. Tjek din forbindelse, og prøv igen.';

  @override
  String get beeFetchServerError => 'Bees server returnerede en fejl. Prøv igen senere.';

  @override
  String get beeEncryptionReady => 'Krypteret lyd virker.';

  @override
  String get beeEncryptionAwaitingAudio => 'Nøglen er indstillet. Venter på lyd fra armbåndet for at bekræfte den.';

  @override
  String get beeEncryptionOpus => 'Armbåndet sender Opus-lyd, som Omi endnu ikke afkoder fra Bee.';

  @override
  String get beeEncryptionNoSecureIds => 'Armbåndet svarede ikke på anmodningen om sikkert id.';

  @override
  String get beeEncryptionSealedNoKey => 'Armbåndet har allerede en nøgle. Hent eller indsæt den her, og forbind igen.';

  @override
  String get beeEncryptionNeedsFullToken =>
      'Armbåndet har endnu ingen nøgle og skal bruge det fulde 108-byte Bee-nøgletoken. Hent det med dit Bee-login.';

  @override
  String get beeEncryptionInstallNoReply => 'Armbåndet svarede ikke på nøgleinstallationen.';

  @override
  String get beeEncryptionInstallRejected => 'Armbåndet afviste nøgletokenet.';

  @override
  String get beeEncryptionNoSessionNonce => 'Armbåndet sendte ingen sessions-nonce.';

  @override
  String get beeEncryptionKeyDoesNotDecrypt =>
      'Lyden kommer frem, men kan ikke dekrypteres. Den gemte nøgle tilhører sandsynligvis ikke dette armbånd.';

  @override
  String get beeEncryptionSetupFailed => 'Opsætning af krypteret lyd mislykkedes. Forbind igen for at prøve igen.';

  @override
  String beeFirmwareNeedsKey(String name, String version) {
    return 'Din $name kører firmware v$version, som krypterer lyden.\n\nOmi kan afkode den, når den har armbåndets lydnøgle: Åbn Enhedsindstillinger, tryk på Bee-lydnøgle, hent nøglen med dit Bee-login eller indsæt en, du allerede har, og forbind igen.\n\nIndtil der er tilføjet en nøgle, virker lydoptagelse ikke med denne firmware.';
  }

  @override
  String get beeAudioKeyCopyTitle => 'Kopiér nøglen?';

  @override
  String get beeAudioKeyCopyBody =>
      'Alle med denne nøgle kan dekryptere lyden fra dit armbånd, og andre apps kan læse udklipsholderen. Indsæt den et privat sted med det samme. Omi rydder udklipsholderen efter 1 minut.';

  @override
  String get restoreNoPlanHint =>
      'Ingen aktiv plan fundet. Indeholder dit køb Pro? Tjek din ordremail for et link eller en kode.';

  @override
  String get restoreEnterCode => 'Indtast kode';

  @override
  String get shopifyClaimUsed => 'Dette tilbud er allerede indløst.';

  @override
  String get shopifyClaimHasPlan => 'Du har allerede en aktiv plan.';

  @override
  String get shopifyClaimRevoked => 'Dette tilbud er ikke længere tilgængeligt.';

  @override
  String get shopifyClaimInvalid => 'Dette link er ugyldigt. Tjek din ordremail for det oprindelige link.';

  @override
  String get shopifyClaimFailed => 'Kunne ikke indløse Omi Pro. Prøv venligst igen.';

  @override
  String shopifyClaimSuccess(String date) {
    return 'Omi Pro er aktivt indtil $date.';
  }

  @override
  String get playRestoreOtherSignInTitle => 'Vi fandt dit Omi Pro';

  @override
  String get playRestoreUnavailableTitle => 'Gendannelsen blev ikke fuldført';

  @override
  String get summaryReadingTranscript => 'Læser udskrift…';

  @override
  String get summaryGeneratingTitle => 'Genererer titel…';

  @override
  String get summarySafeToLeave => 'Kører i baggrunden · du kan trygt forlade siden';

  @override
  String get summaryStageTranscriptReady => 'Udskrift klar';

  @override
  String get summaryStageTitleAndActionItems => 'Titel og opgaver';

  @override
  String get freePlanPhoneOnlyDesc =>
      'Din gratis plan laver transskription på din telefon. Opgrader for at lave transskription i skyen.';

  @override
  String get cloudHeldAudioBodyFree =>
      'Hvert tryk omdanner én optagelse til en udskrift uden opsummering og bruger denne måneds minutter.';

  @override
  String get phoneKeptAudioLinkedSubtitle =>
      'Denne lyd hører til gemte samtaler, så din telefon ikke kan transskribere den. Opgrader til Omi Pro for transskription i skyen.';

  @override
  String phoneKeptAudioMixedSubtitle(String freeAmount, String linkedAmount) {
    return 'Din telefon transskriberer $freeAmount gratis, mens den oplades. De andre $linkedAmount hører til gemte samtaler og kræver Omi Pro.';
  }

  @override
  String get continueOnThisPhone => 'Fortsæt på denne telefon';

  @override
  String cloudTranscriptionEndsOn(String date) {
    return 'Transskription i skyen slutter $date';
  }

  @override
  String cloudTranscriptionThrough(String date) {
    return 'Transskription i skyen til og med $date';
  }

  @override
  String get cloudWindowPaywallBody =>
      'Behold øjeblikkelige udskrifter i skyen med Omi Pro. Ellers skifter Omi til ubegrænset gratis transskription på enheden — automatisk i løbet af natten, mens din telefon oplades, eller på anmodning når som helst (bruger batteri).';

  @override
  String cloudWindowPaywallUnsupportedBody(String date) {
    return 'Denne telefon kan ikke lave transskription på enheden. Opgrader til Omi Pro for at fortsætte transskriptionen efter $date.';
  }

  @override
  String get phoneHelpUnsupportedTitle => 'Hvorfor denne telefon ikke kan transskribere';

  @override
  String get phoneHelpAndroid17Body =>
      'Offline-transskription er midlertidigt sat på pause på Android 17 for at forhindre nedbrud. Dine optagelser forbliver sikkert på din telefon — eller opgrader til Omi Pro for øjeblikkelig transskription i skyen.';

  @override
  String get phoneHelpProcessorBody =>
      'Transskription på enheden kræver en understøttet 64-bit telefonprocessor. Dine optagelser forbliver sikkert på din telefon — eller opgrader til Omi Pro for øjeblikkelig transskription i skyen.';

  @override
  String get phoneHelpUnavailableBody =>
      'Transskription på enheden er endnu ikke tilgængelig for denne telefon eller dette sprog. Dine optagelser forbliver sikkert på din telefon — eller opgrader til Omi Pro for øjeblikkelig transskription i skyen.';

  @override
  String get phoneHelpLinkedTitle => 'Hvorfor din telefon ikke kan transskribere dette';

  @override
  String get phoneHelpLinkedBody =>
      'Denne lyd er ekstra tale til samtaler, der allerede er gemt i skyen. Transskription af den på din telefon ville give dobbelte samtaler. Opgrader til Omi Pro for automatisk at flette den sammen med dine gemte samtaler.';

  @override
  String get phoneHelpHowTitle => 'Sådan fungerer transskription på telefonen';

  @override
  String get phoneHelpChargingTitle => 'Gratis i løbet af natten, mens telefonen oplades';

  @override
  String get phoneHelpChargingBody =>
      'Omi transskriberer gemte optagelser automatisk, mens telefonen er tilsluttet opladeren (har brug for Wi-Fi én gang for at downloade talmodellen).';

  @override
  String get phoneHelpOnDemandTitle => 'På anmodning når som helst';

  @override
  String phoneHelpOnDemandBody(String button) {
    return 'Tryk på $button for at behandle med det samme (bruger batteri).';
  }

  @override
  String get phoneHelpProTitle => 'Øjeblikkeligt med Omi Pro';

  @override
  String get phoneHelpProBody =>
      'Opgrader for udskrifter i skyen i realtid og etiketter for talerne uden at vente på en oplader.';

  @override
  String leadAgentNeedsSetup(String name) {
    return '$name har ikke sat stemme op endnu. Kopiér denne prompt og indsæt den hos $name, så den kan svare, når du trykker på vedhængsknappen.';
  }

  @override
  String get leadAgentCopySetupPrompt => 'Kopier prompt til stemmeopsætning';

  @override
  String leadAgentSentTo(String name) {
    return 'Sendt til $name';
  }

  @override
  String leadAgentSentDelivered(String name) {
    return 'Sendt til $name · Leveret';
  }

  @override
  String leadAgentSentQueued(String name) {
    return 'Sendt til $name · I kø';
  }

  @override
  String get personaSourcesTitle => 'Må din persona bruge private data?';

  @override
  String get personaSourcesPublishTitle => 'Gør din persona offentlig?';

  @override
  String personaSourcesPublicBody(String name) {
    return '»$name« er offentlig. Folk, der chatter med den, kan lære af alt, hvad den bruger.';
  }

  @override
  String get personaSourcesNow => 'Lige nu kan det omfatte dine private minder og dine seneste samtaler.';

  @override
  String personaSourcesPublishBody(String name) {
    return 'Når »$name« er offentlig, kan folk, der chatter med den, lære af alt, hvad den bruger. Vælg, hvad det skal være.';
  }

  @override
  String get personaSourcesPublicOnly => 'Brug kun offentlige data';

  @override
  String get personaSourcesPublicOnlyDetail =>
      'Kun minder, der er sat til offentlige, og dine tilkoblede X-opslag. Omi skriver din persona og dens beskrivelse om, så de passer.';

  @override
  String get personaSourcesAllow => 'Tillad private data';

  @override
  String get personaSourcesAllowDetail =>
      'Også dine private minder og seneste samtaler. Andre kan finde ud af, hvad de indeholder.';

  @override
  String get personaSourcesLater =>
      'Der ændres intet, før du vælger. Du kan svare eller ændre det i Indstillinger under Data & privatliv.';

  @override
  String get personaSourcesChangeLater => 'Du kan ændre det senere i Indstillinger under Data & privatliv.';

  @override
  String get personaSourcesSavedPublicOnly => 'Gemt. Omi skriver din persona om.';

  @override
  String get personaSourcesSavedAllowed => 'Gemt. Din persona kan bruge private data.';

  @override
  String get personaSourcesSetting => 'Offentlig persona';

  @override
  String get personaSourcesSettingDetail => 'Hvad folk kan lære af din persona';

  @override
  String get personaSourcesStatePublicOnly => 'Bruger kun offentlige minder og X-opslag';

  @override
  String get personaSourcesStateAllowed => 'Kan bruge private minder og samtaler';

  @override
  String get personaSourcesStateUnanswered => 'Ikke valgt endnu. Kan bruge seneste samtaler';

  @override
  String get freshNoOmiGetOne => 'Har du ikke en Omi? Få en';

  @override
  String get freshKickerPrivacy => 'Privatliv';

  @override
  String get freshDataEncrypted => 'Krypteret';

  @override
  String get freshDataEncryptedDetail => 'Under overførsel og lagring';

  @override
  String get freshDataOpenSource => 'Open source';

  @override
  String get freshDataOpenSourceDetail => 'Alle kan tjekke, hvad den gør';

  @override
  String get freshDataDelete => 'Slet når som helst';

  @override
  String get freshDataDeleteDetail => 'En enkelt samtale eller alle dine data';

  @override
  String get freshKickerImportant => 'Vigtigt';

  @override
  String get freshPermissionsTitle => 'Slå notifikationer og placering til';

  @override
  String get freshPermissionsNoteIphone => 'Din iPhone spørger om hver af dem.';

  @override
  String get freshPermissionsNotePhone => 'Din telefon spørger om hver af dem.';

  @override
  String get freshSampleNotification => 'Snak med Sam: 3 opfølgninger';

  @override
  String get freshSamplePlace => 'Kaffe med Sam';

  @override
  String get freshSamplePlaceDetail => 'Centrum · 10.30';

  @override
  String get freshNotificationsOffTitle => 'Notifikationer er slået fra';

  @override
  String get freshNotificationsOffBody => 'Du får ikke besked, når opsummeringer eller opgaver er klar.';

  @override
  String get freshLocationOffTitle => 'Placering er slået fra';

  @override
  String get freshLocationOffBody => 'Dine samtaler viser ikke, hvor de fandt sted.';

  @override
  String get freshTurnOnInSettings => 'Slå til i Indstillinger';

  @override
  String get freshContinueWithout => 'Fortsæt alligevel';

  @override
  String get freshMoreLanguages => 'Flere sprog';

  @override
  String get freshRedLightReady => 'Rødt lys betyder, at den er klar til at oprette forbindelse.';

  @override
  String get freshKickerTour => 'Rundvisning';

  @override
  String get freshTourBody => 'En hurtig, praktisk rundvisning. Cirka 2 minutter.';

  @override
  String get freshKickerAsk => 'Spørg';

  @override
  String get freshAskTitle => 'Omi kan svare på dine spørgsmål';

  @override
  String get freshOneShortPress => 'Ét kort tryk';

  @override
  String get freshAskOutLoud => 'Spørg om hvad som helst højt';

  @override
  String get freshPressAgain => 'Tryk på knappen igen, når du er færdig';

  @override
  String get freshVoiceOffDetail => 'Svarene bliver på skærmen';

  @override
  String get freshVoiceHeadphonesDetail => 'Privat, kun i dine ører';

  @override
  String get freshVoiceAlwaysDetail => 'Telefonens højttaler, når der ikke er hovedtelefoner';

  @override
  String get freshKickerPower => 'Tænd og sluk';

  @override
  String get freshTurnOffTitle => 'Sluk for din Omi';

  @override
  String get freshTurnOffDetail => 'Lyset går ud, og Omi slukker';

  @override
  String get freshTurnOnTitle => 'Tænd for din Omi igen';

  @override
  String get freshTurnOnPress => 'Tryk på knappen én gang';

  @override
  String get freshTurnOnDetail => 'Omi vibrerer og begynder at optage igen';

  @override
  String get freshLightBlue => 'Blå';

  @override
  String get freshLightRed => 'Rød';

  @override
  String get freshLightNone => 'Intet lys';

  @override
  String get freshLightReady => 'Klar til at oprette forbindelse';

  @override
  String get freshDoubleTapTitle => 'Vælg, hvad et dobbelttryk gør';

  @override
  String get freshMuteDetail => 'Sæt optagelsen på pause, når du vil være privat';

  @override
  String get freshEndDetail => 'Gem den, og start en ny';

  @override
  String get freshStarDetail => 'Markér den som vigtig';

  @override
  String get freshAskSummary => 'Tryk, tal, tryk igen';

  @override
  String get freshVoiceAnswers => 'Talte svar';

  @override
  String get freshHoldButton => 'Hold knappen nede';

  @override
  String get freshReplay => 'Se rundvisningen igen når som helst i Indstillinger.';

  @override
  String get freshKickerFirstRecording => 'Første optagelse';

  @override
  String get freshWorkTitle => 'Hvad laver du?';

  @override
  String get freshWorkFounder => 'Stifter';

  @override
  String get freshWorkManager => 'Leder';

  @override
  String get freshWorkEngineer => 'Ingeniør';

  @override
  String get freshWhyTitle => 'Hvorfor Omi?';

  @override
  String get freshChooseAny => 'Vælg gerne flere';

  @override
  String get freshWhyMeetings => 'Møder';

  @override
  String get freshWhyStudying => 'Studier';

  @override
  String get freshKickerOneQuestion => 'Ét spørgsmål';

  @override
  String get freshKickerAiTools => 'AI-værktøjer';

  @override
  String get freshAiToolsTitle => 'Giv din AI ører';

  @override
  String freshAiToolsConnect(String app) {
    return 'Forbind $app';
  }

  @override
  String get freshKickerAlmostThere => 'Næsten færdig';

  @override
  String get freshUseOnMac => 'Brug Omi på din Mac';

  @override
  String get freshWhileYouWait => 'Mens du venter';

  @override
  String get freshTrialReminder => 'Vi minder dig om det, før din prøveperiode slutter.';

  @override
  String get doubleTapAskOmi => 'Spørg Omi (enkelttryk slået fra)';

  @override
  String get memoryOnlyYouCanSee => 'Only you can see this';

  @override
  String get summaryEditChanged =>
      'Resuméet er ændret, så din redigering blev ikke gemt. Dobbelttryk på resuméet for at se din tekst.';

  @override
  String taskAppNotDefault(String appName) {
    return 'Dit valg er gemt, men $appName modtager ikke dine opgaver endnu.';
  }

  @override
  String get chooseAList => 'Choose a list';

  @override
  String otaUnconfirmed(Object deviceName) {
    return '$deviceName har ikke bekræftet, at opdateringen er færdig. Vent et øjeblik, og prøv igen for at tjekke versionen.';
  }

  @override
  String get omiStillPaused => 'Omi er stadig på pause';

  @override
  String get phoneCallNumberInvalid => 'Dette telefonnummer ser ikke rigtigt ud. Tjek det, eller tilføj landekoden.';

  @override
  String get planChangedNowMessage => 'Din nye plan er nu aktiv.';

  @override
  String get planChangedAfterTrialMessage =>
      'Din gratis prøveperiode fortsætter. Din nye plan starter, når den udløber.';

  @override
  String get planChangeScheduledMonthlyMessage =>
      'Ændring planlagt! Din årlige plan fortsætter til slutningen af din faktureringsperiode og går derefter automatisk over til den månedlige plan.';

  @override
  String get transcriptLineChanged => 'Denne linje blev ændret, mens du redigerede. Åbn den igen for at rette den.';

  @override
  String get aiGenIconFailedSendAgain =>
      'Din app er klar, men dens ikon mislykkedes. Send din prompt igen for kun at prøve ikonet igen.';

  @override
  String get summaryTranscriptionFailedTitle => 'Kunne ikke transskribere';

  @override
  String get tasksLoadFailed => 'Dine opgaver kunne ikke indlæses.';

  @override
  String get couldNotLoadTask => 'Kunne ikke indlæse denne opgave';

  @override
  String get homeLockedProcess => 'Tryk for at behandle';

  @override
  String get processingLimitReached => 'Månedlig grænse nået';

  @override
  String processingConfirmTitle(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Behandle $count optagelser?',
      one: 'Behandle $count optagelse?',
    );
    return '$_temp0';
  }

  @override
  String processingAboutMinutes(int count) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Ca. $count minutter',
      one: 'Ca. $count minut',
    );
    return '$_temp0';
  }

  @override
  String processingAboutHours(num count, String hours) {
    String _temp0 = intl.Intl.pluralLogic(
      count,
      locale: localeName,
      other: 'Ca. $hours timer',
      one: 'Ca. $hours time',
    );
    return '$_temp0';
  }

  @override
  String get waitingForSound => 'Venter på lyd';

  @override
  String get agentHandoffNotDelivered => 'Ikke leveret';

  @override
  String get agentHandoffUnconfirmedTitle => 'Ikke bekræftet';

  @override
  String agentHandoffUnconfirmed(String name) {
    return '$name har måske allerede fået dette. Tjek $name, før du spørger igen.';
  }

  @override
  String agentHandoffAtLimit(String name) {
    return '$name har nået sin grænse';
  }

  @override
  String agentHandoffNotConnected(String name) {
    return '$name er ikke tilsluttet';
  }

  @override
  String get agentHandoffDeclined => 'Ikke sendt. Omi kan ikke gøre det selv.';

  @override
  String get agentHandoffEarlierMessages => 'Seneste chatbeskeder sendes med.';

  @override
  String get agentHandoffIncluded => 'Sendt med i en senere anmodning.';

  @override
  String get agentHandoffAsksOnce => 'Næste gang sender Omi med det samme, om nødvendigt med seneste beskeder.';

  @override
  String agentHandoffTakesButton(String name) {
    return '$name svarer også på vedhængsknappen i stedet for Omi. Du kan ændre det under Integrationer.';
  }

  @override
  String get pendantButtonTitle => 'Vedhængsknap';

  @override
  String get pendantButtonOmiDetail => 'Svarer, når du trykker på vedhængsknappen';

  @override
  String pendantButtonPressOnce(String name) {
    return 'Tryk én gang for at tale med $name';
  }

  @override
  String get pendantButtonNeedsSetup => 'Kræver stemmeopsætning';

  @override
  String get pendantButtonSendTest => 'Send test';

  @override
  String get pendantButtonTestDelivered => 'Leveret';

  @override
  String pendantButtonTestDeliveredIn(int latencyMs) {
    return 'Leveret på $latencyMs ms';
  }

  @override
  String get pendantButtonTestNotConfigured => 'Stemmeindbakken er endnu ikke sat op';

  @override
  String get pendantButtonTestNotListening => 'Agenten lytter ikke lige nu';

  @override
  String get pendantButtonTestWakeUnavailable => 'Vækketjenesten er utilgængelig — prøv igen';

  @override
  String get pendantButtonTestTimeout => 'Ventetiden på webhook udløb';

  @override
  String get pendantButtonTestUrlRejected => 'Webhook-URL afvist';

  @override
  String pendantButtonTestStatus(String code) {
    return 'Webhook returnerede $code';
  }

  @override
  String get pendantButtonTestRateLimited => 'For mange test. Vent et minut, og prøv igen.';

  @override
  String get pendantButtonTestFailed => 'Testen kunne ikke sendes. Prøv igen.';

  @override
  String get updatePaymentMethod => 'Opdater betalingsmetode';

  @override
  String storageDeleteAllUnconfirmedNote(String duration) {
    return 'Lyd uden en bekræftet sikkerhedskopi ($duration) kan gå permanent tabt.';
  }

  @override
  String get exportIncomplete => 'Omi kunne ikke medtage alle dine data. Ingen fil blev delt.';

  @override
  String get exportSaveFailed =>
      'Kunne ikke gemme eksporten på denne enhed. Tjek den tilgængelige lagerplads, og prøv venligst igen.';

  @override
  String get syncInvalidFile => 'Omi kunne ikke uploade en fil i dette format. Kontakt supporten for at få hjælp.';

  @override
  String get transcriptReadUnavailable => 'Vi kan ikke indlæse denne udskrift lige nu.';

  @override
  String get connectDotStepPaste => 'Indsæt den kopierede besked i din Dot.';

  @override
  String get connectDotSetUp => 'Konfigurer i Dot';

  @override
  String homeOfflineUpdated(String time) {
    return 'Offline · Opdateret $time';
  }

  @override
  String homeCouldNotRefreshUpdated(String time) {
    return 'Kunne ikke opdatere · Opdateret $time';
  }

  @override
  String homeLastUpdated(String time) {
    return 'Senest opdateret $time';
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
  String get batteryAfterFirstCharge => 'Batteriet vises efter første opladning (~20–30 min)';

  @override
  String get batteryChargingFirstReading => 'Batteriet oplades · aflæsning om ~20–30 min';

  @override
  String get batteryFirstChargeFullLabel => 'Fuld opladning';

  @override
  String get batteryFirstChargeFullValue => 'Ca. 45–60 minutter';

  @override
  String get batteryFirstChargeReliableLabel => 'Pålidelig aflæsning';

  @override
  String get batteryFirstChargeReliableValue => 'Ca. 20–30 minutter på opladeren';

  @override
  String get batteryFirstChargeSheetBody =>
      'Din Omis batteriprocent bliver pålidelig efter den første opladning. Indtil da skjuler vi den, så du ikke ser et unøjagtigt tal.';

  @override
  String get batteryFirstChargeSheetTitle => 'Batteriaflæsning';

  @override
  String get batteryFirstChargeUnplugTip =>
      'Mens der oplades, kan aflæsningen forblive skjult, indtil du kort tager Omi af opladeren.';

  @override
  String get pairingEmptyBlue => 'Blåt lys? Frakobl Omi fra din anden telefon.';

  @override
  String get pairingEmptyRed => 'Konstant eller blinkende rødt lys? Hold Omi tæt på din iPhone.';

  @override
  String get pairingEmptyWake => 'Intet lys? Tryk én gang på Omis knap. Stadig slukket? Oplad det.';

  @override
  String get useLocationInChat => 'Brug placering i chatten';

  @override
  String get useLocationInChatDesc =>
      'Del din placering med Omi-chatten og websøgning for at få lokale svar som vejr og steder i nærheden.';

  @override
  String get pairingTurnBluetoothOn => 'Slå Bluetooth til';

  @override
  String get pairingAndroidBluetoothOff => 'Bluetooth er slået fra. Slå den til for at finde din Omi.';

  @override
  String get pairingBluetoothWaiting => 'Omi begynder at søge, så snart Bluetooth er klar.';

  @override
  String get pairingBluetoothUnavailable => 'Tjek din telefons Bluetooth-indstillinger, og prøv igen.';

  @override
  String get pairingNearbyDevices => 'Tillad enheder i nærheden';

  @override
  String get pairingNearbyReason =>
      'Omi skal bruge denne tilladelse for at finde og oprette forbindelse til din bærbare enhed.';

  @override
  String get pairingLocationReason => 'Denne version af Android skal bruge adgang til placering for at finde din Omi.';

  @override
  String get pairingNearbySettings =>
      'I Indstillinger skal du trykke på Tilladelser og tillade Enheder i nærheden for Omi.';

  @override
  String get pairingLocationSettings =>
      'I Indstillinger skal du trykke på Tilladelser og tillade Placering for Omi, mens du bruger appen.';

  @override
  String get pairingBluetoothOffTitle => 'Slå Bluetooth til';

  @override
  String get pairingBluetoothWaitingTitle => 'Venter på Bluetooth';

  @override
  String get pairingBluetoothUnavailableTitle => 'Bluetooth er ikke tilgængelig';

  @override
  String get setupGetOmiDevice => 'Få en Omi';

  @override
  String get pairingErrorTryAgain => 'Vi kunne ikke oprette forbindelse. Lad os prøve igen.';
}
